import { useCallback, useEffect, useMemo, useRef, useState, type ReactNode } from "react";
import { Icon } from "../components/Icon";
import { PdfViewer } from "../components/PdfViewer";
import { DEFAULT_SPLIT, SplitDivider, splitVars } from "../components/SplitDivider";
import { buildTree, highlightsOf, TYPE_LABELS, type TreeNode } from "../structure";
import type { DemoResult } from "./fixtures";
import { fileUrl, getStructureReview, HttpError, postStructureReview, type StructureAction, type StructureReviewEntry, type StructureReviewState } from "./live";
import { PageHead } from "./PageHead";
import { readDraft, writeDraft } from "./drafts";
import { useFormInView } from "./useFormInView";
import { useReviewerName } from "./useRuleReviews";
import "./rule-extraction.css";
import "./legal-structure-review.css";

type LegalNode = { id: string; type?: string; germanType?: string; title?: string; marker?: string; number?: string; text?: string; pages?: number[]; rows?: string[][]; children?: LegalNode[] };
type Row = { node: LegalNode; depth: number };
function legalRows(legal: unknown): Row[] {
  const source = legal as Record<string, unknown>;
  const result: Row[] = [];
  const walk = (nodes: unknown, depth: number) => {
    if (!Array.isArray(nodes)) return;
    for (const candidate of nodes) {
      if (!candidate || typeof candidate !== "object") continue;
      const node = candidate as LegalNode;
      if (typeof node.id === "string") result.push({ node, depth });
      walk(node.children, depth + 1);
    }
  };
  for (const key of ["frontMatter", "tableOfContents", "structure"]) walk(source[key], 0);
  return result;
}
function ownTextOf(node: LegalNode, entries: Record<string, StructureReviewEntry>): string {
  const own = entries[node.id]?.editedText ?? node.text ?? "";
  return [own, ...(node.rows ?? []).map(row => row.join(" | "))].filter(Boolean).join("\n\n");
}
const labelOf = (node: LegalNode) => [node.marker ?? (node.number ? `${node.germanType ?? node.type ?? "Element"} ${node.number}` : node.germanType ?? node.type), node.title].filter(Boolean).join(" — ") || node.id;

/** What was typed for one element and not saved. */
interface Work { form: "edit" | "comment" | "reject"; text: string; comment: string }
const draftOf = (job: string | undefined, element: string) => `structure:${job ?? ""}:${element}`;

