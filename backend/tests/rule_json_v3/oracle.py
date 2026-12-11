"""Isolated reference oracle for Rule JSON 3.0 semantics: a small three-valued evaluator used ONLY by tests.

It is not a production evaluation engine or Digital Twin, and nothing in `odos` imports it. It has its own unit table
(exact fractions, no tolerance) so that a unit conversion error in production code cannot hide in a test. The structure
of a rule set (which requirement a derogation changes, which scopes govern a rule) comes from `odos.rule_json.model`,
whose deterministic resolution is tested on its own; how a resolved change affects the result is decided here.

Object data: {"entity": type, "facts": {"entity.property": value}, "evidence": {id or label: state},
"actions": {id or label: bool}, "records_complete": bool}. A quantity value is {"value", "unit"}; a relation or
collection value is an object or a list of objects. A missing fact is unknown (open world); evidence and actions that
are not recorded are unknown unless `records_complete` says the records are complete.

Evidence state: True (exists and states everything), False (explicitly missing), {"present": bool | None,
"states": [...], "partial": bool, "assessed": bool}. Evidence with `assess` is REVIEW once it exists, unless the
data carries the assessment result."""

from __future__ import annotations

import itertools
from fractions import Fraction

from odos.rule_json.model import governing_scopes, is_a, lineage, resolve_targets, scope_relation

# ── exact quantities ──────────────────────────────────────────────────────────────────────────────────────────────────
UNITS = {"mm": ("L", Fraction(1, 1000)), "cm": ("L", Fraction(1, 100)), "m": ("L", Fraction(1)), "km": ("L", Fraction(1000)),
         "deg": ("Ang", Fraction(1)), "°": ("Ang", Fraction(1)), "s": ("T", Fraction(1)), "min": ("T", Fraction(60)), "h": ("T", Fraction(3600)),
         "m2": ("L2", Fraction(1)), "mm2": ("L2", Fraction(1, 10**6)), "1": ("", Fraction(1)), "%": ("", Fraction(1, 100)),
         "m²": ("L2", Fraction(1)), "mm²": ("L2", Fraction(1, 10**6)), "cm2": ("L2", Fraction(1, 10**4)),
         "cm²": ("L2", Fraction(1, 10**4)), "dm2": ("L2", Fraction(1, 100)), "dm²": ("L2", Fraction(1, 100)),
         "ha": ("L2", Fraction(10**4)), "km2": ("L2", Fraction(10**6)), "km²": ("L2", Fraction(10**6)),
         "W": ("P", Fraction(1)), "kW": ("P", Fraction(1000)), "MW": ("P", Fraction(10**6)), "V": ("U", Fraction(1)),
         "A": ("I", Fraction(1)), "ohm": ("R", Fraction(1)), "kohm": ("R", Fraction(1000)), "Mohm": ("R", Fraction(10**6))}
DIMS = {"L": {"L": 1}, "Ang": {"Ang": 1}, "T": {"T": 1}, "L2": {"L": 2}, "": {}, "P": {"P": 1}, "U": {"U": 1},
        "I": {"I": 1}, "R": {"U": 1, "I": -1}}


def num(x) -> Fraction:
    return Fraction(repr(x)) if isinstance(x, float) else Fraction(x)


class Q:
    def __init__(self, v: Fraction, dim: dict):
        self.v, self.dim = v, {k: e for k, e in dim.items() if e}

    @classmethod
    def of(cls, value, unit):
        if unit not in UNITS:
            raise ValueError(f"oracle has no unit {unit}")
        kind, factor = UNITS[unit]
        return cls(num(value) * factor, dict(DIMS[kind]))

    def __repr__(self):
        return f"Q({float(self.v):g},{self.dim})"


class _Review:
    def __repr__(self):
        return "REVIEW"


U, REVIEW = None, _Review()


def unknown(x) -> bool:
    return x is None or x is REVIEW


def k_not(a):
    return a if unknown(a) else not a


