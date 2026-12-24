"""Which defined terms a passage uses, and what a request says about them: the one reading of a Definitions JSON document
that the rule extraction context and the ontology context share.

`defined_terms(definitions, legal)` lists the terms with what a request needs of them: the names (term, nominative form,
other designations), the symbols among them, what the term means (the definiens, never the whole provision it stands in),
what limits or extends it there (also a sentence about several terms, a note to the entry or the text after the list the
term is an item of), the elements that say so and the part of the document they govern. A long meaning can be given
shortened: what is said of the whole term first, then its items as far as they fit, and how much is not shown.
`used_terms` finds a name in any inflection and with PDF hyphenation ("elek\u00ad tromagnetische"), but not inside a
longer compound or a longer defined term, and not in another word of the same stem ("betreiben" is no "Betreiber"); a
symbol or an abbreviation only as it is written ("V" is not "v", nor the number of "Annex V").
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from itertools import dropwhile, takewhile

from odos.definitions import semantics
from odos.definitions.structure import LIST_TYPES, NOTE_LABEL, Document
from odos.definitions.text import SENTENCE_NUMBER, sentences, without_soft_hyphens
from odos.ontology_mapping.text import STOPWORDS, expand_ellipsis, fold, language, phrase_in, phrase_words, tokens

MEANING_LIMIT = 900  # characters of one meaning in a request that has no room for all of a longer one
_OPERATOR = r"[=+·×*/<>≤≥^]"
_ROMAN = re.compile(r"[IVXLCDM]+")
_DIVISION = re.compile(r"\b(?:Anhang|Anhangs|Anhänge|Anlagen?|Teile?|Teilen|Kapiteln?|Titeln?|Abschnitte?n?|Kategorien?|Klassen?|Gruppen?|Moduls?|"
                       r"Tabellen?|(?i:Annex(?:es)?|Parts?|Chapters?|Titles?|Sections?|Categor(?:y|ies)|Class(?:es)?|Groups?|Modules?|Tables?))\s+"
                       r"(?:(?:[IVXLCDM]+|[A-Z])\s*(?:,|und|oder|and|or|bis|to|–|-)\s*)*$")
_ITEM = re.compile(r"(?:\b(?:Buchstaben?|Punkt|Punkte|Nummern?|Nr\.|Ziffern?|Absatz|Absätze|Abs\.|points?|letters?|items?|(?:sub)?paragraphs?|"
                   r"und|oder|bis|and|or|to)|[,;])\s*\(?$")
# formal definitions before what extends them, short names given in running text and mere abbreviations
_RANK = {"definition": 0, "symbol": 0, "supplementary": 1, "designation": 2, "alias": 3}
# a name for a whole clause ("… must lead to the open air (escape route)") or without its meaning: no explanation of the term
_NO_MEANING = {"clause_designation", "tautological_designation", "elliptical_antecedent", "amending_text"}
_CHANGES_THE_MEANING = {"exclusion", "inclusion", "distinction", "qualification", "supplementary_definition"}  # context items
# a sentence whose subject is the place of the definition: "Satz 1 gilt nicht für …", "Die Sätze 1 und 2 gelten nur, wenn …"
_ABOUT_ITS_PLACE = re.compile(r"^(?:\d{1,2}\s+)?(?:Die\s+)?(?:Satz|Sätze|Absatz|Absätze|Nummern?|Buchstaben?|Sentences?|Paragraphs?|Points?)\s+\S+"
                              r"(?:\s+(?:und|bis|and|to|Satz|Nummer|Buchstabe)\s+\S+)?\s+(?:"
                              r"(?:gilt|gelten)\s+(?:\w+\s+)?(?:nicht|nur|auch|ebenfalls)|(?:findet|finden)\s+(?:\w+\s+){0,2}?keine\s+Anwendung|"
                              r"(?:ist|sind)\s+nicht\s+anzuwenden|"
                              r"(?:does|shall)\s+(?:not|only|also)\s+apply|applies\s+only|also\s+applies)\b")
# a sentence after the definition that demands something of the defined object; how something is counted belongs to the meaning
_DUTY = re.compile(r"\b(?:muss|müssen|darf|dürfen|shall|must)\b(?![^.;]*\b(?:gemessen|gerechnet|gezählt|berechnet|ermittelt|berücksichtigt|"
                   r"measured|counted|calculated|determined|disregarded)\b)")
_PROVISIONS = {"section", "article", "clause", "definition", "heading", "annex"}


@dataclass(frozen=True)
class DefinedTerm:
    id: str
    term: str
    names: tuple[str, ...]
    symbols: frozenset[str]
    anchor: str  # the element where the definition starts
    elements: tuple[str, ...]  # the anchor and every element its text comes from
    governs: str | None  # the element whose subtree the definition governs; None: the document
    category: str
    dedicated: bool  # stated in a definitions provision or as a terminology entry
    meaning: str = ""
    clarifications: tuple[str, ...] = ()  # exclusions, inclusions and further cases that `meaning` does not hold
    needs: tuple[str, ...] = ()  # IDs of definitions it cites or whose special meaning at this place it relies on
    names_a_rule: bool = False  # a short name for what an ordinary provision demands, or an extension made by one
    stated_scope: bool = False  # its own words say what part of the document it is for
    pieces: tuple[tuple[str, bool], ...] = ()  # of `meaning`: (text, whether it is an item of a list)
    duties: tuple[str, ...] = ()  # what the defining provision also demands of the object: a rule of its own, not given as its meaning

    def entry(self, short: bool = False) -> dict:
        """What a request says about the term; `short`: a meaning over `MEANING_LIMIT` shortened, with a note that it is."""
        others = [n for n in self.names if n != self.term]
        key = "includes" if self.category == "supplementary" else "means"
        meaning, note = self.shortened() if short else (self.meaning, None)
        return {"term": self.term, **({"alsoCalled": others} if others else {}), **({key: meaning} if meaning else {}),
                **({"incomplete": note} if note else {}),
                **({"clarified": list(self.clarifications)} if self.clarifications else {}),
                **({"appliesTo": self.governs} if self.governs else {})}

    def shortened(self) -> tuple[str, str | None]:
        """The meaning within `MEANING_LIMIT` and a note on what is missing: whole pieces, those about the whole term first."""
        if len(self.meaning) <= MEANING_LIMIT:
            return self.meaning, None
        pieces = self.pieces or ((self.meaning, False),)
        shown: set[int] = set()
        for k in sorted(range(len(pieces)), key=lambda k: pieces[k][1]):
            if sum(len(pieces[j][0]) + 1 for j in shown) + len(pieces[k][0]) > MEANING_LIMIT:
                break
            shown.add(k)
        if not shown:  # one long sentence: up to its last complete clause
            cut = pieces[0][0][:MEANING_LIMIT]
            end = max(cut.rfind(mark) for mark in (". ", "; ", ", ")) + 1
            return f"{cut[:end] if end > MEANING_LIMIT // 2 else cut.rsplit(' ', 1)[0]} …", "the rest of this definition is not shown: use the term itself"
        text = " ".join(pieces[k][0] if k in shown else "…" for k in range(len(pieces)) if k in shown or k - 1 in shown)
        return text, f"{len(pieces) - len(shown)} of the {len(pieces)} parts of this definition are not shown: use the term, do not list its cases"


def names_and_symbols(definition: Mapping) -> tuple[tuple[str, ...], frozenset[str]]:
    """Every name of the definition, and those of them that are symbols (looked for as written)."""
    term = definition["term"]
    names = dict.fromkeys(n for n in [term["original"], term.get("citationForm"), *term.get("aliases", [])] if n)
    symbols = {g["text"] for g in term.get("designations") or [] if g.get("type") == "symbol"}
    return tuple(names), frozenset({*symbols, *([term["original"]] if definition.get("category") == "symbol" else [])})


def _clean(text: str) -> str:
    return re.sub(r"\s+", " ", without_soft_hyphens(text)).strip()


def _statement(text: str) -> str:
    """A sentence as a clarification: without its printed number, the label of a note and the full stop."""
    text = _clean(text)
    text = text[m.end():] if (m := NOTE_LABEL.match(text)) else text
    return text[m.end():].rstrip(" .;,") if (m := SENTENCE_NUMBER.match(text)) else text.strip(" .;,")


def _ranges(definition: Mapping) -> tuple[list[Mapping], list[str]]:
    """(the ranges of the text that hold the meaning, what is demanded beside them): the definiens and, in a definitions
    provision, what follows it ("… ; a guest is no attendant", the items of a list that complete it): there the text goes on
    about its term, in running text what follows is a duty. A sentence of its own that demands something of the object
    ("Lagerhallen müssen 3 m hoch sein") is one there too."""
    parts, defining = definition.get("parts") or [], (definition.get("definiens") or {}).get("parts") or []
    if not defining or definition["location"] != "dedicated":
        return defining, []
    last = defining[-1]
    at = next((k for k, p in enumerate(parts) if last.get("row") is None and p["elementId"] == last["elementId"] and p["start"] <= last["start"] < p["end"]), None)
    if at is None:
        return defining, []
    after, duties = [], []
    for p in [{**last, "start": last["end"], "end": parts[at]["end"], "text": parts[at]["text"][last["end"] - parts[at]["start"]:]}, *parts[at + 1:]]:
        if p.get("row") is not None or p["elementId"] != last["elementId"] or not _DUTY.search(p["text"]):
            after.append(p)
            continue
        for a, b in sentences(p["text"]):
            said = _statement(p["text"][a:b])
            if _DUTY.search(said) and not semantics.role(said, definition["term"]["original"]) and (p["start"] + a > last["end"]):
                duties.append(said)
            else:
                after.append({**p, "start": p["start"] + a, "end": p["start"] + b, "text": p["text"][a:b]})
    return [*defining, *after], duties


def _meaning(definition: Mapping, place: _Place) -> tuple[str, tuple[tuple[str, bool], ...], tuple[str, ...]]:
    """(the meaning, its pieces: what one element says, an item of a list together with the items below it, and the duties
    stated beside it)."""
    definiens, text = definition.get("definiens") or {}, definition["text"]
    stated = definiens.get("normalizedText") or definiens.get("text")
    if not stated:
        whole = _clean(text) if _RANK[definition["category"]] == 0 else ""
        return whole, (), ()
    pieces: dict[str, str] = {}
    defining, (ranges, duties) = len(definiens.get("parts") or []), _ranges(definition)
    for k, r in enumerate(ranges):
        head = place.head(r["elementId"], definition["provenance"]["anchorElementId"])
        joined = r["text"] if head in pieces and r["elementId"] == ranges[k - 1]["elementId"] and r["start"] == ranges[k - 1]["end"] else f" {r['text']}"
        pieces[head] = pieces.get(head, "") + joined
        if k >= defining:
            stated += joined
    if not ranges and definition["location"] == "dedicated" and definiens["text"] in text:
        stated += text.partition(definiens["text"])[2]
    return _clean(stated).rstrip(" ;,"), tuple((_clean(t), place.is_item(e)) for e, t in pieces.items() if _clean(t)), tuple(duties)


class _Place:
    """Where a definition stands (`Document` of the Legal JSON; without it every element stands alone)."""

    def __init__(self, legal: Mapping | None):
        self.d = Document(dict(legal)) if legal else None

    def _up(self, element: str) -> list[str]:
        return [element, *self.d.ancestors(element)] if self.d and element in self.d.nodes else [element]

    def is_item(self, element: str) -> bool:
        return bool(self.d and element in self.d.nodes and self.d.type(element) in LIST_TYPES)

    def head(self, element: str, anchor: str) -> str:
        """The outermost item of the definition's list that holds the element, else the element itself."""
        up = self._up(element)
        below = up[:up.index(anchor)] if anchor in up else up[:1]
        return below[-1] if below and self.is_item(below[-1]) else element

    def provision(self, element: str) -> str:
        return next((x for x in self._up(element) if self.d and x in self.d.nodes and self.d.type(x) in _PROVISIONS), element)

    def after_list(self, element: str) -> list[str]:
        """The texts that close the list the element is an item of: they are about every item."""
        if not self.is_item(element):
            return []
        after = dropwhile(self.is_item, self.d.following_siblings(element))  # type: ignore[union-attr]
        return list(takewhile(lambda x: self.d.type(x) == "text", after))  # type: ignore[union-attr]


