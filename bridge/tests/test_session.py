import asyncio
import json

import pytest

from openskydive_bridge.fake_agent import FakeAgent
from openskydive_bridge.preamble import mode_preamble
from openskydive_bridge.protocol import Event, parse_command
from openskydive_bridge.scope import EveryApp, OneApp
from openskydive_bridge.session import Session

READ = ("Reading the window", "app.read()")
CLICK = ("Clicking Export", "app.element(3).click()")
SEND = ("Send the reply", "app.element(5).click()")
SLOW = 30


def slowly(*script):
    async def run(on_event, authorize):
        return await FakeAgent(script, step_delay=SLOW).run("", "", on_event, authorize)

    return run


def command(kind, **fields):
    parsed = parse_command(json.dumps({"dir": "command", "type": kind, **fields}))
    assert parsed is not None
    return parsed


def acting(text):
    return mode_preamble("act") + "\n\n" + text


def event(kind, **fields):
    return Event(kind, {"task": "t1", **fields})


class Overlay:
    """Stands where the app does: sends commands and collects the events."""

    def __init__(
        self, agent, confirm=True, confirm_all=False, keys_timeout=1.0, hands_off=None, watch_every=0.005, scope=EveryApp(),
        foreground=None,
    ):
        self.events = []
        self.session = Session(
            agent,
            self.events.append,
            scope=scope,
            confirm=confirm,
            confirm_all=confirm_all,
            keys_timeout=keys_timeout,
            hands_off=hands_off,
            watch_every=watch_every,
            foreground=foreground,
        )

    async def send(self, kind, **fields):
        await self.session.handle(command(kind, **fields))

    async def start(self, mode="act", task="t1"):
        await self.send("start", task=task, text="Export this report", mode=mode)

    def of(self, kind):
        return [e for e in self.events if e.type == kind]

    async def until(self, kind, count=1):
        async with asyncio.timeout(2):
            while len(self.of(kind)) < count:
                await asyncio.sleep(0.001)

    async def quiet(self):
        await asyncio.sleep(0.03)
        return list(self.events)


class Scripted:
    """An agent whose run is whatever each test needs it to be."""

    def __init__(self, *runs):
        self._runs = list(runs)
        self.conversations = []
        self.cancelled = False

    async def run(self, query, conversation_id, on_event, authorize):
        self.conversations.append((query, conversation_id))
        try:
            return await self._runs.pop(0)(on_event, authorize)
        except asyncio.CancelledError:
            self.cancelled = True
            raise


def fails(message, after=()):
    async def run(on_event, authorize):
        for title, code in after:
            on_event("tool_call", {"name": "computer_use", "arguments": {"title": title, "code": code}})
        raise RuntimeError(message)

    return run


def plays(*script):
    async def run(on_event, authorize):
        return await FakeAgent(script).run("", "", on_event, authorize)

    return run


async def test_start_thinks_then_reports_each_step_and_finishes():
    overlay = Overlay(FakeAgent([READ, CLICK]))
    await overlay.start()
    await overlay.until("done")
    assert overlay.events == [
        event("thinking"),
        event("step", n=1, title="Reading the window", dry=False),
        event("thinking"),
        event("step", n=2, title="Clicking Export", dry=False),
        event("thinking"),
        event("done", summary="Finished all 2 steps", steps=2),
    ]


async def test_start_returns_while_the_agent_is_still_working():
    overlay = Overlay(FakeAgent([READ], step_delay=SLOW))
    await overlay.start()
    assert overlay.events[0] == event("thinking") and not overlay.of("done")
    await overlay.session.close()


async def test_an_agent_error_becomes_a_failure_with_its_message():
    overlay = Overlay(Scripted(fails("Couldn't find Export in Ledger")))
    await overlay.start()
    await overlay.until("failed")
    assert overlay.events[-1] == event("failed", reason="Couldn't find Export in Ledger", detail="nothing changed")


async def test_a_failure_after_input_says_something_may_have_changed():
    overlay = Overlay(Scripted(fails("The window closed", after=[CLICK])))
    await overlay.start()
    await overlay.until("failed")
    assert overlay.events[-1].fields["detail"] == "something may have changed; check the app"


async def test_a_failure_after_only_looking_says_nothing_changed():
    overlay = Overlay(Scripted(fails("The window closed", after=[READ])))
    await overlay.start()
    await overlay.until("failed")
    assert overlay.events[-1].fields["detail"] == "nothing changed"


async def test_an_error_without_a_message_still_gets_a_plain_sentence():
    overlay = Overlay(Scripted(fails("")))
    await overlay.start()
    await overlay.until("failed")
    assert overlay.events[-1].fields["reason"] == "The agent stopped unexpectedly"


async def test_a_failure_reason_is_one_line_and_never_a_traceback():
    overlay = Overlay(Scripted(fails("Model refused\nTraceback (most recent call last):\n  File x")))
    await overlay.start()
    await overlay.until("failed")
    assert overlay.events[-1].fields["reason"] == "Model refused"


async def test_the_session_can_start_again_after_a_failure():
    overlay = Overlay(Scripted(fails("No model"), plays(READ)))
    await overlay.start()
    await overlay.until("failed")
    await overlay.start(task="t2")
    await overlay.until("done")
    assert overlay.events[-1] == Event("done", {"task": "t2", "summary": "Finished all 1 steps", "steps": 1})


async def test_a_tool_transport_error_fails_the_task_once_and_ends_the_run():
    async def run(on_event, authorize):
        on_event("tool_error", {"name": "computer_use", "error": "driver exited", "effect": "possible"})
        await asyncio.sleep(0)
        on_event("tool_call", {"name": "computer_use", "arguments": {"title": "Clicking on", "code": "x"}})
        return "carried on anyway"

    agent = Scripted(run)
    overlay = Overlay(agent)
    await overlay.start()
    assert await overlay.quiet() == [
        event("thinking"),
        event("failed", reason="driver exited", detail="something may have changed; check the app"),
    ]
    assert agent.cancelled


async def test_stop_cancels_the_agent_and_says_stopped_once():
    overlay = Overlay(Scripted(slowly(READ, CLICK)))
    await overlay.start()
    await overlay.until("step")
    await overlay.send("stop", task="t1")
    await overlay.send("stop", task="t1")
    assert overlay.of("stopped") == [event("stopped")]


async def test_nothing_follows_stopped_for_that_task():
    agent = Scripted(slowly(READ, CLICK))
    overlay = Overlay(agent)
    await overlay.start()
    await overlay.until("step")
    await overlay.send("stop", task="t1")
    assert (await overlay.quiet())[-1] == event("stopped") and agent.cancelled


async def test_an_agent_that_keeps_talking_while_it_is_cancelled_is_not_heard():
    async def run(on_event, authorize):
        try:
            await asyncio.sleep(SLOW)
        finally:
            on_event("tool_result", {"name": "computer_use", "result": {}})

    overlay = Overlay(Scripted(run))
    await overlay.start()
    await asyncio.sleep(0.01)
    await overlay.send("stop", task="t1")
    assert await overlay.quiet() == [event("thinking"), event("stopped")]


async def test_stop_with_nothing_running_says_nothing():
    overlay = Overlay(FakeAgent([READ]))
    await overlay.send("stop", task="t1")
    assert overlay.events == []


async def test_stop_after_the_task_finished_says_nothing():
    overlay = Overlay(FakeAgent([READ]))
    await overlay.start()
    await overlay.until("done")
    await overlay.send("stop", task="t1")
    assert not overlay.of("stopped")


async def test_a_follow_up_continues_the_same_conversation_under_the_same_task():
    agent = Scripted(plays(READ, CLICK), plays(READ))
    overlay = Overlay(agent)
    await overlay.start()
    await overlay.until("done")
    await overlay.send("follow_up", task="t1", text="Now email it")
    await overlay.until("done", 2)
    (first_query, first_conversation), (second_query, second_conversation) = agent.conversations
    assert (first_query, second_query) == (acting("Export this report"), acting("Now email it"))
    assert first_conversation == second_conversation
    assert overlay.events[-3:] == [
        event("step", n=1, title="Reading the window", dry=False),
        event("thinking"),
        event("done", summary="Finished all 1 steps", steps=1),
    ]


async def test_separate_tasks_are_separate_conversations():
    agent = Scripted(plays(READ), plays(READ))
    overlay = Overlay(agent)
    await overlay.start(task="t1")
    await overlay.until("done")
    await overlay.start(task="t2")
    await overlay.until("done", 2)
    assert agent.conversations[0][1] != agent.conversations[1][1]


async def test_a_second_start_stops_the_first_before_it_begins():
    agent = Scripted(slowly(READ), plays(READ))
    overlay = Overlay(agent)
    await overlay.start(task="t1")
    await overlay.until("step")
    await overlay.start(task="t2")
    await overlay.until("done")
    assert overlay.events[2:4] == [event("stopped"), Event("thinking", {"task": "t2"})]
    assert [e.fields["task"] for e in overlay.events[4:]] == ["t2", "t2", "t2"]


