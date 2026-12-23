"""What a rule or scope states, in a form in which two records can be compared: its logic without wording, sources and
review, whatever the order of its parts and the units of its values. The merge of two extractions recognises by it a
statement both made, and a correction by it what it changes. Nothing here evaluates or repairs a record."""

from __future__ import annotations

import json

from odos.rule_json import model, units

UNORDERED = frozenset({"and", "or", "==", "!=", "+", "*", "min", "max"})  # operations whose operands have no order


def _key(value) -> str:
    return json.dumps(value, sort_keys=True, ensure_ascii=False, default=str)


def logic(node, ids: bool = False):
    """An expression or record without what only documents it (`ids`: with the names of its nodes, which other records may
    refer to); the operands of `and`, `or`, `==` and sums in a fixed order, a negated comparison as the opposite one,
    numbers as numbers and a value with a unit in the base unit of its quantity."""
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
    op, args = out.get("op"), out.get("args")
    if not isinstance(op, str) or not isinstance(args, list):
        return out
    if op == "not" and len(args) == 1 and isinstance(args[0], dict):
        inner = args[0]
        if inner.get("op") == "not" and len(model.as_list(inner.get("args"))) == 1:
            return inner["args"][0]
        if isinstance(inner.get("op"), str) and inner["op"] in model.OPPOSITE:
            return logic({**inner, "op": model.OPPOSITE[inner["op"]]}, ids)
    if op in (">", ">=") and len(args) == 2:
        out["op"], out["args"] = model.TURNED[op], args[::-1]
    elif op in UNORDERED and "over" not in out:
        out["args"] = sorted(args, key=_key)
    return out


def statement(record: dict) -> str:
    """What a rule or scope states, as a string: two equal records from the same passage are the same rule. A prohibition
    is written as the duty to avoid what it forbids; exceptions and the parts a scope names have no order."""
    out = logic(record)
    for forbidden, demanded in (("must_not", "must"), ("should_not", "should")):
        if out.get("modality") == forbidden and "require" in out and not out.get("exceptions"):
            out = {**out, "modality": demanded, "require": logic({"op": "not", "args": [out["require"]]})}
    for key in ("exceptions", "unless", "scopes", "governs", "except"):
        if isinstance(out.get(key), list):
            out[key] = sorted(out[key], key=_key)
    return _key(out)
