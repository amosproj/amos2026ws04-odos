"""Coverage of list items: which numbered or lettered items of a list no record cites.

Sentence coverage (`validate.coverage`) counts a sentence as cited when a record cites it. A list is often one sentence
in the Legal JSON ("Im Sinne dieser Richtlinie bezeichnet der Ausdruck 1. „Druckgeräte“ … 32. „…“" is one sentence over
33 elements), so a record that cites one item made the whole list "cited": the other items could be missing without any
notice. Here every item of such a list is a coverage unit of its own, identified by its stable element ID.

* An item is cited when a record cites it, an element inside it (a nested item) or an element that contains it (the
  list's provision as a whole). A citation of a sibling element (the introductory text) cites only that element.
* The unit is the top-level item of a list (a definition with sub-points is one definition, an excluded class with
  sub-classes one exclusion). When a top-level item is cited only through some of its nested items, each nested item no
  record cites is reported on its own.
* An item with sentences of its own is reported by the item (with what it states) in place of its sentences when no
  record cites it; partly cited, its uncited sentences stay units of the sentence coverage.
* What an item states is read from the wording of its list (its provision's text, the list's introductory and closing
  text, the parent item of a nested list) and its own text: a definition, an exclusion, an item of a statement of
  applicability, an obligation, a prohibition, a permission, a recommendation or another requirement. An item whose
  wording states none of these is descriptive and is not counted as normative.

Nothing here decides that an item is represented faithfully: a cited item may still be extracted incompletely. The word
patterns are German and English; for other languages an item is normative when the document type's normative wording
(`SourceText.is_normative`) matches."""

from __future__ import annotations

import re
from collections.abc import Container
from dataclasses import dataclass, field

from odos.rule_json.model import ParentOf, Source, default_parent, within

# list items of the Legal JSON (`number` "1.", `letter` "a)", `point`/`subpoint` of EU acts, items of standards), for
# every check that looks at lists
LIST_TYPES = frozenset({"number", "letter", "point", "subpoint", "numeral", "item", "listItem", "dashItem", "list_item", "indent"})
REPEALED = re.compile(r"^\W*(?:\(?\s*(?:weggefallen|aufgehoben|gestrichen|repealed|deleted)\s*\)?)\W*$", re.I)
_SELF = (r"(?:verordnung|richtlinie|gesetz(?:es)?|norm|spezifikation|satzung|ordnung|regelung|vorschrift|dokument(?:s)?|"
         r"abschnitt(?:s)?|kapitel(?:s)?|teil(?:s)?|anhang(?:s)?|regulation|directive|act|standard|specification|document|"
         r"section|chapter|part|annex)")
