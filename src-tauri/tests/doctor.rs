//! The setup report, and the built app binary run with `--doctor` and a stand-in Python in a checkout's `.venv`.

use std::ffi::OsString;

use openskydive_lib::doctor::*;
use openskydive_lib::keys::KeySource;
use openskydive_lib::model_ref::ModelRef;
use openskydive_lib::permissions::Permissions;

fn words(words: &[&str]) -> Vec<OsString> {
    words.iter().map(OsString::from).collect()
}

fn model(provider: &str) -> ModelRef {
    ModelRef {
        provider: provider.into(),
        model: "some/model".into(),
    }
}

fn clean() -> Probe {
    Probe {
        runtime: None,
        model: None,
        ping: None,
    }
}

fn facts() -> Facts {
    Facts {
        desktop: Desktop::MacOs(Ok(Permissions::ALL)),
        model: model("openrouter"),
        key: Some(("OPENROUTER_API_KEY", Some(KeySource::Keychain))),
        probe: Ok(clean()),
        ping_asked: false,
        checkout: false,
    }
}

fn statuses(facts: &Facts) -> Vec<(Status, String)> {
    lines(facts).into_iter().map(|l| (l.status, l.text)).collect()
}

fn fixes(facts: &Facts) -> Vec<String> {
    lines(facts).into_iter().filter_map(|l| l.fix).collect()
}

#[test]
fn only_the_doctor_flag_starts_the_check_and_ping_is_opt_in() {
    assert_eq!(options(&words(&["--doctor"])), Some(Ok(Options::default())));
    assert_eq!(
        options(&words(&["--doctor", "--ping"])),
        Some(Ok(Options { ping: true, json: false }))
    );
    assert_eq!(options(&words(&["--mcp"])), None);
    assert_eq!(options(&[]), None);
}

#[test]
fn json_is_opt_in_and_combines_with_ping_in_either_order() {
    assert_eq!(
        options(&words(&["--doctor", "--json"])),
        Some(Ok(Options { ping: false, json: true }))
    );
    let both = Some(Ok(Options { ping: true, json: true }));
    assert_eq!(options(&words(&["--doctor", "--ping", "--json"])), both);
    assert_eq!(options(&words(&["--doctor", "--json", "--ping"])), both);
}

#[test]
fn anything_else_after_the_flag_is_refused_with_the_usage() {
    for arguments in [
        vec!["--doctor", "--pong"],
        vec!["--doctor", "--json", "--json"],
        vec!["--doctor", "--ping", "--ping"],
        vec!["--doctor", "--json", "--pong"],
    ] {
        let Some(Err(message)) = options(&words(&arguments)) else {
            panic!("expected a refusal for {arguments:?}");
        };
        assert!(message.contains("--doctor --ping --json"), "{message}");
    }
}

#[test]
fn wayland_is_found_by_session_type_or_by_its_display_even_beside_xwayland() {
    assert_eq!(linux_session(Some("wayland"), None, None), LinuxSession::Wayland);
    assert_eq!(linux_session(Some("x11"), Some("wayland-0"), Some(":0")), LinuxSession::Wayland);
    assert_eq!(linux_session(Some("x11"), Some(""), Some(":0")), LinuxSession::X11);
    assert_eq!(linux_session(None, None, Some("")), LinuxSession::NoDisplay);
}

#[test]
fn a_complete_setup_passes_and_names_where_the_key_was_found_without_its_value() {
    let lines = lines(&facts());
    let (text, healthy) = report(&lines, false);
    assert!(healthy);
    assert!(lines.iter().all(|l| l.status == Status::Ok), "{text}");
    assert!(text.contains("ok       Model key: OPENROUTER_API_KEY found in the keychain"), "{text}");
    assert!(text.contains("ok       Model: openrouter/some/model"), "{text}");
    assert!(text.contains("Everything openSkydive needs is in place."), "{text}");
    assert!(text.contains("Add --ping"), "{text}");
    assert!(!text.contains("To fix"), "{text}");
}

