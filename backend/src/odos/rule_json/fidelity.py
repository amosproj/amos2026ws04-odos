"""Source fidelity of a Rule JSON 3.0 rule set: does the logic say what the cited wording says?

A rule can be valid and still wrong: a condition the text states is missing, a condition it does not state was added,
a prohibition forbids what the text permits, an exemption became a duty. These checks compare three things that must
agree, without a model:

* the **wording** a rule cites (its sentences and elements of every role, and the introductions of the lists they
  belong to);
* the rule's **reading** (`reading`: the words the extraction quoted for the modality, each condition, each exception
  and each exclusion before it wrote the logic);
* the **logic** (`modality`, `when`, `require`, `exceptions`; `unless` of a scope).

Findings (`potential_issue` unless noted: a person or a correction request decides, nothing is repaired here):

* `quote_not_in_source`: the reading quotes words the document does not contain (an invented condition or exception);
* `quote_outside_sources`: the quoted words are in the document, but not in the text the rule cites;
* `condition_not_grounded`: a condition of `when`, of an exception or of a scope (`when`, `unless`) names nothing the
  cited wording names (an applicability restriction the text does not state);
* `necessity_not_in_logic`: the reading quotes "falls erforderlich", "where appropriate" as a condition, and the rule
  demands its object in every case;
* `condition_only_quoted`, `exception_only_quoted`: the reading quotes a phrase that is a condition or an exception by its own
  words ("vor dem Verleihen", "ausgenommen …"), and nothing of the logic names anything it says;
* `condition_not_in_logic`: the reading quotes more conditions than the logic has places for, or the cited wording has
  a conditional clause, a trigger ("auf Verlangen", "where necessary") or an exception that no quote covers and the
  logic does not hold (extends `semantics.condition_not_in_logic`);
* `condition_only_as_question`: the rule asks an open question about a condition of its wording, but holds none in its
  logic, so it applies in every case;
* `exception_not_in_logic`: the reading quotes more exceptions or alternatives than the rule has;
* `exception_left_out`: the cited wording names an exception, and neither the reading nor the logic has any;
* `modality_wording`: the modal words do not carry the rule's modality (a permission or a convention written as a duty,
  a recommendation without recommending words, a prohibition without prohibiting words);
* `restriction_as_permission`: the wording permits something only under a condition ("ist nur … zulässig", "may only"),
  and the rule is a plain permission, which nothing can violate;
* `convention_as_duty`: the wording says what is disregarded or not counted when something is measured; that defines
  what is measured and is no duty;
* `exclusion_unresolved`: an exclusion of a scope is kept as text, so every rule the scope governs is "applicability
  unknown" for every object;
* `boolean_for_object`: a duty is reduced to one yes/no fact that names an object the rule set declares (a summarising
  fact in place of a requirement on that object), unless the wording only demands that there is such an object
  ("muss … besitzen", "shall have");
* `qualifier_not_in_logic`: the wording qualifies an object the logic names ("einen objektspezifischen Nachweis", "a
  calibrated scale"), and neither the logic nor a quoted condition holds the qualifier: the rule accepts every such
  object, also one the qualifier excludes;
* `value_not_stated` (`source_mismatch`): the logic holds a number that no text the rule cites or refers to states: made
  up, or taken from another provision without naming it;
* `temporal_condition_missing`: the cited wording limits the rule or scope in time ("bis zum 31. Dezember 2020",
  "ab dem 1. Januar 2025", "until 31 December 2020"), and no condition of the logic holds that date.

The quote checks are independent of the language. The lexical checks have German and English word lists; a document
in another language is not checked by them. Nothing here names a document or a document type.
No finding means that these comparisons found no disagreement, never that the rule is correct.
"""

from __future__ import annotations

import re

from odos.rule_json.list_coverage import LIST_TYPES, other_items
from odos.rule_json.model import all_sources, as_list, is_a, sources, walk
from odos.rule_json.source_text import Quantity, stated_values

_CHARS = str.maketrans({"„": '"', "“": '"', "”": '"', "«": '"', "»": '"', "‚": "'", "‘": "'", "’": "'",
                        " ": " ", " ": " ", " ": " ", "–": "-", "—": "-", "‑": "-",
                        "\u0387": "·", "\u2219": "·", "\u22c5": "·", "\u30fb": "·"})
ELLIPSIS = re.compile(r"\s*(?:\[\s*(?:…|\.\.\.)\s*\]|…|\.\.\.)\s*")
EDGE = " \t\n,;:.!?()[]\"'-"
PASSAGES = re.compile(r"\s*;\s+")  # several quoted passages in one string, each in the text on its own


def norm(text) -> str:
    """Text as compared: lower case, one kind of quotation mark, hyphenation of the PDF undone, single spaces."""
    text = re.sub("­\\s*", "", str(text or ""))  # a soft hyphen (and the line break after it) is no character
    return re.sub(r"\s+", " ", text.translate(_CHARS).lower()).strip()


def pieces(quote) -> list[str]:
    """The parts of a quote between its ellipses, as compared."""
    return [p for p in (norm(part).strip(EDGE) for passage in ELLIPSIS.split(str(quote or ""))
                        for part in PASSAGES.split(passage)) if len(p) >= 2]


def quoted_in(quote, text: str) -> bool:
    """Whether every part of `quote` stands in `text` (already normalised)."""
    parts = pieces(quote)
    return bool(parts) and all(p in text for p in parts)


_WORD = re.compile(r"\d+(?:[.,]\d+)*|[^\W\d_]+")
# a negation or restriction that opens a sentence and governs its modal verb: "Keinesfalls darf …", "In no case shall …",
# "Nur unterwiesene Personen dürfen …", "Nur wenn eine Aufsicht anwesend ist, darf …"
FRONTED = {"de": re.compile(r"\W*(?:(?:in|auf|unter|zu)\s+)?(?:kein\w*|niemals|nie|weder|nur|ausschließlich|lediglich)\b"),
           "en": re.compile(r"\W*(?:(?:in|at|on|under|by)\s+)?(?:no(?!\.)|never|neither|only|solely|exclusively)\b")}


def fronted(before: str, language: str) -> str:
    """The words that negate or restrict a modal verb from the beginning of its sentence, or of the clause it stands in;
    '' without them. `before`: the (normalised) text before the verb."""
    sentence = re.split(r"[.;!?¶]\s+", before)[-1]
    return next((m.group(0) for part in (sentence, re.split(r"[,:]\s+", sentence)[-1]) if language in FRONTED and (m := FRONTED[language].match(part))), "")


def abridged(quote, sentence: str, language: str, modal: bool = False) -> bool:
    """Whether `quote` only leaves words of a sentence out ("müssen gemessen sein" of "müssen täglich gemessen worden
    sein"): all its words stand there in this order, and what is left out between them (`modal`, for modal words: also
    before them) holds no negation and no "nur" / "only", without which the quote would say something else. A missing "…"
    is not a missing statement."""
    found, words = list(_WORD.finditer(sentence)), _WORD.findall(norm(quote))
    have = [m.group(0) for m in found]
    for start in [i for i, word in enumerate(have) if words and word == words[0]]:
        at, left_out = start, [fronted(sentence[:found[start].start()], language)] if modal else []
        for word in words[1:]:
            following = next((i for i in range(at + 1, len(have)) if have[i] == word), None)
            if following is None:
                break
            left_out += have[at + 1:following]
            at = following
        else:
            if not re.search(NEG.get(language, r"$^") + r"|\b(?:nur|only)\b", " ".join(left_out)):
                return True
    return False


# ── the wording a rule cites ──────────────────────────────────────────────────────────────────────────────────────────
class Wording:
    """The text of a Legal JSON by element and sentence, for every element (also informative ones and other parts)."""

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
        self.items = {e for e, n in self.nodes.items() if n.get("type") in LIST_TYPES}
        self.sentences: dict[str, str] = {}
        self.parts: dict[str, list[tuple[str, str]]] = {}  # sentence -> (element, its part of the sentence)
        self.before: dict[str, list[str]] = {}  # sentence -> the sentences before it in the same provision
        units: dict[str, list[str]] = {}
        for s in legal.get("sentences", []) or []:
            parts = []
            for r in s.get("ranges", []) if isinstance(s, dict) else []:
                text = (self.nodes.get(r.get("elementId")) or {}).get("text")
                if isinstance(text, str):
                    parts.append((r["elementId"], text[r.get("start", 0):r.get("end", len(text))].strip()))
            if parts and isinstance(s.get("id"), str):
                self.sentences[s["id"]] = " ".join(text for _, text in parts)
                self.parts[s["id"]] = parts
                unit = s.get("unitId") if isinstance(s.get("unitId"), str) else s["id"].rsplit("/", 1)[0]
                self.before[s["id"]] = list(units.setdefault(unit, []))
                units[unit].append(s["id"])
        self.document = norm(" ¶ ".join(self._own(n) for n in self.nodes.values()))
        self.language = str(legal.get("language") or "").split("-")[0].lower()
        self._values: dict[str, tuple[set[float], list[Quantity], bool]] = {}

    @staticmethod
    def _own(node: dict) -> str:
        text = node.get("text") if isinstance(node.get("text"), str) else ""
        rows = node.get("rows") if isinstance(node.get("rows"), list) else []
        return " ".join([text, *(" | ".join(str(c) for c in row) for row in rows if isinstance(row, list))]).strip()

    def _line(self, element: str | None) -> set[str]:
        out = set()
        while element:
            out.add(element)
            element = self.parent.get(element)
        return out

    def _sentence(self, sentence: str, elements: list[str]) -> tuple[str, list[str]]:
        """The text of a sentence as cited through `elements`, and the elements it stands in when that is less than the whole sentence. Of a
        sentence that runs through a list ("Hierzu sind a) …, b) …, c) …"), sources that name some items cite the
        introduction and those items, not the other items: what they say is no wording of this record, also when they cite
        the introduction itself with the items."""
        parts = self.parts[sentence]
        if all(e in self.nodes for e in elements):
            above = set().union(*(self._line(e) for e in elements))
            others = other_items([element for element, _ in parts], elements, self.items, self.parent.get)
            own = [(element, text) for element, text in parts if element not in others and (element in above or any(e in self._line(element) for e in elements))]
            if own and len(own) < len(parts):
                return " ".join(text for _, text in own), [element for element, _ in own]
        return self.sentences[sentence], []

    def units(self, cited: list) -> list[tuple[str, str, str]]:
        """(key, element, text) of what the sources cite, in their order: one unit per sentence (through all the
        elements the sources name with it), else per element."""
        elements: dict[str, list[str]] = {}
        order: list[tuple[bool, str]] = []
        for source in cited:
            if source.sentence and source.sentence in self.sentences:
                if source.sentence not in elements:
                    order.append((True, source.sentence))
                elements.setdefault(source.sentence, []).append(source.element)
            else:
                order.append((False, source.element))
        out = []
        for is_sentence, ident in order:
            if is_sentence:
                text, narrowed = self._sentence(ident, elements[ident])
                # the same part of a sentence is one unit, whichever of its elements the sources name
                out.append((f"{ident}@{'+'.join(sorted(set(narrowed)))}" if narrowed else ident, elements[ident][0], text))
            else:
                out.append((ident, ident, self._own(self.nodes.get(ident) or {})))
        return out

    def unit(self, source) -> str:
        """The text one source cites: its sentence (see `_sentence`), else the element's own text."""
        return self.units([source])[0][2]

    def context(self, holder: dict) -> str:
        """The sentences that stand before the cited ones in the same provision, normalised: what a sentence that
        continues them ("Sie müssen …", "Diese Bereiche …", "Der Plan ist …") takes its conditions from."""
        seen: dict[str, None] = {}
        for source, _ in all_sources(holder):
            for sentence in self.before.get(source.sentence or "", []):
                seen.setdefault(self.sentences[sentence])
        return norm(" ¶ ".join(seen))

    def introductions(self, element: str) -> list[str]:
        """The own text of the elements above `element` (the sentence a list item continues)."""
        out, current = [], self.parent.get(element)
        while current:
            text = self._own(self.nodes.get(current) or {})
            if text:
                out.append(text)
            current = self.parent.get(current)
        return out

    def values(self, element: str) -> tuple[set[float], list[Quantity], bool]:
        """The numbers written in an element, in the items under it and in the words that introduce it, and whether all of
        them could be read (`stated_values`)."""
        if element not in self._values:
            texts, below = self.introductions(element), [self.nodes[element]]
            while below:
                node = below.pop()
                texts += [str(x) for x in (node.get("number"), node.get("title"), self._own(node)) if x]
                below += [n for n in node.get("children") or [] if isinstance(n, dict)]
            self._values[element] = stated_values(" ¶ ".join(texts), self.language)
        return self._values[element]

    def cited(self, holder: dict, roles: tuple[str, ...] | None = None, introductions: bool = True) -> str:
        """Everything `holder` (a rule or scope) cites, normalised: its own `src` and the `src` of its nodes."""
        return norm(self.written(holder, roles, introductions))

    def written(self, holder: dict, roles: tuple[str, ...] | None = None, introductions: bool = True) -> str:
        """`cited` as the document writes it."""
        texts, seen = [], set()
        cited = [source for source, _ in all_sources(holder) if not roles or source.role in roles]
        for text in [text for _, _, text in self.units(cited)] + \
                [text for source in cited for text in (self.introductions(source.element) if introductions else [])]:
            if text and text not in seen:
                seen.add(text)
                texts.append(text)
        return " ¶ ".join(texts)

    def sentences_cited(self, holder: dict) -> list[str]:
        """Each text `holder` cites by itself, after the introductions it continues, normalised."""
        return [norm(" ".join([*reversed(self.introductions(element)), text]))
                for _, element, text in self.units([source for source, _ in all_sources(holder)])]


