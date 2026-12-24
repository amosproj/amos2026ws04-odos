"""Whether two records, each of an extraction of its own, state the same thing.

Two runs name facts differently, draw the line between two rules elsewhere, and miss or add a part. A fact or a sentence
in common therefore proves nothing: one sentence may demand 30 cm indoors and 50 cm outdoors. `compare` answers two
questions about a new record and a previous one.

**Are they about one statement?** `Reading` takes a record apart into its claims: what it demands (or defines), and under
which conditions and exceptions, each with the facts it reads, the words that name them, its limits and values, and whether
it says so or the opposite. `differences` gives what one record claims and another does not:

- a claim is the other one's too when that one reads the same fact with the same limits, or names the same in its words. A
  number, a period or a cited article in both does not make it so: "report within 3 days" does not state "report and record
  within 3 days", nor does "record the inspection" state "inspect";
- two names of which each says something else name two things, also when they differ only in the object or the person the
  record is about, or in a small word: the name of the maker and the name of the importer, before and after use, class A
  and class B;
- it is a difference only when the passage says it: a word or a number that the passage does not have is the choice of a
  run (or its mistake), and no evidence of a second requirement;
- texts count as well: what one text names of the passage and the other text leaves out.

Two records are one statement (`Relation.same`) unless each of them says something the other does not, in the same respect
(what is demanded, when it applies, what it is about) or in their texts. Then they are two statements, or it cannot be told,
and both have to stay.

**Does one of them say all that the other one says?** This is proven and not supposed, because the other one is then left
out. `_Form` writes a record as the single things it demands, each with everything it depends on: conditions, exceptions and
their own exceptions, "all" or "one of", who acts, by when. Every statement of the one has to be among those of the other,
word for word once both use the same names (`_called`). What this comparison does not know makes two records different, never
equal.

Nothing here depends on what else a rule set declares: the answer is the same in every run."""

from __future__ import annotations

import copy
import functools
import itertools
import re
from collections import Counter
from collections.abc import Iterable, Iterator, Sequence
from dataclasses import dataclass, field, replace
from typing import NamedTuple

from odos.llm.extraction.recovery import value_text
from odos.rule_json import model, units
from odos.rule_json.fidelity import SHORT_STOP, STOP, Wording, _plain, _same_word, holds_value
from odos.rule_json.source_text import NUMBER_WORDS, stated_values
from odos.rule_json.statement import key, logic, period, simpler
from odos.rule_json.validate import _matches

DEMAND, CONDITION, SUBJECT, TEXT = "demand", "condition", "subject", "text"
OPPOSITE = {"must_not": "must", "should_not": "should"}
CALCULATION = frozenset({"+", "-", "*", "/", "min", "max", "abs", "sum"})
DETAILS = ("states", "to", "by", "from", "before")  # of an action or evidence, besides its periods
WORD = re.compile(r"[^\W\d_]+")
NUMBER = re.compile(r"(?<![\w.,])\d+(?:[.,]\d+)?")
# words that name nothing, besides those `fidelity` leaves out: "Ausnahmen für …" says no more than "ausgenommen …"
FRAME = frozenset("""wenn sie sich dies auch dann noch nur kein keine keinen keiner muss muessen darf duerfen soll sollen kann koennen
sein werden gilt gelten jeweils wert anzahl vorhanden must shall may can only also then when into than such they them its
value number present
ihm ihn ihnen ihre ihres seines seinem seinen jener jene jenes jenem jenen derjenige diejenige dasjenige denjenigen derselbe
dieselbe dasselbe denselben desselben solches solchem solchen welches welchem welchen wer wem wen wessen deren dessen denen
fuer beim vom ins ans wegen hinsichtlich bezueglich aufgrund mittels anhand dass weil falls sofern soweit wie aber sondern denn
damit indem sowohl jedoch dabei dazu dafuer davon daran darin darauf daraus hierzu hierfuer hiervon hierbei wobei wodurch worin
worden waren habe bereits bzw beziehungsweise
his her our your him who whom whose what how upon via onto but whether were been have does did will here thus therefore however
some own""".split())
# those of them that change what a text says
LEAST, MOST = frozenset("mindestens mehr least more minimum over above ueber ab".split()), frozenset("hoechstens weniger most less maximum under below unter bis".split())
NONE = frozenset("nicht kein keine keinen keiner keines keinem ohne nie not no never without non".split())
SIGNALS = LEAST | MOST | NONE | frozenset("nur alle jede jeder jedes jeden jedem oder vor nach only all each every any or before after until".split())
# small words of which one excludes the other, and prefixes that turn a word round
OPPOSITES = [tuple(frozenset(side.split()) for side in pair) for pair in (
    ("vor before", "nach after"), ("mit with", "ohne without"), ("ein on", "aus off"), ("auf up", "ab down"),
    ("ueber above over", "unter below under"), ("in im innerhalb inside within", "ausserhalb outside out"))]
SMALL = NONE.union(*(side for pair in OPPOSITES for side in pair))
TURNING = frozenset("un nicht non in im ir il dis".split())


# ── words ─────────────────────────────────────────────────────────────────────────────────────────────────────────────
@functools.lru_cache(maxsize=65536)
def words(text: str) -> frozenset[str]:
    return frozenset(w for w in WORD.findall(_plain(text).replace("_", " ")) if w not in STOP and w not in SHORT_STOP and w not in FRAME)


def _digits(number) -> str:
    return f"{float(number):.12g}"


def _numbers(text: str) -> list[str]:
    return [_digits(n.replace(",", ".")) for n in NUMBER.findall(text.replace("_", " "))]


def _signals(text: str) -> frozenset[str]:
    return SIGNALS & {*WORD.findall(_plain(text).replace("_", " "))}


@functools.lru_cache(maxsize=65536)
def _marks(name: str) -> frozenset[str]:
    """What may tell two names apart although `words` leaves it out: small words, single letters, numbers."""
    return frozenset(w for w in WORD.findall(_plain(name).replace("_", " ")) if w in SMALL or len(w) == 1).union(_numbers(name))


def _contrary(one: frozenset, other: frozenset) -> set[str]:
    """The small words of a name or text for which the other one has the opposite: before use, where that one says after."""
    mine, theirs = one - other, other - one
    return {w for pair in OPPOSITES for side, opposite in (pair, pair[::-1]) if opposite & theirs for w in side & mine}


def _opposed(one: frozenset, other: frozenset) -> bool:
    """Whether the marks of two names tell two things: besides opposites, new and not new, class A and class B, zone 1 and
    zone 2. A letter or a number that only one of them has says more, and nothing else."""
    letters, numbers = ([any(m[-1].isdigit() == digits for m in marks - SMALL) for marks in (one - other, other - one)] for digits in (False, True))
    return bool(_contrary(one, other)) or bool(one & NONE) != bool(other & NONE) or all(letters) or all(numbers)


# adjectives whose noun has another stem: what is 30 cm "hoch" has a Höhe of 30 cm
NOUN_OF = {"hoch": "hoeh", "hohe": "hoeh", "hoh": "hoeh", "wide": "width", "wid": "width", "long": "length", "high": "height", "deep": "depth",
           "broad": "breadth", "strong": "strength"}
LINKS = frozenset(("und", "oder", "sowie", "and", "or"))
AGENT, ACTION = re.compile(r"(?:er|ern|ers|or|ors|oren)$"), re.compile(r"(?:ung|ungen|tion|tions|tionen|ing|ings)$")


@functools.lru_cache(maxsize=65536)
def uninflected(word: str) -> str:
    return re.sub(r"(?:en|er|es|em|n|s|e)$", "", word) if len(word) > 4 else word


