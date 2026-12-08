"""Dependency-aware review of Rule JSON 3.0: what a decision on a rule is bound to, and the self-contained export.

A 3.0 rule shares facts, entities, scopes, definitions and other rules with the rest of its rule set, so a decision on
its own record is not enough: an approval must lapse when anything its meaning depends on changes, and only then.

- `closure` collects that dependency set transitively: the rule itself, the shared facts it reads (including
  `$item.property` and relation paths), their entities and supertypes, the scopes that govern it, the definitions of
  the derived facts it uses, the rules it refers to, the derogations that change it (or, for a derogation, the rule it
  changes) and how each derogation's target resolves.
- `dependency_sha256` hashes the canonical JSON of that closure. Dependent rules contribute without `review`, `text` and
  `title`: their wording is the reviewer's business when they are reviewed, not a change of this rule's meaning.
- `export` builds the accepted rules into a rule set that carries every fact, entity and scope they use and refers
  only to rules it contains; it refuses (with reasons) instead of exporting something incomplete.

The closure is deliberately conservative: it may invalidate an approval whose rule did not change in meaning (for
example a second derogation of the same requirement), never the reverse. Nothing here reads or writes the database."""

from __future__ import annotations

import copy
import hashlib
import json
from dataclasses import dataclass, field

from odos.rule_json import model
from odos.rule_json.model import ParentOf, default_parent

HASH_VERSION = 1
DEPENDENT_IGNORED = ("review", "text", "title")


def canonical(value) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def sha256(value) -> str:
    return hashlib.sha256(canonical(value).encode("utf-8")).hexdigest()


SCOPE_PREFIX = "scope:"  # the review key of a scope: scopes are reviewed with the rules, in the same event history


def scope_key(scope_id: str) -> str:
    return SCOPE_PREFIX + scope_id


def effective_ruleset(ruleset: dict, edits: dict[str, dict]) -> dict:
    """The rule set with each human-edited rule and scope in place of its original (the originals are not changed).
    `edits` is keyed by rule ID, and by `scope:<id>` for a scope. A fact or entity that an edit reads and only a
    correction suggestion declares (`_generation.correctionSuggestions`) is declared with it: the reviewer took it over."""
    out = dict(ruleset)
    out["rules"] = [edits.get(rule.get("id")) or rule if isinstance(rule, dict) else rule for rule in ruleset.get("rules", [])]
    if isinstance(ruleset.get("scopes"), list):
        out["scopes"] = [edits.get(scope_key(s.get("id"))) or s if isinstance(s, dict) and isinstance(s.get("id"), str) else s
                         for s in ruleset["scopes"]]
    if edits:
        _declare_suggested(out, ruleset, [e for e in edits.values() if isinstance(e, dict)])
    return out


def suggestions(ruleset: dict) -> list[dict]:
    """The semantic corrections the extraction kept for the reviewer (none of them is in force)."""
    generation = ruleset.get("_generation") if isinstance(ruleset.get("_generation"), dict) else {}
    return [s for s in generation.get("correctionSuggestions") or [] if isinstance(s, dict) and isinstance(s.get("record"), dict)]


def _declare_suggested(out: dict, ruleset: dict, edited: list[dict]) -> None:
    offered_facts: dict = {}
    offered_entities: dict = {}
    for suggestion in suggestions(ruleset):
        declarations = suggestion.get("declarations") if isinstance(suggestion.get("declarations"), dict) else {}
        offered_facts.update({k: v for k, v in (declarations.get("facts") or {}).items() if isinstance(v, dict)})
        offered_entities.update({k: v for k, v in (declarations.get("entities") or {}).items() if isinstance(v, dict)})
    facts, entities = dict(ruleset.get("facts") or {}), dict(ruleset.get("entities") or {})
    if not offered_facts and not offered_entities:
        return
    probe = {**out, "facts": {**offered_facts, **facts}, "entities": {**offered_entities, **entities}}
    wanted_facts = {n for record in edited for n in read_facts({k: v for k, v in record.items() if k not in DEPENDENT_IGNORED}, probe)}
    wanted_entities = {record.get("subject") for record in edited if isinstance(record.get("subject"), str)}
    for name in wanted_facts:
        if name not in facts and name in offered_facts:
            facts[name] = copy.deepcopy(offered_facts[name])
        wanted_entities.add(name.split(".", 1)[0])
        if isinstance((facts.get(name) or {}).get("items"), str):
            wanted_entities.add(facts[name]["items"])
    while wanted_entities:
        name = wanted_entities.pop()
        if name not in entities and name in offered_entities:
            entities[name] = copy.deepcopy(offered_entities[name])
            parent = entities[name].get("is")
            wanted_entities |= set(parent if isinstance(parent, list) else [parent] if isinstance(parent, str) else [])
    out["facts"], out["entities"] = facts, entities


