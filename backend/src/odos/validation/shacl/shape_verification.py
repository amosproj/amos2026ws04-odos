"""Does a generated shape say the same as its rule?

The model that wrote a shape cannot answer that, and neither can a second model that agrees with it. So the shape is compared with something that
is not a model: the logic of the Rule JSON itself, evaluated by `rule_reading`.

1. **A blind reading of the data.** A separate request asks only where the twin records each fact of the rule. It sees the rule and the catalogue, not
   the shape, its analysis or the examples. The answer is a list of paths. It contains no limit, operator, condition or exception: those come from
   the Rule JSON. Units come from the twin.
2. **Every object of the twin.** For each one, shape and rule must not contradict each other.
3. **Changed twins.** Objects of the twin are changed one or two values at a time: exactly at a limit and just beside it, true and false, linked and recorded
   as not linked, stated and missing. The changes are searched so that every condition, exception and comparison of the rule decides the result
   at least once. Data that only the shape reads is changed too: it must make no difference.
4. **The independent examples** (`shape_examples`), written from the text of the rule, must agree with its logic. This finds a Rule JSON that says something else
   than its text.

One contradiction is enough to leave the shape unverified, and so is a condition that no test could decide. There is no correction loop: a shape or a reading
corrected until both agree would prove nothing.

What this cannot find: a property that both readings, independently of each other, take for the wrong fact, and a Rule JSON whose error the shape and the
examples share. The reading is therefore part of the report (`facts`).

A verified shape gives no verdict by itself. `shacl_executor` compares it with the rule again on every run, object by object.
"""

from __future__ import annotations

import json
import logging
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from datetime import date, timedelta
from fractions import Fraction
from typing import Any

import pyshacl
from rdflib import BNode, Graph, Literal, RDF, URIRef, XSD

from odos.validation.shacl.completeness import link_properties
from odos.validation.shacl.isolated import run_isolated
from odos.validation.shacl.query_checks import shape_properties
from odos.validation.shacl.rule_reading import FULFILLED, NOT_APPLICABLE, POSSIBLY_VIOLATED, UNKNOWN, VIOLATED, NotReadable, RuleReading, Step, Trace, TwinData, facts_of
from odos.validation.shacl.shape_examples import Example, example_graph
from odos.validation.shacl.shape_safety import SH
from odos.validation.shacl.sparql_semantics import _exact, with_exact_numbers
from odos.validation.shacl.twin_catalog import TwinCatalog
from odos.validation.shared.models import FactReading
from odos.validation.shared.twin_indexer import TwinGraph, recorded_empty

VERIFIER = "2"
"""Raise it when the comparison changes: shapes verified by an older version are then written and checked again."""
TIME_LIMIT_S = 90.0
_MAX_STATES = 1200
"""Changed twins per class of objects that are evaluated with the rule (cheap)."""
_MAX_TESTS = 100
"""Changed twins per class of objects that are evaluated with the shape as well."""
_BASES = 3
_BAD, _GOOD = (VIOLATED, POSSIBLY_VIOLATED), (FULFILLED, NOT_APPLICABLE)

