"""German-law profile: § or article provisions, Teil/Kapitel/Abschnitt/Unterabschnitt, Absatz, Nummer, Buchstabe, Anlage.

This package holds everything German-law specific: the recognition rules (`rules`), the recognizer (`recognizer`)
and the validation report (`report`). This module declares what the shared engine and operations need to know about
German legislation; its hooks import the package's modules lazily (no import cycles).
"""

from __future__ import annotations

import re
from pathlib import Path

from odos.normalization.lang_de import ORDINAL_STEMS
from odos.document_model import DocumentModel, ElementType as T
from odos.parsing.profiles.base import LegalProfile, TocVocabulary

_ORD = "|".join(sorted((s for s in ORDINAL_STEMS), key=len, reverse=True))


def _same(n):
    return n


TOC = TocVocabulary(
    kinds={T.TEIL: "teil", T.KAPITEL: "kapitel", T.ABSCHNITT: "abschnitt", T.UNTERABSCHNITT: "unterabschnitt",
           T.PARAGRAPH: "paragraph", T.ARTICLE: "article", T.ANLAGE: "anlage"},  # fmt: skip
    levels={"teil": 1, "kapitel": 2, "abschnitt": 3, "unterabschnitt": 4, "paragraph": 5, "article": 5, "anlage": 1},
    containers=("teil", "kapitel", "abschnitt", "unterabschnitt"),
    # on the whitespace-free line; "Artikel" (Artikelgesetze) and "Anhang" are German usage too
    markers=(
        ("paragraph", re.compile(r"§(?!§)(\d+[a-z]?)(?![\d])"), _same),
        ("article", re.compile(r"(?:Artikel|ARTIKEL|Art\.)(\d+[a-z]?)"), _same),
        ("teil", re.compile(r"(?:Teil|TEIL)(\d+|[A-Z](?![a-z]))"), _same),
        ("kapitel", re.compile(r"(?:Kapitel|KAPITEL)(\d+|[IVXLC]+(?![a-z]))"), _same),
        ("unterabschnitt", re.compile(r"(?:Unterabschnitt|UNTERABSCHNITT)(\d+)"), _same),
        ("abschnitt", re.compile(r"(?:Abschnitt|ABSCHNITT)(\d+)"), _same),
        ("anlage", re.compile(r"(?:Anlage|ANLAGE|Anhang|ANHANG)(\d+|[IVXLC]+(?![a-z]))?"), _same),
    ),
    provisions=(T.PARAGRAPH, T.ARTICLE),
    inline_marker="paragraph",
    inline_citation=re.compile(r"^(Abs\.|Absatz|Absätze|Nr\.|Satz|Buchst)"),
    ordinal=re.compile(rf"({_ORD})(?:er|e|es|en)?(Teil|Kapitel|Abschnitt|Unterabschnitt)"),  # stems: "Erst" + "er"
    ordinal_numbers=ORDINAL_STEMS,
)


def _recognize(info, items, page_sizes) -> DocumentModel:
    from odos.parsing.profiles.german_law.recognizer import parse_items
    from odos.parsing.profiles.german_law.rules import GERMAN_LAW_RULES

    return parse_items(info, items, GERMAN_LAW_RULES, page_sizes)


def _resolve_footnotes(model: DocumentModel, evidence) -> None:
    from odos.parsing.footnotes import anchor_page_footnotes, recognise_marked_notes

    recognise_marked_notes(model, evidence)  # "* ..." notes in the front matter / TOC
    anchor_page_footnotes(model, evidence)  # superscript reference marks


def _write_reports(model, docling_json: Path, out_dir: Path):
    from odos.parsing.profiles.german_law.report import write_outputs

    return write_outputs(model, docling_json, out_dir)


def _summary(model, docling_json: Path) -> dict:
    return {
        "paragraphs": len(model.of_type(T.PARAGRAPH)) + len(model.of_type(T.ARTICLE)),
        "elements": len(model.elements),
        "parser_warnings": len(model.warnings),
        "uncertain_elements": sum(e.uncertain for e in model.elements),
        "toc_found": any(e.type == T.TOC for e in model.elements),
    }


GERMAN_LAW = LegalProfile(
    mode="german_law",
    model_profile=None,
    legal_system="de",
    language="de",
    recognize=_recognize,
    resolve_footnotes=_resolve_footnotes,
    sentence_units=frozenset({T.ABSATZ}),
    units_if_no_subunits={T.PARAGRAPH: T.ABSATZ, T.ARTICLE: T.ABSATZ, T.ANNEX_HEADING: T.ABSATZ},
    list_types=frozenset({T.NUMMER, T.BUCHSTABE, T.DOPPELBUCHSTABE, T.UNMARKED_LIST_ITEM}),
    toc=TOC,
    json_types={
        T.TEIL: "part", T.KAPITEL: "chapter", T.ABSCHNITT: "division", T.UNTERABSCHNITT: "subdivision",
        T.PARAGRAPH: "section", T.ARTICLE: "article", T.ABSATZ: "subsection", T.NUMMER: "number", T.BUCHSTABE: "letter",
        T.DOPPELBUCHSTABE: "letter", T.ANLAGE: "annex", T.ANNEX_HEADING: "heading",
    },  # fmt: skip
    # German drafting terms (Handbuch der Rechtsförmlichkeit)
    json_native_terms={
        T.TEIL: "Teil", T.KAPITEL: "Kapitel", T.ABSCHNITT: "Abschnitt", T.UNTERABSCHNITT: "Unterabschnitt",
        T.PARAGRAPH: "Paragraph", T.ARTICLE: "Artikel", T.ABSATZ: "Absatz", T.SENTENCE: "Satz", T.NUMMER: "Nummer", T.BUCHSTABE: "Buchstabe",
        T.DOPPELBUCHSTABE: "Doppelbuchstabe", T.ANLAGE: "Anlage", T.ANNEX_HEADING: "Nummer",
    },  # fmt: skip
    json_nesting={
        "part": {"document"},
        "chapter": {"document", "part"},
        "division": {"document", "part", "chapter"},
        "subdivision": {"division"},
        "section": {"document", "part", "chapter", "division", "subdivision"},
        "article": {"document", "part", "chapter", "division", "subdivision"},  # a provision numbered "Art. n"
        "subsection": {"section", "article", "annex", "heading"},  # annexes may use Absätze under their numbered headings
        "sentence": {"section", "article", "subsection", "number", "letter", "annex", "heading"},
        "number": {"section", "article", "subsection", "annex", "heading"},
        # under a letter only as a double letter "aa)" (checked in nesting); annexes letter Absätze and headings directly
        "letter": {"number", "letter", "subsection", "heading", "annex"},
        "annex": {"document"},
        "heading": {"annex", "heading"},  # a numbered heading of an annex ("1", "1.2", "1.2.3")
    },
    json_document_type=lambda md: "de_legislation",
    json_id_parts=lambda md: None,
    write_reports=_write_reports,
    has_structure=lambda model: bool(model.of_type(T.PARAGRAPH) or model.of_type(T.ARTICLE)),
    unsupported_summary={"paragraphs": 0},
    unsupported_message=("This document does not look like German legislation: no section headings of the form "
                         "'§ <number> <title>' or 'Art. <number> <title>' were found after a table of contents or at the start of the text. "
                         "ODOS does not produce a legal structure or Legal JSON for it. The Docling extraction "
                         "(raw JSON and Markdown) is still available."),  # fmt: skip
    summary=_summary,
    completed_message="German-law prototype conversion. Structure rules were developed on a limited set of German laws; other documents may be incomplete — check the warnings.",  # fmt: skip
)
