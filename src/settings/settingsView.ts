import { historyMeta } from "../core/format";
import { DEMO_MODEL, formatModelRef, isDemoModel, parseModelRef } from "../core/modelRef";
import { ACTIONS, findClashes, isGlobal, keysLabel, keysOf, type Action, type Bindings, type Platform } from "../core/shortcuts";
import { el } from "../ui/dom";
import { VOICE_UNAVAILABLE } from "../ui/voice";
import type { View } from "../core/overlayState";
import type { Appearance, HistoryItem, KeyStatus, Settings, SettingsApi, UpdateStatus } from "./api";
import { notesPane } from "./notesPane";

export interface SettingsView {
  show(pane: string): Promise<void>;
}

const PANES = [
  ["models", "Models"],
  ["appearance", "Appearance"],
  ["shortcuts", "Shortcuts"],
  ["privacy", "Privacy and safety"],
  ["notes", "Notes for one app"],
  ["history", "History"],
  ["updates", "Updates"],
] as const;

type Pane = (typeof PANES)[number][0];

const ACTION_LABELS: Record<Action, string> = {
  toggle: "Open or close",
  pause: "Pause or resume",
  mic: "Microphone",
  modeAct: "Act mode",
  modeDry: "Dry run mode",
  modeGuide: "Guide mode",
  allow: "Allow a confirmation",
  skip: "Skip a confirmation",
  rerun: "Run again",
  history: "History",
  settings: "Settings",
};

const VIEWS: [View, string, string][] = [
  ["pill", "Pill", "One steady line while it works. Press the open shortcut, or Expand, to see everything."],
  ["panel", "Panel", "The whole task: every step, the full answer and a box to follow up."],
];

const APPEARANCES: [Appearance, string, string][] = [
  ["pill", "Top pill", "A glass pill at the top centre of the screen. The default."],
  ["popover", "Menu bar popover", "Opens from the menu bar or tray icon, with a small companion while it works."],
  ["mascot", "Mascot", "Beebou sits in a corner and shows what the agent is doing. Click it to open the bar."],
];

const isPane = (pane: string): pane is Pane => PANES.some(([id]) => id === pane);

const alert = (message: string): HTMLElement => el("p", { role: "alert", class: "alert" }, [message]);

function field(label: string, control: HTMLElement, hint = ""): HTMLElement {
  const parts: (Node | string)[] = [el("span", { class: "label" }, [label]), control];
  if (hint !== "") parts.push(el("span", { class: "hint" }, [hint]));
  return el("label", { class: "field-row" }, parts);
}

function keyLine(status: KeyStatus): HTMLElement {
  if (status.variable === null) return el("p", { class: "ok" }, ["This provider needs no key."]);
  if (status.found) return el("p", { class: "ok" }, [`${status.variable} is set.`]);
  return el("p", { class: "warn" }, [
    `${status.variable} is not set. Add it to your shell profile (export ${status.variable}=…) and restart openSkydive.`,
  ]);
}

/** The running version, and the newer release with its Download button when there is one. */
function updateLine(status: UpdateStatus, download: () => Promise<void>): HTMLElement {
  const line = el("div", { "data-part": "update" }, [el("p", {}, [`openSkydive ${status.current}`])]);
  if (status.available === null) return line;
  const button = el("button", { type: "button", class: "btn primary" }, ["Download"]);
  button.addEventListener("click", () => {
    line.querySelector("[role=alert]")?.remove();
    download().catch((error: unknown) => line.append(alert(error instanceof Error ? error.message : String(error))));
  });
  line.append(el("p", { class: "ok" }, [`Update available: ${status.available.version}`]), button);
  return line;
}

/** Why these keys cannot be bound to the action, or `null` when they can. */
function refusal(action: Action, keys: string, bindings: Bindings, platform: Platform): string | null {
  if (isGlobal(action) && !keys.includes("+")) return `The open shortcut needs Ctrl, ⌥, ⇧ or ⌘ with the key.`;
  const clash = findClashes({ ...bindings, [action]: keys })[0];
  if (clash === undefined) return null;
  return `${keysLabel(clash.keys, platform)} is used by ${clash.actions.map((a) => ACTION_LABELS[a]).join(" and ")}`;
}

