// The rule-extraction client (live.ts) and the mapping of a stored rules.json (ruleResults.ts), without any UI.
import { afterEach, describe, expect, it, vi } from "vitest";
import { type RuleReviewEntry, EXTRACTION_TIMEOUT_MS, ExtractionWaitError, HttpError, getRuleExtraction, loadRules, startRuleExtraction, watchRuleExtraction, type RuleExtractionStatus } from "./live";
import { PROVISION_TYPES, applyReview, generatedAt, matchesFilter, matchesSearch, overviewOf, pagesLabel, provisionCoverage, provisionOf, queueOrder, toRuleItem, toRuleResults, validPages } from "./ruleResults";
import { el, modelOf } from "../testing";
import { LEGACY_RULES_FILE, RULE_DOOR, RULE_FIRE, RULE_FOREIGN, STORED, rule, rulesFile, status } from "./ruleTestData";

const json = (body: unknown, code = 200) => new Response(JSON.stringify(body), { status: code, headers: { "Content-Type": "application/json" } });
afterEach(() => { vi.unstubAllGlobals(); vi.useRealTimers(); });

describe("rule extraction client", () => {
  it("starts with POST, reads the status and the stored rules with GET, and treats 404 as 'none'", async () => {
    const fetchMock = vi.fn()
      .mockResolvedValueOnce(json(status("queued"), 202))
      .mockResolvedValueOnce(json({ detail: "none" }, 404))
      .mockResolvedValueOnce(json({ detail: "none" }, 404))
      .mockResolvedValueOnce(json(STORED));
    vi.stubGlobal("fetch", fetchMock);
    expect((await startRuleExtraction("j1")).status).toBe("queued");
    expect(await getRuleExtraction("j1")).toBeNull();
    expect(await loadRules("j1")).toBeNull();
    expect(await loadRules("j1")).toEqual(STORED);
    expect(fetchMock.mock.calls.map(([url, init]) => `${init?.method ?? "GET"} ${url}`)).toEqual([
      "POST /api/jobs/j1/rule-extraction", "GET /api/jobs/j1/rule-extraction", "GET /api/jobs/j1/files/rules.json", "GET /api/jobs/j1/files/rules.json",
    ]);
  });

  it("keeps the HTTP status and the backend's explanation of a refusal", async () => {
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue(json({ detail: "A rule extraction of this job is already queued or running." }, 409)));
    const error = await startRuleExtraction("j1").catch((e) => e);
    expect(error).toBeInstanceOf(HttpError);
    expect(error.status).toBe(409);
    expect(error.message).toBe("A rule extraction of this job is already queued or running.");
  });

  it("watches until the backend reports a final status and passes every status on", async () => {
    vi.useFakeTimers();
    const seen: RuleExtractionStatus[] = [status("queued"), status("running"), status("running"), status("completed")];
    vi.stubGlobal("fetch", vi.fn(async () => json(seen.shift())));
    const onStatus = vi.fn();
    const done = watchRuleExtraction("j1", onStatus, { intervalMs: 1000 });
    await vi.advanceTimersByTimeAsync(3000);
    expect((await done)?.status).toBe("completed");
    expect(onStatus.mock.calls.map(([s]) => s.status)).toEqual(["queued", "running", "running", "completed"]);
  });

  it("gives up with a timeout error after the allowed time while the extraction goes on", async () => {
    vi.useFakeTimers();
    vi.stubGlobal("fetch", vi.fn(async () => json(status("running"))));
    const result = watchRuleExtraction("j1", () => {}, { intervalMs: 1000, timeoutMs: 5000 }).catch((e) => e);
    await vi.advanceTimersByTimeAsync(6000);
    const error = await result;
    expect(error).toBeInstanceOf(ExtractionWaitError);
    expect(error.kind).toBe("timeout");
    expect(EXTRACTION_TIMEOUT_MS).toBeGreaterThan(10 * 60 * 1000); // longer than one Bedrock attempt may take
  });

  it("reports a lost connection only after repeated failures, and recovers from a single one", async () => {
    vi.useFakeTimers();
    const answers: Array<"down" | RuleExtractionStatus> = ["down", status("running"), "down", "down", "down"];
    vi.stubGlobal("fetch", vi.fn(async () => { const a = answers.shift(); if (a === "down" || !a) throw new TypeError("offline"); return json(a); }));
    const result = watchRuleExtraction("j1", () => {}, { intervalMs: 1000 }).catch((e) => e);
    await vi.advanceTimersByTimeAsync(10000);
    const error = await result;
    expect(error).toBeInstanceOf(ExtractionWaitError);
    expect(error.kind).toBe("connection");
  });

  it("stops quietly when the caller leaves", async () => {
    vi.useFakeTimers();
    vi.stubGlobal("fetch", vi.fn(async () => json(status("running"))));
    const ctrl = new AbortController();
    const result = watchRuleExtraction("j1", () => {}, { signal: ctrl.signal, intervalMs: 1000 });
    await vi.advanceTimersByTimeAsync(1500);
    ctrl.abort();
    await vi.advanceTimersByTimeAsync(1000);
    expect((await result)?.status).toBe("running");
  });
});

