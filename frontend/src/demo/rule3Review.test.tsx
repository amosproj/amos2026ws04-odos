// @vitest-environment jsdom
// A Rule JSON 3.0 rule set on the Rule Extraction / Rule Review page, against a faked backend that answers like the 3.0 review
// state (findings with JSON pointers, stale decisions). Fixture: rule3TestData.ts (test-only, fictional).
import { act } from "react";
import { createRoot, type Root } from "react-dom/client";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { RuleExtractionView } from "./RuleExtraction";
import type { RuleReviewEntry } from "./live";
import { RULESET3, demoResult3 } from "./rule3TestData";

vi.mock("../components/PdfViewer", () => ({ PdfViewer: () => <div className="pdf-stub" /> }));
(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

const EXTRACTION = RULESET3._generation.generatedAt;
const json = (body: unknown, code = 200) => new Response(JSON.stringify(body), { status: code, headers: { "Content-Type": "application/json" } });
const entry = (over: Partial<RuleReviewEntry> = {}): RuleReviewEntry => ({
  ruleSha256: "a".repeat(64), state: "pending", edited: false, verification: "unverified", lastEventId: 0, reviewer: null, reason: null, at: null,
  effectiveRule: null, validity: { valid: true, issues: [] }, schemaVersion: "3.0", dependencySha256: "b".repeat(64), stale: false, staleDecision: null,
  origin: "llm", findings: [], ...over,
});

let entries: Record<string, RuleReviewEntry>;
let bodies: Array<Record<string, unknown>>;

function install() {
  bodies = [];
  entries = Object.fromEntries(RULESET3.rules.map((r) => [r.id, entry()]));
  entries["r-1.1"] = entry({ stale: true, staleDecision: "accepted", reviewer: "Alex", at: "2026-12-01T11:00:00+00:00", lastEventId: 4 });
  entries["r-2.2"] = entry({ origin: "migrated", findings: [{ category: "human_review", code: "judgement", message: "a person must assess: Ist die Treppe sicher begehbar?", path: "/require/args/2", element: "doc/c-2/p-2" }] });
  vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = String(input);
    const method = init?.method ?? "GET";
    if (url.endsWith("/rule-extraction")) return json({ status: "completed", scope: "document", ruleJsonVersion: "3.0" });
    if (url.endsWith("/files/rules.json")) return json(RULESET3);
    if (url.includes("/rule-reviews/history")) return json([]);
    if (url.includes("/rule-reviews") && method === "POST") {
      const body = JSON.parse(String(init?.body)) as Record<string, unknown>;
      bodies.push(body);
      const id = body.ruleId as string;
      entries[id] = { ...entries[id], state: body.action === "accept" ? "accepted" : body.action === "reject" ? "rejected" : entries[id].state, edited: !!body.editedRule, effectiveRule: (body.editedRule as Record<string, unknown>) ?? null, lastEventId: entries[id].lastEventId + 1,
                      reviewer: body.reviewer as string, at: "2026-12-02T09:00:00+00:00", stale: false, staleDecision: null };
      return json(entries[id], 201);
    }
    if (url.includes("/rule-reviews")) {
      // as the server computes them (the page loads the 3.0 state again after each decision)
      const all = Object.values(entries);
      const n = (state: string) => all.filter((e) => e.state === state).length;
      const counts = { pending: n("pending"), accepted: n("accepted"), rejected: n("rejected"), edited: all.filter((e) => e.edited).length, stale: all.filter((e) => e.stale).length };
      return json({ extractionId: EXTRACTION, schemaVersion: "3.0", criteriaVersion: 1, counts, rules: entries, setIssues: ["/scopes/0: subject 'requirement' is not declared"], earlierExtractionEvents: 0,
                    export: { accepted: counts.accepted, invalid: 0, blockedBy: [], ready: false } });
    }
    return json({ detail: "unexpected request" }, 500);
  }));
}

