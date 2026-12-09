// @vitest-environment jsdom
// The Rule JSON 3.0 contract between the backend and the frontend (contracts/rule-json-3.0/, see its README). The backend
// writes rules.json and review-state.json; the frontend writes edited-rule.json (its simple editor) and
// frontend-ruleset.json (the rule set its other tests are built on). backend/tests/rule_json/test_rule_json_contract.py is the
// other half. After an intended change: ODOS_UPDATE_CONTRACTS=1 for both, then review the diff of contracts/.
import { readdirSync, readFileSync, writeFileSync } from "node:fs";
import { join } from "node:path";
import { fileURLToPath } from "node:url";
import { act, createElement } from "react";
import { createRoot } from "react-dom/client";
import { describe, expect, it } from "vitest";
import type { RuleReviews } from "./live";
import { entryOf } from "./live";
import { Rule3View, ScopeView } from "./Rule3View";
import { KIND3_LABEL, MODALITY_LABEL } from "./rule3";
import { applyFields, editableFields, pathKey } from "./ruleEdit";
import { applyReview, toRuleResults, type RuleItem } from "./ruleResults";
import { RULESET3 } from "./rule3TestData";

(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

// a path, not a URL: in the jsdom environment `new URL` is not the one fileURLToPath accepts
const REPO = join(fileURLToPath(import.meta.url), "../../../..");
const CONTRACT = join(REPO, "contracts/rule-json-3.0");
const BACKEND_FIXTURES = join(REPO, "backend/tests/rule_json_v3/fixtures");
const read = (path: string) => JSON.parse(readFileSync(path, "utf-8"));
const contract = (name: string) => read(join(CONTRACT, name));

/** The committed file is exactly what this side produces now. */
function checkProduced(name: string, produced: unknown) {
  if (process.env.ODOS_UPDATE_CONTRACTS === "1") writeFileSync(join(CONTRACT, name), `${JSON.stringify(produced, null, 1)}\n`);
  expect(JSON.parse(JSON.stringify(produced)), `contracts/rule-json-3.0/${name} is not what the frontend produces`).toEqual(contract(name));
}

function rendered(item: RuleItem, scope: boolean): string {
  const host = document.createElement("div");
  const root = createRoot(host);
  act(() => root.render(scope ? createElement(ScopeView, { scope: item }) : createElement(Rule3View, { rule: item })));
  const text = host.textContent ?? "";
  act(() => root.unmount());
  return text;
}

/** Every rule and scope of a rule set the backend wrote is read and shown: nothing skipped, unlabelled or unprintable. */
function expectShown(ruleset: { rules: unknown[]; scopes?: unknown[] }) {
  const results = toRuleResults(ruleset)!;
  expect(results).toMatchObject({ legacy: false, skipped: 0 });
  expect(results.items).toHaveLength(ruleset.rules.length);
  expect(results.scopes).toHaveLength(ruleset.scopes?.length ?? 0);
  for (const [items, scope] of [[results.items, false], [results.scopes, true]] as const) {
    for (const item of items) {
      const text = rendered(item, scope);
      expect(text.length, item.id).toBeGreaterThan(0);
      expect(text, item.id).not.toMatch(/\[object Object\]|\bundefined\b|\bNaN\b/);
    }
  }
  for (const rule of ruleset.rules as Array<{ type: string; modality?: string }>) {
    expect(KIND3_LABEL).toHaveProperty(rule.type);
    if (rule.modality) expect(MODALITY_LABEL).toHaveProperty(rule.modality);
  }
}

describe("rule sets written by the backend", () => {
  const files = [join(CONTRACT, "rules.json"), ...readdirSync(BACKEND_FIXTURES).filter((f) => f.endsWith(".rules-3.0.json")).map((f) => join(BACKEND_FIXTURES, f))];

  it("includes the contract rule set and the backend's own fixtures", () => expect(files.length).toBeGreaterThan(1));

  it.each(files)("shows every rule and scope of %s", (path) => expectShown(read(path)));
});

describe("the review state of the backend", () => {
  // read inside the tests: while the files are regenerated, review-state.json may not exist yet
  const results = () => toRuleResults(contract("rules.json"))!;
  const state = () => contract("review-state.json") as RuleReviews;
  const shown = () => [...results().items, ...results().scopes];
  const reviewed = (id: string) => applyReview(shown().find((i) => i.id === id)!, entryOf(state(), id));

  it("has an entry for every rule and scope the page shows", () => {
    for (const item of shown()) expect(entryOf(state(), item.id), item.id).toBeDefined();
  });

  it("puts the decisions and the edit in force", () => {
    expect(reviewed("d-1").human).toBe("accepted");
    expect(reviewed("x-3").human).toBe("rejected");
    expect(reviewed("scope:s-1").human).toBe("accepted");
    expect(reviewed("r-2")).toMatchObject({ human: "pending", edited: true, effective: contract("edited-rule.json") });
  });

  it("carries the fields the review page reads", () => {
    const { rules, scopes, counts, export: readiness } = state();
    for (const entry of [...Object.values(rules), ...Object.values(scopes!)]) {
      for (const key of ["ruleSha256", "state", "edited", "verification", "lastEventId", "validity", "stale", "findings", "classification", "reasons"]) expect(entry).toHaveProperty(key);
    }
    expect(counts).toMatchObject({ accepted: 1, rejected: 1, edited: 1 });
    expect(readiness).toHaveProperty("ready");
  });
});

describe("files the frontend writes for the backend", () => {
  it("edits a value of a rule with the simple editor and keeps the rest of the record", () => {
    const ruleset = contract("rules.json");
    const rule = ruleset.rules.find((r: { id: string }) => r.id === "r-2");
    const limit = editableFields(rule, toRuleResults(ruleset)!.items[0].context).find((f) => f.value === 900)!;
    checkProduced("edited-rule.json", applyFields(rule, new Map([[pathKey(limit.path), { path: limit.path, value: 950 }]])));
  });

  it("keeps the rule set of the frontend tests in the contract", () => checkProduced("frontend-ruleset.json", RULESET3));
});
