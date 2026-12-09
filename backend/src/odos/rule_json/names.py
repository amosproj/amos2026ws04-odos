"""Identifiers of a model's Rule JSON 3.0 answer in ASCII, before the answer is checked against the schema.

Names (`entities`, `facts`, `subject`, `{"fact"}`, `over`, `for`, `defines`, node `id`s) must be ASCII snake_case.
A model sometimes keeps the letters of the document's own term (`flügel`, `öffnung.auch_personendurchgang`); the
schema then rejects every rule that uses the name, although nothing about its logic is wrong. `normalise` writes such a
name in ASCII the way the prompt asks for it (ä → ae, ö → oe, ü → ue, ß → ss, other accents dropped, any other
character → `_`) and rewrites every reference to it in the same answer, so declarations and uses stay consistent.
Labels and texts are never touched: they keep the document's wording.

Nothing is guessed. A name is only rewritten when it is not valid as it stands; when two declarations of one answer
would end up with the same name but declare different things (a collision), neither is rewritten and the rules that
use them are rejected as before, with the collision in the part's report. Rule and scope IDs are handled alike."""

from __future__ import annotations

import copy
import re
import unicodedata
from collections import defaultdict

NAME = re.compile(r"[a-z][a-z0-9_]*\Z")
ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.:/-]*\Z")
FOLD = str.maketrans({"ä": "ae", "ö": "oe", "ü": "ue", "Ä": "Ae", "Ö": "Oe", "Ü": "Ue", "ß": "ss", "ẞ": "SS"})


def ascii_text(text: str) -> str:
    """`text` without non-ASCII letters: German umlauts and ß written out, other accents dropped."""
    text = unicodedata.normalize("NFKC", text).translate(FOLD)
    return "".join(c for c in unicodedata.normalize("NFKD", text) if not unicodedata.combining(c))


def ascii_name(name: str) -> str:
    """`name` as a valid snake_case name, unchanged if it is one; "" if none results (e.g. it starts with a digit)."""
    if NAME.match(name):
        return name
    text = re.sub(r"_+", "_", re.sub(r"[^a-z0-9_]+", "_", ascii_text(name).lower())).strip("_")
    return text if NAME.match(text) else ""


def ascii_id(identifier: str) -> str:
    if ID.match(identifier):
        return identifier
    text = re.sub(r"[^A-Za-z0-9_.:/-]+", "-", ascii_text(identifier)).strip("-")
    return text if ID.match(text) else ""


def _canonical(value) -> str:
    import json
    return json.dumps(value, sort_keys=True, ensure_ascii=False)


def _rename(declared: dict, convert) -> tuple[dict[str, str], list[dict]]:
    """old -> new for the declared names that are not valid, unless two different declarations would share a name."""
    by_target: dict[str, list[str]] = defaultdict(list)
    for name in declared:
        by_target[convert(name) or name].append(name)
    mapping, collisions = {}, []
    for new, names in sorted(by_target.items()):
        changing = [n for n in names if n != new]
        if not changing:
            continue
        if len({_canonical(declared[n]) for n in names}) == 1:
            mapping.update({n: new for n in changing})
        else:
            collisions.append({"names": sorted(names), "to": new})
    return mapping, collisions


class Renaming:
    """Explicit renaming (old -> new) of entities and facts; a fact of a renamed entity follows its entity."""

    def __init__(self, entity_map: dict[str, str], fact_map: dict[str, str]):
        self.entity_map, self.fact_map = entity_map, fact_map

    def entity(self, name: str) -> str:
        return self.entity_map.get(name, name)

    def fact(self, name: str) -> str:
        """The entity renamed first, then the fact (`fact_map` is keyed by names after the entity renaming)."""
        if name.startswith("$"):
            return name
        head, *rest = name.split(".")
        moved = ".".join([self.entity(head), *rest])
        return self.fact_map.get(moved, moved)

    def rewrite(self, node, top: bool = False):
        return _rewrite(self, node, top)


