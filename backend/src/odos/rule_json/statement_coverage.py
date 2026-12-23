"""Statements a cited passage makes and no rule states.

The sentence coverage counts a passage as covered as soon as one record cites it. A passage of several sentences or
clauses can still hold a statement nobody took over: "Labels shall be legible. Pictograms should be preferred." with one
rule about legibility. `unstated` finds such statements: the passage is cited, the statement is worded as a requirement,
a permission or a recommendation, and no record that cites the passage quotes it (`reading`) or says it (`text`, the
labels of its facts). Where the sentences of a document have IDs, a record that names the sentence has decided which one
it states; one that cites the whole paragraph has not. A passage cited by a rule without quotes (written by hand, or by
an early version) is not judged: which of its statements that rule takes is not recorded. What is reported may be
missing; like all coverage it makes an omission visible and decides nothing."""

from __future__ import annotations

import re
from collections import Counter
from collections.abc import Collection

from odos.definitions.text import clauses, sentences
from odos.rule_json import model
from odos.rule_json.fidelity import _roots, norm, quoted_in
from odos.rule_json.source_text import NORMATIVE_WORDING, SourceText

QUOTED = ("modal", "conditions", "exceptions", "exclusions")
SAID = 0.5  # share of the statement's content words a record must say when it does not quote it
MIN_WORDS = 2  # content words; less is a heading or a connecting phrase
# they say that something is demanded, not what: two duties about one object share them and are still two
MODAL_VERB = re.compile(r"(?:müss|muss|dürf|darf|soll|könn|kann)\w{0,5}|werden|shall|should|cannot|must|may|can|will")
# what stands beside it in a quote and tells no statement from another ("darf nur", "ist … zu", "shall not be")
BESIDE = frozenset("ist sind hat haben zu nicht nur auch be is are has have to not only also".split())
FINISHED = re.compile(r"[.;!?…][\])\"“”»’]*\s?(?:\d{1,2}\)|[*¹²³⁴-⁹]+)?$")  # with the mark of a footnote after it


def statements(text: str) -> list[str]:
    """The sentences of a passage, divided at their top-level semicolons."""
    return [text[a:b] for start, end in sentences(text) for a, b in clauses(text, start, end)]


def unfinished(text: str) -> bool:
    """Whether a text ends without the end of a sentence: what stands after it may continue it ("… shall meet the following:")."""
    return not FINISHED.search(text.rstrip())


def _words(text: str) -> set[str]:
    """The content words of a statement, without its modal verb."""
    return {w for w in _roots(text) if not MODAL_VERB.fullmatch(w)}


def _stem(word: str) -> str:
    """The beginning a word shares with its other forms ("prüfen", "geprüft", "Prüfung"; "labelled", "label")."""
    bare = word.removeprefix("ge") if len(word) >= 6 else word
    return bare[:5] if len(bare) > 6 else bare[:4]


def _names(words: set[str], own: set[str]) -> bool:
    """Whether one of `words` is a form of a word in `own`."""
    stems = {_stem(w) for w in own}
    return any(a.startswith(b) or b.startswith(a) for a in map(_stem, words) for b in stems)


def _quotes(record: dict) -> list[str]:
    reading = model.as_dict(record.get("reading"))
    values = [reading.get(k) for k in QUOTED]
    return [q for v in values for q in (v if isinstance(v, list) else [v]) if isinstance(q, str) and q.strip()]


def _telling(quotes: list[str]) -> list[str]:
    """The quotes that tell which statement they are taken from: not a modal verb alone."""
    return [q for q in quotes if any(not MODAL_VERB.fullmatch(w) and w not in BESIDE for w in re.findall(r"\w+", norm(q)))]


def _says(record: dict, facts: dict) -> set[str]:
    """The content words of what a record says: its text, its exceptions and open wording, the labels of its facts."""
    texts = [record.get("text")]
    for node, _ in model.walk({k: v for k, v in record.items() if k not in ("reading", "review", "src")}):
        texts += [node.get(k) for k in ("text", "unresolved", "judgement", "evidence", "action")]
        texts += [(facts.get(node[k]) or {}).get("label") for k in ("fact", "over") if isinstance(node.get(k), str)]
    return set().union(set(), *(_words(t) for t in texts if isinstance(t, str)))


def _passages(source: SourceText, records: list[dict]) -> list[tuple[list[str], dict[str, list[dict]], set[str]]]:
    """What the records cite, passage by passage: its units (the sentences of an element, or an element without
    sentences; a sentence that runs on through list items is a passage of its own), the records that cite each unit, and
    the units a record cites by their own ID."""
    roles = ("primary", "exception", "reference", "definition", "context")
    citing: dict[str, list[dict]] = {}
    exact: set[str] = set()
    for record in records:
        cited = [s for s, _ in model.all_sources(record)]
        for unit in source.units_cited(cited, roles):
            citing.setdefault(unit, []).append(record)
        exact |= {s.sentence for s in cited if s.sentence in source.sentences}
    passages: dict[str, list[str]] = {}
    for unit in citing:
        elements = source.sentence_elements.get(unit, (unit,))
        passages.setdefault(elements[0] if len(elements) == 1 else unit, []).append(unit)
    return [(units, {u: citing[u] for u in units}, exact & set(units)) for units in passages.values()]


def unstated(ruleset: dict, source: SourceText, records: list[dict], continued: Collection[str] = ()) -> list[dict]:
    """[{id, text, category, statement}] for the statements of cited passages that none of `records` (the rules and scopes)
    quotes or says; `id` is the sentence, or the element of a text without sentences. `continued`: the elements whose last
    sentence other elements may complete (the items of a list)."""
    language = (source.language or "").split("-")[0].lower()
    pattern = NORMATIVE_WORDING.get(language)
    if not pattern:
        return []
    facts = model.as_dict(ruleset.get("facts"))
    found = []
    for units, citing, exact in _passages(source, records):
        parts = [(u, part) for u in units if source.category_of(u) == "provision" for part in statements(source.text_of(u))]
        if len(parts) < 2 or any("type" in r and not _quotes(r) for holders in citing.values() for r in holders):
            continue
        said_in = Counter(word for _, part in parts for word in _words(part))
        said = {unit: [(_telling(_quotes(r)), _says(r, facts)) for r in citing[unit]] for unit in units}
        last = {unit: i for i, (unit, _) in enumerate(parts)}
        single = {unit for unit, n in Counter(unit for unit, _ in parts).items() if n == 1}
        for i, (unit, part) in enumerate(parts):
            if unit in exact and unit in single:
                continue  # a rule names this very sentence as its source
            if i == last[unit] and source.element_of(unit) in continued and unfinished(source.text_of(unit)):
                continue  # it opens a list, whose items are looked at on their own
            words, plain = _words(part), norm(part)
            if len(words) < MIN_WORDS or not re.search(pattern, part, re.I):
                continue
            own = {word for word in words if said_in[word] == 1}  # two duties about one object share its name
            if any(any(quoted_in(q, plain) for q in quotes) or len(words & says) >= SAID * len(words) and (not own or _names(own, says))
                   for quotes, says in said[unit]):
                continue
            found.append({"id": unit, "text": part[:240] + ("…" if len(part) > 240 else ""), "category": "provision", "statement": True})
    return found
