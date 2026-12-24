"""Sentence-level definition patterns (German and English): which sentence defines which term, and how.

Every pattern describes a general linguistic form of legal or standards drafting; none names a document, a term or a
section number. `structure.py` decides where these patterns are applied (inside a definitions unit or anywhere).
"""

from __future__ import annotations

import re
from collections.abc import Callable
from typing import NamedTuple

from odos.definitions import forms
from odos.definitions.text import APOSTROPHE, QUOTED_TERM, SENTENCE_NUMBER, clean_term, folded_letters, stem, without_soft_hyphens

# ── vocabulary ────────────────────────────────────────────────────────────────────────────────────────────────────────
NOT_A_SUBJECT = {  # words that cannot open the noun phrase of a defined term
    "wenn", "soweit", "sofern", "falls", "dies", "diese", "dieser", "dieses", "sie", "er", "es", "hierzu", "insbesondere", "für",
    "bei", "im", "in", "auf", "zu", "zur", "zum", "nach", "als", "kein", "keine", "jeder", "jede", "jedes", "dabei", "dazu",
    "danach", "außerdem", "ferner", "gleiches", "andernfalls", "auch", "nur", "hierbei", "this", "these", "it", "they", "if",
    "where", "when", "for", "on", "such", "each", "no", "der", "die", "das", "ein", "eine", "statt", "anstelle", "mit", "durch",
    "gegenüber", "unter", "über", "vor", "neben", "während", "wegen", "trotz", "ohne", "gemäß", "seit", "aus", "von", "vom", "den",
    "dem", "an", "am", "um", "bis", "hinter", "zwischen", "infolge", "aufgrund", "beim"}
FINITE_VERBS = {"hat", "haben", "wird", "werden", "kann", "muss", "soll", "darf", "gilt", "gelten", "nimmt", "ist", "sind", "wurde",
                "worden", "has", "have", "will", "is", "are"}
PREPOSITION = r"(?:an|auf|aus|bei|beim|bis|durch|für|gegen|in|im|mit|nach|ohne|über|um|unter|von|vom|vor|zu|zum|zur|zwischen|gemäß|wegen|während)"
ARTICLE = r"(?:(?:Die|Der|Das|Ein|Eine|The|A|An)\s+)?"
NEGATION_WORD = r"(?:nicht|not|kein\w*)"
# the rules whose definiens follows a copula ("X ist …", "Im Sinne dieses Gesetzes ist X …")
COPULA_RULES = frozenset({"copula", "copula-lenient", "im-sinne", "article-quoted-term", "entry-split", "copula-designated", "in-this-clause",
                          "im-sinne-pre"})
PREDICATE_ARTICLE = r"(?:der|die|das|ein|eine|alle|jede|jeder|jedes|diejenigen|the|a|an|any|every|all)"
PHRASE_LINK = (r"(?:und|oder|sowie|,|die|der|das|des|eines|einer|zum|zur|zu|mit|aus|von|vom|in|im|für|ohne|deren|dessen|welche|welcher|"
             r"soweit|wenn|that|which|who|of|for|with)")
NOUN_PHRASE = r"[A-ZÄÖÜ][\w/-]*(?:\s+(?:[a-zäöüß][\w-]*|[A-ZÄÖÜ][\w/-]*)){0,19}?"
ADJECTIVE_NOUN_PHRASE = r"(?:[a-zäöüß][\w-]*\s+){1,3}[A-ZÄÖÜ][\w/-]*(?:\s+(?:[a-zäöüß][\w-]*|[A-ZÄÖÜ][\w/-]*)){0,12}?"
OPEN_Q, CLOSE_Q = "„\"“‚‘'«", "“”\"‘’'»"
# a second quoted term in the same sentence: "“hull” means …, and “deck” means …"
FURTHER_TERM = re.compile(rf",?\s+(?:and|or|und|sowie)\s+{QUOTED_TERM}\s+(?P<v>means|shall\s+mean|denotes|refers\s+to|has(?=\s+the\s+(?:same\s+)?meaning\b)|"
                          r"includes?|bedeutet|bezeichnet(?!\s+(?:werden|wird|wurden?|worden|sind|ist|sein|hat|haben)\b))\s+")  # not "als „A“ und „B“ bezeichnet werden"

# ── what makes a copula sentence a statement instead of a definition ──────────────────────────────────────────────────
NOT_A_DEFINIENS = re.compile(
    r"^(?:zu\s|nicht\b|keine?\w*\b|verpflichtet|berechtigt|befugt|zulässig|unzulässig|anzuwenden|erforderlich|auszu\w+|einzu\w+|so\b|"
    r"insoweit|ferner|auch\b|stets\b|jederzeit|unverzüglich|dafür|hierfür|\w+zu\w+en\b|in der Lage|not\b|to\b|required|subject|"
    r"(?:der|die)\s+(?:Auffassung|Ansicht|Meinung|Überzeugung)\b|(?:Aufgabe|Sache|Pflicht|Gegenstand)\b)", re.I)
MODAL = re.compile(r"\b(?:muss|müssen|darf|dürfen|soll|sollen|kann|können|shall|must|may)\b|"
                   r"\b\w+zu(?:stellen|führen|halten|geben|wenden|legen|richten|nehmen|sehen|bringen|setzen|ziehen|schließen)\b", re.I)
NORMATIVE = re.compile(r"\b(?:zulässig|unzulässig|erforderlich|verboten|untersagt|verpflichtet|berechtigt|befugt|anzuwenden|"
                       r"vorgeschrieben)\b|\b(?:\w+zu\w{3,}en|zu\s+\w+en)\s*[.;]?\s*$", re.I)
OBLIGATION_AT_END = re.compile(r"\b[a-zäöü]{2,}zu[a-zäöü]{3,}en\s*[.;]?\s*$")  # "... beizufügen.", "... aufzubewahren."
INVERTED_PREDICATE = re.compile(r"^(?:\w+(?:frei|ig|lich|bar|sam|haft|fähig|pflichtig|berechtigt)|ausgeschlossen|eingeschlossen|"
                                r"ausgenommen|\w{2,}zu\w{3,}[elr]n)$", re.I)  # also "Abzulehnen ist der Antrag, wenn …"
ABOUT_THE_INSTRUMENT = re.compile(r"\b(?:dieser|dieses)\s+(?:Richtlinie|Verordnung|Gesetzes|Norm|Abschnitts|Anhangs|Artikels|Paragraphen)\b")
PARTICIPLE_ENDING = r"[a-zäöüß]+(?:te|ten|ene|enen|nde|nden)"
# "mit dem Erdboden verbundene, aus Bauprodukten hergestellte Anlagen": coordinated attributes before the noun
ATTRIBUTE_CHAIN = re.compile(rf"(?:{PREPOSITION}\b[^,;]{{0,60}}?\b{PARTICIPLE_ENDING}\s*,\s*)+{PREPOSITION}\b[^,;]{{0,60}}?\b{PARTICIPLE_ENDING}\s+[A-ZÄÖÜ]")
SCOPE_SUFFIX = re.compile(r"\s+(?:im\s+Sinne|für\s+(?:die\s+)?Zwecke|for\s+the\s+purposes?|within\s+the\s+meaning)\b.*$", re.I | re.S)


class Hit(NamedTuple):
    term: str
    kind: str  # sentence | module | symbol | deeming | parenthetical
    rule: str  # the pattern that matched (recorded as the extraction method)
    flags: tuple[str, ...] = ()
    span: tuple[int, int] | None = None  # the part of the sentence that is the source statement (default: all of it)
    definiens: tuple[tuple[int, int], ...] | None = None  # designations: what they designate (ranges of the sentence)
    designates: str | None = None  # phrase | clause
    negated: bool = False  # the designated phrase follows "ohne"/"without"
    reasons: tuple[str, ...] = ()  # why a designation is ambiguous (elliptical_antecedent)
    aliases: tuple[str, ...] = ()  # a second designation of the same definition ("als „A“ bzw. „B“ bezeichnet")
    after: int | None = None  # where the defining expression starts in the sentence (definiens.compute finds its end)


def _cleaned(sentence: str) -> tuple[str, list[int]]:
    """The sentence without soft hyphens and printed sentence number, and for each of its characters the position in
    the original sentence (so that spans found in the cleaned text point into the verbatim text)."""
    positions = [i for i, ch in enumerate(sentence) if ch != "­"]
    text = "".join(sentence[i] for i in positions)
    soft = {i for i, ch in enumerate(text) if ch.isspace() and positions[i] > 0 and sentence[positions[i] - 1] == "­"}
    if soft:  # the line break after a soft hyphen belongs to the hyphenation
        keep = [i for i in range(len(text)) if i not in soft]
        text, positions = "".join(text[i] for i in keep), [positions[i] for i in keep]
    number = SENTENCE_NUMBER.match(text)
    cut = number.end() if number else 0
    while cut < len(text) and text[cut].isspace():
        cut += 1
    return text[cut:], positions[cut:]


def requirement(sentence: str) -> bool:
    """A new sentence that imposes an obligation or permission in its main clause ("shall", "muss", "ist verpflichtet"); a
    fragment that continues a list ("und deren Lagerung … kann.") starts in lower case and is none."""
    s = _cleaned(sentence.strip())[0]
    main = _main_clause(s)
    return s[:1].isupper() and bool(MODAL.search(main) or NORMATIVE.search(main))


def _noun_phrase_ok(phrase: str) -> bool:
    words = phrase.split()
    if not words or words[0].lower() in NOT_A_SUBJECT or len(words) > 16:
        return False
    if any(w.lower() in FINITE_VERBS for w in words) or ABOUT_THE_INSTRUMENT.search(phrase):
        return False
    return words[-1][:1].isupper() or len(words) == 1


def statement(text: str) -> bool:
    """The text is a complete sentence with a finite verb in its main clause ("Die folgenden Benennungen gelten für …."),
    not the phrase a terminology entry gives as the meaning of its term ("technische Sperre, die …")."""
    s = without_soft_hyphens(text).strip()
    verb = r"\b(?:" + "|".join(sorted(FINITE_VERBS)) + r"|gives?|contains?|shows?|applies|apply|enthält|enthalten|zeigt|zeigen|beschreibt)\b"
    return s[:1].isupper() and s.endswith((".", ":")) and bool(re.search(verb, _main_clause(s)))


# "A berth means a place where …"; not "A red lamp means that …", "A lower temperature means a longer drying time", "A delay
# means a loss of production"
A_KIND = re.compile(r"(?:an?|any|the|every|all)\s+(?:[\w-]+\s+){1,6}?(?:which|that|who|whose|where|when|for|with|without|between|"
                    r"[a-z]+ing\s+(?:an?|the|any)|[a-z]+ed\s+(?:by|for|in|to|on|with|from|at))\b", re.I)


def _a_meaning(p: str, lenient: bool) -> bool:
    """What follows "means" says what the term is, not what a sign or a change has as its effect."""
    return bool(A_KIND.match(p)) or lenient and not p.startswith("that ")


DEICTIC_AFTER_COPULA = re.compile(r"\b(ist|sind|is|are)\s+(?:hier|here)\s+", re.I)


def _main_clause(sentence: str) -> str:
    """Up to the first comma: relative and subordinate clauses follow it."""
    return re.split(r",\s", sentence, maxsplit=1)[0]