READING_SYSTEM_PROMPT = """\
You say where an RDF digital twin records the facts that ONE legal rule needs. You get the rule as JSON, the list of its facts, and a catalogue of the whole twin. A program evaluates the logic of the rule itself (limits, conditions, exceptions, negation) with your answer, so give only the place of the data and never the result of the rule.

Answer with one JSON object and nothing else:
{
 "objects": [{"class": "ex:Door", "where": "[ex:external=true]", "why": "a few words"}],
 "unsure": ["ex:Hatch"],
 "facts": {"<name from the list>": {"says": "what the properties literally record", "twin": <expression> | null, "counterexample": "...", "meaning": "same" | "similar" | "absent"}}
}

objects: every class whose objects the rule is about (its `subject`), all kinds of them. "where" only if a value of the object decides whether it is one; leave it out otherwise. The paths of all facts start at these objects, so choose the class the facts belong to. "unsure": classes of which the twin leaves open whether the rule is about them. Name a class only once, and none that the rule is clearly not about.

facts: one entry for every name of the list. Expressions:
- {"path": "ex:frame/ex:width_mm"}: the value at the end of a path of properties. "^ex:doors" follows a link backwards, "." is the object itself. A filter in brackets keeps only some nodes: "ex:lamps[ex:kind=\\"emergency\\"]", "ex:parts[a=ex:Lock]", "ex:doors[ex:lock/ex:electric=true]". For name/value nodes: "ex:has[ex:name=\\"Weight\\"]/ex:value".
- {"stated": "ex:label"}: is something stated at the end of this path (a text that is not empty, a number, a linked object)? For facts of the kind "X is given".
- {"op": "==" | "!=" | "<" | "<=" | ">" | ">=" | "+" | "-" | "*" | "/" | "min" | "max" | "and" | "or" | "not", "args": [expressions, numbers, texts or true/false]}. A number with a unit: {"value": 3, "unit": "m"}. Dates are texts "2025-01-31".
- {"op": "in", "args": [expression, ["a", "b"]]}
- {"op": "all" | "any" | "none" | "count" | "sum" | "min" | "max", "over": "path", "args": [expression]}: over the linked objects at the end of the path; the paths in args start at each of them. "count" needs no args.
- {"cases": [{"when": condition, "then": expression}], "else": expression}
- {"not_recorded": "what"}: a condition that the twin does not record, inside of "and" and "or".
- {"excluded_by": condition}: a fact that the twin does not record, but that is certainly false wherever this recorded condition is true.
"use" says what a fact needs: "objects" a plain {"path": ...} to the linked objects (the program counts them), "condition" an expression that is true or false, "value" one that gives the number or text. A fact named "x[].y" is about one object of the collection x: its paths start there.

Units: write no conversion. The program knows the unit of every property (from its name or a unit stated beside it) and converts.

counterexample: one concrete situation in which the expression has its answer and the fact is nevertheless another one, in a few words. "" if there is none. The recorded values are taken as true and up to date, and the parts marked as not_recorded as unknown, so none of these is a counterexample: a value missing for some objects, a doubt about the data, another wording, that the value was negated, compared, counted or calculated, that it is recorded at a linked object, that a legal text sets further requirements for the same thing.
meaning: "same" if there is no counterexample. "similar" if there is one: another quantity (the level of a floor instead of a height above ground), a neighbouring duty, a planned instead of an actual value, a state that merely makes the fact likely. "absent" if the twin records nothing of it; "twin" is null then.
Read every property literally, by its name, its values and its place in the twin. A legal category (for example a kind of room or machine) is recorded if classes or values decide it for each object.

Facts that the twin rules out: a condition is often settled although the twin does not record it. "Is in a hotel with more than 60 beds" is not recorded in a twin of an office, but it is certainly false there: {"excluded_by": {"op": "==", "args": [{"path": "ex:building/ex:use"}, "office"]}}, meaning "same". Write so whenever a recorded class, use, kind or value makes a condition impossible for an object, also for collections: the hotels a room belongs to, {"excluded_by": ...}, are none in an office. A class rules out as well: {"excluded_by": {"stated": "ex:building[a=ex:Office]"}}. It has to be impossible, not just unlikely or unknown. If some objects could still have the fact, prefer {"op": "and", "args": [recorded part, {"not_recorded": "the rest"}]}."""


def reading_request(rule_text: str, rule: dict[str, Any]) -> str:
    """The question about the facts of a rule. Raises `NotReadable` if its logic cannot be evaluated."""
    known = (rule.get("_v3Context") or {}).get("facts") or {}
    rows = []
    for fact in facts_of(rule):
        stated: dict[str, Any] = known.get(fact.name) or next((v for k, v in known.items() if k.partition(".")[2] == fact.name.partition(".")[2]), {})
        rows.append({"name": fact.key, "use": fact.use, **{k: stated[k] for k in ("label", "description", "unit") if stated.get(k)}})
    return f"{rule_text}\n\nThe facts it needs:\n\n{json.dumps(rows, ensure_ascii=False, separators=(',', ':'))}"


def usable_reading(answer: dict[str, Any]) -> dict[str, Any]:
    """The binding in the answer of the model. A fact that the twin records only similarly counts as not recorded. Raises `ValueError` if a part of the
    answer cannot be read: a class that is silently left out would not be missed later."""
    facts, objects, unsure = answer.get("facts"), answer.get("objects") or [], answer.get("unsure") or []
    if not isinstance(facts, dict):
        raise ValueError("it does not say where the facts are recorded")
    if not isinstance(objects, list) or not all(isinstance(o, dict) and isinstance(o.get("class"), str) and isinstance(o.get("where") or "", str) for o in objects):
        raise ValueError("the classes the rule is about cannot be read")
    if not isinstance(unsure, list) or not all(isinstance(c, str) for c in unsure):
        raise ValueError("the classes it is unsure about cannot be read")
    return {"objects": [{"class": o["class"], "where": o.get("where") or ""} for o in objects], "unsure": unsure,
            "facts": {name: found["twin"] if _is_recorded(found) else None for name, found in facts.items()}}


