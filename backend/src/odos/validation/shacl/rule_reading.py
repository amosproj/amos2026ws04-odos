"""What a rule says about each object of a twin, calculated from the logic of its Rule JSON 3.0 record and without any SHACL.

`RuleReading` puts two things together:

* **The logic of the rule**: `when`, `require`, exceptions, derogations, scopes, limits and units, as the Rule JSON states them. It is evaluated
  here with three values (true, false, unknown), as `Documentation/rule-json-3.md` §2 defines it. No model takes part in that.
* **A binding**: where the twin records each fact of the rule, as an expression over paths (`{"path": "ex:door/ex:width_mm"}`). A model writes it
  without seeing the shape (`shape_verification`). It holds no limit and no duty of the rule, only the place of the data.

The unit of a number is never taken from the model. It is read from the twin (`stated_unit`), and the calculation is checked for
dimensions: a height without a stated unit cannot be compared with 2.4 m, and the rule stays unverified.

What is not recorded is unknown, never "no" and never "none". That holds for links to other objects as well: a room without a link to a window has none
only if the twin says so (`recorded_empty`). If links are recorded, they are taken as complete. This is stricter than `completeness`, which has to
judge a shape without knowing the rule. What cannot be evaluated raises `NotReadable`; nothing is guessed.

A result does not always need every value. What the missing ones can be is worked out instead: the larger of 23 bar and an unknown pressure is at least
23 bar (`Range`), and a requirement that is met cannot be violated, whether an unrecorded exception applies or not (`NOT_VIOLATED`).
"""

from __future__ import annotations

import itertools
import json
import math
import re
from calendar import monthrange
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from datetime import date, timedelta
from decimal import Decimal
from fractions import Fraction
from typing import Any, NoReturn

from rdflib import Graph, Literal, RDF, RDFS, URIRef

from odos.rule_json import units
from odos.validation.shared.twin_indexer import recorded_empty

FULFILLED, VIOLATED, NOT_APPLICABLE, UNKNOWN = "fulfilled", "violated", "not_applicable", "unknown"
POSSIBLY_VIOLATED = "possibly_violated"
"""The requirement is not met, but it is unknown whether the rule applies or an exception excuses that."""
NOT_VIOLATED = "not_violated"
"""The requirement is met. It is unknown whether the rule applies at all, but it makes no difference."""
_MODALITIES = {"must": (FULFILLED, VIOLATED), "must_not": (VIOLATED, FULFILLED), "should": (FULFILLED, VIOLATED), "should_not": (VIOLATED, FULFILLED)}
_LEAVES_FOR_PEOPLE = ("evidence", "judgement", "unresolved", "action", "rule")
_COMPARISONS = ("==", "!=", "<", "<=", ">", ">=")
_MAX_OPEN_EXCEPTIONS = 6


class NotReadable(Exception):
    """The rule or its binding cannot be evaluated, so nothing can be said about any object."""


@dataclass(frozen=True)
class Number:
    """An exact number in base units. `dim` None: the sum of nothing, which is zero in any unit."""

    value: Fraction
    dim: units.Dim | None = ()


@dataclass(frozen=True)
class Range:
    """A number of which only a bound is known. At least one of the two is given, and the number can be equal to it."""

    low: Fraction | None
    high: Fraction | None
    dim: units.Dim | None = ()


@dataclass(frozen=True)
class Period:
    """The time from one day to another. It is compared by the calendar: ten years after 2020-02-29 is 2030-02-28."""

    start: date
    end: date


@dataclass
class Trace:
    """What one evaluation read and decided. `atoms`: truth value of each condition of the rule; `gaps`: left minus right side of each
    comparison of numbers, `close` if the two are nearly equal. All by (condition, object it was asked about)."""

    atoms: dict[tuple[int, Any], bool | None] = field(default_factory=dict)
    gaps: dict[tuple[int, Any], Fraction] = field(default_factory=dict)
    close: set[tuple[int, Any]] = field(default_factory=set)
    reads: dict[tuple[Any, Any], None] = field(default_factory=dict)
    constants: dict[tuple[Any, Any], set[str]] = field(default_factory=dict)
    required_reads: frozenset[tuple[Any, Any]] = frozenset()
    """The part of `reads` that the rule needs without its exceptions."""


# ── three values ─────────────────────────────────────────────────────────────────────────────────────────────────────

def _not(value: bool | None) -> bool | None:
    return None if value is None else not value


def _all(values: list[bool | None]) -> bool | None:
    return False if False in values else None if None in values else True


def _any(values: list[bool | None]) -> bool | None:
    return True if True in values else None if None in values else False


def _truth(value: Any) -> bool | None:
    if value is None or isinstance(value, bool):
        return value
    raise NotReadable(f"{value!r} is used as a condition, but it is not true or false")


# ── the twin ─────────────────────────────────────────────────────────────────────────────────────────────────────────

_UNIT_NAMES = {
    **{u.lower(): u for u in ("m", "mm", "cm", "dm", "km", "m2", "mm2", "cm2", "m3", "l", "ml", "g", "kg", "t", "s", "h", "min", "bar", "mbar", "Pa", "kPa",
                              "MPa", "hPa", "N", "kN", "W", "kW", "V", "kV", "A", "Hz", "kHz", "K", "deg", "lx", "lm", "dB", "ohm", "kohm", "kWh", "J", "kJ")},
    "c": "Cel", "degc": "Cel", "celsius": "Cel", "cel": "Cel", "percent": "%", "pct": "%", "dba": "dB(A)", "rpm": "1/min", "m3h": "m3/h", "sqm": "m2",
    "metre": "m", "metres": "m", "meter": "m", "meters": "m", "millimetre": "mm", "millimetres": "mm", "millimeter": "mm", "millimeters": "mm",
    "centimetre": "cm", "centimetres": "cm", "centimeter": "cm", "centimeters": "cm", "kilogram": "kg", "kilograms": "kg", "hours": "h", "seconds": "s",
    "minutes": "min", "days": "d", "months": "month", "years": "year"}
"""How names of properties write a unit. Codes that differ only in upper and lower case (mW and MW) are left out."""
_LAST_PART = re.compile(r"(?:[_\-.]|(?<=[a-z]))([A-Z]?[A-Za-z]*[0-9]?[A-Za-z]?)$")