# ── copula definitions: "X ist/sind Y", "X is/are/means Y" ────────────────────────────────────────────────────────────
def copula_subject(sentence: str, lang: str, lenient: bool = False) -> tuple[str, str] | None:
    """(term, rule) when the sentence defines its subject. `lenient` is used inside a definitions unit, where the first
    sentence of an item may be "X sind:" or carry adjectival predicates ("Bauliche Anlagen sind mit dem Erdboden
    verbundene ... Anlagen")."""
    s, _ = _cleaned(sentence.strip())
    s = DEICTIC_AFTER_COPULA.sub(r"\1 ", s)  # "Die Ruhezeit ist hier die Zeit …": the deictic adverb scopes, it does not define
    if re.search(rf"\b(?:ist|sind|is|are)\s+(?:(?:eine?|an?)\s+)?(?:{QUOTED_TERM}|[{OPEN_Q}]\s*[{CLOSE_Q}])\s*,?\s+{CONDITION_START}", s):
        return None  # "A person is a “close relative” if …": defines the quoted word, not its subject
    if lang == "en":
        m = re.match(rf"^{ARTICLE}(?P<t>{NOUN_PHRASE})\s+(?:is|are|(?P<means>means))\s+(?P<p>.*)$", s, re.S)
        if m and _noun_phrase_ok(m.group("t")) and not SCOPE_SUFFIX.search(m.group("t")):
            p = m.group("p")
            if m.group("means"):  # says itself that it states a meaning, also with a modal verb in it ("where a vessel may lie")
                return (m.group("t"), "copula") if _a_meaning(p, lenient) else None
            if (lenient or re.match(rf"{PREDICATE_ARTICLE}\b", p, re.I)) and not MODAL.search(s):
                return m.group("t"), "copula"
        # "A coarse sieve is a sieve with …": an indefinite (generic) subject in lowercase, defined by an indefinite genus
        m = re.match(r"^(?:A|An|a|an)\s+(?P<t>[a-z][\w-]*(?:\s+[a-z][\w-]*){0,3}?)(?:\s+(?:within\s+the\s+meaning|for\s+the\s+purposes?)\s+of\s+[^,;]{2,40}?)?"
                     r"\s+(?:(?:is|are)\s+(?P<p>(?:an?|any)\s+\S.*)|means\s+(?P<m>\S.*))$", s, re.S)
        if m and m.group("t").split()[0] not in EN_STOPS and (
                _a_meaning(m.group("m"), lenient) if m.group("m") else not MODAL.search(s)):
            return m.group("t"), "copula"
        return None
    if m := re.match(r"^(?P<t>[A-ZÄÖÜ][\w-]*)\s+(?:ist|sind),?\s+wer\b", s):
        return m.group("t"), "ist-wer"
    if classification(s):
        return None  # "Kammern sind helle Kammern, wenn …" defines the class it names, not its subject
    if m := re.match(rf"^{ARTICLE}(?P<x>{NOUN_PHRASE})\s*\((?P<t>[^()]{{2,60}})\)\s+(?:ist|sind)\s+(?P<p>.*)$", s, re.S):
        # "Anlagen der Außenwerbung (Werbeanlagen) sind alle …": a definition of the designated term
        p = m.group("p")
        if _noun_phrase_ok(m.group("x")) and m.group("t")[:1].isupper() and not NOT_A_DEFINIENS.match(p) \
                and not MODAL.search(_main_clause(s)) and (lenient or re.match(rf"{PREDICATE_ARTICLE}\b", p, re.I)):
            return clean_term(m.group("t")), "copula-designated"
    if m := re.match(rf"^{ARTICLE}(?P<t>{NOUN_PHRASE})\s+im\s+Sinne\s+(?:dieses|dieser|des|der|von)\s+[^,;]{{2,50}}?\s+(?:ist|sind)\s*(?P<p>.*)$",
                     s, re.S):
        p = m.group("p")
        if _noun_phrase_ok(m.group("t")) and not NOT_A_DEFINIENS.match(p) and not NORMATIVE.search(_main_clause(s)) \
                and (p.startswith(":") or not re.match(r"(?:in|im|bei|für|nach|von|vom|auf)\b", p)):
            return m.group("t"), "im-sinne"
    m = re.match(rf"^(?:(?:Die|Der|Das|Ein|Eine)\s+(?P<ta>{ADJECTIVE_NOUN_PHRASE})|{ARTICLE}(?P<t>{NOUN_PHRASE}))\s+(?:ist|sind)\b\s*(?P<p>.*)$",
                 s, re.S)
    if not m:
        return None
    term = m.group("ta") or m.group("t")
    if not _noun_phrase_ok(term) or "," in term:
        return None
    p = m.group("p")
    words = term.split()
    if not lenient and INVERTED_PREDICATE.match(words[0]) and (len(words) == 1 or re.fullmatch(PREPOSITION, words[1])):
        return None  # "Zuständig ist die Behörde", "Zuständig für die Überwachung ist ...": inverted predicate
    if m.group("ta") is None and re.match(r"Der\s+[A-ZÄÖÜ]\w*(?:ung|heit|keit|schaft|ion|tät)\b", s):
        return None  # "Der Festigkeitsberechnung sind ...": a feminine noun after "Der" is dative or genitive
    main = _main_clause(s)
    if NORMATIVE.search(main) or OBLIGATION_AT_END.search(s):
        return None
    if re.match(rf"{PREPOSITION}\b", p) and not re.search(r"\b[a-zäöüß]+(?:te|ten|ene|enen|nde|nden)\s+[A-ZÄÖÜ]", main) \
            and not ATTRIBUTE_CHAIN.match(p):
        return None  # "sind durch Abgasleitungen ...": adverbial predicate ("sind mit dem Erdboden verbundene Anlagen" stays)
    if NOT_A_DEFINIENS.match(p):
        return None
    if lenient:  # still a noun predicate or a list ("X sind:"): "Die Anlage ist betriebsbereit." states a condition
        if not p.strip(" .") or p.startswith(":") or (not MODAL.search(main) and re.search(r"(?<![\w-])[A-ZÄÖÜ]", p)):
            return term, "copula-lenient"
        return None
    if MODAL.search(main):
        return None
    if re.match(rf"{PREDICATE_ARTICLE}\b", p) or re.match(rf"[a-zäöüß][\w-]*\s+[A-ZÄÖÜ][\w-]*(?:\s*{PHRASE_LINK}\b|,)", p) \
            or re.match(rf"[A-ZÄÖÜ][\w-]*(?:\s+{PHRASE_LINK}\b|,)", p):
        return term, "copula"
    return None


def unit_sentence(sentence: str) -> tuple[str, str] | None:
    """Forms that define only inside a definitions unit: "X umfasst", "Zur X gehören", "... gelten als X". What a term does
    not cover ("X umfasst nicht den Hof") limits a definition and is none."""
    s, _ = _cleaned(sentence.strip())
    if (m := re.match(rf"^{ARTICLE}(?P<t>{NOUN_PHRASE})\s+(?:umfasst|umfassen|includes?|comprises?)\b(?!\s+(?:jedoch\s+|aber\s+)?(?:nicht(?!\s+nur)|kein\w*)\b)", s)) \
            and _noun_phrase_ok(m.group("t")):
        return m.group("t"), "umfasst"
    if m := re.match(r"^Zu(?:r|m)\s+(?P<t>[A-ZÄÖÜ][\w-]*(?:\s+[a-zäöüß-]+\s+[A-ZÄÖÜ][\w-]*)?)\s+gehören\b", s):
        return m.group("t"), "extension"
    m = re.search(r"\b(?:gilt|gelten)\b[^.;]{0,80}?\bals\s+(?P<t>(?:[a-zäöüß]+\s+)?[A-ZÄÖÜ][\w-]*(?:\s+(?:des|der)\s+[A-ZÄÖÜ][\w-]*)?)", s)
    if m and not re.search(rf"\b{NEGATION_WORD}\b", s[m.start():m.start("t")], re.I):  # "gelten nicht als X" excludes from X
        return m.group("t"), "deeming"
    return None


# a deeming whose subject is a pronoun: "Andernfalls gelten sie als T", "Sie gelten als T"
PRONOUN_DEEMED = re.compile(r"(?:[A-ZÄÖÜ][a-zäöüß]+\s+(?:gilt|gelten)\s+(?:sie|er|es|diese[rs]?)|(?:Sie|Er|Es|Diese[rs]?)\s+(?:gilt|gelten))\s")


def understood_as(sentence: str) -> tuple[str, str] | None:
    """"Unter X versteht man Y", "Unter X ist Y zu verstehen", "the expression ‘X’ shall be understood as Y"."""
    s, _ = _cleaned(sentence.strip())
    if m := re.match(r"^Unter\s+(?P<t>[^,;:]{2,120}?)\s+(?:versteht\s+man|wird\s+\S.{0,80}?\bverstanden|werden\s+\S.{0,80}?\bverstanden)\b", s):
        return clean_term(SCOPE_SUFFIX.sub("", m.group("t"))), "unter-versteht-man"
    if m := re.match(r"^Unter\s+(?P<t>[^,;:]{2,120}?)\s+(?:ist|sind)\s+\S.*?\bzu\s+verstehen\b", s):
        return clean_term(SCOPE_SUFFIX.sub("", m.group("t"))), "unter-zu-verstehen"
    understood = r"(?:shall\s+be\s+understood\s+(?:as|to\s+mean)|is\s+to\s+be\s+understood\s+as|are\s+to\s+be\s+understood\s+as|shall\s+be\s+construed\s+as)"
    prefix = r"(?:(?:In|For\s+the\s+purposes\s+of)\s+this\s+\w+,\s*)?"
    if m := re.match(rf"^{prefix}(?:the\s+(?:expression|term|word)\s+)?{QUOTED_TERM}\s+{understood}", s, re.I):
        return m.group("t"), "understood-as"
    if m := re.match(rf"^{prefix}the\s+(?:expression|term|word)\s+(?P<t>[A-Za-z][\w-]*(?:\s[a-z][\w-]*){{0,3}})\s+{understood}", s, re.I):
        return m.group("t"), "understood-as"
    return None


# ── symbol legends in running text: "dabei ist L die Lichtmenge, A die Fläche und N die Anzahl …" ──────────────────
INSERTED = re.compile(r"\b(?:eingefügt|angefügt|ersetzt|gefasst|Fassung|inserted|added|replaced|substituted)\s*:\s*(?=[„\"“‘‚])")  # amending
LEGEND_SYMBOL = r"[A-Za-zα-ωΑ-Ω][A-Za-z0-9α-ω′']{0,3}"
LEGEND_CUE = re.compile(r"(?:^|(?<=[\s;,.:]))(?:(?:hierin|hierbei|darin|dabei|wobei|worin)\s+(?:ist|sind|bedeuten|bedeutet|bezeichnen|bezeichnet|"
                        r"stehen\s+für|steht\s+für|stehen|steht)|es\s+bedeuten|wobei|worin|hierin|darin|where|wherein|in\s+which|with)\s*:?\s+", re.I)
LEGEND_CUE_ONLY = re.compile(r"^\s*(?:(?:hierin|hierbei|darin|dabei|wobei|worin)\s+(?:ist|sind|bedeuten|bedeutet|bezeichnen|bezeichnet)|es\s+bedeuten|"
                             r"where|in\s+which|with)\s*:?\s*$", re.I)
GLOSS_VERB = r"(?:(?:is|are|denotes|denote|represents|stands\s+for|bezeichnet|bedeutet|ist|steht\s+für|für)\s+)"  # "E für die …" after "stehen"
GLOSS_ARTICLE = r"(?:the|die|der|das|den|dem|des|ein|eine|einen|a|an)\b"
LEGEND_ENTRY = re.compile(rf"(?P<sym>{LEGEND_SYMBOL})\s+(?P<verb>{GLOSS_VERB})?(?={GLOSS_ARTICLE})")
LEGEND_SEPARATOR = re.compile(rf"\s*(?:,\s*(?:and\s+|und\s+)?|\s(?:und|and)\s+|;\s*(?:and\s+|und\s+)?)(?=(?P<sym>{LEGEND_SYMBOL})\s+{GLOSS_VERB}?{GLOSS_ARTICLE})")
OPERATOR_TOKEN = re.compile(rf"(?<![\w/])({LEGEND_SYMBOL})(?=[²³]?\s*[·×*/=<>≤≥+−√^)])|[·×*/=<>≤≥+−√(]\s*({LEGEND_SYMBOL})(?![A-Za-z0-9α-ω])")


def formula_symbols(text: str) -> set[str]:
    """Short tokens written next to an arithmetic operator: the quantities of a formula in the text."""
    return {a or b for a, b in OPERATOR_TOKEN.findall(text)}


def legend(s: str, start: int, symbols: set[str]) -> list[tuple[str, tuple[int, int]]]:
    """(symbol, explanation range) for each entry of a legend "X1 the a, X2 the b and X3 the c" read from `start` of `s`.
    An entry is a symbol of a formula (`symbols`) followed by its explanation, which opens with an article (after "is",
    "denotes", "bezeichnet"); the explanation ends before the separator of the next entry or with the sentence."""
    out, k = [], start
    while (m := LEGEND_ENTRY.match(s, k)) and m.group("sym") in symbols:
        a = m.end()
        nxt = next((x for x in LEGEND_SEPARATOR.finditer(s, a) if x.group("sym") in symbols), None)
        b = nxt.start() if nxt else len(s)
        a, b = trimmed_span(s, a, b)
        while b > a and s[b - 1] in ".;,":
            b -= 1
        if verb := re.search(r"\s+(?:ist|sind|bedeutet|bedeuten|bezeichnet|bezeichnen)$", s[a:b]):  # "… und A die Fläche ist"
            b = a + verb.start()
        if b > a:
            out.append((m.group("sym"), (a, b)))
        if nxt is None:
            break
        k = nxt.end()
    return out


# ── definitions anywhere in the normative text ────────────────────────────────────────────────────────────────────────
OTHER_NAME = r"(?:\s*,?\s*(?:oder|or)\s+[„\"“‚‘'](?P<a>[^“”\"‘’']{1,60})[“”\"‘’'])?"  # "(im Folgenden „X“ oder „Y“)"


