"""What each request of a rule extraction is given besides its target (`prepare_chunk`), plus the per-part status of a
run (`extraction_status`). Which text each target owns is planned by `odos.llm.chunking.chunk_planner` (`plan_chunks`).

A part of a divided provision first receives the governing text of the elements it was divided from (the lead-in of a
list, the opening of a clause; `Chunk.governing`), and a selected list item what introduces its list, whatever the budget.
Then each target receives, as context and under one token budget (`CONTEXT_TOKEN_BUDGET`), in this order: the elements its
text refers to (German "§ 6 Abs. 2", EU "Artikel 10 Absatz 3"/"Anhang IV Teil A", and the references resolved by the
parser in Legal JSON `crossReferences`), the provisions elsewhere that make an exception to it ("abweichend von § 5",
"Article 7 shall not apply"), the provisions that state where the document or the part containing the target applies
(recognised by their title), and what the terms the target uses mean: short entries from the document's Definitions JSON
(`odos.definitions`), only of definitions that govern the target, under a small budget of their own
(`DEFINITION_TOKEN_BUDGET`). Nothing is followed recursively. What does not fit, cannot be resolved or is uncertain is
reported in the chunk's `contextFindings`.

The extraction of the parts is `odos.llm.extraction.runner`.
"""

from __future__ import annotations

import copy
import json
import logging
import re
from dataclasses import replace

from odos.definitions import extract_definitions, usage
from odos.definitions.citations import Citations, Sentences
from odos.definitions.structure import Document
from odos.definitions.usage import DefinedTerm
from odos.llm.inputs.artifacts import build_inputs
from odos.llm.chunking.chunk_planner import Budget, Chunk, _is_provision, plan_chunks
from odos.rule_json.list_coverage import introducing
from odos.rule_json.source_text import SCOPE_TITLE
from odos.llm.errors import DocumentTooLargeError, NotApplicableError
from odos.llm.extraction.results import PreparedRequest
from odos.llm.inputs.common import walk
from odos.llm.chunking.scope import estimate_tokens, scope_document, target_input

log = logging.getLogger("odos.llm.extraction.request_context")

class ExtractionStopped(Exception):
    """Cooperative stop before a new model request; completed responses remain usable."""


COMPLETE_RESPONSES = ("complete", "repaired", "empty")  # a part's answer was read in full

RESPONSE_ACTIONS = {  # what to do about a part whose answer is not complete (`COMPLETE_RESPONSES`)
    "partially_recovered": "Only the records before a defect in the model's answer were kept; the rest of the answer is "
                           "lost. Run this part again; the raw answer is kept in the report.",
    "unreadable": "The model's answer is not valid JSON and could not be repaired; no records were kept. Run this part "
                  "again; the raw answer is kept in the report.",
    "truncated": "The answer reached a token limit and its rest is lost, and the part could not be divided further in "
                 "this run (see its recovery). Select a smaller part, or raise ODOS_BEDROCK_MAX_TOKENS, before running it "
                 "again.",
    "not_sent": "The request would exceed the model's context window and was not sent. Select a smaller part.",
    "request_failed": "Retry this target; its extraction has not completed.",
    "BedrockQuotaError": "The daily token quota of Amazon Bedrock is used up: extract this part again later or tomorrow.",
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
                      **{k: e[k] for k in ("actionRequired", "notice", "recovery", "recoveryOf") if e.get(k)}})
    count = lambda *statuses: sum(p["status"] in statuses for p in parts)
    # a superseded part's answer is not used: its text was extracted again by the parts that replace it
    return {"complete": not count("failed", "partial", "stopped"), "failed": count("failed"), "partial": count("partial"),
            "stopped": count("stopped"), "superseded": count("superseded"),
            "repaired": sum(p["response"] == "repaired" for p in parts),
            "empty": sum(p["response"] == "empty" for p in parts),
            "withUncitedNormativeText": sum(bool(p["uncitedNormative"]) for p in parts), "parts": parts}


def _chunk_status(response: str, rule_count: int) -> str:
    """"completed" for a complete answer (also a repaired or empty one), "partial" when only some of its records were
    kept, "failed" when none were."""
    if response in COMPLETE_RESPONSES:
        return "completed"
    return "partial" if rule_count and response in ("partially_recovered", "truncated") else "failed"


