"""Sentences and citations of a Legal JSON document, for the context of definitions.

`Sentences` indexes the sentences of the normative text: the Legal JSON `sentences` where the document has them
(`doc/…/abs-4/satz-2`, possibly spanning list items), otherwise the sentences of each element (`text.sentences`).

`Citations` finds citations inside the document ("§ 2 Absatz 3 Satz 2", "Artikel 1 Absatz 1 Buchstaben a bis f",
"point (1) of Article 2", "Anhang V", "Siehe 3.3", "as defined in 3.4", "Gleichung (1)") and resolves them through the printed markers of the
structure, never by number alone:

- a citation without its top level is relative: "Absatz 3 Satz 2" in § 35 is § 35 Absatz 3 Satz 2, "Buchstabe g" is the
  letter g of the list that contains the citing text, "Satz 1" is a sentence of the citing unit;
- a citation followed by another instrument ("… des Akkreditierungsstellengesetzes", "… der Verordnung (EG) Nr. 1272/2008",
  "… of Directive (EU) 2019/1", "… BGB") is external and is not resolved into this document;
- Legal JSON `crossReferences` that the structure parser already resolved are used as they are.
"""

from __future__ import annotations

import re
from bisect import bisect_right
from dataclasses import dataclass, replace

from odos.definitions.structure import Document
from odos.definitions.text import sentences as split_sentences
from odos.definitions.text import trimmed


@dataclass(frozen=True)
class Sentence:
    index: int
    key: str  # Legal JSON sentence id, else "element#k"
    sid: str | None  # Legal JSON sentence id
    unit: str  # the element the sentence is numbered in (Legal JSON unitId, else the element itself)
    number: int  # 1-based: printed sentence number, else position in its unit
    ranges: tuple[tuple[str, int, int], ...]

    def range_at(self, eid: str, pos: int) -> tuple[str, int, int] | None:
        return next((r for r in self.ranges if r[0] == eid and r[1] <= pos < max(r[2], r[1] + 1)), None)


class Sentences:
    """The sentences of the normative text (skipped areas such as recitals and tables of contents are left out)."""

    def __init__(self, d: Document):
        self.d = d
        self.all: list[Sentence] = []
        self.by_element: dict[str, list[tuple[int, int]]] = {}  # element -> [(start, sentence index)] sorted by start
        self.by_unit: dict[str, list[int]] = {}
        covered: set[str] = set()
        found: list[tuple[str, str | None, str, int | None, tuple[tuple[str, int, int], ...]]] = []
        for s in d.legal.get("sentences") or []:
            ranges = tuple((r["elementId"], r["start"], r["end"]) for r in (s.get("ranges") or [])
                           if isinstance(r, dict) and r.get("elementId") in d.nodes and isinstance(r.get("start"), int)
                           and isinstance(r.get("end"), int) and r["end"] > r["start"])
            if not ranges or not isinstance(s.get("id"), str):
                continue
            covered.update(e for e, _, _ in ranges)
            if d.skipped(ranges[0][0]):
                continue
            number = str(s.get("number") or "")
            unit = s.get("unitId") if s.get("unitId") in d.nodes else ranges[0][0]
            found.append((s["id"], s["id"], unit, int(number) if number.isdigit() else None, ranges))
        for eid in d.order:
            text = d.text(eid)
            if eid in covered or not text or d.type(eid) == "table" or d.skipped(eid):
                continue
            for k, (a, b) in enumerate(split_sentences(text)):
                a, b = trimmed(text, a, b)
                if b > a:
                    found.append((f"{eid}#{k + 1}", None, eid, k + 1, ((eid, a, b),)))
        found.sort(key=lambda f: (d.rank[f[4][0][0]], f[4][0][1]))
        for key, sid, unit, printed, ranges in found:
            position = len(self.by_unit.setdefault(unit, [])) + 1
            sentence = Sentence(len(self.all), key, sid, unit, printed or position, ranges)
            self.all.append(sentence)
            self.by_unit[unit].append(sentence.index)
            for eid, start, _ in ranges:
                self.by_element.setdefault(eid, []).append((start, sentence.index))
        for spans in self.by_element.values():
            spans.sort()

    def at(self, eid: str, pos: int) -> Sentence | None:
        spans = self.by_element.get(eid)
        if not spans:
            return None
        k = bisect_right(spans, (pos, len(self.all))) - 1
        for _, index in reversed(spans[:k + 1]):
            if self.all[index].range_at(eid, pos):
                return self.all[index]
        return None

    def in_element(self, eid: str) -> list[Sentence]:
        return [self.all[index] for _, index in self.by_element.get(eid, [])]

    def numbered(self, unit: str, number: int) -> Sentence | None:
        return next((self.all[i] for i in self.by_unit.get(unit, []) if self.all[i].number == number), None)

    def text(self, s: Sentence, eid: str | None = None) -> str:
        """The verbatim text of the sentence (of its range in `eid`, when given), ranges joined by single spaces."""
        return " ".join(self.d.text(e)[a:b] for e, a, b in s.ranges if eid is None or e == eid)

    def neighbour(self, s: Sentence, step: int) -> Sentence | None:
        k = s.index + step
        return self.all[k] if 0 <= k < len(self.all) else None


