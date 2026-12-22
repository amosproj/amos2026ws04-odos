import { useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState, type MutableRefObject } from "react";
import { AppHeader } from "../components/AppHeader";
import { Icon } from "../components/Icon";
import type { WorkflowStep } from "../components/WorkflowSteps";
import { PdfViewer, type HighlightGroup } from "../components/PdfViewer";
import { PageMinimap } from "../components/PageMinimap";
import { ProcessingStatus } from "../components/ProcessingStatus";
import { RecentDocuments, type DocumentProblem } from "../components/RecentDocuments";
import { RowDivider, SplitDivider, splitVars } from "../components/SplitDivider";
import { StructureTree } from "../components/StructureTree";
import { TYPE_LABELS, firstPage, fullText, highlightsOf, legalReference, referencesOf, tableLayout } from "../structure";
import type { CrossReference, DocElement } from "../types";
import type { DemoResult } from "./fixtures";
import { entryOf, fileUrl, getDefinitionsStatus, ProcessingCancelled, ProcessingError, nodeJson, openStoredDocument, pdfProblem, processPdf, releaseJob, ruleEntries, rulesForElement } from "./live";
import { RuleExtractionView, type RulesNav } from "./RuleExtraction";
import { DigitalTwinValidation, newTwinSession, type TwinSession } from "./DigitalTwinValidation";
import { ValidationResultsPage } from "./ValidationResultsPage";
import { Notice, ValidationActivity, ValidationNotices } from "./ValidationActivity";
import { ValidationJobsProvider, useValidationJobs } from "./validationJobs";
import { documentHash, parseRoute, resultKey, type ResultRef, type Route } from "./route";
import { useUnloadGuard } from "./drafts";
import { DefinitionExtraction, newDefinitionSession, type DefinitionSession } from "./DefinitionExtraction";
import { WorkflowNav } from "./WorkflowNav";
import { BatchQueue, formatSize } from "./BatchQueue";
import { sameFile, useBatchQueue, type BatchItem } from "./useBatchQueue";
import { WorkflowProgressProvider } from "./WorkflowProgress";
import { LegalStructureReview } from "./LegalStructureReview";
import { DefinitionsPanel, useDefinitionsView } from "./DefinitionsPanel";
import { useDefinitions } from "./useDefinitions";
import { applyReview, generatedAt, toRuleResults } from "./ruleResults";
import { STATE_LABEL, marksByElement, type ElementMarks } from "./reviewMarks";
import { CoverageBar, DocumentInsights, PdfTools, type Insight } from "./CoverageBar";
import { buildCoverage, documentOrder, itemNumber, layerGroups, navItems, positionOf, ruleGroup, stepFrom, type NavItem, type NavKind } from "./coverage";
import { useWorkspacePrefs } from "./workspacePrefs";
import { useReviewerName, useRuleReviews, type ReviewApi } from "./useRuleReviews";
import { NOT_ACCEPTABLE, useReviewActions } from "./ReviewControls";
import type { RuleReviewEntry } from "./live";
import type { RuleItem } from "./ruleResults";
import "./demo.css";

/** The document that is open. Everything on its pages is loaded with this id and belongs to it. */
interface OpenDocument { id: string; name: string; result: DemoResult; pdfUrl: string }

/** What is shown of the open document. `focusId`: a Legal JSON element the document view opens with selected and highlighted (from
 *  "Show in PDF" of a rule); `structure`: the review of the recognized text, inside the document step. */
interface View { step: WorkflowStep; result?: ResultRef; structure?: boolean; focusId?: string }

/** The user's inputs and place in one document, kept in memory while other documents are open. */
interface DocumentSession { twin: TwinSession; rules: MutableRefObject<RulesNav | null>; place: MutableRefObject<DocumentPlace | null> }

/** Where the reader was in the document view. */
interface DocumentPlace { selected: string | null; page: number; tab: DocumentTab }
type DocumentTab = "structure" | "definitions" | "artifacts";

/** A document being opened. `page`: from an address (a link, a reload, Back): a page of its own says so; else its row in the library does. */
interface Opening { id: string; page: boolean }

/** What went wrong: the file cannot be used ("invalid"), its structure was not recognized, or the upload/processing failed. */
type Problem = { kind: "invalid" | "unsupported" | "failed"; message: string };

const PROBLEM_TITLES: Record<Problem["kind"], string> = {
  invalid: "This file can't be processed",
  unsupported: "Document type not recognized",
  failed: "Processing failed",
};

/** Keep per-document progress and the running validations mounted while navigating between workflow pages. */
export default function DemoApp() {
  return <ValidationJobsProvider><WorkflowProgressProvider><DemoWorkspace /></WorkflowProgressProvider></ValidationJobsProvider>;
}

