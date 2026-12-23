"""The shared vocabulary of a Rule JSON 3.0 extraction, and the merge of the parts of one run (refinement A).

Parts of a document are extracted in parallel, so no part can see the names another part chooses. Every part is given
the same vocabulary instead: the entities and facts of the job's previous 3.0 rule set and of an optional seed file. It
costs no model request; `Vocabulary.prompt_text` is what is sent and `odos.llm.extraction.runner` reports its size.

`merge` combines the parts into one rule set. It is deterministic and independent of the order in which the parts are
given or finished: every choice is made on content (vocabulary first, then the declaration most parts agree on, then
canonical JSON order), never on position. It never merges two names:

- the same name declared with a different type, unit, value set, item entity, supertype or concept is a conflict:
  one declaration is kept (by the rule above), every variant is reported, and each rule of a part that declared a losing
  variant gets a review ambiguity (`about: "term"`);
- a fact whose rules cannot be read with the declaration that is kept is another fact: it gets a name of its own (`_apart`);
- what a declaration leaves out and another one adds is no conflict: a supertype and further values of an enum are added,
  but never to a declaration that a person's decision depends on (`Vocabulary.fixed`);
- different names that may mean the same (same label, symbol or concept) are reported as possible synonyms only;
- names of the vocabulary are never changed, so IDs stay stable across runs.

`concept` (an ontology IRI) is carried through unchanged and compared like a type: this is where a later ontology
mapping attaches, and nothing here maps or infers concepts."""

from __future__ import annotations

import copy
import json
import re
import unicodedata
from collections import defaultdict
from dataclasses import dataclass, field, replace

from odos.llm.extraction.recovery import listed_values, open_point, value_text
from odos.rule_json import model, units

ENTITY_KEYS = ("is", "concept")  # what makes two entity declarations mean something different
FACT_KEYS = ("type", "unit", "values", "items", "concept")
MAX_PROMPT_FACTS = 400  # beyond this the vocabulary is cut (and the cut is reported), so that it cannot crowd out the text


def canonical(value) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def concept_code(value) -> str | None:
    """`concept` as an ontology IRI or code (no whitespace); a description a model put there is not one."""
    return value if isinstance(value, str) and value and not re.search(r"\s", value) else None


def _semantic(decl: dict, keys: tuple[str, ...]) -> dict:
    out: dict = {k: decl.get(k) for k in keys if decl.get(k) is not None}
    if "concept" in out and not concept_code(out["concept"]):
        del out["concept"]
    if isinstance(out.get("values"), list):
        out["values"] = sorted(map(value_text, out["values"]))  # 1 and "1" are one value
    return out


def no_unit(decl) -> bool:
    """Whether a declaration names a unit that is none ("Q", the symbol of a quantity the text multiplies)."""
    return isinstance(decl, dict) and decl.get("unit") is not None and not units.is_known(decl["unit"])


def normalise_label(label) -> str:
    if not isinstance(label, str):
        return ""
    text = unicodedata.normalize("NFKC", label).casefold()
    return re.sub(r"[\W_]+", " ", text).strip()


@dataclass
class Vocabulary:
    entities: dict = field(default_factory=dict)
    facts: dict = field(default_factory=dict)
    sources: list[str] = field(default_factory=list)  # where it came from (for the report)
    guessed: set[str] = field(default_factory=set)  # facts no answer declared (see `Part`)
    fixed: set[str] = field(default_factory=set)  # names whose declaration a decision depends on: it stays word for word

    @classmethod
    def from_rulesets(cls, *rulesets: tuple[str, dict | None]) -> Vocabulary:
        """The union of the given rule sets' declarations, earlier ones first (a later conflicting one is ignored)."""
        out = cls()
        for name, ruleset in rulesets:
            if not isinstance(ruleset, dict):
                continue
            for key, target in (("entities", out.entities), ("facts", out.facts)):
                for item, decl in (ruleset.get(key) or {}).items():
                    if isinstance(decl, dict) and item not in target:
                        target[item] = copy.deepcopy(decl)
            out.sources.append(name)
        return out

    def prompt_text(self, limit: int = MAX_PROMPT_FACTS) -> str:
        """One compact line per entity and fact: `name: type unit|values|items "label"`."""
        lines = []
        for name, decl in sorted(self.entities.items()):
            line = f"{name}" + (f" is {decl['is']}" if decl.get("is") else "") + (f' "{decl["label"]}"' if decl.get("label") else "")
            lines.append(line)
        for name, decl in sorted(self.facts.items())[:limit]:
            detail = decl.get("type", "")
            if decl.get("unit"):
                detail += f" {decl['unit']}"
            if decl.get("values"):
                detail += " " + "|".join(map(str, decl["values"]))
            if decl.get("items"):
                detail += f" of {decl['items']}"
            lines.append(f"{name}: {detail}" + (f' "{decl["label"]}"' if decl.get("label") else ""))
        if len(self.facts) > limit:
            lines.append(f"(… {len(self.facts) - limit} further facts not listed)")
        return "\n".join(lines)


# ── merging the parts of a run ────────────────────────────────────────────────────────────────────────────────────────
@dataclass
class Part:
    """One part's answer, already finalized: `order` is its position in the document (used for rule order only).
    `guessed`: the names in `facts` that the answer only reads and the system declared (`recovery.repair_uses`)."""
    key: str
    order: int
    entities: dict
    facts: dict
    scopes: list
    rules: list
    guessed: set[str] = field(default_factory=set)