async def test_a_dry_run_looks_but_only_shows_the_input_it_would_send():
    overlay = Overlay(FakeAgent([READ, CLICK]))
    await overlay.start(mode="dry")
    await overlay.until("done")
    assert overlay.events == [
        event("thinking"),
        event("step", n=1, title="Reading the window", dry=False),
        event("thinking"),
        event("step", n=2, title="Clicking Export", dry=True),
        event("done", summary="Finished 1 of 2 steps", steps=2),
    ]


def guidance(n, title):
    return event("guide", n=n, total=0, title=title, shape="none", x=0, y=0, w=0, h=0, label=title)


async def test_guide_mode_shows_refused_input_as_guidance_one_step_at_a_time():
    overlay = Overlay(FakeAgent([READ, ("Click File", "app.element(2).click()"), ("Click Export", "app.element(7).click()")]))
    await overlay.start(mode="guide")
    await overlay.until("done")
    assert overlay.events == [
        event("thinking"),
        event("step", n=1, title="Reading the window", dry=False),
        event("thinking"),
        guidance(1, "Click File"),
        guidance(2, "Click Export"),
        event("done", summary="Finished 1 of 3 steps", steps=1),
    ]


async def test_guidance_numbering_restarts_with_each_run():
    overlay = Overlay(Scripted(plays(CLICK), plays(CLICK)))
    await overlay.start(mode="guide")
    await overlay.until("done")
    await overlay.send("follow_up", task="t1", text="Again")
    await overlay.until("done", 2)
    assert overlay.of("guide") == [guidance(1, "Clicking Export"), guidance(1, "Clicking Export")]


async def test_acting_never_shows_guidance():
    overlay = Overlay(FakeAgent([CLICK]))
    await overlay.start(mode="act")
    await overlay.until("done")
    assert not overlay.of("guide")


@pytest.mark.parametrize("mode", ["dry", "guide"])
async def test_the_model_is_told_how_to_behave_in_a_mode_that_does_not_act(mode):
    agent = Scripted(plays(), plays())
    overlay = Overlay(agent)
    await overlay.start(mode=mode)
    await overlay.until("done")
    await overlay.send("follow_up", task="t1", text="Now email it")
    await overlay.until("done", 2)
    assert [query for query, _ in agent.conversations] == [
        mode_preamble(mode) + "\n\nExport this report", mode_preamble(mode) + "\n\nNow email it",
    ]


async def test_a_guide_hint_from_the_agent_reaches_the_overlay():
    hint = {"n": 1, "total": 2, "title": "Click Export, top right", "shape": "circle",
            "x": 1088, "y": 295, "w": 116, "h": 56, "label": "1 · Click here"}

    async def run(on_event, authorize):
        on_event("guide", hint)
        return "Showed 1 hint"

    overlay = Overlay(Scripted(run))
    await overlay.start(mode="guide")
    await overlay.until("done")
    assert overlay.events[1] == event("guide", **hint)


async def test_a_risky_step_asks_first_and_runs_when_allowed():
    overlay = Overlay(FakeAgent([SEND]))
    await overlay.start()
    await overlay.until("confirm")
    assert await overlay.quiet() == [
        event("thinking"), event("confirm", id="c1", question="Send the reply?", allow="Send"),
    ]
    await overlay.send("answer", task="t1", id="c1", allow=True)
    await overlay.until("done")
    assert overlay.events[2:] == [
        event("step", n=1, title="Send the reply", dry=False),
        event("thinking"),
        event("done", summary="Finished all 1 steps", steps=1),
    ]


async def test_a_risky_step_is_left_out_when_the_user_says_no():
    overlay = Overlay(FakeAgent([SEND]))
    await overlay.start()
    await overlay.until("confirm")
    await overlay.send("answer", task="t1", id="c1", allow=False)
    await overlay.until("done")
    assert overlay.events[2:] == [event("done", summary="Finished 0 of 1 steps", steps=0)]


async def test_an_answer_to_another_question_does_not_count():
    overlay = Overlay(FakeAgent([SEND]))
    await overlay.start()
    await overlay.until("confirm")
    await overlay.send("answer", task="t1", id="c9", allow=True)
    assert not [e for e in await overlay.quiet() if e.type == "step"]
    await overlay.session.close()


async def test_with_confirmations_off_a_risky_step_just_runs():
    overlay = Overlay(FakeAgent([SEND]), confirm=False)
    await overlay.start()
    await overlay.until("done")
    assert not overlay.of("confirm") and overlay.of("step")


async def test_stop_while_a_question_is_open_ends_the_task_and_a_late_answer_does_nothing():
    overlay = Overlay(FakeAgent([SEND]))
    await overlay.start()
    await overlay.until("confirm")
    await overlay.send("stop", task="t1")
    await overlay.send("answer", task="t1", id="c1", allow=True)
    assert (await overlay.quiet())[-1] == event("stopped")


async def test_pause_holds_the_next_step_until_resume():
    overlay = Overlay(FakeAgent([READ, CLICK], step_delay=0.01))
    await overlay.start()
    await overlay.until("step")
    await overlay.send("pause", task="t1")
    held = await overlay.quiet()
    assert event("paused", reason="Paused", resumable=True) in held and len(overlay.of("step")) == 1
    await overlay.send("resume", task="t1")
    await overlay.until("done")
    after = overlay.events[len(held):]
    assert after[0] == event("resumed") and after[1] == event("step", n=2, title="Clicking Export", dry=False)


async def test_pause_twice_says_paused_once():
    overlay = Overlay(FakeAgent([READ], step_delay=SLOW))
    await overlay.start()
    await overlay.until("step")
    await overlay.send("pause", task="t1")
    await overlay.send("pause", task="t1")
    assert len(overlay.of("paused")) == 1
    await overlay.session.close()


async def test_pause_and_resume_with_nothing_running_say_nothing():
    overlay = Overlay(FakeAgent([READ]))
    await overlay.send("pause", task="t1")
    await overlay.send("resume", task="t1")
    assert overlay.events == []


async def test_resume_without_a_pause_says_nothing():
    overlay = Overlay(FakeAgent([READ], step_delay=SLOW))
    await overlay.start()
    await overlay.send("resume", task="t1")
    assert not overlay.of("resumed")
    await overlay.session.close()


async def test_a_new_task_does_not_inherit_a_pause():
    agent = Scripted(slowly(READ), plays(READ))
    overlay = Overlay(agent)
    await overlay.start(task="t1")
    await overlay.until("step")
    await overlay.send("pause", task="t1")
    await overlay.start(task="t2")
    await overlay.until("done")
    assert overlay.events[-1] == Event("done", {"task": "t2", "summary": "Finished all 1 steps", "steps": 1})


async def test_start_uses_its_own_mode_whatever_was_set_before():
    overlay = Overlay(FakeAgent([CLICK]))
    await overlay.send("set_mode", mode="dry")
    await overlay.start(mode="act")
    await overlay.until("done")
    assert overlay.of("step") == [event("step", n=1, title="Clicking Export", dry=False)]


async def test_set_mode_applies_to_what_runs_next():
    overlay = Overlay(Scripted(plays(CLICK), plays(CLICK)))
    await overlay.start(mode="act")
    await overlay.until("done")
    await overlay.send("set_mode", mode="dry")
    await overlay.send("follow_up", task="t1", text="Again")
    await overlay.until("done", 2)
    assert overlay.of("step")[-1] == event("step", n=1, title="Clicking Export", dry=True)


async def test_set_mode_does_not_change_a_run_already_under_way():
    overlay = Overlay(FakeAgent([READ, CLICK], step_delay=0.01))
    await overlay.start(mode="act")
    await overlay.until("step")
    await overlay.send("set_mode", mode="dry")
    await overlay.until("done")
    assert overlay.of("step")[-1] == event("step", n=2, title="Clicking Export", dry=False)


async def test_closing_the_session_cancels_the_agent():
    agent = Scripted(lambda on_event, authorize: asyncio.sleep(SLOW))
    overlay = Overlay(agent)
    await overlay.start()
    await asyncio.sleep(0.01)
    await overlay.session.close()
    assert agent.cancelled


PRESS_ESC = ("Close the dialog", "computer.click(target=p)\ncomputer.press_key('escape')")
# Esc through computer takes over the keyboard, which asks first; these tests are about the Esc hold.
# The click says where the key goes: keys through computer with none are not run (see below).
NO_ASKING = False


def press_keys_then_report(order):
    """Presses Esc through the authorizer, as the real agent's rail does, and notes when it was let through."""

    async def run(on_event, authorize):
        title, code = PRESS_ESC
        assert await authorize(title, code) is None
        order.append("allowed")
        on_event("tool_call", {"name": "computer_use", "arguments": {"title": title, "code": code}})
        on_event("tool_result", {"name": "computer_use", "result": {}})
        return "Closed it"

    return run


async def test_a_step_that_presses_keys_waits_until_the_app_has_let_go_of_esc():
    order = []
    overlay = Overlay(Scripted(press_keys_then_report(order)), confirm=NO_ASKING)
    await overlay.start()
    await overlay.until("keys")
    assert overlay.of("keys") == [event("keys", active=True)]
    await asyncio.sleep(0.02)
    assert order == [], "the step ran before the app said Esc was free"
    await overlay.send("keys_ready", task="t1")
    await overlay.until("done")
    assert order == ["allowed"]
    assert overlay.of("keys") == [event("keys", active=True), event("keys", active=False)]


