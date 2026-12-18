"""watch_and_click's area mode: the area asked about, every click held there, and each way it stops.

The pictures are a small game board drawn here (the end-to-end negatives are in test_area_negatives).
"""

import asyncio
import time
from io import BytesIO
from types import SimpleNamespace

import pytest
from PIL import Image, ImageDraw

from openskydive_bridge.authorizer import valid_preview
from openskydive_bridge.frame_source import Shot
from openskydive_bridge.pixels import decode
from openskydive_bridge.watch_area import (ABSENT_FRAMES, CHECK_DEADLINE, CHECK_EVERY, FIRST_STALE_LIMIT, HALF_SECOND,
                                          MAX_AGE,
                                          MODEL_PAD, MODEL_SIDE, NO_REACTION, REACT_WAIT, area_box, model_scale,
                                          model_view, placed)
from openskydive_bridge.watch_click import WatchAndClick, click_code
from openskydive_bridge.window_frames import RULERS, Frame
from openskydive_bridge.locate_model import Located

from .desk_fakes import StillDesk, overlay_freed, overlay_ready

SIZE = (600, 500)
REGION = [100, 100, 420, 420]  # 8 x 8 cells of 40 px, 32 px of colour each
GREY, BLUE = (200, 200, 200), (47, 107, 255)


def cell_middle(c, r):
    return REGION[0] + c * 40 + 20, REGION[1] + r * 40 + 20


def board(lit=None, title="Board", app="Board", dialog=False, cover=False, size=SIZE, side=32, striped=False, lines=(),
          colour=BLUE):
    """``side``: the lit block's side, centred in its cell; ``striped``: white lines inside the lit block;
    ``lines``: text lines (text, x, y) the text recognition reports there, in the window picture's px."""
    width, height = size
    image = Image.new("RGB", (width + RULERS[0], height + RULERS[1]), (232, 232, 232))
    image.paste((246, 246, 246), (0, 0, width, height))
    draw = ImageDraw.Draw(image)
    for c in range(8):
        for r in range(8):
            x, y = REGION[0] + c * 40 + 4, REGION[1] + r * 40 + 4
            draw.rectangle((x, y, x + 31, y + 31), fill=GREY)
            if (c, r) == lit:
                mx, my = cell_middle(c, r)
                x0, y0 = mx - side // 2, my - side // 2
                draw.rectangle((x0, y0, x0 + side - 1, y0 + side - 1), fill=colour)
                if striped:
                    for k in range(y0 + 3, y0 + side - 3, 4):  # its border keeps it one block
                        draw.line((x0 + 3, k, x0 + side - 4, k), fill=(255, 255, 255))
    if dialog:
        draw.rectangle((0, 440, width, 470), fill=(20, 20, 20))
    if cover:
        draw.rectangle((120, 150, 400, 380), fill=(255, 255, 255))
    out = BytesIO()
    image.save(out, format="PNG")
    frame = Frame(out.getvalue(), image.width, image.height, 0.0, caption=f'Window 0: "{title}"' + (f", App: {app}" if app else ""),
                  margins=RULERS)
    elements = [[text, (x - 20) * 2, (y - 6) * 2, 40 * 2, 12 * 2] for text, x, y in lines]
    return frame, {"elements": elements, "source": [width * 2, height * 2]}


class Desk:
    """Pictures in turn (the last repeats), the clicks, and what the bridge was asked, with a clock moved by steps."""

    def __init__(self, scenes, answer=None, later=None, read_takes=0.05, click_takes=0.02, ask_takes=0.0):
        self.scenes, self.answer, self.later = list(scenes), answer, later
        self.now = 0.0
        self.read_takes, self.click_takes, self.ask_takes = read_takes, click_takes, ask_takes
        self.log, self.asked, self.windows = [], [], []
        self.last = None
        self.region = REGION  # the area the model is shown

    def clock(self):
        return self.now

    async def read(self, app, window=None):
        self.windows.append(window)
        asked = self.now
        self.now += self.read_takes
        scene = self.scenes.pop(0) if len(self.scenes) > 1 else self.scenes[0]
        self.last = scene
        frame, found = board(**scene)
        return Frame(frame.data, frame.width, frame.height, asked, caption=frame.caption, margins=frame.margins), found

    async def step(self, name, arguments):
        self.log.append(("click", arguments["code"]))
        self.now += self.click_takes
        return SimpleNamespace(isError=False, content=[])

    async def authorize(self, title, code, **keywords):
        self.asked.append((title, code, keywords))
        if keywords.get("probe"):
            return None
        if keywords.get("always_ask"):
            return self.answer
        self.now += self.ask_takes
        return self.later


class Model:
    """Points at the lit cell of the picture last read (in the crop it is shown: the area and a band), or at nothing."""

    name = "stand-in"

    def __init__(self, desk, score=0.9):
        self.desk, self.score = desk, score

    def locate(self, image, description):
        lit = self.desk.last.get("lit")
        if lit is None:
            return Located(5.0, 5.0, 0.05)
        x, y = cell_middle(*lit)
        view = model_view(tuple(self.desk.region), self.desk.last.get("size", SIZE))
        assert image.size == (view[2] - view[0], view[3] - view[1])
        return Located(x - view[0], y - view[1], self.score)


class Hands:
    def __init__(self, after=None):
        self.after, self.clicks, self.grace = after, 0, None

    def started(self, grace=None):
        self.grace = grace

    def acting(self):
        pass

    def acted(self):
        self.clicks += 1

    def user_active(self):
        return self.after is not None and self.clicks >= self.after

    def readable(self):
        return True


async def inline(function, *args):
    return function(*args)


def loop(desk, *, model=Model, front=lambda: 5, holds=lambda: 0, hands=None, revoked=None, moved=None,
         frames=None, on_cycle=None):
    async def nap(seconds):
        desk.now += seconds

    return WatchAndClick(desk.read, model(desk), desk.step, desk.authorize, watch=hands or Hands(), holds=holds,
                         sleep=nap, clock=desk.clock, run=inline, front=front,
                         revoke=(revoked.append if revoked is not None else (lambda agreement: None)),
                         user_moved=moved, desk=StillDesk(), hands_busy=overlay_ready, hands_free=overlay_freed,
                         frames=frames, on_cycle=on_cycle)


def go(clicker, region=REGION, seconds=30, most=20):
    return asyncio.run(clicker({"app": 7, "target": "the lit cell", "max_seconds": seconds, "max_clicks": most,
                                    "region": region}))


def moving(n, start=0):
    return [{"lit": ((start + i) % 8, (start + 3 * i) % 8)} for i in range(n)]


def clicked(desk):
    return [code for kind, code in desk.log]


def test_the_area_is_checked_before_anything_is_asked():
    content = SIZE
    assert "four numbers" in area_box([1, 2, 3], content)
    assert "inside the window" in area_box([0, 0, 700, 100], content)
    assert "at least 112" in area_box([0, 0, 100, 300], content)
    assert "at most 60%" in area_box([0, 0, 590, 490], content)
    assert area_box([100.4, 100, 420, 420.6], content) == (100, 100, 420, 421)
    for region in ([10, 10, 50, 50], [0, 0, 600, 500], [float("nan"), 0, 200, 200], [True, 0, 200, 200]):
        desk = Desk([{"lit": (2, 3)}])
        done = go(loop(desk), region=region)
        assert done.ended == "bad_area" and not [a for a in desk.asked if a[2].get("always_ask")], region


