"""Compare Rule JSON 3.0 rule sets of the same scope extracted with and without ontology context (offline, no model call).

Usage: python scripts/compare_extraction_variants.py ONTOLOGY RULES_A [RULES_A2 ...] -- RULES_B [RULES_B2 ...]

ONTOLOGY is the uploaded ontology file; each side is one or more runs of one variant (repeats show the model's own
variation, which a difference between the variants has to exceed). Names differ between runs, so every measure is
independent of them:
- legal fidelity, per cited element: rules by type, the quantity literals (value and unit) the rules use, and the cited
  sentences. A threshold or a sentence that one variant has in every run and the other in none is reported;
- structure: relation and collection facts, facts read over a relation, aggregates;
- ontology leakage: ontology identifiers (IRI, CURIE) in what the model wrote (entities, facts, scopes, rules; not the
  `concept` a reviewed mapping set, not the run record), entity or fact names that are ontology class or property names,
  and `concept` values the runner removed from the model's answer.

It decides nothing: a reviewer reads the differences. See Documentation/ontology-alignment-after-extraction.md section 12.
"""

from __future__ import annotations

import json
import sys
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from odos.ontology_mapping.store import parse  # noqa: E402

AGGREGATES = {"count", "sum", "all", "any", "none", "min", "max"}


def _walk(node, visit):
    visit(node)
    if isinstance(node, dict):
        for value in node.values():
            _walk(value, visit)
    elif isinstance(node, list):
        for value in node:
            _walk(value, visit)


def _sources(src) -> list[dict]:
    """`src` as the schema allows it: an element ID, a source object or a list of either."""
    items = src if isinstance(src, list) else [src] if src else []
    return [{"element": i} if isinstance(i, str) else i for i in items if isinstance(i, (str, dict))]


def profile(rules: dict) -> dict:
    by_element: dict[str, dict] = {}
    aggregates = 0
    for rule in rules.get("rules", []):
        sources = _sources(rule.get("src"))
        elements = sorted({s["element"] for s in sources if s.get("element") and s.get("role", "primary") == "primary"}) or ["?"]
        quantities, sentences = set(), {s["sentence"] for s in sources if s.get("sentence")}
        found = {"aggregates": 0}

        def visit(node):
            if isinstance(node, dict):
                if "value" in node and "unit" in node and isinstance(node["value"], (int, float)):
                    quantities.add((float(node["value"]), node["unit"]))
                if node.get("op") in AGGREGATES and "over" in node:
                    found["aggregates"] += 1
        _walk({k: v for k, v in rule.items() if k not in ("src", "reading")}, visit)
        aggregates += found["aggregates"]
        for element in elements:
            slot = by_element.setdefault(element, {"types": Counter(), "quantities": set(), "sentences": set()})
            slot["types"][rule.get("type")] += 1
            slot["quantities"] |= quantities
            slot["sentences"] |= sentences
    facts = rules.get("facts", {})
    # what the model wrote: without the run record and without `concept`, which only a reviewed mapping sets
    authored = {k: rules.get(k) for k in ("entities", "facts", "scopes", "rules")}
    authored["entities"] = {n: {k: v for k, v in e.items() if k != "concept"} for n, e in (authored["entities"] or {}).items()}
    authored["facts"] = {n: {k: v for k, v in f.items() if k != "concept"} for n, f in facts.items()}
    text = json.dumps(authored, ensure_ascii=False)
    return {"elements": by_element, "facts": len(facts), "entities": len(rules.get("entities", {})),
            "relations": sum(f.get("type") in ("relation", "collection") for f in facts.values()),
            "overRelation": sum(name.count(".") >= 2 for name in facts), "aggregates": aggregates,
            "conceptsRemoved": len(((rules.get("_generation") or {}).get("notes") or {}).get("conceptsRemoved", [])),
            "text": text, "names": [*rules.get("entities", {}), *facts]}


def leakage(p: dict, ontology) -> dict:
    iris = sorted({t.id for t in ontology.terms if t.id in p["text"]} | {t.curie for t in ontology.terms if t.curie and t.curie in p["text"]})
    local = {t.localName.rsplit("/", 1)[-1].lower() for t in ontology.terms if t.kind in ("class", "property", "concept")}
    names = sorted({n for n in p["names"] if n.rsplit(".", 1)[-1].lower() in local})
    return {"identifiers": iris, "ontologyNames": names, "conceptsRemoved": p["conceptsRemoved"]}


def consistent(profiles: list[dict], key: str) -> dict[str, set]:
    """Per element: the items every run of a variant has."""
    out: dict[str, set] = {}
    for element in set().union(*(p["elements"] for p in profiles)):
        sets = [p["elements"].get(element, {}).get(key, set()) for p in profiles]
        out[element] = set.intersection(*map(set, sets)) if sets else set()
    return out


def ever(profiles: list[dict], key: str) -> dict[str, set]:
    out: dict[str, set] = {}
    for p in profiles:
        for element, slot in p["elements"].items():
            out.setdefault(element, set()).update(slot[key])
    return out


def compare(ontology, a: list[dict], b: list[dict]) -> dict:
    result: dict = {"structure": {}, "leakage": {}, "onlyA": {}, "onlyB": {}}
    for label, runs in (("A", a), ("B", b)):
        result["structure"][label] = [{k: p[k] for k in ("entities", "facts", "relations", "overRelation", "aggregates")} for p in runs]
        result["leakage"][label] = [leakage(p, ontology) for p in runs]
    for key in ("quantities", "sentences"):
        always_a, always_b, ever_a, ever_b = consistent(a, key), consistent(b, key), ever(a, key), ever(b, key)
        for element in sorted(set(always_a) | set(always_b)):
            only_a = always_a.get(element, set()) - ever_b.get(element, set())
            only_b = always_b.get(element, set()) - ever_a.get(element, set())
            if only_a:
                result["onlyA"].setdefault(element, {})[key] = sorted(map(str, only_a))
            if only_b:
                result["onlyB"].setdefault(element, {})[key] = sorted(map(str, only_b))
    return result


def main(argv: list[str]) -> int:
    if "--" not in argv or len(argv) < 4:
        print(__doc__)
        return 2
    split = argv.index("--")
    ontology_path, side_a, side_b = Path(argv[0]), argv[1:split], argv[split + 1:]
    ontology = parse(ontology_path.read_bytes(), ontology_path.name)
    load = lambda paths: [profile(json.loads(Path(p).read_text(encoding="utf-8"))) for p in paths]
    print(json.dumps(compare(ontology, load(side_a), load(side_b)), ensure_ascii=False, indent=1, default=sorted))
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
