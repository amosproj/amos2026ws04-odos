"""The source text of a Legal JSON as the Rule JSON checks (`odos.rule_json.validate`, `semantics`) read it.

* `SourceText`: the text units of the extracted part of a document (sentences, elements without sentences, tables), their
  category (provision, definition, informative, ...) and which units a citation covers.
* QUANTITIES and DATES. `quantities`, `stated_quantities` and `dates` find the thresholds, measures, fractions, periods
  and dates a sentence states ("weniger als 70 Grad", "zu einem Drittel", "zehn Jahre", "bis zum 14. Januar 2027"),
  without section numbers, citations and dates of other acts.
* COVERAGE. `coverage` reports the sentences and elements that no accepted rule cites as `primary`, those cited only by
  a rejected candidate, and the uncited text worded like a provision (`NORMATIVE_WORDING`). Uncited text may be
  non-normative; the report makes a silently dropped provision visible, it does not decide.

Number words, fractions, units and month names are known for German and English; other languages get the digit-based
part of the check. Nothing here is specific to one law or document type.
"""

from __future__ import annotations

import math
import re
from collections.abc import Iterable, Iterator
from dataclasses import dataclass, field
from typing import Protocol

from odos.rule_json.document_profiles import profile_for
from odos.rule_json.list_coverage import LIST_TYPES, other_items
from odos.rule_json.model import default_parent
from odos.rule_json.source_units import same_quantity, unit_code

NON_NORMATIVE_TYPES = {"heading", "recital", "recitalsIntro", "preamble", "preambleFormula", "enactingFormula",
                       "finalFormula", "citation", "conclusions"}