# ── words of a condition ──────────────────────────────────────────────────────────────────────────────────────────────
STOP = frozenset("""nicht einer eines einem einen diese dieser dieses diesem diesen sowie durch gemäß gemaess werden wurde
wird wurden haben hatte seine seiner ihrer ihren ihrem jeder jedes jeden jedem solche solcher welche welcher andere anderer
anderen unter über ueber zwischen innerhalb mindestens höchstens hoechstens which their there where other being shall
should would could about above below under between within least every these those having""".split())


def _roots(text) -> set[str]:
    """The content words of a text (five letters and more), as compared with `_shares`."""
    return {w for w in re.split(r"[^\wäöüß]+|_", norm(text).replace("ß", "ss")) if len(w) >= 5 and w not in STOP and not w.isdigit()}


def _plain(text: str) -> str:
    return norm(text).replace("ß", "ss").replace("ä", "ae").replace("ö", "oe").replace("ü", "ue")


def _shares(words: set[str], haystack_words: set[str]) -> bool:
    """Whether a word of `words` has a root in common with one of `haystack_words`: the same first five letters, or one
    contains the other (compound words: Serienprodukt / Serienherstellung, Kraftfahrzeug / Fahrzeuge)."""
    for a in words:
        for b in haystack_words:
            if a[:5] == b[:5] or (len(b) >= 5 and b in a) or (len(a) >= 5 and a in b):
                return True
    return False


INFLECTION = frozenset(("", "e", "n", "s", "en", "er", "es", "ern", "in", "innen", "se", "sen"))


def condition_words(node, facts: dict, entities: dict) -> tuple[set[str], list[str]]:
    """What a condition names: the words of the labels of its facts (every step of a relation path), of the entities
    its facts belong to, of its leaves' wording, and its literal values (enum values, numbers as written)."""
    words: set[str] = set()
    literals: list[str] = []

    def label_of(name: str):
        parts = name.lstrip("$").split(".")
        owner = parts[0]
        for prop in parts[1:]:
            decl = facts.get(f"{owner}.{prop}") or next((d for n, d in facts.items() if n.endswith("." + prop)), None) or {}
            words.update(_roots(_plain(str(decl.get("label") or ""))))
            words.update(_roots(prop.replace("_", " ")))
            if isinstance(decl.get("items"), str):
                owner = decl["items"]
                words.update(_roots(_plain(str((entities.get(owner) or {}).get("label") or ""))))

    def visit(x):
        if isinstance(x, str):
            literals.append(x)
        elif isinstance(x, bool) or x is None:
            return
        elif isinstance(x, (int, float)):
            literals.append(str(x))
        elif isinstance(x, list):
            for item in x:
                visit(item)
        elif isinstance(x, dict):
            args = x.get("args")
            if x.get("op") in (">=", ">") and isinstance(args, list) and len(args) == 2 and isinstance(args[0], dict) \
                    and args[0].get("op") == "count" and args[1] in (0, 1):
                visit(args[0])  # "there is a …": the 1 is no value of the wording
                return
            for key in ("fact", "over"):
                if isinstance(x.get(key), str):
                    label_of(x[key])
            for key in ("judgement", "unresolved", "evidence", "action"):
                if isinstance(x.get(key), str):
                    words.update(_roots(_plain(x[key])))
            if "value" in x and not isinstance(x["value"], bool):
                literals.append(str(x["value"]))
            for key, value in x.items():
                if key in ("args", "cases", "when", "then", "else", "lookup", "states"):
                    visit(value)
    visit(node)
    return words, literals


def _names_literal(token: str, text: str) -> bool:
    """Whether a (normalised) text names a literal that is not a number: as written, or in an inflected or compound form
    of its words ("Wohngebäude" in "Wohngebäuden", "Industriegebiet" in "Gewerbe- und Industriegebieten")."""
    if len(token) < 2 or token.replace(".", "").isdigit():
        return False
    if re.search(rf"(?<![\wäöüß]){re.escape(token)}(?![\wäöüß])", norm(text)):
        return True
    roots = _roots(_plain(token))
    return bool(roots) and all(_shares({r}, _roots(_plain(text))) for r in roots)


def grounded(node, text: str, facts: dict, entities: dict) -> bool:
    """Whether a condition names something the (normalised) text names. A reference to another rule's outcome, a
    constant and a condition without any word of its own are not judged."""
    if not isinstance(node, dict) or "rule" in node:
        return True
    words, literals = condition_words(node, facts, entities)
    plain = _plain(text)
    if words and _shares(words, _roots(plain)):
        return True
    for literal in literals:
        token = norm(literal)
        if _names_literal(token, text):
            return True
        if token.replace(".", "").isdigit() and re.search(rf"(?<![\d.,]){re.escape(token).replace(chr(92) + '.', '[.,]')}0*(?![\d])", text):
            return True
    short = _short_words(node, facts)  # a condition may be named by short words only ("Akku", "lit", "nass")
    if any(re.search(rf"(?<![\wäöüß]){re.escape(w)}(?![\wäöüß])", plain) for w in short):
        return True
    return not words and not literals and not short


SHORT_STOP = frozenset("der die das den dem des ein eine ist sind hat und oder von vor mit als auf aus bei zum zur nur the and for "
                       "has had are was not any all its per with from that this".split())


def _short_words(node, facts: dict) -> set[str]:
    """The words of three or four letters in the labels and names of the facts a condition reads."""
    out: set[str] = set()
    for item, _ in walk({"x": node}):
        for key in ("fact", "over"):
            name = item.get(key)
            if not isinstance(name, str):
                continue
            parts = name.lstrip("$").split(".")
            for prop in parts[1:]:
                decl = facts.get(f"{parts[0]}.{prop}") or next((d for n, d in facts.items() if n.endswith("." + prop)), None) or {}
                for word in re.split(r"[^a-z0-9]+", _plain(f"{decl.get('label') or ''} {prop.replace('_', ' ')}")):
                    if 3 <= len(word) <= 4 and word not in SHORT_STOP and not word.isdigit():
                        out.add(word)
    return out


def conjuncts(x) -> list:
    """The conditions joined by `and` at the top of an expression."""
    if isinstance(x, dict) and x.get("op") == "and" and isinstance(x.get("args"), list):
        return [c for a in x["args"] for c in conjuncts(a)]
    return [] if x is None or isinstance(x, bool) else [x]


def condition_places(rule: dict) -> int:
    """How many conditions the logic of a rule can hold: the conditions of `when`, the branches of `cases`, the rows
    of a lookup key, an alternative with a condition of its own, and what is left to a person."""
    places = sum(len(c["args"]) if isinstance(c, dict) and c.get("op") == "or" and isinstance(c.get("args"), list) else 1
                 for c in conjuncts(rule.get("when")))
    for node, path in walk({"require": rule.get("require")}):
        if isinstance(node.get("cases"), list):
            places += len(node["cases"])
        if "lookup" in node:
            places += 1
        if node.get("op") == "or":
            # an alternative with conditions of its own, and "not C or R": R is required when C holds
            places += sum(isinstance(a, dict) and a.get("op") in ("and", "not") for a in node.get("args", []))
    places += sum("judgement" in n or "unresolved" in n for n, _ in walk({"when": rule.get("when")}))
    return places


def exception_entries(rule: dict) -> list[tuple[dict, tuple]]:
    """The exceptions of a rule and those that cancel one of them ("es sei denn, …" after "ausgenommen …"), with their paths."""
    return [(x, path) for i, e in enumerate(rule.get("exceptions") or []) if isinstance(e, dict)
            for x, path in ((e, ("exceptions", i)), *((n, ("exceptions", i, "exceptions", k)) for k, n in enumerate(e.get("exceptions") or [])))
            if isinstance(x, dict)]


def negates(node) -> bool:
    """Whether an expression itself turns what it reads into its opposite: `not`, "is false", "is 0"."""
    return isinstance(node, dict) and (node.get("op") in ("not", "!=", "not_in", "none") or node.get("op") in ("==", "<", "<=")
                                       and isinstance(node.get("args"), list) and 0 in node["args"])


def exception_places(rule: dict) -> int:
    """How many exceptions the logic of a rule can hold: its exceptions with those that cancel them, each further way to meet
    the requirement (`or`), and each case a prohibition leaves out ("A, and not B")."""
    def ways(node, forbidden: bool) -> int:
        if isinstance(node, list):
            return sum(ways(n, forbidden) for n in node)
        if not isinstance(node, dict):
            return 0
        op, args = node.get("op"), as_list(node.get("args"))
        here = 0 if op != ("and" if forbidden else "or") else sum(map(negates, args)) if forbidden else len(args) - 1
        return here + sum(ways(x, forbidden != (op in ("not", "none"))) for x in node.values() if isinstance(x, (dict, list)))
    return len(exception_entries(rule)) + ways(rule.get("require"), rule.get("modality") in ("must_not", "should_not"))


# ── what a quoted "condition" may be besides a condition ──────────────────────────────────────────────────────────────
# A reading quotes as `conditions` also phrases that are no condition of when the rule applies, and the logic holds them
# in its own way: the objects it is about ("bei jeder Stufe": an aggregate over the steps), the limits it compares
# ("mindestens 610 mm", "beide Grenzwerte sind eingeschlossen"), a period or event of a duty ("mindestens zehn Jahre
# lang", "nach dem Inverkehrbringen"), what the duty itself names ("für die Marktüberwachungsbehörden"), the object
# class of the rule ("bei einem selbstschließenden Flügel") and, in a derogation, the provision it changes
# ("abweichend von Satz 1"). Such a phrase needs no place in `when`. A phrase with a conditional word ("wenn",
# "sofern", "if") and a phrase with a number the logic does not hold are always conditions.
NUMBER = re.compile(r"(?<![\w.,])\d+(?:[.,]\d+)?(?![\w])")
QUANTIFIED = {
    "de": re.compile(r"\b(?i:jede[rsnm]?|alle[nrs]?|sämtliche[nrs]?)\s+(?:[a-zäöüß][\w-]*\s+){0,2}([A-ZÄÖÜ][\w-]*)"),
    "en": re.compile(r"\b(?:each|every|all)\s+(?:[a-z][\w-]*\s+){0,2}?([a-z][\w-]*)\b", re.I),
}
BOUNDS_WORDS = re.compile(r"\b(?:einschließlich|eingeschlossen|ausschließlich|ausgeschlossen|inklusive|grenzwerte?|"
                          r"inclusive|exclusive|included|excluded|limits?)\b")