let host: HTMLElement;
let root: Root;
const flush = async () => { await act(async () => { await vi.advanceTimersByTimeAsync(0); }); };
const q = <T extends Element = HTMLElement>(sel: string) => document.body.querySelector<T>(sel);
const qa = <T extends Element = HTMLElement>(sel: string) => [...document.body.querySelectorAll<T>(sel)];
const button = (name: string | RegExp) => qa<HTMLButtonElement>("button").find((b) => { const t = (b.textContent ?? "").trim(); return typeof name === "string" ? t === name : name.test(t); });
const click = async (target: Element | null | undefined) => { if (!target) throw new Error("nothing to click"); await act(async () => { (target as HTMLElement).click(); }); await flush(); };
const fill = async (el: HTMLInputElement | HTMLTextAreaElement, value: string) => {
  const proto = el instanceof HTMLTextAreaElement ? HTMLTextAreaElement.prototype : HTMLInputElement.prototype;
  await act(async () => { Object.getOwnPropertyDescriptor(proto, "value")!.set!.call(el, value); el.dispatchEvent(new Event("input", { bubbles: true })); });
  await flush();
};
const card = () => q(".rex-card")!;
const cardText = () => card().textContent ?? "";
const goTo = async (title: string) => {
  for (let i = 0; i < 6 && card().getAttribute("aria-label") !== title; i++) await click(q('button[aria-label="Next rule"]'));
  expect(card().getAttribute("aria-label")).toBe(title);
};

beforeEach(async () => {
  vi.useFakeTimers();
  Element.prototype.scrollIntoView = () => {};
  window.scrollTo = () => {};
  window.localStorage.clear();
  window.localStorage.setItem("odos.reviewer", "Robin");
  install();
  host = document.createElement("div");
  document.body.append(host);
  root = createRoot(host);
  await act(async () => { root.render(<RuleExtractionView result={demoResult3()} onBack={() => {}} />); });
  await flush();
  await flush();
});
afterEach(() => { act(() => root.unmount()); host.remove(); vi.useRealTimers(); vi.unstubAllGlobals(); });

