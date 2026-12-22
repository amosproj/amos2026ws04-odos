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

  await page.getByRole("button", { name: "Continue to Ontology Mapping", exact: true }).click();
  await expect(page.getByRole("heading", { name: "Ontology Mapping", exact: true })).toBeVisible();
  await page.getByRole("radio", { name: /No ontology available/ }).check();
  await page.getByRole("button", { name: "Skip and continue to Rule Extraction", exact: true }).click();
  await page.getByRole("button", { name: "Choose what to extract" }).click();
  const preview = page.getByRole("region", { name: "Extraction preview" });
  await preview.getByLabel("Document scope").selectOption("whole");
  await preview.getByRole("button", { name: "Start paid extraction" }).click(); // answered by the fake model

  // the finished extraction is announced; the review opens at the scope that decides where the rules apply
  await expect(page.getByText("The extraction has finished")).toBeVisible();
  await page.getByRole("button", { name: "Open Rule Review" }).click();
  await expect(page.getByRole("heading", { name: "Rule Review" })).toBeVisible();
  const decide = page.getByRole("region", { name: "Your decision" });
  await expect(decide.getByRole("heading", { name: "Is this scope correct?" })).toBeAttached();
  await decide.getByLabel("Reviewing as (your name, saved with each decision)").fill("E2E Reviewer");
  await decide.getByLabel("Then open the next pending rule").uncheck();
  const next = page.getByRole("button", { name: "Next rule" });

  // a rule alone cannot be exported while the scope that governs it is undecided
  await next.click();
  await expect(page.getByRole("article", { name: "Breite des Glimmrads" })).toContainText("37 mm");
  await decide.getByRole("button", { name: "Accept", exact: true }).click();
  await expect(decide.getByRole("status")).toContainText("Accepted");
  // the backend's export plan says why nothing can be exported; the download stays off and the server refuses the export
  await expect(page.getByText("The accepted rule cannot be exported: it is waiting for scope s-law, which is not accepted.").first()).toBeVisible();
  await expect(page.getByRole("button", { name: "Download approved rules (0 of 1)" })).toBeDisabled();
  const approvedExport = `/api/jobs/${page.url().split("/documents/")[1].split("/")[0]}/rule-reviews/approved-export`;
  const refused = await page.request.get(approvedExport);
  expect(refused.status()).toBe(422);
  expect((await refused.json()).exportPlan).toMatchObject({ status: "blocked", needsAcknowledgement: false });

  await next.click();
  await expect(page.getByRole("article", { name: "Taschenquirlophone" })).toContainText("20 mm");
  await decide.getByRole("button", { name: "Reject" }).click();
  await decide.getByLabel("Why is this rule incorrect? (required)").fill("Fictional reason");
  await decide.getByRole("button", { name: "Reject rule" }).click();
  await expect(decide.getByRole("status")).toContainText("Rejected");

  const previous = page.getByRole("button", { name: "Previous rule" });
  await previous.click();
  await previous.click();
  // the scope names a class of objects and no condition: a check leaves that open, so accepting it needs a reason
  await decide.getByRole("button", { name: "Accept", exact: true }).click();
  await decide.getByLabel("Why can this scope be accepted as it is? (required)").fill("Fictional reason: every object of the rules is of this class");
  await decide.getByRole("button", { name: "Accept scope" }).click();
  await expect(decide.getByRole("status")).toContainText("Accepted");

  // the rejected rule is an exception (a derogation) of the width rule. Rejected as incorrectly extracted, the exception
  // still applies: the width rule is not exported without it, and the server refuses the export
  const plan = async () => {
    const response = await page.request.get(approvedExport);
    return { status: response.status(), body: await response.json() };
  };
  await expect(page.getByText("The accepted rule cannot be exported: it is waiting for rejected derogation (exception unresolved) x-pocket.").first()).toBeVisible();
  await expect(page.getByRole("button", { name: "Download approved rules (0 of 1)" })).toBeDisabled();
  const stillRefused = await plan();
  expect(stillRefused.status).toBe(422);
  expect(stillRefused.body.exportPlan).toMatchObject({ status: "blocked", needsAcknowledgement: false });

  // only an explicit, justified decision that the exception does not apply lets the width rule be exported without it
  await next.click();
  await next.click();
  await expect(page.getByRole("article", { name: "Taschenquirlophone" })).toContainText("20 mm");
  await decide.getByRole("button", { name: "Accept", exact: true }).click();
  await expect(decide.getByRole("status")).toContainText("Accepted");
  await decide.getByRole("button", { name: "Reject" }).click();
  await decide.getByRole("radio", { name: /The exception does not apply/ }).check();
  await decide.getByLabel(/Why does the exception not apply/).fill("Fictional justification");
  await decide.getByRole("button", { name: "Record: exception does not apply" }).click();
  await expect(decide.getByRole("status")).toContainText("the exception does not apply");
  await expect(page.getByText(/Export blocked/)).toHaveCount(0);
  await expect(page.getByText(/exported without derogation x-pocket/).first()).toBeVisible();

  const download = page.waitForEvent("download");
  await page.getByRole("button", { name: "Download approved rules (1)" }).click();
  const exported = JSON.parse(readFileSync(await (await download).path(), "utf-8"));
  expect(exported.schemaVersion).toBe("3.0");
  expect(exported.rules.map((r: { id: string; review: { status: string } }) => [r.id, r.review.status])).toEqual([["r-width", "approved"]]);
  expect(exported._generation.review.omittedDerogations).toMatchObject([{ rule: "r-width", derogation: "x-pocket", justification: "Fictional justification" }]);

  // a reload forgets the page's state: the address leads back to the review, the decisions come from the API and the database
  await page.reload();
  await expect(page.getByRole("heading", { name: "Rule Review" })).toBeVisible();
  await expect(page.getByRole("region", { name: "Extracted rules" })).toContainText("2 / 2 rules reviewed");

  // and from the library, through the steps
  await page.goto("/");
  await page.getByRole("button", { name: /quirlophongesetz\.pdf/ }).first().click();
  await expect(page.getByRole("button", { name: "Continue to Compliance Validation" })).toBeVisible(); // nothing waits for a decision
  await page.getByRole("navigation", { name: "Document workflow" }).getByRole("button", { name: /Ontology Mapping/ }).click();
  await expect(page.getByRole("heading", { name: "Ontology Mapping", exact: true })).toBeVisible();
  await page.getByRole("radio", { name: /No ontology available/ }).check();
  await page.getByRole("button", { name: "Skip and continue to Rule Extraction", exact: true }).click();
  // Explicit extraction-step navigation keeps existing rules available without running the model again.
  await page.getByRole("button", { name: "Open Rule Review", exact: true }).click();
  await expect(page.getByRole("heading", { name: "Rule Review" })).toBeVisible();
  await expect(page.getByRole("region", { name: "Extracted rules" })).toContainText("2 / 2 rules reviewed");
  await expect(page.getByRole("button", { name: "Download approved rules (1)" })).toBeEnabled();
});

test("a file that is not a PDF is refused with an explanation", async ({ page }, info) => {
  const path = info.outputPath("not-really.pdf");
  writeFileSync(path, "this is not a PDF");
  await upload(page, path);
  await expect(page.getByRole("alert")).toContainText(/PDF/);
  await expect(page.getByRole("button", { name: /Continue to (Definition|Rule) Extraction/ })).toHaveCount(0);
});
