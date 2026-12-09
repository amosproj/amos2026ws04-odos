"""Stage 1-2 (S2): Rule JSON 2.0 triage, § 2 definition linker, and Hybrid RAG Pattern Scout.

Consumes any valid Rule JSON 2.0 envelope (`approved-export`, `rules.json`, or a
bare rule array), links legal definitions, triages rules into `skip`,
`qualitative_review`, or `shacl_candidate`, and ranks Top-k structural
`PatternCard`s from `TwinIndex` (never searching raw Twin instances).
"""

from __future__ import annotations

import hashlib
import json
import math
import re
from pathlib import Path
from typing import Any, Callable

from odos.validation.shared.models import (
    AttachedDefinition,
    PatternCard,
    RuleScoutBundle,
    ScoutMatch,
    TriagedRule,
    TwinIndex,
)

_TOKEN_RE = re.compile(r"[A-Za-zÄÖÜäöüß0-9]+")
_CAMEL_RE = re.compile(r"([a-z0-9])([A-Z])")

_SKIP_CATEGORIES = {"organizational", "informational", "transitional"}

# Bilingual DE <-> EN BIM / legal domain synonyms for lexical recall on German laws vs English IFC/LBD models.
_SYNONYMS: dict[str, set[str]] = {
    "fenster": {"window", "ifcwindow", "escapewindow", "opening"},
    "window": {"fenster", "ifcwindow", "escapewindow", "opening"},
    "tuer": {"door", "ifcdoor", "exit"},
    "tür": {"door", "ifcdoor", "exit"},
    "door": {"tuer", "tür", "ifcdoor"},
    "wand": {"wall", "ifcwall", "aussenwand", "außenwand"},
    "außenwand": {"wall", "ifcwall", "exterior", "abstand"},
    "wall": {"wand", "ifcwall"},
    "raum": {"space", "room", "ifcspace", "klassenzimmer"},
    "aufenthaltsraum": {"space", "room", "ifcspace"},
    "klassenzimmer": {"classroom", "room", "space", "grundschule", "flaeche", "fläche"},
    "breite": {"width", "clearwidth", "xmax", "xmin", "ymax", "ymin", "boundingbox"},
    "lichte": {"clear", "width", "height", "boundingbox"},
    "hoehe": {"height", "zmax", "zmin", "boundingbox"},
    "höhe": {"height", "zmax", "zmin", "boundingbox"},
    "flaeche": {"area", "quadratmeter", "sqm"},
    "fläche": {"area", "quadratmeter", "sqm"},
    "abstand": {"setback", "distance", "clearance", "boundary", "wall"},
    "abstandsfläche": {"setback", "distance", "clearance", "wall", "building"},
    "gebäude": {"building", "ifcbuilding", "bot"},
    "gebaeude": {"building", "ifcbuilding", "bot"},
    "anlage": {"building", "structure", "element", "ifc", "product"},
    "treppe": {"stair", "ifcstair"},
    "dach": {"roof", "ifcroof"},
    "geschlecht": {"storey", "floor"},
    "geschoss": {"storey", "floor", "ifcbuildingstorey"},
    "kind": {"child", "student", "kinder", "klasse"},
    "kinder": {"child", "student", "klasse", "grundschule"},
    "gerät": {"product", "propertyvalue", "additionalproperty", "equipment", "apparatus"},
    "geraet": {"product", "propertyvalue", "additionalproperty", "equipment", "apparatus"},
    "betriebsmittel": {"product", "propertyvalue", "additionalproperty", "equipment", "apparatus"},
    "druckgerät": {"product", "propertyvalue", "additionalproperty"},
    "produkt": {"product", "propertyvalue", "additionalproperty"},
    "hersteller": {"brand", "manufacturer", "product"},
    "spannung": {"additionalproperty", "propertyvalue", "name", "value"},
    "frequenz": {"additionalproperty", "propertyvalue", "name", "value"},
    "schutzart": {"additionalproperty", "propertyvalue", "name", "value"},
    "norm": {"additionalproperty", "propertyvalue", "name", "value"},
}

SemanticScorer = Callable[[TriagedRule, PatternCard], float]