DEFINING = {
    "de": re.compile(r"(?i)\b(?:bezeichnet|bezeichnen|bedeutet|bedeuten)\b[^.;:]{0,40}\b(?:ausdruck|begriff|bezeichnung)|"
                     r"\bbegriffsbestimmung|\bgelten\s+folgende\s+begriff|\bim\s+sinne\s+(?:dieser|dieses|des|der)\s+" + _SELF + r"\b"),
    "en": re.compile(r"(?i)\bmeans\b|\bdefinitions?\b|\bthe\s+following\s+(?:terms?|definitions?)\b|"
                     r"\bfor\s+the\s+purposes?\s+of\s+this\s+" + _SELF + r"\b"),
}
EXCLUDING = {
    "de": re.compile(r"(?i)\b(?:gilt|gelten)\s+nicht\b|\bfinde[tn]\s+keine\s+anwendung\b|\bnicht\s+anzuwenden\b|"
                     r"\bausgenommen\s+sind\b|\bausgeschlossen\s+sind\b|\bnicht\s+erfasst\b"),
    "en": re.compile(r"(?i)\b(?:does|do|shall)\s+not\s+apply\b|\bnot\s+applicable\b|\bare\s+excluded\b|\bexcluded\s+from\b|"
                     r"\bdoes\s+not\s+cover\b"),
}
APPLYING = {
    "de": re.compile(r"(?i)\b(?:gilt|gelten)\s+(?:auch\s+|nur\s+|ausschließlich\s+)?für\b|\bfinde[tn]\s+anwendung\b|"
                     r"\banwendungsbereich\b|\berfasst\s+(?:sind|werden)\b|\bzu[rm]?\s+\w+\s+gehören\b"),
    "en": re.compile(r"(?i)\b(?:applies|apply)\s+(?:only\s+)?to\b|\bscope\b|\bis\s+covered\b|\bare\s+covered\b"),
}
MODAL = {
    "de": [("prohibition", re.compile(r"(?i)\b(?:darf|dürfen)\b[^.;]{0,80}\b(?:nicht|kein\w*)\b|\b(?:nicht|kein\w*)\b[^.;]{0,40}\b(?:darf|dürfen)\b|"
                                      r"\bverboten\b|\bunzulässig\b|\bunterlassen\b")),
           ("recommendation", re.compile(r"(?i)\b(?:soll|sollen|sollte|sollten|empfohlen)\b")),
           ("obligation", re.compile(r"(?i)\b(?:muss|müssen|haben|hat|ist|sind)\b[^.;]{0,80}\bzu\s+[a-zäöüß]+en\b|\b(?:muss|müssen)\b|"
                                     r"\b[a-zäöüß]+zu[a-zäöüß]+en\b(?=[^.;]{0,20}(?:ist|sind)\b)|\bverpflichtet\b|"
                                     r"\b(?:gewährleisten|gewährleistet|stellen\s+sicher|sicherzustellen|sorgen|sorgt)\b|"
                                     r"\berforderlich\b|\bvorzusehen\b|\beinzuhalten\b")),
           ("permission", re.compile(r"(?i)\b(?:darf|dürfen|kann|können)\b|\bzulässig\b|\bgestattet\b"))],
    "en": [("prohibition", re.compile(r"(?i)\b(?:shall|must|may)\s+not\b|\bprohibited\b|\bnot\s+permitted\b")),
           ("recommendation", re.compile(r"(?i)\bshould\b|\brecommended\b")),
           ("obligation", re.compile(r"(?i)\b(?:shall|must)\b|\bis\s+required\b|\bare\s+required\b|\bensure\b")),
           ("permission", re.compile(r"(?i)\bmay\b|\bpermitted\b|\bis\s+allowed\b"))],
}
# what an uncited item of each kind is for the reviewer
KIND_LABEL = {"definition": "definition", "exclusion": "exclusion", "scope": "item of the applicability statement",
              "obligation": "obligation", "prohibition": "prohibition", "permission": "permission",
              "recommendation": "recommendation", "requirement": "requirement"}
NORMATIVE_KINDS = frozenset(KIND_LABEL)


BULLET = re.compile(r"\s*[-–—•▪·]\s+\S")  # an item of a list that the document structure holds as ordinary text


def other_items(elements: list[str], cited: list[str], items: Container[str], parent_of: ParentOf = default_parent) -> set[str]:
    """Of the elements a sentence runs through, those of the list items that `cited` does not name, when it names other items
    of the list: what they say is no wording of a rule about the named ones, also when it cites the introduction with them."""
    held = {e: set(items_above(e, items, parent_of)) for e in {*elements, *cited}}
    named = [e for e in cited if held[e] and not any(c != e and within(c, e, parent_of) for c in cited)]
    return {e for e in elements if held[e] and not any(within(e, n, parent_of) or held[e] <= held[n] for n in named)} if named else set()


def items_above(element: str, items: Container[str], parent_of: ParentOf = default_parent) -> list[str]:
    """The list items an element is or stands in, from the inside out."""
    out: list[str] = []
    current: str | None = element
    while current is not None:
        if current in items:
            out.append(current)
        current = parent_of(current)
    return out


def introducing(structure) -> dict[str, dict]:
    """For each list item, the element whose text introduces its list: the one before the first item, or the one the
    items stand in."""
    found: dict[str, dict] = {}

    def visit(nodes, above: dict) -> None:
        before = above
        for node in nodes or []:
            if not isinstance(node, dict):
                continue
            if node.get("type") in LIST_TYPES or BULLET.match(str(node.get("text") or "")):
                found[str(node.get("id"))] = before
            elif node.get("text"):
                before = node
            visit(node.get("children"), node)
    visit(structure, {})
    return found