describe("a Rule JSON 3.0 rule on the review page", () => {
  it("shows the sentence, modality, subject and limit with labels and units, never the fact identifiers", () => {
    expect(card().getAttribute("aria-label")).toBe("Lichte Breite von Treppen");
    expect(q(".r3")?.getAttribute("data-rule-json")).toBe("3.0");
    expect(q(".rex-kind")?.textContent).toBe("Requirement · Must");
    const text = cardText();
    expect(text).toContain("Treppen müssen eine lichte Breite von mindestens 1000 mm haben.");
    expect(text).toContain("Treppe"); // the subject's label
    expect(q(".r3-limit")?.textContent).toMatch(/Lichte Breite \[mm\]\s*≥\s*1000 mm/);
    expect(text).not.toMatch(/stair\.|clear_width/);
  });

  it("shows the exception and its cancelling exception as nested branches", () => {
    const branch = q(".r3-branch.not_applicable")!;
    expect(branch.textContent).toContain("Except when");
    expect(branch.textContent).toContain("Bestehende Treppe");
    expect(branch.textContent).toContain("The rule does not apply");
    expect(branch.querySelector(".r3-branch.cancel")?.textContent).toContain("But this exception does not hold when");
    expect(branch.querySelector(".r3-branch.cancel")?.textContent).toContain("Umgebaut");
  });

  it("shows a decision made on content that changed since as stale, not in force", () => {
    expect(q(".rex-tag.stale")?.textContent).toBe("Review again");
    expect(document.body.textContent).toContain("Was accepted by Alex");
  });

  it("navigates from a rule to the derogation that changes it and back", async () => {
    await click(button(/^Für Nebentreppen genügen 800 mm\.$/));
    expect(card().getAttribute("aria-label")).toBe("Für Nebentreppen genügen 800 mm.");
    expect(q(".rex-kind")?.textContent).toBe("Derogation");
    expect(q(".r3-target")?.textContent).toContain("Instead, this applies");
    await click(button("Lichte Breite von Treppen"));
    expect(card().getAttribute("aria-label")).toBe("Lichte Breite von Treppen");
  });

  it("writes a formula mathematically with the facts' symbols and a legend of their labels", async () => {
    await goTo(RULESET3.rules[1].text);
    expect(q(".r3-limit .r3-math")?.textContent).toBe("2 × h + g");
    expect(q(".r3-limit")?.textContent).toMatch(/590 mm\s*≤\s*2 × h \+ g\s*≤\s*650 mm/);
    expect(q(".r3-ambiguities")?.textContent).toContain("How many?");
  });

  it("shows evidence and actions as checklists with deadlines, and keeps judgements and unresolved wording apart", async () => {
    await goTo(RULESET3.rules[3].text);
    expect(qa(".r3-card.evidence .r3-checklist li").map((l) => l.textContent)).toEqual(["Lichte Breite", "Steigungsverhältnis"]);
    expect(q(".r3-card.evidence")?.textContent).toContain("issued by Prüfstelle");
    expect(q(".r3-card.action .r3-deadline")?.textContent).toContain("within 14 days after Feststellung des Mangels");
    expect(q(".r3-judgement")?.textContent).toContain("Assessed by a person");
    expect(q(".r3-unresolved")?.textContent).toContain("Not expressed as logic");
    expect(q(".r3-group.and > .r3-group-head")?.textContent).toBe("All of these");
    expect(cardText()).toContain("Converted from Rule JSON 2.0");
  });

  it("shows a finding at the node it is about and in the list, with a way to the part and to the PDF", async () => {
    await goTo(RULESET3.rules[3].text);
    expect(q('[data-r3-path="/require/args/2"] .r3-node-findings')?.textContent).toContain("a person must assess");
    const item = q(".r3-findings li")!;
    expect(item.textContent).toContain("Needs a person");
    expect([...item.querySelectorAll("button")].map((b) => b.textContent)).toEqual(["Show part", "Show in PDF"]);
  });

  it("shows a lookup table and AND / OR groups", async () => {
    await goTo(RULESET3.rules[4].text);
    expect(qa(".r3-table tbody tr").map((r) => r.textContent)).toEqual(["T11000", "T21200"]);
    expect(q(".r3-lookup .r3-group-head")?.textContent).toContain("by Nutzungsklasse");
    expect(q(".r3-group.or > .r3-group-head")?.textContent).toBe("At least one of these");
    expect(qa(".r3-in .r3-chip").map((c) => c.textContent)).toEqual(["T1", "T2"]);
  });

  it("lists the rejected candidate and the problems of the rule set, and keeps the valid rules reviewable", () => {
    expect(q('[aria-label="Rejected candidate rules"]')?.textContent).toContain("r-9: rules/0/require: not valid");
    expect(q('[aria-label="Problems of the rule set"]')?.textContent).toContain("subject 'requirement' is not declared");
    expect(button("Accept")?.disabled).toBe(false);
    expect(document.body.textContent).not.toContain("Review decisions cannot be saved");
  });

  it("says that a problem of the rule set blocks the approved export, as the server does", async () => {
    await click(button("Accept"));
    expect(bodies[0]).toMatchObject({ ruleId: "r-1.1", action: "accept" });
    expect(q(".rv-exportnote.blocked")?.textContent).toContain("Export blocked: the rule set itself has 1 problem");
    expect(q(".rv-exportnote.ok")).toBeNull();
  });

  it("keeps the fact identifiers in the Rule JSON view", async () => {
    await click(button("Rule JSON"));
    expect(document.body.textContent).toContain("stair.clear_width");
    expect(document.body.textContent).toContain("rule of the Rule JSON 3.0 rule set");
  });

  it("edits a limit in the simple form and sends the whole rule with only that value changed", async () => {
    await click(button("Edit"));
    const field = qa<HTMLLabelElement>(".rex-field").find((l) => l.querySelector("span")?.textContent === "Requirement: Lichte Breite (mm)")!;
    await fill(field.querySelector("input")!, "1100");
    await click(button("Save edit"));
    expect(bodies).toHaveLength(1);
    const edited = bodies[0].editedRule as typeof RULESET3.rules[0];
    expect(bodies[0]).toMatchObject({ ruleId: "r-1.1", action: "edit", expectedLastEventId: 4 });
    expect(edited.require.args[1]).toEqual({ value: 1100, unit: "mm" });
    expect({ ...edited, require: RULESET3.rules[0].require }).toEqual(RULESET3.rules[0]);
  });
});
