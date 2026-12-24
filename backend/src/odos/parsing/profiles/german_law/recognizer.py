"""Deterministic German legal structure parser.

Rebuilds Teil > Kapitel > Abschnitt > § > (n) > n. > a) from textual markers
and document order. Docling heading levels are not used. Nothing is merged,
dropped or invented: every Docling item becomes exactly one element, and
anything the rules cannot place is kept and flagged.
"""

from __future__ import annotations

import re
from typing import NamedTuple

from odos.parsing import continuation, sentences
from odos.parsing.builder import ROOT_ID, StructureBuilder, furniture_element
from odos.normalization.docling_reader import ItemLine, SourceItem
from odos.normalization.lang_de import CITATION_WORDS, MONTHS_UPPER, ORDINAL_STEMS, TITLE_WRAP_START
from odos.document_model import DocumentMetadata, DocumentModel, Element, ElementType as T
from odos.parsing.profiles.german_law import dguv
from odos.parsing.profiles.german_law.rules import ARTICLE_RULES, ORDINAL_KINDS, LegalStructureRules, number_key

CONTENT_LABELS = {"text", "list_item", "code"}
SLUG = {
    T.TEIL: "teil", T.KAPITEL: "kapitel", T.ABSCHNITT: "abschnitt",
    T.UNTERABSCHNITT: "unterabschnitt", T.PARAGRAPH: "par", T.ABSATZ: "abs",
    T.NUMMER: "nr", T.BUCHSTABE: "lit", T.DOPPELBUCHSTABE: "lit2", T.ANLAGE: "anlage", T.ANNEX_HEADING: "h",
}  # fmt: skip
ANNEX_HEADING_LEVEL = 1.5  # below an Anlage (1), above every § level: "1" = 1.5, "1.1" = 1.6, "1.1.1" = 1.7 ...


def _norm(s: str) -> str:
    return re.sub(r"\s+", " ", s).strip().lower()


# a footnote mark printed after a heading ("Inhaltsübersicht 2", "Inhaltsverzeichnis*)")
TRAILING_FOOTNOTE_MARK = re.compile(r"\s*(?:\d{1,2}|\*{1,3})\)?$")


def _is_toc_title(text: str, rules: LegalStructureRules) -> bool:
    """The item is only the contents title, possibly with a footnote mark after it."""
    t = _norm(text)
    return t in rules.toc_titles or TRAILING_FOOTNOTE_MARK.sub("", t) in rules.toc_titles


class _Builder(StructureBuilder):
    """The shared builder plus German list state: Nummer runs restarted by an interlaced sentence."""

    def __init__(self, rules: LegalStructureRules, page_sizes: dict[int, tuple[float, float]] | None = None):
        super().__init__(rules.levels)
        self.rules = rules
        self.page_sizes = page_sizes or {}
        self.block_spacing: float | None = None  # the document's gap between two Absätze (continuation.block_gap)
        self.list_open = False  # the previous body item was (part of) an enumerated list
        self._nr_run: dict[str, int] = {}  # parent_id → current Nummer run (1 = first, 2+ = restarted)
        # the annex's own table of contents while it is read: {"annex": element, "toc": element or None, "first": number
        # of its first numbered entry}
        self.annex_toc: dict | None = None
        self.annex_titles: dict[tuple[str, str], str] = {}  # (annex id, heading number) -> title in its contents list
        self.lines: dict[str, list[ItemLine]] = {}  # element id -> its PDF lines (SourceItem.lines), where proven
        self.lists_hang = False  # the document's multi-line list items continue at their text column (_lists_hang)

    def add(self, item: SourceItem | None, *args, **kwargs) -> Element:
        el = super().add(item, *args, **kwargs)
        if item is not None and item.lines:
            self.lines[el.id] = list(item.lines)
        return el

    def extend(self, el: Element, item: SourceItem) -> None:
        super().extend(el, item)
        if el.id in self.lines:  # an element whose first line is unknown keeps none: its lines would be misread
            self.lines[el.id].extend(item.lines)

    def level(self, el: Element) -> int | float:
        if el.type == T.ANNEX_HEADING:
            return ANNEX_HEADING_LEVEL + 0.1 * min((el.number or "").count("."), 4)
        return super().level(el)

    def in_annex(self) -> Element | None:
        return next((e for e in reversed(self.stack) if e.type == T.ANLAGE), None)

    def run_local(self, parent: Element, type_: T, number: str, *, new_run: bool = False) -> str:
        """Assign a run-prefixed local id for a restarted numbered list: run2-nr-1, run3-nr-2, etc."""
        slug = SLUG.get(type_, type_.value)
        key = (parent.id, f"run_{slug}")
        if new_run:
            run = self.counters.get(key, 1) + 1
            self.counters[key] = run
        else:
            run = self.counters.get(key, 1)
        return f"run{run}-{slug}-{number}"


class HeadingMatch(NamedTuple):
    type: T
    number: str
    title: str
    marker: str


# a provision of a model act printed in brackets, adopted optionally: "[§ 30] [Prüfungen]"
BRACKETED_PROVISION = re.compile(r"^\[((?:§|Art\.)\s*\d+[a-z]?)\](?:\s+\[([^\[\]]+)\])?\s*$")


def _unbracketed(text: str) -> str:
    """The heading of an optional model-act provision, "[§ 30] [Prüfungen]", without its brackets (for matching only)."""
    bm = BRACKETED_PROVISION.match(text.strip())
    return " ".join(g for g in bm.groups() if g) if bm is not None else text


def _match_heading(text: str, rules: LegalStructureRules) -> HeadingMatch | None:
    text = _unbracketed(text)
    om = rules.ordinal_heading.match(text)
    if om:
        number = str(ORDINAL_STEMS[om.group("ord").capitalize()])
        return HeadingMatch(ORDINAL_KINDS[om.group("kind").capitalize()], number, re.sub(r"\s+", " ", om.group("title")).strip(),
                            text[: om.start("title")].strip())  # fmt: skip
    for t, pat in rules.headings.items():
        m = pat.match(text)
        if m:
            title = re.sub(r"\s+", " ", m.group(2)).strip()
            return HeadingMatch(t, m.group(1) or "", title, text[: m.start(2)].strip() if title else text.strip())
    return None


# what follows the number of a provision cited at the start of a line: a citation word ("Abs.", "Satz"), a lowercase
# word ("geändert", "bleiben", "des") or a list of citations (",", ";"). A heading's title never starts so.
CITATION_CONTINUATION = re.compile(rf"(?:{CITATION_WORDS}|[a-zäöüß]|[,;])")


def _provision_citation(hm: HeadingMatch) -> bool:
    """A text line that starts like a § or article heading but goes on as a citation of that provision."""
    return hm.type in (T.PARAGRAPH, T.ARTICLE) and CITATION_CONTINUATION.match(hm.title or "") is not None


def _structural_line(text: str, rules: LegalStructureRules) -> bool:
    """True if the line is a heading / numbered line of its own, i.e. cannot be a heading title."""
    t = text.strip()
    return bool(
        _match_heading(t, rules) or rules.absatz.match(t) or rules.nummer_text.match(t)
        or rules.buchstabe_text.match(t) or rules.numeric_heading.match(t)
        or _norm(t) in rules.footnote_titles or _is_toc_title(t, rules)
    )  # fmt: skip


def _next_index(items: list[SourceItem], i: int) -> int:
    """Index of the next non-furniture item after i."""
    j = i + 1
    while j < len(items) and items[j].is_page_furniture:
        j += 1
    return j


def _title_continuation(items: list[SourceItem], i: int, rules: LegalStructureRules) -> int | None:
    """A heading without a title ("§ 3", "Erster Teil") followed by a plain section_header that carries the title."""
    j = _next_index(items, i)
    if j < len(items) and items[j].label == "section_header" and items[j].orig.strip() and not _structural_line(items[j].orig, rules):  # fmt: skip
        return j
    return None


def _content_follows(items: list[SourceItem], i: int, rules: LegalStructureRules) -> bool:
    """The heading at `i` (title possibly on the next header line) is followed by real content, not by another
    table-of-contents-like entry."""
    j = _next_index(items, i)
    t = _title_continuation(items, i, rules)
    if t is not None and rules.paragraph_heading_strict.match(items[i].orig.strip()) is None:
        j = _next_index(items, t)  # skip the title line
    if j >= len(items):
        return False
    nxt = items[j]
    first = nxt.orig.strip()
    return (nxt.label in {"text", "code", "list_item"} and not rules.provision_start.match(first)
            and _match_heading(first, rules) is None)  # fmt: skip


def _body_heading(items: list[SourceItem], i: int, rules: LegalStructureRules) -> bool:
    """A single "§ n [Title]" section header followed by real content: a provision of the body."""
    it, text = items[i], items[i].orig.strip()
    return (it.label == "section_header" and not it.is_page_furniture and rules.paragraph_heading_any.match(text) is not None
            and len(rules.provision_marker.findall(text)) == 1 and _content_follows(items, i, rules))  # fmt: skip


MIN_UNTITLED_CONTENTS_ENTRIES = 3


def _untitled_toc_start(items: list[SourceItem], rules: LegalStructureRules) -> int | None:
    """The start of a contents list printed without a title: the first run of at least three "§ n Title" lines (division
    lines between them allowed) that each repeat, number and title, a provision heading of the body further on. The
    division lines directly above the run belong to it."""
    def key(hm: HeadingMatch | None, i: int) -> tuple[str, str] | None:
        if hm is None or hm.type != T.PARAGRAPH:
            return None
        title = hm.title
        if not title and (t := _title_continuation(items, i, rules)) is not None:
            title = items[t].orig
        return (hm.number, _norm(title)) if title.strip() else None

    body: dict[tuple[str, str], int] = {}  # (number, title) -> last index of a body heading
    for i, it in enumerate(items):
        if _body_heading(items, i, rules) and (k := key(_match_heading(it.orig.strip(), rules), i)) is not None:
            body[k] = i
    run: list[int] = []
    for i, it in enumerate(items):
        if it.is_page_furniture or it.table is not None:
            continue
        text = it.orig.strip()
        hm = _match_heading(text, rules) if len(rules.provision_marker.findall(text)) <= 1 else None
        if hm is not None and hm.type != T.PARAGRAPH:
            continue  # a division line between the entries
        k = key(hm, i) if hm is not None and hm.title else None
        if k is not None and body.get(k, -1) > i:
            run.append(i)
            if len(run) >= MIN_UNTITLED_CONTENTS_ENTRIES:
                start = run[0]
                while start > 0 and (items[start - 1].is_page_furniture or (
                        (above := _match_heading(items[start - 1].orig.strip(), rules)) is not None and above.type != T.PARAGRAPH)):
                    start -= 1
                while items[start].is_page_furniture:
                    start += 1
                return start
            continue
        run = []
    return None


