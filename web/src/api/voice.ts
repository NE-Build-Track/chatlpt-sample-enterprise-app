import { useQuery } from "@tanstack/react-query";
import { request } from "./client";
import { VoiceAvailability, VoiceCall, VoiceStarted } from "./schemas";

export const voiceKeys = { availability: ["voice"] as const };

export function useVoiceAvailability() {
  return useQuery({
    queryKey: voiceKeys.availability,
    queryFn: () => request(VoiceAvailability, "/api/voice"),
    staleTime: 30_000,
  });
}

export function startVoiceCall(conversationId: string) {
  return request(VoiceStarted, `/api/conversations/${conversationId}/voice`, { method: "POST" });
}

export function endVoiceCall(callId: string) {
  return request(VoiceCall, `/api/voice/calls/${callId}/end`, { method: "POST" });
}

/** The call's socket on this page's own origin: the server refuses any other Origin. */
export function voiceSocketUrl(path: string, location: Pick<Location, "protocol" | "host"> = window.location) {
  return `${location.protocol === "https:" ? "wss" : "ws"}://${location.host}${path}`;
}