@dataclass
class Merged:
    entities: dict
    facts: dict
    scopes: list
    rules: list
    conflicts: list = field(default_factory=list)
    synonyms: list = field(default_factory=list)
    renamed: list = field(default_factory=list)  # rule and scope IDs given a suffix because another part used them
    duplicates: list = field(default_factory=list)  # groups of rules with the same content (kept, flagged)
    from_vocabulary: list = field(default_factory=list)  # vocabulary declarations added because a rule uses them
    unified: list = field(default_factory=list)  # names of one term made one name (`unify`)
    origin: dict = field(default_factory=dict)  # rule ID -> key of the part that proposed it
    implied: list = field(default_factory=list)  # entities the rules use but no part declared: declared by the system
    resolved: list = field(default_factory=list)  # rule references written as the element of a rule of another part
    implied_relations: list = field(default_factory=list)  # relations a rule reads as a path but no part declared
    shared_values: list = field(default_factory=list)  # enums of one term whose value lists were made one list
    relations_as_sets: list = field(default_factory=list)  # relations the rules only count or quantify: collections
    listed_values: list = field(default_factory=list)  # compared values written as the kept enum lists them
    guessed: set = field(default_factory=set)  # facts no part and no vocabulary declared: declared by the system
    apart: dict = field(default_factory=dict)  # part -> {name it declared: name of its own} (`_apart`)

    def follow(self, suggestion: dict, target: str) -> dict:
        """A correction kept for the reviewer in the names of this rule set (`unified`, `apart`), for its record `target`."""
        from odos.llm.extraction.answer_names import Renaming

        entity_map, fact_map = ({n: u["into"] for u in self.unified if u["kind"] == kind for n in u["names"] if n != u["into"]}
                                for kind in ("entity", "fact"))
        for part in [self.origin[target]] if target in self.origin else self.apart:
            fact_map.update(self.apart.get(part, {}))
        names = Renaming(entity_map, fact_map, self.entities, self.facts)
        declared = suggestion.get("declarations") or {}
        return {**suggestion, "target": target, "record": {**names.rewrite(suggestion["record"], top=True), "id": target},
                "declarations": {"entities": {names.entity(n): names.rewrite(d) for n, d in (declared.get("entities") or {}).items()},
                                 "facts": {names.fact(n): names.rewrite(d) for n, d in (declared.get("facts") or {}).items()}}}


def _agrees(a: dict, b: dict, above=None) -> bool:
    """Two meanings agree unless they state different values for the same key: one that leaves a key out (no
    supertype, no concept) is less specific, not different, and so is a supertype that is an ancestor of the other
    (`above`: the supertypes of an entity, `_ancestors`): a building that "is" a structure and one that "is" an
    installation, where a structure is an installation."""
    return all(a[k] == b[k] or k == "is" and above is not None and (a[k] in above(b[k]) or b[k] in above(a[k]))
               for k in a.keys() & b.keys())


def _ancestors(declarations):
    """The supertypes of an entity, transitively, by every `is` declared for it (`declarations`: (name, declaration)
    pairs of all parts and the vocabulary; a cycle ends a line of descent)."""
    edges: dict[str, set[str]] = defaultdict(set)
    for name, decl in declarations:
        if isinstance(decl, dict) and isinstance(decl.get("is"), str):
            edges[name].add(decl["is"])

    def above(entity: str) -> set[str]:
        found, todo = set(), list(edges.get(entity, ()))
        while todo:
            if (current := todo.pop()) not in found and current != entity:
                found.add(current)
                todo.extend(edges.get(current, ()))
        return found
    return above


def _choose(name: str, variants: dict[str, dict], keys: tuple[str, ...], vocabulary: dict, kind: str,
            conflicts: list, above=None, fixed: bool = False) -> tuple[dict, set[str]]:
    """The declaration kept for `name` and the parts whose declaration means something else (`above`: `_agrees`). A
    declaration whose unit is none makes every rule on the fact invalid: it gives way to any other. The one kept gains what
    the others add without contradicting it (where the term is defined, the supertype of an entity), unless it is `fixed`."""
    meanings = {part: _semantic(decl, keys) for part, decl in sorted(variants.items())}
    usable = any(not no_unit(decl) for decl in variants.values())
    given = None if usable and no_unit(vocabulary.get(name)) else vocabulary.get(name)
    if given is not None:
        kept, reason = _semantic(given, keys), "vocabulary"
    else:  # the meaning most parts agree with; then the most specific (also the deeper supertype); then canonical order
        options = sorted({canonical(m) for part, m in meanings.items() if not (usable and no_unit(variants[part]))})
        support = {o: sum(_agrees(json.loads(o), m, above) for m in meanings.values()) for o in options}
        depth = {o: len(above(json.loads(o)["is"])) if above and "is" in json.loads(o) else 0 for o in options}
        ranked = sorted(options, key=lambda o: (-support[o], -len(json.loads(o)), -depth[o], o))
        kept = json.loads(ranked[0])
        reason = "majority" if len(ranked) == 1 or support[ranked[0]] > support[ranked[1]] else "canonical order"
    exact = [decl for part, decl in variants.items() if canonical(meanings[part]) == canonical(kept)]
    # the vocabulary's own label and source stay: IDs and their wording are stable
    chosen = copy.deepcopy(given) if fixed and given else copy.deepcopy({**(min(exact, key=canonical) if exact else {}), **(given or {})})
    losers = {part for part, meaning in meanings.items() if not _agrees(kept, meaning, above)}
    if above and "is" not in chosen and not fixed:  # without it a rule could not read the facts of the supertype
        told = {m["is"] for m in meanings.values() if "is" in m and m["is"] != name and name not in above(m["is"])}
        told = {t for t in told if not any(t in above(other) for other in told)}
        if len(told) == 1:
            chosen["is"] = told.pop()
    if losers:
        by_meaning: dict[str, list[str]] = defaultdict(list)
        for part, meaning in meanings.items():
            by_meaning[canonical(meaning)].append(part)
        fields = sorted({k for part in losers for k in meanings[part].keys() & kept.keys() if meanings[part][k] != kept[k]})
        conflicts.append({"kind": kind, "name": name, "fields": fields, "kept": kept, "reason": reason,
                          "variants": [{"declaration": json.loads(m), "parts": parts} for m, parts in sorted(by_meaning.items())]})
    return chosen, losers


def _rename_rule_ids(rules: list, mapping: dict[str, str]) -> None:
    for rule in rules:
        for node, _ in model.walk(rule):
            if isinstance(node.get("rule"), str) and node["rule"] in mapping and ("is" in node or node is rule.get("target")):
                node["rule"] = mapping[node["rule"]]
        for ref in rule.get("references", []) or []:
            if isinstance(ref, dict) and ref.get("rule") in mapping:
                ref["rule"] = mapping[ref["rule"]]


def _relation_end(facts: dict, entities: dict, path: str) -> str | None:
    """The entity a relation path (`durchgang.umwehrung`, also several hops) leads to, or None."""
    parts = path.split(".")
    owner = parts[0]
    for prop in parts[1:]:
        decl = facts.get(model.fact_of(entities, facts, owner, prop) or "")
        if not isinstance(decl, dict) or decl.get("type") != "relation":
            return None
        owner = decl.get("items")
    return owner


