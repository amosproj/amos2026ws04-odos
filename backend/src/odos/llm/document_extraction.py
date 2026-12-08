"""The parts of a rule extraction and their context: which provisions are sent together (`plan_chunks`) and what each
request is given besides its target (`prepare_chunk`), plus the per-part status of a run (`extraction_status`).

Each target receives, as context and under one token budget (`CONTEXT_TOKEN_BUDGET`), in this order: the elements its
text refers to (German "§ 6 Abs. 2", EU "Artikel 10 Absatz 3"/"Anhang IV Teil A", and the references resolved by the
parser in Legal JSON `crossReferences`), the provisions elsewhere that make an exception to it ("abweichend von § 5",
"Article 7 shall not apply"), the provisions that state where the document or the part containing the target applies
(recognised by their title), and the definitions of terms the target uses. Nothing is followed recursively. What does not
fit, cannot be resolved or is uncertain is reported in the chunk's `contextFindings`.

The extraction of the parts is `odos.rule_json.extraction`.
"""

from __future__ import annotations

import copy
import json
import re
from dataclasses import dataclass, replace

from odos.llm_input.artifacts import build_inputs
from odos.llm_input.technical_standard import is_technical_standard
from odos.llm.source_checks import SCOPE_TITLE
from odos.llm.rule_extraction import (
    DocumentTooLargeError, InvalidScopeError, NotApplicableError, PreparedRequest, _walk, estimate_tokens, scope_document,
    target_input,
)


class ExtractionStopped(Exception):
    """Cooperative stop before a new model request; completed responses remain usable."""


COMPLETE_RESPONSES = ("complete", "repaired", "empty")  # a part's answer was read in full

RESPONSE_ACTIONS = {  # what to do about a part whose answer is not complete (`COMPLETE_RESPONSES`)
    "partially_recovered": "Only the records before a defect in the model's answer were kept; the rest of the answer is "
                           "lost. Run this part again; the raw answer is kept in the report.",
    "unreadable": "The model's answer is not valid JSON and could not be repaired; no records were kept. Run this part "
                  "again; the raw answer is kept in the report.",
    "truncated": "The answer reached the output token limit and its rest is lost. Split this part into smaller targets "
                 "or raise ODOS_BEDROCK_MAX_TOKENS before running it again.",
    "not_sent": "The request would exceed the model's context window and was not sent. Select a smaller part.",
    "request_failed": "Retry this target; its extraction has not completed.",
}


def _uncited_normative(entry: dict) -> int:
    return len(entry.get("report", {}).get("checks", {}).get("coverage", {}).get("uncitedNormative", []))


def extraction_status(entries: list[dict]) -> dict:
    """Per part: what became of the model's answer and what to do, for the reviewer (`_generation.extractionStatus`).
    Advisory flags of single records are not part of it."""
    parts = []
    for e in entries:
        label = e.get("chapterPath") or [{}]
        last = label[-1] if isinstance(label[-1], dict) else {}
        rounds = e.get("report", {}).get("rounds") or [{}]
        parts.append({"targetId": e["targetId"], "label": " ".join(str(last.get(k)) for k in ("number", "title") if last.get(k)),
                      "status": e["status"], "response": e.get("response"), "ruleCount": e.get("ruleCount"),
                      "reason": rounds[-1].get("parseError") or e.get("errorType"),
                      "quoteRepairs": e.get("report", {}).get("quoteRepairs", 0), "uncitedNormative": _uncited_normative(e),
                      **{k: e[k] for k in ("actionRequired", "notice") if e.get(k)}})
    count = lambda *statuses: sum(p["status"] in statuses for p in parts)
    return {"complete": not count("failed", "partial", "stopped"), "failed": count("failed"), "partial": count("partial"),
            "stopped": count("stopped"), "repaired": sum(p["response"] == "repaired" for p in parts),
            "empty": sum(p["response"] == "empty" for p in parts),
            "withUncitedNormativeText": sum(bool(p["uncitedNormative"]) for p in parts), "parts": parts}


def _chunk_status(response: str, rule_count: int) -> str:
    """"completed" for a complete answer (also a repaired or empty one), "partial" when only some of its records were
    kept, "failed" when none were."""
    if response in COMPLETE_RESPONSES:
        return "completed"
    return "partial" if rule_count and response in ("partially_recovered", "truncated") else "failed"


CONTEXT_TOKEN_BUDGET = 12_000
# estimated input tokens of one target of a technical standard; larger subtrees are divided so the answer is not cut off
STANDARD_TARGET_TOKEN_BUDGET = 4_000
REFERENCE = re.compile(r"(?<!§)§(?!§)\s*(\d+[a-z]?)(?:\s*Abs(?:atz|\.)?\s*(\d+[a-z]?))?", re.I)  # "Abs. 2", "Absatz 2"
# another statute: an abbreviation ("BauGB", "VwVfG") or a named act ("der Strafprozessordnung", "des Bundesministergesetzes")
EXTERNAL = re.compile(r"\s*(?:(?:Satz|Nr\.)\s*\d+\s*)*(?:BauGB|BGB|GG|VwVfG|[A-ZÄÖÜ][A-Za-zÄÖÜäöü]*G(?:B|O)?\b|"
                      r"(?:der|des)\s+(?!Verordnung\b)[A-ZÄÖÜ][a-zäöüß]+(?:gesetz(?:es|buch(?:es)?)?|ordnung)\b)")
