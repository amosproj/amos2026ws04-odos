"""Staged, deterministic candidate generation: which ontology terms may correspond to each legal definition.

Stages (each adds evidence; the score is the strongest primary evidence plus small structural support):
1. lexical: the term (or its nominative form or an alias) and a label, local name or explicit synonym have the same
   normalized key (case, umlauts, accents, camelCase/snake_case and light German/English inflection removed);
2. fuzzy: token Dice and character-trigram Dice of the same names, and a compound or phrase head (`Schulgebäude` and
   `school building` end with `Gebäude` / `building`: the ontology term is narrower);
3. synonym and description: the names an ontology documents in its comments (`Treppenraum / Treppenhaus: ...`,
   parenthesised terms) and the term as a phrase of the description (not inside a longer term the same document
   defines); the definition text and the description compared by TF-IDF cosine (support only). A symbol definition is
   compared by the quantity it stands for (`w`: "lichte Laufbreite") and by the symbol a description introduces its
   quantity with ("Clear width w ...");
   meaning: the definition text and the description in the same language, compared without the names (`_fits`). It finds
   the same concept under another label, and it is what a name match is checked against: when another ontology term
   fits the definition clearly better, or the description denies what the definition states, the equal name is a
   homonym, the candidate loses its lead and nothing is accepted automatically;
4. structural: a superclass named in the defining expression (genus), the class a property belongs to named in the
   definition, a symbol definition and a property;
5. semantic (optional, off by default): a pluggable scorer; see Documentation/ontology-mapping.md for the evaluation.

The matcher proposes; it never decides. It never suggests `skos:exactMatch`: equal names are evidence for a close
match, not proof of equivalence. A definition without a candidate above `CANDIDATE_THRESHOLD` is left unmapped.
"""

from __future__ import annotations

import math
import re
from collections import Counter, defaultdict
from collections.abc import Iterable
from dataclasses import dataclass, field
from typing import Protocol

from odos.ontology_mapping import text as tx
from odos.ontology_mapping.model import Candidate, Evidence, Ontology, OntologyTerm, Suggestion

MATCHER_VERSION = "1.3.3"
INFLECTION_PREFIX = 5
CANDIDATE_THRESHOLD = 0.55
MAX_CANDIDATES = 5
AMBIGUITY_MARGIN = 0.03
FUZZY_MIN = 0.72
STRUCTURAL_BOOST = 0.08
_LEAD_SPLIT = re.compile(r"\s*(?:/|,|;|\bor\b|\boder\b|\bbzw\.)\s*", re.I)
_PAREN = re.compile(r"\(([^()]{2,80})\)")
_ARTICLE = re.compile(r"^(?:der|die|das|den|dem|ein|eine|einen|the|an?)\s+", re.I)
# endings that derive a noun from another word: the letters before them are no word of their own ("Umwehr-ung")
_DERIVATION = ("ung", "heit", "keit", "schaft", "tion", "taet", "nis")
SYMBOL_IN_DESCRIPTION = 0.62
CONCEPT_NAMED = 0.62
# meaning: weighted cosine of the content words of definition and description, over all their words
FIT_MIN = 0.25  # the texts say something alike
FIT_CLOSE = 0.6  # they say nearly the same
FIT_LEAD = 0.15  # another term fits clearly better than this one
FIT_SHARED_WORDS = 3
SUPPORT_WORDS = 3  # one or two everyday words in common ("person", "work") are no sign that two things of the same name are the same
HOMONYM_FACTOR = 0.6
NAME_ONLY = 0.85  # what is left of the score of an equal name when nothing else says that both mean the same
# an ontology that models the document's own terms: at least this many of its classes, and half of them, bear their names
MODELLED_CLASSES = 10
# evidence that places a candidate where the definition places the term
CONTEXT_MEASURES = ("superclass_named_in_definiens", "owner_class_named_in_definition", "symbol_in_description")
# "Also called: a, b." / "Auch: a, b.": the usual way of a comment to give alternative names
ALSO_CALLED = re.compile(r"\b(?:also (?:called|known as|referred to as)|synonyms?|auch(?: genannt| bekannt als| bezeichnet als)?|synonyme?)\s*:\s*"
                         r"([^.|]+)[.|]?", re.I)
# "Datum des Inverkehrbringens", "Durchgang in einer Umwehrung", "conformity based on internal control": the name ends with
# the term, but its head is the noun before the article or preposition
_NOT_THE_HEAD = re.compile(r"\b(?:des|der|dem|den|eine[rsmn]?|von|vom|zur?m?|für|i[nm]|a[nm]|auf|bei|mit|of|for|from|to|in|on|at|by|with|the|an?)\s+$", re.I)
# "§ 2 Abs. 5", "Artikel 3 (1) 9.", "Article 3(1), point (9)": where a text says it comes from
_PROVISION = re.compile(r"(?:§|\bArt(?:ikel|icle|\.)?)\s*(\d+[a-z]?)((?:[\s,.()]*(?:\b(?:Abs(?:atz)?|Nr|Nummer|Satz|paragraph|para|point|No)\b)?[\s,.()]*\d+[a-z]?\b)*)", re.I)
_LACKS = re.compile(r"\b(?:ohne|without|kein\w{0,2}|no)\s+(?:[^\W\d_]+\s+)?([^\W\d_]{5,})", re.I)


class SemanticScorer(Protocol):
    """Optional stage 5: similarity in [0, 1] of a definition (term and text) and an ontology term (names and
    description)."""

    name: str

    def similarities(self, subjects: list[str], objects: list[str]) -> list[list[float]]: ...


@dataclass
class _Name:
    field: str
    text: str
    key: str
    tokens: tuple[str, ...]
    grams: frozenset[str]


def _name(field_: str, value: str) -> _Name | None:
    value = (value or "").strip()
    if not value or not tx.key(value):
        return None
    return _Name(field_, value, tx.key(value), tx.tokens(value), tx.trigrams(value))


