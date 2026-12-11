"""Benchmark metrics: a generated proposal compared with a gold mapping (a reviewed `odos-twin-mapping`).

Only facts the rules need (the proposal's facts) are scored. A gold fact counts as `present` when the gold mapping maps
it with `status: confirmed` (or without a mapping block), as `absent` when the gold mapping lists it under `unmapped`;
other needed facts are `unlabelled` and scored only as "proposed or not". A candidate matches a gold value when the
twin path and the `derive` template agree (units and value tables are reported separately); gold values built with
templates the generator never proposes (`difference`, `series`, `referencedBy`, ...) are `beyond reach`."""

from __future__ import annotations

# derivations the generator proposes (2.0); series, difference, allOf and calendarSpan are realised by the RUML document
# and stay with the reviewer
PROPOSABLE_DERIVES = {None, "nonEmpty", "exists", "positive", "count", "sum", "min", "max", "any", "every"}


def _confirmed(block: dict) -> bool:
    mapping = block.get("mapping") if isinstance(block, dict) else None
    return not isinstance(mapping, dict) or mapping.get("status", "confirmed") == "confirmed"


def gold_sets(gold: dict) -> tuple[dict[str, list[str]], dict[str, dict], set[str]]:
    entities = {n: list(e.get("classes") or []) for n, e in (gold.get("entities") or {}).items() if _confirmed(e)}
    facts = {n: f.get("value") or {} for n, f in (gold.get("facts") or {}).items() if _confirmed(f)}
    absent = {n for n in (gold.get("unmapped") or {}) if " " not in n}
    return entities, facts, absent


def same(value: dict, gold: dict) -> bool:
    if not isinstance(value, dict) or not isinstance(gold, dict):
        return False
    return (list(value.get("path") or []) == list(gold.get("path") or []) and value.get("derive") == gold.get("derive")
            and list(value.get("item") or []) == list(gold.get("item") or [])
            and (value.get("where") or []) == (gold.get("where") or []))


def reachable(gold: dict) -> bool:
    return isinstance(gold, dict) and gold.get("derive") in PROPOSABLE_DERIVES and bool(gold.get("path"))


def evaluate(proposal: dict, gold: dict, k: int = 5) -> dict:
    g_entities, g_facts, g_absent = gold_sets(gold)
    facts = proposal["facts"]
    ents = proposal["entities"]
    out: dict = {"entities": {}, "facts": {}, "absent": {}, "unlabelled": {}, "details": []}

    inst = {c for c, d in ((proposal.get("twinProfile") or {}).get("classes") or {}).items() if d.get("instances")}

    def norm(classes: list[str]) -> set[str]:  # classes without objects (abstract ones) change nothing
        return (set(classes) & inst) if inst else set(classes)

    e_scored = [n for n in g_entities if n in ents]
    e_top1 = [n for n in e_scored if ents[n].get("classes") and norm(ents[n]["classes"]) == norm(g_entities[n])]
    e_topk = [n for n in e_scored if any(norm(a["classes"]) == norm(g_entities[n]) for a in (ents[n].get("alternatives") or [])[:k])
              or n in e_top1]
    e_wrong = [n for n in e_scored if ents[n].get("classes") and n not in e_top1]
    e_extra = [n for n, e in ents.items() if n not in g_entities and e.get("classes")]
    out["entities"] = {"gold": len(e_scored), "top1": len(e_top1), "topK": len(e_topk), "wrong": len(e_wrong),
                       "withheld": len([n for n in e_scored if not ents[n].get("classes")]),
                       "proposedWithoutGold": len(e_extra)}

    present = [n for n in g_facts if n in facts]
    reach = [n for n in present if reachable(g_facts[n])]
    top1: list[str] = []
    topk: list[str] = []
    wrong: list[str] = []
    withheld: list[str] = []
    missing_wrong: list[str] = []
    statuses: dict[str, int] = {}
    for n in present:
        info = facts[n]
        chosen = next((c for c in info["candidates"] if c["id"] == info.get("chosen")), None)
        ok1 = chosen is not None and same(chosen["value"], g_facts[n])
        okk = any(same(c["value"], g_facts[n]) for c in info["candidates"][:k])
        statuses[info["status"]] = statuses.get(info["status"], 0) + 1
        (top1 if ok1 else wrong if chosen is not None else withheld).append(n)
        if okk:
            topk.append(n)
        if info["status"] == "not_in_twin":
            missing_wrong.append(n)
        out["details"].append({"fact": n, "gold": "present", "status": info["status"], "top1": ok1, "topK": okk,
                               "chosen": chosen["value"] if chosen else None, "goldValue": g_facts[n],
                               "reachable": reachable(g_facts[n])})
    out["facts"] = {"gold": len(present), "reachable": len(reach), "top1": len(top1), "topK": len(topk),
                    "top1Reachable": len([n for n in top1 if n in reach]), "topKReachable": len([n for n in topk if n in reach]),
                    "wrongSuggestion": len(wrong), "withheld": len(withheld), "declaredMissingButPresent": len(missing_wrong),
                    "statuses": statuses}

    absent = [n for n in g_absent if n in facts]
    a_missing = [n for n in absent if facts[n]["status"] in ("not_in_twin", "not_recorded")]
    a_withheld = [n for n in absent if facts[n].get("chosen") is None]
    a_proposed = [n for n in absent if facts[n].get("chosen") is not None]
    for n in absent:
        out["details"].append({"fact": n, "gold": "absent", "status": facts[n]["status"], "chosen":
                               next((c["value"] for c in facts[n]["candidates"] if c["id"] == facts[n].get("chosen")), None)})
    out["absent"] = {"gold": len(absent), "detectedMissing": len(a_missing), "withheld": len(a_withheld),
                     "falseProposal": len(a_proposed)}

    unl = [n for n in facts if n not in g_facts and n not in g_absent]
    out["unlabelled"] = {"facts": len(unl), "proposed": len([n for n in unl if facts[n].get("chosen") is not None])}
    out["incorrectProposals"] = len(wrong) + len(a_proposed)
    suggested = len(top1) + len(wrong) + len(a_proposed)
    out["suggestionPrecision"] = round(len(top1) / suggested, 4) if suggested else None
    out["goldNotNeeded"] = sorted(n for n in g_facts if n not in facts)
    return out


