<p align="center">
  <img src="brand/banner.svg" width="840" alt="openSkydive. Command your desktop as fast as you can say it. Any model. 10x faster than traditional computer-use agents.">
</p>

# openSkydive: the open-source alternative to OpenAI Skydive

**openSkydive is a free desktop agent for macOS, Windows and Linux.** Say or type a task, and an agent clicks
and types through your apps to do it. Use any model, including one that runs on your own computer with Ollama
or LM Studio. Claude Code, Codex, Cursor and other MCP clients can drive it too.

https://github.com/user-attachments/assets/86c48cc8-d33d-4a9b-8b21-6c6cd51c13e8

<p align="center"><sub>openSkydive in 90 seconds. The click test runs in real time. The four tasks are the scripted demos below, sped up. The narration is AI-generated.</sub></p>

<p align="center">
  <b><a href="#download">Download</a></b> ·
  <a href="#what-it-can-do">Demos</a> ·
  <a href="#quick-start">Quick start</a> ·
  <a href="#openskydive-vs-openai-skydive">Compare with OpenAI Skydive</a> ·
  <a href="#frequently-asked-questions">FAQ</a> ·
  <a href="#use-it-from-other-agents-mcp">MCP</a> ·
  <a href="https://thinkflowlab.ai/openskydive/">Website</a>
</p>

<p align="center">
  <a href="https://github.com/ThinkFlowLab/openSkydive/actions/workflows/build.yml"><img src="https://github.com/ThinkFlowLab/openSkydive/actions/workflows/build.yml/badge.svg" alt="Build installers"></a>
  <a href="https://github.com/ThinkFlowLab/openSkydive/releases/latest"><img src="https://img.shields.io/github/v/release/ThinkFlowLab/openSkydive?label=alpha&color=orange" alt="Latest alpha release"></a>
  <a href="LICENSE"><img src="https://img.shields.io/badge/license-Apache--2.0-blue" alt="License: Apache-2.0"></a>
  <img src="https://img.shields.io/badge/macOS-14%2B-black?logo=apple" alt="macOS 14 or later">
  <img src="https://img.shields.io/badge/Windows-supported-0078D4?logo=windows" alt="Windows">
  <img src="https://img.shields.io/badge/Linux-X11-FCC624?logo=linux&logoColor=black" alt="Linux, X11 sessions">
  <img src="https://img.shields.io/badge/MCP-server-6E56CF" alt="MCP server">
</p>

## Download

<p align="center">
  <a href="https://github.com/ThinkFlowLab/openSkydive/releases/latest/download/openSkydive-macOS.dmg"><img src="brand/download-macos.svg" width="260" alt="Download openSkydive for macOS 14 or later on Apple silicon (DMG)"></a>
  <a href="https://github.com/ThinkFlowLab/openSkydive/releases/latest/download/openSkydive-Windows-setup.exe"><img src="brand/download-windows.svg" width="260" alt="Download openSkydive for Windows x64 (setup .exe)"></a>
  <a href="https://github.com/ThinkFlowLab/openSkydive/releases/latest/download/openSkydive-Linux.deb"><img src="brand/download-linux.svg" width="260" alt="Download openSkydive for Linux x64 (.deb)"></a>
</p>

| System | First launch |
| --- | --- |
| macOS 14 or later, Apple silicon | Drag openSkydive to Applications and open it. The app is not signed with an Apple Developer ID yet, so macOS blocks it once: choose **Open Anyway** in System Settings → Privacy & Security. |
| Windows x64 | SmartScreen warns because the installer is unsigned. Choose **More info → Run anyway**. |
| Linux x64 | `sudo apt install ./openSkydive-Linux.deb`. It needs an X11 session and a system whose python3 is 3.12, such as Ubuntu 24.04. [More on Linux](docs/linux.md) |

