// The first-run window: one page per missing permission, one for the key, then how to start.
// Pages that are already done are left out, and a permission page moves on by itself once
// the permission is turned on in System Settings.
import { keysLabel, type Platform } from "../core/shortcuts";
import type { KeyStatus } from "../settings/api";
import { el } from "../ui/dom";

export interface Permissions {
  accessibility: boolean;
  screen: boolean;
}

/** Everything the welcome window needs from the core. */
export interface WelcomeApi {
  platform(): Platform;
  /** Rejects with a message a person can read when the agent is not set up. */
  permissions(): Promise<Permissions>;
  /** Opens System Settings at the first missing permission, with the helper's guide beside it. */
  openGuide(): Promise<void>;
  /** Forgets what macOS granted the helper for this permission, so it can be turned on again. */
  resetPermission(permission: PermissionStep): Promise<void>;
  keyStatus(): Promise<KeyStatus>;
  storeKey(variable: string, key: string): Promise<void>;
  /** Chooses the scripted Demo model, which needs no key and no permissions. */
  useDemo(): Promise<void>;
  /** The keys that open the bar, such as "Alt+Space". */
  openShortcut(): Promise<string>;
  close(): void;
}

export interface Timer {
  every(ms: number, fn: () => void): () => void;
  after(ms: number, fn: () => void): void;
}

export const browserTimer: Timer = {
  every: (ms, fn) => {
    const id = setInterval(fn, ms);
    return () => clearInterval(id);
  },
  after: (ms, fn) => void setTimeout(fn, ms),
};

/** How often a permission page asks whether the permission was turned on. */
export const POLL_MS = 1000;
/** How long "Done" shows before the next page. */
export const ADVANCE_MS = 600;
/** How long a permission page waits before it offers to reset a switch that is on but grants nothing. */
export const STALE_MS = 15000;
/** The helper that System Settings lists, since it is what sees and clicks. */
const HELPER = "Jiuwen CUA";

export type PermissionStep = "accessibility" | "screen";
type Step = PermissionStep | "key" | "ready";

const PERMISSION_PAGES: Record<PermissionStep, { title: string; body: string; name: string }> = {
  accessibility: {
    title: "Let openSkydive use your apps",
    body: `Accessibility lets the agent click and type for you. In the list that opens, turn on ${HELPER}: it is the helper openSkydive works through.`,
    name: "Accessibility",
  },
  screen: {
    title: "Let openSkydive see your screen",
    body: `Screen Recording lets the agent see what it is doing. Turn on ${HELPER} in the list, as before.`,
    name: "Screen Recording",
  },
};

const PROVIDERS: Record<string, { name: string; where: string }> = {
  OPENROUTER_API_KEY: { name: "OpenRouter", where: "openrouter.ai/keys" },
  ANTHROPIC_API_KEY: { name: "Anthropic", where: "console.anthropic.com" },
  OPENAI_API_KEY: { name: "OpenAI", where: "platform.openai.com/api-keys" },
  GEMINI_API_KEY: { name: "Google", where: "aistudio.google.com/apikey" },
  OPENSKYDIVE_API_KEY: { name: "API", where: "your provider" },
};

