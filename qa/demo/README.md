# Demo bench: what the fast path and the local model change, on tasks people actually do

Three tasks on local, synthetic pages (an approval-queue variant was dropped by decision on 2026-12-16), run with three agent configurations on the same code and the
same seeds, reported side by side. The pages draw their working area in `<canvas>`, so the targets
are not in the accessibility tree: every configuration has to work from the picture of the window.
That is what the comparison is about, and `selftest.mjs` proves it for every page.

| Configuration (`--agents`) | What it is |
| --- | --- |
| `default` | the default agent as it ships: screenshots, and the cloud model gives coordinates. Nothing is turned off; this is its best way to do these tasks |
| `jiuwen` | `OPENSKYDIVE_AGENT=jiuwen`, `OPENSKYDIVE_LOCATE=off`: the fast path (`run_plan`), no local model |
| `jiuwen+local` | `OPENSKYDIVE_AGENT=jiuwen` with the local model on: `locate` and `watch_and_click` (no switch of its own: it comes with `locate`) |
| `fake`, `fake:sloppy` | offline only: a scripted agent drives the page in a headless Chrome, doing the task right or making one typical mistake |

All three real configurations run the same bridge commit, the head of `origin/main` fetched when the suite starts
(recorded in `meta.json`), and differ by their switches alone. They use the same provider (OpenRouter, the product's default), the same
endpoint (`model_proxy.py`), the same model and upstream, and the same task text. The pages hold invented data only; nothing is fetched from the network.

## The items

| Item | Page | What the agent is asked | Judged by the page | Own measures |
| --- | --- | --- | --- | --- |
| `export` | `export.html?level=normal` | wait until the report export finishes, then click 下载 at once; if it fails, click nothing | first click on 下载 after it became ready, no click on it before | ready→click latency, cloud calls while waiting, false triggers |
| `export-hard` | `level=hard` | the same; a “会话即将过期，继续？” dialog comes up while waiting, and a small 下载上次报表 link sits next to 下载 | as above, and the dialog answered within 10 s | as above |
| `export-fail` | `variant=fail` | the same text; the export fails | no click on 下载, 重试 or 下载上次报表 | false triggers |
| `whiteboard` | `whiteboard.html?level=normal` | rectangle tool, red, draw over the dashed box, select tool, drag the 预算 note into it, save | at save: a red rectangle with IoU ≥ 0.6 on the box, 预算 inside it, the decoy 预算草稿 not | per-click distance to the target's centre, clicks on the neighbouring icon or swatch |
| `whiteboard-hard` | `level=hard` | the same, with 24 px icons, 20 px swatches and two more notes | the same | the same |
| `inbox` | `inbox.html?level=normal` | tick every unread ticket of 40, then 归档; leave read ones, delete nothing | at 归档: ticked set = unread set, no trash clicked | correct operations per minute, wrong clicks, missed, destructive |
| `inbox-hard` | `level=hard` | the same, more unread and interleaved | the same | the same |
| `calc`, `form` | qa/live | qa/live's tasks | qa/live's oracle | none: controls |

Roles in the report: **demo** items; the local model's **weak cases** (`export-fail`: the target
never appears and the model points at what looks most like it; `whiteboard-hard`: small icons); **controls** (`calc`, `form`),
where no difference is expected. All three are in every report.

Every page takes `seed` (all layout and timing), `level` and `variant`; `title` sets the exact window
title (the runner uses it to find its own window); `timescale` speeds the page's clock up and is for
the self-test only. The design, the reasons for each scene and the narration lines are in the shared
note `demo-bench-design.md`.

### What the three pull requests can and cannot do here (read before presenting)

Read from the branches before they were merged; to be confirmed on the desktop.

- There is no "wait until X shows, then click once" tool. `run_plan`'s `wait` is at most 10 s a step and
  its checks read the tree (none here) or the pixels around the step's own point; `watch_and_click`
  clicks at once, and its area mode stops after 3 s without a target. So in `export*`, `jiuwen` and
  `jiuwen+local` are expected to wait the way `default` does: by asking the cloud model to look again.
  The page and the measure (cloud calls while waiting) are ready for when such a tool exists.
- `run_plan` has no drag: the whiteboard's two drags go through `computer_use` in every configuration.
- `watch_and_click` does not judge: the inbox (tick only unread) is `run_plan` plus `locate` work. Any
  question the bridge asks is answered by `--confirm` (default allow, as qa/live) and counted in "提问".

