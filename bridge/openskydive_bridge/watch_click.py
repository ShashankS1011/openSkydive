"""``watch_and_click``: keep clicking one control, in one place, while it stays the same control.

This is the one local ability that uses your mouse and keyboard (global input) for a stretch of
clicks: clicking through the app's own input is about 0.64 s a click, too slow for this. What
you agree to is "this control, here, in this window", and that is all it clicks:

* **It runs only where it can see you and tell controls apart.** It is offered only where the
  desktop's idle time can be read (it must stop for your mouse or keyboard), where the driver
  has text recognition (macOS, Windows; not Linux at driver 8f79c0b), and not on the CPU, where
  a picture is about 2 s old before the model has answered.
* **It asks first, every time, about the control it found.** One look (a picture with its text
  lines, and the model, no click), then one question with ``always_ask``: the take-over question
  even with confirmations off, naming the target (quoted, at most ``TARGET_LIMIT`` characters),
  the app, the point, the text under it, that the model gives its best candidate even when the
  target is not there, and the limits. Private mode (a global click is out of its scope) refuses
  before anything is read.
* **The control is taken after the yes.** A new look must find the same control as the one asked
  about; otherwise nothing is clicked ("it changed while you were asked"). That look is the
  reference, and its point is the first click.
* **One window.** The window asked about is the one its picture's caption names; every later look
  reads that window (``window=n``) and stops when its title or size changed, and every click names
  it (``point((x, y), window=n)``), which the bridge's agreement holds it to.
* **The app in front.** After the first click (which brings the app forward, as the question says),
  the app in front is read before every click: another one there stops it, and where it cannot be
  read, it stops after that one click.
* **Every later click must be on the same control** (``same_control``): its position in the window,
  its text, the text beside it, most of the window's text, and its look. Any one that differs
  stops the loop, with what differed. A model score below ``min_score`` stops it too.
* **Every click goes through the bridge** with the agreement's token (``repeat``): not asked again,
  but checked for mode, scope, pause and your hands, and noted as the agent's own step, so the
  bridge never takes it for input nobody asked about. A pause or stop ends the agreement, even
  one that ended before the click. Clicks go through the toolkit, which reports them as the
  agent's own input. Each read and click has a time limit (``CALL_TIMEOUT``).
* **It stops within a cycle** when the run is stopped (its task cancelled), paused (the run's
  hold count changed), or you use the mouse or keyboard (a ``HandsOff`` of its own, with
  ``OWN_SLACK`` around its own clicks: the bridge's half second would cover all the time between
  clicks; only input within ``watch_area.GRACE`` of the yes is the answer's own, and input that begins
  after it lets at most one click go, the one whose last check it just missed), and at its limits:
  ``max_seconds`` and ``max_clicks``, both capped, clicks at least ``MIN_GAP`` apart, and a picture older than ``MAX_AGE`` when the model answered is read again,
  twice at most.
* **It never brings an app to the front itself.** What is in front at the end is the bridge's
  business, at the task's edges (the Authorizer), as for every other step.
"""

import asyncio
import json
import time
from dataclasses import dataclass, field
from typing import Any, Awaitable, Callable, Protocol

from .authorizer import Agreement
from .hands_off import HandsOff
from .locate import MIN_SCORE, locate_with
from .locate_model import Backend
from .pixels import Unreadable, decode
from .app_selector import DESCRIPTION as APP_DESCRIPTION
from .app_selector import ambiguous, explain, selector
from .plan_steps import app_handle
from .point_check import check_code, new_mark, parse
from .same_control import Control, buttons_corner, control, differs, quoted, seen, touches
from .watch_area import GRACE, AreaClicker, area_preview
from .window_frames import Frame, frame_from_result, unusable, window_of

TOOL = "watch_and_click"
MAX_SECONDS = 120.0
MAX_CLICKS = 1000
DEFAULT_SECONDS = 30.0
DEFAULT_CLICKS = 200
TARGET_LIMIT = 80  # characters of the description
# Input this close to one of the loop's own clicks is the loop's. Each click's span is timed
# around the driver call that sends it, so only the idle reading's own lag needs room.
OWN_SLACK = 0.1
MAX_AGE = 1.0  # s: a picture older than this when the model answers is not clicked on
MIN_GAP = 0.2  # s between the starts of two clicks
CALL_TIMEOUT = 30.0  # s for one read or one click
FRONT_UNKNOWN = ("after the first click the app in front could not be read, so another app coming to the front "
                 "could not be told")
