// How a passage is named to the reader: from the document's own markers, whatever kind of document it is, never by an internal id.
import { describe, expect, it } from "vitest";
import { el } from "../testing";
import { citations } from "./citation";

const label = (elements: ReturnType<typeof el>[], id: string) => citations(elements)(id)?.label ?? null;

describe("citations", () => {
  it("cite an EU regulation by article, paragraph and point", () => {
    const elements = [
      el("doc", "document", null, ["ch"]), el("ch", "chapter", "doc", ["art"], { marker: "KAPITEL I" }),
      el("art", "article", "ch", ["p"], { marker: "Artikel 2" }), el("p", "numbered_point", "art", ["a"], { marker: "1." }), el("a", "point", "p", [], { marker: "a)" }),
    ];
    expect(label(elements, "a")).toBe("Artikel 2, point 1 a)");
    expect(citations(elements)("a")?.paragraph).toBe("Artikel 2"); // what results are grouped by
    expect(label(elements, "ch")).toBeNull(); // a chapter is no provision
  });

  it("cite an annex by its deepest number, which holds the ones above it", () => {
    const elements = [el("x", "annex", null, ["n2"], { marker: "ANHANG I" }), el("n2", "numbered_point", "x", ["n211"], { marker: "2." }),
      el("n211", "numbered_point", "n2", ["n2111"], { marker: "2.11." }), el("n2111", "numbered_point", "n211", [], { marker: "2.11.1." })];
    expect(label(elements, "n2111")).toBe("ANHANG I, 2.11.1");
  });

  it("cite a technical standard by clause", () => {
    const elements = [el("c", "clause", null, ["l"], { marker: "5.2" }), el("l", "list_item", "c", ["l2"], { marker: "a)" }), el("l2", "list_item", "l", [], { marker: "2)" })];
    expect(label(elements, "l2")).toBe("Clause 5.2 a) 2)");
    expect(citations(elements)("l2")?.paragraph).toBe("Clause 5");
  });

  it("name nothing for an unknown id, a bare list item or an element without a marker", () => {
    const elements = [el("li", "list_item", null, [], { marker: "a)" }), el("t", "text", null, [])];
    for (const id of ["li", "t", "gone", null, undefined]) expect(citations(elements)(id)).toBeNull();
  });
});
