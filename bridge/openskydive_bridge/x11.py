"""The X11 display, read through libX11 (ctypes): window properties, for the app in front on Linux.

Linux only, and X11 sessions only. A Wayland session is refused (``session_problem``), even when it runs XWayland
and so has a ``DISPLAY``: there an X client sees only the other X clients' windows, never which app is in front.

Xlib's default error handler ends the process on any protocol error (a window that closed between two calls is
enough), so opening a ``Display`` puts in a handler that only counts errors, and every call here is checked against
that count. A lost connection (the X server ended: the desktop session is over) ends the process, as Xlib does by
default; where libX11 exports ``XSetIOExitHandler`` (not Ubuntu 24.04's 1.8.7) the connection is only marked lost
and every later read raises. Either way nothing more is clicked.
Calls hold one lock: the loop reads from a thread.

Nothing here needs a permission or leaves the computer: it asks the local X server about its own windows.
"""

import ctypes
import ctypes.util
import logging
import os
import threading
from typing import Mapping

log = logging.getLogger(__name__)

SUCCESS = 0
ANY_PROPERTY_TYPE = 0
_LONG_READ = 1024  # 32-bit items read from a property at most (a window id, a pid, a short list)

_lock = threading.RLock()
_errors = [0]  # protocol errors seen by the handler, process-wide (one handler per process)
_lost: set[int] = set()  # connections the X server dropped
_HANDLER_TYPE = ctypes.CFUNCTYPE(ctypes.c_int, ctypes.c_void_p, ctypes.c_void_p)
_IO_HANDLER_TYPE = ctypes.CFUNCTYPE(ctypes.c_int, ctypes.c_void_p)
_IO_EXIT_TYPE = ctypes.CFUNCTYPE(None, ctypes.c_void_p, ctypes.c_void_p)


@_HANDLER_TYPE
def _count_error(_display, _event):
    _errors[0] += 1
    return 0


@_IO_HANDLER_TYPE
def _lost_connection(display):  # instead of printing and exiting: the reads on it raise from now on
    _lost.add(display)
    return 0


@_IO_EXIT_TYPE
def _stay(display, _data):  # instead of exit(): Xlib returns to the call, which then sees the connection lost
    _lost.add(display)


class X11Error(OSError):
    """The X server refused a request (a window that is gone), or there is no X display."""


def session_problem(env: Mapping[str, str] | None = None) -> str | None:
    """Why this is not an X11 session (Wayland, or no display), or None when it is."""
    env = os.environ if env is None else env
    if env.get("WAYLAND_DISPLAY") or env.get("XDG_SESSION_TYPE", "").casefold() == "wayland":
        return "a Wayland session: which app is in front cannot be read there"
    if not env.get("DISPLAY"):
        return "no X11 display (DISPLAY is not set)"
    return None


def load() -> ctypes.CDLL:
    """libX11, with the calls used here typed."""
    name = ctypes.util.find_library("X11") or "libX11.so.6"
    lib = ctypes.CDLL(name)
    lib.XInitThreads.restype = ctypes.c_int
    lib.XInitThreads.argtypes = []
    lib.XOpenDisplay.restype = ctypes.c_void_p
    lib.XOpenDisplay.argtypes = [ctypes.c_char_p]
    lib.XCloseDisplay.restype = ctypes.c_int
    lib.XCloseDisplay.argtypes = [ctypes.c_void_p]
    lib.XDefaultRootWindow.restype = ctypes.c_ulong
    lib.XDefaultRootWindow.argtypes = [ctypes.c_void_p]
    lib.XInternAtom.restype = ctypes.c_ulong
    lib.XInternAtom.argtypes = [ctypes.c_void_p, ctypes.c_char_p, ctypes.c_int]
    lib.XGetWindowProperty.restype = ctypes.c_int
    lib.XGetWindowProperty.argtypes = [
        ctypes.c_void_p, ctypes.c_ulong, ctypes.c_ulong, ctypes.c_long, ctypes.c_long, ctypes.c_int, ctypes.c_ulong,
        ctypes.POINTER(ctypes.c_ulong), ctypes.POINTER(ctypes.c_int), ctypes.POINTER(ctypes.c_ulong),
        ctypes.POINTER(ctypes.c_ulong), ctypes.POINTER(ctypes.c_void_p)]
    lib.XFree.restype = ctypes.c_int
    lib.XFree.argtypes = [ctypes.c_void_p]
    lib.XSetErrorHandler.restype = ctypes.c_void_p
    lib.XSetErrorHandler.argtypes = [_HANDLER_TYPE]
    lib.XSetIOErrorHandler.restype = ctypes.c_void_p
    lib.XSetIOErrorHandler.argtypes = [_IO_HANDLER_TYPE]
    try:
        lib.XSetIOExitHandler.restype = None
        lib.XSetIOExitHandler.argtypes = [ctypes.c_void_p, _IO_EXIT_TYPE, ctypes.c_void_p]
    except AttributeError:  # libX11 before 1.7: a lost connection still ends the process
        pass
    return lib


