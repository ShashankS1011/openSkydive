"""``always_ask``: repeated clicking that holds your mouse and keyboard is asked about even with confirmations off."""

from openskydive_bridge.gate import Decision, Gate, OutOfScope
from openskydive_bridge.scope import EveryApp, OneApp

from .test_session import TAKE_OVER, Overlay, Scripted, event

HOLD = ("Click the star repeatedly", 'computer.click(target=computer.app("Game").point((40, 30)))')
LOOK = ("Look at the app", 'computer.app("Game").read(view="image")')


def test_the_gate_asks_whatever_the_confirmation_settings():
    for confirm, confirm_all in ((False, False), (True, False), (False, True)):
        gate = Gate("act", EveryApp(), confirm=confirm, confirm_all=confirm_all)
        assert gate.check(*HOLD, always_ask=True) is Decision.CONFIRM


def test_without_it_nothing_changes():
    assert Gate("act", EveryApp(), confirm=False).check(*HOLD) is Decision.ALLOW
    assert Gate("act", EveryApp()).check(*HOLD) is Decision.CONFIRM


def test_it_never_lets_more_through():
    assert Gate("dry", EveryApp()).check(*HOLD, always_ask=True) is Decision.REFUSE
    assert isinstance(Gate("act", OneApp("Game")).check(*HOLD, always_ask=True), OutOfScope)
    # A read is not input: nothing to ask.
    assert Gate("act", EveryApp(), confirm=False).check(*LOOK, always_ask=True) is Decision.ALLOW


async def test_with_confirmations_off_the_user_is_asked_to_hand_over_the_mouse():
    answers = []

    async def run(on_event, authorize):
        answers.append(await authorize(*TAKE_OVER, always_ask=True))
        return "done"

    overlay = Overlay(Scripted(run), confirm=False)
    await overlay.start()
    await overlay.until("confirm")
    assert overlay.of("confirm") == [
        event("confirm", id="c1", question="Take over your mouse and keyboard to click Save?", allow="Take over"),
    ]
    await overlay.send("answer", task="t1", id="c1", allow=True)
    await overlay.until("done")
    assert answers == [None]


async def test_a_no_means_it_does_not_run():
    answers = []

    async def run(on_event, authorize):
        answers.append(await authorize(*TAKE_OVER, always_ask=True))
        return "done"

    overlay = Overlay(Scripted(run), confirm=False)
    await overlay.start()
    await overlay.until("confirm")
    await overlay.send("answer", task="t1", id="c1", allow=False)
    await overlay.until("done")
    assert answers[0] is not None and "Skip" in answers[0]


# --- the agreement for repeated clicks (``repeat``) and the gate-only question (``probe``) -------------------------

CLICK = 'computer.click(target=computer.app("Wizard").point((195, 214), window=0))'


def authorizer_for(confirm=False, pictures=True, foreground=None):
    from openskydive_bridge.arbiter import Arbiter
    from openskydive_bridge.authorizer import Authorizer
    from openskydive_bridge.confirmation import Confirmations
    from openskydive_bridge.run import Run

    confirmations, questions = Confirmations(), []

    def emit(event):
        if event.type == "confirm":
            questions.append(event.fields["question"])
            confirmations.answer(event.fields["id"], True)

    run = Run("t1", emit)
    arbiter = Arbiter(lambda: confirmations.waiting)
    arbiter.begin(run.say)
    authorizer = Authorizer(run, Gate("act", EveryApp(), confirm=confirm), confirmations, arbiter,
                            on_refused=lambda title, code: None, pictures=pictures, foreground=foreground)
    return authorizer, arbiter, questions


def agreement(clicks=10, until=1e9, clock=lambda: 0.0, app="Wizard", area=(150, 180, 250, 260), window=0):
    from openskydive_bridge.authorizer import Agreement

    return Agreement(app, area, clicks, until, clock, window=window)


def click(x, y, app='"Wizard"', window="0"):
    return f"computer.click(target=computer.app({app}).point(({x}, {y}), window={window}))"


async def test_later_clicks_of_the_agreement_are_not_asked_about_even_with_confirmations_on():
    authorizer, _, questions = authorizer_for(confirm=True)
    token = agreement()
    assert await authorizer("Click Next repeatedly", CLICK, always_ask=True, repeat=token) is None
    for _ in range(3):
        assert await authorizer("Click Next", CLICK, repeat=token) is None
        assert authorizer._step == CLICK  # noqa: SLF001 - noted as the step that takes over, as any asked one
        authorizer.step_ended("tool_result", {"result": "A desktop input event was sent."})
    assert len(questions) == 1 and not authorizer._missed and token.used == 3  # noqa: SLF001


