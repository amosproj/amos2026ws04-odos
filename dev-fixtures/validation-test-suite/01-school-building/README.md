# 01 — School building (Schulgebäude)

A four-storey fictional secondary school (Realschule) with classrooms, specialty rooms, staff and administration rooms, two necessary stairwells (one windowless behind a protected hall), two lifts, galleries, a roof terrace with parapet and French windows with additional guardrails. Primary deliverable of issue #129.

## Files

- `ontology.json` — TerminusDB schema
- `twin.json` — one representative digital twin: a realistic school in which most objects satisfy the cited MBO requirements and defects are spread over several storeys, stairwells and rooms
- `prompts/` — ontology and twin generation prompts

Ontology: 29 classes (23 concrete), 8 enums. Source documents: mbo.

## Twin

`twin.json` mixes compliant and non-compliant objects: top storey at 13.40 m so the 13 m rules apply; missing second escape routes, escape paths above 35 m, loose handrails, an unlit windowless stairwell, low ceilings, small windows, low parapets and guardrails, an over-long smoke section and a missing lift. Exact-threshold and missing-evidence cases from the earlier variants are not included.

## Limitations

- The exact 13.00 m building-height boundary (MBO § 39 Abs. 4/5) is not represented: a storey at exactly 13.00 m would distort the realistic 4.0 m storey height. The non-compliant variant uses 13.40 m instead.
- Barrier-free access (§ 50 Abs. 2) is modelled only as a lift proxy (cabin and door dimensions of § 39 Abs. 5); DIN 18040 is not available in the sources.
- Gebäudeklasse and gross floor area are not modelled, so definitions that depend on them are reviewed as unsupported or irrelevant.
- Selected requirements cover § 33 – § 39, § 47 and § 2 – the rest of the MBO (structure, fire resistance of components, energy, procedure) is outside the twin.
- Synthetic, fictional data. Native TerminusDB import has **not** been verified; only offline structure checks were done. See the root README.

## Issue #129 — definitions versus ontology

All 50 MBO definitions extracted by ODOS were compared individually with the school ontology: 9 mapped, 3 partially mapped, 9 relevant but unsupported in the twin, 29 irrelevant to this use case. German terms and English synonyms are in the class and property documentation (`@comment`), because the ODOS importer reads labels and comments only.

### Mapped

| Definition term | Ontology element | Remark |
|---|---|---|
| Gebäude | SchoolBuilding | Class SchoolBuilding. The criteria selbstständig benutzbar / überdeckt / betretbar are true by construction of the instance and are not separate properties. |
| Höhe | Storey.floor_elevation_m, Storey.aufenthaltsraum_possible, SchoolBuilding.storeys | Derived: the highest floor elevation of a storey in which an Aufenthaltsraum is possible (used by MBO-S06, S17, S18). Differs from the definition in that terrain level is the reference of the elevation at the main entrance. |
| Sonderbauten | LegalClassification.declared_special_building, SchoolBuilding.usage_category | Declared record, separate from the obligations; MBO-S16 compares it with the derived expectation (school = Nr. 13). |
| Hochhäuser | LegalClassification.declared_high_rise | Declared record; MBO-S17 checks it against the derived height (> 22 m). |
| Aufenthaltsräume | OccupiedRoom, Classroom, SpecialtyRoom, StaffRoom, AdministrationRoom | Rooms intended for staying are the OccupiedRoom subclasses; Toilet and StorageRoom are deliberately outside it. The intended-use test of the definition is represented by the class, not by a property. |
| notwendige Treppe | StairFlight, Stairwell.flights | Necessary stairs are the StairFlight objects of the Stairwell, each with width, handrails and the connected levels (MBO-S02). |
| notwendiger Treppenraum | Stairwell | Class Stairwell with exit kind, lighting, windows and open-well information (MBO-S04, S05, S06, S13). |
| notwendige Flure | Corridor, Corridor.necessary_corridor, SmokeSection | Declared flag on Corridor (the duty-bearing classification) with smoke sections for MBO-S14; whether a corridor is necessary is not derived from routes. |
| Treppenaugen | Stairwell.open_well, Stairwell.well_guardrails, GuardrailLocation.stair_open_well | Open stair wells (Treppenaugen) are marked on the stairwell and guarded by Guardrail objects (MBO-S13, S11/S12). |

