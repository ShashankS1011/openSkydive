#!/usr/bin/env python3
"""Offline checks of the Windows/Linux layer (demo_platform.py) and of the key relay (key_relay.py). No desktop, no model,
no key: a fake upstream stands in for OpenRouter. Runs on any platform: python3 qa/demo/selftest_platform.py
"""
from __future__ import annotations

import http.client, http.server, importlib.util, json, os, socket, socketserver, subprocess, sys, tempfile, threading, time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE.parent / "live"))
import demo_platform as dp  # noqa: E402

failures: list[str] = []


def check(name: str, cond: bool, detail="") -> None:
    print(("ok   " if cond else "FAIL ") + name + (f"  ({detail})" if detail and not cond else ""))
    if not cond:
        failures.append(name)


def free_port() -> int:
    s = socket.socket(); s.bind(("127.0.0.1", 0)); p = s.getsockname()[1]; s.close(); return p


def load_run_demo(name: str):
    """A private copy of run_demo.py (on macOS it does not install the layer itself)."""
    spec = importlib.util.spec_from_file_location(name, HERE / "run_demo.py")
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod  # off macOS run_demo installs the layer on itself at import, by its module name
    spec.loader.exec_module(mod)
    return mod


# ---------------------------------------------------------------- commands and desk use

def units() -> None:
    n = dp.normalize_windows_command
    check("windows command: quoted python", n(r'"C:\osk\lfm\bridge\.venv\Scripts\python.exe" -m openskydive_bridge')
          == "/C:/osk/lfm/bridge/.venv/Scripts/python -m openskydive_bridge")
    check("windows command: bare python", n(r"python.exe C:\x\qa\demo\run_demo.py --worker") ==
          "python C:/x/qa/demo/run_demo.py --worker")
    check("windows command: no arguments", n(r"C:\Windows\System32\svchost.exe") == "/C:/Windows/System32/svchost")
    rd = load_run_demo("run_demo_units")
    check("windows bridge counts as desk use", rd.desk_user(n(r'"C:\v\Scripts\python.exe" -m openskydive_bridge')) == "bridge")
    check("windows desk script counts", rd.desk_user(n(r"C:\v\Scripts\python.exe C:\r\qa\live\run.py")) == "qa/live/run.py")
    linux_driver = "/home/u/.openskydive/computer-use/os_adapter/linux/.venv/bin/python -m computer_use_linux"
    if not dp.WINDOWS and sys.platform != "darwin":
        check("linux driver counts as desk use", rd.desk_user(linux_driver) == "computer-use driver")
    check("a shell mentioning the driver does not count", rd.desk_user("/bin/grep computer_use_linux") is None)
    check("windows fake demo does not count",
          rd.desk_user(n(r"C:\v\Scripts\python.exe C:\r\qa\demo\run_demo.py --agents fake")) is None)

    linux_tree = (
        '\t\t\t16 text field (reported disabled, read-only) Click: deferred, Value: "12×7", Secondary Actions: x\n'
        '\t\t\tRegion: 13 scroll area (reported disabled) Click: deferred\n'
        '\t\t\t\t14 text field (reported disabled, reports focus) Click: deferred, Value: "84", Secondary Actions: x\n')
    win_tree = "3 text Display is 84\n4 button Seven\n"
    if dp.WINDOWS:
        check("calc display (Windows)", dp.calc_display(win_tree) == "84")
    else:
        check("calc display: the editable entry, not the read-only history", dp.calc_display(linux_tree) == "84")
        check("calc display: cleared entry", dp.calc_display(linux_tree.replace('"84"', '""')) == "")
        check("calc display: a number unquoted", dp.calc_display(linux_tree.replace('"84"', '84')) == "84")
        check("calc cleared accepts empty and 0", dp.calc_cleared("") and dp.calc_cleared("0") and not dp.calc_cleared("7"))
    check("windows display regex", dp.WIN_DISPLAY.findall(win_tree) == ["84"])


