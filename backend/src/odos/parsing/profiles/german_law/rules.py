"""Recognition rules of the German-law profile (§ or Art., Teil/Kapitel/Abschnitt, Absatz, Nummer, Buchstabe), so the
recognizer stays reusable across German laws. Language data (ordinal words, months) lives in `lang_de`.

A German act numbers its provisions either with "§" or, like the Basic Law and the Bavarian statutes, as articles
("Art. 6 Abstandsflächen", "Artikel 3 Inkrafttreten"). `GERMAN_LAW_RULES` reads § provisions, `ARTICLE_RULES` the same
structure with article provisions; the recognizer picks one per document from its headings."""

from __future__ import annotations

import re
from dataclasses import dataclass, field, replace

from odos.normalization.lang_de import CITATION_WORDS, ORDINAL_STEMS, REPEALED_MARKER
from odos.document_model import ElementType

NUM = r"(\d+[a-z]?)"
SECTION_SIGN = r"§"
ARTICLE_WORD = r"(?:Art\.|Artikel|ARTIKEL)"


def _provision_patterns(sign: str) -> dict[str, re.Pattern]:
    """The patterns of a provision heading printed with `sign` ("§" or an article word)."""
    return {
        "paragraph_heading_strict": re.compile(rf"^{sign}\s*\d+[a-z]?\s+\S"),
        "paragraph_heading_any": re.compile(rf"^{sign}\s*\d+[a-z]?(\s+\S.*)?$", re.S),
        "provision_marker": re.compile(rf"(?<!§){sign}(?!§)\s*\d"),
        "provision_start": re.compile(rf"^{sign}"),
        # a heading Docling did not label as one: the bare marker, a repealed provision, the heading on one line
        "bare_provision": re.compile(rf"^{sign}\s*(\d+[a-z]?)$"),
        "repealed_provision": re.compile(rf"^{sign}\s*(\d+[a-z]?)\s*(?:\(\s*{REPEALED_MARKER}\s*\)|[–—-]\s*{REPEALED_MARKER}\s*[–—-]?)\.?$", re.I),
        "titled_provision": re.compile(rf"^{sign}\s*(\d+[a-z]?)\s+(?!{CITATION_WORDS})([A-ZÄÖÜ(]\S*.*)$", re.S),
    }
DIVISION_NUM = r"(\d+[a-z]?|[IVXLC]+)"  # Teil/Kapitel/Abschnitt may be numbered in Roman numerals ("Teil I")

ORDINAL_KINDS = {"Teil": ElementType.TEIL, "Kapitel": ElementType.KAPITEL, "Abschnitt": ElementType.ABSCHNITT,
                 "Unterabschnitt": ElementType.UNTERABSCHNITT}  # fmt: skip


