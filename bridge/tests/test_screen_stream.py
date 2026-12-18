"""The screen stream's reader, against a stand-in helper with synthetic frames (and the real helper when it is built)."""

import os
import plistlib
import shutil
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

from openskydive_bridge import screen_stream as ss

pytestmark = pytest.mark.skipif(sys.platform == "win32", reason="POSIX shared memory")
STAND_IN = Path(__file__).with_name("screen_stream_stand_in.py")


@pytest.fixture
def helper(tmp_path):
    """An executable that runs the stand-in with this interpreter."""
    path = tmp_path / "stand-in"
    path.write_text(f'#!/bin/sh\nexec "{sys.executable}" "{STAND_IN}" "$@"\n')
    path.chmod(0o755)
    return path


def stream(helper, *extra, region=(100.0, 200.0, 4.0, 2.0), size=(8, 4), window_id=None, fps=200, **kw):
    return ss.ScreenStream(region=region, window_id=window_id, fps=fps, helper=helper, synthetic=size,
                           extra_args=list(extra), **kw)


# -- where it is offered --------------------------------------------------------------


def test_offered_on_macos_only(tmp_path):
    assert ss.offered("linux") == "the screen stream is offered on macOS only"
    assert ss.offered("win32") == "the screen stream is offered on macOS only"
    missing = tmp_path / "nothing"
    assert "not built" in ss.offered("darwin", missing) and "scripts/build-screen-stream.sh" in ss.offered("darwin", missing)


def test_a_capture_without_a_helper_does_not_start(tmp_path, monkeypatch):
    monkeypatch.setenv(ss.ENV, str(tmp_path / "nothing"))
    with pytest.raises(ss.ScreenStreamUnavailable):
        ss.ScreenStream(region=(0, 0, 10, 10)).start()
    with pytest.raises(ss.ScreenStreamUnavailable):
        ss.list_windows()


def test_it_wants_a_region_or_a_window():
    with pytest.raises(ValueError):
        ss.ScreenStream()


# -- frames ---------------------------------------------------------------------------


def test_latest_and_wait_newer(helper):
    with stream(helper) as s:
        assert (s.width, s.height, s.region, s.scale, s.mode) == (8, 4, (100.0, 200.0, 4.0, 2.0), (2.0, 2.0), "region")
        first = s.wait_newer(0, timeout=5)
        assert first is not None and first.seq >= 1
        assert len(first.pixels) == 8 * 4 * 4
        newer = s.wait_newer(first.seq, timeout=5)
        assert newer.seq > first.seq
        assert newer.bgr(7, 3) == (newer.seq & 0xFF, (newer.seq >> 8) & 0xFF, 0x7F)
        assert newer.arrival_ns <= newer.publish_ns <= newer.read_ns
        assert 0 <= newer.age_ms() < 5000
        assert s.latest().seq >= newer.seq
        assert newer.window is None


def test_a_still_screen_brings_no_newer_frame(helper):
    with stream(helper, "--frames", "2") as s:
        last = s.wait_newer(1, timeout=5)
        assert last.seq == 2
        started = time.monotonic()
        assert s.wait_newer(2, timeout=0.3) is None
        assert time.monotonic() - started >= 0.29
        assert s.latest().seq == 2  # the newest frame is still the one on screen


def test_the_frame_as_an_image(helper):
    pytest.importorskip("PIL")
    with stream(helper) as s:
        frame = s.wait_newer(0, timeout=5)
        image = frame.image()
        assert image.size == (8, 4) and image.mode == "RGB"
        assert image.getpixel((0, 0)) == (0x7F, (frame.seq >> 8) & 0xFF, frame.seq & 0xFF)


def test_the_frame_as_an_array(helper):
    pytest.importorskip("numpy")
    with stream(helper) as s:
        frame = s.wait_newer(0, timeout=5)
        assert frame.array().shape == (4, 8, 4)
        assert tuple(frame.array()[2, 5, :3]) == frame.bgr(5, 2)


