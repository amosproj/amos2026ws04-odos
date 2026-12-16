
import { useEffect, useMemo, useRef, useState, type ReactNode } from "react";
import "./rule-validation-results.css";
import { DigitalTwinExplorer } from "./DigitalTwinExplorer";
import { getSavedValidationExplorer, type TwinExplorerSnapshot } from "./live";

export type ValidationStatus =
  | "pass"
  | "fail"
  | "needs_data"
  | "not_applicable";

export type FindingProvenance = {
  pdfPages?: number[];
  elementIds?: string[];
  focusNodeIri?: string | null;
  resultPath?: string | null;
  shapeId?: string | null;
  cacheStatus?: string | null;
  targetCount?: number | null;
};

export type ValidationSummary = {
  totalRules: number;
  totalFindings: number;
  pass: number;
  fail: number;
  needs_data: number;
  not_applicable: number;
  cacheHits: number;
  llmGenerated: number;
};

export type ValidationFinding = {
  id: string;
  ruleId: string;
  title: string;
  citation?: string | null;
  status: ValidationStatus;
  explanation: string;
  observed?: string | null;
  expected?: string | null;
  /** Where the finding comes from (backend `FindingProvenance`): legal source elements and the twin object. */
  provenance?: FindingProvenance | null;
};

export type ValidationReport = {
  schemaVersion: "1.0";
  source: "demo" | "evaluator";
  /** The validation engine of an evaluator report ("shacl" or "ruml"). */
  engine?: "ruml" | "shacl";
  twinName: string;
  ruleSourceName: string;
  summary?: ValidationSummary;
  findings: ValidationFinding[];
};

export function exampleValidationReport(
  twinName: string,
  ruleSourceName: string
): ValidationReport {
  return {
    schemaVersion: "1.0",
    source: "demo",
    twinName,
    ruleSourceName,
    findings: [],
  };
}

type Filter = "needs_data" | "fail" | "pass" | "not_applicable" | "all";
type DemoDecision = "accepted" | "rejected";

/** Where the reviewer was on the results, with the demo decisions and comments made there. */
export type ResultsPlace = {
  filter: Filter;
  selectedId: string;
  decisions: Record<string, DemoDecision>;
  comments: Record<string, string>;
};

type DemoItem = {
  id: string;
  status: ValidationStatus;
  citation: string;
  requirement: string;
  property: string;
  value: string;
  explanation: string;
  sourceLabel?: string;
  provenanceLabel?: string;
  findings?: ValidationFinding[];
};

/** One row of the results: a sample (demo report) or a finding of a validation engine (evaluator report). */
type Item = DemoItem & { finding?: ValidationFinding };

/** What an engine knows about a finding beyond the shared report: the twin object's name and the legal place. */
export type FindingInfo = { objectName?: string | null; place?: { label: string; paragraph: string } | null; explanation?: string };

/** Text clamped to a few lines, with a toggle when it is long. */
function Clamped({ text }: { text: string }) {
  const [open, setOpen] = useState(false);
  const long = text.length > 190;
  return (
    <>
      <div className={`vr-clamp${long && !open ? " vr-clamped" : ""}`}>{text}</div>
      {long && <button type="button" className="vr-clamp-toggle" onClick={() => setOpen(!open)}>{open ? "less" : "more"}</button>}
    </>
  );
}

const paragraphOrder = (p: string) => { const m = /(\d+)([a-z]?)/.exec(p); return m ? Number(m[1]) * 100 + (m[2] ? m[2].charCodeAt(0) - 96 : 0) : 1e9; };

function findingItem(finding: ValidationFinding): Item {
  return { id: finding.id, status: finding.status, citation: finding.citation ?? finding.ruleId,
    requirement: finding.expected ?? finding.title, property: finding.provenance?.focusNodeIri ?? "—",
    value: finding.observed ?? "—", explanation: finding.explanation, finding };
}

