"""Structure of a Rule JSON 3.0 rule set: provenance, entity types, which scopes govern a rule, which requirement a
derogation changes, and what a rule depends on. Deterministic and independent of rule order, so that the validator, the
review hashes and the merge of chunk results agree. Nothing here evaluates a rule."""

from __future__ import annotations

from collections.abc import Callable, Iterator
from dataclasses import dataclass, field

LEAVES = ("evidence", "action", "judgement", "unresolved")
WORDING = frozenset({"src", "reading", "text", "title", "review"})  # what documents a record without being what it states
# a comparison read from its other side (`5 < a` is `a > 5`), and the one that holds when it does not (`not (a < b)` is `a >= b`)
TURNED = {"<": ">", "<=": ">=", ">": "<", ">=": "<=", "==": "==", "!=": "!="}
OPPOSITE = {"<": ">=", "<=": ">", ">": "<=", ">=": "<", "==": "!=", "!=": "=="}
ParentOf = Callable[[str], str | None]


# ── walking and provenance ────────────────────────────────────────────────────────────────────────────────────────────

def walk(node, path: tuple = ()) -> Iterator[tuple[dict, tuple]]:
    """Every object in an expression or rule with its JSON path; lookup tables are data, not nodes."""
    if isinstance(node, dict):
        yield node, path
        for key, value in node.items():
            if key != "table":
                yield from walk(value, (*path, key))
    elif isinstance(node, list):
        for i, value in enumerate(node):
            yield from walk(value, (*path, i))


def pointer(path: tuple) -> str:
    return "/" + "/".join(str(p) for p in path) if path else ""


def as_dict(value) -> dict:
    """`value` when it is an object, else an empty one: stored files and model answers need not be valid."""
    return value if isinstance(value, dict) else {}


def as_list(value) -> list:
    """`value` when it is a list, else an empty one."""
    return value if isinstance(value, list) else []


def stated(record: dict) -> dict:
    """A rule or scope without its `WORDING`: what it states."""
    return {k: v for k, v in record.items() if k not in WORDING}


@dataclass(frozen=True)
class Source:
    element: str
    sentence: str | None = None
    role: str = "primary"


def sources(src) -> list[Source]:
    """`src` of any node (a string, an object or a list of them) as `Source`s."""
    items = src if isinstance(src, list) else [src] if src is not None else []
    out = []
    for item in items:
        if isinstance(item, str) and item:
            out.append(Source(item))
        elif isinstance(item, dict) and isinstance(item.get("element"), str):
            # a sentence that names its own element is the element (a clause the document does not split into sentences)
            sentence = item.get("sentence") if item.get("sentence") != item["element"] else None
            out.append(Source(item["element"], sentence, item.get("role", "primary")))
    return out


def all_sources(rule: dict) -> list[tuple[Source, str]]:
    """Every source cited anywhere in a rule (its own `src`, nodes, exceptions), with the JSON pointer of the citing node."""
    return [(s, pointer(path)) for node, path in walk(rule) if "src" in node for s in sources(node["src"])]


def primary_elements(rule: dict) -> list[str]:
    """Elements whose wording the rule itself states (role primary in its own `src`)."""
    return list(dict.fromkeys(s.element for s in sources(rule.get("src")) if s.role == "primary"))


def default_parent(element: str) -> str | None:
    """Parent by the path form of Legal JSON IDs (doc/c-5/c-5_1/c-5_1_1); a structure map is more exact."""
    return element.rsplit("/", 1)[0] if "/" in element else None


def parent_map(legal: dict | None) -> ParentOf:
    """The parent function of a Legal JSON structure, or the ID path form without one."""
    if not legal:
        return default_parent
    parents: dict[str, str | None] = {}

    def visit(nodes, parent):
        for node in nodes or []:
            if isinstance(node, dict) and isinstance(node.get("id"), str):
                parents[node["id"]] = parent
                visit(node.get("children"), node["id"])

    visit(legal.get("structure"), None)
    return lambda element: parents[element] if element in parents else default_parent(element)