NUMBER_WORDS = {
    "de": {"ein": 1, "eine": 1, "einem": 1, "einer": 1, "einen": 1, "eines": 1, "zwei": 2, "drei": 3, "vier": 4, "fünf": 5, "sechs": 6,
           "sieben": 7, "acht": 8, "neun": 9, "zehn": 10, "elf": 11, "zwölf": 12, "dreizehn": 13, "vierzehn": 14, "fünfzehn": 15,
           "sechzehn": 16, "siebzehn": 17, "achtzehn": 18, "neunzehn": 19, "zwanzig": 20, "vierundzwanzig": 24, "dreißig": 30,
           "vierzig": 40, "achtundvierzig": 48, "fünfzig": 50, "sechzig": 60, "siebzig": 70, "achtzig": 80, "neunzig": 90, "hundert": 100},
    "en": {"one": 1, "a": 1, "an": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8,
           "nine": 9, "ten": 10, "eleven": 11, "twelve": 12, "thirteen": 13, "fourteen": 14, "fifteen": 15, "sixteen": 16,
           "seventeen": 17, "eighteen": 18, "nineteen": 19, "twenty": 20, "twenty-four": 24, "thirty": 30, "forty": 40,
           "forty-eight": 48, "fifty": 50, "sixty": 60, "seventy": 70, "eighty": 80, "ninety": 90, "hundred": 100},
}
# what multiplies the number before it, and words for a period, as the quantity they mean (for `stated_values`)
MULTIPLES = {
    "de": {"tausend": 1e3, "million": 1e6, "millionen": 1e6, "mio": 1e6, "milliarde": 1e9, "milliarden": 1e9, "mrd": 1e9},
    "en": {"thousand": 1e3, "million": 1e6, "billion": 1e9},
}
PERIODS = {
    "de": {"halbjähr": (6, "month"), "vierteljähr": (3, "month"), "jähr": (12, "month"), "monatlich": (1, "month"), "wöchentlich": (7, "d"),
           "täglich": (1, "d")},
    "en": {"half-year": (6, "month"), "quarterly": (3, "month"), "annual": (12, "month"), "yearly": (12, "month"), "monthly": (1, "month"),
           "weekly": (7, "d"), "daily": (1, "d")},
}
FRACTIONS = {
    "de": {"hälfte": 1 / 2, "drittel": 1 / 3, "viertel": 1 / 4, "fünftel": 1 / 5, "zehntel": 1 / 10},
    "en": {"half": 1 / 2, "third": 1 / 3, "thirds": 1 / 3, "quarter": 1 / 4, "quarters": 1 / 4, "fifth": 1 / 5, "tenth": 1 / 10},
}
# "ab dem dritten Geschoss", "from the third storey": the number a rule compares with
ORDINALS = {
    "de": (r"e[nmrs]?", {"dritt": 3, "viert": 4, "fünft": 5, "sechst": 6, "siebt": 7, "siebent": 7, "acht": 8, "neunt": 9, "zehnt": 10}),
    "en": ("", {"third": 3, "fourth": 4, "fifth": 5, "sixth": 6, "seventh": 7, "eighth": 8, "ninth": 9, "tenth": 10}),
}
# a number in a form that is not read: a compound number word ("zweihundert", "twenty-five"), one with a half
# ("eineinhalb", "two and a half", "2½"), a ratio ("1:20")
_UNREAD_FIGURES = r"[¼½¾⅓⅔]|(?<![\d.,])\d{1,2}\s?:\s?\d{1,3}(?!\d)"
UNREAD = {
    "de": re.compile(_UNREAD_FIGURES + r"|\b\w*(?:hundert|tausend|und(?:zwanzig|dreißig|vierzig|fünfzig|sechzig|siebzig|achtzig|neunzig))\w*|"
                     r"\b(?:\w+einhalb|anderthalb|halbe[nrs]?|\w+(?:viertel|drittel))\b", re.I),
    "en": re.compile(_UNREAD_FIGURES + r"|\b(?:twenty|thirty|forty|fifty|sixty|seventy|eighty|ninety)[\s-](?:one|two|three|four|five|six|seven|eight|nine)\b|"
                     r"\b\w+\s+(?:hundred|dozen)\b|\band\s+a\s+(?:half|quarter)\b|\bfortnight\w*", re.I),
}
MONTHS = {
    "de": ["januar", "februar", "märz", "april", "mai", "juni", "juli", "august", "september", "oktober", "november", "dezember"],
    "en": ["january", "february", "march", "april", "may", "june", "july", "august", "september", "october", "november", "december"],
}
DATE_OF_ANOTHER_ACT = re.compile(r"(?:\bvom|\bof|\bdu)\s*$", re.IGNORECASE)
# the symbol after a figure ("0,5 bar"). No pressure are the word ("1 Bar", "a bar", "2 bar codes"), a product ("50 bar·L", with
# any of the dots documents write) and a rate ("3 bar/min")
_BAR = (r"(?:(?<=\d)|(?<=\d\s))(?-i:bar)(?!\s*[·\u0387\u2219\u22c5\u30fb×*]|/[^\W\d]|\s+l\b|"
        r"[\s-]+(?:codes?|charts?|graphs?|counters?|stools?|tables?|seats?|areas?|staff)\b)")
UNIT_WORDS = (_BAR + r"|v\.\s?H\.|vom\s+Hundert|kN/m²|kN/m2|N/mm²|N/mm2|m|cm|mm|km|m2|m²|m3|m³|%|‰|ppm|°C|°|kg|t|kN|N|Pa|kPa|MPa|dB|dB\(A\)|lx|K|W|kW|V|A|s|min|h|deg|"
              r"Meter|Metern|Zentimeter|Millimeter|Kilometer|Quadratmeter|Kubikmeter|Prozent|Grad|Kilogramm|Tonnen|"
              r"Sekunden?|Minuten?|Stunden?|Tag(?:e|en|es)?|Wochen?|Monat(?:e|en|s)?|Jahr(?:e|en|es)?|"
              r"metres?|meters?|percent|degrees?|seconds?|minutes?|hours?|days?|weeks?|months?|years?")
CITATION_WORDS = (r"§§?|Abs\.|Absatz|Absätze|Absätzen|Satz|Sätze|Sätzen|Nr\.|Nummer|Nummern|Buchstabe|Buchstaben|Artikel|Art\.|"
                  r"Anhang|Anhänge|Teil|Kapitel|Abschnitt|Unterabsatz|Ziffer|Verordnung|Richtlinie|Beschluss|"
                  r"Article|Articles|Annex|Annexes|paragraph|paragraphs|point|points|subparagraph|Regulation|Directive|"
                  r"Decision|Section|Chapter|Part|Gebäudeklassen?|Klassen?|class|classes")
