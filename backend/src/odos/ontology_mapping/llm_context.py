"""Approved ontology mappings in rule extraction.

`load(directory)` collects the accepted decisions of a job that still apply (same ontology version and term, same
definition text and scope, definitions current for the Legal JSON); pending, rejected and stale decisions never reach a
request. `select(...)` picks, for one extraction target, only the mappings of terms the target uses (its wording or a
heading) or defines, whose definition governs the target (its legal scope), under a token budget of its own
(`ONTOLOGY_CONTEXT_TOKEN_BUDGET`), so the legal context budget, the chunking and the recovery are unchanged. Nothing is
sent when a job has no ontology: the request and the system prompt are then exactly those of a run without mappings.

`annotate(header, rules, context)` sets Rule JSON 3.0 `concept` (reserved for ontology mapping; consumers such as a twin
binding may read it as an exact identifier) on an entity or fact only where all of these hold:
- a reviewer accepted `skos:exactMatch`, and it is the definition's only exact match;
- the definition applies to the whole document and is not marked as uncertain;
- a `definition` rule cites the definition's element and is attributable to that one definition (its name or its text
  is the defined term);
- no other definition claims the same name with another concept.

A close, broad, narrow or related match is never written as `concept`, and neither is anything the model wrote (the
runner removes it). A concept no current mapping confirms is removed from the rule set.
"""

from __future__ import annotations

import json
import logging
import re
from dataclasses import dataclass, field
from pathlib import Path

from odos.ontology_mapping import store
from odos.ontology_mapping.model import Decision, Ontology
from odos.ontology_mapping.text import STOPWORDS, fold, tokens

log = logging.getLogger("odos.ontology_mapping")

ONTOLOGY_CONTEXT_TOKEN_BUDGET = 2_000
DEFINITION_TEXT_LIMIT = 700
CONCEPT_KINDS = {"class": "entities", "concept": "entities", "property": "facts", "enum": "facts"}
# uncertainty flags of a definition that concern what it means or where it applies (spans_pages and abbreviation do not)
MEANING_UNCERTAINTY = {"scope_default", "duplicate_term", "deeming", "extension", "missing_definition_text", "ambiguous_term",
                       "external_definition"}
CONCEPT_POLICY = ("concept is set only for a skos:exactMatch accepted by a reviewer, the only exact match of a definition that "
                  "applies to the whole document and is not marked as uncertain, on the entity or fact that a definition rule "
                  "citing the definition's element defines; every other concept is removed")

SYSTEM_NOTE = """ONTOLOGY MAPPINGS. `context.ontologyMappings` lists links a reviewer approved, or the matcher accepted for an unambiguous name match, between terms the document defines and an ontology the user supplied. Use them only to understand and consistently name the entities and facts of those terms. They are not legal text: never cite them, never take a condition, value or obligation from an ontology label or description, and never write `concept`. The relation says how far they agree: `skos:exactMatch` the reviewer judged them interchangeable; `skos:closeMatch` similar, not interchangeable; `skos:broadMatch` the ontology term is broader; `skos:narrowMatch` it is narrower; `skos:relatedMatch` only associated. Only an exact match is the same thing. The legal wording and its scope always prevail."""


@dataclass
class OntologyContext:
    ontology: dict
    mappingSetId: str
    entries: list[dict]
    excluded: dict[str, int] = field(default_factory=dict)
    definitionsState: str = "current"

    def __bool__(self) -> bool:
        return bool(self.entries)

    def summary(self) -> dict:
        return {"ontology": self.ontology, "mappingSetId": self.mappingSetId, "definitionsState": self.definitionsState,
                "applicableMappings": sum(len(e["mappings"]) for e in self.entries),
                "definitionsWithMappings": len(self.entries), "excluded": dict(sorted(self.excluded.items())),
                "contextTokenBudget": ONTOLOGY_CONTEXT_TOKEN_BUDGET}


def _definitions(directory: Path) -> tuple[dict | None, str]:
    """The stored definitions while they are current for the effective Legal JSON; never extracts (no write)."""
    from odos.artifact_names import DEFINITIONS_JSON
    from odos.definitions import artifacts
    try:
        status = artifacts.definitions_status(directory)
    except artifacts.DefinitionsError:
        return None, "unavailable"
    if status["state"] != "current":
        return None, status["state"]
    try:
        return json.loads((directory / DEFINITIONS_JSON).read_text(encoding="utf-8")), "current"
    except (OSError, ValueError):
        return None, "unreadable"


