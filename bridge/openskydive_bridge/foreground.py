"""Which app is in front, and bringing an app forward.

A click through ``computer`` brings the app it clicks forward and leaves it there, and keys typed
through ``computer`` then go to that app. The Authorizer reads the front app to know where keys
go, brings that app forward before keys or a click at a point when another came in front, and
brings your app back at the edges of the task (see its docstring). Only macOS can read and bring
apps forward here; elsewhere nothing is read or brought back.

watch_and_click needs only to read which app is in front, to stop when another comes there
(``front_reader``): macOS reads it as above, Windows from the foreground window's process
(``WindowsFront``), Linux on X11 from the active window's process (``X11Front``), with nothing brought
back on either.
"""

import logging
import re
import socket
import subprocess
import sys
from typing import Callable, Protocol

log = logging.getLogger(__name__)

_PID = re.compile(r'"pid"\s*=\s*(\d+)')
_BUNDLE = re.compile(r'"LSBundlePath"\s*=\s*"([^"]+)"')
_NAME = re.compile(r'"LSDisplayName"\s*=\s*"([^"]+)"')
_BUNDLE_ID = re.compile(r'"CFBundleIdentifier"\s*=\s*"([^"]+)"')
# openSkydive's own bar: clicking it to answer a question brings it to the front, but it is
# never the app keys should go to or the one to bring back (src-tauri/tauri.conf.json).
OWN_BUNDLE_ID = "dev.thinkflowlab.openskydive"
_TIMEOUT = 2.0


class Foreground(Protocol):
    def front(self) -> int | None:
        """The process id of the app in front, or None if that cannot be told."""

    def bring_back(self, app: int) -> bool:
        """Ask for this app to be in front again; whether the request was made."""

    def name(self, app: int) -> str | None:
        """The name the app shows, or None if that cannot be told."""


class MacForeground:
    """Reads the front app from Launch Services and brings one forward the way the Dock does.

    ``open -a`` goes through Launch Services, as clicking the app in the Dock would; an app with
    no window open may open one. ``NSRunningApplication activateWithOptions:`` was tried first:
    from the bridge, a background process, it returned YES and left the other app in front
    (macOS 26). Neither needs a permission: no Accessibility, no Automation and no Apple events.
    """

    def front(self) -> int | None:
        """The app in front; None for openSkydive's own bar, or if it cannot be read."""
        try:
            asn = _lsappinfo("front").strip()
            if not asn:
                return None
            info = _lsappinfo("info", "-only", "pid", "-only", "bundleid", asn)  # one call for both (2 before)
            found, bundle = _PID.search(info), _BUNDLE_ID.search(info)
        except (OSError, subprocess.SubprocessError):
            return None
        if bundle is not None and bundle.group(1) == OWN_BUNDLE_ID:
            return None
        return int(found.group(1)) if found else None

    def bring_back(self, app: int) -> bool:
        try:
            asn = _lsappinfo("find", f"pid={app}").strip()
            found = _BUNDLE.search(_lsappinfo("info", "-only", "bundlepath", asn)) if asn else None
            if found is None:
                return False  # it has quit, or has no bundle to open
            opened = subprocess.run(["/usr/bin/open", "-a", found.group(1)], capture_output=True, timeout=_TIMEOUT)
        except (OSError, subprocess.SubprocessError):
            return False
        return opened.returncode == 0

    def name(self, app: int) -> str | None:
        try:
            asn = _lsappinfo("find", f"pid={app}").strip()
            found = _NAME.search(_lsappinfo("info", "-only", "name", asn)) if asn else None
        except (OSError, subprocess.SubprocessError):
            return None
        return found.group(1) if found else None


def _lsappinfo(*args: str) -> str:
    return subprocess.run(
        ["/usr/bin/lsappinfo", *args], capture_output=True, text=True, timeout=_TIMEOUT, check=False
    ).stdout


