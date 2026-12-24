"""Deterministic validation of definition candidates: what each one is (category), whether its text states the meaning
by itself (status `confirmed`) or has to be interpreted (`ambiguous`, with reasons), and which candidates are not
definitions at all. Rejected candidates are not dropped silently: they are returned as diagnostics with a reason code.

Nothing here is a score: every decision is a named rule over the text and the document structure, recorded as a reason.
The checks follow the quality guideline: a designation designates its antecedent noun phrase (or, ambiguously, its
clause); a parenthesis is an abbreviation, symbol, synonym or short form when its form says so; a copula sentence is not
a definition when it is a stative passive ("sind … beigefügt"), assigns a status to the same kind of thing ("Beamte … sind
Beamte des Bundes"), names a role holder ("ist die oder der …") or has coordinated definite subjects.
"""

from __future__ import annotations

import re
from collections import defaultdict
from typing import NamedTuple

from odos.definitions import definiens, forms, patterns
from odos.definitions.structure import Candidate, Document, Part
from odos.definitions.text import clean_term, folded_letters, normalize_term, same_term, sentences, stem, without_soft_hyphens

OPERATOR = r"[·×*/=<>≤≥+−]"
COMPARISON = (r"(?:größer\s+als|kleiner\s+als|mehr\s+als|weniger\s+als|höchstens|mindestens|bis\s+zu|über|unter|above|below|"
              r"greater\s+than|less\s+than|exceeding|not\s+exceeding|at\s+least|at\s+most|up\s+to)")
SYMBOL_TOKEN = r"[A-Za-zÄÖÜäöüα-ωΑ-Ω][\w/]{0,5}"
AMENDING = re.compile(r"\b(?:eingefügt|angefügt|ersetzt|gefasst|erhält\s+folgende\s+Fassung|wie\s+folgt\s+geändert|inserted|replaced|added|"
                      r"amended\s+as\s+follows|substituted)\b[^„“\"‘]{0,80}[„“\"‘]")
AMENDING_INTRO = re.compile(r"\b(?:eingefügt|angefügt|ersetzt|gefasst|Fassung|geändert|inserted|replaced|added|amended|substituted)\b")
CONDITION = re.compile(r"\b(?:wenn|sofern|soweit|falls|if|where|when|provided)\b", re.I)
GENDER_PAIR = re.compile(r"^(?:die\s+oder\s+der|der\s+oder\s+die)\b", re.I)
COORDINATED_SUBJECT = re.compile(r"\s(?:und|sowie|and)\s+(?:die|der|das|the)\s", re.I)
BARE_PARTICIPLE = re.compile(r"^(?:ge[a-zäöüß]{2,}(?:t|en)|[a-zäöüß]{2,}(?:ge|ver|be|er|ent|zer)?[a-zäöüß]*iert|[a-zäöüß]{2,}ge[a-zäöüß]{2,}t)$")
EN_PASSIVE = re.compile(r"^(?:[a-z]+ed|[a-z]+en|made|kept|held|set|put|laid|sent|built|given|shown)(?:\s+(?:to|with|by|in|on|at|from|for|into|under)\b|\s*[.;,]?$)")
NAME_ABBREVIATION = re.compile(r"\(\s*[A-ZÄÖÜ]{2,}[A-Za-zÄÖÜ]*\s*\)")
RELATIVE = re.compile(r",\s+(?:(?:an|auf|aus|bei|für|in|mit|nach|von|zu)\s+)?(?:der|die|das|dem|den|deren|dessen|denen|welche[mnrs]?|who|which|"
                      r"whose|that)\b", re.I)
# "ist der erste und wichtigste Schritt …", "is an integral part of …", "ist Teil der …", "ist das sparsamste Verfahren, weil …":
# says how important or good the subject is or what it belongs to, not what it is
EVALUATION = re.compile(
    r"^(?:der|die|das|ein|eine|the|an?)\s+(?:(?:erste[rs]?|letzte[rs]?|wichtig\w*|wesentlich\w*|zentral\w*|entscheidend\w*|integral\w*|notwendig\w*|"
    r"grundlegend\w*|first|last|most|important|essential|key|central|crucial|integral|necessary|fundamental)\s+(?:(?:und|and)\s+)?)+"
    r"(?:Schritt|Bestandteil|Teil|Voraussetzung|Grundlage|Faktor|Aspekt|Element|Merkmal|Bedingung|"
    r"step|part|component|prerequisite|basis|factor|aspect|element|feature|condition)\b|"
    r"^(?:(?:ein|eine|der|die|das|a|the)\s+)?(?:Teil|Bestandteil|\w*voraussetzung|part|prerequisite)\s+(?:der|des|dieser|dieses|einer|eines|von|vom|für|of|for)\b|"
    r"^(?=[^,]*,\s+(?:weil|da|because|since)\b)", re.I)