def resolve_element_references(rules: list, entities: dict | None = None, facts: dict | None = None) -> list[dict]:
    """Rule references across parts. A part cannot know the IDs of rules another part extracts, nor their subjects:

    * it names a provision outside its target by its element ID (`{"rule": "doc/c-7/c-7_1/c-7_1_1", "is": …}`, also in
      `references`). The reference is resolved to the one requirement whose primary source is that element;
    * its `for` may stop one relation short of that rule's subject (`durchgang.umwehrung` where the rule is about the
      `plattformkante` of the guard). The path is extended when exactly one declared relation leads from where it
      stops to that subject.

    Anything else stays as written and is reported by the validator (`unknown_rule`, `rule_ref_subject`): which rule
    or which object is meant is then a person's decision."""
    entities, facts = entities or {}, facts or {}
    by_id = {r.get("id"): r for r in rules if isinstance(r, dict)}
    ids = {r.get("id") for r in rules if isinstance(r, dict)}
    by_element: dict[str, list[str]] = defaultdict(list)
    for rule in rules:
        if isinstance(rule, dict) and rule.get("type") == "requirement" and isinstance(rule.get("id"), str):
            for element in model.primary_elements(rule):
                by_element[element].append(rule["id"])
    resolved = []
    for rule in rules:
        if not isinstance(rule, dict):
            continue
        nodes = [node for node, _ in model.walk({k: v for k, v in rule.items() if k not in ("references", "target")})
                 if isinstance(node.get("rule"), str) and "is" in node]
        nodes += [ref for ref in rule.get("references", []) or [] if isinstance(ref, dict) and isinstance(ref.get("rule"), str)]
        for node in nodes:
            written = node["rule"]
            targets = sorted(set(by_element.get(written, ())) - {rule.get("id")})
            if written not in ids and len(targets) == 1:
                node["rule"] = targets[0]
                resolved.append({"rule": rule.get("id"), "element": written, "to": targets[0]})
            other = by_id.get(node["rule"])
            if "is" in node and isinstance(node.get("for"), str) and isinstance(other, dict) and isinstance(other.get("subject"), str):
                end, want = _relation_end(facts, entities, node["for"]), other["subject"]
                if end and not model.is_a(entities, end, want):
                    hops = sorted(name for name, decl in facts.items() if isinstance(decl, dict) and decl.get("type") == "relation"
                                  and name.split(".", 1)[0] in model.lineage(entities, end) and model.is_a(entities, decl.get("items"), want))
                    if len(hops) == 1:
                        extended = f"{node['for']}.{hops[0].split('.', 1)[1]}"
                        resolved.append({"rule": rule.get("id"), "for": node["for"], "to": extended})
                        node["for"] = extended
    return resolved


def _unique_ids(items_by_part: list[tuple[str, dict]], kind: str, renamed: list) -> dict[str, dict[str, str]]:
    """Per part, the new ID of each item whose ID another part also used. Of the users of one ID, the one whose content
    (then part key) sorts first keeps it; the others get -2, -3, … in that order. Nothing depends on part order, and an
    identical copy is renamed too (and reported as a duplicate), never dropped."""
    by_id: dict[str, list[tuple[str, str]]] = defaultdict(list)
    for part, item in items_by_part:
        if isinstance(item.get("id"), str):
            by_id[item["id"]].append((canonical({k: v for k, v in item.items() if k not in ("id", "review")}), part))
    taken = set(by_id)
    out: dict[str, dict[str, str]] = defaultdict(dict)
    for identifier in sorted(by_id):
        users = sorted(set(by_id[identifier]))
        for n, (_, part) in enumerate(users[1:], start=2):
            new = f"{identifier}-{n}"
            while new in taken:
                new += "x"
            taken.add(new)
            out[part][identifier] = new
            renamed.append({"kind": kind, "part": part, "from": identifier, "to": new})
    return out


def _unique_scopes(parts: list[Part], renamed: list) -> dict[str, dict[str, str]]:
    """Like `_unique_ids`, but an identical scope stated by several parts (the document's scope, supplied to every
    part) is one scope and keeps its ID."""
    users: dict[tuple[str, str], set[str]] = defaultdict(set)
    for part in parts:
        for scope in part.scopes:
            if isinstance(scope, dict) and isinstance(scope.get("id"), str):
                users[(scope["id"], canonical({k: v for k, v in scope.items() if k != "id"}))].add(part.key)
    taken = {identifier for identifier, _ in users}
    out: dict[str, dict[str, str]] = defaultdict(dict)
    for identifier in sorted(taken):
        contents = sorted(content for i, content in users if i == identifier)
        for n, content in enumerate(contents[1:], start=2):
            new = f"{identifier}-{n}"
            while new in taken:
                new += "x"
            taken.add(new)
            for part in sorted(users[(identifier, content)]):
                out[part][identifier] = new
                renamed.append({"kind": "scope", "part": part, "from": identifier, "to": new})
    return out


def _group_by_label(declared: dict[str, dict[str, dict]]) -> dict[str, set[str]]:
    groups: dict[str, set[str]] = defaultdict(set)
    for name, by_part in declared.items():
        labels = {normalise_label(d.get("label")) for d in by_part.values() if isinstance(d, dict)} - {""}
        if len(labels) == 1:
            groups[labels.pop()].add(name)
    return {label: names for label, names in groups.items() if len(names) > 1}


def _canonical_name(names: set[str], vocabulary: dict, declared: dict[str, dict[str, dict]], label_name) -> str | None:
    """The name a group keeps: the vocabulary's (none if it has several: its names are stable IDs), else the one that
    writes the document's term (`label_name`), else the one most parts declare, else the first."""
    in_vocabulary = sorted(n for n in names if n in vocabulary)
    if len(in_vocabulary) > 1:
        return None
    if in_vocabulary:
        return in_vocabulary[0]
    termed = sorted(n for n in names if any(label_name(n, d.get("label")) == n for d in declared[n].values() if isinstance(d, dict)))
    if termed:
        return termed[0]
    return sorted(names, key=lambda n: (-len([p for p in declared[n] if p != VOCABULARY]), n))[0]


VOCABULARY = "(vocabulary)"