# -- failures -------------------------------------------------------------------------


def test_no_screen_recording(helper):
    with pytest.raises(ss.ScreenRecordingPermission, match="Grant Screen Recording") as raised:
        stream(helper, "--fail", "permission").start()
    assert isinstance(raised.value, PermissionError) and "exit 3" in str(raised.value)


def test_a_refused_region(helper):
    with pytest.raises(ss.ScreenStreamError, match="not inside any display") as raised:
        stream(helper, "--fail", "usage").start()
    assert not isinstance(raised.value, ss.ScreenRecordingPermission)


def test_a_helper_that_never_starts_is_stopped(helper):
    s = stream(helper, "--silent", start_timeout=0.5)
    with pytest.raises(ss.ScreenStreamError, match="did not start within 0.5 s"):
        s.start()
    assert s.pid is None and not s.alive


def test_a_helper_that_exits_mid_stream(helper):
    with stream(helper, "--exit-after", "3") as s:
        with pytest.raises(ss.ScreenStreamError, match="display was disconnected"):
            seq = 0
            for _ in range(50):
                frame = s.wait_newer(seq, timeout=2)
                seq = frame.seq if frame else seq
        with pytest.raises(ss.ScreenStreamError, match="display was disconnected"):
            s.wait_newer(seq, timeout=1)  # the same reason again, not a hang


def test_close_ends_the_helper_and_reads_after_it_say_so(helper):
    s = stream(helper).start()
    proc = s._proc
    s.wait_newer(0, timeout=5)
    s.close()
    s.close()
    assert proc.returncode is not None and not s.alive
    with pytest.raises(ss.ScreenStreamError, match="closed"):
        s.latest()
    with pytest.raises(ss.ScreenStreamError, match="closed"):
        s.wait_newer(0, timeout=0.1)


def test_close_from_another_thread_ends_a_wait(helper):
    s = stream(helper, "--frames", "1").start()
    s.wait_newer(0, timeout=5)
    got = []

    def wait():
        try:
            s.wait_newer(1, timeout=None)
        except ss.ScreenStreamError as error:
            got.append(error)

    waiter = threading.Thread(target=wait)
    waiter.start()
    time.sleep(0.1)
    s.close()
    waiter.join(timeout=2)
    assert not waiter.is_alive() and got and "closed" in str(got[0])


# -- the tracked window and coordinates -------------------------------------------------


def test_frames_carry_the_tracked_window_and_map_to_its_picture(helper):
    with stream(helper, "--window-script", "90,180,400,300,1", window_id=42) as s:
        assert s.window_id == 42
        assert s.start_window == ss.Window(90, 180, 400, 300, ss.WINDOW_ON_SCREEN)
        frame = s.wait_newer(0, timeout=5)
        assert frame.window.origin == (90, 180)
        # Frame pixel (2, 1) at scale 2 is screen point (101, 200.5): window picture (11, 20.5) at 1x.
        assert frame.to_screen(2, 1) == (101.0, 200.5)
        assert frame.to_window_picture(2, 1) == (11.0, 20.5)
        assert frame.to_window_picture(2, 1, picture_scale=0.5) == (5.5, 10.25)
        assert frame.from_window_picture(11.0, 20.5) == (2.0, 1.0)
        assert frame.from_window_picture(5.5, 10.25, picture_scale=0.5) == (2.0, 1.0)
        assert s.window_change() is None


@pytest.mark.parametrize("later, reason", [
    ("120,180,400,300,1", "the window moved from (90, 180) to (120, 180)"),
    ("90,180,500,300,1", "the window changed size from 400x300 to 500x300 points"),
    ("90,180,400,300,2", "the window is not on screen"),
    ("0,0,0,0,3", "the window was closed"),
])
def test_a_window_that_moves_changes_size_or_goes(helper, later, reason):
    with stream(helper, "--window-script", f"90,180,400,300,1;90,180,400,300,1;{later}", window_id=7) as s:
        seq = 0
        while seq < 3:
            seq = s.wait_newer(seq, timeout=5).seq
        assert s.window_change().startswith(reason)
        frame = s.latest()
        assert ss.window_change(s.start_window, frame.window).startswith(reason)


