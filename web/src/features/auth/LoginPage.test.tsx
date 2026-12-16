import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { cleanup, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter, Route, Routes } from "react-router";
import { afterEach, expect, it, vi } from "vitest";
import { LoginPage } from "./LoginPage";
import { SignupPage } from "./SignupPage";

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

function open(path: string, ways: object) {
  vi.stubGlobal("fetch", vi.fn(async () => Response.json(ways)));
  render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <MemoryRouter initialEntries={[path]}>
        <Routes>
          <Route path="/login" element={<LoginPage />} />
          <Route path="/signup" element={<SignupPage />} />
        </Routes>
      </MemoryRouter>
    </QueryClientProvider>,
  );
}

const COMPANY_ONLY = { providers: [], allow_signup: false, password: false, company: true };

it("offers only the company's sign-in when that is the only one", async () => {
  open("/login?next=%2Fc%2F9&error=wrong_company", COMPANY_ONLY);
  const way = await screen.findByRole("link", { name: "Continue with your company account" });
  expect(way).toHaveAttribute("href", "/api/auth/company/start?next=%2Fc%2F9");
  expect(screen.queryByLabelText("Password")).toBeNull();
  expect(screen.queryByText("Sign up")).toBeNull();
  expect(screen.getByRole("alert")).toHaveTextContent("It serves another company.");
});

it("offers both beside each other", async () => {
  open("/login", { providers: ["google"], allow_signup: true, password: true, company: true });
  expect(await screen.findByRole("link", { name: "Continue with your company account" })).toBeInTheDocument();
  expect(screen.getByRole("link", { name: "Continue with Google" })).toHaveAttribute("href", "/api/auth/oauth/google/start?next=%2F");
  expect(screen.getByLabelText("Password")).toBeInTheDocument();
  expect(screen.getByRole("link", { name: "Sign up" })).toBeInTheDocument();
});

it("sends the sign-up page to the login page when the company decides who has an account", async () => {
  open("/signup", COMPANY_ONLY);
  await waitFor(() => expect(screen.getByRole("link", { name: "Continue with your company account" })).toBeInTheDocument());
  expect(screen.queryByRole("button", { name: "Create account" })).toBeNull();
});
