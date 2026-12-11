"""Differential testing helpers: random Rule JSON oracle objects and their encoding as RUML inputs (test code only).

`random_object` builds an object in the oracle's own format (`tests/rule_json_v3/oracle.py`) from the rule set's
declarations alone: facts of the subject and its supertypes, related and item objects, evidence and actions named
anywhere in the rule set. Values cluster around the rule set's own constants, so boundaries are hit. Unknown (omitted)
values, known-empty collections and absent relations are generated on purpose.

`encode` turns such an object into the inputs of a converted rule, following the oracle's reading of the object
(missing = unknown, `records_complete`, `partial` evidence, a relation that is `[]` is known to be absent). It reads
values; it evaluates no rule expression. The statuses are then compared: oracle (`oracle.evaluate`) against the real
RUML engine plus `report.derive_status`."""

from __future__ import annotations

import random
from decimal import Decimal
from fractions import Fraction

from odos.rule_json import units
from odos.rule_json.model import is_a, lineage
from odos.validation.ruml.convert import Conversion, DatapointSpec
from odos.validation.ruml.numeric import RefusedValue, resolution_for, to_steps

ABSENT = object()
NUMBER_OPS = ("==", "!=", "<", "<=", ">", ">=", "between", "+", "-", "min", "max")


def _walk_json(x):
    yield x
    if isinstance(x, dict):
        for v in x.values():
            yield from _walk_json(v)
    elif isinstance(x, list):
        for v in x:
            yield from _walk_json(v)


