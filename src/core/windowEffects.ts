import type { OverlayState, Phase } from "./overlayState";
import { isRunning } from "./overlayState";
import type { Mode } from "./protocol";

export interface HistoryRecord {
  request: string;
  mode: Mode;
  outcome: "done" | "failed" | "stopped";
  summary: string;
  steps: number;
  durationMs: number;
}

/** What the desktop shell must do because the overlay changed. */
export type WindowEffect =
  | { type: "show" }
  | { type: "hide" }
  | { type: "takeFocus" }
  | { type: "returnFocus" }
  | { type: "escape"; on: boolean }
  | { type: "record"; entry: HistoryRecord };

function outcomeOf(prev: OverlayState, next: OverlayState): HistoryRecord["outcome"] | null {
  if (!isRunning(prev.phase)) return null;
  if (next.phase === "done" || next.phase === "failed") return next.phase;
  if (next.phase === "idle") return "stopped";
  return null;
}

function record(prev: OverlayState, next: OverlayState): WindowEffect[] {
  const outcome = outcomeOf(prev, next);
  if (outcome === null) return [];
  const summary = outcome === "stopped" ? "" : next.message;
  // The running state holds the elapsed time: stopping a task forgets it in the next state.
  const entry = { request: prev.request, mode: prev.mode, outcome, summary, steps: prev.steps.length, durationMs: Math.max(0, Math.round(prev.elapsedMs)) };
  return [{ type: "record", entry }];
}

export interface EffectOptions {
  /** Mascot style: the bee shows the work, so the bar steps aside while the agent thinks or acts. */
  quiet?: boolean;
}

/** Phases where the bar may hold the keyboard; leaving them for the agent's work hands it back. */
const YOUR_MOVE: readonly Phase[] = ["prompt", "paused", "confirm"];

const QUIET_PHASES: readonly Phase[] = ["thinking", "working"];

/** True while the bar holds the keyboard: the prompt, or a panel the person opened. */
const holdsKeyboard = (state: OverlayState): boolean => state.phase !== "idle" && state.focused;

/** A panel the person opened stays on screen, whatever the style. */
const isQuiet = (state: OverlayState): boolean => QUIET_PHASES.includes(state.phase) && state.view === "pill";

function quietEffects(prev: OverlayState, next: OverlayState): WindowEffect[] {
  const wasQuiet = isQuiet(prev);
  const quiet = isQuiet(next);
  if (quiet && !wasQuiet) return [{ type: "hide" }];
  if (wasQuiet && !quiet && next.phase !== "idle") return [{ type: "show" }];
  return [];
}

/** The shell's side of a state change. Pure, so the rules can be tested without windows. */
export function windowEffects(prev: OverlayState, next: OverlayState, options: EffectOptions = {}): WindowEffect[] {
  if (prev === next) return [];
  const effects: WindowEffect[] = [];
  const wasRunning = isRunning(prev.phase);
  const running = isRunning(next.phase);
  if (prev.phase === "idle" && next.phase !== "idle") effects.push({ type: "show" });
  if (holdsKeyboard(next) && !holdsKeyboard(prev)) effects.push({ type: "takeFocus" });
  const handedBack = YOUR_MOVE.includes(prev.phase) && running && !YOUR_MOVE.includes(next.phase);
  const letGo = holdsKeyboard(prev) && !holdsKeyboard(next) && next.phase !== "idle";
  if (handedBack || letGo) effects.push({ type: "returnFocus" });
  if (running !== wasRunning) effects.push({ type: "escape", on: running });
  effects.push(...record(prev, next));
  if (options.quiet === true) effects.push(...quietEffects(prev, next));
  if (next.phase === "idle" && prev.phase !== "idle") effects.push({ type: "hide" }, { type: "returnFocus" });
  return effects;
}