/** A button that shows an action's keys; click it, then press new keys. Esc cancels. */
function keyRecorder(action: Action, shown: string, pressed: (keys: string) => void): HTMLButtonElement {
  const button = el("button", { type: "button", class: "btn key-recorder", "data-action": action }, [shown]);
  let recording = false;
  const showKeys = (text: string, listening: boolean): void => {
    recording = listening;
    button.textContent = text;
  };
  button.addEventListener("click", () => showKeys("Press keys…", true));
  button.addEventListener("keydown", (event) => {
    const keys = recording ? keysOf(event) : null;
    if (keys === null) return;
    event.preventDefault();
    showKeys(shown, false);
    if (keys !== "Escape") pressed(keys);
  });
  return button;
}

/** One action's row: its name, its keys to record, Reset when it was changed, and `note` under the keys when given. */
function shortcutRow(
  action: Action,
  shown: string,
  changed: boolean,
  note: string | null,
  record: (action: Action, keys: string) => void,
  reset: (action: Action) => void,
): HTMLElement {
  const parts: HTMLElement[] = [el("span", { class: "label" }, [ACTION_LABELS[action]]), keyRecorder(action, shown, (keys) => record(action, keys))];
  if (changed) {
    const button = el("button", { type: "button", class: "btn link" }, ["Reset"]);
    button.addEventListener("click", () => reset(action));
    parts.push(button);
  }
  if (note !== null) parts.push(el("span", { class: "hint" }, [note]));
  return el("div", { class: "field-row shortcut-row" }, parts);
}

const messageOf = (error: unknown): string => (error instanceof Error ? error.message : String(error));

interface PrivateModeDeps {
  settings: Settings;
  running: () => Promise<string[]>;
  /** Saves these settings on top of the current ones; false when the save failed. */
  change: (patch: Partial<Settings>) => Promise<boolean>;
  reshow: () => void;
  failed: (message: string) => void;
}

/** The Private mode switch and, while it is on, the app it shares. */
function privateModeRows(deps: PrivateModeDeps): HTMLElement[] {
  const input = el("input", { type: "checkbox" });
  input.checked = deps.settings.privateMode;
  input.addEventListener("change", async () => {
    if (await deps.change({ privateMode: input.checked })) deps.reshow();
  });
  const row = field("Private mode", input, "The agent sees and acts in only the app you pick. Nothing is written to History.");
  if (!deps.settings.privateMode) return [row];
  const choose = (app: string | null): void => void deps.change({ privateApp: app });
  return [row, sharedAppField(deps.settings.privateApp, deps.running(), choose, deps.failed)];
}

/** The running apps to share, with the app picked earlier on top when it is not running now. */
function sharedAppField(
  picked: string | null,
  running: Promise<string[]>,
  choose: (app: string | null) => void,
  failed: (message: string) => void,
): HTMLElement {
  const select = el("select");
  const fill = (apps: string[]): void => {
    const names = picked === null || apps.includes(picked) ? apps : [picked, ...apps];
    select.replaceChildren(el("option", { value: "" }, ["Pick an app…"]), ...names.map((name) => el("option", { value: name }, [name])));
    select.value = picked === null ? "" : picked;
  };
  fill([]);
  running.then(fill, (error: unknown) => failed(messageOf(error)));
  select.addEventListener("change", () => choose(select.value === "" ? null : select.value));
  return field("Shared app", select, "Running apps are listed. Steps that reach another app or the whole screen are refused.");
}

/**
 * The Settings window. It reads and writes through the api and holds no rules of its own beyond checking input.
 * `voice` says whether speech recognition exists here; without it the mic switch is greyed out and the mic shortcut says why
 * (`voiceWhy`, when known).
 */
