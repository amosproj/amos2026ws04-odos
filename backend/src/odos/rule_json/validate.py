"""Deterministic validation of a Rule JSON 3.0 rule set.

Every finding has one of four categories:

* `invalid_logic`: the rule set cannot mean what it says (undeclared fact, unit of another dimension, wrong arity or
  type, an unbound item variable, an empty interval, a dependency cycle, an unknown rule).
* `source_mismatch`: the rules and the cited Legal JSON disagree (an unknown element or sentence, a threshold that the
  source or the rule's own text states but no logic contains, uncited normative text).
* `potential_issue`: possibly wrong, for a person to judge (a conflict between requirements, possible synonyms, a
  modality the wording does not support, a duplicate).
* `human_review`: the rule set itself says a person must decide (unresolved wording, a judgement, an ambiguity such as an
  unclear cardinality, a derogation target that cannot be determined, competing replacements).

A rule set without findings is schema-valid and internally consistent. That does not establish that it states the source
correctly or completely; `coverage` only measures which source text is cited."""

from __future__ import annotations

import functools
import json
import math
import re
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from fractions import Fraction

from odos.rule_json import completeness, fidelity, list_coverage, meaning, semantics, statement_coverage
from odos.rule_json import units as U
from odos.rule_json.model import (
    LEAVES, ParentOf, Source, Targets, all_sources, as_dict, as_list, default_parent, derived_facts, fact_of, facts_used, governing_scopes, is_a, lineage,
    scope_exceptions, scope_parts, scope_relations, within,
    node_ids, pointer, primary_elements, related, replace_conflicts, resolve_targets, rules_by_id, rules_referenced,
    sources, walk,
)
from odos.rule_json.schemas import rule_set_validator

CATEGORIES = ("invalid_logic", "source_mismatch", "potential_issue", "human_review")
ARITH = {"+", "-", "*", "/", "min", "max", "abs"}
CMP = {"==", "!=", "<", "<=", ">", ">="}
AGG = {"all", "any", "none", "count", "sum", "min", "max"}
EXAMPLE = re.compile(r"(?:z\.\s?B\.|zum Beispiel|beispielsweise|etwa|e\.\s?g\.|for example|for instance|such as)[^.;:]{0,40}$", re.I)


@dataclass(frozen=True)
class Type:
    kind: str  # bool num text enum date duration list coll rel any
    dim: tuple | None = None  # num: dimension, None when unknown
    ref: str | None = None  # enum: fact name; coll/rel: item entity
    offset: bool = False  # a quantity on an offset scale (Cel)


ANY = Type("any")
BOOL = Type("bool")


@dataclass
class Report:
    findings: list[dict] = field(default_factory=list)
    evaluability: dict[str, dict] = field(default_factory=dict)
    targets: list[dict] = field(default_factory=list)
    coverage: dict | None = None

    def by_category(self) -> dict[str, int]:
        return {c: sum(f["category"] == c for f in self.findings) for c in CATEGORIES}

    @property
    def valid(self) -> bool:
        return not any(f["category"] == "invalid_logic" for f in self.findings)

    def to_json(self) -> dict:
        return {"valid": self.valid, "counts": self.by_category(), "findings": self.findings,
                "evaluability": self.evaluability, "targets": self.targets, "coverage": self.coverage,
                "notVerified": "No findings means internally consistent, not that the rules state the source correctly or completely."}


def _number(x) -> bool:
    return isinstance(x, (int, float)) and not isinstance(x, bool)


def literal_value(x) -> tuple[Fraction, tuple] | None:
    """(exact base value, dimension) of a numeric literal, None otherwise or for an unknown unit."""
    if _number(x):
        return U.exact(x), U.DIMENSIONLESS
    if isinstance(x, dict) and set(x) - {"src"} == {"value", "unit"} and _number(x.get("value")):
        try:
            return U.to_base(x["value"], x["unit"])
        except U.UnknownUnit:
            return None
    return None


def is_literal(x) -> bool:
    return isinstance(x, (str, bool)) or literal_value(x) is not None or (isinstance(x, list)) or (
        isinstance(x, dict) and (set(x) - {"src"}) in ({"date"}, {"duration"}))


