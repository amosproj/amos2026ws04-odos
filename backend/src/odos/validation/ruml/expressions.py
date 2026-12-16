"""A small, closed JSONata expression model for generated `ruml:query` leaves, with a safety check.

The converter never concatenates JSONata text. It builds these nodes, `check_leaf` verifies the invariants below, and
only then `render` produces the text. The invariants exist because JSONata answers definitively for missing values
(`absent = 5` is false, `$count(absent) = 0` is true; feasibility report §5.3):

* every value use of a datapoint (`Ref`) is inside the `then` branch of a conditional whose test checks `$exists` of
  that datapoint (or comes after such a check in the same conjunction);
* a collection (`Filter` source) is only read after its companion "recorded" flag has been checked to be true, because
  this engine treats `[]` like an absent value (`$exists([])` is false);
* every value use of an item field (`Field`) is inside a filter predicate that checks `$exists` of that field first;
* an aggregate value (`$max`, `$min`, `$sum` over item values) is only read after the collection was checked to be
  recorded, to have at least one item (`NonEmpty`; `min`/`max`/`sum` of no items are unknown) and to have every field
  the item expression uses on every item (`ItemsHave`), so no item is silently skipped;
* only the functions `$exists`, `$count`, `$not`, `$max`, `$min` and `$sum` occur; identifiers match the RUML
  datapoint pattern;
* the leaf as a whole is `guard ? body : null`, so a failed guard yields `null`, which RUML evaluates to `undefined`.
  Two other leaf forms exist: a constant (`true`, `false`, or `null` for "a person must decide"), and `known`:
  `guard ? true : false`, where the guard only tests `$exists` / recorded flags.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field

from odos.validation.ruml.errors import UnsafeExpression

IDENTIFIER = re.compile(r"^[a-z_][a-z0-9_]*$")  # RUML DP-02
COMPARISONS = {"=", "!=", "<", "<=", ">", ">="}
ARITHMETIC = {"+", "-", "*"}


@dataclass(frozen=True)
class Ref:
    """A top-level datapoint."""

    name: str


@dataclass(frozen=True)
class Field:
    """A field of the current item inside a filter predicate."""

    name: str


@dataclass(frozen=True)
class Num:
    value: int


@dataclass(frozen=True)
class Str:
    value: str


@dataclass(frozen=True)
class Bool:
    value: bool


@dataclass(frozen=True)
class Null:
    pass


@dataclass(frozen=True)
class Arith:
    op: str
    args: tuple


@dataclass(frozen=True)
class Cmp:
    op: str
    left: object
    right: object


@dataclass(frozen=True)
class And:
    args: tuple


@dataclass(frozen=True)
class Or:
    args: tuple


@dataclass(frozen=True)
class Not:
    arg: object


@dataclass(frozen=True)
class Exists:
    target: object  # Ref or Field


@dataclass(frozen=True)
class Recorded:
    """`($exists(flag) and flag = true)`: the companion flag of a collection says the collection was recorded."""

    flag: str
    collection: str


@dataclass(frozen=True)
class Filter:
    source: Ref
    predicate: object


@dataclass(frozen=True)
class Count:
    filter: Filter


@dataclass(frozen=True)
class ItemsHave:
    """`$count(src[$not($exists(f1) and ...)]) = 0`: every item of the collection has these fields."""

    source: Ref
    fields: tuple


@dataclass(frozen=True)
class NonEmpty:
    """`$count(src) > 0`."""

    source: Ref


@dataclass(frozen=True)
class AggFn:
    """`$max(src.(item))` (or `$min`, `$sum`): an aggregate of an item expression over all items."""

    fn: str
    source: Ref
    item: object


@dataclass(frozen=True)
class Cond:
    test: object
    then: object
    otherwise: object


# ── rendering ─────────────────────────────────────────────────────────────────────────────────────────────────────────

def render(e: object) -> str:
    if isinstance(e, (Ref, Field)):
        return e.name
    if isinstance(e, Num):
        return str(e.value) if e.value >= 0 else f"({e.value})"
    if isinstance(e, Str):
        return json.dumps(e.value, ensure_ascii=False)  # JSON string escapes are JSONata string escapes
    if isinstance(e, Bool):
        return "true" if e.value else "false"
    if isinstance(e, Null):
        return "null"
    if isinstance(e, Arith):
        return "(" + f" {e.op} ".join(render(a) for a in e.args) + ")"
    if isinstance(e, Cmp):
        return f"({render(e.left)} {e.op} {render(e.right)})"
    if isinstance(e, And):
        return "(" + " and ".join(render(a) for a in e.args) + ")"
    if isinstance(e, Or):
        return "(" + " or ".join(render(a) for a in e.args) + ")"
    if isinstance(e, Not):
        return f"$not({render(e.arg)})"
    if isinstance(e, Exists):
        return f"$exists({render(e.target)})"
    if isinstance(e, Recorded):
        return f"($exists({e.flag}) and {e.flag} = true)"
    if isinstance(e, Count):
        return f"$count({render(e.filter)})"
    if isinstance(e, Filter):
        return f"{render(e.source)}[{render(e.predicate)}]"
    if isinstance(e, Cond):
        return f"({render(e.test)} ? {render(e.then)} : {render(e.otherwise)})"
    if isinstance(e, ItemsHave):
        cond = " and ".join(f"$exists({f})" for f in e.fields)
        return f"($count({e.source.name}[$not(({cond}))]) = 0)"
    if isinstance(e, NonEmpty):
        return f"($count({e.source.name}) > 0)"
    if isinstance(e, AggFn):
        return f"${e.fn}({e.source.name}.({render(e.item)}))"
    raise UnsafeExpression(f"unknown expression node {type(e).__name__}")


# ── safety check ──────────────────────────────────────────────────────────────────────────────────────────────────────

@dataclass
class _Guards:
    refs: frozenset = frozenset()
    recorded: frozenset = frozenset()
    fields: frozenset = frozenset()
    in_filter: bool = False
    item_fields: frozenset = field(default_factory=frozenset)  # the declared fields of the filtered collection
    nonempty: frozenset = frozenset()  # collections known to have at least one item
    complete: frozenset = frozenset()  # (collection, field) pairs every item is known to have

    def plus(self, other: "_Guards") -> "_Guards":
        return _Guards(self.refs | other.refs, self.recorded | other.recorded, self.fields | other.fields, self.in_filter,
                       self.item_fields, self.nonempty | other.nonempty, self.complete | other.complete)


def _established(test: object) -> _Guards:
    """The guards a successful `test` establishes: its Exists, Recorded, NonEmpty and ItemsHave conjuncts."""
    refs: set = set()
    recorded: set = set()
    fields: set = set()
    nonempty: set = set()
    complete: set = set()
    for conj in test.args if isinstance(test, And) else (test,):
        if isinstance(conj, Exists):
            target = conj.target
            if isinstance(target, (Ref, Field)):
                (refs if isinstance(target, Ref) else fields).add(target.name)
        elif isinstance(conj, Recorded):
            recorded.add(conj.collection)
            refs.add(conj.flag)
        elif isinstance(conj, NonEmpty):
            nonempty.add(conj.source.name)
        elif isinstance(conj, ItemsHave):
            complete |= {(conj.source.name, f) for f in conj.fields}
    return _Guards(frozenset(refs), frozenset(recorded), frozenset(fields), nonempty=frozenset(nonempty),
                   complete=frozenset(complete))


def _check(e: object, g: _Guards, declared: dict[str, set[str] | None]) -> None:
    if isinstance(e, Ref):
        _identifier(e.name)
        if g.in_filter:
            raise UnsafeExpression(f"datapoint {e.name!r} used inside a filter predicate (would resolve against the item)")
        if e.name not in declared:
            raise UnsafeExpression(f"datapoint {e.name!r} is not declared")
        if e.name not in g.refs:
            raise UnsafeExpression(f"datapoint {e.name!r} is used without a $exists guard")
    elif isinstance(e, Field):
        _identifier(e.name)
        if not g.in_filter:
            raise UnsafeExpression(f"item field {e.name!r} used outside a filter predicate")
        if e.name not in g.item_fields:
            raise UnsafeExpression(f"item field {e.name!r} is not declared for the filtered collection")
        if e.name not in g.fields:
            raise UnsafeExpression(f"item field {e.name!r} is used without a $exists guard")
    elif isinstance(e, (Num, Str, Bool, Null)):
        if isinstance(e, Num) and (isinstance(e.value, bool) or not isinstance(e.value, int)):
            raise UnsafeExpression(f"numeric literal {e.value!r} is not an integer")
    elif isinstance(e, Arith):
        if e.op not in ARITHMETIC or len(e.args) < 2:
            raise UnsafeExpression(f"arithmetic {e.op!r} is not allowed")
        for a in e.args:
            _check(a, g, declared)
    elif isinstance(e, Cmp):
        if e.op not in COMPARISONS:
            raise UnsafeExpression(f"comparison {e.op!r} is not allowed")
        _check(e.left, g, declared)
        _check(e.right, g, declared)
    elif isinstance(e, (And, Or)):
        if len(e.args) < 1:
            raise UnsafeExpression("empty conjunction or disjunction")
        guards = g
        for a in e.args:
            _check(a, guards, declared)
            if isinstance(e, And):  # `$exists(x) and x > 1`: JSONata stops at the first false conjunct
                guards = guards.plus(_established(a))
    elif isinstance(e, Not):
        _check(e.arg, g, declared)
    elif isinstance(e, Exists):
        if isinstance(e.target, Ref):
            _identifier(e.target.name)
            if e.target.name not in declared:
                raise UnsafeExpression(f"datapoint {e.target.name!r} is not declared")
        elif isinstance(e.target, Field):
            _identifier(e.target.name)
            if not g.in_filter or e.target.name not in g.item_fields:
                raise UnsafeExpression(f"$exists of item field {e.target.name!r} outside its filter")
        else:
            raise UnsafeExpression("$exists of something that is not a datapoint or item field")
    elif isinstance(e, Recorded):
        _identifier(e.flag)
        _identifier(e.collection)
        if e.flag not in declared or e.collection not in declared:
            raise UnsafeExpression(f"recorded flag {e.flag!r} or collection {e.collection!r} is not declared")
    elif isinstance(e, Count):
        _check(e.filter, g, declared)
    elif isinstance(e, Filter):
        name = e.source.name
        if g.in_filter:
            raise UnsafeExpression("nested filters are not supported")
        if declared.get(name) is None:
            raise UnsafeExpression(f"{name!r} is not a declared collection")
        if name not in g.recorded:
            raise UnsafeExpression(f"collection {name!r} is read without checking its recorded flag")
        _check(e.predicate, _Guards(g.refs, g.recorded, frozenset(), True, frozenset(declared[name] or ())), declared)
    elif isinstance(e, Cond):
        _check(e.test, g, declared)
        _check(e.then, g.plus(_established(e.test)), declared)
        _check(e.otherwise, g, declared)
    elif isinstance(e, (ItemsHave, NonEmpty)):
        name = e.source.name
        if g.in_filter:
            raise UnsafeExpression("collection tests inside a filter predicate are not supported")
        if declared.get(name) is None:
            raise UnsafeExpression(f"{name!r} is not a declared collection")
        if name not in g.recorded:
            raise UnsafeExpression(f"collection {name!r} is read without checking its recorded flag")
        if isinstance(e, ItemsHave):
            if not e.fields:
                raise UnsafeExpression("ItemsHave without fields")
            for f in e.fields:
                _identifier(f)
                if f not in (declared[name] or ()):
                    raise UnsafeExpression(f"item field {f!r} is not declared for {name!r}")
    elif isinstance(e, AggFn):
        name = e.source.name
        if e.fn not in AGGREGATES:
            raise UnsafeExpression(f"aggregate function {e.fn!r} is not allowed")
        if g.in_filter:
            raise UnsafeExpression("nested aggregates are not supported")
        if declared.get(name) is None or name not in g.recorded:
            raise UnsafeExpression(f"aggregate over {name!r} without checking its recorded flag")
        if name not in g.nonempty:
            raise UnsafeExpression(f"aggregate over {name!r} without checking that it has items")
        used = _item_fields(e.item)
        if not used:
            raise UnsafeExpression("aggregate of an item expression that uses no item field")
        missing = {f for f in used if (name, f) not in g.complete}
        if missing:
            raise UnsafeExpression(f"aggregate over {name!r} uses fields {sorted(missing)} without checking every item has them")
        item_guards = _Guards(g.refs, g.recorded, frozenset(used), True, frozenset(declared[name] or ()))
        _check(e.item, item_guards, declared)
    else:
        raise UnsafeExpression(f"unknown expression node {type(e).__name__}")


AGGREGATES = {"max", "min", "sum"}


def _item_fields(e: object) -> set[str]:
    if isinstance(e, Field):
        return {e.name}
    out: set[str] = set()
    for v in getattr(e, "__dict__", {}).values():
        for item in v if isinstance(v, tuple) else (v,):
            if not isinstance(item, (str, int, bool)) and item is not None:
                out |= _item_fields(item)
    return out


def _identifier(name: str) -> None:
    if not isinstance(name, str) or not IDENTIFIER.match(name):
        raise UnsafeExpression(f"identifier {name!r} does not match {IDENTIFIER.pattern}")


FUNCTIONS = re.compile(r"\$([A-Za-z_][A-Za-z0-9_]*)")


def check_leaf(expr: object, declared: dict[str, set[str] | None]) -> str:
    """Verify the invariants of a whole leaf and return its JSONata text.

    `declared` maps every datapoint id to None (a scalar) or the set of its item fields (a collection)."""
    known = (isinstance(expr, Cond) and expr.then == Bool(True) and expr.otherwise == Bool(False)
             and all(isinstance(c, (Exists, Recorded)) for c in (expr.test.args if isinstance(expr.test, And) else (expr.test,))))
    guarded = isinstance(expr, Cond) and isinstance(expr.otherwise, Null)
    if not (guarded or known or isinstance(expr, (Bool, Null))):
        raise UnsafeExpression("a leaf must be `guard ? body : null`, `known`, or a constant")
    _check(expr, _Guards(), declared)
    text = render(expr)
    outside_strings = re.sub(r'"(?:[^"\\]|\\.)*"', '""', text)
    used = set(FUNCTIONS.findall(outside_strings))
    if used - ALLOWED_FUNCTIONS:
        raise UnsafeExpression(f"functions not allowed: {sorted(used - ALLOWED_FUNCTIONS)}")
    return text


ALLOWED_FUNCTIONS = {"exists", "count", "not", "max", "min", "sum"}
