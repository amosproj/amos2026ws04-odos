import { createContext, useCallback, useContext, useEffect, useMemo, useState, type ReactNode } from "react";
import type { WorkflowStep } from "../components/WorkflowSteps";

type Progress = { visited: WorkflowStep[]; reviewComplete: boolean };
const Context = createContext<{
  documents: Record<string, Progress>;
  visit: (id: string, step: WorkflowStep) => void;
  completeReview: (id: string, complete: boolean) => void;
} | null>(null);

export function WorkflowProgressProvider({ children }: { children: ReactNode }) {
  const [documents, setDocuments] = useState<Record<string, Progress>>({});
  const visit = useCallback((id: string, step: WorkflowStep) => setDocuments(old => {
    const p: Progress = old[id] ?? { visited: [], reviewComplete: false };
    return p.visited.includes(step) ? old : { ...old, [id]: { ...p, visited: [...p.visited, step] } };
  }), []);
  const completeReview = useCallback((id: string, complete: boolean) => setDocuments(old => {
    const p: Progress = old[id] ?? { visited: [], reviewComplete: false };
    return p.reviewComplete === complete ? old : { ...old, [id]: { ...p, reviewComplete: complete } };
  }), []);
  const value = useMemo(() => ({ documents, visit, completeReview }), [documents, visit, completeReview]);
  return <Context.Provider value={value}>{children}</Context.Provider>;
}

export function useWorkflowProgress(id: string, current: WorkflowStep) {
  const context = useContext(Context);
  const visit = context?.visit;
  useEffect(() => { visit?.(id, current); }, [id, current, visit]);
  return context ? context.documents[id] ?? { visited: [], reviewComplete: false } : undefined;
}

export function useReviewCompletion(id: string, complete: boolean | undefined) {
  const context = useContext(Context);
  const update = context?.completeReview;
  useEffect(() => { if (complete !== undefined) update?.(id, complete); }, [id, complete, update]);
}
