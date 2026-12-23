// @vitest-environment jsdom
// The Rule Extraction page against a faked backend (global fetch): what it shows before an extraction, while one runs, when
// it fails or takes too long, and how it presents the stored Rule JSON, with human review unavailable. The fixtures come from
// ruleTestData.ts (test-only); the application itself contains no sample rules.
import { act } from "react";
import { createRoot, type Root } from "react-dom/client";
import { renderToStaticMarkup } from "react-dom/server";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { ResultView } from "./DemoApp";
import { explainFailure } from "./RuleExtraction";
import { RulesPage } from "./RulesPage.testing";
import type { RuleExtractionStatus } from "./live";
import { ABS1, ABS2, LEGACY_RULES_FILE, NESTED, RULE_DOOR, RULE_FIRE, STORED, demoResult, rule, rulesFile, status } from "./ruleTestData";

vi.mock("../components/PdfViewer", () => ({
  PdfViewer: (p: { url: string; page: number; highlights: unknown[] }) => <div className="pdf-stub" data-page={p.page} data-highlights={p.highlights.length} />,
}));

(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

/** What the faked backend currently has: the latest extraction status (null = none), the stored rules.json (null = none),
 *  and how a POST is answered. `calls` lists every request as "METHOD path". */
interface Backend {
  status: RuleExtractionStatus | null;
  rules: unknown | null;
  post: { status: number; detail?: string; code?: string } | null; // null: accepted, the extraction becomes queued
  down: boolean; // the backend does not answer at all
  preview?: Record<string, unknown>; // extra fields of the preview answer
  calls: string[];
}
let backend: Backend;
const json = (body: unknown, code = 200) => new Response(JSON.stringify(body), { status: code, headers: { "Content-Type": "application/json" } });

function installBackend(initial: Partial<Backend> = {}): Backend {
  backend = { status: null, rules: null, post: null, down: false, calls: [], ...initial };
  vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = String(input);
    const method = init?.method ?? "GET";
    backend.calls.push(`${method} ${url}`);
    if (backend.down) throw new TypeError("network down");
    if (url.endsWith("/rule-extraction/preview")) {
      const { maxModelCalls: limit, articleIds } = JSON.parse(String(init?.body));
      const count = articleIds === null ? 2 : Math.ceil(articleIds.length / 4);
      const availableArticles = [1, 2, 3, 4].map(n => ({ id: `doc/article-${n}`, type: "article", number: String(n), title: `Article title ${n}`, eligible: true }));
      return json({ inputView: "llm_applicability_input_v2.json", modelId: "test-model", chunks: count, articleIds,
        availableArticles, selectedArticleIds: articleIds ?? [],
        sampleArticles: availableArticles.filter(a => articleIds?.includes(a.id)).map(a => ({ ...a, group: 1 })),
        readyChunks: count, blockedChunks: 0, canStart: count > 0, maxModelCalls: limit,
        maximumModelCalls: count * limit, estimatedInitialInputTokens: count * 600,
        maximumOutputTokens: 32000 * count * limit, outputTokensPerCall: 32000, estimateNote: "Estimate only.", ...backend.preview });
    }
    if (url.endsWith("/rule-extraction/stop")) {
      backend.status = { ...status("running"), stopRequested: true };
      return json(backend.status, 202);
    }
    if (url.endsWith("/rule-extraction")) {
      if (method === "POST") {
        if (backend.post) {
          const refused = json({ detail: backend.post.detail }, backend.post.status);
          if (backend.post.code) refused.headers.set("X-ODOS-Error", backend.post.code);
          return refused;
        }
        backend.status = status("queued");
        return json(backend.status, 202);
      }
      return backend.status ? json(backend.status) : json({ detail: "No rule extraction was started for this job." }, 404);
    }
    if (url.endsWith("/files/rules.json")) return backend.rules === null ? json({ detail: "no" }, 404) : json(backend.rules);
    return json({ detail: "unexpected request" }, 500);
  }));
  return backend;
}
const posts = () => backend.calls.filter((c) => c.startsWith("POST") && !c.endsWith("/preview"));

let host: HTMLElement;
let root: Root;
const flush = async (ms = 0) => { await act(async () => { await vi.advanceTimersByTimeAsync(ms); }); };
const mount = async (node: React.ReactElement) => {
  host = document.createElement("div");
  document.body.append(host);
  root = createRoot(host);
  await act(async () => { root.render(node); });
  await flush();
};
// dialogs (the overview, help) are rendered on document.body
const q = <T extends Element = HTMLElement>(sel: string) => document.body.querySelector<T>(sel);
const qa = <T extends Element = HTMLElement>(sel: string) => [...document.body.querySelectorAll<T>(sel)];
const button = (name: string | RegExp) => qa<HTMLButtonElement>("button").find((b) => { const t = (b.textContent ?? "").trim(); return typeof name === "string" ? t === name : name.test(t); });
const click = async (target: Element | null | undefined) => {
  if (target instanceof HTMLButtonElement && target.textContent?.trim() === "Start paid extraction" && target.disabled) {
    const first = q<HTMLInputElement>('.rex-article-picker input[type="checkbox"]:not(:disabled)');
    if (first && !first.checked) {
      await act(async () => { first.click(); }); await flush();
      target = button("Start paid extraction");
    }
  }
  if (!target) throw new Error("nothing to click");
  await act(async () => { (target as HTMLElement).click(); }); await flush();
};
const type = async (input: HTMLInputElement, value: string) => {
  const setValue = Object.getOwnPropertyDescriptor(window.HTMLInputElement.prototype, "value")!.set!;
  await act(async () => { setValue.call(input, value); input.dispatchEvent(new Event("input", { bubbles: true })); });
  await flush();
};
const text = () => document.body.textContent ?? "";
/** The page's text without the review-progress ring (the one real percentage on the page: decisions of people). */
const textWithoutRing = () => { const c = document.body.cloneNode(true) as HTMLElement; c.querySelectorAll(".rv-progress-block").forEach((r) => r.remove()); return c.textContent ?? ""; };
/** Restart Extraction lives in the ⋯ menu: open it first. */
const restart = async () => { await click(q('button[aria-label="More actions"]')); await click(button("Restart Extraction")); };
/** The count beside a review-status filter in the left panel; undefined when that filter is not offered. */
const statusCount = (label: string) => { const row = qa(".rv-status-row").find((r) => r.querySelector(".rv-nav-label")?.textContent === label); return row ? Number(row.querySelector(".rv-count")?.textContent) : undefined; };