def opening(node: dict) -> list[dict]:
    """The children at the start of a Legal JSON element that govern all of it:

    * of an element divided into headed sections (an EU annex: "VORBEMERKUNGEN" or "ALLGEMEINE GRUNDSÄTZE", numbered
      points such as "Die Pflichten … gelten nur, wenn … die entsprechende Gefahr besteht", then sections 1, 2, …):
      everything before its first section;
    * otherwise the unnumbered texts without children before its first numbered or structured child or table (none when
      all its children are such texts: then there is no list)."""
    children = [c for c in node.get("children") or [] if isinstance(c, dict)]
    headed = any(c.get("type") == "heading" for c in children)
    first = next((k for k, c in enumerate(children) if (c.get("type") == "heading" if headed else
                                                        c.get("children") or c.get("number") or c.get("rows") or not c.get("text"))), 0)
    return children[:first]


def within(element: str, ancestor: str, parent_of: ParentOf = default_parent) -> bool:
    seen = set()
    current: str | None = element
    while current is not None and current not in seen:
        if current == ancestor:
            return True
        seen.add(current)
        current = parent_of(current)
    return False


# ── entity types ──────────────────────────────────────────────────────────────────────────────────────────────────────

def lineage(entities: dict, entity: str | None) -> list[str]:
    """The entity and its supertypes, nearest first (a cycle ends the chain)."""
    out: list[str] = []
    while isinstance(entity, str) and entity not in out:
        out.append(entity)
        entity = (entities.get(entity) or {}).get("is")
    return out


def is_a(entities: dict, entity: str | None, ancestor: str | None) -> bool:
    return ancestor in lineage(entities, entity)


def related(entities: dict, a: str | None, b: str | None) -> bool:
    """Same entity, or one a subtype of the other. Siblings (stair and ladder under access_component) are not related."""
    return is_a(entities, a, b) or is_a(entities, b, a)


# ── rule set access ───────────────────────────────────────────────────────────────────────────────────────────────────

def fact_of(entities: dict, facts: dict, entity: str | None, prop: str) -> str | None:
    """The declared name of an entity's property: its own fact, or the one it has from a supertype."""
    return next((f"{e}.{prop}" for e in lineage(entities, entity) if f"{e}.{prop}" in facts), None)



def rules_by_id(ruleset: dict) -> dict[str, dict]:
    out: dict[str, dict] = {}
    for rule in ruleset.get("rules", []):
        if isinstance(rule, dict) and isinstance(rule.get("id"), str):
            out.setdefault(rule["id"], rule)
    return out


def node_ids(rule: dict) -> dict[str, tuple]:
    """Stable node `id`s of a rule (expression nodes and exceptions) with their paths."""
    out: dict[str, tuple] = {}
    for node, path in walk({k: rule.get(k) for k in ("when", "require", "exceptions", "means") if k in rule}):
        if isinstance(node.get("id"), str):
            out.setdefault(node["id"], path)
    return out


def facts_used(node) -> set[str]:
    """Declared fact names an expression uses (a `$item.property` is resolved by the validator, not here)."""
    out = set()
    for item, _ in walk(node):
        for key in ("fact", "over", "for"):
            if isinstance(item.get(key), str) and not item[key].startswith("$"):
                out.add(item[key])
    return out


def rules_referenced(node) -> set[str]:
    return {item["rule"] for item, _ in walk(node) if isinstance(item.get("rule"), str) and "is" in item}


def derived_facts(ruleset: dict) -> dict[str, str]:
    """Fact name -> ID of the definition rule that defines it (the first one; duplicates are a validator finding)."""
    out: dict[str, str] = {}
    for rule in ruleset.get("rules", []):
        if isinstance(rule, dict) and rule.get("type") == "definition" and "means" in rule and isinstance(rule.get("defines"), str):
            out.setdefault(rule["defines"], rule.get("id"))
    return out


def computed_facts(ruleset: dict) -> dict[str, str]:
    """The derived facts whose value the rule set computes: `derived_facts` without the declared facts whose definition
    gives no computable meaning (`means` is only `unresolved`). Such a definition states how a quantity is measured
    ("Wandhöhe ist das Maß von der Geländeoberfläche bis ..."), not how to compute it from other facts; its value is a
    measured value like any declared fact, read from the twin where a person confirmed the reading, and unknown where
    no reading is confirmed. The definition itself is unchanged and stays part of the rule set and its review."""
    facts = ruleset.get("facts") or {}
    by_id = {r.get("id"): r for r in ruleset.get("rules", []) if isinstance(r, dict)}
    out: dict[str, str] = {}
    for name, rid in derived_facts(ruleset).items():
        means = (by_id.get(rid) or {}).get("means")
        measured = isinstance(means, dict) and "unresolved" in means and isinstance(facts.get(name), dict)
        if not measured:
            out[name] = rid
    return out