def test_a_frame_of_a_closed_or_untracked_window_does_not_map(helper):
    with stream(helper) as s:
        with pytest.raises(ValueError, match="no tracked window"):
            s.wait_newer(0, timeout=5).to_window_picture(1, 1)
    with stream(helper, "--window-script", "0,0,0,0,3", window_id=7) as s:
        with pytest.raises(ValueError):
            s.wait_newer(0, timeout=5).to_window_picture(1, 1)


def test_a_window_stream_maps_without_the_window_place():
    frame = ss.Frame(b"", 800, 600, 1, 0, 0, 0, 0, (300.0, 50.0, 400.0, 300.0), (2.0, 2.0), "window",
                     ss.Window(310, 60, 400, 300, ss.WINDOW_ON_SCREEN))
    assert frame.to_window_picture(200, 100) == (100.0, 50.0)
    assert frame.from_window_picture(100, 50) == (200.0, 100.0)
    assert frame.to_window_picture(200, 100, picture_scale=0.75) == (75.0, 37.5)


def test_coordinate_rules():
    region, scale = (1000.0, 100.0, 200.0, 100.0), (2.0, 2.0)
    assert ss.pixel_to_point(0, 0, region, scale) == (1000.0, 100.0)
    assert ss.pixel_to_point(399.5, 199.5, region, scale) == (1199.75, 199.75)
    for px, py in [(0, 0), (13.25, 7.5), (399.5, 199.5)]:
        assert ss.point_to_pixel(*ss.pixel_to_point(px, py, region, scale), region, scale) == (px, py)
    assert ss.point_to_window_picture(1050, 130, (1000, 100)) == (50, 30)
    assert ss.window_picture_to_point(50, 30, (1000, 100)) == (1050, 130)
    assert ss.point_to_window_picture(1050, 130, (1000, 100), 0.5) == (25, 15)
    assert ss.window_picture_to_point(25, 15, (1000, 100), 0.5) == (1050, 130)
    # A 1440x900 pt window whose picture (without rulers) came 1080x675 px.
    assert ss.picture_scale((1080, 675), (1440, 900)) == 0.75


def test_find_window():
    windows = [
        {"id": 1, "app": "Google Chrome", "title": "", "layer": 0, "x": 0, "y": 0, "width": 800, "height": 600},
        {"id": 2, "app": "Google Chrome", "title": "", "layer": 0, "x": 10, "y": 10, "width": 1000, "height": 700},
        {"id": 3, "app": "Google Chrome", "title": "", "layer": 25, "x": 0, "y": 0, "width": 800, "height": 600},
        {"id": 4, "app": "Notes", "title": "Notes", "layer": 0, "x": 0, "y": 0, "width": 800, "height": 600},
    ]
    assert ss.find_window(windows, "google chrome", size=(800, 600))["id"] == 1
    assert ss.find_window(windows, "Notes", title="Notes")["id"] == 4
    assert ss.find_window(windows, "Google Chrome") == "2 windows of Google Chrome match"
    assert ss.find_window(windows, "Safari") == "no on-screen window of Safari matches"


# -- the real helper, when built (macOS) --------------------------------------------------


