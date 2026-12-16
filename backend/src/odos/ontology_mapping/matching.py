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
4. structural: a superclass named in the defining expression (genus), the class a property belongs to named in the
   definition, a symbol definition and a property;
5. semantic (optional, off by default): a pluggable scorer; see Documentation/ontology-mapping.md for the evaluation.

The matcher proposes; it never decides. It never suggests `skos:exactMatch`: equal names are evidence for a close
match, not proof of equivalence. A definition without a candidate above `CANDIDATE_THRESHOLD` is left unmapped.
"""

from __future__ import annotations

import math
import re
from collections import defaultdict
from collections.abc import Iterable
from dataclasses import dataclass, field
from typing import Protocol

from odos.ontology_mapping import text as tx
from odos.ontology_mapping.model import Candidate, Evidence, Ontology, OntologyTerm, Suggestion

MATCHER_VERSION = "1.2.1"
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


def _target(term: OntologyTerm) -> _Target:
    names: list[_Name] = []
    local = term.localName.split("/")[-1]
    for field_, value in [("label", term.label), *(("label", l.value) for l in term.labels), ("local_name", local),
                          *(("synonym", s) for s in term.synonyms)]:
        if (n := _name(field_, value)) and all(n.key != m.key or n.field != m.field for m in names):
            names.append(n)
    leads = [n for p, names in documented_names(term.description) if (n := _name(LEAD if names else GLOSS, p))]
    introduction = " ".join(re.split(r"[;:]|\.\s", _PAREN.sub(" ", term.description or ""), maxsplit=1)[0].split())
    return _Target(term, names, leads, tx.tokens(tx.expand_ellipsis(term.description or "")), introduction=introduction)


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
    """The symbol a symbol definition defines, unless it reads like a function word ("a", "in")."""
    symbol = re.sub(r"[\s_]+", "", ((definition.get("term") or {}).get("original") or "").strip())  # "R e/t" is Re/t
    if definition.get("category") != "symbol" or not (1 <= len(symbol) <= 8) or tx.fold(symbol) in tx.STOPWORDS:
        return None
    return symbol


def _introduces(introduction: str, symbol: str) -> bool:
    """"Free distance g to the obstacle": the description introduces its quantity with the symbol, written as in the
    definition (case matters: "h" is not "H"), after a word (not a number: "5 m" is a unit) and as a word of its own."""
    written = r"[\s_]?".join(re.escape(c) for c in symbol)  # a subscript may be written with a space or an underscore
    return bool(re.search(rf"(?<=[^\W\d_][^\W\d_]\s){written}(?=[\s,)]|\.?$)", introduction))


def _definiens(definition: dict) -> str:
    return ((definition.get("definiens") or {}).get("text") or definition.get("text") or "").strip()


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


def _head(subject: _Name, obj: _Name) -> str | None:
    """'narrower' when the object's name ends with the subject's (a compound or phrase head: Schulgebäude, school
    building for Gebäude, building), 'broader' in the reverse case."""
    def ends(longer: _Name, shorter: _Name) -> bool:
        if len(shorter.key) < 4:
            return False
        if len(longer.tokens) > len(shorter.tokens) and longer.tokens[-len(shorter.tokens):] == shorter.tokens:
            return True
        if any(shorter.key.endswith(d) and len(shorter.key) <= len(d) + 1 for d in _DERIVATION):
            return False  # "rung" at the end of "Umwehrung" is one letter and the ending "-ung", not the word "rung"
        return len(longer.key) >= len(shorter.key) + 3 and longer.key.endswith(shorter.key)
    if ends(obj, subject):
        return "narrower"
    if ends(subject, obj):
        return "broader"
    return None


class Matcher:
    """Index an ontology once, then rank candidates for any number of definitions."""

    def __init__(self, ontology: Ontology, semantic: SemanticScorer | None = None):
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
        # labels that several properties share (`width` on Room and Door): the name alone cannot tell them apart
        label_owners: dict[str, set[str]] = defaultdict(set)
        for t in self.targets:
            if t.term.kind == "property":
                label_owners[tx.key(t.term.localName.split("/")[-1])].add(t.term.owner or "")
        self.shared_labels = {k for k, owners in label_owners.items() if len(owners) > 1}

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

    def suggest(self, definition: dict, defined: tuple[tuple[str, ...], ...] = ()) -> Suggestion:
        """`defined`: the token runs of the other terms the document defines (`suggest_all`). A description that uses a
        longer one of them ("unvollständige Maschine") does not use this term ("Maschine") there."""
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
        scored: list[tuple[float, str, list[Evidence], str]] = []
        for term_id in sorted(self._blocked(names, definiens_tokens, symbol)):
            target = self.by_id[term_id]
            evidence, primary, predicate = self._primary(names, target, symbol, defined)
            cos = _cosine(definition_vector, target.vector)
            shared = [t for t in definition_vector if t in target.vector and len(t) >= 4]
            if cos >= 0.2:
                evidence.append(Evidence(stage="description", measure="tfidf_cosine(definition text, label + description)",
                                         score=round(cos, 4), subjectField="definition_text", objectField="description"))
                if primary == 0 and cos >= 0.3 and len(shared) >= 2:  # the texts alone: weak, never more than related
                    primary, predicate = round(min(0.6, cos * 0.8), 4), "skos:relatedMatch"
            if primary == 0:
                continue
            boost = self._structural(target, definiens_tokens, names, has_symbol, evidence)
            if cos >= 0.2:
                boost += min(0.05, cos * 0.1)
            score = round(min(1.0, primary + boost), 4)
            if score >= CANDIDATE_THRESHOLD:
                scored.append((score, term_id, evidence, predicate))
        scored = self._relations(scored)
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
        return Suggestion(definitionId=definition["id"], term=term_label, status="candidates" if candidates else "no_match",
                          candidates=candidates, warnings=sorted(warnings))

    def _primary(self, names: list[_Name], target: _Target, symbol: str | None = None,
                 defined: tuple[tuple[str, ...], ...] = ()) -> tuple[list[Evidence], float, str]:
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
                if sim >= FUZZY_MIN:
                    add("fuzzy", "max(token_dice, char_trigram_dice)", 0.85 * sim, s, o,
                        "skos:closeMatch" if sim >= 0.85 else "skos:relatedMatch")
                if not meaning and (head := _head(s, o)):
                    add("fuzzy", "compound_or_phrase_head", 0.72, s, o, "skos:narrowMatch" if head == "narrower" else "skos:broadMatch",
                        f"the ontology name is {head} than the term")
            for o in target.leads:
                if s.key == o.key:
                    add("synonym", "documented_name_equality", 0.9, s, o, "skos:closeMatch",
                        "the description names the term as a designation of this ontology term")
                    continue
                sim = max(tx.dice(set(s.tokens), set(o.tokens)), tx.dice(s.grams, o.grams))
                if sim >= 0.85:
                    add("synonym", "documented_name_similarity", 0.8 * sim, s, o, "skos:closeMatch")
                elif not meaning and (head := _head(s, o)):
                    add("synonym", "documented_name_head", 0.68, s, o, "skos:narrowMatch" if head == "narrower" else "skos:broadMatch",
                        f"the documented name is {head} than the term")
            if any(e.stage == "synonym" and e.subjectField == s.field for e in evidence) or (meaning and len(s.tokens) < 2):
                continue
            # a longer term of the same document that contains this one: where the description uses it, it names that term
            longer = tuple(d for d in defined if len(d) > len(s.tokens) and tx.contains_phrase(d, s.tokens))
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
    matcher = Matcher(ontology, semantic)
    defined = tuple(sorted({n.tokens for d in definitions for n in _subject_names(d) if n.field != "symbol_meaning" and len(n.tokens) > 1}))
    return [matcher.suggest(d, defined) for d in definitions]