class Validator:
    def __init__(self, ruleset: dict, legal: dict | None = None, parent_of: ParentOf | None = None,
                 rejected: list[dict] | None = None, scope: list[str] | None = None, exclude: list[str] | None = None):
        self.rs = ruleset
        # candidates the schema rejected (`_generation.rulesRejected`): text they cite is not "uncited"
        generation = ruleset.get("_generation") if isinstance(ruleset.get("_generation"), dict) else {}
        self.rejected = rejected if rejected is not None else generation.get("rulesRejected") or []
        # the provisions an extraction of selected provisions covered: text outside them is not "uncited"
        stored = (generation.get("coverage") or {}).get("scope") if isinstance(generation.get("coverage"), dict) else None
        self.scope = scope if scope is not None else stored if isinstance(stored, list) and stored else None
        # inside the scope, the subtrees another part of a divided provision owns (`odos.llm.chunking.chunk_planner`)
        self.exclude = list(exclude or [])
        self.legal = legal
        self.parent_of = parent_of or default_parent
        self.entities = ruleset.get("entities", {}) if isinstance(ruleset.get("entities"), dict) else {}
        self.facts = ruleset.get("facts", {}) if isinstance(ruleset.get("facts"), dict) else {}
        self.rules = [r for r in ruleset.get("rules", []) if isinstance(r, dict)]
        self.by_id = rules_by_id(ruleset)
        self.report = Report()
        self._rule: dict | None = None
        self.used: set[str] = set()  # declared facts reached by any expression (also through $items and relations)

    # ── findings ──────────────────────────────────────────────────────────────────────────────────────────────────────
    def add(self, category: str, code: str, message: str, path: tuple = (), rule: str | None = None, node=None,
            element: str | None = None) -> None:
        rule_id = rule if rule is not None else (self._rule or {}).get("id")
        if element is None:
            element = self._element_of(node)
        finding = {"category": category, "code": code, "message": message, "rule": rule_id, "path": pointer(path)}
        if element:
            finding["element"] = element
        if finding not in self.report.findings:
            self.report.findings.append(finding)

    def _element_of(self, node) -> str | None:
        """The Legal JSON element of a finding: the node's own source, else the rule's first primary source."""
        own = sources(node.get("src")) if isinstance(node, dict) else []
        if own:
            return own[0].element
        primaries = primary_elements(self._rule) if self._rule else []
        return primaries[0] if primaries else None

    # ── types ─────────────────────────────────────────────────────────────────────────────────────────────────────────
    def _unit(self, code, path, node) -> Type:
        try:
            unit = U.parse(code)
        except U.UnknownUnit:
            self.add("invalid_logic", "unknown_unit", f"unit {code!r} is not in the unit registry (never treated as dimensionless)", path, node=node)
            return Type("num", None)
        return Type("num", unit.dim, offset=bool(unit.offset))

    def fact_type(self, name: str, path, node, subject: str | None, env: dict) -> Type:
        resolved, decl = self.resolve_fact(name, path, node, subject, env)
        if not isinstance(decl, dict):
            return ANY
        kind = decl.get("type")
        if kind == "quantity":
            return self._unit(decl.get("unit"), path, node) if decl.get("unit") else Type("num", None)
        if kind in ("number", "integer"):
            return Type("num", U.DIMENSIONLESS)
        if kind == "boolean":
            return BOOL
        if kind == "enum":
            return Type("enum", ref=resolved)
        if kind == "collection":
            return Type("coll", ref=decl.get("items"))
        if kind == "relation":
            return Type("rel", ref=decl.get("items"))
        return Type(kind if kind in ("text", "date", "duration") else "any")

    def resolve_fact(self, name: str, path, node, subject: str | None, env: dict) -> tuple[str | None, dict | None]:
        """(declared name, declaration) of a fact reference: `$item.property`, `entity.property` (also on a supertype of
        the subject), or `entity.relation.property` through declared relations."""
        parts = name.split(".")
        if parts[0].startswith("$"):
            if parts[0] not in env:
                self.add("invalid_logic", "unbound_variable", f"{parts[0]} is not bound by an enclosing aggregate" + self._bound_in_require(parts[0], path), path, node=node)
                return None, None
            owner, rest = env[parts[0]], parts[1:]
            if owner is None:
                return None, None
        else:
            owner, rest = parts[0], parts[1:]
            if subject and owner not in self.entities:
                self.add("invalid_logic", "undeclared_entity", f"fact {name}: entity {owner!r} is not declared", path, node=node)
                return None, None
            if subject and not related(self.entities, subject, owner) and not self._reachable(subject, owner):
                whole = self._whole(subject, owner)
                if whole:  # readable when every such part belongs to one whole; a person confirms that
                    self.add("potential_issue", "fact_of_whole",
                             f"fact {name} is read from the {owner} this {subject} is a part of ({whole}): correct only if every "
                             f"{subject} the rule is about belongs to exactly one {owner}", path, node=node)
                else:
                    self.add("invalid_logic", "fact_of_other_entity",
                             f"fact {name} belongs to {owner}, which is neither the subject {subject}, a type of it, nor reached through a relation: "
                             f"declare the relation the text names or presupposes between them (a fact of {subject} with type relation and "
                             f"items {owner}) and read the fact through it ({subject}.<relation>.{'.'.join(name.split('.')[1:])}). Only when the "
                             f"rule demands something of the {owner} itself, make {owner} the subject", path, node=node)
            elif subject and not related(self.entities, subject, owner) and (many := self._collection_of(subject, owner)):
                self.add("potential_issue", "item_not_named",
                         f"fact {name} is a fact of one {owner}, and {subject} may have several of them ({many}): the logic does not say which one is "
                         f"meant. Read it for an item, inside `all`, `any`, `none` or `count` over {many} (`as` \"$x\", then $x.{'.'.join(rest)}). What "
                         "releases single items belongs into that aggregate, as `or` beside what every other item must meet", path, node=node)
        if not parts[0].startswith("$") and len(rest) > 1 and name in self.facts:
            self.used.add(name)  # declared as written (a dotted name such as machine.control_system.safe)
            return name, self.facts[name]
        while rest:
            # a property declared on the entity or one of its supertypes
            decl_name = fact_of(self.entities, self.facts, owner, rest[0])
            if decl_name is None and owner and "." not in name.lstrip("$") and f"{owner}.{rest[0]}" in self.facts:
                decl_name = f"{owner}.{rest[0]}"
            if decl_name is None:
                # a subtype's property on a supertype subject is reported, it may hold for some objects only
                self.add("invalid_logic", "undeclared_fact", f"fact {name} is not declared in `facts`", path, node=node)
                return None, None
            decl = self.facts[decl_name]
            self.used.add(decl_name)
            if len(rest) == 1:
                return decl_name, decl
            if decl.get("type") != "relation":
                self.add("invalid_logic", "not_a_relation", f"{decl_name} is not a relation, so {name} cannot follow it", path, node=node)
                return None, None
            owner, rest = decl.get("items"), rest[1:]
        return None, None

    def _whole(self, subject: str, owner: str) -> str | None:
        """The collection fact of `owner` (or a kind of it) whose items are the subject: the subject is a part of it."""
        return next((fname for fname, decl in sorted(self.facts.items()) if isinstance(decl, dict) and decl.get("type") == "collection"
                     and related(self.entities, owner, fname.split(".", 1)[0]) and is_a(self.entities, subject, decl.get("items"))), None)

    def _reachable(self, subject: str, owner: str) -> bool:
        """Whether a fact of `owner` is the item of a relation or collection of the subject (used via aggregates)."""
        for fname, decl in self.facts.items():
            if decl.get("type") in ("relation", "collection") and related(self.entities, subject, fname.split(".", 1)[0]) \
                    and is_a(self.entities, decl.get("items"), owner):
                return True
        return False

    def _collection_of(self, subject: str, owner: str) -> str | None:
        """The collection through which alone the subject reaches `owner`: no relation leads to exactly one."""
        ways = [(decl.get("type"), name) for name, decl in self.facts.items() if isinstance(decl, dict) and decl.get("type") in ("relation", "collection")
                and related(self.entities, subject, name.split(".", 1)[0]) and is_a(self.entities, decl.get("items"), owner)]
        return next((name for _, name in ways), None) if ways and all(kind == "collection" for kind, _ in ways) else None

    def _bound_in_require(self, variable: str, path: tuple) -> str:
        """Where an exception reads an item that only the requirement names: what to do with it."""
        over = next((n.get("over") for n, _ in walk((self._rule or {}).get("require")) if n.get("as") == variable), None)
        if not over or path[:1] != ("exceptions",):
            return ""
        return (f": it names an item of {over} in `require` only. What releases single items belongs into that aggregate, as `or` beside what every "
                "other item must meet; an exception can only release the whole rule")

    def infer(self, x, path: tuple, subject: str | None, env: dict) -> Type:
        if isinstance(x, bool):
            return BOOL
        if _number(x):
            return Type("num", U.DIMENSIONLESS)
        if isinstance(x, str):
            return Type("text")
        if isinstance(x, list):
            kinds = {type(v).__name__ for v in x}
            if len(kinds) > 1:
                self.add("invalid_logic", "mixed_list", f"list mixes value types {sorted(kinds)}", path)
            return Type("list")
        if not isinstance(x, dict):
            return ANY
        if "value" in x and "unit" in x:
            return self._unit(x["unit"], path, x)
        if "date" in x:
            return Type("date")
        if "duration" in x:
            return Type("duration")
        if "fact" in x:
            return self.fact_type(x["fact"], path, x, subject, env)
        if "lookup" in x:
            return self._lookup(x, path, subject, env)
        if "cases" in x:
            kinds = []
            for i, case in enumerate(x["cases"]):
                self.expect_bool(case.get("when"), (*path, "cases", i, "when"), subject, env)
                kinds.append(self.infer(case.get("then"), (*path, "cases", i, "then"), subject, env))
            if "else" in x:
                kinds.append(self.infer(x["else"], (*path, "else"), subject, env))
            known = [k for k in kinds if k.kind != "any"]
            if any(not self.compatible(k, known[0]) for k in known):
                self.add("invalid_logic", "case_types", "case branches have different types or dimensions", path, node=x)
            return known[0] if known else ANY
        if "unresolved" in x:
            return ANY  # wording kept as written, as a condition or as a value ("Gesamthöhe" <= 50 m): its type is not known
        if any(k in x for k in LEAVES):
            return BOOL
        if "rule" in x and "is" in x:
            return self._rule_ref(x, path, subject)
        if "op" in x:
            return self._operation(x, path, subject, env)
        return ANY

    def compatible(self, a: Type, b: Type) -> bool:
        if "any" in (a.kind, b.kind):
            return True
        if a.kind == "num" and b.kind == "num":
            return a.dim is None or b.dim is None or a.dim == b.dim
        if {a.kind, b.kind} <= {"text", "enum"}:
            return True
        return a.kind == b.kind

    def expect_bool(self, x, path, subject, env) -> None:
        if x is None:
            return
        kind = self.infer(x, path, subject, env)
        if kind.kind not in ("bool", "any"):
            # the correction round passes this message to the model: say how a collection or relation becomes a condition
            hint = ("; a collection or relation is no condition: state what its objects must meet (`all` / `any` over it) or "
                    "that there is one (`count` over it >= 1)") if kind.kind in ("coll", "rel") else ""
            self.add("invalid_logic", "not_a_condition", f"expected a condition, found a {kind.kind} value{hint}", path, node=x if isinstance(x, dict) else None)

    def _lookup(self, x, path, subject, env) -> Type:
        keys = x["lookup"] if isinstance(x["lookup"], list) and any(isinstance(k, dict) for k in x["lookup"]) else [x["lookup"]]
        table = x.get("table", {})
        levels = [table]
        for depth, key in enumerate(keys):
            kind = self.infer(key, (*path, "lookup") if len(keys) == 1 else (*path, "lookup", depth), subject, env)
            entries = [k for level in levels if isinstance(level, dict) for k in level]
            if kind.kind == "enum":
                allowed = [str(v) for v in self.facts.get(kind.ref, {}).get("values", [])]
                bad = sorted(set(entries) - set(allowed))
                if bad:
                    self.add("invalid_logic", "lookup_key", f"table keys {bad} are not values of {kind.ref} {allowed}", path, node=x)
                gaps = [v for v in allowed if v not in entries]
                if gaps:
                    self.add("potential_issue", "lookup_gap", f"the table has no row for {gaps} of {kind.ref}: the result is unknown there", path, node=x)
            levels = [v for level in levels if isinstance(level, dict) for v in level.values()]
        values = [v for v in levels if not isinstance(v, dict)]
        if any(isinstance(v, dict) for v in levels):
            self.add("invalid_logic", "lookup_depth", "the table has more levels than lookup keys", path, node=x)
        if x.get("unit"):
            if not all(_number(v) for v in values):
                self.add("invalid_logic", "lookup_values", "a table with a unit must hold numbers", path, node=x)
            return self._unit(x["unit"], path, x)
        if values and all(_number(v) for v in values):
            return Type("num", U.DIMENSIONLESS)
        if values and all(isinstance(v, bool) for v in values):
            return BOOL
        return Type("text") if values and all(isinstance(v, str) for v in values) else ANY

    def _rule_ref(self, x, path, subject) -> Type:
        other = self.by_id.get(x["rule"])
        if other is None:
            self.add("invalid_logic", "unknown_rule", f"refers to unknown rule {x['rule']}", path, node=x)
        elif other.get("type") != "requirement":
            self.add("invalid_logic", "rule_ref_type", f"{x['rule']} is a {other.get('type')}, not a requirement", path, node=x)
        inverse = self.facts.get(x.get("for")) if isinstance(x.get("for"), str) else None
        if (inverse and other is not None and subject and inverse.get("type") in ("relation", "collection")
                and not related(self.entities, subject, x["for"].split(".", 1)[0])
                and related(self.entities, other.get("subject"), x["for"].split(".", 1)[0]) and is_a(self.entities, subject, inverse.get("items"))):
            # the relation is declared on the other rule's object and leads to the subject: read from the other end
            self.used.add(x["for"])
            self.add("potential_issue", "rule_of_whole",
                     f"{x['rule']} is read for the {other.get('subject')} whose {x['for']} this {subject} is: correct only if every "
                     f"{subject} the rule is about belongs to exactly one {other.get('subject')}", path, node=x)
        elif x.get("for"):
            _, decl = self.resolve_fact(x["for"], path, x, subject, {})
            if decl is not None and decl.get("type") != "relation":
                self.add("invalid_logic", "not_a_relation", f"`for` {x['for']} is not a relation", path, node=x)
            elif decl is not None and other is not None and other.get("subject") and decl.get("items") and not is_a(
                    self.entities, decl["items"], other["subject"]):
                self.add("invalid_logic", "rule_ref_subject", f"{x['for']} leads to {decl['items']}, but {x['rule']} is about {other['subject']}", path, node=x)
        elif other is not None and subject and other.get("subject") and not related(self.entities, subject, other["subject"]):
            self.add("invalid_logic", "rule_ref_subject", f"{x['rule']} is about {other['subject']}, not {subject}; give `for`", path, node=x)
        role = next((p for p in reversed(path) if p in ("when", "unless", "require", "forbid")), None)
        if x.get("is") == "applicable" and role == "require":
            # benchmark of 2026-12-03 (C2, C3): "one of the procedures of paragraphs 2 to 4 is carried out" was written as
            # "paragraph 2, 3 or 4 is applicable", which the category of the product alone satisfies
            self.add("potential_issue", "applicable_as_requirement",
                     f"the requirement is that {x['rule']} is applicable, which its own condition decides and no conduct can "
                     f"fulfil: if the wording demands that {x['rule']} is complied with, this is `is: met`", path, node=x)
        return BOOL

    def _operation(self, x, path, subject, env) -> Type:
        op, args = x.get("op"), x.get("args", [])
        if "over" in x:
            if op not in AGG:
                self.add("invalid_logic", "aggregate_op", f"{op} cannot run over a collection", path, node=x)
            coll = self.fact_type(x["over"], (*path, "over"), x, subject, env)
            # a relation is a collection of at most one object: `count` over it is 0 or 1 and `all` over a missing
            # one holds vacuously ("ist eine Fußleiste vorhanden, muss ihre Höhe …"), so it is a valid `over`
            if coll.kind not in ("coll", "rel", "any"):
                self.add("invalid_logic", "not_a_collection", f"{op} over {x['over']}, which is neither a collection nor a relation", path, node=x)
            inner = {**env, x.get("as", "$item"): coll.ref}
            if len(args) > 1:
                self.add("invalid_logic", "arity", f"{op} over a collection takes at most one expression", path, node=x)
            kind = self.infer(args[0], (*path, "args", 0), subject, inner) if args else None
            if op in ("all", "any", "none"):
                if kind is None:
                    self.add("invalid_logic", "arity", f"{op} needs a condition", path, node=x)
                elif kind.kind not in ("bool", "any"):
                    self.add("invalid_logic", "not_a_condition", f"{op} needs a condition per item", path, node=x)
                return BOOL
            if op == "count":
                if kind is not None and kind.kind not in ("bool", "any"):
                    self.add("invalid_logic", "not_a_condition", "count counts the items for which a condition holds", path, node=x)
                return Type("num", U.DIMENSIONLESS)
            if kind is None or kind.kind not in ("num", "any"):
                self.add("invalid_logic", "not_numeric", f"{op} over a collection needs a numeric expression", path, node=x)
                return Type("num", None)
            return kind
        if "as" in x:
            self.add("invalid_logic", "unbound_variable", "`as` without `over`", path, node=x)
        arity = {"between": (3, 3), "-": (2, 2), "/": (2, 2), "not": (1, 1), "known": (1, 1), "abs": (1, 1),
                 "in": (2, 2), "not_in": (2, 2), "and": (2, None), "or": (2, None), "+": (2, None), "*": (2, None),
                 "min": (2, None), "max": (2, None), **{c: (2, 2) for c in CMP}}.get(op)
        if arity is None:
            self.add("invalid_logic", "unknown_operator", f"unsupported operator {op!r}", path, node=x)
            return ANY
        if len(args) < arity[0] or (arity[1] is not None and len(args) > arity[1]):
            self.add("invalid_logic", "arity", f"{op} takes {arity[0]}{'' if arity[1] == arity[0] else '+'} arguments, not {len(args)}", path, node=x)
            return BOOL if op in CMP | {"between", "in", "not_in", "and", "or", "not", "known"} else ANY
        kinds = [self.infer(a, (*path, "args", i), subject, env) for i, a in enumerate(args)]
        if op in ARITH:
            return self._arith(op, kinds, x, path)
        if op in CMP or op == "between":
            self._compare(op, args, kinds, x, path)
            return BOOL
        if op in ("in", "not_in"):
            if not isinstance(args[1], list):
                self.add("invalid_logic", "in_list", f"{op} needs a literal list as second argument", path, node=x)
            elif not args[1]:
                self.add("invalid_logic", "constant", f"{op} of an empty list always gives the same result", path, node=x)
            elif kinds[0].kind == "enum":
                allowed = self.facts.get(kinds[0].ref, {}).get("values", [])
                bad = [v for v in args[1] if v not in allowed]
                if bad:
                    self.add("invalid_logic", "enum_value", f"values {bad} are not among {allowed} of {kinds[0].ref}", path, node=x)
            if is_literal(args[0]):
                self.add("invalid_logic", "constant", f"{op} of a constant always gives the same result", path, node=x)
            return BOOL
        if op == "known":
            if is_literal(args[0]):
                self.add("invalid_logic", "constant", "known() of a literal is always true", path, node=x)
            elif kinds[0].kind in ("coll", "rel"):
                # a relation or collection recorded as absent (false, []) is known as well: no existence test
                self.add("potential_issue", "known_relation",
                         f"known() of {'a relation' if kinds[0].kind == 'rel' else 'a collection'} holds whenever it is recorded, "
                         "also when it is recorded as absent: \"there is a …\" is a `count` over it >= 1", path, node=x)
            return BOOL
        for i, kind in enumerate(kinds):  # and, or, not
            if kind.kind not in ("bool", "any"):
                self.add("invalid_logic", "not_a_condition", f"{op} operand {i} is a {kind.kind} value, not a condition", path, node=x)
        return BOOL

    def _arith(self, op, kinds, x, path) -> Type:
        if any(k.kind not in ("num", "any", "date", "duration") for k in kinds):
            self.add("invalid_logic", "not_numeric", f"arithmetic {op} on non-numeric operands", path, node=x)
            return Type("num", None)
        if any(k.kind in ("date", "duration") for k in kinds):
            if op not in ("+", "-"):
                self.add("invalid_logic", "not_numeric", f"{op} of dates or durations", path, node=x)
            return Type("date") if any(k.kind == "date" for k in kinds) and not (op == "-" and all(k.kind == "date" for k in kinds)) else Type("duration")
        if any(k.offset for k in kinds):
            self.add("potential_issue", "offset_unit_arithmetic", f"{op} on a temperature in Cel: use K for differences", path, node=x)
        dims = [k.dim for k in kinds if k.kind == "num"]
        if any(d is None for d in dims) or len(dims) != len(kinds):
            return Type("num", None)
        if op in ("+", "-", "min", "max"):
            if any(d != dims[0] for d in dims):
                self.add("invalid_logic", "dimension_mismatch", f"{op} mixes {', '.join(U.describe(d) for d in dims)}", path, node=x)
                return Type("num", None)
            return Type("num", dims[0])
        if op == "abs":
            return Type("num", dims[0])
        out = dims[0]
        for d in dims[1:]:
            out = U.multiply(out, d, 1 if op == "*" else -1)
        return Type("num", out)

    def _compare(self, op, args, kinds, x, path) -> None:
        # a class may be a number (1 to 4): as a value that the enum lists it is no quantity
        listed = [v for k in kinds if k.kind == "enum" for v in self.facts.get(k.ref, {}).get("values", [])]
        kinds = [Type("text") if _number(a) and a in listed else k for a, k in zip(args, kinds)]
        nums = [k for k in kinds if k.kind == "num" and k.dim is not None]
        if any(k.dim != nums[0].dim for k in nums):
            self.add("invalid_logic", "dimension_mismatch", f"{op} compares {', '.join(U.describe(k.dim) for k in kinds if k.kind == 'num')}", path, node=x)
        known = [k for k in kinds if k.kind != "any"]
        if any(k.kind != "num" for k in known) and any(not self.compatible(k, known[0]) for k in known):
            self.add("invalid_logic", "type_mismatch", f"{op} compares {', '.join(k.kind for k in kinds)}", path, node=x)
        if op not in ("==", "!=") and any(k.kind in ("bool", "text", "enum", "list") for k in kinds):
            self.add("invalid_logic", "type_mismatch", f"{op} needs ordered values", path, node=x)
        for kind in kinds:
            if kind.kind == "enum":
                allowed = self.facts.get(kind.ref, {}).get("values", [])
                for other in args:
                    if isinstance(other, (str, int, float)) and not isinstance(other, bool) and other not in allowed:
                        self.add("invalid_logic", "enum_value", f"value {other!r} is not one of {allowed} of {kind.ref}", path, node=x)
        if op == "between":
            lo, hi = literal_value(args[0]), literal_value(args[2])
            if lo and hi and lo[1] == hi[1] and (lo[0] > hi[0] or (lo[0] == hi[0] and x.get("bounds") != "[]")):
                self.add("invalid_logic", "empty_interval", "between with an empty interval (bounds swapped or excluded)", path, node=x)
        if all(is_literal(a) for a in args):
            self.add("invalid_logic", "constant", f"{op} of constants always gives the same result", path, node=x)

    # ── rules ─────────────────────────────────────────────────────────────────────────────────────────────────────────
    def run(self, targets: Targets | None = None) -> Report:
        if isinstance(self.rs, dict):
            for error in sorted(rule_set_validator().iter_errors(self.rs), key=lambda e: [str(p) for p in e.absolute_path])[:50]:
                where = tuple(error.absolute_path)
                rule = self.rs["rules"][where[1]].get("id") if len(where) > 1 and where[0] == "rules" and isinstance(where[1], int) \
                    and isinstance(self.rs.get("rules"), list) and where[1] < len(self.rs["rules"]) and isinstance(self.rs["rules"][where[1]], dict) else None
                self.add("invalid_logic", "schema", error.message[:300], where, rule=rule)
        self._vocabulary()
        self.targets = targets or resolve_targets(self.rs, self.parent_of)
        seen: set[str] = set()
        for rule in self.rules:
            self._rule = rule
            if rule.get("id") in seen:
                self.add("invalid_logic", "duplicate_id", f"rule ID {rule.get('id')} is used twice")
            seen.add(rule.get("id"))
            self._check_rule(rule)
            if rule.get("type") == "requirement":
                self.report.evaluability[rule["id"]] = evaluability(rule, self.rs)
        self._rule = None
        self._scopes()
        defined = set(derived_facts(self.rs))
        # a relation that carries a scope to the rules about a related object is used by it
        scopes = [s for s in self.rs.get("scopes", []) or [] if isinstance(s, dict)]
        links = {link for rule in self.rules for s in scopes for link in scope_relations(self.rs, rule, s)}
        for name in sorted(set(self.facts) - self.used - defined - links):
            self.add("potential_issue", "unused_fact", f"fact {name} is declared but no rule uses it", ("facts", name), rule=None)
        self._targets()
        self._cycles()
        self._duplicates_and_conflicts()
        semantics.check(self)
        completeness.logic(self)
        meaning.check(self)
        if self.legal:
            self._sources()
        return self.report

    def _check_rule(self, rule: dict) -> None:
        kind, subject = rule.get("type"), rule.get("subject")
        if subject and subject not in self.entities:
            self.add("invalid_logic", "undeclared_entity", f"subject {subject!r} is not declared in `entities`")
        if kind == "requirement":
            self.expect_bool(rule.get("require"), ("require",), subject, {})
            # a permission's `require` may be true (its condition is `when`); a duty that is a constant checks nothing
            if isinstance(rule.get("require"), bool) and rule.get("modality") != "may":
                self.add("invalid_logic", "constant_requirement",
                         "the requirement is a constant: nothing is checked. State what is required (a comparison, evidence, "
                         "an action, a judgement), or keep the wording as `unresolved`."
                         + (" The wording allows something only in the case that `when` holds: that case is what is required."
                            if "when" in rule and semantics.RESTRICTED.search(str(rule.get("text"))) else ""), ("require",))
            self.expect_bool(rule.get("when"), ("when",), subject, {})
            for i, e in enumerate(rule.get("exceptions", [])):
                self._exception(rule, e, ("exceptions", i))
            self._or_of_thresholds(rule)
            self._scope_as_obligation(rule)
            self._excluded_by_scope(rule)
        elif kind == "definition":
            self._definition(rule)
        elif kind == "derogation":
            self.expect_bool(rule.get("when"), ("when",), subject, {})
            for i, n in enumerate(rule.get("exceptions", [])):
                self.expect_bool(n.get("when"), ("exceptions", i, "when"), subject, {})
        ids: dict[str, int] = {}
        for node, path in walk({k: rule.get(k) for k in ("when", "require", "exceptions", "means") if k in rule}):
            if isinstance(node.get("id"), str):
                ids[node["id"]] = ids.get(node["id"], 0) + 1
            if "unresolved" in node:
                self.add("human_review", "unresolved", f"unresolved wording: {node['unresolved'][:120]} ({node.get('reason', '')[:120]})", path, node=node)
            if "judgement" in node:
                self.add("human_review", "judgement", f"a person must assess: {node['judgement'][:160]}", path, node=node)
            if node.get("assess") is True and "evidence" in node:
                self.add("human_review", "evidence_assessment", f"the content of {node['evidence']!r} needs professional assessment", path, node=node)
        for node_id, count in ids.items():
            if count > 1:
                self.add("invalid_logic", "duplicate_node_id", f"node id {node_id!r} is used {count} times in the rule")
        review = rule.get("review") if isinstance(rule.get("review"), dict) else {}
        for i, amb in enumerate(review.get("ambiguities", [])):
            about = amb.get("about") if isinstance(amb, dict) else "other"
            text = amb.get("text") if isinstance(amb, dict) else amb
            if isinstance(text, str) and text.startswith("ODOS check:"):
                continue
            self.add("human_review", f"ambiguity_{about}", f"{about}: {str(text)[:200]}", ("review", "ambiguities", i))
        self._wording(rule)

    def _definition(self, rule: dict) -> None:
        name = rule.get("defines")
        if "means" not in rule:
            return
        subject = name.split(".", 1)[0] if isinstance(name, str) and "." in name else rule.get("subject")
        kind = self.infer(rule["means"], ("means",), subject, {})
        decl = self.facts.get(name) if isinstance(name, str) else None
        if decl is None:
            if isinstance(name, str) and re.fullmatch(r"[a-z][a-z0-9_]*(\.[a-z][a-z0-9_]*)+", name):
                self.add("invalid_logic", "undeclared_fact", f"defines undeclared fact {name}")
            elif kind.kind not in ("bool", "any"):
                self.add("invalid_logic", "not_a_condition", "a term definition's `means` is a criterion (a condition)", ("means",))
            return
        declared = self.fact_type(name, ("defines",), None, None, {})
        if not self.compatible(kind, declared):
            self.add("invalid_logic", "definition_type", f"{name} is declared as {decl.get('type')} {decl.get('unit', '')}".rstrip()
                     + f" but defined as a {kind.kind} value{' of ' + U.describe(kind.dim) if kind.kind == 'num' else ''}"
                     + (". A class given value by value is one definition: `means` {\"cases\": [{\"when\": the criteria, \"then\": the "
                        "value}, …]}, all its values together" if decl.get("type") == "enum" and kind.kind == "bool" else ""), ("means",))
        if name in facts_used(rule["means"]):
            self.add("invalid_logic", "cycle", f"{name} is defined in terms of itself: a definition says when its term "
                     "applies by other facts. A sentence that permits or demands something of the object is no definition of it but a "
                     "requirement (`may`, `must`) with this logic as `require`", ("means",))

    def _exception(self, rule: dict, e: dict, path: tuple) -> None:
        subject = rule.get("subject")
        self.expect_bool(e.get("when"), (*path, "when"), subject, {})
        if "require" in e:
            self.expect_bool(e["require"], (*path, "require"), subject, {})
        for i, n in enumerate(e.get("exceptions", [])):
            self.expect_bool(n.get("when"), (*path, "exceptions", i, "when"), subject, {})
            if n.get("when") is True:
                self.add("invalid_logic", "always_true", "a nested exception that always holds cancels its exception entirely", (*path, "exceptions", i), node=n)
        # an alternative that always holds is another way to meet the rule ("darf auch …"); any other effect would replace
        # or disable the rule in every case
        if e.get("when") is True and e.get("effect") != "alternative":
            self.add("invalid_logic", "always_true", "exception condition is always true: the rule as written never applies", path, node=e)
        if e.get("when") is False:
            self.add("invalid_logic", "always_false", "exception condition is always false: unreachable", path, node=e)
        if e.get("effect") in ("replace", "alternative") and isinstance(e.get("require"), bool) and rule.get("modality") != "may":
            self.add("invalid_logic", "constant_requirement",
                     f"the requirement of this {e.get('effect')} exception is a constant: with it the rule checks nothing. State "
                     "what is required instead, or keep the wording as `unresolved`.", (*path, "require"), node=e)
        if e.get("effect") in ("replace", "alternative") and "require" not in e:
            self.add("invalid_logic", "missing_require", f"{e.get('effect')} exception without its own requirement", path, node=e)
        if e.get("effect") in ("not_applicable", "review") and "require" in e:
            self.add("invalid_logic", "unused_require", f"{e.get('effect')} exception carries a requirement that is never used", path, node=e)
        if e.get("effect") == "not_applicable" and "when" in rule and (
                _same(e.get("when"), rule["when"])
                or e.get("when") is not True and not e.get("exceptions") and completeness.implies(rule["when"], e.get("when"))):
            self.add("invalid_logic", "self_disabling", "the exception holds in every case the rule applies to: the rule disables itself. Its "
                     "condition belongs to the exception only.", path, node=e)
        if e.get("effect") == "alternative" and _same(e.get("require"), rule.get("require")):
            self.add("potential_issue", "same_alternative", "alternative requirement is identical to the main requirement", path, node=e)
        if e.get("effect") == "review":
            self.add("human_review", "review_exception", "while this exception applies a person decides", path, node=e)

    def _excluded_by_scope(self, rule: dict) -> None:
        """A requirement whose own condition implies an exclusion of a scope that governs it never applies: one of the two
        is wrong (an exclusion the scope's wording does not state, or a condition the rule's wording does not state)."""
        conditions = _conjuncts(rule.get("when"))
        if not conditions:
            return
        subject, named = rule.get("subject"), set(rule.get("scopes", []) or [])
        for scope in governing_scopes(self.rs, rule, self.parent_of):
            if scope.get("id") not in named and scope.get("subject") and subject and not is_a(self.entities, subject, scope["subject"]):
                continue  # a rule about a supertype: the scope restricts only some of its objects
            for j, exclusion in enumerate(scope.get("unless", []) or []):
                if any(_same(_atom(exclusion), c) for c in conditions):
                    self.add("invalid_logic", "excluded_by_scope",
                             f"the rule's condition implies exclusion {j + 1} of scope {scope.get('id')}, which governs it: the rule "
                             "never applies. Either the scope's wording does not state that exclusion, or the rule's wording does "
                             "not state that condition.", ("when",))

    def _or_of_thresholds(self, rule: dict) -> None:
        """An unconditional OR of comparisons of one fact with different literal thresholds (table rows turned into
        alternatives): the selecting condition is lost and the weakest threshold always wins."""
        for node, path in walk(rule.get("require")):
            if node.get("op") == "or":
                cmps = [a for a in node.get("args", []) if isinstance(a, dict) and a.get("op") in CMP | {"between"}]
                subjects = {json.dumps(a["args"][1 if a["op"] == "between" else 0], sort_keys=True) for a in cmps if len(a.get("args", [])) >= 2}
                if len(cmps) == len(node["args"]) >= 2 and len(subjects) == 1 and all(literal_value(a["args"][-1]) for a in cmps):
                    self.add("invalid_logic", "or_of_thresholds", "OR of literal thresholds for one value without selecting conditions (use lookup or cases)", ("require", *path), node=node)

    def _scope_as_obligation(self, rule: dict) -> None:
        req = rule.get("require")
        if isinstance(req, dict) and req.get("op") == "==" and isinstance(req.get("args"), list) and req["args"] \
                and isinstance(req["args"][0], dict) and isinstance(req["args"][0].get("fact"), str):
            name = req["args"][0]["fact"]
            if re.search(r"(in_scope|applicable|anwendbar|excluded|covered|geltungsbereich)", name):
                self.add("potential_issue", "scope_as_obligation", f"the requirement only tests {name}: probably applicability written as a duty", ("require",))

    def _own_exceptions(self, rule: dict) -> list[dict]:
        """The exceptions of a rule without those that only take a case out of it for which another rule states the cited
        sentence: what that sentence demands (its values, its conditions) is the other rule's, not this one's."""
        def stated_elsewhere(exception) -> bool:
            if not isinstance(exception, dict) or exception.get("effect") != "not_applicable":
                return False
            cited = _passages(exception)
            return bool(cited) and any(r is not rule and cited <= passages for r, passages in self._requirement_passages)
        return [e for e in rule.get("exceptions") or [] if not stated_elsewhere(e)]

    @functools.cached_property
    def _requirement_passages(self) -> list[tuple[dict, set]]:
        return [(r, _passages(r)) for r in self.rules if r.get("type") == "requirement"]

    def _wording(self, rule: dict) -> None:
        """Thresholds that the rule's own text states but no logic contains (a requirement that appears only in a
        description). Section numbers, citations and examples are not thresholds. One that the rule keeps where a person
        reads it (a point it leaves open, the label of a fact, a listed value) is not lost, and a definition without `means`
        holds nothing: `_sources` reports both by the cited wording."""
        if self.legal and rule.get("type") == "definition" and rule.get("means") is None:
            return
        from odos.rule_json.source_text import stated_quantities
        language = (self.rs.get("document") or {}).get("language")
        values = logic_numbers(rule)
        texts = [(("text",), rule.get("text")), (("title",), rule.get("title"))]
        own = {id(e) for e in self._own_exceptions(rule)}
        texts += [(("exceptions", i, "text"), e.get("text")) for i, e in enumerate(rule.get("exceptions", [])) if id(e) in own]
        missing = []
        kept = self._kept_in_words(rule) if self.legal else ""
        for path, text in texts:
            if not isinstance(text, str):
                continue
            for q in _not_held(stated_quantities(text, language), text, values):
                position = text.find(q.text)
                if position >= 0 and EXAMPLE.search(text[:position]):
                    continue
                if q.text not in kept:
                    missing.append((path, q.text))
        for path, text in missing:
            self.add("source_mismatch", "description_only", f"{text!r} is stated in the rule's text but in none of its logic", path)

    def _kept_in_words(self, rule: dict) -> str:
        """What the logic of a rule says in words: its open points and questions, the listed values it compares with and the
        labels of the facts it reads."""
        logic = {k: rule.get(k) for k in ("when", "require", "exceptions", "means")}
        said = [str(as_dict(self.facts.get(name)).get("label") or "") for name in facts_used(rule)]
        for node, _ in walk(logic):
            said += [str(node[k]) for k in ("unresolved", "judgement", "evidence", "action") if k in node]
            for arg in as_list(node.get("args")):
                said += [value for value in (arg if isinstance(arg, list) else [arg]) if isinstance(value, str)]
        return " ".join(said)

    def _told(self, rule: dict) -> set[str]:
        """The values of a rule's own text that `_wording` reported: a value the logic lacks is one problem, reported once."""
        return {m.group(1) for f in self.report.findings if f["code"] == "description_only" and f["rule"] == rule.get("id")
                if (m := re.match(r"'([^']+)'", f["message"]))}

    # ── rule set ──────────────────────────────────────────────────────────────────────────────────────────────────────
    def _vocabulary(self) -> None:
        for name, entity in self.entities.items():
            parent = entity.get("is") if isinstance(entity, dict) else None
            if parent and parent not in self.entities:
                self.add("invalid_logic", "undeclared_entity", f"entity {name} is a {parent!r}, which is not declared", ("entities", name), rule=None)
            if parent and name in lineage(self.entities, parent):
                self.add("invalid_logic", "cycle", f"entity {name} is its own supertype", ("entities", name), rule=None)
        labels: dict[str, list[str]] = {}
        for name, decl in self.facts.items():
            if not isinstance(decl, dict):
                continue
            owner = name.split(".", 1)[0]
            if owner not in self.entities:
                self.add("invalid_logic", "undeclared_entity", f"fact {name}: entity {owner!r} is not declared", ("facts", name), rule=None)
            if decl.get("items") and decl["items"] not in self.entities:
                self.add("invalid_logic", "undeclared_entity", f"fact {name}: item entity {decl['items']!r} is not declared", ("facts", name), rule=None)
            if decl.get("type") == "quantity" and decl.get("unit") and not U.is_known(decl["unit"]):
                self.add("invalid_logic", "unknown_unit", f"fact {name}: unit {decl['unit']!r} is not in the unit registry", ("facts", name), rule=None)
            if decl.get("unit") and decl.get("type") != "quantity":
                self.add("invalid_logic", "unit_on_non_quantity", f"fact {name} has a unit but is a {decl.get('type')}", ("facts", name), rule=None)
            if decl.get("type") == "enum" and len(set(map(str, decl.get("values", [])))) != len(decl.get("values", [])):
                self.add("invalid_logic", "enum_duplicate", f"fact {name} lists a value twice", ("facts", name), rule=None)
            labels.setdefault(_norm(str(decl.get("label") or "")), []).append(name)
        for names in labels.values():
            owners = {n.split(".", 1)[0] for n in names}
            if len(names) > 1 and len({tuple(lineage(self.entities, o))[-1:] for o in owners}) == 1:
                inherited = sorted((a, b) for a in names for b in names if a != b and b.split(".", 1)[0] in lineage(self.entities, a.split(".", 1)[0])[1:])
                message = (f"fact {inherited[0][0]} repeats {inherited[0][1]}, which {inherited[0][0].split('.', 1)[0]} inherits from its supertype: "
                           f"one fact under two names?" if inherited else f"facts {sorted(names)} have the same label: one concept or two?")
                self.add("potential_issue", "possible_synonyms", message, ("facts",), rule=None)

    def _scope_logic(self, scope: dict, path: tuple) -> None:
        for key in ("when", "for"):
            self.expect_bool(scope.get(key), (*path, key), scope.get("subject"), {})
        for j, exclusion in enumerate(scope.get("unless", [])):
            self.expect_bool(exclusion, (*path, "unless", j), scope.get("subject"), {})

    def _scopes(self) -> None:
        ids = set()
        for i, scope in enumerate(self.rs.get("scopes", []) or []):
            if not isinstance(scope, dict):
                continue
            if scope.get("id") in ids:
                self.add("invalid_logic", "duplicate_id", f"scope ID {scope['id']} is used twice", ("scopes", i), rule=None)
            ids.add(scope.get("id"))
            subject = scope.get("subject")
            if subject and subject not in self.entities:
                self.add("invalid_logic", "undeclared_entity", f"scope {scope.get('id')}: subject {subject!r} is not declared", ("scopes", i), rule=None)
            self._scope_logic(scope, ("scopes", i))
            if isinstance(scope.get("for"), bool):
                self.add("invalid_logic", "constant_condition", f"scope {scope.get('id')}: `for` is the constant {scope['for']}: "
                         "it names the class of objects the scope restricts, or is left out", ("scopes", i, "for"), rule=None)
            parts, excepted = scope_parts(scope), scope_exceptions(scope)
            if "document" in parts and len(parts) > 1:
                self.add("invalid_logic", "scope_parts", f"scope {scope.get('id')}: `governs` names the whole document and "
                         "parts of it: the document, or the parts", ("scopes", i, "governs"), rule=None)
            for j, element in enumerate(excepted):
                if "document" not in parts and not any(within(element, part, self.parent_of) for part in parts):
                    self.add("invalid_logic", "scope_parts", f"scope {scope.get('id')}: `except` names {element}, which lies in no "
                             "part the scope governs: an excepted provision is a part of what the scope governs",
                             ("scopes", i, "except", j), rule=None, element=element)
        for rule in self.rules:
            for name in rule.get("scopes", []):
                if name not in ids:
                    self.add("invalid_logic", "unknown_scope", f"names unknown scope {name}", ("scopes",), rule=rule.get("id"))

    def _targets(self) -> None:
        rules = self.by_id
        for r in self.targets.resolutions:
            entry = {"derogation": r.derogation, "status": r.status, "rule": r.rule, "node": r.node, "reason": r.reason}
            self.report.targets.append(entry)
            self._rule = rules.get(r.derogation)
            if r.status == "unresolved":
                self.add("human_review", "target_unresolved", f"derogation target not found: {r.reason}; kept for review", ("target",))
            elif r.status == "no_effect":
                self.add("potential_issue", "redundant_derogation", f"the derogation changes nothing: {r.reason}", ("target",))
            elif r.status == "ambiguous":
                self.add("human_review", "target_ambiguous", f"the requirement {r.rule} that this derogation changes cannot be determined precisely ({r.reason}); it applies as review", ("target",))
            if r.status == "resolved" and self._rule and self._rule.get("effect") == "replace" and r.node:
                target = rules.get(r.rule) or {}
                node = _at(target, node_ids(target).get(r.node))
                if node is not None and "require" in self._rule:
                    a = self.infer(self._rule["require"], ("require",), self._rule.get("subject") or target.get("subject"), {})
                    b = self.infer(node, (), target.get("subject"), {})
                    if not self.compatible(a, b):
                        self.add("invalid_logic", "replace_type", f"replaces node {r.node} of {r.rule} ({b.kind}) with a {a.kind} value", ("require",))
        for rule_id, node, ds in replace_conflicts(self.rs, self.targets):
            self._rule = rules.get(ds[0])
            self.add("human_review", "competing_replacements", f"{', '.join(ds)} all replace {rule_id}{'/' + node if node else ''}: never resolved by order", ("target",))
        self._rule = None

    def _cycles(self) -> None:
        graph: dict[str, set[str]] = {}
        defined = derived_facts(self.rs)
        for rule in self.rules:
            rid = rule.get("id")
            body = {k: v for k, v in rule.items() if k in ("when", "require", "exceptions", "means")}
            graph.setdefault(rid, set()).update(rules_referenced(body))
            graph[rid].update(defined[f] for f in facts_used(body) if f in defined and defined[f] != rid)
        reported: set[frozenset] = set()
        state: dict[str, int] = {}
        stack: list[str] = []

        def visit(n: str) -> None:
            state[n] = 1
            stack.append(n)
            for m in sorted(graph.get(n, ())):
                if state.get(m) == 1:
                    cycle = stack[stack.index(m):] + [m]
                    if frozenset(cycle) not in reported:
                        reported.add(frozenset(cycle))
                        self.add("invalid_logic", "cycle", "circular dependency: " + " -> ".join(cycle), rule=m)
                elif m in graph and state.get(m) is None:
                    visit(m)
            stack.pop()
            state[n] = 2

        for n in sorted(graph, key=str):
            if state.get(n) is None:
                visit(n)

    def _duplicates_and_conflicts(self) -> None:
        signatures: dict[str, list[str]] = {}
        simple = []
        for rule in self.rules:
            if rule.get("type") != "requirement":
                continue
            key = json.dumps([rule.get("subject"), rule.get("when"), rule.get("require"), rule.get("modality")], sort_keys=True)
            signatures.setdefault(key, []).append(rule.get("id"))
            if rule.get("modality") == "must" and not rule.get("exceptions"):
                interval = _interval(rule.get("require"))
                if interval:
                    simple.append((rule, interval))
        for ids in signatures.values():
            if len(ids) > 1:
                self.add("potential_issue", "duplicate", f"rules {ids} state the same requirement", rule=ids[0])
        targeted = {r.rule for r in self.targets.resolutions}
        for i, (r1, a) in enumerate(simple):
            for r2, b in simple[i + 1:]:
                if r1.get("subject") != r2.get("subject") or a[0] != b[0] or not _same(r1.get("when"), r2.get("when")) \
                        or r1["id"] in targeted or r2["id"] in targeted:
                    continue
                lo = max((a[1], not a[2]), (b[1], not b[2]))
                hi = min((a[3], a[4]), (b[3], b[4]))
                if lo[0] > hi[0] or (lo[0] == hi[0] and (lo[1] or not hi[1])):
                    self.add("potential_issue", "conflict", f"conflicts with {r2['id']}: no value of {a[0]} meets both under the same condition", rule=r1["id"])

    def _definition_values(self, rule: dict, source, language, cited_by: dict, numbers_of: dict) -> None:
        """A definition whose wording states values its `means` does not hold (since 2026-12-04): a measuring convention
        ("bleiben außer Betracht: Vorbauten, wenn sie … nicht mehr als 1,50 m vortreten") kept as text only, or with a
        part of its values, lets a check measure what the text disregards. A value another rule citing the same
        sentence holds is that rule's part."""
        from odos.rule_json.source_text import dates, stated_quantities
        cited = source.units_cited(_citations(rule))
        if not cited:
            return
        text = source.wording(_citations(rule))
        values = logic_numbers(rule)
        for name in facts_used(rule):
            definition = self.by_id.get(derived_facts(self.rs).get(name))
            if definition and definition is not rule:
                values += logic_numbers(definition)
        others = [(cited_by[id(r)] & cited, numbers_of[id(r)]) for r in self.rules
                  if r is not rule and id(r) in cited_by and cited_by[id(r)] & cited]
        others += [(units, logic_numbers(r)) for r in self.rules if r is not rule and r.get("type") == "definition"
                   for units in [source.units_cited(_citations(r)) & cited] if units]
        missing = [q.text for q in _not_held(stated_quantities(text, language, source), text, values) if not _code(q, text, language) and q.text not in self._told(rule)
                   and not any(_matches(q, numbers) and any(q.text in source.text_of(u) for u in units) for units, numbers in others)]
        missing += [t for d, t in dates(text, language) if d not in logic_dates(rule)]
        if missing:
            held = "its `means` does not contain" if rule.get("means") is not None else "it has no `means` that contains"
            self.add("source_mismatch", "source_value_missing",
                     f"the definition's wording states {', '.join(map(repr, dict.fromkeys(missing)))}, which {held}: a "
                     "measuring rule or definition that leaves out its values lets a check count what the text disregards "
                     "(or disregard what it counts)", ("means",))

    # ── source ────────────────────────────────────────────────────────────────────────────────────────────────────────
    def _sources(self) -> None:
        from odos.rule_json.document_profiles import profile_for
        from odos.rule_json.source_text import SourceText, dates, stated_quantities
        legal = self.legal
        nodes, parent = {}, {}

        def visit(items, above=None):
            for n in items or []:
                if isinstance(n, dict) and isinstance(n.get("id"), str):
                    nodes[n["id"]] = n
                    parent[n["id"]] = above
                    visit(n.get("children"), n["id"])
        structure = legal.get("structure")
        visit(structure)
        introducing = list_coverage.introducing(structure)
        # a sentence is a sentence of the element it stands in and of every element around that one: the text after
        # a list is an element of its own inside the Absatz whose sentences it continues
        sentence_elements: dict[str, set[str]] = {}
        for s in legal.get("sentences", []):
            if isinstance(s, dict):
                held = sentence_elements.setdefault(s["id"], set())
                for r in s.get("ranges", []):
                    element = r.get("elementId")
                    while element is not None and element not in held:
                        held.add(element)
                        element = parent.get(element)
        source = SourceText.of(legal)
        language = source.language
        profile = profile_for(legal)
        lang = (language or "").split("-")[0]
        recommend = dict(profile.recommendation_words).get(lang)
        binding = dict(profile.binding_words).get(lang)
        requirements = [r for r in self.rules if r.get("type") == "requirement"]
        cited_by = {id(r): source.units_cited(_citations({**r, "exceptions": self._own_exceptions(r)})) for r in requirements}
        numbers_of = {id(r): logic_numbers(r) for r in requirements}
        for scope_index, scope_entry in enumerate(self.rs.get("scopes", []) or []):
            if isinstance(scope_entry, dict):
                semantics.list_items(self, scope_entry, {k: scope_entry.get(k) for k in ("for", "when", "unless")}, nodes, ("scopes", scope_index), rule=None)
        for rule in self.rules:
            self._rule = rule
            for s, where in all_sources(rule):
                if s.element not in nodes:
                    self.add("source_mismatch", "unknown_element", f"cites element {s.element}, which is not in the document", tuple(where.strip("/").split("/")) if where else (), element=s.element)
                elif s.sentence and s.element not in sentence_elements.get(s.sentence, set()):
                    self.add("source_mismatch", "unknown_sentence", f"sentence {s.sentence} is not a sentence of {s.element}", element=s.element)
                elif s.role == "primary" and nodes[s.element].get("type") in ("note", "example", "figure", "footnote"):
                    self.add("potential_issue", "informative_primary", f"cites informative {nodes[s.element].get('type')} {s.element} as its wording", element=s.element)
            if rule.get("type") == "definition":
                self._definition_values(rule, source, language, cited_by, numbers_of)
                meaning.rest_of_cases(self, rule, [source.text_of(u) for u in sorted(source.units_cited(_citations(rule)))], lang)
            if rule.get("type") != "requirement":
                continue
            cited = cited_by[id(rule)]
            values, iso = list(numbers_of[id(rule)]), logic_dates(rule)
            for name in facts_used(rule):  # the values of the definitions it uses (g_min = max(360 mm, ...))
                definition = self.by_id.get(derived_facts(self.rs).get(name))
                if definition:
                    values += logic_numbers(definition)
            text = source.wording(_citations({**rule, "exceptions": self._own_exceptions(rule)}))
            semantics.alternative_wording(self, rule, text, lang)
            semantics.list_items(self, rule, {k: rule.get(k) for k in ("when", "require", "exceptions")}, nodes, ())
            semantics.condition_as_requirement(self, rule, cited, source, nodes, lang)
            semantics.inverted_limit(self, rule, cited, source, lang)
            semantics.condition_not_in_logic(self, rule, cited, source, lang)
            meaning.exceptions_of_parts(self, rule, nodes, lang)
            meaning.examples(self, rule, introducing)
            meaning.limit_boundary(self, rule, cited, source, lang)
            # a sentence several rules share: each holds its part of the values ("h mindestens …, a mindestens …")
            shared = [(cited_by[id(r)] & cited, numbers_of[id(r)]) for r in requirements if r is not rule and cited_by[id(r)] & cited]
            missing = [q.text for q in _not_held(stated_quantities(text, language, source), text, values)
                       if q.text not in self._told(rule) and not any(_matches(q, numbers) and any(q.text in source.text_of(u) for u in units) for units, numbers in shared)]
            missing += [t for d, t in dates(text, language) if d not in iso]
            if missing:
                self.add("source_mismatch", "source_value_missing", f"the cited wording states {', '.join(map(repr, dict.fromkeys(missing)))}, which no logic of the rule contains")
            if recommend and binding and text:
                modality = rule.get("modality")
                if modality in ("must", "must_not") and re.search(recommend, text, re.I) and not re.search(binding, text, re.I):
                    self.add("potential_issue", "modality_wording", "the wording is a recommendation, the modality a duty")
                if modality in ("should", "should_not") and re.search(binding, text, re.I) and not re.search(recommend, text, re.I):
                    self.add("potential_issue", "modality_wording", "the wording is binding, the modality a recommendation")
        self._rule = None
        meaning.neighbours(self, parent, source, lang)
        fidelity.check(self, fidelity.wording_of(legal))
        completeness.check_sources(self, legal)
        self.report.coverage = coverage(self.rs, legal, self.scope, rejected=self.rejected, exclude=self.exclude)
        for entry in self.report.coverage.get("uncitedNormative", []):
            element = source.element_of(entry["id"])
            if entry.get("listItem"):
                # a list item no record cites, named by what it states: a missing definition is not a missing duty
                label = list_coverage.KIND_LABEL.get(entry.get("kind"), "requirement")
                self.add("source_mismatch", "uncited_normative", f"possibly missing {label} (list item {entry['id'].rsplit('/', 1)[-1]}), "
                         f"no rule cites it: {entry['text'][:120]}", rule=None, element=element)
                continue
            self.add("source_mismatch", "uncited_normative", ("statement no rule makes, in a passage cited for another one: "
                     if entry.get("statement") else "normative text no rule cites: ") + entry["text"][:240], rule=None, element=element)
        held, index = set(), completeness.Index(legal)
        for entry in self.report.coverage.get("uncitedExplained", []):
            if entry.get("listItem") and entry.get("reason") == "cited_only_by_rejected":
                held.add(entry["id"])
                self.add("source_mismatch", "cited_only_by_rejected", "only a rejected candidate cites this list item "
                         f"({list_coverage.KIND_LABEL.get(entry.get('kind'), 'requirement')}): it is not in the rule set "
                         "(see the rejected candidates)", rule=None, element=entry["id"])
        for unit in self.report.coverage.get("citedOnlyByRejected", []):
            element = source.element_of(unit)
            if element in held or any(index.within(element, h) for h in held):
                continue  # reported as the list item it is (or belongs to)
            self.add("source_mismatch", "cited_only_by_rejected", "only a rejected candidate cites this text: its requirement is "
                     "not in the rule set (see the rejected candidates)", rule=None, element=element)


