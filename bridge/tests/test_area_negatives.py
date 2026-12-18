"""watch_and_click's area mode against what looks like its target but is not, end to end.

Each test plays a game board (``area_scenes``: real pictures as the driver delivers them, with
rulers, a 2x capture's text lines and the window's caption) through ``WatchAndClick(region=...)``
with the bridge's own ``Authorizer`` (asked once, answered yes, holding every later click to the
agreed app, area, count and time). The model is a stand-in that only says where it points: the
lit cell, or, as a mistaken model would, a negative. What is clicked is read back from the click
codes the toolkit was sent, and each test says how and why the loop ended.
"""

import dataclasses
from types import SimpleNamespace

import pytest

from openskydive_bridge.authorizer import REPEAT_ENDED, agreed_click
from openskydive_bridge.locate_model import Located
from openskydive_bridge.watch_area import FIRST_STALE_LIMIT, area_preview, model_view
from openskydive_bridge.watch_click import WatchAndClick, click_code

from .area_scenes import (AREA, SIZE, WHOLE_WINDOW, Board, buy_a_life, cell_box, cell_centre, other_size, render,
                          with_text)
from .desk_fakes import StillDesk
from .test_always_ask import authorizer_for

APP = "Board"
GLOBAL = {"result": {"receipts": [{"transport": "globalHID", "state": "invoked"}]}}
READ_S = 0.03  # a read takes this long on the test clock
THINK_S = 0.1  # and the model this long, unless a test says otherwise


class Clock:
    def __init__(self):
        self.now = 100.0

    def __call__(self) -> float:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += seconds

    async def sleep(self, seconds: float) -> None:
        self.now += max(0.0, seconds)


class Game:
    """The board app: shows a board per read, and reacts to clicks as a game would.

    ``lits``: the cells lit in turn; a click on the lit cell scores and lights the next one (none
    when they are used up). ``grey_between``: after a click the board shows no lit cell for one
    picture before the next one lights. ``after``: {clicks so far: change to the board}.
    """

    def __init__(self, clock, lits, *, negatives=(), grey_between=False, after=None):
        self.clock = clock
        self.lits = list(lits)
        self.board = Board(lit=self.lits.pop(0), negatives=tuple(negatives))
        self.grey_between = grey_between
        self.after = after or {}
        self.queue: list[Board] = []
        self.shown = self.board
        self.reads = 0
        self.windows: list = []
        self.clicks: list[tuple[float, float]] = []
        self.wrong: list[tuple[float, float]] = []

    async def read(self, app, window=None):
        assert app == APP
        self.windows.append(window)
        self.reads += 1
        self.shown = self.queue.pop(0) if self.queue else self.board
        taken = self.clock()
        self.clock.advance(READ_S)
        scene = render(self.shown, taken_at=taken)
        return scene.frame, scene.found

    def click(self, x: float, y: float) -> None:
        self.clicks.append((x, y))
        board = self.board
        lit = board.lit
        if lit is not None and _inside(cell_box(lit), x, y):
            nxt = self.lits.pop(0) if self.lits else None
            board = dataclasses.replace(board, lit=nxt, score=board.score + 1)
            if self.grey_between:
                self.queue = [dataclasses.replace(board, lit=None)]
        elif any(_inside(item.box, x, y) for item in board.negatives):
            self.wrong.append((x, y))
        change = self.after.get(len(self.clicks))
        self.board = change(board) if change else board


def _inside(box, x, y) -> bool:
    return box[0] <= x < box[2] and box[1] <= y < box[3]


class Pointer:
    """The stand-in model: points where ``aim(read, board)`` says (window px; None: nothing stands out).

    It is handed the area and a band around it (``model_view``), so its point is given in that crop's pixels, as the
    real one's.
    """

    name = "stand-in"

    def __init__(self, game, aim=None, think=THINK_S):
        self.game, self.aim, self.think = game, aim or lit_cell, think

    def locate(self, image, description):
        view = model_view(AREA, SIZE)
        assert image.size == (view[2] - view[0], view[3] - view[1])  # the area and its band, no more
        self.game.clock.advance(self.think)
        point = self.aim(self.game.reads - 1, self.game.shown)
        if point is None:
            return Located(image.size[0] / 2, image.size[1] / 2, 0.05)
        return Located(point[0] - view[0], point[1] - view[1], 0.9)


def lit_cell(read, board):
    return None if board.lit is None else cell_centre(board.lit)


