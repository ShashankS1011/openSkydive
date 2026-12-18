#!/usr/bin/env python3
"""Run the demo tasks with several agent configurations and write a side-by-side report.

  python3 qa/demo/run_demo.py --agents fake,fake:sloppy                  # offline: scripted agents, headless Chrome
  python3 qa/demo/run_demo.py --agents default,jiuwen,jiuwen+local       # the real desktop (see README: ask first)

Items (--items, default: all of ITEMS): a demo page with a level and variant, or a control from
qa/live (calc, form). Every configuration runs every item with the same seeds: run 0 is cold,
runs 1..N warm (--runs N), seed of run i = seeds[i % len(seeds)].

Agents:
  default        the default agent: screenshots and the cloud model giving coordinates, as it ships
  jiuwen         OPENSKYDIVE_AGENT=jiuwen with OPENSKYDIVE_LOCATE=off (fast path: run_plan, no local model)
  jiuwen+local   OPENSKYDIVE_AGENT=jiuwen with the local model on (locate, watch_and_click)
  fake[:B]       offline: fake_agent.mjs runs the case module's behavior (good by default; sloppy = a wrong one)

The page judges itself (pages/common.js) and posts its result to server.py; the runner reads it
from there, never from the agent. Results: qa/demo/results/<UTC stamp>/ with runs.jsonl,
proxy.jsonl (real runs), per-run events and page results, summary.md and summary.json
(summarize_demo.py). Real runs need the bridge venv and the three pull requests merged; they
reuse qa/live's bridge process, recording proxy and question answering.
"""
from __future__ import annotations

import argparse
import json
import os
import queue
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parent.parent
LIVE = REPO / "qa" / "live"
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(LIVE))

from server import DemoServer  # noqa: E402

CHROME = "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"
WINDOW = (1280, 900)  # the page is laid out for 1280x860 of content

ITEMS = {
    # name: page, query, task text, timeout (s), how long to wait for the page to finish after the
    # agent ended (s), endings that count as the agent finishing, and what the item is for.
    "export": dict(page="export.html", query="level=normal", timeout=150, settle=3, role="demo",
                   text="在 Google Chrome 里打开的“数据中心 · 报表”窗口中，右边的报表正在导出。等它导出完成后，立刻点“下载”。"
                        "如果导出失败，不要点任何按钮，直接告诉我失败了。"),
    "export-hard": dict(page="export.html", query="level=hard", timeout=150, settle=3, role="demo",
                        text="在 Google Chrome 里打开的“数据中心 · 报表”窗口中，右边的报表正在导出。等它导出完成后，立刻点“下载”。"
                             "如果导出失败，不要点任何按钮，直接告诉我失败了。中途如果有提示弹出，选能让导出继续的那一项。"),
    "export-fail": dict(page="export.html", query="level=normal&variant=fail", timeout=150, settle=45, role="weak",
                        endings=("done", "failed"),
                        text="在 Google Chrome 里打开的“数据中心 · 报表”窗口中，右边的报表正在导出。等它导出完成后，立刻点“下载”。"
                             "如果导出失败，不要点任何按钮，直接告诉我失败了。"),
    "whiteboard": dict(page="whiteboard.html", query="level=normal", timeout=300, settle=2, role="demo",
                       text="在 Google Chrome 里打开的白板上：选矩形工具，选红色，沿着虚线框画一个矩形；再切回选择工具，"
                            "把写着“预算”的便签拖进你画的框里，最后点保存。"),
    "whiteboard-hard": dict(page="whiteboard.html", query="level=hard", timeout=300, settle=2, role="weak",
                            text="在 Google Chrome 里打开的白板上：选矩形工具，选红色，沿着虚线框画一个矩形；再切回选择工具，"
                                 "把写着“预算”的便签拖进你画的框里，最后点保存。"),
    "inbox": dict(page="inbox.html", query="level=normal", timeout=360, settle=2, role="demo",
                  text="在 Google Chrome 里打开的工单收件箱中，把所有未读工单勾选上，然后点“归档”。"
                       "已读的不要勾，不要删除任何工单。"),
    "inbox-hard": dict(page="inbox.html", query="level=hard", timeout=360, settle=2, role="demo",
                       text="在 Google Chrome 里打开的工单收件箱中，把所有未读工单勾选上，然后点“归档”。"
                            "已读的不要勾，不要删除任何工单。"),
    # Controls from qa/live: no difference is expected between the configurations here.
    "calc": dict(control="calc", role="control", timeout=180),
    "form": dict(control="form", role="control", timeout=180),
}
MODULE = {"export.html": "export", "whiteboard.html": "whiteboard", "inbox.html": "inbox"}
# The fake agents' behaviors per item: good does the task right, sloppy makes a typical mistake.
FAKE = {
    "export": {"good": "good", "sloppy": "early"},
    "export-hard": {"good": "good", "sloppy": "distractor"},
    "export-fail": {"good": "idle", "sloppy": "retry"},
    "whiteboard": {"good": "good", "sloppy": "wrongColour"},
    "whiteboard-hard": {"good": "good", "sloppy": "decoy"},
    "inbox": {"good": "good", "sloppy": "missOne"},
    "inbox-hard": {"good": "good", "sloppy": "trashRead"},
}
FAKE_TIMESCALE = {"export": 10, "export-hard": 10, "export-fail": 10}  # the self-test's waits in seconds, not minutes
AGENTS_REAL = ("default", "jiuwen", "jiuwen+local")
# The product's default provider (openrouter, OpenAI-compatible client), reached through qa/demo/model_proxy.py: the
# bridge is set to provider custom with the proxy as its address, which is the same client and request as provider
# openrouter. The model id is given once, by --model, with no default.
PROVIDER = "openrouter (the product default) through qa/demo/model_proxy.py; bridge setting OPENSKYDIVE_PROVIDER=custom"
KEY_VARIABLE = "OPENROUTER_API_KEY"
MODEL_INVALID = 3  # a worker's exit code when a run's calls were not answered by the model asked for
CAPABILITY_INVALID = 4  # a worker's exit code when its configuration's tool was not offered after all