# ── helpers ───────────────────────────────────────────────────────────────────────────────────────────────────────────

# Operative statements without a modal verb that still state a requirement or a rule of the document (since 2026-12-04):
# a fused zu-infinitive ("ist eine Betriebsanleitung beizufügen"), a consequence clause ("…, so wird der Behälter in die
# höchste Kategorie eingestuft") and a classification or calculation stated as fact ("is classified in category II").
OPERATIVE = {
    "de": re.compile(r"(?i)\b(?:ist|sind|hat|haben)\b[^.;]{0,120}?\b[a-zäöü]{2,}zu[a-zäöü]{2,}en\b(?=\s*(?:[.,;:]|$|und\b|oder\b))|"
                     r",\s*so\s+(?:wird|werden|ist|sind|gilt|gelten|erfolgt|erfolgen|richte[tn])\b|"
                     r"\b(?:wird|werden)\b[^.;]{0,120}?\b(?:eingestuft|zugeordnet|eingeteilt|berechnet|bemessen|ermittelt|bestimmt)\b"),
    "en": re.compile(r"(?i)\b(?:is|are|shall\s+be)\s+(?:\w+\s+)?(?:classified|assigned|calculated|determined|deemed)\b"),
}

_CODE_BEFORE = re.compile(r"(?i)(?:klassen?|unterklassen?|kategorien?|gruppen?|abschnitte?|nummern?|nr\.|anhang|anlage|"
                          r"class(?:es)?|categor(?:y|ies)|divisions?|groups?|sections?|points?|annex|item)\s*(?:[\w.]+\s*(?:,|und|and|or|oder|bis|to)\s*)*$")


