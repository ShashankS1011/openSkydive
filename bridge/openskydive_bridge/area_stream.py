"""A frame source for the area mode (``frame_source``) on macOS: the agreed window's place on screen as it shows.

One driver read per click costs about 300 ms, which leaves no room in ``watch_area.MAX_AGE`` for the model and the
click. A stream of the window's place on screen (``screen_stream``, ScreenCaptureKit) has a new frame within a few
ms of every change. This module finds the window the driver read (its app, title and size: exactly one, never a
guess), starts the stream at the driver picture's scale, so a frame's pixels are the window picture's pixels, and
hands out frames as pictures the area loop can check like the driver's (``frame_source.Shot``).

The stream captures the window by itself (``MODE`` "window"): its own pixels, as the driver's picture is (the driver
captures the window by itself too, so a window of another app over it shows in neither). ScreenCaptureKit sends such
a stream's frames at its rate even while the window is still (desktop run: ~58 a second), so a page that waits for
its first click still has a picture under ``watch_area.MAX_AGE`` without a driver read. A region stream (the window's
place on screen, "region") sends a frame only when something there changed, so a still page brings none; it is kept
to compare. Either tracks the window's place: a frame taken after it moved or changed size is not used.

What it is not: the text in the window (no text recognition here) and the window's title. The loop still reads the
window from the driver for those, in the background (``watch_area.CHECK_EVERY``).

Everything here blocks (a subprocess, a wait on shared memory): the loop calls it through its ``run``.
"""

import re
import subprocess
import time

from . import screen_stream
from .frame_source import Shot

SIZE_SLACK = 2  # px a frame may differ from the window picture's size each way (rounding); more: not the window
# s taken off a frame's arrival for its time: ScreenCaptureKit's delivery before the helper got it, which it does not
# report (its capture time is the refresh the frame goes on glass, often after arrival). One refresh at 60 Hz.
DELIVERY = 1 / 60
MODE = "region"  # what the stream captures: "region" (its place on screen) or "window" (the window by itself)
# s since the stream's latest confirmation beyond which it vouches for nothing: its callbacks have stopped. On a still
# region ScreenCaptureKit confirms ~26 times a second (screen-stream session: gap p50 32 ms).
CONFIRM_GAP = 0.1
# s since the helper's latest read of the app in front began beyond which its answer is not used: the loop then
# asks the system itself (``foreground``), as without a stream. The helper reads Launch Services anew every 10 ms
# (the source lsappinfo reads); the per-click lsappinfo read it replaces took ~14 ms on the desktop.
FRONT_GAP = 0.05
# The driver's own lines (plan_steps): its header ``App: "X".`` alone on a line, or its window line
# ``Window 0: "Title", App: "X"`` (plain in older drivers), at a line's start: text the window shows (its recognised
# lines are in the same caption, quoted inside a list) is not read for it.
_APP = re.compile(r'(?m)^(?:App: "([^"\n]+)"\.?$|Window \d+(?:: ".*")?, App: (?:"([^"\n]+)"|([^\n",]+)))')


def app_of(caption: str) -> str | None:
    """The app a driver picture is of, as its caption's window line names it (``Window 0: "Title", App: "X"``)."""
    found = _APP.search(caption or "")
    return next(name for name in found.groups() if name).strip() if found else None


def match_window(windows: list[dict], app: str, title: str, content: tuple[int, int]) -> tuple[dict, float] | str:
    """The one normal on-screen window of ``app`` with ``title`` whose size gives the driver's picture ``content``
    (at the scale the driver shrinks large windows by), and that scale; or why there is not exactly one.

    A window whose title cannot be read (empty: the helper's listing without Screen Recording for the process that
    runs it, as on the desktop run) is matched by app and size alone, still exactly one. A wrong one would not get
    past the loop's check of the first frame against the driver's picture."""
    found = []
    for window in windows:
        if window.get("layer", 0) != 0 or not window.get("on_screen", True):
            continue
        if str(window.get("app", "")).casefold() != app.casefold() or window.get("title") not in (title, ""):
            continue
        size = (float(window.get("width", 0)), float(window.get("height", 0)))
        if min(size) <= 0:
            continue
        scale = screen_stream.picture_scale(content, size)
        if abs(size[0] * scale - content[0]) <= SIZE_SLACK and abs(size[1] * scale - content[1]) <= SIZE_SLACK:
            found.append((window, scale))
    if len(found) == 1:
        return found[0]
    return (f"{len(found)} windows of {app} with that title and size are on screen" if found
            else f"no on-screen window of {app} with that title and size ({_sizes(windows, app)} for "
                 f"{content[0]}x{content[1]})")


def _sizes(windows: list[dict], app: str) -> str:
    """The app's windows' sizes and layers, for why none matched (no titles: the window's own text)."""
    sizes = [f"{w.get('width', 0):g}x{w.get('height', 0):g}" + ("" if w.get("layer", 0) == 0 else f" layer {w['layer']}")
             + ("" if w.get("on_screen", True) else " off screen")
             for w in windows if str(w.get("app", "")).casefold() == app.casefold()]
    return ", ".join(sizes) or "none of its windows listed"