def k_and(vals):
    vals = list(vals)
    if any(v is False for v in vals):
        return False
    if any(v is REVIEW for v in vals):
        return REVIEW
    return None if any(v is None for v in vals) else True


def k_or(vals):
    vals = list(vals)
    if any(v is True for v in vals):
        return True
    if any(v is REVIEW for v in vals):
        return REVIEW
    return None if any(v is None for v in vals) else False


def to_value(v):
    if isinstance(v, dict) and "value" in v and "unit" in v:
        return Q.of(v["value"], v["unit"])
    if isinstance(v, float):
        return num(v)
    return v


def arith(op, xs):
    if any(unknown(x) for x in xs):
        return next(x for x in xs if unknown(x))
    val = lambda x: x.v if isinstance(x, Q) else num(x)  # noqa: E731
    dim = lambda x: x.dim if isinstance(x, Q) else {}  # noqa: E731
    if op in ("+", "-", "min", "max"):
        if any(dim(x) != dim(xs[0]) for x in xs):
            raise TypeError(f"{op} of different dimensions")
        v = {"+": sum, "min": min, "max": max}.get(op, lambda a: a[0] - a[1])([val(x) for x in xs])
        return Q(v, dim(xs[0])) if dim(xs[0]) else v
    if op in ("*", "/"):
        out, d = val(xs[0]), dict(dim(xs[0]))
        for x in xs[1:]:
            out = out * val(x) if op == "*" else out / val(x)
            for k, e in dim(x).items():
                d[k] = d.get(k, 0) + (e if op == "*" else -e)
        return Q(out, d) if any(d.values()) else out
    if op == "abs":
        return Q(abs(val(xs[0])), dim(xs[0])) if dim(xs[0]) else abs(val(xs[0]))
    raise ValueError(op)


def cmp(op, a, b):
    if unknown(a) or unknown(b):
        return a if unknown(a) else b
    if isinstance(a, Q) or isinstance(b, Q):
        if not (isinstance(a, Q) and isinstance(b, Q)) or a.dim != b.dim:
            raise TypeError("comparison across dimensions")
        a, b = a.v, b.v
    return {"==": a == b, "!=": a != b, "<": a < b, "<=": a <= b, ">": a > b, ">=": a >= b}[op]


# ── evaluation ────────────────────────────────────────────────────────────────────────────────────────────────────────

class RuleSet:
    def __init__(self, data):
        self.data = data
        self.entities = data.get("entities", {})
        self.scopes = data.get("scopes", [])
        self.rules = {r["id"]: r for r in data["rules"] if r["type"] == "requirement"}
        self.derived = {r["defines"]: r["means"] for r in data["rules"] if r["type"] == "definition" and "means" in r}
        derogations = {r["id"]: r for r in data["rules"] if r["type"] == "derogation"}
        self.targets = resolve_targets(data)
        self.incoming: dict[str, list[dict]] = {}
        for res in self.targets.resolutions:
            if res.status not in ("resolved", "ambiguous"):
                continue
            d = derogations[res.derogation]
            effect = d["effect"] if res.status == "resolved" else "review"
            self.incoming.setdefault(res.rule, []).append({
                "when": d.get("when", True), "effect": effect, "require": d.get("require"), "subject": d.get("subject"),
                "exceptions": d.get("exceptions", []), "node": res.node if res.status == "resolved" else None, "from": d["id"]})


class Ctx:
    def __init__(self, rs, obj, env=None, stack=(), overrides=None):
        self.rs, self.obj, self.env, self.stack, self.overrides = rs, obj, env or {}, stack, overrides or {}

    def bind(self, var, item):
        return Ctx(self.rs, self.obj, {**self.env, var: item}, self.stack, self.overrides)


def prop(obj, name):
    """The value of `property` on an object, whichever (super)type prefix the data uses."""
    return next((v for k, v in obj.get("facts", {}).items() if k.split(".", 1)[1] == name), U)