@dataclass(frozen=True)
class Target:
    """A cited element (its whole subtree), or the numbered sentences of a unit."""

    element: str
    sentences: frozenset[int] | None = None


@dataclass(frozen=True)
class Citation:
    start: int  # [start, end) in the searched text
    end: int
    text: str
    targets: tuple[Target, ...]  # empty: external, or nothing in this document matches
    act: str = ""  # external: the cited instrument as written ("Verordnung (EU) Nr. 1025/2012", "Nebelverordnung")
    requested: int = 1  # the number of targets the citation names ("Absätze 1 bis 3": 3)
    provision: str = ""  # the cited levels from the top down, inflection removed ("point 4 of Article 2" -> "Article 2 point 4")
    act_end: int | None = None  # external: where the name of the instrument ends

    @property
    def external(self) -> bool:
        return bool(self.act)

    @property
    def target(self) -> str:
        """External: the instrument first, then the provision ("Verordnung (EU) Nr. 1025/2012 Artikel 2 Nummer 1")."""
        return (GENITIVE.sub(r"\1", self.act) + " " + self.provision).strip()

    @property
    def status(self) -> str:
        """resolved: every requested target found once; partially_resolved: some; ambiguous: more candidates than
        requested targets; unresolved: none."""
        n = len(self.targets)
        if n == 0:
            return "unresolved"
        if n > self.requested:
            return "ambiguous"
        return "resolved" if n == self.requested else "partially_resolved"


# ── markers of the structure ─────────────────────────────────────────────────────────────────────────────────────────
LEVEL = {"sec": 0, "art": 0, "annex": 0, "part": 1, "abs": 2, "num": 3, "cl": 3, "lit": 4, "ziff": 5}
SAME_LEVEL = {"num": ("num", "cl"), "cl": ("cl", "num")}  # a "Nummer" may be printed as a numbered clause and vice versa
MARKER_WORDS = re.compile(r"^(?:§+|Artikel|Article|Art\.|ANHANG|Anhang|ANNEX|Annex|Anlage|TEIL|Teil|PART|Part)\s*", re.I)
ROMAN_SUBPOINT = re.compile(r"^(?:i|ii|iii|iv|v|vi|vii|viii|ix|x|xi|xii)$")