def alternating(negative):
    """The question's look and every other look: the lit cell (when one is lit); the others: the negative."""
    def aim(read, board):
        if read % 2 == 0 and board.lit is not None:
            return cell_centre(board.lit)
        return negative.aim
    return aim


class Hands:
    def started(self, grace=None):
        pass

    def acting(self):
        pass

    def acted(self):
        pass

    def user_active(self):
        return False

    def readable(self):
        return True


async def inline(function, *args):
    return function(*args)


@dataclasses.dataclass
class Played:
    done: object
    game: Game
    questions: list
    agreements: list
    authorizer: object
    during: list
    confirms: list = dataclasses.field(default_factory=list)  # the confirm events' fields, as the overlay gets them


async def play(game, aim=None, *, think=THINK_S, max_clicks=200, max_seconds=30, slow_bridge=0.0,
               preview=area_preview,
               during=None):
    """One watch_and_click(region=AREA) on the game, with the bridge's own Authorizer answering the question yes."""
    authorizer, _, questions = authorizer_for()
    agreements, seen_during, confirms = [], [], []
    shown_to = authorizer._run._emit  # noqa: SLF001 - see what the overlay is sent, and still answer it

    def emit(event):
        if event.type == "confirm":
            confirms.append(dict(event.fields))
        shown_to(event)
        if event.type == "hands" and event.fields["state"] == "busy":  # the core steps the bar aside
            authorizer._run.hands.ready(event.fields["agreement"], True)  # noqa: SLF001

    authorizer._run._emit = emit  # noqa: SLF001

    async def authorize(title, code, **keywords):
        if keywords.get("repeat") is not None and keywords["repeat"] not in agreements:
            agreements.append(keywords["repeat"])
        answer = await authorizer(title, code, **keywords)
        if "repeat" in keywords and not keywords.get("always_ask"):
            game.clock.advance(slow_bridge)
        return answer

    async def step(name, arguments):  # the toolkit sends the click, and the session reports it as the agent's own
        clicked = agreed_click(arguments["code"])
        assert clicked is not None and clicked[0] == APP
        game.click(clicked[1], clicked[2])
        authorizer.step_ended("tool_result", GLOBAL)
        if during is not None:
            seen_during.append(await during(authorizer, agreements[0]))
        return SimpleNamespace(isError=False, content=[])

    tool = WatchAndClick(game.read, Pointer(game, aim, think), step, authorize, watch=Hands(),
                         holds=lambda: authorizer.holds, run=inline, clock=game.clock, sleep=game.clock.sleep,
                         front=lambda: 1, revoke=authorizer.revoke, preview=preview, desk=StillDesk(),
                         hands_busy=authorizer.hands_busy, hands_free=authorizer.hands_free)
    done = await tool({"app": APP, "target": "the lit cell", "region": list(AREA), "max_clicks": max_clicks,
                       "max_seconds": max_seconds})
    return Played(done, game, questions, agreements, authorizer, seen_during, confirms)


def clicked_cells(game):
    return [next((i for i in range(16) if _inside(cell_box(i), x, y)), None) for x, y in game.clicks]


def click_cycles(done):
    return [cycle for cycle in done.record["cycles"] if "click_ms" in cycle]


# --- the negatives: what looks like the lit cell is never clicked ------------------------------------------------

def _negative_run(negative):
    clock = Clock()
    return Game(clock, [0, 5, 10], negatives=[negative]), alternating(negative)


@pytest.mark.parametrize("wide", [True, False], ids=["buy-a-life-button", "cell-sized-plus-one-button"])
async def test_a_buy_a_life_button_of_the_lit_colour_with_words_on_it_is_never_clicked(wide):
    negative = buy_a_life(wide)
    game, aim = _negative_run(negative)
    played = await play(game, aim)
    done = played.done
    assert clicked_cells(game) == [0, 5, 10] and game.wrong == []
    assert done.clicks == 3 and done.ended == "absent"  # after the lit cells, only the button stood out
    assert len(played.questions) == 1
    assert negative.label in played.confirms[0]["screen_text"]  # every line in the area is shown apart
    if wide:  # words in the area: the question's warning quotes them
        assert "There is text in the area (1 line that is more than numbers" in played.questions[0]
        assert negative.label not in played.questions[0]  # the window's words go in screen_text only
    else:  # "+1" is numbers alone (a score may show so): no warning, and not "no text" either
        assert "There is text" not in played.questions[0] and "no text" not in played.questions[0]
    misses = {c["miss"] for c in done.record["cycles"] if "miss" in c}
    # The wide button's fill outgrows what a 40x40 target may be; the cell-sized one is not even under its words.
    assert misses == {"too_large" if wide else "uneven"}