def lookup_fact(ctx, name):
    parts = name.split(".")
    if parts[0].startswith("$"):
        obj = ctx.env.get(parts[0])
        if obj is None:
            return U
        rest = parts[1:]
    else:
        if name in ctx.obj.get("facts", {}):
            return to_value(ctx.obj["facts"][name])
        if name in ctx.rs.derived:
            return ev(ctx.rs.derived[name], ctx)
        obj, rest = ctx.obj, parts[1:]
    for i, p in enumerate(rest):
        value = prop(obj, p)
        if i == len(rest) - 1:
            means = _definition_on(ctx.rs, obj, p) if value is U and not parts[0].startswith("$") else None
            if means is not None:  # a defined fact of the object reached (a relation path or a supertype's definition)
                return ev(means, Ctx(ctx.rs, obj, stack=ctx.stack, overrides=ctx.overrides))
            return to_value(value)
        obj = single(value)
        if obj in (U, False):
            return U if obj is U else U
    return U


def _definition_on(rs, obj, prop_name):
    """The definition (`means`) of `prop_name` for the object's entity or a supertype of it, if a rule defines one."""
    for entity in lineage(rs.entities, obj.get("entity")) or [obj.get("entity")]:
        if f"{entity}.{prop_name}" in rs.derived:
            return rs.derived[f"{entity}.{prop_name}"]
    return None


def single(rel):
    """The one object of a relation: unknown when not recorded or not unique, False when known to be absent."""
    if rel is U:
        return U
    if rel == [] or rel is False:
        return False
    if isinstance(rel, list):
        return rel[0] if len(rel) == 1 else U
    return rel


def related_object(ctx, path):
    obj = ctx.obj
    for p in path.split(".")[1:]:
        obj = single(prop(obj, p))
        if obj in (U, False):
            return obj
    return obj


def evidence(x, ctx):
    records = ctx.obj.get("evidence", {})
    key = x.get("id") if x.get("id") in records else x["evidence"]
    state = records.get(key, False if ctx.obj.get("records_complete") else U)
    if isinstance(state, dict):
        if state.get("present") is False:
            return False
        if state.get("present") is not True:
            return U
        stated = state.get("states", [])
        if not all(s in stated for s in x.get("states", [])):
            return U if state.get("partial") else False
        state = True
        if x.get("assess"):
            assessed = records.get(key, {}).get("assessed")
            return REVIEW if assessed is None else assessed
        return True
    if state is True and x.get("assess"):
        return REVIEW
    return state


