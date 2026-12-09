// The browser's audio for a voice call: the microphone through an AudioWorklet, and a bounded playback
// queue that knows how much of each reply item was actually heard (for barge-in truncation).
import { pcm16ToFloat32, toPcm16, VOICE_RATE } from "./pcm";

export interface Mic {
  stop(): void;
}

export interface Player {
  /** Queue an item's audio. Returns false when the queue is full and the chunk was dropped. */
  enqueue(itemId: string, pcm: Int16Array): boolean;
  /** Stop at once; the item that was playing and how many milliseconds of it were heard. */
  flush(): { itemId: string; playedMs: number } | null;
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

export class WebAudioPlayer implements Player {
  private readonly context = new AudioContext({ sampleRate: VOICE_RATE });
  private sources: AudioBufferSourceNode[] = [];
  private cursor = 0; // context time the next chunk starts
  private starts: { itemId: string; at: number }[] = [];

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
    if (!this.starts.length || this.starts[this.starts.length - 1].itemId !== itemId) this.starts.push({ itemId, at });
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
    const heard = [...this.starts].reverse().find((s) => s.at <= now) ?? null;
    for (const source of this.sources) {
      source.onended = null;
      source.stop();
    }
    const wasPlaying = this.playing;
    this.sources = [];
    this.starts = [];
    this.cursor = now;
    if (!heard || !wasPlaying) return null;
    return { itemId: heard.itemId, playedMs: Math.max(0, Math.round((now - heard.at) * 1000)) };
  }

  close() {
    this.flush();
    void this.context.close();
  }
}