def _is_recorded(found: Any) -> bool:
    """Does the twin record exactly this fact? Not if the answer names a case in which it is another one."""
    return isinstance(found, dict) and found.get("meaning") == "same" and found.get("twin") is not None and not str(found.get("counterexample") or "").strip()


def facts_read(answer: dict[str, Any]) -> list[FactReading]:
    """The reading in words, for people."""
    rows = [(str(name), found) for name, found in (answer.get("facts") or {}).items() if isinstance(found, dict)]
    return [FactReading(fact=name, records=str(f.get("says") or ""), recorded=_is_recorded(f),
                        difference=str(f.get("counterexample") or "") if f.get("meaning") in ("same", "similar") else "") for name, f in rows]


@dataclass
class Verification:
    """`verified`: the shape agreed with the rule in every test. `reasons`: why not. `classes`: the classes of objects this was shown for."""

    verified: bool = False
    reasons: list[str] = field(default_factory=list)
    classes: list[str] = field(default_factory=list)
    tests: int = 0
    violations: int = 0


def verify_shape(shacl_turtle: str, rule: dict[str, Any], binding: dict[str, Any], catalog: TwinCatalog, twin: Graph,
                 examples: list[Example]) -> Verification:
    """Compares a shape with its rule (see the module text), in a process of its own with a time limit."""
    payload = {
        "data": twin.serialize(format="nt"), "empty": [[str(s), str(p)] for s, p in recorded_empty(twin) if isinstance(s, URIRef)], "shape": shacl_turtle, "rule": rule, "binding": binding, "prefixes": catalog.prefixes, "terms": sorted(catalog.terms),
        "examples": [{"about": e.about, "object": e.object, "expected": e.expected, "turtle": e.turtle} for e in examples]}
    try:
        return Verification(**run_isolated(_verify, payload, TIME_LIMIT_S))
    except (TimeoutError, RuntimeError) as exc:
        return Verification(reasons=[f"The comparison of shape and rule did not finish: {exc}"])


def expected_results(rule: dict[str, Any], binding: dict[str, Any], prefixes: dict[str, str], classes: Iterable[str], twin: Graph) -> dict[str, str]:
    """The result of the rule for every object it may be about, without the shape. Raises only `NotReadable`."""
    try:
        reading = RuleReading(rule, binding, TwinData(twin, prefixes))
        shown = {URIRef(c) for c in classes}
        found = {str(n): reading.outcome(n) if shown & reading.twin.kinds(n) else UNKNOWN for n in reading.subjects()}
        return {**found, **{str(n): UNKNOWN for n in reading.unsure_objects() | reading.overlooked_objects()}}
    except (LookupError, TypeError, ValueError, AttributeError, ArithmeticError) as exc:
        raise NotReadable(f"{type(exc).__name__}: {exc}") from exc


# ── the comparison (runs in a process of its own) ────────────────────────────────────────────────────────────────────

def _verify(payload: dict[str, Any]) -> dict[str, Any]:
    logging.disable(logging.CRITICAL)
    result = Verification()
    try:
        _Comparison(payload, result).run()
    except NotReadable as exc:
        result.reasons.append(f"The rule could not be evaluated on the twin: {exc}.")
    result.verified = not result.reasons
    return vars(result)


Change = tuple[str, Any, Any, Any]
"""("value", object, property, literal or None) or ("link", object, property, object or None): what an object has instead. A value
of None is missing, a link of None is recorded as empty."""


@dataclass
class _State:
    node: Any
    changes: tuple[Change, ...]
    outcome: str
    trace: Trace

    @property
    def key(self) -> tuple[Any, frozenset[Change]]:
        return self.node, frozenset(self.changes)


