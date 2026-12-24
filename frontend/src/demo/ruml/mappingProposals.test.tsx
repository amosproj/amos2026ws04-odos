// @vitest-environment jsdom
// The mapping-proposal workflow on the RUML panel, against a fake backend that records every request: proposals are
// shown with their status and evidence, nothing is confirmed unless the user confirms it, missing data is listed, the
// reviewed mapping is exported or handed to the RUML run (with the inferred schema), and a mapping with errors is not.
import { act } from "react";
import { createRoot, type Root } from "react-dom/client";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { clearDrafts, readDraft } from "../drafts";
import { MappingProposals, type ProposalWork } from "./MappingProposals";
import type { Candidate, Generated, Reviewed } from "./twinMappingApi";

(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

const json = (body: unknown, code = 200) => new Response(JSON.stringify(body), { status: code, headers: { "content-type": "application/json" } });
const cand = (id: string, path: string[], evidence: number, extra = {}): Candidate => ({
  id, kind: "direct" as const, value: { path }, objectIds: [`Leitung.${path[0]}`], score: evidence, evidence,
  features: { lexical: 0, semantic: evidence }, gates: { path: `ok: ${path.join(" → ")}`, type: "ok: number" },
  instances: { filled: 3, of: 3, examples: [2.5] }, ...extra });

const GENERATED: Generated = {
  mapping: { mappingFormat: "odos-twin-mapping", id: "generated-1", entities: {}, facts: {}, unmapped: {} },
  proposal: {
    format: "odos-mapping-proposal", mappingId: "generated-1", generator: "odos-twin-mapping-generator/0.1",
    coverage: { facts: 3, proposed: 1, ambiguous: 0, unresolved: 1, not_in_twin: 1, not_recorded: 0, entity_unresolved: 0 },
    entities: {
      cable: { status: "proposed", classes: ["Leitung"], score: 0.6, features: {}, note: null,
               alternatives: [{ classes: ["Leitung"], via: "Leitung", score: 0.6, features: {directFactSupport: 0.8, reachableFactSupport: 0.9} }, { classes: ["Stromkreis"], via: "Stromkreis", score: 0.3, features: {directFactSupport: 0, reachableFactSupport: 0.6} }] },
      circuit: { status: "unresolved", classes: [], score: 0.33, features: {}, note: "no twin class has enough evidence",
                 alternatives: [{ classes: ["Stromkreis"], via: "Stromkreis", score: 0.33, features: {} }] },
    },
    facts: {
      "cable.cross_section": { status: "proposed", reason: "one candidate leads", classes: ["Leitung"], chosen: "c-1", nearMisses: [],
                               candidates: [cand("c-1", ["querschnitt_mm2"], 0.8), cand("c-2", ["laenge_m"], 0.2)] },
      "cable.length": { status: "unresolved", reason: "not enough evidence", classes: ["Leitung"], chosen: null, nearMisses: [],
                        candidates: [cand("c-3", ["laenge_m"], 0.4)] },
      "cable.colour": { status: "not_in_twin", reason: "no property of a compatible type", classes: ["Leitung"], chosen: null, nearMisses: [], candidates: [] },
    },
    demand: { entities: { cable: { label: "cable" }, circuit: { label: "final circuit" } },
              facts: { "cable.cross_section": { entity: "cable", label: "cross section", type: "quantity", unit: "mm2", rules: ["r1"] },
                       "cable.length": { entity: "cable", label: "length", type: "quantity", unit: "m", rules: ["r1"] },
                       "cable.colour": { entity: "cable", label: "colour", type: "text", rules: ["r2"] } } },
    schemaDocuments: [{ "@type": "Class", "@id": "Leitung" }],
    configuration: { semanticModel: null, semanticNote: null }, inputs: { schemaInferred: true }, timing: { totalSeconds: 0.1 },
  },
};

let calls: { url: string; init?: RequestInit }[];
let review: Reviewed;
let container: HTMLDivElement;
let root: Root;

beforeEach(() => {
  calls = [];
  review = { mapping: { mappingFormat: "odos-twin-mapping", id: "generated-1", reviews: { "review-2026-12-11-1": {} } }, applied: 2, issues: [],
             coverage: { entitiesConfirmed: 1, factsConfirmed: 1, factsReadable: 1, factsNeeded: 3 } };
  vi.stubGlobal("fetch", vi.fn(async (url: string, init?: RequestInit) => {
    calls.push({ url, init });
    if (url.endsWith("/status")) return json({ generator: "g", semantic: { state: "off", reason: "no model configured", model: null } });
    if (url.endsWith("/proposals")) return json(GENERATED);
    if (url.endsWith("/review")) return json(review);
    return json({ detail: "unexpected" }, 500);
  }));
  container = document.createElement("div");
  document.body.appendChild(container);
  root = createRoot(container);
});
afterEach(() => { act(() => root.unmount()); container.remove(); vi.unstubAllGlobals(); });

const twin = new File(["[]"], "twin.json", { type: "application/json" });
const rules = { file: new File(["{}"], "rules.json", { type: "application/json" }) };
const button = (text: string) => [...container.querySelectorAll("button")].find((b) => b.textContent?.trim().startsWith(text)) as HTMLButtonElement;
const flush = () => act(async () => { await new Promise((r) => setTimeout(r, 0)); });

async function setup(onUse = vi.fn(), schema: File | null = null) {
  await act(async () => { root.render(<MappingProposals rules={rules} twinFile={twin} schemaFile={schema} onUse={onUse} />); });
  await flush();
  await act(async () => { button("Generate mapping proposals").click(); });
  await flush();
  return onUse;
}

describe("mapping proposals", () => {
  it("shows diagnostics for additional entity candidates without confirming them", async () => {
    const cable = GENERATED.proposal.entities.cable;
    const original = cable.moreAlternatives;

    cable.moreAlternatives = [
      {
        classes: ["ReserveClass"],
        via: "ReserveClass",
        score: 0.2,
        features: {
          directFactSupport: 0.25,
          reachableFactSupport: 0.75,
        },
      },
    ];

    try {
      await setup();

      const picker = container.querySelector(
        'select[aria-label="Classes for cable"]'
      ) as HTMLSelectElement;

      const row = picker.closest("tr")!;

      await act(async () => {
        picker.value = "ReserveClass";
        picker.dispatchEvent(new Event("change", { bubbles: true }));
      });

      expect(row.textContent).toContain("Direct fact support: 0.25");
      expect(row.textContent).toContain("Reachable fact support: 0.75");

      const confirm = [...row.querySelectorAll("button")].find(
        (button) => button.textContent?.trim() === "Confirm"
      );

      expect(confirm?.getAttribute("aria-pressed")).toBe("false");
    } finally {
      cable.moreAlternatives = original;
    }
  });

  it("does not show misleading 0% support when an entity has no own facts", async () => {
    await setup();

    const picker = container.querySelector(
      'select[aria-label="Classes for circuit"]'
    ) as HTMLSelectElement;

    expect(picker).not.toBeNull();

    // Select a candidate with no fact-support diagnostics.
    await act(async () => {
      picker.value = "Stromkreis";
      picker.dispatchEvent(new Event("change", { bubbles: true }));
    });

    const row = picker.closest("tr");
    expect(row).not.toBeNull();

    // No own facts means support is unavailable, not zero.
    expect(row!.textContent).not.toContain("Direct fact support:");
    expect(row!.textContent).not.toContain("Reachable fact support:");

    // Selecting the class must not automatically confirm it.
    const confirm = [...row!.querySelectorAll("button")].find(
      (button) => button.textContent?.trim() === "Confirm"
    );

    expect(confirm).toBeDefined();
    expect(confirm?.getAttribute("aria-pressed")).toBe("false");
  });

  it("explains weighted fact-support scores without treating them as coverage percentages", async () => {
    await setup();

    const picker = container.querySelector(
      'select[aria-label="Classes for cable"]'
    ) as HTMLSelectElement;

    expect(picker).not.toBeNull();

    const row = picker.closest("tr")!;
    expect(row.textContent).toContain("Direct fact support: 0.80");
    expect(row.textContent).toContain("Reachable fact support: 0.90");

    // Weighted support scores must never be shown as coverage percentages.
    expect(row.textContent).not.toContain("80%");
    expect(row.textContent).not.toContain("90%");

    // The confirmation message must not be embedded in the score display.
    expect(row.textContent).not.toContain("Reviewer confirmation required");

    // Switch to the alternative candidate.
    await act(async () => {
      picker.value = "Stromkreis";
      picker.dispatchEvent(new Event("change", { bubbles: true }));
    });

    expect(row.textContent).toContain("Direct fact support: 0.00");
    expect(row.textContent).toContain("Reachable fact support: 0.60");
    expect(row.textContent).not.toContain("0%");

    // Selection alone must not confirm the mapping.
    const confirm = [...row.querySelectorAll("button")].find(
      (button) => button.textContent?.trim() === "Confirm"
    );

    expect(confirm).toBeDefined();
    expect(confirm?.getAttribute("aria-pressed")).toBe("false");
  });

  it("generates proposals and shows status, evidence and missing data", async () => {
    await setup();
    const post = calls.find((c) => c.url.endsWith("/proposals"))!;
    const body = post.init!.body as FormData;
    expect(body.get("twin")).toBeInstanceOf(File);
    expect(body.get("rules")).toBeInstanceOf(File);
    expect(body.get("entityClasses")).toBeNull();
    const text = container.textContent!;
    expect(text).toContain("3 facts needed");
    expect(text).toContain("Missing data (1)");
    expect(text).toContain("cable.colour");
    expect(text).toContain("no candidate passes the type, unit and path checks");
    expect(container.querySelector("details.tm-evidence")).not.toBeNull();
    expect(text).toContain("Semantic matching: off");
  });

  it("shows the score the candidates are ordered by, not the text match it is partly made of", async () => {
    const facts = structuredClone(GENERATED.proposal.facts);
    for (const fact of Object.values(facts)) for (const c of fact.candidates) Object.assign(c, { score: 0.31, evidence: 0.87 });
    vi.stubGlobal("fetch", vi.fn(async (url: string) => (url.endsWith("/status") ? json({ generator: "g", semantic: { state: "off", reason: "no model configured", model: null } })
      : json({ ...GENERATED, proposal: { ...GENERATED.proposal, facts } }))));
    await setup();
    expect(container.textContent).toContain("ranking score 0.31");
    expect(container.textContent).toContain("text match 0.87");
    expect(container.textContent).not.toContain("ranking score 0.87");
  });

  it("confirms nothing on its own and sends only the user's decisions", async () => {
    const onUse = await setup();
    expect(button("Apply").disabled).toBe(true);
    const row = [...container.querySelectorAll("tr")].find((r) => r.textContent?.includes("cable.cross_section"))!;
    await act(async () => { ([...row.querySelectorAll("button")].find((b) => b.textContent === "Confirm") as HTMLButtonElement).click(); });
    const missingRow = [...container.querySelectorAll("tr")].find((r) => r.textContent?.includes("cable.colour"))!;
    await act(async () => { ([...missingRow.querySelectorAll("button")].find((b) => b.textContent === "Data missing") as HTMLButtonElement).click(); });
    const input = container.querySelector("input[aria-label='Reviewer name']") as HTMLInputElement;
    expect(button("Apply").disabled).toBe(true);  // decisions, but no reviewer yet: the page says what is missing
    expect(container.textContent).toContain("Enter your name to apply");
    await act(async () => {
      Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, "value")!.set!.call(input, "Test Reviewer");
      input.dispatchEvent(new Event("input", { bubbles: true }));
    });
    expect(container.textContent).not.toContain("Enter your name to apply");
    await act(async () => { button("Apply").click(); });
    await flush();
    const sent = JSON.parse(calls.find((c) => c.url.endsWith("/review"))!.init!.body as string);
    expect(sent.reviewer).toBe("Test Reviewer");
    expect(sent.decisions).toEqual([
      { kind: "fact", name: "cable.cross_section", decision: "confirm" },
      { kind: "fact", name: "cable.colour", decision: "missing" },
    ]);
    expect(container.textContent).toContain("1 of 3 needed facts can be read");
    await act(async () => { button("Use for RUML validation").click(); });
    expect(onUse).toHaveBeenCalledTimes(1);
    const [mapping, schema] = onUse.mock.calls[0] as [File, File | null];
    expect(JSON.parse(await mapping.text())).toEqual(review.mapping);
    expect(JSON.parse(await schema!.text())).toEqual(GENERATED.proposal.schemaDocuments);
  });

  it("picking a candidate needs a confirmation, and another candidate than the proposal is a correction", async () => {
    await setup();
    const select = container.querySelector("select[aria-label='Candidate for cable.length']") as HTMLSelectElement;
    await act(async () => { select.value = "c-3"; select.dispatchEvent(new Event("change", { bubbles: true })); });
    const row = [...container.querySelectorAll("tr")].find((r) => r.textContent?.includes("cable.length"))!;
    expect(row.className).not.toContain("tm-confirmed"); // picking is not confirming
    await act(async () => { ([...row.querySelectorAll("button")].find((b) => b.textContent === "Confirm") as HTMLButtonElement).click(); });
    expect(row.className).toContain("tm-confirmed");
    // picking the proposal's other candidate on a proposed row withdraws its confirmation
    const proposed = [...container.querySelectorAll("tr")].find((r) => r.textContent?.includes("cable.cross_section"))!;
    await act(async () => { ([...proposed.querySelectorAll("button")].find((b) => b.textContent === "Confirm") as HTMLButtonElement).click(); });
    expect(proposed.className).toContain("tm-confirmed");
    const other = container.querySelector("select[aria-label='Candidate for cable.cross_section']") as HTMLSelectElement;
    await act(async () => { other.value = "c-2"; other.dispatchEvent(new Event("change", { bubbles: true })); });
    expect(proposed.className).not.toContain("tm-confirmed");
    await act(async () => { ([...proposed.querySelectorAll("button")].find((b) => b.textContent === "Confirm") as HTMLButtonElement).click(); });
    const input = container.querySelector("input[aria-label='Reviewer name']") as HTMLInputElement;
    await act(async () => {
      Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, "value")!.set!.call(input, "R");
      input.dispatchEvent(new Event("input", { bubbles: true }));
    });
    await act(async () => { button("Apply").click(); });
    await flush();
    expect(JSON.parse(calls.find((c) => c.url.endsWith("/review"))!.init!.body as string).decisions).toEqual([
      { kind: "fact", name: "cable.length", decision: "choose", candidate: "c-3" },
      { kind: "fact", name: "cable.cross_section", decision: "choose", candidate: "c-2" },
    ]);
  });

  it("regenerates fact proposals on the confirmed entity classes", async () => {
    await setup();
    const select = container.querySelector("select[aria-label='Classes for circuit']") as HTMLSelectElement;
    await act(async () => { select.value = "Stromkreis"; select.dispatchEvent(new Event("change", { bubbles: true })); });
    const row = [...container.querySelectorAll("tr")].find((r) => r.textContent?.includes("final circuit"))!;
    await act(async () => { ([...row.querySelectorAll("button")].find((b) => b.textContent === "Confirm") as HTMLButtonElement).click(); });
    await act(async () => { button("Propose facts for the confirmed classes").click(); });
    await flush();
    const posts = calls.filter((c) => c.url.endsWith("/proposals"));
    expect(JSON.parse((posts[1].init!.body as FormData).get("entityClasses") as string)).toEqual({ circuit: ["Stromkreis"] });
  });

  it("does not hand over a mapping with errors, and keeps the user's own schema", async () => {
    review.issues = [{ severity: "error", where: "fact cable.length", message: "path from Leitung: no property" }];
    const onUse = await setup(vi.fn(), new File(["[]"], "my-schema.json"));
    const row = [...container.querySelectorAll("tr")].find((r) => r.textContent?.includes("cable.cross_section"))!;
    await act(async () => { ([...row.querySelectorAll("button")].find((b) => b.textContent === "Confirm") as HTMLButtonElement).click(); });
    const input = container.querySelector("input[aria-label='Reviewer name']") as HTMLInputElement;
    await act(async () => {
      Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, "value")!.set!.call(input, "R");
      input.dispatchEvent(new Event("input", { bubbles: true }));
    });
    await act(async () => { button("Apply").click(); });
    await flush();
    expect(container.textContent).toContain("path from Leitung: no property");
    expect(button("Use for RUML validation").disabled).toBe(true);
    expect(onUse).not.toHaveBeenCalled();
    expect((calls.find((c) => c.url.endsWith("/proposals"))!.init!.body as FormData).get("twinSchema")).toBeInstanceOf(File);
  });

  it("reports a refused request with the backend's reasons", async () => {
    vi.stubGlobal("fetch", vi.fn(async (url: string) => url.endsWith("/status")
      ? json({ generator: "g", semantic: { state: "off", reason: "x", model: null } })
      : json({ detail: "The digital twin cannot be used: not a list.", code: "invalid_twin", issues: [] }, 422)));
    await setup();
    expect(container.querySelector("[role=alert]")?.textContent).toContain("The digital twin cannot be used");
  });

  it("explains a blocked approved export with the blocking rules instead of a bare HTTP status", async () => {
    vi.stubGlobal("fetch", vi.fn(async (url: string) => url.endsWith("/status")
      ? json({ generator: "g", semantic: { state: "off", reason: "x", model: null } })
      : json({ detail: "The approved rules of this document cannot be exported yet.", code: "approved_export_blocked",
               issues: [{ severity: "error", where: "r-7", message: "a scope is undecided" }] }, 422)));
    await setup();
    const alert = container.querySelector("[role=alert]")!.textContent!;
    expect(alert).toContain("cannot be exported yet");
    expect(alert).toContain("approved_export_blocked");
    expect(alert).toContain("r-7");
    expect(alert).not.toContain("HTTP");
  });

  it("finds a candidate beyond the ranked ones by search and sends it as a choice", async () => {
    GENERATED.proposal.facts["cable.length"].moreCandidates = [
      cand("m-1", ["mantel", "dicke_m"], 0.1), cand("m-2", ["verlegeart"], 0.05), cand("m-3", ["schutz", "laenge_m"], 0.2),
      cand("m-4", ["a"], 0), cand("m-5", ["b"], 0), cand("m-6", ["c"], 0)];
    try {
      await setup();
      const search = container.querySelector("input[aria-label='Search candidates for cable.length']") as HTMLInputElement;
      await act(async () => {
        Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, "value")!.set!.call(search, "schutz");
        search.dispatchEvent(new Event("input", { bubbles: true }));
      });
      const select = container.querySelector("select[aria-label='Candidate for cable.length']") as HTMLSelectElement;
      const further = [...select.querySelectorAll("optgroup")][1];
      expect([...further.querySelectorAll("option")].map((o) => o.value)).toEqual(["m-3"]);
      await act(async () => { select.value = "m-3"; select.dispatchEvent(new Event("change", { bubbles: true })); });
      const row = [...container.querySelectorAll("tr")].find((r) => r.textContent?.includes("cable.length"))!;
      await act(async () => { ([...row.querySelectorAll("button")].find((b) => b.textContent === "Confirm") as HTMLButtonElement).click(); });
      const input = container.querySelector("input[aria-label='Reviewer name']") as HTMLInputElement;
      await act(async () => {
        Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, "value")!.set!.call(input, "R");
        input.dispatchEvent(new Event("input", { bubbles: true }));
      });
      await act(async () => { button("Apply").click(); });
      await flush();
      expect(JSON.parse(calls.find((c) => c.url.endsWith("/review"))!.init!.body as string).decisions)
        .toEqual([{ kind: "fact", name: "cable.length", decision: "choose", candidate: "m-3" }]);
    } finally { delete GENERATED.proposal.facts["cable.length"].moreCandidates; }
  });

  it("searches every twin class and maps an entity to several of them", async () => {
    const docs = GENERATED.proposal.schemaDocuments;
    GENERATED.proposal.schemaDocuments = [{ "@type": "Class", "@id": "Leitung" }, { "@type": "Class", "@id": "Stromkreis" },
      { "@type": "Class", "@id": "Endstromkreis" }, { "@type": "Class", "@id": "Verteiler" }];
    try {
      await setup();
      const search = container.querySelector("input[aria-label='Search classes for circuit']") as HTMLInputElement;
      await act(async () => {
        Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, "value")!.set!.call(search, "kreis");
        search.dispatchEvent(new Event("input", { bubbles: true }));
      });
      const boxes = () => [...search.closest("details")!.querySelectorAll("input[type=checkbox]")] as HTMLInputElement[];
      expect(boxes().map((b) => b.closest("li")!.textContent)).toEqual(["Endstromkreis", "Stromkreis"]);
      for (const i of [0, 1]) await act(async () => { boxes()[i].click(); });
      const row = [...container.querySelectorAll("tr")].find((r) => r.textContent?.includes("final circuit"))!;
      await act(async () => { ([...row.querySelectorAll("button")].find((b) => b.textContent === "Confirm") as HTMLButtonElement).click(); });
      await act(async () => { button("Propose facts for the confirmed classes").click(); });
      await flush();
      const post = calls.filter((c) => c.url.endsWith("/proposals"))[1].init!.body as FormData;
      expect(JSON.parse(post.get("entityClasses") as string)).toEqual({ circuit: ["Endstromkreis", "Stromkreis"] });
      expect(post.get("sharedClasses")).toBeNull();
    } finally { GENERATED.proposal.schemaDocuments = docs; }
  });

  it("asks before the same class is used for two entities and records the declared share", async () => {
    await setup();
    const select = container.querySelector("select[aria-label='Classes for circuit']") as HTMLSelectElement;
    await act(async () => { select.value = "Stromkreis"; select.dispatchEvent(new Event("change", { bubbles: true })); });
    const cable = container.querySelector("select[aria-label='Classes for cable']") as HTMLSelectElement;
    await act(async () => { cable.value = "Stromkreis"; cable.dispatchEvent(new Event("change", { bubbles: true })); });
    for (const label of ["final circuit", "cable"]) {
      const row = [...container.querySelectorAll("tr")].find((r) => r.querySelector("small")?.textContent === label)!;
      await act(async () => { ([...row.querySelectorAll("button")].find((b) => b.textContent === "Confirm") as HTMLButtonElement).click(); });
    }
    expect(container.textContent).toContain("Stromkreis is chosen for cable and circuit");
    expect(button("Propose facts for the confirmed classes").disabled).toBe(true);
    const share = [...container.querySelectorAll("input[type=checkbox]")].find((b) => b.closest("label")?.textContent?.includes("realise both")) as HTMLInputElement;
    await act(async () => { share.click(); });
    await act(async () => { button("Propose facts for the confirmed classes").click(); });
    await flush();
    const post = calls.filter((c) => c.url.endsWith("/proposals"))[1].init!.body as FormData;
    expect(post.get("sharedClasses")).toBe("true");
    const input = container.querySelector("input[aria-label='Reviewer name']") as HTMLInputElement;
    await act(async () => {
      Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, "value")!.set!.call(input, "R");
      input.dispatchEvent(new Event("input", { bubbles: true }));
    });
    await act(async () => { button("Apply").click(); });
    await flush();
    const decisions = JSON.parse(calls.find((c) => c.url.endsWith("/review"))!.init!.body as string).decisions;
    expect(decisions).toEqual(expect.arrayContaining([
      { kind: "entity", name: "circuit", decision: "correct", classes: ["Stromkreis"], sharedWith: ["cable"] },
      { kind: "entity", name: "cable", decision: "correct", classes: ["Stromkreis"], sharedWith: ["circuit"] }]));
  });

  it("confirms the undecided missing data in one step, still one decision per fact", async () => {
    await setup();
    await act(async () => { button("Confirm the 1 undecided as missing").click(); });
    const row = [...container.querySelectorAll("tr")].find((r) => r.textContent?.includes("cable.colour"))!;
    expect(row.className).toContain("tm-missing");
    expect(button("Confirm the")).toBeUndefined();
  });
});

