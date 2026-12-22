"""Further sentence forms that define a term, as a table: one general form of legal or technical drafting per entry.

`patterns.embedded` reads these forms in every provision, also inside a definitions unit. Each form names the term (group
`t`) and its meaning (`d`, and `d2` where the verb splits it). A form whose wording also serves other purposes is only a
definition when the document uses the term elsewhere: `NEEDS_USE`, checked by `validation.validate`.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Iterator
from typing import NamedTuple

from odos.definitions.text import QUOTED_TERM, stem

CONDITION = r"(?:wenn|sofern|soweit|falls|when|if|where)\b"
DE_TERM = r"(?:[A-ZÄÖÜa-zäöüß][\w-]*\s+){0,2}?[A-ZÄÖÜ][\w-]*"
EN_TERM = r"[a-z][\w-]*(?:\s[a-z][\w-]*){0,3}?"
DE_WORD = r"(?:Der|Die|Das)\s+(?:Begriff|Ausdruck|Bezeichnung|Wort)"
DE_SCOPE = r"(?:(?:in|im)\s+(?:diesem|dieser|Folgenden)(?:\s+[A-ZÄÖÜ][\w-]*)?|nachfolgend|nachstehend|hier)"
EN_SCOPE = r"(?:For\s+the\s+purposes\s+of|In)\s+this\s+\w+,?\s+"
# a noun with inflected adjectives, without its article: "tragende Außenwand" in "… prüft die tragende Außenwand, das heißt …"
DE_NAME = r"(?:(?!(?:der|die|das|de[mns]|eine?[mnrs]?|diese[mnrs]?)\b)[a-zäöüß][\w-]*e[mnrs]?\s+){0,2}?[A-ZÄÖÜ][\w-]*"
# what an inserted "that is" explains: up to the next comma, with relative clauses ("…, die …", closed by their verb, unlike the
# next item "…, das Modell und die Serie") and the items of a list
NO_COMMA = r"(?:\([^()]*\)|[^,;()]|,(?=\d))"
DE_RELATIVE = rf"(?:[a-zäöüß]+\s+)?(?:der|die|das|de[mn]|denen|deren|dessen|welche\w*)\s{NO_COMMA}*?(?<![\w-])[a-zäöüß]+(?=\s*(?:[,;)]|\.?\s*$))"
ITEMS_END = r"(?=\s*(?:,(?!\d)|[;)]|\.?\s*$))"  # the clause does not go on: not "…, Garagen und Schuppen gilt Absatz 2"
DE_LAST_ITEMS = (r"[A-ZÄÖÜ][^,;()]*?\s(?:und|oder)\s+(?:[a-zäöüß][\w-]*\s+)?[A-ZÄÖÜ][\w-]*"
                 rf"(?:\s+(?:bis|mit|ohne|von|aus|für|über|unter|zur|zum|der|des)\s{NO_COMMA}*?)?{ITEMS_END}")
DE_INSERTED = rf"{NO_COMMA}*(?:,\s+(?:{DE_RELATIVE}|[A-ZÄÖÜ][\w-]*(?=,)|{DE_LAST_ITEMS}))*"
EN_INSERTED = rf"{NO_COMMA}*(?:,\s+(?:(?:[a-z]+\s+)?(?:which|who|whose|whom|where)\s{NO_COMMA}*|[a-z][\w-]*(?=,)|(?:[a-z][\w-]*\s+)?(?:or|and)\s+[a-z][\w-]*{ITEMS_END}))*"
# "Räume, in denen Waren lagern": things without an article, told apart by a relative clause
BARE_CLASS = (r"(?!(?:Der|Die|Das|Dies\w*|Sie|Er|Es|Wenn|Soweit|Sofern|Im|In|insbesondere)\b)(?:[a-zäöüß][\w-]*e[rns]?\s+){0,3}[A-ZÄÖÜ][^,;:]{1,80},\s+(?:\w+\s+)?"
              r"(?:der|die|das|dem|denen|deren|dessen|welche\w*)\s[^;:]{3,300}?")
MORE = r"(?P<more>(?:auch|insbesondere|ferner|also|in\s+particular)\s+)?"  # names further or typical cases, not the meaning
# "a total loss of an object", "der Verlust eines Gegenstands": what the term is said of is no part of the term
SAID_OF = r"(?:\s+(?:eines|einer|von|of|to|for)\s+(?:(?:an?|any)\s+)?[^,;:]{2,60}?)?"
EN_DEEMED = (r"\s+(?:is|are|shall\s+be)\s+(?:deemed|considered|regarded\s+as|treated\s+as)\s+(?:to\s+be\s+)?an?\s+"
             rf"(?P<t>{EN_TERM})(?=\s*[,.;]|\s+(?:{CONDITION}|except|unless)|\s*$)")
# adjectives that state a legal effect (permission, duty, competence, validity): "Zulässig ist ein Verfahren, wenn …", and
# what has to be done: "Vorzulegen ist ein Nachweis, der …"
LEGAL_EFFECT = re.compile(
    r"^(?:(?:vor|nach)rangig|(?:un)?(?:zulässig|zuständig|wirksam|gültig|erheblich|beachtlich|schädlich|berührt)|verantwortlich|erforderlich|notwendig|nötig|verboten|untersagt|"
    r"erlaubt|gestattet|befugt|verpflichtet|nichtig|strafbar|ordnungswidrig|rechtswidrig|anwendbar|maßgeb\w+|entscheidend|ausreichend|"
    r"entbehrlich|möglich|fällig|\w{2,}zu\w{3,}[elr]n|\w+geschlossen|\w+genommen|\w*(?:pflichtig|berechtigt|bedürftig)|(?:genehmigungs|erlaubnis|anzeige|gebühren|"
    r"verfahrens)frei)$", re.I)


class Form(NamedTuple):
    rule: str
    pattern: re.Pattern[str]
    deeming: bool
    accept: Callable[[re.Match[str]], bool]


def _same_head(m: re.Match[str]) -> bool:
    """The meaning repeats the head of the term with words that tell it apart: "the indemnity period, that is to say the
    period beginning …", "Kleinlager, das heißt Lager mit …", "Priority infants are infants born before …"."""
    term, head = stem(m.group("t").split()[-1]), stem(m.group("h"))
    return m.end("h") < m.end("d") and len(head) >= 3 and term.endswith(head) and stem(m.group("t")) != head


