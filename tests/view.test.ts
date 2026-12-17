import { beforeEach, describe, expect, it, vi } from "vitest";
import { HANDS_BUSY, initialState, reduce, type OverlayInput, type OverlayState } from "../src/core/overlayState";
import { defaultBindings, keyLabels, NO_KEY_LABELS, type KeyLabels } from "../src/core/shortcuts";
import { routeKey, routeShortcut } from "../src/core/shortcutRouter";
import { createView, LOOK_AGAIN_MS, PAGE_SEEING, type Intent, type Seeing } from "../src/ui/view";

let root: HTMLElement;
let intents: Intent[];
let show: (state: OverlayState) => void;

const MIC_OFF = "Type what to do (mic is off, click the mic to turn it on)";
const state = (inputs: OverlayInput[]): OverlayState => inputs.reduce(reduce, initialState());
const started: OverlayInput[] = [
  { type: "ui/open" },
  { type: "ui/submit", task: "t1", text: "Export this report", at: 0 },
];
const text = (selector: string): string => root.querySelector(selector)?.textContent?.trim() ?? "";
const button = (name: string): HTMLButtonElement => {
  const found = [...root.querySelectorAll("button")].find(
    (b) => b.textContent?.trim() === name || b.getAttribute("aria-label") === name,
  );
  if (found === undefined) throw new Error(`no button named ${name}`);
  return found;
};

beforeEach(() => {
  document.body.innerHTML = '<div id="root"></div>';
  root = document.getElementById("root") as HTMLElement;
  intents = [];
  show = createView(root, (intent) => intents.push(intent), () => NO_KEY_LABELS, true);
});

describe("idle", () => {
  it("draws nothing but marks the phase", () => {
    show(initialState());
    expect(root.dataset["phase"]).toBe("idle");
    expect(root.querySelector("[data-part]")).toBeNull();
  });
});

describe("prompt", () => {
  beforeEach(() => show(state([{ type: "ui/open" }])));

  it("invites speech or typing while the mic is on", () => {
    expect(root.querySelector("input")?.placeholder).toBe("Say or type what to do");
  });

  it("says the mic is off when it is", () => {
    show(state([{ type: "ui/open" }, { type: "ui/toggleMic" }]));
    expect(root.querySelector("input")?.placeholder).toBe(MIC_OFF);
  });

  it("says the mic is off in the same words whatever the mic shortcut is", () => {
    const rebound = keyLabels({ ...defaultBindings("windows"), mic: "Ctrl+Shift+M" }, "windows");
    createView(root, () => {}, () => rebound, true)(state([{ type: "ui/open" }, { type: "ui/toggleMic" }]));
    expect(root.querySelector("input")?.placeholder).toBe(MIC_OFF);
  });

  it("submits the typed text on Enter", () => {
    const input = root.querySelector("input") as HTMLInputElement;
    input.value = "Export this report";
    input.dispatchEvent(new KeyboardEvent("keydown", { key: "Enter", bubbles: true }));
    expect(intents).toEqual([{ type: "submit", text: "Export this report" }]);
  });

  it("submits the typed text from the Run button", () => {
    (root.querySelector("input") as HTMLInputElement).value = "Sort it";
    button("Run").click();
    expect(intents).toEqual([{ type: "submit", text: "Sort it" }]);
  });

  it("closes on Escape", () => {
    root.querySelector("input")?.dispatchEvent(new KeyboardEvent("keydown", { key: "Escape", bubbles: true }));
    expect(intents).toEqual([{ type: "close" }]);
  });

  it("toggles the mic from its button and reports whether it is on", () => {
    expect(button("Microphone").getAttribute("aria-pressed")).toBe("true");
    expect(button("Microphone").disabled).toBe(false);
    expect(button("Microphone").title).toBe("");
    button("Microphone").click();
    expect(intents).toEqual([{ type: "toggleMic" }]);
  });

  it("marks the current mode and offers the others", () => {
    expect(button("Act").getAttribute("aria-pressed")).toBe("true");
    button("Guide").click();
    expect(intents).toEqual([{ type: "setMode", mode: "guide" }]);
  });

  it.each([
    ["act", "It clicks and types for you."],
    ["dry", "It plans every step and shows them, but touches nothing."],
    ["guide", "It points at where to click, and you do the clicking."],
  ] as const)("explains %s mode under the mode buttons", (mode, hint) => {
    show(state([{ type: "ui/open" }, { type: "ui/setMode", mode }]));
    expect(text("[data-part=mode-hint]")).toBe(hint);
  });

  it("shows heard words in the input", () => {
    show(state([{ type: "ui/open" }, { type: "heard", task: "", text: "export this", final: false }]));
    expect((root.querySelector("input") as HTMLInputElement).value).toBe("export this");
  });

  it("keeps what was typed when an unrelated update arrives", () => {
    const input = root.querySelector("input") as HTMLInputElement;
    input.value = "half typed";
    show(state([{ type: "ui/open" }, { type: "ui/toggleMic" }]));
    expect((root.querySelector("input") as HTMLInputElement).value).toBe("half typed");
  });
});

describe("running", () => {
  it("shows Thinking with a way to stop", () => {
    show(state(started));
    expect(text("[data-part=title]")).toBe("Thinking");
    button("Stop").click();
    expect(intents).toEqual([{ type: "stop" }]);
  });

  it("shows the step, its number and the time", () => {
    show(
      state([
        ...started,
        { type: "step", task: "t1", n: 2, title: "Clicking Export", dry: false },
        { type: "ui/tick", at: 3_000 },
      ]),
    );
    expect(text("[data-part=title]")).toBe("Clicking Export");
    expect(text("[data-part=meta]")).toBe("step 2 · 0:03");
  });

  it("offers Pause while working", () => {
    show(state([...started, { type: "step", task: "t1", n: 1, title: "Clicking Export", dry: false }]));
    button("Pause").click();
    expect(intents).toEqual([{ type: "pause" }]);
  });

  it("tags a dry-run step", () => {
    show(state([...started, { type: "step", task: "t1", n: 1, title: "Would click Export", dry: true }]));
    expect(text("[data-part=tag]")).toBe("Dry run");
  });

  it("has no dry-run tag on a real step", () => {
    show(state([...started, { type: "step", task: "t1", n: 1, title: "Clicking Export", dry: false }]));
    expect(root.querySelector("[data-part=tag]")).toBeNull();
  });

  it("shows a title as text, never as markup", () => {
    show(state([...started, { type: "step", task: "t1", n: 1, title: "<img src=x onerror=alert(1)>", dry: false }]));
    expect(root.querySelector("img")).toBeNull();
    expect(text("[data-part=title]")).toBe("<img src=x onerror=alert(1)>");
  });

  it("never lists the steps in the pill", () => {
    show(state([...started, { type: "step", task: "t1", n: 1, title: "Reading the window", dry: false }]));
    expect(root.querySelector("[data-part=steps]")).toBeNull();
  });

  it("opens the panel from its Expand button", () => {
    show(state([...started, { type: "step", task: "t1", n: 1, title: "Reading the window", dry: false }]));
    button("Expand").click();
    expect(intents).toEqual([{ type: "open" }]);
  });

  it("keeps the full title for hovering when it is cut short", () => {
    const long = "Opening the Export dialog in the Ledger app, then choosing PDF and the Q3 range";
    show(state([...started, { type: "step", task: "t1", n: 1, title: long, dry: false }]));
    expect(root.querySelector("[data-part=title]")?.getAttribute("title")).toBe(long);
  });
});