def test_the_question_says_where_in_the_bridges_words_with_the_half_second_and_a_thumbnail():
    desk = Desk([{"lit": (2, 3)}], answer="Not run: the user said no.")
    done = go(loop(desk))
    assert done.ended == "refused" and not desk.log
    question, code, options = desk.asked[-1]
    assert HALF_SECOND in question and placed((100, 100, 420, 420), SIZE) in question
    assert "the middle of the window" in placed((200, 150, 400, 350), SIZE)
    assert "32x32 px of colour #2f6bff" in question and "up to 20 clicks within 30 s" in question
    assert code == click_code(7, *cell_middle(2, 3), 0) and options["always_ask"]
    assert options["repeat"].window == 0
    assert valid_preview(options["preview"]) and len(options["preview"]) < 98304


def test_it_clicks_the_lit_cell_where_it_shows_and_records_each_clicks_age():
    desk = Desk(moving(12))
    revoked = []
    hands = Hands()
    done = go(loop(desk, revoked=revoked, hands=hands), most=6)
    assert done.ended == "limit_clicks" and done.clicks == 6
    assert clicked(desk) == [click_code(7, *cell_middle(*s["lit"]), 0) for s in moving(7)[1:]]
    ages = [c["read_to_click_ms"] for c in done.record["cycles"] if "read_to_click_ms" in c]
    assert len(ages) == 6 and all(0 < age <= MAX_AGE * 1000 for age in ages)
    assert done.record["read_to_click_ms"] == sorted(ages)
    assert len(revoked) == 1 and revoked[0].area == (104, 104, 416, 416) and hands.grace == 0.5
    assert set(desk.windows[1:]) == {0}  # every look after the first reads the window asked about


def test_a_picture_too_old_to_click_is_looked_at_again_and_twice_in_a_row_ends_it():
    desk = Desk(moving(10), read_takes=0.7)
    done = go(loop(desk))
    assert done.ended == "too_slow" and done.clicks == 0 and not desk.log
    stale = [c for c in done.record["cycles"] if "late_ms" in c]
    assert len(stale) == FIRST_STALE_LIMIT == 3 and all(c["late_ms"] > MAX_AGE * 1000 for c in stale)


def test_before_the_first_click_one_more_old_picture_is_let_pass_never_clicked_on():
    """The desktop run's seed 3: a page that waits for its first click brings no new frame, so the first looks are
    driver reads near MAX_AGE. Two too old and the third in time: clicked. After a click, two in a row end it."""
    class Reads(Desk):
        async def read(self, app, window=None):
            self.read_takes = self.slow.pop(0) if self.slow else 0.05
            return await super().read(app, window)

    desk = Reads(moving(10))
    desk.slow = [0.05, 0.7, 0.7, 0.05]  # the question's, then two too old, then one in time
    done = go(loop(desk), most=2)
    assert done.clicks == 2 and len(clicked(desk)) == 2
    assert all(c["read_to_click_ms"] <= MAX_AGE * 1000 for c in done.record["cycles"] if "read_to_click_ms" in c)
    desk = Reads(moving(10))
    desk.slow = [0.05, 0.05, 0.7, 0.7]  # a click, then two too old in a row
    done = go(loop(desk))
    assert done.ended == "too_slow" and done.clicks == 1


def test_a_slow_answer_from_the_bridge_leaves_the_click_unsent():
    desk = Desk(moving(10), ask_takes=0.6)
    done = go(loop(desk))
    assert done.ended == "too_slow" and not desk.log
    assert done.record["cycles"][-1]["late_ms"] > MAX_AGE * 1000 and "read_to_click_ms" not in done.record


def test_another_app_in_front_after_the_first_click_stops_it():
    fronts = iter([5, 5, 9])
    desk = Desk(moving(10))
    done = go(loop(desk, front=lambda: next(fronts, 9)))
    assert done.ended == "front_changed" and done.clicks == 1


def test_without_a_readable_front_app_it_does_not_run():
    desk = Desk(moving(3))
    done = go(loop(desk, front=lambda: None))
    assert done.ended == "unsafe" and not desk.log and not desk.asked


def test_clicks_that_change_nothing_stop_it():
    desk = Desk([{"lit": (2, 3)}])  # stays lit whatever is clicked
    done = go(loop(desk))
    assert done.ended == "no_reaction" and done.clicks == NO_REACTION


def test_no_target_for_long_enough_stops_it():
    desk = Desk([{"lit": (2, 3)}, {"lit": (4, 4)}, {"lit": None}])
    done = go(loop(desk))
    assert done.ended == "absent" and done.clicks == 1
    assert len(done.record["cycles"]) <= ABSENT_FRAMES + 1


def test_a_dialog_around_the_area_or_a_card_over_it_stops_it():
    desk = Desk([{"lit": (2, 3)}, {"lit": (4, 4)}, {"lit": (5, 1), "dialog": True}])
    assert go(loop(desk)).ended == "outside_changed"
    desk = Desk([{"lit": (2, 3)}, {"lit": (4, 4)}, {"lit": (5, 1), "cover": True}])
    assert go(loop(desk)).ended == "covered"


def test_a_window_with_another_title_stops_it():
    desk = Desk([{"lit": (2, 3)}, {"lit": (4, 4)}, {"lit": (5, 1), "title": "Shop"}])
    done = go(loop(desk))
    assert done.ended == "window_changed" and done.clicks == 1


def test_a_window_that_changed_while_asked_is_not_clicked():
    desk = Desk([{"lit": (2, 3)}, {"lit": (4, 4), "dialog": True}])
    done = go(loop(desk))
    assert done.ended == "changed_while_asked" and not desk.log


def test_your_input_stops_it_and_pauses_the_run_and_a_pause_stops_it():
    moved = []
    desk = Desk(moving(10))
    done = go(loop(desk, hands=Hands(after=2), moved=lambda: moved.append(1)))
    assert done.ended == "user_input" and done.clicks == 2 and moved == [1]
    pauses = iter([0, 0, 0, 0, 1])
    desk = Desk(moving(10))
    assert go(loop(desk, holds=lambda: next(pauses, 1))).ended == "paused"


def test_a_click_the_bridge_holds_stops_it():
    desk = Desk(moving(10), later="Not run: the repeated clicking the user agreed to has ended.")
    done = go(loop(desk))
    assert done.ended == "held" and not desk.log


# --- with the bridge's own Authorizer ----------------------------------------------------------------------------


def test_with_the_real_authorizer_it_asks_once_shows_the_thumbnail_and_holds_clicks_to_the_area():
    from .test_always_ask import authorizer_for

    authorizer, _, questions = authorizer_for()
    events = []
    shown_to = authorizer._run._emit  # noqa: SLF001 - see what the overlay is sent, and still answer it

    def emit(event):
        events.append((event.type, event.fields))
        shown_to(event)

    authorizer._run._emit = emit  # noqa: SLF001
    desk = Desk(moving(8))
    desk.authorize = authorizer
    revoked = []
    clicker = loop(desk, revoked=revoked)
    done = go(clicker, most=4)
    assert done.ended == "limit_clicks" and done.clicks == 4 and len(questions) == 1
    shown = [fields for kind, fields in events if kind == "confirm"]
    assert len(shown) == 1 and valid_preview(shown[0]["preview"])
    assert "preview" not in repr(done.record)  # the thumbnail is never in the run log's record