CONTEXT_TOKEN_BUDGET = 12_000
DEFINITION_TOKEN_BUDGET = 1_500  # of it, for what the terms of the target mean (about fifteen entries)
REFERENCE = re.compile(r"(?<!§)§(?!§)\s*(\d+[a-z]?)(?:\s*Abs(?:atz|\.)?\s*(\d+[a-z]?))?", re.I)  # "Abs. 2", "Absatz 2"
# a German act numbered in articles cites them like §§: "Art. 6 Abs. 2", "Artikel 6 Absatz 2"
ARTICLE_REFERENCE = re.compile(r"\b(?:Art\.|Artikels?)\s*(\d+[a-z]?)\b(?:\s*Abs(?:atz|\.)?\s*(\d+[a-z]?))?")
# another statute: an abbreviation ("BauGB", "VwVfG") or a named act ("der Strafprozessordnung", "des Bundesministergesetzes",
# "des Bayerischen Denkmalschutzgesetzes", "des Gesetzes über überwachungsbedürftige Anlagen")
EXTERNAL = re.compile(r"\s*(?:(?:Satz|Nr\.)\s*\d+\s*)*(?:BauGB|BGB|GG|VwVfG|[A-ZÄÖÜ][A-Za-zÄÖÜäöü]*G(?:B|O)?\b|"
                      r"(?:der|des)\s+(?!Verordnung\b)(?:[A-ZÄÖÜ][a-zäöüß]+e[nrs]\s+)*(?:[A-ZÄÖÜ][a-zäöüß]+(?:gesetz(?:es|buch(?:es)?)?|ordnung)|Gesetz(?:es|buch(?:es)?)?)\b)")
