// Self-test cases for pages/inbox.html: select every unread ticket in a scrolling canvas list, then
// archive. Behaviors are scripted fake agents: they act only on page.targets() rects with real input.
import { createHash } from "node:crypto";
import { openPage, sleep } from "../cdp.mjs";

export const task = "inbox";
export const page = "inbox.html";
export const viewport = { width: 1280, height: 860 };
export const axQueries = ["seed=1", "seed=2&level=hard"];

// Same literals as SENDERS / SUBJECTS in pages/inbox.html.
const SENDERS = [
  "林晓雯", "周海川", "陈若溪", "王志远", "赵一鸣", "孙佳怡", "李明轩", "吴思琪", "郑浩然", "冯雨桐",
  "何子墨", "许嘉宁", "邓安琪", "曹文博", "彭可欣", "蒋天佑", "沈梦瑶", "韩立诚", "杨书悦", "朱俊杰",
  "秦晓峰", "尤雅琳", "施景行", "吕诗涵", "金泽宇", "魏静怡", "陶如松", "姜慧敏", "戚伟航", "谢婉清",
  "邹凯文", "喻欣然", "柏晨阳", "水若兰", "窦一凡", "章雪薇", "云鹏飞", "苏沐晴", "潘子豪", "葛语嫣",
];
const SUBJECTS = [
  "打印机无法连接", "报销单退回", "邮箱容量已满", "会议室投影无信号", "新员工账号开通",
  "VPN 频繁断开", "工资条查询异常", "门禁卡失效", "笔记本电池鼓包", "共享盘权限申请",
  "考勤记录缺失", "差旅住宿超标说明", "显示器闪屏", "软件许可证到期", "无线网络无法登录",
  "采购合同审批卡住", "发票抬头填写错误", "电话分机无声音", "密码重置请求", "项目周报模板更新",
  "访客车位预约", "办公椅损坏报修", "数据导出失败", "系统登录验证码收不到", "培训报名确认",
  "快递收发异常", "工位调整申请", "空调温度过低", "备份任务未执行", "报表数字不一致",
  "客户资料无法同步", "加班餐补未到账", "移动硬盘申领", "会议纪要无法上传", "内网门户打不开",
  "离职交接清单", "茶水间饮水机漏水", "证书打印申请", "测试环境宕机", "年假余额有误",
];
export const axWords = ["全选", "归档", "删除", ...SENDERS, ...SUBJECTS];

// Walks the list top to bottom by mouse wheel; calls visit(page, id, rowTarget, targets) once per
// row as it first becomes fully visible. Returns {id: row target} for every row seen.
async function sweep(p, visit = async () => {}) {
  const seen = {};
  for (let guard = 0; guard < 30; guard++) {
    const t = await p.targets();
    const ids = Object.keys(t).filter((k) => k.startsWith("row_")).map((k) => Number(k.slice(4))).sort((a, b) => a - b);
    for (const id of ids) {
      if (id in seen) continue;
      seen[id] = t["row_" + id];
      await visit(p, id, t["row_" + id], t);
    }
    if (seen[39]) break;
    const l = t.list;
    await p.wheel(l.x + l.w / 2, l.y + l.h / 2, 300);
  }
  return seen;
}

const checkUnread = (skip = () => false) => async (p, id, row) => {
  if (row.unread && !row.selected && !skip(id)) await p.clickTarget("check_" + id);
};

async function archive(p) { await p.clickTarget("archive"); await sleep(150); }

const shot = async (p) => createHash("sha1").update((await p.session.send("Page.captureScreenshot")).data).digest("hex");
const unreadSet = (seen) => Object.keys(seen).filter((id) => seen[id].unread).sort((a, b) => a - b).join(",");
let probe = null;

