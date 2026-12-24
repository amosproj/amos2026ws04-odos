import type React from "react";
import { Icon, type IconName } from "../components/Icon";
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
    <Item tone="review" icon="search" label="Uncited normative text" title="Passages worded as a rule that no rule states" count={all.length}>
      <p>{all.length} passage{all.length === 1 ? " is" : "s are"} worded as a rule but stated by no rule
        {(groups.length > 0 || held.length > 0) && <> ({parts.join(", ")})</>}. Check whether a requirement is missing: detected here, {all.length === 1 ? "it is" : "they are"} not extracted.</p>
      {groups.map((g) => (
        <div key={g.kind} aria-label={`Missing ${g.many}`}>
          <p><strong>Possibly missing {g.many}</strong> (list items no rule cites)</p>
          <ul>{g.entries.map((u, i) => <li key={`${u.id}-${i}`}><code>{u.id}</code> {u.text}</li>)}</ul>
        </div>
      ))}
      {held.length > 0 && (
        <div aria-label="Held only by a rejected candidate">
          <p><strong>Held only by a rejected candidate</strong> (list items no accepted rule or scope cites; the rejected candidate is listed with its reasons)</p>
          <ul>{held.map((u, i) => <li key={`${u.id}-${i}`}><code>{u.id}</code> {kindOf(u)}: {u.text}</li>)}</ul>
        </div>
      )}
      {passages.length > 0 && (
        <div aria-label="Other uncited passages">
          {groups.length > 0 && <p><strong>Other passages</strong></p>}
          <ul>{passages.slice(0, MAX_LISTED).map((u, i) => (
            <li key={`${u.id}-${i}`}><code>{u.id}</code> {u.text}{u.statement && <em> (the passage is cited, but no rule states this)</em>}</li>))}</ul>
          {passages.length > MAX_LISTED && <p>and {passages.length - MAX_LISTED} more (see the extraction report).</p>}
        </div>
      )}
      <p>Each list item of a list is checked on its own: a rule that cites one item does not cover the others. A cited passage is no proof
        either that every requirement in it was extracted.</p>
    </Item>
  );
}

// "review" and "info" are ordinary quality information in neutral slate with a category icon; amber is not used for them, and
// red (block) is only for what blocks the export or the extraction itself
type Tone = "block" | "review" | "info" | "ok";
const TONE_LABEL: Record<Tone, string> = { block: "Blocking", review: "For review", info: "Information", ok: "Successful technical repairs" };
const TONE_ICON: Record<Tone, IconName> = { block: "alert", review: "info", info: "info", ok: "check" };

/** One diagnostic: a collapsed line (title and count); the explanation opens on demand. */
function Item({ tone, icon, label, title, count, open, children }: { tone: Tone; icon?: IconName; label: string; title: string; count?: number; open?: boolean; children: React.ReactNode }) {
  return (
    <details className={`xd-item ${tone}`} aria-label={label} open={open}>
      <summary><Icon name={icon ?? TONE_ICON[tone]} size={14} /><span className="xd-title">{title}</span>{count !== undefined && <span className="xd-count">{count}</span>}</summary>
      <div className="xd-body">{children}</div>
    </details>
  );
}

const plural = (n: number, one: string, many = `${one}s`) => `${n} ${n === 1 ? one : many}`;
const listOf = (items: string[]) => items.map((e) => <code key={e}>{e}</code>).reduce<React.ReactNode[]>((all, x, i) => (i ? [...all, ", ", x] : [x]), []);

function PartRow({ part }: { part: ExtractionPart }) {
  const kept = part.ruleCount ? `${part.ruleCount} rule${part.ruleCount === 1 ? "" : "s"} kept` : "no rules kept";
  return (
    <li>
      <strong>{part.label}</strong> — {RESPONSE_LABEL[part.response ?? ""] ?? part.status}, {kept}
      {part.actionRequired && <span className="rex-xstatus-action"> {part.actionRequired}</span>}
    </li>
  );
}

