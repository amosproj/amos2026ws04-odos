// The Definitions view in a real browser, against the real API, parser, extractor and database: automatic extraction,
// the defining expression apart from its source statement, categories, search, uncertainty, the PDF source, download and
// JSON, regeneration, a structure-review correction and a second document. Both documents are invented laws; nothing
// leaves the machine.
import { execFileSync } from "node:child_process";
import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import type { Page } from "@playwright/test";
import { expect, test } from "./offline";

const SERVER = fileURLToPath(new URL("../../backend/tests/e2e_server.py", import.meta.url));

function syntheticPdf(path: string, flag: "--write-pdf" | "--write-definitions-pdf"): string {
  execFileSync(process.env.ODOS_E2E_PYTHON || "python", [SERVER, flag, path]);
  return path;
}

async function upload(page: Page, path: string) {
  await page.goto("/");
  await page.locator('input[type="file"]').setInputFiles(path);
  await page.getByRole("button", { name: "Process document" }).click();
}

test("the definitions of a processed document are shown with their sources and follow a text correction", async ({ page }, info) => {
  await upload(page, syntheticPdf(info.outputPath("nebelharfengesetz.pdf"), "--write-definitions-pdf"));
  const panel = page.getByRole("region", { name: "Recognized legal structure" });
  await panel.getByRole("tab", { name: "Definitions" }).click(); // extracted during processing: nothing to start

  const list = panel.getByRole("list", { name: "Definitions", exact: true });
  const cards = list.locator("> li");
  await expect(cards).toHaveCount(4);
  await expect(panel.getByRole("group", { name: "Definition summary" }).getByRole("button")).toHaveText(["4Definitions", "2Explicit", "2Embedded", "3With notes"]);
  await expect(cards.locator(".def-term")).toHaveText(["Nebelharfe", "Summkapsel", "Prüfstelle", "Nebelharfe"]); // document order, same terms apart
  await expect(cards.nth(2)).toContainText("Assumed scope");
  // collapsed cards show the defining expression and the category, not the whole statement
  await expect(cards.nth(2).locator(".def-preview")).toHaveText("names für die Prüfung zuständige Stelle");
  await expect(cards.nth(2).locator(".def-tags")).toContainText("Designation");
  await expect(cards.nth(3).locator(".def-tags")).toContainText("Supplement");
  await expect(panel).toContainText("do not necessarily mean a definition is incorrect");
  const pageNumber = page.getByRole("spinbutton", { name: /Page/ });
  await expect(pageNumber).toHaveValue("1");

  // a definition and its source in the original PDF
  await cards.nth(0).locator(".def-toggle").click();
  // the closing exception is a component of its own (Qualifications below), not part of the defining expression
  await expect(cards.nth(0).locator(".def-definiens")).toHaveText("Nebelharfe means ein Instrument mit drei Saiten");
  await expect(cards.nth(0).locator(".def-statement")).toHaveText("„Nebelharfe“ ein Instrument mit drei Saiten, ausgenommen Instrumente aus Glas;");
  await expect(cards.nth(0).locator(".def-statement mark")).toHaveText("ein Instrument mit drei Saiten");
  await expect(cards.nth(0)).toContainText("Im Sinne dieses Gesetzes");
  await expect(cards.nth(0).getByRole("region", { name: "Qualifications" })).toContainText("ausgenommen Instrumente aus Glas");
  await expect(cards.nth(0).getByRole("region", { name: "Other definitions of this term" })).toContainText("§ 3 (2)");
  await expect(pageNumber).toHaveValue("2");
  await expect(page.locator(".pdf-page .hl.tone-definition").first()).toBeVisible();

  // what the surrounding text says about it: apart from the definition, with its own source in the PDF
  await expect(cards.nth(0).locator(".def-tags")).toContainText("1 context item");
  const bounds = cards.nth(0).getByRole("list", { name: "Exclusions and inclusions" });
  await expect(bounds).toContainText("Excludes");
  await expect(bounds).toContainText("Glocken gelten nicht als Nebelharfen.");
  await expect(bounds).toContainText("§ 3 (3)");
  await bounds.getByRole("button", { name: /Show “Glocken gelten nicht als Nebelharfen\.” in the PDF/ }).click();
  await expect(pageNumber).toHaveValue("2");
  await expect(page.locator(".pdf-page .hl.tone-definition").first()).toBeVisible();

  // search and filters
  const search = panel.getByRole("searchbox", { name: "Search definitions" });
  await search.fill("resonanz");
  await expect(cards.locator(".def-term")).toHaveText(["Summkapsel"]);
  await search.fill("");
  await panel.getByRole("combobox", { name: "Filter by uncertainty" }).selectOption("duplicate_term");
  await expect(cards).toHaveCount(2);
  await panel.getByRole("combobox", { name: "Filter by uncertainty" }).selectOption("all");
  await panel.getByRole("combobox", { name: "Filter by definition type" }).selectOption("location:embedded");
  await expect(cards.locator(".def-term")).toHaveText(["Prüfstelle", "Nebelharfe"]);
  await panel.getByRole("combobox", { name: "Filter by definition type" }).selectOption("category:designation");
  await expect(cards.locator(".def-term")).toHaveText(["Prüfstelle"]);
  await panel.getByRole("button", { name: "Clear filters" }).click();
  await expect(cards).toHaveCount(4);

  // the complete Definitions JSON, as a file and in the viewer
  const download = page.waitForEvent("download");
  await panel.getByRole("button", { name: "Download JSON" }).click();
  const file = await download;
  expect(file.suggestedFilename()).toBe("nebelharfengesetz.definitions.json");
  const saved = JSON.parse(readFileSync(await file.path(), "utf-8"));
  expect(saved.version).toBe("1.3");
  expect(saved.definitions[2]).toEqual(expect.objectContaining({ category: "designation", designates: "phrase", validation: { status: "confirmed", reasons: [] } }));
  expect(saved.definitions[2].definiens.text).toBe("für die Prüfung zuständige Stelle");
  expect(saved.definitions[3].category).toBe("supplementary");
  expect(saved.diagnostics).toEqual([]);
  expect(saved.definitions[0].context).toEqual([expect.objectContaining({ type: "exclusion", certainty: "explicit", text: "Glocken gelten nicht als Nebelharfen." })]);
  expect(saved.definitions[2].scope.status).toBe("unresolved"); // Prüfstelle: no scope wording, not used elsewhere
  expect(saved.legalJsonSource).toBe("original");
  expect(saved.definitions.map((d: { term: { original: string } }) => d.term.original)).toEqual(["Nebelharfe", "Summkapsel", "Prüfstelle", "Nebelharfe"]);
  await panel.getByRole("button", { name: "JSON", exact: true }).click();
  await expect(panel.getByRole("region", { name: /Definitions JSON/ })).toContainText('"legalJsonSha256"');
  await panel.getByRole("button", { name: "List", exact: true }).click();

  await panel.getByRole("button", { name: "Extract again" }).click();
  await expect(panel).toContainText("The definitions were extracted again.");
  await expect(cards).toHaveCount(4);

  // a correction in the structure review reaches the definitions without anything being started
  await panel.getByRole("button", { name: "Review legal structure" }).click();
  await page.getByLabel("Reviewing as").fill("E2E Reviewer");
  await page.getByRole("button", { name: "Expand (1) Im Sinne dieses Gesetzes ist" }).first().click();
  const item = page.locator('article[data-element="doc/par-2/abs-1/nr-2"]');
  await item.getByRole("button", { name: "Edit" }).click();
  await item.getByLabel("This element's own text").fill("„Summkapsel“ ein berichtigter Resonanzkörper nach DIN 99071.");
  await item.getByRole("button", { name: "Save text correction" }).click();
  await expect(item).toContainText("edited");
  await page.getByRole("button", { name: "Back to Document" }).click();
  await expect(cards.nth(1)).toContainText("berichtigter Resonanzkörper");
  await expect(panel).toContainText("Text corrections from the structure review are applied");

  // the workflow goes on from here
  await page.getByRole("button", { name: "Continue to Definition Extraction", exact: true }).click();
  await expect(page.getByRole("heading", { name: "Definition Extraction", exact: true })).toBeVisible();
  await page.getByRole("radio", { name: /No ontology available/ }).check();
  await page.getByRole("button", { name: "Skip and continue to Rule Extraction", exact: true }).click();
  await expect(page.getByRole("button", { name: "Preview Rule Extraction" })).toBeVisible();

  // another document shows its own definitions only
  await upload(page, syntheticPdf(info.outputPath("quirlophongesetz-ohne-begriffe.pdf"), "--write-pdf"));
  await panel.getByRole("tab", { name: "Definitions" }).click();
  await expect(panel.getByText("No definitions were found in this document.")).toBeVisible();
  await expect(panel).not.toContainText("Nebelharfe");

  // after a reload the stored document brings its corrected definitions with it
  await page.reload();
  await page.getByRole("button", { name: /nebelharfengesetz\.pdf/ }).first().click();
  await panel.getByRole("tab", { name: "Definitions" }).click();
  await expect(cards).toHaveCount(4);
  await expect(cards.nth(1)).toContainText("berichtigter Resonanzkörper");
});
