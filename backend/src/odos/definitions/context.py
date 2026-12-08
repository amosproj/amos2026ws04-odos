"""The context of definitions: what the surrounding text says about each definition.

Deterministic and document-independent: Legal JSON hierarchy, sentence boundaries, printed markers and wording patterns,
no document names, section numbers, terms or formulas. Every item quotes its evidence verbatim with its location.

- Meaning-changing context: `exclusion` ("X sind keine T", "X shall not be considered as T"), `inclusion` ("Hierzu
  zählen", "Zu den T gehören insbesondere"), `distinction` ("T ist kein …"), `qualification` (notes after a formula
  legend), `supplementary_definition` (a deeming that extends the term: "Als T gilt auch", "X also count as T"; or "Der
  Begriff der T bestimmt sich im Übrigen nach …").
- Relationships to definitions: `uses_definition` (the definition text uses another defined term within that term's scope:
  explicit through a resolved citation, lexical through the term), `extends` (a same-term definition adds "auch"/"also"),
  `local_redefinition` (a same-term definition for a narrower stated scope), `denotes` (a symbol names a defined term).
- Symbols and calculations: `formula`, `symbol_usage`, and as candidates `calculation` and `result_symbol`
  ("Das sich ergebende Maß ist H"): pointers only; obligations and calculations stay with Rule JSON.
- Related provisions: `cited_by` (a provision cites the definition's location), `applies_accordingly`.

A term occurring near a negation or "auch" is never enough: exclusions need the term as the negated predicate,
inclusions a membership verb, and applicability ("gilt nicht für", "findet keine Anwendung auf", "shall not apply to")
or normative extension ("gilt auch für") is never read as meaning. Lexical links respect scope: a term defined for one
paragraph is not linked from outside it.
"""

from __future__ import annotations

import re
from bisect import bisect_left
from collections import Counter
from collections.abc import Callable
from typing import get_args
from dataclasses import dataclass, field

from odos.definitions import model, semantics
from odos.definitions.patterns import INSERTED
from odos.definitions.citations import Citation, Citations, Sentence, Sentences, Target
from odos.definitions.structure import UNIT_KINDS, Document
from odos.definitions.text import QUOTES, folded_letters, stem, trimmed

# ── words ─────────────────────────────────────────────────────────────────────────────────────────────────────────────
WORD = re.compile(r"[^\W_](?:[\w\-/]|\xad\s*(?=\w))*")
SUFFIX = re.compile(r"(?:innen|en|er|es|em|e|n|s)$")
PAREN = re.compile(r"\s*\([^)]*\)")
SYMBOL_LIKE = re.compile(r"[A-ZÄÖÜ0-9][A-ZÄÖÜ0-9_/.\-]{0,7}|\S{1,3}|.*[_/].*")  # "PS", "EMV", "H_P", "R e/t", "w"
UNIT_SYMBOLS = {"m", "s", "h", "g", "t", "l", "a", "d", "K", "N", "W", "V", "A", "J"}  # after a number: a unit, not a symbol
VERB_STOP = {"haben", "hat", "sind", "ist", "werden", "wird", "muss", "müssen", "kann", "können", "darf", "dürfen", "soll", "sollen",
             "gilt", "gelten", "has", "have", "is", "are", "shall", "must", "may", "will"}


def fold(word: str) -> str:
    return folded_letters(re.sub(r"\xad\s*", "", word)).strip("-")


def loose(word: str) -> str:
    """Inflection-tolerant key of one word: Gebäude ~ Gebäuden, Hersteller ~ Herstellers, beacon ~ beacons."""
    word = fold(word)
    while True:
        cut = SUFFIX.sub("", word)
        if cut == word or len(cut) < 3:
            return word
        word = cut


@dataclass(frozen=True)
class Token:
    key: str
    start: int
    end: int
    upper: bool


def tokens(text: str) -> list[Token]:
    """Words with their keys; a truncated compound ("Druck- und Temperaturbegrenzer") keeps its hyphen and matches nothing."""
    return [Token(loose(w) if not (w := m.group()).endswith("-") else w.casefold(), m.start(), m.end(), w[:1].isupper())
            for m in WORD.finditer(text)]


def _keys_at(toks: list[Token], i: int, seq: tuple[str, ...]) -> bool:
    """Whether the tokens from `i` on have the keys of `seq`."""
    return i + len(seq) <= len(toks) and all(toks[i + j].key == seq[j] for j in range(len(seq)))


# ── wording patterns ──────────────────────────────────────────────────────────────────────────────────────────────────
COPULA = r"\b(?:sind|ist|gelten|gilt|zählen|zählt|gehören|gehört|werden|wird|bilden|bildet|is|are|shall|does|do|must|will)\b"
EXCLUSION_BEFORE = re.compile(  # strong: "gelten …, nicht als T", "shall not be considered as T"; weak: "sind keine T", "is not a T"
    rf"(?:{COPULA}[^;:]*?\b(?P<strong>nicht\s+(?:als|zu\s+(?:den|dem|der)|zur|zum|um)|not\s+(?:be\s+)?(?:considered|regarded|deemed|treated|"
    r"classified)(?:\s+(?:as|to\s+be))?(?:\s+(?:an?|the))?)"
    rf"|{COPULA}[^,;:]*?\b(?P<weak>keine[nmrs]?|kein|not(?:\s+(?:an?|the))?))\s+(?P<gap>(?:[^\s,;:.]+\s+){{0,5}}?)$", re.I)
APPLICABILITY = re.compile(r"\b(?:Anwendung|anzuwenden|angewandt|angewendet|apply|applies|applicable|application)\b", re.I)
PREPOSITIONS = re.compile(r"\b(?:für|auf|an|bei|von|mit|nach|to|for|on|by|with|from|in)\b", re.I)
AFTER_PREDICATE = re.compile(r"^(?P<rest>(?:\s+[^\s,;:.]+){0,4}?)\s*(?:[.;:,!?)]|$)")
AUXILIARY = {"werden", "wird", "worden", "sind", "ist", "sein", "haben", "hat", "dürfen", "darf", "müssen", "muss", "können", "kann",
             "sollen", "soll", "be", "been", "is", "are", "shall", "must", "may", "apply", "applies"}
STATEMENT_UNITS = {"definition", "subsection", "paragraph", "point", "number", "letter", "item", "clause"}
SUBJECT_START = re.compile(r"^\s*(?:\d{1,2}\s+)?(?:(?:Anmerkung|ANMERKUNG|Note|NOTE)[^:]{0,30}:\s*)?(?:(?:Ein|Eine|Der|Die|Das|A|An|The)\s+)?$")
SUBJECT_EXCLUDES = re.compile(r"^\s+(?:(?:umfasst|umfassen|erfasst|erfassen)\s+(?:\S+\s+){0,2}?nicht|(?:does|do|shall)\s+not\s+(?:include|cover|comprise))\b", re.I)
DISTINCTION_AFTER = re.compile(r"^\s+(?:(?:ist|sind)\s+(?:kein|keine|keinen)\s+(?!\w*Anwendung)|(?:is|are)\s+not\s+(?:an?|the)\s+)\S", re.I)
PREDICATE_GAP = r"\s+(?:[^\s,;:.]+\s+){0,3}?$"
DEEMING_BEFORE = re.compile(  # "X gelten auch als T", "X also count as T": the term is extended to X
    r"(?:\b(?:gelten|gilt)\s+(?:\w+\s+){0,3}?(?:auch|ebenfalls|ferner)\s+als|\b(?:also|likewise)\s+(?:count|counts|qualify|qualifies)\s+as(?:\s+an?)?|"
    r"\b(?:are|is|shall\s+be)\s+also\s+(?:considered|deemed|regarded|treated)\s+(?:as|to\s+be)(?:\s+an?)?)" + PREDICATE_GAP, re.I)