HEAD_PREDICATE = {"narrower": "skos:narrowMatch", "broader": "skos:broadMatch", "of": "skos:relatedMatch"}
HEAD_SCORE = {"narrower": 0.72, "broader": 0.72, "of": 0.66}
HEAD_DETAIL = {"narrower": "the {} is narrower than the term", "broader": "the {} is broader than the term",
               "of": "the longer of the term and the {} names something of the other"}
GLOSS_LEAD_WORDS = 4  # a parenthesis after more words than this glosses a word of the explanation
LEAD, GLOSS = "description_lead_term", "description_gloss"  # a documented name of the term / a gloss of a word of its explanation


def documented_names(description: str | None) -> list[tuple[str, bool]]:
    """Names a description gives before its explanation (`Treppenraum / Treppenhaus (MBO § 35): ...`) and in
    parentheses (`... (notwendige Treppe)`): short phrases without digits or section signs, each with whether it names
    the term itself. A parenthesis in the head or right after the description's first words names the term
    (`Ancillary building (Nebengebäude) ...`); one later in the explanation glosses a word of it (`building without
    habitable rooms (Aufenthaltsräume)`, `Kind of storey: basement (Kellergeschoss)`): it names that word, not the term."""
    if not description:
        return []
    description = tx.expand_ellipsis(description)
    out: list[tuple[str, bool]] = []
    head = description.split(":", 1)[0] if ":" in description[:160] else ""
    out += [(p, True) for p in _LEAD_SPLIT.split(_PAREN.sub(" ", head))]
    for m in _PAREN.finditer(description):
        before = _PAREN.sub(" ", description[:m.start()])
        out.append((m.group(1), m.start() < len(head) or (not head and len(before.split()) <= GLOSS_LEAD_WORDS)))
    seen, result = set(), []
    for phrase, names in out:
        phrase = phrase.strip(" .\"'„“”")
        words = phrase.split()
        if not (1 <= len(words) <= 5) or re.search(r"[\d§]", phrase) or phrase.casefold() in seen:
            continue
        seen.add(phrase.casefold())
        result.append((phrase, names))
    return result


def lead_terms(description: str | None) -> list[str]:
    """Every documented name and gloss of a description (`documented_names`), in order."""
    return [p for p, _ in documented_names(description)]


@dataclass
class _Target:
    term: OntologyTerm
    names: list[_Name]
    leads: list[_Name]
    description_tokens: tuple[str, ...]
    vector: dict[str, float] = field(default_factory=dict)
    introduction: str = ""  # the first statement of the description, without its parentheses
    meanings: list[_Meaning] = field(default_factory=list)  # one per language, without the alternative names


@dataclass(frozen=True)
class _Meaning:
    """What a text says, for comparing it with another one of the same language."""

    language: str | None
    tokens: tuple[str, ...]
    denied: frozenset[str]  # what it says is absent: "fensterlos", "unheated", "ohne Barriere"

    def comparable(self, others: list[_Meaning]) -> list[_Meaning]:
        """Those that say something in the same language."""
        return [o for o in others if o.tokens and (o.language is None or o.language == self.language)]


def _meaning(text: str, language: str | None = None) -> _Meaning:
    words = tx.expand_ellipsis(text)
    denied = {t for m in _LACKS.finditer(words) for t in tx.tokens(m.group(1))}
    return _Meaning((language or "")[:2].lower() or tx.language(words), tx.tokens(words), frozenset(denied | tx.privatives(words)))


def _contradicts(a: _Meaning, b: _Meaning) -> str | None:
    """A word that one text denies and the other states ("lehnenlose Bank" / "Bank mit einer Lehne")."""
    for one, other in ((a, b), (b, a)):
        for word in sorted(one.denied - other.denied):
            if word in other.tokens:
                return word
    return None


def _target(term: OntologyTerm) -> _Target:
    names: list[_Name] = []
    local = term.localName.split("/")[-1]
    for field_, value in [("label", term.label), *(("label", l.value) for l in term.labels), ("local_name", local),
                          *(("synonym", s) for s in term.synonyms)]:
        if (n := _name(field_, value)) and all(n.key != m.key or n.field != m.field for m in names):
            names.append(n)
    parts = [(d.value, d.lang) for d in term.descriptions] or ([(term.description, None)] if term.description else [])
    also = [a.strip(" .\"'„“”") for value, _ in parts for m in ALSO_CALLED.finditer(value) for a in _LEAD_SPLIT.split(m.group(1))]
    explained = [(ALSO_CALLED.sub(" ", value).strip(), lang) for value, lang in parts]
    documented = [x for value, _ in explained for x in documented_names(value)] + [(a, True) for a in also if len(a.split()) <= 5]
    leads = [n for p, names in documented if (n := _name(LEAD if names else GLOSS, p))]
    introduction = " ".join(re.split(r"[;:]|\.\s", _PAREN.sub(" ", term.description or ""), maxsplit=1)[0].split())
    return _Target(term, names, leads, tx.tokens(tx.expand_ellipsis(term.description or "")), introduction=introduction,
                   meanings=[_meaning(value, lang) for value, lang in explained])


def _subject_names(definition: dict) -> list[_Name]:
    term = definition.get("term") or {}
    values = [("term", term.get("original")), ("citation_form", term.get("citationForm"))]
    values += [("alias", a) for a in term.get("aliases") or []]
    symbols = {d.get("text") for d in term.get("designations") or [] if d.get("type") == "symbol"}
    out: list[_Name] = []
    for field_, value in values:
        if not isinstance(value, str) or value in symbols or len(value.strip()) < 3:
            continue
        if (n := _name(field_, value)) and all(n.key != m.key for m in out):
            out.append(n)
    if definition.get("category") == "symbol":
        # "w: lichte Laufbreite": a symbol has no name of its own, the quantity it stands for has (a short phrase)
        meaning = _ARTICLE.sub("", _definiens(definition))
        if 1 <= len(meaning.split()) <= 8 and (n := _name("symbol_meaning", meaning)) and len(n.key) >= 4 and all(n.key != m.key for m in out):
            out.append(n)
    return out


