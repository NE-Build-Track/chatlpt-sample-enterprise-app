import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { MemoryRouter, Route, Routes } from "react-router";
import { afterEach, describe, expect, it, vi } from "vitest";
import type { JobDetail } from "@/api/schemas";
import { JobPage } from "./JobPage";
import { JobsPage } from "./JobsPage";
import { costLine, costOf } from "./words";

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

const usd = (amount: string) => ({ amount, currency: "USD" as const });

function job(changes: Partial<JobDetail> = {}): JobDetail {
  return {
    id: "j1", kind: "image", mode: "async", state: "succeeded", title: "a red fox", conversation_id: null, job_id: "e1",
    retail: usd("0.005"), created_at: "2026-12-15T10:00:00Z", ended_at: "2026-12-15T10:01:00Z", started_at: null, text: null,
    picture: null, unavailable: null, problem: null, usage: null, seconds: null, ending: null, price: null, can_cancel: false,
    ...changes,
  };
}
const waiting = job({ state: "queued", retail: null, ended_at: null, price: usd("0.005"), can_cancel: true });

function open(path: string, answer: (path: string, init?: RequestInit) => Response) {
  const calls = vi.fn(async (url: string, init?: RequestInit) => answer(url, init));
  vi.stubGlobal("fetch", calls);
  render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <MemoryRouter initialEntries={[path]}>
        <Routes>
          <Route path="/jobs" element={<JobsPage />} />
          <Route path="/jobs/:jobId" element={<JobPage />} />
        </Routes>
      </MemoryRouter>
    </QueryClientProvider>,
  );
  return calls;
}

describe("what a job cost the user", () => {
  it("is never $0 while it is not known", () => {
    expect(costOf(waiting)).toBe("Pending");
    expect(costLine(waiting)).toBe("Pending: $0.0050000 if the picture arrives");
    expect(costLine(job({ state: "running", mode: "session", retail: null }))).toBe("Pending until it ends");
  });
  it("is nothing for work that gave nothing, with the reason", () => {
    expect(costOf(job({ state: "failed", retail: null }))).toBe("Not charged");
    expect(costLine(job({ state: "uncertain", retail: null }))).toMatch(/may have run/);
    expect(costLine(job({ kind: "chat", mode: "immediate", retail: null }))).toMatch(/no usage was reported/);
    expect(costLine(job({ state: "uncertain", kind: "voice", retail: usd("0") }))).toMatch(/^Not charged/);
  });
  it("is the price once it arrived", () => expect(costLine(job())).toBe("$0.0050000"));
});