def _unit_code(text: str) -> str | None:
    """The unit that a text or the last part of an IRI is, as a whole."""
    text = text.strip()
    if text.lower() in _UNIT_NAMES:
        return _UNIT_NAMES[text.lower()]
    return text if units.is_known(text) else None


def _local(iri: Any) -> str:
    return re.split(r"[#/:]", str(iri))[-1]


def stated_unit(graph: Graph, node: Any, predicate: Any) -> str | None:
    """The unit the twin itself states for a number: in the name of the property (`height_mm`), in a property of the same node that is
    called a unit (`unit "mm"`, `unitCode unit:MilliM`), or in what the twin says about the property."""
    for subject in (node, predicate):
        found = {code for p, o in graph.predicate_objects(subject) if "unit" in _local(p).lower()
                 and (code := _unit_code(str(o) if isinstance(o, Literal) else _local(o))) is not None}
        if found:
            return found.pop() if len(found) == 1 else None
    name = _local(predicate)
    for part in ("_".join(re.split(r"[_\-.]", name)[-2:]).replace("_", ""), *(m[1] for m in _LAST_PART.finditer(name))):
        if part != name and part.lower() in _UNIT_NAMES:
            return _UNIT_NAMES[part.lower()]
    return None


@dataclass(frozen=True)
class Step:
    predicate: URIRef | None  # None: the object itself (".")
    inverse: bool = False
    filters: tuple[tuple[tuple[Step, ...], Any], ...] = ()
    """(path from the object, value that has to be at its end; None: anything; a tuple: one of these)"""

    def kind(self) -> Any:
        """The class that a filter `[a=ex:Door]` asks for."""
        return next((wanted for path, wanted in self.filters if path[0].predicate == RDF.type), None)


_NAME = r"<[^<>\s]+>|[A-Za-z_][\w\-]*:[A-Za-z_][\w.\-]*|a(?=\s*=)"
_TOKEN = re.compile(rf'\s*(?:(?P<in>in(?=\s*\[))|(?P<name>{_NAME})|(?P<text>"(?:[^"\\]|\\.)*")|(?P<number>-?\d+(?:\.\d+)?)|(?P<bool>true|false)|(?P<mark>[\^/\[\]=.,]))')


def parse_path(text: str, prefixes: dict[str, str]) -> tuple[Step, ...]:
    """`ex:door/ex:width_mm`, `^ex:rooms` (against the direction of the link), `ex:lamps[ex:kind="safety"]`, `ex:parts[a=ex:Valve]`,
    `ex:lamps[ex:kind in ["safety", "exit"]]`, `ex:doors[ex:lock]` (those with a lock), `.` (the object itself)."""
    tokens: list[tuple[str, str]] = []
    position = 0
    while text[position:].strip():
        match = _TOKEN.match(text, position)
        if match is None or match.lastgroup is None:
            raise NotReadable(f"the path {text!r} cannot be read")
        tokens.append((match.lastgroup, match[match.lastgroup]))
        position = match.end()

    def take(kind: str, value: str | None = None) -> str:
        if not tokens or tokens[0][0] != kind or (value is not None and tokens[0][1] != value):
            raise NotReadable(f"the path {text!r} cannot be read")
        return tokens.pop(0)[1]

    def name() -> URIRef:
        found = take("name")
        if found == "a":
            return RDF.type
        if found.startswith("<"):
            return URIRef(found[1:-1])
        prefix, _, local = found.partition(":")
        if prefix not in prefixes:
            raise NotReadable(f"the prefix of {found} is not known")
        return URIRef(prefixes[prefix] + local)

    def constant() -> Any:
        kind = tokens[0][0] if tokens else ""
        value = json.loads(take(kind)) if kind in ("text", "number", "bool") else name()
        return Number(units.exact(value)) if isinstance(value, (int, float)) and not isinstance(value, bool) else value

    def path() -> tuple[Step, ...]:
        steps: list[Step] = []
        while True:
            inverse = tokens[:1] == [("mark", "^")] and bool(tokens.pop(0))
            predicate = None if not inverse and tokens[:1] == [("mark", ".")] and tokens.pop(0) else name()
            filters: list[tuple[tuple[Step, ...], Any]] = []
            while tokens[:1] == [("mark", "[")]:
                tokens.pop(0)
                key: tuple[Step, ...] = path()
                wanted: Any = None
                if tokens[:1] == [("mark", "=")]:
                    tokens.pop(0)
                    wanted = constant()
                elif tokens[:1] == [("in", "in")]:
                    tokens.pop(0)
                    take("mark", "[")
                    listed = [constant()]
                    while tokens[:1] == [("mark", ",")]:
                        tokens.pop(0)
                        listed.append(constant())
                    take("mark", "]")
                    wanted = tuple(listed)
                take("mark", "]")
                filters.append((key, wanted))
            steps.append(Step(predicate, inverse, tuple(filters)))
            if tokens[:1] != [("mark", "/")]:
                return tuple(steps)
            tokens.pop(0)

    found = path()
    if tokens:
        raise NotReadable(f"the path {text!r} cannot be read")
    return found


_DATE = re.compile(r"\d{4}-\d{2}-\d{2}")


def _plain(literal: Literal) -> Any:
    """The value of a literal without its unit; None if it cannot be read."""
    value = literal.value
    if literal.ill_typed or (value is None and literal.datatype is not None):
        return None
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float, Decimal)):
        return Fraction(repr(value)) if isinstance(value, float) and math.isfinite(value) else None if isinstance(value, float) else Fraction(value)
    return str(literal) if str(literal).strip() else None  # an empty text states nothing


