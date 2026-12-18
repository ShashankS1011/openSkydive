// A headless Chrome with a throwaway profile, driven over the DevTools protocol: the offline
// stand-in for an agent. Input goes through CDP's Input domain, so the page sees trusted events,
// as it does from the real driver. Node 22 or later (global WebSocket and fetch), no packages.
//
//   const page = await openPage(url, {width, height});
//   await page.click(x, y); await page.drag(x0, y0, x1, y1); await page.wheel(x, y, dy);
//   await page.eval("expr"); await page.targets(); await page.result(); await page.axText();
//   await page.close();
import { spawn, spawnSync } from "node:child_process";
import { mkdtempSync, rmSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";

const CANDIDATES = [
  process.env.DEMO_CHROME,
  "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
  "/usr/bin/google-chrome",
  "/usr/bin/chromium",
  "/usr/bin/chromium-browser",
].filter(Boolean);

export function chromePath() {
  for (const p of CANDIDATES) {
    if (spawnSync("test", ["-x", p]).status === 0) return p;
  }
  throw new Error("no Chrome found; set DEMO_CHROME");
}

export const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

async function waitJSON(url, ms) {
  const end = Date.now() + ms;
  for (;;) {
    try {
      const r = await fetch(url);
      if (r.ok) return await r.json();
    } catch {}
    if (Date.now() > end) throw new Error("Chrome did not answer at " + url);
    await sleep(100);
  }
}

class Session {
  constructor(ws) {
    this.ws = ws;
    this.id = 0;
    this.pending = new Map();
    this.listeners = [];
    ws.addEventListener("message", (m) => {
      const d = JSON.parse(m.data);
      if (d.id && this.pending.has(d.id)) {
        const { ok, fail } = this.pending.get(d.id);
        this.pending.delete(d.id);
        d.error ? fail(new Error(d.error.message)) : ok(d.result);
      } else if (d.method) {
        for (const l of this.listeners) l(d);
      }
    });
  }
  send(method, params = {}) {
    const id = ++this.id;
    return new Promise((ok, fail) => {
      this.pending.set(id, { ok, fail });
      this.ws.send(JSON.stringify({ id, method, params }));
    });
  }
}

export async function openPage(url, { width = 1280, height = 860 } = {}) {
  const profile = mkdtempSync(join(tmpdir(), "demo-chrome-"));
  const port = 9300 + Math.floor(Math.random() * 600);
  const proc = spawn(chromePath(), [
    "--headless=new", `--remote-debugging-port=${port}`, `--user-data-dir=${profile}`,
    `--window-size=${width},${height}`, "--no-first-run", "--no-default-browser-check",
    "--disable-gpu", "--force-device-scale-factor=1", "--lang=zh-CN", "about:blank",
  ], { stdio: "ignore" });
  let targets;
  try {
    targets = await waitJSON(`http://127.0.0.1:${port}/json/list`, 15000);
  } catch (e) {
    proc.kill("SIGKILL");
    rmSync(profile, { recursive: true, force: true });
    throw e;
  }
  const t = targets.find((x) => x.type === "page");
  const ws = new WebSocket(t.webSocketDebuggerUrl);
  await new Promise((ok, fail) => { ws.onopen = ok; ws.onerror = fail; });
  const s = new Session(ws);
  await s.send("Page.enable");
  await s.send("Runtime.enable");
  await s.send("Emulation.setDeviceMetricsOverride", { width, height, deviceScaleFactor: 1, mobile: false });
  const loaded = new Promise((ok) => s.listeners.push((d) => d.method === "Page.loadEventFired" && ok()));
  await s.send("Page.navigate", { url });
  await loaded;
  await sleep(150);

  const page = {
    session: s,
    async eval(expr) {
      const r = await s.send("Runtime.evaluate", { expression: expr, returnByValue: true, awaitPromise: true });
      if (r.exceptionDetails) throw new Error("page: " + (r.exceptionDetails.exception?.description || r.exceptionDetails.text));
      return r.result.value;
    },
    targets() { return page.eval("window.__demo.targets()"); },
    result() { return page.eval("window.__demo.result()"); },
    async center(name) {
      const r = (await page.targets())[name];
      if (!r) throw new Error("no target " + name);
      return { x: r.x + r.w / 2, y: r.y + r.h / 2 };
    },
    async mouse(type, x, y, extra = {}) {
      await s.send("Input.dispatchMouseEvent", { type, x, y, button: "left", buttons: type === "mouseReleased" ? 0 : 1, clickCount: 1, ...extra });
    },
    async click(x, y) {
      await s.send("Input.dispatchMouseEvent", { type: "mouseMoved", x, y, button: "none", buttons: 0 });
      await page.mouse("mousePressed", x, y);
      await sleep(30);
      await page.mouse("mouseReleased", x, y);
      await sleep(60);
    },
    async clickTarget(name, dx = 0, dy = 0) {
      const c = await page.center(name);
      await page.click(c.x + dx, c.y + dy);
    },
    async drag(x0, y0, x1, y1, steps = 12) {
      await s.send("Input.dispatchMouseEvent", { type: "mouseMoved", x: x0, y: y0, button: "none", buttons: 0 });
      await page.mouse("mousePressed", x0, y0);
      for (let i = 1; i <= steps; i++) {
        const x = x0 + ((x1 - x0) * i) / steps, y = y0 + ((y1 - y0) * i) / steps;
        await s.send("Input.dispatchMouseEvent", { type: "mouseMoved", x, y, button: "left", buttons: 1 });
        await sleep(10);
      }
      await page.mouse("mouseReleased", x1, y1);
      await sleep(60);
    },
    async wheel(x, y, deltaY) {
      await s.send("Input.dispatchMouseEvent", { type: "mouseWheel", x, y, deltaX: 0, deltaY });
      await sleep(120);
    },
    async key(key) {
      await s.send("Input.dispatchKeyEvent", { type: "keyDown", key });
      await s.send("Input.dispatchKeyEvent", { type: "keyUp", key });
    },
    async waitFor(expr, ms = 10000) {
      const end = Date.now() + ms;
      for (;;) {
        if (await page.eval(expr)) return true;
        if (Date.now() > end) throw new Error("timed out waiting for " + expr);
        await sleep(40);
      }
    },
    // Every name, value and description in the page's accessibility tree, one string: what a
    // driver reading the tree could see. The demo's claim is that targets are not in it.
    async axText() {
      await s.send("Accessibility.enable");
      const { nodes } = await s.send("Accessibility.getFullAXTree");
      const parts = [];
      for (const n of nodes) {
        for (const k of ["name", "value", "description"]) if (n[k]?.value) parts.push(String(n[k].value));
        for (const p of n.properties || []) if (typeof p.value?.value === "string") parts.push(p.value.value);
      }
      return parts.join("\n");
    },
    async close() {
      try { ws.close(); } catch {}
      proc.kill("SIGKILL");
      await sleep(200);
      rmSync(profile, { recursive: true, force: true });
    },
  };
  return page;
}