async def test_a_step_that_presses_keys_goes_ahead_when_the_app_never_answers():
    order = []
    overlay = Overlay(Scripted(press_keys_then_report(order)), keys_timeout=0.01, confirm=NO_ASKING)
    await overlay.start()
    await overlay.until("done")
    assert order == ["allowed"]


async def test_esc_is_handed_back_before_the_run_ends():
    async def run(on_event, authorize):
        assert await authorize(*PRESS_ESC) is None
        return "Pressed and finished without a result event"

    overlay = Overlay(Scripted(run), keys_timeout=0.01, confirm=NO_ASKING)
    await overlay.start()
    await overlay.until("done")
    kinds = [e.type for e in overlay.events]
    assert kinds.index("done") > max(i for i, k in enumerate(kinds) if k == "keys")
    assert overlay.of("keys")[-1] == event("keys", active=False)


async def test_esc_through_computer_asks_first_and_then_waits_for_the_app_to_let_go_of_esc():
    order = []
    overlay = Overlay(Scripted(press_keys_then_report(order)))
    await overlay.start()
    await overlay.until("confirm")
    assert not overlay.of("keys")
    await overlay.send("answer", task="t1", id="c1", allow=True)
    await overlay.until("keys")
    assert order == []
    await overlay.send("keys_ready", task="t1")
    await overlay.until("done")
    assert order == ["allowed"]


async def test_a_step_that_only_clicks_does_not_touch_esc():
    overlay = Overlay(FakeAgent([CLICK]))
    await overlay.start()
    await overlay.until("done")
    assert not overlay.of("keys")


async def test_keys_ready_for_another_task_is_ignored():
    order = []
    overlay = Overlay(Scripted(press_keys_then_report(order)), confirm=NO_ASKING)
    await overlay.start()
    await overlay.until("keys")
    await overlay.send("keys_ready", task="old")
    await asyncio.sleep(0.02)
    assert order == []
    await overlay.send("keys_ready", task="t1")
    await overlay.until("done")


async def test_confirm_all_asks_before_an_ordinary_click():
    overlay = Overlay(FakeAgent([CLICK]), confirm_all=True)
    await overlay.start()
    await overlay.until("confirm")


async def test_a_follow_up_the_bridge_has_no_memory_of_is_told_what_came_before():
    agent = Scripted(plays(READ))
    overlay = Overlay(agent)
    await overlay.send(
        "follow_up", task="t9", text="Now email it",
        previous_request="Export this report", previous_summary="Saved Q3-revenue.pdf to Desktop",
    )
    await overlay.until("done")
    (query, _), = agent.conversations
    assert query.endswith("\n\nNow email it")
    assert 'Earlier in this task you were asked: "Export this report"' in query
    assert 'It ended with: "Saved Q3-revenue.pdf to Desktop"' in query


async def test_a_follow_up_in_a_known_conversation_is_not_told_again():
    agent = Scripted(plays(READ), plays(READ))
    overlay = Overlay(agent)
    await overlay.start()
    await overlay.until("done")
    await overlay.send(
        "follow_up", task="t1", text="Now email it",
        previous_request="Export this report", previous_summary="Finished all 1 steps",
    )
    await overlay.until("done", 2)
    assert agent.conversations[1][0] == acting("Now email it")


class Hands:
    """Says whether you are using the mouse or keyboard, as the test sets it."""

    def __init__(self, active=False):
        self.active = active
        self.starts = 0

    def started(self):
        self.starts += 1

    def acting(self):
        pass

    def acted(self):
        pass

    def observe(self):
        pass

    def user_active(self):
        return self.active


async def test_using_the_mouse_pauses_before_a_click_and_resume_carries_on():
    hands = Hands(active=True)
    overlay = Overlay(FakeAgent([CLICK]), confirm=False, hands_off=hands)
    await overlay.start()
    held = await overlay.until("paused")
    paused = overlay.of("paused")[0]
    assert paused == event("paused", reason="Paused: you used the mouse or keyboard", resumable=True)
    assert overlay.of("step") == []
    hands.active = False
    await overlay.send("resume", task="t1")
    await overlay.until("done")
    assert overlay.of("resumed") == [event("resumed")]
    assert len(overlay.of("step")) == 1


async def test_resume_starts_a_new_grace_period():
    hands = Hands(active=True)
    overlay = Overlay(FakeAgent([CLICK]), confirm=False, hands_off=hands)
    await overlay.start()
    await overlay.until("paused")
    starts = hands.starts
    await overlay.send("resume", task="t1")
    assert hands.starts == starts + 1


async def test_looking_at_the_screen_never_pauses():
    overlay = Overlay(FakeAgent([READ]), confirm=False, hands_off=Hands(active=True))
    await overlay.start()
    await overlay.until("done")
    assert overlay.of("paused") == []


async def test_a_dry_run_never_pauses_since_it_clicks_nothing():
    overlay = Overlay(FakeAgent([CLICK]), confirm=False, hands_off=Hands(active=True))
    await overlay.start(mode="dry")
    await overlay.until("done")
    assert overlay.of("paused") == []


async def test_moving_the_mouse_while_the_agent_thinks_pauses_at_once():
    hands = Hands()
    overlay = Overlay(FakeAgent([READ, CLICK], step_delay=0.1), confirm=False, hands_off=hands)
    await overlay.start()
    await overlay.until("step")
    hands.active = True
    await overlay.until("paused")
    assert len(overlay.of("step")) == 1
    hands.active = False
    await overlay.send("resume", task="t1")
    await overlay.until("done")
    assert len(overlay.of("step")) == 2


async def test_one_move_pauses_once():
    hands = Hands()
    overlay = Overlay(FakeAgent([READ, CLICK], step_delay=0.05), confirm=False, hands_off=hands)
    await overlay.start()
    await overlay.until("step")
    hands.active = True
    await overlay.until("paused")
    await overlay.quiet()
    assert len(overlay.of("paused")) == 1


async def test_nothing_is_watched_in_a_dry_run():
    hands = Hands()
    overlay = Overlay(FakeAgent([READ, READ], step_delay=0.05), confirm=False, hands_off=hands)
    await overlay.start(mode="dry")
    await overlay.until("step")
    hands.active = True
    await overlay.until("done")
    assert overlay.of("paused") == []


async def test_nothing_is_watched_once_the_task_is_over():
    hands = Hands()
    overlay = Overlay(FakeAgent([READ]), confirm=False, hands_off=hands)
    await overlay.start()
    await overlay.until("done")
    hands.active = True
    await overlay.quiet()
    assert overlay.of("paused") == []


async def test_answering_a_question_in_the_bar_does_not_count_as_moving():
    hands = Hands()
    overlay = Overlay(FakeAgent([("Sending the reply", "app.element(3).click()")]), hands_off=hands)
    await overlay.start()
    await overlay.until("confirm")
    starts = hands.starts
    await overlay.send("answer", task="t1", id=overlay.of("confirm")[0].fields["id"], allow=True)
    assert hands.starts == starts + 1


async def test_guide_mode_circles_the_spot_to_click():
    from openskydive_bridge.run import Run

    seen = []
    run = Run("t1", seen.append, screen=(2560, 1440))
    from tests.test_pointer import screenshot

    run.heard("tool_call", {"name": "computer_use", "arguments": {"code": "computer.read(view='image')", "title": "Look"}})
    run.heard("tool_result", {"name": "computer_use", "result": screenshot(2046, 1153)})
    run.guided("Click the Chrome icon in the Dock", "computer.click(at=computer.point((913, 1079)))")
    guide = [e for e in seen if e.type == "guide"][-1].fields
    assert guide["shape"] == "circle" and guide["title"] == "Click the Chrome icon in the Dock"
    assert (guide["x"] + guide["w"] / 2, guide["y"] + guide["h"] / 2) == (1179, 1394)


def _guide_run():
    from openskydive_bridge.run import Run
    from tests.test_pointer import desktop_capture

    seen = []
    run = Run("t1", seen.append, screen=(2560, 1440))
    run.heard("tool_call", {"name": "computer_use", "arguments": {"code": "obs = computer.read()", "title": "Look"}})
    run.heard("tool_result", {"name": "computer_use", "result": desktop_capture(1280 + 64, 720 + 38)})
    return run, lambda: [e.fields for e in seen if e.type == "guide"]


def test_a_spot_the_agent_only_previews_is_circled_as_a_guide_step():
    run, guides = _guide_run()
    run.pointed("Click the Chrome icon in the Dock", "p = computer.point((640, 700))\np.preview()")
    (guide,) = guides()
    assert guide["shape"] == "circle" and guide["title"] == "Click the Chrome icon in the Dock"
    assert (guide["x"] + guide["w"] / 2, guide["y"] + guide["h"] / 2) == (1280, 1400)


def test_a_call_that_names_no_spot_is_not_a_guide_step():
    run, guides = _guide_run()
    run.pointed("Read the window", "computer.read()")
    assert guides() == []


def test_the_same_spot_previewed_then_clicked_is_shown_once():
    run, guides = _guide_run()
    run.pointed("Click Chrome", "p = computer.point((640, 700))\np.preview()")
    run.pointed("Click Chrome", "p = computer.point((640, 700))\np.preview()")
    run.guided("Click Chrome", "computer.click(at=computer.point((640, 700)))")
    assert len(guides()) == 1


