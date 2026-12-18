//! macOS: the microphone through AVAudioEngine, and the system speech recogniser (SFSpeechRecognizer)
//! on this Mac only.
//!
//! Both run in the app's own process, so the Microphone and Speech Recognition permissions the person gives
//! openSkydive apply, with the reasons from Info.plist.

use std::path::PathBuf;
use std::ptr::NonNull;
use std::sync::atomic::{AtomicBool, AtomicU32, AtomicU64, Ordering};
use std::sync::mpsc;
use std::sync::{Arc, Mutex, Weak};
use std::time::{Duration, Instant};

use block2::RcBlock;
use objc2::rc::Retained;
use objc2::runtime::Bool;
use objc2::AllocAnyThread;
use objc2_avf_audio::{
    AVAudioApplication, AVAudioApplicationRecordPermission, AVAudioCommonFormat, AVAudioEngine, AVAudioFormat,
    AVAudioPCMBuffer, AVAudioTime,
};
use objc2_foundation::{NSError, NSLocale, NSString};
use objc2_speech::{
    SFSpeechAudioBufferRecognitionRequest, SFSpeechRecognitionResult, SFSpeechRecognitionTask, SFSpeechRecognizer,
    SFSpeechRecognizerAuthorizationStatus,
};

use super::frames::{self, Frame, FrameSink, Framer, FRAME, RATE};
use super::{Events, Status, Utterance, VoiceEvent};

/// Whether speech may be sent to Apple's servers when this Mac cannot recognise the language itself.
/// Off: sending your voice off the computer is the person's decision, and there is no setting for it yet.
const SEND_AUDIO_TO_APPLE: bool = false;

/// Plays this 16 kHz WAV file instead of opening the microphone, to check the whole path without anyone
/// speaking. For development only.
const WAV_VARIABLE: &str = "OPENSKYDIVE_VOICE_WAV";

/// How long to wait for the person to answer a permission prompt.
const ASK_TIMEOUT: Duration = Duration::from_secs(120);

/// Recognition errors this soon after a recognition starts count as a failure to start.
const QUICK_ERROR: Duration = Duration::from_secs(2);
/// Failures to start in a row before listening gives up.
const MAX_QUICK_ERRORS: u32 = 3;

const DENIED_SPEECH: &str =
    "Speech Recognition is off for openSkydive. Turn it on in System Settings → Privacy & Security → Speech Recognition, or type instead.";
const DENIED_MIC: &str =
    "The microphone is off for openSkydive. Turn it on in System Settings → Privacy & Security → Microphone, or type instead.";

pub struct MacVoice {
    active: Arc<Mutex<Option<Active>>>,
    /// Bumped by every start and stop, so a start still asking for permission knows it was called off.
    turn: Arc<AtomicU64>,
}

impl Default for MacVoice {
    fn default() -> Self {
        Self { active: Arc::new(Mutex::new(None)), turn: Arc::new(AtomicU64::new(0)) }
    }
}

impl MacVoice {

    pub fn status(&self, locale: &str) -> Status {
        match recognizer(locale) {
            Ok(_) => {}
            Err(reason) => return Status::unavailable(reason),
        }
        // SAFETY: class methods that only read the app's permission state.
        let speech = unsafe { SFSpeechRecognizer::authorizationStatus() };
        if speech == SFSpeechRecognizerAuthorizationStatus::Denied
            || speech == SFSpeechRecognizerAuthorizationStatus::Restricted
        {
            return Status::unavailable(DENIED_SPEECH);
        }
        if wav_file().is_none() && mic_permission() == AVAudioApplicationRecordPermission::Denied {
            return Status::unavailable(DENIED_MIC);
        }
        Status::available()
    }

    pub fn start(&self, locale: &str, events: Events) -> Result<(), String> {
        self.stop();
        let (recognizer, on_device) = recognizer(locale)?;
        let turn = self.turn.fetch_add(1, Ordering::SeqCst) + 1;
        let (active, turns) = (self.active.clone(), self.turn.clone());
        // Unretained across the thread; see `Session` for why that is sound.
        let recognizer = SendBox(recognizer);
        // Asking for permission waits for the person: off the caller's thread.
        std::thread::spawn(move || {
            let recognizer = recognizer;
            let file = wav_file();
            if let Err(reason) = ask_permissions(file.is_none()) {
                events(VoiceEvent::Ended(reason.into()));
                return;
            }
            let opened = Active::open(recognizer.0, on_device, file, events.clone());
            let mut slot = active.lock().unwrap();
            match opened {
                Ok(opened) if turns.load(Ordering::SeqCst) == turn => *slot = Some(opened),
                Ok(opened) => opened.close(),
                Err(reason) => events(VoiceEvent::Ended(reason)),
            }
        });
        Ok(())
    }