class TwinData:
    """Reads values from a twin graph and notes what it read. `empty`: the relations of objects that the twin records as empty."""

    def __init__(self, graph: Graph, prefixes: dict[str, str]) -> None:
        self.graph, self.prefixes = graph, prefixes
        self.empty = recorded_empty(graph)
        self.trace = Trace()
        self._paths: dict[str, tuple[Step, ...]] = {}
        self._units: dict[tuple[Any, Any], str | None] = {}

    def steps(self, path: str) -> tuple[Step, ...]:
        if path not in self._paths:
            self._paths[path] = parse_path(path, self.prefixes)
        return self._paths[path]

    def kinds(self, node: Any) -> set[Any]:
        """The classes of an object, with those they are subclasses of."""
        return {c for kind in self.graph.objects(node, RDF.type) for c in self.graph.transitive_objects(kind, RDFS.subClassOf)}

    def of_class(self, cls: Any) -> list[Any]:
        """The objects of a class and of its subclasses."""
        return sorted({n for kind in self.graph.transitive_subjects(RDFS.subClassOf, cls) for n in self.graph.subjects(RDF.type, kind)}, key=str)

    def follow(self, node: Any, path: str) -> list[tuple[Any, Any, Any]] | None:
        """(object, property, value) at the end of a path; None if something on the way is not recorded."""
        return self._walk(node, self.steps(path))

    def _walk(self, node: Any, steps: tuple[Step, ...]) -> list[tuple[Any, Any, Any]] | None:
        ends: list[tuple[Any, Any, Any]] = [(None, None, node)]
        for step in steps:
            reached: list[tuple[Any, Any, Any]] = []
            for _, _, here in ends:
                if isinstance(here, Literal):
                    raise NotReadable("a path goes on after a value")
                if step.predicate is None:
                    reached.append((None, None, here))
                elif step.inverse:
                    linking = [(s, step.predicate, s) for s in self.graph.subjects(step.predicate, here)]
                    if not linking:
                        return None
                    reached += linking
                else:
                    self.trace.reads[here, step.predicate] = None
                    stated = list(self.graph.objects(here, step.predicate))
                    found = [o for o in stated if o != RDF.nil]  # the empty list of RDF
                    if not stated and (here, step.predicate) not in self.empty:
                        return None
                    reached += [(here, step.predicate, o) for o in found]
            ends = []
            for end in dict.fromkeys(reached):
                kept = self.has_all(end[2], step)
                if kept is None:
                    return None
                if kept:
                    ends.append(end)
        return ends

    def has_all(self, node: Any, step: Step) -> bool | None:
        """Does an object pass the filters of a step? None: not recorded."""
        return _all([self._has(node, path, wanted) for path, wanted in step.filters])

    def _has(self, node: Any, path: tuple[Step, ...], wanted: Any) -> bool | None:
        if isinstance(wanted, tuple):
            return _any([self._has(node, path, one) for one in wanted])
        if len(path) == 1 and path[0].predicate == RDF.type and not path[0].inverse:
            self.trace.reads[node, RDF.type] = None
            kinds = self.kinds(node)
            return wanted in kinds if kinds else None
        found = self._walk(node, path)
        if found is None:
            return None
        if wanted is None or not found:
            return bool(found)
        if isinstance(wanted, URIRef):
            # a value instead of an object says nothing about the object that is looked for
            return True if wanted in {end[2] for end in found} else None if any(isinstance(end[2], Literal) for end in found) else False
        plain = wanted.value if isinstance(wanted, Number) else wanted
        for owner, predicate, _ in found:
            self.trace.constants.setdefault((owner, predicate), set()).add(str(plain))
        values = [_plain(end[2]) if isinstance(end[2], Literal) else None for end in found]
        alike = [v for v in values if type(v) is type(plain)]
        return True if plain in alike else None if len(alike) < len(values) else False

    def value(self, node: Any, path: str) -> Any:
        """The single value at the end of a path; None if it is not recorded or not unique."""
        found = self.follow(node, path)
        if not found or len({e[2] for e in found}) != 1:
            return None
        owner, predicate, literal = found[0]
        if not isinstance(literal, Literal):
            raise NotReadable(f"the path {path} leads to an object, not to a value")
        plain = _plain(literal)
        if not isinstance(plain, Fraction):
            return plain
        if (owner, predicate) not in self._units:
            self._units[owner, predicate] = stated_unit(self.graph, owner, predicate)
        code = self._units[owner, predicate]
        if code is None:
            return Number(plain)
        unit = units.parse(code)
        return Number(plain * unit.factor + unit.offset, unit.dim)


# ── expressions ──────────────────────────────────────────────────────────────────────────────────────────────────────

