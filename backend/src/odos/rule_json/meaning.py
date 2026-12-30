"""Checks that a rule does not state the opposite of its wording, nothing at all, or more than its wording releases.

Each compares the logic of one rule with its own words by general properties of requirements: what "only" permits, how
often a sentence negates, on which side of a limit its value lies, what an exception is about. None knows a document, a
term or a domain. They report and never change a rule: a finding is a question for the reviewer (`potential_issue`),
except where the logic alone shows that the rule can never be violated (`invalid_logic`).

* `restriction_inverted`: "may only X" with X as the forbidden state (or its negation as the required one), or a
  prohibition whose fact names what alone stays permitted ("possible only with Y");
* `negation_counted_twice`: the fact holds every negation of the sentence, and the rule negates it once more;
* `cannot_be_violated`: the rule's condition already implies its requirement;
* `condition_always_met`: the condition is that another rule applies, and that rule applies to every object (it has no
  condition, exception, scope or derogation);
* `cannot_be_met`: every object the rule applies to fails it, because its condition contradicts what it demands or because
  an exception releases exactly the objects that meet it;
* `limit_boundary`: the wording and the logic put the limit itself on different sides ("exceeds 70" and `>= 70`);
* `exception_wider_than_part`: an exception about one of several required parts releases all of them;
* `exception_condition_missing`: an exception for every case, whose wording names a condition;
* `exception_without_effect`: an exception that requires exactly what the rule requires anyway;
* `alternative_voids_limit`: an alternative for every case that permits more than the requirement's own limit;
* `addition_as_alternative`: something named in addition ("on request also …") written as a way to comply instead;
* `special_case_not_excepted`: another rule of the same provision sets a weaker limit of the same thing for one case;
* `waiver_not_excepted`: another rule of the same provision permits doing without what this rule requires;
* `either_or_not_in_logic`: the wording leaves a choice ("either … or"), the logic none;
* `criterion_not_stated`: a definition of a kind of thing whose text names a value and that has no criterion, or only open
  wording. How a quantity is measured is no criterion;
* `rest_not_stated`: a classification whose wording gives all other objects to one class, and whose logic does not;
* `several_as_one`: the wording speaks of several objects, and one is enough for the logic;
* `examples_as_duty`: the items of a list introduced as examples are each demanded.

The word patterns are per language (German and English); other languages are checked only by the logic."""

from __future__ import annotations

import re

from odos.rule_json.completeness import implies
from odos.rule_json.fidelity import (
    ABSENT, NEG, NOT_NAMING, SHORT_STOP, STOP, UN_WORD, _roots, _shares, conjuncts, in_language, negates, norm,
)
from odos.rule_json.list_coverage import LIST_TYPES
from odos.rule_json.model import OPPOSITE, TURNED, as_dict, as_list, governing_scopes, primary_elements, related, sources, walk
from odos.rule_json.review import read_facts
from odos.rule_json.semantics import (
    CONDITIONAL, LIMIT, NEGATIVE_NAME, PERMITTED_SIDE, PROHIBITIONS, RANGE, RESTRICTED, beside, states, with_literal,
)
from odos.rule_json.source_text import quantities
from odos.rule_json.statement_coverage import MODAL_VERB

# words that forbid or negate without a "not": one more negation of the wording
FORBIDDING = re.compile(r"\b(?:unzulässig\w*|untersagt|verboten\w*|ausgeschlossen|prohibited|forbidden|banned)\b", re.I)
# words that name what is not meant ("anderes Personal", "other than"), or the other side of it ("nur nach …": "vor …")
OTHERWISE = re.compile(r"\b(?:ander(?:e[nmrs]?|s|weitig\w*)|sonstig\w*|außer(?:halb)?|(?:ent)?gegen|vor|oberhalb|jenseits|"
                       rf"other(?:wise)?|except|outside|against|before|beyond|above|non-?\w+|{UN_WORD})\b", re.I)
# the side of a limit its value itself lies on, by the words directly before or after it. Negating the sentence does
# not change it: "more than 5", "not more than 5" and "at most 5" all separate 5 and less from what is above 5
BOUNDARY = {
    "de": {"below": (r"(?:mehr|größer|höher|länger|breiter|tiefer|schwerer|älter)\s+als|über|höchstens|maximal|bis\s+zu|bis|(?:kleiner|weniger)\s+oder\s+gleich",
                     r"(?:\([^()]{1,12}\)\s*)?(?:nicht\s+)?(?:überschr(?:eiten|eitet|itten)|übersteig(?:en|t))"),
           "above": (r"mindestens|wenigstens|(?:weniger|kleiner|niedriger|kürzer|schmaler|jünger)\s+als|unter|ab|(?:größer|mehr)\s+oder\s+gleich",
                     r"(?:\([^()]{1,12}\)\s*)?(?:nicht\s+)?(?:unterschr(?:eiten|eitet|itten)|erreich(?:en|t))|(?:und|oder)\s+(?:mehr|darüber)")},
    "en": {"below": (r"(?:more|greater|higher|longer|wider|deeper|older)\s+than|over|above|exceed(?:s|ing|ed)?|at\s+most|up\s+to|a\s+maximum\s+of|less\s+than\s+or\s+equal\s+to",
                     r"or\s+(?:less|fewer|below)"),
           "above": (r"at\s+least|(?:less|fewer|lower|shorter|narrower|younger)\s+than|under|below|a\s+minimum\s+of|greater\s+than\s+or\s+equal\s+to",
                     r"or\s+(?:more|above|over)")},
}
SIDE_OF_VALUE = {">": "below", "<=": "below", ">=": "above", "<": "above"}
ADDITION = re.compile(r"\b(?:zusätzlich|darüber\s+hinaus|außerdem|ferner|additionally|in\s+addition|moreover|furthermore)\b|"
                      r"\bauf\s+(?:\w+\s+){0,2}?(?:anforderung|verlangen|wunsch|ersuchen|antrag)\b[^.;]{0,60}?\b(?:auch|ebenfalls)\b|"
                      r"\b(?:up)?on\s+(?:\w+\s+){0,2}?request\b[^.;]{0,60}?\balso\b|\balso\b[^.;]{0,60}?\b(?:up)?on\s+request\b", re.I)
