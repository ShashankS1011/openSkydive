"""x11.Display over a faked libX11: the property reads as XGetWindowProperty hands them back (format 32 as C longs,
8 as bytes), freeing what it returned, and an X error that the error handler counted. These run on every OS; not yet
run against a real X server."""

import ctypes

import pytest

from openskydive_bridge import x11

ROOT, WINDOW = 0x1E3, 0x3C00007
ATOMS = {b"_NET_ACTIVE_WINDOW": 330, b"_NET_WM_PID": 331, b"WM_CLIENT_MACHINE": 36, b"CARDINAL": 6, b"STRING": 31}


class FakeLib:
    """libX11's calls the Display makes, writing through byref() as Xlib does."""

    def __init__(self, props=None, refuse=(), opens=True):
        # (window, atom) -> (type atom, format, items)
        self.props = props if props is not None else {
            (ROOT, 330): (33, 32, [WINDOW]),
            (WINDOW, 331): (6, 32, [4242]),
            (WINDOW, 36): (31, 8, b"desk\0"),
        }
        self.refuse, self.opens = set(refuse), opens
        self.kept, self.freed, self.closed, self.handler = [], [], [], None

    def XInitThreads(self):  # noqa: N802 - libX11's own names
        return 1

    def XSetErrorHandler(self, handler):  # noqa: N802
        self.handler = handler
        return None

    def XOpenDisplay(self, name):  # noqa: N802
        return 0xD15 if self.opens else None

    def XDefaultRootWindow(self, display):  # noqa: N802
        return ROOT

    def XInternAtom(self, display, name, only_if_exists):  # noqa: N802
        assert only_if_exists == 1
        return ATOMS.get(name, 0)

    def XGetWindowProperty(self, display, window, atom, offset, length, delete, kind, actual, fmt, count,  # noqa: N802
                           after, data):
        if (window, atom) in self.refuse:
            self.handler(display, None)  # BadWindow: the server's error goes to the handler, the call returns
            return 0
        found = self.props.get((window, atom))
        if found is None:
            actual._obj.value = 0
            fmt._obj.value = 0
            count._obj.value = 0
            data._obj.value = None
            return 0
        kind_atom, form, items = found
        if form == 32:
            buffer = (ctypes.c_long * len(items))(*items)
        else:
            buffer = ctypes.create_string_buffer(bytes(items), len(items))
        self.kept.append(buffer)
        actual._obj.value, fmt._obj.value, count._obj.value = kind_atom, form, len(items)
        after._obj.value = 0
        data._obj.value = ctypes.addressof(buffer)
        return 0

    def XFree(self, data):  # noqa: N802
        self.freed.append(data.value)
        return 1

    def XCloseDisplay(self, display):  # noqa: N802
        self.closed.append(display)
        return 0


def test_properties_are_read_as_libx11_gives_them_and_freed():
    lib = FakeLib()
    display = x11.Display(lib)
    assert display.root == ROOT and lib.handler is x11._count_error
    assert display.cardinals(ROOT, "_NET_ACTIVE_WINDOW") == [WINDOW]
    assert display.cardinals(WINDOW, "_NET_WM_PID") == [4242]
    assert display.text(WINDOW, "WM_CLIENT_MACHINE") == "desk"
    assert len(lib.freed) == 3 and None not in lib.freed


def test_a_missing_property_or_atom_is_none_and_the_wrong_format_too():
    lib = FakeLib()
    display = x11.Display(lib)
    assert display.cardinals(ROOT, "_NET_WM_PID") is None  # the root has no pid
    assert display.cardinals(WINDOW, "_NOT_AN_ATOM") is None  # no such atom: no window has it
    assert display.text(WINDOW, "_NET_WM_PID") is None  # a number is not text
    assert display.cardinals(WINDOW, "WM_CLIENT_MACHINE") is None


def test_an_x_error_on_a_closed_window_raises_rather_than_ending_the_process():
    lib = FakeLib(refuse={(WINDOW, 331)})
    display = x11.Display(lib)
    with pytest.raises(x11.X11Error):
        display.cardinals(WINDOW, "_NET_WM_PID")
    assert display.cardinals(ROOT, "_NET_ACTIVE_WINDOW") == [WINDOW]  # the next read is not blamed for it


def test_no_display_raises_and_closing_twice_is_safe():
    with pytest.raises(x11.X11Error):
        x11.Display(FakeLib(opens=False))
    lib = FakeLib()
    display = x11.Display(lib)
    display.close()
    display.close()
    assert lib.closed == [0xD15]


def test_open_display_gives_none_where_the_library_or_display_is_missing(monkeypatch):
    monkeypatch.setenv("DISPLAY", ":99")
    monkeypatch.delenv("WAYLAND_DISPLAY", raising=False)
    monkeypatch.setenv("XDG_SESSION_TYPE", "x11")
    assert x11.open_display(FakeLib(opens=False)) is None
    assert isinstance(x11.open_display(FakeLib()), x11.Display)


class FakeLibWithExit(FakeLib):
    """libX11 1.7 and later: an exit handler per connection; a lost connection calls both handlers, then returns."""

    def __init__(self, **kw):
        super().__init__(**kw)
        self.io_handler = self.exit_handler = None
        self.dead = False

    def XSetIOErrorHandler(self, handler):  # noqa: N802
        self.io_handler = handler

    def XSetIOExitHandler(self, display, handler, data):  # noqa: N802
        self.exit_handler = handler

    def XGetWindowProperty(self, display, *args):  # noqa: N802
        if self.dead:
            self.io_handler(display)
            self.exit_handler(display, None)
            return 1  # BadRequest-ish: whatever it returns, the connection is gone
        return super().XGetWindowProperty(display, *args)


def test_a_lost_x_server_raises_on_every_read_and_does_not_end_the_process():
    lib = FakeLibWithExit()
    display = x11.Display(lib)
    assert lib.io_handler is x11._lost_connection and lib.exit_handler is x11._stay
    assert display.cardinals(ROOT, "_NET_ACTIVE_WINDOW") == [WINDOW]
    lib.dead = True
    with pytest.raises(x11.X11Error):
        display.cardinals(ROOT, "_NET_ACTIVE_WINDOW")
    lib.dead = False  # even were the fake to answer again, the connection stays lost
    with pytest.raises(x11.X11Error):
        display.cardinals(ROOT, "_NET_ACTIVE_WINDOW")
    display.close()
    assert lib.closed == []  # Xlib cannot close a lost connection cleanly
    x11._lost.discard(0xD15)
