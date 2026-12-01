import { useState } from "react";
import { Icon } from "../components/Icon";
import { WorkflowHeader } from "../components/WorkflowHeader";
import { WorkflowSteps, type WorkflowStep } from "../components/WorkflowSteps";
import { Dialog, HelpContent } from "./RuleReview";
import "./rule-extraction.css";

const NEEDS_RULES = "Available once rules have been extracted";

/** Rule Review and Compliance Validation work on extracted rules; without any they cannot be opened. */
export const stepsWithoutRules = (hasRules: boolean): Partial<Record<WorkflowStep, string>> =>
  hasRules ? {} : { review: NEEDS_RULES, validation: NEEDS_RULES };

/** The header of every workflow page: logo, the four steps, "Back to Document" (not on the document itself) and help. */
export function WorkflowNav({ current, hasRules, unavailable, onStep, onHome }: {
  current: WorkflowStep;
  hasRules: boolean;
  /** Overrides which steps cannot be opened; by default those that need rules when there are none. */
  unavailable?: Partial<Record<WorkflowStep, string>>;
  onStep: (step: WorkflowStep) => void;
  onHome: () => void;
}) {
  const [help, setHelp] = useState(false);
  return (
    <WorkflowHeader onHome={onHome} onBack={current === "document" ? undefined : () => onStep("document")}
                    end={<>
                      <button type="button" className="rex-icon-btn rex-help-btn" onClick={() => setHelp(true)} aria-label="Help" title="How reviewing works"><Icon name="help" size={26} /></button>
                      {help && <Dialog title="How reviewing works" onClose={() => setHelp(false)} className="small"><HelpContent /></Dialog>}
                    </>}>
      <WorkflowSteps current={current} extracted={hasRules} unavailable={unavailable ?? stepsWithoutRules(hasRules)} onSelect={onStep} />
    </WorkflowHeader>
  );
}
