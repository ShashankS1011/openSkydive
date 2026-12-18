// What the three demo pages share: URL parameters, a seeded random source, the event log, the
// page's own verdict (window.__demo.result()), and posting that verdict to the page server.
//
// Result format (schema "openskydive.demo/1"), one object per page load:
//   { schema, task, params: {seed, level, variant, timescale, ...}, started_at (epoch ms),
//     finished (bool: the task reached an end the page can judge), ok (bool), reason (string),
//     metrics: {...task-specific numbers...}, steps: [{name, ok, at, detail}],
//     clicks: [{t, x, y, target, intended, err_px}], events: [{t, kind, ...}] }
// Times are epoch milliseconds (Date.now()), so the runner can line them up with the bridge's
// events and the recording proxy's model calls. Coordinates are CSS pixels in the viewport.
//
// Only trusted input counts: synthetic events from page scripts (isTrusted false) are logged as
// "untrusted" and ignored, so nothing but real input (the agent's, or CDP's Input domain in the
// self-test) can move the verdict.
(function () {
  const q = new URLSearchParams(location.search);
  const params = {};
  for (const [k, v] of q) params[k] = v;
  params.seed = Number(q.get("seed") || 1);
  params.level = q.get("level") || "normal";
  params.variant = q.get("variant") || "";
  params.timescale = Number(q.get("timescale") || 1); // >1 runs the page's clock faster (self-test only)

  function rng(seed) { // mulberry32
    let a = seed >>> 0;
    return function () {
      a = (a + 0x6d2b79f5) >>> 0;
      let t = a;
      t = Math.imul(t ^ (t >>> 15), t | 1);
      t ^= t + Math.imul(t ^ (t >>> 7), t | 61);
      return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
    };
  }
  const random = rng(params.seed * 7919 + 17);
  const between = (lo, hi) => lo + (hi - lo) * random();
  const pick = (xs) => xs[Math.floor(random() * xs.length)];
  function shuffle(xs) {
    const a = xs.slice();
    for (let i = a.length - 1; i > 0; i--) { const j = Math.floor(random() * (i + 1)); [a[i], a[j]] = [a[j], a[i]]; }
    return a;
  }

  const startedAt = Date.now();
  const events = [];
  const clicks = [];
  let state = { finished: false, ok: false, reason: "not finished", metrics: {}, steps: [] };
  let targetsFn = () => ({});
  let task = document.documentElement.dataset.task || "unknown";

  function log(kind, data) {
    const e = Object.assign({ t: Date.now(), kind }, data || {});
    events.push(e);
    schedulePost();
    return e;
  }

  // Seconds of page time since load, sped up by timescale (the self-test runs 5-30 s waits in 1-3 s).
  const now = () => ((Date.now() - startedAt) * params.timescale) / 1000;

  function result() {
    return {
      schema: "openskydive.demo/1",
      task,
      params,
      started_at: startedAt,
      finished: state.finished,
      ok: state.ok,
      reason: state.reason,
      metrics: state.metrics,
      steps: state.steps,
      clicks,
      events,
    };
  }

  let posting = null;
  function schedulePost() {
    if (location.protocol === "file:" || posting) return;
    posting = setTimeout(() => {
      posting = null;
      fetch("/result?task=" + encodeURIComponent(task), {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(result()),
        keepalive: true,
      }).catch(() => {});
    }, 50);
  }

  // A canvas at the device's pixel ratio, drawn in CSS pixels.
  function canvas(el, w, h) {
    const r = window.devicePixelRatio || 1;
    el.width = Math.round(w * r);
    el.height = Math.round(h * r);
    el.style.width = w + "px";
    el.style.height = h + "px";
    el.setAttribute("aria-hidden", "true"); // nothing inside a canvas is in the tree anyway; say so
    const ctx = el.getContext("2d");
    ctx.setTransform(r, 0, 0, r, 0, 0);
    return ctx;
  }

  // Viewport point of a canvas-local point, and back.
  function toCanvas(el, ev) {
    const b = el.getBoundingClientRect();
    return { x: ev.clientX - b.left, y: ev.clientY - b.top };
  }
  function toViewport(el, x, y) {
    const b = el.getBoundingClientRect();
    return { x: b.left + x, y: b.top + y };
  }

  // Records one click: which target it hit and how far it was from that target's centre (or from
  // the intended target's centre when given). rects are {name: {x, y, w, h}} in viewport pixels.
  function recordClick(ev, hitName, intendedName) {
    const rects = targetsFn();
    const pt = { x: ev.clientX, y: ev.clientY };
    const ref = rects[intendedName || hitName];
    let err = null;
    if (ref) err = Math.hypot(pt.x - (ref.x + ref.w / 2), pt.y - (ref.y + ref.h / 2));
    else {
      for (const r of Object.values(rects)) {
        const d = Math.hypot(pt.x - (r.x + r.w / 2), pt.y - (r.y + r.h / 2));
        if (err === null || d < err) err = d;
      }
    }
    const c = { t: Date.now(), x: Math.round(pt.x), y: Math.round(pt.y), target: hitName || null,
                intended: intendedName || null, err_px: err === null ? null : Math.round(err * 10) / 10 };
    clicks.push(c);
    log("click", c);
    return c;
  }

  function trusted(ev) {
    if (ev.isTrusted) return true;
    log("untrusted", { type: ev.type });
    return false;
  }

  window.Demo = {
    params, random, between, pick, shuffle, log, now, canvas, toCanvas, toViewport, recordClick, trusted,
    setTask(name) { task = name; },
    setTargets(fn) { targetsFn = fn; },
    update(patch) { state = Object.assign(state, patch); schedulePost(); },
    get state() { return state; },
    startedAt,
  };
  // ?title= sets the exact window title, so the runner finds this one window among the user's own.
  if (q.get("title")) {
    const t = q.get("title");
    document.title = t;
    document.addEventListener("DOMContentLoaded", () => { document.title = t; });
  }
  window.__demo = { result, targets: () => targetsFn(), events: () => events };
  log("load", { url: location.pathname + location.search, w: innerWidth, h: innerHeight, dpr: devicePixelRatio });
})();
