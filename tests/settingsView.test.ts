import { beforeEach, describe, expect, it } from "vitest";
import { defaultBindings } from "../src/core/shortcuts";
import type { AppNotes, HistoryItem, Settings, SettingsApi, UpdateStatus } from "../src/settings/api";
import { createSettingsView, type SettingsView } from "../src/settings/settingsView";

const DEFAULTS: Settings = {
  model: { provider: "openrouter", model: "anthropic/claude-haiku-5.5" },
  appearance: "pill",
  defaultView: "pill",
  micOn: true,
  confirmRisky: true,
  confirmAll: false,
  pauseOnInput: true,
  privateMode: false,
  privateApp: null,
  keepHistory: true,
  mcpEnabled: false,
  shortcuts: {},
  showShortcutHints: true,
  checkUpdates: true,
};

class FakeApi implements SettingsApi {
  settings: Settings = structuredClone(DEFAULTS);
  saved: Settings[] = [];
  rejectWith: string | null = null;
  entries: HistoryItem[] = [];
  keyFound = true;
  async load() {
    return structuredClone(this.settings);
  }
  async save(settings: Settings) {
    if (this.rejectWith !== null) throw new Error(this.rejectWith);
    this.saved.push(settings);
    this.settings = structuredClone(settings);
  }
  async bindings() {
    return { ...defaultBindings("mac"), ...this.settings.shortcuts };
  }
  platform() {
    return "mac" as const;
  }
  async history() {
    return this.entries;
  }
  async clearHistory() {
    this.entries = [];
  }
  storedKeys: [string, string][] = [];
  async storeKey(variable: string, key: string) {
    this.storedKeys.push([variable, key]);
    this.keyFound = true;
  }
  async keyStatus() {
    if (this.settings.model.provider === "demo") return { variable: null, found: true, demo: true };
    return { variable: "OPENROUTER_API_KEY", found: this.keyFound };
  }
  update: UpdateStatus = { current: "0.1.0", available: null };
  opened = 0;
  openFails: string | null = null;
  async updateStatus() {
    return this.update;
  }
  async openUpdate() {
    if (this.openFails !== null) throw new Error(this.openFails);
    this.opened += 1;
  }
  notes: AppNotes = { neverSend: false, apps: [] };
  refuseNote: string | null = null;
  unreadableNotes: string | null = null;
  async appNotes() {
    if (this.unreadableNotes !== null) throw new Error(this.unreadableNotes);
    return structuredClone(this.notes);
  }
  async addAppNote(app: string, note: string) {
    if (this.refuseNote !== null) throw new Error(this.refuseNote);
    const entry = this.notes.apps.find((a) => a.app === app);
    if (entry === undefined) this.notes.apps.push({ app, notes: [note] });
    else entry.notes.push(note);
    return structuredClone(this.notes);
  }
  async removeAppNote(app: string, index: number) {
    const entry = this.notes.apps.find((a) => a.app === app);
    entry?.notes.splice(index, 1);
    this.notes.apps = this.notes.apps.filter((a) => a.notes.length > 0);
    return structuredClone(this.notes);
  }
  async setNeverSendNotes(on: boolean) {
    if (this.refuseNote !== null) throw new Error(this.refuseNote);
    this.notes.neverSend = on;
    return structuredClone(this.notes);
  }
  apps: string[] = ["Mail", "Notes"];
  appsError: Error | string | null = null;
  async runningApps() {
    if (this.appsError !== null) throw this.appsError;
    return this.apps;
  }
}

let root: HTMLElement;
let api: FakeApi;
let view: SettingsView;

const flush = () => new Promise((resolve) => setTimeout(resolve, 0));
const openWithVoice = async (pane: string, voice: boolean) => {
  view = await createSettingsView(root, api, pane, voice);
  await flush();
};
const open = (pane: string) => openWithVoice(pane, true);
const text = () => root.textContent ?? "";
const byLabel = <T extends HTMLElement>(label: string): T => {
  const found = [...root.querySelectorAll("label")].find((l) => l.textContent?.trim().startsWith(label));
  const control = found?.querySelector("input, select") ?? null;
  if (control === null) throw new Error(`no control labelled ${label}`);
  return control as T;
};
const button = (name: string): HTMLButtonElement => {
  const found = [...root.querySelectorAll("button")].find((b) => b.textContent?.trim() === name);
  if (found === undefined) throw new Error(`no button ${name}`);
  return found;
};
const change = (input: HTMLInputElement, value: string | boolean) => {
  if (typeof value === "boolean") input.checked = value;
  else input.value = value;
  input.dispatchEvent(new Event("change", { bubbles: true }));
};

