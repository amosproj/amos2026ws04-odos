"""Technical-standard profile: generic structural parser for DIN, DIN EN, DIN ISO, DIN EN ISO,
DIN VDE, DIN SPEC and standalone ISO / IEC / EN standards.

This profile targets *structural* parsing, not the technical content of the standard. It recognises:

* the standard's title block (``<family> <number>:<issue>``) and its metadata
* forewords (national / European / international) and introduction / scope
* dotted-number clauses ``1``, ``1.1``, ``1.1.1`` with arbitrary depth
* terms and definitions inside clause 3 (the customary drafting convention)
* notes (``ANMERKUNG``, ``NOTE``), examples (``BEISPIEL``, ``EXAMPLE``)
* figures with captions (``Bild N — ...``, ``Figure N — ...``)
* tables with captions (``Tabelle N — ...``, ``Table N — ...``)
* annexes with their normativity attribute (``Anhang A (normativ)`` vs ``(informativ)``)
* bibliographies (``Literaturhinweise`` / ``Bibliography``)
* dash-bulleted and ``a)`` / ``1)`` enumerations common in technical standards
* displayed mathematical formulas, with or without an equation number
* for specifications outside these families: identifier, issue, language and title from the cover and running header

The profile reuses the same shared engine, StructureBuilder, Legal JSON 2.0 schema and element model as
the German-law and EU-legislation profiles; nothing is hardcoded to a single standard family.
"""

from __future__ import annotations

import re
from pathlib import Path

from odos.document_model import DocumentMetadata, DocumentModel, ElementType as T
from odos.parsing.profiles.base import LegalProfile, TocVocabulary


def _same(n):
    return n


def _none(n):
    return None


# The compact (whitespace-free) TOC line starts with the printed number: "3.1Quirlophon....16", "AnhangC(informativ)...".
TOC = TocVocabulary(
    kinds={T.CLAUSE: "clause", T.DEFINITION: "clause", T.STANDARD_ANNEX: "annex", T.BIBLIOGRAPHY: "bibliography",
           T.FOREWORD: "foreword", T.INTRODUCTION: "introduction", T.INDEX: "index"},  # fmt: skip
    levels={"foreword": 1, "introduction": 1, "clause": 2, "annex": 1, "bibliography": 1, "index": 1, "heading": 1},
    containers=(),  # the dotted number carries the hierarchy; no enclosing-heading check
    markers=(
        ("annex", re.compile(r"(?i:NationalerAnhang|Anhang|Annexe?)([A-Z]{1,2})(?=[^A-Za-z]|$|[A-Z][a-zäöüé])"), _same),
        ("clause", re.compile(r"((?:\d+|[A-Z]{1,2})(?:\.\d+)*(?:\.\d+)+|\d+)(?=[A-Za-zÄÖÜäöü])"), _same),
        ("foreword", re.compile(r"(Vorwort|Foreword)(?!und|and|&|/)"), _none),  # "Vorwort und Einleitung" stays one titled line
        ("introduction", re.compile(r"(Einleitung|Introduction)(?!und|and|&|/)"), _none),
        ("bibliography", re.compile(r"(Literaturhinweise|Bibliography)"), _none),
    ),
    provisions=(T.CLAUSE,),
    split_toc_rows=True,  # DIN/ISO contents tables: two numbers in one cell, or the same number again for a second language
    page_numbers=True,  # contents lists without dot leaders: a page column, or a page number after each title
    link_regions=("body", "annex"),
    title_prefix=re.compile(r"^\(?\s*(?:normativ|informativ|normative|informative)\b\s*\)?\s*[:\u2013\u2014-]?\s*", re.I),
    title_trailer=re.compile(r"[\s.\u2026]{3,}\d*\s*$"),  # "Quirlophon ........ 16"
    unnumbered_entries=True,
    pdf_line_fallback=True,
    unnumbered_kinds=(
        ("foreword", re.compile(r"^(?:\S+\s+){0,2}(?:\w*vorwort|foreword|avant-propos)\b", re.I)),
        ("introduction", re.compile(r"^(?:einleitung|introduction)\b", re.I)),
        ("bibliography", re.compile(r"^(?:literaturhinweise|literaturverzeichnis|bibliography|bibliographie)\b", re.I)),
        ("index", re.compile(r"^(?:stichwortverzeichnis|sachwortverzeichnis|alphabetisches\s+\w*verzeichnis|alphabetical\s+index|index)\b", re.I)),
    ),
)