# ── scopes ────────────────────────────────────────────────────────────────────────────────────────────────────────────

def scope_parts(scope: dict) -> list[str]:
    """The parts a scope governs: `governs` is "document", one element ID, or a list of them."""
    governs = scope.get("governs")
    if isinstance(governs, str):
        return [governs] if governs else []
    return [g for g in governs if isinstance(g, str) and g] if isinstance(governs, list) else []


def scope_exceptions(scope: dict) -> list[str]:
    """The parts inside `governs` that the scope does not reach (`except`: "only § 5 and Annex 1.3 apply to …")."""
    return [e for e in scope.get("except") or [] if isinstance(e, str) and e] if isinstance(scope.get("except"), list) else []


def scope_reaches(scope: dict, elements: list[str], parent_of: ParentOf = default_parent) -> bool:
    """True if one of the elements lies in a part the scope governs and in none of the parts it excepts."""
    parts, excepted = scope_parts(scope), scope_exceptions(scope)
    return any(("document" in parts or any(within(e, part, parent_of) for part in parts))
               and not any(within(e, x, parent_of) for x in excepted) for e in elements)


def scope_restricts(scope: dict) -> bool:
    """True if the scope can make a rule inapplicable (a condition, an exclusion or a class), not only name a subject."""
    return "when" in scope or "for" in scope or bool(scope.get("unless"))


def scope_relation(ruleset: dict, rule: dict, scope: dict) -> str | None:
    """The relation fact through which a scope governs a rule about ANOTHER kind of object: a rule about a part, a
    workplace or a device of the scope's subject is linked to it by a declared relation of the rule's subject (or of a
    supertype) whose object is the scope's subject or a kind of it (`bildschirm.arbeitsplatz`, items `arbeitsplatz`).
    The scope is then decided for that related object. None when the subjects are related by type (the scope is decided
    for the object itself) or when no such relation is declared (the scope cannot reach the rule). Several candidate
    relations: the first by name (the validator reports the ambiguity)."""
    links = scope_relations(ruleset, rule, scope)
    return links[0] if links else None


def whole_links(ruleset: dict, part: str | None, owner: str | None) -> list[str]:
    """The collection facts through which an object of `part` belongs to an object of `owner`: collections declared on
    `owner`, a supertype or a kind of it, whose items are `part` or a supertype of it (`notwendiger_flur.rauchabschnitte`
    for a smoke section and its corridor). A rule about the part may read a fact of that whole (`fact_of_whole`);
    with exactly one such collection the whole is the object whose collection holds the part."""
    entities = ruleset.get("entities", {})
    if not part or not owner or related(entities, part, owner):
        return []
    return sorted(name for name, decl in (ruleset.get("facts") or {}).items()
                  if isinstance(decl, dict) and decl.get("type") == "collection" and name.count(".") == 1
                  and related(entities, owner, name.split(".", 1)[0]) and is_a(entities, part, decl.get("items")))


def object_links(ruleset: dict, subject: str | None, owner: str | None) -> list[str]:
    """The relation facts (one object) of `subject` or a supertype whose object is `owner` or a kind of it: the facts
    through which a rule about the subject reads a fact of that one related object when it names the fact alone
    (`montageanleitung.beigefuegt` in a rule about the machine that has `maschine.montageanleitung`)."""
    entities = ruleset.get("entities", {})
    if not subject or not owner or related(entities, subject, owner):
        return []
    owners = lineage(entities, subject)
    return sorted(name for name, decl in (ruleset.get("facts") or {}).items()
                  if isinstance(decl, dict) and decl.get("type") == "relation" and name.count(".") == 1
                  and name.split(".", 1)[0] in owners and is_a(entities, decl.get("items"), owner))


