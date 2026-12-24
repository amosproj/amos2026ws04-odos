"""The shared vocabulary of a Rule JSON 3.0 extraction, and the merge of the parts of one run (refinement A).

Parts of a document are extracted in parallel, so no part can see the names another part chooses. Every part is given
the same vocabulary instead: the entities and facts of the job's previous 3.0 rule set and of an optional seed file. It
costs no model request; `Vocabulary.prompt_text` is what is sent and `odos.llm.extraction.runner` reports its size.

`merge` combines the parts into one rule set. It is deterministic and independent of the order in which the parts are
given or finished: every choice is made on content (vocabulary first, then the declaration most parts agree on, then
canonical JSON order), never on position. Everything it does with names is reported:

- the same name declared with a different type, unit, value set, item entity, supertype or concept is a conflict:
  one declaration is kept (by the rule above), every variant is reported, and each rule of a part that declared a losing
  variant gets a review ambiguity (`about: "term"`);
- a fact (or an object, with the kinds between it and the one that differs) whose rules cannot be read with the declaration
  that is kept is another one: it gets a name of its own, `<name>_2` (`_clashes`). So does what a rule would read of another
  kind of object under the same name. No declaration changes what a rule of the previous rule set reads, whether a decision
  depends on it or not;
- names that parts chose for one term become one name (`unify`), unless the texts of the rules tell them apart;
- what a declaration leaves out and another one adds is no conflict: a supertype and further values of an enum are added,
  but never to a declaration that a person's decision depends on (`Vocabulary.fixed`);
- different names that may mean the same (same label, symbol or concept) are reported as possible synonyms only;
- names of the vocabulary are never changed, so IDs stay stable across runs.

`concept` (an ontology IRI) is carried through unchanged and compared like a type: this is where a later ontology
mapping attaches, and nothing here maps or infers concepts."""

from __future__ import annotations

import copy
import functools
import itertools
import json
import re
import unicodedata
from collections import defaultdict
from collections.abc import Callable
from dataclasses import dataclass, field, replace

from odos.llm.extraction.readings import Passage, uninflected, words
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
    texts: str = ""  # what the rules that use the names say (see `unify`)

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
            out.texts = _texts([out.texts, *(ruleset.get("rules") or [])])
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


def _texts(records: list) -> str:
    return "\n".join(dict.fromkeys(t for r in records if (t := r if isinstance(r, str) else str(model.as_dict(r).get("text") or ""))))


