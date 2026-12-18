import pytest

from openskydive_bridge import foreground
from openskydive_bridge.foreground import MacForeground, desktop_foreground


def test_off_macos_nothing_is_brought_back(monkeypatch):
    monkeypatch.setattr(foreground.sys, "platform", "linux")
    assert desktop_foreground() is None



def test_the_front_app_is_read_from_launch_services(monkeypatch):
    answers = {("front",): "ASN:0x0-0x1a01a:\n",
               ("info", "-only", "pid", "-only", "bundleid", "ASN:0x0-0x1a01a:"):
                   '"pid"=4242\n"CFBundleIdentifier"="com.apple.Notes"\n'}
    monkeypatch.setattr(foreground, "_lsappinfo", lambda *args: answers[args])
    assert MacForeground().front() == 4242


def test_openskydives_own_bar_in_front_is_not_an_app_to_type_into_or_bring_back(monkeypatch):
    answers = {("front",): "ASN:0x0-0x1b01b:\n",
               ("info", "-only", "pid", "-only", "bundleid", "ASN:0x0-0x1b01b:"):
                   f'"pid"=5151\n"CFBundleIdentifier"="{foreground.OWN_BUNDLE_ID}"\n'}
    monkeypatch.setattr(foreground, "_lsappinfo", lambda *args: answers[args])
    assert MacForeground().front() is None



@pytest.mark.parametrize("front", ["", "\n"])
def test_no_front_app_is_none(monkeypatch, front):
    monkeypatch.setattr(foreground, "_lsappinfo", lambda *args: front)
    assert MacForeground().front() is None


def test_an_app_whose_pid_cannot_be_read_is_none_as_before(monkeypatch):
    answers = {("front",): "ASN:0x0-0x1c01c:\n",
               ("info", "-only", "pid", "-only", "bundleid", "ASN:0x0-0x1c01c:"): '"CFBundleIdentifier"="x.y"\n'}
    monkeypatch.setattr(foreground, "_lsappinfo", lambda *args: answers[args])
    assert MacForeground().front() is None


@pytest.mark.skipif(foreground.sys.platform != "darwin", reason="Launch Services is macOS only")
def test_the_real_front_app_reads_the_same_as_the_three_call_way():
    asn = foreground._lsappinfo("front").strip()
    pid = foreground._PID.search(foreground._lsappinfo("info", "-only", "pid", asn))
    bundle = foreground._BUNDLE_ID.search(foreground._lsappinfo("info", "-only", "bundleid", asn))
    before = None if not pid or (bundle and bundle.group(1) == foreground.OWN_BUNDLE_ID) else int(pid.group(1))
    assert MacForeground().front() == before


def test_an_app_is_brought_back_by_opening_its_bundle(monkeypatch):
    answers = {("find", "pid=4242"): "ASN:0x0-0x1a01a-\"Notes\":\n",
               ("info", "-only", "bundlepath", 'ASN:0x0-0x1a01a-"Notes":'): '"LSBundlePath"="/System/Applications/Notes.app"\n'}
    monkeypatch.setattr(foreground, "_lsappinfo", lambda *args: answers[args])
    opened = []

    def run(command, **kwargs):
        opened.append(command)
        return foreground.subprocess.CompletedProcess(command, 0)

    monkeypatch.setattr(foreground.subprocess, "run", run)
    assert MacForeground().bring_back(4242)
    assert opened == [["/usr/bin/open", "-a", "/System/Applications/Notes.app"]]


def test_an_app_that_has_quit_is_not_brought_back(monkeypatch):
    monkeypatch.setattr(foreground, "_lsappinfo", lambda *args: "")
    assert not MacForeground().bring_back(4242)


def test_the_name_of_an_app_is_read_from_launch_services(monkeypatch):
    answers = {("find", "pid=4242"): "ASN:0x0-0x1a01a:\n",
               ("info", "-only", "name", "ASN:0x0-0x1a01a:"): '"LSDisplayName"="Notes"\n'}
    monkeypatch.setattr(foreground, "_lsappinfo", lambda *args: answers[args])
    assert MacForeground().name(4242) == "Notes"