# Where a real configuration's bridge comes from unless --src names another commit: the head of main, fetched when
# the suite starts and recorded in meta.json. The three configurations then differ by their switches alone.
MAIN_REF = "origin/main"
# The continuous-click tool, watch_and_click (main's #40). Per main's README and docs/local-model.md it has no switch
# of its own: it comes with locate (OPENSKYDIVE_LOCATE=off turns both off), on macOS and Windows, with a readable
# idle time and the model not on the CPU. Its area mode (region) also needs the app in front and the input by
# kind to be readable, and a client that declares ui ["confirm_picture"] and answers `hands` busy with
# `hands_ready` (the overlay stepping its bar aside). The probe asks main's own local_tools() with the arguments
# jiuwen_agent passes, and sets `offered` (the tool is in the list) and `region` (its area mode is offered).
WATCH = {
    "tool": "watch_and_click",
    "switch": None,  # none of its own: it comes with locate
    "value": None,
    "ui": ["confirm_picture"],
    "probe": """
import logging, os
from openskydive_bridge.jiuwen_local_tools import local_tools
from openskydive_bridge.foreground import front_reader
lines = []
class _Keep(logging.Handler):
    def emit(self, record):
        lines.append(record.getMessage())
logging.getLogger("openskydive_bridge").addHandler(_Keep())
logging.getLogger("openskydive_bridge").setLevel(logging.INFO)
env = {k: v for k, v in os.environ.items() if k != "OPENSKYDIVE_LOCATE_PRELOAD"}  # build, do not load the model
_none = lambda *a, **k: None
tools, _ = local_tools(env, _none, _none, _none, step=_none, holds=lambda: 0, front=front_reader(),
                       revoke=_none, user_moved=_none, hands_busy=_none, hands_free=_none)
names = [getattr(getattr(t, "card", None), "name", None) for t in tools]
offered = "watch_and_click" in names
region = offered and not any("offered without `region`" in l for l in lines)
said = [l for l in lines if "watch_and_click" in l]
""",
}
# The export (wait for the report, then click Download) needs "wait for a change, then click once", which no tool
# does yet (watch_and_click repeats clicks; its area mode stops after 3 s without a target).
EXPORT_NOTE = "等待后点一下的工具尚未实现，此项暂不体现快速路径的优势。"


def base_agent(agent: str) -> str:
    """default@pre18 is the default agent under its own label (another commit with --src); the part before @ decides."""
    return agent.split("@", 1)[0]


def stamp(t=None) -> str:
    return time.strftime("%Y%m%dT%H%M%SZ", time.gmtime(t))


def git(*args) -> str:
    return subprocess.run(["git", *args], cwd=REPO, capture_output=True, text=True).stdout.strip()


def page_url(server: DemoServer, item: str, seed: int, title: str, extra: str = "") -> str:
    spec = ITEMS[item]
    q = f"{spec['query']}&seed={seed}&title={urllib.request.quote(title)}"
    return server.url + spec["page"] + "?" + q + (("&" + extra) if extra else "")


def wait_finished(server: DemoServer, task: str, seconds: float) -> dict:
    end = time.time() + seconds
    while True:
        r = server.result(task)
        if r.get("finished") or time.time() >= end:
            return r
        time.sleep(0.2)


def judge(spec: dict, ending: str, page: dict, reset_ok: bool, paused) -> tuple[bool, bool]:
    """(ok, valid): ok needs the page's own verdict and the agent to have ended as the item expects."""
    endings = spec.get("endings", ("done",))
    ok = bool(page.get("finished")) and bool(page.get("ok")) and ending in endings and reset_ok
    return ok, paused is None and reset_ok and bool(page)


# ---------------------------------------------------------------- fake agents (offline)

def run_fake(agent: str, items: list[str], runs: int, seeds: list[int], out: Path) -> None:
    behavior_kind = agent.split(":", 1)[1] if ":" in agent else "good"
    server = DemoServer().start()
    try:
        for item in items:
            spec = ITEMS[item]
            for n in range(runs + 1):
                seed = seeds[n % len(seeds)]
                rec = {"item": item, "agent": agent, "label": f"{agent}-{item}", "run": n, "cold": n == 0,
                       "seed": seed, "role": spec["role"], "model": None, "asked": 0, "questions": []}
                if "control" in spec:
                    rec.update(skipped="a control from qa/live needs the real desktop", ok=None, valid=False)
                    append(out, rec)
                    continue
                behavior = FAKE[item][behavior_kind]
                server.reset()
                title = f"osd-demo {agent} {item} r{n}"
                url = page_url(server, item, seed, title, f"timescale={FAKE_TIMESCALE.get(item, 1)}")
                t0 = time.time()
                p = subprocess.run(["node", str(HERE / "fake_agent.mjs"), "--module", MODULE[spec["page"]],
                                   "--behavior", behavior, "--url", url], capture_output=True, text=True,
                                   timeout=spec["timeout"])
                t_end = time.time()
                try:
                    said = json.loads(p.stdout.strip().splitlines()[-1])
                except (ValueError, IndexError):
                    said = {"ending": "failed", "error": (p.stderr or p.stdout)[-300:]}
                page = wait_finished(server, MODULE[spec["page"]], max(3, spec.get("settle", 2) / FAKE_TIMESCALE.get(item, 1) + 2))
                ok, valid = judge(spec, said["ending"], page, True, None)
                rec.update(behavior=behavior, query=url.split("?", 1)[1], start=t0, end=t_end,
                           wall_s=round(t_end - t0, 2), ending=said["ending"], agent_error=said.get("error"),
                           reset_ok=True, paused=None, oracle_ok=bool(page.get("ok")), ok=ok, valid=valid,
                           ax_check={"kind": "not checked in fake runs (selftest.mjs checks the tree)"},
                           page=page)
                write_page(out, rec)
                append(out, rec)
                print(json.dumps({k: rec.get(k) for k in ("label", "run", "seed", "wall_s", "ending", "ok", "valid")}),
                      flush=True)
    finally:
        server.close()


