// @vitest-environment jsdom
// The Compliance Analysis workspace with a SHACL report: figures that filter, the donut and the group bars as filters,
// the master-detail list, links into the workflow only where a reference exists, the place kept, and the empty states. And the
// configuration step: its steps, the SHACL run's progress and stop, and its errors. Reports are fictional test data.
import { act } from "react";
import { createRoot, type Root } from "react-dom/client";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { DigitalTwinValidation } from "../DigitalTwinValidation";
import { RuleValidationResults, type ResultsPlace, type ValidationFinding, type ValidationReport } from "../RuleValidationResults";
import { undecidedRun } from "./model";

(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

const f = (id: string, ruleId: string, status: ValidationFinding["status"], citation: string, extra: Partial<ValidationFinding> = {}): ValidationFinding => ({
  id, ruleId, title: `Title of ${ruleId}`, citation, status, explanation: `${status} explanation of ${id}`,
  provenance: { elementIds: [`doc/par-${ruleId.split("-")[1]}`], focusNodeIri: `https://twin.example/Room/${id}`, shapeId: `shape-${ruleId}`, cacheStatus: "hit", targetCount: 4 },
  ...extra,
});

const SHACL: ValidationReport = {
  schemaVersion: "1.0", source: "evaluator", engine: "shacl", twinName: "campus.json", ruleSourceName: "MBO.rules.json",
  summary: { totalRules: 4, totalFindings: 6, pass: 1, fail: 1, needs_data: 1, not_applicable: 1, cacheHits: 3, llmGenerated: 1 },
  findings: [
    f("a1", "r-6-1", "fail", "§ 6 Abs. 1", { observed: "2.5 m", expected: "≥ 3 m" }), f("a2", "r-6-1", "pass", "§ 6 Abs. 1"),
    f("b1", "r-6-2", "pass", "§ 6 Abs. 2"),
    f("c1", "r-33-1", "needs_data", "§ 33 Abs. 1"), f("c2", "r-33-1", "pass", "§ 33 Abs. 1"),
    f("d1", "r-35-2", "not_applicable", "§ 35 Abs. 2"),
  ],
};

let host: HTMLDivElement;
let root: Root;
beforeEach(() => { host = document.createElement("div"); document.body.append(host); root = createRoot(host); window.localStorage.clear(); chart(true); });
afterEach(() => { act(() => root.unmount()); host.remove(); vi.unstubAllGlobals(); });

/** The overview is folded unless the reader opened it once. */
const chart = (overview: boolean) => window.localStorage.setItem("odos.complianceView.v1", JSON.stringify({ overview }));
const text = () => host.textContent ?? "";
const click = (el: Element | null | undefined) => { if (!el) throw new Error(`nothing to click in: ${text()}`); act(() => (el as HTMLElement).click()); };
const tile = (label: string) => [...host.querySelectorAll<HTMLButtonElement>(".cv-tile .insight-main")].find((b) => b.querySelector(".insight-text > span")!.textContent === label);
const rows = () => [...host.querySelectorAll<HTMLElement>(".cv-row")];
const rowTitles = () => rows().map((r) => r.querySelector(".cv-row-title")!.textContent);
const detail = () => host.querySelector(".cv-detail")?.textContent ?? "";
const button = (name: string) => [...host.querySelectorAll("button")].find((b) => (b.getAttribute("aria-label") ?? b.textContent ?? "").trim() === name);
const type = (el: HTMLInputElement | HTMLTextAreaElement | HTMLSelectElement, value: string) => act(() => {
  Object.getOwnPropertyDescriptor(Object.getPrototypeOf(el), "value")!.set!.call(el, value);
  el.dispatchEvent(new Event(el instanceof HTMLSelectElement ? "change" : "input", { bubbles: true }));
});

describe("SHACL results in the workspace", () => {
  it("counts rules (worst status per rule), says so, and never calls a share a compliance rate", () => {
    act(() => root.render(<RuleValidationResults report={SHACL} onBack={() => {}} />));
    expect(host.querySelector("h1")!.textContent).toBe("Compliance Analysis");
    expect([...host.querySelectorAll(".cv-tile")].map((t) => `${t.querySelector(".insight-text > span")!.textContent}=${t.querySelector("strong")!.textContent}`))
      .toEqual(["All rules=4", "Non-compliant=1", "Needs review=1", "Compliant=1", "Not applicable=1"]);
    expect(tile("All rules")!.textContent).toContain("from 6 findings");
    expect(text()).toContain("4 rules evaluated · 3 shapes reused · 1 newly generated");
    expect(text()).toContain("each rule shows the worst status of its findings (6 findings in all)");
    expect(host.querySelector("section[aria-label='Shares of the results']")).not.toBeNull(); // both denominators when n/a exists
    expect(host.querySelector(".cv-donut-center")!.textContent).toBe("4rules");
  });

  it("shows the selected rule with its findings as evidence, most severe first", () => {
    act(() => root.render(<RuleValidationResults report={SHACL} onBack={() => {}} />));
    expect(rowTitles()).toEqual(["Title of r-6-1", "Title of r-33-1", "Title of r-6-2", "Title of r-35-2"]);
    expect(rows()[0].getAttribute("aria-selected")).toBe("true");
    expect(detail()).toContain("Twin objects4 checked · 1 non-compliant");
    expect(rows().map((r) => r.querySelector(".cv-row-meta")!.firstChild!.textContent)).toEqual(["§ 6 Abs. 1 · 1 finding on 1 object", "§ 33 Abs. 1 · 4 objects checked", "§ 6 Abs. 2 · 4 objects checked", "§ 35 Abs. 2 · 4 objects checked"]);
    expect(host.querySelector(".cv-card")!.textContent).toContain("≥ 3 m"); // the SHACL expectation as reported, not a parsed bar
    expect(host.querySelector(".cv-threshold")).toBeNull(); // SHACL reports text: no threshold bar is forced onto it
    const evidence = host.querySelector(".cv-shacl-evidence")!;
    expect([...evidence.querySelectorAll("tbody tr")].map((tr) => tr.textContent)).toEqual(["Non-complianta12.5 m≥ 3 mfail explanation of a1", "Complianta2——pass explanation of a2"]);
  });

  it("filters by tile, donut segment and group bar, and the filters can be removed", () => {
    act(() => root.render(<RuleValidationResults report={SHACL} onBack={() => {}} />));
    click(tile("Compliant"));
    expect(rowTitles()).toEqual(["Title of r-6-2"]);
    expect(host.querySelector(".cv-tile.active")!.textContent).toContain("Compliant");
    // a donut segment filters too, and the same segment again shows all
    const seg = host.querySelector<SVGCircleElement>(".cv-seg.cv-fail")!;
    expect(seg.getAttribute("aria-label")).toBe("Non-compliant: 1 rule, 25.0 %. Show only these");
    act(() => { seg.dispatchEvent(new MouseEvent("click", { bubbles: true })); });
    expect(rowTitles()).toEqual(["Title of r-6-1"]);
    act(() => { host.querySelector(".cv-seg.cv-fail")!.dispatchEvent(new MouseEvent("click", { bubbles: true })); });
    expect(rows()).toHaveLength(4);
    // keyboard on a segment
    act(() => { host.querySelector(".cv-seg.cv-needs_data")!.dispatchEvent(new KeyboardEvent("keydown", { key: "Enter", bubbles: true })); });
    expect(rowTitles()).toEqual(["Title of r-33-1"]);
    click(button("Remove the filter Needs review"));
    expect(rows()).toHaveLength(4);
    // a group bar's label narrows to the paragraph, a segment to one status in it
    const label = (k: string) => [...host.querySelectorAll<HTMLButtonElement>(".cv-bar-label")].find((b) => b.textContent === k);
    expect([...host.querySelectorAll(".cv-bar-label")].map((b) => b.textContent)).toEqual(["§ 6", "§ 33", "§ 35"]); // most non-compliant first
    click(label("§ 6"));
    expect(rowTitles()).toEqual(["Title of r-6-1", "Title of r-6-2"]);
    click(host.querySelector('button[aria-label="§ 6: show the 1 compliant"]'));
    expect(rowTitles()).toEqual(["Title of r-6-2"]);
    click(button("Remove the filter § 6"));
    expect(rowTitles()).toEqual(["Title of r-6-2"]); // the status filter stays
  });

  it("searches, sorts, moves with the keyboard and says when nothing matches", () => {
    act(() => root.render(<RuleValidationResults report={SHACL} onBack={() => {}} />));
    type(host.querySelector<HTMLSelectElement>(".cv-sort select")!, "legal");
    expect(rowTitles()).toEqual(["Title of r-6-1", "Title of r-6-2", "Title of r-33-1", "Title of r-35-2"]);
    const list = host.querySelector<HTMLElement>(".cv-list")!;
    act(() => { list.dispatchEvent(new KeyboardEvent("keydown", { key: "ArrowDown", bubbles: true })); });
    expect(rows()[1].getAttribute("aria-selected")).toBe("true");
    expect(detail()).toContain("Title of r-6-2");
    act(() => { list.dispatchEvent(new KeyboardEvent("keydown", { key: "End", bubbles: true })); });
    expect(detail()).toContain("Title of r-35-2");
    expect(host.querySelector(".cv-counter")!.textContent).toBe("Rule 4 of 4");
    type(host.querySelector<HTMLInputElement>(".cv-search input")!, "§ 99");
    expect(rows()).toHaveLength(0);
    expect(text()).toContain("No rules match.");
    click(button("Show all rules"));
    expect(rows()).toHaveLength(4);
  });

  it("links to the provision and the rule only where a reference exists", () => {
    const openProvision = vi.fn();
    const openRule = vi.fn();
    act(() => root.render(<RuleValidationResults report={SHACL} onBack={() => {}}
      placeOf={(id) => (id === "doc/par-6" ? { label: "§ 6", paragraph: "§ 6" } : null)} onOpenProvision={openProvision}
      onOpenRule={openRule} canOpenRule={(id) => id === "r-6-1"} />));
    const links = () => [...host.querySelectorAll(".cv-link")].map((l) => l.textContent);
    expect(links()).toEqual(["Original provision§ 6 · in the Document View", "Extracted ruler-6-1 · in Rule Review"]);
    click(host.querySelectorAll(".cv-link")[0]);
    click(host.querySelectorAll(".cv-link")[1]);
    expect(openProvision).toHaveBeenCalledWith("doc/par-6");
    expect(openRule).toHaveBeenCalledWith("r-6-1");
    click(tile("Needs review")); // § 33: no element the Document View knows, a rule that is not the document's own
    expect(host.querySelector(".cv-links")).toBeNull();
  });

  it("keeps the reader's place: filter, group filter, search, sort and selection", () => {
    let place: ResultsPlace | null = null;
    act(() => root.render(<RuleValidationResults report={SHACL} onBack={() => {}} onPlaceChange={(p) => { place = p; }} />));
    click([...host.querySelectorAll(".cv-bar-label")].find((b) => b.textContent === "§ 6"));
    type(host.querySelector<HTMLSelectElement>(".cv-sort select")!, "rule");
    click(rows()[1]);
    expect(place).toMatchObject({ filter: "all", facet: { dim: "paragraph", key: "§ 6" }, sort: "rule", selectedId: "r-6-2" });
    act(() => root.unmount());
    root = createRoot(host);
    act(() => root.render(<RuleValidationResults report={SHACL} onBack={() => {}} initialPlace={place} />));
    expect(rowTitles()).toEqual(["Title of r-6-1", "Title of r-6-2"]);
    expect(detail()).toContain("Title of r-6-2");
    expect(host.querySelector(".om-filter-chip")!.textContent).toContain("§ 6");
  });

  it("goes back to the inputs, and shows no dashboard for a report without results", () => {
    const back = vi.fn();
    act(() => root.render(<RuleValidationResults report={{ ...SHACL, findings: [], summary: undefined }} onBack={back} />));
    expect(text()).toContain("No results to analyse.");
    expect(host.querySelector(".cv-tiles")).toBeNull();
    expect(host.querySelector(".cv-donut")).toBeNull();
    expect(host.querySelector(".cv-bench")).toBeNull();
    click(button("Validation inputs"));
    expect(back).toHaveBeenCalled();
  });
});

describe("layout: a foldable distribution, focus mode, names and titles in full", () => {
  const LONG = "Abstandsflächen sind so zu bemessen, dass sie auf dem Grundstück selbst liegen; sie dürfen auch auf öffentlichen Verkehrs-, Grün- und Wasserflächen liegen, jedoch nur bis zu deren Mitte, und zwar auch dann, wenn ein Nachbar dem nicht zustimmt.";
  const report: ValidationReport = { ...SHACL, ruleSourceName: "MBO-Campus-V2-Demo_MusterBauordnung.approved.rules.json",
    findings: SHACL.findings.map((x) => (x.id === "a1" ? { ...x, title: LONG } : x)) };

  it("folds the distribution to one line, keeps the tiles filtering, and remembers the choice", () => {
    act(() => root.render(<RuleValidationResults report={report} onBack={() => {}} />));
    const toggle = button("Hide chart")!;
    expect(toggle.getAttribute("aria-expanded")).toBe("true");
    expect(host.querySelector(".cv-donut")).not.toBeNull();
    click(toggle);
    expect(host.querySelector(".cv-donut")).toBeNull();
    expect(host.querySelector(".cv-bars")).toBeNull();
    expect(button("Show chart")!.getAttribute("aria-expanded")).toBe("false");
    expect(host.querySelectorAll(".cv-mini-bar > span")).toHaveLength(4); // the distribution stays visible as one thin bar
    click(tile("Compliant"));
    expect(rowTitles()).toEqual(["Title of r-6-2"]); // the tiles still filter
    expect(JSON.parse(window.localStorage.getItem("odos.complianceView.v1")!)).toMatchObject({ overview: false });
    act(() => root.unmount()); root = createRoot(host);
    act(() => root.render(<RuleValidationResults report={report} onBack={() => {}} />));
    expect(host.querySelector(".cv-donut")).toBeNull(); // folded again on the next visit
  });

  it("focus mode keeps the tiles, the filters, the list and the result, and Escape leaves it", () => {
    const places: ResultsPlace[] = [];
    act(() => root.render(<RuleValidationResults report={report} onBack={() => {}} onPlaceChange={(p) => places.push(p)} />));
    click(tile("Needs review"));
    click(button("Focus mode: only the list and the result"));
    expect(host.querySelector(".cv-context")).toBeNull();
    expect(host.querySelector(".cv-distribution")).toBeNull();
    expect(host.querySelector(".cv-focus-bar")!.textContent).toContain("SHACL · campus.json · MBO-Campus-V2-Demo_MusterBauordnung.approved.rules.json");
    expect(host.querySelector(".cv-tiles.compact")).not.toBeNull();
    expect(tile("Needs review")!.getAttribute("aria-pressed")).toBe("true");
    expect(rowTitles()).toEqual(["Title of r-33-1"]);
    expect(detail()).toContain("Accept"); // the review actions stay
    expect(places.at(-1)).toMatchObject({ focus: true, filter: "needs_data" });
    // Escape while typing in the search does not leave focus mode
    const search = host.querySelector<HTMLInputElement>(".cv-search input")!;
    act(() => { search.dispatchEvent(new KeyboardEvent("keydown", { key: "Escape", bubbles: true })); });
    expect(host.querySelector(".cv-focus-bar")).not.toBeNull();
    act(() => { window.dispatchEvent(new KeyboardEvent("keydown", { key: "Escape" })); });
    expect(host.querySelector(".cv-focus-bar")).toBeNull();
    expect(host.querySelector(".cv-context")).not.toBeNull();
    expect(rowTitles()).toEqual(["Title of r-33-1"]); // the filter survives
  });

  it("keeps an open comment with the result it was written for when a search or a filter selects another one", () => {
    const places: { comments: Record<string, string> }[] = [];
    act(() => root.render(<RuleValidationResults report={report} onBack={() => {}} onPlaceChange={(p) => places.push(p)} />));
    const first = host.querySelector(".cv-detail h2")!.textContent;
    const search = host.querySelector<HTMLInputElement>('input[type="search"]')!;
    click(button("Comment"));
    type(host.querySelector<HTMLTextAreaElement>("#vr-comment")!, "Ask the operator");
    expect(Object.values(places[places.length - 1].comments)).toEqual(["Ask the operator"]); // leaving the page now does not lose it
    type(search, "r-33-1");
    expect(host.querySelector(".cv-detail h2")!.textContent).not.toBe(first);
    expect(host.querySelector("#vr-comment")).toBeNull();
    expect(host.querySelector(".cv-review")!.textContent).not.toContain("Ask the operator");
    type(search, "");
    click(rows().find((r) => r.querySelector(".cv-row-title")!.getAttribute("title") === first)!);
    expect(host.querySelector(".cv-review")!.textContent).toContain("Comment: Ask the operator");
    // a comment that is cancelled is not kept
    click(button("Comment"));
    type(host.querySelector<HTMLTextAreaElement>("#vr-comment")!, "Something else");
    click(button("Cancel"));
    expect(Object.values(places[places.length - 1].comments)).toEqual(["Ask the operator"]);
  });

  it("counts the undecided findings of a SHACL run as findings: a rule can have several", () => {
    const why = "No language model is configured";
    const open = (id: string, rule: string): ValidationFinding => ({ ...f(id, rule, "needs_data", "§ 1"), explanation: why });
    const undecided: ValidationReport = { schemaVersion: "1.0", source: "evaluator", twinName: "t.json", ruleSourceName: "r.json", findings: [open("1", "r-1"), open("2", "r-1"), { ...open("3", "r-2"), explanation: "Other" }] };
    act(() => root.render(<RuleValidationResults report={undecided} onBack={() => {}} />));
    expect(text()).toContain(`2 of 3 findings give the same reason: ${why}`);
    expect(host.querySelector(".cv-list-meta [role=status]")!.textContent).toBe("2 of 2 rules");
  });

  it("opens in focus mode again when the place says so", () => {
    act(() => root.render(<RuleValidationResults report={report} onBack={() => {}} initialPlace={{ filter: "all", selectedId: "", decisions: {}, comments: {}, focus: true }} />));
    expect(host.querySelector(".cv-focus-bar")).not.toBeNull();
    click(button("Exit focus mode"));
    expect(host.querySelector(".cv-focus-bar")).toBeNull();
  });

  it("breaks file names at their separators and shows a long rule title in full", () => {
    act(() => root.render(<RuleValidationResults report={report} onBack={() => {}} />));
    const source = host.querySelector(".cv-run dd .cv-name")!;
    expect(source.textContent).toBe("MBO-Campus-V2-Demo_MusterBauordnung.approved.rules.json");
    expect(source.querySelectorAll("wbr").length).toBe(7); // after MBO- Campus- V2- Demo_ MusterBauordnung. approved. rules.
    expect(source.getAttribute("title")).toBe(report.ruleSourceName);
    const title = host.querySelector(".cv-detail h2")!;
    expect(title.textContent).toBe(LONG); // no "Show more": the heading is never clamped
    expect(title.className).toContain("cv-title-long");
    expect(host.querySelector(".cv-detail h2 .cv-clamp-toggle")).toBeNull();
    expect(rows()[0].querySelector(".cv-row-title")!.getAttribute("title")).toBe(LONG);
  });

  it("formats counts the same way everywhere and names results that are not counted", () => {
    const many: ValidationReport = { schemaVersion: "1.0", source: "evaluator", engine: "ruml", twinName: "t.json", ruleSourceName: "r.json",
      findings: Array.from({ length: 1205 }, (_, i) => f(`x${i}`, `r-${i % 3}`, i % 2 ? "pass" : "not_applicable", "§ 1")) };
    act(() => root.render(<RuleValidationResults report={many} onBack={() => {}} uncounted={{ count: 97, what: "recommendation and permission results" }} />));
    expect(tile("All results")!.textContent).toContain("1,205");
    expect(tile("All results")!.textContent).toContain("3 rules · 1,205 objects");
    expect(host.querySelector(".cv-donut-center")!.textContent).toBe("1,205results");
    expect(host.querySelector(".cv-list-meta [role=status]")!.textContent).toBe("1,205 of 1,205 results");
    expect(text()).toContain("Of all 1,205 results");
    expect(text()).toContain("97 recommendation and permission results of the run are not counted here");
    expect(text()).toContain("1,205 results reported by the engine");
  });
});

describe("a finding that reports the checked object itself", () => {
  const object = "https://twin.example/Room/a1";
  const report: ValidationReport = { ...SHACL, summary: undefined, findings: [f("a1", "r-6-1", "fail", "§ 6 Abs. 1", { observed: object, expected: "at least one door" })] };

  it("is not presented as a measured value", () => {
    act(() => root.render(<RuleValidationResults report={report} onBack={() => {}} />));
    expect([...host.querySelectorAll(".cv-card small")].map((c) => c.textContent)).toEqual(["Requirement"]); // no card "Observed: https://…"
    expect(host.querySelector(".cv-why")!.textContent).toContain("a1: no value reported");
    expect([...host.querySelectorAll(".cv-shacl-evidence tbody td")].map((c) => c.textContent)).toContain("—");
  });
});

describe("a run in which nothing could be decided", () => {
  const open = (id: string, explanation: string) => f(id, `r-${id}`, "needs_data", "§ 1", { explanation });

  it("is said once above the results, with the reason most of them give", () => {
    expect(undecidedRun([open("1", "no model"), open("2", "no model"), open("3", "other")])).toEqual({ reason: "no model", count: 2 });
    expect(undecidedRun([open("1", "no model"), open("2", "no model"), f("3", "r-3", "pass", "§ 1")])).toBeNull(); // something was decided
    expect(undecidedRun([open("1", "a"), open("2", "b"), open("3", "c")])).toBeNull(); // no common reason
    expect(undecidedRun([])).toBeNull();
  });
});

describe("the configuration step", () => {
  const pick = async (label: string, file: File) => {
    const input = host.querySelector<HTMLInputElement>(`input[aria-label="${label}"]`)!;
    Object.defineProperty(input, "files", { value: [file], configurable: true });
    await act(async () => { input.dispatchEvent(new Event("change", { bubbles: true })); });
    await act(async () => { await Promise.resolve(); });
  };
  const marks = () => [...host.querySelectorAll(".cv-step-mark")].map((m) => m.getAttribute("aria-label"));

  it("shows each input's state, runs SHACL with progress and a stop, and reports a failure", async () => {
    vi.stubGlobal("fetch", vi.fn(async () => new Response("{}", { status: 200 })));
    let fail: (e: Error) => void = () => {};
    const run = vi.fn((_twin: File, _rules: File | null, onStatus?: (s: string) => void, onStarted?: (id: string) => void) => new Promise<void>((_, reject) => {
      onStatus?.("rule 2 of 9"); onStarted?.("val-1"); fail = reject;
    }));
    act(() => root.render(<DigitalTwinValidation documentName="MBO.pdf" onBack={() => {}} onRunValidation={run} onCheckResult={async () => {}} />));
    expect(marks()).toEqual(["Step 1: ready", "Step 2: to do", "Step 3: ready"]);
    expect(button("Run Validation")!.disabled).toBe(true);
    expect(text()).toContain("Choose a digital twin (step 2) to run the validation.");
    await pick("Digital twin JSON file", new File(["{}"], "campus.json"));
    expect(marks()).toEqual(["Step 1: ready", "Step 2: ready", "Step 3: ready"]);
    expect(host.querySelector(".twin-upload")!.classList.contains("cv-hidden")).toBe(true); // the drop zone steps aside
    expect(text()).toContain("campus.json");
    await act(async () => { button("Run Validation")!.click(); });
    expect(text()).toContain("Running 08C Digital Twin validation (rule 2 of 9)…");
    expect(button("Stop Validation")).toBeDefined();
    expect(button("Remove file")!.disabled).toBe(true);
    await act(async () => { fail(new Error("The validation service is not reachable.")); });
    expect(host.querySelector(".alert.error")!.textContent).toBe("The validation service is not reachable.");
    expect(text()).not.toContain("Running 08C");
  });

  it("marks a broken twin file and offers the last results only for unchanged inputs", async () => {
    const open = vi.fn();
    act(() => root.render(<DigitalTwinValidation documentName="MBO.pdf" onBack={() => {}} lastResults={{ label: "SHACL · campus.json · MBO.rules.json", open }} />));
    expect(text()).toContain("Results of your last validation are still available.");
    click(button("Open results"));
    expect(open).toHaveBeenCalled();
    await pick("Digital twin JSON file", new File(["{ not json"], "broken.json"));
    expect(marks()[1]).toBe("Step 2: needs attention");
    expect(host.querySelector(".alert.error")).not.toBeNull();
    expect(text()).not.toContain("Results of your last validation"); // the inputs changed: those results are not theirs
  });
});
