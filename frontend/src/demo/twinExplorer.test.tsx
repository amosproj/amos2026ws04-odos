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
