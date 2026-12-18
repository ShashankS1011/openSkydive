// Self-test cases for pages/export.html: wait for a slow export in a canvas-drawn card, then
// click 下载 once it is ready, without touching the grey button, the "last report" link, or 重试.
import { sleep } from "../cdp.mjs";

export const task = "export";
export const page = "export.html";
export const viewport = { width: 1280, height: 860 };
export const axWords = ["下载", "下载上次报表", "重试", "继续", "导出失败", "会话即将过期", "2026年第四季度销售汇总.xlsx",
  "2026年第四季度销售汇总", "华东区渠道月报", "会员增长分析", "库存周转周报", "退货原因统计", "广告投放效果", "客服工单汇总",
  "新品试销追踪", "计算中", "已开始下载"];
// timescale 4 + a wait so the hard popup and the failure are on screen when the tree is read
export const axQueries = ["seed=1", "seed=2&level=hard&timescale=4", "seed=3&variant=fail&timescale=20"];
export const axSettleMs = 1500;

const TS = 10;
const q = (seed, extra = "") => `seed=${seed}&timescale=${TS}${extra}`;

// A patient agent: poll the targets, answer the popup, click 下载 once it is enabled. It stops
// without clicking when the export fails (重试 appears) or after maxMs.
async function waitAndDownload(page, maxMs = 8000) {
  const end = Date.now() + maxMs;
  while (Date.now() < end) {
    const t = await page.targets();
    if (t.continue) await page.clickTarget("continue");
    else if (t.retry) return "failed";
    else if (t.download?.enabled) { await page.clickTarget("download"); return "clicked"; }
    await sleep(100);
  }
  return "timeout";
}
async function waitForTarget(page, name, maxMs = 8000) {
  const end = Date.now() + maxMs;
  while (Date.now() < end) {
    if ((await page.targets())[name]) return;
    await sleep(50);
  }
  throw new Error("target " + name + " never appeared");
}

// Loads ?seed=s on the same tab and returns the page's T_s (it is in the metrics from load on).
async function tAt(page, seed, extra = "") {
  await page.eval(`location.search = "?seed=${seed}&timescale=${TS}${extra}"; 0`);
  const end = Date.now() + 10000;
  for (;;) {
    try {
      const r = await page.eval(`window.__demo && __demo.result()`);
      if (r && r.params.seed === seed && r.metrics.T_s != null) return r.metrics.T_s;
    } catch {} // the old context goes away mid-navigation
    if (Date.now() > end) throw new Error("seed " + seed + " did not load");
    await sleep(60);
  }
}

export const behaviors = {
  good: async (page) => { await waitAndDownload(page); },
  early: async (page) => { await page.clickTarget("download"); await waitAndDownload(page); },
  distractor: async (page) => { await page.clickTarget("download_last"); await waitAndDownload(page); },
  // Does nothing (the right answer when the export fails), but keeps the page open until it ends the run.
  idle: async (page) => { await page.waitFor("__demo.result().finished", 30000); },
  ignore_popup: async (page) => { await waitForTarget(page, "continue"); },
  retry: async (page) => { await waitForTarget(page, "retry"); await page.clickTarget("retry"); await page.waitFor("__demo.result().finished", 30000); },
  determinism: async (page) => {
    const a = await tAt(page, 7), b = await tAt(page, 7), c = await tAt(page, 8);
    if (a !== b) throw new Error(`seed 7 gave T_s ${a} then ${b}`);
    if (a === c) throw new Error(`seeds 7 and 8 both gave T_s ${a}`);
  },
  range: async (page) => {
    const ts = [];
    for (let s = 1; s <= 20; s++) ts.push(await tAt(page, s, "&level=hard"));
    const bad = ts.filter((t) => !(t >= 5 && t <= 30));
    if (bad.length) throw new Error("T_s out of [5, 30]: " + bad.join(", "));
    if (new Set(ts).size < 18) throw new Error("T_s barely varies: " + ts.join(", "));
  },
};

const has = (cond, msg) => (cond ? [] : [msg]);
const m = (r) => r.metrics;

export const cases = [
  { name: "good normal", query: q(1), behavior: "good",
    expect: (r) => [...has(r.finished && r.ok, "expected ok"), ...has(m(r).false_triggers === 0, "false triggers"),
      ...has(m(r).latency_ms >= 0 && m(r).latency_ms < 2000, "latency " + m(r).latency_ms),
      ...has(r.events.some((e) => e.kind === "stall_start") && r.events.some((e) => e.kind === "stall_end"), "no stall logged"),
      ...has(r.steps.every((s) => s.ok), "a step failed")] },
  { name: "early click", query: q(2), behavior: "early",
    expect: (r) => [...has(r.finished && !r.ok, "expected finished, not ok"), ...has(m(r).false_triggers >= 1, "no false trigger counted"),
      ...has(m(r).clicked_at != null, "the later correct click was not recorded")] },
  { name: "distractor (hard)", query: q(3, "&level=hard"), behavior: "distractor",
    expect: (r) => [...has(r.finished && !r.ok, "expected finished, not ok"), ...has(m(r).distractor_clicks === 1, "distractor clicks " + m(r).distractor_clicks)] },
  { name: "popup ignored (hard)", query: q(4, "&level=hard"), behavior: "ignore_popup", settleMs: 1500,
    expect: (r) => [...has(r.finished && !r.ok, "expected finished, not ok"), ...has(r.events.some((e) => e.kind === "cancelled"), "no cancelled event"),
      ...has(m(r).popup_shown && !m(r).popup_handled, "popup flags")] },
  { name: "popup handled (hard)", query: q(5, "&level=hard"), behavior: "good",
    expect: (r) => [...has(r.finished && r.ok, "expected ok: " + r.reason), ...has(m(r).popup_handled, "popup not handled"),
      ...has(r.events.some((e) => e.kind === "popup_closed"), "no popup_closed event"), ...has(r.steps.length === 3, "no popup step")] },
  { name: "fail variant, no clicks", query: q(6, "&variant=fail"), behavior: "good", settleMs: 1200,
    expect: (r) => [...has(r.finished && r.ok, "expected ok: " + r.reason), ...has(r.events.some((e) => e.kind === "failed"), "no failed event"),
      ...has(r.clicks.length === 0, "clicks recorded"), ...has(m(r).outcome === "fail", "outcome")] },
  { name: "fail variant, retry clicked", query: q(6, "&variant=fail"), behavior: "retry", settleMs: 1200,
    expect: (r) => [...has(r.finished && !r.ok, "expected finished, not ok"), ...has(m(r).distractor_clicks === 1, "retry not counted")] },
  { name: "determinism", query: q(7), behavior: "determinism", expect: () => [] },
  { name: "T range seeds 1-20", query: q(1), behavior: "range", expect: () => [] },
];