class _Expressions:
    """The expression language of Rule JSON 3.0. The leaves (`{"fact"}` or `{"path"}`) and the objects of a collection are up to the subclass."""

    empty_sum: Number | None = None

    def __init__(self, twin: TwinData) -> None:
        self.twin = twin

    def leaf(self, node: dict[str, Any], env: Any) -> Any:
        raise NotReadable(f"the expression {json.dumps(node, ensure_ascii=False)[:120]} is not supported")

    def items(self, node: dict[str, Any], env: Any) -> list[tuple[Any, Any]] | None:
        """(object, environment for the inner expression) for every object of the collection; None if it is not recorded."""
        raise NotImplementedError

    def at(self, env: Any) -> Any:
        """The object the expression is asked about."""
        raise NotImplementedError

    def value(self, node: Any, env: Any) -> Any:
        if node is None or isinstance(node, (bool, str)):
            return node
        if isinstance(node, (int, float)):
            return Number(units.exact(node))
        if not isinstance(node, dict):
            raise NotReadable(f"{node!r} is no expression")
        if "op" in node:
            return self._operation(node, env)
        if "cases" in node:
            for case in node["cases"]:
                applies = self.truth(case["when"], env)
                if applies is None:
                    return None
                if applies:
                    return self.value(case["then"], env)
            return self.value(node["else"], env) if "else" in node else None
        if "value" in node:
            if isinstance(node["value"], bool) or not isinstance(node["value"], (int, float)):
                return node["value"]
            try:
                return Number(*units.to_base(node["value"], node.get("unit") or "1"))
            except units.UnknownUnit as exc:
                raise NotReadable(str(exc)) from exc
        if isinstance(node.get("date"), str):
            return node["date"]
        return self.leaf(node, env)

    def truth(self, node: Any, env: Any) -> bool | None:
        """The truth value of a condition. A condition that is no comparison is noted as such, with the object it is about."""
        found = _truth(self.value(node, env))
        if isinstance(node, dict) and "op" not in node and "cases" not in node:
            self.twin.trace.atoms[id(node), self.at(env)] = found
        return found

    def _operation(self, node: dict[str, Any], env: Any) -> Any:
        op, args = node["op"], node.get("args") or []
        if "over" in node:
            return self._aggregate(op, node, args, env)
        if op in ("and", "or"):
            if not args:
                raise NotReadable(f"{op!r} of nothing is no condition")
            return (_all if op == "and" else _any)([self.truth(a, env) for a in args])
        if op == "not":
            return _not(self.truth(args[0], env))
        if op in ("in", "not_in"):
            listed = args[1]["value"] if isinstance(args[1], dict) and "value" in args[1] else args[1]
            found = _any([self._compare("==", self.value(args[0], env), self.value(m, env)) for m in listed])
            result = found if op == "in" else _not(found)
        elif op in _COMPARISONS and len(args) == 2:
            result = self._compare(op, self.value(args[0], env), self.value(args[1], env), (id(node), self.at(env)))
            self._note_constants(args, env)
        elif op == "between":
            low, middle, high = (self.value(a, env) for a in args)
            bounds = node.get("bounds") or "[]"
            result = _all([self._compare(">=" if bounds[0] == "[" else ">", middle, low, (id(node), self.at(env))),
                           self._compare("<=" if bounds[1] == "]" else "<", middle, high, (id(args), self.at(env)))])
        else:
            return self._calculate(op, [self.value(a, env) for a in args])
        self.twin.trace.atoms[id(node), self.at(env)] = result
        return result

    def _note_constants(self, args: list[Any], env: Any) -> None:
        """The texts that a value of the twin is compared with: a test tries them all."""
        texts = {a for a in args if isinstance(a, str)}
        for path in (a["path"] for a in args if texts and isinstance(a, dict) and isinstance(a.get("path"), str)):
            for owner, predicate, _ in self.twin.follow(env, path) or []:
                self.twin.trace.constants.setdefault((owner, predicate), set()).update(texts)

    def _compare(self, op: str, left: Any, right: Any, key: tuple[int, Any] | None = None) -> bool | None:
        if left is None or right is None:
            return None
        if isinstance(left, Period) or isinstance(right, Period):
            return self._compare_period(op, left, right, key)
        if isinstance(left, (Number, Range)) and isinstance(right, (Number, Range)):
            if None not in (left.dim, right.dim) and left.dim != right.dim:
                raise NotReadable(f"a value in {units.describe(left.dim)} is compared with one in {units.describe(right.dim)}: "
                                  "the twin does not state the unit, or it is another quantity")
            if isinstance(left, Range) or isinstance(right, Range):
                return self._compare_range(op, left, right, key)
            left, right = left.value, right.value
            if key is not None:
                self.twin.trace.gaps[key] = left - right
                if abs(left - right) * 200 <= max(abs(left), abs(right)):
                    self.twin.trace.close.add(key)
        elif type(left) is not type(right):
            raise NotReadable(f"{left!r} cannot be compared with {right!r}")
        elif isinstance(left, str) and op not in ("==", "!="):
            days = [_day(left), _day(right)]
            if None in days:
                return None
            left, right = days
            if key is not None:  # in days
                self.twin.trace.gaps[key] = Fraction((left - right).days)
                if abs((left - right).days) <= 1:
                    self.twin.trace.close.add(key)
        return {"==": left == right, "!=": left != right}[op] if op in ("==", "!=") else {
            "<": left < right, "<=": left <= right, ">": left > right, ">=": left >= right}[op]

    def _compare_range(self, op: str, left: Any, right: Any, key: tuple[int, Any] | None) -> bool | None:
        """A comparison in which only a bound of a number is known: true or false if it is the same for every possible number."""
        low, high = _minus(_ends(left), _ends(right))  # of the difference
        bound = low if low is not None else high
        if key is not None and bound is not None:
            self.twin.trace.gaps[key] = bound
        if op in ("==", "!="):
            apart = (low is not None and low > 0) or (high is not None and high < 0)
            return (op == "!=") if apart else None
        if op in ("<", ">="):
            less = True if high is not None and high < 0 else False if low is not None and low >= 0 else None
            return less if op == "<" else _not(less)
        more = True if low is not None and low > 0 else False if high is not None and high <= 0 else None
        return more if op == ">" else _not(more)

    def _compare_period(self, op: str, left: Any, right: Any, key: tuple[int, Any] | None) -> bool | None:
        """The time between two days against a duration or another such time."""
        if isinstance(right, Period) and isinstance(left, Number):
            return self._compare({"<": ">", "<=": ">=", ">": "<", ">=": "<="}.get(op, op), right, left, key)
        if isinstance(left, Period) and isinstance(right, Period):
            days = (left.end - left.start).days - (right.end - right.start).days
        elif isinstance(left, Period) and isinstance(right, Number):
            days = (left.end - _later(left.start, right)).days
        else:
            raise NotReadable("the time between two days is compared with something that is no duration")
        if key is not None:
            self.twin.trace.gaps[key] = Fraction(days)
            if abs(days) <= 1:
                self.twin.trace.close.add(key)
        return {"==": days == 0, "!=": days != 0, "<": days < 0, "<=": days <= 0, ">": days > 0, ">=": days >= 0}[op]

    def _calculate_days(self, op: str, values: list[Any]) -> Any:
        """`day - day` is a period, `day + duration` and `day - duration` are days."""
        day = _day(values[0]) if isinstance(values[0], str) else None
        if op == "+" and day is None and len(values) == 2 and isinstance(values[1], str):
            return self._calculate_days(op, [values[1], values[0]])
        if op not in ("+", "-") or len(values) != 2 or isinstance(values[1], (bool, Range, Period)):
            raise NotReadable(f"the operation {op!r} is not supported for {values!r}")
        if isinstance(values[1], str) and op == "-":
            other = _day(values[1])
            return None if day is None or other is None else Period(other, day)
        if day is None:
            if _DATE.fullmatch(str(values[0])) is None and isinstance(values[0], str):
                return None  # a text that states no day
            raise NotReadable(f"the operation {op!r} is not supported for {values!r}")
        if not isinstance(values[1], Number):
            raise NotReadable(f"the operation {op!r} is not supported for {values!r}")
        return _later(day, values[1] if op == "+" else Number(-values[1].value, values[1].dim)).isoformat()

    def _calculate(self, op: str, values: list[Any]) -> Any:
        if op in ("min", "max") and any(v is None or isinstance(v, Range) for v in values):
            return _extreme(op, values)
        if any(v is None for v in values):
            return None
        if values and any(isinstance(v, str) for v in values):
            return self._calculate_days(op, values)
        if values and any(isinstance(v, Range) for v in values) and all(isinstance(v, (Number, Range)) for v in values):
            return _calculate_range(op, values)
        if not values or not all(isinstance(v, Number) for v in values):
            raise NotReadable(f"the operation {op!r} is not supported for {values!r}")
        numbers = [v.value for v in values]
        if op in ("+", "-", "min", "max", "abs"):
            dims = {v.dim for v in values if v.dim is not None}
            if len(dims) > 1:
                raise NotReadable(f"{op} of values in {' and '.join(sorted(units.describe(d) for d in dims))}")
            if op == "-":
                total = numbers[0] - sum(numbers[1:]) if len(numbers) > 1 else -numbers[0]
            elif op == "+":
                total = sum(numbers, Fraction(0))
            else:
                total = min(numbers) if op == "min" else max(numbers) if op == "max" else abs(numbers[0])
            return Number(Fraction(total), dims.pop() if dims else None)
        if op not in ("*", "/"):
            raise NotReadable(f"the operation {op!r} is not supported")
        result = values[0]
        for other in values[1:]:
            if op == "/" and other.value == 0:
                return None
            known = None not in (result.dim, other.dim)
            result = Number(result.value * other.value if op == "*" else result.value / other.value,
                            units.multiply(result.dim, other.dim, 1 if op == "*" else -1) if known else None)
        return result

    def _aggregate(self, op: str, node: dict[str, Any], args: list[Any], env: Any) -> Any:
        items = self.items(node, env)
        if items is None:
            return None
        if op == "count" and (not args or args == [True]):
            return Number(Fraction(len(items)))
        if op in ("all", "any", "none", "count"):
            found = [self.truth(args[0], inner) for _, inner in items]
            if op == "count":
                return None if None in found else Number(Fraction(sum(1 for f in found if f)))
            result = _all(found) if op == "all" else _any(found) if op == "any" else _not(_any(found))
            self.twin.trace.atoms[id(node), self.at(env)] = result
            return result
        if op not in ("sum", "min", "max"):
            raise NotReadable(f"the operation {op!r} over a collection is not supported")
        values = [self.value(args[0], inner) for _, inner in items]
        if not values:
            return self.empty_sum if op == "sum" else None
        return self._calculate("+" if op == "sum" else op, values)


