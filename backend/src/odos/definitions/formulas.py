"""Equations and the roles of their symbols: one representation for formula nodes and for equations in running text.

An `Equation` is "S = m / (V · t)" with its result symbol (left-hand side), its operand symbols (right-hand side), the
provision that contains it and, when the parser made one, its formula node. Formula nodes without an equals sign keep
their symbols as operands. `symbols` reads from the document what defines each symbol of an equation:

- the result: the quantity named in the lead sentence ("Die Speicherleistung S wird als S = m / (V · t) berechnet",
  "The retention ρ shall be calculated using equation (1):") — the symbol means that quantity ("Die Speicherleistung":
  its definiens; the name designates it), the equation says how it is calculated and stays linked as the symbol's
  formula; a legend entry for the result ("σ die Biegefestigkeit") is instead its one definition;
- the operands: a formula node's `variables`, a legend after a cue ("Hierin bedeuten m die …, V das …", "where k is …",
  "Hierbei stehen E für …"), a clause "k ist der …" after the equation, and legend lines without a cue after an equation
  that stands on its own line ("x die zurückgehaltene Masse;").

A symbol defined for an equation governs the provision that contains it, never the formulas of other provisions.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from itertools import takewhile

from odos.definitions import patterns
from odos.definitions.structure import Candidate, Document, Part, whole
from odos.definitions.text import sentences, trimmed

SYMBOL = r"[A-Za-zα-ωΑ-Ω](?:_?[A-Za-z0-9α-ω′']){0,3}"
EQUATION = re.compile(rf"(?<![\w/.′'])(?P<lhs>{SYMBOL})\s*=\s*(?=[\w(√−-])")
TOKEN = re.compile(r"[A-Za-zÄÖÜäöüßα-ωΑ-Ω][A-Za-z0-9ÄÖÜäöüßα-ωΑ-Ω_′']*")  # "s²": the symbol s
FUNCTIONS = {"sin", "cos", "tan", "log", "ln", "exp", "min", "max", "sqrt", "lg"}
OPERATOR = re.compile(r"[+−·×*/^√]|(?<=\s)-(?=\s)")
UNITS = {"mm", "cm", "dm", "km", "mg", "kg", "ms", "min", "Pa", "kPa", "MPa", "bar", "mbar", "kN", "kW", "Hz", "kHz", "dB", "ml"}
NUMBER_AT_END = re.compile(r"\s*\(\s*\d+[a-z]?\s*\)\s*$")
CALCULATION = re.compile(r"\b(?:berechnet|berechnen|bestimmt|bestimmen|ermittelt|ermitteln|angegeben|ergibt|ergeben|errechnet|"
                         r"Gleichung|Formel|calculated|determined|computed|given\s+by|obtained|equation|formula)\b", re.I)
PROVISION_TYPES = {"subsection", "paragraph", "clause", "article", "section", "definition", "annex"}
NAME = r"(?P<q>(?:Der|Die|Das|The)\s+(?P<n>[^\W\d_][\w-]*(?:\s+[^\W\d_][\w-]*){0,3}?))"  # the quantity: its name with the article
NAME_BEFORE = r"(?:^|(?<=[.:;]\s))(?:\d{1,2}\s+)?" + NAME + r"\s+{sym}(?![\w′'])"
NAME_SUBJECT = re.compile(r"^(?:\d{1,2}\s+)?" + NAME + r"\s+(?:wird|werden|ist|ergibt|errechnet|bestimmt|is|are|shall|must|can)\b")
NOT_A_NAME = {"formel", "gleichung", "formula", "equation", "ergebnis", "result"}
NOT_IN_A_NAME = patterns.FINITE_VERBS | {"is", "are", "shall", "must", "can", "may", "als", "as"}  # "Dauerfestigkeit wird als Quotient" is no name


@dataclass(frozen=True)
class Equation:
    element: str
    start: int
    end: int
    result: str | None
    operands: tuple[str, ...]
    provision: str
    node: str | None  # the formula node, when the parser made one
    alone: bool  # the equation stands on its own line (a formula node, or a text element that is only the equation)

    @property
    def target(self) -> str:
        return self.node or self.element


def is_symbol(token: str) -> bool:
    return bool(re.fullmatch(SYMBOL, token)) and token.casefold() not in FUNCTIONS \
        and not (len(token) >= 3 and token.isalpha() and token[1:].islower())


def provision(d: Document, eid: str) -> str:
    """The innermost provision (paragraph, clause, article, section, annex) that contains the element."""
    return next((x for x in [eid, *d.ancestors(eid)] if d.type(x) in PROVISION_TYPES), d.top.get(eid, eid))


def _rhs_end(text: str, i: int) -> int:
    """The end of the right-hand side that starts at i: symbols, numbers, operators and brackets, up to a word or a
    clause boundary. A lowercase word right after an operand, with no operator between ("η = L / (A · N) zu ermitteln"),
    is the sentence going on."""
    j, last, depth = i, i, 0
    while j < len(text):
        ch = text[j]
        if ch in ";:" or (ch in ".," and (j + 1 == len(text) or text[j + 1].isspace())):
            break
        if m := TOKEN.match(text, j):
            if not is_symbol(m.group()) and m.group().casefold() not in FUNCTIONS:
                break
            if j > i and text[last:j].isspace() and re.fullmatch(r"[a-zäöüß]{2,}", m.group()) and m.group() not in FUNCTIONS:
                break
            j = last = m.end()
            continue
        if ch == ")" and depth == 0:
            break
        depth += ch == "("
        depth -= ch == ")"
        if not ch.isspace() and not (ch.isdigit() or ch in "+−-·×*/^√²³_()[].,'′"):
            break
        j += 1
        if not ch.isspace():
            last = j
    return last


def _symbols(text: str) -> tuple[str, ...]:
    """The symbols of an expression; a unit after a number ("360 mm") is none."""
    return tuple(dict.fromkeys(m.group() for m in TOKEN.finditer(text) if is_symbol(m.group())
                               and not (m.group() in UNITS and re.search(r"\d\s*$", text[:m.start()]))))


def equations(d: Document) -> list[Equation]:
    out = []
    for eid in d.order:
        node = eid if d.type(eid) == "formula" else None
        if d.skipped(eid) or d.explanatory(eid) or d.type(eid) == "table" or not (d.text(eid) or node and d.nodes[eid].get("variables")):
            continue
        text = d.text(eid)
        found = []
        matches = list(EQUATION.finditer(text))
        for i, m in enumerate(matches):
            # a formula node holds its equations whole; in running text the expression ends at a word or a clause boundary
            end = (matches[i + 1].start() if i + 1 < len(matches) else len(text)) if node else _rhs_end(text, m.end())
            end = m.end() + len(text[m.end():end].rstrip(" ,;"))
            rhs = text[m.end():end]
            if number := NUMBER_AT_END.search(rhs):
                end -= len(rhs) - number.start()
                rhs = rhs[:number.start()]
            while rhs.count(")") > rhs.count("(") and rhs.endswith(")"):
                rhs, end = rhs[:-1].rstrip(), m.end() + len(rhs[:-1].rstrip())
            operands = tuple(s for s in _symbols(rhs) if s != m.group("lhs"))
            if not operands and not node:
                continue
            if not node and not OPERATOR.search(rhs) and len(operands) < 2:
                continue  # "wenn x = y": a condition, not a formula
            rest = NUMBER_AT_END.sub("", text[end:]).strip(" .;,")
            alone = node is not None or (not text[:m.start()].strip() and not rest)
            sentence = next((text[a:b] for a, b in sentences(text) if a <= m.start() < b), text)
            if not alone and not CALCULATION.search(sentence) and not patterns.LEGEND_CUE.match(text[end:].lstrip(" ,")):
                continue  # an equals sign in a condition or a comparison; "W = m / V where W is …" is a formula
            found.append(Equation(eid, m.start(), end, m.group("lhs"), operands, provision(d, eid), node, alone))
        if node and not found:  # a formula without an equals sign: its symbols are operands
            listed = tuple(str(v.get("symbol") or "").strip() for v in d.nodes[eid].get("variables") or [] if isinstance(v, dict))
            a, b = trimmed(text, 0, len(NUMBER_AT_END.sub("", text)))
            found.append(Equation(eid, a, b, None, tuple(dict.fromkeys([*(s for s in listed if s), *patterns.formula_symbols(text)])),
                                  provision(d, eid), node, True))
        out += found
    return out


def symbols(d: Document, eqs: list[Equation], unit_of: dict[str, str]) -> list[Candidate]:
    """The symbol definitions the equations' surroundings give: results and operands (with c.equation and c.role)."""
    out: list[Candidate] = []
    for eq in eqs:
        operands = _operands(d, eq, unit_of)
        if eq.result and not any(c.role == "result" for c in operands) and (c := _result(d, eq)):
            out.append(c)  # a legend that explains the result too ("σ die Biegefestigkeit") is its one definition
        out += operands
    return out


