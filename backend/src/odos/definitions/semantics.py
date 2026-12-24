"""Branch assembly: the typed components a definition statement owns besides its principal meaning.

After its defining clause, a statement may go on with clauses and sentences that change what the term covers:

- supplementary: "Als T gilt auch …", "als ortsfest gelten auch …", "… sind T gleichgestellt", "… also count as T",
  "T sind auch …", "X gelten als T", "X are deemed to be T"; in a clause of the statement also "… auch dann, wenn …";
- complementary: "Andernfalls …", "im Übrigen sind sie …", "Otherwise …";
- condition: "Ein T ist erst dann …, wenn …", "A T is … only if …";
- inclusion: "Hierzu zählen …", "Zu diesen gehören …", "T umfasst insbesondere …", "… sind eingeschlossen";
- exclusion: "… gehört nicht dazu", "… sind keine T", "… gelten nicht als T", "… are excluded".

A sentence may also refer back to the statement as a whole: "Dies gilt nicht für …" and "… bleiben außer Betracht"
(exclusion), "Ausgenommen sind …" (exception), "Dies gilt nur, wenn …" and "Voraussetzung ist, dass …" (condition), "Dies
gilt auch für …" (inclusion).

Inside any clause a cue opens an exception ("ausgenommen", "unless"), a condition ("soweit") or an inclusion
("insbesondere", "including"); a negated one ("insbesondere nicht, wer …") is an exclusion. A cue inside the span of
an earlier one belongs to it ("ausgenommen A einschließlich B"); one after a comma starts a component of its own; one
set off by commas after a conjunction ("sowie, soweit anwendbar, der Umwelt") qualifies that conjunct only, not the
definition. A lead clause that hands over to list items ("T umfasst insbesondere:", "T sind auch 1. … 2. …") gives
its role to each item. `role` types a clause, `components` lists a definition's components with their verbatim source
spans. A sentence right after a definition continues its statement when `role` types it: the roles need the term, an
anaphor ("dazu", "dies") or a polar predicate.
"""

from __future__ import annotations

import re
from typing import TYPE_CHECKING

from odos.definitions import model
from odos.definitions.patterns import NEGATION_WORD
from odos.definitions.text import SENTENCE_NUMBER, clauses, sentences, stem, trimmed

if TYPE_CHECKING:
    from odos.definitions.structure import Document, Part

LEAD = r"^(?:\d{1,2}\s+)?"
COMPLEMENTARY = re.compile(LEAD + r"(?:Andernfalls|Ansonsten|Sonst|[Ii]m\s+Übrigen|Otherwise|In\s+all(?:en)?\s+(?:anderen\s+Fällen|other\s+cases))\b")
SUPPLEMENTARY = re.compile(LEAD + r"(?:[Aa]ls\s+[^,;]{1,80}?\s+(?:gilt|gelten)\s+(?:\w+\s+){0,2}?(?:auch|ferner|ebenfalls)\b|.+\bgleichgestellt\b|"
                           r".+\b(?:also|likewise)\s+(?:counts?|qualif(?:y|ies))\s+as\b|.+\b(?:is|are)\s+also\s+(?:considered|deemed|regarded)\b)", re.S)
COUNT_VERB = r"(?:zählen|zählt|gehören|gehört|fallen|fällt)"
ANAPHOR = r"(?:dazu|hierzu|darunter|hierunter)"
EXCLUSION = re.compile(LEAD + rf"(?:.+\b{COUNT_VERB}\s+(?:\w+\s+){{0,2}}?nicht\s+{ANAPHOR}\b|(?:[Hh]ierzu|[Dd]azu|[Hh]ierunter|[Dd]arunter)\s+{COUNT_VERB}\s+(?:\w+\s+)?nicht\b|"
                       r".+\b(?:sind|ist|werden|wird|are|is)\s+(?:\w+\s+)?(?:ausgeschlossen|ausgenommen|nicht\s+(?:erfasst|eingeschlossen)|excluded|"
                       r"not\s+(?:included|covered))\s*[.;]?\s*$)", re.S)
INCLUSION = re.compile(LEAD + rf"(?:(?:[Hh]ierzu|[Dd]azu|[Hh]ierunter|[Dd]arunter|[Zz]u\s+(?:diesen|ihnen|denen))\s+{COUNT_VERB}\b|"
                       r".+\b(?:sind|ist|werden|wird|are|is)\s+(?:auch\s+|also\s+)?(?:eingeschlossen|einbezogen|included|covered)\s*[.;]?\s*$)", re.S)