AREA_SLACK = 8  # px around the control's box that its clicks may land in (the bridge holds them to it)

TOOL_SCHEMA = {
    "type": "object",
    "additionalProperties": False,
    "required": ["app", "target"],
    "properties": {
        "app": {"type": "string", "description": APP_DESCRIPTION},
        "target": {"type": "string", "description": f"The control to click each time, e.g. 'the + button' "
                                                    f"(at most {TARGET_LIMIT} characters)."},
        "max_seconds": {"type": "number", "description": f"At most this long; default {DEFAULT_SECONDS:g}, "
                                                          f"at most {MAX_SECONDS:g}."},
        "max_clicks": {"type": "integer", "description": f"At most this many clicks; default {DEFAULT_CLICKS}, "
                                                         f"at most {MAX_CLICKS}."},
        "region": {"type": "array", "items": {"type": "number"}, "minItems": 4, "maxItems": 4,
                   "description": "Only for a target with no text that shows somewhere new each time (a game's lit "
                                  "cell): [x0, y0, x1, y1] in the window picture's pixels, the whole part where it can show: all "
                                  "of the grid or game area, edges included, not only where it is now (at least 112 "
                                  "px each way, at most 60% of the window). Every click stays inside; a target that "
                                  "shows outside it ends the clicking."},
    },
}

TOOL_SCHEMA_NO_REGION = {**TOOL_SCHEMA, "properties": {k: v for k, v in TOOL_SCHEMA["properties"].items()
                                                         if k != "region"}}

CONTROL_DESCRIPTION = (
    "Click one control of an app again and again, in the same place: a counter's + button, a Next "
    "button that stays put. Before each click it reads the window with its text and checks with the "
    "local model that the control is still there and still the same: same place, same text, same "
    "text beside it, mostly the same window, same look. It stops as soon as any differs, so it does "
    "not follow a target that moves (a game's moving cell). It uses the real mouse, so the user is "
    "asked once, every time, with the control found. It stops at its limits and when the user uses "
    "the mouse or keyboard or pauses. Answers how many clicks it made and why it stopped. Not for "
    "one click: use computer_use or run_plan."
)
# With `region` the two ways are named first, the area one first: a model that read only "does not follow a target
# that moves" took it for the whole tool and clicked a game's moving cell one computer_use step at a time.
REGION_DESCRIPTION = (
    "Two ways. With `region`: keep clicking a target with no text that shows somewhere new each time (a game's "
    "lit cell): give the whole grid or game area as `region`, edges included, not only where the target is now; "
    "it clicks blocks like the first one found, only inside that part of the window, and the user is shown the "
    "part when asked. Without `region`: "
)
_STAYS_PUT = "so it does not follow a target that moves (a game's moving cell)"
_CONTROL_WITH_REGION = CONTROL_DESCRIPTION.replace(_STAYS_PUT, "so without `region` it does not follow a target that moves")
TOOL_DESCRIPTION = REGION_DESCRIPTION + _CONTROL_WITH_REGION[0].lower() + _CONTROL_WITH_REGION[1:]


CONTROL_SECTION = f"""

## watch_and_click: repeat a click on one control that stays put

`watch_and_click(app, target)` clicks the control `target` describes (at most {TARGET_LIMIT} characters),
again and again in the same place, checking before each click that it is still the same control.
Not for one click, and not for a target that moves. The user is asked once, with the control it
found. It stops at `max_seconds` (default {DEFAULT_SECONDS:g}, at most {MAX_SECONDS:g}) or `max_clicks` (default
{DEFAULT_CLICKS}, at most {MAX_CLICKS}), when the user uses the mouse or keyboard, and when the control
changes or moves: read the app then, rather than starting it again.
"""
REGION_SECTION = """For a target with no text that shows somewhere new each time (a game's lit cell), give `region=[x0, y0, x1, y1]`:
the whole part of the window it can show in: all of the grid or game area, its last row and column included, not
only where the target is now, since a target that shows outside the region ends the clicking (at least 112 px each
way, at most 60% of the window). It then clicks blocks of
the same colour and size as the first one found, only inside that part, and stops when the window around it
changes, something comes over it, or the target stops showing.
"""
# With `region` the heading and the opening name both ways, the area one first (see REGION_DESCRIPTION).
PROMPT_SECTION = f"""

## watch_and_click: keep clicking a target, in an area or on one control that stays put

Two ways. With `region`, a target that shows somewhere new each time; use it rather than clicking such a target
again and again with computer_use. {REGION_SECTION}
Without `region`, `watch_and_click(app, target)` clicks the control `target` describes (at most {TARGET_LIMIT}
characters), again and again in the same place, checking before each click that it is still the same control.
Not for one click, and without `region` not for a target that moves. The user is asked once, with the control it
found. It stops at `max_seconds` (default {DEFAULT_SECONDS:g}, at most {MAX_SECONDS:g}) or `max_clicks` (default
{DEFAULT_CLICKS}, at most {MAX_CLICKS}), when the user uses the mouse or keyboard, and when the control
changes or moves: read the app then, rather than starting it again.
"""
# Said after a control-mode run that ended on a changed or moved control, where `region` is offered.
MOVED_HINT = (" If the target shows somewhere new each time (a game's moving cell), call watch_and_click again "
              "with `region` around where it shows, rather than clicking it with computer_use.")