# an EU act cites its own articles and annexes; a citation of another act ("Artikel 5 der Verordnung (EU) 2019/1020",
# "Article 290 TFEU") is external and stays unresolved
EU_REFERENCE = re.compile(r"\b(Artikel|Article|Anhang|Annex)\s+(\d+[a-z]?|[IVXLC]+)\b(?:\s*Absatz\s+(\d+)|\((\d+)\)|\s+(?:Teil|Part)\s+([A-Z])\b)?")
EU_EXTERNAL = re.compile(r"\s*(?:(?:Absatz|Unterabsatz|Buchstabe|Nummer|point|paragraph)\s+\S+\s*)*(?:der|des|of|to)\s+"
                         r"(?:(?:Durchführungs|Delegierten\s+)?Verordnung|Richtlinie|Beschluss|(?:Implementing\s+|Delegated\s+)?"
                         r"Regulation|Directive|Decision|Vertrags?|Treaty)|\s*(?:AEUV|EUV|TFEU|TEU)\b", re.I)
COMPOUND = re.compile(r"\s*(?:bis|und|oder|to|and|or|,|–|-)\s*\d")
# a national act cites its own annex: "Anlage 2", "Anhang 3 Nummer 4.1", or (in an act with exactly one annex) "des
# Anhangs Nummer 3.4" / "im Anhang". "Anlage" without a number is a facility in German building law, not a citation.
NATIONAL_ANNEX = re.compile(r"\b(?:(Anlage)|Anh(?:ang|anges|angs))\b(?:\s+(\d+[a-z]?|[IVX]+)\b)?"
                            r"(?:\s+(?:Nummer|Nr\.)\s*(\d+(?:\.\d+)*)(?:\s+(?:Absatz|Abs\.)\s*(\d+))?)?")
# the same citation with the Nummer first: "Nummer 4.2 Absatz 1 des Anhangs", "Nr. 3 der Anlage 2"
NATIONAL_ANNEX_ITEM = re.compile(r"\b(?:Nummer|Nr\.)\s*(\d+(?:\.\d+)*)(?:\s+(?:Absatz|Abs\.)\s*(\d+))?(?:\s+(?:Satz|S\.)\s*\d+)?"
                                 r"\s+(?:des\s+Anh(?:anges|angs)|der\s+(Anlage))\b(?:\s+(\d+[a-z]?|[IVX]+)\b)?")
# a dotted Nummer without the annex ("nach Nummer 6.1"): an annex heading when exactly one annex heading has the number
ANNEX_SECTION = re.compile(r"\b(?:Nummer|Nr\.)\s*(\d+(?:\.\d+)+)(?:\s+(?:Absatz|Abs\.)\s*(\d+))?\b(?!\.\d)")
ANNEX_WORD_BEFORE = re.compile(r"\bAnh(?:ang|anges|angs)(?:\s+(?:\d+[a-z]?|[IVX]+))?\s+$|\bAnlage\s+(?:\d+[a-z]?|[IVX]+)\s+$")
NATIONAL_ITEM_BEFORE = re.compile(r"(?:Nummer|Nr\.)\s*\d+(?:\.\d+)*(?:\s+(?:Absatz|Abs\.)\s*\d+)?(?:\s+(?:Satz|S\.)\s*\d+)?\s+(?:des|der)\s+$")
# an annex of another act: "Anhang II der Richtlinie 89/654/EWG", "Anhang IV der Verordnung (EU) ..."
FOREIGN_ANNEX = re.compile(r"\s*(?:der|des)\s+(?:Richtlinie|Verordnung\s*\(|Durchführungsverordnung|Beschlusses?|Entscheidung)")
# a provision makes an exception to the provision it cites when the citation follows a derogation ("abweichend von
# § 5", "by way of derogation from Article 7(2)") or is followed by its non-application ("§ 5 Abs. 1 gilt nicht für",
# "Article 7 shall not apply"). Other exception wording in the citing sentence is uncertain (reported, never supplied),
# unless the sentence clearly excepts another provision ("Absatz 2 gilt nicht für Vorbauten im Sinne des § 6").
DEROGATION = (r"(?:abweichend von|in Abweichung von|Ausnahmen? von|ungeachtet|by way of derogation from|in derogation from|"
              r"derogating from|notwithstanding|as an exception to)")
NON_APPLICATION = (r"(?:(?:gilt|gelten)\b[^.;:,]{0,80}?\bnicht\b|(?:ist|sind)\b[^.;:,]{0,80}?\bnicht anzuwenden\b|"
                   r"(?:findet|finden)\b[^.;:,]{0,80}?\bkeine Anwendung\b|(?:shall|does|do)\s+not\s+apply\b|(?:is|are)\s+not\s+applicable\b)")
DEROGATING = re.compile(DEROGATION + r"\s+(?:(?:den|dem|der|des|die|the)\s+)?(?:(?:Vorschriften|Bestimmungen|Anforderungen|"
                        r"Regelungen|provisions?|requirements?)\s+(?:des|der|nach|in|aus|of)\s+)?$", re.I)
DISAPPLYING = re.compile(r"(?:\s*(?:Satz|Nr\.|Nummer|Buchstabe|Unterabsatz|sentence|point|subparagraph)\s+\S+)*\s*" + NON_APPLICATION, re.I)
CLEAR_EXCEPTION = re.compile(r"\b" + DEROGATION + r"\b|\b" + NON_APPLICATION, re.I)
EXCEPTION_WORDING = re.compile(r"\b(?:Ausnahmen?|ausgenommen|abweichend|Abweichung|ungeachtet|nicht anzuwenden|keine Anwendung|"
                               r"exceptions?|except|exempt\w*|derogat\w*|notwithstanding)\b", re.I)