DURATION_WORDS = re.compile(r"\b(?:jahre?n?|monate?n?|wochen?|tage?n?|stunden?|minuten?|years?|months?|weeks?|days?|hours?|minutes?)\b")
UNIT_WORDS = re.compile(r"\b(?:einheit(?:en)?|\w*meter[ns]?|grad|sekunden?|units?|\w*met(?:er|re)s?|degrees?|seconds?)\b")
# what a requirement is for ("um die Maschine zu identifizieren", "in order to prevent …"), unless it is a measure ("um 10 %")
PURPOSE = re.compile(r"^um\s+(?!\d|mehr\b|weniger\b|mindestens\b|höchstens\b)(?:.*\s)?(?:zu\s+\w+n|\w+zu\w+n)$|^(?:in\s+order\s+to|so\s+as\s+to)\b")
# an explanation or a reference beside what a phrase names ("Baujahr, d. h. das Jahr, in dem …", "Prüfplakette (siehe Anhang 3)")
EXPLANATION = re.compile(r",?\s*\b(?:d\.\s?h\.|das\s+heißt|i\.\s?e\.|that\s+is\s+to\s+say)\s.*$|\((?:siehe|vgl\.|see|cf\.)[^)]*\)?")
TIME_PREPOSITION = re.compile(r"^(?:vor|nach|bis|seit|ab|before|after|until|since|from)\b")
# a reference to a provision, a table or an equation: its numbers are no values ("abweichend von Satz 1 Nr. 8")
PROVISION_REFERENCE = re.compile(r"(?:§+|\b(?:abs\.|absatz|absätze|satz|sätze|nr\.|nummer[n]?|buchstabe[n]?|art\.|artikel|anhang|anhänge|"
                                 r"kapitel|abschnitt|teil|unterabsatz|tabelle|gleichung|bild|annex|article|paragraph|point|"
                                 r"section|clause|subparagraph|table|equation|figure))\s*\(?[0-9ivxlc]+[a-z]?\)?(?:[.,]\d+)*", re.I)
DEROGATING = {"de": re.compile(r"^(?:abweichend\s+von|in\s+abweichung\s+von|unbeschadet|ungeachtet)\b"),
              "en": re.compile(r"^(?:notwithstanding|by\s+way\s+of\s+derogation\s+from|in\s+derogation\s+from|without\s+prejudice\s+to)\b")}
# words of such phrases that name nothing of the logic: comparisons, fillers
NOT_NAMING = frozenset("""grösser groesser kleiner gleich weniger betragen beträgt betraegt erreichen überschreiten
ueberschreiten unterschreiten jeweils beide beiden beider zusätzlich zusaetzlich ausserdem ferner ebenfalls insgesamt deren
dessen ihrer greater equal exceed exceeding respectively additionally furthermore moreover grössen groessen werte
einzusetzen einsetzen einzuhalten einhalten anzugeben angegeben umzurechnen umgerechnet quantities values expressed""".split())
# a clause that only says which objects it is about: "wenn es sich um Außenseile handelt", "where outdoor ropes are concerned"
ABOUT = {"de": re.compile(r"^(?:wenn|falls|sofern|soweit)\s+es\s+sich\s+(?:dabei\s+)?um\s+(?P<what>.+?)\s+handelt$"),
         "en": re.compile(r"^(?:if|where|when)\s+(?P<what>.+?)\s+(?:is|are)\s+(?:concerned|involved)$")}


# words that point to a provision or introduce an exception, and name no object
REFERRING = frozenset("""ausnahme ausgenommen genannten genannte genannter bezeichneten buchstabe buchstaben absatz absatzes absätze
nummer nummern artikel artikels abschnitt abschnitts anhang anhangs exception except referred mentioned listed point points
article articles paragraph paragraphs section sections annex annexes""".split())


def _same_word(a: str, b: str) -> bool:
    """One word in two forms: the same stem, or one an inflected form of the other (not a compound of it). Written with
    `_plain`, a plural with an umlaut is its singular with one more "e" (Aufzuege, Aufzug)."""
    sa, sb = (re.sub(r"([aou])e", r"\1", re.sub(r"(?:en|er|es|n|s|e)$", "", w)) for w in (a, b))
    return sa == sb or (min(len(sa), len(sb)) >= 6 and (sa.startswith(sb) or sb.startswith(sa)) and abs(len(sa) - len(sb)) <= 3)


def _names(text: str) -> set[str]:
    """The words of a text that may name something, also short ones."""
    return {w for w in re.split(r"[\W_]+", _plain(text)) if len(w) >= 3 and not w.isdigit()} - STOP - SHORT_STOP - NOT_NAMING


def _subject_names(rule: dict, entities: dict) -> set[str]:
    subject = str(rule.get("subject") or "")
    return _names(f"{subject.replace('_', ' ')} {(entities.get(subject) or {}).get('label') or ''}")


def _named_in(word: str, names: set[str]) -> bool:
    """Whether one of the names is the word, or a compound that has it ("Außenseil" says that it is a Seil)."""
    stem = re.sub(r"(?:en|er|es|n|s|e)$", "", word) if len(word) > 4 else word
    return any(_same_word(word, n) or len(stem) >= 4 and stem in n for n in names)


def _logic_values(rule: dict) -> set[str]:
    out: set[str] = set()
    for node, _ in walk({k: rule.get(k) for k in ("when", "require", "exceptions", "means")}):
        for x in [node.get("value"), *(node.get("args") or [])]:
            if isinstance(x, (int, float)) and not isinstance(x, bool):
                out.add(f"{x:g}")
    return out


def _requirement_nodes(rule: dict) -> list[dict]:
    return [n for n, _ in walk({"require": rule.get("require")})]


def restrictive(rule: dict, language: str) -> bool:
    """Whether the rule's own modal words (else its text) restrict a permission to a condition or to a kind of object."""
    reading = rule.get("reading") if isinstance(rule.get("reading"), dict) else {}
    pattern = RESTRICTIVE.get(language)
    # a quote of the modal words often leaves the restricting word out ("dürfen … betrieben werden" of "dürfen nur dann
    # betrieben werden, wenn"): the rule's wording counts as well
    words = [w for w in (reading.get("modal"), rule.get("text")) if isinstance(w, str)]
    return bool(pattern) and any(pattern.search(norm(w)) for w in words)


def _named_by(node, text: str, facts: dict, entities: dict) -> bool:
    return isinstance(node, dict) and bool(condition_words(node, facts, entities)[0]) and grounded(node, text, facts, entities)


def restricted_requirement(text: str, rule: dict, facts: dict, entities: dict, language: str) -> bool:
    """Whether a quoted clause is what a duty or prohibition with restrictive wording requires: "darf nur betreten
    werden, wenn Ausrüstungen benutzt werden" requires the equipment (and forbids its absence). A permission (`may`)
    requires nothing, so there the clause has no place."""
    if rule.get("modality") not in ("must", "must_not", "should", "should_not") or not restrictive(rule, language):
        return False
    leaves = [n for n, _ in walk({"require": rule.get("require")}) if set(n) & {"fact", "over", "action", "evidence", "judgement", "unresolved"}]
    return any(_named_by(leaf, text, facts, entities) for leaf in leaves)


def _in_exception(text: str, rule: dict, facts: dict, entities: dict) -> bool:
    """Whether a quoted clause is the condition of one of the rule's exceptions ("…, soweit die Aufgaben dem nicht
    entgegenstehen" written as an exception): the logic holds it there."""
    return any(_named_by(e.get("when"), text, facts, entities) for e, _ in exception_entries(rule))


def held_elsewhere(quote, rule: dict, facts: dict, entities: dict, language: str) -> bool:
    """Whether a phrase the reading quotes as a condition is held by the logic as something else than a condition of
    `when` (see above). False for a phrase with a conditional word or a number the logic does not hold."""
    text = norm(quote).strip(EDGE)
    if not text:
        return True
    if restricted_requirement(text, rule, facts, entities, language) or _in_exception(text, rule, facts, entities):
        return True
    if softened(text, language) and _left_open(rule):
        return True  # "soweit möglich": the extent is left to a person
    if language in ABOUT and (about := ABOUT[language].search(text)) and (what := _names(about["what"])):
        own = _subject_names(rule, entities)
        return all(_named_in(w, own) for w in what)  # "wenn es sich um Außenseile handelt", in the rule for Außenseile
    if any(p.search(text) for kind, p in MARKERS.get(language, []) if kind in ("condition", "exception")):
        return _in_name_of_fact(text, rule, facts, language)
    if rule.get("type") == "derogation" and DEROGATING.get(language) and DEROGATING[language].search(text):
        return True
    if qualifies(quote, language):
        return True  # how the requirement is measured or met: it needs no place among the conditions
    numbers = [n.replace(",", ".") for n in NUMBER.findall(PROVISION_REFERENCE.sub(" ", text))]
    values = _logic_values(rule)
    if any(f"{float(n):g}" not in values for n in numbers):
        return False
    nodes = _requirement_nodes(rule)
    wording = " ".join(norm(n[k]) for n in nodes for k in ("action", "evidence", "judgement", "unresolved", "before", "from", "to", "by")
                       if isinstance(n.get(k), str))
    if quoted_in(quote, wording):
        return True
    pattern = QUANTIFIED.get(language)
    match = pattern.search(str(quote)) if pattern else None
    if match:
        noun = _roots(_plain(match.group(1))) or {_plain(match.group(1))}
        for node in nodes + [n for n, _ in walk({"when": rule.get("when")})]:
            over = node.get("over")
            if isinstance(over, str):
                decl = facts.get(over) or {}
                named = _roots(_plain(" ".join([over.split(".")[-1].replace("_", " "), str(decl.get("label") or ""),
                                                 str((entities.get(decl.get("items")) or {}).get("label") or "")])))
                if any(_same_word(a, b) for a in noun for b in named):
                    return True
    if BOUNDS_WORDS.search(text) and any(n.get("op") in ("between", "<=", ">=", "<", ">") for n in nodes):
        if not (_roots(_plain(BOUNDS_WORDS.sub(" ", text))) - NOT_NAMING):
            return True
    timed = any(k in n for n in nodes for k in ("for", "within"))
    if DURATION_WORDS.search(text) and timed and not (_roots(_plain(DURATION_WORDS.sub(" ", text))) - NOT_NAMING):
        return True
    if PURPOSE.search(text):
        return True  # what the requirement is for says in no case whether it applies
    said = PROVISION_REFERENCE.sub(" ", EXPLANATION.sub(" ", text))
    rest = _roots(_plain(UNIT_WORDS.sub(" ", DURATION_WORDS.sub(" ", said) if timed else said))) - NOT_NAMING
    if not rest:
        return bool(numbers) or bool(UNIT_WORDS.search(text)) or not _roots(_plain(said)) - NOT_NAMING
    subject = rule.get("subject")
    named: set[str] = set()
    for e in ([subject] if subject else []) + [e for e in entities if subject and is_a(entities, subject, e)]:
        named |= _roots(_plain(f"{e.replace('_', ' ')} {(entities.get(e) or {}).get('label') or ''}"))
    words, _ = condition_words(rule.get("require"), facts, entities)
    words |= _roots(_plain(wording))
    named |= words
    common = [a for a in rest if any(_same_word(a, b) for b in named)]
    if len(common) == len(rest):
        return True
    if TIME_PREPOSITION.search(text) and not any(k in n for n in nodes for k in ("before", "from", "within", "for")):
        return False
    # a quote that names mostly what is required is a part of the duty ("so gebaut, dass der Druck nicht überschritten
    # wird"), and one that names mostly the kind of object the rule is about has its place in the subject
    required = [a for a in rest if _shares({a}, words)]
    return any(len(held) >= 2 and len(held) >= 0.6 * len(rest) for held in (required, common))


def softened(text: str, language: str) -> bool:
    """Whether a (normalised) phrase only softens a duty to what is possible ("soweit möglich", "as far as practicable")."""
    pattern = SOFTENED.get(language)
    return pattern is not None and bool(pattern.search(text)) and not pattern.sub("", text).strip(EDGE + ",")


def _left_open(rule: dict) -> bool:
    """Whether the rule leaves something to a person: a recommendation, an open question, a judgement or open wording."""
    return rule.get("modality") in ("should", "should_not") or bool((rule.get("review") or {}).get("ambiguities")) \
        or any(set(n) & {"judgement", "unresolved"} for n, _ in walk({k: rule.get(k) for k in ("when", "require", "exceptions")}))


def _in_name_of_fact(text: str, rule: dict, facts: dict, language: str) -> bool:
    """Whether a required fact states a conditional clause in its own name or label ("bleibt_verbunden_wenn_geoeffnet"):
    the fact is only true or false about that case. The same of an exception ("ohne_fenster_ausser_zu_fluren")."""
    exception = any(kind == "exception" and p.search(text) for kind, p in MARKERS.get(language, []))
    words = _roots(_plain(EXCEPTING.sub(" ", text))) - NOT_NAMING
    for node, _ in walk({"require": rule.get("require")}):
        if words and isinstance(node.get("fact"), str):
            prop = node["fact"].rsplit(".", 1)[-1]  # of the subject, or of a member of its list ("$v.offen")
            declared = facts.get(node["fact"]) or next((d for n, d in facts.items() if n.endswith("." + prop)), None) or {}
            said = norm(f"{declared.get('label') or ''} {node['fact'].split('.', 1)[-1].replace('_', ' ')}")
            if (EXCEPTING.search(said) if exception else any(p.search(said) for kind, p in MARKERS.get(language, []) if kind == "condition")) \
                    and all(_shares({w}, _roots(_plain(said))) for w in words):
                return True
    return False


