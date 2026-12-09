// The main workflow in a real browser: upload → processing → legal structure → rule extraction → review → approved
// export, then a reload that restores everything from the database. The document is an invented law, the model a fake.
import { execFileSync } from "node:child_process";
import { readFileSync, writeFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import type { Page } from "@playwright/test";
import { expect, test } from "./offline";

const SERVER = fileURLToPath(new URL("../../backend/tests/e2e_server.py", import.meta.url));

function syntheticPdf(path: string): string {
  execFileSync(process.env.ODOS_E2E_PYTHON || "python", [SERVER, "--write-pdf", path]);
  return path;
}

async function upload(page: Page, path: string) {
  await page.goto("/");
  await page.locator('input[type="file"]').setInputFiles(path);
  await page.getByRole("button", { name: "Process document" }).click();
}

test("a processed document is extracted, reviewed, exported and still there after a reload", async ({ page }, info) => {
  await upload(page, syntheticPdf(info.outputPath("quirlophongesetz.pdf")));

  // the structure the real parser read from the (synthetic) conversion
  const structure = page.getByRole("region", { name: "Recognized legal structure" });
  await expect(structure).toContainText("Anwendungsbereich");
  await expect(structure).toContainText("Glimmrad");

  await page.getByRole("button", { name: "Continue to Definition Extraction", exact: true }).click();
  await expect(page.getByRole("heading", { name: "Definition Extraction", exact: true })).toBeVisible();
  await page.getByRole("radio", { name: /No ontology available/ }).check();
  await page.getByRole("button", { name: "Skip and continue to Rule Extraction", exact: true }).click();
  await page.getByRole("button", { name: "Preview Rule Extraction" }).click();
  const preview = page.getByRole("region", { name: "Extraction preview" });
  await preview.getByLabel("Document scope").selectOption("whole");
  await preview.getByRole("button", { name: "Start paid extraction" }).click(); // answered by the fake model

  // the finished extraction opens the review, at the scope that decides where the rules apply
  await expect(page.getByRole("heading", { name: "Rule Review" })).toBeVisible();
  const decide = page.getByRole("region", { name: "Your decision" });
  await expect(decide.getByRole("heading", { name: "Is this scope correct?" })).toBeAttached();
  await decide.getByLabel("Reviewing as (your name, saved with each decision)").fill("E2E Reviewer");
  await decide.getByLabel("Open the next pending rule after a decision").uncheck();
  const next = page.getByRole("button", { name: "Next rule" });

  // a rule alone cannot be exported while the scope that governs it is undecided
  await next.click();
  await expect(page.getByRole("article", { name: "Breite des Glimmrads" })).toContainText("37 mm");
  await decide.getByRole("button", { name: "Accept", exact: true }).click();
  await expect(decide.getByRole("status")).toContainText("Accepted");
  await expect(page.getByText(/Export blocked: 1 scope/)).toBeVisible();

  await next.click();
  await expect(page.getByRole("article", { name: "Taschenquirlophone" })).toContainText("20 mm");
  await decide.getByRole("button", { name: "Reject" }).click();
  await decide.getByLabel("Why is this rule incorrect? (required)").fill("Fictional reason");
  await decide.getByRole("button", { name: "Reject rule" }).click();
  await expect(decide.getByRole("status")).toContainText("Rejected");

  const previous = page.getByRole("button", { name: "Previous rule" });
  await previous.click();
  await previous.click();
  await decide.getByRole("button", { name: "Accept", exact: true }).click();
  await expect(decide.getByRole("status")).toContainText("Accepted");
  await expect(page.getByText(/Export blocked/)).toHaveCount(0);

  const download = page.waitForEvent("download");
  await page.getByRole("button", { name: "Download approved rules (1)" }).click();
  const exported = JSON.parse(readFileSync(await (await download).path(), "utf-8"));
  expect(exported.schemaVersion).toBe("3.0");
  expect(exported.rules.map((r: { id: string; review: { status: string } }) => [r.id, r.review.status])).toEqual([["r-width", "approved"]]);

  // a reload forgets the page's state: the document and the decisions come back from the API and the database
  await page.reload();
  await page.getByRole("button", { name: /quirlophongesetz\.pdf/ }).first().click();
  await page.getByRole("button", { name: "Continue to Definition Extraction", exact: true }).click();
  await expect(page.getByRole("heading", { name: "Definition Extraction", exact: true })).toBeVisible();
  await page.getByRole("radio", { name: /No ontology available/ }).check();
  await page.getByRole("button", { name: "Skip and continue to Rule Extraction", exact: true }).click();
  // Explicit extraction-step navigation keeps existing rules available without running the model again.
  await page.getByRole("button", { name: "Open Rule Review", exact: true }).click();
  await expect(page.getByRole("heading", { name: "Rule Review" })).toBeVisible();
  await expect(page.getByRole("region", { name: "Extracted rules" })).toContainText("2 / 2 reviewed");
  await expect(page.getByRole("button", { name: "Download approved rules (1)" })).toBeEnabled();
});

test("a file that is not a PDF is refused with an explanation", async ({ page }, info) => {
  const path = info.outputPath("not-really.pdf");
  writeFileSync(path, "this is not a PDF");
  await upload(page, path);
  await expect(page.getByRole("alert")).toContainText(/PDF/);
  await expect(page.getByRole("button", { name: /Continue to (Definition|Rule) Extraction/ })).toHaveCount(0);
});
