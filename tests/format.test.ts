import { describe, expect, it } from "vitest";
import { elapsed, historyMeta, stepMeta } from "../src/core/format";

describe("elapsed", () => {
  it.each([
    [0, "0:00"],
    [7_000, "0:07"],
    [7_999, "0:07"],
    [65_000, "1:05"],
    [3_600_000, "60:00"],
  ])("formats %i ms as %s", (ms, text) => {
    expect(elapsed(ms)).toBe(text);
  });

  it("treats a negative duration as zero", () => {
    expect(elapsed(-5)).toBe("0:00");
  });
});

describe("stepMeta", () => {
  it("joins the step number and the elapsed time", () => {
    expect(stepMeta(2, 3_000)).toBe("step 2 · 0:03");
  });
});

describe("historyMeta", () => {
  it.each([
    [4, 12_000, "4 steps · 12s"],
    [1, 3_000, "1 step · 3s"],
    [0, 0, "0 steps · 0s"],
    [7, 65_000, "7 steps · 1m 5s"],
    [2, 3_660_000, "2 steps · 1h 1m"],
    [4, undefined, "4 steps"],
    [1, null, "1 step"],
  ])("shows %i steps and %s ms as %s", (steps, durationMs, text) => {
    expect(historyMeta(steps, durationMs)).toBe(text);
  });
});