# words before a number that make it a reference to a provision
REFERRING = {"de": r"(?:\bnach|\bgemäß|\bgem\.|\bim Sinne (?:von|des|der)|\bsiehe|\bvgl\.|\blaut|\bin)\s*$",
             "en": r"(?:\bin accordance with|\baccording to|\bsee|\bunder|\bdefined in|\bspecified in|\bgiven in|\bin)\s*$"}
# titles of the provisions that state where a document (or a part of it) applies
# "Anwendungsbereich", "Gegenstand und Anwendungsbereich", "Ziel, Anwendungsbereich", "Zweck und Geltungsbereich"
SCOPE_TITLE = re.compile(r"^\s*(?:(?:Gegenstand|Ziel|Zweck|Subject matter|Purpose|Objective)(?:\s+(?:und|and)\s+|\s*,\s*))?"
                         r"(?:Anwendungsbereich|Geltungsbereich|Scope|Field of application)\b", re.I)
# wording that compares a value with a limit
COMPARING = {"de": r"\b(?:mindestens|höchstens|maximal|minimal|wenigstens|weniger|mehr|größer|kleiner|über|unter|bis|"
                   r"zwischen|ab|überschreiten|unterschreiten)\b|[<>≤≥]",
             "en": r"\b(?:at least|at most|minimum|maximum|more|less|greater|smaller|above|below|exceed\w*|between|"
                   r"up to)\b|[<>≤≥]"}
# wording that requires, forbids, permits, recommends, defines or sets a scope (for coverage, not for the type of a rule)
NORMATIVE_WORDING = {
    "de": (r"\b(?:muss|müssen|darf|dürfen|soll|sollen|sollte|sollten|kann|können|gilt|gelten|bezeichnet)\b|"
           r"\b(?:ist|sind|hat|haben)\b[^.;]{0,120}?\bzu\s+\w+|"
           r"\b(?:ist|sind)\s+(?:\w+\s+)?(?:verpflichtet|unzulässig|zulässig|verboten|erforderlich|ausgeschlossen|ausreichend)\b"),
    "en": (r"\b(?:shall|must|may|should|cannot|means|appl(?:y|ies))\b|"
           r"\b(?:is|are)\s+(?:not\s+)?(?:required|permitted|prohibited|allowed|sufficient)\b"),
}
# the numbers of a list of cited provisions ("der Nummern 2.10, 2.11, 3.4"): dotted numbers too
_CITED_NUMBER = re.compile(rf"(?:{CITATION_WORDS})\s*(?:[\dIVXivx]+(?:\.\d+)*[a-z]?(?:\s*(?:,|bis|und|oder|to|and|or|-)\s*))*$")
_JOURNAL = re.compile(r"\b(?:ABl|BGBl|GVBl|GBl|OJ|Amtsblatt|Bundesgesetzblatt|Official\s+Journal)\b\.?[^;()]{0,36}$")
_PAGE = re.compile(r"[Ss]\.\s*\d")  # "393 S. 1": a page, not seconds
# "10 000 m³": digit groups separated by a (thin, non-breaking) space are one number
# and so is one with both signs ("1.500,5", "1,500.5"), or with one of them twice ("1.500.000")
_DIGITS = (r"(?<!\d)\d{1,3}(?:[ \u00a0\u202f]\d{3})+(?:,\d+)?(?![\d.,])|"
           r"(?<![\d.,])\d{1,3}(?:(?:\.\d{3})+,\d+|(?:,\d{3})+\.\d+|(?:\.\d{3}){2,}|(?:,\d{3}){2,})(?![\d.,]*\d)|"
           r"\d+(?:[.,]\d+)?(?!\.\d)")