# ── wording patterns (German and English) ─────────────────────────────────────────────────────────────────────────────
W = r"[\wäöüß-]+"
CLAUSE_END = re.compile(r"[;:]|[.!?](?:\s|$)|,\s")
MARKERS = {
    "de": [("condition", re.compile(r"(?<!auch )(?<!selbst )(?<!als )\b(?:wenn|sofern|soweit|falls|solange|sobald)\b")),
           ("trigger", re.compile(rf"\bauf\s+(?:{W}\s+){{0,3}}?(?:verlangen|antrag|anforderung|ersuchen|aufforderung|anfrage)\b|"
                                  r"\b(?:erforderlichenfalls|gegebenenfalls|nötigenfalls|notfalls)\b|\bbei\s+bedarf\b")),
           ("exception", re.compile(r"\bes\s+sei\s+denn\b|\bausgenommen\b|\bmit\s+ausnahme\b|\baußer\s+(?:wenn|bei|in|für|an)\b"))],
    "en": [("condition", re.compile(r"(?<!even )\b(?:if|provided\s+that|in\s+case|as\s+long\s+as)\b|(?<![\w] )\bwhere\b(?=\s+(?:the|a|an|it|they|such|no|any|this|that|these|those)\b)")),
           ("trigger", re.compile(rf"\b(?:up)?on\s+(?:{W}\s+){{0,3}}?request\b|\bat\s+the\s+request\s+of\b|"
                                  r"\bwhere\s+(?:necessary|appropriate|applicable|relevant|required)\b|"
                                  r"\bif\s+(?:necessary|appropriate|applicable|required)\b|\bas\s+(?:appropriate|necessary)\b")),
           ("exception", re.compile(r"\bunless\b|\bexcept\b|\bsave\s+(?:where|as)\b|\bwith\s+the\s+exception\s+of\b"))],
}
# the words by which the name or label of a fact sets a case apart
EXCEPTING = re.compile(r"\b(?:ausgenommen|mit\s+ausnahme|außer|ausser|except|other\s+than|unless)\b")
# a phrase that says by what a requirement is measured or how it is met ("entsprechend ihrer Belegungszahl", "in
# Abhängigkeit von der Nutzung", "depending on the number of persons"): part of the requirement, never a condition of
# its applicability (the requirement applies whatever the value is, and a missing value leaves it undecided)
QUALIFIER = {
    "de": re.compile(r"^\W*(?:entsprechend|in\s+abhängigkeit\s+von|abhängig\s+von|je\s+nach|nach\s+maßgabe|nach\s+(?:der|dem|den)?\s*art\b|"
                     r"nach\s+dem\s+(?:[\wäöüß]+\s+)?stand|im\s+hinblick\s+auf|hinsichtlich|"
                     r"nach\s+de[mnr]\s+(?:[\wäöüß]+\s+){0,2}[\wäöüß]*(?:angaben?|anweisung(?:en)?|anleitung(?:en)?|vorgaben?|vorschrift(?:en)?|"
                     r"bestimmung(?:en)?|regeln?|norm(?:en)?|richtlinien?|ordnung(?:en)?|gesetz(?:en)?|grundsätzen?|methoden?|formeln?|muster|"
                     r"anhang|tabellen?|zeichnung(?:en)?)|unter\s+berücksichtigung|im\s+verhältnis\s+zu|bezogen\s+auf|"
                     r"so(?:\s+[\wäöüß]+){0,4}\s*,?\s+dass|nach\s+möglichkeit|möglichst|insbesondere|vor\s+allem|namentlich|"
                     r"(?:das|dies)\s+gilt\s+(?:auch\s+)?(?:insbesondere|vor\s+allem|namentlich))\b"),
    "en": re.compile(r"^\W*(?:depending\s+on|according\s+to|in\s+accordance\s+with|"
                     r"as\s+(?:specified|instructed|described|prescribed|indicated|recommended|laid\s+down)\s+(?:by|in)|"
                     r"commensurate\s+with|appropriate\s+to|"
                     r"having\s+regard\s+to|taking\s+(?:into\s+)?account|in\s+proportion\s+to|relative\s+to|"
                     r"so(?:\s+\w+){0,4}\s+that|such\s+that|in\s+such\s+a\s+(?:way|manner)\s+that|"
                     r"as\s+far\s+as\s+(?:is\s+)?(?:reasonably\s+)?(?:possible|practicable)|where(?:ver)?\s+(?:reasonably\s+)?(?:possible|practicable)|"
                     r"in\s+particular|especially|notably|this\s+applies\s+(?:in\s+particular|especially))\b"),
}
# words that soften a duty to what is possible: the duty binds (`must`, its extent left to a person) or is read as a
# recommendation (`should`); neither reading contradicts the wording
SOFTENED = {
    "de": re.compile(r"\bnach\s+möglichkeit\b|\bmöglichst\b|\bsoweit\s+(?:dies\s+)?(?:möglich|durchführbar)\b|\bim\s+rahmen\s+des\s+möglichen\b"),
    "en": re.compile(r"\bas\s+far\s+as\s+(?:is\s+)?(?:reasonably\s+)?(?:possible|practicable)\b|\bwhere(?:ver)?\s+(?:reasonably\s+)?(?:possible|practicable)\b|"
                     r"\bif\s+possible\b"),
}
# wording that permits only under its condition, or only the objects it describes ("dürfen nur betrieben werden, wenn …",
# "nur solche Räume, die …", "only if"): the condition is what the rule requires, and its absence what it forbids
RESTRICTIVE = {
    "de": re.compile(r"\b(?:nur|ausschließlich|lediglich|erst)\b"),
    "en": re.compile(r"\b(?:only|solely|exclusively)\b"),
}


def qualifies(quote, language: str) -> bool:
    """True if the quoted phrase only says by what the requirement is measured or how it is met (no conditional word)."""
    text = norm(quote).strip(EDGE)
    pattern = QUALIFIER.get(language)
    return bool(pattern and pattern.search(text)) and not any(
        p.search(text) for kind, p in MARKERS.get(language, []) if kind in ("condition", "exception"))


# a conditional clause without a conjunction: "Ist die Wand höher als 2 m, so …"
INVERSION = {"de": re.compile(r"^\W*(?:ist|sind|wird|werden|wurde|wurden|hat|haben|kann|können|liegt|liegen|besteht|bestehen|"
                              r"wendet|erfolgt|enthält|enthalten|überschreitet|unterschreitet)\b[^.;:]{3,300}?,\s+so\s")}

NEG = {"de": r"\b(?:nicht|kein\w*|nie|niemals|weder)\b", "en": r"\b(?:not|no|never|neither|cannot)\b"}
# "ungeschützt", "unauthorised"; no "Unfall", "Union", "underground"
UN_WORD = r"un(?!ter|mittelbar|gefähr|verzüglich|f[aä]ll|der|less\b|i(?:versal|on|que|ted))\w{4,}"
# an absence the wording names, which a fact may state with a "not" ("nicht ohne Prüfung": "nicht geprüft")
ABSENT = {"de": rf"\b(?:ohne|fehl(?:en\w*|t)|{UN_WORD})\b", "en": rf"\b(?:without|lack\w*|missing|{UN_WORD})\b"}


def in_language(patterns: dict[str, str], language: str) -> re.Pattern:
    """The words of a language, of all of them where it is not known: "NOT-HALT" in a German text is no "not"."""
    return re.compile(patterns.get(language) or "|".join(patterns.values()), re.I)
# the modal words of a language, by what they carry. Each entry: (pattern, modalities it carries, modalities with a negation)
MODALS = {
    "de": [(r"\b(?:unzulässig|verboten|untersagt)\b", {"must_not"}, {"may"}),
           (r"\b(?:darf|dürfen)\b[^.;]*\bnur\b|\bnur\b[^.;]*\b(?:darf|dürfen)\b", {"must", "must_not"}, {"must", "must_not"}),
           (r"\b(?:darf|dürfen)\b", {"may"}, {"must_not"}),
           # a restrictive permission ("ist nur zulässig, wenn …") permits nothing beyond its condition: a duty to meet the
           # condition (must) or a prohibition without it (must_not), never a plain permission
           (r"\bnur\b[^.;]{0,80}?\b(?:zulässig|gestattet|erlaubt|statthaft)\b|\b(?:zulässig|gestattet|erlaubt|statthaft)\b[^.;]{0,20}?\bnur\b",
            {"must", "must_not"}, {"must", "must_not"}),
           (r"\b(?:zulässig|gestattet|erlaubt|statthaft)\b", {"may"}, {"must_not"}),
           (r"\b(?:muss|müssen|verpflichtet)\b", {"must"}, {"may"}),
           (r"\b(?:braucht|brauchen)\b", {"may"}, {"may"}),
           # "ist nicht erforderlich": a waiver; "kann erforderlich sein" and "soweit erforderlich" demand nothing
           (r"(?<!\bwenn )(?<!\bfalls )(?<!\bsofern )(?<!\bsoweit )\b(?:erforderlich|notwendig|nötig)\b(?!\s+(?:sein|werden)\b)", {"must"}, {"may"}),
           (r"\b(?:sollten?|empfohlen|empfiehlt|empfehlenswert)\b", {"should"}, {"should_not"}),
           (r"\b(?:soll|sollen)\b", {"must", "should"}, {"must_not", "should_not"}),
           (r"\b(?:ist|sind|hat|haben)\b[^.;]*\bzu\b|\b\w+zu\w+en\b", {"must"}, {"must_not"}),
           (r"\b(?:kann|können|genügt|genügen|ausreichend|reicht|reichen)\b", {"may"}, {"must_not", "may"})],
    "en": [(r"\b(?:prohibited|forbidden)\b", {"must_not"}, {"may"}),
           (r"\b(?:shall|must|may)\s+only\b|\bonly\b[^.;]*\b(?:shall|must|may)\b", {"must", "must_not"}, {"must", "must_not"}),
           (r"\b(?:shall|must)\b|\b(?:is|are)\s+required\s+to\b|\b(?:has|have)\s+to\b|\b(?:is|are)\s+to\b", {"must"}, {"must_not", "may"}),
           (r"\bonly\b[^.;]{0,80}?\b(?:permitted|allowed)\b|\b(?:permitted|allowed)\s+only\b", {"must", "must_not"}, {"must", "must_not"}),
           (r"\bneed\b", {"may"}, {"may"}),
           # "is not required": a waiver; "may be required" and "where necessary" demand nothing
           (r"(?<!\bbe )(?<!\bif )(?<!\bas )(?<!\bwhen )(?<!\bwhere )\b(?:required|necessary|needed)\b", {"must"}, {"may"}),
           (r"\bshould\b|\brecommended\b", {"should"}, {"should_not"}),
           (r"\bmay\b|\b(?:is|are)\s+(?:permitted|allowed)\b|\bcan(?:not)?\b", {"may"}, {"must_not"}),
           (r"\b(?:is|are)\s+sufficient\b|\bsuffices?\b", {"may"}, {"may"})],
}
MODALITIES = ("must", "must_not", "may", "should", "should_not")
# words that point to another text and demand nothing
ONLY_REFERS = re.compile(r"(?i)^\W*(?:siehe|s\.|vgl\.?|vergleiche|see|cf\.?|refer\s+to)(?:\s+(?:auch|hierzu|dazu|also))?\W*$")
# what is disregarded or not counted when a quantity is determined: a convention of measuring, no duty
CONVENTION = {
    "de": re.compile(r"\bbleib(?:t|en)\b[^.;]{0,200}?\b(?:außer\s+betracht|unberücksichtigt|außer\s+ansatz)\b|"
                     r"\b(?:außer\s+betracht|unberücksichtigt|außer\s+ansatz)\s+bleib(?:t|en)\b|"
                     r"\b(?:wird|werden)\b[^.;]{0,200}?\bnicht\s+(?:angerechnet|mitgerechnet|eingerechnet|hinzugerechnet|mitgezählt)\b|"
                     r"\bnicht\s+(?:angerechnet|mitgerechnet|eingerechnet|hinzugerechnet|mitgezählt)\s+(?:wird|werden)\b"),
    "en": re.compile(r"\b(?:is|are|shall\s+be)\s+(?:disregarded|ignored|left\s+out\s+of\s+account)\b|"
                     r"\b(?:is|are|shall)\s+not\s+(?:be\s+)?(?:taken\s+into\s+account|counted|included)\b|\bnot\s+count(?:ed)?\s+towards\b"),
}
DUTIES = ("must", "must_not", "should", "should_not")
# wording that demands that an object has or is given another one: a yes/no fact then says all the sentence says
POSSESSION = {
    "de": re.compile(r"\b(?:besitz(?:t|en)|aufweis(?:t|en)|verfüg(?:t|en)\s+über|vorhanden|ausgestattet|ausgerüstet|versehen|"
                     r"auszustatten|auszurüsten|zu\s+versehen|vorzusehen|bereitzustellen|einzurichten)\b|"
                     r"\b(?:hat|haben)\b(?![^.;]*\bzu\b)|\bweis(?:t|en)\b[^.;]{0,200}?\bauf\b"),
    "en": re.compile(r"\bha(?:ve|s)\b(?!\s+(?:been|to)\b)|\bpossess(?:es)?\b|\b(?:provided|equipped|fitted)\s+with\b|"
                     r"\bthere\s+(?:shall|must|is|are)\b"),
}


