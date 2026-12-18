import type { OverlayState } from "../core/overlayState";
import { marksFor, type Marks } from "../core/ring";
import { windowEffects, type EffectOptions, type WindowEffect } from "../core/windowEffects";

export interface Invoker {
  invoke(command: string, args?: Record<string, unknown>): Promise<unknown>;
}

function call(shell: Invoker, effect: WindowEffect): void {
  switch (effect.type) {
    case "show":
      void shell.invoke("show_bar");
      return;
    case "hide":
      void shell.invoke("hide_bar");
      return;
    case "takeFocus":
      void shell.invoke("take_focus");
      return;
    case "returnFocus":
      void shell.invoke("return_focus");
      return;
    case "escape":
      void shell.invoke("set_escape", { on: effect.on });
      return;
    case "record":
      void shell.invoke("record_history", { entry: effect.entry });
      return;
  }
}

/**
 * The state as the other windows (the screen ink, the mascot) get it: without a question's picture or the text
 * read from the person's window, which only the bar shows.
 */
export function forwardedState(state: OverlayState): OverlayState {
  if (state.confirm === null) return state;
  return { ...state, confirm: { ...state.confirm, preview: null, screenText: [] } };
}

const sameMarks = (a: Marks | null, b: Marks): boolean => a !== null && a.ring === b.ring && a.ink === b.ink;

/** Keeps the desktop shell in step with the overlay: windows, focus, Esc, history, the edge ring and the ink. */
export function createShellSync(shell: Invoker, options: () => EffectOptions = () => ({})): (state: OverlayState) => void {
  let previous: OverlayState | null = null;
  let marks: Marks | null = null;
  return (state) => {
    void shell.invoke("forward_state", { state: forwardedState(state) });
    const next = marksFor(state);
    // Only on a change: the shell then shows, hides or recolours native windows.
    if (!sameMarks(marks, next)) void shell.invoke("set_marks", { marks: next });
    marks = next;
    if (previous !== null) for (const effect of windowEffects(previous, state, options())) call(shell, effect);
    previous = state;
  };
}
