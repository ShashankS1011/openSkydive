//! `openSkydive --doctor [--ping] [--json]` says what the agent needs, what is missing and how to fix it.
//! The bridge's Python reports on the runtime, the model settings and the ping; this module reads the rest.

use std::ffi::OsString;
use std::fmt::Write as _;
use std::path::Path;
use std::time::Duration;

use serde::Deserialize;

use crate::backend::Invocation;
use crate::keys::{self, key_variable, KeySource, SystemVault};
use crate::login_env;
use crate::mcp_mode::after_flag;
use crate::model_ref::ModelRef;
use crate::permissions::{self, tcc_services, Permission, Permissions, HELPER_BUNDLE};

const FLAG: &str = "--doctor";
const PING: &str = "--ping";
const JSON: &str = "--json";
/// The probe imports every module of the agent, about 16 s warm on Windows; a cold start was not measured.
/// With `--ping` it waits up to 20 s for the model.
const PROBE_TIMEOUT: Duration = Duration::from_secs(90);
const HELPER_APP: &str = "Jiuwen CUA";

/// What `--doctor` was asked to do: ping the model, and print JSON instead of the text report.
#[derive(Debug, Clone, Copy, Default, PartialEq, Eq)]
pub struct Options {
    pub ping: bool,
    pub json: bool,
}

/// The options asked for, when the command line starts with `--doctor`.
pub fn options(command_line: &[OsString]) -> Option<Result<Options, String>> {
    let arguments = after_flag(FLAG, command_line)?;
    Some(match arguments {
        Ok(arguments) => {
            let mut asked = Options::default();
            for argument in &arguments {
                let slot = match argument.as_str() {
                    PING => &mut asked.ping,
                    JSON => &mut asked.json,
                    _ => return Some(Err(usage(&arguments))),
                };
                if *slot {
                    return Some(Err(usage(&arguments)));
                }
                *slot = true;
            }
            Ok(asked)
        }
        Err(bad) => Err(format!("this argument is not valid Unicode: {bad:?}")),
    })
}

