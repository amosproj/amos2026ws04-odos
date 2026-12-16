// The Document View's overview and navigation in a real browser, against the real API, parser and database: the figures above the
// workspace before any rules exist, the page thumbnails, the highlight layers, going from definition to definition, and the layout
// choices that survive a reload. The document is an invented law; nothing leaves the machine.
import { execFileSync } from "node:child_process";
import { fileURLToPath } from "node:url";
import type { Page } from "@playwright/test";
import { expect, test } from "./offline";

const SERVER = fileURLToPath(new URL("../../backend/tests/e2e_server.py", import.meta.url));

function syntheticPdf(path: string): string {
  execFileSync(process.env.ODOS_E2E_PYTHON || "python", [SERVER, "--write-definitions-pdf", path]);
  return path;
}

async function open(page: Page, path: string) {
  await page.goto("/");
  await page.locator('input[type="file"]').setInputFiles(path);
  await page.getByRole("button", { name: "Process document" }).click();
  await expect(page.getByRole("region", { name: "Original PDF" })).toBeVisible();
}

test("before any rules exist: figures without rules, thumbnails on request, layers and definitions to step through", async ({ page }, info) => {
  await open(page, syntheticPdf(info.outputPath("nebelharfengesetz.pdf")));
  const pdf = page.getByRole("region", { name: "Original PDF" });
  const pageNumber = pdf.getByRole("spinbutton", { name: /Page/ });
  const figures = page.getByRole("region", { name: "Document overview" });

  // nothing about rules or their review until rules are extracted: no figure, no coverage bar, no rule layer
  await expect(figures.locator(".insight-text > span")).toHaveText(["Definitions", "Flagged passages"]);
  await expect(pdf.locator(".covbar")).toHaveCount(0);

  // the page thumbnails are closed at first; opened, a real thumbnail of every page, the page on screen marked
  const strip = pdf.getByRole("navigation", { name: "Page overview" });
  await expect(strip).toHaveCount(0);
  await pdf.getByRole("button", { name: "Page thumbnails" }).click();
  await expect(strip.getByRole("button", { name: /^Page \d$/ })).toHaveCount(2);
  await expect(strip.getByRole("button", { name: "Page 1" })).toHaveAttribute("aria-current", "page");
  await expect(strip.locator(".mm-thumb.drawn")).toHaveCount(2);
  await strip.getByRole("button", { name: "Page 2" }).click();
  await expect(pageNumber).toHaveValue("2");
  await expect(strip.getByRole("button", { name: "Page 2" })).toHaveAttribute("aria-current", "page");

  // layers: the selected passage is always drawn; definitions are loaded when asked for, drawn only where their position is known
  await expect(pdf.locator(".pdf-page .hl")).toHaveCount(0);
  await pdf.getByRole("button", { name: "Highlight in the PDF" }).click();
  await expect(pdf.getByRole("checkbox", { name: /^Extracted rules/ })).toHaveCount(0);
  await pdf.getByRole("checkbox", { name: /^Definitions/ }).check();
  await page.keyboard.press("Escape");
  await expect(pdf.locator(".pdf-page .hl.tone-definition").first()).toBeVisible();
  await expect(pdf.locator(".tb-badge")).toHaveText("1");

  // the figure leads from definition to definition: the Definitions view opens at it, the PDF stays on its source
  const definitions = figures.locator(".insight").filter({ hasText: "Definitions" });
  await expect(definitions.locator("strong")).toHaveText("4");
  await definitions.locator(".insight-main").click();
  const panel = page.getByRole("region", { name: "Recognized legal structure" });
  await expect(panel.getByRole("tab", { name: "Definitions" })).toHaveAttribute("aria-selected", "true");
  await expect(definitions.locator(".insight-nav span")).toHaveText(/^\d \/ 4$/);
  const first = await definitions.locator(".insight-nav span").textContent();
  await definitions.getByRole("button", { name: "Next definition", exact: true }).click();
  await expect(definitions.locator(".insight-nav span")).not.toHaveText(first!);
  await definitions.getByRole("button", { name: "Previous definition", exact: true }).click();
  await expect(definitions.locator(".insight-nav span")).toHaveText(first!);

  // paging away from the selected passage offers one quiet way back
  await panel.getByRole("tab", { name: "Legal structure" }).click();
  await panel.locator(".node").filter({ hasText: /§/ }).first().click();
  const selectedPage = await pageNumber.inputValue();
  await pdf.getByRole("button", { name: selectedPage === "1" ? "Next page" : "Previous page" }).click();
  await pdf.getByRole("button", { name: `Selection on p. ${selectedPage}` }).click();
  await expect(pageNumber).toHaveValue(selectedPage);
  await expect(pdf.locator(".pdf-back")).toHaveCount(0);
});

test("the layout choices are kept: the page thumbnails and the width of the PDF panel", async ({ page }, info) => {
  await open(page, syntheticPdf(info.outputPath("nebelharfengesetz.pdf")));
  const pdf = page.getByRole("region", { name: "Original PDF" });
  const divider = page.getByRole("separator", { name: "Resize the PDF and structure panels" });
  const width = async () => (await pdf.boundingBox())!.width;

  const before = await width();
  await divider.focus();
  for (let i = 0; i < 5; i++) await page.keyboard.press("ArrowRight");
  await expect.poll(width).toBeGreaterThan(before + 60);
  const widened = await width();
  await pdf.getByRole("button", { name: "Page thumbnails" }).click(); // open
  await expect(pdf.getByRole("navigation", { name: "Page overview" })).toBeVisible();

  await page.reload();
  await page.getByRole("button", { name: /nebelharfengesetz\.pdf/ }).first().click();
  await expect(pdf).toBeVisible();
  await expect.poll(width).toBeCloseTo(widened, -1);
  await expect(pdf.getByRole("navigation", { name: "Page overview" })).toBeVisible();
  await pdf.getByRole("button", { name: "Page thumbnails" }).click(); // and close
  await expect(pdf.getByRole("navigation", { name: "Page overview" })).toHaveCount(0);

  // never narrower than the minimum, however far it is dragged
  await divider.focus();
  for (let i = 0; i < 40; i++) await page.keyboard.press("ArrowLeft");
  await expect.poll(width).toBeGreaterThanOrEqual(419);
  await expect(page.getByRole("region", { name: "Recognized legal structure" })).toBeVisible();
});