[All releases](https://github.com/ThinkFlowLab/openSkydive/releases) · [Run from source](#run-from-source) · [Build the installers yourself](docs/building.md)

openSkydive is a small glass overlay at the top of your screen. Press **⌥Space** (Windows and Linux: **Ctrl+Shift+Space**),
say or type a task, and an agent clicks and types through your apps to do it. The pill shows each step as it
happens. **Esc Esc** stops it at any time.

The agent is [openJiuwen computer-use](https://github.com/openJiuwen-ai/computer-use). It reads each app's
accessibility tree and screenshots, then clicks and types through its own native drivers. You pick the model.
Its harness is described in [Towards Hyper Agents for Long-Horizon Computer Use](https://arxiv.org/abs/2611.36988)
(Yu et al., 2026).

## What it can do

Each clip is a short slice of a long workflow from [OSWorld 2.0](https://osworld-v2.xlang.ai/), a benchmark of
computer-use tasks. These are scripted demos. The steps play from a script in `scripts/demo-grid/`. The pill is drawn
larger than in the app so it stays readable. Recordings of the real agent will replace them.

<table>
  <tr>
    <th width="50%">File an expense claim from a receipt</th>
    <th width="50%">Keep a purchase sheet in sync with chat</th>
  </tr>
  <tr>
    <td><img src="assets/demo/expense-claim.gif" width="100%" alt="The agent finds an order email in Thunderbird, fills in an ExpenseFlow claim form, and asks before it submits the claim."></td>
    <td><img src="assets/demo/purchase-sheet.gif" width="100%" alt="The agent copies approved purchase requests from a team chat into LibreOffice Calc and adds an approval that arrives while it works."></td>
  </tr>
  <tr>
    <td>Finds the order in Thunderbird and fills in the claim form. It asks before it submits.<br><sub>Adapted from the OSWorld 2.0 ExpenseFlow workflow</sub></td>
    <td>Sarah approves two monitors while the agent works. The agent adds her row before it finishes.<br><sub>Adapted from OSWorld 2.0 Task035</sub></td>
  </tr>
  <tr>
    <th>Model a bracket from a drawing</th>
    <th>Ask when two sources disagree</th>
  </tr>
  <tr>
    <td><img src="assets/demo/cad-bracket.gif" width="100%" alt="The agent reads a bracket drawing, builds the part in FreeCAD feature by feature, and exports a STEP file."></td>
    <td><img src="assets/demo/ask-first.gif" width="100%" alt="The agent finds different totals on an invoice and a quote, turns the screen edge amber, and asks before it uses the invoice total."></td>
  </tr>
  <tr>
    <td>Reads the dimensions off the drawing, builds the part in FreeCAD and exports a STEP file.<br><sub>Adapted from the OSWorld 2.0 FreeCAD bracket task</sub></td>
    <td>The invoice and the quote give different totals. The screen edge turns amber and the agent waits for your answer.<br><sub>Inspired by the OSWorld 2.0 proactive-interaction category</sub></td>
  </tr>
</table>

To record the clips again, run `uv run scripts/demo-grid/record.py` (it needs Chrome and ffmpeg).

## Quick start

1. **Install** openSkydive from the [downloads](#download) and open it.
2. **Give it what it needs.** A window asks for two things, and skips any you already have:
   - **Permissions** (macOS only): Accessibility and Screen Recording. The window opens System Settings at the
     right place; turn on **Jiuwen CUA**, the helper openSkydive sees and clicks through.
   - **A model key.** The default model, `openrouter/anthropic/claude-haiku-5.5`, needs an OpenRouter key. Paste
     it there and it goes to the system keychain. Ollama and LM Studio need no key: pick one in Settings →
     [Models](#models).
3. **Ask.** Press **⌥Space** (Windows and Linux: **Ctrl+Shift+Space**), then say or type a task. **Esc Esc**
   stops it at any time.

Open that window again any time from the menu bar: **Permissions and key…** If something does not work,
[check your setup](#check-your-setup).

### Run from source

#### macOS

```bash
git clone https://github.com/ThinkFlowLab/openSkydive && cd openSkydive
scripts/start.sh
```

The first run sets everything up (a few minutes, once). Then a window asks for the two things the agent needs,
and skips any you already have:

1. **Permissions.** Accessibility and Screen Recording. The window opens System Settings at the right place;
   turn on **Jiuwen CUA**, the helper openSkydive sees and clicks through. The window moves on by itself once
   each permission is on.
2. **A model key.** The default model, `openrouter/anthropic/claude-haiku-5.5`, needs an OpenRouter key.
   Paste it there (it goes to the system keychain), or export `OPENROUTER_API_KEY` in your shell profile.

Open that window again any time from the menu bar: **Permissions and key…**

You need [uv](https://docs.astral.sh/uv/), [Rust](https://rustup.rs), [Node.js](https://nodejs.org) and the
Command Line Tools (`xcode-select --install`). `start.sh` says which one is missing.

Without a key, `scripts/start.sh --demo` plays a scripted agent. It needs no key and clicks nothing.

#### Windows

You need Windows x64 with .NET Framework 4.8 (the agent's Windows driver is compiled with its C# compiler),
[uv](https://docs.astral.sh/uv/), [Rust](https://rustup.rs), [Node.js](https://nodejs.org), Git and the Visual
Studio C++ Build Tools. In PowerShell:

```powershell
git clone https://github.com/ThinkFlowLab/openSkydive; cd openSkydive
Set-ExecutionPolicy -Scope Process Bypass -Force
scripts\build-exe.ps1 -Install
```

`build-exe.ps1 -Install` builds the agent and the setup `.exe`, then installs it for the current user.
`Set-ExecutionPolicy -Scope Process Bypass -Force` lets this PowerShell window run the script. SmartScreen warns
on first run because the installer is unsigned. Choose More info → Run anyway.

#### Linux

openSkydive needs an X11 session. On Wayland the agent can read apps, but it can't take screenshots, click or
type. `start.sh` warns when the session is Wayland. Pick an X11 session, such as "GNOME on Xorg" or
"Plasma (X11)", at the login screen.

You need [uv](https://docs.astral.sh/uv/), [Rust](https://rustup.rs), [Node.js](https://nodejs.org), Git and the
packages in `scripts/linux-packages.txt`. On Debian or Ubuntu:

```bash
git clone https://github.com/ThinkFlowLab/openSkydive && cd openSkydive
sudo apt install $(cat scripts/linux-packages.txt)
scripts/start.sh
```

The window that opens asks only for a model key. The overlay, voice and Guide mode differ a little on Linux:
see [openSkydive on Linux](docs/linux.md).

## openSkydive vs. OpenAI Skydive

Both let you control your desktop by voice or text. With openSkydive you choose the system, the model and how
much the agent may do.

| | openSkydive | OpenAI Skydive |
| --- | --- | --- |
| Systems | macOS 14 or later, Windows x64 and Linux x64 (X11) | The ChatGPT desktop app for Mac, on macOS 26 or later |
| Access | Free under [Apache-2.0](LICENSE), with no account. You pay your model provider; a model on your own computer costs nothing. | ChatGPT Pro, except in the EEA, the United Kingdom and Switzerland, or a Business Premium seat. Not included in ChatGPT Plus. |
| Models | Any: OpenRouter, Anthropic, OpenAI, Google, Ollama, LM Studio or an OpenAI-compatible server | OpenAI's models |
| Source code | Open. You can read it, change it and fork it. | Closed |
| What the model gets | Your task, and the accessibility text and screenshots of the apps the agent works in, or of one app in [Private mode](#private-mode) | Live video of your screen and audio from your microphone in voice mode |
| Before risky steps | Tries to ask before sending, deleting or paying. Dry run, Guide and *Ask before every click or keystroke* limit it further. | Asks before it sends a message or shares sensitive information |

What openSkydive does not do yet: listen while it works. In Skydive's voice mode you can redirect a task by
talking over it. That is in [Coming soon](#coming-soon).

Details for OpenAI Skydive are from OpenAI's [access guide](https://learn.chatgpt.com/docs/features/skydive),
[Mac guide](https://help.openai.com/en/articles/20001745-using-skydive-on-your-mac) and
[announcement](https://openai.com/index/meet-skydive/), as of December 2026.

## Features

- **Built for long tasks.** The agent reads each app's accessibility tree as well as screenshots, and its
  harness is made for long work across several apps ([paper](https://arxiv.org/abs/2611.36988)).
- **Voice or text.** Speak while the bar is open, or type. A finished sentence starts the task.
- **Three modes.** Act does the task. Dry run shows each step and clicks nothing. Guide shows you each step to
  do yourself.
- **Asks before risky steps.** Before sending, deleting or paying, the agent asks and waits for you. See
  [How sure is "asks first"?](#how-sure-is-asks-first)
- **Stop and pause.** Esc Esc stops the task. Touching the mouse or keyboard just before the agent acts pauses
  it.
- **Any model.** OpenRouter, Anthropic, OpenAI, Google, Ollama, LM Studio, or any OpenAI-compatible server.
- **MCP server.** Claude Code, Codex, Cursor and other MCP clients can start tasks that show in the overlay.
- **Three looks.** A pill at the top of the screen, a menu bar popover, or Beebou the mascot in a corner.
- **Local history.** Finished tasks are listed on your computer, with no screenshots.
- **Private mode.** The agent sees and acts in one app you pick. See [Private mode](#private-mode).

## Coming soon

- **Duplex voice.** The agent listens while it speaks and works. You can interrupt it mid-task by talking.
- **vLLM-Omni support.** Serve omni-modal models (speech, images and text in one model) with
  [vLLM-Omni](https://github.com/vllm-project/vllm-omni) and point openSkydive at them.
- **Local inference.** A model that runs inside openSkydive, with no key, no network and no separate server.

## How it works

```mermaid
flowchart TB
    U(["You: voice or text"])
    C(["Other agents via MCP"])

    subgraph app ["openSkydive"]
        O["<b>Overlay</b><br/>TypeScript"]
        R["<b>Rust core</b><br/>Tauri 2"]
        B["<b>Python bridge</b>"]
        A["<b>openJiuwen</b><br/>computer-use agent"]
    end

    M[("Model provider")]
    P[["Your apps"]]

    U --> O
    C -->|"127.0.0.1 socket"| R
    O <-->|"commands and events"| R
    R <-->|"one JSON line each way"| B
    B --> A
    A <--> M
    A -->|"clicks and keystrokes"| P
    P -.->|"accessibility tree,<br/>screenshots"| A

    classDef person fill:#dbeafe,stroke:#2563eb,stroke-width:2px,color:#1e3a8a
    classDef core fill:#ede9fe,stroke:#7c3aed,stroke-width:2px,color:#3b0764
    classDef agent fill:#dcfce7,stroke:#16a34a,stroke-width:2px,color:#14532d
    classDef outside fill:#f3f4f6,stroke:#6b7280,stroke-width:2px,color:#111827
    class U,C person
    class O,R,B core
    class A agent
    class M,P outside
    style app fill:transparent,stroke:#a78bfa,stroke-width:2px,stroke-dasharray:6 4
```

The overlay sends commands (`start`, `stop`, `pause`, `answer`) and draws the events that come back (`step`,
`confirm`, `done`, `failed`). The Rust core starts the bridge, registers the global hotkeys and reads keys from
the keychain. The TypeScript, Rust and Python tests all check the same contract, `protocol/fixtures.jsonl`.

## Modes

| Mode | What happens |
| --- | --- |
| Act | The agent does the task. It tries to ask first before sending, deleting or paying. |
| Dry run | The agent plans and shows each step; nothing is clicked or typed. |
| Guide | The agent shows you each step to do yourself. |

The screen's edge glows blue while the agent works, and amber when it needs you.

If you touch the mouse or keyboard just before the agent clicks or types, it pauses. The bar says so, and
**Resume** (or ⌘P in the panel) continues. What you pressed to start the task or to resume doesn't count, and neither do
the agent's own clicks. Turn it off in Settings → Privacy and safety.

### Notes for one app

Keep short notes the agent follows in one app, for example Mail: *Sign emails with 'Best, Sam'*. Add and remove
them in Settings → Notes for one app. A task gets an app's notes when its request names the app, or when that app
was in front as you last opened the bar (on macOS). Other tasks never see them. You can keep notes for 10 apps, 5 notes per
app, 200 characters per note. The check before risky steps never reads notes, and the agent is told that
notes change no confirmation. *Never send notes* keeps them stored and sends none.

### How sure is "asks first"?

openSkydive judges whether a step is risky only from the words the agent uses to describe it. This catches most
risky steps and misses some. For a hard guarantee, turn on Settings → Privacy and safety → *Ask before every
click or keystroke*. With it on, every step that changes anything waits for you.

## Private mode

Turn on Settings → Privacy and safety → *Private mode*, then pick the app to share from the list of running
apps. The agent then works in that app only. The task is not written to History. While a task runs, the
pill and the panel show the app, for example "Sharing: Mail". With Private mode on and no app picked, a task
does not start. The bar says to pick an app, and Settings opens at Privacy and safety. A task from another agent
through MCP is turned down with the same reason.

Before each step runs, openSkydive checks the step's code and refuses any use of the desktop outside the app
you picked. It is a check on the code's text, not a sandbox: code written to get past it could still reach
another app, and whatever the shared app shows goes to the model.
[What the check refuses, and what Private mode does not guarantee](docs/private-mode.md)

## Shortcuts

| Action | macOS | Windows and Linux | Works |
| --- | --- | --- | --- |
| Open the panel / back to the pill | ⌥Space | Ctrl+Shift+Space | anywhere |
| Stop | Esc Esc | Esc Esc | anywhere, while a task runs |
| Pause / resume | ⌘P | Ctrl+P | in the panel |
| Microphone | ⌘D | Ctrl+D | in the panel |
| Act / Dry run / Guide | ⌘1 / ⌘2 / ⌘3 | Ctrl+1 / 2 / 3 | in the panel |
| Allow / skip a confirmation | ⌘↩ / ⌘⌫ | Ctrl+Enter / Ctrl+Backspace | in the panel |
| Run again | ⌘R | Ctrl+R | in the panel |
| History / Settings | ⌘Y / ⌘, | Ctrl+H / Ctrl+, | in the panel |

Each button in the overlay shows its shortcut. The pill shows only ⌥Space and Esc Esc, because the other keys
work only while the panel has the keyboard.

Change any of them in Settings → Shortcuts: click a shortcut and press the new keys. Esc Esc is fixed. Settings →
Shortcuts → *Show shortcuts on buttons* hides the key caps.

## Models

Pick a provider and a model in Settings → Models, or set `OPENSKYDIVE_PROVIDER` and `OPENSKYDIVE_MODEL`. openSkydive reaches every
provider through its OpenAI-compatible endpoint.

| Provider | Key |
| --- | --- |
| OpenRouter (default) | `OPENROUTER_API_KEY` |
| Anthropic | `ANTHROPIC_API_KEY` |
| OpenAI | `OPENAI_API_KEY` |
| Google | `GEMINI_API_KEY` |
| Ollama, on this computer | none |
| LM Studio, on this computer | none |
| Custom OpenAI-compatible URL | `OPENSKYDIVE_API_BASE`, and `OPENSKYDIVE_API_KEY` if it needs one |
| Demo (`demo/scripted`), a scripted task | none; no model runs, nothing is sent over the network, and nothing is clicked |

Error text in the overlay, in History and in the bridge's log shows `[redacted]` in place of a key. The bridge
replaces the value of each variable above (8 characters or longer), and anything shaped like a key: a value of 16
or more characters, with a digit, after `Bearer`, after `sk-`, or after a name such as `key`, `apikey`, `api_key`,
`x-api-key` or `access_token` followed by `=` or `:`. It also replaces the password in a
`user:password@` URL. openJiuwen writes no log files of its own; its log lines go to the bridge's log.

### The jiuwen agent and the local model (opt-in)

Set `OPENSKYDIVE_AGENT=jiuwen` to run tasks with an agent assembled on openJiuwen's `DeepAgent` instead of
the default one. It uses the same model settings, keys, modes, Private mode and checks, and adds `run_plan`,
which carries out several steps in one app in one model call, each with its own check.

With a vision model that runs on this computer (GUI-Actor-2B, off by default, about 4.5 GB, not shipped), the
jiuwen agent can also find a described target such as "the third star" in a window (`locate`), and click the
same kind of target again and again (`watch_and_click`). On macOS, clicking a target that moves inside an area
uses the screen stream, a small native program that keeps the newest frame of the window in shared memory for the
local model. It writes no file and records no video; it asks for Screen Recording because macOS puts reading the
screen's pixels under that permission. The macOS app for Apple silicon includes the screen stream (the first time
it is used, the app copies it to `~/Library/Application Support/openSkydive/` and runs it from there, so macOS
lists it as `OpenSkydiveScreenStream` for Screen Recording) and what runs the model; you download the model's files yourself (about 4.5 GB, into the Hugging Face cache), with the one
command in [docs/local-model.md](docs/local-model.md#2-download-the-files-about-45-gb-at-the-pinned-revision).

[The jiuwen agent, `locate` and `watch_and_click`](docs/jiuwen-agent.md) · [The local model's settings and limits](docs/local-model.md)

## Appearance

Settings → Appearance: **Top pill** (default), **Menu bar popover** (opens under the tray icon), or **Mascot**
(Beebou sits in a corner and shows the work; the bar appears only when it needs you).

While a task runs you see it one of two ways, in whichever of those places:

- **Pill** (default): one steady line with the current step. It never changes width or jumps.
- **Panel**: the whole task. Every step with a tick, the full answer, earlier turns, and a box to follow up.

<table>
  <tr>
    <th width="50%">Pill</th>
    <th width="50%">Panel</th>
  </tr>
  <tr>
    <td valign="top"><img src="assets/appearance/pill.png" width="100%" alt="The pill during a task: the current step, Choosing PDF, with the step count, time, an expand button, Pause and Stop."></td>
    <td valign="top"><img src="assets/appearance/panel.png" width="100%" alt="The panel after the task: four ticked steps, the answer Saved Q3-revenue.pdf to Desktop, and a box to follow up."></td>
  </tr>
</table>

Press **⌥Space** to open the panel and type there, and again to go back to the pill. To start in the panel
instead, choose it under "Open tasks as".

## Use it from other agents (MCP)

```mermaid
flowchart TB
  caller(["Claude Code or Codex"]) -->|"MCP over stdio"| mcp["<b>openSkydive --mcp</b>"]
  mcp -->|"socket on 127.0.0.1, with token"| app["<b>openSkydive app</b><br/>overlay, Allow or Skip"]
  app -->|"Drive: the caller's act code"| apps[["Your apps"]]
  app -->|"Hand off: openSkydive's agent, your key"| apps

  classDef person fill:#dbeafe,stroke:#2563eb,stroke-width:2px,color:#1e3a8a
  classDef core fill:#ede9fe,stroke:#7c3aed,stroke-width:2px,color:#3b0764
  classDef outside fill:#f3f4f6,stroke:#6b7280,stroke-width:2px,color:#111827
  class caller person
  class mcp,app core
  class apps outside
```

Turn on Settings → Privacy and safety → *Let other agents use openSkydive (MCP)*. The MCP server is the app
itself, started with `--mcp`. It talks to the running app through a socket on 127.0.0.1 that only clients
with its token can use. The command depends on how you installed openSkydive:

For Claude Code on macOS:

```bash
claude mcp add openskydive -- /Applications/openSkydive.app/Contents/MacOS/openskydive --mcp
```

For Codex, in `~/.codex/config.toml` (allow 10 minutes, because a step waits while you decide on Allow or Skip):

```toml
[mcp_servers.openskydive]
command = "/Applications/openSkydive.app/Contents/MacOS/openskydive"
args = ["--mcp"]
tool_timeout_sec = 600
```

[The command for Windows, Linux and a checkout](docs/mcp.md)

The agent can use openSkydive in two ways:

| Way | Tools | Who decides each click |
| --- | --- | --- |
| Drive | `begin`, `observe`, `act`, `finish` | The calling agent, with its own model. No openSkydive key needed. |
| Hand off | `run_task`, `set_mode` | openSkydive's own agent, with your key. The caller gets the result. |

`task_status` and `stop` work for both. When driving, `act` takes a step title and computer-use Python code,
such as `computer.app('Mail').read()`. Each step shows in the overlay like your own, risky ones wait for your
Allow or Skip, using the mouse pauses it, and Esc Esc stops it: the agent's waiting `act` then returns
`stopped_by_user`. Only one task runs at a time, whoever started it. `--tools drive` or `--tools handoff`
after the command offers only one way.

## Updates

Once at launch and once a day after, openSkydive asks GitHub for the latest
[release](https://github.com/ThinkFlowLab/openSkydive/releases). When it is newer than the version you run, the
tray menu shows **Update available: vX.Y.Z** and Settings → Updates shows a Download button. Both open the
installer for your system in the browser, or the release page if that installer is missing. openSkydive never
installs anything itself: download the new version and install it as you did the first one. Turn the check off
in Settings → Updates → *Check for updates*.

## What leaves your computer

- **To the model provider you pick:** your task, and the screenshots and accessibility text of the apps the
  agent works in. In [Private mode](#private-mode), only steps that pass the check run. Those steps read
  screenshots and accessibility text from the one app you share. Code written to get past the check is not covered; see
  [what Private mode does not guarantee](docs/private-mode.md#what-private-mode-does-not-guarantee). With Ollama or LM Studio, model calls stay on your computer.
- **Your keys** stay in the system keychain (or your environment) and go only to the provider they belong to.
- **Notes for one app** stay on your computer and go to the model provider only with a request for that app.
  In Private mode only the shared app's notes are sent.
- **History** stays on your computer and keeps no screenshots. Private mode writes nothing to it.
- **The update check** is one GET request to `api.github.com` for the latest release, at launch and once a
  day, with a generic user agent and nothing else about you. Turn it off in Settings → Updates.
- **Voice** on macOS is turned into text by the system speech recogniser on your Mac only. If your language
  cannot be recognised on the Mac, voice is off and nothing is sent. On Windows it uses the webview's speech
  recognition, which may send your audio to Microsoft; type instead to keep it local. On Linux, voice works
  only where WebKitGTK has speech recognition.

## Check your setup

`--doctor` prints one line per thing the agent needs, marked `ok`, `missing` or `warn`, then a numbered list
of fixes. It prints the names of keys and where it found them, never the keys. Add `--ping` to send the chosen
model one short request as well.

```bash
/Applications/openSkydive.app/Contents/MacOS/openskydive --doctor
```

[The command on Windows, on Linux and in a checkout, and what it checks](docs/setup-check.md)

## Frequently asked questions

### Is openSkydive free?

Yes. The app is open source under Apache-2.0 and needs no account. You pay only the model provider you pick. A
model that runs on your own computer through Ollama or LM Studio costs nothing.

### Does it work on Windows and Linux?

Yes. There are installers for Windows x64, for Linux x64 and for Macs with Apple silicon on macOS 14 or later.
Linux needs an X11 session: on Wayland the agent can read apps, but it can't take screenshots, click or type.
OpenAI Skydive runs only in the ChatGPT desktop app for Mac.

### Do I need a ChatGPT subscription?

No. openSkydive does not use ChatGPT. Use a key from OpenRouter, Anthropic, OpenAI or Google, or a model on
your own computer with no key. See [Models](#models).

### Can it run with a local model?

Yes. Pick Ollama or LM Studio in Settings → Models, and model calls stay on your computer. Voice is separate:
on macOS it stays on your Mac; on Windows the speech recognition may send your audio to Microsoft. Type the task
to keep it local. See
[What leaves your computer](#what-leaves-your-computer).

### Can I try it without a key?

Yes. Pick **Demo** in Settings → Models, or in the Permissions and key window when no key is found. It plays a scripted task: no model runs, nothing is sent over the network, and nothing is clicked. From a checkout, `scripts/start.sh --demo` does the same.

### Will it click something I did not want?

It can make mistakes. The agent tries to ask before sending, deleting or paying, and that check misses some
risky steps. For a hard guarantee, turn on *Ask before every click or keystroke*. Dry run shows each step and
clicks nothing, and **Esc Esc** stops a task at any time. See [How sure is "asks first"?](#how-sure-is-asks-first)

### Can Claude Code, Codex or Cursor use it?

Yes. openSkydive is an MCP server. Another agent can drive each click itself, or hand a whole task to
openSkydive's agent. Each step shows in the overlay, and risky ones wait for your Allow or Skip. See
[Use it from other agents](#use-it-from-other-agents-mcp).

### What agent does openSkydive use?

openJiuwen computer-use. It reads each app's accessibility tree as well as screenshots, and it is made for
long tasks across several apps. openSkydive adds the overlay, installers for all three systems, an MCP server,
Private mode for one app, and Dry run and Guide modes. See [Acknowledgements](#acknowledgements).

### Is openSkydive affiliated with OpenAI?

No. openSkydive is an independent project by [ThinkFlow Lab](https://thinkflowlab.ai/).

## Build the installers

```bash
scripts/build-dmg.sh        # macOS: openSkydive.app and a disk image
scripts/build-linux.sh      # Linux: a .deb package
```

On Windows, in PowerShell: `scripts\build-exe.ps1`. Each build includes the agent. GitHub builds all three
every night from `main`, and a `v*` tag publishes them as a release.
[Options, signing and what each package needs](docs/building.md)

## How it is built

```
src/core/        pure TypeScript: protocol, overlay state machine, shortcuts, window rules
src/ui/          views over that state: bar, screen ink, mascot, voice
src/settings/    the Settings window
src-tauri/src/   Rust: windows, tray, hotkeys, settings, history, keychain, bridge process, MCP socket
bridge/          Python: adapts computer-use to the protocol; modes, confirmations, MCP server
protocol/        fixtures.jsonl, the one contract every language tests against
brand/           logo, app icon and menu bar glyph sources
```

## Contributing

Pull requests are welcome, and so are test results from your system. [CONTRIBUTING.md](CONTRIBUTING.md) covers
setup, the checks, where things live and how to add a language or a model provider. Start with an issue labelled
[`good first issue`](https://github.com/ThinkFlowLab/openSkydive/issues?q=is%3Aopen+label%3A%22good+first+issue%22),
or ask in [Discussions](https://github.com/ThinkFlowLab/openSkydive/discussions).

```bash
scripts/start.sh --demo  # set up a checkout and run the scripted agent: no key, clicks nothing
scripts/test.sh          # all suites: TypeScript, Rust and Python
```

`scripts/record-overlay.sh` records the demo agent and measures how the bar moves between frames, to catch
flicker (it needs ffmpeg, uv and Screen Recording permission).

To change the logo or the menu bar glyph, edit `brand/app-icon.svg` or `brand/tray-template.svg` and run
`scripts/export-icons.sh`. It renders both with transparent backgrounds and rebuilds `src-tauri/icons`.

## Acknowledgements

- [openJiuwen computer-use](https://github.com/openJiuwen-ai/computer-use) (Apache-2.0), the agent and its
  native drivers. Its harness mechanisms are described in Yu et al.,
  [arXiv:2611.36988](https://arxiv.org/abs/2611.36988).
- [Tauri](https://tauri.app), the desktop shell.
- [GUI-Actor](https://github.com/microsoft/GUI-Actor) (MIT, Copyright (c) 2025 Microsoft), the pointer head
  that `locate`'s local model code adapts (`bridge/openskydive_bridge/gui_actor*.py`), and the
  [GUI-Actor-2B-Qwen2-VL](https://huggingface.co/microsoft/GUI-Actor-2B-Qwen2-VL) weights it runs (MIT; built on
  [Qwen2-VL-2B-Instruct](https://huggingface.co/Qwen/Qwen2-VL-2B-Instruct), Apache-2.0), which are not shipped.

## Citation

If you use openSkydive in your research, please cite it. GitHub's **Cite this repository** button builds a citation
from [CITATION.cff](CITATION.cff).

```bibtex
@software{yuan2026openskydive,
  author  = {Yuan, Kai and Wang, Hongxing},
  title   = {{openSkydive}: An Open-Source Desktop Overlay for Computer-Use Agents},
  year    = {2026},
  version = {0.1.0},
  url     = {https://github.com/ThinkFlowLab/openSkydive}
}
```

If you use the agent, please also cite the openJiuwen paper:

```bibtex
@misc{yu2026hyperagents,
  title         = {Towards Hyper Agents for Long-Horizon Computer Use: Harness Mechanisms in {openJiuwen}},
  author        = {Tao Yu and Xinyu Zhang and Kwangyang Chia and Zhiwen Huang and Xiaoneng Xiang and
                   Yangkai Ding and Ruifeng Shi and Zheng Wang and Bingzheng Gan and Lan Hu and Tuo Xu and
                   Hongbo Wang and Qi Ye and Xuefeng Jin and Zhangchun Zhao},
  year          = {2026},
  eprint        = {2611.36988},
  archivePrefix = {arXiv},
  primaryClass  = {cs.AI},
  doi           = {10.48550/arXiv.2611.36988},
  url           = {https://arxiv.org/abs/2611.36988}
}
```

## License

Apache-2.0. See [LICENSE](LICENSE).

openSkydive is an independent project and is not affiliated with OpenAI.