NEGATED_TERM = re.compile(r"\b(?:sind|ist|gelten|gilt|is|are)\s+(?:\w+\s+){0,2}?(?:keine[nmrs]?|kein|nicht\s+als\s+|nicht\s+(?=(?:eine?[nmrs]?\s+)?(?-i:[A-ZÄÖÜ]))|not\s+(?:considered\s+|regarded\s+|"
                          r"deemed\s+)?(?:as\s+)?(?:an?\s+|the\s+)?)(?P<rest>[^,;]{1,80})", re.I)
# a sentence about the statement before it as a whole: what it says of the term is limited or extended
THIS = LEAD + r"(?:[Dd]ies|[Dd]as|[Dd]iese\s+(?:Definition|Begriffsbestimmung)|[Tt]his(?:\s+definition)?)\s+(?:shall\s+)?"
REFERRING = (
    ("exclusion", re.compile(THIS + r"(?:gilt\s+(?:jedoch\s+|aber\s+)?nicht|findet\s+(?:\w+\s+){0,2}?keine\s+Anwendung|ist\s+nicht\s+anzuwenden|"
                                    r"(?:does\s+)?not\s+(?:apply|include|cover))\b")),
    ("exclusion", re.compile(LEAD + r".+\b(?:bleib(?:t|en)\s+(?:[^\s,;:.]+\s+){0,8}?(?:außer\s+(?:Betracht|Ansatz)|unberücksichtigt)|"
                                    r"(?:werden|wird)\s+(?:[^\s,;:.]+\s+){0,8}?nicht\s+(?:mitgerechnet|angerechnet|mitgezählt|berücksichtigt)|"
                                    r"(?:are|is|be)\s+(?:disregarded|not\s+(?:counted|taken\s+into\s+account)))\b", re.S)),
    ("exception", re.compile(LEAD + r"(?:(?:[Aa]usgenommen|Excluded|Excepted)\s+(?:(?:hiervon|davon|from\s+this)\s+)?(?:sind|ist|are|is)|"
                                    r"(?:[Hh]iervon|[Dd]avon)\s+(?:ausgenommen\s+(?:sind|ist)|(?:sind|ist)\s+.+\bausgenommen))\b", re.S)),
    ("condition", re.compile(THIS + r"(?:gilt\s+(?:jedoch\s+|aber\s+)?nur|setzt\s+voraus|only\s+appl(?:y|ies)|appl(?:y|ies)\s+only|requires)\b")),
    ("condition", re.compile(LEAD + r"Voraussetzung\s+(?:(?:hierfür|dafür)\s+)?ist\b")),
    ("inclusion", re.compile(THIS + r"(?:gilt\s+(?:\w+\s+)?(?:auch|ebenfalls)|also\s+(?:appl(?:y|ies)|includes?|covers?))\b")),
)
WORD_FOR_TERM = LEAD + r"(?:Der|Die|The)\s+(?:Begriff|Ausdruck|Bezeichnung|term|expression)\s+(?P<subject>[^.;:]{1,80}?)\s+"
NAMING = (  # "Der Begriff „T“ gilt auch für …", "The term T does not apply to …"
    ("exclusion", re.compile(WORD_FOR_TERM + r"(?:gilt\s+(?:jedoch\s+|aber\s+)?nicht|does\s+not\s+(?:apply|mean))\b")),
    ("inclusion", re.compile(WORD_FOR_TERM + r"(?:(?:gilt|erfasst|bezeichnet)\s+(?:auch|ebenfalls)|also\s+(?:applies|covers|means))\b")),
)
CUES = (
    ("exception", re.compile(r"\b(?:ausgenommen|mit\s+Ausnahme|außer(?!\s+(?:Kraft|Betrieb|Acht|Stande|Betracht|Ansatz))|es\s+sei\s+denn|except|excluding|"
                             r"other\s+than|unless)\b", re.I)),
    ("condition", re.compile(r"\b(?:soweit|sofern|provided\s+that|insofar\s+as)\b", re.I)),
    ("inclusion", re.compile(r"\b(?:einschließlich|including|insbesondere|in\s+particular)\b", re.I)),
)
SUBJECT = LEAD + r"(?P<subject>[^,;:]{1,80}?)\s+"  # the clause's subject: these roles hold when it names the term
TERM_ALSO = re.compile(SUBJECT + r"(?:ist|sind|is|are)\s+(?:\w+\s+){0,2}?(?:auch|ebenfalls|also)\b(?!\s+dann\b)")  # "T sind auch …"
TERM_ONLY_IF = re.compile(SUBJECT + r"(?:ist|sind|gilt|gelten|wird|werden|is|are)\b[^;]*?(?:\b(?:erst|nur)\s+dann\b[^;]*?\bwenn|\bnur,?\s+wenn|"
                          r"\bonly\s+(?:if|when|where))\b")  # "Ein T ist erst dann eingerichtet, wenn …"
