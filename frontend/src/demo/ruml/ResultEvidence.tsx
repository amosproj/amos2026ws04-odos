// The explanation panel of a result: "Why this result?" in four steps (does the rule apply, which data, what was checked,
// the result), from steps that evidence.ts (RUML) or shaclWhy.ts (SHACL) derived from the engine's own result.
import type { StepTone, WhyStep } from "./evidence";

const SYMBOL: Record<StepTone, string> = { ok: "✓", bad: "×", unknown: "?", skip: "–", neutral: "•" };
const Mark = ({ tone }: { tone: StepTone }) => <span className={`cv-mark cv-tone-${tone}`} aria-hidden="true">{SYMBOL[tone]}</span>;

// ── "Why this result?" ─────────────────────────────────────────────────────────────────────────────────────────────

const STEP_LABEL: Record<WhyStep["key"], string> = { applies: "Applies?", data: "Data", check: "Checked", outcome: "Result" };

export function WhyThisResult({ steps }: { steps: WhyStep[] }) {
  return (
    <section className="cv-why" aria-label="Why this result?">
      <h4 className="cv-why-title">Why this result?</h4>
      <ol className="cv-why-steps">
        {steps.map((s) => (
          <li key={s.key} className={`cv-why-step cv-tone-${s.tone}`}>
            <Mark tone={s.tone} />
            <div>
              <small className="cv-why-kicker">{STEP_LABEL[s.key]}</small>
              <strong>{s.title}</strong>
              {s.lines.length > 0 && <ul>{s.lines.map((l, i) => <li key={i}>{l}</li>)}</ul>}
            </div>
          </li>
        ))}
      </ol>
    </section>
  );
}