def unify(parts: list[Part], vocabulary: Vocabulary) -> tuple[list[Part], list[dict]]:
    """Make the names that parts chose for one term of the document one name (refinement of A).

    Parts extracted in parallel may name the same term differently (`modelltreppe`, `model_stair`, both labelled
    "Modelltreppe"). Names are unified only when the term is the same, i.e. the normalised `label` is identical, and
    nothing declared contradicts it: entities must not name different supertypes (two on one line of descent,
    "bauliche_anlage" and "anlage", are one statement; the more specific is kept), facts (of the same entity after
    the entity renaming) must have the same type, unit, value set and item entity. Everything else, also a shared symbol
    or concept, stays a possible synonym for the reviewer. Every unification is reported."""
    from odos.llm.extraction.answer_names import Renaming, ascii_name

    def termed(name, label):
        if "." in name:
            return name.split(".", 1)[0] + "." + ascii_name(str(label or ""))
        return ascii_name(str(label or ""))

    unified: list[dict] = []
    entities: dict[str, dict[str, dict]] = defaultdict(dict)
    for part in parts:
        for name, decl in part.entities.items():
            entities[name][part.key] = decl
    for name, decl in vocabulary.entities.items():
        entities[name].setdefault(VOCABULARY, decl)
    entity_map: dict[str, str] = {}
    candidates = []
    for label, names in sorted(_group_by_label(entities).items()):
        keep = _canonical_name(names, vocabulary.entities, entities, termed)
        if keep:
            candidates.append((label, names, keep))
            entity_map.update({n: keep for n in names if n != keep})
    above = _ancestors((entity_map.get(n, n), {"is": entity_map.get(d["is"], d["is"])})
                       for n, by_part in entities.items() for d in by_part.values() if isinstance(d, dict) and isinstance(d.get("is"), str))
    for label, names, keep in candidates:  # a group whose members name different supertypes is not one term
        supertypes = {entity_map.get(d["is"], d["is"]) for n in names for d in entities[n].values()
                      if isinstance(d, dict) and d.get("is")}
        # supertypes on one line of descent say the same at two levels of detail: only the most specific counts
        supertypes = {t for t in supertypes if not any(t in above(other) for other in supertypes)}
        if len(supertypes) > 1 or supertypes & ({keep} | names):
            for n in names:
                entity_map.pop(n, None)
            continue
        unified.append({"kind": "entity", "label": label, "names": sorted(names), "into": keep})
    renaming = Renaming(entity_map, {})
    facts: dict[str, dict[str, dict]] = defaultdict(dict)
    for part in parts:
        for name, decl in part.facts.items():
            facts[renaming.fact(name)][part.key] = renaming.rewrite(decl)
    for name, decl in vocabulary.facts.items():
        facts[name].setdefault(VOCABULARY, decl)
    fact_map: dict[str, str] = {}
    by_entity: dict[str, dict[str, dict[str, dict]]] = defaultdict(dict)
    for name, by_part in facts.items():
        by_entity[name.split(".", 1)[0]][name] = by_part
    for owner, declared in sorted(by_entity.items()):
        for label, names in sorted(_group_by_label(declared).items()):
            meanings = {canonical(_semantic(d, FACT_KEYS)) for n in names for d in declared[n].values() if isinstance(d, dict)}
            keep = _canonical_name(names, vocabulary.facts, declared, termed) if len(meanings) == 1 else None
            if keep:
                fact_map.update({n: keep for n in names if n != keep})
                unified.append({"kind": "fact", "label": label, "names": sorted(names), "into": keep})
    if not entity_map and not fact_map:
        return parts, unified
    kinds: dict[str, dict] = {}
    for name, by_part in entities.items():
        for decl in by_part.values():
            if isinstance(decl, dict) and isinstance(decl.get("is"), str):
                kinds[entity_map.get(name, name)] = {"is": entity_map.get(decl["is"], decl["is"])}
    declared_by = {key: {fact_map.get(n, n): by_part[key] for n, by_part in facts.items() if key in by_part}
                   for key in [VOCABULARY, *(p.key for p in parts)]}
    out = []
    for part in parts:
        # what a relation or collection leads to is read from the part's own declarations, then from the vocabulary's
        after = Renaming(entity_map, fact_map, kinds, {**declared_by[VOCABULARY], **declared_by[part.key]})
        new_entities: dict = {}
        for name, decl in sorted(part.entities.items()):
            new_entities.setdefault(after.entity(name), after.rewrite(decl))
        new_facts: dict = {}
        for name, decl in sorted(part.facts.items()):
            new_facts.setdefault(after.fact(name), after.rewrite(decl))
        out.append(Part(part.key, part.order, new_entities, new_facts, [after.rewrite(s, top=True) for s in part.scopes],
                        [after.rewrite(r, top=True) for r in part.rules], {after.fact(n) for n in part.guessed}))
    return out, unified


def _declared_goes_first(parts: list[Part], vocabulary: Vocabulary) -> tuple[list[Part], Vocabulary]:
    """The parts and the vocabulary without the guessed facts that an answer or a rule set declares. What a rule reads
    as true or false in one part may be a length in the part that declares it: the declaration is never outvoted by
    guesses, and the reading that does not fit it is reported."""
    sources: list[Part | Vocabulary] = [*parts, vocabulary]
    declared = {n for source in sources for n in source.facts if n not in source.guessed}
    return [replace(p, facts={n: d for n, d in p.facts.items() if n not in p.guessed & declared}, guessed=p.guessed - declared) for p in parts], \
        replace(vocabulary, facts={n: d for n, d in vocabulary.facts.items() if n not in vocabulary.guessed & declared},
                guessed=vocabulary.guessed - declared)


def _is_enum(decl) -> bool:
    return isinstance(decl, dict) and decl.get("type") == "enum" and isinstance(decl.get("values"), list)


def _all_values(lists: list[list]) -> list:
    """The values of several lists, each once (1 and "1" are one), in the order given."""
    by_text: dict[str, object] = {}
    for value in (v for values in lists for v in values):
        by_text.setdefault(value_text(value), value)
    return list(by_text.values())


