
import { useEffect, useMemo, useState, type ReactNode } from "react";
import "./rule-validation-results.css";

export type ValidationStatus =
  | "pass"
  | "fail"
  | "needs_data"
  | "not_applicable";

export type ValidationFinding = {
  id: string;
  ruleId: string;
  title: string;
  citation?: string;
  status: ValidationStatus;
  explanation: string;
  observed?: string;
  expected?: string;
  /** Where the finding comes from (backend `FindingProvenance`): legal source elements and the twin object. */
  provenance?: { pdfPages?: number[]; elementIds?: string[]; focusNodeIri?: string | null; resultPath?: string | null; shapeId?: string | null } | null;
};

export type ValidationReport = {
  schemaVersion: "1.0";
  source: "demo" | "evaluator";
  /** The validation engine of an evaluator report (only RUML reports real results so far). */
  engine?: "ruml";
  twinName: string;
  ruleSourceName: string;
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
};

/** One row of the results: a sample (demo report) or a finding of a validation engine (evaluator report). */
type Item = DemoItem & { finding?: ValidationFinding };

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

export function RuleValidationResults({
  report,
  header,
  initialPlace,
  onPlaceChange,
  onBack,
  banner,
  renderDetails,
}: {
  report: ValidationReport;
  header?: ReactNode;
  initialPlace?: ResultsPlace | null;
  onPlaceChange?: (place: ResultsPlace) => void;
  onBack: () => void;
  /** Engine-specific information about the run, shown above the findings (evaluator reports). */
  banner?: ReactNode;
  /** Engine-specific evidence of one finding, shown below its assessment (evaluator reports). */
  renderDetails?: (finding: ValidationFinding) => ReactNode;
}) {
  const evaluator = report.source === "evaluator";
  // a demo report always shows the samples; an evaluator report only its own findings
  const items: Item[] = useMemo(() => (evaluator ? report.findings.map(findingItem) : demoItems), [evaluator, report]);
  const filters = useMemo(() => filtersFor(items, evaluator), [items, evaluator]);
  const [filter, setFilter] = useState<Filter>(
    initialPlace?.filter ?? (evaluator && !items.some(item => item.status === "needs_data") ? "all" : "needs_data")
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

  useEffect(() => {
    onPlaceChange?.({ filter, selectedId, decisions, comments });
    // the callback only stores the place; it is not a reason to run again
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [filter, selectedId, decisions, comments]);

  const visible = useMemo(
    () =>
      filter === "all"
        ? items
        : items.filter((item) => item.status === filter),
    [filter, items]
  );

  const index = Math.max(
    0,
    visible.findIndex((item) => item.id === selectedId)
  );

  const selected = visible[index];
  const total = items.length;
  const count = (status: ValidationStatus) => items.filter(item => item.status === status).length;
  const percent = (amount: number) => total ? `${(amount / total * 100).toFixed(1)}%` : "0%";
  const reviewed = items.filter(item => decisions[item.id] !== undefined).length;
  const decision = selected ? decisions[selected.id] : undefined;
  const currentComment = selected
    ? comments[selected.id]
    : undefined;

  function chooseFilter(next: Filter) {
    const shown =
      next === "all"
        ? items
        : items.filter((item) => item.status === next);

    setFilter(next);
    setSelectedId(shown[0]?.id ?? "");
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

          {evaluator ? banner : (
            <div className="vr-demo-label" role="status">
              DEMO / PLACEHOLDER — All counts and findings below
              are illustrative. No files have been evaluated.
            </div>
          )}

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

              <p className="vr-sidebar-note">
                {evaluator
                  ? "One finding per rule and twin object, as the validation engine reported it. Accept, reject and comments stay in this browser session."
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
                      </div>
                      {selected.finding
                        ? <p className="vr-finding-meta">{selected.finding.ruleId}{selected.finding.provenance?.elementIds?.length ? ` · source ${selected.finding.provenance.elementIds.join(", ")}` : ""}</p>
                        : <details className="vr-code"><summary>Rule JSON (demo)</summary><pre>{JSON.stringify(demoRuleJson(selected), null, 2)}</pre><small>Synthetic example; not the extracted Rule JSON.</small></details>}
                    </div>

                    <div className="vr-swap" aria-hidden="true">
                      ⇄
                    </div>

                    <div className="vr-comparison-column">
                      <h3>⬡ &nbsp; Digital Twin ({selected.finding ? "evaluated" : "detected"})</h3>
                      <div className={`vr-property-box${selected.finding ? " vr-property-text" : ""}`}>
                        <span>{selected.property}</span>
                        <strong>{selected.value}</strong>
                      </div>
                      {!selected.finding && <details className="vr-code"><summary>Digital Twin JSON (demo)</summary><pre>{JSON.stringify(demoTwinJson(selected), null, 2)}</pre><small>Synthetic example; the uploaded file has not been evaluated.</small></details>}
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
