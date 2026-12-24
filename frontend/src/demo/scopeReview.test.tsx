// @vitest-environment jsdom
// Rule JSON 3.0 scopes in Rule Review: a scope is listed and reviewed like a rule (review key `scope:<id>`), its exclusions are
// shown with their sources and unresolved ones are marked, accepting a scope with unresolved exclusions asks for a reason, and
// the page says when unreviewed scopes stop the approved export. Faked backend; fixture invented (rule3TestData.ts plus a scope).
import { act } from "react";
import { createRoot, type Root } from "react-dom/client";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { RulesPage } from "./RulesPage.testing";
import type { RuleReviewEntry } from "./live";
import { ScopeView } from "./Rule3View";
import { ruleSet3Context } from "./rule3";
import { applyReview, toScopeItem, type RuleItem } from "./ruleResults";
import { P1, P3, RULESET3, demoResult3 } from "./rule3TestData";

vi.mock("../components/PdfViewer", () => ({ PdfViewer: () => <div className="pdf-stub" /> }));
(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

const SCOPE = {
  id: "s-1", governs: "doc/c-1", subject: "stair",
  text: "Abschnitt 1 gilt für Treppen in Gebäuden; er gilt nicht für Leitern und nicht für Treppen in fliegenden Bauten.",
  when: { fact: "stair.in_building" },
  unless: [{ fact: "stair.is_ladder", src: { element: P1 } }, { unresolved: "Treppen in fliegenden Bauten", reason: "der Begriff ist im Dokument nicht bestimmt", src: { element: P3 } }],
  reading: { exclusions: ["Leitern", "Treppen in fliegenden Bauten"] },
  src: [P1],
};
const RULESET = {
  ...RULESET3,
  facts: { ...RULESET3.facts, "stair.in_building": { label: "In einem Gebäude", type: "boolean" }, "stair.is_ladder": { label: "Leiter", type: "boolean" } },
  scopes: [SCOPE],
};
const EXTRACTION = RULESET._generation.generatedAt;
const KEY = "scope:s-1";
const json = (body: unknown, code = 200) => new Response(JSON.stringify(body), { status: code, headers: { "Content-Type": "application/json" } });
const entry = (over: Partial<RuleReviewEntry> = {}): RuleReviewEntry => ({
  ruleSha256: "a".repeat(64), state: "pending", edited: false, verification: "unverified", lastEventId: 0, reviewer: null, reason: null, at: null,
  effectiveRule: null, validity: { valid: true, issues: [] }, schemaVersion: "3.0", dependencySha256: "b".repeat(64), stale: false, staleDecision: null,
  origin: "llm", findings: [], ...over,
});

let rules: Record<string, RuleReviewEntry>;
let scopes: Record<string, RuleReviewEntry>;
let bodies: Array<Record<string, unknown>>;

function install() {
  bodies = [];
  rules = Object.fromEntries(RULESET.rules.map((r) => [r.id, entry()]));
  rules["r-1.1"] = entry({ state: "accepted", reviewer: "Alex", at: "2026-12-01T11:00:00+00:00", lastEventId: 3 });
  // a semantic correction the extraction kept: not in force, offered to the reviewer
  const r12 = RULESET.rules.find((r) => r.id === "r-1.2")!;
  rules["r-1.2"] = entry({ suggestion: { changes: ["conditions"], problems: ["condition_not_in_logic"], resolves: ["condition_not_in_logic"],
    reason: "the correction changes the conditions of the rule: kept as a suggestion for the reviewer, the original stays with its findings",
    record: { ...r12, id: "r-1.2", src: ["doc/other"], when: { fact: "stair.in_building" } },
    declarations: { entities: {}, facts: { "stair.in_building": { label: "In einem Gebäude", type: "boolean" } } } },
    otherReadings: [{ changes: ["requirement", "conditions"], record: { ...r12, id: "r-1.2", modality: "should" },
      declarations: { facts: { "stair.steps": { label: "Stufen", type: "count" } } } }] });
  scopes = { [KEY]: entry({ kind: "scope", origin: undefined, unresolvedExclusions: [2], unresolvedCondition: false, affectedRules: ["r-1.1", "r-1.2"],
                            findings: [{ category: "human_review", code: "unresolved", message: "a person decides: Treppen in fliegenden Bauten", path: "/scopes/0/unless/1", element: P3 }] }) };
  vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = String(input);
    const method = init?.method ?? "GET";
    if (url.endsWith("/rule-extraction")) return json({ status: "completed", scope: "document", ruleJsonVersion: "3.0" });
    if (url.endsWith("/files/rules.json")) return json(RULESET);
    if (url.includes("/rule-reviews/history")) return json([]);
    if (url.includes("/rule-reviews") && method === "POST") {
      const body = JSON.parse(String(init?.body)) as Record<string, unknown>;
      bodies.push(body);
      const id = body.ruleId as string;
      const store = id.startsWith("scope:") ? scopes : rules;
      if (id.startsWith("scope:") && body.action === "accept" && !body.reason) return json({ detail: "a reason is required" }, 422);
      store[id] = { ...store[id], state: body.action === "accept" ? "accepted" : body.action === "reject" ? "rejected" : store[id].state,
                    lastEventId: store[id].lastEventId + 1, reviewer: body.reviewer as string, reason: (body.reason as string) ?? null, at: "2026-12-02T09:00:00+00:00" };
      return json(store[id], 201);
    }
    if (url.includes("/rule-reviews")) {
      const all = Object.values(rules);
      const n = (state: string) => all.filter((e) => e.state === state).length;
      const counts = { pending: n("pending"), accepted: n("accepted"), rejected: n("rejected"), edited: 0, stale: 0 };
      // as the server decides it: a scope that governs an accepted rule and is not accepted stops the export
      const blockedByScopes = Object.entries(scopes).filter(([, s]) => s.state !== "accepted" && (s.affectedRules ?? []).some((r) => rules[r]?.state === "accepted")).map(([k]) => k);
      const sc = Object.values(scopes);
      return json({ extractionId: EXTRACTION, schemaVersion: "3.0", criteriaVersion: 1, counts, rules, setIssues: [], earlierExtractionEvents: 0, scopes,
                    scopeCounts: { pending: sc.filter((s) => s.state === "pending").length, accepted: sc.filter((s) => s.state === "accepted").length, rejected: 0, stale: 0, unresolvedExclusions: 1 },
                    export: { accepted: counts.accepted, invalid: 0, blockedBy: [], blockedByScopes, ready: counts.accepted > 0 && !blockedByScopes.length } });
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
const fill = async (el: HTMLTextAreaElement, value: string) => {
  await act(async () => { Object.getOwnPropertyDescriptor(HTMLTextAreaElement.prototype, "value")!.set!.call(el, value); el.dispatchEvent(new Event("input", { bubbles: true })); });
  await flush();
};
const card = () => q(".rv-card")!;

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
  await act(async () => { root.render(<RulesPage result={demoResult3(RULESET)} onBack={() => {}} />); });
  await flush();
  await flush();
});
afterEach(() => { act(() => root.unmount()); host.remove(); vi.useRealTimers(); vi.unstubAllGlobals(); });

describe("a Rule JSON 3.0 scope in Rule Review", () => {
  it("is first in the queue and shows what it governs, its condition, every exclusion with its source, and the rules it governs", () => {
    expect(card().getAttribute("aria-label")).toBe(SCOPE.text);
    expect(q(".rex-kind")?.textContent).toBe("Scope");
    const view = q(".r3-scope")!;
    expect(view.getAttribute("data-scope")).toBe("s-1");
    expect(view.querySelector(".r3-facts")?.textContent).toContain("Restricts");
    expect(view.querySelector(".r3-facts")?.textContent).toContain("Treppe");
    expect(view.textContent).toContain("In einem Gebäude"); // the condition, by its label
    const exclusions = qa(".r3-exclusions > li");
    expect(exclusions).toHaveLength(2);
    expect(exclusions[0].textContent).toContain("Leiter");
    expect(exclusions[0].textContent).toContain("Leitern"); // the quoted wording beside its entry
    expect(exclusions[0].className).not.toContain("unresolved");
    expect(exclusions[1].className).toContain("unresolved");
    expect(exclusions[1].querySelector(".r3-badge.unresolved")?.textContent).toBe("Unresolved");
    expect(exclusions[1].textContent).toContain("a person decides: Treppen in fliegenden Bauten"); // the finding at its exclusion
    expect(q(".r3-scope-warning")?.textContent).toContain("1 exclusion is not expressed as logic");
    expect(view.textContent).toContain(P1); // a source reference
    expect(q(".r3-affected")?.textContent).toContain("Lichte Breite von Treppen");
  });

  it("warns that unreviewed scopes and unresolved exclusions prevent a reliable evaluation", () => {
    const warning = q(".rv-scope-warning")!;
    expect(warning.textContent).toContain("1 of 1 scope is not accepted");
    expect(warning.textContent).toContain("2 rules apply");
    expect(warning.textContent).toContain("1 exclusion is not expressed as logic");
    expect(qa(".rv-nav").some((n) => n.textContent?.includes("Scopes"))).toBe(true);
  });

  it("refuses the export while a scope that governs an accepted rule is not accepted", () => {
    expect(q(".rv-exportnote.blocked")?.textContent).toContain("Export blocked: 1 scope decides where accepted rules apply but is not accepted (s-1)");
    expect(q(".rv-exportnote.ok")).toBeNull();
  });

  it("accepts a scope with unresolved exclusions only with a reason, through the same review events as a rule", async () => {
    await click(button("Accept"));
    expect(bodies).toHaveLength(0); // the reason is asked for first
    const confirm = button("Accept scope")!;
    expect(confirm.disabled).toBe(true);
    await fill(q<HTMLTextAreaElement>(".rex-form textarea")!, "Fliegende Bauten kommen im Projekt nicht vor.");
    await click(button("Accept scope"));
    expect(bodies[0]).toMatchObject({ ruleId: KEY, action: "accept", reason: "Fliegende Bauten kommen im Projekt nicht vor.", reviewer: "Robin" });
    expect(q(".rv-exportnote.blocked")).toBeNull(); // the state is loaded again: the scope no longer stops the export
    expect(button(/^Download approved rules/)?.disabled).toBe(false);
  });

  it("opens a rule it governs, and the rule names the scope and its review state", async () => {
    await click(button("Lichte Breite von Treppen"));
    expect(card().getAttribute("aria-label")).toBe("Lichte Breite von Treppen");
    const governing = q(".r3-governing")!;
    expect(governing.textContent).toContain("s-1");
    expect(governing.textContent).toContain("not reviewed");
    expect(governing.textContent).toContain("1 unresolved exclusion");
    expect(governing.textContent).toContain("not exported until that scope is accepted");
    await click(governing.querySelector("button"));
    expect(card().getAttribute("aria-label")).toBe(SCOPE.text);
  });

  it("shows a correction suggestion on its rule, not applied, and opens the editor with it", async () => {
    const r12 = RULESET.rules.find((r) => r.id === "r-1.2")!;
    await click(qa<HTMLButtonElement>("button").find((b) => /r-1\.2|Steigung und Auftritt/.test(b.textContent ?? "")));
    const panel = q('[aria-label="Correction suggestion"]')!;
    expect(panel.querySelector("summary")?.textContent).toBe("Correction suggestion (not applied): it would change the conditions of this rule.");
    expect(panel.textContent).toContain("it is applied only if you take it over");
    expect(panel.textContent).toContain("stair.in_building");
    await click(button("Edit with suggestion"));
    const draft = JSON.parse(q<HTMLTextAreaElement>('textarea[aria-label="Edited Rule JSON"]')!.value) as Record<string, unknown>;
    expect(draft.when).toEqual({ fact: "stair.in_building" });
    expect(draft.src).toEqual(r12.src); // what the system owns is the record's own
    expect(bodies).toHaveLength(0); // nothing is sent before the reviewer saves
  });

  it("shows what another extraction read in place of a rule, and an edit can take it over", async () => {
    await click(qa<HTMLButtonElement>("button").find((b) => /r-1\.2|Steigung und Auftritt/.test(b.textContent ?? "")));
    const panel = q('[aria-label="Another reading"]')!;
    expect(panel.querySelector("summary")?.textContent).toBe("Another extraction read this rule with a different requirement, conditions (not applied).");
    expect(panel.textContent).toContain("The rule above stays in force");
    expect(panel.textContent).toContain("stair.steps");
    await click(button("Edit with this reading"));
    expect((JSON.parse(q<HTMLTextAreaElement>('textarea[aria-label="Edited Rule JSON"]')!.value) as Record<string, unknown>).modality).toBe("should");
    expect(bodies).toHaveLength(0);
    expect(button("Edit with this reading")).toBeUndefined(); // the open form is finished or cancelled first
  });

  it("says on a rule that no scope governs it when the rule set has scopes", async () => {
    const seen: string[] = [];
    for (let i = 0; i < 8 && !/No scope of this rule set/.test(q('[aria-label="Scopes that govern this rule"]')?.textContent ?? ""); i++) {
      await click(q('button[aria-label="Next rule"]'));
      seen.push(card().getAttribute("aria-label") ?? "");
    }
    expect(q('[aria-label="Scopes that govern this rule"]')?.textContent).toContain("No scope of this rule set governs this rule");
    expect(seen.length).toBeGreaterThan(1); // the rules s-1 governs (first in the queue after the scope) do not carry the note
    await click(button("Lichte Breite von Treppen"));
    expect(q('[aria-label="Scopes that govern this rule"]')?.textContent).toContain("Where it applies is decided by");
  });

  it("is not counted as a rule", () => {
    expect(document.body.textContent).not.toMatch(/\b6 rules\b/);
  });
});

// The forms a scope can take besides "part X applies when …" (invented wording): a statement that lets only some provisions
// apply to a class of objects (`governs` the document, `except` those provisions, the class in `unless`), and a restriction
// that is stated for a class only (`for` the class, `when` the restriction). The view must show which provisions are
// excepted and which objects are restricted, so a reviewer can see an inverted or misapplied scope.
describe("the forms of a Rule JSON 3.0 scope in the scope view", () => {
  const item = (scope: Record<string, unknown>): RuleItem => {
    const set = { ...RULESET, facts: { ...RULESET.facts, "stair.temporary": { label: "Provisorische Treppe", type: "boolean" } }, scopes: [scope] };
    return applyReview(toScopeItem(scope, ruleSet3Context(set)), entry({ kind: "scope", affectedRules: ["r-1.1"] }));
  };
  const render = async (scope: Record<string, unknown>) => {
    await act(async () => { root.render(<ScopeView scope={item(scope)} />); });
    return host.querySelector<HTMLElement>(".r3-scope")!;
  };

  it("shows the provisions that still apply when only some provisions apply to a class of objects", async () => {
    const view = await render({ id: "s-1", governs: "document", except: [P3], subject: "stair",
                                text: "Für provisorische Treppen gilt nur Abschnitt 1 Absatz 3.", unless: [{ fact: "stair.temporary", src: { element: P1 } }], src: [P1] });
    expect(view.querySelector(".r3-facts")?.textContent).toContain("the whole document");
    expect(view.querySelector(".r3-scope-except")?.textContent).toContain(P3);
    const selective = view.querySelector(".r3-scope-selective")!.textContent!;
    expect(selective).toContain("Selective applicability: where the exclusion below holds, only");
    expect(selective).toContain(`${P3} applies; the rest of the document does not apply there.`);
    expect(view.querySelector(".r3-scope-note")).toBeNull();
  });

  it("warns that an allow-list the wording states is lost, and that a class without a restriction restricts nothing", async () => {
    const scope = { id: "s-1", governs: [P3], subject: "stair", for: { fact: "stair.temporary" }, src: [P1],
                    text: "Für provisorische Treppen gilt nur Abschnitt 1 Absatz 3." };
    const set = { ...RULESET, facts: { ...RULESET.facts, "stair.temporary": { label: "Provisorische Treppe", type: "boolean" } }, scopes: [scope] };
    const flagged = applyReview(toScopeItem(scope, ruleSet3Context(set)), entry({ kind: "scope", affectedRules: ["r-1.1"], findings: [
      { category: "potential_issue", code: "scope_allow_list_missing", message: "the cited wording lets only certain provisions apply", path: "/scopes/0", element: P1 }] }));
    await act(async () => { root.render(<ScopeView scope={flagged} />); });
    const view = host.querySelector<HTMLElement>(".r3-scope")!;
    expect(view.querySelector(".r3-scope-warning")?.textContent).toContain("every other provision still applies to those objects");
    expect(view.textContent).toContain("governs the whole document, the allowed provisions as “Except”, the class of objects as an exclusion");
    expect(view.textContent).toContain("No condition and no exclusion is stated for this class, so the scope restricts nothing.");
    expect(view.textContent).not.toContain("Objects outside this class are not restricted");
  });

  it("shows the class of objects a restriction is stated for, apart from the restriction itself", async () => {
    const view = await render({ id: "s-1", governs: ["doc/c-1", "doc/c-2"], subject: "stair", for: { fact: "stair.temporary" },
                                when: { fact: "stair.in_building" }, text: "Für provisorische Treppen gelten die Abschnitte 1 und 2 nur in Gebäuden.", src: [P1] });
    const facts = view.querySelector(".r3-facts")!.textContent!;
    expect(facts).toContain("doc/c-1");
    expect(facts).toContain("doc/c-2");
    expect(view.querySelector(".r3-scope-except")).toBeNull();
    expect(view.textContent).toContain("Restricts only (class of objects)");
    expect(view.textContent).toContain("Provisorische Treppe");
    expect(view.textContent).toContain("For that class, applies only when");
    expect(view.textContent).toContain("Objects outside this class are not restricted");
  });

  it("keeps the plain form unchanged: one governed part, no class, no excepted provision", async () => {
    const view = await render(SCOPE);
    expect(view.querySelector(".r3-facts")?.textContent).toContain("doc/c-1");
    expect(view.querySelector(".r3-scope-except")).toBeNull();
    expect(view.querySelector(".r3-scope-note")).toBeNull();
    expect(view.textContent).not.toContain("Restricts only");
    expect(view.textContent).toContain("Applies when");
  });
});
