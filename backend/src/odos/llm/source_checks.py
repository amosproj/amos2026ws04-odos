"""Checks of model-proposed Rule JSON records against the source text in the Legal JSON.

The checks in `rule_checks` look at a record alone; these compare the records with the text they cite:

* QUANTITIES. A threshold, measure, fraction, period or date stated in a cited sentence ("Dächer mit einer Neigung von
  weniger als 70 Grad", "zu einem Drittel", "zehn Jahre", "bis zum 14. Januar 2027") must appear in the machine-readable
  logic (a condition, requirement, formula, duration or deadline) of a record that cites that sentence as `primary`.
  A number that only appears in a `description` or `summary` cannot be checked by a machine, so it is flagged; so is a
  number a record's own description or summary states that its logic does not contain. A number written into an
  `unresolved` predicate or requirement counts as acknowledged.
* COVERAGE. Sentences and elements of the extracted text that no accepted record cites as `primary` are reported in
  `_generation.coverage`, together with those cited only by a rejected candidate. Such text may be non-normative; the
  report makes a silently dropped provision visible, it does not decide. A sentence that no record cites but whose text
  an exception of an accepted record quotes is also listed under `coveredByExceptionText`: its content is probably in the
  record (exceptions have no source of their own), but the match is a text comparison, not provenance, so the sentence
  stays in `uncitedSentences` and is not counted as cited.

* VALUES. The other direction: every quantity with a unit in a record's logic (a numeric requirement, a threshold of a
  condition, a constant of a formula) must be stated in the elements the record cites (their text, formulae and table
  cells), with equivalent units converted (1.03 m == 1030 mm). A number elsewhere in the document is no evidence, and
  neither is the record's own summary. A value taken from a table must stand in a row whose key cell matches the
  record's condition (the 1030 mm of row "T2", not of row "T1"). A value that is calculated or cannot be found is
  flagged for review, never accepted or rejected automatically; the result of a formula is not checked.
* MODALITY. With the vocabulary of the document-type profile (`odos.llm.profiles`): a binding type whose cited wording is
  only a recommendation ("sollte", "should"), a recommendation whose wording is binding, and a recommendation in a
  document type that has none (German "soll" binds; EU "should" stands in recitals) are flagged.

Number words, fractions, units and month names are known for German and English (`LANGUAGES`); other languages get the
digit-based part of the check. Nothing here is specific to one law or document type.
"""

from __future__ import annotations

import math
import re
from collections.abc import Iterator
from dataclasses import dataclass, field

from odos.llm.profiles import profile_for
from odos.llm.units import same_quantity, unit_code

NON_NORMATIVE_TYPES = {"heading", "recital", "recitalsIntro", "preamble", "preambleFormula", "enactingFormula",
                       "finalFormula", "citation", "conclusions"}