def _one_scale(parts: list[Part], vocabulary: Vocabulary) -> tuple[list[Part], Vocabulary, list[dict]]:
    """Lists of values declared under one name that have a value in common are one scale, of which each answer lists what its
    own text compares ("2" to "5", where another one also has "1a" and "1b"): the declaration gets them all, the
    vocabulary's first. Not one that a decision depends on. Lists without a common value stay as they are."""
    lists: dict[str, list[list]] = defaultdict(list)
    for facts in [*(p.facts for p in parts), vocabulary.facts]:
        for name, decl in facts.items():
            if _is_enum(decl) and name not in vocabulary.fixed:
                lists[name].append(decl["values"])
    scales, shared = {}, []
    for name, found in sorted(lists.items()):
        known = (vocabulary.facts.get(name) or {}).get("values")
        found.sort(key=lambda v: (v != known, -len(v), [str(x) for x in v]))
        scale = [found[0]]
        while more := [v for v in found if v not in scale and {*map(value_text, v)} & {*map(value_text, _all_values(scale))}]:
            scale += more
        values = _all_values(scale)
        if any(len(_all_values([v])) < len(values) for v in scale):
            scales[name] = values
            shared.append({"facts": [name], "values": values, "widened": [name]})

    def widened(facts: dict) -> dict:
        return {n: {**d, "values": scales[n]} if n in scales and _is_enum(d) and {*map(value_text, d["values"])} <= {*map(value_text, scales[n])} else d
                for n, d in facts.items()}
    if not scales:
        return parts, vocabulary, []
    return [replace(p, facts=widened(p.facts)) for p in parts], replace(vocabulary, facts=widened(vocabulary.facts)), shared


def _apart(parts: list[Part], vocabulary: Vocabulary, conflicts: list) -> tuple[list[Part], dict[str, dict[str, str]]]:
    """One name for two facts: the rules of a part that declares it differently cannot be read with the declaration that is
    kept (a length where that one says yes or no, the values of another scale). The part's fact gets a name of its own,
    `<name>_2`, with an open point on each rule that names it; under the common name these rules were invalid. A difference
    every rule can be read with (mm and m) needs none and is only reported (`_choose`)."""
    from odos.rule_json.validate import validate

    all_entities = {**{n: d for p in parts for n, d in p.entities.items()}, **vocabulary.entities}
    all_facts = {**{n: d for p in parts for n, d in p.facts.items()}, **vocabulary.facts}
    readings: dict[str, list[tuple[dict, set[str]]]] = {}

    def broken(records: list[dict], entities: dict, facts: dict) -> set[tuple]:
        rules, scopes = (copy.deepcopy([r for r in records if ("type" in r) is is_rule]) for is_rule in (True, False))
        listed_values(rules, scopes, entities, facts)
        found = validate({"schemaVersion": "3.0", "document": {}, "entities": entities, "facts": facts, "rules": rules, "scopes": scopes}).findings
        return {(f["code"], f.get("rule"), str(f.get("path"))) for f in found if f["category"] == "invalid_logic"}

    def readable(part: Part, name: str, kept: dict) -> bool:
        """Whether the declaration that is kept makes no record of the part invalid that is valid with its own."""
        entities, facts = {**all_entities, **part.entities}, {**all_facts, **part.facts}
        if part.key not in readings:
            readings[part.key] = [(r, _facts_named(r, {"entities": entities, "facts": facts}))
                                  for r in [*part.rules, *part.scopes] if isinstance(r, dict)]
        readers = [r for r, named in readings[part.key] if name in named]
        # what these records name and the relations that lead to it: all declarations of a large document would take seconds
        consulted = set().union(*(named for _, named in readings[part.key] if name in named))
        facts = {n: d for n, d in facts.items() if n in consulted or isinstance(d, dict) and "items" in d}
        return not readers or not broken(readers, entities, {**facts, name: kept}) - broken(readers, entities, facts)

    taken = {n: (canonical(_semantic(d, FACT_KEYS)), normalise_label(d.get("label"))) for n, d in all_facts.items() if isinstance(d, dict)}
    own: dict[str, dict[str, str]] = defaultdict(dict)
    for name in sorted(n for n in taken if any(n in p.facts for p in parts)):
        variants = {p.key: p.facts[name] for p in parts if isinstance(p.facts.get(name), dict)}
        kept = _choose(name, variants, FACT_KEYS, vocabulary.facts, "fact", [])[0]
        known = {canonical(_semantic(d, FACT_KEYS)) for d in (kept, vocabulary.facts.get(name)) if isinstance(d, dict)}
        others: dict[str, list[str]] = defaultdict(list)
        for part in parts:
            if part.key in variants and (said := canonical(_semantic(variants[part.key], FACT_KEYS))) not in known and not readable(part, name, kept):
                others[said].append(part.key)
        for said, keys in sorted(others.items()):
            fact = said, normalise_label(variants[keys[0]].get("label"))
            declared = {n for p in parts if p.key in keys for n in p.facts}  # a `<name>_2` of the part itself is yet another fact
            new = next(n for n in (f"{name}_{i}" for i in range(2, len(taken) + 3)) if n not in taken or taken[n] == fact and n not in declared)
            taken[new], meaning, other = fact, _semantic(kept, FACT_KEYS), json.loads(said)
            conflicts.append({"kind": "fact", "name": name, "fields": sorted(k for k in FACT_KEYS if other.get(k) != meaning.get(k)), "kept": meaning,
                              "reason": "own name", "variants": [{"declaration": other, "parts": keys, "name": new}]})
            for key in keys:
                own[key][name] = new
    return [_with_own_names(p, own[p.key], all_entities, all_facts) if p.key in own else p for p in parts], dict(own)


def _facts_named(record: dict, declared: dict) -> set[str]:
    """The facts a record reads, and the one a definition defines."""
    from odos.rule_json.review import read_facts

    return read_facts(model.stated(record), declared) | ({record["defines"]} if isinstance(record.get("defines"), str) else set())


def _with_own_names(part: Part, own: dict[str, str], entities: dict, facts: dict) -> Part:
    """The part with the names `_apart` gives its facts, and an open point on each rule that names one."""
    from odos.llm.extraction.answer_names import Renaming

    mine = {own.get(n, n): d for n, d in part.facts.items()}
    declared = {"entities": {**entities, **part.entities}, "facts": {**facts, **mine}}
    names = Renaming({}, own, **declared)
    rules = [names.rewrite(r, top=True) for r in part.rules]
    for rule in rules:
        named = _facts_named(rule, declared) if isinstance(rule, dict) else set()
        for name, new in sorted(own.items()):
            if new in named:
                open_point(rule, f"{name} is declared in another way in this rule set, and this rule cannot be read with that declaration. "
                                 f"The fact it means is kept as {new}. Check whether both are the same: then one of them is enough.")
    return replace(part, facts=mine, rules=rules, scopes=[names.rewrite(s, top=True) for s in part.scopes])