INCLUSION_BEFORE = re.compile(r"\b(?:zählen|zählt|gehören|gehört)\s+(?:\w+\s+){0,3}?zu\s+(?:den|dem|der)" + PREDICATE_GAP, re.I)
INCLUSION_LIST = re.compile(r"^\s*(?:\d{1,2}\s+)?(?:Eine|Die|An?|The)\s+(?:nicht\s+(?:erschöpfende|abschließende)|non-exhaustive|indicative)\s+"
                            r"(?:Liste|Aufzählung|list)\s+(?:der|von|of)\s+(?:[^\s,;:.]+\s+){0,3}?$", re.I)
INCLUSION_ALS = re.compile(r"(?:^|[.;:]\s*|\d\s+)(?:Als|Zu\s+(?:den|dem|der)|Zum|Zur)\s+(?:[^\s,;:]+\s+){0,3}?$")
INCLUSION_ALS_AFTER = re.compile(r"^\s+(?:gelten|gilt|zählen|zählt|gehören|gehört)\s+(?:\w+\s+){0,2}?(?:auch|ferner|außerdem|ebenfalls|insbesondere)\b")
DEEMING_ALS_AFTER = re.compile(r"^\s+(?:gelten|gilt)\s+(?:\w+\s+){0,2}?(?:auch|ferner|außerdem|ebenfalls)\b")  # "Als T gilt auch …"
INCLUSION_SUBJECT = re.compile(r"^\s+(?:(?:umfasst|umfassen|schließt|schließen)\s+(?:\w+\s+){0,2}?(?:auch|ebenfalls|ferner)|"
                               r"(?:also\s+(?:includes?|covers?|comprises?)|(?:includes?|covers?)\s+also|shall\s+also\s+(?:include|cover)))\b", re.I)
COUNTS_ALSO = re.compile(r"\bzähl(?:t|en)\s+auch\s+(?:\w+\s+){0,2}?mit\b|\b(?:also|likewise)\s+counts?\b(?!\s+as)", re.I)
ANAPHOR = re.compile(rf"\b{semantics.ANAPHOR}\b", re.I)
SUPPLEMENT_BEFORE = re.compile(r"\bBegriff(?:s|es|e)?\s+(?:der|des|die|das|von)?\s*$")
SUPPLEMENT_AFTER = re.compile(r"^\s+(?:bestimmt|richtet)\s+sich\b")
ACCORDINGLY = re.compile(r"\b(?:entsprechend|sinngemäß|accordingly|mutatis\s+mutandis)\b", re.I)
CALCULATION = re.compile(
    r"\b(?:bemisst|bemessen|gemessen|hinzugerechnet|hinzuzurechnen|hinzuzuzählen|angerechnet|anzurechnen|abgezogen|abzuziehen|"
    r"ermittelt|errechnet|berechnet|zu\s+berechnen|ergibt\s+sich|multipliziert|addiert|calculated|computed|measured|added\s+to|"
    r"subtracted|deducted|derived\s+from|determined\s+(?:from|by)|multiplied)\b", re.I)
RESULT = re.compile(
    r"\b(?:sich\s+(?:so\s+)?ergebende|so\s+ermittelte|so\s+berechnete|so\s+bestimmte|[Rr]esulting|so\s+(?:calculated|determined))\s+"
    r"(?:Maß|Wert|Größe|Höhe|Länge|value|figure|measure|quantity)\s+(?:ist|heißt|beträgt|wird\s+(?:als\s+|mit\s+)?|is(?:\s+denoted)?|"
    r"shall\s+be\s+denoted)\s*(?P<sym>[A-ZΑ-Ω](?:_?[A-Za-z0-9]{1,3})?|[a-zα-ω](?:_[A-Za-z0-9]{1,3})?)\s*(?:bezeichnet\s*)?[.;]")
EXTENSION_CUE = re.compile(r"\b(?:auch|ebenfalls|also)\b", re.I)
# "… als ausreichend duktil im Sinne von Nummer 4.1 Buchstabe a": the words before a citation that say where a term applies
CITED_SCOPE = re.compile(r"(?:im\s+Sinne\s+(?:von|des|der)|within\s+the\s+meaning\s+of|for\s+the\s+purposes?\s+of)\s+", re.I)
FORWARD = re.compile(r"\b(?:hereinafter|hereafter|in\s+the\s+following|im\s+Folgenden|nachstehend|nachfolgend)\b", re.I)
SYMBOL_DESCRIPTION_START = re.compile(r"^[\s=:–—-]*(?:(?:ist|is|bezeichnet|means|denotes)\s+)?(?:(?:the|a|an|der|die|das|ein|eine)\s+)?")  # "z is the datum offset"
ARITHMETIC_BEFORE = re.compile(r"(?:[=×·*/+−<>≤≥]|\d\s*/\s*\d+\s+(?:von|of))\s*$")
ARITHMETIC_AFTER = re.compile(r"^\s*[=×·*/+−<>≤≥]")
NUMBER_BEFORE = re.compile(r"\d\s*$")
CITATION_ONLY = re.compile(r"^\s*(?:\d{1,2}\s+)?(?:Siehe|See|Vgl\.|vgl\.|Cf\.|cf\.)\s")
SHARED = re.compile(r"^\s*(?:\d{1,2}\s+)?(?:Alle|Sämtliche|Jede[rs]?|All|Each|Every)\b")
GENERIC = {loose(w) for w in ("Anzahl", "Wert", "Zahl", "Summe", "Menge", "Größe", "number", "value", "amount", "quantity")}
ACTION_HEAD = re.compile(r"(?P<verb>[a-zäöüß]{4,})ung")  # "Bereitstellung": the noun of an action ("bereitstell-")


def participle_of(word: str, verb: str) -> bool:
    """Whether the word is the weak past participle of the verb stem, inflected or not: "bereitgestellte" of "bereitstell",
    "verwendeten" of "verwend"."""
    w = word.casefold()
    w = w if w.endswith("t") else re.sub(r"e[nmrs]?$", "", w)
    if not w.endswith("t"):
        return False
    return any(b == verb or any(b[k:k + 2] == "ge" and b[:k] + b[k + 2:] == verb for k in range(len(b) - 1))
               for b in {w[:-1], w[:-1].removesuffix("e")})


@dataclass(frozen=True)
class _Region:
    root: str | None = None  # None: the whole document
    spans: tuple[tuple[str, int, int], ...] | None = None  # a sentence scope ("im Sinne des Satzes 1")


SUPPLEMENTING = {"extension", "deeming"}


def _supplementing(y: _Def) -> bool:
    return bool(y.flags & SUPPLEMENTING) or y.m.category == "supplementary"


@dataclass
class _Def:
    k: int
    m: model.Definition
    parts: list[tuple[str, int, int]]
    rows: list[tuple[str, int]]
    region: _Region
    symbol: str | None  # the symbol as written (a listed abbreviation's short form: its term is the full form); None: a term
    exact: re.Pattern | None
    seqs: list[tuple[str, ...]]
    noun: bool  # German: a capitalised head, so a lexical mention must be capitalised too
    stem: str  # same-term key (text.stem)
    flags: set[str]
    items: dict[tuple, model.ContextItem] = field(default_factory=dict)
    denoted: set[int] = field(default_factory=set)  # definitions this symbol names


def enrich(d: Document, definitions: list[model.Definition], units: dict[str, str | None], cite: Callable[[Document, str], str | None],
           roles: dict | None = None, equations: list | None = None) -> None:
    """Adds context items, scope status and evidence, exclusion qualifications and resolved internal references to
    the definitions (in place). `roles`: definition id -> (formulas.Equation, "result" | "operand")."""
    if definitions:
        _Context(d, definitions, units, cite, roles or {}, equations or []).run()