@pytest.mark.parametrize("side", [28, 56], ids=["smaller", "larger"])
async def test_a_block_of_the_same_colour_and_another_size_is_never_clicked(side):
    negative = other_size(side)
    game, aim = _negative_run(negative)
    done = (await play(game, aim)).done
    assert clicked_cells(game) == [0, 5, 10] and game.wrong == []
    assert done.ended == "absent" and f"the block there is {side}x{side} px, not about 40x40 px" in done.text


@pytest.mark.parametrize("faint", [False, True], ids=["plain-text", "text-only-recognition-sees"])
async def test_a_coloured_block_with_text_on_it_is_never_clicked(faint):
    negative = with_text(faint)
    game, aim = _negative_run(negative)
    done = (await play(game, aim)).done
    assert clicked_cells(game) == [0, 5, 10] and game.wrong == []
    assert done.ended == "absent"
    if faint:  # even and of the agreed colour and size: only the recognised line tells it
        assert "there is text on the block ('x2')" in done.text
    else:
        assert "not of one even colour" in done.text or "text on the block" in done.text


# --- what comes over the board, or around it, stops it ----------------------------------------------------------

@pytest.mark.parametrize("alpha", [0.3, 0.5])
async def test_a_translucent_dark_layer_over_the_board_stops_it_and_the_dimmed_cell_is_not_clicked(alpha):
    clock = Clock()
    dim = lambda board: dataclasses.replace(board, dim=(AREA, alpha))  # noqa: E731
    game = Game(clock, [0, 5, 10], after={1: dim})
    done = (await play(game)).done
    assert clicked_cells(game) == [0]  # cell 5 lit under the layer is not clicked
    assert done.ended == "covered" and "something came over the area" in done.text


async def test_a_translucent_layer_over_the_whole_window_stops_it_as_the_window_changing():
    clock = Clock()
    game = Game(clock, [0, 5, 10], after={1: lambda board: dataclasses.replace(board, dim=(WHOLE_WINDOW, 0.4))})
    done = (await play(game)).done
    assert clicked_cells(game) == [0] and done.ended == "outside_changed"


async def test_a_small_dim_layer_over_the_lit_cell_alone_is_not_clicked_by_its_colour():
    clock = Clock()
    x0, y0, x1, y1 = cell_box(5)
    small = ((x0 - 4, y0 - 4, x1 + 4, y1 + 4), 0.4)  # too small to count as covering the area
    game = Game(clock, [0, 5], after={1: lambda board: dataclasses.replace(board, dim=small)})
    done = (await play(game)).done
    assert clicked_cells(game) == [0]
    assert done.ended == "absent" and "is not the agreed one" in done.text


async def test_a_dialog_appearing_around_the_area_stops_it():
    clock = Clock()
    game = Game(clock, [0, 5, 10], after={1: lambda board: dataclasses.replace(board, dialog=True)})
    done = (await play(game)).done
    assert clicked_cells(game) == [0] and done.ended == "outside_changed"
    assert "window around the area changed" in done.text


# --- the same cell lit twice ------------------------------------------------------------------------------------

@pytest.mark.parametrize("grey_between", [True, False], ids=["goes-grey-between", "lit-again-at-once"])
async def test_the_same_cell_lit_twice_in_a_row_is_clicked_both_times(grey_between):
    clock = Clock()
    game = Game(clock, [5, 5, 9], grey_between=grey_between)
    done = (await play(game, max_clicks=3)).done
    assert clicked_cells(game) == [5, 5, 9]
    assert done.clicks == 3 and done.ended == "limit_clicks" and done.ended != "no_reaction"
    reacted = [c["reacted"] for c in done.record["cycles"] if "reacted" in c]
    if grey_between:
        assert reacted and all(reacted)
    else:
        assert False in reacted  # the picture after the first click shows it lit again: one "no reaction", no stop


# --- where: the model's point and the bridge's own hold ----------------------------------------------------------

async def test_a_point_the_model_gives_outside_the_area_is_never_clicked():
    clock = Clock()
    outside = [(AREA[0] - 30, 100), (AREA[2] + 20, 100), (240, AREA[3] + 15)]

    def aim(read, board):
        return cell_centre(board.lit) if read == 0 else outside[read % len(outside)]

    game = Game(clock, [0, 5])
    done = (await play(game, aim)).done
    assert game.clicks == [] and done.clicks == 0
    assert done.ended == "absent" and "the model pointed outside the area" in done.text