@pytest.mark.parametrize("mode, shown", [("guide", ["Click Chrome in the Dock"]), ("act", []), ("dry", [])])
async def test_only_guide_mode_offers_an_allowed_call_as_a_spot_to_circle(mode, shown):
    from openskydive_bridge import session as session_module

    offered = []
    real = session_module.Run.pointed
    session_module.Run.pointed = lambda run, title, code: offered.append(title)
    try:
        overlay = Overlay(FakeAgent([("Click Chrome in the Dock", "p = computer.point((10, 10))\np.preview()")]), confirm=False)
        await overlay.start(mode=mode)
        await overlay.until("done")
    finally:
        session_module.Run.pointed = real
    assert offered == shown


MAIL = OneApp("Mail")
PRIVATE_SCRIPT = [
    ("Read Mail", 'computer.app("Mail").read()'),
    ("Look at the screen", "computer.read()"),
    ("Read Safari", 'computer.app("Safari").read()'),
]


@pytest.mark.parametrize("mode", ["act", "dry", "guide"])
async def test_private_mode_runs_and_shows_only_the_steps_that_keep_to_the_shared_app(mode):
    overlay = Overlay(FakeAgent(PRIVATE_SCRIPT), scope=MAIL)
    await overlay.start(mode=mode)
    await overlay.until("done")
    assert [e.fields["title"] for e in overlay.of("step")] == ["Read Mail"]
    assert not overlay.of("guide")
    assert overlay.of("done")[0].fields["summary"] == "Finished 1 of 3 steps"


async def test_private_mode_tells_the_model_which_app_it_may_use_on_every_turn():
    agent = Scripted(plays(), plays())
    overlay = Overlay(agent, scope=MAIL)
    await overlay.start()
    await overlay.until("done")
    await overlay.send("follow_up", task="t1", text="Now reply")
    await overlay.until("done", 2)
    assert [query for query, _ in agent.conversations] == [
        MAIL.instructions(acting("Export this report")), MAIL.instructions(acting("Now reply")),
    ]


def asks(*calls, into):
    async def run(on_event, authorize):
        for title, code in calls:
            into.append(await authorize(title, code))
        return "done"

    return run


# Steps that take over the mouse and keyboard.

TAKE_OVER = ("Click Save", "computer.click(target=p)")
GLOBAL_RECEIPT = {"_meta": {"computer-use": {"receipts": [{"impact": {"attempts": [
    {"actual": {"effects": [{"stage": "input", "transport": "globalHID", "state": "invoked"}]}}
]}}]}}}
USER_APP, OTHER_APP = 101, 202


class FakeForeground:
    """The app in front, as the bridge reads it; a global click may change it."""

    def __init__(self, front=USER_APP):
        self.now = front
        self.brought_back = []

    def front(self):
        return self.now

    def bring_back(self, app):
        self.brought_back.append(app)
        self.now = app
        return True

    def name(self, app):
        return {USER_APP: "Notes", OTHER_APP: "Contacts"}.get(app)


def brings_forward(foreground, *script, result=None):
    """Plays each step; a step that runs moves another app to the front, as computer.click(target=) does."""

    async def run(on_event, authorize):
        made = 0
        for title, code in script:
            if await authorize(title, code) is not None:
                continue
            on_event("tool_call", {"name": "computer_use", "arguments": {"code": code, "title": title}})
            foreground.now = OTHER_APP
            on_event("tool_result", {"name": "computer_use", "result": result or {}})
            made += 1
        return f"Made {made}"

    return run


@pytest.mark.parametrize(
    ("mode", "reason"),
    [("act", 'Private mode shares only "Mail"'), ("dry", "dry run"), ("guide", "being guided")],
)
async def test_the_model_hears_why_a_step_did_not_run(mode, reason):
    notes = []
    calls = [("Read Mail", 'computer.app("Mail").read()'), ("Click on screen", "computer.click(at=(1, 2))")]
    overlay = Overlay(Scripted(asks(*calls, into=notes)), scope=MAIL)
    await overlay.start(mode=mode)
    await overlay.until("done")
    assert notes[0] is None
    assert reason in notes[1]


async def test_a_step_outside_the_shared_app_is_explained_to_the_model_with_the_app_to_use():
    notes = []
    overlay = Overlay(Scripted(asks(("Look at the screen", "computer.read()"), into=notes)), scope=MAIL)
    await overlay.start(mode="dry")
    await overlay.until("done")
    assert notes == [MAIL.refusal("computer.read()")]


async def test_a_step_that_takes_over_asks_for_the_mouse_and_keyboard():
    overlay = Overlay(FakeAgent([TAKE_OVER]))
    await overlay.start()
    await overlay.until("confirm")
    assert overlay.of("confirm") == [
        event("confirm", id="c1", question="Take over your mouse and keyboard to click Save?", allow="Take over"),
    ]
    await overlay.send("answer", task="t1", id="c1", allow=True)
    await overlay.until("done")
    assert overlay.of("step") == [event("step", n=1, title="Click Save", dry=False)]


async def test_a_step_that_takes_over_is_not_run_when_the_user_says_no():
    asked = []

    async def run(on_event, authorize):
        asked.append(await authorize(*TAKE_OVER))
        return "done"

    overlay = Overlay(Scripted(run))
    await overlay.start()
    await overlay.until("confirm")
    await overlay.send("answer", task="t1", id="c1", allow=False)
    await overlay.until("done")
    assert asked[0] is not None and "Skip" in asked[0] and not overlay.of("step")


async def test_after_a_step_that_took_over_your_app_is_brought_back_to_the_front():
    foreground = FakeForeground()
    overlay = Overlay(Scripted(brings_forward(foreground, TAKE_OVER)), foreground=foreground)
    await overlay.start()
    await overlay.until("confirm")
    await overlay.send("answer", task="t1", id="c1", allow=True)
    await overlay.until("done")
    assert foreground.brought_back == [USER_APP] and foreground.now == USER_APP


async def test_nothing_is_brought_back_when_your_app_is_still_in_front():
    foreground = FakeForeground()
    overlay = Overlay(FakeAgent([TAKE_OVER]), foreground=foreground, confirm=False)
    await overlay.start()
    await overlay.until("done")
    assert foreground.brought_back == []


async def test_a_one_app_step_never_changes_the_front_app():
    foreground = FakeForeground()
    overlay = Overlay(Scripted(brings_forward(foreground, CLICK)), foreground=foreground)
    await overlay.start()
    await overlay.until("done")
    assert foreground.brought_back == []


async def test_a_refused_step_that_would_take_over_brings_nothing_back():
    foreground = FakeForeground()
    overlay = Overlay(Scripted(brings_forward(foreground, TAKE_OVER)), foreground=foreground)
    await overlay.start()
    await overlay.until("confirm")
    await overlay.send("answer", task="t1", id="c1", allow=False)
    await overlay.until("done")
    assert foreground.brought_back == []


async def test_a_run_stopped_inside_a_step_that_took_over_leaves_the_front_app():
    foreground = FakeForeground()

    async def run(on_event, authorize):
        assert await authorize(*TAKE_OVER) is None
        on_event("tool_call", {"name": "computer_use", "arguments": {"code": TAKE_OVER[1], "title": TAKE_OVER[0]}})
        foreground.now = OTHER_APP
        await asyncio.sleep(SLOW)

    overlay = Overlay(Scripted(run), foreground=foreground, confirm=False)
    await overlay.start()
    await overlay.until("step")
    await overlay.send("stop", task="t1")
    assert foreground.brought_back == [], "its input may still be going"


async def test_global_input_the_gate_did_not_see_is_logged(caplog):
    foreground = FakeForeground()
    overlay = Overlay(Scripted(brings_forward(foreground, CLICK, result=GLOBAL_RECEIPT)), foreground=foreground)
    with caplog.at_level("WARNING", logger="openskydive_bridge.authorizer"):
        await overlay.start()
        await overlay.until("done")
    assert "not recognised" in caplog.text


async def test_global_input_the_user_agreed_to_is_not_logged(caplog):
    foreground = FakeForeground()
    overlay = Overlay(Scripted(brings_forward(foreground, TAKE_OVER, result=GLOBAL_RECEIPT)), foreground=foreground)
    with caplog.at_level("WARNING", logger="openskydive_bridge.authorizer"):
        await overlay.start()
        await overlay.until("confirm")
        await overlay.send("answer", task="t1", id="c1", allow=True)
        await overlay.until("done")
    assert "not recognised" not in caplog.text


# Review of PR #27: keys sent by computer.type_text go to whatever app is in front, so your app
# must not be brought back between the agent's click into a field and its typing.

TYPE = ("Type the name", "computer.type_text('Ann')")
LOOK = ("Look at the screen", "computer.read()")
TAKES_OVER = {TAKE_OVER[1], TYPE[1]}


def noting_fronts(foreground, *script, fronts):
    """Plays each step, noting the app in front as it runs; a click through computer brings another forward."""

    async def run(on_event, authorize):
        for title, code in script:
            if (note := await authorize(title, code)) is not None:
                fronts.append(("not run", note))
                continue
            fronts.append(foreground.now)
            on_event("tool_call", {"name": "computer_use", "arguments": {"code": code, "title": title}})
            moved = code == TAKE_OVER[1]
            if moved:
                foreground.now = OTHER_APP
            on_event("tool_result", {"name": "computer_use", "result": GLOBAL_RECEIPT if moved else {}})
        return "done"

    return run


