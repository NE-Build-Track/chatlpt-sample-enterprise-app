import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { Message } from "@/api/schemas";
import { TooltipProvider } from "@/components/ui/tooltip";
import { MessageItem } from "./MessageItem";

const reply = (fields: Record<string, unknown>) =>
  Message.parse({
    id: "m1",
    conversation_id: "c1",
    role: "assistant",
    content: "Rome.",
    created_at: "2026-12-15T12:00:00Z",
    usage: { prompt_tokens: 54, completion_tokens: 8 },
    retail: { amount: "0.000051", currency: "USD" },
    ...fields,
  });

const show = (fields: Record<string, unknown> = {}) =>
  render(
    <TooltipProvider>
      <MessageItem message={reply(fields)} />
    </TooltipProvider>,
  );

describe("what a user sees of a reply's cost (D42)", () => {
  it("is what they pay, and nothing the network charged, even if a server sent it", () => {
    const { container } = show({ wholesale: { status: "delivered", amount: { amount: "0.0777", currency: "USD" } } });
    expect(screen.getByText("$0.0000510")).toBeInTheDocument();
    expect(container.textContent).not.toMatch(/network|0\.0777/i);
  });

  it("is nothing for a reply that did not arrive", () => {
    const { container } = show({ state: "uncertain", content: "", retail: null });
    expect(screen.getByText(/You were not charged for it/)).toBeInTheDocument();
    expect(container.textContent).not.toMatch(/network/i);
  });
});
