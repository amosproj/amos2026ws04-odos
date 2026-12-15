"""Definition-to-ontology mapping: legal definitions (Definitions JSON 1.3) linked to the classes and properties of an
uploaded ontology, reviewed by a person, exported as SSSOM and given to rule extraction.

- `parsers`: TerminusDB schema JSON, the earlier ODOS `{id, classes[]}` schema, and RDF (Turtle, RDF/XML, N-Triples,
  JSON-LD, OWL in any of them, read with rdflib) into one internal `Ontology`.
- `matching`: staged, deterministic candidate generation with evidence and scores. It proposes candidates; it never
  decides equivalence.
- `store`: the mapping state of a job (job directory, atomic writes, append-only decision log).
- `sssom`: SSSOM TSV export and a structural validator.
- `llm_context`: the accepted, applicable mappings that a rule extraction request receives, and the `concept`
  annotation of Rule JSON 3.0 for reviewer-confirmed exact matches.

Semantic mapping is not digital twin data binding: nothing here says how twin data is read or evaluated.
See Documentation/ontology-mapping.md.
"""
