"""watch_and_click's area mode: click, again and again, the agreed kind of block inside an area the user agreed to.

For a target with no text that shows somewhere new each time (a game's lit cell). What is held,
and how hard:

* **Where: a hard limit.** Every click is inside the area, by the bridge's Authorizer (``Agreement``:
  the app, the window, the area shrunk by ``EDGE``, the number of clicks, the time), which reads the
  point and the window from the click's own code (``point((x, y), window=n)``). The window: the one
  asked about (``read(window=n)``, its title and size every time; a resized window stops it, and the
  driver itself refuses a click on a window that changed size). The app in front: the one the first
  click brought there, before every later click; where it cannot be read then, no second click.
* **What: as well as it can be told, and said so when asked.** The model looks at the area with a band of
  ``MODEL_PAD`` px of the window around it (``model_view``: a target at the area's edge is seen whole, at its own
  pixels); a point it gives outside the area is no target. The block under its point must be the
  agreed kind (``color_block``: even, the swatch's colour, the same size, no text on it). It stops
  when the window around the area changes, something comes over the area, or new words show in it
  (``region_guard``). A small pop-up inside the area, or a dimming layer on a dark page, may not be
  seen: the question says so.
* **Pictures: a frame source where there is one, else a driver read per click.** Where a frame source opens
  (``frame_source``; on macOS the screen stream), the first picture after the yes is still read from the driver and
  checked as below; then the source is opened for that window, and its first frame must agree with that picture
  (the window around the area, the agreed block in it), else the driver is read every cycle as before. Every
  frame gets the checks of every picture (the window's place and size every cycle, around and over the
  area, the block); the window's title and the new words in the area are read from the driver in the background,
  every ``CHECK_EVERY`` (the run log's ``checks``). On a still screen (no new frame within ``STILL_WAIT``) the
  newest frame is used again only where the source itself confirms the screen still shows it (``again``; the run
  log's ``confirmed``), timed at that confirmation; otherwise the driver is read that cycle.
* **When: within ``MAX_AGE`` of the picture.** A driver picture's time is when it was asked for; a source frame's,
  when the source got it (a frame used again: when the source last confirmed it); a click
  is sent at most ``MAX_AGE`` after it (checked after the bridge's answer), and each click's time
  from picture to click is in the run log. Between the picture and the click, changes are not seen:
  the question says so, in the bridge's own words.
* **Still there after the yes.** The first picture after the yes must still show the agreed block
  somewhere in the area (``color_block.find``), and the window around it as asked; otherwise
  nothing is clicked ("it changed while you were asked").
* **Not stuck, not blind.** A click whose block did not change (colour, evenness, size) in the next
  picture "did not react";
  ``NO_REACTION`` of them in a row stop it (the same cell lit twice is still clicked twice). With no
  target for ``ABSENT_FRAMES`` pictures or ``ABSENT_SECONDS``, it stops.

As in the control mode: asked every time (``always_ask``), the reference taken after the yes and
held to the picture asked about, every click through the bridge with the agreement, pause, stop,
a new instruction and your mouse or keyboard ending it within a cycle, and it never brings an app
to the front itself. Offered where text recognition, the front app and the input by kind
(``desk_input``) can be read (macOS, Windows).

**The bar steps aside, and you can stop it.** The overlay's bar is above every window, so after the yes
and before the first click the bridge says ``hands`` busy and waits up to ``hands.READY_TIMEOUT`` for the
app to answer that the bar lets clicks through and Esc stops the run; without that answer nothing is
clicked. ``hands`` free follows on every way it ends. The question says how to stop (``TO_STOP``).

**Your input is told apart by kind** (``desk_input.AreaInput``), checked before each look, before the
model, before the bridge is asked about a click and just before it is sent. The worst case: input that
begins just after the last check before a click lets that one click go (at most one click after it); a
key, the wheel, another button or the left button held stop it at the check right after that click
returns, the pointer at the check after the next look (``WORST_EXTRA_CLICKS``, ``worst_stop_after``).
"""

import asyncio
import base64
import dataclasses
import json
import logging
import time
from io import BytesIO
from dataclasses import dataclass, field
from typing import Any, Awaitable, Callable

from PIL import Image, ImageDraw

from .authorizer import MORE_TEXT, PREVIEW_LIMIT, Agreement, fit_screen_text, fit_target, sent_scrub
from .frame_source import FrameSource, Opener
from .color_block import Block, Why, agreed, changed, find, matches
from .desk_input import AreaInput
from .locate import MIN_REGION, locate_with
from .locate_model import Backend
from .pixels import Unreadable, decode
from .region_guard import Grid, grid, lines_in, new_text, outside, over, placed_lines_in, wordy
from .same_control import buttons_corner, quoted, seen, touches
from .window_frames import Frame, app_of, unusable, window_of

log = logging.getLogger(__name__)

