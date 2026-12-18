//! Tauri wiring: windows, tray, global shortcuts and the commands the web views call.
//! Decisions live in the tested modules; this file only connects them to the OS.

use std::collections::HashMap;
use std::path::PathBuf;
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::{mpsc, Arc, Mutex};
use std::time::{Instant, SystemTime, UNIX_EPOCH};

use serde::Deserialize;
use tauri::menu::{Menu, MenuBuilder};
use tauri::tray::{MouseButton, MouseButtonState, TrayIconBuilder, TrayIconEvent};
use tauri::{
    AppHandle, Emitter, LogicalPosition, LogicalSize, Manager, PhysicalPosition, PhysicalSize, WebviewUrl,
    WebviewWindow, WebviewWindowBuilder, Window,
};
use tauri_plugin_global_shortcut::{GlobalShortcutExt, Shortcut, ShortcutState};

use crate::agent::{bridge_dir, Agent};
use crate::backend::Invocation;
use crate::bar_spot::SpotFile;
use crate::esc_esc::EscEsc;
use crate::focus::{system_focus, SystemFocus};
use crate::hands::{self, Hands, Received};
use crate::history::{History, HistoryEntry};
use crate::key_hold::{self, KeyLine};
use crate::keys::{self, key_variable, SystemVault};
use crate::layout::{
    bar_origin, clamp_size, dragged, nearest_area, needs_move, popover_origin, spot_of, spot_origin, Area, Placement,
    Spot,
};
use crate::login_env;
use crate::notes::{self, AppNotes, NotesFile};
use crate::permissions::{self, Permissions};
use crate::remote::{self, RemoteAction, RemoteHub, Reply};
use crate::ring::{self, Marks, Ring};
use crate::running_apps;
use crate::settings::{Appearance, FileStore, Settings, SettingsStore};
use crate::shortcuts::{self, Platform};
use crate::update::{self, CheckError, Curl, Os, Update, Version};

const BAR: &str = "bar";
const INK: &str = "ink";
const SETTINGS: &str = "settings";
const MASCOT: &str = "mascot";
const WELCOME: &str = "welcome";
const ESCAPE: &str = "Escape";

struct Core {
    agent: Arc<Agent>,
    /// Commands for the bridge, handed to one worker thread so the UI never waits and order is kept.
    commands: Mutex<mpsc::Sender<String>>,
    /// Whether a task runs, so Esc should be held as a global shortcut.
    escape_on: AtomicBool,
    /// Whether a step of the agent is pressing keys, so Esc is let go until it is over.
    agent_keys: AtomicBool,
    /// Whether an area agreement holds Esc as its stop key.
    hands_esc: AtomicBool,
    /// The area agreement, while the bar lets the agent's clicks through. Used on the main thread only.
    hands: Mutex<Hands>,
    store: FileStore,
    history: History,
    notes: NotesFile,
    focus: Mutex<SystemFocus>,
    esc: Mutex<EscEsc>,
    /// Shortcut id to action name.
    bound: Mutex<HashMap<u32, String>>,
    /// Present while other agents may connect (Settings → Privacy and safety).
    remote: Mutex<Option<RemoteHub>>,
    /// The client whose run_task or begin is waiting for the overlay to start it.
    pending_remote: Mutex<Option<Reply>>,
    /// Step id to the client that sent the step, until the bridge answers it.
    pending_steps: Mutex<HashMap<String, Reply>>,
    mcp_file: PathBuf,
    /// Where the tray icon was last clicked, in logical pixels, for the popover style.
    tray_icon: Mutex<Option<Area>>,
    /// Where the bar was last put, so an unchanged size never touches the window.
    placed: Mutex<Option<Placement>>,
    /// Where the person dragged the bar; none puts it in its default place.
    spot: Mutex<Option<Spot>>,
    /// The spot when the current drag began, while one is under way.
    drag_from: Mutex<Option<Spot>>,
    spot_file: SpotFile,
    /// The newer release the last check found, for the tray and Settings.
    update: Mutex<Option<Update>>,
    /// Wakes the update watcher early, when its switch in Settings changes.
    update_nudge: mpsc::Sender<()>,
    /// The edge ring and whether the guide ink is up, as last asked by the overlay. Used on the main thread only.
    marks: Mutex<Marks>,
}

fn now_ms() -> u64 {
    SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .map(|d| d.as_millis() as u64)
        .unwrap_or(0)
}

/// Milliseconds since the app's first call, on a clock that setting the time cannot move.
fn clock_ms() -> u64 {
    static START: std::sync::OnceLock<Instant> = std::sync::OnceLock::new();
    START.get_or_init(Instant::now).elapsed().as_millis() as u64
}

/// The overlay stays out of screenshots, so the agent never sees itself; a recording
/// made for development (scripts/record-overlay.sh) turns that off.
fn hidden_from_capture() -> bool {
    std::env::var_os("OPENSKYDIVE_RECORDING").is_none()
}

/// True when the scripted demo agent runs instead of a model (scripts/start.sh --demo).
fn demo_from_env() -> bool {
    std::env::var("OPENSKYDIVE_FAKE").is_ok_and(|v| v == "1")
}

/// How to start the bridge for `settings`, before any key is added. Choosing the Demo model
/// starts the scripted agent (`--fake`), as `scripts/start.sh --demo` does: no model, no
/// network and no clicks, so no key is looked up for it.
fn invocation_for(settings: &Settings, dir: &std::path::Path, env_fake: bool, windows: bool) -> Invocation {
    let fake = env_fake || settings.model.is_demo();
    let mut invocation = Invocation::bridge(dir, fake, windows);
    invocation.env.extend(settings.model.env());
    if !settings.confirm_risky {
        invocation.args.push("--no-confirm".into());
    }
    if settings.confirm_all {
        invocation.args.push("--confirm-all".into());
    }
    if let Some(app) = settings.shared_app() {
        invocation.args.extend(["--private-app".into(), app.into()]);
    }
    let pause = if settings.pause_on_input { "1" } else { "0" };
    invocation.env.push(("OPENSKYDIVE_PAUSE_ON_INPUT".into(), pause.into()));
    invocation.env.push(("PYTHONUNBUFFERED".into(), "1".into()));
    invocation
}

fn bridge_invocation(app: &AppHandle) -> Invocation {
    let settings = app.state::<Core>().store.load();
    let dir = bridge_dir(app.path().resource_dir().ok());
    let mut invocation = invocation_for(&settings, &dir, demo_from_env(), cfg!(windows));
    if let Some(name) = key_variable(&settings.model.provider) {
        if let Some(value) = keys::find_key(name, &login_env::lookup, &SystemVault) {
            invocation.env.push((name.into(), value));
        }
    }
    invocation
}

fn window(app: &AppHandle, label: &str) -> Option<WebviewWindow> {
    app.get_webview_window(label)
}

/// A monitor's work area in logical pixels.
fn logical_work_area(monitor: &tauri::Monitor) -> Area {
    let scale = monitor.scale_factor();
    let rect = monitor.work_area();
    Area {
        x: rect.position.x as f64 / scale,
        y: rect.position.y as f64 / scale,
        w: rect.size.width as f64 / scale,
        h: rect.size.height as f64 / scale,
    }
}

