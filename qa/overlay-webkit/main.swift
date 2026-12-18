// Drives the overlay's panel in an offscreen WKWebView (the engine Tauri uses on macOS) and checks when a picture
// question's Allow button appears. No window is ever ordered on screen, and the program never becomes active:
// it runs with activation policy .prohibited, so it takes no focus, no keyboard and no mouse.
//
// Usage: overlay-webkit <built page dir> <snapshot dir> [--window | --no-window]
import AppKit
import WebKit

setvbuf(stdout, nil, _IOLBF, 0)

let args = CommandLine.arguments
guard args.count >= 3 else {
    FileHandle.standardError.write("usage: overlay-webkit <page dir> <snapshot dir> [--window|--no-window]\n".data(using: .utf8)!)
    exit(2)
}
let pageDir = URL(fileURLWithPath: args[1], isDirectory: true)
let shotDir = URL(fileURLWithPath: args[2], isDirectory: true)
let useWindow = !args.contains("--no-window")
try? FileManager.default.createDirectory(at: shotDir, withIntermediateDirectories: true)

/// Serves the built page from disk under qa://app/, so no server runs and the page has one origin.
final class PageScheme: NSObject, WKURLSchemeHandler {
    let dir: URL
    init(dir: URL) { self.dir = dir }
    func webView(_ webView: WKWebView, start task: WKURLSchemeTask) {
        let path = task.request.url?.path ?? "/"
        let file = dir.appendingPathComponent(path == "/" ? "index.html" : String(path.dropFirst()))
        guard file.standardizedFileURL.path.hasPrefix(dir.standardizedFileURL.path),
              let data = try? Data(contentsOf: file) else {
            task.didFailWithError(NSError(domain: "qa", code: 404))
            return
        }
        let mime = ["html": "text/html", "js": "text/javascript", "css": "text/css", "png": "image/png"][file.pathExtension] ?? "application/octet-stream"
        task.didReceive(HTTPURLResponse(url: task.request.url!, statusCode: 200, httpVersion: "HTTP/1.1",
                                        headerFields: ["Content-Type": mime, "Content-Length": "\(data.count)"])!)
        task.didReceive(data)
        task.didFinish()
    }
    func webView(_ webView: WKWebView, stop task: WKURLSchemeTask) {}
}

final class Loaded: NSObject, WKNavigationDelegate {
    var done: CheckedContinuation<Void, Never>?
    func webView(_ webView: WKWebView, didFinish navigation: WKNavigation!) { done?.resume(); done = nil }
    func webView(_ webView: WKWebView, didFail navigation: WKNavigation!, withError error: Error) {
        print("navigation failed: \(error)"); exit(1)
    }
    func webView(_ webView: WKWebView, didFailProvisionalNavigation navigation: WKNavigation!, withError error: Error) {
        print("navigation failed: \(error)"); exit(1)
    }
}

let app = NSApplication.shared
app.setActivationPolicy(.prohibited)

// The panel is 680 CSS px wide and the page a little wider, so every button is inside it (elementFromPoint finds
// it); the page is tall enough that only the panel body's own max-height limits it.
let size = NSRect(x: 0, y: 0, width: 720, height: 900)
let config = WKWebViewConfiguration()
config.setURLSchemeHandler(PageScheme(dir: pageDir), forURLScheme: "qa")
let web = WKWebView(frame: size, configuration: config)
let loaded = Loaded()
web.navigationDelegate = loaded
var window: NSWindow? = nil
if useWindow {
    // Never ordered front: not on screen, not key, not main.
    let w = NSWindow(contentRect: size, styleMask: [.borderless], backing: .buffered, defer: false)
    w.isReleasedWhenClosed = false
    w.contentView = web
    window = w
}

@MainActor func js(_ body: String) async -> Any? {
    do {
        return try await web.callAsyncJavaScript(body, arguments: [:], in: nil, contentWorld: .page)
    } catch {
        print("JS error: \(error)")
        return nil
    }
}