def merge(parts: list[Part], vocabulary: Vocabulary | None = None) -> Merged:
    vocabulary = vocabulary or Vocabulary()
    parts = sorted(parts, key=lambda p: (p.order, p.key))
    parts, unified = unify(parts, vocabulary)
    parts, vocabulary = _declared_goes_first(parts, vocabulary)
    renamed: list[dict] = []
    conflicts: list[dict] = []
    parts, vocabulary, one_scale = _one_scale(parts, vocabulary)
    parts, apart = _apart(parts, vocabulary, conflicts)

    # IDs first: a rule or scope ID that two parts use for different content is made unique (references follow)
    rule_map = _unique_ids([(p.key, r) for p in parts for r in p.rules if isinstance(r, dict)], "rule", renamed)
    scope_map = _unique_scopes(parts, renamed)
    rules_out, scopes_out, seen_scopes = [], [], set()
    rule_part: dict[int, str] = {}
    for part in parts:
        rules = copy.deepcopy([r for r in part.rules if isinstance(r, dict)])
        if rule_map.get(part.key):
            mapping = rule_map[part.key]
            for rule in rules:
                if rule.get("id") in mapping:
                    rule["id"] = mapping[rule["id"]]
            _rename_rule_ids(rules, mapping)
        if scope_map.get(part.key):
            for rule in rules:
                if isinstance(rule.get("scopes"), list):
                    rule["scopes"] = [scope_map[part.key].get(s, s) for s in rule["scopes"]]
        for rule in rules:
            rule_part[id(rule)] = part.key
        rules_out.extend(rules)
        for scope in part.scopes:
            if not isinstance(scope, dict):
                continue
            scope = copy.deepcopy(scope)
            scope["id"] = scope_map.get(part.key, {}).get(scope.get("id"), scope.get("id"))
            key = canonical(scope)
            if key not in seen_scopes:
                seen_scopes.add(key)
                scopes_out.append(scope)

    # declarations: one per name, conflicts reported
    losers: dict[str, set[str]] = {}
    entities, facts = {}, {}
    for kind, keys, target, vocab in (("entity", ENTITY_KEYS, entities, vocabulary.entities),
                                      ("fact", FACT_KEYS, facts, vocabulary.facts)):
        declared: dict[str, dict[str, dict]] = defaultdict(dict)
        for part in parts:
            for name, decl in ((part.entities if kind == "entity" else part.facts) or {}).items():
                if isinstance(decl, dict):
                    declared[name][part.key] = decl
        above = _ancestors([(n, d) for n, by_part in declared.items() for d in by_part.values()]
                           + list(vocabulary.entities.items())) if kind == "entity" else None
        for name in sorted(declared):
            target[name], lost = _choose(name, declared[name], keys, vocab, kind, conflicts, above, name in vocabulary.fixed)
            if lost:
                losers[f"{kind}:{name}"] = lost

    # vocabulary declarations that a rule uses without declaring them
    from odos.rule_json.review import read_facts
    from_vocabulary = []
    probe = {"entities": {**vocabulary.entities, **entities}, "facts": {**vocabulary.facts, **facts}}
    used = set().union(set(), *(read_facts(model.stated(r), probe) for r in rules_out))
    used |= set().union(set(), *(read_facts(s, probe) for s in scopes_out))
    for name in sorted(used):
        if name not in facts and name in vocabulary.facts:
            facts[name] = copy.deepcopy(vocabulary.facts[name])
            from_vocabulary.append(name)
    wanted_entities = {n.split(".", 1)[0] for n in facts} | {d.get("items") for d in facts.values() if isinstance(d.get("items"), str)}
    wanted_entities |= {r.get("subject") for r in rules_out if isinstance(r.get("subject"), str)}
    wanted_entities |= {s.get("subject") for s in scopes_out if isinstance(s.get("subject"), str)}
    for name in sorted(wanted_entities):
        lineage = model.lineage({**vocabulary.entities, **entities}, name)
        for entity in lineage:
            if entity not in entities and entity in vocabulary.entities:
                entities[entity] = copy.deepcopy(vocabulary.entities[entity])
                from_vocabulary.append(entity)

    # an entity the answers use (a subject, the owner of a fact, the items of a collection) but never declared: the name
    # is all that is known of it. Nobody can edit a declaration in the review, so the system declares it and reports it.
    implied = []
    for name in sorted(n for n in wanted_entities if isinstance(n, str) and n not in entities):
        if re.fullmatch(r"[a-z][a-z0-9_]*", name):
            entities[name] = {"label": name.replace("_", " ")}
            implied.append(name)

    from_vocabulary += _vocabulary_for_paths(rules_out, scopes_out, entities, facts, vocabulary)
    implied_relations = _declare_read_relations(rules_out, scopes_out, entities, facts)
    sets = _relations_read_as_sets(rules_out, scopes_out, entities, facts, set(vocabulary.facts))
    shared_values = one_scale + _share_enum_values(facts, vocabulary.fixed)
    listed = listed_values(rules_out, scopes_out, entities, facts)

    # a rule of a part whose declaration lost a conflict needs review
    for rule in rules_out:
        part = rule_part[id(rule)]
        names = {f"fact:{f}" for f in read_facts(model.stated(rule), probe)}
        names |= {f"entity:{e}" for e in model.lineage(entities, rule.get("subject"))}
        for key in sorted(n for n in names if part in losers.get(n, ())):
            kind, name = key.split(":", 1)
            conflict = next(c for c in conflicts if c["kind"] == kind and c["name"] == name and c["reason"] != "own name")
            review = rule.setdefault("review", {})
            review.setdefault("ambiguities", []).append(
                {"about": "term", "text": f"This part declared {kind} {name} differently ({', '.join(conflict['fields'])}); "
                                          f"the rule set keeps {canonical(conflict['kept'])}. Check that the rule still means what the text says."})

    guessed = vocabulary.guessed.union(*(p.guessed for p in parts)) & set(facts)
    for rule in rules_out if guessed else ():
        for name in sorted(read_facts(model.stated(rule), {"entities": entities, "facts": facts}) & guessed):
            open_point(rule, f"The rule reads the fact {name} as true or false and no answer declares it. The system declared it as a "
                             "yes/no fact. Check that its name says what the text states.")

    resolved = resolve_element_references(rules_out, entities, facts)

    groups: dict[str, list[str]] = defaultdict(list)
    for rule in rules_out:
        groups[canonical({k: v for k, v in rule.items() if k not in ("id", "review")})].append(rule.get("id"))
    duplicates = [sorted(ids, key=str) for ids in groups.values() if len(ids) > 1]
    return Merged(entities=dict(sorted(entities.items())), facts=dict(sorted(facts.items())), scopes=scopes_out,
                  rules=rules_out, conflicts=conflicts, synonyms=synonyms({"entities": entities, "facts": facts}, vocabulary),
                  renamed=renamed, duplicates=sorted(duplicates), from_vocabulary=sorted(set(from_vocabulary)),
                  unified=unified, origin={r.get("id"): rule_part[id(r)] for r in rules_out if isinstance(r.get("id"), str)},
                  implied=implied, resolved=resolved, implied_relations=implied_relations, shared_values=shared_values,
                  relations_as_sets=sets, listed_values=listed,
                  guessed=guessed, apart=apart)