def _stem(word: str) -> str:
    """A word without its inflection and the ending that makes a noun or an adjective of a verb (Umwehrungen, umwehrt)."""
    word = uninflected(re.sub(r"^(ab|an|auf|aus|bei|ein|mit|nach|um|vor|zu)(?:ge|zu)(?=\w{4})", r"\1", word))
    word = NOUN_OF.get(word, word)
    return re.sub(r"(?:ung|keit|heit|bar|end|et|t|ed|ing|ness|ation|ance|age)$", "", word) if len(word) > 4 else word


@functools.lru_cache(maxsize=262144)
def _alike(a: str, b: str) -> bool:
    """One word in two forms, or `a` as the last part of the compound `b`: a Raumhöhe is a Höhe, but a Türrahmen is no Tür,
    and a Leiter (who leads) is no Leitung."""
    if len(a) < 3 or len(b) < 3:
        return a == b
    if len(a) >= 4 and b.endswith(a):
        return b[:-len(a)] not in TURNING  # what is ungeeignet is not geeignet
    if AGENT.search(a) and ACTION.search(b) or ACTION.search(a) and AGENT.search(b):
        return False
    x, y = sorted((_stem(a), _stem(b)), key=len)
    return _same_word(a, b) or len(x) >= 4 and (x == y or len(x) >= 6 and y.startswith(x) and len(y) - len(x) <= 2)


def named(word: str, by: Iterable[str]) -> bool:
    """Whether the words `by` name `word`: in some form, or as the parts of the compound it is."""
    if word in by or any(_alike(word, other) for other in by):
        return True
    rest = word
    for other in sorted(by, key=lambda w: (-len(w), w)):
        form = next((f for f in (other, re.sub(r"(?:en|e|n|s)$", "", other), _stem(other)) if len(f) >= 4 and f in rest), None)
        rest = rest.replace(form, " ") if form else rest
    return rest != word and all(len(part) <= 2 for part in rest.split()) and rest.split(" ")[0] not in TURNING


def _act(word: str, of: str) -> bool:
    """Whether `word` names as a thing (Prüfung, inspection, test) what `of` says is done (geprüft, inspected, tested)."""
    return bool(ACTION.search(word)) and not ACTION.search(of) or of in (word + "ed", word + "d")


class Passage:
    """What the text two records state has: words, symbols, numbers."""

    def __init__(self, text: str, language: str | None):
        plain = _plain(text)
        self.text, self.words = plain, frozenset(w for w in words(text) if len(w) > 2)
        self.symbols = frozenset(w.lower() for w in WORD.findall(text) if len(w) <= 2 and w.isupper())  # PS, DN, V
        number_words = {_plain(w): _digits(n) for w, n in NUMBER_WORDS.get(language or "", {}).items() if n > 1}
        self.numbers = Counter(_numbers(text) + [number_words[w] for w in WORD.findall(plain) if w in number_words])
        self.values = stated_values(text, language)
        self.stems = frozenset(s for w in self.words if len(s := _stem(re.sub(r"^ge(?=\w{4})", "", w))) >= 4)
        # words of which the text writes one part only: "Innen- und Außenbereich", "Schutzhelme und -brillen"
        self.first, self.last = set(re.findall(r"([^\W\d_]{3,})-(?=[\s,/)]|$)", plain)), set(re.findall(r"(?:^|[\s,/(])-([^\W\d_]{3,})", plain))
        # what it lists side by side: "walls and ceilings", "Breite oder lichte Höhe", but not "between the gate and the fence"
        self.listed = [(m[1], n) for m in re.finditer(r"(?<!zwischen )(?<!between )(?<!between the )\b(\w+)(?=(?:,| und| oder| sowie| and| or)(?: und| oder| and| or)? (\w+)(?: (\w+))?)", plain) for n in m.groups()[1:] if n]
        # two kinds of one thing that it lists: "in Räumen nach Anlage 2 und in Werkräumen", "fire doors and doors"
        self.kinds = set()
        for clause in re.split(r"[.;:]", plain):
            said = [w for w in re.findall(r"\w+", clause) if w in LINKS or len(w) > 2 and words(w)]
            for i in range(1, len(said) - 1):
                if said[i] in LINKS and (after := said[i + 1]) not in LINKS:
                    near = {said[i - 1], *(w for w in said[max(0, i - 4):i] if w != after)} - LINKS  # one word twice only where they are neighbours
                    self.kinds |= {(short, long) for short, long in (sorted((w, after), key=len) for w in near) if len(short) >= 4 and long.endswith(short)}
        self._has: dict[str, bool] = {}

    def lists(self, word: str, known: frozenset) -> bool:
        """Whether it names `word` side by side with one of the known words."""
        return any(named(word, (x,)) and any(named(k, (y,)) for k in known) for pair in self.listed for x, y in (pair, pair[::-1]))

    def has(self, word: str) -> bool:
        """Whether it names `word`: also as a part of a longer word (an Innenbereich is `innen`), and a compound by the part
        that tells it from others (a Prüfintervall, where something is to be `geprüft`)."""
        if word not in self._has:
            self._has[word] = word in self.symbols if len(word) <= 2 else self._names(word, _stem(word))
        return self._has[word]

    def _names(self, word: str, stem: str) -> bool:
        return named(word, self.words) or len(stem) >= 4 and any(stem in w for w in self.words) \
            or any(word.startswith(s) and len(word) - len(s) >= 4 for s in self.stems) \
            or any(word.startswith(p) and len(word) - len(p) >= 4 and any(w.endswith(word[len(p):]) for w in self.words) for p in self.first) \
            or any(word.endswith(p) and any(w.startswith(word[:-len(p)]) for w in self.words) for p in self.last if len(word) - len(p) >= 4)

    def states(self, limit: Limit) -> bool:
        """Whether it has the number or the listed value; a date and a table are not looked up."""
        if limit.written is not None:
            return not self.values[2] or holds_value([self.values], *limit.written)
        if limit.unit is not None:
            return True
        parts = words(limit.value)
        return all(self.has(w) for w in parts) if parts else limit.value in self.text

    def once(self, claim: Claim) -> bool:
        """Whether it states the limits of a claim once: "at least 2 m high and 2 m wide" does not tell what a limit of 2 m is of."""
        def times(limit: Limit) -> int:
            if limit.written is None:
                return min((len(re.findall(rf"\b{w}" + (r"\b" if len(w) < 4 else ""), self.text)) for w in words(limit.value)), default=0)
            return sum(_matches(q, [limit.written]) for q in self.values[1] if limit.written[1]) or self.numbers[_digits(limit.written[0])]
        return all(times(limit) <= 1 for limit in claim.limits) and all(self.numbers[n] <= 1 for n in claim.numbers)


@functools.lru_cache(maxsize=4096)
def _passage(text: str, language: str | None) -> Passage:
    return Passage(text, language)


def _kind_of_value(declared) -> tuple | None:
    if not isinstance(declared, dict):
        return None
    try:
        return declared.get("type"), repr(units.parse(declared["unit"]).dim) if declared.get("unit") else None
    except units.UnknownUnit:
        return declared.get("type"), None


def _with_label(name: str, declared) -> str:
    """A name with its label, and `<name>_2` as `<name>` unless the label has the number too: the merge numbers a name only to keep it
    apart from another one (`vocabulary.merge`), and the next run gives what it means the name without the number again."""
    label = str(model.as_dict(declared).get("label") or "")
    first, _, number = name.rpartition("_")
    return f"{first if first and number.isdecimal() and _digits(number) not in _numbers(label) else name} {label}"


def passages(record: dict) -> frozenset:
    """The sentences (or whole elements) whose wording the record itself states."""
    return frozenset((s.element, s.sentence) for s in model.sources(record.get("src")) if s.role == "primary")


