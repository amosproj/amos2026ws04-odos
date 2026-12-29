// The Digital Twin Explorer counts twin objects and rules, also where one object has several findings of the same rule.
import { renderToStaticMarkup } from "react-dom/server";
import { expect, it } from "vitest";
import { DigitalTwinExplorer } from "./DigitalTwinExplorer";
import type { TwinExplorerSnapshot } from "./live";

it("counts the objects a rule fails on or leaves open and the rules an object was checked by, not the findings", () => {
  const check = (ruleId: string, status: "pass" | "fail" | "needs_data") => ({ ruleId, title: `Title of ${ruleId}`, citation: null, status, observed: null, expected: null, resultPath: null, explanation: "" });
  const object = (id: string, status: "pass" | "fail" | "needs_data", ruleChecks: ReturnType<typeof check>[]) => ({ iri: `urn:twin:${id}`, shortId: id, label: id, classLabel: "bot:Element", status, properties: [], ruleChecks });
  const snapshot = {
    twinName: "school.json", ruleSourceName: "rules.json", totalEntities: 3, classes: [{ classLabel: "bot:Element", count: 3 }],
    checkedRules: [{ ruleId: "r-34", title: "Handrails", passCount: 1, failCount: 3, openCount: 1 }], // as the server counts them: 3 findings
    entities: [object("Flight1", "fail", [check("r-34", "fail"), check("r-34", "fail"), check("r-34", "fail")]), object("Flight2", "pass", [check("r-34", "pass")]), object("Flight3", "needs_data", [check("r-34", "needs_data")])],
  } as TwinExplorerSnapshot;
  const html = renderToStaticMarkup(<DigitalTwinExplorer snapshot={snapshot} onBackToRules={() => {}} />);
  expect(html.replace(/<!-- -->/g, "")).toContain("r-34 (✓1 / ×1 / ?1 objects)");
  expect(html).toContain("Needs review");
  expect(html.replace(/<!-- -->/g, "")).toContain("Checked by 1 rule<small> · 3 findings</small>");
});

it("names a violation of a shape that is not verified a possible one, for the object and the check", () => {
  const checks = [{ ruleId: "r-1", title: "Height", status: "needs_data", unverifiedViolation: true, explanation: "" }, { ruleId: "r-2", title: "Width", status: "needs_data", explanation: "" }];
  const entity = (id: string, ruleChecks: typeof checks) => ({ iri: `urn:twin:${id}`, shortId: id, label: id, classLabel: "bot:Element", status: "needs_data", properties: [], ruleChecks });
  const snapshot = { twinName: "t.json", ruleSourceName: "r.json", totalEntities: 2, classes: [], checkedRules: checks.map((c) => ({ ruleId: c.ruleId, title: c.title, passCount: 0, failCount: 0, openCount: 1 })),
    entities: [entity("A", checks), entity("B", checks.slice(1))] } as unknown as TwinExplorerSnapshot;
  const pills = (rule?: string) => [...renderToStaticMarkup(<DigitalTwinExplorer snapshot={snapshot} initialRuleId={rule} onBackToRules={() => {}} />).matchAll(/cv-pill-sym[^>]*>(.)</g)].map((m) => m[1]).join("");
  expect(pills()).toBe("!?" + "!?"); // the two objects, then the two checks of the first
  expect(pills("r-2")).toBe("??" + "!?"); // for the other rule the object is only undecided
});

it("shows the objects a rule does not apply to, apart from those that meet it", () => {
  const check = (status: string) => ({ ruleId: "r-1", title: "Width", status, explanation: "" });
  const entity = (id: string, status: string) => ({ iri: `urn:twin:${id}`, shortId: id, label: id, classLabel: "bot:Door", status, properties: [], ruleChecks: [check(status)] });
  const snapshot = { twinName: "t.json", ruleSourceName: "r.json", totalEntities: 2, classes: [], entities: [entity("A", "pass"), entity("B", "not_applicable")],
    checkedRules: [{ ruleId: "r-1", title: "Width", passCount: 1, failCount: 0, openCount: 0, notApplicableCount: 1 }] } as unknown as TwinExplorerSnapshot;
  const html = renderToStaticMarkup(<DigitalTwinExplorer snapshot={snapshot} onBackToRules={() => {}} />).replace(/<!-- -->/g, "");
  expect(html).toContain("r-1 (✓1 / ×0 / ?0 / –1 objects)");
  expect(html).toContain("Not applicable");
});