def test_the_helper_publishes_the_app_in_front_and_a_stalled_one_is_not_believed(helper):
    from openskydive_bridge.area_stream import WindowStream

    with stream(helper, "--front-pid", "77", front_own="dev.own") as s:
        s.wait_newer(0, timeout=5)
        latest = s.front()
        assert latest.pid == 77 and not latest.own and 0 <= (ss.now_ns() - latest.ns) / 1e9 < 1
        assert WindowStream(s, (8, 4)).front() == (True, 77)
    with stream(helper, "--front-pid", "77", "--front-is-own", front_own="dev.own") as s:
        s.wait_newer(0, timeout=5)
        assert s.front().own and WindowStream(s, (8, 4)).front() == (True, None)
    with stream(helper, "--front-pid", "77", "--front-once", front_own="dev.own") as s:
        s.wait_newer(0, timeout=5)
        time.sleep(0.2)
        assert WindowStream(s, (8, 4)).front() == (False, None)  # read once, long ago: the system is asked
    with stream(helper) as s:
        s.wait_newer(0, timeout=5)
        assert s.front() is None  # not asked to publish it


@pytest.mark.skipif(os.environ.get("OSD_LIVE_FRONT_SWITCH") != "1" or ss.offered() is not None,
                    reason="switches the app in front on this desktop: OSD_LIVE_FRONT_SWITCH=1, macOS helper built")
def test_the_real_helper_follows_an_app_switch_within_the_gap():
    """Bring other apps to the front (``open -a``) while the helper runs, under load if OSD_LIVE_FRONT_LOAD=1:
    once lsappinfo names the new app, the helper's answer that WindowStream would use names it too, and every
    answer read is younger than FRONT_GAP. Prints the measured lag and stamp ages."""
    import statistics
    import subprocess

    from openskydive_bridge.area_stream import FRONT_GAP, WindowStream
    from openskydive_bridge.foreground import OWN_BUNDLE_ID, MacForeground

    load = []
    if os.environ.get("OSD_LIVE_FRONT_LOAD") == "1":
        load = [subprocess.Popen([sys.executable, "-c", "while True: pass"]) for _ in range(os.cpu_count() or 4)]
    apps = os.environ.get("OSD_LIVE_FRONT_APPS", "TextEdit,Finder").split(",")
    lags, ages = [], []
    try:
        with ss.ScreenStream(region=(10, 20, 32, 16), synthetic=(64, 32), fps=60, front_own=OWN_BUNDLE_ID) as s:
            s.wait_newer(0, timeout=5)
            source = WindowStream(s, (64, 32))
            system = MacForeground()
            for app in apps * 3:
                before = system.front()
                subprocess.run(["open", "-a", app], check=True)
                end = time.monotonic() + 5
                while (truth := system.front()) in (before, None) and time.monotonic() < end:
                    pass
                if truth in (before, None):
                    continue  # already in front: no switch to follow
                seen = time.monotonic()
                while source.front() != (True, truth):
                    assert time.monotonic() < seen + FRONT_GAP, f"helper still names another app after {FRONT_GAP}s"
                    time.sleep(0.001)
                lags.append(time.monotonic() - seen)
                for _ in range(200):
                    latest = s.front()
                    ages.append((ss.now_ns() - latest.ns) / 1e9)
                    time.sleep(0.002)
    finally:
        for p in load:
            p.kill()
    assert len(lags) >= 3, "too few app switches seen"
    print(f"lag after lsappinfo: max {max(lags) * 1000:.1f} ms; stamp age p50 "
          f"{statistics.median(ages) * 1000:.1f} max {max(ages) * 1000:.1f} ms ({len(ages)} reads, load={bool(load)})")
    assert max(ages) < FRONT_GAP


@pytest.mark.skipif(ss.offered() is not None or sys.platform != "darwin", reason="the macOS helper is not built here")
def test_the_real_helpers_front_app_is_the_one_launch_services_gives():
    """The helper's NSWorkspace answer against foreground.MacForeground (lsappinfo) on this Mac, the desktop as it is."""
    from openskydive_bridge.foreground import OWN_BUNDLE_ID, MacForeground

    with ss.ScreenStream(region=(10, 20, 32, 16), synthetic=(64, 32), fps=60, front_own=OWN_BUNDLE_ID) as s:
        s.wait_newer(0, timeout=5)
        time.sleep(0.1)
        latest = s.front()
        helper = None if latest.own or latest.pid <= 0 else latest.pid
        assert helper == MacForeground().front()