def _code(q, text: str, language: str | None) -> bool:
    """A number without unit that names a class, category or section ("Unterklassen 1.1, 1.2 und 1.3", "Kategorie 2"),
    or, in German text, a dotted number (the decimal sign is a comma): a code, not a value."""
    if q.unit:
        return False
    if (language or "").startswith("de") and "." in q.text and "," not in q.text:
        return True
    at = text.find(q.text)
    return at >= 0 and bool(_CODE_BEFORE.search(text[max(0, at - 60):at]))


def _same(a, b) -> bool:
    return json.dumps(a, sort_keys=True) == json.dumps(b, sort_keys=True)


def _atom(x):
    """A boolean fact compared with true is that fact."""
    args = x.get("args") if isinstance(x, dict) and x.get("op") == "==" else None
    if isinstance(args, list) and len(args) == 2 and any(a is True for a in args):  # `is`: 1 == True in Python
        other = args[1] if args[0] is True else args[0]
        if isinstance(other, dict) and set(other) == {"fact"}:
            return other
    return x


def _conjuncts(x) -> list:
    """The conditions that all hold when `x` holds (the operands of nested `and`s), as atoms."""
    if isinstance(x, dict) and x.get("op") == "and" and isinstance(x.get("args"), list):
        return [c for a in x["args"] for c in _conjuncts(a)]
    return [_atom(x)] if isinstance(x, dict) else []