TERM_COMPRISES = re.compile(SUBJECT + r"(?:umfasst|umfassen|beinhaltet|beinhalten|includes?|comprises?)\b")  # "Das T umfasst insbesondere:"
TERM_EXCLUDES = re.compile(SUBJECT + r"(?:(?:umfasst|umfassen|beinhaltet|beinhalten|erfasst|erfassen|bezeichnet|bezeichnen)\s+(?:jedoch\s+|aber\s+)?"
                           r"(?:nicht(?!\s+nur)|keine?[nmrs]?)|(?:does|do)\s+not\s+(?:include|comprise|cover))\b")  # "Das T umfasst nicht den Hof"
DEEMED = re.compile(r"(?:\b(?:gelten|gilt)\s+(?:\w+\s+){0,3}?als|\b(?:is|are|shall\s+be)\s+(?:deemed|considered|regarded|treated)\s+"
                    r"(?:as|to\s+be)?)\s+(?:an?\s+|the\s+)?(?P<rest>[^,;]{1,80})", re.I)  # "X gelten als T"
ALSO_WHEN = re.compile(r"\b(?:auch|ebenfalls)\s+dann,?\s+(?:wenn|sofern|soweit)\b|\balso\s+(?:applies\s+)?(?:where|when|if)\b", re.I)
ENDED = re.compile(r"[.;:!?][\"“”'‘’)]*\s*$")  # a sentence that ends here (one that does not is continued by the items after it)
OUTSIDE_CONDITION = re.compile(r",\s*(?:wenn|falls|if|where|when)\b", re.I)  # "X gelten als T, wenn …": after the definiens
FRONTED_END = re.compile(r",\s+(?=(?:gilt|gelten|ist|sind|wird|werden|hat|haben|kann|können|darf|dürfen|muss|müssen)\b)")
CONJUNCT = re.compile(r"\b(?:und|oder|sowie|and|or)\s*,\s*$", re.I)  # "sowie, soweit anwendbar, der Umwelt": a cue set off by commas
INSERTED = re.compile(r"(?:\s+[\w-]+){1,3}\s*,")                    # after a conjunction qualifies that conjunct only
TRAILING_CONJUNCTION = re.compile(r"[,;]?\s+(?:und|oder|sowie|and|or)$", re.I)
ADVERSATIVE = re.compile(r"[,;]?\s+(?:aber|jedoch|but)$", re.I)  # "including A but excluding B": the cue after it opens its own component
NEGATION = re.compile(rf"\W*{NEGATION_WORD}\b", re.I)
QUALIFIER = re.compile("|".join(cue.pattern for kind, cue in CUES if kind != "condition"), re.I)  # an exception or inclusion cue


def role(clause: str, term: str) -> str | None:
    """The component a clause after the defining one forms for the term, if any."""
    if COMPLEMENTARY.match(clause):
        return "complementary"
    if EXCLUSION.match(clause) or _about(TERM_EXCLUDES, clause, term) or ((m := NEGATED_TERM.search(clause)) and names(m.group("rest"), term)):
        return "exclusion"
    if SUPPLEMENTARY.match(clause) or _about(TERM_ALSO, clause, term) or ((m := DEEMED.search(clause)) and names(m.group("rest"), term)):
        return "supplementary"
    if _about(TERM_ONLY_IF, clause, term):
        return "condition"
    if INCLUSION.match(clause) or _about(TERM_COMPRISES, clause, term):
        return "inclusion"
    return next((kind for kind, pattern in REFERRING if pattern.match(clause)),
                next((kind for kind, pattern in NAMING if _about(pattern, clause, term)), None))


def _about(pattern: re.Pattern[str], clause: str, term: str) -> bool:
    return bool((m := pattern.match(clause)) and names(m.group("subject"), term))


def names(text: str, term: str) -> bool:
    words = term.split()
    return bool(words) and stem(words[-1]) in {stem(w) for w in re.findall(r"[\w-]+", text)}


def continues(text: str, start: int, end: int, term: str) -> bool:
    """Whether the sentence text[start:end] continues the statement of a definition of the term (its first clause has a role)."""
    first = clauses(text, start, end)[:1]
    return bool(first) and role(text[first[0][0]:first[0][1]], term) is not None


