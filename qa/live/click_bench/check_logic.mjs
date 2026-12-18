// Checks the benchmark page's statistics logic with a fake clock.
// Usage: node tests/manual/openskydive/check_logic.mjs
// Extracts the pure block between BEGIN-LOGIC / END-LOGIC from click_benchmark.html;
// does not exercise the DOM or the trusted-event path.
import { readFileSync } from 'node:fs';
import assert from 'node:assert/strict';
import vm from 'node:vm';

const html = readFileSync(new URL('./click_benchmark.html', import.meta.url), 'utf8');
const src = html.split('// ---- BEGIN-LOGIC')[1].split('// ---- END-LOGIC')[0].replace(/^[^\n]*\n/, '');
const ctx = {};
vm.runInNewContext(src + '\nthis.api = { createSession, reactionStats, createRng, nextCell, GRID };', ctx);
const { createSession, reactionStats, createRng, nextCell } = ctx.api;
const other = (s) => (s.target() + 1) % 256;
let n = 0;
function check(name, fn) { fn(); n++; console.log('ok  ' + name); }

check('reactionStats: empty', () => {
  assert.deepEqual({ ...reactionStats([]) }, { n: 0, mean: null, median: null, p95: null, max: null, min: null });
});
check('reactionStats: odd, even, nearest-rank p95', () => {
  assert.equal(reactionStats([300, 100, 200]).median, 200);
  assert.equal(reactionStats([100, 200, 300, 400]).median, 250);
  const xs = Array.from({ length: 20 }, (_, i) => (i + 1) * 10); // 10..200
  const r = reactionStats(xs);
  assert.equal(r.mean, 105); assert.equal(r.p95, 190); assert.equal(r.max, 200); assert.equal(r.min, 10);
});
check('nextCell never repeats and covers every other cell', () => {
  const rng = createRng(1); const seen = new Set();
  for (let i = 0; i < 100000; i++) { const c = nextCell(rng, 7, 256); assert.notEqual(c, 7); assert.ok(c >= 0 && c < 256); seen.add(c); }
  assert.equal(seen.size, 255);
});
check('same seed gives the same target sequence', () => {
  const seq = (seed) => { const s = createSession({ seed, durationMs: 60000 }); const out = [s.target()];
    s.startButton(0); for (let i = 0; i < 50; i++) { out.push(s.target()); s.down(s.target(), i + 1); } return out.join(','); };
  assert.equal(seq(42), seq(42)); assert.notEqual(seq(42), seq(43));
});
check('zero clicks', () => {
  const s = createSession({ seed: 1, durationMs: 60000 });
  s.startButton(1000); s.finish();
  const r = s.summary(0);
  assert.equal(r.correct, 0); assert.equal(r.misses, 0); assert.equal(r.accuracy_pct, null);
  assert.equal(r.clicks_per_min, 0); assert.equal(r.reaction_ms.n, 0); assert.equal(r.reaction_ms.mean, null);
});
check('all misses: accuracy 0, target does not move', () => {
  const s = createSession({ seed: 1, durationMs: 60000 });
  s.startButton(0); s.shown(16); const t0 = s.target();
  for (let i = 0; i < 10; i++) assert.equal(s.down(other(s), 100 + i), 'miss');
  assert.equal(s.target(), t0); s.finish();
  const r = s.summary(0);
  assert.equal(r.misses, 10); assert.equal(r.correct, 0); assert.equal(r.accuracy_pct, 0); assert.equal(r.clicks_per_min, 0);
});
check('mixed run: clicks/min, accuracy, reactions from shown time', () => {
  const s = createSession({ seed: 9, durationMs: 30000 });
  s.startButton(0);
  let t = 0; const rts = [];
  for (let i = 0; i < 99; i++) {
    s.shown(t + 16); const rt = 100 + i; t = t + 16 + rt; rts.push(rt);
    assert.equal(s.down(s.target(), t), 'hit');
  }
  s.shown(t + 16); s.down(other(s), t + 50); // one miss
  s.finish();
  const r = s.summary(3);
  assert.equal(r.correct, 99); assert.equal(r.misses, 1); assert.equal(r.accuracy_pct, 99);
  assert.equal(r.clicks_per_min, 198); // 99 hits over 0.5 min
  assert.equal(r.reaction_ms.mean, 149); assert.equal(r.reaction_ms.median, 149);
  assert.equal(r.reaction_ms.p95, 194); assert.equal(r.reaction_ms.max, 198);
  assert.equal(r.rejected_untrusted, 3); assert.equal(r.early_hits, 0);
});
check('run ending mid-target: pending target not counted, late clicks ignored', () => {
  const s = createSession({ seed: 5, durationMs: 1000 });
  s.startButton(0); s.shown(16); s.down(s.target(), 216);           // hit, rt 200
  s.shown(232);                                                       // new target visible, never clicked in time
  assert.equal(s.down(s.target(), 1000), 'ignored');                  // exactly at end
  assert.equal(s.down(other(s), 1200), 'ignored');
  s.finish();
  assert.equal(s.down(s.target(), 1300), 'ignored');
  const r = s.summary(0);
  assert.equal(r.correct, 1); assert.equal(r.misses, 0); assert.equal(r.reaction_ms.n, 1); assert.equal(r.reaction_ms.mean, 200);
  assert.equal(r.clicks_per_min, 60); // 1 hit over 1 s, full duration as denominator
});
check('start by clicking target: start click not counted, new target drawn', () => {
  const s = createSession({ seed: 3, durationMs: 60000 });
  assert.equal(s.down(other(s), 10), 'ignored');                     // miss before start: ignored
  const t0 = s.target();
  assert.equal(s.down(t0, 500), 'start');
  assert.notEqual(s.target(), t0); assert.equal(s.state(), 'running'); assert.equal(s.endAt(), 60500);
  s.shown(516); s.down(s.target(), 816); s.finish();
  const r = s.summary(0);
  assert.equal(r.correct, 1); assert.equal(r.reaction_ms.mean, 300); assert.equal(r.started_by, 'click');
});
check('hit before first frame falls back to draw time and is flagged', () => {
  const s = createSession({ seed: 3, durationMs: 60000 });
  s.startButton(0); s.down(s.target(), 5); s.finish();
  const r = s.summary(0);
  assert.equal(r.early_hits, 1); assert.equal(r.reaction_ms.mean, 5);
});
check('grid option: targets stay inside an 8x8 grid', () => {
  const s = createSession({ grid: 8, seed: 4, durationMs: 60000 });
  s.startButton(0); const seen = new Set();
  for (let i = 0; i < 5000; i++) { const t = s.target(); assert.ok(t >= 0 && t < 64); seen.add(t); s.down(t, i + 1); }
  assert.equal(seen.size, 64);
});
check('live numbers', () => {
  const s = createSession({ seed: 2, durationMs: 60000 });
  assert.equal(s.live(0).remainingMs, 60000);
  s.startButton(1000); s.shown(1016); s.down(s.target(), 1316);
  const l = s.live(31000);
  assert.equal(l.remainingMs, 30000); assert.equal(l.clicksPerMin, 2); assert.equal(l.avgReaction, 300);
});
console.log(`\n${n} checks passed`);
