"""Windows and Linux (X11) stand-ins for the macOS-only pieces of run_demo.py and of qa/live's calculator control.

run_demo.py calls install() at import on any platform but macOS; on macOS this file is not imported and nothing changes.
What it replaces, and with what:

  browser          Windows: Microsoft Edge (Chrome is not installed there); Linux: DEMO_BROWSER, else google-chrome or
                   chromium on PATH. Same flags as on macOS (--app, a throwaway --user-data-dir, the window size); on
                   Linux also --force-renderer-accessibility and ACCESSIBILITY_ENABLED=1 (without them the driver gets
                   no tree of the window), and, with DEMO_BROWSER_NO_SANDBOX=1, --no-sandbox (Ubuntu 24.04 blocks
                   Chromium's sandbox for an unprivileged user; the pages are local and offline). The task text names
                   the browser that is used.
  desk checks      the browser's windows instead of `pgrep Google Chrome`; processes from `ps` (Linux, this user only)
                   or CIM (Windows); idle time from XScreenSaver (Linux) or GetLastInputInfo (Windows).
  front app        the active window's class (xprop) or process (Windows), recorded only: nothing is brought back.
  system load      os.getloadavg (Linux) or the CPU counters (Windows), plus whether a CI job (runner.worker) runs.
  driver tree      the page's window found by its title among all apps (the app is not called "Google Chrome").
  calc control     Linux: gnome-calculator, moved to the screen origin (the driver reads a GTK4 window's tree only
                   there), its display is the entry's Value; Windows: Calculator, its display is "Display is N".
                   The task text is qa/live's, unchanged.
  local model      OPENSKYDIVE_LOCATE_BACKEND=torch instead of mlx (jiuwen+local only).

The model key: on these machines the bridge's key is a per-session token and the proxy's upstream is a tunnel to
key_relay.py on the Mac (DEMO_PROXY_TEST_UPSTREAM); see README "On Windows and Linux".
"""
from __future__ import annotations

import ctypes
import json
import os
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path

WINDOWS = sys.platform == "win32"
EDGE = [Path(os.environ.get(v, "")) / "Microsoft/Edge/Application/msedge.exe" for v in ("ProgramFiles(x86)", "ProgramFiles")]


# ---------------------------------------------------------------- browser

def browser() -> tuple[str, str]:
    """(path, name used in the task text). An empty path when none is found (preflight then says so)."""
    given = os.environ.get("DEMO_BROWSER")
    if WINDOWS:
        path = given or next((str(p) for p in EDGE if p.is_file()), "")
        return path, "Microsoft Edge" if "msedge" in path.lower() or not path else "Google Chrome"
    path = given or shutil.which("google-chrome") or shutil.which("chromium") or shutil.which("chromium-browser") or ""
    return path, "Google Chrome" if "chrom" in path.lower() or not path else "Chromium"


def browser_flags() -> list[str]:
    if WINDOWS:
        return []
    # --password-store=basic: with a session D-Bus but no keyring, Chromium otherwise waits on it and never loads the
    # page; --disable-infobars: no "Chrome for Testing" bar over the page (the macOS window has none).
    flags = ["--force-renderer-accessibility", "--password-store=basic", "--disable-infobars"]
    if os.environ.get("DEMO_BROWSER_NO_SANDBOX") == "1":
        flags += ["--no-sandbox", "--test-type"]  # --test-type: no "unsupported command-line flag" bar either
    return flags


def browser_env() -> dict:
    """Linux: Chromium joins the AT-SPI bus only when told to (without it the driver gets no tree of the window)."""
    return os.environ.copy() if WINDOWS else {**os.environ, "ACCESSIBILITY_ENABLED": "1"}