async def test_typing_after_a_click_goes_to_the_app_clicked_not_to_yours():
    foreground, fronts = FakeForeground(), []
    overlay = Overlay(Scripted(noting_fronts(foreground, TAKE_OVER, TYPE, fronts=fronts)), foreground=foreground, confirm=False)
    await overlay.start()
    await overlay.until("done")
    assert fronts == [USER_APP, OTHER_APP]
    assert foreground.brought_back == [USER_APP] and foreground.now == USER_APP


async def test_a_look_between_the_click_and_the_typing_keeps_the_app_clicked_in_front():
    foreground, fronts = FakeForeground(), []
    overlay = Overlay(Scripted(noting_fronts(foreground, TAKE_OVER, LOOK, TYPE, fronts=fronts)), foreground=foreground, confirm=False)
    await overlay.start()
    await overlay.until("done")
    assert fronts == [USER_APP, OTHER_APP, OTHER_APP]
    assert foreground.brought_back == [USER_APP]


async def test_a_one_app_step_after_taking_over_leaves_the_front_app_until_the_task_ends():
    foreground, fronts = FakeForeground(), []
    overlay = Overlay(Scripted(noting_fronts(foreground, TAKE_OVER, CLICK, fronts=fronts)), foreground=foreground, confirm=False)
    await overlay.start()
    await overlay.until("done")
    assert fronts == [USER_APP, OTHER_APP]
    assert foreground.brought_back == [USER_APP]


async def test_the_app_brought_back_is_the_one_you_had_before_the_first_take_over():
    foreground, fronts = FakeForeground(), []
    overlay = Overlay(Scripted(noting_fronts(foreground, TAKE_OVER, TAKE_OVER, TYPE, fronts=fronts)), foreground=foreground, confirm=False)
    await overlay.start()
    await overlay.until("done")
    assert foreground.brought_back == [USER_APP]


async def test_typing_with_nothing_clicked_first_is_not_run_and_the_model_hears_why():
    foreground, fronts = FakeForeground(), []
    overlay = Overlay(Scripted(noting_fronts(foreground, TYPE, fronts=fronts)), foreground=foreground, confirm=False)
    await overlay.start()
    await overlay.until("done")
    assert len(fronts) == 1 and fronts[0][0] == "not run"
    assert "Notes" in fronts[0][1] and "computer.click" in fronts[0][1]
    assert not overlay.of("step")


async def test_typing_after_a_one_app_step_still_goes_to_the_app_clicked():
    foreground, fronts = FakeForeground(), []
    overlay = Overlay(Scripted(noting_fronts(foreground, TAKE_OVER, CLICK, TYPE, fronts=fronts)), foreground=foreground, confirm=False)
    await overlay.start()
    await overlay.until("done")
    assert fronts == [USER_APP, OTHER_APP, OTHER_APP]


async def test_clicking_and_typing_in_one_step_may_run():
    both = ("Fill in the name", "computer.click(target=p)\ncomputer.type_text('Ann')")
    foreground, fronts = FakeForeground(), []
    overlay = Overlay(Scripted(noting_fronts(foreground, both, fronts=fronts)), foreground=foreground, confirm=False)
    await overlay.start()
    await overlay.until("done")
    assert fronts == [USER_APP]


async def test_the_question_before_typing_names_the_app_the_keys_go_to():
    foreground, fronts = FakeForeground(), []
    overlay = Overlay(Scripted(noting_fronts(foreground, TAKE_OVER, TYPE, fronts=fronts)), foreground=foreground)
    await overlay.start()
    await overlay.until("confirm")
    await overlay.send("answer", task="t1", id="c1", allow=True)
    await overlay.until("confirm", count=2)
    assert overlay.of("confirm")[1].fields["question"] == (
        "Take over your mouse and keyboard to type the name? The keys go to Contacts, the app in front now."
    )
    await overlay.send("answer", task="t1", id="c2", allow=True)
    await overlay.until("done")


async def test_a_refused_step_does_not_bring_your_app_back_but_the_end_does():
    foreground, fronts = FakeForeground(), []
    seen = []

    async def run(on_event, authorize):
        await noting_fronts(foreground, TAKE_OVER, fronts=fronts)(on_event, authorize)
        assert await authorize(*TYPE) is not None
        seen.append(foreground.now)
        return "done"

    overlay = Overlay(Scripted(run), foreground=foreground)
    await overlay.start()
    await overlay.until("confirm")
    await overlay.send("answer", task="t1", id="c1", allow=True)
    await overlay.until("confirm", count=2)
    await overlay.send("answer", task="t1", id="c2", allow=False)
    await overlay.until("done")
    assert seen == [OTHER_APP] and foreground.brought_back == [USER_APP]


async def test_your_app_is_brought_back_when_the_task_is_paused():
    foreground, fronts = FakeForeground(), []

    async def run(on_event, authorize):
        await noting_fronts(foreground, TAKE_OVER, fronts=fronts)(on_event, authorize)
        await asyncio.sleep(SLOW)

    overlay = Overlay(Scripted(run), foreground=foreground, confirm=False)
    await overlay.start()
    await overlay.until("step")
    await asyncio.sleep(0.05)
    assert foreground.brought_back == []
    await overlay.send("pause", task="t1")
    await overlay.until("paused")
    assert foreground.brought_back == [USER_APP]
    await overlay.send("stop", task="t1")


async def test_your_app_is_brought_back_when_the_task_is_stopped_between_steps():
    foreground, fronts = FakeForeground(), []

    async def run(on_event, authorize):
        await noting_fronts(foreground, TAKE_OVER, fronts=fronts)(on_event, authorize)
        await asyncio.sleep(SLOW)

    overlay = Overlay(Scripted(run), foreground=foreground, confirm=False)
    await overlay.start()
    await overlay.until("step")
    await asyncio.sleep(0.05)
    await overlay.send("stop", task="t1")
    assert foreground.brought_back == [USER_APP]


async def test_your_app_is_brought_back_when_the_agent_fails():
    foreground, fronts = FakeForeground(), []

    async def run(on_event, authorize):
        await noting_fronts(foreground, TAKE_OVER, fronts=fronts)(on_event, authorize)
        raise RuntimeError("broken")

    overlay = Overlay(Scripted(run), foreground=foreground, confirm=False)
    await overlay.start()
    await overlay.until("failed")
    assert foreground.brought_back == [USER_APP]


async def test_paused_while_a_step_that_took_over_runs_your_app_comes_back_when_it_ends():
    foreground, ended = FakeForeground(), asyncio.Event()

    async def run(on_event, authorize):
        assert await authorize(*TAKE_OVER) is None
        on_event("tool_call", {"name": "computer_use", "arguments": {"code": TAKE_OVER[1], "title": TAKE_OVER[0]}})
        foreground.now = OTHER_APP
        await ended.wait()
        on_event("tool_result", {"name": "computer_use", "result": {}})
        await asyncio.sleep(SLOW)

    overlay = Overlay(Scripted(run), foreground=foreground, confirm=False)
    await overlay.start()
    await overlay.until("step")
    await overlay.send("pause", task="t1")
    await overlay.until("paused")
    assert foreground.brought_back == [], "brought back while the step could still be typing"
    ended.set()
    await asyncio.sleep(0.02)
    assert foreground.brought_back == [USER_APP]
    await overlay.send("stop", task="t1")


# Review 2 of PR #27: keys must reach the app the agent clicked, checked at the last moment, and
# your app comes back only at the edges of the task, never under input that may still be going.

BAR_APP, THIRD_APP = 303, 404
CLICK_FIELD = ("Click the name field", "computer.click(target=p)")


def acts(foreground, fronts, *steps):
    """Plays steps of (title, code, front after it, result); notes the front app as each runs, or why it did not."""

    async def run(on_event, authorize):
        for title, code, after, result in steps:
            if (note := await authorize(title, code)) is not None:
                fronts.append(("not run", note))
                continue
            fronts.append(foreground.now)
            on_event("tool_call", {"name": "computer_use", "arguments": {"code": code, "title": title}})
            if after is not None:
                foreground.now = after
            on_event("tool_result", {"name": "computer_use", "result": result})
        return "done"

    return run


CLICKED = (*CLICK_FIELD, OTHER_APP, GLOBAL_RECEIPT)
TYPED = (*TYPE, None, GLOBAL_RECEIPT)


async def test_keys_after_the_bar_gave_your_app_the_focus_go_to_the_app_the_agent_clicked():
    foreground, fronts = FakeForeground(), []
    overlay = Overlay(Scripted(acts(foreground, fronts, CLICKED, TYPED)), foreground=foreground)
    await overlay.start()
    await overlay.until("confirm")
    await overlay.send("answer", task="t1", id="c1", allow=True)
    await overlay.until("confirm", count=2)
    foreground.now = USER_APP  # answered with the mouse: the bar hands the focus back to your app
    await overlay.send("answer", task="t1", id="c2", allow=True)
    await overlay.until("done")
    assert fronts == [USER_APP, OTHER_APP]