# "shall be deemed to be withdrawn if …", "gilt als zurückgenommen, wenn …": the fiction that something was done
LEGAL_FICTION = re.compile(r"\bdeemed\s+(?:to\s+(?:be|have\s+been)\s+)?[a-z]+(?:ed|en|wn)\b|\bals\s+(?:[a-zäöüß]*ge|er|ver)[a-zäöüß]{2,}(?:t|en)\b")
WORDS = re.compile(r"[^\W\d_][\w-]*")
QUOTED_RULES = {"article-quoted-term", "quoted-term", "quoted-bezeichnet", "means"}
# "ein Schwebepunkt mit fester Bauwerksbindung": an indefinite genus with words that tell it apart (a differentia)
GENUS_WITH_DIFFERENTIA = re.compile(r"^(?:ein|eine|einen|an?)\s+(?:[a-zäöüß][\w-]*\s+)?[\w-]+\s+\S", re.I)


class Diagnostic(NamedTuple):
    term: str
    reason: str
    rule: str
    part: Part


def quantity_symbols(d: Document) -> set[str]:
    """Short tokens the document uses as quantities: next to an arithmetic operator, before a comparison with a number
    ("DN größer als 25"), or a formula variable."""
    out: set[str] = set()
    for eid in d.order:
        text = without_soft_hyphens(d.text(eid))
        out.update(re.findall(rf"(?<![\w/]){SYMBOL_TOKEN}(?=\s*{OPERATOR})", text))
        out.update(m.group(1) for m in re.finditer(rf"{OPERATOR}\s*({SYMBOL_TOKEN})(?![\w/])", text))
        out.update(m.group(1) for m in re.finditer(rf"(?<![\w/])({SYMBOL_TOKEN})\s+{COMPARISON}\s+\d", text))
        for v in d.nodes[eid].get("variables") or []:
            if isinstance(v, dict) and v.get("symbol"):
                out.add(str(v["symbol"]).strip())
    return out


def appositive(d: Document, x: str, full: str) -> bool:
    """The short form stands without brackets right after the last word of its full form somewhere in the document
    ("… zulässige Temperatur TS über …"): it is written as the symbol of a quantity."""
    words = clean_term(full).split()
    if not words or not re.fullmatch(r"[A-Z][A-Za-z]{0,3}", x):
        return False
    pattern = re.compile(rf"\b{re.escape(words[-1])}\s+{re.escape(x)}(?![\w(])")
    return any(pattern.search(without_soft_hyphens(d.text(eid))) for eid in d.order)


def short_form_type(x: str, full: str, symbols: set[str], d: Document | None = None) -> str | None:
    if len(x) == 1 or x in symbols or (d is not None and appositive(d, x, full)):
        return "symbol"
    if patterns.abbreviates(x, full) or patterns.looks_abbreviated(x):
        return "abbreviation"
    return None


ALSO = re.compile(r"\b(?:also|auch)\s*$|\b(?:also|auch)\s+(?:means|includes?|bezeichnet|bezeichnen|umfasst|umfassen)\s*$", re.I)


def base_category(d: Document, c: Candidate) -> str:
    rule = c.rules[0] if c.rules else ""
    if c.kind == "symbol":
        return "symbol"
    if rule == "term-then-definition":  # "Hochhäuser (Gebäude mit einer Höhe …)": the parenthesis defines the term
        return "definition"
    if c.kind == "parenthetical" or rule == "hereinafter":
        return "designation"
    if c.kind == "deeming" or {"deeming", "extension"} & set(c.flags) or rule in ("deeming", "extension", "gilt-als"):
        return "supplementary"
    head = c.parts[0] if c.parts else None
    first = c.definiens[0] if c.definiens else None
    if head is not None and first is not None and first.element_id == head.element_id and first.row is None and head.row is None:
        connector = d.text(head.element_id)[head.start:first.start]
        if ALSO.search(re.sub(r"[\s:,–—-]+$", "", connector)):  # "‘operator’ also means …", "X ist auch …"
            return "supplementary"
    return "definition"