def load(directory: Path | None) -> OntologyContext | None:
    """The applicable accepted mappings of a job (none, with the reason in `definitionsState`, when the definitions are
    not current or the stored mapping cannot be read), or None when it has no ontology."""
    if directory is None:
        return None
    directory = Path(directory)
    try:
        state, ontology = store.read(directory)
    except store.MappingError:  # extract without it, and say so in the preview and the report
        log.warning("the ontology mapping of %s cannot be read; extracting without it", directory.name)
        return OntologyContext({}, "", [], {}, "mapping_unreadable")
    if state is None or ontology is None:
        return None
    summary = {"id": ontology.id, "title": ontology.title, "version": ontology.version, "sha256": ontology.sha256, "format": ontology.format}
    decisions = [Decision.model_validate(d) for d in state.get("decisions", [])]
    accepted = [d for d in decisions if d.status == "accepted"]
    excluded: dict[str, int] = {}
    for d in decisions:
        if d.status != "accepted":
            excluded[d.status] = excluded.get(d.status, 0) + 1
    definitions, definitions_state = _definitions(directory)
    if definitions is None:
        if accepted:
            excluded["definitions_not_current"] = len(accepted)
        return OntologyContext(summary, state["mappingSetId"], [], excluded, definitions_state)
    entries = applicable_entries(accepted, ontology, definitions, excluded)
    return OntologyContext(summary, state["mappingSetId"], entries, excluded, "current")


def applicable_entries(accepted: list[Decision], ontology: Ontology, definitions: dict, excluded: dict[str, int] | None = None) -> list[dict]:
    """One entry per definition with accepted decisions that still apply (document order), each with its mappings.
    Decisions that no longer apply are counted in `excluded` by reason."""
    excluded = {} if excluded is None else excluded
    terms = ontology.by_id()
    by_definition: dict[str, list[dict]] = {}
    for d in accepted:
        reason = store.classify(d, ontology, definitions)
        if reason:
            excluded[reason] = excluded.get(reason, 0) + 1
            continue
        term = terms[d.objectId]  # type: ignore[index]
        name = lambda i: f"{terms[i].label} ({terms[i].curie})" if i in terms else i
        by_definition.setdefault(d.definitionId, []).append({
            "relation": d.predicate,  # its meaning is explained once, in SYSTEM_NOTE
            "ontologyTerm": {"id": term.id, "curie": term.curie, "kind": term.kind, "label": term.label,
                             **({"owner": name(term.owner)} if term.owner else {}),
                             **({"parents": [name(p) for p in term.parents]} if term.parents else {}),
                             **({"range": name(term.range)} if term.range else {})}})
        # no ontology description: ontologies written for a regulation carry thresholds, duties and citations there
        # ("Höhe > 22 m", "MBO § 2 Abs. 4"), and the legal text must stay the only source of requirements
    entries = []
    for definition in definitions.get("definitions", []):  # document order
        mappings = by_definition.get(definition["id"])
        if not mappings:
            continue
        term = definition["term"]
        entries.append({"definitionId": definition["id"], "term": term["original"],
                        "names": [n for n in dict.fromkeys([term["original"], term.get("citationForm"), *term.get("aliases", [])]) if n],
                        # the names that are formula symbols: looked for as written ("h", not "H" or "hat"); never sent
                        "symbols": sorted({*([term["original"]] if definition.get("category") == "symbol" else []),
                                           *(g["text"] for g in term.get("designations") or [] if g.get("type") == "symbol")}),
                        "elementId": definition["provenance"]["anchorElementId"],
                        "elementIds": definition["provenance"].get("elementIds", []),
                        "citation": definition["provenance"].get("citation"),
                        "definitionText": _cut(definition.get("text"), DEFINITION_TEXT_LIMIT),
                        "scope": {k: definition["scope"].get(k) for k in ("kind", "governsElementId")},
                        **({"uncertainty": definition["uncertainty"]} if definition.get("uncertainty") else {}),
                        **({"validation": "ambiguous"} if (definition.get("validation") or {}).get("status") == "ambiguous" else {}),
                        "mappings": sorted(mappings, key=lambda m: (m["ontologyTerm"]["id"], m["relation"]))})
    return entries


