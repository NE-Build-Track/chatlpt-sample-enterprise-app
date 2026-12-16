import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { z } from "zod";
import { request } from "./client";
import { ConnectStatus } from "./schemas";

const key = ["connect"] as const;

export function useConnectStatus() {
  return useQuery({ queryKey: key, queryFn: () => request(ConnectStatus, "/api/connect") });
}

/** Sends the browser to the company's sign-in; it comes back to /connect. */
export function useConnectAccount() {
  return useMutation({
    mutationFn: () => request(z.object({ url: z.string() }), "/api/connect/start", { method: "POST" }),
    onSuccess: ({ url }) => window.location.assign(url),
  });
}

export function useDisconnectAccount() {
  const client = useQueryClient();
  return useMutation({
    mutationFn: () => request(z.undefined(), "/api/connect", { method: "DELETE" }),
    onSuccess: () => client.invalidateQueries({ queryKey: key }),
  });
}