def _text(d: Document, parts: list[Part] | None) -> str:
    return " ".join(d.part_text(p) for p in parts or [])


def _head(words: str) -> str:
    """The first noun of a German phrase (else its first word): its head for a same-head comparison."""
    ws = [w.strip(",;:.()„“\"") for w in words.split()]
    ws = [w for w in ws if w and w.casefold() not in patterns.DETERMINERS]
    return next((w for w in ws if w[:1].isupper()), ws[0] if ws else "")


def _source_sentence(d: Document, c: Candidate) -> str:
    if not c.parts:
        return ""
    p = c.parts[0]
    return d.text(p.element_id)[p.start:p.end] if p.row is None else ""


def _copula_rejection(d: Document, c: Candidate) -> str | None:
    """Copula sentences that are statements, not definitions."""
    dfn = without_soft_hyphens(_text(d, c.definiens)).strip()
    if not dfn:
        return None
    if GENDER_PAIR.match(dfn):
        return "role_assignment"
    main = re.split(r",\s", dfn, maxsplit=1)[0].strip(" .;:")
    last = main.split()[-1] if main.split() else ""
    if d.lang.startswith("de") and BARE_PARTICIPLE.match(last) and not CONDITION.search(main):
        return "stative_passive"
    if d.lang.startswith("en") and EN_PASSIVE.match(dfn):
        return "stative_passive"
    if EVALUATION.match(dfn) and not RELATIVE.search(dfn):
        return "evaluation"
    sentence = without_soft_hyphens(_source_sentence(d, c))
    k = sentence.find(dfn[:20]) if dfn else -1
    subject = sentence[:k] if k > 0 else ""
    if COORDINATED_SUBJECT.search(" " + subject):
        return "coordinated_subjects"
    # "Beamtinnen und Beamten der … sind Beamtinnen und Beamte des Bundes": a modified term put into another group of the
    # same kind. Not a status rule: a bare term ("Anlagen sind bauliche Anlagen und …"), a quoted term, or a genus with
    # a differentia ("eine Maschine, deren …", "ein Schwebepunkt mit fester Bauwerksbindung").
    term_head, dfn_head = _head(c.term), _head(dfn)
    if term_head and dfn_head and stem(term_head) == stem(dfn_head) and not CONDITION.search(dfn) and term_head[:1].isupper() \
            and len(c.term.split()) > 1 and (c.rules[0] if c.rules else "") not in QUOTED_RULES and not RELATIVE.search(dfn) \
            and not GENUS_WITH_DIFFERENTIA.match(main):
        return "status_rule"
    return None


def _renames(d: Document, c: Candidate, o: Candidate) -> Part | None:
    """"T ist das Institut für Schwebetechnik (Y)": the designation Y names all that the definition of T says T is (its
    defining expression is that phrase with "(Y)"), so Y is another name of what T names. Where Y is written."""
    if not c.definiens or not o.definiens or len(c.definiens) != 1 or len(o.definiens) != 1:
        return None
    x, y = c.definiens[0], o.definiens[0]
    if x.element_id != y.element_id or x.row is not None or y.row is not None or not y.start <= x.start < x.end <= y.end:
        return None
    text = d.text(x.element_id)
    k = text.find(c.term, x.end, y.end)
    article = re.fullmatch(r"(?:(?:der|die|das|den|dem|eine?[nmrs]?|the|an?)\s+)?", text[y.start:x.start], re.I)
    return Part(x.element_id, k, k + len(c.term)) if article and k >= 0 and re.fullmatch(r"\s*\([^()]*\)\s*", text[x.end:y.end]) else None


