"""Internal cross-references of a technical standard: "siehe 4.2", "nach Abschnitt 5", "Table 3", "Anhang B", "Formel (2)".

A reference is recognised only where the wording says what it names: a unit word ("Abschnitt", "Clause", "Tabelle",
"Figure", "Anhang", "Gleichung", ...) before the number, or a referring word ("siehe", "see", "vgl.", "cf.") before a clause
number. "nach", "gemäß", "according to" and the like count only before a dotted number ("nach 4.2"), because before a single
number they usually introduce a quantity; so do the wordings of an exception ("abweichend von 4.2", "notwithstanding 4.2") and
a noun for document content before it ("die Alternativen aus 4.2", "the requirements of 4.2"). A verb alone ("gilt 4.2.1",
"4.2.1 applies") counts only before or after a number that cannot be a decimal value ("4.2.1", "A.3"). A number followed by a
unit is a value, not a reference; a number that follows or is followed by the identifier of another document ("DIN 9900001,
Abschnitt 4", "nach 5.1 der ISO 9900002") points into that document and is left out.

A reference is resolved to an element only when exactly one element of the document carries that kind and number (in a
bilingual edition: one in the source's own language edition). Otherwise it stays unresolved or ambiguous and is reported;
no target is guessed. The printed wording is kept verbatim with its character offsets in the source element.

A range ("4.2 bis 4.5", "Tables 2 to 4", "Anhang A bis C") links both ends and every element of the document numbered between
them at the same level and under the same parent number; the elements in between are referenced by the whole range wording.
Numbering missing from the document is not invented, and a range whose ends do not share a level is not expanded (reported).
"""

from __future__ import annotations

import re
from typing import NamedTuple

from odos.document_model import CrossReference, DocumentModel, Element, ElementType as T, ParserWarning
from odos.parsing.profiles.technical_standard.expressions import is_quantity_rest, starts_with_unit

_NUM = r"(?:[A-Z]{1,2}(?:\.\d+)+|\d+(?:\.\d+)*)"  # "4", "4.2.1", "A.3"
_CAPTION_NUM = r"(?:[A-Z]{1,2}\.)?\d+(?:[.\-]\d+)*[a-z]?"  # "1", "B.2", "3a"
_JOIN = r"\s*(?:,|;|und|and|oder|or|bis|to|sowie|as\s+well\s+as|[–—-])\s*"
_RANGE_JOIN_RX = re.compile(r"\s*(?:bis|to|[–—-])\s*")

# (kind, word before the number, number pattern); German and English, singular and plural
_WORDED = (
    ("clause", r"(?:Unterabschnitt(?:e|en)?|Abschnitt(?:e|en)?|Subclauses?|Clauses?|Sections?)", _NUM),
    ("annex", r"(?:Anh(?:ang|änge|ängen)|Annex(?:es|e)?)", r"[A-Z]{1,2}(?:\.\d+)*"),
    ("table", r"(?:Tabellen?|Tables?|Tab\.)", _CAPTION_NUM),
    ("figure", r"(?:Bild(?:er|ern)?|Abbildung(?:en)?|Figures?|Fig\.)", _CAPTION_NUM),
    ("formula", r"(?:Formel(?:n)?|Gleichung(?:en)?|Equations?|Formula(?:e|s)?|Eq\.)", rf"\(\s*{_CAPTION_NUM}\s*\)|{_CAPTION_NUM}"),
)
_STRONG_CUE = r"(?:siehe(?:\s+auch)?|s\.|vgl\.|see(?:\s+also)?|cf\.)"
_WEAK_CUE = r"(?:nach|gemäß|entsprechend|laut|according\s+to|in\s+accordance\s+with|(?:as\s+)?(?:specified|given|described|defined|stated)\s+in)"
_EXCEPTION_CUE = (r"(?:abweichend\s+von|in\s+Abweichung\s+von|ungeachtet|unbeschadet|notwithstanding|by\s+way\s+of\s+(?:derogation\s+from|exception\s+to)"
                  r"|as\s+an\s+exception\s+to|in\s+deviation\s+from|without\s+prejudice\s+to)")  # fmt: skip