def _symbol(definition: dict) -> str | None:
    """The symbol a definition introduces ("w: ...", "Nennweite (DN)"), unless it reads like a function word ("a", "in")."""
    term = definition.get("term") or {}
    written = term.get("original") if definition.get("category") == "symbol" else \
        next((d.get("text") for d in term.get("designations") or [] if d.get("type") == "symbol"), None)
    symbol = re.sub(r"[\s_]+", "", (written or "").strip())  # "R e/t" is Re/t
    if not (1 <= len(symbol) <= 8) or tx.fold(symbol) in tx.STOPWORDS:
        return None
    return symbol


def _introduces(introduction: str, symbol: str) -> bool:
    """"Free distance g to the obstacle": the description introduces its quantity with the symbol, written as in the
    definition (case matters: "h" is not "H"), after a word (not a number: "5 m" is a unit) and as a word of its own."""
    written = r"[\s_]?".join(re.escape(c) for c in symbol)  # a subscript may be written with a space or an underscore
    return bool(re.search(rf"(?<=[^\W\d_][^\W\d_]\s){written}(?=[\s,)]|\.?$)", introduction))


def _definiens(definition: dict) -> str:
    return ((definition.get("definiens") or {}).get("text") or definition.get("text") or "").strip()


# "Gleis, das eine Weiche enthält", "a device which is used and maintained": a relative clause, no further members of a list
_CLAUSE = re.compile(r"\b(?:which|that|who|whose|where)\b|,\s*(?:\w+\s+)?(?:der|die|das|dem|den|dessen|deren|welche[mnrs]?)\s[^,;]*\b[a-zäöüß]+$", re.S)
_JOINS = re.compile(r"(?:und|oder|sowie|bzw\.|and|or)$", re.I)
_LISTED = re.compile(r"\s*(?:[,;]|\b(?:und/oder|oder|und|sowie|bzw\.|and/or|or|and)\b)\s*", re.I)


def _named_concepts(definiens: str) -> tuple[list[tuple[str, ...]], str]:
    """The concepts a definition is built from, and how each relates to the term: 'narrower' for the members of a mere
    list ("der Hersteller, der Einführer und der Händler"), 'broader' for the genus it opens with ("Gebäude, die ...")."""
    definiens = definiens.strip(" .")
    parts = [_ARTICLE.sub("", p) for p in _LISTED.split(definiens) if p.strip()]
    if len(parts) > 1 and all(len(p.split()) <= 3 for p in parts) and not _CLAUSE.search(definiens):
        return [t for p in parts if (t := tx.tokens(p))], "narrower"
    opening: list[str] = []
    words = _ARTICLE.sub("", definiens).split()
    for word, following in zip(words, [*words[1:], ""]):
        if tx.fold(word) in tx.STOPWORDS:
            if _JOINS.match(word):
                opening = []  # "ausgediente Satelliten und Raketenstufen, die ...": the first of several things, no genus
            break
        opening.append(word)
        if word.endswith((",", ";", ".", ":")):
            if following and tx.fold(following) not in tx.STOPWORDS:
                opening = []  # "Stühle, Hocker und ...": the first member of a longer list, no genus
            break
    return ([t] if (t := tx.tokens(" ".join(opening))) else []), "broader"


def _tfidf(docs: dict[str, tuple[str, ...]]) -> tuple[dict[str, dict[str, float]], dict[str, float]]:
    df: dict[str, int] = defaultdict(int)
    for toks in docs.values():
        for t in set(toks):
            df[t] += 1
    n = max(len(docs), 1)
    idf = {t: math.log((1 + n) / (1 + c)) + 1 for t, c in df.items()}
    return {k: _vector(v, idf) for k, v in docs.items()}, idf


def _vector(toks: Iterable[str], idf: dict[str, float]) -> dict[str, float]:
    counts: dict[str, float] = defaultdict(float)
    for t in toks:
        if t in idf:
            counts[t] += idf[t]
    norm = math.sqrt(sum(v * v for v in counts.values())) or 1.0
    return {t: v / norm for t, v in counts.items()}


def _cosine(a: dict[str, float], b: dict[str, float]) -> float:
    if len(a) > len(b):
        a, b = b, a
    return sum(v * b.get(t, 0.0) for t, v in a.items())


def _provisions(text: str) -> set[tuple[str, ...]]:
    """The provisions a text cites, as their numbers: "§ 2 Abs. 5" and "Erster Teil § 2 (5)" are both (2, 5). The number of
    a section or an article alone says too little."""
    found = {(m.group(1), *re.findall(r"\d+[a-z]?", m.group(2))) for m in _PROVISION.finditer(text)}
    return {p for p in found if len(p) > 1}


def _other_head(a: _Name, b: _Name) -> bool:
    """"donor milk" and "milk donor": the same words, but the last one, which says what the thing is, differs. Not where a
    preposition turns the order around ("assessment of conformity")."""
    return set(a.tokens) == set(b.tokens) and a.tokens[-1:] != b.tokens[-1:] \
        and all(len(tx.tokens(n.text, keep_stopwords=True)) == len(n.tokens) for n in (a, b))


def _head(subject: _Name, obj: _Name) -> str | None:
    """'narrower' when the object's name ends with the subject's (a compound or phrase head: Schulgebäude, school
    building for Gebäude, building), 'broader' in the reverse case, 'of' when the longer one is something of the shorter
    ("Datum des Inverkehrbringens": a date, no kind of placing on the market)."""
    def complement(longer: _Name, shorter: _Name) -> bool:
        return bool(_NOT_THE_HEAD.search(" ".join(longer.text.split()[:-len(shorter.text.split())]) + " "))

    def ends(longer: _Name, shorter: _Name) -> bool:
        if len(shorter.key) < 4:
            return False
        if len(longer.tokens) > len(shorter.tokens) and longer.tokens[-len(shorter.tokens):] == shorter.tokens:
            return True
        if any(shorter.key.endswith(d) and len(shorter.key) <= len(d) + 1 for d in _DERIVATION):
            return False  # "rung" at the end of "Umwehrung" is one letter and the ending "-ung", not the word "rung"
        return len(longer.key) >= len(shorter.key) + 3 and longer.key.endswith(shorter.key)
    if ends(obj, subject):
        return "of" if complement(obj, subject) else "narrower"
    if ends(subject, obj):
        return "of" if complement(subject, obj) else "broader"
    return None


