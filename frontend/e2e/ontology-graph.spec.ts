// The optional Graph view of the Ontology Mapping in a real browser, against the real API, extractor and matcher: the
// review stays the default, the graph shows what the matcher stored (nothing more), selection and search work, the
// inspector leads back to the same definition in the review, and full screen works. The law and the ontology are
// invented; nothing leaves the machine and nothing calls a model.
import { execFileSync } from "node:child_process";
import { writeFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import { expect, test } from "./offline";

const SERVER = fileURLToPath(new URL("../../backend/tests/e2e_server.py", import.meta.url));

// A small invented ontology: the terms of the synthetic law and a superclass, so the graph has a hierarchy to show.
const ONTOLOGY = `@prefix rdf: <http://www.w3.org/1999/02/22-rdf-syntax-ns#> .
@prefix rdfs: <http://www.w3.org/2000/01/rdf-schema#> .
@prefix owl: <http://www.w3.org/2002/07/owl#> .
@prefix ex: <https://example.invalid/odos/e2e/instrumente#> .

ex:Instrument a owl:Class ; rdfs:label "Instrument"@de ; rdfs:comment "Ein Gerät zum Musizieren."@de .
ex:Nebelharfe a owl:Class ; rdfs:subClassOf ex:Instrument ; rdfs:label "Nebelharfe"@de ;
  rdfs:comment "Ein Instrument mit drei Saiten."@de .
ex:Summkapsel a owl:Class ; rdfs:subClassOf ex:Instrument ; rdfs:label "Summkapsel"@de ;
  rdfs:comment "Ein Resonanzkörper."@de .
ex:Pruefstelle a owl:Class ; rdfs:label "Prüfstelle"@de ; rdfs:comment "Für die Prüfung zuständige Stelle."@de .
`;

test("the graph view is optional, shows the stored mapping and leads back to the review", async ({ page }, info) => {
  const pdf = info.outputPath("nebelharfengesetz.pdf");
  execFileSync(process.env.ODOS_E2E_PYTHON || "python", [SERVER, "--write-definitions-pdf", pdf]);
  const ttl = info.outputPath("instrumente.ttl");
  writeFileSync(ttl, ONTOLOGY);

  await page.goto("/");
  await page.locator('input[type="file"]').setInputFiles(pdf);
  await page.getByRole("button", { name: "Process document" }).click();
  await page.getByRole("button", { name: "Continue to Ontology Mapping", exact: true }).click();
  await expect(page.getByRole("heading", { name: "Ontology Mapping", exact: true })).toBeVisible();
  await page.getByLabel("Ontology file", { exact: true }).setInputFiles(ttl);

  // the review is the default view; the switch is an addition beside it
  const views = page.getByRole("radiogroup", { name: "Show the mapping as" });
  await expect(views.getByRole("radio", { name: "Review" })).toHaveAttribute("aria-checked", "true");
  const graph = page.getByRole("region", { name: "Ontology graph" });
  await expect(graph).toHaveCount(0);

  await views.getByRole("radio", { name: "Graph" }).click();
  await expect(graph).toBeVisible();
  // the overview: the document's definitions and only the terms the matcher connected them to (no unmapped superclass)
  const nebelharfe = graph.getByRole("button", { name: /^Legal definition Nebelharfe/ }).first();
  await expect(nebelharfe).toBeVisible();
  await expect(graph.getByRole("button", { name: /^Ontology term / })).toHaveCount(3);
  const term = graph.getByRole("button", { name: /^Ontology term Nebelharfe, class/ });
  await expect(term).toBeVisible();

  // selection opens the read-only inspector; the ontology's own hierarchy is there, from the uploaded file
  await term.click();
  await expect(graph.getByRole("navigation", { name: "Superclasses" })).toContainText("Instrument");
  await nebelharfe.click();
  const details = graph.getByRole("complementary", { name: /^Details: Nebelharfe/ });
  await expect(details).toBeVisible();

  // search finds a term outside the overview and shows it in its neighborhood, below the superclass of its definitions
  await graph.getByRole("button", { name: "Find a definition or ontology term" }).click();
  await graph.getByRole("combobox").fill("Instrum");
  await graph.getByRole("option", { name: /Instrument/ }).first().click();
  await expect(graph.getByRole("complementary", { name: /^Details: Instrument/ })).toBeVisible();
  await graph.getByRole("tab", { name: "Neighborhood" }).click();
  await expect(graph.getByRole("button", { name: /^Ontology term Summkapsel, class/ })).toBeVisible();
  await graph.getByRole("tab", { name: "Mappings" }).click();

  // back to the same definition in the review, which kept its state
  await nebelharfe.click();
  await details.getByRole("button", { name: "Open in review" }).click();
  await expect(views.getByRole("radio", { name: "Review" })).toHaveAttribute("aria-checked", "true");
  await expect(graph).toHaveCount(0);
  await expect(page.getByText("Nebelharfe").first()).toBeVisible();

  await views.getByRole("radio", { name: "Graph" }).click();
  await expect(graph.getByRole("button", { name: /^Legal definition Nebelharfe/ }).first()).toBeVisible();

  // full screen and back
  await graph.getByRole("button", { name: "Full screen" }).click();
  await expect(graph.getByRole("button", { name: "Leave full screen" })).toBeVisible();
  await page.keyboard.press("Escape");
  await expect(graph.getByRole("button", { name: "Full screen" })).toBeVisible();
});
