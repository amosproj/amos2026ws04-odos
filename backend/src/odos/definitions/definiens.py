"""The defining expression (definiens) of a definition: the exact words that state its meaning.

A definition's `text` is the source statement it was read from (a list item, a provision with its later sentences, the
clause around a designation). The definiens is the part of it that defines (guideline: the predicate of a definition,
the antecedent of a designation, the explanation of a symbol): it starts after the term and its connector ("bezeichnet",
"ist", "means", ":"), ends with the defining sentence, before the first "; " that opens a new statement (a list
introduced by ":" belongs to it) or before a closing exception or inclusion ("; ausgenommen …", ", excluding …": a
qualification), and never contains requirements of later sentences, notes, the parenthesis "(T)" or a printed sentence
number. Every part is a verbatim range of a Legal JSON element's text.
"""

from __future__ import annotations

import re

from odos.definitions import patterns, semantics
from odos.definitions.structure import BARE_LABEL, LIST_TYPES, Candidate, Document, Part
from odos.definitions.text import ABBREVIATIONS, QUOTES, sentences

# a "; " opens a new statement when its clause (up to its first comma) has a finite verb
FINITE = re.compile(
    r"\b(?:kann|können|muss|müssen|darf|dürfen|soll|sollen|wird|werden|ist|sind|hat|haben|bleibt|bleiben|gilt|gelten|zählt|zählen|"
    r"gehört|gehören|umfasst|umfassen|besteht|bestehen|liegt|liegen|findet|finden|beträgt|betragen|erfolgt|erfolgen|richtet|richten|"
    r"is|are|shall|may|must|will|includes?|does|do|has|have)\b", re.I)
LEAD = " \t,:;–—-"
TAIL = " \t,;.:–—-"
NEW_SUBJECT = re.compile(r"^(?:es|er|sie|dies|diese[rs]?|it|this|they|these)\s+[^\W\d_]", re.I)  # "; es handelt sich um …"
ADVERSATIVE_LEAD = re.compile(r"^(?:aber|jedoch|but)\s+", re.I)
NEGATED = re.compile(r"(?:nicht|not)\b", re.I)  # matched at the start of a predicate
FOCUS = re.compile(r"(?:(?:insbesondere|auch|ferner|außerdem|zudem|also|in\s+particular)\b[\s,:]*)+", re.I)  # matched at a position

DEFINIENS_CONNECTOR = re.compile(r"\s*,?\s*(?:(?:bezeichnet|bezeichnen|bedeutet|bedeuten|ist|sind|means|shall\s+mean|is\s+defined\s+as|are\s+defined\s+as|refers\s+to|"
                       r"denotes|also\s+means|(?:also\s+)?includes?|(?:has|have)(?=\s+the\s+(?:same\s+)?meanings?)|is|are|:|–|—|-(?=\s))\s*)?"
                       # a scope phrase set off by commas after the verb ("means, for the purposes of this Annex, …") is no meaning
                       r"(?:,?\s*(?:for\s+the\s+purposes\s+of|within\s+the\s+meaning\s+of|im\s+Sinne|für\s+(?:die\s+)?Zwecke)\s+"
                       r"(?:this|these|dieser|dieses|des|der)\s+[\w-]+\s*,\s*)?(?:(?:hier|here)\s+)?(?:d\.\s*h\.\s*)?", re.I)
# what the term is said of, between the term and the verb
RESPECT = re.compile(r"\s*,\s*(?:in\s+relation\s+to|in\s+respect\s+of|with\s+respect\s+to|as\s+regards|in\s+Bezug\s+auf|bezogen\s+auf)\s[^,;:]{2,80},"
                     r"(?=\s*(?:means|shall\s+mean|includes?|refers\s+to|denotes|bezeichnet|bedeutet|ist|sind)\b)", re.I)
COPULA = re.compile(r"\b(?:ist|sind|is|are|means)\b,?\s*", re.I)
SYMBOL_CONNECTOR = re.compile(r"\s*(?:\([^)]{1,40}\)\s*)?(?:=|:|–|—|-(?=\s)|\b(?:ist|is|bezeichnet|bezeichnen|means|denotes)\b)?\s*",
                              re.I)
ALIAS = re.compile(r"\s*(?:oder|bzw\.|or|und|and)\s*[„\"“‚‘']\s*[^“”\"‘’]{1,80}?\s*[“”\"‘’']")