def ev(x, ctx):
    if isinstance(x, dict) and x.get("id") in ctx.overrides:
        return ctx.overrides[x["id"]](x, ctx)
    if isinstance(x, bool) or isinstance(x, str):
        return x
    if isinstance(x, (int, float)):
        return num(x)
    if isinstance(x, list):
        return x
    if "value" in x and "unit" in x:
        return Q.of(x["value"], x["unit"])
    if "fact" in x:
        return lookup_fact(ctx, x["fact"])
    if "lookup" in x:
        keys = x["lookup"] if isinstance(x["lookup"], list) and any(isinstance(k, dict) for k in x["lookup"]) else [x["lookup"]]
        level = x["table"]
        for key in keys:
            k = ev(key, ctx)
            if unknown(k):
                return U
            k = str(int(k)) if isinstance(k, Fraction) and k.denominator == 1 else str(k)
            if k not in level:
                return U
            level = level[k]
        return Q.of(level, x["unit"]) if x.get("unit") else level
    if "cases" in x:
        for case in x["cases"]:
            w = ev(case["when"], ctx)
            if w is True:
                return ev(case["then"], ctx)
            if unknown(w):
                return U
        return ev(x["else"], ctx) if "else" in x else U
    if "evidence" in x:
        return evidence(x, ctx)
    if "judgement" in x:
        return REVIEW
    if "action" in x:
        actions = ctx.obj.get("actions", {})
        key = x.get("id") if x.get("id") in actions else x["action"]
        return actions.get(key, False if ctx.obj.get("records_complete") else U)
    if "unresolved" in x:
        return U
    if "rule" in x:
        target = ctx.rs.rules[x["rule"]]
        other = related_object(ctx, x["for"]) if x.get("for") else ctx.obj
        if other in (U, False):
            return other
        if (x["rule"], id(other)) in ctx.stack:
            raise RecursionError(f"cycle through {x['rule']}")
        status = evaluate(ctx.rs, target, other, ctx.stack + ((x["rule"], id(other)),))["status"]
        if x["is"] == "applicable":
            return {"NOT_APPLICABLE": False, "UNKNOWN_APPLICABILITY": U}.get(status, True)
        return {"COMPLIANT": True, "NON_COMPLIANT": False, "NOT_APPLICABLE": False, "REVIEW": REVIEW}.get(status, U)
    op, args = x["op"], x.get("args", [])
    if "over" in x:
        coll = lookup_fact(ctx, x["over"])
        if unknown(coll):
            return U
        if not isinstance(coll, list):  # a relation: a collection of at most one object
            coll = [] if coll is False else [coll]
        if op == "count" and not args:
            return Fraction(len(coll))
        vals = [ev(args[0], ctx.bind(x["as"], item)) for item in coll]
        if op == "all":
            return k_and(vals)
        if op == "any":
            return k_or(vals)
        if op == "none":
            return k_not(k_or(vals))
        if op == "count":
            return U if any(unknown(v) for v in vals) else Fraction(sum(v is True for v in vals))
        return U if not vals else arith({"sum": "+", "min": "min", "max": "max"}[op], vals)
    if op == "and":
        return k_and(ev(a, ctx) for a in args)
    if op == "or":
        return k_or(ev(a, ctx) for a in args)
    if op == "not":
        return k_not(ev(args[0], ctx))
    if op == "known":
        return not unknown(ev(args[0], ctx))
    vals = [ev(a, ctx) for a in args]
    if op in ("+", "-", "*", "/", "min", "max", "abs"):
        return arith(op, vals)
    if op in ("==", "!=", "<", "<=", ">", ">="):
        return cmp(op, *vals)
    if op == "between":
        lo, mid, hi = vals
        return k_and([cmp(">=" if x["bounds"][0] == "[" else ">", mid, lo), cmp("<=" if x["bounds"][1] == "]" else "<", mid, hi)])
    if op in ("in", "not_in"):
        v, items = vals
        if unknown(v):
            return v
        items = [num(i) if isinstance(i, (int, float)) and not isinstance(i, bool) else i for i in items]
        return (v in items) if op == "in" else (v not in items)
    raise ValueError(op)


# ── subjects and scopes (refinement B) ───────────────────────────────────────────────────────────────────────────────

def object_is(rs, obj, entity):
    """True if the object is of `entity`, False if it cannot be, None if its classification is too coarse to tell (the
    object is only known to be of a supertype of `entity`)."""
    kind = obj.get("entity")
    if is_a(rs.entities, kind, entity):
        return True
    if kind is None or is_a(rs.entities, entity, kind):
        return None
    return False


def scope_value(rs, scope, ctx, rule=None):
    """A scope restricts only the objects of its subject for which `for` holds: true for every other object. A scope
    that governs a rule about another kind of object through a relation is decided for the related object: unknown
    while that object is not recorded, true when the object is known to belong to none."""
    relation = scope_relation(rs.data, rule, scope) if rule is not None else None
    if relation:
        other = related_object(ctx, relation)
        if other is U:
            return U
        if other is False:
            return True
        ctx = Ctx(rs, other, stack=ctx.stack)
    when = ev(scope["when"], ctx) if "when" in scope else True
    holds = k_and([when, k_not(k_or(ev(u, ctx) for u in scope.get("unless", [])))])
    restricted = []
    if scope.get("subject"):
        restricted.append(object_is(rs, ctx.obj, scope["subject"]))
    if "for" in scope:
        restricted.append(ev(scope["for"], ctx))
    return k_or([k_not(k_and(restricted)), holds]) if restricted else holds


def exception_applies(e, ctx):
    return k_and([ev(e["when"], ctx), k_not(k_or(ev(n["when"], ctx) for n in e.get("exceptions", [])))])