def _in_amending_text(d: Document, c: Candidate) -> bool:
    """The definition stands inside quoted text that a provision inserts into another act ("… folgender Satz eingefügt:
    „…“", "the following point is inserted: ‘…’"), in its own element or after an amending introduction in its parent."""
    if not c.parts or c.parts[0].row is not None:
        return False
    p = c.parts[0]
    text = d.text(p.element_id)
    if (m := AMENDING.search(text, 0, p.start + 2)) and m.end() <= p.start + 2:
        return True
    parent = d.parent.get(p.element_id)
    intro = d.text(parent) if parent else ""
    if not (parent and intro.rstrip().endswith(":") and AMENDING_INTRO.search(intro)):
        return False
    # the quoted text may run over several elements ("(2) … „Aufzug“ …" … "Als ‚Lastträger‘ wird …" … "… Fahrsteige.“")
    inside = False
    for sibling in d.children.get(parent, []):
        t = d.text(sibling)
        if not inside and re.match(r"\s*[„“\"‘]", t):
            inside = True
        if sibling == p.element_id:
            return inside
        if inside and re.search(r"[“\"’”]\s*[.;]?\s*$", t):
            inside = False
    return False


def _listed_abbreviation(d: Document, c: Candidate, symbols: set[str]) -> str | None:
    """The full form, when a symbol-list entry is an abbreviation: a token of letters with at least two capitals, not used
    as a quantity in the document, whose explanation is a short phrase without a unit that it abbreviates."""
    if (c.rules[:1] or [""])[0] not in ("symbol-line", "symbol-table") or not c.definiens:
        return None
    x = c.term
    explanation = clean_term(without_soft_hyphens(_text(d, c.definiens))).strip(" .;,")
    if not re.fullmatch(r"[A-ZÄÖÜ][A-Za-zÄÖÜäöü-]{1,7}", x) or sum(ch.isupper() for ch in x) < 2 or x in symbols:
        return None
    if len(explanation.split()) > 6 or re.search(r",\s*in\s+\S+$|\bin\s+(?:[a-zµ]{1,3}|Prozent|percent)\b", explanation):
        return None
    return explanation if patterns.abbreviates(x, explanation) else None


