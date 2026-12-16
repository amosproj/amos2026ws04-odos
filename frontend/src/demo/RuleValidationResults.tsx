
import { useEffect, useMemo, useState, type ReactNode } from "react";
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
  provenance?: FindingProvenance | null;
};

export type ValidationReport = {
  schemaVersion: "1.0";
  source: "demo" | "evaluator";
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

type Filter = "needs_data" | "fail" | "pass" | "all";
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

const filters: {
  key: Filter;
  label: string;
  count: number;
  symbol: string;
}[] = [
  {
    key: "needs_data",
    label: "Needs review",
    count: demoItems.filter(item => item.status === "needs_data").length,
    symbol: "?",
  },
  {
    key: "fail",
    label: "Non-compliant",
    count: demoItems.filter(item => item.status === "fail").length,
    symbol: "×",
  },
  {
    key: "pass",
    label: "Compliant",
    count: demoItems.filter(item => item.status === "pass").length,
    symbol: "✓",
  },
  {
    key: "all",
    label: "All rules",
    count: demoItems.length,
    symbol: "▤",
  },
];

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

function groupFindingsByRule(findings: ValidationFinding[]): DemoItem[] {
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
}: {
  report: ValidationReport;
  header?: ReactNode;
  initialPlace?: ResultsPlace | null;
  onPlaceChange?: (place: ResultsPlace) => void;
  onBack: () => void;
  savedReports?: { validationId: string; createdAt: string; twinName: string; ruleSourceName: string }[];
  activeReportId?: string | null;
  onSelectReport?: (validationId: string) => void | Promise<void>;
}) {
  const isLive = report.source === "evaluator";
  const activeItems = useMemo<DemoItem[]>(() => {
    if (!isLive) return demoItems;
    return groupFindingsByRule(report.findings);
  }, [isLive, report.findings]);

  const activeFilters = useMemo(
    () =>
      isLive
        ? [
            { key: "needs_data" as Filter, label: "Needs review", count: activeItems.filter((i) => i.status === "needs_data").length, symbol: "?" },
            { key: "fail" as Filter, label: "Non-compliant", count: activeItems.filter((i) => i.status === "fail").length, symbol: "×" },
            { key: "pass" as Filter, label: "Compliant", count: activeItems.filter((i) => i.status === "pass").length, symbol: "✓" },
            { key: "all" as Filter, label: "All rules", count: activeItems.length, symbol: "▤" },
          ]
        : filters,
    [isLive, activeItems]
  );

  const [filter, setFilter] = useState<Filter>(
    initialPlace?.filter ?? (isLive ? "all" : "needs_data")
  );
  const [selectedId, setSelectedId] = useState(
    initialPlace?.selectedId ?? activeItems[0]?.id ?? ""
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

  const visible = useMemo(
    () =>
      filter === "all"
        ? activeItems
        : activeItems.filter((item) => item.status === filter),
    [filter, activeItems]
  );

  const index = Math.max(
    0,
    visible.findIndex((item) => item.id === selectedId)
  );

  const selected = visible[index];
  const total = activeItems.length;
  const count = (status: ValidationStatus) => activeItems.filter(item => item.status === status).length;
  const percent = (amount: number) => total ? `${(amount / total * 100).toFixed(1)}%` : "0%";
  const reviewed = activeItems.filter(item => decisions[item.id] !== undefined).length;
  const decision = selected ? decisions[selected.id] : undefined;
  const currentComment = selected
    ? comments[selected.id]
    : undefined;

  function chooseFilter(next: Filter) {
    const items =
      next === "all"
        ? activeItems
        : activeItems.filter((item) => item.status === next);

    setFilter(next);
    setSelectedId(items[0]?.id ?? "");
    setEditing(false);
    setDraftComment("");
  }

  function goToItem(nextIndex: number) {
    const item = visible[nextIndex];
    if (!item) return;
    setSelectedId(item.id);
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
    <main className="workspace vr-shell">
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
                  <strong>{isLive ? "Rule source" : "Demo legal document"}</strong>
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

          {isLive ? (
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
          ) : (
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
          <section className="vr-summary" aria-label="Demo summary">
            <div className="vr-total">
              <div className="vr-donut" aria-hidden="true" style={{ background: `conic-gradient(#2c8a61 0 ${count("pass") / total * 100}%, #c24a52 ${count("pass") / total * 100}% ${(count("pass") + count("fail")) / total * 100}%, #d2a33a ${(count("pass") + count("fail")) / total * 100}% 100%)` }} />
              <div>
                <strong>{total}</strong>
                <span>Rules</span>
              </div>
            </div>

            <div className="vr-metric">
              <span className="vr-round vr-green">✓</span>
              <div>
                <strong>{count("pass")}</strong>
                <span>Compliant</span>
                <small>{percent(count("pass"))}</small>
              </div>
            </div>

            <div className="vr-metric">
              <span className="vr-round vr-red">×</span>
              <div>
                <strong>{count("fail")}</strong>
                <span>Non-compliant</span>
                <small>{percent(count("fail"))}</small>
              </div>
            </div>

            <div className="vr-metric vr-needs-metric">
              <span className="vr-round vr-yellow">?</span>
              <div>
                <strong>{count("needs_data")}</strong>
                <span>Needs review</span>
                <small>{percent(count("needs_data"))}</small>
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

          {/* Sidebar + detailed rule */}
          <div className="vr-layout">
            <aside className="vr-sidebar">
              <h2>▥ &nbsp; Validation Overview</h2>

              <div className="vr-filters">
                {activeFilters.map((item) => (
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

              <p className="vr-sidebar-note">
                {isLive
                  ? `Showing ${total} rules grouped from ${report.findings.length} Digital Twin findings (${count("not_applicable")} not applicable).`
                  : "Sample findings are available for exploring the interface. Counts are calculated from the sample findings."}
              </p>
            </aside>

            <section className="vr-review">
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
                    {selected.id} · {selected.citation}
                  </span>
                )}
              </div>

              {selected ? (
                <>
                  <div className="vr-comparison">
                    <div className="vr-comparison-column">
                      <h3>▤ &nbsp; Requirement (from law)</h3>
                      <div className="vr-requirement-box">
                        {selected.requirement}
                        {isLive && selected.sourceLabel && (
                          <div style={{ marginTop: "0.5rem", fontSize: "0.82rem", opacity: 0.8 }}>
                            <strong>Source:</strong> {selected.sourceLabel}
                          </div>
                        )}
                      </div>
                      {isLive ? (
                        <details className="vr-code">
                          <summary>Provenance & Rule Details</summary>
                          <pre>{JSON.stringify({ ruleId: selected.id, source: selected.sourceLabel, engine: selected.provenanceLabel, findingsCount: selected.findings?.length ?? 1 }, null, 2)}</pre>
                        </details>
                      ) : (
                        <details className="vr-code"><summary>Rule JSON (demo)</summary><pre>{JSON.stringify(demoRuleJson(selected), null, 2)}</pre><small>Synthetic example; not the extracted Rule JSON.</small></details>
                      )}
                    </div>

                    <div className="vr-swap" aria-hidden="true">
                      ⇄
                    </div>

                    <div className="vr-comparison-column">
                      <h3>⬡ &nbsp; Digital Twin (detected)</h3>
                      <div className="vr-property-box">
                        <span>{selected.property}</span>
                        <strong>{selected.value}</strong>
                        {isLive && selected.provenanceLabel && (
                          <small style={{ display: "block", marginTop: "0.35rem", opacity: 0.78 }}>
                            Method: {selected.provenanceLabel}
                          </small>
                        )}
                        {isLive &&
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
                      {isLive ? (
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
                      ) : (
                        <details className="vr-code"><summary>Digital Twin JSON (demo)</summary><pre>{JSON.stringify(demoTwinJson(selected), null, 2)}</pre><small>Synthetic example; the uploaded file has not been evaluated.</small></details>
                      )}
                    </div>
                  </div>

                  <div className={`vr-assessment vr-${selected.status}`}>
                    <span className="vr-assessment-symbol">
                      {selected.status === "pass"
                        ? "✓"
                        : selected.status === "fail"
                          ? "×"
                          : "?"}
                    </span>
                    <div>
                      <strong>{statusLabel(selected.status)}</strong>
                      <p>{selected.explanation}</p>
                    </div>
                  </div>

                  {decision && (
                    <p className="vr-local-message" role="status">
                      Demo decision: {decision}. This change
                      exists only in this browser session.
                    </p>
                  )}

                  {currentComment && (
                    <p className="vr-local-message">
                      Demo comment: {currentComment}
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
                  No sample findings in this category.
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
