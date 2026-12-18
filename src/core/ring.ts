import type { GuideMark, OverlayState, Phase } from "./overlayState";

/** What the edge of the screen shows: the shell draws it with four thin windows (src-tauri/src/ring.rs). */
export type Ring = "blue" | "dry" | "amber" | "none";

/** What the overlay wants on screen besides the bar. */
export interface Marks {
  ring: Ring;
  /** Whether the full-screen ink is needed. Only a guide mark needs it, so it is down while the agent acts. */
  ink: boolean;
}

const AMBER: readonly Phase[] = ["paused", "confirm", "undone"];

export function ringFor(state: OverlayState): Ring {
  if (AMBER.includes(state.phase)) return "amber";
  const acting =
    state.phase === "working" ||
    // While it works out the next step too, from the moment the task is sent; a guide leaves the clicking to you.
    (state.phase === "thinking" && state.mode !== "guide");
  if (!acting) return "none";
  // A dry run touches nothing: a paler edge.
  return state.step?.dry === true ? "dry" : "blue";
}

export function shownGuide(state: OverlayState): GuideMark | null {
  return state.phase === "guiding" && state.guide !== null && state.guide.shape !== "none" ? state.guide : null;
}

export function marksFor(state: OverlayState): Marks {
  return { ring: ringFor(state), ink: shownGuide(state) !== null };
}
