"""Stage 1-2 (S2): Rule JSON 2.0 & 3.0 triage, definition linker, and Hybrid RAG Pattern Scout.

Consumes any valid Rule JSON 2.0 or 3.0 envelope (`approved-export`, `rules.json`,
Rule JSON 3.0 rule set with shared `entities`/`facts`/`scopes`, or a bare rule array),
links legal definitions, triages rules into `skip`, `qualitative_review`, or
`shacl_candidate`, and ranks Top-k structural `PatternCard`s from `TwinIndex`
(never searching raw Twin instances).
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
_V3_NON_MACHINE_LEAVES = ("judgement", "evidence", "action", "unresolved")


def is_rule_v3(rule: dict[str, Any]) -> bool:
    """Return True when a rule record follows the ODOS Rule JSON 3.0 structure."""
    if rule.get("schemaVersion") == "3.0" or "_v3Context" in rule:
        return True
    if "classification" not in rule and isinstance(rule.get("type"), str):
        if any(k in rule for k in ("require", "defines", "effect", "modality", "subject", "src")):
            return True
    return False


def _v3_rule_src_elements(rule: dict[str, Any]) -> list[str]:
    out: list[str] = []
    raw_src = rule.get("src")
    if isinstance(raw_src, list):
        for item in raw_src:
            if isinstance(item, str) and item.strip():
                out.append(item.strip())
            elif isinstance(item, dict):
                eid = item.get("element") or item.get("elementId")
                if isinstance(eid, str) and eid.strip():
                    out.append(eid.strip())
    return out


def _v3_collect_fact_names(node: Any, out: set[str]) -> None:
    if isinstance(node, dict):
        fact = node.get("fact")
        if isinstance(fact, str) and fact.strip():
            # Strip `$var.` prefix from collection quantifier bindings when matching declared facts.
            out.add(fact.strip())
            if fact.startswith("$") and "." in fact:
                out.add(fact.split(".", 1)[1])
        over = node.get("over")
        if isinstance(over, str) and over.strip():
            out.add(over.strip())
        for v in node.values():
            _v3_collect_fact_names(v, out)
    elif isinstance(node, list):
        for item in node:
            _v3_collect_fact_names(item, out)


def _v3_entity_lineage(subject: str | None, entities: dict[str, Any]) -> set[str]:
    lineage: set[str] = set()
    curr = subject
    while isinstance(curr, str) and curr and curr not in lineage:
        lineage.add(curr)
        ent = entities.get(curr)
        parent = ent.get("is") if isinstance(ent, dict) else None
        curr = parent if isinstance(parent, str) else None
    return lineage


def _v3_element_under(element: str, target: str) -> bool:
    return element == target or element.startswith(target.rstrip("/") + "/")


def _v3_scope_governs_rule(
    scope: dict[str, Any],
    rule: dict[str, Any],
    entities: dict[str, Any],
) -> bool:
    governs = scope.get("governs")
    src_elems = _v3_rule_src_elements(rule)
    primary = src_elems[0] if src_elems else None

    if governs == "document":
        in_range = True
    elif isinstance(governs, str):
        in_range = primary is not None and _v3_element_under(primary, governs)
    elif isinstance(governs, list):
        in_range = primary is not None and any(
            isinstance(g, str) and _v3_element_under(primary, g) for g in governs
        )
    else:
        in_range = False

    if not in_range:
        return False

    excluded = scope.get("except")
    if primary is not None and isinstance(excluded, list):
        if any(isinstance(ex, str) and _v3_element_under(primary, ex) for ex in excluded):
            return False

    scope_subject = scope.get("subject")
    rule_subject = rule.get("subject")
    if isinstance(scope_subject, str) and isinstance(rule_subject, str):
        rule_lineage = _v3_entity_lineage(rule_subject, entities)
        scope_lineage = _v3_entity_lineage(scope_subject, entities)
        if scope_subject not in rule_lineage and rule_subject not in scope_lineage:
            return False

    return True


def _v3_enrich_rules(data: dict[str, Any], rules: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Attach per-rule `_v3Context` (subject entity, referenced facts, governing scopes, derogations)."""
    raw_doc = data.get("document")
    document: dict[str, Any] | None = raw_doc if isinstance(raw_doc, dict) else None
    raw_entities = data.get("entities")
    entities: dict[str, Any] = raw_entities if isinstance(raw_entities, dict) else {}
    raw_facts = data.get("facts")
    facts: dict[str, Any] = raw_facts if isinstance(raw_facts, dict) else {}
    scopes = [s for s in (data.get("scopes") or []) if isinstance(s, dict)]
    derogations = [r for r in rules if r.get("type") == "derogation"]

    enriched: list[dict[str, Any]] = []
    for raw in rules:
        rule_copy = dict(raw)
        rule_copy.setdefault("schemaVersion", "3.0")

        subject = rule_copy.get("subject") or rule_copy.get("defines")
        subject_entities: dict[str, Any] = {}
        if isinstance(subject, str):
            for ent_key in _v3_entity_lineage(subject, entities):
                if isinstance(entities.get(ent_key), dict):
                    subject_entities[ent_key] = entities[ent_key]

        gov_scopes = [s for s in scopes if _v3_scope_governs_rule(s, rule_copy, entities)]

        fact_names: set[str] = set()
        for field in ("require", "when", "means", "exceptions"):
            _v3_collect_fact_names(rule_copy.get(field), fact_names)
        for s in gov_scopes:
            for field in ("for", "when", "unless"):
                _v3_collect_fact_names(s.get(field), fact_names)

        referenced_facts: dict[str, Any] = {}
        for fname, fmeta in facts.items():
            if not isinstance(fmeta, dict):
                continue
            suffix = fname.split(".", 1)[1] if "." in fname else fname
            if fname in fact_names or suffix in fact_names:
                referenced_facts[fname] = fmeta

        src_elems = _v3_rule_src_elements(rule_copy)
        primary_elem = src_elems[0] if src_elems else None
        applicable_derogations: list[dict[str, Any]] = []
        if rule_copy.get("type") != "derogation":
            rid = rule_copy.get("id")
            for d in derogations:
                target = d.get("target")
                if not isinstance(target, dict):
                    continue
                if target.get("rule") == rid or (
                    primary_elem is not None
                    and isinstance(target.get("element"), str)
                    and _v3_element_under(primary_elem, target["element"])
                ):
                    applicable_derogations.append(
                        {
                            "id": d.get("id"),
                            "subject": d.get("subject"),
                            "text": d.get("text"),
                            "when": d.get("when"),
                            "effect": d.get("effect"),
                            "target": target,
                        }
                    )

        v3_ctx: dict[str, Any] = {}
        if document is not None:
            v3_ctx["document"] = document
        if subject_entities:
            v3_ctx["entities"] = subject_entities
        if referenced_facts:
            v3_ctx["facts"] = referenced_facts
        if gov_scopes:
            v3_ctx["scopes"] = gov_scopes
        if applicable_derogations:
            v3_ctx["derogations"] = applicable_derogations

        if v3_ctx:
            rule_copy["_v3Context"] = v3_ctx
        enriched.append(rule_copy)

    return enriched

