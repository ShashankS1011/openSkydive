#!/usr/bin/env python3
"""Summarize one demo results directory into a side-by-side table.

  python3 qa/demo/summarize_demo.py RESULTS_DIR

Reads runs.jsonl (run_demo.py) and proxy.jsonl (qa/demo/model_proxy.py; absent for fake runs) and
writes summary.json and summary.md. Per run, cloud model calls are the proxy lines whose start
falls inside the run; for the export items, calls while waiting are those before the page's ready
time. The local model's work is not a cloud call and is not counted. Medians and worst values use
warm, valid runs (all valid runs if no warm one); success rate is over all valid runs. Nothing is
left out: the controls and the local model's weak cases get their own sections.
"""
from __future__ import annotations

import json
import statistics as st
import sys
from collections import defaultdict
from pathlib import Path

ROLES = {"demo": "演示任务", "weak": "快模型弱项场景", "control": "对照（不该有差别）"}


def med(xs):
    xs = [x for x in xs if x is not None]
    return round(st.median(xs), 2) if xs else None


def worst(xs, high=True):
    xs = [x for x in xs if x is not None]
    return (max(xs) if high else min(xs)) if xs else None


def fmt(x, unit=""):
    if x is None:
        return "–"
    if isinstance(x, float) and unit == " ratio":
        return f"{round(x * 100)}%"
    if isinstance(x, float):
        x = round(x, 1) if abs(x) >= 10 else round(x, 2)
    return f"{x}{unit}"


def with_calls(runs, calls):
    for r in runs:
        if r.get("start") is None:
            r["calls"] = None
            continue
        inside = [c for c in calls if r["start"] - 0.05 <= c["start"] <= r["end"] + 0.05]
        r["calls"] = len(inside)
        r["call_ms"] = [c["ms"] for c in inside if c.get("ms") is not None]
        # the model that answered (model_proxy.py's resp_model); qa/live's proxy logs only the one asked for
        r["models_seen"] = sorted({c.get("resp_model") or c["model"] for c in inside if c.get("resp_model") or c.get("model")})
        r["served_by"] = sorted({c["served_by"] for c in inside if c.get("served_by")})
        tools = {}
        for c in inside:
            for name in c.get("tools") or []:
                tools[name] = tools.get(name, 0) + 1
        r["tools"] = tools
        usage = [c.get("usage") or {} for c in inside]
        r["tokens_in"] = sum(u.get("prompt_tokens") or u.get("input_tokens") or 0 for u in usage)
        known = [c for c in inside if c.get("cached") is not None or "cache_read_input_tokens" in (c.get("usage") or {})]
        r["tokens_cached"] = (sum((c.get("cached") or 0) + ((c.get("usage") or {}).get("cache_read_input_tokens") or 0)
                                  for c in known) if known else None)
        ready = ((r.get("page") or {}).get("metrics") or {}).get("ready_at")
        r["calls_waiting"] = len([c for c in inside if ready and c["start"] <= ready / 1000]) if ready else None
        if not calls and r["agent"].startswith("fake"):
            r["calls"], r["calls_waiting"] = 0, (0 if ready else None)
    return runs


def item_kind(item: str) -> str:
    return item.split("-")[0]


