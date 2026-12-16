// PCM16 at 24 kHz mono, base64 in JSON: the OpenAI Realtime audio format the voice runner speaks.

export const VOICE_RATE = 24_000;

/** Resample mono float samples to 24 kHz PCM16 (linear interpolation; a box average when shrinking). */
export function toPcm16(input: Float32Array, inputRate: number, outputRate = VOICE_RATE): Int16Array {
  const ratio = inputRate / outputRate;
  const length = Math.floor(input.length / ratio);
  const out = new Int16Array(length);
  for (let i = 0; i < length; i++) {
    const start = i * ratio;
    let sample: number;
    if (ratio > 1) {
      const end = Math.min(input.length, Math.floor(start + ratio));
      let sum = 0;
      for (let j = Math.floor(start); j < end; j++) sum += input[j];
      sample = sum / Math.max(1, end - Math.floor(start));
    } else {
      const j = Math.floor(start);
      const next = input[Math.min(j + 1, input.length - 1)];
      sample = input[j] + (next - input[j]) * (start - j);
    }
    const clamped = Math.max(-1, Math.min(1, sample));
    out[i] = clamped < 0 ? clamped * 0x8000 : clamped * 0x7fff;
  }
  return out;
}

export function pcm16ToFloat32(pcm: Int16Array): Float32Array {
  const out = new Float32Array(pcm.length);
  for (let i = 0; i < pcm.length; i++) out[i] = pcm[i] / 0x8000;
  return out;
}

export function encodePcm16(pcm: Int16Array): string {
  const bytes = new Uint8Array(pcm.buffer, pcm.byteOffset, pcm.byteLength);
  let binary = "";
  for (let i = 0; i < bytes.length; i += 0x8000) binary += String.fromCharCode(...bytes.subarray(i, i + 0x8000));
  return btoa(binary);
}

export function decodePcm16(base64: string): Int16Array {
  const binary = atob(base64);
  const bytes = new Uint8Array(binary.length - (binary.length % 2));
  for (let i = 0; i < bytes.length; i++) bytes[i] = binary.charCodeAt(i);
  return new Int16Array(bytes.buffer);
}

/** Collects PCM16 into fixed frames (100 ms by default), so the socket sees a steady, bounded frame size. */
export class FrameBuffer {
  private chunks: Int16Array[] = [];
  private size = 0;
  private readonly frame: number;

  constructor(frame = VOICE_RATE / 10) {
    this.frame = frame;
  }

  push(pcm: Int16Array): Int16Array[] {
    this.chunks.push(pcm);
    this.size += pcm.length;
    const frames: Int16Array[] = [];
    while (this.size >= this.frame) {
      const all = new Int16Array(this.size);
      let offset = 0;
      for (const c of this.chunks) {
        all.set(c, offset);
        offset += c.length;
      }
      frames.push(all.slice(0, this.frame));
      const rest = all.slice(this.frame);
      this.chunks = rest.length ? [rest] : [];
      this.size = rest.length;
    }
    return frames;
  }
}
