// @vitest-environment jsdom
import { act } from "react";
import { createRoot, type Root } from "react-dom/client";
import { afterEach, describe, expect, it } from "vitest";
import { DataGapReport } from "./RumlResultDetails";
import type { GapReport } from "./rumlApi";

const category = (id: string, title: string, items: GapReport["categories"][0]["items"] = [], extra = {}) => ({
  id, title, description: `${title} description`, items, count: items.length,
  rules: new Set(items.flatMap((i) => i.rules)).size, objects: items.reduce((n, i) => n + i.objects, 0), ...extra });

const REPORT: GapReport = {
  note: "Why rules could or could not be evaluated. It decides nothing about compliance; open mappings are not reported as missing data.",
  categories: [
    category("readable", "Confirmed and readable", [{ key: "stair.rise", kind: "fact", reason: "read in 4 of 4 rule evaluations", status: null, rules: ["r-5.2.2"], objects: 4, examples: ["Stair/s1"] }]),
    category("unresolved_entity", "Unresolved entity mappings", [{ key: "assessment", kind: "entity", reason: "no confirmed twin class is mapped", status: null, rules: ["r-1.3", "r-9.3.1"], objects: 0, examples: [] }]),
    category("unresolved_fact", "Unresolved fact mappings", [{ key: "guard.obstacle_clearance", kind: "fact", reason: "obstacles belong to platforms", status: null, rules: ["r-7.3.1"], objects: 9, examples: ["Guard/g1", "Guard/g2"] }]),
    category("unconfirmed", "Ambiguous or unconfirmed mappings", [{ key: "edge.platform_height", kind: "fact", reason: "not confirmed (open assumption A-4)", status: null, rules: ["r-7.1.1"], objects: 27, examples: [] }]),
    category("missing_data", "Missing or unrecorded twin data", [{ key: "stair.single_person_access", kind: "fact", reason: "a confirmed mapping finds no value on this object", status: "confirmed mapping, value not recorded on the object", rules: ["r-5.1.1"], objects: 4, examples: [] }]),
    category("unsupported_derivation", "Unsupported derivations"),
    category("unsupported_construct", "Unsupported Rule JSON constructs", [{ key: "modality", kind: "construct", reason: "/rules/11/modality: unknown modality", status: null, rules: ["d-6.1.3"], objects: 4, examples: [] }]),
    category("judgement", "Facts requiring human judgement"),
    category("invalid_dependency", "Invalid rule dependencies", [{ key: "def-g_min", kind: "rule", reason: "Rule Review has not yet accepted def-g_min", status: null, rules: ["r-6.1.1"], objects: 0, examples: [] }]),
    category("unreadable_values", "Unreadable twin values"),
  ],
};

(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

let root: Root | null = null;
let host: HTMLElement | null = null;
afterEach(() => { act(() => root?.unmount()); host?.remove(); root = null; host = null; });

function show(gaps: GapReport): HTMLElement {
  host = document.createElement("div");
  document.body.appendChild(host);
  root = createRoot(host);
  act(() => root!.render(<DataGapReport gaps={gaps} open />));
  return host;
}
const cat = (el: HTMLElement, id: string) => el.querySelector(`[data-category="${id}"]`) as HTMLElement;
const item = (el: HTMLElement, key: string) => [...el.querySelectorAll("li")].find((li) => li.querySelector("code")?.textContent === key) as HTMLElement;

describe("Data Gap Report", () => {
  it("keeps an unresolved mapping apart from missing twin data", () => {
    const el = show(REPORT);
    expect(cat(el, "unresolved_fact").textContent).toContain("guard.obstacle_clearance");
    expect(cat(el, "unresolved_fact").querySelector("li")!.textContent).not.toMatch(/missing/i);
    expect(cat(el, "unresolved_fact").textContent).not.toContain("stair.single_person_access");
    expect(cat(el, "missing_data").textContent).toContain("stair.single_person_access");
    expect(cat(el, "missing_data").textContent).toContain("confirmed mapping, value not recorded on the object");
    expect(cat(el, "missing_data").textContent).not.toContain("guard.obstacle_clearance");
  });

  it("shows the affected rules and twin objects, and states that it decides nothing", () => {
    const el = show(REPORT);
    expect(el.textContent).toContain("decides nothing about compliance");
    expect(item(el, "edge.platform_height").textContent).toContain("rule r-7.1.1");
    expect(item(el, "edge.platform_height").textContent).toContain("27 twin objects");
    expect(item(el, "assessment").textContent).toContain("rules r-1.3, r-9.3.1");
    expect(item(el, "assessment").textContent).not.toContain("twin object");
    expect(item(el, "guard.obstacle_clearance").textContent).toContain("Guard/g1");
  });

  it("counts the kinds of gap without the readable category, in the singular for one", () => {
    expect(show(REPORT).querySelector("summary")!.textContent).toContain("(6 kinds of gap)");
    const one = { ...REPORT, categories: REPORT.categories.filter((c) => ["readable", "missing_data"].includes(c.id)) };
    act(() => root?.unmount()); host?.remove();
    expect(show(one).querySelector("summary")!.textContent).toContain("(1 kind of gap)");
  });

  it("lists every category in the given order and says none for the empty ones", () => {
    const el = show(REPORT);
    const titles = [...el.querySelectorAll(".gap-category summary strong")].map((e) => e.textContent);
    expect(titles).toEqual(REPORT.categories.map((c) => c.title));
    expect(cat(el, "unsupported_derivation").querySelector("summary")!.textContent).toContain("none");
    expect(cat(el, "unsupported_derivation").querySelector("li")).toBeNull();
  });

  it("says how many entries are not listed", () => {
    const el = show({ ...REPORT, categories: [category("missing_data", "Missing or unrecorded twin data", REPORT.categories[4].items, { count: 250 })] });
    expect(el.textContent).toContain("249 more not listed.");
  });
});