fn work_area(win: &WebviewWindow) -> Option<(Area, f64)> {
    let monitor = win
        .current_monitor()
        .ok()
        .flatten()
        .or_else(|| win.primary_monitor().ok().flatten())?;
    Some((logical_work_area(&monitor), monitor.scale_factor()))
}

// ponytail: exact on macOS, where tao scales each screen's points by its own factor; on Windows and Linux,
// screens with different scales leave gaps or overlaps in this space. Placing in physical pixels fixes that.
fn work_areas(win: &WebviewWindow) -> Vec<Area> {
    win.available_monitors()
        .map(|monitors| monitors.iter().map(logical_work_area).collect())
        .unwrap_or_default()
}

fn cover_screen(win: &Window) {
    if let Some(monitor) = win.primary_monitor().ok().flatten() {
        let _ = win.set_position(*monitor.position());
        let _ = win.set_size(*monitor.size());
    }
}

// ---- commands -------------------------------------------------------------

#[tauri::command]
fn send_command(app: AppHandle, core: tauri::State<'_, Core>, line: String) {
    // Only the core answers an area agreement, and a new instruction ends one. A task another agent asked for is
    // started by the overlay while that agent's request waits, and gets no agreement.
    let take_remote = || core.pending_remote.lock().unwrap().take();
    let Some(command) = hands::from_webview(line, take_remote, &hands_on_main(&app)) else {
        eprintln!("openSkydive: dropped a hands_ready from the overlay's page");
        return;
    };
    let line = with_app_notes(&core, command.line);
    let _ = core.commands.lock().unwrap().send(line);
    if let Some((task, reply)) = command.remote {
        reply.send(&serde_json::json!({ "type": "accepted", "task": task }).to_string());
    }
}

/// A request line with the person's app notes for the bridge; without them when the notes file cannot be read.
fn with_app_notes(core: &Core, line: String) -> String {
    match notes::line_for_bridge(&line, &core.notes, || core.focus.lock().unwrap().previous_name()) {
        Ok(with_notes) => with_notes,
        Err(error) => {
            eprintln!("openSkydive: {error}");
            line
        }
    }
}

#[tauri::command]
fn place_bar(app: AppHandle, width: f64, height: f64) {
    let Some(bar) = window(&app, BAR) else { return };
    let core = app.state::<Core>();
    let appearance = core.store.load().appearance;
    // The popover hangs from the tray icon, so a spot dragged in another style does not apply to it.
    let spot = (*core.spot.lock().unwrap()).filter(|_| appearance != Appearance::Popover);
    let area = spot.and_then(|spot| nearest_area((spot.centre_x, spot.top), &work_areas(&bar)));
    let Some(area) = area.or_else(|| work_area(&bar).map(|(area, _)| area)) else {
        return;
    };
    let (w, h) = clamp_size(area, width.ceil(), height.ceil());
    let icon = *core.tray_icon.lock().unwrap();
    let (x, y) = match (appearance, icon, spot) {
        (Appearance::Popover, Some(icon), _) => popover_origin(icon, area, w, h),
        (_, _, Some(spot)) => spot_origin(spot, area, w, h),
        _ => bar_origin(area, w),
    };
    move_bar(&bar, &core, (x, y, w, h));
}

fn move_bar(bar: &WebviewWindow, core: &Core, next: Placement) {
    let mut last = core.placed.lock().unwrap();
    if !needs_move(*last, next) {
        return;
    }
    *last = Some(next);
    let (x, y, w, h) = next;
    if std::env::var_os("OPENSKYDIVE_TRACE_LAYOUT").is_some() {
        eprintln!("openSkydive layout: place_bar {w}x{h} at {x},{y}");
    }
    let _ = bar.set_size(LogicalSize::new(w, h));
    let _ = bar.set_position(LogicalPosition::new(x, y));
}

#[tauri::command]
fn begin_bar_drag(core: tauri::State<'_, Core>) {
    let placed = *core.placed.lock().unwrap();
    *core.drag_from.lock().unwrap() = placed.map(spot_of);
}

/// Moves the bar by the pointer's offset from where the drag began.
#[tauri::command]
fn drag_bar(app: AppHandle, dx: f64, dy: f64) {
    let Some(bar) = window(&app, BAR) else { return };
    let core = app.state::<Core>();
    // The style can switch to the popover mid-drag; the popover stays under the tray icon.
    if core.store.load().appearance == Appearance::Popover {
        return;
    }
    let from = *core.drag_from.lock().unwrap();
    let placed = *core.placed.lock().unwrap();
    let (Some(from), Some((_, _, w, h))) = (from, placed) else {
        return;
    };
    let spot = dragged(from, dx, dy, &work_areas(&bar), w, h);
    *core.spot.lock().unwrap() = Some(spot);
    move_bar(&bar, &core, (spot.centre_x - w / 2.0, spot.top, w, h));
}

#[tauri::command]
fn end_bar_drag(core: tauri::State<'_, Core>) {
    if core.drag_from.lock().unwrap().take().is_none() {
        return;
    }
    save_spot(&core);
}

/// Sends the bar back to its default place, now and after a restart.
#[tauri::command]
fn reset_bar_spot(app: AppHandle) {
    let core = app.state::<Core>();
    *core.spot.lock().unwrap() = None;
    save_spot(&core);
    place_again(&app);
}

/// Places the bar again at its current size, after something other than its size changed where it goes.
fn place_again(app: &AppHandle) {
    let placed = *app.state::<Core>().placed.lock().unwrap();
    if let Some((_, _, w, h)) = placed {
        place_bar(app.clone(), w, h);
    }
}

fn save_spot(core: &Core) {
    let spot = *core.spot.lock().unwrap();
    if let Err(error) = core.spot_file.save(spot) {
        eprintln!("openSkydive: could not save where the bar is: {error}");
    }
}

#[tauri::command]
fn show_bar(app: AppHandle) {
    if let Some(bar) = window(&app, BAR) {
        let _ = bar.show();
    }
}

#[tauri::command]
fn hide_bar(app: AppHandle) {
    if let Some(bar) = window(&app, BAR) {
        let _ = bar.hide();
    }
}

#[tauri::command]
fn take_focus(app: AppHandle, core: tauri::State<'_, Core>) {
    core.focus.lock().unwrap().remember();
    if let Some(bar) = window(&app, BAR) {
        let _ = bar.show();
        let _ = bar.set_focus();
    }
}

#[tauri::command]
fn return_focus(core: tauri::State<'_, Core>) {
    core.focus.lock().unwrap().restore();
}

#[tauri::command]
fn set_escape(app: AppHandle, on: bool) {
    let core = app.state::<Core>();
    core.escape_on.store(on, Ordering::SeqCst);
    if on {
        core.esc.lock().unwrap().reset();
    }
    sync_escape(&app);
}

/// Whether Esc should be held: for an area agreement always, for a running task unless a step presses keys.
fn esc_wanted(core: &Core) -> bool {
    key_hold::esc_wanted(
        core.escape_on.load(Ordering::SeqCst),
        core.hands_esc.load(Ordering::SeqCst),
        core.agent_keys.load(Ordering::SeqCst),
    )
}