def test_an_area_over_the_windows_own_buttons_is_refused_on_macos_and_windows():
    from openskydive_bridge.same_control import buttons_corner, touches

    assert buttons_corner((600, 500), 2.0, "darwin") == (0, 0, 84, 44)
    assert buttons_corner((600, 500), 1.0, "win32") == (320, 0, 600, 64)
    assert buttons_corner((600, 500), 2.0, "linux") is None
    assert touches((80, 40, 300, 300), buttons_corner((600, 500), 2.0, "darwin"))
    assert not touches((84, 44, 300, 300), buttons_corner((600, 500), 2.0, "darwin"))
    for system, region in (("darwin", [20, 20, 300, 300]), ("win32", [400, 10, 590, 200])):
        desk = Desk([{"lit": (2, 3)}])
        clicker = loop(desk)
        clicker._area._system = system  # noqa: SLF001 - the system the window is on
        done = go(clicker, region=region)
        assert done.ended == "bad_area" and "own close, minimize and zoom" in done.text, system
        assert not [a for a in desk.asked if a[2].get("always_ask")]


def _decoded(url):
    import base64

    return Image.open(BytesIO(base64.b64decode(url.split(",", 1)[1])))


def test_the_picture_is_480_px_long_and_a_small_or_flat_targets_zoom_is_added_under_it():
    from openskydive_bridge.color_block import Block
    from openskydive_bridge.watch_area import area_preview

    image = Image.new("RGB", (1400, 900), (240, 240, 240))
    ImageDraw.Draw(image).rectangle((600, 400, 631, 431), fill=BLUE)
    big = _decoded(area_preview((1400, 900), image, (300, 100, 900, 700), (615, 415),
                                Block((600, 400, 632, 432), BLUE, 0.0)))
    assert big.width == 480 and big.height > 480  # the 480 px overview, and the target zoomed under it
    flat = _decoded(area_preview((1400, 900), image, (50, 380, 1350, 492), (615, 415),
                                 Block((600, 400, 632, 432), BLUE, 0.0)))
    assert flat.width == 480 and flat.height > 120  # a 1300 x 112 area: its zoom makes it readable
    plain = _decoded(area_preview((1400, 900), image, (500, 300, 740, 540), (615, 415),
                                  Block((600, 400, 632, 432), BLUE, 0.0)))
    assert max(plain.size) == 480 and plain.height == plain.width  # 32 px shown at 48: no zoom needed


def test_without_a_picture_nothing_is_asked_and_the_window_text_goes_apart_as_read():
    desk = Desk([{"lit": (2, 3)}])
    clicker = loop(desk)
    clicker._area._preview = lambda *args: None  # noqa: SLF001 - no picture could be made
    done = go(clicker)
    assert done.ended == "no_preview" and not [a for a in desk.asked if a[2].get("always_ask")]


def test_the_window_text_and_the_target_are_asked_with_scrubbed_then_cut_to_their_limits(monkeypatch):
    from openskydive_bridge import watch_area
    from openskydive_bridge.authorizer import MORE_TEXT, sendable
    from openskydive_bridge.redact import Redactor

    key = "ab12cd34"
    read = ["x" * 75 + key] + [f"Row {n}" for n in range(9)]
    monkeypatch.setattr(watch_area, "lines_in", lambda lines, area: list(read))
    desk = Desk([{"lit": (2, 3)}], answer="Not run: the user chose Skip.")
    clicker = loop(desk)
    scrub = Redactor((key,)).scrub
    clicker._area._scrub = scrub  # noqa: SLF001 - the key the bridge would scrub as it sends
    target = "the lit cell " + "z" * 200
    asyncio.run(clicker({"app": 7, "target": target[:80], "max_seconds": 30, "max_clicks": 20, "region": REGION}))
    keywords = next(a[2] for a in desk.asked if a[2].get("always_ask"))
    shown = keywords["screen_text"]
    assert len(shown) == 8 and shown[-1] == MORE_TEXT and key not in shown[0] and len(shown[0]) == 80
    assert sendable(keywords["preview"], shown, keywords["target"], scrub)


def test_once_asked_the_loop_keeps_no_whole_picture_of_the_window():
    import gc
    import weakref

    from openskydive_bridge import watch_area

    pictures = []
    decode = watch_area.decode

    def kept(data):
        image = decode(data)
        pictures.append(weakref.ref(image))
        return image

    watch_area.decode = kept
    try:
        desk = Desk([{"lit": (2, 3)}])  # stays lit: the loop runs until clicks change nothing
        asked_at = []
        answer = desk.authorize

        async def authorize(title, code, **keywords):
            if keywords.get("always_ask"):
                asked_at.append(len(pictures))
            elif asked_at and len(pictures) > asked_at[0] + 1:  # a later click: the first picture is long looked at
                gc.collect()
                assert pictures[0]() is None, "the picture asked about is still held"
            return await answer(title, code, **keywords)

        desk.authorize = authorize
        done = go(loop(desk))
        assert done.ended == "no_reaction" and done.clicks == NO_REACTION
    finally:
        watch_area.decode = decode


# --- the audit of 4b6e648: what was not held or not tested --------------------------------------------------------


def asked_about(desk):
    return [a for a in desk.asked if a[2].get("always_ask")]


def test_a_click_that_does_not_finish_within_2_s_ends_it():
    import time

    from openskydive_bridge.watch_area import CLICK_TIMEOUT

    desk = Desk(moving(4))

    async def hang(name, arguments):
        desk.log.append(("click", arguments["code"]))
        await asyncio.sleep(10)

    clicker = loop(desk)
    clicker._area._step = hang  # noqa: SLF001 - the toolkit's click never answers
    began = time.monotonic()
    done = go(clicker)
    took = time.monotonic() - began
    assert CLICK_TIMEOUT == 2.0 and done.ended == "driver_timeout" and "within 2 s" in done.text
    assert 1.9 <= took < 5 and done.clicks == 0 and len(desk.log) == 1


def test_a_window_whose_size_changed_stops_it():
    desk = Desk([{"lit": (2, 3)}, {"lit": (4, 4)}, {"lit": (5, 1), "size": (620, 500)}])
    done = go(loop(desk))
    assert done.ended == "window_changed" and done.clicks == 1 and "size" in done.text


def test_an_area_wider_or_taller_than_90_percent_of_the_window_is_refused_before_anything_is_asked():
    # 560 x 150 px is 28% of a 600 x 500 window, but 93% of its width.
    assert "at most 90%" in area_box([20, 100, 580, 250], SIZE)
    assert "at most 90%" in area_box([100, 10, 250, 480], SIZE)
    assert area_box([30, 100, 570, 250], SIZE) == (30, 100, 570, 250)  # 540 px: 90% exactly
    desk = Desk([{"lit": (2, 3)}])
    done = go(loop(desk), region=[20, 100, 580, 250])
    assert done.ended == "bad_area" and "90%" in done.text and not asked_about(desk) and not desk.log


def test_a_target_smaller_than_16_px_in_the_models_input_is_refused():
    # An 18 px block, in what the model is shown (the area and its band, ``model_view``): a 320 px area is shown as
    # 400 px, at its own size (18 px); a 540 px one as the window's 600 px (13 px); a 500 px one as 580 px (13.9 px),
    # though the area alone would have been 16.1 px: the band is counted.
    desk = Desk([{"lit": (2, 3), "side": 18}], answer="Not run: the user chose Skip.")
    assert go(loop(desk)).ended == "refused"  # asked about: big enough
    for region in ((30, 100, 570, 420), (50, 100, 550, 420)):
        desk = Desk([{"lit": (2, 3), "side": 18}])
        desk.region = region
        done = go(loop(desk), region=list(desk.region))
        assert done.ended == "bad_area" and "18x18 px, is too small for the model" in done.text, region
        assert not asked_about(desk) and not desk.log