def embedded(sentence: str, lang: str, inside_unit: bool) -> list[Hit]:
    """Definitions in one sentence of an ordinary provision. Inside a definitions unit only the parenthetical forms and
    the forms anchored on their own cue are looked for here (the unit's own items are read by `structure.py`)."""
    s, positions = _cleaned(sentence)
    out: list[Hit] = []

    def original(span: tuple[int, int]) -> tuple[int, int]:
        return positions[span[0]], positions[span[1] - 1] + 1

    if not inside_unit:
        if lang != "en" and (sorted_ := classification(sentence)):
            out.append(Hit(sorted_.term, "sentence", "classified-if", after=sorted_.after))
        if hit := copula_subject(sentence, lang):
            out.append(Hit(hit[0], "sentence", hit[1]))
        if hit := understood_as(sentence):
            out.append(Hit(hit[0], "sentence", hit[1]))
        if (m := re.match(rf"^(?:{SCOPE_LEAD_DE}|In\s+(?:diesem|dieser)\s+{DE_UNIT})\s+(?:ist|sind)\s+(?:(?:der|die|das|ein|eine)\s+)?"
                         r"(?P<t>(?:[a-zäöüß]+\s+)?[A-ZÄÖÜ][\w-]*)(?:\s+auch)?(?:\s*,\s*|\s+)(?P<d>wer|der|die|das|ein|eine|jede|jeder|jedes)\b", s)) \
                and not (s.startswith("In ") and m.group("d") in ("der", "die", "das")):  # "In dieser Anlage ist ein Muster der Bescheinigung enthalten"
            out.append(Hit(m.group("t"), "sentence", "im-sinne-pre", ("extension",) if re.search(r"\bauch\b", s[:m.end()]) else (),
                           after=positions[m.start("d")]))
        if m := re.match(r"^Bei\s+(?:der|dem|den)?\s*(?P<t>[^,;]{3,180}?)\s+handelt\s+es\s+sich\s+um\s+(?P<d>das|den|die|einen|eine|ein)\b", s):
            out.append(Hit(m.group("t"), "module", "handelt-es-sich", after=positions[m.start("d")]))
        if m := re.match(r"^(?:(?:Der|Die)\s+(?:Begriff|Ausdruck|Bezeichnung)\s+)?\s*[„\"“‚](?P<t>[^“”\"„]{1,160})[“”\"‘’]\s*,?\s*"
                         r"(?:bezeichnet|bezeichnen|bedeutet|bedeuten)\b", s):
            out.append(Hit(m.group("t"), "sentence", "quoted-bezeichnet"))
        if m := re.search(r"\bbezeichnet\s+(?:hier\s+)?(?:der\s+(?:Ausdruck|Begriff)\s+)?(?=[„\"])", s):
            for q in re.finditer(r"[„\"](?P<t>[^“\"”]{1,60})[“\"”]\s+(?:ein|eine|einen|die|den|das)\b", s[m.end():]):
                out.append(Hit(q.group("t"), "sentence", "bezeichnet-enum"))
        if m := re.match(r"^(?P<t>[A-Za-z][A-Za-z0-9]?(?:\s?[a-z0-9]{1,3}/[a-z0-9]{1,3})?)(?:\s*\([^)]{2,40}\))?\s+bezeichnet\s+", s):
            out.append(Hit(m.group("t"), "symbol", "symbol-bezeichnet"))
        if m := re.search(rf"(?:^|,\s*)(?:(?:eine?|der|die|das|an?|the)\s+)?{QUOTED_TERM}\s*,?\s*(?:ist|sind|is|are)\s+(?:eine?|der|die|das|jede[rs]?|an?|the|any)\b",
                          s, re.I):  # "„Kurzspeicher“ ist ein …", "Ein „X“ ist …"
            out.append(Hit(m.group("t"), "sentence", "article-quoted-term"))
        elif m := re.match(rf"^{QUOTED_TERM}\s+(?:ist|sind|is|are)\s+(?:[a-zäöüß][\w-]*\s+)?[A-ZÄÖÜ][\w-]*\s*,\s+(?:{PREPOSITION}\s+)?"
                           r"(?:die|der|das|dem|denen|deren|dessen|welche[mnrs]?)\b", s):  # "„Leichte Teile“ sind Teile, die …"
            out.append(Hit(m.group("t"), "sentence", "article-quoted-term"))
        # "Bauteile mit „festem Sitz“ sind solche, bei denen …", "Critical parts are those whose failure …"
        if m := re.match(rf"^{ARTICLE}(?P<t>[A-ZÄÖÜ][^,;:.()]{{1,100}}?)\s+(?:(?:ist|sind)\s+(?P<d>solche[rs]?\s*,\s+(?:{PREPOSITION}\s+)?"
                         r"(?:die|der|das|dem|denen|deren|dessen|welche[mnrs]?)\b.+)|are\s+(?P<e>those\s+(?:which|that|who|whose|for\s+which|in\s+which)\b.+))$", s, re.S):
            if _noun_phrase_ok(re.sub(r"[„“”\"‚‘’']", "", m.group("t")).split(" mit ")[0]):
                out.append(_explained(m.group("t"), "those-which", m, "d" if m.group("d") else "e", original))
        # English
        if m := re.match(rf"^(?:(?:For\s+the\s+purposes\s+of|In)\s+this\s+\w+,?\s*)?(?:[Tt]he\s+term\s+)?[‘“]?{QUOTED_TERM}\s+(?:also\s+)?"
                         r"(?P<v>means|shall\s+mean|is\s+defined\s+as|refers\s+to|has\s+the\s+meaning|denotes|includes|include)\b", s):
            out.append(Hit(m.group("t"), "sentence", "means", ("extension",) if m.group("v").startswith("includ") else ()))
        elif m := re.match(r"^For\s+the\s+purposes\s+of\s+this\s+\w+,\s*(?:the\s+term\s+)?(?P<t>[a-z][\w-]*(?:\s[a-z][\w-]*){0,3})\s+(?:also\s+)?means\b", s):
            out.append(Hit(m.group("t"), "sentence", "means"))
        if m := re.match(rf"^(?:In|For\s+the\s+purposes\s+of)\s+this\s+{EN_UNIT},?\s+(?:an?|the)\s+(?!references?\b)(?P<t>[a-z][\w-]*(?:\s[a-z][\w-]*){{0,3}}?)\s+(?:is|are)\s+"
                         r"(?:(?:an?|any|every)\b|the\s+[\w\s-]*?\b(?:who|which|that|whose|where|when|\w+ed|given|set|laid|made)\b)", s):
            # "the inspector is the person appointed under …", not "In this Schedule the first column is the name of the substance"
            out.append(Hit(m.group("t"), "sentence", "in-this-clause"))
        # "The flash duration (here: the time during which …) shall …": the parenthesis states what the term means here
        if m := re.match(r"^(?:The|A|An|Die|Der|Das|Ein|Eine)\s+(?P<t>[\w-]+(?:\s+[\w-]+){0,3}?)\s+\((?:here|hier)\s*:\s*(?P<d>[^()]{3,})\)", s):
            out.append(Hit(m.group("t"), "sentence", "here-parenthesis", definiens=(original(m.span("d")),)))
    # forms anchored on their own cue ("als „X“ bezeichnet", "gilt als", "Als X gilt", "Im Sinne dieser Vorschrift sind X …"):
    # also inside a definitions unit, whose item reader knows only the "X: …" and "X ist …" forms
    if (m := re.search(r"\bals\s+[„\"](?P<t>[^“\"”]+)[“\"”](?:\s*(?:bzw\.|oder)\s*[„\"](?P<a>[^“\"”]+)[“\"”])?\s+bezeichnet\b", s)) \
            and s.rfind("(", 0, m.start()) <= s.rfind(")", 0, m.start()):  # "(im Folgenden als „X“ bezeichnet)" is a designation
        out.append(Hit(m.group("t"), "sentence", "als-bezeichnet", aliases=(m.group("a"),) if m.group("a") else ()))
    if m := re.search(r"\b(?:gilt|gelten)\s+als\s+[„\",‚'](?P<t>[^“\"'‘]{2,60})[“\"'‘]", s):
        out.append(Hit(m.group("t"), "deeming", "gilt-als", ("deeming",)))
    if m := re.match(r"^Als\s+[„\",‚'](?P<t>[^“\"'‘]{2,60})[“\"'‘]\s+wird\b.*\bbezeichnet\b", s):
        out.append(Hit(m.group("t"), "sentence", "als-wird-bezeichnet"))
    out += scoped(s, original)
    out += deemed(s, original)
    opening = QUOTED_FIRST.match(s)
    # after a verb: "“ship” or “vessel” means any craft" are two names of one thing
    further = [m for m in FURTHER_TERM.finditer(s) if opening and s[opening.end():m.start()].strip()]
    for m, end in zip(further, [*(x.start() for x in further[1:]), len(s.rstrip(" .;"))]):
        out.append(Hit(m.group("t"), "sentence", "means", ("extension",) if m.group("v").startswith("includ") else (),
                       definiens=(original(trimmed_span(s, m.end(), end)),)))
    out += [_formed(form, m, positions, original) for form, m in forms.read(s, inside_unit) if m.group("t").split()[0].lower() not in NOT_A_SUBJECT]
    # parenthetical designations, also nested inside definitions
    def designated(term: str, open_: int) -> dict:
        found = antecedent(s, open_, term, lang)
        if found is None:
            return {}
        parts = tuple(original(p) for p in found.parts if p[1] > p[0])
        # inside an "ohne"/"without" phrase ("ohne Prüfung eines Musters (T)"): the absent thing is not what T names
        negated = bool(re.search(r"\b(?:ohne|without)\s+(?:[^\s,;:()]+\s+){0,3}$", s[:found.parts[0][0]]))
        return {"definiens": parts or None, "designates": found.designates, "negated": negated, "reasons": found.reasons}

    for m in re.finditer(r"\((?:im\s+Folgenden|nachstehend|nachfolgend)\s+(?:als\s+)?[„\"“‚'](?P<t>[^“”\"'‘]{1,80})[“”\"'‘]"
                         rf"{OTHER_NAME}\s*(?:genannt|bezeichnet)?\)", s):
        out.append(Hit(m.group("t"), "parenthetical", "im-folgenden", (), original(_clause(s, m.start())),
                       aliases=(m.group("a"),) if m.group("a") else (), **designated(m.group("t"), m.start())))
    for m in re.finditer(r"(?P<open>,\s*|\(\s*|[–—]\s*)(?:im\s+Folgenden|nachstehend|nachfolgend)\s*:?\s*(?:als\s+)?"
                         r"(?P<t>[A-ZÄÖÜ][\w-]*(?:\s+[A-ZÄÖÜ][\w-]*){0,2})\s*(?:genannt|bezeichnet)?\s*(?=[)–—,.;]|$)", s):
        out.append(Hit(m.group("t"), "parenthetical", "im-folgenden", (), original(_clause(s, m.start())), **designated(m.group("t"), m.start())))
    for m in re.finditer(r"(?:hereinafter|hereafter)\s*:?\s+(?:referred\s+to\s+as\s+|called\s+)?[‘'\"“]?(?:the\s+)?(?P<t>[A-Za-z][\w -]{1,40}?)[’'\"”]?\s*(?=[,)]|$)", s):
        bracket = s.rfind("(", max(0, m.start() - 2), m.start())
        if bracket >= 0:
            out.append(Hit(m.group("t"), "parenthetical", "hereinafter", (), None, **designated(m.group("t"), bracket)))
            continue
        comma = s.rfind(",", 0, m.start())
        first = max(s.rfind("; ", 0, comma) + 2 if s.rfind("; ", 0, comma) >= 0 else 0, 0)
        a, b = trimmed_span(s, first, comma) if comma > 0 else (0, 0)
        out.append(Hit(m.group("t"), "sentence", "hereinafter", (), None, (original((a, b)),) if b > a else None, "phrase"))
    # "a European Registry (‘the Registry’)", "(‘research harvesters’)", "(„Forschungsharfen“)", "(the ‘age plate’)",
    # "(referred to in this Act as the “harbour due”)"
    for m in re.finditer(r"\(\s*(?P<as>(?:in\s+this\s+\w+,?\s+)?(?:(?:referred\s+to|known)\s+(?:in\s+this\s+\w+\s+)?as|called)\s+)?(?:(?:the|an?)\s+)?"
                         rf"[‘'\"“„‚](?P<t>(?:the\s+)?[A-Za-zÄÖÜäöü](?:[\w -]|{APOSTROPHE}){{1,40}}?)[’'\"”“‘]"
                         rf"{OTHER_NAME}\s*\)", s):
        term, (first, last) = clean_term(m.group("t")), _clause(s, m.start())
        found = designated(term, m.start())
        words = {stem(w) for a, b in found.get("definiens") or () for w in re.findall(r"\w+", sentence[a:b])}
        if m.group("as") and words and stem(term.split()[-1]) not in words and first < m.start():
            # "may charge an amount for each vessel (referred to in this Act as the “harbour due”)": it is not said which words
            found = {"definiens": (original(trimmed_span(s, first, m.start())),), "designates": "clause"}
        out.append(Hit(term, "parenthetical", "quoted-designation", (), original((first, last)), aliases=(m.group("a"),) if m.group("a") else (), **found))
    # "a calibrated balance (the reference balance)": a renaming that repeats the head noun of what precedes it
    for m in re.finditer(r"([\w-]+)\s+\(\s*the\s+(?P<t>[a-z][\w-]*(?:\s[a-z][\w-]*){0,2})\s*\)", s):
        before = re.split(r"[,;:()]", s[:m.start(1)])[-1].split()[-4:] + [m.group(1)]  # "the operator of the facility (the operator)"
        if stem(m.group("t").split()[-1]) in {stem(w) for w in before}:
            out.append(Hit(m.group("t"), "parenthetical", "the-designation", (), original(_clause(s, m.start(0))),
                           **designated(m.group("t"), s.index("(", m.start(0)))))
    for term, span, position in abbreviations(s, lang):
        out.append(Hit(term, "parenthetical", "abbreviation", (), original(_clause(s, position)), (original(span),), "phrase"))
    for term, position in parentheticals(s):
        out.append(Hit(term, "parenthetical", "klammer", (), original(_clause(s, position)), **designated(term, position)))
    if inside_unit and (m := re.match(r"^(?P<t>[A-ZÄÖÜ][\w-]+(?:\s[\w-]+){0,2})\s+\((?P<d>[^)]{10,})\)\s*[,;.]?\s*$", s)):
        out.append(Hit(m.group("t"), "parenthetical", "term-then-definition", definiens=(original(m.span("d")),), designates="phrase"))
    return out