def _clarifications(definition: Mapping, place: _Place, meaning: str) -> tuple[str, ...]:
    """What limits or extends the term at its place and the meaning does not hold: the qualifications of its statement,
    a sentence of the same provision that says so of this term too or of the place it stands in, a note to the entry. A short
    name given in passing ("Personen, die Waren verkaufen (Händler), müssen …, sofern …") stands in a statement about something
    else: that statement's conditions, and a sentence that limits it, say nothing about who is one."""
    anchor, term = definition["provenance"]["anchorElementId"], definition["term"]["original"]
    in_passing = definition["category"] == "designation"
    said = [] if in_passing else [_clean(q["text"]) for q in definition.get("qualifications", [])]
    near = {anchor, *definition["provenance"]["elementIds"]}
    for c in definition.get("context", []):
        if c.get("certainty") == "explicit" and (c["type"] in _CHANGES_THE_MEANING
                                                 or c["type"] == "cited_by" and not in_passing and _ABOUT_ITS_PLACE.match(_clean(c["text"]))):
            if c["elementId"] in near or definition["location"] == "dedicated" and place.provision(c["elementId"]) == place.provision(anchor):
                said.append(_statement(c["text"]))
    said += [_statement(n["text"]) for n in definition.get("notes", []) if semantics.role(_statement(n["text"]), term)]
    kept: list[str] = []
    for text in said:
        if text and not any(text.rstrip(" .;,") in other for other in (meaning, *kept)):
            kept.append(text)
    return tuple(kept)


