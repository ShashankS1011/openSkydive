// The scripted stand-in for an agent, used by run_demo.py's `fake` agents: opens the page in a
// headless Chrome (throwaway profile) and runs one behavior of the task's case module through
// trusted input. No desktop, no model.
//
//   node qa/demo/fake_agent.mjs --module whiteboard --behavior good --url http://127.0.0.1:PORT/whiteboard.html?seed=1
//
// Prints one JSON line: {"ending": "done"|"failed", "error"?: "..."}.
import { dirname, join } from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";
import { openPage, sleep } from "./cdp.mjs";

const HERE = dirname(fileURLToPath(import.meta.url));
const args = process.argv.slice(2);
const opt = (k) => { const i = args.indexOf(k); return i >= 0 ? args[i + 1] : null; };

const mod = await import(pathToFileURL(join(HERE, "cases", opt("--module") + ".mjs")).href);
const behavior = mod.behaviors[opt("--behavior")];
if (!behavior) {
  console.log(JSON.stringify({ ending: "failed", error: "no behavior " + opt("--behavior") }));
  process.exit(2);
}
const page = await openPage(opt("--url"), mod.viewport);
let out = { ending: "done" };
try {
  await behavior(page);
  await sleep(300); // let the page post its last result
} catch (e) {
  out = { ending: "failed", error: String(e.message || e).slice(0, 300) };
} finally {
  await page.close();
}
console.log(JSON.stringify(out));