describe("a steady pill, so it does not flicker", () => {
  const step = (n: number, title: string): OverlayInput => ({ type: "step", task: "t1", n, title, dry: false });

  it("keeps the same pill while the clock ticks", () => {
    show(state([...started, step(1, "Reading the window")]));
    const pill = root.querySelector("[data-part=pill]");
    const title = root.querySelector("[data-part=title]");
    show(state([...started, step(1, "Reading the window"), { type: "ui/tick", at: 1_000 }]));
    expect(root.querySelector("[data-part=pill]")).toBe(pill);
    expect(root.querySelector("[data-part=title]")).toBe(title);
  });

  it("keeps the same pill from thinking to working to done", () => {
    show(state(started));
    const pill = root.querySelector("[data-part=pill]");
    show(state([...started, step(1, "Reading the window")]));
    expect(root.querySelector("[data-part=pill]")).toBe(pill);
    show(state([...started, step(1, "Reading the window"), { type: "done", task: "t1", summary: "Saved", steps: 1 }]));
    expect(root.querySelector("[data-part=pill]")).toBe(pill);
  });

  it("changes only the time when the clock ticks", () => {
    show(state([...started, step(1, "Reading the window")]));
    const seen: string[] = [];
    const watcher = new MutationObserver((records) => records.forEach((r) => seen.push((r.target as Element).nodeName ?? "")));
    watcher.observe(root, { subtree: true, childList: true, characterData: true, attributes: true });
    show(state([...started, step(1, "Reading the window"), { type: "ui/tick", at: 1_000 }]));
    const changes = watcher.takeRecords();
    watcher.disconnect();
    expect(changes.length).toBeGreaterThan(0);
    for (const change of changes) {
      const host = change.target.nodeType === Node.TEXT_NODE ? change.target.parentElement : (change.target as Element);
      expect(host?.getAttribute("data-part")).toBe("meta");
    }
  });

  it("shows the first line of a long answer in the pill", () => {
    show(state([...started, { type: "done", task: "t1", summary: "Saved the report.\nIt is on the Desktop.", steps: 1 }]));
    expect(text("[data-part=title]")).toBe("Saved the report.");
  });
});

describe("the panel", () => {
  const step = (n: number, title: string): OverlayInput => ({ type: "step", task: "t1", n, title, dry: false });
  const opened = (inputs: OverlayInput[]): OverlayState => state([...inputs, { type: "ui/open" }]);
  const rows = (): string[] => [...root.querySelectorAll("[data-part=steps] li")].map((li) => li.textContent?.trim() ?? "");

  it("lists every step so far and marks the current one", () => {
    show(opened([...started, step(1, "Reading the window"), step(2, "Clicking Export")]));
    expect(rows()).toEqual(["Reading the window", "Clicking Export"]);
    expect(root.querySelector("[data-part=steps] li:last-child")?.getAttribute("aria-current")).toBe("step");
  });

  it("adds a row for a new step without redrawing the earlier ones", () => {
    show(opened([...started, step(1, "Reading the window")]));
    const first = root.querySelector("[data-part=steps] li");
    show(opened([...started, step(1, "Reading the window"), step(2, "Clicking Export")]));
    expect(root.querySelector("[data-part=steps] li")).toBe(first);
  });

  it("names what was asked, with the time and a way to stop", () => {
    show(opened([...started, step(1, "Reading the window"), { type: "ui/tick", at: 65_000 }]));
    expect(text("[data-part=request]")).toBe("Export this report");
    expect(text("[data-part=elapsed]")).toBe("1:05");
    button("Stop").click();
    expect(intents).toContainEqual({ type: "stop" });
  });

  it("shows the whole answer, every line of it", () => {
    show(opened([...started, { type: "done", task: "t1", summary: "Saved the report.\nIt is on the Desktop.", steps: 1 }]));
    expect(root.querySelector("[data-part=answer]")?.textContent).toBe("Saved the report.\nIt is on the Desktop.");
  });

  it("sends a follow-up typed under the answer", () => {
    show(opened([...started, { type: "done", task: "t1", summary: "Saved", steps: 1 }]));
    const input = root.querySelector("input") as HTMLInputElement;
    expect(input.placeholder).toBe("Follow up");
    input.value = "Now email it";
    input.dispatchEvent(new KeyboardEvent("keydown", { key: "Enter", bubbles: true }));
    expect(intents).toEqual([{ type: "submit", text: "Now email it" }]);
  });

  it("keeps the input, and what was typed in it, while the task runs on", () => {
    show(opened([...started, step(1, "Reading the window")]));
    const input = root.querySelector("input") as HTMLInputElement;
    show(opened([...started, step(1, "Reading the window"), step(2, "Clicking Export")]));
    expect(root.querySelector("input")).toBe(input);
  });

  it("does not take a new request while a task runs", () => {
    show(opened([...started, step(1, "Reading the window")]));
    expect((root.querySelector("input") as HTMLInputElement).disabled).toBe(true);
  });

  it("shows the earlier turns of the conversation", () => {
    const followed: OverlayInput[] = [
      ...started,
      { type: "done", task: "t1", summary: "Saved it", steps: 1 },
      { type: "ui/open" },
      { type: "ui/submit", task: "t2", text: "Now email it", at: 1 },
    ];
    show(opened(followed));
    const turns = [...root.querySelectorAll("[data-part=turns] li")].map((li) => li.textContent);
    expect(turns).toEqual(["Export this reportSaved it"]);
    expect(text("[data-part=request]")).toBe("Now email it");
  });

  it("asks a question with the action's name on its button", () => {
    show(opened([...started, { type: "confirm", task: "t1", id: "c1", question: "Send this reply to Mara?", allow: "Send" }]));
    expect(text("[data-part=question]")).toBe("Send this reply to Mara?");
    button("Send").click();
    expect(intents).toEqual([{ type: "answer", allow: true }]);
  });

  it("offers only Dismiss once the task is done", () => {
    show(opened([...started, { type: "done", task: "t1", summary: "Saved it", steps: 1 }]));
    const result = [...root.querySelectorAll(".result button")].map((b) => b.getAttribute("aria-label") ?? b.textContent);
    expect(result).toEqual(["Dismiss"]);
  });

  it("makes the allow button the primary one", () => {
    show(opened([...started, { type: "confirm", task: "t1", id: "c1", question: "Send?", allow: "Send" }]));
    expect(button("Send").classList.contains("primary")).toBe(true);
    expect(button("Skip").classList.contains("primary")).toBe(false);
  });

  it("shows a failure in full with Retry", () => {
    show(opened([...started, { type: "failed", task: "t1", reason: "Couldn't find Export", detail: "nothing changed" }]));
    expect(text("[data-part=answer]")).toBe("Couldn't find Export");
    expect(text("[data-part=detail]")).toBe("nothing changed");
    button("Retry").click();
    expect(intents).toEqual([{ type: "retry" }]);
  });

  it("collapses to the pill from its button and on Escape", () => {
    show(opened([...started, step(1, "Reading the window")]));
    button("Collapse").click();
    root.querySelector("input")?.dispatchEvent(new KeyboardEvent("keydown", { key: "Escape", bubbles: true }));
    expect(intents).toEqual([{ type: "close" }, { type: "close" }]);
  });

  it("goes back to the very same pill when collapsed", () => {
    show(state([...started, step(1, "Reading the window")]));
    const pill = root.querySelector("[data-part=pill]");
    show(opened([...started, step(1, "Reading the window")]));
    expect(root.querySelector("[data-part=pill]")).toBeNull();
    show(state([...started, step(1, "Reading the window"), { type: "ui/open" }, { type: "ui/close" }]));
    expect(root.querySelector("[data-part=pill]")).toBe(pill);
  });
});

