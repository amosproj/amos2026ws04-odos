// The simple editor: which values of a Rule JSON 3.0 rule it offers, how typed text becomes a JSON value, and that writing them
// back changes exactly those values (same JSON types) in a copy, never the rule itself. The rule and its values are fictional.
import { describe, expect, it } from "vitest";
import { applyFields, editableFields, parseField, pathKey, type EditField } from "./ruleEdit";

const RULE = {
  id: "r", type: "requirement", modality: "must", subject: "door", title: "Türbreite", text: "Türen müssen mindestens 0,90 m breit sein.",
  when: { op: "and", args: [
    { op: ">", args: [{ fact: "building.storeys" }, 3] },
    { op: "in", args: [{ fact: "building.use" }, ["a", "b"]] }, // a list: changed in the JSON editor
  ] },
  require: { op: "and", args: [
    { op: ">=", args: [{ fact: "door.width" }, { value: 0.9, unit: "m" }] },
    { op: "==", args: [{ fact: "door.self_closing" }, true] },
  ] },
  exceptions: [{ when: { fact: "door.fire_door" }, effect: "replace", text: "Brandschutztüren",
                 require: { op: "==", args: [{ fact: "door.material" }, "A1"] } }],
  src: ["e"],
  review: { status: "draft", origin: "llm" },
};

const field = (fields: EditField[], label: string) => fields.find((f) => f.label === label)!;

describe("editable fields", () => {
  it("offers the values a form can change safely, in reading order, and leaves structure to the JSON editor", () => {
    const fields = editableFields(RULE, null);
    expect(fields.map((f) => [f.label, f.kind, f.value])).toEqual([
      ["Title", "text", "Türbreite"],
      ["Rule (sentence)", "longtext", "Türen müssen mindestens 0,90 m breit sein."],
      ["Applies when: storeys (bound)", "operator", ">"],
      ["Applies when: storeys", "number", 3],
      ["Requirement: width (bound)", "operator", ">="],
      ["Requirement: width", "number", 0.9],
      ["Requirement: self closing", "boolean", true],
      ["Exception 1 (wording)", "longtext", "Brandschutztüren"],
      ["Exception 1, then: material", "text", "A1"],
    ]);
    expect(field(fields, "Requirement: width").unit).toBe("m");
  });

  it("reads typed text as the JSON value of the field's type", () => {
    const fields = editableFields(RULE, null);
    const width = field(fields, "Requirement: width");
    expect(parseField(width, "1,25")).toEqual({ ok: true, value: 1.25 });
    expect(parseField(width, "breit")).toMatchObject({ ok: false });
    expect(parseField(width, "")).toMatchObject({ ok: false });
    expect(parseField({ ...width, kind: "integer" }, "3.5")).toMatchObject({ ok: false, error: expect.stringContaining("whole number") });
    expect(parseField(field(fields, "Requirement: width (bound)"), "=>")).toMatchObject({ ok: false });
    expect(parseField(field(fields, "Requirement: self closing"), false)).toEqual({ ok: true, value: false });
    expect(parseField(field(fields, "Exception 1, then: material"), "  ")).toMatchObject({ ok: false });
  });

  it("writes changed values to their places in a copy: same structure, same JSON types, the rule untouched", () => {
    const before = JSON.stringify(RULE);
    const fields = editableFields(RULE, null);
    const changes = new Map([field(fields, "Requirement: width"), field(fields, "Requirement: self closing"), field(fields, "Applies when: storeys")]
      .map((f, i) => [pathKey(f.path), { path: f.path, value: [1, false, 4][i] }]));
    const edited = applyFields(RULE, changes) as typeof RULE;
    expect(JSON.stringify(RULE)).toBe(before);
    expect(edited.require.args[0]).toEqual({ op: ">=", args: [{ fact: "door.width" }, { value: 1, unit: "m" }] });
    expect(edited.require.args[1]).toEqual({ op: "==", args: [{ fact: "door.self_closing" }, false] });
    expect(edited.when.args[0]).toEqual({ op: ">", args: [{ fact: "building.storeys" }, 4] });
    expect({ ...edited, require: RULE.require, when: RULE.when }).toEqual(RULE); // nothing else changed
  });
});