def make_open_chrome(m):
    def open_chrome(url: str, scratch: str, tag: str):
        profile = Path(scratch) / f"chrome-{tag}"
        shutil.rmtree(profile, ignore_errors=True)
        (profile / "Default").mkdir(parents=True)
        (profile / "Default" / "Preferences").write_text(json.dumps({"translate": {"enabled": False}}))
        return subprocess.Popen([m.CHROME, f"--user-data-dir={profile}", f"--app={url}", "--window-position=80,40",
                                 f"--window-size={m.WINDOW[0]},{m.WINDOW[1]}", "--no-first-run", "--no-default-browser-check",
                                 "--disable-features=Translate,TranslateUI", "--lang=zh-CN", *browser_flags()],
                                env=browser_env(), stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL), profile
    return open_chrome


# ---------------------------------------------------------------- processes

def _ps_windows() -> list[tuple[int, int, str, str]]:
    """(pid, ppid, normalized command line, image name) of every process, through CIM."""
    ps = ("Get-CimInstance Win32_Process | ForEach-Object { "
          "'{0}`t{1}`t{2}`t{3}' -f $_.ProcessId, $_.ParentProcessId, $_.Name, ($_.CommandLine -replace \"`r|`n\", ' ') }")
    r = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", ps], capture_output=True, text=True,
                       encoding="utf-8", errors="replace")
    out = []
    for line in r.stdout.splitlines():
        parts = line.split("\t", 3)
        if len(parts) == 4 and parts[0].isdigit() and parts[1].isdigit():
            out.append((int(parts[0]), int(parts[1]), normalize_windows_command(parts[3] or parts[2]), parts[2]))
    return out


def normalize_windows_command(cmd: str) -> str:
    """A Windows command line in the shape run_demo.desk_user reads: forward slashes, the program unquoted, without
    .exe, and starting with '/' when it is an absolute path ("C:\\x\\python.exe" a -> "/C:/x/python a")."""
    cmd = cmd.strip()
    if cmd.startswith('"'):
        end = cmd.find('"', 1)
        prog, rest = (cmd[1:end], cmd[end + 1:]) if end > 0 else (cmd[1:], "")
    else:
        prog, _, rest = cmd.partition(" ")
        rest = " " + rest if rest else ""
    prog = prog.replace("\\", "/")
    if prog.lower().endswith(".exe"):
        prog = prog[:-4]
    if re.match(r"^[A-Za-z]:/", prog):
        prog = "/" + prog
    return prog + rest.replace("\\", "/")


def _ps_linux() -> list[tuple[int, int, str]]:
    r = subprocess.run(["ps", "-u", str(os.getuid()), "-ww", "-o", "pid=,ppid=,args="], capture_output=True, text=True)
    out = []
    for line in r.stdout.splitlines():
        parts = line.strip().split(None, 2)
        if len(parts) == 3 and parts[0].isdigit() and parts[1].isdigit():
            out.append((int(parts[0]), int(parts[1]), parts[2]))
    return out


def make_busy_processes(m):
    def busy_processes() -> list[str]:
        table = [t[:3] for t in _ps_windows()] if WINDOWS else _ps_linux()
        return m.busy_in(table, os.getpid())
    return busy_processes


def make_chrome_running(m):
    def chrome_running() -> bool:
        """A window of the browser the suite uses is open (a background Edge without windows does not count)."""
        if WINDOWS:
            r = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command",
                                "@(Get-Process msedge,chrome -EA SilentlyContinue | Where-Object MainWindowHandle -ne 0).Count"],
                               capture_output=True, text=True)
            return (r.stdout.strip() or "0") != "0"
        exe = os.path.basename(m.CHROME) or "chrome"
        return any(exe in cmd.split(" ", 1)[0] for _, _, cmd in _ps_linux())
    return chrome_running


# ---------------------------------------------------------------- idle time, front app, load

class _LastInput(ctypes.Structure):
    _fields_ = [("cbSize", ctypes.c_uint), ("dwTime", ctypes.c_uint)]


class _XssInfo(ctypes.Structure):
    _fields_ = [("window", ctypes.c_ulong), ("state", ctypes.c_int), ("kind", ctypes.c_int),
                ("til_or_since", ctypes.c_ulong), ("idle", ctypes.c_ulong), ("eventMask", ctypes.c_ulong)]