def scopes_by_id(ruleset: dict) -> dict[str, dict]:
    return {s["id"]: s for s in ruleset.get("scopes", []) or [] if isinstance(s, dict) and isinstance(s.get("id"), str)}


def governed_rules(ruleset: dict, scope_id: str, parent_of: ParentOf = default_parent) -> list[str]:
    """The rules a scope governs (whose applicability it decides), in file order."""
    return [r["id"] for r in ruleset.get("rules", []) if isinstance(r, dict) and isinstance(r.get("id"), str)
            and any(s.get("id") == scope_id for s in model.governing_scopes(ruleset, r, parent_of))]


def unresolved_exclusions(scope: dict) -> list[int]:
    """The 1-based numbers of the scope's `unless` entries that hold unresolved wording (no fact a check could read)."""
    return [j + 1 for j, u in enumerate(scope.get("unless", []) or [])
            if any("unresolved" in n for n, _ in model.walk({"u": u}))]


def scope_dependency_sha256(ruleset: dict, scope_id: str) -> str:
    """The hash a decision on a scope is bound to: the scope (without `text`) and the declarations of the facts and
    entities it reads."""
    scope = scopes_by_id(ruleset).get(scope_id) or {}
    facts = ruleset.get("facts", {}) or {}
    entities = ruleset.get("entities", {}) or {}
    read = read_facts({k: v for k, v in scope.items() if k != "text"}, ruleset)
    owners = {n.split(".", 1)[0] for n in read} | ({scope["subject"]} if isinstance(scope.get("subject"), str) else set())
    lineage = set().union(set(), *(set(model.lineage(entities, e)) for e in owners))
    return sha256({"version": HASH_VERSION, "scope": {k: v for k, v in scope.items() if k != "text"},
                   "facts": {n: facts.get(n) for n in sorted(read)}, "entities": {e: entities.get(e) for e in sorted(lineage)}})


# ── facts an expression reads ─────────────────────────────────────────────────────────────────────────────────────────
def _variables(node, facts: dict) -> dict[str, str]:
    """`$name` -> entity of the items it ranges over, from every `{over, as}` in the node."""
    out = {}
    for item, _ in model.walk(node):
        if isinstance(item.get("over"), str) and isinstance(item.get("as"), str):
            decl = facts.get(item["over"].lstrip("$")) or {}
            if isinstance(decl.get("items"), str):
                out["$" + item["as"].lstrip("$")] = decl["items"]
    return out


def _path(name: str, base: str | None, facts: dict) -> set[str] | None:
    """Declared facts along `entity.relation.property` (base given for `$var.…`); None when the path cannot be followed."""
    parts = name.split(".")
    entity, rest = (base, parts[1:]) if base else (parts[0], parts[1:])
    out = set()
    while rest:
        fact = f"{entity}.{rest[0]}"
        if fact in facts:
            out.add(fact)
        elif len(rest) > 1 and f"{entity}.{'.'.join(rest)}" in facts:  # a multi-dot name declared as one fact
            out.add(f"{entity}.{'.'.join(rest)}")
            return out
        else:
            return None
        if len(rest) == 1:
            return out
        entity = (facts[fact] or {}).get("items")
        if not isinstance(entity, str):
            return None
        rest = rest[1:]
    return out


def read_facts(node, ruleset: dict) -> set[str]:
    """Every declared fact an expression may read. An unresolvable `$var.property` falls back to every declared
    `*.property` (more facts, never fewer); a name that is not declared at all is kept as it is, so that declaring it
    later changes the hash."""
    facts = ruleset.get("facts", {}) or {}
    variables = _variables(node, facts)
    out = set()
    for item, _ in model.walk(node):
        for key in ("fact", "over", "for"):
            name = item.get(key)
            if not isinstance(name, str):
                continue
            if name in facts:
                out.add(name)
                continue
            head = name.split(".", 1)[0]
            resolved = _path(name, variables.get(head) if head.startswith("$") else None, facts) if "." in name else None
            if resolved is not None:
                out |= resolved
            elif head.startswith("$") and "." in name:
                prop = name.rsplit(".", 1)[1]
                out |= {f for f in facts if f.endswith("." + prop)} or {name}
            elif not name.startswith("$"):
                out.add(name)
    return out