    pub fn stop(&self) {
        self.turn.fetch_add(1, Ordering::SeqCst);
        if let Some(active) = self.active.lock().unwrap().take() {
            active.close();
        }
    }
}

/// A value moved to another thread once and used only there.
struct SendBox<T>(T);
// SAFETY: the recogniser is created on one thread and then used only by the starting thread, and Apple
// documents SFSpeechRecognizer as usable from any thread.
unsafe impl<T> Send for SendBox<T> {}

fn wav_file() -> Option<PathBuf> {
    std::env::var_os(WAV_VARIABLE).filter(|v| !v.is_empty()).map(PathBuf::from)
}

/// The system recogniser for `locale`, and whether it runs on this Mac.
fn recognizer(locale: &str) -> Result<(Retained<SFSpeechRecognizer>, bool), String> {
    let id = NSString::from_str(locale);
    // SAFETY: plain object creation and property reads.
    unsafe {
        let locale_object = NSLocale::localeWithLocaleIdentifier(&id);
        let Some(recognizer) = SFSpeechRecognizer::initWithLocale(SFSpeechRecognizer::alloc(), &locale_object) else {
            return Err(format!("macOS has no speech recognition for {locale}. Type instead."));
        };
        let on_device = recognizer.supportsOnDeviceRecognition();
        if !on_device && !SEND_AUDIO_TO_APPLE {
            return Err(format!(
                "Speech recognition for {locale} does not run on this Mac, and openSkydive does not send your voice to Apple. \
                 Add the language under System Settings → Keyboard → Dictation, or type instead."
            ));
        }
        Ok((recognizer, on_device))
    }
}

fn mic_permission() -> AVAudioApplicationRecordPermission {
    // SAFETY: reads the app's microphone permission.
    unsafe { AVAudioApplication::sharedInstance().recordPermission() }
}

/// Asks for Speech Recognition and, when it is used, the microphone. Shows the system prompts the first time.
fn ask_permissions(microphone: bool) -> Result<(), &'static str> {
    // SAFETY: the class methods take a block called once, on any thread; it only sends on a channel.
    unsafe {
        if SFSpeechRecognizer::authorizationStatus() == SFSpeechRecognizerAuthorizationStatus::NotDetermined {
            let (tx, rx) = mpsc::channel();
            let block = RcBlock::new(move |status: SFSpeechRecognizerAuthorizationStatus| {
                let _ = tx.send(status);
            });
            SFSpeechRecognizer::requestAuthorization(&block);
            let _ = rx.recv_timeout(ASK_TIMEOUT);
        }
        if SFSpeechRecognizer::authorizationStatus() != SFSpeechRecognizerAuthorizationStatus::Authorized {
            return Err(DENIED_SPEECH);
        }
        if microphone {
            if mic_permission() == AVAudioApplicationRecordPermission::Undetermined {
                let (tx, rx) = mpsc::channel();
                let block = RcBlock::new(move |granted: Bool| {
                    let _ = tx.send(granted.as_bool());
                });
                AVAudioApplication::requestRecordPermissionWithCompletionHandler(&block);
                let _ = rx.recv_timeout(ASK_TIMEOUT);
            }
            if mic_permission() != AVAudioApplicationRecordPermission::Granted {
                return Err(DENIED_MIC);
            }
        }
    }
    Ok(())
}

/// Listening in progress: the audio source and the recognition fed from it.
struct Active {
    engine: Option<Retained<AVAudioEngine>>,
    stop: Arc<AtomicBool>,
    session: Arc<Session>,
}
// SAFETY: AVAudioEngine is only started and stopped here, under the app's lock; Apple allows that from any thread.
unsafe impl Send for Active {}

impl Active {
    fn open(
        recognizer: Retained<SFSpeechRecognizer>,
        on_device: bool,
        file: Option<PathBuf>,
        events: Events,
    ) -> Result<Self, String> {
        // SAFETY: property read.
        if !unsafe { recognizer.isAvailable() } {
            return Err("Speech recognition is not available right now. Type instead.".into());
        }
        let session = Session::new(recognizer, on_device, events)?;
        session.begin();
        let stop = Arc::new(AtomicBool::new(false));
        let feed = Arc::downgrade(&session);
        let sink: FrameSink = Arc::new(move |frame: &Frame| {
            if let Some(session) = feed.upgrade() {
                session.append(frame);
            }
        });
        let engine = match file {
            Some(path) => {
                frames::play_file(&path, sink, stop.clone())?;
                None
            }
            None => Some(open_microphone(sink)?),
        };
        Session::watch_quiet(Arc::downgrade(&session), stop.clone());
        Ok(Self { engine, stop, session })
    }

