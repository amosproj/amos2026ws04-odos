// The Compliance Validation step in a real browser: the configuration with its numbered inputs, the results in the Compliance
// Analysis workspace (figures, donut, list and detail, the resizable split, a narrow window), the addresses of results and the way
// back to the inputs. The run itself is real, but the offline server reaches no language model, so it decides nothing; the varied
// results are a fictional report that the browser gets in place of a stored one. The document is an invented law.
import { execFileSync } from "node:child_process";
import { writeFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import { expect, test } from "./offline";

const SERVER = fileURLToPath(new URL("../../backend/tests/e2e_server.py", import.meta.url));

/** A saved SHACL report of the document `jobId`: 22 fictional rules, one of them not met, one met (both by verified shapes), one possibly not met, the others undecided. */
function fictionalReport(jobId: string) {
  const status = (n: number) => (n === 1 ? "fail" : n === 22 ? "pass" : "needs_data");
  const summary = { totalRules: 22, totalFindings: 22, pass: 1, fail: 1, needs_data: 20, not_applicable: 0, cacheHits: 0, llmGenerated: 22, unverifiedViolations: 1 };
  const findings = Array.from({ length: 22 }, (_, i) => i + 1).map((n) => ({
    id: `finding-${n}`, ruleId: `r-${n}`, title: `Fictional requirement ${n}`, citation: `§ ${Math.ceil(n / 4)}`, status: status(n), explanation: `Fictional explanation ${n}`,
    observed: n === 1 ? "12 mm" : null, expected: n === 1 ? "≥ 20 mm" : null,
    provenance: { elementIds: [], focusNodeIri: `https://example.test/twin/Object${n}`, shapeId: `shape-${n}`, cacheStatus: "generated", targetCount: 1, shapeVerified: n === 1 || n === 22, unverifiedViolation: n === 9 },
  }));
  const about = { validationId: "fictional-report", engine: "shacl", jobId, createdAt: "2026-12-01T10:00:00+01:00", twinName: "campus.json", ruleSourceName: "quirlophongesetz.rules.json", rulesUploaded: false, summary };
  return { ...about, report: { schemaVersion: "1.0", source: "evaluator", engine: "shacl", twinName: about.twinName, ruleSourceName: about.ruleSourceName, summary, findings } };
}

test("the validation inputs lead to the analysis workspace and back, on a wide and a narrow window", async ({ page }, info) => {
  const pdf = info.outputPath("quirlophongesetz.pdf");
  execFileSync(process.env.ODOS_E2E_PYTHON || "python", [SERVER, "--write-pdf", pdf]);
  await page.goto("/");
  await page.locator('input[type="file"]').setInputFiles(pdf);
  await page.getByRole("button", { name: "Process document" }).click();
  await page.getByRole("button", { name: "Continue to Ontology Mapping", exact: true }).click();
  await page.getByRole("radio", { name: /No ontology available/ }).check();
  await page.getByRole("button", { name: "Skip and continue to Rule Extraction", exact: true }).click();
  await page.getByRole("button", { name: "Choose what to extract" }).click();
  const preview = page.getByRole("region", { name: "Extraction preview" });
  await preview.getByLabel("Document scope").selectOption("whole");
  await preview.getByRole("button", { name: "Start paid extraction" }).click(); // answered by the fake model
  await expect(page.getByText("The extraction has finished")).toBeVisible();

  // ── configuration ──
  await page.getByRole("navigation", { name: "Document workflow" }).getByRole("button", { name: /Compliance Validation/ }).click();
  await expect(page.getByRole("heading", { name: "Compliance Validation", level: 1 })).toBeVisible();
  await expect(page.getByRole("img", { name: "Step 1: ready" })).toBeVisible();
  await expect(page.getByRole("img", { name: "Step 2: to do" })).toBeVisible();
  await expect(page.getByRole("button", { name: "Run validation" })).toBeDisabled();
  const twin = info.outputPath("campus.json");
  writeFileSync(twin, JSON.stringify({ "@graph": [{ "@id": "Building/1", "@type": "Building" }] }));
  await page.locator('input[aria-label="Digital twin JSON file"]').setInputFiles(twin);
  await expect(page.getByRole("img", { name: "Step 2: ready" })).toBeVisible();
  await expect(page.getByText("campus.json")).toBeVisible();
  await expect(page.getByRole("button", { name: "Run validation" })).toBeEnabled();
  await page.screenshot({ path: info.outputPath("configuration.png"), fullPage: true });

  // ── a real run: it is announced when it ends, and only the user opens its result ──
  const documentUrl = page.url().replace(/\/validation$/, "");
  await page.getByRole("button", { name: "Run validation" }).click();
  await expect(page.getByText("SHACL validation finished")).toBeVisible({ timeout: 30_000 });
  await expect(page.getByRole("heading", { name: "Compliance Validation", level: 1 })).toBeVisible();
  await page.getByRole("button", { name: "Open results" }).click();
  await expect(page.getByRole("heading", { name: "Compliance Analysis", level: 1 })).toBeVisible();
  await expect(page).toHaveURL(/\/validation\/shacl\/[0-9a-f]+$/);
  await expect(page.getByRole("region", { name: "Result figures" }).getByRole("button", { name: /^0 Compliant/ })).toBeDisabled(); // no model: nothing was decided
  await page.reload(); // the address leads back to the same result
  await expect(page.getByRole("heading", { name: "Compliance Analysis", level: 1 })).toBeVisible();
  await page.goBack();
  await expect(page.getByRole("heading", { name: "Compliance Validation", level: 1 })).toBeVisible();
  await expect(page.getByRole("list", { name: "Saved results of this document" }).getByRole("listitem")).toHaveCount(1);

  // ── analysis ──
  const stored = fictionalReport(documentUrl.split("/documents/")[1]);
  await page.route("**/api/validation/reports/fictional-report", (route) => route.fulfill({ json: stored }));
  await page.goto(`${documentUrl}/validation/shacl/fictional-report`);
  await expect(page.getByRole("heading", { name: "Compliance Analysis", level: 1 })).toBeVisible();
  const tiles = page.getByRole("region", { name: "Result figures" });
  await expect(tiles.getByRole("button", { name: /^22 All rules/ })).toHaveAttribute("aria-pressed", "true");
  const list = page.getByRole("listbox", { name: "Rules" });
  await expect(list.getByRole("option")).toHaveCount(22);
  await tiles.getByRole("button", { name: /^1 Non-compliant/ }).click();
  await expect(list.getByRole("option")).toHaveCount(1);
  await expect(page.getByRole("article", { name: /^Non-compliant:/ })).toBeVisible();
  // a violation of a shape that is not verified is among the undecided results, on top of them and by its own name
  await expect(page.getByText("1 rule with a possible violation, not confirmed.")).toBeVisible();
  await tiles.getByRole("button", { name: /^20 Needs review\. 1 with a possible violation/ }).click();
  await list.getByRole("option").first().click();
  await expect(list.getByRole("option").first()).toContainText("Possible violation");
  await expect(page.getByRole("article", { name: /^Possible violation: Fictional requirement 9/ })).toBeVisible();
  await tiles.getByRole("button", { name: /^1 Non-compliant/ }).click();
  // the chart is folded until it is asked for; the donut segment of the compliant results filters, the same segment again shows all
  // (a ring segment: the centre of its box is the hole, so it is operated like a keyboard user does)
  await page.getByRole("button", { name: "Show chart" }).click();
  await page.getByRole("button", { name: /^Compliant: 1 rule/ }).focus();
  await page.keyboard.press("Enter");
  await expect(list.getByRole("option")).toHaveCount(1);
  await expect(page.getByRole("article", { name: /^Compliant:/ })).toBeVisible();
  await page.getByRole("button", { name: /^Compliant: 1 rule.*Show all/ }).focus();
  await page.keyboard.press("Enter");
  await expect(list.getByRole("option")).toHaveCount(22);
  // the selection stayed on the compliant result; the list moves with the keyboard and the detail follows
  await expect(list.getByRole("option").last()).toHaveAttribute("aria-selected", "true");
  await list.getByRole("option").first().click();
  await list.focus();
  await page.keyboard.press("ArrowDown");
  await expect(list.getByRole("option").nth(1)).toHaveAttribute("aria-selected", "true");
  // the split between list and detail is resizable with the keyboard
  const splitter = page.getByRole("separator", { name: "Resize the result list and the details" });
  const before = Number(await splitter.getAttribute("aria-valuenow"));
  await splitter.focus();
  await page.keyboard.press("Shift+ArrowRight");
  await expect.poll(async () => Number(await splitter.getAttribute("aria-valuenow"))).toBeGreaterThan(before);
  await page.screenshot({ path: info.outputPath("analysis-wide.png"), fullPage: true });

  // ── the distribution folds to one line; the tiles above keep filtering ──
  await page.getByRole("button", { name: "Hide chart" }).click();
  await expect(page.locator(".cv-donut")).toHaveCount(0);
  await expect(page.getByRole("button", { name: "Show chart" })).toHaveAttribute("aria-expanded", "false");
  await tiles.getByRole("button", { name: /^1 Non-compliant/ }).click();
  await expect(list.getByRole("option")).toHaveCount(1);
  await tiles.getByRole("button", { name: /^1 Non-compliant/ }).click(); // a pressed tile again: still only these
  await tiles.getByRole("button", { name: /^22 All rules/ }).click();
  await page.getByRole("button", { name: "Show chart" }).click();
  await expect(page.locator(".cv-donut")).toBeVisible();

  // ── focus mode: only the figures, the list and the result; Escape leaves it with the place kept ──
  await tiles.getByRole("button", { name: /Needs review/ }).click();
  await page.getByRole("button", { name: "Focus mode: only the list and the result" }).click();
  await expect(page.getByRole("region", { name: "Focus mode" })).toBeVisible();
  await expect(page.getByRole("region", { name: "Validation run" })).toHaveCount(0);
  await expect(list.getByRole("option")).toHaveCount(20);
  await expect(page.locator(".cv-detail").getByRole("button", { name: "Accept" })).toBeVisible();
  await page.screenshot({ path: info.outputPath("analysis-focus.png"), fullPage: true });
  await page.keyboard.press("Escape");
  await expect(page.getByRole("region", { name: "Validation run" })).toBeVisible();
  await expect(list.getByRole("option")).toHaveCount(20);
  await tiles.getByRole("button", { name: /^22 All rules/ }).click();

  // ── a narrow window: one column, the list above the result, no splitter ──
  await page.setViewportSize({ width: 720, height: 1000 });
  await expect(splitter).toBeHidden();
  const listBox = await list.boundingBox();
  const detailBox = await page.locator(".cv-detail").boundingBox();
  expect(detailBox!.y).toBeGreaterThan(listBox!.y + listBox!.height - 1);
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)).toBe(true); // nothing overflows sideways
  await page.screenshot({ path: info.outputPath("analysis-narrow.png"), fullPage: true });
  await page.setViewportSize({ width: 1440, height: 1000 });

  // ── back to the inputs and to the results again: the reader's place is kept ──
  await tiles.getByRole("button", { name: /Needs review/ }).click();
  await page.getByRole("button", { name: "Validation inputs" }).click();
  await expect(page.getByRole("heading", { name: "Compliance Validation", level: 1 })).toBeVisible();
  await page.goBack();
  await expect(tiles.getByRole("button", { name: /Needs review/ })).toHaveAttribute("aria-pressed", "true");
  await expect(list.getByRole("option")).toHaveCount(20);

  // ── under another document the same result is refused ──
  await page.goto("/");
  await page.locator('input[type="file"]').setInputFiles(pdf);
  await page.getByRole("button", { name: "Process document" }).click();
  await expect(page.getByRole("region", { name: "Recognized legal structure" })).toBeVisible();
  await page.goto(`${page.url()}/validation/shacl/fictional-report`);
  await expect(page.getByText("This result belongs to another document")).toBeVisible();
  await expect(page.getByText("Fictional requirement 1", { exact: true })).toHaveCount(0);
  await page.getByRole("link", { name: "Open it with its own document" }).click();
  await expect(list.getByRole("option")).toHaveCount(20); // with the filter it was left with
});