function DemoWorkspace() {
  const [files, setFiles] = useState<File[]>([]); // chosen, not submitted yet
  const file = files.length === 1 ? files[0] : null; // one file: processed and opened directly
  const [doc, setDoc] = useState<OpenDocument | null>(null);
  const [view, setView] = useState<View>({ step: "document" });
  const [stage, setStage] = useState<string | null>(null); // of the single document being processed
  const [ended, setEnded] = useState<{ id?: string; name: string; message?: string } | null>(null); // processing ended while something else was open
  const [problem, setProblem] = useState<Problem | null>(null);
  const [dragging, setDragging] = useState(false);
  const [refreshKey, setRefreshKey] = useState(0); // reloads the recent documents after a run ended without a result
  const [opening, setOpening] = useState<Opening | null>(null);
  const [openProblem, setOpenProblem] = useState<(DocumentProblem & { page: boolean; name: string }) | null>(null);
  const [confirmStopDoc, setConfirmStopDoc] = useState(false);
  const [definitionSessions, setDefinitionSessions] = useState<Record<string, DefinitionSession>>({});
  const input = useRef<HTMLInputElement>(null);
  const sessions = useRef(new Map<string, DocumentSession>());
  const localPdfs = useRef(new Map<string, File>()); // the browser's copy of a processed upload, for a backend that does not keep the PDF
  const openDoc = useRef<OpenDocument | null>(null); // `doc`, already current while a request is answered
  const openToken = useRef(0); // the newest request to open a document: an older answer is dropped
  const processAbort = useRef<AbortController | null>(null);
  const startedAt = useRef(0); // when the document being processed was started
  // several files: uploaded one after another and processed by the backend's queue, each its own document
  const batch = useBatchQueue(useCallback(() => setRefreshKey((k) => k + 1), []));
  useUnloadGuard(); // unsaved edits; the batch queue asks for its own uploads
  const runs = useValidationJobs();

  const pdfUrl = doc?.pdfUrl ?? null;
  useEffect(() => () => { if (pdfUrl) URL.revokeObjectURL(pdfUrl); }, [pdfUrl]);
  const docName = doc?.name;
  useEffect(() => { document.title = docName ? `${docName} · ODOS` : "ODOS"; }, [docName]);

  const sessionOf = (id: string): DocumentSession => {
    let session = sessions.current.get(id);
    if (!session) sessions.current.set(id, session = { twin: newTwinSession(), rules: { current: null }, place: { current: null } });
    return session;
  };

  // ── the open document and its address ──────────────────────────────────────────────────────────────────────────────

  const closeDocument = () => {
    const closing = openDoc.current;
    // a backend without a database keeps a document only while it is open (a batch document until it leaves the queue), or
    // while a validation of it runs or has a result to open: those lead back to the document
    const needed = closing && (batch.holds(closing.id) || runs?.jobs.some((j) => j.document.id === closing.id && (!j.seen || j.temporary)));
    if (closing?.result.live && !needed) releaseJob(closing.id, closing.result.live.persistent);
    openDoc.current = null;
    setDoc(null);
  };
  const enter = (id: string, result: DemoResult, pdf: Blob, next: View) => {
    if (openDoc.current) closeDocument();
    openDoc.current = { id, name: result.filename ?? result.title, result, pdfUrl: URL.createObjectURL(pdf) };
    setDoc(openDoc.current);
    setView(next);
  };
  /** Gives what is shown its own address, so that Back, Forward, a reload and a link lead to it. */
  const address = (id: string, next: View) => {
    const hash = documentHash(id, next.step, next.result, next.structure);
    window.history[window.location.hash === hash ? "replaceState" : "pushState"]({ focusId: next.focusId }, "", hash);
  };
  /** Shows a part of the open document. Only the view changes: nothing is uploaded, processed or extracted. */
  const show = (next: View) => {
    if (!openDoc.current) return;
    address(openDoc.current.id, next);
    setView(next);
    window.scrollTo?.(0, 0); // a step starts at its header (Rule Review then restores the reviewer's own place)
  };

  /** Opens a stored document. Nothing is uploaded or processed: the backend serves what it stored. */
  const open = async (id: string, next: View, page: boolean, name = "The document") => {
    const token = ++openToken.current;
    setOpenProblem(null);
    setOpening({ id, page });
    try {
      const { result, pdf } = await openStoredDocument(id, localPdfs.current.get(id) ?? batch.items.find((i) => i.jobId === id)?.file);
      if (token !== openToken.current) return; // the user went somewhere else in the meantime
      if (!page) address(id, next);
      enter(id, result, pdf, next);
      window.scrollTo?.(0, 0);
    } catch (e) {
      if (token === openToken.current) setOpenProblem({ id, page, name, message: e instanceof Error ? e.message : String(e) });
    } finally {
      if (token === openToken.current) setOpening(null);
    }
  };
  const openFromList = (id: string, name: string) => { if (!opening) void open(id, { step: "document" }, false, name); };
  const openBatchItem = (item: BatchItem) => { if (item.jobId) openFromList(item.jobId, item.file.name); };

  const goHome = () => {
    openToken.current += 1;
    if (parseRoute(window.location.hash).kind !== "home") window.history.pushState(null, "", "#/");
    setOpening(null);
    setOpenProblem(null);
    closeDocument();
    window.scrollTo?.(0, 0);
  };

  /** The address changed: Back, Forward, a link or typed by hand. */
  const follow = (route: Route) => {
    if (route.kind === "legal") { // shown beside the workspace, which stays as it is; a document still loading does not open behind it
      openToken.current += 1;
      setOpening(null);
      return;
    }
    if (route.kind === "home") {
      if (openDoc.current || opening?.page || openProblem?.page) { openToken.current += 1; setOpening(null); setOpenProblem(null); closeDocument(); }
      return;
    }
    const next: View = { step: route.step, result: route.result, structure: route.structure, focusId: (window.history.state as { focusId?: string } | null)?.focusId };
    if (openDoc.current?.id !== route.id) return void open(route.id, next, true);
    openToken.current += 1;
    setOpening(null);
    setOpenProblem(null);
    setView(next);
    window.scrollTo?.(0, 0);
  };
  const latestFollow = useRef(follow);
  latestFollow.current = follow;
  useEffect(() => {
    const changed = () => latestFollow.current(parseRoute(window.location.hash));
    if (parseRoute(window.location.hash).kind === "document") changed();
    window.addEventListener("hashchange", changed);
    return () => window.removeEventListener("hashchange", changed);
  }, []);

  // ── upload and processing ──────────────────────────────────────────────────────────────────────────────────────────

  /** Adds the chosen or dropped files to the selection; files that cannot be PDFs are left out and named. */
  const choose = (chosen: File[]) => {
    if (processAbort.current) return;
    setProblem(null);
    if (input.current) input.current.value = ""; // the same file can be chosen again after it was removed
    if (!chosen.length) return;
    const refused = chosen.map((f) => ({ f, why: pdfProblem(f) })).filter((x) => x.why);
    const valid = chosen.filter((f) => !pdfProblem(f));
    if (refused.length) {
      setProblem({ kind: "invalid", message: refused.length === 1 && chosen.length === 1 ? refused[0].why!
        : `${refused.map((x) => x.f.name).join(", ")} ${refused.length === 1 ? "was" : "were"} not added: only non-empty PDF files can be processed.` });
    }
    setFiles((current) => [...current, ...valid.filter((f) => !current.some((c) => sameFile(c, f)))]);
  };

  /** Hands the selection to the batch queue: uploaded one after another, then processed in this order. */
  const queueFiles = () => {
    if (!files.length || processAbort.current) return;
    batch.add(files);
    setFiles([]);
    setProblem(null);
  };

  /** Processes the one chosen file. Its result opens by itself only while the user still waits for it on the start page. */
  const process = async () => {
    if (!file || processAbort.current) return; // set synchronously: the disabled state only follows after the next render
    const abort = new AbortController();
    processAbort.current = abort;
    startedAt.current = Date.now();
    const waiting = () => !openDoc.current && parseRoute(window.location.hash).kind === "home";
    setProblem(null);
    setEnded(null);
    setStage("uploading");
    try {
      const result = await processPdf(file, (next) => { if (processAbort.current === abort) setStage(next); }, abort.signal);
      if (processAbort.current !== abort) {
        // finished before the cancellation took effect: nobody will open it, so the temporary job is released
        if (result.live) releaseJob(result.live.jobId, result.live.persistent);
        setRefreshKey((k) => k + 1);
        return;
      }
      const id = result.live?.jobId ?? "preview";
      localPdfs.current.set(id, file);
      setFiles([]);
      if (waiting()) {
        openToken.current += 1; // the document just processed goes before one that is still being opened
        setOpening(null);
        address(id, { step: "document" });
        enter(id, result, file, { step: "document" });
      } else {
        setEnded({ id, name: file.name });
        setRefreshKey((k) => k + 1);
      }
    } catch (e) {
      setRefreshKey((k) => k + 1); // also after a confirmed stop: this runs once the backend has settled the cancellation
      if (processAbort.current !== abort || e instanceof ProcessingCancelled) return;
      const message = e instanceof Error ? e.message : String(e);
      setProblem({ kind: e instanceof ProcessingError ? e.kind : "failed", message });
      if (!waiting()) setEnded({ name: file.name, message });
    } finally {
      if (processAbort.current === abort) {
        processAbort.current = null;
        setStage(null);
      }
      setConfirmStopDoc(false);
    }
  };

  /** Confirm document processing cancellation: immediately return to idle; let processPdf settle in the background. */
  const confirmCancelDoc = () => {
    processAbort.current?.abort();
    processAbort.current = null; // detach: process()'s catch/finally will not touch state, and a new process can start
    setConfirmStopDoc(false);
    setStage(null);
    setRefreshKey((k) => k + 1); // best-effort early refresh; a second refresh fires when processPdf settles
  };

  // ── the pages ──────────────────────────────────────────────────────────────────────────────────────────────────────

  const notices = (
    <div className="notices">
      {ended && (
        <div role="status">
          <Notice failed={!!ended.message} label={`Processing of ${ended.name}`} title={<strong>{ended.message ? "Processing failed" : "Document processed"}</strong>} name={ended.name} text={ended.message}
            action={ended.id && <a className="btn small primary" href={documentHash(ended.id)} onClick={() => setEnded(null)}>Open document</a>} onDismiss={() => setEnded(null)} />
        </div>
      )}
      <ValidationNotices hiddenFor={doc && view.step === "validation" && !view.result ? doc.id : null} />
    </div>
  );

  if (opening?.page || openProblem?.page) {
    return (
      <main className="home">
        <AppHeader end={<ValidationActivity />} />
        <div className="shell">
          {opening ? <p className="page-loading" role="status"><span className="spinner" aria-hidden="true" />Opening the document…</p> : (
            <section className="empty-state" role="alert">
              <Icon name="alert" size={22} />
              <h1>This document could not be opened</h1>
              <p>{openProblem!.message}</p>
              <div className="empty-actions">
                <button type="button" className="btn primary" onClick={() => latestFollow.current(parseRoute(window.location.hash))}><Icon name="refresh" size={16} />Try again</button>
                <button type="button" className="btn" onClick={goHome}>All documents</button>
              </div>
            </section>
          )}
        </div>
        {notices}
      </main>
    );
  }

  if (doc) {
    const { id, name, result, pdfUrl } = doc;
    const session = sessionOf(id);
    const rules = toRuleResults(result.live?.ruleJson ?? null);
    const goToStep = (step: WorkflowStep) => show(step === "validation" ? { step, result: session.twin.openResult ?? undefined } : { step });
    const openResult = (ref: ResultRef) => show({ step: "validation", result: ref });
    const showInPdf = (focusId: string) => show({ step: "document", focusId });
    /** Rule Review with that rule selected; the reviewer's earlier filters are replaced, so the rule is certainly in view. */
    const openRule = (ruleId: string) => {
      session.rules.current = { jobId: id, filter: "all", search: "", selectedId: ruleId, category: "all", pageScroll: 0 };
      show({ step: "review" });
    };
    const nav = (step: WorkflowStep) => <WorkflowNav documentId={id} documentName={name} documentTitle={result.title} current={step} hasRules={rules !== null} onStep={goToStep} onHome={goHome} />;
    if (view.step === "validation") session.twin.openResult = view.result ?? null; // the step opens again on what was shown last
    let page;
    if (view.step === "document") {
      page = <ResultView key={`${id}:${view.focusId ?? ""}`} result={result} pdfUrl={pdfUrl} initialSelectedId={view.focusId} place={session.place} onReset={goHome} onOpenRule={openRule} onStep={goToStep}
                         structureReview={view.structure ?? false} onStructureReview={(structure) => show({ step: "document", structure })} />;
    } else if (view.step === "definitions") {
      page = <DefinitionExtraction key={id} result={result} session={definitionSessions[id] ?? newDefinitionSession()} onChange={(next) => setDefinitionSessions((all) => ({ ...all, [id]: next }))}
                                   header={nav("definitions")} onBack={() => goToStep("document")} onContinue={() => goToStep("extraction")} />;
    } else if (view.step === "validation" && view.result) {
      page = <ValidationResultsPage key={`${id}:${resultKey(view.result)}`} result={result} documentId={id} resultRef={view.result} header={nav("validation")} session={session.twin}
                                    onInputs={() => show({ step: "validation" })} onOpenResult={openResult} onOpenProvision={showInPdf} onOpenRule={openRule} />;
    } else if (view.step === "validation") {
      page = <DigitalTwinValidation key={id} documentName={name} ruleSourceName={result.live?.ruleDownload.name} ruleCount={rules?.items.length ?? null} rulesSince={rules ? generatedAt(result.live?.ruleJson) : null}
                                    header={nav("validation")} session={session.twin} jobId={result.live?.jobId} hasExtractedRules={rules !== null} onBack={() => goToStep("review")} onOpenResult={openResult} />;
    } else {
      // Keep the stored rules on the result so reopening Rule Extraction reuses them without a new model call.
      const rulesLoaded = (ruleJson: unknown) => setDoc((d) => (d?.id === id && d.result.live ? openDoc.current = { ...d, result: { ...d.result, live: { ...d.result.live, ruleJson } } } : d));
      page = <RuleExtractionView key={id} result={result} pdfUrl={pdfUrl} view={view.step} onStep={goToStep} onHome={goHome} onShowInPdf={showInPdf} onRulesLoaded={rulesLoaded} nav={session.rules} />;
    }
    return <>{page}{notices}</>;
  }

  const busy = stage !== null;
  const single = file !== null && !batch.active; // one file and no batch running: processed and opened directly
  const many = files.length > 1;
  const openMessage = openProblem && { id: openProblem.id, message: `${openProblem.name} could not be opened. ${openProblem.message}` };
  const batchProblem = openMessage && batch.items.some((i) => i.jobId === openMessage.id) ? openMessage : null;
  const submitLabel = single ? "Process document"
    : batch.active ? (files.length === 1 ? "Add document to the queue" : files.length ? `Add ${files.length} documents to the queue` : "Add documents to the queue")
    : files.length ? `Process ${files.length} documents` : "Process document";
  return (
    <main className="home" id="top">
      <AppHeader end={<ValidationActivity />} />
      <div className="shell">
        <section id="upload" className="home-upload" aria-labelledby="upload-heading">
          <div className="home-intro">
            <p className="eyebrow"><i aria-hidden="true" />Document workspace</p>
            <h1 id="upload-heading" className="home-title">Your documents</h1>
            <p className="muted home-lead">Upload, process and review German and EU legal documents.</p>
          </div>
          <div className="home-uploadpanel">
            <label
              className={`demo-drop${files.length ? " has-file" : ""}${dragging ? " dragging" : ""}${busy ? " disabled" : ""}`}
              onDragOver={(e) => { if (e.dataTransfer.types.includes("Files")) { e.preventDefault(); if (!busy) setDragging(true); } }}
              onDragLeave={() => setDragging(false)}
              onDrop={(e) => {
                e.preventDefault();
                setDragging(false);
                choose(Array.from(e.dataTransfer.files));
              }}
            >
              <input ref={input} type="file" accept="application/pdf,.pdf" multiple className="sr-only" onChange={(e) => choose(Array.from(e.target.files ?? []))} disabled={busy} />
              <Icon name="upload" size={22} />
              <span className="demo-drop-title">{file ? file.name : many ? `${files.length} PDFs selected` : "Choose PDFs or drop them here"}</span>
              <span className="demo-drop-hint">{files.length ? `${formatSize(files.reduce((n, f) => n + f.size, 0))} · Add more files` : "PDF files only · one or several"}</span>
            </label>
            {many && (
              <ul className="batch-selection" aria-label="Selected files">
                {files.map((f, i) => (
                  <li key={`${f.name}-${f.size}-${f.lastModified}`}>
                    <Icon name="file" size={18} />
                    <span className="batch-name" title={f.name}>{f.name}</span>
                    <span className="muted">{formatSize(f.size)}</span>
                    <button type="button" className="demo-iconbtn batch-remove" onClick={() => setFiles((list) => list.filter((_, j) => j !== i))} disabled={busy} aria-label={`Remove ${f.name}`} title="Remove">
                      <Icon name="x" size={17} />
                    </button>
                  </li>
                ))}
              </ul>
            )}
            {problem && (
              <div className="alert error" role="alert">
                <strong>{PROBLEM_TITLES[problem.kind]}</strong>
                <p>{problem.message}</p>
                {problem.kind === "failed" && file && <button type="button" className="btn small" onClick={() => void process()}>Try again</button>}
              </div>
            )}
            <button type="button" className="btn primary demo-process" onClick={() => (single ? void process() : queueFiles())} disabled={!files.length || busy} aria-busy={busy}>
              {busy ? <><span className="spinner" aria-hidden="true" /> Processing…</> : submitLabel}
            </button>
            {stage !== null && (
              <>
                <ProcessingStatus stage={stage} name={file?.name} since={startedAt.current} />
                {stage !== "cancelling" && (
                  <button type="button" className="btn small" onClick={() => setConfirmStopDoc(true)}>
                    Stop processing
                  </button>
                )}
              </>
            )}
            {confirmStopDoc && (
              <div role="alertdialog" aria-modal="true" aria-labelledby="stop-doc-title" className="cancel-confirm">
                <strong id="stop-doc-title">Stop document processing?</strong>
                <p>Processing stops shortly. No result will be saved. Any previous result for this document is unaffected.</p>
                <div className="cancel-confirm-actions">
                  <button type="button" className="btn danger" onClick={confirmCancelDoc}>Stop processing</button>
                  <button type="button" className="btn" onClick={() => setConfirmStopDoc(false)}>Keep running</button>
                </div>
              </div>
            )}
            <BatchQueue items={batch.items} onOpen={openBatchItem} onCancel={(key) => void batch.cancel(key)} onRetry={(key) => void batch.retry(key)}
              onRemove={batch.remove} onClearFinished={batch.clearFinished} openingId={opening?.id ?? null} openDisabled={opening !== null} />
            {batchProblem && <div className="alert error" role="alert"><p>{batchProblem.message}</p></div>}
          </div>
        </section>
        <RecentDocuments refreshKey={refreshKey} onOpen={(stored) => openFromList(stored.id, stored.filename ?? "The document")} openingId={opening?.id ?? null} openError={batchProblem ? null : openMessage} />
      </div>
      {notices}
    </main>
  );
}

