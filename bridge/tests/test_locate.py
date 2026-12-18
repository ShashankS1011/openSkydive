import asyncio
from io import BytesIO

import pytest
from PIL import Image

from openskydive_bridge.locate import Locate, unusable
from openskydive_bridge.locate_model import Located
from openskydive_bridge.window_frames import Frame


def png(width=300, height=200) -> bytes:
    out = BytesIO()
    Image.new("RGB", (width, height), (200, 200, 200)).save(out, "PNG")
    return out.getvalue()


def frame(**facts) -> Frame:
    return Frame(png(), 300, 200, 0.0, **facts)


class Frames:
    def __init__(self, answer):
        self.answer = answer
        self.asked = []

    async def latest(self, app):
        self.asked.append(app)
        return self.answer


class Model:
    name = "stand-in"

    def __init__(self, point=Located(120.4, 80.6, 0.71)):
        self.point = point
        self.seen = []

    def locate(self, image, description):
        self.seen.append((image.size, description))
        return self.point


async def test_the_target_is_found_in_a_fresh_picture_and_given_in_its_pixels():
    frames, model = Frames(frame(on_screen=True)), Model()
    found = await Locate(frames, model)({"app": "Calculator", "target": "the 7 key"})
    assert frames.asked == ["Calculator"] and model.seen == [((300, 200), "the 7 key")]
    assert found.point == Located(120, 81, 0.71)
    assert "(120, 81)" in found.text and "300x200" in found.text and "0.71" in found.text
    assert found.record["result"] == "found" and found.record["target_len"] == len("the 7 key")
    assert "the 7 key" not in str(found.record)


async def test_the_model_runs_off_the_event_loop():
    ran = []

    async def run(function, *args):
        ran.append(function)
        return function(*args)

    model = Model()
    await Locate(Frames(frame()), model, run=run)({"app": "A", "target": "x"})
    assert ran == [model.locate]


async def test_no_picture_means_no_model_call_and_the_reason_is_told():
    model = Model()
    found = await Locate(Frames("Paused: you used the mouse or keyboard"), model)({"app": "A", "target": "x"})
    assert found.point is None and model.seen == []
    assert found.text == "Not found: Paused: you used the mouse or keyboard."


async def test_a_window_not_on_screen_or_with_stale_coordinates_is_not_pointed_at():
    for facts in ({"on_screen": False}, {"points_usable": False}):
        model = Model()
        found = await Locate(Frames(frame(**facts)), model)({"app": "A", "target": "x"})
        assert found.point is None and model.seen == [] and found.text.startswith("Not found: ")
    assert unusable(frame(on_screen=None)) is None


async def test_a_point_outside_the_picture_is_not_given():
    found = await Locate(Frames(frame()), Model(Located(300, 10, 0.9)))({"app": "A", "target": "x"})
    assert found.point is None and found.record["result"] == "outside"


async def test_an_unreadable_picture_is_not_given_to_the_model():
    model = Model()
    found = await Locate(Frames(Frame(b"junk", 300, 200, 0.0)), model)({"app": "A", "target": "x"})
    assert found.point is None and model.seen == []


async def test_missing_or_empty_arguments_run_nothing():
    frames = Frames(frame())
    for arguments in (None, {}, {"app": "A"}, {"app": " ", "target": "x"}, {"app": "A", "target": 3}):
        found = await Locate(frames, Model())(arguments)
        assert found.point is None and found.text.startswith("Not run:")
    assert frames.asked == []


async def test_a_stop_while_the_model_runs_ends_the_call():
    started = asyncio.Event()

    async def run(function, *args):
        started.set()
        await asyncio.sleep(10)

    task = asyncio.create_task(Locate(Frames(frame()), Model(), run=run)({"app": "A", "target": "x"}))
    await started.wait()
    task.cancel()
    done, _ = await asyncio.wait({task}, timeout=1)
    assert task in done and task.cancelled()


class Failing:
    name = "stand-in"

    def __init__(self, error):
        self.error = error
        self.calls = 0

    def locate(self, image, description):
        self.calls += 1
        raise self.error