# "a second exit": the next one, not 1 s; "a third party": no third of anything
_ORDINAL = re.compile(r"(?:an?\s+)?(?:second|third|fifth|tenth)\s+(?!(?:of|or|and|after|before|at|in|more|less|[a-z]+er)\b)[a-z]", re.I)


@dataclass(frozen=True)
class Quantity:
    value: float
    text: str
    unit: str | None = None  # unit code (`odos.rule_json.source_units`) when the text names a known unit

    def matches(self, values: set[float]) -> bool:
        # 10 % may be written as 0.1, and as the factor of what exceeds or falls short of something by 10 % (1.1, 0.9)
        share = self.value / 100
        candidates = {self.value, share, 1 + share, 1 - share} - {0} if self.unit == "%" else {self.value}
        # a fraction named in words ("ein Drittel") may be written rounded (0.33); a stated number is that number (245 is not 246)
        rounded = not math.isclose(self.value, round(self.value, 6), rel_tol=0, abs_tol=1e-9)
        return any(math.isclose(c, v, rel_tol=0.01 if rounded else 1e-9, abs_tol=1e-9) for c in candidates for v in values)


def _language(language: str | None) -> str:
    return (language or "").split("-")[0].lower()


def _to_number(token: str, language: str) -> float | None:
    if re.fullmatch(_DIGITS, token):
        token = re.sub(r"[ \u00a0\u202f]", "", token)
        if language == "de":
            token = token.replace(".", "").replace(",", ".") if re.fullmatch(r"\d{1,3}(?:\.\d{3})+(?:,\d+)?", token) else token.replace(",", ".")
        elif re.fullmatch(r"[1-9]\d{0,2}(?:,\d{3})+(?:\.\d+)?", token):
            token = token.replace(",", "")
        else:  # "0,80 m": the Official Journal writes the decimal comma in English too
            token = token.replace(",", ".")
        try:
            return float(token)
        except ValueError:
            return None
    return NUMBER_WORDS.get(language, {}).get(token.lower())


def _section_reference(text: str, match: re.Match, lang: str, sections: frozenset[str]) -> bool:
    """Whether a bare decimal ("3.1") names a section of the document rather than a factor: its text is the number of a
    structural unit and the words before it refer to a provision ("im Sinne von 3.1", "according to 3.1"). A matching
    number without such words stays a value."""
    return match.group(1) in sections and bool(REFERRING.get(lang) and re.search(REFERRING[lang], text[:match.start()]))


def quantities(text: str, language: str | None, sections: frozenset[str] = frozenset()) -> list[Quantity]:
    """Measures with a unit, fractions, decimal factors and periods stated in `text`, not section numbers (also not the
    numbers of `sections`, the document's structural units, where `_section_reference` says so)."""
    lang = _language(language)
    words = "|".join(sorted(NUMBER_WORDS.get(lang, {}), key=len, reverse=True))
    number = rf"(?<!\d)(?<!\d:)(?:{_DIGITS})" + (rf"|\b(?:{words})\b" if words else "")  # "20:00 hours" is a time of day, not 0 h
    found: list[Quantity] = []
    taken: list[tuple[int, int]] = []

    def add(match: re.Match, value: float, unit: str | None = None) -> None:
        if any(s <= match.start() < e for s, e in taken):
            return
        if _CITED_NUMBER.search(text[max(0, match.start() - 60):match.start()]):
            return
        if _JOURNAL.search(text[max(0, match.start() - 40):match.start()]) or _PAGE.match(text, match.end() - 1):
            return  # "ABl. L 393 S. 1", "BGBl. I S. 2179": series, number and page of an official journal
        taken.append(match.span())
        found.append(Quantity(value, match.group(0).strip(), unit_code(unit)))

    fractions = FRACTIONS.get(lang, {})
    if fractions:
        names = "|".join(sorted(fractions, key=len, reverse=True))
        for m in re.finditer(rf"(?:({number})\s+)?\b({names})\b", text, re.IGNORECASE):
            count = _to_number(m.group(1), lang) if m.group(1) else 1
            if count is not None and not (lang == "en" and _ORDINAL.match(text, m.start())):
                add(m, count * fractions[m.group(2).lower()])
    for m in re.finditer(rf"({number})\s*({UNIT_WORDS})(?![\w²³])", text, re.IGNORECASE if lang else 0):
        value = _to_number(m.group(1), lang)
        if value is not None and not (lang == "en" and _ORDINAL.match(text, m.start())):
            add(m, value, m.group(2))
    for m in re.finditer(r"(?<![\w.,])(\d+[.,]\d+)(?![\w.,]*\d)", text):  # a bare decimal factor ("0,4 H")
        value = _to_number(m.group(1), lang)
        if value is not None and not _section_reference(text, m, lang, sections):
            add(m, value)
    return found