# an EU act cites its own articles and annexes; a citation of another act ("Artikel 5 der Verordnung (EU) 2019/1020",
# "Article 290 TFEU") is external and stays unresolved
EU_REFERENCE = re.compile(r"\b(Artikel|Article|Anhang|Annex)\s+(\d+[a-z]?|[IVXLC]+)\b(?:\s*Absatz\s+(\d+)|\((\d+)\)|\s+(?:Teil|Part)\s+([A-Z])\b)?")
EU_EXTERNAL = re.compile(r"\s*(?:(?:Absatz|Absätze|Unterabsatz|Unterabsätze|Buchstaben?|Nummern?|Teile?|points?|paragraphs?|parts?)\s+\S+"
                         r"(?:\s+(?:und|bis|oder|and|to|or)\s+\S+)*\s*)*(?:der|des|of|to)\s+"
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
    out = {k: v for k, v in document.items() if k in ("structure", "sentences", "footnotes")}
    out["structure"] = [p for n in document["structure"] if (p := prune(n))]
    kept = {n["id"] for n in walk(out["structure"]) if n["id"] in ids}
    out["sentences"] = [s for s in document.get("sentences", []) if s.get("ranges")
                        and all(r["elementId"] in kept for r in s["ranges"])]
    out["footnotes"] = [f for f in document.get("footnotes", [])
                        if any(i in kept for i in f.get("anchorElementIds", []))]
    return out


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
        return None, "Referenced provision is missing or ambiguous"
    if not subsection:
        return options[0], None
    options = [n for n in walk([options[0]]) if n.get("type") == "subsection"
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
    found = [n for a in annexes for n in walk(a.get("children") or []) if n.get("type") == "heading" and str(n.get("number")) == item]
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
    found = [n for n in walk(options[0].get("children") or []) if str(n.get("number", "")).rstrip(".") == item]
    if len(found) > 1:  # a numbered section "1" and a Nummer "1." of a list inside the annex: the section
        found = [n for n in found if n.get("type") == "heading"]
    if len(found) != 1:
        return options[0], None  # the Nummer is not a node of its own: the annex
    return _with_paragraph(found[0], paragraph), None


def _citation_formats(legal: dict) -> list[tuple[re.Pattern, object]]:
    """The citation formats of the document's own provisions, each with the function that resolves a match: "§ 6
    Abs. 2" in any document, "Artikel 10 Absatz 3" and "Anhang IV Teil A" in an EU act, "Art. 6 Abs. 2" in a German act
    numbered in articles. Each format keeps its own
    recognition; the parser's `crossReferences` are already resolved and are used as they are."""
    provisions: dict[str, list[dict]] = {}
    units: dict[tuple[str, str], dict] = {}
    for node in walk(legal["structure"]):
        if _is_provision(node) and (number := _number(node)):
            provisions.setdefault(number, []).append(node)
        if node.get("type") in ("article", "annex") and node.get("number"):
            units[("annex" if node["type"] == "annex" else "article", str(node["number"]).lower())] = node
    formats = [(REFERENCE, lambda match, text: _resolve_section(match, text, provisions))]
    if legal.get("legalSystem") == "eu" or str(legal.get("documentType", "")).startswith("eu_"):
        formats.append((EU_REFERENCE, lambda match, text: _resolve_eu(match, text, units)))
    elif ((legal.get("legalSystem") == "de" or str(legal.get("documentType", "")).startswith("de_"))
          and (articles := [n for n in walk(legal["structure"]) if n.get("type") == "article" and n.get("number")])):
        by_number: dict[str, list[dict]] = {}
        for node in articles:
            by_number.setdefault(str(node["number"]).lower(), []).append(node)
        formats.append((ARTICLE_REFERENCE, lambda match, text: _resolve_section(match, text, by_number)))
    if ((legal.get("legalSystem") == "de" or str(legal.get("documentType", "")).startswith("de_"))  # a standard's parser resolves its own
            and (annexes := [n for n in walk(legal["structure"]) if n.get("type") == "annex"])):
        formats.append((NATIONAL_ANNEX, lambda match, text: _resolve_national_annex(match, text, annexes)))
        formats.append((NATIONAL_ANNEX_ITEM, lambda match, text: _resolve_national_annex_item(match, text, annexes)))
        if any(n.get("type") == "heading" for a in annexes for n in walk(a.get("children") or [])):
            formats.append((ANNEX_SECTION, lambda match, text: _resolve_annex_section(match, text, annexes)))
    return formats


def own_citation(formats: list, citation: str) -> str | None:
    """The element of the document's own provision that `citation` names as a whole ("Artikel 14", "Anhang III",
    "§ 1 Abs. 1 Satz 2": a sentence is part of its Absatz), by the formats of `_citation_formats`; None for a citation
    of another act, a list, a range, or one that resolves to no element or to several."""
    text, found = citation.strip(), set()
    for pattern, resolve in formats:
        for match in pattern.finditer(text):
            if match.start() == 0 and re.fullmatch(r"(?:\s+(?:Satz|S\.|sentence)\s*\d+)?\s*", text[match.end():]):
                element, _ = resolve(match, text)
                if element:
                    found.add(element["id"])
    return found.pop() if len(found) == 1 else None


def _incoming_exceptions(legal: dict, formats: list, owned: set[str]) -> tuple[list[dict], list[dict]]:
    """Elements outside the target that make an exception to it, and those whose relation to it is uncertain, each as
    {elementId, excepts, citation}. A citation concerns the target when the cited element contains target text (an
    exception to "§ 5" also concerns a target "§ 5 Abs. 2"). Only the wording around the citation decides; the cited
    direction matters ("§ 6 gilt nicht für Anlagen nach § 2" excepts § 6, not § 2)."""
    nodes = {n["id"]: n for n in walk(legal["structure"])}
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
            if not owned & {n["id"] for n in walk([selected])} or (node["id"], selected["id"]) in seen:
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
    if {n["id"] for n in walk([selected])} <= target_ids:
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
    nodes = {n["id"]: n for n in walk(legal["structure"])}
    # an ancestor of the target is only a path: its own text was removed, so its references are not printed in the target and
    # a reference to it is not satisfied by the target
    present = {n["id"] for n in walk(target["structure"]) if n.get("text") or not nodes.get(n["id"], {}).get("text")}
    printing = {n["id"] for n in walk(target["structure"]) if n.get("text")}
    for note in target.get("footnotes", []):
        printing |= {n["id"] for n in [note, *walk(note.get("content", []))] if n.get("text")}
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
        if title.search(node.get("title") or "") and not any(title.search(n.get("title") or "") for n in walk(node.get("children", []))):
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
        for part in walk([node]):
            inside.add(part["id"])
            match = part.get("type") != "definition" and (QUOTED_TERM.match(part.get("text") or "")
                                                          or STATED_TERM.match(part.get("text") or ""))
            if part.get("type") == "definition" and part.get("title"):
                terms.append((part["title"], part["id"], governs))
            elif match:
                terms.append((match.group(1).strip(), part["id"], governs))
    terms += [(n["title"], n["id"], None) for n in walk(legal.get("structure", []))
              if n.get("type") == "definition" and n.get("title") and n["id"] not in inside]
    return terms


def document_terms(legal: dict, definitions: dict | None = None) -> list[DefinedTerm]:
    """The defined terms a run looks up in its targets: those of the document's Definitions JSON (`definitions`: the
    stored one while it is current, else extracted here from the Legal JSON: no model, no write). Only if that
    extraction fails, the terms the structure itself states (`defined_terms`)."""
    try:
        return usage.defined_terms(definitions or extract_definitions(legal).dump())
    except Exception:  # a rule extraction never depends on it
        log.warning("definitions could not be extracted; using the terms the document structure states", exc_info=True)
        nodes = {n["id"]: n for n in walk(legal["structure"])}
        texts = {e: [n for n in walk([nodes[e]]) if n.get("text")] for _, e, _ in defined_terms(legal)}
        return [DefinedTerm(element, term, (term,), frozenset(), element, tuple(n["id"] for n in texts[element]) or (element,), governs,
                            "definition", True, " ".join(n["text"] for n in texts[element])[:usage.MEANING_LIMIT])
                for term, element, governs in defined_terms(legal)]


def _cited_by(legal: dict, elements: set[str]) -> set[str]:
    """The subdivisions of a provision that the text of these elements cites ("nach Absatz 3", "§ 2 Abs. 1 bis 3"), not
    whole provisions ("siehe Anhang B"). `legal` with the printed markers of its elements, which the model input omits."""
    document = Document(legal)
    citations = Citations(document, Sentences(document))
    found = {target.element for e in elements & document.nodes.keys() for c in citations.find(document.text(e), e) for target in c.targets}
    return {e for e in found if e in citations.cls and citations.cls[e][0] in ("abs", "num", "lit", "ziff")}


def _definition_context(terms: list[DefinedTerm], wording: str, framing: set[str], cited: set[str]) -> tuple[list[tuple[DefinedTerm, str | None]], list[dict]]:
    """((definition, the term that needs it or None) for the terms the wording uses, findings on the terms not given).

    A definition for one subdivision only also applies where that subdivision is cited ("eine Höhe nach Absatz 3"). Where
    the same term is defined for the document and again for a part that contains the target, the one of the part applies.
    A term an ordinary provision names or extends ("… in einem eigenen Raum liegen (Schleuse)", "an importer is considered
    a manufacturer") is a rule of that provision, extracted from its own part: as background it would bring another part's
    duties into this one. Last come the definitions a given one cites, or whose special meaning it relies on."""
    used = usage.used_terms(terms, wording)
    # only a definitions provision of that part replaces one of the document; a remark in its running text does not
    local = {usage.term_key(t) for t in used if t.governs in framing | cited and t.category == "definition" and t.dedicated}
    given: list[tuple[DefinedTerm, str | None]] = []
    findings = []
    for t in used:
        if t.names_a_rule:
            status, reason = "own_rule", "An ordinary provision names or extends the term: its own part extracts it as a rule"
        elif t.governs is not None and t.governs not in framing | cited:
            status, reason = "out_of_scope", "The term is used, but this definition governs another part of the document"
        elif t.governs is None and t.category == "definition" and usage.term_key(t) in local:
            status, reason = "superseded", "The part of the document that contains the target defines the term for itself"
        else:
            if t.meaning or t.category == "alias":
                given.append((t, None))
            continue
        findings.append({"context": "definition", "elementId": t.anchor, "term": t.term, "status": status, "reason": reason})
    direct, by_id = {t.id for t, _ in given}, {t.id: t for t in terms}
    for t, _ in list(given):
        for other in (by_id[i] for i in t.needs if i in by_id and i not in direct):
            if other.meaning and not other.names_a_rule:
                given.append((other, t.term))
                direct.add(other.id)
    return given, findings


def _introductions(legal: dict, target: dict) -> list[str]:
    """The elements that introduce a list of which the target holds items without them ("An jeder Rampe sind:" of a
    selected "2. Radabweiser anzubringen."), in document order."""
    given = {n["id"] for n in walk(target["structure"]) if n.get("text") or n.get("rows")}
    found: set[str] = set()
    introduced = {item: str(before["id"]) for item, before in introducing(legal["structure"]).items() if before.get("text")}
    for element in given:
        while (element := introduced.get(element, "")) and element not in given | found:
            found.add(element)
    return [n["id"] for n in walk(legal["structure"]) if n["id"] in found]


def _attach_element(legal: dict, element_id: str, kind: str, items: list, findings: list, used_tokens: int,
                    **extra) -> int:
    """Add one exception or applicability element under the shared budget, or report it as omitted.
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


def prepare_chunk(legal: dict, chunk: Chunk, config, system: str = "", ontology=None,
                  terms: list[DefinedTerm] | None = None) -> tuple[PreparedRequest, list[dict]]:
    """The request of one target with its context (see the module docstring) and the context findings for the report.
    Nothing is followed recursively, and all context shares `CONTEXT_TOKEN_BUDGET`. `system` is the system prompt the
    request will be sent with: the request must fit the context window together with it (`DocumentTooLargeError`).
    `ontology` (`odos.ontology_mapping.llm_context.OntologyContext`): the reviewer-approved mappings of the terms the
    target uses, under their own budget (`ontologyMappings`); without it the request is unchanged. `terms`: the
    document's defined terms (`document_terms`), given by a caller that prepares many parts."""
    terms = document_terms(legal) if terms is None else terms
    # Build against the already pruned target, preserving a selected Absatz boundary.
    target, scope = target_input(chunk.target, chunk.selected_ids or [chunk.id])
    # The request target is authoritative: never put the original unfiltered chunk back.
    printed, (_, legal, _) = legal, build_inputs(legal)
    chunk = replace(chunk, target=target,
                    path=[{k: v for k, v in part.items() if k in ("id", "type", "number", "title")} for part in chunk.path])
    target_ids = {n["id"] for n in walk(chunk.target["structure"])}
    context, findings, seen = [], [], set()
    used_tokens = 0
    # the text of the elements this part was divided from, and what introduces a selected list item: its conditions and
    # exceptions govern every part, so it is given whole and never waits for the budget
    governing = []
    known = {n["id"] for n in walk(legal["structure"])}
    for element_id in dict.fromkeys([*chunk.governing, *_introductions(legal, chunk.target)]):
        if element_id not in known:
            findings.append({"context": "governing", "elementId": element_id, "status": "omitted",
                             "reason": "The governing element is not part of the model input"})
            continue
        document = _own_scope(legal, {element_id})
        governing.append({"elementId": element_id, "document": document})
        findings.append({"context": "governing", "elementId": element_id, "status": "included"})
        used_tokens += estimate_tokens(json.dumps(document, ensure_ascii=False))
    texts = [n.get("text", "") for n in walk(chunk.target["structure"])]
    texts += [f.get("text", "") for f in chunk.target.get("footnotes", [])]
    for text in texts:
        if "§§" in text:
            findings.append({"status": "unresolved", "reason": "Plural/range citation requires review", "text": text[:240]})
    # first the provisions that frame the target: the exceptions made to it elsewhere, where its document or part
    # applies, and what its terms mean. They decide how the target is read, so they never wait for the budget of the
    # provisions it cites (a long annex), which follow with what is left.
    formats = _citation_formats(legal)
    framing = target_ids | {part["id"] for part in chunk.path}
    nodes = {n["id"]: n for n in walk(legal["structure"])}
    # what stands above a selected element: the target names it without its text
    named_only = {n["id"] for n in walk(chunk.target["structure"]) if not n.get("text") and (nodes.get(n["id"]) or {}).get("text")}
    exceptions, applicability = [], []

    def given_in_full() -> set[str]:
        """The target and every element a context item gives (not the ancestors on its path)."""
        supplied = target_ids - named_only
        for item in [*governing, *context, *exceptions, *applicability]:
            root = next(n for n in walk(item["document"]["structure"]) if n["id"] == item["elementId"])
            supplied |= {n["id"] for n in walk([root])}
        return supplied

    def wanted(element_id: str, governs: str | None) -> bool:
        """Governs the target and is not yet supplied: an element counts as supplied when it, or all of its text, is
        already in the target or in a context item."""
        if governs is not None and governs not in framing:
            return False
        supplied = given_in_full()
        own = [n["id"] for n in walk([nodes[element_id]]) if n.get("text") or n.get("rows")]
        return element_id not in supplied | framing and not (own and set(own) <= supplied)

    owned = {n["id"] for n in walk(chunk.target["structure"]) if n.get("text") or n.get("rows")}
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
    headings = [n.get("title") or "" for n in walk(chunk.target["structure"])] + [part.get("title") or "" for part in chunk.path]
    wording = "\n".join([*texts, *headings])
    cited = _cited_by(printed, owned) if any(t.governs for t in terms) else set()
    applicable, definition_findings = _definition_context(terms, wording, framing, cited)
    findings += definition_findings
    definitions, definition_elements, definition_tokens, supplied = [], set(), 0, given_in_full()
    for term, needed_for in applicable:
        elements = {e for e in term.elements if e in nodes}
        if term.anchor not in nodes or term.anchor in supplied or elements <= supplied:
            continue
        entry = {"elementId": term.anchor, **term.entry(), **({"neededFor": needed_for} if needed_for else {})}
        size = estimate_tokens(json.dumps(entry, ensure_ascii=False))
        finding = {"context": "definition", "elementId": term.anchor, "term": term.term}
        if definition_tokens + size > DEFINITION_TOKEN_BUDGET:
            findings.append({**finding, "status": "omitted", "reason": "The definitions exceed their token budget"})
            continue
        definitions.append(entry)
        definition_elements |= elements
        definition_tokens += size
        findings.append({**finding, "status": "included"})
    used_tokens += definition_tokens
    # then the provisions the target cites, with the budget the framing left (an outline when one is too long); an
    # element already given as framing is not given twice
    framed = {n["id"] for item in [*exceptions, *applicability]  # the given element, not its path
              for root in walk(item["document"]["structure"]) if root["id"] == item["elementId"] for n in walk([root])}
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
                                     "reason": "Given as applicability or exception context"})
                    continue
                used_tokens = _attach(legal, selected, finding, target_ids, context, findings, used_tokens)
    if legal.get("crossReferences"):
        used_tokens = _attach_cross_references(legal, chunk.target, context, findings, used_tokens)
    supplied_ids = target_ids | definition_elements
    for item in [*governing, *context, *exceptions, *applicability]:
        supplied_ids |= {n["id"] for n in walk(item["document"]["structure"])}
    from odos.ontology_mapping.llm_context import select as select_mappings
    mappings, mapping_findings = select_mappings(ontology, wording, framing, target_ids, supplied_ids, estimate_tokens)
    findings += mapping_findings

    def message(with_mappings: bool) -> str:
        envelope = {"target": chunk.target, "context": {"chapterPath": chunk.path,
                                                        **({"governingText": governing} if governing else {}),
                                                        "referencedProvisions": context,
                                                        **({"incomingExceptions": exceptions} if exceptions else {}),
                                                        **({"applicability": applicability} if applicability else {}),
                                                        **({"definitions": definitions} if definitions else {}),
                                                        **({"ontologyMappings": mappings} if mappings and with_mappings else {})},
                    # the report keeps every finding; the model needs neither those that repeat a supplied item nor the
                    # uncertain relations it was not given, nor how the definitions and ontology mappings were selected
                    "contextFindings": [f for f in findings if not ("context" in f and (f["status"] in ("included", "uncertain")
                                                                                         or f["context"] in ("ontology", "definition")))]}
        return "Extract only the target provision from this input:\n" + json.dumps(envelope, ensure_ascii=False, separators=(",", ":"))
    user = message(True)
    # Citation normalization may see context; coverage must continue to use target only.
    supplied_document = copy.deepcopy(chunk.target)
    sentence_ids = {s["id"] for s in supplied_document.get("sentences", [])}
    sources = [item["document"] for item in [*governing, *context, *exceptions, *applicability]]
    if definition_elements:
        sources.append(_own_scope(legal, definition_elements))
    for doc in sources:
        # Separate trees preserve full source paths; _context indexes them by stable ID.
        supplied_document["structure"].extend(copy.deepcopy(doc["structure"]))
        supplied_document.setdefault("sentences", []).extend(s for s in doc.get("sentences", []) if s["id"] not in sentence_ids)
        sentence_ids.update(s["id"] for s in doc.get("sentences", []))
    request = PreparedRequest(system=system, user=user, scope=scope, document=supplied_document,
                              estimated_input_tokens=estimate_tokens(system) + estimate_tokens(user),
                              max_output_tokens=config.max_tokens, context_tokens=config.context_tokens,
                              target_document=chunk.target)
    if not request.fits and mappings:  # the mappings never make a request too large: it is sent without them
        user = message(False)
        request = replace(request, user=user, estimated_input_tokens=estimate_tokens(system) + estimate_tokens(user))
        for f in mapping_findings:
            if f["status"] == "included":
                f["status"], f["reason"] = "omitted", "The request is too large for the context window with the mappings"
    if not request.fits:
        raise DocumentTooLargeError(f"Target {chunk.id} plus direct-reference context exceeds the configured context window.")
    return request, findings


def check_document_request(legal, config, element_ids=None, system: str = ""):
    """Validate the selection per chunk (with the system prompt it will be sent with), rather than rejecting a large
    whole document."""
    _, chunks = plan_chunks(legal, element_ids, Budget.of(config))
    terms = document_terms(legal)
    failures, applicable = [], 0
    for chunk in chunks:
        try:
            prepare_chunk(legal, chunk, config, system, terms=terms)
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