#[test]
fn the_json_report_is_one_object_with_the_same_checks_and_fixes_as_the_text() {
    let facts = Facts {
        desktop: Desktop::Linux(LinuxSession::NoDisplay),
        key: Some(("OPENROUTER_API_KEY", None)),
        ..facts()
    };
    let checks = lines(&facts);
    let (text, healthy) = json_report(&checks);
    assert!(!healthy);
    assert_eq!(report(&checks, false).1, healthy);
    assert_eq!(text.lines().count(), 1, "{text}");
    let parsed: serde_json::Value = serde_json::from_str(&text).unwrap();
    assert_eq!(parsed["healthy"], false);
    let reported = parsed["checks"].as_array().unwrap();
    assert_eq!(reported.len(), checks.len());
    for (reported, check) in reported.iter().zip(&checks) {
        assert_eq!(reported["name"], check.name);
        assert_eq!(reported["text"], check.text);
        assert_eq!(reported["fix"], serde_json::json!(check.fix));
    }
    let names: Vec<&str> = reported.iter().map(|check| check["name"].as_str().unwrap()).collect();
    assert_eq!(names, ["desktop_session", "model", "model_key", "agent_runtime"]);
    let statuses: Vec<&str> = reported.iter().map(|check| check["status"].as_str().unwrap()).collect();
    assert_eq!(statuses, ["warn", "ok", "missing", "ok"]);
    let key = reported.iter().find(|check| check["name"] == "model_key").unwrap();
    assert!(key["text"].as_str().unwrap().contains("OPENROUTER_API_KEY"), "{key}");
    assert!(key["fix"].as_str().unwrap().contains("set the OPENROUTER_API_KEY environment variable"), "{key}");
    assert_eq!(reported[0]["fix"], serde_json::Value::Null);
}

#[test]
fn a_healthy_json_report_says_so() {
    let (text, healthy) = json_report(&lines(&facts()));
    assert!(healthy);
    let parsed: serde_json::Value = serde_json::from_str(&text).unwrap();
    assert_eq!(parsed["healthy"], true);
    let checks = parsed["checks"].as_array().unwrap();
    assert!(checks.iter().all(|check| check["status"] == "ok"), "{text}");
    let names: Vec<&str> = checks.iter().map(|check| check["name"].as_str().unwrap()).collect();
    assert_eq!(
        names,
        ["accessibility_permission", "screen_recording_permission", "model", "model_key", "agent_runtime"]
    );
}

#[test]
fn every_json_check_has_a_stable_name_scripts_can_match_on() {
    let with_ping = Facts {
        ping_asked: true,
        ..facts()
    };
    let (text, _) = json_report(&lines(&with_ping));
    let parsed: serde_json::Value = serde_json::from_str(&text).unwrap();
    let names: Vec<&str> = parsed["checks"]
        .as_array()
        .unwrap()
        .iter()
        .map(|check| check["name"].as_str().unwrap())
        .collect();
    assert_eq!(
        names,
        [
            "accessibility_permission",
            "screen_recording_permission",
            "model",
            "model_key",
            "agent_runtime",
            "model_reply"
        ]
    );
    let unchecked = Facts {
        desktop: Desktop::MacOs(Err("Couldn't check permissions.".into())),
        ..facts()
    };
    assert_eq!(lines(&unchecked)[0].name, "permissions");
}

#[test]
fn each_missing_macos_permission_names_its_settings_page() {
    let facts = Facts {
        desktop: Desktop::MacOs(Ok(Permissions {
            accessibility: false,
            screen: false,
        })),
        ..facts()
    };
    let fixes = fixes(&facts);
    assert!(fixes[0].contains("Privacy & Security → Accessibility"), "{fixes:?}");
    assert!(fixes[1].contains("Privacy & Security → Screen & System Audio Recording"), "{fixes:?}");
    assert!(
        fixes[0].contains("run `tccutil reset Accessibility com.openjiuwen.cua && tccutil reset PostEvent com.openjiuwen.cua`"),
        "{fixes:?}"
    );
    assert!(fixes[1].contains("run `tccutil reset ScreenCapture com.openjiuwen.cua`"), "{fixes:?}");
    assert!(!report(&lines(&facts), false).1);
}