describe("your move", () => {
  const working: OverlayInput[] = [...started, { type: "step", task: "t1", n: 1, title: "Typing the reply", dry: false }];

  it("shows why it paused, with Resume and Stop", () => {
    show(state([...working, { type: "paused", task: "t1", reason: "You are using the window the agent needs", resumable: true }]));
    expect(text("[data-part=title]")).toBe("You are using the window the agent needs");
    button("Resume").click();
    button("Stop").click();
    expect(intents).toEqual([{ type: "resume" }, { type: "stop" }]);
  });

  it("offers only Stop while the agent waits for you to let go of the mouse, since Resume could not end that wait", () => {
    const waiting: OverlayInput = { type: "paused", task: "t1", reason: "Waiting until you stop using the mouse and keyboard", resumable: false };
    show(state([...working, waiting]));
    expect(text("[data-part=title]")).toBe("Waiting until you stop using the mouse and keyboard");
    expect(() => button("Resume")).toThrow();
    show(state([...working, waiting, { type: "ui/open" }]));
    expect(() => button("Resume")).toThrow();
    expect(() => button("Stop")).not.toThrow();
  });

  it("asks the question and names the action on its button", () => {
    show(state([...working, { type: "confirm", task: "t1", id: "c1", question: "Send this reply to Mara?", allow: "Send" }]));
    expect(text("[data-part=title]")).toBe("Send this reply to Mara?");
    button("Send").click();
    button("Skip").click();
    expect(intents).toEqual([
      { type: "answer", allow: true },
      { type: "answer", allow: false },
    ]);
  });

  it("says what was undone", () => {
    show(state([...working, { type: "undone", task: "t1", summary: "Moved 3 files back to Downloads" }]));
    expect(text("[data-part=title]")).toBe("Moved 3 files back to Downloads");
  });
});

describe("guide", () => {
  const mark = (n: number, title: string): OverlayInput => ({
    type: "guide", task: "t1", n, total: 2, title, shape: "circle", x: 1088, y: 295, w: 116, h: 56, label: `${n} · Click here`,
  });
  const guiding: OverlayInput[] = [...started, mark(1, "Click Export, top right"), mark(2, "Then choose PDF")];

  it("names the pointer and where it is in the sequence", () => {
    show(state(guiding));
    expect(text("[data-part=title]")).toBe("Click Export, top right");
    expect(text("[data-part=meta]")).toBe("Guide · 1 of 2");
  });

  it("offers Next, then Done on the last pointer", () => {
    show(state(guiding));
    button("Next").click();
    show(state([...guiding, { type: "ui/guideNext" }]));
    button("Done").click();
    expect(intents).toEqual([{ type: "guideNext" }, { type: "guideNext" }]);
  });
});

describe("guide steps from a live agent, whose count is not known", () => {
  const live = (n: number, title: string): OverlayInput => ({
    type: "guide", task: "t1", n, total: 0, title, shape: "none", x: 0, y: 0, w: 0, h: 0, label: title,
  });

  it("numbers the step without a total", () => {
    show(state([...started, live(1, "Click Export, top right")]));
    expect(text("[data-part=meta]")).toBe("Guide · step 1");
  });

  it("offers Next while the agent may add more steps", () => {
    show(state([...started, live(1, "Click Export")]));
    expect(() => button("Next")).not.toThrow();
  });

  it("offers Done on the last step once the agent has finished", () => {
    show(state([...started, live(1, "Click Export"), { type: "done", task: "t1", summary: "That's it", steps: 0 }]));
    expect(() => button("Done")).not.toThrow();
  });
});

describe("finished", () => {
  it("shows the result with Follow up and a way to dismiss", () => {
    show(state([...started, { type: "done", task: "t1", summary: "Saved Q3-revenue.pdf to Desktop", steps: 4 }]));
    expect(text("[data-part=title]")).toBe("Saved Q3-revenue.pdf to Desktop");
    button("Follow up").click();
    button("Dismiss").click();
    expect(intents).toEqual([{ type: "open" }, { type: "dismiss" }]);
  });

  it("shows why it failed and what state things are in", () => {
    show(state([...started, { type: "failed", task: "t1", reason: "Couldn't find Export in Ledger", detail: "nothing changed" }]));
    expect(text("[data-part=title]")).toBe("Couldn't find Export in Ledger");
    expect(text("[data-part=meta]")).toBe("nothing changed");
    button("Retry").click();
    expect(intents).toEqual([{ type: "retry" }]);
  });
});

describe("shortcut hints", () => {
  const MAC = keyLabels(defaultBindings("mac"), "mac");
  let labels: KeyLabels;
  const step: OverlayInput = { type: "step", task: "t1", n: 1, title: "Clicking Export", dry: false };
  const working = state([...started, step]);
  const opened = (inputs: OverlayInput[]): OverlayState => state([...inputs, { type: "ui/open" }]);
  /** The key cap on the button whose visible label (or accessible name) is `name`. */
  const hint = (name: string): string => {
    const found = [...root.querySelectorAll("button")].find(
      (b) => b.firstChild?.textContent?.trim() === name || b.getAttribute("aria-label") === name,
    );
    if (found === undefined) throw new Error(`no button named ${name}`);
    return found.querySelector("kbd")?.textContent ?? "";
  };

  beforeEach(() => {
    labels = MAC;
    show = createView(root, (intent) => intents.push(intent), () => labels, true);
  });

  it("shows only the keys that work from any app on the pill, which never has the keyboard", () => {
    show(working);
    expect(hint("Expand")).toBe("⌥Space");
    expect(hint("Stop")).toBe("Esc Esc");
    expect(hint("Pause")).toBe("");
  });

  it("shows every key on the focused panel", () => {
    show(opened([...started, step]));
    expect(hint("Pause")).toBe("⌘P");
    expect(hint("Stop")).toBe("Esc Esc");
    expect(hint("Collapse")).toBe("⌥Space");
  });

  it("shows the mode and microphone keys while the panel takes a request", () => {
    show(state([{ type: "ui/open" }]));
    expect([hint("Act"), hint("Dry run"), hint("Guide")]).toEqual(["⌘1", "⌘2", "⌘3"]);
    expect(hint("Microphone")).toBe("⌘D");
  });

  it("shows the keys that answer a question", () => {
    show(opened([...started, { type: "confirm", task: "t1", id: "c1", question: "Send?", allow: "Send" }]));
    expect(hint("Send")).toBe("⌘↩");
    expect(hint("Skip")).toBe("⌘⌫");
  });

  it("shows the run-again key after a failure", () => {
    show(opened([...started, { type: "failed", task: "t1", reason: "no", detail: "" }]));
    expect(hint("Retry")).toBe("⌘R");
  });

  it("opens History and Settings from the panel head, with their keys", () => {
    show(state([{ type: "ui/open" }]));
    expect(hint("History")).toBe("⌘Y");
    expect(hint("Settings")).toBe("⌘,");
    for (const name of ["History", "Settings"]) {
      [...root.querySelectorAll("button")].find((b) => b.firstChild?.textContent === name)?.click();
    }
    expect(intents).toEqual([
      { type: "openPane", pane: "history" },
      { type: "openPane", pane: "models" },
    ]);
  });

  it("draws no key caps when hints are switched off", () => {
    labels = NO_KEY_LABELS;
    show(opened([...started, step]));
    expect(root.querySelector("kbd")).toBeNull();
  });

  it("redraws the key caps when the bindings change", () => {
    show(opened([...started, step]));
    labels = { ...MAC, pause: "⌘K" };
    show(opened([...started, step, { type: "ui/tick", at: 1_000 }]));
    expect(hint("Pause")).toBe("⌘K");
  });

  it("keeps a key cap out of the button's accessible name", () => {
    show(opened([...started, step]));
    expect(root.querySelector("kbd")?.getAttribute("aria-hidden")).toBe("true");
  });
});

describe("icon buttons", () => {
  /** What the button draws: whether it has an icon, any text a font would place, and the square icon shape. */
  const drawn = (name: string): [boolean, string, boolean] => [
    button(name).querySelector("svg") !== null,
    button(name).textContent ?? "",
    button(name).classList.contains("icon"),
  ];

  it("draws Expand on the pill as an icon, not a font character", () => {
    show(state([...started, { type: "step", task: "t1", n: 1, title: "Clicking Export", dry: false }]));
    expect(drawn("Expand")).toEqual([true, "", true]);
  });

  it("draws Collapse and Microphone on the panel as icons", () => {
    show(state([{ type: "ui/open" }]));
    expect(drawn("Collapse")).toEqual([true, "", true]);
    expect(drawn("Microphone")).toEqual([true, "", true]);
    expect(button("Run").classList.contains("icon")).toBe(false);
  });

  it("draws Dismiss as an icon once the task is done", () => {
    show(state([...started, { type: "done", task: "t1", summary: "Saved", steps: 0 }]));
    expect(drawn("Dismiss")).toEqual([true, "", true]);
  });
});