def test_an_app_that_has_quit_has_no_name(monkeypatch):
    monkeypatch.setattr(foreground, "_lsappinfo", lambda *args: "")
    assert MacForeground().name(4242) is None


# --- Windows: the app in front, read through user32 (R5) ---------------------------------------------------------
# A faked ctypes layer: these run on every OS. Not yet run against a real Windows desktop.


class User32:
    """user32's two calls as ctypes makes them: the foreground window, and the process that owns a window."""

    def __init__(self, window=0x1A2B, pids=None, fails=None):
        self.window, self.fails = window, fails
        self.pids = {0x1A2B: 4242} if pids is None else pids
        self.asked = []

    def GetForegroundWindow(self):  # noqa: N802 - user32's own name
        if self.fails:
            raise self.fails
        return self.window

    def GetWindowThreadProcessId(self, window, pid):  # noqa: N802
        self.asked.append(window)
        pid._obj.value = self.pids.get(window, 0)  # what byref() points at, written as the API does
        return 77  # the thread id, not used


def test_on_windows_the_front_app_is_the_process_of_the_foreground_window():
    from openskydive_bridge.foreground import WindowsFront

    user32 = User32()
    assert WindowsFront(user32).front() == 4242 and user32.asked == [0x1A2B]


@pytest.mark.parametrize("user32", [User32(window=0), User32(window=None), User32(pids={}), User32(fails=OSError(5)),
                                    User32(fails=ValueError("x"))], ids=["no-window", "null", "no-pid", "os", "value"])
def test_on_windows_no_foreground_window_or_a_failing_call_is_none(user32):
    from openskydive_bridge.foreground import WindowsFront

    assert WindowsFront(user32).front() is None


def test_the_reader_watch_and_click_uses_is_offered_on_macos_windows_and_linux_x11(monkeypatch):
    from openskydive_bridge.foreground import X11Front, front_reader

    monkeypatch.delenv("DISPLAY", raising=False)
    assert front_reader("win32", user32=User32())() == 4242
    assert front_reader("darwin").__self__.__class__ is MacForeground
    assert front_reader("linux") is None and front_reader("linux", user32=User32()) is None  # no X display
    reader = front_reader("linux", display=_x11(WM_CLIENT_MACHINE=None))
    assert reader() == 4242 and reader.__self__.__class__ is X11Front
    assert front_reader("freebsd") is None


def test_off_windows_the_windows_reader_imports_and_loads_nothing(monkeypatch):
    import ctypes

    from openskydive_bridge.foreground import front_reader

    monkeypatch.delattr(ctypes, "WinDLL", raising=False)  # as on macOS and Linux
    assert front_reader("win32") is None


def test_on_windows_nothing_is_brought_back_by_the_bridge(monkeypatch):
    monkeypatch.setattr(foreground.sys, "platform", "win32")
    assert desktop_foreground() is None  # only read for watch_and_click; the Authorizer's keys rule is unchanged


# --- Linux on X11: the app in front, read from the window manager's _NET_ACTIVE_WINDOW -----------------------------
# A faked X display: these run on every OS. Not yet run against a real X server.

ACTIVE = 0x3C00007


class FakeX:
    """``x11.Display``'s reads: the root window's and each window's properties, as the X server would give them."""

    root = 0x1E3

    def __init__(self, props=None, supported=True, fails=None):
        self.props = {
            (self.root, "_NET_ACTIVE_WINDOW"): [ACTIVE],
            (ACTIVE, "_NET_WM_PID"): [4242],
            (ACTIVE, "WM_CLIENT_MACHINE"): "desk",
        } if props is None else props
        if supported:
            self.props.setdefault((self.root, "_NET_SUPPORTED"), [self.atom("_NET_WM_PID"),
                                                                  self.atom("_NET_ACTIVE_WINDOW")])
        self.fails, self.closed = fails, False

    @staticmethod
    def atom(name):
        return {"_NET_ACTIVE_WINDOW": 330, "_NET_WM_PID": 331, "_NET_SUPPORTED": 332}.get(name, 0)

    def cardinals(self, window, name):
        if self.fails and name in self.fails:
            raise self.fails[name]
        found = self.props.get((window, name))
        return None if found is None or isinstance(found, str) else list(found)

    def text(self, window, name):
        if self.fails and name in self.fails:
            raise self.fails[name]
        found = self.props.get((window, name))
        return found if isinstance(found, str) else None

    def close(self):
        self.closed = True


