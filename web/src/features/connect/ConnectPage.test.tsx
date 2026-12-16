import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { MemoryRouter } from "react-router";
import { afterEach, expect, it, vi } from "vitest";
import { ConnectPage } from "./ConnectPage";

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

function open(path: string, answer: (init?: RequestInit) => Response) {
  const calls = vi.fn(async (_path: string, init?: RequestInit) => answer(init));
  vi.stubGlobal("fetch", calls);
  render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <MemoryRouter initialEntries={[path]}><ConnectPage /></MemoryRouter>
    </QueryClientProvider>,
  );
  return calls;
}

const MCP = "https://chat.example/mcp";

it("shows the address and offers to connect, with what went wrong last time", async () => {
  open("/connect?error=failed", () => Response.json({ mcp_url: MCP, account: null }));
  expect(await screen.findByText(MCP)).toBeInTheDocument();
  expect(screen.getByRole("button", { name: "Connect company account" })).toBeEnabled();
  expect(screen.getByRole("alert")).toHaveTextContent("was not connected");
});

it("disconnects the connected account", async () => {
  let account: { email: string } | null = { email: "ann@corp.example" };
  const calls = open("/connect", (init) => {
    if (init?.method !== "DELETE") return Response.json({ mcp_url: MCP, account });
    account = null;
    return new Response(null, { status: 204 });
  });
  expect(await screen.findByText("ann@corp.example")).toBeInTheDocument();
  fireEvent.click(screen.getByRole("button", { name: "Disconnect" }));
  expect(await screen.findByRole("button", { name: "Connect company account" })).toBeInTheDocument();
  expect(calls).toHaveBeenCalledWith("/api/connect", expect.objectContaining({ method: "DELETE" }));
});

it("says so when MCP is off", async () => {
  open("/connect", () => Response.json({ mcp_url: null, account: null }));
  expect(await screen.findByText(/not turned on/)).toBeInTheDocument();
});