# what a sentence allows to be missing: "ohne X zulässig", "X ist nicht erforderlich", "may be omitted"
_X = r"(?P<x>[^.;:]{3,140}?)"
WAIVER = {
    "de": re.compile(rf"\bohne\s+{_X}\s+(?:(?:sind|ist|dürfen|darf|können|kann)\b|zulässig|gestattet|erlaubt)|"
                     r"\b(?:(?:kann|darf)\s+)?auf\s+(?P<y>[^.;:,]{3,140}?)\s+(?:(?:kann|darf)\s+)?verzichtet\s+werden|"
                     # what is waived stands before the verb, or after it when a condition opens the sentence
                     r"(?:^|[,;:.]\s+)(?P<z>[^.;:,]{3,140}?)\s+(?:(?:ist|sind)\s+"
                     r"(?P<after>(?:(?!\b(?:ist|sind|muss|müssen|darf|dürfen|wenn|falls|sofern|soweit)\b)[^.;:]){0,140}?)\s*\bnicht\s+(?:erforderlich|notwendig)|"
                     r"(?:kann|können|darf|dürfen)\s+(?:entfallen|unterbleiben|wegfallen))|"
                     r",\s+(?:(?:ist|sind)\s+(?P<v>[^.;:,]{3,140}?)\s+nicht\s+(?:erforderlich|notwendig)|(?:kann|können|darf|dürfen)\s+(?P<w>[^.;:,]{3,140}?)\s+(?:entfallen|unterbleiben|wegfallen))", re.I),
    "en": re.compile(r"\b(?:permitted|allowed|may\s+be\s+\w+)\s+without\s+(?P<x>[^.;:,]{3,140})|\bneed\s+not\s+(?!be\b)(?P<y>[^.;:,]{3,140})|"
                     r"(?:^|[,;:.]\s+)(?P<z>[^.;:,]{3,140}?)\s+(?:(?:is|are)\s+not\s+(?:required|necessary|needed)|need\s+not\s+be\s+\w+|may\s+be\s+(?:omitted|waived|dispensed\s+with))", re.I),
}
# the same with a list or a relative clause between what is waived and the verb: "Matten im Lager, im Keller und im Hof sind
# nicht erforderlich"
WAIVED_LIST = {
    "de": re.compile(r"^(?P<z>[^.;:]{3,240}?)\s+(?:(?:ist|sind)\s+nicht\s+(?:erforderlich|notwendig)|(?:kann|können|darf|dürfen)\s+(?:entfallen|unterbleiben|wegfallen))", re.I),
    "en": re.compile(r"^(?P<z>[^.;:]{3,240}?)\s+(?:(?:is|are)\s+not\s+(?:required|necessary|needed)|may\s+be\s+(?:omitted|waived|dispensed\s+with))\b", re.I),
}
# what a sentence permits in the place of something else: "statt Matten sind Netze zulässig", "instead of mats, nets may be used"
REPLACED = {
    "de": re.compile(r"(?:^|[.;:]\s+)(?:statt|anstatt|anstelle)\s+(?:von\s+)?(?P<x>[^.;:,]{3,80}?)\s+"
                     r"(?:(?:ist|sind)\b[^.;:]{0,160}?\b(?:zulässig|gestattet|erlaubt)\b|(?:darf|dürfen|kann|können)\b)", re.I),
    "en": re.compile(r"(?:^|[.;:]\s+)instead\s+of\s+(?P<x>[^.;:,]{3,80}?),?\s+(?:[^.;:,]{0,160}?\b(?:is|are)\s+(?:permitted|allowed)\b|"
                     r"[^.;:,]{0,120}?\b(?:may|can)\b)", re.I),
}
# a sentence that begins with a circumstance names its subject after the verb
ADVERBIAL = re.compile(r"(?:in|im|bei|beim|für|unter|nach|ab|bis|auf|an|am|mit|ohne|abweichend|dort|hier|dann|dabei|hierbei|insoweit|aus|außer|außerhalb|"
                       r"durch|gegen|gegenüber|gemäß|hinter|innerhalb|neben|oberhalb|seit|statt|anstelle|trotz|über|um|unterhalb|unbeschadet|von|vom|vor|"
                       r"während|wegen|zu|zum|zur|zwischen|wenn|falls|sofern|soweit|at|on|for|under|with|during|if|when|where|who|which|that|after|before|"
                       r"besides|between|by|despite|from|inside|instead|next|outside|to|within)\b", re.I)
ORDINAL = re.compile(r"\b(?:erste|zweite|dritte|vierte)[nrsm]?\b|\b(?:first|second|third|fourth)\b", re.I)
PLACE = {"erst": 1, "zwei": 2, "drit": 3, "vier": 4, "firs": 1, "seco": 2, "thir": 3, "four": 4}  # by the first four letters
EITHER = re.compile(r"\bentweder\b.{2,}?\boder\b|\beither\b(?!\s+(?:of|side|end|hand|direction|way|case)\b).{2,}?\bor\b", re.I | re.S)
OR = re.compile(r"\b(?:oder|bzw|or)\b", re.I)
CHOICES = frozenset({"or", "any", "none", "in", "not_in", "count", "min", "max"})
# at the end of the text that introduces a list; "Kisten (z. B. aus Karton) müssen:" gives an example of something else
EXAMPLES = re.compile(r"(?:\bz\.\s?B\.|\bzum\s+Beispiel|\bbeispielsweise|\bfor\s+(?:example|instance)|\be\.\s?g\.|\bsuch\s+as)"
                      r"(?:(?!\b(?:muss|müssen|soll\w*|darf|dürfen|ist|sind|shall|must|should|may|is|are)\b)[^.;:,)]){0,25}:?\s*$", re.I)