async def test_the_app_brought_back_is_the_one_in_front_before_the_first_question():
    foreground, fronts = FakeForeground(), []
    overlay = Overlay(Scripted(acts(foreground, fronts, CLICKED)), foreground=foreground)
    await overlay.start()
    await overlay.until("confirm")
    foreground.now = BAR_APP  # the bar was clicked to answer
    await overlay.send("answer", task="t1", id="c1", allow=True)
    await overlay.until("done")
    assert foreground.brought_back == [USER_APP]


async def test_a_drag_held_across_steps_ends_where_it_started_without_your_app_in_between():
    begin = ("Start dragging the file", "g = computer.begin_drag(p)", OTHER_APP, GLOBAL_RECEIPT)
    release = ("Drop the file", "g.release()", None, GLOBAL_RECEIPT)
    foreground, fronts = FakeForeground(), []
    overlay = Overlay(Scripted(acts(foreground, fronts, begin, release)), foreground=foreground, confirm=False)
    await overlay.start()
    await overlay.until("done")
    assert fronts == [USER_APP, OTHER_APP]
    assert foreground.brought_back == [USER_APP]


@pytest.mark.parametrize(
    "before",
    [
        ("Scroll down", "computer.scroll('down', at=(5, 5))", None, GLOBAL_RECEIPT),
        ("Click a field that is not there", "computer.click(target=p)", None, {}),
        ("Show the computer", "print(computer)", None, {}),
    ],
    ids=["scroll", "failed click", "no input"],
)
async def test_keys_after_a_step_that_clicked_nothing_are_not_run(before):
    foreground, fronts = FakeForeground(), []
    overlay = Overlay(Scripted(acts(foreground, fronts, before, TYPED)), foreground=foreground, confirm=False)
    await overlay.start()
    await overlay.until("done")
    assert fronts[-1][0] == "not run"


@pytest.mark.parametrize(
    "code",
    [
        "app.element('f').click()\ncomputer.type_text('q')",
        "computer.type_text('x')\ncomputer.click(target=btn)",
    ],
    ids=["background click", "click after the keys"],
)
async def test_keys_with_no_global_click_before_them_are_not_run(code):
    foreground, fronts = FakeForeground(), []
    overlay = Overlay(Scripted(acts(foreground, fronts, ("Type", code, None, GLOBAL_RECEIPT))), foreground=foreground, confirm=False)
    await overlay.start()
    await overlay.until("done")
    assert fronts[0][0] == "not run"


async def test_after_global_input_the_gate_missed_later_input_steps_are_asked_about_as_taking_over():
    store = ("Keep the computer", "kb = computer", None, {})
    missed = ("Type a", "kb.type_text('a')", None, GLOBAL_RECEIPT)
    again = ("Type b", "kb.type_text('b')", None, GLOBAL_RECEIPT)
    foreground, fronts = FakeForeground(), []
    overlay = Overlay(Scripted(acts(foreground, fronts, store, missed, again)), foreground=foreground)
    await overlay.start()
    await overlay.until("confirm")
    await overlay.send("answer", task="t1", id="c1", allow=True)
    await overlay.until("done")
    [asked] = overlay.of("confirm")
    assert asked.fields["question"].startswith("Take over your mouse and keyboard to type b")


async def test_the_refusal_of_keys_points_the_model_to_the_apps_own_input_first():
    foreground, fronts = FakeForeground(), []
    overlay = Overlay(Scripted(acts(foreground, fronts, TYPED)), foreground=foreground, confirm=False)
    await overlay.start()
    await overlay.until("done")
    note = fronts[0][1]
    assert "app.element" in note
    assert "computer.click" not in note or note.index("app.element") < note.index("computer.click")


async def test_stopped_while_a_step_that_took_over_runs_nothing_is_brought_to_the_front():
    foreground = FakeForeground()

    async def run(on_event, authorize):
        assert await authorize(*CLICK_FIELD) is None
        on_event("tool_call", {"name": "computer_use", "arguments": {"code": CLICK_FIELD[1], "title": CLICK_FIELD[0]}})
        foreground.now = OTHER_APP
        await asyncio.sleep(SLOW)

    overlay = Overlay(Scripted(run), foreground=foreground, confirm=False)
    await overlay.start()
    await overlay.until("step")
    await overlay.send("stop", task="t1")
    assert foreground.brought_back == []


async def test_paused_because_you_used_the_mouse_nothing_is_brought_to_the_front():
    foreground, fronts, hands = FakeForeground(), [], Hands()

    async def run(on_event, authorize):
        await acts(foreground, fronts, CLICKED)(on_event, authorize)
        await asyncio.sleep(SLOW)

    overlay = Overlay(Scripted(run), foreground=foreground, confirm=False, hands_off=hands)
    await overlay.start()
    await overlay.until("step")
    await asyncio.sleep(0.02)
    hands.active = True
    await overlay.until("paused")
    await asyncio.sleep(0.02)
    assert foreground.brought_back == []
    await overlay.send("stop", task="t1")


async def test_at_the_end_your_app_is_not_brought_back_over_an_app_you_moved_to():
    foreground, fronts = FakeForeground(), []

    async def run(on_event, authorize):
        await acts(foreground, fronts, CLICKED)(on_event, authorize)
        foreground.now = THIRD_APP  # you switched apps meanwhile
        return "done"

    overlay = Overlay(Scripted(run), foreground=foreground, confirm=False)
    await overlay.start()
    await overlay.until("done")
    assert foreground.brought_back == []


class StuckForeground(FakeForeground):
    """The app in front cannot be changed by the bridge."""

    def bring_back(self, app):
        self.brought_back.append(app)
        return True


async def test_keys_are_not_run_when_the_app_clicked_cannot_be_brought_forward():
    foreground, fronts = StuckForeground(), []
    overlay = Overlay(Scripted(acts(foreground, fronts, CLICKED, TYPED)), foreground=foreground)
    await overlay.start()
    await overlay.until("confirm")
    await overlay.send("answer", task="t1", id="c1", allow=True)
    await overlay.until("confirm", count=2)
    foreground.now = USER_APP
    await overlay.send("answer", task="t1", id="c2", allow=True)
    await overlay.until("done")
    assert fronts[1][0] == "not run" and "no longer in front" in fronts[1][1]


async def test_without_a_front_app_to_read_keys_after_a_global_click_still_run():
    fronts = []

    class NoForeground:  # stands for the desktop where the front app cannot be read
        now = None

    overlay = Overlay(Scripted(acts(NoForeground(), fronts, (*CLICK_FIELD, None, GLOBAL_RECEIPT), TYPED)), confirm=False)
    await overlay.start()
    await overlay.until("done")
    assert fronts == [None, None]


# Review 3 of PR #27: App and Element input is never held to the aim rule, a held drag is one
# take-over, and a pointer step answered with the mouse finds the agent's app in front.

BACKGROUND_TYPE = ("Type the name", "app.element(3).type_text('Ann')", None, {})


async def test_background_typing_after_global_input_the_gate_missed_still_runs():
    store = ("Keep the computer", "kb = computer", None, {})
    missed = ("Type a", "kb.type_text('a')", None, GLOBAL_RECEIPT)
    foreground, fronts = FakeForeground(), []
    overlay = Overlay(Scripted(acts(foreground, fronts, store, missed, BACKGROUND_TYPE)), foreground=foreground, confirm=False)
    await overlay.start()
    await overlay.until("done")
    assert fronts == [USER_APP, USER_APP, USER_APP]


async def test_a_held_drag_is_asked_about_once_and_background_typing_after_it_is_not_asked():
    begin = ("Start dragging the file", "g = computer.begin_drag(p)", OTHER_APP, GLOBAL_RECEIPT)
    release = ("Drop the file", "g.release()", None, GLOBAL_RECEIPT)
    foreground, fronts = FakeForeground(), []
    overlay = Overlay(Scripted(acts(foreground, fronts, begin, release, BACKGROUND_TYPE)), foreground=foreground)
    await overlay.start()
    await overlay.until("confirm")
    await overlay.send("answer", task="t1", id="c1", allow=True)
    await overlay.until("done")
    assert len(overlay.of("confirm")) == 1
    assert fronts == [USER_APP, OTHER_APP, OTHER_APP]
    assert foreground.brought_back == [USER_APP]


async def test_a_click_at_a_point_answered_with_the_mouse_finds_the_app_the_agent_clicked_in_front():
    at_point = ("Click the button", "computer.click(at=(5, 5))", None, GLOBAL_RECEIPT)
    foreground, fronts = FakeForeground(), []
    overlay = Overlay(Scripted(acts(foreground, fronts, CLICKED, at_point)), foreground=foreground)
    await overlay.start()
    await overlay.until("confirm")
    await overlay.send("answer", task="t1", id="c1", allow=True)
    await overlay.until("confirm", count=2)
    foreground.now = USER_APP  # answered with the mouse: the bar hands the focus back to your app
    await overlay.send("answer", task="t1", id="c2", allow=True)
    await overlay.until("done")
    assert fronts == [USER_APP, OTHER_APP]