class Generator:
    def __init__(self, ruleset: dict, seed: int):
        self.rs = ruleset
        self.rng = random.Random(seed)
        self.entities = ruleset.get("entities") or {}
        self.facts = ruleset.get("facts") or {}
        self.derived = {r["defines"] for r in ruleset["rules"] if r.get("type") == "definition" and "means" in r}
        self.constants: dict[tuple, list[Fraction]] = {}
        self.texts: set[str] = set()
        self.texts_of: dict[str, set[str]] = {}  # fact -> texts it is compared with
        self.evidence: dict[str, list[str]] = {}
        self.actions: set[str] = set()
        self.numbers: list[int] = []  # whole-number constants of comparisons, sums and cases (boundaries of counts)
        for node in _walk_json(ruleset["rules"] + (ruleset.get("scopes") or [])):
            if not isinstance(node, dict):
                continue
            if node.get("op") in NUMBER_OPS:
                self.numbers += [a for a in node.get("args", []) if isinstance(a, int) and not isinstance(a, bool)]
            if "cases" in node and isinstance(node["cases"], list):
                outs = [c.get("then") for c in node["cases"] if isinstance(c, dict)] + [node.get("else")]
                self.numbers += [a for a in outs if isinstance(a, int) and not isinstance(a, bool)]
            if "value" in node and "unit" in node and isinstance(node["value"], (int, float)):
                u = units.parse(node["unit"])
                self.constants.setdefault(u.dim, []).append(Fraction(str(node["value"])) * u.factor)
            if "evidence" in node:
                key = str(node.get("id") or node["evidence"])
                self.evidence.setdefault(key, [])
                self.evidence[key] = sorted(set(self.evidence[key]) | set(node.get("states") or []))
            if "action" in node:
                self.actions.add(str(node.get("id") or node["action"]))
            if node.get("op") in ("==", "!=", "in", "not_in"):
                args = node.get("args", [])
                facts = [a["fact"] for a in args if isinstance(a, dict) and isinstance(a.get("fact"), str)]
                for a in args:
                    for s in a if isinstance(a, list) else [a]:
                        if isinstance(s, str):
                            self.texts.add(s)
                            for f in facts:
                                self.texts_of.setdefault(f.split(".")[-1], set()).add(s)
            if "lookup" in node and isinstance(node.get("table"), dict):
                self.texts |= {k for k in node["table"]}
                for v in node["table"].values():
                    if isinstance(v, (int, float)) and node.get("unit"):
                        u = units.parse(node["unit"])
                        self.constants.setdefault(u.dim, []).append(Fraction(str(v)) * u.factor)

    def facts_of(self, entity: str) -> list[str]:
        names = []
        for e in lineage(self.entities, entity) or [entity]:
            names += [n for n in self.facts if n.split(".", 1)[0] == e and n not in self.derived]
        return names

    def quantity(self, unit: str) -> Decimal:
        u = units.parse(unit)
        consts = self.constants.get(u.dim) or [Fraction(100)]
        base = self.rng.choice(consts) / u.factor  # in the fact's unit
        delta = self.rng.choice([0, 0, Fraction(1, 2), Fraction(-1, 2), 1, -1, 5, -5, Fraction(1, 1000), Fraction(-1, 1000)])
        if self.rng.random() < 0.15:
            base = base * self.rng.choice([Fraction(1, 2), 2, Fraction(3, 4), Fraction(5, 4)])
        v = base + delta
        v = Fraction(round(v * 1000), 1000)  # on the 1/1000 grid of the fact unit (exact on the µ grids)
        try:  # and on the declared grid where it is coarser (0.001 mm² is not a whole number of 0.01 mm² steps),
            res = resolution_for(unit)  # within its bound: the binder refuses other values (needs data), the oracle not
            grid = res.step / u.factor
            if (v / grid).denominator != 1:
                v = round(v / grid) * grid
            if abs(v / grid) > res.max_abs_steps:
                v = res.max_abs_steps * grid * (1 if v > 0 else -1)
        except RefusedValue:
            pass
        return Decimal(v.numerator) / Decimal(v.denominator)

    def value(self, name: str, depth: int):
        decl = self.facts[name]
        kind = decl.get("type")
        r = self.rng.random()
        if r < 0.15:
            return ABSENT
        if kind == "quantity":
            return {"value": self.quantity(decl["unit"]), "unit": decl["unit"]}
        if kind in ("number", "integer"):
            if self.numbers and self.rng.random() < 0.6:  # at, next to, or at a sum of the rule set's own constants
                base = self.rng.choice(self.numbers) + (self.rng.choice(self.numbers) if self.rng.random() < 0.3 else 0)
                return base + self.rng.choice([0, 0, 1, -1])
            return self.rng.randint(0, 6)
        if kind == "boolean":
            return self.rng.random() < 0.5
        if kind == "enum":
            return self.rng.choice(list(decl["values"]))
        if kind == "text":
            own = sorted(self.texts_of.get(name.split(".")[-1], ()))
            if own and self.rng.random() < 0.5:
                return self.rng.choice(own)
            return self.rng.choice(sorted(self.texts) + ["sonstiges"])
        if kind == "collection":
            n = self.rng.choice([0, 1, 1, 2, 2, 3])
            return [self.object(decl["items"], depth + 1) for _ in range(n)] if depth < 2 else []
        if kind == "relation":
            if depth >= 3 or r < 0.3:
                return []  # known: no related object
            return self.object(decl["items"], depth + 1)
        return ABSENT

    def object(self, entity: str, depth: int = 0) -> dict:
        facts = {}
        for name in self.facts_of(entity):
            v = self.value(name, depth)
            if v is not ABSENT:
                facts[name] = v
        obj: dict = {"entity": entity, "facts": facts}
        if depth <= 1:
            evidence = {}
            for key, states in self.evidence.items():
                r = self.rng.random()
                if r < 0.25:
                    continue
                if r < 0.4:
                    evidence[key] = self.rng.random() < 0.5
                else:
                    evidence[key] = {"present": self.rng.choice([True, True, True, False, None]),
                                     "states": [s for s in states if self.rng.random() < 0.7],
                                     "partial": self.rng.random() < 0.5}
                    if evidence[key]["present"] is None:
                        del evidence[key]["present"]
            obj["evidence"] = evidence
            obj["actions"] = {a: self.rng.random() < 0.5 for a in self.actions if self.rng.random() < 0.7}
            obj["records_complete"] = self.rng.random() < 0.15
        return obj


def _single(rel):
    if rel is ABSENT or rel is None:
        return ABSENT  # unknown
    if rel == [] or rel is False:
        return False
    if isinstance(rel, list):
        return rel[0] if len(rel) == 1 else ABSENT
    return rel


def _reach(obj: dict, via: tuple[str, ...]):
    for rel in via:
        obj = _single(obj.get("facts", {}).get(rel, ABSENT))
        if obj is ABSENT or obj is False:
            return obj
    return obj


def _scalar(dp: DatapointSpec, raw):
    if raw is ABSENT:
        return ABSENT
    if dp.kind in ("quantity", "number"):
        assert dp.resolution is not None
        value, unit = (raw["value"], raw["unit"]) if isinstance(raw, dict) else (raw, "1")
        try:
            return to_steps(value, unit, dp.resolution)
        except RefusedValue:
            return ABSENT
    if dp.kind == "boolean":
        return raw if isinstance(raw, bool) else ABSENT
    if dp.kind == "text":
        return raw if isinstance(raw, str) and (dp.values is None or raw in dp.values) else ABSENT
    return ABSENT