# ── closure and hash ──────────────────────────────────────────────────────────────────────────────────────────────────
@dataclass
class Closure:
    rule: str
    rules: set[str] = field(default_factory=set)  # other rules the meaning depends on (definitions, references, derogations)
    missing: set[str] = field(default_factory=set)  # rule IDs depended on that the set does not contain
    facts: set[str] = field(default_factory=set)
    entities: set[str] = field(default_factory=set)
    scopes: set[str] = field(default_factory=set)
    resolutions: list[tuple] = field(default_factory=list)


@dataclass
class Context:
    """What every closure of one rule set shares (computed once)."""
    ruleset: dict
    parent_of: ParentOf = default_parent
    targets: model.Targets = None
    by_id: dict = None
    defined: dict = None

    def __post_init__(self):
        self.targets = self.targets or model.resolve_targets(self.ruleset, self.parent_of)
        self.by_id = model.rules_by_id(self.ruleset)
        self.defined = model.derived_facts(self.ruleset)


def closure(ruleset: dict, rule_id: str, parent_of: ParentOf = default_parent, context: Context | None = None) -> Closure:
    ctx = context or Context(ruleset, parent_of)
    entities = ruleset.get("entities", {}) or {}
    facts = ruleset.get("facts", {}) or {}
    out = Closure(rule_id)
    queue, seen = [rule_id], set()
    while queue:
        current = queue.pop()
        if current in seen:
            continue
        seen.add(current)
        rule = ctx.by_id.get(current)
        if rule is None:
            out.missing.add(current)
            continue
        if current != rule_id:
            out.rules.add(current)
        deps = model.dependencies(ruleset, rule, ctx.targets, ctx.parent_of)
        scopes = model.governing_scopes(ruleset, rule, ctx.parent_of)
        body = {k: v for k, v in rule.items() if k not in ("review", "text", "title", "src", "references")}
        read = deps.facts | read_facts(body, ruleset) | set().union(set(), *(read_facts(s, ruleset) for s in scopes))
        out.facts |= read
        out.scopes |= deps.scopes
        out.entities |= deps.entities
        for name in read | _reaching(rule.get("subject"), read, entities, facts):
            out.facts.add(name)
            out.entities |= set(model.lineage(entities, name.split(".", 1)[0]))
            items = (facts.get(name) or {}).get("items")
            if isinstance(items, str):
                out.entities |= set(model.lineage(entities, items))
            if name in ctx.defined:
                queue.append(ctx.defined[name])
        queue.extend(sorted(deps.rules | deps.definitions | deps.derogations))
        for resolution in ctx.targets.incoming(current) + (ctx.targets.of(current) if rule.get("type") == "derogation" else []):
            out.resolutions.append((resolution.derogation, resolution.status, resolution.rule, resolution.node))
    out.resolutions = sorted(set(out.resolutions), key=lambda r: tuple(str(x) for x in r))
    return out


def _reaching(subject, read: set[str], entities: dict, facts: dict) -> set[str]:
    """The relations and collections of the subject through which it may read a fact of another kind of object directly
    (as the validator accepts it): without them the rule would not be valid where it is exported or hashed."""
    if not isinstance(subject, str):
        return set()
    owners = {n.split(".", 1)[0] for n in read} - {o for o in {n.split(".", 1)[0] for n in read} if model.related(entities, subject, o)}
    return {fname for fname, decl in facts.items() if isinstance(decl, dict) and decl.get("type") in ("relation", "collection")
            and model.related(entities, subject, fname.split(".", 1)[0]) and any(model.is_a(entities, decl.get("items"), o) for o in owners)}