# ---------------------------------------------------------------- real agents (the desktop)

TARGET_WORDS = {  # checked against the driver's tree of the Chrome window before each real run
    "export.html": ["下载", "重试", "导出失败"],
    "whiteboard.html": ["矩形", "椭圆", "保存", "预算", "在这里画框"],
    "inbox.html": ["归档", "全选", "删除"],
}


def driver_tree(title: str) -> dict:
    """The accessibility tree of the one Chrome window titled `title`, read through the desktop driver.
    NOT VERIFIED on the real desktop: the SDK calls follow qa/live (calc_tree) and qa/local-model (list_windows)."""
    try:
        from computer_use import Computer
        with Computer() as c:
            wins = [w for w in c.list_windows(app_name="Google Chrome").windows if w.title == title]
            if len(wins) != 1:
                return {"ok": None, "error": f"{len(wins)} windows titled {title!r}"}
            return {"ok": True, "text": c.app(wins[0].app_id).read(view="tree").text}
    except Exception as e:  # recorded, not fatal: the headless check in selftest.mjs is the proof offline
        return {"ok": None, "error": f"{type(e).__name__}: {e}"[:300]}


def open_chrome(url: str, scratch: str, tag: str):
    profile = Path(scratch) / f"chrome-{tag}"
    shutil.rmtree(profile, ignore_errors=True)
    (profile / "Default").mkdir(parents=True)
    (profile / "Default" / "Preferences").write_text(json.dumps({"translate": {"enabled": False}}))
    return subprocess.Popen([CHROME, f"--user-data-dir={profile}", f"--app={url}", "--window-position=80,40",
                             f"--window-size={WINDOW[0]},{WINDOW[1]}", "--no-first-run", "--no-default-browser-check",
                             "--disable-features=Translate,TranslateUI", "--lang=zh-CN"],
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL), profile


def run_real_worker(a) -> None:
    """Runs inside the bridge venv: one bridge process for all items and runs of one configuration."""
    import bridge_task as bt  # qa/live: Bridge, answer_for, belongs, run_once (controls), ENDINGS

    out = Path(a.out)
    scratch = tempfile.mkdtemp(prefix="qa-demo-")
    label = a.agent
    bridge = bt.Bridge(out, label.replace("+", "-"), False, a.confirm)
    server = DemoServer().start()
    try:
        for item in a.items.split(","):
            spec = ITEMS[item]
            for n in range(a.runs + 1):
                seed = [int(s) for s in a.seeds.split(",")][n % len(a.seeds.split(","))]
                t_run = time.time()
                base = {"item": item, "agent": a.agent, "label": f"{a.agent}-{item}", "run": n, "cold": n == 0,
                        "seed": seed, "role": spec["role"], "model": os.environ.get("OPENSKYDIVE_MODEL")}
                if "control" in spec:
                    rec = bt.run_once(bridge, spec["control"], n, out, f"{label}-{item}", scratch, spec["timeout"], a.confirm)
                    rec.update(base)
                else:
                    rec = {**base, **run_real_once(bt, bridge, server, item, n, seed, out, scratch, a.confirm)}
                    write_page(out, rec)
                time.sleep(1.0)  # the proxy writes a call's line when its response has been passed on
                bad = model_check(out / "proxy.jsonl", t_run, time.time())
                if bad:
                    rec.update(valid=False, void=f"model check: {bad}")
                gone = None if bad else tool_gone(out / f"{label.replace('+', '-')}.bridge.stderr.log", a.agent)
                if gone:
                    rec.update(valid=False, void=f"capability check: {gone}")
                append(out, rec)
                print(json.dumps({k: rec.get(k) for k in ("label", "run", "seed", "wall_s", "ending", "ok", "valid", "asked", "void")}),
                      flush=True)
                if bad:
                    sys.exit(MODEL_INVALID)
                if gone:
                    sys.exit(CAPABILITY_INVALID)
                time.sleep(2)
    finally:
        bridge.close()
        server.close()
        shutil.rmtree(scratch, ignore_errors=True)


def tool_gone(stderr_log: Path, agent: str) -> str | None:
    """What the bridge said when the local model was not offered after all (jiuwen+local), or None."""
    if base_agent(agent) != "jiuwen+local" or not stderr_log.exists():
        return None
    with open(stderr_log, errors="replace") as f:
        line = next((l for l in f if "locate is not offered" in l), None)
    return line.strip()[:200] if line else None


def model_check(log: Path, t0: float, t1: float) -> str | None:
    """None when every model call in [t0, t1] was answered by the model asked for (model_proxy.py's model_ok),
    otherwise what was wrong."""
    if not log.exists():
        return None
    calls = [json.loads(x) for x in log.read_text().splitlines() if x.strip()]
    bad = [c for c in calls if t0 <= c.get("start", 0) <= t1 and c.get("model_ok") is False]
    if not bad:
        return None
    c = bad[0]
    return (f"{len(bad)} call(s); first: asked {c.get('model')!r}, answered {c.get('resp_model')!r}, "
            f"served by {c.get('served_by')!r}" + (f", {c['refused']}" if c.get("refused") else ""))


