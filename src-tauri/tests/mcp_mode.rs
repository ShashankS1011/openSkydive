//! Runs the built app binary as an MCP client would, with a stand-in Python in a checkout's `.venv`.
#![cfg(unix)]

use std::io::{BufRead, BufReader, Write};
use std::path::Path;
use std::process::{Command, Stdio};

mod common;

const APP: &str = env!("CARGO_BIN_EXE_openskydive");

fn bridge_with_python(script: &str) -> tempfile::TempDir {
    let dir = tempfile::tempdir().unwrap();
    let bin = dir.path().join(".venv").join("bin");
    std::fs::create_dir_all(&bin).unwrap();
    let python = bin.join("python");
    common::write_script(&python, &format!("#!/bin/sh\n{script}\n"));
    dir
}

fn app(bridge: &Path, arguments: &[&str]) -> Command {
    let mut command = Command::new(APP);
    command
        .args(arguments)
        .env("OPENSKYDIVE_BRIDGE_DIR", bridge)
        .stdin(Stdio::piped())
        .stdout(Stdio::piped());
    command
}

#[test]
fn the_app_becomes_the_mcp_server_on_the_callers_pipes() {
    let bridge = bridge_with_python(r#"echo "$$ $(pwd -P) $*"; read line; echo "got $line""#);
    let mut child = app(bridge.path(), &["--mcp", "--tools", "drive"]).spawn().unwrap();
    let mut stdout = BufReader::new(child.stdout.take().unwrap());
    let mut first = String::new();
    stdout.read_line(&mut first).unwrap();
    writeln!(child.stdin.take().unwrap(), "{{\"jsonrpc\":\"2.0\"}}").unwrap();
    let mut second = String::new();
    stdout.read_line(&mut second).unwrap();
    let folder = bridge.path().canonicalize().unwrap();
    assert_eq!(
        first.trim(),
        format!("{} {} -m openskydive_bridge.mcp_server --tools drive", child.id(), folder.display())
    );
    assert_eq!(second.trim(), r#"got {"jsonrpc":"2.0"}"#);
    assert!(child.wait().unwrap().success());
}

#[test]
fn the_mcp_servers_exit_code_is_the_apps() {
    let bridge = bridge_with_python("exit 7");
    let status = app(bridge.path(), &["--mcp"]).status().unwrap();
    assert_eq!(status.code(), Some(7));
}

#[test]
fn print_config_prints_this_binarys_entries_without_starting_the_server() {
    // An empty bridge folder: starting the server would fail here, so success means it never started.
    let bridge = tempfile::tempdir().unwrap();
    let output = app(bridge.path(), &["--mcp", "--print-config"]).output().unwrap();
    assert!(output.status.success(), "stderr: {}", String::from_utf8_lossy(&output.stderr));
    assert!(output.stderr.is_empty());
    let printed = String::from_utf8(output.stdout).unwrap();
    let executable = Path::new(APP).canonicalize().unwrap();
    assert!(printed.contains(&format!("claude mcp add openskydive -- {} --mcp", executable.display())), "{printed}");
    assert!(printed.contains("[mcp_servers.openskydive]"), "{printed}");
    assert!(printed.contains("tool_timeout_sec = 600"), "{printed}");
    assert!(printed.contains("\"mcpServers\""), "{printed}");
    assert!(printed.contains(&format!("\"command\": \"{}\"", executable.display())), "{printed}");
}

#[test]
fn print_config_with_other_arguments_ends_with_a_usage_error_without_starting_the_server() {
    // A bridge whose Python would succeed: exit 2 with no output means the server never started.
    let bridge = bridge_with_python("echo started");
    let output = app(bridge.path(), &["--mcp", "--print-config", "--tools", "drive"]).output().unwrap();
    assert_eq!(output.status.code(), Some(2));
    assert!(output.stdout.is_empty(), "stdout: {}", String::from_utf8_lossy(&output.stdout));
    let stderr = String::from_utf8(output.stderr).unwrap();
    assert!(stderr.contains("--print-config takes no other arguments"), "{stderr}");
}

#[test]
fn an_argument_that_is_not_unicode_ends_with_a_usage_error() {
    use std::os::unix::ffi::OsStrExt;
    let bridge = bridge_with_python("exit 0");
    let status = app(bridge.path(), &["--mcp"])
        .arg(std::ffi::OsStr::from_bytes(b"--tools=\xff"))
        .status()
        .unwrap();
    assert_eq!(status.code(), Some(2));
}
