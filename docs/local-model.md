# The local model (`locate`, `watch_and_click`)

With `OPENSKYDIVE_AGENT=jiuwen`, the agent can find a described target ("the third star") in an
app's window with a vision model that runs on this machine: GUI-Actor-2B
(`microsoft/GUI-Actor-2B-Qwen2-VL`). The bridge offers the `locate` tool only when a backend for
that model is installed here. Otherwise it offers nothing extra, and the agent works from the
app's tree as before. Where it can also stop for your mouse and keyboard, the same model drives
`watch_and_click`, repeated clicking on one control or inside an area you agree to (see
[below](#watch_and_click-repeated-clicking-off-by-default)); it needs nothing more to download.

The bridge never downloads the model. To use it:

## 1. Install a backend into the bridge's environment

Neither is installed by default. Pick one:

| Machine | Backend | Install |
| --- | --- | --- |
| Apple silicon | MLX | `uv pip install --python bridge/.venv -e "bridge[local-mlx]"` |
| Linux or Windows with an NVIDIA card | PyTorch on CUDA | install the CUDA build of `torch` and `torchvision` for the machine, together (pytorch.org gives the command), then `uv pip install --python bridge/.venv -e "bridge[local-torch]"` |
| Any other (CPU only) | PyTorch on the CPU, only when `OPENSKYDIVE_LOCATE_DEVICE=cpu` is set: about 1.9 s a frame on a 24-thread Xeon, so it is not offered unasked | the CPU build of `torch` and `torchvision`, then the same `local-torch` extra |

With both installed, MLX is used; `OPENSKYDIVE_LOCATE_BACKEND=torch` picks PyTorch.

What it takes on disk, besides the model's files (step 2), measured in a fresh Python 3.12 environment
on an Apple silicon Mac: `local-mlx` about 780 MB (69 packages: mlx and mlx-metal, mlx-vlm,
transformers, datasets, scipy and what they need); `local-torch` about 770 MB with the macOS build of
torch. A CUDA build of torch on Linux or Windows is several GB more (not measured here).

**The macOS app for Apple silicon** (`scripts/build-dmg.sh`, the DMG on the Releases page) includes the MLX
backend in its runtime, and the screen stream helper that `watch_and_click`'s area mode reads frames from
(below). It does not include the model's files: download them as in step 2, and the installed app finds
them in the same place. The other installers (`--universal`, `build-linux.sh`, `build-exe.ps1`) bundle no
backend, so they do not offer `locate` until one is added to their environment.

Install `torchvision` from the same place as `torch`: the model's processor needs it, and a
`torchvision` from elsewhere can replace your `torch` with another build. PyTorch needs
transformers 5.27.1 or later, before 6: the model has run with the real weights on 5.27.1 only
(openJiuwen asks for 4.52.4 or later, so an agent install may bring an older one; upgrade it).
Another version makes the backend unavailable, with that reason.

## 2. Download the files (about 4.5 GB), at the pinned revision

```bash
hf download microsoft/GUI-Actor-2B-Qwen2-VL "model.safetensors" "config.json" "generation_config.json" "preprocessor_config.json" "chat_template.json" "tokenizer.json" "tokenizer_config.json" "vocab.json" "merges.txt" "added_tokens.json" "special_tokens_map.json" --revision 8f87b366d004425a9823502553e2097c71116ece
```

`hf` comes with `huggingface_hub` (older versions call it `huggingface-cli download`); without it,
`uvx --from huggingface_hub hf download …` runs it once without installing anything. Name the files as above, not after `--include`: with `--include`, `hf` 2.x
takes the first name as the pattern and the rest as files, and skips `model.safetensors`. The files go
to the Hugging Face cache (`~/.cache/huggingface/hub`, or `HF_HUB_CACHE` / `HF_HOME`), where the
bridge looks for them. Both backends use these same files.

Without them, `locate` is not offered, and the bridge's log says so when the agent starts:
"locate is not offered: the model's files are not on this machine (missing …); download them (about
4.5 GB) as docs/local-model.md says: …", with a link to this step. The command above is what fetches
them; nothing else changes.

| What | Where | Size |
| --- | --- | --- |
| The 11 files above, revision `8f87b366` | `~/.cache/huggingface/hub/models--microsoft--GUI-Actor-2B-Qwen2-VL/snapshots/8f87b366…/` (what `hf download` makes), or any folder named by `OPENSKYDIVE_LOCATE_WEIGHTS` | about 4.5 GB, almost all `model.safetensors` |

### Licences

- **The model's weights**, `microsoft/GUI-Actor-2B-Qwen2-VL` at revision `8f87b366`: MIT, as its
  model card's metadata states (the repository has no licence file of its own). It is fine-tuned
  from `Qwen/Qwen2-VL-2B-Instruct`, which is under the Apache License 2.0 (its repository's
  `LICENSE`, "Copyright 2024 Alibaba Cloud"); the base's terms apply to what is derived from it.
  You download the weights yourself; openSkydive does not redistribute them.
- **The code**: the pointer head and its scoring in `bridge/openskydive_bridge/gui_actor.py`,
  `gui_actor_mlx.py` and `gui_actor_torch.py` are adapted from GUI-Actor
  (https://github.com/microsoft/GUI-Actor), Copyright (c) 2025 Microsoft, MIT License. Each file
  says so, and `scripts/adapted-code.json` lists them, so every installer's
  `THIRD_PARTY_LICENSES.txt` carries the notice and the MIT text.
- **The backends' packages** (mlx-vlm, torch, transformers and the rest) keep their own licences.
  The macOS app for Apple silicon bundles the MLX backend's packages, so its `THIRD_PARTY_LICENSES.txt`
  lists them (the licence collection covered them with no new override). The other installers do not
  bundle a backend; one you install yourself is not in their `THIRD_PARTY_LICENSES.txt`.

## 3. What the bridge checks

- **When the agent starts**: that the 11 files are there with their pinned sizes. Nothing is read.
- **When the model loads**: the SHA-256 of each file's content, against the list in
  `bridge/openskydive_bridge/locate_weights.py` (`MANIFEST`), whether the file is a link into the
  cache or a plain file. Hashing the 4.5 GB takes about 2 s; the result is kept per file (by its
  path, size and modification time) in `~/.cache/openskydive/locate/verified.json`, so later loads
  skip it until a file changes.
- Then it links exactly those files into `~/.cache/openskydive/locate/staged/<revision>/` and
  loads from there, so no other file next to them is read.

Files that fail the check are not loaded; `locate` answers "not available" with the reason.

The check is against the wrong files: another revision, a partial download, a file put in the
wrong place. It is not protection against someone who can write to your files: they can also
change the record of checked files, or swap a file between the check and the load.

To check a file by hand:

```bash
shasum -a 256 ~/.cache/huggingface/hub/models--microsoft--GUI-Actor-2B-Qwen2-VL/snapshots/8f87b366d004425a9823502553e2097c71116ece/model.safetensors
```

It must print `63c798ba4fe73c9a92c4d15fa58ca9739774d83bfcd7911d5d2c58310fbd9146`.

## 4. Check that it is on

From the checkout, with the same environment variables the app has:

```bash
cd bridge && .venv/bin/python -c "import os; from openskydive_bridge.locate_model import choose, Unavailable; b = choose(os.environ); print('locate is not offered: ' + b.reason if isinstance(b, Unavailable) else 'locate is offered')"
```

It checks what the agent checks when it starts (a backend, the 11 files with their sizes, the settings below)
and loads nothing. "locate is offered" means the jiuwen agent (`OPENSKYDIVE_AGENT=jiuwen`) offers the tool;
otherwise the line gives the reason, the same line the bridge's log has when the agent starts. A file that
fails its SHA-256 check is only found at the first call, which then answers "not available" with the reason.
It does not say whether `watch_and_click` is offered: that needs more (see "Turning it on" below), and the
bridge's log says it when the agent starts.

## Settings

| Variable | Effect |
| --- | --- |
| `OPENSKYDIVE_LOCATE=off` | Never offer `locate`, nor `watch_and_click`. |
| `OPENSKYDIVE_LOCATE_BACKEND=mlx\|torch` | Use this backend (default: MLX where it can run, else PyTorch). |
| `OPENSKYDIVE_LOCATE_WEIGHTS=<folder>` | Read the files from this folder instead of the cache. They must be the pinned ones. |
| `OPENSKYDIVE_LOCATE_PRELOAD=1` | Load the model in the background when the agent starts. Off by default: the model then loads at the first `locate` call, which takes several seconds. |
| `OPENSKYDIVE_MODEL_TIMING=1` | For measuring only (MLX): each look's time is split into the wait for the model's thread and its stages (`model_parts` in the run log: `queue`, `prep`, `vision`, `language`, `head`). It forces MLX's work at each stage, so a look may take a little longer. Off by default: nothing is timed or forced. |
| `OPENSKYDIVE_LOCATE_DEVICE=cuda\|cuda:N\|mps\|cpu` | PyTorch only. Default: CUDA, then MPS, the first that is there; the CPU only when named (`cpu`), since a frame takes seconds there. A named device that is not there makes `locate` unavailable. |
| `OPENSKYDIVE_LOCATE_DTYPE=float32\|float16\|bfloat16` | PyTorch only. Default: bfloat16 on CUDA cards that support it, else float16; float16 on MPS; float32 on the CPU. |
| `OPENSKYDIVE_LOCATE_THREADS=<n>` | PyTorch only: at most this many CPU threads. |

## What the tools answer

`locate` gives a candidate, not a finding: the model points at what looks most like the
description even when it is not there, and its score does not tell (on two machines, targets
that were not there scored 0.65 to 0.92, as high as those that were). So the answer also says what
text the picture shows under the point (the driver's text recognition: macOS Vision, Windows
OCR), for the agent's model to judge, or that it could not check (no text there, or no text
recognition, as on Linux). With no text right under the point, the nearest line within 24 px is
given with its distance: the model's point often lands on a button's edge.

Only a score below 0.1 (`OPENSKYDIVE_LOCATE_MIN_SCORE`) is answered "not found": that is a picture
where nothing stands out. Any other point is a candidate. Near a given floor, devices answer
differently: the same absent target scored 0.48 on a Linux GPU and 0.57 on a Windows CPU. For a
small target in a large window, give `region` around where it should be: in a 1944x1215 picture a
22 px target was hit 17 times in 100 in the whole picture, 99 in 100 with a region (desktop run of 2026-12-16). Below 0.5 and
without a region, the answer suggests looking again with one around the candidate. A "not found"
gives no point at all, not even the model's guess.

A call takes about 1 s once the model is loaded: one read of the window's picture, the model, and
a second read with text recognition for the check. Nothing in it waits for ever: the picture read
gives up after 10 s, keeping the point after 10 s, the check after 15 s (the candidate is then
given unchecked), and the model after 60 s (300 s on the call that also loads it). The model's
thread cannot be stopped, by its limit or by a stop, so until it ends later calls answer "Not available: the
local model is still working on an earlier picture that took too long" rather than run beside it. A check
that fails or runs out of time is said ("Not checked: the window could not be read again."), and the answer
then gives the point as numbers only, without the kept name (`osd_locate_N`): a driver call cut off by its
limit resets the driver, which drops the names it keeps.

## `watch_and_click`: repeated clicking (off by default)

`watch_and_click` clicks the same kind of target again and again, with the real mouse: a counter's
button, a Next button that stays put, or a game's lit cell inside an area you agree to. It is the
only local tool that holds your mouse for a stretch of clicks.

### Turning it on

There is no switch of its own. It comes with `locate`, on the same model and the same files (nothing
more to download), and is offered when all of these hold:

- `locate` is offered (`OPENSKYDIVE_AGENT=jiuwen`, a backend and the files: sections 1 to 4 above).
  `OPENSKYDIVE_LOCATE=off` turns both off.
- The model is not on the CPU: with `OPENSKYDIVE_LOCATE_DEVICE=cpu` it is not offered (a picture is
  about 2 s old before the model answers).
- The driver has text recognition: macOS and Windows. Not on Linux.
- The desktop's idle time can be read, so that it can stop when you use the mouse or keyboard.

Its area mode (`region`) also needs:

- the app in front to be readable (macOS; Windows: the foreground window's process);
- the pointer and the input by kind to be readable (macOS; Windows: the pointer and the left button);
- an overlay that shows the question's picture. This app's overlay says so with every task (`ui:
  ["confirm_picture"]`); a task started without it (`qa/live/bridge_task.py`, an older overlay) gets
  "Not run: the overlay in use cannot show the area's picture".

The bridge's log says which when the agent starts: "watch_and_click is not offered: …" with the
reason, or "watch_and_click is offered without `region`: …".

Limits for both modes: `max_seconds` (default 30, at most 120) and `max_clicks` (default 200, at most
1000), and a `target` of at most 80 characters.

### The two modes

**Control mode (A): one control, in one place.** `watch_and_click(app, target)`. It looks once (the
window's picture with its text, and the model) and asks you about that control every time it starts,
even with confirmations off, saying what text is under the point. After your yes it takes the control
from a new look, and before every click the control must still be the same: in the same place in the
window, with the same text, the same text beside it, mostly the same window text (numbers aside, so a
counter may count), and the same look. If anything differs it stops and says what. It does not follow
a target that moves. Clicks are at least 0.2 s apart, and a picture more than 1 s old when the model
answers is read again (twice in a row, and it stops).

**Area mode (B): an area you agree to.** `watch_and_click(app, target, region=[x0, y0, x1, y1])`, for a
target with no text that shows somewhere new each time (a game's lit cell). The area is in the window
picture's pixels: at least 112 px each way, at most 60% of the window and 90% of its width or height,
clear of the window's own close, minimize and zoom buttons. It asks you every time it starts, even
with confirmations off, with a picture of the area (outlined) and the first target (ringed, zoomed
when small), the text inside the area, and how to stop. Then it clicks, again and again, blocks like
the first one it found there: the same colour, about the same size, no text on them. Clicks are at
least 0.1 s apart, and none is sent more than 0.6 s after its picture was asked for.

Every click of either mode goes through the bridge with the agreement: it is not asked about again,
but Private mode, the mode, a pause and your hands still apply. Its clicks are the agent's own input,
so they do not pause the run, and it never brings an app to the front itself (the first click does,
as the question says). The run log keeps the number of clicks, why it stopped and each cycle's times
(for a picture without a target, a reason code such as `text_on_block`); in the area mode each cycle is
its own `watch_cycle` line, written as the cycle ends, and a call stopped from outside (a new
instruction, the app closing) still writes what it did, as `stopped`; not the target's words (only
their length), never the window's text, and never the question's picture.

### How to stop it

| | Control mode | Area mode |
| --- | --- | --- |
| Keyboard | Esc Esc, as for any task | **Esc** (one press; the pill says so while it clicks), or any key |
| Mouse | moving it, or a click | moving it; the wheel, the right or another button, the left button held |
| Overlay | Stop, Pause (⌘P / Ctrl+P in the panel) | none: the pill cannot be clicked while it lets clicks through |
| Remote client | stop, or new work | stop, or new work |
| Another app comes to the front | stops | stops |
| A new instruction, a pause or a stop | ends the agreement for good | ends the agreement for good |
| Limits | `max_seconds`, `max_clicks` | the same, and: no target for 3 s or 15 pictures; 3 clicks in a row that changed nothing |

When it stops for your mouse or keyboard, the run pauses, as for any step.

### What is guaranteed

These hold whatever the model answers, because the bridge checks each click itself, reading the app,
the window and the point from the click's own code:

- **Asked every time it starts**, even with confirmations off. Nothing is read for a click Private mode
  would refuse. The area mode's question is never asked without its picture, and the overlay offers
  Allow only once it has shown the whole picture (when the question is taller than the panel, the panel
  says which way to scroll and offers "Show the rest", which only scrolls, up or down, towards the part
  not yet seen; earlier requests above it fold to two
  lines meanwhile); remote clients get the question without the picture
  or the window's text. The control mode's question does quote the text recognised under the point and
  your target as the model was given it (each cut to 80 characters), and remote clients get that
  question as it is (keys scrubbed, as in everything the bridge sends).
- **Every click lands where you agreed**: in the control mode, inside the control's box (with 8 px
  around it) in the window asked about; in the area mode, inside the area (4 px in from its edge) in
  that window. A click outside, in another window or another app, beyond the number of clicks or past
  the time limit is not run.
- **The window's own close, minimize and zoom buttons are never clicked.**
- **It stops without clicking** when the window's title or size changes (the driver itself refuses a
  click on a window that changed size), and when another app comes to the front. Where the app in front
  cannot be read, the control mode stops after its first click and the area mode is not offered.
- **A pause, a stop or a new instruction ends the agreement**, even one waited out inside a click's
  check; a later click it would have covered is not run.
- **Area mode: nothing is clicked until the overlay has stepped aside.** After your yes the bridge tells
  the app (`hands` busy) and waits up to 1 s for its answer that the bar lets clicks through, holds Esc
  as the stop key and shows only the pill. No answer, or a no: not one click. On every way it ends the
  bridge says `hands` free and the bar takes clicks again; the app also puts it back by itself 5 s after
  the agreement's end (300 s at most, timed on a clock that setting the time does not move), when the
  bridge exits, and when the task ends, fails, pauses or asks a question. Esc then puts the bar back and
  tells the bridge to stop from the app itself, without waiting for the overlay's page. A task another agent
  started over MCP gets no area agreement.
- **Area mode: at most one click after your input begins.** Your input is told from its own clicks by
  kind, checked before each look, before the model, before the bridge is asked and just before the
  click: the pointer by where it is, keys, the wheel and the other buttons by their own idle time
  (macOS), the left button held down, and the desktop's idle time. Input that begins just after the last
  check lets that one click go; it stops at the next check. Not covered: see the limits below (a short
  left click where the pointer already is; on Windows, keys, the wheel and other buttons).

### What is best effort

- **Whether it clicks the thing you mean.** The model gives its best candidate even when the target is
  not there (see `locate` above); the question says so.
- **Control mode:** the same control is told by its place, its text, the text beside it, most of the
  window's text and its look. Rows or dialogs that differ only in their numbers ("Invoice 1043",
  "Invoice 1044") are not told apart; nor is a control whose text, neighbours, window and look stayed
  the same while its meaning changed (the click limit bounds that).