SENTENCE_END = re.compile(r"[.;!?](?=\s+[A-ZÄÖÜ(„\"])")
# titles of the provisions that define the terms of a document (those that state its scope: `SCOPE_TITLE`)
DEFINITIONS_TITLE = re.compile(r"^\s*(?:Begriffe|Begriffsbestimmungen|Definitionen|Definitions|Terms and definitions)\b", re.I)
# the term at the start of a definition: „Maschine“ bezeichnet ...; Gebäude sind ...; Bauliche Anlagen im Sinne ... sind ...
QUOTED_TERM = re.compile(r"^\s*(?:\d+\s+)?[„\"“‚‘']([^“”\"'‘’]{2,80})[“”\"'‘’]")
STATED_TERM = re.compile(r"^\s*(?:\d+\s+)?(?:(?:Ein|Eine|Der|Die|Das|A|An|The)\s+)?((?:[A-ZÄÖÜ][\w-]+\s+){0,2}[A-ZÄÖÜ][\w-]+)\s+(?:im Sinne [^,.;]{3,60}?\s+)?(?:sind|ist)\s")


@dataclass
class Chunk:
    id: str
    kind: str
    target: dict
    path: list[dict]
    selected_ids: list[str] | None = None


def _is_provision(node: dict) -> bool:
    return (node.get("type") == "section" or node.get("germanType") == "Paragraph"
            or str(node.get("marker", "")).startswith("§")
            or bool(re.search(r"/par-\d+[a-z]?$", node["id"])))


def _own_scope(document: dict, ids: set[str]) -> dict:
    """Keep only selected own-text nodes and their ancestor paths, not whole subtrees."""
    def prune(node):
        children = [p for n in node.get("children", []) if (p := prune(n))]
        if node["id"] not in ids and not children:
            return None
        out = {k: copy.deepcopy(v) for k, v in node.items() if k != "children"}
        if node["id"] not in ids:
            out.pop("text", None)
        if children:
            out["children"] = children
        return out
    out = copy.deepcopy(document)
    out["structure"] = [p for n in document["structure"] if (p := prune(n))]
    kept = {n["id"] for n in _walk(out["structure"])}
    out["sentences"] = [s for s in document.get("sentences", []) if s.get("ranges")
                        and all(r["elementId"] in kept for r in s["ranges"])]
    out["footnotes"] = [f for f in document.get("footnotes", [])
                        if any(i in kept for i in f.get("anchorElementIds", []))]
    return out


def _target_scope(document: dict, root: dict) -> dict:
    """Ancestor headings are context; their separately owned prose is not a target."""
    target = scope_document(document, [root["id"]])
    owned = {n["id"] for n in _walk([root])}
    for node in _walk(target["structure"]):
        if node["id"] not in owned:
            node.pop("text", None)
    target["sentences"] = [s for s in target.get("sentences", [])
                           if all(r["elementId"] in owned for r in s.get("ranges", []))]
    target["footnotes"] = [f for f in target.get("footnotes", [])
                           if any(i in owned for i in f.get("anchorElementIds", []))]
    return target


def _standard_chunks(scoped: dict) -> list[Chunk]:
    """Targets of a technical standard, in source order. It has no § or article, its clauses nest to any depth and one
    top-level clause can be far too large for one answer: a subtree within the budget stays one target, a larger one is
    divided between its children, and consecutive children that fit together share a target."""
    chunks: list[Chunk] = []

    def part(node):
        return {k: node[k] for k in ("id", "type", "number", "title") if k in node}

    def size(node):
        return estimate_tokens(json.dumps(node, ensure_ascii=False, separators=(",", ":")))

    def emit(group, ancestors):
        ids = [n["id"] for n in group]
        target = scope_document(scoped, ids)
        owned = {n["id"] for n in _walk(group)}
        for node in _walk(target["structure"]):
            if node["id"] not in owned:
                node.pop("text", None)
        kind = "provision" if len(group) == 1 and group[0].get("type") in ("clause", "definition") else "non_provision"
        path = ancestors + ([part(group[0])] if len(group) == 1 else [])
        chunks.append(Chunk(ids[0], kind, target, path, ids))

    def visit(node, ancestors):
        if size(node) <= STANDARD_TARGET_TOKEN_BUDGET or not node.get("children"):
            emit([node], ancestors)
            return
        path = ancestors + [part(node)]
        if node.get("text") or node.get("rows"):
            chunks.append(Chunk(node["id"], "non_provision", _own_scope(scoped, {node["id"]}), path, [node["id"]]))
        group, used = [], 0
        for child in node["children"]:
            child_size = size(child)
            if group and used + child_size > STANDARD_TARGET_TOKEN_BUDGET:
                emit(group, path)
                group, used = [], 0
            if child_size > STANDARD_TARGET_TOKEN_BUDGET:
                visit(child, path)
            else:
                group.append(child)
                used += child_size
        if group:
            emit(group, path)

    for top in scoped["structure"]:
        visit(top, [])
    return chunks


