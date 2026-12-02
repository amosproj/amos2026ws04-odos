"""Which text of a technical standard (Legal JSON `documentType: technical_standard`) is informative.

By the drafting conventions of standards, forewords, introductions, notes, examples,
bibliographies, indexes and annexes marked "informative" state no requirements. Other document types are not affected.
"""

from odos.llm_input.common import walk

# units that never hold a requirement and are not needed to read one: they are left out of the model input
OMITTED_TYPES = {"foreword", "introduction", "bibliography", "index"}
# units that stay in the model input as context, although no requirement can come from them
CONTEXT_ONLY_TYPES = {"note", "example"}


def is_technical_standard(legal_json: dict) -> bool:
    return legal_json.get("documentType") == "technical_standard"


def informative_elements(legal_json: dict) -> dict[str, str]:
    """{element ID: why it is informative} for every element of a technical standard that lies in informative text."""
    if not is_technical_standard(legal_json):
        return {}
    found: dict[str, str] = {}
    for node in walk(legal_json.get("structure", [])):
        if node.get("type") in OMITTED_TYPES | CONTEXT_ONLY_TYPES:
            reason = node["type"]
        elif node.get("classification") == "informative":
            reason = f"informative {node.get('type')}"
        else:
            continue
        for inner in walk([node]):
            found.setdefault(inner["id"], reason)
    return found