@pytest.mark.skipif(ss.offered() is not None, reason="the macOS helper is not built here")
def test_the_real_helper_with_synthetic_frames():
    """The Swift helper's own synthetic source: its layout and pipe as this reader reads them (no Screen Recording)."""
    with ss.ScreenStream(region=(10, 20, 32, 16), synthetic=(64, 32), fps=120) as s:
        assert (s.width, s.height, s.region, s.scale) == (64, 32, (10.0, 20.0, 32.0, 16.0), (2.0, 2.0))
        frame = s.wait_newer(0, timeout=5)
        newer = s.wait_newer(frame.seq, timeout=5)
        assert newer.seq > frame.seq and newer.bgr(63, 31) == (newer.seq & 0xFF,) * 3
        assert s.confirmed().seq >= newer.seq and s.confirmed().idle_count == 0
    assert ss.list_displays() and isinstance(ss.list_windows(), list)


# -- confirmations: complete and idle callbacks --------------------------------------------


def test_idle_callbacks_confirm_the_last_frame_is_still_current(helper):
    with stream(helper, "--idle-after", "2") as s:
        last = s.wait_newer(1, timeout=5)
        assert last.seq == 2
        assert s.wait_newer(2, timeout=0.2) is None  # idle callbacks bring no frame
        first = s.confirmed()
        time.sleep(0.1)
        later = s.confirmed()
        assert first.seq == later.seq == last.seq
        assert later.ns > first.ns >= last.arrival_ns and later.idle_count > first.idle_count > 0
        assert 0 <= later.age_ms() < 1000


def test_after_a_callback_whose_frame_was_not_published_idle_callbacks_vouch_for_nothing(helper):
    """Review: a frame received but not published (no pixels, another status), then idle callbacks: those are idle
    relative to the unpublished frame, so they must not confirm the last published one."""
    from openskydive_bridge.area_stream import WindowStream

    with stream(helper, "--idle-after", "2", "--unpublished-before-idle") as s:
        last = s.wait_newer(1, timeout=5)
        source = WindowStream(s, (8, 4))
        shot = source.next(1, 5)
        assert last.seq == shot.seq == 2
        time.sleep(0.1)
        latest = s.confirmed()
        assert latest.seq == 0 and latest.idle_count > 0  # idle callbacks came, vouching for nothing
        assert source.again(2) is None


def test_complete_frames_confirm_themselves(helper):
    with stream(helper) as s:
        frame = s.wait_newer(0, timeout=5)
        confirmed = s.confirmed()
        assert confirmed.seq >= frame.seq and confirmed.idle_count == 0 and confirmed.ns >= frame.arrival_ns


def test_no_confirmation_before_the_first_callback(helper):
    with stream(helper, "--no-frames") as s:
        time.sleep(0.1)
        assert s.confirmed() is None and s.latest() is None


# -- where the helper is found ---------------------------------------------------------------


def test_the_installed_app_runs_its_own_helper(tmp_path, monkeypatch):
    module = tmp_path / "openSkydive.app" / "Contents" / "Resources" / "bridge" / "openskydive_bridge" / "screen_stream.py"
    module.parent.mkdir(parents=True)
    module.touch()
    expected = (tmp_path / "openSkydive.app" / "Contents" / "Helpers" / ss.APP / "Contents" / "MacOS" / ss.EXE).resolve()
    assert ss.bundled_helper(module) == expected
    checkout = tmp_path / "checkout" / "bridge" / "openskydive_bridge" / "screen_stream.py"
    checkout.parent.mkdir(parents=True)
    checkout.touch()
    assert ss.bundled_helper(checkout) is None


