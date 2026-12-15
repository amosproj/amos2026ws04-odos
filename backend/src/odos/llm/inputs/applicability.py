"""V2: optional project-scope exclusions; keep all V1 provisions by default.

The former Excel exclusions are disabled. Role-based applicability is not yet
implemented. These lists are configuration, not a legal applicability decision;
only explicitly configured provisions of the two identified documents are removed.
"""
from copy import deepcopy

from odos.llm.inputs.common import prune_document

POLICY_SOURCE = "backend/src/odos/llm/inputs/applicability.py"
# Keep these sets empty to retain every provision that survives V1.
# For a future reviewed exclusion, add its number as a string, e.g. {"24"}.
# These lists do not read an Excel file and do not assign applicability roles.
EU_ARTICLES: set[str] = set()
MBO_SECTIONS: set[str] = set()
MBO_ANNEXES: set[str] = set()


def policy_for(document):
    identity = str(document.get("id", "")).lower()
    title = str(document.get("title", "")).lower()
    number = (document.get("identifiers") or {}).get("documentNumber")
    if (identity == "verordnung-2023-1230" or number == "2023/1230") and document.get("documentType") == "eu_regulation":
        return "eu-machinery-2023-1230"
    if identity == "mbo" and "musterbauordnung" in title:
        return "musterbauordnung"
    return None


def apply_applicability(document):
    policy = policy_for(document)
    configured = (policy == "eu-machinery-2023-1230" and bool(EU_ARTICLES)
                  or policy == "musterbauordnung" and bool(MBO_SECTIONS or MBO_ANNEXES))
    if not configured:
        # A true pass-through: do not clean indexes or otherwise alter V1 here.
        return deepcopy(document), {"policy": policy, "source": POLICY_SOURCE,
                                    "mode": "keep_all", "removed": []}

    def exclude(node):
        kind, number = node.get("type"), str(node.get("number", "")).lower()
        if policy == "eu-machinery-2023-1230" and kind == "article" and number in EU_ARTICLES:
            return "Configured project-scope article exclusion"
        if policy == "musterbauordnung":
            if kind == "section" and number in MBO_SECTIONS:
                return "Configured project-scope section exclusion"
            if kind == "annex" and number in MBO_ANNEXES:
                return "Configured project-scope annex exclusion"
        return None

    result, removed = prune_document(document, exclude)
    return result, {"policy": policy, "source": POLICY_SOURCE,
                    "mode": "configured_exclusions", "removed": removed}