def modal_readings(words: str, language: str) -> set[str] | None:
    """The modalities the (normalised) modal words can carry; None when they hold no modal word of the language (an
    indicative verb, which carries a duty in legislation)."""
    negated = bool(re.search(NEG.get(language, r"$^"), words))
    for pattern, plain, with_negation in MODALS.get(language, []):
        if re.search(pattern, words):
            return set(with_negation if negated else plain)
    return None


def _clauses(text: str, language: str) -> list[tuple[str, int, int]]:
    """(kind, start, end) of every conditional clause, trigger and exception in a normalised text."""
    out = []
    inversion = INVERSION.get(language)
    opening = inversion.search(text) if inversion else None
    if opening:
        out.append(("condition", opening.start(), opening.end()))
    for kind, pattern in MARKERS.get(language, []):
        for m in pattern.finditer(text):
            # a trigger is its phrase ("auf Verlangen"); a condition or exception runs to the end of its clause
            end = m.end() if kind == "trigger" else next((m.end() + c.start() for c in CLAUSE_END.finditer(text[m.end():])), len(text))
            out.append((kind, m.start(), max(end, m.end())))
    return out


def _covered(start: int, end: int, text: str, quotes: list[str]) -> bool:
    for quote in quotes:
        for piece in pieces(quote):
            at = text.find(piece)
            while at >= 0:
                if at < end and at + len(piece) > start:
                    return True
                at = text.find(piece, at + 1)
    return False


_LAST: list = []  # the wording of the Legal JSON checked last (a part is checked several times against one document)


def wording_of(legal: dict) -> Wording:
    if _LAST and _LAST[0] is legal:
        return _LAST[1]
    wording = Wording(legal)
    _LAST[:] = [legal, wording]
    return wording


# ── the checks ────────────────────────────────────────────────────────────────────────────────────────────────────────
def check(v, wording: Wording) -> None:
    """Add the findings to the validator `v` (`odos.rule_json.validate.Validator`, which has the Legal JSON)."""
    language = wording.language
    requirements = [r for r in v.rules if r.get("type") in ("requirement", "derogation")]
    primary_units: dict[str, list[dict]] = {}
    for rule in requirements:
        for key, _, _ in wording.units([source for source in sources(rule.get("src")) if source.role == "primary"]):
            primary_units.setdefault(key, []).append(rule)
    for rule in v.rules:
        v._rule = rule
        _values(v, rule, wording)
    for rule in requirements:
        v._rule = rule
        text = wording.cited(rule)
        context = wording.context(rule)
        _reading(v, rule, rule.get("reading"), text, wording, ("conditions", "exceptions", "modal"), context=context)
        _grounding(v, rule, " ¶ ".join(t for t in (text, context) if t))
        _places(v, rule, language, text)
        _temporal(v, rule, wording, language)
        if rule.get("type") == "requirement":
            _modality(v, rule, wording, language)
            _uncovered(v, rule, wording, language, primary_units)
            _subject_clause(v, rule, wording, language)
            _boolean_for_object(v, rule, wording, language)
            _qualifier(v, rule, wording, language)
    v._rule = None
    for index, scope in enumerate(v.rs.get("scopes", []) or []):
        if isinstance(scope, dict):
            _scope(v, scope, index, wording)


def holds_value(texts: list[tuple[set[float], list[Quantity], bool]], value: float, unit: str | None) -> bool:
    """Whether one of the texts (`stated_values`) writes a number of the logic, in one of the forms `_values` names."""
    from odos.rule_json.validate import _matches
    forms = {value, value * 100, abs(value - 1) * 100} | ({value - 1, value + 1} if unit is None and value == int(value) else set())
    return any(any(Quantity(n, "").matches(forms) for n in written) or any(_matches(q, [(value, unit)]) for q in quantities)
               for written, quantities, _ in texts)


def _values(v, rule: dict, wording: Wording) -> None:
    """Every number of the logic must stand in what the rule cites or refers to (`references`): as it is, in another unit,
    as what is added to the whole ("um 10 % überschreiten": 1.1) or as the whole number next to it ("mehr als zwei": at
    least 3). 0, 1 and 2 also stand for "kein", "ein" and "mehrere", and a period ("P14D") may be written in another unit
    ("zwei Wochen"). Nothing is reported when the text writes a number in a form that is not read ("zweihundert")."""
    from odos.rule_json.validate import logic_numbers
    numbers = [(abs(n), unit) for n, unit in logic_numbers(rule, durations=False) if abs(n) not in (0, 1, 2)]
    named = [source.element for source, _ in all_sources(rule)] + [r.get("element") for r in rule.get("references") or [] if isinstance(r, dict)]
    cited = {element for element in named if isinstance(element, str)} & wording.nodes.keys()
    if not numbers or not cited:
        return
    texts = [wording.values(element) for element in cited]
    foreign = [f"{value:g}{f' {unit}' if unit else ''}" for value, unit in numbers if not holds_value(texts, value, unit)]
    if foreign and all(read for _, _, read in texts):
        v.add("source_mismatch", "value_not_stated", f"the logic holds {', '.join(dict.fromkeys(foreign))}, which the cited text does "
              "not state: cite the provision the value comes from, or correct the value")


def _reading(v, holder: dict, reading, text: str, wording: Wording, kinds: tuple[str, ...], path: tuple = (), context: str = "",
             **where) -> None:
    """`context`: the sentences before the cited ones in the same provision. A condition quoted from there is carried
    by the sentence that continues them; the modal words and exceptions are the cited sentence's own."""
    if not isinstance(reading, dict):
        return
    for kind in kinds:
        value = reading.get(kind)
        for i, quote in enumerate([value] if isinstance(value, str) else value if isinstance(value, list) else []):
            if not isinstance(quote, str) or quoted_in(quote, text):
                continue
            if kind == "conditions" and context and quoted_in(quote, context):
                continue
            at = (*path, "reading", kind) if isinstance(value, str) else (*path, "reading", kind, i)
            what = {"conditions": "a condition", "exceptions": "an exception", "exclusions": "an exclusion", "modal": "the modal words"}[kind]
            if any(abridged(quote, sentence, wording.language, kind == "modal") for sentence in wording.sentences_cited(holder)):
                continue
            if quoted_in(quote, wording.document):
                v.add("potential_issue", "quote_outside_sources",
                      f"the reading quotes {quote[:90]!r} as {what}; these words are in the document, but not in the text "
                      "this record cites: cite the element that carries them, or remove what they do not support.", at, **where)
            else:
                v.add("potential_issue", "quote_not_in_source",
                      f"the reading quotes {quote[:90]!r} as {what}, but the document does not contain these words: "
                      "the text does not state it. Quote the wording exactly, or remove what it does not state.", at, **where)


def _grounding(v, rule: dict, text: str) -> None:
    """Every condition of `when` and of each exception names something the cited wording names, or the sentences
    before it in the same provision (a condition that the sentence carries on from them is not invented)."""
    if not text:
        return
    groups = [(("when",), conjuncts(rule.get("when")))]
    groups += [((*path, "when"), conjuncts(e.get("when"))) for e, path in exception_entries(rule)]
    for path, conditions in groups:
        loose = [c for c in conditions if not grounded(c, text, v.facts, v.entities)]
        if loose:
            names = ", ".join(sorted({n.get("fact") or next(iter(n)) for c in loose for n, _ in walk(c) if "fact" in n or set(n) & {"judgement", "unresolved", "evidence", "action"}})[:4])
            v.add("potential_issue", "condition_not_grounded",
                  f"{len(loose)} condition(s) here ({names}) name nothing the cited wording names: a restriction the text does "
                  "not state? State only conditions of the wording (and cite the sentence that carries each), with facts "
                  "labelled by the document's own terms.", path)


# a condition that leaves to a person whether something is demanded at all: "falls erforderlich", "gegebenenfalls", "where appropriate"
WHERE_NECESSARY = re.compile(
    r"(?:nur\s+)?(?:falls|soweit|sofern|wenn|wo)\s+(?:(?:dies|es|sie)\s+)?(?:erforderlich|notwendig|nötig|zutreffend|angebracht|anwendbar|relevant|zweckmäßig)"
    r"(?:\s+(?:ist|sind))?|(?:erforderlichen|gegebenen|nötigen|not)falls|"
    r"(?:only\s+)?(?:where|if|when|as)\s+(?:(?:it\s+is|they\s+are)\s+)?(?:necessary|appropriate|applicable|relevant|required|needed)", re.I)


def stated_conditions(rule: dict, facts: dict, entities: dict, language: str, text: str = "") -> list[str]:
    """The quoted conditions of a rule's reading that need a place of their own in the logic (not held elsewhere).
    `text`: the cited wording, to see whether a quote continues a list that a qualifier opens."""
    reading = rule.get("reading") if isinstance(rule.get("reading"), dict) else {}
    return [q for q in reading.get("conditions") or [] if isinstance(q, str)
            and not held_elsewhere(q, rule, facts, entities, language) and not _continues_qualifier(q, text, language)]


def _continues_qualifier(quote, text: str, language: str) -> bool:
    """Whether a quoted phrase is an item of a list that a qualifier of its sentence opens ("je nach Abmessung und
    Nutzung, der Brandgefährdung …, der größtmöglichen Anzahl …"): it says by what the requirement is measured as well."""
    pattern = QUALIFIER.get(language)
    head = (pieces(quote) or [""])[0]
    at = text.find(head) if text and head else -1
    if not pattern or at < 0:
        return False
    start = max(text.rfind(mark, 0, at) for mark in ".;:¶") + 1
    before = text[start:at]
    opener = re.compile(pattern.pattern.replace(r"^\W*", r"\b", 1))
    found = list(opener.finditer(before))
    return bool(found) and not any(p.search(before[found[-1].end():]) for kind, p in MARKERS.get(language, [])
                                   if kind in ("condition", "exception"))


# a quoted phrase that is a condition, or an exception, by its own words and not only because it is quoted as one
CONDITION_WORDS = {
    "de": re.compile(r"^\W*(?:(?:auch|nur|insbesondere|es\s+sei\s+denn)[,\s]+)?(?:wenn|falls|sofern|soweit|solange|bevor|nachdem|sobald|"
                     r"während(?!\s+de[rs]\s+(?:gesamten|ganzen)\b)|(?:vor|nach)\s+de[mrn]|in\s+bezug\s+auf|in\s+(?:den\s+)?fällen|bei\s+jede[rm]?)\b"),
    "en": re.compile(r"^\W*(?:(?:even|only|in\s+particular)\s+)?(?:if|when|where|before|after|unless|while|as\s+long|in\s+cases?)\b"),
}
EXCEPTION_WORDS = {
    "de": re.compile(r"\b(?:ausgenommen|ausnahmen?|außer|es\s+sei\s+denn|kann|können|darf|dürfen)\b|\bg(?:il|el)t(?:en)?\s+nicht\b"),
    "en": re.compile(r"\b(?:unless|except(?:ions?)?|may|need\s+not)\b|\bdo(?:es)?\s+not\s+apply\b"),
}


def _named_nowhere(v, rule: dict, quote: str, held: list) -> bool:
    """Whether none of the expressions `held` names a word or a number of a quoted phrase, beside the words of the
    rule's own object. A phrase the requirement itself states for the most part is not judged."""
    text = _plain(PROVISION_REFERENCE.sub(" ", norm(quote)))
    own = _subject_names(rule, v.entities)
    words = {w for w in _roots(text) - NOT_NAMING - REFERRING if not _named_in(w, own)}
    if not words or any(grounded(node, text, v.facts, v.entities) for node in held):
        return False
    stated = condition_words(rule.get("require"), v.facts, v.entities)[0]
    return 2 * sum(_shares({w}, stated) for w in words) < len(words)


