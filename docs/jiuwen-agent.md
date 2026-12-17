[← openSkydive](../README.md)

# The jiuwen agent (opt-in)

Set `OPENSKYDIVE_AGENT=jiuwen` to run tasks with an agent assembled on openJiuwen's `DeepAgent` instead of
the default one. Unset, or set to `default`, the default agent runs as before. Any other value stops the
bridge with an error that names the variable, so a misspelling never runs an agent you did not pick.

It uses the same model settings, keys, modes, Private mode and checks as the default agent, and has two tools:

- `computer_use`, the default agent's tool, unchanged;
- `run_plan`, which carries out several steps in one app in one model call: clicks, typing, keys,
  scrolls and waits, each by an element of the app's tree. Each step can carry a check, such as a text that
  must be in the tree afterwards. The plan stops at the first check that fails, at a dialog or sheet that
  opens, or when you pause, stop or change the instruction. A step the plan counts as risky (one the gate
  would ask about, a shortcut not known to be harmless, keys it cannot read, typing into whatever has the focus)
  is asked about first. In a dry run and in Guide mode each step is shown in turn and none runs.

These tools are only on the jiuwen agent; the default agent does not have `run_plan`. Making the jiuwen
agent the default is a separate step, for later.

What it sends to the model provider is what the default agent sends: your task, and the screenshots and
accessibility text of the app it works in. `run_plan`'s answer to the model holds the app's accessibility
text after the plan and, when a check fails, up to three short lines of what the app shows instead, with
keys held in the bridge's environment replaced.

It keeps a run log on this computer, one JSONL file per run, the latest 20, in `runs` beside the file the app
writes for the bridge (or in the folder `OPENSKYDIVE_RUN_LOGS` names; `off` turns it off). It holds timings
and step kinds, not your task, window titles, trees or code; typed text only by its length. From a
checkout, `uv run scripts/run-times.py` prints where the latest runs spent their time (preparing, the
model, the driver and each plan step), per run and as medians.

Both agents list the running apps once before a task's first step, and again when an app quit or restarted
since it was last read, so a read finds the app's new process. The list is not sent to the model.

## The local model: `locate` (off by default)

The jiuwen agent can also find a described target ("the third star") in an app's window with a vision model
that runs on this computer, GUI-Actor-2B, and click it there. It is off by default: openSkydive does not ship
the model or its runtime, and the bridge never downloads anything. It turns on when all three are there:

1. **The jiuwen agent**: `OPENSKYDIVE_AGENT=jiuwen` (above).
2. **A backend** in the bridge's environment, after `scripts/start.sh` has set it up once. On Apple silicon:

   ```bash
   uv pip install --python bridge/.venv -e "bridge[local-mlx]"
   ```

   On Linux or Windows with an NVIDIA card it is PyTorch instead (`bridge[local-torch]`, after the CUDA build of
   `torch` and `torchvision`): see [docs/local-model.md](local-model.md#1-install-a-backend-into-the-bridges-environment).
   About 780 MB.
3. **The model's files**, about 4.5 GB, at the pinned revision, into the Hugging Face cache
   (`~/.cache/huggingface/hub`):

   ```bash
   bridge/.venv/bin/hf download microsoft/GUI-Actor-2B-Qwen2-VL "model.safetensors" "config.json" "generation_config.json" "preprocessor_config.json" "chat_template.json" "tokenizer.json" "tokenizer_config.json" "vocab.json" "merges.txt" "added_tokens.json" "special_tokens_map.json" --revision 8f87b366d004425a9823502553e2097c71116ece
   ```

   The bridge checks each file's SHA-256 before it loads the model; to check the large one by hand, see
   [docs/local-model.md](local-model.md#3-what-the-bridge-checks).

It needs about 5 GB of memory while loaded (Apple silicon, or an NVIDIA card; a CPU only when you ask for it).
A call takes about 1 s. To see whether it is on, and why not:

```bash
cd bridge && .venv/bin/python -c "import os; from openskydive_bridge.locate_model import choose, Unavailable; b = choose(os.environ); print('locate is not offered: ' + b.reason if isinstance(b, Unavailable) else 'locate is offered')"
```

The bridge's log says the same line when the agent starts. `OPENSKYDIVE_LOCATE=off` turns it off again;
`OPENSKYDIVE_LOCATE_PRELOAD=1` loads the model when the agent starts instead of at the first call. Settings,
what `locate` answers and its known limits: [docs/local-model.md](local-model.md). Licences: the model's
weights are MIT, built on Qwen2-VL-2B-Instruct (Apache 2.0); the code adapted from GUI-Actor is MIT (see
[Acknowledgements](../README.md#acknowledgements)).

## Repeated clicking: `watch_and_click` (off by default)

With `locate` on, the jiuwen agent can also click the same kind of target again and again with the real
mouse, using the same model and files (nothing more to download). There is no switch of its own: it is
offered with `locate` on macOS and Windows (the driver's text recognition), where the desktop's idle time
can be read, and not with `OPENSKYDIVE_LOCATE_DEVICE=cpu`. `OPENSKYDIVE_LOCATE=off` turns it off too. Not on
Linux. The bridge's log says when it is not offered, and why.

- **Control mode**: one control in one place (a counter's button, a Next button that stays put). Before each
  click it checks that the control is still the same: place, text, the text beside it, the window's text,
  its look. It stops when any of them changes.
- **Area mode** (`region`): a target with no text that shows somewhere new each time (a game's lit cell),
  inside an area of the window you agree to. Also needs the app in front and the pointer to be readable,
  and this app's overlay to show the question's picture.

It asks you every time it starts, even with confirmations off (the area mode with a picture of the area).
Default limits 30 s and 200 clicks, at most 120 s and 1000.

**To stop it**: in the area mode, press **Esc** once or move the mouse (the pill says so; while it clicks,
the bar lets clicks through and cannot be clicked). In the control mode, Esc Esc, Stop, or using the mouse or
keyboard. Both stop when another app comes to the front, at their limits, and with a pause, a stop or a new
instruction.

**Guaranteed**, whatever the model answers, because the bridge checks each click itself: every click lands
inside the control or the area you agreed to, in that window; it is asked every time it starts; in the area
mode nothing is clicked until the overlay has said it stepped aside and holds Esc, and at most one click is
sent after your input begins (with the exceptions in the docs). **Best effort**: whether what it clicks is
the thing you mean. Details, the known limits (among them: the pointer tolerance is not yet measured on the
desktop, and nothing is verified on a real Windows machine yet):
[docs/local-model.md](local-model.md#watch_and_click-repeated-clicking-off-by-default).
