//! Audio frames: what a microphone (or a recording) hands to whoever listens.
//!
//! Every source turns its audio into the same frames: 16 kHz, mono, 32-bit float, 20 ms (320 samples), each
//! stamped with the time of its first sample. Speech recognition is one listener; a duplex audio stream or a
//! local recogniser can subscribe to the same source later without opening the microphone twice.

use std::path::Path;
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::Arc;
use std::time::{Duration, Instant};

/// Samples per second in every frame.
pub const RATE: u32 = 16_000;
/// Samples in one frame: 20 ms.
pub const FRAME: usize = 320;

/// 20 ms of mono audio at [`RATE`].
#[derive(Debug, Clone, PartialEq)]
pub struct Frame {
    pub samples: Vec<f32>,
    /// When the first sample was heard, in nanoseconds on the source's clock.
    pub t_ns: u64,
}

/// Receives frames, on the source's own thread: keep the work short.
pub type FrameSink = Arc<dyn Fn(&Frame) + Send + Sync>;

/// Turns audio at any rate into 16 kHz frames of [`FRAME`] samples.
///
/// Each output sample is the mean of the input samples it covers (a box filter), which keeps most of the
/// aliasing out when going down from 44.1 or 48 kHz; that is enough for speech recognition.
pub struct Framer {
    rate: f64,
    /// Output samples made so far; the next one starts at input position `made * rate / RATE`, worked out
    /// afresh each time so rounding does not add up.
    made: u64,
    /// Input samples dropped from the front of `pending` so far.
    dropped: u64,
    /// Input samples not yet used up.
    pending: Vec<f32>,
    /// Time of `pending[0]`.
    pending_ns: u64,
    out: Vec<f32>,
    out_ns: u64,
}

impl Framer {
    pub fn new(input_rate: f64) -> Self {
        Self { rate: input_rate, made: 0, dropped: 0, pending: Vec::new(), pending_ns: 0, out: Vec::with_capacity(FRAME), out_ns: 0 }
    }

    /// Adds mono samples whose first one was heard at `t_ns`, and returns every frame now complete.
    pub fn push(&mut self, samples: &[f32], t_ns: u64) -> Vec<Frame> {
        if self.pending.is_empty() {
            self.pending_ns = t_ns;
        }
        self.pending.extend_from_slice(samples);
        let step = self.rate / RATE as f64;
        let at = |made: u64, dropped: u64| made as f64 * step - dropped as f64;
        let mut frames = Vec::new();
        loop {
            let (start, end) = (at(self.made, self.dropped), at(self.made + 1, self.dropped));
            if end > self.pending.len() as f64 + 1e-9 {
                break;
            }
            if self.out.is_empty() {
                self.out_ns = self.pending_ns + (start * 1e9 / self.rate) as u64;
            }
            self.out.push(mean(&self.pending, start, end.min(self.pending.len() as f64)));
            self.made += 1;
            if self.out.len() == FRAME {
                frames.push(Frame { samples: std::mem::replace(&mut self.out, Vec::with_capacity(FRAME)), t_ns: self.out_ns });
            }
        }
        let used = (at(self.made, self.dropped).max(0.0).floor() as usize).min(self.pending.len());
        if used > 0 {
            self.pending.drain(..used);
            self.pending_ns += (used as f64 * 1e9 / self.rate) as u64;
            self.dropped += used as u64;
        }
        frames
    }
}

/// The mean of `samples` over `[start, end)`, counting the partly covered samples at each end by how much
/// of them is covered.
fn mean(samples: &[f32], start: f64, end: f64) -> f32 {
    let mut sum = 0.0f64;
    let mut i = start.floor() as usize;
    while (i as f64) < end && i < samples.len() {
        let lo = start.max(i as f64);
        let hi = end.min(i as f64 + 1.0);
        sum += samples[i] as f64 * (hi - lo);
        i += 1;
    }
    (sum / (end - start)) as f32
}