def test_the_model_is_shown_the_area_and_a_band_around_it_kept_inside_the_window():
    assert MODEL_PAD == 40
    assert model_view((100, 100, 420, 420), SIZE) == (60, 60, 460, 460)
    assert model_view((20, 10, 580, 480), SIZE) == (0, 0, 600, 500)  # never past the window's part of the picture
    assert model_view((0, 0, 200, 200), SIZE) == (0, 0, 240, 240)
    assert model_scale((100, 100, 420, 420), SIZE) == 1.0  # 400 px: at its own pixels
    assert model_scale((30, 100, 570, 420), SIZE) == MODEL_SIDE / 600


def test_a_lit_cell_at_the_areas_edge_is_clicked_and_a_point_in_the_band_is_not():
    """The model sees the cells just outside the area (the band); what is clicked is still only inside it."""
    seen = []

    class Edge(Model):
        def locate(self, image, description):
            seen.append(image.size)
            return super().locate(image, description)

    desk = Desk([{"lit": (7, 7)}] * 2 + [{"lit": (0, 0)}])  # the question, then the area's two corner cells
    clicker = loop(desk, model=Edge)
    done = go(clicker, most=2)
    assert done.clicks == 2 and seen and set(seen) == {(400, 400)}
    assert clicked(desk) == [click_code(7, *cell_middle(7, 7), 0), click_code(7, *cell_middle(0, 0), 0)]

    class Band(Model):
        looks = 0

        def locate(self, image, description):
            self.looks += 1
            if self.looks > 1:  # after the question's look: in the band, right of the area
                view = model_view(tuple(self.desk.region), SIZE)
                return Located(REGION[2] + 20 - view[0], 200 - view[1], self.score)
            return super().locate(image, description)

    desk = Desk([{"lit": (2, 3)}])
    clicker = loop(desk, model=Band)
    done = go(clicker)
    assert not clicked(desk) and done.ended == "absent" and "the model pointed outside the area" in done.text


def test_a_first_candidate_that_is_not_a_block_asks_nothing():
    for scene, why in (({"lit": (2, 3), "side": 4}, "too small to be told"),
                       ({"lit": (2, 3), "striped": True}, "not of one even colour")):
        desk = Desk([scene])
        done = go(loop(desk))
        assert done.ended == "not_a_block" and why in done.text, scene
        assert not asked_about(desk) and not desk.log


def test_new_words_in_the_area_stop_it_and_a_changing_score_does_not():
    score = [("Score 1", 200, 410)]
    desk = Desk([{"lit": (2, 3), "lines": [("Score 0", 200, 410)]}, {"lit": (4, 4), "lines": score},
                 {"lit": (5, 1), "lines": [("Score 2", 200, 410)]},
                 {"lit": (6, 2), "lines": [("Score 3", 200, 410), ("Game over", 260, 300)]}])
    done = go(loop(desk))
    assert done.ended == "new_text" and done.clicks == 2 and "'game over'" in done.text


def test_a_misread_line_in_its_place_goes_on_and_a_near_one_elsewhere_stops():
    life = ("Buy a life", 200, 410)
    desk = Desk([{"lit": (2, 3), "lines": [life]}, {"lit": (4, 4), "lines": [("buy a lite", 201, 411)]},
                 {"lit": (5, 1), "lines": [("Buy a Iife", 198, 409)]},
                 {"lit": (6, 2), "lines": [life, ("Buy a lift", 200, 300)]}])
    done = go(loop(desk))
    assert done.ended == "new_text" and done.clicks == 2 and "'buy a lift'" in done.text


def test_the_question_warns_of_words_in_the_area_without_quoting_them_and_not_of_numbers_alone():
    def question(lines):
        desk = Desk([{"lit": (2, 3), "lines": lines}], answer="Not run: the user chose Skip.")
        go(loop(desk))
        return asked_about(desk)[0][0]

    numbers = question([("1250", 200, 410), ("3", 300, 410)])
    assert "There is text" not in numbers and "There is no text" not in numbers
    assert "There is no text in the area." in question([])
    words = question([("1250", 200, 410), ("Buy a life", 300, 410), ("Lives left", 140, 410)])
    assert "There is text in the area (2 lines that are more than numbers, shown below" in words
    # the window's words stay out of the question, which remote clients get; they travel in screen_text only
    assert "Buy a life" not in words and "Lives left" not in words and "1250" not in words
    one = question([("Game over", 300, 410)])
    assert "(1 line that is more than numbers" in one and "Game over" not in one


def test_the_question_names_the_app_by_the_drivers_name_never_by_the_bare_reference():
    for ref in (0, 7):
        desk = Desk([{"lit": (2, 3), "app": "Board Game"}], answer="Not run: the user chose Skip.")
        asyncio.run(loop(desk)({"app": ref, "target": "the lit cell", "max_seconds": 30, "max_clicks": 20,
                                "region": REGION}))
        question = asked_about(desk)[0][0]
        assert question.startswith("Click in Board Game, again and again,"), question
        assert f"Click in {ref}," not in question


def test_without_the_drivers_app_name_the_question_says_this_window_and_never_its_title():
    # The title is window text the page controls; the question reaches remote clients, window text never does.
    desk = Desk([{"lit": (2, 3), "app": None, "title": "Score board token ab12cd34"}],
                answer="Not run: the user chose Skip.")
    asyncio.run(loop(desk)({"app": 0, "target": "the lit cell", "max_seconds": 30, "max_clicks": 20,
                            "region": REGION}))
    question = asked_about(desk)[0][0]
    assert question.startswith("Click in this window, again and again,"), question
    assert "Score board" not in question and "ab12cd34" not in question and "Click in 0," not in question


def test_a_key_on_screen_never_reaches_the_question():
    from openskydive_bridge.redact import Redactor

    key = "ab12cd34"
    desk = Desk([{"lit": (2, 3), "lines": [(f"token {key}", 200, 410)]}], answer="Not run: the user chose Skip.")
    clicker = loop(desk)
    clicker._area._scrub = Redactor((key,)).scrub  # noqa: SLF001
    go(clicker)
    question = asked_about(desk)[0][0]
    assert key not in question and "token" not in question


def test_no_target_on_the_very_first_look_asks_nothing():
    desk = Desk([{"lit": None}])
    done = go(loop(desk))
    assert done.ended == "absent" and done.text.startswith("Not run:") and not asked_about(desk) and not desk.log


def test_the_agreed_block_gone_from_the_area_after_the_yes_ends_it_before_any_click():
    # R9: the first picture after the yes must still show the swatch somewhere in the area, not count as one miss.
    for later in ({"lit": None}, {"lit": (4, 4), "colour": (255, 140, 0)}, {"lit": (4, 4), "side": 20}):
        desk = Desk([{"lit": (2, 3)}, later])
        done = go(loop(desk))
        assert done.ended == "changed_while_asked" and done.clicks == 0 and not desk.log, later
        assert "no longer shows anywhere in the area" in done.text and len(done.record["cycles"]) == 1
    desk = Desk([{"lit": (2, 3)}, {"lit": (7, 7)}], answer=None)  # shown elsewhere in the area: it goes on
    assert go(loop(desk), most=1).ended == "limit_clicks"