NUMBER_WORDS = {
    "de": {"ein": 1, "eine": 1, "einem": 1, "einer": 1, "einen": 1, "eines": 1, "zwei": 2, "drei": 3, "vier": 4, "fünf": 5, "sechs": 6,
           "sieben": 7, "acht": 8, "neun": 9, "zehn": 10, "elf": 11, "zwölf": 12, "fünfzehn": 15, "zwanzig": 20,
           "dreißig": 30, "vierzig": 40, "fünfzig": 50, "hundert": 100},
    "en": {"one": 1, "a": 1, "an": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8,
           "nine": 9, "ten": 10, "eleven": 11, "twelve": 12, "fifteen": 15, "twenty": 20, "thirty": 30, "forty": 40,
           "fifty": 50, "hundred": 100},
}
FRACTIONS = {
    "de": {"hälfte": 1 / 2, "drittel": 1 / 3, "viertel": 1 / 4, "fünftel": 1 / 5, "zehntel": 1 / 10},
    "en": {"half": 1 / 2, "third": 1 / 3, "thirds": 1 / 3, "quarter": 1 / 4, "quarters": 1 / 4, "fifth": 1 / 5, "tenth": 1 / 10},
}
MONTHS = {
    "de": ["januar", "februar", "märz", "april", "mai", "juni", "juli", "august", "september", "oktober", "november", "dezember"],
    "en": ["january", "february", "march", "april", "may", "june", "july", "august", "september", "october", "november", "december"],
}
DATE_OF_ANOTHER_ACT = re.compile(r"(?:\bvom|\bof|\bdu)\s*$", re.IGNORECASE)
UNIT_WORDS = (r"kN/m²|kN/m2|N/mm²|N/mm2|m|cm|mm|km|m2|m²|m3|m³|%|‰|°C|°|kg|t|kN|N|Pa|kPa|MPa|dB|dB\(A\)|lx|K|W|kW|V|A|s|min|h|deg|"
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
SCOPE_TITLE = re.compile(r"^\s*(?:(?:Gegenstand|Subject matter) (?:und|and) )?(?:Anwendungsbereich|Geltungsbereich|Scope|Field of application)\b", re.I)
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
_CITED_NUMBER = re.compile(rf"(?:{CITATION_WORDS})\s*(?:[\dIVXivx]+[a-z]?(?:\s*(?:,|bis|und|oder|to|and|or|-)\s*))*$")
# "10 000 m³": digit groups separated by a (thin, non-breaking) space are one number
_DIGITS = r"(?<!\d)\d{1,3}(?:[ \u00a0\u202f]\d{3})+(?:,\d+)?(?![\d.,])|\d+(?:[.,]\d+)?(?!\.\d)"


@dataclass(frozen=True)
class Quantity:
    value: float
    text: str
    unit: str | None = None  # unit code (`odos.llm.units`) when the text names a known unit

    def matches(self, values: set[float]) -> bool:
        candidates = {self.value, self.value / 100} if "%" in self.text or "rozent" in self.text or "ercent" in self.text else {self.value}
        return any(math.isclose(c, v, rel_tol=0.01, abs_tol=1e-6) for c in candidates for v in values)


def _language(language: str | None) -> str:
    return (language or "").split("-")[0].lower()


def _to_number(token: str, language: str) -> float | None:
    if re.fullmatch(_DIGITS, token):
        token = re.sub(r"[ \u00a0\u202f]", "", token)
        if language == "de":
            token = token.replace(".", "").replace(",", ".") if re.fullmatch(r"\d{1,3}(?:\.\d{3})+(?:,\d+)?", token) else token.replace(",", ".")
        else:
            token = token.replace(",", "")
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
    number = rf"{_DIGITS}" + (rf"|\b(?:{words})\b" if words else "")
    found: list[Quantity] = []
    taken: list[tuple[int, int]] = []

    def add(match: re.Match, value: float, unit: str | None = None) -> None:
        if any(s <= match.start() < e for s, e in taken):
            return
        if _CITED_NUMBER.search(text[max(0, match.start() - 60):match.start()]):
            return
        taken.append(match.span())
        found.append(Quantity(value, match.group(0).strip(), unit_code(unit)))

    fractions = FRACTIONS.get(lang, {})
    if fractions:
        names = "|".join(sorted(fractions, key=len, reverse=True))
        for m in re.finditer(rf"(?:({number})\s+)?\b({names})\b", text, re.IGNORECASE):
            count = _to_number(m.group(1), lang) if m.group(1) else 1
            if count is not None:
                add(m, count * fractions[m.group(2).lower()])
    for m in re.finditer(rf"({number})\s*({UNIT_WORDS})(?![\w²³])", text, re.IGNORECASE if lang else 0):
        value = _to_number(m.group(1), lang)
        if value is not None:
            add(m, value, m.group(2))
    for m in re.finditer(r"(?<![\w.,])(\d+[.,]\d+)(?![\w.,]*\d)", text):  # a bare decimal factor ("0,4 H")
        value = _to_number(m.group(1), lang)
        if value is not None and not _section_reference(text, m, lang, sections):
            add(m, value)
    return found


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

_TEXT_KEYS = ("description", "summary")


def _walk(node) -> Iterator[dict]:
    if isinstance(node, dict):
        yield node
        for value in node.values():
            yield from _walk(value)
    elif isinstance(node, list):
        for item in node:
            yield from _walk(item)


def _logic(rule: dict) -> dict:
    """The parts of a record a machine evaluates (no source, review, descriptions or summary)."""
    return {k: rule.get(k) for k in ("applicability", "requirements", "requirementExpression", "exceptions", "definition")}


def logic_values(rule: dict, language: str | None) -> tuple[set[float], set[str]]:
    """Numbers and ISO dates in the record's machine-readable logic; numbers inside `unresolved` text count too."""
    numbers: set[float] = set()
    iso: set[str] = set()

    def number(v) -> None:
        if isinstance(v, (int, float)) and not isinstance(v, bool):
            numbers.add(float(v))
        elif isinstance(v, str) and re.fullmatch(r"-?\d+(?:\.\d+)?", v):
            numbers.add(float(v))

    for node in _walk(_logic(rule)):
        value = node.get("value")
        for v in value if isinstance(value, list) else [value]:
            number(v)
        if node.get("kind") == "operation" and node.get("operator") == "divide":
            operands = node.get("operands") or []
            if len(operands) == 2 and isinstance(operands[1], dict) and operands[1].get("kind") == "literal":
                divisor = operands[1].get("value")
                if isinstance(divisor, (int, float)) and divisor:
                    numbers.add(1 / divisor)
        if isinstance(node.get("deadline"), str):
            iso.add(node["deadline"])
        if node.get("kind") == "unresolved":
            text = f"{node.get('text', '')} {node.get('reason', '')}"
            numbers |= {q.value for q in quantities(text, language)}
            iso |= {d for d, _ in dates(text, language)}
        for key in ("startEvent", "endEvent", "action"):
            if isinstance(node.get(key), str):
                iso |= {d for d, _ in dates(node[key], language)}
    return numbers, iso


def _texts(rule: dict) -> Iterator[str]:
    for node in _walk({k: v for k, v in rule.items() if k not in ("source", "review")}):
        for key in _TEXT_KEYS:
            if isinstance(node.get(key), str):
                yield node[key]


# ── source text ───────────────────────────────────────────────────────────────────────────────────────────────────────


def _nodes(structure: list[dict]) -> Iterator[dict]:
    for node in structure:
        yield node
        yield from _nodes(node.get("children", []))


INFORMATIVE_TYPES = {"note", "example", "figure", "footnote"}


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


@dataclass
class SourceText:
    """The text units of the extracted part of a Legal JSON: its sentences and the elements without sentences."""
    language: str | None
    elements: dict[str, dict]  # element ID -> node (only normative elements in scope with own text)
    sentences: dict[str, str]  # sentence ID -> text (marker removed)
    sentence_elements: dict[str, set[str]]  # sentence ID -> element IDs
    sentences_of: dict[str, list[str]]  # element ID -> sentence IDs on it
    categories: dict[str, str] = field(default_factory=dict)  # element ID -> `_categories`
    numbers: frozenset[str] = frozenset()  # the numbers of the document's structural units ("3.1", "A.2", "5")
    profile_words: str | None = None  # binding or recommending wording of the document type, for `is_normative`
    tables: dict[str, str] = field(default_factory=dict)  # table ID -> its rows as text (a coverage unit of its own)

    @classmethod
    def of(cls, document: dict, scope: list[str] | None = None) -> "SourceText":
        nodes = list(_nodes(document.get("structure", [])))
        categories = _categories(document.get("structure", []))
        numbers = frozenset(str(n["number"]) for n in nodes if n.get("number") not in (None, ""))
        if scope:
            inside: set[str] = set()
            by_id = {n["id"]: n for n in nodes}
            for element_id in scope:
                if element_id in by_id:
                    inside |= {n["id"] for n in _nodes([by_id[element_id]])}
            nodes = [n for n in nodes if n["id"] in inside]
        elements = {n["id"]: n for n in nodes if n.get("type") not in NON_NORMATIVE_TYPES
                    and isinstance(n.get("text"), str) and n["text"].strip()}
        tables = {n["id"]: "; ".join(" | ".join(str(c) for c in row) for row in n["rows"] if isinstance(row, list))
                  for n in nodes if n.get("type") == "table" and isinstance(n.get("rows"), list) and n["rows"]
                  and n["id"] not in elements}
        sentences, sentence_elements, sentences_of = {}, {}, {}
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
                parts.append(text[start:end])
            sentences[s["id"]] = " ".join(p.strip() for p in parts)
            sentence_elements[s["id"]] = {r["elementId"] for r in ranges}
            for r in ranges:
                sentences_of.setdefault(r["elementId"], []).append(s["id"])
        profile = profile_for(document)
        language = _language(document.get("language"))
        words = [w for w in (dict(profile.binding_words).get(language), dict(profile.recommendation_words).get(language)) if w]
        return cls(document.get("language"), elements, sentences, sentence_elements, sentences_of,
                   {e: categories.get(e, "provision") for e in [*elements, *tables]}, numbers, "|".join(words) or None, tables)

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

    def units_cited(self, rule: dict, roles: tuple[str, ...] = ("primary",)) -> set[str]:
        """Sentence IDs (or, for elements without sentences, element IDs) that the record cites with one of `roles`.
        An element cited without a sentence ID stands for all of its sentences."""
        out: set[str] = set()
        source = rule.get("source")
        elements = source.get("elements") if isinstance(source, dict) else None
        for e in elements if isinstance(elements, list) else []:
            if not isinstance(e, dict) or e.get("role", "primary") not in roles:
                continue
            element_id, sentence_id = e.get("elementId"), e.get("sentenceId")
            if not isinstance(element_id, str) or not isinstance(sentence_id, (str, type(None))):
                continue
            if sentence_id in self.sentences:
                out.add(sentence_id)
            elif element_id in self.sentences_of:
                out |= set(self.sentences_of[element_id])
            elif element_id in self.elements or element_id in self.tables:
                out.add(element_id)
        return out

    def text_of(self, unit: str) -> str:
        """The running text of a sentence or element; a table has none (its cells are checked row by row in
        `check_values`), see `display_text`."""
        return self.sentences.get(unit) or self.elements.get(unit, {}).get("text", "")

    def display_text(self, unit: str) -> str:
        return self.text_of(unit) or self.tables.get(unit, "")


def check_quantities(rules: list[dict], source: SourceText) -> dict[str, list[str]]:
    """{rule id: flags} for quantities and dates of the cited text (or of the record's own descriptions and summary)
    that are not in the machine-readable logic."""
    language = source.language
    logic = {r["id"]: logic_values(r, language) for r in rules}
    measured = {r["id"]: [(v, u) for v, u, _ in _logic_quantities(r)] for r in rules}

    def converted(q: Quantity, pairs) -> bool:
        return bool(q.unit) and any(same_quantity(q.value, q.unit, v, u) for v, u in pairs)

    citing: dict[str, list[str]] = {}
    for rule in rules:
        for unit in source.units_cited(rule):
            citing.setdefault(unit, []).append(rule["id"])
    flags: dict[str, list[str]] = {}
    for unit, rule_ids in citing.items():
        numbers = set().union(*(logic[rid][0] for rid in rule_ids))
        iso = set().union(*(logic[rid][1] for rid in rule_ids))
        pairs = [pair for rid in rule_ids for pair in measured[rid]]
        text = source.text_of(unit)
        missing = [q.text for q in stated_quantities(text, language, source) if not q.matches(numbers) and not converted(q, pairs)]
        missing_dates = [t for d, t in dates(text, language) if d not in iso]
        if missing or missing_dates:
            stated = ", ".join(repr(m) for m in [*missing, *missing_dates])
            note = (f"the source text of {unit!r} states {stated}, which no condition, requirement, duration or deadline "
                    "of the records citing it contains; a threshold only in a description cannot be checked.")
            for rid in rule_ids:
                flags.setdefault(rid, []).append(note)
    for rule in rules:
        numbers, iso = logic[rule["id"]]
        reported = " ".join(flags.get(rule["id"], []))
        missing = []
        for text in _texts(rule):
            missing += [q.text for q in stated_quantities(text, language, source) if not q.matches(numbers) and repr(q.text) not in reported
                        and not converted(q, measured[rule["id"]])]
            missing += [t for d, t in dates(text, language) if d not in iso and repr(t) not in reported]
        missing = list(dict.fromkeys(missing))
        if missing:
            flags.setdefault(rule["id"], []).append(
                f"the summary or a description states {', '.join(repr(m) for m in missing)}, which the record's "
                "conditions and requirements do not contain; express it as a predicate or requirement.")
    return flags


_WORDS = re.compile(r"\w+", re.UNICODE)
MIN_QUOTED_CHARS = 25  # a shorter sentence is too generic to prove that an exception quotes it
QUOTE_RATIO = 0.9  # how much of a sentence an exception's description must reproduce


def _normalized(text: str) -> str:
    """Words only, lower-case: no sentence number, punctuation or spacing differences."""
    return " ".join(_WORDS.findall(text.casefold()))


def _quotes(description: str, sentence: str) -> bool:
    """The description reproduces the sentence (or the sentence contains the whole description), after normalizing."""
    d, t = _normalized(description), _normalized(sentence)
    if len(t) < MIN_QUOTED_CHARS or len(d) < MIN_QUOTED_CHARS:
        return False
    if t in d:
        return True
    return d in t and len(d) >= QUOTE_RATIO * len(t)


def text_matched_sentences(rules: list[dict], source: SourceText, cited: set[str]) -> list[dict]:
    """Uncited sentences whose text is quoted by the `description` of an exception of an accepted record. Not verified
    provenance: only a normalized text comparison."""
    found: dict[str, list[dict]] = {}
    for rule in rules:
        exceptions = rule.get("exceptions")
        for index, exception in enumerate(exceptions if isinstance(exceptions, list) else []):
            description = exception.get("description") if isinstance(exception, dict) else None
            if not isinstance(description, str):
                continue
            for sentence_id, text in source.sentences.items():
                if sentence_id not in cited and _quotes(description, text):
                    found.setdefault(sentence_id, []).append({"ruleId": rule.get("id"), "exception": index})
    return [{"id": sentence_id, "matchedBy": found[sentence_id], "verified": False} for sentence_id in source.sentences if sentence_id in found]


def coverage(rules: list[dict], source: SourceText, rejected: list[dict] | None = None) -> dict:
    """Which sentences and elements of the extracted text no accepted record cites as `primary`. `coveredByExceptionText`
    lists, separately and unverified, the uncited sentences that an exception's description quotes."""
    cited = set().union(*(source.units_cited(r) for r in rules)) if rules else set()
    cited_elements = {e.get("elementId") for r in rules for e in r.get("source", {}).get("elements", [])
                      if isinstance(e, dict) and e.get("role", "primary") == "primary"}
    in_rejected: set[str] = set()
    for candidate in rejected or []:
        if isinstance(candidate, dict) and isinstance(candidate.get("source"), dict):
            in_rejected |= source.units_cited(candidate)
            elements = candidate["source"].get("elements")
            in_rejected |= {e["elementId"] for e in elements if isinstance(e, dict) and isinstance(e.get("elementId"), str)} \
                if isinstance(elements, list) else set()
    units = [*source.sentences, *(e for e in source.elements if e not in source.sentences_of), *source.tables]
    uncited_units = [u for u in units if u not in cited]
    uncited_elements = [e for e in source.elements if e not in cited_elements]

    def entry(unit: str) -> dict:
        text = source.display_text(unit)
        return {"id": unit, "text": text[:160] + ("…" if len(text) > 160 else ""), "category": source.category_of(unit)}

    by_category: dict[str, dict[str, int]] = {}
    for unit in units:
        counts = by_category.setdefault(source.category_of(unit), {"units": 0, "cited": 0})
        counts["units"] += 1
        counts["cited"] += unit in cited
    return {
        "sentences": len(units), "sentencesCited": len(units) - len(uncited_units),
        "uncitedSentences": [entry(u) for u in uncited_units],
        "elements": len(source.elements), "elementsCited": len(source.elements) - len(uncited_elements),
        "uncitedElements": [entry(e) for e in uncited_elements],
        "citedOnlyByRejected": sorted(u for u in [*uncited_units, *uncited_elements] if u in in_rejected),
        "coveredByExceptionText": text_matched_sentences(rules, source, cited),
        "byCategory": by_category,
        # the uncited text most likely to hold a missing rule: definitions, tables, formulae and provision text worded
        # as a requirement, permission, recommendation or scope; informative text (notes, examples, figures) never
        "uncitedNormative": [entry(u) for u in uncited_units if _possibly_normative(source, u)],
    }


def _possibly_normative(source: SourceText, unit: str) -> bool:
    kind = source.category_of(unit)
    return kind in ("definition", "table", "formula") or (kind == "provision" and source.is_normative(unit))


# ── values of the logic against the cited source ──────────────────────────────────────────────────────────────────────

_CELL_NUMBER = re.compile(rf"(?<![\w.,])({_DIGITS})(?![\w.,]*\d)")
_HEADER_UNIT = re.compile(r"(?:\[|\(|\bin\s+)\s*([^\s\[\]()]+)\s*[\])]?")


def _logic_quantities(rule: dict) -> list[tuple[float, str, set[str]]]:
    """(value, unit, keys) of every quantity with a unit in the record's logic: requirement values, condition thresholds
    and formula constants (not a formula's result, which is calculated). `keys` are the string and integer values the
    record's conditions select (`usage_class == "T2"`), against which a table row is matched; an exception's values are
    selected by the record's conditions and its own."""
    found: list[tuple[float, str, set[str]]] = []
    applicability = rule.get("applicability") if isinstance(rule.get("applicability"), dict) else {}

    def keys(*conditions) -> set[str]:
        out = set()
        for node in _walk(list(conditions)):
            if node.get("kind") == "comparison" and node.get("operator") in ("==", "in") \
                    and node.get("valueType") in ("string", "integer", "string_array", "integer_array"):
                values = node["value"] if isinstance(node.get("value"), list) else [node.get("value")]
                out |= {str(v).strip().casefold() for v in values}
        return out

    def collect(part, selected: set[str]) -> None:
        for node in _walk(part):
            unit = node.get("unit")
            if not isinstance(unit, str) or unit == "1" or node.get("kind") not in ("numeric", "comparison", "literal"):
                continue
            values = node["value"] if isinstance(node.get("value"), list) else [node.get("value")]
            for value in values:
                if isinstance(value, (int, float)) and not isinstance(value, bool):
                    found.append((float(value), unit, selected))

    main = keys(applicability.get("conditions"))
    collect([applicability.get("conditions"), applicability.get("scopeExclusions"), rule.get("requirements"),
             rule.get("requirementExpression"), (rule.get("definition") or {}).get("meaning")], main)
    for exception in rule.get("exceptions", []) if isinstance(rule.get("exceptions"), list) else []:
        if isinstance(exception, dict):
            collect([exception.get("condition"), exception.get("requirements")], main | keys(exception.get("condition")))
    return found


@dataclass(frozen=True)
class _Evidence:
    value: float
    unit: str | None
    table: str | None = None
    row: int | None = None


def _table_evidence(node: dict, language: str) -> list[_Evidence]:
    """The numbers in a table's cells, in the unit written in the cell or in the column heading (first row)."""
    rows = node.get("rows") if isinstance(node.get("rows"), list) else []
    header = rows[0] if rows and isinstance(rows[0], list) else []
    column_units = [unit_code(m.group(1)) if (m := _HEADER_UNIT.search(str(cell))) else None for cell in header]
    found = []
    for r, row in enumerate(rows[1:], start=1):
        for c, cell in enumerate(row if isinstance(row, list) else []):
            text = str(cell)
            stated = {q.text: q for q in quantities(text, language)}
            for m in _CELL_NUMBER.finditer(text):
                value = _to_number(m.group(1), language)
                if value is None:
                    continue
                own = next((q.unit for t, q in stated.items() if t.startswith(m.group(1))), None)
                found.append(_Evidence(value, own or (column_units[c] if c < len(column_units) else None), node["id"], r))
    return found


class _Index:
    """The quantities each element of the document states, its own text and that of its descendants included."""

    def __init__(self, document: dict):
        self.language = _language(document.get("language"))
        self.nodes = {n["id"]: n for n in _nodes(document.get("structure", []))}
        self._cache: dict[str, list[_Evidence]] = {}

    def of(self, element_id: str) -> list[_Evidence]:
        if element_id not in self._cache:
            found: list[_Evidence] = []
            for node in _nodes([self.nodes[element_id]]) if element_id in self.nodes else []:
                if isinstance(node.get("text"), str):
                    found += [_Evidence(q.value, q.unit) for q in quantities(node["text"], self.language)]
                if node.get("rows"):
                    found += _table_evidence(node, self.language)
            self._cache[element_id] = found
        return self._cache[element_id]

    def key_rows(self, table_id: str, wanted: set[str]) -> set[int]:
        """The rows with a cell equal to one of `wanted`."""
        rows = self.nodes.get(table_id, {}).get("rows") or []
        return {r for r, row in enumerate(rows) if isinstance(row, list) and {str(c).strip().casefold() for c in row} & wanted}

    def row_key(self, table_id: str, row: int) -> str:
        rows = self.nodes.get(table_id, {}).get("rows") or []
        return str(rows[row][0]).strip() if row < len(rows) and rows[row] else str(row)


def check_values(rules: list[dict], document: dict) -> dict[str, list[str]]:
    """{rule id: flags} for quantities of a record's logic that its cited elements do not state, or that a cited table
    states only in rows other than the one the record's condition selects."""
    index = _Index(document)
    flags: dict[str, list[str]] = {}
    for rule in rules:
        source = rule.get("source") if isinstance(rule.get("source"), dict) else {}
        cited = list(dict.fromkeys(e["elementId"] for e in source.get("elements", [])
                                   if isinstance(e, dict) and e.get("elementId") in index.nodes))
        if not cited:
            continue
        evidence = [e for element in cited for e in index.of(element)]
        notes: list[str] = []
        for value, unit, selected in _logic_quantities(rule):
            matches = [e for e in evidence if same_quantity(value, unit, e.value, e.unit)]
            if not matches:
                notes.append(f"{value:g} {unit} is not stated in the cited source ({', '.join(cited)}); if it is "
                             "calculated or taken from another element, cite that element, otherwise check the value.")
                continue
            if any(m.table is None for m in matches) or not selected:
                continue
            for table in dict.fromkeys(m.table for m in matches):
                wanted = index.key_rows(table, selected)
                found_in = {m.row for m in matches if m.table == table}
                if wanted and not found_in & wanted:  # no cell names the condition's value: the row is not guessed
                    rows = ", ".join(repr(index.row_key(table, r)) for r in sorted(found_in))
                    notes.append(f"{value:g} {unit} stands in table {table!r} only in row {rows}, not in the row "
                                 f"the record's condition selects ({', '.join(sorted(selected))}); check the row.")
        if notes:
            flags[rule["id"]] = list(dict.fromkeys(notes))
    return flags


# ── modality against the wording ──────────────────────────────────────────────────────────────────────────────────────

BINDING_TYPES = {"obligation", "prohibition", "conditional_requirement", "procedural_requirement"}


def check_modality(rules: list[dict], source: SourceText, document: dict) -> dict[str, list[str]]:
    """{rule id: flags} where `classification.type` contradicts the recommendation wording of the document type."""
    profile = profile_for(document)
    language = _language(source.language)
    recommend = dict(profile.recommendation_words).get(language)
    binding = dict(profile.binding_words).get(language)
    flags: dict[str, list[str]] = {}
    for rule in rules:
        kind = rule.get("classification", {}).get("type")
        if kind == "recommendation" and not recommend:
            flags.setdefault(rule["id"], []).append(
                "a recommendation, but this document type states none: its 'soll'/'should' is binding or not a rule "
                "(German legislation, EU recitals); check the type.")
            continue
        if not recommend or kind not in BINDING_TYPES | {"recommendation"}:
            continue
        texts = [t for t in (source.text_of(u) for u in source.units_cited(rule)) if t]
        if not texts:
            continue
        recommends = [bool(re.search(recommend, t, re.IGNORECASE)) for t in texts]
        binds = any(binding and re.search(binding, t, re.IGNORECASE) for t in texts)
        if kind in BINDING_TYPES and all(recommends) and not binds:
            flags.setdefault(rule["id"], []).append(
                f"the cited wording is a recommendation, but the type is {kind!r}; a recommendation is not mandatory and "
                "not meeting it is no non-compliance.")
        elif kind == "recommendation" and binds and not any(recommends):
            flags.setdefault(rule["id"], []).append("the cited wording is binding, but the type is 'recommendation'.")
    return flags


def check_scope(rules: list[dict], document: dict) -> dict[str, list[str]]:
    """{rule id: flags} for a duty or prohibition whose primary sources all lie in a scope provision (`SCOPE_TITLE`): a
    statement of where the document or a part applies binds nobody, and an exclusion from it forbids nothing."""
    scope: set[str] = set()
    for node in _nodes(document.get("structure", [])):
        if SCOPE_TITLE.search(node.get("title") or ""):
            scope |= {n["id"] for n in _nodes([node])}
    flags: dict[str, list[str]] = {}
    for rule in rules if scope else []:
        kind = rule.get("classification", {}).get("type")
        primary = {e.get("elementId") for e in rule.get("source", {}).get("elements", [])
                   if isinstance(e, dict) and e.get("role", "primary") == "primary"}
        if kind in BINDING_TYPES and primary and primary <= scope:
            flags.setdefault(rule["id"], []).append(
                f"a {kind!r} from a scope provision: a scope states where the document or a part applies, and an "
                "exclusion from it is no prohibition. State it as a `definition` of the scope with `applicability` "
                "(`conditions`, `scopeExclusions`), unless the text really imposes a duty.")
    return flags


def check_sources(rules: list[dict], source: SourceText, document: dict) -> dict[str, list[str]]:
    """All checks of the records against the document: quantities of the cited text (`source`: the extracted part),
    values against the cited elements, modality and scope (`document`: the whole Legal JSON, so a cited context element
    counts)."""
    flags: dict[str, list[str]] = {}
    for found in (check_quantities(rules, source), check_values(rules, document), check_modality(rules, source, document),
                  check_scope(rules, document)):
        for rule_id, notes in found.items():
            flags.setdefault(rule_id, []).extend(notes)
    return flags
