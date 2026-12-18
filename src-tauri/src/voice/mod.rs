//! Speech to text on this computer, for the bar's microphone.
//!
//! The webview's own speech recognition gives no text inside the app's WKWebView, so on macOS the app
//! listens itself: the microphone (or a recording, see [`frames`]) gives 16 kHz frames, and the system's
//! speech recogniser turns them into text, on this Mac only. The bar gets `voice-text` events with what was
//! heard so far and, at the end of a sentence, the final text; `voice-ended` says why listening stopped.

pub mod frames;
#[cfg(target_os = "macos")]
mod macos;

use std::sync::Arc;
use std::time::{Duration, Instant};

use serde::Serialize;
use tauri::{AppHandle, Emitter, Manager};

/// Text heard so far in one sentence; `final` closes the sentence.
#[derive(Debug, Clone, PartialEq, Serialize)]
pub struct Heard {
    pub text: String,
    #[serde(rename = "final")]
    pub is_final: bool,
}

/// What listening reports to the bar.
#[derive(Debug, Clone, PartialEq)]
pub enum VoiceEvent {
    Text(Heard),
    /// Listening stopped on its own; the reason is for the person.
    Ended(String),
}

pub type Events = Arc<dyn Fn(VoiceEvent) + Send + Sync>;

/// Whether voice works here, and if not, why.
#[derive(Debug, Clone, PartialEq, Serialize)]
pub struct Status {
    pub available: bool,
    pub reason: Option<String>,
}

impl Status {
    pub fn available() -> Self {
        Self { available: true, reason: None }
    }
    pub fn unavailable(reason: impl Into<String>) -> Self {
        Self { available: false, reason: Some(reason.into()) }
    }
}

/// How long without new words ends a sentence when the recogniser has not said it is final.
pub const QUIET: Duration = Duration::from_millis(1500);

/// One sentence being heard: passes on new text, and closes the sentence on the recogniser's final result
/// or after [`QUIET`].
#[derive(Debug, Default)]
pub struct Utterance {
    text: String,
    last: Option<Instant>,
}

impl Utterance {
    /// A result from the recogniser. Returns what the bar should hear, if anything changed.
    pub fn result(&mut self, text: &str, is_final: bool, now: Instant) -> Option<Heard> {
        let text = text.trim();
        if is_final {
            self.text.clear();
            self.last = None;
            return (!text.is_empty()).then(|| Heard { text: text.to_string(), is_final: true });
        }
        if text.is_empty() || text == self.text {
            return None;
        }
        self.text = text.to_string();
        self.last = Some(now);
        Some(Heard { text: self.text.clone(), is_final: false })
    }

    /// Closes the sentence if nothing new was heard for [`QUIET`].
    pub fn quiet(&mut self, now: Instant) -> Option<Heard> {
        let last = self.last?;
        (now.duration_since(last) >= QUIET).then(|| self.flush()).flatten()
    }

    /// Closes the sentence now with what was heard, if anything.
    pub fn flush(&mut self) -> Option<Heard> {
        self.last = None;
        let text = std::mem::take(&mut self.text);
        (!text.is_empty()).then_some(Heard { text, is_final: true })
    }
}

/// The listener for this system, kept as app state.
#[derive(Default)]
pub struct Voice {
    #[cfg(target_os = "macos")]
    engine: macos::MacVoice,
}

impl Voice {
    pub fn status(&self, locale: &str) -> Status {
        #[cfg(target_os = "macos")]
        return self.engine.status(locale);
        #[cfg(not(target_os = "macos"))]
        {
            let _ = locale;
            Status::unavailable("This system has no built-in listener in openSkydive yet.")
        }
    }

    pub fn start(&self, locale: &str, events: Events) -> Result<(), String> {
        #[cfg(target_os = "macos")]
        return self.engine.start(locale, events);
        #[cfg(not(target_os = "macos"))]
        {
            let _ = (locale, events);
            Err("This system has no built-in listener in openSkydive yet.".into())
        }
    }

    pub fn stop(&self) {
        #[cfg(target_os = "macos")]
        self.engine.stop();
    }
}

#[tauri::command]
pub fn voice_status(voice: tauri::State<'_, Voice>, locale: String) -> Status {
    voice.status(&locale)
}

#[tauri::command]
pub fn voice_start(app: AppHandle, locale: String) -> Result<(), String> {
    let sender = app.clone();
    let events: Events = Arc::new(move |event| match event {
        VoiceEvent::Text(heard) => {
            let _ = sender.emit("voice-text", heard);
        }
        VoiceEvent::Ended(reason) => {
            let _ = sender.emit("voice-ended", reason);
        }
    });
    app.state::<Voice>().start(&locale, events)
}

#[tauri::command]
pub fn voice_stop(voice: tauri::State<'_, Voice>) {
    voice.stop();
}

#[cfg(test)]
mod tests {
    use super::*;

    fn heard(text: &str, is_final: bool) -> Option<Heard> {
        Some(Heard { text: text.into(), is_final })
    }

    #[test]
    fn new_words_pass_on_and_repeats_do_not() {
        let now = Instant::now();
        let mut u = Utterance::default();
        assert_eq!(u.result("打开", false, now), heard("打开", false));
        assert_eq!(u.result("打开 ", false, now), None);
        assert_eq!(u.result("打开备忘录", false, now), heard("打开备忘录", false));
        assert_eq!(u.result("打开备忘录。", true, now), heard("打开备忘录。", true));
        assert_eq!(u.quiet(now + QUIET * 2), None, "a closed sentence does not close again");
    }

    #[test]
    fn a_pause_closes_the_sentence_with_what_was_heard() {
        let start = Instant::now();
        let mut u = Utterance::default();
        u.result("open notes", false, start);
        assert_eq!(u.quiet(start + QUIET / 2), None);
        assert_eq!(u.quiet(start + QUIET), heard("open notes", true));
        assert_eq!(u.quiet(start + QUIET * 3), None);
    }

    #[test]
    fn silence_closes_nothing_and_an_empty_final_is_dropped() {
        let now = Instant::now();
        let mut u = Utterance::default();
        assert_eq!(u.quiet(now + QUIET * 2), None);
        assert_eq!(u.result("  ", true, now), None);
        assert_eq!(u.flush(), None);
    }

    #[test]
    fn heard_text_reaches_the_bar_with_a_final_flag() {
        let json = serde_json::to_value(Heard { text: "hi".into(), is_final: true }).unwrap();
        assert_eq!(json, serde_json::json!({ "text": "hi", "final": true }));
    }
}