def test_the_setting_comes_first_then_the_apps_copy_then_the_checkout(tmp_path, monkeypatch):
    monkeypatch.setenv(ss.ENV, str(tmp_path / "mine"))
    assert ss.helper_path() == tmp_path / "mine"
    monkeypatch.delenv(ss.ENV)
    monkeypatch.setattr(ss, "bundled_helper", lambda: tmp_path / "app-helper")
    assert ss.helper_path() == ss.support_helper()
    assert ss.support_helper().parts[-6:-3] == ("Application Support", "openSkydive", ss.APP)
    monkeypatch.setattr(ss, "bundled_helper", lambda: None)
    assert ss.helper_path() == ss.DEFAULT_HELPER


def _bundle(root, body=b"v1"):
    exe = root / ss.APP / "Contents" / "MacOS" / ss.EXE
    exe.parent.mkdir(parents=True, exist_ok=True)
    exe.write_bytes(b"#!/bin/sh\n" + body + b"\n")
    exe.chmod(0o755)
    (root / ss.APP / "Contents" / "Info.plist").write_bytes(body)
    return exe


def _copy(src, dst):
    shutil.copytree(src, dst, symlinks=True)


def _install(source, target, *, running=False, verify=None, copy=_copy):
    return ss.install_helper(source, target, running=lambda _: running, verify=verify or (lambda _: None), copy=copy)


def _left_over(target):
    return sorted(p.name for p in target.parents[3].iterdir())


def test_the_app_copies_its_helper_out_once_and_again_when_it_changes(tmp_path):
    source = _bundle(tmp_path / "app")
    target = ss.support_helper(tmp_path / "support")
    checked = []
    ok = lambda bundle: checked.append(bundle) or None  # noqa: E731
    assert _install(source, target, verify=ok) is None
    assert target.read_bytes() == source.read_bytes() and os.access(target, os.X_OK) and len(checked) == 1
    assert _install(source, target, verify=ok) is None
    assert len(checked) == 1  # the same bytes: nothing copied
    _bundle(tmp_path / "app", b"v2")  # an app update
    assert _install(source, target, verify=ok) is None
    assert target.read_bytes().endswith(b"v2\n") and len(checked) == 2
    assert _left_over(target) == [ss.APP]  # no temporary or old folder left


def test_a_link_to_another_target_is_a_difference(tmp_path):
    source = _bundle(tmp_path / "app")
    target = ss.support_helper(tmp_path / "support")
    (source.parents[1] / "Link").symlink_to("MacOS")
    _install(source, target)
    assert ss._same_tree(source.parents[2], target.parents[2])
    (source.parents[1] / "Link").unlink()
    (source.parents[1] / "Link").symlink_to("Info.plist")
    assert not ss._same_tree(source.parents[2], target.parents[2])
    assert _install(source, target) is None
    assert os.readlink(target.parents[1] / "Link") == "Info.plist"


def test_a_running_helper_is_not_replaced_but_still_checked(tmp_path):
    source = _bundle(tmp_path / "app")
    target = ss.support_helper(tmp_path / "support")
    _install(source, target)
    _bundle(tmp_path / "app", b"v2")
    assert _install(source, target, running=True) is None
    assert target.read_bytes().endswith(b"v1\n")
    why = _install(source, target, running=True, verify=lambda _: "not signed as it should be")
    assert why.endswith("cannot be used: not signed as it should be")


def test_a_copy_that_does_not_verify_is_not_used(tmp_path):
    source = _bundle(tmp_path / "app")
    target = ss.support_helper(tmp_path / "support")
    why = _install(source, target, verify=lambda _: "its signature does not verify")
    assert "cannot be used: its signature does not verify" in why
    assert not target.exists() and _left_over(target) == []