/// A recording: mono or the first channel, as floats, with its rate.
#[derive(Debug, Clone, PartialEq)]
pub struct Recording {
    pub rate: u32,
    pub samples: Vec<f32>,
}

/// Reads a 16-bit PCM or 32-bit float WAV file. Only the first channel is kept.
pub fn read_wav(bytes: &[u8]) -> Result<Recording, String> {
    let bad = |what: &str| format!("not a WAV file this can read: {what}");
    if bytes.len() < 12 || &bytes[0..4] != b"RIFF" || &bytes[8..12] != b"WAVE" {
        return Err(bad("no RIFF/WAVE header"));
    }
    let (mut format, mut channels, mut rate, mut bits) = (0u16, 0u16, 0u32, 0u16);
    let mut at = 12;
    while at + 8 <= bytes.len() {
        let id = &bytes[at..at + 4];
        let size = u32::from_le_bytes(bytes[at + 4..at + 8].try_into().unwrap()) as usize;
        let body = &bytes[at + 8..(at + 8 + size).min(bytes.len())];
        if id == b"fmt " {
            if body.len() < 16 {
                return Err(bad("short fmt chunk"));
            }
            format = u16::from_le_bytes([body[0], body[1]]);
            channels = u16::from_le_bytes([body[2], body[3]]);
            rate = u32::from_le_bytes(body[4..8].try_into().unwrap());
            bits = u16::from_le_bytes([body[14], body[15]]);
            if format == 0xFFFE && body.len() >= 26 {
                format = u16::from_le_bytes([body[24], body[25]]);
            }
        } else if id == b"data" {
            if channels == 0 || rate == 0 {
                return Err(bad("data before fmt"));
            }
            let width = bits as usize / 8;
            let stride = width * channels as usize;
            let sample = |chunk: &[u8]| -> Option<f32> {
                match (format, bits) {
                    (1, 16) => Some(i16::from_le_bytes([chunk[0], chunk[1]]) as f32 / 32768.0),
                    (3, 32) => Some(f32::from_le_bytes(chunk[0..4].try_into().unwrap())),
                    _ => None,
                }
            };
            let mut samples = Vec::with_capacity(body.len() / stride.max(1));
            for chunk in body.chunks_exact(stride) {
                samples.push(sample(chunk).ok_or_else(|| bad("only 16-bit PCM and 32-bit float are read"))?);
            }
            return Ok(Recording { rate, samples });
        }
        at += 8 + size + (size & 1);
    }
    Err(bad("no data chunk"))
}

