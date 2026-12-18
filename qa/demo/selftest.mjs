// Offline self-test of the demo pages: no desktop, no model, no network beyond 127.0.0.1.
//
//   node qa/demo/selftest.mjs [--only export,whiteboard,inbox] [--case NAME]
//
// For each task module in cases/: serve the pages with server.py, open each case's page in a
// headless Chrome (throwaway profile), drive it with a scripted fake agent through trusted CDP
// input, then check (1) the page's own verdict against what the script did, (2) the result's
// format, (3) that the server got the same result the page holds, and (4) once per page, that no
// target word is in the page's accessibility tree. Exit 0 when every check passes.
import { spawn } from "node:child_process";
import { readdirSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";
import { createInterface } from "node:readline";
import { openPage, sleep } from "./cdp.mjs";

const HERE = dirname(fileURLToPath(import.meta.url));
const args = process.argv.slice(2);
const opt = (k) => { const i = args.indexOf(k); return i >= 0 ? args[i + 1] : null; };
const only = opt("--only")?.split(",");
const onlyCase = opt("--case");

export function checkFormat(r) {
  const p = [];
  if (r?.schema !== "openskydive.demo/1") p.push("schema is " + r?.schema);
  for (const k of ["task", "params", "started_at", "finished", "ok", "reason", "metrics", "steps", "clicks", "events"])
    if (!(k in (r || {}))) p.push("missing " + k);
  if (r && typeof r.ok !== "boolean") p.push("ok is not boolean");
  if (r && r.ok && !r.finished) p.push("ok but not finished");
  for (const c of r?.clicks || []) {
    if (typeof c.t !== "number" || typeof c.x !== "number" || typeof c.y !== "number") { p.push("click without t/x/y"); break; }
  }
  if (r && JSON.stringify(r).length > 4_000_000) p.push("result larger than 4 MB");
  return p;
}

export async function startServer() {
  const proc = spawn("python3", [join(HERE, "server.py")], { stdio: ["pipe", "pipe", "inherit"] });
  const line = await new Promise((ok, fail) => {
    const rl = createInterface({ input: proc.stdout });
    rl.once("line", ok);
    proc.once("exit", (c) => fail(new Error("server.py exited " + c)));
  });
  return { url: JSON.parse(line).url, close: () => { proc.stdin.end(); proc.kill(); } };
}

async function main() {
  const server = await startServer();
  const files = readdirSync(join(HERE, "cases")).filter((f) => f.endsWith(".mjs")).sort();
  let failed = 0, passed = 0;
  const report = (ok, name, detail) => {
    ok ? passed++ : failed++;
    console.log(`${ok ? "PASS" : "FAIL"}  ${name}${detail ? ": " + detail : ""}`);
  };
  try {
    // The tree check must be able to fail: the same word on a plain DOM button is found.
    if (!onlyCase) {
      const ctl = await openPage("data:text/html;charset=utf-8," + encodeURIComponent(
        "<!doctype html><html><body><button>下载</button><canvas></canvas></body></html>"));
      try {
        const ax = await ctl.axText();
        report(ax.includes("下载"), "ax-tree control", "a DOM button's word is found in the tree");
      } finally { await ctl.close(); }
    }
    for (const f of files) {
      const mod = await import(pathToFileURL(join(HERE, "cases", f)).href);
      if (only && !only.includes(mod.task)) continue;
      // (4) the accessibility tree, on a fresh load of each variant the module lists
      for (const query of mod.axQueries || [""]) {
        const page = await openPage(server.url + mod.page + "?" + query, mod.viewport);
        try {
          await sleep(mod.axSettleMs ?? 300);
          const ax = await page.axText();
          const found = mod.axWords.filter((w) => ax.includes(w));
          report(found.length === 0, `${mod.task} ax-tree [${query || "default"}]`,
                 found.length ? "found " + found.join(", ") : `${mod.axWords.length} target words absent`);
        } finally { await page.close(); }
      }
      for (const c of mod.cases) {
        if (onlyCase && c.name !== onlyCase) continue;
        const name = `${mod.task}/${c.name}`;
        await fetch(server.url + "reset", { method: "POST" });
        const page = await openPage(server.url + mod.page + "?" + c.query, mod.viewport);
        try {
          await mod.behaviors[c.behavior](page);
          if (c.settleMs) await sleep(c.settleMs);
          const r = await page.result();
          await sleep(200);
          const posted = await (await fetch(server.url + "result?task=" + mod.task)).json();
          const problems = [...checkFormat(r), ...(c.expect(r) || [])];
          if (posted.started_at !== r.started_at || posted.ok !== r.ok) problems.push("server's copy differs from the page's");
          report(problems.length === 0, name, problems.join("; ") || `ok=${r.ok} ${r.reason}`);
        } catch (e) {
          report(false, name, e.message);
        } finally { await page.close(); }
      }
    }
  } finally { server.close(); }
  console.log(`${failed ? "FAIL" : "PASS"}  ${passed} passed, ${failed} failed`);
  process.exit(failed ? 1 : 0);
}

if (import.meta.url === pathToFileURL(process.argv[1]).href) main();