def plan_chunks(legal: dict, element_ids: list[str] | None = None) -> tuple[dict, list[Chunk]]:
    """Partition the requested tree in source order, including text outside any §.

    A narrower selection (for example one Absatz) stays narrow; it is never expanded
    to the whole containing §. Overlapping selections are collapsed by scope_document.
    """
    if not legal.get("structure"):
        raise InvalidScopeError("The Legal JSON has no structure to extract rules from.")
    if element_ids:
        known = {n["id"] for n in _walk(legal["structure"])}
        unknown = [i for i in element_ids if i not in known]
        if unknown:
            raise InvalidScopeError(f"Not an element ID of this document: {', '.join(unknown)}")
    _, effective, _ = build_inputs(legal)
    if not effective.get("structure"):
        raise NotApplicableError("No provisions remain in LLM input V2.")
    if element_ids:
        remaining = {n["id"] for n in _walk(effective["structure"])}
        element_ids = [i for i in element_ids if i in remaining]
        if not element_ids:
            raise NotApplicableError("The selected provisions were removed by applicability filtering.")
    scoped = scope_document(effective, element_ids) if element_ids else effective
    chunks: list[Chunk] = []

    def visit(node, ancestors):
        path = ancestors + [{k: node[k] for k in ("id", "type", "number", "title") if k in node}]
        if _is_provision(node):
            chunks.append(Chunk(node["id"], "provision", _target_scope(scoped, node), path))
            return
        # Container text has its own ownership; chapter titles are contextual only.
        if node.get("text"):
            chunks.append(Chunk(node["id"], "non_provision", _own_scope(scoped, {node["id"]}), path))
        for child in node.get("children", []):
            visit(child, path)

    if is_technical_standard(scoped):
        return scoped, _standard_chunks(scoped)

    for top in scoped["structure"]:
        # An annex without § nodes is a single explicit fallback target.
        if not any(_is_provision(n) for n in _walk([top])):
            chunks.append(Chunk(top["id"], "non_provision", scope_document(scoped, [top["id"]]),
                                [{k: top[k] for k in ("id", "type", "number", "title") if k in top}]))
        else:
            visit(top, [])
    if not chunks:
        raise InvalidScopeError("The selected scope contains no extraction targets.")
    return scoped, chunks


def _number(node: dict) -> str | None:
    marker = re.search(r"§\s*(\d+[a-z]?)", str(node.get("marker", "")), re.I)
    identifier = re.search(r"/par-(\d+[a-z]?)$", node["id"], re.I)
    return (marker or identifier).group(1).lower() if marker or identifier else str(node.get("number", "")).lower() or None


def _resolve_section(match: re.Match, text: str, provisions: dict[str, list[dict]]) -> tuple[dict | None, str | None]:
    """(element, None) for a "§ 6 Abs. 2" citation of the document's own provisions, or (None, why not)."""
    number, subsection = match.groups()
    tail = text[match.end():]
    if EXTERNAL.match(tail) or COMPOUND.match(tail):
        return None, "External or compound citation is not resolved automatically"
    options = provisions.get(number.lower(), [])
    if len(options) != 1:
        return None, "Referenced § is missing or ambiguous"
    if not subsection:
        return options[0], None
    options = [n for n in _walk([options[0]]) if n.get("type") == "subsection"
               and (str(n.get("number", "")) == subsection or n.get("marker") == f"({subsection})" or n["id"].endswith(f"/abs-{subsection}"))]
    return (options[0], None) if len(options) == 1 else (None, "Referenced Absatz is missing or ambiguous")


def _resolve_eu(match: re.Match, text: str, units: dict[tuple[str, str], dict]) -> tuple[dict | None, str | None]:
    """(element, None) for an EU act's own article (with paragraph) or annex (with part), or (None, why not). A citation
    of another act and a list or range are not resolved."""
    word, number, paragraph, part = match.group(1).lower(), match.group(2).lower(), match.group(3) or match.group(4), match.group(5)
    tail = text[match.end():]
    if EU_EXTERNAL.match(tail) or COMPOUND.match(tail):
        return None, "External or compound citation is not resolved automatically"
    selected = units.get(("annex" if word in ("anhang", "annex") else "article", number))
    if selected and (paragraph or part):
        kind, wanted = ("paragraph", paragraph) if paragraph else ("part", part)
        selected = next((n for n in selected.get("children", []) if n.get("type") == kind and str(n.get("number", "")) == wanted), None)
    return (selected, None) if selected else (None, "Referenced article, paragraph, annex or part is missing")


def _resolve_national_annex(match: re.Match, text: str, annexes: list[dict]) -> tuple[dict | None, str | None]:
    """(element, None) for a national act's citation of its own annex (with a Nummer and an Absatz), or (None, why
    not)."""
    anlage, number, item, paragraph = match.groups()
    if anlage and not number:
        return None, None  # "Anlage" alone is a word, not a citation: nothing to report
    if NATIONAL_ITEM_BEFORE.search(text[max(0, match.start() - 80):match.start()]):
        return None, None  # "Nummer 4.2 Absatz 1 des Anhangs": resolved as a whole by `NATIONAL_ANNEX_ITEM`
    if EXTERNAL.match(text[match.end():]) or FOREIGN_ANNEX.match(text[match.end():]):
        return None, "External or compound citation is not resolved automatically"
    return _annex_item(annexes, number, item, paragraph)


def _resolve_national_annex_item(match: re.Match, text: str, annexes: list[dict]) -> tuple[dict | None, str | None]:
    """"Nummer 4.2 Absatz 1 des Anhangs", "Nr. 3 der Anlage 2": the Nummer (and its Absatz) of the act's own annex."""
    item, paragraph, anlage, number = match.groups()
    if anlage and not number and len(annexes) != 1:
        return None, None
    if EXTERNAL.match(text[match.end():]) or FOREIGN_ANNEX.match(text[match.end():]):
        return None, "External or compound citation is not resolved automatically"
    return _annex_item(annexes, number, item, paragraph)