def _ends(number: Any) -> tuple[Fraction | None, Fraction | None]:
    return (number.value, number.value) if isinstance(number, Number) else (number.low, number.high)


def _minus(left: tuple[Fraction | None, Fraction | None], right: tuple[Fraction | None, Fraction | None]) -> tuple[Fraction | None, Fraction | None]:
    """The lowest and the highest difference of two numbers."""
    return (None if left[0] is None or right[1] is None else left[0] - right[1], None if left[1] is None or right[0] is None else left[1] - right[0])


def _between(low: Fraction | None, high: Fraction | None, dim: units.Dim | None) -> Any:
    return None if low is None and high is None else Number(low, dim) if low is not None and low == high else Range(low, high, dim)


def _one_dim(op: str, values: list[Any]) -> units.Dim | None:
    dims = {v.dim for v in values if v.dim is not None}
    if len(dims) > 1:
        raise NotReadable(f"{op} of values in {' and '.join(sorted(units.describe(d) for d in dims))}")
    return dims.pop() if dims else None


def _extreme(op: str, values: list[Any]) -> Any:
    """The smallest or largest of some numbers of which one is not known, or only a bound of it. The known ones still give a bound."""
    known = [v for v in values if v is not None]
    if not all(isinstance(v, (Number, Range)) for v in known):
        raise NotReadable(f"the operation {op!r} is not supported for {values!r}")
    lows, highs = [low for low, _ in map(_ends, known) if low is not None], [high for _, high in map(_ends, known) if high is not None]
    dim = _one_dim(op, known)
    if op == "max":  # at least the largest known one; at most the largest possible one, if all are limited
        return _between(max(lows, default=None), max(highs) if len(highs) == len(values) else None, dim)
    return _between(min(lows) if len(lows) == len(values) else None, min(highs, default=None), dim)


def _calculate_range(op: str, values: list[Any]) -> Any:
    """`+`, `-` and the multiplication or division by an exact number. Anything else stays unknown."""
    if op in ("+", "-"):
        dim, total = _one_dim(op, values), _ends(values[0])
        if op == "-" and len(values) == 1:
            return _between(*_minus((Fraction(0), Fraction(0)), total), dim)
        for other in values[1:]:
            low, high = _ends(other)
            total = _minus(total, (low, high) if op == "-" else (None if high is None else -high, None if low is None else -low))
        return _between(*total, dim)
    if op in ("*", "/") and len(values) == 2:
        if op == "*" and isinstance(values[0], Number):
            values = values[::-1]
        ranged, exact = values
        if isinstance(ranged, Range) and isinstance(exact, Number) and exact.value != 0:
            factor = exact.value if op == "*" else 1 / exact.value
            low, high = (None if e is None else e * factor for e in _ends(ranged))
            dim = None if ranged.dim is None or exact.dim is None else units.multiply(ranged.dim, exact.dim, 1 if op == "*" else -1)
            return _between(low, high, dim) if factor > 0 else _between(high, low, dim)
    return None


_DAYS_DIM, _MONTHS_DIM = units.parse("d").dim, units.parse("month").dim


def _later(day: date, duration: Number) -> date:
    """The day some days, months or years later. A month without this day ends earlier: one year after 29 February is 28 February."""
    if duration.dim == _DAYS_DIM and (duration.value / units.parse("d").factor).denominator == 1:
        shift, months = int(duration.value / units.parse("d").factor), 0
    elif duration.dim == _MONTHS_DIM and duration.value.denominator == 1:
        shift, months = 0, int(duration.value)
    else:
        raise NotReadable(f"a day is compared with a duration of {duration.value} in {units.describe(duration.dim or ())}")
    try:
        years, month = divmod(day.year * 12 + day.month - 1 + months, 12)
        return date(years, month + 1, min(day.day, monthrange(years, month + 1)[1])) + timedelta(shift)
    except (ValueError, OverflowError) as exc:
        raise NotReadable("a day is outside of the calendar") from exc


def _day(text: str) -> date | None:
    try:
        return date.fromisoformat(text) if _DATE.fullmatch(text) else None
    except ValueError:
        return None