class _Names:
    def __init__(self, entities: dict, facts: dict):
        self.entities, self.facts = entities, facts
        self.entity_map, entity_collisions = _rename(entities, ascii_name)
        self.blocked = {n for c in entity_collisions for n in c["names"]}
        self.fact_map, fact_collisions = _rename(facts, self._fact_name)
        self.blocked_facts = {n for c in fact_collisions for n in c["names"]}
        self.collisions = [{"kind": "entity", **c} for c in entity_collisions] + [{"kind": "fact", **c} for c in fact_collisions]

    def entity(self, name: str) -> str:
        if name in self.blocked:
            return name
        return self.entity_map.get(name) or (name if name in self.entities else ascii_name(name) or name)

    def _fact_name(self, name: str) -> str:
        head, *rest = name.split(".")
        return ".".join([self.entity(head), *[(ascii_name(s) or s) for s in rest]])

    def fact(self, name: str) -> str:
        if name.startswith("$"):
            head, *rest = name[1:].split(".")
            return ".".join(["$" + (ascii_name(head) or head), *[(ascii_name(s) or s) for s in rest]])
        if name in self.blocked_facts:
            return name
        return self.fact_map.get(name) or (name if name in self.facts else self._fact_name(name))

    def rewrite(self, node, top: bool = False):
        return _rewrite(self, node, top)


def _rewrite(names, node, top: bool = False):
    """`node` (a rule, scope or declaration) with every name position rewritten by `names` (`entity`, `fact`)."""
    if isinstance(node, list):
        return [_rewrite(names, x) for x in node]
    if not isinstance(node, dict):
        return node
    out = {}
    for key, value in node.items():
        if isinstance(value, str):
            if key in ("fact", "over") or (key == "for" and "rule" in node):
                value = names.fact(value)
            elif key == "as" and value.startswith("$"):
                value = "$" + (ascii_name(value[1:]) or value[1:])
            elif key in ("subject", "items") or (key == "is" and "rule" not in node):
                value = names.entity(value)
            elif key == "defines":
                value = names.fact(value) if "." in value else names.entity(value)
            elif key == "rule" or (key == "id" and top):
                value = ascii_id(value) or value
            elif key in ("id", "node"):
                value = ascii_name(value) or value
        elif key == "scopes" and top and isinstance(value, list):
            value = [ascii_id(v) or v if isinstance(v, str) else v for v in value]
        elif key not in ("src", "text", "title", "values", "table"):
            value = _rewrite(names, value)
        out[key] = value
    return out


def normalise(data: dict, rules: list) -> tuple[dict, list, dict]:
    """The answer (`data`: entities, facts, scopes; `rules`) with its names in ASCII, and what was changed:
    {"renamed": [{"kind", "from", "to"}], "collisions": [{"kind", "names", "to"}]}."""
    entities = data.get("entities") if isinstance(data.get("entities"), dict) else {}
    facts = data.get("facts") if isinstance(data.get("facts"), dict) else {}
    names = _Names(entities, facts)
    out = dict(data)
    if entities:
        out["entities"] = {names.entity(k): names.rewrite(v) for k, v in entities.items()}
    if facts:
        out["facts"] = {names.fact(k): names.rewrite(v) for k, v in facts.items()}
    if isinstance(data.get("scopes"), list):
        out["scopes"] = [names.rewrite(s, top=True) for s in data["scopes"]]
    new_rules = [names.rewrite(r, top=True) if isinstance(r, dict) else copy.deepcopy(r) for r in rules]
    renamed = [{"kind": "entity", "from": a, "to": b} for a, b in sorted(names.entity_map.items())]
    renamed += [{"kind": "fact", "from": a, "to": b} for a, b in sorted(names.fact_map.items())]
    changed_refs = sum(_canonical(a) != _canonical(b) for a, b in zip(rules, new_rules))
    return out, new_rules, {"renamed": renamed, "collisions": names.collisions, "rulesRewritten": changed_refs}