# a noun for document content ("die Alternativen aus", "unter den Anwendungsbedingungen aus", "the requirements of"); nouns for
# quantities (values, limits, dimensions) are left out, they introduce numbers that are no references
_NOUN_CUE = (r"(?:[^\W\d_]*(?:alternativen?|anforderung(?:en)?|bedingung(?:en)?|festlegung(?:en)?|regelung(?:en)?|vorgaben?|kriteri(?:um|en))\s+(?:aus|in)"
             r"|(?:the|these|those)\s+(?:[a-z]+\s+)?(?:alternatives|requirements|conditions|provisions|criteria|options)\s+(?:in|of|from))")  # fmt: skip
_DOTTED = r"(?:[A-Z]{1,2}(?:\.\d+)+|\d+(?:\.\d+)+)"
_DEEP = r"(?:[A-Z]{1,2}(?:\.\d+)+|\d+(?:\.\d+){2,})"  # no decimal value looks like this

_PATTERNS = [
    (kind, re.compile(rf"(?<![\w.])(?P<lead>{word})\s+(?P<nums>(?:{num})(?:{_JOIN}(?:{num}))*)(?![\w])"), num)
    for kind, word, num in _WORDED
] + [
    ("clause", re.compile(rf"(?<![\w.])(?P<lead>{_STRONG_CUE})\s+(?P<nums>{_NUM}(?:{_JOIN}{_NUM})*)(?![\w]|\.\d)", re.I), _NUM),
    ("clause", re.compile(rf"(?<![\w.])(?P<lead>{_WEAK_CUE}|{_EXCEPTION_CUE}|{_NOUN_CUE})\s+(?P<nums>{_DOTTED}(?:{_JOIN}{_DOTTED})*)(?![\w]|\.\d)", re.I), _DOTTED),
    # "es gilt 4.2.1", "bleibt 4.2.1 anzuwenden", "In this case 4.2.1 applies"
    ("clause", re.compile(rf"(?<![\w.])(?P<lead>gilt|gelten)\s+(?P<nums>{_DEEP}(?:{_JOIN}{_DEEP})*)(?![\w]|\.\d)", re.I), _DEEP),
    ("clause", re.compile(rf"(?<![\w.])(?P<lead>bleibt|bleiben|ist|sind)\s+(?P<nums>{_DEEP}(?:{_JOIN}{_DEEP})*)"
                          r"(?=\s+(?:weiterhin\s+)?(?:anzuwenden|anwendbar|unberührt)\b)", re.I), _DEEP),
    ("clause", re.compile(rf"(?:^|(?<=[.;:]\s)|(?<=case\s)|(?<=case,\s)|(?<=cases,\s)|(?<=therwise,\s))(?P<nums>{_DEEP}(?:{_JOIN}{_DEEP})*)"
                          r"(?=\s+(?:(?:still|also|shall)\s+)?(?:appl(?:y|ies)|remains?\s+applicable)\b)"), _DEEP),
]
# the identifier of another document just before the reference: "DIN EN 9900001:2091-03, " / "ISO 9900002, "
_EXTERNAL_BEFORE_RX = re.compile(r"(?:\b(?:DIN|EN|ISO|IEC|VDE|ETSI|CEN|CENELEC|IEEE|VDI|UNI)\b(?:[ /][A-Z]+)*\s+[\d][\d\- ]*(?::\d{4}(?:-\d{2})?)?"
                                 r"(?:\s*\([^)]{0,30}\))?\s*[,:]?\s*(?:(?:in|im|der|des|of|the)\s+)?)$")
# or just after it: "5.1 der DIN EN 9900001", "Clause 4 of ISO 9900002"
_EXTERNAL_AFTER_RX = re.compile(r"\s*(?:in\s+der|of\s+the|in\s+the|der|des|von|in|of)\s+(?:Norm\s+)?(?:E\s+)?"
                                r"(?:DIN|EN|ISO|IEC|VDE|ETSI|CEN|CENELEC|IEEE|VDI|UNI)\b(?:[ /-][A-Z]+)*[ -]+\d")  # fmt: skip