def test_a_click_whose_block_changes_size_counts_as_a_reaction():
    # After each click the lit block grows from 32 to 38 px: its old place still shows only its colour, evenly,
    # so only its size tells the click had an effect (R7). The grown one is not the agreed size: not clicked.
    scenes = [{"lit": (2, 3)}, {"lit": (2, 3)}, {"lit": (2, 3), "side": 38}, {"lit": (2, 3)},
              {"lit": (2, 3), "side": 38}, {"lit": (2, 3)}, {"lit": (2, 3), "side": 38}, {"lit": (2, 3)}]
    done = go(loop(Desk(scenes)), most=20)
    reacted = [c["reacted"] for c in done.record["cycles"] if "reacted" in c]
    assert reacted[:3] == [True, True, True]  # then the last picture repeats: clicks that change nothing
    assert done.ended == "no_reaction" and done.clicks == 4 + 3 - 1


def test_after_the_first_click_an_unreadable_front_app_allows_no_second_click():
    fronts = iter([5, None])
    desk = Desk(moving(6))
    done = go(loop(desk, front=lambda: next(fronts, None)))
    assert done.ended == "front_unknown" and done.clicks == 1 and len(desk.log) == 1
    assert "could not be read" in done.text


def test_every_click_names_the_window_read_and_the_agreement_holds_it():
    desk = Desk(moving(4))
    revoked = []
    done = go(loop(desk, revoked=revoked), most=3)
    assert done.clicks == 3 and all(code.endswith(", window=0))") for code in clicked(desk))
    assert revoked[0].window == 0


def test_your_input_pauses_the_bridges_run_through_the_real_authorizer():
    from .test_always_ask import authorizer_for

    authorizer, arbiter, _ = authorizer_for()
    desk = Desk(moving(8))
    desk.authorize = authorizer
    before = arbiter.epoch
    clicker = loop(desk, hands=Hands(after=1), holds=lambda: authorizer.holds, moved=authorizer.user_moved)
    sent = desk.step

    async def step(name, arguments):  # the toolkit's call yields to the loop, as a real one does
        await asyncio.sleep(0)
        return await sent(name, arguments)

    clicker._area._step = step  # noqa: SLF001
    done = go(clicker)
    assert done.ended == "user_input" and done.clicks == 1
    assert arbiter.paused and arbiter.epoch == before + 1 and not arbiter.free


# --- the review of 009f150 ------------------------------------------------------------------------------------------


def _strings(value):
    """Every string in a run log line, keys included, however deep."""
    if isinstance(value, str):
        yield value
    elif isinstance(value, dict):
        for key, item in value.items():
            yield from _strings(key)
            yield from _strings(item)
    elif isinstance(value, (list, tuple)):
        for item in value:
            yield from _strings(item)


def test_text_on_screen_never_reaches_the_run_log_only_the_reason_code_does(tmp_path):
    import json

    from openskydive_bridge.run_log import RunLog

    # The words are in the area from the question on (so they are not new), and come to lie on the lit block: each
    # such look is a miss whose reason quotes them. Words outside the area are read too.
    lines = [("Bonus round", *cell_middle(4, 4)), ("Player Zebulon", 300, 60)]
    desk = Desk([{"lit": (2, 3), "lines": lines}, {"lit": (6, 6), "lines": lines}] + [{"lit": (4, 4), "lines": lines}])
    done = go(loop(desk))
    assert done.ended == "absent" and done.clicks == 1 and "bonus round" in done.text  # the answer may say it
    log = RunLog.start(tmp_path)
    log.mark("watch_and_click", **done.record)  # as jiuwen_local_tools records it
    written = [json.loads(line) for line in log.path.read_text(encoding="utf-8").splitlines()]
    words = {"bonus", "round", "player", "zebulon"}
    leaked = [text for text in _strings(written) if any(word in text.lower() for word in words)]
    assert leaked == []
    assert {c.get("miss") for c in written[0]["cycles"]} >= {"text_on_block"}


def test_your_move_while_the_bridge_answers_about_a_click_stops_it_before_that_click_is_sent():
    """WORST_EXTRA_CLICKS rests on the check just before sending: a move made while the Authorizer is still answering
    is after every earlier check, and once a click returns the pointer's place is taken for the loop's own, so a click
    sent after that move would hide it and the loop would go on clicking."""
    from openskydive_bridge.watch_area import WORST_EXTRA_CLICKS

    from .desk_fakes import StillDesk

    still = StillDesk()
    desk = Desk(moving(20))
    answered = desk.authorize
    moved_at: list[int] = []

    async def authorize(title, code, **keywords):
        answer = await answered(title, code, **keywords)
        if keywords.get("repeat") is not None and not keywords.get("always_ask") and len(clicked(desk)) == 2:
            await asyncio.sleep(0)  # the bridge takes a moment to answer, and you move the mouse meanwhile
            if not moved_at:
                still.at = (still.at[0] + 40, still.at[1])
                moved_at.append(len(clicked(desk)))
        return answer

    desk.authorize = authorize
    clicker = loop(desk)
    clicker._area._desk = still  # noqa: SLF001 - the desk whose pointer you move
    done = go(clicker, most=10)
    extra = done.clicks - moved_at[0]
    assert done.ended == "user_input" and "pointer moved" in done.text
    assert extra <= WORST_EXTRA_CLICKS and done.clicks == 2


# --- a frame source: frames instead of a driver read per click --------------------------------------------------

class StreamDesk(Desk):
    """As ``Desk``, with a click that lets other tasks run (the background driver read)."""

    async def step(self, name, arguments):
        result = await super().step(name, arguments)
        for _ in range(3):
            await asyncio.sleep(0)
        return result


class Stream:
    """A frame source (``frame_source.FrameSource``) for the window: ``frames`` in turn (a scene; None: a still screen; text: the stream stopped)."""

    def __init__(self, desk, frames, age=0.01, change_after=None):
        self.desk, self.frames, self.age, self.change_after = desk, list(frames), age, change_after
        self.seq, self.calls, self.closed, self.opened = 0, 0, False, []

    def open(self, caption, title, content):
        self.opened.append((caption, title, content))
        return self

    def next(self, after, wait):
        """``wait`` 0: a frame only when one is already there (a scene with ``ready``)."""
        if wait == 0 and not (self.frames and isinstance(self.frames[0], dict) and self.frames[0].get("ready")):
            return None
        self.calls += 1
        item = self.frames.pop(0) if self.frames else None
        if not isinstance(item, dict):
            self.desk.now += wait if item is None else 0
            return item
        self.seq += 1
        self.desk.now += 0.005
        item = {key: value for key, value in item.items() if key != "ready"}
        self.desk.last = item
        frame, _ = board(**item)
        image = decode(frame.data).crop((0, 0, *item.get("size", SIZE)))
        return Shot(image, time.monotonic() - self.age, self.seq)

    def window_change(self):
        return "the window moved" if self.change_after is not None and self.calls >= self.change_after else None

    def close(self):
        self.closed = True


def at(*cell):
    return click_code(7, *cell_middle(*cell), 0)