async def test_a_pause_ends_the_agreement_even_one_already_resumed():
    from openskydive_bridge.arbiter import pause_button, resume_button
    from openskydive_bridge.authorizer import REPEAT_ENDED

    authorizer, arbiter, questions = authorizer_for()
    token = agreement()
    assert await authorizer("Click Next repeatedly", CLICK, always_ask=True, repeat=token) is None
    assert await authorizer("Click Next", CLICK, repeat=token) is None
    arbiter.signal(pause_button("Paused"))
    arbiter.signal(resume_button())
    assert await authorizer("Click Next", CLICK, repeat=token) == REPEAT_ENDED
    assert len(questions) == 1


async def test_the_agreement_covers_its_app_inside_its_area_edges_included_and_nothing_else():
    from openskydive_bridge.authorizer import REPEAT_ENDED

    authorizer, _, _ = authorizer_for()
    token = agreement()
    assert await authorizer("Click Next repeatedly", CLICK, always_ask=True, repeat=token) is None
    assert await authorizer("Click", click(150, 180), repeat=token) is None  # a corner of the area
    assert await authorizer("Click", click(250.0, 260.0), repeat=token) is None  # the other
    assert await authorizer("Click", click(251, 200), repeat=token) == REPEAT_ENDED  # 1 px outside
    assert await authorizer("Click", click(200, 179.5), repeat=token) == REPEAT_ENDED
    assert await authorizer("Click", click(200, 200, app='"Other"'), repeat=token) == REPEAT_ENDED
    assert await authorizer("Click", click(200, 200, app="7"), repeat=token) == REPEAT_ENDED  # an app id, not the name
    for code in ('computer.type_text("x")',
                 'computer.click(target=computer.app("Wizard").point((200, 200), window=0), count=2)',
                 'computer.click(target=computer.app("Wizard").point((200, 200), window=0)); computer.type_text("x")',
                 'computer.click(at=(200, 200))', 'computer.app("Wizard").click(at=(200, 200))'):
        assert await authorizer("Other", code, repeat=token) == REPEAT_ENDED, code
    assert await authorizer("Click", CLICK, repeat=agreement()) == REPEAT_ENDED  # another agreement never asked about
    authorizer.ended(stopped=False)
    assert await authorizer("Click", CLICK, repeat=token) == REPEAT_ENDED


async def test_the_agreement_covers_only_clicks_on_its_window_named_in_the_code():
    """R3: the window the loop reads is in the agreement; a click on another window, or naming none, is not run."""
    from openskydive_bridge.authorizer import REPEAT_ENDED, agreed_click

    authorizer, _, _ = authorizer_for()
    token = agreement(window=3)
    assert await authorizer("Click repeatedly", click(200, 200, window="3"), always_ask=True, repeat=token) is None
    assert agreed_click(click(200, 200, window="3")) == ("Wizard", 200.0, 200.0, 3)
    assert await authorizer("Click", click(200, 200, window="3"), repeat=token) is None
    missing = 'computer.click(target=computer.app("Wizard").point((200, 200)))'
    for code in (click(200, 200, window="4"), missing, click(200, 200, window="True"), click(200, 200, window='"3"'),
                 click(200, 200, window="3.0"), click(200, 200, window="ref"), click(200, 200, window="-3 + 6"),
                 'computer.click(target=computer.app("Wizard").point((200, 200), window=3, scale=1))',
                 'computer.click(target=computer.app("Wizard").point((200, 200), 3))'):
        assert agreed_click(code) is None or agreed_click(code)[3] != 3, code
        assert await authorizer("Click", code, repeat=token) == REPEAT_ENDED, code
    assert token.used == 1  # the one allowed after the question


async def test_the_one_asked_about_must_be_covered_too_and_is_not_asked_otherwise():
    from openskydive_bridge.authorizer import REPEAT_ENDED

    authorizer, _, questions = authorizer_for()
    token = agreement()
    assert await authorizer("Click repeatedly", click(10, 10), always_ask=True, repeat=token) == REPEAT_ENDED
    assert questions == [] and token.used == 0