def node_class(d: Document, eid: str) -> tuple[str, str] | None:
    """(citation class, normalised label) of a marked node: ("sec", "6") for "§ 6", ("abs", "4") for "(4)", ("lit", "g")
    for "g)", ("cl", "3.3") for a clause or term entry, ("annex", "v") for "ANHANG V"."""
    marker = str(d.nodes[eid].get("marker") or "").strip()
    kind = d.type(eid)
    if not marker:
        return None
    label = MARKER_WORDS.sub("", marker).strip().strip("()").rstrip(".)").strip("(").casefold()
    if not label:
        return None
    german = str(d.nodes[eid].get("germanType") or "")
    if kind == "section":
        return "sec", label
    if kind == "article":
        return "art", label
    if kind == "annex":
        return "annex", label
    if kind == "part":
        return "part", label
    if kind in ("subsection", "paragraph"):
        return "abs", label
    if kind in ("clause", "definition", "heading"):
        return "cl", label
    if kind == "formula" or (re.fullmatch(r"\(\d+[a-z]?\)", marker) and "=" in d.text(eid)):  # an equation and its number
        return "eq", label
    if kind == "subpoint" or german == "Ziffer":
        return "ziff", label
    if kind in ("letter",) or german == "Buchstabe":
        return "lit", label
    if kind in ("number", "point", "item", "listItem"):
        if label.replace(".", "").isdigit():
            return "num", label
        if len(label) <= 2 and label.isalpha():
            return ("ziff" if ROMAN_SUBPOINT.match(label) and d.parent.get(eid) and node_class(d, d.parent[eid] or "") == "lit"
                    else "lit"), label
    return None


# ── citation syntax ──────────────────────────────────────────────────────────────────────────────────────────────────
SEP = r"\s*(?:,|und|oder|bis|sowie|and|or|to)\s*"
NUM = r"\(?\d+(?:\.\d+)*[a-z]?\)?(?![\w/]|\.\d)"
NUMS = rf"{NUM}(?:{SEP}{NUM})*"
ABS_WORDS, SATZ_WORDS, NUM_WORDS = (r"Absatz|Absatzes|Absätze|Absätzen|Abs\.|[Pp]aragraphs?", r"Satz|Satzes|Sätze|Sätzen|[Ss]entences?",
                                    r"Nummer|Nummern|Nr\.|Nrn\.|[Pp]oints?")


def _nums(own: str) -> str:
    """A list of numbers; an item followed by the list's own keyword starts the next citation: in "§§ 68 Abs. 1, 81 Abs. 2"
    the 81 is a section, not a second Absatz."""
    return rf"{NUM}(?:{SEP}{NUM}(?!\s*(?:{own})))*"


LET = r"\(?[a-z]{1,2}\)?(?!\w)"
LETS = rf"{LET}(?:{SEP}{LET})*"
ROM = r"\(?[ivx]{1,5}\)?(?!\w)"
COMPONENT = re.compile(
    r"(?P<sec>§§?\s*(?P<secl>\d+[a-z]?)(?![\w/]))"
    r"|(?P<art>(?:Artikels?|Artikeln|Art\.|Articles?)\s+(?P<artl>\d+[a-z]?)(?!\w)(?:\s*\((?P<artp>\d+[a-z]?)\))?(?:\s*\((?P<artq>[a-z]{1,2})\))?)"
    r"|(?P<anx>(?:Anhangs?|Anhängen?|Anlagen?|Annex(?:es)?|ANHANG|ANNEX)\s+(?P<anxl>[IVXLC]+|[A-Z]|\d+)(?![\w])(?:\.(?P<anxn>\d+(?:\.\d+)*))?)"
    rf"|(?P<abs>(?:{ABS_WORDS})\s+(?P<absl>{_nums(ABS_WORDS)}))"
    rf"|(?P<satz>(?:{SATZ_WORDS})\s+(?P<satzl>{_nums(SATZ_WORDS)}))"
    rf"|(?P<num>(?:{NUM_WORDS})\s+(?P<numl>{_nums(NUM_WORDS)}|{LETS}))"
    rf"|(?P<lit>(?:Buchstaben?s?|Buchst\.|lit\.)\s+(?P<litl>{LETS}))"
    rf"|(?P<ziff>(?:Ziffer|Ziffern|Ziff\.)\s+(?P<ziffl>{ROM}(?:{SEP}{ROM})*|{NUMS}))"
    r"|(?P<cl>(?:Abschnitt|Abschnitts|Abschnitten|Unterabschnitt|[Cc]lause|[Ss]ubclause)\s+(?P<cll>\d+(?:\.\d+)*)(?![\w.]\d))"
    r"|(?P<part>(?:Teile?|Teils|Parts?)\s+(?P<partl>[A-Z](?:\s*(?:,|und|oder|and|or)\s*(?:Teil\s+|Part\s+)?[A-Z])*)(?![\w]))"
    r"|(?P<eq>(?i:Gleichung|Formel|Equation|Formula)\s*\((?P<eql>\d+[a-z]?)\))"
    r"|(?P<sub>(?:(?:erste|zweite|dritte|vierte)[nrs]?\s+)?Unterabsatz(?:es)?|(?:(?:first|second|third|fourth)\s+)?subparagraphs?)"
    r"|(?:(?<=\()|(?<=[Ss]iehe\s)|(?<=[Ss]ee\s)|(?<=nach\s)|(?<=gemäß\s)|(?<=e[dn]\sin\s)|(?<=ing\sto\s))(?P<ts>\d+(?:\.\d+)+)(?![\w.,]?\d)(?!\s*(?:(?:[mck]?m|s|h|min|k?g|m?l|m?bar|[kM]?Pa|K|V|k?W|k?N|Hz)\b|%|°))")
