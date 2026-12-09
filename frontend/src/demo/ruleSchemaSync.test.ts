// The frontend's names for rule types and modalities must follow the Rule JSON 3.0 schema, so that no rule is shown without a label.
import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import { describe, expect, it } from "vitest";
import { KIND3_LABEL, MODALITY_LABEL } from "./rule3";

const schema = JSON.parse(readFileSync(fileURLToPath(new URL("../../../backend/schemas/rule-json/3.0/rule.schema.json", import.meta.url)), "utf-8"));
const rule = schema.$defs.Rule.properties;

describe("Rule JSON 3.0 types and modalities, as the frontend names them", () => {
  it("labels exactly the rule types of the schema", () => {
    expect(Object.keys(KIND3_LABEL).sort()).toEqual([...rule.type.enum].sort());
  });
  it("labels exactly the modalities of the schema", () => {
    expect(Object.keys(MODALITY_LABEL).sort()).toEqual([...rule.modality.enum].sort());
  });
});
