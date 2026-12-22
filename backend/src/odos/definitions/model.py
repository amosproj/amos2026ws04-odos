"""Definitions JSON 1.3 (`definitions.json`): the definitions of one Legal JSON document, with provenance and context.

The published JSON Schema (backend/schemas/odos-definitions/1.3/definitions.schema.json) is generated from these
models (`json_schema()`, drift-tested). Text is never rewritten: `text` is the verbatim wording of the Legal JSON
ranges in `parts`, joined by single spaces; every context item quotes its evidence verbatim with its location.

Beside the statement itself a definition carries `definiens` (the exact defining expression), `category` (definition,
designation, alias, symbol, supplementary), `designates` (what a designation names: a phrase or a clause), typed
`term.designations`, `validation` (confirmed or ambiguous, with reason codes), `normalizedText` (a reading without PDF
hyphenation artefacts), `scope.status` with `scope.evidence`, one internal reference per cited target with
`citationStatus`, and its `context`. The document's `diagnostics` list the candidates that were set aside.

1.3 is the only published version. A stored file of any other schema or extractor version is extracted again from the
Legal JSON (`odos.definitions.artifacts`); there is no migration.
"""

from __future__ import annotations

import json
from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

SCHEMA_PATH = Path(__file__).resolve().parents[3] / "schemas" / "odos-definitions" / "1.3" / "definitions.schema.json"
SCHEMA_ID = "https://github.com/amosproj/amos2026ws04-odos/schemas/odos-definitions/1.3/definitions.schema.json"
VERSION = "1.3"
EXTRACTOR_NAME = "odos.definitions"
EXTRACTOR_VERSION = "1.4.4"  # raise when the extraction rules change: older results then count as stale
APPROACH = "legal-json-structure+regex"

Kind = Literal["list_item", "provision", "sentence", "parenthetical", "term_entry", "symbol", "module", "deeming"]
ScopeKind = Literal["document", "part", "annex", "section", "clause", "paragraph", "sentence"]
Source = Literal["original", "reviewed"]
Uncertainty = Literal["spans_pages", "scope_default", "abbreviation", "duplicate_term", "deeming", "extension", "missing_definition_text",
                      "ambiguous_term", "external_definition"]
ScopeStatus = Literal["explicit", "inferred", "unresolved"]
Category = Literal["definition", "designation", "alias", "symbol", "supplementary"]
DesignationType = Literal["abbreviation", "symbol", "synonym", "short_form", "full_form"]
ValidationStatus = Literal["confirmed", "ambiguous"]
ValidationReason = Literal["clause_designation", "tautological_designation", "elliptical_antecedent", "missing_definiens", "amending_text"]
DiagnosticReason = Literal["negated_antecedent", "part_of_term", "variant_qualifier", "abbreviation_of_name", "name_of_symbol",
                           "designation_of_other", "no_antecedent", "role_assignment", "stative_passive", "coordinated_subjects",
                           "status_rule", "evaluation", "gloss", "term_not_used"]
Certainty = Literal["explicit", "structural", "lexical", "candidate"]
ContextType = Literal[
    # meaning-changing context
    "exclusion", "inclusion", "distinction", "qualification", "supplementary_definition",
    # relationships to other definitions
    "uses_definition", "extends", "local_redefinition", "denotes",
    # symbols and calculations (the calculation itself stays with Rule JSON)
    "formula", "symbol_usage", "calculation", "result_symbol",
    # related provisions
    "cited_by", "applies_accordingly"]


class _Model(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)


class Designation(_Model):
    text: str = Field(description="the designation as written")
    type: DesignationType | None = Field(None, description="abbreviation (letters of the term), symbol (a quantity symbol the document "
                                                           "uses in formulas or comparisons), synonym, short_form (words of the full "
                                                           "form), full_form (the phrase a defined short term stands for); null: an "
                                                           "alternative term without further type")
    elementId: str | None = Field(None, description="where it is written, when it is a verbatim range")
    start: int | None = Field(None, ge=0)
    end: int | None = Field(None, ge=0)