GAP = re.compile(r"^\s*(?:(?:des|der|dem|den|von|vom|in|im|of|of\s+the|the)\s+)?$")
EXTERNAL_AFTER = re.compile(
    r"^\s*,?\s*(?:(?:des|der|of(?:\s+the)?)\s+(?!dies|this\b|the\s+present)(?P<act>(?:[\w\-–()/.]+\s+){0,4}?"
    r"(?:\w*(?:[Gg]esetz|[Gg]esetzes|[Vv]erordnung|[Rr]ichtlinie|[Oo]rdnung|Übereinkommens|Vertrags|Abkommens|Beschlusses)\b|"
    r"Directive|Regulation|Decision|Treaty|Convention|Act\b)(?:\s*\((?:EU|EG|EWG|EC|EEC|Euratom)\))?(?:\s*(?:Nr\.|No\.?))?"
    r"(?:\s*\d+/\d+(?:/[A-Z]+)?)?)|(?P<abbr>[A-ZÄÖÜ][A-Za-zäöü]{0,6}[A-Z]\b))")
INFLECTED = re.compile(r"\b(Artikel|Absatz|Satz|Anhang|Abschnitt|Unterabsatz|Teil|Buchstabe)n?e?s\b")  # genitive -> nominative
GENITIVE = re.compile(r"(gesetz|buch|vertrag|kommen|beschluss)e?s\b", re.I)  # "des …gesetzes" -> "…gesetz"
LIST_GAP = re.compile(r"^\s*(?:,|;|und|oder|sowie|bzw\.|and|or)\s*$")
SCOPE_SENTENCE = re.compile(r"\bim\s+Sinne\s+des\s+Satzes\s+\d+", re.I)  # a definition's scope, not a citation


def _kind(m: re.Match) -> str:
    kind = next(k for k in ("sec", "art", "anx", "part", "abs", "satz", "num", "lit", "ziff", "cl", "eq", "sub", "ts") if m.group(k))
    return "top" if kind in ("sec", "art", "anx") else kind


def _labels(raw: str) -> list[str]:
    """"1 bis 4" -> 1..4, "a bis f" -> a..f, "1, 2 und 4" -> 1, 2, 4, "(1)" -> 1, "A und Teil B" -> a, b."""
    raw = re.sub(r"\b(?:Teile?|Parts?)\s+", "", raw)
    items = [x.strip().strip("()").replace(" ", "").casefold() for x in re.split(SEP, raw.strip()) if x.strip().strip("()")]
    out: list[str] = []
    for k, connector in enumerate(re.findall(SEP, raw)):
        if k + 1 < len(items) and connector.strip() in ("bis", "to"):
            a, b = items[k], items[k + 1]
            if a.isdigit() and b.isdigit() and int(b) - int(a) < 100:
                out += [str(n) for n in range(int(a), int(b))]
            elif len(a) == 1 and len(b) == 1 and a.isalpha() and b.isalpha() and a < b:
                out += [chr(c) for c in range(ord(a), ord(b))]
    return list(dict.fromkeys(out + items))