def test_an_old_copy_stays_when_the_new_one_does_not_verify(tmp_path):
    source = _bundle(tmp_path / "app")
    target = ss.support_helper(tmp_path / "support")
    _install(source, target)
    _bundle(tmp_path / "app", b"v2")
    assert "cannot be used" in _install(source, target, verify=lambda _: "bad")
    assert target.read_bytes().endswith(b"v1\n") and _left_over(target) == [ss.APP]


def test_a_failed_copy_leaves_nothing_behind(tmp_path):
    source = _bundle(tmp_path / "app")
    target = ss.support_helper(tmp_path / "support")

    def half_copy(src, dst):
        _copy(src, dst)
        raise subprocess.TimeoutExpired("ditto", 30)

    assert "could not copy" in _install(source, target, copy=half_copy)
    assert _left_over(target) == []


def test_two_starts_copying_at_once_both_end_with_the_helper(tmp_path):
    source = _bundle(tmp_path / "app")
    target = ss.support_helper(tmp_path / "support")

    def other_start_wins(src, dst):
        _copy(src, dst)
        _copy(src, target.parents[2])  # another start put the same copy in place meanwhile

    assert _install(source, target, copy=other_start_wins) is None
    assert target.read_bytes() == source.read_bytes() and _left_over(target) == [ss.APP]


def test_running_means_this_executable_not_a_command_line_that_names_it(tmp_path):
    exe = _bundle(tmp_path / "app")
    link = tmp_path / "link"
    link.symlink_to(exe)
    assert ss._running(exe, paths=lambda: ["/bin/zsh", str(exe)])
    assert ss._running(exe, paths=lambda: [str(link)])  # the same file by another path
    assert not ss._running(exe, paths=lambda: ["/usr/bin/tail", str(exe) + "2", str(exe.parent)])


@pytest.mark.skipif(sys.platform != "darwin", reason="the process list is read through macOS libproc")
def test_the_process_list_has_this_python():
    assert os.path.realpath(sys.executable) in {os.path.realpath(p) for p in ss._process_paths()}


@pytest.mark.skipif(sys.platform != "darwin", reason="codesign and ditto are macOS only")
def test_only_the_exact_identifier_verifies(tmp_path):
    def signed(root, identifier):
        exe = _bundle(root)
        shutil.copy("/usr/bin/true", exe)  # a Mach-O program, so the signature sits in the executable
        plistlib.dump({"CFBundleExecutable": ss.EXE, "CFBundleIdentifier": identifier},
                      (exe.parents[1] / "Info.plist").open("wb"))
        subprocess.run(["codesign", "--force", "-s", "-", "-i", identifier, str(exe.parents[2])],
                       check=True, capture_output=True)
        return exe.parents[2]

    assert ss._verify(signed(tmp_path / "a", ss.IDENTIFIER)) is None
    assert "does not verify" in ss._verify(signed(tmp_path / "b", ss.IDENTIFIER + "2"))
    assert "does not verify" in ss._verify(signed(tmp_path / "c", ss.IDENTIFIER[:-1]))
    source = tmp_path / "a" / ss.APP / "Contents" / "MacOS" / ss.EXE
    target = ss.support_helper(tmp_path / "support")
    assert ss.install_helper(source, target, running=lambda _: False) is None  # real ditto and codesign
    assert ss._verify(target.parents[2]) is None and _left_over(target) == [ss.APP]


def test_offered_in_the_app_copies_the_helper_first(tmp_path, monkeypatch):
    source = tmp_path / "bundled"
    source.write_text("x")
    source.chmod(0o755)
    calls = []
    monkeypatch.delenv(ss.ENV, raising=False)
    monkeypatch.setattr(ss, "bundled_helper", lambda: source)
    monkeypatch.setattr(ss, "install_helper", lambda s, t: calls.append((s, t)) or "could not copy (stand-in)")
    assert ss.offered("darwin") == "could not copy (stand-in)"
    assert calls == [(source, ss.support_helper())]