def _inside(part: frozenset, whole: frozenset) -> bool:
    """True if every passage of `part` is one of `whole`, or a sentence of an element cited there as a whole."""
    return all(p in whole or (p[0], None) in whole for p in part)


# ── the claims of a record ────────────────────────────────────────────────────────────────────────────────────────────
class Limit(NamedTuple):
    """A value a fact is compared with. `direction`: "least", "most", "is" or "by" (in a calculation). A number with a
    unit is held in the base unit; `written` is the number as the record has it."""
    direction: str
    value: str
    unit: str | None = None
    written: tuple | None = None

    @property
    def key(self) -> tuple:
        return self.direction, self.value, self.unit

    def without_unit(self, other: Limit) -> bool:
        """The same number as in `other`, whose unit this record leaves out: it says nothing else, only less."""
        return self.written is not None and other.written is not None and self.direction == other.direction \
            and self.written[0] == other.written[0] and self.written[1] is None and other.written[1] is not None


@dataclass(frozen=True)
class Claim:
    """One thing a record says. `holds`: so, or the opposite. `words`: those that name what it reads. `of`: those for the last
    fact of each path and the object that has it, `marks` the marks in its name (see `_marks`). `numbers`: those in the names of
    all its facts ("at least 30 cm high", yes or no). `either`: as one of several alternatives. `some`: of one object of a
    collection, not of each. `one`: that there is one. `under`: the conditions of the branch it stands in. `rule`: that another
    rule is met or applies."""
    role: str
    holds: bool = True
    facts: frozenset = frozenset()
    words: frozenset = frozenset()
    of: frozenset = frozenset()
    marks: frozenset = frozenset()
    limits: tuple = ()
    numbers: frozenset = frozenset()
    either: bool = False
    some: bool = False
    one: bool = False
    under: frozenset = frozenset()
    rule: tuple | None = field(default=None, compare=False)

    @property
    def sign(self) -> tuple:
        return self.holds, self.facts, frozenset(limit.key for limit in self.limits)

    def limited_like(self, other: Claim) -> bool:
        """The same limits, also where only the name of a fact states them."""
        if self.limits and other.limits:
            return {limit.key for limit in self.limits} == {limit.key for limit in other.limits}
        mine, theirs = ({_digits(limit.written[0]) if limit.written else limit.value for limit in c.limits} or c.numbers for c in (self, other))
        return bool(mine) and mine == theirs


class _Read(NamedTuple):
    """What a path reads: its facts and the words that name them, the words for the last fact and the object that has it, the
    marks in the name of that fact, and the object the path leads to."""
    facts: frozenset = frozenset()
    words: frozenset = frozenset()
    of: frozenset = frozenset()
    marks: frozenset = frozenset()
    item: str | None = None


@dataclass(frozen=True)
class _Place:
    role: str
    holds: bool = True
    either: bool = False
    some: bool = False
    bound: tuple = ()  # (variable, entity of its items)
    about: frozenset = frozenset()  # words of the collection an aggregate runs over
    under: frozenset = frozenset()

    def turned(self, turn: bool = True) -> _Place:
        return replace(self, holds=self.holds != turn)


class Names:
    """What the records of one rule set refer to: its facts, its entities, its rules and scopes. `wording`: the document;
    without it the texts of the records stand for the passage they cite."""

    def __init__(self, ruleset: dict, wording: Wording | None = None):
        self.facts, self.entities = ruleset.get("facts") or {}, ruleset.get("entities") or {}
        self.rules, self.wording = model.rules_by_id(ruleset), wording
        self.scopes = {s["id"]: s for s in ruleset.get("scopes") or [] if isinstance(s, dict) and isinstance(s.get("id"), str)}
        self._readings: dict[tuple, Reading | None] = {}
        self.compared: dict[tuple, Relation] = {}

    def reading(self, kind: str, name: str, node: str | None = None) -> Reading | None:
        """The rule or scope a record refers to; of a rule only its node `node`, if one is named."""
        if (kind, name, node) not in self._readings:
            record = (self.scopes if kind == "scope" else self.rules).get(name)
            at = model.node_ids(record).get(node) if record and node else None
            if record and at:
                record = {**record, "require": functools.reduce(lambda x, step: x[step], at, record)}
            self._readings[kind, name, node] = Reading(record, self) if record else None
        return self._readings[kind, name, node]

    def leading_to(self, others: dict[tuple[str, str], Reading]) -> Names:
        """The same names, but a reference (`rule` or `scope`, ID) in `others` leads to that record of another rule set."""
        out = copy.copy(self)
        out._readings, out.compared = {**self._readings, **{(*named, None): r for named, r in others.items()}}, {}
        return out


class Reference(NamedTuple):
    """What a record refers to: a rule or scope of its rule set."""
    names: Names
    kind: str
    name: str
    node: str | None = None

    @property
    def reading(self) -> Reading | None:
        return self.names.reading(self.kind, self.name, self.node)


