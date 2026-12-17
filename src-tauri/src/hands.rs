//! While an area agreement is in force ("hands busy"), the agent clicks at screen positions inside the area, and
//! the bar must not take those clicks. The core makes the bar let mouse events through, holds Esc as the stop
//! key and collapses the overlay to the pill; only once all of that holds does it tell the bridge it may click.
//! Everything that ends the agreement, or could leave the bar unclickable behind a button the person must press,
//! puts the bar back first.
//!
//! The window and shortcut operations go through `Host`, so the rules here are tested without a window.

use std::sync::Arc;

use serde_json::{json, Value};

use crate::agent::{Agent, ExitHook, Sink};
use crate::backend::Invocation;
use crate::key_hold;

/// How long past the agreement's own end the bar stays click-through without hearing `free`.
pub const GRACE_MS: u64 = 5_000;
/// The longest the bar stays click-through, however long the agreement says it lasts.
pub const CAP_MS: u64 = 300_000;

/// The window and shortcut operations the state machine needs.
pub trait Host {
    /// Holds Esc as a global shortcut for the agreement. On error nothing has changed.
    fn hold_esc(&mut self) -> Result<(), String>;
    /// Lets go of the agreement's hold on Esc; Esc stays held if a running task still wants it.
    fn release_esc(&mut self) -> Result<(), String>;
    /// Hands a bridge-format line to the overlay.
    fn show(&mut self, line: &str) -> Result<(), String>;
    /// Makes the bar let mouse events through (`true`) or take them again (`false`).
    fn click_through(&mut self, on: bool) -> Result<(), String>;
    /// Sends a command line to the bridge.
    fn send(&mut self, line: &str);
    fn log(&mut self, message: &str);
    /// Milliseconds on a clock that only moves forward (not the wall clock, which can be set back).
    fn clock_ms(&mut self) -> u64;
    /// Arranges for `Hands::tick` to run once `clock_ms` reaches `at_ms`.
    fn put_back_at(&mut self, at_ms: u64);
}

/// Runs an action on the area agreement where window changes may happen: the main thread, in the app.
pub type OnMain = Arc<dyn Fn(Box<dyn FnOnce(&mut Hands, &mut dyn Host) + Send>) + Send + Sync>;

/// What the agent runs when the bridge exits or closes its output: the bar is put back.
pub fn exit_hook(on_main: OnMain) -> ExitHook {
    Arc::new(move || on_main(Box::new(|hands, host| hands.bridge_gone(host))))
}

/// False for a command line the overlay's web page must not send to the bridge: only the core answers `busy`.
pub fn webview_may_send(line: &str) -> bool {
    let Ok(value) = serde_json::from_str::<Value>(line) else { return true };
    field(&value, "type") != Some("hands_ready")
}

/// The agent, set up to put the bar back each time its bridge exits or closes its output.
pub fn new_agent(invocation: impl Fn() -> Invocation + Send + Sync + 'static, sink: Sink, on_main: OnMain) -> Agent {
    let agent = Agent::new(invocation, sink);
    agent.on_exit(exit_hook(on_main));
    agent
}

/// A command line from the overlay's page that may go on to the bridge, with the waiting request of another agent
/// whose task it starts.
pub struct FromWebview<R> {
    pub line: String,
    pub remote: Option<(String, R)>,
}

/// Takes a command line from the overlay's page on its way to the bridge. `None` for a line the page may not send.
/// Otherwise the agreement hears the line on the main thread, queued ahead of anything the bridge answers; a task it
/// starts while another agent's request waits (`take_remote`) is marked as started remotely and gets no agreement.
pub fn from_webview<R>(line: String, take_remote: impl FnOnce() -> Option<R>, on_main: &OnMain) -> Option<FromWebview<R>> {
    if !webview_may_send(&line) {
        return None;
    }
    let remote = started_task(&line).and_then(|task| Some((task, take_remote()?)));
    let remote_task = remote.as_ref().map(|(task, _)| task.clone());
    let seen = line.clone();
    on_main(Box::new(move |hands, host| {
        hands.sent(&seen, host);
        if let Some(task) = remote_task {
            hands.started_remotely(&task);
        }
    }));
    Some(FromWebview { line, remote })
}

/// The task id of a `start` or `drive` command line.
fn started_task(line: &str) -> Option<String> {
    let value: Value = serde_json::from_str(line).ok()?;
    if !["start", "drive"].contains(&field(&value, "type")?) {
        return None;
    }
    field(&value, "task").map(str::to_string)
}

fn stop_command(task: &str) -> String {
    json!({ "dir": "command", "type": "stop", "task": task }).to_string()
}

#[derive(Debug, Clone, PartialEq, Eq)]
struct Busy {
    task: String,
    agreement: String,
    /// On the host's forward-only clock.
    deadline_ms: u64,
}

/// What became of a line from the bridge.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Received {
    /// Shown to the overlay as it is, after anything it ended was put back.
    Forward,
    /// For the core alone: the overlay was told what it needs already.
    Consumed,
}