MAX_AREA_SHARE = 0.60  # of the window: an outer limit, not what keeps a click safe
MAX_SIDE_SHARE = 0.90
MODEL_SIDE = 448  # the model's input's longer side (gui_actor.SIDE)
# px of the window's picture shown to the model around the area, each way, kept inside the window. With the crop
# cut at the area's edge the model missed targets at that edge (QA, a 16x16 grid: 45/61 found; 61/61 with 40 px).
# Only what the model sees grows: a point outside the area is still "absent", the Authorizer's limit is the area.
MODEL_PAD = 40
MIN_TARGET_IN_INPUT = 16  # px the agreed block must have in the model's input (provisional: 420x300 measured)
EDGE = 4  # px inside the area's edge a click must be
MIN_SCORE = 0.15  # only spares a click where nothing stands out; not what tells the target
MAX_AGE = 0.6  # s from asking for the picture to sending the click
# Pictures too old to click on in a row before it stops (``too_slow``); one more before the first click: a page that
# waits for its first click brings no new frame, so those looks are driver reads, near MAX_AGE (desktop run, seed 3).
# No picture older than MAX_AGE is ever clicked on.
STALE_LIMIT = 2
FIRST_STALE_LIMIT = 3
CLICK_TIMEOUT = 2.0  # each read is bounded by its reader (``TextFrames``: ``watch_click.CALL_TIMEOUT``)
MIN_GAP = 0.1  # s between the starts of two clicks
NO_REACTION = 3
ABSENT_FRAMES = 15
ABSENT_SECONDS = 3.0
# s after the yes in which input is the answer's own, in both modes (watch_click uses this one): input chained to
# the yes counts as the answer's only up to here, not up to the bridge's 2 s (hands_off.GRACE).
GRACE = 0.5
TO_STOP = "To stop: press Esc, or move the mouse."
# The frame source (frame_source): s for a newer frame before the window is read from the driver instead (a still
# screen); s at most for a frame in which the block last clicked has changed (frames from before the click's effect
# are passed over, up to this); s for the source's first frame; s between the background driver reads (title, text).
STILL_WAIT = 0.15
REACT_WAIT = 0.3
FIRST_FRAME_WAIT = 1.0
CHECK_EVERY = 1.0
# s a background driver read may take: longer, and the source is dropped and the driver read every cycle (a click
# is never sent while the text and title checks are older than CHECK_EVERY + CHECK_DEADLINE + one cycle).
CHECK_DEADLINE = 1.0
WORST_EXTRA_CLICKS = 1  # clicks sent after your input began, at most


def worst_stop_after(click_takes: float, read_takes: float) -> float:
    """The longest from your input to the loop stopping: input just after the check before a click lets that
    click go; the check when it returns sees a key, the wheel or a button, and the pointer (whose place is read
    as the click returns) is seen at the check after the next look."""
    return click_takes + read_takes


HALF_SECOND = ("From the picture it looks at to the click there is about half a second in which what happens in the "
               "area is not seen.")
TRUE_TO_YOU = ("Every click lands inside this area. Whether it is the thing you mean is as well as the colour, size "
               "and lack of text can tell: something else that looks the same in the area may be clicked, and a "
               "small pop-up inside it may not be noticed.")


@dataclass
class Done:
    text: str
    clicks: int = 0
    ended: str = ""
    record: dict = field(default_factory=dict)


@dataclass(frozen=True)
class Look:
    frame: Frame
    image: object
    lines: tuple  # (text, box) in picture px
    window: tuple[int, str]
    grid: Grid
    content: tuple[int, int]  # the window's part of the picture (without the rulers)
    scale: float  # capture px per picture px
    raw: tuple = ()  # (text as read, box): what the question shows
    source: str = "driver"  # or "frames": from the frame source (its lines are the last driver read's)
    seq: int = -1  # the source frame's number


@dataclass(frozen=True)
class Taken:
    """A source frame's time, on the loop's clock (what ``MAX_AGE`` is held to)."""

    taken_at: float


Read = Callable[..., Awaitable[tuple[Frame, dict] | str]]
Authorize = Callable[..., Awaitable[str | None]]
Call = Callable[[str, dict], Awaitable[Any]]

WHY = {
    "limit_seconds": "the time limit",
    "limit_clicks": "the click limit",
    "paused": "the run was paused",
    "user_input": "you used the mouse or keyboard",
    "no_stop_key": "the overlay could not step aside and hold the stop key, so nothing was clicked",
    "front_changed": "another app came to the front",
    "front_unknown": "the app in front cannot be read, so it stops after one click",
    "held": "the bridge did not let the next click run",
    "no_picture": "no usable picture of the window",
    "window_changed": "the window is not the one agreed to any more",
    "outside_changed": "the window around the area changed",
    "covered": "something came over the area",
    "new_text": "new words showed in the area",
    "absent": "the target did not show in the area",
    "no_reaction": "the clicks did not change anything",
    "edge": "the target is at the area's edge",
    "click_failed": "a click failed",
    "driver_timeout": "the driver did not answer in time",
    "model": "the local model could not answer",
    "too_slow": "the pictures were too old to click on, several in a row",
    "changed_while_asked": "the window changed while you were asked, so nothing was clicked",
    "not_a_block": "the first candidate is not a block that can be held to",
    "bad_area": "the area cannot be used",
    "no_preview": "the question could not show the area",
}


PREVIEW_SIDE = 480  # px, the overview's longer side (design R2)
PREVIEW_PAD = 0.20  # of the area's size, the band of the window shown around it
ZOOM_BELOW = 24  # px: a target shown smaller than this in the overview gets a zoomed view under it
ZOOM_TARGET = 96  # px the target's longer side has in the zoomed view
ZOOM_HEIGHT = 200  # px at most
AREA_INK, TARGET_INK = (255, 140, 0), (230, 0, 90)


def _ring(draw, box, point, line: int) -> None:
    """The candidate block ringed and its point crossed, in the picture drawn on."""
    draw.rectangle((box[0] - line, box[1] - line, box[2] + line - 1, box[3] + line - 1), outline=TARGET_INK,
                   width=line)
    x, y = point
    arm = max(4, 3 * line)
    draw.line((x - arm, y, x + arm, y), fill=TARGET_INK, width=line)
    draw.line((x, y - arm, x, y + arm), fill=TARGET_INK, width=line)