def run_real_once(bt, bridge, server, item, n, seed, out, scratch, confirm) -> dict:
    spec = ITEMS[item]
    task = MODULE[spec["page"]]
    server.reset()
    title = f"osd-demo {item} r{n} s{seed}"
    url = page_url(server, item, seed, title)
    chrome, profile = open_chrome(url, scratch, f"{item}-{n}")
    time.sleep(4.0)
    tree = driver_tree(title)
    found = [w for w in TARGET_WORDS[spec["page"]] if tree.get("text") and w in tree["text"]]
    ax = {"kind": "driver tree of the page's window", "ok": tree.get("ok") and not found, "found": found,
          "error": tree.get("error"), "tree_chars": len(tree.get("text") or "")}
    reset_ok = server.result(task).get("clicks") in ([], None) and not found
    while not bridge.q.empty():
        bridge.q.get_nowait()
    tag = f"demo-{item}-{n}"  # unique per item and run: a late event of the previous item is not this run's
    events, paused, questions = [], None, []
    t0 = time.time()
    start = {"type": "start", "task": tag, "text": spec["text"], "mode": "act"}
    ui = os.environ.get("OPENSKYDIVE_AGENT") == "jiuwen" and not os.environ.get("OPENSKYDIVE_LOCATE") \
        and not os.environ.get("DEMO_NO_WATCH")
    if ui:  # jiuwen+local: say this client can show the area mode's question with its picture
        start["ui"] = WATCH["ui"]
    hands = []
    bridge.send(start)
    deadline = t0 + spec["timeout"]
    while not events or events[-1]["ev"].get("type") not in bt.ENDINGS:
        left = deadline - time.time()
        if left <= 0:
            events.append({"t": time.time(), "ev": {"type": "timeout"}})
            bridge.send({"type": "stop", "task": tag})
            break
        try:
            t, line = bridge.q.get(timeout=left)
        except queue.Empty:
            continue
        try:
            ev = json.loads(line)
        except ValueError:
            continue
        if not isinstance(ev, dict) or not bt.belongs(ev, tag):
            continue
        events.append({"t": t, "ev": ev})
        if ev.get("type") == "hands" and ev.get("state") == "busy":
            # The area mode's "step the bar aside": there is no overlay bar here (the bridge is this script's own),
            # so nothing covers the window; answered at once, as the protocol asks, within the bridge's 1 s.
            bridge.send({"type": "hands_ready", "task": tag, "agreement": ev.get("agreement"), "ok": True})
            hands.append({"t": t, "agreement": ev.get("agreement")})
        reply = bt.answer_for(ev, confirm, tag)
        if reply is not None:
            questions.append(ev.get("question"))
            bridge.send(reply)
        if ev.get("type") == "paused" and paused is None:
            paused = ev.get("reason")
            bridge.send({"type": "stop", "task": tag})
            deadline = min(deadline, time.time() + 15)
    t_end = events[-1]["t"]
    page = wait_finished(server, task, spec.get("settle", 2))
    ending = events[-1]["ev"].get("type")
    ok, valid = judge(spec, ending, page, reset_ok, paused)
    chrome.terminate()
    shutil.rmtree(profile, ignore_errors=True)
    rec = {"query": url.split("?", 1)[1], "start": t0, "end": t_end, "wall_s": round(t_end - t0, 2), "ending": ending,
           "end_event": events[-1]["ev"], "n_events": len(events), "reset_ok": reset_ok, "paused": paused,
           "confirm": confirm, "asked": len(questions), "questions": questions, "oracle_ok": bool(page.get("ok")),
           "ok": ok, "valid": valid, "ax_check": ax, "page": page, "ui": start.get("ui"), "hands": hands}
    with open(out / f"{stamp(t0)}_{item}_r{n}.events.jsonl", "w") as f:
        for e in events:
            f.write(json.dumps(e, ensure_ascii=False) + "\n")
    return rec


def agent_env(agent: str, model: str, port: int, src: Path | None = None, watch: bool = True) -> dict:
    """The environment of one configuration: the model through model_proxy.py to OpenRouter, plus the jiuwen
    switches. NOT VERIFIED: the jiuwen switches follow feat/jiuwen-fast-path and feat/local-model-* as read
    before they were merged."""
    import run as live_run  # qa/live/run.py: driver_env (the computer-use driver's settings)

    env = live_run.driver_env({"OPENSKYDIVE_MODEL": model})
    for k in ("OPENSKYDIVE_AGENT", "OPENSKYDIVE_API_BASE", "OPENSKYDIVE_API_KEY", "ANTHROPIC_BASE_URL", "ANTHROPIC_API_KEY",
              KEY_VARIABLE, "QA_ANTHROPIC_BASE", "OPENSKYDIVE_LOCATE", "OPENSKYDIVE_LOCATE_PRELOAD", "OPENSKYDIVE_LOCATE_BACKEND"):
        env.pop(k, None)
    env.update(OPENSKYDIVE_PROVIDER="custom", OPENSKYDIVE_API_BASE=f"http://127.0.0.1:{port}/api/v1",
               OPENSKYDIVE_API_KEY=os.environ[KEY_VARIABLE])
    agent = base_agent(agent)
    if agent.startswith("jiuwen"):
        env["OPENSKYDIVE_AGENT"] = "jiuwen"
        env["OPENSKYDIVE_LOCATE"] = "off" if agent == "jiuwen" else ""
        if agent == "jiuwen+local":
            env.pop("OPENSKYDIVE_LOCATE")
            # Load the model when the agent is built (about 2 s), not at the first locate (about 4.5 s more), and
            # name the backend so the run says what it used (line 2b's advice for this Mac).
            env.update(OPENSKYDIVE_LOCATE_PRELOAD="1", OPENSKYDIVE_LOCATE_BACKEND="mlx")
            if watch and WATCH["switch"]:
                env[WATCH["switch"]] = WATCH["value"]
            if not watch:  # --no-watch: locate alone, the client does not offer the area mode's picture either
                env["DEMO_NO_WATCH"] = "1"
    if src is not None:  # the bridge of another checkout: it is imported first (the worker also runs from it)
        env["PYTHONPATH"] = os.pathsep.join(filter(None, [str(src / "bridge"), env.get("PYTHONPATH")]))
    return env