class _Comparison:
    def __init__(self, payload: dict[str, Any], result: Verification) -> None:
        self.result = result
        self.payload = payload
        data = TwinGraph()
        data.parse(data=payload["data"], format="nt")
        data.recorded_empty = {(URIRef(s), URIRef(p)) for s, p in payload["empty"]}
        self.graph = with_exact_numbers(data)
        self.shape = with_exact_numbers(Graph().parse(data=payload["shape"], format="turtle"))
        self.links = link_properties(self.graph)
        self.twin = TwinData(self.graph, payload["prefixes"])
        self.reading = RuleReading(payload["rule"], payload["binding"], self.twin)
        self.atoms, self.later_cases = _conditions(payload["rule"])
        self.toggled: dict[int, set[bool | None]] = {}
        self.skipped: set[int] = set()
        self.decisive: set[int] = set()
        self.tested: set[int] = set()

    def run(self) -> None:
        self._check_terms()
        if self.result.reasons:
            return
        self._real_objects()
        for cls in self.reading.classes():
            if self.result.reasons:
                return
            self._changed_objects(cls)
        self._examples()
        if not self.result.reasons:
            self._coverage()

    def _fail(self, reason: str) -> None:
        if reason not in self.result.reasons:
            self.result.reasons.append(reason)

    def _check_terms(self) -> None:
        """A reading with a class or property that the twin does not have would call everything unknown. One that looks for a text that the twin uses
        nowhere would find none of these objects, whatever the twin calls them."""
        if not self.reading.classes():
            self._fail("The twin has no class that the rule is certainly about.")
        for cls in self.reading.named_classes():
            if str(cls) not in self.payload["terms"]:
                self._fail(f"The reading of the rule names a class the twin does not have: {_name(cls)}.")
        paths = [self.twin.steps(path) for path in _paths(self.payload["binding"]["facts"])]
        for step in (s for path in [*paths, *self.reading.filters()] for s in _steps(path)):
            if step.predicate not in (None, RDF.type) and str(step.predicate) not in self.payload["terms"]:
                self._fail(f"The reading of the rule names a property the twin does not have: {_name(step.predicate)}.")
            for inner, wanted in step.filters:
                known = self.payload["terms"] if inner[-1].predicate == RDF.type else {str(o) for o in self.graph.objects(None, inner[-1].predicate)}
                if isinstance(wanted, str) and str(wanted) not in known:  # a class, another object or a text
                    self._fail(f"The reading of the rule looks for something the twin does not have: {_name(wanted)}.")

    # -- the twin as it is ----------------------------------------------------------------------------------------------

    def _reported(self, nodes: list[Any] | None = None) -> set[Any]:
        """The objects that the shape reports."""
        _, report, text = pyshacl.validate(self.graph, shacl_graph=self.shape, inference="none", advanced=True, focus_nodes=nodes)
        if not isinstance(report, Graph):
            raise NotReadable(f"the shape failed on a changed twin: {text}")
        return set(report.objects(None, SH.focusNode))

    def _real_objects(self) -> None:
        reported = self._reported()
        subjects = list(self.reading.subjects())
        for node in subjects:
            self._compare(self.reading.outcome(node), node in reported, node, ())
        for node in sorted(reported - set(subjects) - self.reading.unsure_objects(), key=str)[:1]:
            self._fail(f"The shape reports a violation for {_name(node)}, but by the reading of the twin the rule is not about such objects.")

    def _compare(self, expected: str, reported: bool, node: Any, changes: tuple[Change, ...]) -> bool:
        """Compares one result. True if it shows something about the shape: what the rule leaves open, no shape can get wrong, because it stays
        undecided, and a shape may leave a violation open that an exception might excuse."""
        if expected == UNKNOWN or (expected == POSSIBLY_VIOLATED and not reported):
            return False
        self.result.tests += 1
        self.result.violations += expected in _BAD
        if (expected in _BAD) != reported:
            self._contradiction(expected, reported, node, changes)
        return True

    def _contradiction(self, expected: str, reported: bool, node: Any, changes: tuple[Change, ...]) -> None:
        where = f"{_name(node)}" + (f" with {', '.join(_describe(c) for c in changes)}" if changes else "")
        says = {VIOLATED: "is violated", POSSIBLY_VIOLATED: "may be violated", FULFILLED: "is fulfilled", NOT_APPLICABLE: "does not apply"}[expected]
        self._fail(f"For {where} the rule {says}, but the shape reports {'a' if reported else 'no'} violation.")

    # -- changed twins --------------------------------------------------------------------------------------------------

    def _changed_objects(self, cls: Any) -> None:
        states = self._explore(self._bases(cls), cls)
        chosen, pairs = self._choose(states)
        shown: dict[int, bool] = {}
        possible: dict[Any, dict[bool, _State]] = {}
        for state in chosen:
            undo = self._apply(state.changes)
            try:
                reported = state.node in self._reported([state.node])
                if state.outcome == POSSIBLY_VIOLATED:
                    excused = frozenset(c for c in state.changes if c[1:3] not in state.trace.required_reads)
                    possible.setdefault((state.node, excused), {})[reported] = state
                if self._compare(state.outcome, reported, state.node, state.changes):
                    shown[id(state)] = state.outcome in _BAD
            finally:
                undo()
            if self.result.reasons:
                return
        for found in possible.values():
            if len(found) == 2:  # the same object with the same data about exceptions: they cannot be the reason for the silence
                self._contradiction(POSSIBLY_VIOLATED, False, found[False].node, found[False].changes)
                return
        for one, other, conditions in pairs:
            if id(one) in shown and id(other) in shown:
                self.tested |= conditions
        if len(set(shown.values())) == 2:
            self.result.classes.append(str(cls))
            self._unrelated_data(chosen)

    def _bases(self, cls: Any) -> list[_State]:
        """A few objects of the class that differ in their result and have most of the data."""
        found = []
        for node in self.twin.of_class(cls):
            outcome = self.reading.outcome(node)
            found.append(_State(node, (), outcome, self.twin.trace))
        found.sort(key=lambda s: -len(s.trace.reads))
        first = list({s.outcome: s for s in reversed(found)}.values())
        return [*first, *(s for s in found if s not in first)][:max(_BASES, len(first))]

    def _explore(self, bases: list[_State], cls: Any) -> list[_State]:
        """The objects with up to three changes, evaluated with the rule only."""
        states, seen = list(bases), {s.key for s in bases}
        level = list(bases)
        for _ in range(3):
            following: list[_State] = []
            for state in level:
                for change in self._possible_changes(state):
                    key = (state.node, frozenset({*state.changes, change}))
                    if len(states) >= _MAX_STATES or key in seen or any(change[:3] == c[:3] for c in state.changes):
                        continue
                    seen.add(key)
                    child = self._evaluated(state, change)
                    states.append(child)
                    following.append(child)
            # the states that came close to a decision first
            level = sorted(following, key=lambda s: (s.outcome == UNKNOWN, len(s.changes)))
        for state in states:
            for (atom, _), value in state.trace.atoms.items():
                self.toggled.setdefault(atom, set()).add(value)
            self.skipped |= self.later_cases - {a for a, _ in state.trace.atoms}
        return states

    def _evaluated(self, state: _State, change: Change) -> _State:
        changes = (*state.changes, change)
        undo = self._apply(changes)
        try:
            outcome = self.reading.outcome(state.node)
        finally:
            undo()
        return _State(state.node, changes, outcome, self.twin.trace)

    def _apply(self, changes: tuple[Change, ...]) -> Callable[[], None]:
        before, empty = [(s, p, list(self.graph.objects(s, p))) for _, s, p, _ in changes], set(self.twin.empty)
        for kind, subject, predicate, new in changes:
            self.graph.remove((subject, predicate, None))
            self.twin.empty.discard((subject, predicate))
            if new is not None:
                self.graph.add((subject, predicate, new))
            elif kind == "link":
                self.twin.empty.add((subject, predicate))

        def undo() -> None:
            for subject, predicate, objects in before:
                self.graph.remove((subject, predicate, None))
                for value in objects:
                    self.graph.add((subject, predicate, value))
            self.twin.empty = empty
        return undo

    def _possible_changes(self, state: _State) -> list[Change]:
        found: list[Change] = []
        undo = self._apply(state.changes)
        try:
            for subject, predicate in state.trace.reads:
                objects = list(self.graph.objects(subject, predicate))
                if predicate == RDF.type or len(objects) > 1 and any(isinstance(o, Literal) for o in objects):
                    continue
                if predicate in self.links:
                    others = sorted((o for o in set(self.graph.objects(None, predicate)) - set(objects) if not isinstance(o, Literal)), key=str)
                    found += [("link", subject, predicate, o) for o in ([] if (subject, predicate) in self.twin.empty else [None]) + objects[:1] + others[:1]]
                    continue
                known = objects[0] if objects else self._sample(subject, predicate)
                if known is not None:
                    found += [("value", subject, predicate, v) for v in [*self._values(state, subject, predicate, known), *([None] if objects else [known])]
                              if v is None or v not in objects]
        finally:
            undo()
        return list(dict.fromkeys(found))

    def _sample(self, subject: Any, predicate: Any) -> Any:
        """A value for an object without one, if other objects of its class have the property."""
        kinds = set(self.graph.objects(subject, RDF.type))
        return next((o for s, o in sorted(self.graph.subject_objects(predicate), key=str)
                     if isinstance(o, Literal) and kinds & set(self.graph.objects(s, RDF.type))), None)

    def _values(self, state: _State, subject: Any, predicate: Any, known: Any) -> list[Literal]:
        """Values that may change the result."""
        value = known.value
        if isinstance(value, bool):
            return [Literal(not value)]
        number = self._as_number(known)
        if number is not None:
            return [_exact(v) for v in self._limits(state, subject, predicate, known, number)]
        if isinstance(value, date) or _is_day(str(known)):
            return self._days(state, known)
        texts = sorted({str(o) for o in self.graph.objects(None, predicate) if isinstance(o, Literal)} & set(state.trace.constants.get((subject, predicate), ())))
        texts += sorted(state.trace.constants.get((subject, predicate), set()) - set(texts)) + ["", "something else"]
        return [Literal(t, datatype=known.datatype, lang=known.language) for t in texts if t != str(known)]

    @staticmethod
    def _as_number(literal: Literal) -> Fraction | None:
        value = literal.value
        if value is None or isinstance(value, bool) or literal.ill_typed or type(value).__name__ not in ("int", "float", "Decimal", "long"):
            return None
        return Fraction(str(value))

    def _limits(self, state: _State, subject: Any, predicate: Any, known: Literal, number: Fraction) -> list[Literal]:
        """The values at which a comparison of the rule turns, and the next ones on both sides."""
        others = [c for c in state.changes if c[1:3] != (subject, predicate)]
        # JSON writes 25 and 42.5 in one column: whole numbers only if no object has another value there
        whole = all(o.datatype == XSD.integer for o in (known, *self.graph.objects(None, predicate)) if isinstance(o, Literal))
        base = _State(state.node, tuple(others), state.outcome, state.trace)
        moved = [self._evaluated(base, ("value", subject, predicate, _exact(_number_like(known, number + step)))).trace.gaps for step in (0, 1)]
        points: set[Fraction] = set()
        for key, gap in moved[0].items():
            slope = moved[1].get(key, gap) - gap
            if slope:
                points.add(number - gap / slope)
        found: set[Fraction] = set()
        for point in points:
            step = Fraction(1) if whole else max(abs(point) / 1000, Fraction(1, 1000))
            exact = point if _finite(point) and (not whole or point.denominator == 1) else None
            middle = Fraction(round(point / step)) * step if exact is None else exact
            found |= {middle - step, middle, middle + step}
        return [_number_like(known, v) for v in sorted(found or {number * 2 + 1, Fraction(0)}) if v != number]

    def _days(self, state: _State, known: Literal) -> list[Literal]:
        """The dates in the twin and those at which a comparison of the rule turns, with the days before and after them."""
        days = sorted({date.fromisoformat(str(o)) for o in self.graph.objects() if isinstance(o, Literal) and _is_day(str(o))})[:6]
        if _is_day(str(known)):
            days = [*{date.fromisoformat(str(known)) - timedelta(int(gap)) for gap in state.trace.gaps.values() if gap.denominator == 1 and abs(gap) < 40000}, *days]
        return [Literal(d.isoformat(), datatype=known.datatype) for day in days for d in (day - timedelta(1), day, day + timedelta(1)) if d.isoformat() != str(known)]

    def _choose(self, states: list[_State]) -> tuple[list[_State], list[tuple[_State, _State, set[int]]]]:
        """Per condition of the rule, the changes that decide the result by it, with everything else that was tried on the same value, and one state
        for every other combination of answers. Also the pairs of states between which a condition decides."""
        known = {s.key: s for s in states}
        tried: dict[tuple[Any, frozenset[Change], Any], list[_State]] = {}
        for state in states:
            for change in state.changes:
                tried.setdefault((state.node, frozenset(state.changes) - {change}, change[1:3]), []).append(state)
        chosen: dict[int, _State] = {id(s): s for s in states if not s.changes}
        used: dict[tuple[int, str], int] = {}
        pairs = []
        for (node, others, _), found in tried.items():
            before = known.get((node, others))
            if before is None or before.outcome == UNKNOWN:
                continue
            for state in found:
                if state.outcome == UNKNOWN or (state.outcome in _BAD) == (before.outcome in _BAD):
                    continue
                flipped = {a for a in {k[0] for k in (*state.trace.atoms, *before.trace.atoms)} if _values_of(state.trace, a) != _values_of(before.trace, a)}
                self.decisive |= flipped
                if not any(used.get((a, before.outcome), 0) < 2 for a in flipped) or len(chosen) >= _MAX_TESTS:
                    continue
                for atom in flipped:
                    used[atom, before.outcome] = used.get((atom, before.outcome), 0) + 1
                pairs.append((before, state, flipped))
                chosen |= {id(s): s for s in (before, *found)}
        seen = {_situation(s) for s in chosen.values()}
        for state in sorted(states, key=lambda s: len(s.changes)):
            if state.outcome != UNKNOWN and len(chosen) < _MAX_TESTS and (situation := _situation(state)) not in seen:
                seen.add(situation)
                chosen[id(state)] = state
        return list(chosen.values()), pairs

    def _unrelated_data(self, chosen: list[_State]) -> None:
        """Changes what only the shape reads. The rule does not name it, so the result must stay."""
        read_by_shape = shape_properties(self.shape) - {RDF.type}
        for wanted in (_BAD, (FULFILLED,)):
            state = next((s for s in chosen if s.outcome in wanted), None)
            if state is None:
                continue
            undo = self._apply(state.changes)
            try:
                nodes = _around(self.graph, state.node)
                triples = [(s, p, o) for s in nodes for p, o in sorted(self.graph.predicate_objects(s), key=str)
                           if p in read_by_shape and (s, p) not in state.trace.reads]
            finally:
                undo()
            for subject, predicate, value in triples[:12]:
                if isinstance(value, Literal):
                    number = self._as_number(value)
                    options = [Literal(not value.value)] if isinstance(value.value, bool) else [
                        _exact(_number_like(value, n)) for n in (Fraction(0), number * 1000 + 1)] if number is not None else [Literal("something else")]
                else:
                    options = [None]
                for option in options:
                    child = self._evaluated(state, ("value" if isinstance(value, Literal) else "link", subject, predicate, option))
                    if child.outcome != state.outcome:
                        continue
                    undo = self._apply(child.changes)
                    try:
                        reported = state.node in self._reported([state.node])
                    finally:
                        undo()
                    self._compare(child.outcome, reported, state.node, child.changes)

    # -- examples and coverage ------------------------------------------------------------------------------------------

    def _examples(self) -> None:
        """The examples come from the text of the rule. If they contradict its logic, one of the two misreads the text."""
        for case in self.payload["examples"]:
            found = example_graph(case, self.payload["prefixes"], set(self.payload["terms"]))
            if found is None or case["expected"] not in ("violation", "no violation"):
                continue
            graph, node = found
            reading = RuleReading(self.payload["rule"], self.payload["binding"], TwinData(with_exact_numbers(graph), self.payload["prefixes"]))
            outcome = reading.outcome(node)
            if outcome in (VIOLATED, *_GOOD) and (outcome == VIOLATED) != (case["expected"] == "violation"):
                self._fail(f"An independent example expects {case['expected']} for \"{case['about']}\", but by its logic the rule {'is' if outcome == VIOLATED else 'is not'} violated.")

    def _coverage(self) -> None:
        if not self.result.classes:
            self._fail("The twin does not record enough of what the rule needs to test the shape on both a violation and a case without one.")
        for atom, node in self.atoms.items():
            seen = self.toggled.get(atom, set()) - {None}
            if not seen or (len(seen) == 1 and self._cannot_change(node)):
                continue  # never known, so no result rests on it; or no value of the twin can make it another one
            if atom in self.skipped:
                seen = seen | {False}  # an earlier case was taken instead
            if len(seen) == 1 or (atom in self.decisive and atom not in self.tested):
                self._fail(f"A part of the rule could not be tested: {node.get('fact') or json.dumps(node, ensure_ascii=False)[:160]}.")

    def _cannot_change(self, node: dict[str, Any]) -> bool:
        """Is a condition answered by the classes of the twin alone ("the building is a school"), or can the twin only rule it out? A shape is
        not used again for a twin with other classes."""
        used = self.reading.expressions(node)
        if any(word in json.dumps(used) for word in ("not_recorded", "excluded_by")):
            return True
        return bool(used) and None not in used and all(step.predicate in (None, RDF.type) or step.predicate in self.links
                                                       for path in _paths(used) for step in _steps(self.twin.steps(path)))