def offered(region: bool) -> tuple[dict, str, str]:
    """The tool's schema, description and prompt text, with ``region`` or without it (where the app in front
    cannot be read, the area mode cannot run, so it is not offered)."""
    if region:
        return TOOL_SCHEMA, TOOL_DESCRIPTION, PROMPT_SECTION
    return TOOL_SCHEMA_NO_REGION, CONTROL_DESCRIPTION, CONTROL_SECTION


@dataclass
class Clicked:
    """What one watch_and_click did: the text for the model and a record for the run log."""

    text: str
    clicks: int = 0
    ended: str = ""  # why it ended: refused, limit_seconds, limit_clicks, stopped, paused, user_input, no_picture, ...
    record: dict = field(default_factory=dict)


Authorize = Callable[..., Awaitable[str | None]]
Call = Callable[[str, dict], Awaitable[Any]]


class InputWatch(Protocol):
    """Whether you used the mouse or keyboard apart from this loop's own clicks: ``input_watch()``.

    ``started`` when the loop begins (your answer to the question does not count), ``acting`` and
    ``acted`` around each click.
    """

    def started(self, grace: float | None = None) -> None: ...

    def acting(self) -> None: ...

    def acted(self) -> None: ...

    def user_active(self) -> bool: ...

    def readable(self) -> bool:
        """Whether the desktop's input can be read here at all."""


class LoopInput(HandsOff):
    def started(self, grace: float | None = None) -> None:
        """The loop began: input within ``grace`` s (the bridge's own by default) is the answer's own."""
        super().started()
        if grace is not None:
            self._grace_until = self._clock() + grace  # and the chain from the start ends with it

    def readable(self) -> bool:
        return self._read() is not None


def input_watch(idle) -> LoopInput:
    """The input check for one loop: the bridge's ``HandsOff`` on the desktop's idle time, with ``OWN_SLACK``."""
    return LoopInput(idle, own_slack=OWN_SLACK)


def click_code(app: str | int, x: float, y: float, window: int | None = None) -> str:
    """The one click the agreement covers: at (x, y) of the picture of ``window`` (none: only for the probe)."""
    which = "" if window is None else f", window={int(window)}"
    return f"computer.click(target={app_handle(app)}.point(({x:g}, {y:g}){which}))"


Read = Callable[..., Awaitable[tuple[Frame, dict] | str]]


class TextFrames:
    """One driver call per look: the window's picture and its text lines, from the same read.

    The driver delivers the picture of every read a call makes, with its caption, and the call
    prints the text lines after a marker made anew for each call (``point_check``).
    """

    TITLE = "Look at the app"

    def __init__(self, call: Call, authorize: Authorize, clock: Callable[[], float] = time.monotonic):
        self._call = call
        self._authorize = authorize
        self._clock = clock

    async def __call__(self, app: str | int, window: int | None = None) -> tuple[Frame, dict] | str:
        """The look, its time being when it was asked for (what is clicked is at most that old plus the wait)."""
        mark = new_mark()
        code = check_code(app, mark, window)
        asked = self._clock()
        note = await self._authorize(self.TITLE, code)
        if note is not None:
            return note
        try:
            result = await asyncio.wait_for(self._call("computer_use", {"title": self.TITLE, "code": code}),
                                            CALL_TIMEOUT)
        except TimeoutError:
            return f"the driver did not answer within {CALL_TIMEOUT:g} s"
        if getattr(result, "isError", False) and ambiguous(_text(result)):
            return await explain(self._call, self._authorize, app)
        frame = frame_from_result(result, asked)
        if isinstance(frame, str):
            return frame
        found = parse(result, mark)
        if found is None:
            return "the driver's reply had no text recognition lines for the picture"
        return frame, found