beforeEach(() => {
  document.body.innerHTML = '<main id="root"></main>';
  root = document.getElementById("root") as HTMLElement;
  api = new FakeApi();
});

describe("navigation", () => {
  it("lists every pane and marks the open one", async () => {
    await open("models");
    const items = [...root.querySelectorAll("nav button")].map((b) => b.textContent);
    expect(items).toEqual(["Models", "Appearance", "Shortcuts", "Privacy and safety", "Notes for one app", "History", "Updates"]);
    expect(root.querySelector("nav [aria-current=page]")?.textContent).toBe("Models");
  });

  it("switches pane from the list", async () => {
    await open("models");
    button("History").click();
    await flush();
    expect(root.querySelector("h1")?.textContent).toBe("History");
  });

  it("can be told to show a pane", async () => {
    await open("models");
    await view.show("shortcuts");
    expect(root.querySelector("h1")?.textContent).toBe("Shortcuts");
  });

  it("falls back to Models for an unknown pane", async () => {
    await open("nonsense");
    expect(root.querySelector("h1")?.textContent).toBe("Models");
  });
});

describe("updates", () => {
  it("shows the running version when no newer release was found", async () => {
    await open("updates");
    expect(text()).toContain("openSkydive 0.1.0");
    expect(text()).not.toContain("Update available");
    expect(root.querySelector("[data-part=update] button")).toBeNull();
  });

  it("says a newer release is available and opens its download", async () => {
    api.update = { current: "0.1.0", available: { version: "v0.2.0", url: "https://github.com/x.dmg" } };
    await open("updates");
    expect(text()).toContain("Update available: v0.2.0");
    button("Download").click();
    await flush();
    expect(api.opened).toBe(1);
  });

  it("says when the download could not be opened", async () => {
    api.update = { current: "0.1.0", available: { version: "v0.2.0", url: "https://github.com/x.dmg" } };
    api.openFails = "could not open https://github.com/x.dmg";
    await open("updates");
    button("Download").click();
    await flush();
    expect(root.querySelector("[role=alert]")?.textContent).toBe("could not open https://github.com/x.dmg");
  });

  it("checks for updates until switched off", async () => {
    await open("updates");
    const input = byLabel<HTMLInputElement>("Check for updates");
    expect(input.checked).toBe(true);
    change(input, false);
    await flush();
    expect(api.saved.at(-1)?.checkUpdates).toBe(false);
  });
});

describe("models", () => {
  it("shows the model in the short form", async () => {
    await open("models");
    expect(byLabel<HTMLInputElement>("Model").value).toBe("openrouter/anthropic/claude-haiku-5.5");
  });

  it("saves a valid model", async () => {
    await open("models");
    change(byLabel("Model"), "anthropic/claude-sonnet-5-5");
    button("Save").click();
    await flush();
    expect(api.saved.at(-1)?.model).toEqual({ provider: "anthropic", model: "claude-sonnet-5-5" });
  });

  it("refuses an unknown provider and says why", async () => {
    await open("models");
    change(byLabel("Model"), "acme/x");
    button("Save").click();
    await flush();
    expect(api.saved).toEqual([]);
    expect(root.querySelector("[role=alert]")?.textContent).toBe('Unknown provider "acme"');
  });

  it("says when the key variable is set, without showing it", async () => {
    await open("models");
    expect(text()).toContain("OPENROUTER_API_KEY is set");
  });

  it("says how to set a missing key", async () => {
    api.keyFound = false;
    await open("models");
    expect(text()).toContain("OPENROUTER_API_KEY is not set");
  });

  it("offers Demo and says no model runs and nothing is clicked", async () => {
    api.keyFound = false;
    await open("models");
    expect(text()).toContain("Demo");
    expect(text()).toContain("No model runs");
    expect(text()).toContain("nothing is clicked");
    button("Use Demo").click();
    await flush();
    expect(api.saved.at(-1)?.model).toEqual({ provider: "demo", model: "scripted" });
    expect(byLabel<HTMLInputElement>("Model").value).toBe("demo/scripted");
    expect(text()).toContain("Demo is on");
    expect(text()).toContain("needs no key");
  });
});