def _resolve_annex_section(match: re.Match, text: str, annexes: list[dict]) -> tuple[dict | None, str | None]:
    """"nach Nummer 6.1": the annex heading of that number, when exactly one annex heading has it (a dotted number
    is never a Nummer of a § list)."""
    item, paragraph = match.groups()
    if ANNEX_WORD_BEFORE.search(text[max(0, match.start() - 30):match.start()]) or NATIONAL_ANNEX_ITEM.match(text, match.start()):
        return None, None  # "Anhang Nummer 1.3", "Nummer 4.2 Absatz 1 des Anhangs": cited with the annex
    if re.match(r"(?:\s+(?:Absatz|Abs\.)\s*\d+)?(?:\s+(?:Satz|S\.)\s*\d+)?\s+(?:des|der)\s", text[match.end():]):
        return None, None  # a Nummer of another act or provision
    found = [n for a in annexes for n in _walk(a.get("children") or []) if n.get("type") == "heading" and str(n.get("number")) == item]
    if not found:
        return None, None
    if len(found) > 1:
        return None, "Referenced annex section is ambiguous"
    return _with_paragraph(found[0], paragraph), None


def _with_paragraph(node: dict, paragraph: str | None) -> dict:
    if not paragraph:
        return node
    return next((c for c in node.get("children") or [] if c.get("type") == "subsection" and str(c.get("number")) == paragraph), node)


def _annex_item(annexes: list[dict], number: str | None, item: str | None, paragraph: str | None) -> tuple[dict | None, str | None]:
    if number:
        options = [a for a in annexes if str(a.get("number", "")).lower() == number.lower()
                   or re.search(rf"\b{re.escape(number)}\b", str(a.get("title") or "")) and len(annexes) > 1]
    else:
        options = annexes if len(annexes) == 1 else []
    if len(options) != 1:
        return None, "Referenced annex is missing or ambiguous"
    if not item:
        return options[0], None
    found = [n for n in _walk(options[0].get("children") or []) if str(n.get("number", "")).rstrip(".") == item]
    if len(found) > 1:  # a numbered section "1" and a Nummer "1." of a list inside the annex: the section
        found = [n for n in found if n.get("type") == "heading"]
    if len(found) != 1:
        return options[0], None  # the Nummer is not a node of its own: the annex
    return _with_paragraph(found[0], paragraph), None


def _citation_formats(legal: dict) -> list[tuple[re.Pattern, object]]:
    """The citation formats of the document's own provisions, each with the function that resolves a match: "§ 6
    Abs. 2" in any document, "Artikel 10 Absatz 3" and "Anhang IV Teil A" in an EU act. Each format keeps its own
    recognition; the parser's `crossReferences` are already resolved and are used as they are."""
    provisions: dict[str, list[dict]] = {}
    units: dict[tuple[str, str], dict] = {}
    for node in _walk(legal["structure"]):
        if _is_provision(node) and (number := _number(node)):
            provisions.setdefault(number, []).append(node)
        if node.get("type") in ("article", "annex") and node.get("number"):
            units[("annex" if node["type"] == "annex" else "article", str(node["number"]).lower())] = node
    formats = [(REFERENCE, lambda match, text: _resolve_section(match, text, provisions))]
    if legal.get("legalSystem") == "eu" or str(legal.get("documentType", "")).startswith("eu_"):
        formats.append((EU_REFERENCE, lambda match, text: _resolve_eu(match, text, units)))
    elif ((legal.get("legalSystem") == "de" or str(legal.get("documentType", "")).startswith("de_"))  # a standard's parser resolves its own
          and (annexes := [n for n in _walk(legal["structure"]) if n.get("type") == "annex"])):
        formats.append((NATIONAL_ANNEX, lambda match, text: _resolve_national_annex(match, text, annexes)))
        formats.append((NATIONAL_ANNEX_ITEM, lambda match, text: _resolve_national_annex_item(match, text, annexes)))
        if any(n.get("type") == "heading" for a in annexes for n in _walk(a.get("children") or [])):
            formats.append((ANNEX_SECTION, lambda match, text: _resolve_annex_section(match, text, annexes)))
    return formats


def _incoming_exceptions(legal: dict, formats: list, owned: set[str]) -> tuple[list[dict], list[dict]]:
    """Elements outside the target that make an exception to it, and those whose relation to it is uncertain, each as
    {elementId, excepts, citation}. A citation concerns the target when the cited element contains target text (an
    exception to "§ 5" also concerns a target "§ 5 Abs. 2"). Only the wording around the citation decides; the cited
    direction matters ("§ 6 gilt nicht für Anlagen nach § 2" excepts § 6, not § 2)."""
    nodes = {n["id"]: n for n in _walk(legal["structure"])}
    by_source: dict[str, list[dict]] = {}
    for ref in legal.get("crossReferences", []):
        if ref.get("status") == "resolved" and ref.get("targetElementId") in nodes and "start" in ref:
            by_source.setdefault(ref["sourceElementId"], []).append(ref)
    # sentence spans from the Legal JSON sentence index; punctuation only where a text has none
    spans: dict[str, list[tuple[int, int]]] = {}
    for sentence in legal.get("sentences", []):
        for r in sentence.get("ranges", []):
            spans.setdefault(r["elementId"], []).append((r["start"], r["end"]))

    def sentence_of(element_id: str, text: str, start: int, end: int) -> str:
        span = next(((a, b) for a, b in spans.get(element_id, []) if a <= start and end <= b), None)
        if span is None:
            span = (max((m.end() for m in SENTENCE_END.finditer(text, 0, start)), default=0),
                    next((m.end() for m in SENTENCE_END.finditer(text, end)), len(text)))
        return text[span[0]:span[1]]

    exceptions, uncertain, seen = [], [], set()
    for node in nodes.values():
        text = node.get("text")
        if not text or node["id"] in owned:
            continue
        cited = [(m.start(), m.end(), m.group(0), selected) for pattern, resolve in formats
                 for m in pattern.finditer(text) if (selected := resolve(m, text)[0])]
        cited += [(r["start"], r["end"], r["text"], nodes[r["targetElementId"]]) for r in by_source.get(node["id"], [])]
        for start, end, citation, selected in cited:
            if not owned & {n["id"] for n in _walk([selected])} or (node["id"], selected["id"]) in seen:
                continue
            seen.add((node["id"], selected["id"]))
            item = {"elementId": node["id"], "excepts": selected["id"], "citation": citation}
            if DEROGATING.search(text[max(0, start - 120):start]) or DISAPPLYING.match(text, end):
                exceptions.append(item)
                continue
            sentence = sentence_of(node["id"], text, start, end)
            if EXCEPTION_WORDING.search(sentence) and not CLEAR_EXCEPTION.search(sentence):
                uncertain.append(item)
    return exceptions, uncertain