/** The citation of each rule in the queue, without the fixtures' "§ 1 " prefix; a rule without a passage of the document has its id there. */
const queued = () => qa(".rex-queue .rex-rule-sub").map((t) => t.textContent!.replace("§ 1 ", ""));
const current = () => q(".rv-card")?.getAttribute("aria-label");
const pager = () => q(".rex-pager-pos")?.textContent?.replace(/^Rule /, ""); // "Rule 1 of 3" → "1 of 3"
const side = () => q(".rv-side")?.textContent ?? "";
const next = () => click(q('button[aria-label="Next rule"]'));
const choices = () => qa<HTMLButtonElement>(".rex-choice");
const view = () => q<HTMLButtonElement>(".rex-view-btn");
const goTitle = () => q(".rv-goto")?.getAttribute("title") ?? "";

beforeEach(() => { vi.useFakeTimers(); Element.prototype.scrollIntoView = () => {}; });
afterEach(() => { act(() => root.unmount()); host.remove(); vi.useRealTimers(); vi.unstubAllGlobals(); });

describe("before an extraction", () => {
  it("names the document, says that its text is ready and what a run costs, and sends nothing to Bedrock", async () => {
    installBackend();
    await mount(<RulesPage start="extraction" result={demoResult()} onBack={() => {}} />);
    expect(q(".crumb-doc")?.textContent).toBe("MusterBauVerordnung.pdf");
    expect(q(".rex-stored")?.textContent).toContain("The recognized text of 83 pages is ready");
    expect(q(".rex-start")?.textContent).toContain("is charged");
    const start = button("Choose what to extract");
    expect(start?.disabled).toBe(false);
    expect(start?.className).toContain("primary");
    expect(posts()).toEqual([]); // only the status of an earlier extraction was asked for
    expect(backend.calls).toEqual(["GET /api/jobs/j1/rule-extraction"]);
  });

  it("has no Ontology / Digital Twin section, upload area, Coming Soon label or mock rules outside the workflow steps", async () => {
    installBackend();
    await mount(<RulesPage start="extraction" result={demoResult()} onBack={() => {}} />);
    const body = q(".rex-body")!.textContent ?? "";
    for (const gone of ["Ontology", "Digital Twin", "Coming Soon", "Upload", "mock", "Auto-Accepted", "80%", "Confidence", "Validation"]) expect(body, gone).not.toContain(gone);
    expect(q('input[type="file"]')).toBeNull();
    expect(qa(".rex-step").map((s) => s.querySelector(".rex-step-label")?.textContent)).toEqual(["Document", "Ontology Mapping", "Rule Extraction", "Rule Review", "Compliance Validation"]);
    expect(qa(".rex-step")[2].className).toContain("current"); // before the rules exist, "Rule Extraction" is the step in progress
    expect(qa(".rex-step")[2].getAttribute("aria-current")).toBe("step");
  });

  it("cannot start without Legal JSON structure or without the backend's job", async () => {
    installBackend();
    await mount(<RulesPage start="extraction" result={demoResult(null, false)} onBack={() => {}} />);
    expect(button("Choose what to extract")?.disabled).toBe(true);
    expect(text()).toContain("The recognized text of this document is not available");
    expect(backend.calls).toEqual([]);
  });

  it("returns to Document Review", async () => {
    installBackend();
    const onBack = vi.fn();
    await mount(<RulesPage start="extraction" result={demoResult()} onBack={onBack} />);
    await click(q('button[aria-label="Back to Document Review"]')); // the "Document" step
    expect(onBack).toHaveBeenCalledTimes(1);
  });

  it("the ODOS logo and Documents go home, the Document step goes back, and none starts an extraction", async () => {
    installBackend();
    const onBack = vi.fn();
    const onHome = vi.fn();
    await mount(<RulesPage start="extraction" result={demoResult()} onBack={onBack} onHome={onHome} />);
    await click(q('button[aria-label="ODOS home"]'));
    expect(onHome).toHaveBeenCalledTimes(1);
    await click(button("Documents"));
    expect(onHome).toHaveBeenCalledTimes(2);
    expect(onBack).not.toHaveBeenCalled();
    await click(q('button[aria-label="Back to Document Review"]'));
    expect(onBack).toHaveBeenCalledTimes(1);
    expect(onHome).toHaveBeenCalledTimes(2);
    expect(vi.mocked(fetch).mock.calls.filter(([, i]) => i?.method === "POST")).toHaveLength(0); // nothing was started
  });

  it("uses the shared header: logo and open document left, steps in the centre, Help right", async () => {
    installBackend();
    await mount(<RulesPage start="extraction" result={demoResult()} onBack={() => {}} />);
    const header = q(".rex-top")!;
    const [brand, center, end] = [...header.children];
    expect(brand.querySelector("button")?.getAttribute("aria-label")).toBe("ODOS home");
    expect(brand.querySelector(".crumbs")?.textContent).toContain("MusterBauVerordnung.pdf");
    expect(header.querySelectorAll(".logo-mark")).toHaveLength(1);
    expect(center.querySelector(".rex-steps")).not.toBeNull();
    const controls = [...end.querySelectorAll("button")].map((b) => b.getAttribute("aria-label") ?? b.textContent);
    expect(controls).toEqual(["Help"]);
  });

  it("mentions the last extraction's failure without hiding the Start button", async () => {
    installBackend({ status: status("failed", { message: "Amazon Bedrock is not configured on the server.", errorCode: "not_configured" }) });
    await mount(<RulesPage start="extraction" result={demoResult()} onBack={() => {}} />);
    expect(text()).toContain("The last attempt to find rules did not work. Finding rules is not available right now.");
    expect(button("Choose what to extract")).not.toBeUndefined();
  });

  it("does not send the user back in a few minutes when the daily limit is used up", () => {
    expect(explainFailure("bedrock_quota")).toMatchObject({ message: "The daily limit of the rule-finding service is used up.", retry: true });
    expect(explainFailure("bedrock_quota").hint).toContain("try again later or tomorrow");
    expect(explainFailure("bedrock_throttled").hint).toContain("in a few minutes");
  });
});