describe("private mode", () => {
  const sharingMail: OverlayInput[] = [
    { type: "ui/setPreferences", chosen: { defaultView: "pill", sharing: { kind: "app", app: "Mail" } } },
    ...started,
  ];

  it("shows the shared app in the pill while the task runs", () => {
    show(state([...sharingMail, { type: "step", task: "t1", n: 1, title: "Reading the inbox", dry: false }]));
    expect(text("[data-part=pill] [data-part=tag]")).toBe("Sharing: Mail");
  });

  it("shows the shared app in the panel while the task runs", () => {
    show(state([...sharingMail, { type: "ui/open" }]));
    expect(text("[data-part=sharing]")).toBe("Sharing: Mail");
    expect(root.querySelector<HTMLElement>("[data-part=sharing]")?.hidden).toBe(false);
  });

  it("shows no sharing label when every app is shared", () => {
    show(state(started));
    expect(root.querySelector("[data-part=pill] [data-part=tag]")).toBeNull();
    show(state([...started, { type: "ui/open" }]));
    expect(root.querySelector<HTMLElement>("[data-part=sharing]")?.hidden).toBe(true);
  });
});

describe("without voice", () => {
  const NO_VOICE = "Type what to do (voice is not available here)";
  const prompt = state([{ type: "ui/open" }]);
  const micOff = state([{ type: "ui/open" }, { type: "ui/toggleMic" }]);
  const opened = (inputs: OverlayInput[]): OverlayState => state([...inputs, { type: "ui/open" }]);
  const placeholder = (): string => (root.querySelector("input") as HTMLInputElement).placeholder;

  beforeEach(() => {
    show = createView(root, (intent) => intents.push(intent), () => NO_KEY_LABELS, false);
  });

  it("asks for typing only, whether the mic is on or off", () => {
    show(prompt);
    expect(placeholder()).toBe(NO_VOICE);
    show(micOff);
    expect(placeholder()).toBe(NO_VOICE);
  });

  it("greys out the mic, says why, and never shows it pressed", () => {
    for (const shown of [prompt, micOff]) {
      show(shown);
      const mic = button("Microphone");
      expect([mic.disabled, mic.title, mic.getAttribute("aria-pressed")]).toEqual([
        true,
        "Voice is not available here",
        "false",
      ]);
    }
  });

  it("puts no key cap on the mic, though other buttons keep theirs", () => {
    show = createView(root, () => {}, () => keyLabels(defaultBindings("mac"), "mac"), false);
    show(prompt);
    expect(button("Microphone").querySelector("kbd")).toBeNull();
    const act = [...root.querySelectorAll("button")].find((b) => b.firstChild?.textContent === "Act");
    expect(act?.querySelector("kbd")?.textContent).toBe("⌘1");
  });

  it("keeps the running and follow-up placeholders", () => {
    show(opened(started));
    expect(placeholder()).toBe("Working… Stop it to change course");
    show(opened([...started, { type: "done", task: "t1", summary: "Saved", steps: 1 }]));
    expect(placeholder()).toBe("Follow up");
  });
});