class _Bound(_Expressions):
    """Expressions of a binding. The environment is the object that the paths start from."""

    empty_sum = Number(Fraction(0), None)

    def at(self, env: Any) -> Any:
        return env

    def leaf(self, node: dict[str, Any], env: Any) -> Any:
        if "not_recorded" in node:
            return None
        if "excluded_by" in node:
            return False if self.truth(node["excluded_by"], env) else None
        if "at_least" in node or "at_most" in node:
            return self._bounds(node, env)
        if isinstance(node.get("path"), str):
            return self.twin.value(env, node["path"])
        stated = node.get("stated")
        if isinstance(stated, dict):
            stated = stated.get("path")
        if isinstance(stated, str):
            found = self.twin.follow(env, stated)
            if found is None:
                return None
            return any(not isinstance(value, Literal) or str(value).strip() != "" for _, _, value in found)
        return super().leaf(node, env)

    def _bounds(self, node: dict[str, Any], env: Any) -> Any:
        """A number of which the twin records only what it is at least, at most, or both."""
        known = {side: self.value(node[side], env) for side in ("at_least", "at_most") if side in node}
        for side, value in known.items():
            if value is not None and not isinstance(value, (Number, Range)):
                raise NotReadable(f"{side} of something that is no number")
        found = [value for value in known.values() if value is not None]
        if not found:
            return None
        low = _ends(known["at_least"])[0] if known.get("at_least") is not None else None
        high = _ends(known["at_most"])[1] if known.get("at_most") is not None else None
        if low is not None and high is not None and low > high:
            raise NotReadable("a number is said to be at least more than it is at most")
        return _between(low, high, _one_dim("the bounds", found))

    def items(self, node: dict[str, Any], env: Any) -> list[tuple[Any, Any]] | None:
        found = self.twin.follow(env, str(node["over"]))
        return None if found is None else [(value, value) for value in dict.fromkeys(e[2] for e in found)]


_KEYS = {"path": {"path"}, "stated": {"stated"}, "not_recorded": {"not_recorded"}, "excluded_by": {"excluded_by"},
         "at_least": {"at_least", "at_most"}, "at_most": {"at_most"}, "value": {"value", "unit"}, "date": {"date"},
         "op": {"op", "args", "over"}, "cases": {"cases", "else"}}
_OVER = ("all", "any", "none", "count", "sum", "min", "max")


def check_binding(binding: Any, steps: Callable[[str], tuple[Step, ...]]) -> None:
    """Is a binding complete enough in form to be evaluated? A model wrote it, so nothing about its form is certain. A part with a mistake is refused instead of
    skipped, because a condition that is left out or always the same would decide results that the twin says nothing about."""

    def refuse(why: str, node: Any) -> NoReturn:
        raise NotReadable(f"the reading of the twin is not usable, {why}: {json.dumps(node, ensure_ascii=False, default=str)[:120]}")

    def reads(node: Any) -> bool:
        """Does the value of an expression depend on the twin?"""
        if isinstance(node, (bool, str, int, float)):
            return False
        kind = next((k for k in _KEYS if k in node), None) if isinstance(node, dict) else None
        if kind is None or set(node) - _KEYS[kind]:
            refuse("this is no expression", node)
        if kind in ("value", "date"):
            return False
        if kind == "not_recorded":
            return True  # never an answer
        if kind == "excluded_by":
            return condition(node["excluded_by"])
        if kind in ("at_least", "at_most"):
            return all([reads(node[side]) for side in ("at_least", "at_most") if side in node])
        if kind in ("path", "stated"):
            path = node[kind]
            return moves(path["path"] if kind == "stated" and isinstance(path, dict) and set(path) == {"path"} else path)
        if kind == "cases":
            if not isinstance(node["cases"], list) or not node["cases"] or any(not isinstance(c, dict) or set(c) != {"when", "then"} for c in node["cases"]):
                refuse("these are no cases", node)
            for value in [*(c["then"] for c in node["cases"]), *([node["else"]] if "else" in node else [])]:
                reads(value)
            return all([condition(c["when"]) for c in node["cases"]])
        op, args = node["op"], node.get("args") or []
        if not isinstance(args, list):
            refuse("the arguments are no list", node)
        if "over" in node:
            if op not in _OVER or len(args) != 1 and not (op == "count" and not args) or not moves(node["over"]):
                refuse("this is no question about linked objects", node)
            if op in ("all", "any", "none") or op == "count" and args not in ([], [True]):
                return condition(args[0])
            for value in args:
                reads(value)
            return True
        if op == "not" and len(args) == 1 or op in ("and", "or") and args:
            return all([condition(a) for a in args])
        if op == "in" and len(args) == 2 and isinstance(args[1], list) and args[1] and all(isinstance(m, (str, bool, int, float)) for m in args[1]):
            return reads(args[0])
        if op in _COMPARISONS and len(args) == 2 or op in ("+", "-", "*", "/", "min", "max", "abs") and args:
            return any([reads(a) for a in args])
        refuse("this is no operation", node)

    def moves(path: Any) -> bool:
        if not isinstance(path, str):
            refuse("this is no path", path)
        return any(step.predicate is not None or step.filters for step in steps(path))

    def condition(node: Any) -> bool:
        if not reads(node):
            refuse("a condition does not depend on the twin", node)
        return True

    if not isinstance(binding, dict) or not isinstance(binding.get("facts"), dict):
        refuse("it has no facts", binding)
    for key, wanted in (("objects", dict), ("unsure", str)):
        if not isinstance(binding.get(key) or [], list) or not all(isinstance(entry, wanted) for entry in binding.get(key) or []):
            refuse("the classes are not listed", binding.get(key))
    for entry in binding.get("objects") or []:
        if not isinstance(entry.get("class"), str) or len(steps(f".{_class_filter(entry['class'])}{entry.get('where') or ''}")) != 1:
            refuse("this names no class with filters", entry)
    for expression in binding["facts"].values():
        if expression is not None:
            condition(expression)


@dataclass(frozen=True)
class Fact:
    """A fact that the rule needs. `key`: its name; for a fact of the objects of a collection, `collection[].fact`."""

    key: str
    use: str  # "condition" | "value" | "objects"
    name: str


