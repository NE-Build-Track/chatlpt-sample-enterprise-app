import { Mic, PhoneOff } from "lucide-react";
import { useVoiceAvailability } from "@/api/voice";
import { Button } from "@/components/ui/button";
import { ENDINGS } from "./endings";
import type { VoiceCallView } from "./useVoiceCall";

function callSummary(liveAt: string, endedAt: string, retail?: string) {
  const seconds = Math.max(0, Math.round((Date.parse(endedAt) - Date.parse(liveAt)) / 1000));
  const time = `${Math.floor(seconds / 60)}:${String(seconds % 60).padStart(2, "0")}`;
  return retail ? `${time} on the call · retail $${retail}.` : `${time} on the call.`;
}

const STATUS = { idle: "", starting: "Connecting…", listening: "Listening", speaking: "Speaking", ended: "" } as const;

/** "Start voice chat", the call's state while it runs, and why it ended. Hidden unless voice is on for you. */
export function VoiceBar({ call }: { call: VoiceCallView }) {
  const availability = useVoiceAvailability();
  const info = availability.data;
  if (!info?.enabled) return null;
  const price = info.price ? `$${info.price.per_minute}/min (list price from ${info.price.effective_date})` : "";
  const minutes = info.max_duration_s ? Math.floor(info.max_duration_s / 60) : null;
  return (
    <div className="px-4 pb-2">
      <div className="mx-auto flex w-full max-w-3xl flex-wrap items-center gap-3 text-sm">
        {call.active ? (
          <>
            <span className="inline-flex items-center gap-2 font-medium" aria-live="polite" data-voice-state={call.state}>
              <span className={call.state === "speaking" ? "size-2 animate-pulse rounded-full bg-primary" : "size-2 rounded-full bg-emerald-500"} />
              {STATUS[call.state]}
            </span>
            {call.partial && <span className="min-w-0 flex-1 truncate text-muted-foreground">{call.partial}</span>}
            <Button size="sm" variant="destructive" onClick={call.hangUp} className="ml-auto">
              <PhoneOff className="size-4" /> Hang up
            </Button>
          </>
        ) : (
          <>
            <Button size="sm" variant="secondary" onClick={call.start} disabled={!info.available} title={info.reason ?? undefined}>
              <Mic className="size-4" /> Start voice chat
            </Button>
            <span className="text-xs text-muted-foreground">
              {info.available
                ? `Speaks automatically while on. ${price}${minutes ? `, up to ${minutes} min a call` : ""}.`
                : (info.reason ?? "Voice is unavailable.")}
            </span>
            {call.state === "ended" && call.ending && (
              <span className="w-full text-xs text-muted-foreground" role="status" data-voice-ending={call.ending}>
                {call.message ?? ENDINGS[call.ending]}
                {call.call?.live_at && call.call.ended_at
                  ? ` ${callSummary(call.call.live_at, call.call.ended_at, call.call.retail?.amount)}`
                  : ""}
              </span>
            )}
          </>
        )}
      </div>
    </div>
  );
}