def _find_toc_range(items: list[SourceItem], rules: LegalStructureRules) -> tuple[int | None, int | None, bool]:
    """Returns (toc_start, body_start, titled): item indices, None where not found; titled: the contents list starts
    with its title ("Inhaltsverzeichnis"), else with its first entry (`_untitled_toc_start`).

    The body starts at the first single "§ n [Title]" section header (title possibly on the next
    header line) that is followed by real content, not by another table-of-contents-like entry."""
    toc_start = next(
        (i for i, it in enumerate(items)  # an item that is only "Inhaltsverzeichnis", whether labelled header or text
         if it.label in ("section_header", "text") and not it.is_page_furniture
         and (_is_toc_title(it.text, rules)  # or the title and its first entry, "Inhaltsübersicht: Teil 1"
              or it.label == "section_header" and _norm(it.text).split(":")[0] in rules.toc_titles and ":" in it.text)),
        None,
    )  # fmt: skip
    titled = toc_start is not None
    if toc_start is None:
        toc_start = _untitled_toc_start(items, rules)
    if toc_start is None:
        return None, None, False

    body_start = None
    for i in range(toc_start + 1, len(items)):
        if _body_heading(items, i, rules):
            body_start = i
            break
    if body_start is None:
        return toc_start, None, titled
    # Teil/Kapitel/Abschnitt headings (and their title lines) directly above the first § belong to the body
    j = body_start
    k = body_start - 1
    kinds: set[T] = set()  # the division levels taken into the body so far
    while k > toc_start:
        it = items[k]
        if it.is_page_furniture:
            k -= 1
            continue
        text = it.orig.strip()
        hm = _match_heading(text, rules) if it.label == "section_header" else None
        if hm is not None and hm.type not in (T.PARAGRAPH,) and hm.type not in kinds:
            # a second heading of a level already taken ("Teil 7" right above "Teil 1") has nothing of its own between:
            # it is the last line of the contents list
            kinds.add(hm.type)
            j = k
            k -= 1
            continue
        if hm is not None and hm.type in kinds:
            break
        if it.label == "section_header" and not _structural_line(text, rules):
            p = k - 1  # a title line: keep it only if the heading above it has no title
            while p > toc_start and items[p].is_page_furniture:
                p -= 1
            above = _match_heading(items[p].orig.strip(), rules) if items[p].label == "section_header" else None
            if above is not None and not above.title:
                j = k
                k -= 1
                continue
        break
    return toc_start, j, titled


# A § heading that Docling did not label as a section header: the bare marker ("§ 3", its title on the next header
# line), a repealed provision ("§ 30 (aufgehoben)") or the heading on one line ("§ 13 Ladenstraßen, Flure").
# The patterns are the rules' (`bare_provision`, `repealed_provision`, `titled_provision`), for § or article provisions.
MISLABELLED_HEADING_LABELS = frozenset({"text", "list_item", "caption", "formula", "page_header", "page_footer"})
PROMOTED_FLAG = "paragraph_heading_labelled_{label}_by_docling_confirmed"


def _follows(number: str, last: str | None, max_step: int = 1) -> bool:
    """`number` continues the § sequence after `last`: the next number(s) or a lettered insertion ("3a" after "3")."""
    if last is None:
        return False
    new, old = number_key(number), number_key(last)
    return (0 < new[0] - old[0] <= max_step and new[1] == "") or (new[0] == old[0] and new[1] > old[1])


def _is_title_line(item: SourceItem, rules: LegalStructureRules, labels: tuple[str, ...] = ("section_header",)) -> bool:
    """A heading title on its own line: no structural line, starts with a capital (or "(") and is not a sentence. A
    section header up to 200 characters; a text line (`labels` includes "text") only up to 120."""
    t = item.orig.strip()
    limit = 200 if item.label == "section_header" else 120
    return (item.label in labels and not item.is_page_furniture and 0 < len(t) <= limit
            and re.match(r"[A-ZÄÖÜ(„\"]", t) is not None and not t.endswith((".", ":", ";", ","))
            and not _structural_line(t, rules))  # fmt: skip


def _title_wrap(items: list[SourceItem], j: int) -> bool:
    """Item j is the wrapped end of the heading title above it: a short section header that starts with a lowercase
    joining word and ends no sentence ("§ 32 Feuerungsanlagen, sonstige Anlagen zur Wärmeerzeugung" above "und Energiebereitstellung")."""
    if j >= len(items) or items[j].label != "section_header" or items[j].is_page_furniture:
        return False
    t = items[j].orig.strip()
    return (len(t) <= 80 and TITLE_WRAP_START.match(t) is not None and not t.endswith((".", ":", ";", ","))
            and "§" not in t)  # fmt: skip


def _next_body(items: list[SourceItem], i: int) -> int:
    j = i + 1
    while j < len(items) and items[j].is_page_furniture:
        j += 1
    return j


def _promote_mislabelled_paragraph_headings(items: list[SourceItem], rules: LegalStructureRules) -> tuple[list[SourceItem], dict[str, str]]:
    """Relabel as section headers the § headings Docling labelled as text, list item, caption, formula, page header or
    page footer, and the title line of a bare "§ n" that Docling labelled as text. Two signals are needed, never the
    pattern alone:

    * a bare "§ n" whose title is the next line (a header; or a short capitalised text line that ends no sentence, with
      provision text after it), and whose number continues the last § heading (by at most three, as repealed provisions
      may be left out) or is "1" followed by its title and content (the start of the body);
    * "§ n (aufgehoben)" or a one-line "§ n Title" that continues the last § heading exactly; the one-line heading also
      needs content after it that is not another "§" line (so the lines of a contents list never qualify) and must not
      repeat on other pages (a running header or footer). When that content opens with "(1) ", the provision's first
      Absatz, the heading may skip up to two numbers (left-out provisions) and its title may run over 160 characters;
    * a bare "§ n" that continues exactly, directly followed by provision text (its title is merged into that text).

    Returns the items and {ref: Docling's label} of the promoted ones (their elements keep Docling's label)."""
    out = list(items)
    promoted: dict[str, str] = {}
    last: str | None = None

    def promote(k: int, flag: str) -> None:
        it = items[k]
        flags = [f for f in it.hygiene_flags if f not in ("running_header", "running_footer", "furniture_labelled_as_body_by_docling")]
        out[k] = it.model_copy(update={"label": "section_header", "layer": "body", "hygiene_flags": [*flags, flag]})
        promoted[it.ref] = it.label

    def content_at(k: int) -> bool:
        return k < len(items) and items[k].label in CONTENT_LABELS and not rules.provision_start.match(items[k].orig.lstrip())

    def opens_absatz(k: int) -> bool:  # provision text that starts with its first Absatz: "(1) …"
        return content_at(k) and re.match(r"\(1\)\s", items[k].orig.lstrip()) is not None

    for i, it in enumerate(items):
        text = _unbracketed(it.orig.strip())
        header = it.label == "section_header" and not it.is_page_furniture
        if header and not ((m := rules.headings[T.PARAGRAPH].match(text)) and len(rules.provision_marker.findall(text)) == 1):
            continue
        if not header and (it.label not in MISLABELLED_HEADING_LABELS or it.table is not None or not rules.provision_start.match(text)):
            continue
        j = _next_body(items, i)
        nxt = items[j] if j < len(items) else None
        bare = rules.bare_provision.match(text)
        # the title of a bare marker, labelled as text by Docling: needs provision text after it
        text_title = (bare is not None and nxt is not None and nxt.label == "text"
                      and _is_title_line(nxt, rules, ("text",)) and content_at(_next_body(items, j)))  # fmt: skip
        if header:
            assert m is not None  # a header gets here only with its "§ n" match
            if text_title and _follows(m.group(1), last, max_step=3) or text_title and m.group(1) == "1":
                promote(j, "heading_title_labelled_text_by_docling_confirmed")
            last = m.group(1)
            continue
        number = None
        # a page header or footer that repeats on other pages is furniture, whatever it says
        running = bool({"running_header", "running_footer"} & set(it.hygiene_flags))
        if bare and nxt is not None and (_is_title_line(nxt, rules) or text_title):
            if _follows(bare.group(1), last, max_step=3) or (bare.group(1) == "1" and content_at(_next_body(items, j))):
                number = bare.group(1)
        elif (m := rules.repealed_provision.match(text)) and _follows(m.group(1), last):
            number = m.group(1)
        elif (m := rules.titled_provision.match(text)) and not running \
                and _follows(m.group(1), last, max_step=3 if opens_absatz(j) else 1) \
                and len(text) <= (250 if opens_absatz(j) else 160) and not text.endswith((".", ":", ";", ",")) \
                and (content_at(j) or _title_wrap(items, j) and content_at(_next_body(items, j))):  # fmt: skip
            number = m.group(1)
        elif bare and it.label != "page_header" and _follows(bare.group(1), last) and content_at(j) \
                and re.match(r"[A-ZÄÖÜ(]", items[j].orig.strip()) is not None:  # fmt: skip
            number = bare.group(1)  # its title is merged into the provision text below: kept there, not invented
        if number is None:
            continue
        promote(i, PROMOTED_FLAG.format(label=it.label))
        if bare and text_title:
            promote(j, "heading_title_labelled_text_by_docling_confirmed")
        last = number
    return out, promoted