/// Plays a recording as frames at real-time pace on its own thread, then a second of silence, until it ends
/// or `stop` is set. For checking the whole voice path without anyone speaking.
pub fn play_file(path: &Path, sink: FrameSink, stop: Arc<AtomicBool>) -> Result<(), String> {
    let bytes = std::fs::read(path).map_err(|e| format!("cannot read {}: {e}", path.display()))?;
    let recording = read_wav(&bytes)?;
    std::thread::spawn(move || {
        let mut framer = Framer::new(recording.rate as f64);
        let mut frames = framer.push(&recording.samples, 0);
        frames.extend(framer.push(&vec![0.0; recording.rate as usize], 0));
        let begun = Instant::now();
        for (i, mut frame) in frames.into_iter().enumerate() {
            let due = begun + Duration::from_millis(20 * i as u64);
            std::thread::sleep(due.saturating_duration_since(Instant::now()));
            if stop.load(Ordering::SeqCst) {
                return;
            }
            frame.t_ns = due.duration_since(begun).as_nanos() as u64;
            sink(&frame);
        }
    });
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn audio_at_48_khz_becomes_20_ms_frames_at_16_khz() {
        let mut framer = Framer::new(48_000.0);
        let second: Vec<f32> = (0..48_000).map(|i| (i % 3) as f32).collect();
        let frames = framer.push(&second, 1_000);
        assert_eq!(frames.len(), 50);
        assert!(frames.iter().all(|f| f.samples.len() == FRAME));
        // Each output sample averages three inputs 0, 1, 2.
        assert!(frames[0].samples.iter().all(|s| (s - 1.0).abs() < 1e-6));
        assert_eq!(frames[0].t_ns, 1_000);
        assert_eq!(frames[1].t_ns, 1_000 + 20_000_000);
    }

    #[test]
    fn small_buffers_add_up_to_the_same_frames() {
        let input: Vec<f32> = (0..44_100).map(|i| (i as f32 * 0.01).sin()).collect();
        let whole = Framer::new(44_100.0).push(&input, 0);
        let mut framer = Framer::new(44_100.0);
        let mut pieces = Vec::new();
        for (n, chunk) in input.chunks(441).enumerate() {
            pieces.extend(framer.push(chunk, n as u64 * 10_000_000));
        }
        assert_eq!(whole.len(), pieces.len());
        for (a, b) in whole.iter().zip(&pieces) {
            assert!(a.samples.iter().zip(&b.samples).all(|(x, y)| (x - y).abs() < 1e-5));
            assert!(a.t_ns.abs_diff(b.t_ns) < 100_000, "{} vs {}", a.t_ns, b.t_ns);
        }
    }

    #[test]
    fn audio_already_at_16_khz_passes_through() {
        let input: Vec<f32> = (0..640).map(|i| i as f32).collect();
        let frames = Framer::new(16_000.0).push(&input, 0);
        assert_eq!(frames.len(), 2);
        assert_eq!(frames[1].samples[0], 320.0);
    }

    fn wav(format: u16, channels: u16, rate: u32, bits: u16, data: &[u8]) -> Vec<u8> {
        let mut out = b"RIFF\0\0\0\0WAVE".to_vec();
        out.extend(b"fmt ");
        out.extend(16u32.to_le_bytes());
        out.extend(format.to_le_bytes());
        out.extend(channels.to_le_bytes());
        out.extend(rate.to_le_bytes());
        out.extend((rate * (bits / 8 * channels) as u32).to_le_bytes());
        out.extend((bits / 8 * channels).to_le_bytes());
        out.extend(bits.to_le_bytes());
        out.extend(b"data");
        out.extend((data.len() as u32).to_le_bytes());
        out.extend(data);
        out
    }

    #[test]
    fn a_16_bit_stereo_wav_keeps_the_first_channel() {
        let data: Vec<u8> = [16384i16, -1, -16384, -1].iter().flat_map(|s| s.to_le_bytes()).collect();
        let read = read_wav(&wav(1, 2, 22_050, 16, &data)).unwrap();
        assert_eq!(read, Recording { rate: 22_050, samples: vec![0.5, -0.5] });
    }

    #[test]
    fn a_float_wav_is_read_as_is() {
        let data: Vec<u8> = [0.25f32, -0.75].iter().flat_map(|s| s.to_le_bytes()).collect();
        assert_eq!(read_wav(&wav(3, 1, 16_000, 32, &data)).unwrap().samples, vec![0.25, -0.75]);
    }

    #[test]
    fn other_files_are_refused() {
        assert!(read_wav(b"not audio").is_err());
        assert!(read_wav(&wav(1, 1, 16_000, 8, &[0, 1])).is_err());
    }

    #[test]
    fn a_recording_plays_at_real_time_pace_then_stops() {
        let dir = tempfile::tempdir().unwrap();
        let path = dir.path().join("a.wav");
        let data: Vec<u8> = vec![0u8; 16_000 / 10 * 2];
        std::fs::write(&path, wav(1, 1, 16_000, 16, &data)).unwrap();
        let (tx, rx) = std::sync::mpsc::channel();
        let sink: FrameSink = Arc::new(move |f: &Frame| {
            let _ = tx.send(f.t_ns);
        });
        play_file(&path, sink, Arc::new(AtomicBool::new(false))).unwrap();
        // 100 ms of audio and one second of silence: 55 frames, 20 ms apart.
        let stamps: Vec<u64> = rx.iter().collect();
        assert_eq!(stamps.len(), 55);
        assert_eq!(stamps[1] - stamps[0], 20_000_000);
    }
}