# ── merging the parts of a run ────────────────────────────────────────────────────────────────────────────────────────
@dataclass
class Part:
    """One part's answer, already finalized: `order` is its position in the document (used for rule order only).
    `guessed`: the names in `facts` that the answer only reads and the system declared (`recovery.repair_uses`). `renamed`:
    the renamings (`answer_names.Renaming`) that led from the names of the answer to these."""
    key: str
    order: int
    entities: dict
    facts: dict
    scopes: list
    rules: list
    guessed: set[str] = field(default_factory=set)
    renamed: list = field(default_factory=list)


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
    scope_origin: dict = field(default_factory=dict)  # scope ID -> key of a part that proposed it
    implied: list = field(default_factory=list)  # entities the rules use but no part declared: declared by the system
    resolved: list = field(default_factory=list)  # rule references written as the element of a rule of another part
    implied_relations: list = field(default_factory=list)  # relations a rule reads as a path but no part declared
    shared_values: list = field(default_factory=list)  # enums of one term whose value lists were made one list
    relations_as_sets: list = field(default_factory=list)  # relations the rules only count or quantify: collections
    listed_values: list = field(default_factory=list)  # compared values written as the kept enum lists them
    guessed: set = field(default_factory=set)  # facts no part and no vocabulary declared: declared by the system
    renamings: dict = field(default_factory=dict)  # part -> its `Part.renamed`

    def follow(self, suggestion: dict, target: str, part: str | None = None) -> dict:
        """A correction kept for the reviewer in the names of this rule set, for its record `target`, from `part` (default: the
        part that proposed the record)."""
        part = part or (self.scope_origin if suggestion.get("kind") == "scope" else self.origin).get(target)
        record, declared = suggestion["record"], model.as_dict(suggestion.get("declarations"))
        entities, facts = declared.get("entities") or {}, declared.get("facts") or {}
        for names in self.renamings.get(part, ()):
            record = names.rewrite(record, top=True)
            entities = {names.entity(n): names.rewrite(d) for n, d in entities.items()}
            facts = {names.fact(n): names.rewrite(d) for n, d in facts.items()}
        return {**suggestion, "target": target, "record": {**record, "id": target}, "declarations": {"entities": entities, "facts": facts}}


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
    the others add without contradicting it (where the term is defined, the supertype of an entity). One that is `fixed`
    neither gives way nor gains anything."""
    meanings = {part: _semantic(decl, keys) for part, decl in sorted(variants.items())}
    usable = any(not no_unit(decl) for decl in variants.values())
    given = None if usable and no_unit(vocabulary.get(name)) and not fixed else vocabulary.get(name)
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


def resolve_element_references(rules: list, entities: dict | None = None, facts: dict | None = None, known: list | None = None) -> list[dict]:
    """Rule references across parts. A part cannot know the IDs of rules another part extracts, nor their subjects:

    * it names a provision outside its target by its element ID (`{"rule": "doc/c-7/c-7_1/c-7_1_1", "is": …}`, also in
      `references`). The reference is resolved to the one requirement whose primary source is that element;
    * its `for` may stop one relation short of that rule's subject (`durchgang.umwehrung` where the rule is about the
      `plattformkante` of the guard). The path is extended when exactly one declared relation leads from where it
      stops to that subject.

    `known`: rules they may also mean, which stay as they are. Anything else stays as written and is reported by the
    validator (`unknown_rule`, `rule_ref_subject`): which rule or which object is meant is then a person's decision."""
    entities, facts = entities or {}, facts or {}
    by_id = {r.get("id"): r for r in [*(known or []), *rules] if isinstance(r, dict)}
    by_element: dict[str, list[str]] = defaultdict(list)
    for rule in [*(known or []), *rules]:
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
            if written not in by_id and len(targets) == 1:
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


def _is_link(decl) -> bool:
    """Whether a fact leads to other objects: a relation (to one) or a collection (of several)."""
    return isinstance(decl, dict) and decl.get("type") in ("relation", "collection") and isinstance(decl.get("items"), str)


def _group_by_label(declared: dict[str, dict[str, dict]]) -> list[tuple[str, set[str]]]:
    """The names with one label. Of what leads to the same objects also the ending may differ (its "Tür", its "Türen")."""
    groups: dict[tuple, dict[str, str]] = defaultdict(dict)
    for name, by_part in declared.items():
        labels = {normalise_label(d.get("label")) for d in by_part.values() if isinstance(d, dict)} - {""}
        if len(labels) == 1:
            label, leads = labels.pop(), {(d["type"], d["items"]) if _is_link(d) else () for d in by_part.values()}
            groups[(*leads, *map(uninflected, label.split())) if len(leads) == 1 and leads != {()} else (label,)][name] = label
    return sorted((min(names.values()), set(names)) for names in groups.values() if len(names) > 1)


def _one_term(names: set[str], label: str, texts: Passage) -> bool:
    """Whether names with one label are names of one term. A label may be general ("dimension" of the height and of the
    width): two names are apart where each of them has a word of the texts that neither the label nor the other name has."""
    def own(name: str, other: str) -> bool:
        known = _passage(f"{label} {other.split('.', 1)[-1].replace('_', ' ')}")
        return any(texts.has(w) and not known.has(w) for w in words(name.split(".", 1)[-1]))
    return not any(own(a, b) and own(b, a) for a, b in itertools.combinations(sorted(names), 2))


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


@functools.lru_cache(maxsize=4096)
def _passage(text: str) -> Passage:
    return Passage(text, None)


VOCABULARY = "(vocabulary)"