SEVERAL = re.compile(r"\b(?:mehrere[nrs]?|several|more\s+than\s+one)\b", re.I)
ONE_OR_SEVERAL = re.compile(r"\b(?:ein(?:e[nmrs]?)?|one|a|an)\b[^.;:]{0,60}?\b(?:oder|bzw\.|und/oder|or|and/or)\s+(?:auch\s+)?(?:mehrere[nrs]?|several|more)\b", re.I)
# the class of everything the classes before it do not name ("Klasse C: alle übrigen Räder", "any other room")
REST = {"de": re.compile(r"^\W*(?:alle[ns]?\s+)?(?:sonstige|übrige|andere)[nrs]?\b(?!\s+als\b)", re.I),
        "en": re.compile(r"^\W*(?:(?:all|any|every)\s+(?:the\s+)?|the\s+)?(?:others?|remaining)\b(?!\s+than\b)", re.I)}
PROVISIONS = re.compile(r"(?:vorschrift|bestimmung|anforderung|regelung)(?:en)?\b|\b(?:requirement|provision|rule|regulation|law)s?\b", re.I)  # no objects a class could take
INSTEAD = re.compile(r"\b(?:statt(?:dessen)?|anstatt|anstelle|ersatzweise|alternativ|instead|in\s+lieu|alternatively|in\s+place)\b", re.I)
# an exception from everything the sentence before it demands
WHOLE = re.compile(r"^\W*(?:dies|das|satz\s+\d+)\s+gilt\s+nicht\b|^\W*this\s+(?:does|shall)\s+not\s+apply\b", re.I)


def check(v) -> None:
    """The checks that need only the rule set (`v`: the validator)."""
    language = ((v.rs.get("document") or {}).get("language") or "").split("-")[0].lower()
    for rule in v.rules:
        if rule.get("type") == "definition" and ("means" not in rule or "unresolved" in as_dict(rule["means"])) \
                and as_dict(v.facts.get(str(rule.get("defines")))).get("type") != "quantity" \
                and (values := quantities(str(rule.get("text") or ""), language)):
            v.add("potential_issue", "criterion_not_stated",
                  f"the definition names a value ({values[0].text!r}) and states no criterion: what it defines cannot be told apart by it. State "
                  "the criterion with its value in `means`.", ("means",), rule=rule.get("id"))
        _open_wording(v, rule, language)
        _several(v, rule)
        if rule.get("type") != "requirement" or "require" not in rule:
            continue
        v._rule = rule
        _polarity(v, rule, language)
        _always_met(v, rule)
        _alternatives(v, rule)
        _effect(v, rule)
        exceptions = rule.get("exceptions") or []
        quoted = as_list(as_dict(rule.get("reading")).get("exceptions"))
        for i, e in enumerate(exceptions):
            if isinstance(e, dict):
                own = e.get("text") or (quoted[i] if len(quoted) == len(exceptions) else "")
                _exception(v, rule, e, own, ("exceptions", i), language)
    v._rule = None


# ── what a rule names ─────────────────────────────────────────────────────────────────────────────────────────────────
def _wordings(v, node) -> tuple[str, ...]:
    """What a leaf of an expression states: the label of a fact, or of the collection it counts, and its name, or its own text."""
    if not isinstance(node, dict):
        return ("",)
    name = node.get("fact", node.get("over"))
    if isinstance(name, str):
        prop = name.split(".", 1)[-1]
        declared = v.facts.get(name) or next((d for n, d in v.facts.items() if n.endswith("." + prop.rsplit(".", 1)[-1])), None) or {}
        return str(declared.get("label") or ""), prop.replace("_", " ").replace(".", " ")
    return (" ".join(str(node[k]) for k in ("judgement", "unresolved", "evidence", "action") if isinstance(node.get(k), str)),)


def _said(v, node) -> str:
    return " ".join(_wordings(v, node))


def _quoted(v, leaf: dict) -> str:
    """The same in a message: of a fact the label, without the name beside it."""
    return repr(str((v.facts.get(str(leaf.get("fact"))) or {}).get("label") or _said(v, leaf)).strip()[:80])


def _words_of(v, node) -> set[str]:
    return _roots(" ".join(_said(v, n) for n, _ in walk(node)))


def _statement(rule: dict) -> str:
    """The rule's sentence without the conditions and exceptions it quotes: what the requirement itself says."""
    text = norm(rule.get("text"))
    reading = as_dict(rule.get("reading"))
    for kind in ("conditions", "exceptions", "exclusions"):
        for quote in reading.get(kind) or []:
            for piece in re.split(r"\s*(?:…|\.\.\.)\s*", norm(quote)):
                if len(piece) > 8:
                    text = text.replace(piece, " ")
    return text


def _negations(text: str, language: str) -> int:
    """How often a text negates: "not", "no", "forbidden", "without" and the like."""
    return sum(len(pattern.findall(text)) for pattern in (in_language(NEG, language), FORBIDDING, in_language(ABSENT, language)))