async def test_a_click_at_a_point_is_not_run_when_the_app_the_agent_clicked_cannot_be_brought_forward():
    at_point = ("Click the button", "computer.click(at=(5, 5))", None, GLOBAL_RECEIPT)
    foreground, fronts = StuckForeground(), []
    overlay = Overlay(Scripted(acts(foreground, fronts, CLICKED, at_point)), foreground=foreground)
    await overlay.start()
    await overlay.until("confirm")
    await overlay.send("answer", task="t1", id="c1", allow=True)
    await overlay.until("confirm", count=2)
    foreground.now = USER_APP
    await overlay.send("answer", task="t1", id="c2", allow=True)
    await overlay.until("done")
    assert fronts[1][0] == "not run"


async def test_a_click_whose_front_app_cannot_be_read_at_its_end_does_not_aim_keys():
    foreground, fronts = FakeForeground(), []
    blind = (*CLICK_FIELD, 0, GLOBAL_RECEIPT)  # 0: the front app reads as nothing after it
    foreground.front = lambda: foreground.now or None
    overlay = Overlay(Scripted(acts(foreground, fronts, blind, TYPED)), foreground=foreground, confirm=False)
    await overlay.start()
    await overlay.until("done")
    assert fronts[1][0] == "not run" and "no global click" in fronts[1][1]


async def test_resume_before_the_step_ends_cancels_bringing_your_app_back_after_it():
    foreground = FakeForeground()

    async def run(on_event, authorize):
        assert await authorize(*CLICK_FIELD) is None
        on_event("tool_call", {"name": "computer_use", "arguments": {"code": CLICK_FIELD[1], "title": CLICK_FIELD[0]}})
        foreground.now = OTHER_APP
        await asyncio.sleep(0.1)
        on_event("tool_result", {"name": "computer_use", "result": GLOBAL_RECEIPT})
        await asyncio.sleep(SLOW)

    overlay = Overlay(Scripted(run), foreground=foreground, confirm=False)
    await overlay.start()
    await overlay.until("step")
    await overlay.send("pause", task="t1")
    await overlay.send("resume", task="t1")
    await asyncio.sleep(0.2)
    assert foreground.brought_back == []
    await overlay.send("stop", task="t1")


async def test_after_a_step_the_gate_missed_your_app_is_not_brought_back_over_the_app_you_moved_to():
    unseen = ("Enter the name", "enter('a')", THIRD_APP, GLOBAL_RECEIPT)  # you moved to a third app meanwhile
    foreground, fronts = FakeForeground(), []
    overlay = Overlay(Scripted(acts(foreground, fronts, CLICKED, unseen)), foreground=foreground, confirm=False)
    await overlay.start()
    await overlay.until("done")
    assert foreground.brought_back == []


# Real desktop, after review 3: a press held by begin_drag does not bring its app forward on macOS
# (the release does), so the app in front when it ends may still be yours. It must not aim keys.

async def test_keys_after_a_held_drag_are_not_aimed_at_the_app_that_was_in_front_while_it_was_held():
    begin = ("Start dragging", "g = computer.begin_drag(p)", None, GLOBAL_RECEIPT)  # your app stays in front
    release = ("Drop it", "g.release()", OTHER_APP, GLOBAL_RECEIPT)
    foreground, fronts = FakeForeground(), []
    overlay = Overlay(Scripted(acts(foreground, fronts, begin, release, TYPED)), foreground=foreground, confirm=False)
    await overlay.start()
    await overlay.until("done")
    assert fronts[2][0] == "not run"
    assert foreground.brought_back == [USER_APP]  # only at the end


# ---- A step the agent marks risky (run_plan's structured flag) ----

PLAN_STEP = ("Press equals", 'computer.app("Calculator").element(24).click()')


async def test_a_step_marked_risky_is_asked_about_as_a_plain_step_not_a_take_over():
    answers = []

    async def run(on_event, authorize):
        answers.append(await authorize(*PLAN_STEP, risky=True))
        answers.append(await authorize(*PLAN_STEP))
        return "done"

    overlay = Overlay(Scripted(run))
    await overlay.start()
    await overlay.until("confirm")
    assert overlay.of("confirm") == [event("confirm", id="c1", question="Press equals?", allow="Press")]
    await overlay.send("answer", task="t1", id="c1", allow=True)
    await overlay.until("done")
    # Asked once: the same step without the mark runs as before, with no question.
    assert answers == [None, None] and len(overlay.of("confirm")) == 1


async def test_a_step_marked_risky_is_not_run_when_the_user_says_no():
    answers = []

    async def run(on_event, authorize):
        answers.append(await authorize(*PLAN_STEP, risky=True))
        return "done"

    overlay = Overlay(Scripted(run))
    await overlay.start()
    await overlay.until("confirm")
    await overlay.send("answer", task="t1", id="c1", allow=False)
    await overlay.until("done")
    assert answers[0] is not None and "Skip" in answers[0]


async def test_a_step_marked_risky_runs_unasked_when_confirmations_are_off():
    answers = []

    async def run(on_event, authorize):
        answers.append(await authorize(*PLAN_STEP, risky=True))
        return "done"

    overlay = Overlay(Scripted(run), confirm=False)
    await overlay.start()
    await overlay.until("done")
    assert answers == [None] and not overlay.of("confirm")


async def test_using_the_mouse_while_a_question_is_open_does_not_pause():
    hands = Hands()
    overlay = Overlay(FakeAgent([SEND]), hands_off=hands, watch_every=0.001)
    await overlay.start()
    await overlay.until("confirm")
    hands.active = True
    await overlay.quiet()
    assert overlay.of("paused") == []
    await overlay.session.close()


class Steerable(FakeAgent):
    """A FakeAgent that takes new instructions while it runs, as the jiuwen agent does."""

    def __init__(self, script, step_delay=0.0, takes=True):
        super().__init__(script, step_delay=step_delay)
        self.instructions = []
        self.runs = 0
        self._takes = takes

    async def run(self, query, conversation_id, on_event, authorize):
        self.runs += 1
        return await super().run(query, conversation_id, on_event, authorize)

    def steer(self, text):
        if self._takes:
            self.instructions.append(text)
        return self._takes


async def test_a_follow_up_while_the_task_runs_goes_to_an_agent_that_takes_it():
    agent = Steerable([READ, CLICK], step_delay=0.02)
    overlay = Overlay(agent)
    await overlay.start()
    await overlay.until("step")
    await overlay.send("follow_up", task="t1", text="Use the PDF format")
    await overlay.until("done")
    assert agent.instructions == ["Use the PDF format"] and agent.runs == 1
    assert not overlay.of("stopped")
    assert [e.fields["n"] for e in overlay.of("step")] == [1, 2]  # the same run: its steps go on


async def test_a_follow_up_while_paused_is_taken_and_the_run_stays_paused():
    agent = Steerable([READ, CLICK], step_delay=0.02)
    overlay = Overlay(agent)
    await overlay.start()
    await overlay.until("step")
    await overlay.send("pause", task="t1")
    await overlay.send("follow_up", task="t1", text="Use the PDF format")
    await overlay.quiet()
    assert agent.instructions == ["Use the PDF format"] and len(overlay.of("step")) == 1
    await overlay.send("resume", task="t1")
    await overlay.until("done")


async def test_a_follow_up_an_agent_does_not_take_starts_over_as_before():
    agent = Steerable([READ], step_delay=SLOW, takes=False)
    overlay = Overlay(agent)
    await overlay.start()
    await overlay.until("step")
    await overlay.send("follow_up", task="t1", text="Use the PDF format")
    await overlay.until("stopped")
    await overlay.until("step", 2)
    assert agent.runs == 2 and agent.instructions == []
    await overlay.session.close()


async def test_a_follow_up_once_the_task_is_done_is_a_new_run():
    agent = Steerable([READ])
    overlay = Overlay(agent)
    await overlay.start()
    await overlay.until("done")
    await overlay.send("follow_up", task="t1", text="Now email it")
    await overlay.until("done", 2)
    assert agent.instructions == [] and agent.runs == 2


async def test_a_follow_up_in_private_mode_keeps_the_rule_for_the_app():
    agent = Steerable([READ], step_delay=0.05)
    overlay = Overlay(agent, scope=OneApp("TextEdit"))
    await overlay.start()
    await overlay.until("step")
    await overlay.send("follow_up", task="t1", text="Use bold")
    assert len(agent.instructions) == 1 and "TextEdit" in agent.instructions[0]
    assert agent.instructions[0].endswith("Use bold")
    await overlay.session.close()


async def test_a_question_given_up_by_the_agent_leaves_the_bar_and_a_late_answer_does_nothing():
    """A run_plan that gave up waiting withdraws its question: the bar goes back to thinking."""
    clicked = []

    async def gives_up(on_event, authorize):
        try:
            await asyncio.wait_for(authorize("Send the reply", "app.element(5).click()"), 0.05)
        except TimeoutError:
            clicked.append("gave up")
        await asyncio.sleep(SLOW)

    overlay = Overlay(Scripted(gives_up))
    await overlay.start()
    await overlay.until("confirm")
    question = overlay.of("confirm")[0].fields["id"]
    await overlay.until("thinking", 2)
    assert clicked == ["gave up"] and overlay.events[-1] == event("thinking")
    await overlay.send("answer", task="t1", id=question, allow=True)
    assert overlay.events[-1] == event("thinking")
    await overlay.session.close()