def _norm(label: str) -> str:
    return re.sub(r"[^a-z0-9äöüß]+", " ", label.lower()).strip()


def _at(rule: dict, path: tuple | None):
    if path is None:
        return None
    node = {k: rule.get(k) for k in ("when", "require", "exceptions", "means") if k in rule}
    for key in path:
        node = node[key]
    return node


def _interval(req):
    """(fact, low, low included, high, high included) of a simple bound check, base units; None otherwise."""
    if not isinstance(req, dict) or not isinstance(req.get("args"), list):
        return None
    op, a = req.get("op"), req["args"]
    inf = Fraction(10**30)
    if op in (">=", ">", "<=", "<") and len(a) == 2 and isinstance(a[0], dict) and "fact" in a[0] and literal_value(a[1]):
        v = literal_value(a[1])[0]
        return {">=": (a[0]["fact"], v, True, inf, False), ">": (a[0]["fact"], v, False, inf, False),
                "<=": (a[0]["fact"], -inf, False, v, True), "<": (a[0]["fact"], -inf, False, v, False)}[op]
    if op == "between" and len(a) == 3 and isinstance(a[1], dict) and "fact" in a[1] and literal_value(a[0]) and literal_value(a[2]):
        b = req.get("bounds", "[]")
        return a[1]["fact"], literal_value(a[0])[0], b[0] == "[", literal_value(a[2])[0], b[1] == "]"
    return None