- **Area mode:** each click's block must look like the first one (colour, size, no text), so something
  else in the area that looks the same may be clicked. It stops when the window around the area changes,
  something large comes over the area, or new words show in it; a small pop-up inside the area may not be
  noticed. A line of symbols only (`?`, `✕`, `⚠`, `||`), with no letter or digit, no longer stops it,
  wherever it shows. A line that was there when you agreed, read in its own place with one letter swapped
  for a look-alike (`l`/`i`/`I`/`!`/`|`, `f`/`t`, `c`/`e`, `u`/`v`; "buy a lite" for "Buy a life"), does not
  stop it either, if the line has 6 or more characters and no digit or CJK character; "Buy a lift",
  "Cancel?" or "请关闭电源" still stops it. A real one-letter change between look-alikes in place ("file" to
  "tile", "fill" to "till") is taken for a misreading and does not stop it. Punctuation that recognition
  reads on and off ("Buy a life." for "Buy a life") stops it, on the safe side. As before, numbers in a line are not compared ("Score 12" to
  "Score 13", but also "1 item" to "99 item"), and a line that was there, shown again elsewhere in the
  area, does not stop it.
- **Control mode, your input:** only the desktop's idle time is read, so input right next to one of its
  own clicks is hidden by it. The desktop check allows at most 2 clicks after the first key; a short key
  tap that falls on one of its clicks can go unnoticed.