class WatchAndClick:
    def __init__(
        self,
        read: Read,
        backend: Backend,
        step: Call,
        authorize: Authorize,
        *,
        watch: InputWatch | None,
        holds: Callable[[], int],
        run: Callable[..., Awaitable] = asyncio.to_thread,
        clock: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
        min_score: float = MIN_SCORE,
        front: Callable[[], int | None] | None = None,
        revoke: Callable[[Agreement], None] = lambda agreement: None,
        user_moved: Callable[[], None] | None = None,
        preview: Callable[..., str | None] | None = area_preview,
        system: str | None = None,
        desk=None,
        hands_busy: Callable[[Agreement, float], Awaitable[str | None]] | None = None,
        hands_free: Callable[[Agreement], None] | None = None,
        frames=None,
        on_cycle: Callable[[dict], None] | None = None,
    ):
        """``desk``, ``hands_busy``, ``hands_free``, ``frames`` and ``on_cycle`` are for the area mode alone
        (``AreaClicker``)."""
        self._read = read
        self._backend = backend
        self._step = step
        self._authorize = authorize
        self._watch = watch
        self._holds = holds
        self._run = run
        self._clock = clock
        self._sleep = sleep
        self._min_score = min_score
        self._front = front
        self._system = system
        self._in_front: int | None = None
        self._revoke = revoke
        self._user_moved = user_moved
        self._last_click: float | None = None
        self._area = AreaClicker(read, backend, step, authorize, watch=watch, holds=holds, front=front,
                                 revoke=revoke, user_moved=user_moved, run=run, clock=clock, sleep=sleep,
                                 preview=preview, system=system, desk=desk, hands_busy=hands_busy,
                                 hands_free=hands_free, frames=frames, on_cycle=on_cycle)
        self._record_now: dict | None = None

    def partial(self) -> dict | None:
        """The record of the call in progress (or the last one), which a cancelled call never returns."""
        return self._record_now

    async def __call__(self, arguments: object) -> Clicked:
        self._record_now = self._area.last_record = None
        read = _arguments(arguments)
        if isinstance(read, str):
            return Clicked(f"Not run: {read}.", ended="invalid")
        app, target, seconds, most, region = read
        if self._watch is None or not self._watch.readable():
            return Clicked("Not run: watch_and_click cannot read when you last used the mouse or keyboard here, so "
                           "it could not stop for them.", ended="unsafe", record={"result": "unsafe"})
        if region is not None:
            try:
                done = await self._area(app, target, region, seconds, most, click_code,
                                        f"Click {quoted(target)} in {app} repeatedly, inside an area")
            finally:
                self._record_now = self._area.last_record
            return Clicked(done.text, done.clicks, done.ended, done.record)
        record: dict = {"target_len": len(target), "max_seconds": seconds, "max_clicks": most, "cycles": []}
        self._record_now = record
        title = f"Click {quoted(target)} in {app} repeatedly"
        note = await self._authorize(title, click_code(app, 0, 0), probe=True)
        if note is not None:  # Private mode, dry run, guide: nothing is read or run for a click that cannot happen
            record.update(clicks=0, ended="refused")
            return Clicked(note, ended="refused", record=record)
        first: dict = {}
        record["first"] = first
        found = await self._look(app, target, first)
        if isinstance(found[0], str):
            return self._ended(found, record)
        view, x, y, window = found
        asked = control(view, x, y)
        if isinstance(asked, str):
            return self._ended(("edge", asked), record)
        first["text"] = bool(asked.text)
        box = asked.box
        allowed = (box[0] - AREA_SLACK, box[1] - AREA_SLACK, box[2] + AREA_SLACK, box[3] + AREA_SLACK)
        if touches(allowed, buttons_corner(view.content, view.scale, self._system)):
            return self._ended(("buttons", "it is at the window's own close, minimize and zoom buttons"), record)
        # The agreement: the bridge holds every click to this control's box (with AREA_SLACK), this app, the count and
        # the time, and keeps it until a pause, a stop, a new instruction, the loop's end or the task's.
        token = Agreement(app, allowed, most, float("inf"), self._clock, window=window[0])
        question = (f"Click {quoted(target)} in {app} at ({x}, {y}), where the picture shows {asked.describe()}, "
                    f"up to {most} times within {seconds:g} s. This is the local model's best candidate (it "
                    "gives one even when the target is not there). It clicks only this control, in this place, "
                    "and stops when it changes or you use the mouse or keyboard")
        note = await self._authorize(question, click_code(app, x, y, window[0]), always_ask=True, repeat=token)
        if note is not None:
            record.update(clicks=0, ended="refused")
            return Clicked(note, ended="refused", record=record)
        holds = self._holds()
        self._watch.started(grace=GRACE)  # your input from half a second after the yes on is yours, as in the area mode
        self._last_click = None
        self._in_front = None
        record["front_checked"] = self._front is not None and self._front() is not None
        started = self._clock()
        token.until = started + seconds
        try:
            return await self._control(app, target, asked, (window, view.content), token, holds, started, seconds,
                                       most, record)
        finally:
            self._revoke(token)

    async def _control(self, app, target, asked, window, token, holds, started, seconds, most, record) -> Clicked:
        (number, title), size = window
        clicks, ended, detail, stale = 0, "", "", 0
        kept: Control | None = None
        try:
            while True:
                if clicks >= most:
                    ended = "limit_clicks"
                    break
                if self._clock() - started >= seconds:
                    ended = "limit_seconds"
                    break
                if self._holds() != holds:
                    ended = "paused"
                    break
                if self._watch.user_active():
                    ended = "user_input"
                    break
                cycle: dict = {}
                record["cycles"].append(cycle)
                found = await self._look(app, target, cycle, number)
                if isinstance(found[0], str):
                    ended, detail = found
                    break
                view, x, y, seen_window = found
                if seen_window != (number, title) or view.content != size:
                    ended, detail = "window_changed", "its title or size is not the one asked about"
                    break
                if kept is None:  # the first look after the yes: still the control asked about?
                    why = differs(asked, view, x, y, cycle)
                    if why is not None:
                        ended, detail = "changed_while_asked", why
                        break
                    taken = control(view, x, y)
                    if isinstance(taken, str):
                        ended, detail = "edge", taken
                        break
                    kept = taken
                else:
                    why = differs(kept, view, x, y, cycle)
                    if why is not None:
                        ended, detail = "changed", why
                        break
                ended, detail = await self._click(app, target, view.frame, x, y, cycle, holds, started + seconds,
                                                  token, number)
                if ended == "stale":
                    stale += 1
                    if stale < 2:
                        ended = detail = ""
                        continue
                    ended = "too_slow"
                if ended:
                    break
                stale = 0
                clicks += 1
        except asyncio.CancelledError:
            record.update(clicks=clicks, ended="stopped", seconds=round(self._clock() - started, 3))
            raise
        if ended == "user_input" and self._user_moved is not None:
            self._user_moved()  # as the bridge does for any step: the run pauses for you
        elapsed = self._clock() - started
        record.update(clicks=clicks, ended=ended, seconds=round(elapsed, 3))
        text = f"Clicked {quoted(target)} {clicks} times in {elapsed:.1f} s; stopped: {_WHY[ended]}"
        return Clicked(text + (f" ({detail})." if detail else "."), clicks, ended, record)

    def _ended(self, found: tuple, record: dict) -> Clicked:
        ended, detail = found
        record.update(clicks=0, ended=ended)
        return Clicked(f"Not run: {_WHY[ended]} ({detail}).", ended=ended, record=record)

    async def _look(self, app: str, target: str, cycle: dict, window: int | None = None) -> tuple:
        """A picture of ``window`` (none: the driver's pick) with its text lines and the model's point in it:
        (seen, x, y, (window number, title)), or an end reason and detail."""
        started = self._clock()
        got = await (self._read(app) if window is None else self._read(app, window=window))
        cycle["frame_ms"] = round((self._clock() - started) * 1000, 1)
        if isinstance(got, str):
            return "no_picture", got
        frame, found = got
        why = unusable(frame)
        if why is not None:
            return "no_picture", why
        which = window_of(frame.caption)
        if which is None:
            return "no_picture", "the picture does not say which window it is of"
        try:
            image = decode(frame.data)
        except Unreadable as error:
            return "no_picture", str(error)
        view = seen(frame, image, found)
        if isinstance(view, str):
            return "no_text", view
        started = self._clock()
        point = await locate_with(self._backend, image, target, self._run, cycle)
        cycle["model_ms"] = round((self._clock() - started) * 1000, 1)
        if isinstance(point, str):
            return "model", point
        cycle["confidence"] = round(point.confidence, 3)
        if not frame.holds(point.x, point.y):
            return "outside", "the model answered a point outside the window's picture"
        if point.confidence < self._min_score:  # a guess is not clicked, let alone again and again
            return "not_found", f"score {point.confidence:.2f}, below the {self._min_score:g} it needs"
        return view, round(point.x), round(point.y), which

    async def _click(self, app: str, target: str, frame: Frame, x: int, y: int, cycle: dict, holds: int,
                     until: float, token: Agreement, window: int) -> tuple[str, str]:
        """One click, through the bridge with the agreement; an end reason and its detail when it must stop instead."""
        if self._last_click is not None:
            wait = self._last_click + MIN_GAP - self._clock()
            if wait > 0:
                await self._sleep(wait)
        # Checked again just before the click: the look and the model took time.
        if self._holds() != holds:
            return "paused", ""
        if self._watch.user_active():
            return "user_input", ""
        now = self._clock()
        if now >= until:
            return "limit_seconds", ""
        age = now - frame.taken_at
        cycle["age_ms"] = round(age * 1000, 1)
        if age > MAX_AGE:
            return "stale", f"the picture was {age:.1f} s old when the model answered"
        if self._last_click is not None and self._in_front is None:
            return "front_unknown", FRONT_UNKNOWN
        if self._in_front is not None and self._front() != self._in_front:
            return "front_changed", ""
        code = click_code(app, x, y, window)
        title = f"Click {quoted(target)}"
        note = await self._authorize(title, code, repeat=token)
        if note is not None:
            return "held", note
        self._watch.acting()
        started = self._last_click = self._clock()
        try:
            result = await asyncio.wait_for(self._step("computer_use", {"title": title, "code": code}), CALL_TIMEOUT)
        except TimeoutError:
            return "driver_timeout", f"the click did not finish within {CALL_TIMEOUT:g} s"
        finally:
            self._watch.acted()
        cycle["click_ms"] = round((self._clock() - started) * 1000, 1)
        if getattr(result, "isError", False):
            return "click_failed", _text(result)
        if self._in_front is None and self._front is not None:
            self._in_front = self._front()  # the first click brought the app forward, as you were told
        return "", ""


