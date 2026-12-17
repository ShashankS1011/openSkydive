# openskydive click benchmark

`click_benchmark.html` is a standalone page (no build, no network) for measuring how fast and how
accurately an agent clicks a lit cell on a square grid (16×16 by default). The page measures everything itself; the agent
under test only sees screen pixels and sends OS mouse clicks.

## Opening it

- Double-click the file, or open `file:///…/tests/manual/openskydive/click_benchmark.html?duration=60&seed=1`.
- If a browser drops the query string for `file://` pages, serve the folder:
  `python3 -m http.server 8765 --directory tests/manual/openskydive` and open
  `http://127.0.0.1:8765/click_benchmark.html?...`.
- Keep the browser zoom at 100% so `size` is the on-screen CSS size.

## URL parameters

| Parameter  | Default            | Meaning |
|------------|--------------------|---------|
| `grid`     | `16`               | Cells per side (2–64); the grid is always square, `grid × grid` cells. |
| `size`     | `640`              | Grid side length in CSS pixels (160–4000). Cells are `size / grid` (40 px by default). The canvas backing store is scaled by `devicePixelRatio`, so it stays sharp on Retina. |
| `duration` | `60`               | Run length in seconds (1–3600). |
| `seed`     | random             | uint32 seed for the target sequence. Same seed ⇒ same sequence of targets (the n-th target depends only on the seed and n). The seed actually used is always in the result. |
| `label`    | empty              | Heading shown above the grid, e.g. the mode name, for composing screenshots. |

Invalid or out-of-range values fall back to the default.

## A run

1. Before the run, one cell is lit. The run starts on the first correct click on it, or on the **Start**
   button. Either way the page immediately moves the target to a new cell and starts the clock;
   the starting click itself is not scored.
2. A **correct click** is a left-button `mousedown` inside the lit cell. The next target is drawn
   immediately at a different cell (never the same one).
3. A **miss** is a left-button `mousedown` on any other cell during the run. The target does not move.
4. The run ends exactly `duration` seconds after it started. Clicks at or after the end time are ignored;
   a target that was on screen when time ran out is simply not counted (no hit, no miss, no reaction).
5. At the end the grid is cleared, the result panel appears, and the result JSON is written to
   `document.title` (so it can be read from the window title) and can be copied with
   **Copy result as JSON**. **Run again** resets with the same seed; **Start again** resets with the same
   seed and starts the next run at once.

## Statistics (exact definitions)

All times are `DOMHighResTimeStamp` milliseconds on the `performance.now()` clock. A click's time is the
`mousedown` event's `event.timeStamp` (the time the browser received the input, same clock as
`performance.now()`); start, end and "visible" times are `performance.now()` readings.

- **Target visible time** = `performance.now()` read in the first `requestAnimationFrame` callback after the
  canvas was redrawn with the new target.
- **Reaction** (per correct click) = click `event.timeStamp` − target visible time. If a correct click arrives
  before that first frame callback ran (should not happen with a real observer), the draw time is used
  instead and the click is counted in `early_hits`.
- `correct` = number of correct clicks; `misses` = number of misses.
- `accuracy_pct` = 100 × correct / (correct + misses), one decimal; `null` when there were no clicks.
- `clicks_per_min` = correct / (`duration` / 60 s) — the **full** configured duration is the denominator.
  (The live counter during the run uses elapsed time instead.)
- `reaction_ms.mean` = arithmetic mean; `median` = middle value (mean of the two middle values for an even
  count); `p95` = nearest-rank 95th percentile, i.e. the ⌈0.95·n⌉-th smallest; `max` / `min`. All `null`
  when there were no correct clicks. Values are rounded to 0.1 ms.
- `rejected_untrusted` = count of `pointerdown`, `mousedown` and `click` events on the grid with
  `event.isTrusted === false` (e.g. from `dispatchEvent`). They never count as hits or misses or start a run.
  A synthetic `.click()` on the Start button is ignored too.
- `params` = grid, `size_px`, `duration_s`, `seed`, `label` and the `device_pixel_ratio` of the run.

The live display shows the countdown ring (seconds left), clicks/min and the mean reaction so far.

## What the page does not expose

The grid is a single `<canvas>`. The target's position is not in any id, data attribute, ARIA label,
URL or title during the run, and the page defines no global that reveals it. The only way to find the
target is to look at the pixels. (Anyone who runs scripts inside the page can of course read the
canvas; the rule is that the agent does not.)

## Measurement uncertainty

- **One display refresh.** The `requestAnimationFrame` callback runs just before the frame containing the
  new target is composited; the pixels reach the screen after that, by up to about one refresh interval
  (≈16.7 ms at 60 Hz, ≈8.3 ms at 120 Hz) plus the display's own latency. So reported reactions are
  slightly **longer** than "photons on screen → mousedown".
- **Input timestamp.** `event.timeStamp` is when the browser got the event from the OS, which is a little
  after the physical/OS-level click; this makes reported reactions slightly longer as well.
- **Background tabs.** Browsers throttle `requestAnimationFrame` in hidden or occluded windows, which would
  delay the "visible" time and the end-of-run check. Keep the benchmark window visible and in front.
- The seeded generator (mulberry32) is fine for a target sequence and is not meant to be unpredictable.

## Checking the maths

`node tests/manual/openskydive/check_logic.mjs` extracts the pure logic block (`BEGIN-LOGIC` … `END-LOGIC`)
from the page and runs it with a fake clock: zero clicks, all misses, a mixed run, a run ending
mid-target, start-by-click, early hits, percentiles and seed repeatability. It does not test the DOM
or the trusted-event path.
