"""What a Rule JSON 3.0 rule set needs from a digital twin (engine-independent).

The demand is computed from the rule set alone, never from an engine's translation of it:
* every fact that a requirement, derogation or scope reads (`when`, `unless`, `require`, `exceptions`, `for` and
  aggregate `over` paths), with relation paths (`circuit.cable.cross_section`) and item variables (`$c.rated_current`
  inside `all over installation.circuits as $c`) resolved to the declared facts they traverse;
* a derived fact (a `definition` that `defines` it with `means`) is not read from the twin: the facts of its definition
  are needed instead, recursively (a definition cycle stops the expansion);
* for each needed fact: its declaration (type, unit, enum values, related entity), the rules that read it and where
  (condition, requirement, exception, scope, definition), the constants it is compared with, and the rule texts, which
  give a matcher the context of the fact;
* evidence records and actions are listed as needs of their own (they are not proposed automatically).

Paths that do not resolve against the declarations are reported, not guessed."""

from __future__ import annotations

from dataclasses import dataclass, field
from decimal import Decimal

from odos.rule_json.model import computed_facts, implied_links, lineage

COMPARISONS = {"==", "!=", "<", "<=", ">", ">=", "between", "in", "not_in"}
ROLE_OF_KEY = {"when": "condition", "unless": "condition", "require": "requirement", "exceptions": "exception",
               "means": "definition"}
MAX_TEXTS = 3


@dataclass
class FactNeed:
    name: str
    entity: str
    label: str
    type: str
    unit: str | None = None
    symbol: str | None = None
    values: list = field(default_factory=list)
    items: str | None = None  # entity of a relation's object or a collection's items
    rules: set[str] = field(default_factory=set)
    roles: set[str] = field(default_factory=set)
    constants: list[tuple[str, str | None]] = field(default_factory=list)  # (value as text, unit)
    texts: list[str] = field(default_factory=list)  # texts of rules that read the fact (context, at most MAX_TEXTS)

    def as_json(self) -> dict:
        out: dict[str, object] = {"entity": self.entity, "label": self.label, "type": self.type,
                                  "rules": sorted(self.rules), "roles": sorted(self.roles)}
        for key, value in (("unit", self.unit), ("symbol", self.symbol), ("items", self.items)):
            if value:
                out[key] = value
        if self.values:
            out["values"] = list(self.values)
        if self.constants:
            out["constants"] = [{"value": v, **({"unit": u} if u else {})} for v, u in self.constants[:6]]
        return out


@dataclass
class EntityNeed:
    name: str
    label: str
    parents: list[str] = field(default_factory=list)  # supertypes, nearest first
    subtypes: list[str] = field(default_factory=list)
    facts: set[str] = field(default_factory=set)  # needed facts declared on this entity
    subject_of: set[str] = field(default_factory=set)  # rules whose subject it is

    def as_json(self) -> dict:
        return {"label": self.label, "parents": self.parents, "subtypes": self.subtypes, "facts": sorted(self.facts),
                "subjectOf": sorted(self.subject_of)}


@dataclass
class Demand:
    entities: dict[str, EntityNeed]
    facts: dict[str, FactNeed]
    derived: dict[str, str]  # derived fact -> its definition rule (expanded, not read from the twin)
    evidence: dict[str, dict] = field(default_factory=dict)  # "rule/id" -> {rule, id, what}
    actions: dict[str, dict] = field(default_factory=dict)
    unresolved: list[dict] = field(default_factory=list)  # {rule, path, reason}
    rules: list[str] = field(default_factory=list)

    def as_json(self) -> dict:
        return {"rules": self.rules, "entities": {k: v.as_json() for k, v in sorted(self.entities.items())},
                "facts": {k: v.as_json() for k, v in sorted(self.facts.items())}, "derived": dict(sorted(self.derived.items())),
                "evidence": self.evidence, "actions": self.actions, "unresolved": self.unresolved}


