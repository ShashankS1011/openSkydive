"""Answers the agent's question before each tool call: may this run?"""

YOU_MOVED = "Paused: you used the mouse or keyboard"

import ast
import asyncio
import concurrent.futures
import logging
import os
import re
import time
from dataclasses import KW_ONLY, dataclass, field
from typing import Any, Callable, Mapping
from uuid import uuid4

from .arbiter import Arbiter, user_input
from .confirmation import TAKE_OVER_ALLOW, Confirmations, allow_label, question_for, take_over_question
from .foreground import Foreground
from .gate import (
    Decision,
    Gate,
    OutOfScope,
    aims_its_keys,
    continues_drag,
    drags_held,
    is_input,
    keys_to_front,
    points_at_screen,
    points_globally,
    presses_keys,
    takes_over_input,
    used_global_input,
)
from .element_labels import ElementLabels
from .hands_off import HandsOff
from .redact import Redactor
from .run import Run

# One thread for the reads of the front app a step left (``Authorizer.step_ended``): they stay in order.
_READS = concurrent.futures.ThreadPoolExecutor(max_workers=1, thread_name_prefix="front-app")


def _cancelling() -> bool:
    task = asyncio.current_task()
    return task is not None and task.cancelling() > 0

log = logging.getLogger(__name__)

# After a question, the bar may hand the focus back to another app (src/core/windowEffects.ts,
# return_focus): the front app is read again once it has stayed the same this long.
SETTLE = 0.3
SETTLE_LIMIT = 2.0
BRING_LIMIT = 1.0

NOT_RUN = {
    "act": "Not run: the user chose Skip. Do something else, or finish.",
    "dry": "Not run: this is a dry run. The step was added to the plan shown to the user.",
    "guide": "Not run: the user is being guided. The step was shown to the user to do themselves.",
}


REPEAT_ENDED = ("Not run: the repeated clicking the user agreed to has ended (a pause, a stop, a new "
                "instruction, its limits, or a click it does not cover); it is not asked about again here.")


PREVIEW_PREFIXES = ("data:image/jpeg;base64,", "data:image/png;base64,")
PREVIEW_LIMIT = 98304  # characters of the whole data URL
_BASE64 = re.compile(r"[A-Za-z0-9+/=]+")
SCREEN_LINES, SCREEN_LINE = 8, 80  # what a question may show of the text read from the window
TARGET_LIMIT = 200  # characters of the assistant's own description of the target
PICTURE_NOT_MADE = ("Not run: the question needs a picture of the area, and no usable one could be made; "
                    "nothing was asked or clicked.")
PICTURE_NOT_SHOWN = ("Not run: the overlay in use cannot show the area's picture (an older overlay, or a task "
                     "started from another agent), so the area mode cannot ask; nothing was clicked.")


def valid_preview(preview: object) -> bool:
    """A confirm's picture as the overlay takes it: a JPEG or PNG data URL of at most PREVIEW_LIMIT characters."""
    if not isinstance(preview, str) or len(preview) > PREVIEW_LIMIT:
        return False
    prefix = next((p for p in PREVIEW_PREFIXES if preview.startswith(p)), None)
    return prefix is not None and _BASE64.fullmatch(preview, len(prefix)) is not None


def valid_screen_text(lines: object) -> bool:
    return (isinstance(lines, list) and len(lines) <= SCREEN_LINES
            and all(isinstance(line, str) and len(line) <= SCREEN_LINE for line in lines))


def valid_target(target: object) -> bool:
    return isinstance(target, str) and 0 < len(target) <= TARGET_LIMIT


MORE_TEXT = "… more text not shown"  # the last line of a question's screen text when lines were left out
CUT = "…"  # ends a line or a target that was cut to its limit


def sent_scrub() -> Callable[[str], str]:
    """The scrub every line the bridge sends goes through (redact.py, applied in __main__ from the same
    environment): a key in it becomes ``[redacted]``, which can make a string longer."""
    return Redactor.from_env(os.environ).scrub


def _cut(text: str, limit: int) -> str:
    return text if len(text) <= limit else text[:limit - len(CUT)] + CUT