def stated_values(text: str, language: str | None) -> tuple[set[float], list[Quantity], bool]:
    """Every number `text` writes, read generously, its quantities, and whether it writes none in a form that is not read
    (`UNREAD`, or the number words of another language): for the question whether a number stands in the text at all, not
    for what the text requires. Counted are number words also as a part of a word ("dreimal", "vierzehntägig"), ordinals,
    fractions ("1/8") and what they are added to or taken from, the whole numbers of a range ("1 bis 5"), multiples
    ("2 Millionen") and periods ("halbjährlich": 6 months)."""
    lang = _language(language)
    words = "|".join(sorted(NUMBER_WORDS.get(lang, {}), key=len, reverse=True))
    number = rf"{_DIGITS}" + (rf"|\b(?:{words})" if words else "")
    found = quantities(text, language)
    numbers = {q.value for q in found} | {v for m in re.finditer(number, text, re.I) if (v := _to_number(m.group(0), lang)) is not None}
    numbers |= {int(a) / int(b) for a, b in re.findall(r"(?<![\d/])(\d{1,3})/(\d{1,3})(?![\d/])", text) if int(b)}
    numbers |= {1 + sign * q.value for q in found if not q.unit and q.value < 1 for sign in (1, -1)  # "um ein Viertel größer": 1.25
                if re.search(rf"\b(?:um|by)\s+(?:\w+\s+){{0,2}}{re.escape(q.text)}", text, re.I)}
    for first, last in re.findall(r"(?<![\d.,])(\d{1,2})\s*(?:bis|to|–|-)\s*(\d{1,2})(?![\d.,]*\d)", text):
        numbers |= {float(n) for n in range(int(first), int(last) + 1)}
    for m in re.finditer(rf"({number})\s*({'|'.join(MULTIPLES.get(lang, {})) or '(?!)'})\b", text, re.I):
        if (value := _to_number(m.group(1), lang)) is not None:
            numbers.add(value * MULTIPLES[lang][m.group(2).lower()])
    ending, ordinals = ORDINALS.get(lang, ("", {}))
    numbers |= {float(n) for stem, n in ordinals.items() if re.search(rf"\b{stem}{ending}\b", text, re.I)}
    periods = [Quantity(float(n), word, unit) for word, (n, unit) in PERIODS.get(lang, {}).items() if word in text.lower()]
    return numbers, found + periods, lang in UNREAD and all(m.group(0).lower() in NUMBER_WORDS[lang] for m in UNREAD[lang].finditer(text))


_SENTENCE = re.compile(r"(?<=[.;!?])\s+(?=[A-ZÄÖÜ„“(])")


def stated_quantities(text: str, language: str | None, source: "SourceText | None" = None) -> list[Quantity]:
    """`quantities` of `text` that state a value. Left out are section numbers of the document and the quantities of a
    sentence that only says two of them are equal in different units ("0,87 m und 870 mm bedeuten denselben Wert"): a
    unit conversion, no threshold. A sentence with comparing ("mindestens", "at most") or normative wording keeps them."""
    sections = source.numbers if source else frozenset()
    found = quantities(text, language, sections)
    lang = _language(language)
    pattern = "|".join(p for p in (COMPARING.get(lang), NORMATIVE_WORDING.get(lang), source.profile_words if source else None) if p)
    if not pattern:
        return found
    conversions: list[str] = []
    for sentence in _SENTENCE.split(text):
        own = [q for q in quantities(sentence, language, sections) if q.unit]
        if len(own) > 1 and not re.search(pattern, sentence, re.IGNORECASE) and all(
                any(o is not q and o.unit != q.unit and same_quantity(q.value, q.unit, o.value, o.unit) for o in own) for q in own):
            conversions += [q.text for q in own]
    for t in conversions:
        found.remove(next(q for q in found if q.text == t))
    return found