@MainActor func json(_ body: String) async -> String {
    (await js("return JSON.stringify(await (async () => { \(body) })());") as? String) ?? "null"
}

@MainActor func snapshot(_ name: String) async -> String {
    let file = shotDir.appendingPathComponent("\(name).png")
    let image: NSImage? = await withCheckedContinuation { cont in
        web.takeSnapshot(with: nil) { image, error in
            if let error { print("snapshot \(name) failed: \(error)") }
            cont.resume(returning: image)
        }
    }
    guard let image, let tiff = image.tiffRepresentation, let rep = NSBitmapImageRep(data: tiff),
          let png = rep.representation(using: .png, properties: [:]) else { return "(no snapshot)" }
    try? png.write(to: file)
    return file.path
}

var failures = 0
/// `expectAllow` nil: only recorded, not judged (a result that depends on timing offscreen).
@MainActor func check(_ step: String, expectAllow: Bool?, note: String = "") async {
    let buttons = await json("return qa.buttons()")
    let state = await json("return qa.state()")
    let rects = await json("return qa.rects()")
    let counts = await json("return window.qaCounts")
    let hint = await json("return qa.hint()")
    let hasAllow = buttons.contains("\"label\":\"Allow\"")
    // The scroll hint is never shown together with Allow.
    let hintWithAllow = hasAllow && hint.contains("\"shown\":true")
    let ok = expectAllow.map { hasAllow == $0 && !hintWithAllow }
    if ok == false { failures += 1 }
    let shot = await snapshot(step)
    let verdict = ok.map { $0 ? "PASS" : "FAIL" } ?? "INFO"
    let expected = expectAllow.map { $0 ? "shown" : "absent" } ?? "either, see note"
    print("[\(verdict)] \(step): Allow \(hasAllow ? "shown" : "absent") (expected \(expected)) \(note)")
    print("    buttons=\(buttons)")
    print("    state=\(state)")
    print("    rects=\(rects)")
    print("    counts=\(counts)")
    print("    hint=\(hint)")
    print("    snapshot=\(shot)")
}

/// A step where the whole question fits, so nothing scrolls after the picture is drawn: the view's own look comes on
/// the next animation frame or, when no frame comes (a hidden WebKit page runs none), on its timer.
@MainActor func fitsCheck(_ step: String) async {
    await check(step, expectAllow: true)
}

/// Waits real time; the page's own timers, frames and observers run meanwhile (or do not: counts tell).
@MainActor func settle(_ ms: Int = 400) async { _ = await js("await new Promise(r => setTimeout(r, \(ms))); return 0;") }

/// Scrolls the panel body by setting scrollTop, as a wheel would end up; `to` is "max" or a JS number expression.
@MainActor func scroll(_ to: String) async {
    _ = await js("const b = qa.scroller(); b.scrollTop = (\(to)) === 'max' ? b.scrollHeight : (\(to)); return b.scrollTop;")
    await settle()
}

/// Scrolls the panel body in wheel-sized steps of 40 px towards `to` ("max", or a JS number expression).
@MainActor func scrollStepwise(_ to: String) async {
    let target = (await js("const b = qa.scroller(); return (\(to)) === 'max' ? b.scrollHeight - b.clientHeight : (\(to));") as? Double) ?? 0
    while true {
        let now = (await js("return qa.scroller().scrollTop;") as? Double) ?? 0
        if abs(now - target) < 1 { break }
        let next = now < target ? min(target, now + 40) : max(target, now - 40)
        let moved = (await js("const b = qa.scroller(); b.scrollTop = \(next); return b.scrollTop;") as? Double) ?? now
        await settle(120)
        // The end can move up meanwhile (the scroll hint goes once Allow comes): stop where it cannot go further.
        if abs(moved - now) < 1 { break }
    }
    await settle()
}

let picture = """
const c = document.createElement('canvas'); c.width = 360; c.height = 220;
const g = c.getContext('2d'); g.fillStyle = '#334'; g.fillRect(0, 0, 360, 220);
g.strokeStyle = '#ff0'; g.lineWidth = 6; g.strokeRect(60, 60, 240, 100);
g.fillStyle = '#fff'; g.font = '20px sans-serif'; g.fillText('area preview', 110, 118);
return c.toDataURL('image/png');
"""

