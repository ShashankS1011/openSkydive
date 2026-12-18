import { describe, expect, it } from "vitest";
import { initialState, reduce, type OverlayInput, type OverlayState } from "../src/core/overlayState";
import { VoiceLink, type SpeechSource } from "../src/ui/voice";

class FakeSpeech implements SpeechSource {
  listening = false;
  starts = 0;
  private onText: ((text: string, final: boolean) => void) | null = null;
  readonly available: boolean;
  constructor(available = true) {
    this.available = available;
  }
  start(onText: (text: string, final: boolean) => void): void {
    this.listening = true;
    this.starts++;
    this.onText = onText;
  }
  stop(): void {
    this.listening = false;
    this.onText = null;
  }
  say(text: string, final: boolean): void {
    this.onText?.(text, final);
  }
}

const state = (inputs: OverlayInput[]): OverlayState => inputs.reduce(reduce, initialState());
const prompt = state([{ type: "ui/open" }]);
const promptMicOff = state([{ type: "ui/open" }, { type: "ui/toggleMic" }]);

function link(source = new FakeSpeech()) {
  const heard: string[] = [];
  const submitted: string[] = [];
  const voice = new VoiceLink(source, {
    heard: (text) => heard.push(text),
    submit: (text) => submitted.push(text),
  });
  return { source, voice, heard, submitted };
}

describe("VoiceLink", () => {
  it("listens while the prompt is open and the mic is on", () => {
    const { source, voice } = link();
    voice.update(prompt);
    expect(source.listening).toBe(true);
  });

  it("does not listen with the mic off", () => {
    const { source, voice } = link();
    voice.update(promptMicOff);
    expect(source.listening).toBe(false);
  });

  it("stops listening when the prompt closes", () => {
    const { source, voice } = link();
    voice.update(prompt);
    voice.update(initialState());
    expect(source.listening).toBe(false);
  });

  it("starts only once while the prompt stays open", () => {
    const { source, voice } = link();
    voice.update(prompt);
    voice.update(reduce(prompt, { type: "heard", task: "", text: "exp", final: false }));
    expect(source.starts).toBe(1);
  });

  it("shows words as they are heard", () => {
    const { source, voice, heard } = link();
    voice.update(prompt);
    source.say("export this", false);
    expect(heard).toEqual(["export this"]);
  });

  it("runs what was said once the sentence is finished", () => {
    const { source, voice, submitted } = link();
    voice.update(prompt);
    source.say("export this report", true);
    expect(submitted).toEqual(["export this report"]);
  });

  it("ignores a finished sentence that is only silence", () => {
    const { source, voice, submitted } = link();
    voice.update(prompt);
    source.say("   ", true);
    expect(submitted).toEqual([]);
  });

  it("does nothing when speech is not available", () => {
    const { source, voice } = link(new FakeSpeech(false));
    voice.update(prompt);
    expect(source.listening).toBe(false);
    expect(voice.available).toBe(false);
  });
});

describe("WebSpeechSource", () => {
  it("is unavailable where the web view has no speech recognition", async () => {
    const { WebSpeechSource } = await import("../src/ui/voice");
    expect(new WebSpeechSource({}).available).toBe(false);
  });

  it("joins the results into one line and reports when it is final", async () => {
    const { WebSpeechSource } = await import("../src/ui/voice");
    let instance: { onresult: (e: unknown) => void } | null = null;
    class Recognition {
      continuous = true;
      interimResults = false;
      lang = "";
      onresult: ((e: unknown) => void) | null = null;
      onend = null;
      constructor() {
        instance = this as never;
      }
      start() {}
      stop() {}
    }
    const source = new WebSpeechSource({ webkitSpeechRecognition: Recognition });
    const seen: [string, boolean][] = [];
    source.start((text, final) => seen.push([text, final]));
    const results = [{ isFinal: false, 0: { transcript: "export " } }, { isFinal: true, 0: { transcript: "this" } }];
    (instance as unknown as { onresult: (e: unknown) => void }).onresult({ resultIndex: 0, results });
    expect(seen).toEqual([["export this", true]]);
  });
});

class FakeShell {
  calls: [string, Record<string, unknown> | undefined][] = [];
  handlers = new Map<string, (payload: unknown) => void>();
  status: unknown = { available: true, reason: null };
  invoke(command: string, args?: Record<string, unknown>): Promise<unknown> {
    this.calls.push([command, args]);
    return Promise.resolve(command === "voice_status" ? this.status : null);
  }
  listen(event: string, handler: (payload: unknown) => void): () => void {
    this.handlers.set(event, handler);
    return () => this.handlers.delete(event);
  }
  emit(event: string, payload: unknown): void {
    this.handlers.get(event)?.(payload);
  }
}

describe("NativeSpeechSource", () => {
  it("asks the app to listen in the bar's language and passes on what it hears", async () => {
    const { NativeSpeechSource } = await import("../src/ui/voice");
    const shell = new FakeShell();
    const source = new NativeSpeechSource(shell, { available: true, reason: null }, "zh-CN");
    const seen: [string, boolean][] = [];
    source.start((text, final) => seen.push([text, final]));
    shell.emit("voice-text", { text: "打开备忘录", final: false });
    shell.emit("voice-text", { text: "打开备忘录。", final: true });
    expect(shell.calls).toEqual([["voice_start", { locale: "zh-CN" }]]);
    expect(seen).toEqual([["打开备忘录", false], ["打开备忘录。", true]]);
  });

  it("stops the app listening and hears nothing after", async () => {
    const { NativeSpeechSource } = await import("../src/ui/voice");
    const shell = new FakeShell();
    const source = new NativeSpeechSource(shell, { available: true, reason: null }, "en-US");
    const seen: string[] = [];
    source.start((text) => seen.push(text));
    source.stop();
    shell.emit("voice-text", { text: "late", final: true });
    expect(shell.calls.map(([command]) => command)).toEqual(["voice_start", "voice_stop"]);
    expect(seen).toEqual([]);
    source.stop();
    expect(shell.calls).toHaveLength(2);
  });

  it("finishes a spoken sentence into the task entry through VoiceLink", async () => {
    const { NativeSpeechSource } = await import("../src/ui/voice");
    const shell = new FakeShell();
    const { voice, submitted } = link(new NativeSpeechSource(shell, { available: true, reason: null }, "en-US") as never);
    voice.update(prompt);
    shell.emit("voice-text", { text: "open notes", final: true });
    expect(submitted).toEqual(["open notes"]);
  });
});

describe("speechSourceFor", () => {
  it("uses the app's own listener on macOS and says why it is off", async () => {
    const { speechSourceFor, NativeSpeechSource } = await import("../src/ui/voice");
    const shell = new FakeShell();
    shell.status = { available: false, reason: "Speech recognition for xx does not run on this Mac." };
    const source = await speechSourceFor("mac", shell, "xx");
    expect(source).toBeInstanceOf(NativeSpeechSource);
    expect(source.available).toBe(false);
    expect(source.reason).toBe("Speech recognition for xx does not run on this Mac.");
    expect(shell.calls).toEqual([["voice_status", { locale: "xx" }]]);
  });

  it("keeps the webview's recognition on Windows and Linux", async () => {
    const { speechSourceFor, WebSpeechSource } = await import("../src/ui/voice");
    const shell = new FakeShell();
    expect(await speechSourceFor("windows", shell, "en-US")).toBeInstanceOf(WebSpeechSource);
    expect(await speechSourceFor("linux", shell, "en-US")).toBeInstanceOf(WebSpeechSource);
    expect(shell.calls).toEqual([]);
  });
});