# Synthetic ODOS documents are external too. Keep existing DIN/EN/ISO guards unchanged.
_ODOS_ID = r"ODOS-TEST-[A-Z][A-Z0-9]*(?:-[A-Z0-9]+)*-\d+(?::\d{4}-\d{2})?(?![\w:-])"
_ODOS_BEFORE_RX = re.compile(rf"\b{_ODOS_ID}\s*[,:]?\s*(?:(?:in|im|der|des|of|the)\s+)?$")
_ODOS_AFTER_RX = re.compile(rf"\s*(?:in\s+der|of\s+the|in\s+the|der|des|von|in|of)\s+(?:Norm\s+)?\b{_ODOS_ID}")
_DATE_RX = re.compile(r"\d{1,2}\.\d{1,2}\.(?:1[5-9]|2\d)\d{2}")
SOURCE_TYPES = (T.TEXT, T.CLAUSE, T.DEFINITION, T.LIST_ITEM, T.DASH_ITEM, T.NOTE, T.EXAMPLE, T.FOOTNOTE, T.BIBLIOGRAPHIC_ENTRY)
TARGET_TYPES = {"clause": (T.CLAUSE, T.DEFINITION), "annex": (T.STANDARD_ANNEX,), "table": (T.TABLE,), "figure": (T.FIGURE,),
                "formula": (T.FORMULA,)}  # fmt: skip
UNRESOLVED, AMBIGUOUS = "UNRESOLVED_INTERNAL_REFERENCE", "AMBIGUOUS_INTERNAL_REFERENCE"
RANGE_NOT_EXPANDED = "INTERNAL_REFERENCE_RANGE_NOT_EXPANDED"


class Found(NamedTuple):
    start: int
    end: int
    kind: str
    number: str
    range: tuple[str, str] | None = None  # the two ends, when this number is one end of a range
    range_span: tuple[int, int] | None = None  # [start, end) of the whole range wording


def _text_of(el: Element) -> str:
    """The element's own text: a heading's title is no running text."""
    return "" if el.title is not None and el.content_text == el.title else el.content_text or ""


def find_references(text: str) -> list[Found]:
    """Every internal reference in `text`; the first number of a list carries its leading word."""
    found: list[Found] = []
    taken: list[tuple[int, int]] = []
    for kind, rx, num in _PATTERNS:
        for m in rx.finditer(text):
            if any(a < m.end() and m.start() < b for a, b in taken):
                continue  # a worded reference already covers it ("siehe Abschnitt 4")
            rest = text[m.end() :]
            # A single explicitly cited letter belongs to the target, not just its clause.
            suffix = (re.match(r"\s+([a-z])\)", rest)
                      if kind == "clause" and re.fullmatch(_NUM, m.group("nums")) else None)
            if suffix:
                rest = rest[suffix.end():]
            if (_EXTERNAL_BEFORE_RX.search(text[max(0, m.start() - 60) : m.start()])
                    or _EXTERNAL_AFTER_RX.match(rest)
                    or _ODOS_BEFORE_RX.search(text[max(0, m.start() - 100) : m.start()])
                    or _ODOS_AFTER_RX.match(rest)):
                continue
            if kind == "clause" and (is_quantity_rest(rest) or (num is _DOTTED and starts_with_unit(rest))):
                continue  # "nach 2.5 mm": a value; without a unit word before it, any unit after the number says so
            nums, base, listed = m.group("nums"), m.start("nums"), []
            for n in re.finditer(num, nums):
                value = re.sub(r"[()\s]", "", n.group())
                if kind == "clause" and (re.fullmatch(r"(?:1[5-9]|2\d)\d{2}", value) or _DATE_RX.fullmatch(value)):
                    continue  # a year or a date
                start = m.start() if not listed else base + n.start()
                if listed and _RANGE_JOIN_RX.fullmatch(nums[listed[-1].end - base : n.start()]):
                    ends, span = (listed[-1].number, value), (listed[-1].start, base + n.end())
                    listed[-1] = listed[-1]._replace(range=ends, range_span=span)
                    listed.append(Found(start, base + n.end(), kind, value, ends, span))
                elif suffix:
                    listed.append(Found(start, m.end() + suffix.end(), kind, f"{value} {suffix.group(1)})"))
                else:
                    listed.append(Found(start, base + n.end(), kind, value))
            found += listed
            taken.append((m.start(), m.end() + (suffix.end() if suffix else 0)))
    return sorted(found)


