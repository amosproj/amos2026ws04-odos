"""What a rule or scope states, in a form in which two records can be compared: its logic without wording, sources and
review, whatever the order of its parts and the units of its values. The merge of two extractions recognises by it a
statement both made, and a correction by it what it changes. Nothing here evaluates or repairs a record."""

from __future__ import annotations

import json
import re
from fractions import Fraction

from odos.rule_json import model, units

UNORDERED = frozenset({"==", "!=", "+", "*", "min", "max"})  # operations whose operands have no order
NEGATED = {"and": "or", "or": "and", "all": "any", "any": "all"}  # what is left of them when `not` moves to their conditions
# a count compared with 0 or 1 that only asks whether there is one: (operation, number) -> there is
WHETHER_ANY = {(">=", 1): True, (">", 0): True, ("!=", 0): True, ("<", 1): False, ("<=", 0): False, ("==", 0): False}
_PERIOD = re.compile(r"P(?:(\d+)Y)?(?:(\d+)M)?(?:(\d+)W)?(?:(\d+)D)?(?:T(?:(\d+)H)?(?:(\d+)M)?(?:(\d+(?:\.\d+)?)S)?)?")


def key(value) -> str:
    return json.dumps(value, sort_keys=True, ensure_ascii=False, default=str)


def period(duration) -> list[dict]:
    """An ISO 8601 duration as values with a unit ("P1Y6M": 1 year and 6 months); nothing for anything else."""
    match = _PERIOD.fullmatch(duration) if isinstance(duration, str) else None
    found = zip(match.groups(), ("year", "month", "wk", "d", "h", "min", "s")) if match else ()
    return [{"value": float(number) if "." in number else int(number), "unit": unit} for number, unit in found if number]


def _length(duration) -> list | dict | None:
    """A duration in base units, one value for its months and one for its seconds: P1Y is P12M, and P2W is P14D."""
    total: dict[units.Dim, Fraction] = {}
    for part in period(duration):
        base, dimension = units.to_base(part["value"], part["unit"])
        total[dimension] = total.get(dimension, Fraction(0)) + base
    found = [{"value": str(v), "unit": repr(d)} for d, v in sorted(total.items())]
    return found[0] if len(found) == 1 else found or None


def simpler(node: dict) -> dict | None:
    """What says the same as an operation with fewer kinds of operations: "none" is "all not", a range is its two limits, and
    a comparison with true or false, with a list of one value, or of a count that only asks whether there is one, is none."""
    def negation(x: dict) -> dict:
        return {"op": "not", "args": [x]}

    op, args = node.get("op"), model.as_list(node.get("args"))
    if op == "none":
        return {**node, "op": "all", "args": [negation(a) for a in args]} if args else negation({**node, "op": "any"})
    if op == "between" and len(args) == 3:
        low, high = node.get("bounds") or "[]"
        return {"op": "and", "args": [{"op": ">=" if low == "[" else ">", "args": [args[1], args[0]]},
                                      {"op": "<=" if high == "]" else "<", "args": [args[1], args[2]]}]}
    if len(args) != 2:
        return None
    if op in ("in", "not_in") and isinstance(args[1], list) and len(args[1]) == 1:
        return {"op": "==" if op == "in" else "!=", "args": [args[0], args[1][0]]}
    for (one, other), turned in ((args, str(op)), (args[::-1], model.TURNED.get(str(op), ""))):
        if isinstance(one, dict) and isinstance(other, bool) and op in ("==", "!="):
            return one if other == (op == "==") else negation(one)
        if isinstance(one, dict) and one.get("op") == "count" and type(other) is int and (turned, other) in WHETHER_ANY:
            return {**one, "op": "any"} if WHETHER_ANY[turned, other] else negation({**one, "op": "any"})
    return None


def logic(node, ids: bool = False):
    """An expression or record without what only documents it (`ids`: with the names of its nodes, which other records may
    refer to); the operands of `and`, `or`, `==` and sums in a fixed order, an `and` within an `and` as one, `not` at the
    single condition ("not A or B" is "neither A nor B") and a negated comparison as the opposite one, no more kinds of
    operations than needed (`simpler`), numbers as numbers, and a value with a unit or a duration in the base unit."""
    if isinstance(node, list):
        return [logic(n, ids) for n in node]
    if isinstance(node, float):
        return int(node) if node.is_integer() else node
    if not isinstance(node, dict):
        return node
    out = {k: logic(v, ids) for k, v in node.items() if k not in model.WORDING and (ids or k != "id")}
    value, unit = out.get("value"), out.get("unit")
    if isinstance(unit, str) and isinstance(value, (int, float)) and not isinstance(value, bool):
        try:
            base, dimension = units.to_base(value, unit)
            out["value"], out["unit"] = str(base), repr(dimension)
        except (ValueError, KeyError, ArithmeticError):  # an unknown unit stays as written
            pass
    elif out.keys() == {"value"}:
        return value
    if (length := _length(out.get("duration"))) is not None:
        out = length if isinstance(length, dict) else {**out, "duration": length}
    if "action" in out:
        out.update({k: length for k in ("within", "for") if (length := _length(out.get(k))) is not None})
    op, args = out.get("op"), out.get("args")
    if not isinstance(op, str) or not isinstance(args, list):
        return out
    if op == "not" and len(args) == 1 and isinstance(args[0], dict):
        inner = args[0]
        if inner.get("op") == "not" and len(model.as_list(inner.get("args"))) == 1:
            return inner["args"][0]
        if isinstance(inner.get("op"), str) and inner["op"] in model.OPPOSITE:
            return logic({**inner, "op": model.OPPOSITE[inner["op"]]}, ids)
        if inner.get("op") in NEGATED and isinstance(inner.get("args"), list) and inner["args"]:
            return logic({**inner, "op": NEGATED[inner["op"]], "args": [{"op": "not", "args": [a]} for a in inner["args"]]}, ids)
    if "id" not in out and (same := simpler(out)) is not None:
        return logic(same, ids)
    if op in (">", ">=") and len(args) == 2:
        out["op"], out["args"] = model.TURNED[op], args[::-1]
    elif op in ("and", "or"):
        parts = [p for a in args for p in (a["args"] if isinstance(a, dict) and a.get("op") == op and "id" not in a else [a])]
        if len(parts) == 1 and "id" not in out:
            return parts[0]
        out["args"] = sorted(parts, key=key)
    elif op in UNORDERED and "over" not in out:
        out["args"] = sorted(args, key=key)
    return out


def statement(record: dict) -> str:
    """What a rule or scope states, as a string: two equal records from the same passage are the same rule. A prohibition
    is written as the duty to avoid what it forbids; exceptions and the parts a scope names have no order."""
    out = logic(record)
    for forbidden, demanded in (("must_not", "must"), ("should_not", "should")):
        if out.get("modality") == forbidden and "require" in out and not out.get("exceptions"):
            out = {**out, "modality": demanded, "require": logic({"op": "not", "args": [out["require"]]})}
    for k in ("exceptions", "unless", "scopes", "governs", "except"):
        if isinstance(out.get(k), list):
            out[k] = sorted(out[k], key=key)
    return key(out)
