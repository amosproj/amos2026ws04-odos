// Batch upload in a real browser against the real API and database: several PDFs (and one that is not a PDF) are chosen
// at once, uploaded one after another and processed by the backend's queue, each as its own document. A completed one
// opens while the next is still being processed, a queued one is cancelled and processed again, and after a reload the
// library shows every document. The documents are invented laws; one of them takes a few seconds to "convert".
import { execFileSync } from "node:child_process";
import { writeFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import type { Page } from "@playwright/test";
import { expect, test } from "./offline";

const SERVER = fileURLToPath(new URL("../../backend/tests/e2e_server.py", import.meta.url));

function syntheticPdf(path: string, kind: "--write-pdf" | "--write-slow-pdf" = "--write-pdf"): string {
  execFileSync(process.env.ODOS_E2E_PYTHON || "python", [SERVER, kind, path]);
  return path;
}

const queue = (page: Page) => page.getByRole("region", { name: "Processing queue" });
const item = (page: Page, name: string) => queue(page).getByRole("listitem").filter({ hasText: name });

test("several PDFs are queued, processed one after another and opened independently", async ({ page }, info) => {
  const first = syntheticPdf(info.outputPath("erstes-gesetz.pdf"));
  const slow = syntheticPdf(info.outputPath("langsames-gesetz.pdf"), "--write-slow-pdf");
  const third = syntheticPdf(info.outputPath("drittes-gesetz.pdf"));
  const fake = info.outputPath("kein-pdf.pdf");
  writeFileSync(fake, "not a PDF");

  await page.goto("/");
  await page.locator('input[type="file"]').setInputFiles([first, slow, fake, third]);
  await expect(page.getByText("4 PDFs selected")).toBeVisible();
  await page.getByRole("button", { name: "Process 4 documents" }).click();

  // each file has its own status; the one that is not a PDF is refused without stopping the others
  await expect(item(page, "kein-pdf.pdf")).toContainText("Not uploaded");
  await expect(item(page, "kein-pdf.pdf")).toContainText("not a PDF");
  await expect(item(page, "erstes-gesetz.pdf")).toContainText("Completed");
  await expect(item(page, "langsames-gesetz.pdf")).toContainText("Processing");
  await expect(item(page, "drittes-gesetz.pdf")).toContainText("Queued");
  await expect(item(page, "drittes-gesetz.pdf")).toContainText("position 1 in the queue");

  // cancel the waiting document and queue it again, while the slow one is still being processed
  await queue(page).getByRole("button", { name: "Cancel drittes-gesetz.pdf" }).click();
  await expect(item(page, "drittes-gesetz.pdf")).toContainText("Cancelled");
  await queue(page).getByRole("button", { name: "Retry drittes-gesetz.pdf" }).click();
  await expect(item(page, "drittes-gesetz.pdf")).toContainText("Queued");

  // the library has the uploads without a manual refresh
  const library = page.getByRole("region", { name: "Document library" });
  await expect(library.getByRole("listitem")).toHaveCount(3);

  // open the completed document while the queue goes on
  await queue(page).getByRole("button", { name: "Open erstes-gesetz.pdf" }).click();
  await expect(page.getByRole("region", { name: "Recognized legal structure" })).toContainText("Glimmrad");
  await page.getByRole("button", { name: "ODOS home" }).click();
  await expect(item(page, "langsames-gesetz.pdf")).toContainText("Completed", { timeout: 20_000 });
  await expect(item(page, "drittes-gesetz.pdf")).toContainText("Completed", { timeout: 20_000 });
  await expect(queue(page)).toContainText("4 of 4 finished");

  // after a reload the queue panel is gone, the library keeps every document with its own result
  await page.reload();
  await expect(library.getByRole("listitem")).toHaveCount(3);
  await expect(library.getByText("Completed")).toHaveCount(3);
  await library.getByRole("button", { name: "Open drittes-gesetz.pdf" }).click();
  await expect(page.getByRole("region", { name: "Recognized legal structure" })).toContainText("Anwendungsbereich");
});