describe("the jobs page", () => {
  const offer = { available: true, reason: null, price: usd("0.005") };

  it("lists every mode, and goes to the picture that was just asked for", async () => {
    const list = [
      waiting,
      job({ id: "j2", kind: "chat", mode: "immediate", title: "Foxes" }),
      job({ id: "j3", kind: "voice", mode: "session", title: "Foxes aloud" }),
    ];
    const calls = open("/jobs", (url, init) => {
      if (init?.method === "POST") return Response.json(waiting, { status: 202 });
      if (url === "/api/jobs/pictures") return Response.json(offer);
      return Response.json(url === "/api/jobs" ? { jobs: list, next: null } : waiting);
    });
    expect(await screen.findByText("Live call")).toBeInTheDocument();
    expect(screen.getByText("Right away")).toBeInTheDocument();
    expect(screen.getByText("In the background")).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Foxes aloud" })).toHaveAttribute("href", "/jobs/j3");
    fireEvent.change(await screen.findByLabelText("Draw a picture in the background"), { target: { value: " a red fox " } });
    fireEvent.click(screen.getByRole("button", { name: "Draw it" }));
    expect(await screen.findByRole("button", { name: "Cancel" })).toBeInTheDocument();
    expect(calls).toHaveBeenCalledWith("/api/jobs/pictures", expect.objectContaining({ method: "POST", body: '{"prompt":"a red fox"}' }));
  });

  it("shows older jobs on request, and why a picture cannot be asked for", async () => {
    open("/jobs", (url) => {
      if (url === "/api/jobs/pictures") return Response.json({ ...offer, available: false, reason: "no runner" });
      return Response.json(url.includes("before=j1") ? { jobs: [job({ id: "j0", title: "the first" })], next: null } : { jobs: [job()], next: "j1" });
    });
    fireEvent.click(await screen.findByRole("button", { name: "Show older" }));
    expect(await screen.findByText("the first")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Show older" })).not.toBeInTheDocument();
    expect(await screen.findByText(/not available right now: no runner/)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Draw it" })).toBeDisabled();
  });
});

describe("a job's own page", () => {
  it("reads the stored picture back from the id alone", async () => {
    open("/jobs/j1", () => Response.json(job({ picture: "/api/jobs/j1/picture" })));
    expect(await screen.findByRole("img", { name: "a red fox" })).toHaveAttribute("src", "/api/jobs/j1/picture");
    expect(screen.getByText("$0.0050000")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Cancel" })).not.toBeInTheDocument();
  });

  it("says what went wrong and what to do", async () => {
    const problem = { title: "Nothing was free to run it", what: "Nothing ran.", next_step: "Ask again in a few minutes." };
    open("/jobs/j1", () => Response.json(job({ state: "failed", retail: null, job_id: null, problem })));
    expect(await screen.findByRole("alert")).toHaveTextContent("Nothing was free to run itNothing ran.Ask again in a few minutes.");
    expect(screen.getByText("Not charged")).toBeInTheDocument();
    expect(screen.getByText(/never reached the engine/)).toBeInTheDocument();
  });

  it("says why there is nothing to show", async () => {
    open("/jobs/j1", () => Response.json(job({ kind: "chat", mode: "immediate", unavailable: "The chat was deleted, and this went with it." })));
    expect(await screen.findByText(/The chat was deleted/)).toBeInTheDocument();
    expect(screen.queryByText("No usage reported")).not.toBeInTheDocument(); // it may have been, and went with the chat
  });

  it("says when a reply's runner reported no usage", async () => {
    open("/jobs/j1", () => Response.json(job({ kind: "chat", mode: "immediate", text: "Hello", retail: null, conversation_id: "c1" })));
    expect(await screen.findByText("Hello")).toBeInTheDocument();
    expect(screen.getByText("No usage reported")).toBeInTheDocument();
    expect(screen.getByText("Not charged: no usage was reported")).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Open the chat" })).toHaveAttribute("href", "/c/c1");
  });

  it("cancels a waiting picture", async () => {
    let now = waiting;
    const calls = open("/jobs/j1", (_url, init) => {
      if (init?.method === "POST") now = job({ state: "cancelled", retail: null });
      return Response.json(now);
    });
    fireEvent.click(await screen.findByRole("button", { name: "Cancel" }));
    expect(await screen.findByText("Cancelled")).toBeInTheDocument();
    expect(calls).toHaveBeenCalledWith("/api/jobs/j1/cancel", expect.objectContaining({ method: "POST" }));
  });

  it("keeps looking until the job has ended", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    try {
      let now = waiting;
      open("/jobs/j1", () => Response.json(now));
      expect(await screen.findByText("Waiting")).toBeInTheDocument();
      now = job({ picture: "/api/jobs/j1/picture" });
      await vi.advanceTimersByTimeAsync(2100);
      expect(await screen.findByText("Done")).toBeInTheDocument();
    } finally {
      vi.useRealTimers();
    }
  });

  it("does not tell another user's job from none", async () => {
    open("/jobs/j9", () => Response.json({ error: "job not found", type: "NotFound" }, { status: 404 }));
    expect(await screen.findByText("There is no such job.")).toBeInTheDocument();
  });
});