def _states_the_rest(v, node, quote: str, language: str) -> bool:
    """Whether a condition of `when` states a quoted exception by what remains: an area of at least 100 m² "except halls of less
    than 100 m²", used ropes "except unused ropes", one value of a list "except" another one, or simply `not` what is excepted."""
    if not isinstance(node, dict):
        return False
    text = norm(quote)
    if negates(node):
        return grounded(node, text, v.facts, v.entities)
    args = node["args"] if isinstance(node.get("args"), list) else []
    if node.get("op") in ("<", "<=", ">", ">="):
        from odos.rule_json.completeness import opposite_bound
        numbers = {f"{float(n.replace(',', '.')):g}" for n in NUMBER.findall(text)}
        return bool(numbers & _logic_values({"when": node})) and opposite_bound(node, text)
    if node.get("op") in ("==", "in") and args and isinstance(args[0], dict):
        listed = (v.facts.get(str(args[0].get("fact"))) or {}).get("values")
        chosen = {str(x) for a in args[1:] for x in (a if isinstance(a, list) else [a])}
        return isinstance(listed, list) and any(grounded({"value": str(x)}, text, v.facts, v.entities) for x in listed if str(x) not in chosen)
    return "op" not in node and grounded(node, text, v.facts, v.entities) \
        and any(in_language(words, language).search(text) for words in (NEG, ABSENT))


def _places(v, rule: dict, language: str = "", text: str = "") -> None:
    reading = rule.get("reading")
    if not isinstance(reading, dict):
        return
    stated = stated_conditions(rule, v.facts, v.entities, language, text)
    places = condition_places(rule)
    where = [q for q in stated if WHERE_NECESSARY.fullmatch(norm(q).strip(" ,.;:"))]
    if where and len(stated) > places and not any("judgement" in n or "unresolved" in n for n, _ in walk({"w": rule.get("when")})):
        v.add("potential_issue", "necessity_not_in_logic",
              f"the wording demands this only where it is called for ({where[0]!r}), the rule in every case: state it as `when`, "
              "{\"judgement\": question}, because a person decides it.", ("when",))
        stated = [q for q in stated if q not in where]
    entries = [e for e, _ in exception_entries(rule)]
    if len(stated) > places and language in CONDITION_WORDS:
        held = [rule.get("when"), *(e.get("when") for e in entries), *(n for n in _requirement_nodes(rule) if "cases" in n)]
        nowhere = [q for q in stated if CONDITION_WORDS[language].search(norm(q)) and _named_nowhere(v, rule, q, [h for h in held if isinstance(h, dict)])]
        if nowhere:
            v.add("potential_issue", "condition_only_quoted",
                  f"the reading quotes a condition ({nowhere[0][:90]!r}), and nothing of the logic states it: the rule also applies where it does "
                  "not hold. It is an operand of `when` (`unresolved` when it cannot be expressed).", ("when",))
            stated = [q for q in stated if q not in nowhere]
    if len(stated) > places:
        v.add("potential_issue", "condition_not_in_logic",
              f"the reading quotes {len(stated)} condition(s) of the wording ({'; '.join(repr(q[:60]) for q in stated[:3])}), "
              f"the logic holds {places}: each condition or trigger is an operand of `when` (or a case, an exception, "
              "`unresolved`), never only in the description.", ("when",))
    # "… genügt nicht", "erfüllt diese Anforderung nicht", "is not sufficient": a sentence that denies that something
    # satisfies the requirement confirms the requirement; a reading that lists it as an exception is no missing exception
    exceptions = [q for q in reading.get("exceptions") or [] if isinstance(q, str) and not CONFIRMING.search(q)
                  and not any(_states_the_rest(v, c, q, language) for c in conjuncts(rule.get("when")))]
    places = exception_places(rule)
    if language in EXCEPTION_WORDS:
        released = [*entries, *(a for n in _requirement_nodes(rule) if n.get("op") == "or" for a in n.get("args") or [] if isinstance(a, dict)),
                    *(n for n, _ in walk({"w": rule.get("when")}) if n.get("op") in ("not", "!=", "not_in", "none", "or"))]
        said = _roots(_plain(" ".join(str(e.get("text") or "") for e in entries)))
        nowhere = [q for q in exceptions if EXCEPTION_WORDS[language].search(norm(q)) and _named_nowhere(v, rule, q, released)
                   and not _shares(_roots(_plain(norm(q))) - REFERRING - NOT_NAMING, said)]
        if nowhere:
            v.add("potential_issue", "exception_only_quoted",
                  f"the reading quotes an exception ({nowhere[0][:90]!r}), and nothing of the logic states it: the rule fails what the text releases. "
                  "It is an entry of `exceptions` (`unresolved` when it cannot be expressed), or of the `exceptions` of the one it cancels.",
                  ("exceptions",))
            exceptions = [q for q in exceptions if q not in nowhere]
    if len(exceptions) > places:
        v.add("potential_issue", "exception_not_in_logic",
              f"the reading quotes {len(exceptions)} exception(s) or alternative(s) ({'; '.join(repr(q[:60]) for q in exceptions[:3])}), "
              f"the rule holds {places}: each is an entry of `exceptions` (or an alternative of an `or`).", ("exceptions",))


CONFIRMING = re.compile(
    r"(?i)\b(?:genügt|genügen|reicht|reichen|erfüllt|erfüllen)\b[^.;]{0,80}?\bnicht\b(?![^.;]{0,20}\b(?:aus|zu)\b[^.;]*\b(?:wenn|sofern|falls)\b)|"
    r"\b(?:ist|sind)\s+(?:nicht|keine?)\s+(?:ausreichend|genügend|hinreichend)\b|\bnicht\s+(?:ausreichend|genügend)\b|"
    r"\b(?:is|are)\s+not\s+(?:sufficient|enough|adequate)\b|\b(?:does|do)\s+not\s+(?:satisfy|meet|fulfil+)\b|"
    r"\b(?:fails?|failing)\s+to\s+(?:satisfy|meet)\b")

# a convention phrase that a verb of permission governs is worded as a prohibition, and is one
PERMISSION_VERB = {"de": re.compile(r"\b(?:darf|dürfen)\b"), "en": re.compile(r"\bmay\b")}


def _clause(text: str, match) -> tuple[int, int]:
    """Where the clause around a match begins and ends."""
    start = max(text.rfind(mark, 0, match.start()) for mark in ".;¶") + 1
    return start, next((match.end() + m.start() for m in re.finditer(r"[.;¶]", text[match.end():])), len(text))


def _convention(text: str, language: str):
    """The first wording of a measuring or counting convention in a (normalised) text. A phrase governed by a verb of
    permission ("dürfen … nicht angerechnet werden", "may not be counted") is worded as a prohibition and is none."""
    for match in CONVENTION[language].finditer(text):
        start, end = _clause(text, match)
        if not PERMISSION_VERB[language].search(text[start:end]):
            return match
    return None


def _span(quote, text: str) -> str:
    """The stretch of `text` from the first to the last part of a quote with ellipses, when the parts follow each
    other within one sentence; else ''."""
    parts = pieces(quote)
    if len(parts) < 2:
        return ""
    start = text.find(parts[0])
    at = start
    for part in parts:
        at = text.find(part, at) if at >= 0 else -1
        if at < 0:
            return ""
        at += len(part)
    span = text[start:at]
    return span if len(span) <= 400 and not re.search(r"[.;!?¶]\s", span) else ""


def _tight_span(parts: list[str], sentence: str) -> str:
    """The shortest stretch of a sentence that holds the parts of a quote in order; '' when they are not all in it."""
    best = ""
    at = sentence.find(parts[0]) if parts else -1
    while at >= 0:
        end, ok = at, True
        for part in parts:
            end = sentence.find(part, end)
            if end < 0:
                ok = False
                break
            end += len(part)
        if ok and (not best or end - at < len(best)):
            best = sentence[at:end]
        at = sentence.find(parts[0], at + 1)
    return best


# a word the modal words of a sentence carry that a quote with ellipses may leave out: a restriction, or a negation right
# after the modal verb ("dürfen keine … aufweisen", "darf nicht"); a negation further away ("zum Schutz der nicht
# rauchenden Beschäftigten") belongs to another phrase
LEFT_OUT = {"de": re.compile(r"\b(?:nur|ausschließlich|lediglich)\b|\b(?:darf|dürfen|muss|müssen|soll|sollen|kann|können|ist|sind)\s+"
                             r"(?:[\wäöüß]+\s+)?(?:nicht|kein\w*|niemals)\b"),
            "en": re.compile(r"\b(?:only|solely|exclusively)\b|\b(?:shall|must|may|should|can)\s+(?:\w+\s+)?(?:not|never)\b")}


def _stated_modalities(modal: str, cited: str, language: str) -> set[str] | None:
    """What the modal words carry as the cited sentences state them, when the quote leaves out a word of them
    (`LEFT_OUT`, `fronted`) or holds no modal word: per sentence, the shortest stretch from the first to the last part of
    the quote it holds; the modalities of several sentences together. None when the sentences add nothing to the quote."""
    parts = [p for p in pieces(modal) if p.strip()]
    pattern = LEFT_OUT.get(language)
    quoted = norm(modal)
    out: set[str] = set()
    found = False
    adds = modal_readings(quoted, language) is None
    for sentence in re.split(r"(?<=[.;!?¶])\s+", cited):
        held, at = [], 0
        for part in parts:  # the parts of the quote this sentence holds, in their order
            position = sentence.find(part, at)
            if position >= 0:
                held.append(part)
                at = position + len(part)
        span = _tight_span(held, sentence) if held else ""
        opening = fronted(sentence[:sentence.find(span)], language) if span else ""
        carried = modal_readings(f"{opening} {span}", language) if span else None
        if carried is not None:
            out |= carried
            found = True
            adds |= bool(opening) or bool(pattern and any(m.group(0) not in quoted for m in pattern.finditer(span)))
    return out if found and adds else None


def _same_limit(rule: dict, modality: str, carried: set[str]) -> bool:
    """Whether the rule states a limit of the wording by the other modality: "darf 2 m nicht unterschreiten" as a duty
    with `>=`, "dürfen bis zu drei … liegen" as a prohibition with `>`. The two say the same; whether the comparison has
    the right direction is checked by itself (`semantics.inverted_limit`, `meaning.limit_boundary`)."""
    root = rule.get("require")
    limit = isinstance(root, dict) and root.get("op") in ("<", "<=", ">", ">=")
    return limit and bool({"must": {"must_not"}, "must_not": {"must", "may"}}.get(modality, set()) & carried)


def _modality(v, rule: dict, wording: Wording, language: str) -> None:
    if language not in MODALS or rule.get("modality") not in MODALITIES:
        return
    modality = rule["modality"]
    primary = wording.cited(rule, roles=("primary",), introductions=False)
    reading = rule.get("reading") if isinstance(rule.get("reading"), dict) else {}
    modal = reading.get("modal") if isinstance(reading.get("modal"), str) else None
    # what the rule itself states, without the sentences its exceptions cite. "… müssen 2 m breit sein; Vorsprünge bleiben
    # außer Betracht" states a duty and a convention: the modal words quoted say which of the two the rule reads
    own = wording.cited({"src": rule.get("src")}, roles=("primary",), introductions=False)
    convention = _convention(own, language) if own else None
    if convention and modal:
        start, end = _clause(own, convention)
        if quoted_in(modal, own[:start] + own[end:]):
            convention = None
    if convention:
        if modality in DUTIES:
            v.add("potential_issue", "convention_as_duty",
                  f"the wording says what is disregarded or not counted ({convention.group(0)[:70]!r}): that determines how "
                  "something is measured and is no duty. Write a `definition` of what is disregarded (a kind of object, or a "
                  "yes/no fact, with the stated criteria as `means`), not a requirement.", ("modality",))
        return
    softened = bool(primary and SOFTENED[language].search(primary)) if language in SOFTENED else False
    if modal and modality in DUTIES and ONLY_REFERS.match(norm(modal)):
        v.add("potential_issue", "reference_as_duty",
              f"the words quoted as modal ({modal[:40]!r}) only point to another text: this sentence demands nothing by itself. Keep the rule "
              "only if the provision makes that text binding.", ("modality",))
        return
    if modal and quoted_in(modal, wording.cited(rule)):
        carried = modal_readings(norm(modal), language)
        # the quote leaves out words of the sentence that belong to its modal words ("dürfen … aufweisen" of "dürfen
        # keine … aufweisen", "sind … zulässig, wenn" of "sind nur zulässig, wenn"), or joins the modal words of several
        # sentences ("muss … sein … darf … aufweisen"): what the sentences themselves carry decides
        stated = _stated_modalities(modal, wording.cited(rule), language)
        if stated is not None:
            carried = stated
        if softened and modality in ("should", "should_not") and (carried is None or carried & {"must", "must_not"}):
            return  # "sind nach Möglichkeit … auszurüsten": a duty as far as possible, read as a recommendation
        if carried is None and modality in ("may", "should", "should_not"):
            v.add("potential_issue", "modality_wording",
                  f"the modal words quoted ({modal[:60]!r}) hold no word of permission or recommendation, the modality is "
                  f"`{modality}`: an indicative statement in a binding text is a duty (`must`).", ("modality",))
        elif modality == "may" and carried == {"must", "must_not"}:
            v.add("potential_issue", "restriction_as_permission",
                  "the wording permits this only under the condition it names, and the rule is a plain permission (`may`), which nothing "
                  "can violate: state what follows \"only\" as what is required (`must`), and the act or state it restricts as `when`.", ("modality",))
        elif carried is not None and modality not in carried and not _same_limit(rule, modality, carried):
            v.add("potential_issue", "modality_wording",
                  f"the modal words quoted ({modal[:60]!r}) read as {' or '.join(sorted(carried))}, the modality is `{modality}`.",
                  ("modality",))
        return
    if not primary:
        return
    carried_by = {m for pattern, plain, negated in MODALS[language] for m in plain | negated if re.search(pattern, primary)}
    present = [(pattern, plain, negated) for pattern, plain, negated in MODALS[language] if re.search(pattern, primary)]
    if modality in ("should", "should_not") and not softened and not any(m in carried_by for m in ("should", "should_not")):
        v.add("potential_issue", "modality_wording",
              f"the modality is `{modality}`, but the cited wording has no recommending word: a statement without a modal "
              "word in a binding text is a duty.", ("modality",))
    elif modality == "must" and present and all(plain == {"may"} and negated == {"must_not"} for _, plain, negated in present) \
            and not re.search(NEG[language], primary):
        v.add("potential_issue", "modality_wording",
              "the cited wording only permits (its modal words carry `may`), the modality is `must`: a permission's "
              "condition is its `when`, never a duty.", ("modality",))