async def test_a_model_that_cannot_run_is_told_as_not_available_with_its_reason():
    from openskydive_bridge.locate_model import BackendError

    model = Failing(BackendError("model.safetensors is not the pinned revision 8f87b366: its content differs"))
    found = await Locate(Frames(frame(on_screen=True)), model)({"app": "A", "target": "x"})
    assert found.point is None and found.text.startswith("Not available: the local model cannot run now: ")
    assert "content differs" in found.text and found.record["result"] == "model unavailable"


async def test_any_other_model_failure_is_told_too_and_never_raised_into_the_agent():
    found = await Locate(Frames(frame(on_screen=True)), Failing(RuntimeError("MPS backend out of sync")))(
        {"app": "A", "target": "x"})
    assert found.point is None and found.text == "Not available: the local model failed (RuntimeError)."
    assert found.record["result"] == "model failed"


async def test_an_answer_that_is_not_a_number_is_not_a_point():
    found = await Locate(Frames(frame(on_screen=True)), Model(Located(float("nan"), 3, 0.5)))(
        {"app": "A", "target": "x"})
    assert found.point is None and "not a number" in found.text


async def test_a_failed_load_is_said_at_once_on_later_calls_and_the_load_time_is_noted():
    from openskydive_bridge.locate_model import OnFirstUse

    loads = []

    def broken():
        loads.append(1)
        raise ImportError("numpy")

    locate = Locate(Frames(frame(on_screen=True)), OnFirstUse("stand-in", broken))
    first = await locate({"app": "A", "target": "x"})
    second = await locate({"app": "A", "target": "x"})
    assert loads == [1] and "loading the model failed: ImportError" in first.text and second.text == first.text

    loaded = await Locate(Frames(frame(on_screen=True)), OnFirstUse("stand-in", Model))({"app": "A", "target": "x"})
    assert loaded.point is not None and isinstance(loaded.record["load_ms"], float)


async def test_a_low_score_is_not_found_and_its_guess_is_not_given_as_a_point():
    found = await Locate(Frames(frame(on_screen=True)), Model(Located(120.4, 80.6, 0.08)))(
        {"app": "A", "target": "the star"})
    assert found.point is None and found.record["result"] == "low score"
    assert found.text.startswith("Not found with enough confidence: nothing in the app's latest picture")
    assert "'the star'" in found.text and "0.08" in found.text and "may not be in the window" in found.text
    assert "120" not in found.text and "81" not in found.text, "no coordinates the model could click"


async def test_the_threshold_comes_from_the_setting():
    from openskydive_bridge.locate import MIN_SCORE, min_score

    assert min_score({}) == MIN_SCORE and min_score({"OPENSKYDIVE_LOCATE_MIN_SCORE": "0.4"}) == 0.4
    assert min_score({"OPENSKYDIVE_LOCATE_MIN_SCORE": "x"}) == MIN_SCORE
    found = await Locate(Frames(frame()), Model(Located(10, 10, 0.3)), min_score=0.4)({"app": "A", "target": "x"})
    assert found.point is None


async def test_a_region_narrows_the_picture_and_the_point_is_given_in_the_whole_picture():
    model = Model(Located(10, 20, 0.9))
    found = await Locate(Frames(frame()), model)({"app": "A", "target": "x", "region": [100, 50, 220, 170]})
    assert model.seen == [((120, 120), "x")] and found.point == Located(110, 70, 0.9)
    assert found.record["region"] == [120, 120]


async def test_a_region_that_is_too_small_or_not_numbers_runs_nothing():
    for region in ([0, 0, 10, 10], [0, 0, 100, 100], [290, 190, 400, 300], "all", [1, 2, 3], [0, 0, True, 50]):
        model = Model()
        found = await Locate(Frames(frame()), model)({"app": "A", "target": "x", "region": region})
        assert found.point is None and found.text.startswith("Not run:") and model.seen == []


async def test_a_point_found_is_kept_in_the_driver_for_its_picture_and_the_name_is_given():
    from openskydive_bridge.locate import point_binder

    calls, asked = [], []

    async def call(name, arguments):
        calls.append(arguments["code"])
        from types import SimpleNamespace

        return SimpleNamespace(isError=False, content=[])

    async def authorize(title, code):
        asked.append(code)
        return None

    locate = Locate(Frames(frame()), Model(), bind=point_binder(call, authorize))
    found = await locate({"app": "Calculator", "target": "the 7 key"})
    assert calls == asked == ['osd_locate_1 = computer.app("Calculator").point((120, 81))']
    assert 'computer.app("Calculator").click(at=osd_locate_1)' in found.text and found.record["bound"]
    again = await locate({"app": "Calculator", "target": "the 8 key"})
    assert "osd_locate_2" in again.text