def _attach(legal: dict, selected: dict, finding: dict, target_ids: set[str], context: list, findings: list, used_tokens: int) -> int:
    """Add one directly referenced element as context unless it is already in the target or over the shared budget."""
    if {n["id"] for n in _walk([selected])} <= target_ids:
        findings.append({**finding, "status": "in_target", "elementId": selected["id"]})
        return used_tokens
    if any(c["elementId"] == selected["id"] for c in context):
        return used_tokens
    document = scope_document(legal, [selected["id"]])
    size = estimate_tokens(json.dumps(document, ensure_ascii=False))
    if used_tokens + size > CONTEXT_TOKEN_BUDGET:
        # too long to give whole (a large annex): its outline (headings and the opening words of its parts) tells the
        # model what the citation names, and the rules that depend on its content stay unresolved for the reviewer
        outline = next((o for depth, words in ((3, 24), (2, 16), (1, 8)) if estimate_tokens(json.dumps(
            o := _outline(document, depth, words), ensure_ascii=False)) <= OUTLINE_TOKEN_LIMIT), None)
        outline_size = estimate_tokens(json.dumps(outline, ensure_ascii=False)) if outline else 0
        # outlines have a small reserve of their own: they never displace a provision given in full
        reserved = sum(estimate_tokens(json.dumps(c["document"], ensure_ascii=False)) for c in context if c.get("outline"))
        if outline and reserved + outline_size <= OUTLINE_RESERVE:
            context.append({"elementId": selected["id"], "document": outline, "outline": True})
            findings.append({**finding, "status": "outline", "elementId": selected["id"],
                             "reason": "Too long for the context budget: only its outline was given"})
            return used_tokens
        findings.append({**finding, "reason": "Direct-reference context exceeds the token budget", "elementId": selected["id"]})
        return used_tokens
    context.append({"elementId": selected["id"], "document": document})
    findings.append({**finding, "status": "included", "elementId": selected["id"]})
    return used_tokens + size


OUTLINE_TOKEN_LIMIT = 1_500
OUTLINE_RESERVE = 6_000


def _outline(document: dict, max_depth: int = 3, max_words: int = 24) -> dict:
    """A referenced element as headings: every node down to `max_depth` levels below the document root with its number
    and title and the first words of its text, marked `"outline": true`; no sentences (nothing of it can be cited as
    wording)."""
    def cut(nodes: list, depth: int) -> list:
        out = []
        for n in nodes or []:
            if not isinstance(n, dict):
                continue
            item = {k: n[k] for k in ("id", "type", "number", "title") if k in n}
            words = str(n.get("text") or "").split()
            if words:
                item["text"] = " ".join(words[:max_words]) + (" …" if len(words) > max_words else "")
            if depth < max_depth and n.get("children"):
                item["children"] = cut(n["children"], depth + 1)
            out.append(item)
        return out
    return {**{k: v for k, v in document.items() if k not in ("structure", "sentences", "footnotes", "crossReferences")},
            "outline": True, "structure": cut(document.get("structure") or [], 0), "sentences": []}


def _attach_cross_references(legal: dict, target: dict, context: list, findings: list, used_tokens: int) -> int:
    """Where the parser has resolved a document's internal references (Legal JSON `crossReferences`, today: technical
    standards naming clauses, tables, figures, formulas and annexes by number), each reference is to one element or
    reported. Only those printed in the target are followed, once each and not recursively, under the same budget as cited
    § provisions. The references themselves go into the target (a few short entries), so the model sees which wording
    points where."""
    nodes = {n["id"]: n for n in _walk(legal["structure"])}
    # an ancestor of the target is only a path: its own text was removed, so its references are not printed in the target and
    # a reference to it is not satisfied by the target
    present = {n["id"] for n in _walk(target["structure"]) if n.get("text") or not nodes.get(n["id"], {}).get("text")}
    printing = {n["id"] for n in _walk(target["structure"]) if n.get("text")}
    for note in target.get("footnotes", []):
        printing |= {n["id"] for n in [note, *_walk(note.get("content", []))] if n.get("text")}
    own = [r for r in legal.get("crossReferences", []) if r.get("sourceElementId") in printing]
    if own:
        target["crossReferences"] = copy.deepcopy(own)
    seen: set[str] = set()
    for ref in own:
        finding = {"citation": ref["text"], "status": "unresolved", "referenceId": ref["id"]}
        if ref.get("status") != "resolved":
            findings.append({**finding, "reason": f"The parser left this internal reference {ref.get('status')}; it is not followed"})
            continue
        selected_id = ref["targetElementId"]
        if selected_id in seen:
            continue
        seen.add(selected_id)
        if selected_id not in nodes:
            findings.append({**finding, "status": "omitted", "elementId": selected_id,
                             "reason": "The referenced element is not part of the model input (informative or not applicable)"})
            continue
        used_tokens = _attach(legal, nodes[selected_id], finding, present, context, findings, used_tokens)
    return used_tokens


