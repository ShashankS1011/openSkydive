# Contributing to openSkydive

Thanks for helping. openSkydive sees your screen and clicks and types in your apps, so a few rules below keep
it safe to run. Everything else is here to make your first pull request quick.

## Ways to help without writing code

- **Try it on your system** and say what happened. A result from another desktop is a contribution: another
  OS, display scale, keyboard layout, language or app. A success is useful too.
- **Reproduce an open bug**, or confirm that a fix works for you, on the issue or pull request.
- **Review a pull request.** Read the change, ask a question, or describe a case the author missed.
- **Answer a question** in [Q&A](https://github.com/ThinkFlowLab/openSkydive/discussions/categories/q-a).
- **Improve the docs.** If a step in the README did not work for you, the fix is a good first pull request.

## Find something to work on

- Issues labelled [`good first issue`](https://github.com/ThinkFlowLab/openSkydive/issues?q=is%3Aopen+label%3A%22good+first+issue%22)
  are small and say what done looks like. [`help wanted`](https://github.com/ThinkFlowLab/openSkydive/issues?q=is%3Aopen+label%3A%22help+wanted%22)
  issues are larger.
- Say on the issue that you are taking it, so two people do not build the same thing.
- Small fixes and docs can go straight to a pull request. For a new feature, a change to the protocol, or
  anything that changes when the agent asks first, open a [proposal](https://github.com/ThinkFlowLab/openSkydive/issues/new?template=proposal.yml)
  and agree on the scope before you build it.

## Set up a checkout

You need [uv](https://docs.astral.sh/uv/), [Rust](https://rustup.rs), [Node.js](https://nodejs.org) and Git.
On macOS also the Command Line Tools (`xcode-select --install`); on Debian or Ubuntu, the packages in
`scripts/linux-packages.txt`.

```bash
git clone https://github.com/<you>/openSkydive && cd openSkydive
scripts/start.sh --demo
```

The first run takes a few minutes, once. It installs the agent and the bridge into `bridge/.venv` and the
overlay's packages into `node_modules`, then opens the overlay with a scripted agent. `--demo` needs no model
key and clicks nothing. To run the real agent, start without `--demo` and add a key:
[Quick start](README.md#quick-start).

On Windows, in PowerShell: `scripts\setup-agent.ps1`, then `npm install` and `npx tauri dev`.

## Check your change

`scripts/test.sh` runs every suite. Run `scripts/start.sh --demo` once before it, so that the environments it
uses exist. Continuous integration runs the same suites, one job each, and all four must pass before a pull
request can merge:

| CI job | What it runs | One file at a time |
| --- | --- | --- |
| `overlay` | `npx tsc --noEmit`, `npx vitest run` | `npx vitest run tests/voice.test.ts` |
| `core` | `cargo test` and `cargo clippy -- -D warnings` in `src-tauri`, and the build scripts' tests in `scripts/tests` | `cargo test --lib keys` in `src-tauri` |
| `bridge` | `pytest` in `bridge` | `bridge/.venv/bin/python -m pytest bridge/tests/test_gate.py -q` |
| `actionlint` | the workflow files in `.github/workflows` | CI only |

CI does not run on draft pull requests. Mark yours ready for review when you want the checks. Until your first
pull request is merged, the checks on a pull request from a fork start after a maintainer approves the run.

`scripts/test-live.sh` runs the real agent and model in Dry run. It needs `OPENROUTER_API_KEY`, the macOS
permissions and a few cents of credit. It is optional; say in the pull request whether you ran it.

## Where things live

| Area | Start here |
| --- | --- |
| The bar, screen ink, the mascot, voice | `src/ui/`: `view.ts`, `inkView.ts`, `mascotView.ts`, `voice.ts` |
| Overlay state, shortcuts, the protocol in TypeScript | `src/core/` |
| The Settings and welcome windows | `src/settings/`, `src/welcome/` |
| Windows, tray, hotkeys, keychain, the bridge process, the MCP socket | `src-tauri/src/` |
| When the agent asks first | `bridge/openskydive_bridge/gate.py`, `confirmation.py` |
| Pause, resume and stop | `bridge/openskydive_bridge/arbiter.py`, `hands_off.py` |
| Private mode: which apps the agent may use | `bridge/openskydive_bridge/scope.py` |
| Models and providers | `bridge/openskydive_bridge/model_config.py` |
| The agents | `real_agent.py` (default), `jiuwen_agent.py` (opt-in), `fake_agent.py` (`--demo` and tests) |
| The MCP server | `bridge/openskydive_bridge/mcp_server.py` |
| Keys kept out of text and logs | `bridge/openskydive_bridge/redact.py` |
| The contract every part tests against | `protocol/fixtures.jsonl` |
| Installers | `scripts/build-dmg.sh`, `scripts/build-exe.ps1`, `scripts/build-linux.sh`, `scripts/bundle-runtime.*` |
| Logo and icons | `brand/`, then `scripts/export-icons.sh` |

## Rules

1. **Tests never touch your real screen, the network or a model.** Use the scripted agent and the fakes in
   `bridge/tests/` (`desk_fakes.py`, `fake_app.py`). A test that needs the real thing is marked `live` and
   runs only from `scripts/test-live.sh`.
2. **Keep the safety behaviour.** Asking before risky steps, Esc Esc, pausing when you touch the mouse or
   keyboard, and Private mode's one app stay as they are. A change that makes the agent ask less often needs a
   proposal first.
3. **Keys never appear in text.** Not in logs, errors, events, tests or fixtures. Keys come from the keychain
   or the environment; `redact.py` scrubs what the bridge sends.
4. **No telemetry.** A new network destination, permission or file on disk is named in the pull request and in
   the README's [What leaves your computer](README.md#what-leaves-your-computer).
5. **Pin what you add.** Give a new dependency a version range and say why it is needed. Pin GitHub Actions by
   full commit SHA, as the existing workflows do.
6. **Change the protocol first.** A new or changed event goes into `protocol/fixtures.jsonl`, which the
   TypeScript, Rust and Python tests all read.
7. **Match the code around you.** Rust is formatted with `rustfmt` (`src-tauri/rustfmt.toml`) and must pass
   `clippy -D warnings`. TypeScript and Python have no formatter yet.

## Recipes

### Teach "asks first" another language

The agent asks before a step whose title, code or pressed button names something hard to take back: sending,
deleting, paying, buying, publishing.

1. Add the words to `_RISKY_ELSEWHERE` in `bridge/openskydive_bridge/gate.py`. Words that confirm a dialog
   ("OK", "Confirm") go into `_CONFIRM`, which is read only in a button's label. Chinese, Japanese and Korean go
   into `_RISKY_CJK`.
2. Leave out words that also have a harmless meaning, and say so in the comment above the list, as it does for
   German *zahlen* and Russian *перевести*.
3. Add cases to `bridge/tests/test_risky_elsewhere.py`: titles and labels that must ask, and harmless ones that
   must not.

[#41](https://github.com/ThinkFlowLab/openSkydive/pull/41) added Russian this way. Say on
[#83](https://github.com/ThinkFlowLab/openSkydive/issues/83) which language you are taking.

### Add a model provider

A provider is listed in five places. Change them together:

1. `bridge/openskydive_bridge/model_config.py`, `_PROVIDERS`: its address and the variable that holds its key.
2. `src-tauri/src/keys.rs`, `key_variable` and `KNOWN`: the same key variable, so the app finds the key in
   the keychain. A provider that runs locally needs none.
3. `src-tauri/src/model_ref.rs` and `src/core/modelRef.ts`: the provider's name.
4. `src/settings/settingsView.ts`: the line under the Model field that lists the providers.
5. The README's [Models](README.md#models) section.

Tests go in `bridge/tests/test_model_config.py`, `tests/modelRef.test.ts` and the tests in `model_ref.rs`.

### Add an MCP tool

Tools live in `bridge/openskydive_bridge/mcp_server.py`, in the `drive` set (`begin`, `observe`, `act`,
`finish`) or the `handoff` set (`run_task`, `set_mode`). Add a test to `bridge/tests/test_mcp_server.py` and
describe the tool in the README's [MCP section](README.md#use-it-from-other-agents-mcp).

## Pull requests

- **One change per pull request.** Two fixes are two pull requests.
- **Keep it small.** Aim for under 300 changed lines of code. Tests, docs and generated files such as lock
  files are not counted. Above 500, say in the description why it is one pull request.
- **Title:** `[Fix]`, `[Feat]`, `[Docs]`, `[CI]` or `[Chore]`, then what changes for the user, for example
  `[Fix] Grey out the mic and say so when voice is not available`. Pull requests are squash-merged, so the
  title becomes the commit on `main`.
- **Fill in the template.** Start with why: the problem, and who has it. The `pr-text` check reads the title
  and the description and lists what is still missing. Edit them and it runs again. It does not block a
  merge.
- **A fix comes with a test** that fails without it.
- **Anything you can see** comes with a before and after picture or clip.
- **Licence.** Contributions are licensed under [Apache-2.0](LICENSE). No sign-off line is needed.

The maintainers in [`.github/CODEOWNERS`](.github/CODEOWNERS) are asked for a review automatically. If a week
passes without a reply, mention one of them on the pull request.

## Using AI tools

AI tools are welcome. You are responsible for what you submit:

- **Read every line** of the change and be able to explain it without the tool.
- **Run the checks yourself** and paste what they printed. List the checks you could not run; a result the
  tool wrote is not a test result.
- **Say which tool you used** and for what, in the pull request.
- **Edit what it wrote** in issues and comments, so they are accurate and short.

Coding agents should read [AGENTS.md](AGENTS.md). A pull request its author has not checked or cannot
explain may be closed.

## Safety when you review

A branch can click and type in your apps and read your keys. Do not run someone else's unreviewed branch on
your own desktop or with your own keys. Read the diff first, including scripts and workflows, and try it in a
virtual machine or a spare user account.

Report vulnerabilities privately: see [SECURITY.md](SECURITY.md). Everyone taking part follows the
[Code of Conduct](CODE_OF_CONDUCT.md).