def _ends_sentence(text: str) -> bool:
    """The text ends with a full stop (not one of an abbreviation such as "Nr." or "z. B."), "!" or "?"."""
    t = text.rstrip()
    if not t.endswith((".", "!", "?")):
        return False
    token = re.search(r"(\S+)$", t[:-1])
    return not (token and token.group(1).lower().strip("([").rstrip(".").split(".")[-1] in ABBREVIATIONS)


def cut(text: str, a: int, b: int, whole_sentence: bool = False) -> tuple[int, int]:
    """[a, b) up to the end of its first sentence, before the first top-level "; " that opens a new statement and before
    a top-level "; " or ", " after which only exceptions and inclusions follow ("; ausgenommen …", ", including …",
    ", einschließlich A, ausgenommen B"), trimmed (leading connector punctuation, trailing punctuation)."""
    if not whole_sentence:
        spans = sentences(text[a:b])
        if spans:
            b = a + spans[0][1]
    if further := patterns.FURTHER_TERM.search(text, a, b):  # "“hull” means …, and “deck” means …"
        b = further.start()
    depth, k = 0, a
    while k < b:
        ch = text[k]
        depth += ch in "(["
        depth -= ch in ")]"
        if ch in ",;" and depth <= 0:
            rest = text[k + 1:b].lstrip()
            head = re.split(r",\s", rest, maxsplit=1)[0]
            # "; Behörden, die … erhalten, gelten jedoch nicht als …": the finite verb after a fronted subject's relative clause
            fronted = re.search(r",\s+" + FINITE.pattern, rest.split(";")[0], re.I)
            if ch == ";" and rest and (FINITE.search(head) or NEW_SUBJECT.match(rest) or fronted):
                b = k
                break
            if patterns.COMPLEMENT_LEAD.match(rest):  # "…, im Übrigen sind sie T": the other branch, a statement of its own
                b = k
                break
            if rest and _qualifiers_only(rest):
                b = k
                break
        k += 1
    while a < b and text[a] in LEAD:
        a += 1
    if focus := FOCUS.match(text, a, b):
        a = focus.end()
    if NEGATED.match(text, a, b):
        return a, a  # "Zuverlässig ist insbesondere nicht, wer …": says only what the term does not cover (an exclusion)
    while b > a and (text[b - 1] in TAIL or (text[b - 1] in "’”“»\"'" and not any(q in text[a:b - 1] for q in "‘’„“”«»\"'"))):
        b -= 1  # a closing quotation mark with no opening one in the definiens closes the quoted amendment around it
    return a, b


def _qualifiers_only(text: str) -> bool:
    """Whether the text is nothing but exceptions and inclusions: each of its top-level clauses (outside parentheses)
    opens with such a cue ("einschließlich A, ausgenommen B", "einschließlich A, aber ausgenommen B")."""
    depth, first, parts = 0, 0, []
    for k, ch in enumerate(text):
        depth += ch in "(["
        depth -= ch in ")]"
        if ch in ",;" and depth <= 0:
            parts.append(text[first:k])
            first = k + 1
    return all(semantics.QUALIFIER.match(ADVERSATIVE_LEAD.sub("", part.lstrip())) for part in [*parts, text[first:]] if part.strip())


def _view(text: str, a: int, b: int) -> tuple[str, list[int]]:
    """The cleaned sentence text[a:b] (patterns._cleaned) and the element offset of each of its characters."""
    clean, positions = patterns._cleaned(text[a:b])
    return clean, [a + p for p in positions]


RELATIVE_AFTER = re.compile(r"\s*(?:bezeichnet|zu\s+verstehen|verstanden)\s*,\s*(?=(?:(?:in|an|auf|mit|bei|zu|von|aus|für|über|unter|durch)\s+)?"
                            r"(?:dem|der|den|denen|deren|dessen|die|das|welche[mnrs]?)\b)")


def _find_term(clean: str, term: str, start: int = 0) -> re.Match | None:
    words = [re.escape(w) for w in term.split()]
    if not words:
        return None
    return re.compile(r"\s+".join(words), re.I).search(clean, start)


def _after(d: Document, part: Part, offset_in_clean: int, clean: str, positions: list[int], whole_sentence: bool = False) -> Part | None:
    if offset_in_clean >= len(clean):
        return None
    a = positions[offset_in_clean]
    a, b = cut(d.text(part.element_id), a, part.end, whole_sentence)
    return Part(part.element_id, a, b) if b > a else None