def _sentence_part(d: Document, eid: str, pos: int) -> Part:
    text = d.text(eid)
    a, b = next(((a, b) for a, b in sentences(text) if a <= pos < b), (0, len(text)))
    return Part(eid, *trimmed(text, a, b))


def _previous_text(d: Document, eid: str) -> str | None:
    return next((x for x in d.preceding_siblings(eid) if d.text(x)), None)


def _name(d: Document, eq: Equation) -> tuple[Part, Part] | None:
    """The quantity the result symbol stands for, named in the equation's sentence or in the lead sentence before an
    equation on its own line: "Die Speicherleistung S wird als …", "The retention ρ shall be calculated …", "Die
    Dauerfestigkeit wird als Quotient D = σ / n angegeben". Where its name is written, and the name with its article."""
    places = [] if eq.alone else [_sentence_part(d, eq.element, eq.start)]
    if eq.alone and (lead := _previous_text(d, eq.element)) is not None:
        text = d.text(lead)
        spans = sentences(text)
        if spans:
            places.append(Part(lead, *trimmed(text, *spans[-1])))
    before = re.compile(NAME_BEFORE.replace("{sym}", re.escape(eq.result or "")))
    for p in places:
        text = d.text(p.element_id)
        sentence = text[p.start:p.end]
        # the name right before the symbol, else the subject of the equation's sentence ("Die Verlustrate ergibt sich aus V = …")
        for m in (before.search(sentence), NAME_SUBJECT.match(sentence) if p.element_id == eq.element else None):
            if m is None:
                continue
            name = m.group("n")
            words = name.split()
            if any(w.casefold() in NOT_A_NAME | NOT_IN_A_NAME for w in words) or (d.lang.startswith("de") and not words[-1][:1].isupper()):
                continue
            return Part(p.element_id, p.start + m.start("n"), p.start + m.end("n")), Part(p.element_id, p.start + m.start("q"), p.start + m.end("q"))
    return None


