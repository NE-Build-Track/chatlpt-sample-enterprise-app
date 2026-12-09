import { useCallback, useEffect, useRef, useState } from "react";
import { useQueryClient } from "@tanstack/react-query";
import { conversationKeys } from "@/api/conversations";
import type { VoiceCall, VoiceEnding } from "@/api/schemas";
import { voiceKeys } from "@/api/voice";
import { browserVoice } from "./browser";
import { type VoiceDeps, VoiceController, type VoiceState } from "./controller";

export interface VoiceCallView {
  state: VoiceState;
  active: boolean;
  ending?: VoiceEnding;
  message?: string;
  call?: VoiceCall; // the ended call, with its live time and retail
  partial: string | null;
  start: () => void;
  hangUp: () => void;
}

/** A voice call in this conversation. Leaving the conversation hangs up. */
export function useVoiceCall(conversationId: string, deps: VoiceDeps = browserVoice): VoiceCallView {
  const client = useQueryClient();
  const controller = useRef<VoiceController | null>(null);
  const [state, setState] = useState<VoiceState>("idle");
  const [detail, setDetail] = useState<{ ending?: VoiceEnding; message?: string; call?: VoiceCall }>({});
  const [partial, setPartial] = useState<string | null>(null);

  const refresh = useCallback(() => {
    void client.invalidateQueries({ queryKey: conversationKeys.one(conversationId) });
  }, [client, conversationId]);

  const start = useCallback(() => {
    controller.current?.hangUp();
    setDetail({});
    const call = new VoiceController(deps, {
      state: (next, info) => {
        setState(next);
        if (next === "ended") {
          setDetail({ ending: info.ending, message: info.message, call: info.call });
          setPartial(null);
          refresh();
          void client.invalidateQueries({ queryKey: conversationKeys.all });
          void client.invalidateQueries({ queryKey: voiceKeys.availability });
          void client.invalidateQueries({ queryKey: ["usage", "me"] });
        }
      },
      message: refresh,
      image: refresh,
      partial: setPartial,
    });
    controller.current = call;
    void call.start(conversationId);
  }, [client, conversationId, deps, refresh]);

  const hangUp = useCallback(() => controller.current?.hangUp(), []);

  useEffect(() => () => controller.current?.hangUp(), [conversationId]);

  const active = state === "starting" || state === "listening" || state === "speaking";
  return { state, active, ...detail, partial, start, hangUp };
}

/** A call not yet started, whose start does something else first (a new chat creates its conversation). */
export function idleCall(start: () => void): VoiceCallView {
  return { state: "idle", active: false, partial: null, start, hangUp: () => {} };
}