def _list_parts(d: Document, c: Candidate, first: Part | None) -> list[Part]:
    """The defining sentence continues into the candidate's later parts in other elements (child items, dash items,
    a closing text) when it has not ended in its own element — it opens a list with ":" or breaks off ("Bauprodukte
    sind", "… Baustelle, die") — up to the part that ends the sentence. The punctuation that joins the list stays."""
    head = c.parts[0]
    text = d.text(head.element_id)
    own = text[head.start:head.end].rstrip()
    single = [first] if first else []
    if head.row is not None or text[head.end:].strip() or _ends_sentence(own):
        return single
    if first is not None and text[first.end:head.start + len(own)].strip(TAIL):
        return single  # the definiens ended inside the head (a new statement after "; ")
    rest: list[Part] = []
    later = [p for p in c.parts[1:] if p.element_id != head.element_id and p.row is None]
    for k, p in enumerate(c.parts[1:]):
        if p.element_id == head.element_id or p.row is not None:
            break
        if d.type(p.element_id) not in LIST_TYPES and any(d.type(q.element_id) in LIST_TYPES for q in later[k + 1:]):
            continue  # a loose line between the items (a footnote such as "1 ggf. nach Landesrecht") is no part of the sentence
        spans = sentences(d.part_text(p))
        if len(spans) > 1:  # the sentence ends inside this part
            rest.append(Part(p.element_id, p.start, p.start + spans[0][1]))
            break
        rest.append(p)
        if _ends_sentence(d.part_text(p)):
            break
    if not rest:
        return single
    last = rest[-1]
    lt = d.text(last.element_id)
    b = last.end
    while b > last.start and lt[b - 1] in TAIL:
        b -= 1
    rest[-1] = Part(last.element_id, last.start, b)
    if first is not None:
        first = Part(first.element_id, first.start, head.start + len(own))
    return ([first] if first else []) + [r for r in rest if r.end > r.start]


def _abbreviation_line(line: str, term: str) -> bool:
    return " " not in line and patterns.looks_abbreviated(line) and len(line) > 1 and patterns.abbreviates(line, term)


DESIGNATION_AFTER_TERM = re.compile(r"\s*\((?:im\s+Folgenden|nachstehend|nachfolgend|hereinafter|hereafter)\s+(?:als\s+|referred\s+to\s+as\s+|called\s+)?"
                                    r"[„\"“‚‘'](?P<a>[^“”\"'‘’„]{1,60})[“”\"‘’']\s*(?:genannt|bezeichnet)?\)")
ENTRY_NOTE = re.compile(r"^\s*(?:Anmerkung|Note|NOTE|Hinweis|BEISPIEL|Beispiel|EXAMPLE|Example|ANMERKUNG)\b")


def _short_line(line: str) -> bool:
    return 0 < len(line.split()) <= 3 and not re.search(r"[.,;:()=]", line)


def _entry_designation(line: str, following: str) -> str | None:
    """The type of an admitted term or symbol standing on its own line between a term entry's title and its definition
    (terminology entries: term, admitted terms, symbol, definition): "w" before "distance between …" is a symbol,
    "Probekörper" before "aus … herausgeschnittenes Teilstück …" a synonym. A line with sentence punctuation or an
    article, or one followed by a note or a sentence about the term instead of a definition, is the definition itself."""
    if not _short_line(line) or len(following.split()) < 4 or ENTRY_NOTE.match(following) or patterns.statement(following):
        return None
    if re.match(rf"(?:{patterns.DE_DETERMINER}|the|a|an)\b", line, re.I):
        return None
    if re.fullmatch(r"[A-Za-zα-ωΑ-Ω][A-Za-z0-9α-ω′'_,]{0,3}", line) and not line.isalpha() or len(line) <= 2:
        return "symbol"
    return "synonym" if line[0].isalpha() else None


FOREIGN_TERM = re.compile(r"\(?\s*(?:de|en|fr|it|es|nl|pl)\s*:\s*(?P<t>[^():;]{2,80}?)\s*\)?")