describe("extraction preview", () => {
  it("starts with up to two calls, allows one or three, and keeps call details hidden", async () => {
    installBackend();
    await mount(<RulesPage start="extraction" result={demoResult()} onBack={() => {}} />);
    await click(button("Choose what to extract"));
    expect(posts()).toEqual([]);
    expect(q<HTMLSelectElement>("#rex-call-limit")?.value).toBe("2");
    expect([...q<HTMLSelectElement>("#rex-call-limit")!.options].map(o => o.textContent)).toEqual(["1 call: checked without a model",
      "Up to 2 calls (recommended): one correction where a check finds a clear problem or a missing rule", "Up to 3 calls: with a source check and one correction"]);
    expect(text()).not.toContain("Maximum workflow calls");
    expect(text()).not.toContain("Output token ceiling per call");
    expect(button("Start paid extraction")?.disabled).toBe(true);
    expect(q<HTMLSelectElement>("#rex-scope")?.value).toBe("selected");
    await click(q('input[type="checkbox"]'));
    expect(text()).toContain("600");
    const calls = q<HTMLSelectElement>("#rex-call-limit")!;
    await act(async () => { calls.value = "3"; calls.dispatchEvent(new Event("change", { bubbles: true })); });
    await flush();
    expect(text()).toContain("600");
    expect(text()).not.toContain("Maximum workflow calls");
    await click(button("Start paid extraction"));
    const fetchMock = vi.mocked(fetch);
    const extraction = fetchMock.mock.calls.find(([url, init]) => String(url).endsWith("/rule-extraction") && init?.method === "POST");
    expect(JSON.parse(String(extraction?.[1]?.body))).toEqual({ maxModelCalls: 3, articleIds: ["doc/article-1"] });
    expect(posts()).toHaveLength(1);
  });

  it("allows whole document instead of a checklist and passes the whole scope", async () => {
    installBackend();
    await mount(<RulesPage start="extraction" result={demoResult()} onBack={() => {}} />);
    await click(button("Choose what to extract"));
    const scope = q<HTMLSelectElement>("#rex-scope")!;
    await act(async () => { scope.value = "whole"; scope.dispatchEvent(new Event("change", { bubbles: true })); });
    await flush();
    expect(q(".rex-article-picker")).toBeNull();
    await click(button("Start paid extraction"));
    const request = vi.mocked(fetch).mock.calls.find(([url, init]) => String(url).endsWith("/rule-extraction") && init?.method === "POST");
    expect(JSON.parse(String(request?.[1]?.body))).toEqual({ maxModelCalls: 2, articleIds: null });
  });

  it("says what stays and what a repeated extraction may replace, and sends the chosen number of calls", async () => {
    installBackend({ preview: { preservedRules: 12, decidedRules: 5, replaceableDrafts: 4, worstCaseOutputTokens: 544000 } });
    await mount(<RulesPage start="extraction" result={demoResult()} onBack={() => {}} />);
    await click(button("Choose what to extract"));
    await click(q('input[type="checkbox"]'));
    const facts = Object.fromEntries([...document.querySelectorAll(".rex-facts > div")].map(d => [d.querySelector("dt")!.textContent, d.querySelector("dd")!.textContent]));
    expect(facts).toMatchObject({ "Reviewed rules kept as they are": "5", "Unreviewed drafts it may replace": "4",
                                  "Output token ceiling for this run": "64,000 (up to 544,000 if parts are cut off and read again in smaller ones)" });
    expect(text()).toContain("Rules somebody accepted, rejected or edited stay as they are; a draft nobody decided on is replaced where this run states the same requirement again. New candidates require human review.");
    const calls = q<HTMLSelectElement>("#rex-call-limit")!;
    await act(async () => { calls.value = "1"; calls.dispatchEvent(new Event("change", { bubbles: true })); });
    await flush();
    await click(button("Start paid extraction"));
    const request = vi.mocked(fetch).mock.calls.find(([url, init]) => String(url).endsWith("/rule-extraction") && init?.method === "POST");
    expect(JSON.parse(String(request?.[1]?.body))).toEqual({ maxModelCalls: 1, articleIds: ["doc/article-1"] });
  });

  it("cancel leaves the extraction unstarted", async () => {
    installBackend();
    await mount(<RulesPage start="extraction" result={demoResult()} onBack={() => {}} />);
    await click(button("Choose what to extract"));
    await click(button("Cancel"));
    expect(posts()).toEqual([]);
    expect(q('[aria-label="Extraction preview"]')).toBeNull();
  });
});