def connect(lib, name: str | None = None) -> int:
    """A new connection to the X server, with the handlers above; raises when there is none."""
    with _lock:
        lib.XInitThreads()
        lib.XSetErrorHandler(_count_error)
        display = lib.XOpenDisplay(name.encode() if name else None)
        if not display:
            raise X11Error("the X display could not be opened")
        _lost.discard(display)  # a new connection at the address of one lost before
        # A lost connection means the X server ended: the desktop session is over, so nothing can be clicked any
        # more. Without XSetIOExitHandler, Xlib's own handler ends the process: the bridge stops, and with it any
        # loop; it fails stopped, never on. With it, the reads raise and the loop stops on that. (Python cannot keep
        # Xlib from exiting otherwise: a ctypes callback cannot leave the Xlib call without returning to it.)
        exit_handler = getattr(lib, "XSetIOExitHandler", None)
        if exit_handler is not None:
            lib.XSetIOErrorHandler(_lost_connection)
            exit_handler(display, _stay, None)
        else:
            log.debug("libX11 has no XSetIOExitHandler: losing the X server ends the bridge")
    return display


def lost(display) -> bool:
    return display in _lost


class Display:
    """One connection to the X server, for reading window properties."""

    def __init__(self, lib=None, name: str | None = None):
        self._lib = lib if lib is not None else load()
        self._display = connect(self._lib, name)
        self.root = int(self._lib.XDefaultRootWindow(self._display))
        self._atoms: dict[str, int] = {}

    def atom(self, name: str) -> int:
        """The atom's number, 0 when the server has none of that name (no window can have such a property)."""
        if name not in self._atoms:
            with _lock:
                if lost(self._display):
                    raise X11Error("the connection to the X server was lost")
                found = int(self._lib.XInternAtom(self._display, name.encode(), 1))  # only if it exists
                if lost(self._display):
                    raise X11Error("the connection to the X server was lost")
                self._atoms[name] = found
        return self._atoms[name]

    def _property(self, window: int, name: str) -> tuple[int, int, bytes] | None:
        """(format, item count, raw bytes) of a property, or None when the window has none."""
        atom = self.atom(name)
        if not atom:
            return None
        kind, fmt, count, after = ctypes.c_ulong(), ctypes.c_int(), ctypes.c_ulong(), ctypes.c_ulong()
        data = ctypes.c_void_p()
        with _lock:
            before = _errors[0]
            status = self._lib.XGetWindowProperty(
                self._display, window, atom, 0, _LONG_READ, 0, ANY_PROPERTY_TYPE, ctypes.byref(kind),
                ctypes.byref(fmt), ctypes.byref(count), ctypes.byref(after), ctypes.byref(data))
            failed = _errors[0] != before or lost(self._display)
            try:
                if failed or status != SUCCESS:
                    raise X11Error(f"the X server refused to read {name}")
                if not kind.value or not data.value:
                    return None
                # format 32 comes as C longs (8 bytes on 64-bit), 16 as shorts, 8 as bytes
                size = {32: ctypes.sizeof(ctypes.c_long), 16: 2, 8: 1}.get(fmt.value)
                if size is None:
                    return None
                return fmt.value, count.value, ctypes.string_at(data.value, size * count.value)
            finally:
                if data.value:
                    self._lib.XFree(data)

    def cardinals(self, window: int, name: str) -> list[int] | None:
        """A 32-bit property (CARDINAL, WINDOW, ATOM) as numbers, or None when the window has none."""
        found = self._property(window, name)
        if found is None or found[0] != 32:
            return None
        _, count, raw = found
        return list((ctypes.c_ulong * count).from_buffer_copy(raw))

    def text(self, window: int, name: str) -> str | None:
        """An 8-bit property (STRING, UTF8_STRING) as text, or None when the window has none."""
        found = self._property(window, name)
        if found is None or found[0] != 8:
            return None
        return found[2].split(b"\0", 1)[0].decode("utf-8", "replace")

    def close(self) -> None:
        with _lock:
            if self._display:
                if not lost(self._display):  # Xlib cannot close a lost connection cleanly: left as it is
                    self._lib.XCloseDisplay(self._display)
                self._display = None


def open_display(lib=None) -> Display | None:
    """The X display, or None (with the reason logged) where there is none to read."""
    problem = session_problem()
    if problem is not None:
        log.info("Cannot read X11 here: %s", problem)
        return None
    try:
        return Display(lib)
    except (OSError, AttributeError) as error:
        log.info("Cannot read X11 here: %s", type(error).__name__)
        return None
