"""Where definitions are in a Legal JSON document: definition units, their items, and embedded definitions.

1. Definition units are found by what they say, never by number: a heading like "Begriffsbestimmungen", "Begriffe",
   "Terms and definitions" or "Symbole"; a sentence that introduces definitions ("gelten folgende
   Begriffsbestimmungen:", "the following definitions apply"); technical-standard `definition` nodes; formula legends.
2. Items of a unit: quoted terms („X“ bezeichnet …, ‘X’ means …), labels ("X: …"), provisions made of definition
   sentences ("X sind …", "X ist, wer …"), symbol lines and symbol tables.
3. Embedded definitions anywhere else in the normative text, sentence by sentence (`patterns.embedded`).

Every candidate keeps the exact text ranges ([start, end) of a node's `text`) it was read from.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass, field
from itertools import takewhile
from typing import NamedTuple

from odos.definitions import patterns, semantics
from odos.definitions.text import OBLIQUE_CASE_RULES, citation_form, clauses, clean_term, normalize_term, same_term, sentences, stem, trimmed

DEFINITIONS_TITLE = re.compile(r"^\s*(?:Begriffe|Begriffsbestimmungen?|Definitionen|Definitions?|Terms and definitions|Terms, definitions|"
                               r"Terms|Symbole|Symbols?|Formelzeichen|Abkürzungen|Abbreviated terms|Abkürzungen und Symbole)\b", re.I)
SYMBOLS_TITLE = re.compile(r"^\s*(?:Symbole|Symbols?|Formelzeichen|Abkürzungen|Abbreviated terms)\b", re.I)
DEFINITIONS_INTRO = re.compile(
    r"(?:gelten\s+(?:die\s+)?folgenden?\s+Begriffsbestimmungen|gelten\s+folgende\s+Begriffe|bezeichnet\s+der\s+Ausdruck\s*:?\s*$|"
    r"bezeichnen?\s+die\s+(?:Begriffe|Ausdrücke)\s*:?\s*$|(?:^|[.]\s+)(?:\d{1,2}\s*)?Im\s+Sinne\s+(?:dieses|dieser)\s+\w+\s+(?:ist|sind|bezeichnet)\s*:?\s*$|"
    r"\b(?:bedeute[nt]|sind|ist)\s+im\s+Sinne\s+(?:dieses|dieser)\s+\w+\s*:\s*$|"  # "Ferner bedeuten im Sinne dieses Gesetzes:"
    r"following\s+(?:terms\s+and\s+)?definitions\s+(?:shall\s+)?apply|following\s+terms\s+(?:shall\s+)?apply|"
    r"following\s+(?:symbols|abbreviated terms|abbreviations)\s+(?:shall\s+)?apply|gelten\s+die\s+folgenden\s+(?:Symbole|Formelzeichen))", re.I)
LEADING_QUOTED = re.compile(rf"^\s*{patterns.QUOTED_TERM}\s*(?P<rest>.*)$", re.S)
ARTICLE_QUOTED = re.compile(rf"^\s*(?:Eine?|Der|Die|Das|A|An|The)\s+{patterns.QUOTED_TERM}\s*,?\s*(?:ist|sind|bezeichnet|is|are|means)\b")
AUSDRUCK = re.compile(r"\bbezeichnet\s+der\s+Ausdruck\s+[„\"“](?P<t>[^“”\"]+)[“”\"]")
LABEL = re.compile(r"^\s*(?P<t>[A-ZÄÖÜ][^:;,.()]{0,60}?)\s*(?:\((?P<abbr>[^\s()]{1,12})\)\s*)?:\s*(?P<rest>.*)$", re.S)  # "X (XY): …"
# "Nachtstunde jede Stunde …" in a list whose other items read "Mondlicht: …": the label without its colon, before a determiner
BARE_LABEL = re.compile(r"^\s*(?P<t>[A-ZÄÖÜ][\w-]*(?:\s+(?:oder|und)\s+[A-ZÄÖÜ][\w-]*)?)\s+(?P<d>(?:jede[rsnm]?|alle|der|die|das|ein|eine|einer|eines)\s)")
# "Im Sinne dieses Gesetzes ist:" with its items ("Betreiber, wer …"): the introduction holds the verb of each item
VERB_LEAD = re.compile(rf"{patterns.SCOPE_LEAD_DE}\s+(?:ist|sind)(?=\s*:?\s*$)", re.I)
DEEMED_LIST = re.compile(r"\b(?:gelten|gilt)\s+als\s+(?P<t>(?:[a-zäöüß]+\s+)?[A-ZÄÖÜ][\w-]*)\s*:?\s*$")
DASH_ITEM = re.compile(r"^\s*[—–\-•]\s+")
SYMBOL_TABLE_HEAD = re.compile(r"^(?:symbol|formelzeichen|kurzzeichen|zeichen|abkürzung|abbreviation|term|begriff)$", re.I)
OPEN_END = re.compile(r"(?:\b(?:wer|die|der|das|den|dem|deren|dessen|wenn|soweit|sofern|und|oder|sowie|insbesondere|who|which|that|"
                      r"where|if|and|or)|,)\s*$", re.I)  # a sentence its list items continue
TERM_TABLE_HEAD = re.compile(r"^(?:terms?|begriffe?|benennung|ausdruck|bezeichnung)$", re.I)
DEFINITION_COLUMN = re.compile(r"^(?:definition|begriffsbestimmung|erklärung|bedeutung|beschreibung|meaning|description|explanation)$", re.I)

SKIPPED_TYPES = {"recital", "citation", "recitalsIntro", "preamble", "preambleFormula", "enactingFormula", "finalFormula", "signature",
                 "conclusions", "tableOfContents", "tocEntry", "frontMatter", "documentTitle", "bibliography", "bibliographicEntry",
                 "index", "foreword", "picture", "figure"}
NOTE_TYPES = {"note", "example"}
# a note or example that the parser left as ordinary text ("Anmerkung 1 zum Begriff: …", "Note 1 to entry: …", "EXAMPLE: …")
NOTE_LABEL = re.compile(r"^\s*(?:Anmerkung|ANMERKUNG|Note|NOTE|Beispiel|BEISPIEL|Example|EXAMPLE)(?:\s+\d+)?"
                        r"(?:\s+(?:zum\s+(?:Begriff|Eintrag)|to\s+entry))?\s*:")
# the title of a heading that groups terminology entries ("Allgemeine Begriffe", "Terms relating to …"): not a term
# ("general contractor" is one)
GROUP_TITLE = re.compile(r"\b(?:Begriffe|Benennungen|Definitionen|Definitions)\b|^\W*(?:Allgemeines|General|Terms)\W*$|"
                         r"^\W*(?:Allgemeines|(?:\w+\s+)?Terms)\s+(?:relating|related|concerning|used|specific|zu|für|for)\b|"
                         r"^\W*(?:General|Basic|Common|Fundamental|Other|Further|Specific)\s+terms\b", re.I)
LIST_TYPES = {"number", "point", "letter", "item", "listItem", "dashItem", "subpoint"}
# the scope kind of a governing unit by its Legal JSON type (other provisions: "paragraph")
UNIT_KINDS = {"annex": "annex", "clause": "clause", "article": "paragraph", "section": "paragraph", "paragraph": "paragraph",
              "subsection": "paragraph", "chapter": "section", "division": "section", "subdivision": "section", "part": "part",
              "title": "part"}


class Part(NamedTuple):
    """[start, end) of the `text` of one Legal JSON node, or (for a table) one row of its `rows` (one cell of it when
    `column` is set)."""

    element_id: str
    start: int
    end: int
    row: int | None = None
    column: int | None = None


@dataclass
class Candidate:
    term: str
    kind: str
    anchor: str
    location: str  # dedicated | embedded
    parts: list[Part] = field(default_factory=list)
    notes: list[Part] = field(default_factory=list)
    rules: list[str] = field(default_factory=list)
    aliases: list[str] = field(default_factory=list)
    flags: list[str] = field(default_factory=list)
    unit_id: str | None = None  # the definitions unit the candidate was read from
    governs: str | None = None  # an element the definition is bound to by structure (a formula for its legend)
    definiens: list[Part] | None = None  # the defining expression (definiens.compute); None: not computed yet
    after: int | None = None  # where it starts in the anchor's text, when the pattern that found the definition settled that
    designates: str | None = None  # designations: phrase | clause
    designations: list[tuple[str, str | None, Part | None]] = field(default_factory=list)  # (text, type, where)
    negated: bool = False  # a designation of a phrase introduced by "ohne"/"without"
    antecedent: Candidate | None = None  # a deeming with a pronoun subject ("Andernfalls gelten sie als T"): the deeming it continues
    equation: object = None  # formulas.Equation the symbol is the result or an operand of
    role: str | None = None  # result | operand
    category: str = "definition"
    status: str = "confirmed"
    reasons: list[str] = field(default_factory=list)

    @property
    def citation(self) -> str | None:
        """The nominative form of a term read after a preposition ("Unter baulichen Anlagen …"), if it differs."""
        form = citation_form(self.term) if OBLIQUE_CASE_RULES.intersection(self.rules) else self.term
        return form if form != self.term else None

    @property
    def key(self) -> str:
        """Match key: the same key means the same term, not the same definition."""
        return normalize_term(self.citation or self.term)

    @property
    def same(self) -> str:
        """Identity key: definitions with the same one define the same term; symbols and other short terms are
        case-sensitive ("R" ≠ "r")."""
        return self.term if self.kind == "symbol" or len(self.term) <= 3 else self.key


class Document:
    """An index over the `structure` of a Legal JSON document. Nodes without an id cannot be cited and are not read."""

    def __init__(self, legal: dict):
        self.legal = legal
        self.lang = str(legal.get("language") or "de").split(",")[0].strip().lower()
        self.nodes: dict[str, dict] = {}
        self.parent: dict[str, str | None] = {}
        self.top: dict[str, str] = {}
        self.order: list[str] = []
        self.children: dict[str | None, list[str]] = {None: []}
        self._walk(legal.get("structure") or [], None, None)
        self.rank = {eid: k for k, eid in enumerate(self.order)}
        # the first top-level division of the normative text (loose lines before it, such as a title, do not count)
        tops = [e for e in self.children[None] if self.type(e) not in SKIPPED_TYPES | {"unrecognized", "text"}]
        self.first_top = tops[0] if tops else None
        self.cross_references: dict[str, list[dict]] = {}
        for ref in legal.get("crossReferences") or []:
            if isinstance(ref, dict) and ref.get("sourceElementId"):
                self.cross_references.setdefault(ref["sourceElementId"], []).append(ref)
        # where the footnote reference marks stood that the text of an element no longer prints (`references[].offset`)
        self.marks: dict[str, set[int]] = {}
        for note in legal.get("footnotes") or []:
            for ref in note.get("references") or [] if isinstance(note, dict) else []:
                if isinstance(ref, dict) and isinstance(ref.get("offset"), int) and isinstance(ref.get("elementId"), str):
                    self.marks.setdefault(ref["elementId"], set()).add(ref["offset"])

    def _walk(self, items: list, parent: str | None, top: str | None) -> None:
        for node in items:
            if not isinstance(node, dict):
                continue
            eid = node.get("id")
            if not isinstance(eid, str) or not eid or eid in self.nodes:
                self._walk(node.get("children") or [], parent, top)
                continue
            self.nodes[eid] = node
            self.parent[eid] = parent
            self.top[eid] = top or eid
            self.order.append(eid)
            self.children.setdefault(parent, []).append(eid)
            self.children.setdefault(eid, [])
            self._walk(node.get("children") or [], eid, top or eid)

    def type(self, eid: str) -> str:
        return str(self.nodes[eid].get("type") or "")

    def text(self, eid: str) -> str:
        text = self.nodes[eid].get("text")
        return text if isinstance(text, str) else ""

    def title(self, eid: str) -> str:
        title = self.nodes[eid].get("title")
        return title if isinstance(title, str) else ""

    def subtree(self, eid: str) -> list[str]:
        out = [eid]
        for child in self.children.get(eid, []):
            out += self.subtree(child)
        return out

    def ancestors(self, eid: str) -> list[str]:
        out, current = [], self.parent.get(eid)
        while current:
            out.append(current)
            current = self.parent.get(current)
        return out

    def skipped(self, eid: str) -> bool:
        return any(self.type(a) in SKIPPED_TYPES for a in [eid, *self.ancestors(eid)])

    def explanatory(self, eid: str) -> bool:
        """A note or example (typed, or labelled in its text) or an item of the list one opens: explanatory, never the
        source of a normative definition."""
        return bool(NOTE_LABEL.match(self.text(eid))) or any(self.type(a) in NOTE_TYPES or self._continues_note(a) for a in [eid, *self.ancestors(eid)])

    def _continues_note(self, eid: str) -> bool:
        """An item of the list that a note before it opens ("NOTE 1 The guard may" and the sibling items "— act alone, …")."""
        if self.type(eid) not in LIST_TYPES:
            return False
        opener = next((x for x in self.preceding_siblings(eid) if self.type(x) not in LIST_TYPES), None)
        return opener is not None and self.type(opener) in NOTE_TYPES and not semantics.ENDED.search(self.text(opener))

    def following_siblings(self, eid: str) -> list[str]:
        siblings = self.children.get(self.parent.get(eid), [])
        return siblings[siblings.index(eid) + 1:] if eid in siblings else []

    def preceding_siblings(self, eid: str) -> list[str]:
        """The siblings before the element, nearest first."""
        siblings = self.children.get(self.parent.get(eid), [])
        return siblings[:siblings.index(eid)][::-1] if eid in siblings else []

    def following_items(self, eid: str) -> list[str]:
        """The siblings right after `eid` that are items of a list it opens: dash items ("— obere Streckgrenze …") or,
        after a text that is no list item itself, labelled items ("a) gegen unbefugte Öffnung gesichert ist und")."""
        labelled = self.type(eid) not in LIST_TYPES
        return list(takewhile(lambda x: DASH_ITEM.match(self.text(x)) or labelled and self.type(x) in LIST_TYPES, self.following_siblings(eid)))

    def part_text(self, part: Part) -> str:
        if part.row is not None:  # a symbol table row: symbol and meaning (the first two cells), or one cell
            row = self.nodes[part.element_id]["rows"][part.row]
            if part.column is not None:
                return str(row[part.column]).strip() if part.column < len(row) else ""
            return " ".join(str(cell).strip() for cell in row[:2] if str(cell).strip())
        return self.text(part.element_id)[part.start:part.end]


EMBEDDED_SHORT_FORM = re.compile(r"^(?P<t>.+?)\s*\((?P<a>[^()]{1,12})\)\s*$")


def split_designation(c: Candidate, raw: str, start: int | None) -> None:
    """„maximal zulässiger Druck (PS)“: the abbreviation or symbol written inside a quoted term or a title is a designation
    of the term, not part of it (a variant qualifier such as "(Entwurfsmuster)" stays part of the term). `start`: where
    `raw` is written in the text of the anchor (None: in its title)."""
    m = EMBEDDED_SHORT_FORM.match(raw)
    if m and patterns.looks_abbreviated(m.group("a")):
        c.term = clean_term(m.group("t"))
        c.designations.append((m.group("a"), None, None if start is None else Part(c.anchor, start + m.start("a"), start + m.end("a"))))


def whole(d: Document, eid: str) -> Part:
    text = d.text(eid)
    return Part(eid, *trimmed(text, 0, len(text)))


class Extractor:
    def __init__(self, d: Document):
        self.d = d

    def candidates(self) -> list[Candidate]:
        d = self.d
        found: list[Candidate] = []
        in_units: set[str] = set()
        self.unit_of: dict[str, str] = {}
        for unit, items in self.units():
            symbols = bool(SYMBOLS_TITLE.search(d.title(unit)))
            for item in items:
                in_units.update(d.subtree(item))
                self.unit_of.update((x, unit) for x in d.subtree(item))
                found += self.item(item, unit, symbols)
        for eid in d.order:  # technical-standard entries outside a titled unit
            if d.type(eid) == "definition" and eid not in in_units and not d.skipped(eid):
                in_units.update(d.subtree(eid))
                found += self.entries(eid, d.parent[eid] or eid)
        for eid in d.order:
            if not d.skipped(eid) and d.type(eid) == "table" and d.nodes[eid].get("rows"):
                found += self.symbol_table(eid)
        from odos.definitions import formulas  # formulas builds on this module's index
        self.equations = formulas.equations(d)
        found += formulas.symbols(d, self.equations, self.unit_of)
        read: dict[str, list[Part]] = {}  # what the readers of the units have used
        for part in (p for c in found for p in c.parts):
            read.setdefault(part.element_id, []).append(part)

        def by_unit(eid: str, start: int, end: int) -> bool:
            """A sentence the reader of its unit made nothing of ("Im Sinne dieser Verordnung ist ein X …") is read like
            one of any other provision."""
            return eid in in_units and (any(p.start < end and start < p.end for p in read.get(eid, ())) or any(a in read for a in d.ancestors(eid)))

        for eid in d.order:
            if not d.skipped(eid) and d.type(eid) != "table" and d.text(eid) and not d.explanatory(eid):
                found += self.embedded(eid, by_unit)
        return deduplicate(found, d)

    # ── definition units ──────────────────────────────────────────────────────────────────────────────────────────────
    def units(self) -> list[tuple[str, list[str]]]:
        """(unit id, item ids): innermost titled units, then runs of items introduced by a sentence."""
        d = self.d
        titled = [e for e in d.order if DEFINITIONS_TITLE.search(d.title(e)) and not d.skipped(e) and d.type(e) != "definition"]
        # a unit inside another ("1.1 Symbole" in "§ 1 Begriffsbestimmungen") is read on its own; the outer unit keeps its other items
        found = [(e, [c for c in d.children.get(e, []) if c not in titled]) for e in titled]
        in_titled = {x for e in titled for x in d.subtree(e)}
        for eid in d.order:
            if eid in in_titled or d.skipped(eid) or not DEFINITIONS_INTRO.search(d.text(eid)):
                continue
            if d.children.get(eid):
                found.append((eid, d.children[eid]))
                continue
            if run := list(takewhile(lambda x: d.type(x) in LIST_TYPES, d.following_siblings(eid))):
                found.append((d.parent[eid] or eid, run))
        return found

    # ── items of a unit ───────────────────────────────────────────────────────────────────────────────────────────────
    def item(self, eid: str, unit: str, symbols: bool) -> list[Candidate]:
        d = self.d
        kind = d.type(eid)
        own = d.text(eid)
        if kind == "definition" or (kind == "clause" and d.title(eid) and not own):
            return self.entries(eid, unit)
        if kind in NOTE_TYPES or kind == "table":
            return []
        if not own:  # a level of the hierarchy without words of its own: the items are below it
            return [c for child in d.children.get(eid, []) if d.type(child) != "text" for c in self.item(child, unit, symbols)]
        if DEFINITIONS_INTRO.search(own) and not LEADING_QUOTED.match(own) and not AUSDRUCK.search(own):
            # an introduction ("Es bezeichnen die Begriffe:"): its children are the items
            return [c for child in d.children.get(eid, []) for c in self.item(child, unit, symbols)]
        if symbols and (symbol := patterns.symbol_line(own)):
            c = Candidate(symbol[0], "symbol", eid, "dedicated", rules=["symbol-line"], aliases=[symbol[1]] if symbol[1] else [], unit_id=unit)
            self.attach(eid, c)
            if own.rstrip().endswith(":"):  # "R e/t bezeichnet folgende Werte:" and the items after it
                for item in d.following_items(eid):
                    self.attach(item, c)
            return [c]
        if (m := LEADING_QUOTED.match(own)) and len(m.group("t").split()) <= 14:
            c = Candidate(clean_term(m.group("t")), "list_item", eid, "dedicated", rules=["quoted-term"], unit_id=unit)
            split_designation(c, m.group("t"), m.start("t"))
            if alias := re.match(r"^(?:oder|bzw\.|or|und|and)\s+[„\"“‚‘']\s*([^“”\"‘’]{1,80}?)\s*[“”\"‘’]", m.group("rest")):
                c.aliases.append(clean_term(alias.group(1)))
            self.attach(eid, c)
            explained = re.match(r"^\W*,?\s*d\.\s*h\.", own[m.end("t"):])  # "„bewegliche Anlagen“, d. h. …" defines the item itself
            if re.match(r"^\W*(?:gelten|gilt)\b", own[m.end("t"):]) or (re.search(r"\bgelten\s+als\b", d.text(d.parent[eid] or eid)) and not explained):
                c.flags.append("deeming")
            return [c]
        if m := ARTICLE_QUOTED.match(own):
            c = Candidate(clean_term(m.group("t")), "list_item", eid, "dedicated", rules=["article-quoted-term"], unit_id=unit)
            self.attach(eid, c)
            return [c]
        if m := AUSDRUCK.search(own):
            c = Candidate(clean_term(m.group("t")), "list_item", eid, "dedicated", rules=["ausdruck"], unit_id=unit)
            self.attach(eid, c)
            return [c]
        if (m := LABEL.match(own)) and len(m.group("t").split()) <= 6 \
                and not re.search(r"\b(?:ist|sind|gilt|gelten|umfasst|gehören|bezeichnet)\b", m.group("t")):
            c = Candidate(clean_term(m.group("t")), "list_item", eid, "dedicated", rules=["label"], unit_id=unit)
            if m.group("abbr"):  # "Sammelbecken (SB): …": the short form in brackets designates the term
                c.designations.append((m.group("abbr"), None, Part(eid, m.start("abbr"), m.end("abbr"))))
            self.attach(eid, c)
            return [c]
        if (m := BARE_LABEL.match(own)) and self.labelled_list(eid):
            c = Candidate(clean_term(m.group("t")), "list_item", eid, "dedicated", rules=["bare-label"], unit_id=unit)
            self.attach(eid, c)
            return [c]
        if hit := self.completes_lead(eid):
            c = Candidate(clean_term(hit.term), "list_item", eid, "dedicated", rules=["lead-verb"], flags=list(hit.flags), unit_id=unit)
            self.attach(eid, c)
            c.after = own.index(hit.term) + len(hit.term)
            return [c]
        if (m := DEEMED_LIST.search(own)) and d.children.get(eid):
            # "Für Zwecke dieser Richtlinie gelten als Geräte" + a list: the list says what else the term covers, and
            # each listed term is a deemed definition
            listed = [c for child in d.children[eid] for c in self.item(child, unit, False)]
            if listed:
                c = Candidate(clean_term(m.group("t")), "deeming", eid, "dedicated", rules=["deemed-list"], flags=["deeming"], unit_id=unit)
                self.attach(eid, c)
                c.definiens = c.parts[1:]
                return [c, *listed]
        return self.provision(eid, unit)

    def completes_lead(self, eid: str) -> patterns.Hit | None:
        """What an item defines that is only a sentence together with its introduction ("Im Sinne dieses Gesetzes ist:" and
        "Betreiber, wer …"): the inverted sentence forms read the two as one."""
        d = self.d
        before = (d.parent[eid], *(x for x in d.preceding_siblings(eid) if d.type(x) not in LIST_TYPES))
        lead = next((m.group(0) for x in before if x and (m := VERB_LEAD.search(d.text(x)))), None)
        if lead is None or d.type(eid) not in LIST_TYPES:
            return None
        hits = patterns.embedded(f"{lead} {d.text(eid)}", "de", inside_unit=False)
        return next((h for h in hits if h.rule in ("im-sinne-pre", "scoped-inverted") and h.term in d.text(eid)), None)

    def labelled_list(self, eid: str) -> bool:
        """Whether most other items of the list `eid` stands in read "Label: …"."""
        others = [x for x in self.d.children.get(self.d.parent.get(eid), []) if x != eid and self.d.type(x) == self.d.type(eid)]
        return len(others) >= 2 and 2 * sum(bool(LABEL.match(self.d.text(x))) for x in others) > len(others)

    def entries(self, eid: str, unit: str) -> list[Candidate]:
        """A numbered, titled node of a terminology clause and the entries below it, at any depth. The node is an entry
        itself when it states a meaning of its own; a heading that only groups entries ("3.1 Terms relating to …") is
        none, and one whose text is a sentence about the group is no definition either."""
        d = self.d
        nested = [x for x in d.children.get(eid, []) if self.is_entry(x)]
        own = [x for x in [eid, *d.children.get(eid, [])] if d.text(x) and (x == eid or d.type(x) == "text") and not d.explanatory(x)]
        # marked as an entry by the parser, nothing below it, and not the heading of a list ("the following abbreviations apply")
        plain = d.type(eid) == "definition" and not nested and not (own and DEFINITIONS_INTRO.search(d.text(own[0])))
        states = bool(own) and not GROUP_TITLE.search(d.title(eid)) and not patterns.statement(d.text(own[0]))
        out = self.term_entry(eid, unit) if plain or states else []
        return out + [c for x in nested for c in self.entries(x, unit)]

    def is_entry(self, eid: str) -> bool:
        return self.d.type(eid) == "definition" or (self.d.type(eid) == "clause" and bool(self.d.title(eid)))

    def attach(self, eid: str, c: Candidate) -> None:
        """All text of the subtree of `eid`, in document order, without the entries nested in it (definitions of their
        own); notes and examples are kept apart."""
        nested = {y for x in self.d.subtree(eid) if x != eid and self.is_entry(x) for y in self.d.subtree(x)}
        for x in self.d.subtree(eid):
            if x in nested:
                continue
            if self.d.type(x) == "table" or not self.d.text(x):
                continue
            (c.notes if self.d.explanatory(x) else c.parts).append(whole(self.d, x))

    def term_entry(self, eid: str, unit: str) -> list[Candidate]:
        """A technical-standard term entry: the node's title is the term, its text children are the definition."""
        d = self.d
        term = clean_term(d.title(eid))
        c = Candidate(term, "term_entry", eid, "dedicated", rules=["definition-element"], unit_id=unit)
        split_designation(c, d.title(eid), None)
        self.attach(eid, c)
        if not c.parts:
            c.flags.append("missing_definition_text")
        names = [p.strip() for p in re.split(r"\s+(?:und|and)\s+", term) if p.strip()]
        if len(names) > 1:  # "A und B": two terms defined sentence by sentence
            split = []
            for part in c.parts:
                text = d.text(part.element_id)
                for start, end in sentences(text):
                    hit = patterns.copula_subject(text[start:end], d.lang, lenient=True)
                    if hit and any(clean_term(hit[0]).casefold() == clean_term(n).casefold() for n in names):
                        split.append(Candidate(clean_term(hit[0]), "sentence", part.element_id, "dedicated",
                                               parts=[Part(part.element_id, *trimmed(text, start, end))], rules=["entry-split", hit[1]],
                                               unit_id=unit))
            if len(split) >= 2:
                return split
            c.flags.append("ambiguous_term")
        return [c]

    def symbol_table(self, eid: str) -> list[Candidate]:
        """Rows of a table whose first column is headed "Symbol", "Formelzeichen", "Abkürzung", …: symbol and meaning."""
        rows = self.d.nodes[eid]["rows"]
        if not rows or not rows[0]:
            return []
        head = [str(cell).strip() for cell in rows[0]]
        if TERM_TABLE_HEAD.match(head[0]) and len(head) > 1 and DEFINITION_COLUMN.match(head[1]):
            # a definitions table ("Begriff | Erklärung"): each row defines its term
            return [Candidate(clean_term(str(row[0])), "term_entry", eid, "dedicated", parts=[Part(eid, 0, 0, k)], rules=["term-table"],
                              unit_id=self.d.parent[eid])
                    for k, row in enumerate(rows) if k > 0 and row and str(row[0]).strip()]
        if not SYMBOL_TABLE_HEAD.match(head[0]) or TERM_TABLE_HEAD.match(head[0]):  # "Begriff | Abschnitt": an index of terms
            return []
        return [Candidate(str(row[0]).strip(), "symbol", eid, "dedicated", parts=[Part(eid, 0, 0, k)], rules=["symbol-table"],
                          unit_id=self.d.parent[eid])
                for k, row in enumerate(rows) if k > 0 and row and str(row[0]).strip()]

    def provision(self, eid: str, unit: str) -> list[Candidate]:
        """An item made of sentences: a definition sentence opens a definition (the item's first sentence may use the
        lenient form "X sind:"); other sentences, list children and text children continue it. List children of an
        item that opened no definition are items themselves ("Gebäudeklasse 1: …")."""
        d = self.d
        out: list[Candidate] = []
        state: dict = {"current": None, "first": True}

        def feed(x: str) -> None:
            text = d.text(x)
            for start, end in sentences(text):
                sentence, current = text[start:end], state["current"]
                sorted_ = patterns.classification(sentence) if d.lang != "en" else None
                hit = ((sorted_.term, "classified-if") if sorted_ else None) or patterns.copula_subject(sentence, d.lang, lenient=state["first"]) \
                    or patterns.understood_as(sentence) or patterns.unit_sentence(sentence)
                state["first"] = False
                part = Part(x, *trimmed(text, start, end))
                if hit and not (current and (same_term(hit[0], current.term) or any(same_term(hit[0], a) for a in current.aliases))):
                    c = Candidate(clean_term(hit[0]), "provision", x, "dedicated", parts=[part], rules=[hit[1]], unit_id=unit)
                    if hit[1] in ("deeming", "extension"):
                        c.flags.append(hit[1])
                    if sorted_ and hit[1] == "classified-if":
                        c.after = start + sorted_.after  # "Kammern sind helle Kammern, wenn …": the condition defines the class
                    if hit[1] == "deeming" and current is not None and "deeming" in current.flags and patterns.PRONOUN_DEEMED.match(sentence.lstrip()):
                        c.antecedent = current  # "Andernfalls gelten sie als T": "sie" is what the deeming before it names
                        if semantics.COMPLEMENTARY.match(sentence.lstrip()):
                            current.parts.append(part)  # and the sentence is that deeming's other branch
                    state["current"] = c
                    out.append(c)
                elif current is not None and patterns.requirement(sentence) and not mentions(sentence, current):
                    state["current"] = None  # "The operator shall use …": a requirement, not the definition's own statement
                elif current is not None:
                    current.parts.append(part)

        def children(x: str) -> None:
            for child in d.children.get(x, []):
                kind = d.type(child)
                if kind == "table":
                    continue
                if kind in NOTE_TYPES or d.explanatory(child):
                    if state["current"] and d.text(child):
                        state["current"].notes.append(whole(d, child))
                    continue
                if kind == "text":
                    if d.text(child):
                        feed(child)
                    children(child)
                elif state["current"] is None:
                    out.extend(self.item(child, unit, False))
                else:
                    self.attach(child, state["current"])

        feed(eid)
        children(eid)
        return out

    # ── embedded definitions ──────────────────────────────────────────────────────────────────────────────────────────
    def embedded(self, eid: str, by_unit: Callable[[str, int, int], bool]) -> list[Candidate]:
        d = self.d
        text = d.text(eid)
        spans = sentences(text)
        out = []
        for k, (start, end) in enumerate(spans):
            sentence, inside_unit = text[start:end], by_unit(eid, start, end)
            for hit in patterns.embedded(sentence, d.lang, inside_unit):
                if hit.rule == "term-then-definition" and any(self.is_entry(a) for a in [eid, *d.ancestors(eid)]):
                    continue  # an item of an entry's own list ("user (training, supervision)"), not an item of the unit
                c = self.hit(eid, hit, start, end)
                if hit.kind != "parenthetical" and not hit.span:  # the sentences that continue its statement ("Als T gilt auch …")
                    stop = end
                    for a, b in spans[k + 1:]:
                        if not semantics.continues(text, a, b, c.term):
                            break
                        stop = b
                    c.parts = [Part(eid, *trimmed(text, start, stop))]
                if "anaphoric" in hit.flags:  # "Nur eine solche Stelle gilt … als T": the sentence before says which
                    c.flags.remove("anaphoric")
                    if before := self.sentence_before(eid, spans[k - 1] if k else None):
                        c.parts = [before, *c.parts]
                if hit.kind == "parenthetical" and hit.rule != "abbreviation" and not hit.negated and (whole := self.whole_item(eid, len(spans), hit.term)):
                    c.definiens, c.designates, c.reasons = [whole], "phrase", []
                items = d.children.get(eid) or d.following_items(eid)
                dashes = bool(items) and not d.children.get(eid) and bool(DASH_ITEM.match(d.text(items[0])))
                continued = hit.kind != "parenthetical" and bool(OPEN_END.search(sentence) or dashes and not semantics.ENDED.search(sentence))
                if k == len(spans) - 1 and (sentence.rstrip().endswith(":") or continued):
                    # a sentence that opens a list ("…:", or one its items continue: "Sachkundig ist, wer 1. … 2. …", "… ist eine
                    # Kapsel, die a) … b) …"): the list belongs to it (its children, or the items after it). A designation "(T)"
                    # in a sentence its items continue ("Die Verwendung … (Scoring) ist nur zulässig, wenn 1. …") names a
                    # phrase; the conditions after it are the requirement's, not part of its statement
                    for item in items:
                        self.attach(item, c)
                out.append(c)
            if k and (other := self.complement(eid, spans[k - 1], start, end)):  # "… . Im Übrigen sind sie T."
                out.append(other)
            found = {c.same for c in out}
            out += [c for c in self.statements(eid, start, end, inside_unit) if c.same not in found]
        return out

    def sentence_before(self, eid: str, previous: tuple[int, int] | None) -> Part | None:
        """The sentence before one of the element: in its own text, else the last one of the element it continues (its
        nearest preceding sibling, or its parent)."""
        d = self.d
        if previous:
            return Part(eid, *trimmed(d.text(eid), *previous))
        host = next(iter([*d.preceding_siblings(eid)[:1], d.parent.get(eid)]), None)
        spans = sentences(d.text(host)) if host else []
        return Part(host, *trimmed(d.text(host), *spans[-1])) if host and spans else None

    def complement(self, eid: str, classification: tuple[int, int], a: int, b: int) -> Candidate | None:
        """"Kammern sind helle Kammern, wenn …; im Übrigen sind sie Dunkelkammern": the clause [a, b) names the class of
        all that the classification before it does not sort into its class. Its statement is the classification with this
        clause (the condition is read with it), its defining expression the kind that is sorted (what "sie" stands for)
        and the words that say which of it are meant: "Kammern im Übrigen"."""
        d, text = self.d, self.d.text(eid)
        other = patterns.complement(text[a:b]) if d.lang != "en" else None
        found = patterns.classification(text[classification[0]:classification[1]]) if other else None
        if not other or not found:
            return None
        c = Candidate(clean_term(other[0]), "sentence", eid, "embedded", parts=[Part(eid, *trimmed(text, classification[0], b))],
                      rules=["classified-otherwise"], unit_id=getattr(self, "unit_of", {}).get(eid))
        c.definiens = [Part(eid, classification[0] + found.subject[0], classification[0] + found.subject[1]),
                       Part(eid, a + other[1][0], a + other[1][1])]
        return c

    def statements(self, eid: str, start: int, end: int, inside_unit: bool) -> list[Candidate]:
        """Definitions in the further statements of a sentence: a clause after a top-level semicolon ("„A“ ist …; „B“ ist
        …", "a long capsule is …") and the text an amending provision inserts ("… wird folgender Satz eingefügt: „X ist …“",
        "… angefügt: „Lichtgrenze“ die …")."""
        d, text = self.d, self.d.text(eid)
        spans = [(a, b, False) for a, b in clauses(text, start, end)[1:]]
        if m := patterns.INSERTED.search(text, start, end):
            spans.append((m.end(), end, True))
        out = []
        first = next(iter(clauses(text, start, end)), (start, end))
        if (m := patterns.COMMA_COMPLEMENT.search(text, *first)) and (other := self.complement(eid, (first[0], m.start()), m.end(), first[1])):
            out.append(other)  # "…, wenn …, im Übrigen sind sie T": the other branch after a comma
        for a, b, inserted in spans:
            statement = text[a:b]
            if not inserted and (other := self.complement(eid, first, a, b)):
                out.append(other)
                continue
            quoted = LEADING_QUOTED.match(statement)
            if inserted and quoted and not quoted.group("t").rstrip().endswith((".", "!", "?")):  # an inserted list item
                c = Candidate(clean_term(quoted.group("t")), "list_item", eid, "embedded", parts=[Part(eid, *trimmed(text, a, b))],
                              rules=["quoted-term"], unit_id=getattr(self, "unit_of", {}).get(eid))
                out.append(c)
                continue
            if inserted and quoted:  # an inserted sentence: read inside its quotation marks
                a, b = a + quoted.start("t"), a + quoted.end("t")
                statement = text[a:b]
            if re.match(r"(?:an?|the|eine?|der|die|das)\s", statement):  # "; a long capsule is …" reads as a sentence of its own
                statement = statement[:1].upper() + statement[1:]
            out += [self.hit(eid, hit, a, b) for hit in patterns.embedded(statement, d.lang, inside_unit)]
        return out

    def hit(self, eid: str, hit: patterns.Hit, start: int, end: int) -> Candidate:
        """The candidate of a pattern hit in text[start:end] of the element (spans are relative to start)."""
        a, b = (start + hit.span[0], start + hit.span[1]) if hit.span else (start, end)
        c = Candidate(clean_term(hit.term), hit.kind, eid, "embedded", parts=[Part(eid, *trimmed(self.d.text(eid), a, b))], rules=[hit.rule],
                      flags=list(hit.flags), designates=hit.designates, negated=hit.negated, reasons=list(hit.reasons),
                      aliases=[clean_term(t) for t in hit.aliases], unit_id=getattr(self, "unit_of", {}).get(eid))
        if hit.definiens is not None or hit.kind == "parenthetical":
            c.definiens = [Part(eid, start + x, start + y) for x, y in hit.definiens or ()]
        if hit.after is not None:
            c.after = start + hit.after
        return c

    def whole_item(self, eid: str, n_sentences: int, term: str) -> Part | None:
        """A designation "(T)" that closes a list item which is a noun phrase ("Verwehrung des Zugangs …, für Unbefugte
        (Zugangskontrolle),") designates the whole item: its text before the parenthesis, without a leading article."""
        d = self.d
        text = d.text(eid)
        if d.type(eid) not in LIST_TYPES or n_sentences != 1:
            return None
        m = re.search(r"\(\s*(?P<t>[^()]+?)\s*\)\s*[,;.]?\s*(?:und|oder|sowie|bzw\.|and|or)?\s*$", text)
        if not m or normalize_term(clean_term(m.group("t"))) != normalize_term(term):
            return None
        a, b = trimmed(text, 0, m.start())
        if (lead := re.match(r"(?:(?:der|die|das|ein|eine|the|an?)\s+)", text[a:b], re.I)):
            a += lead.end()
        if b <= a or not patterns.noun_phrase(text[a:b]):
            return None
        return Part(eid, a, b)