class Matcher:
    """Index an ontology once, then rank candidates for any number of definitions."""

    def __init__(self, ontology: Ontology, semantic: SemanticScorer | None = None, definitions: Iterable[dict] = ()):
        """`definitions`: all definitions of the document. Each is read in the light of the others (`_support`)."""
        self.ontology = ontology
        self.semantic = semantic
        self.targets = [_target(t) for t in ontology.terms]
        self.by_id = {t.term.id: t for t in self.targets}
        vectors, self.idf = _tfidf({t.term.id: tx.tokens(f"{t.term.label} {t.term.description or ''}") for t in self.targets})
        for t in self.targets:
            t.vector = vectors[t.term.id]
        self.index: dict[str, set[str]] = defaultdict(set)
        for t in self.targets:
            for n in [*t.names, *t.leads]:
                for token in n.tokens:
                    self.index["t:" + token].add(t.term.id)
                for gram in n.grams:
                    self.index["g:" + gram].add(t.term.id)
            for token in t.description_tokens:
                self.index["d:" + token].add(t.term.id)
                if len(token) >= INFLECTION_PREFIX:  # finds an inflected form (Sonderbau for Sonderbauten), scored below
                    self.index["p:" + token[:INFLECTION_PREFIX]].add(t.term.id)
        self.word_owners: dict[str, set[str]] = defaultdict(set)
        for t in self.targets:
            for meaning in t.meanings:
                for word in set(meaning.tokens):
                    self.word_owners[word].add(t.term.id)
        # labels that several properties share (`width` on Room and Door): the name alone cannot tell them apart
        label_owners: dict[str, set[str]] = defaultdict(set)
        for t in self.targets:
            if t.term.kind == "property":
                label_owners[tx.key(t.term.localName.split("/")[-1])].add(t.term.owner or "")
        self.shared_labels = {k for k, owners in label_owners.items() if len(owners) > 1}
        self.children: dict[str, set[str]] = defaultdict(set)
        self.joined: dict[str, set[str]] = defaultdict(set)  # a property, the class it is defined on and the class it leads to
        for t in self.targets:
            for p in t.term.parents:
                self.children[p].add(t.term.id)
            ends = {i for i in (t.term.owner, t.term.range) if i in self.by_id} if t.term.kind == "property" else set()
            for i in ends:
                self.joined[t.term.id].add(i)
                self.joined[i] |= {t.term.id, *ends}
        definitions = list(definitions)
        # the language of the document, for a definition without function words ("Raum in Gebäuden")
        read_as = Counter(spoken for d in definitions if (spoken := tx.language((d.get("definiens") or {}).get("text") or "")))
        self.language = read_as.most_common(1)[0][0] if read_as else None
        subjects = {d["id"]: _subject_names(d) for d in definitions}
        # the longer terms the document defines: a description that uses "unvollständige Maschine" does not use "Maschine" there
        self.defined = tuple(sorted({n.tokens for names in subjects.values() for n in names if n.field != "symbol_meaning" and len(n.tokens) > 1}))
        owners: dict[str, set[str]] = defaultdict(set)
        for ident, names in subjects.items():
            for n in names:
                owners[n.key].add(ident)
        # the definitions whose term an ontology class is named after
        self.named = {t.term.id: found for t in self.targets if t.term.kind in ("class", "concept")
                      and (found := {i for n in [*t.names, *t.leads] if n.field != GLOSS for i in owners.get(n.key, ())})}
        self.modelled = len(self.named) >= max(MODELLED_CLASSES, sum(t.term.kind in ("class", "concept") for t in self.targets) / 2)

    def _near(self, term_id: str) -> set[str]:
        """The terms next to this one: broader and narrower ones, those with the same parent, and those a property joins.
        A parent of more than a quarter of all terms ("Thing", "Asset") says nothing about what its children share."""
        parents = self.by_id[term_id].term.parents
        siblings = {i for p in parents if len(self.children[p]) * 4 <= len(self.targets) for i in self.children[p]}
        return ({*parents, *siblings} | self.children.get(term_id, set()) | self.joined.get(term_id, set())) & set(self.by_id) - {term_id}

    def _blocked(self, names: list[_Name], definiens_tokens: tuple[str, ...], symbol: str | None = None) -> set[str]:
        out: set[str] = {t.term.id for t in self.targets if _introduces(t.introduction, symbol)} if symbol else set()
        for n in names:
            for token in n.tokens:
                out |= self.index.get("t:" + token, set()) | self.index.get("d:" + token, set())
            if len(n.tokens) == 1 and len(n.key) >= 6:  # the only case `term_inflection_in_description` scores
                out |= self.index.get("p:" + n.key[:INFLECTION_PREFIX], set())
            grams: defaultdict[str, int] = defaultdict(int)
            for gram in n.grams:
                for term_id in self.index.get("g:" + gram, ()):
                    grams[term_id] += 1
            out |= {k for k, c in grams.items() if c >= max(2, len(n.grams) // 3)}
        # ties broken by the token itself: with set order alone the choice would depend on the hash seed of the process
        rare = sorted(set(definiens_tokens), key=lambda t: (-self.idf.get(t, 0), t))[:8]
        for token in rare:
            if self.idf.get(token, 0) > 1.5:
                out |= self.index.get("t:" + token, set()) | self.index.get("d:" + token, set())
        return out

    def _weight(self, words: tuple[str, ...]) -> dict[str, float]:
        """Rare words count more; one the ontology never uses counts most, so that a single shared word is no agreement."""
        n = len(self.targets)
        return {w: words.count(w) * (math.log((1 + n) / (1 + len(self.word_owners.get(w, ())))) + 1) for w in set(words)}

    def _fits(self, meaning: _Meaning) -> dict[str, float]:
        """How well each ontology term's description says what the definition says, in [0, 1]; only terms whose texts
        share several content words."""
        words = {w for w in set(meaning.tokens) if len(w) >= 4}
        shared: dict[str, int] = defaultdict(int)
        for w in words:
            for term_id in self.word_owners.get(w, ()):
                shared[term_id] += 1
        a = self._weight(meaning.tokens)
        norm = math.sqrt(sum(v * v for v in a.values()))
        out: dict[str, float] = {}
        for term_id, count in shared.items():
            if count < FIT_SHARED_WORDS:
                continue
            for other in self.by_id[term_id].meanings:
                if len(words & set(other.tokens)) >= FIT_SHARED_WORDS:
                    b = self._weight(other.tokens)
                    fit = sum(v * b.get(w, 0.0) for w, v in a.items()) / (norm * math.sqrt(sum(v * v for v in b.values())))
                    out[term_id] = max(out.get(term_id, 0.0), round(fit, 4))
        return out

    @staticmethod
    def _concept_named(target: _Target, concepts: list[tuple[str, ...]], relation: str) -> _Name | None:
        """The name under which a definition uses this ontology term as its genus or as a member of its list. The genus
        may carry adjectives ("ortsfeste Anlage" for Anlage); a list member is the term itself."""
        return next((n for n in target.names for c in concepts
                     if len(n.key) >= 4 and (c == n.tokens or relation == "broader" and c[-len(n.tokens):] == n.tokens)), None)

    def _descends(self, term_id: str, ancestor: str) -> bool:
        seen, queue = {term_id}, list(self.by_id[term_id].term.parents)
        while queue:
            parent = queue.pop()
            if parent == ancestor:
                return True
            if parent in self.by_id and parent not in seen:
                seen.add(parent)
                queue += self.by_id[parent].term.parents
        return False

    def _concepts(self, words: tuple[str, ...], known: set[str]) -> set[str]:
        """The classes a text names, by their labels in any language, other than with the words known already."""
        return {i for w in set(words) for i in self.index.get("t:" + w, ()) if self.by_id[i].term.kind in ("class", "concept")
                and any(len(n.key) >= 4 and not set(n.tokens) <= known and tx.contains_phrase(words, n.tokens) for n in self.by_id[i].names)}

    def _support(self, term_id: str, definition: dict, meaning: _Meaning, known: set[str]) -> Evidence | None:
        """What besides an equal name says that a definition and an ontology term mean the same, where the words of the
        description cannot tell: there is none, or it is in another language. What can be compared then is what both are
        connected with, which the ontology names in every language it has labels in. None when nothing does."""
        def found(stage, measure: str, concepts: set[str] = frozenset(), detail: str | None = None) -> Evidence:  # type: ignore[assignment]
            return Evidence(stage=stage, measure=measure, score=0.0, matched=", ".join(sorted(self.by_id[i].term.label for i in concepts)[:3]) or None,
                            detail=detail)
        target = self.by_id[term_id]
        in_definition = self._concepts(meaning.tokens, known) - {term_id}
        near = self._near(term_id)
        related = {i for i in in_definition if i in near or self._descends(i, term_id) or self._descends(term_id, i)}
        both = in_definition & self._concepts(target.description_tokens, known)
        defined = {i for i in near if definition["id"] not in self.named.get(i, {definition["id"]})}  # by another term
        if _provisions((definition.get("provenance") or {}).get("citation") or "") & _provisions(target.term.description or ""):
            return found("description", "description_cites_the_provision", detail="the description names the provision the definition is in")
        if related:
            return found("structural", "related_class_named_in_definition", related)
        if len(both) >= 2:
            return found("description", "classes_named_in_both_texts", both)
        if defined:
            return found("structural", "neighbour_defined_by_the_document", defined, "a class next to this one bears the name of another defined term")
        if self.modelled:
            return found("structural", "ontology_models_the_document", detail="most classes of the ontology bear the names of terms the document defines")
        return None

    def _only_a_name(self, candidate: tuple, scored: list, definition: dict, names: list[_Name], meaning: _Meaning, fits: dict[str, float]) -> str | None:
        """The doubt about a candidate that bears the name of the term while nothing else speaks for it, else None. What
        does is added to its evidence, unless it is the words of its description, which are evidence of their own."""
        _, term_id, evidence, _ = candidate

        def known(i: str) -> set[str]:
            return {t for n in [*names, *self.by_id[i].names] for t in n.tokens}

        def shared(i: str) -> set[str]:
            """The words a description has in common with the definition, beyond the names."""
            return {w for o in self.by_id[i].meanings for w in set(meaning.tokens) & set(o.tokens) if len(w) >= 4} - known(i)
        comparable = meaning.comparable(self.by_id[term_id].meanings)
        # "donor" and the class "milk donor" of another branch: when that one has as much in common, the words do not decide
        namesakes = [i for _, i, found, p in scored if p == "skos:narrowMatch" and self.by_id[i].term.kind == "class" and not self._descends(i, term_id)
                     and any(e.measure in ("compound_or_phrase_head", "documented_name_head") for e in found)]
        words = shared(term_id) if comparable else set()
        needed = 1 if all(len(n.tokens) > 1 for n in names) else SUPPORT_WORDS  # "loan agreement" is specific already, "bank" is not
        if len(words) >= needed and len(words) > max((len(shared(i)) for i in namesakes), default=0):
            return None
        if comparable and any(self._descends(term_id, i) for i in fits):
            return None  # what holds for the genus holds here
        support = self._support(term_id, definition, meaning, known(term_id))
        if comparable and not words:  # it says something else: only a statement about this very term can outweigh that
            if support and support.measure in ("description_cites_the_provision", "related_class_named_in_definition"):
                evidence.append(support)
                return None
            return "description_does_not_support_the_name"
        if support:
            evidence.append(support)
        return None if support or any(e.measure in CONTEXT_MEASURES for e in evidence) else "meaning_not_confirmed"

    def _check_meaning(self, scored: list, definition: dict, names: list[_Name], meaning: _Meaning, fits: dict[str, float], warnings: set[str]) -> list:
        """The names propose, the meanings decide the lead. The best candidate stays first only while no text speaks
        against it, and an equal name counts in full only when something besides the name speaks for it."""
        first = max(scored, key=lambda x: x[0], default=None)
        if first is None:
            return scored
        score, term_id, evidence, predicate = first
        comparable = meaning.comparable(self.by_id[term_id].meanings)
        # the genus of the concept and its own properties resemble its definition by nature: they are no rivals
        rivals = [i for i in fits if not self._descends(term_id, i) and self.by_id[i].term.owner != term_id]
        rival = max(rivals, key=lambda i: (fits[i], i), default=term_id)
        denied = next((w for o in comparable if (w := _contradicts(meaning, o))), None)
        better = rival != term_id and fits[rival] >= FIT_MIN and fits[rival] - fits.get(term_id, 0.0) >= FIT_LEAD
        homonym = predicate == "skos:closeMatch" and comparable and better and term_id not in fits
        doubts = {i: self._only_a_name(x, scored, definition, names, meaning, fits) for x in scored
                  if any(e.measure in AUTO_MEASURES for e in x[2]) and (i := x[1])}
        for i in list(doubts):  # a relation to a class is no better founded than the class
            doubts[i] = doubts.get(self.by_id[i].term.range or "") or doubts[i]

        def weakened(x: tuple, factor: float, detail: str, relation: str) -> tuple:
            x[2].append(Evidence(stage="description", measure="name_without_meaning", score=round(x[0] * (factor - 1), 4),
                                 subjectField="definition_text", objectField="description", detail=detail))
            return round(x[0] * factor, 4), x[1], x[2], relation
        out = []
        for x in scored:
            if x is first and homonym:
                x = weakened(x, HOMONYM_FACTOR, f"{self.by_id[rival].term.label} fits the definition better"
                             + (f"; the texts disagree on '{denied}'" if denied else ""), "skos:relatedMatch")
            elif doubts.get(x[1]):
                x = weakened(x, NAME_ONLY, "nothing but the name speaks for this term", x[3])
            out.append(x)
        lead = max(out, key=lambda x: x[0])[1]  # the warnings of a row are read as warnings about its lead
        if lead == term_id:
            warnings.update(w for w, found in (("another_term_fits_the_definition_better", better), ("description_contradicts_definition", denied)) if found)
        elif homonym:
            warnings.add("same_name_has_another_meaning")
        if doubt := doubts.get(lead):
            warnings.add(doubt)
        return [x for x in out if x[0] >= CANDIDATE_THRESHOLD]

    def suggest(self, definition: dict) -> Suggestion:
        names = _subject_names(definition)
        symbol = _symbol(definition)
        definiens = _definiens(definition)
        definiens_tokens = tx.tokens(definiens)
        warnings = _definition_warnings(definition)
        term_label = (definition.get("term") or {}).get("original") or ""
        if not names and not symbol:
            return Suggestion(definitionId=definition["id"], term=term_label, status="no_match", candidates=[],
                              warnings=sorted({*warnings, "term_too_short_for_matching"}))
        has_symbol = definition.get("category") == "symbol" or \
            any(d.get("type") == "symbol" for d in (definition.get("term") or {}).get("designations") or [])
        definition_vector = _vector(definiens_tokens + tuple(t for n in names for t in n.tokens), self.idf)
        meaning = _meaning(definiens, tx.language(definiens) or self.language)
        concepts, relation = _named_concepts(definiens)
        fits = self._fits(meaning)
        scored: list[tuple[float, str, list[Evidence], str]] = []
        for term_id in sorted(self._blocked(names, definiens_tokens, symbol) | {i for i, f in fits.items() if f >= FIT_MIN}
                              | {i for c in concepts for i in self.index.get("t:" + c[-1], ())}):
            target = self.by_id[term_id]
            evidence, primary, predicate = self._primary(names, target, symbol)
            cos = _cosine(definition_vector, target.vector)
            if cos >= 0.2:
                evidence.append(Evidence(stage="description", measure="tfidf_cosine(definition text, label + description)",
                                         score=round(cos, 4), subjectField="definition_text", objectField="description"))
            fit = fits.get(term_id, 0.0)
            if fit >= FIT_MIN:
                evidence.append(Evidence(stage="description", measure="definition_text_similarity", score=fit,
                                         subjectField="definition_text", objectField="description",
                                         detail="definition and description say something alike, whatever the names"))
                if primary < (said := round(0.5 + 0.4 * fit, 4)):
                    primary, predicate = said, "skos:closeMatch" if fit >= FIT_CLOSE else predicate if primary else "skos:relatedMatch"
            if primary == 0 and target.term.kind in ("class", "concept") and (n := self._concept_named(target, concepts, relation)):
                primary, predicate = CONCEPT_NAMED, HEAD_PREDICATE[relation]
                evidence.append(Evidence(stage="structural", measure="listed_in_definition" if relation == "narrower" else "genus_of_definition",
                                         score=CONCEPT_NAMED, subjectField="definition_text", objectField=n.field, matched=n.text))
            if primary == 0:
                continue
            boost = self._structural(target, definiens_tokens, names, has_symbol, evidence)
            if cos >= 0.2:
                boost += min(0.05, cos * 0.1)
            if fit >= FIT_MIN:
                boost += min(0.1, fit * 0.2)
            score = round(min(1.0, primary + boost), 4)
            if score >= CANDIDATE_THRESHOLD:
                scored.append((score, term_id, evidence, predicate))
        scored = self._check_meaning(self._relations(scored), definition, names, meaning, fits, warnings)
        if self.semantic is not None and scored:
            self._semantic(definition, scored)
        # equal scores: the term whose label and description are closer to the definition text first, then by id
        closeness = {i: _cosine(definition_vector, self.by_id[i].vector) for _, i, _, _ in scored}
        scored.sort(key=lambda x: (-x[0], -round(closeness[x[1]], 6), x[1]))
        top = scored[:MAX_CANDIDATES]
        candidates = [Candidate(objectId=i, rank=r + 1, score=s, suggestedPredicate=p, evidence=e)  # type: ignore[arg-type]
                      for r, (s, i, e, p) in enumerate(top)]
        if len(top) > 1 and top[0][0] - top[1][0] <= AMBIGUITY_MARGIN:
            first, second = self.by_id[top[0][1]].term, self.by_id[top[1][1]].term
            related = first.id in second.parents or second.id in first.parents or first.owner == second.id or second.owner == first.id
            warnings.add("several_candidates_score_alike" + ("_in_one_hierarchy" if related else ""))
        for c in candidates[:1]:
            term = self.by_id[c.objectId].term
            if term.kind == "property" and tx.key(term.localName.split("/")[-1]) in self.shared_labels:
                warnings.add("property_name_shared_by_several_classes")
            if self._maybe_another_word(names, self.by_id[c.objectId]) and all(e.measure != "superclass_named_in_definiens" for e in c.evidence):
                warnings.add("names_differ_in_their_ending")
        return Suggestion(definitionId=definition["id"], term=term_label, status="candidates" if candidates else "no_match",
                          candidates=candidates, warnings=sorted(warnings))

    @staticmethod
    def _maybe_another_word(names: list[_Name], target: _Target) -> bool:
        """The names are equal only up to a final "-er", which makes a plural ("Kind", "Kinder") or another word: who does or has
        something ("Verbrauch", "Verbraucher"; "office", "officer")."""
        def person(n: _Name) -> bool:
            return bool(re.search(r"er(?:s|n)?$", tx.fold(n.text)))
        pairs = [(s, o) for s in names for o in (*target.names, *target.leads) if s.key == o.key and o.field != GLOSS]
        return bool(pairs) and all(person(s) != person(o) for s, o in pairs)

    def _primary(self, names: list[_Name], target: _Target, symbol: str | None = None) -> tuple[list[Evidence], float, str]:
        evidence: list[Evidence] = []
        best, predicate = 0.0, "skos:relatedMatch"

        def add(stage, measure, score, s, o, pred, detail=None):
            nonlocal best, predicate
            evidence.append(Evidence(stage=stage, measure=measure, score=round(score, 4), subjectField=s.field, objectField=o.field,
                                     matched=o.text, detail=detail))
            if score > best:
                best, predicate = score, pred

        described = _Name("description", target.term.description or "", "", (), frozenset())
        if symbol and _introduces(target.introduction, symbol):
            add("description", "symbol_in_description", SYMBOL_IN_DESCRIPTION, _Name("symbol", symbol, "", (), frozenset()), described,
                "skos:relatedMatch", "the description introduces its quantity with the symbol; the same letter may stand for another quantity")
        for s in names:
            meaning = s.field == "symbol_meaning"  # a description of the quantity, not a term: its words are no compound head
            for o in target.names:
                if s.key == o.key:
                    add("lexical", "normalized_label_equality", 1.0 if o.field == "label" else 0.95, s, o, "skos:closeMatch")
                    continue
                sim = max(tx.dice(set(s.tokens), set(o.tokens)), tx.dice(s.grams, o.grams))
                if sim >= FUZZY_MIN and not _other_head(s, o):
                    add("fuzzy", "max(token_dice, char_trigram_dice)", 0.85 * sim, s, o,
                        "skos:closeMatch" if sim >= 0.85 else "skos:relatedMatch")
                if not meaning and (head := _head(s, o)):
                    add("fuzzy", "compound_or_phrase_head", HEAD_SCORE[head], s, o, HEAD_PREDICATE[head], HEAD_DETAIL[head].format("ontology name"))
            for o in target.leads:
                if s.key == o.key:
                    add("synonym", "documented_name_equality", 0.9, s, o, "skos:closeMatch",
                        "the description names the term as a designation of this ontology term")
                    continue
                sim = max(tx.dice(set(s.tokens), set(o.tokens)), tx.dice(s.grams, o.grams))
                if sim >= 0.85 and not _other_head(s, o):
                    add("synonym", "documented_name_similarity", 0.8 * sim, s, o, "skos:closeMatch")
                elif not meaning and (head := _head(s, o)):
                    add("synonym", "documented_name_head", HEAD_SCORE[head] - 0.04, s, o, HEAD_PREDICATE[head], HEAD_DETAIL[head].format("documented name"))
            if any(e.stage == "synonym" and e.subjectField == s.field for e in evidence) or (meaning and len(s.tokens) < 2):
                continue
            # a longer term of the same document that contains this one: where the description uses it, it names that term
            longer = tuple(d for d in self.defined if len(d) > len(s.tokens) and tx.contains_phrase(d, s.tokens))
            if len(s.tokens) and tx.names_phrase(target.term.description or "", s.tokens, longer):
                add("description", "term_phrase_in_description", 0.66, s, described, "skos:relatedMatch",
                    "the description uses the term; it may name the term without being it")
            elif len(s.tokens) == 1 and len(s.key) >= 6:
                other = tx.covered(target.description_tokens, longer) if longer else set()
                near = max((tx.dice(s.grams, tx.trigrams(t)) for k, t in enumerate(target.description_tokens) if len(t) >= 5 and k not in other),
                           default=0.0)
                if near >= 0.8:
                    add("description", "term_inflection_in_description", round(0.6 * near + 0.1, 4), s, described,
                        "skos:relatedMatch", "a word of the description is a close variant of the term")
        return evidence, round(best, 4), predicate

    def _structural(self, target: _Target, definiens_tokens: tuple[str, ...], names: list[_Name], has_symbol: bool,
                    evidence: list[Evidence]) -> float:
        boost = 0.0
        ancestors: list[str] = []
        queue = list(target.term.parents)
        while queue and len(ancestors) < 6:
            pid = queue.pop(0)
            if pid in self.by_id and pid not in ancestors:
                ancestors.append(pid)
                queue += self.by_id[pid].term.parents
        for pid in ancestors:
            parent = self.by_id[pid]
            for n in [*parent.names, *parent.leads]:
                if n.tokens and tx.contains_phrase(definiens_tokens, n.tokens):
                    evidence.append(Evidence(stage="structural", measure="superclass_named_in_definiens", score=STRUCTURAL_BOOST,
                                             objectField="parent", matched=n.text, detail=parent.term.curie))
                    boost += STRUCTURAL_BOOST
                    break
            if boost:
                break
        if target.term.owner and target.term.owner in self.by_id:
            owner = self.by_id[target.term.owner]
            subject_tokens = definiens_tokens + tuple(t for n in names for t in n.tokens)
            for n in [*owner.names, *owner.leads]:
                if n.tokens and tx.contains_phrase(subject_tokens, n.tokens):
                    evidence.append(Evidence(stage="structural", measure="owner_class_named_in_definition", score=STRUCTURAL_BOOST,
                                             objectField="owner", matched=n.text, detail=owner.term.curie))
                    boost += STRUCTURAL_BOOST
                    break
        if has_symbol and target.term.kind == "property":
            evidence.append(Evidence(stage="structural", measure="symbol_definition_and_property", score=0.04, objectField="kind"))
            boost += 0.04
        return boost

    def _relations(self, scored: list) -> list:
        """A relation property whose name matches the term points to the class that is the term (`toeboards` ->
        Toeboard): the range class gets the relation's evidence, and the relation itself ranks just below it."""
        by_id = {i: k for k, (_, i, _, _) in enumerate(scored)}
        out = list(scored)
        for score, term_id, evidence, predicate in scored:
            term = self.by_id[term_id].term
            target = self.by_id.get(term.range or "")
            if term.kind != "property" or target is None or target.term.kind not in ("class", "concept"):
                continue
            hint = Evidence(stage="structural", measure="range_of_matching_relation", score=round(score - 0.02, 4),
                            objectField="range", matched=term.label, detail=term.curie)
            k = by_id.get(target.term.id)
            if k is None:
                out.append((round(score - 0.02, 4), target.term.id, [hint], predicate))
                by_id[target.term.id] = len(out) - 1
            elif out[k][0] < score - 0.02:
                out[k] = (round(score - 0.02, 4), out[k][1], [*out[k][2], hint], out[k][3])
            k = by_id[term_id]
            out[k] = (round(max(0.0, out[k][0] - 0.05), 4), term_id,
                      [*out[k][2], Evidence(stage="structural", measure="relation_not_the_thing", score=-0.05, objectField="kind",
                                             detail="a relation to the matching class ranks below that class")], out[k][3])
        return [x for x in out if x[0] >= CANDIDATE_THRESHOLD]

    def _semantic(self, definition: dict, scored: list) -> None:
        assert self.semantic is not None
        subject = f"{(definition.get('term') or {}).get('original', '')}: {_definiens(definition)}"
        objects = [f"{self.by_id[i].term.label}: {self.by_id[i].term.description or ''}" for _, i, _, _ in scored]
        sims = self.semantic.similarities([subject], objects)[0]
        for k, (score, term_id, evidence, predicate) in enumerate(scored):
            sim = float(sims[k])
            evidence.append(Evidence(stage="semantic", measure=self.semantic.name, score=round(sim, 4),
                                     subjectField="term_and_definition", objectField="label_and_description"))
            scored[k] = (round(min(1.0, 0.7 * score + 0.3 * sim), 4), term_id, evidence, predicate)


def _definition_warnings(definition: dict) -> set[str]:
    warnings = set()
    validation = definition.get("validation") or {}
    if validation.get("status") == "ambiguous":
        warnings.add("definition_ambiguous")
    for u in definition.get("uncertainty") or []:
        if u in ("ambiguous_term", "duplicate_term", "missing_definition_text", "external_definition", "scope_default", "deeming", "extension"):
            warnings.add(f"definition_{u}")
    if definition.get("sameTermIds"):
        warnings.add("term_defined_more_than_once")
    scope = definition.get("scope") or {}
    if scope.get("kind") not in (None, "document"):
        warnings.add("definition_scope_limited")
    return warnings


AUTO_MIN_SCORE = 0.9
AUTO_MIN_MARGIN = 0.1
AUTO_MEASURES = ("normalized_label_equality", "documented_name_equality")
# These say where or how a definition is given, not that its meaning is in doubt: the usual scope, a scope limited to a part
# (an annex, a module), a definition that refers to another legal act. A term the name of which equals the ontology term's
# keeps that meaning there. Ambiguity, deeming, extension, a missing text and a term defined twice still go to a person.
AUTO_IGNORED_WARNINGS = frozenset({"definition_scope_default", "definition_scope_limited", "definition_external_definition"})


def auto_acceptable(suggestion: dict, kind: str | None = None, symbol: bool = False) -> dict | None:
    """The candidate a suggestion may be accepted with automatically, else None. Only an unambiguous name match
    qualifies: a clear lead over the runner-up, the name of the definition equal to the ontology term's own label or a
    documented name, no warning about the definition or the term, and never an exact match or a mere association.
    A documented name alone does not qualify for a property unless the definition introduces a symbol: a description
    that mentions the term ("elevation of the local standing surface (lokale Standfläche)") names a quantity of it."""
    candidates = suggestion.get("candidates") or []
    if not candidates or set(suggestion.get("warnings") or []) - AUTO_IGNORED_WARNINGS:
        return None
    first = candidates[0]
    if first["score"] < AUTO_MIN_SCORE or first["suggestedPredicate"] in ("skos:exactMatch", "skos:relatedMatch"):
        return None
    if len(candidates) > 1 and first["score"] - candidates[1]["score"] < AUTO_MIN_MARGIN:
        return None
    # a gloss is a word of the description, not a name of the term: it is offered, never accepted on its own
    names = [e for e in first["evidence"] if e["measure"] in AUTO_MEASURES and e["score"] >= AUTO_MIN_SCORE
             and e["stage"] in ("lexical", "synonym") and e.get("objectField") != GLOSS]
    if not names:
        return None
    if kind in ("property", "enum_value") and not symbol and all(e["stage"] == "synonym" for e in names):
        return None
    return first


def suggest_all(definitions: list[dict], ontology: Ontology, semantic: SemanticScorer | None = None) -> list[Suggestion]:
    matcher = Matcher(ontology, semantic, definitions)
    return [matcher.suggest(d) for d in definitions]