class Term(_Model):
    original: str = Field(description="the term as written (surrounding quotes, a leading article and an abbreviation in parentheses removed)")
    normalized: str = Field(description="lookup key: NFC, no quotes or soft hyphens, case-folded, whitespace collapsed (of citationForm if set)")
    citationForm: str | None = Field(None, description="nominative form when the source uses an oblique case; null when it is the original")
    aliases: list[str] = Field(default_factory=list, description="other designations given in the same definition")
    designations: list[Designation] = Field(default_factory=list, description="the aliases with their type and location")


class TextPart(_Model):
    elementId: str
    start: int = Field(ge=0, description="[start, end) in code points of the element's Legal JSON `text`")
    end: int = Field(ge=0)
    row: int | None = Field(None, description="table rows only: index into the element's `rows` (start and end are then 0)")
    text: str = Field(description="the verbatim text of the range")


class DefiniensPart(TextPart):
    column: int | None = Field(None, description="table rows only: the cell of the row that holds the meaning (text is that cell)")


class Qualification(_Model):
    kind: Literal["exception", "condition", "inclusion", "exclusion", "complementary", "supplementary"] = Field(
        description="exception and exclusion narrow the term; inclusion widens it; condition limits when it applies; complementary: "
                    "the other branch of a classification ('im Übrigen sind sie …', 'Andernfalls …'); supplementary: a further branch "
                    "of the same statement ('Als T gilt auch …', '… sind T gleichgestellt')")
    text: str = Field(description="verbatim: from the cue word to the end of its clause, or the whole clause that forms the component "
                                  "('… sind keine T', '… gehört nicht dazu', 'Als T gilt auch …')")
    elementId: str
    start: int = Field(ge=0)
    end: int = Field(ge=0)


class Provenance(_Model):
    anchorElementId: str = Field(description="the Legal JSON element where the definition starts")
    elementIds: list[str] = Field(min_length=1, description="the anchor and every element the text was taken from, in document order")
    citation: str | None = Field(None, description="the printed markers from the top-level unit to the anchor, e.g. '§ 2 (3) 1.'")
    pages: list[int] = Field(default_factory=list, description="PDF pages of those elements")
    pageStart: int | None = Field(None, description="first PDF page of the anchor element")


class ScopeEvidence(_Model):
    type: Literal["phrase", "structure", "used_outside", "forward_reference", "depends_on_local", "same_term"] = Field(
        description="phrase: the scope phrase; structure: the unit it stands in; used_outside: the term occurs outside the "
                    "provision that defines it; forward_reference: 'hereinafter', 'im Folgenden'; depends_on_local: its text "
                    "uses a term defined for a narrower scope; same_term: another definition of the term exists")
    text: str | None = Field(None, description="verbatim: the phrase, cue or unit title")
    elementId: str | None = None
    count: int | None = Field(None, ge=1, description="used_outside: number of sentences outside the provision")
    targetDefinitionId: str | None = None


class Scope(_Model):
    kind: ScopeKind
    governsElementId: str | None = Field(None, description="the element whose subtree the definition governs; null for the document")
    basis: Literal["text", "structure", "default"] = Field(
        description="text: an explicit phrase ('im Sinne dieses Paragraphen'); structure: position; default: none found (uncertain)")
    phrase: str | None = Field(None, description="the scope phrase as found (basis 'text')")
    status: ScopeStatus = Field("unresolved", description="explicit: a scope phrase; inferred: from structure or use, not stated; "
                                                         "unresolved: nothing settles it")
    evidence: list[ScopeEvidence] = Field(default_factory=list)