/** Neither panel of the Document View gets narrower than this: the PDF stays readable, the structure keeps its toolbar on few lines. */
export const WORKSPACE_MIN_PX = 420;

export function ResultView({ result, pdfUrl, initialSelectedId, place, onReset, onOpenRule, onStep, structureReview: shownReview, onStructureReview }: {
  result: DemoResult;
  pdfUrl: string;
  initialSelectedId?: string;
  /** where the reader was when the view was left; kept by the app */
  place?: MutableRefObject<DocumentPlace | null>;
  onReset: () => void;
  onOpenRule?: (ruleId: string) => void;
  onStep?: (step: WorkflowStep) => void;
  /** the review of the recognized text is open; without `onStructureReview` the view keeps this itself */
  structureReview?: boolean;
  onStructureReview?: (open: boolean) => void;
}) {
  const { model } = result;
  const kept = initialSelectedId ? null : place?.current ?? null; // "Show in PDF" goes to its passage, not to the earlier place
  const [tab, setTab] = useState<DocumentTab>(kept?.tab ?? "structure");
  const [ownReview, setOwnReview] = useState(false);
  const structureReview = onStructureReview ? shownReview ?? false : ownReview;
  const setStructureReview = onStructureReview ?? setOwnReview;
  // asked for only while the tab is on screen; coming back from the structure review checks again that they are current
  const [prefs, setPrefs] = useWorkspacePrefs(); // the reader's layout choices, kept in this browser
  const [navKind, setNavKind] = useState<NavKind | null>(null); // the figure above the workspace the reader last stepped through
  // the definitions are also needed by their highlight layer and the navigation, but only once one of them asks
  const wantsDefinitions = prefs.layers.definitions || navKind === "definition";
  const definitionsActive = (tab === "definitions" || wantsDefinitions) && !structureReview;
  const definitions = useDefinitions(result.live?.jobId, definitionsActive);
  const [definitionsView, setDefinitionsView] = useDefinitionsView(result.live?.jobId);
  // opened from a rule's "Show in PDF": that element is selected (the PDF shows its page and highlights it)
  const initial = initialSelectedId ? model.elements.find((e) => e.id === initialSelectedId) : undefined;
  const [selected, setSelected] = useState<string | null>(initial?.id ?? kept?.selected ?? null);
  const [page, setPage] = useState(firstPage(initial) ?? kept?.page ?? 1);
  useEffect(() => { if (place) place.current = { selected, page, tab }; }, [place, selected, page, tab]);
  const [full, setFull] = useState(false); // live Artifacts: the complete document instead of the selected element
  const split = prefs.split; // the PDF panel's share of the width
  const splitRef = useRef<HTMLDivElement>(null);
  const rowSplit = prefs.rowSplit; // the tree's share of the panel; kept while other elements are selected
  const structureRef = useRef<HTMLDivElement>(null);
  const [anim, setAnim] = useState(false); // the panel animates only while the details open or close, never while the divider is dragged
  const detailsOpen = selected !== null;
  useEffect(() => { setAnim(true); const t = setTimeout(() => setAnim(false), 320); return () => clearTimeout(t); }, [detailsOpen]);
  const element = useMemo(() => model.elements.find((e) => e.id === selected) ?? null, [model, selected]);
  // the persisted review decisions of the document's rules (loaded again whenever the document is opened); nothing without review storage
  const ruleResults = useMemo(() => toRuleResults(result.live?.ruleJson ?? null), [result.live?.ruleJson]);
  const reviewJob = result.live && ruleResults && ruleResults.items.length ? result.live.jobId : undefined;
  const { api: reviewApi, reload: reloadReviews, setEntry } = useRuleReviews(reviewJob, ruleResults?.generation?.generatedAt ?? null);
  const [reviewer, setReviewer] = useReviewerName();
  const review: RuleReview | undefined = reviewJob ? { jobId: reviewJob, api: reviewApi, reviewer, setReviewer, onEntry: setEntry, onReload: reloadReviews } : undefined;
  const elementsById = useMemo(() => new Map(model.elements.map((e) => [e.id, e])), [model]);
  // the rules with the persisted review decisions applied (without review storage: as extracted, nothing decided)
  const reviewedItems = useMemo(() => (ruleResults ? (reviewApi.kind === "ready" ? ruleResults.items.map((r) => applyReview(r, entryOf(reviewApi.data, r.id))) : ruleResults.items) : null), [ruleResults, reviewApi]);
  const marks = useMemo(() => (reviewedItems && reviewApi.kind === "ready" ? marksByElement(reviewedItems, elementsById) : undefined), [reviewedItems, reviewApi.kind, elementsById]);
  const elementMarks = element ? marks?.get(element.id) : undefined;
  const hl = highlightsOf(element);
  // one rule on the element: its meaning (fill) and review state (outline); several rules: the plain highlight, each rule listed beside
  const single = elementMarks?.rules.length === 1 ? elementMarks.rules[0] : null;
  const groups = useMemo(() => (single && hl.boxes.length ? [ruleGroup(hl.boxes, hl.approximate, [{ type: single.rule.type, role: single.role, state: single.mark.state, edited: single.mark.edited }])] : undefined), [single, hl.boxes, hl.approximate]);

  // on the Definitions tab the PDF shows the source of the definition looked at, never of an extraction that is not on screen
  const definitionGroups = useMemo(() => (definitions.state.kind === "ready" ? definitionsView.focus ?? [] : []).flatMap((id) => {
    const h = highlightsOf(elementsById.get(id));
    return h.boxes.length ? [{ boxes: h.boxes, approximate: h.approximate, tone: "definition" }] : [];
  }), [definitions.state, definitionsView.focus, elementsById]);

  const select = useCallback((id: string) => {
    setSelected(id);
    const page = firstPage(model.elements.find((e) => e.id === id));
    if (page !== null) setPage(page);
  }, [model]);

  // ── coverage: what ODOS knows about each page (stored data only), the highlight layers and the navigation through passages ──
  const definitionList = definitionsActive && definitions.state.kind === "ready" ? definitions.state.data.definitions : null;
  const coverage = useMemo(() => buildCoverage({ model, rules: reviewedItems, ruleJson: result.live?.ruleJson, extraction: ruleResults?.generation?.status ?? null, definitions: definitionList }),
    [model, reviewedItems, result.live?.ruleJson, ruleResults, definitionList]);
  const order = useMemo(() => documentOrder(model), [model]);
  const navLists = useMemo(() => ({
    rule: navItems("rule", model, coverage, definitionList),
    definition: navItems("definition", model, coverage, definitionList), warning: navItems("warning", model, coverage, definitionList),
  }), [model, coverage, definitionList]);
  const onDefinitions = tab === "definitions";
  const currentOf = (kind: NavKind) => itemNumber(navLists[kind], selected, kind === "definition" && onDefinitions ? definitionsView.selected : null);
  const goTo = (kind: NavKind, item: NavItem) => {
    if (kind === "definition") {
      const d = definitionList?.find((x) => x.id === item.definitionId);
      setTab("definitions");
      if (d) setDefinitionsView({ selected: d.id, focus: d.provenance.elementIds, open: definitionsView.open.includes(d.id) ? definitionsView.open : [...definitionsView.open, d.id] });
    } else setTab("structure"); // the rules and their review sit with the structure
    select(item.elementId);
  };
  const [queued, setQueued] = useState<1 | -1 | null>(null); // a step through the definitions asked for before they were loaded
  const step = (kind: NavKind, direction: 1 | -1) => {
    setNavKind(kind);
    if (kind === "definition" && !definitionList) { setQueued(direction); return; }
    const item = stepFrom(navLists[kind], currentOf(kind), positionOf(element, page, order), direction);
    if (item) goTo(kind, item);
  };
  useEffect(() => {
    if (queued === null || !definitionList) return;
    setQueued(null);
    const item = stepFrom(navLists.definition, 0, positionOf(element, page, order), queued);
    if (item) goTo("definition", item);
  }, [queued, definitionList]); // runs once the definitions arrive; the rest is read as it is then

  // how many definitions the document has, from the stored file's status (cheap; nothing is extracted for it)
  const [definitionCount, setDefinitionCount] = useState<number | null>(null);
  useEffect(() => {
    const job = result.live?.jobId;
    if (!job) return;
    const ac = new AbortController();
    getDefinitionsStatus(job, ac.signal).then((st) => setDefinitionCount(st.state === "current" ? st.count : null), () => undefined);
    return () => ac.abort();
  }, [result.live?.jobId]);

  const rulesExtracted = coverage.extractionRun; // before rule extraction nothing about rules or their review is shown
  const pendingRules = useMemo(() => {
    if (reviewApi.kind !== "ready") return 0;
    const ids = new Set<string>();
    for (const list of coverage.index.ruleSources.values()) for (const r of list) if (r.state === "pending") ids.add(r.ruleId);
    return ids.size;
  }, [coverage, reviewApi.kind]);
  const passages = navLists.rule.length;
  const insights: Insight[] = [];
  if (rulesExtracted) insights.push({
    kind: "rule", label: "Extracted rules", value: reviewedItems?.length ?? 0, stops: passages, current: currentOf("rule"),
    detail: `In ${passages} passage${passages === 1 ? "" : "s"}${pendingRules ? ` · ${pendingRules} awaiting review` : ""}`,
  });
  if (result.live) {
    const known = definitionList ? definitionList.length : definitionCount;
    insights.push({
      kind: "definition", label: "Definitions", value: known, stops: definitionList ? navLists.definition.length : null, current: definitionList ? currentOf("definition") : 0,
      detail: known === null ? "Listed when opened" : "Terms the document defines", loading: queued !== null || (navKind === "definition" && definitionsActive && !definitionList && definitions.state.kind !== "failed"),
    });
  }
  insights.push({
    kind: "warning", label: "Flagged passages", value: navLists.warning.length, stops: navLists.warning.length, current: currentOf("warning"), tone: "warn",
    detail: navLists.warning.length ? "Parser notes, not confirmed errors" : "The parser flagged nothing",
  });

  // what comes next for this document: ontology mapping before the first extraction, then the rules that still wait for a decision
  const nextStep: { step: WorkflowStep; label: string } = !rulesExtracted ? { step: "definitions", label: "Continue to Ontology Mapping" }
    : pendingRules || reviewApi.kind !== "ready" ? { step: "review", label: "Continue to Rule Review" } : { step: "validation", label: "Continue to Compliance Validation" };

  // the highlights: the selected passage (or, on the Definitions tab, the definition looked at) as before, plus the layers switched on
  const live = !!result.live;
  const layers = useMemo(() => ({ rules: prefs.layers.rules && rulesExtracted, definitions: prefs.layers.definitions && live, warnings: prefs.layers.warnings }), [prefs.layers, rulesExtracted, live]);
  const layerBoxes = useMemo(() => {
    const skip = new Set<string>(onDefinitions ? (definitionsView.focus ?? []) : selected ? [selected] : []);
    return layerGroups(page, layers, coverage, elementsById, skip);
  }, [page, layers, coverage, elementsById, onDefinitions, definitionsView.focus, selected]);
  const ownGroups: HighlightGroup[] = onDefinitions ? definitionGroups : (groups ?? (hl.boxes.length ? [{ boxes: hl.boxes, approximate: hl.approximate }] : []));
  const pdfGroups = layerBoxes.length === 0 ? (onDefinitions ? definitionGroups : groups) : [...layerBoxes, ...ownGroups];
  // the page on screen and the selected passage drifted apart (the reader paged on): one quiet way back
  const selectionPage = !onDefinitions && element && hl.boxes.length ? firstPage(element) : null;
  const awayFromSelection = selectionPage !== null && !element!.pages.includes(page);

  const header = <WorkflowNav documentId={result.live?.jobId} documentName={result.filename ?? result.title} documentTitle={result.title} current="document" hasRules={ruleResults !== null} onStep={(step) => onStep?.(step)} onHome={onReset} />;
  if (structureReview) return <LegalStructureReview result={result} pdfUrl={pdfUrl} header={header}
    onBack={(elementId) => { if (elementId) select(elementId); setStructureReview(false); }} />;

  return (
    <main className="workspace demo-result">
      {header}
      <DocumentInsights items={insights} active={navKind} onStep={step}
        end={onStep && <button type="button" className="btn primary" onClick={() => onStep(nextStep.step)}>{nextStep.label}<Icon name="chevron-right" size={16} /></button>} />
      <div className="split" ref={splitRef} style={{ ...splitVars(split), "--min-panel": `${WORKSPACE_MIN_PX}px` } as React.CSSProperties}>
        <section className="pane left" aria-label="Original PDF">
          <PdfViewer url={pdfUrl} page={page} onPageChange={setPage} highlights={hl.boxes} approximate={hl.approximate} groups={pdfGroups}
            toolbarStart={awayFromSelection ? (
              <button type="button" className="pdf-back" onClick={() => setPage(selectionPage!)} title="Show the page of the passage selected in the legal structure">
                <Icon name="target" size={14} />Selection on p. {selectionPage}
              </button>) : null}
            toolbarEnd={<PdfTools minimap={prefs.minimap} onMinimap={(minimap) => setPrefs({ minimap })} layers={prefs.layers} onLayers={(l) => setPrefs({ layers: l })}
              offer={{ rules: rulesExtracted, definitions: !!result.live, warnings: navLists.warning.length }} />}
            footer={rulesExtracted ? <CoverageBar coverage={coverage} page={page} onPage={setPage} /> : undefined}
            sidebar={(ctx) => (prefs.minimap ? <PageMinimap pdf={ctx.pdf} pages={ctx.pages} page={ctx.page} onPage={setPage} stats={coverage.pages} /> : null)} />
        </section>
        <SplitDivider containerRef={splitRef} value={split} onCommit={(f) => setPrefs({ split: f })} minPx={WORKSPACE_MIN_PX} />
        <section className="pane right" aria-label="Recognized legal structure">
          <div className="lsr-document-toolbar"><div className="tabs" role="tablist" aria-label="Document views">
            <button role="tab" aria-selected={tab === "structure"} className={tab === "structure" ? "active" : ""} onClick={() => setTab("structure")}>Legal structure</button>
            <button role="tab" aria-selected={tab === "definitions"} className={tab === "definitions" ? "active" : ""} onClick={() => setTab("definitions")}>Definitions</button>
            <button role="tab" aria-selected={tab === "artifacts"} className={tab === "artifacts" ? "active" : ""} onClick={() => setTab("artifacts")}>Artifacts</button>
          </div><button type="button" className="btn small lsr-open-review" aria-label="Review legal structure" disabled={!result.live} onClick={() => setStructureReview(true)}
            title={result.live ? "Review the recognized legal text" : "Available for a document processed by the backend"}><span>Review<span className="wide-only"> legal structure</span></span></button></div>
          <div className="tabbody">
            {tab === "structure" && (
              <div className={`structure${element ? " open" : ""}${anim ? " anim" : ""}`} ref={structureRef} style={{ "--tree": `${(rowSplit * 1000).toFixed(0)}fr`, "--det": `${((1 - rowSplit) * 1000).toFixed(0)}fr` } as React.CSSProperties}>
                <StructureTree model={model} selectedId={selected} onSelect={select} marks={marks} />
                <RowDivider containerRef={structureRef} value={rowSplit} onChange={(f) => setPrefs({ rowSplit: f })} />
                {element
                  ? <SourceDetail element={element} elements={elementsById} page={page} onGoToPage={setPage} marks={elementMarks} onOpenRule={onOpenRule} review={review} onClose={() => setSelected(null)} references={model.cross_references} onSelect={select} />
                  : <div className="detail-hint"><Icon name="info" size={16} /><span>Select an element to highlight its source text in the PDF.</span></div>}
              </div>
            )}
            {tab === "definitions" && <DefinitionsPanel jobId={result.live?.jobId} filename={result.filename ?? result.title} state={definitions.state} view={definitionsView} onView={setDefinitionsView}
                                                        elements={elementsById} page={page} onGoToPage={setPage} onCheck={definitions.check} onRegenerate={definitions.regenerate} />}
            {tab === "artifacts" && <Artifacts result={result} element={element} full={full} onFull={result.live ? setFull : undefined} />}
          </div>
        </section>
      </div>
    </main>
  );
}

