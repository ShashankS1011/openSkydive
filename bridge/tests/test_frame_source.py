"""frame_source: which opener this machine has; where there is none, the area mode reads the driver."""

from openskydive_bridge import frame_source, screen_stream
from openskydive_bridge.area_stream import open_window_stream


def test_no_frame_source_off_macos_yet():
    for system in ("linux", "win32"):
        found, why = frame_source.opener(system)
        assert found is None and system in why


def test_on_macos_the_screen_stream_where_its_helper_is_else_why_not(monkeypatch):
    monkeypatch.setattr(screen_stream, "offered", lambda *args, **kwargs: None)
    assert frame_source.opener("darwin") == (open_window_stream, "screen stream")
    monkeypatch.setattr(screen_stream, "offered", lambda *args, **kwargs: "the helper is not built")
    assert frame_source.opener("darwin") == (None, "the helper is not built")