@dataclass(frozen=True)
class LegalStructureRules:
    toc_titles: tuple[str, ...] = ("inhaltsübersicht", "inhaltsverzeichnis", "inhalt")
    # a contents title at the end of an annex heading ("Anhang Anforderungen Inhaltsübersicht"); not "Inhalt", which
    # ends many annex titles of their own ("Art und Inhalt der Bauvorlagen" set over two lines)
    annex_toc_suffixes: tuple[str, ...] = ("inhaltsübersicht", "inhaltsverzeichnis")
    footnote_titles: tuple[str, ...] = ("fußnote",)
    # structural headings: type -> regex with groups (number, title)
    headings: dict[ElementType, re.Pattern] = field(
        default_factory=lambda: {
            # printed in title case or in capitals ("TEIL 7 SCHLUSSVORSCHRIFTEN")
            ElementType.TEIL: re.compile(rf"^(?:Teil|TEIL)\s+{DIVISION_NUM}\b\s*(.*)$", re.S),
            ElementType.KAPITEL: re.compile(rf"^(?:Kapitel|KAPITEL)\s+{DIVISION_NUM}\b\s*(.*)$", re.S),
            ElementType.UNTERABSCHNITT: re.compile(rf"^(?:Unterabschnitt|UNTERABSCHNITT)\s+{DIVISION_NUM}\b\s*(.*)$", re.S),
            ElementType.ABSCHNITT: re.compile(rf"^(?:Abschnitt|ABSCHNITT)\s+{DIVISION_NUM}\b\s*(.*)$", re.S),
            ElementType.PARAGRAPH: re.compile(rf"^§\s*{NUM}\b\s*(.*)$", re.S),
            # "Anlage 2 ...", "Anhang 3 ...", "Anhang A Gruppenprüfung" (a single capital before a title), or an unnumbered
            # annex with a title: "Anhang Anforderungen und Maßnahmen ...", "Anlage (zu § 3)", "Anhang zu § 5". Without a
            # number the title must start like one (a capital, "(", "zu").
            ElementType.ANLAGE: re.compile(
                r"^(?:Anlage|Anhang|ANLAGE|ANHANG)(?:\s+(\d+[a-z]?|[IVX]+|[A-Z](?=\s+(?:[A-ZÄÖÜ(„\"]|zu[mr]?\b)|\s*$))\b\s*|"
                r"(?:\s+(?=[A-ZÄÖÜ(„\"]|zu[mr]?\b)|\s*$))(.*)$", re.S),
        }
    )
    # hierarchy depth: a node closes every open node of equal or deeper level
    levels: dict[ElementType, int] = field(
        default_factory=lambda: {
            ElementType.TEIL: 1,
            ElementType.ANLAGE: 1,
            ElementType.KAPITEL: 2,
            ElementType.ABSCHNITT: 3,
            ElementType.UNTERABSCHNITT: 4,
            ElementType.PARAGRAPH: 5,
            ElementType.ABSATZ: 6,
            ElementType.NUMMER: 7,
            ElementType.BUCHSTABE: 8,
            ElementType.DOPPELBUCHSTABE: 9,
        }
    )
    absatz: re.Pattern = re.compile(rf"^\({NUM}\)\s*(.*)$", re.S)
    nummer_marker: re.Pattern = re.compile(rf"^{NUM}\.$")
    nummer_text: re.Pattern = re.compile(rf"^\[?{NUM}\.\s+(\S.*)$", re.S)
    buchstabe_marker: re.Pattern = re.compile(r"^([a-z])\)$")
    doppelbuchstabe_marker: re.Pattern = re.compile(r"^([a-z]{2})\)$")
    # the provision sign: "§" (slug "par", "§ 12 Title") or an article word (slug "art", "Art. 12 Title")
    provision_label: str = "§"
    provision_slug: str = "par"
    paragraph_heading_strict: re.Pattern = _provision_patterns(SECTION_SIGN)["paragraph_heading_strict"]
    paragraph_heading_any: re.Pattern = _provision_patterns(SECTION_SIGN)["paragraph_heading_any"]
    provision_marker: re.Pattern = _provision_patterns(SECTION_SIGN)["provision_marker"]
    provision_start: re.Pattern = _provision_patterns(SECTION_SIGN)["provision_start"]
    bare_provision: re.Pattern = _provision_patterns(SECTION_SIGN)["bare_provision"]
    repealed_provision: re.Pattern = _provision_patterns(SECTION_SIGN)["repealed_provision"]
    titled_provision: re.Pattern = _provision_patterns(SECTION_SIGN)["titled_provision"]
    # "Zweiter Teil", also in capitals ("ZWEITER TEIL"); the recognizer reads the words case-insensitively
    ordinal_heading: re.Pattern = re.compile(
        r"^(?P<ord>" + "|".join(sorted([*ORDINAL_STEMS, *(s.upper() for s in ORDINAL_STEMS)], key=len, reverse=True))
        + r")(?:er|es|e|en|ER|ES|E|EN)\s+(?P<kind>Teil|Kapitel|Unterabschnitt|Abschnitt|TEIL|KAPITEL|UNTERABSCHNITT|ABSCHNITT)\b"
        + r"\s*(?P<title>.*)$", re.S)  # fmt: skip
    buchstabe_text: re.Pattern = re.compile(r"^([a-z])\)\s+(\S.*)$", re.S)
    doppelbuchstabe_text: re.Pattern = re.compile(r"^((?P<l>[a-z])(?P=l))\)\s+(?P<content>\S.*)$", re.S)
    # a heading line that lost its "§" in the source: "23 Zertifizierung"
    numeric_heading: re.Pattern = re.compile(r"^(\d+[a-z]?)\s+([A-ZÄÖÜ]\S.*)$", re.S)
    # a numbered heading inside an annex: "1 Allgemeine Anforderungen", "2.3 Fluchtwege", "4.1. Sanitärräume". A single
    # number never has a trailing dot here ("1. Text" is a Nummer of a list); the title starts with a capital (also
    # when the PDF letter-spaces it: "1 A l l geme i ne ...")
    annex_heading: re.Pattern = re.compile(r"^(\d+(?:\.\d+)+\.?|\d+)\s+([A-ZÄÖÜ].*)$", re.S)


GERMAN_LAW_RULES = LegalStructureRules()


def _article_rules(rules: LegalStructureRules) -> LegalStructureRules:
    headings = dict(rules.headings)
    headings[ElementType.PARAGRAPH] = re.compile(rf"^{ARTICLE_WORD}\s*{NUM}\b\s*(.*)$", re.S)
    changes: dict[str, object] = {"headings": headings, "provision_label": "Art.", "provision_slug": "art",
                                  **_provision_patterns(ARTICLE_WORD)}
    return replace(rules, **changes)  # type: ignore[arg-type]  # field names and types as in _provision_patterns


ARTICLE_RULES = _article_rules(GERMAN_LAW_RULES)


ROMAN_VALUES = {"I": 1, "V": 5, "X": 10, "L": 50, "C": 100}


def roman_value(numeral: str) -> int | None:
    """The value of a Roman numeral ("IV" -> 4); None if it is not one."""
    if not numeral or any(c not in ROMAN_VALUES for c in numeral):
        return None
    total = 0
    for a, b in zip(numeral, numeral[1:] + " "):
        v = ROMAN_VALUES[a]
        total += -v if b in ROMAN_VALUES and ROMAN_VALUES[b] > v else v
    return total


def number_key(number: str) -> tuple[int, str]:
    m = re.match(r"(\d+)([a-z]?)$", number)
    if m:
        return int(m.group(1)), m.group(2)
    roman = roman_value(number)
    return (roman, "") if roman is not None else (-1, number)