def dependency_payload(ruleset: dict, rule_id: str, parent_of: ParentOf = default_parent, context: Context | None = None) -> dict:
    ctx = context or Context(ruleset, parent_of)
    c = closure(ruleset, rule_id, parent_of, ctx)
    rule = ctx.by_id.get(rule_id) or {}
    entities, facts = ruleset.get("entities", {}) or {}, ruleset.get("facts", {}) or {}
    scopes = {s.get("id"): s for s in ruleset.get("scopes", []) or [] if isinstance(s, dict)}
    return {
        "v": HASH_VERSION,
        "rule": {k: v for k, v in rule.items() if k != "review"},
        "rules": {rid: {k: v for k, v in ctx.by_id[rid].items() if k not in DEPENDENT_IGNORED} for rid in sorted(c.rules)},
        "missing": sorted(c.missing),
        "facts": {name: facts.get(name) for name in sorted(c.facts)},
        "entities": {name: entities.get(name) for name in sorted(c.entities)},
        "scopes": {sid: scopes.get(sid) for sid in sorted(c.scopes, key=str)},
        "targets": [list(r) for r in c.resolutions],
    }


def dependency_sha256(ruleset: dict, rule_id: str, parent_of: ParentOf = default_parent, context: Context | None = None) -> str:
    return sha256(dependency_payload(ruleset, rule_id, parent_of, context))


def dependency_hashes(ruleset: dict, parent_of: ParentOf = default_parent) -> dict[str, str]:
    ctx = Context(ruleset, parent_of)
    return {rid: dependency_sha256(ruleset, rid, parent_of, ctx) for rid in ctx.by_id}


# ── the self-contained export ─────────────────────────────────────────────────────────────────────────────────────────
class Incomplete(Exception):
    """The accepted rules cannot be exported on their own; `problems` says which rule needs what."""

    def __init__(self, problems: list[dict]):
        self.problems = problems
        super().__init__(f"{len(problems)} accepted rule(s) cannot be exported self-contained")


def _scope_elsewhere(finding: dict, ruleset: dict, exported: list[dict], parent_of: ParentOf) -> bool:
    """A `scope_missing` finding of the export about an applicability provision whose scope (in the full rule set) governs
    a part of the document that holds no exported rule (e.g. "Chapter III applies to …" while only rules of Chapter I are
    exported): that scope cannot change where an exported rule applies, so leaving it out does not make the export
    incomplete. A provision no scope cites, or one whose scope governs the whole document or a part with an exported rule,
    still refuses the export."""
    citing = _citing(finding, ruleset, parent_of)
    if not citing:
        return False
    primary = {src.element for r in exported for src in model.sources(r.get("src")) if src.role == "primary"}
    return all("document" not in model.scope_parts(sc) and not model.scope_reaches(sc, primary, parent_of) for sc in citing)


def _citing(finding: dict, ruleset: dict, parent_of: ParentOf) -> list[dict]:
    """The scopes of the full rule set that cite the applicability provision a `scope_missing` finding of the export names."""
    element = finding.get("element")
    if finding.get("code") != "scope_missing" or not isinstance(element, str):
        return []
    return [sc for sc in ruleset.get("scopes", []) or [] if isinstance(sc, dict)
            and any(model.within(src.element, element, parent_of) or model.within(element, src.element, parent_of)
                    for src in model.sources(sc.get("src")))]


def _refusal(finding: dict, ruleset: dict, parent_of: ParentOf) -> str:
    """Why the export is refused. A provision whose scopes exist but govern none of the accepted rules is not "missing":
    the reviewer is told which scopes those are and that they do not reach the rules, not to write a scope again."""
    citing = _citing(finding, ruleset, parent_of)
    if not citing:
        return f"{finding['code']}: {finding['message']}"
    ids = ", ".join(str(sc.get("id")) for sc in citing)
    subjects = ", ".join(sorted({sc["subject"] for sc in citing if isinstance(sc.get("subject"), str)})) or "no stated subject"
    return (f"scope_unreached: {finding['element']} states where the document applies and scope(s) {ids} cite it, but none of them "
            f"governs an accepted rule: a scope governs the rules of its part that are about what it restricts ({subjects}) or "
            "linked to it by a declared relation. The export would let the accepted rules apply to objects the text excludes. "
            "Make a scope reach them (declare the relation between the objects, or correct what the scope restricts or "
            "governs) and accept it.")


