// Plan 09 browser check: a voice chat in headless Chromium with a deterministic microphone (a WAV file).
// Usage: [CHROMIUM_PATH=...] node e2e/voice-smoke.mjs <base-url> <email> <password-file> <mic.wav> [<seconds>]
//
// Signs in, opens "/", clicks "Start voice chat" (a new conversation), and lets the looping microphone
// file speak: two spoken turns, then the file loops while a long answer plays, so the user talks over it
// (barge-in: playback stops and the reply is truncated at what was heard). Then it hangs up, reloads, and
// checks every bubble shows exactly once. Counts the audio the page received and the frames it sent, and
// keeps each truncate's audio_end_ms (how much of the answer the player had played).
import { readFileSync } from "node:fs";
import { chromium } from "playwright";

const [base, email, passwordFile, mic, seconds = "70"] = process.argv.slice(2);
const browser = await chromium.launch({
  executablePath: process.env.CHROMIUM_PATH || undefined, // another installed Chromium than the bundled one
  args: [
    "--use-fake-ui-for-media-stream",
    "--use-fake-device-for-media-stream",
    `--use-file-for-fake-audio-capture=${mic}`,
    // no autoplay override: playback starts from the "Start voice chat" click, as it must for a real user
  ],
});
const context = await browser.newContext({ viewport: { width: 1280, height: 900 } });
const page = await context.newPage();
const errors = [];
const frames = { sent: {}, received: {}, audioBytes: 0, truncatedAtMs: [] };
page.on("console", (msg) => msg.type() === "error" && errors.push(msg.text()));
page.on("pageerror", (err) => errors.push(`pageerror: ${err.message}`));
page.on("websocket", (ws) => {
  ws.on("framesent", ({ payload }) => {
    const event = JSON.parse(String(payload));
    frames.sent[event.type] = (frames.sent[event.type] ?? 0) + 1;
    // the player's clock at barge-in: above zero only if the page's audio actually played
    if (event.type === "conversation.item.truncate") frames.truncatedAtMs.push(event.audio_end_ms);
  });
  ws.on("framereceived", ({ payload }) => {
    const event = JSON.parse(String(payload));
    frames.received[event.type] = (frames.received[event.type] ?? 0) + 1;
    if (event.type === "response.audio.delta") frames.audioBytes += Math.floor((event.delta.length * 3) / 4);
  });
});

const login = await context.request.post(`${base}/api/auth/login`, {
  data: { email, password: readFileSync(passwordFile, "utf8").trim() },
  headers: { "x-chatlpt": "1" },
});
if (!login.ok()) throw new Error(`login ${login.status()}`);
await page.goto(`${base}/`, { waitUntil: "networkidle" });
const t0 = Date.now();
await page.getByRole("button", { name: "Start voice chat" }).click();
await page.waitForURL(/\/c\//, { timeout: 15000 });
await page.locator('[data-voice-state="listening"], [data-voice-state="speaking"]').first().waitFor({ timeout: 30000 });
const live = Date.now() - t0;
const states = new Set();
const deadline = Date.now() + Number(seconds) * 1000;
while (Date.now() < deadline) {
  const state = await page.locator("[data-voice-state]").getAttribute("data-voice-state").catch(() => null);
  if (state) states.add(state);
  if (!state) break; // the call ended by itself
  if ((frames.sent["conversation.item.truncate"] ?? 0) > 0 && (await page.getByText("interrupted: this is what you heard").count()) > 0) break;
  await page.waitForTimeout(250);
}
const hangUp = page.getByRole("button", { name: "Hang up" });
if (await hangUp.count()) await hangUp.click();
const ending = await page.locator("[data-voice-ending]").getAttribute("data-voice-ending", { timeout: 15000 });
await page.waitForTimeout(1000);
await page.screenshot({ path: "../.local/shots/e2e-voice.png", fullPage: false });
const conversationId = page.url().split("/c/")[1];
await page.reload({ waitUntil: "networkidle" });
const stored = await (await context.request.get(`${base}/api/conversations/${conversationId}`)).json();
const shown = {};
for (const m of stored.messages.filter((m) => m.kind === "text" && m.content)) {
  shown[m.content.slice(0, 40)] = await page.locator("main").getByText(m.content, { exact: true }).count();
}
const after = (await page.locator("main").innerText()).split("\n").filter((l) => l.trim());
console.log(
  JSON.stringify(
    {
      connect_to_live_ms: live,
      states: [...states],
      ending,
      frames,
      audio_seconds_received: +(frames.audioBytes / 48000).toFixed(2),
      stored: stored.messages.map((m) => ({ role: m.role, kind: m.kind, finish: m.finish_reason, voice: Boolean(m.voice_call_id), chars: m.content.length })),
      shown_once_after_reload: Object.values(shown).every((n) => n === 1),
      shown,
      interrupted_shown: after.some((l) => l.includes("interrupted: this is what you heard")),
      errors,
    },
    null,
    1,
  ),
);
await browser.close();
