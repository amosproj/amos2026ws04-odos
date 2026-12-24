// @vitest-environment jsdom
// The 3.0 rule card and the extraction status: the sentence written once, plain groups on one line, rejected candidates and
// problems of the rule set listed. Fixture: rule3TestData.ts (test-only, fictional).
import { act, type ReactNode } from "react";
import { createRoot } from "react-dom/client";
import { afterEach, describe, expect, it } from "vitest";
import { ExtractionStatusPanel } from "./ExtractionStatus";
import { Rule3View } from "./Rule3View";
import { toRuleResults } from "./ruleResults";
import { R_FORMULA, R_TABLE, R_WIDTH, RULESET3 } from "./rule3TestData";

(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

let cleanup: (() => void) | null = null;
function render(node: ReactNode): HTMLElement {
  const host = document.createElement("div");
  document.body.append(host);
  const root = createRoot(host);
  act(() => root.render(node));
  cleanup = () => { act(() => root.unmount()); host.remove(); };
  return host;
}
afterEach(() => { cleanup?.(); cleanup = null; });
const item = (rule: Record<string, unknown>) => toRuleResults({ ...RULESET3, rules: [rule] })!.items[0];

describe("the 3.0 rule card", () => {
  it("writes the sentence once: under the title, or as the heading when the rule has none", () => {
    expect(render(<Rule3View rule={item(R_FORMULA)} />).querySelector(".r3-text")).toBeNull();
    cleanup?.();
    expect(render(<Rule3View rule={item(R_WIDTH)} />).querySelector(".r3-text")?.textContent).toBe(R_WIDTH.text);
  });

  it("writes a few plain conditions of a group on one line and keeps richer groups as a list", () => {
    const when = { op: "and", args: [{ op: "==", args: [{ fact: "stair.kind" }, "Haupttreppe"] }, { fact: "stair.existing" },
                                     { op: "in", args: [{ fact: "stair.usage_class" }, ["T1", "T2"]] }] };
    const host = render(<Rule3View rule={item({ ...R_WIDTH, id: "r-x", when })} />);
    const group = host.querySelector(".r3-group.and.compact")!;
    expect(group.querySelector(".r3-group-head")?.textContent).toBe("All of these");
    expect(group.querySelectorAll(".r3-inline > li")).toHaveLength(3);
    expect([...group.querySelectorAll(".r3-joiner")].map((j) => j.textContent)).toEqual(["and", "and"]);
    expect(group.querySelector('[data-r3-path="/when/args/2"] .r3-chip')?.textContent).toBe("T1"); // findings still find their node
    cleanup?.();
    const nested = render(<Rule3View rule={item(R_TABLE)} />); // a rule reference is not a plain condition
    expect(nested.querySelector(".r3-group.or")?.classList.contains("compact")).toBe(false);
  });
});

describe("the extraction status", () => {
  const part = { targetId: "doc/c-2", label: "2 Nachweise", status: "completed", response: "complete", ruleCount: 2, reason: null, quoteRepairs: 0, uncitedNormative: 0 };

  it("lists the rejected candidates with their part and reasons, and the problems of the rule set", () => {
    const host = render(<ExtractionStatusPanel generation={{ status: { complete: true, parts: [part] } }}
                                               rejected={[{ id: "r-9", part: "doc/c-2", reasons: ["require: needs at least 2 item(s)"] }]}
                                               setIssues={["/entities: 'flügel' is not a name in ASCII snake_case"]} />);
    const rejected = host.querySelector('[aria-label="Rejected candidate rules"]')!;
    expect(rejected.textContent).toContain("1 candidate rule was rejected as not valid Rule JSON 3.0");
    expect(rejected.querySelector("li")?.textContent).toBe("r-9 in 2 Nachweise: require: needs at least 2 item(s)");
    const set = host.querySelector('[aria-label="Problems of the rule set"]')!;
    expect(set.textContent).toContain("The rules can still be reviewed; the approved export waits until it is fixed.");
    expect(set.textContent).toContain("'flügel'");
  });

  it("names the restatements folded into the requirement they repeat and the object types the system declared", () => {
    const host = render(<ExtractionStatusPanel generation={{ status: { complete: true, parts: [part] },
      consolidated: [{ rule: "r-5.1", restatement: "r-a.1", sources: ["doc/annex-a/p-1"] }], impliedEntities: ["oeffnung"] }} />);
    const folded = host.querySelector('[aria-label="Folded restatements"]')!;
    expect(folded.textContent).toContain("1 candidate rule only restated a requirement it cites and was folded into it.");
    expect(folded.querySelector("li")?.textContent).toBe("r-a.1 into r-5.1, which now also cites doc/annex-a/p-1");
    expect(host.querySelector('[aria-label="Entities declared by the system"]')?.textContent).toContain("oeffnung");
  });

  const nothing = { partsChecked: 0, grounded: 0, dropped: 0, open: 0, requested: 0, applied: 0, suggested: 0, rejected: 0, declined: 0, failed: 0, correctionFailed: 0,
                    kinds: { technical: 0, changed: 0, added: 0 } };

  it("says what the second reading and the corrections did, and that neither confirms a rule", () => {
    const followUp = { ...nothing, partsChecked: 2, grounded: 3, dropped: 1, open: 1, requested: 7, applied: 3, suggested: 2, rejected: 1, declined: 1, kinds: { technical: 1, changed: 1, added: 1 } };
    const host = render(<ExtractionStatusPanel generation={{ status: { complete: true, parts: [part] }, followUp }} />);
    const block = host.querySelector('[aria-label="Source check and corrections"]')!;
    expect(block.querySelector("summary")?.textContent).toBe("The model was asked again about 7 rules or passages: 1 technical repair, 1 corrected, 1 added, 2 corrections kept as suggestions for review, 1 correction rejected, 1 left unchanged.");
    expect(block.textContent).toContain("3 claims tied to a passage, 1 dropped as not tied to the source, 1 left on its rule as a question.");
    expect(block.textContent).toContain("A correction is rejected when it is not valid Rule JSON, brings a new problem, loses part of the requirement or only hides the finding.");
    expect(block.textContent).toContain("Every other correction of the meaning (subject, scope, modality, conditions, exceptions, values, relations or the requirement) is shown as a suggestion");
    expect(block.textContent).toContain("Neither the second reading nor a correction confirms a rule");
    expect(block.textContent).not.toMatch(/verified|confirmed as/i);
    const quiet = render(<ExtractionStatusPanel generation={{ status: { complete: true, parts: [part] },
      followUp: { ...nothing, partsChecked: 2 } }} />);
    expect(quiet.querySelector('[aria-label="Source check and corrections"] > summary')?.textContent).toBe("A model read the source a second time for 2 parts; no correction was needed.");
  });

  it("does not call a rule whose content was corrected or added a successful technical repair", () => {
    const followUp = { ...nothing, requested: 5, applied: 5, kinds: { technical: 1, changed: 2, added: 1 } }; // the added rule states two passages
    const host = render(<ExtractionStatusPanel generation={{ status: { complete: true, parts: [part] }, followUp }} />);
    expect([...host.querySelectorAll(".xd-chip")].map((c) => [c.className.replace("xd-chip ", ""), c.textContent]))
      .toEqual([["info", "3 rules corrected or added by a second request"], ["ok", "1 technical repair"]]);
    const block = host.querySelector('[aria-label="Source check and corrections"]')!;
    expect(block.className).toContain("info");
    expect(block.textContent).toContain("A rule whose content changed that way says so in its open questions, and the extraction report keeps its first version.");
    // a file from before the kinds were counted: nothing is claimed about what its corrections were
    const old = render(<ExtractionStatusPanel generation={{ status: { complete: true, parts: [part] }, followUp: { ...nothing, requested: 2, applied: 2, kinds: null } }} />);
    expect([...old.querySelectorAll(".xd-chip")].map((c) => c.textContent)).toEqual(["2 corrections applied"]);
    expect(old.textContent).not.toMatch(/technical repair(?!s how)/);
  });

  it("says that a second request failed instead of reporting that nothing had to be corrected", () => {
    const followUp = { ...nothing, requested: 3, correctionFailed: 1 };
    const host = render(<ExtractionStatusPanel generation={{ status: { complete: true, parts: [part] }, followUp }} />);
    expect([...host.querySelectorAll(".xd-chip")].map((c) => [c.className.replace("xd-chip ", ""), c.textContent])).toEqual([["info", "correction failed for 1 part"]]);
    const block = host.querySelector('[aria-label="Source check and corrections"]')!;
    expect(block.className).toContain("info");
    expect(block.querySelector("summary")?.textContent).toBe("The model was asked again about 3 rules or passages: the request failed, so the first answer stands.");
    expect(block.textContent).toContain("The correction could not be used for 1 part (the request failed, or its answer was not readable): its rules stand as first extracted, with their findings.");
  });

  it("says what a repeated extraction did with the earlier rules, and shows what it read differently and what it left for a person", () => {
    const merge = { kept: 5, repeated: 3, replaced: 2, notFound: ["r-4"], otherReadings: [{ id: "r-1", text: "Türen müssen 90 cm breit sein.", record: { id: "r-1x", modality: "must" } }],
                    beside: Array.from({ length: 9 }, (_, i) => ({ id: `r-2-${i}`, other: "r-2" })) };
    const host = render(<ExtractionStatusPanel generation={{ status: { complete: true, parts: [part] }, merge }} />);
    const block = host.querySelector('[aria-label="Merged with earlier rules"]')!;
    expect(block.textContent).toContain("5 earlier rules kept as they were, 2 unreviewed drafts replaced by their new version, 3 of the new candidates already stated by an earlier rule.");
    expect(block.textContent).toContain("Not found again, although the passage was read: r-4.");
    expect(block.textContent).toContain("One rule has another reading. The rule in the list stays in force");
    expect(block.querySelector("details pre")?.textContent).toContain('"modality": "must"');
    expect(block.textContent).toContain("9 new rules stay beside an earlier rule of the same passage");
    expect([...block.querySelectorAll("li")].map((li) => li.textContent)).toEqual(merge.beside.slice(0, 8).map((b) => `${b.id} beside r-2`));
    expect(block.textContent).toContain("and 1 more");
    const plain = render(<ExtractionStatusPanel generation={{ status: { complete: true, parts: [part] }, merge: { ...merge, notFound: [], otherReadings: [], beside: [] } }} />);
    expect(plain.querySelector('[aria-label="Merged with earlier rules"]')!.textContent).not.toMatch(/Not found again|another reading|stay beside/);
  });

  it("tells a statement left out of a cited passage from a passage nothing cites", () => {
    const uncitedNormative = [{ id: "doc/c-2/p-1", text: "Pictograms should be preferred.", statement: true }, { id: "doc/c-2/p-1", text: "Labels shall be yellow.", statement: true },
                              { id: "doc/c-2/p-2", text: "Signs shall be lit." }];
    const list = render(<ExtractionStatusPanel generation={{ status: { complete: true, parts: [part] }, uncitedNormative }} />).querySelector('[aria-label="Uncited normative text"]')!;
    expect([...list.querySelectorAll("li")].map((li) => li.textContent)).toEqual([
      "doc/c-2/p-1 Pictograms should be preferred. (the passage is cited, but no rule states this)",
      "doc/c-2/p-1 Labels shall be yellow. (the passage is cited, but no rule states this)", "doc/c-2/p-2 Signs shall be lit."]);
  });

  it("names a missing scope and a second reading that could not be used", () => {
    const unread = { ...part, targetId: "doc/art-4", label: "Art. 4", sourceCheck: "unreadable" };
    const followUp = { ...nothing, partsChecked: 1, failed: 1 };
    const host = render(<ExtractionStatusPanel generation={{ status: { complete: true, parts: [part, unread], scopeMissing: ["doc/art-1"] }, followUp }} />);
    const missing = host.querySelector('[aria-label="Missing scope"]')!;
    expect(missing.textContent).toContain("No scope was extracted for doc/art-1");
    expect(missing.textContent).toContain("The approved export is refused until a scope cites this provision.");
    const block = host.querySelector('[aria-label="Source check and corrections"]')!;
    expect(block.textContent).toContain("The second reading could not be used for 1 part (Art. 4): its rules were checked only by the deterministic checks.");
  });

  it("says that a selection without the applicability provision carries no scope", () => {
    const part = { targetId: "doc/art-2", label: "Art. 2", status: "completed", response: null, ruleCount: 1, reason: null, quoteRepairs: 0, uncitedNormative: 0 };
    const host = render(<ExtractionStatusPanel generation={{ status: { complete: true, parts: [part], applicabilityNotSelected: ["doc/art-1"] } }} />);
    const note = host.querySelector('[aria-label="Applicability not selected"]')!;
    expect(note.textContent).toContain("Where the document applies was not extracted.");
    expect(note.textContent).toContain("doc/art-1");
    expect(note.textContent).toContain("The rules of this selection carry no scope");
    expect(host.querySelector('[aria-label="Missing scope"]')).toBeNull();
  });

  it("shows the notes the extraction left on a rule", () => {
    const noted = { ...R_WIDTH, review: { ...R_WIDTH.review, notes: ["Candidate r-a.1 restated this requirement and was folded into this rule."] } };
    const host = render(<Rule3View rule={item(noted)} />);
    expect(host.querySelector('[aria-label="Notes of the extraction"] li')?.textContent).toContain("r-a.1 restated this requirement");
    expect(render(<Rule3View rule={item(R_WIDTH)} />).querySelector('[aria-label="Notes of the extraction"]')).toBeNull();
  });

  it("says nothing when the extraction kept everything", () => {
    expect(render(<ExtractionStatusPanel generation={{ status: { complete: true, parts: [part] } }} />).textContent).toBe("");
  });

  it("keeps blocking errors visible, apart from warnings, information and successful repairs", () => {
    const repaired = { ...part, targetId: "doc/c-3", label: "3 Maße", response: "repaired", quoteRepairs: 2 };
    const followUp = { ...nothing, partsChecked: 1, grounded: 1, requested: 3, applied: 3, kinds: { technical: 3, changed: 0, added: 0 } };
    const host = render(<ExtractionStatusPanel generation={{ status: { complete: true, parts: [part, repaired], scopeMissing: ["doc/art-1"] }, followUp, uncitedNormative: [{ id: "doc/c-2/c-2_1", text: "Die Stufe muss breit sein." }] }}
                                               rejected={[{ id: "r-9", reasons: ["x"] }]} setIssues={["/entities: bad"]} />);
    const chips = [...host.querySelectorAll(".xd-chip")].map((c) => [c.className.replace("xd-chip ", ""), c.textContent]);
    expect(chips).toEqual([["block", "1 provision without scope"], ["block", "1 rule-set problem"], ["review", "1 excluded candidate"], ["review", "1 uncited passage"],
                           ["ok", "3 technical repairs"], ["ok", "quotation marks repaired in 1 part"]]);
    // blocking: outside the collapsible details, so visible while the diagnostics are collapsed
    expect(host.querySelector(".xd-more")!.querySelector('[aria-label="Missing scope"]')).toBeNull();
    expect(host.querySelector('[aria-label="Missing scope"]')).not.toBeNull();
    expect(host.querySelector('[aria-label="Problems of the rule set"]')!.hasAttribute("open")).toBe(true);
    expect(host.querySelector(".xd-more")!.hasAttribute("open")).toBe(false);
    // successful repairs are never in a warning group
    expect(host.querySelector('[aria-label="Source check and corrections"]')!.className).toContain("ok");
    expect(host.querySelector('[aria-label="Repaired quotation marks"]')!.className).toContain("ok");
    expect(host.querySelector('[aria-label="Rejected candidate rules"]')!.className).toContain("review");
    expect(host.querySelector(".xd-more")!.textContent).not.toContain("The approved export is refused");
  });
});
