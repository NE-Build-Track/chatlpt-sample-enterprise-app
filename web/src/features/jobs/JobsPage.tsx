import { type FormEvent, useState } from "react";
import { Link, useNavigate } from "react-router";
import { useAskForPicture, useJobs, usePictureOffer } from "@/api/jobs";
import { Button } from "@/components/ui/button";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { Textarea } from "@/components/ui/textarea";
import { formatMoney } from "@/features/usage/format";
import { StateBadge } from "./StateBadge";
import { costOf, kindOf, MODES, when } from "./words";

// The user's own work in every mode, newest first, and the form for a picture nobody has to wait for (D44).
export function JobsPage() {
  const jobs = useJobs();
  const rows = jobs.data?.pages.flatMap((page) => page.jobs) ?? [];
  return (
    <div className="mx-auto w-full max-w-4xl space-y-6 overflow-y-auto p-6">
      <div className="flex items-start justify-between gap-4">
        <div>
          <h1 className="text-xl font-semibold">Jobs</h1>
          <p className="text-sm text-muted-foreground">Everything ChatLPT ran for you: chat replies, pictures and voice calls, and what each cost you.</p>
        </div>
        <Button variant="outline" asChild><Link to="/">Back to chat</Link></Button>
      </div>
      <AskForPicture />
      {jobs.isError && <p role="alert" className="text-sm text-destructive">Your jobs could not be loaded. Try again.</p>}
      {jobs.isPending && <p className="text-sm text-muted-foreground">Loading…</p>}
      {jobs.data && rows.length === 0 && <p className="text-sm text-muted-foreground">Nothing yet. Ask something in a chat, or ask for a picture above.</p>}
      {rows.length > 0 && (
        <Table>
          <TableHeader>
            <TableRow>
              <TableHead>Job</TableHead>
              <TableHead className="hidden sm:table-cell">How</TableHead>
              <TableHead>State</TableHead>
              <TableHead className="hidden sm:table-cell">Asked</TableHead>
              <TableHead className="text-right">Cost</TableHead>
            </TableRow>
          </TableHeader>
          <TableBody>
            {rows.map((job) => (
              <TableRow key={job.id}>
                {/* a phone has no room for five columns: it keeps the state and the cost */}
                <TableCell className="max-w-36 sm:max-w-64">
                  <Link to={`/jobs/${job.id}`} className="block truncate font-medium hover:underline" title={job.title}>{job.title}</Link>
                  <span className="text-xs text-muted-foreground">{kindOf(job)}</span>
                </TableCell>
                <TableCell className="hidden sm:table-cell">{MODES[job.mode]}</TableCell>
                <TableCell><StateBadge job={job} /></TableCell>
                <TableCell className="hidden sm:table-cell">{when(job.created_at)}</TableCell>
                <TableCell className="text-right tabular-nums">{costOf(job)}</TableCell>
              </TableRow>
            ))}
          </TableBody>
        </Table>
      )}
      {jobs.hasNextPage && (
        <Button variant="outline" disabled={jobs.isFetchingNextPage} onClick={() => void jobs.fetchNextPage()}>Show older</Button>
      )}
    </div>
  );
}

function AskForPicture() {
  const offer = usePictureOffer();
  const ask = useAskForPicture();
  const navigate = useNavigate();
  const [prompt, setPrompt] = useState("");
  if (!offer.data) return null;
  const { available, reason, price } = offer.data;

  function submit(event: FormEvent) {
    event.preventDefault();
    ask.mutate(prompt.trim(), { onSuccess: (job) => navigate(`/jobs/${job.id}`) });
  }

  return (
    <form onSubmit={submit} className="space-y-2 rounded-xl border p-4">
      <label htmlFor="picture-prompt" className="font-medium">Draw a picture in the background</label>
      <p className="text-sm text-muted-foreground">You can close this page. The picture is kept here when it is done, and costs {formatMoney(price)} if it arrives.</p>
      <Textarea id="picture-prompt" rows={2} maxLength={4000} value={prompt} onChange={(e) => setPrompt(e.target.value)} placeholder="A red fox in the snow" disabled={!available} />
      <Button type="submit" disabled={!available || ask.isPending || !prompt.trim()}>Draw it</Button>
      {!available && <p className="text-sm text-muted-foreground">Pictures are not available right now{reason ? `: ${reason}` : ""}.</p>}
      {ask.error && <p role="alert" className="text-sm text-destructive">{ask.error.message}</p>}
    </form>
  );
}
