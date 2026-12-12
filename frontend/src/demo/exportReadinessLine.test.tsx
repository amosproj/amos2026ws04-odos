// The accepted-rules and export-readiness line of the Rule Review header: its wording follows the backend's export plan.
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";
import type { ExportReadiness } from "./live";
import { ExportReadinessLine } from "./RuleReview";

const plan = (extra: Partial<ExportReadiness>): ExportReadiness => ({ accepted: 5, invalid: 0, blockedBy: [], ready: true, ...extra });
const html = (accepted: number, p?: ExportReadiness) => renderToStaticMarkup(<ExportReadinessLine accepted={accepted} plan={p} />);

describe("export readiness line", () => {
  it("shows the accepted count and a ready export", () => {
    const h = html(5, plan({ status: "complete", exportableCount: 5, acceptedCount: 5 }));
    expect(h).toContain("rv-readiness ok");
    expect(h).toContain("<strong>5</strong> accepted");
    expect(h).toContain("Export ready: all 5 accepted rules can be exported");
  });
  it("shows a partial export with the backend's counts", () => {
    const h = html(6, plan({ ready: false, status: "partial", exportableCount: 4, acceptedCount: 6 }));
    expect(h).toContain("rv-readiness partial");
    expect(h).toContain("Export partial: 4 of 6 accepted rules can be exported");
  });
  it("shows a blocked export as blocked, and no accepted rule as idle", () => {
    expect(html(3, plan({ ready: false, status: "blocked" }))).toContain("rv-readiness blocked");
    const idle = html(0, plan({ accepted: 0, status: "none" }));
    expect(idle).toContain("rv-readiness idle");
    expect(idle).toContain("Export available once a rule is accepted");
  });
});