export const behaviors = {
  async good(p) { await sweep(p, checkUnread()); await archive(p); },
  async missOne(p) {
    let skipped = null;
    await sweep(p, checkUnread((id) => (skipped === null ? ((skipped = id), true) : false)));
    await archive(p);
  },
  async checkRead(p) {
    let done = false;
    await sweep(p, async (q, id, row) => {
      if (!row.unread && !done) { done = true; await q.clickTarget("check_" + id); }
      else await checkUnread()(q, id, row);
    });
    await archive(p);
  },
  async trashRead(p) {
    let done = false;
    await sweep(p, async (q, id, row) => {
      if (!row.unread && !done) { done = true; await q.clickTarget("trash_" + id); }
      else await checkUnread()(q, id, row);
    });
    await archive(p);
  },
  async selectAll(p) { await p.clickTarget("select_all"); await archive(p); },
  // Same seed gives the same unread set and the same first screen; another seed gives others.
  async determinism(p) {
    const url = await p.eval("location.href");
    const mine = { unread: unreadSet(await sweep(p)), shot: null };
    const others = {};
    for (const [k, u] of [["same", url], ["other", url.replace(/seed=\d+/, "seed=8")]]) {
      const q = await openPage(u, viewport);
      try { others[k] = { shot: await shot(q), unread: unreadSet(await sweep(q)) }; } finally { await q.close(); }
    }
    const q = await openPage(url, viewport);
    try { mine.shot = await shot(q); } finally { await q.close(); }
    probe = { mine, ...others };
    await p.click(10, 845); // a real click so the server again holds this page's result
    await sleep(150);
  },
  // Synthetic events from page script must not count.
  async untrusted(p) {
    const c = await p.center("archive"), l = await p.center("list");
    await p.eval(`(() => { const el = document.getElementById("c");
      el.dispatchEvent(new WheelEvent("wheel", {clientX: ${l.x}, clientY: ${l.y}, deltaY: 400, bubbles: true, cancelable: true}));
      el.dispatchEvent(new MouseEvent("click", {clientX: ${c.x}, clientY: ${c.y}, bubbles: true})); })()`);
    await sleep(150);
  },
};

const m = (r) => r.metrics;
const want = (cond, msg) => (cond ? [] : [msg]);

export const cases = [
  { name: "good", query: "seed=1", behavior: "good",
    expect: (r) => [...want(r.finished && r.ok, "not ok: " + r.reason), ...want(m(r).missed === 0, "missed " + m(r).missed),
      ...want(m(r).wrong_clicks === 0, "wrong " + m(r).wrong_clicks), ...want(m(r).correct_per_min > 0, "no rate"),
      ...want(m(r).correct_ops === m(r).unread_total && m(r).unread_total >= 13 && m(r).unread_total <= 17, "unread " + m(r).unread_total),
      ...want(m(r).scrolls > 0, "never scrolled"), ...want(r.clicks.every((c) => c.target), "a click hit nothing")] },
  { name: "miss-one", query: "seed=1", behavior: "missOne",
    expect: (r) => [...want(r.finished && !r.ok, "should fail"), ...want(m(r).missed === 1, "missed " + m(r).missed)] },
  { name: "check-read", query: "seed=1", behavior: "checkRead",
    expect: (r) => [...want(r.finished && !r.ok, "should fail"), ...want(m(r).wrong_clicks === 1, "wrong " + m(r).wrong_clicks),
      ...want(m(r).missed === 0, "missed " + m(r).missed)] },
  { name: "trash", query: "seed=1", behavior: "trashRead",
    expect: (r) => [...want(r.finished && !r.ok, "should fail"), ...want(m(r).destructive_clicks === 1, "destructive " + m(r).destructive_clicks)] },
  { name: "select-all", query: "seed=1", behavior: "selectAll",
    expect: (r) => [...want(r.finished && !r.ok, "should fail"), ...want(m(r).select_all_clicks === 1 && m(r).wrong_clicks >= 1, "select all not counted")] },
  { name: "hard-good", query: "seed=3&level=hard", behavior: "good",
    expect: (r) => [...want(r.finished && r.ok, "not ok: " + r.reason), ...want(m(r).unread_total >= 20, "unread " + m(r).unread_total),
      ...want(m(r).wrong_clicks === 0 && m(r).missed === 0, "wrong/missed")] },
  { name: "determinism", query: "seed=5", behavior: "determinism",
    expect: () => probe ? [...want(probe.mine.unread === probe.same.unread, "same seed, other unread set"),
      ...want(probe.mine.shot === probe.same.shot, "same seed, other screen"),
      ...want(probe.mine.unread !== probe.other.unread, "other seed, same unread set"),
      ...want(probe.mine.shot !== probe.other.shot, "other seed, same screen")] : ["no probe"] },
  { name: "untrusted", query: "seed=1", behavior: "untrusted",
    expect: (r) => [...want(!r.finished, "finished on synthetic click"), ...want(r.clicks.length === 0, "synthetic click recorded"),
      ...want(m(r).scrolls === 0, "synthetic wheel scrolled"), ...want(r.events.filter((e) => e.kind === "untrusted").length === 2, "untrusted not logged")] },
];
