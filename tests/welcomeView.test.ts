// @vitest-environment jsdom
import { beforeEach, describe, expect, it } from "vitest";
import { createWelcomeView, STALE_MS, type Permissions, type WelcomeApi } from "../src/welcome/welcomeView";
import type { KeyStatus } from "../src/settings/api";

const NONE: Permissions = { accessibility: false, screen: false };
const ALL: Permissions = { accessibility: true, screen: true };

class FakeApi implements WelcomeApi {
  granted: Permissions = { ...NONE };
  key: KeyStatus = { variable: "OPENROUTER_API_KEY", found: false };
  guides = 0;
  stored: [string, string][] = [];
  closed = false;
  failCheck = false;
  platform = (): "mac" | "windows" => "mac";
  permissions = async (): Promise<Permissions> => {
    if (this.failCheck) throw new Error("Couldn't check permissions: run scripts/start.sh once to set up the agent.");
    return { ...this.granted };
  };
  openGuide = async (): Promise<void> => void this.guides++;
  resets: string[] = [];
  failReset = false;
  resetPermission = async (permission: "accessibility" | "screen"): Promise<void> => {
    if (this.failReset) throw new Error("tccutil: Failed to reset Accessibility approval status");
    this.resets.push(permission);
  };
  keyStatus = async (): Promise<KeyStatus> => ({ ...this.key });
  storeKey = async (variable: string, key: string): Promise<void> => {
    this.stored.push([variable, key]);
    this.key = { ...this.key, found: true };
  };
  demoUsed = 0;
  useDemo = async (): Promise<void> => {
    this.demoUsed += 1;
    this.key = { variable: null, found: true, demo: true };
  };
  openShortcut = async (): Promise<string> => "Alt+Space";
  close = (): void => void (this.closed = true);
}

/** A clock the test moves by hand. */
class FakeTimer {
  private tasks: { at: number; every: number | null; fn: () => void; live: boolean }[] = [];
  now = 0;
  every = (ms: number, fn: () => void): (() => void) => {
    const task = { at: this.now + ms, every: ms, fn, live: true };
    this.tasks.push(task);
    return () => void (task.live = false);
  };
  after = (ms: number, fn: () => void): void => void this.tasks.push({ at: this.now + ms, every: null, fn, live: true });
  async advance(ms: number): Promise<void> {
    const end = this.now + ms;
    for (;;) {
      const due = this.tasks.filter((t) => t.live && t.at <= end).sort((a, b) => a.at - b.at)[0];
      if (due === undefined) break;
      this.now = due.at;
      if (due.every === null) due.live = false;
      else due.at += due.every;
      due.fn();
      await flush();
    }
    this.now = end;
  }
}

const flush = async (): Promise<void> => {
  for (let i = 0; i < 5; i++) await Promise.resolve();
};

let root: HTMLElement;
let api: FakeApi;
let timer: FakeTimer;

beforeEach(() => {
  document.body.innerHTML = "";
  root = document.createElement("div");
  document.body.append(root);
  api = new FakeApi();
  timer = new FakeTimer();
});

const start = async (): Promise<void> => {
  await createWelcomeView(root, api, timer);
  await flush();
};
const title = (): string => root.querySelector("h1")?.textContent ?? "";
const button = (label: string): HTMLButtonElement => {
  const found = [...root.querySelectorAll("button")].find((b) => b.textContent === label);
  if (found === undefined) throw new Error(`no button ${label} in: ${root.textContent}`);
  return found;
};
const click = async (label: string): Promise<void> => {
  button(label).click();
  await flush();
};

