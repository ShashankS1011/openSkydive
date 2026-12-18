#!/usr/bin/env python3
"""Offline self-test of run_demo.py and summarize_demo.py: no desktop, no model, no key read.

  python3 qa/demo/selftest_runner.py

1. Unit checks: judge(), model calls counted per run and while waiting, the summary's numbers.
2. The configuration switches (agent_env): what each agent value sets, with a placeholder key.
   model_proxy.py against a local stand-in for OpenRouter: the pin, the logged model, upstream and cached
   tokens, and the check that voids a run answered by another model or upstream.
3. End to end: run_demo.py with the scripted agents `fake` (does each task right) and
   `fake:sloppy` (one typical mistake each) on every demo item; the table must say 100% and 0%,
   every run record must carry the page's result, and the controls are reported as skipped.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE.parent / "live"))

import run_demo  # noqa: E402
import summarize_demo  # noqa: E402

failures = []


def check(cond, name, detail=""):
    print(f"{'PASS' if cond else 'FAIL'}  {name}{': ' + detail if detail else ''}")
    if not cond:
        failures.append(name)


def unit():
    spec = run_demo.ITEMS["export"]
    check(run_demo.judge(spec, "done", {"finished": True, "ok": True}, True, None) == (True, True), "judge: done and page ok")
    check(run_demo.judge(spec, "failed", {"finished": True, "ok": True}, True, None)[0] is False,
          "judge: page ok but the agent failed is a failure")
    check(run_demo.judge(run_demo.ITEMS["export-fail"], "failed", {"finished": True, "ok": True}, True, None)[0],
          "judge: export-fail accepts the agent ending failed (it was told to report the failure)")
    check(run_demo.judge(spec, "done", {"finished": True, "ok": True}, True, "user input")[1] is False,
          "judge: a paused run is invalid")
    check(run_demo.judge(spec, "done", {"finished": False, "ok": False}, True, None)[0] is False,
          "judge: page not finished is a failure")

    with tempfile.TemporaryDirectory() as d:
        out = Path(d)
        base = dict(item="export", agent="default", role="demo", valid=True, asked=1, seed=1)
        runs = [dict(base, run=0, cold=True, start=100.0, end=130.0, wall_s=30.0, ok=True,
                     page={"metrics": {"ready_at": 120_000, "latency_ms": 2500, "false_triggers": 0}}),
                dict(base, run=1, cold=False, start=200.0, end=226.0, wall_s=26.0, ok=True,
                     page={"metrics": {"ready_at": 220_000, "latency_ms": 2000, "false_triggers": 0}}),
                dict(base, run=2, cold=False, start=300.0, end=340.0, wall_s=40.0, ok=False,
                     page={"metrics": {"ready_at": 330_000, "latency_ms": 4000, "false_triggers": 1}, "reason": "x"})]
        calls = [{"start": t} for t in (101, 110, 125, 201, 205, 210, 223, 301, 335, 500)]
        (out / "runs.jsonl").write_text("".join(json.dumps(r) + "\n" for r in runs))
        (out / "proxy.jsonl").write_text("".join(json.dumps(c) + "\n" for c in calls))
        s = summarize_demo.summarize(out)
        c = s["configs"][0]
        check(c["success_rate"] == round(2 / 3, 2), "summary: success rate over valid runs", str(c["success_rate"]))
        check(c["wall_s_median"] == 33.0 and c["wall_s_worst"] == 40.0, "summary: time median and worst over warm runs",
              f"{c['wall_s_median']} / {c['wall_s_worst']}")
        check(c["calls_median"] == 3.0, "summary: model calls inside each run (call at t=500 outside)", str(c["calls_median"]))
        check(c["calls_waiting_median"] == 2.0, "summary: calls before the page's ready time", str(c["calls_waiting_median"]))
        check(c["latency_ms_median"] == 3000 and c["latency_ms_worst"] == 4000, "summary: latency median and worst")
        check(c["false_triggers"] == 1 and c["asked_total"] == 3, "summary: false triggers and questions counted")
        md = (out / "summary.md").read_text()
        check("| default | 3/3 | 67% |" in md and "失败的轮" in md, "summary.md: row and failures listed")


def merged():
    """Two sessions merged into one table; the calc control run in both is the calibration anchor."""
    with tempfile.TemporaryDirectory() as d:
        d1, d2, out = Path(d) / "s1", Path(d) / "s2", Path(d) / "m"
        for i, (dd, started, agents, ms) in enumerate(((d1, "20261216T200000Z", ["default@pre18"], 2000),
                                                       (d2, "20261220T200000Z", ["default@pre18", "jiuwen"], 3000))):
            dd.mkdir()
            meta = {"started": started, "agents": agents, "provider": run_demo.PROVIDER,
                    "bridge_src": {a: {"ref": "2fcaf06" if "pre18" in a else "023e926", "commit": "abc" if "pre18" in a else "def"}
                                   for a in agents},
                    "models": {a: {"model": "claude-sonnet-5-5", "bridge_default": "openrouter anthropic/claude-haiku-5.5"}
                               for a in agents}}
            (dd / "meta.json").write_text(json.dumps(meta))
            runs, calls = [], []
            for j, a in enumerate(agents):
                t = 1000 * (i + 1) + 100 * j
                runs.append(dict(item="calc", agent=a, role="control", run=0, cold=True, seed=1, valid=True, ok=True, asked=0,
                                 start=t, end=t + 20, wall_s=20.0 + i, page={}))
                calls += [{"start": t + 1, "ms": ms, "model": "claude-sonnet-5-5"}, {"start": t + 5, "ms": ms, "model": "claude-sonnet-5-5"}]
            (dd / "runs.jsonl").write_text("".join(json.dumps(r) + "\n" for r in runs))
            (dd / "proxy.jsonl").write_text("".join(json.dumps(c) + "\n" for c in calls))
        s = summarize_demo.summarize(out, [d1, d2])
        rows = [(c["agent"], c["session"]) for c in s["configs"]]
        check(len(rows) == 3 and ("default@pre18", "20261216T200000Z") in rows, "merge: one row per configuration and session")
        check(len(s["anchors"]) == 1 and s["anchors"][0]["call_ms_ratio"] == 1.5,
              "merge: the anchor compares the same configuration across sessions (3000/2000 ms)", str(s["anchors"]))
        md = (out / "summary.md").read_text()
        check("校准锚点" in md and "2fcaf06 @ `abc`" in md and "claude-sonnet-5-5" in md and "openrouter" in md,
              "merge: the table names each configuration's session, commit, model and its bridge's own default")


def switches():
    saved = os.environ.get(run_demo.KEY_VARIABLE)
    os.environ[run_demo.KEY_VARIABLE] = "placeholder-not-a-key"
    try:
        envs = {a: run_demo.agent_env(a, "m", 4000) for a in run_demo.AGENTS_REAL}
        pre18 = run_demo.agent_env("default@pre18", "m", 4000)
    finally:
        if saved is None:
            del os.environ[run_demo.KEY_VARIABLE]
        else:
            os.environ[run_demo.KEY_VARIABLE] = saved
    check("OPENSKYDIVE_AGENT" not in envs["default"], "env: default has no OPENSKYDIVE_AGENT")
    check("OPENSKYDIVE_AGENT" not in pre18 and pre18.get("OPENSKYDIVE_MODEL") == "m", "env: default@pre18 is the default agent")
    check(all(e.get("OPENSKYDIVE_PROVIDER") == "custom" and e.get("OPENSKYDIVE_API_BASE") == "http://127.0.0.1:4000/api/v1"
              and e.get("OPENSKYDIVE_API_KEY") == "placeholder-not-a-key" and run_demo.KEY_VARIABLE not in e
              and "ANTHROPIC_API_KEY" not in e for e in envs.values()),
          "env: provider custom at the demo proxy, the OpenRouter key as OPENSKYDIVE_API_KEY, no other key passed on")
    check(envs["jiuwen"].get("OPENSKYDIVE_AGENT") == "jiuwen" and envs["jiuwen"].get("OPENSKYDIVE_LOCATE") == "off",
          "env: jiuwen = fast path with the local model off")
    check(envs["jiuwen+local"].get("OPENSKYDIVE_AGENT") == "jiuwen" and "OPENSKYDIVE_LOCATE" not in envs["jiuwen+local"],
          "env: jiuwen+local leaves the local model on")
    check(envs["jiuwen+local"].get("OPENSKYDIVE_LOCATE_PRELOAD") == "1" and "OPENSKYDIVE_LOCATE_PRELOAD" not in envs["jiuwen"],
          "env: jiuwen+local preloads the model, jiuwen does not")
    same = {k for k in ("OPENSKYDIVE_PROVIDER", "OPENSKYDIVE_API_BASE", "OPENSKYDIVE_MODEL")
            if len({e.get(k) for e in envs.values()}) == 1}
    check(len(same) == 3, "env: all three use the same provider, endpoint (the demo proxy) and model")


def desk_rule():
    """Who counts as using the desktop: what a process runs, not what its command line mentions."""
    me = 900
    table = [
        (1, 0, "/sbin/launchd"), (800, 1, "/bin/zsh"), (me, 800, "python3 qa/demo/run_demo.py --preset tonight --agents default"),
        (901, me, "/venv/bin/python /x/qa/demo/run_demo.py --worker --agent default"),  # this suite's own worker
        (100, 1, "/bin/zsh -c source snap.sh; python - <<EOF s=open('tests/test_always_ask.py') # openskydive_bridge EOF"),
        (101, 1, "/venv/bin/python -m pytest tests/test_always_ask.py -k openskydive_bridge"),
        (102, 1, "/venv/bin/python -m openskydive_bridge --stdio"),
        (103, 102, "/venv/bin/python -c import worker"),
        (104, 1, "/Users/x/.openskydive/computer-use/os_adapter/macos/.build/Jiuwen CUA.app/Contents/MacOS/computer-use-driver --serve"),
        (105, 1, "/usr/bin/python3 /repo/qa/local-model/locate_bench.py --runs 3"),
        (106, 1, "python3 qa/demo/run_demo.py --agents fake,fake:sloppy --runs 1"),
        (107, 1, "/usr/bin/grep computer-use-driver"),
        (108, 1, "/opt/bin/openskydive run click --grid 16"),
        (109, 1, "/Applications/Visual Studio Code.app/Contents/MacOS/Electron qa/live/run.py"),
        (110, 1, "/venv/bin/python qa/local-model/click_bench.py --dry-run --area-only --out a1.json"),
    ]
    found = {int(x.split(" ", 1)[0]) for x in run_demo.busy_in(table, me)}
    check(found == {102, 103, 104, 105, 108}, "desk rule: a bridge and its children, the driver, desk scripts and "
          "`openskydive run` count; shells, pytest, offline and dry runs, an editor and this suite's own processes do not",
          str(sorted(found)))
    load = run_demo.system_load()
    check(load.get("loadavg") and load.get("top_cpu") and load.get("cpus"), "system load: load average and top CPU names",
          str(load))


def proxy():
    """model_proxy.py against a local stand-in for OpenRouter: what it forwards, logs and flags."""
    import http.server, threading, time, urllib.request, urllib.error
    from socketserver import ThreadingMixIn

    want = "anthropic/claude-haiku-5.5"
    seen = []
    answer = {"model": want, "provider": "Anthropic"}

    class Up(http.server.BaseHTTPRequestHandler):
        def log_message(self, *a): pass

        def do_POST(self):
            seen.append(json.loads(self.rfile.read(int(self.headers["Content-Length"]))))
            chunks = [{**answer, "choices": [{"delta": {"content": "hi", "tool_calls": [
                          {"index": 0, "function": {"name": "run_plan", "arguments": ""}}]}}]},
                      {**answer, "choices": [{"delta": {"tool_calls": [{"index": 0, "function": {"arguments": "{}"}}]}}]},
                      {**answer, "choices": [{"delta": {}}], "usage": {"prompt_tokens": 1000, "completion_tokens": 5,
                                                                      "prompt_tokens_details": {"cached_tokens": 800}}}]
            data = b"".join(b"data: " + json.dumps(c).encode() + b"\n\n" for c in chunks) + b"data: [DONE]\n\n"
            self.send_response(200); self.send_header("Content-Type", "text/event-stream")
            self.send_header("Content-Length", str(len(data))); self.end_headers(); self.wfile.write(data)

    class S(ThreadingMixIn, http.server.HTTPServer):
        daemon_threads = True

    up = S(("127.0.0.1", 0), Up)
    threading.Thread(target=up.serve_forever, daemon=True).start()
    import socket
    with socket.socket() as so:
        so.bind(("127.0.0.1", 0)); port = so.getsockname()[1]
    with tempfile.TemporaryDirectory() as d:
        log = Path(d) / "proxy.jsonl"
        env = {**os.environ, "DEMO_PROXY_TEST_UPSTREAM": f"127.0.0.1:{up.server_address[1]}"}
        px = subprocess.Popen([sys.executable, str(HERE / "model_proxy.py"), str(port), str(log), want, "anthropic"], env=env,
                              stdout=subprocess.DEVNULL)
        try:
            time.sleep(0.8)

            def call(model):
                req = urllib.request.Request(f"http://127.0.0.1:{port}/api/v1/chat/completions", method="POST",
                                             data=json.dumps({"model": model, "stream": True, "messages": []}).encode(),
                                             headers={"Content-Type": "application/json", "Authorization": "Bearer x"})
                try:
                    with urllib.request.urlopen(req, timeout=10) as r:
                        return r.status, r.read()
                except urllib.error.HTTPError as e:
                    return e.code, e.read()

            t0 = time.time()
            st, body = call(want)
            check(st == 200 and b"[DONE]" in body, "proxy: passes the stream through")
            check(seen and seen[-1].get("provider") == {"order": ["anthropic"], "allow_fallbacks": False}
                  and seen[-1].get("usage") == {"include": True}, "proxy: pins the upstream and asks for usage")
            time.sleep(0.3)
            check(run_demo.model_check(log, t0, time.time()) is None, "proxy: the right model and upstream pass the check")
            rec = json.loads(log.read_text().splitlines()[-1])
            check(rec.get("tools") == ["run_plan"], "proxy: logs the tool the model called, once per call", str(rec.get("tools")))
            check(rec.get("resp_model") == want and rec.get("served_by") == "Anthropic" and rec.get("cached") == 800,
                  "proxy: logs the answering model, the upstream and the cached tokens", str(rec))
            check("Bearer" not in log.read_text(), "proxy: the key is not logged")

            t1 = time.time(); answer["model"] = "anthropic/claude-sonnet-5.5"
            call(want); time.sleep(0.3)
            check((run_demo.model_check(log, t1, time.time()) or "").find("claude-sonnet-5.5") > 0,
                  "proxy: another model answering voids the run")
            t2 = time.time(); answer.update(model=want + "-20261001", provider="Amazon Bedrock")
            call(want); time.sleep(0.3)
            check("Amazon Bedrock" in (run_demo.model_check(log, t2, time.time()) or ""),
                  "proxy: another upstream voids the run (a dated snapshot of the model alone would pass)")
            n = len(seen); t3 = time.time()
            st, _ = call("anthropic/claude-opus-5.5"); time.sleep(0.3)
            check(st == 400 and len(seen) == n and "requested model" in (run_demo.model_check(log, t3, time.time()) or ""),
                  "proxy: a request for another model is not forwarded and voids the run")
            check(model_ok_snapshot(), "proxy: a -YYYYMMDD snapshot of the asked model counts as the same model")
        finally:
            px.terminate(); px.wait(); up.shutdown()
        calls = [json.loads(x) for x in log.read_text().splitlines()]
        runs = summarize_demo.with_calls([{"start": t0, "end": t0 + 0.2, "agent": "default", "page": {}}], calls)
        check(runs[0]["tools"] == {"run_plan": 1}, "summary: tool calls per run", str(runs[0].get("tools")))
        check(runs[0]["tokens_cached"] == 800 and runs[0]["tokens_in"] == 1000 and runs[0]["served_by"] == ["Anthropic"],
              "summary: cached and input tokens and the upstream per run", str(runs[0]))


def model_ok_snapshot():
    import model_proxy
    return (model_proxy.model_matches("a/m", "a/m-20261001") and model_proxy.model_matches("a/m", "a/m")
            and not model_proxy.model_matches("a/m", "a/m-2") and not model_proxy.model_matches("a/m", None))


def capabilities():
    """Each configuration's probe against what it is meant to show; a tool that went away in a run."""
    cp = run_demo.capability_problems
    dflt = {"agent": "default", "errors": []}
    fast = {"agent": "jiuwen", "run_plan": True, "locate": None, "locate_reason": "turned off", "errors": []}
    local = {"agent": "jiuwen", "run_plan": True, "locate": "gui-actor-2b-mlx", "watch": None, "errors": []}
    check(cp("default", dflt) == [] and cp("default@pre18", dflt) == [], "capability: the default agent passes")
    check(cp("default", {**dflt, "agent": "jiuwen"}) != [], "capability: default running jiuwen fails")
    check(cp("jiuwen", fast) == [], "capability: jiuwen with run_plan and locate off passes")
    check(cp("jiuwen", {**fast, "run_plan": False}) != [], "capability: jiuwen without run_plan fails")
    check(cp("jiuwen", {**fast, "locate": "gui-actor-2b-mlx"}) != [], "capability: jiuwen with locate on fails")
    check(cp("jiuwen+local", {**local, "locate": None, "locate_reason": "no weights"}, False) != [],
          "capability: jiuwen+local without locate fails, the reason named")
    check(run_demo.WATCH["switch"] is None and run_demo.WATCH["probe"] and run_demo.WATCH["ui"] == ["confirm_picture"],
          "watch: no switch of its own (it comes with locate), a probe, and the area mode's ui declared")
    check(cp("jiuwen+local", {**local, "watch": False, "watch_said": ["watch_and_click is not offered: x"]}, True) != []
          and "not offered: x" in cp("jiuwen+local", {**local, "watch": False, "watch_said": ["watch_and_click is not offered: x"]})[0],
          "capability: jiuwen+local without watch_and_click in its tools fails, with the bridge's reason")
    check(cp("jiuwen+local", {**local, "watch": True, "watch_region": True}, True) == [],
          "capability: jiuwen+local with locate and watch_and_click passes")
    check(cp("jiuwen+local", local, False) == [], "capability: --no-watch runs jiuwen+local on locate alone")
    saved = dict(run_demo.WATCH)
    try:
        run_demo.WATCH["probe"] = None
        check(cp("jiuwen+local", {**local, "watch": True}, True) != [], "capability: an empty probe is an error, not a skip")
    finally:
        run_demo.WATCH.clear(); run_demo.WATCH.update(saved)
    os.environ.setdefault(run_demo.KEY_VARIABLE, "placeholder-not-a-key")
    try:
        on, off = run_demo.agent_env("jiuwen+local", "m", 1), run_demo.agent_env("jiuwen+local", "m", 1, None, False)
        check("OPENSKYDIVE_LOCATE" not in on and "DEMO_NO_WATCH" not in on and off.get("DEMO_NO_WATCH") == "1",
              "env: jiuwen+local offers watch_and_click with locate; --no-watch tells the client not to declare the picture")
    finally:
        if os.environ.get(run_demo.KEY_VARIABLE) == "placeholder-not-a-key":
            del os.environ[run_demo.KEY_VARIABLE]
    with tempfile.TemporaryDirectory() as d:
        log = Path(d) / "x.log"
        log.write_text("INFO start\nINFO jiuwen_local_tools: locate is not offered: no weights\n")
        check("no weights" in (run_demo.tool_gone(log, "jiuwen+local") or "") and run_demo.tool_gone(log, "jiuwen") is None,
              "runtime: the bridge saying locate is not offered voids a jiuwen+local run")


