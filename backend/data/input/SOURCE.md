# Partner-provided test inputs (not in Git)

The Musterbauordnung (MBO) and Regulation (EU) 2023/1230 were supplied by the industry partner as files and are
not redistributed. Keep them under `backend/data/input/private/` (gitignored) or point `ODOS_MBO_PDF` /
`ODOS_EU_PDF` at them; the tests that need them skip with a printed reason when they are absent.

| File | SHA-256 |
|---|---|
| `private/MusterBauVerordnung.pdf` | `53fd13388013263c3f676a3a8024f6932e38b8d326af6d2d844ecb9be61d340c` |
| `private/eu_2023_1230.pdf` | `fe36f0d148a84e790ec9a9825017baaea66fb931a5314ad0a614a1cde0ec182c` |

No public law is stored in this repository. The always-running tests use synthetic Docling output with invented legal
text (`tests/docling_synthetic.py`) and generated PDFs (`tests/integration/test_page_rendering.py`), freely redistributable.

## Technical-standard test data

All technical-standard test fixtures, document identifiers, requirements, definitions, tables, and examples are
entirely fictional and independently created for software testing purposes. They do not reproduce or represent the
contents of any published technical standard.

Identifiers follow the syntax of each standard family, so that the parser can be tested; their numbers (starting with
`99`) and issue years (2060 and later) are chosen so that they cannot be taken for a published document. Heading words
such as "Scope", "Normative references", "Vorwort" or "Anhang A (normativ)" are the vocabulary the parser has to
recognise. The fixtures are in `tests/technical_standard_synthetic.py`, `tests/test_technical_standard_*.py` and
`tests/technical_standard_pdf.py`, which writes the PDFs for the `slow` tests that run the real Docling conversion. No
standard document is needed to run any test. Do not add text, tables or values copied or paraphrased from a published
standard.
