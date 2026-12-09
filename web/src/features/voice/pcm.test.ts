import { describe, expect, it } from "vitest";
import { decodePcm16, encodePcm16, FrameBuffer, pcm16ToFloat32, toPcm16 } from "./pcm";

describe("pcm", () => {
  it("resamples 48 kHz to 24 kHz PCM16, clamped", () => {
    const input = new Float32Array([0, 0, 0.5, 0.5, 1, 1, -2, -2]);
    expect(Array.from(toPcm16(input, 48_000))).toEqual([0, 16383, 32767, -32768]);
  });

  it("upsamples 16 kHz by interpolation", () => {
    const out = toPcm16(new Float32Array([0, 0.5]), 16_000);
    expect(out.length).toBe(3);
    expect(out[0]).toBe(0);
  });

  it("round-trips base64 and floats", () => {
    const pcm = new Int16Array([0, 1, -1, 32767, -32768]);
    expect(Array.from(decodePcm16(encodePcm16(pcm)))).toEqual(Array.from(pcm));
    expect(pcm16ToFloat32(new Int16Array([-32768]))[0]).toBe(-1);
  });

  it("frames the microphone into fixed 100 ms chunks", () => {
    const frames = new FrameBuffer(4);
    expect(frames.push(new Int16Array([1, 2, 3]))).toEqual([]);
    const out = frames.push(new Int16Array([4, 5, 6, 7, 8, 9]));
    expect(out.map((f) => Array.from(f))).toEqual([
      [1, 2, 3, 4],
      [5, 6, 7, 8],
    ]);
  });
});