describe("mapping a stored rules.json", () => {
  it("keeps each record unchanged and derives only what the record states", () => {
    const r = toRuleResults(STORED)!;
    expect(r.items.map((i) => i.rule)).toEqual([RULE_DOOR, RULE_FIRE, RULE_FOREIGN]);
    const door = r.items[0];
    expect(door).toMatchObject({ id: "tuer-breite", title: RULE_DOOR.title, type: "obligation", reviewStatus: "draft" });
    expect(door.checkFlags).toEqual([]); // the checks' findings come with the review state, never from the file
    expect(door.ambiguities).toEqual(["term: Der Begriff 'Tür' ist nicht definiert."]);
    expect(door.sources).toEqual([{ elementId: "doc/par-1/abs-1", sentenceId: "doc/par-1/abs-1/satz-1", role: undefined }]);
    expect(r.legacy).toBe(false);
    expect(r.generation).toMatchObject({ modelId: "eu.anthropic.claude-sonnet-4-6", promptVersion: "15", proposed: 4 });
  });

  it("returns null without a file, reads only a 3.0 rule set, and marks a Rule JSON 2.0 file as legacy", () => {
    expect(toRuleResults(null)).toBeNull();
    expect(toRuleResults([RULE_FIRE])).toMatchObject({ items: [], legacy: false }); // a bare list is not a rule set
    expect(toRuleResults(LEGACY_RULES_FILE)).toMatchObject({ items: [], scopes: [], legacy: true, generation: null });
    expect(toRuleResults(rulesFile([RULE_FIRE], { modelId: "m" }))!.generation?.proposed).toBeUndefined();
  });

  it("counts only well-defined review statuses", () => {
    const approved = rule("a", "A", "doc/par-1/abs-1", { status: "approved" });
    const r = toRuleResults(rulesFile([RULE_DOOR, RULE_FIRE, RULE_FOREIGN, approved]))!;
    expect(overviewOf(r)).toEqual({ total: 4, pending: 2, reviewed: 1, approved: 1, accepted: 0, rejected: 0, edited: 0, flagged: 0, judgement: 0, clear: 0, invalid: 0, autoRejected: 1 });
  });

  it("filters and searches", () => {
    const [door0, fire, foreign] = toRuleResults(STORED)!.items;
    const door = { ...door0, checkFlags: ["value missing"] };
    expect([door, fire, foreign].map((i) => matchesFilter(i, "pending"))).toEqual([true, true, false]);
    expect([door, fire, foreign].map((i) => matchesFilter(i, "flagged"))).toEqual([true, false, false]);
    expect(matchesSearch(fire, "  BRAND ")).toBe(true);
    expect(matchesSearch(fire, "tür")).toBe(false);
    expect(matchesSearch(door, "obligation")).toBe(true);
  });

  it("puts a classified rule in exactly one automatic-check group, by its class", () => {
    const [door] = toRuleResults(STORED)!.items;
    const as = (reviewClass: "no_issues" | "potential_issues" | "requires_judgement" | "invalid") =>
      // a rule with a potential issue and a judgement note, as the 3.0 review sends it
      ({ ...door, checkFlags: ["value missing"], checkNotes: ["judgement"], reviewClass });
    const groups = (r: ReturnType<typeof as>) => (["flagged", "assess", "clear"] as const).filter((f) => matchesFilter(r, f));
    expect(groups(as("potential_issues"))).toEqual(["flagged"]);
    expect(groups(as("requires_judgement"))).toEqual(["assess"]);
    expect(groups(as("no_issues"))).toEqual(["clear"]);
    expect(groups(as("invalid"))).toEqual([]);
  });

  it("identifies an extraction by its generation time", () => {
    expect(generatedAt(STORED)).toBe("2026-11-18T19:19:20+00:00");
    expect(generatedAt([RULE_FIRE])).toBeNull();
    expect(generatedAt(null)).toBeNull();
  });
});