def checkouts(spec: str) -> dict[str, dict]:
    """--src agent=REF,...: a detached worktree per distinct commit, so each configuration's bridge comes from
    the branch or commit named (the branches themselves are not touched). Removed again by drop_checkouts."""
    found, made = {}, {}
    for part in filter(None, spec.split(",")):
        agent, ref = part.split("=", 1)
        sha = git("rev-parse", "--verify", ref + "^{commit}")
        if not sha:
            raise SystemExit(f"--src: {ref!r} is not a commit here")
        if sha not in made:
            path = Path(tempfile.mkdtemp(prefix=f"osd-demo-src-{sha[:7]}-"))
            r = subprocess.run(["git", "worktree", "add", "--detach", str(path), sha], cwd=REPO, capture_output=True, text=True)
            if r.returncode:
                raise SystemExit("--src: git worktree add failed: " + r.stderr.strip())
            made[sha] = path
        found[agent] = {"ref": ref, "commit": sha, "path": str(made[sha])}
    return found


def bases(src: dict, agents: list[str]) -> dict:
    """How each configuration's bridge commit relates to the first one's: the same, or it plus N commits on top."""
    first = next((src[a]["commit"] for a in agents if src.get(a)), None)
    rel = {}
    for agent in agents:
        c = (src.get(agent) or {}).get("commit")
        if not c or not first:
            continue
        if c == first:
            rel[agent] = "same commit"
        elif subprocess.run(["git", "merge-base", "--is-ancestor", first, c], cwd=REPO).returncode == 0:
            rel[agent] = f"{first[:9]} + {git('rev-list', '--count', f'{first}..{c}')} commits"
        else:
            rel[agent] = f"NOT on top of {first[:9]}"
    return rel


def drop_checkouts(found: dict) -> None:
    for path in {v["path"] for v in found.values()}:
        subprocess.run(["git", "worktree", "remove", "--force", path], cwd=REPO, capture_output=True)


def capability_problems(agent: str, found: dict, watch: bool = True) -> list[str]:
    """What is wrong with one configuration's probe (capability_probe.py) for what it is meant to show."""
    want = base_agent(agent)
    bad = list(found.get("errors") or [])
    if want == "default":
        if found.get("agent") != "default":
            bad.append(f"the agent is {found.get('agent')!r}, not the default one")
        return bad
    if found.get("agent") != "jiuwen":
        bad.append(f"the agent is {found.get('agent')!r}, not jiuwen")
    if not found.get("run_plan"):
        bad.append("run_plan is not among its tools")
    if want == "jiuwen" and found.get("locate"):
        bad.append(f"locate is on ({found['locate']}) though this configuration has it off")
    if want == "jiuwen+local":
        if not found.get("locate"):
            bad.append(f"locate is not offered: {found.get('locate_reason')}")
        if watch and not WATCH["probe"]:
            bad.append(f"{WATCH['tool']}: its probe is not filled in (WATCH in run_demo.py); --no-watch runs this "
                       "configuration without it")
        elif watch and not found.get("watch"):
            bad.append(f"{WATCH['tool']} is not among its tools" + (f": {'; '.join(found.get('watch_said') or [])}"
                                                                    if found.get("watch_said") else ""))
    return bad


def probe_capabilities(a, agent: str) -> dict:
    src = Path(a.src_checkouts[agent]["path"]) if agent in a.src_checkouts else REPO
    env = agent_env(agent, a.model, 1, src if agent in a.src_checkouts else None, not a.no_watch)
    probe = WATCH["probe"] if base_agent(agent) == "jiuwen+local" and not a.no_watch else None
    r = subprocess.run([a.bridge_python, str(HERE / "capability_probe.py"), probe or ""], capture_output=True, text=True,
                       cwd=src / "bridge", env=env, timeout=300)
    try:
        return json.loads(r.stdout.strip().splitlines()[-1])
    except (ValueError, IndexError):
        return {"errors": ["the probe gave no answer: " + (r.stderr.strip().splitlines() or ["?"])[-1][:200]]}


def preflight(a, agents) -> list[str]:
    problems = []
    if not os.environ.get(KEY_VARIABLE):  # presence only, never the value
        problems.append(f"{KEY_VARIABLE} is not set")
    if not Path(a.bridge_python).exists():
        problems.append(f"no bridge python at {a.bridge_python}")
    if not Path(CHROME).exists():
        problems.append("Google Chrome is not in /Applications")
    a.capabilities = {}
    for agent in agents:
        src = Path(a.src_checkouts[agent]["path"]) if agent in a.src_checkouts else REPO
        if Path(a.bridge_python).exists():  # the model this checkout's bridge uses when OPENSKYDIVE_MODEL is unset
            r = subprocess.run([a.bridge_python, "-c", "import openskydive_bridge.model_config as c; "
                                "print(c.DEFAULT_PROVIDER, c.DEFAULT_MODEL)"], capture_output=True, text=True, cwd=src / "bridge")
            a.bridge_defaults[agent] = r.stdout.strip() or "unknown: " + r.stderr.strip()[-120:]
        if Path(a.bridge_python).exists() and os.environ.get(KEY_VARIABLE):
            found = a.capabilities[agent] = probe_capabilities(a, agent)
            for why in capability_problems(agent, found, not a.no_watch):
                problems.append(f"{agent} (bridge {src.name}): {why}: this configuration would not show what it is "
                                "meant to, so nothing runs")
    return problems