def logic_numbers(rule: dict, durations: bool = True) -> list[tuple[float, str | None]]:
    """Every number of a rule's logic with its unit (table values included), as written; `durations`: also those of a
    period ("P14D"), which a text may write in another unit."""
    out: list[tuple[float, str | None]] = []
    body = {k: v for k, v in rule.items() if k in ("when", "require", "exceptions", "means")}

    def visit(x, unit=None):
        if _number(x):
            out.append((float(x), unit))
        elif isinstance(x, list):
            for v in x:
                visit(v, unit)
        elif isinstance(x, dict):
            if "value" in x and "unit" in x and _number(x["value"]):
                out.append((float(x["value"]), x["unit"]))
                return
            if x.get("op") == "/" and isinstance(x.get("args"), list) and len(x["args"]) == 2 and _number(x["args"][1]) and x["args"][1]:
                # "ein Drittel der Breite" written exactly: breite / 3, or 2 / 3 * breite
                out.append(((float(x["args"][0]) if _number(x["args"][0]) else 1.0) / float(x["args"][1]), None))
            if "table" in x:
                def rows(t):
                    for k, v in t.items():
                        if re.fullmatch(r"-?\d+(?:\.\d+)?", str(k)):
                            out.append((float(k), None))
                        rows(v) if isinstance(v, dict) else visit(v, x.get("unit"))
                rows(x["table"])
            for k, v in x.items():
                if k not in ("table", "src", "id", "text", "reason"):
                    visit(v, unit)
                if durations and k == "duration" and isinstance(v, str):
                    out.extend((float(n), None) for n in re.findall(r"\d+(?:\.\d+)?", v))
            for k in ("within", "for"):
                if durations and isinstance(x.get(k), str):
                    out.extend((float(n), None) for n in re.findall(r"\d+(?:\.\d+)?", x[k]))
    visit(body)
    return out