describe("a question's picture", () => {
  const PNG = "data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg==";
  const MISSING = "No picture of the area could be shown, so this cannot be allowed.";
  const QUESTION = "Allow clicks in this area of Ledger, again and again until the time limit, as long as the cell is lit?";
  const working: OverlayInput[] = [...started, { type: "step", task: "t1", n: 1, title: "Watching the window", dry: false }];
  const ask = (preview?: unknown, extra: Record<string, unknown> = {}): OverlayInput =>
    ({ type: "confirm", task: "t1", id: "c1", question: QUESTION, allow: "Allow", preview, ...extra }) as OverlayInput;
  const images = (): HTMLImageElement[] => [...root.querySelectorAll("img")];
  /** The question's own buttons, in the panel or the pill. */
  const buttons = (): string[] =>
    [...root.querySelectorAll("[data-part=ask] .actions button, [data-part=pill] button")].map(
      (b) => b.textContent?.trim() || (b.getAttribute("aria-label") ?? ""),
    );
  const missing = (): HTMLElement | null => root.querySelector<HTMLElement>("[data-part=picture-missing]");

  /**
   * Where things are in the panel, as the test lays them out: every element has no height until placed, as in
   * jsdom. `later` waits for `look()`, as the page waits for its next frame.
   */
  const sight = (() => {
    let boxes = new Map<Element, { top: number; bottom: number }>();
    let queued: (() => void)[] = [];
    let hidden = false;
    let shown: (() => void)[] = [];
    const seeing: Seeing = {
      edges: (node) => boxes.get(node) ?? { top: 0, bottom: 0 },
      later: (run) => void queued.push(run),
      hidden: () => hidden,
      onShown: (run) => void shown.push(run),
    };
    return {
      seeing,
      reset(): void {
        boxes = new Map();
        queued = [];
        hidden = false;
        shown = [];
      },
      /** The page stops being visible (its window covered or minimised), or becomes visible again. */
      setHidden(now: boolean): void {
        hidden = now;
        if (!now) shown.forEach((run) => run());
      },
      /** Places each part, by selector, at [top, bottom]; the panel's scroll area is `body`, the question's pinned footer `actions`. */
      place(parts: Record<string, [number, number]>): void {
        const selectors: Record<string, string> = {
          body: "[data-part=panel-body]",
          actions: "[data-part=ask-foot]",
          question: "[data-part=question]",
          picture: "[data-part=ask] img",
          screenText: "[data-part=screen-text]",
        };
        for (const [name, [top, bottom]] of Object.entries(parts)) {
          const node = root.querySelector(selectors[name] ?? name);
          if (node === null) throw new Error(`nothing to place for ${name}`);
          boxes.set(node, { top, bottom });
        }
      },
      /** Runs what waited for the page to be laid out. */
      look(): void {
        const now = queued;
        queued = [];
        for (const run of now) run();
      },
      /** The person scrolls the panel's body. */
      scroll(): void {
        root.querySelector("[data-part=panel-body]")?.dispatchEvent(new Event("scroll"));
      },
    };
  })();

  /** Everything in plain view: a tall scroll area with the question, the picture and the text in it. */
  const allInView = (): void => {
    sight.place({ body: [0, 1000], actions: [960, 1000], question: [10, 100], picture: [110, 400] });
    if (root.querySelector("[data-part=screen-text]:not([hidden])") !== null) sight.place({ screenText: [410, 500] });
    sight.look();
  };

  /** The view and the reducer together, as the controller joins them: the view's reports reach the state. */
  function live(inputs: OverlayInput[]): { current: () => OverlayState; handle: (input: OverlayInput) => void } {
    sight.reset();
    let current = state(inputs);
    const handle = (input: OverlayInput): void => {
      current = reduce(current, input);
      draw(current);
    };
    const draw = createView(
      root,
      (intent) => {
        intents.push(intent);
        if (intent.type === "picture") handle({ type: intent.shown ? "ui/pictureShown" : "ui/pictureFailed", id: intent.id });
        if (intent.type === "seen") handle({ type: "ui/partSeen", id: intent.id, part: intent.part });
        if (intent.type === "close" || intent.type === "open") handle({ type: `ui/${intent.type}` });
      },
      () => NO_KEY_LABELS,
      true,
      sight.seeing,
    );
    root.replaceChildren();
    draw(current);
    return { current: () => current, handle };
  }

  const load = (image: HTMLImageElement | undefined, width: number, height: number): void => {
    Object.defineProperty(image, "naturalWidth", { value: width, configurable: true });
    Object.defineProperty(image, "naturalHeight", { value: height, configurable: true });
    image?.dispatchEvent(new Event("load"));
  };

  it("opens the panel, with the whole question, the picture and the buttons, and offers Allow only once it is shown", () => {
    const view = live([...working, ask(PNG)]);
    expect(root.querySelector("[data-part=panel]")).not.toBeNull();
    expect(text("[data-part=question]")).toBe(QUESTION);
    const [image] = images();
    expect(image?.getAttribute("src")).toBe(PNG);
    expect(image?.getAttribute("alt")).toBe("The area the clicks are limited to");
    // Before the picture is drawn there is nothing to allow.
    expect(buttons()).toContain("Skip");
    expect(buttons()).not.toContain("Allow");
    expect(routeShortcut("allow", view.current())).toBeNull();
    load(image, 480, 300);
    expect(view.current().confirm?.picture).toBe("shown");
    // Drawn, but not yet looked at in the panel.
    expect(buttons()).not.toContain("Allow");
    allInView();
    expect(view.current().confirm?.seen).toEqual(["picture", "question"]);
    expect(routeShortcut("allow", view.current())).toEqual({ type: "answer", allow: true });
    expect(() => button("Allow")).not.toThrow();
    expect(missing()?.hidden).toBe(true);
    const question = root.querySelector("[data-part=question]") as Node;
    expect(question.compareDocumentPosition(image as Node)).toBe(Node.DOCUMENT_POSITION_FOLLOWING);
    expect((image as Node).compareDocumentPosition(button("Allow"))).toBe(Node.DOCUMENT_POSITION_FOLLOWING);
    button("Allow").click();
    expect(intents.at(-1)).toEqual({ type: "answer", allow: true });
  });

  it.each([
    ["a wrong prefix", "data:image/gif;base64,R0lGODlhAQABAAAAACw="],
    ["a javascript: URL", "javascript:alert(1)"],
    ["a remote URL", "https://example.com/a.png"],
    ["an SVG", "data:image/svg+xml;base64,PHN2Zz48L3N2Zz4="],
    ["characters that are not base64", 'data:image/png;base64,x" onerror="alert(1)'],
    ["one over the length limit", `data:image/png;base64,${"A".repeat(98_304)}`],
    ["a number", 7],
    ["the parser's mark for one that may not be shown", ""],
  ])("for %s, says no picture could be shown and offers no Allow", (_name, preview) => {
    const view = live([...working, ask(preview)]);
    expect(routeShortcut("allow", view.current())).toBeNull();
    expect(images()).toEqual([]);
    expect(text("[data-part=question]")).toBe(QUESTION);
    expect(missing()?.hidden).toBe(false);
    expect(missing()?.textContent).toBe(MISSING);
    expect(buttons()).toEqual(["Skip"]);
  });

  it.each<[string, (image: HTMLImageElement | undefined) => void]>([
    ["fails to load", (image) => image?.dispatchEvent(new Event("error"))],
    ["is wider than 1024 px", (image) => load(image, 1025, 300)],
    ["is taller than 1024 px", (image) => load(image, 300, 1025)],
    ["decodes to nothing", (image) => load(image, 0, 0)],
  ])("when the picture %s, says no picture could be shown and offers no Allow", (_name, happen) => {
    const view = live([...working, ask(PNG)]);
    happen(images()[0]);
    expect(view.current().confirm?.picture).toBe("missing");
    expect(routeShortcut("allow", view.current())).toBeNull();
    expect(routeShortcut("skip", view.current())).toEqual({ type: "answer", allow: false });
    expect(images()).toEqual([]);
    expect(missing()?.hidden).toBe(false);
    expect(missing()?.textContent).toBe(MISSING);
    expect(buttons()).toEqual(["Skip"]);
  });

  describe("below the fold", () => {
    const SCREEN = ["Invoices", "Row 3 · Paid"];
    /** A scroll area 300 px tall whose bottom 40 px the question's buttons cover; `by` is how far it is scrolled. */
    const layout = (by: number): void => {
      sight.place({
        body: [0, 300],
        actions: [260, 300],
        question: [10 - by, 120 - by],
        picture: [130 - by, 430 - by],
        screenText: [440 - by, 500 - by],
      });
    };

    it("offers Allow only once the picture, the question and the window's text have each been in view", () => {
      const view = live([...working, ask(PNG, { screen_text: SCREEN })]);
      load(images()[0], 480, 600);
      layout(0);
      sight.look();
      // The question is in view, the top of the picture too, but not its bottom, nor the window's text.
      expect(view.current().confirm?.seen).toEqual(["question"]);
      expect(buttons()).toEqual(["Skip"]);
      expect(routeKey("Cmd+Enter", defaultBindings("mac"), view.current())).toBeNull();
      // Scrolled so the window's text sits under the buttons: the picture's bottom is now in view, the text is not.
      layout(205);
      sight.scroll();
      expect(view.current().confirm?.seen).toEqual(["question", "picture"]);
      expect(buttons()).toEqual(["Skip"]);
      // Scrolled further: the text is above the buttons.
      layout(250);
      sight.scroll();
      expect(view.current().confirm?.seen).toEqual(["question", "picture", "screenText"]);
      expect(buttons()).toEqual(["Allow", "Skip"]);
      expect(routeKey("Cmd+Enter", defaultBindings("mac"), view.current())).toEqual({ type: "answer", allow: true });
    });

    it("never offers Allow while nothing has any height, as when the panel is not laid out", () => {
      const view = live([...working, ask(PNG, { screen_text: SCREEN })]);
      load(images()[0], 480, 300);
      sight.look();
      sight.scroll();
      expect(view.current().confirm?.seen).toEqual([]);
      expect(buttons()).toEqual(["Skip"]);
    });

    it("counts nothing seen before the picture is drawn", () => {
      const view = live([...working, ask(PNG)]);
      layout(0);
      sight.look();
      sight.scroll();
      expect(view.current().confirm?.seen).toEqual([]);
    });
  });

  it("counts nothing seen while the page is hidden, and looks again once it can be seen", () => {
    const view = live([...working, ask(PNG)]);
    load(images()[0], 480, 300);
    sight.setHidden(true);
    allInView();
    sight.scroll();
    expect(view.current().confirm?.seen).toEqual([]);
    expect(buttons()).toEqual(["Skip"]);
    sight.setHidden(false);
    expect(view.current().confirm?.seen).toEqual(["picture", "question"]);
    expect(buttons()).toEqual(["Allow", "Skip"]);
  });

  it("must be drawn and seen again after the panel is collapsed and opened, and Cmd+Enter does nothing meanwhile", () => {
    const view = live([...working, ask(PNG)]);
    load(images()[0], 480, 300);
    allInView();
    expect(buttons()).toContain("Allow");
    const first = images()[0];
    button("Collapse").click();
    expect(view.current().view).toBe("pill");
    expect(view.current().confirm).toMatchObject({ picture: "pending", seen: [] });
    expect(routeKey("Cmd+Enter", defaultBindings("mac"), view.current())).toBeNull();
    expect(routeShortcut("allow", view.current())).toBeNull();
    // A late load of the picture let go of says nothing.
    load(first, 480, 300);
    expect(view.current().confirm?.picture).toBe("pending");
    button("Expand").click();
    const second = images()[0];
    expect(second).not.toBe(first);
    expect(buttons()).toEqual(["Skip"]);
    load(second, 480, 300);
    expect(buttons()).toEqual(["Skip"]);
    allInView();
    expect(buttons()).toEqual(["Allow", "Skip"]);
  });

  it("is drawn at a picture of exactly 1024 px each way", () => {
    const view = live([...working, ask(PNG)]);
    load(images()[0], 1024, 1024);
    expect(view.current().confirm?.picture).toBe("shown");
  });

  it("is never drawn from a state that holds a bad one", () => {
    const asked = { ...state([...working, ask(PNG)]) };
    show({ ...asked, confirm: { ...(asked.confirm as NonNullable<OverlayState["confirm"]>), preview: "javascript:alert(1)" } });
    expect(images()).toEqual([]);
  });

  it.each<[string, unknown]>([
    ["a valid one", PNG],
    ["an invalid one", "javascript:alert(1)"],
  ])("with %s, is never in the pill, which shows neither it nor Allow", (_name, preview) => {
    show(state([...working, ask(preview), { type: "ui/close" }]));
    expect(root.querySelector("[data-part=pill]")).not.toBeNull();
    expect(root.querySelector("[data-part=pill] img")).toBeNull();
    expect(text("[data-part=title]")).toBe("Open the panel to review");
    expect(buttons()).not.toContain("Allow");
    expect(root.innerHTML).not.toContain("base64");
    button("Expand").click();
    expect(intents.at(-1)).toEqual({ type: "open" });
  });

  it("leaves a question without a picture as it was, in the pill, with Allow", () => {
    show(state([...working, ask()]));
    expect(root.querySelector("[data-part=pill]")).not.toBeNull();
    expect(text("[data-part=title]")).toBe(QUESTION);
    expect(() => button("Allow")).not.toThrow();
    show(state([...working, ask(), { type: "ui/open" }]));
    expect(missing()?.hidden).toBe(true);
    expect(() => button("Allow")).not.toThrow();
  });

  it("shows the bridge's question, the text in the area and the assistant's words in their own labelled blocks, as text", () => {
    const screen_text = ["<b>Row 3</b>", '<img src=x onerror="alert(1)">'];
    const target = "the <script>alert(1)</script> cell";
    live([...working, ask(PNG, { screen_text, target })]);
    const block = (part: string): HTMLElement => root.querySelector(`[data-part=${part}]`) as HTMLElement;
    expect(block("question-block").querySelector(".ask-label")?.textContent).toBe("openSkydive");
    expect(block("screen-text").querySelector(".ask-label")?.textContent).toBe("Text in the area, as read from your window");
    expect(block("target").querySelector(".ask-label")?.textContent).toBe("The assistant describes it as");
    expect([...block("screen-text").querySelectorAll("li")].map((li) => li.textContent)).toEqual(screen_text);
    expect(block("target").querySelector(".target-text")?.textContent).toBe(`“${target}”`);
    // Rendered literally: no element came from the text.
    expect(root.querySelector("[data-part=ask] b, [data-part=ask] script")).toBeNull();
    expect(root.querySelectorAll("img")).toHaveLength(1);
    // Three separate blocks, not one inside another.
    for (const [a, b] of [["question-block", "screen-text"], ["screen-text", "target"], ["question-block", "target"]] as const) {
      expect(block(a).contains(block(b))).toBe(false);
      expect(block(b).contains(block(a))).toBe(false);
    }
  });

  it("shows neither block when the screen text or the target broke their limits, and cannot be allowed", () => {
    const view = live([...working, ask(PNG, { screen_text: ["x".repeat(81)], target: "y".repeat(201) })]);
    expect(missing()?.hidden).toBe(false);
    expect(images()).toEqual([]);
    expect(buttons()).toEqual(["Skip"]);
    expect(routeShortcut("allow", view.current())).toBeNull();
    expect(root.querySelector<HTMLElement>("[data-part=screen-text]")?.hidden).toBe(true);
    expect(root.querySelector<HTMLElement>("[data-part=target]")?.hidden).toBe(true);
    expect(root.textContent).not.toContain("x".repeat(81));
  });

  it.each<[string, OverlayInput]>([
    ["the question is answered", { type: "ui/answer", allow: false }],
    ["the task is stopped", { type: "stopped", task: "t1" }],
    ["the task is done", { type: "done", task: "t1", summary: "Clicked it", steps: 2 }],
  ])("goes when %s", (_name, input) => {
    show(state([...working, ask(PNG)]));
    expect(images()).toHaveLength(1);
    show(state([...working, ask(PNG), input]));
    expect(root.querySelector("img")).toBeNull();
    expect(root.innerHTML).not.toContain("base64");
  });

  it("is let go when the panel gives way to the pill", () => {
    show(state([...working, ask(PNG)]));
    const inPanel = images()[0];
    show(state([...working, ask(PNG), { type: "ui/close" }]));
    expect(inPanel?.isConnected).toBe(false);
    expect(inPanel?.hasAttribute("src")).toBe(false);
  });

  describe("taller than the panel: the scroll hint and Show the rest", () => {
    const SCREEN = ["Invoices", "Row 3 · Paid"];
    const HINT = "Scroll down to see the whole question; Take over appears once you have.";
    const takeOver = (extra: Record<string, unknown> = {}): OverlayInput =>
      ask(PNG, { allow: "Take over", screen_text: SCREEN, ...extra });
    const hint = (): HTMLElement | null => root.querySelector<HTMLElement>("[data-part=scroll-hint]");
    const showRest = (): HTMLButtonElement | null => root.querySelector<HTMLButtonElement>("[data-part=show-rest]");
    const seenIntents = (): Intent[] => intents.filter((intent) => intent.type === "seen");

    /**
     * The panel body as a scroll area 300 px tall over `height` px of content, its footer (hint and buttons) pinned
     * over its bottom 60 px. Setting `scrollTop` clamps as a browser does, and moves nothing until `follow()`.
     */
    function scrollArea(height: number): { body: HTMLElement; follow: (parts: Record<string, [number, number]>) => void } {
      const body = root.querySelector("[data-part=panel-body]") as HTMLElement;
      let top = 0;
      Object.defineProperty(body, "clientHeight", { value: 300, configurable: true });
      Object.defineProperty(body, "scrollHeight", { value: height, configurable: true });
      Object.defineProperty(body, "scrollTop", {
        configurable: true,
        get: () => top,
        set: (to: number) => void (top = Math.max(0, Math.min(height - 300, to))),
      });
      Object.defineProperty(root.querySelector("[data-part=ask-foot]"), "offsetHeight", { value: 60, configurable: true });
      return {
        body,
        /** Lays the parts out at the current scroll position, then the browser's scroll event comes. */
        follow(parts) {
          const moved = Object.fromEntries(Object.entries(parts).map(([name, [a, b]]) => [name, [a - top, b - top]]));
          sight.place({ body: [0, 300], actions: [240, 300], ...moved } as Record<string, [number, number]>);
          sight.scroll();
        },
      };
    }
    const PARTS: Record<string, [number, number]> = { question: [10, 120], picture: [130, 430], screenText: [440, 500] };

    /** A question whose picture is drawn and looked at once, at the top: only the question is seen. */
    function tall(height = 560, extra: Record<string, unknown> = {}): ReturnType<typeof live> & ReturnType<typeof scrollArea> {
      const view = live([...working, takeOver(extra)]);
      load(images()[0], 480, 600);
      const area = scrollArea(height);
      sight.place({ body: [0, 300], actions: [240, 300], ...PARTS });
      sight.look();
      return { ...view, ...area };
    }

    it("says to scroll while Allow is withheld for parts not yet in view, and offers Show the rest", () => {
      const view = tall();
      expect(view.current().confirm?.seen).toEqual(["question"]);
      expect(buttons()).toEqual(["Skip"]);
      expect(hint()?.textContent).toContain(HINT);
      expect(showRest()?.textContent).toBe("Show the rest");
      expect(showRest()?.disabled).toBe(false);
      // Near the question's buttons: in the same pinned footer, above them.
      const foot = root.querySelector("[data-part=ask-foot]") as HTMLElement;
      expect(foot.contains(hint())).toBe(true);
      expect(foot.firstElementChild).toBe(hint());
    });

    it("names the question's own allow button, not Take over", () => {
      tall(560, { allow: "Start clicking" });
      expect(buttons()).toEqual(["Skip"]);
      expect(hint()?.textContent).toContain("Scroll down to see the whole question; Start clicking appears once you have.");
      expect(hint()?.textContent).not.toContain("Take over");
    });

    it("says nothing before the parts were first looked for, as right after the picture is drawn", () => {
      live([...working, takeOver()]);
      load(images()[0], 480, 600);
      expect(buttons()).toEqual(["Skip"]);
      expect(hint()).toBeNull();
    });

    it("scrolls towards what is not seen, a page at most, reports nothing seen by itself, and goes once Allow is offered", () => {
      const view = tall();
      const before = seenIntents().length;
      showRest()?.click();
      // Scrolled down until the picture's bottom is 8 px inside the visible band (430 - 240 + 8), within one page
      // (300 - 60 covered - 24 kept); but nothing moved into view yet as far as the view knows: only the visibility
      // check, on the scroll event, decides what was seen.
      expect(view.body.scrollTop).toBe(198);
      expect(seenIntents()).toHaveLength(before);
      expect(view.current().confirm?.seen).toEqual(["question"]);
      expect(buttons()).toEqual(["Skip"]);
      view.follow(PARTS);
      expect(view.current().confirm?.seen).toEqual(["question", "picture"]);
      expect(hint()).not.toBeNull();
      showRest()?.click();
      expect(view.body.scrollTop).toBe(260);
      expect(view.current().confirm?.seen).toEqual(["question", "picture"]);
      view.follow(PARTS);
      expect(view.current().confirm?.seen).toEqual(["question", "picture", "screenText"]);
      expect(buttons()).toEqual(["Take over", "Skip"]);
      expect(hint()).toBeNull();
      expect(showRest()).toBeNull();
    });

    it("never puts Show the rest where Take over appears, however often it is pressed", () => {
      const view = tall();
      const pressed: HTMLButtonElement[] = [];
      for (let i = 0; i < 10 && showRest() !== null; i += 1) {
        const rest = showRest() as HTMLButtonElement;
        // Its own line, above the answer buttons, at the far end from the first answer button; never in their row.
        expect(rest.parentElement).toBe(hint());
        expect(hint()?.lastElementChild).toBe(rest);
        expect(rest.closest(".actions")).toBeNull();
        expect(hint()?.nextElementSibling).toBe(root.querySelector("[data-part=ask-foot] > .actions"));
        pressed.push(rest);
        rest.click();
        view.follow(PARTS);
      }
      const allow = button("Take over");
      expect(pressed.length).toBeGreaterThan(0);
      for (const rest of pressed) {
        expect(rest).not.toBe(allow);
        expect(rest.isConnected).toBe(false);
      }
      // Take over takes the first slot of the buttons row, which Show the rest never had: the line Show the rest was in
      // is gone, so what is now where it was is not Take over.
      expect(allow.parentElement?.firstElementChild).toBe(allow);
      expect(root.querySelector("[data-part=ask-foot]")?.firstElementChild).toBe(allow.parentElement);
    });

    it("after a jump to the bottom past parts not seen, says to scroll up and scrolls up to them", () => {
      // A question longer than the area, then a jump straight to the bottom: the question's end and the picture's top
      // were never in view, so Allow stays away; they are above, so the hint and the button go up.
      const view = live([...working, takeOver()]);
      load(images()[0], 480, 600);
      const area = scrollArea(1120);
      const parts: Record<string, [number, number]> = { question: [10, 280], picture: [290, 990], screenText: [1000, 1060] };
      area.follow(parts);
      sight.look();
      expect(hint()?.textContent).toContain("Scroll down to see the whole question;");
      area.body.scrollTop = 10_000;
      area.follow(parts);
      expect(area.body.scrollTop).toBe(820);
      expect(view.current().confirm?.seen).toEqual(["screenText"]);
      expect(buttons()).toEqual(["Skip"]);
      expect(hint()?.textContent).toContain("Scroll up to see the whole question; Take over appears once you have.");
      expect(showRest()?.disabled).toBe(false);
      const tops: number[] = [];
      for (let i = 0; i < 10 && showRest() !== null; i += 1) {
        const before = seenIntents().length;
        const rest = showRest() as HTMLButtonElement;
        expect(rest.parentElement).toBe(hint());
        rest.click();
        // Up by one page at most (240 visible - 24 kept), and nothing reported seen by the press itself.
        expect(seenIntents()).toHaveLength(before);
        tops.push(area.body.scrollTop);
        area.follow(parts);
      }
      expect(tops).toEqual([604, 388, 172]);
      expect(view.current().confirm?.seen).toEqual(["screenText", "picture", "question"]);
      expect(buttons()).toEqual(["Take over", "Skip"]);
      expect(showRest()).toBeNull();
    });

    it("cannot be pressed when nothing can scroll towards a part not seen", () => {
      // The text is under the footer and the area cannot scroll: the button can bring nothing into view.
      const view = live([...working, takeOver()]);
      load(images()[0], 480, 600);
      scrollArea(300);
      sight.place({ body: [0, 300], actions: [240, 300], question: [10, 100], picture: [110, 230], screenText: [235, 290] });
      sight.look();
      expect(view.current().confirm?.seen).toEqual(["picture", "question"]);
      expect(hint()).not.toBeNull();
      expect(showRest()?.disabled).toBe(true);
      expect(hint()?.textContent).toContain("Scroll to see the whole question;");
    });

    it("counts nothing seen while the footer covers the whole visible area", () => {
      const view = live([...working, takeOver()]);
      load(images()[0], 480, 600);
      sight.place({ body: [0, 300], actions: [0, 300], ...PARTS });
      sight.look();
      sight.scroll();
      expect(view.current().confirm?.seen).toEqual([]);
      // A footer taller than the area, starting above it, covers it all too.
      sight.place({ actions: [-40, 300] });
      sight.scroll();
      expect(view.current().confirm?.seen).toEqual([]);
      expect(buttons()).toEqual(["Skip"]);
    });

    it("says nothing when the whole question fits and Take over is offered at once", () => {
      live([...working, takeOver()]);
      load(images()[0], 480, 300);
      allInView();
      sight.place({ screenText: [410, 500] });
      sight.scroll();
      expect(buttons()).toEqual(["Take over", "Skip"]);
      expect(hint()).toBeNull();
    });

    it("says nothing for a question without a picture, or one whose picture could not be shown", () => {
      show(state([...working, ask(), { type: "ui/open" }]));
      expect(button("Allow")).toBeDefined();
      expect(hint()).toBeNull();
      live([...working, takeOver()]);
      images()[0]?.dispatchEvent(new Event("error"));
      sight.place({ body: [0, 300], actions: [240, 300] });
      sight.look();
      sight.scroll();
      expect(buttons()).toEqual(["Skip"]);
      expect(hint()).toBeNull();
    });

    it("says nothing while the page cannot be seen, and says it again once it can", () => {
      const view = tall();
      expect(hint()).not.toBeNull();
      sight.setHidden(true);
      view.handle({ type: "ui/tick", at: 5_000 });
      expect(hint()).toBeNull();
      sight.setHidden(false);
      expect(view.current().confirm?.seen).toEqual(["question"]);
      expect(hint()).not.toBeNull();
    });

    it("says nothing on a hidden page even after a look, since Allow is withheld only for being hidden", () => {
      const view = live([...working, takeOver()]);
      load(images()[0], 480, 600);
      sight.setHidden(true);
      sight.place({ body: [0, 300], actions: [240, 300], ...PARTS });
      sight.look();
      sight.scroll();
      expect(view.current().confirm?.seen).toEqual([]);
      expect(hint()).toBeNull();
    });
  });

  describe("an earlier request in the history, while a question is open", () => {
    const LONG = `Open the ledger, ${"find every unpaid invoice from last quarter and mark it, ".repeat(6)}then tell me`;
    const LONG_QUESTION = `${QUESTION}\n${"Only inside the outline. ".repeat(12)}`;
    const followed = (inputs: OverlayInput[]): OverlayInput[] => [
      { type: "ui/open" },
      { type: "ui/submit", task: "t1", text: LONG, at: 0 },
      { type: "done", task: "t1", summary: "Marked 4", steps: 3 },
      { type: "ui/open" },
      { type: "ui/submit", task: "t2", text: "Now click the lit cell", at: 1 },
      // A follow-up stays in the conversation's task.
      { type: "step", task: "t1", n: 1, title: "Watching the window", dry: false },
      ...inputs,
    ];
    const request = (): HTMLElement => root.querySelector("[data-part=turns] .turn-request") as HTMLElement;
    const more = (): HTMLButtonElement | null => root.querySelector<HTMLButtonElement>("[data-part=turn-more]");
    /** jsdom lays nothing out: a folded request is made to report itself cut off, as two lines of a long one are. */
    const cutOff = (node: HTMLElement): void => {
      Object.defineProperty(node, "scrollHeight", { configurable: true, get: () => (node.hasAttribute("data-folded") ? 120 : 40) });
      Object.defineProperty(node, "clientHeight", { configurable: true, get: () => 40 });
    };

    it("is folded to two lines, with Show all to unfold it; the question is never folded", () => {
      const confirm = { type: "confirm", task: "t1", id: "c1", question: LONG_QUESTION, allow: "Take over", preview: PNG } as OverlayInput;
      live(followed([confirm]));
      cutOff(request());
      sight.look();
      expect(request().getAttribute("data-folded")).toBe("true");
      expect(request().textContent).toBe(LONG);
      expect(more()?.textContent).toBe("Show all");
      expect(more()?.getAttribute("aria-expanded")).toBe("false");
      // The question is shown whole, never folded.
      expect(text("[data-part=question]")).toBe(LONG_QUESTION.trim());
      expect(root.querySelector("[data-part=ask] [data-folded]")).toBeNull();
      more()?.click();
      expect(request().hasAttribute("data-folded")).toBe(false);
      expect(more()?.textContent).toBe("Show less");
      expect(more()?.getAttribute("aria-expanded")).toBe("true");
      more()?.click();
      expect(request().getAttribute("data-folded")).toBe("true");
    });

    it("offers no Show all for a request that fits in two lines", () => {
      live(followed([{ type: "confirm", task: "t1", id: "c1", question: QUESTION, allow: "Take over", preview: PNG } as OverlayInput]));
      sight.look();
      expect(request().getAttribute("data-folded")).toBe("true");
      expect(more()).toBeNull();
    });

    it("is not folded while no question is open", () => {
      live(followed([{ type: "ui/open" }]));
      sight.look();
      expect(request().hasAttribute("data-folded")).toBe(false);
      expect(more()).toBeNull();
      expect(request().textContent).toBe(LONG);
    });
  });
});