def _designation_line(d: Document, c: Candidate) -> tuple[str, str | None, Part] | None:
    """The designation that the first line of a term entry gives (text, type, where), when the definition follows it."""
    head = c.parts[0]
    text = d.text(head.element_id)
    line = text[head.start:head.end].strip()
    a = text.index(line, head.start)
    if _abbreviation_line(line, c.term):
        return line, "abbreviation", Part(head.element_id, a, a + len(line))
    if d.type(head.element_id) != "text" or d.type(c.parts[1].element_id) != "text":
        return None
    if m := FOREIGN_TERM.fullmatch(line):
        return m.group("t"), None, Part(head.element_id, a + m.start("t"), a + m.end("t"))
    # the line after it, and after further designations ("electric thruster / BT / thruster that …")
    following = next((t for p in c.parts[1:] if not FOREIGN_TERM.fullmatch(t := d.part_text(p).strip()) and not _short_line(t)), "")
    kind = _entry_designation(line, following)
    if kind == "synonym" and patterns.looks_abbreviated(line):
        kind = "abbreviation"  # of its name in another language
    return (line, kind, Part(head.element_id, a, a + len(line))) if kind else None


def compute(d: Document, c: Candidate) -> None:
    """Sets c.definiens (and, for "X (T) sind …" or a quoted term with "(XY)", c.designations)."""
    if c.definiens is not None or not c.parts:
        return
    rule = c.rules[0] if c.rules else ""
    head = c.parts[0]
    if head.row is not None:  # a symbol table row: its meaning cell
        row = d.nodes[head.element_id]["rows"][head.row]
        c.definiens = [Part(head.element_id, 0, 0, head.row, 1)] if len(row) > 1 and str(row[1]).strip() else []
        return
    text = d.text(head.element_id)
    clean, positions = _view(text, head.start, head.end)
    found: Part | None = None
    if c.kind == "symbol":
        symbol = re.escape(c.term).replace(r"\ ", r"\s?")
        m = re.match(symbol, clean) if rule != "formula-legend" else None
        start = m.end() if m else 0
        if rule == "formula-legend":  # "σ = Biegespannung", "σ (in N/mm²) – Spannung", "R is the retention ratio", "where m the mass"
            lead = re.match(rf"\s*(?:(?:where|wherein|with|wobei|mit|dabei\s+(?:ist|sind)|hierin\s+(?:ist|sind))\s+)?{symbol}(?![\w′'])", clean, re.I)
            eq = re.search(r"[=:–—]", clean)
            between = clean[lead.end():eq.start()] if lead and eq and eq.start() >= lead.end() else None
            if eq and (lead is None or (between is not None and len(between) <= 25
                                        and not re.search(r"\b(?:is|are|ist|sind|the|die|der|das|ein|eine|a|an)\b", between, re.I))):
                start = eq.end()
            elif lead:
                start = lead.end()
        n = SYMBOL_CONNECTOR.match(clean, start)
        found = _after(d, head, n.end() if n else start, clean, positions)
        c.definiens = _list_parts(d, c, found)
        return
    if c.kind == "term_entry":
        # an abbreviation on its own line after the term ("reverberation time / RT / time required …") designates it
        # and so do an admitted term, a symbol and the term in another language ("(en: holding device)")
        while len(c.parts) > 1 and head.row is None and (line := _designation_line(d, c)):
            c.designations.append(line)
            c.parts = c.parts[1:]
            head = c.parts[0]
            text = d.text(head.element_id)
        found = Part(head.element_id, *cut(text, head.start, head.end))
        c.definiens = [found] if found.end > found.start else []
        return
    quoted = re.search(patterns.QUOTED_TERM, clean) if rule in ("means", "quoted-bezeichnet") else None
    if rule in ("quoted-term", "article-quoted-term", "ausdruck") or quoted:  # "‘X’ (XY) means …" as "„X“ (XY) …"
        m = quoted or re.search(patterns.QUOTED_TERM, clean)
        if rule == "ausdruck":
            m = re.search(r"\bbezeichnet\s+der\s+Ausdruck\s+" + patterns.QUOTED_TERM, clean) or m
        if m is None:
            c.definiens = []
            return
        k = m.end()
        if alias := ALIAS.match(clean, k):
            k = alias.end()
        abbr = re.match(r"\s*\((?P<a>[^()]{1,12})\)", clean[k:])
        before_connector = abbr is not None and " " not in abbr.group("a").strip() and \
            re.match(r"\s*(?:means|shall\s+mean|bezeichnet|bezeichnen|ist|sind|is|are)\b|\s*[:–—]", clean[k + abbr.end():], re.I)
        if abbr and (patterns.looks_abbreviated(abbr.group("a")) or before_connector):  # "‘maximum collection rate’ (Rmax) means"
            g = k + abbr.start("a")
            c.designations.append((abbr.group("a"), None, Part(head.element_id, positions[g], positions[g + len(abbr.group("a")) - 1] + 1)))
            k += abbr.end()
        # "„X“ (im Folgenden „Y“) eine Stelle, die …": the designation introduced right after the term is not its meaning
        if later := DESIGNATION_AFTER_TERM.match(clean, k):
            g = later.start("a")
            c.designations.append((later.group("a"), None, Part(head.element_id, positions[g], positions[later.end("a") - 1] + 1)))
            k = later.end()
        if respect := RESPECT.match(clean, k):  # "“master”, in relation to a vessel, means …"
            k = respect.end()
        k = connector.end() if (connector := DEFINIENS_CONNECTOR.match(clean, k)) else k
        found = _after(d, head, k, clean, positions)
        c.definiens = _list_parts(d, c, found)
        return
    if rule in ("label", "bare-label"):
        k = clean.find(":") + 1 if rule == "label" else (m.start("d") if (m := BARE_LABEL.match(clean)) else 0)
        found = _after(d, head, k, clean, positions) if k > 0 else None
        c.definiens = _list_parts(d, c, found)
        return
    if c.antecedent is not None:  # "Andernfalls gelten sie als T": the pronoun stands for what the deeming before it names
        compute(d, c.antecedent)
        c.definiens = list(c.antecedent.definiens or [])
        c.parts = [*c.definiens, *c.parts]
        return
    if c.after is not None:  # the pattern that found the definition settled where its meaning starts
        a, b = cut(text, c.after, head.end)
        c.definiens = _list_parts(d, c, Part(head.element_id, a, b) if b > a else None)
        return
    end = _connector_end(rule, clean, c)
    if end is None:
        c.definiens = []
        return
    if isinstance(end, tuple):  # an expression before the connector ("… werden … als „X“ bezeichnet", "Y gilt als X")
        a, b = cut(clean, end[0], end[1], whole_sentence=True)
        c.definiens = [Part(head.element_id, positions[a], positions[b - 1] + 1)] if b > a else []
        if c.definiens and rule in ("als-wird-bezeichnet", "unter-zu-verstehen", "unter-versteht-man") and (rel := RELATIVE_AFTER.match(clean, end[1])):
            # "Als ‚Lastträger' wird der Teil des Aufzugs bezeichnet, in dem …", "Unter X ist jede Füllung zu verstehen,
            # die …": the relative clause after the verb is part of it
            ra, rb = cut(clean, rel.end(), len(clean))
            if rb > ra:
                c.definiens.append(Part(head.element_id, positions[ra], positions[rb - 1] + 1))
        return
    found = _after(d, head, end, clean, positions)
    c.definiens = _list_parts(d, c, found)
    if rule == "copula-designated" and (open_ := clean.find("(")) > 0:
        a, b = patterns.trimmed_span(clean, 0, open_)
        x = re.sub(r"^(?:Die|Der|Das|Ein|Eine|The|A|An)\s+", "", clean[a:b])
        a = b - len(x)
        if b > a:
            c.designations.append((clean[a:b], "full_form", Part(head.element_id, positions[a], positions[b - 1] + 1)))


