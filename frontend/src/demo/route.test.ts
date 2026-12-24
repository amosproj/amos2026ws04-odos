// The addresses of the workspace: every place a user can be has one, and only a well-formed one leads somewhere.
import { describe, expect, it } from "vitest";
import { documentHash, parseRoute } from "./route";

describe("addresses", () => {
  it("lead back to the same document, step, result and structure review", () => {
    for (const step of ["document", "definitions", "extraction", "review", "validation"] as const) {
      expect(parseRoute(documentHash("a1", step))).toEqual({ kind: "document", id: "a1", step });
    }
    expect(parseRoute(documentHash("a1", "document", null, true))).toEqual({ kind: "document", id: "a1", step: "document", structure: true });
    expect(documentHash("a1", "validation", { engine: "ruml", id: "r-9" })).toBe("#/documents/a1/validation/ruml/r-9");
    expect(parseRoute("#/documents/a1/validation/ruml/r-9")).toEqual({ kind: "document", id: "a1", step: "validation", result: { engine: "ruml", id: "r-9" } });
  });

  it("name a result only on the validation step", () => {
    expect(documentHash("a1", "review", { engine: "shacl", id: "x" })).toBe("#/documents/a1/review");
    expect(parseRoute("#/documents/a1/review/shacl/x")).toEqual({ kind: "document", id: "a1", step: "review" });
  });

  it("fall back to the nearest place that exists", () => {
    for (const hash of ["", "#", "#/", "#library", "#/documents", "#/documents/", "#/documents/..%2F..%2Fetc", "#/documents/%", "#/other/a1"]) {
      expect(parseRoute(hash), hash).toEqual({ kind: "home" });
    }
    expect(parseRoute("#/documents/a1/unknown")).toEqual({ kind: "document", id: "a1", step: "document" });
    expect(parseRoute("#/documents/a1/validation/other/x")).toEqual({ kind: "document", id: "a1", step: "validation" });
    expect(parseRoute("#/documents/a1/validation/shacl/..%2Fx")).toEqual({ kind: "document", id: "a1", step: "validation" });
    expect(parseRoute("#/legal")).toEqual({ kind: "legal" });
  });
});