### Known limits of `watch_and_click`

- **The half second after your yes**: input there is taken for your answer's own (the release of the
  click or key that said yes) when only the desktop's idle time shows it. In the control mode that is
  any input; in the area mode on macOS only a short left click where the pointer already is (the
  pointer, keys, the wheel, the other buttons and a held left button are read by kind); on Windows also
  keys, the wheel and the other buttons. Esc stops the area mode whenever it is pressed.
- **Area mode, small icons**: an icon of a few pixels on a block (under about 1% of it, such as 2x2 px
  on a 32 px block) leaves it even enough to pass as the agreed kind, and it is clicked.
- **Area mode, a look-alike that shows only after your yes**: a block of the same colour and size,
  without text, that appears in the area after the question cannot be told from the target.
- **A window number passing to another window is not verified**: every look and click names the window
  asked about by its number and stops when its title or size changed; whether the driver can give that
  number to another window of the app (after the first closes) has not been checked.

- **Pointer tolerance (area mode) is 0 px until measured on the desktop**: where the driver leaves the
  pointer after a click is not yet measured, so for now any pointer position other than where the last
  click left it counts as yours. If the driver moves the pointer by a pixel after a click, the area mode
  would stop at once, as if you had moved it.
- **Blind spots (area mode)**: a short left click of yours where the pointer already is, with no movement,
  followed at once by its own click; and a movement that starts and ends inside one of its own clicks.
