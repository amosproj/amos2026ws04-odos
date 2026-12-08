import type React from "react";
import { Icon } from "../components/Icon";
import { lostParts, type AutoRejected, type ExtractionPart, type RuleGeneration, type UncitedPassage } from "./ruleResults";

const RESPONSE_LABEL: Record<string, string> = {
  partially_recovered: "answer partly unreadable",
  unreadable: "answer unreadable",
  truncated: "answer cut off at the output limit",
  not_sent: "request not sent",
  request_failed: "request failed",
};

const MAX_LISTED = 8;

/** What an uncited list item states, in the order the reviewer reads them: a missing definition is not a missing duty. */
const KIND_LABEL: Array<[string, string, string]> = [
  ["definition", "definition", "definitions"],
  ["exclusion", "exclusion", "exclusions"],
  ["scope", "item of the applicability statement", "items of the applicability statement"],
  ["obligation", "obligation", "obligations"],
  ["prohibition", "prohibition", "prohibitions"],
  ["permission", "permission", "permissions"],
  ["recommendation", "recommendation", "recommendations"],
  ["requirement", "requirement", "requirements"],
];

function UncitedList({ uncited: all }: { uncited: UncitedPassage[] }) {
  const held = all.filter((u) => u.reason === "cited_only_by_rejected");
  const uncited = all.filter((u) => u.reason !== "cited_only_by_rejected");
  const groups = KIND_LABEL.map(([kind, one, many]) => ({ kind, one, many, entries: uncited.filter((u) => u.listItem && u.kind === kind) }))
    .filter((g) => g.entries.length > 0);
  const passages = uncited.filter((u) => !u.listItem || !KIND_LABEL.some(([kind]) => kind === u.kind));
  const parts = [...groups.map((g) => `${g.entries.length} ${g.entries.length === 1 ? g.one : g.many}`),
                 ...(passages.length ? [`${passages.length} other passage${passages.length === 1 ? "" : "s"}`] : []),
                 ...(held.length ? [`${held.length} held only by a rejected candidate`] : [])];
  const kindOf = (u: UncitedPassage) => KIND_LABEL.find(([kind]) => kind === u.kind)?.[1] ?? "requirement";
  return (
    <details className="alert warn" aria-label="Uncited normative text">
      <summary><Icon name="info" size={14} />{all.length} passage{all.length === 1 ? " is" : "s are"} worded as a rule but cited by no rule
        {(groups.length > 0 || held.length > 0) && <> ({parts.join(", ")})</>}. Check whether a requirement is missing: detected here, {all.length === 1 ? "it is" : "they are"} not extracted.</summary>
      {groups.map((g) => (
        <div key={g.kind} aria-label={`Missing ${g.many}`}>
          <p><strong>Possibly missing {g.many}</strong> (list items no rule cites)</p>
          <ul>{g.entries.map((u) => <li key={u.id}><code>{u.id}</code> {u.text}</li>)}</ul>
        </div>
      ))}
      {held.length > 0 && (
        <div aria-label="Held only by a rejected candidate">
          <p><strong>Held only by a rejected candidate</strong> (list items no accepted rule or scope cites; the rejected candidate is listed with its reasons)</p>
          <ul>{held.map((u) => <li key={u.id}><code>{u.id}</code> {kindOf(u)}: {u.text}</li>)}</ul>
        </div>
      )}
      {passages.length > 0 && (
        <div aria-label="Other uncited passages">
          {groups.length > 0 && <p><strong>Other passages</strong></p>}
          <ul>{passages.slice(0, MAX_LISTED).map((u) => <li key={u.id}><code>{u.id}</code> {u.text}</li>)}</ul>
          {passages.length > MAX_LISTED && <p>and {passages.length - MAX_LISTED} more (see the extraction report).</p>}
        </div>
      )}
      <p>Each list item of a list is checked on its own: a rule that cites one item does not cover the others. A cited passage is no proof
        either that every requirement in it was extracted.</p>
    </details>
  );
}

function PartRow({ part }: { part: ExtractionPart }) {
  const kept = part.ruleCount ? `${part.ruleCount} rule${part.ruleCount === 1 ? "" : "s"} kept` : "no rules kept";
  return (
    <li>
      <strong>{part.label}</strong> — {RESPONSE_LABEL[part.response ?? ""] ?? part.status}, {kept}
      {part.actionRequired && <span className="rex-xstatus-action"> {part.actionRequired}</span>}
    </li>
  );
}