describe("Rule JSON 3.0 runs", () => {
  it("names the ontology mappings an update made unusable, and nothing when there are none", async () => {
    const lost = { definitionId: "def-1", term: "Geschosse", objectId: "x#Storey", objectLabel: "Storey", status: "accepted", approval: "automatic", reason: "automatic_match_withdrawn" };
    installBackend({ preview: { ontologyContext: { applicableMappings: 2, definitionsWithMappings: 2, excluded: {}, definitionsState: "current" },
      ontologyUpdate: { at: "2026-12-22T10:00:00Z", causes: ["matcher"], attention: [lost] } } });
    await mount(<RulesPage start="extraction" result={demoResult()} onBack={() => {}} />);
    await click(button("Choose what to extract"));
    await click(q('input[type="checkbox"]'));
    expect(q(".rex-mapping-update")!.textContent).toContain("ODOS now checks matches more strictly. This run does not use this ontology mapping until somebody checks it in Ontology Mapping.");
    expect(q(".rex-mapping-update li")!.textContent).toBe("Geschosse → Storey (matched automatically): the automatic match does not meet the current criteria");
    expect(q(".rex-facts")!.textContent).toContain("2 for 2 definitions");
  });

  it("shows the prompt and the replacement of stored 2.0 rules before starting, and sends no version", async () => {
    installBackend({ preview: { ruleJsonVersion: "3.0", promptVersion: "15", replacedRules: { ruleJsonVersion: "2.0", rules: 64 } } });
    await mount(<RulesPage start="extraction" result={demoResult()} onBack={() => {}} />);
    await click(button("Choose what to extract"));
    await click(q('input[type="checkbox"]'));
    expect(text()).not.toContain("Rule JSON version");
    expect(text()).toContain("Prompt version15");
    expect(text()).toContain("saved 64 rules were extracted as Rule JSON 2.0, which ODOS no longer reads");
    expect(text()).toContain("without being carried over");
    expect(text()).not.toContain("stay as they are; a draft nobody decided on");
    await click(button("Start paid extraction"));
    const request = vi.mocked(fetch).mock.calls.find(([url, init]) => String(url).endsWith("/rule-extraction") && init?.method === "POST");
    expect(JSON.parse(String(request?.[1]?.body))).toEqual({ maxModelCalls: 2, articleIds: ["doc/article-1"] });
  });
});

describe("starting an extraction", () => {
  it("sends one request even when clicked twice, shows an indeterminate progress state and then the stored rules", async () => {
    installBackend();
    const onRulesLoaded = vi.fn();
    await mount(<RulesPage start="extraction" result={demoResult()} onBack={() => {}} onRulesLoaded={onRulesLoaded} />);
    await click(button("Choose what to extract"));
    await click(q('input[type="checkbox"]'));
    const start = button("Start paid extraction")!;
    await act(async () => { start.click(); start.click(); });
    await flush();
    expect(posts()).toEqual(["POST /api/jobs/j1/rule-extraction"]);
    expect(q(".rex-progress")?.getAttribute("aria-busy")).toBe("true");
    expect(q(".rex-progress-title")?.textContent).toBe("Rule extraction is queued");

    backend.status = status("running", { startedAt: new Date().toISOString() });
    await flush(2000);
    expect(q(".rex-progress-title")?.textContent).toBe("Rules are being extracted");
    expect(q(".rex-progress")?.textContent).not.toContain("Amazon Bedrock"); // the heading is provider-neutral
    expect(q(".rex-indeterminate")).not.toBeNull();
    expect(q('[role="progressbar"]')).not.toBeNull();
    expect(q('[role="progressbar"]')?.hasAttribute("aria-valuenow")).toBe(false); // indeterminate: no invented percentage
    expect(q(".rex-progress")?.textContent).not.toMatch(/\d+\s?%/);
    expect(q(".rex-elapsed")?.textContent).toMatch(/^0:0\d$/);
    await flush(5000);
    expect(q(".rex-elapsed")?.textContent).toBe("0:07"); // real time since the backend reported the start
    expect(q(".rex-progress-facts")?.textContent).toContain("Started");

    backend.rules = STORED;
    backend.status = status("completed", { rulesFile: "rules.json" });
    await flush(2000);
    expect(q(".rex-progress")).toBeNull();
    expect(onRulesLoaded).toHaveBeenCalledWith(STORED);
    expect(q(".rex-stored")?.textContent).toContain("The extraction has finished"); // it says so; the reader decides when to go on
    expect(qa(".rex-step")[2].getAttribute("aria-current")).toBe("step");
    await click(button("Open Rule Review"));
    expect(current()).toBe(RULE_DOOR.title); // one rule at a time, the first that waits for a decision
    expect(pager()).toBe("1 of 3");
    expect(qa(".rex-step")[3].getAttribute("aria-current")).toBe("step"); // now: Review
    expect(posts()).toHaveLength(1);
  });

  it("follows an extraction that is already running (409) instead of failing", async () => {
    installBackend({ post: { status: 409, detail: "A rule extraction of this job is already queued or running." } });
    await mount(<RulesPage start="extraction" result={demoResult()} onBack={() => {}} />);
    backend.status = status("running", { startedAt: new Date().toISOString() });
    await click(button("Choose what to extract"));
    await click(button("Start paid extraction"));
    expect(q(".rex-progress-title")?.textContent).toBe("Rules are being extracted");
    expect(q(".alert.error")).toBeNull();
  });

  it("picks up an extraction that is still running when the page opens, without starting another", async () => {
    installBackend({ status: status("running", { startedAt: new Date().toISOString() }) });
    await mount(<RulesPage start="extraction" result={demoResult()} onBack={() => {}} />);
    expect(q(".rex-progress-title")?.textContent).toBe("Rules are being extracted");
    expect(button("Choose what to extract")).toBeUndefined();
    expect(posts()).toEqual([]);
  });

  it("loads the result of an extraction that finished while the page was closed", async () => {
    installBackend({ status: status("completed"), rules: STORED });
    const onRulesLoaded = vi.fn();
    await mount(<RulesPage start="extraction" result={demoResult()} onBack={() => {}} onRulesLoaded={onRulesLoaded} />);
    expect(onRulesLoaded).toHaveBeenCalledWith(STORED);
    expect(q(".rex-stored")?.textContent).toContain("3 extracted rules are stored");
    await click(button("Open Rule Review"));
    expect(pager()).toBe("1 of 3");
    expect(posts()).toEqual([]);
  });
});