DIVISION_TYPES = frozenset({T.TEIL, T.KAPITEL, T.ABSCHNITT, T.UNTERABSCHNITT})
DIVISION_PROMOTED_FLAG = "division_heading_labelled_text_by_docling_confirmed"


ANNEX_PROMOTED_FLAG = "annex_heading_labelled_text_by_docling_confirmed"
# the line naming the provision an annex belongs to: "(zu § 50 Absatz 1)", "zu Artikel 3"
ANNEX_REFERENCE = re.compile(r"^\(?\s*zu[mr]?\s+(?:§|Art(?:ikel|\.)?\s)")


def _promote_annex_headings_in_text(items: list[SourceItem], rules: LegalStructureRules,
                                    promoted: dict[str, str]) -> list[SourceItem]:  # fmt: skip
    """Relabel as section headers the annex headings Docling labelled as text ("Anhang 1" above "(zu § 50 Absatz 1)",
    or "Anlage (zu § 20)" on one line). Confirmed by the reference to the provision the annex belongs to; a line of a
    contents list ("Anlage 1 (zu § 39)" followed by "Anlage 2 (zu § 45)") is followed by another heading and stays text."""
    out = list(items)
    for i, it in enumerate(out):
        t = it.orig.strip()
        hm = _match_heading(t, rules) if it.label == "text" and not it.is_page_furniture else None
        if hm is None or hm.type != T.ANLAGE or len(t) > 120 or t.endswith((".", ";", ":", ",")):
            continue
        j = _next_body(out, i)
        ref_inline = ANNEX_REFERENCE.match(hm.title or "") is not None
        ref_next = not hm.title and j < len(out) and ANNEX_REFERENCE.match(out[j].orig.strip()) is not None
        if not (ref_inline or ref_next):
            continue
        k = _next_body(out, j) if ref_next else j
        if k < len(out) and _match_heading(out[k].orig.strip(), rules) is not None:
            continue  # a contents line: another heading follows, not the annex's text
        for c in (i, j) if ref_next else (i,):  # the reference line under a bare heading is its title line
            promoted[out[c].ref] = out[c].label
            out[c] = out[c].model_copy(update={"label": "section_header", "hygiene_flags": [*out[c].hygiene_flags, ANNEX_PROMOTED_FLAG]})
    return out


def _promote_division_headings_in_text(items: list[SourceItem], rules: LegalStructureRules,
                                       promoted: dict[str, str]) -> list[SourceItem]:  # fmt: skip
    """Relabel as section headers the division headings Docling labelled as text ("Teil 2 Allgemeine Bauvorschriften",
    or "Abschnitt 1" above its title line). Confirmed only by what follows: further division headings (and their
    titles), then a § heading, then provision text. A line of a contents list is followed by further contents lines,
    never by provision text, and stays text."""
    out = list(items)

    def division(k: int) -> HeadingMatch | None:
        t = out[k].orig.strip()
        hm = _match_heading(t, rules)
        ok = (out[k].label in ("text", "section_header") and not out[k].is_page_furniture and hm is not None
              and hm.type in DIVISION_TYPES and len(t) <= 120 and not t.endswith((".", ";", ":", ",")))  # fmt: skip
        return hm if ok else None

    def title(k: int) -> bool:
        return k < len(out) and _is_title_line(out[k], rules, ("text", "section_header"))

    for i in range(len(out)):
        if out[i].label != "text" or division(i) is None:
            continue
        chain, k = [], i
        while k < len(out) and (hm := division(k)) is not None:
            chain.append(k)
            k = _next_body(out, k)
            if not hm.title and title(k):
                chain.append(k)  # the title line of a bare "Abschnitt 1"
                k = _next_body(out, k)
        if k >= len(out) or out[k].label != "section_header" or not rules.paragraph_heading_any.match(out[k].orig.strip()):
            continue
        m = _next_body(out, k)
        if rules.bare_provision.match(out[k].orig.strip()) and title(m):
            m = _next_body(out, m)
        if not (m < len(out) and out[m].label in CONTENT_LABELS and not rules.provision_start.match(out[m].orig.lstrip())
                and _match_heading(out[m].orig.strip(), rules) is None):  # fmt: skip
            continue
        for c in chain:
            if out[c].label == "text":
                promoted[out[c].ref] = out[c].label
                out[c] = out[c].model_copy(update={"label": "section_header",
                                                   "hygiene_flags": [*out[c].hygiene_flags, DIVISION_PROMOTED_FLAG]})  # fmt: skip
    return out


