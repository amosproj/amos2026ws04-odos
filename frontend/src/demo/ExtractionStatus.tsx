import { Icon } from "../components/Icon";
import { lostParts, type ExtractionPart, type RuleGeneration } from "./ruleResults";

const RESPONSE_LABEL: Record<string, string> = {
  partially_recovered: "answer partly unreadable",
  unreadable: "answer unreadable",
  truncated: "answer cut off at the output limit",
  not_sent: "request not sent",
  request_failed: "request failed",
};

const MAX_LISTED = 8;

function PartRow({ part }: { part: ExtractionPart }) {
  const kept = part.ruleCount ? `${part.ruleCount} rule${part.ruleCount === 1 ? "" : "s"} kept` : "no rules kept";
  return (
    <li>
      <strong>{part.label}</strong> — {RESPONSE_LABEL[part.response ?? ""] ?? part.status}, {kept}
      {part.actionRequired && <span className="rex-xstatus-action"> {part.actionRequired}</span>}
    </li>
  );
}

/** The state of the extraction itself: parts whose answer was lost, parts whose answer was repaired, and passages worded
 *  as a rule that no rule cites. Shown apart from the potential issues of single rules, which are advisory. Nothing here
 *  starts a request. */
export function ExtractionStatusPanel({ generation }: { generation: RuleGeneration | null }) {
  const status = generation?.status;
  if (!status) return null;
  const lost = lostParts(status);
  const repaired = status.parts.filter((p) => p.response === "repaired");
  const empty = status.parts.filter((p) => p.response === "empty");
  const uncited = generation?.uncitedNormative ?? [];
  if (!lost.length && !repaired.length && !uncited.length) return null;
  return (
    <section className="rex-xstatus" aria-label="Extraction status">
      {lost.length > 0 && (
        <div className="alert error" role="alert">
          <Icon name="alert" size={14} /><strong>The extraction is incomplete.</strong> The model's answer for {lost.length} part{lost.length === 1 ? " was" : "s was"} lost
          in whole or in part, so rules of {lost.length === 1 ? "this part" : "these parts"} may be missing:
          <ul>{lost.map((p) => <PartRow key={p.targetId} part={p} />)}</ul>
          <p>A new run sends paid requests and is never started automatically. Rules you already accepted or edited are kept.</p>
        </div>
      )}
      {uncited.length > 0 && (
        <details className="alert warn">
          <summary><Icon name="info" size={14} />{uncited.length} passage{uncited.length === 1 ? " is" : "s are"} worded as a rule but cited by no rule. Check whether a requirement is missing.</summary>
          <ul>{uncited.slice(0, MAX_LISTED).map((u) => <li key={u.id}><code>{u.id}</code> {u.text}</li>)}</ul>
          {uncited.length > MAX_LISTED && <p>and {uncited.length - MAX_LISTED} more (see the extraction report).</p>}
          <p>A cited passage is no proof either that every requirement in it was extracted.</p>
        </details>
      )}
      {repaired.length > 0 && (
        <details className="alert">
          <summary><Icon name="info" size={14} />In {repaired.length} part{repaired.length === 1 ? "" : "s"}, quotation marks in the model's answer were repaired automatically.</summary>
          <ul>{repaired.map((p) => <li key={p.targetId}><strong>{p.label}</strong>: {p.quoteRepairs} quotation mark{p.quoteRepairs === 1 ? "" : "s"}</li>)}</ul>
          <p>The answer was otherwise complete and its rules went through all checks; review them as usual.</p>
        </details>
      )}
      {empty.length > 0 && (
        <p className="rex-side-note">No rules in {empty.map((p) => p.label).join(", ")}: the model found none, which is expected for informative text.</p>
      )}
    </section>
  );
}