class WindowStream:
    """One stream of the agreed window's place on screen (a ``frame_source.FrameSource``)."""

    def __init__(self, stream, content: tuple[int, int], now_ns=screen_stream.now_ns, monotonic=time.monotonic):
        self._stream = stream
        self._content = content
        self._now_ns = now_ns
        self._monotonic = monotonic
        self._start = getattr(stream, "start_window", None)  # where the window was when the stream started
        self._last: tuple[int, object] | None = None  # the newest frame handed out: its seq and image

    def next(self, after: int, wait: float) -> Shot | str | None:
        """The newest frame after ``after``; None when none came within ``wait`` s (a still screen); or why the
        stream cannot be used any more."""
        try:
            frame = self._stream.wait_newer(after, timeout=wait)
        except screen_stream.ScreenStreamError as error:
            return f"the screen stream stopped: {error}"
        if frame is None:
            return None
        moved = screen_stream.window_change(self._start, getattr(frame, "window", None))
        if moved is not None:  # its pixels are not where the window picture's are
            return f"a frame was taken after this: {moved}"
        image = frame.image()
        width, height = self._content
        if image.size != (width, height):
            if abs(image.width - width) > SIZE_SLACK or abs(image.height - height) > SIZE_SLACK:
                return f"the screen stream's frame is {image.width}x{image.height} px, not the window's {width}x{height}"
            image = image.resize((width, height))
        since = max(0.0, (self._now_ns() - frame.arrival_ns) / 1e9)
        self._last = (frame.seq, image)
        return Shot(image, self._monotonic() - since - DELIVERY, frame.seq)

    def again(self, seq: int) -> Shot | None:
        """Frame ``seq`` (the newest handed out) once more, timed at the stream's latest confirmation that the screen
        still showed it; None when there is none to vouch for it.

        Only the helper's record of an explicit ScreenCaptureKit callback counts, *complete* or *idle* ("nothing
        changed since the last frame"), and only one for this very frame (a newer frame means the screen changed).
        Its time is the callback's arrival, less ``DELIVERY`` as for a frame. None as well when the latest is more than
        ``CONFIRM_GAP`` s old (the callbacks stopped: the stream may be stalled), when the window moved or changed
        size, or when the stream cannot be read: the loop then reads the driver, as with no source."""
        if self._last is None or self._last[0] != seq:
            return None
        confirmed = getattr(self._stream, "confirmed", None)
        try:
            latest = confirmed() if confirmed is not None else None
            moved = self._stream.window_change()
        except screen_stream.ScreenStreamError:
            return None
        if latest is None or latest.seq != seq or moved is not None:
            return None
        since = (self._now_ns() - latest.ns) / 1e9
        if since < 0 or since > CONFIRM_GAP:
            return None
        return Shot(self._last[1], self._monotonic() - since - DELIVERY, seq)

    def front(self) -> tuple[bool, int | None]:
        """The app in front, as ``foreground.MacForeground.front`` gives it (its pid; None for openSkydive's own bar
        or none), from the helper's latest read: ``(True, pid)``. ``(False, None)`` when the helper cannot vouch for
        it (no read yet, the latest older than ``FRONT_GAP``, the stream unreadable): ask the system instead."""
        read = getattr(self._stream, "front", None)
        try:
            latest = read() if read is not None else None
        except screen_stream.ScreenStreamError:
            return False, None
        if latest is None:
            return False, None
        since = (self._now_ns() - latest.ns) / 1e9
        if since < 0 or since > FRONT_GAP:
            return False, None
        return True, (None if latest.own or latest.pid <= 0 else latest.pid)

    def window_change(self) -> str | None:
        return self._stream.window_change()

    def close(self) -> None:
        self._stream.close()


def open_window_stream(caption: str, title: str, content: tuple[int, int], *, module=screen_stream,
                       mode: str = MODE) -> WindowStream | str:
    """A stream of the window the driver's picture (``caption``, ``title``, ``content``) is of, started; or why not."""
    why = module.offered()
    if why is not None:
        return why
    app = app_of(caption)
    if app is None:
        return "the driver's picture does not name its app"
    try:
        found = match_window(module.list_windows(), app, title, content)
        if isinstance(found, str):
            return found
        window, scale = found
        region = (window["x"], window["y"], window["width"], window["height"]) if mode == "region" else None
        from .foreground import OWN_BUNDLE_ID

        stream = module.ScreenStream(region=region, window_id=window["id"], scale=scale, front_own=OWN_BUNDLE_ID)
        stream.start()
    except (module.ScreenStreamError, OSError, ValueError, subprocess.SubprocessError) as error:  # no permission, no helper, a bad answer
        return f"the screen stream could not start: {error}"
    return WindowStream(stream, content)