# Review 4 of the fast path, item 1: the bridge lists the apps on its own before a task's first call
# (restart.py). Through Authorizer.__call__ that ended the step the user had just said yes to, so its
# global input was "not recognised"; Authorizer.may_look changes none of that accounting.

def lists_the_apps_inside_the_step(foreground, look):
    async def run(on_event, authorize):
        assert await authorize(*TAKE_OVER) is None
        await look(authorize)
        on_event("tool_call", {"name": "computer_use", "arguments": {"code": TAKE_OVER[1], "title": TAKE_OVER[0]}})
        foreground.now = OTHER_APP
        on_event("tool_result", {"name": "computer_use", "result": GLOBAL_RECEIPT})
        return "Made 1"

    return run


@pytest.mark.parametrize(("look", "recognised"), [
    (lambda authorize: authorize.may_look("print(computer.list_apps())"), True),
    (lambda authorize: authorize("List the apps", "print(computer.list_apps())"), False),  # the bug, as it was
])
async def test_the_bridge_s_own_listing_of_the_apps_leaves_the_step_the_user_agreed_to(caplog, look, recognised):
    foreground = FakeForeground()
    overlay = Overlay(Scripted(lists_the_apps_inside_the_step(foreground, look)), foreground=foreground)
    with caplog.at_level("WARNING", logger="openskydive_bridge.authorizer"):
        await overlay.start()
        await overlay.until("confirm")
        await overlay.send("answer", task="t1", id="c1", allow=True)
        await overlay.until("done")
    assert ("not recognised" not in caplog.text) is recognised


# Review 4 of the local-model PR, N4: run_plan's picture before a region_change step is read after the
# user's yes and before the step. Read through Authorizer.__call__ (as it was), it ended the step's
# accounting; through the jiuwen agent's own looks (Authorizer.may_look) it leaves it alone.

def picture_reply(name, arguments):
    from .test_window_frames import CAPTION, image, png, result, text

    async def reply():
        return result(text(CAPTION), image(png()))

    return reply()


def built_frames(monkeypatch):
    """The jiuwen agent as _build assembles it, and the window pictures it hands run_plan for region_change."""
    pytest.importorskip("computer_use_agent", reason="the jiuwen agent needs computer-use; CI installs only .[dev,mcp]")
    pytest.importorskip("openjiuwen", reason="the jiuwen agent needs openJiuwen; CI installs only .[dev,mcp]")
    from openskydive_bridge import jiuwen_tools
    from openskydive_bridge.jiuwen_agent import JiuwenAgent

    from .jiuwen_stand_ins import Connection, ScriptedModel

    class Pictures(Connection):
        async def call(self, name, inputs):
            return await picture_reply(name, inputs)

    handed = []
    real = jiuwen_tools.RunPlanTool

    def keep(*args, **kwargs):  # the frames run_plan is given, as _build gives them
        handed.append(args[4])
        return real(*args, **kwargs)

    monkeypatch.setattr(jiuwen_tools, "RunPlanTool", keep)
    model = ScriptedModel([])
    agent = JiuwenAgent(model.env)
    agent._agent = agent._build()
    agent._agent.toolkit.connection = Pictures()
    return agent, handed[0], model


async def test_the_picture_before_a_step_leaves_the_step_the_user_agreed_to(caplog, monkeypatch):
    """Through the frames _build hands run_plan, not frames made here: reverting _build to the bridge's
    plain authorize (self._gated) ends the agreed step's accounting and fails this test."""
    from openskydive_bridge.window_frames import Frame

    agent, frames, model = built_frames(monkeypatch)
    pictures = []

    async def look(authorize):
        agent._authorize = authorize  # as RealAgent.run sets it for the run
        pictures.append(await frames().latest("Mail"))

    foreground = FakeForeground()
    overlay = Overlay(Scripted(lists_the_apps_inside_the_step(foreground, look)), foreground=foreground)
    try:
        with caplog.at_level("WARNING", logger="openskydive_bridge.authorizer"):
            await overlay.start()
            await overlay.until("confirm")
            await overlay.send("answer", task="t1", id="c1", allow=True)
            await overlay.until("done")
    finally:
        await agent.close()
        model.close()
    assert isinstance(pictures[0], Frame), pictures
    assert "not recognised" not in caplog.text


async def test_the_same_picture_through_the_bridge_s_plain_authorize_ends_the_agreed_step(caplog):
    """The bug N4 fixed, as it was: the control for the test above."""
    from openskydive_bridge.jiuwen_agent import JiuwenAgent
    from openskydive_bridge.window_frames import DeliveredFrames, Frame

    agent = JiuwenAgent({})
    pictures = []

    async def look(authorize):
        agent._authorize = authorize
        pictures.append(await DeliveredFrames(picture_reply, agent._gated).latest("Mail"))

    foreground = FakeForeground()
    overlay = Overlay(Scripted(lists_the_apps_inside_the_step(foreground, look)), foreground=foreground)
    with caplog.at_level("WARNING", logger="openskydive_bridge.authorizer"):
        await overlay.start()
        await overlay.until("confirm")
        await overlay.send("answer", task="t1", id="c1", allow=True)
        await overlay.until("done")
    assert isinstance(pictures[0], Frame), pictures
    assert "not recognised" in caplog.text


async def test_private_mode_lets_the_bridge_list_no_apps():
    seen = []

    async def run(on_event, authorize):
        seen.append(await authorize.may_look("print(computer.list_apps())"))
        seen.append(await authorize.may_look('computer.app("Mail").read()'))
        return "done"

    overlay = Overlay(Scripted(run), scope=MAIL)
    await overlay.start()
    await overlay.until("done")
    assert seen[0] is not None and "Private mode" in seen[0] and seen[1] is None


class Desk:
    """The desktop's clock and last input, as the test sets them (hands_off reads them)."""

    def __init__(self):
        self.now = 1000.0
        self.last_input = 0.0

    def clock(self):
        return self.now

    def idle(self):
        return self.now - self.last_input


async def test_a_key_pressed_a_second_after_the_start_while_the_model_thinks_pauses_the_run():
    """(desktop 12-16 22:23, calc_keypause, a warm run) The real HandsOff, Authorizer and arbiter: a key
    pressed while the model is thinking, a second after the start, pauses the run before its next click."""
    from openskydive_bridge.hands_off import HandsOff

    desk = Desk()
    overlay = Overlay(FakeAgent([READ, CLICK], step_delay=0.2), confirm=False,
                      hands_off=HandsOff(desk.idle, desk.clock))
    await overlay.start()
    await overlay.until("step")
    desk.now += 1.0  # a second after the start, the agent thinking about its next step
    desk.last_input = desk.now
    await overlay.until("paused")
    assert overlay.of("paused")[0] == event("paused", reason="Paused: you used the mouse or keyboard", resumable=True)
    assert len(overlay.of("step")) == 1, "the click did not run"


async def test_the_pointer_moving_off_allow_after_the_answer_pauses_nothing():
    """(review 6, A) The real HandsOff, Authorizer and arbiter: the user answers Allow, the step runs, and the
    pointer keeps moving off the button for 1.5 s while the model thinks: that input follows on from the
    answer, so the next click runs unpaused. (With the whole grace cut to 0.5 s, it paused.)"""
    import asyncio

    from openskydive_bridge.hands_off import HandsOff

    desk = Desk()
    tail_done = asyncio.Event()
    answers = []

    async def run(on_event, authorize):
        answers.append(await authorize(*SEND))
        on_event("tool_call", {"name": "computer_use", "arguments": {"code": SEND[1], "title": SEND[0]}})
        on_event("tool_result", {"name": "computer_use", "result": {}})
        await tail_done.wait()  # the model thinking about its next step
        answers.append(await authorize(*CLICK))
        return "done"

    overlay = Overlay(Scripted(run), hands_off=HandsOff(desk.idle, desk.clock))
    await overlay.start()
    await overlay.until("confirm")
    await overlay.send("answer", task="t1", id="c1", allow=True)
    while not answers:
        await asyncio.sleep(0.001)
    for _ in range(15):  # a move every 0.1 s, looked at every few ms
        desk.now += 0.1
        desk.last_input = desk.now
        await asyncio.sleep(0.02)
    tail_done.set()
    await overlay.until("done")
    assert overlay.of("paused") == [], "the pointer leaving Allow paused the run"
    assert answers == [None, None]


async def test_a_task_from_an_overlay_that_shows_pictures_lets_its_questions_carry_one():
    seen = []

    def records(on_event, authorize):
        async def run():
            seen.append(authorize.pictures)
            return "done"

        return run()

    overlay = Overlay(Scripted(records, records, records, records))
    await overlay.send("start", task="t1", text="Click the lit cells", mode="act", ui=["confirm_picture"])
    await overlay.until("done")
    await overlay.send("follow_up", task="t1", text="Again", ui=["confirm_picture"])
    await overlay.until("done", 2)
    await overlay.send("follow_up", task="t1", text="Again")  # an overlay that does not say so
    await overlay.until("done", 3)
    await overlay.send("start", task="t2", text="Click", mode="act", ui=["something_else"])
    await overlay.until("done", 4)
    assert seen == [True, True, False, False]