def install_on_copy() -> None:
    os.environ["DEMO_BROWSER"] = "/opt/fake/chrome-linux-arm64/chrome" if not dp.WINDOWS else r"C:\fake\msedge.exe"
    rd = load_run_demo("run_demo_installed")
    before = rd.ITEMS["export"]["text"]
    dp.install(rd)
    check("browser path from DEMO_BROWSER", rd.CHROME == os.environ["DEMO_BROWSER"])
    name = "Microsoft Edge" if dp.WINDOWS else "Google Chrome"
    check("task text names the browser used", rd.ITEMS["export"]["text"] == before.replace("Google Chrome", name))
    check("controls untouched", "text" not in rd.ITEMS["calc"])
    os.environ["OPENROUTER_API_KEY"] = "token-for-the-test"
    env = rd.agent_env("jiuwen+local", "anthropic/claude-haiku-5.5", 1234)
    check("local model backend is torch", env.get("OPENSKYDIVE_LOCATE_BACKEND") == "torch")
    env = rd.agent_env("default@pre18", "anthropic/claude-haiku-5.5", 1234)
    check("default agent env unchanged apart from that", "OPENSKYDIVE_LOCATE_BACKEND" not in env and
          env["OPENSKYDIVE_API_KEY"] == "token-for-the-test")
    import bridge_task
    check("calc control replaced", bridge_task.calc_display is dp.calc_display and bridge_task.windows("x").get("skipped"))
    del os.environ["DEMO_BROWSER"], os.environ["OPENROUTER_API_KEY"]


# ---------------------------------------------------------------- relay end to end

def relay_chain() -> None:
    seen = []

    class Up(http.server.BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"
        def log_message(self, *a): pass
        def do_POST(self):
            body = self.rfile.read(int(self.headers.get("Content-Length") or 0))
            seen.append({"auth": self.headers.get("Authorization"), "body": json.loads(body)})
            out = json.dumps({"model": "anthropic/claude-haiku-5.5", "provider": "Anthropic",
                              "choices": [{"message": {"content": "hi"}}], "usage": {"prompt_tokens": 3}}).encode()
            self.send_response(200); self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(out))); self.end_headers(); self.wfile.write(out)

    class T(socketserver.ThreadingMixIn, http.server.HTTPServer):
        daemon_threads = True

    up_port, relay_port, proxy_port = free_port(), free_port(), free_port()
    up = T(("127.0.0.1", up_port), Up)
    threading.Thread(target=up.serve_forever, daemon=True).start()
    tmp = Path(tempfile.mkdtemp(prefix="osd-relay-test-"))
    token = "t" * 32
    relay = subprocess.Popen([sys.executable, str(HERE / "key_relay.py"), str(relay_port), "anthropic/claude-haiku-5.5",
                              str(tmp / "relay.jsonl")],
                             env={**os.environ, "OPENROUTER_API_KEY": "the-real-key", "DEMO_RELAY_TOKEN": token,
                                  "DEMO_RELAY_TEST_UPSTREAM": f"127.0.0.1:{up_port}"}, stdout=subprocess.DEVNULL)
    proxy = subprocess.Popen([sys.executable, str(HERE / "model_proxy.py"), str(proxy_port), str(tmp / "proxy.jsonl"),
                              "anthropic/claude-haiku-5.5", "anthropic"],
                             env={**os.environ, "DEMO_PROXY_TEST_UPSTREAM": f"127.0.0.1:{relay_port}"}, stdout=subprocess.DEVNULL)
    try:
        time.sleep(1.0)

        def post(port, auth, model):
            c = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
            c.request("POST", "/api/v1/chat/completions", json.dumps({"model": model, "messages": []}),
                      {"Authorization": f"Bearer {auth}", "Content-Type": "application/json"})
            r = c.getresponse(); data = r.read(); c.close()
            return r.status, data

        status, _ = post(proxy_port, token, "anthropic/claude-haiku-5.5")
        check("chain: answered", status == 200, status)
        check("chain: upstream got the key, not the token", seen and seen[-1]["auth"] == "Bearer the-real-key")
        check("chain: proxy's routing fields arrive", seen and seen[-1]["body"].get("provider", {}).get("order") == ["anthropic"])
        calls = []
        for _ in range(50):  # the proxy writes a call's line just after the answer has reached the client
            log = tmp / "proxy.jsonl"
            lines = log.read_text().splitlines() if log.exists() else []
            calls = [json.loads(x) for x in lines if x.endswith("}")]
            if calls:
                break
            time.sleep(0.1)
        check("chain: proxy's model check passes", calls and calls[-1].get("model_ok") is True, calls[-1:])
        n = len(seen)
        status, _ = post(proxy_port, "wrong-token-wrong-token-wrong", "anthropic/claude-haiku-5.5")
        check("wrong token refused, upstream not reached", status == 403 and len(seen) == n, status)
        status, _ = post(relay_port, token, "openai/gpt-x")
        check("other model refused by the relay itself", status == 400 and len(seen) == n, status)
        relay_log = (tmp / "relay.jsonl").read_text()
        check("relay log holds neither key nor token", "the-real-key" not in relay_log and token not in relay_log)
    finally:
        relay.terminate(); proxy.terminate(); up.shutdown()


units()
install_on_copy()
relay_chain()
print(f"\n{'FAILED: ' + ', '.join(failures) if failures else 'all passed'}")
sys.exit(1 if failures else 0)
