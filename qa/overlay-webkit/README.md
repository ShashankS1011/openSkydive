# Overlay in WebKit: when a picture question offers Allow

Checks, in Apple's WebKit (the engine Tauri uses on macOS), that a picture question's Allow button appears
only once the picture, the question and the screen-text block have each been inside the panel body's visible
area (above the question's buttons, which stay pinned at its bottom), and that collapsing to the pill drops it.

It runs the product's own view, controller, reducer and bridge-line parser (`page/harness.ts` wires them as
`src/main.ts` does in a browser, with a transport the driver feeds). `main.swift` loads the built page in a
`WKWebView` that is never on screen: its `NSWindow` is never ordered front (`--no-window`: no window at all),
and the process runs with activation policy `.prohibited`, so it takes no focus, keyboard or mouse. The page
is served from memory under `qa://app/`; no server runs.

```sh
npm ci                                   # once
qa/overlay-webkit/run.sh                 # builds page + driver into dist/qa-overlay-webkit-run, runs, exit 0 = all pass
qa/overlay-webkit/run.sh /tmp/out --no-window
```

What it does: sets `--body-max` (the panel body's max height, which the app itself sets at start-up) to make
the content fit or overflow, sends `confirm` lines with a 360x220 PNG, 2 or 8 lines of `screen_text` and a
`target`, scrolls the panel body with `scrollTop`, collapses with the `close` intent, expands with the
toggle shortcut's route, and tries Cmd+Enter through the shortcut router. After each step it prints whether
Allow is drawn, the reducer's `picture`/`seen`, the parts' rectangles and frame/scroll/resize counts.

Steps: 0a-0b a hidden page, then the same page made visible; 1 fits; 2a-2c taller than the panel (top, picture
in view with the text under the buttons, end); 2d-2g jump straight to the bottom past the picture, then
wheel-sized steps back up; 3a-3d collapse with Cmd+Enter and a direct allow, expand, scroll through again;
3e-3g collapse and expand when it all fits; 4a-4b taller than the panel, answered with "Show the rest" only:
the scroll hint is shown while Allow is withheld, each press scrolls a page, and once Allow comes no rectangle
Show the rest had overlaps Allow's and what is drawn at the last one's centre is not Allow; 5a-5b a jump
straight to the bottom past the picture: the hint says to scroll up, and each press of Show the rest scrolls up
until Allow comes, with the same checks. Every step also fails if the scroll hint is shown together with Allow.

An offscreen page is hidden (`document.visibilityState` is `hidden`, as for a minimised or covered window or one
on another Space), and a hidden page sees nothing: the view counts no part as seen and does not look on its
timer until a `visibilitychange` says the page is visible. Step 0a checks that with the page as WebKit has it:
Allow stays away however long it waits. From 0b on, `page/harness.ts` makes `document.hidden` and
`document.visibilityState` say the page is visible and sends `visibilitychange`, as a window brought on screen
does, so the layout rules can be checked offscreen. A hidden WebKit page also runs no `requestAnimationFrame`
callbacks (`counts.raf` stays 0) while scroll events and `ResizeObserver` still arrive; the view's look after
the picture is drawn falls back to a timer (`LOOK_AGAIN_MS`) when no frame comes, so the fits steps (1b, 3e,
3g) are judged directly. `takeSnapshot` of a hidden page returns the page as first painted (background only),
so the PNGs in `shots/` show no panel; the printed rectangles are the evidence of what was in view.

Known limits of what the view can tell: only a hidden page and the panel's own scroll area count. A page that
is visible but drawn at opacity 0, or a window partly off the screen or partly covered by another window, is
not detected: parts there count as seen.

Not covered: the real Tauri window (its chrome, always-on-top, `place_bar` sizing), the real bridge,
real wheel or trackpad input, and a visible window's frame timing.