def dates(text: str, language: str | None) -> list[tuple[str, str]]:
    """(ISO date, text) of calendar dates in `text`, except the date of another act ("Richtlinie ... vom 17. Mai 2006")."""
    lang = _language(language)
    out = []
    for m in re.finditer(r"\b(\d{4})-(\d{2})-(\d{2})\b", text):
        out.append((m.group(0), m.group(0)))
    months = MONTHS.get(lang, [])
    if months:
        names = "|".join(months)
        for m in re.finditer(rf"\b(\d{{1,2}})\.?\s+({names})\s+(\d{{4}})\b", text, re.IGNORECASE):
            if DATE_OF_ANOTHER_ACT.search(text[max(0, m.start() - 6):m.start()]):
                continue
            iso = f"{m.group(3)}-{months.index(m.group(2).lower()) + 1:02d}-{int(m.group(1)):02d}"
            out.append((iso, m.group(0)))
    return out


# ── the logic of a record ─────────────────────────────────────────────────────────────────────────────────────────────


# ── source text ───────────────────────────────────────────────────────────────────────────────────────────────────────


def _nodes(structure: list[dict]) -> Iterator[dict]:
    for node in structure:
        yield node
        yield from _nodes(node.get("children", []))


# informative by their type: notes, examples, figures, footnotes, and the foreword and introduction of a standard
INFORMATIVE_TYPES = {"note", "example", "figure", "footnote", "foreword", "introduction"}


def _categories(structure: list[dict]) -> dict[str, str]:
    """element ID -> what its text is, from the structure alone: "informative" (notes, examples, figures and their text,
    an annex classified as informative), "definition", "table", "formula" or "provision"."""
    out: dict[str, str] = {}

    def visit(node: dict, inherited: str | None) -> None:
        kind = node.get("type")
        if inherited is None and (kind in INFORMATIVE_TYPES or node.get("classification") == "informative"):
            inherited = "informative"
        elif inherited is None and kind == "definition":
            inherited = "definition"
        out[node["id"]] = inherited or (kind if kind in ("table", "formula") else "provision")
        for child in node.get("children", []):
            visit(child, inherited)

    for node in structure:
        visit(node, None)
    return out


class Citation(Protocol):
    """A cited element, with one of its sentences or none, and the role of the citation (`odos.rule_json.model.Source`)."""
    @property
    def element(self) -> str: ...
    @property
    def sentence(self) -> str | None: ...
    @property
    def role(self) -> str: ...