#[derive(Debug, Default)]
pub struct Hands {
    /// The task the bridge was last given and has not ended or been told to stop.
    running: Option<String>,
    /// The running task, when another agent started it over the remote door: it gets no area agreement.
    remote: Option<String>,
    /// The task and id of a question on screen that has not been answered.
    confirm: Option<(String, String)>,
    busy: Option<Busy>,
}

fn field<'a>(value: &'a Value, name: &str) -> Option<&'a str> {
    value.get(name).and_then(Value::as_str)
}

/// The command that answers a `busy`.
pub fn ready_command(task: &str, agreement: &str, ok: bool) -> String {
    json!({ "dir": "command", "type": "hands_ready", "task": task, "agreement": agreement, "ok": ok }).to_string()
}

fn hands_line(task: &str, state: &str, agreement: &str) -> Value {
    json!({ "dir": "event", "type": "hands", "task": task, "state": state, "agreement": agreement })
}

/// Events of the busy task that must never be shown over a bar that lets clicks through.
const RESTORE_ON: [&str; 5] = ["confirm", "failed", "done", "stopped", "paused"];
const ENDINGS: [&str; 3] = ["done", "failed", "stopped"];
/// Commands that start new work, or stop the old: the agreement they follow is over.
const NEW_WORK: [&str; 4] = ["start", "follow_up", "drive", "stop"];

/// True for the bridge lines `Hands::received` acts on, which must reach it before the overlay sees them.
pub fn concerns(line: &str) -> bool {
    let Ok(value) = serde_json::from_str::<Value>(line) else { return false };
    field(&value, "dir") == Some("event")
        && field(&value, "type").is_some_and(|kind| kind == "hands" || RESTORE_ON.contains(&kind))
}

impl Hands {
    pub fn new() -> Self {
        Self::default()
    }

    pub fn is_busy(&self) -> bool {
        self.busy.is_some()
    }

    /// When the bar must be put back even without a `free`, on the host's clock, while it lets clicks through.
    pub fn deadline_ms(&self) -> Option<u64> {
        self.busy.as_ref().map(|busy| busy.deadline_ms)
    }

    /// Call with every command line handed to the bridge, before it is sent.
    pub fn sent(&mut self, line: &str, host: &mut dyn Host) {
        let Ok(value) = serde_json::from_str::<Value>(line) else { return };
        let Some(kind) = field(&value, "type") else { return };
        if NEW_WORK.contains(&kind) {
            self.restore(host);
            self.confirm = None;
            self.remote = None;
            // After a stop nothing runs: a busy the bridge sent before it heard the stop is refused.
            self.running = if kind == "stop" { None } else { field(&value, "task").map(str::to_string) };
        } else if kind == "answer" {
            let asked = (field(&value, "task"), field(&value, "id"));
            if self.confirm.as_ref().is_some_and(|(t, i)| asked == (Some(t.as_str()), Some(i.as_str()))) {
                self.confirm = None;
            }
        }
    }

    /// The task just started (`sent` has seen its command) came from another agent over the remote door.
    pub fn started_remotely(&mut self, task: &str) {
        if self.running.as_deref() == Some(task) {
            self.remote = Some(task.to_string());
        }
    }

    /// Esc has been let go for a step of `task` that presses keys: the bridge hears `keys_ready`, except while the
    /// agreement holds Esc as the stop key.
    pub fn keys_let_go(&self, task: &str, host: &mut dyn Host) {
        if self.busy.is_none() {
            host.send(&key_hold::ready_command(task));
        }
    }

    /// Esc was pressed. While the bar lets clicks through, one press stops: the bar is put back and the bridge told
    /// to stop here, without waiting for the overlay's page. Otherwise `press_twice` decides. True when the overlay
    /// should hear `stop`.
    pub fn esc_pressed(&mut self, press_twice: impl FnOnce() -> bool, host: &mut dyn Host) -> bool {
        let Some(task) = self.busy.as_ref().map(|busy| busy.task.clone()) else {
            return press_twice();
        };
        let stop = stop_command(&task);
        self.sent(&stop, host);
        host.send(&stop);
        true
    }

    /// A remote client asked for new work (run_task, begin, stop): the agreement is over.
    pub fn remote_instruction(&mut self, host: &mut dyn Host) {
        self.restore(host);
    }

    /// The bridge process exited or its output closed: nothing it agreed to holds any more.
    pub fn bridge_gone(&mut self, host: &mut dyn Host) {
        self.restore(host);
        self.running = None;
        self.remote = None;
        self.confirm = None;
    }

    /// Puts the bar back once the hard cap has passed on the host's clock.
    pub fn tick(&mut self, host: &mut dyn Host) {
        let now = host.clock_ms();
        if self.busy.as_ref().is_some_and(|busy| now >= busy.deadline_ms) {
            host.log("the area agreement outlived its limit; the bar takes clicks again");
            self.restore(host);
        }
    }