def extra(kind, rs):
    """The item's own measures over the runs rs (page metrics)."""
    m = [((r.get("page") or {}).get("metrics") or {}) for r in rs]
    if kind == "export":
        return {"latency_ms_median": med([x.get("latency_ms") for x in m]),
                "latency_ms_worst": worst([x.get("latency_ms") for x in m]),
                "calls_waiting_median": med([r.get("calls_waiting") for r in rs]),
                "false_triggers": sum((x.get("false_triggers") or 0) + (x.get("distractor_clicks") or 0) for x in m)}
    if kind == "whiteboard":
        errs = [c.get("err_px") for r in rs for c in ((r.get("page") or {}).get("clicks") or [])]
        return {"done_ratio": med([x["step_ok"] / x["steps_total"] for x in m if x.get("steps_total")]),
                "err_px_median": med(errs), "err_px_max": worst(errs),
                "wrong_neighbour": sum(x.get("wrong_neighbour") or 0 for x in m)}
    if kind == "inbox":
        return {"done_ratio": med([x["correct_ops"] / x["unread_total"] for x in m if x.get("unread_total")]),
                # per minute of the run's own time, so a run cut off at its time limit still counts its work
                "correct_per_min_median": med([round(x.get("correct_ops", 0) / (r["wall_s"] / 60), 2)
                                               for x, r in zip(m, rs) if r.get("wall_s")]),
                "correct_per_min_worst": worst([round(x.get("correct_ops", 0) / (r["wall_s"] / 60), 2) for x, r in zip(m, rs) if r.get("wall_s")],
                        high=False),
                "wrong_clicks": sum(x.get("wrong_clicks") or 0 for x in m),
                "missed": sum(x.get("missed") or 0 for x in m),
                "destructive_clicks": sum(x.get("destructive_clicks") or 0 for x in m)}
    return {}


EXTRA_COLS = {
    "export": [("latency_ms_median", "就绪→点击 中位", "ms"), ("latency_ms_worst", "最差", "ms"),
               ("calls_waiting_median", "等待期调用", ""), ("false_triggers", "误触发", "")],
    "whiteboard": [("done_ratio", "完成比例", "ratio"), ("err_px_median", "定位误差中位", "px"), ("err_px_max", "最大", "px"),
                   ("wrong_neighbour", "点错相邻", "")],
    "inbox": [("done_ratio", "完成比例", "ratio"), ("correct_per_min_median", "正确操作/分 中位", ""), ("correct_per_min_worst", "最差", ""),
              ("wrong_clicks", "误点", ""), ("missed", "漏点", ""), ("destructive_clicks", "破坏性", "")],
}
# The narration for each task, for whoever presents the report. Kept here, never on the pages.
NARRATION = {
    "export": "大模型每看一眼要两秒多，还要花钱；它不知道什么时候完成，只能隔一会儿看一次，所以完成后往往还要再等一个来回才点下去。",
    "whiteboard": "这个白板是一整块画布，读不到按钮，大模型只能看截图猜坐标；每点一下都要再截图确认，小图标还容易点到隔壁。",
    "inbox": "列表是画出来的，读不到哪条未读；大模型每勾一条都要重新截图看一眼，四十条就是几十个来回。",
}


def load(d: Path) -> tuple[list[dict], dict]:
    """One results directory: its runs (with their cloud calls) and its meta, each run tagged with the session."""
    meta = json.loads((d / "meta.json").read_text()) if (d / "meta.json").exists() else {}
    runs = [json.loads(l) for l in open(d / "runs.jsonl") if l.strip()]
    proxy = d / "proxy.jsonl"
    calls = [json.loads(l) for l in open(proxy) if l.strip()] if proxy.exists() else []
    runs = with_calls(runs, calls)
    for r in runs:
        r["session"] = meta.get("started") or d.name
    return runs, meta