/// Holds Esc or lets it go, as the task and the agent's current step need.
fn sync_escape(app: &AppHandle) {
    if esc_wanted(&app.state::<Core>()) {
        register_escape(app);
    } else if let Ok(shortcut) = ESCAPE.parse::<Shortcut>() {
        let _ = app.global_shortcut().unregister(shortcut);
    }
}

/// The bar window and the Esc shortcut, as the area agreement uses them.
struct HandsHost<'a>(&'a AppHandle);

impl hands::Host for HandsHost<'_> {
    fn hold_esc(&mut self) -> Result<(), String> {
        let core = self.0.state::<Core>();
        if core.agent_keys.load(Ordering::SeqCst) {
            return Err("a step is pressing keys".into());
        }
        let shortcut = ESCAPE.parse::<Shortcut>().map_err(|e| e.to_string())?;
        let registry = self.0.global_shortcut();
        if !registry.is_registered(shortcut) {
            registry.register(shortcut).map_err(|e| e.to_string())?;
        }
        core.bound.lock().unwrap().insert(shortcut.id(), "escape".into());
        core.hands_esc.store(true, Ordering::SeqCst);
        Ok(())
    }

    fn release_esc(&mut self) -> Result<(), String> {
        let core = self.0.state::<Core>();
        core.hands_esc.store(false, Ordering::SeqCst);
        if esc_wanted(&core) {
            return Ok(());
        }
        let shortcut = ESCAPE.parse::<Shortcut>().map_err(|e| e.to_string())?;
        let registry = self.0.global_shortcut();
        if registry.is_registered(shortcut) {
            registry.unregister(shortcut).map_err(|e| e.to_string())?;
        }
        Ok(())
    }

    fn show(&mut self, line: &str) -> Result<(), String> {
        self.0.emit_to(BAR, "agent-event", line).map_err(|e| e.to_string())
    }

    // ponytail: Tauri only queues this for the event loop, so an error here means the queue is gone; on Windows and
    // Linux the call has not been tried on a real window.
    fn click_through(&mut self, on: bool) -> Result<(), String> {
        let bar = window(self.0, BAR).ok_or("the bar window is missing")?;
        bar.set_ignore_cursor_events(on).map_err(|e| e.to_string())
    }

    fn send(&mut self, line: &str) {
        let _ = self.0.state::<Core>().commands.lock().unwrap().send(line.to_string());
    }

    fn log(&mut self, message: &str) {
        eprintln!("openSkydive: {message}");
    }

    fn clock_ms(&mut self) -> u64 {
        clock_ms()
    }

    fn put_back_at(&mut self, at_ms: u64) {
        let handle = self.0.clone();
        std::thread::spawn(move || {
            std::thread::sleep(std::time::Duration::from_millis(at_ms.saturating_sub(clock_ms())));
            on_main_with_hands(&handle, |hands, host| hands.tick(host));
        });
    }
}