describe("api key", () => {
  it("stores a pasted key in the keychain under the provider's variable", async () => {
    api.keyFound = false;
    await open("models");
    change(byLabel("API key"), "  sk-or-test  ");
    button("Save key").click();
    await flush();
    expect(api.storedKeys).toEqual([["OPENROUTER_API_KEY", "sk-or-test"]]);
  });

  it("clears the field and says it is stored", async () => {
    api.keyFound = false;
    await open("models");
    change(byLabel("API key"), "sk-or-test");
    button("Save key").click();
    await flush();
    expect(byLabel<HTMLInputElement>("API key").value).toBe("");
    expect(text()).toContain("OPENROUTER_API_KEY is set");
  });

  it("does not store an empty key", async () => {
    await open("models");
    button("Save key").click();
    await flush();
    expect(api.storedKeys).toEqual([]);
  });

  it("hides what is typed", async () => {
    await open("models");
    expect(byLabel<HTMLInputElement>("API key").type).toBe("password");
  });
});

describe("appearance", () => {
  it("offers the three styles with the top pill chosen", async () => {
    await open("appearance");
    expect(byLabel<HTMLInputElement>("Top pill").checked).toBe(true);
    expect(byLabel<HTMLInputElement>("Menu bar popover").checked).toBe(false);
    expect(byLabel<HTMLInputElement>("Mascot").checked).toBe(false);
  });

  it("saves the chosen style at once", async () => {
    await open("appearance");
    change(byLabel("Mascot"), true);
    await flush();
    expect(api.saved.at(-1)?.appearance).toBe("mascot");
  });

  it("opens tasks in the pill unless you choose the panel", async () => {
    await open("appearance");
    expect(byLabel<HTMLInputElement>("Pill").checked).toBe(true);
    change(byLabel("Panel"), true);
    await flush();
    expect(api.saved.at(-1)?.defaultView).toBe("panel");
  });

  it("turns the mic on when the bar opens unless switched off", async () => {
    await open("appearance");
    const box = byLabel<HTMLInputElement>("Microphone on when the bar opens");
    expect(box.checked).toBe(true);
    expect(box.disabled).toBe(false);
    expect(text()).toContain("You can always type instead.");
    change(box, false);
    await flush();
    expect(api.saved.at(-1)?.micOn).toBe(false);
  });

  it("greys out the mic switch, shown off, and says why when voice is not available", async () => {
    await openWithVoice("appearance", false);
    const box = byLabel<HTMLInputElement>("Microphone on when the bar opens");
    expect(box.disabled).toBe(true);
    expect(box.checked).toBe(false);
    expect(text()).toContain("Voice is not available here.");
    expect(text()).not.toContain("You can always type instead.");
    expect(api.saved).toEqual([]);
  });
});