describe("review progress and readings in words", () => {
  const progress = () => container.querySelector("p.tm-progress")!.textContent!;
  const click = async (fact: string, label: string) => {
    const row = [...container.querySelectorAll("tr")].find((r) => r.textContent?.includes(fact))!;
    await act(async () => { ([...row.querySelectorAll("button")].find((b) => b.textContent === label) as HTMLButtonElement).click(); });
  };

  it("counts the user's decisions as they are made, while the generator's line stays as generated", async () => {
    await setup();
    const generated = container.querySelector("p.tm-summary:not(.tm-progress)")!.textContent!;
    expect(generated).toContain("3 facts needed by the rules");
    expect(progress()).toContain("0 fact readings confirmed, 0 marked as missing data, 0 rejected, 3 undecided");
    await click("cable.cross_section", "Confirm");
    await click("cable.colour", "Data missing");
    expect(progress()).toContain("1 fact reading confirmed, 1 marked as missing data, 0 rejected, 1 undecided");
    expect(container.querySelector("p.tm-summary:not(.tm-progress)")!.textContent).toBe(generated);  // never restated
  });

  it("shows the applied review instead of the pending decisions once it is applied", async () => {
    review = { ...review, coverage: { entitiesConfirmed: 1, factsConfirmed: 1, factsReadable: 1, factsNeeded: 3, factsUnmapped: 1 } };
    await setup();
    await click("cable.cross_section", "Confirm");
    await click("cable.colour", "Data missing");
    const input = container.querySelector("input[aria-label='Reviewer name']") as HTMLInputElement;
    await act(async () => {
      Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, "value")!.set!.call(input, "Test Reviewer");
      input.dispatchEvent(new Event("input", { bubbles: true }));
    });
    await act(async () => { button("Apply").click(); });
    await flush();
    expect(progress()).toBe("Applied review: 1 of 3 needed facts can be read, 1 confirmed as missing data, 1 still open.");
  });

  it("tells a per-item total, a total over all lists and a single item apart in words, and names what a value table reads as true", async () => {
    const nested = cand("c-n", ["routes"], 0.3, { kind: "derived", value: { path: ["routes"], derive: "min", unit: "m",
      item: { path: ["segments"], derive: "sum", item: ["segment_length_m"] } } });
    const flatSum = cand("c-s", ["routes[]", "segments"], 0.3, { kind: "derived", value: { path: ["routes[]", "segments"], derive: "sum", item: ["segment_length_m"], unit: "m" } });
    const flatMin = cand("c-m", ["routes[]", "segments"], 0.3, { kind: "derived", value: { path: ["routes[]", "segments"], derive: "min", item: ["segment_length_m"], unit: "m" } });
    const table = cand("c-t", ["exit_kind"], 0.3, { value: { path: ["exit_kind"], values: { direct: true, via_hall: false } } });
    const negated = cand("c-o", ["window_count"], 0.3, { kind: "derived", value: { path: ["window_count"], derive: "positive", values: { true: false, false: true } } });
    const before = GENERATED.proposal.facts["cable.length"];
    GENERATED.proposal.facts["cable.length"] = { ...before, candidates: [nested, flatSum, flatMin, table, negated] };
    try {
      await setup();
      const row = [...container.querySelectorAll("tr")].find((r) => r.textContent?.includes("cable.length"))!;
      const options = [...row.querySelectorAll("option")].map((o) => o.textContent!);
      expect(options.some((o) => o.startsWith("routes [m] (smallest per-item value; per item: total segment_length_m of its segments)"))).toBe(true);
      expect(options.some((o) => o.startsWith("routes (each) → segments [m] (total segment_length_m, all lists added together)"))).toBe(true);
      expect(options.some((o) => o.startsWith("routes (each) → segments [m] (smallest segment_length_m, one single item of all lists)"))).toBe(true);
      expect(options.some((o) => o.startsWith("exit_kind (true when direct)"))).toBe(true);
      expect(options.some((o) => o.startsWith("window_count (more than zero) (the opposite: true when this is not so)"))).toBe(true);
    } finally {
      GENERATED.proposal.facts["cable.length"] = before;
    }
  });
});