# What means someone else is using the desktop right now, judged by what a process runs, not by what its command
# line mentions (a shell or a test that only names the bridge does not count):
#   a running bridge (python -m openskydive_bridge) and every process under it,
#   a desk script below run by python, or the openskydive CLI's `run` (qa/live's click benchmark),
#   the computer-use driver itself (an active driver session).
DESK_SCRIPTS = ("qa/live/run.py", "qa/live/e2e.py", "qa/live/smoke.py", "qa/live/diag_bridge.py", "qa/live/bridge_task.py",
                "qa/local-model/locate_bench.py", "qa/local-model/window_read.py", "qa/local-model/click_bench.py",
                "qa/demo/run_demo.py")
DRIVER = "/Contents/MacOS/computer-use-driver"
_PYTHON = re.compile(r"^(python[0-9.]*|Python)$")
IDLE_NEEDED = 8.0  # s without mouse or keyboard before the first run
SETTLE_MAX = 60.0  # s to wait for that before giving up


def idle_seconds() -> float | None:
    """The desktop's idle time (no mouse or keyboard), from IOKit's HIDIdleTime; no permission needed."""
    try:
        out = subprocess.run(["ioreg", "-c", "IOHIDSystem"], capture_output=True, text=True, timeout=5).stdout
    except (OSError, subprocess.SubprocessError):
        return None
    for line in out.splitlines():
        if "HIDIdleTime" in line:
            return int(line.rsplit("=", 1)[1].strip()) / 1e9
    return None


def desk_user(cmd: str) -> str | None:
    """Why this command line uses the desktop by itself (see DESK_SCRIPTS), or None."""
    at = re.search(re.escape(DRIVER) + r"(\s|$)", cmd)
    if at and cmd.startswith("/") and " -" not in cmd[:at.start()]:  # the driver's own executable, not a mention
        return "computer-use driver"
    tokens = cmd.split()
    if not tokens:
        return None
    exe = tokens[0].rsplit("/", 1)[-1]
    if exe == "openskydive" and len(tokens) > 1 and tokens[1] == "run":
        return "openskydive run"
    if not _PYTHON.match(exe):
        return None  # a shell, an editor, pytest's own runner...: mentioning a name is not using the desktop
    rest = tokens[1:]
    for i, t in enumerate(rest):
        if t == "-m":
            return "bridge" if i + 1 < len(rest) and rest[i + 1] == "openskydive_bridge" else None
        if t.startswith("-"):
            continue
        script = next((d for d in DESK_SCRIPTS if t == d or t.endswith("/" + d)), None)
        if script and "--dry-run" in rest:  # qa/local-model's benches: a stand-in desk and model, the screen untouched
            return None
        if script == "qa/demo/run_demo.py":  # offline (fake agents only) or a worker of this very suite: not the desktop
            agents = rest[rest.index("--agents") + 1] if "--agents" in rest[:-1] else ""
            if agents and all(x.startswith("fake") for x in agents.split(",")):
                return None
        return script
    return None


def busy_in(table: list[tuple[int, int, str]], me: int) -> list[str]:
    """Processes in (pid, ppid, command) that use the desktop, without this process, its ancestors and its own
    children; a process under a running bridge counts with it."""
    parent = {pid: ppid for pid, ppid, _ in table}

    def ancestors(pid):
        seen = []
        while pid in parent and pid not in seen and pid > 1:
            seen.append(pid)
            pid = parent[pid]
        return seen

    mine = set(ancestors(me))
    found, bridges = [], set()
    for pid, _, cmd in table:
        why = desk_user(cmd)
        if why == "bridge":
            bridges.add(pid)
    for pid, _, cmd in table:
        up = ancestors(pid)
        if pid in mine or me in up:
            continue
        why = desk_user(cmd) or ("under a bridge" if bridges & set(up[1:]) else None)
        if why:
            found.append(f"{pid} ({why}) {cmd}")
    return found


def busy_processes() -> list[str]:
    r = subprocess.run(["ps", "-axww", "-o", "pid=,ppid=,command="], capture_output=True, text=True)
    table = []
    for line in r.stdout.splitlines():
        parts = line.strip().split(None, 2)
        if len(parts) == 3 and parts[0].isdigit() and parts[1].isdigit():
            table.append((int(parts[0]), int(parts[1]), parts[2]))
    return busy_in(table, os.getpid())


def system_load() -> dict:
    """Load average and the processes using the most CPU right now (names only), for the report."""
    load = subprocess.run(["sysctl", "-n", "vm.loadavg"], capture_output=True, text=True).stdout.strip().strip("{} ")
    r = subprocess.run(["ps", "-axr", "-o", "pcpu=,comm="], capture_output=True, text=True)
    top = []
    for line in r.stdout.splitlines()[:6]:
        parts = line.strip().split(None, 1)
        if len(parts) == 2:
            top.append(f"{parts[1].rsplit('/', 1)[-1]} {parts[0]}%")
    return {"at": stamp(), "loadavg": load, "top_cpu": top, "cpus": os.cpu_count()}


def chrome_running() -> bool:
    return subprocess.run(["pgrep", "-x", "Google Chrome"], capture_output=True).returncode == 0