def _uncovered(v, rule: dict, wording: Wording, language: str, primary_units: dict[str, list[dict]]) -> None:
    """A conditional clause, trigger or exception of the rule's own wording that the logic does not hold. With a
    reading: a clause that no quoted condition or exception of a rule citing that text covers, unless the logic has a
    place no quote accounts for. Without one: only when the rule has no place for a condition at all, and for a
    conjunction only when no other rule shares the text."""
    if language not in MARKERS:
        return
    has_reading = isinstance(rule.get("reading"), dict)
    places = condition_places(rule) + exception_places(rule) + sum("unresolved" in n or "judgement" in n or "cases" in n for n, _ in walk({"r": rule.get("require")}))
    # a condition is reported already (a sentence that opens with it, a quoted one without a place): only an exception is news
    told = any(f["rule"] == rule.get("id") and f["code"] in ("condition_not_in_logic", "condition_only_quoted") for f in v.report.findings)
    missing = []
    for key, _, unit in wording.units([source for source in sources(rule.get("src")) if source.role == "primary"]):
        text = norm(unit)
        sharing = primary_units.get(key, [rule])
        quotes, excepted = ([q for r in sharing for kind in kinds for q in (r.get("reading") or {}).get(kind) or [] if isinstance(q, str)]
                            if has_reading else [] for kinds in (("conditions", "exceptions"), ("exceptions",)))
        for kind, start, end in _clauses(text, language):
            if _in_wording_of_logic(rule, text[start:end]) or _in_name_of_fact(text[start:end], rule, v.facts, language):
                continue  # the duty, evidence, open question or fact names the clause as part of what it requires
            if any(restricted_requirement(text[start:end], r, v.facts, v.entities, language) for r in sharing):
                continue  # "nur zulässig, wenn …": the clause is what a duty that cites this text requires
            if kind == "exception" and exception_places(rule) and not _roots(_plain(text[start:end])) - REFERRING - NOT_NAMING:
                continue  # "Ausgenommen sind: …" opens the list of the exceptions the rule holds
            if has_reading:
                # a condition that quotes a word of an exception ("vessels … for gases") does not quote the exception
                if not _covered(start, end, text, quotes) or kind == "exception" and not (
                        _covered(start, end, text, excepted) or _covered(start, start + 3, text, quotes)):
                    missing.append((kind, text[start:end]))
            elif not places and (kind != "condition" or len(sharing) == 1) and not _in_forbidden_state(v, rule, re.split(r"[.;¶]", text[start:], maxsplit=1)[0]):
                missing.append((kind, text[start:end]))
    # an exception needs a place of its own: other conditions of the rule do not hold it. A sentence of several rules
    # names one for some of them ("vessels, except those of point b, and piping")
    own_words = _roots(rule.get("text"))
    lost = [clause for kind, clause in dict.fromkeys(missing) if kind == "exception" and _shares(_roots(clause) - REFERRING, own_words)]
    # a condition may state it ("nicht freistehend"), when it is one of the same thing
    if lost and not exception_places(rule) and not any(
            n.get("op") in ("not", "not_in", "!=") and _shares(_roots(_plain(lost[0])) - REFERRING, condition_words(n, v.facts, v.entities)[0])
            for n, _ in walk(rule.get("when"))) and not any(_states_the_rest(v, c, lost[0], language) for c in conjuncts(rule.get("when"))):
        v.add("potential_issue", "exception_left_out",
              f"the cited wording names an exception ({lost[0][:90]!r}) that neither the reading nor the logic holds: it is an entry of "
              "`exceptions` (`unresolved` when it cannot be expressed).", ("exceptions",))
        missing = [m for m in missing if m[0] != "exception"]
    if told:
        return
    if has_reading:  # a place of the logic that no quote accounts for may hold a clause the reading did not quote
        own = rule["reading"]
        spare = places - len(stated_conditions(rule, v.facts, v.entities, language, wording.cited(rule))) \
            - len([q for q in own.get("exceptions") or [] if isinstance(q, str)])
        if spare >= len(set(missing)):
            missing = []
    asked = any(isinstance(a, dict) and a.get("about") == "condition" for a in (rule.get("review") or {}).get("ambiguities") or [])
    if missing and asked and not places:
        # the open question tells the reviewer, but the logic still applies in every case (the instructions keep an
        # unclear condition as `unresolved` in `when`); a finding of its own, so that the question is not counted twice
        listed = "; ".join(f"{kind} {clause[:80]!r}" for kind, clause in list(dict.fromkeys(missing))[:3])
        v.add("potential_issue", "condition_only_as_question",
              f"the rule asks an open question about a condition, but its logic holds none ({listed}): it would apply in "
              "every case. Keep the unclear condition at its place: {\"unresolved\": wording, \"reason\": …} as an operand of `when`.",
              ("when",))
    elif missing:
        listed = "; ".join(f"{kind} {clause[:80]!r}" for kind, clause in list(dict.fromkeys(missing))[:3])
        v.add("potential_issue", "condition_not_in_logic",
              f"the cited wording has {len(set(missing))} clause(s) the logic does not hold: {listed}. A condition or trigger "
              "is an operand of `when`, an exception an entry of `exceptions` (`unresolved` when it cannot be expressed).", ("when",))


# a relative clause that says which of the objects a sentence is about: "Türen, die in Fluchtwegen liegen, müssen …",
# "Doors which lead to an escape route shall …"
RELATIVE = {
    "de": re.compile(r"^\W*(?:[\wäöüß-]+\s+){0,5}?[\wäöüß-]+,\s+(?:(?:in|an|auf|bei|für|mit|von|aus|über|unter|durch)\s+)?(?:die|der|das|denen|deren|dessen|dem|den)\s+"
                     r"(?P<clause>[^.;:]{8,260}?),\s+(?:muss|müssen|darf|dürfen|ist|sind|soll|sollen|sollte|sollten|hat|haben|kann|können|bedarf|bedürfen)\b"),
    "en": re.compile(r"^\W*(?:[\w-]+\s+){0,5}?[\w-]+,?\s+(?:(?:in|on|at|for|with|by|from|through|to)\s+)?(?:which|that|whose|where)\s+"
                     r"(?P<clause>[^.;:]{8,260}?),?\s+(?:shall|must|may|should|is\s+to|are\s+to|need)\b"),
}


def _subject_clause(v, rule: dict, wording: Wording, language: str) -> None:
    """The sentence restricts its subject by a relative clause, and nothing of the rule names what that clause says:
    the rule then applies to every object of its subject. Held: by a condition of `when` or of an exception, by the
    kind of object the rule is about, by a scope written for that kind, or by wording a person assesses."""
    pattern = RELATIVE.get(language)
    if not pattern or any(f["rule"] == rule.get("id") and f["code"] in ("condition_not_in_logic", "condition_only_quoted", "condition_only_as_question")
                          for f in v.report.findings):
        return
    subject = rule.get("subject")
    held: set[str] = set()
    for e in [subject] if isinstance(subject, str) else []:
        held |= _roots(_plain(f"{e.replace('_', ' ')} {(v.entities.get(e) or {}).get('label') or ''}"))
    parts = [rule.get("when"), *(e.get("when") for e, _ in exception_entries(rule))]
    for part in parts:
        held |= condition_words(part, v.facts, v.entities)[0]
    for node, _ in walk({k: rule.get(k) for k in ("when", "require", "exceptions")}):
        for key in ("action", "evidence", "judgement", "unresolved"):
            if isinstance(node.get(key), str):
                held |= _roots(_plain(node[key]))
    reading = rule.get("reading") if isinstance(rule.get("reading"), dict) else {}
    for _, _, unit in wording.units([source for source in sources(rule.get("src")) if source.role == "primary"]):
        match = pattern.search(norm(unit))
        if not match:
            continue
        clause = match.group("clause")
        words = _roots(_plain(clause)) - NOT_NAMING
        if not words or _shares(words, held) or PROVISION_REFERENCE.search(clause) and any("rule" in n for n, _ in walk(parts)):
            continue  # "Matten, für die Absatz 1 gilt, …": held by a reference to the rule of that provision
        if any(restricted_requirement(clause, rule, v.facts, v.entities, language) for _ in [0]):
            continue  # "nur solche Räume, die …": the clause is what is required
        quoted = [q for q in reading.get("conditions") or [] if isinstance(q, str)]
        v.add("potential_issue", "condition_not_in_logic",
              f"the wording restricts what it is about by a clause ({clause[:90]!r}) that nothing of the logic names"
              + (" although the reading quotes it" if _covered(match.start("clause"), match.end("clause"), norm(unit), quoted) else "")
              + f": the rule applies to every {subject}. State the clause as a condition of `when` (or write the rule for "
              "that kind of object).", ("when",))
        return


def _in_wording_of_logic(rule: dict, clause: str) -> bool:
    """Whether a clause of the wording stands in the wording of the rule's logic (an action "…, falls dies nicht möglich
    ist, auf ihrer Verpackung …", an `unresolved` sentence): the person who assesses it reads the clause there."""
    wording = " ".join(norm(n[k]) for n, _ in walk({k: rule.get(k) for k in ("when", "require", "exceptions")})
                       for k in ("action", "evidence", "judgement", "unresolved") if isinstance(n.get(k), str))
    head = norm(clause).strip(EDGE)
    return bool(wording) and len(head) >= 6 and head[:60] in wording


def _in_forbidden_state(v, rule: dict, clause: str) -> bool:
    """Whether a prohibition states a clause of its sentence as the state it forbids ("darf nicht als konform gelten,
    wenn ein Schaden offen ist": forbidden is the open damage). The clause must name a value of that state, or two of
    its terms; a duty never holds its condition in `require` (`condition_as_requirement`)."""
    if rule.get("modality") not in ("must_not", "should_not"):
        return False
    words, literals = condition_words(rule.get("require"), v.facts, v.entities)
    if any(_names_literal(norm(literal), clause) for literal in literals):
        return True
    clause_roots = _roots(_plain(clause))
    return sum(_shares({w}, clause_roots) for w in words) >= 2


# a fact that places its owner relative to another object ("in der Nähe der Kantinen", "leicht erreichbar von den
# Waschräumen", "near", "accessible from"): a property of the owner, no summary of the other object
RELATIVE_POSITION = re.compile(r"\b(?:naehe|nah|erreichbar|entfernt|entfernung|neben|angrenzend|benachbart|getrennt|zugaenglich|"
                               r"near|adjacent|accessible|distance|separated)\b")


