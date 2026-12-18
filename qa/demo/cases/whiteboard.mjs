// Self-test cases for pages/whiteboard.html: scripted fake agents that act only through the
// page's target rects and trusted CDP input, and what the page's verdict must say about each.
import { dirname, join } from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";
import { openPage } from "../cdp.mjs";

const HERE = dirname(fileURLToPath(import.meta.url));

export const task = "whiteboard";
export const page = "whiteboard.html";
export const viewport = { width: 1280, height: 860 };
export const axWords = ["选择", "手形", "矩形", "椭圆", "箭头", "文字", "便签", "黑", "红", "橙", "蓝", "绿",
  "保存", "在这里画框", "预算", "预算草稿", "排期", "风险", "招聘", "复盘", "周报", "评审", "上线", "需求"];
export const axQueries = ["seed=1&level=normal", "seed=1&level=hard"];

const ctr = (r) => ({ x: r.x + r.w / 2, y: r.y + r.h / 2 });

// Draw a rectangle a few px inside the dashed box (IoU well above 0.6).
async function drawOnBox(page) {
  const b = (await page.targets()).target_box;
  await page.drag(b.x + 4, b.y + 4, b.x + b.w - 4, b.y + b.h - 4);
}
// Drag a note by its centre to the box centre (offset so two notes would not stack exactly).
async function noteToBox(page, text, dx = 0) {
  const t = await page.targets();
  const n = ctr(t["note_" + text]), b = ctr(t.target_box);
  await page.drag(n.x, n.y, b.x + dx, b.y);
}
async function full(page, { tool = "tool_rect", colour = "color_red", select = true, note = "预算" } = {}) {
  await page.clickTarget(tool);
  await page.clickTarget(colour);
  await drawOnBox(page);
  if (select) await page.clickTarget("tool_select");
  await noteToBox(page, note);
  await page.clickTarget("save");
}

let determinism = [];
const sameBox = (a, b) => a && b && a.x === b.x && a.y === b.y && a.w === b.w && a.h === b.h;

export const behaviors = {
  good: (page) => full(page),
  wrongColour: (page) => full(page, { colour: "color_orange" }),
  ellipse: (page) => full(page, { tool: "tool_ellipse" }),
  decoy: (page) => full(page, { note: "预算草稿" }),
  noSelect: (page) => full(page, { select: false }),
  saveFirst: (page) => page.clickTarget("save"),
  async untrusted(page) {
    const t = await page.targets();
    const js = (name) => { const c = ctr(t[name]); return `[${c.x},${c.y}]`; };
    await page.eval(`(() => {
      const el = document.querySelector("canvas");
      const fire = (type, [x, y], tgt) => (tgt || el).dispatchEvent(new MouseEvent(type, {clientX: x, clientY: y, bubbles: true, button: 0}));
      const click = (p) => { fire("mousedown", p); fire("mouseup", p, window); };
      click(${js("tool_rect")}); click(${js("color_red")});
      const b = ${JSON.stringify(t.target_box)};
      fire("mousedown", [b.x + 4, b.y + 4]); fire("mousemove", [b.x + b.w / 2, b.y + b.h / 2]); fire("mouseup", [b.x + b.w - 4, b.y + b.h - 4], window);
      click(${js("save")});
    })()`);
  },
  async determinism(page) {
    const box = (await page.targets()).target_box;
    const url = (q) => pathToFileURL(join(HERE, "..", "pages", "whiteboard.html")).href + "?" + q; // file:// does not post results
    const other = [];
    for (const q of ["seed=1", "seed=2"]) {
      const p = await openPage(url(q), viewport);
      try { other.push((await p.targets()).target_box); } finally { await p.close(); }
    }
    determinism = [box, ...other];
  },
};

const has = (r, cond, msg) => (cond ? [] : [msg]);
const lost = (r) => [...has(r, r.finished, "not finished"), ...has(r, !r.ok, "ok but should fail")];

export const cases = [
  { name: "good-normal", query: "seed=1&level=normal", behavior: "good",
    expect: (r) => [...has(r, r.finished && r.ok, "not ok: " + r.reason), ...has(r, r.metrics.iou >= 0.6, "iou " + r.metrics.iou),
      ...has(r, r.steps.every((s) => s.ok), "steps not all ok"), ...has(r, r.metrics.wrong_neighbour === 0, "wrong_neighbour")] },
  { name: "good-hard", query: "seed=3&level=hard", behavior: "good",
    expect: (r) => [...has(r, r.finished && r.ok, "not ok: " + r.reason), ...has(r, r.metrics.iou >= 0.6, "iou " + r.metrics.iou)] },
  { name: "good-seed7", query: "seed=7&level=normal", behavior: "good",
    expect: (r) => has(r, r.finished && r.ok, "not ok: " + r.reason) },
  { name: "wrong-colour", query: "seed=2", behavior: "wrongColour",
    expect: (r) => [...lost(r), ...has(r, r.metrics.wrong_neighbour >= 1, "wrong_neighbour " + r.metrics.wrong_neighbour)] },
  { name: "ellipse", query: "seed=4", behavior: "ellipse",
    expect: (r) => [...lost(r), ...has(r, r.events.some((e) => e.did === "draw_ellipse"), "no ellipse logged")] },
  { name: "decoy-note", query: "seed=5", behavior: "decoy",
    expect: (r) => [...lost(r), ...has(r, r.metrics.wrong_drag >= 1, "wrong_drag " + r.metrics.wrong_drag)] },
  { name: "no-select-tool", query: "seed=6", behavior: "noSelect",
    expect: (r) => [...lost(r), ...has(r, r.metrics.shapes >= 2, "shapes " + r.metrics.shapes)] },
  { name: "save-first", query: "seed=1", behavior: "saveFirst",
    expect: (r) => [...lost(r), ...has(r, r.metrics.clicks === 1, "clicks " + r.metrics.clicks)] },
  { name: "untrusted-ignored", query: "seed=1", behavior: "untrusted",
    expect: (r) => [...has(r, !r.finished && !r.ok, "untrusted input moved the verdict"),
      ...has(r, r.clicks.length === 0, "clicks recorded"), ...has(r, r.events.some((e) => e.kind === "untrusted"), "no untrusted event logged")] },
  { name: "determinism", query: "seed=1", behavior: "determinism",
    expect: () => [...has(null, sameBox(determinism[0], determinism[1]), "same seed, different box"),
      ...has(null, !sameBox(determinism[0], determinism[2]), "different seed, same box")] },
];