const examples: DemoItem[] = [
  {
    id: "R-024",
    status: "needs_data",
    citation: "§ 7, Abs. (1)",
    requirement:
      "Aufenthaltsräume müssen eine lichte Höhe von mindestens 2,40 m aufweisen.",
    property: "Raumhöhe (A101)",
    value: "2,65 m",
    explanation:
      "The parameter was found. Please confirm the mapping and interpretation.",
  },
  {
    id: "R-025",
    status: "needs_data",
    citation: "§ 6, Abs. (5)",
    requirement:
      "Die erforderliche Abstandsfläche muss mindestens 3,00 m betragen.",
    property: "Abstandsfläche (B102)",
    value: "3,20 m",
    explanation:
      "Example property matched. A reviewer must confirm applicability.",
  },
  {
    id: "R-026",
    status: "fail",
    citation: "§ 6, Abs. (5)",
    requirement:
      "Die Abstandsfläche muss mindestens 3,00 m betragen.",
    property: "Abstandsfläche (C103)",
    value: "2,50 m",
    explanation:
      "Example detected value is below the illustrative minimum.",
  },
  {
    id: "R-027",
    status: "pass",
    citation: "§ 7, Abs. (1)",
    requirement:
      "Die lichte Raumhöhe muss mindestens 2,40 m betragen.",
    property: "Raumhöhe (D104)",
    value: "2,75 m",
    explanation:
      "Example value satisfies the illustrative threshold.",
  },
];

const reviewTemplates = examples.filter(
  (item) => item.status === "needs_data"
);

export const demoItems: DemoItem[] = [
  ...Array.from({ length: 20 }, (_, i) => {
    const item = reviewTemplates[i % reviewTemplates.length];
    return {
      ...item,
      id: `R-${String(i + 100).padStart(3, "0")}`,
    };
  }),
  ...examples.filter((item) => item.status !== "needs_data"),
];

function filtersFor(items: Item[], evaluator: boolean): { key: Filter; label: string; count: number; symbol: string }[] {
  const count = (status: ValidationStatus) => items.filter(item => item.status === status).length;
  return [
    { key: "needs_data", label: "Needs review", count: count("needs_data"), symbol: "?" },
    { key: "fail", label: "Non-compliant", count: count("fail"), symbol: "×" },
    { key: "pass", label: "Compliant", count: count("pass"), symbol: "✓" },
    // only real results can be not applicable; the samples have none
    ...(evaluator && count("not_applicable") ? [{ key: "not_applicable" as const, label: "Not applicable", count: count("not_applicable"), symbol: "–" }] : []),
    { key: "all", label: "All rules", count: items.length, symbol: "▤" },
  ];
}

export function demoRuleJson(item: DemoItem) {
  const room = item.property.startsWith("Raumhöhe");
  return { id: item.id, type: "requirement", modality: "must", subject: room ? "room" : "setback_area",
    title: item.requirement, text: item.citation,
    require: { op: ">=", args: [{ fact: room ? "room.clear_height" : "setback_area.depth" }, { value: room ? 2.4 : 3, unit: "m" }] },
    review: { status: "draft", origin: "handwritten", notes: ["Synthetic UI example; no legal compliance assessment"] } };
}
export function demoTwinJson(item: DemoItem) {
  const room = item.property.startsWith("Raumhöhe");
  return { id: item.property.match(/\(([^)]+)\)/)?.[1] ?? item.id,
    type: room ? "room" : "setback_area", properties: {
      [room ? "clear_height" : "depth"]: { value: Number.parseFloat(item.value.replace(",", ".")), unit: "m" } } };
}

function statusLabel(status: ValidationStatus) {
  switch (status) {
    case "needs_data":
      return "Needs review";
    case "fail":
      return "Non-compliant";
    case "pass":
      return "Compliant";
    default:
      return "Not applicable";
  }
}

function shortIri(iri: string | null | undefined): string {
  if (!iri) return "";
  const hashIdx = iri.lastIndexOf("#");
  if (hashIdx >= 0 && hashIdx < iri.length - 1) return iri.slice(hashIdx + 1);
  const slashIdx = iri.lastIndexOf("/");
  return slashIdx >= 0 && slashIdx < iri.length - 1 ? iri.slice(slashIdx + 1) : iri;
}