def validate(d: Document, candidates: list[Candidate]) -> tuple[list[Candidate], list[Diagnostic]]:
    symbols = quantity_symbols(d)
    diagnostics: list[Diagnostic] = []
    for c in candidates:
        definiens.compute(d, c)
        c.category = base_category(d, c)
        full = c.term
        c.designations = [(x, t or short_form_type(x, full, symbols, d), p) for x, t, p in c.designations]

    listed: list[Candidate] = []
    for c in candidates:
        if c.category == "symbol" and (full_form := _listed_abbreviation(d, c, symbols)):
            # "KSP Klangspeicherprüfung" in a list of symbols and abbreviations: an abbreviation, not a quantity
            short = c.term
            c.category, c.term = "alias", full_form
            c.designations.append((short, "abbreviation", None))
            c.aliases.append(short)
            listed.append(c)
    defined = {normalize_term(c.term) for c in candidates if c.category == "definition"}
    by_anchor: dict[str, list[Candidate]] = defaultdict(list)
    for c in candidates:
        by_anchor[c.anchor].append(c)
    preceding, annotated = _preceding_words(d), _annotated_parentheses(d)
    has_entries = any(d.type(e) == "definition" for e in d.order)
    rejected: set[int] = set()

    def reject(c: Candidate, reason: str) -> None:
        rejected.add(id(c))
        diagnostics.append(Diagnostic(c.term, reason, c.rules[0] if c.rules else "", c.parts[0] if c.parts else Part(c.anchor, 0, 0)))

    for c in candidates:
        rule = c.rules[0] if c.rules else ""
        if c in listed and (owner := next((o for o in candidates if o.category == "definition" and _same_words(o.term, c.term)), None)):
            if c.aliases[0] not in {x for x, _, _ in owner.designations} | set(owner.aliases):
                owner.designations.append((c.aliases[0], "abbreviation", None))  # the list of abbreviations repeats a defined term
            reject(c, "designation_of_other")
            continue
        siblings = [o for o in by_anchor[c.anchor] if o is not c]
        if c.category == "designation":
            phrase = without_soft_hyphens(_text(d, c.definiens)).strip()
            key = normalize_term(c.term)
            if c.negated:
                reject(c, "negated_antecedent")
                continue
            if any(f"({key})" in normalize_term(o.term) for o in siblings):
                reject(c, "part_of_term")
                continue
            if rule == "klammer" and (len(preceding.get(key, set())) > 1 or key in annotated):
                reject(c, "variant_qualifier")
                continue
            if rule == "klammer" and len(phrase.split()) == 1 and len(c.term.split()) > 2:
                reject(c, "gloss")  # "vom Flugloch (vordere Öffnung der Beute)": the longer words explain the shorter one
                continue
            if rule == "klammer" and has_entries and not _introduced(d, c):
                reject(c, "gloss")
                continue
            if rule == "abbreviation" and (defining := next((o for o in candidates if o.category == "definition" and _same_words(o.term, phrase)), None)):
                if c.term.rstrip("s") not in {x.rstrip("s") for x, _, _ in defining.designations}:
                    defining.designations.append((c.term, "abbreviation", None))  # a short form of a term the document defines
                reject(c, "designation_of_other")
                continue
            if rule == "klammer" and NAME_ABBREVIATION.search(_source_sentence(d, c)) and re.fullmatch(r"[A-ZÄÖÜ][a-zäöüß]{1,9}", c.term):
                reject(c, "abbreviation_of_name")
                continue
            owner = next((o for o in siblings if o.kind == "symbol" and normalize_term(o.term).replace(" ", "") == normalize_term(phrase).replace(" ", "")), None)
            if owner is not None:
                owner.designations.append((c.term, None, None))
                reject(c, "name_of_symbol")
                continue
            if any(key in {normalize_term(x) for x, _, _ in o.designations} | {normalize_term(o.term)} for o in siblings
                   if o.category != "designation" or o.kind != "parenthetical"):
                reject(c, "designation_of_other")
                continue
            if (owner := next((o for o in siblings if o.category == "definition" and (where := _renames(d, c, o))), None)) is not None:
                owner.designations.append((c.term, None, where))  # one entity: a further designation of the defined term
                reject(c, "designation_of_other")
                continue
            if not phrase:
                reject(c, "no_antecedent")
                continue
            if c.designates == "clause":
                c.status, c.reasons = "ambiguous", c.reasons + ["clause_designation"]
                continue
            if "elliptical_antecedent" in c.reasons:
                c.status = "ambiguous"
                continue
            if normalize_term(phrase) == key:
                c.status, c.reasons = "ambiguous", c.reasons + ["tautological_designation"]
                continue
            alias = "abbreviation" if rule == "abbreviation" else patterns.designation_type(c.term, phrase)
            if rule in ("quoted-designation", "hereinafter", "im-folgenden") and alias != "abbreviation":
                alias = None  # "(hereinafter ‘the Board’)", "(‘T’)": the introducing form makes a designation, not a mere short form
            if alias is None and normalize_term(phrase) in defined and len(c.term.split()) == len(phrase.split()) == 1 \
                    and stem(c.term) != stem(phrase):
                alias = "synonym"  # "The absorber (‘panel’) …": another name for a term the document defines
            if alias:
                short = c.term
                c.category, c.term = "alias", clean_term(re.sub(r"^(?:die\s+oder\s+der|der\s+oder\s+die)\s+", "", phrase, flags=re.I))
                c.designations.append((short, alias, None))
                c.aliases.append(short)
                continue
            if len(c.term) == 1 or c.term in symbols:
                c.category = "symbol"
            elif c.kind == "parenthetical" and any(o is not c and o.category in ("definition", "designation") and same_term(o.term, phrase) for o in candidates) \
                    and stem(c.term.split()[-1]) != stem(phrase.split()[-1]):
                # "… are specified in the loan agreement (“environmental limits”)": the words before the bracket are a term with
                # its own definition, so the new name stands for what the clause says
                head = c.definiens[0] if c.definiens else None
                sentence = next((x for x in sentences(d.text(head.element_id)) if x[0] <= head.start < x[1]), None) if head and head.row is None else None
                if head and sentence:
                    c.definiens = [Part(head.element_id, sentence[0], head.end)]
                c.status, c.reasons = "ambiguous", c.reasons + ["clause_designation"]
            continue
        if rule in patterns.COPULA_RULES and c.kind != "symbol" and (reason := _copula_rejection(d, c)):
            reject(c, reason)
            continue
        if (rule in forms.NEEDS_USE or rule == "deemed-adjective" and LEGAL_FICTION.search(_source_sentence(d, c))) and c.location != "dedicated" and not _used_elsewhere(d, c, adjective=rule in forms.ADJECTIVE):
            reject(c, "term_not_used")
            continue
        if c.category == "definition" and re.fullmatch(r"[A-Za-z](?:_?[A-Za-z0-9]{1,3})?", c.term) and "_" in c.term:
            c.category = "symbol"
        if not c.definiens and c.category != "alias":
            c.status, c.reasons = "ambiguous", c.reasons + ["missing_definiens"]
    for c in candidates:
        if id(c) not in rejected and _in_amending_text(d, c):
            c.status, c.reasons = "ambiguous", c.reasons + ["amending_text"]
    return [c for c in candidates if id(c) not in rejected], diagnostics