/// Starts a task and asks one picture question through the product's own parser.
@MainActor func ask(id: String, question: String, lines: Int) async {
    _ = await js("""
    const s = qa.state();
    if (s.phase === 'idle') qa.toggle();
    if (qa.state().task === null || !['working','thinking','confirm'].includes(qa.state().phase)) qa.handle({ type: 'submit', text: 'click the cell in the area' });
    const task = qa.state().task;
    qa.line({ type: 'thinking', task });
    const preview = (() => { \(picture) })();
    const screen_text = Array.from({ length: \(lines) }, (_, i) => `Row ${i + 1} · Paid · 2026-12-${String(i + 1).padStart(2, '0')}`);
    qa.stamp('confirm \(id) sent');
    return qa.line({ type: 'confirm', task, id: '\(id)', question: \(question), allow: 'Allow', preview, screen_text, target: 'the lit cell in row 3' });
    """)
}

/// Presses "Show the rest" until the hint goes (20 at most), checking each press scrolls the `way` asked ("up" or
/// "down"); then judges that Allow came and that no rectangle Show the rest had overlaps Allow's, nor is Allow drawn
/// at the centre of the last one.
@MainActor func pressShowTheRest(_ step: String, way: String) async {
    var restRects: [String] = []
    var presses = 0
    var wrongWay = 0
    while presses < 20 {
        let before = await json("return qa.hint()")
        if !before.contains("\"shown\":true") { break }
        let top0 = (await js("return qa.scroller().scrollTop;") as? Double) ?? 0
        let pressed = (await js("return qa.showRest();") as? Bool) ?? false
        if !pressed { print("    Show the rest cannot be pressed: \(before)"); break }
        restRects.append(before)
        presses += 1
        await settle()
        let top1 = (await js("return qa.scroller().scrollTop;") as? Double) ?? 0
        if (way == "up" && top1 >= top0) || (way == "down" && top1 <= top0) { wrongWay += 1 }
        print("    press \(presses): scrollTop \(top0) -> \(top1) state=\(await json("return qa.state()"))")
    }
    let verdict = await json("""
    const h = qa.hint(); const rests = \(restRects.isEmpty ? "[]" : "[" + restRects.joined(separator: ",") + "]").map(r => r.rest).filter(r => r);
    if (h.shown || h.allow === null || rests.length === 0) return { ok: false, why: 'hint still shown, no Allow, or never pressed', h, rests };
    const a = h.allow;
    const overlaps = rests.filter(r => r.left < a.right && a.left < r.right && r.top < a.bottom && a.top < r.bottom);
    const last = rests[rests.length - 1];
    const under = qa.at((last.left + last.right) / 2, (last.top + last.bottom) / 2);
    return { ok: overlaps.length === 0 && !String(under).includes('Allow'), allow: a, lastRest: last, under, overlaps: overlaps.length };
    """)
    let apart = verdict.contains("\"ok\":true")
    if !apart || wrongWay > 0 { failures += 1 }
    await check(step, expectAllow: true, note: "(\(presses) presses, \(wrongWay) not \(way); Show the rest apart from Allow: \(apart ? "yes" : "NO"))")
    print("    \(verdict)")
}