export function LegalStructureReview({ result, pdfUrl, header, onBack }: {
  result: DemoResult; pdfUrl: string; /** the workflow header of the document step */ header?: ReactNode;
  onBack: (elementId?: string) => void;
}) {
  const job = result.live?.jobId;
  const [state, setState] = useState<StructureReviewState | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const sending = useRef(false);
  const alive = useRef(true);
  const [reviewer, setReviewer] = useReviewerName();
  const [selected, setSelected] = useState<string | null>(null);
  const [page, setPage] = useState(1);
  const [split, setSplit] = useState(DEFAULT_SPLIT);
  const splitRef = useRef<HTMLDivElement>(null);
  const rows = useMemo(() => legalRows(result.live?.legal ?? {}), [result.live?.legal]);
  const nodes = useMemo(() => new Map(rows.map(({ node }) => [node.id, node])), [rows]);
  // Use exactly the same DocumentModel hierarchy, front-matter grouping and TOC
  // presentation as the existing Legal structure tab. Reviews still address Legal JSON IDs.
  const tree = useMemo(() => buildTree(result.model), [result.model]);
  const entries = state?.entries ?? {};
  const element = result.model.elements.find(item => item.id === selected);
  const highlight = highlightsOf(element);
  const load = useCallback(async () => {
    if (!job) return;
    try { const next = await getStructureReview(job); if (alive.current) { setState(next); setError(null); } }
    catch (e) { if (alive.current) setError(e instanceof Error ? e.message : String(e)); }
  }, [job]);
  useEffect(() => { alive.current = true; void load(); return () => { alive.current = false; }; }, [load]);
  const select = (node: LegalNode) => {
    setSelected(node.id);
    const source = result.model.elements.find(item => item.id === node.id);
    setPage(source?.pages[0] ?? node.pages?.[0] ?? 1);
  };
  const save = async (node: LegalNode, action: StructureAction, comment: string, text?: string) => {
    if (!job || !state || sending.current) return false;
    if (!reviewer.trim()) { setError("Enter your name before saving a review."); return false; }
    sending.current = true; setBusy(true); setError(null);
    try {
      const next = await postStructureReview(job, state, { elementId: node.id, action, reviewer, comment, ...(text === undefined ? {} : { text }) });
      if (alive.current) setState(next);
      return true;
    } catch (e) {
      const message = e instanceof Error ? e.message : String(e);
      if (e instanceof HttpError && e.status === 409) { await load(); }
      if (alive.current) setError(message);
      return false;
    } finally { sending.current = false; if (alive.current) setBusy(false); }
  };
  return <main className="workspace demo-result structure-review">
    {header}
    <div className="lsr-guidance">
      <PageHead title="Review legal structure" lead="Check the recognized elements and their text against the PDF. A corrected text is kept beside the original; the rules are extracted from the original text."
        actions={<>
          {state && <span className="lsr-counts">{state.counts.accepted} accepted · {state.counts.rejected} rejected · {state.counts.pending} pending</span>}
          <label className="rex-name"><span>Reviewing as</span><input type="text" autoComplete="name" value={reviewer} maxLength={100} onChange={event => setReviewer(event.target.value)} placeholder="Your name" /></label>
          {job && <a className="btn" href={fileUrl(job, "reviewed_legal.json", true)}><Icon name="download" size={15} />Download reviewed Legal JSON</a>}
          <button type="button" className="btn" onClick={() => onBack(selected ?? undefined)}><Icon name="back" size={15} />Back to Document</button>
        </>} />
      {error && <p className="alert error" role="alert">{error} <button type="button" className="btn small" disabled={busy} onClick={() => void load()}>Reload review</button></p>}
      {!state && !error && <p role="status">Loading saved structure review…</p>}
    </div>
    <div className="split" ref={splitRef} style={splitVars(split)}>
      <section className="pane left" aria-label="Original PDF"><PdfViewer url={pdfUrl} page={page} onPageChange={setPage} highlights={highlight.boxes} approximate={highlight.approximate} /></section>
      <SplitDivider containerRef={splitRef} value={split} onCommit={setSplit} />
      <section className="pane right lsr-list" aria-label="Legal structure review elements">
        {tree.roots.length > 0 ? tree.roots.map(branch => <ReviewBranch key={branch.key} job={job} branch={branch} depth={0}
          nodes={nodes} entries={entries} selected={selected} disabled={busy || !state} onSelect={select} onSave={save} />)
          : rows.map(({ node, depth }) => <ReviewRow key={node.id} job={job} node={node} depth={depth} entry={entries[node.id]}
            fullText={ownTextOf(node, entries)} selected={selected === node.id} disabled={busy || !state}
            onSelect={() => select(node)} onSave={(action, comment, text) => save(node, action, comment, text)} />)}
        {!tree.roots.length && !rows.length && <p className="lsr-empty">No legal structure elements are available.</p>}
      </section>
    </div>
  </main>;
}

/** Branch expansion is separate from the element's text expansion and review decision.
 * Hidden branches stay mounted so collapsing a part does not discard an unsaved edit. */