describe("shortcuts", () => {
  const recorder = (action: string): HTMLButtonElement => {
    const found = root.querySelector<HTMLButtonElement>(`button[data-action=${action}]`);
    if (found === null) throw new Error(`no recorder for ${action}`);
    return found;
  };
  const press = (target: HTMLElement, code: string, mods: { meta?: boolean; ctrl?: boolean } = {}) =>
    target.dispatchEvent(new KeyboardEvent("keydown", { code, metaKey: mods.meta === true, ctrlKey: mods.ctrl === true, bubbles: true }));
  const record = async (action: string, code: string, mods: { meta?: boolean; ctrl?: boolean } = {}) => {
    recorder(action).click();
    press(recorder(action), code, mods);
    await flush();
  };

  it("lists each action with its keys as this system writes them", async () => {
    await open("shortcuts");
    expect(recorder("toggle").textContent).toBe("⌥Space");
    expect(recorder("pause").textContent).toBe("⌘P");
    expect(recorder("mic").closest(".shortcut-row")?.textContent).not.toContain("Voice is not available here.");
  });

  it("separates the keys that work anywhere from the ones that work in the panel", async () => {
    await open("shortcuts");
    const headings = [...root.querySelectorAll("h3")].map((h) => h.textContent);
    expect(headings).toEqual(["Anywhere", "In the panel"]);
  });

  it("says Esc twice stops, and that it cannot be changed", async () => {
    await open("shortcuts");
    expect(text()).toContain("Stop: Esc Esc");
  });

  it("records the next keys pressed and saves them", async () => {
    await open("shortcuts");
    recorder("pause").click();
    expect(recorder("pause").textContent).toBe("Press keys…");
    press(recorder("pause"), "KeyK", { meta: true });
    await flush();
    expect(api.saved.at(-1)?.shortcuts).toEqual({ pause: "Cmd+K" });
    expect(recorder("pause").textContent).toBe("⌘K");
  });

  it("waits while only a modifier is down", async () => {
    await open("shortcuts");
    await record("pause", "MetaLeft", { meta: true });
    expect(api.saved).toEqual([]);
    expect(recorder("pause").textContent).toBe("Press keys…");
  });

  it("cancels on Esc and keeps the keys it had", async () => {
    await open("shortcuts");
    await record("pause", "Escape");
    expect(api.saved).toEqual([]);
    expect(recorder("pause").textContent).toBe("⌘P");
  });

  it("shows why a change was refused", async () => {
    await open("shortcuts");
    await record("mic", "KeyP", { meta: true });
    expect(root.querySelector("[role=alert]")?.textContent).toBe("⌘P is used by Pause or resume and Microphone");
    expect(api.saved).toEqual([]);
    expect(recorder("mic").textContent).toBe("⌘D");
  });

  it("refuses an open shortcut without a modifier, which would take that key from every app", async () => {
    await open("shortcuts");
    await record("toggle", "KeyK");
    expect(root.querySelector("[role=alert]")?.textContent).toBe("The open shortcut needs Ctrl, ⌥, ⇧ or ⌘ with the key.");
    expect(api.saved).toEqual([]);
  });

  it("ignores keys pressed before the shortcut is clicked", async () => {
    await open("shortcuts");
    press(recorder("pause"), "KeyK", { meta: true });
    await flush();
    expect(api.saved).toEqual([]);
  });

  it("stops recording once a shortcut is cancelled", async () => {
    await open("shortcuts");
    await record("pause", "Escape");
    press(recorder("pause"), "KeyK", { meta: true });
    await flush();
    expect(api.saved).toEqual([]);
  });

  it("lets a panel shortcut be a single key, since it works only in the panel", async () => {
    await open("shortcuts");
    await record("pause", "KeyK");
    expect(api.saved.at(-1)?.shortcuts).toEqual({ pause: "K" });
  });

  it("puts a changed shortcut back to its default", async () => {
    api.settings.shortcuts = { pause: "Cmd+K" };
    await open("shortcuts");
    button("Reset").click();
    await flush();
    expect(api.saved.at(-1)?.shortcuts).toEqual({});
    expect(recorder("pause").textContent).toBe("⌘P");
  });

  it("offers Reset only for a changed shortcut", async () => {
    await open("shortcuts");
    expect([...root.querySelectorAll("button")].some((b) => b.textContent === "Reset")).toBe(false);
  });

  it("keeps the Microphone shortcut usable and says why voice is missing when voice is not available", async () => {
    await openWithVoice("shortcuts", false);
    expect(recorder("mic").disabled).toBe(false);
    expect(recorder("mic").closest(".shortcut-row")?.textContent).toContain("Voice is not available here.");
    expect(recorder("pause").closest(".shortcut-row")?.textContent).not.toContain("Voice is not available here.");
  });

  it("puts a changed Microphone shortcut back to its default when voice is not available", async () => {
    api.settings.shortcuts = { mic: "Cmd+K" };
    await openWithVoice("shortcuts", false);
    expect(recorder("mic").textContent).toBe("⌘K");
    button("Reset").click();
    await flush();
    expect(api.saved.at(-1)?.shortcuts).toEqual({});
    expect(recorder("mic").textContent).toBe("⌘D");
  });

  it("frees the Microphone key for another shortcut once the mic is moved when voice is not available", async () => {
    await openWithVoice("shortcuts", false);
    await record("pause", "KeyD", { meta: true });
    expect(root.querySelector("[role=alert]")?.textContent).toBe("⌘D is used by Pause or resume and Microphone");
    expect(api.saved).toEqual([]);
    await record("mic", "KeyJ", { meta: true });
    await record("pause", "KeyD", { meta: true });
    expect(root.querySelector("[role=alert]")).toBeNull();
    expect(api.saved.at(-1)?.shortcuts).toEqual({ mic: "Cmd+J", pause: "Cmd+D" });
  });

  it("shows shortcuts on the overlay's buttons until switched off", async () => {
    await open("shortcuts");
    const box = byLabel<HTMLInputElement>("Show shortcuts on buttons");
    expect(box.checked).toBe(true);
    change(box, false);
    await flush();
    expect(api.saved.at(-1)?.showShortcutHints).toBe(false);
  });
});