describe("welcome", () => {
  it("asks for Accessibility first, then Screen Recording, then the key", async () => {
    await start();
    expect(title()).toBe("Let openSkydive use your apps");
    expect(root.textContent).toContain("Step 1 of 4");
    await click("Not now");
    expect(title()).toBe("Let openSkydive see your screen");
    await click("Not now");
    expect(title()).toBe("Paste your OpenRouter key");
  });

  it("names the helper to turn on, since that is what System Settings lists", async () => {
    await start();
    expect(root.textContent).toContain("Jiuwen CUA");
  });

  it("opens System Settings with the guide", async () => {
    await start();
    await click("Open System Settings");
    expect(api.guides).toBe(1);
  });

  it("moves on by itself once the permission is turned on", async () => {
    await start();
    expect(root.textContent).toContain("Waiting for Accessibility");
    api.granted.accessibility = true;
    await timer.advance(1000);
    expect(root.textContent).toContain("Done");
    await timer.advance(600);
    expect(title()).toBe("Let openSkydive see your screen");
  });

  it("offers a reset when the permission still does not arrive", async () => {
    await start();
    expect(root.textContent).not.toContain("Reset and ask again");
    await timer.advance(STALE_MS);
    expect(root.textContent).toContain("another copy of Jiuwen CUA");
    button("Reset and ask again");
  });

  it("does not offer a reset once the permission arrives", async () => {
    await start();
    api.granted.accessibility = true;
    await timer.advance(1000);
    await timer.advance(STALE_MS);
    expect(title()).toBe("Let openSkydive see your screen");
    expect(root.textContent).not.toContain("Reset and ask again");
  });

  it("resets the permission of its own page and opens System Settings again", async () => {
    await start();
    await timer.advance(STALE_MS);
    await click("Reset and ask again");
    expect(api.resets).toEqual(["accessibility"]);
    expect(api.guides).toBe(1);
    expect(root.textContent).toContain("Drag Jiuwen CUA from the guide into the list, then turn it on");
    expect(root.textContent).toContain("Waiting for Accessibility");
  });

  it("does not offer a reset on a page whose permission arrived as the wait ran out", async () => {
    await start();
    await timer.advance(STALE_MS - 1000);
    api.granted.accessibility = true;
    await timer.advance(1000);
    expect(root.textContent).toContain("Done");
    expect(root.textContent).not.toContain("Reset and ask again");
  });

  it("resets Screen Recording on its page", async () => {
    api.granted = { accessibility: true, screen: false };
    await start();
    await timer.advance(STALE_MS);
    await click("Reset and ask again");
    expect(api.resets).toEqual(["screen"]);
  });

  it("disables the reset button while the reset runs", async () => {
    let finish: () => void = () => {};
    api.resetPermission = () => new Promise<void>((resolve) => (finish = resolve));
    await start();
    await timer.advance(STALE_MS);
    await click("Reset and ask again");
    expect(button("Reset and ask again").disabled).toBe(true);
    finish();
    await flush();
    expect(button("Reset and ask again").disabled).toBe(false);
  });

  it("says why when the reset fails", async () => {
    api.failReset = true;
    await start();
    await timer.advance(STALE_MS);
    await click("Reset and ask again");
    expect(root.querySelector("[role=alert]")?.textContent).toContain("Failed to reset Accessibility");
    expect(api.guides).toBe(0);
  });

  it("still moves on after a reset once the permission is turned on", async () => {
    await start();
    await timer.advance(STALE_MS);
    await click("Reset and ask again");
    api.granted.accessibility = true;
    await timer.advance(1000);
    await timer.advance(600);
    expect(title()).toBe("Let openSkydive see your screen");
  });

  it("stops checking once it has left the permission pages", async () => {
    api.granted = { ...ALL };
    api.key.found = true;
    let checks = 0;
    const permissions = api.permissions;
    api.permissions = async () => (checks++, permissions());
    await start();
    const before = checks;
    await timer.advance(5000);
    expect(checks).toBe(before);
  });

  it("skips what is already in place", async () => {
    api.granted = { accessibility: true, screen: false };
    await start();
    expect(title()).toBe("Let openSkydive see your screen");
    expect(root.textContent).toContain("Step 1 of 3");
  });

  it("skips the key when one is already found, for example in the shell", async () => {
    api.granted = { ...ALL };
    api.key.found = true;
    await start();
    expect(title()).toBe("You're set");
  });

  it("saves a pasted key to the keychain and moves on", async () => {
    api.granted = { ...ALL };
    await start();
    const field = root.querySelector<HTMLInputElement>("input[type=password]");
    expect(field).not.toBeNull();
    field!.value = "  sk-or-test  ";
    field!.dispatchEvent(new Event("input"));
    await click("Save key");
    expect(api.stored).toEqual([["OPENROUTER_API_KEY", "sk-or-test"]]);
    expect(title()).toBe("You're set");
  });

  it("does not save an empty key", async () => {
    api.granted = { ...ALL };
    await start();
    expect(button("Save key").disabled).toBe(true);
  });

  it("says where to get a key", async () => {
    api.granted = { ...ALL };
    await start();
    expect(root.textContent).toContain("openrouter.ai/keys");
  });

  it("shows the shortcut that opens the bar, and closes on Start", async () => {
    api.granted = { ...ALL };
    api.key.found = true;
    await start();
    expect(root.textContent).toContain("⌥Space");
    await click("Start");
    expect(api.closed).toBe(true);
  });

  it("says what is still missing when a step was skipped", async () => {
    api.granted = { accessibility: true, screen: false };
    api.key.found = true;
    await start();
    await click("Not now");
    expect(title()).toBe("Almost set");
    expect(root.textContent).toContain("Screen Recording");
    expect(root.textContent).toContain("Permissions and key");
  });

  it("explains when the agent is not set up yet", async () => {
    api.failCheck = true;
    await start();
    expect(root.textContent).toContain("scripts/start.sh");
  });

  it("offers Demo on the key page and needs no permissions or key after picking it", async () => {
    await start();
    await click("Not now");
    await click("Not now");
    expect(title()).toBe("Paste your OpenRouter key");
    expect(root.textContent).toContain("No model runs");
    expect(root.textContent).toContain("nothing is clicked");
    await click("Use Demo instead");
    expect(api.demoUsed).toBe(1);
    expect(title()).toBe("You're set");
    expect(root.textContent).toContain("Demo");
    expect(root.textContent).not.toContain("can't act");
  });

  it("skips permissions and the key when Demo is already chosen", async () => {
    api.key = { variable: null, found: true, demo: true };
    await start();
    expect(title()).toBe("You're set");
    expect(root.textContent).toContain("Demo");
  });

  it("asks only for the key on Windows", async () => {
    api.platform = () => "windows";
    api.granted = { ...ALL };
    await start();
    expect(title()).toBe("Paste your OpenRouter key");
    expect(root.textContent).toContain("Step 1 of 2");
  });
});