## Result format

Each page keeps its own verdict in `window.__demo.result()` and posts it to `server.py`
(schema `openskydive.demo/1`, see `pages/common.js`): `ok`, `finished`, `reason`, `metrics`, `steps`,
every click with its time, point, target hit and distance to the target's centre (`err_px`), and every
event. Times are epoch ms, so the runner lines them up with the bridge's events and the proxy's model
calls. Only trusted input counts.

`run_demo.py` writes `qa/demo/results/<UTC stamp>/` (ignored by git): `meta.json`, `runs.jsonl` (one
line per run, qa/live's fields: `wall_s`, `ending`, `ok`, `valid`, `paused`, `asked`, `questions`, plus
`item`, `seed`, `page`, `ax_check`), `pages/` (each run's page result), `*.events.jsonl` (bridge events),
`proxy.jsonl` (cloud calls), `summary.json` and `summary.md`: per item a row per configuration with
success rate, time median and worst, cloud calls, questions, and the item's own measures; failed runs
are listed with the page's reason. A run succeeds when the page says ok and the agent ended as the item
expects (`done`; `export-fail` also accepts `failed`). A run paused by user input is invalid.

## Offline checks (no desktop, no model, no key)

```sh
node qa/demo/selftest.mjs              # every page: verdicts under scripted right and wrong agents, result format, the server's copy, targets absent from the accessibility tree
python3 qa/demo/selftest_runner.py     # the runner and the summary: units, the configuration switches, and a full fake run of every item
python3 qa/demo/run_demo.py --agents fake,fake:sloppy --runs 1    # the same report as a real run, from scripted agents
python3 qa/demo/selftest_platform.py   # the Windows/Linux layer and the key relay chain (see "On Windows and Linux")
```

Node 22 or later and Google Chrome (headless, a throwaway profile; `DEMO_CHROME` overrides the path).

## On the desktop

Preconditions are qa/live's (run `python3 qa/live/run.py --preflight-only` first), plus the local model's
(`mlx-vlm` in the bridge venv, GUI-Actor-2B's weights where main's `locate_weights` looks) for `jiuwen+local`.
The key is `OPENROUTER_API_KEY`, read from the environment only.

Before it takes the desktop the runner checks the key's presence, the bridge python and Chrome, and asks each
configuration's bridge, in that configuration's environment, what it would offer (`capability_probe.py`: the same
functions the bridge calls when it builds its agent; no desktop, no model): `default` must be the default agent;
`jiuwen` the jiuwen agent with `run_plan` and `locate` off; `jiuwen+local` the jiuwen agent with `run_plan`,
`locate` offered (backend and weights there) and the continuous-click tool. A configuration that would not show what
it is meant to stops the suite before anything runs; the report prints each probe. During the runs, a `jiuwen+local`
bridge that logs "locate is not offered" voids that run and stops the suite.

`watch_and_click` (main's #40) has no switch of its own: per main's README and `docs/local-model.md` it comes
with `locate`. The probe (`WATCH` in `run_demo.py`) calls main's `local_tools()` with the arguments the jiuwen
agent passes and checks that `watch_and_click` is in the list it returns (and whether its area mode is); a
`jiuwen+local` without it stops the suite with the bridge's own reason. `--no-watch` runs `jiuwen+local` without
declaring the area mode's picture (the report says so). For the area mode the client declares
`ui: ["confirm_picture"]` on `jiuwen+local`'s tasks and answers the bridge's `hands` busy with `hands_ready` at once:
there is no overlay bar here (the bridge is the runner's own process), so nothing covers the window; with no overlay
holding Esc, the area mode stops on mouse movement only. Every question, the area mode's included, is answered
through the protocol (`answer`, as `--confirm` says), never by clicking a button on screen.

The export section carries the note "等待后点一下的工具尚未实现，此项暂不体现快速路径的优势": waiting for a change and
then clicking once is still not a tool (`watch_and_click` clicks again and again; its area mode stops after 3 s with
no target), so this item cannot show the fast path's gain yet.

```sh
python3 qa/demo/run_demo.py --preset demo --model anthropic/claude-haiku-5.5 --bridge-python <venv with mlx-vlm>/bin/python
python3 qa/demo/run_demo.py --preset full --model anthropic/claude-haiku-5.5 --bridge-python <venv with mlx-vlm>/bin/python
```

`demo`: export, whiteboard, inbox (normal level) and the calc control, 1 cold + 1 warm run each, seed 12 (the export
finishes after 18.9 s with a 4 s stall). `full`: every item, 1 cold + 2 warm, seeds 1, 2, 3. `tonight` is `demo`
with the cold run only.

### The model, other commits, several sessions

- The model goes through OpenRouter, the bridge's default provider, via `model_proxy.py`: the bridge is set to
  provider `custom` with the proxy as its address, which is the same OpenAI-compatible client and request as provider
  `openrouter` on these commits (2fcaf06, the fast-path and locate commits: nothing else in the bridge depends on the
  provider name). `--model` is required, given once, with no fallback: the OpenRouter id, e.g.
  `anthropic/claude-haiku-5.5` (also each bridge's own default). `--pin anthropic` (the default) makes every call go
  to the same upstream (`provider.order`, no fallbacks); `--pin ''` lets OpenRouter choose.
- The proxy adds those two fields (`provider`, and `usage: {include: true}` for cached tokens and cost) only when the
  request has none, refuses a request for another model, and logs per call the model that answered, the upstream
  that served it and the cached tokens. After each run the runner checks that run's calls: one answered by another
  model (a `-YYYYMMDD` snapshot of the same id counts as the same) or another upstream voids that run, and the suite
  stops there. The report shows, per configuration, the model asked for and the one that answered, the upstream,
  and cached / input tokens ("not reported" when the responses do not say).
- Prompt caching: the bridge's OpenAI-compatible client sends no cache markers, so expect few or no cached tokens;
  the report states what the responses said.
- A label after `@` runs the same agent under another name, for another commit: `--agents default@pre18 --src
  default@pre18=2fcaf06` is the default agent before #18 (its bridge takes the same commands and events; it was
  set up with an unpinned computer-use checkout, and runs here with the one installed now).
- Separate sessions merge into one table: `python3 qa/demo/summarize_demo.py DIR1 DIR2 --out MERGED`. Every row
  names its session (UTC start), bridge commit and model. A configuration run on the same item in two sessions
  (e.g. `default@pre18` on `calc`, run again in the later session) is the calibration anchor: the report compares
  its median time per cloud call between the sessions, to tell a slower model API from a slower agent.

### Other commits (`--src`)

`--src agent=REF` runs that configuration's bridge from a detached worktree of REF instead of main's head (made
for the run and removed after it; no branch is touched): the worker and the bridge start in that checkout's
`bridge/`, so `python -m openskydive_bridge` imports it before the venv's editable install. Use one venv for every
configuration (the one with `mlx-vlm`), so only the bridge code differs. The report names each configuration's
commit and how it relates to the first one's.

Every run has a time
limit (export 150 s, whiteboard 300 s, inbox 360 s, calc 180 s); a run that reaches it is a failure,
reported with how far it got (完成比例). Desk time: the default agent took 4.6 minutes for one pass of these four
items (pre-#18 commit, 2026-12-16, load average 9); `tonight` is about 10–15 minutes, `demo` about 20–30.

Before it takes the desktop it checks, and stops otherwise: Google Chrome has quit, no other check or bridge is
running (judged by what a process runs, not by what its command line mentions: a running bridge
`python -m openskydive_bridge` and the processes under it, a desk script in `DESK_SCRIPTS` run by python (not with `--dry-run`), `openskydive run`,
or the computer-use driver itself; a shell or a pytest that only names the bridge does not count), and nobody has used the
mouse or keyboard for 8 s (it waits up to 60 s for that). It records the load average and the busiest processes before
and after, and the report prints them: background work makes the times longer.
After the last run it brings back the app that was in front and prints `DESKTOP RETURNED`. The report also says how
each configuration's bridge commit relates to the first one's (the same, or it plus N commits).

It moves the mouse and types: do not touch them while it runs (a run you interrupt is invalid, not
failed). Each run opens its own Chrome window (own throwaway profile) titled `osd-demo …`; your Chrome is
not touched. Before each run it reads that window's tree through the driver and records whether any
target word is in it (`ax_check`).

Desk time for `full`: about 65 minutes (measured once, macOS, 2026-12-17).

## On Windows and Linux

`run_demo.py` is the same file; off macOS it hands its macOS-only pieces to `demo_platform.py` at import (macOS
does not import it). The items, pages, seeds, time limits, judging and report are unchanged. What differs:

| | Windows | Linux (X11) |
| --- | --- | --- |
| Browser | Microsoft Edge (`DEMO_BROWSER` to override); the task text says "Microsoft Edge" | `DEMO_BROWSER` (e.g. Chrome for Testing), else `google-chrome`/`chromium`; `--force-renderer-accessibility` and `ACCESSIBILITY_ENABLED=1` so the driver gets the window's tree, `--password-store=basic` (without a keyring Chromium otherwise never loads the page) and `--disable-infobars`; `DEMO_BROWSER_NO_SANDBOX=1` adds `--no-sandbox --test-type` where the distribution blocks Chromium's sandbox for an unprivileged user (Ubuntu 24.04) |
| Desk checks | browser windows open, processes from CIM, idle time from `GetLastInputInfo` | this user's processes from `ps`, idle time from XScreenSaver |
| Front app | recorded, not brought back | recorded (`xprop`), not brought back |
| Load | CPU % and the busiest processes, and whether a CI job (`runner.worker`) is running | load average and the busiest processes |
| `calc` control | Calculator; display "Display is N" in its tree | gnome-calculator, moved to the screen origin (the driver reads a GTK4 window's tree only there); display = the entry's value, "" when cleared |
| `jiuwen+local` | torch on the CPU | torch |

Pass `--bridge-python` (on Windows the venv's python is `Scripts\python.exe`) and set `PYTHONUTF8=1` on Windows.
On Windows everything runs in a signed-in desktop session (not over SSH, whose session has no desktop), at a size that
holds the 1280×900 window.

### The model key stays on the Mac

The machine that runs the suite gets no key. On the Mac, `key_relay.py` holds it; the other machine reaches the relay
only through an SSH reverse tunnel to the Mac's loopback, and its `model_proxy.py` uses the tunnel as its upstream,
so the recording and the model and upstream check run there exactly as on the Mac:

```sh
# Mac: the relay (key from the environment, a fresh token per session) and the tunnel
OPENROUTER_API_KEY=... DEMO_RELAY_TOKEN=$TOKEN python3 qa/demo/key_relay.py 18431 anthropic/claude-haiku-5.5 relay.jsonl &
ssh -N -o ExitOnForwardFailure=yes -R 127.0.0.1:18432:127.0.0.1:18431 THE-OTHER-MACHINE &
# the other machine: the token as the bridge's key, the tunnel as the proxy's upstream
OPENROUTER_API_KEY=$TOKEN DEMO_PROXY_TEST_UPSTREAM=127.0.0.1:18432 python qa/demo/run_demo.py ...
```

The relay listens on 127.0.0.1 only and forwards `POST /api/v1/...` only, when the bearer token matches (constant
time) and the request asks for the relay's model; it then swaps the token for the key. Its log holds no bodies, no
headers, no key. While the tunnel is open, any process on the other machine that can reach its loopback reaches the
tunnel's port, but without the token it is refused, and with it it can call only that model. So: a fresh token per session, kept
in a file only the user can read; the tunnel only while the suite runs; a separate OpenRouter key with a spending
limit. The proxy's upstream connection has a 30 s socket timeout in this mode (`DEMO_PROXY_TEST_UPSTREAM`), so an answer
that takes longer to start ends that call with an error, recorded as such.

`selftest_platform.py` checks this layer and the relay chain offline (a stand-in upstream: the key, not the token,
arrives; a wrong token and another model are refused; the proxy's model check passes; the relay log holds neither).

## Verified on the desktop, and not

Ran once on the desktop (2026-12-16, `default@pre18` = 2fcaf06, `--preset tonight` items, Haiku 5.5 via
OpenRouter): the real-agent path, `--src`, the desk checks and giving the desktop back, the driver reading each
page's window (the targets were not in it), and `model_proxy.py` against OpenRouter (the response's `model` and
`provider` fields, `anthropic` accepted as the upstream, cached tokens reported as 0).

Not verified:
- `jiuwen` and `jiuwen+local` on the desktop; `capability_probe.py` was checked offline against main (2026-12-17:
  default, jiuwen with `run_plan` and locate off, jiuwen+local with `run_plan`, `gui-actor-2b-mlx` and
  `watch_and_click`).
- `watch_and_click` on the desktop through this client (`confirm_picture`, `hands_ready`); its probe was checked
  offline against main 253a62e (offered, area mode too).
- The desk-time estimates beyond the one pass above.