def _literal(node: object) -> tuple[str, str | None] | None:
    if isinstance(node, bool) or node is None:
        return None
    if isinstance(node, (int, float, Decimal)):
        return str(node), None
    if isinstance(node, dict) and isinstance(node.get("value"), (int, float, Decimal)) and not isinstance(node.get("value"), bool):
        return str(node["value"]), node.get("unit")
    return None


class _Walker:
    def __init__(self, ruleset: dict):
        self.rs = ruleset
        self.entities: dict = ruleset.get("entities") or {}
        self.decls: dict = ruleset.get("facts") or {}
        self.defs = computed_facts(ruleset)  # a measured value (unresolved definition) is demanded like a declared fact
        self.def_rules = {r.get("id"): r for r in ruleset.get("rules") or [] if isinstance(r, dict)}
        self.facts: dict[str, FactNeed] = {}
        self.derived: dict[str, str] = {}
        self.evidence: dict[str, dict] = {}
        self.actions: dict[str, dict] = {}
        self.unresolved: list[dict] = []
        self.expanding: set[str] = set()

    # ── resolution ────────────────────────────────────────────────────────────────────────────────────────────────
    def declared(self, entity: str, prop: str) -> str | None:
        for e in lineage(self.entities, entity):
            if f"{e}.{prop}" in self.decls:
                return f"{e}.{prop}"
        return None

    def resolve(self, name: str, scope: dict[str, str]) -> tuple[list[str], str | None]:
        """The declared facts a path traverses, and the reason it does not resolve (None if it does)."""
        if not name.startswith("$") and name in self.decls:
            return [name], None
        parts = name.split(".")
        entity = scope.get(parts[0]) if parts[0].startswith("$") else parts[0]
        if entity is None:
            return [], f"unbound variable {parts[0]}"
        if entity not in self.entities:
            return [], f"{entity!r} is not a declared entity"
        out: list[str] = []
        for i, prop in enumerate(parts[1:]):
            decl = self.declared(entity, prop)
            if decl is None:
                return out, f"{entity!r} has no declared fact {prop!r}"
            out.append(decl)
            if i < len(parts) - 2:
                info = self.decls[decl]
                if info.get("type") not in ("relation", "collection") or not info.get("items"):
                    return out, f"{decl} is not a relation, so {'.'.join(parts[i + 2:])} cannot be read through it"
                entity = info["items"]
        return out, None

    # ── recording ─────────────────────────────────────────────────────────────────────────────────────────────────
    def need(self, name: str, rule: dict, role: str) -> None:
        if name in self.defs:
            self.derived[name] = self.defs[name]
            if name not in self.expanding:
                self.expanding.add(name)
                definition = self.def_rules.get(self.defs[name]) or {}
                for key in ("when", "means"):
                    if key in definition:
                        self.visit(definition[key], {}, rule, "definition")
                self.expanding.discard(name)
            return
        decl = self.decls.get(name) or {}
        fn = self.facts.get(name)
        if fn is None:
            fn = self.facts[name] = FactNeed(
                name=name, entity=name.split(".")[0], label=str(decl.get("label") or name), type=str(decl.get("type") or "unknown"),
                unit=decl.get("unit"), symbol=decl.get("symbol"), values=list(decl.get("values") or []), items=decl.get("items"))
        rid = str(rule.get("id"))
        fn.rules.add(rid)
        fn.roles.add(role)
        text = rule.get("text")
        if isinstance(text, str) and text not in fn.texts and len(fn.texts) < MAX_TEXTS:
            fn.texts.append(text)

    def path(self, name: str, scope: dict, rule: dict, role: str) -> list[str]:
        facts, problem = self.resolve(name, scope)
        for f in facts:
            self.need(f, rule, role)
        if problem:
            self.unresolved.append({"rule": rule.get("id"), "path": name, "reason": problem})
        return facts

    # ── walking ───────────────────────────────────────────────────────────────────────────────────────────────────
    def visit(self, node: object, scope: dict[str, str], rule: dict, role: str) -> None:
        if isinstance(node, list):
            for item in node:
                self.visit(item, scope, rule, role)
            return
        if not isinstance(node, dict):
            return
        inner = scope
        if isinstance(node.get("over"), str):
            facts = self.path(node["over"], scope, rule, role)
            last = self.decls.get(facts[-1]) if facts else None
            if isinstance(node.get("as"), str) and last and last.get("items"):
                inner = {**scope, node["as"]: last["items"]}
        if isinstance(node.get("fact"), str):
            self.path(node["fact"], scope, rule, role)
        if isinstance(node.get("for"), str) and "rule" in node:
            self.path(node["for"], scope, rule, role)
        if isinstance(node.get("evidence"), str) and isinstance(node.get("id"), str):
            self.evidence.setdefault(f"{rule.get('id')}/{node['id']}", {"rule": rule.get("id"), "id": node["id"], "what": node["evidence"]})
        if isinstance(node.get("action"), str) and isinstance(node.get("id"), str):
            self.actions.setdefault(f"{rule.get('id')}/{node['id']}", {"rule": rule.get("id"), "id": node["id"], "what": node["action"]})
        if node.get("op") in COMPARISONS and isinstance(node.get("args"), list):
            literals = [lit for a in node["args"] for lit in ([_literal(a)] if not isinstance(a, list) else [_literal(x) for x in a]) if lit]
            for a in node["args"]:
                if isinstance(a, dict) and isinstance(a.get("fact"), str):
                    facts, problem = self.resolve(a["fact"], scope)
                    if facts and not problem:
                        self.need(facts[-1], rule, role)  # the first comparison of a fact comes before its own node is visited
                    if facts and not problem and facts[-1] in self.facts:
                        target = self.facts[facts[-1]]
                        target.constants.extend(lit for lit in literals if lit not in target.constants)
        for key, value in node.items():
            if key in ("over", "as", "fact", "for"):
                continue
            self.visit(value, inner if key in ("args", "where") else scope, rule, ROLE_OF_KEY.get(key, role))