def test_with_a_stream_the_clicks_come_from_its_frames_and_the_driver_is_read_only_before():
    desk = StreamDesk([{"lit": (2, 3)}])
    frames = moving(6, start=3)
    stream = Stream(desk, [{"lit": (2, 3)}] + frames)
    done = go(loop(desk, frames=stream.open), most=5)
    assert done.clicks == 5 and done.record["frames"] == "used" and stream.opened
    assert clicked(desk) == [at(2, 3)] + [at(*f["lit"]) for f in frames[:4]]
    assert len(desk.windows) == 2  # the question's read and the first after the yes; none per click
    assert [c.get("source") for c in done.record["cycles"]][1:] == ["frames"] * 4
    assert stream.closed  # closed however it ends


def test_a_stream_whose_first_frame_does_not_agree_with_the_drivers_picture_is_not_used():
    for first, why in (({"lit": None}, "does not show in the source"), ({"lit": (2, 3), "dialog": True}, "changed")):
        desk = StreamDesk([{"lit": (2, 3)}] * 2 + moving(4, start=3))
        stream = Stream(desk, [first])
        done = go(loop(desk, frames=stream.open), most=3)
        assert done.record["frames"].startswith("not used") and why in done.record["frames"], first
        assert stream.closed and done.clicks == 3
        assert len(desk.windows) == 1 + len(done.record["cycles"])  # the question's, then a driver read every cycle
    desk = StreamDesk([{"lit": (2, 3)}] * 2 + moving(4, start=3))
    done = go(loop(desk, frames=lambda *args: "no screen stream helper here"), most=3)
    assert done.record["frames"] == "no screen stream helper here" and done.clicks == 3


def test_with_a_stream_the_window_moving_ends_it_at_once():
    desk = StreamDesk([{"lit": (2, 3)}])
    stream = Stream(desk, [{"lit": (2, 3)}] + moving(6, start=3), change_after=3)
    done = go(loop(desk, frames=stream.open))
    assert done.ended == "window_changed" and "the window moved" in done.text and stream.closed
    assert done.clicks == 3  # the driver's picture, then the two frames before the move was seen


class ConfirmingStream(Stream):
    """As ``Stream``, vouching on a still screen that its newest frame is still the screen (``again``), ``vouch`` in
    turn (True: confirmed ``age`` s ago; False: it cannot vouch)."""

    def __init__(self, desk, frames, vouch, **kwargs):
        super().__init__(desk, frames, **kwargs)
        self.vouch, self.last, self.asked = list(vouch), None, []

    def next(self, after, wait):
        shot = super().next(after, wait)
        if isinstance(shot, Shot):
            self.last = shot
        return shot

    def again(self, seq):
        self.asked.append(seq)
        if not (self.vouch and self.vouch.pop(0)) or self.last is None or self.last.seq != seq:
            return None
        return Shot(self.last.image, time.monotonic() - 0.03, seq)


def test_on_a_still_screen_the_newest_frame_is_used_again_only_where_the_source_vouches_for_it():
    desk = StreamDesk([{"lit": (2, 3)}] * 2 + [{"lit": (6, 6)}] * 3)
    stream = ConfirmingStream(desk, [{"lit": (2, 3)}, {"lit": (4, 4)}, None, None], vouch=[True, False])
    done = go(loop(desk, frames=stream.open), most=4)
    cycles = done.record["cycles"]
    assert stream.asked == [2, 2]  # the newest frame handed out
    assert cycles[2].get("confirmed") is True and cycles[2]["source"] == "frames"  # vouched: no driver read
    assert cycles[2]["frame_age_ms"] < 100
    assert cycles[3].get("still") is True and "source" not in cycles[3]  # not vouched: the driver, as before
    assert clicked(desk) == [at(2, 3), at(4, 4), at(4, 4), at(6, 6)]


def test_a_still_screen_is_read_from_the_driver_and_a_stopped_stream_leaves_the_driver_every_cycle():
    desk = StreamDesk([{"lit": (2, 3)}] * 2 + [{"lit": (6, 6)}, {"lit": (1, 1)}, {"lit": (0, 5)}])
    stream = Stream(desk, [{"lit": (2, 3)}, {"lit": (4, 4)}, None, "the screen stream stopped: gone"])
    done = go(loop(desk, frames=stream.open), most=5)
    assert clicked(desk) == [at(2, 3), at(4, 4), at(6, 6), at(1, 1), at(0, 5)]
    cycles = done.record["cycles"]
    assert cycles[2].get("still") is True and "source" not in cycles[2]  # read from the driver
    assert done.record["frames_stopped"] == "the screen stream stopped: gone" and stream.closed


def test_frames_from_before_the_clicks_effect_are_passed_over():
    desk = StreamDesk([{"lit": (2, 3)}])
    stream = Stream(desk, [{"lit": (2, 3)}, {"lit": (2, 3)}, {"lit": (2, 3)}, {"lit": (5, 1)}, {"lit": (6, 2)}])
    done = go(loop(desk, frames=stream.open), most=3)
    assert clicked(desk) == [at(2, 3), at(5, 1), at(6, 2)] and done.clicks == 3


def test_a_stream_frame_older_than_max_age_is_not_clicked():
    desk = StreamDesk([{"lit": (2, 3)}])
    stream = Stream(desk, [{"lit": (2, 3)}] + moving(6, start=3), age=MAX_AGE + 0.05)
    done = go(loop(desk, frames=stream.open))
    assert done.ended == "too_slow" and clicked(desk) == [at(2, 3)]


def test_new_words_in_the_area_are_found_by_the_background_read_and_end_it():
    desk = StreamDesk([{"lit": (2, 3)}] * 2 + [{"lit": (2, 3), "lines": (("Game over", 260, 260),)}],
                      click_takes=0.3)
    stream = Stream(desk, [{"lit": (2, 3)}] + moving(40, start=3))
    done = go(loop(desk, frames=stream.open))
    assert done.ended == "new_text" and "game over" in done.text and stream.closed
    assert done.record["cycles"][-1].get("by_check") and done.record["checks"]
    # The worst case: words just after a background read are seen at the read after the next one, at most
    # CHECK_EVERY plus a read later; at 0.3 s a click here that is about four clicks.
    assert done.clicks <= 1 + (CHECK_EVERY + 0.1) / 0.3 + 2


def test_with_a_stream_the_title_is_held_by_the_background_read():
    desk = StreamDesk([{"lit": (2, 3)}] * 2 + [{"lit": (2, 3), "title": "Another"}], click_takes=0.3)
    stream = Stream(desk, [{"lit": (2, 3)}] + moving(40, start=3))
    done = go(loop(desk, frames=stream.open))
    assert done.ended == "window_changed" and done.record["cycles"][-1].get("by_check")


def test_the_area_loop_depends_on_the_frame_source_interface_only():
    import ast
    import inspect

    from openskydive_bridge import watch_area

    imported = {node.module for node in ast.walk(ast.parse(inspect.getsource(watch_area)))
                if isinstance(node, ast.ImportFrom) and node.module}
    assert "frame_source" in imported and not imported & {"area_stream", "screen_stream"}


# --- the background driver read: late, slow, failing (review of fe3dedb) -------------------------------------------

class CheckDesk(StreamDesk):
    """Reads after the first two (the question's, the first after the yes) are the background ones: ``how`` says
    what the first of them does ("stall": never answers; ("slow", s): answers after s of the clock; "raise")."""

    def __init__(self, scenes, how, **options):
        super().__init__(scenes, **options)
        self.how, self.reads = how, 0

    async def read(self, app, window=None):
        self.reads += 1
        if self.reads == 3:
            if self.how == "stall":
                await asyncio.Event().wait()
            elif self.how == "raise":
                raise RuntimeError("driver gone")
            else:
                until = self.now + self.how[1]
                while self.now < until:
                    await asyncio.sleep(0)
        return await super().read(app, window)