def _recognize(info, items, page_sizes) -> DocumentModel:
    from odos.parsing.profiles.technical_standard.recognizer import parse_ts_items

    return parse_ts_items(info, items, page_sizes)


def _resolve_references(model):
    from odos.parsing.profiles.technical_standard.references import resolve_references

    return resolve_references(model)


def _write_reports(model, docling_json: Path, out_dir: Path):
    from odos.parsing.profiles.technical_standard.report import write_ts_outputs

    return write_ts_outputs(model, docling_json, out_dir)


def _summary(model, docling_json: Path) -> dict:
    return {
        "profile": model.profile,
        "clauses": len(model.of_type(T.CLAUSE)),
        "definitions": len(model.of_type(T.DEFINITION)),
        "annexes": len(model.of_type(T.STANDARD_ANNEX)),
        "figures": len(model.of_type(T.FIGURE)),
        "tables": len(model.of_type(T.TABLE)),
        "formulas": len(model.of_type(T.FORMULA)),
        "notes": len(model.of_type(T.NOTE)),
        "examples": len(model.of_type(T.EXAMPLE)),
        "bibliographic_entries": len(model.of_type(T.BIBLIOGRAPHIC_ENTRY)),
        "cross_references": len(model.cross_references),
        "cross_references_resolved": sum(r.status == "resolved" for r in model.cross_references),
        "elements": len(model.elements),
        "parser_warnings": len(model.warnings),
        "uncertain_elements": sum(e.uncertain for e in model.elements),
    }


_SCOPE = re.compile(r"^(scope|anwendungsbereich|geltungsbereich|domaine d.application)\b", re.I)
_NORMATIVE = re.compile(r"^(normative references|normative verweisungen|r.f.rences normatives)\b", re.I)


_BODY_UNITS = (T.CLAUSE, T.DEFINITION, T.FOREWORD, T.INTRODUCTION, T.STANDARD_ANNEX, T.BIBLIOGRAPHY, T.INDEX, T.TABLE, T.FIGURE)


def _technical_rule(clauses: list) -> bool:
    """A technical rule without references to other standards (a building authority's technical guideline, "Muster-
    Richtlinie über …"): its scope is one of its first top-level clauses ("1 Anwendungsbereich", "2 Anwendungsbereich"
    after "1 Ziel"), at least four top-level clauses follow each other (1, 2, 3, 4) and the hierarchy goes deeper ("2.1"
    under "2"). Manuals and contracts open with an introduction or the subject of the contract, not with a scope."""
    body = [c for c in clauses if c.region == "body" and re.fullmatch(r"\d+(?:\.\d+)*", c.number or "")]
    top: list = []
    for c in body:
        if "." not in c.number and (not top or int(c.number) == int(top[-1].number) + 1) and (top or c.number == "1"):
            top.append(c)
    numbers = {c.number for c in top}
    deeper = any(c.number.split(".")[0] in numbers for c in body if "." in c.number)
    return len(top) >= 4 and deeper and any(_SCOPE.match(c.title or "") for c in top[:3])


def _has_structure(model: DocumentModel) -> bool:
    """A technical standard: a standard identifier (a family such as DIN EN ISO or ETSI EN and a number) plus any structure of its own,
    or numbered clauses with the clause fingerprint of customary drafting conventions (Scope, Normative references), or of a
    technical rule that cites no other standards (`_technical_rule`). Numbered clauses alone are not
    enough: manuals and contracts have them too. Corrigenda, amendments and supplements often have no clauses at all, only forewords,
    tables or a contents list, so for an identified document those count as well."""
    clauses = [c for c in model.of_type(T.CLAUSE, T.DEFINITION) if c.number]
    titles = [c.title or "" for c in clauses if "." not in c.number]
    fingerprint = any(_SCOPE.match(x) for x in titles) and any(_NORMATIVE.match(x) for x in titles)
    if not (model.metadata.document_number and model.metadata.document_type):  # only an identifier of a known family counts
        return bool(clauses) and (fingerprint or _technical_rule(clauses))
    toc = model.by_id().get("doc/toc")
    toc_lines = max(len(model.toc_entries), len(toc.children_ids) if toc is not None else 0)
    return toc_lines >= 3 or any(e.type in _BODY_UNITS and e.region != "toc" for e in model.elements)


