import { useEffect, useRef } from "react";
import { Icon } from "./Icon";

export type WorkflowStep = "document" | "definitions" | "extraction" | "review" | "validation";

const STEPS: Array<{ id: WorkflowStep; label: string }> = [
  { id: "document", label: "Document" },
  { id: "definitions", label: "Ontology Mapping" },
  { id: "extraction", label: "Rule Extraction" },
  { id: "review", label: "Rule Review" },
  { id: "validation", label: "Compliance Validation" },
];

/** The five steps of the workflow. Selecting a step only navigates; a step listed in `unavailable` is disabled and says why.
 *  The steps before the current one are done, and "Rule Extraction" is also done wherever it is seen from once rules exist
 *  (`extracted`). */
export function WorkflowSteps({ current, onSelect, unavailable = {}, extracted = false, visited, completed }: {
  current: WorkflowStep;
  onSelect: (step: WorkflowStep) => void;
  unavailable?: Partial<Record<WorkflowStep, string>>;
  extracted?: boolean;
  visited?: WorkflowStep[];
  completed?: WorkflowStep[];
}) {
  const at = STEPS.findIndex((s) => s.id === current);
  const nav = useRef<HTMLElement>(null);
  // on a narrow screen the steps scroll sideways: start with the current one in view
  useEffect(() => {
    const box = nav.current, step = box?.querySelector<HTMLElement>(".rex-step.current");
    if (!box || !step) return;
    const b = box.getBoundingClientRect(), s = step.getBoundingClientRect();
    box.scrollLeft += s.left + s.width / 2 - b.left - b.width / 2;
  }, [current]);
  return (
    <nav ref={nav} className="rex-steps" aria-label="Document workflow">
      <ol>
        {STEPS.map((s, i) => {
          const done = completed ? completed.includes(s.id) : i < at || (s.id === "extraction" && extracted);
          const state = i === at ? "current" : done ? "done" : visited?.includes(s.id) ? "visited" : "upcoming";
          const reason = i === at ? undefined : unavailable[s.id];
          // the first step keeps the name it has always had as the way back
          const back = s.id === "document" && i !== at ? "Back to Document Review" : undefined;
          return (
            <li key={s.id} className={`rex-step ${state}`} aria-current={i === at ? "step" : undefined} title={reason}>
              <button type="button" className="rex-step-link" disabled={!!reason} aria-label={back} title={reason ?? back}
                      onClick={() => { if (i !== at) onSelect(s.id); }}>
                <span className="rex-step-circle">{state === "done" ? <Icon name="check" size={16} /> : i + 1}</span>
                <span className="rex-step-label">{s.label}</span>
              </button>
            </li>
          );
        })}
      </ol>
    </nav>
  );
}