def simulate_review(proposal: dict, gold: dict, k: int = 5) -> list[dict]:
    """The decisions of a reviewer who knows the gold mapping and only uses what the proposal shows: confirm a correct
    suggestion, pick the correct candidate among the first k, reject the rest; confirm correct entity proposals and pick a
    correct alternative. A benchmark aid: it measures what the proposals make possible, not how people review."""
    g_entities, g_facts, _ = gold_sets(gold)
    decisions: list[dict] = []
    for n, e in proposal["entities"].items():
        want = g_entities.get(n)
        if want is None:
            if e.get("classes"):
                decisions.append({"kind": "entity", "name": n, "decision": "reject"})
            continue
        if set(e.get("classes") or []) == set(want):
            decisions.append({"kind": "entity", "name": n, "decision": "confirm"})
        elif any(set(a["classes"]) == set(want) for a in (e.get("alternatives") or [])[:k]):
            decisions.append({"kind": "entity", "name": n, "decision": "correct", "classes": list(want)})
        elif e.get("classes"):
            decisions.append({"kind": "entity", "name": n, "decision": "reject"})
    for n, info in proposal["facts"].items():
        want_value = g_facts.get(n)
        chosen = next((c for c in info["candidates"] if c["id"] == info.get("chosen")), None)
        if want_value is not None:
            # a candidate that does not reach every subtype class would need a hand-written `byClass`: not chosen here
            hit = next((c for c in info["candidates"][:k] if same(c["value"], want_value) and not c.get("partial")), None)
            if hit is not None and chosen is not None and hit["id"] == chosen["id"]:
                decisions.append({"kind": "fact", "name": n, "decision": "confirm"})
                continue
            if hit is not None:
                decisions.append({"kind": "fact", "name": n, "decision": "choose", "candidate": hit["id"]})
                continue
        if chosen is not None:
            decisions.append({"kind": "fact", "name": n, "decision": "reject"})
    return decisions


def review_in_two_steps(ruleset: dict, objects: list[dict], schema: list[dict] | None, gold: dict, *, k: int = 5,
                        **options) -> tuple[dict, dict, list[dict], dict]:
    """The intended workflow with the simulated reviewer: decide the entities, regenerate the fact proposals on the
    chosen classes, decide the facts. Returns (mapping, proposal, decisions, first proposal) for `apply_review`."""
    from odos.validation.twin_mapping.generate import generate

    _, first = generate(ruleset, objects, schema, **options)
    chosen = {}
    for d in simulate_review(first, gold, k):
        if d["kind"] == "entity" and d["decision"] in ("confirm", "correct"):
            chosen[d["name"]] = d.get("classes") or list(first["entities"][d["name"]]["classes"])
    mapping, proposal = generate(ruleset, objects, schema, entity_classes=chosen, **options)
    decisions = [{"kind": "entity", "name": n, "decision": "confirm"} for n in chosen if n in mapping["entities"]]
    decisions += [d for d in simulate_review(proposal, gold, k) if d["kind"] == "fact"]
    return mapping, proposal, decisions, first
