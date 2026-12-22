// Where the user is, written into the URL hash: a document, the workflow step and, on the validation step, one result. A reload,
// Back / Forward and a link therefore lead to the same place, and a result is always addressed together with its document.
import type { WorkflowStep } from "../components/WorkflowSteps";

export type ValidationEngine = "shacl" | "ruml";
export const ENGINE_NAME: Record<ValidationEngine, string> = { shacl: "SHACL", ruml: "RUML" };
/** One validation result: the engine that produced it and the id of its run. */
export interface ResultRef { engine: ValidationEngine; id: string }
export const resultKey = ({ engine, id }: ResultRef) => `${engine}:${id}`;

export type Route =
  | { kind: "home" }
  | { kind: "legal" }
  | { kind: "document"; id: string; step: WorkflowStep; result?: ResultRef; /** the review of the recognized text, inside the document step */ structure?: boolean };

export const LEGAL_HASH = "#/legal";
const SEGMENT: Record<WorkflowStep, string> = { document: "", definitions: "ontology", extraction: "rules", review: "review", validation: "validation" };
const STEP_OF = new Map(Object.entries(SEGMENT).map(([step, segment]) => [segment, step as WorkflowStep]));
const ID = /^[\w-]+$/; // job and run ids; anything else is not an address of this app

const STRUCTURE = "structure";

export function documentHash(id: string, step: WorkflowStep = "document", result?: ResultRef | null, structure = false): string {
  const path = ["#", "documents", encodeURIComponent(id), step === "document" && structure ? STRUCTURE : SEGMENT[step],
    ...(step === "validation" && result ? [result.engine, encodeURIComponent(result.id)] : [])];
  return path.filter(Boolean).join("/");
}

/** An unknown address is the start page; an unknown step of a document is the document itself. */
export function parseRoute(hash: string): Route {
  if (hash === LEGAL_HASH) return { kind: "legal" };
  const [root, id, segment = "", engine, result] = hash.replace(/^#\/?/, "").split("/").map((part) => { try { return decodeURIComponent(part); } catch { return ""; } });
  if (root !== "documents" || !id || !ID.test(id)) return { kind: "home" };
  const step = STEP_OF.get(segment) ?? "document";
  const named = step === "validation" && (engine === "shacl" || engine === "ruml") && result && ID.test(result);
  return { kind: "document", id, step, ...(named ? { result: { engine: engine as ValidationEngine, id: result } } : {}), ...(segment === STRUCTURE ? { structure: true } : {}) };
}