def unify(parts: list[Part], vocabulary: Vocabulary) -> tuple[list[Part], list[dict]]:
    """Make the names that parts chose for one term of the document one name (refinement of A).

    Parts extracted in parallel may name the same term differently (`modelltreppe`, `model_stair`, both labelled
    "Modelltreppe"). Names are unified only when the term is the same, i.e. the normalised `label` is identical, the
    texts of the rules do not tell the names apart (`_one_term`), and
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
    texts = _passage(_texts([vocabulary.texts, *(r for p in parts for r in p.rules)]))
    entities: dict[str, dict[str, dict]] = defaultdict(dict)
    for part in parts:
        for name, decl in part.entities.items():
            entities[name][part.key] = decl
    for name, decl in vocabulary.entities.items():
        entities[name].setdefault(VOCABULARY, decl)
    entity_map: dict[str, str] = {}
    candidates = []
    for label, names in _group_by_label(entities):
        keep = _canonical_name(names, vocabulary.entities, entities, termed)
        if keep and _one_term(names, label, texts):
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
        for label, names in _group_by_label(declared):
            meanings = {canonical(_semantic(d, FACT_KEYS)) for n in names for d in declared[n].values() if isinstance(d, dict)}
            keep = _canonical_name(names, vocabulary.facts, declared, termed) if len(meanings) == 1 else None
            if keep and _one_term(names, label, texts):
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
        after = Renaming(entity_map, fact_map, kinds, {**declared_by[VOCABULARY], **declared_by[part.key]}, own={renaming.fact(n) for n in part.facts})
        new_entities: dict = {}
        for name, decl in sorted(part.entities.items()):
            new_entities.setdefault(after.entity(name), after.rewrite(decl))
        new_facts: dict = {}
        for name, decl in sorted(part.facts.items()):
            new_facts.setdefault(after.fact(name), after.rewrite(decl))
        out.append(Part(part.key, part.order, new_entities, new_facts, [after.rewrite(s, top=True) for s in part.scopes],
                        [after.rewrite(r, top=True) for r in part.rules], {after.fact(n) for n in part.guessed}, [*part.renamed, after]))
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
    """The values of several lists, each once (1 and "1" are one), in the order given and, where the first list has only
    text or only numbers, written like its values: a list of both compares with nothing."""
    by_text: dict[str, object] = {}
    form = {isinstance(v, str) for v in lists[0]} if lists else set()
    for value in (v for values in lists for v in values):
        text = value_text(value)
        by_text.setdefault(text, text if form == {True} else int(text) if form == {False} and re.fullmatch(r"-?[1-9][0-9]*|0", text) else value)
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


def _inherited(part: Part, vocabulary: Vocabulary) -> Part:
    """The part without the facts that the vocabulary declares in the same way for a supertype (`box.mass` of a box that is
    a component with `component.mass`): declared once more, a rule that reads the inherited fact would read another one. A
    definition of such a fact defines the inherited one."""
    from odos.llm.extraction.answer_names import Renaming

    above = {}
    for name, decl in part.facts.items():
        owner, _, prop = name.partition(".")
        known = model.fact_of(vocabulary.entities, vocabulary.facts, owner, prop) if name not in vocabulary.facts and isinstance(decl, dict) else None
        if known and known != name and _semantic(vocabulary.facts[known], FACT_KEYS) == _semantic(decl, FACT_KEYS):
            above[name] = known
    if not above:
        return part
    out = replace(part, facts={n: d for n, d in part.facts.items() if n not in above})
    defined = {name: above[name] for r in part.rules if isinstance(r, dict) and isinstance(name := r.get("defines"), str) and name in above}
    if not defined:
        return out
    names = Renaming({}, defined, {**vocabulary.entities, **part.entities}, {**vocabulary.facts, **out.facts})
    return replace(out, rules=[names.rewrite(r, top=True) for r in out.rules], scopes=[names.rewrite(s, top=True) for s in out.scopes],
                   renamed=[*out.renamed, names])


def _without_second_links(parts: list[Part], vocabulary: Vocabulary) -> list[Part]:
    """The parts without the relations and collections that no record names, where the vocabulary links the same two kinds of
    objects already: a record reads through that one what it reads without naming the way. With two of them it is open through
    which one the rules of the previous rule set read."""
    def between(facts: dict) -> dict[str, frozenset]:
        return {n: frozenset((n.split(".", 1)[0], d["items"])) for n, d in facts.items() if _is_link(d)}

    known = set(between(vocabulary.facts).values())
    records = [r for p in parts for r in [*p.rules, *p.scopes] if isinstance(r, dict)]
    named = {step for r in records for n, _ in model.walk(r) for k in ("fact", "over", "for", "defines") if isinstance(n.get(k), str) for step in n[k].split(".")[1:]}
    second = {n for p in parts for n, kinds in between(p.facts).items() if n not in vocabulary.facts and kinds in known and n.split(".", 1)[1] not in named}
    if not second:
        return parts
    entities, facts = dict(vocabulary.entities), dict(vocabulary.facts)
    for part in parts:
        entities, facts = {**part.entities, **entities}, {**part.facts, **facts}
    rules, scopes = [r for r in records if "type" in r], [s for s in records if "type" not in s]
    owners = [{n.split(".", 1)[0] for n in model.facts_used(model.stated(r)) if n.count(".") == 1} for r in rules]

    def ways(name: str | None) -> list[bool]:
        """What each rule can read, and which scopes reach it, without this one."""
        declared = {"entities": entities, "facts": {n: d for n, d in facts.items() if n != name}}
        return [bool(model.implied_link(declared, r.get("subject"), o)) for r, others in zip(rules, owners) for o in sorted(others)] \
            + [bool(model.scope_relation(declared, r, s)) for r in rules for s in scopes]

    for name in sorted(second):
        if ways(name) == ways(None):
            del facts[name]
    return [replace(p, facts={n: d for n, d in p.facts.items() if n in facts}) for p in parts]


def _views(part: Part, vocabulary: Vocabulary) -> list[tuple[dict, dict, Callable]]:
    """The declarations the records of a part can be read with, and their reader: its own ones, or also those of the
    vocabulary, for a record that reads what the part does not declare."""
    from odos.rule_json.validate import reader

    both = {**vocabulary.entities, **part.entities}, {**vocabulary.facts, **part.facts}
    return [(entities, facts, reader(entities, facts, part.rules)) for entities, facts in ((part.entities, part.facts), both)]


def _as_read(record: dict, views: list) -> tuple[int, frozenset, frozenset]:
    """The view a record makes sense with (its own part's, unless the other one is better), the facts it reads there and
    what is wrong with it."""
    return min(((n, *read(record)) for n, (_, _, read) in enumerate(views)), key=lambda v: (len(v[2]), v[0]))


def _other_kinds(part: Part, merged: Merged, line: list[str]) -> set[str]:
    """Those of a line of supertypes (nearest first) that are a kind of something else in `merged`, and those before them, which
    are kinds of them."""
    line = [e for e in line if e in part.entities]
    other = [n for n, e in enumerate(line, 1) if model.as_dict(part.entities[e]).get("is") != model.as_dict(merged.entities.get(e)).get("is")]
    return set(line[:max(other, default=0)])


def _clashes(parts: list[Part], pairs: list[tuple[str, dict, dict]], vocabulary: Vocabulary, merged: Merged,
             kept: list[dict]) -> dict[str, tuple[set[str], set[str]]]:
    """The objects and facts of each part that need a name of their own. Those of a record that is valid with the declarations
    of its part and not with those that were kept: as few as make it valid again, first the facts (a length where the kept
    declaration says yes or no, the values of another scale), else also the objects (kinds of something else). And those that
    now stand where a record of the previous rule set (`kept`) reads another fact, or behind the one of a subtype that means
    something else. `pairs`: (part, its record, the record in `merged`). Every record is tried with the merged declarations as
    they are in the end, whatever led to them."""
    from odos.rule_json.review import ways
    from odos.rule_json.validate import reader

    found: dict[str, tuple[set[str], set[str]]] = defaultdict(lambda: (set(), set()))
    rules = [*(r for r in kept if "type" in r), *merged.rules]
    now, before = reader(merged.entities, merged.facts, rules), reader(vocabulary.entities, vocabulary.facts, rules)
    for record in kept:
        (read, wrong), (reads, invalid) = before(record), now(record)
        if read - reads or invalid - wrong:
            for part in parts:
                found[part.key][1].update(n for n in reads - read if n in part.facts and n not in vocabulary.facts)
    for part in parts:
        views = _views(part, vocabulary)
        inherited = {n: own for n, d in merged.facts.items() if n not in part.facts and (own := model.fact_of(merged.entities, part.facts, *n.split(".", 1)))
                     and _semantic(d, FACT_KEYS) != _semantic(part.facts[own], FACT_KEYS)}
        for record, reads, invalid in [(record, *now(final)) for key, record, final in pairs if key == part.key]:
            if not invalid and inherited.keys().isdisjoint(reads):
                continue
            n, read, wrong = _as_read(record, views)
            entities, facts, _ = views[n]
            found[part.key][1].update({inherited[n] for n in reads - read if n in inherited} & read)
            if not invalid - wrong:
                continue
            # also a relation or collection it reads through without naming it, and a fact that a new fact of a subtype hides
            needed = read | ways(record.get("subject"), read, entities, facts)
            own_facts = {n for n in needed if n in part.facts}
            about = {record.get("subject"), *(n.split(".", 1)[0] for n in read), *(model.as_dict(facts.get(n)).get("items") for n in read)}
            other_kinds = set().union(*(_other_kinds(part, merged, model.lineage(entities, o)) for o in about))
            alone = replace(part, rules=[record] if "type" in record else [], scopes=[] if "type" in record else [record], facts={n: part.facts[n] for n in own_facts})
            known = replace(vocabulary, facts={n: vocabulary.facts[n] for n in needed if n in vocabulary.facts})

            def valid(own_entities: set[str], own_facts: set[str]) -> bool:
                one = _with_own_names(alone, {e: f"{e}_0" for e in own_entities}, {n: f"{n}_0" for n in own_facts}, known, merged)
                declared = {**one.entities, **merged.entities}, {**one.facts, **merged.facts}
                listed_values(one.rules, one.scopes, *declared)
                return not reader(*declared, merged.rules)([*one.rules, *one.scopes][0])[1] - wrong

            for own_entities in (set(), other_kinds):
                if (own_entities or own_facts) and valid(own_entities, own_facts):
                    for some in (own_entities, own_facts):
                        for name in sorted(some):
                            some.discard(name)
                            if not valid(own_entities, own_facts):
                                some.add(name)
                    found[part.key][0].update(own_entities)
                    found[part.key][1].update(own_facts)
                    break
    return {key: names for key, names in found.items() if any(names)}


def _named_apart(parts: list[Part], clashes: dict[str, tuple[set[str], set[str]]], vocabulary: Vocabulary, merged: Merged,
                 conflicts: list) -> list[Part]:
    """The parts with a name of its own, `<name>_2`, for every object and fact in `clashes`: one name for the parts that declare
    it in the same way, also where an earlier run already gave it. Supertypes come first, and the objects before the facts: what
    they are called now is a part of what the others are."""
    from odos.llm.extraction.answer_names import Renaming

    own: dict[str, tuple[dict[str, str], dict[str, str]]] = defaultdict(lambda: ({}, {}))
    for which, kind, keys in ((0, "entity", ENTITY_KEYS), (1, "fact", FACT_KEYS)):
        def declared(source) -> dict:
            return source.entities if kind == "entity" else source.facts

        taken = {n: (canonical(_semantic(d, keys)), normalise_label(d.get("label")))
                 for source in (vocabulary, merged, *parts) for n, d in declared(source).items() if isinstance(d, dict)}
        levels: dict[int, list[tuple[Part, str]]] = defaultdict(list)
        for part in parts:
            for name in clashes.get(part.key, (set(), set()))[which]:
                levels[len(model.lineage(part.entities, name)) if kind == "entity" else 0].append((part, name))
        for _, level in sorted(levels.items()):
            wanted: dict[tuple[str, str, str], list[Part]] = defaultdict(list)
            for part, name in level:
                decl = Renaming(own[part.key][0], {}).rewrite(declared(part)[name])
                wanted[name, canonical(_semantic(decl, keys)), normalise_label(decl.get("label"))].append(part)
            for (name, said, label), users in sorted(wanted.items(), key=lambda w: w[0]):
                theirs = {n for p in users for n in declared(p)}  # a `<name>_2` of the part itself is yet another one
                new = next(n for n in (f"{name}_{i}" for i in range(2, len(taken) + 3)) if n not in taken or taken[n] == (said, label) and n not in theirs)
                taken[new] = said, label
                other, meaning = json.loads(said), _semantic(model.as_dict(declared(merged).get(name)), keys)
                conflicts.append({"kind": kind, "name": name, "fields": sorted(k for k in keys if other.get(k) != meaning.get(k)), "kept": meaning,
                                  "reason": "own name", "variants": [{"declaration": other, "parts": sorted(p.key for p in users), "name": new}]})
                for part in users:
                    own[part.key][which][name] = new
    return [_with_own_names(p, *own[p.key], vocabulary, merged) if p.key in own else p for p in parts]


def _with_own_names(part: Part, entity_map: dict[str, str], fact_map: dict[str, str], vocabulary: Vocabulary, merged: Merged) -> Part:
    """The part with these names for its objects and facts (a fact follows its object), and an open point on each rule that
    reads one."""
    from odos.llm.extraction.answer_names import Renaming

    first, views = Renaming(entity_map, {}), _views(part, vocabulary)
    entities, facts, _ = views[1]
    known = set().union(set(), *(read for n, read, _ in (_as_read(r, views) for r in [*part.rules, *part.scopes]) if n))  # not of the part alone
    moved = {n: d for n, d in facts.items() if n in part.facts or n in known and n.split(".", 1)[0] in entity_map}
    fact_map = {first.fact(n): first.fact(new) if new.split(".", 1)[0] in entity_map else new for n, new in fact_map.items()}
    own_entities = {entity_map.get(n, n): first.rewrite(d) for n, d in part.entities.items()}
    own_facts = {fact_map.get(first.fact(n), first.fact(n)): first.rewrite(d) for n, d in moved.items()}
    names = [Renaming(entity_map, fact_map, {entity_map.get(n, n): first.rewrite(d) for n, d in e.items()},
                      {**{first.fact(n): first.rewrite(d) for n, d in f.items()}, **own_facts}) for e, f, _ in views]
    rules = []
    for before in part.rules:
        view, read, _ = _as_read(before, views)
        rule = names[view].rewrite(before, top=True)
        rules.append(rule)
        used = read | {before.get("defines")}
        for name in sorted(n for n in used if isinstance(n, str) and first.fact(n) in fact_map):
            open_point(rule, f"{name} is declared in another way in this rule set, and this rule cannot be read with that declaration. "
                             f"The fact it means is kept as {names[view].fact(name)}. Check whether both are the same: then one of them is enough.")
        about = {before.get("subject"), before.get("defines"), *(n.split(".", 1)[0] for n in used if isinstance(n, str))}
        for name in sorted(n for n in about if n in entity_map):
            here, there = (model.as_dict(d.get(name)).get("is") or "nothing else" for d in (entities, merged.entities))
            open_point(rule, f"This rule needs {name} to be a kind of {here}, and this rule set declares it as a kind of {there}. The object it "
                             f"means is kept as {entity_map[name]}. Check whether both are the same: then one of them is enough.")
    return replace(part, entities=own_entities, facts=own_facts, rules=rules,
                   scopes=[names[_as_read(s, views)[0]].rewrite(s, top=True) for s in part.scopes],
                   guessed={fact_map.get(first.fact(n), first.fact(n)) for n in part.guessed}, renamed=[*part.renamed, names[1]])


def merge(parts: list[Part], vocabulary: Vocabulary | None = None, kept: list[dict] | None = None, again: bool = False) -> Merged:
    """See the module docstring. `kept`: rules and scopes of the previous rule set that stay as they are, word for word: they
    are not part of the result, but no declaration may change what they read. `again`: the parts come from an earlier merge
    with this vocabulary. What `unify` left apart there stays apart: with fewer rules at hand it could decide otherwise."""
    vocabulary = vocabulary or Vocabulary()
    parts = sorted(parts, key=lambda p: (p.order, p.key))
    parts, unified = (parts, []) if again else unify(parts, vocabulary)
    parts, vocabulary = _declared_goes_first(parts, vocabulary)
    parts, vocabulary, one_scale = _one_scale(_without_second_links(parts, vocabulary), vocabulary)
    own_names: list[dict] = []
    merged, pairs = _combined(parts, vocabulary)
    for _ in range(sum(len(p.entities) + len(p.facts) for p in parts)):  # every turn gives one of them at least a name of its own
        if not (clashes := _clashes(parts, pairs, vocabulary, merged, kept or [])):
            break
        parts = _named_apart(parts, clashes, vocabulary, merged, own_names)
        merged, pairs = _combined(parts, vocabulary)
    return replace(merged, unified=unified, conflicts=own_names + merged.conflicts, shared_values=one_scale + merged.shared_values)


def _combined(parts: list[Part], vocabulary: Vocabulary) -> tuple[Merged, list[tuple[str, dict, dict]]]:
    """The parts as one rule set, one declaration for each name, and (part, its record, the record in the rule set)."""
    given, parts = parts, [_inherited(p, vocabulary) for p in parts]
    renamed: list[dict] = []
    conflicts: list[dict] = []
    pairs: list[tuple[str, dict, dict]] = []

    # IDs first: a rule or scope ID that two parts use for different content is made unique (references follow)
    rule_map = _unique_ids([(p.key, r) for p in parts for r in p.rules if isinstance(r, dict)], "rule", renamed)
    scope_map = _unique_scopes(parts, renamed)
    rules_out, scopes_out, seen_scopes, scope_origin = [], [], {}, {}
    rule_part: dict[int, str] = {}
    for full, part in zip(given, parts):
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
        pairs += zip([part.key] * len(rules), (r for r in full.rules if isinstance(r, dict)), rules)
        for own, renamed_scope in zip(full.scopes, part.scopes):
            if not isinstance(own, dict):
                continue
            scope = copy.deepcopy(renamed_scope)
            scope["id"] = scope_map.get(part.key, {}).get(scope.get("id"), scope.get("id"))
            if (key := canonical(scope)) not in seen_scopes:
                seen_scopes[key] = scope
                scope_origin[scope["id"]] = part.key
                scopes_out.append(scope)
            pairs.append((part.key, own, seen_scopes[key]))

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

    # vocabulary declarations that a rule uses or defines without declaring them
    from odos.rule_json.review import read_facts
    from_vocabulary = []
    probe = {"entities": {**vocabulary.entities, **entities}, "facts": {**vocabulary.facts, **facts}}
    used = {r["defines"] for r in rules_out if isinstance(r.get("defines"), str)}.union(*(read_facts(model.stated(r), probe) for r in rules_out))
    used |= set().union(set(), *(read_facts(s, probe) for s in scopes_out))
    used |= {n for name in used if name.count(".") == 1 and (n := model.fact_of(probe["entities"], probe["facts"], *name.split(".")))}  # inherited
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
    shared_values = _share_enum_values(facts, vocabulary.fixed)
    listed = listed_values(rules_out, scopes_out, entities, facts)

    # a rule of a part whose declaration lost a conflict needs review
    for rule in rules_out:
        part = rule_part[id(rule)]
        names = {f"fact:{f}" for f in read_facts(model.stated(rule), probe)}
        names |= {f"entity:{e}" for e in model.lineage(entities, rule.get("subject"))}
        for key in sorted(n for n in names if part in losers.get(n, ())):
            kind, name = key.split(":", 1)
            conflict = next(c for c in conflicts if c["kind"] == kind and c["name"] == name)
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
                  origin={r.get("id"): rule_part[id(r)] for r in rules_out if isinstance(r.get("id"), str)}, scope_origin=scope_origin,
                  renamings={p.key: p.renamed for p in parts if p.renamed},
                  implied=implied, resolved=resolved, implied_relations=implied_relations, shared_values=shared_values,
                  relations_as_sets=sets, listed_values=listed, guessed=guessed), pairs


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
                facts[n] = {**facts[n], "values": _all_values([facts[n]["values"], missing[n]])}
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

