import type { Money } from "@/api/schemas";

/** Format a decimal string as dollars with enough precision to show sub-cent costs. */
export function formatMoney(money: Money | null | undefined, { compact = false } = {}): string {
  if (!money) return "–";
  const value = Number(money.amount);
  if (!Number.isFinite(value)) return `$${money.amount}`;
  if (value === 0) return "$0.00";
  const abs = Math.abs(value);
  const digits = abs >= 1 ? 2 : abs >= 0.01 ? 4 : compact ? 5 : 7;
  return `$${value.toFixed(digits)}`;
}

export function formatTokens(count: number | null | undefined): string {
  if (count === null || count === undefined) return "–";
  return new Intl.NumberFormat().format(count);
}