def test_a_background_read_past_its_deadline_leaves_the_driver_every_cycle_before_any_more_frame_clicks():
    desk = CheckDesk([{"lit": (2, 3)}] * 2 + moving(20, start=1), "stall", click_takes=0.3)
    stream = Stream(desk, [{"lit": (2, 3)}] + moving(40, start=3))
    done = go(loop(desk, frames=stream.open), most=12)
    assert "took over 1 s" in done.record["frames_stopped"] and stream.closed and done.clicks == 12
    cycles = done.record["cycles"]
    late = next(i for i, c in enumerate(cycles) if "source" not in c and i > 0)
    assert all("source" not in c for c in cycles[late:])  # the driver from there on
    # Frame clicks in all: up to the first background read, then up to its deadline (a cycle here is about 0.3 s).
    frame_clicks = sum(1 for c in cycles if c.get("source") == "frames" and "read_to_click_ms" in c)
    assert frame_clicks <= (CHECK_EVERY + CHECK_DEADLINE) / 0.3 + 2


def test_a_slow_background_read_within_its_deadline_keeps_the_frames():
    desk = CheckDesk([{"lit": (2, 3)}], ("slow", 0.6), click_takes=0.3)
    stream = Stream(desk, [{"lit": (2, 3)}] + moving(40, start=3))
    done = go(loop(desk, frames=stream.open), most=12)
    assert "frames_stopped" not in done.record and done.clicks == 12 and len(done.record["checks"]) >= 2


def test_a_background_read_that_raises_ends_it_with_why():
    desk = CheckDesk([{"lit": (2, 3)}], "raise", click_takes=0.3)
    stream = Stream(desk, [{"lit": (2, 3)}] + moving(40, start=3))
    done = go(loop(desk, frames=stream.open))
    assert done.ended == "no_picture" and "background read of the window failed (RuntimeError)" in done.text
    assert stream.closed


def test_a_frame_source_that_raises_is_dropped_and_closed():
    class Raising(Stream):
        def __init__(self, *args, fail="window_change", **options):
            super().__init__(*args, **options)
            self.fail = fail

        def window_change(self):
            if self.fail == "window_change" and self.calls >= 2:
                raise OSError("shared memory gone")
            return None

        def next(self, after, wait):
            if self.fail == "next" and self.calls >= 1:
                self.calls += 1
                raise OSError("helper gone")
            return super().next(after, wait)

    for fail, where in (("window_change", "frames_stopped"), ("next", "frames_stopped")):
        desk = StreamDesk([{"lit": (2, 3)}] * 2 + moving(6, start=3))
        stream = Raising(desk, [{"lit": (2, 3)}] + moving(6, start=5), fail=fail)
        done = go(loop(desk, frames=stream.open), most=4)
        assert "failed (OSError)" in done.record[where] and stream.closed and done.clicks == 4, fail
    # Failing on its first frame: not used, and closed.
    desk = StreamDesk([{"lit": (2, 3)}] * 2 + moving(6, start=3))
    stream = Raising(desk, [], fail="next")
    stream.calls = 1
    done = go(loop(desk, frames=stream.open), most=2)
    assert done.record["frames"] == "not used: it failed (OSError)" and stream.closed and done.clicks == 2


def test_a_press_flash_over_by_the_newest_frame_is_not_taken_for_a_reaction():
    desk = StreamDesk([{"lit": (2, 3)}])
    stream = Stream(desk, [{"lit": (2, 3)}, {"lit": None}, {"lit": (2, 3), "ready": True}, {"lit": (5, 1)},
                           {"lit": (6, 2)}])
    done = go(loop(desk, frames=stream.open), most=3)
    assert clicked(desk) == [at(2, 3), at(5, 1), at(6, 2)]


def test_a_source_that_changes_every_frame_does_not_hold_a_cycle_past_react_wait():
    class Busy(Stream):
        """Every frame is already there (an animating target): the clicked block changed in each."""

        def next(self, after, wait):
            if not self.frames:
                self.frames = [{"lit": ((self.seq % 7) + 1, 1), "ready": True}]
            self.frames[0] = {**self.frames[0], "ready": True}
            shot = super().next(after, wait)
            if isinstance(shot, Shot):
                self.desk.now += 0.02  # the frame's conversion and the check take time
            return shot

    desk = StreamDesk([{"lit": (2, 3)}])
    stream = Busy(desk, [{"lit": (2, 3)}, {"lit": (5, 1)}])
    done = go(loop(desk, frames=stream.open), most=3)
    assert done.clicks == 3
    assert all(c["frame_ms"] <= (REACT_WAIT + 0.03) * 1000 for c in done.record["cycles"] if c.get("source"))


def test_an_opener_that_raises_leaves_the_driver_every_cycle():
    def opener(*args):
        raise RuntimeError("no helper process")

    desk = StreamDesk([{"lit": (2, 3)}] * 2 + moving(4, start=3))
    done = go(loop(desk, frames=opener), most=3)
    assert done.record["frames"] == "the frame source could not open (RuntimeError)" and done.clicks == 3


def test_frames_are_pasted_on_the_rulers_when_the_drivers_content_holds_them():
    """On the desktop the driver's ``content`` was the whole picture, rulers too (964x918 for a 900x880 window):
    the source is opened for the window's own part, and its frames are pasted on the rulers alone."""
    from openskydive_bridge.watch_area import Look, _pasted, _window_part

    frame, _ = board(lit=(2, 3))
    picture = decode(frame.data)
    content = picture.size  # the rulers counted in, as the driver's content was there
    looked = Look(frame, picture, (), (0, "Board"), None, content, 1.0)
    part, backdrop = _window_part(looked)
    assert part == SIZE and backdrop.size == content
    assert backdrop.crop((0, 0, *SIZE)).getextrema() == ((0, 0), (0, 0), (0, 0))  # no window pixels kept
    assert backdrop.crop((SIZE[0], 0, *content)).tobytes() == picture.crop((SIZE[0], 0, *content)).tobytes()
    shot = picture.crop((0, 0, *SIZE))
    assert _pasted(backdrop, shot).tobytes() == picture.convert("RGB").tobytes()  # the driver's picture again


def test_every_clicked_cycle_records_when_it_reached_each_stage_in_order():
    desk = StreamDesk([{"lit": (2, 3)}])
    stream = Stream(desk, [{"lit": (2, 3)}] + moving(4, start=3))
    done = go(loop(desk, frames=stream.open), most=3)
    order = ["looked", "checked", "model", "matched", "before_front", "front", "authorized", "sent", "clicked"]
    for cycle in done.record["cycles"]:
        at = cycle["at"]
        assert list(at) == order and [at[name] for name in order] == sorted(at.values())


class FrontStream(Stream):
    """As ``Stream``, telling the app in front: ``fronts`` in turn ((known, pid)), the last one repeated."""

    def __init__(self, desk, frames, fronts, **kwargs):
        super().__init__(desk, frames, **kwargs)
        self.fronts, self.asked_front = list(fronts), 0

    def front(self):
        self.asked_front += 1
        return self.fronts.pop(0) if len(self.fronts) > 1 else self.fronts[0]