class Reading:
    """A record with what the comparison needs of it."""

    def __init__(self, record: dict, names: Names):
        self.record, self.id, self.kind = record, str(record.get("id")), record.get("type") or "scope"
        self.names, self.facts, self.entities = names, names.facts, names.entities
        modality = m if isinstance(m := record.get("modality"), str) else ""
        # must, should, may; of a derogation its effect; of a definition what kind of value it gives
        self.force = (OPPOSITE.get(modality, modality), record.get("effect"), _kind_of_value(self.facts.get(str(record.get("defines")))))
        self.subject, self.actor = (n if isinstance(n := record.get(k), str) else None for k in ("subject", "actor"))
        self.about = frozenset().union(*(self.entity_words(n) for n in (self.subject, self.actor) if n))
        self.claims = self._claims(record, modality not in OPPOSITE)
        said = f"{record.get('text') or record.get('title') or ''} {_left_open(record)}"
        self.text, self.marks, self.numbers, wording = words(said), _marks(said), frozenset(_numbers(said)), names.wording
        target = model.as_dict(record.get("target"))  # what a derogation changes
        changes = target.get("rule") or target.get("element")
        self.changes = Reference(names, "rule", changes, target.get("node")) if isinstance(changes, str) else None
        written = wording.written(record) if wording else ""
        self.passage = _passage(written or f"{record.get('text') or ''} {record.get('title') or ''}", wording.language if wording else None)

    @functools.cached_property
    def form(self) -> _Form:
        return _Form(self)

    def near(self, other: Reading) -> bool:
        """Whether one of the two states no passage that the other does not (the sentence, or its whole element)."""
        a, b = passages(self.record), passages(other.record)
        return bool(a and b) and (_inside(a, b) or _inside(b, a))

    def entity_name(self, name: str) -> str:
        return _with_label(name, self.entities.get(name))

    def entity_words(self, name: str) -> frozenset[str]:
        return words(self.entity_name(name))

    def fact_name(self, fact: str) -> str:
        """The name and the label of a fact, or of a limit of it (see `_Form`)."""
        name, *limit = fact.split(" ", 1)
        return " ".join([_with_label(name.rpartition(".")[2], self.facts.get(name)), *limit])

    def fact_words(self, fact: str) -> frozenset[str]:
        return words(self.fact_name(fact))

    def is_subject(self, entity: str | None) -> bool:
        return bool(self.subject) and model.related(self.entities, self.subject, entity)

    def steps(self, path: str, bound: tuple) -> tuple[str, list[str], str | None]:
        """What a path starts from, the facts it leads through, and the object at its end."""
        head, *steps = path.split(".")
        owner, facts = dict(bound).get(head) if head.startswith("$") else head, []
        for step in steps:
            facts.append(model.fact_of(self.entities, self.facts, owner, step) or f"{owner}.{step}")
            owner = model.as_dict(self.facts.get(facts[-1])).get("items")
        return head, facts, owner

    def _claims(self, record: dict, holds: bool) -> list[Claim]:
        where = _Place(CONDITION)
        given = [*self._read(record.get("when"), where), *self._read(record.get("for"), where),
                 *self._read(model.as_list(record.get("unless")), where.turned())]
        for name in model.as_list(record.get("scopes")):  # a scope the rule names itself, besides those that govern its provision
            scope = self.names.reading("scope", name) if isinstance(name, str) else None
            given += [c for c in scope.claims if c.role == CONDITION] if scope else [Claim(CONDITION, facts=frozenset({"a scope nobody states"}))]
        out, always = list(given), frozenset(c.sign for c in given)
        demanded, but = [], set()
        for exception in map(model.as_dict, model.as_list(record.get("exceptions"))):
            effect, back = exception.get("effect"), [model.as_dict(e).get("when") for e in model.as_list(exception.get("exceptions"))]
            only = self._read(exception.get("when"), where.turned(effect == "not_applicable"))
            only += self._read(back, where.turned(effect != "not_applicable"))  # what cancels the exception
            out += only
            but |= {(not c.holds, *c.sign[1:]) if effect == "replace" else c.sign for c in only if effect in ("not_applicable", "replace")}
            demanded += self._read(exception.get("require"), _Place(DEMAND, either=effect == "alternative", under=always | {c.sign for c in only}))
        out += self._read(record.get("require"), _Place(DEMAND, holds, under=always | but))
        if not _left_open(record):
            out += self._read(record.get("means"), _Place(DEMAND, under=always | but))
        out += [Claim(DEMAND, governed, frozenset({f"part {part}"})) for governed, parts in ((True, model.scope_parts(record)), (False, model.scope_exceptions(record)))
                for part in parts]
        if isinstance(defined := record.get("defines"), str):
            out.append(Claim(SUBJECT, facts=frozenset({defined}), words=self.fact_words(defined) if "." in defined else self.entity_words(defined)))
        return out + demanded

    def _fact(self, path: str, bound: tuple) -> _Read:
        head, facts, item = self.steps(path, bound)
        called = frozenset().union(*map(self.fact_words, facts))
        if not head.startswith("$") and not self.is_subject(head):
            called |= self.entity_words(head)  # a fact of another object than the one the record is about
        last, owner = self.fact_name(facts[-1]) if facts else "", self.steps(path.rpartition(".")[0], bound)[2]
        return _Read(frozenset(facts), called, words(last) | (self.entity_words(owner) if owner else frozenset()), _marks(last), item)

    def _read(self, node, place: _Place) -> list[Claim]:
        if isinstance(node, list):
            return [claim for item in node for claim in self._read(item, place)]
        if not isinstance(node, dict):
            return []
        if (same := simpler(node)) is not None:
            return self._read(same, place)
        op, args = node.get("op"), model.as_list(node.get("args"))
        if op == "not":
            return self._read(args, place.turned())
        if isinstance(node.get("over"), str):
            return self._aggregate(node, args, place)
        if op in ("and", "or"):
            return self._joined(args, place, (op == "or") == place.holds)
        if op in ("<", "<=", ">", ">=", "==", "!=", "in", "not_in"):
            return self._compared(op, args, place)
        if isinstance(node.get("fact"), str):
            return [self._claim(place, self._fact(node["fact"], place.bound))]
        if isinstance(node.get("rule"), str):
            return [replace(self._claim(place), rule=(str(node.get("is")), Reference(self.names, "rule", node["rule"], node.get("node"))))]
        if leaf := next((k for k in model.LEAVES if isinstance(node.get(k), str)), None):
            said = " ".join(str(x) for k in (leaf, *DETAILS) if (x := node.get(k)))
            periods = [self._limit(d, {"duration": node[k]}) for k, d in (("within", "most"), ("for", "least")) if isinstance(node.get(k), str)]
            for q in stated_values(said, self.names.wording.language)[1] if periods and self.names.wording else ():  # "keep for ten years", for: P10Y
                if any(limit.written and limit.written[0] == q.value for limit in periods):
                    said = re.sub(rf"{re.escape(q.text)}(?:\s+(?:lang|long)\b)?", " ", said)
            return [self._claim(place, _Read(words=words(said), marks=_marks(said)), limits=[*(self._limit("by", float(n)) for n in _numbers(said)), *periods])]
        out = []
        for case in map(model.as_dict, model.as_list(node.get("cases"))):
            only = self._read(case.get("when"), _Place(CONDITION, bound=place.bound, about=place.about))
            out += [*only, *self._read(case.get("then"), replace(place, under=place.under | {c.sign for c in only}))]
        for part in ("else", "lookup"):
            out += self._read(node.get(part), place)
        if isinstance(node.get("table"), (dict, list)):
            out.append(self._claim(place, limits=[Limit("by", key(node["table"]), "table")]))
        return out + self._read(args, place)

    def _claim(self, place: _Place, *read: _Read, limits: Iterable[Limit] = ()) -> Claim:
        facts, called, of, marks = (frozenset[str]().union(*parts) for parts in (
            [r.facts for r in read], [r.words for r in read], [r.of for r in read], [r.marks for r in read]))
        numbers = frozenset(_numbers(" ".join(map(self.fact_name, facts))))
        return Claim(place.role, place.holds, facts, place.about | called, of, marks, tuple(limits), numbers, place.either, place.some, under=place.under)

    def _joined(self, args: list, place: _Place, either: bool) -> list[Claim]:
        """`and` or `or`. "Not C, or R" demands R where C holds."""
        if either and place.role == DEMAND and place.holds:
            conditions = [a for a in args if model.as_dict(a).get("op") == "not"]
            if conditions and len(conditions) < len(args):
                only = self._read(conditions, _Place(CONDITION, False, bound=place.bound, about=place.about))
                rest = [a for a in args if a not in conditions]
                return only + self._read(rest, replace(place, either=place.either or len(rest) > 1, under=place.under | {c.sign for c in only}))
        return self._read(args, replace(place, either=place.either or either))

    def _aggregate(self, node: dict, args: list, place: _Place) -> list[Claim]:
        read = self._fact(node["over"], place.bound)
        op, inner = node.get("op"), [a for a in args if isinstance(a, dict)]
        if not inner:
            return [replace(self._claim(place, read), one=op == "any")]
        some = op in ("all", "any") and (op == "any") == place.holds  # "not all" is "one is not"
        return self._read(inner, replace(place, bound=(*place.bound, (_variable(node), read.item)), about=place.about | read.words, some=place.some or some))

    def _limit(self, direction: str, value) -> Limit:
        if isinstance(value, dict) and len(parts := period(value.get("duration"))) == 1:
            value = parts[0]
        if isinstance(value, dict) and "value" not in value:
            return Limit(direction, str(value.get("date", value.get("duration"))), "time")
        number, unit = (value["value"], value.get("unit")) if isinstance(value, dict) else (value, None)
        if not isinstance(number, (int, float)):
            return Limit("is", _plain(value_text(number)))
        if unit is None:
            return Limit(direction, _digits(number), None, (float(number), None))
        try:
            base, dimension = units.to_base(number, unit)
            return Limit(direction, str(base), repr(dimension), (float(number), unit))
        except (ValueError, KeyError, TypeError, ArithmeticError):  # an unknown unit stays as written
            return Limit(direction, str(number), str(unit), (float(number), None))

    def _compared(self, op: str, args: list, place: _Place) -> list[Claim]:
        """A comparison is one claim: what its sides read, with the limits."""
        found: list[_Read] = []
        limits, inner = [], []
        place = place.turned(op in ("!=", "not_in"))

        def side(node, bound: tuple) -> None:
            if isinstance(node, dict) and not {"value", "date", "duration"} & node.keys():
                if isinstance(node.get("over"), str):
                    found.append(self._fact(node["over"], bound))
                    bound = (*bound, (_variable(node), found[-1].item))
                elif isinstance(node.get("fact"), str):
                    found.append(self._fact(node["fact"], bound))
                elif "op" not in node:  # a case, a table
                    inner.extend(self._read(node, replace(place, bound=bound)))
                    return
                if node.get("op") in CALCULATION:
                    limits.append(Limit("by", node["op"], "operation"))
                for part in model.as_list(node.get("args")):
                    side(part, bound)
            elif not isinstance(node, (bool, list)) and node is not None:
                limits.append(self._limit("by", node))

        for position, arg in enumerate(args):
            if isinstance(arg, list):
                limits += [self._limit("is", v) for v in arg if not isinstance(v, bool)]
            elif isinstance(arg, dict) and not {"value", "date", "duration"} & arg.keys():
                side(arg, place.bound)
            elif op in ("<", "<=", ">", ">="):
                limits.append(self._limit("most" if ((op in ("<", "<=")) == (position == 1)) == place.holds else "least", arg))
            elif not isinstance(arg, bool):
                limits.append(self._limit("is", arg))
        if any(limit.direction in ("least", "most") for limit in limits):
            place = replace(place, holds=True)  # "not less than 5" is a limit like "at least 5"
        return [self._claim(place, *found, limits=limits), *inner]