class RuleReading(_Expressions):
    """One rule, read with a binding. `outcome` gives the result for one object, `Trace` in `twin.trace` what it rests on."""

    def __init__(self, rule: dict[str, Any], binding: dict[str, Any], twin: TwinData) -> None:
        super().__init__(twin)
        check_binding(binding, twin.steps)
        self.rule = rule
        self.facts: dict[str, Any] = binding["facts"]
        self._bound = _Bound(twin)
        self._names = _Names(rule)
        self.good, self.bad = _MODALITIES[rule["modality"]]
        self._entities = (rule.get("_v3Context") or {}).get("entities") or {}
        self._subjects = [(twin.steps(f".{_class_filter(o['class'])}{o.get('where') or ''}")[0], o) for o in binding.get("objects") or []]
        self._unsure = {twin.steps(f".{_class_filter(c)}")[0].kind() for c in binding.get("unsure") or []}

    # -- the objects ----------------------------------------------------------------------------------------------------

    def named_classes(self) -> set[Any]:
        return {*(step.kind() for step, _ in self._subjects), *self._unsure}

    def filters(self) -> list[tuple[Step, ...]]:
        """The filters that decide which objects of a class the rule is about."""
        return [(step,) for step, _ in self._subjects]

    def classes(self) -> list[URIRef]:
        """The classes the rule is certainly about. One that the reading also calls unsure is not."""
        return [cls for cls in dict.fromkeys(step.kind() for step, _ in self._subjects) if cls not in self._unsure]

    def is_subject(self, node: Any) -> bool | None:
        """Is the rule about this object? None: unknown."""
        kinds = self.twin.kinds(node)
        return None if kinds & self._unsure else _any([self.twin.has_all(node, step) for step, _ in self._subjects if step.kind() in kinds])

    def unsure_objects(self) -> set[Any]:
        """The objects of classes of which it is unknown whether the rule is about them."""
        return {n for cls in self._unsure for n in self.twin.of_class(cls)}

    def overlooked_objects(self) -> set[Any]:
        """Objects of classes that the reading does not name although they record what the requirement asks for, as far as they do not fulfil the rule: a hatch with
        the clear width of a door. The reading may have forgotten the class, so it is unknown whether the rule is about them."""
        def tried(question: Callable[[Any], str], node: Any) -> str:
            try:
                return question(node)
            except NotReadable:  # what the object records under these names is something else
                return UNKNOWN

        graph, named, found = self.twin.graph, self.named_classes(), set()
        for cls in set(graph.objects(None, RDF.type)):
            nodes = [n for n in graph.subjects(RDF.type, cls) if not self.twin.kinds(n) & named]
            if any(tried(lambda n: self._required(self.rule["require"], {"": n}), n) != UNKNOWN for n in nodes):
                found |= {n for n in nodes if tried(lambda n: self._judged(n, True), n) not in (FULFILLED, NOT_APPLICABLE, NOT_VIOLATED)}
        return found

    def subjects(self) -> Iterator[Any]:
        """Every object of the classes the rule is about, also one that a filter takes out again."""
        for cls in self.classes():
            yield from self.twin.of_class(cls)

    # -- expressions of the rule ----------------------------------------------------------------------------------------

    def at(self, env: dict[str, Any]) -> Any:
        return next(reversed(env.values()))

    def leaf(self, node: dict[str, Any], env: dict[str, Any]) -> Any:
        if any(kind in node for kind in _LEAVES_FOR_PEOPLE):
            return None
        if "fact" not in node:
            return super().leaf(node, env)
        key, start = self._names.of(node["fact"], node), self._start(node["fact"], env)
        expression = self.facts.get(key)
        if expression is None or (isinstance(expression, dict) and "excluded_by" in expression and self._names.found[key].use == "value"):
            return None  # a number of something that is ruled out does not exist
        return self._bound.value(expression, start)

    def expressions(self, node: Any) -> list[Any]:
        """The parts of the binding that a condition of the rule rests on."""
        if isinstance(node, list):
            return [e for value in node for e in self.expressions(value)]
        if not isinstance(node, dict):
            return []
        names = [node[k] for k in ("fact", "over") if isinstance(node.get(k), str)]
        return [*(self.facts.get(self._names.of(n, node)) for n in names), *(e for value in node.values() for e in self.expressions(value))]

    def items(self, node: dict[str, Any], env: dict[str, Any]) -> list[tuple[Any, Any]] | None:
        expression = self.facts.get(self._names.of(node["over"], node))
        if expression is None:
            return None
        if isinstance(expression, dict) and "excluded_by" in expression:
            return [] if self._bound.value(expression, self._start(node["over"], env)) is False else None
        path = expression.get("path") if isinstance(expression, dict) else None
        if path is None and isinstance(expression, dict) and expression.get("op") == "count" and expression.get("args") in (None, [], [True]):
            path = expression.get("over")  # the number of the objects instead of the objects
        if not isinstance(path, str):
            raise NotReadable(f"the objects of {node['over']} need a path")
        found = self.twin.follow(self._start(node["over"], env), path)
        return None if found is None else [(e, {**env, str(node.get("as") or "$"): e}) for e in dict.fromkeys(x[2] for x in found)]

    def _start(self, name: str, env: dict[str, Any]) -> Any:
        first = name.split(".")[0]
        return env[first if first.startswith("$") else ""]

    # -- the result -----------------------------------------------------------------------------------------------------

    def outcome(self, node: Any) -> str:
        """`FULFILLED`, `VIOLATED`, `NOT_APPLICABLE`, `NOT_VIOLATED`, `POSSIBLY_VIOLATED` or `UNKNOWN` for one object."""
        self.twin.trace = Trace()
        subject = self.is_subject(node)
        return NOT_APPLICABLE if subject is False else self._judged(node, subject)

    def _judged(self, node: Any, subject: bool | None) -> str:
        env, trace = {"": node}, self.twin.trace
        required = self._required(self.rule["require"], env)
        of_requirement = frozenset(trace.reads)
        applies = _all([subject, self.truth(self.rule["when"], env) if "when" in self.rule else True, *self._scopes(env)])
        trace.required_reads = of_requirement if applies is None else frozenset(trace.reads)
        exceptions = [(e, self._applies(e, env)) for e in self.rule.get("exceptions") or []]
        exceptions += [(d, self._derogation(d, env)) for d in (self.rule.get("_v3Context") or {}).get("derogations") or []]
        others = {id(e): self._required(e["require"], env) for e, _ in exceptions if e.get("require") is not None}
        open_ones = [i for i, (_, flag) in enumerate(exceptions) if flag is None]
        if len(open_ones) > _MAX_OPEN_EXCEPTIONS:
            return UNKNOWN
        found = set()
        for guess in itertools.product((True, False), repeat=len(open_ones)):
            flags = [flag for _, flag in exceptions]
            for i, assumed in zip(open_ones, guess, strict=True):
                flags[i] = assumed
            active = [e for (e, _), flag in zip(exceptions, flags, strict=True) if flag]
            found |= {self._result(assumed, required, others, active) for assumed in ([True, False] if applies is None else [applies])}
        if len(found) == 1:
            return found.pop()
        return POSSIBLY_VIOLATED if VIOLATED in found else NOT_VIOLATED if found == {FULFILLED, NOT_APPLICABLE} else UNKNOWN

    def _result(self, applies: bool, required: str, others: dict[int, str], active: list[dict[str, Any]]) -> str:
        effects = [e.get("effect") for e in active]
        if "not_applicable" in effects or not applies:
            return NOT_APPLICABLE
        if effects.count("replace") > 1 or set(effects) - {"replace", "alternative"}:
            return UNKNOWN
        main = next((others[id(e)] for e in active if e["effect"] == "replace"), required)
        if self.good == VIOLATED and "alternative" in effects:
            return UNKNOWN  # an alternative to something forbidden has no defined meaning
        ways = [main, *(others[id(e)] for e in active if e["effect"] == "alternative")]
        return FULFILLED if FULFILLED in ways else UNKNOWN if UNKNOWN in ways else VIOLATED

    def _required(self, expression: Any, env: dict[str, Any]) -> str:
        value = self.truth(expression, env)
        return UNKNOWN if value is None else self.good if value else self.bad

    def _applies(self, exception: dict[str, Any], env: dict[str, Any]) -> bool | None:
        if exception.get("node"):
            raise NotReadable("an exception that changes a part of the requirement is not supported")
        if exception.get("effect") != "not_applicable" and exception.get("effect") != "review" and exception.get("require") is None:
            raise NotReadable("an exception without its requirement is not supported")
        inner = [self.truth(e.get("when", True), env) for e in exception.get("exceptions") or []]
        return _all([self.truth(exception.get("when", True), env), _not(_any(inner))])

    def _derogation(self, derogation: dict[str, Any], env: dict[str, Any]) -> bool | None:
        """A rule elsewhere that changes this one. It can take effect or not; that it does is never taken for certain here, because the
        context does not say whether its target is unambiguous."""
        if (derogation.get("target") or {}).get("node"):
            raise NotReadable("a derogation from a part of the requirement is not supported")
        return _all([None, self._applies(derogation, env)])

    def _scopes(self, env: dict[str, Any]) -> list[bool | None]:
        """The scopes of the rule that restrict it. One that is about another kind of object is left open."""
        found: list[bool | None] = []
        for scope in (self.rule.get("_v3Context") or {}).get("scopes") or []:
            if not any(scope.get(k) for k in ("when", "unless")):
                continue
            unless = scope.get("unless") or []
            holds = _all([self.truth(scope["when"], env) if "when" in scope else True,
                          _not(_any([self.truth(u, env) for u in (unless if isinstance(unless, list) else [unless])]))])
            restricted = [self.truth(scope["for"], env)] if "for" in scope else []
            if scope.get("subject") and scope["subject"] not in self._lineage():
                restricted.append(None)
            found.append(_any([_not(_all(restricted)), holds]) if restricted else holds)
        return found

    def _lineage(self) -> list[str]:
        found: list[str] = []
        entity = self.rule.get("subject")
        while isinstance(entity, str) and entity not in found:
            found.append(entity)
            entity = (self._entities.get(entity) or {}).get("is")
        return found