def _word_of(word: str, words: set[str]) -> bool:
    """Whether `word` stands as a word of its own among `words` (in another inflection), not only as a part of a compound
    (Bildschirm in Bildschirmgröße, Anlage in Alarmanlagen)."""
    return any(w == word or (w.startswith(word) and w[len(word):] in INFLECTION) or (word.startswith(w) and word[len(w):] in INFLECTION)
               for w in words)


def _boolean_for_object(v, rule: dict, wording: Wording | None = None, language: str = "") -> None:
    """A duty whose whole requirement is one yes/no fact that names an object the rule set declares: the requirement on
    that object (its state, its values, that there is one) was replaced by a summarising fact."""
    require = rule.get("require")
    if rule.get("modality") not in DUTIES or not isinstance(require, dict):
        return
    node = require["args"][0] if require.get("op") == "==" and isinstance(require.get("args"), list) and len(require["args"]) == 2 \
        and require["args"][1] is True else require
    name = node.get("fact") if isinstance(node, dict) and set(node) <= {"fact", "src"} else None
    decl = v.facts.get(name) if isinstance(name, str) else None
    if not isinstance(decl, dict) or decl.get("type") != "boolean":
        return
    if wording is not None and language in POSSESSION and POSSESSION[language].search(wording.cited(rule, roles=("primary",), introductions=False)):
        return  # the sentence demands that there is one: the fact says what it says
    owner = name.split(".", 1)[0]
    label = f"{decl.get('label') or ''} {name.split('.', 1)[1].replace('_', ' ')}"
    words = _roots(_plain(str(decl.get("label") or ""))) | _roots(name.split(".", 1)[1].replace("_", " "))
    for entity, entity_decl in v.entities.items():
        if entity == owner or is_a(v.entities, owner, entity) or is_a(v.entities, entity, owner):
            continue
        names = _roots(_plain(str((entity_decl or {}).get("label") or ""))) | _roots(entity.replace("_", " "))
        if names and all(_word_of(n, words) for n in names) and not RELATIVE_POSITION.search(_plain(label)):
            v.add("potential_issue", "boolean_for_object",
                  f"the whole requirement is the yes/no fact {name}, which names the declared object {entity}: state what the "
                  f"text requires of the {entity} itself (its state or values, through a relation from {owner}; that there is "
                  "one: `count` over the relation >= 1), not a summarising fact.", ("require",))
            return


# a date of a time limit: the preposition says that it limits when something applies (a citation "vom 30. November 1989"
# dates a document and limits nothing)
# an attributive word between a determiner and the noun it qualifies: "einen <objektspezifischen> Nachweis",
# "a <calibrated> scale". German nouns are written with a capital, English ones are found by what the logic names.
DETERMINER = {
    "de": r"(?:ein|eine|einen|einem|einer|eines|kein|keine|keinen|keinem|keiner|der|die|das|den|dem|des|jede|jeder|jedes|jeden|jedem)",
    "en": r"(?:a|an|the|each|every|any|no)",
}
# attributive words that point, count or compare and say nothing about what kind of object is meant
NOT_QUALIFYING = frozenset("""folgende folgenden folgender jeweilige jeweiligen jeweiliger einzelne einzelnen einzelner gesamte
gesamten weitere weiteren weiterer andere anderen anderer solche solchen entsprechende entsprechenden genannte genannten
vorgenannte vorgenannten betreffende betreffenden zugehörige zugehörigen zugehoerige zugehoerigen dazugehörige dazugehörigen
erforderliche erforderlichen erforderlicher notwendige notwendigen notwendiger bestimmte bestimmten erste ersten zweite
zweiten dritte dritten letzte letzten gleiche gleichen dieselbe denselben beide beiden mehrere einzige einzigen eigene
eigenen jeweils following respective individual further other such corresponding relevant required necessary
certain first second third last same single several whole entire associated applicable said given particular
erster zweiter dritter letzter einziger gleicher eigener diesbezuegliche diesbezueglichen diesbezueglicher
betroffene betroffenen betroffener konkrete konkreten konkreter vorhandene vorhandenen vorhandener jeweiliges
affected concerned existing present solches solchem solcher zusätzliche zusätzlichen zusaetzliche berechnete berechneten
additional calculated
kleinste kleinsten kleinster größte größten größter groesste groessten höchste höchsten hoechste hoechsten niedrigste niedrigsten
maximale maximalen minimale minimalen mittlere mittleren durchschnittliche durchschnittlichen gemessene gemessenen
smallest largest greatest highest lowest maximum minimum average measured""".split())


def _qualifier(v, rule: dict, wording: Wording, language: str) -> None:
    """A word that says which kind of an object the wording means, where the logic names the object without it."""
    determiner = DETERMINER.get(language)
    if not determiner or rule.get("type") != "requirement":
        return
    body = {k: rule.get(k) for k in ("when", "require", "exceptions") if k in rule}
    named: set[str] = set()
    literals: list[str] = []
    for node, _ in walk(body):
        words, values = condition_words({k: node[k] for k in ("fact", "over", "value") if k in node}, v.facts, v.entities)
        named |= words
        literals += values + [x for x in node.get("args") or [] if isinstance(x, str)]
        for key in ("evidence", "action", "judgement", "unresolved", "text", "reason"):
            if isinstance(node.get(key), str):
                named |= _roots(_plain(node[key]))
    named |= _roots(_plain(" ".join(str(x) for x in literals)))
    # the subject is an object the wording may qualify; a qualifier that only contains its name ("regalbezogen") is not held by it
    subject = _roots(_plain(str((v.entities.get(rule.get("subject")) or {}).get("label") or ""))) \
        | _roots(_plain(str(rule.get("subject") or "").replace("_", " ")))
    nouns = named | subject
    found = rule.get("reading")
    reading: dict = found if isinstance(found, dict) else {}
    quoted = _roots(_plain(" ".join(q for kind in ("conditions", "exceptions") for q in reading.get(kind) or [] if isinstance(q, str))))
    if not named:
        return
    # the determiner also opens a sentence ("Jede zugängliche Kante"); the adjective stays lower case, the noun upper case
    pattern = re.compile(rf"(?<![\wäöüÄÖÜß])(?i:{determiner})\s+([a-zäöüß][\wäöüß-]{{5,}})\s+([A-ZÄÖÜ][\wäöüß-]{{3,}})" if language == "de"
                         else rf"(?i)(?<!\w){determiner}\s+([a-z][\w-]{{5,}})\s+([a-z][\w-]{{3,}})")
    found = []
    for _, _, unit in wording.units([source for source in sources(rule.get("src")) if source.role == "primary"]):
        for m in pattern.finditer(str(unit)):
            word, noun = _plain(m.group(1)), _plain(m.group(2))
            if word in NOT_QUALIFYING or word in STOP or not _roots(word):
                continue
            if not _shares(_roots(noun) or {noun}, nouns):
                continue  # the logic does not name this object: nothing to qualify
            if _shares({word}, named | quoted) or any(_same_word(word, w) for w in subject):
                continue  # held by the logic, by a quoted condition, or part of the subject's own name
            if language == "de" and not re.search(r"(?:e|en|er|em|es)$", word):
                continue  # no inflected attributive adjective
            found.append(f"{m.group(1)} {m.group(2)}")
    if found:
        listed = "; ".join(f"{x!r}" for x in list(dict.fromkeys(found))[:3])
        v.add("potential_issue", "qualifier_not_in_logic",
              f"the wording qualifies an object the logic names ({listed}), and the logic does not hold the qualifier: the rule "
              "accepts every such object. State it where the object is read: a yes/no fact or a class of that object (inside "
              "`all` / `any` for the items of a list), or a condition.", ("require",))


MONTHS = {"de": "januar|februar|märz|april|mai|juni|juli|august|september|oktober|november|dezember",
          "en": "january|february|march|april|may|june|july|august|september|october|november|december"}
TIME_LIMIT = {
    "de": re.compile(rf"\b(?:bis\s+(?:zum|spätestens)?|bis|ab(?:\s+dem)?|vor\s+dem|nach\s+dem|seit\s+dem|am|spätestens(?:\s+(?:am|zum|bis\s+zum))?|"
                     rf"mit\s+wirkung\s+vom|gültig\s+bis)\s+(?:\d{{1,2}}\.\s*(?:{MONTHS['de']})|\d{{1,2}}\.\s*\d{{1,2}}\.)\s*(\d{{4}})\b"),
    "en": re.compile(rf"\b(?:until|by|before|after|from|since|on|no\s+later\s+than|as\s+from|with\s+effect\s+from)\s+"
                     rf"(?:the\s+)?(?:\d{{1,2}}\s+(?:{MONTHS['en']})|(?:{MONTHS['en']})\s+\d{{1,2}},?)\s+(\d{{4}})\b"),
}


def _temporal(v, holder: dict, wording: Wording, language: str, path: tuple = (), **where) -> None:
    """A time limit of the holder's own wording whose date (its year) no condition, value, fact or open wording of its
    logic holds: the rule or scope would apply without the limit (an expired transition, a start date)."""
    pattern = TIME_LIMIT.get(language)
    text = wording.cited(holder, roles=("primary",), introductions=False) if pattern else ""
    if not text:
        return
    logic = {k: holder.get(k) for k in ("when", "unless", "for", "require", "exceptions", "means", "cases")}
    held = " ".join(
        [str(x) for n, _ in walk(logic) for k, x in n.items() if k in ("fact", "value", "date", "unresolved", "judgement", "evidence",
                                                                        "action", "before", "from", "to", "by")]
        + [str((v.facts.get(n.get("fact")) or {}).get("label") or "") for n, _ in walk(logic) if isinstance(n.get("fact"), str)]
        + [str(x) for n, _ in walk(logic) for x in (n.get("args") or []) if isinstance(x, str)])
    missing = [m.group(0) for m in pattern.finditer(text) if m.group(1) not in held]
    if missing:
        v.add("potential_issue", "temporal_condition_missing",
              f"the cited wording limits {'the scope' if 'governs' in holder else 'the rule'} in time "
              f"({'; '.join(repr(x) for x in dict.fromkeys(missing))}), but no condition of the logic holds that date: it "
              "would apply without the limit. State it as a condition (a date fact compared with the date) or as `unresolved`.",
              (*path, "when"), **where)


def _scope(v, scope: dict, index: int, wording: Wording) -> None:
    path = ("scopes", index)
    _temporal(v, scope, wording, wording.language, path, rule=None)
    text = wording.cited(scope)
    _reading(v, scope, scope.get("reading"), text, wording, ("conditions", "exclusions"), path, rule=None)
    unless = [u for u in scope.get("unless", []) or []]
    kept = [j + 1 for j, u in enumerate(unless) if isinstance(u, dict) and "unresolved" in u]
    if kept:
        v.add("potential_issue", "exclusion_unresolved",
              f"scope {scope.get('id')}: exclusion(s) {', '.join(map(str, kept[:20]))} of {len(unless)} are kept as text, so every "
              "rule the scope governs is \"applicability unknown\" for every object. A category the text names is a yes/no fact "
              "(or an enum value) of the scope's subject, a qualified one an `and` of its criteria; only the criterion that "
              "cannot be stated stays `unresolved`.", (*path, "unless"), rule=None)
    if text:
        loose = [j + 1 for j, u in enumerate(unless) if isinstance(u, dict) and "unresolved" not in u
                 and not grounded(u, text, v.facts, v.entities)]
        loose_when = [c for c in conjuncts(scope.get("when")) if not grounded(c, text, v.facts, v.entities)]
        if loose or loose_when:
            what = (f"exclusion(s) {', '.join(map(str, loose[:12]))}" if loose else "") + (" and " if loose and loose_when else "") \
                + (f"{len(loose_when)} condition(s) of `when`" if loose_when else "")
            v.add("potential_issue", "condition_not_grounded",
                  f"scope {scope.get('id')}: {what} name nothing the cited wording names: a restriction of applicability the "
                  "text does not state? Each exclusion states one item of the wording and cites it.", (*path, "unless" if loose else "when"), rule=None)
    reading = scope.get("reading")
    if isinstance(reading, dict):
        stated = [q for q in reading.get("exclusions") or [] if isinstance(q, str)]
        # a provision the wording lets apply ("gelten nur § 5 und …") is quoted like an exclusion and held by `except`
        held = len(unless) + len(scope.get("except") or [])
        if len(stated) > held or len(stated) < len(unless):
            v.add("potential_issue", "condition_not_in_logic" if len(stated) > held else "condition_not_grounded",
                  f"scope {scope.get('id')}: the reading quotes {len(stated)} exclusion(s), `unless` holds {len(unless)}: one "
                  "entry of `unless` per exclusion the wording states, and no other.", (*path, "unless"), rule=None)