# ── polarity ──────────────────────────────────────────────────────────────────────────────────────────────────────────
def _polarity(v, rule: dict, language: str) -> None:
    require, prohibition = rule["require"], rule.get("modality") in PROHIBITIONS
    leaf, negated = require, False
    while isinstance(leaf, dict) and leaf.get("op") in ("not", "all", "any", "none", "and", "or") and len(as_list(leaf.get("args"))) == 1:
        leaf, negated = leaf["args"][0], negated != (leaf["op"] in ("not", "none"))
    # wording kept as `unresolved` is the sentence itself, with its negation: a person reads it, no engine does
    if not isinstance(leaf, dict) or "op" in leaf or "unresolved" in leaf or not prohibition and rule.get("modality") not in ("must", "should"):
        return
    said, statement, sentence, negating = norm(_said(v, leaf)), _statement(rule), norm(rule.get("text")), in_language(NEG, language)
    negations = len(negating.findall(sentence)) + len(FORBIDDING.findall(sentence))
    only = RESTRICTED.search(statement)
    if only and said and not negations and prohibition != negated and not any(negates(n) for n, _ in walk(rule.get("when"))) and not rule.get("exceptions") \
            and not in_language(NEGATIVE_NAME, language).search(said) and all(word in sentence for word in OTHERWISE.findall(said)) \
            and (RESTRICTED.search(said) or _shares(_first_words(statement[only.end():]), _roots(said))):
        v.add("potential_issue", "restriction_inverted",
              f"the wording permits only what this rule {'forbids' if prohibition else 'rules out'} ({_quoted(v, leaf)}): for "
              "\"may only X\", X is what must hold (`must` X), or its negation is the forbidden state (`must_not` of `not` X).", ("require",))
    elif prohibition != negated and RESTRICTED.search(said) and not RESTRICTED.search(sentence):
        # "must not be possible without Y" with the fact "possible only with Y": what remains permitted, not what is forbidden
        v.add("potential_issue", "restriction_inverted",
              f"the fact names what alone stays permitted ({_quoted(v, leaf)}), and this rule {'forbids' if prohibition else 'rules out'} "
              "exactly that: demand the restricted state (`must`), or forbid the state the wording forbids, without \"only\".", ("require",))
    elif prohibition != negated and not only and negating.search(said) \
            and max(_negations(norm(w), language) for w in _wordings(v, leaf)) >= _negations(statement, language) \
            and (prohibition or negating.search(norm(as_dict(rule.get("reading")).get("modal")))):
        # the fact holds every negation of the sentence ("remains not without its fixings"): it is what the text demands
        again = rule["modality"] if prohibition else "not"
        v.add("potential_issue", "negation_counted_twice",
              f"the fact already holds the negation of the wording ({_quoted(v, leaf)}), and the rule negates it once more (`{again}`): it "
              "then requires what the wording forbids. State the forbidden state without the negation.", ("require",))


def _open_wording(v, rule: dict, language: str) -> None:
    """Wording kept as `unresolved` is the condition or requirement as the text states it, its negation included."""
    for node, path in walk({k: rule[k] for k in ("when", "require", "exceptions", "means") if k in rule}):
        kept = [a["unresolved"] for a in as_list(node.get("args")) if isinstance(a, dict) and isinstance(a.get("unresolved"), str)] \
            if node.get("op") == "not" else []
        if kept and in_language(NEG, language).search(kept[0]):
            v.add("potential_issue", "negation_counted_twice",
                  f"the kept wording negates by itself ({kept[0][:80]!r}), and the logic negates it once more, which states the opposite: "
                  "keep the wording without `not`.", path, rule=rule.get("id"))


def _several(v, rule: dict) -> None:
    """"Several" is two at least: a count of one does not state it, unless another part of the logic counts two of them
    ("where a hall has several exits, at least one is lit")."""
    text = str(rule.get("text") or "")
    several = SEVERAL.search(text)
    if not several or ONE_OR_SEVERAL.search(text):
        return
    phrase = re.split(r"[;:.,]", text[several.end():], maxsplit=1)[0]
    noun = re.search(r"\b[A-ZÄÖÜ][\wäöüß-]+", phrase)  # German writes what is counted with a capital letter
    named = _roots(noun.group(0) if noun else " ".join(phrase.split()[:3]))
    counts: list[tuple[str, float, tuple]] = []  # (what is counted, how many are enough, path)
    for node, path in walk({k: rule[k] for k in ("when", "require", "means") if k in rule}):
        args, more = as_list(node.get("args")), {">=": 0, ">": 1}.get(str(node.get("op")))
        if more is not None and len(args) == 2 and isinstance(args[0], dict) and args[0].get("op") == "count" and isinstance(args[1], (int, float)):
            counts.append((str(args[0].get("over")), args[1] + more, path))
    for over, enough, path in counts:
        if enough == 1 and not any(other == over and n > 1 for other, n, _ in counts) and _shares(named, _roots(_said(v, {"fact": over}))):
            v.add("potential_issue", "several_as_one",
                  f"the wording speaks of several ({several.group(0)!r}), and one is enough for the logic: count at least two.",
                  path, rule=rule.get("id"))


def _first_words(text: str) -> set[str]:
    """The first content word after a restricting word, up to the end of the clause: what is permitted."""
    clause = re.split(r"[;:.]|,\s", text, maxsplit=1)[0]
    return set(next(([w] for w in re.findall(r"[\wäöüß-]+", clause) if _roots(w)), []))


# ── a choice the wording offers ───────────────────────────────────────────────────────────────────────────────────────
def _alternatives(v, rule: dict) -> None:
    """"Either A or B" of the requirement itself (not of its conditions), and logic in which nothing is a choice."""
    choice = EITHER.search(_statement(rule))
    body = {k: rule.get(k) for k in ("when", "require", "exceptions")}
    if not choice or any(n.get("op") in CHOICES or "cases" in n or "lookup" in n or n.get("effect") in ("alternative", "replace") for n, _ in walk(body)) \
            or OR.search(" ".join(_said(v, n) for n, _ in walk(body))):
        return
    v.add("potential_issue", "either_or_not_in_logic",
          f"the wording leaves a choice ({choice.group(0)[:70]!r}), and the logic states none: join the alternatives with `or`, each "
          "with everything the wording says about it, and keep outside of it what holds for both.", ("require",))


