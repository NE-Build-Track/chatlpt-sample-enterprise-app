import { useMyUsage } from "@/api/conversations";
import { Dialog, DialogContent, DialogDescription, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { formatMoney, formatTokens } from "./format";

// This month's usage and what it cost the user. What the network charged is for admins (D42).
export function UsageDialog({ open, onOpenChange }: { open: boolean; onOpenChange: (open: boolean) => void }) {
  const usage = useMyUsage();
  const t = usage.data;
  const rows: [string, string][] = t
    ? [
        ["Replies", String(t.replies)],
        ["Images", String(t.images)],
        ["Tokens in / out", `${formatTokens(t.prompt_tokens)} / ${formatTokens(t.completion_tokens)}`],
        ["Cost", formatMoney(t.retail)],
      ]
    : [];
  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent>
        <DialogHeader>
          <DialogTitle>Usage this month</DialogTitle>
          <DialogDescription>What you used and what it costs you.</DialogDescription>
        </DialogHeader>
        {!t ? (
          <p className="text-sm text-muted-foreground">{usage.isError ? "Usage is unavailable right now." : "Loading…"}</p>
        ) : (
          <dl className="grid grid-cols-[1fr_auto] gap-x-4 gap-y-1.5 text-sm">
            {rows.map(([label, value]) => (
              <div key={label} className="contents">
                <dt className="text-muted-foreground">{label}</dt>
                <dd className="text-right tabular-nums">{value}</dd>
              </div>
            ))}
          </dl>
        )}
      </DialogContent>
    </Dialog>
  );
}