#[test]
fn a_permission_check_that_cannot_run_warns_without_failing() {
    let facts = Facts {
        desktop: Desktop::MacOs(Err("Couldn't check permissions.".into())),
        ..facts()
    };
    assert_eq!(statuses(&facts)[0], (Status::Warn, "Permissions: Couldn't check permissions.".into()));
    assert!(report(&lines(&facts), false).1);
}

#[test]
fn wayland_fails_and_says_how_to_switch_while_x11_passes() {
    let wayland = Facts {
        desktop: Desktop::Linux(LinuxSession::Wayland),
        ..facts()
    };
    assert!(fixes(&wayland)[0].contains("X11 session"));
    assert!(!report(&lines(&wayland), false).1);
    let x11 = Facts {
        desktop: Desktop::Linux(LinuxSession::X11),
        ..facts()
    };
    assert_eq!(statuses(&x11)[0], (Status::Ok, "Desktop session: X11".into()));
}

#[test]
fn windows_has_no_desktop_line() {
    let facts = Facts {
        desktop: Desktop::Windows,
        ..facts()
    };
    assert!(statuses(&facts)[0].1.starts_with("Model:"));
}

#[test]
fn a_missing_key_names_its_variable_and_both_ways_to_add_it() {
    let facts = Facts {
        key: Some(("OPENROUTER_API_KEY", None)),
        ..facts()
    };
    let (text, healthy) = report(&lines(&facts), false);
    assert!(!healthy);
    assert!(text.contains("missing  Model key: OPENROUTER_API_KEY not found"), "{text}");
    assert!(text.contains("1. Paste a key in the menu bar's Permissions and key…"), "{text}");
    assert!(text.contains("set the OPENROUTER_API_KEY environment variable"), "{text}");
}

#[test]
fn a_key_from_the_environment_says_so_and_a_local_model_needs_none() {
    let from_env = Facts {
        key: Some(("OPENROUTER_API_KEY", Some(KeySource::Environment))),
        ..facts()
    };
    assert!(statuses(&from_env)[3].1.ends_with("found in the environment"));
    let local = Facts {
        model: model("ollama"),
        key: None,
        ..facts()
    };
    assert_eq!(statuses(&local)[3], (Status::Ok, "Model key: ollama needs none".into()));
}

#[test]
fn a_model_problem_from_the_bridge_is_shown_with_where_to_pick_another() {
    let facts = Facts {
        probe: Ok(Probe {
            model: Some("Set OPENSKYDIVE_API_BASE to use the custom provider.".into()),
            ..clean()
        }),
        ..facts()
    };
    assert_eq!(statuses(&facts)[2].0, Status::Missing);
    assert!(fixes(&facts)[0].contains("Settings → Models"));
}

#[test]
fn a_missing_runtime_points_a_checkout_at_start_sh_and_an_installed_app_at_a_reinstall() {
    let installed = Facts {
        probe: Err("not found at /x/python3".into()),
        ..facts()
    };
    assert_eq!(
        statuses(&installed)[4],
        (Status::Missing, "Agent runtime: not found at /x/python3".into())
    );
    assert!(fixes(&installed)[0].contains("Reinstall"));
    let checkout = Facts {
        probe: Ok(Probe {
            runtime: Some("computer_use_agent does not load".into()),
            ..clean()
        }),
        checkout: true,
        ..facts()
    };
    assert!(fixes(&checkout)[0].contains("scripts/start.sh"));
}

#[test]
fn a_ping_reports_the_answer_or_the_plain_reason_it_failed() {
    let answered = Facts {
        probe: Ok(Probe {
            ping: Some(Ping {
                ok: true,
                reason: String::new(),
            }),
            ..clean()
        }),
        ping_asked: true,
        ..facts()
    };
    let (text, healthy) = report(&lines(&answered), true);
    assert!(healthy && text.contains("ok       Model reply: openrouter/some/model answered"), "{text}");
    assert!(!text.contains("Add --ping"), "{text}");
    let refused = Facts {
        probe: Ok(Probe {
            ping: Some(Ping {
                ok: false,
                reason: "Your model account is out of credits.".into(),
            }),
            ..clean()
        }),
        ping_asked: true,
        ..facts()
    };
    let (text, healthy) = report(&lines(&refused), true);
    assert!(!healthy);
    assert!(text.contains("missing  Model reply: Your model account is out of credits."), "{text}");
    assert!(text.contains("1. Your model account is out of credits."), "{text}");
}