    /// Call with every line the bridge writes, before the overlay sees it. `now_ms` is the wall clock, the one the
    /// bridge's `until_ms` is on.
    pub fn received(&mut self, line: &str, now_ms: u64, host: &mut dyn Host) -> Received {
        let Ok(value) = serde_json::from_str::<Value>(line) else {
            return Received::Forward;
        };
        if field(&value, "dir") != Some("event") {
            return Received::Forward;
        }
        let (Some(kind), Some(task)) = (field(&value, "type"), field(&value, "task")) else {
            return Received::Forward;
        };
        if kind == "hands" {
            self.hands(&value, task, now_ms, host);
            return Received::Consumed;
        }
        if RESTORE_ON.contains(&kind) && self.busy.as_ref().is_some_and(|busy| busy.task == task) {
            self.restore(host);
        }
        if kind == "confirm" {
            if let Some(id) = field(&value, "id") {
                self.confirm = Some((task.to_string(), id.to_string()));
            }
        }
        if ENDINGS.contains(&kind) {
            if self.running.as_deref() == Some(task) {
                self.running = None;
            }
            if self.confirm.as_ref().is_some_and(|(t, _)| t == task) {
                self.confirm = None;
            }
        }
        Received::Forward
    }

    fn hands(&mut self, value: &Value, task: &str, now_ms: u64, host: &mut dyn Host) {
        let Some(agreement) = field(value, "agreement") else { return };
        // Any state other than busy is free: a stale or unknown state never leaves the bar unclickable.
        if field(value, "state") != Some("busy") {
            if self.busy.as_ref().is_some_and(|busy| busy.task == task && busy.agreement == agreement) {
                self.restore(host);
            }
            return;
        }
        if let Some(busy) = &self.busy {
            // The same agreement again changes nothing; another one while this holds is refused.
            if busy.task != task || busy.agreement != agreement {
                host.send(&ready_command(task, agreement, false));
            }
            return;
        }
        let ok = self.begin(task, agreement, value.get("until_ms").and_then(Value::as_u64), now_ms, host);
        host.send(&ready_command(task, agreement, ok));
    }

    /// Esc, the pill, then the click-through; on any failure what was done is undone.
    fn begin(&mut self, task: &str, agreement: &str, until_ms: Option<u64>, now_ms: u64, host: &mut dyn Host) -> bool {
        if self.confirm.is_some() {
            host.log("refused an area agreement: a question is on screen");
            return false;
        }
        if self.running.as_deref() != Some(task) {
            host.log("refused an area agreement for a task that is not running");
            return false;
        }
        if self.remote.as_deref() == Some(task) {
            host.log("refused an area agreement for a task another agent started");
            return false;
        }
        if let Err(error) = host.hold_esc() {
            host.log(&format!("refused an area agreement: could not hold Esc: {error}"));
            return false;
        }
        if let Err(error) = host.show(&busy_line(task, agreement)) {
            host.log(&format!("refused an area agreement: could not show the pill: {error}"));
            self.undo_esc(host);
            return false;
        }
        if let Err(error) = host.click_through(true) {
            host.log(&format!("refused an area agreement: the bar cannot let clicks through: {error}"));
            if let Err(error) = host.show(&hands_line(task, "free", agreement).to_string()) {
                host.log(&format!("could not put the pill back: {error}"));
            }
            self.undo_esc(host);
            return false;
        }
        // How long it may hold, from the bridge's wall-clock end; from here on only the forward clock counts.
        let left = until_ms.map_or(CAP_MS, |until| until.saturating_sub(now_ms).saturating_add(GRACE_MS).min(CAP_MS));
        let deadline_ms = host.clock_ms().saturating_add(left);
        self.busy = Some(Busy { task: task.into(), agreement: agreement.into(), deadline_ms });
        host.put_back_at(deadline_ms);
        true
    }

    fn undo_esc(&mut self, host: &mut dyn Host) {
        if let Err(error) = host.release_esc() {
            host.log(&format!("could not let go of Esc: {error}"));
        }
    }

    /// The bar takes clicks again, Esc goes back to what the task wants, and the overlay hears `free`; when any
    /// of that fails, the overlay's `free` carries a notice to show on the pill.
    fn restore(&mut self, host: &mut dyn Host) {
        let Some(busy) = self.busy.take() else { return };
        let mut failures = Vec::new();
        if let Err(error) = host.click_through(false) {
            failures.push(format!("the bar may not take clicks ({error})"));
        }
        if let Err(error) = host.release_esc() {
            failures.push(format!("Esc may still be held ({error})"));
        }
        let mut line = hands_line(&busy.task, "free", &busy.agreement);
        if !failures.is_empty() {
            let message = failures.join("; ");
            host.log(&format!("could not undo the area agreement: {message}"));
            line["notice"] = json!(format!("openSkydive could not be made clickable again: {message}. Restart it if it stays so."));
        }
        if let Err(error) = host.show(&line.to_string()) {
            host.log(&format!("could not tell the overlay the area agreement is over: {error}"));
        }
    }
}

fn busy_line(task: &str, agreement: &str) -> String {
    hands_line(task, "busy", agreement).to_string()
}

#[cfg(test)]
mod tests {
    use super::*;