def implied_link(ruleset: dict, subject: str | None, owner: str | None) -> tuple[str, str] | None:
    """How a rule about `subject` reads a fact of another entity `owner` that it names without a path: ("object",
    relation) through the single relation of the subject to that object, else ("whole", collection) through the single
    collection of `owner` that holds the subject. None when neither is unique: the reading is then not decided."""
    forward = object_links(ruleset, subject, owner)
    if len(forward) == 1:
        return "object", forward[0]
    back = whole_links(ruleset, subject, owner) if not forward else []
    return ("whole", back[0]) if len(back) == 1 else None


def implied_links(ruleset: dict, rule: dict, parent_of: ParentOf = default_parent) -> set[str]:
    """The relation and collection facts a rule depends on without naming them: the relation each governing scope is
    decided through (`scope_relation`), and the relation or collection through which it reads a fact of another object
    (`implied_link`)."""
    out = {link for s in governing_scopes(ruleset, rule, parent_of) if (link := scope_relation(ruleset, rule, s))}
    subject, entities = rule.get("subject"), ruleset.get("entities", {})
    body = {k: v for k, v in rule.items() if k not in ("review", "text", "title", "src", "references")}
    for name in facts_used(body):
        owner = name.split(".", 1)[0]
        if name.count(".") == 1 and subject and owner in entities and owner not in lineage(entities, subject):
            found = implied_link(ruleset, subject, owner)
            if found:
                out.add(found[1])
    return out


def scope_relations(ruleset: dict, rule: dict, scope: dict) -> list[str]:
    entities = ruleset.get("entities", {})
    subject, target = rule.get("subject"), scope.get("subject")
    if not subject or not target or related(entities, subject, target):
        return []
    owners = lineage(entities, subject)
    return sorted(name for name, decl in (ruleset.get("facts") or {}).items()
                  if isinstance(decl, dict) and decl.get("type") == "relation" and name.count(".") == 1
                  and name.split(".", 1)[0] in owners and is_a(entities, decl.get("items"), target))


def governing_scopes(ruleset: dict, rule: dict, parent_of: ParentOf = default_parent) -> list[dict]:
    """The scopes that govern a rule: those whose parts (`governs`, without `except`) contain a primary source of the
    rule, and those the rule names in `scopes`. Every governing scope must hold for the rule to apply (a scope of a part
    adds to the scope of the document; it never widens it).

    A scope with a subject governs the rules whose subject is related to it by type (same, sub- or supertype; for a rule
    about a supertype it restricts only objects of its own subject) and the rules whose subject is linked to it by a
    declared relation (`scope_relation`: decided for the related object). A sibling or unrelated subject without such a
    relation is not governed (the validator reports it for a scope that restricts). A rule without subject is governed by
    every scope of its part."""
    entities = ruleset.get("entities", {})
    primaries = primary_elements(rule)
    named = set(rule.get("scopes", []))
    out = []
    for scope in ruleset.get("scopes", []):
        if not isinstance(scope, dict):
            continue
        if scope.get("id") in named:
            out.append(scope)
            continue
        if not scope_reaches(scope, primaries, parent_of):
            continue
        if (not scope.get("subject") or not rule.get("subject") or related(entities, rule.get("subject"), scope.get("subject"))
                or scope_relations(ruleset, rule, scope)):
            out.append(scope)
    return out


def unlinked_requirements(ruleset: dict, scope: dict, parent_of: ParentOf = default_parent) -> list[dict]:
    """The requirements located in a scope's parts that it does not govern, because their subject is neither related to
    the scope's subject by type nor linked to it by a declared relation."""
    if not scope.get("subject"):
        return []
    entities = ruleset.get("entities", {})
    return [r for r in ruleset.get("rules", []) if isinstance(r, dict) and r.get("type") == "requirement" and r.get("subject")
            and scope.get("id") not in (r.get("scopes") or []) and scope_reaches(scope, primary_elements(r), parent_of)
            and not related(entities, r["subject"], scope["subject"]) and not scope_relations(ruleset, r, scope)]


# ── derogation targets ────────────────────────────────────────────────────────────────────────────────────────────────

@dataclass
class Resolution:
    """What one derogation changes. status: resolved (rule and, if precise, node), ambiguous (the affected requirement
    cannot be determined: applied as `review`), unresolved (nothing found: preserved, requires review), no_effect (the
    wording belongs only to rules about unrelated subjects: the derogation cannot change them)."""
    derogation: str
    status: str
    rule: str | None = None
    node: str | None = None
    reason: str = ""


