import { describe, expect, it } from "vitest";
import { shownEmail, User } from "./schemas";

const person = (email: string, company_email: string | null = null) =>
  User.parse({ id: "1", email, display_name: "", is_admin: false, disabled: false, created_at: "", email_verified: false, company_email });

describe("shownEmail", () => {
  it("shows the company's address for an account company sign-in made (D43)", () => {
    expect(shownEmail(person("company+1@invalid", "ann@corp.example"))).toBe("ann@corp.example");
    expect(shownEmail(person("company+1@invalid"))).toBe("Company account");
  });
  it("shows a person's own address, even one that begins like the placeholder", () => {
    expect(shownEmail(person("company+ann@corp.example", "other@corp.example"))).toBe("company+ann@corp.example");
    expect(shownEmail(person("ann@example.com"))).toBe("ann@example.com");
  });
});
