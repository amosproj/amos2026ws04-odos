"""Review classification of a 3.0 rule: what its findings mean for the reviewer.

Every rule is in one of four classes, decided only by the deterministic checks of the effective rule set (after
correction and merge), never by the model's own confidence and never by the review decision:

* `invalid`: the logic is invalid (schema or `invalid_logic`); it cannot be accepted as it is;
* `potential_issues`: a check found something that may be a defect of the extraction (a value, condition or source the
  logic does not carry, a modelling problem); each finding is a reason;
* `requires_judgement`: the rule is extracted as the text states it, and the text leaves something to a person: a
  professional judgement, the assessment of evidence, wording the logic leaves open (`unresolved`), an ambiguity the
  extraction names, an assumption of the model to confirm, or content that was not in the extraction's context;
* `no_issues`: no check found anything. This is no compliance decision: the mandatory human review stays.

Each finding of a rule gets a `concern`, so that the reviewer and the analytics keep apart what is a possible defect
(`potential_issue`), what the text leaves to a person (`judgement`), what the model assumed (`assumption`), what the
extraction did not have (`missing_context`: the referenced content is in the selection, but was not available to the
request) and what was not asked for (`not_selected`: the referenced provision is in the document, but outside the
provisions selected for extraction). `external` marks wording that needs data outside the document (a classification,
a register): a judgement as well."""

from __future__ import annotations

import re

from odos.rule_json import model

CLASSES = ("no_issues", "potential_issues", "requires_judgement", "invalid")
CONCERNS = ("potential_issue", "judgement", "assumption", "missing_context", "not_selected", "external")
# what the text leaves to a person (the rule states it as the text does)
JUDGEMENT_CODES = frozenset({"judgement", "evidence_assessment", "review_exception", "target_ambiguous", "competing_replacements"})
# what the model assumed and a person confirms (correct when the assumption holds)
ASSUMPTION_CODES = frozenset({"fact_of_whole"})
# wording that the model left open because content was not available to it
NOT_AVAILABLE = re.compile(
    r"not\s+(?:fully\s+)?(?:available|included|provided|present|given)\s+(?:in|to)\b|not\s+in\s+(?:the\s+)?(?:context|excerpt|selection)|"
    r"without\s+the\s+(?:full\s+)?(?:content|text|wording)\s+of|"
    r"nicht\s+(?:vollständig\s+)?(?:im|in\s+dem|in\s+diesem)\s+(?:kontext|auszug|ausschnitt)|nicht\s+(?:vollständig\s+)?(?:verfügbar|enthalten|vorhanden)",
    re.I)
# data outside the document ("Requires CLP classification data", "externe Prüfung")
EXTERNAL = re.compile(r"\b(?:requires?|needs?|erfordert|benötigt)\s+(?:\w+\s+){0,3}?(?:data|daten|register|classification|einstufung)\b|"
                      r"\bexterne?n?\s+(?:prüfung|daten|nachweis)", re.I)
REFERENCE = [
    ("annex", re.compile(r"\b(?:Anhang|Anhangs|Anhänge|Anlage|Annex|Annexes)\s+([IVXLC]+|\d+|[A-Z])\b")),
    ("article", re.compile(r"\b(?:Artikel|Artikels|Art\.|Article)\s+(\d+[a-z]?)\b")),
    ("section", re.compile(r"§\s*(\d+[a-z]?)")),
]
LEVEL_TYPES = {"annex": ("annex",), "article": ("article",), "section": ("section",)}
PARAGRAPH = re.compile(r"\s*(?:Abs\.|Absatz|paragraph|para\.)?\s*\(?(\d+)\)?", re.I)


class Context:
    """What decides whether referenced content was in the extraction: the Legal JSON and the selected provisions
    (none: the whole document)."""

    def __init__(self, legal: dict | None, selection: list[str] | None, parent_of=None, ruleset: dict | None = None):
        self.selection = [s for s in selection or [] if isinstance(s, str)]
        self.parent_of = parent_of or model.parent_map(legal)
        self.nodes: dict[str, dict] = {}
        # the rules of the merged rule set by the elements they state (to see whether a reference of one part is
        # extracted by another)
        self.primary = [(r.get("id"), model.primary_elements(r)) for r in (ruleset or {}).get("rules", []) if isinstance(r, dict)]

        def visit(items):
            for n in items or []:
                if isinstance(n, dict) and isinstance(n.get("id"), str):
                    self.nodes[n["id"]] = n
                    visit(n.get("children"))
        visit((legal or {}).get("structure"))

    def referenced(self, text: str) -> tuple[list[str], bool]:
        """The elements of the document that a wording or reason names (annexes, articles, §§), and whether it names
        one that the document does not contain."""
        out, absent = [], False
        for level, pattern in REFERENCE:
            for m in pattern.finditer(text or ""):
                number = m.group(1).upper() if level == "annex" else m.group(1)
                found = [i for i, n in self.nodes.items() if n.get("type") in LEVEL_TYPES[level]
                         and str(n.get("number") or "").upper() == number]
                # "§ 35 Abs. 1", "Artikel 4 Absatz 1", "Art. 4(1)": the paragraph, when the document has it
                paragraph = PARAGRAPH.match(text[m.end():])
                if paragraph and len(found) == 1:
                    inner = [c["id"] for c in self.nodes[found[0]].get("children") or [] if isinstance(c, dict)
                             and c.get("type") in ("subsection", "paragraph") and str(c.get("number") or "") == paragraph.group(1)]
                    found = inner or found
                out += found
                absent |= not found and bool(self.nodes)
        return list(dict.fromkeys(out)), absent

    def rules_of(self, elements: list[str], but: str | None = None) -> list[str]:
        """The rules of the merged set whose wording lies in one of `elements` (not the rule `but`)."""
        return [rid for rid, own in self.primary if rid != but and any(model.within(e, x, self.parent_of) for e in own for x in elements)]

    def selected(self, element: str) -> bool:
        return not self.selection or any(model.within(element, s, self.parent_of) or model.within(s, element, self.parent_of)
                                         for s in self.selection)