def components(d: Document, parts: list[Part], term: str, deemed: list[Part] | None = None) -> list[model.Qualification]:
    """The components of a definition's text: each clause after the defining one that `role` types, as a whole, and in
    every other clause the cued exceptions, conditions and inclusions (from the cue to the end of the clause, or to the
    comma before a further cue). In the defining clause of a deeming (`deemed`: its definiens) a conditional clause
    after the definiens ("X gelten als T, wenn …") is a condition too. A bare cue is no component. A typed clause or cue that ends its part without ending its sentence ("T umfasst
    insbesondere:", "T sind auch", "…, wenn") hands its kind to the list items that continue it, one per item."""
    out: list[model.Qualification] = []
    first, carry = True, None
    for i, p in enumerate(parts):
        if p.row is not None:
            continue
        text = d.text(p.element_id)
        if carry and _item(d, p, carry[1]) and not role(text[p.start:p.end], term):  # "Andernfalls gelten sie …" after the list: its own component
            out += _component(text, carry[0], p.element_id, p.start, p.end)
            continue
        carry = None
        for s, e in sentences(text[p.start:p.end]):
            for a, b in clauses(text, p.start + s, p.start + e):
                clause, defining, first = text[a:b], first, False
                kind = None if defining else role(clause, term) or ("supplementary" if ALSO_WHEN.search(clause) else None)
                after = max((q.end for q in deemed or [] if q.element_id == p.element_id and q.row is None), default=None)
                spans = [(kind, a, b)] if kind else _cues(text, a, b, after if defining else None)
                if (spans and not text[b:p.end].strip() and _open(clause) and i + 1 < len(parts) and _item(d, parts[i + 1], p.element_id)
                        and (not defining or _bare(text, *spans[-1][1:]))):  # the items of a defining clause are its definiens,
                    carry = (spans.pop()[0], p.element_id)  # unless a bare cue opens them ("…, ausgenommen:"); the lead is their frame
                for k, start, end in spans:
                    if not _bare(text, start, end):
                        out += _component(text, k, p.element_id, start, end)
    return sorted(out, key=lambda q: (d.rank[q.elementId], q.start))


def _open(clause: str) -> bool:
    """Whether a clause hands over to list items: it ends with a colon or breaks off unended."""
    return clause.rstrip().endswith(":") or not ENDED.search(clause)


def _bare(text: str, start: int, end: int) -> bool:
    rest = text[start:end].rstrip(" :,")
    return any(cue.fullmatch(rest) for _, cue in CUES) or bool(OUTSIDE_CONDITION.fullmatch(", " + rest))


def _item(d: Document, p: Part, lead: str) -> bool:
    return lead in d.ancestors(p.element_id) or p.element_id in d.following_items(lead)


def _cues(text: str, a: int, b: int, after: int | None = None) -> list[tuple[str, int, int]]:
    """The cued components of the clause text[a:b], each from its cue to the clause end or to the comma before a sibling;
    with `after` (the end of the definiens in the defining clause) also a conditional clause that follows it."""
    spans: list[tuple[str, int, int]] = []
    cues = [(m.start(), k, m.end()) for k, cue in CUES for m in cue.finditer(text, a, b)]
    if after is not None:
        cues += [(m.end() - len(m.group().lstrip(", ")), "condition", m.end()) for m in OUTSIDE_CONDITION.finditer(text, max(a, after), b)]
    for start, kind, cue_end in sorted(cues):
        if CONJUNCT.search(text, a, start) and INSERTED.match(text, cue_end):
            continue
        end = b
        if start == a and (verb := FRONTED_END.search(text, cue_end, b)):  # "Sofern nicht …, gilt ein …": the fronted clause
            end = verb.start()
        if spans:
            k, x, _ = spans[-1]
            between = text[x:start].rstrip()
            if contrast := ADVERSATIVE.search(between):
                between = between[:contrast.start() + 1]
            elif not between.endswith((",", ";")):
                continue  # "ausgenommen A einschließlich B": B belongs to the exception
            spans[-1] = (k, x, x + len(between) - 1)
        spans.append((kind, start, end))
    return spans


def _component(text: str, kind: str | None, eid: str, start: int, end: int) -> list[model.Qualification]:
    x, y = trimmed(text, start, end)
    if number := SENTENCE_NUMBER.match(text[x:y]):  # "2 Hierzu zählen …": the printed sentence number is not the statement's
        x += number.end()
    if kind == "inclusion" and (m := CUES[2][1].match(text, x)) and NEGATION.match(text, m.end()):
        kind = "exclusion"  # "insbesondere nicht, wer …"
    while y > x and text[y - 1] in ".,:;":
        y -= 1
    if m := TRAILING_CONJUNCTION.search(text, x, y):  # an item "… Ausrüstungen und" before the last one
        y = m.start()
    return [model.Qualification(kind=kind, text=text[x:y], elementId=eid, start=x, end=y)] if y > x else []  # type: ignore[arg-type]