def _document_id_parts(md: DocumentMetadata) -> tuple[str, ...] | None:
    if md.document_type and md.document_number:
        return (md.document_type, md.document_number, *([md.document_variant] if md.document_variant else []),
                *([md.language] if md.language else []))
    return None


TECHNICAL_STANDARD = LegalProfile(
    mode="technical_standard",
    model_profile="technical_standard",
    legal_system="ts",
    language="de",  # recognizer tuned for German-language DIN; English patterns included for ISO / IEC originals
    recognize=_recognize,
    resolve_footnotes=None,
    # Technical standards do not carry the German "Satz" numbering concept; structural clauses are
    # the canonical unit. We leave sentence segmentation out for the prototype — the model stays
    # structurally accurate and consumers can segment on demand from the exported clause text.
    sentence_units=frozenset(),
    units_if_no_subunits={},
    list_types=frozenset({T.LIST_ITEM, T.DASH_ITEM}),
    toc=TOC,
    json_types={
        T.STANDARD_TITLE: "standardTitle",
        T.FOREWORD: "foreword",
        T.INTRODUCTION: "introduction",
        T.CLAUSE: "clause",
        T.DEFINITION: "definition",
        T.NOTE: "note",
        T.EXAMPLE: "example",
        T.FIGURE: "figure",
        T.FORMULA: "formula",
        T.BIBLIOGRAPHY: "bibliography",
        T.BIBLIOGRAPHIC_ENTRY: "bibliographicEntry",
        T.INDEX: "index",
        T.LIST_ITEM: "listItem",
        T.DASH_ITEM: "dashItem",
        T.STANDARD_ANNEX: "annex",
    },
    json_native_terms={
        T.FOREWORD: "Vorwort",
        T.INTRODUCTION: "Einleitung",
        T.CLAUSE: "Abschnitt",
        T.DEFINITION: "Definition",
        T.NOTE: "Anmerkung",
        T.EXAMPLE: "Beispiel",
        T.FIGURE: "Bild",
        T.FORMULA: "Formel",
        T.BIBLIOGRAPHY: "Literaturhinweise",
        T.BIBLIOGRAPHIC_ENTRY: "Literaturquelle",
        T.INDEX: "Stichwortverzeichnis",
        T.STANDARD_ANNEX: "Anhang",
    },
    json_nesting={
        "standardTitle": {"document"},
        "foreword": {"document"},
        "introduction": {"document"},
        "clause": {"document", "clause", "annex", "foreword", "introduction"},
        "definition": {"clause", "definition"},
        "note": {"clause", "definition", "annex", "foreword", "introduction", "listItem", "dashItem", "figure", "table"},
        "example": {"clause", "definition", "annex", "foreword", "introduction", "listItem", "dashItem"},
        "figure": {"clause", "definition", "annex", "introduction", "foreword"},
        "formula": {"clause", "definition", "annex", "foreword", "introduction", "listItem"},
        "bibliography": {"document", "annex"},  # a national annex (DIN "Nationaler Anhang NA") holds its own bibliography
        "bibliographicEntry": {"bibliography"},
        "index": {"document"},
        "listItem": {"clause", "definition", "annex", "foreword", "introduction", "listItem", "dashItem", "note", "example"},
        "dashItem": {"clause", "definition", "annex", "foreword", "introduction", "listItem", "dashItem", "note", "example"},
        "annex": {"document"},
        "sentence": {"clause", "definition", "annex", "introduction", "foreword", "listItem", "dashItem"},
    },
    json_document_type=lambda md: "technical_standard",
    json_id_parts=_document_id_parts,
    write_reports=_write_reports,
    has_structure=_has_structure,
    unsupported_summary={"clauses": 0},
    unsupported_message=(
        "No technical standard structure was found: numbered clauses ('1 Scope', '3.1 term') together with a standard "
        "identifier (a family such as DIN EN ISO followed by the document number) or the Scope / Normative references clauses are required. "
        "ODOS does not produce a technical-standard Legal JSON for this document. The Docling extraction "
        "(raw JSON and Markdown) is still available."
    ),
    summary=_summary,
    read_nested_items=True,  # DIN figures and tables keep their captions as children of the picture/table
    resolve_references=_resolve_references,
    completed_message=(
        "Technical standard (prototype): structure extracted and Custom Legal JSON generated. "
        "Structural rules cover DIN, DIN EN, DIN ISO, DIN EN ISO, DIN VDE, DIN SPEC and standalone ISO/IEC/EN "
        "standards; review parser warnings before downstream use."
    ),
)
