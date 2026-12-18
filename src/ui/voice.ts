import type { OverlayState } from "../core/overlayState";

/** Something that turns speech into text. The bar does not care which engine it is. */
export interface SpeechSource {
  readonly available: boolean;
  start(onText: (text: string, final: boolean) => void): void;
  stop(): void;
}

export const VOICE_UNAVAILABLE = "Voice is not available here";

export interface VoiceSink {
  heard(text: string): void;
  submit(text: string): void;
}

/** Listens exactly while the prompt is open with the mic on; a finished sentence runs. */
export class VoiceLink {
  private listening = false;

  constructor(
    private readonly source: SpeechSource,
    private readonly sink: VoiceSink,
  ) {}

  get available(): boolean {
    return this.source.available;
  }

  update(state: OverlayState): void {
    const wanted = this.source.available && state.phase === "prompt" && state.micOn;
    if (wanted === this.listening) return;
    this.listening = wanted;
    if (wanted) this.source.start((text, final) => this.onText(text, final));
    else this.source.stop();
  }

  private onText(text: string, final: boolean): void {
    if (!final) return this.sink.heard(text);
    if (text.trim() !== "") this.sink.submit(text.trim());
  }
}

interface RecognitionResult {
  isFinal: boolean;
  0: { transcript: string };
}
interface Recognition {
  continuous: boolean;
  interimResults: boolean;
  lang: string;
  onresult: ((event: { resultIndex: number; results: ArrayLike<RecognitionResult> }) => void) | null;
  onend: (() => void) | null;
  start(): void;
  stop(): void;
}
type RecognitionClass = new () => Recognition;

/** The web view's own speech recognition, where the platform provides it. */
export class WebSpeechSource implements SpeechSource {
  private recognition: Recognition | null = null;
  private readonly Recognition: RecognitionClass | undefined;

  constructor(scope: Record<string, unknown> = window as unknown as Record<string, unknown>) {
    this.Recognition = (scope["SpeechRecognition"] ?? scope["webkitSpeechRecognition"]) as RecognitionClass | undefined;
  }

  get available(): boolean {
    return this.Recognition !== undefined;
  }

  start(onText: (text: string, final: boolean) => void): void {
    if (this.Recognition === undefined) return;
    const recognition = new this.Recognition();
    recognition.continuous = false;
    recognition.interimResults = true;
    recognition.lang = navigator.language;
    recognition.onresult = (event) => {
      let text = "";
      let final = false;
      for (let i = 0; i < event.results.length; i++) {
        const result = event.results[i] as RecognitionResult;
        text += result[0].transcript;
        final ||= result.isFinal;
      }
      onText(text, final);
    };
    recognition.onend = () => {
      if (this.recognition === recognition) recognition.start();
    };
    this.recognition = recognition;
    try {
      recognition.start();
    } catch {
      this.recognition = null;
    }
  }

  stop(): void {
    const recognition = this.recognition;
    this.recognition = null;
    recognition?.stop();
  }
}

/** What the native listener needs from the desktop shell. */
export interface VoiceShell {
  invoke(command: string, args?: Record<string, unknown>): Promise<unknown>;
  listen(event: string, handler: (payload: unknown) => void): () => void;
}

/** Whether the native listener works here, and if not, why (from `voice_status`). */
export interface VoiceStatus {
  available: boolean;
  reason: string | null;
}

/**
 * The app's own listener (macOS): the microphone and the system speech recogniser, on this Mac only.
 * WKWebView's speech recognition gives no text inside the app, so on macOS this replaces `WebSpeechSource`.
 */
export class NativeSpeechSource implements SpeechSource {
  private unlisten: (() => void)[] = [];

  constructor(
    private readonly shell: VoiceShell,
    private readonly status: VoiceStatus,
    private readonly locale: string,
  ) {}

  get available(): boolean {
    return this.status.available;
  }

  /** Why voice is not available, for the greyed-out mic. */
  get reason(): string | null {
    return this.status.reason;
  }

  start(onText: (text: string, final: boolean) => void): void {
    this.stop();
    this.unlisten = [
      this.shell.listen("voice-text", (payload) => {
        const heard = payload as { text: string; final: boolean };
        onText(heard.text, heard.final);
      }),
      this.shell.listen("voice-ended", (reason) => console.warn(`Voice stopped: ${String(reason)}`)),
    ];
    this.shell.invoke("voice_start", { locale: this.locale }).catch((error: unknown) => {
      console.warn(`Voice did not start: ${String(error)}`);
    });
  }

  stop(): void {
    if (this.unlisten.length === 0) return;
    for (const unlisten of this.unlisten) unlisten();
    this.unlisten = [];
    void this.shell.invoke("voice_stop").catch(() => {});
  }
}

/** The listener for this platform: the app's own on macOS, the webview's elsewhere. */
export async function speechSourceFor(platform: string, shell: VoiceShell | null, locale: string): Promise<SpeechSource & { reason?: string | null }> {
  if (platform !== "mac" || shell === null) return new WebSpeechSource();
  try {
    const status = (await shell.invoke("voice_status", { locale })) as VoiceStatus;
    return new NativeSpeechSource(shell, status, locale);
  } catch (error) {
    return new NativeSpeechSource(shell, { available: false, reason: String(error) }, locale);
  }
}