async def test_the_authorizer_itself_refuses_a_click_outside_the_area_and_the_agreement_ends_with_the_loop():
    inside = click_code(APP, *cell_centre(15), 0)
    edge = click_code(APP, AREA[0] + 2, 100, 0)  # in the area, but within its EDGE: outside what was agreed
    outside = click_code(APP, AREA[2] + 10, 100, 0)
    other_app = click_code("Other", *cell_centre(15), 0)
    other_window = click_code(APP, *cell_centre(15), 1)
    no_window = click_code(APP, *cell_centre(15))

    async def during(authorizer, agreement):
        return [await authorizer("Click", code, repeat=agreement)
                for code in (outside, edge, other_app, other_window, no_window, inside)]

    clock = Clock()
    game = Game(clock, [0])
    played = await play(game, during=during)
    assert clicked_cells(game) == [0]
    assert played.during == [[REPEAT_ENDED] * 5 + [None]]
    assert played.agreements[0].window == 0  # the window the loop reads (its caption's "Window 0")
    assert played.done.ended == "absent"  # not its limits: the agreement still had clicks and time left
    agreement = played.agreements[0]
    assert agreement.used < agreement.clicks and clock() < agreement.until and agreement.covers(inside)
    assert await played.authorizer("Click", inside, repeat=agreement) == REPEAT_ENDED  # revoked when the loop ended
    assert len(played.questions) == 1


# --- when: each click's age, and a picture too old is not clicked ----------------------------------------------

async def test_each_clicks_time_from_picture_to_click_is_recorded():
    clock = Clock()
    game = Game(clock, [0, 5, 10, 15])
    done = (await play(game, max_clicks=4)).done
    cycles = click_cycles(done)
    assert done.clicks == 4 and len(cycles) == 4
    assert [c["read_to_click_ms"] for c in cycles] == [pytest.approx((READ_S + THINK_S) * 1000)] * 4
    assert done.record["read_to_click_ms"] == sorted(c["read_to_click_ms"] for c in cycles)
    assert game.windows[0] is None and set(game.windows[1:]) == {0}  # later reads ask for the window agreed to


@pytest.mark.parametrize("think, clicked", [(0.5, True), (0.7, False)])
async def test_a_picture_older_than_0_6_s_when_the_click_would_be_sent_is_not_clicked(think, clicked):
    clock = Clock()
    game = Game(clock, [0, 5])
    done = (await play(game, think=think, max_clicks=2)).done
    if clicked:
        assert clicked_cells(game) == [0, 5] and done.ended == "limit_clicks"
        assert all(c["read_to_click_ms"] <= 600 for c in click_cycles(done))
    else:
        assert game.clicks == [] and done.ended == "too_slow"
        assert all(c["late_ms"] > 600 for c in done.record["cycles"])
        assert len(done.record["cycles"]) == FIRST_STALE_LIMIT  # before the first click: one more look


async def test_a_bridge_answer_that_makes_the_picture_too_old_sends_no_click():
    clock = Clock()
    game = Game(clock, [0, 5])
    done = (await play(game, think=0.3, slow_bridge=0.4)).done  # 0.03 + 0.3 + 0.4 s from asking for the picture
    assert game.clicks == [] and done.clicks == 0 and done.ended == "too_slow"
    assert done.record["cycles"][0]["late_ms"] == pytest.approx(730.0)
    assert "read_to_click_ms" not in done.record["cycles"][0]  # only clicks that are sent have one


# --- found by these tests, fixed since -----------------------------------------------------------------------

async def test_a_question_with_a_preview_picture_reaches_the_bridges_authorizer():
    clock = Clock()
    game = Game(clock, [0])
    played = await play(game, max_clicks=1, preview=lambda *args: "data:image/png;base64,iVBORw0KGgo=")
    assert played.done.clicks == 1


async def test_reaching_the_time_limit_mid_cycle_ends_it_as_the_time_limit():
    clock = Clock()
    game = Game(clock, list(range(16)) * 2)
    done = (await play(game, max_seconds=1.0)).done  # a cycle is 0.13 s: the 8th starts at 0.91 s, its click at 1.04 s
    assert done.clicks == 7
    assert done.ended == "limit_seconds", done.text