fn usage(arguments: &[String]) -> String {
    format!("unknown arguments {arguments:?}. Use {FLAG}, {FLAG} {PING}, {FLAG} {JSON}, or {FLAG} {PING} {JSON}.")
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub enum LinuxSession {
    X11,
    Wayland,
    NoDisplay,
}

/// The session the agent would run in, judged as `scripts/start.sh` does.
pub fn linux_session(session_type: Option<&str>, wayland_display: Option<&str>, display: Option<&str>) -> LinuxSession {
    let set = |value: Option<&str>| value.is_some_and(|v| !v.is_empty());
    if session_type == Some("wayland") || set(wayland_display) {
        LinuxSession::Wayland
    } else if set(display) {
        LinuxSession::X11
    } else {
        LinuxSession::NoDisplay
    }
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub enum Desktop {
    MacOs(Result<Permissions, String>),
    Linux(LinuxSession),
    Windows,
}

#[derive(Debug, Clone, PartialEq, Eq, Deserialize)]
pub struct Ping {
    pub ok: bool,
    pub reason: String,
}

/// What the bridge's Python found: each field is a problem in plain words, or none.
#[derive(Debug, Clone, PartialEq, Eq, Deserialize)]
pub struct Probe {
    pub runtime: Option<String>,
    pub model: Option<String>,
    pub ping: Option<Ping>,
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Facts {
    pub desktop: Desktop,
    pub model: ModelRef,
    /// The variable the provider's key lives in, and where it was found.
    pub key: Option<(&'static str, Option<KeySource>)>,
    /// The probe's answer, or why it could not run.
    pub probe: Result<Probe, String>,
    pub ping_asked: bool,
    /// A checkout sets the runtime up with `scripts/start.sh`; an installed app brings its own.
    pub checkout: bool,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Status {
    Ok,
    Missing,
    Warn,
}

impl Status {
    fn name(self) -> &'static str {
        match self {
            Status::Ok => "ok",
            Status::Missing => "missing",
            Status::Warn => "warn",
        }
    }
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Line {
    /// A stable name scripts can match on, whatever the wording of `text` becomes.
    pub name: &'static str,
    pub status: Status,
    pub text: String,
    pub fix: Option<String>,
}

fn line(name: &'static str, status: Status, text: String, fix: Option<String>) -> Line {
    Line { name, status, text, fix }
}

fn permission(name: &'static str, label: &str, granted: bool, pane: &str, which: Permission) -> Line {
    if granted {
        return line(name, Status::Ok, format!("{label}: on for the agent's helper, {HELPER_APP}"), None);
    }
    let reset: Vec<String> = tcc_services(which)
        .iter()
        .map(|service| format!("tccutil reset {service} {HELPER_BUNDLE}"))
        .collect();
    let fix = format!(
        "Open System Settings → Privacy & Security → {pane} and turn on {HELPER_APP}. \
         The menu bar's Permissions and key… opens it for you. If it is already on, it may belong to \
         another copy of {HELPER_APP}: run `{}`, then turn it on again.",
        reset.join(" && ")
    );
    line(name, Status::Missing, format!("{label}: off for the agent's helper, {HELPER_APP}"), Some(fix))
}

fn desktop_lines(desktop: &Desktop) -> Vec<Line> {
    match desktop {
        Desktop::MacOs(Ok(granted)) => vec![
            permission(
                "accessibility_permission",
                "Accessibility",
                granted.accessibility,
                "Accessibility",
                Permission::Accessibility,
            ),
            permission(
                "screen_recording_permission",
                "Screen Recording",
                granted.screen,
                "Screen & System Audio Recording",
                Permission::Screen,
            ),
        ],
        Desktop::MacOs(Err(error)) => vec![line("permissions", Status::Warn, format!("Permissions: {error}"), None)],
        Desktop::Linux(LinuxSession::X11) => {
            vec![line("desktop_session", Status::Ok, "Desktop session: X11".into(), None)]
        }
        Desktop::Linux(LinuxSession::Wayland) => vec![line(
            "desktop_session",
            Status::Missing,
            "Desktop session: Wayland, where the agent can't take screenshots, click or type".into(),
            Some("Log out and pick an X11 session (\"GNOME on Xorg\" or \"Plasma (X11)\") at the login screen.".into()),
        )],
        Desktop::Linux(LinuxSession::NoDisplay) => {
            vec![line(
                "desktop_session",
                Status::Warn,
                "Desktop session: no display found in this terminal".into(),
                None,
            )]
        }
        Desktop::Windows => vec![],
    }
}

fn model_line(model: &ModelRef, probe: &Result<Probe, String>) -> Line {
    match probe.as_ref().ok().and_then(|p| p.model.as_ref()) {
        Some(problem) => line(
            "model",
            Status::Missing,
            format!("Model: {model}: {problem}"),
            Some("Pick a model in Settings → Models.".into()),
        ),
        None => line("model", Status::Ok, format!("Model: {model}"), None),
    }
}

fn key_line(provider: &str, key: Option<(&str, Option<KeySource>)>) -> Line {
    match key {
        None => line("model_key", Status::Ok, format!("Model key: {provider} needs none"), None),
        Some((variable, Some(KeySource::Environment))) => {
            line("model_key", Status::Ok, format!("Model key: {variable} found in the environment"), None)
        }
        Some((variable, Some(KeySource::Keychain))) => {
            line("model_key", Status::Ok, format!("Model key: {variable} found in the keychain"), None)
        }
        Some((variable, None)) => line(
            "model_key",
            Status::Missing,
            format!("Model key: {variable} not found in the keychain or the environment"),
            Some(format!(
                "Paste a key in the menu bar's Permissions and key…, or set the {variable} environment variable."
            )),
        ),
    }
}

fn runtime_line(probe: &Result<Probe, String>, checkout: bool) -> Line {
    let problem = match probe {
        Err(error) => Some(error.clone()),
        Ok(found) => found.runtime.clone(),
    };
    let fix = if checkout {
        "Run scripts/start.sh once to set up the agent."
    } else {
        "Reinstall openSkydive from the latest release."
    };
    match problem {
        Some(problem) => line("agent_runtime", Status::Missing, format!("Agent runtime: {problem}"), Some(fix.into())),
        None => line("agent_runtime", Status::Ok, "Agent runtime: ready".into(), None),
    }
}

fn ping_line(model: &ModelRef, probe: &Result<Probe, String>) -> Line {
    if model.is_demo() {
        return line("model_reply", Status::Ok, "Model reply: not tried; Demo runs no model".into(), None);
    }
    match probe.as_ref().map(|p| p.ping.as_ref()) {
        Err(_) => line(
            "model_reply",
            Status::Warn,
            "Model reply: not tried, the agent runtime did not start".into(),
            None,
        ),
        Ok(None) => line(
            "model_reply",
            Status::Warn,
            "Model reply: not tried until the model and its key are set".into(),
            None,
        ),
        Ok(Some(ping)) if ping.ok => line("model_reply", Status::Ok, format!("Model reply: {model} answered"), None),
        Ok(Some(ping)) => line(
            "model_reply",
            Status::Missing,
            format!("Model reply: {}", ping.reason),
            Some(ping.reason.clone()),
        ),
    }
}

/// One line per check, in the order the report prints them.
pub fn lines(facts: &Facts) -> Vec<Line> {
    let mut lines = desktop_lines(&facts.desktop);
    lines.push(model_line(&facts.model, &facts.probe));
    lines.push(key_line(&facts.model.provider, facts.key));
    lines.push(runtime_line(&facts.probe, facts.checkout));
    if facts.ping_asked {
        lines.push(ping_line(&facts.model, &facts.probe));
    }
    lines
}

/// The printed report, and whether everything the agent needs is in place.
pub fn report(lines: &[Line], ping_asked: bool) -> (String, bool) {
    let mut text = String::from("openSkydive setup check\n");
    for check in lines {
        let _ = writeln!(text, "{:<8} {}", check.status.name(), check.text);
    }
    let fixes: Vec<&String> = lines.iter().filter_map(|check| check.fix.as_ref()).collect();
    if fixes.is_empty() {
        text.push_str("\nEverything openSkydive needs is in place.\n");
    } else {
        text.push_str("\nTo fix:\n");
        for (number, fix) in fixes.iter().enumerate() {
            let _ = writeln!(text, "{}. {fix}", number + 1);
        }
    }
    if !ping_asked {
        let _ = writeln!(text, "\nAdd {PING} to send the model one short request.");
    }
    (text, healthy(lines))
}

fn healthy(lines: &[Line]) -> bool {
    lines.iter().all(|check| check.status != Status::Missing)
}

/// The same checks as one JSON object for scripts, and whether everything the agent needs is in place.
/// Built from the same lines as the text report, which never carry a key's value, only its name and source.
pub fn json_report(lines: &[Line]) -> (String, bool) {
    let checks: Vec<serde_json::Value> = lines
        .iter()
        .map(|check| {
            serde_json::json!({
                "name": check.name,
                "status": check.status.name(),
                "text": check.text,
                "fix": check.fix,
            })
        })
        .collect();
    let healthy = healthy(lines);
    let mut text = serde_json::json!({ "healthy": healthy, "checks": checks }).to_string();
    text.push('\n');
    (text, healthy)
}

/// The probe's JSON line, among whatever else the runtime printed.
pub fn parse_probe(output: &str) -> Option<Probe> {
    output.lines().rev().find_map(|line| serde_json::from_str(line).ok())
}

fn desktop(bridge_dir: &Path) -> Desktop {
    if cfg!(target_os = "macos") {
        Desktop::MacOs(permissions::check(bridge_dir))
    } else if cfg!(windows) {
        Desktop::Windows
    } else {
        let var = |name: &str| std::env::var(name).ok();
        let (session, wayland, display) = (var("XDG_SESSION_TYPE"), var("WAYLAND_DISPLAY"), var("DISPLAY"));
        Desktop::Linux(linux_session(session.as_deref(), wayland.as_deref(), display.as_deref()))
    }
}

fn probe(bridge_dir: &Path, model: &ModelRef, key: Option<(&str, String)>, ping: bool) -> Result<Probe, String> {
    let mut invocation = Invocation::doctor(bridge_dir, ping, cfg!(windows));
    invocation.env.extend(model.env());
    invocation.env.extend(key.map(|(variable, value)| (variable.to_string(), value)));
    let missing = || format!("not found or not working at {}", invocation.program.display());
    let output = login_env::output_within(invocation.command(), PROBE_TIMEOUT).ok_or_else(missing)?;
    parse_probe(&output).ok_or_else(missing)
}

/// Checks the setup for `model`, prints the report and returns the exit code this process should end with.
pub fn check(bridge_dir: &Path, model: &ModelRef, asked: Options) -> i32 {
    let variable = key_variable(&model.provider);
    let found = variable.and_then(|name| keys::locate_key(name, &login_env::lookup, &SystemVault));
    let facts = Facts {
        desktop: desktop(bridge_dir),
        model: model.clone(),
        key: variable.map(|name| (name, found.as_ref().map(|(_, source)| *source))),
        probe: probe(bridge_dir, model, variable.zip(found.map(|(value, _)| value)), asked.ping),
        ping_asked: asked.ping,
        checkout: bridge_dir.join(".venv").is_dir(),
    };
    let checks = lines(&facts);
    let (text, healthy) = if asked.json { json_report(&checks) } else { report(&checks, asked.ping) };
    print!("{text}");
    if healthy {
        0
    } else {
        1
    }
}