def defined_terms(definitions: Mapping, legal: Mapping | None = None) -> list[DefinedTerm]:
    """The document's defined terms, formal definitions first, else in document order. One that states no meaning is
    listed without it (its names still tell a longer term from a shorter one); a definition in text that amends another
    act belongs to that act and is left out. `legal`: the Legal JSON the definitions were extracted from; it tells the
    items of a list, and the provision a definition stands in."""
    place, found, scopes = _Place(legal), [], {d["id"]: d["scope"].get("governsElementId") for d in definitions.get("definitions", [])}
    anchored: dict[str, list[str]] = {}
    for d in definitions.get("definitions", []):
        anchored.setdefault(d["provenance"]["anchorElementId"], []).append(d["id"])
    for d in definitions.get("definitions", []):
        reasons = set(d["validation"]["reasons"])
        if "amending_text" in reasons:
            continue
        names, symbols = names_and_symbols(d)
        where, dedicated, scope = d["provenance"], d["location"] == "dedicated", d["scope"]
        meaning, pieces, duties = ("", (), ()) if reasons & _NO_MEANING or d["category"] == "alias" else _meaning(d, place)
        needs = [c["targetDefinitionId"] for c in d.get("context", []) if c["type"] == "uses_definition" and c.get("targetDefinitionId")
                 and (c["certainty"] == "explicit" or scopes.get(c["targetDefinitionId"]) is not None)]
        if dedicated:  # "Klasse 1: … 2 Höhe im Sinne des Satzes 1 ist …": what the text after a list defines, its items rely on
            needs += [i for text in place.after_list(where["anchorElementId"]) for i in anchored.get(text, [])]
        governs = scope.get("governsElementId")
        if governs is None and scope.get("kind", "document") != "document":
            governs = place.provision(where["anchorElementId"])  # for a part the structure does not show: at least not for all of it
        found.append(DefinedTerm(
            d["id"], d["term"].get("citationForm") or d["term"]["original"], names, symbols, where["anchorElementId"], tuple(where["elementIds"]),
            governs, d["category"], dedicated, meaning, _clarifications(d, place, meaning) if meaning else (), tuple(dict.fromkeys(needs)),
            "clause_designation" in reasons or (d["category"] == "supplementary" and not dedicated), scope.get("basis") == "text", pieces, duties))
    return sorted(found, key=lambda t: _RANK[t.category])