def _variable(node: dict) -> str:
    return "$" + str(node.get("as") or "item").lstrip("$")


def _left_open(record: dict) -> str:
    """The wording a definition leaves open as a whole. It states what the text of the definition states, and no logic."""
    wording = model.as_dict(record.get("means")).get("unresolved")
    return wording if isinstance(wording, str) else ""


# ── what one record claims and another does not ───────────────────────────────────────────────────────────────────────
@dataclass
class Differences:
    """What one record says and another does not, by respect. `form`: they say the same, combined in another way (one of
    two instead of both, a limit under the other condition). `further`: it applies in the cases of the other one ("in a fire") and
    in others ("in a fire or a power cut"), or to another object, which the passage lists beside that one ("in workrooms and in
    rooms under Annex 2"). `untold`: where it says something that the other one says nowhere
    in one piece, whether the passage has its words or not. `unstated`: where it has a value of its own that the passage does
    not state."""
    by: dict[str, set] = field(default_factory=dict)
    form: bool = False
    further: bool = False
    untold: set[str] = field(default_factory=set)
    unstated: set[str] = field(default_factory=set)

    def add(self, role: str, *items) -> None:
        if items:
            self.by.setdefault(role, set()).update(items)

    def __getitem__(self, role: str) -> set:
        return self.by.get(role, set())

    @property
    def logic(self) -> set[str]:
        return {role for role, items in self.by.items() if items and role != TEXT}

    @property
    def every(self) -> set[str]:
        """The respects in which its logic says something the other does not, whether the passage says so or not."""
        return self.logic | self.untold | self.unstated


def differences(a: Reading, b: Reading) -> Differences:
    """What `a` says and `b` does not (see the module docstring)."""
    out, passages = Differences(), (a.passage, b.passage)

    def has(word: str) -> bool:
        return any(p.has(word) for p in passages)

    def states(limit: Limit) -> bool:
        return any(p.states(limit) for p in passages)

    def foreign(claim: Claim, known: frozenset) -> set[str]:
        """The words of a claim that the passage has and `known` does not name."""
        return {w for w in claim.words if has(w) and not named(w, known)}

    def two_things(claim: Claim, other: Claim) -> bool:
        """Whether they name two things, although the one has no word that the record of the other does not have as well: the name
        of the maker and that of the importer, which the maker has to state, the load of the winch and that of its rope."""
        return _two_names(claim.words, other.words, passages) or _opposed(claim.marks, other.marks) \
            or a.subject == b.subject and _two_names(claim.of, other.of, passages) \
            or claim.role == DEMAND and _on_the_act(claim.words, other.words, passages)

    divided = len({c.under for c in a.claims if c.role == DEMAND}) > 1  # it demands different things in different cases
    mine = {limit.key for c in a.claims for limit in c.limits}
    known = {name for c in b.claims if c.role == CONDITION for name in c.facts}
    everywhere, cases = frozenset().union(b.about, *(c.words for c in b.claims)), set()
    for claim in a.claims:
        others = [c for c in b.claims if c.role == claim.role and c.holds == claim.holds]
        if claim.rule:
            if not any(c.rule and claim.rule[0] == c.rule[0] and _one_record(claim.rule[1], c.rule[1]) for c in others):
                out.add(claim.role, "rule")
            continue
        exact = [c for c in others if c.facts and c.facts == claim.facts]
        own = foreign(claim, b.about) if claim.role != SUBJECT else set()  # of a defined term every word counts
        near = exact or [c for c in others if _names(c, claim, own, b.about)]
        keys = {limit.key for limit in claim.limits}
        if not near and all(p.once(claim) for p in passages):
            # The same limit. A quantity may have a word of the passage in only one of the two names, except beside another one ("the walls and
            # ceilings"); what a free text or the name of a yes/no fact has besides is a statement of its own: "report within 3 days" does not
            # say "report and record within 3 days".
            limited = [c for c in others if claim.limited_like(c)]
            besides = {w for w in own if not named(w, frozenset().union(*(c.words for c in limited)))}
            near = [c for c in limited if all(named(w, c.words) for w in own) or claim.facts and claim.limits and not foreign(c, a.about | claim.words)
                    and not any(p.lists(w, c.words | b.about) for p in passages for w in besides)]
            if not claim.facts and not besides:  # both, each on its own
                near = near or limited
        if near and not exact and claim.role != SUBJECT and all(two_things(claim, c) for c in near):
            near = []
        limits, before = {limit.key: limit for c in near or others for limit in c.limits}, len(out[CONDITION])
        other_limits = [limit for limit in claim.limits if not (limit.key in limits or any(limit.without_unit(other) for other in limits.values())
                                                                or limit.direction == "is" and limit.unit is None and _lists(limit, near or others))]
        for limit in other_limits:
            instead = [other for k, other in limits.items() if k[0] == limit.direction and k not in mine]
            if states(limit) or instead and not any(map(states, instead)) or exact and any(_apart(limit, other, claim, a, b) for other in instead):
                out.add(claim.role, limit.key)
            else:  # in place of the value that the passage has, or besides it
                (out.unstated if instead else out.untold).add(claim.role)
        if near:
            if claim.one and limits and all(direction == "most" for direction, *_ in limits):
                out.add(claim.role, "one")  # "at most two" does not say that there is one
            alone = min(sum(c.role == claim.role for c in r.claims) for r in (a, b)) < 2
            same = [c for c in near if c.some == claim.some and (alone or c.either == claim.either) and keys & limits.keys() <= {k.key for k in c.limits}]
            if not {n for s in claim.under for n in s[1]} <= known:  # by other names: which case is which cannot be told
                out.form |= not same or not exact and divided
            else:
                out.form |= not any(c.under == claim.under or not c.under <= _signs(a) for c in same)
        else:
            out.untold.add(claim.role)
            out.add(claim.role, *foreign(claim, b.about.union(*(c.words for c in others))))
            if not claim.words or any(c.facts and c.facts == claim.facts and c.role == claim.role for c in b.claims):  # the opposite
                out.add(claim.role, *claim.facts)
            out.form |= claim.either and claim.role == DEMAND and bool(out[DEMAND])
        if claim.role == CONDITION and claim.either:  # whether the other one has this case
            cases.add(bool(near) and len(out[CONDITION]) == before or bool(claim.words) and all(named(w, everywhere) for w in claim.words))
        out.further |= claim.role == CONDITION and claim.holds and 0 < sum(limit.direction == "is" for limit in other_limits) < len(claim.limits)
    out.further |= len(cases) == 2 and len(set(_cases(a))) > len(set(_cases(b)))
    if a.subject and a.subject != b.subject:
        out.add(SUBJECT, *(w for w in a.entity_words(a.subject) if has(w) and not named(w, everywhere)))
        kind = _listed_apart(a.entity_words(a.subject), b.entity_words(b.subject), passages) if b.subject else set()
        out.further |= bool(kind) and not any(all(any(named(w, (k,)) for w in c.words) for k in kind) for c in b.claims)
    if a.actor and a.actor != b.actor:
        elsewhere = b.entity_words(b.actor) if b.actor else everywhere | b.text
        out.add(SUBJECT, *(w for w in a.entity_words(a.actor) if has(w) and not named(w, elsewhere)))
    out.add(SUBJECT, *(x for x, y in ((a.subject, b.subject), (a.actor, b.actor)) if x and y and _opposed(_marks(a.entity_name(x)), _marks(b.entity_name(y)))))
    if a.changes and not _one_record(a.changes, b.changes):
        out.add(SUBJECT, "target")
    said, values = b.text.union(*(c.words for c in b.claims)), b.numbers | {_digits(limit.written[0]) for c in b.claims for limit in c.limits if limit.written}
    out.add(TEXT, *(w for w in a.text if has(w) and not named(w, said)), *(n for n in a.numbers - values if any(n in p.numbers for p in passages)),
            *_contrary(a.marks, b.marks))
    return out