def _result(d: Document, eq: Equation) -> Candidate | None:
    named = _name(d, eq)
    if named is None:
        return None  # the text does not say what the left side is: no definition, only an equation
    where, quantity = named
    name = d.part_text(where)
    own = Part(eq.node, *trimmed(d.text(eq.node), 0, len(d.text(eq.node)))) if eq.node else _sentence_part(d, eq.element, eq.start)
    if eq.alone and not eq.node:
        own = whole(d, eq.element)
    lead = _sentence_part(d, where.element_id, where.start)
    parts = ([lead] if lead.element_id != own.element_id else []) + [own]
    c = Candidate(eq.result or "", "symbol", eq.element, "dedicated" if eq.alone else "embedded", parts=parts, rules=["formula-result"],
                  unit_id=eq.provision, governs=eq.provision, equation=eq, role="result")
    c.definiens = [quantity]
    c.designations.append((name, "full_form", where))
    c.aliases.append(name)
    return c


def _operands(d: Document, eq: Equation, unit_of: dict[str, str]) -> list[Candidate]:
    out: list[Candidate] = []
    wanted = {*eq.operands, *([eq.result] if eq.result else [])}  # a legend may explain the result too ("where R is …")
    explained: set[str] = set()

    def add(symbol: str, part: Part, definiens: Part | None, rule: str) -> None:
        if symbol in explained or symbol not in wanted:
            return
        explained.add(symbol)
        location = "dedicated" if eq.alone or rule == "formula-legend" else "embedded"
        c = Candidate(symbol, "symbol", part.element_id, location, parts=[part], rules=[rule], unit_id=unit_of.get(part.element_id, eq.provision),
                      governs=eq.provision, equation=eq, role="result" if symbol == eq.result else "operand")
        if definiens is not None:
            c.definiens = [definiens]
        out.append(c)

    # 1. the parser's legend of a formula node
    for v in d.nodes[eq.node].get("variables") or [] if eq.node else []:
        line = v.get("elementId") if isinstance(v, dict) else None
        symbol = str(v.get("symbol") or "").strip() if isinstance(v, dict) else ""
        if symbol and line in d.nodes and d.text(line):
            wanted.add(symbol)
            add(symbol, whole(d, line), None, "formula-legend")
    # 2. a legend after a cue, or a clause "k ist der …", in the equation's sentence and the sentences after it in its element
    elements = [eq.element] + [x for x in _following(d, eq.element)][:1]
    for eid in elements:
        text = d.text(eid)
        for a, b in sentences(text):
            if eid == eq.element and b <= eq.start:
                continue
            sentence = text[a:b]
            starts = [m.end() for m in patterns.LEGEND_CUE.finditer(sentence) if eid != eq.element or a + m.start() >= eq.end]
            starts += [k + 1 for k in [sentence.find(";", max(0, eq.end - a) if eid == eq.element else 0)] if k >= 0]
            if eid != eq.element:
                starts.append(0)
            for at in starts:
                at += len(sentence[at:]) - len(sentence[at:].lstrip())
                for symbol, (x, y) in patterns.legend(sentence, at, wanted):
                    add(symbol, Part(eid, *trimmed(text, a, b)), Part(eid, a + x, a + y), "legend")
    # 3. legend lines without a cue after an equation on its own line ("x die zurückgehaltene Masse;")
    if eq.alone:
        for line in _following(d, eq.element):
            text = d.text(line)
            entries = patterns.legend(text, len(text) - len(text.lstrip()), wanted)
            if not entries and not patterns.LEGEND_CUE_ONLY.match(text):
                break
            for symbol, (x, y) in entries:
                add(symbol, whole(d, line), Part(line, x, y), "legend")
    return out


def _following(d: Document, eid: str) -> list[str]:
    """The text siblings after the element, up to the next formula or a non-text node."""
    return list(takewhile(lambda x: d.type(x) in ("text", "unrecognized") and d.text(x), d.following_siblings(eid)))