def parse_items(info, items: list[SourceItem], rules: LegalStructureRules,
                page_sizes: dict[int, tuple[float, float]] | None = None) -> DocumentModel:
    rules = provision_rules(items, rules)
    b = _Builder(rules, page_sizes)
    root = b.root
    meta = DocumentMetadata()
    items, promoted = _promote_mislabelled_paragraph_headings(items, rules)
    items = _promote_division_headings_in_text(items, rules, promoted)
    items = _promote_annex_headings_in_text(items, rules, promoted)
    b.block_spacing = continuation.block_gap(items, lambda t: rules.absatz.match(t) is not None)
    b.lists_hang = _lists_hang(items)

    dguv_document = dguv.is_dguv(items)
    toc_start, body_start, toc_titled = _find_toc_range(items, rules)
    if toc_start is None:
        b.warn("NO_TOC_FOUND", "No table-of-contents heading found; whole document parsed as body.", severity="info")  # fmt: skip
        body_start = dguv.cover_end(items) if dguv_document else 0
    elif body_start is None:
        b.warn("BODY_START_NOT_FOUND", "Table of contents found but no body start (first '§ n Title' heading); remaining items are kept as TOC entries.")  # fmt: skip
        body_start = len(items)

    imprint_start = dguv.publisher_start(items, body_start) if dguv_document else None

    toc: Element | None = None
    footnote_head: Element | None = None
    expect_vollzitat = False
    first_headers: list[str] = []
    front_items: list[SourceItem] = []
    consumed: set[int] = set()  # items merged into the previous heading as its title

    for i, item in enumerate(items):
        if i in consumed:
            continue
        # -- page furniture: kept outside the tree --------------------------------
        if item.is_page_furniture:  # Docling's furniture and running headers/footers/page numbers it labelled as text
            ptype = T.PAGE_HEADER if item.label == "page_header" or "running_header" in item.hygiene_flags else T.PAGE_FOOTER  # fmt: skip
            page = item.pages[0] if item.pages else 0
            eid = f"furniture/p{page}-{'header' if ptype == T.PAGE_HEADER else 'footer'}"
            n = sum(1 for f in b.furniture if f.id == eid or f.id.startswith(f"{eid}~"))
            fel = furniture_element(item, eid if n == 0 else f"{eid}~{n + 1}", ptype)
            if not item.is_furniture:
                fel.hygiene_flags.append("moved_out_of_structure_as_page_furniture")
            b.furniture.append(fel)
            continue

        # A confirmed DGUV contact page is kept, with source geometry, outside the last §.
        if imprint_start is not None and i >= imprint_start:
            type_ = T.PICTURE if item.label == "picture" else T.TEXT
            el = b.add(item, type_, root, "conclusions", local=b.seq_local(root, "publisher"))
            el.hygiene_flags.append("dguv_publisher_contact_block")
            continue

        in_front = (toc_start is not None and i < toc_start) or (dguv_document and i < body_start and toc_start is None)
        in_toc = toc_start is not None and toc_start <= i < body_start

        # -- front matter ----------------------------------------------------
        if in_front:
            fm = b.add(item, T.FRONT_MATTER, root, "front", local=b.seq_local(root, "front"))
            front_items.append(item)
            if item.label == "section_header" and len(first_headers) < 2 and _norm(item.text) not in rules.footnote_titles:  # fmt: skip
                first_headers.append(item.text)
            _front_metadata(meta, item, expect_vollzitat)
            expect_vollzitat = item.orig.strip().lower().startswith("vollzitat")
            if _norm(item.text) in rules.footnote_titles:
                fm.type = T.FOOTNOTE_HEADING
            continue

        # -- table of contents (kept apart from the body) --------------------------
        if in_toc:
            if i == toc_start and toc_titled:
                toc = b.add(item, T.TOC, root, "toc", local="toc", title=item.text)
            else:
                if toc is None:  # printed without a title: the entries repeat the provision headings of the body
                    toc = b.add(None, T.TOC, root, "toc", local="toc")
                    toc.hygiene_flags.append("contents_list_without_title_confirmed_by_body_headings")
                assert toc is not None
                t = T.TABLE if item.table else T.TOC_ENTRY
                b.add(item, t, toc, "toc", local=b.seq_local(toc, "entry"))
            continue

        # -- body -----------------------------------------------------------------
        text = item.orig.strip()
        container = b.stack[-1] if b.stack else root

        # -- an annex's own table of contents (navigation, kept apart from the annex text) ---------------------------
        if b.annex_toc is None and item.label == "section_header" and _is_toc_title(item.text, rules) \
                and (annex := b.in_annex()) is not None and b.stack[-1] is annex and not annex.children_ids:  # fmt: skip
            b.annex_toc = {"annex": annex, "toc": None, "first": None}
        if b.annex_toc is not None and _annex_toc_item(b, item, text):
            continue

        if item.label == "footnote":  # Docling's page-footnote label
            anchor = _footnote_anchor(b)
            b.add(item, T.FOOTNOTE, anchor, "body", local=b.seq_local(anchor, "fn"),
                  reasons=["page_footnote_anchor_unknown"])  # fmt: skip
            continue

        if item.label == "section_header":
            if _norm(item.text) in rules.footnote_titles:
                anchor = _footnote_anchor(b)
                footnote_head = b.add(item, T.FOOTNOTE_HEADING, anchor, "body",
                                      local=b.seq_local(anchor, "fn"), title=item.text)  # fmt: skip
                continue
            footnote_head = None
            hm = _match_heading(text, rules)
            reasons: list[str] = []
            if hm is None and (found := _annex_heading_candidate(b, item, text)) is not None:
                _open_annex_heading(b, item, *found)
                continue
            if hm is None:
                hm = _numeric_paragraph(b, text)
                if hm is not None:
                    reasons = ["paragraph_symbol_missing_in_source"]
                    b.warn("PARAGRAPH_MARKER_MISSING", f"'{hm.marker} {hm.title[:40]}' continues the § sequence but the source has no '§' sign; kept verbatim as § {hm.number}, not corrected.", item=item)  # fmt: skip
            if hm is not None:
                absorbed = None
                if not hm.title and (j := _title_continuation(items, i, rules)) is not None:
                    absorbed = items[j]
                    consumed.add(j)
                elif hm.title and hm.type == T.PARAGRAPH and _title_wrap(items, w := _next_body(items, i)):
                    absorbed = items[w]  # the wrapped end of the title
                    consumed.add(w)
                _open_heading(b, item, hm, absorbed, reasons)
                b.list_open = False
                continue
            if _numbered_line(b, item, text):
                continue
            if continuation.starts_lowercase(text):  # no heading starts in lowercase: running text Docling took for one
                flags = [*item.hygiene_flags, "running_text_labelled_as_heading_by_docling"]
                _add_text(b, item.model_copy(update={"label": "text", "hygiene_flags": flags}), T.TEXT, [], b.list_open)
                continue
            if _list_intro_in_absatz(b, items, i, text):  # "Auf die Wandhöhe werden nicht angerechnet" above "1. …"
                flags = [*item.hygiene_flags, "list_intro_labelled_as_heading_by_docling"]
                _add_text(b, item.model_copy(update={"label": "text", "hygiene_flags": flags}), T.TEXT, [], b.list_open)
                continue
            b.warn("UNRECOGNIZED_HEADING", f"Section header matches no structural rule: {text[:70]!r}", item=item)  # fmt: skip
            b.add(item, T.UNRECOGNIZED, container, "body", local=b.seq_local(container, "unrec"),  # fmt: skip
                  reasons=["unrecognized_section_header"])
            continue

        if item.table is not None or item.label == "table":
            b.add(item, T.TABLE, container, "body", local=b.seq_local(container, "table"))
            continue

        # footnote body: content directly after a "Fußnote" heading
        if footnote_head is not None and item.label in CONTENT_LABELS and not rules.absatz.match(text):  # fmt: skip
            b.add(item, T.FOOTNOTE, footnote_head, "body", local=b.seq_local(footnote_head, "text"))  # fmt: skip
            continue
        footnote_head = None

        if item.label == "text":
            if _numbered_line(b, item, text):
                continue
            if (found := _annex_heading_candidate(b, item, text)) is not None:
                _open_annex_heading(b, item, *found)
                continue
            hm = _match_heading(text, rules)
            reasons = []
            if hm is not None and _provision_citation(hm):  # "§ 35 Abs. 1 Nr. 8 BauGB …", "§ 32 geändert durch …"
                item = item.model_copy(update={"hygiene_flags": [*item.hygiene_flags, "provision_citation_at_line_start"]})
            elif hm is not None:
                reasons.append("heading_pattern_in_text_label_not_promoted")
                b.warn("HEADING_PATTERN_IN_TEXT", f"Text item starts like a {hm.type.value} heading but Docling did not label it a header; kept as text: {text[:70]!r}", item=item, severity="info")  # fmt: skip
            _add_text(b, item, T.TEXT, reasons, b.list_open)
            continue

        if item.label == "list_item":
            marker = item.marker or ""
            if m := rules.absatz.match(text):  # Docling often labels "(1) ..." as a list item
                _open_absatz(b, item, m, text, [] if marker else ["absatz_marker_in_text_of_list_item"])
                b.list_open = False
                continue
            if (found := _annex_heading_candidate(b, item, text)) is not None:
                _open_annex_heading(b, item, *found)
                continue
            if item.enumerated and (m := rules.nummer_marker.match(marker)):
                _open_numbered(b, item, T.NUMMER, m.group(1), marker, item.text, [])
            elif item.enumerated and (m := rules.buchstabe_marker.match(marker)):
                _open_numbered(b, item, T.BUCHSTABE, m.group(1), marker, item.text, [])
            elif item.enumerated and (m := rules.doppelbuchstabe_marker.match(marker)):
                _open_numbered(b, item, T.DOPPELBUCHSTABE, m.group(1), marker, item.text, [])
            elif (m := rules.nummer_text.match(text)) and any(e.type in (T.PARAGRAPH, T.ANLAGE) for e in b.stack):
                _open_numbered(b, item, T.NUMMER, m.group(1), text[: m.start(2)].strip(), m.group(2), ["numbered_item_marker_only_in_text_of_list_item"])  # fmt: skip
            elif _numbered_line(b, item, text):  # "aa) …" in the text of a list item that Docling did not enumerate
                continue
            elif b.list_open and (unit := _unit_of_satz_after_list(b, item)) is not None:
                # "2 Satz 1 gilt nicht …" below the last item of a list: the next sentence of the unit, not one more item
                b.pop_to_below(rules.levels[T.NUMMER])  # the list is closed; the unit is the innermost open container
                el = b.add(item, T.TEXT, unit, "body", local=b.seq_local(unit, "txt"))
                el.hygiene_flags += ["text_after_list_satz_n_confirmed", SATZ_AS_LIST_ITEM_FLAG]
                b.list_open = False
                continue
            else:
                # no numbering marker: placed like text, and flagged only where nothing confirms that place
                satz_n = re.match(r"[2-9]\d?\s", item.orig.lstrip()) is not None and b.list_open
                n = len(b.elements)
                confirmed_li = _add_text(b, item, T.UNMARKED_LIST_ITEM, [], b.list_open)
                if confirmed_li is None or len(b.elements) == n:  # it continued the open text across a break
                    continue
                el = b.elements[-1]
                bullet = _bullet_list_confirmed(b, el)
                el.hygiene_flags.extend((["unmarked_list_item_satz_n_confirmed"] if satz_n else []) + bullet)
                # a leading "2 " alone is weak evidence (only `_unit_of_satz_after_list` confirms a Satz): the missing
                # marker is still reported, as before, but the item is not flagged for review
                placed = bullet or [f for f in confirmed_li if f != "text_after_list_satz_n_confirmed"]
                if not placed:
                    b.warn("LIST_ITEM_WITHOUT_RECOGNIZED_MARKER", f"List item with marker {marker!r} kept unnumbered: {text[:60]!r}", item=item)  # fmt: skip
                    if not satz_n and "text_after_list_satz_n_confirmed" not in confirmed_li:
                        el.uncertainty_reasons.append("list_item_without_recognized_marker")
                el.uncertain = bool(el.uncertainty_reasons)
                continue
            b.list_open = True
            continue

        # code or any other label in the body
        b.warn("UNRECOGNIZED_ITEM", f"Item with Docling label {item.label!r} kept as unrecognized: {text[:60]!r}", item=item)  # fmt: skip
        b.add(item, T.UNRECOGNIZED, container, "body", local=b.seq_local(container, "unrec"), reasons=[f"unhandled_label_{item.label}"])  # fmt: skip

    for el in b.elements:  # a promoted heading keeps the label Docling gave it (provenance stays truthful)
        if el.source_refs and el.source_refs[0] in promoted:
            el.docling_label = promoted[el.source_refs[0]]
        if el.type == T.PARAGRAPH and rules.provision_slug == "art":
            el.type = T.ARTICLE  # an article provision: the unit the parse read as the provision level
    _sanity_checks(b)
    meta = _finish_meta(meta, first_headers, front_items)
    if dguv_document:
        meta = dguv.finish_metadata(meta, front_items)
    model = DocumentModel(
        source=info, metadata=meta, root_id=ROOT_ID,
        elements=b.elements, furniture=b.furniture, warnings=b.warnings,
    )  # fmt: skip
    return model  # page furniture is detached by the engine (stage finalize_structure)


# -- the provision sign of the document ---------------------------------------------------------------------------------
# an EU act names its provisions "Artikel" too; its own profile reads it (title, opening formula, recitals)
EU_ACT = re.compile(r"^(?:(?:DURCHFÜHRUNGS|DELEGIERTE )?(?:VERORDNUNG|RICHTLINIE|BESCHLUSS)\s*\((?:EU|EG|EWG|EU, Euratom)\)|"
                    r"RICHTLINIE\s+\d{4}/\d+/(?:EU|EG|EWG)\b|DAS EUROPÄISCHE PARLAMENT|DER RAT DER EUROPÄISCHEN UNION|"
                    r"DIE EUROPÄISCHE KOMMISSION|in Erwägung (?:nachstehender|folgender) Gründe)")


def provision_rules(items: list[SourceItem], rules: LegalStructureRules) -> LegalStructureRules:
    """The rules for the document's provision sign: articles ("Art. 6 Abstandsflächen", "Artikel 1" above its title)
    when no section header is a § heading (and no two text lines are bare "§ n" headings), at least two are article
    headings, and the document is not an EU act; otherwise `rules` (§). An act
    whose articles hold § provisions (an amending act, "Artikel 1" above "§ 1") stays a § act."""
    if rules.provision_slug != "par":
        return rules
    heads = [it.orig.strip() for it in items if it.label == "section_header" and not it.is_page_furniture]
    if any(rules.paragraph_heading_any.match(t) for t in heads):  # "§ 5 Abstandsflächen" or a bare "§ 5"
        return rules
    if sum(bool(rules.bare_provision.match(it.orig.strip())) for it in items if not it.is_page_furniture) >= 2:
        return rules  # § headings that Docling labelled as text
    if sum(bool(ARTICLE_RULES.paragraph_heading_any.match(t)) for t in heads) < 2:  # "Art. 6 Title" or a bare "Artikel 1"
        return rules
    if any(EU_ACT.match(it.orig.strip()) for it in items if not it.is_page_furniture):
        return rules
    return ARTICLE_RULES


# -- extraction-hygiene fields (derived; never change original_text) -------------------
# -- rule application ---------------------------------------------------------------
def _footnote_anchor(b: _Builder) -> Element:
    return next((e for e in reversed(b.stack) if b.level(e) <= b.rules.levels[T.PARAGRAPH]), b.index[ROOT_ID])