@dataclass
class SourceText:
    """The text units of the extracted part of a Legal JSON: its sentences and the elements without sentences."""
    language: str | None
    elements: dict[str, dict]  # element ID -> node (only normative elements in scope with own text)
    sentences: dict[str, str]  # sentence ID -> text (marker removed)
    sentence_elements: dict[str, tuple[str, ...]]  # sentence ID -> element IDs, in the order of its ranges
    sentences_of: dict[str, list[str]]  # element ID -> sentence IDs on it
    categories: dict[str, str] = field(default_factory=dict)  # element ID -> `_categories`
    numbers: frozenset[str] = frozenset()  # the numbers of the document's structural units ("3.1", "A.2", "5")
    profile_words: str | None = None  # binding or recommending wording of the document type, for `is_normative`
    tables: dict[str, str] = field(default_factory=dict)  # table ID -> its rows as text (a coverage unit of its own)
    parts: dict[str, tuple[tuple[str, str], ...]] = field(default_factory=dict)  # sentence ID -> (element ID, its part of the sentence)
    items: frozenset[str] = frozenset()  # the list items of the document
    parent: dict[str, str | None] = field(default_factory=dict)

    @classmethod
    def of(cls, document: dict, scope: list[str] | None = None, exclude: list[str] | None = None) -> "SourceText":
        nodes = list(_nodes(document.get("structure", [])))
        items = frozenset(n["id"] for n in nodes if n.get("type") in LIST_TYPES)
        parent = {child["id"]: n["id"] for n in nodes for child in n.get("children") or [] if isinstance(child, dict) and isinstance(child.get("id"), str)}
        categories = _categories(document.get("structure", []))
        numbers = frozenset(str(n["number"]) for n in nodes if n.get("number") not in (None, ""))
        if scope:
            inside: set[str] = set()
            by_id = {n["id"]: n for n in nodes}
            for element_id in scope:
                if element_id in by_id:
                    inside |= {n["id"] for n in _nodes([by_id[element_id]])}
            for element_id in exclude or []:  # owned by another part of a divided provision
                if element_id in by_id:
                    inside -= {n["id"] for n in _nodes([by_id[element_id]])}
            nodes = [n for n in nodes if n["id"] in inside]
        elements = {n["id"]: n for n in nodes if n.get("type") not in NON_NORMATIVE_TYPES
                    and isinstance(n.get("text"), str) and n["text"].strip()}
        tables = {n["id"]: "; ".join(" | ".join(str(c) for c in row) for row in n["rows"] if isinstance(row, list))
                  for n in nodes if n.get("type") == "table" and isinstance(n.get("rows"), list) and n["rows"]
                  and n["id"] not in elements}
        sentences, sentence_elements, sentences_of, sentence_parts = {}, {}, {}, {}
        for s in document.get("sentences", []):
            ranges = [r for r in s.get("ranges", []) if isinstance(r, dict)]
            if not ranges or not all(r.get("elementId") in elements for r in ranges):
                continue
            marker = s.get("marker") if isinstance(s.get("marker"), dict) else {}
            parts = []
            for r in ranges:
                text = elements[r["elementId"]]["text"]
                start, end = r.get("start", 0), r.get("end", len(text))
                if marker.get("elementId") == r["elementId"] and marker.get("start") == start:
                    start = max(start, marker.get("end", start))
                parts.append((r["elementId"], text[start:end].strip()))
            sentences[s["id"]] = " ".join(text for _, text in parts)
            sentence_parts[s["id"]] = tuple(parts)
            sentence_elements[s["id"]] = tuple(dict.fromkeys(r["elementId"] for r in ranges))
            for r in ranges:
                sentences_of.setdefault(r["elementId"], []).append(s["id"])
        profile = profile_for(document)
        language = _language(document.get("language"))
        words = [w for w in (dict(profile.binding_words).get(language), dict(profile.recommendation_words).get(language)) if w]
        return cls(document.get("language"), elements, sentences, sentence_elements, sentences_of,
                   {e: categories.get(e, "provision") for e in [*elements, *tables]}, numbers, "|".join(words) or None, tables,
                   sentence_parts, items, parent)

    def element_of(self, unit: str) -> str:
        """The element a sentence starts on (an element ID stands for itself)."""
        return next(iter(self.sentence_elements.get(unit, ())), unit)

    def category_of(self, unit: str) -> str:
        """The category of a sentence or element (`_categories`); a sentence takes that of its element(s)."""
        kinds = {self.categories.get(e, "provision") for e in self.sentence_elements.get(unit, {unit})}
        return next((k for k in ("provision", "definition", "table", "formula") if k in kinds), "informative")

    def is_normative(self, unit: str) -> bool:
        """Whether the unit's wording requires, forbids, permits or recommends something (`NORMATIVE_WORDING` of the
        language and the document type's own vocabulary). Text in another language counts as normative."""
        pattern = NORMATIVE_WORDING.get(_language(self.language))
        if not pattern:
            return True
        if self.profile_words:
            pattern = f"{pattern}|{self.profile_words}"
        return bool(re.search(pattern, self.text_of(unit), re.IGNORECASE))

    def units_cited(self, citations: Iterable[Citation], roles: tuple[str, ...] = ("primary",)) -> set[str]:
        """Sentence IDs (or, for elements without sentences, element IDs) cited with one of `roles`. An element cited
        without a sentence stands for all of its sentences."""
        out: set[str] = set()
        for citation in citations:
            element_id, sentence_id = citation.element, citation.sentence
            if citation.role not in roles or not isinstance(element_id, str) or not isinstance(sentence_id, (str, type(None))):
                continue
            if sentence_id in self.sentences:
                out.add(sentence_id)
            elif element_id in self.sentences_of:
                out |= set(self.sentences_of[element_id])
            elif element_id in self.elements or element_id in self.tables:
                out.add(element_id)
        return out

    def text_of(self, unit: str) -> str:
        """The running text of a sentence or element; a table has none, see `display_text`."""
        return self.sentences.get(unit) or self.elements.get(unit, {}).get("text", "")

    def wording(self, citations: Iterable[Citation]) -> str:
        """The text the primary `citations` cite: of a sentence that runs through a list, without the items they do not name
        (`list_coverage.other_items`)."""
        citations = list(citations)
        named = [c.element for c in citations if c.role == "primary" and isinstance(c.element, str)]
        texts = []
        for unit in sorted(self.units_cited(citations)):
            parts = self.parts.get(unit, ())
            others = other_items([e for e, _ in parts], named, self.items, lambda e: self.parent.get(e, default_parent(e))) if len(parts) > 1 else set()
            texts.append(" ".join(text for e, text in parts if e not in others) if others else self.text_of(unit))
        return " ".join(texts)

    def display_text(self, unit: str) -> str:
        return self.text_of(unit) or self.tables.get(unit, "")


