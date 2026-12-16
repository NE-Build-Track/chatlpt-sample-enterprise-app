import { Link, useSearchParams } from "react-router";
import { useConnectAccount, useConnectStatus, useDisconnectAccount } from "@/api/connect";
import { Button } from "@/components/ui/button";

const NOT_CONNECTED = "Your company account was not connected. Try again.";
const CONNECT_ERRORS: Record<string, string> = {
  taken: "That company account was not connected: it already signs in to a ChatLPT account of its own.",
};

// Use ChatLPT from Claude Code, ChatGPT and other MCP apps (D39). The person signs in there with their
// company account, and connecting it here is what makes it theirs.
export function ConnectPage() {
  const [params] = useSearchParams();
  const status = useConnectStatus();
  const connect = useConnectAccount();
  const disconnect = useDisconnectAccount();

  if (status.isPending) return null;
  if (!status.data?.mcp_url) {
    return <p className="p-6 text-sm">{status.isError ? "This page could not load. Try again." : "Connecting other apps is not turned on here."}</p>;
  }
  const { mcp_url, account } = status.data;
  const error = connect.error?.message ?? disconnect.error?.message ?? (params.has("error") ? (CONNECT_ERRORS[params.get("error") ?? ""] ?? NOT_CONNECTED) : null);

  return (
    <div className="mx-auto w-full max-w-2xl space-y-6 overflow-y-auto p-6">
      <div className="flex items-start justify-between gap-4">
        <div>
          <h1 className="text-xl font-semibold">Use ChatLPT in other apps</h1>
          <p className="text-sm text-muted-foreground">
            Ask ChatLPT from Claude Code, ChatGPT and other apps that support MCP. Replies are saved in your chats here and cost the same.
          </p>
        </div>
        <Button variant="outline" asChild><Link to="/">Back to chat</Link></Button>
      </div>

      <section className="space-y-2">
        <h2 className="font-medium">1. Connect your company account</h2>
        <p className="text-sm text-muted-foreground">Other apps sign you in with it, so ChatLPT has to know it is yours.</p>
        {account ? (
          <div className="flex flex-wrap items-center gap-3 text-sm">
            <span>Connected{account.email && <> as <strong>{account.email}</strong></>}.</span>
            {account.can_disconnect && (
              <Button size="sm" variant="outline" disabled={disconnect.isPending} onClick={() => disconnect.mutate()}>Disconnect</Button>
            )}
          </div>
        ) : (
          <Button disabled={connect.isPending} onClick={() => connect.mutate()}>Connect company account</Button>
        )}
        {error && <p role="alert" className="text-sm text-destructive">{error}</p>}
      </section>

      <section className="space-y-2">
        <h2 className="font-medium">2. Add ChatLPT to the app</h2>
        <p className="text-sm text-muted-foreground">Give the app this address, then sign in with the same company account:</p>
        <code className="block overflow-x-auto rounded-md bg-muted px-3 py-2 text-sm select-all">{mcp_url}</code>
      </section>
    </div>
  );
}