EN_UNIT = r"(?i:clause|subclause|document|annex|section|standard|article|part|paragraph|chapter|regulation|directive|specification|act|schedule|order)"
DE_UNIT = (r"(?:Verordnung|Gesetz|Richtlinie|Satzung|Vorschrift|Regelung|Norm|Dokument|Abschnitt|Unterabschnitt|Kapitel|Teil|Anhang|Anlage|Artikel|"
           r"Paragra(?:ph|f)en)")
SCOPE_LEAD_DE = r"(?:Im\s+Sinne|Für\s+(?:die\s+)?Zwecke)\s+(?:dieses|dieser)\s+\w+"
SCOPE_LEAD_EN = r"(?:For\s+the\s+purposes\s+of|In)\s+this\s+\w+,\s*"
# a sentence that defines from its start, not one that quotes a definition ("The notice must say that “hull” means …")
QUOTED_FIRST = re.compile(rf"^\W*(?:(?:{SCOPE_LEAD_DE}|(?:For\s+the\s+purposes\s+of|In)\s+this\s+\w+),?\s+)?(?:[Tt]he\s+(?:term|word|expression)\s+)?{QUOTED_TERM}")
CONDITION_START = forms.CONDITION
DE_DETERMINER = r"(?:der|die|das|den|dem|ein|eine|einen|jeder|jede|jedes|jeden|alle|diejenigen?)\b"


def _explained(term: str, rule: str, m: re.Match[str], group: str, original: Callable[[tuple[int, int]], tuple[int, int]],
               kind: str = "sentence", flags: tuple[str, ...] = ()) -> Hit:
    """The hit of a pattern whose `group` is the defining expression. One that breaks off with ":" ("gilt als frei, wenn:")
    goes on in the list below it, so only its start is settled here."""
    a, b = trimmed_span(m.string, m.start(group), m.end(group))
    if m.string[a:m.end(group)].rstrip().endswith(":"):
        return Hit(clean_term(term), kind, rule, flags, after=original((a, a + 1))[0])
    while b > a and m.string[b - 1] in ".;,":
        b -= 1
    return Hit(clean_term(term), kind, rule, flags, definiens=(original((a, b)),) if b > a else None)


def _formed(form: forms.Form, m: re.Match[str], positions: list[int], original: Callable[[tuple[int, int]], tuple[int, int]]) -> Hit:
    """The hit of a form of `forms`: the meaning runs to the end of its sentence, or is the range the form gives."""
    groups = m.groupdict()
    term, more = clean_term(m.group("t")), bool(groups.get("more") or groups.get("inc"))
    flags = ("deeming",) if form.deeming else ("extension",) if more else ()
    if forms.ANAPHORIC.match(m.group("d")):  # "Diese Größe wird hier als T bezeichnet": the sentence before states the meaning
        return Hit(term, "sentence", form.rule, (*flags, "anaphoric"), definiens=())
    if earlier := forms.SAME_SENTENCE.search(m.group("d")):  # "…, and that person is referred to as the “T”"
        return Hit(term, "parenthetical", form.rule, flags, definiens=(original(trimmed_span(m.string, m.start("d"), m.start("d") + earlier.start())),),
                   designates="clause")
    if m.end("d") == len(m.string) and not groups.get("d2"):
        return Hit(term, "sentence", form.rule, flags, after=positions[m.start("d")])
    return Hit(term, "sentence", form.rule, flags, definiens=tuple(original(trimmed_span(m.string, *m.span(g))) for g in ("d", "d2") if groups.get(g)))


def scoped(s: str, original: Callable[[tuple[int, int]], tuple[int, int]]) -> list[Hit]:
    """Definitions whose wording carries their scope: "Im Sinne dieser Vorschrift sind Lagerräume Räume, die …" (inverted,
    with a bare genus), "Im Sinne dieses Abschnitts ist ein Klangspeicher dicht, wenn …" (an adjective defined by its
    condition), "X, as used in this annex, means …", "The term X denotes …", "Als X wird Y bezeichnet"."""
    out = []
    if m := re.match(rf"^{SCOPE_LEAD_DE}(?:\s+[\w.§]+){{0,3}}?\s+(?:ist|sind)\s+(?:(?:der|die|das|ein|eine)\s+)?(?P<t>(?:[a-zäöüß]+\s+)?[A-ZÄÖÜ][\w-]*)"
                     r"\s+(?P<d>(?:[a-zäöüß][\w-]*e[rns]?\s+(?:(?:oder|und)\s+)?){0,3}[A-ZÄÖÜ][\w-]*\s*(?:,|\s(?:die|der|das|mit|aus|von|in|im|für|zur|zum|zu|deren|dessen|welche|ohne|bei|nach|auf|an|am)\b).*)$", s, re.S):
        if not NOT_A_DEFINIENS.match(m.group("d")) and not MODAL.search(_main_clause(m.group("d"))):
            out.append(_explained(m.group("t"), "scoped-inverted", m, "d", original))
    for lead, verb in ((SCOPE_LEAD_DE + r"\s+", r"(?:ist|sind)"), (SCOPE_LEAD_EN, r"(?:is|are)")):
        if m := re.match(rf"^{lead}{verb}\s+(?:(?:ein|eine|der|die|das|jeder|jede|jedes)\s+)?(?P<n>(?:[a-zäöüß]+\s+)?[A-ZÄÖÜ][\w-]*)\s+(?P<t>[a-zäöüß][\w-]+)"
                         rf"\s*,\s*(?P<d>{CONDITION_START}.+)$", s, re.S) if verb.startswith("(?:ist") else \
                re.match(rf"^{lead}(?:an?|the|any)\s+(?P<n>[a-z][\w-]*(?:\s[a-z][\w-]*)?)\s+{verb}\s+(?P<t>[a-z][\w-]+)\s*,?\s+(?P<d>{CONDITION_START}.+)$", s, re.S):
            out.append(_explained(m.group("t"), "adjective-definition", m, "d", original))
    if m := re.match(r"^(?P<t>[A-Z]?[a-z][\w-]*(?:\s[a-z][\w-]*){0,3}),\s+(?:as\s+used\s+in|for\s+the\s+purposes\s+of|within\s+the\s+meaning\s+of)\s+"
                     r"this\s+\w+,\s+(?P<v>(?:also\s+)?(?:means|includes?|is|are))\s+(?P<d>.+)$", s, re.S):
        if not NOT_A_DEFINIENS.match(m.group("d")) and not MODAL.search(s):
            extension = "includ" in m.group("v") or m.group("v").startswith("also")
            out.append(_explained(m.group("t"), "scope-means", m, "d", original, flags=("extension",) if extension else ()))
    # "Für die Zwecke dieses Anhangs bezeichnet Prüfmuster einen …", "… bedeutet ein ausgeglichener Speicher, dass …", "In diesem
    # Abschnitt bezeichnet t die Temperatur …", "In this subclause, r denotes the internal radius …": a term the unit fixes
    if m := re.match(rf"^(?:{SCOPE_LEAD_DE}|(?:In|Für)\s+(?:diesem|dieser)\s+\w+),?\s+(?:bezeichnet|bedeutet)\s+(?:(?:ein|eine|der|die|das)\s+)?"
                     rf"(?P<t>{LEGEND_SYMBOL}|(?:[a-zäöüß]+\s+)?[A-ZÄÖÜ][\w-]*)\s*,?\s+(?P<d>(?:einen|eine|ein|den|die|das|der|dass|jede[nrs]?)\b.+)$", s, re.S) \
            or re.match(rf"^{SCOPE_LEAD_EN}(?P<t>{LEGEND_SYMBOL})\s+(?:denotes|means|is)\s+(?P<d>.+)$", s, re.S):
        symbol = bool(re.fullmatch(LEGEND_SYMBOL, m.group("t"))) and not m.group("t")[1:].islower()
        out.append(_explained(m.group("t"), "scoped-bezeichnet", m, "d", original, "symbol" if symbol else "sentence"))
    if m := re.match(rf"^(?:{SCOPE_LEAD_EN})?[Tt]he\s+term\s+(?P<t>[a-z][\w-]*(?:\s[a-z][\w-]*){{0,3}}?)\s+(?:means|shall\s+mean|denotes|refers\s+to|is\s+used\s+for)\s+(?P<d>.+)$",
                     s, re.S):
        out.append(_explained(m.group("t"), "the-term", m, "d", original))
    if m := re.match(r"^Als\s+(?P<t>(?:[a-zäöüß]+\s+)?[A-ZÄÖÜ][\w-]*)\s+(?:(?:wird|werden)\s+(?P<d>.+?)\s+bezeichnet\s*[.;]?$|bezeichnet\s+man\s+(?P<e>.+)$)", s, re.S):
        out.append(_explained(m.group("t"), "als-wird-bezeichnet", m, "d" if m.group("d") else "e", original))
    elif m := re.match(rf"^(?P<d>(?:Die|Der|Das|Ein|Eine)\s+.+?|{forms.BARE_CLASS},)\s+(?:wird|werden)\s+als\s+(?P<t>(?:[a-zäöüß]+\s+)?[A-ZÄÖÜ][\w-]*)\s+bezeichnet\s*[.;]?$", s, re.S):
        out.append(_explained(m.group("t"), "als-bezeichnet", m, "d", original))
    return out


def deemed(s: str, original: Callable[[tuple[int, int]], tuple[int, int]]) -> list[Hit]:
    """Deemings ("gilt als") outside a definitions unit: "Als X gilt (auch) Y", "In diesem Anhang gilt als X jeder …",
    "gilt ein N als ADJ, wenn …" (also after a fronted "Sofern …," and with "im Sinne von …" after the term), "a sieve
    is considered blinded when …". They extend or fix the meaning of a term:
    supplementary. A deeming with a definite subject ("Die Anzeige gilt als erteilt, wenn …") is a legal fiction about
    one thing, not about a term, and is not read."""
    out = []
    if (m := re.match(rf"^Als\s+(?P<t>(?:[a-zäöüß]+\s+)?[A-ZÄÖÜ][^,;]{{1,80}}?)\s+(?:gilt|gelten)(?:\s+auch)?(?:\s*,\s*|\s+)(?P<d>(?:{DE_DETERMINER}|wer\b|{forms.BARE_CLASS}).*)$", s, re.S)) \
            and not re.search(rf"\b{NEGATION_WORD}\b", m.group("t")):
        term = re.sub(r"\s+(?:im\s+Sinne|für\s+(?:die\s+)?Zwecke)\s+.*$", "", m.group("t"), flags=re.S)  # the scope phrase is not the term
        out.append(_explained(term, "als-gilt", m, "d", original, "deeming", ("deeming",)))
    if m := re.match(rf"^(?:{SCOPE_LEAD_DE}\s+|(?:In|Für)\s+(?:diesem|dieser|diesen)\s+\w+\s+|Abweichend\s+von\s+[^,]{{1,40}}?\s+)?(?:gilt|gelten)\s+"
                     rf"(?:(?:in|für)\s+(?:diesem|dieser)\s+\w+\s+)?als\s+(?P<t>(?:[a-zäöüß]+\s+)?[A-ZÄÖÜ][\w-]*)\s+(?:auch\s+)?(?P<d>{DE_DETERMINER}.+)$", s, re.S):
        out.append(_explained(m.group("t"), "gilt-als-pre", m, "d", original, "deeming", ("deeming",)))
    adjective = (rf"^(?:(?:In|Für)\s+(?:diesem|dieser)\s+\w+\s+|(?:Sofern|Soweit|Wenn|Falls)\s[^;]+?,\s+)?(?:gilt|gelten)\s+(?:ein|eine|jeder|jede|jedes)\s+"
                 rf"(?P<n>(?:[a-zäöüß]+\s+)?[A-ZÄÖÜ][\w-]*)\s+als\s+(?P<t>(?:[a-zäöüß][\w-]+\s+)?[a-zäöüß][\w-]+)"
                 rf"(?:\s+im\s+Sinne\s+(?:von|des|der)\s+[^,;]{{1,80}}?)?\s*,\s*(?P<d>{CONDITION_START}.+)$",
                 rf"^(?:Ein|Eine|Jeder|Jede|Jedes)\s+(?P<n>(?:[a-zäöüß]+\s+)?[A-ZÄÖÜ][\w-]*)\s+(?:gilt|gelten)\s+als\s+"
                 rf"(?P<t>(?:(?!nicht\b)[a-zäöüß][\w-]+\s+)?[a-zäöüß][\w-]+)(?:\s+im\s+Sinne\s+(?:von|des|der)\s+[^,;]{{1,80}}?)?\s*,\s*"
                 rf"(?P<d>{CONDITION_START}.+)$",
                 rf"^(?:{SCOPE_LEAD_EN})?(?:[Aa]n?|[Aa]ny)\s+(?P<n>[a-z][\w-]*(?:\s[a-z][\w-]*)?)\s+(?:is|are|shall\s+be)\s+(?:considered|deemed|regarded\s+as)\s+"
                 rf"(?:to\s+be\s+)?(?P<t>[a-z][\w-]+)\s*,?\s+(?P<d>{CONDITION_START}.+)$")
    for rx in adjective:
        if m := re.match(rx, s, re.S):
            out.append(_explained(m.group("t"), "deemed-adjective", m, "d", original, "deeming", ("deeming",)))
            break
    # "X, die …, gelten ebenfalls als T (im Sinne dieser Richtlinie)", "X also count as T": a further class of things is T
    also = (r"^(?P<d>(?:(?:Ein|Eine)\s+)?[A-ZÄÖÜ][^;:]{2,300}?)\s+(?:gilt|gelten)\s+(?:auch|ebenfalls|ferner)\s+als\s+"
            r"(?P<t>(?:[a-zäöüß]+\s+)?[A-ZÄÖÜ][\w-]*)(?:\s+im\s+Sinne\s+[^,;]{1,80}?)?\s*[.;]?\s*$",
            r"^(?P<d>[A-Z][^;:]{2,300}?)\s+(?:(?:also|likewise)\s+(?:counts?|qualif(?:y|ies))\s+as|(?:is|are|shall\s+be)\s+also\s+"
            r"(?:considered|deemed|regarded|treated)\s+(?:as|to\s+be))\s+(?:an?\s+)?(?P<t>[a-z][\w-]*(?:\s[a-z][\w-]*){0,2}?)"
            r"(?:\s+(?:for\s+the\s+purposes?\s+of|within\s+the\s+meaning\s+of)\s+[^,;]{1,80}?)?\s*[.;]?\s*$")
    for rx in also:
        if (m := re.match(rx, s, re.S)) and m.group("d").split()[0].lower() not in NOT_A_SUBJECT - {"ein", "eine"}:
            out.append(_explained(m.group("t"), "also-deemed", m, "d", original, "deeming", ("deeming",)))
            break
    out += scoped_deeming(s, original)
    # "Nimmt eine Stelle … wahr, ist sie insoweit T im Sinne dieses Gesetzes", "Where a body …, it is to that extent a T
    # within the meaning of this Act": what the fronted clause describes is T here
    classified = (r"^(?P<d>[A-ZÄÖÜ][^;:]{10,300}?),\s+(?:ist|sind)\s+(?:sie|er|es)\s+(?:(?:insoweit|auch|ebenfalls)\s+)?"
                  r"(?P<t>(?:[a-zäöüß]+\s+)?[A-ZÄÖÜ][\w-]*)\s+im\s+Sinne\s+(?:dieses|dieser)\s+\w+\s*[.;]?\s*$",
                  r"^(?P<d>(?:Where|If|When)\s[^;:]{10,300}?),\s+(?:it|they)\s+(?:is|are|shall\s+be)\s+(?:(?:to\s+that\s+extent|also)\s+)?(?:an?\s+)?"
                  r"(?P<t>[a-z][\w-]*(?:\s[a-z][\w-]*){0,2}?)\s+(?:within\s+the\s+meaning\s+of|for\s+the\s+purposes?\s+of)\s+this\s+\w+\s*[.;]?\s*$")
    for rx in classified:
        if m := re.match(rx, s, re.S):
            out.append(_explained(m.group("t"), "classified-as", m, "d", original, "deeming", ("deeming",)))
            break
    return out