@dataclass
class Item:
    id: str
    root: str  # the list's provision (the nearest enclosing element that is not a list item)
    top: str  # the top-level item it belongs to (itself for a top-level item)
    sentence: str | None  # the sentence it shares with its list, if the list is read as one sentence
    units: tuple[str, ...]  # its own coverage units (sentences, else its element) when it shares no sentence
    kind: str  # one of KIND_LABEL, or "descriptive"
    intro: str
    text: str
    nested: list[str] = field(default_factory=list)  # the nested items of a top-level item


def _language(source) -> str:
    return (source.language or "").split("-")[0].lower()


class _Tree:
    def __init__(self, legal: dict):
        self.nodes: dict[str, dict] = {}
        self.parent: dict[str, str | None] = {}

        def visit(items, parent):
            for n in items or []:
                if isinstance(n, dict) and isinstance(n.get("id"), str):
                    self.nodes[n["id"]] = n
                    self.parent[n["id"]] = parent
                    visit(n.get("children"), n["id"])
        visit(legal.get("structure"), None)

    def within(self, element: str, root: str) -> bool:
        while element:
            if element == root:
                return True
            element = self.parent.get(element)
        return False

    def is_item(self, element: str | None) -> bool:
        return bool(element) and (self.nodes.get(element) or {}).get("type") in LIST_TYPES

    def text(self, element: str) -> str:
        return str((self.nodes.get(element) or {}).get("text") or "").strip()

    def items_below(self, element: str) -> list[str]:
        out = []
        for child in (self.nodes.get(element) or {}).get("children") or []:
            if isinstance(child, dict) and child.get("type") in LIST_TYPES:
                out.append(child["id"])
                out += self.items_below(child["id"])
        return out


def _kind(intro: str, text: str, language: str, defining: bool, applying: bool, normative) -> str:
    """What an item states, from the wording of its list and its own text."""
    if defining or (DEFINING.get(language) and DEFINING[language].search(intro)):
        return "definition"
    if EXCLUDING.get(language) and EXCLUDING[language].search(intro):
        return "exclusion"
    if applying or (APPLYING.get(language) and APPLYING[language].search(intro)):
        return "scope"
    both = f"{intro} {text}"
    for kind, pattern in MODAL.get(language, []):
        if pattern.search(both):
            return kind
    return "requirement" if normative(both) else "descriptive"


def items(legal: dict, source, defining_elements: set[str] = frozenset(), applying_elements: set[str] = frozenset()) -> list[Item]:
    """The top-level items of lists, in the part `source` covers (its elements: in scope, with text,
    not informative). `defining_elements`: elements of the document's definitions provisions; `applying_elements`: elements
    of its applicability provisions."""
    tree = _Tree(legal)
    language = _language(source)
    out: list[Item] = []

    def normative(text: str) -> bool:
        from odos.rule_json.source_text import NORMATIVE_WORDING
        pattern = NORMATIVE_WORDING.get(language)
        if source.profile_words:
            pattern = f"{pattern}|{source.profile_words}" if pattern else source.profile_words
        return bool(pattern) and bool(re.search(pattern, text, re.I))

    def shared(element: str) -> str | None:
        """The sentence the element shares with other elements (a list read as one sentence), if any."""
        for sentence in source.sentences_of.get(element, []):
            if len(source.sentence_elements.get(sentence, ())) > 1:
                return sentence
        return None

    for element in source.elements:
        if not tree.is_item(element) or tree.is_item(tree.parent.get(element)):
            continue  # only top-level items; nested ones belong to them
        if source.category_of(element) == "informative" or REPEALED.match(tree.text(element)):
            continue
        sentence = shared(element)
        root = tree.parent.get(element)
        root_node = tree.nodes.get(root) or {}
        siblings = [c for c in root_node.get("children") or [] if isinstance(c, dict)]
        intro = " ".join([tree.text(root), *(tree.text(c["id"]) for c in siblings if c.get("type") not in LIST_TYPES)]).strip()
        nested = [n for n in tree.items_below(element) if n in source.elements and not REPEALED.match(tree.text(n))]
        text = " ".join([tree.text(element), *(tree.text(n) for n in nested)]).strip()
        kind = _kind(intro, text, language, element in defining_elements or source.category_of(element) == "definition",
                     element in applying_elements and not (EXCLUDING.get(language) and EXCLUDING[language].search(intro)),
                     normative)
        own = () if sentence else tuple(dict.fromkeys(u for e in [element, *nested] for u in source.sentences_of.get(e, [e] if e in source.elements else [])))
        out.append(Item(element, root, element, sentence, own, kind, intro, text, nested))
    return out