def _numeric_paragraph(b: _Builder, text: str) -> HeadingMatch | None:
    """"23 Zertifizierung": a header that continues the § sequence exactly but has lost its "§" sign."""
    m = b.rules.numeric_heading.match(text)
    prev = next((e for e in reversed(b.elements) if e.type == T.PARAGRAPH), None)
    if not m or prev is None:
        return None
    new, old = number_key(m.group(1)), number_key(prev.number)
    nxt = new[0] == old[0] + 1 and new[1] == "" or (new[0] == old[0] and new[1] > old[1])
    if not nxt:
        return None
    title = re.sub(r"\s+", " ", m.group(2)).strip()
    return HeadingMatch(T.PARAGRAPH, m.group(1), title, m.group(1))


def _numbered_line(b: _Builder, item: SourceItem, text: str) -> bool:
    """Absatz / Nummer / Buchstabe recognised from the text, whatever Docling labelled the line."""
    rules = b.rules
    how = f"labelled_{item.label}_by_docling"
    mislabel = item.label != "text"
    if m := rules.absatz.match(text):
        _open_absatz(b, item, m, text, [],
                     confirmed_flags=[f"absatz_{how}_confirmed"] if mislabel else [])
        b.list_open = False
        return True
    if (m := rules.nummer_text.match(text)) and any(e.type in (T.PARAGRAPH, T.ANLAGE) for e in b.stack):
        _open_numbered(b, item, T.NUMMER, m.group(1), text[: m.start(2)].strip(), m.group(2), [],
                       confirmed_flags=[f"numbered_item_{how}_confirmed"] if mislabel else [])
        b.list_open = True
        return True
    # a lettered item continues an open lettered list exactly ("b)" after "a)", "aa)" in "a)", "bb)" after "aa)"), or
    # it is the "a)" that the segmentation cut out of a merged source item as the first of a run of list items
    lit, dbl = (next((e for e in reversed(b.stack) if e.type == t), None) for t in (T.BUCHSTABE, T.DOPPELBUCHSTABE))
    if (m := rules.buchstabe_text.match(text)) and (any(e.type == T.NUMMER for e in b.stack) or b.in_annex() is not None
                                                   or (lit is not None and _next_letter(lit.number, m.group(1)))
                                                   or (m.group(1) == "a" and "segment_kind_point" in item.hygiene_flags)):
        _open_numbered(b, item, T.BUCHSTABE, m.group(1), text[: m.start(2)].strip(), m.group(2), [],
                       confirmed_flags=[f"lettered_item_{how}_confirmed"] if mislabel else [])
        b.list_open = True
        return True
    if (m := rules.doppelbuchstabe_text.match(text)) and lit is not None and \
            (m.group(1) == "aa" if dbl is None else _next_letter((dbl.number or "")[:1], m.group("l"))):
        _open_numbered(b, item, T.DOPPELBUCHSTABE, m.group(1), text[: m.start("content")].strip(), m.group("content"), [],
                       confirmed_flags=[f"lettered_item_{how}_confirmed"] if mislabel else [])
        b.list_open = True
        return True
    return False


def _next_letter(previous: str | None, letter: str) -> bool:
    return bool(previous) and len(previous) == 1 and ord(letter) == ord(previous) + 1  # type: ignore[arg-type]


def _open_heading(b: _Builder, item, hm: HeadingMatch, absorbed: SourceItem | None, reasons: list[str]) -> None:
    htype, number, marker = hm.type, hm.number, hm.marker
    title = hm.title
    reasons = list(reasons)
    absorbed_flag = False
    if absorbed is not None:
        rest = re.sub(r"\s+", " ", absorbed.orig).strip()
        title = f"{title} {rest}" if title else rest
        absorbed_flag = True
    contents_list = False
    if htype == T.ANLAGE:
        # "Anhang Anforderungen ... Inhaltsübersicht": the annex's own table of contents starts in its heading item
        word = next((w for w in b.rules.annex_toc_suffixes if re.search(rf"(?<![^\W\d_]){w}$", title.lower())), None)
        if word and len(title) > len(word):
            title, contents_list = title[: -len(word)].rstrip(" ,;:–-"), True
    b.pop_to_below(b.rules.levels[htype])
    parent = b.stack[-1] if b.stack else b.index[ROOT_ID]
    if not title:
        reasons.append("heading_without_title_on_same_line")
        b.warn("HEADING_WITHOUT_TITLE", f"{marker!r} has no title in the same item; title not invented.", item=item, severity="info")  # fmt: skip
    # an unnumbered annex is named by the act's own word ("Anhang" -> anhang); numbered ones keep anlage-<n>
    slug = b.rules.provision_slug if htype == T.PARAGRAPH else SLUG[htype]
    local = f"{slug}-{number}" if number else re.sub(r"\W+", "-", marker.lower()).strip("-") or slug
    el = b.add(item, htype, parent, "body", local=local, number=number or None,
               marker=marker, title=title or None, content=title, reasons=reasons,
               merge=[absorbed] if absorbed is not None else None)  # fmt: skip
    if absorbed_flag:
        el.hygiene_flags.append("title_taken_from_next_header_line")
    if htype == T.ANLAGE and not number:
        el.hygiene_flags.append("unnumbered_annex_heading")
    _check_heading_sequence(b, el, parent)
    b.stack.append(el)
    if contents_list:
        el.hygiene_flags.append("annex_contents_list_title_in_heading")
        b.annex_toc = {"annex": el, "toc": None, "first": None}


def _check_heading_sequence(b: _Builder, el: Element, parent: Element) -> None:
    if el.type == T.PARAGRAPH:
        sign = b.rules.provision_label
        prev = next((e for e in reversed(b.elements[:-1]) if e.type == T.PARAGRAPH), None)
        if prev and number_key(el.number) <= number_key(prev.number):
            b.warn("PARAGRAPH_ORDER", f"{sign} {el.number} follows {sign} {prev.number} (not increasing).", el)  # fmt: skip
        elif prev and number_key(el.number)[0] > number_key(prev.number)[0] + 1:
            b.warn("PARAGRAPH_GAP", f"{sign} {el.number} follows {sign} {prev.number} (gap).", el, severity="info")  # fmt: skip
        return
    if el.type in (T.ANLAGE, T.ANNEX_HEADING):
        return
    sibs = [b.index[c] for c in parent.children_ids[:-1] if b.index[c].type == el.type]
    exp = (number_key(sibs[-1].number)[0] + 1) if sibs else 1
    if number_key(el.number)[0] != exp and not (sibs and number_key(el.number)[0] == exp - 1):
        b.warn("HEADING_SEQUENCE", f"{el.marker} under {parent.id}: expected number {exp}.", el)


def _open_absatz(b: _Builder, item, m, text: str, reasons: list[str] | None = None,
                 confirmed_flags: list[str] | None = None) -> None:
    number = m.group(1)
    if not any(e.type in (T.PARAGRAPH, T.ANNEX_HEADING, T.ANLAGE) for e in b.stack):
        b.warn("ABSATZ_OUTSIDE_PARAGRAPH", f"'({number})' found outside any §; kept as text.", item=item)  # fmt: skip
        _add_text(b, item, T.TEXT, ["absatz_marker_outside_paragraph", *(reasons or [])], False)
        return
    b.pop_to_below(b.rules.levels[T.ABSATZ])
    parent = b.stack[-1]
    prev = [b.index[c] for c in parent.children_ids if b.index[c].type == T.ABSATZ]
    el = b.add(item, T.ABSATZ, parent, "body", local=f"abs-{number}", number=number,
               marker=f"({number})", content=m.group(2).strip(), reasons=list(reasons or []))  # fmt: skip
    el.hygiene_flags.extend(confirmed_flags or [])
    exp = number_key(prev[-1].number)[0] + 1 if prev else 1
    k = number_key(number)
    if k[0] != exp and not (prev and k[0] == exp - 1 and k[1]):
        b.warn("ABSATZ_SEQUENCE", f"{parent.marker}: Absatz ({number}) where ({exp}) was expected.", el)  # fmt: skip
        el.uncertain = True
        el.uncertainty_reasons.append("absatz_sequence_break")
    b.stack.append(el)


def _is_restart(b: _Builder, parent: Element, type_: T, number: str) -> bool:
    """True if this numbered item restarts a list under the same parent: a '1.' that appears after the
    parent already has numbered children. Covers both sentence-interlaced restarts (text between the runs)
    and direct restarts (no text between, just a new '1.' after an unrelated sub-list)."""
    if type_ != T.NUMMER or number_key(number)[0] != 1:
        return False
    kids = parent.children_ids
    prev_nr = [b.index[c] for c in kids if b.index[c].type == type_]
    if not prev_nr:
        return False
    return True


LIST_UNITS = (T.NUMMER, T.BUCHSTABE, T.DOPPELBUCHSTABE)
# parents under which the Legal JSON nesting of a German act holds no such unit
NO_LIST_PARENTS = {T.NUMMER: DIVISION_TYPES | {T.DOCUMENT}, T.BUCHSTABE: DIVISION_TYPES | {T.DOCUMENT, T.PARAGRAPH, T.ARTICLE},
                   T.DOPPELBUCHSTABE: DIVISION_TYPES | {T.DOCUMENT, T.PARAGRAPH, T.ARTICLE}}  # fmt: skip