# ── whether the rule can decide anything ──────────────────────────────────────────────────────────────────────────────
def _always_met(v, rule: dict) -> None:
    """"X is applicable" as a condition, where X has neither a condition nor an exception, no scope of its own and no derogation."""
    for c in conjuncts(rule.get("when")):
        other = v.by_id.get(c.get("rule")) if isinstance(c, dict) and c.get("is") == "applicable" and "for" not in c else None
        if other and other.get("type") == "requirement" and other.get("when") in (None, True) and not other.get("exceptions") \
                and not v.targets.incoming(str(other.get("id"))) \
                and all(s in governing_scopes(v.rs, rule, v.parent_of) for s in governing_scopes(v.rs, other, v.parent_of)):
            v.add("potential_issue", "condition_always_met",
                  f"the condition is that {other.get('id')} applies, and {other.get('id')} applies to every object: the condition says nothing. "
                  "State what the wording makes the condition, or none.", ("when",))


def _effect(v, rule: dict) -> None:
    exceptions = [e for e in rule.get("exceptions") or [] if isinstance(e, dict)]
    if rule.get("modality") == "may" or isinstance(rule["require"], bool) or any(e.get("effect") == "replace" for e in exceptions):
        return
    prohibition = rule.get("modality") in PROHIBITIONS
    met = {"op": "not", "args": [rule["require"]]} if prohibition else rule["require"]
    for i, e in enumerate(exceptions):
        if e.get("effect") == "not_applicable" and e.get("when") not in (None, True) and not e.get("exceptions") \
                and implies(e["when"], met) and implies(met, e["when"]):
            v.add("potential_issue", "cannot_be_met",
                  "the exception releases exactly the objects that meet the requirement, so every object the rule applies to fails it: "
                  "the requirement repeats the exception's condition. State in `require` what the wording demands.", ("require",))
            return
    if "when" not in rule:
        return
    if implies(rule["when"], rule["require"], negated=prohibition):
        v.add("invalid_logic", "cannot_be_violated",
              "the rule's own condition already implies what it requires, so no object can violate it: the requirement repeats its "
              "condition. State in `require` what the wording demands beyond the case it names in `when`.", ("require",))
    elif not prohibition and not exceptions and implies(rule["when"], rule["require"], negated=True):
        v.add("potential_issue", "cannot_be_met",
              "every object the rule applies to fails it: what it requires contradicts its own condition. A state before and after "
              "(a provisional class and the final one) are two facts; otherwise the condition or the requirement is written the "
              "wrong way round.", ("require",))


# ── exceptions ────────────────────────────────────────────────────────────────────────────────────────────────────────
def _exception(v, rule: dict, e: dict, words: str, path: tuple, language: str) -> None:
    """`words`: what the exception quotes, in its own `text` or at its place in the rule's reading."""
    always, text = e.get("when") in (None, True), norm(words)
    conditional = CONDITIONAL[language].search(text) if language in CONDITIONAL else None
    marker = conditional if always else None
    named = _roots(re.split(r"[;.]", text[marker.end():], maxsplit=1)[0]) if marker else set()
    # "is also permitted if Y holds": an alternative may state Y as what it requires, or the whole rule is about Y
    if marker and named and not _shares(named, _words_of(v, [e.get("require"), rule.get("when")])):
        v.add("potential_issue", "exception_condition_missing",
              f"the exception applies in every case, but its wording names a condition ({text[marker.start():marker.start() + 70]!r}): state it as "
              "`when`, or as `unresolved` when it cannot be expressed.", (*path, "when"))
    if e.get("effect") == "replace" and not marker and e.get("require") == rule["require"]:
        v.add("potential_issue", "exception_without_effect",
              "the exception requires exactly what the rule requires in every other case, so it changes nothing: state in its `require` "
              "what the wording demands in this case, with a fact of its own.", (*path, "require"))
    if e.get("effect") == "alternative":
        if always and _permits_more(_required(rule["require"], rule.get("modality")), _required(e.get("require"), None)):
            v.add("potential_issue", "alternative_voids_limit",
                  "the alternative is open to every object and permits more than the requirement's own limit, so that limit never "
                  "decides anything: state in its `when` the case for which the wording allows it.", (*path, "when"))
        # "a ramp suffices if there is also a handrail" names the addition inside the condition of the alternative
        if ADDITION.search(text[:conditional.start()] if conditional else text) and not INSTEAD.search(text):
            v.add("potential_issue", "addition_as_alternative",
                  "the wording names this in addition to the requirement, and the rule accepts it instead: an addition is a rule of "
                  "its own (with its trigger as `when`), not an `alternative`.", path)


def _parts(require) -> list:
    """What a requirement demands side by side: its conjuncts, or those of what each (`all`) or one (`any`) of several
    items must meet ("one lift that takes a wheelchair and stops on every level")."""
    parts = conjuncts(require)
    if len(parts) == 1 and isinstance(parts[0], dict) and parts[0].get("op") in ("all", "any") and len(as_list(parts[0].get("args"))) == 1:
        return conjuncts(parts[0]["args"][0])
    return parts