# ── helpers ──────────────────────────────────────────────────────────────────────────────────────────────────────────

def _situation(state: _State) -> Any:
    """The answers to all conditions, and where the values are: on which side of each limit, exactly on it or just beside it."""
    return (state.outcome, frozenset((a, v) for (a, _), v in state.trace.atoms.items()),
            frozenset((k[0], (gap > 0) - (gap < 0), k in state.trace.close) for k, gap in state.trace.gaps.items()))


def _values_of(trace: Trace, atom: int) -> set[bool | None]:
    return {v for (a, _), v in trace.atoms.items() if a == atom}


def _conditions(rule: dict[str, Any]) -> tuple[dict[int, dict[str, Any]], set[int]]:
    """Every comparison and every true/false fact in the logic of a rule, by id. And which of them decide on a second or later case."""
    found: dict[int, dict[str, Any]] = {}
    later: set[int] = set()

    def walk(node: Any, condition: bool) -> None:
        if isinstance(node, list):
            for value in node:
                walk(value, condition)
        if not isinstance(node, dict):
            return
        op = node.get("op")
        if (condition and isinstance(node.get("fact"), str)) or op in ("==", "!=", "<", "<=", ">", ">=", "between", "in", "not_in"):
            found[id(node)] = node
        for i, case in enumerate(node.get("cases") or []):
            before = set(found)
            walk(case.get("when"), True)
            if i:
                later.update(found.keys() - before)
            walk(case.get("then"), condition)
        walk(node.get("else"), condition)
        walk(node.get("args"), op in ("and", "or", "not", "all", "any", "none", "count"))

    context = rule.get("_v3Context") or {}
    for part in [rule, *(rule.get("exceptions") or []), *(context.get("derogations") or []), *(context.get("scopes") or [])]:
        for key in ("when", "require", "for", "unless"):
            walk(part.get(key), True)
        for inner in part.get("exceptions") or [] if part is not rule else []:
            walk(inner.get("when"), True)
    return found, later


