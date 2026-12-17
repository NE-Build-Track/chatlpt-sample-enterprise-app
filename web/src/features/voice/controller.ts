// One voice call in the browser (plan 09 step 3), free of React so it can be tested with fakes.
//
// The browser talks only to ChatLPT: POST start, then the call's same-origin WebSocket. It sends the
// microphone as 24 kHz PCM16 (input_audio_buffer.append) and relies on the runner's server VAD. It plays
// response.audio.delta through a bounded queue. When the user starts speaking over a reply, or hangs up, it
// stops playback at once, drops that reply's late chunks and truncates the item at what was actually heard:
// also in the silence between a slow runner's bursts, so a reply cut there keeps what was heard.
// Transcripts are kept by the server; the page refreshes its bubbles on chatlpt.message.
import type { GeneratedImage, Message, VoiceCall, VoiceEnding, VoiceStarted } from "@/api/schemas";
import type { Mic, Player } from "./audio";
import { decodePcm16, encodePcm16, FrameBuffer } from "./pcm";

export type VoiceState = "idle" | "starting" | "listening" | "speaking" | "ended";

export interface SocketLike {
  send(data: string): void;
  close(code?: number, reason?: string): void;
  readyState: number;
  onopen: ((event: Event) => void) | null;
  onmessage: ((event: MessageEvent) => void) | null;
  onclose: ((event: CloseEvent) => void) | null;
}

export interface VoiceDeps {
  start(conversationId: string): Promise<VoiceStarted>;
  end(callId: string): Promise<unknown>;
  openSocket(path: string): SocketLike;
  openMic(onPcm: (pcm: Int16Array) => void): Promise<Mic>;
  openPlayer(onIdle: () => void): Player;
}

export interface VoiceListener {
  state(state: VoiceState, detail: { ending?: VoiceEnding; message?: string; call?: VoiceCall }): void;
  message(message: Message): void;
  image(image: GeneratedImage): void;
  partial(text: string | null): void; // the reply being spoken, as its transcript arrives
}

const OPEN = 1;
// a socket closed before the server said how the call ended: refused at setup (1008), or the server restarting (1012)
const CLOSED_AS: Partial<Record<number, VoiceEnding>> = { 1008: "setup_failed", 1012: "engine_stopped" };

export class VoiceController {
  private socket: SocketLike | null = null;
  private mic: Mic | null = null;
  private player: Player | null = null;
  private call: VoiceCall | null = null;
  private frames = new FrameBuffer();
  private discarded = new Set<string>(); // reply items the user talked over: their late audio is dropped
  private finished = new Set<string>(); // reply items the runner finished sending (response.audio.done)
  private partialText = "";
  private ended = false;
  state: VoiceState = "idle";

  private readonly deps: VoiceDeps;
  private readonly listener: VoiceListener;

  constructor(deps: VoiceDeps, listener: VoiceListener) {
    this.deps = deps;
    this.listener = listener;
  }

  /** Call from a user gesture: the microphone is asked for first, before anything is started or paid. */
  async start(conversationId: string): Promise<void> {
    this.set("starting");
    try {
      this.mic = await this.deps.openMic((pcm) => this.onMic(pcm));
    } catch {
      return this.finish("setup_failed", "ChatLPT needs your microphone for a voice chat.");
    }
    if (this.ended) return this.mic.stop(); // hung up while the browser was asking: nothing was started
    let started: VoiceStarted;
    try {
      started = await this.deps.start(conversationId);
    } catch (error) {
      return this.finish("unavailable", error instanceof Error ? error.message : String(error));
    }
    if (this.ended) return void this.deps.end(started.call.id).catch(() => undefined); // hung up meanwhile
    this.call = started.call;
    this.player = this.deps.openPlayer(() => this.state === "speaking" && this.set("listening"));
    const socket = this.deps.openSocket(started.socket_path);
    this.socket = socket;
    socket.onmessage = (event) => this.onEvent(String(event.data));
    socket.onclose = (event) => this.finish(CLOSED_AS[event.code] ?? "disconnected");
  }

  hangUp(): void {
    if (this.ended) return;
    if (this.socket?.readyState === OPEN) {
      this.cutReply(); // what was heard of a reply still being spoken is kept
      this.socket.send(JSON.stringify({ type: "chatlpt.hangup" })); // the server ends it and says so
      return;
    }
    if (this.call) void this.deps.end(this.call.id).catch(() => undefined);
    this.finish("hangup");
  }

  private onMic(pcm: Int16Array) {
    if (this.socket?.readyState !== OPEN || (this.state !== "listening" && this.state !== "speaking")) return;
    for (const frame of this.frames.push(pcm)) {
      this.socket.send(JSON.stringify({ type: "input_audio_buffer.append", audio: encodePcm16(frame) }));
    }
  }

  private onEvent(raw: string) {
    let event: Record<string, unknown>;
    try {
      event = JSON.parse(raw);
    } catch {
      return;
    }
    const itemId = typeof event.item_id === "string" ? event.item_id : "";
    switch (event.type) {
      case "chatlpt.live":
        this.call = event.call as VoiceCall;
        this.set("listening");
        break;
      case "chatlpt.message":
        this.listener.message(event.message as Message);
        break;
      case "chatlpt.image":
        this.listener.image(event.image as GeneratedImage);
        break;
      case "chatlpt.ended": {
        const call = event.call as VoiceCall;
        this.finish(call.ending ?? "closed", typeof event.message === "string" ? event.message : undefined, call);
        break;
      }
      case "input_audio_buffer.speech_started":
        this.cutReply();
        break;
      case "response.audio.done":
        if (itemId) this.finished.add(itemId);
        break;
      case "response.audio.delta":
        if (!this.discarded.has(itemId) && typeof event.delta === "string" && this.player) {
          this.player.enqueue(itemId, decodePcm16(event.delta));
          if (this.state === "listening") this.set("speaking");
        }
        break;
      case "response.audio_transcript.delta":
        if (!this.discarded.has(itemId) && typeof event.delta === "string") {
          this.partialText += event.delta;
          this.listener.partial(this.partialText);
        }
        break;
      case "response.audio_transcript.done":
      case "response.done":
        this.partialText = "";
        this.listener.partial(null);
        break;
    }
  }

  /** The user spoke over a reply or hung up: silence it now and keep only what they heard. A reply the
   * runner finished sending and the user heard to its end is left whole. */
  private cutReply() {
    const cut = this.player?.flush() ?? null;
    this.partialText = "";
    this.listener.partial(null);
    if (this.state === "speaking") this.set("listening");
    if (!cut || (!cut.playing && this.finished.has(cut.itemId)) || this.socket?.readyState !== OPEN) return;
    this.discarded.add(cut.itemId);
    this.socket.send(
      JSON.stringify({ type: "conversation.item.truncate", item_id: cut.itemId, content_index: 0, audio_end_ms: cut.playedMs }),
    );
  }

  private set(state: VoiceState, detail: Parameters<VoiceListener["state"]>[1] = {}) {
    this.state = state;
    this.listener.state(state, detail);
  }

  /** The one way out: release the microphone, the audio and the socket, once. */
  private finish(ending: VoiceEnding, message?: string, call?: VoiceCall) {
    if (this.ended) return;
    this.ended = true;
    this.mic?.stop();
    this.player?.close();
    const socket = this.socket;
    this.socket = null;
    if (socket) {
      socket.onclose = null;
      if (socket.readyState === OPEN) socket.close(1000, "done");
    }
    this.set("ended", { ending, message, call: call ?? this.call ?? undefined });
  }
}