describe("generation facts and page helpers", () => {
  it("reads the coverage and repair counts the backend stored, and leaves out what it did not", () => {
    expect(toRuleResults(STORED)!.generation).toMatchObject({ repaired: 0, coverage: { sentences: 10, sentencesCited: 8, elements: 5, elementsCited: 5 } });
    const old = toRuleResults(rulesFile([RULE_FIRE], { modelId: "m" }))!.generation!;
    expect(old.coverage).toBeUndefined();
    expect(old.repaired).toBeUndefined();
    expect(toRuleResults(rulesFile([RULE_FIRE], { coverage: { sentences: "10" } }))!.generation!.coverage).toBeUndefined();
    expect(toRuleResults(rulesFile([RULE_FIRE], { counts: { repaired: 2 } }))!.generation!.repaired).toBe(2);
    expect(toRuleResults(rulesFile([RULE_FIRE], { workflow: { sourceCheck: { partsChecked: 1, grounded: 2, dropped: 0, open: 1 },
      corrections: { requested: 7, failed: 1, applied: 3, technical: 1, changed: 1, added: 1, suggested: 1, rejected: 1, declined: 1 } } }))!.generation!.followUp)
      .toEqual({ partsChecked: 1, grounded: 2, dropped: 0, open: 1, requested: 7, applied: 3, suggested: 1, rejected: 1, declined: 1, failed: 0, correctionFailed: 1,
                 kinds: { technical: 1, changed: 1, added: 1 } });
    // a file from before they were told apart does not say what its applied corrections changed
    expect(toRuleResults(rulesFile([RULE_FIRE], { workflow: { corrections: { requested: 1, applied: 1 } } }))!.generation!.followUp).toMatchObject({ applied: 1, kinds: null });
    expect(toRuleResults(rulesFile([RULE_FIRE], { workflow: { sourceCheck: { partsChecked: 0, failed: 2 }, corrections: { requested: 0 } } }))!
      .generation!.followUp?.failed).toBe(2);
    expect(toRuleResults(rulesFile([RULE_FIRE], { workflow: { sourceCheck: { partsChecked: 0 }, corrections: { requested: 0 } } }))!.generation!.followUp).toBeUndefined();
    expect(toRuleResults(rulesFile([RULE_FIRE], { modelId: "m" }))!.generation!.followUp).toBeUndefined();
  });

  it("reads what a repeated extraction did with the earlier rules", () => {
    const other = { id: "r-1", record: { id: "r-1x", text: "Anders gelesen." } };
    const incremental = { previousRulesRetained: 5, newCandidates: 4, alreadyStated: [{ id: "r-2", candidate: "r-9" }], draftsReplaced: [{ id: "r-3", by: "r-3b" }],
                          draftsNotFoundAgain: ["r-4"], otherReadings: [other, { id: "r-5" }], besideOthers: [{ id: "r-6", other: "r-1" }, { id: "r-7" }] };
    expect(toRuleResults(rulesFile([RULE_FIRE], { incremental }))!.generation!.merge)
      .toEqual({ kept: 5, repeated: 1, replaced: 1, notFound: ["r-4"], otherReadings: [{ id: "r-1", text: "Anders gelesen.", record: other.record }],
                 beside: [{ id: "r-6", other: "r-1" }] });
    // a first extraction, and a file from before drafts were replaced
    expect(toRuleResults(rulesFile([RULE_FIRE], {}))!.generation!.merge).toBeUndefined();
    expect(toRuleResults(rulesFile([RULE_FIRE], { incremental: { previousRulesRetained: 5, exactDuplicatesSkipped: 2 } }))!.generation!.merge).toBeUndefined();
  });

  it("keeps the mark of a statement left out of a passage that rules cite", () => {
    const uncitedNormative = [{ id: "doc/p-1", text: "Pictograms should be preferred.", statement: true }, { id: "doc/p-2", text: "Signs shall be lit." }];
    expect(toRuleResults(rulesFile([RULE_FIRE], { coverage: { uncitedNormative } }))!.generation!.uncitedNormative)
      .toEqual([{ id: "doc/p-1", text: "Pictograms should be preferred.", statement: true }, { id: "doc/p-2", text: "Signs shall be lit." }]);
  });

  it("keeps only page numbers that can be pages of the document", () => {
    expect(validPages([1, 9, 10, 11, 0, -2, 3.5, 83], 10)).toEqual([1, 9, 10]);
    expect(validPages([], 5)).toEqual([]);
  });

  it("writes page numbers as a person reads them", () => {
    expect(pagesLabel([])).toBe("");
    expect(pagesLabel([9])).toBe("p. 9");
    expect(pagesLabel([10, 9])).toBe("p. 9–10");
    expect(pagesLabel([3, 7])).toBe("pp. 3, 7");
    expect(pagesLabel([4, 4, 5])).toBe("p. 4–5");
  });
});