export async function createSettingsView(root: HTMLElement, api: SettingsApi, initial: string, voice: boolean, voiceWhy?: string): Promise<SettingsView> {
  let settings = await api.load();
  let pane: Pane = isPane(initial) ? initial : "models";
  const body = el("section", { class: "pane" });
  const nav = el("nav", { "aria-label": "Settings" });
  root.replaceChildren(el("div", { class: "settings" }, [nav, body]));

  const save = async (next: Settings, where: HTMLElement): Promise<boolean> => {
    where.querySelector("[role=alert]")?.remove();
    try {
      await api.save(next);
      settings = next;
      return true;
    } catch (error) {
      where.append(alert(messageOf(error)));
      return false;
    }
  };

  type Switch = "confirmRisky" | "confirmAll" | "pauseOnInput" | "keepHistory" | "mcpEnabled" | "micOn" | "showShortcutHints" | "checkUpdates";
  const toggle = (label: string, key: Switch, hint: string, where: HTMLElement) => {
    const input = el("input", { type: "checkbox" });
    input.checked = settings[key];
    input.addEventListener("change", () => void save({ ...settings, [key]: input.checked }, where));
    return field(label, input, hint);
  };

  /** A switch shown off and greyed out, which saves nothing. */
  const unavailableToggle = (label: string, why: string) => {
    const input = el("input", { type: "checkbox" });
    input.disabled = true;
    return field(label, input, why);
  };
  const voiceUnavailable = voiceWhy ?? `${VOICE_UNAVAILABLE}.`;

  const keyEntry = (variable: string, statusLine: HTMLElement): HTMLElement[] => {
    const key = el("input", { type: "password", autocomplete: "off", spellcheck: "false" });
    const store = el("button", { type: "button", class: "btn" }, ["Save key"]);
    store.addEventListener("click", async () => {
      const value = key.value.trim();
      if (value === "") return;
      await api.storeKey(variable, value);
      key.value = "";
      statusLine.replaceChildren(keyLine(await api.keyStatus()));
    });
    return [field("API key", key, `Stored in the system keychain as ${variable}. A variable set in your shell wins.`), store];
  };

  const panes: Record<Pane, (into: HTMLElement) => Promise<void>> = {
    async models(into) {
      const input = el("input", { type: "text", spellcheck: "false" });
      input.value = formatModelRef(settings.model);
      const submit = el("button", { type: "button", class: "btn primary" }, ["Save"]);
      submit.addEventListener("click", () => {
        const parsed = parseModelRef(input.value);
        into.querySelector("[role=alert]")?.remove();
        if (!parsed.ok) into.append(alert(parsed.error));
        else void save({ ...settings, model: parsed.value }, into);
      });
      const status = await api.keyStatus();
      const statusLine = el("div", {}, [keyLine(status)]);
      const demoOn = isDemoModel(settings.model);
      const demo = el("button", { type: "button", class: "btn" }, [demoOn ? "Demo is on" : "Use Demo"]);
      demo.disabled = demoOn;
      demo.addEventListener("click", async () => {
        if (await save({ ...settings, model: DEMO_MODEL }, into)) await show("models");
      });
      into.append(
        field("Model", input, "provider/model, for example openrouter/anthropic/claude-haiku-5.5 or ollama/qwen3-vl"),
        el("p", { class: "hint" }, ["Providers: openrouter, anthropic, openai, google, ollama, lmstudio, custom, demo."]),
        submit,
        statusLine,
        el("h3", {}, ["Demo"]),
        el("p", { class: "hint" }, [
          "Demo plays a scripted task so you can see openSkydive work with no key. No model runs, nothing is sent over the network, and nothing is clicked or typed.",
        ]),
        demo,
      );
      if (status.variable !== null) into.append(...keyEntry(status.variable, statusLine));
    },
    async appearance(into) {
      for (const [value, label, hint] of APPEARANCES) {
        const input = el("input", { type: "radio", name: "appearance", value });
        input.checked = settings.appearance === value;
        input.addEventListener("change", () => input.checked && void save({ ...settings, appearance: value }, into));
        into.append(field(label, input, hint));
      }
      into.append(el("h3", {}, ["Open tasks as"]));
      for (const [value, label, hint] of VIEWS) {
        const input = el("input", { type: "radio", name: "defaultView", value });
        input.checked = settings.defaultView === value;
        input.addEventListener("change", () => input.checked && void save({ ...settings, defaultView: value }, into));
        into.append(field(label, input, hint));
      }
      const micLabel = "Microphone on when the bar opens";
      into.append(voice ? toggle(micLabel, "micOn", "You can always type instead.", into) : unavailableToggle(micLabel, voiceUnavailable));
    },
    async shortcuts(into) {
      const bindings = (await api.bindings()) as Bindings;
      const platform = api.platform();
      const store = async (shortcuts: Record<string, string>): Promise<void> => {
        if (await save({ ...settings, shortcuts }, into)) await show("shortcuts");
      };
      const record = (action: Action, pressed: string): void => {
        into.querySelector("[role=alert]")?.remove();
        const refused = refusal(action, pressed, bindings, platform);
        if (refused !== null) return void into.append(alert(refused));
        void store({ ...settings.shortcuts, [action]: pressed });
      };
      const reset = (action: Action): void => {
        const { [action]: _dropped, ...rest } = settings.shortcuts;
        void store(rest);
      };
      const row = (action: Action): HTMLElement =>
        shortcutRow(
          action,
          keysLabel(bindings[action], platform),
          action in settings.shortcuts,
          action === "mic" && !voice ? voiceUnavailable : null,
          record,
          reset,
        );
      into.append(
        el("h3", {}, ["Anywhere"]),
        ...ACTIONS.filter(isGlobal).map(row),
        el("p", { class: "hint" }, ["Stop: Esc Esc (press Esc twice within a second) while a task runs. This one is fixed."]),
        el("h3", {}, ["In the panel"]),
        ...ACTIONS.filter((action) => !isGlobal(action)).map(row),
        el("p", { class: "hint" }, ["These work while the panel is open and has the keyboard. Click a shortcut, then press the new keys."]),
        toggle("Show shortcuts on buttons", "showShortcutHints", "Each button in the overlay shows its key.", into),
      );
    },
    async privacy(into) {
      into.append(
        toggle(
          "Ask before sending, deleting or paying",
          "confirmRisky",
          "The agent asks before steps that look like these. This is best effort: it goes by how the agent names each step.",
          into,
        ),
        toggle("Ask before every click or keystroke", "confirmAll", "The sure way: the agent asks before each step that changes anything.", into),
        toggle(
          "Pause when I use the mouse or keyboard",
          "pauseOnInput",
          "If you touch the mouse or keyboard just before the agent clicks or types, it pauses. Resume carries on.",
          into,
        ),
        ...privateModeRows({
          settings,
          running: () => api.runningApps(),
          change: (patch) => save({ ...settings, ...patch }, into),
          reshow: () => void show("privacy"),
          failed: (message) => into.append(alert(message)),
        }),
        toggle("Keep history", "keepHistory", "What you asked and how it ended. No screenshots.", into),
        toggle("Let other agents use openSkydive (MCP)", "mcpEnabled", "Lets tools like Claude Code start tasks here.", into),
      );
    },
    notes: (into) => notesPane(into, api),
    async history(into) {
      const list = el("ul", { "data-part": "history", class: "history" });
      const fill = (entries: HistoryItem[]) => {
        if (entries.length === 0) return list.replaceChildren(el("li", { class: "empty" }, ["No tasks yet."]));
        list.replaceChildren(
          ...entries.map((entry) =>
            el("li", { "data-outcome": entry.outcome }, [
              el("span", { class: "request" }, [entry.request]),
              el("span", { class: "summary" }, [entry.summary || entry.outcome]),
              el("span", { class: "meta" }, [historyMeta(entry.steps, entry.durationMs)]),
              el("span", { class: "when" }, [new Date(entry.atMs).toLocaleString()]),
            ]),
          ),
        );
      };
      const clear = el("button", { type: "button", class: "btn" }, ["Clear history"]);
      clear.addEventListener("click", async () => {
        await api.clearHistory();
        fill([]);
      });
      fill(await api.history());
      into.append(list, clear);
    },
    async updates(into) {
      into.append(
        updateLine(await api.updateStatus(), () => api.openUpdate()),
        toggle("Check for updates", "checkUpdates", "Asks GitHub once a day for the latest release. It never installs anything.", into),
      );
    },
  };

  const brand = el("div", { class: "brand" }, [
    el("img", { src: "/brand/logo.svg", alt: "", width: "28", height: "28" }),
    el("span", {}, ["openSkydive"]),
  ]);

  const render = async (): Promise<void> => {
    nav.replaceChildren(
      brand,
      ...PANES.map(([id, label]) => {
        const item = el("button", { type: "button", class: "nav-item" }, [label]);
        if (id === pane) item.setAttribute("aria-current", "page");
        item.addEventListener("click", () => void show(id));
        return item;
      }),
    );
    const label = PANES.find(([id]) => id === pane)?.[1] ?? "";
    const content = el("div", { class: "pane-body" });
    await panes[pane](content);
    body.replaceChildren(el("h1", {}, [label]), content);
  };

  const show = async (next: string): Promise<void> => {
    pane = isPane(next) ? next : "models";
    await render();
  };

  await render();
  return { show };
}