def test_the_app_in_front_comes_from_the_source_where_it_can_tell_else_from_the_system():
    desk = StreamDesk([{"lit": (2, 3)}])
    system = []

    def front():
        system.append(1)
        return 5

    stream = FrontStream(desk, [{"lit": (2, 3)}] + moving(6, start=3), [(True, 5), (False, None), (True, 5)])
    done = go(loop(desk, frames=stream.open, front=front), most=4)
    assert done.clicks == 4 and stream.asked_front == 3
    assert [c.get("front_from") for c in done.record["cycles"] if "front_from" in c] == ["source", "system", "source"]
    # the check that it can be read at all, where the first click left it, and once when the source could not tell
    assert len(system) == 3


def test_another_app_in_front_by_the_sources_word_ends_it_before_the_click():
    desk = StreamDesk([{"lit": (2, 3)}])
    stream = FrontStream(desk, [{"lit": (2, 3)}] + moving(6, start=3), [(True, 5), (True, 9)])
    done = go(loop(desk, frames=stream.open, front=lambda: 5), most=5)
    assert done.ended == "front_changed" and done.clicks == 2
    stream = FrontStream(desk := StreamDesk([{"lit": (2, 3)}]), [{"lit": (2, 3)}] + moving(6, start=3), [(True, None)])
    done = go(loop(desk, frames=stream.open, front=lambda: 5), most=5)
    assert done.ended == "front_changed" and done.clicks == 1  # openSkydive's own bar, or none: not the app


def test_the_area_question_reaches_the_bridges_authorizer_through_the_agent_with_its_picture_text_and_target():
    # The product path: the jiuwen agent's own gate (_gated) is watch_and_click's authorize, and the run's
    # Authorizer behind it. What the area mode shows with its question must reach the overlay's confirm as made.
    from openskydive_bridge.arbiter import Arbiter
    from openskydive_bridge.authorizer import Authorizer
    from openskydive_bridge.confirmation import Confirmations
    from openskydive_bridge.gate import Gate
    from openskydive_bridge.jiuwen_agent import JiuwenAgent
    from openskydive_bridge.run import Run
    from openskydive_bridge.scope import EveryApp

    confirmations, confirms = Confirmations(), []

    def emit(event):
        if event.type == "confirm":
            confirms.append(dict(event.fields))
            confirmations.answer(event.fields["id"], False)

    run = Run("t1", emit)
    arbiter = Arbiter(lambda: confirmations.waiting)
    arbiter.begin(run.say)
    agent = JiuwenAgent({})
    agent._authorize = Authorizer(run, Gate("act", EveryApp(), confirm=False), confirmations, arbiter,  # noqa: SLF001
                                  on_refused=lambda title, code: None, pictures=True)
    desk = Desk([{"lit": (2, 3), "lines": [("Lives left", 140, 410)]}])
    made = []
    clicker = loop(desk)

    async def seen(title, code, **options):  # what the area mode made, on its way to the agent's gate
        if options.get("always_ask"):
            made.append(options)
        return await agent._gated(title, code, **options)  # noqa: SLF001

    clicker._area._authorize = seen  # noqa: SLF001
    done = go(clicker)
    assert done.ended == "refused" and not clicked(desk)
    assert len(made) == 1 and len(confirms) == 1
    sent = confirms[0]
    assert valid_preview(sent["preview"]) and sent["preview"] == made[0]["preview"]
    assert sent["screen_text"] == made[0]["screen_text"] and "Lives left" in sent["screen_text"]
    assert sent["target"] == made[0]["target"] == "the lit cell"


def test_each_cycle_goes_to_the_run_log_as_it_ends_with_numbers_and_codes_alone():
    """The run log has every cycle even when the call never returns (the app closed), and no window text."""
    import json

    from openskydive_bridge.watch_area import cycle_line

    told = []
    desk = Desk([{"lit": (2, 3), "lines": [("Score 0", 200, 410)]}, {"lit": (4, 4), "lines": [("Score 1", 200, 410)]},
                 {"lit": (5, 1), "lines": [("Score 2", 200, 410), ("Game over", 260, 300)]}])
    done = go(loop(desk, on_cycle=told.append))
    assert done.ended == "new_text" and "'game over'" in done.text
    assert [line["n"] for line in told] == list(range(1, len(done.record["cycles"]) + 1))
    assert told == [cycle_line(n, c) for n, c in enumerate(done.record["cycles"], 1)]
    assert any("model_ms" in line and "at" in line for line in told)
    written = json.dumps(told).lower()
    assert "score" not in written and "game" not in written
    kept = cycle_line(3, {"model_ms": 1.5, "reacted": True, "miss": "low_score", "at": {"model": 2.0, "x": "y"},
                          "detail": "Game over", "source": "x" * 41, "lines": [("Game over", 1, 2)],
                          "model_parts": {"queue": 0.4, "vision": 90.0, "note": "Game over"}})
    assert kept == {"n": 3, "model_ms": 1.5, "reacted": True, "miss": "low_score", "at": {"model": 2.0},
                    "model_parts": {"queue": 0.4, "vision": 90.0}}


def test_a_run_log_that_fails_never_stops_the_clicking():
    def broken(line):
        raise OSError("disk full")

    desk = Desk(moving(8))
    done = go(loop(desk, on_cycle=broken), most=4)
    assert done.ended == "limit_clicks" and done.clicks == 4


class Stopping(Model):
    """Cancelled from outside at the model's fourth look, after some clicks."""

    calls = 0

    def locate(self, image, description):
        type(self).calls += 1
        if type(self).calls == 4:
            raise asyncio.CancelledError()
        return super().locate(image, description)


def test_a_cancelled_call_keeps_what_it_did_where_it_can_be_logged():
    """Cancelled from outside (a new instruction, the app closing): its record says so and stays reachable."""
    told = []
    clicker = loop(Desk(moving(12)), model=type("Stop", (Stopping,), {"calls": 0}), on_cycle=told.append)
    try:
        go(clicker)
        raise AssertionError("not cancelled")
    except asyncio.CancelledError:
        pass
    partial = clicker.partial()
    assert partial["ended"] == "stopped" and partial["clicks"] >= 2 and len(told) == len(partial["cycles"])


def test_the_tool_logs_a_cancelled_calls_record_and_the_area_modes_cycles_as_a_count():
    jiuwen_local_tools = pytest.importorskip("openskydive_bridge.jiuwen_local_tools",
                                             reason="the agent's tools need openjiuwen, which CI does not install")
    told, logged = [], []
    clicker = loop(Desk(moving(12)), model=type("Stop", (Stopping,), {"calls": 0}), on_cycle=told.append)
    tool = jiuwen_local_tools.WatchAndClickTool(clicker, logged.append)
    arguments = {"app": 7, "target": "the lit cell", "max_seconds": 30, "max_clicks": 20, "region": REGION}
    try:
        asyncio.run(tool.invoke(arguments))
        raise AssertionError("not cancelled")
    except asyncio.CancelledError:
        pass
    assert len(logged) == 1 and logged[0].ended == "stopped" and logged[0].record["ended"] == "stopped"
    line = jiuwen_local_tools.logged(logged[0].record)
    assert line["cycles"] == len(told) and line["mode"] == "area"
    assert jiuwen_local_tools.logged({"cycles": [{}], "clicks": 1}) == {"cycles": [{}], "clicks": 1}  # control mode