MODAL = {"must": ("COMPLIANT", "NON_COMPLIANT"), "must_not": ("NON_COMPLIANT", "COMPLIANT"),
         "should": ("RECOMMENDATION_MET", "RECOMMENDATION_NOT_MET"), "should_not": ("RECOMMENDATION_NOT_MET", "RECOMMENDATION_MET"),
         "may": ("PERMITTED_USED", "PERMITTED_NOT_USED")}


def evaluate(rs, rule, obj, stack=()):
    ctx = Ctx(rs, obj, stack=stack)
    subject_known = object_is(rs, obj, rule["subject"]) if rule.get("subject") else True
    if subject_known is False:
        return {"status": "NOT_APPLICABLE", "why": "other subject"}
    # an object classified only as a supertype of the rule's subject may or may not be one (missing classification)
    scope = k_and([scope_value(rs, s, ctx, rule) for s in governing_scopes(rs.data, rule)] + ([None] if subject_known is None else []))
    when = ev(rule["when"], ctx) if "when" in rule else True
    exceptions = list(rule.get("exceptions", [])) + rs.incoming.get(rule["id"], [])
    applies = []
    for e in exceptions:
        if e.get("subject") and object_is(rs, obj, e["subject"]) is False:
            applies.append(False)
        else:
            applies.append(exception_applies(e, ctx))
    open_ = [i for i, a in enumerate(applies) if unknown(a)]
    outcomes = set()
    for combo in itertools.product([True, False], repeat=len(open_)):
        flags = list(applies)
        for i, v in zip(open_, combo):
            flags[i] = v
        outcomes.add(_outcome(rs, rule, ctx, scope, when, exceptions, flags))
    if len(outcomes) == 1:
        return {"status": outcomes.pop(), "why": ""}
    if "NOT_APPLICABLE" in outcomes and len(outcomes) == 2 and any(s.startswith("UNKNOWN") for s in outcomes):
        return {"status": "UNKNOWN_APPLICABILITY", "why": "exception undetermined"}
    return {"status": "UNKNOWN", "why": "exception undetermined: " + ", ".join(sorted(outcomes))}


def _outcome(rs, rule, ctx, scope, when, exceptions, flags):
    active = [e for e, f in zip(exceptions, flags) if f is True]
    whole = [e for e in active if not e.get("node")]
    if any(e["effect"] == "not_applicable" for e in whole):
        return "NOT_APPLICABLE"
    applicable = k_and([scope, when])
    if applicable is False:
        return "NOT_APPLICABLE"
    if unknown(applicable):
        return "UNKNOWN_APPLICABILITY"
    replaced = [e for e in whole if e["effect"] == "replace"]
    by_node: dict[str, list[dict]] = {}
    for e in active:
        if e.get("node"):
            by_node.setdefault(e["node"], []).append(e)
    if len(replaced) > 1 or any(e["effect"] == "review" for e in active) or any(
            sum(e["effect"] == "replace" for e in es) > 1 for es in by_node.values()):
        return "REVIEW"
    overrides = {}
    for node, es in by_node.items():
        def override(x, c, es=es):
            base = dict(x)
            base.pop("id")
            if any(e["effect"] == "not_applicable" for e in es):
                return True
            rep = next((e for e in es if e["effect"] == "replace"), None)
            value = ev(rep["require"], c) if rep else ev(base, c)
            alts = [ev(e["require"], c) for e in es if e["effect"] == "alternative"]
            return k_or([value, *alts]) if alts else value
        overrides[node] = override
    ctx = Ctx(ctx.rs, ctx.obj, ctx.env, ctx.stack, overrides)
    require = replaced[0]["require"] if replaced else rule["require"]
    value = k_or([ev(require, ctx)] + [ev(e["require"], ctx) for e in whole if e["effect"] == "alternative"])
    yes, no = MODAL[rule["modality"]]
    if value is True:
        return yes
    if value is False:
        return no
    return "REVIEW" if value is REVIEW else "UNKNOWN"
