import { Fragment, useEffect, useRef } from "react";
import { hasPotentialIssue, invalidIssues, isReviewed, type QueueOrder, type RuleItem } from "./ruleResults";

/** The reviewer's decision (or, without stored decisions, the status written in the file) as one word. */
export function stateOf(rule: RuleItem): { key: "pending" | "accepted" | "rejected" | "reviewed"; label: string } {
  if (rule.human) return { key: rule.human === "pending" ? "pending" : rule.human, label: ({ pending: "Pending", accepted: "Accepted", rejected: "Rejected" } as const)[rule.human] };
  return isReviewed(rule) ? { key: "reviewed", label: rule.reviewStatus === "approved" ? "Approved" : "Reviewed" } : { key: "pending", label: "Pending" };
}

/** Status of one rule: the decision as a labelled dot, plus "Edited" and "Flagged" when they apply. Not colour alone: every state has a text. */
export function RuleStatus({ rule, compact = false, unsaved = false }: { rule: RuleItem; compact?: boolean; /** the reviewer typed something for this rule that is not saved */ unsaved?: boolean }) {
  const { key, label } = stateOf(rule);
  return (
    <span className="rex-chips">
      <span className={`rex-state ${key}`} title={label}>
        <span className="rex-dot" aria-hidden="true" />
        <span className={compact ? "sr-only" : undefined}>{label}</span>
      </span>
      {unsaved && <span className="rex-tag unsaved" title="You typed something for this rule and have not saved it">Unsaved</span>}
      {rule.entry?.stale && <span className="rex-tag stale" title="An earlier decision no longer applies: the rule, or a fact, scope or rule it depends on, changed since">Review again</span>}
      {rule.edited && <span className="rex-tag edited" title="A reviewer edited this rule; the extracted record is kept unchanged">Edited</span>}
      {invalidIssues(rule) && <span className="rex-tag invalid" title="The rule is not valid Rule JSON 3.0 within its rule set and cannot be accepted until it is corrected">Invalid Rule JSON</span>}
      {hasPotentialIssue(rule) && !invalidIssues(rule) && <span className="rex-tag flag" title="ODOS's automatic checks noticed a potential issue">Potential issue</span>}
      {rule.reviewClass === "requires_judgement" && <span className="rex-tag judgement" title="The text leaves something to a person (a judgement, open wording, an assumption, content outside the extraction): not a defect">Needs judgement</span>}
      {rule.reviewClass === "no_issues" && <span className="rex-tag clear" title="The automatic checks found nothing. Not a compliance decision: the rule is still reviewed by a person">No issues detected</span>}
    </span>
  );
}

interface Props {
  items: RuleItem[];
  selectedId: string | null;
  onSelect: (id: string) => void;
  order: QueueOrder;
  onOrder: (o: QueueOrder) => void;
  /** Where the rule comes from, as a reader cites it, and the provision it is grouped under in document order. */
  placeOf: (r: RuleItem) => { label: string; provision: string | null };
  unsaved: (id: string) => boolean;
}

/** The review queue: every rule left by the filters, with its title, citation and status. In document order the rules are
 *  grouped under their provision. The selected rule is kept in view. */
export function RuleQueue({ items, selectedId, onSelect, order, onOrder, placeOf, unsaved }: Props) {
  const list = useRef<HTMLDivElement>(null);
  useEffect(() => { // within the list only: the page and the rule's own text stay where they are
    const box = list.current, row = box?.querySelector<HTMLElement>("[aria-selected='true']");
    if (!box || !row) return;
    const at = row.getBoundingClientRect(), view = box.getBoundingClientRect();
    if (at.top < view.top + 32) box.scrollTop -= view.top + 32 - at.top; // below the sticky name of a provision
    else if (at.bottom > view.bottom) box.scrollTop += at.bottom - view.bottom;
  }, [selectedId, items]);
  let lastGroup: string | null | undefined;
  return (
    <div className="rex-queue" aria-label="Review queue">
      <label className="rex-queue-order">Order
        <select value={order} onChange={(e) => onOrder(e.target.value as QueueOrder)} aria-label="Order of the rules">
          <option value="flagged">Potential issues first</option>
          <option value="document">By provision</option>
        </select>
      </label>
      <div className="rex-list" role="listbox" aria-label="Extracted rules" ref={list}>
        {items.length === 0 && <p className="rex-empty">No rules match this filter.</p>}
        {items.map((r) => {
          const place = placeOf(r);
          const group = order === "document" ? (place.provision ?? "Other provisions") : null;
          const header = group !== null && group !== lastGroup;
          lastGroup = group;
          return (
            <Fragment key={r.id}>
              {header && <div className="rex-group-h" role="presentation">{group}</div>}
              <button type="button" role="option" aria-selected={r.id === selectedId} className={`rex-rule${r.id === selectedId ? " selected" : ""}`} title={r.title} onClick={() => onSelect(r.id)}>
                <span className="rex-rule-title">{r.title}</span>
                <span className="rex-rule-sub">{place.label}</span>
                <RuleStatus rule={r} compact unsaved={unsaved(r.id)} />
              </button>
            </Fragment>
          );
        })}
      </div>
    </div>
  );
}
