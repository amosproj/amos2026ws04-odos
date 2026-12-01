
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
};

export type ValidationReport = {
  schemaVersion: "1.0";
  source: "demo" | "evaluator";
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

const demoItems: DemoItem[] = [
  ...Array.from({ length: 20 }, (_, i) => {
    const item = reviewTemplates[i % reviewTemplates.length];
    return {
      ...item,
      id: `R-${String(i + 24).padStart(3, "0")}`,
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
    count: 20,
    symbol: "?",
  },
  {
    key: "fail",
    label: "Non-compliant",
    count: 12,
    symbol: "×",
  },
  {
    key: "pass",
    label: "Compliant",
    count: 118,
    symbol: "✓",
  },
  {
    key: "all",
    label: "All rules",
    count: 142,
    symbol: "▤",
  },
];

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
}: {
  report: ValidationReport;
  header?: ReactNode;
  initialPlace?: ResultsPlace | null;
  onPlaceChange?: (place: ResultsPlace) => void;
  onBack: () => void;
}) {
  const [filter, setFilter] = useState<Filter>(
    initialPlace?.filter ?? "needs_data"
  );
  const [selectedId, setSelectedId] = useState(
    initialPlace?.selectedId ?? "R-024"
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
        ? demoItems
        : demoItems.filter((item) => item.status === filter),
    [filter]
  );

  const index = Math.max(
    0,
    visible.findIndex((item) => item.id === selectedId)
  );

  const selected = visible[index];
  const decision = selected ? decisions[selected.id] : undefined;
  const currentComment = selected
    ? comments[selected.id]
    : undefined;

  function chooseFilter(next: Filter) {
    const items =
      next === "all"
        ? demoItems
        : demoItems.filter((item) => item.status === next);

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
                  <strong>Demo legal document</strong>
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

          <div className="vr-demo-label" role="status">
            DEMO / PLACEHOLDER — All counts and findings below
            are illustrative. No files have been evaluated.
          </div>

          {/* Leon's summary bar */}
          <section className="vr-summary" aria-label="Demo summary">
            <div className="vr-total">
              <div className="vr-donut" aria-hidden="true" />
              <div>
                <strong>142</strong>
                <span>Rules</span>
              </div>
            </div>

            <div className="vr-metric">
              <span className="vr-round vr-green">✓</span>
              <div>
                <strong>118</strong>
                <span>Compliant</span>
                <small>83.1%</small>
              </div>
            </div>

            <div className="vr-metric">
              <span className="vr-round vr-red">×</span>
              <div>
                <strong>12</strong>
                <span>Non-compliant</span>
                <small>8.5%</small>
              </div>
            </div>

            <div className="vr-metric vr-needs-metric">
              <span className="vr-round vr-yellow">?</span>
              <div>
                <strong>8</strong>
                <span>Needs review</span>
                <small>5.6%</small>
              </div>
            </div>

            <button
              className="vr-main-button"
              type="button"
              onClick={() => chooseFilter("needs_data")}
            >
              Review 20 items →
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
                Sample findings are available for exploring
                the interface. Counts reproduce the mockup.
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
                    </div>

                    <div className="vr-swap" aria-hidden="true">
                      ⇄
                    </div>

                    <div className="vr-comparison-column">
                      <h3>⬡ &nbsp; Digital Twin (detected)</h3>
                      <div className="vr-property-box">
                        <span>{selected.property}</span>
                        <strong>{selected.value}</strong>
                      </div>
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
            <span>122 / 142 validated</span>
            <div className="vr-progress-track">
              <div className="vr-progress-fill" />
            </div>
            <strong>86%</strong>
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