def encode(conv: Conversion, obj: dict, entities: dict | None = None) -> dict:
    """`entities`: the rule set's entity declarations, needed only for changes scoped to a subtype."""
    inputs: dict = {}
    for dp in conv.datapoints.values():
        if dp.kind == "recorded":
            continue
        target = _reach(obj, dp.via)
        if dp.source == "relation":
            if target is not ABSENT:
                inputs[dp.id] = target is not False
            continue
        if target is ABSENT or target is False:
            continue
        if dp.source == "entity":  # the classification of the reached object, as `oracle.object_is` reads it
            kind = target.get("entity")
            if is_a(entities or {}, kind, dp.ref):
                inputs[dp.id] = True
            elif kind is not None and not is_a(entities or {}, dp.ref, kind):
                inputs[dp.id] = False
            continue
        if dp.source in ("evidence", "evidence_state"):
            value = _evidence(dp, target)
        elif dp.source == "action":
            actions = target.get("actions", {})
            value = actions.get(dp.ref, False if target.get("records_complete") else ABSENT)
        elif dp.kind == "collection":
            items = target.get("facts", {}).get(dp.fact, ABSENT)
            if dp.to_one and items is not ABSENT:  # a relation read as a set of at most one object (oracle: same)
                one = _single(items)
                if one is ABSENT:
                    continue
                items = [] if one is False else [one]
            if items is ABSENT:
                continue
            out = []
            for item in items:
                fields = {}
                for fid, fdp in dp.fields.items():
                    v = _scalar(fdp, item.get("facts", {}).get(fdp.fact, ABSENT))
                    if v is not ABSENT:
                        fields[fid] = v
                out.append(fields)
            if not dp.single_object:
                inputs[dp.id] = out
            elif out:
                inputs[dp.id] = out[0]
            inputs[dp.recorded_flag] = True
            continue
        else:
            value = _scalar(dp, target.get("facts", {}).get(dp.fact, ABSENT))
        if value is not ABSENT:
            inputs[dp.id] = value
    return inputs


def _evidence(dp: DatapointSpec, obj: dict):
    records = obj.get("evidence", {})
    state = records.get(dp.ref, False if obj.get("records_complete") else ABSENT)
    if dp.source == "evidence":
        if isinstance(state, dict):
            return state["present"] if "present" in state else ABSENT
        return state
    # one stated item
    if isinstance(state, dict):
        if state.get("present") is not True:
            return ABSENT  # not read: the evidence is absent or unknown
        if dp.state in state.get("states", []):
            return True
        return ABSENT if state.get("partial") else False
    return True if state is True else ABSENT


def _objects(obj: dict, depth: int = 0):
    yield obj, depth
    for v in obj.get("facts", {}).values():
        for item in v if isinstance(v, list) else [v]:
            if isinstance(item, dict) and "facts" in item:
                yield from _objects(item, depth + 1)


def mutate(gen: Generator, obj: dict) -> dict:
    """A neighbour of `obj`: one fact, evidence record or action of one (nested) object regenerated or removed."""
    import copy

    out = copy.deepcopy(obj)
    target, depth = gen.rng.choice(list(_objects(out)))
    choices = [("fact", n) for n in gen.facts_of(target["entity"])]
    if "evidence" in target:
        choices += [("evidence", k) for k in gen.evidence] + [("action", a) for a in gen.actions]
    if not choices:
        return out
    kind, name = gen.rng.choice(choices)
    if kind == "fact":
        v = gen.value(name, depth)
        if v is ABSENT:
            target["facts"].pop(name, None)
        else:
            target["facts"][name] = v
    else:
        fresh = gen.object(target["entity"], depth)
        section = "evidence" if kind == "evidence" else "actions"
        if name in fresh.get(section, {}):
            target[section][name] = fresh[section][name]
        else:
            target[section].pop(name, None)
    return out


RANK = {"NOT_APPLICABLE": 0, "UNKNOWN_APPLICABILITY": 1}