@dataclass
class Targets:
    resolutions: list[Resolution] = field(default_factory=list)

    def incoming(self, rule_id: str) -> list[Resolution]:
        return [r for r in self.resolutions if r.rule == rule_id and r.status in ("resolved", "ambiguous")]

    def of(self, derogation_id: str) -> list[Resolution]:
        return [r for r in self.resolutions if r.derogation == derogation_id]


def resolve_targets(ruleset: dict, parent_of: ParentOf = default_parent) -> Targets:
    """Resolve every derogation's target deterministically (derogations in ID order, candidate rules in ID order).

    * `{rule, node?}`: that requirement (or that node of it).
    * `{element}`: the requirements whose PRIMARY wording lies in the element. A rule citing it only as context,
      definition or reference is never affected. Within a requirement, nodes whose own primary `src` lies in the element
      are the precise targets; without node sources the whole requirement is the target only if all of its primary
      wording lies in the element, otherwise the affected part is ambiguous.
    * A subject unrelated to the derogation's subject excludes a candidate.
    * `replace` or `alternative` reaching more than one requirement or node is ambiguous (one replacement cannot be
      meant for several requirements); `not_applicable` and `review` apply to each.
    * Nothing found: unresolved."""
    rules = rules_by_id(ruleset)
    entities = ruleset.get("entities", {})
    requirements = sorted((r for r in rules.values() if r.get("type") == "requirement"), key=lambda r: r["id"])
    out = Targets()
    for d in sorted((r for r in rules.values() if r.get("type") == "derogation"), key=lambda r: r["id"]):
        target = d.get("target") or {}
        found: list[Resolution] = []
        if "rule" in target:
            hit = rules.get(target["rule"])
            if hit is None or hit.get("type") != "requirement" or hit["id"] == d["id"]:
                why = "unknown rule" if hit is None else "not a requirement"
                out.resolutions.append(Resolution(d["id"], "unresolved", reason=f"target rule {target['rule']!r}: {why}"))
                continue
            node = target.get("node")
            if node is not None and node not in node_ids(hit):
                out.resolutions.append(Resolution(d["id"], "unresolved", hit["id"], node, f"rule {hit['id']} has no node {node!r}"))
                continue
            found.append(Resolution(d["id"], "resolved", hit["id"], node))
        elif "element" in target:
            element = target["element"]
            other_subjects = []
            for rule in requirements:
                if rule["id"] == d["id"]:
                    continue
                inside = lambda e: within(e, element, parent_of)  # noqa: E731
                primaries = primary_elements(rule)
                # wording of the main requirement: the rule's primary sources that no exception cites as its own
                excepted = {s.element for e in rule.get("exceptions", []) if isinstance(e, dict)
                            for n in [e, *(x for x in e.get("exceptions", []) if isinstance(x, dict))]
                            for s in sources(n.get("src")) if s.role == "primary"}
                main = [p for p in primaries if p not in excepted]
                in_require = [node for node, _ in walk(rule.get("require")) if "src" in node and any(
                    s.role == "primary" and inside(s.element) for s in sources(node["src"]))]
                in_exceptions = [e for e in rule.get("exceptions", []) if isinstance(e, dict) and any(
                    s.role == "primary" and inside(s.element) for s in sources(e.get("src")))]
                if not (any(inside(p) for p in primaries) or in_require):
                    continue
                if d.get("subject") and rule.get("subject") and not related(entities, d["subject"], rule["subject"]):
                    other_subjects.append(rule["id"])
                    continue
                if in_require:
                    ids = [n.get("id") for n in in_require]
                    if None in ids:
                        found.append(Resolution(d["id"], "ambiguous", rule["id"], None,
                                                "the affected node of the requirement has no id"))
                    else:
                        found += [Resolution(d["id"], "resolved", rule["id"], n) for n in dict.fromkeys(ids)]
                elif main and all(inside(p) for p in main):
                    found.append(Resolution(d["id"], "resolved", rule["id"]))
                elif in_exceptions and not any(inside(p) for p in main):
                    found.append(Resolution(d["id"], "ambiguous", rule["id"], None,
                                            "the target is the wording of an exception: a derogation from an exception "
                                            "is a second level of exceptions"))
                else:
                    found.append(Resolution(d["id"], "ambiguous", rule["id"], None,
                                            "the requirement also states wording outside the target element"))
            if not found:
                if other_subjects:
                    out.resolutions.append(Resolution(
                        d["id"], "no_effect", reason=f"only {', '.join(other_subjects)} state(s) the wording of {element!r}, "
                                                     f"for a subject unrelated to {d.get('subject')!r}"))
                else:
                    out.resolutions.append(Resolution(d["id"], "unresolved",
                                                      reason=f"no requirement states the wording of {element!r} as primary source"))
                continue
        else:
            out.resolutions.append(Resolution(d["id"], "unresolved", reason="no target"))
            continue
        if d.get("effect") in ("replace", "alternative") and len(found) > 1:
            found = [Resolution(r.derogation, "ambiguous", r.rule, r.node,
                                f"{d.get('effect')} reaches {len(found)} requirements or nodes") for r in found]
        out.resolutions += found
    return out


