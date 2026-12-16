import { z } from "zod";

// Mirrors src/chatlpt/contracts. Money and prices are decimal strings; never parse them as floats for math.
export const Money = z.object({ amount: z.string(), currency: z.literal("USD") });
export type Money = z.infer<typeof Money>;

export const User = z.object({
  id: z.string(),
  email: z.string(),
  display_name: z.string(),
  is_admin: z.boolean(),
  disabled: z.boolean(),
  created_at: z.string(),
  email_verified: z.boolean(),
  company_email: z.string().nullable().default(null), // of the connected company account: shown only (D43)
});
export type User = z.infer<typeof User>;

// The address to show for a person. An account made by company sign-in has a placeholder in ``email`` (D43):
// company+<id>@invalid, which signup refuses. ``company+ann@corp.example`` is somebody's own address.
export function shownEmail(user: User): string {
  const company = user.email.startsWith("company+") && user.email.endsWith("@invalid");
  return company ? (user.company_email ?? "Company account") : user.email;
}

export const ClaimDetails = z.object({ email: z.string(), provider: z.string() });
export const SignedIn = z.object({ user: User, next: z.string() });

export const TokenUsage = z.object({
  prompt_tokens: z.number(),
  completion_tokens: z.number(),
  reasoning_tokens: z.number().default(0),
  cached_prompt_tokens: z.number().default(0),
});
export type TokenUsage = z.infer<typeof TokenUsage>;

export const ToolCall = z.object({ id: z.string(), name: z.string(), arguments: z.record(z.string(), z.unknown()) });
export type ToolCall = z.infer<typeof ToolCall>;

export const GeneratedImage = z.object({
  id: z.string(),
  message_id: z.string(),
  conversation_id: z.string(),
  prompt: z.string(),
  image_size: z.string(),
  width: z.number(),
  height: z.number(),
  seed: z.number().nullable().optional(),
  content_type: z.string(),
  size_bytes: z.number(),
  job_id: z.string().nullable().optional(),
  orchestrator_url: z.string().nullable().optional(),
  retail: Money.nullable().optional(),
  expired: z.boolean().default(false),
  created_at: z.string(),
});
export type GeneratedImage = z.infer<typeof GeneratedImage>;

export const Message = z.object({
  id: z.string(),
  conversation_id: z.string(),
  role: z.enum(["system", "user", "assistant", "tool"]),
  kind: z.enum(["text", "tool_call"]).default("text"),
  content: z.string(),
  reasoning: z.string().nullable().optional(),
  tool_calls: z.array(ToolCall).default([]),
  images: z.array(GeneratedImage).default([]),
  state: z.enum(["streaming", "complete", "failed", "uncertain"]).default("complete"),
  job_id: z.string().nullable().optional(),
  orchestrator_url: z.string().nullable().optional(),
  usage: TokenUsage.nullable().optional(),
  retail: Money.nullable().optional(),
  finish_reason: z.string().nullable().optional(),
  continues_message_id: z.string().nullable().optional(),
  dropped_turns: z.number().nullable().optional(),
  error: z.string().nullable().optional(),
  voice_call_id: z.string().nullable().optional(), // spoken in this voice call: its transcript (D32)
  created_at: z.string(),
});
export type Message = z.infer<typeof Message>;

export const ThinkingLevel = z.enum(["off", "low", "medium", "high"]);
export type ThinkingLevel = z.infer<typeof ThinkingLevel>;

export const Conversation = z.object({
  id: z.string(),
  user_id: z.string(),
  title: z.string(),
  thinking: ThinkingLevel.default("medium"),
  created_at: z.string(),
  updated_at: z.string(),
});
export type Conversation = z.infer<typeof Conversation>;

export const UsageTotals = z.object({
  user_id: z.string().nullable(),
  start: z.string(),
  end: z.string(),
  replies: z.number(),
  prompt_tokens: z.number(),
  completion_tokens: z.number(),
  reasoning_tokens: z.number(),
  retail: Money,
  images: z.number().default(0),
  voice_calls: z.number().default(0),
});
export type UsageTotals = z.infer<typeof UsageTotals>;

// For admins only: what the network charged beside what customers paid (D42).
export const BothBooks = UsageTotals.extend({
  wholesale: Money, // delivered network spend (D29)
  wholesale_failed: Money, // paid, with no usable result: failed after payment plus uncertain
  wholesale_pending: z.number(),
});
export type BothBooks = z.infer<typeof BothBooks>;

export const ConversationOut = z.object({ conversation: Conversation, messages: z.array(Message), totals: UsageTotals });
export type ConversationOut = z.infer<typeof ConversationOut>;

export const ModelInfo = z.object({ app: z.string(), model_id: z.string(), max_model_len: z.number(), observed_at: z.string() });
export const PriceTable = z.object({
  model: z.string(),
  vendor: z.string(),
  region: z.string(),
  currency: z.literal("USD"),
  input_per_m: z.string(),
  output_per_m: z.string(),
  cached_input_per_m: z.string().nullable(),
  thinking_output_per_m: z.string().nullable(),
  source_url: z.string(),
  observed_at: z.string(),
});
export const ModelOut = z.object({
  app: z.string(),
  chat_available: z.boolean(),
  reason: z.string().nullable(),
  images_available: z.boolean().default(false),
  image_app: z.string().nullable().optional(),
  thinking_available: z.boolean().default(true),
  model: ModelInfo.nullable(),
  prices: PriceTable,
});
export type ModelOut = z.infer<typeof ModelOut>;