describe("privacy and safety", () => {
  it("asks before risky steps by default", async () => {
    await open("privacy");
    expect(byLabel<HTMLInputElement>("Ask before sending, deleting or paying").checked).toBe(true);
  });

  it("asks before every step only when chosen", async () => {
    await open("privacy");
    const every = byLabel<HTMLInputElement>("Ask before every click or keystroke");
    expect(every.checked).toBe(false);
    change(every, true);
    await flush();
    expect(api.saved.at(-1)).toMatchObject({ confirmAll: true });
  });

  it("pauses for your own mouse and keyboard unless turned off", async () => {
    await open("privacy");
    const pause = byLabel<HTMLInputElement>("Pause when I use the mouse or keyboard");
    expect(pause.checked).toBe(true);
    change(pause, false);
    await flush();
    expect(api.saved.at(-1)).toMatchObject({ pauseOnInput: false });
  });

  it("says that spotting risky steps is best effort", async () => {
    await open("privacy");
    expect(root.textContent).toContain("best effort");
  });

  it("saves each switch at once", async () => {
    await open("privacy");
    change(byLabel("Private mode"), true);
    await flush();
    change(byLabel("Let other agents use openSkydive (MCP)"), true);
    await flush();
    expect(api.saved.at(-1)).toMatchObject({ privateMode: true, mcpEnabled: true });
  });
});

describe("private mode", () => {
  const shared = () => byLabel<HTMLSelectElement>("Shared app");
  const options = () => [...shared().options].map((option) => option.value);

  it("says what it shares and that it keeps History off", async () => {
    await open("privacy");
    expect(text()).toContain("only the app you pick");
    expect(text()).toContain("Nothing is written to History");
  });

  it("asks for the shared app only while it is on", async () => {
    await open("privacy");
    expect(() => shared()).toThrow();
    change(byLabel("Private mode"), true);
    await flush();
    await flush();
    expect(options()).toEqual(["", "Mail", "Notes"]);
  });

  it("saves the app picked from the running apps", async () => {
    api.settings.privateMode = true;
    await open("privacy");
    const select = shared();
    select.value = "Notes";
    select.dispatchEvent(new Event("change"));
    await flush();
    expect(api.saved.at(-1)).toMatchObject({ privateMode: true, privateApp: "Notes" });
  });

  it("keeps an app picked earlier on the list when it is not running now", async () => {
    api.settings = { ...api.settings, privateMode: true, privateApp: "Numbers" };
    await open("privacy");
    expect(options()).toEqual(["", "Numbers", "Mail", "Notes"]);
    expect(shared().value).toBe("Numbers");
  });

  it("says when the running apps cannot be listed", async () => {
    api.settings.privateMode = true;
    api.appsError = new Error("Couldn't list the running apps.");
    await open("privacy");
    expect(root.querySelector("[role=alert]")?.textContent).toBe("Couldn't list the running apps.");
  });

  it("shows a failure that is only text as it is", async () => {
    api.settings.privateMode = true;
    api.appsError = "The helper is not set up";
    await open("privacy");
    expect(root.querySelector("[role=alert]")?.textContent).toBe("The helper is not set up");
  });

  it("forgets the shared app when the empty choice is picked", async () => {
    api.settings = { ...api.settings, privateMode: true, privateApp: "Mail" };
    await open("privacy");
    const select = shared();
    select.value = "";
    select.dispatchEvent(new Event("change"));
    await flush();
    expect(api.saved.at(-1)).toMatchObject({ privateMode: true, privateApp: null });
  });

  it("stays as it was when turning it on cannot be saved", async () => {
    await open("privacy");
    api.rejectWith = "disk full";
    change(byLabel("Private mode"), true);
    await flush();
    await flush();
    expect(() => shared()).toThrow();
    expect(root.querySelector("[role=alert]")?.textContent).toBe("disk full");
  });
});