def presets():
    p = subprocess.run([sys.executable, "-c", "import sys; sys.argv=['x','--preset','tonight','--agents','fake','--out','/dev/null/x'];"
                        "sys.path[:0]=[%r,%r]; import run_demo, argparse" % (str(HERE), str(HERE.parent / "live"))],
                       capture_output=True, text=True)
    t = run_demo.PRESETS["tonight"]
    check(t["items"] == "export,whiteboard,inbox,calc" and t["runs"] == 0 and t["seeds"] == "12" and t["informal"],
          "preset tonight: three tasks and the calculator, one pass, seed 12, labelled informal")
    check(all(i in run_demo.ITEMS for i in run_demo.PRESETS["full"]["items"].split(",")), "preset full: known items")
    d = run_demo.PRESETS["demo"]
    check(d["items"] == t["items"] and d["runs"] == 1 and d["agents"] == "default,jiuwen,jiuwen+local",
          "preset demo: the same items, 1 cold + 1 warm, the three configurations")
    check(run_demo.ITEMS["inbox"]["timeout"] == 360, "inbox: 6 minutes a run")


def end_to_end():
    items = [i for i in run_demo.ITEMS if "control" not in run_demo.ITEMS[i]] + ["calc"]
    with tempfile.TemporaryDirectory() as d:
        out = Path(d) / "r"
        p = subprocess.run([sys.executable, str(HERE / "run_demo.py"), "--agents", "fake,fake:sloppy", "--items",
                            ",".join(items), "--runs", "1", "--seeds", "4,5", "--out", str(out)],
                           capture_output=True, text=True, timeout=900)
        check(p.returncode == 0, "run_demo fake: exit 0", p.stderr[-400:])
        s = json.loads((out / "summary.json").read_text())
        rate = {(c["item"], c["agent"]): c["success_rate"] for c in s["configs"]}
        for item in items:
            if item == "calc":
                skipped = [c for c in s["configs"] if c["item"] == "calc"]
                check(all(c["skipped"] for c in skipped), "calc: reported as skipped offline")
                continue
            check(rate.get((item, "fake")) == 1.0, f"{item}: fake (right) succeeds every run", str(rate.get((item, "fake"))))
            check(rate.get((item, "fake:sloppy")) == 0.0, f"{item}: fake:sloppy fails every run",
                  str(rate.get((item, "fake:sloppy"))))
        runs = [json.loads(l) for l in open(out / "runs.jsonl")]
        demo = [r for r in runs if not r.get("skipped")]
        check(all(r["page"].get("schema") == "openskydive.demo/1" for r in demo), "runs.jsonl: every run has the page's result")
        check(all({"item", "agent", "run", "seed", "wall_s", "ending", "ok", "valid", "asked"} <= r.keys() for r in demo),
              "runs.jsonl: the fields the summary reads")
        seeds = {(r["agent"], r["item"]): [] for r in demo}
        for r in demo:
            seeds[(r["agent"], r["item"])].append(r["seed"])
        check(len({tuple(v) for v in seeds.values()}) == 1, "the same seeds for every agent and item")
        check(len(list((out / "pages").glob("*.json"))) == len(demo), "one page result file per run")


if __name__ == "__main__":
    unit()
    merged()
    switches()
    desk_rule()
    proxy()
    capabilities()
    presets()
    if "--no-e2e" not in sys.argv:
        end_to_end()
    print(f"{'FAIL' if failures else 'PASS'}  {len(failures)} failed")
    sys.exit(1 if failures else 0)