SCOPE_OF_DEEMING = r"(?:im\s+Sinne|für\s+(?:die\s+)?Zwecke)\s+(?:dieses|dieser)\s+\w+"
# a noun with its attributes in the nominative ("anerkannte unabhängige Prüfstelle"), not the next predicate ("und trägt dessen Pflichten")
DEEMED_TERM = r"(?:(?!(?:der|die|das|eine?[rs]?|diese[rs]?)\b)[a-zäöüß][\w-]*e[rs]?\s+){0,2}[A-ZÄÖÜ][\w-]*"
SCOPED_DEEMING = (
    re.compile(rf"^(?:Nur\s+)?(?P<d>[^;:]{{3,300}}?)\s+(?:gilt|gelten)\s+(?:{SCOPE_OF_DEEMING}\s+als\s+(?:eine?\s+)?(?P<t>{DEEMED_TERM}(?:(?:,|\s+oder|\s+und)\s+{DEEMED_TERM})*)"
               rf"|als\s+(?:eine?\s+)?(?P<t2>{DEEMED_TERM})\s+{SCOPE_OF_DEEMING})(?=[\s,.;]|$)", re.S),
    re.compile(r"^(?:Only\s+)?(?P<d>(?:[Aa]n?|[Aa]ny|[Ee]very|[Ss]uch)\s[^;:]{3,300}?)\s+(?:is|are|shall(?:\s+only)?\s+be)\s+(?:considered|deemed|regarded\s+as|treated\s+as)\s+"
               r"(?:to\s+be\s+)?(?:an?\s+)?(?P<t>[a-z][\w-]*(?:\s[a-z][\w-]*){0,2}?)\s+for\s+the\s+purposes?\s+of\s+this\s+\w+", re.S))
DEFINITE_SUBJECT = re.compile(r"^(?:der|die|das|dies\w*|sie|er|es|the|this|these)\b", re.I)
ANAPHORIC = re.compile(r"^(?:eine?\s+)?(?:solche[nrs]?|derartige[nrs]?)\b|^such\b", re.I)


def scoped_deeming(s: str, original: Callable[[tuple[int, int]], tuple[int, int]]) -> list[Hit]:
    """"Ein Vermieter oder Verwalter gilt als Betreiber für die Zwecke dieser Verordnung, wenn er …", "A dealer shall be
    considered a producer for the purposes of this Directive, where …": the text itself says for which instrument the
    class of things counts as T. The meaning is that class with its condition. With an anaphoric subject ("Nur eine solche
    Stelle gilt für die Zwecke … als T") the sentence before states it, and the meaning stays open here."""
    for rx in SCOPED_DEEMING:
        if not (m := rx.match(s)) or DEFINITE_SUBJECT.match(m.group("d")):
            continue
        terms = m.group("t") or m.group("t2")
        parts = [trimmed_span(s, *m.span("d"))]
        condition = re.search(rf"(?P<alternative>\b(?:oder|und|or|and))?,\s+(?=(?:nur\s+)?{CONDITION_START})", s[m.end():])
        # "… and has the duties for X or, where …, for Y": says for what the duties hold, not when the class counts as T
        if condition and not condition.group("alternative"):
            a, b = m.end() + condition.end(), len(s.rstrip().rstrip(".;"))
            parts += [(a, b)] if b > a else []
        meaning = () if ANAPHORIC.match(m.group("d")) else tuple(original(p) for p in parts)
        flags = ("deeming", "anaphoric") if not meaning else ("deeming",)
        return [Hit(t.strip(), "deeming", "scoped-deeming", flags, definiens=meaning) for t in re.split(r",\s+|\s+(?:oder|und)\s+", terms)]
    return []


# ── classifications: "Kammern sind helle Kammern, wenn …; im Übrigen sind sie Dunkelkammern" ─────────────────────────────
CLASSIFICATION = re.compile(rf"^{ARTICLE}(?P<s>[A-ZÄÖÜ][\w-]*)\s+(?:ist|sind)\s+(?:(?:ein|eine)\s+)?"
                            rf"(?P<t>(?:[a-zäöüß][\w-]*\s+){{1,2}}(?P<h>[A-ZÄÖÜ][\w-]*))\s*,\s*(?P<d>{CONDITION_START})")
COMPLEMENT_LEAD = re.compile(r"(?P<c>[Ii]m\s+Übrigen|[Aa]ndernfalls|[Aa]nsonsten|[Ss]onst)\s+(?:ist|sind)\s+(?:sie|er|es)\s+")
COMPLEMENT = re.compile(rf"^{COMPLEMENT_LEAD.pattern}(?:(?:ein|eine)\s+)?(?P<t>(?:[a-zäöüß][\w-]*\s+){{0,2}}[A-ZÄÖÜ][\w-]*)\s*[.;]?\s*$")
COMMA_COMPLEMENT = re.compile(rf",\s+(?={COMPLEMENT_LEAD.pattern})")  # the other branch after a comma instead of a semicolon


class Classification(NamedTuple):
    term: str  # the class the condition defines ("helle Kammern")
    subject: tuple[int, int]  # the kind that is sorted ("Kammern"): its range in the sentence
    after: int  # where the condition starts in the sentence


def classification(sentence: str) -> Classification | None:
    """"Kammern sind helle Kammern, wenn sie ein Fenster haben": the subject is the kind that is sorted, not a defined
    term. The predicate, the same noun with an attributive adjective, names the class, and the condition defines it."""
    lead = len(sentence) - len(sentence.lstrip())
    s, positions = _cleaned(sentence[lead:])
    m = CLASSIFICATION.match(s)
    if not m or stem(m.group("s")) != stem(m.group("h")) or m.group("s").lower() in NOT_A_SUBJECT:
        return None
    if not all(_adjective(w) for w in m.group("t").split()[:-1]):
        return None
    return Classification(m.group("t"), (lead + positions[m.start("s")], lead + positions[m.end("s") - 1] + 1), lead + positions[m.start("d")])


def complement(clause: str) -> tuple[str, tuple[int, int]] | None:
    """"…; im Übrigen sind sie Dunkelkammern", "Andernfalls ist er ein Nebenraum": the class of everything of the kind
    that the classification before it does not sort into its class. (term, the range of "im Übrigen" in the clause)."""
    lead = len(clause) - len(clause.lstrip())
    s, positions = _cleaned(clause[lead:])
    m = COMPLEMENT.match(s)
    return (m.group("t"), (lead + positions[m.start("c")], lead + positions[m.end("c") - 1] + 1)) if m else None


def trimmed_span(s: str, a: int, b: int) -> tuple[int, int]:
    while a < b and s[a] in " ,;:":
        a += 1
    while b > a and s[b - 1] in " ,;:":
        b -= 1
    return a, b


def _clause(sentence: str, position: int) -> tuple[int, int]:
    """The ';'-delimited clause of the sentence around `position`."""
    a = sentence.rfind("; ", 0, position)
    b = sentence.find("; ", position)
    return (0 if a < 0 else a + 2), (len(sentence) if b < 0 else b + 1)


# ── Klammerdefinitionen: "… bauliche Anlagen (Fliegende Bauten)" ─────────────────────────────────────────────────────
NOT_ADJECTIVES = {"insbesondere", "gegebenenfalls", "erforderlichenfalls", "beispielsweise", "ausnahmsweise", "jeweilige", "sonstige",
                  "andere"}


def _adjective(word: str) -> bool:
    return bool(re.fullmatch(r"[a-zäöüß][\w-]{2,}(?:e|er|es|en|em)", word)) and word not in NOT_ADJECTIVES


NOT_GRADING = {"nicht", "einschließlich", "ausschließlich", "zuzüglich", "abzüglich", "vorbehaltlich", "hinsichtlich", "bezüglich", "anlässlich",
               "lediglich", "nämlich", "namentlich"}  # prepositions and particles with an adverb's ending


def _graded(word: str, following: str) -> bool:
    """"(mehrfach kombinierte Maschine)", "(ständig bewachter Turm)": an uninflected adverb of degree or manner directly
    before a participle is part of the designation. "(einschließlich ihrer Abschlüsse)" and "(beispielsweise …)" add or
    list things; they name nothing."""
    adverb = word in ADVERBS_BEFORE_ADJECTIVE or bool(re.fullmatch(r"[a-zäöüß]{3,}(?:lich|ig|isch|bar|sam|haft|fach)", word))
    return adverb and word not in NOT_GRADING and bool(re.fullmatch(PARTICIPLE_ENDING + r"[mrs]?", following))


ABBREVIATION = re.compile(r"\((?P<x>[A-ZÄÖÜ]{2,7}s?)\)(?!\s*(?:Nr\.|No\.?|\d))")
# the start of the words an abbreviation can stand for: after a bracket, a comma, "z. B." or "in Form von"
ABBREVIATED_FROM = re.compile(r"(?:[\[\]()]|,\s|[„“”\"]|\bz\.\s*B\.|\be\.\s*g\.|\b[Ii]n\s+Form\s+(?:von|einer|eines)\b|\bin\s+the\s+form\s+of\b)\s*")
# a proper name — an act or treaty, an institution, a name with a capitalised adjective of origin — is no defined concept
NAME = re.compile(r"(?i:\b[\w-]*(?:gesetz(?:es|buch|buchs|buches)?|verordnung|richtlinie|ordnung|vertrag|vertrags|übereinkommen|institut|instituts|anstalt|"
                  r"agentur|behörde|verband|verein|kommission|union|gemeinschaft|genossenschaft|republik|organisation|komitee|ausschuss|ausschusses|ministerium|"
                  r"act|regulation|directive|treaty|convention|institute|agency|office|authority|commission|committee|association|union|"
                  r"organi[sz]ation|(?<!ges)amt|parlament|(?:handels|handwerks|ärzte|architekten|ingenieur|anwalts)kammer)(?:e?s)?\b)|"
                  # an institution with its name after it: "Forschungsgesellschaft Landschaftsbau", "Gebäudemanagement Musterland"
                  r"(?i:gesellschaft|management|amt|zentrum|stiftung|dienst)\s+[A-ZÄÖÜ][a-zäöüß]|\b(?:Bund|Rat)(?:e?s)?\s+(?:der|des|für)\s|\b[A-ZÄÖÜ][a-zäöüß-]*(?:isch|ional|eutsch|European|International|National)(?:e[mnrs]?)?\s+[A-ZÄÖÜ]")