describe("an area agreement", () => {
  const busy: OverlayInput = { type: "hands", task: "t1", state: "busy", agreement: "a1" };

  it("shows the stop key on a pill with no buttons, which could not be clicked", () => {
    show(state([...started, { type: "step", task: "t1", n: 1, title: "Clicking", dry: false }, busy]));
    expect(text("[data-part=pill] [data-part=title]")).toBe(HANDS_BUSY);
    expect(HANDS_BUSY).toBe("Clicking in the area: press Esc to stop (moving the mouse also stops it)");
    expect(root.querySelectorAll("[data-part=pill] button")).toHaveLength(0);
  });

  it("shows the question, with its buttons, once one comes", () => {
    show(state([...started, busy, { type: "confirm", task: "t1", id: "c1", question: "Send this reply?", allow: "Send" }]));
    expect(text("[data-part=pill] [data-part=title]")).toBe("Send this reply?");
    expect(button("Send")).toBeDefined();
  });

  it("shows a notice when the bar could not be made clickable again", () => {
    const notice = "openSkydive could not be made clickable again: the bar may not take clicks. Restart it if it stays so.";
    show(state([...started, busy, { type: "hands", task: "t1", state: "free", agreement: "a1", notice }]));
    expect(text("[data-part=pill] [data-part=title]")).toBe(notice);
  });

  it("keeps a question's title over that notice, which goes under it", () => {
    const notice = "openSkydive could not be made clickable again: the bar may not take clicks. Restart it if it stays so.";
    show(
      state([
        ...started,
        busy,
        { type: "hands", task: "t1", state: "free", agreement: "a1", notice },
        { type: "confirm", task: "t1", id: "c1", question: "Send this reply?", allow: "Send" },
        { type: "ui/close" },
      ]),
    );
    expect(text("[data-part=pill] [data-part=title]")).toBe("Send this reply?");
    expect(text("[data-part=pill] [data-part=meta]")).toBe(notice);
    expect(button("Send")).toBeDefined();
  });
});