def idle_seconds() -> float | None:
    try:
        if WINDOWS:
            info = _LastInput(ctypes.sizeof(_LastInput), 0)
            if not ctypes.windll.user32.GetLastInputInfo(ctypes.byref(info)):
                return None
            return ((ctypes.windll.kernel32.GetTickCount() - info.dwTime) & 0xFFFFFFFF) / 1000.0
        x11, xss = ctypes.CDLL("libX11.so.6"), ctypes.CDLL("libXss.so.1")
        x11.XOpenDisplay.restype = ctypes.c_void_p
        x11.XOpenDisplay.argtypes = [ctypes.c_char_p]
        x11.XDefaultRootWindow.restype = ctypes.c_ulong
        x11.XDefaultRootWindow.argtypes = [ctypes.c_void_p]
        x11.XCloseDisplay.argtypes = [ctypes.c_void_p]
        xss.XScreenSaverAllocInfo.restype = ctypes.POINTER(_XssInfo)
        xss.XScreenSaverQueryInfo.argtypes = [ctypes.c_void_p, ctypes.c_ulong, ctypes.POINTER(_XssInfo)]
        d = x11.XOpenDisplay(None)
        if not d:
            return None
        info = xss.XScreenSaverAllocInfo()
        ok = xss.XScreenSaverQueryInfo(d, x11.XDefaultRootWindow(d), info)
        idle = info.contents.idle / 1000.0 if ok else None
        x11.XCloseDisplay(d)
        return idle
    except (OSError, AttributeError):
        return None


def front_app() -> str | None:
    if WINDOWS:
        try:
            hwnd = ctypes.windll.user32.GetForegroundWindow()
            pid = ctypes.c_ulong()
            ctypes.windll.user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
            return next((name for p, _, _, name in _ps_windows() if p == pid.value), None)
        except (OSError, AttributeError):
            return None
    try:
        line = subprocess.run(["xprop", "-root", "_NET_ACTIVE_WINDOW"], capture_output=True, text=True).stdout
    except OSError:
        return None
    wid = line.split()[-1] if "window id" in line else ""
    if not wid or wid in ("0x0", "0"):
        return None
    cls = subprocess.run(["xprop", "-id", wid, "WM_CLASS"], capture_output=True, text=True).stdout
    return cls.split("=", 1)[-1].strip() if "=" in cls else f"window {wid}"


def give_back(front: str | None) -> None:
    """Records only: on these desktops the suite does not bring an app back in front."""
    print(f"DESKTOP RETURNED (桌面已归还): the app in front before the suite was {front or 'unknown'}; not brought back "
          "on this platform", flush=True)


def make_system_load(m):
    def system_load() -> dict:
        if WINDOWS:
            ps = ("$c=(Get-CimInstance Win32_PerfFormattedData_PerfOS_Processor -Filter \"Name='_Total'\").PercentProcessorTime;"
                  "$t=Get-CimInstance Win32_PerfFormattedData_PerfProc_Process | Where-Object { $_.Name -notin '_Total','Idle' } |"
                  " Sort-Object PercentProcessorTime -Descending | Select-Object -First 6 | ForEach-Object { '{0} {1}%' -f $_.Name, $_.PercentProcessorTime };"
                  "$w=@(Get-Process runner.worker -EA SilentlyContinue).Count;"
                  "ConvertTo-Json @{cpu=$c; top=@($t); ci_jobs=$w}")
            r = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", ps], capture_output=True, text=True)
            try:
                d = json.loads(r.stdout)
            except ValueError:
                d = {"error": (r.stderr or r.stdout)[-200:]}
            return {"at": m.stamp(), "loadavg": f"cpu {d.get('cpu')}% (Windows has no load average)",
                    "top_cpu": d.get("top"), "ci_jobs": d.get("ci_jobs"), "cpus": os.cpu_count()}
        r = subprocess.run(["ps", "-eo", "pcpu=,comm=", "--sort=-pcpu"], capture_output=True, text=True)
        top = []
        for line in r.stdout.splitlines()[:6]:
            parts = line.strip().split(None, 1)
            if len(parts) == 2:
                top.append(f"{parts[1]} {parts[0]}%")
        return {"at": m.stamp(), "loadavg": " ".join(f"{x:.2f}" for x in os.getloadavg()), "top_cpu": top,
                "cpus": os.cpu_count()}
    return system_load