# Bilingual DE <-> EN BIM / legal domain synonyms for lexical recall on German laws vs English IFC/LBD models.
_SYNONYMS: dict[str, set[str]] = {
    "fenster": {"window", "ifcwindow", "escapewindow", "opening"},
    "window": {"fenster", "ifcwindow", "escapewindow", "opening"},
    "tuer": {"door", "ifcdoor", "exit", "ausgang"},
    "tür": {"door", "ifcdoor", "exit", "ausgang"},
    "door": {"tuer", "tür", "ifcdoor", "ausgang"},
    "wand": {"wall", "ifcwall", "aussenwand", "außenwand", "exteriorwall"},
    "waende": {"wall", "ifcwall", "wand", "exteriorwall"},
    "aussenwand": {"wall", "ifcwall", "exterior", "exteriorwall", "abstand", "setback"},
    "außenwand": {"wall", "ifcwall", "exterior", "exteriorwall", "abstand", "setback"},
    "wall": {"wand", "ifcwall", "exteriorwall"},
    "raum": {"space", "room", "ifcspace", "klassenzimmer", "aufenthaltsraum"},
    "raeume": {"space", "room", "ifcspace", "raum", "klassenzimmer", "aufenthaltsraum"},
    "aufenthaltsraum": {"space", "room", "ifcspace", "klassenzimmer", "classroom"},
    "aufenthaltsraeume": {"space", "room", "ifcspace", "klassenzimmer", "classroom", "aufenthaltsraum"},
    "klassenzimmer": {"classroom", "room", "space", "aufenthaltsraum", "grundschule", "flaeche"},
    "breite": {"width", "clearwidth", "xmax", "xmin", "ymax", "ymin", "boundingbox"},
    "lichte": {"clear", "width", "height", "boundingbox"},
    "hoehe": {"height", "clearheight", "zmax", "zmin", "boundingbox"},
    "höhe": {"height", "clearheight", "zmax", "zmin", "boundingbox"},
    "laenge": {"length", "distance", "abstand"},
    "länge": {"length", "distance", "abstand"},
    "flaeche": {"area", "quadratmeter", "sqm", "crosssection"},
    "fläche": {"area", "quadratmeter", "sqm", "crosssection"},
    "abstand": {"setback", "distance", "clearance", "boundary", "wall"},
    "abstandsflaeche": {"setback", "distance", "clearance", "wall", "building"},
    "abstandsfläche": {"setback", "distance", "clearance", "wall", "building"},
    "gebäude": {"building", "ifcbuilding", "bot", "gebaeude", "schule"},
    "gebaeude": {"building", "ifcbuilding", "bot", "schule"},
    "anlage": {"building", "structure", "element", "ifc", "product"},
    "treppe": {"stair", "ifcstair", "staircase", "treppenraum"},
    "treppenraum": {"stair", "staircase", "ifcstair", "treppe"},
    "rettungsweg": {"escape", "rescue", "fluchtweg", "exit", "ausgang"},
    "fluchtweg": {"escape", "rescue", "rettungsweg", "exit", "ausgang"},
    "flur": {"corridor", "hallway", "rauchabschnitt", "escape"},
    "brand": {"fire", "brandwand", "brandschutz", "firewall"},
    "brandwand": {"firewall", "fire", "wall", "brand"},
    "brandschutz": {"fire", "safety", "brandschutzordnung", "feuerwehrplan"},
    "rauch": {"smoke", "rauchabschnitt", "rauchableitung", "ventilation"},
    "dach": {"roof", "ifcroof", "slab"},
    "geschoss": {"storey", "floor", "ifcbuildingstorey", "level"},
    "keller": {"basement", "kellergeschoss", "storey"},
    "aufzug": {"elevator", "lift", "fahrkorb", "fahrschacht"},
    "bruestung": {"parapet", "railing", "guarding", "umwehrung"},
    "umwehrung": {"guarding", "railing", "parapet", "bruestung"},
    "grundstueck": {"plot", "site", "parcel", "boundary"},
    "grundschule": {"school", "schule", "building", "gebaeude"},
    "schule": {"school", "grundschule", "building", "gebaeude"},
    "kind": {"child", "student", "kinder", "klasse", "schulklasse"},
    "kinder": {"child", "student", "klasse", "schulklasse", "grundschule"},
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

# Frequent German building-code stems for decomposing compound nouns (e.g. Rettungswegfenster -> rettungsweg, fenster).
_DE_COMPOUND_STEMS: tuple[str, ...] = (
    "abstandsflaeche",
    "aufenthaltsraum",
    "klassenzimmer",
    "rettungsweg",
    "treppenraum",
    "rauchabschnitt",
    "rauchableitung",
    "brandschutz",
    "kellergeschoss",
    "grundschule",
    "grundstueck",
    "aussenwand",
    "fluchtweg",
    "brandwand",
    "umwehrung",
    "bruestung",
    "gebaeude",
    "geschoss",
    "feuerwehr",
    "alarmierung",
    "blitzschutz",
    "flaeche",
    "fenster",
    "treppe",
    "aufzug",
    "keller",
    "schule",
    "klasse",
    "kinder",
    "breite",
    "laenge",
    "hoehe",
    "abstand",
    "brand",
    "rauch",
    "raeume",
    "waende",
    "raum",
    "wand",
    "tuer",
    "flur",
    "dach",
)

_UMLAUT_MAP = str.maketrans({"ä": "ae", "ö": "oe", "ü": "ue", "ß": "ss"})

SemanticScorer = Callable[[TriagedRule, PatternCard], float]


def canonical_rule_sha256(rule: dict[str, Any]) -> str:
    """Stable SHA-256 hash of a Rule JSON 2.0 record independent of formatting."""
    return hashlib.sha256(
        json.dumps(rule, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    ).hexdigest()


def load_rule_json(source: Path | str | dict[str, Any] | list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Load Rule JSON 2.0 or 3.0 records from `approved-export`, `rules.json`, or a bare list."""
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
    valid_rules = [r for r in rules if isinstance(r, dict) and isinstance(r.get("id"), str)]

    if isinstance(data, dict) and (
        data.get("schemaVersion") == "3.0"
        or any(k in data for k in ("entities", "facts", "scopes"))
    ):
        return _v3_enrich_rules(data, valid_rules)
    return valid_rules


def extract_definitions(rules: list[dict[str, Any]]) -> dict[str, AttachedDefinition]:
    """Collect definitional clauses (Rule JSON 2.0 § 2 or 3.0 `type == 'definition'`) keyed by term."""
    defs: dict[str, AttachedDefinition] = {}
    for rule in rules:
        if is_rule_v3(rule):
            if rule.get("type") != "definition":
                continue
            defines = rule.get("defines")
            raw_v3_ctx = rule.get("_v3Context")
            v3_ctx: dict[str, Any] = raw_v3_ctx if isinstance(raw_v3_ctx, dict) else {}
            raw_ctx_entities = v3_ctx.get("entities")
            ctx_entities: dict[str, Any] = raw_ctx_entities if isinstance(raw_ctx_entities, dict) else {}
            ent_label = (
                ctx_entities[defines].get("label")
                if isinstance(defines, str) and isinstance(ctx_entities.get(defines), dict)
                else None
            )
            term = ent_label or defines or rule.get("title")
            text = rule.get("text")
            src_elems = _v3_rule_src_elements(rule)
            citation = rule.get("title") or (src_elems[0] if src_elems else None)
            if isinstance(term, str) and term.strip() and isinstance(text, str) and text.strip():
                defs[term.strip().lower()] = AttachedDefinition(
                    ruleId=rule["id"],
                    term=term.strip(),
                    text=text.strip(),
                    citation=citation if isinstance(citation, str) else None,
                )
            continue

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
        if len(tok) < 2:
            continue
        folded = tok.translate(_UMLAUT_MAP)
        candidates = [tok] if folded == tok else [tok, folded]
        # Decompose German compound words (e.g. `rettungswegfenster` -> `rettungsweg`, `fenster`).
        if len(folded) >= 8:
            for stem in _DE_COMPOUND_STEMS:
                if stem in folded and stem != folded:
                    candidates.append(stem)
        for cand in candidates:
            out.append(cand)
            if cand in _SYNONYMS:
                out.extend(_SYNONYMS[cand])
    return out


def _collect_rule_query_terms(rule: dict[str, Any]) -> list[str]:
    parts: list[str] = []
    cls = rule.get("classification") or {}
    if isinstance(cls.get("summary"), str):
        parts.append(cls["summary"])

    # Rule JSON 3.0 top-level text, title, subject, and attached `_v3Context` labels.
    for key in ("title", "text", "subject", "defines"):
        val = rule.get(key)
        if isinstance(val, str):
            parts.append(val)

    v3_ctx = rule.get("_v3Context")
    if isinstance(v3_ctx, dict):
        for ent_key, ent_val in (v3_ctx.get("entities") or {}).items():
            parts.append(str(ent_key))
            if isinstance(ent_val, dict):
                for key in ("label", "is"):
                    v = ent_val.get(key)
                    if isinstance(v, str):
                        parts.append(v)
        for fact_key, fact_val in (v3_ctx.get("facts") or {}).items():
            parts.append(str(fact_key))
            if isinstance(fact_val, dict):
                for key in ("label", "unit", "items"):
                    v = fact_val.get(key)
                    if isinstance(v, str):
                        parts.append(v)
        for scope in v3_ctx.get("scopes") or []:
            if isinstance(scope, dict) and isinstance(scope.get("text"), str):
                parts.append(scope["text"])

    applicability = rule.get("applicability") or {}
    for target in applicability.get("targets") or []:
        if isinstance(target, dict):
            for key in ("entity", "entityType", "description"):
                val = target.get(key)
                if isinstance(val, str):
                    parts.append(val)

    def _walk_facts(node: Any) -> None:
        if isinstance(node, dict):
            for key in ("fact", "over", "description", "unit"):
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
    _walk_facts(rule.get("require"))
    _walk_facts(rule.get("when"))
    _walk_facts(rule.get("exceptions"))

    seen: set[str] = set()
    ordered: list[str] = []
    for tok in _tokenize(" ".join(parts)):
        if tok not in seen:
            seen.add(tok)
            ordered.append(tok)
    return ordered


def _v3_find_non_machine_leaves(node: Any, found: set[str]) -> None:
    if isinstance(node, dict):
        for leaf in _V3_NON_MACHINE_LEAVES:
            if leaf in node:
                found.add(leaf)
        if node.get("kind") == "unresolved":
            found.add("unresolved")
        for v in node.values():
            _v3_find_non_machine_leaves(v, found)
    elif isinstance(node, list):
        for item in node:
            _v3_find_non_machine_leaves(item, found)


def _v3_has_checkable_expr(node: Any) -> bool:
    if isinstance(node, dict):
        if any(k in node for k in ("op", "fact", "value")):
            return True
        return any(_v3_has_checkable_expr(v) for v in node.values())
    if isinstance(node, list):
        return any(_v3_has_checkable_expr(item) for item in node)
    return False


def _has_structured_requirement(rule: dict[str, Any]) -> bool:
    reqs = rule.get("requirements")
    if isinstance(reqs, list) and any(isinstance(r, dict) and r.get("kind") != "unresolved" for r in reqs):
        return True
    expr = rule.get("requirementExpression")
    if isinstance(expr, dict) and expr.get("kind") != "unresolved":
        return True
    return False


def _triage_rule_v3(
    rule: dict[str, Any],
    definitions: dict[str, AttachedDefinition] | None = None,
) -> TriagedRule:
    rule_type = str(rule.get("type") or "")
    modality = str(rule.get("modality") or "")
    title = rule.get("title")
    text = rule.get("text")
    summary = str(text or title or rule.get("id") or "")
    src_elems = _v3_rule_src_elements(rule)
    citation: str | None = (
        title.strip() if isinstance(title, str) and title.strip() else (src_elems[0] if src_elems else None)
    )

    attached: list[AttachedDefinition] = []
    if definitions:
        haystack = f"{summary} {rule.get('subject') or ''}".lower()
        raw_v3_ctx = rule.get("_v3Context")
        v3_ctx_map: dict[str, Any] = raw_v3_ctx if isinstance(raw_v3_ctx, dict) else {}
        for ent_val in (v3_ctx_map.get("entities") or {}).values():
            if isinstance(ent_val, dict) and isinstance(ent_val.get("label"), str):
                haystack += " " + ent_val["label"].lower()
        for term_key, def_obj in definitions.items():
            if def_obj.ruleId != rule["id"] and term_key in haystack:
                attached.append(def_obj)

    query_terms = _collect_rule_query_terms(rule)

    if rule_type == "definition":
        category, reason = "skip", "Rule JSON 3.0 definition clause indexed for context lookup (0 validation tokens)."
    elif rule_type == "derogation":
        category, reason = "skip", "Rule JSON 3.0 derogation attached to targeted requirement rules."
    elif modality == "may":
        category, reason = "skip", "Permissive (`may`) rule never constitutes non-compliance."
    else:
        require_ast = rule.get("require")
        non_machine: set[str] = set()
        _v3_find_non_machine_leaves(require_ast, non_machine)
        if non_machine:
            leaves_str = ", ".join(sorted(non_machine))
            category = "qualitative_review"
            reason = f"Rule JSON 3.0 expression contains non-machine-checkable leaves ({leaves_str}); routed to qualitative review."
        elif not _v3_has_checkable_expr(require_ast):
            category = "qualitative_review"
            reason = "Rule JSON 3.0 rule has no structured `require` expression; routed to qualitative review."
        else:
            category = "shacl_candidate"
            reason = "Substantive Rule JSON 3.0 requirement with structured expression eligible for SHACL validation."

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


def triage_rule(
    rule: dict[str, Any],
    definitions: dict[str, AttachedDefinition] | None = None,
) -> TriagedRule:
    """Classify a single Rule JSON 2.0 or 3.0 record into `skip`, `qualitative_review`, or `shacl_candidate`."""
    if is_rule_v3(rule):
        return _triage_rule_v3(rule, definitions)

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


def _primary_target_tokens(rule: dict[str, Any]) -> set[str]:
    """Tokens extracted strictly from the rule's declared target entity / 3.0 subject (excluding prose caveats)."""
    parts: list[str] = []
    if is_rule_v3(rule):
        subj = rule.get("subject")
        if isinstance(subj, str):
            parts.append(subj)
        raw_v3_ctx = rule.get("_v3Context")
        if isinstance(raw_v3_ctx, dict):
            raw_ents = raw_v3_ctx.get("entities")
            if isinstance(raw_ents, dict):
                for ent_key, ent_val in raw_ents.items():
                    parts.append(str(ent_key))
                    if isinstance(ent_val, dict) and isinstance(ent_val.get("label"), str):
                        parts.append(ent_val["label"])
    else:
        applicability = rule.get("applicability") or {}
        for target in applicability.get("targets") or []:
            if isinstance(target, dict):
                for key in ("entity", "entityType"):
                    val = target.get(key)
                    if isinstance(val, str):
                        parts.append(val)
    return set(_tokenize(" ".join(parts)))


def scout_patterns(
    triaged: TriagedRule,
    twin_index: TwinIndex,
    *,
    top_k: int = 3,
    semantic_scorer: SemanticScorer | None = None,
) -> RuleScoutBundle:
    """Rank Top-k PatternCards for one triaged rule using hybrid lexical + optional semantic scoring."""
    query_set = set(triaged.queryTerms)
    target_set = _primary_target_tokens(triaged.rawRule)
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
        if target_set & c_toks:
            lex_score += 6.0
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