def _open_numbered(b: _Builder, item, type_: T, number: str, marker: str, content: str, reasons,
                   confirmed_flags: list[str] | None = None) -> None:  # fmt: skip
    b.pop_to_below(b.rules.levels[type_])
    parent = b.stack[-1] if b.stack else b.index[ROOT_ID]
    expected_parent = {T.NUMMER: (T.ABSATZ, T.PARAGRAPH, T.ANLAGE, T.ANNEX_HEADING), T.BUCHSTABE: (T.NUMMER,),
                       T.DOPPELBUCHSTABE: (T.BUCHSTABE,)}[type_]  # fmt: skip
    if type_ == T.BUCHSTABE and b.in_annex() is not None:  # annexes letter the items of an Absatz or a heading directly
        expected_parent = (T.NUMMER, T.ABSATZ, T.ANNEX_HEADING, T.ANLAGE)
    if parent.type in NO_LIST_PARENTS[type_]:
        # no unit of a German act holds it here: a numbered line before the first § (a promulgation notice), letters
        # directly in a § without Absatz whose number was lost. Kept verbatim as list text, marker and all, not as a unit.
        reason = f"{type_.value}_outside_a_unit_that_can_hold_it"
        b.warn("LIST_ITEM_KEPT_AS_TEXT", f"{type_.value} {marker!r} under {parent.type.value} ({parent.id}): no unit there can hold "
                                         f"it; kept as list text.", item=item)  # fmt: skip
        b.add(item, T.UNMARKED_LIST_ITEM, parent, "body", local=b.seq_local(parent, "txt"), reasons=[*reasons, reason])
        return
    reasons = list(reasons)
    if parent.type not in expected_parent:
        reasons.append(f"{type_.value}_under_{parent.type.value}")
        b.warn("UNEXPECTED_PARENT", f"{type_.value} {marker!r} attached under {parent.type.value} ({parent.id}).", item=item)  # fmt: skip
    restart = _is_restart(b, parent, type_, number)
    in_run = b._nr_run.get(parent.id, 1) > 1 if type_ == T.NUMMER else False
    if restart:
        local = b.run_local(parent, type_, number, new_run=True)
        b._nr_run[parent.id] = b.counters.get((parent.id, f"run_{SLUG[type_]}"), 1)
    elif in_run:
        local = b.run_local(parent, type_, number)
    else:
        local = f"{SLUG[type_]}-{number}"
    el = b.add(item, type_, parent, "body", local=local, number=number,
               marker=marker, content=content.strip(), reasons=reasons)  # fmt: skip
    el.hygiene_flags.extend(confirmed_flags or [])
    if restart:
        el.hygiene_flags.append("sentence_interlaced_list_restart")
    elif in_run:
        el.hygiene_flags.append("sentence_interlaced_list_continuation")
    prev = [b.index[c] for c in parent.children_ids[:-1] if b.index[c].type == type_]
    if type_ == T.NUMMER:
        exp = number_key(prev[-1].number)[0] + 1 if prev else 1
        k = number_key(number)[0]
        if k != exp and not restart:
            b.warn("NUMMER_SEQUENCE", f"{parent.id}: Nummer {marker} where {exp}. was expected (list restart or break).", el, severity="info")  # fmt: skip
            el.uncertain = True
            el.uncertainty_reasons.append("nummer_sequence_break")
    b.stack.append(el)


def _next_annex_numbers(last: str | None) -> set[str]:
    """The numbers that may follow annex heading `last`: its first child, the next sibling at each level."""
    if not last:
        return {"1"}
    parts = last.split(".")
    out = {f"{last}.1"}
    for i in range(len(parts)):
        if parts[i].isdigit():
            out.add(".".join([*parts[:i], str(int(parts[i]) + 1)]))
    return out


def _annex_heading_candidate(b: _Builder, item: SourceItem, text: str) -> tuple[str, str, list[str]] | None:
    """(number, title, reasons) for a numbered heading inside an annex ("1 Allgemeine Anforderungen", "2.3 Fluchtwege").
    Docling's section headers count as headings; a text or list line only when it is short, ends no sentence and its
    number follows the annex's numbering (so that "2 Meter ..." in a sentence is never a heading)."""
    annex = b.in_annex()
    if annex is None or b.annex_toc is not None or not (m := b.rules.annex_heading.match(text)):
        return None
    number, title = m.group(1).rstrip("."), m.group(2)
    last = next((e for e in reversed(b.elements) if e.type == T.ANNEX_HEADING and _within(b, e, annex)), None)
    fits = number in _next_annex_numbers(last.number if last else None)
    if item.label != "section_header":
        if not fits or len(text) > 150 or text.rstrip().endswith((".", ":", ";", ",")):
            return None
        return number, title, ["annex_heading_from_text_line"]
    return number, title, [] if fits else ["annex_heading_sequence_break"]


def _within(b: _Builder, el: Element, ancestor: Element) -> bool:
    while el.parent_id is not None:
        if el.parent_id == ancestor.id:
            return True
        el = b.index[el.parent_id]
    return False


def _open_annex_heading(b: _Builder, item: SourceItem, number: str, raw_title: str, reasons: list[str]) -> None:
    """A numbered heading inside an annex: under the annex, or under the heading whose number it extends ("1.2" under
    "1"). Its Absätze, Nummern, letters and text follow as its children."""
    annex = b.in_annex()
    assert annex is not None
    b.pop_to_below(ANNEX_HEADING_LEVEL + 0.1 * min(number.count("."), 4))
    while b.stack and b.stack[-1].type == T.ANNEX_HEADING and not number.startswith(b.stack[-1].number + "."):
        b.stack.pop()  # a heading whose number this one does not extend is closed ("2.1" after "1.3" without "2")
    parent = b.stack[-1]
    title = re.sub(r"\s+", " ", raw_title).strip()
    listed = b.annex_titles.get((annex.id, number))
    spaced = len(re.findall(r"(?<!\S)\w(?!\S)", title)) >= 3  # three or more single letters: printed letter-spaced
    if listed and listed != title and re.sub(r"\s", "", listed) == re.sub(r"\s", "", title):
        title = listed  # a letter-spaced heading ("A l l geme i ne ..."): the same letters, spaced as in the contents list
        spaced = False
        reasons = [*reasons, "title_spacing_from_annex_contents"]
    marker = item.orig.strip()[: len(item.orig.strip()) - len(raw_title)].strip()
    if "annex_heading_sequence_break" in reasons:
        b.warn("ANNEX_HEADING_SEQUENCE", f"Annex heading {number} does not follow the numbering before it.", item=item)
    el = b.add(item, T.ANNEX_HEADING, parent, "body", local=f"{SLUG[T.ANNEX_HEADING]}-{number}", number=number,
               marker=marker or number, title=title, content=title,
               reasons=[r for r in reasons if r not in ("annex_heading_from_text_line", "title_spacing_from_annex_contents")])  # fmt: skip
    if "annex_heading_from_text_line" in reasons:
        el.hygiene_flags.append("annex_heading_labelled_text_by_docling_confirmed")
    if "title_spacing_from_annex_contents" in reasons:
        el.hygiene_flags.append("title_spacing_from_annex_contents")
    if spaced:
        el.hygiene_flags.append("letter_spaced_title_kept_verbatim")
    b.stack.append(el)
    b.list_open = False


def _annex_toc_item(b: _Builder, item: SourceItem, text: str) -> bool:
    """An item of an annex's own table of contents: kept as a contents entry (navigation, not annex text). The list
    ends where the annex text begins: its first numbered heading again, an Absatz, a structural heading, a table or a
    long text. Returns False (the item is not consumed) when the list has ended."""
    st, rules = b.annex_toc, b.rules
    assert st is not None
    annex = st["annex"]
    if st["toc"] is None and item.label == "section_header" and _is_toc_title(item.text, rules):
        st["toc"] = b.add(item, T.TOC, b.index[ROOT_ID], "toc", local=f"{annex.id.rsplit('/', 1)[-1]}-toc", title=item.text)
        return True
    if item.table is not None:  # a contents list printed as a table: its first column holds the heading numbers
        rows = [r for r in item.table.rows if r and any(c.strip() for c in r)]
        numbered = [r for r in rows if len(r) >= 2 and ANNEX_NUMBER.match(r[0].strip())]
        if st["first"] is None or not rows or len(numbered) * 3 < len(rows) * 2:
            b.annex_toc = None
            return False
        for r in numbered:
            b.annex_titles[(annex.id, r[0].strip().rstrip("."))] = re.sub(r"\s+", " ", " ".join(r[1:])).strip()
        b.add(item, T.TABLE, _annex_toc_element(b, st), "toc", local=b.seq_local(st["toc"], "entry"))
        return True
    m = rules.annex_heading.match(text)
    if m is None and st["first"] is None and item.label != "section_header" and len(text) <= 160:
        return False  # annex text before its contents list (a source note): kept as annex text, the list may follow
    ended = (item.label == "table" or m is None or rules.absatz.match(text) is not None
             or _match_heading(text, rules) is not None
             or (st["first"] is not None and m.group(1).rstrip(".") == st["first"]))  # fmt: skip
    if ended:
        b.annex_toc = None
        return False
    number = m.group(1).rstrip(".")
    st["first"] = st["first"] or number
    b.annex_titles[(annex.id, number)] = re.sub(r"\s+", " ", m.group(2)).strip()
    b.add(item, T.TOC_ENTRY, _annex_toc_element(b, st), "toc", local=b.seq_local(st["toc"], "entry"))
    return True


ANNEX_NUMBER = re.compile(r"^\d+(?:\.\d+)*\.?$")


def _annex_toc_element(b: _Builder, st: dict) -> Element:
    if st["toc"] is None:  # the contents title was part of the annex heading
        annex = st["annex"]
        st["toc"] = b.add(None, T.TOC, b.index[ROOT_ID], "toc", local=f"{annex.id.rsplit('/', 1)[-1]}-toc",
                          title=f"{annex.marker} {annex.title or ''}".strip())  # fmt: skip
        st["toc"].hygiene_flags.append("annex_table_of_contents")
    return st["toc"]


UNIT_TYPES = (T.ABSATZ, T.NUMMER, T.BUCHSTABE, T.DOPPELBUCHSTABE)


def _last_body_element(b: _Builder) -> Element | None:
    return next((e for e in reversed(b.elements) if e.region == "body" and e.type not in (T.FOOTNOTE, T.FOOTNOTE_HEADING)), None)  # fmt: skip


FIRST_LIST_ITEM = re.compile(r"(?:1\.|1\)|a\))\s")


