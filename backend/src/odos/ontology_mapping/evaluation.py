"""Candidate quality against manually curated expected mappings (used by scripts/evaluate_ontology_mapping.py and the
tests). The earlier frontend name matcher is ported here as the baseline. No network, no model call."""

from __future__ import annotations

import re

from odos.ontology_mapping.matching import suggest_all
from odos.ontology_mapping.parsers import parse_ontology


def _baseline_normalize(s: str) -> list[str]:
    """Port of `normalize` in frontend/src/demo/ontologyMapping.ts (before this change)."""
    s = re.sub(r"([a-zäöü])([A-ZÄÖÜ])", r"\1 \2", s).lower()
    s = s.replace("ä", "ae").replace("ö", "oe").replace("ü", "ue").replace("ß", "ss")
    s = re.sub(r"[^a-z0-9 ]", " ", s)
    return [re.sub(r"(ern|en|er|es|e|s)$", "", w) for w in s.split() if w]


def _baseline_similarity(term: str, label: str) -> float:
    a, b = _baseline_normalize(term), _baseline_normalize(label)
    if "".join(a) == "".join(b):
        return 1.0
    common = len([w for w in a if w in b])
    return 2 * common / (len(a) + len(b)) if common else 0.0


def baseline(definitions: list[dict], ontology) -> dict[str, list[str]]:
    """The frontend's `suggestMappings`: name similarity >= 0.65 against labels; one unique best target or none.
    TerminusDB property labels were the property key."""
    out = {}
    for d in definitions:
        labels = [x for x in [d["term"]["original"], d["term"].get("citationForm") or "", *d["term"].get("aliases", [])] if x]
        ranked = sorted(((max(_baseline_similarity(l, t.label if t.kind != "property" else t.localName.split("/")[-1]) for l in labels), t.id)
                         for t in ontology.terms if t.kind in ("class", "property")), key=lambda x: (-x[0], x[1]))
        ranked = [r for r in ranked if r[0] >= 0.65]
        unique = ranked and (len(ranked) == 1 or ranked[0][0] > ranked[1][0])
        out[d["id"]] = [ranked[0][1]] if unique else []
    return out


def staged(definitions: list[dict], ontology) -> dict[str, list[str]]:
    return {s.definitionId: [c.objectId for c in s.candidates] for s in suggest_all(definitions, ontology)}


def score(predictions: dict[str, list[str]], definitions: list[dict], expected: dict[str, set[str]]) -> dict:
    with_gold = [d for d in definitions if expected.get(d["id"])]
    without = [d for d in definitions if not expected.get(d["id"])]
    proposed = [d for d in definitions if predictions.get(d["id"])]
    top1 = [d for d in proposed if predictions[d["id"]][0] in expected.get(d["id"], set())]
    hit5 = [d for d in with_gold if set(predictions.get(d["id"], [])[:5]) & expected[d["id"]]]
    false = [d for d in without if predictions.get(d["id"])]
    ratio = lambda a, b: round(a / b, 3) if b else None
    return {"definitions": len(definitions), "withExpectedMapping": len(with_gold), "proposed": len(proposed),
            "precisionAt1": ratio(len(top1), len(proposed)), "recallAt1": ratio(len(top1), len(with_gold)),
            "recallAt5": ratio(len(hit5), len(with_gold)), "coverage": ratio(len(proposed), len(definitions)),
            "falseSuggestions": len(false), "falseSuggestionTerms": sorted(d["term"]["original"] for d in false),
            "missedTerms": sorted(d["term"]["original"] for d in with_gold if d not in hit5)}


def evaluate(definitions_doc: dict, ontology_bytes: bytes, gold: dict, filename: str = "ontology.json") -> dict:
    ontology = parse_ontology(ontology_bytes, filename)
    local = {t.id[len(t.namespace):]: t.id for t in ontology.terms}
    unknown = sorted({e for ids in gold["expected"].values() for e in ids if e not in local})
    if unknown:
        raise SystemExit(f"gold names unknown ontology elements: {unknown}")
    definitions = definitions_doc["definitions"]
    expected: dict[str, set[str]] = {}
    for d in definitions:
        ids = gold["expected"].get(d["term"]["original"])
        if ids:
            expected[d["id"]] = {local[e] for e in ids}
    missing_terms = sorted(set(gold["expected"]) - {d["term"]["original"] for d in definitions})
    return {"ontology": {"terms": len(ontology.terms), "format": ontology.format}, "goldTermsNotExtracted": missing_terms,
            "baseline": score(baseline(definitions, ontology), definitions, expected),
            "staged": score(staged(definitions, ontology), definitions, expected)}