function groupFindingsByRule(findings: ValidationFinding[]): Item[] {
  const rank: Record<ValidationStatus, number> = {
    fail: 3,
    needs_data: 2,
    pass: 1,
    not_applicable: 0,
  };
  const grouped = new Map<string, ValidationFinding[]>();
  for (const f of findings) {
    const key = f.ruleId || f.id;
    const list = grouped.get(key);
    if (list) list.push(f);
    else grouped.set(key, [f]);
  }

  return Array.from(grouped.entries()).map(([ruleId, list]) => {
    const sorted = [...list].sort((a, b) => rank[b.status] - rank[a.status]);
    const primary = sorted[0];
    const failCount = list.filter((x) => x.status === "fail").length;
    const prov = primary.provenance;

    const pages = prov?.pdfPages?.length ? `PDF p. ${prov.pdfPages.join(", ")}` : "";
    const elems = prov?.elementIds?.length ? prov.elementIds.join(", ") : "";
    const legalParts = [primary.citation, pages, elems].filter(Boolean);

    const engineParts: string[] = [];
    if (prov?.shapeId) engineParts.push(`SHACL (${prov.cacheStatus ?? "generated"})`);
    else if (prov?.cacheStatus) engineParts.push(prov.cacheStatus);
    if (typeof prov?.targetCount === "number" && prov.targetCount > 0) {
      engineParts.push(`${prov.targetCount} twin entities checked`);
    }

    let valueText: string;
    if (failCount > 1) {
      valueText = `${failCount} non-compliant elements`;
    } else if (primary.observed) {
      valueText = primary.observed;
    } else if (primary.status === "pass") {
      valueText = "Compliant";
    } else if (primary.status === "not_applicable") {
      valueText = "Not applicable";
    } else {
      valueText = "Review required";
    }

    return {
      id: ruleId,
      status: primary.status,
      citation: primary.citation || ruleId,
      requirement: primary.title,
      property: primary.expected || shortIri(prov?.resultPath) || ruleId,
      value: valueText,
      explanation:
        failCount > 1
          ? `${failCount} Digital Twin elements violated this rule. Example: ${primary.explanation}`
          : primary.explanation,
      sourceLabel: legalParts.join(" · ") || ruleId,
      provenanceLabel: engineParts.join(" · ") || (primary.status === "not_applicable" ? "Triage skip" : "LLM / Evaluator"),
      findings: list,
      finding: primary,
    };
  });
}

