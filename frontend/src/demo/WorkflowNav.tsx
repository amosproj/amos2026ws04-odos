import { useState } from "react";
import { Icon } from "../components/Icon";
import { WorkflowHeader } from "../components/WorkflowHeader";
import { WorkflowSteps, type WorkflowStep } from "../components/WorkflowSteps";
import { useWorkflowProgress } from "./WorkflowProgress";
import { Dialog, HelpContent } from "./RuleReview";
import { ValidationActivity } from "./ValidationActivity";
import "./rule-extraction.css";

const NEEDS_RULES = "Available once rules have been extracted";

/** Rule Review and Compliance Validation work on extracted rules; without any they cannot be opened. */
export const stepsWithoutRules = (hasRules: boolean): Partial<Record<WorkflowStep, string>> =>
  hasRules ? {} : { review: NEEDS_RULES, validation: NEEDS_RULES };

/** The header of every workflow page: logo, the open document, the five steps, running validations and help. */
export function WorkflowNav({ current, hasRules, unavailable, onStep, onHome, documentId = "preview", documentName, documentTitle }: {
  current: WorkflowStep;
  documentId?: string;
  documentName?: string;
  documentTitle?: string;
  hasRules: boolean;
  /** Overrides which steps cannot be opened; by default those that need rules when there are none. */
  unavailable?: Partial<Record<WorkflowStep, string>>;
  onStep: (step: WorkflowStep) => void;
  onHome: () => void;
}) {
  const progress = useWorkflowProgress(documentId, current);
  const completed: WorkflowStep[] | undefined = progress ? ["document", ...(hasRules ? ["extraction" as const] : []), ...(progress.reviewComplete ? ["review" as const] : [])] : undefined;
  const [help, setHelp] = useState(false);
  return (
    <WorkflowHeader documentName={documentName} documentTitle={documentTitle} onHome={onHome}
                    end={<>
                      <ValidationActivity />
                      <button type="button" className="rex-icon-btn rex-help-btn" onClick={() => setHelp(true)} aria-label="Help" title="How reviewing works"><Icon name="help" size={20} /></button>
                      {help && <Dialog title="How reviewing works" onClose={() => setHelp(false)} className="small"><HelpContent /></Dialog>}
                    </>}>
      <WorkflowSteps visited={progress?.visited} completed={completed} current={current} extracted={hasRules} unavailable={unavailable ?? stepsWithoutRules(hasRules)} onSelect={onStep} />
    </WorkflowHeader>
  );
}
