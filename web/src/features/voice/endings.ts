import type { VoiceEnding } from "@/api/schemas";

// What the user is told when a call ends. Endings after the session opened are the engine's own.
export const ENDINGS: Record<VoiceEnding, string> = {
  hangup: "Call ended.",
  closed: "The voice agent hung up.",
  disconnected: "The connection dropped. Start a new voice chat to carry on.",
  max_duration: "The call reached its time limit.",
  quota: "Today's voice time is used up.",
  idle: "The call went quiet for too long and was closed.",
  released: "The network released the voice agent. Start a new voice chat to carry on.",
  interrupted: "The network lost the call. Start a new voice chat to carry on.",
  funding_stopped: "The network stopped funding the call. Try again in a minute.",
  engine_stopped: "ChatLPT is restarting. Try again in a minute.",
  busy: "The voice agent is busy with another call. Try again in a minute.",
  allowance_exhausted: "Your network allowance is used up. An admin needs to top it up.",
  unavailable: "Voice is unavailable right now.",
  setup_failed: "The call could not be set up.",
  abandoned: "The call was cut off by a restart.",
  never_connected: "The call never connected.",
};