def _deemed_after_term(clean: str, c: Candidate, verb: re.Match) -> int | None:
    """"(2) Im Sinne dieser Richtlinie gilt als ‚Aufzug' ein Hebezeug, …": nothing but a scope lead (or a number) before
    the verb, so what is deemed follows the term."""
    lead = rf"[\W\d]*(?:(?:{patterns.SCOPE_LEAD_DE}|(?:In|Für)\s+(?:diesem|dieser|diesen)\s+\w+)\s*)?"
    if not re.fullmatch(lead, clean[:verb.start()]):
        return None
    term = _find_term(clean, c.term, verb.end())
    if not term:
        return None
    k = term.end()
    while k < len(clean) and (clean[k] in QUOTES or clean[k].isspace()):
        k += 1
    return k if re.match(patterns.DE_DETERMINER, clean[k:]) else None


def _connector_end(rule: str, clean: str, c: Candidate) -> int | tuple[int, int] | None:
    """Where the definiens starts in the cleaned defining sentence (or its range, for forms where it precedes the term)."""
    term = _find_term(clean, c.term) or (_find_term(clean, c.citation) if c.citation else None)
    after = term.end() if term else 0
    if rule in patterns.COPULA_RULES:
        k = after
        if rule == "copula-designated":
            k = clean.find(")", after) + 1 if clean.find(")", after) >= 0 else after
        m = COPULA.search(clean, k)
        if m and (deictic := re.match(r"(?:hier|here)\b[\s,:]*", clean[m.end():], re.I)):  # "Die Ruhezeit ist hier die Zeit …"
            return m.end() + deictic.end()
        return m.end() if m else None
    if rule == "ist-wer":
        m = re.search(r"\b(?:ist|sind),?\s*(?=wer\b)", clean)
        return m.end() if m else None
    if rule == "umfasst":
        m = re.search(r"\b(?:umfasst|umfassen|includes?|comprises?)\b\s*", clean)
        return m.end() if m else None
    if rule == "extension":
        m = re.search(r"\bgehören\b\s*", clean)
        return m.end() if m else None
    if rule == "unter-versteht-man":
        if m := re.search(r"\bversteht\s+man\s+", clean):
            return m.end()
        if m := re.search(r"\b(?:wird|werden)\s+(?P<x>.+?)\s+verstanden\b", clean):
            return m.span("x")
        return None
    if rule == "unter-zu-verstehen":
        m = re.search(r"\b(?:ist|sind)\s+(?P<x>.+?)\s+zu\s+verstehen\b", clean)
        return m.span("x") if m else None
    if rule == "understood-as":
        m = re.search(r"\b(?:understood\s+(?:as|to\s+mean)|construed\s+as)\s+", clean, re.I)
        return m.end() if m else None
    if rule in ("quoted-bezeichnet", "means"):
        m = re.search(r"\b(?:also\s+)?(?:means|shall\s+mean|is\s+defined\s+as|refers\s+to|denotes|bezeichnet|bezeichnen|bedeutet|bedeuten)\b\s*",
                      clean[after:], re.I)
        return after + m.end() if m else None
    if rule == "bezeichnet-enum":
        q = re.search(r"[„\"]" + re.escape(c.term) + r"[“\"”]\s*", clean)
        if not q:
            return None
        nxt = re.search(r"(?:,|\s(?:und|oder|sowie|and|or))\s*[„\"]", clean[q.end():])
        return (q.end(), q.end() + nxt.start()) if nxt else q.end()
    if rule in ("als-bezeichnet", "als-wird-bezeichnet"):
        q = re.search(r"\b(?:zusammen\s+)?[Aa]ls\s+(?:[„\"‚‘“']|,(?=\w))", clean)  # ",X'": a low quote read as a comma
        if not q:
            return None
        verb = None
        for verb in re.finditer(r"\b(?:werden|wird)\b\s*", clean[:q.start()]):
            pass
        if rule == "als-wird-bezeichnet":
            m = re.search(r"\b(?:wird|werden)\s+(?P<x>.+?)\s+bezeichnet\b", clean)
            return m.span("x") if m else None
        return (verb.end() if verb else 0, q.start())
    if rule == "gilt-als":
        m = re.search(r"\b(?:gilt|gelten)\s+als\b", clean)
        if m and (behind := _deemed_after_term(clean, c, m)) is not None:
            return behind
        return (0, m.start()) if m else None
    if rule == "deeming":
        if m := re.match(r"^Als\s+.+?\b(?:gilt|gelten)\b\s*(?:auch\s+)?", clean):
            return m.end()
        m = re.search(r"\b(?:gilt|gelten)\b", clean)
        if not m:
            return None
        if (behind := _deemed_after_term(clean, c, m)) is not None:
            return behind
        inverted = re.match(r"\s*(?P<x>[^,;]+?)\s+(?:auch\s+)?als\b", clean[m.end():])
        if re.fullmatch(r"\s*[A-ZÄÖÜ][a-zäöüß]+\s*", clean[:m.start()]) and inverted:
            # one word before the verb, the subject after it: a fronted adverb ("Andernfalls gelten sie als …")
            x = inverted.group("x")
            if re.fullmatch(r"(?:sie|er|es|diese|dieser|dieses|solche)", x, re.I):
                return None  # a pronoun: what is deemed was named in an earlier sentence
            if re.match(r"(?:die|der|das|den|alle|jede[rs]?|ein|eine)\s", x, re.I):
                return m.end() + inverted.start("x"), m.end() + inverted.end("x")
        return 0, m.start()
    m = COPULA.search(clean, after)
    return m.end() if m else None