def logic_dates(rule: dict) -> set[str]:
    out = set()
    for node, _ in walk({k: rule.get(k) for k in ("when", "require", "exceptions")}):
        for key in ("date", "before"):
            if isinstance(node.get(key), str) and re.fullmatch(r"\d{4}-\d{2}-\d{2}", node[key]):
                out.add(node[key])
    return out


# what a text writes between a bracket and a quantity to say that it is the one before the bracket ("(= 100 cm³/m³)")
_EQUATED = re.compile(r"(?i)\s*(?:=|≙|entspricht|entsprechend|equal to|equivalent to|correspond(?:s|ing) to)\s*(?:etwa|rund|ca\.|about|approx\.|approximately)?\s*")
# units that `source_units` has no code for, read only to compare two statements of one quantity
_WRITTEN_UNITS = ((re.compile(r"dB$", re.I), "dB"), (re.compile(r"\b(?:Tage?n?|days?)$", re.I), "d"), (re.compile(r"\b(?:Wochen?|weeks?)$", re.I), "wk"))
_SOUND_REFERENCE = 20e-6  # Pa: the sound pressure of 0 dB


def _not_held(stated: list, text: str, values: list[tuple[float, str | None]]) -> list:
    """The quantities of a text that the logic does not hold. One that gives a held one once more in brackets is no value
    of its own (`_repeats`)."""
    held = [q for q in stated if _matches(q, values)]
    return [q for q in stated if q not in held and not any(_repeats(q, h, text) for h in held)]


def _repeats(q, held, text: str) -> bool:
    """Whether `q` stands in brackets after `held` and is the same quantity: the text says so ("100 ppm (= 100 cm³/m³)"),
    the amounts are equal ("72 Stunden (3 Tage)"), or it is the level of that sound pressure ("63 Pa (130 dB)"). Any other
    quantity there is a limit of its own ("200 kPa (80 °C)", "2 m (Schwelle höchstens 3 cm)")."""
    bracket = re.search(rf"{re.escape(held.text)}\s*\(([^()]{{0,20}}?){re.escape(q.text)}", text)
    if not bracket:
        return False
    if _EQUATED.fullmatch(bracket.group(1)):
        return True
    first, again = _in_base_units(held), _in_base_units(q)
    if first is None or again is None:
        return False
    if again[1] == U.parse("dB").dim and first[1] == U.parse("Pa").dim and first[0] > 0:
        return abs(20 * math.log10(float(first[0]) / _SOUND_REFERENCE) - float(again[0])) <= 0.5  # levels are written rounded
    return first == again


def _in_base_units(q) -> tuple[Fraction, tuple] | None:
    unit = q.unit or next((code for written, code in _WRITTEN_UNITS if written.search(q.text)), None)
    return U.to_base(q.value, unit) if unit and U.is_known(unit) else None


def _matches(q, values: list[tuple[float, str | None]]) -> bool:
    """Whether a stated quantity is in the logic: the same number, a percentage as a fraction, or the same quantity in
    another unit (exact conversion)."""
    numbers = {v for v, _ in values}
    if q.matches(numbers):
        return True
    if q.unit:
        try:
            stated = U.to_base(q.value, q.unit)
        except U.UnknownUnit:
            return False
        for v, unit in values:
            try:
                if unit and U.to_base(v, unit) == stated:
                    return True
            except U.UnknownUnit:
                continue
    return False


def _passages(record: dict) -> set[tuple[str, str | None]]:
    """The elements and sentences a record names as its own wording."""
    return {(s.element, s.sentence) for s in sources(record.get("src")) if s.role == "primary"}


def _citations(rule: dict) -> list[Source]:
    """Every source of a rule (its own, its nodes' and its exceptions'). A definition's `definition` source is its own
    wording, so it counts as primary."""
    definition = rule.get("type") == "definition"
    return [replace(s, role="primary") if definition and s.role == "definition" else s for s, _ in all_sources(rule)]


def _candidate_citations(candidate) -> list[Source]:
    """The sources of a rejected candidate, which need not be valid Rule JSON."""
    if not isinstance(candidate, dict):
        return []
    try:
        return _citations(candidate)
    except (AttributeError, KeyError, TypeError, ValueError):
        return []


# the first cell of a row of a reference table ("Abschnitt 3", "Anhang A.1, Tabelle A.1", "Annex B", "§ 5")
REFERENCE_CELL = re.compile(r"\s*(?:Abschnitt|Absatz|Kapitel|Anhang|Tabelle|Bild|Gleichung|Artikel|Section|Clause|Annex|"
                            r"Table|Figure|Equation|Article|§)\s*[\dA-Z]", re.I)
POSSIBILITY = re.compile(r"\b(?:kann|können|can|could)\b", re.I)
REPEALED = re.compile(r"^\W*(?:weggefallen|aufgehoben|gestrichen|repealed|deleted)\W*$", re.I)


