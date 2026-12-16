import { useInfiniteQuery, useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { request } from "./client";
import { type Job, JobDetail, JobPage, PictureOffer } from "./schemas";

const keys = { all: ["jobs"] as const, one: (id: string) => ["job", id] as const };
const POLL_MS = 2000;

export const isOpen = (job: Pick<Job, "state">) => job.state === "queued" || job.state === "running";

export function useJobs() {
  return useInfiniteQuery({
    queryKey: keys.all,
    queryFn: ({ pageParam }) => request(JobPage, pageParam ? `/api/jobs?before=${pageParam}` : "/api/jobs"),
    initialPageParam: null as string | null,
    getNextPageParam: (last) => last.next,
    refetchInterval: (query) => (query.state.data?.pages.some((page) => page.jobs.some(isOpen)) ? POLL_MS : false),
  });
}

/** One job, read again until it has ended. Only the id is held, so a reload shows the same. */
export function useJob(id: string) {
  return useQuery({
    queryKey: keys.one(id),
    queryFn: () => request(JobDetail, `/api/jobs/${id}`),
    refetchInterval: (query) => (query.state.data && isOpen(query.state.data) ? POLL_MS : false),
  });
}

export function usePictureOffer() {
  return useQuery({ queryKey: ["picture-offer"], queryFn: () => request(PictureOffer, "/api/jobs/pictures"), staleTime: 15_000 });
}

export function useAskForPicture() {
  const client = useQueryClient();
  return useMutation({
    mutationFn: (prompt: string) => request(JobDetail, "/api/jobs/pictures", { method: "POST", body: JSON.stringify({ prompt }) }),
    onSuccess: (job) => {
      client.setQueryData(keys.one(job.id), job);
      void client.invalidateQueries({ queryKey: keys.all });
    },
  });
}

export function useCancelJob(id: string) {
  const client = useQueryClient();
  return useMutation({
    mutationFn: () => request(JobDetail, `/api/jobs/${id}/cancel`, { method: "POST" }),
    // refused when it has just started: read it again either way
    onSettled: () => Promise.all([client.invalidateQueries({ queryKey: keys.one(id) }), client.invalidateQueries({ queryKey: keys.all })]),
  });
}