# "Zusätzlich ist ein Nachweis, der …, vorzulegen": the clause ends with what has to be done, so its first word is an adverb
# (not "… ein Mittel, das geeignet ist, Bienen zu schädigen", "…, um Gewinn zu erzielen")
DUTY_AT_END = re.compile(r",\s+(?!um\s|[A-ZÄÖÜ])(?:[^\s,]+\s+){0,4}?(?:\w{2,}zu\w{3,}[elr]n|zu\s+\w+[elr]n)\s*[.;]?\s*$")


def _no_effect(m: re.Match[str]) -> bool:
    return not LEGAL_EFFECT.match(m.group("t")) and not DUTY_AT_END.search(m.group("d"))


def _form(rule: str, pattern: str, deeming: bool = False, accept: Callable[[re.Match[str]], bool] = lambda m: True) -> Form:
    return Form(rule, re.compile(pattern, re.S), deeming, accept)


# "…, and that person is referred to in this Act as the “registrar”", "…, and a payment so required is called …": the clause
# before says who or what that is
SAME_SENTENCE = re.compile(r",\s+(?:and|und)\s+(?:(?:that|this|those|these|such|diese[rs]?)\s+[\w-]+|an?\s+[\w-]+\s+so\s+[\w-]+)$")


def _one_subject(m: re.Match[str]) -> bool:
    """What is called so is the subject of the sentence, not the last part of a longer one ("The owner receives a document, which
    is called …", "If a person works on board, the person is called …")."""
    return bool(SAME_SENTENCE.search(m.group("d"))) or not re.search(r"^(?:If|Where|When|Under|In)\s|\b(?:which|that|who)$|,\s+(?:(?:and|or)\s+)?(?:the|an?)\s+[\w\s-]+$", m.group("d"))


