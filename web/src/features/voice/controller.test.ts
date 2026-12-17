import { describe, expect, it, vi } from "vitest";
import type { VoiceStarted } from "@/api/schemas";
import type { Mic, Player } from "./audio";
import { type SocketLike, type VoiceDeps, VoiceController, type VoiceListener, type VoiceState } from "./controller";
import { encodePcm16 } from "./pcm";

const STARTED: VoiceStarted = {
  call: {
    id: "call-1",
    user_id: "u",
    conversation_id: "c",
    state: "starting",
    max_duration_s: 120,
    voice: "af_heart",
    created_at: "2026-12-08T00:00:00Z",
  },
  socket_path: "/api/voice/calls/call-1/socket",
};

class FakeSocket implements SocketLike {
  sent: Record<string, unknown>[] = [];
  readyState = 1;
  closed: [number | undefined, string | undefined] | null = null;
  onopen: ((event: Event) => void) | null = null;
  onmessage: ((event: MessageEvent) => void) | null = null;
  onclose: ((event: CloseEvent) => void) | null = null;
  send(data: string) {
    this.sent.push(JSON.parse(data));
  }
  close(code?: number, reason?: string) {
    this.closed = [code, reason];
    this.readyState = 3;
  }
  server(event: Record<string, unknown>) {
    this.onmessage?.({ data: JSON.stringify(event) } as MessageEvent);
  }
  types() {
    return this.sent.map((e) => e.type);
  }
}

class FakePlayer implements Player {
  queued: { itemId: string; samples: number }[] = [];
  heard: string | null = null; // the reply heard last, still known after its audio has played out
  closed = false;
  playedMs = 640;
  get playing() {
    return this.queued.length > 0;
  }
  enqueue(itemId: string, pcm: Int16Array) {
    this.queued.push({ itemId, samples: pcm.length });
    this.heard = itemId;
    return true;
  }
  /** Everything queued has been played: a gap while the runner speaks its next burst. */
  drain() {
    this.queued = [];
  }
  flush() {
    const [heard, playing] = [this.heard, this.playing];
    this.queued = [];
    this.heard = null;
    return heard ? { itemId: heard, playedMs: this.playedMs, playing } : null;
  }
  close() {
    this.closed = true;
  }
}

function setup(overrides: Partial<VoiceDeps> = {}) {
  const socket = new FakeSocket();
  const player = new FakePlayer();
  const micStop = vi.fn();
  let speak: (pcm: Int16Array) => void = () => {};
  const states: { state: VoiceState; ending?: string }[] = [];
  const listener: VoiceListener = {
    state: (state, detail) => states.push({ state, ending: detail.ending }),
    message: vi.fn(),
    image: vi.fn(),
    partial: vi.fn(),
  };
  const deps: VoiceDeps = {
    start: vi.fn(async () => STARTED),
    end: vi.fn(async () => undefined),
    openSocket: vi.fn(() => socket),
    openMic: vi.fn(async (onPcm) => {
      speak = onPcm;
      return { stop: micStop } satisfies Mic;
    }),
    openPlayer: () => player,
    ...overrides,
  };
  const controller = new VoiceController(deps, listener);
  return { controller, socket, player, micStop, states, listener, deps, speak: (pcm: Int16Array) => speak(pcm) };
}

const delta = (itemId: string) => ({ type: "response.audio.delta", item_id: itemId, delta: encodePcm16(new Int16Array(480)) });