async def test_when_the_point_cannot_be_kept_the_bare_point_is_still_given():
    from openskydive_bridge.locate import point_binder

    async def call(name, arguments):
        raise ConnectionError("gone")

    async def refuse(title, code):
        return "Not run: paused"

    for binder in (point_binder(call, lambda title, code: asyncio.sleep(0)), point_binder(call, refuse)):
        found = await Locate(Frames(frame()), Model(), bind=binder)({"app": "A", "target": "x"})
        assert found.point == Located(120, 81, 0.71) and "click(at=(120, 81))" in found.text
        assert found.record["bound"] is False


async def test_a_guess_is_not_kept():
    bound = []

    async def bind(app, x, y):
        bound.append((x, y))
        return "osd_locate_1"

    found = await Locate(Frames(frame()), Model(Located(10, 10, 0.05)), bind=bind)({"app": "A", "target": "x"})
    assert found.point is None and bound == []


async def test_a_found_point_is_not_said_to_prove_the_target_is_there():
    """On a real machine (line 4, 8a849cb, Windows CPU) absent targets scored 0.66-0.92: the model
    points at the most similar element (no Delete button: it pointed at Cancel)."""
    from openskydive_bridge.locate import PROMPT_SECTION, TOOL_DESCRIPTION

    found = await Locate(Frames(frame()), Model())({"app": "A", "target": "the Delete button"})
    assert found.point is not None
    assert "most like" in found.text and "even when the target is not there" in found.text
    assert "may not be there" not in TOOL_DESCRIPTION and "even when it is not there" in TOOL_DESCRIPTION
    assert "even when it is not there" in PROMPT_SECTION


async def test_the_answer_is_a_candidate_with_what_the_check_found_under_it():
    from openskydive_bridge.point_check import Checked

    checked = []

    async def check(app, frame, x, y):
        checked.append((app, x, y))
        return Checked('Under the point the picture shows the text "Cancel".', "text", "Cancel")

    found = await Locate(Frames(frame()), Model(), check=check)({"app": "A", "target": "the Delete button"})
    assert checked == [("A", 120, 81)]
    assert found.text.startswith("Candidate for 'the Delete button': (120, 81)")
    assert 'the text "Cancel"' in found.text and found.record["checked"] == "text"
    assert "points at" not in found.text  # never said as if it were the target

    guess = await Locate(Frames(frame()), Model(Located(10, 10, 0.05)), check=check)({"app": "A", "target": "x"})
    assert guess.point is None and len(checked) == 1  # a guess is not checked


async def test_a_low_score_is_a_candidate_above_the_floor_with_a_region_suggested_only_without_one():
    from openskydive_bridge.locate import LOW_SCORE, MIN_SCORE

    assert MIN_SCORE == 0.1 and LOW_SCORE == 0.5
    found = await Locate(Frames(frame(on_screen=True)), Model(Located(120, 80, 0.3)))({"app": "A", "target": "the star"})
    assert found.point is not None and found.record["result"] == "found"
    assert found.text.startswith("Candidate for 'the star': (120, 80)")
    assert "the model gives one even when the target is not there" in found.text  # the same words as before
    assert "look again with `region` around this candidate (at least 112 px each way)" in found.text
    regional = await Locate(Frames(frame(on_screen=True)), Model(Located(60, 60, 0.3)))(
        {"app": "A", "target": "the star", "region": [0, 0, 150, 150]})
    assert regional.point is not None and "look again with `region`" not in regional.text
    high = await Locate(Frames(frame(on_screen=True)), Model(Located(120, 80, 0.7)))({"app": "A", "target": "the star"})
    assert "look again with `region`" not in high.text


# Review 4, N3: no call of locate waits for ever on the model or the driver.