// ``password`` is email and password; ``company`` is the company's own sign-in (D43).
export const Providers = z.object({
  providers: z.array(z.string()),
  allow_signup: z.boolean(),
  password: z.boolean().default(true),
  company: z.boolean().default(false),
});
export type Providers = z.infer<typeof Providers>;

export const ReplyEvent = z.object({
  type: z.enum(["start", "reasoning", "content", "tool_call", "image", "usage", "done", "error"]),
  user_message: Message.nullable().optional(),
  image: GeneratedImage.nullable().optional(),
  dropped_turns: z.number().default(0),
  message: Message.nullable().optional(),
  text: z.string().default(""),
  error: z.string().nullable().optional(),
  retry_after_s: z.number().nullable().optional(),
});
export type ReplyEvent = z.infer<typeof ReplyEvent>;

export const UserRow = z.object({ user: User, totals: BothBooks.nullable() });
export type UserRow = z.infer<typeof UserRow>;

export const ApiError = z.object({ error: z.string(), type: z.string().optional() });

// Voice calls (plan 09, D32). Endings after the session opened are the engine's own (builder-core ISS-27).
export const VoiceEnding = z.enum([
  "closed",
  "idle",
  "max_duration",
  "released",
  "funding_stopped",
  "engine_stopped",
  "interrupted",
  "hangup",
  "disconnected",
  "quota",
  "busy",
  "allowance_exhausted",
  "unavailable",
  "setup_failed",
  "abandoned",
  "never_connected",
]);
export type VoiceEnding = z.infer<typeof VoiceEnding>;

export const VoiceCall = z.object({
  id: z.string(),
  user_id: z.string(),
  conversation_id: z.string(),
  state: z.enum(["starting", "live", "ended"]),
  ending: VoiceEnding.nullable().optional(),
  session_id: z.string().nullable().optional(),
  max_duration_s: z.number(),
  voice: z.string(),
  created_at: z.string(),
  live_at: z.string().nullable().optional(),
  ended_at: z.string().nullable().optional(),
  first_audio_ms: z.number().nullable().optional(),
  retail: Money.nullable().optional(),
});
export type VoiceCall = z.infer<typeof VoiceCall>;

export const VoicePriceTable = z.object({
  currency: z.literal("USD"),
  per_minute: z.string(),
  effective_date: z.string(),
  source: z.string(),
});

export const VoiceAvailability = z.object({
  enabled: z.boolean(),
  available: z.boolean(),
  reason: z.string().nullable().optional(),
  voice: z.string().nullable().optional(),
  max_duration_s: z.number().nullable().optional(),
  seconds_left_today: z.number().nullable().optional(),
  price: VoicePriceTable.nullable().optional(),
});
export type VoiceAvailability = z.infer<typeof VoiceAvailability>;

export const VoiceStarted = z.object({ call: VoiceCall, socket_path: z.string() });
export type VoiceStarted = z.infer<typeof VoiceStarted>;

// ``mcp_url`` is null when this ChatLPT serves no MCP; ``account`` when no company account is connected.
export const ConnectStatus = z.object({
  mcp_url: z.string().nullable(),
  account: z.object({ email: z.string().nullable(), can_disconnect: z.boolean().default(true) }).nullable(),
});
export type ConnectStatus = z.infer<typeof ConnectStatus>;

// A user's own work in every mode (D44). Modes are the engine's: "async" is drawn in the background, "session" is a call.
export const Job = z.object({
  id: z.string(),
  kind: z.enum(["chat", "image", "voice"]),
  mode: z.enum(["immediate", "async", "session"]),
  state: z.enum(["queued", "running", "succeeded", "failed", "uncertain", "cancelled"]),
  title: z.string(),
  conversation_id: z.string().nullable(),
  job_id: z.string().nullable(),
  retail: Money.nullable(),
  created_at: z.string(),
  ended_at: z.string().nullable(),
});
export type Job = z.infer<typeof Job>;

export const JobPage = z.object({ jobs: z.array(Job), next: z.string().nullable() });

export const JobDetail = Job.extend({
  started_at: z.string().nullable(),
  text: z.string().nullable(),
  picture: z.string().nullable(),
  unavailable: z.string().nullable(),
  problem: z.object({ title: z.string(), what: z.string(), next_step: z.string() }).nullable(),
  usage: TokenUsage.nullable(),
  seconds: z.number().nullable(),
  ending: VoiceEnding.nullable(),
  price: Money.nullable(),
  can_cancel: z.boolean(),
});
export type JobDetail = z.infer<typeof JobDetail>;

export const PictureOffer = z.object({ available: z.boolean(), reason: z.string().nullable(), price: Money });