export function RuleValidationResults({
  report,
  header,
  initialPlace,
  onPlaceChange,
  onBack,
  savedReports,
  activeReportId,
  onSelectReport,
  banner,
  renderDetails,
  describe,
  cardExtras,
}: {
  report: ValidationReport;
  header?: ReactNode;
  initialPlace?: ResultsPlace | null;
  onPlaceChange?: (place: ResultsPlace) => void;
  onBack: () => void;
  savedReports?: { validationId: string; createdAt: string; twinName: string; ruleSourceName: string }[];
  activeReportId?: string | null;
  onSelectReport?: (validationId: string) => void | Promise<void>;
  /** Engine-specific information about the run, shown above the findings (evaluator reports). */
  banner?: ReactNode;
  /** Engine-specific evidence of one finding, shown below its assessment (evaluator reports). */
  renderDetails?: (finding: ValidationFinding) => ReactNode;
  /** Engine-specific name and legal place of a finding, for its title, the search and the paragraph filter. */
  describe?: (finding: ValidationFinding) => FindingInfo;
  /** Engine-specific content for the two cards of a finding: the required and the actual value of its comparison. */
  cardExtras?: (finding: ValidationFinding) => { requirement?: ReactNode; twin?: ReactNode };
}) {
  const evaluator = report.source === "evaluator";
  const isRuml = evaluator && report.engine === "ruml";
  const isShacl = evaluator && !isRuml;
  // Demo shows samples; RUML shows per-finding items; SHACL groups findings by ruleId (1 item = 1 rule).
  const items: Item[] = useMemo(
    () => (!evaluator ? demoItems : isRuml ? report.findings.map(findingItem) : groupFindingsByRule(report.findings)),
    [evaluator, isRuml, report]
  );
  const filters = useMemo(() => filtersFor(items, evaluator), [items, evaluator]);
  const [filter, setFilter] = useState<Filter>(
    initialPlace?.filter ?? (isShacl ? "all" : evaluator && !items.some(item => item.status === "needs_data") ? "all" : "needs_data")
  );
  const [selectedId, setSelectedId] = useState(
    initialPlace?.selectedId ?? items.find(item => filter === "all" || item.status === filter)?.id ?? ""
  );

  // UI-only decisions. Nothing is sent to the backend.
  const [decisions, setDecisions] = useState<
    Record<string, DemoDecision>
  >(initialPlace?.decisions ?? {});

  const [editing, setEditing] = useState(false);
  const [comments, setComments] = useState<
    Record<string, string>
  >(initialPlace?.comments ?? {});

  const [draftComment, setDraftComment] = useState("");
  const [explorerOpen, setExplorerOpen] = useState(false);
  const [explorerRuleId, setExplorerRuleId] = useState<string | null>(null);
  const [explorerData, setExplorerData] = useState<TwinExplorerSnapshot | null>(null);
  const [explorerLoading, setExplorerLoading] = useState(false);
  const [explorerError, setExplorerError] = useState<string | null>(null);

  useEffect(() => {
    setExplorerData(null);
    setExplorerOpen(false);
    setExplorerError(null);
  }, [activeReportId, report]);

  async function openExplorer(ruleId: string | null = null) {
    const reportId = activeReportId ?? savedReports?.[0]?.validationId ?? null;
    if (!reportId) {
      setExplorerError("No saved report ID available for Digital Twin Explorer.");
      return;
    }
    setExplorerRuleId(ruleId);
    setExplorerError(null);
    if (explorerData) {
      setExplorerOpen(true);
      return;
    }
    setExplorerLoading(true);
    try {
      const snap = await getSavedValidationExplorer(reportId);
      setExplorerData(snap);
      setExplorerOpen(true);
    } catch (e) {
      setExplorerError(e instanceof Error ? e.message : String(e));
    } finally {
      setExplorerLoading(false);
    }
  }

  useEffect(() => {
    onPlaceChange?.({ filter, selectedId, decisions, comments });
    // the callback only stores the place; it is not a reason to run again
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [filter, selectedId, decisions, comments]);

  const [query, setQuery] = useState("");
  const [paragraph, setParagraph] = useState("");
  const info = useMemo(() => {
    const out = new Map<string, FindingInfo & { search: string }>();
    for (const item of items) {
      const f = item.finding;
      const d = f && describe ? describe(f) : {};
      const search = [f?.ruleId, d.place?.label, f?.provenance?.focusNodeIri, d.objectName, f?.title, item.citation]
        .filter(Boolean).join(" ").toLowerCase();
      out.set(item.id, { ...d, search });
    }
    return out;
  }, [items, describe]);
  const paragraphs = useMemo(() => [...new Set([...info.values()].map((d) => d.place?.paragraph).filter((p): p is string => !!p))]
    .sort((a, b) => paragraphOrder(a) - paragraphOrder(b) || a.localeCompare(b)), [info]);
  const matches = (item: Item) => {
    const d = info.get(item.id);
    if (paragraph && d?.place?.paragraph !== paragraph) return false;
    // "§ 6" or "Art. 5" in the search means that paragraph exactly, not every text that contains a 6
    let rest = query.trim().toLowerCase();
    const legal = /(§|art\.?)\s*(\d+[a-z]?)/.exec(rest);
    if (legal) {
      const wanted = `${legal[1] === "§" ? "§" : "art."} ${legal[2]}`;
      if (d?.place?.paragraph.toLowerCase() !== wanted) return false;
      rest = rest.replace(legal[0], " ");
    }
    const words = rest.split(/\s+/).filter(Boolean);
    return words.every((w) => d?.search.includes(w));
  };

  const visible = useMemo(
    () => items.filter((item) => (filter === "all" || item.status === filter) && matches(item)),
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [filter, items, query, paragraph, info]
  );

  // the selected finding is always one of the visible ones: every panel below shows this one finding
  const found = visible.findIndex((item) => item.id === selectedId);
  const index = Math.max(0, found);
  const selected = visible[index];
  useEffect(() => {
    if (selected && selected.id !== selectedId) setSelectedId(selected.id);
  }, [selected, selectedId]);
  const reviewTop = useRef<HTMLElement | null>(null);
  const listRef = useRef<HTMLDivElement | null>(null);
  useEffect(() => {
    // keep the selected row in view in the list, and the top of the finding in view after a change
    listRef.current?.querySelector<HTMLElement>(".vr-finding-row-active")?.scrollIntoView?.({ block: "nearest" });
    const top = reviewTop.current?.getBoundingClientRect().top;
    if (top !== undefined && top < 0) reviewTop.current?.scrollIntoView?.({ block: "start", behavior: "smooth" });
  }, [selected?.id]);
  const total = items.length;
  const count = (status: ValidationStatus) => items.filter(item => item.status === status).length;
  const percent = (amount: number) => total ? `${(amount / total * 100).toFixed(1)}%` : "0%";
  const reviewed = items.filter(item => decisions[item.id] !== undefined).length;
  const decision = selected ? decisions[selected.id] : undefined;
  const extras = (selected?.finding && cardExtras?.(selected.finding)) || {};
  const currentComment = selected
    ? comments[selected.id]
    : undefined;

  function chooseFilter(next: Filter) {
    const shown = items.filter((item) => (next === "all" || item.status === next) && matches(item));

    setFilter(next);
    setSelectedId(shown[0]?.id ?? "");
    setEditing(false);
    setDraftComment("");
  }

  function goToItem(nextIndex: number) {
    const item = visible[nextIndex];
    if (!item) return;
    selectItem(item.id);
  }

  function selectItem(id: string) {
    setSelectedId(id);
    setEditing(false);
    setDraftComment("");
  }

  function chooseDecision(next: DemoDecision) {
    if (!selected) return;

    setDecisions((previous) => ({
      ...previous,
      [selected.id]: next,
    }));

    setEditing(false);
  }

  function saveComment() {
    if (!selected) return;

    setComments((previous) => ({
      ...previous,
      [selected.id]: draftComment,
    }));

    setEditing(false);
  }

  return (
    <main className={`workspace vr-shell${evaluator ? " vr-compact" : ""}`}>
      {header}
      <div className="vr-page">
        <div className="vr-content">
          {/* Title and document metadata */}
          <section className="vr-intro">
            <div className="vr-intro-copy">
              <h1>
                <span className="vr-shield">⬡</span>
                Compliance Validation Results
                <span className="vr-twin-tag">with Digital Twin</span>
              </h1>
              <p>
                Review extracted legal requirements against
                detected Digital Twin properties.
              </p>
            </div>

            <div className="vr-source-cards">
              <div className="vr-source-card">
                <span className="vr-source-icon">▤</span>
                <div>
                  <strong>{evaluator ? "Rule source" : "Demo legal document"}</strong>
                  <small>{report.ruleSourceName}</small>
                </div>
              </div>

              <div className="vr-source-card">
                <span className="vr-source-icon">⬡</span>
                <div>
                  <strong>Digital Twin</strong>
                  <small>{report.twinName}</small>
                </div>
              </div>
            </div>
          </section>

          {isShacl ? (
            <div className="vr-demo-label" role="status" style={{ display: "flex", alignItems: "center", justifyContent: "space-between", gap: "1rem", flexWrap: "wrap" }}>
              <span>
                LIVE 08C EVALUATION — {report.summary ? `${report.summary.totalRules} rules evaluated · ${report.summary.cacheHits} SHACL cache hits · ${report.summary.llmGenerated} newly synthesized` : `${total} rules evaluated`}.
              </span>
              <div style={{ display: "inline-flex", alignItems: "center", gap: "0.75rem", flexWrap: "wrap" }}>
                {(activeReportId || (savedReports && savedReports.length > 0)) && (
                  <button
                    type="button"
                    className="btn small"
                    disabled={explorerLoading}
                    onClick={() => (explorerOpen ? setExplorerOpen(false) : void openExplorer(null))}
                  >
                    {explorerLoading ? "Loading Twin…" : explorerOpen ? "← Rule View" : "Explore Digital Twin"}
                  </button>
                )}
                {savedReports && savedReports.length > 0 && onSelectReport && (
                  <label style={{ display: "inline-flex", alignItems: "center", gap: "0.5rem", fontSize: "0.85rem" }}>
                    <span>Saved report:</span>
                    <select
                      aria-label="Select saved validation report"
                      value={activeReportId ?? savedReports[0].validationId}
                      onChange={(e) => onSelectReport(e.target.value)}
                      style={{ padding: "0.2rem 0.45rem", borderRadius: "4px" }}
                    >
                      {savedReports.map((item) => (
                        <option key={item.validationId} value={item.validationId}>
                          {item.twinName} · {item.ruleSourceName} ({item.createdAt.replace("T", " ").slice(0, 19)})
                        </option>
                      ))}
                    </select>
                  </label>
                )}
              </div>
            </div>
          ) : evaluator ? banner : (
            <div className="vr-demo-label" role="status">
              DEMO / PLACEHOLDER — All counts and findings below
              are illustrative. No files have been evaluated.
            </div>
          )}

          {explorerError && (
            <p className="alert error" role="alert" style={{ margin: "0.5rem 0" }}>
              {explorerError}
            </p>
          )}

          {explorerOpen && explorerData ? (
            <DigitalTwinExplorer
              snapshot={explorerData}
              initialRuleId={explorerRuleId}
              onBackToRules={() => setExplorerOpen(false)}
              onJumpToRule={(rid) => {
                setFilter("all");
                setSelectedId(rid);
                setExplorerOpen(false);
              }}
            />
          ) : (
          <>
          {/* Leon's summary bar */}
          <section className="vr-summary" aria-label={evaluator ? "Validation summary" : "Demo summary"}>
            <div className="vr-total">
              <div className="vr-donut" aria-hidden="true" style={{ background: total ? `conic-gradient(#2c8a61 0 ${count("pass") / total * 100}%, #c24a52 ${count("pass") / total * 100}% ${(count("pass") + count("fail")) / total * 100}%, #d2a33a ${(count("pass") + count("fail")) / total * 100}% ${(count("pass") + count("fail") + count("needs_data")) / total * 100}%, #9aa3ad ${(count("pass") + count("fail") + count("needs_data")) / total * 100}% 100%)` : undefined }} />
              <div>
                <strong>{total}</strong>
                <span>{evaluator ? "Findings" : "Rules"}</span>
              </div>
            </div>

            <div className="vr-metric">
              <span className="vr-round vr-green">✓</span>
              <div>
                <strong>{count("pass")}</strong>
                <span>Compliant</span>
                <small title={`of all ${total} findings`}>{percent(count("pass"))}</small>
              </div>
            </div>

            <div className="vr-metric">
              <span className="vr-round vr-red">×</span>
              <div>
                <strong>{count("fail")}</strong>
                <span>Non-compliant</span>
                <small title={`of all ${total} findings`}>{percent(count("fail"))}</small>
              </div>
            </div>

            <div className="vr-metric vr-needs-metric">
              <span className="vr-round vr-yellow">?</span>
              <div>
                <strong>{count("needs_data")}</strong>
                <span>Needs review</span>
                <small title={`of all ${total} findings`}>{percent(count("needs_data"))}</small>
              </div>
            </div>

            <button
              className="vr-main-button"
              type="button"
              onClick={() => chooseFilter("needs_data")}
            >
              Review {count("needs_data")} items →
            </button>
          </section>
          {evaluator && count("not_applicable") > 0 && <ResultShares total={total} count={count} />}

          {/* Sidebar + detailed rule */}
          <div className="vr-layout">
            <aside className="vr-sidebar">
              <h2>▥ &nbsp; Validation Overview</h2>

              <div className="vr-filters">
                {filters.map((item) => (
                  <button
                    key={item.key}
                    type="button"
                    className={`vr-filter ${
                      filter === item.key ? "vr-filter-active" : ""
                    }`}
                    onClick={() => chooseFilter(item.key)}
                    aria-pressed={filter === item.key}
                  >
                    <span
                      className={`vr-filter-symbol vr-${item.key}`}
                    >
                      {item.symbol}
                    </span>
                    <span>{item.label}</span>
                    <strong>{item.count}</strong>
                  </button>
                ))}
              </div>

              {evaluator && (
                <div className="vr-finder">
                  <label className="vr-search">
                    <span>Search findings</span>
                    <input type="search" value={query} placeholder="Rule ID, § 6, object name…" onChange={(e) => setQuery(e.target.value)} />
                  </label>
                  {paragraphs.length > 1 && (
                    <label className="vr-search">
                      <span>Legal paragraph</span>
                      <select value={paragraph} onChange={(e) => setParagraph(e.target.value)}>
                        <option value="">All paragraphs</option>
                        {paragraphs.map((p) => <option key={p} value={p}>{p}</option>)}
                      </select>
                    </label>
                  )}
                  <div className="vr-finding-count" role="status">{visible.length} of {items.length} findings</div>
                  <div className="vr-finding-list" ref={listRef} role="listbox" aria-label="Findings">
                    {visible.map((item) => {
                      const d = info.get(item.id);
                      return (
                        <button key={item.id} type="button" role="option" aria-selected={item.id === selected?.id}
                          className={`vr-finding-row${item.id === selected?.id ? " vr-finding-row-active" : ""}`} onClick={() => selectItem(item.id)}>
                          <span className={`vr-dot vr-${item.status}`} aria-label={statusLabel(item.status)} />
                          <span className="vr-finding-row-text">
                            <strong>{d?.place?.label ?? item.citation}</strong> <small>{item.finding?.ruleId}</small>
                            <span>{d?.objectName ?? item.finding?.provenance?.focusNodeIri ?? item.property}</span>
                          </span>
                        </button>
                      );
                    })}
                  </div>
                </div>
              )}

              <p className="vr-sidebar-note">
                {isShacl
                  ? `Showing ${total} rules grouped from ${report.findings.length} Digital Twin findings (${count("not_applicable")} not applicable).`
                  : evaluator
                    ? "One finding per rule and twin object, as the validation engine reported it. Accept, reject and comments stay in this browser session."
                    : "Sample findings are available for exploring the interface. Counts are calculated from the sample findings."}
              </p>
            </aside>

            <section className="vr-review" ref={reviewTop}>
              <div className="vr-review-top">
                <div className="vr-navigation">
                  <button
                    type="button"
                    onClick={() => goToItem(index - 1)}
                    disabled={index === 0}
                    aria-label="Previous rule"
                  >
                    ‹
                  </button>
                  <button
                    type="button"
                    onClick={() => goToItem(index + 1)}
                    disabled={index >= visible.length - 1}
                    aria-label="Next rule"
                  >
                    ›
                  </button>
                  <span>
                    {visible.length ? index + 1 : 0} of{" "}
                    {visible.length}
                  </span>
                  {selected && (
                    <span className={`vr-status vr-${selected.status}`}>
                      ● {statusLabel(selected.status)}
                    </span>
                  )}
                </div>

                {selected && (
                  <span className="vr-citation">
                    {selected.finding
                      ? `${info.get(selected.id)?.place?.label ?? selected.citation} · ${selected.finding.ruleId}`
                      : `${selected.id} · ${selected.citation}`}
                  </span>
                )}
              </div>

              {selected ? (
                <>
                  <div className="vr-comparison">
                    <div className="vr-comparison-column">
                      <h3>▤ &nbsp; Requirement (from law)</h3>
                      <div className="vr-requirement-box">
                        {selected.finding ? <Clamped key={selected.id} text={selected.requirement} /> : selected.requirement}
                        {isShacl && selected.sourceLabel && (
                          <div style={{ marginTop: "0.5rem", fontSize: "0.82rem", opacity: 0.8 }}>
                            <strong>Source:</strong> {selected.sourceLabel}
                          </div>
                        )}
                        {isRuml && selected.finding && extras.requirement}
                      </div>
                      {isShacl ? (
                        <details className="vr-code">
                          <summary>Provenance & Rule Details</summary>
                          <pre>{JSON.stringify({ ruleId: selected.id, source: selected.sourceLabel, engine: selected.provenanceLabel, findingsCount: selected.findings?.length ?? 1 }, null, 2)}</pre>
                        </details>
                      ) : selected.finding ? (
                        <p className="vr-finding-meta">{info.get(selected.id)?.place?.label ? `${info.get(selected.id)!.place!.label} · ` : ""}rule {selected.finding.ruleId}</p>
                      ) : (
                        <details className="vr-code"><summary>Rule JSON (demo)</summary><pre>{JSON.stringify(demoRuleJson(selected), null, 2)}</pre><small>Synthetic example; not the extracted Rule JSON.</small></details>
                      )}
                    </div>

                    {!evaluator && (
                      <div className="vr-swap" aria-hidden="true">
                        ⇄
                      </div>
                    )}

                    <div className="vr-comparison-column">
                      <h3>⬡ &nbsp; Digital Twin ({isRuml ? "evaluated" : "detected"})</h3>
                      {isRuml && selected.finding ? (
                        <div className="vr-property-box vr-property-text">
                          <strong>{info.get(selected.id)?.objectName ?? selected.property}</strong>
                          <span>{selected.property}</span>
                          {extras.twin}
                        </div>
                      ) : (
                        <div className="vr-property-box">
                          <span>{selected.property}</span>
                          <strong>{selected.value}</strong>
                          {isShacl && selected.provenanceLabel && (
                            <small style={{ display: "block", marginTop: "0.35rem", opacity: 0.78 }}>
                              Method: {selected.provenanceLabel}
                            </small>
                          )}
                          {isShacl &&
                            (activeReportId || (savedReports && savedReports.length > 0)) &&
                            (selected.findings?.[0]?.provenance?.targetCount ?? 0) > 0 && (
                              <button
                                type="button"
                                className="btn small"
                                style={{ marginTop: "0.55rem" }}
                                disabled={explorerLoading}
                                onClick={() => void openExplorer(selected.id)}
                              >
                                Inspect {selected.findings?.[0]?.provenance?.targetCount} matched entities in Digital Twin →
                              </button>
                            )}
                        </div>
                      )}
                      {isShacl ? (
                        <details className="vr-code">
                          <summary>
                            Twin Evidence ({selected.findings?.length ?? 1} {(selected.findings?.length ?? 1) === 1 ? "finding" : "findings"})
                          </summary>
                          <pre>
                            {JSON.stringify(
                              (selected.findings ?? []).map((f) => ({
                                status: f.status,
                                element: shortIri(f.provenance?.focusNodeIri) || f.provenance?.focusNodeIri || null,
                                observed: f.observed ?? null,
                                expected: f.expected ?? null,
                                explanation: f.explanation,
                              })),
                              null,
                              2
                            )}
                          </pre>
                        </details>
                      ) : !selected.finding ? (
                        <details className="vr-code"><summary>Digital Twin JSON (demo)</summary><pre>{JSON.stringify(demoTwinJson(selected), null, 2)}</pre><small>Synthetic example; the uploaded file has not been evaluated.</small></details>
                      ) : null}
                    </div>
                  </div>

                  <div className={`vr-assessment vr-${selected.status}`}>
                    <span className="vr-assessment-symbol">
                      {selected.status === "pass"
                        ? "✓"
                        : selected.status === "fail"
                          ? "×"
                          : selected.status === "not_applicable"
                            ? "–"
                            : "?"}
                    </span>
                    <div>
                      <strong>{statusLabel(selected.status)}</strong>
                      <p>{(selected.finding && info.get(selected.id)?.explanation) || selected.explanation}</p>
                    </div>
                  </div>

                  {selected.finding && renderDetails?.(selected.finding)}

                  {decision && (
                    <p className="vr-local-message" role="status">
                      {evaluator ? "Review decision" : "Demo decision"}: {decision}. This change
                      exists only in this browser session.
                    </p>
                  )}

                  {currentComment && (
                    <p className="vr-local-message">
                      {evaluator ? "Review comment" : "Demo comment"}: {currentComment}
                    </p>
                  )}

                  <div className="vr-actions">
                    <button
                      className="vr-accept"
                      type="button"
                      onClick={() => chooseDecision("accepted")}
                    >
                      ✓ &nbsp; Accept
                    </button>
                    <button
                      className="vr-reject"
                      type="button"
                      onClick={() => chooseDecision("rejected")}
                    >
                      × &nbsp; Reject
                    </button>
                    <button
                      className="vr-edit"
                      type="button"
                      onClick={() => {
                        setDraftComment(
                          comments[selected.id] ?? ""
                        );
                        setEditing((previous) => !previous);
                      }}
                    >
                      ▢ &nbsp; Edit / Comment
                    </button>
                  </div>

                  {editing && (
                    <div className="vr-comment-panel">
                      <label htmlFor="vr-comment">
                        Demo review comment
                      </label>
                      <textarea
                        id="vr-comment"
                        rows={3}
                        value={draftComment}
                        onChange={(event) =>
                          setDraftComment(event.target.value)
                        }
                        placeholder="Enter a sample review note..."
                      />
                      <div className="vr-comment-actions">
                        <button
                          type="button"
                          onClick={saveComment}
                        >
                          Keep comment locally
                        </button>
                        <button
                          type="button"
                          onClick={() => setEditing(false)}
                        >
                          Cancel
                        </button>
                      </div>
                    </div>
                  )}
                </>
              ) : (
                <div className="vr-empty">
                  {evaluator ? "No findings in this category." : "No sample findings in this category."}
                </div>
              )}
            </section>
          </div>
          </>
          )}
        </div>

        {/* Mockup footer */}
        <footer className="vr-footer">
          <button
            type="button"
            className="vr-back"
            onClick={onBack}
          >
            ← Back to Validation Upload
          </button>

          <div className="vr-progress">
            <span>{reviewed} / {total} reviewed</span>
            <div className="vr-progress-track">
              <div className="vr-progress-fill" style={{ width: percent(reviewed) }} />
            </div>
            <strong>{percent(reviewed)}</strong>
          </div>

          <button
            className="vr-save"
            type="button"
            disabled
            title="Saving requires backend integration"
          >
            ✓ &nbsp; Save Results
          </button>
        </footer>
      </div>
    </main>
  );
}

/** The result distribution twice, each with its denominator named: over all findings, and over the findings whose rule
 *  applies (not applicable left out). A not-applicable finding is a decided result, not a pass, so a compliance share is
 *  never shown without saying what it is a share of; the counts themselves are the ones above, unchanged. */
export function ResultShares({ total, count }: { total: number; count: (status: ValidationStatus) => number }) {
  const notApplicable = count("not_applicable");
  const applies = total - notApplicable;
  const share = (n: number, of: number) => (of ? `${(n / of * 100).toFixed(1)} %` : "–");
  const parts = (of: number) => [
    `${share(count("pass"), of)} compliant`, `${share(count("fail"), of)} non-compliant`, `${share(count("needs_data"), of)} needs review`,
  ];
  return (
    <section className="vr-shares" aria-label="Result distribution">
      <p><span className="vr-shares-base">Of all {total} findings</span>
        <span>{[...parts(total), `${share(notApplicable, total)} not applicable`].join(" · ")}</span></p>
      <p><span className="vr-shares-base">Of the {applies} findings whose rule applies</span>
        <span>{parts(applies).join(" · ")}</span>
        <small>not applicable ({notApplicable}) left out</small></p>
    </section>
  );
}