def _requested(chain: list[re.Match]) -> int:
    """How many targets a citation names: the product of the label counts of its levels ("Artikel 1 Absatz 1 und 2": 2).
    Cited sentences stay inside their unit's target."""
    n = 1
    for m in chain:
        g = m.groupdict()
        for key in ("partl", "absl", "numl", "litl", "ziffl"):
            if g.get(key):
                n *= max(1, len(_labels(g[key])))
    return n


class Citations:
    def __init__(self, d: Document, sentences: Sentences):
        self.d = d
        self.sentences = sentences
        self.cls = {eid: found for eid in d.order if (found := node_class(d, eid))}
        self.size: dict[str, int] = {}
        for eid in reversed(d.order):
            self.size[eid] = 1 + sum(self.size[c] for c in d.children.get(eid, []))
        self.global_: dict[tuple[str, str], list[str]] = {}
        for eid, (c, label) in self.cls.items():
            if not d.skipped(eid):
                self.global_.setdefault((c, label), []).append(eid)

    def contains(self, root: str, eid: str) -> bool:
        r = self.d.rank.get(root)
        k = self.d.rank.get(eid)
        return r is not None and k is not None and r <= k < r + self.size[root]

    def find(self, text: str, eid: str, base: int = 0, unit: str | None = None) -> list[Citation]:
        """The citations in `text` (a slice of element `eid` starting at `base`; `unit`: the unit of its sentence)."""
        out: list[Citation] = []
        chain: list[re.Match] = []
        scope_spans = [m.span() for m in SCOPE_SENTENCE.finditer(text)]

        def flush() -> None:
            if not chain:
                return
            start, end = chain[0].start(), chain[-1].end()
            only_subparagraphs = all(m.group("sub") for m in chain)
            if not only_subparagraphs and not any(a <= start < b for a, b in scope_spans):
                act = EXTERNAL_AFTER.match(text[end:end + 160])
                # "§§ 68 Abs. 1, 81 Abs. 1": a list item without its own "§" is not a relative citation
                continued = _kind(chain[0]) not in ("top", "ts", "eq") and re.search(r"\d+[a-z]?\s*$", text[:start])
                targets = () if act or continued else tuple(self._resolve(chain, eid, unit))
                provision = " ".join(INFLECTED.sub(r"\1", m.group(0)) for m in sorted(chain, key=lambda m: LEVEL.get(_kind(m), 0 if _kind(m) == "top" else 9)))
                out.append(Citation(base + start, base + end, text[start:end], targets, (act.group("act") or act.group("abbr")).strip() if act else "",
                                    _requested(chain), provision, base + end + act.end() if act else None))
            chain.clear()

        for m in COMPONENT.finditer(text):
            if chain and (not GAP.match(text[chain[-1].end():m.start()]) or _kind(m) in {_kind(x) for x in chain}):
                flush()
            chain.append(m)
        flush()
        for k in range(len(out) - 1, 0, -1):  # "§ 2 Absatz 3, § 4 Absatz 3 und § 10 … des Akkreditierungsstellengesetzes"
            if out[k].external and LIST_GAP.match(text[out[k - 1].end - base:out[k].start - base]):
                out[k - 1] = replace(out[k - 1], targets=(), act=out[k].act)
        return out

    def legal_json(self, eid: str, start: int, end: int) -> list[Citation]:
        """Cross-references the Legal JSON parser resolved in [start, end) of element `eid`."""
        out = []
        for ref in self.d.cross_references.get(eid, []):
            a, b, target = ref.get("start"), ref.get("end"), ref.get("targetElementId")
            if isinstance(a, int) and isinstance(b, int) and start <= a < end and target in self.d.nodes \
                    and ref.get("status") == "resolved":
                out.append(Citation(a, b, str(ref.get("text") or self.d.text(eid)[a:b]), (Target(target),)))
        return out

    # ── resolution ───────────────────────────────────────────────────────────────────────────────────────────────────
    def _resolve(self, chain: list[re.Match], eid: str, unit: str | None) -> list[Target]:
        components: list[tuple[str, list[str]]] = []
        sentences: list[str] = []
        for m in chain:
            g = m.groupdict()
            if g["sec"]:
                components.append(("sec", [g["secl"].replace(" ", "").casefold()]))
            elif g["art"]:
                components.append(("art", [g["artl"].casefold()]))
                if g["artp"]:
                    components.append(("abs", [g["artp"].casefold()]))
                if g["artq"]:
                    components.append(("lit", [g["artq"].casefold()]))
            elif g["part"]:
                components.append(("part", _labels(g["partl"])))
            elif g["anx"]:
                components.append(("annex", [g["anxl"].casefold()]))
                if g["anxn"]:
                    components.append(("cl", [f'{g["anxl"].casefold()}.{g["anxn"]}', g["anxn"]]))
            elif g["abs"]:
                components.append(("abs", _labels(g["absl"])))
            elif g["satz"]:
                sentences = _labels(g["satzl"])
            elif g["num"]:
                labels = _labels(g["numl"])
                components.append(("num" if all(x.replace(".", "").isdigit() for x in labels) else "lit", labels))
            elif g["lit"]:
                components.append(("lit", _labels(g["litl"])))
            elif g["ziff"]:
                components.append(("ziff", _labels(g["ziffl"])))
            elif g["cl"]:
                components.append(("cl", [g["cll"]]))
            elif g["eq"]:
                components.append(("eq", [g["eql"]]))
            elif g["ts"]:
                components.append(("cl", [g["ts"]]))
        components.sort(key=lambda c: LEVEL.get(c[0], 9))
        if not components:
            if not sentences:
                return []
            base = [unit] if unit else []
        else:
            first, labels = components[0]
            if first in ("sec", "art", "annex", "eq"):
                base = [e for x in labels for e in self.global_.get((first, x), [])]
            elif first in ("cl", "num") and any("." in x for x in labels):  # "3.3", "Nummer 1.1.2": numbered throughout
                found = [e for x in labels for c in ("cl", "num") for e in self.global_.get((c, x), [])]
                top = self.d.top.get(eid)
                base = [e for e in found if self.d.top.get(e) == top] or found
            else:
                base = self._relative(eid, first, labels)
            for c, labels in components[1:]:
                base = [k for n in base for k in self._below(n, c, labels)]
        if not base:
            return []
        if sentences and not any(c in ("num", "lit", "ziff", "cl", "eq") for c, _ in components):
            numbers = frozenset(int(x) for x in sentences if x.isdigit())
            return [Target(u, numbers) for u in base] if numbers else [Target(u) for u in base]
        return [Target(u) for u in base]

    def _matches(self, eid: str, c: str, labels: list[str]) -> bool:
        own = self.cls.get(eid)
        if not own:
            return False
        return own[0] in SAME_LEVEL.get(c, (c,)) and own[1] in labels

    def _below(self, root: str, c: str, labels: list[str]) -> list[str]:
        """Descendants of `root` of class `c` with one of the labels; nodes without a marker are looked through, and
        marked nodes of a higher level only when nothing matches directly ("§ 2 Nr. 3" in a § without Absätze)."""
        direct, deeper = [], []
        stack = list(reversed(self.d.children.get(root, [])))
        while stack:
            x = stack.pop()
            own = self.cls.get(x)
            if own is None:
                stack.extend(reversed(self.d.children.get(x, [])))
            elif self._matches(x, c, labels):
                direct.append(x)
            elif LEVEL.get(own[0], 9) < LEVEL.get(c, 9):
                deeper.append(x)
        if direct:
            return direct
        return [k for x in deeper for k in self._below(x, c, labels)]

    def _has_class(self, root: str, c: str) -> bool:
        kinds = SAME_LEVEL.get(c, (c,))
        stack = list(self.d.children.get(root, []))
        while stack:
            x = stack.pop()
            own = self.cls.get(x)
            if own is None:
                stack.extend(self.d.children.get(x, []))
            elif own[0] in kinds:
                return True
        return False

    def _relative(self, eid: str, c: str, labels: list[str]) -> list[str]:
        """A citation without its top level: the nearest enclosing unit that has parts of that kind decides."""
        for x in [eid, *self.d.ancestors(eid)]:
            if self._has_class(x, c):
                return self._below(x, c, labels)
        return []