def replace_conflicts(ruleset: dict, targets: Targets) -> list[tuple[str, str | None, list[str]]]:
    """(rule, node, derogations) where several derogations replace the same requirement or node: never resolved by
    order; they require review (and evaluate to REVIEW when more than one applies)."""
    by_target: dict[tuple[str, str | None], list[str]] = {}
    effects = {r["id"]: r.get("effect") for r in rules_by_id(ruleset).values()}
    for r in targets.resolutions:
        if r.status == "resolved" and effects.get(r.derogation) == "replace":
            by_target.setdefault((r.rule, r.node), []).append(r.derogation)
    return [(rule, node, sorted(ds)) for (rule, node), ds in sorted(by_target.items(), key=lambda x: (x[0][0], x[0][1] or ""))
            if len(ds) > 1]


# ── dependencies ──────────────────────────────────────────────────────────────────────────────────────────────────────

@dataclass
class Dependencies:
    rules: set[str] = field(default_factory=set)  # referenced by {rule, is}
    definitions: set[str] = field(default_factory=set)  # definition rules of derived facts used
    derogations: set[str] = field(default_factory=set)  # derogations that change it
    scopes: set[str] = field(default_factory=set)
    facts: set[str] = field(default_factory=set)
    entities: set[str] = field(default_factory=set)


def dependencies(ruleset: dict, rule: dict, targets: Targets | None = None, parent_of: ParentOf = default_parent) -> Dependencies:
    """What a rule's meaning depends on directly: shared facts and entities (with their supertypes and the entities of
    relations and collections), the scopes that govern it, definitions of the derived facts it uses, rules it refers to,
    and the derogations that change it (or, for a derogation, the requirement it changes)."""
    targets = targets or resolve_targets(ruleset, parent_of)
    facts_decl = ruleset.get("facts", {})
    entities = ruleset.get("entities", {})
    deps = Dependencies()
    scopes = governing_scopes(ruleset, rule, parent_of)
    deps.scopes = {s["id"] for s in scopes if isinstance(s.get("id"), str)}
    body = {k: v for k, v in rule.items() if k not in ("review", "text", "title", "src", "references")}
    used = facts_used(body) | set().union(*(facts_used(s) for s in scopes)) if scopes else facts_used(body)
    used |= implied_links(ruleset, rule, parent_of)  # the relation a scope is decided through, the collection of a whole
    defined = derived_facts(ruleset)
    for name in used:
        deps.facts.add(name)
        if name in defined and defined[name] != rule.get("id"):
            deps.definitions.add(defined[name])
    if rule.get("type") == "definition" and isinstance(rule.get("defines"), str) and rule["defines"] in facts_decl:
        deps.facts.add(rule["defines"])
    deps.rules = rules_referenced(body) - {rule.get("id")}
    for name in list(deps.facts):
        decl = as_dict(facts_decl.get(name))
        deps.entities |= set(lineage(entities, name.split(".", 1)[0]))
        if decl.get("items"):
            deps.entities |= set(lineage(entities, decl["items"]))
    for s in scopes:
        deps.entities |= set(lineage(entities, s.get("subject")))
    deps.entities |= set(lineage(entities, rule.get("subject")))
    if rule.get("type") == "requirement":
        deps.derogations = {r.derogation for r in targets.incoming(rule["id"])}
    elif rule.get("type") == "derogation":
        deps.rules |= {r.rule for r in targets.of(rule["id"]) if r.rule}
    return deps