def _vocabulary_for_paths(rules: list, scopes: list, entities: dict, facts: dict, vocabulary: Vocabulary) -> list[str]:
    """A path `a.b.c` whose step `b` is an entity of the vocabulary with the fact `c` (declared by another part): the
    entity and the fact are taken from the vocabulary, so that the relation `a.b`, the one thing nobody declared, can
    be declared (`_declare_read_relations`). Without this a part alone could not read another part's object through a
    relation, and a correction that does so was refused as using an undeclared fact."""
    added: list[str] = []
    all_entities = {**vocabulary.entities, **entities}

    def fact_of(entity: str, prop: str) -> str | None:
        return next((f"{e}.{prop}" for e in model.lineage(all_entities, entity)
                     if f"{e}.{prop}" in facts or f"{e}.{prop}" in vocabulary.facts), None)

    def take(name: str, target: dict, source: dict) -> None:
        if name not in target and name in source:
            target[name] = copy.deepcopy(source[name])
            added.append(name)

    for record in [*rules, *scopes]:
        if not isinstance(record, dict):
            continue
        body = model.stated(record)
        for node, _ in model.walk(body):
            name = node.get("fact")
            if not isinstance(name, str) or name.startswith("$") or name.count(".") < 2:
                continue
            entity, *steps = name.split(".")
            for i, step in enumerate(steps[:-1]):
                if entity not in all_entities:
                    break
                found = fact_of(entity, step)
                if found is not None:
                    take(found, facts, vocabulary.facts)
                    decl = facts.get(found) or {}
                    if decl.get("type") != "relation" or not isinstance(decl.get("items"), str):
                        break
                    entity = decl["items"]
                    continue
                target = fact_of(step, steps[i + 1]) if step in all_entities else None
                if target is None:
                    break
                for e in model.lineage(all_entities, step):
                    take(e, entities, vocabulary.entities)
                take(target, facts, vocabulary.facts)
                entity = step
    return added


def _declare_read_relations(rules: list, scopes: list, entities: dict, facts: dict) -> list[dict]:
    """A rule that reads `a.b.c` says there is one `b` for each `a` and reads its fact `c`. When no part declared
    `a.b`, `b` is a declared entity and `c` a fact of it, the relation is all that is missing: the system declares it
    (label of the entity, one object) and says so on the rule, as it does for an entity that was only named. Nothing is
    declared for a bare `b.c` in a rule about `a`: whether one `b` or several are meant is not written there."""
    declared = []

    for record in [*rules, *scopes]:
        if not isinstance(record, dict):
            continue
        added = []
        body = model.stated(record)
        for node, _ in model.walk(body):
            name = node.get("fact")
            if not isinstance(name, str) or name.startswith("$") or name.count(".") < 2:
                continue
            entity, *steps = name.split(".")
            for i, step in enumerate(steps[:-1]):
                found = model.fact_of(entities, facts, entity, step) if entity in entities else None
                if found is not None:
                    decl = facts[found]
                    if decl.get("type") != "relation" or not isinstance(decl.get("items"), str):
                        break
                    entity = decl["items"]
                    continue
                if entity not in entities or step not in entities or model.fact_of(entities, facts, step, steps[i + 1]) is None \
                        and not (i + 2 < len(steps) and steps[i + 1] in entities):
                    break
                relation = f"{entity}.{step}"
                facts[relation] = {"label": str((entities[step] or {}).get("label") or step.replace("_", " ")),
                                   "type": "relation", "items": step}
                declared.append({"relation": relation, "items": step, "rule": record.get("id")})
                added.append(relation)
                entity = step
        if added:
            open_point(record, "The rule reads a fact through " + ", ".join(sorted(set(added))) + ", which the extraction used without "
                               "declaring it. The system declared it as a relation to one object. Check that the text means one such object.")
    facts_sorted = dict(sorted(facts.items()))
    facts.clear()
    facts.update(facts_sorted)
    return declared


def _relations_read_as_sets(rules: list, scopes: list, entities: dict, facts: dict, keep: set[str]) -> list[dict]:
    """A relation says "at most one object". When the rules only ever count or quantify such a fact (`over`), or read
    another rule for the object that owns it (`for` from the other end), nothing they state depends on there being one:
    the fact is declared as a collection, which says the same without the limit, and a twin that records several
    objects can be read. A relation some rule reads as one object (a path through it, a fact of its object, a `for`
    towards it, the fact itself) stays a relation, and so does one of the reviewed vocabulary (`keep`)."""
    ruleset = {"entities": entities, "facts": facts, "rules": rules, "scopes": scopes}
    as_set: dict[str, list] = defaultdict(list)
    single: set[str] = set()
    for record in [*rules, *scopes]:
        if not isinstance(record, dict):
            continue
        subject = record.get("subject")
        if record in rules:
            single |= model.implied_links(ruleset, record)
        body = {k: v for k, v in model.stated(record).items() if k != "references"}
        for node, _ in model.walk(body):
            for key in ("fact", "over", "for"):
                name = node.get(key)
                if not isinstance(name, str) or name.startswith("$"):
                    continue
                steps = name.split(".")
                for i in range(2, len(steps)):  # every relation a longer path passes through is read as one object
                    single.add(".".join(steps[:i]))
                decl = facts.get(name)
                if not isinstance(decl, dict) or decl.get("type") != "relation":
                    continue
                inverse = key == "for" and not model.related(entities, subject, steps[0]) \
                    and model.is_a(entities, subject, decl.get("items"))
                if key == "over" or inverse:
                    as_set[name].append(record)
                else:
                    single.add(name)
    changed = []
    for name in sorted(set(as_set) - single - keep):
        facts[name] = {**facts[name], "type": "collection"}
        readers = sorted({r.get("id") for r in as_set[name] if isinstance(r.get("id"), str)})
        changed.append({"fact": name, "rules": readers})
        for record in {id(r): r for r in as_set[name] if "type" in r}.values():  # a scope has no `review`
            record.setdefault("review", {}).setdefault("notes", []).append(
                f"{name} was declared as a relation (one object) and is only counted or quantified by the rules: the system "
                "declared it as a collection, so that several such objects can be recorded.")
    return changed


