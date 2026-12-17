import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { createMemoryRouter, RouterProvider } from "react-router";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { TooltipProvider } from "@/components/ui/tooltip";
import { ChatPage } from "./ChatPage";
import { continuable } from "./continuable";

const AT = "2026-12-16T00:00:00Z";
const message = (id: string, role: "user" | "assistant", content: string, more: Record<string, unknown> = {}) => ({
  id,
  conversation_id: "A",
  role,
  kind: "text" as const,
  content,
  tool_calls: [],
  images: [],
  state: "complete" as const,
  created_at: AT,
  ...more,
});
const money = { amount: "0", currency: "USD" };
const totals = { user_id: null, start: AT, end: AT, replies: 0, prompt_tokens: 0, completion_tokens: 0, reasoning_tokens: 0, retail: money };

/** The server: each chat's messages, and a reply to chat A that says two words and is then still being written. */
function server() {
  const chats: Record<string, ReturnType<typeof message>[]> = { A: [message("a0", "user", "old A")], B: [message("b0", "user", "old B")] };
  const sent: string[] = [];
  let reads = 0;
  const json = (body: unknown, status = 200) => new Response(JSON.stringify(body), { status });
  vi.stubGlobal("fetch", async (url: string, init: RequestInit = {}) => {
    const [, id, posted] = /^\/api\/conversations\/(\w+)(\/messages)?$/.exec(url) ?? [];
    if (posted) {
      const content = JSON.parse(String(init.body)).content as string;
      sent.push(content);
      const asked = message(`q${sent.length}`, "user", content);
      const reply = message(`r${sent.length}`, "assistant", "", { state: "streaming" });
      chats[id] = [...chats[id], asked, reply];
      const body = new ReadableStream({
        start(stream) {
          const say = (event: unknown) => stream.enqueue(new TextEncoder().encode(`data: ${JSON.stringify(event)}\n\n`));
          say({ type: "start", user_message: asked, message: reply });
          say({ type: "content", text: "first words" });
          init.signal?.addEventListener("abort", () => stream.error(new DOMException("stopped", "AbortError")));
        },
      });
      return new Response(body, { status: 200 });
    }
    if (id) {
      reads += 1;
      return json({ conversation: { id, user_id: "u", title: id, thinking: "medium", created_at: AT, updated_at: AT }, messages: chats[id], totals });
    }
    return json({ error: "not in this test" }, 404);
  });
  return { chats, sent, reads: () => reads };
}

function open(entry: string | { pathname: string; state: unknown }) {
  const router = createMemoryRouter([{ path: "/c/:conversationId", element: <ChatPage /> }], { initialEntries: [entry] });
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(
    <QueryClientProvider client={client}>
      <TooltipProvider>
        <RouterProvider router={router} />
      </TooltipProvider>
    </QueryClientProvider>,
  );
  return router;
}

async function ask(text: string) {
  fireEvent.change(await screen.findByLabelText("Message"), { target: { value: text } });
  fireEvent.click(screen.getByLabelText("Send"));
}

describe("ChatPage", () => {
  beforeEach(() => {
    Element.prototype.scrollIntoView = () => {};
  });
  afterEach(() => vi.unstubAllGlobals());

  it("says a stopped reply is still being written, and shows it when it is done, then stops asking", async () => {
    const { chats, reads } = server();
    open("/c/A");
    await screen.findByText("old A");
    await ask("hi");
    await screen.findByText("first words");
    fireEvent.click(screen.getByLabelText("Stop"));
    await screen.findByText(/still being written/i);
    chats.A = [...chats.A.slice(0, -1), message("r1", "assistant", "The whole reply.")];
    await screen.findByText("The whole reply.", undefined, { timeout: 4000 });
    expect(screen.queryByText(/still being written/i)).toBeNull();
    const after = reads();
    await new Promise((resolve) => setTimeout(resolve, 2500));
    expect(reads()).toBe(after);
  }, 12_000);

  it("keeps a reply in its own chat", async () => {
    server();
    const router = open("/c/A");
    await screen.findByText("old A");
    await ask("hi");
    await screen.findByText("first words");
    await act(() => router.navigate("/c/B"));
    await screen.findByText("old B");
    expect(screen.queryByText("first words")).toBeNull();
    expect(screen.queryByLabelText("Stop")).toBeNull(); // B can be written to while A is answered
    await ask("hello B");
    await screen.findByText("hello B");
  });

  it("sends a new chat's first message once", async () => {
    const { sent } = server();
    open({ pathname: "/c/A", state: { initialMessage: "the first message" } });
    await screen.findByText("first words");
    await waitFor(() => expect(sent).toEqual(["the first message"]));
  });
});

describe("continuable", () => {
  const cut = message("r", "assistant", "half", { finish_reason: "length" });
  it("is the latest reply, also after a continuation of it failed", () => {
    expect(continuable([message("q", "user", "x"), cut])).toBe("r");
    const failed = message("s", "assistant", "", { state: "failed", continues_message_id: "r" });
    expect(continuable([cut, failed])).toBe("r");
    expect(continuable([cut, message("t", "assistant", "other")])).toBe("t");
  });
});