async def test_an_app_id_agreement_covers_that_id_only():
    authorizer, _, _ = authorizer_for()
    token = agreement(app=9)
    assert await authorizer("Click repeatedly", click(200, 200, app="9"), always_ask=True, repeat=token) is None
    assert await authorizer("Click", click(200, 200, app='"9"'), repeat=token) is not None  # a name "9" is not app 9


async def test_the_agreement_counts_its_clicks_and_ends_at_its_time():
    from openskydive_bridge.authorizer import REPEAT_ENDED

    now = [0.0]
    authorizer, _, _ = authorizer_for()
    token = agreement(clicks=3, until=5.0, clock=lambda: now[0])
    assert await authorizer("Click repeatedly", CLICK, always_ask=True, repeat=token) is None
    for _ in range(3):
        assert await authorizer("Click", CLICK, repeat=token) is None
    assert await authorizer("Click", CLICK, repeat=token) == REPEAT_ENDED  # the fourth: three were agreed to
    timed = agreement(until=5.0, clock=lambda: now[0])
    assert await authorizer("Click repeatedly", CLICK, always_ask=True, repeat=timed) is None
    now[0] = 5.0
    assert await authorizer("Click", CLICK, repeat=timed) == REPEAT_ENDED


async def test_revoke_and_a_new_instruction_end_the_agreement_at_once():
    from openskydive_bridge.authorizer import REPEAT_ENDED

    authorizer, _, _ = authorizer_for()
    one, two = agreement(), agreement()
    assert await authorizer("Click repeatedly", CLICK, always_ask=True, repeat=one) is None
    assert await authorizer("Click repeatedly", CLICK, always_ask=True, repeat=two) is None
    authorizer.revoke(one)
    assert await authorizer("Click", CLICK, repeat=one) == REPEAT_ENDED
    assert await authorizer("Click", CLICK, repeat=two) is None
    authorizer.revoke_all()
    assert await authorizer("Click", CLICK, repeat=two) == REPEAT_ENDED


async def test_a_new_instruction_to_the_jiuwen_agent_revokes_the_agreements():
    from openskydive_bridge.authorizer import REPEAT_ENDED
    from openskydive_bridge.jiuwen_agent import JiuwenAgent

    authorizer, _, _ = authorizer_for()
    token = agreement()
    assert await authorizer("Click repeatedly", CLICK, always_ask=True, repeat=token) is None
    agent = JiuwenAgent({})
    agent._authorize = authorizer  # noqa: SLF001 - the bridge's Authorizer, as a run binds it
    agent._steering.started()  # noqa: SLF001 - a run is going on
    assert agent.steer("stop clicking")
    assert await authorizer("Click", CLICK, repeat=token) == REPEAT_ENDED


async def test_a_probe_asks_nothing_and_notes_nothing():
    from openskydive_bridge.scope import OneApp

    authorizer, _, questions = authorizer_for(confirm=True)
    assert await authorizer("Click", CLICK, probe=True, always_ask=True) is None
    assert questions == [] and authorizer._step is None  # noqa: SLF001
    authorizer._gate = Gate("act", OneApp("Wizard"))  # noqa: SLF001 - Private mode
    assert "Private mode" in await authorizer("Click", CLICK, probe=True)


async def test_a_question_with_a_picture_shows_it_and_the_windows_text_and_the_assistants_words_apart():
    from openskydive_bridge.authorizer import valid_preview

    authorizer, _, questions = authorizer_for()
    events = []
    shown_to = authorizer._run._emit  # noqa: SLF001

    def emit(event):
        events.append(event)
        shown_to(event)

    authorizer._run._emit = emit  # noqa: SLF001
    picture = "data:image/png;base64,iVBORw0KGgo="
    assert await authorizer("Click repeatedly", CLICK, always_ask=True, repeat=agreement(), preview=picture,
                            screen_text=["Score 12"], target="the <b>lit</b> cell") is None
    confirm = next(e.fields for e in events if e.type == "confirm")
    assert confirm["preview"] == picture and confirm["screen_text"] == ["Score 12"]
    assert confirm["target"] == "the <b>lit</b> cell" and "lit" not in confirm["question"]
    assert not valid_preview("data:image/png;base64,")  # an empty picture is not one