# ---------------------------------------------------------------- the driver's tree of the page's window

def driver_tree(title: str) -> dict:
    """The accessibility tree of the one window titled `title` (as on macOS), looked for among all running apps."""
    try:
        from computer_use import Computer
        with Computer() as c:
            # The driver's app list says "(running) · 1 window 'TITLE'" for an app with one window; the suite's
            # throwaway browser profile has exactly the page's window.
            refs = [i for i, a in enumerate(c.list_apps()) if f"1 window {title!r}" in repr(a)]
            if len(refs) != 1:
                return {"ok": None, "error": f"{len(refs)} apps with one window titled {title!r}"}
            return {"ok": True, "text": c.app(refs[0]).read(view="tree").text}
    except Exception as e:  # recorded, not fatal, as on macOS
        return {"ok": None, "error": f"{type(e).__name__}: {e}"[:300]}


# ---------------------------------------------------------------- qa/live's calculator control

LINUX_CALC = "gnome-calculator"
# The editable entry's value; the driver quotes text ("" when cleared) but not a number (Value: 84).
ENTRY = re.compile(r'^\s*\d+ text field \((?![^)]*read-only)[^)]*\).*?Value: (?:"([^"]*)"|([^,\n]*))', re.M)
WIN_DISPLAY = re.compile(r"Display is ([^\n,]*)")


def calc_display(tree: str):
    """The calculator's main display: Linux, the editable entry's Value ("" once cleared); Windows, "Display is N"."""
    if WINDOWS:
        found = WIN_DISPLAY.findall(tree)
        return found[-1].strip().replace("\u202d", "").replace("\u202c", "") if found else None
    found = [quoted or bare.strip() for quoted, bare in ENTRY.findall(tree)]
    return found[-1] if found else None


def calc_cleared(shown) -> bool:
    return shown in ("0", "") if not WINDOWS else shown == "0"


def _calc_ref(c):
    """The driver's reference of the running calculator (the name "Calculator" would launch a second process)."""
    want = "'Calculator' (running)" if WINDOWS else f"'{LINUX_CALC}' (running)"
    refs = [i for i, a in enumerate(c.list_apps()) if want in repr(a)]
    if not refs:
        raise RuntimeError(f"no running calculator ({want}) in the driver's app list")
    return refs[0]


def calc_tree(clear=False) -> str:
    """Before a run (clear=True): the one calculator the suite opened, cleared. After it: on Linux the agent may have
    opened a second gnome-calculator (asking the driver for "Calculator" by name starts a new process there), so
    every calculator window is moved to the origin and read; the tree returned is the first one whose display is not
    empty, headed by how many there were."""
    from computer_use import Computer
    with Computer() as c:
        if clear or WINDOWS:
            app = c.app(_calc_ref(c))
            if clear:
                app.read(view="tree")
                app.press_key("escape"); time.sleep(0.2); app.press_key("escape"); time.sleep(0.5)
            return app.read(view="tree").text
        _move_calc_to_origin(every=True)
        want = f"'{LINUX_CALC}' (running)"
        trees = [c.app(i).read(view="tree").text for i, a in enumerate(c.list_apps()) if want in repr(a)]
        shown = next((t for t in trees if calc_display(t)), trees[0] if trees else "")
        return f"# {len(trees)} gnome-calculator window(s) read; this is the first one showing a value\n" + shown