- **Windows gives no idle time by kind of input**: there the area mode reads only the pointer and the left
  button by kind; keys, the wheel and the other buttons are left to the desktop's idle time, so the
  "at most one click" bound does not cover them there.
- **Not verified on a real Windows machine**: the app in front, the input by kind, the overlay stepping
  aside (Tauri's click-through) and Windows text recognition.
- **Linux: off**, both modes. No text recognition in the driver, and the area mode's checks for pop-ups
  over the area are not verified there.
- **The control mode does not ask the overlay to step aside**; only the area mode does. A click at a
  point the bar covers would land on the bar, so keep the bar off the control.
- **The driver's pointer overlay** can cover the area while it clicks, and may slow closely spaced clicks;
  `qa/local-model/click_bench.py --pointer both` measures the second.
- **A translucent dimming layer on a dark page** may not change the picture enough to be noticed.
- **About half a second** from the picture it looks at to the click, in which what happens in the area is
  not seen.
- **The overlay stepping aside, and Esc or a moved mouse stopping it, through the real app** are tested
  offline (bridge, core and overlay); `click_bench.py` answers the overlay's part itself, so they are a
  separate desktop check with the app.

### Where it is offered

| Platform | Control mode | Area mode |
| --- | --- | --- |
| macOS | On | On |
| Windows | On where the idle time can be read; not yet checked on a Windows machine | Offered where the app in front and the pointer can be read; not yet checked on a Windows machine |
| Linux | Off: no text recognition | Off |

### The screen stream (macOS)

The screen stream is a small native macOS program (ScreenCaptureKit, in `bridge/native/screen-stream`). While
the area mode runs it keeps capturing the agreed window and puts the newest frame in shared memory, where the
local model takes it for each look. The same frames go to the checks made on every picture (the window moved
or changed size, something came over the area), and it publishes the app in front every 10 ms. It writes no
file and records no video. It needs macOS's Screen Recording permission only because macOS puts reading the
screen's pixels under that permission.

Why it is needed: the area mode clicks only on a picture at most 0.6 s old (`watch_area.MAX_AGE`). Without the
screen stream each look asks the driver for a picture, which takes 0.2–0.6 s, so pictures come too late to
click on and the area mode stops with "the pictures were too old to click on, several in a row" (`too_slow`).
None of the checks is relaxed with or without it.

It is macOS only. **The macOS app** (`scripts/build-dmg.sh`, the DMG) has it inside
(`openSkydive.app/Contents/Helpers/OpenSkydiveScreenStream.app`). The first time the area mode needs it, the bridge
copies it to `~/Library/Application Support/openSkydive/` and runs that copy: inside the app, macOS counts it as
part of openSkydive for Screen Recording, and the app's own signature changes with every update. The copy is
checked (its signature and its identifier) before it runs, and replaced when an update brings a different one,
never while it is streaming. **A checkout** builds it from source, once:

```sh
scripts/build-screen-stream.sh     # needs the Command Line Tools (xcode-select --install)
```

This writes `build/native/OpenSkydiveScreenStream.app` (`OPENSKYDIVE_SCREEN_STREAM` points the bridge at a
build elsewhere). Either way, switch it on in System Settings → Privacy & Security → Screen & System Audio
Recording, where it shows as `OpenSkydiveScreenStream` (macOS adds it to that list the first time it starts
without the permission). It is signed with a fixed identifier, so the permission survives rebuilds and app
updates.

What macOS keeps with the permission is the requirement the helper was signed with when it was granted. For an
ad-hoc build (no `APPLE_SIGNING_IDENTITY`, today's DMG) that is only the identifier
`dev.thinkflowlab.openskydive.capture`: any program you run that is ad-hoc signed with that identifier gets the
same Screen Recording permission. A build signed with a Developer ID also names the signing team, so only that
team's builds match. The ad-hoc gap is accepted for now; signing the app with a Developer ID will close
it. Going from an ad-hoc build to a Developer ID one should keep the permission (the kept
requirement names only the identifier); going back asks again. Neither move has been tried yet.

Without it the bridge's log says "the screen stream helper is not built … run scripts/build-screen-stream.sh",
and the area mode uses the driver for every look as above; the same happens if it cannot start (no
permission). The control mode does not use it. Windows and Linux have no screen stream yet.

## Memory

Once loaded the model holds about 4.5 GB in 16-bit precision (about 9 GB in float32 on a CPU),
plus about 1.5 GB to work. Before PyTorch loads it, the free memory on the device is checked (on a
CUDA card shared with other programs, what is free now); with too little, `locate` answers "not
available: only N GB free" and tries again at the next call. A load that fails for any other
reason is not tried again until the bridge restarts. The load time is written to the run log
(`load_ms`) with the call that loaded it.

## Known limits

- **The score does not say whether a target is there**: the model points at what looks most like the
  description even when it is absent, so `locate` answers a candidate with the text under it to judge.
- **Small targets in the whole picture**: a 22 px target in a 1944x1215 picture was hit 17 times in 100;
  with a `region` around it, 99 in 100. Give `region` when the target is small.
- **Memory**: about 5 GB from the first load until the bridge exits.
- **The model's thread cannot be stopped**: past its time limit the call answers "Not available: the local
  model did not answer within 60 s", and until the thread ends (also after a stop) later calls answer "Not
  available: the local model is still working on an earlier picture".
- **A driver call cut off by its limit resets the driver**: a picture read, keeping the point or the check that
  runs out of time is cancelled, and the driver's names from before (`osd_locate_N` from earlier answers) are
  gone; using one then fails with a NameError, never clicks elsewhere. After a check that failed, the answer
  gives the point as numbers only.
- **Linux has no text recognition** in the driver, so the check under the point says "unchecked" there.
- **Windows**: where symbolic links cannot be made and the Hugging Face cache is on another drive, staging the
  files fails ("not available"). Windows text recognition for the check is not yet verified on real hardware,
  nor PyTorch on MPS.
- **Window titles**: a title that contains `onScreen=false` or `Coordinate mapping: stale` makes the picture
  wrongly unusable (cautious: never wrongly usable).
- **`watch_and_click`**: its own limits are in [its section](#known-limits-of-watch_and_click).