/** The state of the extraction itself: parts whose answer was lost, candidates the schema rejected, problems of the rule set
 *  as a whole, parts whose answer was repaired, and passages worded as a rule that no rule cites. Shown apart from the
 *  potential issues of single rules, which are advisory. Nothing here starts a request. */
export function ExtractionStatusPanel({ generation, rejected: candidates = [], setIssues = [] }: {
  generation: RuleGeneration | null; rejected?: AutoRejected[]; setIssues?: string[];
}) {
  const rejectedScopes = candidates.filter((r) => r.kind === "scope");
  const rejected = candidates.filter((r) => r.kind !== "scope");
  const status = generation?.status;
  const parts = status?.parts ?? [];
  const lost = status ? lostParts(status) : [];
  const repaired = parts.filter((p) => p.response === "repaired");
  const empty = parts.filter((p) => p.response === "empty");
  const uncited = generation?.uncitedNormative ?? [];
  const folded = generation?.consolidated ?? [];
  const implied = generation?.impliedEntities ?? [];
  const followUp = generation?.followUp;
  const label = (id: string | undefined) => parts.find((p) => p.targetId === id)?.label ?? id;
  const scopeMissing = status?.scopeMissing ?? [];
  const unselectedScope = status?.applicabilityNotSelected ?? [];
  const unchecked = parts.filter((p) => p.sourceCheck === "unreadable" || p.sourceCheck === "not_sent");
  if (!lost.length && !scopeMissing.length && !unselectedScope.length && !repaired.length && !uncited.length && !rejected.length && !rejectedScopes.length && !setIssues.length && !folded.length && !implied.length && !followUp) return null;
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
      {scopeMissing.length > 0 && (
        <div className="alert warn" role="alert" aria-label="Missing scope">
          <Icon name="alert" size={14} /><strong>No scope was extracted</strong> for {scopeMissing.map((e) => <code key={e}>{e}</code>)
            .reduce<React.ReactNode[]>((all, x, i) => (i ? [...all, ", ", x] : [x]), [])}, although the text there says where the document applies.
          Without it every rule applies to every object, also to objects the text excludes, so a check could report compliance for an object
          the document does not cover. The approved export is refused until a scope cites this provision.
        </div>
      )}
      {unselectedScope.length > 0 && (
        <div className="alert warn" role="status" aria-label="Applicability not selected">
          <Icon name="alert" size={14} /><strong>Where the document applies was not extracted.</strong> {unselectedScope.map((e) => <code key={e}>{e}</code>)
            .reduce<React.ReactNode[]>((all, x, i) => (i ? [...all, ", ", x] : [x]), [])} says it, but is not among the selected provisions.
          The rules of this selection carry no scope: whether they apply to an object, also to one the text excludes, is not decided by
          this rule set. Extract that provision as well, or decide the applicability outside it.
        </div>
      )}
      {rejected.length > 0 && (
        <details className="alert warn" aria-label="Rejected candidate rules">
          <summary><Icon name="alert" size={14} />{rejected.length} candidate rule{rejected.length === 1 ? " was" : "s were"} rejected as not valid Rule JSON 3.0 and {rejected.length === 1 ? "is" : "are"} not in the list below.</summary>
          <ul>{rejected.slice(0, MAX_LISTED).map((r, i) => (
            <li key={`${r.id}-${i}`}><code>{r.id}</code>{r.part && <> in <strong>{label(r.part)}</strong></>}: {r.reasons.join("; ") || "no reason recorded"}</li>
          ))}</ul>
          {rejected.length > MAX_LISTED && <p>and {rejected.length - MAX_LISTED} more (see the extraction report).</p>}
          <p>The result file keeps each candidate as the model wrote it. Its requirement is missing from the rules until a new extraction or a person adds it.</p>
        </details>
      )}
      {rejectedScopes.length > 0 && (
        <details className="alert warn" open aria-label="Rejected scope declarations">
          <summary><Icon name="alert" size={14} />{rejectedScopes.length} scope declaration{rejectedScopes.length === 1 ? " was" : "s were"} rejected as not valid Rule JSON 3.0
            and {rejectedScopes.length === 1 ? "is" : "are"} not in the rule set: where the document applies or does not apply, as stated there, is missing.</summary>
          <ul>{rejectedScopes.map((r, i) => (
            <li key={`${r.id}-${i}`}><code>{r.id}</code>{r.part && <> in <strong>{label(r.part)}</strong></>}: {r.reasons.join("; ") || "no reason recorded"}</li>
          ))}</ul>
          <p>The result file keeps each declaration as the model wrote it. The rules do not carry its limits (for example the objects it excludes)
            until a new extraction or a person adds the scope.</p>
        </details>
      )}
      {setIssues.length > 0 && (
        <details className="alert warn" aria-label="Problems of the rule set">
          <summary><Icon name="braces" size={14} />The rule set itself has {setIssues.length} problem{setIssues.length === 1 ? "" : "s"} (a declaration or a scope). The rules can still be reviewed; the approved export waits until {setIssues.length === 1 ? "it is" : "they are"} fixed.</summary>
          <ul>{setIssues.slice(0, MAX_LISTED).map((i) => <li key={i}><code>{i}</code></li>)}</ul>
          {setIssues.length > MAX_LISTED && <p>and {setIssues.length - MAX_LISTED} more.</p>}
        </details>
      )}
      {uncited.length > 0 && <UncitedList uncited={uncited} />}
      {folded.length > 0 && (
        <details className="alert" aria-label="Folded restatements">
          <summary><Icon name="info" size={14} />{folded.length} candidate rule{folded.length === 1 ? "" : "s"} only restated a requirement {folded.length === 1 ? "it cites and was" : "they cite and were"} folded into it.</summary>
          <ul>{folded.slice(0, MAX_LISTED).map((f) => (
            <li key={f.restatement}><code>{f.restatement}</code> into <code>{f.rule}</code>{f.sources.length > 0 && <>, which now also cites {f.sources.map((s) => <code key={s}>{s}</code>).reduce<React.ReactNode[]>((all, x, i) => (i ? [...all, ", ", x] : [x]), [])}</>}</li>
          ))}</ul>
          <p>Same modality, condition, requirement and object, and nothing added: one requirement stated in two places. The extraction report keeps each candidate as the model wrote it.</p>
        </details>
      )}
      {implied.length > 0 && (
        <details className="alert" aria-label="Entities declared by the system">
          <summary><Icon name="info" size={14} />{implied.length} object type{implied.length === 1 ? " is" : "s are"} used by rules but {implied.length === 1 ? "was" : "were"} not declared by the model.</summary>
          <p>Declared by name only, without the document's term: {implied.map((e) => <code key={e}>{e}</code>).reduce<React.ReactNode[]>((all, x, i) => (i ? [...all, ", ", x] : [x]), [])}. Check the rules that use {implied.length === 1 ? "it" : "them"}.</p>
        </details>
      )}
      {followUp && (
        <details className="alert" aria-label="Source check and corrections">
          <summary><Icon name="info" size={14} />{followUp.requested > 0
            ? <>{followUp.requested} record{followUp.requested === 1 ? " was" : "s were"} sent back to the model: {followUp.applied} technical repair{followUp.applied === 1 ? "" : "s"} applied, {followUp.suggested} correction{followUp.suggested === 1 ? "" : "s"} kept as suggestion{followUp.suggested === 1 ? "" : "s"} for review.</>
            : followUp.partsChecked > 0
              ? <>A model read the source a second time for {followUp.partsChecked} part{followUp.partsChecked === 1 ? "" : "s"}; no correction was needed.</>
              : <>The second reading of the source could not be used; the rules were checked only by the deterministic checks.</>}</summary>
          <ul>
            {followUp.partsChecked > 0 && <li>Second reading of the source: {followUp.partsChecked} part{followUp.partsChecked === 1 ? "" : "s"}, {followUp.grounded} claim{followUp.grounded === 1 ? "" : "s"} tied
              to a passage, {followUp.dropped} dropped as not tied to the source, {followUp.open} left on {followUp.open === 1 ? "its rule" : "their rules"} as a question.</li>}
            {followUp.failed > 0 && <li>The second reading could not be used for {followUp.failed} part{followUp.failed === 1 ? "" : "s"}
              {unchecked.length > 0 && <> ({unchecked.map((p) => p.label).join(", ")})</>}: {followUp.failed === 1 ? "its" : "their"} rules were checked only by the
              deterministic checks.</li>}
            {followUp.requested > 0 && <li>Corrections: {followUp.applied} applied as technical repairs, {followUp.suggested} kept as suggestions,
              {" "}{followUp.rejected} rejected (not valid Rule JSON, a new problem, part of the requirement lost, or a finding only hidden),
              {" "}{followUp.declined} returned unchanged by the model.</li>}
          </ul>
          <p>A correction is applied by itself only when it repairs how a record is written and leaves what it states unchanged. A correction of
            its meaning (subject, scope, modality, conditions, exceptions, values, relations or the requirement) is shown as a suggestion on the
            record, which stays as extracted with its findings. Neither the second reading nor a correction confirms a rule: review each rule
            against its source as usual.</p>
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
