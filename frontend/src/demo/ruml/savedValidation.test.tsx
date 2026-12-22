// How the saved results of a document say what they are: whether their inputs are still the document's own, and that a result only
// the server's memory holds is not one of them.
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";
import { SavedBadge, SavedResultNote } from "./SavedValidation";
import type { RumlRunResult, SavedChange } from "./rumlApi";

const words = (html: string) => html.replace(/<[^>]+>/g, " ").replace(/\s+/g, " ").trim();
const twinChanged: SavedChange = { what: "twin", text: "another digital twin was used since" };
const engineChanged: SavedChange = { what: "engine", text: "the RUML engine binary changed" };
const result = (over: Record<string, unknown>, saved?: RumlRunResult["saved"]) =>
  ({ run: { id: "r1", inputs: { ruleSource: { kind: "job" } }, ...over }, saved }) as unknown as RumlRunResult;

describe("the badge of a saved result", () => {
  const badge = (current: boolean, changes: SavedChange[] = []) => words(renderToStaticMarkup(<SavedBadge state={{ current, changes }} />));
  it("names what it compares, so that it cannot be read as the newest or the opened result", () => {
    expect(badge(true)).toBe("Inputs unchanged");
    expect(badge(false, [twinChanged])).toBe("Inputs changed");
    expect(badge(false, [twinChanged, engineChanged])).toBe("Inputs changed");
    expect(badge(false, [engineChanged])).toBe("Engine changed"); // nothing the user gave has changed
  });
});

describe("the note on an opened RUML result", () => {
  const note = (r: RumlRunResult) => words(renderToStaticMarkup(<SavedResultNote result={r} />));
  it("tells a saved result from one that only the server's memory holds, and why it is not saved", () => {
    const at = { savedAt: "2026-12-01T10:00:00Z" };
    expect(note(result({ saved: true }, { ...at, current: true, changes: [] }))).toMatch(/^Inputs unchanged Saved result of .*still the ones this document uses\.$/);
    expect(note(result({ saved: true }, { ...at, current: false, changes: [twinChanged] }))).toMatch(/^Inputs changed Saved result of .*another digital twin was used since\. It describes the inputs of that run/);
    expect(note(result({ inputs: { ruleSource: { kind: "upload" } } }))).toMatch(/^Temporary This result is not saved\. It was made with an uploaded rule file.* It is lost when the server restarts/);
    expect(note(result({ saved: false, saveError: "disk full" }))).toMatch(/^Temporary This result is not saved\. It could not be saved with the document \(disk full\)\./);
  });
});