def concern(finding: dict, context: Context | None = None) -> str:
    """What a review finding (category `human_review`, `potential_issue`, `source_mismatch`) means for the reviewer."""
    category, code, message = finding.get("category"), finding.get("code"), str(finding.get("message") or "")
    if category == "human_review":
        if code in JUDGEMENT_CODES or str(code).startswith("ambiguity_"):
            return "judgement"
        if code in ("unresolved", "target_unresolved"):
            referenced, absent = context.referenced(message) if context else ([], False)
            if referenced and context and not any(context.selected(e) for e in referenced):
                return "not_selected"
            if code == "target_unresolved":
                target = finding.get("element")
                if context and isinstance(target, str) and target in context.nodes and not context.selected(target):
                    return "not_selected"
                return "potential_issue"  # the requirement it changes is in the extraction, but no rule states it
            if NOT_AVAILABLE.search(message):
                # the content is in the selection (or nowhere in the document): the request lacked it
                return "external" if absent and not referenced else "missing_context"
            if EXTERNAL.search(message):
                return "external"
            return "judgement"
        return "judgement"
    if code in ASSUMPTION_CODES:
        return "assumption"
    return "potential_issue"


def classify(findings: list[dict], valid: bool, context: Context | None = None, rule_id: str | None = None) -> dict:
    """The class of a rule and the reasons for it (one per finding, in the order of the checks). Wording left open for
    want of a provision that another part of the same extraction states names that part's rules (`extractedBy`): after
    the merge, the reviewer can relate them, which no single request could."""
    reasons = []
    for f in findings:
        reason = {"concern": concern(f, context), **{k: f.get(k) for k in ("category", "code", "message", "path", "element")}}
        if context and f.get("code") == "unresolved" and reason["concern"] in ("missing_context", "judgement"):
            referenced, _ = context.referenced(str(f.get("message") or ""))
            extracted = context.rules_of([e for e in referenced if context.selected(e)], but=rule_id)
            if extracted:
                reason["extractedBy"] = extracted[:8]
        reasons.append(reason)
    if not valid:
        cls = "invalid"
    elif any(r["concern"] == "potential_issue" for r in reasons):
        cls = "potential_issues"
    elif reasons:
        cls = "requires_judgement"
    else:
        cls = "no_issues"
    return {"classification": cls, "reasons": reasons}


def counts(entries: list[dict]) -> dict:
    """Rules per class and findings per concern, for the analytics of the effective (corrected, merged) rule set."""
    out = {c: 0 for c in CLASSES}
    concerns = {c: 0 for c in CONCERNS}
    for e in entries:
        out[e.get("classification", "no_issues")] = out.get(e.get("classification", "no_issues"), 0) + 1
        for r in e.get("reasons") or []:
            concerns[r["concern"]] = concerns.get(r["concern"], 0) + 1
    return {"rules": out, "concerns": concerns}


def rule_classes(ruleset: dict, findings: list[dict], legal: dict | None, selection: list[str] | None,
                 parent_of=None) -> dict[str, str]:
    """The class of every rule of a validated rule set (for the analytics of an extraction, after correction and merge):
    the same classification the review shows."""
    context = Context(legal, selection, parent_of, ruleset)
    by_rule: dict[str, list[dict]] = {}
    invalid: set[str] = set()
    for f in findings:
        if not f.get("rule"):
            continue
        if f["category"] == "invalid_logic":
            invalid.add(f["rule"])
        elif f["category"] in ("human_review", "potential_issue", "source_mismatch"):
            by_rule.setdefault(f["rule"], []).append(f)
    return {r["id"]: classify(by_rule.get(r["id"], []), r["id"] not in invalid, context, r["id"])["classification"]
            for r in ruleset.get("rules", []) if isinstance(r, dict) and isinstance(r.get("id"), str)}


def class_counts(classes: dict[str, str]) -> dict[str, int]:
    return {c: sum(v == c for v in classes.values()) for c in CLASSES}