/** What the rule rows need to save a decision: the same review state and actions Rule Review uses (one source of truth). */
export interface RuleReview {
  jobId: string; api: ReviewApi; reviewer: string; setReviewer: (name: string) => void;
  onEntry: (ruleId: string, entry: RuleReviewEntry) => void; onReload: () => Promise<void>;
}

/** One extracted rule of the selected element as a card: type, state, a four-line preview of its text, and the review actions. A decision
 *  can be changed later: only the button of the current state is disabled. Nothing changes on screen until the backend has answered. */
function RuleRow({ rule, mark, sentenceIds, index, review, onOpenRule }: { rule: RuleItem; mark: { state: "accepted" | "pending" | "rejected"; edited: boolean }; sentenceIds: string[]; index: number; review?: RuleReview; onOpenRule?: (ruleId: string) => void }) {
  const r = useReviewActions({ jobId: review?.jobId ?? "", rule, api: review?.api ?? { kind: "unavailable", reason: null }, reviewer: review?.reviewer ?? "", onEntry: review?.onEntry ?? (() => {}), onReload: review?.onReload ?? (async () => {}) });
  const [full, setFull] = useState(false);
  const [overflows, setOverflows] = useState(false);
  const text = useRef<HTMLParagraphElement>(null);
  // "Show full text" only when the preview really cuts the text (measured, so it follows the panel's width)
  useLayoutEffect(() => {
    const el = text.current;
    if (!el || full) return;
    const check = () => setOverflows(el.scrollHeight > el.clientHeight + 1);
    check();
    if (typeof ResizeObserver === "undefined") return;
    const ro = new ResizeObserver(check);
    ro.observe(el);
    return () => ro.disconnect();
  }, [full, rule.title]);
  const editing = r.form === "edit"; // begun in Rule Review and not saved: a decision here would drop it
  const can = !!review && !!r.entry && !r.busy && !editing;
  const icon = mark.state === "accepted" ? "check" : mark.state === "rejected" ? "x" : "clock";
  const kind = rule.type ? rule.type.replace(/_/g, " ").replace(/^./, (c) => c.toUpperCase()) : null;
  return (
    <li className={`elrule ${mark.state}`} data-state={mark.state}>
      <div className="elrule-head">
        <span className="elrule-no">Rule {String(index + 1).padStart(2, "0")}{kind ? <> · <span className="elrule-kind">{kind}</span></> : null}</span>
        <span className="elrule-chips">
          <span className={`rm-chip ${mark.state}`}><Icon name={icon} size={12} />{STATE_LABEL[mark.state]}</span>
          {mark.edited && <span className="rm-chip edited"><Icon name="edit" size={12} />Edited</span>}
          {r.issues && <span className="rm-chip invalid" title="The rule is not valid Rule JSON 3.0 within its rule set"><Icon name="braces" size={12} />Invalid Rule JSON</span>}
        </span>
      </div>
      <p ref={text} className={`elrules-title${full ? "" : " clamp"}`}>{rule.title}</p>
      {(overflows || full) && <button type="button" className="elrule-more" aria-expanded={full} onClick={() => setFull(!full)}>{full ? "Show less" : "Show full text"}</button>}
      {r.issues && (
        <div className="elrule-invalid" role="note">
          <ul>{r.issues.map((i) => <li key={i}>{i}</li>)}</ul>
          <p>It cannot be accepted until it is valid: correct it in Rule Review (Edit), or reject it if the passage is not a rule.</p>
        </div>
      )}
      {sentenceIds.length > 0 && <p className="elrule-src"><Icon name="link" size={12} />Source: {sentenceIds.map((id) => `Satz ${id.split("/").pop()?.replace(/^satz-/, "") ?? id}`).join(", ")}</p>}
      {review && (
        <div className="elrule-actions">
          <button type="button" className="rv-act accept" disabled={!can || mark.state === "accepted" || !!r.issues} aria-busy={r.busy || undefined} title={r.issues ? NOT_ACCEPTABLE : undefined}
                  onClick={() => void r.send("accept")} aria-label={`Accept rule ${rule.id}`}><Icon name="check" size={16} />Accept</button>
          <button type="button" className="rv-act reject" disabled={!can || mark.state === "rejected"} aria-expanded={r.form === "reject"}
                  onClick={() => (r.form === "reject" ? r.cancel() : r.openForm("reject"))} aria-label={`Reject rule ${rule.id}`}><Icon name="x" size={16} />Reject</button>
        </div>
      )}
      {r.form === "reject" && (
        <form className="elrule-reject" onSubmit={(ev) => { ev.preventDefault(); if (r.reason.trim()) void r.send("reject", { reason: r.reason.trim() }); }}>
          <textarea autoFocus={!r.reason} value={r.reason} onChange={(ev) => r.change({ reason: ev.target.value })} rows={2} placeholder="Why is this rule incorrect? (required)" aria-label={`Reason for rejecting ${rule.id}`} />
          <span><button type="submit" className="btn small reject" disabled={!can || !r.reason.trim()}>Reject rule</button>
          <button type="button" className="btn small" onClick={r.cancel}>Cancel</button></span>
        </form>
      )}
      {editing && <p className="elrule-src" role="note"><Icon name="edit" size={12} />You have an unsaved edit of this rule in Rule Review.</p>}
      {r.error && <p className="elrule-error" role="alert">{r.error}</p>}
      {onOpenRule && (
        <button type="button" className="elrule-open" onClick={() => onOpenRule(rule.id)} aria-label={`Open rule ${rule.id} in Rule Review`} title="Opens Rule Review: conditions, exceptions and source references">
          <Icon name="file" size={15} />View full rule details<Icon name="chevron-right" size={14} />
        </button>
      )}
    </li>
  );
}

