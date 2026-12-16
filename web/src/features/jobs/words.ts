import type { Job, JobDetail } from "@/api/schemas";
import { isOpen } from "@/api/jobs";
import { formatMoney } from "@/features/usage/format";

export const MODES: Record<Job["mode"], string> = {
  immediate: "Right away",
  async: "In the background",
  session: "Live call",
};

const KINDS: Record<Job["kind"], string> = { chat: "Chat reply", image: "Picture", voice: "Voice call" };
const STATES: Record<Job["state"], string> = {
  queued: "Waiting",
  running: "Running",
  succeeded: "Done",
  failed: "Failed",
  uncertain: "Uncertain",
  cancelled: "Cancelled",
};

export const kindOf = (job: Job) => KINDS[job.kind];
export const stateOf = (job: Job) => STATES[job.state];

/** What the job cost the user. An open job's cost is not known, which is never shown as $0. */
export function costOf(job: Job): string {
  if (job.retail && Number(job.retail.amount) > 0) return formatMoney(job.retail);
  return isOpen(job) ? "Pending" : "Not charged";
}

/** The same with its reason, for the job's own page. */
export function costLine(job: JobDetail): string {
  if (isOpen(job)) return job.price ? `Pending: ${formatMoney(job.price)} if the picture arrives` : "Pending until it ends";
  if (costOf(job) !== "Not charged") return formatMoney(job.retail);
  if (job.state === "uncertain") return "Not charged: it may have run, but you did not get the result";
  if (job.state === "succeeded" && job.kind === "chat") return "Not charged: no usage was reported";
  return "Not charged";
}

export const when = (iso: string) => new Date(iso).toLocaleString(undefined, { dateStyle: "medium", timeStyle: "short" });
