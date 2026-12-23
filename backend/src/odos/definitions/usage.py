"""Which defined terms a passage uses, and what a request says about them: the one reading of a Definitions JSON document
that the rule extraction context and the ontology context share.

`defined_terms(definitions)` lists the terms with what a request needs of them: the names (term, nominative form, other
designations), the symbols among them, what the term means (the definiens, never the whole provision it stands in), the
elements that say so and the part of the document they govern. `used_terms` finds a name in any inflection and with PDF
hyphenation ("elek\u00ad tromagnetische"), but not inside a longer compound or a longer defined term, and not in another
word of the same stem ("betreiben" is no "Betreiber"); a symbol or an abbreviation only as it is written ("V" is not "v",
nor the number of "Annex V").
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass

from odos.definitions.text import without_soft_hyphens
from odos.ontology_mapping.text import STOPWORDS, expand_ellipsis, fold, language, phrase_in, phrase_words, tokens

MEANING_LIMIT = 900  # characters of one definiens in a request; a longer one is cut and says so ("…")
_OPERATOR = r"[=+·×*/<>≤≥^]"
_ROMAN = re.compile(r"[IVXLCDM]+")
_DIVISION = re.compile(r"\b(?:Anhang|Anhangs|Anlage|Teil|Kapitel|Titel|Abschnitt|Kategorien?|Klassen?|Moduls?|Annex|Part|Chapter|Title|"
                       r"Section|Categor(?:y|ies)|Class(?:es)?|Modules?|Table|Tabelle)\s+(?:[IVXLCDM]+\s*(?:,|und|oder|and|or|bis|to|–|-)\s*)*$")
_ITEM = re.compile(r"(?:\b(?:Buchstaben?|Punkt|Punkte|Nummern?|Nr\.|Ziffern?|Absatz|Absätze|Abs\.|points?|letters?|items?|(?:sub)?paragraphs?|"
                   r"und|oder|bis|and|or|to)|[,;])\s*\(?$")
# formal definitions before what extends them, short names given in running text and mere abbreviations
_RANK = {"definition": 0, "symbol": 0, "supplementary": 1, "designation": 2, "alias": 3}
# a name for a whole clause ("… must lead to the open air (escape route)") or without its meaning: no explanation of the term
_NO_MEANING = {"clause_designation", "tautological_designation", "elliptical_antecedent", "amending_text"}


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

    def entry(self) -> dict:
        """What a request says about the term."""
        others = [n for n in self.names if n != self.term]
        key = "includes" if self.category == "supplementary" else "means"
        return {"term": self.term, **({"alsoCalled": others} if others else {}), **({key: self.meaning} if self.meaning else {}),
                **({"clarified": list(self.clarifications)} if self.clarifications else {}),
                **({"appliesTo": self.governs} if self.governs else {})}


def names_and_symbols(definition: Mapping) -> tuple[tuple[str, ...], frozenset[str]]:
    """Every name of the definition, and those of them that are symbols (looked for as written)."""
    term = definition["term"]
    names = dict.fromkeys(n for n in [term["original"], term.get("citationForm"), *term.get("aliases", [])] if n)
    symbols = {g["text"] for g in term.get("designations") or [] if g.get("type") == "symbol"}
    return tuple(names), frozenset({*symbols, *([term["original"]] if definition.get("category") == "symbol" else [])})


def _clean(text: str) -> str:
    return re.sub(r"\s+", " ", without_soft_hyphens(text)).strip()


def _shortened(text: str) -> str:
    text = _clean(text)
    return text if len(text) <= MEANING_LIMIT else text[:MEANING_LIMIT].rsplit(" ", 1)[0] + " …"


def _meaning(definition: Mapping) -> str:
    """The definiens. A definitions provision goes on about its term ("… ; a guest is no attendant", the items of a list
    that complete it), so there the text up to its end belongs to the meaning; in running text what follows is a duty."""
    definiens, text = definition.get("definiens") or {}, definition["text"]
    stated = definiens.get("normalizedText") or definiens.get("text")
    if stated and definition["location"] == "dedicated" and definiens["text"] in text:
        stated += text.partition(definiens["text"])[2].rstrip(" ;,")
    return _shortened(stated or (text if _RANK[definition["category"]] == 0 else ""))


def defined_terms(definitions: Mapping) -> list[DefinedTerm]:
    """The document's defined terms, formal definitions first, else in document order. One that states no meaning is
    listed without it (its names still tell a longer term from a shorter one); a definition in text that amends another
    act belongs to that act and is left out."""
    found, scopes = [], {d["id"]: d["scope"].get("governsElementId") for d in definitions.get("definitions", [])}
    for d in definitions.get("definitions", []):
        reasons = set(d["validation"]["reasons"])
        if "amending_text" in reasons:
            continue
        names, symbols = names_and_symbols(d)
        meaning, where = "" if reasons & _NO_MEANING or d["category"] == "alias" else _meaning(d), d["provenance"]
        added = [_clean(q["text"]) for q in d.get("qualifications", [])] if meaning else []
        needs = [c["targetDefinitionId"] for c in d.get("context", []) if c["type"] == "uses_definition" and c.get("targetDefinitionId")
                 and (c["certainty"] == "explicit" or scopes.get(c["targetDefinitionId"]) is not None)]
        dedicated = d["location"] == "dedicated"
        found.append(DefinedTerm(
            d["id"], d["term"].get("citationForm") or d["term"]["original"], names, symbols, where["anchorElementId"], tuple(where["elementIds"]),
            d["scope"].get("governsElementId"), d["category"], dedicated, meaning,
            tuple(dict.fromkeys(q for q in added if q not in meaning)), tuple(dict.fromkeys(needs)),
            "clause_designation" in reasons or (d["category"] == "supplementary" and not dedicated)))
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
    return re.compile(rf"(?<=\w\s\(){s}(?=\))|(?<![\w.])(?<!\d)(?<!\d\s){s}(?![\w)]|\.\s?[^\W\d_])")


def _uses_symbol(text: str, symbol: str) -> bool:
    """A symbol that reads like the number of a division ("Anhang V") or the letter of an item ("point (h)") is none there."""
    numbering = [p for p, applies in ((_DIVISION, _ROMAN.fullmatch(symbol)), (_ITEM, len(symbol) == 1 and symbol.islower())) if applies]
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