def _same_words(a: str, b: str) -> bool:
    """The same phrase in any inflection: "elektromagnetischer Verträglichkeit" ~ "elektromagnetische Verträglichkeit"."""
    x, y = clean_term(a).split(), clean_term(b).split()
    return len(x) == len(y) and all(stem(p) == stem(q) for p, q in zip(x, y))


def _used_elsewhere(d: Document, c: Candidate, adjective: bool) -> bool:
    """The normative text uses the term outside the statement that is read as its definition: "Eine Störung liegt vor, wenn
    …" defines what the other provisions call a "Störung"; without such a use it only states when one single rule applies."""
    term = [stem(w) for w in clean_term(c.term).split()]
    own = c.parts[0] if c.parts else None
    for eid in d.order:
        if d.skipped(eid) or d.explanatory(eid):
            continue
        text = d.text(eid)
        pieces = [text[:own.start], text[own.end:]] if own is not None and eid == own.element_id else [text]
        for words in (WORDS.findall(without_soft_hyphens(piece)) for piece in pieces):
            for k in range(len(words) - len(term) + 1):
                if adjective and words[k][:1].isupper() and not re.fullmatch(rf"{re.escape(c.term)}e[mnrs]?", words[k], re.I):
                    continue  # a capitalised word is the adjective only when inflected ("Ortsfeste Behälter …"), else a noun
                if stem(words[k]) == term[0] and all(stem(w) == t for w, t in zip(words[k:], term)):
                    return True
    return False


def _introduced(d: Document, c: Candidate) -> bool:
    """A document with terminology entries defines its terms there; a bracket in its running text ("tools (cutters)")
    mostly explains a word. It introduces a term only when the normative text uses the term from there on: not before,
    and later outside brackets."""
    words = [re.escape(stem(w)) + r"\w{0,3}" for w in clean_term(c.term).split()]
    pattern = re.compile(r"(?<![\w-])" + r"\s+".join(words) + r"(?![\w-])")
    here, later = d.rank[c.anchor], False
    for eid in d.order:
        if d.skipped(eid) or d.explanatory(eid):
            continue
        text = folded_letters(without_soft_hyphens(d.text(eid)))
        for m in pattern.finditer(text):
            if text.rfind("(", 0, m.start()) > text.rfind(")", 0, m.start()):
                continue
            if d.rank[eid] < here:
                return False
            later = later or d.rank[eid] > here
    return later


def _annotated_parentheses(d: Document) -> set[str]:
    """Parentheses "(X)" that carry a footnote reference of their own ("(Ämter³)" with the note "nach Landesrecht"): the
    note qualifies the words, which then name a variant, not a designation of what precedes them. (While the mark stood
    in the text, the digit kept such a parenthesis from being read as a designation at all.)"""
    return {normalize_term(without_soft_hyphens(m.group(1))) for eid, marks in d.marks.items() if eid in d.nodes
            for m in re.finditer(r"\(([^()]{2,70})\)", d.text(eid)) if any(m.start(1) < o <= m.end() for o in marks)}


def _preceding_words(d: Document) -> dict[str, set[str]]:
    """For each parenthesis "(X)" of the document text: the stems of the words it follows. The same parenthesis after
    different words is a qualifier (a variant name), not a designation of what precedes it."""
    out: dict[str, set[str]] = defaultdict(set)
    for eid in d.order:
        text = without_soft_hyphens(d.text(eid))
        for m in re.finditer(r"([\w-]+)\s*\(([^()]{2,70})\)", text):
            out[normalize_term(m.group(2))].add(stem(m.group(1)))
    return out
