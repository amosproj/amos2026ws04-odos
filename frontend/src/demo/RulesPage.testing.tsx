import { useState } from "react";
import type { WorkflowStep } from "../components/WorkflowSteps";
import { RuleExtractionView } from "./RuleExtraction";

type Props = Omit<React.ComponentProps<typeof RuleExtractionView>, "view" | "onStep" | "onHome"> & {
  start?: "extraction" | "review";
  onBack?: () => void;
  onHome?: () => void;
  onStep?: (step: WorkflowStep) => void;
};

/** Rule Extraction and Rule Review as the app shows them, for tests: the two steps of the page follow the workflow navigation. */
export function RulesPage({ start = "review", onBack, onHome = () => {}, onStep, ...page }: Props) {
  const [view, setView] = useState(start);
  return <RuleExtractionView {...page} view={view} onHome={onHome}
                             onStep={(step) => { onStep?.(step); if (step === "document") onBack?.(); else if (step === "extraction" || step === "review") setView(step); }} />;
}