### Partially mapped

| Definition term | Ontology element | Remark |
|---|---|---|
| Bauliche Anlagen | SchoolBuilding | Bauliche Anlagen is the umbrella term; the twin models one building and its parts (stairs, guardrails, lifts) but has no generic "structure" class, and no fixtures such as fences or tanks. |
| Geschosse | Storey, Level.floor_elevation_m | Storey is modelled; the above-ground test (mean 1.40 m above terrain) is not, because all four storeys are above ground. |
| Barrierefrei | Lift, Storey.lifts_stopping, Lift.cabin_width_m, Lift.cabin_depth_m, Lift.door_clear_width_m | Barrier-free access is represented only by the lift proxy of MBO-S15; the definition is functional (auffindbar, zugänglich, nutzbar without help) and needs DIN 18040, which is not part of the sources. |

### Relevant but not modelled (differences)

| Definition term | Ontology element | Remark |
|---|---|---|
| Gebäudeklasse 4 | – | Class 4 needs usage units of at most 400 m² gross floor area each (Brutto-Grundfläche). The twin records only net room areas, so no class can be derived without inventing a conversion; the declared class is deliberately not part of the twin. |
| Gebäudeklasse 5 | – | Class 5 is the residual class; as for class 4 it depends on the gross floor area of the usage units, which the twin does not carry. |
| Grundflächen der Nutzungseinheiten | – | Needs the gross floor area (Brutto-Grundfläche) of each usage unit; the twin only has net floor areas (Room.net_area_m2). |
| Brandausbreitung | – | Brandausbreitung is the protection goal of § 14; compartment walls, fire resistance and openings are not modelled. Only the escape-route consequences are tested. |
| leichtentflammbare Baustoffe | – | Reaction-to-fire classes of materials (§ 26) would be needed for § 35 Abs. 5 and § 36 Abs. 6 (stairwell and corridor linings); the twin has no material properties. |
| Brandschutzbekleidung | – | Fire-protection cladding of combustible components: no component or cladding data in the twin. |
| Gebäudeabschlusswand | – | Building-closing fire walls: no wall elements in the twin. |
| innere Brandwand | – | Inner fire walls (§ 30 Abs. 2 Nr. 2, 40 m spacing in extended buildings) would need wall elements and compartment lengths; the school is a 40 m long single compartment and the rule is therefore not modelled. |
| notwendige Stellplätze und Abstellplätze für Fahrräder | – | Number and size of parking and bicycle spaces (§ 49/§ 86) are relevant for a school, but the twin has no parking or bicycle areas and the selected rules do not cover them. |

### Irrelevant to a school building

Anlagen, Gebäudeklasse 1, Gebäudeklasse 2, Gebäudeklasse 3, Stellplätze, Garagen, Feuerstätten, Bauprodukte, Bauart, Wandhöhe, Werbeanlagen, Hinweisschilder, Übereinstimmungszeichen, harte Bedachung, Sicherheitstreppenraum, Feuerungsanlagen, Abgasanlagen, Hinweisschilder, Repowering, Bauvorlageberechtigt, bautechnische Nachweise, Typenprüfung, Bauvorlagen, Einheitliche Stelle, Nachbarn, betroffene Öffentlichkeit, Baubeginnsanzeige, Teilbaugenehmigung, Fliegende Bauten. (Procedure, product-conformity, advertising and similar topics; none is a property of the building twin.)

## Prompts

`prompts/ontology-generation.md` and `prompts/digital-twin-generation.md` are reconstructions of the generation specification. The fixtures were produced by a deterministic script; no live LLM run output is claimed and no paid model call was made.

## Open for issue #129

- Native TerminusDB import not run.
- No LLM-created ontology was generated for comparison; this ontology is the reference side.
- Rule readings used to design the twins are AI-curated, not legally reviewed.
- The importer name suggester proposes no mappings for English labels versus German terms.