# the one named system, register or programme that a text refers to, as opposed to a kind of thing it introduces
SYSTEM_NOUN = (r"(?:system|register|portal|netz|netzwerk|programm|verzeichnis|kataster|archiv|datenbank|plattform|fonds|"
               r"network|programme|database|platform|registry|fund)s?")
INSTITUTION_NOUN = (r"(?:tribunal|court|council|board|service|scheme|centre|ministry|department|foundation|agency|office|authority|commission|"
                    r"committee|organi[sz]ation|association|institute|union|parliament|executive|states|kingdom|republic)")
KNOWN_ONE = re.compile(r"\b(?:das|dem|des|die|der|im|vom|zum|zur|beim|ins|the)\s+$", re.I)  # before the long form: the text treats it as known
PLURAL_ARTICLE = re.compile(r"\bdie\s+$", re.I)
# "Zentrale Meldestelle", "Landesweites Register" inside a sentence: German capitalises an adjective only in a proper name
CAPITALISED_ADJECTIVE = re.compile(r"\b[A-ZÄÖÜ][a-zäöüß-]{2,}(?:e[rsmn]?)\s+(?=[A-ZÄÖÜ][a-zäöüß])")
# "Förderplan Nachhaltige Häfen": the same after another noun, for endings that only adjectives have
ADJECTIVE_IN_NAME = re.compile(r"[a-zäöüß]\s+(?!Anzeige)[A-ZÄÖÜ][a-zäöüß-]+(?:ig|lich|isch|bar|sam|haft)e[rsmn]?\s+[A-ZÄÖÜ][a-zäöüß]")
# "the National Register of Market Traders": every word of a definite phrase capitalised
EN_TITLE = re.compile(r"\b[Tt]he\s+(?P<n>[A-Z][\w-]*(?:\s+(?:(?:of|for|on|in|and|the)\s+)*[A-Z][\w-]*)+)\s*$")


NAMED_AFTER = re.compile(rf"\b{INSTITUTION_NOUN}\s+(?:for|of|on)\s+$", re.I)  # "the Department for [Digital, Culture and Sport]"
REFERENCE_ENTRY = re.compile(r"^\s*\[[\w.\s-]{1,8}\]\s")  # "[i.21] XYZ: "Title (ABC)"": an entry of a list of references
QUANTITY = re.compile(r"(?:^|\s)\d[\d.,]*\s+$")
NOT_IN_LONG_FORM = re.compile(r"[\[\]():;„“”\"]")


def _initials(x: str, s: str, b: int) -> int | None:
    """The start of the shortest run of words before position b whose initials spell the abbreviation in order, also across
    commas and small words: "Ministeriums für Bildung, Jugend und Sport" (MBJS), "Software Bill of Materials" (SBOM). At
    least half of its main words (the capitalised ones, if any) have to give a letter."""
    first = max((m.end() for m in NOT_IN_LONG_FORM.finditer(s, 0, b)), default=0)
    words = [(m.start(), m.group()) for m in re.finditer(r"[^\W\d_]+", s[first:b])]
    letters = x.rstrip("s").casefold()
    for k in range(len(words) - 2, max(-1, len(words) - 4 * len(letters) - 1), -1):
        run = [w for _, w in words[k:]]
        if run[0][0].casefold() != letters[0] or run[0] in SMALL_WORDS:
            continue
        rest = iter(w[0].casefold() for w in run[1:])
        main = [w for w in run if w[0].isupper()] or [w for w in run if w not in SMALL_WORDS]
        if all(c in rest for c in letters[1:]) and len(letters) * 2 >= len(main):
            return first + words[k][0]
    return None


def _proper_name(s: str, a: int, b: int, spelled: bool, lang: str) -> bool:
    """Whether the words s[a:b] before an abbreviation name one individual (a register, an institution, a programme), not
    a kind of thing. The signs are general: a capitalised adjective inside a German sentence, a definite English phrase
    in title case for a system or institution, or a definite singular system whose abbreviation does not spell its words
    (it is a name of its own)."""
    if NAMED_AFTER.search(s[:a]):
        return True
    if lang == "en":
        title = EN_TITLE.search(s[:b])
        return bool(title and re.search(rf"\b(?:{SYSTEM_NOUN}|{INSTITUTION_NOUN})\b", title.group("n"), re.I))
    if ADJECTIVE_IN_NAME.search(s, a, b):
        return True
    adjective = CAPITALISED_ADJECTIVE.match(s, a) if spelled else CAPITALISED_ADJECTIVE.search(s, a, b)
    if adjective and adjective.start() > 0 and s[:adjective.start()].rstrip()[-1:] not in {"", ".", ":", ";", "(", "[", "„", "“", '"'}:
        return True
    article = KNOWN_ONE.search(s[:a]) or KNOWN_ONE.match(s, a)
    head = re.match(rf"(?:[\w-]+\s+){{0,3}}?[\w-]*{SYSTEM_NOUN}\b", s[a:b], re.I)
    return bool(article and head and not spelled and not (PLURAL_ARTICLE.search(s[:a]) and not re.search(r"(?:datenbank|plattform)\b", head.group(0), re.I)))


def abbreviations(s: str, lang: str):
    """(abbreviation, range of its long form, position of its bracket) for each "long form (XYZ)" in running text. Two
    letters have to be letters of the long form; a longer one may abbreviate its name in another language, unless the
    words name one individual system."""
    if REFERENCE_ENTRY.match(s):
        return
    for m in ABBREVIATION.finditer(s):
        x, lead = m.group("x"), [b.end() for b in ABBREVIATED_FROM.finditer(s, 0, m.start())]
        found = antecedent(s, m.start(), x, lang, lead[-1] if lead else 0)
        if found is None or found.designates != "phrase":
            continue
        a, b = found.parts[0]
        spelled = [w.start() for w in re.finditer(r"(?<![\w-])\w[\w-]*", s[:b]) if w.start() >= a and w.group()[0].casefold() == x[0].casefold()
                   and w.group() not in SMALL_WORDS and abbreviates(x, s[w.start():b])]
        conjuncts = list(re.finditer(r"\b[A-ZÄÖÜ][\w-]*\w\s+(?:und|oder|sowie|and|or)\s+", s[a:b]))
        if spelled:  # the shortest long form that spells the letters: "die Güte der [photometrischen Verträglichkeit] (PV)"
            a = spelled[-1]
        elif (run := _initials(x, s, b)) is not None:  # a longer name: "Ministeriums für Bildung, Jugend und Sport (MBJS)"
            a, spelled = run, [run]
        elif conjuncts:  # "Tastschalter sowie regeltechnische Einrichtungen (XYZ)": the last conjunct is meant
            a += conjuncts[-1].end()
        if number := re.match(r"[\d.]+\s+", s[a:b]):  # a heading number is no part of the long form
            a += number.end()
        b -= len(s[a:b]) - len(s[a:b].rstrip(" -"))
        if NAME.search(s[a:b]) or not re.search(r"[a-zäöüß]{3}", s[a:b]) or _proper_name(s, a, b, bool(spelled), lang):
            continue
        if QUANTITY.search(s[:a]) and " " not in s[a:b] and b - a < 12:
            continue  # "50 Euro (EUR)": a unit
        # letters that the words do not explain: only for three letters or more and a specific name (several words or a long
        # compound, not "Beginn 12 Uhr mittags (XYZ)"), not for an ordinance ("PrüfVO") or an identifier
        if spelled or (len(x.rstrip("s")) > 2 and not x.endswith("VO") and not re.search(r"\d", s[a:b]) and (" " in s[a:b] or b - a >= 12)
                       and not re.match(rf"(?:als|wenn|{PREPOSITION})\s", s[a:b], re.I)):
            yield x, (a, b), m.start()


def parentheticals(s: str):
    """(term, position) for each parenthesis that designates the words before it; abbreviations of names, citations,
    identifiers, placeholders and enumerated items are not designations."""
    for m in re.finditer(r"\(([^()]{2,70})\)", s):
        x = m.group(1).strip()
        words = x.split()
        if not words or len(words) > 6 or re.search(r"[\d§,;:/„“\"‚‘«]|\b(?:ABl|OJ|vgl|siehe|see|Nr|EU|EG|EWG|Art|ggf|z\.\s*B)\b", x):
            continue
        if re.fullmatch(r"[A-ZÄÖÜ][A-Za-zÄÖÜäöü]{0,9}", x) and sum(ch.isupper() for ch in x) >= 2:
            continue  # abbreviation of a name ("BauGB")
        if re.fullmatch(r"(?:[A-Z]|[IVX]+|\d+)", words[-1]) and len(words) > 1:
            continue  # an identifier ("Modul A")
        if re.match(r"^\s*\(?(?:ABl|OJ)\b", s[m.end():m.end() + 6]):
            continue  # a title qualifier inside a citation "(Neufassung) (ABl. ...)"
        before = s[:m.start()].rstrip()
        if not before or not re.search(r"[A-Za-zÄÖÜäöüß]$", before):
            continue
        previous = re.search(r"([\w-]+)$", before).group(1)  # type: ignore[union-attr]  # the regex above ensures a word
        if x.casefold() in previous.casefold() or re.fullmatch(r"(?:[A-Z]|[IVX]+|\d+)", previous):
            continue
        if len(before.split(",")[-1].split()) == 1:
            continue  # one word of an enumeration "Ökologie, Fremdsprachen (Fachwortschatz)"
        if re.search(r"\s[–-]\s*[A-ZÄÖÜ][A-Za-zÄÖÜäöü]*[A-ZÄÖÜ]\w*$", x):
            continue  # a short title with its abbreviation "(Beispielgesetz – BspG)"
        if re.search(r"\b(?:nach|gemäß|laut|im|in|des|der)$", before) or x.endswith("-") or \
                re.match(r"(?:Modul|Module|Anhang|Annex|Artikel|Article|hereinafter|hereafter|im\s+Folgenden|nachstehend)\b", x, re.I):
            continue  # placeholder after a preposition, cut compound, identifier, or a form handled by its own rule
        if words[0].lower() in {"unter", "mit", "ohne", "bei", "nach", "gemäß", "für", "zur", "zum", "siehe", "with", "without", "under"}:
            continue
        graded = {k for k in range(len(words) - 1) if _graded(words[k], words[k + 1])}
        if words[0][0].islower() and not _adjective(words[0]) and 0 not in graded:
            continue
        if any(w[0].islower() and w not in {"und", "oder", "der", "des", "für", "von", "and", "or", "of"} and not _adjective(w) and k not in graded
               for k, w in enumerate(words[1:], 1)):
            continue
        if not any(w[0].isupper() for w in words):
            continue
        yield x, m.start()


# ── symbols ───────────────────────────────────────────────────────────────────────────────────────────────────────────
def symbol_line(text: str) -> tuple[str, str | None] | None:
    """(symbol, gloss) of a line "d diameter of the wheel", "N = Anzahl" or "R e/t (Elastizitätsgrenze) bezeichnet ..." in a symbols
    unit; prose lines that open with an ordinary word are not symbols."""
    m = re.match(r"^\s*(?P<s>[A-Za-zα-ωΑ-Ω][\w′']{0,3}(?:\s?[a-z0-9]{1,3}/[a-z0-9]{1,3})?)(?:\s*[=:–—]\s*|\s+)(?P<m>[(a-zäöüA-ZÄÖÜ][^\s].{2,})$", text)
    if not m:
        return None
    symbol = m.group("s")
    if re.fullmatch(r"[A-ZÄÖÜ][a-zäöüß]{2,}", symbol) or re.fullmatch(r"[a-zäöüß]{3,}", symbol):
        return None
    if not re.search(r"[^\W\d_]{3,}", m.group("m")):
        return None  # "S = (3 a + b) / (c + 1)": an equation, not an explanation
    gloss = re.match(r"\(([^)]{2,40})\)", m.group("m"))
    return symbol, gloss.group(1) if gloss else None


# ── the antecedent of a designation: "… der Ausbreitung von Feuer und Rauch (Brandausbreitung)" ───────────────────────
DETERMINERS = {"der", "die", "das", "des", "dem", "den", "ein", "eine", "einer", "eines", "einem", "einen", "jede", "jeder", "jedes",
               "jedem", "jeden", "alle", "aller", "allen", "diese", "dieser", "dieses", "diesem", "diesen", "kein", "keine", "keiner",
               "keines", "keinem", "keinen", "ihre", "ihrer", "ihres", "ihrem", "ihren", "seine", "seiner", "seines", "seinem", "seinen"}
GENITIVE_DETERMINERS = {"der", "des", "eines", "einer", "aller"}
PREPOSITIONS = {"an", "am", "ans", "auf", "aus", "bei", "beim", "bis", "durch", "für", "gegen", "in", "im", "ins", "mit", "nach", "ohne",
                "über", "um", "unter", "von", "vom", "vor", "zu", "zum", "zur", "zwischen", "gemäß", "wegen", "während", "innerhalb",
                "außerhalb", "oberhalb", "unterhalb", "hinsichtlich", "bezüglich", "entlang", "seitens", "infolge", "aufgrund"}