def term_key(term: DefinedTerm) -> tuple[str, ...] | str:
    """The same for every inflection of the term; a symbol as written."""
    return term.term if term.term in term.symbols else tokens(without_soft_hyphens(term.term))


def symbol_pattern(symbol: str) -> re.Pattern:
    """A formula symbol as a word of its own, written exactly as it is defined: "die Steigung h muss", "2 h + a", not
    "H", "hat", a unit after a number ("24 h"), a list marker ("a)") or an abbreviation ("z. B."). A symbol that reads
    like a function word ("a", "in") counts only next to an operator ("a = 260 mm")."""
    s = re.escape(symbol)
    if fold(symbol) in STOPWORDS:
        return re.compile(rf"{_OPERATOR}\s*{s}(?![\w)])|(?<![\w.]){s}\s*{_OPERATOR}")
    return re.compile(rf"(?<=\w\s\(){s}(?=\))|(?<![\w.])(?<!\d)(?<!\d\s){s}(?!(?<=\b[^\W\d_]\.\s{s})\.)(?![\w)]|\.\s?[^\W\d_]{{1,3}}\.)")


def _uses_symbol(text: str, symbol: str) -> bool:
    """A symbol that reads like the number of a division ("Anhang V", "Teil B") or the letter of an item ("point (h)") is
    none there."""
    numbering = [p for p, applies in ((_DIVISION, _ROMAN.fullmatch(symbol) or len(symbol) == 1 and symbol.isupper()),
                                      (_ITEM, len(symbol) == 1 and symbol.islower())) if applies]
    return any(not any(p.search(text[max(0, m.start() - 60):m.start()]) for p in numbering) for m in symbol_pattern(symbol).finditer(text))