def _move_calc_to_origin(every: bool = False) -> None:
    tree = subprocess.run(["xwininfo", "-root", "-tree"], capture_output=True, text=True).stdout
    ids = re.findall(r'(0x[0-9a-f]+) "Calculator": \("gnome-calculator"', tree)
    if not ids:
        return
    x11 = ctypes.CDLL("libX11.so.6")
    x11.XOpenDisplay.restype = ctypes.c_void_p
    x11.XOpenDisplay.argtypes = [ctypes.c_char_p]
    x11.XMoveWindow.argtypes = [ctypes.c_void_p, ctypes.c_ulong, ctypes.c_int, ctypes.c_int]
    x11.XSync.argtypes = [ctypes.c_void_p, ctypes.c_int]
    x11.XCloseDisplay.argtypes = [ctypes.c_void_p]
    d = x11.XOpenDisplay(None)
    for wid in ids if every else ids[:1]:
        x11.XMoveWindow(d, int(wid, 16), 0, 0)
    x11.XSync(d, 0)
    x11.XCloseDisplay(d)
    time.sleep(1.0)


def quit_calc() -> None:
    if WINDOWS:
        subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command",
                        "Get-Process CalculatorApp -EA SilentlyContinue | Stop-Process"], capture_output=True)
    else:
        subprocess.run(["pkill", "-u", str(os.getuid()), "-x", LINUX_CALC[:15]], capture_output=True)
    time.sleep(1.0)


def open_calc() -> None:
    if WINDOWS:
        subprocess.Popen(["calc.exe"])
        time.sleep(3.0)
    else:
        subprocess.Popen([LINUX_CALC], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
        time.sleep(3.0)
        _move_calc_to_origin()


def install_calc(bt) -> None:
    """qa/live/bridge_task.py's calculator control on this platform: prepare, calc_tree, calc_display, windows.
    run_once's own check is `shown == "84"`; the reset check is replaced through prepare."""
    original_prepare = bt.prepare

    def prepare(task, scratch):
        if task != "calc":
            return original_prepare(task, scratch)
        quit_calc()
        open_calc()
        before = calc_tree(clear=True)
        return {"before_tree": before, "reset_ok": calc_cleared(calc_display(before))}, None, None

    bt.prepare = prepare
    bt.calc_tree = calc_tree
    bt.calc_display = calc_display
    bt.windows = lambda *owners: {"skipped": f"windows.swift is macOS only ({sys.platform})"}
    bt.CHROME = browser()[0]


# ---------------------------------------------------------------- install

def install(m) -> None:
    """Replaces run_demo's macOS-only functions in module `m` (run_demo itself, also in its worker)."""
    path, name = browser()
    m.CHROME = path
    for spec in m.ITEMS.values():
        if "text" in spec:
            spec["text"] = spec["text"].replace("Google Chrome", name)
    m.BROWSER_NAME = name
    m.open_chrome = make_open_chrome(m)
    m.chrome_running = make_chrome_running(m)
    m.busy_processes = make_busy_processes(m)
    m.idle_seconds = idle_seconds
    m.front_app = front_app
    m.give_back = give_back
    m.system_load = make_system_load(m)
    m.driver_tree = driver_tree
    # The driver's own process on this platform counts as using the desktop too (Linux runs it as a python module,
    # `.../os_adapter/linux/.venv/bin/python -m computer_use_linux`); the macOS rule is kept as it is.
    original_desk_user = m.desk_user
    mark = os.environ.get("DEMO_DRIVER_MARK", "/os_adapter/windows/" if WINDOWS else "-m computer_use_linux")

    def desk_user(cmd: str):
        if mark in cmd and cmd.startswith("/") and "/os_adapter/" in cmd.split(" ", 1)[0]:
            return "computer-use driver"
        return original_desk_user(cmd)

    m.desk_user = desk_user
    original_env = m.agent_env

    def agent_env(*args, **kwargs):
        env = original_env(*args, **kwargs)
        if env.get("OPENSKYDIVE_LOCATE_BACKEND") == "mlx":
            env["OPENSKYDIVE_LOCATE_BACKEND"] = "torch"
            if WINDOWS:
                env.setdefault("OPENSKYDIVE_LOCATE_DEVICE", "cpu")
        return env

    m.agent_env = agent_env
    try:
        import bridge_task  # qa/live, on sys.path through run_demo
    except ImportError:
        return
    install_calc(bridge_task)
