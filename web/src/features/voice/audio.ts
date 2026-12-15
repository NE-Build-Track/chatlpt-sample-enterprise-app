// The browser's audio for a voice call: the microphone through an AudioWorklet, and a bounded playback
// queue that knows how much of each reply item was actually heard (for truncating a reply the user cut).
import { pcm16ToFloat32, toPcm16, VOICE_RATE } from "./pcm";

export interface Mic {
  stop(): void;
}

export interface Player {
  /** Queue an item's audio. Returns false when the queue is full and the chunk was dropped. */
  enqueue(itemId: string, pcm: Int16Array): boolean;
  /** Stop at once: the reply heard last, how many milliseconds of its audio were heard, and whether it was
   * still playing (a slow runner leaves silent gaps between its bursts). */
  flush(): { itemId: string; playedMs: number; playing: boolean } | null;
  readonly playing: boolean;
  close(): void;
}

export async function openMic(onPcm: (pcm: Int16Array) => void): Promise<Mic> {
  const stream = await navigator.mediaDevices.getUserMedia({
    audio: { channelCount: 1, echoCancellation: true, noiseSuppression: true, autoGainControl: true },
  });
  const context = new AudioContext();
  try {
    await context.audioWorklet.addModule(new URL("./mic-processor.js", import.meta.url));
    const source = context.createMediaStreamSource(stream);
    const node = new AudioWorkletNode(context, "chatlpt-mic");
    node.port.onmessage = (event: MessageEvent<Float32Array>) => onPcm(toPcm16(event.data, context.sampleRate));
    source.connect(node);
  } catch (error) {
    stream.getTracks().forEach((t) => t.stop());
    void context.close();
    throw error;
  }
  return {
    stop() {
      stream.getTracks().forEach((t) => t.stop());
      void context.close();
    },
  };
}

const MAX_QUEUED_S = 30; // a reply further ahead than this is dropped, not buffered without bound

/** One chunk as scheduled: its item, and when it plays in the audio context's seconds. */
export interface Scheduled {
  itemId: string;
  at: number;
  duration: number;
}

/** The reply heard last by `now`, and how much of its audio was heard: chunk by chunk, so the silence between
 * bursts is not counted (the runner refuses a truncate past the audio it sent). */
export function lastHeard(chunks: readonly Scheduled[], now: number): { itemId: string; playedMs: number } | null {
  const started = chunks.filter((c) => c.at <= now);
  const last = started.at(-1);
  if (!last) return null;
  const heard = started.filter((c) => c.itemId === last.itemId).reduce((s, c) => s + Math.min(now - c.at, c.duration), 0);
  return { itemId: last.itemId, playedMs: Math.round(heard * 1000) };
}

export class WebAudioPlayer implements Player {
  private readonly context = new AudioContext({ sampleRate: VOICE_RATE });
  private sources: AudioBufferSourceNode[] = [];
  private cursor = 0; // context time the next chunk starts
  private chunks: Scheduled[] = []; // since the last flush: a reply's chunks until another reply has played

  private readonly onIdle: () => void;

  constructor(onIdle: () => void = () => {}) {
    this.onIdle = onIdle;
  }

  get playing() {
    return this.cursor > this.context.currentTime;
  }

  enqueue(itemId: string, pcm: Int16Array): boolean {
    const now = this.context.currentTime;
    if (this.cursor - now > MAX_QUEUED_S) return false;
    void this.context.resume();
    const buffer = this.context.createBuffer(1, pcm.length, VOICE_RATE);
    buffer.copyToChannel(pcm16ToFloat32(pcm) as Float32Array<ArrayBuffer>, 0);
    const source = this.context.createBufferSource();
    source.buffer = buffer;
    source.connect(this.context.destination);
    const at = Math.max(now, this.cursor);
    if (this.chunks.at(-1)?.itemId !== itemId) {
      // a new reply: forget replies played out, keep any still playing
      const playing = new Set(this.chunks.filter((c) => c.at + c.duration > now).map((c) => c.itemId));
      this.chunks = this.chunks.filter((c) => playing.has(c.itemId));
    }
    this.chunks.push({ itemId, at, duration: buffer.duration });
    source.start(at);
    this.cursor = at + buffer.duration;
    source.onended = () => {
      this.sources = this.sources.filter((s) => s !== source);
      if (!this.sources.length) this.onIdle();
    };
    this.sources.push(source);
    return true;
  }

  flush() {
    const now = this.context.currentTime;
    const heard = lastHeard(this.chunks, now);
    const playing = this.playing;
    for (const source of this.sources) {
      source.onended = null;
      source.stop();
    }
    this.sources = [];
    this.chunks = [];
    this.cursor = now;
    return heard && { ...heard, playing };
  }

  close() {
    this.flush();
    void this.context.close();
  }
}