def analyse(ruleset: dict, rule_ids: list[str] | None = None) -> Demand:
    """The demand of the rule set's requirements and derogations (or of `rule_ids` among them)."""
    w = _Walker(ruleset)
    wanted = set(rule_ids) if rule_ids else None
    considered: list[str] = []
    for rule in ruleset.get("rules") or []:
        if not isinstance(rule, dict) or rule.get("type") == "definition":
            continue
        if wanted is not None and rule.get("id") not in wanted:
            continue
        considered.append(str(rule.get("id")))
        for key in ("when", "unless", "require", "exceptions"):
            if key in rule:
                w.visit(rule[key], {}, rule, ROLE_OF_KEY[key])
        for link in sorted(implied_links(ruleset, rule)):  # read without being named: a scope's relation, a whole's collection
            if link in w.decls:
                w.need(link, rule, "condition")
    for scope in ruleset.get("scopes") or []:
        if isinstance(scope, dict):
            for key in ("when", "unless", "for"):
                if isinstance(scope.get(key), (dict, list)):
                    w.visit(scope[key], {}, scope, "scope")
                elif key == "for" and isinstance(scope.get(key), str):
                    w.path(scope[key], {}, scope, "scope")

    entities: dict[str, EntityNeed] = {}

    def entity(name: str) -> EntityNeed | None:
        if name not in w.entities:
            return None
        if name not in entities:
            decl = w.entities[name] or {}
            entities[name] = EntityNeed(name, str(decl.get("label") or name), lineage(w.entities, name)[1:],
                                        sorted(e for e in w.entities if e != name and name in lineage(w.entities, e)))
        return entities[name]

    for fn in w.facts.values():
        e = entity(fn.entity)
        if e:
            e.facts.add(fn.name)
        if fn.items:
            entity(fn.items)
    for rule in ruleset.get("rules") or []:
        if isinstance(rule, dict) and str(rule.get("id")) in considered and isinstance(rule.get("subject"), str):
            e = entity(rule["subject"])
            if e:
                e.subject_of.add(str(rule["id"]))
    return Demand(entities, w.facts, w.derived, w.evidence, w.actions, w.unresolved, considered)