describe("applying the reviewers' decisions", () => {
  const entry = (over: Partial<RuleReviewEntry> = {}): RuleReviewEntry => ({
    ruleSha256: "a".repeat(64), state: "pending", edited: false, verification: "unverified", lastEventId: 0, reviewer: null, reason: null, at: null, effectiveRule: null, ...over,
  });

  it("leaves the item as extracted without a review entry", () => {
    const [door] = toRuleResults(STORED)!.items;
    expect(applyReview(door, undefined)).toBe(door);
    expect(door.human).toBeNull();
  });

  it("takes the decision and keeps the extracted record and the sources", () => {
    const [door] = toRuleResults(STORED)!.items;
    const decided = applyReview(door, entry({ state: "accepted", reviewer: "Dana" }));
    expect(decided).toMatchObject({ human: "accepted", edited: false, id: "tuer-breite" });
    expect(decided.rule).toBe(door.rule);
    expect(decided.sources).toEqual(door.sources);
    expect(decided.effective).toBe(door.rule);
  });

  it("shows the edited record in force with its own notes, while the extracted record stays", () => {
    const [door] = toRuleResults(STORED)!.items;
    const fixed = { ...RULE_DOOR, title: "Neu formuliert.", review: { ...RULE_DOOR.review, ambiguities: [] } };
    const edited = applyReview(door, entry({ edited: true, effectiveRule: fixed, verification: "unverified" }));
    expect(edited).toMatchObject({ title: "Neu formuliert.", edited: true, checkFlags: [], ambiguities: [], human: "pending" });
    expect(edited.rule).toBe(door.rule);
    expect(edited.effective).toBe(fixed);
    expect(door.ambiguities).toHaveLength(1); // the extracted rule keeps its own
  });

  it("counts and filters by the reviewers' decisions once there are some", () => {
    const items = toRuleResults(STORED)!.items;
    const [a, b, c] = [applyReview(items[0], entry({ state: "accepted" })), applyReview(items[1], entry({ state: "rejected" })), applyReview(items[2], entry({ edited: true, effectiveRule: items[2].rule }))];
    expect(overviewOf({ ...toRuleResults(STORED)!, items: [a, b, c] })).toMatchObject({ pending: 1, accepted: 1, rejected: 1, edited: 1, reviewed: 0, approved: 0 });
    expect([a, b, c].map((i) => matchesFilter(i, "accepted"))).toEqual([true, false, false]);
    expect([a, b, c].map((i) => matchesFilter(i, "rejected"))).toEqual([false, true, false]);
    expect([a, b, c].map((i) => matchesFilter(i, "pending"))).toEqual([false, false, true]);
    expect(matchesFilter(c, "reviewed")).toBe(false); // the file's own "reviewed" status is not used once decisions are stored
  });
});


