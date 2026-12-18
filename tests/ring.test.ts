import { describe, expect, it } from "vitest";
import { initialState, reduce, type OverlayInput, type OverlayState } from "../src/core/overlayState";
import { marksFor, ringFor } from "../src/core/ring";

const state = (inputs: OverlayInput[]): OverlayState => inputs.reduce(reduce, initialState());
const started = (mode: "act" | "guide" = "act"): OverlayInput[] => [
  { type: "ui/open" },
  { type: "ui/setMode", mode },
  { type: "ui/submit", task: "t1", text: "Export this report", at: 0 },
];
const step = (dry: boolean): OverlayInput => ({ type: "step", task: "t1", n: 1, title: "Clicking Export", dry });
const mark: OverlayInput = {
  type: "guide", task: "t1", n: 1, total: 1, title: "Click Export", shape: "circle", x: 1088, y: 295, w: 116, h: 56, label: "1 · Click here",
};

describe("the ring around the screen", () => {
  it("is absent while idle", () => {
    expect(ringFor(initialState())).toBe("none");
  });

  it("is blue while the agent acts", () => {
    expect(ringFor(state([...started(), step(false)]))).toBe("blue");
  });

  it("is blue from the moment the task is sent, before the first step", () => {
    expect(ringFor(state(started()))).toBe("blue");
  });

  it("is absent while a guide is being worked out, since you will do the clicking", () => {
    expect(ringFor(state(started("guide")))).toBe("none");
  });

  it("stays blue while the agent thinks between steps", () => {
    expect(ringFor(state([...started(), step(false), { type: "thinking", task: "t1" }]))).toBe("blue");
  });

  it("is paler for a dry run, because nothing is being clicked", () => {
    expect(ringFor(state([...started(), step(true)]))).toBe("dry");
  });

  it("is amber when it is your move", () => {
    expect(ringFor(state([...started(), step(false), { type: "paused", task: "t1", reason: "r", resumable: true }]))).toBe("amber");
  });

  it("is absent in guide mode", () => {
    expect(ringFor(state([...started("guide"), mark]))).toBe("none");
  });
});

describe("the full-screen ink", () => {
  it("is down while the agent acts, so nothing covers the whole screen then", () => {
    expect(marksFor(state([...started(), step(false)]))).toEqual({ ring: "blue", ink: false });
  });

  it("is up while a guide shows a mark", () => {
    expect(marksFor(state([...started("guide"), mark]))).toEqual({ ring: "none", ink: true });
  });

  it("is down while idle", () => {
    expect(marksFor(initialState())).toEqual({ ring: "none", ink: false });
  });

  it("is down for a guide step with no mark to draw", () => {
    expect(marksFor(state([...started("guide"), { ...mark, shape: "none" } as OverlayInput])).ink).toBe(false);
  });
});