def _cut(text: str | None, limit: int) -> str | None:
    if text is None or len(text) <= limit:
        return text
    return text[: limit - 1].rstrip() + "…"


def _pattern(term: str) -> re.Pattern:
    words = [re.escape(w) + r"\w{0,3}" for w in term.split()]
    return re.compile(r"(?<!\w)" + r"\s+".join(words) + r"(?!\w)", re.IGNORECASE)


_OPERATOR = r"[=+·×*/<>≤≥^]"


def _symbol_pattern(symbol: str) -> re.Pattern:
    """A formula symbol as a word of its own, written exactly as it is defined: "die Steigung h muss", "2 h + a", not
    "H", "hat", a unit after a number ("24 h"), a list marker ("a)") or an abbreviation ("z. B."). A symbol that reads
    like a function word ("a", "in") counts only next to an operator ("a = 260 mm")."""
    s = re.escape(symbol)
    if fold(symbol) in STOPWORDS:
        return re.compile(rf"{_OPERATOR}\s*{s}(?![\w)])|(?<![\w.]){s}\s*{_OPERATOR}")
    return re.compile(rf"(?<![\w.])(?<!\d)(?<!\d\s){s}(?![\w)]|\.\s?[^\W\d_])")


def _used(entry: dict, wording: str) -> bool:
    """Whether the wording uses one of the entry's names: a term in any inflection, a symbol as written."""
    symbols = set(entry.get("symbols") or ())
    return any(_symbol_pattern(n).search(wording) if n in symbols else len(n) >= 2 and _pattern(n).search(wording) for n in entry["names"])


def select(context: OntologyContext | None, wording: str, framing: set[str], target_ids: set[str], supplied_ids: set[str],
           estimate_tokens) -> tuple[list[dict], list[dict]]:
    """(items for `context.ontologyMappings`, findings) for one target: the mappings of the terms it uses or defines,
    whose definitions govern it, within `ONTOLOGY_CONTEXT_TOKEN_BUDGET`. A definition already in the request (target or
    context) is referenced by its element, not repeated."""
    if not context:
        return [], []
    items, findings, used = [], [], 0
    for entry in context.entries:  # type: ignore[union-attr]
        defines_here = bool(set(entry["elementIds"] or [entry["elementId"]]) & target_ids)
        used_here = _used(entry, wording)
        if not (defines_here or used_here):
            continue
        governs = entry["scope"].get("governsElementId")
        if governs is not None and governs not in framing and not defines_here:
            findings.append({"context": "ontology", "definitionId": entry["definitionId"], "status": "out_of_scope",
                             "reason": "The term is used, but its definition governs another part of the document"})
            continue
        item = {k: v for k, v in entry.items() if k not in ("names", "elementIds", "symbols")}
        if entry["elementId"] in supplied_ids:
            item["definitionText"] = None
            item["definitionSupplied"] = "target" if entry["elementId"] in target_ids else "context"
        size = estimate_tokens(json.dumps(item, ensure_ascii=False))
        finding = {"context": "ontology", "definitionId": entry["definitionId"], "elementId": entry["elementId"],
                   "objectIds": [m["ontologyTerm"]["id"] for m in entry["mappings"]],
                   "relations": [m["relation"] for m in entry["mappings"]]}
        if used + size > ONTOLOGY_CONTEXT_TOKEN_BUDGET:
            findings.append({**finding, "status": "omitted", "reason": "The ontology mapping context exceeds its token budget"})
            continue
        used += size
        items.append(item)
        findings.append({**finding, "status": "included"})
    return items, findings


def _elements(src) -> set[str]:
    values = src if isinstance(src, list) else [src]
    out = set()
    for v in values:
        if isinstance(v, str):
            out.add(v)
        elif isinstance(v, dict) and isinstance(v.get("element"), str):
            out.add(v["element"])
    return out