    #[derive(Default)]
    struct FakeHost {
        /// Every operation, in order.
        calls: Vec<String>,
        esc_fails: bool,
        show_fails: bool,
        through_on_fails: bool,
        through_off_fails: bool,
        esc_held: bool,
        through: bool,
        shown: Vec<Value>,
        sent: Vec<Value>,
        logs: Vec<String>,
        /// The forward-only clock, apart from the wall clock the lines carry.
        clock: u64,
        /// Every time a put-back was arranged for.
        timers: Vec<u64>,
    }

    impl Host for FakeHost {
        fn hold_esc(&mut self) -> Result<(), String> {
            self.calls.push("hold_esc".into());
            if self.esc_fails {
                return Err("taken".into());
            }
            self.esc_held = true;
            Ok(())
        }
        fn release_esc(&mut self) -> Result<(), String> {
            self.calls.push("release_esc".into());
            self.esc_held = false;
            Ok(())
        }
        fn show(&mut self, line: &str) -> Result<(), String> {
            let value: Value = serde_json::from_str(line).unwrap();
            self.calls.push(format!("show {}", value["type"].as_str().unwrap()));
            if self.show_fails {
                return Err("no window".into());
            }
            self.shown.push(value);
            Ok(())
        }
        fn click_through(&mut self, on: bool) -> Result<(), String> {
            self.calls.push(format!("click_through {on}"));
            if (on && self.through_on_fails) || (!on && self.through_off_fails) {
                return Err("refused".into());
            }
            self.through = on;
            Ok(())
        }
        fn send(&mut self, line: &str) {
            self.calls.push("send".into());
            self.sent.push(serde_json::from_str(line).unwrap());
        }
        fn log(&mut self, message: &str) {
            self.logs.push(message.into());
        }
        fn clock_ms(&mut self) -> u64 {
            self.clock
        }
        fn put_back_at(&mut self, at_ms: u64) {
            self.calls.push(format!("put_back_at {at_ms}"));
            self.timers.push(at_ms);
        }
    }

    /// The wall clock the bridge's lines are on.
    const NOW: u64 = 1_000_000;
    /// The host's forward-only clock at the same moment.
    const CLOCK: u64 = 7_000;
    const START: &str = r#"{"dir":"command","type":"start","task":"t1","text":"x","mode":"act"}"#;

    fn busy(task: &str, agreement: &str, until_ms: u64) -> String {
        json!({"dir":"event","type":"hands","task":task,"state":"busy","agreement":agreement,"until_ms":until_ms})
            .to_string()
    }

    fn free(task: &str, agreement: &str) -> String {
        json!({"dir":"event","type":"hands","task":task,"state":"free","agreement":agreement}).to_string()
    }

    fn event(kind: &str) -> String {
        json!({"dir":"event","type":kind,"task":"t1","id":"c1","question":"q","allow":"Allow","reason":"r","detail":"d","summary":"s","steps":1,"resumable":true}).to_string()
    }

    fn running() -> (Hands, FakeHost) {
        let mut hands = Hands::new();
        let mut host = FakeHost { clock: CLOCK, ..FakeHost::default() };
        hands.sent(START, &mut host);
        (hands, host)
    }

    /// A task with an agreement in force; the host's record starts empty.
    fn in_force() -> (Hands, FakeHost) {
        let (mut hands, mut host) = running();
        assert_eq!(hands.received(&busy("t1", "a1", NOW + 30_000), NOW, &mut host), Received::Consumed);
        assert!(hands.is_busy());
        host.calls.clear();
        host.shown.clear();
        host.sent.clear();
        host.timers.clear();
        (hands, host)
    }

    fn ready(ok: bool) -> Value {
        json!({"dir":"command","type":"hands_ready","task":"t1","agreement":"a1","ok":ok})
    }

    fn assert_restored(hands: &Hands, host: &FakeHost) {
        assert!(!hands.is_busy());
        assert!(!host.through && !host.esc_held);
        assert_eq!(host.shown.last().unwrap(), &json!({"dir":"event","type":"hands","task":"t1","state":"free","agreement":"a1"}));
    }

    #[test]
    fn busy_holds_esc_shows_the_pill_lets_clicks_through_and_then_says_ready() {
        let (mut hands, mut host) = running();
        let consumed = hands.received(&busy("t1", "a1", NOW + 30_000), NOW, &mut host);
        assert_eq!(consumed, Received::Consumed);
        let deadline = CLOCK + 30_000 + GRACE_MS;
        assert_eq!(
            host.calls,
            ["hold_esc", "show hands", "click_through true", &format!("put_back_at {deadline}"), "send"]
        );
        assert_eq!(host.shown, [json!({"dir":"event","type":"hands","task":"t1","state":"busy","agreement":"a1"})]);
        assert_eq!(host.sent, [ready(true)]);
        assert!(host.through && host.esc_held && hands.is_busy());
        assert_eq!(hands.deadline_ms(), Some(deadline));
    }

    #[test]
    fn busy_is_refused_while_a_question_is_on_screen() {
        let (mut hands, mut host) = running();
        hands.received(&event("confirm"), NOW, &mut host);
        hands.received(&busy("t1", "a1", NOW + 30_000), NOW, &mut host);
        assert_eq!(host.calls, ["send"]);
        assert_eq!(host.sent, [ready(false)]);
        assert!(!hands.is_busy());
    }

