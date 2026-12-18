import { beforeEach, describe, expect, it } from "vitest";
import { initialState, reduce, type OverlayInput, type OverlayState } from "../src/core/overlayState";
import { createInkView } from "../src/ui/inkView";

let root: HTMLElement;
let show: (state: OverlayState) => void;

const state = (inputs: OverlayInput[]): OverlayState => inputs.reduce(reduce, initialState());
const started = (mode: "act" | "guide" = "act"): OverlayInput[] => [
  { type: "ui/open" },
  { type: "ui/setMode", mode },
  { type: "ui/submit", task: "t1", text: "Export this report", at: 0 },
];
const mark: OverlayInput = {
  type: "guide", task: "t1", n: 1, total: 1, title: "Click Export", shape: "circle", x: 1088, y: 295, w: 116, h: 56, label: "1 · Click here",
};

beforeEach(() => {
  document.body.innerHTML = '<div id="ink"></div>';
  root = document.getElementById("ink") as HTMLElement;
  show = createInkView(root);
});

describe("guide ink", () => {
  it("draws the mark at the pointer's place with its label", () => {
    show(state([...started("guide"), mark]));
    const ink = root.querySelector("[data-part=ink]") as HTMLElement;
    expect([ink.style.left, ink.style.top, ink.style.width, ink.style.height]).toEqual(["1088px", "295px", "116px", "56px"]);
    expect(root.querySelector("[data-part=ink-label]")?.textContent).toBe("1 · Click here");
  });

  it("puts the label under the mark when there is room", () => {
    show(state([...started("guide"), mark]));
    const label = root.querySelector("[data-part=ink-label]") as HTMLElement;
    expect([label.style.top, label.style.bottom]).toEqual(["417px", ""]);
  });

  it("puts the label above a mark near the bottom of the screen, such as the Dock", () => {
    const low = { ...mark, y: window.innerHeight - 70, h: 64 };
    show(state([...started("guide"), low]));
    const label = root.querySelector("[data-part=ink-label]") as HTMLElement;
    expect([label.style.top, label.style.bottom]).toEqual(["", "136px"]);
  });

  it("points an arrow up at the mark from below it", () => {
    show(state([...started("guide"), mark]));
    const arrow = root.querySelector("[data-part=ink-arrow]") as HTMLElement;
    expect(arrow.dataset["side"]).toBe("below");
    expect([arrow.style.left, arrow.style.top, arrow.style.bottom]).toEqual(["1128px", "357px", ""]);
    expect([arrow.style.width, arrow.style.height]).toEqual(["36px", "56px"]);
  });

  it("points the arrow down from above a mark near the bottom of the screen", () => {
    const low = { ...mark, y: window.innerHeight - 70, h: 64 };
    show(state([...started("guide"), low]));
    const arrow = root.querySelector("[data-part=ink-arrow]") as HTMLElement;
    expect(arrow.dataset["side"]).toBe("above");
    expect([arrow.style.top, arrow.style.bottom]).toEqual(["", "76px"]);
  });

  it("puts the arrow below only when the arrow and a label both fit under the mark", () => {
    const side = (y: number): string | undefined => {
      show(state([...started("guide"), { ...mark, y } as OverlayInput]));
      return (root.querySelector("[data-part=ink-arrow]") as HTMLElement).dataset["side"];
    };
    const lastBelow = window.innerHeight - 6 - 56 - 4 - 48 - mark.h;
    expect([side(lastBelow), side(lastBelow + 1)]).toEqual(["below", "above"]);
  });

  it("has a spotlight that leaves only the mark undimmed", () => {
    show(state([...started("guide"), mark]));
    const spot = root.querySelector("[data-part=ink-spot]") as HTMLElement;
    expect([spot.style.left, spot.style.top, spot.style.width, spot.style.height]).toEqual(["1088px", "295px", "116px", "56px"]);
    expect(spot.dataset["shape"]).toBe("circle");
  });

  it("keeps the marks of a step on screen as they are, so the spotlight's wait does not start over", () => {
    // The ink window gets each state as JSON, a new object every second while the guide's clock ticks.
    const viaEvent = (s: OverlayState): OverlayState => JSON.parse(JSON.stringify(s)) as OverlayState;
    const shown = state([...started("guide"), mark]);
    show(viaEvent(shown));
    const ink = root.querySelector("[data-part=ink]");
    show(viaEvent(reduce(shown, { type: "ui/tick", at: 1000 })));
    expect(root.querySelector("[data-part=ink]")).toBe(ink);
  });

  it("draws the next step's marks afresh", () => {
    show(state([...started("guide"), mark]));
    const ink = root.querySelector("[data-part=ink]");
    show(state([...started("guide"), { ...mark, n: 2, x: 400 } as OverlayInput]));
    expect(root.querySelector("[data-part=ink]")).not.toBe(ink);
    expect((root.querySelector("[data-part=ink]") as HTMLElement).style.left).toBe("400px");
  });

  it("is removed when the guide ends", () => {
    show(state([...started("guide"), mark]));
    show(state([...started("guide"), mark, { type: "ui/guideNext" }]));
    expect(root.querySelector("[data-part=ink]")).toBeNull();
  });

  it("draws nothing on screen for a step that has no place", () => {
    show(state([...started("guide"), { ...mark, shape: "none", x: 0, y: 0, w: 0, h: 0 } as OverlayInput]));
    expect(root.querySelector("[data-part=ink]")).toBeNull();
  });

  it("shows a label as text, never as markup", () => {
    show(state([...started("guide"), { ...mark, label: "<b>x</b>" } as OverlayInput]));
    expect(root.querySelector("b")).toBeNull();
  });
});