def _between(first: str, last: str, number: str) -> bool | None:
    """Whether `number` lies strictly inside the range first..last; None when the range cannot be expanded (its ends are not
    numbered at the same level under the same parent, or the last end does not follow the first)."""
    a, b, n = first.split("."), last.split("."), number.split(".")
    if len(a) != len(b) or a[:-1] != b[:-1]:
        return None
    if a[-1].isdigit() and b[-1].isdigit():
        lo, hi = int(a[-1]), int(b[-1])
        inside = len(n) == len(a) and n[:-1] == a[:-1] and n[-1].isdigit() and lo < int(n[-1]) < hi
    elif re.fullmatch(r"[A-Z]", a[-1]) and re.fullmatch(r"[A-Z]", b[-1]):
        lo, hi = ord(a[-1]), ord(b[-1])
        inside = len(n) == len(a) and n[:-1] == a[:-1] and bool(re.fullmatch(r"[A-Z]", n[-1])) and lo < ord(n[-1]) < hi
    else:
        return None
    return inside if lo < hi else None


def _edition(el: Element) -> str | None:
    return next((f for f in el.hygiene_flags if f.startswith("parallel_edition:")), None)


def resolve_references(model: DocumentModel) -> None:
    """Fill `model.cross_references` and report what cannot be resolved."""
    targets: dict[tuple[str, str], list[Element]] = {}
    for e in model.elements:
        if e.region in ("toc", "furniture") or not e.number:
            continue
        for kind, types in TARGET_TYPES.items():
            if e.type in types:
                targets.setdefault((kind, e.number), []).append(e)
    # Letter items are indexed only under their immediate numbered clause.
    # Missing/ambiguous letters stay unresolved/ambiguous; never fall back to the clause.
    index = {e.id: e for e in model.elements}
    for e in model.elements:
        if e.type != T.LIST_ITEM or e.region in ("toc", "furniture"):
            continue
        parent = index.get(e.parent_id or "")
        if (parent is not None and parent.type == T.CLAUSE and parent.number
                and re.fullmatch(r"[a-z]\)", e.marker or "")):
            targets.setdefault(("clause", f"{parent.number} {e.marker}"), []).append(e)
    model.cross_references = []
    for el in model.elements:
        if el.type not in SOURCE_TYPES or el.region in ("toc", "furniture"):
            continue
        text = _text_of(el)
        for ref in find_references(text):
            kind = "clause" if ref.kind == "annex" and "." in ref.number else ref.kind  # "Anhang A.2" names a clause of the annex
            _add(model, el, text, ref.start, ref.end, kind, ref.number, targets, ref.range)
            if not ref.range or ref.number != ref.range[1]:
                continue
            inner = [n for (k, n) in targets if k == kind and _between(*ref.range, n)]
            if _between(*ref.range, ref.range[0]) is None:
                _warn(model, el, RANGE_NOT_EXPANDED, "info", f"the range {text[slice(*ref.range_span)]!r} has ends at different levels or "
                      "in the wrong order; only its ends are linked")  # fmt: skip
            for n in sorted(inner, key=_order):
                _add(model, el, text, *ref.range_span, kind, n, targets, ref.range)


def _order(number: str) -> list:
    return [int(p) if p.isdigit() else p for p in number.split(".")]


def _add(model, el, text, start, end, kind, number, targets, ends) -> None:
    cands = [c for c in targets.get((kind, number), []) if c.id != el.id]
    if len(cands) > 1 and _edition(el):
        cands = [c for c in cands if _edition(c) == _edition(el)] or cands
    wording = text[start:end]
    if len(cands) == 1:
        status, target, why = "resolved", cands[0], f"the one {kind} {number} of the document"
    elif cands:
        status, target, why = "ambiguous", None, f"{len(cands)} elements are {kind} {number}"
    else:
        status, target, why = "unresolved", None, f"the document has no {kind} {number}"
    model.cross_references.append(CrossReference(
        id=f"xref/{len(model.cross_references) + 1}", source_element_id=el.id, start=start, end=end, text=wording, kind=kind,
        number=number, target_id=target.id if target else None, target_type=target.type.value if target else None,
        candidate_ids=[c.id for c in cands] if status == "ambiguous" else [], status=status, evidence=why,
        range=list(ends) if ends else []))  # fmt: skip
    if status != "resolved":
        code, severity = (UNRESOLVED, "warning") if status == "unresolved" else (AMBIGUOUS, "info")
        _warn(model, el, code, severity, f"the reference {wording!r} names {kind} {number}; {why}, so it is not linked")


def _warn(model, el, code, severity, what) -> None:
    model.warnings.append(ParserWarning(code=code, severity=severity, category="needs_review", element_id=el.id,
                                        source_ref=el.source_refs[0] if el.source_refs else None,
                                        message=f"Page {el.pages[0] if el.pages else '?'}: {what}."))  # fmt: skip