class _Context:
    def __init__(self, d: Document, definitions: list[model.Definition], units: dict[str, str | None], cite, roles: dict, equations: list):
        self.d, self.units, self.cite, self.roles, self.equations = d, units, cite, roles, equations
        self.german = d.lang.startswith("de")
        self.ix = Sentences(d)
        self.citations = Citations(d, self.ix)
        self._tokens: dict[str, list[Token]] = {}
        self._index: dict[str, list[tuple[str, int]]] | None = None
        self._mentions: dict[tuple[int, bool], list[tuple[str, int, int]]] = {}
        self._by_element: dict[str, list[tuple[int, int, _Def]]] | None = None
        self._ranks: list[int] | None = None
        self._symbols = Counter(m.term.original for m in definitions if m.kind == "symbol")
        self.defs = [self._def(k, m) for k, m in enumerate(definitions)]
        self.by_id = {x.m.id: x for x in self.defs}
        self.defining: set[tuple[str, int, int]] = {p for x in self.defs for p in x.parts}

    # ── definitions ──────────────────────────────────────────────────────────────────────────────────────────────────
    def _def(self, k: int, m: model.Definition) -> _Def:
        parts = [(p.elementId, p.start, p.end) for p in m.parts if p.row is None]
        rows = [(p.elementId, p.row) for p in m.parts if p.row is not None]
        forms = [f for f in dict.fromkeys([m.term.original, m.term.citationForm or ""]) if f]
        term = m.term.original
        if m.kind == "symbol" and m.category == "alias":  # "CC collection cell" in a list of symbols: usages are of "CC"
            term = next((g.text for g in m.term.designations if g.type == "abbreviation"), term)
        symbol = term if m.kind == "symbol" else None
        exact = None
        seqs: list[tuple[str, ...]] = []
        if symbol or SYMBOL_LIKE.fullmatch(term):
            exact = re.compile(rf"(?<![\w/]){re.escape(term)}(?![\w/])")
            if symbol:  # the quantity a symbol is named for ("Die Haltegüte ζ wird …"): its name is used like a term
                names = [tuple(t.key for t in tokens(g.text)) for g in m.term.designations if g.type == "full_form"]
                seqs = [seq for seq in names if seq and not (len(seq) == 1 and seq[0] in GENERIC)]
        else:
            for form in forms:
                bare = PAREN.sub("", form).strip()
                seq = tuple(t.key for t in tokens(bare))
                if seq:
                    seqs.append(seq)
        head = PAREN.sub("", term).split()[-1:] or [""]
        noun = bool(exact) or not self.german or head[0][:1].isupper()
        return _Def(k, m, parts, rows, self._region(m, parts), symbol, exact, seqs, noun, stem(term), set(m.uncertainty))

    def _region(self, m: model.Definition, parts: list[tuple[str, int, int]]) -> _Region:
        s = m.scope
        if s.kind == "sentence" and s.phrase and parts and (n := re.search(r"\d+", s.phrase)):
            here = self.ix.at(parts[0][0], parts[0][1])
            target = self.ix.numbered(here.unit, int(n.group())) if here else None
            return _Region(spans=target.ranges) if target else _Region(m.provenance.anchorElementId)
        if m.id in self.roles and self._symbols[m.term.original] == 1 and s.governsElementId in self.d.nodes:
            # a symbol the document defines once, for an equation: read with that meaning wherever it is used (lexically);
            # a symbol defined more than once keeps each meaning inside its provision
            top = self.d.top.get(s.governsElementId, "")
            return _Region(top if self.d.type(top) == "annex" else None)
        return _Region(s.governsElementId if s.governsElementId in self.d.nodes else None)

    def governs(self, x: _Def, eid: str, pos: int | None = None) -> bool:
        r = x.region
        if r.spans is not None:
            return any(e == eid and (pos is None or a <= pos < b) for e, a, b in r.spans)
        return r.root is None or self.citations.contains(r.root, eid)

    def own(self, x: _Def, eid: str, pos: int) -> bool:
        return any(e == eid and a <= pos < b for e, a, b in x.parts)

    def own_sentence(self, x: _Def, s: Sentence) -> bool:
        return any(e == pe and a < pb and pa < b for e, a, b in s.ranges for pe, pa, pb in x.parts)

    def defining_sentence(self, s: Sentence) -> bool:
        return any(e == pe and a < pb and pa < b for e, a, b in s.ranges for pe, pa, pb in self.defining)

    def colocated(self, x: _Def, y: _Def) -> bool:
        return any(e == f and a < d and c < b for e, a, b in x.parts for f, c, d in y.parts) or bool(set(x.rows) & set(y.rows))

    def same(self, x: _Def, y: _Def) -> bool:
        if x.symbol or y.symbol:  # symbols are case-sensitive: "R" and "r" are different quantities
            return x.m.term.original == y.m.term.original
        return x.m.term.normalized == y.m.term.normalized or x.stem == y.stem

    # ── mentions ─────────────────────────────────────────────────────────────────────────────────────────────────────
    def tokens(self, eid: str) -> list[Token]:
        if eid not in self._tokens:
            self._tokens[eid] = tokens(self.d.text(eid))
        return self._tokens[eid]

    def index(self) -> dict[str, list[tuple[str, int]]]:
        if self._index is None:
            self._index = {}
            for eid in self.ix.by_element:
                for i, t in enumerate(self.tokens(eid)):
                    self._index.setdefault(t.key, []).append((eid, i))
        return self._index

    def _seq_at(self, eid: str, i: int, seq: tuple[str, ...], case: bool, x: _Def) -> tuple[int, int] | None:
        toks, text = self.tokens(eid), self.d.text(eid)
        if not _keys_at(toks, i, seq) or any(text[toks[i + j - 1].end:toks[i + j].start].strip() for j in range(1, len(seq))):
            return None  # other words, or punctuation between them
        if case and self.german and x.noun and not toks[i + len(seq) - 1].upper:
            return None
        if case and not self.german and x.m.term.original[:1].islower() and toks[i].upper and i > 0 \
                and i + len(seq) < len(toks) and toks[i + len(seq)].upper and not text[toks[i - 1].end:toks[i].start].strip(" ").endswith((".", ":")):
            return None  # "A Beacon Coordination Office": a lowercase term written in a Title Case name is part of that name
        return toks[i].start, toks[i + len(seq) - 1].end

    def mentions(self, x: _Def, case: bool = True) -> list[tuple[str, int, int]]:
        """Where the term of `x` occurs in the normative text: (element, start, end)."""
        key = (x.k, case)
        if key not in self._mentions:
            found: set[tuple[str, int, int]] = set()
            if x.exact is not None:
                term = x.m.term.original
                for eid in self.ix.by_element:
                    if term in self.d.text(eid):
                        found.update((eid, m.start(), m.end()) for m in x.exact.finditer(self.d.text(eid)))
            elif not case or x.noun:
                index = self.index()
                for seq in x.seqs:
                    for eid, i in index.get(seq[0], []):
                        if span := self._seq_at(eid, i, seq, case, x):
                            found.add((eid, *span))
            self._mentions[key] = sorted(found, key=lambda m: (self.d.rank[m[0]], m[1]))
        return self._mentions[key]

    def participial(self, x: _Def) -> list[tuple[str, int, int]]:
        """Where the action a term names ("Bereitstellung auf dem Markt") is said of a thing: its complement and the
        participle of its verb ("nicht als auf dem Markt bereitgestellte Betriebsmittel")."""
        words = PAREN.sub("", x.m.term.original).split()
        head = ACTION_HEAD.fullmatch(words[0].casefold()) if self.german and len(words) > 1 else None
        rest = tuple(t.key for t in tokens(" ".join(words[1:]))) if head else ()
        found = []
        for eid, i in self.index().get(rest[0], []) if rest else []:
            toks, text = self.tokens(eid), self.d.text(eid)
            if (span := self._seq_at(eid, i, rest, False, x)) and i + len(rest) < len(toks):
                verb = toks[i + len(rest)]
                if not text[span[1]:verb.start].strip() and participle_of(text[verb.start:verb.end], head["verb"]):  # type: ignore[index]
                    found.append((eid, span[0], verb.end))
        return found

    def inside_longer(self, x: _Def, eid: str, a: int, b: int) -> bool:
        """Whether a mention of `x` is part of a longer mention of another term ("beacon" in "beacon networks")."""
        if self._by_element is None:
            self._by_element = {}
            for y in self.defs:
                if not y.symbol and y.noun:
                    for e, s, t in self.mentions(y):
                        self._by_element.setdefault(e, []).append((s, t, y))
        return any(y is not x and not self.same(x, y) and s <= a and b <= t and t - s > b - a for s, t, y in self._by_element.get(eid, []))

    def mentioned_in(self, x: _Def, eid: str, a: int, b: int, case: bool = True) -> list[tuple[int, int]]:
        return [(s, e) for f, s, e in self.mentions(x, case) if f == eid and a <= s and e <= b]

    def mentions_in_range(self, eid: str, a: int, b: int, targets: list[_Def],
                          skip: Callable[[int, int, _Def], bool] | None = None) -> list[tuple[int, int, _Def]]:
        """Lexical mentions of the targets inside [a, b) of element `eid`, without those `skip(start, end, target)` rejects;
        a mention inside a longer one of another term is dropped ("unvollständige Maschine" is not also "Maschine")."""
        found = []
        by_first: dict[str, list[tuple[tuple[str, ...], _Def]]] = {}
        for x in targets:
            for seq in x.seqs:
                by_first.setdefault(seq[0], []).append((seq, x))
        toks = self.tokens(eid)
        for i, t in enumerate(toks):
            if t.start < a or t.end > b:
                continue
            for seq, x in by_first.get(t.key, []):
                if (span := self._seq_at(eid, i, seq, True, x)) and span[1] <= b:
                    found.append((span[0], span[1], x))
        for x in targets:
            if x.exact is not None and not x.symbol:
                found += [(m.start(), m.end(), x) for m in x.exact.finditer(self.d.text(eid), a, b)]
        found = [m for m in found if skip is None or not skip(*m)]
        return [m for m in found if not any(o is not m and o[2] is not m[2] and o[0] <= m[0] and m[1] <= o[1] and o[1] - o[0] > m[1] - m[0]
                                            for o in found)]

    # ── items ────────────────────────────────────────────────────────────────────────────────────────────────────────
    def add(self, x: _Def, type_: str, certainty: str, eid: str, start: int | None, end: int | None, sentence: Sentence | None = None,
            key: object = None, **extra) -> None:
        if (type_, key) in x.items:
            return
        text = self.d.text(eid)[start:end] if start is not None else self._row_text(eid, extra.pop("row", None))
        extra.pop("row", None)
        pages = self.d.nodes[eid].get("pages") or []
        x.items[(type_, key)] = model.ContextItem(
            type=type_, certainty=certainty, text=text, elementId=eid, start=start, end=end,
            sentenceId=sentence.sid if sentence else None, citation=self.cite(self.d, eid),
            page=pages[0] if pages and isinstance(pages[0], int) else None, **extra)

    def _row_text(self, eid: str, row: int | None) -> str:
        rows = self.d.nodes[eid].get("rows") or []
        if row is None or row >= len(rows):
            return ""
        return " ".join(str(c).strip() for c in rows[row][:2] if str(c).strip())

    def add_sentence(self, x: _Def, type_: str, certainty: str, s: Sentence, eid: str, **extra) -> None:
        rng = next((r for r in s.ranges if r[0] == eid), s.ranges[0])
        self.add(x, type_, certainty, rng[0], rng[1], rng[2], s, key=(s.key, extra.get("symbol")), **extra)

    # ── run ──────────────────────────────────────────────────────────────────────────────────────────────────────────
    def run(self) -> None:
        for x in self.defs:
            self.references(x)
            self.cited_scope(x)
        for x in self.defs:
            self.meaning(x)
        self.anaphors()
        self.legends()
        for x in self.defs:
            if x.symbol:
                self.symbol(x)
            else:
                self.calculation(x)
            if x.exact is not None:
                self.formulas(x)
        for x in self.defs:
            self.uses(x)
            self.same_term(x)
        self.cited()
        for x in self.defs:
            self.scope(x)
            order = {t: k for k, t in enumerate(get_args(model.ContextType))}
            x.m.context = sorted(x.items.values(), key=lambda i: (order[i.type], self.d.rank.get(i.elementId, 0), i.start or 0))

    # ── meaning-changing context: exclusion, inclusion, distinction, supplementary definition ────────────────────────
    def meaning(self, x: _Def) -> None:
        if x.symbol:  # a symbol through what it stands for ("t = Laufzeit": "Eine angebrochene Laufzeit zählt auch mit")
            description = self.description(x)
            seq = tuple(t.key for t in tokens(description[0])) if description else ()
            words = description[0].split() if description else []
            if not seq or (self.german and not words[-1][:1].isupper()):
                return
            found = sorted({(eid, *span) for eid, i in self.index().get(seq[0], []) if (span := self._seq_at(eid, i, seq, True, x))})
        elif x.noun:
            found = self.mentions(x) + self.participial(x)
        else:
            return
        same_defs = [y for y in self.defs if y is not x and self.same(x, y)]
        if _supplementing(x) and same_defs and self.preferred([x, *same_defs]) is not x:
            return  # "Als Hornanlage gilt auch …": what is said about the term belongs to its definition, not to the supplement
        for eid, a, b in found:
            if self.own(x, eid, a) or not self.governs(x, eid, a) or self.inside_longer(x, eid, a, b):
                continue
            s = self.ix.at(eid, a)
            # the sentence of another definition of the term is not context of this one, except a supplement ("Als T gilt
            # auch …", "T ist auch …"): for the definition it supplements it is a supplementary definition or an inclusion
            if s is None or any(self.own_sentence(y, s) and not _supplementing(y) for y in same_defs):
                continue
            rng = s.range_at(eid, a)
            if rng is None:
                continue
            text = self.d.text(eid)
            before, after = text[rng[1]:a], text[b:rng[2]]
            # "X sind keine T" excludes X from T in the definition's own statement, or when X is T narrowed ("A reading
            # taken by hand is not a reading"); elsewhere it tells another thing apart ("Ein Bericht ist kein Prüfbehälter")
            near = self.statement(eid) == self.statement(x.m.provenance.anchorElementId) or bool(self.mentioned_in(x, eid, rng[1], a))
            kind = self._meaning_kind(before, after, near)
            if kind:
                self.add_sentence(x, kind[0], kind[1], s, eid)

    def statement(self, eid: str) -> str:
        """The unit a statement stands in: its term entry, paragraph, list item or clause."""
        return next((u for u in [eid, *self.d.ancestors(eid)] if self.d.type(u) in STATEMENT_UNITS), self.d.parent.get(eid) or eid)

    def _meaning_kind(self, before: str, after: str, near: bool) -> tuple[str, str] | None:
        if strength := self.exclusion(before, after):
            return ("exclusion" if strength == "strong" or near else "distinction"), "explicit"
        subject = bool(SUBJECT_START.match(before))
        if subject and SUBJECT_EXCLUDES.match(after):
            return "exclusion", "explicit"
        if DEEMING_BEFORE.search(before) or (INCLUSION_ALS.search(before) and DEEMING_ALS_AFTER.match(after)):
            return "supplementary_definition", "explicit"  # a deeming extends the term beyond its definition (semantics.SUPPLEMENTARY)
        if INCLUSION_BEFORE.search(before) or INCLUSION_LIST.match(before) or (INCLUSION_ALS.search(before) and INCLUSION_ALS_AFTER.match(after)) \
                or (subject and INCLUSION_SUBJECT.match(after)) or (COUNTS_ALSO.search(after) and not COUNTS_ALSO.search(before)):
            return "inclusion", "explicit"
        if subject and DISTINCTION_AFTER.match(after):
            return "distinction", "explicit"
        if SUPPLEMENT_BEFORE.search(before) and SUPPLEMENT_AFTER.match(after):
            return "supplementary_definition", "explicit"
        return None

    def exclusion(self, before: str, after: str) -> str | None:
        """"strong" ("gelten nicht als T", "shall not be considered as T") or "weak" ("sind keine T", "is not a T") when the
        sentence says something is not the term; None for applicability and for a negated verb ("ist nicht erforderlich")."""
        m = EXCLUSION_BEFORE.search(before)
        if not m or APPLICABILITY.search(m.group(0)) or (m.group("weak") and PREPOSITIONS.search(m.group("gap"))):
            return None
        rest = AFTER_PREDICATE.match(after)
        if not rest:
            return None
        for word in rest.group("rest").split():
            if word[:1].islower() and (word in AUXILIARY or re.fullmatch(r"ge\w{3,}(?:t|en)|\w+iert|\w{3,}(?:ed|ing)", word)):
                return None
        return "weak" if m.group("weak") else "strong"

    def anaphors(self) -> None:
        """A sentence that refers back by an anaphor ("Hierzu zählen …", "… gehören nicht dazu") right after a sentence of a
        definition, or after an inclusion, exclusion or deeming of it, includes in or excludes from that definition (by
        position)."""
        for s in self.ix.all:
            eid, a, b = s.ranges[0]
            text = self.d.text(eid)[a:b]
            kind = semantics.role(text, "") if ANAPHOR.search(text) else None
            previous = self.ix.neighbour(s, -1)
            if kind not in ("inclusion", "exclusion") or previous is None or previous.unit != s.unit and previous.ranges[-1][0] != eid:
                continue
            for x in self.defs:
                if not x.symbol and not self.own_sentence(x, s) and (self.own_sentence(x, previous) or any(
                        k[0] in ("inclusion", "exclusion", "supplementary_definition") and k[1][0] == previous.key for k in x.items)):
                    self.add_sentence(x, kind, "structural", s, eid)

    def legends(self) -> None:
        """Statements right after a formula legend qualify the symbols they name, by the symbol or by a word of its
        explanation; a statement about all inputs ("Alle Längen in Millimetern") qualifies each of them. Position alone
        is no evidence, and a citation ("Siehe 3.3.") is no qualification."""
        by_formula: dict[str, list[_Def]] = {}
        for x in self.defs:
            if x.symbol and x.m.id in self.roles:
                by_formula.setdefault(self.roles[x.m.id][0].target, []).append(x)
        for symbols in by_formula.values():
            last = max((x.m.provenance.anchorElementId for x in symbols), key=self.d.rank.__getitem__)
            following: list[str] = []
            for sibling in self.d.following_siblings(last):
                if self.d.type(sibling) != "text" or not self.d.text(sibling) or len(following) == 3 \
                        or any(x.m.provenance.anchorElementId == sibling for x in self.defs):
                    break
                following.append(sibling)
            for eid in following:
                for s in self.ix.in_element(eid):
                    text = self.ix.text(s, eid)
                    if CITATION_ONLY.match(text):
                        continue
                    named = [x for x in symbols if (x.exact and x.exact.search(text)) or self.describes(x, text)]
                    for x in named or (symbols if SHARED.match(text) else []):
                        if not any(k[0] in ("inclusion", "exclusion") and k[1][0] == s.key for k in x.items):
                            self.add_sentence(x, "qualification", "explicit" if named else "structural", s, eid)

    def describes(self, x: _Def, text: str) -> bool:
        """Whether the text names what the symbol stands for (a distinctive word of its explanation)."""
        description = self.description(x)
        words = {t.key for t in tokens(description[0]) if len(t.key) >= 4 and t.key not in GENERIC} if description else set()
        return bool(words & {t.key for t in tokens(text)})

    # ── symbols and calculations ─────────────────────────────────────────────────────────────────────────────────────
    def provision(self, eid: str) -> str:
        """The provision a definition stands in: its section, article or term entry, else its top-level division."""
        for x in [eid, *self.d.ancestors(eid)]:
            kind = self.d.type(x)
            if kind in ("section", "article", "definition") or (kind == "clause" and "." not in str(self.d.nodes[x].get("marker") or "").strip(".")):
                return x
        return self.d.top.get(eid, eid)

    def sentences_in(self, root: str) -> list[Sentence]:
        if self._ranks is None:
            self._ranks = [self.d.rank[s.ranges[0][0]] for s in self.ix.all]
        r = self.d.rank[root]
        return self.ix.all[bisect_left(self._ranks, r):bisect_left(self._ranks, r + self.citations.size[root])]

    def calculation(self, x: _Def) -> None:
        if not x.noun or not x.parts:
            return
        provision = self.provision(x.m.provenance.anchorElementId)
        calculated = None
        for s in self.sentences_in(provision):
            if self.defining_sentence(s):
                continue
            hit = next(((e, a) for e, a, b in s.ranges if CALCULATION.search(self.d.text(e)[a:b]) and self.mentioned_in(x, e, a, b)), None)
            if hit and self.governs(x, *hit):
                self.add_sentence(x, "calculation", "candidate", s, hit[0])
                calculated = s
            elif calculated is not None and s.index == calculated.index + 1 and s.unit == calculated.unit \
                    and semantics.COMPLEMENTARY.match(self.d.text(s.ranges[0][0])[s.ranges[0][1]:s.ranges[0][2]].lstrip()):
                self.add_sentence(x, "calculation", "candidate", s, s.ranges[0][0])
                calculated = s
        calculations = [s for s in self.ix.all if ("calculation", (s.key, None)) in x.items]
        first = self.ix.at(*x.parts[0][:2])
        if not calculations or first is None:
            return
        units = {first.unit, *(s.unit for s in calculations)}
        for s in (self.ix.all[i] for unit in units for i in self.ix.by_unit.get(unit, []) if i > first.index):
            eid, a, b = s.ranges[-1]
            if m := RESULT.search(self.d.text(eid)[a:b]):
                symbol = m.group("sym")
                self.add_sentence(x, "result_symbol", "candidate", s, eid, symbol=symbol)
                pattern = re.compile(rf"(?<![\w/]){re.escape(symbol)}(?![\w/])")
                for later in self.sentences_in(provision):
                    if later.index > s.index:
                        self._symbol_usage(x, symbol, pattern, later, set())
                break

    def symbol(self, x: _Def) -> None:
        term = x.symbol or x.m.term.original
        description = self.description(x)
        # denotes: the symbol's description (or its parenthesised name) is a defined term
        denoted: set[int] = set()
        if description:
            seq = tuple(t.key for t in tokens(description[0]))
            for y in self.defs:
                if y is not x and not y.symbol and seq in y.seqs and self.governs(y, x.m.provenance.anchorElementId):
                    eid, a, b = description[1]
                    self.add(x, "denotes", "explicit", eid, a, b, key=y.m.id, targetDefinitionId=y.m.id, row=description[2])
                    denoted.add(y.k)
        for g in x.m.term.designations:  # "Die Lichtausbeute η wird …": the quantity the symbol is named for is a defined term
            if g.type != "full_form" or g.elementId is None:
                continue
            for y in self.defs:
                if y is not x and not y.symbol and tuple(t.key for t in tokens(g.text)) in y.seqs and self.governs(y, x.m.provenance.anchorElementId):
                    self.add(x, "denotes", "explicit", g.elementId, g.start, g.end, key=y.m.id, targetDefinitionId=y.m.id)
                    denoted.add(y.k)
        x.denoted = denoted
        # symbol usage: the symbol in a provision, with arithmetic or a describing word around it
        words = {t.key for t in tokens(description[0])} if description else set()
        same_symbol = [y for y in self.defs if y is x or y.m.term.original == term]  # x and other definitions of the symbol
        for s in self.ix.all:
            eid0 = s.ranges[0][0]
            if self.d.type(eid0) == "formula" or any(self.own_sentence(y, s) for y in same_symbol):
                continue
            if any(y.symbol and y.m.provenance.anchorElementId == eid0 for y in self.defs):
                continue  # a legend line
            self._symbol_usage(x, term, x.exact, s, words, region=True)

    def formulas(self, x: _Def) -> None:
        """The equation the symbol is the result or an operand of (explicit), and other equations of its region that use
        it while no narrower definition of the same symbol governs them (lexical). Symbols are compared case-sensitively."""
        term = x.m.term.original
        own = self.roles.get(x.m.id)
        for eq in self.equations:
            key = ("equation", eq.element, eq.start)
            if own and eq is own[0]:  # the result is also a symbol of its equation
                for type_ in ("formula", "result_symbol") if own[1] == "result" else ("formula",):
                    self.add(x, type_, "explicit", eq.element, eq.start, eq.end, key=key, targetElementId=eq.target, symbol=term)
            elif (term == eq.result or term in eq.operands) and self.closest(term, eq.element, eq.start) is x:
                self.add(x, "formula", "lexical", eq.element, eq.start, eq.end, key=key, targetElementId=eq.target, symbol=term)

    def closest(self, term: str, eid: str, pos: int) -> _Def | None:
        """Of the definitions of a symbol that govern a place, the one with the narrowest region."""
        found = [y for y in self.defs if y.exact is not None and y.m.term.original == term and self.governs(y, eid, pos)]
        return max(found, key=lambda y: 10**6 if y.region.spans is not None else len(self.d.ancestors(y.region.root)) if y.region.root else -1,
                   default=None)

    def _symbol_usage(self, x: _Def, symbol: str, pattern: re.Pattern | None, s: Sentence, words: set[str], region: bool = False) -> None:
        if pattern is None:
            return
        distinctive = len(symbol) > 1 and bool(re.search(r"[\s_/]|\d", symbol))
        for eid, a, b in s.ranges:
            text = self.d.text(eid)
            if symbol not in text[a:b]:
                continue
            for m in pattern.finditer(text, a, b):
                if region and not self.governs(x, eid, m.start()):
                    continue
                before, after = text[max(a, m.start() - 16):m.start()], text[m.end():min(b, m.end() + 16)]
                previous = re.findall(r"[^\W\d_][\w-]*", before)
                ok = distinctive or ARITHMETIC_BEFORE.search(before) or ARITHMETIC_AFTER.match(after) \
                    or (NUMBER_BEFORE.search(before) and symbol not in UNIT_SYMBOLS) or (previous and loose(previous[-1]) in words)
                if ok:
                    self.add_sentence(x, "symbol_usage", "lexical", s, eid, symbol=symbol)
                    return

    def description(self, x: _Def) -> tuple[str, tuple[str, int | None, int | None], int | None] | None:
        """What a symbol stands for: (words, their location, table row): "w Lichte Laufbreite" -> "Lichte Laufbreite",
        "R e/t (Elastizitätsgrenze) bezeichnet …" -> "Elastizitätsgrenze", "v = Vorschub" -> "Vorschub"."""
        term = x.m.term.original
        if x.rows:
            eid, row = x.rows[0]
            text, base = self._row_text(eid, row), None
        elif x.parts:
            eid, start, end = x.parts[0]
            text, base, row = self.d.text(eid)[start:end], start, None
        else:
            return None
        k = text.find(term)
        if k < 0:
            return None
        rest_at = k + len(term)
        rest_at += SYMBOL_DESCRIPTION_START.match(text[rest_at:]).end()  # type: ignore[union-attr]
        if text[rest_at:rest_at + 1] == "(" and (close := text.find(")", rest_at)) > rest_at:
            a, b = rest_at + 1, close
        else:
            m = re.match(r"[^,;(]*?(?=\s+(?:in|bei|bezeichnet|in\s+the)\s|[,;(]|\s*$)", text[rest_at:])
            a, b = rest_at, rest_at + (m.end() if m else 0)
        a, b = trimmed(text, a, b)
        while b > a and text[b - 1] in ".:":
            b -= 1
        if b <= a:
            return None
        location = (eid, base + a, base + b) if base is not None else (eid, None, None)
        return text[a:b], location, row

    # ── relationships between definitions ────────────────────────────────────────────────────────────────────────────
    def definiens(self, x: _Def) -> list[tuple[str, int, int]]:
        """The text whose terms the definition uses: for a designation what it designates (its antecedent; without one,
        for "X (T)" the words before the parenthesis, for "T (X)" its content); for a symbol its own explanation (a
        legend sentence explains several symbols: "dabei ist L die …, A die Sammelfläche …"); else the whole source
        statement, whose inclusions and exclusions use terms too."""
        if x.m.definiens is not None and (x.m.category == "designation" or x.symbol):
            return [(p.elementId, p.start, p.end) for p in x.m.definiens.parts if p.row is None]
        if x.m.kind != "parenthetical" or not x.parts:
            return x.parts
        eid, start, end = x.parts[0]
        text = self.d.text(eid)
        term = x.m.term.original
        k = text.find(term, start, end)
        if k < 0:
            return x.parts
        open_ = text.rfind("(", start, k)
        if open_ != -1 and text.find(")", open_, k) == -1:  # the term inside the parenthesis
            words = list(re.finditer(r"\S+", text[start:open_]))
            close = text.find(")", k)
            clause_end = close != -1 and re.match(r"\s*(?:[.;]|$)", text[close + 1:end])
            previous = words[-1].group() if words else ""
            if (self.german and previous[:1].islower()) or (not self.german and clause_end):
                # "… in einem eigenen, durchgehenden Treppenraum liegen (notwendiger Treppenraum)": the clause defines
                first = max(start, text.rfind(";", start, open_) + 1, text.rfind(":", start, open_) + 1)
                first, last = trimmed(text, first, open_)
                return [(eid, first, last)] if first < last else x.parts
            first = open_  # "die Lampe der Leuchtboje (Signallampe)": the noun phrase before it
            for w in reversed(words[-8:]):
                if w.group().strip(",;:") != w.group() or w.group().casefold() in VERB_STOP:
                    break
                first = start + w.start()
            return [(eid, first, open_)] if first < open_ else x.parts
        after = k + len(term)
        rest = text[after:end].lstrip(" „“”\"'‘’")
        if rest.startswith("("):
            o = text.find("(", after)
            c = text.find(")", o)
            if c > o:
                return [(eid, o + 1, c)]
        return x.parts

    def preferred(self, group: list[_Def]) -> _Def:
        return min(group, key=lambda y: (_supplementing(y), y.m.location != "dedicated", self.d.rank[y.m.provenance.anchorElementId]))

    def uses(self, x: _Def) -> None:
        anchor = x.m.provenance.anchorElementId
        denoted = x.denoted
        candidates = [y for y in self.defs if y is not x and not y.symbol and not self.same(x, y) and not self.colocated(x, y)
                      and y.k not in denoted]
        linkable = [y for y in candidates if y.noun and (y.seqs or y.exact is not None) and self.governs(y, anchor)
                    and not self.circular_genus(x, y)]
        # a named quantity, by its name ("… wenn seine Haltegüte …" uses ζ, "die Haltegüte"); one that names a defined term
        # is used through that term's definition
        linkable += [y for y in self.defs if y is not x and y.symbol and y.seqs and y.k not in denoted and not y.denoted
                     and not self.colocated(x, y) and self.governs(y, anchor)]
        # explicit: a citation in the definition text or table row resolves to the other definition's location
        explicit: dict[int, tuple[str, int | None, int | None, int | None]] = {}
        for eid, a, b in self.definiens(x):
            s = self.ix.at(eid, a)
            for c in self.citations.find(self.d.text(eid)[a:b], eid, a, s.unit if s else None) + self.citations.legal_json(eid, a, b):
                for y in self.linked(c, candidates, [(eid, a, b)], embedded=False):
                    explicit.setdefault(y.k, (eid, c.start, c.end, None))
        for eid, row in x.rows:  # "Leervolumen | Volumen eines Leerbehälters nach 3.4": a row has no offsets
            for c in self.citations.find(self._row_text(eid, row), eid):
                for y in self.linked(c, candidates, [], embedded=False):
                    explicit.setdefault(y.k, (eid, None, None, row))
        for k, (eid, at, until, in_row) in explicit.items():
            y = self.defs[k]
            self.add(x, "uses_definition", "explicit", eid, at, until, key=y.m.id, targetDefinitionId=y.m.id, row=in_row)
        # lexical: the term of a definition whose scope covers this one; of several, the preferred definition
        found: dict[int, tuple[str, int | None, int | None, int | None]] = {}
        own = self.mentions(x)
        for eid, a, b in self.definiens(x):
            def deemed(start: int, end: int, y: _Def, eid: str = eid) -> bool:  # the term's own name uses what defines its
                # head, not what only deems something to be it ("Öffentliche Stellen des Bundes", "… ist sie öffentliche Stelle")
                return y.m.category == "supplementary" and any(f == eid and s <= start and end <= e for f, s, e in own)
            for start, end, y in self.mentions_in_range(eid, a, b, linkable, deemed):
                found.setdefault(y.k, (eid, start, end, None))
        for eid, row in x.rows:
            row_text = self._row_text(eid, row)
            for y in linkable:
                if any(seq and self._seq_in_text(row_text, seq, y) for seq in y.seqs):
                    found.setdefault(y.k, (eid, None, None, row))
        groups: dict[str, list[_Def]] = {}
        for k in found:
            y = self.defs[k]
            groups.setdefault(y.m.term.normalized, []).append(y)
        for group in groups.values():
            y = self.preferred([z for z in self.defs if z.k in found and self.same(z, group[0])] or group)
            if y.k in explicit or any(self.same(y, self.defs[k]) for k in explicit):
                continue
            eid, at, until, in_row = found[y.k]
            self.add(x, "uses_definition", "lexical", eid, at, until, key=y.m.id, targetDefinitionId=y.m.id, row=in_row)

    def circular_genus(self, x: _Def, y: _Def) -> bool:
        """"Bauliche Anlagen sind … hergestellte Anlagen" and "Anlagen sind bauliche Anlagen sowie …": y's term is the head
        of x's term and y is defined through x, its genus: y's defining expression begins with x. The genus word in x
        is then the ordinary word: reading it as y's definition would define x through itself. A y that only names x
        among its alternatives ("… oder unvollständige Maschinen") is not built on x, and x keeps using y."""
        xt, yt = x.m.term.normalized.split(), y.m.term.normalized.split()
        if not yt or len(yt) >= len(xt) or xt[-len(yt):] != yt:
            return False
        if y.m.definiens is None or not y.m.definiens.parts:
            return any(self.mentions_in_range(eid, a, b, [x]) for eid, a, b in self.definiens(y))
        first = y.m.definiens.parts[0]
        if first.row is not None:
            return False
        text = self.d.text(first.elementId)
        return any(len(text[first.start:start].split()) <= 1  # at most an article before it
                   for start, _, _ in self.mentions_in_range(first.elementId, first.start, first.end, [x]))

    def _seq_in_text(self, text: str, seq: tuple[str, ...], y: _Def) -> bool:
        toks = tokens(text)
        return any(_keys_at(toks, i, seq) and (not self.german or not y.noun or toks[i + len(seq) - 1].upper)
                   for i in range(len(toks) - len(seq) + 1))

    def covers(self, t: Target, y: _Def) -> bool:
        if t.sentences is None:
            return any(self.citations.contains(t.element, e) for e, _, _ in y.parts) or any(self.citations.contains(t.element, e) for e, _ in y.rows)
        cited = [s for n in t.sentences if (s := self.ix.numbered(t.element, n))]
        return any(self.own_sentence(y, s) for s in cited)

    def linked(self, c: Citation, candidates: list[_Def], ranges: list[tuple[str, int, int]], embedded: bool) -> list[_Def]:
        """The definitions a citation points to: per cited unit, its one definition, or of several those whose term the
        citing text mentions; with `embedded`, a definition inside an ordinary provision only by its term or its sentence."""
        out: list[_Def] = []
        for t in c.targets:
            covered = [y for y in candidates if self.covers(t, y)]
            if len(covered) > 1 or (embedded and t.sentences is None and covered and covered[0].m.location == "embedded"):
                covered = [y for y in covered if any(self.mentioned_in(y, e, a, b, case=False) for e, a, b in ranges)]
            out += [y for y in covered if y not in out]
        return out

    def same_term(self, x: _Def) -> None:
        """extends: a same-term definition that adds ("auch", "also", deeming); local_redefinition: one that replaces the
        term for a narrower stated scope."""
        others = [y for y in self.defs if y is not x and self.same(x, y) and not y.symbol and not x.symbol]
        if not others:
            return
        cue = self._extension_cue(x)
        if cue or x.flags & {"extension", "deeming"}:
            targets = [y for y in others if not (y.flags & {"extension", "deeming"}) and not self._extension_cue(y)
                       and self.governs(y, x.m.provenance.anchorElementId)]
            if targets:
                y = self.preferred(targets)
                # the sentence that extends, not the meaning it takes from the sentence before ("Andernfalls gelten sie als T")
                meaning = {(p.elementId, p.start, p.end) for p in (x.m.definiens.parts if x.m.definiens else [])}
                own = [p for p in x.parts if p not in meaning] or x.parts
                eid, a, b = cue or (own[0] if own else (x.m.provenance.anchorElementId, None, None))
                self.add(x, "extends", "explicit", eid, a, b, key=y.m.id, targetDefinitionId=y.m.id)
            return
        scope = x.m.scope
        if scope.basis == "text" and scope.kind != "document" and scope.governsElementId:
            broader = [y for y in others if y.region.spans is None and (y.region.root is None or (
                y.region.root != scope.governsElementId and self.citations.contains(y.region.root, scope.governsElementId)))]
            if broader:
                y = self.preferred(broader)
                eid, a, b = self._phrase_location(x) or (x.parts[0] if x.parts else (x.m.provenance.anchorElementId, None, None))
                self.add(x, "local_redefinition", "structural", eid, a, b, key=y.m.id, targetDefinitionId=y.m.id)

    def _extension_cue(self, x: _Def) -> tuple[str, int, int] | None:
        if not x.parts:
            return None
        eid, start, end = x.parts[0]
        text = self.d.text(eid)
        lower = text.casefold()
        for form in [x.m.term.original, x.m.term.citationForm or ""]:
            k = lower.find(form.casefold(), start, end) if form else -1
            if k >= 0:
                window_end = min(end, k + len(form) + 60)
                stop = text.find(".", k + len(form), window_end)
                m = EXTENSION_CUE.search(text, k + len(form), stop if stop != -1 else window_end)
                if m:
                    return eid, m.start(), m.end()
        return None

    def _phrase_location(self, x: _Def) -> tuple[str, int, int] | None:
        phrase = x.m.scope.phrase
        if not phrase:
            return None
        for eid, start, end in x.parts:
            k = self.d.text(eid).find(phrase, start, end)
            if k >= 0:
                return eid, k, k + len(phrase)
        node: str | None = x.m.provenance.anchorElementId  # a list's introductory words: an ancestor or an earlier sibling of one
        while node is not None:
            parent = self.d.parent.get(node)
            for eid in [*self.d.preceding_siblings(node), *([parent] if parent else [])]:
                if (k := self.d.text(eid).find(phrase)) >= 0:
                    return eid, k, k + len(phrase)
            node = parent
        return None

    # ── related provisions ───────────────────────────────────────────────────────────────────────────────────────────
    def cited(self) -> None:
        """cited_by and applies_accordingly: a citation that resolves to the definition's location. A citation of a unit
        with several definitions links only those whose term the citing sentence mentions."""
        for s in self.ix.all:
            if self.defining_sentence(s):  # a citation inside a definition is that definition's uses_definition
                continue
            citing = [(eid, c) for eid, a, b in s.ranges for c in self.citations.find(self.d.text(eid)[a:b], eid, a, s.unit)
                      + self.citations.legal_json(eid, a, b) if c.targets]
            if not citing:
                continue
            accordingly = any(ACCORDINGLY.search(self.d.text(e)[a:b]) for e, a, b in s.ranges)
            for eid, c in citing:
                for x in self.linked(c, self.defs, list(s.ranges), embedded=True):
                    self.add_sentence(x, "applies_accordingly" if accordingly else "cited_by", "explicit", s, eid,
                                      targetElementId=c.targets[0].element if len(c.targets) == 1 else None)

    # ── qualifications, references, scope ────────────────────────────────────────────────────────────────────────────
    def references(self, x: _Def) -> None:
        """The citations in the definition text, one internal reference per cited target ("Artikel 1 Absatz 1 und 2": both
        paragraphs; `citationStatus` says whether every requested target was found, a parent element is never reported in
        place of the targets it contains) and one external reference per cited provision of another instrument, its
        target in canonical form. An inserted definition ("In § 4 der …verordnung wird eingefügt: „…“") refers to the
        provision it is inserted into."""
        found: list[tuple[str, int | None, Citation]] = []
        for eid, a, b in x.parts:
            s = self.ix.at(eid, a)
            found += [(eid, a, c) for c in self.citations.find(self.d.text(eid)[a:b], eid, a, s.unit if s else None)]
        found += [(eid, None, c) for eid, row in x.rows for c in self.citations.find(self._row_text(eid, row), eid)]
        if x.parts:
            found += [(x.parts[0][0], 0, c) for c in self.amended(*x.parts[0][:2])]
        for eid, at, c in found:
            kind = "external" if c.external else "internal"
            end = c.act_end or c.end
            written = self.d.text(eid)[c.start:end] if at is not None else c.text

            def overlaps(r: model.Reference) -> bool:  # the parser's "im Sinne der Buchstaben a" and "Buchstaben a und b"
                return at is not None and r.elementId == eid and r.start is not None and r.end is not None and r.start < end and c.start < r.end

            overlapping = [r for r in x.m.references if r.kind == kind and r.text and (r.text in written or written in r.text or overlaps(r))]
            x.m.references = [r for r in x.m.references if r not in overlapping]
            if spans := [(r.start, r.end) for r in overlapping if overlaps(r) and r.start is not None and r.end is not None]:
                k = min(c.start, *(a for a, _ in spans))
                text = self.d.text(eid)[k:max(end, *(b for _, b in spans))]
            else:
                text = max([written, *(r.text for r in overlapping if written in r.text)], key=len)  # "im Sinne der Nummer 1"
                k = c.start - text.find(written)
                if at is not None and self.d.text(eid)[k:k + len(text)] != text:
                    text, k = written, c.start
            where: dict = {"elementId": eid, "start": k, "end": k + len(text)} if at is not None else {"elementId": eid}
            if c.external:
                x.m.references.append(model.Reference(kind="external", text=text, target=c.target, **where))
                continue
            targets = [t.element for t in c.targets] or [r.targetElementId for r in overlapping if r.targetElementId]  # by the parser
            status = c.status if c.targets else "resolved" if targets else "unresolved"
            if not targets:
                x.m.references.append(model.Reference(kind="internal", text=text, status="unresolved", citationStatus=status, **where))
            for target in dict.fromkeys(targets):
                if not any(r.targetElementId == target and r.text == text for r in x.m.references):
                    x.m.references.append(model.Reference(kind="internal", text=text, targetElementId=target, citationStatus=status,
                                                          status="ambiguous" if status == "ambiguous" else "resolved", **where))

    def amended(self, eid: str, start: int) -> list[Citation]:
        """The external citations of the amending words right before a definition that starts at `start` and is inserted
        into another instrument ("In § 4 der …verordnung wird folgender Satz eingefügt: „…“")."""
        text = self.d.text(eid)
        cue = next((m for m in INSERTED.finditer(text) if m.end() <= start and not text[m.end():start].strip(QUOTES + " ")), None)
        if not cue:
            return []
        s = self.ix.at(eid, cue.start())
        a = s.range_at(eid, cue.start())[1] if s else 0  # type: ignore[index]
        return [c for c in self.citations.find(text[a:cue.start()], eid, a) if c.external]

    def cited_scope(self, x: _Def) -> None:
        """A term without a scope of its own that its wording ties to one provision of the document ("… gilt ein Stahl als
        ausreichend duktil im Sinne von Nummer 4.1 Buchstabe a, wenn …") is defined for that provision: the citation must
        follow the term itself and resolve to exactly one element."""
        if x.m.scope.basis != "default":
            return
        term = x.m.term.original.casefold()
        for r in x.m.references:
            if r.kind != "internal" or r.elementId is None or r.start is None or r.end is None:
                continue
            text = self.d.text(r.elementId)
            lead = next((m for m in CITED_SCOPE.finditer(text, 0, r.start) if m.end() == r.start), None)
            start = lead.start() if lead else r.start if CITED_SCOPE.match(r.text) else None  # the reference may quote the words itself
            same = [q for q in x.m.references if (q.elementId, q.start, q.end) == (r.elementId, r.start, r.end)]
            targets = {q.targetElementId for q in same}
            if start is None or not text[:start].rstrip(QUOTES + " ").casefold().endswith(term) or len(targets) != 1 \
                    or any(q.status != "resolved" for q in same) or r.targetElementId not in self.d.nodes:
                continue
            x.m.scope = model.Scope(kind=UNIT_KINDS.get(self.d.type(r.targetElementId), "paragraph"), governsElementId=r.targetElementId,  # type: ignore[arg-type]
                                    basis="text", phrase=text[start:r.end])
            x.region = self._region(x.m, x.parts)
            return

    def scope(self, x: _Def) -> None:
        s, anchor = x.m.scope, x.m.provenance.anchorElementId
        evidence: list[model.ScopeEvidence] = []
        if s.basis == "text":
            where = self._phrase_location(x)
            evidence.append(model.ScopeEvidence(type="phrase", text=s.phrase, elementId=where[0] if where else None))
            # "Für die Zwecke dieses Anhangs" where the structure has no such annex: stated, but no element to govern
            status = "explicit" if s.kind == "document" or s.governsElementId else "unresolved"
        elif s.basis == "structure":
            unit = s.governsElementId or self.units.get(x.m.id) or self.d.parent.get(anchor)
            title = self.d.title(unit) if unit in self.d.nodes else ""
            evidence.append(model.ScopeEvidence(type="structure", text=title or None, elementId=unit if unit in self.d.nodes else None))
            status = "inferred"
        else:
            provision = self.provision(anchor)
            outside = [m for m in self.mentions(x, case=False) if not self.citations.contains(provision, m[0])]
            sentences = {self.ix.at(e, a).key for e, a, _ in outside if self.ix.at(e, a)}  # type: ignore[union-attr]
            if sentences:
                evidence.append(model.ScopeEvidence(type="used_outside", elementId=outside[0][0], count=len(sentences)))
            forward = next((m for e, a, b in x.parts if (m := FORWARD.search(self.d.text(e), a, b))), None)
            if forward:
                evidence.append(model.ScopeEvidence(type="forward_reference", text=forward.group(0)))
            local = self._depends_on_local(x)
            evidence += [model.ScopeEvidence(type="depends_on_local", targetDefinitionId=y.m.id) for y in local]
            # use of the term elsewhere is recorded but proves nothing about where the definition applies
            status = "inferred" if forward and not local else "unresolved"
        evidence += [model.ScopeEvidence(type="same_term", targetDefinitionId=y.m.id) for y in self.defs if y is not x and self.same(x, y)
                     and x.m.scope.basis == "default"]
        s.status, s.evidence = status, evidence  # type: ignore[assignment]

    def _depends_on_local(self, x: _Def) -> list[_Def]:
        """Terms the definition text uses that are defined only for a narrower stated scope that does not cover it."""
        anchor = x.m.provenance.anchorElementId
        narrow = [y for y in self.defs if y is not x and not y.symbol and y.m.scope.basis == "text" and y.m.scope.kind != "document"
                  and not self.governs(y, anchor) and not self.same(x, y)]
        out = []
        for y in narrow:
            explicit = x.items.get(("uses_definition", y.m.id))
            if (explicit and explicit.certainty == "explicit") or any(self.governs(z, anchor) for z in self.defs if z is not y and self.same(y, z)):
                continue
            if any(self.mentions_in_range(eid, a, b, [y]) for eid, a, b in x.parts):
                out.append(y)
        return out