describe("mapping proposals on the RUML panel", () => {
  it("offers proposals next to the manual upload and checks the reviewed mapping with the inferred schema", async () => {
    const { RumlValidationPanel, newRumlChoice } = await import("./RumlValidationPanel");
    const base = fetch as unknown as (url: string, init?: RequestInit) => Promise<Response>;
    vi.stubGlobal("fetch", vi.fn(async (url: string, init?: RequestInit) => {
      if (url === "/api/ruml/status") { calls.push({ url, init }); return json({ experimental: true, engine: { state: "disabled", reason: null, provenance: null }, converterVersion: "c" }); }
      if (url === "/api/ruml/check") { calls.push({ url, init }); return json({ detail: "stop here" }, 422); }
      return base(url, init);
    }));
    const choice = newRumlChoice();
    await act(async () => { root.render(<RumlValidationPanel document={{ id: "job-1", name: "Gesetz.pdf" }} rules={rules} twinFile={twin} choice={choice} />); });
    await flush();
    expect(button("Choose mapping")).toBeTruthy(); // the manual upload stays
    expect(container.querySelector("[aria-label='Mapping proposals']")).not.toBeNull();
    expect(calls.some((c) => c.url === "/api/ruml/check")).toBe(false); // nothing to check without a mapping
    await act(async () => { button("Generate mapping proposals").click(); });
    await flush();
    const row = [...container.querySelectorAll("tr")].find((r) => r.textContent?.includes("cable.cross_section"))!;
    await act(async () => { ([...row.querySelectorAll("button")].find((b) => b.textContent === "Confirm") as HTMLButtonElement).click(); });
    const input = container.querySelector("input[aria-label='Reviewer name']") as HTMLInputElement;
    await act(async () => {
      Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, "value")!.set!.call(input, "R");
      input.dispatchEvent(new Event("input", { bubbles: true }));
    });
    await act(async () => { button("Apply").click(); });
    await flush();
    await act(async () => { button("Use for RUML validation").click(); });
    await flush();
    const check = calls.find((c) => c.url === "/api/ruml/check")!;
    const body = check.init!.body as FormData;
    expect(JSON.parse(await (body.get("mapping") as File).text())).toEqual(review.mapping);
    expect(JSON.parse(await (body.get("twinSchema") as File).text())).toEqual(GENERATED.proposal.schemaDocuments);
    // the chosen mapping is shown; the proposals and their review stay one click away, folded
    const again = container.querySelector("details.ruml-proposals-again") as HTMLDetailsElement;
    expect(again.open).toBe(false);
    expect(again.querySelector("[aria-label='Mapping proposals']")).not.toBeNull();
    expect(container.textContent).toContain("generated-1.reviewed.mapping.json");
  });

  it("exports the reviewed mapping as JSON", async () => {
    await setup();
    const row = [...container.querySelectorAll("tr")].find((r) => r.textContent?.includes("cable.cross_section"))!;
    await act(async () => { ([...row.querySelectorAll("button")].find((b) => b.textContent === "Confirm") as HTMLButtonElement).click(); });
    const input = container.querySelector("input[aria-label='Reviewer name']") as HTMLInputElement;
    await act(async () => {
      Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, "value")!.set!.call(input, "R");
      input.dispatchEvent(new Event("input", { bubbles: true }));
    });
    await act(async () => { button("Apply").click(); });
    await flush();
    let exported: Blob | null = null;
    let name = "";
    const saved = { create: URL.createObjectURL, revoke: URL.revokeObjectURL };
    URL.createObjectURL = (b: Blob) => { exported = b; return "blob:x"; };
    URL.revokeObjectURL = () => {};
    const click = vi.spyOn(HTMLAnchorElement.prototype, "click").mockImplementation(function (this: HTMLAnchorElement) { name = this.download; });
    await act(async () => { button("Export mapping").click(); });
    expect(name).toBe("generated-1.reviewed.mapping.json");
    expect(JSON.parse(await exported!.text())).toEqual(review.mapping);
    click.mockRestore();
    URL.createObjectURL = saved.create; URL.revokeObjectURL = saved.revoke;
  });
});