CONJUNCTIONS = {"und", "oder", "sowie", "bzw.", "beziehungsweise"}
SUBORDINATORS = {"dass", "wenn", "soweit", "sofern", "weil", "ob", "damit", "nachdem", "bevor", "indem", "falls", "wer", "wo"}
RELATIVE_PRONOUNS = {"der", "die", "das", "dem", "den", "deren", "dessen", "denen", "welche", "welcher", "welches", "welchem", "welchen"}
ADVERBS_BEFORE_ADJECTIVE = {"sicher", "besonders", "ausschließlich", "nicht", "überwiegend", "vorwiegend", "teilweise", "ganz", "voll",
                            "dauerhaft", "ständig", "vorübergehend", "fest", "allgemein", "unmittelbar", "mittelbar", "baulich",
                            "technisch", "rechtlich", "gewerblich", "öffentlich", "privat", "selbst", "frei", "eigens",
                            "herab", "herunter", "heraus", "hinaus", "hinab"}
EN_STOPS = {"the", "a", "an", "any", "each", "every", "such", "this", "that", "these", "those", "its", "their", "our", "his", "her",
            "of", "for", "to", "in", "on", "with", "by", "from", "at", "under", "without", "within", "into", "onto", "over", "between",
            "through", "about", "against", "during", "via", "is", "are", "was", "were", "be", "been", "shall", "may", "must", "will",
            "can", "has", "have", "had", "does", "do", "which", "who", "that", "and", "or"}
SMALL_WORDS = EN_STOPS | PREPOSITIONS | DETERMINERS
TOKEN = re.compile(r"\([^()]*\)|[,;:]|[^\s,;:()„“”\"‚‘’«»]+")


class Antecedent(NamedTuple):
    parts: tuple[tuple[int, int], ...]  # ranges of the cleaned sentence (a relative clause may be extraposed: two parts)
    designates: str  # phrase | clause
    reasons: tuple[str, ...] = ()


def _tokens(s: str, start: int, end: int) -> list[tuple[str, int, int]]:
    return [(m.group(), m.start(), m.end()) for m in TOKEN.finditer(s, start, end)]


def _noun(w: str) -> bool:
    return bool(w) and (w[0].isupper() or w[0].isdigit()) and w not in {"(", ")"}


AUXILIARIES = {"müssen", "können", "dürfen", "sollen", "werden", "haben", "sein", "wollen", "mögen", "worden", "geworden", "gewesen"}


def _attributive(w: str) -> bool:
    return bool(re.fullmatch(r"[a-zäöüß][\w-]{2,}(?:e|er|es|en|em)", w)) and w not in NOT_ADJECTIVES | DETERMINERS | PREPOSITIONS \
        and w.casefold() not in FINITE_VERBS | AUXILIARIES


def _adverb(w: str) -> bool:
    return w in ADVERBS_BEFORE_ADJECTIVE or bool(re.fullmatch(r"[a-zäöüß]{3,}(?:lich|ig|isch|bar|sam|haft|weise|fach)", w))


def _quantity(toks: list[tuple[str, int, int]], k: int) -> bool:
    w = toks[k][0]
    return w[:1].isdigit() or (len(w) <= 3 and k > 0 and toks[k - 1][0][:1].isdigit())


def _walk(toks: list[tuple[str, int, int]], j: int) -> int:
    """Index of the first word of the German noun phrase that ends with toks[j]: nouns with their attributive
    adjectives (and adverbs before them), genitive attributes, prepositional attributes, coordinated nouns and
    adjectives and a list that ends with "und"/"oder". The phrase's own article and a governing preposition are not part
    of it."""
    return _walk_edges(toks, j)[0]


def _walk_edges(toks: list[tuple[str, int, int]], j: int) -> tuple[int, int]:
    """(first word, leftmost token the walk accepted — an article or preposition before the first word)."""
    first, k, crossed = j, j - 1, False
    while k >= 0:
        w = toks[k][0]
        low = w.casefold()
        prev = toks[k - 1][0] if k > 0 else ""
        if w.startswith("("):  # a parenthesis inside the phrase ("Klangspeicher (3.1)") belongs to the word before it
            k -= 1
            continue
        if w == ",":  # only inside a list that ends with "und"/"oder": "A, B und C (T)"
            if _noun(prev) and any(t[0].casefold() in CONJUNCTIONS for t in toks[first:j + 1]):
                crossed, k = True, k - 1
                continue
            break
        right = toks[k + 1][0]
        coordinated = right.casefold() in CONJUNCTIONS and k + 2 <= j and _attributive(toks[k + 2][0])  # "identifizierte oder identifizierbare"
        if w.endswith("-") and right.casefold() in CONJUNCTIONS:  # "mess- und regeltechnische Einrichtungen"
            first, k = k, k - 1
            continue
        if _noun(w) or _quantity(toks, k) or (_attributive(w) and (_noun(right) or _attributive(right) or coordinated)):
            first, k = k, k - 1
            continue
        if _adverb(w) and _attributive(toks[k + 1][0]):
            first, k = k, k - 1
            continue
        if low in CONJUNCTIONS:
            if not crossed and (_noun(prev) or _attributive(prev) or prev.endswith("-")):
                k -= 1
                continue
            break
        if low in DETERMINERS:
            p = prev.casefold()
            listed = p == "," and k > 1 and _noun(toks[k - 2][0]) and any(t[0].casefold() in CONJUNCTIONS for t in toks[first:j + 1])
            if p in PREPOSITIONS or (p in CONJUNCTIONS and not crossed) or (low in GENITIVE_DETERMINERS and _noun(prev)) or listed:
                k -= 1
                continue
            break
        if low in PREPOSITIONS and k > 0 and (_noun(prev) or prev.casefold() in DETERMINERS or _quantity(toks, k - 1)):
            k -= 1
            continue
        break
    return first, k + 1


def _enumerated(toks: list[tuple[str, int, int]], k: int) -> bool:
    """", der Bedürfnisse … und der Erschließung": the comma at k continues an enumeration of noun phrases with the same
    article (the article is followed by a noun and recurs after a conjunction before the next comma)."""
    if k + 2 >= len(toks) or toks[k + 1][0].casefold() not in {"der", "die", "das", "dem", "den"} or not _noun(toks[k + 2][0]):
        return False
    art = toks[k + 1][0].casefold()
    for i in range(k + 3, len(toks) - 1):
        if toks[i][0] in ",;:":
            return False
        if toks[i][0].casefold() in CONJUNCTIONS and toks[i + 1][0].casefold() == art:
            return True
    return False


ACTION_NOUN = re.compile(r"(?:ung|ungen|betrieb|bau|vertrieb|gebrauch|einsatz|transport)$", re.I)  # a noun that names an action
ACTION_DESIGNATION = re.compile(r"(?:ung|ungen|ing|tion|ion|ieren|en)$", re.I)


def _past_action(toks: list[tuple[str, int, int]], first: int, last: int, term: str) -> int:
    """"die Errichtung und den Betrieb von Anlagen, die … (Sammler)", "den Betrieb der zuständigen Behörde (Amt)": a
    designation of a thing does not name the actions before it; it starts at the noun phrase they govern. A designation
    of an action ("die Verwendung eines Werts … (Scoring)") keeps them."""
    head = term.split()[-1] if term.split() else term
    before = next((t[0].casefold() for t in reversed(toks[:first]) if t[0].casefold() not in DETERMINERS), "")
    if ACTION_DESIGNATION.search(head) or ACTION_NOUN.search(head) or before in PREPOSITIONS:
        return first  # "zur Unterteilung von Gebäuden (innere Brandwand)": a prepositional phrase whose head noun is elided
    k, actions = first, 0
    while True:  # "[die] Errichtung und [den] Betrieb"
        j = k
        while j < last and toks[j][0].casefold() in DETERMINERS:
            j += 1
        if not (j < last and _noun(toks[j][0]) and ACTION_NOUN.search(toks[j][0])):
            break
        actions, k = actions + 1, j + 1
        if k < last and toks[k][0].casefold() in CONJUNCTIONS:
            k += 1
            continue
        break
    if not actions or k >= last or toks[k][0].casefold() not in {"von", "vom", "der", "des", "eines", "einer"}:
        return first
    k += 1
    while k < last and toks[k][0].casefold() in DETERMINERS:
        k += 1
    return k


def _coordinated_relative(toks: list[tuple[str, int, int]], first: int, term: str) -> int:
    """"Personen, deren Belange berührt sind, und Vereinigungen, welche … (betroffene Öffentlichkeit)": a noun phrase with
    its relative clause coordinated before the designated one belongs to the antecedent."""
    while first >= 2 and toks[first - 1][0].casefold() in CONJUNCTIONS and toks[first - 2][0] == ",":
        for k in range(first - 3, 0, -1):
            w = toks[k][0]
            if w in ";:" or (w == "," and k != first - 2 and toks[k + 1][0].casefold() not in RELATIVE_PRONOUNS):
                return first
            if w == "," and toks[k + 1][0].casefold() in RELATIVE_PRONOUNS and _noun(toks[k - 1][0]):
                start = _walk(toks, k - 1)
                head = _head_index(toks, start, k, term, "de")
                start = _narrow(toks, start, head, term) if head is not None else start
                while start < k - 1 and toks[start][0].casefold() in DETERMINERS | PREPOSITIONS | CONJUNCTIONS:
                    start += 1
                first = start
                break
        else:
            return first
    return first


def noun_phrase(text: str) -> bool:
    """The text (up to its first comma) is a German noun phrase: every lowercase word is an article, preposition,
    conjunction, attributive adjective or adverb — no verb."""
    toks = _tokens(text, 0, len(text))
    cut = next((i for i, t in enumerate(toks) if t[0] in ",;:"), len(toks))
    toks = [t for t in toks[:cut] if not t[0].startswith("(")]
    for i, (w, _, _) in enumerate(toks):
        low = w.casefold()
        if _noun(w) or low in DETERMINERS | PREPOSITIONS | CONJUNCTIONS:
            continue
        nxt = toks[i + 1][0] if i + 1 < len(toks) else ""
        if (_attributive(w) or _adverb(w)) and (_noun(nxt) or _attributive(nxt) or nxt.casefold() in CONJUNCTIONS):
            continue
        return False
    return bool(toks) and _noun(toks[0][0])


def _extend(toks: list[tuple[str, int, int]], first: int, edge: int, last: int) -> int:
    """An extended attribute opens the phrase at its preposition: "die für die Beurteilung … erforderlichen Unterlagen",
    "eines für die geplante Produktion repräsentativen Musters" (the head's article, then a prepositional phrase, then a
    noun directly followed by an attributive adjective)."""
    p = first - 1
    while p >= edge and (toks[p][0].casefold() in DETERMINERS | CONJUNCTIONS or _noun(toks[p][0]) or _attributive(toks[p][0])):
        p -= 1
    if p < max(edge, 1) or toks[p][0].casefold() not in PREPOSITIONS or toks[p - 1][0].casefold() not in DETERMINERS:
        return first
    if any(_noun(toks[i][0]) and _attributive(toks[i + 1][0]) for i in range(p + 1, last - 1)):
        return p
    return first


def _walk_en(toks: list[tuple[str, int, int]], j: int) -> int:
    first, k = j, j - 1
    while k >= 0 and toks[k][0] not in ",;:" and toks[k][0].casefold() not in EN_STOPS and not toks[k][0].startswith("("):
        first, k = k, k - 1
    return first


def _head_index(toks: list[tuple[str, int, int]], lo: int, hi: int, term: str, lang: str) -> int | None:
    """The word of toks[lo:hi] that the term's head repeats: for one German word the last noun that ends the term
    ("Treppenraum" in "Sicherheitstreppenraum"), else the same word as the term's head (first noun in German, last word
    in English); None when the clause has no such word."""
    words = clean_term(term).split()
    if not words:
        return None
    if lang == "en":
        target = [stem(words[-1])]
    elif len(words) == 1:
        target = []
    else:
        target = [stem(next((x for x in words if x[:1].isupper()), words[-1]))]
    for k in range(hi - 1, lo - 1, -1):
        w = toks[k][0]
        if not w[:1].isalpha():
            continue
        if target and stem(w) == target[0]:
            return k
        if not target and _noun(w) and len(stem(w)) >= 4 and (folded_letters(words[0]).endswith(stem(w)) or stem(words[0]).endswith(stem(w))):
            return k
        # "erfundene Schwebeplattformen (im Folgenden „Plattformen“)", "die Kennnummer der benannten Stelle (Stellennummer)":
        # the word ends with the term, or both end with the same compound head. After a coordination ("Feuerstätten und
        # Abgasanlagen (Feuerungsanlagen)") the term may name all conjuncts: only its modifier in the conjunct
        # ("Stelle" in "Kennnummer der benannten Stelle") singles that conjunct out.
        if not target and _noun(w) and len(stem(words[0])) >= 4:
            shared = len(folded_letters(words[0])) if stem(w).endswith(stem(words[0])) else _shared_head(w, words[0])
            if shared >= 6 or (shared and stem(w).endswith(stem(words[0]))):
                modifier = folded_letters(words[0])[:len(folded_letters(words[0])) - shared]
                modifier = re.sub(r"(?:es|en|s|n)$", "", modifier) if len(modifier) > 4 else modifier
                coordinated = any(t[0].casefold() in CONJUNCTIONS or t[0] == "," for t in toks[lo:k])
                singled_out = len(modifier) >= 4 and any(folded_letters(t[0]).startswith(modifier) or folded_letters(t[0]).endswith(modifier) for t in toks[k + 1:hi])
                if not coordinated or singled_out:
                    return k
    return None