def canonical_rule_sha256(rule: dict[str, Any]) -> str:
    """Stable SHA-256 hash of a Rule JSON 2.0 record independent of formatting."""
    return hashlib.sha256(
        json.dumps(rule, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    ).hexdigest()


def load_rule_json(source: Path | str | dict[str, Any] | list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Load Rule JSON 2.0 records from `approved-export`, `rules.json`, or a bare list."""
    if isinstance(source, list):
        data: Any = source
    elif isinstance(source, dict):
        data = source
    elif isinstance(source, Path):
        data = json.loads(source.read_text(encoding="utf-8"))
    else:
        path = Path(source)
        if path.exists() and path.is_file():
            data = json.loads(path.read_text(encoding="utf-8"))
        else:
            data = json.loads(source)

    rules = data.get("rules") if isinstance(data, dict) else data
    if not isinstance(rules, list):
        raise ValueError("Input JSON does not contain a 'rules' list or top-level array.")
    return [r for r in rules if isinstance(r, dict) and isinstance(r.get("id"), str)]


def extract_definitions(rules: list[dict[str, Any]]) -> dict[str, AttachedDefinition]:
    """Collect definitional clauses (e.g. MBO § 2) keyed by normalized term."""
    defs: dict[str, AttachedDefinition] = {}
    for rule in rules:
        cls = rule.get("classification") or {}
        if cls.get("type") != "definition":
            continue
        definition = rule.get("definition") or {}
        term = definition.get("term")
        text = definition.get("text") or cls.get("summary")
        if isinstance(term, str) and term.strip() and isinstance(text, str) and text.strip():
            defs[term.strip().lower()] = AttachedDefinition(
                ruleId=rule["id"],
                term=term.strip(),
                text=text.strip(),
                citation=(rule.get("source") or {}).get("citation"),
            )
    return defs


def _tokenize(text: str) -> list[str]:
    split_camel = _CAMEL_RE.sub(r"\1 \2", text)
    raw = _TOKEN_RE.findall(split_camel.lower())
    out: list[str] = []
    for tok in raw:
        if len(tok) >= 2:
            out.append(tok)
            if tok in _SYNONYMS:
                out.extend(_SYNONYMS[tok])
    return out


def _collect_rule_query_terms(rule: dict[str, Any]) -> list[str]:
    parts: list[str] = []
    cls = rule.get("classification") or {}
    if isinstance(cls.get("summary"), str):
        parts.append(cls["summary"])

    applicability = rule.get("applicability") or {}
    for target in applicability.get("targets") or []:
        if isinstance(target, dict):
            for key in ("entity", "entityType", "description"):
                val = target.get(key)
                if isinstance(val, str):
                    parts.append(val)

    def _walk_facts(node: Any) -> None:
        if isinstance(node, dict):
            for key in ("fact", "description", "unit"):
                val = node.get(key)
                if isinstance(val, str):
                    parts.append(val)
            for v in node.values():
                _walk_facts(v)
        elif isinstance(node, list):
            for item in node:
                _walk_facts(item)

    _walk_facts(rule.get("requirements"))
    _walk_facts(rule.get("requirementExpression"))
    _walk_facts(applicability.get("condition"))

    seen: set[str] = set()
    ordered: list[str] = []
    for tok in _tokenize(" ".join(parts)):
        if tok not in seen:
            seen.add(tok)
            ordered.append(tok)
    return ordered


def _has_structured_requirement(rule: dict[str, Any]) -> bool:
    reqs = rule.get("requirements")
    if isinstance(reqs, list) and any(isinstance(r, dict) and r.get("kind") != "unresolved" for r in reqs):
        return True
    expr = rule.get("requirementExpression")
    if isinstance(expr, dict) and expr.get("kind") != "unresolved":
        return True
    return False


def triage_rule(
    rule: dict[str, Any],
    definitions: dict[str, AttachedDefinition] | None = None,
) -> TriagedRule:
    """Classify a single Rule JSON 2.0 record into `skip`, `qualitative_review`, or `shacl_candidate`."""
    cls = rule.get("classification") or {}
    rule_type = str(cls.get("type") or "")
    norm_cat = str(cls.get("normativeCategory") or "")
    summary = str(cls.get("summary") or rule.get("id") or "")
    citation = (rule.get("source") or {}).get("citation")
    review = rule.get("review") or {}
    machine_checkable = review.get("machineCheckable")

    attached: list[AttachedDefinition] = []
    if definitions:
        haystack = summary.lower()
        for target in (rule.get("applicability") or {}).get("targets") or []:
            if isinstance(target, dict):
                haystack += " " + str(target.get("entity") or "").lower()
        for term_key, def_obj in definitions.items():
            if def_obj.ruleId != rule["id"] and term_key in haystack:
                attached.append(def_obj)

    query_terms = _collect_rule_query_terms(rule)

    if rule_type == "definition":
        category, reason = "skip", "Definitional clause indexed for context lookup (0 validation tokens)."
    elif norm_cat in _SKIP_CATEGORIES:
        category, reason = "skip", f"Non-substantive ({norm_cat}) clause skipped."
    elif (rule_type == "procedural_requirement" or norm_cat == "procedural") and (
        machine_checkable is False or not _has_structured_requirement(rule)
    ):
        category, reason = "skip", f"Procedural ({norm_cat or rule_type}) clause without checkable requirement skipped."
    elif machine_checkable is False:
        category, reason = "qualitative_review", "Marked non-machine-checkable; routed to qualitative LLM/human review."
    elif not _has_structured_requirement(rule):
        category, reason = "qualitative_review", "No structured measurable requirement; routed to qualitative review."
    else:
        category, reason = "shacl_candidate", "Substantive machine-checkable rule eligible for SHACL validation."

    return TriagedRule(
        ruleId=rule["id"],
        ruleSha256=canonical_rule_sha256(rule),
        category=category,
        reason=reason,
        citation=citation,
        summary=summary,
        attachedDefinitions=attached,
        queryTerms=query_terms,
        rawRule=rule,
    )


def triage_rules(rules: list[dict[str, Any]]) -> list[TriagedRule]:
    """Extract § 2 definitions and triage all rules in a Rule JSON 2.0 collection."""
    definitions = extract_definitions(rules)
    return [triage_rule(r, definitions) for r in rules]


def _card_tokens(card: PatternCard) -> tuple[set[str], set[str]]:
    class_toks = set(_tokenize(f"{card.classLabel} {card.classIri}"))
    path_toks: set[str] = set()
    for p in card.paths:
        path_toks.update(_tokenize(p.path))
    return class_toks, path_toks


def scout_patterns(
    triaged: TriagedRule,
    twin_index: TwinIndex,
    *,
    top_k: int = 3,
    semantic_scorer: SemanticScorer | None = None,
) -> RuleScoutBundle:
    """Rank Top-k PatternCards for one triaged rule using hybrid lexical + optional semantic scoring."""
    query_set = set(triaged.queryTerms)
    if not twin_index.patternCards or not query_set:
        return RuleScoutBundle(
            triagedRule=triaged,
            matches=[],
            candidatePaths=[],
            combinedPatternHash=hashlib.sha256(b"empty").hexdigest(),
        )

    # Compute IDF weights across Pattern Cards so generic predicates (e.g. rdfs:label) don't dominate.
    doc_freq: dict[str, int] = {}
    card_token_cache: list[tuple[PatternCard, set[str], set[str]]] = []
    n_cards = len(twin_index.patternCards)

    for card in twin_index.patternCards:
        c_toks, p_toks = _card_tokens(card)
        card_token_cache.append((card, c_toks, p_toks))
        for tok in c_toks | p_toks:
            doc_freq[tok] = doc_freq.get(tok, 0) + 1

    scored: list[ScoutMatch] = []
    for card, c_toks, p_toks in card_token_cache:
        class_hits = query_set & c_toks
        path_hits = query_set & p_toks
        matched = sorted(class_hits | path_hits)

        lex_score = 0.0
        for tok in class_hits:
            idf = math.log(1.0 + n_cards / (1.0 + doc_freq.get(tok, 1)))
            lex_score += 2.5 * idf
        for tok in path_hits - class_hits:
            idf = math.log(1.0 + n_cards / (1.0 + doc_freq.get(tok, 1)))
            lex_score += 1.2 * idf

        sem_score = float(semantic_scorer(triaged, card)) if semantic_scorer else 0.0
        total = round(lex_score + sem_score, 4)
        if total > 0:
            scored.append(ScoutMatch(patternCard=card, score=total, matchedTerms=matched))

    scored.sort(key=lambda m: (-m.score, -m.patternCard.instanceCount, m.patternCard.classLabel))
    top_matches = scored[:top_k]

    # Small-twin safety net: if a compact device/product Twin has <= 5 pattern cards total
    # and lexical overlap missed due to generic Schema.org names (Product/PropertyValue),
    # expose all cards rather than silently returning 0 candidates.
    if not top_matches and len(twin_index.patternCards) <= 5:
        top_matches = [
            ScoutMatch(patternCard=c, score=0.1, matchedTerms=["small_twin_fallback"])
            for c in twin_index.patternCards[:top_k]
        ]

    candidate_paths: list[str] = []
    for match in top_matches:
        for p in match.patternCard.paths:
            candidate_paths.append(f"{match.patternCard.classIri}|{p.path}")
    candidate_paths = sorted(set(candidate_paths))

    combined_hash = hashlib.sha256(
        json.dumps([m.patternCard.patternHash for m in top_matches], separators=(",", ":")).encode("utf-8")
    ).hexdigest()

    return RuleScoutBundle(
        triagedRule=triaged,
        matches=top_matches,
        candidatePaths=candidate_paths,
        combinedPatternHash=combined_hash,
    )