/// Runs `act` on the area agreement. Only on the main thread, where window and shortcut changes happen: the
/// shortcut calls wait for the main thread, so holding the lock anywhere else could deadlock.
fn with_hands<T>(app: &AppHandle, act: impl FnOnce(&mut Hands, &mut HandsHost<'_>) -> T) -> T {
    let core = app.state::<Core>();
    let mut hands = core.hands.lock().unwrap();
    act(&mut hands, &mut HandsHost(app))
}

/// `on_main_with_hands` as `hands::OnMain`, for the wiring that lives in `hands`.
fn hands_on_main(app: &AppHandle) -> hands::OnMain {
    let handle = app.clone();
    Arc::new(move |act| on_main_with_hands(&handle, move |hands, host| act(hands, host)))
}

/// Runs `act` on the area agreement on the main thread, from any thread.
fn on_main_with_hands(app: &AppHandle, act: impl FnOnce(&mut Hands, &mut HandsHost<'_>) + Send + 'static) {
    let handle = app.clone();
    if let Err(error) = app.run_on_main_thread(move || with_hands(&handle, act)) {
        eprintln!("openSkydive: could not reach the main thread for the area agreement: {error}");
    }
}

/// Handles the bridge's lines about Esc. True when the line is for the core alone.
fn handle_key_line(app: &AppHandle, line: &str) -> bool {
    let core = app.state::<Core>();
    match key_hold::read(line) {
        KeyLine::Hold(task) => {
            core.agent_keys.store(true, Ordering::SeqCst);
            let handle = app.clone();
            // Shortcuts are changed on the main thread; the bridge is told only once Esc is free. While an area
            // agreement holds, Esc stays the stop key and the bridge is not told it is free.
            let _ = app.run_on_main_thread(move || {
                sync_escape(&handle);
                with_hands(&handle, |hands, host| hands.keys_let_go(&task, host));
            });
            true
        }
        seen @ (KeyLine::Free | KeyLine::Ended) => {
            if core.agent_keys.swap(false, Ordering::SeqCst) {
                let handle = app.clone();
                let _ = app.run_on_main_thread(move || {
                    handle.state::<Core>().esc.lock().unwrap().reset();
                    sync_escape(&handle);
                });
            }
            seen == KeyLine::Free
        }
        KeyLine::Other => false,
    }
}

fn register_escape(app: &AppHandle) {
    let Ok(shortcut) = ESCAPE.parse::<Shortcut>() else {
        return;
    };
    let _ = app.global_shortcut().register(shortcut);
    app.state::<Core>()
        .bound
        .lock()
        .unwrap()
        .insert(shortcut.id(), "escape".into());
}

#[tauri::command]
fn forward_state(app: AppHandle, state: serde_json::Value) {
    let _ = app.emit_to(INK, "overlay-state", &state);
    let _ = app.emit_to(MASCOT, "overlay-state", &state);
}

/// The overlay's marks: the edge ring while the agent acts, and the full-screen ink only while a guide shows a mark.
#[tauri::command]
fn set_marks(app: AppHandle, core: tauri::State<'_, Core>, marks: Marks) {
    let mut held = core.marks.lock().unwrap();
    let change = ring::change(*held, marks);
    *held = marks;
    drop(held);
    if let Some(next) = change.ring {
        show_ring(&app, next);
    }
    if let Some(wanted) = change.ink {
        if let Some(ink) = app.get_webview_window(INK) {
            let ink = ink.as_ref().window();
            let _ = if wanted && see_through(&ink) { show_ink(&ink) } else { ink.hide() };
        }
    }
}

#[tauri::command]
fn mascot_clicked(app: AppHandle) {
    shortcut_fired(&app, "toggle");
}

#[tauri::command]
fn get_settings(core: tauri::State<'_, Core>) -> Settings {
    core.store.load()
}

#[tauri::command]
fn save_settings(app: AppHandle, core: tauri::State<'_, Core>, settings: Settings) -> Result<(), String> {
    let clashes = shortcuts::find_clashes(&shortcuts::resolve(Platform::current(), &settings.shortcuts));
    if let Some(clash) = clashes.first() {
        return Err(format!("{} is used by {}", clash.keys, clash.actions.join(" and ")));
    }
    let before = core.store.load();
    core.store.save(&settings).map_err(|e| e.to_string())?;
    if before.restarts_bridge(&settings) {
        core.agent.restart();
    }
    if before.appearance != settings.appearance {
        show_mascot(&app, settings.appearance == Appearance::Mascot);
        place_again(&app);
    }
    if before.mcp_enabled != settings.mcp_enabled {
        set_remote(&app, settings.mcp_enabled);
    }
    nudge_update_check(&core, &before, &settings);
    if before.shortcuts != settings.shortcuts {
        bind_shortcuts(&app, &settings);
    }
    let _ = app.emit("settings-changed", &settings);
    Ok(())
}

#[tauri::command]
fn get_bindings(core: tauri::State<'_, Core>) -> shortcuts::Bindings {
    shortcuts::resolve(Platform::current(), &core.store.load().shortcuts)
}

/// The running version, and the newer release the last check found.
#[tauri::command]
fn update_status(app: AppHandle) -> serde_json::Value {
    let available = app.state::<Core>().update.lock().unwrap().clone();
    serde_json::json!({ "current": app.package_info().version.to_string(), "available": available })
}

#[tauri::command]
fn open_update(core: tauri::State<'_, Core>) -> Result<(), String> {
    let found = core.update.lock().unwrap().clone();
    let update = found.ok_or("No update is available.")?;
    update::open_link(&update.url).map_err(|e| format!("could not open {}: {e}", update.url))
}

#[tauri::command]
fn platform() -> &'static str {
    Platform::current().name()
}

#[derive(Deserialize)]
#[serde(rename_all = "camelCase")]
struct NewEntry {
    request: String,
    mode: String,
    outcome: String,
    summary: String,
    steps: u32,
    #[serde(default)]
    duration_ms: Option<u64>,
}

#[tauri::command]
fn record_history(core: tauri::State<'_, Core>, entry: NewEntry) {
    let settings = core.store.load();
    if !settings.keep_history || settings.private_mode {
        return;
    }
    let entry = HistoryEntry {
        at_ms: now_ms(),
        request: entry.request,
        mode: entry.mode,
        outcome: entry.outcome,
        summary: entry.summary,
        steps: entry.steps,
        duration_ms: entry.duration_ms,
    };
    let _ = core.history.append(&entry);
}

#[tauri::command]
fn get_app_notes(core: tauri::State<'_, Core>) -> Result<AppNotes, String> {
    core.notes.load()
}

#[tauri::command]
fn add_app_note(core: tauri::State<'_, Core>, app: String, note: String) -> Result<AppNotes, String> {
    core.notes.change(|notes| notes.add(&app, &note))
}

#[tauri::command]
fn remove_app_note(core: tauri::State<'_, Core>, app: String, index: usize) -> Result<AppNotes, String> {
    core.notes.change(|notes| notes.remove(&app, index))
}

#[tauri::command]
fn set_never_send_notes(core: tauri::State<'_, Core>, on: bool) -> Result<AppNotes, String> {
    core.notes.change(|notes| {
        notes.never_send = on;
        Ok(())
    })
}

#[tauri::command]
fn list_history(core: tauri::State<'_, Core>) -> Vec<HistoryEntry> {
    core.history.list(200)
}

#[tauri::command]
fn clear_history(core: tauri::State<'_, Core>) -> Result<(), String> {
    core.history.clear().map_err(|e| e.to_string())
}

/// Async, so a slow login shell never holds up the main thread.
#[tauri::command]
async fn key_status(app: AppHandle) -> serde_json::Value {
    let model = app.state::<Core>().store.load().model;
    let variable = key_variable(&model.provider);
    let found = variable
        .map(|name| keys::find_key(name, &login_env::lookup, &SystemVault).is_some())
        .unwrap_or(true);
    serde_json::json!({ "variable": variable, "found": found, "demo": model.is_demo() })
}

#[tauri::command]
fn store_key(core: tauri::State<'_, Core>, variable: String, key: String) -> Result<(), String> {
    keys::store_key(&SystemVault, &variable, &key)?;
    core.agent.restart();
    Ok(())
}

/// Async: listing starts the helper, which takes a moment.
#[tauri::command]
async fn list_running_apps(app: AppHandle) -> Result<Vec<String>, String> {
    running_apps::list(&bridge_dir(app.path().resource_dir().ok()))
}

/// Async: the check starts the helper, which takes a moment.
#[tauri::command]
async fn permission_status(app: AppHandle) -> Result<Permissions, String> {
    permissions::check(&bridge_dir(app.path().resource_dir().ok()))
}

#[tauri::command]
async fn open_permission_guide(app: AppHandle) -> Result<(), String> {
    permissions::request(&bridge_dir(app.path().resource_dir().ok()))
}

#[tauri::command]
async fn reset_permission(permission: permissions::Permission) -> Result<(), String> {
    permissions::reset(permission)
}

#[tauri::command]
fn close_welcome(app: AppHandle) {
    if let Some(welcome) = window(&app, WELCOME) {
        let _ = welcome.close();
    }
}

/// Whether the agent is missing a permission or its key, so the welcome window should open.
fn needs_welcome(app: &AppHandle) -> bool {
    let model = app.state::<Core>().store.load().model;
    // Demo clicks nothing and calls no model, so it needs neither permission nor a key.
    if model.is_demo() {
        return false;
    }
    let granted = permissions::check(&bridge_dir(app.path().resource_dir().ok())).is_ok_and(|p| p.all());
    let provider = model.provider;
    let key =
        key_variable(&provider).is_none_or(|name| keys::find_key(name, &login_env::lookup, &SystemVault).is_some());
    !(granted && key)
}

fn show_welcome(app: &AppHandle) {
    if let Some(existing) = window(app, WELCOME) {
        let _ = existing.show();
        let _ = existing.set_focus();
        return;
    }
    let url = WebviewUrl::App("index.html?view=welcome".into());
    let _ = WebviewWindowBuilder::new(app, WELCOME, url)
        .title("Welcome to openSkydive")
        .inner_size(520.0, 440.0)
        .resizable(false)
        .center()
        .build()
        .map(|w| w.set_focus());
}

/// Async: building a window from a sync command can deadlock on Windows.
#[tauri::command]
async fn open_settings(app: AppHandle, pane: Option<String>) {
    show_settings(&app, pane.as_deref().unwrap_or("models"));
}

// ---- windows, tray, shortcuts ---------------------------------------------

fn show_settings(app: &AppHandle, pane: &str) {
    if let Some(existing) = window(app, SETTINGS) {
        let _ = existing.emit("show-pane", pane);
        let _ = existing.show();
        let _ = existing.set_focus();
        return;
    }
    let url = WebviewUrl::App(format!("index.html?view=settings&pane={pane}").into());
    let _ = WebviewWindowBuilder::new(app, SETTINGS, url)
        .title("openSkydive Settings")
        .inner_size(860.0, 620.0)
        .min_inner_size(720.0, 520.0)
        .build()
        .map(|w| w.set_focus());
}

/// Native glass behind the bar: vibrancy on macOS. Windows draws the CSS tint alone for now.
/// The glass is square here; `round_corners` clips the whole window, anti-aliased.
fn glass_effect() -> tauri::utils::config::WindowEffectsConfig {
    use tauri::window::{Effect, EffectState, EffectsBuilder};
    let effect = if cfg!(target_os = "macos") {
        Effect::HudWindow
    } else {
        Effect::Acrylic
    };
    EffectsBuilder::new().effect(effect).state(EffectState::Active).build()
}

fn build_overlay_windows(app: &AppHandle) -> tauri::Result<()> {
    let bar = WebviewWindowBuilder::new(app, BAR, WebviewUrl::App("index.html?view=bar".into()))
        .title("openSkydive")
        .transparent(true)
        .decorations(false)
        .always_on_top(true)
        .skip_taskbar(true)
        .resizable(false)
        .shadow(false)
        .visible(false)
        .visible_on_all_workspaces(true)
        // Kept out of screen captures, so the agent never sees the overlay in its screenshots.
        .content_protected(hidden_from_capture())
        .accept_first_mouse(true)
        .inner_size(600.0, 92.0)
        .effects(glass_effect())
        .build()?;
    round_corners(&bar);
    let ink = WebviewWindowBuilder::new(app, INK, WebviewUrl::App("index.html?view=ink".into()))
        .title("openSkydive ink")
        .transparent(true)
        .decorations(false)
        .always_on_top(true)
        .skip_taskbar(true)
        .resizable(false)
        .shadow(false)
        .focused(false)
        .focusable(false)
        .visible_on_all_workspaces(true)
        // Kept out of screen captures, so the agent never sees the overlay in its screenshots.
        .content_protected(hidden_from_capture())
        .visible(false)
        .build()?;
    WebviewWindowBuilder::new(app, MASCOT, WebviewUrl::App("index.html?view=mascot".into()))
        .title("openSkydive mascot")
        .transparent(true)
        .decorations(false)
        .always_on_top(true)
        .skip_taskbar(true)
        .resizable(false)
        .shadow(false)
        .focused(false)
        .visible_on_all_workspaces(true)
        // Kept out of screen captures, so the agent never sees the overlay in its screenshots.
        .content_protected(hidden_from_capture())
        .accept_first_mouse(true)
        .inner_size(MASCOT_SIZE.0, MASCOT_SIZE.1)
        .visible(false)
        .build()?;
    let ink = ink.as_ref().window();
    above_the_dock(&ink);
    keep_click_through(&ink);
    follow_compositor(&ink);
    for side in ring::SIDES {
        let strip = tauri::window::WindowBuilder::new(app, side)
            .title("openSkydive ring")
            .decorations(false)
            .always_on_top(true)
            .skip_taskbar(true)
            .resizable(false)
            .shadow(false)
            .focused(false)
            .focusable(false)
            .visible_on_all_workspaces(true)
            // Kept out of screen captures, so the agent never sees the overlay in its screenshots.
            .content_protected(hidden_from_capture())
            .visible(false)
            .build()?;
        above_the_dock(&strip);
        keep_click_through(&strip);
    }
    Ok(())
}

/// Shows the four edge strips in the ring's colour, or hides them. A strip is a plain window with no web view.
fn show_ring(app: &AppHandle, next: Ring) {
    let strips: Vec<Window> = ring::SIDES.iter().filter_map(|side| app.get_window(side)).collect();
    let Some(color) = next.color() else {
        for strip in &strips {
            let _ = strip.hide();
        }
        return;
    };
    let Some(screen) = strips.first().and_then(|strip| strip.primary_monitor().ok().flatten()) else {
        return;
    };
    let (at, size) = (screen.position(), screen.size());
    let rects = ring::strips(at.x, at.y, size.width, size.height, screen.scale_factor());
    for (strip, rect) in strips.iter().zip(rects) {
        let _ = strip.set_background_color(Some(color.into()));
        if !strip.is_visible().unwrap_or(false) {
            let _ = show_click_through(strip);
        }
        // Placed once it is up: at this level, showing it moves it off the top of the screen.
        let _ = strip.set_position(PhysicalPosition::new(rect.x, rect.y));
        let _ = strip.set_size(PhysicalSize::new(rect.w, rect.h));
    }
}

/// Shows a window that never takes the mouse.
fn show_click_through(win: &Window) -> tauri::Result<()> {
    #[cfg(not(target_os = "linux"))]
    win.set_ignore_cursor_events(true)?;
    win.show()?;
    // Shown first on Linux: tao panics on click-through for a window that is not shown yet (tao#1409).
    #[cfg(target_os = "linux")]
    win.set_ignore_cursor_events(true)?;
    Ok(())
}

fn show_ink(ink: &Window) -> tauri::Result<()> {
    show_click_through(ink)?;
    // Placed once it is up: at this level, showing it moves it off the top of the screen.
    cover_screen(ink);
    Ok(())
}

/// Openbox reads a click-through shape only when it changes after the window manager takes the window, which is
/// after `show` returns, so its frame would catch every click: set the shape again on the resize that follows.
#[cfg(target_os = "linux")]
fn keep_click_through(win: &Window) {
    let again = win.clone();
    win.on_window_event(move |event| {
        if let tauri::WindowEvent::Resized(_) = event {
            if again.is_visible().unwrap_or(false) {
                let _ = again.set_ignore_cursor_events(true);
            }
        }
    });
}

#[cfg(not(target_os = "linux"))]
fn keep_click_through(_win: &Window) {}

/// Without a compositor, X draws the see-through ink as a black screen over everything, so it stays hidden there.
#[cfg(target_os = "linux")]
fn see_through(ink: &Window) -> bool {
    use gtk::prelude::WidgetExt;
    ink.gtk_window()
        .is_ok_and(|window| window.screen().is_some_and(|screen| screen.is_composited()))
}

#[cfg(not(target_os = "linux"))]
fn see_through(_ink: &Window) -> bool {
    true
}

/// The compositor can stop or start while the app runs: the ink hides with it and comes back with it, if a guide
/// mark still wants it. The edge strips are solid, so they need no compositor.
#[cfg(target_os = "linux")]
fn follow_compositor(ink: &Window) {
    use gtk::prelude::WidgetExt;
    let Some(screen) = ink.gtk_window().ok().and_then(|window| window.screen()) else {
        return;
    };
    let ink = ink.clone();
    screen.connect_composited_changed(move |screen| {
        if screen.is_composited() && ink.state::<Core>().marks.lock().unwrap().ink {
            let _ = show_ink(&ink);
        } else {
            let _ = ink.hide();
        }
    });
}

#[cfg(not(target_os = "linux"))]
fn follow_compositor(_ink: &Window) {}

/// macOS window levels: the Dock draws at 20, so the ink must sit higher to mark a Dock icon.
const DOCK_LEVEL: isize = 20;
/// NSStatusWindowLevel: above the Dock, below menus and system alerts.
const INK_LEVEL: isize = 25;
/// NSPopUpMenuWindowLevel: menus must still open over the ink.
const POP_UP_MENU_LEVEL: isize = 101;
const _: () = assert!(INK_LEVEL > DOCK_LEVEL && INK_LEVEL < POP_UP_MENU_LEVEL);

/// Raises the ink and the edge strips above the Dock, so a guide circle around a Dock icon is not hidden under it.
#[cfg(target_os = "macos")]
fn above_the_dock(window: &Window) {
    let Ok(ns_window) = window.ns_window() else { return };
    let ns_window = ns_window.cast::<objc2::runtime::AnyObject>();
    if ns_window.is_null() {
        return;
    }
    // SAFETY: Tauri hands back this window's live NSWindow, and setup runs on the main thread.
    unsafe {
        let _: () = objc2::msg_send![ns_window, setLevel: INK_LEVEL];
    }
}

#[cfg(not(target_os = "macos"))]
fn above_the_dock(_window: &Window) {}

/// Matches `--radius` in glass.css, so the window's edge and the CSS border share one curve.
#[cfg(target_os = "macos")]
const BAR_RADIUS: f64 = 24.0;

/// Rounds the bar by clipping its content view's layer, which Core Animation anti-aliases at any scale.
#[cfg(target_os = "macos")]
fn round_corners(window: &WebviewWindow) {
    let Ok(ns_window) = window.ns_window() else { return };
    let ns_window = ns_window.cast::<objc2::runtime::AnyObject>();
    if ns_window.is_null() {
        return;
    }
    // SAFETY: Tauri hands back this window's live NSWindow, setup runs on the main thread, and a
    // window always has a content view.
    unsafe {
        let view: *mut objc2::runtime::AnyObject = objc2::msg_send![ns_window, contentView];
        clip_view(view);
    }
}

/// Makes the view layer-backed and clips it, and everything drawn inside it, to `BAR_RADIUS`.
///
/// # Safety
/// `view` must be a live NSView.
#[cfg(target_os = "macos")]
unsafe fn clip_view(view: *mut objc2::runtime::AnyObject) {
    let _: () = objc2::msg_send![view, setWantsLayer: true];
    let layer: *mut objc2::runtime::AnyObject = objc2::msg_send![view, layer];
    if layer.is_null() {
        return;
    }
    let _: () = objc2::msg_send![layer, setCornerRadius: BAR_RADIUS];
    let _: () = objc2::msg_send![layer, setMasksToBounds: true];
}

#[cfg(not(target_os = "macos"))]
fn round_corners(_window: &WebviewWindow) {}

const MASCOT_SIZE: (f64, f64) = (240.0, 180.0);
const MASCOT_MARGIN: f64 = 16.0;

/// Shows Beebou in the bottom-right corner of the screen, or hides it.
fn show_mascot(app: &AppHandle, on: bool) {
    let Some(mascot) = window(app, MASCOT) else { return };
    if !on {
        let _ = mascot.hide();
        return;
    }
    if let Some((area, _)) = work_area(&mascot) {
        let x = area.x + area.w - MASCOT_SIZE.0 - MASCOT_MARGIN;
        let y = area.y + area.h - MASCOT_SIZE.1 - MASCOT_MARGIN;
        let _ = mascot.set_position(LogicalPosition::new(x, y));
    }
    let _ = mascot.show();
}

fn remember_tray_icon(app: &AppHandle, rect: tauri::Rect) {
    let scale = window(app, BAR).and_then(|bar| bar.scale_factor().ok()).unwrap_or(1.0);
    let position = rect.position.to_logical::<f64>(scale);
    let size = rect.size.to_logical::<f64>(scale);
    let icon = Area {
        x: position.x,
        y: position.y,
        w: size.width,
        h: size.height,
    };
    *app.state::<Core>().tray_icon.lock().unwrap() = Some(icon);
}

/// The menu bar glyph: one colour, drawn as a template so macOS tints it for light and dark menu bars.
const TRAY_GLYPH: tauri::image::Image<'static> = tauri::include_image!("icons/tray-template.png");
/// The app icon, shown beside the name at the top of the tray menu.
const MENU_ICON: tauri::image::Image<'static> = tauri::include_image!("icons/32x32.png");

const TRAY: &str = "main";

fn tray_menu(app: &AppHandle, update: Option<&Update>) -> tauri::Result<Menu<tauri::Wry>> {
    let menu = MenuBuilder::new(app).icon("about", "openSkydive", MENU_ICON);
    let menu = match update {
        Some(update) => menu.text("update", format!("Update available: {}", update.version)),
        None => menu,
    };
    menu.separator()
        .text("open", "Open openSkydive")
        .text("history", "History")
        .text("settings", "Settings…")
        .text("welcome", "Permissions and key…")
        .separator()
        .text("quit", "Quit openSkydive")
        .build()
}

fn build_tray(app: &AppHandle) -> tauri::Result<()> {
    let tray = TrayIconBuilder::with_id(TRAY)
        .menu(&tray_menu(app, None)?)
        .tooltip("openSkydive")
        .show_menu_on_left_click(false);
    // macOS menu bars take a template glyph; Windows trays show the full-colour app icon.
    let tray = if cfg!(target_os = "macos") {
        tray.icon_templated(TRAY_GLYPH)
    } else {
        match app.default_window_icon() {
            Some(icon) => tray.icon(icon.clone()),
            None => tray,
        }
    };
    tray.on_tray_icon_event(|tray, event| {
        if let TrayIconEvent::Click {
            rect,
            button: MouseButton::Left,
            button_state: MouseButtonState::Up,
            ..
        } = event
        {
            remember_tray_icon(tray.app_handle(), rect);
            shortcut_fired(tray.app_handle(), "toggle");
        }
    })
    .on_menu_event(|app, event| match event.id.as_ref() {
        "open" | "about" => shortcut_fired(app, "toggle"),
        "history" => show_settings(app, "history"),
        "settings" => show_settings(app, "models"),
        "welcome" => show_welcome(app),
        "update" => {
            if let Err(error) = open_update(app.state::<Core>()) {
                eprintln!("openSkydive: {error}");
            }
        }
        "quit" => app.exit(0),
        _ => {}
    })
    .build(app)?;
    Ok(())
}

/// Keeps what the last check found and shows it in the tray menu.
fn set_update(app: &AppHandle, found: Option<Update>) {
    app.state::<Core>().update.lock().unwrap().clone_from(&found);
    let handle = app.clone();
    let shown = app.run_on_main_thread(move || {
        let menu = tray_menu(&handle, found.as_ref());
        match (handle.tray_by_id(TRAY), menu) {
            (Some(tray), Ok(menu)) => {
                if let Err(error) = tray.set_menu(Some(menu)) {
                    eprintln!("openSkydive: could not update the tray menu: {error}");
                }
            }
            (None, _) => eprintln!("openSkydive: the tray icon is missing"),
            (_, Err(error)) => eprintln!("openSkydive: could not build the tray menu: {error}"),
        }
    });
    if let Err(error) = shown {
        eprintln!("openSkydive: could not update the tray menu: {error}");
    }
}

struct UpdateHost(AppHandle);

impl update::Host for UpdateHost {
    fn checks_on(&self) -> bool {
        self.0.state::<Core>().store.load().check_updates
    }
    fn now(&self) -> SystemTime {
        SystemTime::now()
    }
    fn show(&self, update: Option<Update>) {
        set_update(&self.0, update);
    }
    fn log(&self, error: &CheckError) {
        eprintln!("openSkydive: update check: {error}");
    }
}

/// Checks for a newer release at launch and every day after, while the Settings switch is on.
fn watch_updates(app: AppHandle, nudges: mpsc::Receiver<()>) {
    let running = app.package_info().version.to_string();
    match Version::parse(&running) {
        Some(current) => update::watch(&UpdateHost(app), &Curl, current, Os::current(), &nudges, update::DAILY),
        None => eprintln!("openSkydive: not checking for updates, {running} is not a release version"),
    }
}

fn nudge_update_check(core: &Core, before: &Settings, after: &Settings) {
    if let Err(error) = update::nudge_on_change(&core.update_nudge, before.check_updates, after.check_updates) {
        eprintln!("openSkydive: the update check is not running: {error}");
    }
}

/// Opens or closes the door for other agents. The token changes every time it opens.
fn set_remote(app: &AppHandle, on: bool) {
    let core = app.state::<Core>();
    let mut remote = core.remote.lock().unwrap();
    *remote = None;
    let _ = std::fs::remove_file(&core.mcp_file);
    if !on {
        return;
    }
    let token = remote::new_token();
    let handle = app.clone();
    let hub = RemoteHub::start(token.clone(), move |action, reply| {
        let core = handle.state::<Core>();
        if core.remote.lock().unwrap().is_none() {
            return;
        }
        if let Some(line) = action.bridge_line() {
            if let RemoteAction::Step { id, .. } = &action {
                core.pending_steps.lock().unwrap().insert(id.clone(), reply);
            }
            let _ = core.commands.lock().unwrap().send(line);
            return;
        }
        if action.starts_task() {
            let settings = core.store.load();
            if let Some(line) = remote::rejection(core.agent.is_busy(), settings.shared_app()) {
                return reply.send(&line);
            }
            *core.pending_remote.lock().unwrap() = Some(reply);
        }
        // New work taken from another agent, or a stop, ends any area agreement; a task turned down leaves it.
        if action.starts_task() || action == RemoteAction::Stop {
            on_main_with_hands(&handle, |hands, host| hands.remote_instruction(host));
        }
        if let Some(request) = action.overlay_request() {
            let _ = handle.emit_to(BAR, "remote", request);
        }
    });
    match hub {
        Ok(hub) => {
            if remote::write_connection_file(&core.mcp_file, hub.port(), &token).is_ok() {
                *remote = Some(hub);
            }
        }
        Err(error) => eprintln!("openSkydive: could not open the MCP socket: {error}"),
    }
}

fn bind_shortcuts(app: &AppHandle, settings: &Settings) {
    let registry = app.global_shortcut();
    let _ = registry.unregister_all();
    let core = app.state::<Core>();
    let mut bound = core.bound.lock().unwrap();
    bound.clear();
    let resolved = shortcuts::resolve(Platform::current(), &settings.shortcuts);
    for (action, keys) in shortcuts::global_bindings(&resolved) {
        match keys.parse::<Shortcut>() {
            Ok(shortcut) if registry.register(shortcut).is_ok() => {
                bound.insert(shortcut.id(), action);
            }
            _ => eprintln!("openSkydive: could not bind {keys} for {action}"),
        }
    }
    drop(bound);
    if esc_wanted(&core) {
        register_escape(app);
    }
}

fn shortcut_fired(app: &AppHandle, action: &str) {
    match action {
        "escape" => {
            // While the bar lets clicks through, Esc is the stop key the pill names: one press puts the bar back and
            // stops the bridge from here; the overlay hears it too, to show the stop.
            let handle = app.clone();
            on_main_with_hands(app, move |hands, host| {
                let press_twice = || handle.state::<Core>().esc.lock().unwrap().press(Instant::now());
                if hands.esc_pressed(press_twice, host) {
                    let _ = handle.emit_to(BAR, "shortcut", "stop");
                }
            });
        }
        other => {
            let _ = app.emit_to(BAR, "shortcut", other);
        }
    }
}

/// Runs the MCP server instead of the app when the command line starts with `--mcp`.
fn serve_mcp_if_asked(package: &tauri::PackageInfo) {
    let command_line: Vec<std::ffi::OsString> = std::env::args_os().skip(1).collect();
    match crate::mcp_mode::arguments(&command_line) {
        Some(Ok(arguments)) if crate::mcp_mode::print_config_asked(&arguments) => {
            std::process::exit(crate::mcp_mode::print_config());
        }
        Some(Ok(arguments)) if crate::mcp_mode::print_config_with_other_arguments(&arguments) => {
            std::process::exit(crate::mcp_mode::print_config_usage_error());
        }
        Some(Ok(arguments)) => {
            let resources = tauri::utils::platform::resource_dir(package, &tauri::Env::default());
            std::process::exit(crate::mcp_mode::serve(&bridge_dir(resources.ok()), &arguments));
        }
        Some(Err(argument)) => {
            eprintln!("openSkydive --mcp: this argument is not valid Unicode: {argument:?}");
            std::process::exit(2);
        }
        None => {}
    }
}

/// Checks the setup and exits instead of starting the app when the command line starts with `--doctor`.
fn check_setup_if_asked(context: &tauri::Context) {
    let command_line: Vec<std::ffi::OsString> = std::env::args_os().skip(1).collect();
    let asked = match crate::doctor::options(&command_line) {
        None => return,
        Some(Ok(asked)) => asked,
        Some(Err(message)) => {
            eprintln!("openSkydive --doctor: {message}");
            std::process::exit(2);
        }
    };
    // The folder the app's path resolver gives as its config folder, which needs a running app.
    let platform = dirs::config_dir().unwrap_or_default().join(&context.config().identifier);
    let home = std::env::var(crate::dev_home::VARIABLE).ok();
    let (config, _) = crate::dev_home::folders(home.as_deref(), platform.clone(), platform);
    let settings = FileStore::new(config.join("settings.json")).load();
    let resources = tauri::utils::platform::resource_dir(context.package_info(), &tauri::Env::default());
    std::process::exit(crate::doctor::check(&bridge_dir(resources.ok()), &settings.model, asked));
}

pub fn run() {
    let context = tauri::generate_context!();
    serve_mcp_if_asked(context.package_info());
    check_setup_if_asked(&context);
    let shortcut_plugin = tauri_plugin_global_shortcut::Builder::new()
        .with_handler(|app, shortcut, event| {
            if event.state() != ShortcutState::Pressed {
                return;
            }
            let action = app.state::<Core>().bound.lock().unwrap().get(&shortcut.id()).cloned();
            if let Some(action) = action {
                shortcut_fired(app, &action);
            }
        })
        .build();

    tauri::Builder::default()
        .plugin(shortcut_plugin)
        .setup(|app| {
            #[cfg(target_os = "macos")]
            app.set_activation_policy(tauri::ActivationPolicy::Accessory);
            let home = std::env::var(crate::dev_home::VARIABLE).ok();
            let (config, data) = crate::dev_home::folders(
                home.as_deref(),
                app.path().app_config_dir()?,
                app.path().app_data_dir()?,
            );
            let handle = app.handle().clone();
            let sink_handle = handle.clone();
            let sink = Arc::new(move |line: String| {
                if handle_key_line(&sink_handle, &line) {
                    return;
                }
                // A step's answer may carry screenshots: it goes to its sender only, never to the overlay.
                if let Some(id) = remote::reply_id(&line) {
                    let sender = sink_handle.state::<Core>().pending_steps.lock().unwrap().remove(&id);
                    if let Some(reply) = sender {
                        reply.send(&line);
                    }
                    return;
                }
                if let Some(hub) = sink_handle.state::<Core>().remote.lock().unwrap().as_ref() {
                    // The overlay alone may show a confirm's picture of the person's window.
                    hub.relay(&line);
                }
                if hands::concerns(&line) {
                    // The bar takes clicks again before the overlay shows what ended the agreement. Both this and
                    // a direct emit go through the event loop's one queue, so the order of lines is kept.
                    let shown = sink_handle.clone();
                    on_main_with_hands(&sink_handle, move |hands, host| {
                        if hands.received(&line, now_ms(), host) == Received::Forward {
                            let _ = shown.emit_to(BAR, "agent-event", line);
                        }
                    });
                    return;
                }
                let _ = sink_handle.emit_to(BAR, "agent-event", line);
            });
            let invocation_handle = handle.clone();
            let invocation = move || bridge_invocation(&invocation_handle);
            let agent = Arc::new(hands::new_agent(invocation, sink, hands_on_main(&handle)));
            let (commands, queue) = mpsc::channel::<String>();
            let worker = agent.clone();
            std::thread::spawn(move || queue.iter().for_each(|line| worker.send(&line)));
            let spot_file = SpotFile::new(config.join("bar-spot.json"));
            let (nudge, nudges) = mpsc::channel::<()>();
            app.manage(crate::voice::Voice::default());
            app.manage(Core {
                agent,
                commands: Mutex::new(commands),
                escape_on: AtomicBool::new(false),
                agent_keys: AtomicBool::new(false),
                hands_esc: AtomicBool::new(false),
                hands: Mutex::new(Hands::new()),
                store: FileStore::new(config.join("settings.json")),
                history: History::new(data.join("history.jsonl")),
                notes: NotesFile::new(data.join("app-notes.json")),
                focus: Mutex::new(system_focus()),
                esc: Mutex::new(EscEsc::new()),
                bound: Mutex::new(HashMap::new()),
                remote: Mutex::new(None),
                pending_remote: Mutex::new(None),
                pending_steps: Mutex::new(HashMap::new()),
                tray_icon: Mutex::new(None),
                placed: Mutex::new(None),
                spot: Mutex::new(spot_file.load().unwrap_or_else(|error| {
                    eprintln!("openSkydive: ignoring the saved bar spot: {error}");
                    None
                })),
                drag_from: Mutex::new(None),
                spot_file,
                update: Mutex::new(None),
                update_nudge: nudge,
                mcp_file: std::env::var_os("OPENSKYDIVE_MCP_FILE")
                    .map(PathBuf::from)
                    .unwrap_or(data.join("mcp.json")),
                marks: Mutex::new(Marks::default()),
            });
            build_overlay_windows(&handle)?;
            build_tray(&handle)?;
            let settings = handle.state::<Core>().store.load();
            bind_shortcuts(&handle, &settings);
            set_remote(&handle, settings.mcp_enabled);
            let watcher = handle.clone();
            std::thread::spawn(move || watch_updates(watcher, nudges));
            show_mascot(&handle, settings.appearance == Appearance::Mascot);
            if !demo_from_env() {
                // The check starts the helper and may ask the login shell for the key: off the main thread.
                let checking = handle.clone();
                std::thread::spawn(move || {
                    if needs_welcome(&checking) {
                        let shown = checking.clone();
                        let _ = checking.run_on_main_thread(move || show_welcome(&shown));
                    }
                });
            }
            Ok(())
        })
        .invoke_handler(tauri::generate_handler![
            send_command,
            place_bar,
            begin_bar_drag,
            drag_bar,
            end_bar_drag,
            reset_bar_spot,
            show_bar,
            hide_bar,
            take_focus,
            return_focus,
            set_escape,
            permission_status,
            list_running_apps,
            open_permission_guide,
            reset_permission,
            close_welcome,
            forward_state,
            set_marks,
            mascot_clicked,
            get_settings,
            save_settings,
            get_bindings,
            platform,
            record_history,
            list_history,
            clear_history,
            get_app_notes,
            add_app_note,
            remove_app_note,
            set_never_send_notes,
            key_status,
            store_key,
            open_settings,
            update_status,
            open_update,
            crate::voice::voice_status,
            crate::voice::voice_start,
            crate::voice::voice_stop,
        ])
        .run(context)
        .expect("openSkydive failed to start");
}

#[cfg(test)]
mod tests {
    use super::*;

    /// The highest alpha among the four corner pixels, and whether any pixel is fully drawn.
    fn corner_and_mark(image: &tauri::image::Image<'_>) -> (u8, bool) {
        let (w, h, rgba) = (image.width() as usize, image.height() as usize, image.rgba());
        let alpha = |x: usize, y: usize| rgba[(y * w + x) * 4 + 3];
        let corners = [alpha(0, 0), alpha(w - 1, 0), alpha(0, h - 1), alpha(w - 1, h - 1)];
        (corners.into_iter().max().unwrap(), rgba.chunks(4).any(|pixel| pixel[3] == 255))
    }

    #[test]
    fn choosing_demo_starts_the_bridge_with_fake_and_no_key_variable() {
        let settings = Settings {
            model: crate::model_ref::ModelRef::demo(),
            ..Settings::default()
        };
        let invocation = invocation_for(&settings, std::path::Path::new("/bridge"), false, false);
        assert!(invocation.args.iter().any(|arg| arg == "--fake"), "{:?}", invocation.args);
        assert!(invocation
            .env
            .contains(&("OPENSKYDIVE_PROVIDER".to_string(), "demo".to_string())));
        assert_eq!(key_variable(&settings.model.provider), None);
    }

    #[test]
    fn a_real_model_does_not_start_the_bridge_with_fake() {
        let invocation = invocation_for(&Settings::default(), std::path::Path::new("/bridge"), false, false);
        assert!(!invocation.args.iter().any(|arg| arg == "--fake"), "{:?}", invocation.args);
        let from_env = invocation_for(&Settings::default(), std::path::Path::new("/bridge"), true, false);
        assert!(from_env.args.iter().any(|arg| arg == "--fake"));
    }

    #[test]
    fn the_tray_glyph_is_see_through_around_the_mark() {
        assert_eq!(corner_and_mark(&TRAY_GLYPH), (0, true));
    }

    #[test]
    fn the_app_icons_have_see_through_corners() {
        let large = tauri::include_image!("icons/icon.png");
        assert_eq!(corner_and_mark(&MENU_ICON), (0, true));
        assert_eq!(corner_and_mark(&large), (0, true));
    }

    #[cfg(target_os = "macos")]
    #[test]
    fn a_clipped_view_draws_inside_the_bar_radius() {
        use objc2::runtime::AnyObject;
        // SAFETY: the view is created here, used only here and released at the end. It runs on a test
        // thread, which AppKit does not promise to allow for NSView; it never joins a window or draws.
        unsafe {
            let view: *mut AnyObject = objc2::msg_send![objc2::class!(NSView), new];
            clip_view(view);
            let layer: *mut AnyObject = objc2::msg_send![view, layer];
            let radius: f64 = objc2::msg_send![layer, cornerRadius];
            let clipped: bool = objc2::msg_send![layer, masksToBounds];
            let _: () = objc2::msg_send![view, release];
            assert_eq!((radius, clipped), (BAR_RADIUS, true));
        }
    }
}