class WindowsFront:
    """Reads the app in front on Windows: the process of the foreground window (user32, through ctypes).

    ``GetForegroundWindow`` gives the window that has the focus (0 when none has, for instance while
    the focus is changing hands); ``GetWindowThreadProcessId`` gives the process id that owns it.
    Neither needs a permission. Nothing is brought forward here. ``user32`` is given for tests.
    """

    def __init__(self, user32=None):
        self._user32 = user32 if user32 is not None else _user32()

    def front(self) -> int | None:
        import ctypes

        try:
            window = self._user32.GetForegroundWindow()
            if not window:
                return None
            pid = ctypes.c_ulong(0)
            self._user32.GetWindowThreadProcessId(window, ctypes.byref(pid))
        except (OSError, AttributeError, ValueError, TypeError):
            return None
        return pid.value or None


def _user32():
    """Windows' user32 with the two calls' types declared, or None where there is none (macOS, Linux)."""
    import ctypes

    loader = getattr(ctypes, "WinDLL", None)
    if loader is None:
        return None
    from ctypes import wintypes

    try:
        user32 = loader("user32", use_last_error=True)
    except OSError:
        return None
    user32.GetForegroundWindow.restype = wintypes.HWND
    user32.GetForegroundWindow.argtypes = []
    user32.GetWindowThreadProcessId.restype = wintypes.DWORD
    user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
    return user32


class X11Front:
    """Reads the app in front on Linux under X11: the process of the window the window manager says is active.

    The window manager names the active window in the root window's ``_NET_ACTIVE_WINDOW`` (EWMH), and the app
    sets its process id in that window's ``_NET_WM_PID``. Either can be missing (a window manager without EWMH,
    no window active, an app that does not set its pid): then it cannot be told, never a guess. A window whose
    ``WM_CLIENT_MACHINE`` names another machine runs there, so its pid says nothing here: also None. Nothing
    needs a permission; nothing is brought forward. ``display`` is an ``x11.Display`` (given for tests).
    """

    def __init__(self, display, host: str | None = None):
        self._x = display
        self._host = _short_host(host if host is not None else socket.gethostname())

    def front(self) -> int | None:
        try:
            active = self._x.cardinals(self._x.root, "_NET_ACTIVE_WINDOW")
            if not active or not active[0]:
                return None
            window = active[0]
            machine = self._x.text(window, "WM_CLIENT_MACHINE")
            if machine is not None and _short_host(machine) != self._host:
                return None
            pid = self._x.cardinals(window, "_NET_WM_PID")
        except (OSError, ValueError):
            return None
        return pid[0] if pid and 0 < pid[0] < 2 ** 31 else None


def _short_host(name: str) -> str:
    return name.split(".", 1)[0].casefold()


def _x11_front(display=None) -> Callable[[], int | None] | None:
    """The X11 reader, or None where it cannot read: no X11 session (Wayland), no display, or a window manager
    that does not name the active window."""
    if display is None:
        from . import x11

        display = x11.open_display()
        if display is None:
            return None
    try:
        supported = display.cardinals(display.root, "_NET_SUPPORTED") or []
    except (OSError, ValueError):
        supported = []
    if not display.atom("_NET_ACTIVE_WINDOW") or display.atom("_NET_ACTIVE_WINDOW") not in supported:
        log.info("Cannot read the app in front here: the window manager does not name the active window (EWMH)")
        display.close()
        return None
    return X11Front(display).front


def front_reader(platform: str | None = None, user32=None, display=None) -> Callable[[], int | None] | None:
    """What reads the app in front for watch_and_click (macOS, Windows, Linux on X11), or None where nothing can.

    Windows and Linux only read it: nothing is brought back there (``desktop_foreground`` stays None).
    """
    system = platform or sys.platform
    if system == "darwin":
        return MacForeground().front
    if system == "win32":
        user32 = user32 if user32 is not None else _user32()
        if user32 is None:
            log.info("Cannot read the app in front here: user32 could not be loaded")
            return None
        return WindowsFront(user32).front
    if system.startswith("linux"):
        return _x11_front(display)
    return None


def desktop_foreground() -> Foreground | None:
    """The front app of this desktop, or None where it cannot be brought back."""
    if sys.platform != "darwin":
        log.info("Cannot bring your app back to the front here after the agent uses the mouse and keyboard")
        return None
    return MacForeground()