def _share_enum_values(facts: dict, fixed: set[str]) -> list[dict]:
    """Enums of one term share their values. Parts declare an enum with the values their own text compares ("T3" where
    another part lists "T1", "T2", "T3"); a twin value the list lacks could then never be read. Facts with the same
    property name and the same label (the document's term) get the union of the lists, longest first. Which values are
    admissible changes, no rule does; a list that a decision depends on (`fixed`) stays."""
    groups: dict[tuple[str, str], list[str]] = defaultdict(list)
    for name, decl in facts.items():
        if _is_enum(decl) and normalise_label(decl.get("label")):
            groups[(name.rsplit(".", 1)[1], normalise_label(decl.get("label")))].append(name)
    shared = []
    for (_, _), names in sorted(groups.items()):
        union = _all_values(sorted((facts[n]["values"] for n in names), key=lambda v: (-len(v), [str(x) for x in v])))
        missing = {n: [v for v in union if value_text(v) not in map(value_text, facts[n]["values"])] for n in set(names) - fixed}
        widened = sorted(n for n, values in missing.items() if values)
        if len(names) > 1 and widened:
            for n in widened:
                facts[n] = {**facts[n], "values": [*facts[n]["values"], *missing[n]]}
            shared.append({"facts": sorted(names), "values": union, "widened": widened})
    return shared


def consolidate(rules: list[dict], entities: dict, facts: dict) -> tuple[list[dict], list[dict]]:
    """Fold a rule that only restates a requirement of a provision it cites into that requirement (an annex that repeats
    a clause's requirement with the same values). Returns the rules and what was folded.

    Only the unambiguous case: both are requirements with the same modality, the same condition and the same
    requirement (compared by the kind of their facts, see `semantics._shape`, and holding a value), about the same
    object or a kind of it; the restatement cites the original's provision (as its own wording, when another part
    wrote the same rule again, or from wording of its own elsewhere), adds no exception and no ambiguity, and no other
    rule refers to it. Anything else stays two rules, reported as
    `restates_rule`. The original keeps its logic and gains the restatement's sources, so no source is lost."""
    from odos.rule_json import semantics
    by_id = model.rules_by_id({"rules": rules})
    definitions = {name: by_id[rid]["means"] for name, rid in model.derived_facts({"rules": rules}).items()
                   if rid in by_id and "means" in by_id[rid]}
    requirements = [r for r in rules if isinstance(r, dict) and r.get("type") == "requirement" and isinstance(r.get("id"), str)]

    def shape(rule, key):
        return semantics._shape(rule.get(key), facts, definitions)

    referenced = {node["rule"] for r in rules if isinstance(r, dict) for node, _ in model.walk({k: v for k, v in r.items() if k != "id"})
                  if isinstance(node.get("rule"), str)}
    cited = {r["id"]: semantics._cited(r) for r in requirements}
    folded, gone = [], set()
    for b in requirements:
        if b.get("exceptions") or (b.get("review") or {}).get("ambiguities") or b["id"] in referenced:
            continue
        for a in requirements:
            if a is b or a["id"] in gone or a.get("modality") != b.get("modality"):
                continue
            requirement = shape(a, "require")
            if not semantics._has_literal(requirement) or canonical(requirement) != canonical(shape(b, "require")) \
                    or canonical(shape(a, "when")) != canonical(shape(b, "when")):
                continue
            if b.get("subject") and not model.related(entities, a.get("subject"), b.get("subject")):
                continue
            own_a, own_b = set(model.primary_elements(a)), set(model.primary_elements(b))
            if not own_a or not own_b or not semantics._cites(cited[b["id"]], a):
                continue
            if own_a & own_b and not own_b <= own_a:
                continue  # they share wording, and the other also has wording of its own: not a plain repetition
            if (own_b <= own_a or semantics._cites(cited[a["id"]], b)) and not a.get("exceptions") and str(b["id"]) < str(a["id"]):
                continue  # each could be the repetition of the other and neither adds anything: the earlier ID stays
            known = {(s.element, s.sentence) for s in model.sources(a.get("src"))}
            added = [s for s in (b.get("src") if isinstance(b.get("src"), list) else [b.get("src")])
                     for parsed in model.sources(s) if (parsed.element, parsed.sentence) not in known]
            a["src"] = [*(a["src"] if isinstance(a.get("src"), list) else [a["src"]]), *copy.deepcopy(added)]
            elements = list(dict.fromkeys(parsed.element for s in added for parsed in model.sources(s)))
            a.setdefault("review", {}).setdefault("notes", []).append(
                f"Candidate {b['id']} restated this requirement from {', '.join(elements) or 'the same sources'} and was folded "
                "into this rule; its sources are listed here.")
            folded.append({"rule": a["id"], "restatement": b["id"], "sources": elements, "candidate": b})
            gone.add(b["id"])
            break
    return [r for r in rules if not (isinstance(r, dict) and r.get("id") in gone)], folded


def synonyms(ruleset: dict, vocabulary: Vocabulary | None = None) -> list[dict]:
    """Different names that may mean the same thing: the same normalised label, symbol or concept. Reported, never merged."""
    out = []
    for kind, declared, extra in (("entity", ruleset.get("entities") or {}, (vocabulary.entities if vocabulary else {})),
                                  ("fact", ruleset.get("facts") or {}, (vocabulary.facts if vocabulary else {}))):
        everything = {**extra, **declared}
        for by in ("label", "symbol", "concept"):
            groups: dict[str, set[str]] = defaultdict(set)
            for name, decl in everything.items():
                if not isinstance(decl, dict):
                    continue
                value = normalise_label(decl.get(by)) if by == "label" else concept_code(decl.get(by)) if by == "concept" else decl.get(by)
                if value:
                    # facts of different entities may share a label ("Höhe") without being synonyms
                    scope = name.split(".", 1)[0] if kind == "fact" and by == "label" else ""
                    groups[f"{scope}\x1f{value}"].add(name)
            for key, names in sorted(groups.items()):
                if len(names) > 1 and names & set(declared):
                    out.append({"kind": kind, "by": by, "value": key.split("\x1f", 1)[1], "names": sorted(names)})
    return out