    fn close(self) {
        self.stop.store(true, Ordering::SeqCst);
        if let Some(engine) = &self.engine {
            // SAFETY: the engine and its input node were set up in `open_microphone`.
            unsafe {
                engine.inputNode().removeTapOnBus(0);
                engine.stop();
            }
        }
        self.session.end();
    }
}

/// Starts the default microphone and hands its audio, as frames, to `sink`.
fn open_microphone(sink: FrameSink) -> Result<Retained<AVAudioEngine>, String> {
    // SAFETY: a new engine; the tap block reads only the buffer it is given, for the frames it says it has.
    unsafe {
        let engine = AVAudioEngine::new();
        let input = engine.inputNode();
        let format = input.outputFormatForBus(0);
        let rate = format.sampleRate();
        if rate <= 0.0 || format.channelCount() == 0 {
            return Err("No microphone was found. Type instead.".into());
        }
        let framer = Mutex::new(Framer::new(rate));
        let tap = RcBlock::new(move |buffer: NonNull<AVAudioPCMBuffer>, _when: NonNull<AVAudioTime>| {
            let buffer = buffer.as_ref();
            let count = buffer.frameLength() as usize;
            let channels = buffer.floatChannelData();
            if channels.is_null() || count == 0 {
                return;
            }
            let first = std::slice::from_raw_parts((*channels).as_ptr(), count);
            let heard_at = now_ns().saturating_sub((count as f64 * 1e9 / rate) as u64);
            let frames = framer.lock().unwrap().push(first, heard_at);
            for frame in &frames {
                sink(frame);
            }
        });
        input.installTapOnBus_bufferSize_format_block(0, 1024, Some(&format), RcBlock::as_ptr(&tap));
        engine.prepare();
        if let Err(error) = engine.startAndReturnError() {
            input.removeTapOnBus(0);
            return Err(format!("The microphone did not start: {}. Type instead.", error.localizedDescription()));
        }
        Ok(engine)
    }
}

/// The clock of screen frames and of the agent's input events.
fn now_ns() -> u64 {
    extern "C" {
        fn clock_gettime_nsec_np(clock_id: libc::clockid_t) -> u64;
    }
    // SAFETY: reads a clock; the function is in libSystem on every supported macOS.
    unsafe { clock_gettime_nsec_np(libc::CLOCK_UPTIME_RAW) }
}

/// One recognition task at a time, renewed after each sentence.
struct Current {
    request: Retained<SFSpeechAudioBufferRecognitionRequest>,
    task: Retained<SFSpeechRecognitionTask>,
    began: Instant,
}

/// Recognition fed by frames from the audio thread, with results on the main queue and a quiet timer.
///
/// Shared across threads: Apple documents feeding a buffer request from the audio thread while results
/// arrive on the recogniser's queue, and starting and cancelling tasks from any thread. Everything that
/// changes is behind a lock or atomic.
struct Session {
    recognizer: Retained<SFSpeechRecognizer>,
    on_device: bool,
    format: Retained<AVAudioFormat>,
    current: Mutex<Option<Current>>,
    /// Which task's results count; results from an earlier task are dropped.
    generation: AtomicU64,
    utterance: Mutex<Utterance>,
    quick_errors: AtomicU32,
    ended: AtomicBool,
    events: Events,
}
// SAFETY: see the type's comment.
unsafe impl Send for Session {}
unsafe impl Sync for Session {}

impl Session {
    fn new(recognizer: Retained<SFSpeechRecognizer>, on_device: bool, events: Events) -> Result<Arc<Self>, String> {
        // SAFETY: a standard 16 kHz mono float format.
        let format = unsafe {
            AVAudioFormat::initWithCommonFormat_sampleRate_channels_interleaved(
                AVAudioFormat::alloc(),
                AVAudioCommonFormat::PCMFormatFloat32,
                RATE as f64,
                1,
                false,
            )
        }
        .ok_or("Could not set up audio for speech recognition.")?;
        Ok(Arc::new(Self {
            recognizer,
            on_device,
            format,
            current: Mutex::new(None),
            generation: AtomicU64::new(0),
            utterance: Mutex::new(Utterance::default()),
            quick_errors: AtomicU32::new(0),
            ended: AtomicBool::new(false),
            events,
        }))
    }