def fit_screen_text(lines: list[str], scrub: Callable[[str], str]) -> list[str]:
    """Text read from the window as a question may show it, within SCREEN_LINES x SCREEN_LINE once sent.

    Each line is scrubbed first, then cut (ending in CUT), so the scrub that runs again as it is sent has
    nothing left to lengthen and no key is cut short of its scrub. When there are more lines than fit, the
    last one kept is MORE_TEXT.
    """
    fitted = [_cut(scrub(line), SCREEN_LINE) for line in lines]
    return fitted if len(fitted) <= SCREEN_LINES else [*fitted[:SCREEN_LINES - 1], MORE_TEXT]


def fit_target(target: str, scrub: Callable[[str], str]) -> str:
    """The assistant's description of its target, scrubbed and then cut to TARGET_LIMIT."""
    return _cut(scrub(target), TARGET_LIMIT)


def sendable(preview: object, screen_text: object, target: object, scrub: Callable[[str], str]) -> bool:
    """Whether a question's picture, screen text and target keep to their limits as the overlay will get them:
    after the scrub they go through as they are sent, not only as they were made."""
    if not valid_preview(preview):
        return False
    if screen_text is not None and not (valid_screen_text(screen_text)
                                        and valid_screen_text([scrub(line) for line in screen_text])):
        return False
    return target is None or (valid_target(target) and valid_target(scrub(target)))


@dataclass
class Agreement:
    """What the user agreed to for repeated clicking, held by the Authorizer, not by the loop.

    Each click it covers is ``computer.click(target=computer.app(<app>).point((x, y), window=<window>))``
    with exactly this ``app``, this ``window`` (the driver's number for the window the loop reads, as its
    picture's caption names it: ``app.point((x, y), window=ref)`` maps the point through that window's
    picture) and (x, y) inside ``area`` (the window picture's pixels, edges included), at most ``clicks``
    of them after the question (whose code names the first point, and is not a click), before ``until``
    on ``clock``. The Authorizer reads the click's app, window and point from the code itself, so a loop
    that goes wrong still clicks nowhere else: a click with no window, or another one, is not covered.
    It ends with any pause or stop, a new instruction, ``revoke``, or the task. ``id`` names it to the app
    (``hands`` busy and free, ``hands_ready``).
    """

    app: str | int
    area: tuple[float, float, float, float]  # x0, y0, x1, y1
    clicks: int
    until: float
    clock: Callable[[], float] = time.monotonic
    _: KW_ONLY
    window: int
    used: int = field(default=0, init=False)
    id: str = field(default_factory=lambda: uuid4().hex[:12], init=False)

    def covers(self, code: str) -> bool:
        clicked = agreed_click(code)
        if clicked is None or clicked[0] != self.app or clicked[3] != self.window:
            return False
        x0, y0, x1, y1 = self.area
        x, y = clicked[1], clicked[2]
        return x0 <= x <= x1 and y0 <= y <= y1 and self.used < self.clicks and self.clock() < self.until


def _number(value: object) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def agreed_click(code: str) -> tuple[str | int, float, float, int] | None:
    """(app, x, y, window) of code that is exactly
    ``computer.click(target=computer.app(<app>).point((x, y), window=<window>))``, else None.

    ``window`` is a whole number; a click without it, with other arguments, or with anything else in the
    code is not this shape."""
    try:
        tree = ast.parse(code)
    except SyntaxError:
        return None
    match tree.body:
        case [ast.Expr(value=ast.Call(
                func=ast.Attribute(value=ast.Name(id="computer"), attr="click"), args=[],
                keywords=[ast.keyword(arg="target", value=ast.Call(
                    func=ast.Attribute(value=ast.Call(
                        func=ast.Attribute(value=ast.Name(id="computer"), attr="app"),
                        args=[ast.Constant(value=app)], keywords=[]), attr="point"),
                    args=[ast.Tuple(elts=[ast.Constant(value=x), ast.Constant(value=y)])],
                    keywords=[ast.keyword(arg="window", value=ast.Constant(value=window))]))]))]:
            if (isinstance(app, (str, int)) and not isinstance(app, bool) and _number(x) and _number(y)
                    and isinstance(window, int) and not isinstance(window, bool)):
                return app, float(x), float(y), window
    return None


