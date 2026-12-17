import type { Message } from "@/api/schemas";

/** The id of the reply "Continue generating" belongs to: the latest one. A continuation that failed is passed
 *  over, so the reply it was for can be asked again (the server does the same, D24). */
export function continuable(messages: readonly Message[]): string | undefined {
  const lost = (m: Message) => Boolean(m.continues_message_id) && (m.state === "failed" || m.state === "uncertain");
  return messages.findLast((m) => m.role === "assistant" && !lost(m))?.id;
}