class Reference(_Model):
    kind: Literal["internal", "external"]
    text: str = Field(description="the referring words (soft hyphens removed)")
    target: str | None = Field(None, description="external: the cited act, standard or provision; for a cited provision of another "
                                                 "instrument: the instrument first, inflection removed ('Verordnung (EU) Nr. 1025/2012 Artikel 2 Nummer 1')")
    targetElementId: str | None = Field(None, description="internal: the referenced element, when Legal JSON resolved it")
    status: Literal["resolved", "unresolved", "ambiguous"] | None = Field(None, description="of this target")
    citationStatus: Literal["resolved", "partially_resolved", "unresolved", "ambiguous"] | None = Field(
        None, description="internal citations: whether every target the citation names was found (one reference per target; "
                          "partially_resolved: some were not)")
    elementId: str | None = Field(None, description="where the citation is written")
    start: int | None = Field(None, ge=0)
    end: int | None = Field(None, ge=0)


class ContextItem(_Model):
    """One statement of the surrounding text about a definition, quoted verbatim with its location."""

    type: ContextType
    certainty: Certainty = Field(description="explicit: the text says it; structural: position in the hierarchy; lexical: a term or "
                                             "symbol occurs (not semantically confirmed); candidate: the text alone does not settle it")
    text: str = Field(description="verbatim evidence: the sentence, words or formula at elementId [start, end)")
    elementId: str
    start: int | None = Field(None, ge=0, description="null for a table row")
    end: int | None = Field(None, ge=0)
    sentenceId: str | None = Field(None, description="the Legal JSON sentence of the evidence, where the document has sentences")
    citation: str | None = Field(None, description="printed markers of the evidence's element, e.g. '§ 6 (5)'")
    page: int | None = Field(None, description="first PDF page of the evidence's element")
    targetDefinitionId: str | None = Field(None, description="the related definition (relationships between definitions)")
    targetElementId: str | None = Field(None, description="the formula, or the cited element")
    symbol: str | None = Field(None, description="the symbol (formula, symbol_usage, result_symbol)")


class Definiens(_Model):
    """The exact defining expression: the predicate of a definition, the antecedent of a designation, the explanation of a
    symbol. Verbatim ranges, never a whole requirement or a later sentence."""

    text: str = Field(description="the parts' verbatim text joined by single spaces")
    parts: list[DefiniensPart] = Field(min_length=1)
    normalizedText: str | None = Field(None, description="text without PDF hyphenation artefacts (soft hyphens, words split by a stray "
                                                         "space that occur unsplit elsewhere in the document); null when the same")

    @model_validator(mode="after")
    def _verbatim(self):
        if self.text != " ".join(p.text for p in self.parts):
            raise ValueError("definiens text must be its parts' verbatim text joined by spaces")
        return self


class Validation(_Model):
    status: ValidationStatus = Field("confirmed", description="confirmed: the text states the meaning by itself; ambiguous: it has to "
                                                              "be interpreted (see reasons); neither blocks processing")
    reasons: list[ValidationReason] = Field(default_factory=list)


class Diagnostic(_Model):
    """A candidate that was found and rejected by a validation rule: kept for transparency, not a definition."""

    term: str
    reason: DiagnosticReason
    rule: str = Field(description="the extraction rule that proposed it")
    elementId: str
    start: int = Field(ge=0)
    end: int = Field(ge=0)
    text: str = Field(description="the verbatim source range it was read from")