/** A table as printed: merged cells span their rows and columns (the source text above repeats them per position). */
function TableView({ element: e }: { element: DocElement }) {
  const rows = tableLayout(e.table!);
  const merged = (e.table!.spans ?? []).length;
  return (
    <section className="dsection" aria-label="Table">
      <p className="detail-label">Table{merged ? ` · ${merged} merged cell${merged === 1 ? "" : "s"}` : ""}</p>
      <div className="dtable-scroll"><table className="dtable"><tbody>
        {rows.map((row, r) => <tr key={r}>{row.map((c, k) => (
          <td key={k} rowSpan={c.rowSpan > 1 ? c.rowSpan : undefined} colSpan={c.colSpan > 1 ? c.colSpan : undefined}
              className={c.rowSpan > 1 || c.colSpan > 1 ? "merged" : undefined}>{c.text}</td>
        ))}</tr>)}
      </tbody></table></div>
    </section>
  );
}

/** The symbols of a formula, as its legend defines them; each links to its legend line. */
function FormulaSymbols({ element: e, onSelect }: { element: DocElement; onSelect?: (id: string) => void }) {
  const unchecked = e.variables!.some((v) => v.in_expression == null);
  return (
    <section className="dsection" aria-label="Formula symbols">
      <p className="detail-label">Symbols</p>
      <dl className="kv dvars">{e.variables!.map((v) => (
        <div key={`${v.element_id}:${v.symbol}`} className="dvar">
          <dt><code>{v.symbol}</code></dt>
          <dd>{onSelect ? <button type="button" className="link" onClick={() => onSelect(v.element_id)} title="Show the legend line">{v.description}</button> : v.description}</dd>
        </div>
      ))}</dl>
      {unchecked && <p className="dnote">The formula is printed as an image: the symbols come from its legend and were not checked against the formula.</p>}
    </section>
  );
}