def mentions(sentence: str, c: Candidate) -> bool:
    """Whether the sentence names the candidate's term or an alias (any inflection of its last word)."""
    words = {stem(w) for w in re.findall(r"[\w-]+", sentence)}
    return any(stem(t.split()[-1]) in words for t in [c.term, *c.aliases] if t.split())


def deduplicate(found: list[Candidate], d: Document) -> list[Candidate]:
    """One candidate per term and anchor element (a dedicated reading wins over an embedded one). Candidates of the
    same term at different places are all kept: they may differ in scope or meaning."""
    best: dict[tuple[str, str], Candidate] = {}
    for c in found:
        key = (c.same, c.anchor)
        if not c.key or len(c.term) > 160:
            continue
        other: Candidate | None = c
        if key not in best or (best[key].location == "embedded" and c.location == "dedicated"):
            other, best[key] = best.get(key), c
        if other is not None and best[key].equation is None and other.equation is not None:  # keep the symbol's equation role
            best[key].equation, best[key].role, best[key].governs = other.equation, other.role, other.governs
    # a Klammerdefinition is introduced once: a later "X (Y)" with the same X and Y in the same division uses the term
    seen: set[tuple] = set()
    kept = []
    for c in best.values():
        if "abbreviation" in c.rules:  # introduced once, repeated wherever a list names the thing in full
            if ("abbreviation", c.term) in seen:
                continue
            seen.add(("abbreviation", c.term))
        if "klammer" in c.rules:
            before = " ".join(d.part_text(p) for p in c.parts).split("(" + c.term)[0].split()
            repeated = (c.key, before[-1].casefold() if before else "", d.top.get(c.anchor))
            if repeated in seen:
                continue
            seen.add(repeated)
        kept.append(c)
    dedicated = {(c.same, p.element_id) for c in kept if c.location == "dedicated" for p in c.parts}
    return [c for c in kept if not (c.location == "embedded" and c.kind != "parenthetical" and (c.same, c.anchor) in dedicated)]