describe("failures and timeouts", () => {
  it("shows the backend's refusal (e.g. Bedrock not configured) and allows trying again", async () => {
    installBackend({ post: { status: 503, detail: "Rule extraction is not available: Amazon Bedrock is not configured on the server." } });
    await mount(<RulesPage start="extraction" result={demoResult()} onBack={() => {}} />);
    await click(button("Choose what to extract"));
    await click(button("Start paid extraction"));
    expect(q(".alert.error")?.textContent).toContain("Finding rules is not available right now.");
    expect(button("Try again")?.disabled).toBe(false);
    backend.post = null;
    await click(button("Try again"));
    await click(button("Start paid extraction"));
    expect(posts()).toHaveLength(2);
  });

  it("explains an output-limit failure in plain words, without the backend's message or code", async () => {
    installBackend();
    await mount(<RulesPage start="extraction" result={demoResult()} onBack={() => {}} />);
    await click(button("Choose what to extract"));
    await click(button("Start paid extraction"));
    backend.status = status("failed", { message: "The answer exceeded the output limit. Select fewer provisions.", errorCode: "output_truncated" });
    await flush(2000);
    const alert = q(".alert.error")!;
    expect(alert.textContent).toContain("The selected text is too large for the model.");
    expect(alert.textContent).toContain("Start again with fewer articles"); // what helps: a smaller selection, not another try
    expect(alert.textContent).not.toMatch(/output_truncated|output limit/);
    expect(button("Try again")).toBeDefined();
    expect(q(".rex-progress")).toBeNull();
  });

  it("reports a Bedrock timeout as a failed extraction", async () => {
    installBackend();
    await mount(<RulesPage start="extraction" result={demoResult()} onBack={() => {}} />);
    await click(button("Choose what to extract"));
    await click(button("Start paid extraction"));
    backend.status = status("failed", { message: "Amazon Bedrock did not answer in time.", errorCode: "bedrock_timeout" });
    await flush(2000);
    expect(q(".alert.error")?.textContent).toContain("did not answer in time");
    expect(q(".alert.error")?.textContent).not.toMatch(/bedrock_timeout|Bedrock/);
  });

  it("never shows the internal element-ID message: a refused document gets a plain explanation and can be retried", async () => {
    installBackend({ post: { status: 422, detail: "The requested parts are not part of this document.", code: "invalid_scope" } });
    await mount(<RulesPage start="extraction" result={demoResult()} onBack={() => {}} />);
    await click(button("Choose what to extract"));
    await click(button("Start paid extraction"));
    const alert = q(".alert.error")!;
    expect(alert.textContent).toContain("This document could not be prepared for finding rules.");
    expect(alert.textContent).not.toMatch(/element ID|not part of this document|invalid_scope|422/);
    backend.post = null;
    await click(button("Try again"));
    await click(button("Start paid extraction"));
    expect(posts()).toHaveLength(2);
    expect(q(".rex-progress")).not.toBeNull();
  });

  it("explains a document with nothing to check and offers the way back instead of a pointless retry", async () => {
    installBackend({ post: { status: 422, detail: "This document has no provisions left to find rules in after filtering.", code: "nothing_to_extract" } });
    const onBack = vi.fn();
    await mount(<RulesPage start="extraction" result={demoResult()} onBack={onBack} />);
    await click(button("Choose what to extract"));
    await click(button("Start paid extraction"));
    expect(q(".alert.error")?.textContent).toContain("There are no rules to find in this document.");
    expect(button("Try again")).toBeUndefined();
    await click(q(".rex-statuspanel .btn.primary"));
    expect(onBack).toHaveBeenCalledTimes(1);
    expect(posts()).toHaveLength(1);
  });

  it("explains a failure reported by the worker by its code, without the raw message", async () => {
    installBackend();
    await mount(<RulesPage start="extraction" result={demoResult()} onBack={() => {}} />);
    await click(button("Choose what to extract"));
    await click(button("Start paid extraction"));
    backend.status = status("failed", { message: "The requested parts are not part of this document.", errorCode: "invalid_scope" });
    await flush(2000);
    expect(q(".alert.error")?.textContent).toContain("This document could not be prepared for finding rules.");
    expect(q(".alert.error")?.textContent).not.toMatch(/not part of this document|invalid_scope/);
  });

  it("keeps the interface usable when the connection is lost while waiting, and can check the status again", async () => {
    installBackend();
    await mount(<RulesPage start="extraction" result={demoResult()} onBack={() => {}} />);
    await click(button("Choose what to extract"));
    await click(button("Start paid extraction"));
    backend.down = true;
    await flush(10000);
    expect(q(".alert.warn")?.textContent).toContain("Still waiting for the extraction");
    expect(text()).toContain("may still be running on the server");
    backend.down = false;
    backend.rules = STORED;
    backend.status = status("completed");
    await click(button("Check status"));
    await click(button("Open Rule Review"));
    expect(pager()).toBe("1 of 3");
  });

  it("a failed new extraction keeps the previous results available", async () => {
    installBackend({ rules: STORED, status: status("completed") });
    await mount(<RulesPage result={demoResult(STORED)} onBack={() => {}} />);
    await restart();
    await click(button("Start new extraction"));
    await click(button("Start paid extraction"));
    backend.status = status("failed", { message: "Amazon Bedrock is busy. Try again later.", errorCode: "bedrock_throttled" });
    await flush(2000);
    expect(q(".alert.error")?.textContent).toContain("busy");
    await click(button("Show previous results"));
    expect(pager()).toBe("1 of 3");
  });
});

describe("a stored rules.json", () => {
  it("is shown at once, without any request to the model, and the extraction is not started", async () => {
    installBackend({ status: status("completed"), rules: STORED });
    await mount(<RulesPage result={demoResult(STORED)} onBack={() => {}} />);
    expect(current()).toBe(RULE_DOOR.title);
    expect(button("Choose what to extract")).toBeUndefined();
    expect(posts()).toEqual([]);
  });

  it("is rendered on the first paint, before the backend answered anything", () => {
    installBackend();
    const html = renderToStaticMarkup(<RulesPage result={demoResult(STORED)} onBack={() => {}} />);
    expect(html).toContain("<h1>Rule Review</h1>");
    expect(html).toContain("Türen müssen eine lichte Breite");
  });

  it("Restart Extraction asks for confirmation naming the cost; Cancel sends nothing, confirming sends one request", async () => {
    installBackend({ status: status("completed"), rules: STORED });
    await mount(<RulesPage result={demoResult(STORED)} onBack={() => {}} />);
    await restart();
    const dialog = q('[role="alertdialog"]')!;
    expect(dialog.textContent).toContain("paid request");
    expect(dialog.textContent).toContain("stay in place until this revision is saved");
    expect(posts()).toEqual([]);
    await click(button("Cancel"));
    expect(q('[role="alertdialog"]')).toBeNull();
    expect(posts()).toEqual([]);
    await restart();
    await click(button("Start new extraction"));
    await click(button("Start paid extraction"));
    expect(posts()).toHaveLength(1);
    expect(q(".rex-progress-title")?.textContent).toBe("Rule extraction is queued");
  });
});