def _two_names(one: frozenset, other: frozenset, passages: Sequence[Passage]) -> bool:
    """Whether each of two names (or texts) has a word of the passage that the other does not have."""
    return all(any(not named(w, known) and any(p.has(w) for p in passages) for w in said) for said, known in ((one, other), (other, one)))


def _listed_apart(one: frozenset, other: frozenset, passages: Sequence[Passage]) -> set[str]:
    """The words by which a passage lists `one` side by side with `other`, although the name of the one is a part of the name of the
    other: "in workrooms and in rooms under Annex 2", "fire doors and doors to the boiler room"."""
    def calls(name: frozenset, word: str) -> bool:
        return any(named(w, (word,)) for w in name)
    for p in passages:
        for short, long in p.kinds:
            if short == long and calls(one, short) and calls(other, short) and any(p.has(w) for w in one ^ other):
                return {w for w in one - other if p.has(w)} or {short}
            if short != long and any(calls(a, short) and calls(b, long) and not calls(b, short) for a, b in ((one, other), (other, one))):
                return {short if calls(one, short) else long}
    return set()


def _on_the_act(one: frozenset, other: frozenset, passages: Sequence[Passage]) -> bool:
    """Whether `one` says that something is done, and `other` something about its being done, where a passage has both: "the pump shall be
    inspected, and the inspection shall be recorded"."""
    def both(w: str, said: Iterable[str]) -> set[bool]:
        return {_act(v, w) for v in said if named(w, (v,))}
    return any(both(w, other) == {True} and any(len(both(w, p.words)) == 2 for p in passages) for w in one)


def _names(claim: Claim, other: Claim, told: set[str], about: frozenset) -> bool:
    """Whether a claim names what the other one says: `told`, its words that the passage has, besides the subject. All its
    words count where there are none, and where only one of the two has a limit (a height is not yet a height that was checked)."""
    if told and bool(claim.limits) == bool(other.limits):
        return all(named(w, claim.words) for w in told)
    return any(named(w, claim.words) for w in other.words) and all(named(w, claim.words | about) for w in other.words)


def _one_record(a: Reference | None, b: Reference | None, proven: bool = False) -> bool:
    """Whether two references name one record: every extraction numbers its records anew, so what they state counts (`proven`:
    in the strict sense, see the module docstring). Two that refer to each other in a circle are what they refer to besides.
    A rule may be named by the provision that states it, and one that no rule set has only by its name."""
    if a is None or b is None or bool(a.node) != bool(b.node):
        return a is b
    one, other = a.reading, b.reading
    if one is None or other is None:
        return one is other and unrevised(a.name) == unrevised(b.name) \
            or any(r is not None and ref.name in model.primary_elements(r.record) for r, ref in ((one, b), (other, a)))
    if (a, b) not in a.names.compared:
        a.names.compared[a, b] = Relation(True, Differences(), Differences(), said=True, holds=True)
        a.names.compared[a, b] = compare(one, other) if a.kind == "scope" or one.near(other) else Relation(False, Differences(), Differences())
    relation = a.names.compared[a, b]
    return relation.equal if proven else relation.same


def unrevised(name: str) -> str:
    """The ID a record had in its extraction, without what the merge added to it."""
    return re.sub(r"-revision-\w*(?:-\d+)?$", "", name)


def _cases(reading: Reading) -> list[Claim]:
    """The conditions of a record one of which is enough."""
    return [c for c in reading.claims if c.role == CONDITION and c.either]


def _signs(reading: Reading) -> frozenset:
    return frozenset(c.sign for c in reading.claims if c.role == CONDITION)


def _apart(limit: Limit, other: Limit, claim: Claim, *readings: Reading) -> bool:
    """Whether a rule set lists both as values of the fact: then they are two values, whatever the passage calls them."""
    listed = [{_plain(value_text(v)) for v in model.as_list(model.as_dict(r.facts.get(n)).get("values"))} for r in readings for n in claim.facts]
    return any({limit.value, other.value} <= values for values in listed)


def _lists(limit: Limit, claims: list[Claim]) -> bool:
    """Whether one of the claims names the listed value in other words: "Gruppe 1" of a group that is 1."""
    parts, marks = words(limit.value) | {*_numbers(limit.value)}, _marks(limit.value)
    return bool(parts) and any(parts <= words(k.value) | {*_numbers(k.value)} | c.words and not _opposed(marks, _marks(k.value))
                               for c in claims for k in c.limits if k.direction == "is")