_WHY = {
    "limit_seconds": "the time limit",
    "limit_clicks": "the click limit",
    "paused": "the run was paused",
    "user_input": "you used the mouse or keyboard",
    "front_changed": "another app came to the front",
    "front_unknown": "the app in front cannot be read, so it stops after one click",
    "window_changed": "the window is not the one asked about any more",
    "buttons": "the target is at the window's own buttons",
    "held": "the bridge did not let the next click run",
    "no_picture": "no usable picture of the window",
    "no_text": "the same control cannot be told here",
    "outside": "the target was not found inside the window",
    "click_failed": "a click failed",
    "driver_timeout": "the driver did not answer in time",
    "model": "the local model could not answer",
    "not_found": "the model was not confident the target is there",
    "too_slow": "the model answered too late for the picture it looked at, twice",
    "changed_while_asked": "the control changed while you were asked, so nothing was clicked",
    "changed": "the control changed or moved",
    "edge": "the target is too near the window's edge to keep its look",
}


def _arguments(arguments: object) -> tuple[str | int, str, float, int, object] | str:
    if isinstance(arguments, str):
        try:
            arguments = json.loads(arguments)
        except ValueError:
            return "the arguments must be one JSON object"
    if not isinstance(arguments, dict):
        return "the arguments must be one object"
    app, target = selector(arguments.get("app")), arguments.get("target")
    if app is None or not isinstance(target, str) or not target.strip():
        return "watch_and_click needs `app` (a name, or an app_id number) and a non-empty `target`"
    seconds = arguments.get("max_seconds", DEFAULT_SECONDS)
    most = arguments.get("max_clicks", DEFAULT_CLICKS)
    if isinstance(seconds, bool) or not isinstance(seconds, (int, float)) or not 0 < seconds:
        return "max_seconds must be a positive number"
    if isinstance(most, bool) or not isinstance(most, int) or most < 1:
        return "max_clicks must be a whole number from 1"
    if len(target.strip()) > TARGET_LIMIT:
        return f"`target` must be at most {TARGET_LIMIT} characters"
    return app, target.strip(), min(float(seconds), MAX_SECONDS), min(most, MAX_CLICKS), arguments.get("region")


def _text(result: Any) -> str:
    blocks = getattr(result, "content", None) or []
    text = " ".join(getattr(block, "text", "") or "" for block in blocks)
    return " ".join(text.split())[:300]