def _list_intro_in_absatz(b: _Builder, items: list[SourceItem], i: int, text: str) -> bool:
    """A section header that matches no rule, inside an open Absatz (not in an annex), that reads like the
    introductory sentence of a list (several words, no sentence end other than ":") and is followed by the first item
    of a new list ("1.", "1)", "a)"). A German act sets no heading inside an Absatz."""
    j = _next_body(items, i)
    return (b.in_annex() is None and any(e.type == T.ABSATZ for e in b.stack) and len(text) <= 200
            and len(text.split()) >= 3 and not text.endswith((".", ";", "!", "?"))
            and j < len(items) and FIRST_LIST_ITEM.match(items[j].orig.lstrip()) is not None)  # fmt: skip


SATZ_AS_LIST_ITEM_FLAG = "satz_labelled_list_item_by_docling_confirmed"
SATZ_UNITS = (T.ABSATZ, T.PARAGRAPH, T.ANNEX_HEADING)  # an Absatz, or a § or annex heading without Absätze: the units of numbered sentences
SENTENCE_END = re.compile(r"[.!?][“”\"')\]]*$")


def _unit_of_satz_after_list(b: _Builder, item: SourceItem) -> Element | None:
    """The unit (Absatz, or § or annex heading without Absätze) whose next numbered sentence this list item without a
    marker is ("2 Satz 1 gilt nicht für …" below the list item "2. … ."); None if it is not one. The PDF prints the Satz
    number as a superscript at the start of the line; Docling reads it as a leading digit and takes the line for one more
    item of the list above it. It is that sentence, text of the unit and no item, only when all of this holds:

    * the line starts with a number n >= 2 and the start of a sentence (`sentences._number_candidates`, the rule that
      later finds the unit's numbered sentences);
    * the text before it ends a sentence: the list is complete (not "…, oder" before one more item);
    * the unit prints its Satz numbers and n is the next one: the numbers at the sentence starts of its text so far run
      1, …, n - 1.

    Anything less (an item that merely starts with a number, a number that does not continue the unit's sentences) stays
    an unmarked list item."""
    numbers = sentences._number_candidates(item.orig.lstrip())
    prev = _last_body_element(b)
    unit = next((e for e in reversed(b.stack) if b.level(e) < b.rules.levels[T.NUMMER]), None)
    if not numbers or numbers[0][0] != 0 or prev is None or unit is None or unit.type not in SATZ_UNITS:
        return None
    n = int(numbers[0][1])
    if n < 2 or SENTENCE_END.search(prev.original_text.rstrip()) is None:
        return None
    return unit if _satz_numbers(b, unit) == [str(k) for k in range(1, n)] else None


def _satz_numbers(b: _Builder, unit: Element) -> list[str]:
    """The Satz numbers at the sentence starts of the unit's text so far, in document order: its own text and that of
    its list items and text blocks (the elements `sentences.sequence` reads)."""
    out: list[str] = []
    todo = [unit.id]
    while todo:
        el = b.index[todo.pop()]
        if el.type in sentences.NOT_TEXT or (el.type == unit.type and el is not unit):
            continue
        out += [number for _, number in sentences._number_candidates(sentences._own(el))]
        todo.extend(reversed(el.children_ids))
    return out


DASH_BULLET = re.compile(r"^\s*[–—-]\s+\S")
# an unnumbered list item's printed bullet; U+F000-F0FF is where symbol fonts (Symbol, Wingdings) put theirs
BULLET = re.compile(r"^\s*([–—−\-■▪•·●◦*\uf000-\uf0ff])\s+\S")
OPENING_QUOTES = "„\"“»‚'"


def _text_of_colon_ending_unit(b: _Builder, item) -> bool:
    """Text under a numbered item that ends with ":": its first text, or, in an amending act, one more quoted passage
    after quoted passages ("b) § 9 wird wie folgt gefasst:" „§ 9 (weggefallen)“.)."""
    top = b.stack[-1] if b.stack else None
    if top is None or top.type not in LIST_UNITS or not top.original_text.rstrip().endswith(":"):
        return False
    quoted = [b.index[c].original_text.lstrip()[:1] in OPENING_QUOTES for c in top.children_ids]
    return not quoted or (all(quoted) and item.orig.lstrip()[:1] in OPENING_QUOTES)


def _bullet_list_confirmed(b: _Builder, el: Element) -> list[str]:
    """A bullet item ("■ …", "– …", "• …") whose list is evident: it follows an item of the same bullet, or the text
    right before it in the same container introduces the list (ends with ":" or leaves its sentence open)."""
    m = BULLET.match(el.original_text)
    parent = b.index.get(el.parent_id or "")
    if m is None or parent is None:
        return []
    sibs = parent.children_ids[: parent.children_ids.index(el.id)]
    prev = b.index[sibs[-1]] if sibs else parent
    if not sibs and parent.type not in UNIT_TYPES:  # a heading's title is no list introduction
        return []
    pm = BULLET.match(prev.original_text) if sibs else None
    if pm is not None:
        return ["bullet_item_continues_bullet_list_confirmed"] if pm.group(1) == m.group(1) else []
    if prev.original_text.rstrip()[-1:] not in (".", ";", "!", "?", ""):
        return ["bullet_item_after_list_introduction_confirmed"]
    return []


def _dash_item_of_open_unit(b: _Builder, item) -> bool:
    """A dash item ("– Sirenen,") under a numbered item whose sentence it continues: the item ends with ":" or with no
    punctuation at all ("a) Masten und Unterstützungen für"), or the dash list under it has already begun."""
    top = b.stack[-1] if b.stack else None
    if top is None or top.type not in LIST_UNITS or not DASH_BULLET.match(item.orig):
        return False
    if top.children_ids:
        last = b.index[top.children_ids[-1]]
        return last.type == T.UNMARKED_LIST_ITEM and DASH_BULLET.match(last.original_text) is not None
    return top.original_text.rstrip()[-1:] not in tuple(".,;!?)")


def _add_text(b: _Builder, item, type_: T, reasons: list[str], after_list: bool) -> list[str] | None:
    """Attach an unnumbered text item; where it belongs is a judgement, flagged unless the evidence confirms it.
    Returns the confirmations (hygiene flags) of its place, or None when the item continued the open text."""
    reasons = list(reasons)
    confirmed: list[str] = []
    first = item.orig.lstrip()[:1]
    prev = _last_body_element(b)
    page_break = (prev is not None and prev.type in UNIT_TYPES and b.stack and b.stack[-1] is prev
                  and prev.pages and item.pages and item.pages[0] > prev.pages[-1]
                  and not prev.original_text.rstrip().endswith((".", ":", ";", "!", "?")))  # fmt: skip
    notes, host = continuation.trailing_notes((e for e in reversed(b.elements) if e.region == "body" and e.type not in (T.FOOTNOTE, T.FOOTNOTE_HEADING)), b.page_sizes)  # fmt: skip
    if host is not None and _hosts_continuation(b, host):
        verdict = continuation.assess(host, item, b.page_sizes, lambda t: _is_marker(b.rules, t), {n.id for n in notes}, b.block_spacing)
        if verdict.merge:
            hyphen = continuation.ends_with_hyphen(host)
            b.extend(host, item)
            host.hygiene_flags.append(verdict.flag)
            if hyphen:
                host.hygiene_flags.append(continuation.HYPHEN_FLAG)
            for note in notes:  # the page-foot notes stay separate elements, between the text and its continuation
                note.hygiene_flags.append(continuation.NOTE_FLAG)
            return None
    if page_break:
        reasons.append("continuation_across_page_break_attached_to_previous_element")
    elif after_list and _text_of_colon_ending_unit(b, item):
        confirmed.append("text_after_colon_ending_nummer_confirmed" if b.stack[-1].type == T.NUMMER
                         else "text_after_colon_ending_list_item_confirmed")  # fmt: skip
        b.list_open = True
    elif after_list and type_ == T.UNMARKED_LIST_ITEM and _dash_item_of_open_unit(b, item):
        confirmed.append("dash_item_under_open_list_item_confirmed")
        b.list_open = True
    elif after_list and (placed := _place_by_columns(b, item)) is not None:
        unit, outermost = placed
        if unit is not None:  # at the text column of an open list item: more of that item
            while b.stack[-1] is not unit:
                b.stack.pop()
            confirmed.append("text_at_text_column_of_list_item_confirmed")
            b.list_open = True
        else:  # left of the text of every open list item, each of which hangs: the enclosing unit's text
            b.pop_to_below(b.level(outermost))
            confirmed.append("text_after_list_left_of_hanging_item_text_confirmed")
            b.list_open = False
    elif after_list:
        top = b.stack[-1] if b.stack else None
        if first.islower() and top is not None and top.type in (T.BUCHSTABE, T.DOPPELBUCHSTABE):
            b.pop_to_below(b.rules.levels[T.BUCHSTABE])
            prev_unit = _last_body_element(b)
            if (first.islower() and prev_unit is not None
                    and not prev_unit.original_text.rstrip().endswith((".", ":", ";", "!", "?"))):
                confirmed.append("enumeration_closing_clause_confirmed")
            else:
                reasons.append("text_after_sub_list_attached_to_enclosing_nummer")
        else:
            b.pop_to_below(b.rules.levels[T.NUMMER])
            if re.match(r"[2-9]\d?\s", item.orig.lstrip()):
                confirmed.append("text_after_list_satz_n_confirmed")
            else:
                prev_unit = _last_body_element(b)
                if (first.islower() and prev_unit is not None
                        and not prev_unit.original_text.rstrip().endswith((".", ":", ";", "!", "?"))):
                    confirmed.append("enumeration_closing_clause_confirmed")
                elif b.stack and prev_unit is not None and _at_unit_margin_below_indented_item(item, prev_unit, b.stack[-1]):
                    confirmed.append("text_after_list_at_unit_margin_confirmed")
                else:
                    reasons.append("text_after_list_attached_to_enclosing_container")
        b.list_open = False
    else:
        b.list_open = False
    container = b.stack[-1] if b.stack else b.index[ROOT_ID]
    if container.type in (T.TEIL, T.KAPITEL, T.ABSCHNITT, T.UNTERABSCHNITT, T.DOCUMENT):
        reasons.append("text_outside_paragraph")
        b.warn("TEXT_OUTSIDE_PARAGRAPH", f"Unnumbered text directly under {container.id}: {item.orig[:60]!r}", item=item)  # fmt: skip
    el = b.add(item, type_, container, "body", local=b.seq_local(container, "txt"), reasons=reasons)  # fmt: skip
    el.hygiene_flags.extend(confirmed)
    _continuation_check(b, el, item)
    return confirmed