/** The state of the extraction itself, as one compact "Extraction diagnostics" card: parts whose answer was lost, candidates the
 *  schema rejected, problems of the rule set as a whole, passages worded as a rule that no rule cites, and what the extraction
 *  repaired. Four kinds are kept apart: blocking errors (always visible), items for review, information and successful technical
 *  repairs (never shown as warnings). The details open on demand; every counter is the number of records behind it. Shown apart
 *  from the potential issues of single rules, which are advisory. Nothing here starts a request. */
export function ExtractionStatusPanel({ generation, rejected: candidates = [], setIssues = [] }: {
  generation: RuleGeneration | null; rejected?: AutoRejected[]; setIssues?: string[];
}) {
  const rejectedScopes = candidates.filter((r) => r.kind === "scope");
  const rejected = candidates.filter((r) => !r.kind);
  const setAside = candidates.filter((r) => r.kind === "context");
  const status = generation?.status;
  const parts = status?.parts ?? [];
  const lost = status ? lostParts(status) : [];
  const repaired = parts.filter((p) => p.response === "repaired");
  const empty = parts.filter((p) => p.response === "empty");
  const uncited = generation?.uncitedNormative ?? [];
  const folded = generation?.consolidated ?? [];
  const implied = generation?.impliedEntities ?? [];
  const followUp = generation?.followUp;
  const merge = generation?.merge;
  const label = (id: string | undefined) => parts.find((p) => p.targetId === id)?.label ?? id;
  const scopeMissing = status?.scopeMissing ?? [];
  const unselectedScope = status?.applicabilityNotSelected ?? [];
  const unchecked = parts.filter((p) => p.sourceCheck === "unreadable" || p.sourceCheck === "not_sent");
  if (!lost.length && !scopeMissing.length && !unselectedScope.length && !repaired.length && !uncited.length && !rejected.length && !rejectedScopes.length && !setAside.length && !setIssues.length && !folded.length && !implied.length && !followUp && !merge) return null;

  // a second request that changed something, was refused or failed is information for the reviewer (suggestions wait for a
  // decision); one that only repaired how records are written, or found nothing to correct, is a successful technical step
  const kinds = followUp?.kinds;
  const rewritten = kinds ? kinds.changed + kinds.added : 0; // records whose content comes from the second request
  const repairs = kinds?.technical ?? 0;
  const untold = followUp && !kinds ? followUp.applied : 0; // an older file does not say of which kind they were
  const followUpOk = !!followUp && !followUp.suggested && !followUp.failed && !followUp.correctionFailed && !followUp.rejected && !rewritten && !untold;
  const became = followUp ? [
    [repairs, plural(repairs, "technical repair")], [untold, `${plural(untold, "correction")} applied`],
    [kinds?.changed, `${kinds?.changed} corrected`], [kinds?.added, `${kinds?.added} added`],
    [followUp.suggested, `${plural(followUp.suggested, "correction")} kept as ${followUp.suggested === 1 ? "a suggestion" : "suggestions"} for review`],
    [followUp.rejected, `${plural(followUp.rejected, "correction")} rejected`], [followUp.declined, `${followUp.declined} left unchanged`],
  ].flatMap(([n, text]) => (n ? [text as string] : [])) : [];
  const chips: Array<{ tone: Tone; text: string; icon?: IconName }> = [
    ...(lost.length ? [{ tone: "block" as const, text: `${plural(lost.length, "part")} incomplete` }] : []),
    ...(scopeMissing.length ? [{ tone: "block" as const, text: `${plural(scopeMissing.length, "provision")} without scope` }] : []),
    ...(setIssues.length ? [{ tone: "block" as const, text: plural(setIssues.length, "rule-set problem") }] : []),
    ...(unselectedScope.length ? [{ tone: "review" as const, icon: "cube" as const, text: "Scope review" }] : []),
    ...(rejected.length ? [{ tone: "review" as const, icon: "ban" as const, text: plural(rejected.length, "excluded candidate") }] : []),
    ...(rejectedScopes.length ? [{ tone: "review" as const, icon: "ban" as const, text: plural(rejectedScopes.length, "excluded scope declaration") }] : []),
    ...(uncited.length ? [{ tone: "review" as const, icon: "search" as const, text: plural(uncited.length, "uncited passage") }] : []),
    ...(rewritten > 0 ? [{ tone: "info" as const, icon: "edit" as const, text: `${plural(rewritten, "rule")} corrected or added by a second request` }] : []),
    ...(untold > 0 ? [{ tone: "info" as const, icon: "edit" as const, text: `${plural(untold, "correction")} applied` }] : []),
    ...(followUp && followUp.suggested > 0 ? [{ tone: "info" as const, icon: "edit" as const, text: plural(followUp.suggested, "correction suggestion") }] : []),
    ...(followUp && followUp.failed > 0 ? [{ tone: "info" as const, icon: "refresh" as const, text: `source re-check failed for ${plural(followUp.failed, "part")}` }] : []),
    ...(followUp && followUp.correctionFailed > 0 ? [{ tone: "info" as const, icon: "refresh" as const, text: `correction failed for ${plural(followUp.correctionFailed, "part")}` }] : []),
    ...(folded.length ? [{ tone: "info" as const, icon: "branch" as const, text: plural(folded.length, "folded restatement") }] : []),
    ...(setAside.length ? [{ tone: "info" as const, icon: "ban" as const, text: `${plural(setAside.length, "rule")} of other passages set aside` }] : []),
    ...(implied.length ? [{ tone: "info" as const, icon: "braces" as const, text: plural(implied.length, "implied object type") }] : []),
    ...(merge ? [{ tone: "info" as const, icon: "refresh" as const, text: "merged with earlier rules" }] : []),
    ...(repairs > 0 ? [{ tone: "ok" as const, text: plural(repairs, "technical repair") }] : []),
    ...(repaired.length ? [{ tone: "ok" as const, text: `quotation marks repaired in ${plural(repaired.length, "part")}` }] : []),
  ];
  const blocking = chips.some((c) => c.tone === "block");
  const hasDetails = unselectedScope.length + rejected.length + rejectedScopes.length + uncited.length + setAside.length + folded.length + implied.length + repaired.length + empty.length > 0 || !!followUp || !!merge;

  const followUpItem = followUp && (
    <details className={`xd-item ${followUpOk ? "ok" : "info"}`} aria-label="Source check and corrections">
      <summary><Icon name={followUpOk ? "check" : "edit"} size={14} />{followUp.requested > 0
        ? <>The model was asked again about {plural(followUp.requested, "rule or passage", "rules or passages")}: {became.join(", ") || "the request failed, so the first answer stands"}.</>
        : followUp.partsChecked > 0
          ? <>A model read the source a second time for {followUp.partsChecked} part{followUp.partsChecked === 1 ? "" : "s"}; no correction was needed.</>
          : <>The second reading of the source could not be used; the rules were checked only by the deterministic checks.</>}</summary>
      <div className="xd-body">
        <ul>
          {followUp.partsChecked > 0 && <li>Second reading of the source: {followUp.partsChecked} part{followUp.partsChecked === 1 ? "" : "s"}, {followUp.grounded} claim{followUp.grounded === 1 ? "" : "s"} tied
            to a passage, {followUp.dropped} dropped as not tied to the source, {followUp.open} left on {followUp.open === 1 ? "its rule" : "their rules"} as a question.</li>}
          {followUp.failed > 0 && <li>The second reading could not be used for {followUp.failed} part{followUp.failed === 1 ? "" : "s"}
            {unchecked.length > 0 && <> ({unchecked.map((p) => p.label).join(", ")})</>}: {followUp.failed === 1 ? "its" : "their"} rules were checked only by the
            deterministic checks.</li>}
          {followUp.correctionFailed > 0 && <li>The correction could not be used for {plural(followUp.correctionFailed, "part")} (the request failed, or its
            answer was not readable): {followUp.correctionFailed === 1 ? "its" : "their"} rules stand as first extracted, with their findings.</li>}
          {followUp.rejected > 0 && <li>A correction is rejected when it is not valid Rule JSON, brings a new problem, loses part of the requirement
            or only hides the finding. The first version stays, with its findings.</li>}
        </ul>
        <p>A correction is applied by itself when it repairs how a record is written, when the first version could not be evaluated or a check
          found that its logic says something else than its wording, or when it only adds what the wording also states. A rule whose content
          changed that way says so in its open questions, and the extraction report keeps its first version. Every other correction of the
          meaning (subject, scope, modality, conditions, exceptions, values, relations or the requirement) is shown as a suggestion on the
          record, which stays as extracted with its findings. Neither the second reading nor a correction confirms a rule: review each rule
          against its source as usual.</p>
      </div>
    </details>
  );

  return (
    <section className={`rex-xstatus${blocking ? " has-block" : ""}`} aria-label="Extraction status">
      <div className="xd-head">
        <h2 className="xd-h"><Icon name={blocking ? "alert" : "layers"} size={15} />Extraction diagnostics</h2>
        <ul className="xd-chips" aria-label="Diagnostics by kind">
          {chips.map((c) => <li key={c.text} className={`xd-chip ${c.tone}`} title={TONE_LABEL[c.tone]}><Icon name={c.icon ?? TONE_ICON[c.tone]} size={12} />{c.text}</li>)}
        </ul>
      </div>

      {lost.length > 0 && (
        <div className="xd-block" role="alert">
          <Icon name="alert" size={14} /><strong>The extraction is incomplete.</strong> The model's answer for {lost.length} part{lost.length === 1 ? " was" : "s was"} lost
          in whole or in part, so rules of {lost.length === 1 ? "this part" : "these parts"} may be missing:
          <ul>{lost.map((p) => <PartRow key={p.targetId} part={p} />)}</ul>
          <p>A new run sends paid requests and is never started automatically. Rules you already accepted or edited are kept.</p>
        </div>
      )}
      {scopeMissing.length > 0 && (
        <div className="xd-block" role="alert" aria-label="Missing scope">
          <Icon name="alert" size={14} /><strong>No scope was extracted</strong> for {listOf(scopeMissing)}, although the text there says where the document applies.
          Without it every rule applies to every object, also to objects the text excludes, so a check could report compliance for an object
          the document does not cover. The approved export is refused until a scope cites this provision.
        </div>
      )}
      {setIssues.length > 0 && (
        <details className="xd-item block" aria-label="Problems of the rule set" open>
          <summary><Icon name="braces" size={14} /><span className="xd-title">The rule set itself has {setIssues.length} problem{setIssues.length === 1 ? "" : "s"} (a declaration or a scope). The rules can still be reviewed; the approved export waits until {setIssues.length === 1 ? "it is" : "they are"} fixed.</span></summary>
          <div className="xd-body">
            <ul>{setIssues.slice(0, MAX_LISTED).map((i) => <li key={i}><code>{i}</code></li>)}</ul>
            {setIssues.length > MAX_LISTED && <p>and {setIssues.length - MAX_LISTED} more.</p>}
          </div>
        </details>
      )}

      {hasDetails && (
        <details className="xd-more">
          <summary><span className="xd-more-closed">Show details</span><span className="xd-more-open">Hide details</span><span className="xd-chev"><Icon name="chevron-right" size={14} /></span></summary>
          <div className="xd-groups">
            {(unselectedScope.length > 0 || rejected.length > 0 || rejectedScopes.length > 0 || uncited.length > 0) && <h3 className="xd-gh review">{TONE_LABEL.review}</h3>}
            {unselectedScope.length > 0 && (
              <Item tone="review" icon="cube" label="Applicability not selected" title="Scope review: where the document applies was not extracted" count={unselectedScope.length}>
                <p><strong>Where the document applies was not extracted.</strong> {listOf(unselectedScope)} says it, but is not among the selected provisions.
                  The rules of this selection carry no scope: whether they apply to an object, also to one the text excludes, is not decided by
                  this rule set. Extract that provision as well, or decide the applicability outside it.</p>
              </Item>
            )}
            {rejected.length > 0 && (
              <Item tone="review" icon="ban" label="Rejected candidate rules" title="Excluded candidates: rules not valid as Rule JSON 3.0" count={rejected.length}>
                <p>{rejected.length} candidate rule{rejected.length === 1 ? " was" : "s were"} rejected as not valid Rule JSON 3.0 and {rejected.length === 1 ? "is" : "are"} not in the list below.</p>
                <ul>{rejected.slice(0, MAX_LISTED).map((r, i) => (
                  <li key={`${r.id}-${i}`}><code>{r.id}</code>{r.part && <> in <strong>{label(r.part)}</strong></>}: {r.reasons.join("; ") || "no reason recorded"}</li>
                ))}</ul>
                {rejected.length > MAX_LISTED && <p>and {rejected.length - MAX_LISTED} more (see the extraction report).</p>}
                <p>The result file keeps each candidate as the model wrote it. Its requirement is missing from the rules until a new extraction or a person adds it.</p>
              </Item>
            )}
            {rejectedScopes.length > 0 && (
              <Item tone="review" icon="ban" label="Rejected scope declarations" title="Excluded scope declarations: not valid as Rule JSON 3.0" count={rejectedScopes.length}>
                <p>{rejectedScopes.length} scope declaration{rejectedScopes.length === 1 ? " was" : "s were"} rejected as not valid Rule JSON 3.0
                  and {rejectedScopes.length === 1 ? "is" : "are"} not in the rule set: where the document applies or does not apply, as stated there, is missing.</p>
                <ul>{rejectedScopes.map((r, i) => (
                  <li key={`${r.id}-${i}`}><code>{r.id}</code>{r.part && <> in <strong>{label(r.part)}</strong></>}: {r.reasons.join("; ") || "no reason recorded"}</li>
                ))}</ul>
                <p>The result file keeps each declaration as the model wrote it. The rules do not carry its limits (for example the objects it excludes)
                  until a new extraction or a person adds the scope.</p>
              </Item>
            )}
            {uncited.length > 0 && <UncitedList uncited={uncited} />}

            {(folded.length > 0 || setAside.length > 0 || implied.length > 0 || merge || (followUp && !followUpOk)) && <h3 className="xd-gh info">{TONE_LABEL.info}</h3>}
            {followUp && !followUpOk && followUpItem}
            {merge && (
              <Item tone="info" icon="refresh" label="Merged with earlier rules" title="Merged with the rules of the earlier extraction">
                <p>{plural(merge.kept, "earlier rule")} kept as {merge.kept === 1 ? "it was" : "they were"}, {plural(merge.replaced, "unreviewed draft")} replaced by
                  {merge.replaced === 1 ? " its" : " their"} new version, {merge.repeated} of the new candidates already stated by an earlier rule. A rule somebody accepted, rejected or edited is never changed.</p>
                {merge.notFound.length > 0 && <p>Not found again, although the passage was read: {listOf(merge.notFound)}. Check that the text really makes these statements.</p>}
                {merge.otherReadings.length > 0 && <>
                  <p>{merge.otherReadings.length === 1 ? "One rule has" : `${merge.otherReadings.length} rules have`} another reading. The rule in the list stays in force; the other reading is kept with it, and an edit can take it over:</p>
                  {merge.otherReadings.map((o, i) => (
                    <details key={`${o.id}-${i}`}><summary><code>{o.id}</code> {o.text}</summary><pre className="rv-suggestion-json">{JSON.stringify(o.record, null, 2)}</pre></details>
                  ))}
                </>}
                {merge.beside.length > 0 && <>
                  <p>{merge.beside.length === 1 ? "One new rule stays" : `${merge.beside.length} new rules stay`} beside an earlier rule of the same passage that says something else. Check whether the text demands both, and reject the one it does not make:</p>
                  <ul>{merge.beside.slice(0, MAX_LISTED).map((b) => <li key={b.id}><code>{b.id}</code> beside <code>{b.other}</code></li>)}</ul>
                  {merge.beside.length > MAX_LISTED && <p>and {merge.beside.length - MAX_LISTED} more (each of them has an open point that says so).</p>}
                </>}
              </Item>
            )}
            {folded.length > 0 && (
              <Item tone="info" icon="branch" label="Folded restatements" title="Restated requirements folded into the rule they repeat" count={folded.length}>
                <p>{folded.length} candidate rule{folded.length === 1 ? "" : "s"} only restated a requirement {folded.length === 1 ? "it cites and was" : "they cite and were"} folded into it.</p>
                <ul>{folded.slice(0, MAX_LISTED).map((f) => (
                  <li key={f.restatement}><code>{f.restatement}</code> into <code>{f.rule}</code>{f.sources.length > 0 && <>, which now also cites {f.sources.map((s) => <code key={s}>{s}</code>).reduce<React.ReactNode[]>((all, x, i) => (i ? [...all, ", ", x] : [x]), [])}</>}</li>
                ))}</ul>
                <p>Same modality, condition, requirement and object, and nothing added: one requirement stated in two places. The extraction report keeps each candidate as the model wrote it.</p>
              </Item>
            )}
            {setAside.length > 0 && (
              <Item tone="info" icon="ban" label="Rules of other passages" title="Rules set aside: they state text given only as background" count={setAside.length}>
                <ul>{setAside.map((r, i) => (
                  <li key={`${r.id}-${i}`}><code>{r.id}</code>{r.part && <> in <strong>{label(r.part)}</strong></>}: {r.reasons.join("; ")}</li>
                ))}</ul>
                <p>A passage gives its rules where it is extracted itself: in this run if it was selected, otherwise in a run that selects it.
                  The result file keeps each candidate as the model wrote it.</p>
              </Item>
            )}
            {implied.length > 0 && (
              <Item tone="info" icon="braces" label="Entities declared by the system" title="Object types declared by the system" count={implied.length}>
                <p>{implied.length} object type{implied.length === 1 ? " is" : "s are"} used by rules but {implied.length === 1 ? "was" : "were"} not declared by the model.</p>
                <p>Declared by name only, without the document's term: {listOf(implied)}. Check the rules that use {implied.length === 1 ? "it" : "them"}.</p>
              </Item>
            )}
            {empty.length > 0 && (
              <p className="xd-note"><Icon name="info" size={14} />No rules in {empty.map((p) => p.label).join(", ")}: the model found none, which is expected for informative text.</p>
            )}

            {(repaired.length > 0 || (followUp && followUpOk)) && <h3 className="xd-gh ok">{TONE_LABEL.ok}</h3>}
            {followUp && followUpOk && followUpItem}
            {repaired.length > 0 && (
              <Item tone="ok" label="Repaired quotation marks" title="Quotation marks in the model's answer repaired automatically" count={repaired.length}>
                <p>In {repaired.length} part{repaired.length === 1 ? "" : "s"}, quotation marks in the model's answer were repaired automatically.</p>
                <ul>{repaired.map((p) => <li key={p.targetId}><strong>{p.label}</strong>: {p.quoteRepairs} quotation mark{p.quoteRepairs === 1 ? "" : "s"}</li>)}</ul>
                <p>The answer was otherwise complete and its rules went through all checks; review them as usual.</p>
              </Item>
            )}
          </div>
        </details>
      )}
    </section>
  );
}
