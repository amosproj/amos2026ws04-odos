"""The internal model of an uploaded ontology and of the mapping state of a job (pydantic, `extra="forbid"`).

Identifiers are kept as the ontology states them. `OntologyTerm.id` is the full IRI of a class or a globally defined
property. A TerminusDB property is defined per class, so its `id` is `<schema><Class>/<property>` and its `iri` the
predicate IRI `<schema><property>` that instance data uses. Lists are kept in a stable order (terms by `id`)."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

TermKind = Literal["class", "property", "enum", "enum_value", "concept"]
OntologyFormat = Literal["terminusdb", "odos-schema", "turtle", "rdfxml", "ntriples", "n3", "trig", "json-ld"]
# SKOS mapping relations as SSSOM uses them: subject = the legal definition, object = the ontology term
Predicate = Literal["skos:exactMatch", "skos:closeMatch", "skos:broadMatch", "skos:narrowMatch", "skos:relatedMatch"]
PREDICATES: tuple[str, ...] = ("skos:exactMatch", "skos:closeMatch", "skos:broadMatch", "skos:narrowMatch", "skos:relatedMatch")
PREDICATE_MEANING = {
    "skos:exactMatch": "the reviewer judged the legal term and the ontology term interchangeable",
    "skos:closeMatch": "similar meaning, but not interchangeable in every context",
    "skos:broadMatch": "the ontology term is broader than the legal term",
    "skos:narrowMatch": "the ontology term is narrower than the legal term",
    "skos:relatedMatch": "associated, but neither the same nor broader or narrower",
}


class _Model(BaseModel):
    model_config = ConfigDict(extra="forbid")


class LangString(_Model):
    value: str
    lang: str | None = None


class OntologyTerm(_Model):
    id: str = Field(description="stable identifier: full IRI; class-scoped TerminusDB properties: <schema><Class>/<property>")
    iri: str = Field(description="the IRI used in instance data (for a TerminusDB property: <schema><property>)")
    curie: str
    namespace: str
    localName: str
    sourceKey: str = Field(description="the identifier as written in the uploaded file")
    kind: TermKind
    label: str
    labels: list[LangString] = Field(default_factory=list, description="all labels with their language")
    synonyms: list[str] = Field(default_factory=list, description="explicit alternative labels (skos:altLabel, ...)")
    description: str | None = None
    descriptions: list[LangString] = Field(default_factory=list, description="the parts of `description`, each with its language")
    parents: list[str] = Field(default_factory=list, description="ids of direct superclasses / superproperties / broader concepts")
    owner: str | None = Field(None, description="property: the class it is defined on (domain); enum value: its enum")
    range: str | None = Field(None, description="property: datatype or class id")
    cardinality: Literal["one", "optional", "many"] | None = Field(
        None, description="property: how many values an object holds, where the format states it (TerminusDB); None when unknown")
    abstract: bool = False


class Ontology(_Model):
    id: str
    title: str
    version: str = Field(description="owl:versionInfo / versionIRI when stated, else the first 12 hex digits of sha256")
    format: OntologyFormat
    filename: str | None = None
    sha256: str
    namespaces: dict[str, str] = Field(default_factory=dict, description="prefix -> namespace IRI (sorted)")
    terms: list[OntologyTerm]
    warnings: list[str] = Field(default_factory=list)

    def by_id(self) -> dict[str, OntologyTerm]:
        return {t.id: t for t in self.terms}


class Evidence(_Model):
    stage: Literal["lexical", "fuzzy", "synonym", "description", "structural", "semantic"]
    measure: str
    score: float
    subjectField: str | None = None
    objectField: str | None = None
    matched: str | None = None
    detail: str | None = None


class Candidate(_Model):
    objectId: str
    rank: int
    score: float = Field(description="similarity score in [0, 1]; not a probability and not a confidence")
    suggestedPredicate: Predicate
    evidence: list[Evidence]


class Suggestion(_Model):
    definitionId: str
    term: str
    status: Literal["candidates", "no_match"]
    candidates: list[Candidate]
    warnings: list[str] = Field(default_factory=list)


class Decision(_Model):
    definitionId: str
    objectId: str | None = Field(description="null: the reviewer confirmed that no ontology term fits")
    status: Literal["accepted", "rejected", "unmappable"]
    predicate: Predicate | None = None
    comment: str = ""
    reviewer: str
    decidedAt: str
    ontologySha256: str
    objectFingerprint: str | None = None
    definitionFingerprint: str
    origin: Literal["suggestion", "manual"] = "suggestion"
    score: float | None = None
    carriedFrom: str | None = Field(None, description="ontology sha256 of an earlier version the decision was made on")
    approval: Literal["human", "automatic"] = Field(
        "human", description="automatic: the matcher accepted an unambiguous mapping; a reviewer can approve, reject or reset it")


class DecisionRequest(_Model):
    definitionId: str = Field(min_length=1, max_length=64)
    objectId: str | None = Field(None, max_length=2000)
    action: Literal["accept", "reject", "unmappable", "reset"]
    predicate: Predicate | None = Field(None, description="omitted: the relation the matcher suggested (closeMatch for a manual term)")
    comment: str = Field("", max_length=4000)
    reviewer: str = Field("", max_length=200)
    expectedRevision: str | None = Field(None, max_length=64, description="the row's `revision` the decision was made on")
