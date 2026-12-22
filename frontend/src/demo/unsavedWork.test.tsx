// @vitest-environment jsdom
// What a reviewer typed but has not saved: it stays with its rule while others are looked at, is gone once cancelled, and nothing of
// it is sent on the way.
import { act } from "react";
import { createRoot, type Root } from "react-dom/client";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { RulesPage } from "./RulesPage.testing";
import { demoResult, generation, RULE_DOOR, RULE_FIRE, rulesFile, status } from "./ruleTestData";

(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;
vi.mock("../components/PdfViewer", () => ({ PdfViewer: () => <div className="pdf-stub" /> }));

const json = (body: unknown, code = 200) => new Response(JSON.stringify(body), { status: code, headers: { "content-type": "application/json" } });
const FILE = rulesFile([RULE_DOOR, RULE_FIRE]);
let writes: string[];
let hashes: Record<string, string>; // the content of each rule, as the backend hashes it
let extraction: string;
let host: HTMLElement;
let root: Root;
/** The rules as the latest extraction left them. */
const file = () => ({ ...FILE, _generation: { ...FILE._generation, generatedAt: extraction } });
const settle = async () => { for (let i = 0; i < 10; i++) await act(async () => { await Promise.resolve(); }); };
const q = <T extends Element = HTMLElement>(sel: string) => host.querySelector<T>(sel);
const press = async (el: Element | null | undefined) => { if (!el) throw new Error(`nothing to click in: ${host.textContent}`); await act(async () => { (el as HTMLElement).click(); }); await settle(); };
const choice = (name: string) => [...host.querySelectorAll<HTMLButtonElement>(".rex-choice")].find((b) => b.textContent === name);
const reason = () => q<HTMLTextAreaElement>(".rex-form textarea");
const type = async (el: HTMLTextAreaElement, value: string) => {
  await act(async () => { Object.getOwnPropertyDescriptor(HTMLTextAreaElement.prototype, "value")!.set!.call(el, value); el.dispatchEvent(new Event("input", { bubbles: true })); });
};
const mount = async () => {
  host = document.createElement("div"); document.body.append(host); root = createRoot(host);
  await act(async () => { root.render(<RulesPage result={demoResult(file())} onBack={() => {}} />); });
  await settle();
};
const unmount = () => { act(() => root.unmount()); host.remove(); };

beforeEach(async () => {
  writes = [];
  extraction = generation.generatedAt as string;
  hashes = Object.fromEntries([RULE_DOOR, RULE_FIRE].map((r) => [r.id, r.id.padEnd(64, "0")]));
  window.localStorage.clear(); window.localStorage.setItem("odos.reviewer", "Dana");
  Element.prototype.scrollIntoView = () => {}; window.scrollTo = () => {};
  vi.stubGlobal("fetch", vi.fn(async (url: string, init?: RequestInit) => {
    if (init?.method && init.method !== "GET") writes.push(url);
    if (url.endsWith("/rule-extraction")) return json(status("completed"));
    if (url.endsWith("/files/rules.json")) return json(file());
    if (url.endsWith("/rule-reviews")) return json({ extractionId: extraction, criteriaVersion: 1, counts: { pending: 2, accepted: 0, rejected: 0, edited: 0 }, earlierExtractionEvents: 0, schemaVersion: "3.0",
      rules: Object.fromEntries([RULE_DOOR, RULE_FIRE].map((r) => [r.id, { ruleSha256: hashes[r.id], state: "pending", edited: false, verification: "unverified", lastEventId: 0 }])) });
    return json({ detail: "not found" }, 404);
  }));
  await mount();
});
afterEach(() => { unmount(); vi.unstubAllGlobals(); });

describe("a new extraction", () => {
  const start = async () => {
    await press(choice("Reject"));
    await type(reason()!, "Wrong width");
    const title = q(".rv-card")!.getAttribute("aria-label");
    unmount();
    extraction = "2026-12-20T08:00:00+00:00";
    return async () => { await mount(); for (let i = 0; i < 3 && q(".rv-card")!.getAttribute("aria-label") !== title; i++) await press(q('button[aria-label="Next rule"]')); };
  };

  it("that leaves the rule as it is keeps what was typed for it", async () => {
    const again = await start();
    await again();
    expect(reason()!.value).toBe("Wrong width");
    expect(host.textContent).not.toContain("Unsaved text for");
  });

  it("that changed the rule never offers the text for the new content, and says that it was removed", async () => {
    const again = await start();
    hashes = Object.fromEntries(Object.keys(hashes).map((id) => [id, "f".repeat(64)]));
    await again();
    expect(reason()).toBeNull();
    expect(host.textContent).toContain("Unsaved text for 1 rule was removed, because the rule has changed since it was typed.");
  });
});

describe("a rejection that was started", () => {
  it("is still there after other rules, and after the page was left and opened again", async () => {
    const title = () => q(".rv-card")!.getAttribute("aria-label");
    const first = title();
    await press(choice("Reject"));
    await type(reason()!, "Wrong width");
    await press(q('button[aria-label="Next rule"]'));
    expect(title()).not.toBe(first);
    expect(reason()).toBeNull(); // the other rule shows nothing of it
    expect(q(".rex-queue")!.textContent).toContain("Unsaved"); // and the list says where something is unsaved
    await press(q('button[aria-label="Previous rule"]'));
    expect(reason()!.value).toBe("Wrong width");

    unmount();
    await mount();
    while (title() !== first) await press(q('button[aria-label="Previous rule"]'));
    expect(reason()!.value).toBe("Wrong width");
    expect(writes).toEqual([]);
  });

  it("is gone once it was cancelled", async () => {
    await press(choice("Reject"));
    await type(reason()!, "Wrong width");
    await press([...host.querySelectorAll("button")].find((b) => b.textContent === "Cancel"));
    await press(q('button[aria-label="Next rule"]'));
    await press(q('button[aria-label="Previous rule"]'));
    expect(reason()).toBeNull();
    expect(q(".rex-queue")!.textContent).not.toContain("Unsaved");
    const asked = new Event("beforeunload", { cancelable: true });
    window.dispatchEvent(asked);
    expect(asked.defaultPrevented).toBe(false);
  });
});