def exceptions_of_parts(v, rule: dict, nodes: dict, language: str) -> None:
    """Called with the elements of the Legal JSON. An exception of a requirement with several parts whose words, or whose
    list item, belong to one of them. A waiver ("stops in the cellar are not required if …") is about what it waives."""
    parts = _parts(rule.get("require"))
    if len(parts) < 2 or rule.get("modality") not in ("must", "should"):
        return
    subject = _subject_words(v, rule)
    excepted = {s.element for e in rule.get("exceptions") or [] for s in sources(e.get("src"))}
    items = {s.element for s in sources(rule.get("src")) if (nodes.get(s.element) or {}).get("type") in LIST_TYPES} - excepted
    for i, e in enumerate(rule.get("exceptions") or []):
        if e.get("effect") != "not_applicable" or e.get("when") in (None, True):
            continue
        named = (_waived_words(norm(e.get("text")), language) or _words_of(v, e["when"])) - subject if not WHOLE.search(norm(e.get("text"))) else set()
        about = [n for n, part in enumerate(parts) if _shares(named, _words_of(v, part) - subject)]
        lists = {s.element.rsplit("/", 1)[0] for s in sources(e.get("src")) if (nodes.get(s.element) or {}).get("type") in LIST_TYPES}
        if len(about) == 1 or sum(item.rsplit("/", 1)[0] in lists for item in items) > 1:
            what = f"part {about[0] + 1}" if len(about) == 1 else "the list item it cites"
            v.add("potential_issue", "exception_wider_than_part",
                  f"the exception releases all {len(parts)} parts of the requirement, and its wording is about {what} only: write the "
                  "case into that part (`or`: the case applies, or the part holds), or let the exception `replace` the requirement by the "
                  "parts that stay required, or give the part a rule of its own.",
                  ("exceptions", i))


def examples(v, rule: dict, introducing: dict[str, dict]) -> None:
    """Called with the element that introduces the list of each list item of the document. The items of a list introduced
    as examples are not demanded one by one."""
    if rule.get("modality") not in ("must", "should") or len(conjuncts(rule.get("require"))) < 2:
        return
    cited = [introducing[e] for e in primary_elements(rule) if e in introducing]
    for introduction in cited:
        items = sum(other is introduction for other in cited)
        if items >= 2 and (marker := EXAMPLES.search(str(introduction.get("text") or ""))):
            v.add("potential_issue", "examples_as_duty",
                  f"the wording gives the {items} items of this list as examples ({marker.group(0).strip()!r}), and the rule "
                  "demands each of them: only what the sentence before them demands is required.", ("require",))
            return


def rest_of_cases(v, rule: dict, texts: list[str], language: str) -> None:
    """Called with the cited wording. A definition by cases decides an object that no case covers only with `else`."""
    means = rule.get("means")
    if language not in REST or not isinstance(means, dict) or not isinstance(means.get("cases"), list) or "else" in means \
            or any(isinstance(case, dict) and case.get("when") is True for case in means["cases"]):  # another way to write `else`
        return
    rest = next((piece.strip() for text in texts for piece in re.split(r"[;:]|\.\s", text)
                 if REST[language].search(piece) and not re.search(r"\d", piece) and not PROVISIONS.search(piece)), None)
    if rest:
        v.add("potential_issue", "rest_not_stated",
              f"the wording gives everything the other classes do not name to one class ({rest[:80]!r}), and the logic leaves an object that "
              "no case covers undecided: that class is the `else` of the cases, without a condition of its own.", ("means",))


def _required(expr, modality: str | None):
    """The comparison that must hold: `not (a > b)` and the forbidden `a > b` both require `a <= b`."""
    negated = modality in PROHIBITIONS
    while isinstance(expr, dict) and expr.get("op") == "not" and len(as_list(expr.get("args"))) == 1:
        expr, negated = expr["args"][0], not negated
    return {**expr, "op": OPPOSITE[expr["op"]]} if negated and isinstance(expr, dict) and expr.get("op") in OPPOSITE else None if negated else expr


def _limit(expr) -> tuple | None:
    """(compared fact, whether the limit is a maximum, the limit) of a comparison of a fact with a limit."""
    if not isinstance(expr, dict) or expr.get("op") not in PERMITTED_SIDE or len(as_list(expr.get("args"))) != 2:
        return None
    (left, right), op = expr["args"], expr["op"]
    if not (isinstance(left, dict) and "fact" in left):
        left, right, op = right, left, TURNED[op]
    return (left["fact"], op in ("<", "<="), right) if isinstance(left, dict) and "fact" in left else None


def _factor(expr) -> tuple[object, float] | None:
    """A limit as (base, factor): a number with its unit, a fact, or a fact times a number."""
    if isinstance(expr, (int, float)) and not isinstance(expr, bool):
        return None, float(expr)
    if not isinstance(expr, dict):
        return None
    if isinstance(expr.get("value"), (int, float)):
        return expr.get("unit"), float(expr["value"])
    if "fact" in expr:
        return expr["fact"], 1.0
    if expr.get("op") == "*" and len(expr.get("args") or []) == 2:
        factors = [_factor(a) for a in expr["args"]]
        facts = [a["fact"] for a in expr["args"] if isinstance(a, dict) and "fact" in a]
        numbers = [f[1] for a, f in zip(expr["args"], factors) if f and not (isinstance(a, dict) and "fact" in a)]
        if len(facts) == 1 and len(numbers) == 1:
            return facts[0], numbers[0]
    return None


def _permits_more(main, alternative) -> bool:
    a, b = _limit(main), _limit(alternative)
    if not a or not b or a[:2] != b[:2]:
        return False
    x, y = _factor(a[2]), _factor(b[2])
    return bool(x and y and x[0] == y[0] and (y[1] > x[1] if a[1] else y[1] < x[1]))