def area_preview(content: tuple[int, int], image, area: tuple[int, int, int, int], point: tuple[int, int],
                 block: Block) -> str | None:
    """The question's picture, as a JPEG data URL: the area with a band of the window around it, the area
    outlined, the first target ringed and its point crossed; under it, when the target is small there, the
    target zoomed. None when no usable picture can be made (the question is then not asked)."""
    width, height = content
    pad_x, pad_y = round((area[2] - area[0]) * PREVIEW_PAD), round((area[3] - area[1]) * PREVIEW_PAD)
    view = (max(0, area[0] - pad_x), max(0, area[1] - pad_y), min(width, area[2] + pad_x),
            min(height, area[3] + pad_y))
    if view[2] - view[0] < 1 or view[3] - view[1] < 1:
        return None
    ox, oy = view[0], view[1]
    overview = image.crop(view).convert("RGB")
    fit = min(PREVIEW_SIDE / overview.width, PREVIEW_SIDE / overview.height)
    overview = overview.resize((max(1, round(overview.width * fit)), max(1, round(overview.height * fit))))
    draw = ImageDraw.Draw(overview)
    line = 2

    def at(x, y):
        return round((x - ox) * fit), round((y - oy) * fit)

    draw.rectangle((*at(area[0], area[1]), *at(area[2] - 1, area[3] - 1)), outline=AREA_INK, width=line)
    b = block.box
    _ring(draw, (*at(b[0], b[1]), *at(b[2], b[3])), at(*point), line)
    parts = [overview]
    if min(block.size) * fit < ZOOM_BELOW or overview.height < 120:
        side = max(block.size) * 4
        cx, cy = (b[0] + b[2]) // 2, (b[1] + b[3]) // 2
        near = (max(0, cx - side // 2), max(0, cy - side // 2), min(width, cx + side // 2), min(height, cy + side // 2))
        zoom = min(ZOOM_TARGET / max(block.size), ZOOM_HEIGHT / max(1, near[3] - near[1]),
                   PREVIEW_SIDE / max(1, near[2] - near[0]))
        detail = image.crop(near).convert("RGB")
        detail = detail.resize((max(1, round(detail.width * zoom)), max(1, round(detail.height * zoom))))
        zx, zy = near[0], near[1]

        def zat(x, y):
            return round((x - zx) * zoom), round((y - zy) * zoom)

        _ring(ImageDraw.Draw(detail), (*zat(b[0], b[1]), *zat(b[2], b[3])), zat(*point), line)
        parts.append(detail)
    gap = 6
    sheet = Image.new("RGB", (max(p.width for p in parts), sum(p.height for p in parts) + gap * (len(parts) - 1)),
                      (40, 40, 40))
    top = 0
    for part in parts:
        sheet.paste(part, (0, top))
        top += part.height + gap
    for quality in (80, 65, 50, 40):
        out = BytesIO()
        sheet.save(out, format="JPEG", quality=quality)
        url = "data:image/jpeg;base64," + base64.b64encode(out.getvalue()).decode("ascii")
        if len(url) <= PREVIEW_LIMIT:
            return url
    return None


def model_view(area: tuple[int, int, int, int], content: tuple[int, int]) -> tuple[int, int, int, int]:
    """What the model is shown: the area grown by ``MODEL_PAD`` each way, kept inside the window's part."""
    width, height = content
    return (max(0, area[0] - MODEL_PAD), max(0, area[1] - MODEL_PAD), min(width, area[2] + MODEL_PAD),
            min(height, area[3] + MODEL_PAD))


def model_scale(area: tuple[int, int, int, int], content: tuple[int, int]) -> float:
    """Model input px per picture px for what it is shown (``gui_actor.fit_size``: only ever made smaller)."""
    view = model_view(area, content)
    return min(1.0, MODEL_SIDE / max(view[2] - view[0], view[3] - view[1]))


def area_box(region: object, content: tuple[int, int]) -> tuple[int, int, int, int] | str:
    """The area in the picture's pixels, or why it cannot be one."""
    if not (isinstance(region, list) and len(region) == 4
            and all(isinstance(v, (int, float)) and not isinstance(v, bool) and v == v and abs(v) != float("inf")
                    for v in region)):
        return "`region` must be four numbers [x0, y0, x1, y1]"
    x0, y0, x1, y1 = (round(v) for v in region)
    width, height = content
    if not (0 <= x0 < x1 <= width and 0 <= y0 < y1 <= height):
        return f"`region` must lie inside the window's part of the picture ({width}x{height} px)"
    if x1 - x0 < MIN_REGION or y1 - y0 < MIN_REGION:
        return f"`region` must be at least {MIN_REGION} px each way"
    if (x1 - x0) * (y1 - y0) > MAX_AREA_SHARE * width * height:
        return f"`region` may cover at most {MAX_AREA_SHARE:.0%} of the window: give the part the target shows in"
    if x1 - x0 > MAX_SIDE_SHARE * width or y1 - y0 > MAX_SIDE_SHARE * height:
        return f"`region` may span at most {MAX_SIDE_SHARE:.0%} of the window's width or height"
    return x0, y0, x1, y1


def placed(area: tuple[int, int, int, int], content: tuple[int, int]) -> str:
    """Where the area is in the window, in the bridge's own words (never the model's)."""
    width, height = content
    cx, cy = (area[0] + area[2]) / 2 / width, (area[1] + area[3]) / 2 / height
    across = "left" if cx < 1 / 3 else "right" if cx > 2 / 3 else "middle"
    down = "top" if cy < 1 / 3 else "bottom" if cy > 2 / 3 else "middle"
    where = "the middle" if across == down == "middle" else f"the {down} {across}".replace("middle middle", "middle")
    share = (area[2] - area[0]) * (area[3] - area[1]) / (width * height)
    return (f"x {area[0]} to {area[2]}, y {area[1]} to {area[3]} of the window's {width}x{height} px picture: "
            f"{where} of the window, about {share:.0%} of it")


# A cycle's words that are codes the bridge chose (never screen text); every other value it keeps is a number.
CYCLE_CODES = ("source", "miss", "front_from", "result", "error")


def cycle_line(n: int, cycle: dict) -> dict:
    """What the run log gets of one cycle, as it ends: its number, its numbers and timings, and the codes above.
    Anything else is left out, so no window text can reach the log through a cycle."""
    line: dict = {"n": n}
    for key, value in cycle.items():
        if isinstance(value, bool) or (isinstance(value, (int, float)) and not isinstance(value, bool)):
            line[key] = value
        elif key in ("at", "model_parts") and isinstance(value, dict):
            line[key] = {k: v for k, v in value.items() if isinstance(v, (int, float)) and not isinstance(v, bool)}
        elif key in CYCLE_CODES and isinstance(value, str) and len(value) <= 40:
            line[key] = value
    return line


class AreaClicker:
    def __init__(self, read: Read, backend: Backend, step: Call, authorize: Authorize, *, watch, holds, front,
                 revoke, user_moved=None, run=asyncio.to_thread, clock=time.monotonic, sleep=asyncio.sleep,
                 preview=None, system=None, scrub=None, desk=None, hands_busy=None, hands_free=None,
                 frames: Opener | None = None, on_cycle: Callable[[dict], None] | None = None):
        """``on_cycle``: given each cycle's ``cycle_line`` as soon as the cycle is over, so the run log has it even
        when the loop never returns (the app closed). ``desk``: the input by kind (``desk_input``); ``hands_busy(agreement, seconds)`` asks the app to step its
        bar aside (None once it has, else why not), ``hands_free(agreement)`` says it is over. Without them the
        area mode does not run. ``frames``: opens the window's frame source (``frame_source.Opener``, which may
        block) or says why there is none; without it every picture is a driver read."""
        self._read = read
        self._backend = backend
        self._step = step
        self._authorize = authorize
        self._watch = watch
        self._holds = holds
        self._front = front
        self._revoke = revoke
        self._user_moved = user_moved
        self._run = run
        self._clock = clock
        self._sleep = sleep
        self._system = system
        self._preview = preview  # (frame, area, point, block) -> a picture for the question, or None
        self._scrub = scrub if scrub is not None else sent_scrub()  # what the question's text goes through as sent
        self._desk = desk
        self._on_cycle = on_cycle
        self._told = 0  # cycles of the current call given to on_cycle
        self.last_record: dict | None = None  # the current or last call's record, also while it runs
        self._hands_busy = hands_busy
        self._hands_free = hands_free
        self._frames = frames

    async def __call__(self, app, target: str, region: object, seconds: float, most: int, click_code,
                       title: str) -> Done:
        record: dict = {"mode": "area", "target_len": len(target), "max_seconds": seconds, "max_clicks": most,
                        "cycles": []}
        self.last_record, self._told = record, 0
        if self._front is None or self._front() is None:
            record.update(clicks=0, ended="unsafe")
            return Done("Not run: the app in front cannot be read here, so the area mode could not stop when another "
                        "app comes to the front.", ended="unsafe", record=record)
        if self._hands_busy is None or self._hands_free is None:
            record.update(clicks=0, ended="unsafe")
            return Done("Not run: the overlay cannot be asked here to step aside and hold Esc as the stop key.",
                        ended="unsafe", record=record)
        watch = AreaInput(self._watch, self._desk, self._clock) if self._desk is not None else None
        if watch is None or not watch.readable():
            record.update(clicks=0, ended="unsafe")
            return Done("Not run: the pointer and the input by kind cannot be read here, so the area mode could not "
                        "tell your mouse and keyboard from its own clicks.", ended="unsafe", record=record)
        note = await self._authorize(title, click_code(app, 0, 0), probe=True)
        if note is not None:
            record.update(clicks=0, ended="refused")
            return Done(note, ended="refused", record=record)
        first: dict = {}
        record["first"] = first
        looked = await self._look(app, None, first)
        if isinstance(looked, tuple):
            return self._ended(looked, record)
        area = area_box(region, looked.content)
        if isinstance(area, str):
            return self._ended(("bad_area", area), record)
        if touches(area, buttons_corner(looked.content, looked.scale, self._system)):
            return self._ended(("bad_area", "`region` must leave out the window's own close, minimize and zoom "
                                            "buttons in its corner"), record)
        found = await self._point(looked, area, target, first)
        if isinstance(found, tuple) and isinstance(found[0], str):
            return self._ended(found, record)
        x, y = found
        block = agreed(looked.image, x, y, area, looked.lines)
        if isinstance(block, str):
            return self._ended(("not_a_block", block), record)
        scale = model_scale(area, looked.content)
        if min(block.size) * scale < MIN_TARGET_IN_INPUT:
            return self._ended(("bad_area", f"the target, {block.size[0]}x{block.size[1]} px, is too small for the "
                                            "model in an area this large: give a smaller area around where it shows"),
                               record)
        words = placed_lines_in(looked.lines, area)  # (text, box): kept for new_text, never logged
        window = looked.window[0]
        inner = (area[0] + EDGE, area[1] + EDGE, area[2] - EDGE, area[3] - EDGE)
        agreement = Agreement(app, inner, most, float("inf"), self._clock, window=window)
        read = lines_in(looked.raw, area)
        question = self._question(area, looked, block, [line for line in read if wordy(line)], bool(read),
                                  most, seconds)
        picture = self._preview(looked.content, looked.image, area, (x, y), block) if self._preview else None
        if picture is None:  # never asked without the picture of what it agrees to
            return self._ended(("no_preview", "no picture of the area could be made for the question"), record)
        # Scrubbed, then cut: what the overlay gets keeps to 8 lines of 80, and says when lines were left out.
        shown = fit_screen_text(read, self._scrub)
        note = await self._authorize(question, click_code(app, x, y, window), always_ask=True, repeat=agreement,
                                     preview=picture, screen_text=shown, target=fit_target(target, self._scrub))
        del picture
        if note is not None:
            record.update(clicks=0, ended="refused")
            return Done(note, ended="refused", record=record)
        asked = dataclasses.replace(looked, frame=None, image=None)  # the loop keeps no whole picture
        del looked
        try:
            return await self._loop(app, target, area, asked, block, words, agreement, seconds, most, click_code,
                                    record, watch)
        finally:
            self._revoke(agreement)

    def _named(self, looked: Look) -> str:
        """The app as the question names it: the driver's own name for it, from the caption of the picture asked
        about (the system's name for the process, not anything the page or the model wrote), scrubbed and cut; else
        "this window". Never the reference a tool was given (a bare number such as 0), and never the window's title:
        that is window text, which the page controls and which only ``screen_text`` carries."""
        name = app_of(looked.frame.caption)
        return fit_screen_text([name], self._scrub)[0] if name else "this window"

    def _question(self, area, looked: Look, block: Block, words: list[str], any_text: bool, most,
                  seconds) -> str:
        """The bridge's own words only. The area's lines that are more than numbers are counted in a warning, not
        quoted: the window's text goes in ``screen_text`` alone, which the overlay shows and remote clients never
        get (the question itself reaches them). What the assistant wrote is shown apart too."""
        return (f"Click in {self._named(looked)}, again and again, {block.describe()} wherever one shows inside the "
                f"area "
                f"{placed(area, looked.content)} (outlined in the picture); up to {most} clicks within {seconds:g} s."
                + (f" There is text in the area ({len(words)} line{'s' if len(words) != 1 else ''} that "
                   f"{'are' if len(words) != 1 else 'is'} more than numbers, shown below with the window's text); "
                   "it is not clicked." if words
                   else "" if any_text else " There is no text in the area.")
                + f" It stops when the window around the area changes, something comes over the area, new words "
                f"show in it, another app comes to the front, or you use the mouse or keyboard. {TRUE_TO_YOU} "
                f"{HALF_SECOND} {TO_STOP}")

    async def _loop(self, app, target, area, asked: Look, block: Block, words, agreement, seconds, most, click_code,
                    record, watch: AreaInput) -> Done:
        """After the yes: the bar steps aside first (else nothing is clicked), and is handed back however it ends."""
        holds = self._holds()
        watch.started(grace=GRACE)  # your input from the yes on is yours, the wait for the overlay included
        try:
            why = await self._hands_busy(agreement, seconds)
            if why is not None:
                record.update(clicks=0, ended="no_stop_key")
                return Done(f"Not run: {WHY['no_stop_key']} ({why}).", ended="no_stop_key", record=record)
            return await self._clicks(app, target, area, asked, block, words, agreement, seconds, most, click_code,
                                      record, watch, holds)
        finally:
            self._hands_free(agreement)

    def _stop(self, watch: AreaInput, holds: int) -> tuple[str, str] | None:
        """A pause, or your input, since the loop began: why it ends here, or None."""
        if self._holds() != holds:
            return "paused", ""
        why = watch.why()
        return ("user_input", why) if why is not None else None

    async def _clicks(self, app, target, area, asked: Look, block: Block, words, agreement, seconds, most,
                      click_code, record, watch: AreaInput, holds: int) -> Done:
        clicks, ended, detail = 0, "", ""
        started = self._clock()
        agreement.until = started + seconds
        window = asked.window
        reference: Grid | None = None
        previous: Grid | None = None
        last_click: float | None = None
        clicked_block: Block | None = None
        front: int | None = None
        no_reaction = stale = misses = 0
        last_seen = started
        source: FrameSource | None = None
        backdrop = None  # what the frames are pasted on: the driver picture's rulers only (the window's part is cleared)
        seen_seq = -1
        lines: tuple = asked.lines  # the text lines of the last driver read (stream frames have none of their own)
        check: asyncio.Future | None = None  # the background driver read, with a frame source
        last_check = started
        try:
            while True:
                if clicks >= most:
                    ended = "limit_clicks"
                    break
                if self._clock() - started >= seconds:
                    ended = "limit_seconds"
                    break
                stop = self._stop(watch, holds)  # before the look
                if stop is not None:
                    ended, detail = stop
                    break
                self._tell(record)  # the cycles before this one are over
                cycle: dict = {}
                record["cycles"].append(cycle)
                begun = self._clock()

                def stage(name: str, cycle=cycle, begun=begun) -> None:
                    """ms from the cycle's start to each stage it reached (the run log's ``at``: timing only)."""
                    cycle.setdefault("at", {})[name] = round((self._clock() - begun) * 1000, 1)

                if check is not None and check.done():  # the background driver read: title, size, around, words
                    try:
                        got = check.result()
                    except Exception as error:  # noqa: BLE001 - a read that fails ends the loop with why
                        got = ("no_picture", f"the background read of the window failed ({type(error).__name__})")
                    check = None
                    found_why = self._checked(got, window, asked.content, reference, words, area)
                    if found_why is not None:
                        ended, detail = found_why
                        cycle["by_check"] = True
                        break
                    lines = got.lines
                if source is not None and self._check_late(check, last_check):
                    record["frames_stopped"] = (f"the background read of the window took over {CHECK_DEADLINE:g} s, "
                                                "so the driver is read every cycle")
                    check = self._drop_check(check)
                    source = self._close_source(source)
                looked = None
                if source is not None:
                    try:
                        why = source.window_change()
                    except Exception as error:  # noqa: BLE001 - unknown is not unchanged: stop using the source
                        record["frames_stopped"] = f"the frame source failed ({type(error).__name__})"
                        source, why = self._close_source(source), None
                    if why is not None:
                        ended, detail = "window_changed", why
                        break
                if source is not None:
                    looked = await self._source_look(source, seen_seq, clicked_block, asked, lines, cycle, backdrop)
                    if isinstance(looked, str):  # the source stopped: the driver every cycle from here on
                        record["frames_stopped"] = looked
                        source = self._close_source(source)
                        looked = None
                    elif looked is not None:
                        seen_seq = looked.seq
                if looked is None:
                    looked = await self._look(app, window[0], cycle)
                    if isinstance(looked, tuple):
                        ended, detail = looked
                        break
                    if looked.window[1] != window[1] or looked.content != asked.content:
                        ended, detail = "window_changed", "its title or size is not the one asked about"
                        break
                stage("looked")
                if reference is None:  # the first picture after the yes: still the window asked about?
                    why = outside(asked.grid, looked.grid, area)
                    if why is None and find(looked.image, area, block, looked.lines) is None:
                        why = f"{block.describe()} no longer shows anywhere in the area"
                    if why is not None:
                        ended, detail = "changed_while_asked", why
                        break
                    reference = looked.grid
                    if self._frames is not None:
                        opened = await self._open_source(looked, window, area, block, reference, record)
                        if opened is not None:
                            source, seen_seq, backdrop = opened
                            last_check = self._clock()
                why = outside(reference, looked.grid, area)
                if why is not None:
                    ended, detail = "outside_changed", why
                    break
                if previous is not None:
                    why = over(previous, looked.grid, area)
                    if why is not None:
                        ended, detail = "covered", why
                        break
                previous = looked.grid
                if looked.source == "driver":
                    why = new_text(words, placed_lines_in(looked.lines, area))
                    if why is not None:
                        ended, detail = "new_text", why
                        break
                    lines = looked.lines
                if source is not None and check is None and self._clock() - last_check >= CHECK_EVERY:
                    last_check = self._clock()
                    note: dict = {}
                    record.setdefault("checks", []).append(note)
                    check = asyncio.ensure_future(self._look(app, window[0], note))
                if clicked_block is not None:  # did the last click change its block?
                    reacted = changed(looked.image, clicked_block)
                    cycle["reacted"] = reacted
                    no_reaction = 0 if reacted else no_reaction + 1
                    clicked_block = None
                    if no_reaction >= NO_REACTION:
                        ended = "no_reaction"
                        detail = f"{NO_REACTION} clicks in a row left their block as it was"
                        break
                stop = self._stop(watch, holds)  # before the model
                if stop is not None:
                    ended, detail = stop
                    break
                stage("checked")
                found = await self._point(looked, area, target, cycle)
                stage("model")
                hit = miss = None
                if isinstance(found, tuple) and isinstance(found[0], str):
                    if found[0] != "absent":
                        ended, detail = found
                        break
                    miss = found[1]
                else:
                    x, y = found
                    hit = matches(looked.image, x, y, area, block, looked.lines)
                    if isinstance(hit, str):
                        miss, hit = hit, None
                if hit is None:
                    # The run log gets the reason's code alone: its text may quote the window's (run_log: no window
                    # text). The text goes to the answer only.
                    cycle["miss"] = getattr(miss, "code", "other")
                    misses += 1
                    if misses >= ABSENT_FRAMES or self._clock() - last_seen >= ABSENT_SECONDS:
                        ended, detail = "absent", miss or ""
                        break
                    continue
                misses, last_seen = 0, self._clock()
                stage("matched")
                if not (area[0] + EDGE <= x <= area[2] - EDGE and area[1] + EDGE <= y <= area[3] - EDGE):
                    ended, detail = "edge", f"({x}, {y}) is within {EDGE} px of the area's edge"
                    break
                if last_click is not None:
                    wait = last_click + MIN_GAP - self._clock()
                    if wait > 0:
                        await self._sleep(wait)
                stop = self._stop(watch, holds)  # before the bridge is asked about the click
                if stop is not None:
                    ended, detail = stop
                    break
                if source is not None and self._check_late(check, last_check):  # dropped at the next cycle's top
                    continue
                if clicks and front is None:
                    ended, detail = "front_unknown", ("after the first click the app in front could not be read, so "
                                                      "another app coming to the front could not be told")
                    break
                stage("before_front")
                if front is not None and self._front_now(source, cycle) != front:
                    ended = "front_changed"
                    break
                stage("front")
                if self._clock() - looked.frame.taken_at > MAX_AGE:  # look again rather than ask about an old one
                    stale += 1
                    cycle["late_ms"] = round((self._clock() - looked.frame.taken_at) * 1000, 1)
                    if stale >= (STALE_LIMIT if clicks else FIRST_STALE_LIMIT):
                        ended = "too_slow"
                        detail = f"{self._clock() - looked.frame.taken_at:.2f} s from asking for the picture"
                        break
                    continue
                if self._clock() - started >= seconds:  # the look and the model took the last of the time
                    ended = "limit_seconds"
                    break
                code = click_code(app, x, y, window[0])
                note = await self._authorize(f"Click {quoted(target)}", code, repeat=agreement)
                stage("authorized")
                if note is not None:
                    ended, detail = "held", note
                    break
                sent = self._clock()
                age = sent - looked.frame.taken_at
                if age > MAX_AGE:  # the bridge's answer took the time: this one is not sent, and it ends here
                    cycle["late_ms"] = round(age * 1000, 1)
                    ended, detail = "too_slow", f"{age:.2f} s from asking for the picture to the click"
                    break
                stop = self._stop(watch, holds)  # just before it is sent
                if stop is not None:
                    ended, detail = stop
                    break
                cycle["read_to_click_ms"] = round(age * 1000, 1)  # only clicks that are sent
                stage("sent")
                stale = 0
                watch.acting()
                last_click = sent
                try:
                    result = await asyncio.wait_for(self._step("computer_use", {"title": f"Click {quoted(target)}",
                                                                                "code": code}), CLICK_TIMEOUT)
                except TimeoutError:
                    ended, detail = "driver_timeout", f"the click did not finish within {CLICK_TIMEOUT:g} s"
                    break
                finally:
                    watch.acted()
                cycle["click_ms"] = round((self._clock() - sent) * 1000, 1)
                stage("clicked")
                if getattr(result, "isError", False):
                    ended, detail = "click_failed", _text(result)
                    break
                clicks += 1
                clicked_block = hit
                if front is None:
                    front = self._front()  # the first click brought the app forward, as you were told
        except asyncio.CancelledError:
            record.update(clicks=clicks, ended="stopped", seconds=round(self._clock() - started, 3))
            raise
        finally:
            self._tell(record)
            self._drop_check(check)
            if source is not None:
                self._close_source(source)
        if ended == "user_input" and self._user_moved is not None:
            self._user_moved()  # as the bridge does for any step: the run pauses for you
        elapsed = self._clock() - started
        record.update(clicks=clicks, ended=ended, seconds=round(elapsed, 3))
        ages = [c["read_to_click_ms"] for c in record["cycles"] if "read_to_click_ms" in c]
        if ages:
            record["read_to_click_ms"] = sorted(ages)
        text = f"Clicked {quoted(target)} {clicks} times in {elapsed:.1f} s inside the area; stopped: {WHY[ended]}"
        return Done(text + (f" ({detail})." if detail else "."), clicks, ended, record)

    def _tell(self, record: dict) -> None:
        """Gives on_cycle the cycles that are over and it has not had; a failing on_cycle never stops the loop."""
        if self._on_cycle is None:
            return
        cycles = record["cycles"]
        while self._told < len(cycles):
            self._told += 1
            try:
                self._on_cycle(cycle_line(self._told, cycles[self._told - 1]))
            except Exception as error:  # noqa: BLE001 - the log is a record, not part of the loop
                log.info("a cycle could not be logged: %s", type(error).__name__)

    def _check_late(self, check, started: float) -> bool:
        """Whether the background driver read in flight is past ``CHECK_DEADLINE``."""
        return check is not None and not check.done() and self._clock() - started > CHECK_DEADLINE

    def _drop_check(self, check) -> None:
        if check is not None and not check.done():
            check.cancel()
        return None

    def _checked(self, got, window, content, reference: Grid, words, area) -> tuple[str, str] | None:
        """Why the background driver read ends the loop, or None: the checks of a driver picture."""
        if isinstance(got, tuple):
            return got
        if got.window[1] != window[1] or got.content != content:
            return "window_changed", "its title or size is not the one asked about"
        why = outside(reference, got.grid, area)
        if why is not None:
            return "outside_changed", why
        why = new_text(words, placed_lines_in(got.lines, area))
        if why is not None:
            return "new_text", why
        return None

    async def _open_source(self, looked: Look, window, area, block: Block, reference: Grid,
                           record: dict) -> tuple[FrameSource, int, Any] | None:
        """The window's frame source, once its first frame agrees with the driver's picture ``looked`` (the window
        around the area, the agreed block in it); else None, with why in the run log (the driver every cycle). A
        source that is not used is closed, whatever happened."""
        started = self._clock()
        try:
            part, backdrop = _window_part(looked)
            opened = await self._run(self._frames, looked.frame.caption, window[1], part)
        except Exception as error:  # noqa: BLE001 - an opener that fails leaves the driver every cycle
            opened = f"the frame source could not open ({type(error).__name__})"
        if isinstance(opened, str):
            record["frames"] = opened
            return None
        why: str | None = "it was not checked"
        try:
            shot = await self._run(opened.next, -1, FIRST_FRAME_WAIT)
            why = ("no frame came" if shot is None else shot if isinstance(shot, str)
                   else outside(reference, grid(_pasted(backdrop, shot.image), looked.content), area))
            if why is None and find(_pasted(backdrop, shot.image), area, block, looked.lines) is None:
                why = f"{block.describe()} does not show in the source's frame"
        except Exception as error:  # noqa: BLE001 - a source that fails is not used
            why = f"it failed ({type(error).__name__})"
        finally:
            if why is not None:
                self._close_source(opened)
        if why is not None:
            record["frames"] = f"not used: {why}"
            return None
        record["frames"] = "used"
        record["frames_open_ms"] = round((self._clock() - started) * 1000, 1)
        return opened, shot.seq, backdrop

    async def _source_look(self, source: FrameSource, after: int, clicked: Block | None, asked: Look, lines,
                           cycle: dict, backdrop) -> Look | str | None:
        """The newest source frame after ``after`` as a picture; once a click went, the newest in which its block
        changed (up to ``REACT_WAIT``: a press flash that is over by the newest frame is not taken for a reaction).
        None: no new frame within ``STILL_WAIT`` (the driver is read instead); text: the source cannot be used."""
        started = self._clock()
        held = None  # a frame in which the clicked block changed, while a newer one is looked for
        try:
            while True:
                shot = await self._run(source.next, after, 0 if held is not None else STILL_WAIT)
                if isinstance(shot, str):
                    return shot
                if shot is None:
                    if held is None:
                        again = getattr(source, "again", None)
                        shot = await self._run(again, after) if again is not None and after else None
                        if shot is None:
                            cycle["still"] = True
                            return None
                        cycle["confirmed"] = True  # the same frame, which the source vouches is still the screen
                        break
                    shot = held  # nothing newer: the changed frame is the newest
                    break
                after = shot.seq
                if clicked is None:
                    break
                if changed(_pasted(backdrop, shot.image), clicked):
                    held = shot
                    if self._clock() - started >= REACT_WAIT:  # frames keep coming: take this one
                        break
                    continue
                held = None  # the newest frame shows the block as before (a press flash, or not yet)
                if self._clock() - started >= REACT_WAIT:
                    break
        except Exception as error:  # noqa: BLE001 - a source that fails is not used any more
            return f"the frame source failed ({type(error).__name__})"
        age = shot.age()
        cycle.update(source="frames", frame_ms=round((self._clock() - started) * 1000, 1),
                     frame_age_ms=round(age * 1000, 1))
        image = _pasted(backdrop, shot.image)
        return Look(Taken(self._clock() - age), image, lines, asked.window, grid(image, asked.content),
                    asked.content, asked.scale, (), source="frames", seq=shot.seq)

    def _front_now(self, source: FrameSource | None, cycle: dict):
        """The app in front before a click: from the frame source where it vouches for a current answer (its helper
        reads Launch Services every 10 ms), else from the system (``front``), as without a source. The same answer
        either way."""
        read = getattr(source, "front", None) if source is not None else None
        if read is not None:
            try:
                known, app = read()
            except Exception:  # noqa: BLE001 - a source that cannot tell: the system is asked
                known, app = False, None
            if known:
                cycle["front_from"] = "source"
                return app
        cycle["front_from"] = "system"
        return self._front()

    def _close_source(self, source: FrameSource) -> None:
        try:
            source.close()
        except Exception:  # noqa: BLE001 - the helper ends with its own exit; the loop's answer stands
            pass
        return None

    def _ended(self, found: tuple, record: dict) -> Done:
        ended, detail = found
        record.update(clicks=0, ended=ended)
        return Done(f"Not run: {WHY[ended]} ({detail}).", ended=ended, record=record)

    async def _look(self, app, window: int | None, cycle: dict) -> Look | tuple[str, str]:
        started = self._clock()
        got = await self._read(app, window=window)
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
        view = seen(frame, image, found, need_text=False)
        if isinstance(view, str):
            return "no_picture", view
        return Look(frame, image, view.lines, which, grid(image, view.content), view.content, view.scale,
                    _as_read(found, view.scale))

    async def _point(self, looked: Look, area, target: str, cycle: dict) -> tuple:
        """The model's point inside the area, in the picture's pixels; or ("absent", why), or an end reason. The
        model is shown ``model_view`` (the area and a band around it); a point in the band is "absent"."""
        view = model_view(area, looked.content)
        crop = looked.image.crop(view)
        started = self._clock()
        point = await locate_with(self._backend, crop, target, self._run, cycle)
        cycle["model_ms"] = round((self._clock() - started) * 1000, 1)
        if isinstance(point, str):
            return "model", point
        cycle["confidence"] = round(point.confidence, 3)
        if point.confidence < MIN_SCORE:
            return "absent", Why(f"nothing stood out (score {point.confidence:.2f})", "low_score")
        x, y = round(point.x) + view[0], round(point.y) + view[1]
        if not (area[0] <= x < area[2] and area[1] <= y < area[3]):
            return "absent", Why("the model pointed outside the area", "model_outside_area")
        return x, y


def _window_part(looked: Look) -> tuple[tuple[int, int], Any]:
    """The window's own part of a driver picture (without the driver's rulers, which ``content`` may hold), and a
    picture of ``content``'s size with the rulers alone, to paste frames on: what is compared stays the same."""
    width, height = looked.content
    margins = getattr(looked.frame, "margins", None) or (0, 0)
    part = (min(width, looked.image.width - margins[0]), min(height, looked.image.height - margins[1]))
    backdrop = looked.image.crop((0, 0, width, height)).convert("RGB")
    backdrop.paste((0, 0, 0), (0, 0, *part))  # nothing of the window is kept
    return part, backdrop


def _pasted(backdrop, image):
    """A frame of the window's part on the rulers' backdrop: a picture like the driver's."""
    if backdrop is None or image.size == backdrop.size:
        return image
    out = backdrop.copy()
    out.paste(image, (0, 0))
    return out


def _as_read(found: dict, scale: float) -> tuple:
    """The text lines as the window shows them (``seen`` keeps them folded, for comparing), in picture px."""
    lines = []
    for item in found.get("elements") or []:
        if (isinstance(item, list) and len(item) == 5 and isinstance(item[0], str)
                and all(isinstance(v, (int, float)) for v in item[1:])):
            label, left, top, width, height = item
            lines.append((" ".join(label.split()), (int(left / scale), int(top / scale),
                                                    int((left + width) / scale + 0.999),
                                                    int((top + height) / scale + 0.999))))
    return tuple(lines)


def _text(result: Any) -> str:
    blocks = getattr(result, "content", None) or []
    return " ".join(" ".join(getattr(block, "text", "") or "" for block in blocks).split())[:300]