describe("provisions: the grouping of the review queue, for any document type", () => {
  // German law (section sign), EU law (article), a technical standard (clause) and a type the page does not know, as the document model names them
  const german = modelOf([
    el("doc", "document", null, ["doc/par-6"], { region: "document" }),
    el("doc/par-6", "paragraph", "doc", ["doc/par-6/abs-5"], { marker: "§ 6", title: "Abstandsflächen" }),
    el("doc/par-6/abs-5", "absatz", "doc/par-6", [], { marker: "(5)" }),
  ]);
  const eu = modelOf([
    el("doc", "document", null, ["doc/art-4"], { region: "document" }),
    el("doc/art-4", "article", "doc", ["doc/art-4/para-1"], { marker: "Artikel 4", title: "Verfügbarkeit auf dem Markt" }),
    el("doc/art-4/para-1", "article_paragraph", "doc/art-4", [], { marker: "1." }),
  ]);
  const standard = modelOf([
    el("doc", "document", null, ["doc/c-5", "doc/annex-b"], { region: "document" }),
    el("doc/c-5", "clause", "doc", ["doc/c-5/c-5_1"], { marker: "5", title: "Glimmer wheels" }),
    el("doc/c-5/c-5_1", "clause", "doc/c-5", ["doc/c-5/c-5_1/txt-1"], { marker: "5.1", title: "Wheel colours" }),
    el("doc/c-5/c-5_1/txt-1", "text", "doc/c-5/c-5_1", []),
    el("doc/annex-b", "standard_annex", "doc", ["doc/annex-b/tab-1"], { marker: "Anhang B", title: "Lantern shades" }),
    el("doc/annex-b/tab-1", "table", "doc/annex-b", []),
  ]);
  const unknown = modelOf([el("x/u-5", "unit_of_another_kind", null, ["x/u-5/sub"], { marker: "5" }), el("x/u-5/sub", "text", "x/u-5", [])]);
  const byId = (m: ReturnType<typeof modelOf>) => new Map(m.elements.map((e) => [e.id, e]));
  const ruleAt = (id: string, elementId: string, role = "primary") => toRuleItem(rule(id, id, elementId, {}, { src: [{ element: elementId, role }] }));

  it("names the provision as the document prints it, for German and EU documents alike", () => {
    expect(provisionOf(ruleAt("a", "doc/par-6/abs-5"), byId(german))).toEqual({ id: "doc/par-6", label: "§ 6 · Abstandsflächen" });
    expect(provisionOf(ruleAt("b", "doc/art-4/para-1"), byId(eu))).toEqual({ id: "doc/art-4", label: "Artikel 4 · Verfügbarkeit auf dem Markt" });
  });

  it("knows no provision for a document type it has not been told about, instead of guessing; the set is the one place to extend", () => {
    expect(provisionOf(ruleAt("c", "x/u-5/sub"), byId(unknown))).toBeNull();
    expect(provisionCoverage(byId(unknown), [ruleAt("c", "x/u-5/sub")])).toBeNull();
    expect(PROVISION_TYPES.has("unit_of_another_kind")).toBe(false);
  });

  it("groups the rules of a technical standard under the nearest clause, or the annex for text outside any clause", () => {
    expect(provisionOf(ruleAt("c", "doc/c-5/c-5_1/txt-1"), byId(standard))).toEqual({ id: "doc/c-5/c-5_1", label: "5.1 · Wheel colours" });
    expect(provisionOf(ruleAt("t", "doc/annex-b/tab-1"), byId(standard))).toEqual({ id: "doc/annex-b", label: "Anhang B · Lantern shades" });
  });

  it("prefers the provision of the primary source, and finds none for a source outside the document", () => {
    const two = toRuleItem(rule("m", "m", "doc/par-6/abs-5", {}, { src: [{ element: "doc/art-4", role: "context" }, { element: "doc/par-6/abs-5" }] }));
    expect(provisionOf(two, new Map([...byId(german), ...byId(eu)]))?.id).toBe("doc/par-6");
    expect(provisionOf(ruleAt("x", "doc/elsewhere"), byId(german))).toBeNull();
  });

  it("counts how many provisions have a rule, as a count and not as completeness", () => {
    const many = modelOf([...german.elements, el("doc/par-7", "paragraph", "doc", [], { marker: "§ 7" })]);
    expect(provisionCoverage(byId(many), [ruleAt("a", "doc/par-6/abs-5"), ruleAt("b", "doc/par-6")])).toEqual({ total: 2, withRules: 1 });
  });

  it("puts rules with a flag first and otherwise keeps the order; document order changes nothing; nothing is dropped", () => {
    const flagged = { ...toRuleItem(RULE_DOOR), checkFlags: ["value missing"] };
    const plain = [toRuleItem(RULE_FIRE), toRuleItem(RULE_FOREIGN)];
    const items = [plain[0], flagged, plain[1]];
    expect(queueOrder(items, "flagged").map((r) => r.id)).toEqual(["tuer-breite", "brandabschnitt", "fremd"]);
    expect(queueOrder(items, "document")).toEqual(items);
    expect(queueOrder(items, "flagged")).toHaveLength(3);
    expect(items.map((r) => r.id)).toEqual(["brandabschnitt", "tuer-breite", "fremd"]); // the input is not reordered
  });
});
