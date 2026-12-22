// @vitest-environment jsdom
// The explanation of RUML results: the legal place of a finding, the conditions that justify a status, the values the
// engine reported (never computed here), and finding them on the results page by search, paragraph and list.
import { act } from "react";
import { createRoot, type Root } from "react-dom/client";
import { afterEach, beforeEach, describe, expect, it } from "vitest";
import { RuleValidationResults, type ValidationReport } from "../RuleValidationResults";
import { decisiveChecks, factNames, factValues, legalPlace, rowsOf, summarize, whyTree } from "./explanation";
import { exactDifference, formula, readableTerm } from "./formula";
import { RumlFindingDetails, rumlComparison, rumlDescribe } from "./RumlResultDetails";
import type { RumlRecord, RumlRunResult, TermValue } from "./rumlApi";

(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

const term = (id: string, label: string, value: string | null, extra: Partial<TermValue> = {}): TermValue =>
  ({ id, label, kind: "number", source: "engine", value, unit: "m", ...extra });
const node = (path: string, role: string, label: string, status: string, operator: string | null = null) =>
  ({ path, role, label, status, operator, src: [], reason: null, expression: null });

/** A distance rule (fictional): depth >= max(0.4 * (height + roof / 3), 3 m); applicability holds. */
function distanceRecord(objectId: string, depth: string, status: "COMPLIANT" | "NON_COMPLIANT"): RumlRecord {
  const holds = status === "COMPLIANT" ? "true" : "false";
  return {
    ruleId: "r-6-5", objectId, objectName: `Wall ${objectId.split("/")[1]}`, twinType: "Wall", entity: "aussenflaeche", status,
    validationStatus: status === "COMPLIANT" ? "pass" : "fail", decidingNodePath: "1.2", explanation: "", src: ["doc/teil-2/par-6/abs-5"],
    ruleSha256: "a", rumlDocumentId: "d", rumlDocumentSha256: "b", evaluationId: "e", engineResponseSha256: "c", converterVersion: "x",
    mappingId: null, mappingSha256: null, engine: null, inputs: {}, inputIssues: [], unsupported: [],
    nodes: [
      node("1", "root", "root", holds, "AND"),
      node("1.1", "applicability", "Anwendbarkeit", "true", "AND"),
      node("1.1.1", "condition", "wand.aussen", "true"),
      node("1.2", "requirement", "Tiefe", holds, "OR"),
      node("1.2.1", "cases-branch", "Fall 1", "false", "AND"),
      node("1.2.1.1", "cases-when", "Fall 1: wand.klein", "false"),
      node("1.2.1.2", "cases-then", "dann: (wand.tiefe >= 3 m)", "true"),
      node("1.2.2", "part", "sonst: (wand.tiefe >= max((0.4 * (wand.hoehe + (wand.dach / 3))), 3 m)", holds),
    ],
    leaves: [{ path: "1.2.2", terms: ["t1", "t2", "t3", "t4", "t5"], comparisons: [{ op: ">=", left: "wand.tiefe", right: "max((0.4 * (wand.hoehe + (wand.dach / 3))), 3 m)" }] }],
    terms: {
      t1: term("t1", "wand.tiefe", depth), t2: term("t2", "wand.hoehe", "9"), t3: term("t3", "(wand.dach / 3)", "1.5"),
      t4: term("t4", "(0.4 * (wand.hoehe + (wand.dach / 3)))", "4.2"), t5: term("t5", "max((0.4 * (wand.hoehe + (wand.dach / 3))), 3 m)", "4.2"),
    },
    inputValues: { wand__tiefe: { name: "Tiefe der Abstandsfläche", fact: "wand.tiefe", kind: "quantity", value: depth, unit: "m" } },
    inputEvidence: { wand__tiefe: { fact: "wand.tiefe", path: ["depth_m"], value: depth, sources: [objectId] } },
  };
}

function missingRecord(): RumlRecord {
  return { ...distanceRecord("Stair/s1", "0", "COMPLIANT"), ruleId: "r-33-1", objectId: "Stair/s1", objectName: "Main stair", status: "UNKNOWN",
    validationStatus: "needs_data", src: ["doc/teil-3/par-33/abs-1"], decidingNodePath: "1.2", terms: {}, leaves: [],
    nodes: [node("1", "root", "root", "undefined", "AND"), node("1.1", "applicability", "A", "true"), node("1.2", "requirement", "treppe.rettungsweg", "undefined")],
    inputIssues: [{ source: "binding", datapoint: "treppe__rettungsweg", fact: "treppe.rettungsweg", code: "unbound", message: "no twin binding for treppe.rettungsweg" }] };
}

const records = [distanceRecord("Wall/north", "5", "COMPLIANT"), distanceRecord("Wall/south", "4.19", "NON_COMPLIANT"), missingRecord()];
const findingOf = (r: RumlRecord) => ({ id: `ruml:${r.ruleId}:${r.objectId}`, ruleId: r.ruleId, title: `rule ${r.ruleId}`,
  status: r.validationStatus!, explanation: r.explanation, expected: `Text of ${r.ruleId}`, observed: "applicability (1.1) = true",
  provenance: { elementIds: r.src, focusNodeIri: r.objectId } });
const RESULT = { records, rules: [], run: {} as RumlRunResult["run"],
  report: { twinName: "t", ruleSourceName: "r", summary: {}, findings: records.map(findingOf) } } as unknown as RumlRunResult;

describe("explanation helpers", () => {

  it("does not independently invert children of compound negation", () => {
    const record = distanceRecord(
      "Wall/test",
      "5",
      "COMPLIANT"
    );

    record.nodes = [
      node("1", "root", "root", "true", "AND"),
      node("1.1", "applicability", "Anwendbarkeit", "true", "AND"),
      node(
        "1.1.1",
        "condition",
        "Bedingung: nicht (A und B)",
        "true",
        "NOT_AND"
      ),
      node(
        "1.1.1.1",
        "part",
        "aufenthaltsraum.im_dachraum",
        "false"
      ),
      node(
        "1.1.1.2",
        "part",
        "aufenthaltsraum.ist_wohngebaeude",
        "true"
      ),
      node("1.2", "requirement", "Tiefe", "true"),
    ];

    record.leaves = [];
    record.terms = {};

    record.inputValues = {
      aufenthaltsraum__im_dachraum: {
        name: "im Dachraum",
        fact: "aufenthaltsraum.im_dachraum",
        kind: "boolean",
        value: false,
      },
      aufenthaltsraum__ist_wohngebaeude: {
        name: "in Wohngebäude",
        fact: "aufenthaltsraum.ist_wohngebaeude",
        kind: "boolean",
        value: true,
      },
    };

    const summary = summarize(record);

    expect(summary.context.length).toBeGreaterThan(0);

    expect(
      summary.context.every((row) => row.required !== "no")
    ).toBe(true);
  });


  it("preserves boolean meaning under double negation", () => {
    const record = distanceRecord(
      "Wall/test",
      "5",
      "COMPLIANT"
    );

    record.nodes = [
      node("1", "root", "root", "true", "AND"),
      node("1.1", "applicability", "Anwendbarkeit", "true", "AND"),
      node(
        "1.1.1",
        "condition",
        "Bedingung: nicht (nicht A)",
        "true",
        "NOT_AND"
      ),
      node(
        "1.1.1.1",
        "part",
        "nicht (A)",
        "false",
        "NOT_AND"
      ),
      node(
        "1.1.1.1.1",
        "part",
        "aufenthaltsraum.im_dachraum",
        "true"
      ),
      node("1.2", "requirement", "Tiefe", "true"),
    ];

    record.leaves = [];
    record.terms = {};

    record.inputValues = {
      aufenthaltsraum__im_dachraum: {
        name: "im Dachraum",
        fact: "aufenthaltsraum.im_dachraum",
        kind: "boolean",
        value: true,
      },
    };

    const summary = summarize(record);

    expect(summary.context).toContainEqual(
      expect.objectContaining({
        label: "im Dachraum",
        required: "yes",
        actual: "yes",
        result: "Met",
        tone: "ok",
      })
    );
  });

  it.each([
    [false, "false", "true", "no", "Met", "ok"],
    [true, "true", "false", "yes", "Not met", "neutral"],
    [null, "undefined", "undefined", "unknown", "Unknown", "unknown"],
  ] as const)(
    "preserves negated applicability for attic value %s",
    (value, leafStatus, parentStatus, actual, result, tone) => {
      const record = distanceRecord(
        "Wall/test",
        "5",
        "COMPLIANT"
      );

      record.nodes = [
        node("1", "root", "root", parentStatus, "AND"),
        node(
          "1.1",
          "applicability",
          "Anwendbarkeit",
          parentStatus,
          "AND"
        ),
        node(
          "1.1.1",
          "condition",
          "Bedingung: nicht (aufenthaltsraum.im_dachraum)",
          parentStatus,
          "NOT_AND"
        ),
        node(
          "1.1.1.1",
          "part",
          "aufenthaltsraum.im_dachraum",
          leafStatus
        ),
        node("1.2", "requirement", "Tiefe", "true"),
      ];

      record.leaves = [];
      record.terms = {};

      record.inputValues = {
        aufenthaltsraum__im_dachraum: {
          name: "im Dachraum",
          fact: "aufenthaltsraum.im_dachraum",
          kind: "boolean",
          value,
        },
      };

      const summary = summarize(record);

      expect(summary.context).toContainEqual(
        expect.objectContaining({
          label: "im Dachraum",
          required: "no",
          actual,
          result,
          tone,
        })
      );
    }
  );

  it("reads the legal place of a source element", () => {
    expect(legalPlace("doc/teil-2/par-6/abs-5")).toEqual({ label: "§ 6 Abs. 5", paragraph: "§ 6" });
    expect(legalPlace("eu/art-12/abs-2")).toEqual({ label: "Art. 12 Abs. 2", paragraph: "Art. 12" });
    expect(legalPlace("doc/r-7.2.1")).toBeNull();
  });

  it("justifies a status by the conditions that decide it, with the engine's values", () => {
    const fail = records[1];
    const tree = whyTree(fail, "1.2")!;
    // a false OR: every alternative failed, so all are listed; the case that did not apply shows its false condition
    expect(tree.children.map((c) => c.node.path)).toEqual(["1.2.1", "1.2.2"]);
    expect(tree.children[0].children.map((c) => c.node.path)).toEqual(["1.2.1.1"]);
    const [c] = decisiveChecks(fail);
    expect(c.node.path).toBe("1.2.2"); // the requirement itself, not the case selection
    expect(c.left?.value).toBe("4.19");
    expect(c.right?.value).toBe("4.2");
    expect(c.calc.map((t) => t.value)).toEqual(["1.5", "4.2", "4.2"]);
  });

  it("shows the value read for a boolean requirement titled with the legal sentence", () => {
    // the converter titles the requirement with the sentence; only its expression names the fact it tests
    const handrail: RumlRecord = { ...distanceRecord("StairFlight/f1", "0", "NON_COMPLIANT"), ruleId: "r-34-6", leaves: [], terms: {},
      nodes: [node("1", "root", "root", "false", "AND"), node("1.1", "applicability", "A", "true"),
        { ...node("1.2", "requirement", "Treppen müssen einen festen und griffsicheren Handlauf haben.", "false"),
          expression: "(($exists(treppe__hat_handlauf)) ? (treppe__hat_handlauf = true) : null)" }],
      inputValues: { treppe__hat_handlauf: { name: "Handlauf vorhanden", fact: "treppe.hat_handlauf", kind: "boolean", value: false } },
      inputEvidence: {} };
    const [c] = decisiveChecks(handrail);
    const [row] = rowsOf(c, factNames(handrail), factValues(handrail));
    expect([row.required, row.actual]).toEqual(["yes", "no"]);
  });

  it("puts the one comparison a result rests on into the cards, with the shortfall, and marks a missing value as blocking", () => {
    const s = summarize(records[1]);
    expect(s.single).toMatchObject({ required: "≥ 4.2 m", actual: "4.19 m", tone: "bad", result: "Fails" });
    expect(s.single!.shortfall).toEqual({ text: "0.01 m below the requirement", fails: true });
    expect(s.single!.calc!.symbolic).toBe("max(0.4 · (Hoehe + Dach / 3), 3 m)"); // a fact without a datapoint name shows its last segment
    expect(summarize(records[0]).single!.shortfall).toEqual({ text: "0.8 m above the requirement", fails: false }); // a met requirement is not shown as a failure
    const missing = summarize(records[2]);
    expect(missing.blocking).toEqual(["no twin binding for treppe.rettungsweg"]);
    expect(missing.nonDecisive).toEqual([]);
    expect(summarize(records[1]).blocking).toEqual([]);
  });
});

describe("formulas", () => {
  const names = new Map([["gebaeude.wandhoehe", "Wandhöhe"], ["gebaeude.dachhoehe", "Dachhöhe"]]);
  const text = "max((0.4 * (gebaeude.wandhoehe + (gebaeude.dachhoehe / 3))), 3 m)";

  it("shows an arithmetic term with names, usual notation and only the needed parentheses", () => {
    expect(formula(text, names, new Map())!.symbolic).toBe("max(0.4 · (Wandhöhe + Dachhöhe / 3), 3 m)");
    const values = new Map([["gebaeude.wandhoehe", "9 m"], ["gebaeude.dachhoehe", "4.5 m"]]);
    expect(formula(text, names, values)!.numeric).toBe("max(0.4 · (9 m + 4.5 m / 3), 3 m)");
    expect(formula("(a.b - (c.d - e.f))", new Map(), new Map())!.symbolic).toBe("B − (D − F)"); // the right operand keeps its parentheses
  });

  it("leaves what is not arithmetic as it is, and names aggregates in words", () => {
    expect(formula("count $item in gebaeude.nutzungseinheiten: wahr", names, new Map())).toBeNull();
    expect(readableTerm("sum $item in gebaeude.nutzungseinheiten: $item.brutto_grundflaeche", new Map([["gebaeude.nutzungseinheiten", "Nutzungseinheiten"]])))
      .toBe("Sum of Brutto grundflaeche over Nutzungseinheiten");
    expect(readableTerm("gebaeude.wandhoehe", names)).toBe("Wandhöhe");
    // the rule names the item variable; a count's expression filters the items
    const ways = new Map([["nutzungseinheit.rettungswege", "Rettungswege"]]);
    expect(readableTerm("count $rw in nutzungseinheit.rettungswege: wahr", ways)).toBe("Count of Rettungswege");
    expect(readableTerm("count $rw in nutzungseinheit.rettungswege: $rw.ist_zweiter", ways)).toBe("Count of Rettungswege with Ist zweiter");
  });

  it("subtracts two reported values exactly, as text", () => {
    expect(exactDifference("4.2", "4.19")).toBe("0.01");
    expect(exactDifference("4.19", "4.2")).toBe("-0.01");
    expect(exactDifference("644", "400")).toBe("244");
    expect(exactDifference("0.1", "0.3")).toBe("-0.2");
    expect(exactDifference("2026-01-01", "3")).toBeNull();
  });
});

describe("results page", () => {
  let host: HTMLDivElement;
  let root: Root;
  beforeEach(() => { host = document.createElement("div"); document.body.append(host); root = createRoot(host); });
  afterEach(() => { act(() => root.unmount()); host.remove(); });

  const report: ValidationReport = { schemaVersion: "1.0", source: "evaluator", engine: "ruml", twinName: "t", ruleSourceName: "r",
    findings: RESULT.report.findings };
  const render = () => act(() => root.render(
    <RuleValidationResults report={report} onBack={() => {}} describe={rumlDescribe(RESULT)}
      comparison={rumlComparison(RESULT)}
      renderDetails={(f) => <RumlFindingDetails result={RESULT} finding={f} />} />));
  const type = (el: HTMLInputElement | HTMLSelectElement, value: string) => act(() => {
    const proto = el instanceof HTMLInputElement ? HTMLInputElement.prototype : HTMLSelectElement.prototype;
    Object.getOwnPropertyDescriptor(proto, "value")!.set!.call(el, value);
    el.dispatchEvent(new Event(el instanceof HTMLInputElement ? "input" : "change", { bubbles: true }));
  });
  const rows = () => [...host.querySelectorAll<HTMLElement>(".cv-row")];
  const review = () => host.querySelector(".cv-detail")!.textContent!;
  const tile = (label: string) => [...host.querySelectorAll<HTMLButtonElement>(".cv-tile .insight-main")].find((b) => b.textContent!.includes(label))!;

  it.each([
    ["in", "2", '["1","2"]', "true", '2 is one of ["1","2"]'],
    ["in", "1", '["1","2"]', "true", '1 is one of ["1","2"]'],
    ["in", "3", '["1","2"]', "false", '3 is one of ["1","2"]'],
    ["in", null, '["1","2"]', "undefined", 'unknown is one of ["1","2"]'],
    ["not_in", "3", '["1","2"]', "true", '3 is none of ["1","2"]'],
    ["in", "2", "unknown", "undefined", "2 is one of unknown"],
    ["in", "2", "[invalid]", "undefined", "2 is one of unknown"],
  ] as const)(
    "explains membership: %s, actual %s, allowed %s",
    (op, actual, allowed, membershipStatus, expected) => {

    const record = distanceRecord(
      "Classroom/enum-test",
      "2.3",
      "COMPLIANT"
    );

    record.ruleId = "r-47-1-s1";
    record.objectName = "RUML enum test";
    record.twinType = "Classroom";
    record.entity = "aufenthaltsraum";
    record.src = ["doc/teil-3/abschnitt-7/par-47/abs-1"];

    record.nodes = [
      node("1", "root", "root", membershipStatus, "AND"),
      node("1.1", "applicability", "Anwendbarkeit", "true"),
      node("1.2", "requirement", "Requirement", membershipStatus, "AND"),
      node(
        "1.2.1",
        "part",
        `${op}(aufenthaltsraum.gebaeudeklasse, ${allowed})`,
        membershipStatus
      ),
    ];

    record.status =
      membershipStatus === "true"
        ? "COMPLIANT"
        : membershipStatus === "false"
          ? "NON_COMPLIANT"
          : "UNKNOWN";

    record.validationStatus =
      membershipStatus === "true"
        ? "pass"
        : membershipStatus === "false"
          ? "fail"
          : "needs_data";

    record.leaves = [
      {
        path: "1.2.1",
        terms: ["t1"],
        comparisons: [
          {
            op,
            left: "aufenthaltsraum.gebaeudeklasse",
            right: allowed,
          },
        ],
      },
    ];

    record.terms = {
      t1: term(
        "t1",
        "aufenthaltsraum.gebaeudeklasse",
        actual,
        {
          kind: "enum",
          unit: null,
        }
      ),
    };

    record.inputValues = {
      aufenthaltsraum__gebaeudeklasse: {
        name: "Gebäudeklasse",
        fact: "aufenthaltsraum.gebaeudeklasse",
        kind: "enum",
        value: actual,
      },
    };

    record.inputEvidence = {};

    const finding = findingOf(record);

    const result = {
      ...RESULT,
      records: [record],
      report: {
        ...RESULT.report,
        findings: [finding],
      },
    } as RumlRunResult;

    act(() =>
      root.render(
        <RumlFindingDetails
          result={result}
          finding={finding}
        />
      )
    );

    const reasoning = host.querySelector(".ruml-why-values");

    expect(reasoning).not.toBeNull();

    const text = reasoning!.textContent ?? "";

    expect(text.trim()).toBe(`· ${expected}`);
  });


  it("explains a failed calculation with actual and required values, and never shows the internal node summary", () => {
    render();
    act(() => tile("Non-compliant").click());
    expect(review()).toContain("§ 6 Abs. 5 · rule r-6-5");
    expect(review()).toContain("Wall south");
    expect(host.querySelector(".cv-actual")!.textContent).toContain("4.19 m");
    expect(host.querySelector(".cv-required")!.textContent).toContain("≥ 4.2 m");
    expect(host.querySelector(".cv-actual")!.classList.contains("tone-bad")).toBe(true); // the engine's outcome, not recomputed
    // the threshold bar: limit and actual value as the engine reported them, with the exact shortfall
    const bar = host.querySelector(".cv-threshold")!;
    expect(bar.getAttribute("aria-label")).toBe("Threshold comparison: required at least 4.2 m, actual 4.19 m");
    expect(bar.textContent).toContain("0.01 m below the requirement");
    expect(host.querySelector(".ruml-calc-line")!.textContent).toContain("= 4.2 m");
    expect(host.querySelector(".ruml-details > .ruml-table")).toBeNull(); // one comparison: no second copy of it below the cards
    expect(review()).not.toContain("applicability (1.1)");
  });

  it("shows a not-applicable finding as a neutral decided result, not as one waiting for review", () => {
    const na = { ...RESULT.report.findings[0], status: "not_applicable" as const };
    act(() => root.render(<RuleValidationResults report={{ ...report, findings: [na] }} onBack={() => {}} />));
    act(() => tile("Not applicable").click());
    const box = host.querySelector(".cv-assessment")!;
    expect(box.classList.contains("cv-not_applicable")).toBe(true);
    expect(box.querySelector(".cv-assessment-sym")!.textContent).toBe("–");
    expect(box.textContent).toContain("Not applicable");
    expect(host.querySelector(".cv-threshold")).toBeNull(); // no comparison given: no bar
  });

  it("finds findings by paragraph, object and rule, and every panel follows the selection", () => {
    render();
    act(() => tile("All results").click());
    expect(rows()).toHaveLength(3);
    type(host.querySelector<HTMLInputElement>(".cv-search input")!, "§ 6");
    expect(rows().map((r) => r.querySelector(".cv-row-meta")!.textContent)).toEqual(["§ 6 Abs. 5 · Wall southr-6-5", "§ 6 Abs. 5 · Wall northr-6-5"]);
    act(() => rows()[0].click());
    expect(review()).toContain("Wall south");
    expect(host.querySelector(".cv-actual")!.textContent).toContain("4.19 m");
    act(() => host.querySelector<HTMLButtonElement>('button[aria-label="Next result"]')!.click());
    expect(review()).toContain("Wall north");
    expect(host.querySelector(".cv-actual")!.textContent).toContain("5 m");
    expect(rows()[1].getAttribute("aria-selected")).toBe("true");

    type(host.querySelector<HTMLInputElement>(".cv-search input")!, "");
    // the overview's paragraph bar narrows the list to that paragraph
    act(() => [...host.querySelectorAll("button")].find((b) => b.textContent === "Show chart")!.click());
    act(() => [...host.querySelectorAll<HTMLButtonElement>(".cv-bar-label")].find((b) => b.textContent === "§ 33")!.click());
    expect(rows()).toHaveLength(1);
    expect(host.querySelector(".om-filter-chip")!.textContent).toContain("§ 33");
    expect(review()).toContain("Main stair"); // the selection moved to the only visible finding
    expect(host.querySelector(".ruml-blocking")!.textContent).toContain("no twin binding for treppe.rettungsweg");
    expect(host.querySelector(".cv-actual")).toBeNull(); // nothing was compared
  });

  it("does not treat unrelated missing data as a decision blocker", () => {
  const record = missingRecord();

  record.inputIssues.push({
    source: "binding",
    datapoint: "gebaeude__klasse",
    fact: "gebaeude.klasse",
    code: "unbound",
    message: "no twin binding for gebaeude.klasse",
  });

  const result = summarize(record);

  expect(result.blocking).toEqual([
    "no twin binding for treppe.rettungsweg",
  ]);

  expect(result.nonDecisive).toEqual([
    "no twin binding for gebaeude.klasse",
  ]);
});


it("keeps missing data blocking when the decision trace is unavailable", () => {
  const record = missingRecord();

  record.nodes = [];

  const result = summarize(record);

  expect(result.blocking).toEqual([
    "no twin binding for treppe.rettungsweg",
  ]);

  expect(result.nonDecisive).toEqual([]);
});


it("separates multiple unrelated missing facts from decision blockers", () => {
  const record = missingRecord();

  record.inputIssues.push(
    {
      source: "binding",
      datapoint: "gebaeude__klasse",
      fact: "gebaeude.klasse",
      code: "unbound",
      message: "no twin binding for gebaeude.klasse",
    },
    {
      source: "binding",
      datapoint: "raum__flaeche",
      fact: "raum.flaeche",
      code: "unbound",
      message: "no twin binding for raum.flaeche",
    },
  );

  const result = summarize(record);

  expect(result.blocking).toEqual([
    "no twin binding for treppe.rettungsweg",
  ]);

  expect(result.nonDecisive).toEqual([
    "no twin binding for gebaeude.klasse",
    "no twin binding for raum.flaeche",
  ]);
});

it("keeps a requirement's missing data blocking when the applicability is unknown too (engine record shape)", () => {
  // as the engine reports r-33.2.1 for a usage unit: applicability and requirement both unknown, the requirement a leaf
  // whose facts only its expression names (datapoints), and the deciding path the applicability
  const record = missingRecord();
  const requirement = { ...node("1.2", "requirement", "Für Nutzungseinheiten nach Absatz 1 muss der erste Rettungsweg …", "undefined"),
    expression: "(($exists(nutzungseinheit__rettungswege__recorded) and nutzungseinheit__rettungswege__recorded = true) ? true : null)" };
  const applies = { ...node("1.1.1", "condition", "nutzungseinheit.liegt_zu_ebener_erde", "undefined"),
    expression: "(($exists(nutzungseinheit__liegt_zu_ebener_erde)) ? (nutzungseinheit__liegt_zu_ebener_erde = true) : null)" };
  Object.assign(record, { status: "UNKNOWN_APPLICABILITY", decidingNodePath: "1.1",
    nodes: [node("1", "root", "root", "undefined", "AND"), node("1.1", "applicability", "Anwendbarkeit", "undefined", "AND"), applies, requirement],
    inputIssues: [
      { source: "binding", datapoint: "nutzungseinheit__liegt_zu_ebener_erde", fact: "nutzungseinheit.liegt_zu_ebener_erde", code: "unbound", message: "no twin binding for nutzungseinheit.liegt_zu_ebener_erde" },
      { source: "binding", datapoint: "nutzungseinheit__rettungswege", fact: "nutzungseinheit.rettungswege", code: "unbound", message: "no twin binding for nutzungseinheit.rettungswege" },
      { source: "binding", datapoint: "gebaeude__klasse", fact: "gebaeude.klasse", code: "unbound", message: "no twin binding for gebaeude.klasse" },
    ] });
  const result = summarize(record);
  expect(result.blocking).toEqual(["no twin binding for nutzungseinheit.liegt_zu_ebener_erde", "no twin binding for nutzungseinheit.rettungswege"]);
  expect(result.nonDecisive).toEqual(["no twin binding for gebaeude.klasse"]);
});

it("does not count data read only below a decided condition as blocking", () => {
  const record = missingRecord();
  record.nodes = [node("1", "root", "root", "undefined", "AND"), node("1.1", "applicability", "A", "true", "OR"),
    node("1.1.1", "part", "gebaeude.ist_schule", "true"), node("1.1.2", "part", "gebaeude.klasse", "undefined"),
    node("1.2", "requirement", "treppe.rettungsweg", "undefined")];
  record.inputIssues.push({ source: "binding", datapoint: "gebaeude__klasse", fact: "gebaeude.klasse", code: "unbound", message: "no twin binding for gebaeude.klasse" });
  const result = summarize(record);
  expect(result.blocking).toEqual(["no twin binding for treppe.rettungsweg"]);
  expect(result.nonDecisive).toEqual(["no twin binding for gebaeude.klasse"]);
});
});

/** A prohibition (fictional): the rule forbids a total length above 15 m, so the comparison sits in a negated forbidden state. */
function prohibitionRecord(length: string, status: "COMPLIANT" | "NON_COMPLIANT"): RumlRecord {
  const forbiddenHolds = status === "NON_COMPLIANT" ? "true" : "false", holds = status === "COMPLIANT" ? "true" : "false";
  return { ...distanceRecord(`Site/${length}`, "0", status), ruleId: "r-6-8", objectName: "Site", twinType: "Site", src: ["doc/par-6/abs-8"],
    nodes: [node("1", "root", "root", holds, "AND"), node("1.1", "applicability", "A", "true"),
      node("1.2", "requirement", "Gesamtlänge", holds, "NOT_AND"), node("1.2.1", "forbidden-state", "(grundstueck.laenge > 15 m)", forbiddenHolds)],
    leaves: [{ path: "1.2.1", terms: ["t1", "t2"], comparisons: [{ op: ">", left: "grundstueck.laenge", right: "15 m" }] }],
    terms: { t1: term("t1", "grundstueck.laenge", length), t2: term("t2", "15 m", "15") },
    inputValues: { l: { name: "Gesamtlänge", fact: "grundstueck.laenge", kind: "quantity", value: length, unit: "m" } }, inputEvidence: {} };
}

describe("prohibitions: the forbidden state is shown as forbidden, never as the requirement", () => {
  const forbidden = [prohibitionRecord("16", "NON_COMPLIANT"), prohibitionRecord("12", "COMPLIANT")];
  const result = { records: forbidden, rules: [], run: {} as RumlRunResult["run"],
    report: { twinName: "t", ruleSourceName: "r", summary: {}, findings: forbidden.map(findingOf) } } as unknown as RumlRunResult;

  it("states the allowed side and the forbidden state, in the tone the engine status implies", () => {
    const cmp = rumlComparison(result);
    expect(cmp(result.report.findings[0])).toMatchObject({ required: "≤ 15 m", forbidden: "> 15 m", actual: "16 m", tone: "bad",
      shortfall: { text: "exceeds the limit by 1 m", fails: true } });
    expect(cmp(result.report.findings[1])).toMatchObject({ required: "≤ 15 m", forbidden: "> 15 m", actual: "12 m", tone: "ok" });
  });

  it("renders a violated prohibition as Allowed / forbids / exceeded, not as a met requirement", () => {
    const host = document.createElement("div");
    document.body.appendChild(host);
    const root = createRoot(host);
    const report: ValidationReport = { schemaVersion: "1.0", source: "evaluator", engine: "ruml", twinName: "t", ruleSourceName: "r",
      findings: result.report.findings };
    act(() => root.render(<RuleValidationResults report={report} onBack={() => {}}
      describe={rumlDescribe(result)} comparison={rumlComparison(result)} />));
    const detail = host.querySelector(".cv-detail")!;
    expect(detail.querySelector(".cv-required")!.textContent).toBe("Allowed≤ 15 mThe rule forbids > 15 m");
    expect(detail.querySelector(".cv-actual")!.className).toContain("bad");
    expect(detail.textContent).toContain("Exceeds the limit by 1 m");
    expect(detail.textContent).not.toMatch(/above the requirement/);
    act(() => root.unmount());
    host.remove();
  });
});
