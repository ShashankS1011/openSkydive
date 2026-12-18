"""The area mode's frame source: the newest picture of the agreed window, without a driver read per click.

``watch_area`` depends on this interface only. An implementation is opened for the window a driver picture is of
and hands out frames already mapped to that driver picture's pixels (the window's part, no rulers), so the loop's
coordinates, checks and clicks are the same as on a driver picture. The first implementation is the macOS screen
stream (``area_stream``, ScreenCaptureKit); another (the driver's own preview stream, Windows, Linux) needs only
an opener here, not a change to the loop.

Where no source can be opened (no implementation on this system, no permission, the window not found), the opener
says why and the area mode reads the driver every cycle, as it always has.

Every method may block: the loop calls them through its ``run`` (a thread).
"""

import time
from dataclasses import dataclass
from typing import Any, Callable, Protocol


@dataclass(frozen=True)
class Shot:
    """One frame, mapped to the driver picture: ``image`` (RGB) is the window's part of the picture at the driver
    picture's size and scale; ``got_at`` is when the source got it, on ``time.monotonic`` (the frame's time for
    ``watch_area.MAX_AGE``: no later than its capture, so a source subtracts what delivery it cannot see); ``seq``
    grows with every frame."""

    image: Any
    got_at: float
    seq: int

    def age(self, now: float | None = None) -> float:
        return max(0.0, (time.monotonic() if now is None else now) - self.got_at)


class FrameSource(Protocol):
    def next(self, after: int, wait: float) -> Shot | str | None:
        """The newest frame with ``seq`` above ``after``; None when none came within ``wait`` s (a still screen,
        the loop then reads the driver); or why the source cannot be used any more (also: a frame taken while the
        window was not where it was when the source opened). It may raise: the loop then stops using it."""

    # Optional: ``again(seq) -> Shot | None``, the frame ``seq`` (the newest handed out) once more, timed at the
    # latest moment the source itself confirmed the screen still showed it, or None when it cannot vouch for that.
    # A source without it is read anew from the driver on a still screen. (``watch_area`` asks with getattr.)
    # Optional: ``front() -> (known, pid)``, the app in front as ``foreground`` reads it, where the source can tell it
    # cheaply and currently; ``known`` False: the loop asks the system itself.

    def window_change(self) -> str | None:
        """Why the window is not where and as large as when the source opened (``moved``, ``changed size``, ``not
        on screen``, ``closed``), or None. Cheap: called every cycle."""

    def close(self) -> None:
        """Idempotent."""


# (driver picture's caption, window title, the window's part of the picture in px) -> a source, or why there is none
Opener = Callable[[str, str, tuple[int, int]], "FrameSource | str"]


def opener(system: str | None = None) -> tuple[Opener | None, str]:
    """The opener this machine has, and what it is (or why there is none: the driver every cycle)."""
    import sys

    if (system or sys.platform) == "darwin":
        from . import screen_stream

        why = screen_stream.offered()
        if why is None:
            from .area_stream import open_window_stream

            return open_window_stream, "screen stream"
        return None, why
    return None, f"no frame source on {system or sys.platform}"
