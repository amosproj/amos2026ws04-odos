"""The provisions a request is about: the token estimate, the Legal JSON reduced to selected elements
(`scope_document`) and what the model is given of the document (`target_input`)."""

from __future__ import annotations

import math

from odos.llm.errors import InvalidScopeError, NotApplicableError

CHARS_PER_TOKEN = 3  # deliberately low (German legal text and JSON syntax run at about 3 to 4): the check errs towards "too large"


def estimate_tokens(text: str) -> int:
    """A cautious upper estimate; the real count is `usage.inputTokens` of the response."""
    return math.ceil(len(text) / CHARS_PER_TOKEN)


# the document-level fields kept when only selected provisions are sent (front matter and table of contents are left out)
METADATA_KEYS = ("schemaVersion", "id", "title", "shortTitle", "documentType", "nativeDocumentType", "legalSystem", "language",
                 "version", "publicationDate", "adoptionDate", "subject", "identifiers", "pageCount")


def _walk(nodes: list[dict]):
    for node in nodes:
        yield node
        yield from _walk(node.get("children", []))


def _prune(node: dict, selected: set[str], inside: bool = False) -> dict | None:
    """The selected subtrees with their ancestors; ancestors keep their own fields but only the children on the path."""
    inside = inside or node["id"] in selected
    kept = [k for child in node.get("children", []) if (k := _prune(child, selected, inside))]
    if not inside and not kept:
        return None
    out = {k: v for k, v in node.items() if k != "children"}
    if kept:
        out["children"] = kept
    return out


def scope_document(legal_json: dict, element_ids: list[str]) -> dict:
    """The Legal JSON reduced to the given elements (each with its whole subtree) and their ancestors. Structure, IDs and
    page numbers of the kept nodes are unchanged; sentences and footnotes are kept where they belong to kept nodes."""
    structure = legal_json.get("structure") or []
    known = {n["id"] for n in _walk(structure)}
    unknown = [i for i in element_ids if i not in known]
    if unknown:
        raise InvalidScopeError(f"Not an element ID of this document: {', '.join(unknown)}")
    pruned = [p for top in structure if (p := _prune(top, set(element_ids)))]
    kept = {n["id"] for n in _walk(pruned)}
    scoped = {k: legal_json[k] for k in METADATA_KEYS if k in legal_json}
    scoped["structure"] = pruned
    scoped["sentences"] = [s for s in legal_json.get("sentences", []) if s.get("ranges") and all(r["elementId"] in kept for r in s["ranges"])]
    scoped["footnotes"] = [f for f in legal_json.get("footnotes", []) if any(a in kept for a in f.get("anchorElementIds", []))]
    return scoped


def target_input(legal_json: dict, element_ids: list[str] | None = None) -> tuple[dict, str | list[str]]:
    """What the model is given of the document (the LLM input after reduction and applicability filtering, reduced to the
    selected provisions with their ancestors) and the scope ("document" or the remaining IDs). Raises `InvalidScopeError`
    for an ID that is not in the document and `NotApplicableError` when the filtering leaves nothing."""
    if not legal_json.get("structure"):
        raise InvalidScopeError("The Legal JSON has no structure to extract rules from.")
    from odos.llm.inputs.artifacts import build_inputs
    if element_ids:  # strict: an ID that is not in the document is refused before anything is filtered
        known = {n["id"] for n in _walk(legal_json["structure"])}
        unknown = [i for i in element_ids if i not in known]
        if unknown:
            raise InvalidScopeError(f"Not an element ID of this document: {', '.join(unknown)}")
    _, effective, _ = build_inputs(legal_json)
    if not effective.get("structure"):
        raise NotApplicableError("No provisions remain after LLM input reduction and applicability filtering.")
    if element_ids:
        # known IDs that the applicability filter removed are not applicable, not unknown
        remaining = {n["id"] for n in _walk(effective["structure"])}
        element_ids = [i for i in element_ids if i in remaining]
        if not element_ids:
            raise NotApplicableError("The selected provisions were removed by applicability filtering.")
    return (scope_document(effective, element_ids), list(element_ids)) if element_ids else (effective, "document")
