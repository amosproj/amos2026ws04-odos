"""Additive revision of a Rule JSON 3.0 extraction.

Every rule of the previous rule set is kept exactly as it was (its review decisions are bound to it), with its
declarations and scopes, and they keep their IDs. A new candidate is added only if no previous original or human edit
already says the same; a new rule or scope whose ID is taken gets a `-revision-<run>` suffix (references follow).
Declarations are merged with the previous ones as vocabulary: a conflicting new declaration is reported and its rules
need review, never the reverse.

A decision is carried into the new revision with the dependency hash it was made on. Whether it is still in force is
decided again on the new rule set (`odos.rule_reviews`): if the new candidates change what an accepted rule depends on
(a new derogation of it, a different declaration of a fact it reads), the acceptance is shown as stale, not carried."""

from __future__ import annotations

import copy
import hashlib
import json

from odos.rule_json import classification
from odos.llm.extraction import vocabulary as vocab
from odos.rule_json.validate import coverage, validate


def fingerprint(rule: dict) -> str:
    return json.dumps({k: v for k, v in rule.items() if k not in ("id", "review")}, sort_keys=True, ensure_ascii=False)


def _canonical_sha256(rule: dict) -> str:
    return hashlib.sha256(json.dumps(rule, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()).hexdigest()


def merge_previous(result, previous: dict, reviews: dict, legal: dict | None = None):
    """`result` (an `ExtractionResult`) extended by the previous rule set; returns it."""
    run = str(result.generation.get("runId", ""))[:8]
    originals = copy.deepcopy(previous.get("rules", []))
    entries = (reviews or {}).get("rules", {})
    seen = {fingerprint(r) for r in originals if isinstance(r, dict)}
    seen |= {fingerprint(e["effectiveRule"]) for e in entries.values() if e.get("effectiveRule")}
    used_rules = {r.get("id") for r in originals if isinstance(r, dict)}
    previous_scopes = {s.get("id"): s for s in previous.get("scopes", []) or [] if isinstance(s, dict)}

    added, duplicates, rule_map = [], 0, {}
    for candidate in result.rules:
        if fingerprint(candidate) in seen:
            duplicates += 1
            continue
        value = copy.deepcopy(candidate)
        identifier = value["id"]
        if identifier in used_rules:
            new, n = f"{identifier}-revision-{run}", 1
            while new in used_rules:
                n += 1
                new = f"{identifier}-revision-{run}-{n}"
            rule_map[identifier] = new
            value["id"] = new
        used_rules.add(value["id"])
        seen.add(fingerprint(value))
        added.append(value)
    vocab._rename_rule_ids(added, rule_map)

    scopes, scope_map = [], {}
    for scope in result.header.get("scopes", []) or []:
        scope = copy.deepcopy(scope)
        old = previous_scopes.get(scope.get("id"))
        if old is not None and vocab.canonical(old) != vocab.canonical(scope):
            scope_map[scope["id"]] = scope["id"] = f"{scope['id']}-revision-{run}"
        if old is None or scope["id"] in scope_map.values():
            scopes.append(scope)
    for rule in added:
        if isinstance(rule.get("scopes"), list):
            rule["scopes"] = [scope_map.get(s, s) for s in rule["scopes"]]

    known = vocab.Vocabulary.from_rulesets(("previous", previous))
    merged = vocab.merge([vocab.Part("previous", 0, previous.get("entities") or {}, previous.get("facts") or {},
                                     list(previous_scopes.values()), []),
                          vocab.Part("revision", 1, result.header.get("entities") or {}, result.header.get("facts") or {},
                                     scopes, added)], known)

    carry = {}
    for rule in originals:
        entry = entries.get(rule.get("id"))
        if entry and entry.get("ruleSha256") == _canonical_sha256(rule) and (entry["state"] != "pending" or entry["edited"]):
            carry[rule["id"]] = {**copy.deepcopy(entry), "fromExtractionId": reviews.get("extractionId"), "lastEventId": 0}

    result.rules = originals + merged.rules
    result.header = {**result.header, "entities": merged.entities, "facts": merged.facts}
    if merged.scopes:
        result.header["scopes"] = merged.scopes
    ruleset = {**result.header, "rules": result.rules}
    # what both extractions covered together; the whole document as soon as one of them covered it
    scopes_covered = [((g or {}).get("coverage") or {}).get("scope") for g in (previous.get("_generation"), result.generation)]
    covered = list(dict.fromkeys(i for ids in scopes_covered for i in ids)) if all(isinstance(ids, list) and ids for ids in scopes_covered) else None
    report = validate(ruleset, legal, scope=covered)
    result.generation["coverage"] = ({**coverage(ruleset, legal, covered), "scope": covered} if legal
                                     else result.generation.get("coverage"))
    by_rule: dict[str, set] = {}
    for f in report.findings:
        if f["rule"]:
            by_rule.setdefault(f["rule"], set()).add(f["category"])
    invalid = sorted(r for r, c in by_rule.items() if "invalid_logic" in c)
    selection = ((result.generation.get("selection") or {}).get("articleIds") if isinstance(result.generation.get("selection"), dict)
                 else None) or covered
    classes = classification.rule_classes(ruleset, report.findings, legal, selection)
    flagged = sorted(r for r, c in classes.items() if c == "potential_issues")
    result.generation["rulesWithIssues"] = [{"id": r} for r in invalid]
    result.generation["counts"].update({"retained": len(result.rules), "accepted": len(result.rules) - len(invalid),
                                        "invalid": len(invalid), "flagged": len(flagged),
                                        "classes": classification.class_counts(classes)})
    result.generation["carriedReviews"] = carry
    result.generation["incremental"] = {
        "parentExtractionId": (reviews or {}).get("extractionId"), "parentRunId": (previous.get("_generation") or {}).get("runId"),
        "previousRulesRetained": len(originals), "newCandidates": len(merged.rules), "exactDuplicatesSkipped": duplicates,
        "renamedIds": [{"kind": "rule", "from": a, "to": b} for a, b in rule_map.items()]
                      + [{"kind": "scope", "from": a, "to": b} for a, b in scope_map.items()],
        "vocabularyConflicts": merged.conflicts,
        "protectedRules": sum(e["state"] == "accepted" or e["edited"] for e in entries.values()),
        "policy": "additive; previous originals, declarations and manual edits retained; novel candidates require review; "
                  "carried decisions stay in force only while their dependency hash is unchanged"}
    if result.report is not None:
        result.report["incremental"] = result.generation["incremental"]
        result.report["carriedReviews"] = carry
        result.report["combinedValidation"] = report.to_json()
    return result