function ReviewBranch({ job, branch, depth, nodes, entries, selected, disabled, onSelect, onSave }: {
  job?: string; branch: TreeNode; depth: number; nodes: Map<string, LegalNode>; entries: Record<string, StructureReviewEntry>;
  selected: string | null; disabled: boolean; onSelect: (node: LegalNode) => void;
  onSave: (node: LegalNode, action: StructureAction, comment: string, text?: string) => Promise<boolean>;
}) {
  const unsaved = (b: TreeNode): boolean => readDraft(draftOf(job, b.key)) !== null || b.children.some(unsaved);
  const [expanded, setExpanded] = useState(() => (depth === 0 && branch.element?.region === "body") || branch.children.some(unsaved)); // unsaved text is never hidden on return
  const hasChildren = branch.children.length > 0;
  const node = nodes.get(branch.key);
  const toggle = () => setExpanded(value => !value);
  return <div className="lsr-branch" data-branch={branch.key}>
    {node ? <ReviewRow job={job} node={node} depth={depth} entry={entries[node.id]} fullText={ownTextOf(node, entries)}
      label={branch.label} kind={branch.element ? TYPE_LABELS[branch.element.type] ?? branch.element.type : undefined}
      selected={selected === node.id} disabled={disabled} onSelect={() => onSelect(node)}
      onSave={(action, comment, text) => onSave(node, action, comment, text)}
      branch={hasChildren ? { expanded, toggle } : undefined} />
      : <div className="lsr-group" style={{ marginLeft: `${Math.min(depth, 5) * 10}px` }}>
        <button type="button" className="lsr-group-toggle" aria-expanded={hasChildren ? expanded : undefined}
          aria-label={hasChildren ? `${expanded ? "Collapse" : "Expand"} ${branch.label}` : branch.label}
          onClick={() => {
            if (hasChildren) toggle();
            else if (branch.toc?.target_id) onSelect(nodes.get(branch.toc.target_id) ?? { id: branch.toc.target_id });
            else if (branch.element) onSelect({ id: branch.element.id, pages: branch.element.pages });
          }}>
          <Icon name={hasChildren && expanded ? "chevron-down" : hasChildren ? "chevron-right" : "file"} size={16} />
          {branch.element && <span className={`kind kind-${branch.element.type}`}>{TYPE_LABELS[branch.element.type] ?? branch.element.type}</span>}
          {branch.toc && <span className="kind kind-toc_entry">TOC</span>}
          <span>{branch.label}</span>
        </button>
      </div>}
    {hasChildren && <div className="lsr-branches" hidden={!expanded}>
      {branch.children.map(child => <ReviewBranch key={child.key} job={job} branch={child} depth={depth + 1} nodes={nodes}
        entries={entries} selected={selected} disabled={disabled} onSelect={onSelect} onSave={onSave} />)}
    </div>}
  </div>;
}