describe("language-model assistant", () => {
  const ASSISTED: Generated = structuredClone(GENERATED);
  const composed = cand("c-9", ["laenge_cm"], 0, { source: "assistant", note: "suggested by the language-model assistant" });
  ASSISTED.proposal.facts["cable.length"] = {
    ...ASSISTED.proposal.facts["cable.length"], candidates: [cand("c-3", ["laenge_m"], 0.4), composed],
    assistant: { answer: "compose", state: "answered", suggestion: "c-9", reason: "Länge is the length", operation: "valueTable" },
  };
  ASSISTED.proposal.facts["cable.colour"] = {
    ...ASSISTED.proposal.facts["cable.colour"], assistant: { answer: "missing", state: "answered", reason: "no colour is recorded" },
  };
  ASSISTED.proposal.assistant = {
    model: "eu.anthropic.claude-sonnet-4-6", sends: true, mode: "model", settings: { maxUsd: 0.5 },
    pricesUsdPerMillionTokens: { input: 3.3, output: 16.5 },
    usage: { requests: 1, cacheHits: 0, inputTokens: 2000, outputTokens: 300, usd: 0.01155, estimatedInputTokens: 2400,
             estimatedOutputTokens: 380, estimatedUsd: 0.0142, stopped: null },
    facts: { open: 2, answered: 2, suggested: 1, invalid: 0, missing: 1, unsure: 0, notAsked: 0 }, requests: [{}],
  };

  const stub = (available: boolean, body: Generated) => vi.stubGlobal("fetch", vi.fn(async (url: string, init?: RequestInit) => {
    calls.push({ url, init });
    if (url.endsWith("/status")) return json({ generator: "g", semantic: { state: "off", reason: "x", model: null },
                                               assistant: { state: available ? "available" : "off", reason: "disabled by default" } });
    if (url.endsWith("/proposals")) return json(body);
    return json({ detail: "unexpected" }, 500);
  }));

  it("is off by default and cannot be switched on unless the server enables it", async () => {
    stub(false, GENERATED);
    await setup();
    const select = container.querySelector("select[aria-label='Language-model assistant']") as HTMLSelectElement;
    expect(select.value).toBe("off");
    expect((select.querySelector("option[value='on']") as HTMLOptionElement).disabled).toBe(true);
    expect((calls.find((c) => c.url.endsWith("/proposals"))!.init!.body as FormData).get("assistant")).toBeNull();
  });

  it("shows advice and a checked suggestion that is selected, never confirmed, on request", async () => {
    stub(true, ASSISTED);
    await act(async () => { root.render(<MappingProposals rules={rules} twinFile={twin} schemaFile={null} onUse={vi.fn()} />); });
    await flush();
    const select = container.querySelector("select[aria-label='Language-model assistant']") as HTMLSelectElement;
    await act(async () => { select.value = "on"; select.dispatchEvent(new Event("change", { bubbles: true })); });
    expect(container.textContent).toContain("never the twin's objects");
    await act(async () => { button("Generate mapping proposals").click(); });
    await flush();
    expect((calls.find((c) => c.url.endsWith("/proposals"))!.init!.body as FormData).get("assistant")).toBe("on");
    const text = container.textContent!;
    expect(text).toContain("1 suggestion passed the checks");
    expect(text).toContain("suggests the twin may not record this. This is advice, not a finding: only you can confirm missing data.");
    const row = [...container.querySelectorAll("tr")].find((r) => r.textContent?.includes("cable.length"))!;
    expect(row.querySelector("optgroup[label='Composed by the assistant (checked)']")).not.toBeNull();
    const pick = row.querySelector("select[aria-label='Candidate for cable.length']") as HTMLSelectElement;
    expect(pick.value).toBe("");  // nothing preselected
    await act(async () => { ([...row.querySelectorAll("button")].find((b) => b.textContent === "Select it") as HTMLButtonElement).click(); });
    expect(pick.value).toBe("c-9");
    expect(row.className).not.toContain("tm-confirmed");  // selecting is not confirming
  });

  it("reports a dry run as an estimate with nothing sent", async () => {
    const dry: Generated = structuredClone(GENERATED);
    dry.proposal.assistant = { ...ASSISTED.proposal.assistant!, sends: false, mode: "dry-run",
                               usage: { ...ASSISTED.proposal.assistant!.usage, requests: 0, usd: 0 } };
    stub(false, dry);
    await setup();
    expect(container.textContent).toContain("Nothing was sent");
    expect(container.textContent).toContain("an estimated $0.01");
  });
});