async def test_a_question_whose_picture_cannot_be_shown_is_not_asked():
    from openskydive_bridge.authorizer import PICTURE_NOT_MADE, PICTURE_NOT_SHOWN

    good = "data:image/png;base64,iVBORw0KGgo="
    for options in ({"preview": "data:image/png;base64,"}, {"preview": "data:image/svg+xml;base64,PHN2Zz4="},
                    {"preview": "https://example.com/a.png"}, {"preview": good, "screen_text": ["x" * 81]},
                    {"preview": good, "screen_text": ["a"] * 9}, {"preview": good, "target": ""},
                    {"preview": good, "target": "x" * 201}, {"screen_text": ["Score"]}, {"target": "the cell"}):
        authorizer, _, questions = authorizer_for()
        token = agreement()
        assert await authorizer("Click", CLICK, always_ask=True, repeat=token, **options) == PICTURE_NOT_MADE, options
        assert questions == [] and await authorizer("Click", CLICK, repeat=token) is not None
    authorizer, _, questions = authorizer_for(pictures=False)  # an overlay that does not show pictures
    assert await authorizer("Click", CLICK, always_ask=True, repeat=agreement(), preview=good) == PICTURE_NOT_SHOWN
    assert questions == []


async def test_a_question_whose_text_the_scrub_would_lengthen_past_its_limits_is_not_asked():
    from openskydive_bridge.authorizer import PICTURE_NOT_MADE
    from openskydive_bridge.redact import Redactor

    good = "data:image/png;base64,iVBORw0KGgo="
    key = "ab12cd34"  # "[redacted]" is two characters longer
    scrub = Redactor((key,)).scrub
    for options in ({"screen_text": ["x" * 72 + key]}, {"target": "y" * 192 + key}):
        authorizer, _, questions = authorizer_for()
        authorizer.scrub = scrub
        token = agreement()
        assert await authorizer("Click", CLICK, always_ask=True, repeat=token, preview=good, **options) == PICTURE_NOT_MADE
        assert questions == []
    # One character less and the scrubbed line is 80, the target 200: asked.
    authorizer, _, questions = authorizer_for()
    authorizer.scrub = scrub
    assert await authorizer("Click", CLICK, always_ask=True, repeat=agreement(), preview=good,
                            screen_text=["x" * 70 + key], target="y" * 190 + key) is None
    assert len(questions) == 1


# --- where a click of repeated clicking left the front app: read off the loop's path, waited for before the next ---

class SlowFront:
    """A front app read that waits for ``go`` (the subprocess on macOS), from whatever thread asks."""

    def __init__(self, app=7):
        import threading

        self.app, self.go, self.reads, self.brought_back = app, threading.Event(), [], []

    def front(self):
        import threading

        self.reads.append(threading.current_thread().name)
        assert self.go.wait(5)
        return self.app

    def bring_back(self, app):
        self.brought_back.append(app)
        return True

    def name(self, app):
        return "App"


async def test_a_loop_clicks_front_read_runs_off_its_path_and_the_next_click_waits_for_it():
    import asyncio

    front = SlowFront()
    front.go.set()
    authorizer, _, _ = authorizer_for(foreground=front)
    token = agreement()
    assert await authorizer("Click Next repeatedly", CLICK, always_ask=True, repeat=token) is None
    assert await authorizer("Click Next", CLICK, repeat=token) is None
    front.go.clear()
    reads = len(front.reads)
    authorizer.step_ended("tool_result", {"result": "A desktop input event was sent."})  # returns before the read
    nxt = asyncio.ensure_future(authorizer("Click Next", CLICK, repeat=token))
    await asyncio.sleep(0.05)
    assert not nxt.done()  # the next click is not allowed before the read is in
    front.go.set()
    assert await asyncio.wait_for(nxt, 2) is None
    assert front.reads[reads].startswith("front-app") and authorizer._agent_app == 7  # noqa: SLF001
    assert authorizer._noting is None  # noqa: SLF001


async def test_a_failed_read_off_the_path_is_the_same_none_as_before():
    class Fails(SlowFront):
        def front(self):
            raise OSError("lsappinfo")

    authorizer, _, _ = authorizer_for(foreground=Fails())
    authorizer._foreground.go.set()  # noqa: SLF001
    token = agreement()
    assert await authorizer("Click Next repeatedly", CLICK, always_ask=True, repeat=token) is None
    assert await authorizer("Click Next", CLICK, repeat=token) is None
    authorizer.step_ended("tool_result", {"result": "A desktop input event was sent."})
    assert await authorizer("Click Next", CLICK, repeat=token) is None
    assert authorizer._agent_app is None and not authorizer._aimed  # noqa: SLF001 - a click whose end is unread aims nothing