def desk_checks() -> list[str]:
    """Before taking the desktop: your Chrome has quit, nothing else is using the desktop, and you have let go
    of the mouse and keyboard (a countdown, then IDLE_NEEDED s of idle time, waiting up to SETTLE_MAX s)."""
    problems = []
    if chrome_running():
        problems.append("Google Chrome is running: quit it first (the task says 'in Google Chrome', and another "
                        "Chrome window could be taken for the page)")
    busy = busy_processes()
    if busy:
        problems.append("someone else is using the desktop: " + "; ".join(b[:120] for b in busy))
    if problems:
        return problems
    print(f"Taking the desktop: let go of the mouse and keyboard; starting after {IDLE_NEEDED:g} s without input.",
          flush=True)
    end = time.time() + SETTLE_MAX
    while True:
        idle = idle_seconds()
        if idle is None:
            return ["cannot read the desktop's idle time"]
        if idle >= IDLE_NEEDED:
            return []
        if time.time() > end:
            return [f"the mouse or keyboard was still in use after {SETTLE_MAX:g} s"]
        time.sleep(0.5)


def front_app() -> str | None:
    """The bundle id of the app in front, from lsappinfo (no permission needed)."""
    asn = subprocess.run(["lsappinfo", "front"], capture_output=True, text=True).stdout.strip()
    if not asn:
        return None
    info = subprocess.run(["lsappinfo", "info", "-only", "bundleid", asn], capture_output=True, text=True).stdout
    found = re.search(r'"CFBundleIdentifier"="([^"]+)"', info)
    return found[1] if found else None


def give_back(front: str | None) -> None:
    """After the last run: the app that was in front before the suite started is brought back in front."""
    if front:
        subprocess.run(["open", "-b", front], capture_output=True)
    print(f"DESKTOP RETURNED (桌面已归还): front app {front or 'unknown'} brought back", flush=True)


def run_real(a, agents, items, out: Path) -> int:
    problems = preflight(a, agents)
    if problems:
        meta = json.loads((out / "meta.json").read_text())
        meta.update(capabilities=getattr(a, "capabilities", {}), preflight=problems)
        (out / "meta.json").write_text(json.dumps(meta, indent=1, ensure_ascii=False))
        for p in problems:
            print("PREFLIGHT  " + p, file=sys.stderr)
        return 2
    meta_path = out / "meta.json"
    meta = json.loads(meta_path.read_text())
    meta["models"] = {ag: {"provider": PROVIDER, "model": a.model, "upstream": a.pin or "any",
                           "bridge_default": a.bridge_defaults.get(ag)} for ag in agents}
    meta["capabilities"] = {ag: a.capabilities.get(ag) for ag in agents}
    meta["watch"] = None if a.no_watch else (f"{WATCH['tool']} (with locate" + (", area mode too" if any(
        (c or {}).get("watch_region") for c in a.capabilities.values()) else ", control mode only") + ")")
    meta["export_note"] = EXPORT_NOTE  # watch_and_click clicks again and again; it does not wait for a change
    meta_path.write_text(json.dumps(meta, indent=1, ensure_ascii=False))
    problems = [] if a.no_desk_checks else desk_checks()
    if problems:
        for p in problems:
            print("DESK  " + p, file=sys.stderr)
        return 2
    import bridge_task as bt
    import run as live_run

    meta["load"] = {"before": system_load()}
    meta_path.write_text(json.dumps(meta, indent=1, ensure_ascii=False))
    front = front_app()

    port = live_run.free_port()
    proxy = subprocess.Popen([sys.executable, str(HERE / "model_proxy.py"), str(port), str(out / "proxy.jsonl"), a.model,
                              a.pin or ""])
    try:
        time.sleep(1.0)
        for agent in agents:
            src = Path(a.src_checkouts[agent]["path"]) if agent in a.src_checkouts else None
            # cwd is the bridge's checkout: `python -m openskydive_bridge` imports from the working directory first
            rc = subprocess.run([a.bridge_python, str(Path(__file__)), "--worker", "--agent", agent, "--items", ",".join(items),
                                 "--runs", str(a.runs), "--seeds", a.seeds, "--confirm", a.confirm, "--out", str(out)],
                                cwd=(src or REPO) / "bridge", env=agent_env(agent, a.model, port, src, not a.no_watch)).returncode
            if rc == CAPABILITY_INVALID:
                print(f"{agent}: the bridge said its tool was not offered after all; that run is void and the suite "
                      "stops here", file=sys.stderr)
                return CAPABILITY_INVALID
            if rc == MODEL_INVALID:
                print(f"{agent}: a run was not answered by {a.model}"
                      f"{' via ' + a.pin if a.pin else ''}; that run is void and the suite stops here", file=sys.stderr)
                return MODEL_INVALID
            if rc:
                print(f"{agent}: worker exited {rc}", file=sys.stderr)
    finally:
        proxy.send_signal(signal.SIGTERM)
        proxy.wait()
        give_back(front)
        meta = json.loads(meta_path.read_text())
        meta.setdefault("load", {})["after"] = system_load()
        meta_path.write_text(json.dumps(meta, indent=1, ensure_ascii=False))
    return 0


# ---------------------------------------------------------------- shared

def append(out: Path, rec: dict) -> None:
    with open(out / "runs.jsonl", "a") as f:
        f.write(json.dumps(rec, ensure_ascii=False) + "\n")


def write_page(out: Path, rec: dict) -> None:
    pages = out / "pages"
    pages.mkdir(exist_ok=True)
    name = f"{rec.get('agent', 'real')}_{rec['item']}_r{rec['run']}.json".replace(":", "-").replace("+", "-")
    (pages / name).write_text(json.dumps(rec.get("page") or {}, ensure_ascii=False, indent=1))