class Wording:
    """A passage, prepared for looking up many terms."""

    def __init__(self, text: str):
        self.text = without_soft_hyphens(text)
        self._words = phrase_words(self.text)
        self._written = [word.lstrip("(„“\"'»«[") for word in expand_ellipsis(self.text).split()]  # as `phrase_words` counts them
        self._german = language(self.text) == "de"

    def _names(self, word: str, written: str) -> bool:
        """Whether a written word with the stem of a term's last word is that word. A German noun has a capital letter
        ("betreiben" is no "Betreiber"); an adjective has one only where the definition begins with it ("Barrierefrei
        sind …", "barrierefreie Wege"). An English noun in -er keeps its ending ("manufacture" is no "manufacturer")."""
        term, written_term = word.casefold(), written.casefold()
        if self._german:
            return written[:1].isupper() or not word[:1].isupper() or bool(re.match(rf"{re.escape(term)}(?:e[mnrs]?)?\b", written_term))
        return term in written_term or not term.endswith("er")

    def uses(self, names: Iterable[str], symbols: Iterable[str] = (), others: Iterable[tuple[str, ...]] = ()) -> bool:
        """Whether the passage uses one of the names. `others`: the tokens of the other terms the document defines; a name
        that occurs only inside a longer one of them ("Maschine" in "unvollständige Maschine") is not used."""
        symbols = frozenset(symbols)
        for name in names:
            if name in symbols:
                if _uses_symbol(self.text, name):
                    return True
            elif 2 <= len(name) <= 5 and name.isalpha() and name.isupper():  # an abbreviation: "AN" is not "an", "ART" not "Art"
                if re.search(rf"(?<![\w-]){name}(?![\w-])", self.text):
                    return True
            elif len(name) >= 2 and (needle := tokens(without_soft_hyphens(name))):
                last, longer = without_soft_hyphens(name).split()[-1], tuple(o for o in others if len(o) > len(needle))
                if phrase_in(self._words, needle, longer) and phrase_in(
                        [(t if t != needle[-1] or self._names(last, self._written[k]) else "", k, n) for t, k, n in self._words], needle, longer):
                    return True
        return False


def used_terms(terms: list[DefinedTerm], text: str) -> list[DefinedTerm]:
    """The terms the passage uses, in the order given."""
    wording = Wording(text)
    phrases = tuple({tokens(without_soft_hyphens(n)) for t in terms for n in t.names if n not in t.symbols})
    return [t for t in terms if wording.uses(t.names, t.symbols, phrases)]