describe("VoiceController", () => {
  it("asks for the microphone before starting, then sends 100 ms frames once live", async () => {
    const t = setup();
    await t.controller.start("c");
    expect(t.deps.openSocket).toHaveBeenCalledWith(STARTED.socket_path);
    t.speak(new Int16Array(2400)); // before live: nothing is sent
    expect(t.socket.sent).toEqual([]);
    t.socket.server({ type: "chatlpt.live", call: { ...STARTED.call, state: "live" } });
    t.speak(new Int16Array(3000));
    expect(t.socket.types()).toEqual(["input_audio_buffer.append"]);
    expect(t.states.map((s) => s.state)).toEqual(["starting", "listening"]);
  });

  it("plays the reply, and on barge-in silences it, truncates at what was heard and drops its late audio", async () => {
    const t = setup();
    await t.controller.start("c");
    t.socket.server({ type: "chatlpt.live", call: STARTED.call });
    t.socket.server(delta("a1"));
    expect(t.controller.state).toBe("speaking");
    t.socket.server({ type: "input_audio_buffer.speech_started" });
    expect(t.socket.sent.at(-1)).toEqual({ type: "conversation.item.truncate", item_id: "a1", content_index: 0, audio_end_ms: 640 });
    expect(t.controller.state).toBe("listening");
    t.socket.server(delta("a1")); // late chunk of the interrupted reply
    expect(t.player.queued).toEqual([]);
    t.socket.server(delta("a2")); // the next reply plays
    expect(t.player.queued.map((q) => q.itemId)).toEqual(["a2"]);
  });

  it("cuts a reply the runner is still sending in the silence between its bursts", async () => {
    const t = setup();
    await t.controller.start("c");
    t.socket.server({ type: "chatlpt.live", call: STARTED.call });
    t.socket.server(delta("a1"));
    t.player.drain();
    t.socket.server({ type: "input_audio_buffer.speech_started" });
    expect(t.socket.sent.at(-1)).toEqual({ type: "conversation.item.truncate", item_id: "a1", content_index: 0, audio_end_ms: 640 });
    t.socket.server(delta("a1")); // its next burst, after the cut
    expect(t.player.queued).toEqual([]);
  });

  it("leaves a reply heard to its end alone, and cuts one still playing after the runner finished it", async () => {
    const t = setup();
    await t.controller.start("c");
    t.socket.server({ type: "chatlpt.live", call: STARTED.call });
    t.socket.server(delta("a1"));
    t.socket.server({ type: "response.audio.done", item_id: "a1" });
    t.player.drain();
    t.socket.server({ type: "input_audio_buffer.speech_started" });
    expect(t.socket.types()).not.toContain("conversation.item.truncate");
    t.socket.server(delta("a2"));
    t.socket.server({ type: "response.audio.done", item_id: "a2" });
    t.socket.server({ type: "input_audio_buffer.speech_started" }); // a2 is still playing
    expect(t.socket.sent.at(-1)).toMatchObject({ type: "conversation.item.truncate", item_id: "a2" });
  });

  it("hanging up mid-reply keeps what was heard: it cuts the reply, then hangs up", async () => {
    const t = setup();
    await t.controller.start("c");
    t.socket.server({ type: "chatlpt.live", call: STARTED.call });
    t.socket.server(delta("a1"));
    t.player.drain();
    t.controller.hangUp();
    expect(t.socket.types()).toEqual(["conversation.item.truncate", "chatlpt.hangup"]);
  });

  it("passes kept messages on, and ends with the server's reason, releasing everything once", async () => {
    const t = setup();
    await t.controller.start("c");
    t.socket.server({ type: "chatlpt.live", call: STARTED.call });
    t.socket.server({ type: "chatlpt.message", message: { id: "m1" } });
    expect(t.listener.message).toHaveBeenCalledWith({ id: "m1" });
    t.controller.hangUp();
    expect(t.socket.types()).toContain("chatlpt.hangup");
    t.socket.server({ type: "chatlpt.ended", call: { ...STARTED.call, state: "ended", ending: "hangup" } });
    expect(t.states.at(-1)).toEqual({ state: "ended", ending: "hangup" });
    expect(t.micStop).toHaveBeenCalledTimes(1);
    expect(t.player.closed).toBe(true);
    t.controller.hangUp();
    expect(t.states.filter((s) => s.state === "ended")).toHaveLength(1);
  });

  it("a dropped socket ends the call as disconnected", async () => {
    const t = setup();
    await t.controller.start("c");
    t.socket.server({ type: "chatlpt.live", call: STARTED.call });
    t.socket.onclose?.({ code: 1006 } as CloseEvent);
    expect(t.states.at(-1)).toEqual({ state: "ended", ending: "disconnected" });
    expect(t.micStop).toHaveBeenCalled();
  });

  it("a socket the server closed as it restarted ends the call as the engine stopping", async () => {
    const t = setup();
    await t.controller.start("c");
    t.socket.server({ type: "chatlpt.live", call: STARTED.call });
    t.socket.onclose?.({ code: 1012 } as CloseEvent);
    expect(t.states.at(-1)).toEqual({ state: "ended", ending: "engine_stopped" });
  });

  it("hanging up while the browser asks for the microphone releases it and starts nothing", async () => {
    let allow: (mic: Mic) => void = () => {};
    const t = setup({ openMic: vi.fn(() => new Promise<Mic>((resolve) => (allow = resolve))) });
    const starting = t.controller.start("c");
    t.controller.hangUp();
    allow({ stop: t.micStop }); // the person allows it after hanging up
    await starting;
    expect(t.micStop).toHaveBeenCalledTimes(1);
    expect(t.deps.start).not.toHaveBeenCalled();
    expect(t.states.map((s) => [s.state, s.ending])).toEqual([["starting", undefined], ["ended", "hangup"]]);
  });

  it("a refused microphone starts nothing", async () => {
    const t = setup({ openMic: vi.fn(async () => Promise.reject(new Error("denied"))) });
    await t.controller.start("c");
    expect(t.deps.start).not.toHaveBeenCalled();
    expect(t.states.at(-1)?.ending).toBe("setup_failed");
  });
});