describe("the review page: one rule at a time", () => {
  const openStored = async (file: unknown = STORED, onShowInPdf?: (id: string) => void) => {
    installBackend({ status: status("completed"), rules: file });
    await mount(<RulesPage result={demoResult(file)} onBack={() => {}} onShowInPdf={onShowInPdf} />);
  };

  it("shows the original text and ODOS's suggestion of one rule, and the three decisions in the mockup's order", async () => {
    await openStored();
    expect(qa(".rv-card")).toHaveLength(1);
    expect(q("h1")?.textContent).toBe("Rule Review");
    expect(q(".rv-id")?.textContent).toBe("tuer-breite");
    expect(q(".rv-title")?.textContent).toBe(RULE_DOOR.title);
    // the document text is in the PDF beside the rule, not repeated in the page; the cited passage is named in the source control
    expect(q(".rex-quote, .rv-origtext, .rex-source")).toBeNull();
    expect(goTitle()).toContain("Absatz (1)");
    expect(q(".rex-summary-text")).toBeNull(); // the structured rule states the rule: the model's summary adds nothing here
    expect(q(".r3")?.textContent).toContain("Lichte Breite"); // the declared label of the fact, operator and unit as stored
    expect(q(".r3")?.textContent).toContain("0.9");
    expect(q(".r3")?.textContent).toContain("Höhe");
    expect(q(".rex-decide h2")?.textContent).toBe("Is this rule correct?"); // for screen readers; the actions say the rest
    expect(choices().map((b) => b.textContent)).toEqual(["Accept", "Edit", "Reject"]);
    // the rule, then the decision in its sticky action bar
    expect(q(".r3")!.compareDocumentPosition(q(".rv-actionbar .rex-choices")!) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
  });

  it("keeps the record unchanged: the Rule JSON tab shows exactly the stored record, nested structures included", async () => {
    await openStored();
    expect(q(".jsonv-code")).toBeNull(); // no JSON in the default view
    await click(q("#rv-tab-json"));
    const shown = JSON.parse(q(".jsonv-code")!.textContent!);
    expect(shown).toEqual(RULE_DOOR);
    expect(shown.when).toEqual(NESTED);
    await next();
    expect(JSON.parse(q(".jsonv-code")!.textContent!)).toEqual(RULE_FIRE);
  });

  it("shows no confidence value or invented status, and never calls an unflagged rule verified", async () => {
    await openStored();
    expect(text()).not.toMatch(/confidence/i);
    expect(text()).not.toMatch(/auto-?(accepted|verified|approved)/i);
    expect(text()).not.toMatch(/\b(is|are) verified\b/i);
    expect(textWithoutRing()).not.toMatch(/\b\d+\s?%/); // the only percentage is the share of rules people reviewed
    expect(statusCount("Potential issues")).toBe(0); // the checks' findings come with the review state, which is not available here
    expect(statusCount("Pending")).toBe(2); // the third is marked reviewed in the file
  });

  it("states only counts the stored result supports, and shows no technical details panel", async () => {
    await openStored();
    expect(side()).toContain("Rules (3)");
    expect(q(".rv-seg")?.getAttribute("aria-valuenow")).toBe("33"); // one of three rules is marked reviewed in the file
    expect(q(".rv-progress-text")?.textContent).toBe("1 / 3 rules reviewed");
    expect(q(".rex-advanced, .rex-adv-toggle, .rex-tech-list")).toBeNull(); // model, counts and history are not shown (they stay in the data)
    expect(qa(".rex-queue .rex-rule")).toHaveLength(3); // the refused candidate is not a rule
  });

  it("keeps the model identifier, raw IDs and JSON out of the default view", async () => {
    await openStored();
    const shown = text();
    expect(shown).not.toContain("eu.anthropic");
    expect(shown).not.toContain("doc/par-1/abs-1");
    expect(shown).not.toContain("tuer-breite\""); // no JSON
    expect(qa('[role="tab"]').map((t) => [t.textContent, t.getAttribute("aria-selected")])).toEqual([["PDF Preview", "true"], ["Rule JSON", "false"]]); // the document context
  });

  it("handles an empty result", async () => {
    const empty = rulesFile([], { modelId: "m", counts: { proposed: 0 }, rulesRejected: [] });
    await openStored(empty);
    expect(q(".rex-noresults")?.textContent).toContain("produced no rules");
    expect(q(".rv-card")).toBeNull();
  });

  it("copes with a partial result: entries that are not rules are reported, optional fields may be missing", async () => {
    const bare = { id: "bare", type: "requirement", text: "Eine Regel ohne Titel.", src: ["doc/none"], review: { status: "draft" } };
    await openStored(rulesFile([bare, { id: "old" }]));
    expect(text()).toContain("1 entry of the rule set is not a Rule JSON 3.0 rule and cannot be shown");
    expect(pager()).toBe("1 of 1");
    expect(current()).toBe("Eine Regel ohne Titel."); // no title: the sentence
    expect(view()?.disabled).toBe(true);
    expect(q(".rv-srcwarn")?.textContent).toBe("1 source not found"); // a missing source is never hidden
  });

  it("shows a historical Rule JSON 2.0 result as needing a new extraction, never as rules", async () => {
    await openStored(LEGACY_RULES_FILE);
    expect(text()).toContain("These rules need a new extraction");
    expect(text()).toContain("extracted as Rule JSON 2.0, which ODOS no longer reads");
    expect(text()).toContain("are kept on the server as they are");
    expect(qa(".rv-card")).toHaveLength(0);
    expect(posts()).toEqual([]);
    await click(button("Extract the rules again"));
    expect(q('[aria-label="Extraction preview"]')).not.toBeNull();
    expect(posts()).toEqual([]); // the preview never starts a paid request by itself
  });
});

describe("the review queue", () => {
  const open = async (file: unknown = STORED) => {
    installBackend({ status: status("completed"), rules: file });
    await mount(<RulesPage result={demoResult(file)} onBack={() => {}} />);
  };

  it("lists the rules by title and citation, in document order without findings", async () => {
    await open();
    expect(qa(".rex-queue .rex-rule-title").map((t) => t.textContent)).toEqual([RULE_DOOR.title, RULE_FIRE.title, "Regel mit Quelle außerhalb des Dokuments."]);
    expect(queued()).toEqual(["Abs. 1", "Abs. 2", "fremd"]);
    expect(qa(".rex-queue .rex-rule .rex-chips").map((s) => s.textContent)).toEqual(["Pending", "Pending", "Reviewed"]);
  });

  it("searches by id, title and type; Previous and Next then walk the matches", async () => {
    await open();
    const search = q<HTMLInputElement>('input[type="search"]')!;
    await type(search, "brandabschnitt");
    expect(queued()).toEqual(["Abs. 2"]);
    expect(current()).toBe(RULE_FIRE.title);
    await type(search, "lichte Breite");
    expect(queued()).toEqual(["Abs. 1"]);
    await type(search, "gibt es nicht");
    expect(q(".rex-queue .rex-empty")?.textContent).toContain("No rules match");
    expect(q(".rv-center.rex-empty-detail")?.textContent).toContain("No rules match");
    await click(button("Show all rules"));
    expect(pager()).toBe("1 of 3");
  });

  it("filters by review status and by the checks' notices", async () => {
    await open();
    expect(qa(".rv-status-row").map((b) => [b.textContent, b.getAttribute("aria-pressed")])).toEqual([["All statuses3", "true"], ["Pending2", "false"], ["Reviewed (in file)1", "false"], ["Potential issues0", "false"]]);
    await click(button("Reviewed (in file)1"));
    expect(queued()).toEqual(["fremd"]);
  });

  it("lists the rules by provision on request, without dropping any", async () => {
    await open(rulesFile([RULE_FIRE, RULE_DOOR]));
    expect(queued()).toEqual(["Abs. 2", "Abs. 1"]); // no rule has a potential issue: document order
    expect(q(".rex-group-h")).toBeNull();
    const order = q<HTMLSelectElement>('select[aria-label="Order of the rules"]')!;
    await act(async () => { order.value = "document"; order.dispatchEvent(new Event("change", { bubbles: true })); });
    await flush();
    expect(queued()).toEqual(["Abs. 2", "Abs. 1"]);
    expect(qa(".rex-group-h").map((h) => h.textContent)).toEqual(["§ 1 · Türen"]);
  });
});

describe("Human Review without stored decisions", () => {
  it("keeps the three decisions visible but disabled, explains why, and shows the rule as pending", async () => {
    installBackend({ status: status("completed"), rules: STORED });
    await mount(<RulesPage result={demoResult(STORED)} onBack={() => {}} />);
    for (const b of choices()) {
      expect(b.disabled).toBe(true);
      expect(b.title).toContain("cannot be saved right now");
    }
    expect(q(".rv-card")?.textContent).toContain("Review decisions cannot be saved right now");
    expect(q(".rv-card")?.textContent).toContain("stays “Pending Review”");
  });
});

describe("PDF source navigation", () => {
  it("'View in document' hands the source element of the rule to Document Review", async () => {
    installBackend({ status: status("completed"), rules: STORED });
    const onShowInPdf = vi.fn();
    await mount(<RulesPage result={demoResult(STORED)} onBack={() => {}} onShowInPdf={onShowInPdf} />);
    await click(view());
    expect(onShowInPdf).toHaveBeenLastCalledWith(ABS1);
    await next();
    await click(view());
    expect(onShowInPdf).toHaveBeenLastCalledWith(ABS2);
  });

  it("offers exactly one way into the document for the rule's passage", async () => {
    installBackend({ status: status("completed"), rules: STORED });
    await mount(<RulesPage result={demoResult(STORED)} onBack={() => {}} onShowInPdf={() => {}} />);
    expect(qa("button:not([role='tab'])").filter((b) => /document|PDF/i.test(`${b.textContent} ${b.getAttribute("aria-label") ?? ""}`) && b.textContent !== "Documents" && !/Back to Document Review/.test(b.getAttribute("aria-label") ?? ""))).toHaveLength(1);
  });

  it("is unavailable for a rule whose source is not in the document, and never invents a page", async () => {
    installBackend({ status: status("completed"), rules: STORED });
    await mount(<RulesPage result={demoResult(STORED)} onBack={() => {}} onShowInPdf={() => {}} />);
    await next();
    await next();
    expect(view()?.disabled).toBe(true);
    expect(q(".rv-srcwarn")?.textContent).toBe("1 source not found");
    expect(q(".rv-goto")?.hasAttribute("disabled")).toBe(true); // no page is invented
  });

  it("Document Review opens with that element selected, on its page, with its source highlighted", async () => {
    installBackend();
    await mount(<ResultView result={demoResult(STORED)} pdfUrl="blob:pdf" initialSelectedId={ABS2} onReset={() => {}} />);
    expect(q(".pdf-stub")?.getAttribute("data-page")).toBe("4");
    expect(q(".pdf-stub")?.getAttribute("data-highlights")).toBe("1");
    expect(q(".detail")?.textContent).toContain("(2) Brandabschnitte sind zu begrenzen.");
  });

  it("Document Review ignores an unknown element ID", async () => {
    installBackend();
    await mount(<ResultView result={demoResult(STORED)} pdfUrl="blob:pdf" initialSelectedId="doc/unknown" onReset={() => {}} />);
    expect(q(".pdf-stub")?.getAttribute("data-page")).toBe("1");
    expect(q(".pdf-stub")?.getAttribute("data-highlights")).toBe("0");
  });
});

describe("source references", () => {
  const withSource = (id: string, src: unknown[]) => rule(id, `Regel ${id}`, ABS1, {}, { src });
  const open = async (rules: unknown[], onShowInPdf = vi.fn()) => {
    const file = rulesFile(rules);
    installBackend({ status: status("completed"), rules: file });
    await mount(<RulesPage result={demoResult(file)} onBack={() => {}} onShowInPdf={onShowInPdf} />);
    return onShowInPdf;
  };

  it("shows the pages of the passage", async () => {
    await open([RULE_DOOR]);
    expect(goTitle()).toContain("(p. 3)");
  });

  it("shows every primary passage with its name, and opens the first one", async () => {
    const multi = withSource("multi", [{ element: ABS1 }, { element: ABS2 }]);
    const onShowInPdf = await open([multi]);
    expect(goTitle()).toContain("Absatz (1)");
    expect(goTitle()).toContain("Absatz (2)");
    expect(goTitle()).toContain("(p. 3–4)");
    await click(view());
    expect(onShowInPdf).toHaveBeenLastCalledWith(ABS1);
  });

  it("shows context passages in the PDF as related context, apart from the direct source", async () => {
    const ctx = withSource("ctx", [{ element: ABS1, role: "primary" }, { element: ABS2, role: "context" }]);
    await open([ctx]);
    expect(goTitle()).toContain("Absatz (1)");
    expect(goTitle()).not.toContain("Absatz (2)"); // the direct source only
  });

  it("opens the first primary passage that is part of the document", async () => {
    const mixed = withSource("mixed", [{ element: "doc/missing" }, { element: ABS2 }]);
    const onShowInPdf = await open([mixed]);
    expect(q(".rv-srcwarn")?.textContent).toBe("1 source not found"); // the missing passage stays visible
    await click(view());
    expect(onShowInPdf).toHaveBeenLastCalledWith(ABS2);
  });

  it("takes the pages of the cited element, never a page of its own", async () => {
    await open([withSource("own", [ABS1])]);
    expect(goTitle()).toContain("(p. 3)"); // the document element's page, not a made-up one
  });
});

describe("the progress panel", () => {
  it("confirms a partial stop and calls the endpoint that keeps completed responses", async () => {
    installBackend({ status: status("running", { startedAt: new Date().toISOString() }) });
    await mount(<RulesPage start="extraction" result={demoResult()} onBack={() => {}} />);
    await click(button("Stop extraction"));
    expect(q('[role="alertdialog"]')?.textContent).toContain("kept as a partial result");
    await click(q('[role="alertdialog"] .btn.primary'));
    expect(backend.calls).toContain("POST /api/jobs/j1/rule-extraction/stop");
    expect(q(".rex-progress")?.textContent).toContain("Stopping");
    expect(button("Stop extraction")).toBeUndefined();
  });

  it("shows a stop-extraction button that opens a cancellation confirmation dialog", async () => {
    installBackend({ status: status("running", { startedAt: new Date().toISOString() }) });
    await mount(<RulesPage start="extraction" result={demoResult()} onBack={() => {}} />);
    const stopBtn = button(/stop extraction/i);
    expect(stopBtn).toBeDefined();
    await click(stopBtn);
    expect(q('[role="alertdialog"]')).not.toBeNull();
    expect(text()).toContain("Stop the extraction?");
    await click(button(/keep running/i));
    expect(q('[role="alertdialog"]')).toBeNull();
    expect(button(/stop extraction/i)).toBeDefined();
  });

  it("shows a stopping indicator and no cancel button when cancelRequested is true", async () => {
    installBackend({ status: status("running", { startedAt: new Date().toISOString(), cancelRequested: true }) });
    await mount(<RulesPage start="extraction" result={demoResult()} onBack={() => {}} />);
    expect(q(".rex-progress")?.textContent).toContain("Stopping");
    expect(button(/stop|cancel|abort/i)).toBeUndefined();
  });

  it("claims no stage or percentage: only the backend status and the real elapsed time", async () => {
    installBackend({ status: status("running", { startedAt: new Date().toISOString() }) });
    await mount(<RulesPage start="extraction" result={demoResult()} onBack={() => {}} />);
    const panel = q(".rex-progress")!;
    expect(panel.querySelector('[role="progressbar"]')?.getAttribute("aria-label")).toContain("duration unknown");
    expect(panel.textContent).not.toMatch(/\d+\s?%/);
    expect(panel.querySelector('[role="progressbar"]')?.hasAttribute("aria-valuenow")).toBe(false);
    expect(panel.querySelector(".spinner")?.getAttribute("aria-hidden")).toBe("true");
  });

  it("shows a queued extraction as queued, timed from the request", async () => {
    installBackend({ status: status("queued", { requestedAt: new Date(Date.now() - 65_000).toISOString() }) });
    await mount(<RulesPage start="extraction" result={demoResult()} onBack={() => {}} />);
    expect(q(".rex-progress-title")?.textContent).toBe("Rule extraction is queued");
    expect(q(".rex-progress-facts")?.textContent).toContain("Requested");
    expect(q(".rex-elapsed")?.textContent).toBe("1:05");
    expect(q(".rex-progress")?.textContent).toContain("Waiting on the server");
  });

  it("shows hours for a very long run", async () => {
    installBackend({ status: status("running", { startedAt: new Date(Date.now() - 3_725_000).toISOString() }) });
    await mount(<RulesPage start="extraction" result={demoResult()} onBack={() => {}} />);
    expect(q(".rex-elapsed")?.textContent).toBe("1:02:05");
  });
});