    /// Starts a new recognition task; the one before, if any, is cancelled and its results dropped.
    fn begin(self: &Arc<Self>) {
        if self.ended.load(Ordering::SeqCst) {
            return;
        }
        let generation = self.generation.fetch_add(1, Ordering::SeqCst) + 1;
        let weak: Weak<Self> = Arc::downgrade(self);
        // SAFETY: a new request and task; the handler holds only a weak reference to this session.
        unsafe {
            let request = SFSpeechAudioBufferRecognitionRequest::new();
            request.setShouldReportPartialResults(true);
            request.setRequiresOnDeviceRecognition(self.on_device);
            request.setAddsPunctuation(true);
            let handler = RcBlock::new(move |result: *mut SFSpeechRecognitionResult, error: *mut NSError| {
                if let Some(session) = weak.upgrade() {
                    session.on_result(generation, result.as_ref(), error.as_ref());
                }
            });
            let task = self.recognizer.recognitionTaskWithRequest_resultHandler(&request, &handler);
            let old = self.current.lock().unwrap().replace(Current { request, task, began: Instant::now() });
            if let Some(old) = old {
                old.task.cancel();
            }
        }
    }

    fn on_result(self: &Arc<Self>, generation: u64, result: Option<&SFSpeechRecognitionResult>, error: Option<&NSError>) {
        if self.ended.load(Ordering::SeqCst) || self.generation.load(Ordering::SeqCst) != generation {
            return;
        }
        if let Some(result) = result {
            self.quick_errors.store(0, Ordering::SeqCst);
            // SAFETY: reads of a result the recogniser handed over.
            let (text, is_final) =
                unsafe { (result.bestTranscription().formattedString().to_string(), result.isFinal()) };
            let heard = self.utterance.lock().unwrap().result(&text, is_final, Instant::now());
            if let Some(heard) = heard {
                (self.events)(VoiceEvent::Text(heard));
            }
            if is_final {
                self.begin();
            }
            return;
        }
        if let Some(error) = error {
            if let Some(heard) = self.utterance.lock().unwrap().flush() {
                (self.events)(VoiceEvent::Text(heard));
            }
            let quick = self.current.lock().unwrap().as_ref().is_some_and(|c| c.began.elapsed() < QUICK_ERROR);
            let count = if quick { self.quick_errors.fetch_add(1, Ordering::SeqCst) + 1 } else { 0 };
            if !quick {
                self.quick_errors.store(0, Ordering::SeqCst);
            }
            if count >= MAX_QUICK_ERRORS {
                self.end();
                let why = error.localizedDescription().to_string();
                (self.events)(VoiceEvent::Ended(format!("Speech recognition stopped: {why}. Type instead.")));
                return;
            }
            self.begin();
        }
    }

    /// Feeds one frame to the current task. Runs on the audio thread.
    fn append(&self, frame: &Frame) {
        let current = self.current.lock().unwrap();
        let Some(current) = current.as_ref() else { return };
        // SAFETY: a new buffer of FRAME samples in the session's format, filled before it is appended.
        unsafe {
            let Some(buffer) =
                AVAudioPCMBuffer::initWithPCMFormat_frameCapacity(AVAudioPCMBuffer::alloc(), &self.format, FRAME as u32)
            else {
                return;
            };
            let channels = buffer.floatChannelData();
            if channels.is_null() {
                return;
            }
            let n = frame.samples.len().min(FRAME);
            std::ptr::copy_nonoverlapping(frame.samples.as_ptr(), (*channels).as_ptr(), n);
            buffer.setFrameLength(n as u32);
            current.request.appendAudioPCMBuffer(&buffer);
        }
    }

    /// Closes a sentence after a pause the recogniser did not mark as final, and starts a fresh task.
    fn watch_quiet(session: Weak<Self>, stop: Arc<AtomicBool>) {
        std::thread::spawn(move || loop {
            std::thread::sleep(Duration::from_millis(100));
            let Some(session) = session.upgrade() else { return };
            if stop.load(Ordering::SeqCst) || session.ended.load(Ordering::SeqCst) {
                return;
            }
            let closed = session.utterance.lock().unwrap().quiet(Instant::now());
            if let Some(heard) = closed {
                (session.events)(VoiceEvent::Text(heard));
                session.begin();
            }
        });
    }

    fn end(&self) {
        self.ended.store(true, Ordering::SeqCst);
        if let Some(current) = self.current.lock().unwrap().take() {
            // SAFETY: ends the task; its later results are dropped by `ended`.
            unsafe {
                current.request.endAudio();
                current.task.cancel();
            }
        }
    }
}