describe("history", () => {
  it("says when there is nothing yet", async () => {
    await open("history");
    expect(text()).toContain("No tasks yet");
  });

  it("lists what was asked and how it ended", async () => {
    api.entries = [
      { atMs: 1, request: "Export this report", mode: "act", outcome: "done", summary: "Saved it", steps: 4 },
    ];
    await open("history");
    const row = root.querySelector("[data-part=history] li")?.textContent ?? "";
    expect(row).toContain("Export this report");
    expect(row).toContain("Saved it");
  });

  it("shows the step count and how long each task took, and old entries without a duration still list", async () => {
    api.entries = [
      { atMs: 2, request: "Export this report", mode: "act", outcome: "done", summary: "Saved it", steps: 4, durationMs: 12_000 },
      { atMs: 1, request: "An older task", mode: "act", outcome: "done", summary: "Done", steps: 1 },
    ];
    await open("history");
    const metas = [...root.querySelectorAll("[data-part=history] .meta")].map((node) => node.textContent);
    expect(metas).toEqual(["4 steps · 12s", "1 step"]);
  });

  it("clears the list", async () => {
    api.entries = [{ atMs: 1, request: "x", mode: "act", outcome: "done", summary: "", steps: 0 }];
    await open("history");
    button("Clear history").click();
    await flush();
    expect(text()).toContain("No tasks yet");
  });
});


describe("notes for one app", () => {
  const notesList = () => root.querySelector("[data-part=app-notes]")?.textContent ?? "";
  const addNote = async (app: string, note: string) => {
    change(byLabel("App"), app);
    change(byLabel("Note"), note);
    button("Add note").click();
    await flush();
  };

  it("says when there are no notes yet", async () => {
    await open("notes");
    expect(notesList()).toContain("No notes yet.");
  });

  it("lists each app with its notes", async () => {
    api.notes.apps = [{ app: "Mail", notes: ["Sign emails with 'Best, Sam'"] }];
    await open("notes");
    expect(notesList()).toContain("Mail");
    expect(notesList()).toContain("Sign emails with 'Best, Sam'");
  });

  it("adds a note for an app and clears the note field", async () => {
    await open("notes");
    await addNote("Mail", "Sign emails with 'Best, Sam'");
    expect(api.notes.apps).toEqual([{ app: "Mail", notes: ["Sign emails with 'Best, Sam'"] }]);
    expect(notesList()).toContain("Sign emails with 'Best, Sam'");
    expect(byLabel<HTMLInputElement>("Note").value).toBe("");
  });

  it("shows why a note was refused and keeps what was typed", async () => {
    api.refuseNote = "Mail has 5 notes, the most one app can have. Remove one to add another.";
    await open("notes");
    await addNote("Mail", "One more");
    expect(root.querySelector("[role=alert]")?.textContent).toBe(api.refuseNote);
    expect(byLabel<HTMLInputElement>("Note").value).toBe("One more");
  });

  it("removes a note", async () => {
    api.notes.apps = [{ app: "Mail", notes: ["Be brief", "Sign emails"] }];
    await open("notes");
    root.querySelector<HTMLButtonElement>("[data-part=app-notes] button")?.click();
    await flush();
    expect(api.notes.apps).toEqual([{ app: "Mail", notes: ["Sign emails"] }]);
    expect(notesList()).not.toContain("Be brief");
  });

  it("sends notes unless switched off", async () => {
    await open("notes");
    const never = byLabel<HTMLInputElement>("Never send notes");
    expect(never.checked).toBe(false);
    change(never, true);
    await flush();
    expect(api.notes.neverSend).toBe(true);
  });

  it("shows why the notes cannot be read", async () => {
    api.unreadableNotes = "Your app notes could not be read: expected value at line 1 column 3";
    await open("notes");
    expect(root.querySelector("h1")?.textContent).toBe("Notes for one app");
    expect(root.querySelector("[role=alert]")?.textContent).toBe(api.unreadableNotes);
    expect(byLabel<HTMLInputElement>("Never send notes").disabled).toBe(true);
    expect(button("Add note").disabled).toBe(true);
  });

  it("puts the switch back when turning it on was refused", async () => {
    await open("notes");
    api.refuseNote = "Your app notes could not be saved: disk full";
    const never = byLabel<HTMLInputElement>("Never send notes");
    change(never, true);
    await flush();
    expect(never.checked).toBe(false);
    expect(root.querySelector("[role=alert]")?.textContent).toBe(api.refuseNote);
  });

  it("says notes go to the model provider only with requests for that app", async () => {
    await open("notes");
    expect(text()).toContain("only with a request for that app");
  });
});