#[test]
fn a_ping_that_could_not_be_tried_warns() {
    let not_set = Facts {
        ping_asked: true,
        ..facts()
    };
    assert_eq!(statuses(&not_set)[5].0, Status::Warn);
    let no_runtime = Facts {
        probe: Err("not found".into()),
        ping_asked: true,
        ..facts()
    };
    assert!(statuses(&no_runtime)[5].1.contains("runtime did not start"));
}

#[test]
fn the_probe_line_is_found_among_other_output() {
    let output = "warning: noise\n{\"runtime\":null,\"model\":null,\"ping\":{\"ok\":true,\"reason\":\"\"}}\n";
    assert_eq!(
        parse_probe(output),
        Some(Probe {
            ping: Some(Ping {
                ok: true,
                reason: String::new()
            }),
            ..clean()
        })
    );
    assert_eq!(parse_probe("Traceback (most recent call last):"), None);
}

#[cfg(unix)]
mod common;

#[cfg(unix)]
mod binary {
    use super::common::write_script;
    use std::path::Path;
    use std::process::{Command, Output};

    const APP: &str = env!("CARGO_BIN_EXE_openskydive");
    const GRANTED: &str = r#"{"accessibility":true,"input":true,"screenCapture":true}"#;

    /// A bridge whose Python answers the permission check and, for the probe, records what it was given.
    fn bridge(probe: &str) -> tempfile::TempDir {
        let dir = tempfile::tempdir().unwrap();
        let bin = dir.path().join(".venv").join("bin");
        std::fs::create_dir_all(&bin).unwrap();
        let seen = dir.path().join("seen");
        let script = format!(
            "#!/bin/sh\ncase \"$*\" in\n*openskydive_bridge.doctor*)\n  \
             echo \"$* $OPENSKYDIVE_PROVIDER $OPENSKYDIVE_MODEL ${{OPENROUTER_API_KEY:+key}}\" > '{}'\n  \
             echo '{probe}';;\n*) echo '{GRANTED}';;\nesac\n",
            seen.display()
        );
        write_script(&bin.join("python"), &script);
        dir
    }

    fn doctor(bridge: &Path, arguments: &[&str]) -> Output {
        let home = bridge.join("home");
        std::fs::create_dir_all(&home).unwrap();
        std::fs::write(
            home.join("settings.json"),
            r#"{"model":{"provider":"openrouter","model":"a/b"}}"#,
        )
        .unwrap();
        Command::new(APP)
            .args(arguments)
            .env("OPENSKYDIVE_BRIDGE_DIR", bridge)
            .env("OPENSKYDIVE_HOME", &home)
            .env("OPENROUTER_API_KEY", "sk-never-printed")
            .output()
            .unwrap()
    }