# ── what a record states, word for word ───────────────────────────────────────────────────────────────────────────────
class _Form:
    """What a record states, as single statements: what is demanded, with all it depends on. A condition stands in it turned
    round ("where C, R" is "not C, or R"), so that it does not matter whether a run wrote it as `when`, as an exception or
    within the requirement; and "A and B" are two statements. `called`: the names another record has for what this one
    mentions (default: its own). `mentions`: the facts, objects, texts, rules and scopes it names. `everything`: also what
    says less, with the plain number of a value that has a unit, and with a limit as something that only is so or not (a
    yes/no fact "at least 30 cm high")."""

    def __init__(self, reading: Reading, called: dict[tuple, object] | None = None):
        self.reading, self.called = reading, called
        self.mentions: set[tuple] = set()
        self.statements = frozenset(self._statements(""))
        self.everything = self.statements.union(self._statements("no units"), self._statements("limits named"))

    def _name(self, kind: str, name):
        self.mentions.add((kind, name))
        return name if self.called is None else self.called.get((kind, name), ["not named", name])

    def _statements(self, less: str) -> Iterator[tuple[str, str | None]]:
        """Each statement, and once more with who has to see to it."""
        self.less = less
        record, kind = self.reading.record, self.reading.kind
        body = {k: self._node(v) for k, v in record.items() if k not in model.WORDING and k not in ("id", "references")}
        for k in {"subject", "actor", "defines"} & body.keys():
            body[k] = self._name("fact" if "." in str(body[k]) else "entity", body[k])
        body["force"], who = self.reading.force, body.pop("actor", None)
        scopes = [{"scope": self._name("scope", s)} for s in model.as_list(body.pop("scopes", None)) if isinstance(s, str)]
        replaced = any("require" in e for e in map(model.as_dict, model.as_list(record.get("exceptions"))))
        whole = {**body, "scopes": scopes, "except": model.scope_exceptions(record)}
        whole |= {k: sorted(map(key, map(logic, model.as_list(whole.get(k))))) for k in ("scopes", "except", "unless", "exceptions")}
        if kind == "scope":  # one statement for each part it governs
            found = [{**whole, "governs": part} for part in model.scope_parts(record)] or [whole]
        elif kind == "definition":  # its criteria together are the definition: fewer of them mean something else
            found = [{k: body.get(k) for k in ("type", "defines", "force")}, *([whole] if record.get("means") and not _left_open(record) else [])]
        elif record.get("modality") in OPPOSITE and replaced:  # what is demanded instead is no prohibition
            found = [whole]
        else:
            body.pop("modality", None)
            holds = record.get("modality") not in OPPOSITE
            found = [{**body, "states": alternatives} for alternatives in self._demanded(body, scopes, holds)] or [whole]  # demands nothing in any case
        for statement in found:
            yield key(logic(statement)), None
            if who:
                yield key(logic(statement)), key(who)

    def _demanded(self, body: dict, scopes: list, holds: bool) -> Iterator[list[str]]:
        """Takes the conditions, the exceptions and the requirement out of `body` and gives, for each thing demanded, the
        alternatives of which one has to hold."""
        def no(x) -> dict:
            return {"op": "not", "args": [x]}

        def joined(op: str, parts: list) -> dict:
            parts = [p for p in parts if p is not True]
            return parts[0] if len(parts) == 1 else {"op": op, "args": parts}

        given = [body.pop(k) for k in ("when", "for") if k in body] + scopes + [no(x) for x in model.as_list(body.pop("unless", None))]
        demand, instead = body.pop("require", {"applies": True}), []
        demand = demand if holds else no(demand)
        for e in map(model.as_dict, model.as_list(body.pop("exceptions", None))):
            case = [e.get("when"), *(no(model.as_dict(n).get("when")) for n in model.as_list(e.get("exceptions")))]
            if e.get("effect") == "alternative":
                demand = joined("or", [demand, joined("and", [*case, e.get("require")])])
                continue
            instead.append((case, e["require"] if "require" in e else {"exception": e.get("effect")}))
            if e.get("effect") in ("not_applicable", "replace"):
                given.append(no(joined("and", case)))
        instead = [(case, what) for case, what in instead if what != {"exception": "not_applicable"}]
        for case, what in [([], demand), *instead]:
            for alternatives in _alternatives(logic({"op": "or", "args": [*map(no, given), *map(no, case), what]})):
                for some in itertools.product(*map(_parts, alternatives)):
                    yield sorted(map(key, some))

    def _path(self, path: str, bound: tuple) -> tuple[list, str | None]:
        head, facts, item = self.reading.steps(path, bound)
        if head.startswith("$"):
            start = f"${next((n for n in reversed(range(len(bound))) if bound[n][0] == head), head)}"
        else:
            start = "subject" if self.reading.is_subject(head) else self._name("entity", head)
        return [start, *(self._name("fact", f) for f in facts)], item

    def _node(self, node, bound: tuple = ()):
        """An expression in the names of `called`: a path as the facts it leads through, a variable by its place."""
        if isinstance(node, list):
            return [self._node(n, bound) for n in node]
        if not isinstance(node, dict):
            return node
        if "value" in node and self.less == "no units":
            return node["value"]
        if self.less == "limits named" and (limit := _single_limit(node)):
            path, _ = self._path(limit[0], bound)
            return {"fact": [*path[:-1], self._name("fact", f"{self.reading.steps(limit[0], bound)[1][-1]} {limit[1]}")]}
        out = {k: v for k, v in node.items() if k not in model.WORDING and k not in ("id", "as", "reason")}
        if isinstance(node.get("table"), dict):
            out["table"] = key(node["table"])
        if isinstance(node.get("over"), str):
            out["over"], item = self._path(node["over"], bound)
            bound = (*bound, (_variable(node), item))
        if isinstance(node.get("fact"), str):
            out["fact"] = self._path(node["fact"], bound)[0]
        if isinstance(rule := node.get("rule", node.get("element")), str):
            out["rule"] = self._name("rule", (rule, out.pop("node", None)))
            out.pop("element", None)
            if isinstance(node.get("for"), str):
                out["for"] = self._path(node["for"], bound)[0]
        elif any(isinstance(node.get(k), str) for k in model.LEAVES):
            for k in {*model.LEAVES, *DETAILS} & out.keys():
                out[k] = sorted((self._name("text", str(t)) for t in out[k]), key=key) if isinstance(out[k], list) else self._name("text", str(out[k]))
        fact = next((a["fact"] for a in model.as_list(node.get("args")) if isinstance(a, dict) and isinstance(a.get("fact"), str)), None)
        if fact and node.get("op") in ("==", "!=", "in", "not_in"):
            called = frozenset().union(*map(self.reading.fact_words, self.reading.steps(fact, bound)[1]))
            out["args"] = [sorted(_listed(v, called) for v in a) if isinstance(a, list) else _listed(a, called) for a in out["args"]]
        return {k: self._node(v, bound) if isinstance(v, (dict, list)) else v for k, v in out.items()}


def _single_limit(node: dict) -> tuple[str, str] | None:
    """The fact of a comparison with one number, and the limit in words ("mindestens 30")."""
    args = model.as_list(node.get("args"))
    if node.get("op") not in ("<", "<=", ">", ">=") or len(args) != 2:
        return None
    for (one, other), op in ((args, node["op"]), (args[::-1], model.TURNED[node["op"]])):
        number = other.get("value") if isinstance(other, dict) else other
        if isinstance(one, dict) and isinstance(one.get("fact"), str) and "." in one["fact"] and isinstance(number, (int, float)):
            return one["fact"], f"{'mindestens' if op in ('>', '>=') else 'hoechstens'} {_digits(number)}"
    return None


def _listed(value, called: frozenset):
    """A value of a list without the words its fact has: "Gruppe 1" of a group is 1."""
    if isinstance(value, dict) and value.keys() <= {"value", "src"}:
        value = value["value"]
    if isinstance(value, (bool, dict, list)) or value is None:
        return value
    text = _plain(value_text(value))
    return " ".join(w for w in text.split() if not named(w, called)) or text


def _alternatives(node, most: int = 64) -> list[list]:
    """An expression as lists of alternatives, one of each has to hold: "A and B" is [A] and [B], "A, or B and C" is [A, B] and
    [A, C]. What would become more than `most` lists stays one."""
    op, args = (node.get("op"), model.as_list(node.get("args"))) if isinstance(node, dict) else (None, [])
    if op == "and":
        return [found for a in args for found in _alternatives(a, most)]
    if op == "or":
        parts = [_alternatives(a, most) for a in args]
        if functools.reduce(lambda n, part: n * len(part), parts, 1) <= most:
            return [[x for part in chosen for x in part] for chosen in itertools.product(*parts)]
    if op == "all" and "over" in node and len(args) == 1:
        return [[{**node, "args": [logic({"op": "or", "args": found})]}] for found in _alternatives(args[0], most)]
    return [[node]]