def _framing_units(legal: dict, title: re.Pattern) -> list[tuple[dict, str | None]]:
    """(node, the top-level part it governs, or None for the whole document) of the innermost units whose title matches
    (a chapter "Anwendungsbereich und Begriffsbestimmungen" yields its § "Anwendungsbereich"). A unit governs the whole
    document when it opens it (a top-level unit, or inside the first one: "§ 1" in "Teil 1", "Artikel 2" in "Kapitel I",
    clause "1"); further down it governs only its top-level part ("Teil 3" of a law, clause "7" of a standard)."""
    structure = legal.get("structure", [])
    first = structure[0]["id"] if structure else None
    found: list[tuple[dict, str | None]] = []

    def visit(node: dict, top: str | None) -> None:
        if title.search(node.get("title") or "") and not any(title.search(n.get("title") or "") for n in _walk(node.get("children", []))):
            found.append((node, None if top in (None, first) else top))
            return
        for child in node.get("children", []):
            visit(child, top or node["id"])

    for node in structure:
        visit(node, None)
    return found


def scope_provisions(legal: dict) -> list[tuple[str, str | None]]:
    """(element ID, governed part or None for the document) of the provisions whose title states where the document
    applies ("Anwendungsbereich", "Scope")."""
    return [(node["id"], governs) for node, governs in _framing_units(legal, SCOPE_TITLE)]


def defined_terms(legal: dict) -> list[tuple[str, str, str | None]]:
    """(term, element ID, governed part or None for the document) of definitions whose term the structure states: a
    `definition` element (its `title`), and the parts of a definitions provision that open with the term ("„Maschine“
    bezeichnet ...", "Gebäude sind ..."). A definition element outside a definitions provision governs the document."""
    terms: list[tuple[str, str, str | None]] = []
    inside: set[str] = set()
    for node, governs in _framing_units(legal, DEFINITIONS_TITLE):
        for part in _walk([node]):
            inside.add(part["id"])
            match = part.get("type") != "definition" and (QUOTED_TERM.match(part.get("text") or "")
                                                          or STATED_TERM.match(part.get("text") or ""))
            if part.get("type") == "definition" and part.get("title"):
                terms.append((part["title"], part["id"], governs))
            elif match:
                terms.append((match.group(1).strip(), part["id"], governs))
    terms += [(n["title"], n["id"], None) for n in _walk(legal.get("structure", []))
              if n.get("type") == "definition" and n.get("title") and n["id"] not in inside]
    return terms


def _term_pattern(term: str) -> re.Pattern:
    """The term with inflected endings ("Gebäude" also finds "Gebäudes", not "Gebäudeklasse")."""
    words = [re.escape(w) + r"\w{0,3}" for w in term.split()]
    return re.compile(r"(?<!\w)" + r"\s+".join(words) + r"(?!\w)", re.IGNORECASE)


def _attach_element(legal: dict, element_id: str, kind: str, items: list, findings: list, used_tokens: int,
                    **extra) -> int:
    """Add one exception, applicability or definition element under the shared budget, or report it as omitted.
    Only its structure, sentences and footnotes: the document metadata is already in the target."""
    document = {k: v for k, v in scope_document(legal, [element_id]).items() if k in ("structure", "sentences", "footnotes")}
    size = estimate_tokens(json.dumps(document, ensure_ascii=False))
    finding = {"context": kind, "elementId": element_id, **extra}
    if used_tokens + size > CONTEXT_TOKEN_BUDGET:
        findings.append({**finding, "status": "omitted", "reason": f"The {kind} context exceeds the token budget"})
        return used_tokens
    items.append({"elementId": element_id, **extra, "document": document})
    findings.append({**finding, "status": "included"})
    return used_tokens + size