const REF_STATUS = { resolved: "Linked", ambiguous: "Ambiguous", unresolved: "Not found" } as const;

/** Internal references printed in the element, and the passages that refer to it. Only confirmed targets are offered
 *  as links; an ambiguous reference lists its candidates, an unresolved one says that the document has no such unit. */
function References({ element: e, references, elements, onSelect }: { element: DocElement; references?: CrossReference[]; elements?: Map<string, DocElement>; onSelect?: (id: string) => void }) {
  const { outgoing, incoming } = referencesOf(references, e.id);
  if (!outgoing.length && !incoming.length) return null;
  const go = (id: string, label?: string) => {
    const target = elements?.get(id);
    const name = label ?? (target && elements ? legalReference(target, elements) : id);
    return onSelect && target ? <button type="button" className="link" onClick={() => onSelect(id)}>{name}</button> : <span>{name}</span>;
  };
  const sources = [...new Set(incoming.map((r) => r.source_element_id))];
  return (
    <section className="dsection" aria-label="Cross-references">
      {outgoing.length > 0 && <>
        <p className="detail-label">References in this text</p>
        <ul className="drefs">{outgoing.map((r) => (
          <li key={r.id}>
            <q>{r.text}</q>{r.range?.length ? <span className="dnote"> (range {r.range.join("–")}: {r.number})</span> : null}
            <span className={`dref-status ${r.status}`}>{REF_STATUS[r.status]}</span>
            {r.status === "resolved" && r.target_id && <span className="dref-target">→ {go(r.target_id)}</span>}
            {r.status === "ambiguous" && <span className="dref-target">candidates: {(r.candidate_ids ?? []).map((c, i) => <span key={c}>{i ? ", " : ""}{go(c)}</span>)}</span>}
            {r.status === "unresolved" && <span className="dnote"> the document has no {r.kind} {r.number}</span>}
          </li>
        ))}</ul>
      </>}
      {sources.length > 0 && <>
        <p className="detail-label">Referred to by</p>
        <ul className="drefs">{sources.map((id) => <li key={id}>{go(id)}</li>)}</ul>
      </>}
    </section>
  );
}

