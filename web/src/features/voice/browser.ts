import { endVoiceCall, startVoiceCall, voiceSocketUrl } from "@/api/voice";
import { openMic, WebAudioPlayer } from "./audio";
import type { VoiceDeps } from "./controller";

export const browserVoice: VoiceDeps = {
  start: startVoiceCall,
  end: endVoiceCall,
  openSocket: (path) => new WebSocket(voiceSocketUrl(path)),
  openMic,
  openPlayer: (onIdle) => new WebAudioPlayer(onIdle),
};