    #[test]
    fn a_complete_setup_exits_zero_and_hands_the_probe_the_chosen_model_and_key() {
        let bridge = bridge(r#"{"runtime":null,"model":null,"ping":{"ok":true,"reason":""}}"#);
        let output = doctor(bridge.path(), &["--doctor", "--ping"]);
        let text = String::from_utf8(output.stdout).unwrap();
        assert_eq!(output.status.code(), Some(0), "{text}");
        assert!(text.contains("ok       Model: openrouter/a/b"), "{text}");
        assert!(text.contains("OPENROUTER_API_KEY found in the environment"), "{text}");
        assert!(text.contains("ok       Model reply: openrouter/a/b answered"), "{text}");
        assert!(!text.contains("sk-never-printed"), "{text}");
        let seen = std::fs::read_to_string(bridge.path().join("seen")).unwrap();
        assert_eq!(seen.trim(), "-m openskydive_bridge.doctor --ping openrouter a/b key");
    }

    #[test]
    fn a_missing_runtime_exits_non_zero_with_a_numbered_fix() {
        let bridge = bridge(r#"{"runtime":"computer_use_agent does not load","model":null,"ping":null}"#);
        let output = doctor(bridge.path(), &["--doctor"]);
        let text = String::from_utf8(output.stdout).unwrap();
        assert_eq!(output.status.code(), Some(1), "{text}");
        assert!(text.contains("missing  Agent runtime: computer_use_agent does not load"), "{text}");
        assert!(text.contains("1. Run scripts/start.sh once to set up the agent."), "{text}");
    }

    #[test]
    fn a_bridge_without_python_is_a_missing_runtime() {
        let bridge = tempfile::tempdir().unwrap();
        let output = doctor(bridge.path(), &["--doctor"]);
        let text = String::from_utf8(output.stdout).unwrap();
        assert_eq!(output.status.code(), Some(1), "{text}");
        assert!(text.contains("missing  Agent runtime: not found or not working at"), "{text}");
        assert!(text.contains("Reinstall openSkydive"), "{text}");
    }

    #[test]
    fn json_prints_one_object_exits_zero_and_never_prints_the_key() {
        let bridge = bridge(r#"{"runtime":null,"model":null,"ping":{"ok":true,"reason":""}}"#);
        let output = doctor(bridge.path(), &["--doctor", "--json", "--ping"]);
        let text = String::from_utf8(output.stdout).unwrap();
        assert_eq!(output.status.code(), Some(0), "{text}");
        assert_eq!(text.lines().count(), 1, "{text}");
        assert!(!text.contains("sk-never-printed"), "{text}");
        let parsed: serde_json::Value = serde_json::from_str(&text).unwrap();
        assert_eq!(parsed["healthy"], true);
        let checks = parsed["checks"].as_array().unwrap();
        assert!(checks.iter().all(|check| check["status"] != "missing"), "{text}");
        assert!(
            checks.iter().all(|check| check["name"].as_str().is_some_and(|name| !name.is_empty())),
            "{text}"
        );
        let key = checks.iter().find(|check| check["name"] == "model_key").unwrap();
        assert_eq!(key["text"], "Model key: OPENROUTER_API_KEY found in the environment");
        let reply = checks.iter().find(|check| check["name"] == "model_reply").unwrap();
        assert_eq!(reply["text"], "Model reply: openrouter/a/b answered");
        let seen = std::fs::read_to_string(bridge.path().join("seen")).unwrap();
        assert_eq!(seen.trim(), "-m openskydive_bridge.doctor --ping openrouter a/b key");
    }

    #[test]
    fn json_exits_non_zero_with_the_fix_when_something_is_missing() {
        let bridge = bridge(r#"{"runtime":"computer_use_agent does not load","model":null,"ping":null}"#);
        let output = doctor(bridge.path(), &["--doctor", "--json"]);
        let text = String::from_utf8(output.stdout).unwrap();
        assert_eq!(output.status.code(), Some(1), "{text}");
        assert!(!text.contains("sk-never-printed"), "{text}");
        let parsed: serde_json::Value = serde_json::from_str(&text).unwrap();
        assert_eq!(parsed["healthy"], false);
        let runtime = parsed["checks"]
            .as_array()
            .unwrap()
            .iter()
            .find(|check| check["name"] == "agent_runtime")
            .unwrap();
        assert_eq!(runtime["status"], "missing");
        assert_eq!(runtime["text"], "Agent runtime: computer_use_agent does not load");
        assert_eq!(runtime["fix"], "Run scripts/start.sh once to set up the agent.");
    }

    #[test]
    fn an_unknown_argument_exits_with_the_usage() {
        let bridge = bridge("{}");
        let output = doctor(bridge.path(), &["--doctor", "--pong"]);
        assert_eq!(output.status.code(), Some(2));
        assert!(String::from_utf8(output.stderr).unwrap().contains("--doctor --ping"));
    }
}
