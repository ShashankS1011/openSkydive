//! A local list of finished tasks: what was asked and how it ended. No screenshots.

use std::fs::{self, OpenOptions};
use std::io::{self, Write};
use std::path::PathBuf;

use serde::{Deserialize, Serialize};

#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct HistoryEntry {
    pub at_ms: u64,
    pub request: String,
    pub mode: String,
    /// `done`, `failed` or `stopped`.
    pub outcome: String,
    pub summary: String,
    pub steps: u32,
    /// How long the task took. `None` on entries written before durations were kept,
    /// so an old history file still loads and is written back without the field.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub duration_ms: Option<u64>,
}

pub struct History {
    path: PathBuf,
}

impl History {
    pub fn new(path: PathBuf) -> Self {
        Self { path }
    }
}

impl History {
    pub fn append(&self, entry: &HistoryEntry) -> io::Result<()> {
        if let Some(dir) = self.path.parent() {
            fs::create_dir_all(dir)?;
        }
        let mut file = OpenOptions::new().create(true).append(true).open(&self.path)?;
        writeln!(file, "{}", serde_json::to_string(entry)?)
    }

    /// The most recent entries, newest first.
    pub fn list(&self, limit: usize) -> Vec<HistoryEntry> {
        let text = fs::read_to_string(&self.path).unwrap_or_default();
        text.lines()
            .rev()
            .filter_map(|line| serde_json::from_str(line).ok())
            .take(limit)
            .collect()
    }

    pub fn clear(&self) -> io::Result<()> {
        match fs::remove_file(&self.path) {
            Err(error) if error.kind() != io::ErrorKind::NotFound => Err(error),
            _ => Ok(()),
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn entry(at_ms: u64, request: &str) -> HistoryEntry {
        HistoryEntry {
            at_ms,
            request: request.into(),
            mode: "act".into(),
            outcome: "done".into(),
            summary: "ok".into(),
            steps: 2,
            duration_ms: Some(12_000),
        }
    }

    fn history() -> (tempfile::TempDir, History) {
        let dir = tempfile::tempdir().unwrap();
        let history = History::new(dir.path().join("data").join("history.jsonl"));
        (dir, history)
    }

    #[test]
    fn an_empty_history_lists_nothing() {
        let (_dir, history) = history();
        assert!(history.list(10).is_empty());
    }

    #[test]
    fn lists_newest_first() {
        let (_dir, history) = history();
        history.append(&entry(1, "first")).unwrap();
        history.append(&entry(2, "second")).unwrap();
        let requests: Vec<_> = history.list(10).into_iter().map(|e| e.request).collect();
        assert_eq!(requests, ["second", "first"]);
    }

    #[test]
    fn lists_no_more_than_the_limit() {
        let (_dir, history) = history();
        for n in 0..5 {
            history.append(&entry(n, "x")).unwrap();
        }
        assert_eq!(history.list(3).len(), 3);
    }

    #[test]
    fn skips_a_line_it_cannot_read() {
        let (_dir, history) = history();
        history.append(&entry(1, "good")).unwrap();
        let mut file = OpenOptions::new().append(true).open(&history.path).unwrap();
        writeln!(file, "garbage").unwrap();
        history.append(&entry(2, "also good")).unwrap();
        assert_eq!(history.list(10).len(), 2);
    }

    #[test]
    fn a_request_with_a_line_break_stays_one_entry() {
        let (_dir, history) = history();
        history.append(&entry(1, "line one\nline two")).unwrap();
        assert_eq!(history.list(10)[0].request, "line one\nline two");
    }

    #[test]
    fn keeps_how_long_a_task_took() {
        let (_dir, history) = history();
        history.append(&entry(1, "timed")).unwrap();
        let listed = history.list(10);
        assert_eq!(listed[0].duration_ms, Some(12_000));
        let line = fs::read_to_string(&history.path).unwrap();
        assert!(line.contains(r#""durationMs":12000"#), "{line}");
    }

    #[test]
    fn an_entry_written_before_durations_still_loads() {
        let (_dir, history) = history();
        if let Some(dir) = history.path.parent() {
            fs::create_dir_all(dir).unwrap();
        }
        fs::write(
            &history.path,
            "{\"atMs\":1,\"request\":\"old\",\"mode\":\"act\",\"outcome\":\"done\",\"summary\":\"ok\",\"steps\":1}\n",
        )
        .unwrap();
        let listed = history.list(10);
        assert_eq!(listed.len(), 1);
        assert_eq!(listed[0].duration_ms, None);
        // Written back without inventing a duration.
        let written = serde_json::to_string(&listed[0]).unwrap();
        assert!(!written.contains("durationMs"), "{written}");
    }

    #[test]
    fn clear_removes_everything() {
        let (_dir, history) = history();
        history.append(&entry(1, "x")).unwrap();
        history.clear().unwrap();
        assert!(history.list(10).is_empty());
    }

    #[test]
    fn clearing_an_empty_history_is_fine() {
        let (_dir, history) = history();
        assert!(history.clear().is_ok());
    }
}
