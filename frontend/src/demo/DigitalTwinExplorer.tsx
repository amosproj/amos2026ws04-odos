import { useMemo, useState } from "react";
import type { TwinExplorerEntity, TwinExplorerSnapshot } from "./live";

interface DigitalTwinExplorerProps {
  snapshot: TwinExplorerSnapshot;
  initialRuleId?: string | null;
  onBackToRules: () => void;
  onJumpToRule?: (ruleId: string) => void;
}

export function DigitalTwinExplorer({
  snapshot,
  initialRuleId,
  onBackToRules,
  onJumpToRule,
}: DigitalTwinExplorerProps) {
  const [ruleFilter, setRuleFilter] = useState<string>(initialRuleId ?? "all");
  const [classFilter, setClassFilter] = useState<string>("all");
  const [statusFilter, setStatusFilter] = useState<"all" | "fail" | "pass" | "unchecked">("all");
  const [search, setSearch] = useState("");
  const [selectedIri, setSelectedIri] = useState<string>("");

  const filtered = useMemo(() => {
    const q = search.trim().toLowerCase();
    return snapshot.entities.filter((e) => {
      if (classFilter !== "all" && e.classLabel !== classFilter) return false;
      if (ruleFilter !== "all") {
        const matchRule = e.ruleChecks.find((c) => c.ruleId === ruleFilter);
        if (!matchRule) return false;
        if (statusFilter === "fail" && matchRule.status !== "fail") return false;
        if (statusFilter === "pass" && matchRule.status !== "pass") return false;
      } else if (statusFilter !== "all" && e.status !== statusFilter) {
        return false;
      }
      if (!q) return true;
      return (
        e.label.toLowerCase().includes(q) ||
        e.shortId.toLowerCase().includes(q) ||
        e.classLabel.toLowerCase().includes(q) ||
        e.properties.some((p) => p.key.toLowerCase().includes(q) || p.value.toLowerCase().includes(q))
      );
    });
  }, [snapshot.entities, classFilter, ruleFilter, statusFilter, search]);

  const selected: TwinExplorerEntity | undefined = useMemo(() => {
    return filtered.find((e) => e.iri === selectedIri) ?? filtered[0];
  }, [filtered, selectedIri]);

  const highlightedKeys = useMemo(() => {
    const set = new Set<string>();
    if (!selected) return set;
    for (const c of selected.ruleChecks) {
      if (c.resultPath) set.add(c.resultPath.toLowerCase());
      if (c.expected) {
        for (const tok of c.expected.toLowerCase().split(/[^a-z0-9_]+/)) {
          if (tok.length >= 4) set.add(tok);
        }
      }
    }
    return set;
  }, [selected]);

  const isHighlightedProp = (key: string): boolean => {
    const lower = key.toLowerCase();
    const local = lower.includes(":") ? lower.split(":").pop() ?? lower : lower;
    if (highlightedKeys.has(local)) return true;
    for (const k of highlightedKeys) {
      if (local.includes(k) || k.includes(local)) return true;
    }
    return false;
  };

  return (
    <section
      aria-label="Digital Twin Explorer"
      style={{
        display: "flex",
        flexDirection: "column",
        gap: "1rem",
      }}
    >
      {/* Top toolbar */}
      <div
        style={{
          display: "flex",
          flexWrap: "wrap",
          alignItems: "center",
          justifyContent: "space-between",
          gap: "0.75rem",
          padding: "0.75rem 1rem",
          borderRadius: "10px",
          background: "rgba(255,255,255,0.04)",
          border: "1px solid rgba(255,255,255,0.12)",
        }}
      >
        <div style={{ display: "flex", flexWrap: "wrap", alignItems: "center", gap: "0.6rem" }}>
          <button type="button" className="btn small" onClick={onBackToRules}>
            ← Back to Rule Results
          </button>
          <strong>Digital Twin Explorer</strong>
          <span style={{ opacity: 0.75, fontSize: "0.88rem" }}>
            {snapshot.twinName} · showing {filtered.length} / {snapshot.totalEntities} entities
          </span>
        </div>

        <div style={{ display: "flex", flexWrap: "wrap", alignItems: "center", gap: "0.5rem" }}>
          <input
            type="search"
            placeholder="Search entity or property…"
            value={search}
            onChange={(e) => setSearch(e.target.value)}
            style={{ padding: "0.35rem 0.6rem", borderRadius: "6px", minWidth: "180px" }}
          />
          <select
            aria-label="Filter by rule"
            value={ruleFilter}
            onChange={(e) => setRuleFilter(e.target.value)}
            style={{ padding: "0.35rem 0.5rem", borderRadius: "6px", maxWidth: "240px" }}
          >
            <option value="all">All rules ({snapshot.checkedRules.length} active)</option>
            {snapshot.checkedRules.map((r) => (
              <option key={r.ruleId} value={r.ruleId}>
                {r.ruleId} (✓{r.passCount} / ×{r.failCount})
              </option>
            ))}
          </select>
          <select
            aria-label="Filter by class"
            value={classFilter}
            onChange={(e) => setClassFilter(e.target.value)}
            style={{ padding: "0.35rem 0.5rem", borderRadius: "6px" }}
          >
            <option value="all">All classes ({snapshot.classes.length})</option>
            {snapshot.classes.map((c) => (
              <option key={c.classLabel} value={c.classLabel}>
                {c.classLabel} ({c.count})
              </option>
            ))}
          </select>
          <select
            aria-label="Filter by status"
            value={statusFilter}
            onChange={(e) => setStatusFilter(e.target.value as "all" | "fail" | "pass" | "unchecked")}
            style={{ padding: "0.35rem 0.5rem", borderRadius: "6px" }}
          >
            <option value="all">All statuses</option>
            <option value="fail">Non-compliant (×)</option>
            <option value="pass">Compliant (✓)</option>
            <option value="unchecked">Unchecked</option>
          </select>
        </div>
      </div>

      {/* Left / Right split pane */}
      <div
        style={{
          display: "grid",
          gridTemplateColumns: "minmax(260px, 340px) 1fr",
          gap: "1rem",
          alignItems: "start",
        }}
      >
        {/* Left: entity list */}
        <div
          style={{
            maxHeight: "68vh",
            overflowY: "auto",
            borderRadius: "10px",
            border: "1px solid rgba(255,255,255,0.12)",
            background: "rgba(255,255,255,0.02)",
          }}
        >
          {filtered.length === 0 ? (
            <p style={{ padding: "1rem", opacity: 0.75 }}>No Digital Twin entities match the current filter.</p>
          ) : (
            filtered.map((e) => {
              const isSelected = selected?.iri === e.iri;
              const ruleMatch = ruleFilter !== "all" ? e.ruleChecks.find((c) => c.ruleId === ruleFilter) : null;
              const badgeStatus = ruleMatch ? ruleMatch.status : e.status;
              const badgeColor =
                badgeStatus === "fail" ? "#c24a52" : badgeStatus === "pass" ? "#2c8a61" : "#7c8594";
              const badgeSymbol = badgeStatus === "fail" ? "×" : badgeStatus === "pass" ? "✓" : "•";
              return (
                <button
                  key={e.iri}
                  type="button"
                  onClick={() => setSelectedIri(e.iri)}
                  style={{
                    width: "100%",
                    textAlign: "left",
                    display: "flex",
                    alignItems: "center",
                    justifyContent: "space-between",
                    gap: "0.5rem",
                    padding: "0.6rem 0.8rem",
                    border: "none",
                    borderBottom: "1px solid rgba(255,255,255,0.07)",
                    background: isSelected ? "rgba(44, 138, 97, 0.18)" : "transparent",
                    color: "inherit",
                    cursor: "pointer",
                  }}
                >
                  <div style={{ minWidth: 0 }}>
                    <div style={{ fontWeight: 600, fontSize: "0.9rem", overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }}>
                      {e.label}
                    </div>
                    <div style={{ fontSize: "0.78rem", opacity: 0.72 }}>
                      {e.classLabel} · {e.shortId}
                    </div>
                  </div>
                  <span
                    style={{
                      flexShrink: 0,
                      display: "inline-flex",
                      alignItems: "center",
                      justifyContent: "center",
                      width: "22px",
                      height: "22px",
                      borderRadius: "50%",
                      background: badgeColor,
                      color: "#fff",
                      fontSize: "0.8rem",
                      fontWeight: 700,
                    }}
                    title={badgeStatus}
                  >
                    {badgeSymbol}
                  </span>
                </button>
              );
            })
          )}
        </div>

        {/* Right: selected entity details */}
        <div
          style={{
            borderRadius: "10px",
            border: "1px solid rgba(255,255,255,0.12)",
            background: "rgba(255,255,255,0.02)",
            padding: "1rem 1.25rem",
            maxHeight: "68vh",
            overflowY: "auto",
          }}
        >
          {!selected ? (
            <p style={{ opacity: 0.75 }}>Select a Digital Twin entity on the left to inspect its properties and matched rules.</p>
          ) : (
            <div style={{ display: "flex", flexDirection: "column", gap: "1rem" }}>
              <div>
                <h2 style={{ margin: 0, fontSize: "1.15rem" }}>{selected.label}</h2>
                <div style={{ fontSize: "0.82rem", opacity: 0.75, marginTop: "0.25rem", wordBreak: "break-all" }}>
                  <strong>Class:</strong> {selected.classLabel} · <strong>IRI:</strong> {selected.iri}
                </div>
              </div>

              {/* Matched / Checked Rules */}
              <div>
                <h3 style={{ margin: "0 0 0.5rem", fontSize: "0.95rem" }}>
                  Checked Rules ({selected.ruleChecks.length})
                </h3>
                {selected.ruleChecks.length === 0 ? (
                  <p style={{ margin: 0, fontSize: "0.88rem", opacity: 0.7 }}>
                    No deterministic SHACL rules targeted this entity in this run.
                  </p>
                ) : (
                  <div style={{ display: "flex", flexDirection: "column", gap: "0.5rem" }}>
                    {selected.ruleChecks.map((c, idx) => (
                      <div
                        key={`${c.ruleId}-${idx}`}
                        style={{
                          padding: "0.65rem 0.85rem",
                          borderRadius: "8px",
                          border: `1px solid ${c.status === "fail" ? "rgba(194,74,82,0.5)" : "rgba(44,138,97,0.5)"}`,
                          background: c.status === "fail" ? "rgba(194,74,82,0.1)" : "rgba(44,138,97,0.1)",
                        }}
                      >
                        <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", gap: "0.5rem" }}>
                          <strong>
                            {c.status === "fail" ? "× Non-compliant" : "✓ Compliant"} · {c.ruleId}
                            {c.citation ? ` (${c.citation})` : ""}
                          </strong>
                          {onJumpToRule && (
                            <button type="button" className="btn small" onClick={() => onJumpToRule(c.ruleId)}>
                              Open Rule →
                            </button>
                          )}
                        </div>
                        <div style={{ fontSize: "0.86rem", marginTop: "0.25rem" }}>{c.title}</div>
                        <div style={{ fontSize: "0.82rem", opacity: 0.85, marginTop: "0.25rem" }}>
                          {c.expected && <span><strong>Expected:</strong> {c.expected} · </span>}
                          {c.observed && <span><strong>Observed:</strong> {c.observed} · </span>}
                          <span>{c.explanation}</span>
                        </div>
                      </div>
                    ))}
                  </div>
                )}
              </div>

              {/* Raw Digital Twin Properties */}
              <div>
                <h3 style={{ margin: "0 0 0.5rem", fontSize: "0.95rem" }}>
                  Digital Twin Properties ({selected.properties.length})
                </h3>
                <table style={{ width: "100%", borderCollapse: "collapse", fontSize: "0.84rem" }}>
                  <thead>
                    <tr style={{ borderBottom: "1px solid rgba(255,255,255,0.15)", textAlign: "left" }}>
                      <th style={{ padding: "0.4rem 0.5rem" }}>Property</th>
                      <th style={{ padding: "0.4rem 0.5rem" }}>Value</th>
                    </tr>
                  </thead>
                  <tbody>
                    {selected.properties.map((p, idx) => {
                      const hi = isHighlightedProp(p.key);
                      return (
                        <tr
                          key={`${p.key}-${idx}`}
                          style={{
                            borderBottom: "1px solid rgba(255,255,255,0.06)",
                            background: hi ? "rgba(210, 163, 58, 0.16)" : "transparent",
                          }}
                        >
                          <td style={{ padding: "0.35rem 0.5rem", fontFamily: "monospace", fontWeight: hi ? 700 : 400 }}>
                            {p.key}
                          </td>
                          <td style={{ padding: "0.35rem 0.5rem", wordBreak: "break-word" }}>{p.value}</td>
                        </tr>
                      );
                    })}
                  </tbody>
                </table>
              </div>
            </div>
          )}
        </div>
      </div>
    </section>
  );
}
