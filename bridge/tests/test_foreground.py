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


def test_the_reader_watch_and_click_uses_is_offered_on_macos_and_windows_only():
    from openskydive_bridge.foreground import front_reader

    assert front_reader("win32", user32=User32())() == 4242
    assert front_reader("darwin").__self__.__class__ is MacForeground
    assert front_reader("linux") is None and front_reader("linux", user32=User32()) is None


def test_off_windows_the_windows_reader_imports_and_loads_nothing(monkeypatch):
    import ctypes

    from openskydive_bridge.foreground import front_reader

    monkeypatch.delattr(ctypes, "WinDLL", raising=False)  # as on macOS and Linux
    assert front_reader("win32") is None


def test_on_windows_nothing_is_brought_back_by_the_bridge(monkeypatch):
    monkeypatch.setattr(foreground.sys, "platform", "win32")
    assert desktop_foreground() is None  # only read for watch_and_click; the Authorizer's keys rule is unchanged
