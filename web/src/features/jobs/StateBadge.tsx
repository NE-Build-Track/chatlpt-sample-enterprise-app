import type { Job } from "@/api/schemas";
import { Badge } from "@/components/ui/badge";
import { stateOf } from "./words";

export function StateBadge({ job }: { job: Job }) {
  const bad = job.state === "failed" || job.state === "uncertain";
  return <Badge variant={bad ? "destructive" : job.state === "succeeded" ? "secondary" : "outline"}>{stateOf(job)}</Badge>;
}