def _shared_head(a: str, b: str) -> int:
    """The length of the common ending of two German compounds ("Kennnummer", "Stellennummer": "nnummer")."""
    x, y = folded_letters(a), folded_letters(b)
    n = 0
    while n < min(len(x), len(y)) and x[-1 - n] == y[-1 - n]:
        n += 1
    return n if n < min(len(x), len(y)) else 0  # one contains the other: handled by the endswith tests


NOMINAL_SUFFIX = r"(?:ung|ion|ation|ment|e)"


def _stated_action(term: str, toks: list[tuple[str, int, int]]) -> Antecedent | None:
    """The term's head is the noun of a verb of the clause: "Die Behörde bestätigt den Eingang … (Eingangsbestätigung)",
    "Harvesters may be operated … at night (‘night operation’)". Such a parenthesis names the action the clause states
    or requires, not one of its noun phrases: the clause from that verb on ("operated … at night"), or the whole clause
    when the verb closes it. Participles before a noun ("die geprüfte Anlage") are not verbs here."""
    head = folded_letters(clean_term(term).split()[-1]) if clean_term(term).split() else ""
    for k, (w, _, _) in enumerate(toks):
        if not re.fullmatch(r"[a-zäöüß]{5,}", w) or w in DETERMINERS | PREPOSITIONS | CONJUNCTIONS | AUXILIARIES:
            continue
        if k + 1 < len(toks) and _noun(toks[k + 1][0]) and toks[k + 1][0][:1].isupper():
            continue
        if folded_letters(w).startswith(head) or not re.search(r"(?:ed|t|en|et|te|ten)$", w):  # the noun itself; not a verb form
            continue
        verb = re.sub(r"(?:ed|en|et|te|ten|t)$", "", folded_letters(w))
        if len(verb) >= 4 and re.search(re.escape(verb) + NOMINAL_SUFFIX + "$", head):  # "prüft … (Prüfung)"
            return Antecedent(((toks[k if len(toks) - k >= 3 else 0][1], toks[-1][2]),), "clause")
    return None


DURATION_TERM = re.compile(r"(?:frist|dauer|zeitraum|zeit|periode|period|duration|interval)$", re.I)  # a term that names a span of time
TIME_UNIT = r"(?:Sekunden?|Minuten?|Stunden?|Tag(?:e|en)?|Wochen?|Monat(?:e|en)?|Jahr(?:e|en)?|seconds?|minutes?|hours?|days?|weeks?|months?|years?)"
NUMBER = (r"(?:\d+(?:[.,]\d+)?|eine[mnrs]?|ein|zwei|drei|vier|fünf|sechs|sieben|acht|neun|zehn|elf|zwölf|[a-zäöüß]+zehn|[a-zäöüß]+(?:zig|ßig)|"
          r"hundert|one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve|[a-z]+teen|[a-z]+ty)")


def _stated_duration(term: str, toks: list[tuple[str, int, int]]) -> Antecedent | None:
    """A term that names a span of time designates the one span its clause states ("… bewahren die Unterlagen zehn Jahre
    lang auf (Aufbewahrungsfrist)": "zehn Jahre"), not the noun phrase or the obligation around it."""
    words = clean_term(term).split()
    if not words or not DURATION_TERM.search(words[-1]):
        return None
    spans = [(toks[k - 1][1], toks[k][2]) for k in range(1, len(toks))
             if re.fullmatch(TIME_UNIT, toks[k][0]) and re.fullmatch(NUMBER, toks[k - 1][0], re.I)]
    return Antecedent((spans[0],), "phrase") if len(spans) == 1 else None


def _narrow(toks: list[tuple[str, int, int]], first: int, head: int, term: str = "") -> int:
    """Start the phrase at the head word's own adjectives (also coordinated ones): words further left belong to another
    noun — unless the term is itself coordinated and the head is a later conjunct ("der Bundesbeauftragte und die
    Aufsichtsbehörden der Länder (Aufsichtsbehörden des Bundes und der Länder)")."""
    k = head
    while k - 1 >= first:
        w = toks[k - 1][0]
        if _attributive(w) or (_adverb(w) and _attributive(toks[k][0])):
            k -= 1
        elif w.casefold() in CONJUNCTIONS and k - 2 >= first and _attributive(toks[k - 2][0]) and _attributive(toks[k][0]):
            k -= 2
        else:
            break
    if re.search(r"\s(?:und|oder|sowie|and|or)\s", term):
        p = k - 1
        while p >= first and toks[p][0].casefold() in DETERMINERS:
            p -= 1
        if p >= first and toks[p][0].casefold() in CONJUNCTIONS:
            return first
    return k


def antecedent(s: str, open_: int, term: str, lang: str, start: int = 0) -> Antecedent | None:
    """What a designation "(T)" at `open_` designates in the cleaned sentence `s`: the noun phrase before it, a noun phrase
    with its relative clause (also extraposed), or — when the parenthesis follows the end of a clause that is not a
    relative clause — that clause. None when nothing designatable precedes it."""
    seg = max((m.end() for m in re.finditer(r"; |(?<!\d\s): |(?<!\s): ", s[:open_]) if m.start() >= start), default=start)  # not "1 : 100"
    toks = _tokens(s, seg, open_)
    while toks and toks[-1][0] in ",;:":
        toks.pop()
    if not toks:
        return None
    end = toks[-1][2]
    if stated := _stated_duration(term, toks):
        return stated
    if lang == "en":
        if stated := _stated_action(term, toks):
            return stated
        first = _walk_en(toks, len(toks) - 1)
        if (h := _head_index(toks, 0, len(toks), term, lang)) is not None and h < first:
            first = h
            while first > 0 and toks[first - 1][0] not in ",;:" and toks[first - 1][0].casefold() not in EN_STOPS:
                first -= 1
        return Antecedent(((toks[first][1], end),), "phrase")
    last = toks[-1][0]
    if (_noun(last) or _quantity(toks, len(toks) - 1)) and (stated := _stated_action(term, toks)):
        return stated
    if _noun(last) or _quantity(toks, len(toks) - 1):
        first, edge = _walk_edges(toks, len(toks) - 1)
        head = _head_index(toks, first, len(toks), term, lang)
        if head is not None:
            first = _narrow(toks, first, head, term)
        while first < len(toks) - 1 and toks[first][0].casefold() in DETERMINERS | PREPOSITIONS | CONJUNCTIONS:
            first += 1
        first = _past_action(toks, _extend(toks, first, edge, len(toks) - 1), len(toks) - 1, term)
        # "… als Bauteile zum Abschluss … oder zur Unterteilung … (innere Brandwand)": a prepositional conjunct whose head
        # noun is elided — the words before the parenthesis are not what it designates
        elliptical = first >= 2 and toks[first - 1][0].casefold() in PREPOSITIONS and toks[first - 2][0].casefold() in CONJUNCTIONS
        return Antecedent(((toks[first][1], end),), "phrase", ("elliptical_antecedent",) if elliptical else ())
    # the parenthesis follows a verb: a relative clause of a noun phrase, or a clause that is designated as a whole
    clause_start, extraposed = 0, None
    last_comma = max((i for i, t in enumerate(toks) if t[0] == ","), default=-1)
    tail = [t[0].casefold() for t in toks[last_comma + 1:]]
    finite = [i for i, w in enumerate(tail) if w in FINITE_VERBS]
    # "der/die/das/dem/den" followed by a noun after the comma is an article continuing an enumeration ("an die
    # Standsicherheit, den Schallschutz ist … nachzuweisen"), not the relative pronoun of a verb-final clause
    article = len(tail) > 1 and tail[0] in {"der", "die", "das", "dem", "den"} and _noun(toks[last_comma + 2][0])
    main_clause = bool(finite) and finite[-1] < len(tail) - 1 and not (tail and tail[0] in SUBORDINATORS) \
        and not (tail and tail[0] in RELATIVE_PRONOUNS and not article)
    for k in range(len(toks) - 2, -1, -1):
        if main_clause:  # "… ist … nachzuweisen (T)": the finite verb is not last, the parenthesis ends a main clause
            break
        if toks[k][0] != ",":
            continue
        after = [t[0].casefold() for t in toks[k + 1:k + 3]]
        opener = after[:1] and (after[0] in RELATIVE_PRONOUNS or (after[0] in PREPOSITIONS and len(after) > 1 and after[1] in RELATIVE_PRONOUNS))
        if opener and _enumerated(toks, k):
            continue
        if opener:
            q = k - 1
            while q > 0 and toks[q][0].startswith("("):  # "Abstellplätze für Fahrräder (§ 49 Abs. 1), die …"
                q -= 1
            if q >= 0 and _noun(toks[q][0]):
                first, edge = _walk_edges(toks, q)
                head = _head_index(toks, first, k, term, lang)
                if head is not None:
                    first = _narrow(toks, first, head, term)
                while first < q and toks[first][0].casefold() in DETERMINERS | PREPOSITIONS | CONJUNCTIONS:
                    first += 1
                first = _extend(toks, first, edge, q)
                first = _past_action(toks, _coordinated_relative(toks, first, term), q, term)
                return Antecedent(((toks[first][1], end),), "phrase")
            extraposed = extraposed if extraposed is not None else k
            continue
        if after and after[0] in SUBORDINATORS:
            clause_start = k + 1
            break
    if extraposed is not None:
        head = _head_index(toks, clause_start, extraposed, term, lang)
        if head is not None:
            first = _narrow(toks, clause_start, head)
            return Antecedent(((toks[first][1], toks[head][2]), (toks[extraposed + 1][1], end)), "phrase")
    return Antecedent(((toks[clause_start][1], end),), "clause")


# ── what a parenthesis designates: abbreviation, symbol, synonym, short form or a designation ─────────────────────────
def looks_abbreviated(x: str) -> bool:
    """A short form written like an abbreviation: "PS", "EMV", "Ü-Zeichen", "BauGB", "R e/t"."""
    x = x.strip()
    return 1 <= len(x) <= 12 and " " not in x.strip() and (sum(c.isupper() for c in x) >= 2 or bool(re.match(r"[A-ZÄÖÜ]-", x))
                                                          or x.isupper() or len(x) == 1)


def abbreviates(short: str, long: str) -> bool:
    """Schwartz–Hearst: every character of the short form occurs in the long form in order, read from the end, the
    first one at the start of a word of the long form."""
    s = [c.casefold() for c in short if c.isalnum()]
    text = long.casefold()
    if not s or len(text) < len(s):
        return False
    i, j = len(s) - 1, len(text) - 1
    while i >= 0:
        while j >= 0 and (text[j] != s[i] or (i == 0 and j > 0 and text[j - 1].isalnum())):
            j -= 1
        if j < 0:
            return False
        i, j = i - 1, j - 1
    return True


def _ends_with_word(a: str, b: str) -> bool:
    """`a` ends with the word `b` up to an inflection ending: "Entwurfsmuster" ~ "Musters", "Kraftfahrzeug" ~ "Fahrzeuge"."""
    folded, key = folded_letters(clean_term(a)), stem(b)
    i = folded.rfind(key)
    return bool(key) and i >= 0 and len(folded) - i - len(key) <= 3


def _compound_of(word: str, pwords: list[str]) -> bool:
    """`word` is a compound of the phrase's two nouns: it ends with one (len >= 4) and the rest, without a linking
    "s"/"n"/"es"/"en", is the other or its end ("Sicherheitsbeauftragte" from "Beauftragte für Kältesicherheit"). A phrase
    with a noun the compound leaves out ("Ausbreitung von Glut und Asche (Glutausbreitung)") is designated, not shortened."""
    w = folded_letters(word)
    nouns = list(dict.fromkeys(folded_letters(p.strip(",;:()")) for p in pwords if p[:1].isupper()))  # "die Beauftragte oder der Beauftragte …"
    if len(nouns) != 2:
        return False
    for tail, other in (nouns, nouns[::-1]):
        if len(tail) >= 4 and w.endswith(tail) and len(w) - len(tail) >= 3:
            rest = w[:len(w) - len(tail)].rstrip("-")
            if any(len(x) >= 3 and other.endswith(x) for x in {rest, re.sub(r"(?:es|en|s|n)$", "", rest)}):
                return True
    return False


def designation_type(term: str, phrase: str) -> str | None:
    """alias types: abbreviation (an abbreviated short form of the phrase), short_form (its words are words of the
    phrase), synonym (one noun for another); None for a designation proper."""
    t, p = clean_term(term), clean_term(phrase)
    words, pwords = t.casefold().split(), p.casefold().split()
    if looks_abbreviated(t) and len(t) > 1 and abbreviates(t, p):
        return "abbreviation"
    if len(words) < len(pwords) and all(w in pwords for w in words):
        return "short_form"
    if len(words) == 1 and len(pwords) > 1 and _compound_of(t, p.split()):
        return "short_form"  # "Beauftragte für Kältesicherheit (Sicherheitsbeauftragte)": a compound of the phrase's words
    if len(words) == 1 and len(pwords) == 1 and p[:1].isupper() and not _ends_with_word(t, p) and not _ends_with_word(p, t):
        return "synonym"
    return None
