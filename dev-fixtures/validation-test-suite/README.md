# Validation test data — ontologies and digital twins

Small collection of **synthetic, fictional** test data: one TerminusDB ontology and one representative digital twin per use case. Each twin mixes compliant and non-compliant objects (defects are spread over several objects). No validation logic, expected results or tooling are included.

| Folder | Use case | Regulatory source | Files |
|---|---|---|---|
| `01-school-building/` | Four-storey fictional school: classrooms, stairwells, lifts, guardrails, windows, escape paths | Musterbauordnung (MBO), §§ 2, 30, 33–39, 47 | `ontology.json`, `twin.json`, `README.md` (issue #129 definition comparison), `prompts/` |
| `02-industrial-robot/` | Six fictional robot cells with manipulators (partly completed machinery), controllers, pendants, emergency stops, safeguarding | Machinery Directive 2006/42/EC (machines placed before 2027-01-20) and Regulation (EU) 2023/1230 (from 2027-01-20) | `ontology.json`, `twin.json` |
| `03-fictional-technical-equipment/` | Fictional boiler-house access complex: platforms, guardrails, stairs, ladders, passages | Fictional standard FTS-1 (invented for testing, German text, no real counterpart) | `ontology.json`, `twin.json` |

## Formats

- `ontology.json` — TerminusDB schema: JSON array with `@context`, `Class` and `Enum` documents. Abstract parents carry no key; concrete classes have a Lexical key on `identifier`. German terms and synonyms are in `@documentation`.
- `twin.json` — TerminusDB instance documents (`@id` = `Class/identifier`; references are ids). Missing evidence is an omitted optional property, never 0 or false.

## Known limitations

- Everything is synthetic. Requirement readings behind the non-compliant cases are AI-curated and not legally reviewed; original regulatory texts are not included.
- **Native TerminusDB import has not been verified**; only offline structure checks (types, references, keys, datatypes) were done.
- An empty `Set` means "none recorded"; "unknown" cannot be expressed for Sets.
- Machinery cases split Directive and Regulation by `placed_on_market` only; transitional provisions are not modelled; the 2027-01-20 date is taken from the project's corrected source note.
- School: the 13 m height boundary is not a boundary case; barrier-free access is only a lift proxy (DIN 18040 unavailable).
- Fuller variants (compliant, incomplete, boundary), graphs, malformed files, expected results and generator are preserved outside the repository.