def _same_name(defined: str, names: list[str]) -> bool:
    """The rule's name is one of the definition's names: the same stemmed words, up to an inflection suffix of at most
    three letters per word (aufenthaltsraum / Aufenthaltsräume, bauliche_anlage / Bauliche Anlagen)."""
    mine = tokens(defined, keep_stopwords=True)
    for name in names:
        theirs = tokens(name, keep_stopwords=True)
        if len(mine) == len(theirs) and all(
                (a.startswith(b) or b.startswith(a)) and abs(len(a) - len(b)) <= 3 and min(len(a), len(b)) >= 3
                for a, b in zip(mine, theirs)):
            return True
    return False


def _defined_by(rule: dict, entries: list[dict]) -> list[dict]:
    """The definitions a `definition` rule states: it cites the definition's element, and its name or its text is the
    defined term. More than one means the rule cannot be attributed."""
    elements = _elements(rule.get("src"))
    cited = [e for e in entries if elements & set(e["elementIds"] or [e["elementId"]])]
    named = [e for e in cited if _same_name(rule["defines"], e["names"])]
    if named:
        return named
    text = rule.get("text") if isinstance(rule.get("text"), str) else ""
    return [e for e in cited if any(_pattern(n).search(text) for n in e["names"] if len(n) >= 2)]


def _refusal(entry: dict, exact: list[dict]) -> str | None:
    if len(exact) > 1:
        return "the definition has more than one accepted exact match"
    if entry["scope"].get("governsElementId") is not None:
        return "the definition applies to a part of the document only, a rule set name to all of it"
    if set(entry.get("uncertainty") or ()) & MEANING_UNCERTAINTY or entry.get("validation") == "ambiguous":
        return "the definition is marked as uncertain"
    return None


def annotate(header: dict, rules: list[dict], context: OntologyContext | None) -> dict:
    """Set `concept` for reviewer-confirmed exact matches (see the module docstring) and remove every `concept` the
    current mappings do not confirm (a mapping reset or changed since an earlier run). Returns the `_generation` record,
    empty when there is no ontology and nothing was removed."""
    candidates, not_attached = [], []
    entries = context.entries if context else []
    for rule in rules:
        if rule.get("type") != "definition" or not isinstance(rule.get("defines"), str):
            continue
        defined = _defined_by(rule, entries)
        exact_of = {e["definitionId"]: [m for m in e["mappings"] if m["relation"] == "skos:exactMatch"] for e in defined}
        if not any(exact_of.values()):
            continue
        name = rule["defines"]
        if len(defined) > 1:
            not_attached.append({"rule": rule.get("id"), "defines": name, "definitionIds": sorted(exact_of),
                                 "reason": "the rule cannot be attributed to one definition"})
            continue
        entry, exact = defined[0], exact_of[defined[0]["definitionId"]]
        record = {"rule": rule.get("id"), "defines": name, "definitionId": entry["definitionId"], "concept": exact[0]["ontologyTerm"]["id"]}
        section = CONCEPT_KINDS.get(exact[0]["ontologyTerm"]["kind"])
        reason = _refusal(entry, exact)
        if reason is None and not (section and isinstance((header.get(section) or {}).get(name), dict)):
            reason = f"the rule set declares no {section[:-1] if section else 'entity or fact'} {name} for this kind of ontology term"
        if reason:
            not_attached.append({**record, "reason": reason})
        else:
            candidates.append((section, record))
    concepts: dict[tuple, set[str]] = {}
    for section, record in candidates:
        concepts.setdefault((section, record["defines"]), set()).add(record["concept"])
    attached, wanted = [], {}
    for section, record in candidates:
        if len(concepts[(section, record["defines"])]) > 1:  # two definitions claim the same name: none is attached
            not_attached.append({**record, "reason": "different exact matches would be attached to the same name"})
        else:
            wanted[(section, record["defines"])] = record["concept"]
            attached.append(record)
    removed = []
    for section in ("entities", "facts"):
        for name, declared in (header.get(section) or {}).items():
            if not isinstance(declared, dict):
                continue
            if (section, name) in wanted:
                declared["concept"] = wanted[(section, name)]
            elif "concept" in declared:
                removed.append({"section": section, "name": name, "concept": declared.pop("concept")})
    if context is None:
        return {"conceptsRemoved": removed} if removed else {}
    return {**context.summary(), "conceptsAttached": attached, "conceptsNotAttached": not_attached,
            **({"conceptsRemoved": removed} if removed else {}), "conceptPolicy": CONCEPT_POLICY}