function ReviewRow({ job, node, depth, entry, fullText, selected, disabled, onSelect, onSave, branch, label, kind }: {
  job?: string; branch?: { expanded: boolean; toggle: () => void }; label?: string; kind?: string;
  node: LegalNode; depth: number; entry?: StructureReviewEntry; fullText: string; selected: boolean; disabled: boolean;
  onSelect: () => void; onSave: (action: StructureAction, comment: string, text?: string) => Promise<boolean>;
}) {
  const key = draftOf(job, node.id);
  const [work, setWork] = useState<Work | null>(() => readDraft<Work>(key));
  const [open, setOpen] = useState(work !== null);
  const form = work?.form ?? null;
  const { ref, ask } = useFormInView(form);
  const saved = { text: entry?.editedText ?? node.text ?? "", comment: entry?.comment ?? "" };
  const change = (next: Work | null) => { setWork(next); writeDraft(key, next && (next.text !== saved.text || next.comment !== saved.comment) ? next : null); };
  // another form of the same element keeps what was typed so far
  const start = (kind: Work["form"]) => ask(() => { change({ ...saved, ...work, form: kind }); setOpen(true); onSelect(); });
  const submit = async () => {
    if (!work || !await onSave(work.form, work.comment, work.form === "edit" ? work.text : undefined)) return;
    // a comment or a rejection says nothing about the text: a correction typed before it is still unsaved and stays open
    change(work.form !== "edit" && work.text !== saved.text ? { ...work, form: "edit" } : null);
  };
  return <article data-element={node.id} className={`lsr-row ${entry?.status ?? "pending"}${selected ? " selected" : ""}`} style={{ marginLeft: `${Math.min(depth, 5) * 10}px` }}>
    <div className="lsr-row-heading">
      {branch ? <button type="button" className="lsr-branch-toggle" aria-expanded={branch.expanded}
        aria-label={`${branch.expanded ? "Collapse" : "Expand"} ${label ?? labelOf(node)}`} onClick={() => { onSelect(); branch.toggle(); }}>
        <Icon name={branch.expanded ? "chevron-down" : "chevron-right"} size={16} />
      </button> : <span className="lsr-branch-spacer" aria-hidden="true" />}
      <button type="button" className="lsr-expand" aria-expanded={branch ? branch.expanded : open} title={labelOf(node)}
        aria-label={branch ? `${branch.expanded ? "Collapse" : "Expand"} ${label ?? labelOf(node)}` : `${open ? "Hide" : "Show"} text: ${label ?? labelOf(node)}`}
        onClick={() => { onSelect(); if (branch) branch.toggle(); else setOpen(!open); }}>
        {kind && <span className="kind">{kind}</span>}<span>{label ?? labelOf(node)}</span>
      </button>
      <button type="button" className="btn small lsr-text-toggle" aria-expanded={open}
        aria-label={`${open ? "Hide" : "Show"} own text: ${label ?? labelOf(node)}`}
        onClick={() => { setOpen(!open); onSelect(); }}>
        Text <Icon name={open ? "chevron-down" : "chevron-right"} size={13} />
      </button>
      <span className="lsr-status">{entry?.status ?? <span className="sr-only">pending</span>}{entry?.editedText != null ? " · edited" : ""}</span>
      <div className="lsr-row-actions">
        <button type="button" className="lsr-accept" disabled={disabled || entry?.status === "accepted"} aria-label={`Accept ${labelOf(node)}`} title="Accept this element" onClick={() => { onSelect(); void onSave("accept", entry?.comment ?? ""); }}><Icon name="check" size={17} /></button>
        <button type="button" className="lsr-reject" disabled={disabled} aria-label={`Reject ${labelOf(node)}`} title="Flag a problem; text is retained" onClick={() => start("reject")}><Icon name="x" size={17} /></button>
        <button type="button" className="btn small" disabled={disabled} onClick={() => start("edit")}><Icon name="edit" size={15} />Edit</button>
        <button type="button" className="btn small" disabled={disabled} onClick={() => start("comment")}>Comment</button>
      </div>
    </div>
    {open && <div className="lsr-row-content">
      <small>{node.id}</small>
      <p className="lsr-text">{fullText || "No own text on this element. Its subsections are shown as separate rows."}</p>
      {entry?.comment && <p className="lsr-saved-comment"><strong>Comment:</strong> {entry.comment}</p>}
      {entry && <small>{entry.status} by {entry.reviewer} · {new Date(entry.at).toLocaleString()}</small>}
      {work && <div className="lsr-editor" ref={ref}>
        {form === "edit" && <label>This element's own text<textarea rows={7} maxLength={100000} value={work.text} onChange={event => change({ ...work, text: event.target.value })} /></label>}
        <label>{form === "reject" ? "What is wrong? (required)" : "Comment / other structural issue (optional)"}<textarea rows={3} maxLength={2000} value={work.comment} onChange={event => change({ ...work, comment: event.target.value })} /></label>
        <div className="lsr-row-actions"><button type="button" className="btn primary" disabled={disabled || (form === "reject" && !work.comment.trim())} onClick={() => void submit()}>{form === "edit" ? "Save text correction" : form === "reject" ? "Save rejection" : "Save comment"}</button><button type="button" className="btn" disabled={disabled} onClick={() => change(null)}>Cancel</button></div>
      </div>}
      {entry?.editedText != null && !form && <button type="button" className="btn small" disabled={disabled} onClick={() => void onSave("reset", entry.comment)}>Restore original text</button>}
    </div>}
  </article>;
}