FORMS = (
    # "Eine Störung liegt vor, wenn …", "Eine erhebliche Störung ist gegeben, wenn …"
    _form("liegt-vor", rf"^(?:(?:Ein|Eine)\s+)?(?P<t>{DE_TERM}){SAID_OF}\s+(?:(?:liegt|liegen)\s+{MORE}(?:(?:nur|erst|dann|bereits)\s+)*vor|"
                       rf"(?:ist|sind)\s+(?:(?:nur|erst|dann|bereits)\s+)*gegeben)\s*,?\s+(?P<d>{CONDITION}.+)$"),
    # "Erwerbsmäßig ist die Haltung, wenn …", "Bienengefährlich ist ein Mittel, das …" (small in a list); the subject ends with its noun, unlike
    # the predicate after a fronted adverb ("Hiervon ist eine Ausnahme zuzulassen, wenn …")
    _form("adjective-first", r"^(?P<t>[A-ZÄÖÜa-zäöüß][a-zäöüß-]{3,})(?:\s+im\s+Sinne\s+[^,;]{1,60}?)?\s+(?:ist|sind)\s+(?P<d>"
                             rf"(?:(?:der|die|das|ein|eine)\s+)?(?:[a-zäöüß][\w-]*\s+)*(?:[A-ZÄÖÜ][^,;:]{{0,80}}?\s)?[A-ZÄÖÜ][\w-]*,\s+{CONDITION}.+|"
                             r"(?:ein|eine)\s+(?:[a-zäöüß][\w-]*\s+)*[A-ZÄÖÜ][^,;:]{0,80}?,\s+(?:(?:für|in|an|auf|bei|mit|von|aus)\s+)?(?:der|die|das|dem|denen|dessen|deren|welche[mnrs]?)\b.+)$", accept=_no_effect),
    # "Gewerbsmäßig handelt, wer …", "Gewerbsmäßig im Sinne des Absatzes 1 wird eine Fähre betrieben, wenn …"
    _form("adjective-first", r"^(?P<t>[A-ZÄÖÜ][a-zäöüß-]{3,})(?:\s+im\s+Sinne\s+[^,;]{1,60}?\s+(?:wird|werden)|(?:\s+im\s+Sinne\s+[^,;]{1,60}?)?\s+(?:handelt|handeln))\b[^,;:]{0,100}?,\s+"
                             rf"(?P<d>(?:{CONDITION}|wer\b).+)$", accept=_no_effect),
    # "Ein Behälter ist „ortsfest“, wenn …", "a loan is “long-term” if …", "A person is a “close relative” if …"
    _form("quoted-if", rf"^(?:Ein|Eine|Jede[rs]?)\s+[^,;:„\"“‚‘']{{2,80}}?\s+(?:ist|sind)\s+(?:(?:ein|eine)\s+)?{QUOTED_TERM}\s*,\s*(?P<d>{CONDITION}.+)$"),
    _form("quoted-if", rf"^(?:{EN_SCOPE})?(?:[Aa]n?|[Aa]ny|[Tt]he)\s+[^,;:„\"“‚‘']{{2,80}}?\s+(?:is|are)\s+(?:an?\s+)?{QUOTED_TERM}\s*,?\s+(?P<d>{CONDITION}.+)$"),
    # "Unter den Begriff X fallen …", "Der Begriff X umfasst …", "Mit „X“ ist … gemeint, das …"
    _form("faellt-unter", rf"^Unter\s+(?:den|die|das)\s+(?:Begriff|Ausdruck|Bezeichnung)\s+(?:(?:der|des)\s+)?[„\"“‚]?(?P<t>{DE_TERM})[“”\"‘’]?\s+(?:fällt|fallen)\s+{MORE}(?P<d>.+)$"),
    _form("begriff", rf"^{DE_WORD}\s+[„\"“‚]?(?P<t>{DE_TERM})[“”\"‘’]?\s+(?:steht\s+für|umfasst|meint|bezieht\s+sich\s+auf|bezeichnet|bedeutet)\s+{MORE}(?P<d>.+)$"),
    _form("gemeint", rf"^Mit\s+(?:(?:dem|der)\s+(?:Begriff|Ausdruck|Bezeichnung|Wort)\s+)?{QUOTED_TERM}\s+(?:ist|sind|wird|werden)\s+(?P<d>[^,;]+?)\s+"
                     r"(?:gemeint|bezeichnet)(?:,\s+(?P<d2>.+?))?\s*[.;]?\s*$"),
    _form("gemeint", rf"^Mit\s+(?:(?:dem|der)\s+(?:Begriff|Ausdruck|Bezeichnung|Wort)\s+)?(?P<t>{DE_TERM})\s+(?:ist|sind)\s+(?P<d>[^,;]+?)\s+gemeint(?:,\s+(?P<d2>.+?))?\s*[.;]?\s*$"),
    # "Als X wird ein Raum bezeichnet, in dem …": the verb splits the meaning
    _form("als-wird-bezeichnet", rf"^Als\s+[„\"“‚]?(?P<t>{DE_TERM})[“”\"‘’]?\s+(?:wird|werden)\s+(?P<d>[^,;]+?)\s+bezeichnet,\s+(?P<d2>.+?)\s*[.;]?\s*$"),
    # "Kleinlager, das heißt Lager mit …,", "the indemnity period, that is to say the period beginning …"
    _form("that-is", rf"(?<![\w-])(?P<t>{DE_NAME})\s*,\s+(?:d\.\s*h\.|das\s+heißt)\s+(?P<d>(?:(?:der|die|das|den|dem|ein|eine|einen|einem|einer)\s+)?"
                     rf"(?P<h>[A-ZÄÖÜ][\w-]*)\b{DE_INSERTED})", accept=_same_head),
    _form("that-is", rf"\b(?:[Tt]he|[Aa]n?|[Aa]ny)\s+(?P<t>{EN_TERM}),\s+(?:that\s+is(?:\s+to\s+say)?|i\.\s?e\.),?\s+(?P<d>(?:the|an?|any)\s+(?P<h>[a-z][\w-]*)\b{EN_INSERTED})",
          accept=_same_head),
    # "Räume, in denen …, sind Lager im Sinne dieser Verordnung"
    _form("im-sinne-post", rf"^(?P<d>{BARE_CLASS}),\s+(?:ist|sind)\s+(?:(?:ein|eine)\s+)?(?P<t>{DE_TERM})\s+im\s+Sinne\s+(?:dieses|dieser)\s+\w+\s*[.;]?\s*$"),
    # "Die Größe … wird in diesem Dokument als X bezeichnet", "Vessels which … are referred to (in this Act) as ‘X’"
    _form("als-bezeichnet-hier", rf"^(?P<d>[A-ZÄÖÜ][^;:]{{2,300}}?)\s+(?:wird|werden)\s+{DE_SCOPE}\s+als\s+[„\"“‚]?(?P<t>{DE_TERM})[“”\"‘’]?\s+bezeichnet\s*[.;]?\s*$"),
    _form("referred-to-as", rf"^(?P<d>[A-Z][^;:]{{2,300}}?)\s+(?:is|are|shall\s+be)\s+(?:(?:referred\s+to|known|described)\s+(?:in\s+this\s+\w+\s+)?as\s+(?:(?:the|an?)\s+)?|"
                            rf"called\s+(?:the|an?)\s+){QUOTED_TERM}\s*[.;]?\s*$", accept=_one_subject),
    _form("referred-to-as", rf"^(?P<d>[A-Z][^;:]{{2,300}}?),\s+(?:together|collectively|jointly)\s+(?:referred\s+to|known)\s+(?:in\s+this\s+\w+\s+)?as\s+(?:(?:the|an?)\s+)?{QUOTED_TERM}(?=[\s,.;])"),
    _form("called", rf"^(?P<d>(?:An?|Any|The)\s[^;:]{{2,300}}?)\s+(?:is|are)\s+(?:called|known\s+as|referred\s+to\s+as)\s+(?:an?|the)\s+(?P<t>{EN_TERM})\s*[.;]?\s*$"),
    # "The person named in the register as the owner is the “registered owner”", not "The relevant mark is the “CE mark”"
    _form("is-the-quoted", rf"^(?P<d>(?:The|An?|Any|Every)\s(?:[\w-]+\s){{1,4}}?(?:who|which|that|whose|where|when|\w+ed|\w+ing)\s[^;:„\"“‚‘']{{3,300}}?)\s+(?:is|are)\s+(?:the|an?)\s+{QUOTED_TERM}\s*[.;]?\s*$",
          accept=lambda m: m.group("t")[0].islower()),
    # "“master”, in relation to a vessel, means …", "‘X’ in this Article refers to …", "The word “X” shall be taken to mean …"
    _form("means-here", rf"^(?:{EN_SCOPE})?(?:[Tt]he\s+(?:term|word|expression)\s+)?{QUOTED_TERM}(?:,?\s+(?:in|as\s+used\s+in|when\s+used\s+in|for\s+the\s+purposes\s+of|with\s+respect\s+to)\s"
                        rf"[^,;:]{{2,100}}?,?)?\s+(?:means|shall\s+mean|refers\s+to|denotes|(?:is|are|shall\s+be)\s+taken\s+to\s+mean|{MORE}(?P<inc>includes?))\s+(?P<d>.+)$"),
    # "References in this Act to the value of an object are to …"; not "References to the repealed Directive shall be construed as …"
    _form("references-to", rf"^(?:Any\s+)?[Rr]eferences?\s+(?:in\s+this\s+\w+\s+)?to\s+(?:(?:the|an?)\s+)?[“‘\"']?(?P<t>{EN_TERM})[”’\"']?{SAID_OF}\s+(?:is|are|shall\s+be\s+(?:construed|read)\s+as)\s+"
                           r"(?:(?:an?\s+)?references?\s+)?to\s+(?P<d>.+)$"),
    # "For the purposes of this Part there is a total loss of an object if …"
    _form("there-is", rf"^For\s+the\s+purposes\s+of\s+this\s+\w+,?\s+there\s+is\s+(?:an?\s+)?(?P<t>{EN_TERM}){SAID_OF}\s+(?P<d>{CONDITION}.+)$"),
    # "Priority infants are infants born before …"
    _form("own-genus", r"^(?P<t>[A-Z][\w-]*(?:\s[a-z][\w-]*){1,3}?)\s+are\s+(?P<d>(?P<h>[a-z][\w-]*)\s+(?:which|that|who|whose|with|without|[a-z]{2,}(?:ed|en|rn|ing))\b.+)$", accept=_same_head),
    # "Any period … shall be deemed to be a critical deviation (, except where …)", "Ein Betrieb, der …, gilt als Kleinbetrieb"
    _form("all-count-as", rf"^(?P<d>(?:Any|Every|Each)\s[^;:]{{10,300}}?){EN_DEEMED}", deeming=True),
    _form("counts-as", rf"^(?P<d>An?\s[^;:]{{10,300}}?){EN_DEEMED}", deeming=True),
    _form("counts-as", rf"^(?P<d>{BARE_CLASS}),\s+gelten\s+als\s+(?P<t>{DE_TERM})(?=\s*[,.;]|\s*$)", deeming=True),
    _form("counts-as", rf"^(?P<d>(?:Ein|Eine|Jede[rs]?)\s[^,;:]{{2,80}},\s+(?:\w+\s+)?(?:der|die|das|dem|denen|deren|dessen|welche\w*)\s[^;:]{{3,300}}?),\s+gilt\s+als\s+(?:eine?\s+)?"
                       rf"(?P<t>{DE_TERM})(?=\s*[,.;]|\s*$)", deeming=True),
)
UNIT_FORMS = (  # only inside a definitions unit: "Altware bezeichnet Ware, deren …"
    _form("bezeichnet", rf"^(?:(?:Der|Die|Das|Ein|Eine)\s+)?(?P<t>{DE_TERM})\s+(?:bezeichnet|bezeichnen|bedeutet|bedeuten|meint|meinen)\s+(?P<d>.+)$"),
)
NEEDS_USE = frozenset({"liegt-vor", "adjective-first", "own-genus", "counts-as", "called"})
ADJECTIVE = frozenset({"adjective-first"})  # used elsewhere in lower case or before a noun: German writes the nouns with a capital
ANAPHORIC = re.compile(r"^(?:Diese[rs]?|Dies|Sie|Er|Es|This|That|These|Those|It|They|Such)\b|^Das$")


def read(s: str, inside_unit: bool) -> Iterator[tuple[Form, re.Match[str]]]:
    for form in (*FORMS, *(UNIT_FORMS if inside_unit else ())):
        if (m := form.pattern.search(s)) and form.accept(m):
            yield form, m