async def test_a_model_that_does_not_answer_in_time_is_not_available_and_later_calls_wait_for_it(monkeypatch):
    from openskydive_bridge import locate as module

    monkeypatch.setattr(module, "MODEL_TIMEOUT", 0.01)
    release = asyncio.Event()

    async def run(function, *args):
        await release.wait()
        return function(*args)

    locate = Locate(Frames(frame()), Model(), run=run)
    first = await locate({"app": "A", "target": "x"})
    assert first.point is None and "did not answer within 0.01 s" in first.text
    assert first.record["result"] == "model timed out"
    second = await locate({"app": "A", "target": "x"})
    assert second.point is None and "still working on an earlier picture" in second.text
    release.set()
    await asyncio.sleep(0)
    await asyncio.sleep(0)
    third = await locate({"app": "A", "target": "x"})
    assert third.point is not None and third.record["result"] == "found"


async def test_a_call_stopped_while_the_model_runs_keeps_later_calls_from_running_beside_it():
    """A stop cancels the call, not the model's thread: the next call answers "still working", never a second
    inference at the same time."""
    release, running, most = asyncio.Event(), [0], [0]

    async def run(function, *args):
        running[0] += 1
        most[0] = max(most[0], running[0])
        try:
            await release.wait()
            return function(*args)
        finally:
            running[0] -= 1

    locate = Locate(Frames(frame()), Model(), run=run)
    stopped = asyncio.ensure_future(locate({"app": "A", "target": "x"}))
    while running[0] == 0:
        await asyncio.sleep(0)
    stopped.cancel()
    with pytest.raises(asyncio.CancelledError):
        await stopped
    second = await asyncio.wait_for(locate({"app": "A", "target": "x"}), 1)  # a second inference would wait here
    assert second.point is None and "still working on an earlier picture" in second.text
    assert most[0] == 1
    release.set()
    for _ in range(3):
        await asyncio.sleep(0)
    third = await locate({"app": "A", "target": "x"})
    assert third.point is not None and most[0] == 1


async def test_keeping_the_point_that_does_not_answer_in_time_gives_the_bare_point(monkeypatch):
    from openskydive_bridge import locate as module
    from openskydive_bridge.locate import point_binder

    monkeypatch.setattr(module, "BIND_TIMEOUT", 0.01)

    async def allow(title, code):
        return None

    async def hangs(name, arguments):
        await asyncio.Event().wait()

    found = await Locate(Frames(frame()), Model(), bind=point_binder(hangs, allow))({"app": "A", "target": "x"})
    assert found.point is not None and found.record["bound"] is False and "click(at=(120, 81))" in found.text


async def test_a_check_that_does_not_answer_in_time_gives_the_bare_point_not_a_name_the_reset_dropped():
    """A check cut off by its limit cancels the driver call, which resets the driver and drops osd_locate_N:
    the answer then offers the numbers only."""
    from openskydive_bridge.locate import point_binder
    from openskydive_bridge.point_check import text_checker

    async def allow(title, code):
        return None

    async def keeps(name, arguments):
        from types import SimpleNamespace
        return SimpleNamespace(isError=False, content=[])

    async def hangs(name, arguments):
        await asyncio.Event().wait()

    found = await Locate(Frames(frame()), Model(), bind=point_binder(keeps, allow),
                         check=text_checker(hangs, allow, timeout=0.01))({"app": "A", "target": "x"})
    assert found.point is not None and found.record["bound"] is False
    assert "osd_locate" not in found.text and "click(at=(120, 81))" in found.text
    assert "Not checked: the window could not be read again." in found.text


def test_with_timing_the_record_gets_each_stage_and_the_wait_for_the_models_thread():
    import time

    from openskydive_bridge.locate import locate_with

    class Timed:
        def __init__(self, parts):
            self.parts = parts

        def locate(self, image, description):
            parts = None if self.parts is None else {"entered": time.monotonic(), **self.parts}
            return Located(3, 4, 0.9, parts=parts)

    async def later(function, *args):
        await asyncio.sleep(0.02)  # the thread pool taking its time
        return function(*args)

    record: dict = {}
    point = asyncio.run(locate_with(Timed({"prep": 5.0, "vision": 90.0, "language": 180.0, "head": 20.0}), None,
                                    "x", later, record))
    assert (point.x, point.y) == (3, 4)
    parts = record["model_parts"]
    assert parts["queue"] >= 15 and {k: v for k, v in parts.items() if k != "queue"} == {
        "prep": 5.0, "vision": 90.0, "language": 180.0, "head": 20.0}
    untimed: dict = {}
    asyncio.run(locate_with(Timed(None), None, "x", later, untimed))
    assert "model_parts" not in untimed
