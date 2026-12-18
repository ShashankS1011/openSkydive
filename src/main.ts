// Starts the view this window was opened for. Wiring only: each part is tested on its own.
import { chosenIn, initialState, preferencesIn, type OverlayState } from "./core/overlayState";
import { routeRemote, type RemoteRequest } from "./core/remoteRouter";
import { routeShortcut } from "./core/shortcutRouter";
import type { Platform } from "./core/shortcuts";
import { createSettingsView } from "./settings/settingsView";
import type { Settings } from "./settings/api";
import { DEMO_MODEL } from "./core/modelRef";
import { tauriSettingsApi } from "./settings/tauriSettingsApi";
import { FakeTransport } from "./transport/fakeTransport";
import { inTauri, listenJson, tauriShell } from "./transport/tauriShell";
import { TauriTransport } from "./transport/tauriTransport";
import { Controller } from "./ui/controller";
import { createInkView } from "./ui/inkView";
import { createMascotView } from "./ui/mascotView";
import { createWelcomeView, type Permissions } from "./welcome/welcomeView";
import type { KeyStatus } from "./settings/api";
import { attachBarDrag } from "./ui/barDrag";
import { createBarSizer } from "./ui/barSizer";
import { createShellSync } from "./ui/shellSync";
import { PanelKeys, previewShortcuts, shellShortcuts, type ShortcutSource } from "./ui/panelKeys";
import { createView } from "./ui/view";
import { speechSourceFor, VoiceLink } from "./ui/voice";

const params = new URLSearchParams(location.search);
const root = document.getElementById("root") as HTMLElement;
document.documentElement.dataset["view"] = params.get("view") ?? "bar";
document.documentElement.dataset["shell"] = inTauri() ? "tauri" : "browser";

let taskCount = 0;
const newTaskId = (): string => `task-${Date.now().toString(36)}-${++taskCount}`;

const shortcutSource = (): Promise<ShortcutSource> =>
  inTauri() ? shellShortcuts(tauriShell) : Promise.resolve(previewShortcuts());

async function startBar(): Promise<void> {
  const tauri = inTauri();
  const settings = tauri ? await tauriShell.invoke("get_settings") as Settings : null;
  const transport = tauri && params.get("fake") !== "1" ? new TauriTransport(tauriShell) : new FakeTransport();
  let appearance = settings?.appearance ?? "pill";
  // The popover hangs from the tray icon; the other styles can be dragged.
  const movable = (): boolean => appearance !== "popover";
  const markMovable = (): void => void (document.documentElement.dataset["movable"] = String(movable()));
  markMovable();
  const keys = await PanelKeys.load(await shortcutSource());
  const sync = tauri ? createShellSync(tauriShell, () => ({ quiet: appearance === "mascot" })) : () => {};
  let controller: Controller | null = null;
  const speech = await speechSourceFor(tauri ? ((await tauriShell.invoke("platform")) as string) : "", tauri ? tauriShell : null, navigator.language);
  const show = createView(
    root,
    (intent) => controller?.handle(intent),
    () => keys.labels(),
    speech.available,
    undefined,
    speech.reason ?? undefined,
  );
  const voice = new VoiceLink(speech, {
    heard: (text) => controller?.hear(text),
    submit: (text) => controller?.handle({ type: "submit", text }),
  });
  const render = (state: OverlayState): void => {
    show(state);
    sync(state);
    voice.update(state);
  };
  controller = new Controller({
    transport,
    render,
    clock: () => Date.now(),
    newTaskId,
    openPane: (pane) => void tauriShell.invoke("open_settings", { pane }),
    preferences: preferencesIn(settings),
  });
  const active = controller;
  if (tauri) {
    listenJson<Settings>("settings-changed", (next) => {
      appearance = next.appearance;
      markMovable();
      active.handle({ type: "setPreferences", chosen: chosenIn(next) });
      void keys.reload().then(() => show(active.current));
    });
  }
  // Panel keys reach this window only while it has the keyboard; the global ones come as "shortcut" events.
  window.addEventListener("keydown", (event) => keys.press(event, active));

  if (tauri) {
    listenJson<RemoteRequest>("remote", (request) => {
      for (const intent of routeRemote(request, active.current)) active.handle(intent);
    });
    tauriShell.listen("shortcut", (action) => {
      const intent = routeShortcut(action, active.current);
      if (intent !== null) active.handle(intent);
    });
    attachBarDrag(root, tauriShell, movable, (run) => requestAnimationFrame(run));
    // A long answer may use most of the screen before the panel scrolls.
    const bodyMax = Math.max(320, Math.round(screen.availHeight - 300));
    document.documentElement.style.setProperty("--body-max", `${bodyMax}px`);
    // One path sizes the window: the root's own box, at most once a frame, only when it changed.
    const measure = createBarSizer(
      (width, height) => void tauriShell.invoke("place_bar", { width, height }),
      (run) => requestAnimationFrame(run),
    );
    new ResizeObserver(() => {
      const { width, height } = root.getBoundingClientRect();
      measure(width, height);
    }).observe(root);
  } else {
    window.addEventListener("keydown", (event) => {
      if (event.altKey && event.code === "Space") {
        event.preventDefault();
        active.toggle();
      }
    });
    active.toggle();
  }
}

function startInk(): void {
  const show = createInkView(root);
  listenJson<OverlayState>("overlay-state", show);
}

function startMascot(): void {
  const show = createMascotView(root, () => void tauriShell.invoke("mascot_clicked"));
  show(initialState());
  listenJson<OverlayState>("overlay-state", show);
}

async function startSettings(): Promise<void> {
  const platform = (await tauriShell.invoke("platform")) as Platform;
  const speech = await speechSourceFor(platform, tauriShell, navigator.language);
  const view = await createSettingsView(root, tauriSettingsApi(platform), params.get("pane") ?? "models", speech.available, speech.reason ?? undefined);
  listenJson<string>("show-pane", (pane) => void view.show(pane));
}

async function startWelcome(): Promise<void> {
  const platform = (await tauriShell.invoke("platform")) as Platform;
  await createWelcomeView(root, {
    platform: () => platform,
    permissions: async () => {
      try {
        return (await tauriShell.invoke("permission_status")) as Permissions;
      } catch (error) {
        throw new Error(String(error));
      }
    },
    openGuide: async () => void (await tauriShell.invoke("open_permission_guide")),
    resetPermission: async (permission) => {
      try {
        await tauriShell.invoke("reset_permission", { permission });
      } catch (error) {
        throw new Error(String(error));
      }
    },
    keyStatus: async () => (await tauriShell.invoke("key_status")) as KeyStatus,
    storeKey: async (variable, key) => {
      try {
        await tauriShell.invoke("store_key", { variable, key });
      } catch (error) {
        throw new Error(String(error));
      }
    },
    useDemo: async () => {
      try {
        const settings = (await tauriShell.invoke("get_settings")) as Settings;
        await tauriShell.invoke("save_settings", { settings: { ...settings, model: DEMO_MODEL } });
      } catch (error) {
        throw new Error(String(error));
      }
    },
    openShortcut: async () => ((await tauriShell.invoke("get_bindings")) as Record<string, string>)["toggle"] ?? "Alt+Space",
    close: () => void tauriShell.invoke("close_welcome"),
  });
}

const views: Record<string, () => void | Promise<void>> = {
  bar: startBar,
  ink: startInk,
  mascot: startMascot,
  settings: startSettings,
  welcome: startWelcome,
};
void (views[params.get("view") ?? "bar"] ?? startBar)();