def _parts(node) -> list:
    """An action or evidence once without its details and once with each of them: who says less of it says a part of it."""
    if not isinstance(node, dict) or not {"action", "evidence"} & node.keys():
        return [node]
    plain = {k: v for k, v in node.items() if k in ("action", "evidence")}
    since = {"from": node["from"]} if "from" in node else {}
    details = [{k: v, **(since if k in ("within", "for") else {})} for k, v in node.items() if k not in plain and k != "states" and (k != "from" or not {"within", "for"} & node.keys())]
    return [plain, *({**plain, **d} for d in details), *({**plain, "states": s} for s in model.as_list(node.get("states")))]


def _called(a: Reading, others: Sequence[Reading]) -> dict[tuple, object]:
    """The names the other records have for what `a` mentions: a fact, an object or a text by the same name, else by the one
    that says the same in words of the passage when there is no second one on either side; a rule or scope by what it states."""
    theirs = set().union(*(o.form.mentions for o in others))
    called = {(kind, name): name for kind, name in a.form.mentions & theirs if kind in ("entity", "fact", "text")}
    for kind in ("entity", "fact", "text", "rule", "scope"):
        left, free = ([n for k, n in sorted(mentions - called.keys(), key=key) if k == kind] for mentions in (a.form.mentions, theirs))
        fits = [(x, y) for x in left for y in free if any(_one_name(kind, x, a, y, o, called) for o in others if (kind, y) in o.form.mentions)]
        for x, y in fits:
            if kind in ("rule", "scope"):  # those that state the same are interchangeable
                if (kind, x) not in called and y not in [n for (k, _), n in called.items() if k == kind]:
                    called[kind, x] = y
            elif sum(x == other or y == name for other, name in fits) == 1:
                called[kind, x] = y
    return called


def _one_name(kind: str, x, a: Reading, y, b: Reading, called: dict) -> bool:
    """Whether `x`, as `a` mentions it, and `y`, as `b` does, are two names of one thing. Words that the passage does not have
    are not compared, except those of a defined term (which one it is makes the definition) and those of a free text `a` has: what
    it says in words of its own, `b` does not say."""
    if kind in ("rule", "scope"):
        one, other = ((x, y) if kind == "rule" else ((x, None), (y, None)))
        return _one_record(Reference(a.names, kind, *one), Reference(b.names, kind, *other), proven=True)
    if _opposed(*map(_marks, (x, y) if kind == "text" else (a.entity_name(x), b.entity_name(y)) if kind == "entity" else (a.fact_name(x), b.fact_name(y)))):
        return False
    defined = kind != "text" and (a.record.get("defines"), b.record.get("defines")) == (x, y)

    def one_thing(mine: frozenset, theirs: frozenset, besides: tuple = (frozenset(), frozenset())) -> bool:
        told, known = ({w for w in both if (every or any(p.has(w) for p in (a.passage, b.passage))) and not named(w, about)}
                       for both, about, every in zip((mine, theirs), besides, (defined or kind == "text", defined)))
        return bool(told and known) and all(named(w, theirs | besides[1]) for w in told) and all(named(w, mine | besides[0]) for w in known) \
            and not _two_names(mine, theirs, (a.passage, b.passage))

    if kind == "entity":
        mine, theirs = a.entity_words(x), b.entity_words(y)
        return a.entity_name(x) == b.entity_name(y) or one_thing(mine, theirs) and not _listed_apart(mine, theirs, (a.passage, b.passage))
    if kind == "text":
        said, other = ((words(t), {*_numbers(t)}, _signals(t)) for t in (x, y))
        return said[1:] == other[1:] and (said[0] == other[0] or one_thing(said[0], other[0]))
    owner, other_owner = x.split(".", 1)[0], y.split(".", 1)[0]
    if not (called.get(("entity", owner)) == other_owner or a.is_subject(owner) and b.is_subject(other_owner)
            or a.entity_name(owner) == b.entity_name(other_owner) or one_thing(a.entity_words(owner), b.entity_words(other_owner))):
        return False
    (kind_x, unit_x), (kind_y, unit_y) = (("boolean", None) if " " in n else _kind_of_value(r.facts.get(n)) or (None, None) for r, n in ((a, x), (b, y)))
    name, other_name = a.fact_name(x), b.fact_name(y)
    limits = [(bool(LEAST & said), bool(MOST & said)) for said in map(_signals, (name, other_name))]
    return kind_x == kind_y and (unit_x == unit_y or not (unit_x and unit_y)) and set(_numbers(name)) == set(_numbers(other_name)) \
        and (limits[0] == limits[1] or (False, False) in limits) and (name == other_name or one_thing(a.fact_words(x), b.fact_words(y), (a.about, b.about)))


def _in_their_names(a: Reading, others: Sequence[Reading]) -> _Form:
    """What `a` states, with the names the other records have for what it mentions."""
    called = _called(a, others)
    return a.form if all(called.get(m) == m[1] for m in a.form.mentions if m[0] in ("entity", "fact", "text")) \
        and not any(m[0] in ("rule", "scope") for m in a.form.mentions) else _Form(a, called)


def stated_by(a: Reading, others: Sequence[Reading]) -> list[Reading] | None:
    """Those of the other records that state what `a` states, each at least one thing of it; None when one thing is missing."""
    statements = _in_their_names(a, others).statements
    return None if statements.difference(*(o.form.everything for o in others)) else [o for o in others if statements & o.form.everything]


# ── the comparison ────────────────────────────────────────────────────────────────────────────────────────────────────
@dataclass(frozen=True)
class Relation:
    """How a new record stands to a previous one. `same`: two versions of one statement. `more`: what it claims and the
    previous one does not; `less`: the reverse. `form`: they claim the same, but not in the same way. `said`: the previous one
    states all that it states; `holds`: the reverse; `adds`: it holds that and states another thing, more than who has to act."""
    same: bool
    more: Differences
    less: Differences
    form: bool = False
    said: bool = False
    holds: bool = False
    adds: bool = False

    @property
    def equal(self) -> bool:
        return self.said and self.holds

    @property
    def demands_more(self) -> bool:
        """Whether it demands something the previous one does not, or the same in a further case: that must not stay a mere reading of it."""
        return self.adds or self.more.further or DEMAND in self.more.logic | self.more.untold

    @property
    def alike(self) -> bool:
        """Neither text names anything of the passage that the other leaves out."""
        return not (self.more[TEXT] and self.less[TEXT])

    @property
    def told_apart(self) -> bool:
        """Whether each of them says something of the passage that the other does not, in the same respect."""
        return bool(self.more.logic & self.less.logic)

    @property
    def apart(self) -> int:
        """How many things one of them says and the other does not."""
        return sum(len(items) for d in (self.more, self.less) for items in d.by.values())


def compare(new: Reading, previous: Reading) -> Relation:
    more, less = differences(new, previous), differences(previous, new)
    apart = (more.logic | more.untold) & (less.logic | less.untold)
    if new.kind == "definition":
        apart |= {SUBJECT} & (more.every | less.every)  # of another term
    alike = not (more[TEXT] and less[TEXT])
    beyond = _in_their_names(new, [previous]).statements - previous.form.everything if alike else frozenset()
    said, holds = alike and not beyond, alike and stated_by(previous, [new]) is not None
    if said and holds:
        return Relation(True, Differences(), Differences(), said=True, holds=True)
    same = alike and new.kind == previous.kind and new.force == previous.force and not apart \
        and not _two_names(new.text, previous.text, (new.passage, previous.passage))
    return Relation(same, more, less, more.form or less.form or not (more.every or less.every), said, holds,
                    adds=holds and any(who is None for _, who in beyond))