def export(ruleset: dict, accepted: dict[str, dict], rejected: set[str] = frozenset(),
           parent_of: ParentOf = default_parent, legal: dict | None = None) -> dict:
    """The accepted records (`accepted`: rule ID -> the record to export) as a self-contained 3.0 rule set.

    `ruleset` is the effective set the decisions were made on. Every rule an accepted rule depends on must itself be
    accepted; the one exception is an incoming derogation a reviewer rejected, which is left out deliberately. A
    derogation whose target is ambiguous or unresolved is not exported. References to rules outside the export keep
    their citation and lose the `rule` link. Raises `Incomplete` when anything would dangle."""
    from odos.rule_json.validate import validate

    ctx = Context(ruleset, parent_of)
    problems, keep_facts, keep_entities, keep_scopes = [], set(), set(), set()
    for rid in accepted:
        c = closure(ruleset, rid, parent_of, ctx)
        incoming = {r.derogation for r in ctx.targets.incoming(rid)}
        needed = sorted(d for d in c.rules if d not in accepted and not (d in rejected and d in incoming))
        if needed or c.missing:
            problems.append({"id": rid, "issues": [f"depends on rule {d}, which is not accepted" for d in needed]
                                                  + [f"depends on rule {d}, which does not exist" for d in sorted(c.missing)]})
        rule = ctx.by_id.get(rid) or {}
        if rule.get("type") == "derogation":
            bad = [r for r in ctx.targets.of(rid) if r.status in ("ambiguous", "unresolved")]
            if bad:
                problems.append({"id": rid, "issues": [f"its target is {r.status}: {r.reason}" for r in bad]})
        keep_facts |= c.facts
        keep_entities |= c.entities
        keep_scopes |= c.scopes
        keep_scopes |= {s for s in rule.get("scopes", []) or [] if isinstance(s, str)}
    if problems:
        raise Incomplete(problems)

    order = [r.get("id") for r in ruleset.get("rules", []) if isinstance(r, dict) and r.get("id") in accepted]
    rules, dropped = [], []
    for rid in order:
        record = copy.deepcopy(accepted[rid])
        for ref in record.get("references", []) or []:
            if isinstance(ref, dict) and isinstance(ref.get("rule"), str) and ref["rule"] not in accepted:
                dropped.append({"id": rid, "rule": ref.pop("rule")})
        rules.append(record)
    entities = ruleset.get("entities", {}) or {}
    facts = ruleset.get("facts", {}) or {}
    for name in list(keep_entities):
        keep_entities |= set(model.lineage(entities, name))
    out = {"schemaVersion": "3.0", "document": copy.deepcopy(ruleset.get("document", {})),
           "entities": {k: copy.deepcopy(v) for k, v in entities.items() if k in keep_entities},
           "facts": {k: copy.deepcopy(v) for k, v in facts.items() if k in keep_facts},
           "scopes": [copy.deepcopy(s) for s in ruleset.get("scopes", []) or [] if isinstance(s, dict) and s.get("id") in keep_scopes],
           "rules": rules}
    if not out["scopes"]:
        out.pop("scopes")
    # The final guard: the export alone must not need anything it does not carry.
    # Checked against the provisions the extraction covered: an applicability provision among them that no exported
    # scope cites (`scope_missing`) refuses the export, so the rules cannot apply to objects the document excludes.
    generation = ruleset.get("_generation") if isinstance(ruleset.get("_generation"), dict) else {}
    selection = (generation.get("coverage") or {}).get("scope") if isinstance(generation.get("coverage"), dict) else None
    checked = validate(out, legal, parent_of, scope=selection if isinstance(selection, list) and selection else None).findings
    findings = [f for f in checked if f["category"] == "invalid_logic" and not _scope_elsewhere(f, ruleset, out["rules"], parent_of)]
    if findings:
        raise Incomplete([{"id": f["rule"] or "(rule set)", "issues": [_refusal(f, ruleset, parent_of)]} for f in findings])
    # rules of a selection that left out the provision saying where the document applies carry no scope: the export
    # says so, so that nobody takes "no scope" for "applies everywhere"
    unselected = sorted({f["element"] for f in checked if f["code"] == "applicability_not_selected" and f.get("element")})
    # exported requirements in the part of a restricting scope that cannot reach them (another kind of object, no declared
    # relation) carry no restriction: the export names them, so that "no scope" is not read as "applies to every object"
    exported = {**ruleset, "rules": out["rules"]}
    unreached = {sc["id"]: ids for sc in ruleset.get("scopes", []) or []
                 if isinstance(sc, dict) and isinstance(sc.get("id"), str) and model.scope_restricts(sc)
                 and (ids := [r["id"] for r in model.unlinked_requirements(exported, sc, parent_of)])}
    return {"ruleset": out, "droppedReferences": dropped, "applicabilityNotSelected": unselected, "scopeUnreached": unreached,
            "dependencySha256": {rid: dependency_sha256(ruleset, rid, parent_of, ctx) for rid in order}}