# ── rules of one provision ────────────────────────────────────────────────────────────────────────────────────────────
def neighbours(v, parent: dict, source, language: str) -> None:
    """Called with the parents of the Legal JSON elements. A provision states a duty and, in another sentence, a case in
    which less suffices. Written as two rules, the duty alone still fails every object of that case."""
    duties = [r for r in v.rules if r.get("type") == "requirement" and r.get("modality") in ("must", "should") and "require" in r]
    places = {id(r): {p for e in primary_elements(r) for p in (e, parent.get(e)) if p} for r in v.rules}
    limits = {id(r): _stated_limits(norm(r.get("text")), _subject_words(v, r), source, language) for r in duties}
    # an object and the objects of one of its relations ("die Halle muss Matten haben", "Matten im Lager sind nicht erforderlich")
    parts = {frozenset((name.split(".", 1)[0], d["items"])) for name, d in v.facts.items() if isinstance(d, dict) and isinstance(d.get("items"), str)}
    for other in v.rules:
        waived, replaced = _waived(other, language), _replaced(other, language)
        special = other in duties and other.get("when") not in (None, True) and limits[id(other)]
        if not waived and not replaced and not special:
            continue
        for rule in duties:
            if rule is other or not places[id(rule)] & places[id(other)] or _excepts(rule, other):
                continue
            subject = _subject_words(v, rule) | _subject_words(v, other)
            left_out, demanded = ({w for w in words if not _shares({w}, subject)} for words in (waived or replaced, _words_of(v, rule["require"])))
            # (what may take the place of a thing is another kind of object: the permission is about that one)
            if not replaced and not (related(v.entities, rule.get("subject"), other.get("subject"))
                                     or frozenset((rule.get("subject"), other.get("subject"))) in parts):
                continue
            if _shares(left_out, demanded) and (replaced or _waives_of(rule, waived)):
                v.add("potential_issue", "waiver_not_excepted",
                      f"{other.get('id')} of the same provision allows doing without what this rule requires, but this rule still fails "
                      f"every such object. {_exception_for(v, rule, other, waived, replaced, subject)}, citing that sentence.",
                      ("exceptions",), rule=rule.get("id"))
            elif special and any(related(v.entities, name.split(".", 1)[0], other.get("subject")) for name in read_facts(rule["require"], v.rs)) \
                    and (weaker := _weaker(limits[id(rule)], limits[id(other)], _same_property(rule, other))) \
                    and (rule.get("when") in (None, True) or implies(other["when"], rule["when"])) and not implies(rule.get("when", True), other["when"]):
                v.add("potential_issue", "special_case_not_excepted",
                      f"{other.get('id')} of the same provision sets a weaker limit ({weaker[1]}) for a case that this rule covers as well "
                      f"with {weaker[0]}: an object of that case that meets {other.get('id')} fails this rule. If the text means the "
                      f"special case instead of the general one, exclude it here (`when`: the condition of {other.get('id')}, effect "
                      "`not_applicable`).", ("exceptions",), rule=rule.get("id"))


def _same_name(a: set[str], b: set[str]) -> bool:
    """Whether the words of two names mean one property: those of the one are all in the other, also as the end of a
    compound ("höhe" and "lichte raumhöhe", not "lichte höhe" and "lichte breite")."""
    return bool(a and b) and any(all(any(w.endswith(o) or o.endswith(w) for o in y) for w in x) for x, y in ((a, b), (b, a)))


def _same_property(rule: dict, other: dict) -> bool:
    """Whether two requirements compare the same property of their object with a value, by the names of their facts."""
    compared = [[set(a["fact"].rsplit(".", 1)[-1].split("_")) for n, _ in walk(r.get("require")) if n.get("op") in PERMITTED_SIDE
                 for a in as_list(n.get("args")) if isinstance(a, dict) and isinstance(a.get("fact"), str)] for r in (rule, other)]
    return any(_same_name(a, b) for a in compared[0] for b in compared[1])


def _subject_words(v, rule: dict) -> set[str]:
    subject = str(rule.get("subject") or "")
    return _roots(f"{(v.entities.get(subject) or {}).get('label') or ''} {subject.replace('_', ' ')}")


def _demanded_count(rule: dict) -> int:
    """How many of a thing a rule demands (`count` over it `>= 2`: 2), the largest number of its requirement; 0 without one."""
    most = 0
    for node, _ in walk(rule.get("require")):
        args = as_list(node.get("args"))
        if node.get("op") in (">=", ">", "==") and len(args) == 2 and isinstance(args[0], dict) and args[0].get("op") == "count" and type(args[1]) is int:
            most = max(most, args[1] + (node["op"] == ">"))
    return most


def _waives_of(rule: dict, waived: set[str]) -> bool:
    """Whether what a sentence waives is what this rule demands, by the number it names: "a second exit is not required"
    concerns the rule about the second exit and the one that demands two of them, not the one about the first, and not one
    that names the second exit only as its condition."""
    numbered = {o for o in waived if ORDINAL.fullmatch(o)}
    if not numbered:
        return True
    named = {o.lower() for o in ORDINAL.findall(_statement(rule))}
    return named >= numbered or not named and _demanded_count(rule) >= max(PLACE[o[:4]] for o in numbered)


def _exception_for(v, rule: dict, other: dict, waived: set[str], replaced: set[str], subject: set[str]) -> str:
    """The exception that takes up what another rule waives, or permits instead: it releases what is waived and no more."""
    case = f"`when`: the condition of {other.get('id')}"
    if replaced:
        return (f"Give it an exception with the effect `alternative` ({case}, `true` without one), whose `require` is what {other.get('id')} "
                "permits instead")
    numbered = [PLACE[o[:4]] for o in waived if ORDINAL.fullmatch(o)]
    if numbered and max(numbered) > 1 and _demanded_count(rule) >= max(numbered):
        return (f"Give it an exception for that case ({case}, effect `replace`): only number {max(numbered)} is waived, so its `require` "
                f"still demands at least {max(numbered) - 1}")
    demanded = _parts(rule["require"])
    left_out = waived - subject
    if len(demanded) > 1 and any(not _shares(left_out, _words_of(v, part) - subject) for part in demanded):
        return (f"Give it an exception for that case ({case}, effect `replace`): only a part of the requirement is waived, so its `require` "
                "still demands every other part")
    return f"Give it an exception for that case ({case}, effect `not_applicable`)"