def coverage(cited: list[list[Citation]], source: SourceText, rejected: list[list[Citation]] | None = None) -> dict:
    """Which sentences and elements of the extracted text no accepted record cites as `primary`. `cited` holds the
    citations of each accepted record, `rejected` those of each rejected candidate."""
    units_cited = set().union(*(source.units_cited(c) for c in cited))
    cited_elements = {c.element for citations in cited for c in citations if c.role == "primary"}
    in_rejected: set[str] = set()
    for citations in rejected or []:
        in_rejected |= source.units_cited(citations) | {c.element for c in citations if isinstance(c.element, str)}
    units = [*source.sentences, *(e for e in source.elements if e not in source.sentences_of), *source.tables]
    uncited_units = [u for u in units if u not in units_cited]
    uncited_elements = [e for e in source.elements if e not in cited_elements]

    def entry(unit: str) -> dict:
        text = source.display_text(unit)
        return {"id": unit, "text": text[:160] + ("…" if len(text) > 160 else ""), "category": source.category_of(unit)}

    by_category: dict[str, dict[str, int]] = {}
    for unit in units:
        counts = by_category.setdefault(source.category_of(unit), {"units": 0, "cited": 0})
        counts["units"] += 1
        counts["cited"] += unit in units_cited
    return {
        "sentences": len(units), "sentencesCited": len(units) - len(uncited_units),
        "uncitedSentences": [entry(u) for u in uncited_units],
        "elements": len(source.elements), "elementsCited": len(source.elements) - len(uncited_elements),
        "uncitedElements": [entry(e) for e in uncited_elements],
        "citedOnlyByRejected": sorted(u for u in [*uncited_units, *uncited_elements] if u in in_rejected),
        "byCategory": by_category,
        # the uncited text most likely to hold a missing rule: definitions, tables, formulae and provision text worded
        # as a requirement, permission, recommendation or scope; informative text (notes, examples, figures) never
        "uncitedNormative": [entry(u) for u in uncited_units if _possibly_normative(source, u)],
    }


def _possibly_normative(source: SourceText, unit: str) -> bool:
    kind = source.category_of(unit)
    return kind in ("definition", "table", "formula") or (kind == "provision" and source.is_normative(unit))


# ── values of the logic against the cited source ──────────────────────────────────────────────────────────────────────


# ── modality against the wording ──────────────────────────────────────────────────────────────────────────────────────