def _paths(expression: Any) -> Iterable[str]:
    if isinstance(expression, dict):
        yield from (expression[k] for k in ("path", "stated", "over") if isinstance(expression.get(k), str))
        for value in expression.values():
            yield from _paths(value)
    elif isinstance(expression, list):
        for value in expression:
            yield from _paths(value)


def _steps(path: tuple[Step, ...]) -> Iterable[Step]:
    """The steps of a path and of its filters."""
    for step in path:
        yield step
        for inner, _ in step.filters:
            yield from _steps(inner)


def _around(graph: Graph, node: Any) -> list[Any]:
    """The object, what it links to within two steps, and what links to it."""
    found = [node]
    for _ in range(2):
        found += [o for n in list(found) for _, o in sorted(graph.predicate_objects(n), key=str) if isinstance(o, (URIRef, BNode)) and o not in found and (o, None, None) in graph]
    return list(dict.fromkeys([*found, *sorted(graph.subjects(None, node), key=str)]))[:40]


def _finite(number: Fraction) -> bool:
    """Has the number a short decimal form?"""
    return (number * 10**6).denominator == 1


def _number_like(literal: Literal, number: Fraction) -> Literal:
    text = str(number.numerator) if number.denominator == 1 else f"{float(round(number, 9)):.9f}".rstrip("0")
    datatype = XSD.decimal if literal.datatype == XSD.integer and number.denominator != 1 else literal.datatype
    return Literal(text, datatype=datatype, normalize=False)


def _is_day(text: str) -> bool:
    try:
        return len(text) == 10 and bool(date.fromisoformat(text))
    except ValueError:
        return False


def _name(term: Any) -> str:
    return str(term).rsplit("#", 1)[-1].rsplit("/", 1)[-1].rsplit(":", 1)[-1]


def _describe(change: Change) -> str:
    kind, subject, predicate, new = change
    return f"{_name(predicate)} of {_name(subject)} " + (("missing" if kind == "value" else "empty") if new is None else f"= {new if kind == 'value' else _name(new)}")