class Definition(_Model):
    id: str = Field(pattern=r"^def-[0-9a-f]{16}$", description="stable: SHA-256 of the anchor element id and the normalized term")
    term: Term
    kind: Kind
    location: Literal["dedicated", "embedded"] = Field(description="dedicated: inside a definitions unit; embedded: in an ordinary provision")
    text: str = Field(description="verbatim definition text; empty only with uncertainty 'missing_definition_text'")
    parts: list[TextPart] = Field(default_factory=list)
    notes: list[TextPart] = Field(default_factory=list, description="notes to entry and examples, kept apart from the definition text")
    qualifications: list[Qualification] = Field(default_factory=list)
    provenance: Provenance
    scope: Scope
    references: list[Reference] = Field(default_factory=list)
    method: list[str] = Field(min_length=1, description="the extraction rules that produced the definition")
    uncertainty: list[Uncertainty] = Field(default_factory=list)
    sameTermIds: list[str] = Field(default_factory=list, description="other definitions of the same normalized term (not merged)")
    context: list[ContextItem] = Field(default_factory=list, description="what the surrounding text says about the definition")
    category: Category = Field("definition", description="definition, designation (a term introduced for an expression of running "
                                                         "text), alias (abbreviation, synonym or short form), symbol, supplementary "
                                                         "(deeming or extension of a term)")
    definiens: Definiens | None = Field(None, description="the exact defining expression; null for an alias or when none was found "
                                                         "(then validation.reasons has 'missing_definiens')")
    designates: Literal["phrase", "clause"] | None = Field(None, description="designations: a noun phrase, or (ambiguous) the "
                                                                             "content of a whole clause")
    validation: Validation = Field(default_factory=Validation)
    normalizedText: str | None = Field(None, description="`text` without PDF hyphenation artefacts; null when the same")

    @model_validator(mode="after")
    def _verbatim(self):
        if self.text != " ".join(p.text for p in self.parts):
            raise ValueError("text must be the parts' verbatim text joined by spaces")
        if not self.text and "missing_definition_text" not in self.uncertainty:
            raise ValueError("an empty definition text must be flagged 'missing_definition_text'")
        return self


class ImportedDefinitions(_Model):
    elementId: str
    text: str = Field(description="the importing words")
    target: str = Field(description="the document whose definitions are imported")


class ExtractorInfo(_Model):
    name: str = EXTRACTOR_NAME
    version: str = EXTRACTOR_VERSION
    approach: str = APPROACH


class DefinitionsDocument(_Model):
    schema_: str = Field(SCHEMA_ID, alias="$schema")
    version: Literal["1.3"] = "1.3"
    language: str
    legalJsonSha256: str = Field(pattern=r"^[0-9a-f]{64}$", description="canonical digest of the Legal JSON the definitions come from")
    legalJsonSource: Source = Field(description="original document.json, or the text-reviewed working document")
    extractor: ExtractorInfo = Field(default_factory=ExtractorInfo)
    definitions: list[Definition]
    importedDefinitions: list[ImportedDefinitions] = Field(default_factory=list)
    diagnostics: list[Diagnostic] = Field(default_factory=list, description="rejected candidates with the rule that rejected them")

    @model_validator(mode="after")
    def _unique_ids(self):
        ids = [d.id for d in self.definitions]
        if len(ids) != len(set(ids)):
            raise ValueError("definition ids must be unique")
        return self

    def dump(self) -> dict:
        data = self.model_dump(mode="json", by_alias=True)
        for definition in data["definitions"]:  # compact: optional context fields are left out when empty
            definition["context"] = [{k: v for k, v in item.items() if v is not None} for item in definition["context"]]
            definition["scope"]["evidence"] = [{k: v for k, v in e.items() if v is not None} for e in definition["scope"]["evidence"]]
            definition["term"]["designations"] = [{k: v for k, v in g.items() if v is not None} for g in definition["term"]["designations"]]
            if definition.get("definiens"):
                definition["definiens"]["parts"] = [{k: v for k, v in q.items() if v is not None or k == "row"} for q in definition["definiens"]["parts"]]
        return data


def json_schema() -> dict:
    """The JSON Schema of these models, as published in SCHEMA_PATH (`write_schema()` regenerates the file)."""
    schema = DefinitionsDocument.model_json_schema(by_alias=True, mode="serialization")
    return {"$schema": "https://json-schema.org/draft/2020-12/schema", "$id": SCHEMA_ID, **schema}


@lru_cache(maxsize=1)
def published_schema() -> dict:
    return json.loads(SCHEMA_PATH.read_text(encoding="utf-8"))


def write_schema() -> None:
    SCHEMA_PATH.parent.mkdir(parents=True, exist_ok=True)
    SCHEMA_PATH.write_text(json.dumps(json_schema(), indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