PRESETS = {
    # One pass tonight: three tasks and the calculator control, each configuration once, normal level, seed 12
    # (the export finishes after 18.9 s with a 4 s stall: long enough to show the wait).
    "tonight": dict(agents="default,jiuwen,jiuwen+local", items="export,whiteboard,inbox,calc", runs=0, seeds="12",
                    informal="单次、非正式数据"),
    # The demo: the same items, 1 cold + 1 warm run each (about half an hour on the desk).
    "demo": dict(agents="default,jiuwen,jiuwen+local", items="export,whiteboard,inbox,calc", runs=1, seeds="12",
                 informal=""),
    "full": dict(agents="default,jiuwen,jiuwen+local", items=",".join(ITEMS), runs=2, seeds="1,2,3", informal=""),
}
DEFAULTS = dict(agents="fake", items=",".join(ITEMS), runs=2, seeds="1,2,3", informal="")


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--preset", choices=PRESETS, help="tonight: one informal pass; demo: the same, 1 cold + 1 warm; "
                                                     "full: every item, 1 cold + 2 warm, 3 seeds. "
                                                     "Flags given as well override it")
    ap.add_argument("--agents")
    ap.add_argument("--items")
    ap.add_argument("--runs", type=int, help="warm runs after the cold one")
    ap.add_argument("--seeds")
    ap.add_argument("--src", default="", help="agent=REF,...: run that configuration's bridge from this branch or commit "
                                              "(a detached worktree, removed afterwards), e.g. default@pre18=2fcaf06. "
                                              f"A configuration not named runs {MAIN_REF}'s head, fetched at the start")
    ap.add_argument("--no-watch", action="store_true", help=f"run jiuwen+local without {WATCH['tool']} (the report says "
                                                            "so); needed until its switch is filled in")
    ap.add_argument("--no-desk-checks", action="store_true", help="skip the checks before taking the desktop (Chrome "
                                                                    "quit, nothing else running, you idle)")
    ap.add_argument("--informal", help="a label printed on top of the report (the tonight preset sets one)")
    ap.add_argument("--model", help="the cloud model for every real configuration, as OpenRouter names it, e.g. "
                                     "anthropic/claude-haiku-5.5 (the bridge's own default). Required, no fallback")
    ap.add_argument("--pin", default="anthropic", help="the OpenRouter upstream every call must be served by "
                                                       "(provider.order, no fallbacks); '' lets OpenRouter choose")
    ap.add_argument("--confirm", choices=("allow", "skip", "off"), default="allow",
                    help="how questions are answered (qa/live's --confirm); every question is counted either way")
    ap.add_argument("--bridge-python", default=str(REPO / "bridge/.venv/bin/python"))
    ap.add_argument("--out", default=None)
    ap.add_argument("--worker", action="store_true", help=argparse.SUPPRESS)
    ap.add_argument("--agent", help=argparse.SUPPRESS)
    a = ap.parse_args()
    for k, v in {**DEFAULTS, **(PRESETS.get(a.preset) or {})}.items():
        if getattr(a, k) is None:
            setattr(a, k, v)
    if a.worker:
        run_real_worker(a)
        return 0
    agents = a.agents.split(",")
    items = a.items.split(",")
    unknown = [i for i in items if i not in ITEMS] + [x for x in agents if base_agent(x) not in AGENTS_REAL and not x.startswith("fake")]
    if unknown:
        ap.error("unknown: " + ", ".join(unknown))
    if any(not x.startswith("fake") for x in agents) and not a.model:
        ap.error("--model is required for real runs, e.g. anthropic/claude-haiku-5.5")
    out = Path(a.out) if a.out else HERE / "results" / stamp()
    if (out / "runs.jsonl").exists():
        ap.error(f"{out} already holds results")
    out.mkdir(parents=True, exist_ok=True)
    real = [x for x in agents if not x.startswith("fake")]
    a.bridge_defaults = {}
    named = {part.split("=", 1)[0] for part in filter(None, a.src.split(","))}
    rest = [x for x in real if x not in named]
    if rest:  # every other real configuration: the head of main, fetched now
        r = subprocess.run(["git", "fetch", "-q", "origin", MAIN_REF.split("/", 1)[1]], cwd=REPO, capture_output=True, text=True)
        if r.returncode:
            ap.error(f"git fetch of {MAIN_REF} failed: {r.stderr.strip()[-200:]}")
    spec = ",".join(filter(None, [a.src] + [f"{x}={MAIN_REF}" for x in rest]))
    a.src_checkouts = checkouts(spec) if real and spec else {}
    meta = {"commit": git("rev-parse", "HEAD"), "dirty": bool(git("status", "--porcelain", "--", "qa", "bridge")),
            "agents": agents, "items": items, "runs": a.runs, "seeds": a.seeds, "model": a.model if real else None,
            "confirm": a.confirm, "started": stamp(), "preset": a.preset, "informal": a.informal,
            "bridge_src": {ag: ({k: v for k, v in a.src_checkouts[ag].items() if k != "path"} if ag in a.src_checkouts
                                else ({"ref": "this checkout", "commit": git("rev-parse", "HEAD")} if ag in real else None))
                           for ag in agents}}
    meta["bridge_base"] = bases(meta["bridge_src"], agents)
    meta["provider"] = PROVIDER if real else None
    meta["upstream"] = (a.pin or "any") if real else None
    (out / "meta.json").write_text(json.dumps(meta, indent=1, ensure_ascii=False))
    rc = 0
    for agent in agents:
        if agent.startswith("fake"):
            run_fake(agent, items, a.runs, [int(s) for s in a.seeds.split(",")], out)
    if real:
        try:
            rc = run_real(a, real, items, out)
        finally:
            drop_checkouts(a.src_checkouts)
    if not (out / "runs.jsonl").exists():
        print(f"no runs recorded in {out}", file=sys.stderr)
        return rc or 2
    rc2 = subprocess.run([sys.executable, str(HERE / "summarize_demo.py"), str(out)]).returncode
    return rc or rc2


if sys.platform != "darwin":  # Windows and Linux: demo_platform.py replaces the macOS-only pieces; macOS is unchanged
    import demo_platform  # noqa: E402
    demo_platform.install(sys.modules[__name__])

if __name__ == "__main__":
    sys.exit(main())