class Authorizer:
    """Applies the gate for one run, asking the user and honouring pause.

    Taking over the mouse and keyboard (macOS; elsewhere there is no front app to read):

    - Your app is the one in front before the first step that takes over, read before any question.
    - It is brought back only at the edges of the task: when it is done, fails or is stopped, and
      when you press Pause (after a step that took over and is running has ended). Not when the
      pause is because you used the mouse or keyboard: you are at the desk, in the app you chose.
      Not under a step that took over and may still be sending input (stopped while it runs). And
      only if the app in front is still the one the agent's last step left there.
    - Keys through ``computer`` (type_text, press_key, paste) go to the app in front. They run only
      where the agent aimed them: after its last global click or drag (read at the end of that
      step, from the real front app and the step's receipt), or after a global click or drag
      written before them in the same code. Just before they run, after any question, the app in
      front must be that app; if another is there, it is brought forward first, else they do not run.
    - Global input the gate did not see, found afterwards in a step's receipt, makes every later
      input step count as taking over.
    """

    def __init__(
        self,
        run: Run,
        gate: Gate,
        confirmations: Confirmations,
        arbiter: Arbiter,
        *,
        on_refused: Callable[[str, str], None],
        on_allowed: Callable[[str, str], None] = lambda title, code: None,
        hands_off: HandsOff | None = None,
        foreground: Foreground | None = None,
        pictures: bool = False,
        scrub: Callable[[str], str] | None = None,
    ):
        """``pictures``: the overlay that asks shows a question's picture, and allows nothing without it.
        ``scrub``: what every line sent goes through (by default the bridge's own, ``sent_scrub``)."""
        self.pictures = pictures
        self.scrub = scrub if scrub is not None else sent_scrub()
        self._run = run
        self._gate = gate
        self._confirmations = confirmations
        self._arbiter = arbiter
        self._on_refused = on_refused
        self._on_allowed = on_allowed
        self._hands_off = hands_off
        self._foreground = foreground
        self._user_app: int | None = None  # in front before the first step that took over
        self._agent_app: int | None = None  # in front when the last step that took over ended
        self._aimed = False  # a global click or drag of the agent's has said where keys go
        self._keys_go_to: int | None = None  # in front when that click or drag ended (macOS)
        self._step: str | None = None  # the code of the step that took over and is running
        self._step_repeats = False  # that step is a click of repeated clicking the user agreed to
        self._missed = False  # a step used global input that the gate did not see
        self._labels = ElementLabels()  # what the trees this run read show on each element
        self._drags: set[str] = set()  # names of drags begun through computer in a step that took over
        self._may_still_send = False  # a step that took over was cancelled: its input may still be going
        self._give_back_after_step = False  # paused with Pause while a step that took over ran
        # Repeated clicking the user agreed to: id -> (the agreement, the run's hold count then).
        self._repeats: dict[int, tuple[Agreement, int]] = {}
        # Where the step that just ended left the front app, still being read (see ``step_ended``): the read, the
        # step's code, and whether it used global input.
        self._noting: tuple[concurrent.futures.Future, str, bool] | None = None

    async def __call__(
        self,
        title: str,
        code: str,
        *,
        risky: bool = False,
        always_ask: bool = False,
        repeat: Agreement | None = None,
        probe: bool = False,
        preview: str | None = None,
        screen_text: list[str] | None = None,
        target: str | None = None,
    ) -> str | None:
        """Why this call may not run, told to the model, or None once it may.

        ``risky`` is the caller's own word that the step is hard to take back (run_plan marks such
        steps); the gate then asks as it does for a risky title. ``always_ask`` asks even with
        confirmations off: repeated clicking holds your mouse and keyboard for a while, once agreed.

        ``repeat`` is the ``Agreement`` for repeated clicking. Asked about with ``always_ask``, a yes
        records it; later clicks it covers (its app and window, inside its area, within its count and time) are
        not asked about again, and everything else applies as to any step: the gate's mode and scope,
        a pause, your hands, and the note of the step that takes over, so its input is not taken for
        input nobody asked about. A click it does not cover is not run, the one asked about included.
        The agreement ends with any pause or stop, even one waited out inside this call, a new
        instruction (``revoke_all``), the caller's ``revoke``, and the task. ``probe`` only asks the gate whether the code could run at all
        (mode and scope), without asking you, waiting, or noting anything.

        ``preview`` (with ``screen_text``, the text read from the window, and ``target``, the
        assistant's own words for what it clicks) is shown with the question, apart from it. A question
        that has one is never asked without it: not when it is not a usable picture, not when the text
        or the target break their limits as they will be sent (after the scrub, which can lengthen them),
        and not when the overlay cannot show it (``pictures``).
        """
        shown = None
        if preview is not None or screen_text is not None or target is not None:
            if not sendable(preview, screen_text, target, self.scrub):
                return PICTURE_NOT_MADE
            if not self.pictures:
                return PICTURE_NOT_SHOWN
            shown = {"preview": preview, **({"screen_text": screen_text} if screen_text is not None else {}),
                     **({"target": target} if target is not None else {})}
        taking_over = takes_over_input(code) or (self._missed and is_input(code))
        if probe:
            match self._gate.check(title, code, taking_over, risky=risky, always_ask=always_ask):
                case OutOfScope(note=note):
                    return note
                case Decision.REFUSE:
                    return NOT_RUN[self._gate.mode]
            return None
        await self._noted()  # where the last step left the front app is in before anything this call decides
        await self._arbiter.admit()
        agreed = repeat is not None and not always_ask
        if repeat is not None and not repeat.covers(code):
            return REPEAT_ENDED
        if agreed and not self._agreed(repeat):
            return REPEAT_ENDED
        continuing = continues_drag(code, self._drags)  # the same drag, asked about when it began
        taking_over = takes_over_input(code) or (self._missed and is_input(code) and not continuing)
        decision = self._gate.check(title, code, taking_over, risky=risky, label=self._labels.of(code),
                                    always_ask=always_ask)
        match decision:
            case OutOfScope(note=note):
                return note
            case Decision.REFUSE:
                self._on_refused(title, code)
                return NOT_RUN[self._gate.mode]
        if agreed and decision is Decision.CONFIRM:
            decision = Decision.ALLOW  # asked when the repeated clicking began
        keys = keys_to_front(code)  # through computer only: App and Element input is never held to the aim rule
        aimed_here = aims_its_keys(code)
        if taking_over and self._user_app is None:
            self._user_app = self._front()
        if keys and not aimed_here and not self._aimed:
            return self._keys_not_run(self._front())
        asked = decision is Decision.CONFIRM
        if asked and not await self._ask(title, taking_over, keys and not aimed_here, shown):
            return NOT_RUN[self._gate.mode]
        await self._arbiter.admit()
        if is_input(code):
            await self._hands_off_first()
        if agreed and not (self._agreed(repeat) and repeat.covers(code)):
            return REPEAT_ENDED  # paused, stopped or revoked while it waited: the agreement does not outlast that
        if keys and not aimed_here and not await self._in_front(self._keys_go_to, settle=asked):
            return self._keys_not_run(self._front(), moved=True)
        # A click, scroll or drag at a point lands on whatever is there: after a question, the bar may have
        # handed the focus to another app.
        if asked and self._agent_app is not None and points_at_screen(code):
            if not await self._in_front(self._agent_app, settle=True):
                return self._pointer_not_run(self._front())
        if presses_keys(code):
            await self._run.keys.hold()
        self._step = code if taking_over or continuing else None
        self._step_repeats = agreed
        self._drags |= drags_held(code) if taking_over else set()
        self._on_allowed(title, code)
        if repeat is not None:
            if always_ask:
                self._repeats[id(repeat)] = (repeat, self.holds)
            else:
                repeat.used += 1
        return None

    def saw(self, result) -> None:
        """A read the bridge made for run_plan, which no tool_result reports: its tree's labels count too."""
        self._labels.saw(result)

    async def may_look(self, code: str) -> str | None:
        """Whether a look the bridge makes on its own, not the model's call, may run; None once it may.

        Only the run's arbiter (it waits while the run is paused) and the gate's scope (Private mode
        refuses what reaches past the shared app). Unlike ``__call__`` it changes nothing this keeps
        about the steps: a look between a step's yes and its end must not end that step's accounting.
        """
        await self._arbiter.admit()
        decision = self._gate.check("", code)
        if isinstance(decision, OutOfScope):
            return decision.note
        return None if decision is Decision.ALLOW else NOT_RUN[self._gate.mode]

    def _agreed(self, repeat: Agreement) -> bool:
        kept = self._repeats.get(id(repeat))
        return kept is not None and kept[0] is repeat and kept[1] == self.holds

    def revoke(self, repeat: Agreement) -> None:
        """The repeated clicking is over: its agreement covers nothing more."""
        self._repeats.pop(id(repeat), None)

    async def hands_busy(self, repeat: Agreement, seconds: float) -> str | None:
        """Before the agreement's first click: the app steps its bar aside and holds Esc as the stop key.

        None once it says it has; else why not, and the agreement is over (nothing it covers runs)."""
        if not self._agreed(repeat):
            return REPEAT_ENDED
        why = await self._run.hands.busy(repeat.id, seconds)
        if why is not None:
            self.revoke(repeat)
        return why

    def hands_free(self, repeat: Agreement) -> None:
        """The agreement's clicking is over: the app may take the bar back (once for each busy)."""
        self._run.hands.free(repeat.id)

    def user_moved(self) -> None:
        """A loop of the agent's stopped because you used the mouse or keyboard: the run pauses, as for any step."""
        if self._arbiter.signal(user_input(YOU_MOVED)):
            self.paused(by_your_input=True)

    def revoke_all(self) -> None:
        """A new instruction came: every agreement for repeated clicking ends."""
        self._repeats.clear()

    @property
    def holds(self) -> int:
        """How many times this run has been held so far (paused, or stopped): work can tell it was."""
        return self._arbiter.epoch

    def step_ended(self, kind: str, data: Mapping[str, Any]) -> None:
        """A step is over: read where it left the front app, and note global input nobody asked about."""
        code, self._step = self._step, None
        if kind == "tool_result":
            self._labels.saw(data.get("result"))
        if kind == "tool_cancelled" and code is not None:
            self._may_still_send = True
            return
        used = kind == "tool_result" and used_global_input(data.get("result"))
        if used and code is None:
            log.warning("A step used the mouse and keyboard but was not recognised as doing so before it ran")
            self._missed = True
        self._noted_now()  # an earlier read still going is applied first, in order
        if code is not None:  # a step the gate missed may have left the user's own choice in front: not noted
            if self._foreground is None or self._give_back_after_step or not self._step_repeats:
                self._note(self._front(), code, used)
            else:
                # A click of repeated clicking: read now, off the loop's path (a subprocess on macOS, ~6 ms). The
                # next step, the loop's next click included, waits for it in ``__call__`` before deciding anything,
                # and ``give_back`` before it compares. Any other step is read here, before this returns.
                self._noting = (_READS.submit(self._front), code, used)
        if self._give_back_after_step:
            self.give_back()

    def _note(self, front: int | None, code: str, used: bool) -> None:
        self._agent_app = front
        if used and points_globally(code):
            # Where the front app can be read, a step whose end it cannot read aims nothing.
            self._aimed = self._foreground is None or front is not None
            self._keys_go_to = front

    async def _noted(self) -> None:
        """Wait for the read of where the last step left the front app, and apply it.

        Whatever happens to the read (it fails, the pool cancels it, this call is cancelled while waiting), it is
        taken off and counts as None, as ``_front`` gives for a read that fails; a cancellation of this call goes on.
        """
        if self._noting is None:
            return
        (read, code, used), self._noting = self._noting, None
        try:
            front = await asyncio.wrap_future(read)
        except asyncio.CancelledError:
            self._note(None, code, used)
            if read.cancelled() and not _cancelling():
                return  # the pool cancelled the read, not this call: None, and this call goes on
            raise
        except Exception:  # noqa: BLE001 - as _front: an unreadable front app is None
            front = None
        self._note(front, code, used)

    def _noted_now(self) -> None:
        """As ``_noted``, from code that cannot wait: blocks until the read is in (a few ms)."""
        if self._noting is None:
            return
        (read, code, used), self._noting = self._noting, None
        try:
            front = read.result()
        except (Exception, concurrent.futures.CancelledError):  # noqa: BLE001 - failed or cancelled: None, as _front
            front = None
        self._note(front, code, used)

    def paused(self, by_your_input: bool) -> None:
        """The task is paused. On Pause, bring your app back now, or when a step that took over ends."""
        if by_your_input:
            return
        if self._step is not None:
            self._give_back_after_step = True
        else:
            self.give_back()

    def resumed(self) -> None:
        """Resumed before a step that took over ended: nothing waits to be brought back after it."""
        self._give_back_after_step = False

    def ended(self, stopped: bool) -> None:
        """The task is over. Stopped inside a step that took over, its input may still be going: leave the front app."""
        self._repeats.clear()
        if stopped and (self._step is not None or self._may_still_send):
            log.info("Stopped while a step used the mouse and keyboard: your app is not brought back under it")
            return
        self.give_back()

    def give_back(self) -> None:
        """Bring your app back, if the app in front is still the one the agent left there."""
        self._give_back_after_step = False
        self._noted_now()
        app, left = self._user_app, self._agent_app
        if app is None or left is None or self._foreground is None:
            return
        front = self._front()
        if front == app or front != left:
            return
        self._agent_app = app
        try:
            brought = self._foreground.bring_back(app)
        except (OSError, ValueError):
            brought = False
        if not brought:
            log.info("Could not bring your app back to the front")

    async def _in_front(self, app: int | None, *, settle: bool) -> bool:
        """Whether this app is in front for keys, bringing it forward if another is there."""
        if self._foreground is None:
            return True  # nothing can be read or brought back here
        if app is None:
            return False
        if settle:
            await self._settled()
        if self._front() == app:
            return True
        try:
            self._foreground.bring_back(app)
        except (OSError, ValueError):
            return False
        deadline = time.monotonic() + BRING_LIMIT
        while time.monotonic() < deadline:
            if self._front() == app:
                return True
            await asyncio.sleep(0.05)
        return self._front() == app

    async def _settled(self) -> None:
        """Wait until the front app has stayed the same for SETTLE seconds, at most SETTLE_LIMIT."""
        deadline = time.monotonic() + SETTLE_LIMIT
        last, since = self._front(), time.monotonic()
        while time.monotonic() < deadline and time.monotonic() - since < SETTLE:
            await asyncio.sleep(min(0.05, SETTLE))
            now = self._front()
            if now != last:
                last, since = now, time.monotonic()

    def _front(self) -> int | None:
        if self._foreground is None:
            return None
        try:
            return self._foreground.front()
        except (OSError, ValueError):
            return None

    def _name(self, app: int | None) -> str | None:
        if app is None or self._foreground is None:
            return None
        try:
            return self._foreground.name(app)
        except (OSError, ValueError):
            return None

    def _keys_not_run(self, front: int | None, *, moved: bool = False) -> str:
        """Keys the agent did not aim would go to whatever app is in front, often the user's own."""
        app = self._name(front)
        where = f"{app}, the app in front" if app else "the app in front"
        why = (
            "the app the agent clicked last is no longer in front and could not be brought back"
            if moved
            else "no global click or drag of the agent's says where they go"
        )
        return (
            f"Not run: computer.type_text, press_key and paste type into {where}, and {why}. "
            "Type through the app instead, as app.element(n).type_text(...) does, which needs no app in front. "
            "Only if that cannot work: click the field with computer.click(target=...) first, then type."
        )

    def _pointer_not_run(self, front: int | None) -> str:
        app = self._name(front)
        where = f"{app} is in front" if app else "another app is in front"
        return (
            f"Not run: {where}, not the app the agent used last, and it could not be brought back; "
            "a click, scroll or drag at a point would land on it. Use app.element(n) input, "
            "or computer.click(target=...), which brings its target forward."
        )

    async def _hands_off_first(self) -> None:
        """If you are using the mouse or keyboard, wait for Resume before the agent takes them."""
        if self._hands_off is None or not self._hands_off.user_active():
            return
        self._arbiter.signal(user_input(YOU_MOVED))
        await self._arbiter.admit()

    async def _ask(self, title: str, taking_over: bool, keys: bool, shown: dict | None = None) -> bool:
        request_id, answer = self._confirmations.open()
        if taking_over:
            into = self._name(self._keys_go_to) if keys else None
            question, allow = take_over_question(title, into), TAKE_OVER_ALLOW
        else:
            question, allow = question_for(title), allow_label(title)
        self._run.say("confirm", id=request_id, question=question, allow=allow, **(shown or {}))
        try:
            return await answer
        except asyncio.CancelledError:
            # Given up by whoever asked (a plan out of time) or by a stop. The answer is no longer
            # awaited; while the run goes on, the bar leaves the question for "thinking".
            if not self._run.ended:
                self._run.say("thinking")
            raise
