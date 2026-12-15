import { describe, expect, it } from "vitest";
import { lastHeard } from "./audio";

// chunks as the player schedules them: context seconds
const chunk = (itemId: string, at: number, duration: number) => ({ itemId, at, duration });

describe("lastHeard", () => {
  it("counts the audio heard, not the silence between a slow runner's bursts", () => {
    // two 1 s bursts of one reply, 3 s apart: 4 s after it began, 1.5 s of it has been heard
    const chunks = [chunk("a1", 0, 1), chunk("a1", 3, 1)];
    expect(lastHeard(chunks, 3.5)).toEqual({ itemId: "a1", playedMs: 1500 });
  });

  it("counts a reply heard to its end, and nothing scheduled after now", () => {
    expect(lastHeard([chunk("a1", 0, 1.2)], 5)).toEqual({ itemId: "a1", playedMs: 1200 });
    expect(lastHeard([chunk("a1", 2, 1)], 1)).toBeNull();
  });

  it("names the reply heard last", () => {
    const chunks = [chunk("a1", 0, 1), chunk("a2", 1, 1), chunk("a2", 2, 1)];
    expect(lastHeard(chunks, 2.25)).toEqual({ itemId: "a2", playedMs: 1250 });
    expect(lastHeard(chunks, 0.5)).toEqual({ itemId: "a1", playedMs: 500 });
  });
});