@MainActor func run() async {
    await withCheckedContinuation { (cont: CheckedContinuation<Void, Never>) in
        loaded.done = cont
        web.load(URLRequest(url: URL(string: "qa://app/index.html")!))
    }
    let version = await json("return navigator.userAgent")
    print("mode: \(useWindow ? "in an NSWindow never ordered front" : "no window")")
    print("window visible: \(window?.isVisible ?? false), occlusion visible: \(window.map { $0.occlusionState.contains(.visible) } ?? false), app active: \(app.isActive)")
    print("userAgent: \(version)")
    print("visibilityState: \(await json("return [document.visibilityState, document.hidden]"))")
    await settle(1000)
    print("after 1 s idle: counts=\(await json("return window.qaCounts"))")

    // 0. The page as WebKit has it offscreen, hidden: nothing counts as seen, however long it waits, until the page
    // can be seen. Then the page says it is visible for the rest of the run.
    _ = await js("document.documentElement.style.setProperty('--body-max', '820px'); return 0;")
    await ask(id: "c0", question: "'Allow clicks inside the outlined area of Ledger? At most 1 click, for 60 s.'", lines: 2)
    await settle(1500)
    let hiddenNow = await json("return [document.visibilityState, document.hidden]")
    await check("0a-hidden-page-waits", expectAllow: hiddenNow.contains("true") ? false : nil, note: "(visibility \(hiddenNow); judged only while hidden)")
    print("    made visible: \(await json("return qa.pretendVisible(true)"))")
    await settle(800)
    await check("0b-visible-again-looks", expectAllow: true)
    _ = await js("qa.handle({ type: 'answer', allow: false }); return 0;")
    await settle(200)

    // 1. Content fits: the panel body may be as tall as the page.
    _ = await js("document.documentElement.style.setProperty('--body-max', '820px'); return 0;")
    await ask(id: "c1", question: "'Allow clicks inside the outlined area of Ledger? At most 1 click, for 60 s.'", lines: 2)
    _ = await js("return qa.buttons()")
    await check("1a-fits-right-after-confirm", expectAllow: false, note: "(same task as the event, before the image load and a frame)")
    await settle(800)
    await fitsCheck("1b-fits-after-load")

    // 2. Content taller than the panel: a short body, 8 lines of screen text and a question of several lines.
    _ = await js("qa.handle({ type: 'answer', allow: false }); return 0;")
    await settle(200)
    _ = await js("document.documentElement.style.setProperty('--body-max', '300px'); return 0;")
    await ask(id: "c2", question: "'Allow clicks inside the outlined area of Ledger?\\nAt most 1 click, for 60 s.'", lines: 8)
    await settle(800)
    await check("2a-tall-at-top", expectAllow: false)
    // Picture wholly above the button bar, screen text still under it.
    _ = await js("""
    const b = qa.scroller(); const r = qa.rects();
    b.scrollTop += Math.max(0, r.picture.bottom - r.foot.top + 4); return 0;
    """)
    await settle()
    await check("2b-tall-picture-in-view-text-under-bar", expectAllow: false)
    await scroll("'max'")
    await check("2c-tall-scrolled-to-end", expectAllow: true)

    // 2d. Jump straight to the bottom, skipping the picture: no Allow until it has been in view.
    _ = await js("qa.handle({ type: 'answer', allow: false }); return 0;")
    await settle(200)
    _ = await js("document.documentElement.style.setProperty('--body-max', '160px'); return 0;")
    await ask(id: "c3", question: "'Allow clicks inside the outlined area of Ledger?\\nAt most 1 click, for 60 s.\\nOnly inside the outline.\\nNothing outside it.\\nIt stops after one click.'", lines: 8)
    await settle(800)
    await check("2d-jump-at-top", expectAllow: false)
    await scroll("'max'")
    await check("2e-jump-straight-to-bottom", expectAllow: false, note: "(picture skipped)")
    // Back up, wheel-sized steps, until the picture's top is at the top of the area: the question's bottom stays above.
    await scrollStepwise("qa.scroller().scrollTop + qa.rects().picture.top - qa.rects().body.top - 2")
    await check("2f-back-up-to-picture", expectAllow: false, note: "(question's bottom edge not yet in view)")
    await scrollStepwise("0")
    await check("2g-back-to-top-all-seen", expectAllow: true)

    // 3. Collapse to the pill and expand again.
    _ = await js("qa.handle({ type: 'close' }); return 0;")
    await settle()
    let keyIntent = await json("return qa.allowKey()")
    let direct = await json("qa.handle({ type: 'answer', allow: true }); return qa.sent.filter(l => l.includes('\"answer\"') && l.includes('\"allow\":true'));")
    await check("3a-collapsed", expectAllow: false, note: "(Cmd+Enter route gave \(keyIntent); allow answers sent so far: \(direct))")
    _ = await js("qa.toggle(); return 0;")
    await check("3b-expanded-before-frame", expectAllow: false)
    await settle(800)
    await check("3c-expanded-after-load", expectAllow: false, note: "(scroll position after expand shown in rects)")
    await scrollStepwise("0")
    await scrollStepwise("'max'")
    await scrollStepwise("0")
    await check("3d-expanded-scrolled-through", expectAllow: true)
    let allowKey2 = await json("return qa.allowKey()")
    print("    Cmd+Enter route after re-seeing: \(allowKey2); last sent: \(await json("return qa.sent.slice(-1)"))")

    // 3e. Collapse and expand when the whole question fits: Allow comes back only after the picture is drawn again.
    _ = await js("document.documentElement.style.setProperty('--body-max', '820px'); return 0;")
    await ask(id: "c4", question: "'Allow clicks inside the outlined area of Ledger?'", lines: 2)
    await settle(800)
    await fitsCheck("3e-fits-before-collapse")
    _ = await js("qa.handle({ type: 'close' }); return 0;")
    await settle()
    await check("3f-fits-collapsed", expectAllow: false, note: "(Cmd+Enter route gave \(await json("return qa.allowKey()")))")
    let reopened = await json("qa.toggle(); return [qa.state(), qa.buttons()];")
    print("    right after expand, same JS turn: \(reopened)")
    await settle(800)
    await fitsCheck("3g-fits-expanded-after-load")

    // 4. Taller than the panel, answered with "Show the rest" only: the hint says to scroll while Allow is withheld,
    // each press scrolls a page, and once Allow comes, where Show the rest was is not Allow.
    _ = await js("qa.handle({ type: 'answer', allow: false }); return 0;")
    await settle(200)
    _ = await js("document.documentElement.style.setProperty('--body-max', '300px'); return 0;")
    await ask(id: "c5", question: "'Allow clicks inside the outlined area of Ledger?\\nAt most 1 click, for 60 s.'", lines: 8)
    await settle(800)
    let hint0 = await json("return qa.hint()")
    let hintOk = hint0.contains("\"shown\":true") && hint0.contains("Scroll down to see the whole question")
    if !hintOk { failures += 1 }
    await check("4a-tall-hint-shown", expectAllow: false, note: "(hint \(hintOk ? "shown" : "MISSING"))")
    print("    hint=\(hint0)")
    await pressShowTheRest("4b-show-the-rest-to-the-end", way: "down")

    // 5. Jump straight to the bottom past the picture and the question's end: the hint says to scroll up, and
    // "Show the rest" scrolls up to them, until Allow comes.
    _ = await js("qa.handle({ type: 'answer', allow: false }); return 0;")
    await settle(200)
    _ = await js("document.documentElement.style.setProperty('--body-max', '160px'); return 0;")
    await ask(id: "c6", question: "'Allow clicks inside the outlined area of Ledger?\\nAt most 1 click, for 60 s.\\nOnly inside the outline.\\nNothing outside it.\\nIt stops after one click.'", lines: 8)
    await settle(800)
    await scroll("'max'")
    let hint5 = await json("return qa.hint()")
    let upOk = hint5.contains("\"shown\":true") && hint5.contains("Scroll up to see the whole question") && hint5.contains("\"restDisabled\":false")
    if !upOk { failures += 1 }
    await check("5a-jumped-to-bottom-hint-says-up", expectAllow: false, note: "(hint says up, button enabled: \(upOk ? "yes" : "NO"))")
    await pressShowTheRest("5b-show-the-rest-scrolls-up", way: "up")

    print("timing log:")
    for line in (await js("return qa.log") as? [String]) ?? [] { print("    \(line)") }
    print("final counts=\(await json("return window.qaCounts"))")
    print(failures == 0 ? "ALL PASS" : "\(failures) FAILED")
    exit(failures == 0 ? 0 : 1)
}

Task { @MainActor in await run() }
app.run()