def sample(ruleset: dict, rule_id: str, n: int, seed: int, evaluate) -> list[tuple[dict, str]]:
    """`n` oracle objects for the rule with their oracle status, spread over the statuses: random objects and mutations
    of the most applicable objects found so far (a search guided only by the oracle's status, so objects that reach
    the requirement and its exceptions are found even behind several scopes and rule references)."""
    rule = next(r for r in ruleset["rules"] if r.get("id") == rule_id)
    gen = Generator(ruleset, seed)
    quota: dict[str, int] = {}
    pools: dict[int, list] = {0: [], 1: [], 2: []}
    out: list[tuple[dict, str]] = []
    cap = max(n // 8, 3)
    for attempt in range(n * 200):
        if len(out) >= n:
            break
        best = max((k for k in pools if pools[k]), default=None)
        if best is not None and gen.rng.random() < 0.8:
            obj = mutate(gen, gen.rng.choice(pools[best][-50:]))
        else:
            obj = gen.object(rule["subject"])
        status = evaluate(obj)
        pools[RANK.get(status, 2)].append(obj)
        if quota.get(status, 0) >= cap and attempt < n * 199:
            continue
        quota[status] = quota.get(status, 0) + 1
        out.append((obj, status))
    return out


def q(value, unit: str) -> dict:
    return {"value": value, "unit": unit}


def with_synthetic_changes(ruleset: dict) -> dict:
    """A copy of the FTS-1 rule set with fictional derogations and exceptions that exercise every effect: rule and node
    targets, nested cancelling exceptions, competing changes, review, changes of a referenced rule. Test data only."""
    import copy

    rs = copy.deepcopy(ruleset)
    rules = {r["id"]: r for r in rs["rules"]}
    rules["r-5.2.2"]["require"]["id"] = "n-522"
    rules["r-4.2.1"]["exceptions"] = [
        {"when": {"op": "==", "args": [{"fact": "access_component.usage_class"}, "T3"]}, "effect": "not_applicable",
         "exceptions": [{"when": {"fact": "access_component.escape_route"}}]},
        {"when": {"op": "==", "args": [{"fact": "access_component.usage_class"}, "T1"]}, "effect": "review"},
    ]

    def derogation(did, subject, target, effect, when, require=None, nested=None):
        d = {"id": did, "type": "derogation", "subject": subject, "target": target, "effect": effect, "when": when,
             "text": f"Fiktive Abweichung {did}.", "src": ["doc/c-9"]}
        if require is not None:
            d["require"] = require
        if nested:
            d["exceptions"] = [{"when": w} for w in nested]
        rs["rules"].append(d)

    derogation("d-s1", "stair_ladder", {"rule": "r-6.1.3"}, "not_applicable",
               {"op": ">", "args": [{"fact": "stair_ladder.pitch_angle"}, q(60, "deg")]}, nested=[{"fact": "access_component.escape_route"}])
    derogation("d-s2", "stair_ladder", {"rule": "r-6.1.3"}, "alternative",
               {"op": "==", "args": [{"fact": "access_component.usage_class"}, "T1"]},
               {"op": "<=", "args": [{"fact": "stair_ladder.pitch_angle"}, q(55, "deg")]})
    derogation("d-s3", "stair", {"rule": "r-5.1.2"}, "replace", {"fact": "stair.single_person_access"},
               {"op": "between", "bounds": "[]", "args": [q(30, "deg"), {"fact": "stair.pitch_angle"}, q(45, "deg")]})
    derogation("d-s4", "stair", {"rule": "r-5.2.1"}, "review", {"op": "<", "args": [{"fact": "stair.clear_width"}, q(700, "mm")]})
    derogation("d-s5", "stair", {"rule": "r-5.2.2", "node": "n-522"}, "alternative",
               {"op": "==", "args": [{"fact": "access_component.usage_class"}, "T2"]},
               {"op": ">=", "args": [{"fact": "stair.clear_width"}, q(900, "mm")]})
    derogation("d-s6", "stair", {"rule": "r-5.2.2", "node": "n-522"}, "not_applicable", {"fact": "stair.single_person_access"})
    derogation("d-s7", "edge", {"rule": "r-7.1.1"}, "not_applicable",
               {"op": "<", "args": [{"fact": "edge.platform_height"}, q(1000, "mm")]})
    derogation("d-s8", "gate", {"rule": "r-8.1.2"}, "alternative",
               {"op": "known", "args": [{"fact": "gate.test_repetitions"}]},
               {"op": "<=", "args": [{"op": "count", "over": "gate.test_repetitions"}, 2]})
    # an element target (the Legal JSON element of r-6.1.1's wording): resolved to the whole requirement
    derogation("d-s9", "stair_ladder", {"element": "doc/c-6/c-6_1/c-6_1_1"}, "not_applicable",
               {"op": "==", "args": [{"fact": "access_component.usage_class"}, "T3"]})
    return rs
