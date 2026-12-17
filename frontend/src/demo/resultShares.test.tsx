// @vitest-environment jsdom
import { act } from "react";
import { createRoot, type Root } from "react-dom/client";
import { afterEach, beforeEach, describe, expect, it } from "vitest";
import { ResultShares, type ValidationStatus } from "./RuleValidationResults";

const COUNTS: Record<string, number> = { pass: 503, fail: 35, needs_data: 300, not_applicable: 677 };
const count = (status: ValidationStatus) => COUNTS[status] ?? 0;
let host: HTMLDivElement;
let root: Root;

beforeEach(() => { host = document.createElement("div"); document.body.append(host); root = createRoot(host); });
afterEach(() => { act(() => root.unmount()); host.remove(); });

describe("ResultShares", () => {
  it("names both denominators and keeps the counts", () => {
    act(() => root.render(<ResultShares total={1515} count={count} />));
    const rows = host.querySelectorAll("section[aria-label='Shares of the results'] p");
    expect(rows[0].textContent).toBe("Of all 1,515 findings33.2 % compliant · 2.3 % non-compliant · 19.8 % needs review · 44.7 % not applicable");
    expect(rows[1].textContent).toBe("Of the 838 findings whose rule applies60.0 % compliant · 4.2 % non-compliant · 35.8 % needs reviewnot applicable (677) left out");
  });

  it("shows no share without a denominator", () => {
    act(() => root.render(<ResultShares total={2} count={(s) => (s === "not_applicable" ? 2 : 0)} />));
    expect(host.querySelectorAll("p")[1].textContent).toContain("– compliant");
  });
});
