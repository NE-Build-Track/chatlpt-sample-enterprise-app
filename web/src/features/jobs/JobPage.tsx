import type { ReactNode } from "react";
import { Link, useParams } from "react-router";
import { HttpError } from "@/api/client";
import { isOpen, useCancelJob, useJob } from "@/api/jobs";
import type { JobDetail } from "@/api/schemas";
import { Button } from "@/components/ui/button";
import { formatTokens } from "@/features/usage/format";
import { ENDINGS } from "@/features/voice/endings";
import { StateBadge } from "./StateBadge";
import { costLine, kindOf, MODES, when } from "./words";

// One job by its id: what it gave or why it gave nothing, and what it cost the user (D42, D44).
export function JobPage() {
  const { jobId = "" } = useParams();
  const job = useJob(jobId);
  return (
    <div className="mx-auto w-full max-w-2xl space-y-6 overflow-y-auto p-6">
      <Button variant="outline" size="sm" asChild><Link to="/jobs">All jobs</Link></Button>
      {job.data ? (
        <Details job={job.data} />
      ) : job.isError ? (
        <p role="alert" className="text-sm">
          {job.error instanceof HttpError && job.error.status === 404 ? "There is no such job." : "This job could not be loaded. Try again."}
        </p>
      ) : (
        <p className="text-sm text-muted-foreground">Loading…</p>
      )}
    </div>
  );
}

function Details({ job }: { job: JobDetail }) {
  const cancel = useCancelJob(job.id);
  const rows: [string, ReactNode][] = [
    ["What", kindOf(job)],
    ["How", MODES[job.mode]],
    ["Asked", when(job.created_at)],
    ["Cost to you", costLine(job)],
  ];
  if (job.started_at) rows.push(["Started", when(job.started_at)]);
  if (job.ended_at) rows.push(["Ended", when(job.ended_at)]);
  if (job.seconds !== null) rows.push(["Length", `${job.seconds} s`]);
  if (job.kind === "chat" && !isOpen(job) && job.conversation_id) {  // the counts go with a deleted chat
    rows.push(["Tokens in / out", job.usage ? `${formatTokens(job.usage.prompt_tokens)} / ${formatTokens(job.usage.completion_tokens)}` : "No usage reported"]);
  }
  if (job.conversation_id) rows.push(["Chat", <Link key="chat" to={`/c/${job.conversation_id}`} className="underline">Open the chat</Link>]);
  rows.push(["Reference", <code key="reference" className="break-all text-xs select-all">{job.job_id ?? "None: it never reached the engine"}</code>]);

  return (
    <>
      <div className="flex items-start justify-between gap-4">
        <h1 className="min-w-0 break-words text-xl font-semibold">{job.title}</h1>
        <span aria-live="polite"><StateBadge job={job} /></span>
      </div>

      {job.problem && (
        <section role="alert" className="space-y-1 rounded-xl border border-destructive/50 p-4 text-sm">
          <h2 className="font-medium text-destructive">{job.problem.title}</h2>
          <p>{job.problem.what}</p>
          <p>{job.problem.next_step}</p>
        </section>
      )}
      {job.ending && <p className="text-sm">{ENDINGS[job.ending]}</p>}

      <section aria-label="Result" className="space-y-2 text-sm">
        {job.picture && <img src={job.picture} alt={job.title} className="h-auto max-w-full rounded-xl border" />}
        {job.text && <p className="whitespace-pre-wrap break-words rounded-xl bg-muted p-4">{job.text}</p>}
        {job.unavailable && <p className="text-muted-foreground">There is no result to show. {job.unavailable}</p>}
        {isOpen(job) && job.mode === "async" && (
          <p className="text-muted-foreground">
            {job.state === "queued" ? "It is waiting its turn." : "It is being drawn."} You can close this page and come back.
          </p>
        )}
      </section>

      <dl className="grid grid-cols-[auto_1fr] gap-x-6 gap-y-1.5 text-sm">
        {rows.map(([label, value]) => (
          <div key={label} className="contents">
            <dt className="text-muted-foreground">{label}</dt>
            <dd>{value}</dd>
          </div>
        ))}
      </dl>

      {job.can_cancel && <Button variant="outline" disabled={cancel.isPending} onClick={() => cancel.mutate()}>Cancel</Button>}
      {cancel.error && <p role="alert" className="text-sm text-destructive">{cancel.error.message}</p>}
    </>
  );
}