def _cites(tree_within, citations: list[Source], element: str) -> bool:
    """Whether a citation names the element, an element inside it, or an element that contains it."""
    return any(tree_within(c.element, element) or tree_within(element, c.element) for c in citations if isinstance(c.element, str))


def coverage(legal: dict, source, cited: list[list[Source]], rejected: list[list[Source]] | None = None,
             defining_elements: set[str] = frozenset(), applying_elements: set[str] = frozenset()) -> dict:
    """The list items no accepted record cites as its wording (`uncited`, each with its `kind` and a `reason`), and
    counts per kind. Reasons: `possibly_missing`; `cited_only_by_rejected` (a rejected candidate cites it);
    `definition_used` / `referenced` (a record cites it as definition, context or reference: its content is used, not
    stated)."""
    tree = _Tree(legal)
    primary = [c for citations in cited for c in citations if c.role == "primary"]
    supporting = [c for citations in cited for c in citations if c.role in ("context", "reference", "definition")]
    candidates = [c for citations in rejected or [] for c in citations]
    found = items(legal, source, defining_elements, applying_elements)
    uncited: list[dict] = []
    by_kind: dict[str, dict[str, int]] = {}
    sentences: dict[str, dict[str, int]] = {}
    replaced: set[str] = set()  # the own units of uncited items, reported by the item

    def entry(item: Item, element: str, text: str, nested_of: str | None = None) -> dict:
        reason = ("cited_only_by_rejected" if _cites(tree.within, candidates, element) else
                  ("definition_used" if item.kind == "definition" else "referenced") if _cites(tree.within, supporting, element)
                  else "possibly_missing")
        shown = text[:160] + ("…" if len(text) > 160 else "")
        return {"id": element, "text": shown, "category": "definition" if item.kind == "definition" else "provision",
                "kind": item.kind, "listItem": True, "sentence": item.sentence, "list": item.root,
                "intro": item.intro[:120] + ("…" if len(item.intro) > 120 else ""), "reason": reason,
                **({"units": list(item.units)} if item.units else {}),
                **({"nestedIn": nested_of} if nested_of else {})}

    for item in found:
        counts = by_kind.setdefault(item.kind, {"items": 0, "cited": 0})
        counts["items"] += 1
        per_sentence = sentences.setdefault(item.sentence, {"items": 0, "normative": 0, "uncited": 0}) if item.sentence \
            else {"items": 0, "normative": 0, "uncited": 0}
        per_sentence["items"] += 1
        per_sentence["normative"] += item.kind in NORMATIVE_KINDS
        if _cites(tree.within, primary, item.id):
            counts["cited"] += 1
            if item.kind in NORMATIVE_KINDS:
                # cited through some of its nested items: the others are reported on their own
                for n in item.nested:
                    if tree.items_below(n):
                        continue  # a group of further items: its leaves are checked
                    if not _cites(tree.within, primary, n):
                        uncited.append(entry(item, n, tree.text(n), item.id))
            continue
        if item.kind in NORMATIVE_KINDS:
            per_sentence["uncited"] += 1
            uncited.append(entry(item, item.id, item.text))
            replaced |= set(item.units)
    normative = {k: v for k, v in by_kind.items() if k in NORMATIVE_KINDS}
    return {
        "uncited": uncited,
        "summary": {
            "lists": len({i.root for i in found}), "items": len(found),
            "normativeItems": sum(v["items"] for v in normative.values()),
            "normativeItemsCited": sum(v["cited"] for v in normative.values()),
            "byKind": by_kind,
            "uncitedByKind": {k: sum(1 for e in uncited if e["kind"] == k and e["reason"] == "possibly_missing") for k in normative},
        },
        # the sentences whose list items carry their normative content (an uncited one is reported by its items), and the
        # own sentences of the uncited items
        "sentences": {s for s, c in sentences.items() if c["normative"]} | replaced,
    }