def _excepts(rule: dict, other: dict) -> bool:
    """Whether a rule already sets the case of another one apart: it cites its wording in an exception, or reads one of the
    facts of its condition; an exception also one of what a permission holds as `require` ("without a shaft is permitted in …":
    its cases). A sentence that the other rule cites for its own exceptions is not the wording of its case."""
    read, excepted, case, permitted = ({n["fact"] for n, _ in walk(node) if isinstance(n.get("fact"), str)} for node in (
        [rule.get("when"), rule.get("exceptions")], rule.get("exceptions"), other.get("when"),
        other.get("require") if other.get("modality") == "may" else None))
    theirs = {s.sentence for s in sources(other.get("src"))} \
        - {s.sentence for e in as_list(other.get("exceptions")) if isinstance(e, dict) for s in sources(e.get("src"))}
    return bool(read & case or excepted & permitted) or any(
        s.sentence and s.sentence in theirs or s.element in set(primary_elements(other)) - set(primary_elements(rule))
        for e in as_list(rule.get("exceptions")) if isinstance(e, dict) for s in sources(e.get("src")))


def _waived(rule: dict, language: str) -> set[str]:
    """The words of what a rule's sentence allows to be missing, without the condition for it. "without X" waives X only
    in a permission ("must work without interference" does not)."""
    if language not in WAIVER or rule.get("type") != "requirement":
        return set()
    return _waived_words(norm(rule.get("text")), language, permitted=rule.get("modality") == "may")


def _replaced(rule: dict, language: str) -> set[str]:
    """The words of what a permission names something else for ("statt Matten sind Netze zulässig": "matten")."""
    if language not in REPLACED or rule.get("type") != "requirement" or rule.get("modality") != "may":
        return set()
    match = REPLACED[language].search(norm(rule.get("text")))
    return _roots(match["x"]) if match else set()


def _waived_words(text: str, language: str, permitted: bool = True) -> set[str]:
    if language not in WAIVER:
        return set()
    match, listed = WAIVER[language].search(text), WAIVED_LIST[language].search(text)
    if match and match["x"] and not permitted:
        return set()
    named = match.groupdict() if match else {}
    if named.get("z") and ADVERBIAL.match(named["z"]):
        named["z"] = str(named.get("after") or "").rsplit(",", 1)[-1]  # "in diesem Fall sind Matten nicht erforderlich"
    waived = next((named[k] for k in ("x", "y", "z", "v", "w") if named.get(k)), "")
    if not waived and listed and not ADVERBIAL.match(listed["z"]):
        waived = listed["z"].split(",")[0]
    return _roots(CONDITIONAL[language].split(waived)[0])


def _stated_limits(text: str, subject: set[str], source, language: str) -> list[tuple[str, float, str, str, set[str]]]:
    """("max" or "min", value, unit, wording, words of what is limited) of each limit a sentence states: "lichte" and
    "höhe" of "eine lichte Höhe von mindestens 2,40 m", else what follows, "hoch" of "mindestens 2,40 m hoch"."""
    from odos.rule_json.source_text import stated_quantities

    def naming(words: list[str]) -> set[str]:
        return {w for w in words if len(w) > 3 and not _shares({w}, subject)} - STOP - SHORT_STOP - NOT_NAMING
    out = []
    for q in stated_quantities(text, language, source) if language in LIMIT else []:
        for hit in beside(text, q.text, LIMIT[language]):
            if hit and q.unit:
                before = re.split(rf"[;:.,]\s|\b(?:{MODAL_VERB.pattern})\b", text[:hit.start])[-1].split()[-5:]
                out.append((hit.key, q.value, q.unit, hit.wording, naming(before) or naming(re.findall(r"\w+", text[hit.stop:hit.stop + 40])[:1])))
    return out


def _weaker(general: list[tuple], special: list[tuple], same_property: bool) -> tuple[str, str] | None:
    """The wording of a limit and of a weaker one of the same thing, on the same side and in the same unit.
    `same_property` decides where the wording does not say what is limited."""
    return next(((a[3], b[3]) for a in general for b in special if a[0] == b[0] and a[2] == b[2] and (b[1] < a[1] if a[0] == "min" else b[1] > a[1])
                 and (_same_name(a[4], b[4]) if a[4] and b[4] else same_property)), None)


# ── limits ────────────────────────────────────────────────────────────────────────────────────────────────────────────
def limit_boundary(v, rule: dict, cited: set[str], source, language: str) -> None:
    """Called with the cited wording. Only a value whose every mention in it has a comparing word next to it, all of one
    side, is compared with the logic."""
    from odos.rule_json.source_text import stated_quantities
    patterns = BOUNDARY.get(language)
    if not patterns:
        return
    texts = [source.text_of(u) for u in sorted(cited)]
    for node, path in walk({k: rule[k] for k in ("when", "require", "exceptions") if k in rule}):
        op, value, unit = with_literal(node) or (None, 0.0, None)
        if op is None:
            continue
        found = [hit for text in texts for q in stated_quantities(text, language, source) if states(q, value, unit)
                 for hit in beside(text, q.text, patterns)]
        other_side = [hit for hit in found if hit and hit.key != SIDE_OF_VALUE[op]]
        if not found or len(other_side) < len(found):
            continue
        if op == ">=" and "when" not in path and rule.get("modality") in ("must", "should") and all(RANGE.match(hit.wording) for hit in other_side):
            continue  # "must withstand loads up to 5 kN": 5 kN is included on both sides
        v.add("potential_issue", "limit_boundary",
              f"the wording ({other_side[0].wording!r}) and the logic (`{node['op']}`) treat the limit itself differently: exactly at this value the "
              "rule decides the opposite of the text.", path)