/** Copies the complete original text of the selected element. */
function CopyText({ text }: { text: string }) {
  const [copied, setCopied] = useState(false);
  return <button type="button" className="srctext-copy" onClick={() => { void navigator.clipboard?.writeText(text).then(() => setCopied(true), () => {}); }}>{copied ? "Copied" : "Copy text"}</button>;
}

export function SourceDetail({ element: e, elements, page, onGoToPage, marks, onOpenRule, review, onClose, references, onSelect }: { onClose?: () => void; element: DocElement | null; elements?: Map<string, DocElement>; page: number; onGoToPage: (page: number) => void; marks?: ElementMarks; onOpenRule?: (ruleId: string) => void; review?: RuleReview; references?: CrossReference[]; onSelect?: (id: string) => void }) {
  if (!e) return <div className="detail empty"><Icon name="info" size={20} /><span>Select an element to highlight its source text in the PDF.</span></div>;
  const reference = elements ? legalReference(e, elements) : `${TYPE_LABELS[e.type] ?? e.type} ${e.marker ?? ""}`.trim();
  const text = fullText(e);
  return (
    <div className="detail" key={e.id}>{/* keyed: another element starts at the top of the details */}
      <div className="detail-head">
        <h3>{reference}</h3>
        <span className="detail-pages">{e.pages.length ? e.pages.map((p) => (
          <button key={p} className="link" onClick={() => onGoToPage(p)} aria-current={p === page ? "page" : undefined}
                  title={`Show page ${p} with the highlighted source text`}><Icon name="file" size={13} />Page {p}</button>
        )) : null}</span>
        {onClose && <button type="button" className="detail-close" onClick={onClose} aria-label="Close details" title="Close details"><Icon name="x" size={16} /></button>}
      </div>
      {e.title && <p className="title">{e.title}</p>}
      <details className="srctext">
        <summary><span className="detail-label">Original source text</span><small>Highlighted in the PDF</small></summary>
        <blockquote className="origtext">{text || <em>(no text)</em>}</blockquote>
        {text && <CopyText key={e.id} text={text} />}
      </details>
      {e.table && e.table.rows.length > 0 && <TableView element={e} />}
      {e.variables && e.variables.length > 0 && <FormulaSymbols element={e} onSelect={onSelect} />}
      <References element={e} references={references} elements={elements} onSelect={onSelect} />
      <details className="techref">
        <summary>Technical details</summary>
        <dl className="kv">
          <dt>Source</dt><dd><code>{e.source_refs.join(", ") || "—"}</code></dd>
          <dt>Element id</dt><dd><code>{e.id}</code></dd>
        </dl>
      </details>
      {marks && marks.rules.length > 0 && (
        <section className="elrules" aria-label="Extracted rules linked to this element">
          <div className="elrules-head">
            <h4>Extracted rules</h4>
            <span className="elrules-count">{marks.rules.length} rule{marks.rules.length === 1 ? "" : "s"}</span>
            {review && (
              <label className="elrules-name">Reviewer
                <input value={review.reviewer} onChange={(ev) => review.setReviewer(ev.target.value)} placeholder="Your name" maxLength={100} aria-label="Reviewing as (your name, saved with each decision)" title="Saved with each decision; not a login." />
              </label>
            )}
          </div>
          <p className="elrules-hint">AI-extracted rules linked to this legal text. Review them before use.</p>
          <ul>
            {marks.rules.map(({ rule, mark, sentenceIds }, i) => <RuleRow key={rule.id} rule={rule} mark={mark} sentenceIds={sentenceIds} index={i} review={review} onOpenRule={onOpenRule} />)}
          </ul>
        </section>
      )}
    </div>
  );
}

