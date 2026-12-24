// @vitest-environment jsdom
// Unsaved work: kept while the user is elsewhere, forgotten once saved or cancelled, and the reason the browser asks before the tab closes.
import { act } from "react";
import { createRoot, type Root } from "react-dom/client";
import { afterEach, beforeEach, describe, expect, it } from "vitest";
import { clearDrafts, readDraft, useDrafts, useUnloadGuard, writeDraft } from "./drafts";

(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;
let host: HTMLElement;
let root: Root;
function Page() {
  useUnloadGuard();
  const has = useDrafts();
  return <p>{has("rule:j1:") ? "unsaved" : "saved"}</p>;
}
const asks = () => { const e = new Event("beforeunload", { cancelable: true }); window.dispatchEvent(e); return e.defaultPrevented; };
beforeEach(() => { host = document.createElement("div"); document.body.append(host); root = createRoot(host); act(() => root.render(<Page />)); });
afterEach(() => { act(() => root.unmount()); host.remove(); });

describe("drafts", () => {
  it("are kept by key and make the browser ask until each is saved or cancelled", () => {
    expect(asks()).toBe(false);
    act(() => writeDraft("rule:j1:a", { text: "changed" }));
    act(() => writeDraft("rule:j2:a", { text: "other document" }));
    expect(host.textContent).toBe("unsaved");
    expect(readDraft("rule:j1:a")).toEqual({ text: "changed" });
    expect(asks()).toBe(true);
    act(() => writeDraft("rule:j1:a", null));
    expect(host.textContent).toBe("saved"); // the other document's draft is not this one's
    expect(asks()).toBe(true);
    act(() => writeDraft("rule:j2:a", null));
    expect(asks()).toBe(false);
  });

  it("of an earlier extraction are forgotten, those of the current one are kept", () => {
    act(() => { writeDraft("rule:j1:a:old", 1); writeDraft("rule:j1:a:new", 2); writeDraft("structure:j1:p", 3); });
    let forgotten: string[] = [];
    act(() => { forgotten = clearDrafts("rule:j1:", new Set(["rule:j1:a:new"])); });
    expect(forgotten).toEqual(["rule:j1:a:old"]); // so that the page can say so
    expect([readDraft("rule:j1:a:old"), readDraft("rule:j1:a:new"), readDraft("structure:j1:p")]).toEqual([null, 2, 3]);
  });
});