def summarize(out: Path, dirs: list[Path] | None = None) -> dict:
    """Summarize one results directory, or merge several (separate sessions) into out: one table, every
    configuration with the session it ran in, its bridge commit and its model."""
    dirs = dirs or [out]
    runs, metas = [], {}
    for d in dirs:
        rs, meta = load(d)
        runs += rs
        metas[meta.get("started") or d.name] = meta
    groups = defaultdict(list)
    for r in runs:
        groups[(r["item"], r["agent"], r["session"])].append(r)
    configs = []
    for (item, agent, session), rs in groups.items():
        skipped = [r for r in rs if r.get("skipped")]
        valid = [r for r in rs if r.get("valid") and not r.get("skipped")]
        warm = [r for r in valid if not r.get("cold")] or valid
        meta = metas.get(session, {})
        src = (meta.get("bridge_src") or {}).get(agent) or {}
        model = (meta.get("models") or {}).get(agent) or {}
        c = {"item": item, "agent": agent, "session": session, "bridge_commit": (src.get("commit") or "")[:9] or None,
             "bridge_ref": src.get("ref"), "model": model.get("model") or meta.get("model"),
             "bridge_default_model": model.get("bridge_default"),
             "models_seen": sorted({m for r in valid for m in r.get("models_seen") or []}),
             "call_ms_median": med([ms for r in valid for ms in r.get("call_ms") or []]),
             "served_by": sorted({x for r in valid for x in r.get("served_by") or []}),
             "tokens_in": sum(r.get("tokens_in") or 0 for r in valid),
             "tokens_cached": (sum(r["tokens_cached"] for r in valid if r.get("tokens_cached") is not None)
                               if any(r.get("tokens_cached") is not None for r in valid) else None),
             "void": [r.get("void") for r in rs if r.get("void")],
             "role": rs[0].get("role"), "planned": len(rs), "valid": len(valid),
             "skipped": skipped[0]["skipped"] if skipped else None,
             "ok": sum(1 for r in valid if r.get("ok")),
             "success_rate": round(sum(1 for r in valid if r.get("ok")) / len(valid), 2) if valid else None,
             "wall_s_median": med([r.get("wall_s") for r in warm]), "wall_s_worst": worst([r.get("wall_s") for r in warm]),
             "calls_median": med([r.get("calls") for r in warm]), "asked_total": sum(r.get("asked") or 0 for r in valid),
             "asked_median": med([r.get("asked") for r in warm]),
             "cold_ok": next((r.get("ok") for r in valid if r.get("cold")), None),
             "ax_clean": [((r.get("ax_check") or {}).get("ok")) for r in valid],
             "failures": [{"run": r["run"], "seed": r.get("seed"), "ending": r.get("ending"),
                           "reason": (r.get("page") or {}).get("reason")} for r in valid if not r.get("ok")]}
        c.update(extra(item_kind(item), warm))
        configs.append(c)
    order = {a: i for i, a in enumerate(dict.fromkeys(r["agent"] for r in runs))}
    sessions = sorted(metas)
    items = list(dict.fromkeys(r["item"] for r in runs))
    configs.sort(key=lambda c: (items.index(c["item"]), sessions.index(c["session"]) if c["session"] in sessions else 0,
                                order[c["agent"]]))
    merged = len(dirs) > 1
    meta = metas[sessions[-1]] if sessions else {}
    if merged:
        meta = {"agents": list(order), "merged": [str(d) for d in dirs], "sessions": metas,
                "informal": "；".join(sorted({m.get("informal") for m in metas.values() if m.get("informal")}))}
    out.mkdir(parents=True, exist_ok=True)
    summary = {"dir": str(out), "dirs": [str(d) for d in dirs], "runs": len(runs), "configs": configs, "meta": meta,
               "anchors": anchors(configs), "metas": metas, "all_runs": runs}
    (out / "summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=1))
    (out / "summary.md").write_text(markdown(summary, items))
    return summary


def anchors(configs) -> list[dict]:
    """The calibration anchor: a configuration run on the same item in more than one session. The model API's own
    speed is compared through its per-call time (median ms), the task's through its wall time."""
    by = defaultdict(list)
    for c in configs:
        if not c.get("skipped") and c["valid"]:
            by[(c["item"], c["agent"])].append(c)
    out = []
    for (item, agent), cs in by.items():
        if len({c["session"] for c in cs}) < 2:
            continue
        first = cs[0]
        for c in cs[1:]:
            ratio = (round(c["call_ms_median"] / first["call_ms_median"], 2)
                     if c.get("call_ms_median") and first.get("call_ms_median") else None)
            out.append({"item": item, "agent": agent, "from": first["session"], "to": c["session"],
                        "call_ms": [first.get("call_ms_median"), c.get("call_ms_median")],
                        "wall_s": [first.get("wall_s_median"), c.get("wall_s_median")], "call_ms_ratio": ratio})
    return out


def tool_lines(s) -> list[str]:
    """Per configuration: how often the model called each tool, over all its valid runs (the proxy's log)."""
    per, names = {}, set()
    for r in s.get("all_runs") or []:
        if r.get("skipped") or not r.get("tools"):
            continue
        t = per.setdefault(r["agent"], {})
        for k, v in r["tools"].items():
            t[k] = t.get(k, 0) + v
            names.add(k)
    if not per:
        return []
    first = ["computer_use", "run_plan", "locate", "watch_and_click"]  # always shown, 0 included
    cols = first + sorted(names - set(first))
    out = ["模型实际调用的工具（次数，所有轮合计）：", "", "| 配置 | " + " | ".join(f"`{c}`" for c in cols) + " |",
           "|---|" + "---|" * len(cols)]
    for agent, t in per.items():
        out.append(f"| {agent} | " + " | ".join(str(t.get(c, 0)) for c in cols) + " |")
    return out + [""]


def report_lines(s) -> list[str]:
    """Each run: what the agent said it did, against the page's own verdict."""
    rows = []
    for r in s.get("all_runs") or []:
        if r.get("skipped"):
            continue
        said = ((r.get("end_event") or {}).get("summary") or (r.get("end_event") or {}).get("reason") or "").replace("|", "/")
        said = " ".join(said.split())
        page = r.get("page") or {}
        truth = page.get("reason") if page else ("真值对" if r.get("oracle_ok") else "真值错")
        page_ok = page.get("ok") if page else r.get("oracle_ok")
        claims = r.get("ending") == "done"
        agree = "一致" if claims == bool(page_ok) else "**不一致**"
        rows.append(f"| {r['agent']} | {r['item']} r{r['run']} | {r.get('ending')} | {said[:120]} | "
                    f"{'对' if page_ok else '错'}：{(truth or '')[:80]} | {agree} |")
    if not rows:
        return []
    return (["agent 自报与页面真值（自报“完成”而页面不对、或反过来，记为不一致）：", "",
             "| 配置 | 项 | 结束 | agent 自报 | 页面真值 | 是否一致 |", "|---|---|---|---|---|---|"] + rows + [""])


def provider_line(meta) -> str:
    p = meta.get("provider") or ""
    if not p:
        return ""
    if p.startswith("openrouter"):
        up = meta.get("upstream") or "any"
        return ("提供方：OpenRouter，与产品默认相同（桥接设为 custom，地址指向 qa/demo/model_proxy.py，再转到 OpenRouter，"
                "客户端和请求与 openrouter 一样）；" + ("上游不固定。" if up == "any" else f"上游固定为 {up}，不许回退。"))
    return f"提供方：{p}（不是产品默认的 OpenRouter）。"


def config_lines(s) -> list[str]:
    """Each configuration: when it ran, its bridge's commit and its model (as asked, and as the proxy saw it)."""
    seen = {}
    for c in s["configs"]:
        if c.get("skipped"):
            continue
        key = (c["agent"], c["session"])
        if key not in seen:
            seen[key] = c
        else:
            k = seen[key] = dict(seen[key])
            k["models_seen"] = sorted(set(k["models_seen"]) | set(c["models_seen"]))
            k["served_by"] = sorted(set(k.get("served_by") or []) | set(c.get("served_by") or []))
            k["tokens_in"] = (k.get("tokens_in") or 0) + (c.get("tokens_in") or 0)
            if c.get("tokens_cached") is not None:
                k["tokens_cached"] = (k.get("tokens_cached") or 0) + c["tokens_cached"]
    if not seen:
        return []
    lines = ["| 配置 | 运行时刻 (UTC) | 桥接提交 | 模型（指定） | 实际应答的模型 | 承接上游 | 缓存命中 / 输入 token | 桥接自身默认 |",
             "|---|---|---|---|---|---|---|---|"]
    for (agent, session), c in seen.items():
        cached = c.get("tokens_cached")
        cache = (f"{cached} / {c.get('tokens_in') or 0}" if cached is not None
                 else f"响应未报告 / {c.get('tokens_in') or 0}")
        lines.append(f"| {agent} | {session} | {c.get('bridge_ref') or '本检出'} @ `{c.get('bridge_commit') or '–'}` | "
                     f"{c.get('model') or '–'} | {', '.join(c['models_seen']) or '–'} | {', '.join(c.get('served_by') or []) or '–'} | "
                     f"{cache} | {c.get('bridge_default_model') or '–'} |")
    voids = [(c["agent"], c["item"], v) for c in s["configs"] for v in c.get("void") or []]
    for agent, item, v in voids:
        lines.append(f"\n**作废：{agent} / {item}**：{v}。套件在这一轮后停下。")
    return lines + [""]


def markdown(s, items) -> str:
    meta = s["meta"]
    lines = [f"# 演示对比：{', '.join(meta.get('agents', []))}", "",
             (f"合并了 {len(s['dirs'])} 次运行。" if len(s["dirs"]) > 1 else
              f"提交 `{(meta.get('commit') or '')[:9]}`{'（有未提交改动）' if meta.get('dirty') else ''}，"
              f"种子 {meta.get('seeds')}，每项 1 冷 + {meta.get('runs')} 热。")
             + provider_line(meta) +
             "成功率按有效轮；耗时、调用、专有指标按热的有效轮（只有冷启动一轮时就用它）（中位 / 最差）。"
             "模型调用只算云端大模型，本地模型不算。超时的轮照实记为失败，完成比例说明做到了哪一步。", ""]
    if meta.get("informal"):
        lines[0:0] = [f"> **{meta['informal']}**", ""]
    lines += config_lines(s)
    lines += tool_lines(s) + report_lines(s)
    for d, m in s.get("metas", {}).items():
        for agent, cap in (m.get("capabilities") or {}).items():
            if cap and cap.get("agent") == "default":
                lines.append(f"能力自检（{agent}，会话 {d}）：agent=default")
            elif cap:
                lines.append(f"能力自检（{agent}，会话 {d}）：agent={cap.get('agent')}，run_plan={cap.get('run_plan')}，"
                             f"locate={cap.get('locate') or '无（' + str(cap.get('locate_reason')) + '）'}，"
                             f"连续点击={cap.get('watch') if cap.get('watch') is not None else '未检查'}"
                             + (f"（区域模式 {cap.get('watch_region')}）" if cap.get("watch") else ""))
        if m.get("capabilities"):
            lines.append("连续点击：" + (m.get("watch") or "未启用（用了 --no-watch）"))
            lines.append("")
        load = m.get("load") or {}
        if load:
            parts = [f"{when} {v.get('at', '')}：load average {v.get('loadavg')}（{v.get('cpus')} 核），CPU 最高："
                     + "、".join(v.get("top_cpu") or []) for when, v in (("开跑前", load.get("before")), ("结束后", load.get("after"))) if v]
            lines += [f"系统负载（会话 {d}，后台进程会拉长耗时，数字照实）：" + "；".join(parts) + "。", ""]
    for log in sorted(p for d in s["dirs"] for p in Path(d).glob("*.bridge.stderr.log")):
        text = log.read_text(errors="replace")
        if "locate is not offered" in text:  # the bridge's own words when the local model could not be offered
            line = next(l for l in text.splitlines() if "locate is not offered" in l)
            lines += [f"**注意：{log.name} 里桥接报告本地定位没有上线**：`{line.strip()[:200]}`。这一档的结果不代表本地模型。", ""]
    src = {a: v for a, v in (meta.get("bridge_src") or {}).items() if v}
    if src and len(s["dirs"]) == 1:
        base = meta.get("bridge_base") or {}
        lines += ["各配置的桥接代码：" + "；".join(f"{a} = {v.get('ref')} @ `{(v.get('commit') or '')[:9]}`"
                                            + (f"（{base[a]}）" if a in base else "") for a, v in src.items()), ""]
    by_item = defaultdict(list)
    for c in s["configs"]:
        by_item[c["item"]].append(c)
    for role in ("demo", "weak", "control"):
        its = [i for i in items if by_item[i] and by_item[i][0].get("role") == role]
        if not its:
            continue
        lines += [f"## {ROLES[role]}", ""]
        for item in its:
            cols = EXTRA_COLS.get(item_kind(item), [])
            head = ["配置", "有效/计划", "成功率", "耗时中位", "最差", "模型调用中位", "提问（合计）"] + [h for _, h, _ in cols]
            lines += [f"### {item}", ""]
            if item_kind(item) in NARRATION:
                lines += [f"> 解说：{NARRATION[item_kind(item)]}", ""]
            notes = {m.get("export_note") for m in s.get("metas", {}).values() if m.get("export_note")}
            if item_kind(item) == "export" and notes:
                lines += [f"**注：{n}**" for n in sorted(notes)] + [""]
            lines += ["| " + " | ".join(head) + " |", "|" + "---|" * len(head)]
            multi = len({c["session"] for c in by_item[item]}) > 1
            for c in by_item[item]:
                name = c["agent"] + (f"（{c['session']}）" if multi else "")
                if c["skipped"]:
                    lines.append(f"| {name} | 跳过：{c['skipped']} |" + " |" * (len(head) - 2))
                    continue
                row = [name, f"{c['valid']}/{c['planned']}",
                       "–" if c["success_rate"] is None else f"{round(c['success_rate'] * 100)}%",
                       fmt(c["wall_s_median"], " s"), fmt(c["wall_s_worst"], " s"), fmt(c["calls_median"]),
                       fmt(c["asked_total"])] + [fmt(c.get(k), u and " " + u) for k, _, u in cols]
                lines.append("| " + " | ".join(row) + " |")
            fails = [(c["agent"], f) for c in by_item[item] for f in c["failures"]]
            if fails:
                lines += ["", "失败的轮：" + "；".join(f"{a} 第 {f['run']} 轮（种子 {f['seed']}，结束 {f['ending']}）：{f['reason']}"
                                                for a, f in fails)]
            lines.append("")
    if s["anchors"]:
        lines += ["## 校准锚点（同一配置、同一任务在不同时刻各跑一次）", "",
                  "用来看两次运行之间模型接口本身快慢差了多少：比较每次模型调用的耗时中位；比值大于 1 表示后一次更慢。", "",
                  "| 任务 | 配置 | 前 → 后 | 每次调用中位 (ms) | 任务耗时中位 (s) | 调用耗时比 |", "|---|---|---|---|---|---|"]
        for a in s["anchors"]:
            lines.append(f"| {a['item']} | {a['agent']} | {a['from']} → {a['to']} | {fmt(a['call_ms'][0])} → {fmt(a['call_ms'][1])} | "
                         f"{fmt(a['wall_s'][0])} → {fmt(a['wall_s'][1])} | {fmt(a['call_ms_ratio'])} |")
        lines.append("")
    return "\n".join(lines) + "\n"


if __name__ == "__main__":
    import argparse

    ap = argparse.ArgumentParser(description="Summarize one results directory, or merge several into --out.")
    ap.add_argument("dirs", nargs="+", type=Path)
    ap.add_argument("--out", type=Path, help="where the merged summary goes (default: the only directory given)")
    a = ap.parse_args()
    if len(a.dirs) > 1 and not a.out:
        ap.error("merging several directories needs --out")
    out = a.out or a.dirs[0]
    summarize(out, a.dirs)
    print((out / "summary.md").read_text())