export async function createWelcomeView(root: HTMLElement, api: WelcomeApi, timer: Timer = browserTimer): Promise<void> {
  const platform = api.platform();
  let key = await api.keyStatus();
  let granted: Permissions;
  try {
    // Demo needs neither permission, so it is not blocked when the helper is not set up.
    granted =
      platform === "mac" && key.demo !== true ? await api.permissions() : { accessibility: true, screen: true };
  } catch (error) {
    root.replaceChildren(
      el("main", { class: "welcome" }, [
        el("h1", {}, ["Finish setting up"]),
        el("p", {}, [error instanceof Error ? error.message : String(error)]),
        actions(button("Close", "primary", () => api.close())),
      ]),
    );
    return;
  }
  const shortcut = keysLabel(await api.openShortcut(), platform);
  const keyNeeded = (): boolean => key.variable !== null && !key.found;

  const steps: Step[] =
    key.demo === true
      ? ["ready"]
      : [
          ...(granted.accessibility ? [] : ["accessibility" as const]),
          ...(granted.screen ? [] : ["screen" as const]),
          ...(keyNeeded() ? ["key" as const] : []),
          "ready",
        ];
  let index = 0;
  let stopPolling: () => void = () => {};

  const next = (): void => {
    stopPolling();
    stopPolling = () => {};
    index = Math.min(index + 1, steps.length - 1);
    render();
  };

  function progress(): HTMLElement {
    return el("div", { class: "progress", "aria-label": `Step ${index + 1} of ${steps.length}` }, [
      el("span", { class: "dots" }, steps.map((_, i) => el("span", { class: i === index ? "dot on" : i < index ? "dot past" : "dot" }))),
      `Step ${index + 1} of ${steps.length}`,
    ]);
  }

  function permissionPage(step: PermissionStep): HTMLElement[] {
    const page = PERMISSION_PAGES[step];
    const status = el("p", { class: "status", role: "status" }, [el("span", { class: "spinner" }), `Waiting for ${page.name}…`]);
    stopPolling = timer.every(POLL_MS, () => {
      void api
        .permissions()
        .then((now) => {
          granted = now;
          if (!now[step] || steps[index] !== step) return;
          stopPolling();
          status.replaceChildren(el("span", { class: "ok" }, ["✓ Done"]));
          timer.after(ADVANCE_MS, () => {
            if (steps[index] === step) next();
          });
        })
        .catch(() => {});
    });
    const stale = el("div", { class: "stale" });
    // Once the page has moved on, `stale` is no longer on screen, so filling it shows nothing.
    timer.after(STALE_MS, () => stale.replaceChildren(...staleOffer(api, step, granted[step])));
    return [
      el("h1", {}, [page.title]),
      el("p", {}, [page.body]),
      actions(
        button("Open System Settings", "primary", () => void api.openGuide()),
        button("Not now", "", next),
      ),
      status,
      el("p", { class: "hint" }, ["Not in the list? Drag the app tile from the guide into it."]),
      stale,
    ];
  }

  function keyPage(): HTMLElement[] {
    const variable = key.variable ?? "";
    const provider = PROVIDERS[variable] ?? { name: "API", where: "your provider" };
    const field = el("input", { type: "password", autocomplete: "off", spellcheck: "false", placeholder: `Paste your ${provider.name} key`, "aria-label": `${provider.name} key` });
    const save = button("Save key", "primary", () => void store());
    const error = el("p", { class: "alert", role: "alert" });
    save.disabled = true;
    field.addEventListener("input", () => (save.disabled = field.value.trim() === ""));
    field.addEventListener("keydown", (event) => {
      if (event.key === "Enter" && field.value.trim() !== "") void store();
    });
    async function store(): Promise<void> {
      const value = field.value.trim();
      if (value === "") return;
      save.disabled = true;
      try {
        await api.storeKey(variable, value);
        key = await api.keyStatus();
        field.value = "";
        if (!keyNeeded()) next();
      } catch (failure) {
        error.textContent = failure instanceof Error ? failure.message : String(failure);
        save.disabled = false;
      }
    }
    const demo = button("Use Demo instead", "", () => void chooseDemo());
    async function chooseDemo(): Promise<void> {
      demo.disabled = true;
      try {
        await api.useDemo();
        key = { variable: null, found: true, demo: true };
        next();
      } catch (failure) {
        error.textContent = failure instanceof Error ? failure.message : String(failure);
        demo.disabled = false;
      }
    }
    return [
      el("h1", {}, [`Paste your ${provider.name} key`]),
      el("p", {}, [`Get one at ${provider.where}. It is kept in the system keychain and given only to the agent on this computer.`]),
      el("div", { class: "key-row" }, [field, save]),
      error,
      el("p", { class: "hint" }, [
        "No key? Demo plays a scripted task. No model runs, nothing is sent over the network, and nothing is clicked or typed.",
      ]),
      actions(demo, button("Not now", "", next)),
    ];
  }

  function readyPage(): HTMLElement[] {
    const howDemo = el("p", {}, [
      `Demo is on: it plays a scripted task. No model runs, nothing is sent over the network, and nothing is clicked or typed. Press `,
      el("kbd", {}, [shortcut]),
      `, then say or type anything to play it. Pick a real model in Settings → Models when you have a key.`,
    ]);
    if (key.demo === true) {
      return [el("h1", {}, ["You're set"]), howDemo, actions(button("Start", "primary", () => api.close()))];
    }
    const missing = [
      ...(granted.accessibility ? [] : ["Accessibility"]),
      ...(granted.screen ? [] : ["Screen Recording"]),
      ...(keyNeeded() ? ["a key"] : []),
    ];
    const how = el("p", {}, [`Press `, el("kbd", {}, [shortcut]), `, then say or type what to do. Press Esc twice to stop it.`]);
    if (missing.length === 0) {
      return [el("h1", {}, ["You're set"]), how, actions(button("Start", "primary", () => api.close()))];
    }
    return [
      el("h1", {}, ["Almost set"]),
      el("p", {}, [`The agent can't act until it has ${missing.join(" and ")}. Open this window again from the menu bar: Permissions and key…`]),
      how,
      actions(button("Start", "primary", () => api.close())),
    ];
  }

  function render(): void {
    const step = steps[index] ?? "ready";
    const body = step === "key" ? keyPage() : step === "ready" ? readyPage() : permissionPage(step);
    root.replaceChildren(el("main", { class: "welcome" }, [progress(), ...body]));
    root.querySelector<HTMLInputElement>("input")?.focus();
  }

  render();
}

/** What a permission page shows when its switch may be on for another build of the helper. */
function staleOffer(api: WelcomeApi, step: PermissionStep, arrived: boolean): HTMLElement[] {
  if (arrived) return [];
  const note = el("p", { class: "hint" }, [
    `Already on? That switch may belong to another copy of ${HELPER}. Reset it, then turn it on again.`,
  ]);
  const error = el("p", { class: "alert", role: "alert" });
  const reset = button("Reset and ask again", "", () => void run());
  async function run(): Promise<void> {
    reset.disabled = true;
    error.textContent = "";
    try {
      await api.resetPermission(step);
      note.textContent = `Reset. Drag ${HELPER} from the guide into the list, then turn it on.`;
      await api.openGuide();
    } catch (failure) {
      error.textContent = failure instanceof Error ? failure.message : String(failure);
    }
    reset.disabled = false;
  }
  return [note, actions(reset), error];
}

function button(label: string, kind: string, onClick: () => void): HTMLButtonElement {
  const node = el("button", { type: "button", class: kind ? `btn ${kind}` : "btn" }, [label]);
  node.addEventListener("click", onClick);
  return node;
}

function actions(...buttons: HTMLElement[]): HTMLElement {
  return el("div", { class: "actions" }, buttons);
}