describe("looking again without animation frames", () => {
  it("runs once on a timer when no frame comes, and not again when one does", () => {
    const frames: FrameRequestCallback[] = [];
    vi.useFakeTimers();
    vi.stubGlobal("requestAnimationFrame", (callback: FrameRequestCallback) => {
      frames.push(callback);
      return frames.length;
    });
    try {
      let runs = 0;
      PAGE_SEEING.later(() => (runs += 1));
      vi.advanceTimersByTime(LOOK_AGAIN_MS - 1);
      expect(runs).toBe(0);
      vi.advanceTimersByTime(1);
      expect(runs).toBe(1);
      frames.forEach((frame) => frame(0));
      expect(runs).toBe(1);

      PAGE_SEEING.later(() => (runs += 1));
      frames.at(-1)?.(0);
      expect(runs).toBe(2);
      vi.advanceTimersByTime(LOOK_AGAIN_MS);
      expect(runs).toBe(2);
    } finally {
      vi.unstubAllGlobals();
      vi.useRealTimers();
    }
  });

  /** Makes the page hidden, or visible, as WebKit does when its window is covered or uncovered. */
  const setPageHidden = (hidden: boolean): void => {
    Object.defineProperty(document, "hidden", { value: hidden, configurable: true });
    Object.defineProperty(document, "visibilityState", { value: hidden ? "hidden" : "visible", configurable: true });
    document.dispatchEvent(new Event("visibilitychange"));
  };

  it("does not look on a timer while the page is hidden, and looks once it becomes visible", () => {
    const frames: FrameRequestCallback[] = [];
    vi.useFakeTimers();
    vi.stubGlobal("requestAnimationFrame", (callback: FrameRequestCallback) => {
      frames.push(callback);
      return frames.length;
    });
    try {
      setPageHidden(true);
      expect(PAGE_SEEING.hidden?.()).toBe(true);
      let runs = 0;
      PAGE_SEEING.later(() => (runs += 1));
      vi.advanceTimersByTime(LOOK_AGAIN_MS * 50);
      frames.forEach((frame) => frame(0));
      expect(runs).toBe(0);
      // Still hidden: another visibilitychange changes nothing.
      document.dispatchEvent(new Event("visibilitychange"));
      vi.advanceTimersByTime(LOOK_AGAIN_MS);
      expect(runs).toBe(0);
      setPageHidden(false);
      expect(PAGE_SEEING.hidden?.()).toBe(false);
      vi.advanceTimersByTime(LOOK_AGAIN_MS);
      expect(runs).toBe(1);
      // And only once.
      setPageHidden(true);
      setPageHidden(false);
      vi.advanceTimersByTime(LOOK_AGAIN_MS * 2);
      expect(runs).toBe(1);
    } finally {
      Reflect.deleteProperty(document, "hidden");
      Reflect.deleteProperty(document, "visibilityState");
      vi.unstubAllGlobals();
      vi.useRealTimers();
    }
  });

  it("says when the page can be seen again", () => {
    let shown = 0;
    PAGE_SEEING.onShown?.(() => (shown += 1));
    try {
      setPageHidden(true);
      expect(shown).toBe(0);
      setPageHidden(false);
      expect(shown).toBe(1);
    } finally {
      Reflect.deleteProperty(document, "hidden");
      Reflect.deleteProperty(document, "visibilityState");
    }
  });
});
