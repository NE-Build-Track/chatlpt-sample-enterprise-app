import { describe, expect, it } from "vitest";
import { formatMoney, formatTokens } from "./format";

describe("formatMoney", () => {
  it("shows sub-cent amounts with enough digits, and no zeros that say nothing", () => {
    expect(formatMoney({ amount: "0.000111", currency: "USD" })).toBe("$0.000111");
    expect(formatMoney({ amount: "0.0009", currency: "USD" })).toBe("$0.0009");
    expect(formatMoney({ amount: "0.0075", currency: "USD" })).toBe("$0.0075");
    expect(formatMoney({ amount: "0.0123", currency: "USD" })).toBe("$0.0123");
    expect(formatMoney({ amount: "0.01", currency: "USD" })).toBe("$0.01");
    expect(formatMoney({ amount: "0.5", currency: "USD" })).toBe("$0.50");
    expect(formatMoney({ amount: "12.5", currency: "USD" })).toBe("$12.50");
    expect(formatMoney({ amount: "0", currency: "USD" })).toBe("$0.00");
    expect(formatMoney(null)).toBe("–");
  });

  it("does not show an amount too small to show as free", () => {
    expect(formatMoney({ amount: "0.00000001", currency: "USD" })).toBe("$0.0000000");
  });
});

describe("formatTokens", () => {
  it("groups thousands", () => {
    expect(formatTokens(1204)).toBe("1,204");
  });
});