def prepare_chunk(legal: dict, chunk: Chunk, config, system: str = "") -> tuple[PreparedRequest, list[dict]]:
    """The request of one target with its context (see the module docstring) and the context findings for the report.
    Nothing is followed recursively, and all context shares `CONTEXT_TOKEN_BUDGET`. `system` is the system prompt the
    request will be sent with: the request must fit the context window together with it (`DocumentTooLargeError`)."""
    # Build against the already pruned target, preserving a selected Absatz boundary.
    target, scope = target_input(chunk.target, chunk.selected_ids or [chunk.id])
    # The request target is authoritative: never put the original unfiltered chunk back.
    _, legal, _ = build_inputs(legal)
    chunk = replace(chunk, target=target,
                    path=[{k: v for k, v in part.items() if k in ("id", "type", "number", "title")} for part in chunk.path])
    target_ids = {n["id"] for n in _walk(chunk.target["structure"])}
    context, findings, seen = [], [], set()
    used_tokens = 0
    texts = [n.get("text", "") for n in _walk(chunk.target["structure"])]
    texts += [f.get("text", "") for f in chunk.target.get("footnotes", [])]
    for text in texts:
        if "§§" in text:
            findings.append({"status": "unresolved", "reason": "Plural/range citation requires review", "text": text[:240]})
    # first the provisions that frame the target: the exceptions made to it elsewhere, where its document or part
    # applies, and what its terms mean. They decide how the target is read, so they never wait for the budget of the
    # provisions it cites (a long annex), which follow with what is left.
    formats = _citation_formats(legal)
    framing = target_ids | {part["id"] for part in chunk.path}
    nodes = {n["id"]: n for n in _walk(legal["structure"])}
    exceptions, applicability, definitions = [], [], []

    def wanted(element_id: str, governs: str | None) -> bool:
        """Governs the target and is not yet supplied: an element counts as supplied when it, or all of its text, is
        already in the target or in a context item (an ancestor on a context item's path alone is not)."""
        if governs is not None and governs not in framing:
            return False
        supplied = set(target_ids)
        for item in [*context, *exceptions, *applicability, *definitions]:
            root = next(n for n in _walk(item["document"]["structure"]) if n["id"] == item["elementId"])
            supplied |= {n["id"] for n in _walk([root])}
        own = [n["id"] for n in _walk([nodes[element_id]]) if n.get("text") or n.get("rows")]
        return element_id not in supplied | framing and not (own and set(own) <= supplied)

    owned = {n["id"] for n in _walk(chunk.target["structure"]) if n.get("text") or n.get("rows")}
    incoming, uncertain = _incoming_exceptions(legal, formats, owned)
    for item in incoming:
        if wanted(item["elementId"], None):
            used_tokens = _attach_element(legal, item["elementId"], "exception", exceptions, findings, used_tokens,
                                          excepts=item["excepts"], citation=item["citation"])
    findings += [{"context": "exception", **item, "status": "uncertain",
                  "reason": "Exception wording near a citation of the target, but not clearly an exception to it; not supplied"}
                 for item in uncertain]
    for element_id, governs in scope_provisions(legal):
        if wanted(element_id, governs):
            used_tokens = _attach_element(legal, element_id, "applicability", applicability, findings, used_tokens,
                                          appliesTo=governs or "document")
    # a term is used by the target also when only a heading names it: a selected subdivision "Anforderungen an
    # Bildschirmgeräte" is about them, whatever its sentences call them
    headings = [n.get("title") or "" for n in _walk(chunk.target["structure"])] + [part.get("title") or "" for part in chunk.path]
    wording = "\n".join([*texts, *headings])
    for term, element_id, governs in defined_terms(legal):
        if wanted(element_id, governs) and _term_pattern(term).search(wording):
            used_tokens = _attach_element(legal, element_id, "definition", definitions, findings, used_tokens, term=term)
    # then the provisions the target cites, with the budget the framing left (an outline when one is too long); an
    # element already given as framing is not given twice
    framed = {n["id"] for item in [*exceptions, *applicability, *definitions]  # the given element, not its path
              for root in _walk(item["document"]["structure"]) if root["id"] == item["elementId"] for n in _walk([root])}
    for pattern, resolve in formats:
        for text in texts:
            for match in pattern.finditer(text):
                key = (pattern.pattern, *(g.lower() if g else g for g in match.groups()))
                if key in seen:
                    continue
                seen.add(key)
                finding = {"citation": match.group(), "status": "unresolved"}
                selected, reason = resolve(match, text)
                if selected is None:
                    if reason:  # no reason: the words are no citation (e.g. "Anlage" for a facility)
                        findings.append({**finding, "reason": reason})
                    continue
                if selected["id"] in framed:
                    findings.append({**finding, "status": "included", "elementId": selected["id"],
                                     "reason": "Given as definition, applicability or exception context"})
                    continue
                used_tokens = _attach(legal, selected, finding, target_ids, context, findings, used_tokens)
    if legal.get("crossReferences"):
        used_tokens = _attach_cross_references(legal, chunk.target, context, findings, used_tokens)
    envelope = {"target": chunk.target, "context": {"chapterPath": chunk.path, "referencedProvisions": context,
                                                    **({"incomingExceptions": exceptions} if exceptions else {}),
                                                    **({"applicability": applicability} if applicability else {}),
                                                    **({"definitions": definitions} if definitions else {})},
                # the report keeps every finding; the model needs neither those that repeat a supplied item nor the
                # uncertain relations it was not given
                "contextFindings": [f for f in findings if not ("context" in f and f["status"] in ("included", "uncertain"))]}
    user = "Extract only the target provision from this input:\n" + json.dumps(envelope, ensure_ascii=False, separators=(",", ":"))
    # Citation normalization may see context; coverage must continue to use target only.
    supplied = copy.deepcopy(chunk.target)
    sentence_ids = {s["id"] for s in supplied.get("sentences", [])}
    for item in [*context, *exceptions, *applicability, *definitions]:
        doc = item["document"]
        # Separate trees preserve full source paths; _context indexes them by stable ID.
        supplied["structure"].extend(copy.deepcopy(doc["structure"]))
        supplied.setdefault("sentences", []).extend(s for s in doc.get("sentences", []) if s["id"] not in sentence_ids)
        sentence_ids.update(s["id"] for s in doc.get("sentences", []))
    request = PreparedRequest(system=system, user=user, scope=scope, document=supplied,
                              estimated_input_tokens=estimate_tokens(system) + estimate_tokens(user),
                              max_output_tokens=config.max_tokens, context_tokens=config.context_tokens,
                              target_document=chunk.target)
    if not request.fits:
        raise DocumentTooLargeError(f"Target {chunk.id} plus direct-reference context exceeds the configured context window.")
    return request, findings


def check_document_request(legal, config, element_ids=None, system: str = ""):
    """Validate the selection per chunk (with the system prompt it will be sent with), rather than rejecting a large
    whole document."""
    _, chunks = plan_chunks(legal, element_ids)
    failures, applicable = [], 0
    for chunk in chunks:
        try:
            prepare_chunk(legal, chunk, config, system)
            applicable += 1
        except NotApplicableError:
            continue  # filtered out (procedural, annex, ...): nothing is sent for it, which is not a failure
        except DocumentTooLargeError as error:
            applicable += 1
            failures.append(error)
    if not applicable:
        raise NotApplicableError("No part of the selection has provisions left to extract rules from.")
    if len(failures) == applicable:
        raise failures[0]