async def test_any_other_step_is_read_before_step_ended_returns_as_before():
    import threading

    front = SlowFront()
    front.go.set()
    authorizer, _, _ = authorizer_for(foreground=front)
    assert await authorizer("Click Next", CLICK) is None  # no agreement: an ordinary step
    authorizer.step_ended("tool_result", {"result": "A desktop input event was sent."})
    assert front.reads[-1] == threading.current_thread().name and authorizer._agent_app == 7  # noqa: SLF001
    assert authorizer._noting is None  # noqa: SLF001


async def test_giving_your_app_back_waits_for_the_read_of_where_the_loop_left_the_front_app():
    import asyncio

    front = SlowFront(app=7)
    front.go.set()
    authorizer, _, _ = authorizer_for(foreground=front)
    authorizer._user_app = 3  # noqa: SLF001 - your app, in front before the loop took over
    token = agreement()
    assert await authorizer("Click Next repeatedly", CLICK, always_ask=True, repeat=token) is None
    assert await authorizer("Click Next", CLICK, repeat=token) is None
    front.go.clear()
    authorizer.step_ended("tool_result", {"result": "A desktop input event was sent."})
    asyncio.get_running_loop().call_later(0.05, front.go.set)
    await asyncio.to_thread(authorizer.ended, False)
    assert front.brought_back == [3]  # the read said the loop left app 7 in front, and 7 is still there


async def test_a_look_during_a_loop_click_leaves_the_clicks_accounting_alone():
    """Review: the loop's background read runs while its click is in flight. Through may_look it keeps the click's
    code, so step_ended notes where the click left the front app, and a pause waits for the click to end."""
    import threading

    front = SlowFront()
    front.go.set()
    authorizer, _, _ = authorizer_for(foreground=front)
    authorizer._user_app = 3  # noqa: SLF001
    token = agreement()
    assert await authorizer("Click Next repeatedly", CLICK, always_ask=True, repeat=token) is None
    assert await authorizer("Click Next", CLICK, repeat=token) is None
    assert await authorizer.may_look('computer.app("Wizard").read(view="image")') is None  # the background read
    assert authorizer._step == CLICK  # noqa: SLF001
    authorizer.paused(by_your_input=False)
    assert front.brought_back == [] and authorizer._give_back_after_step  # noqa: SLF001 - not under the click
    authorizer.step_ended("tool_result", {"result": "A desktop input event was sent."})
    assert front.brought_back == [3] and authorizer._agent_app == 3  # noqa: SLF001 - then, after it


async def test_a_front_read_that_fails_or_is_cancelled_counts_as_none_and_never_sticks():
    import asyncio
    import concurrent.futures

    authorizer, _, _ = authorizer_for(foreground=SlowFront())
    token = agreement()
    authorizer._foreground.go.set()  # noqa: SLF001
    assert await authorizer("Click Next repeatedly", CLICK, always_ask=True, repeat=token) is None
    broken = concurrent.futures.Future()
    broken.set_exception(RuntimeError("pool"))
    authorizer._noting = (broken, CLICK, True)  # noqa: SLF001
    assert await authorizer("Click Next", CLICK, repeat=token) is None
    assert authorizer._noting is None and authorizer._agent_app is None  # noqa: SLF001
    cancelled = concurrent.futures.Future()
    cancelled.cancel()
    authorizer._noting = (cancelled, CLICK, True)  # noqa: SLF001
    assert await authorizer("Click Next", CLICK, repeat=token) is None and authorizer._noting is None  # noqa: SLF001
    authorizer._noting = (concurrent.futures.Future(), CLICK, True)  # noqa: SLF001 - never answers
    waiting = asyncio.ensure_future(authorizer("Click Next", CLICK, repeat=token))
    await asyncio.sleep(0.02)
    waiting.cancel()
    try:
        await waiting
    except asyncio.CancelledError:
        pass
    assert authorizer._noting is None  # noqa: SLF001
    assert await authorizer("Click Next", CLICK, repeat=token) is None  # later calls are not stuck
    pending = concurrent.futures.Future()
    pending.set_exception(OSError("x"))
    authorizer._noting = (pending, CLICK, True)  # noqa: SLF001
    authorizer.give_back()
    assert authorizer._noting is None  # noqa: SLF001