def _x11(**changes):
    display = FakeX()
    for key, value in changes.items():
        window, name = (FakeX.root, key) if key.startswith("_NET_ACTIVE") else (ACTIVE, key)
        if value is None:
            display.props.pop((window, name), None)
        else:
            display.props[(window, name)] = value
    return display


def test_on_x11_the_front_app_is_the_process_of_the_active_window():
    from openskydive_bridge.foreground import X11Front

    assert X11Front(FakeX(), host="desk").front() == 4242
    assert X11Front(FakeX(), host="desk.example.org").front() == 4242  # the short name is compared
    assert X11Front(_x11(WM_CLIENT_MACHINE=None), host="desk").front() == 4242  # not set: this machine's


@pytest.mark.parametrize("display", [
    _x11(_NET_ACTIVE_WINDOW=None),  # nothing active, or the window manager does not say
    _x11(_NET_ACTIVE_WINDOW=[0]),
    _x11(_NET_ACTIVE_WINDOW=[]),
    _x11(_NET_WM_PID=None),  # the app does not set its pid
    _x11(_NET_WM_PID=[0]),
    _x11(_NET_WM_PID=[2 ** 32 - 1]),
    _x11(WM_CLIENT_MACHINE="other-host"),  # an app of another machine shown here: its pid is not one of ours
    FakeX(fails={"_NET_ACTIVE_WINDOW": OSError("refused")}),
    FakeX(fails={"_NET_WM_PID": OSError("the window closed")}),
    FakeX(fails={"WM_CLIENT_MACHINE": ValueError("x")}),
], ids=["no-active", "active-0", "active-empty", "no-pid", "pid-0", "pid-huge", "other-machine", "refused",
        "closed", "value"])
def test_on_x11_what_cannot_be_told_is_none_never_a_guess(display):
    from openskydive_bridge.foreground import X11Front

    assert X11Front(display, host="desk").front() is None


def test_on_x11_a_window_manager_that_does_not_name_the_active_window_offers_no_reader():
    from openskydive_bridge.foreground import front_reader

    display = FakeX(props={(FakeX.root, "_NET_SUPPORTED"): [331]})
    assert front_reader("linux", display=display) is None and display.closed
    display = FakeX(fails={"_NET_SUPPORTED": OSError("refused")})
    assert front_reader("linux", display=display) is None and display.closed


@pytest.mark.parametrize("env", [
    {"DISPLAY": ":0", "WAYLAND_DISPLAY": "wayland-0"},  # XWayland: X clients see only X clients
    {"DISPLAY": ":0", "XDG_SESSION_TYPE": "wayland"},
    {"DISPLAY": ":0", "XDG_SESSION_TYPE": "Wayland"},
    {},
    {"DISPLAY": ""},
], ids=["wayland-display", "session-type", "session-type-case", "no-display", "empty-display"])
def test_on_linux_only_an_x11_session_is_read(env):
    from openskydive_bridge import x11

    assert x11.session_problem(env) is not None


def test_an_x11_session_is_read():
    from openskydive_bridge import x11

    assert x11.session_problem({"DISPLAY": ":99", "XDG_SESSION_TYPE": "x11"}) is None


def test_on_wayland_no_x_display_is_opened(monkeypatch):
    from openskydive_bridge import x11

    monkeypatch.setenv("DISPLAY", ":0")
    monkeypatch.setenv("WAYLAND_DISPLAY", "wayland-0")
    opened = []
    monkeypatch.setattr(x11, "Display", lambda *a: opened.append(a))
    assert x11.open_display() is None and opened == []