    #[test]
    fn an_answered_question_no_longer_blocks_busy() {
        let (mut hands, mut host) = running();
        hands.received(&event("confirm"), NOW, &mut host);
        hands.sent(r#"{"dir":"command","type":"answer","task":"t1","id":"c1","allow":true}"#, &mut host);
        hands.received(&busy("t1", "a1", NOW + 30_000), NOW, &mut host);
        assert_eq!(host.sent, [ready(true)]);
    }

    #[test]
    fn busy_is_refused_for_a_task_that_is_not_running() {
        let (mut hands, mut host) = running();
        hands.received(&busy("t9", "a1", NOW + 30_000), NOW, &mut host);
        assert_eq!(host.calls, ["send"]);
        assert_eq!(host.sent[0]["ok"], false);
        let mut idle = Hands::new();
        let mut host = FakeHost::default();
        idle.received(&busy("t1", "a1", NOW + 30_000), NOW, &mut host);
        assert_eq!(host.sent, [ready(false)]);
        assert!(!idle.is_busy());
    }

    #[test]
    fn when_esc_cannot_be_held_nothing_changes_and_the_answer_is_no() {
        let (mut hands, mut host) = running();
        host.esc_fails = true;
        hands.received(&busy("t1", "a1", NOW + 30_000), NOW, &mut host);
        assert_eq!(host.calls, ["hold_esc", "send"]);
        assert_eq!(host.sent, [ready(false)]);
        assert!(!hands.is_busy() && !host.through && !host.esc_held && host.shown.is_empty());
    }

    #[test]
    fn when_the_bar_cannot_let_clicks_through_esc_and_the_pill_are_undone_and_the_answer_is_no() {
        let (mut hands, mut host) = running();
        host.through_on_fails = true;
        hands.received(&busy("t1", "a1", NOW + 30_000), NOW, &mut host);
        assert_eq!(
            host.calls,
            ["hold_esc", "show hands", "click_through true", "show hands", "release_esc", "send"]
        );
        assert_eq!(host.shown.last().unwrap()["state"], "free");
        assert_eq!(host.sent, [ready(false)]);
        assert!(!hands.is_busy() && !host.through && !host.esc_held);
    }

    #[test]
    fn when_the_pill_cannot_be_shown_esc_is_let_go_and_the_answer_is_no() {
        let (mut hands, mut host) = running();
        host.show_fails = true;
        hands.received(&busy("t1", "a1", NOW + 30_000), NOW, &mut host);
        assert_eq!(host.calls, ["hold_esc", "show hands", "release_esc", "send"]);
        assert_eq!(host.sent, [ready(false)]);
        assert!(!hands.is_busy() && !host.through && !host.esc_held);
    }

    #[test]
    fn free_for_the_agreement_restores() {
        let (mut hands, mut host) = in_force();
        assert_eq!(hands.received(&free("t1", "a1"), NOW, &mut host), Received::Consumed);
        assert_eq!(host.calls, ["click_through false", "release_esc", "show hands"]);
        assert_restored(&hands, &host);
    }

    #[test]
    fn an_unknown_state_counts_as_free() {
        let (mut hands, mut host) = in_force();
        let line = r#"{"dir":"event","type":"hands","task":"t1","state":"later","agreement":"a1"}"#;
        hands.received(line, NOW, &mut host);
        assert_restored(&hands, &host);
    }

    #[test]
    fn free_for_another_agreement_and_a_second_busy_are_ignored() {
        let (mut hands, mut host) = in_force();
        hands.received(&free("t1", "a2"), NOW, &mut host);
        hands.received(&free("t2", "a1"), NOW, &mut host);
        hands.received(&busy("t1", "a1", NOW + 60_000), NOW, &mut host);
        assert!(host.calls.is_empty(), "{:?}", host.calls);
        assert!(hands.is_busy() && host.sent.is_empty());
        assert_eq!(hands.deadline_ms(), Some(CLOCK + 30_000 + GRACE_MS));
        // Another agreement while this one holds is refused, and this one stays.
        hands.received(&busy("t1", "a2", NOW + 60_000), NOW, &mut host);
        assert_eq!(host.calls, ["send"]);
        assert_eq!(host.sent[0], json!({"dir":"command","type":"hands_ready","task":"t1","agreement":"a2","ok":false}));
        assert!(hands.is_busy());
    }

    #[test]
    fn each_event_that_ends_or_interrupts_the_task_restores_before_it_is_shown() {
        for kind in ["confirm", "failed", "done", "stopped", "paused"] {
            let (mut hands, mut host) = in_force();
            // The caller shows the line once `received` returns; everything to put the bar back came first.
            assert_eq!(hands.received(&event(kind), NOW, &mut host), Received::Forward, "{kind}");
            assert_eq!(host.calls, ["click_through false", "release_esc", "show hands"], "{kind}");
            assert_restored(&hands, &host);
        }
    }

    #[test]
    fn events_of_another_task_or_of_progress_leave_the_agreement_alone() {
        let (mut hands, mut host) = in_force();
        hands.received(r#"{"dir":"event","type":"done","task":"t2","summary":"s","steps":1}"#, NOW, &mut host);
        hands.received(r#"{"dir":"event","type":"step","task":"t1","n":1,"title":"x","dry":false}"#, NOW, &mut host);
        hands.received(r#"{"dir":"event","type":"thinking","task":"t1"}"#, NOW, &mut host);
        hands.received("Traceback", NOW, &mut host);
        assert!(hands.is_busy() && host.calls.is_empty());
    }

    #[test]
    fn the_bridge_going_away_restores() {
        let (mut hands, mut host) = in_force();
        hands.bridge_gone(&mut host);
        assert_restored(&hands, &host);
        // And the task it ran is over: a later busy for it is refused.
        hands.received(&busy("t1", "a2", NOW + 30_000), NOW, &mut host);
        assert_eq!(host.sent.last().unwrap()["ok"], false);
    }

    #[test]
    fn a_new_instruction_restores() {
        for line in [
            r#"{"dir":"command","type":"start","task":"t2","text":"x","mode":"act"}"#,
            r#"{"dir":"command","type":"follow_up","task":"t1","text":"x"}"#,
            r#"{"dir":"command","type":"drive","task":"t2","text":"x","mode":"act"}"#,
            r#"{"dir":"command","type":"stop","task":"t1"}"#,
        ] {
            let (mut hands, mut host) = in_force();
            hands.sent(line, &mut host);
            assert_restored(&hands, &host);
        }
        let (mut hands, mut host) = in_force();
        hands.remote_instruction(&mut host);
        assert_restored(&hands, &host);
    }

    #[test]
    fn other_commands_leave_the_agreement_alone() {
        let (mut hands, mut host) = in_force();
        hands.sent(r#"{"dir":"command","type":"set_mode","mode":"act"}"#, &mut host);
        hands.sent(r#"{"dir":"command","type":"keys_ready","task":"t1"}"#, &mut host);
        assert!(hands.is_busy() && host.calls.is_empty());
    }

    #[test]
    fn the_hard_cap_is_the_agreement_end_plus_grace_or_five_minutes_whichever_is_sooner() {
        let (mut hands, mut host) = running();
        hands.received(&busy("t1", "a1", NOW + 30_000), NOW, &mut host);
        let deadline = CLOCK + 30_000 + GRACE_MS;
        // The put-back is arranged for as the agreement starts.
        assert_eq!(host.timers, [deadline]);
        host.calls.clear();
        host.clock = deadline - 1;
        hands.tick(&mut host);
        assert!(hands.is_busy() && host.calls.is_empty());
        host.clock = deadline;
        hands.tick(&mut host);
        assert_restored(&hands, &host);
        assert!(!host.logs.is_empty());

        let (mut hands, mut host) = running();
        hands.received(&busy("t1", "a1", NOW + 3_600_000), NOW, &mut host);
        assert_eq!(hands.deadline_ms(), Some(CLOCK + CAP_MS));
        assert_eq!(host.timers, [CLOCK + CAP_MS]);
        host.clock = CLOCK + CAP_MS;
        hands.tick(&mut host);
        assert!(!hands.is_busy() && !host.through);

        let (mut hands, mut host) = running();
        hands.received(r#"{"dir":"event","type":"hands","task":"t1","state":"busy","agreement":"a1"}"#, NOW, &mut host);
        assert_eq!(hands.deadline_ms(), Some(CLOCK + CAP_MS));
    }

    #[test]
    fn the_hard_cap_holds_on_the_forward_clock_whatever_the_wall_clock_does() {
        // The core's wall clock reads an hour behind the bridge's: the agreement still ends within the cap on the
        // forward clock, not an hour and more later. Once it holds, only the forward clock is read.
        let (mut hands, mut host) = running();
        hands.received(&busy("t1", "a1", NOW + 3_600_000 + 30_000), NOW, &mut host);
        assert_eq!(hands.deadline_ms(), Some(CLOCK + CAP_MS));
        host.clock = CLOCK + CAP_MS;
        hands.tick(&mut host);
        assert!(!hands.is_busy());
        // An end already past on the wall clock leaves only the grace.
        let (mut hands, mut host) = running();
        hands.received(&busy("t1", "a1", NOW - 60_000), NOW, &mut host);
        assert_eq!(hands.deadline_ms(), Some(CLOCK + GRACE_MS));
    }

    #[test]
    fn a_put_back_arranged_for_an_earlier_agreement_leaves_a_later_one_alone() {
        let (mut hands, mut host) = in_force();
        hands.received(&free("t1", "a1"), NOW, &mut host);
        host.clock += 1_000;
        hands.received(&busy("t1", "a2", NOW + 31_000), NOW + 1_000, &mut host);
        // The first agreement's put-back comes now: the second has a later one of its own.
        host.clock = CLOCK + 30_000 + GRACE_MS;
        hands.tick(&mut host);
        assert!(hands.is_busy());
        assert_eq!(host.timers.last(), Some(&(CLOCK + 1_000 + 30_000 + GRACE_MS)));
    }

    #[test]
    fn esc_while_busy_puts_the_bar_back_then_tells_the_bridge_to_stop_with_one_press() {
        let (mut hands, mut host) = in_force();
        let mut asked = false;
        assert!(hands.esc_pressed(|| { asked = true; false }, &mut host));
        assert!(!asked, "one press is enough while the bar lets clicks through");
        assert_eq!(host.calls, ["click_through false", "release_esc", "show hands", "send"]);
        assert_eq!(host.sent, [json!({"dir":"command","type":"stop","task":"t1"})]);
        assert_restored(&hands, &host);
        // The task is told to stop: a busy for it is refused from now on.
        hands.received(&busy("t1", "a2", NOW + 30_000), NOW, &mut host);
        assert_eq!(host.sent.last().unwrap()["ok"], false);
    }

    #[test]
    fn esc_while_not_busy_is_up_to_the_press_twice_rule() {
        let (mut hands, mut host) = running();
        assert!(!hands.esc_pressed(|| false, &mut host));
        assert!(hands.esc_pressed(|| true, &mut host));
        assert!(host.calls.is_empty() && host.sent.is_empty());
    }

    #[test]
    fn a_busy_sent_before_the_stop_arrives_after_it_and_is_refused() {
        let (mut hands, mut host) = running();
        hands.sent(r#"{"dir":"command","type":"stop","task":"t1"}"#, &mut host);
        hands.received(&busy("t1", "a1", NOW + 30_000), NOW, &mut host);
        assert_eq!(host.calls, ["send"]);
        assert_eq!(host.sent, [ready(false)]);
        assert!(!hands.is_busy());
    }

    #[test]
    fn a_task_another_agent_started_gets_no_area_agreement() {
        let (mut hands, mut host) = running();
        hands.started_remotely("t1");
        hands.received(&busy("t1", "a1", NOW + 30_000), NOW, &mut host);
        assert_eq!(host.calls, ["send"]);
        assert_eq!(host.sent, [ready(false)]);
        // A task started here afterwards may have one.
        hands.sent(r#"{"dir":"command","type":"start","task":"t2","text":"x","mode":"act"}"#, &mut host);
        hands.received(&busy("t2", "a2", NOW + 30_000), NOW, &mut host);
        assert!(hands.is_busy());
        // Naming a task that is not the running one marks nothing.
        let (mut hands, mut host) = running();
        hands.started_remotely("t9");
        hands.received(&busy("t1", "a1", NOW + 30_000), NOW, &mut host);
        assert!(hands.is_busy());
    }

    #[test]
    fn the_overlays_page_cannot_send_hands_ready() {
        assert!(!webview_may_send(&ready_command("t1", "a1", true)));
        assert!(!webview_may_send(r#"{"type":"hands_ready","task":"t1","agreement":"a1","ok":false}"#));
        for line in [START, r#"{"dir":"command","type":"stop","task":"t1"}"#, r#"{"dir":"command","type":"keys_ready","task":"t1"}"#, "not json"] {
            assert!(webview_may_send(line), "{line}");
        }
    }

    #[test]
    fn the_exit_hook_puts_the_bar_back_where_it_is_run() {
        let state = Arc::new(std::sync::Mutex::new(in_force()));
        let runs = Arc::new(std::sync::atomic::AtomicUsize::new(0));
        let (shared, counted) = (state.clone(), runs.clone());
        let on_main: OnMain = Arc::new(move |act| {
            counted.fetch_add(1, std::sync::atomic::Ordering::SeqCst);
            let mut guard = shared.lock().unwrap();
            let (hands, host) = &mut *guard;
            act(hands, host);
        });
        let hook = exit_hook(on_main);
        hook();
        assert_eq!(runs.load(std::sync::atomic::Ordering::SeqCst), 1);
        let guard = state.lock().unwrap();
        assert_restored(&guard.0, &guard.1);
    }

    /// An `OnMain` that runs each action at once on `state`, and counts the runs.
    fn run_here(state: &Arc<std::sync::Mutex<(Hands, FakeHost)>>) -> (OnMain, Arc<std::sync::atomic::AtomicUsize>) {
        let runs = Arc::new(std::sync::atomic::AtomicUsize::new(0));
        let (shared, counted) = (state.clone(), runs.clone());
        let on_main: OnMain = Arc::new(move |act| {
            counted.fetch_add(1, std::sync::atomic::Ordering::SeqCst);
            let mut guard = shared.lock().unwrap();
            let (hands, host) = &mut *guard;
            act(hands, host);
        });
        (on_main, runs)
    }

    #[test]
    fn the_agent_puts_the_bar_back_when_its_bridge_exits() {
        let state = Arc::new(std::sync::Mutex::new(in_force()));
        let (on_main, runs) = run_here(&state);
        let (tx, exits) = std::sync::mpsc::channel();
        let tx = std::sync::Mutex::new(tx);
        let counting: OnMain = Arc::new(move |act| {
            on_main(act);
            tx.lock().unwrap().send(()).unwrap();
        });
        let invocation = || Invocation {
            program: "/bin/sh".into(),
            args: vec!["-c".into(), "read line; exit 0".into()],
            cwd: "/".into(),
            env: vec![],
        };
        let agent = new_agent(invocation, Arc::new(|_| {}), counting);
        agent.send(r#"{"dir":"command","type":"set_mode","mode":"act"}"#);
        exits.recv_timeout(std::time::Duration::from_secs(5)).unwrap();
        assert_eq!(runs.load(std::sync::atomic::Ordering::SeqCst), 1);
        let guard = state.lock().unwrap();
        assert_restored(&guard.0, &guard.1);
    }

    #[test]
    fn the_overlays_page_cannot_send_hands_ready_through_the_core() {
        let state = Arc::new(std::sync::Mutex::new(in_force()));
        let (on_main, runs) = run_here(&state);
        let passed = from_webview::<()>(ready_command("t1", "a1", true), || panic!("not a start"), &on_main);
        assert!(passed.is_none());
        assert_eq!(runs.load(std::sync::atomic::Ordering::SeqCst), 0);
        assert!(state.lock().unwrap().0.is_busy());
    }

    #[test]
    fn a_line_from_the_overlays_page_reaches_the_agreement_before_the_bridge() {
        let state = Arc::new(std::sync::Mutex::new(in_force()));
        let (on_main, runs) = run_here(&state);
        let stop = r#"{"dir":"command","type":"stop","task":"t1"}"#;
        let passed = from_webview::<()>(stop.into(), || panic!("a stop answers no request"), &on_main).unwrap();
        assert_eq!(passed.line, stop);
        assert!(passed.remote.is_none());
        assert_eq!(runs.load(std::sync::atomic::Ordering::SeqCst), 1);
        let guard = state.lock().unwrap();
        assert_restored(&guard.0, &guard.1);
    }

    #[test]
    fn a_task_the_overlay_starts_for_another_agent_gets_no_area_agreement() {
        let state = Arc::new(std::sync::Mutex::new((Hands::new(), FakeHost { clock: CLOCK, ..FakeHost::default() })));
        let (on_main, _) = run_here(&state);
        let passed = from_webview(START.into(), || Some("reply"), &on_main).unwrap();
        assert_eq!(passed.remote, Some(("t1".to_string(), "reply")));
        let mut guard = state.lock().unwrap();
        let (hands, host) = &mut *guard;
        hands.received(&busy("t1", "a1", NOW + 30_000), NOW, host);
        assert!(!hands.is_busy());
        assert_eq!(host.sent, [ready(false)]);
        drop(guard);
        // With no request waiting, the same start may have one.
        let state = Arc::new(std::sync::Mutex::new((Hands::new(), FakeHost { clock: CLOCK, ..FakeHost::default() })));
        let (on_main, _) = run_here(&state);
        let passed = from_webview::<()>(START.into(), || None, &on_main).unwrap();
        assert!(passed.remote.is_none());
        let mut guard = state.lock().unwrap();
        let (hands, host) = &mut *guard;
        hands.received(&busy("t1", "a1", NOW + 30_000), NOW, host);
        assert!(hands.is_busy());
    }

    #[test]
    fn keys_ready_is_sent_unless_the_agreement_holds_esc() {
        let (hands, mut host) = running();
        hands.keys_let_go("t1", &mut host);
        assert_eq!(host.sent, [json!({"dir":"command","type":"keys_ready","task":"t1"})]);
        let (hands, mut host) = in_force();
        hands.keys_let_go("t1", &mut host);
        assert!(host.calls.is_empty());
    }

    #[test]
    fn a_failed_restore_shows_a_notice_on_the_pill_and_is_logged() {
        let (mut hands, mut host) = in_force();
        host.through_off_fails = true;
        hands.received(&free("t1", "a1"), NOW, &mut host);
        assert!(!hands.is_busy());
        let shown = host.shown.last().unwrap();
        assert_eq!(shown["state"], "free");
        assert!(shown["notice"].as_str().unwrap().contains("could not be made clickable again"));
        assert!(host.logs.iter().any(|log| log.contains("could not undo")));
        // Esc was still let go.
        assert!(!host.esc_held);
    }

    #[test]
    fn the_lines_it_acts_on_are_told_apart_from_the_rest() {
        for kind in ["confirm", "failed", "done", "stopped", "paused"] {
            assert!(concerns(&event(kind)), "{kind}");
        }
        assert!(concerns(&busy("t1", "a1", NOW)) && concerns(&free("t1", "a1")));
        for line in [
            r#"{"dir":"event","type":"step","task":"t1","n":1,"title":"x","dry":false}"#,
            r#"{"dir":"command","type":"hands_ready","task":"t1","agreement":"a1","ok":true}"#,
            "not json",
        ] {
            assert!(!concerns(line), "{line}");
        }
    }

    #[test]
    fn the_ready_command_matches_the_protocol() {
        let value: Value = serde_json::from_str(&ready_command("t1", "a1", true)).unwrap();
        assert_eq!(value, ready(true));
    }
}