INDENT_TOLERANCE = 1.5  # pt: lines this close start at the same left edge


def _left_on(provenance, page: int) -> float | None:
    return min((p.bbox.l for p in provenance if p.page_no == page and p.bbox is not None), default=None)


def _at_unit_margin_below_indented_item(item, last_item: Element, unit: Element) -> bool:
    """Text after a list that starts at the left edge of the enclosing unit while the list item above it is indented
    (all three on one page): it is the unit's text again, not more of the item."""
    if unit.type not in UNIT_TYPES or last_item is unit or not item.provenance:
        return False
    page = item.provenance[0].page_no
    x, li, u = _left_on(item.provenance, page), _left_on(last_item.provenance, page), _left_on(unit.provenance, page)
    return x is not None and li is not None and u is not None and abs(x - u) <= INDENT_TOLERANCE and li - u > INDENT_TOLERANCE


COLUMN_TOLERANCE = 2.0  # pt: two lines start in the same column
HANGING_INDENT = 6.0  # pt: the text of a hanging list item starts at least this far right of its marker
LIST_LINE_MARKER = re.compile(r"\d{1,3}[a-z]?\.|[a-zäöü]{1,3}\)")  # a Nummer or Buchstabe marker at a line start


def _lists_hang(items: list[SourceItem]) -> bool:
    """The document sets its numbered and lettered items with a hanging indent: of the items whose continuation lines
    are known, at least three continue at the item's text column and at most one in ten at its marker."""
    hang = block = 0
    for it in items:
        first = it.lines[0] if it.lines else None
        if first is None or first.body_left is None or not LIST_LINE_MARKER.fullmatch(first.marker or ""):
            continue
        cont = [ln.left for ln in it.lines[1:] if ln.page == first.page]
        if cont and all(abs(x - first.body_left) <= COLUMN_TOLERANCE for x in cont):
            hang += 1
        elif any(abs(x - first.left) <= COLUMN_TOLERANCE for x in cont):
            block += 1
    return hang >= 3 and block * 10 <= hang


def _columns(b: _Builder, unit: Element, page: int) -> tuple[float, float, list[float]] | None:
    """(marker column, text column, continuation-line starts) of a list item whose first line is on `page`."""
    lines = b.lines.get(unit.id)
    if not lines or lines[0].page != page or lines[0].body_left is None:
        return None
    return lines[0].left, lines[0].body_left, [ln.left for ln in lines[1:] if ln.page == page]


def _below(b: _Builder, unit: Element, item: SourceItem) -> bool:
    """The item's first line lies below every line of `unit` on its page: it follows the unit on the page, not only in
    Docling's reading order (which may have put a block from higher up after it)."""
    first = item.lines[0]
    return all(ln.top > first.top + COLUMN_TOLERANCE for ln in b.lines.get(unit.id, []) if ln.page == first.page)


def _place_by_columns(b: _Builder, item: SourceItem) -> tuple[Element | None, Element] | None:
    """Where the PDF's columns put text that follows a list, checked from the innermost open list item outwards:
    starting at an item's text column it is more of that item -> (item, item); starting at or left of the item's
    marker while the item hangs (its own continuation lines, else the document's items, run at the text column) it
    is not part of that item; left of every open item that way -> (None, outermost item): the enclosing unit's text.
    None where the columns are unknown or decide nothing, or the item does not lie below the list item on the page
    (`_below`: the reading order put it there, not the page); a numbered Satz ("2 Die …") is left to its own rule, and a
    list entry or quoted inserted text (`_own_entry`) is not placed by the columns at all: its left edge is that of its
    own list, which says nothing about the text of the list above it."""
    if not item.lines or re.match(r"[2-9]\d?\s", item.orig.lstrip()) or _own_entry(item.orig):
        return None
    page, x = item.lines[0].page, item.lines[0].left
    units = []
    for el in reversed(b.stack):
        if el.type not in LIST_UNITS:
            break
        units.append(el)
    for unit in units:
        cols = _columns(b, unit, page)
        if cols is None:
            return None
        marker, body, cont = cols
        if body - marker < HANGING_INDENT or not _below(b, unit, item):
            return None
        if abs(x - body) <= COLUMN_TOLERANCE:
            return unit, unit
        hangs = all(abs(c - body) <= COLUMN_TOLERANCE for c in cont) if cont else b.lists_hang
        if not (x <= marker + COLUMN_TOLERANCE and hangs):
            return None
    return (None, units[-1]) if units else None


def _own_entry(text: str) -> bool:
    """The text is a list entry of its own (it starts with an enumerator, e.g. a triple letter "eee)" the profile does
    not know) or quoted text an amendment inserts ("„g) …", "… unberührt.“"): not prose that follows a list."""
    t = text.strip()
    return bool(LIST_LINE_MARKER.match(t.lstrip("„»\"'"))) or t.startswith(("„", "»")) or t.endswith(("“", "«"))


def _hosts_continuation(b: _Builder, prev: Element) -> bool:
    """`prev` is the text that is still open: a unit that is the innermost open container, or a text block directly
    inside it (no structural element between `prev` and the item that follows)."""
    if prev.region != "body" or prev.type not in (*UNIT_TYPES, T.TEXT, T.UNMARKED_LIST_ITEM):
        return False
    top = b.stack[-1] if b.stack else b.index[ROOT_ID]
    return prev is top if prev.type in UNIT_TYPES else prev.parent_id == top.id


# a lettered item marker of any depth ("bb)", "ccc)", "d)c)" where an amendment re-letters an item)
LETTERED_MARKER = re.compile(r"^[a-zäöü]{1,3}\)")


def _is_marker(rules: LegalStructureRules, text: str) -> bool:
    """The text starts a legal unit, heading or numbered sentence of its own: never a continuation."""
    t = text.strip()
    return bool(rules.absatz.match(t) or rules.nummer_text.match(t) or rules.buchstabe_text.match(t)
                or LETTERED_MARKER.match(t) or _match_heading(t, rules) or re.match(r"[2-9]\d?\s+[A-ZÄÖÜ§(]", t) or t.startswith("§")
                or rules.provision_start.match(t))  # fmt: skip


_SPECIFIC_PLACEMENT_REASONS = frozenset({
    "continuation_across_page_break_attached_to_previous_element",
    "text_after_list_attached_to_enclosing_container",
    "text_after_sub_list_attached_to_enclosing_nummer",
    "enumeration_closing_clause_confirmed",
})


def _continuation_check(b: _Builder, el: Element, item: SourceItem) -> None:
    """Flag (never merge) text that looks like the middle of a sentence."""
    if el.uncertainty_reasons and _SPECIFIC_PLACEMENT_REASONS & set(el.uncertainty_reasons):
        return
    if el.hygiene_flags and {"enumeration_closing_clause_confirmed", "text_at_text_column_of_list_item_confirmed",
                             "text_after_list_left_of_hanging_item_text_confirmed"} & set(el.hygiene_flags):
        return
    first = item.orig.lstrip()[:1]
    prev = next((e for e in reversed(b.elements[:-1]) if e.region == "body"), None)
    if first.islower() and prev and prev.original_text.rstrip()[-1:] not in ".:;!?\""")":
        el.uncertain = True
        el.uncertainty_reasons.append("possible_continuation_of_previous_element")
        b.warn("POSSIBLE_CONTINUATION", f"Starts lowercase after an element without sentence end: {item.orig[:50]!r}", el, severity="info")  # fmt: skip


def _sanity_checks(b: _Builder) -> None:
    for e in b.elements:
        if e.type == T.PARAGRAPH and not e.children_ids:
            b.warn("EMPTY_PARAGRAPH", f"{e.marker} has no content elements.", e)


def _front_metadata(meta: DocumentMetadata, item: SourceItem, after_vollzitat: bool) -> None:
    t = item.orig.strip()
    if after_vollzitat and meta.vollzitat is None:
        meta.vollzitat = t.strip('"„""')
    elif t.startswith("Ausfertigungsdatum:"):
        meta.ausfertigungsdatum = t.split(":", 1)[1].strip()
    elif t.startswith("Stand:"):
        meta.stand = t.split(":", 1)[1].strip()


SHORT_TITLE = re.compile(r"^[A-ZÄÖÜ][\wÄÖÜäöüß\-]{1,14}$")
BULLET_SHORT = re.compile(r"^[-–]\s*([A-ZÄÖÜ][\wÄÖÜäöüß]{1,14})\s*[-–]$")


def _finish_meta(meta: DocumentMetadata, headers: list[str], front: list[SourceItem]) -> DocumentMetadata:
    if headers:
        meta.title = headers[0]
    # the short title is a short second header (e.g. "BspG") or a "- MBO -" style line; never a sentence
    if len(headers) > 1 and SHORT_TITLE.match(headers[1].strip()):
        meta.short_title = headers[1].strip()
    else:
        for it in front:
            if (m := BULLET_SHORT.match(it.orig.strip())):
                meta.short_title = m.group(1)
                break
    # version statements ("FASSUNG NOVEMBER 2002 ZULETZT GEÄNDERT ... VOM 26./27.9.2024"), verbatim
    lines = [it.orig.strip() for it in front if it.label == "section_header" and re.search(r"FASSUNG|ZULETZT GE|^VOM\s", it.orig.strip(), re.I)]  # fmt: skip
    if lines:
        meta.stated_version_text = " ".join(lines)
        m = re.search(r"FASSUNG\s+(\w+)\s+(\d{4})", meta.stated_version_text, re.I)
        if m and m.group(1).upper() in MONTHS_UPPER:
            meta.version_year_month = f"{m.group(2)}-{MONTHS_UPPER[m.group(1).upper()]:02d}"
    return meta