function DoclingRaw({ jobId, filename }: { jobId: string; filename: string }) {
  const [json, setJson] = useState("");
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState("");

  async function load() {
    if (json || loading) return;

    setLoading(true);
    setError("");

    try {
      const response = await fetch(
        `/api/jobs/${jobId}/files/docling_raw.json`
      );

      if (!response.ok) {
        throw new Error(`HTTP ${response.status}`);
      }

      const data = await response.json();
      setJson(JSON.stringify(data, null, 2));
    } catch {
      setError("The Docling output could not be loaded.");
    } finally {
      setLoading(false);
    }
  }

  return (
    <details
      className="demo-artifact"
      onToggle={(event) => {
        if (event.currentTarget.open) {
          void load();
        }
      }}
    >
      <summary style={{ cursor: "pointer", padding: "10px 12px" }}>
        <span style={{ display: "inline-flex", width: "calc(100% - 20px)", justifyContent: "space-between", alignItems: "center", gap: "12px", verticalAlign: "middle" }}>
          <h3 style={{ display: "inline", fontSize: "14px", margin: 0 }}>Docling Raw JSON</h3>
          <a className="btn small" href={fileUrl(jobId, "docling_raw.json", true)}
             download={`${filename.replace(/\.pdf$/i, "")}.docling-raw.json`}
             onClick={event => event.stopPropagation()}>Download</a>
        </span>
      </summary>

      {loading && <p role="status">Loading…</p>}

      {error && (
        <p>
          {error}{" "}
          <button type="button" onClick={() => void load()}>
            Try again
          </button>
        </p>
      )}

      {json && (
        <pre
          className="preview demo-code"
          tabIndex={0}
          style={{ maxHeight: "500px", overflow: "auto" }}
        >
          {json}
        </pre>
      )}
    </details>
  );
}


export function Artifacts({ result, element = null, full, onFull }: {
  result: DemoResult;
  element?: DocElement | null;
  full?: boolean;
  onFull?: (full: boolean) => void;
}) {
  const json = (!full && result.live && nodeJson(result.live, element)) || result.json;
  return (
    <div className="demo-artifacts">
      <section className="demo-artifact">
        <div className="demo-artifact-head">
          <h3>Custom Legal JSON</h3>
          {onFull && (
            <div className="demo-toggle" role="group" aria-label="Custom Legal JSON preview">
              {[false, true].map((f) => (
                <button key={String(f)} className="btn small" aria-pressed={!!full === f} onClick={() => onFull(f)}>{f ? "Full document" : "Selected element"}</button>
              ))}
            </div>
          )}
          <a className="btn small" href={result.download.href} download={result.download.name}>Download</a>
        </div>
        <pre className="preview demo-code" tabIndex={0}>{json.replace(/\n$/, "")}</pre>
      </section>
      {result.live && <LlmInputViews result={result} />}
      {result.live && (
        <DoclingRaw
          key={result.live.jobId}
          jobId={result.live.jobId}
          filename={result.filename ?? result.title}
        />
      )}
    </div>
  );
}

export function ArtifactSwitch({ selected, onChange }: { selected: "legal" | "rule"; onChange: (artifact: "legal" | "rule") => void }) {
  return (
    <div className="demo-artifact-tabs" role="group" aria-label="Artifact type">
      <button type="button" className="btn small" aria-pressed={selected === "legal"} onClick={() => onChange("legal")}>Custom Legal JSON</button>
      <button type="button" className="btn small" aria-pressed={selected === "rule"} onClick={() => onChange("rule")}>Rule JSON</button>
    </div>
  );
}

export function RuleJsonPreview({ result, element, full }: { result: DemoResult; element: DocElement | null; full: boolean }) {
  const availableRules = ruleEntries(result.live?.ruleJson);
  const visibleRules = full ? availableRules : rulesForElement(result.live?.ruleJson, element?.id ?? null);
  if (!visibleRules.length) {
    const message = !availableRules.length || full
      ? "No Rule JSON available for this document."
      : element
        ? "No Rule JSON available for this element."
        : "Select an element to view associated Rule JSON.";
    return <p className="demo-artifact-empty" role="status">{message}</p>;
  }
  return <pre className="preview demo-code" tabIndex={0}>{JSON.stringify(visibleRules, null, 2)}</pre>;
}


export function LlmInputViews({ result }: { result: DemoResult }) {
  const live = result.live;
  if (!live) return null;
  const stem = (result.filename ?? result.title).replace(/\.pdf$/i, "");
  const variants = [
    { key: "v1", title: "Reduced LLM input JSON V1", file: "llm_input_v1.json", suffix: "llm-input-v1", data: live.llmInputV1 },
    { key: "v2", title: "LLM applicability input JSON V2", file: "llm_applicability_input_v2.json", suffix: "llm-applicability-input-v2", data: live.llmInputV2 },
  ];
  return <>
    {variants.map(v => <details className="demo-artifact" key={v.key}>
      <summary style={{ cursor: "pointer", padding: "10px 12px" }}>
        <span style={{ display: "inline-flex", width: "calc(100% - 20px)", justifyContent: "space-between", alignItems: "center", gap: "12px", verticalAlign: "middle" }}>
          <h3 style={{ display: "inline", fontSize: "14px", margin: 0 }}>{v.title}</h3>
          {v.data != null && <a className="btn small" href={fileUrl(live.jobId, v.file, true)} download={`${stem}.${v.suffix}.json`} onClick={event => event.stopPropagation()}>Download</a>}
        </span>
      </summary>
      {v.data == null ? <p>This input view is not available. Reprocess the document with the updated backend.</p>
        : <pre className="preview demo-code" tabIndex={0}>{JSON.stringify(v.data, null, 2)}</pre>}
    </details>)}
  </>;
}