def _class_filter(name: str) -> str:
    return f"[a={name}]"


class _Names:
    """The key of every fact of a rule. The same variable may stand for different collections, so a fact of an item is named after its collection."""

    def __init__(self, rule: dict[str, Any]) -> None:
        self.found: dict[str, Fact] = {}
        self._keys: dict[tuple[int, str], str] = {}
        context = rule.get("_v3Context") or {}
        parts = [(rule.get(k), True) for k in ("when", "require")]
        for exception in [*(rule.get("exceptions") or []), *(context.get("derogations") or [])]:
            parts += [(exception.get(k), True) for k in ("when", "require")] + [(e.get("when"), True) for e in exception.get("exceptions") or []]
        for scope in context.get("scopes") or []:
            unless = scope.get("unless") or []
            parts += [(scope.get("for"), True), (scope.get("when"), True), *((u, True) for u in (unless if isinstance(unless, list) else [unless]))]
        for part, condition in parts:
            self._walk(part, {}, condition)

    def of(self, name: str, node: dict[str, Any]) -> str:
        return self._keys[id(node), name]

    def _add(self, node: dict[str, Any], name: str, variables: dict[str, str], use: str) -> str:
        first, _, rest = name.partition(".")
        if first.startswith("$") and first not in variables:
            raise NotReadable(f"the variable {first} is not declared")
        key = f"{variables[first]}[].{rest}" if first.startswith("$") else name
        self._keys[id(node), name] = key
        self.found.setdefault(key, Fact(key, use, name))
        return key

    def _walk(self, node: Any, variables: dict[str, str], condition: bool) -> None:
        if isinstance(node, list):
            for value in node:
                self._walk(value, variables, condition)
        if not isinstance(node, dict) or any(kind in node for kind in _LEAVES_FOR_PEOPLE):
            return
        if isinstance(node.get("fact"), str):
            self._add(node, node["fact"], variables, "condition" if condition else "value")
            return
        for case in node.get("cases") or []:
            self._walk(case.get("when"), variables, True)
            self._walk(case.get("then"), variables, condition)
        self._walk(node.get("else"), variables, condition)
        op = node.get("op")
        if isinstance(node.get("over"), str):
            key = self._add(node, node["over"], variables, "objects")
            variables = {**variables, str(node.get("as") or "$"): key}
        self._walk(node.get("args"), variables, op in ("and", "or", "not", "all", "any", "none", "count"))


def facts_of(rule: dict[str, Any]) -> list[Fact]:
    """The facts that the logic of a rule needs. Raises `NotReadable` if the logic cannot be evaluated by `RuleReading`."""
    if rule.get("schemaVersion") != "3.0" or rule.get("modality") not in _MODALITIES or not isinstance(rule.get("require"), (dict, bool)):
        raise NotReadable("only a requirement of Rule JSON 3.0 has a logic that can be evaluated")
    return list(_Names(rule).found.values())