describe("a document with an ontology", () => {
  const ONTOLOGY = { id: "o", title: "Fictional school", version: "1", format: "terminusdb", filename: "school.json", sha256: "5".repeat(64),
    termCount: 30, termKinds: {}, warnings: [] };
  const anchored: Generated = { ...GENERATED, proposal: { ...GENERATED.proposal,
    entities: { ...GENERATED.proposal.entities, cable: { ...GENERATED.proposal.entities.cable, note: "preselected from a reviewed ontology mapping",
      anchor: { state: "confirmed", reuse: "equivalent", relation: "skos:exactMatch", termId: "https://example.invalid/schema#Leitung", coverage: "full",
        definitionId: "def-1", citation: "§ 2 (1)", review: { reviewer: "Reviewer A", decidedAt: "2026-12-11T10:00:00Z" } } } },
    configuration: { ...GENERATED.proposal.configuration, anchors: { source: "document" } },
    inputs: { schemaInferred: false, schemaSource: "document-ontology" } } };
  const jobRules = { jobId: "j1", ruleSet: "approved" as const, acknowledge: null };

  async function render(ontology = ONTOLOGY, schema: File | null = null, onUse = vi.fn()) {
    vi.stubGlobal("fetch", vi.fn(async (url: string, init?: RequestInit) => {
      calls.push({ url, init });
      if (url.endsWith("/status")) return json({ generator: "g", semantic: { state: "off", reason: "off", model: null } });
      if (url.endsWith("/proposals")) return json(anchored);
      if (url.endsWith("/review")) return json(review);
      return json({ detail: "unexpected" }, 500);
    }));
    await act(async () => { root.render(<MappingProposals rules={jobRules} twinFile={twin} schemaFile={schema} jobOntology={ontology} onUse={onUse} />); });
    await flush();
    return onUse;
  }

  it("uses the document's TerminusDB ontology as the twin schema without a second upload, and hands it on", async () => {
    const onUse = await render();
    expect(container.textContent).toContain("This document has an ontology (school.json)");
    await act(async () => { button("Generate mapping proposals").click(); });
    await flush();
    const body = calls.find((c) => c.url.endsWith("/proposals"))!.init!.body as FormData;
    expect(body.get("useJobOntology")).toBe("true");
    expect(body.get("twinSchema")).toBeNull();
    expect(container.textContent).toContain("The twin schema is the document's ontology.");
    // the anchor preselects and explains; it confirms nothing
    expect(container.textContent).toContain("ontology anchor skos:exactMatch Leitung · definition § 2 (1), reviewed by Reviewer A on 2026-12-11");
    expect(container.textContent).toContain("preselected, your confirmation is required");
    expect(button("Apply").disabled).toBe(true);
    const row = [...container.querySelectorAll("tr")].find((r) => r.querySelector("code")?.textContent === "cable")!;
    const confirm = [...row.querySelectorAll("button")].find((x) => x.textContent === "Confirm")!;
    await act(async () => { confirm.click(); });
    const input = container.querySelector<HTMLInputElement>('input[aria-label="Reviewer name"]')!;
    await act(async () => { Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, "value")!.set!.call(input, "R"); input.dispatchEvent(new Event("input", { bubbles: true })); });
    await act(async () => { button("Apply").click(); });
    await flush();
    const sent = JSON.parse(calls.find((c) => c.url.endsWith("/review"))!.init!.body as string);
    expect(sent.decisions).toEqual([{ kind: "entity", name: "cable", decision: "confirm" }]); // the user's own decision
    await act(async () => { button("Use for RUML validation").click(); });
    expect((onUse.mock.calls[0][1] as File).name).toBe("school.json");
  });

  it("keeps the decisions while the panel is not on screen, also without the ontology as the twin schema", async () => {
    await render(); // for the fake backend
    const kept: { current: ProposalWork | null } = { current: null };
    const show = async () => {
      await act(async () => { root.render(<MappingProposals key="kept" rules={jobRules} twinFile={twin} schemaFile={null} jobOntology={ONTOLOGY} kept={kept} draftKey="mapping:j1" onUse={vi.fn()} />); });
      await flush();
    };
    await show();
    const asSchema = () => [...container.querySelectorAll("label")].find((l) => l.textContent?.includes("Use it as the twin schema"))!.querySelector("input")!;
    await act(async () => { asSchema().click(); });
    await act(async () => { button("Generate mapping proposals").click(); });
    await flush();
    const row = () => [...container.querySelectorAll("tr")].find((r) => r.querySelector("code")?.textContent === "cable")!;
    await act(async () => { [...row().querySelectorAll("button")].find((x) => x.textContent === "Confirm")!.click(); });
    expect(readDraft("mapping:j1")).toBe(true);

    await act(async () => { root.render(<p>another step</p>); });
    await show();
    expect(asSchema().checked).toBe(false);
    expect(row()).toBeDefined();
    expect(Object.keys(kept.current!.decisions)).toHaveLength(1);
    expect(readDraft("mapping:j1")).toBe(true); // the browser still asks before the tab is closed
    clearDrafts();
  });

  it("an explicit schema file wins, and another ontology format cannot be the twin schema", async () => {
    await render(ONTOLOGY, new File(["[]"], "schema.json"));
    expect(container.textContent).toContain("The twin schema file chosen above is used instead.");
    await act(async () => { button("Generate mapping proposals").click(); });
    await flush();
    expect((calls.find((c) => c.url.endsWith("/proposals"))!.init!.body as FormData).get("useJobOntology")).toBeNull();
    act(() => root.unmount());
    root = createRoot(container);
    calls = [];
    await render({ ...ONTOLOGY, format: "turtle", filename: "school.ttl" });
    expect(container.textContent).toContain("It is not a TerminusDB schema (turtle)");
    await act(async () => { button("Generate mapping proposals").click(); });
    await flush();
    expect((calls.find((c) => c.url.endsWith("/proposals"))!.init!.body as FormData).get("useJobOntology")).toBeNull();
  });

  it("reopens a saved proposal with its latest review, and saves a new review with the document", async () => {
    const saved = { id: "p1", savedAt: "2026-12-15T10:00:00Z", current: false, reviews: ["r1"],
      changes: [{ what: "twin", text: "another digital twin was used since" }],
      summary: { coverage: null, entities: 1, facts: 3, step: "entities", twinName: "twin.json" } };
    const decisions = [{ kind: "fact", name: "cable.cross_section", decision: "confirm" }];
    vi.stubGlobal("fetch", vi.fn(async (url: string, init?: RequestInit) => {
      calls.push({ url, init });
      if (url.endsWith("/status")) return json({ generator: "g", semantic: { state: "off", reason: "no model configured", model: null } });
      if (url.endsWith("/validation-workspace/proposals/p1"))
        return json({ ...GENERATED, saved: { proposalId: "p1", savedAt: saved.savedAt, current: false, changes: saved.changes },
                      reviews: [{ id: "r1", savedAt: "2026-12-15T11:00:00Z", decisions, reviewer: "Reviewer A", date: "2026-12-15", reviewed: review }] });
      if (url.endsWith("/review")) return json({ ...review, saved: { reviewId: "r2" } });
      return json({ detail: "unexpected" }, 500);
    }));
    await act(async () => { root.render(<MappingProposals rules={{ jobId: "job-1", ruleSet: "approved" }} twinFile={twin} schemaFile={null} saved={[saved]} onUse={vi.fn()} />); });
    await flush();
    expect(container.textContent).toContain("Saved with this document (1)");
    expect(container.textContent).toContain("Changed: another digital twin was used since.");
    await act(async () => { button("Open").click(); });
    await flush();
    // exactly as generated, with the saved decisions, reviewer and reviewed mapping; marked as made from other inputs
    expect(container.textContent).toContain("with the review by Reviewer A (1 decisions)");
    expect(container.textContent).toContain("Generate again for the current inputs");
    expect(container.textContent).toContain("1 of 3 needed facts can be read");
    // the new review is signed by the person who makes it, never by the one who made the last
    const name = container.querySelector("input[aria-label='Reviewer name']") as HTMLInputElement;
    expect(name.value).not.toBe("Reviewer A");
    await act(async () => { Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, "value")!.set!.call(name, "Reviewer B"); name.dispatchEvent(new Event("input", { bubbles: true })); });
    await act(async () => { button("Apply").click(); });
    await flush();
    const sent = JSON.parse(calls.find((c) => c.url.endsWith("/review"))!.init!.body as string);
    expect(sent).toMatchObject({ jobId: "job-1", proposalId: "p1", reviewer: "Reviewer B", decisions });
  });
});