def coverage(ruleset: dict, legal: dict, scope: list[str] | None = None, rejected: list[dict] | None = None,
             exclude: list[str] | None = None) -> dict:
    """Which sentences and elements no rule cites as primary wording (rule, node or exception level). Citation is not
    proof that a requirement is represented faithfully.

    Uncited text that looks normative is sorted by why it may be uncited: `uncitedNormative` keeps only what may be a
    missing requirement; `uncitedExplained` lists the rest with a `reason`: `cited_only_by_rejected` (a rejected
    candidate holds it), `referenced` (a table or formula a rule cites as reference or context, so its values are
    used, or text a rule cites with role `reference` as completing it), `definition_used` (a definition rules cite with role `definition`), `declared` (a table of symbols whose
    rows are declared facts), `reference_list` (a table that lists provisions of the document) and `possibility`
    (a technical standard's "kann"/"can": no rule), `introduction` (the beginning of a sentence that other elements
    continue: list items, each of which is looked at by itself, or text a rule cites). An entry with `statement` is one
    statement of a passage that is cited for another one (`statement_coverage`)."""
    from odos.rule_json.document_profiles import profile_for
    from odos.rule_json.source_text import NORMATIVE_WORDING, SourceText, coverage as record_coverage
    source = SourceText.of(legal, scope, exclude)
    cited = [_citations(r) for r in ruleset.get("rules", []) if isinstance(r, dict)]
    cited += [[s for node, _ in walk(scope_entry) if "src" in node for s in sources(node["src"])]
              for scope_entry in ruleset.get("scopes", []) or [] if isinstance(scope_entry, dict)]
    # a candidate set aside because it states another part's text ("context") does not hold that text: its own part decides
    candidates = [_candidate_citations(c.get("candidate")) for c in rejected or [] if isinstance(c, dict) and c.get("kind") != "context"]
    result = record_coverage(cited, source, candidates)
    # 3.0 only (2026-12-04): operative statements the shared wording patterns do not count as normative
    pattern = OPERATIVE.get((legal.get("language") or "").split("-")[0].lower())
    if pattern:
        listed = {e["id"] for e in result["uncitedNormative"]}
        result["uncitedNormative"] += [e for e in result["uncitedSentences"] if e["id"] not in listed
                                       and e["category"] == "provision" and re.search(pattern, source.text_of(e["id"]))]
    # a sentence of a definitions provision defines or extends a term whatever its verb ("Einrichten ist …",
    # "… umfasst …", "includes"): uncited, a definition is missing
    from odos.llm.extraction.request_context import DEFINITIONS_TITLE, _framing_units
    from odos.rule_json.source_text import _nodes as _parts
    defining = {part["id"] for unit, _ in _framing_units(legal, DEFINITIONS_TITLE) for part in _parts([unit])}
    listed = {e["id"] for e in result["uncitedNormative"]}
    definitional = {e["id"] for e in result["uncitedSentences"] if e["category"] == "provision"
                    and not defining.isdisjoint(source.sentence_elements.get(e["id"], (e["id"],))) and not REPEALED.match(source.text_of(e["id"]))}
    result["uncitedNormative"] += [e for e in result["uncitedSentences"] if e["id"] in definitional and e["id"] not in listed]
    result["nodeSources"] = sum(1 for r in ruleset.get("rules", []) if isinstance(r, dict)
                                for node, path in walk({k: r.get(k) for k in ("when", "require", "exceptions")}) if "src" in node)
    supporting = set().union(set(), *(source.units_cited(v, ("context", "reference", "definition")) for v in cited))
    # text a rule names as completing it (role `reference`): its requirement is stated by that rule
    completing = set().union(set(), *(source.units_cited(v, ("reference",)) for v in cited))
    facts = ruleset.get("facts") if isinstance(ruleset.get("facts"), dict) else {}
    declared = {_norm(str(d.get(k))) for d in facts.values() if isinstance(d, dict) for k in ("symbol", "label") if d.get(k)}
    # a symbol is also declared when a fact's label carries it ("Höhe H_G"); symbols are case-sensitive (h, H)
    symbols = {t for d in facts.values() if isinstance(d, dict) for k in ("symbol", "label") if d.get(k)
               for t in re.split(r"[^\w]+", str(d[k])) if t}
    standard = profile_for(legal).name == "technical_standard"
    language = (legal.get("language") or "").split("-")[0].lower()
    rejected_units = set(result["citedOnlyByRejected"])

    def reason(entry: dict) -> str:
        unit, kind = entry["id"], entry["category"]
        if unit in rejected_units:
            return "cited_only_by_rejected"
        if (kind in ("table", "formula") and unit in supporting) or unit in completing:
            return "referenced"
        if (kind == "definition" or unit in definitional) and unit in supporting:
            return "definition_used"
        if unit in source.tables:
            rows = [r.split(" | ") for r in source.tables[unit].split("; ")[1:]]
            if rows and sum(any(_norm(c) in declared for c in r[:2]) or r[0].strip() in symbols for r in rows) * 2 >= len(rows):
                return "declared"
            if rows and sum(bool(REFERENCE_CELL.match(r[0])) for r in rows) * 2 >= len(rows):
                return "reference_list"
        pattern = NORMATIVE_WORDING.get(language)
        text = entry["text"] if entry.get("statement") else source.text_of(unit)
        if standard and pattern and POSSIBILITY.search(text) and not re.search(pattern, POSSIBILITY.sub(" ", text), re.I):
            return "possibility"
        # the items of a list are looked at one by one; other text completes the sentence when a rule cites it
        if not entry.get("statement") and statement_coverage.unfinished(text) and any(
                e in reached or index.nodes[e].get("type") in list_coverage.LIST_TYPES for e in continuing.get(source.element_of(unit), ())):
            return "introduction"
        return "possibly_missing"

    # list items (2026-12-05): a list read as one sentence is not cited as a whole by a record that cites one item;
    # each item is a unit of its own (`list_coverage`), reported with what it states (definition, exclusion, obligation, …)
    from odos.rule_json.completeness import Index, applicability_provisions
    index = Index(legal)
    applying = set().union(set(), *(index.descendants(a) for a in applicability_provisions(legal, index)))
    items = list_coverage.coverage(legal, source, cited, candidates, defining_elements=defining, applying_elements=applying)
    result["uncitedNormative"] = [e for e in result["uncitedNormative"] if e["id"] not in items["sentences"]] + items["uncited"]
    result["listItems"] = items["summary"]
    # what completes a sentence that an element leaves open: the elements in it, and the items of a list after it
    continuing: dict[str, list[str]] = {}
    for item, introduction in list_coverage.introducing(legal.get("structure")).items():
        if item in index.nodes:
            continuing.setdefault(str(introduction.get("id")), []).append(item)
    for element, above in index.parent.items():
        if above:
            continuing.setdefault(above, []).append(element)
    # a passage of several statements is cited as soon as one of them has a rule: the others are looked at one by one
    records = [r for r in [*ruleset.get("rules", []), *(ruleset.get("scopes") or [])] if isinstance(r, dict)]
    result["uncitedNormative"] += statement_coverage.unstated(ruleset, source, records, continuing.keys())
    reached = {above for citations in cited for c in citations if c.role == "primary" for above in index.line(c.element)}
    for entry in result["uncitedNormative"]:
        entry["reason"] = entry.get("reason") or reason(entry)
    result["uncitedExplained"] = [e for e in result["uncitedNormative"] if e["reason"] != "possibly_missing"]
    result["uncitedNormative"] = [e for e in result["uncitedNormative"] if e["reason"] == "possibly_missing"]
    return result



def evaluability(rule: dict, ruleset: dict | None = None) -> dict:
    """Derived, never declared: what checking the rule needs. `class` is the most demanding need: unresolved >
    judgement > action > evidence > facts (deterministic from data)."""
    needs = set()
    body = {k: rule.get(k) for k in ("when", "require", "exceptions") if k in rule}
    for node, _ in walk(body):
        for key in LEAVES:
            if key in node:
                needs.add(key)
        if "fact" in node or "over" in node:
            needs.add("facts")
        if "rule" in node and "is" in node:
            needs.add("rules")
    if ruleset:
        for scope in governing_scopes(ruleset, rule):
            if any(k in node for node, _ in walk(scope) for k in LEAVES):
                needs.add("unresolved" if any("unresolved" in n for n, _ in walk(scope)) else "judgement")
    order = ["unresolved", "judgement", "action", "evidence", "facts"]
    cls = next((k for k in order if k in needs), "facts")
    return {"class": {"facts": "deterministic", "evidence": "evidence", "action": "procedure", "judgement": "human_judgement",
                      "unresolved": "unresolved"}[cls], "needs": sorted(needs)}


def reader(entities: dict, facts: dict, rules: list[dict]) -> Callable[[dict], tuple[frozenset, frozenset]]:
    """A function that gives, for one rule or scope, the declared facts it reads as the validator resolves them (also those
    of a supertype, at the end of a relation, of the items of a collection), and what is wrong with it under these
    declarations, as (code, path). `rules`: the rules it may refer to."""
    validator = Validator({"entities": entities, "facts": facts, "rules": rules})

    def read(record: dict) -> tuple[frozenset, frozenset]:
        validator.used, validator.report = set(), Report()
        validator._rule = {k: v for k, v in record.items() if k not in ("text", "title", "review")}
        if "type" in record:
            validator._check_rule(validator._rule)
        else:
            validator._scope_logic(record, ())
        return frozenset(validator.used), frozenset((f["code"], f["path"]) for f in validator.report.findings if f["category"] == "invalid_logic")
    return read


def validate(ruleset: dict, legal: dict | None = None, parent_of: ParentOf | None = None,
             rejected: list[dict] | None = None, scope: list[str] | None = None, exclude: list[str] | None = None) -> Report:
    """Validate a 3.0 rule set (with the Legal JSON for the source checks and coverage). `rejected`: the candidates the
    schema rejected (default: the rule set's `_generation.rulesRejected`). `scope`: the subtrees the extraction covered,
    without the subtrees `exclude` (a part of a divided provision)."""
    from odos.rule_json.model import parent_map
    return Validator(ruleset, legal, parent_of or (parent_map(legal) if legal else None), rejected, scope, exclude).run()
