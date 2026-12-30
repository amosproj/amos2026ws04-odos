"""Applicability, completeness and reachability of a Rule JSON 3.0 rule set (added after the benchmark of 2026-12-03).

The benchmark found rule sets that were valid and still wrong in ways no earlier check named: a document's statement of
where it applies was not extracted at all, so every rule applied to every object; a list of 21 exclusions became one
fact; a derogation could never apply because its condition contradicts its target's; an exclusion's fact was reused as
a rule's condition; an exception fired exactly when the requirement was not met; values of a measuring convention and
items of a list were dropped. These checks name such cases. None of them repairs anything.

Logic only (no Legal JSON needed):

* `exception_negates_requirement` (invalid): a `not_applicable` exception whose condition is that the requirement is
  not met (for a prohibition also a `replace` one: that the forbidden state holds). It releases exactly the objects
  that violate the rule, so the rule can never be violated ("… genügt nicht" read as an exception). A `replace`
  exception of a duty is the permitted alternative: it states what must hold instead where the requirement is not met;
* `alternative_as_rule`: a second rule of the same provision applies exactly where the requirement of the first is not
  met, and the first has no alternative: the first alone fails what the text permits;
* `cases_without_default`: a requirement that is a table of cases without `else`, in a rule without a condition: an
  object no case covers stays undecided;
* `exception_never_applies`, `derogation_never_applies`: the exception's (the derogation's) condition contradicts the
  condition of the rule it changes, so it never changes anything. Invalid when the contradiction is in the logic
  (`x` and `not x`, `> 110` and `<= 110`); a potential issue when it follows from the labels of yes/no facts that state
  opposite sides of one value ("über 110 °C", "bis 110 °C");
* `exclusion_fact_as_condition`: a fact that a scope governing the rule names as an exclusion is a condition of the
  rule (not negated): the branch it opens applies only to objects outside the scope, or one fact carries two meanings.

With the Legal JSON:

* `scope_missing` (invalid): the extracted text holds a provision that says where the document (or a part) applies,
  and no scope cites it. Without the scope every rule applies to every object, so an object the document does not
  cover could be reported compliant; an export of such rules is refused until the scope exists;
* `applicability_not_selected` (for a person, never a defect of a rule): only some provisions were extracted, and the
  provision that says where the document applies is not among them. The rules then carry no scope; the status of the
  extraction and the approved export say so;
* `general_text_not_selected` (for a person as well): the same for a general text above the extracted provisions ("Die
  Pflichten dieses Anhangs gelten nur, wenn …", "The following requirements apply as a rule. Where they are not applied …")
  that no rule or scope takes into account;
* `exclusions_incomplete`: a scope cites an exclusion list, but items of it are no entry of `unless`;
* `exclusion_not_stated`: an entry of `unless` cites no wording that excludes anything (an invented restriction);
* `list_item_not_in_logic`: a requirement cites the items of a list, its logic cites some of them by `src`, and one it
  cites is in none of its logic;
* `derogation_never_applies` (also from the wording, since 2026-12-04): the derogation's own wording states the
  opposite side of a value its target's condition requires ("Warmwasser … nicht höher als 110 °C" against a target that
  applies only above 110 °C), so the objects the derogation names are never covered by its target: it is wrongly
  targeted (or a requirement of its own);
* `clause_not_in_logic` (since 2026-12-04): a cited sentence has a further normative clause after a semicolon ("…, wenn
  … gesichert ist; Abstandsflächen dürfen … nicht angerechnet werden") whose words no record citing the sentence
  holds: sentence coverage counts the sentence as cited, so without this a requirement could be missing unseen;
* `convention_not_applied`: a measuring convention ("bleibt außer Betracht") is defined, but no other rule reads what
  it defines, so the measurement the requirements check still includes what the text disregards.

The word patterns are German and English; a provision is found by its heading or by a sentence in which the document
names itself ("Diese Verordnung gilt für", "This Regulation applies to"). Nothing here names a document."""

from __future__ import annotations

import re
from collections.abc import Iterator
from fractions import Fraction
from itertools import product

from odos.definitions.text import sentences
from odos.rule_json.fidelity import conjuncts, grounded, norm
from odos.rule_json.list_coverage import LIST_TYPES
from odos.rule_json.model import (
    OPPOSITE, TURNED, as_list, governing_scopes, opening, primary_elements, scope_exceptions, scope_parts, scope_reaches, sources, walk,
)
from odos.rule_json.review import read_facts

CMP = {"==", "!=", "<", "<=", ">", ">="}
MAX_DISJUNCTS = 64

APPLICABILITY_TITLE = re.compile(r"(?i)\b(?:anwendungsbereich|geltungsbereich|scope|field\s+of\s+application|application)\b")
_SELF = (r"(?:verordnung|richtlinie|gesetz(?:es)?|norm|spezifikation|satzung|ordnung|regelung|vorschrift|dokument|"
         r"teil|abschnitt|kapitel|technische\s+regel|regel)")
# a title that names the applicability only to refer to it ("Produkte, die in den Anwendungsbereich dieser Verordnung
# fallen", "products within the scope of this Regulation"): the provision is about something else
REFERRING_TITLE = re.compile(r"(?i)\b(?:in\s+den|im|unter\s+den)\s+(?:\w+\s+){0,2}?(?:anwendungs|geltungs)bereich\b|"
                             r"\b(?:within|outside|under)\s+(?:the\s+)?(?:scope|field\s+of\s+application)\s+of\b")
# what states no applicability of its own: recitals, the preamble, the closing formula ("Diese Verordnung … gilt
# unmittelbar in jedem Mitgliedstaat"), citations, the table of contents
NOT_A_PROVISION = frozenset({"recital", "recitalsIntro", "preamble", "preambleFormula", "citation", "enactingFormula",
                             "finalFormula", "conclusions", "signature", "tableOfContents", "tocEntry", "frontMatter"})
# an arrangement of things, which is no document although it ends like one ("Verordnung", "Bauordnung")
_ARRANGEMENT = r"[\wäöüß-]*(?:an|zu|ein|rang|unter|über|neu|um|nach|bei|vor|un|ab|größen|reihen|sitz)ordnung\b"
APPLICABILITY_TEXT = {
    "de": re.compile(r"(?i)^\s*(?:\d+\s+)?(?:(?:diese[rsm]?|das|der|die|sie)\s+" + _SELF + r"|diese[rs]?\s+(?!" + _ARRANGEMENT + r")[\wäöüß-]+(?:ordnung|gesetz|"
                     r"satzung|richtlinie|norm))\b[^.;:]{0,80}?\b(?:gilt|gelten|findet|finden|"
                     r"ist\s+[^.;:]{0,40}anzuwenden)\b|^\s*(?:\d+\s+)?(?:gilt|gelten)\s+(?:nur|ausschließlich|nicht)\b"),
    "en": re.compile(r"(?i)^\s*(?:\d+\s+)?(?:this|the\s+present)\s+(?:regulation|directive|act|standard|specification|document|"
                     r"part|section|chapter|code|rule)s?\b[^.;:]{0,60}?\b(?:applies|apply|shall\s+(?:not\s+)?apply|"
                     r"does\s+not\s+apply|is\s+applicable)\b"),
}
EXCLUDING = {
    "de": re.compile(r"(?i)\b(?:gilt|gelten)\s+nicht\b|\bfinde[tn]\s+keine\s+anwendung\b|\bnicht\s+anzuwenden\b|"
                     r"\b(?:ausgenommen|ausgeschlossen)\b|\bnicht\s+erfasst\b|\bmit\s+ausnahme\b|\bes\s+sei\s+denn\b"),
    "en": re.compile(r"(?i)\b(?:does|do|shall)\s+not\s+apply\b|\bnot\s+applicable\b|\bexclud(?:ed|es|ing)\b|\bexcept\b|"
                     r"\bother\s+than\b|\bunless\b|\bwith\s+the\s+exception\s+of\b"),
}
# "nur", "only": a statement that restricts (it excludes everything else)
RESTRICTING = {"de": re.compile(r"(?i)\b(?:nur|ausschließlich|lediglich)\b"), "en": re.compile(r"(?i)\b(?:only|solely|exclusively)\b")}
# "... gelten nur § 5 und der Anhang Nummer 1.3", "only Article 5 and Annex II apply": the provisions that still apply
_PROVISION = {"de": r"(?:§+|Artikel|Art\.|Anhang|Anlage|Nummer|Nr\.|Abschnitt|Kapitel|Teil|Absatz)",
              "en": r"(?:Articles?|Sections?|Annex(?:es)?|Clauses?|Chapters?|Parts?|points?|paragraphs?)"}
ALLOW_LIST = {
    "de": re.compile(r"(?i:\b(?:nur|ausschließlich|lediglich)\b)[\s:]*(?:(?i:der|die|das|den|dem|des|folgende[nrs]?|noch)\s+)*" + _PROVISION["de"] + r"\s*\d|"
                     r"(?i:\b(?:nur|ausschließlich|lediglich)\b)[\s:]*(?:(?i:der|die|das)\s+)?(?:Anhang|Anlage)\b"),
    "en": re.compile(r"(?i)\b(?:only|solely)\b[\s:]*(?:(?:the|following)\s+)*" + _PROVISION["en"] + r"\s*[\dIVXA-Z]"),
}
# "Für X gilt ... nur ...", "... ist für X nur für Y anzuwenden", "For X, this Regulation applies only ...": the words
# before the restricting word name a class of objects (`class`), the words after it what applies to that class
CLASS_RESTRICTION = {
    "de": re.compile(r"(?i)\b(?:für|bei)\s+(?P<class>[^.;:]{3,240}?)\b(?:nur|ausschließlich|lediglich)\b"),
    "en": re.compile(r"(?i)\b(?:for|in the case of|as regards)\s+(?P<class>[^.;:]{3,240}?)\b(?:only|solely)\b"),
}

# "gilt nur / ausschließlich für X", "applies only to X": the restricting word stands directly before the class, so the
# class is the condition of applicability (not the class a further restriction is about: "für X gilt … nur, wenn Y")
EXCLUSIVE_CLASS = {
    "de": re.compile(r"(?i)\b(?:nur|ausschließlich|lediglich)\s+(?:für|bei|auf)\b"),
    "en": re.compile(r"(?i)\b(?:only|solely|exclusively)\s+(?:to|for)\b"),
}


def exclusive_class_as_condition(ruleset: dict, legal: dict | None) -> list[dict]:
    """A scope that names a class of objects (`for`) and no condition (`when`), while the wording it cites says the
    document applies only to that class: `for` would leave every other object in scope, the opposite of the wording.
    The class becomes the scope's condition (`when`) and nothing else changes. Returns what was changed (for the
    extraction report; a scope is accepted by a person in the review before any rule it governs is exported). A `for` without that wording is only reported (`scope_class_without_condition`)."""
    pattern = EXCLUSIVE_CLASS.get(_language(ruleset, legal))
    if not pattern or not legal:
        return []
    index = Index(legal)
    changed = []
    for scope in ruleset.get("scopes") or []:
        if not isinstance(scope, dict) or "for" not in scope or "when" in scope or scope.get("except"):
            continue
        cited = sorted(c for c in _cited(scope) if c in index.nodes)
        if not any(pattern.search(str(index.nodes[c].get("text") or "")) for c in cited):
            continue
        scope["when"] = scope.pop("for")
        changed.append({"scope": scope.get("id"), "elements": cited,
                        "note": "the scope named its objects as the class it restricts (`for`), while the cited wording says the "
                                "document applies only to them: the class was written as the condition of applicability "
                                "(`when`), so that every other object is out of scope"})
    return changed


def class_as_condition(scope: dict, texts: list[str], language: str, facts: dict, entities: dict) -> bool:
    """True if a condition of the scope's `when` names the class of objects a restricting sentence is about (the words
    between "für" and "nur") and nothing of the restriction itself: the class was written as the condition under which
    the scope applies, so every object outside the class would be excluded."""
    pattern = CLASS_RESTRICTION.get(language)
    if not pattern:
        return False
    for text in texts:
        for match in pattern.finditer(text):
            named, rest = norm(match.group("class")), norm(text[match.end():])
            if any(isinstance(c, dict) and grounded(c, named, facts, entities) and not grounded(c, rest, facts, entities)
                   for c in conjuncts(scope.get("when"))):
                return True
    return False


# the side of a value a yes/no fact's label or name states ("über 110 °C", "ueber_110", "bis 110"): above, at least,
# at most, below
_BOUND = re.compile(r"(?i)(?<![a-zäöüß])(über|ueber|mehr\s+als|höher\s+als|hoeher\s+als|higher\s+than|oberhalb(?:\s+von)?|größer\s+als|groesser\s+als|above|over|more\s+than|exceeding|"
                    r"greater\s+than|mindestens|at\s+least|not\s+less\s+than|bis\s+zu|bis|höchstens|hoechstens|nicht\s+mehr\s+als|"
                    r"up\s+to|at\s+most|not\s+exceeding|not\s+more\s+than|unter(?:halb)?|weniger\s+als|kleiner\s+als|below|under|"
                    r"less\s+than)\s*(\d+(?:[.,]\d+)?)")
_SIDE = {"above": ("über", "ueber", "mehr als", "höher als", "hoeher als", "higher than", "oberhalb", "größer als", "groesser als", "above", "over", "more than", "exceeding", "greater than"),
         "atleast": ("mindestens", "at least", "not less than"),
         "atmost": ("bis zu", "bis", "höchstens", "hoechstens", "nicht mehr als", "up to", "at most", "not exceeding", "not more than"),
         "below": ("unter", "unterhalb", "weniger als", "kleiner als", "below", "under", "less than")}
_OPPOSITE = {("above", "atmost"), ("above", "below"), ("atleast", "below")}


def _language(rs: dict, legal: dict | None) -> str:
    return (((legal or {}).get("language") or (rs.get("document") or {}).get("language") or "")).split("-")[0].lower()


# ── satisfiability of conditions (conjunctions of literal constraints) ─────────────────────────────────────────────
def _literal(x):
    from odos.rule_json.validate import literal_value
    return literal_value(x)


def dnf(x, negate: bool = False) -> list[list[tuple]]:
    """The condition as alternatives of constraint lists. Anything that is not a yes/no fact, a comparison of a fact with
    a literal, `and`, `or`, `not` or a constant is no constraint (it may hold or not). [] is unsatisfiable."""
    if isinstance(x, bool):
        return [[]] if x != negate else []
    if not isinstance(x, dict):
        return [[]]
    if isinstance(x.get("fact"), str) and set(x) - {"src"} == {"fact"}:
        return [[("bool", x["fact"], not negate)]]
    op, args = x.get("op"), x.get("args") if isinstance(x.get("args"), list) else []
    if op == "not" and len(args) == 1:
        return dnf(args[0], not negate)
    if op in ("and", "or") and args:
        conjunctive = (op == "and") != negate
        parts = [dnf(a, negate) for a in args]
        if conjunctive:
            out = [[]]
            for alternatives in parts:
                out = [a + b for a, b in product(out, alternatives)]
                if len(out) > MAX_DISJUNCTS:
                    return [[]]
            return out
        return [alt for alternatives in parts for alt in alternatives][:MAX_DISJUNCTS] or []
    if op in CMP and len(args) == 2:
        left, right, operator = args[0], args[1], op
        if not (isinstance(left, dict) and isinstance(left.get("fact"), str)):
            left, right, operator = right, left, TURNED[op]
        if not (isinstance(left, dict) and isinstance(left.get("fact"), str) and set(left) - {"src"} == {"fact"}):
            return [[]]
        operator = OPPOSITE[operator] if negate else operator
        if isinstance(right, str) or isinstance(right, bool):
            return [[("enum", left["fact"], operator, right)]] if operator in ("==", "!=") else [[]]
        value = _literal(right)
        return [[("num", left["fact"], operator, value[0], value[1])]] if value else [[]]
    return [[]]


def _consistent(constraints: list[tuple]) -> bool:
    truth, equal, unequal, bounds = {}, {}, {}, {}
    for c in constraints:
        kind, fact = c[0], c[1]
        if kind == "bool":
            if truth.setdefault(fact, c[2]) != c[2]:
                return False
        elif kind == "enum":
            if c[2] == "==":
                if equal.setdefault(fact, c[3]) != c[3] or c[3] in unequal.get(fact, set()):
                    return False
            else:
                if equal.get(fact) == c[3]:
                    return False
                unequal.setdefault(fact, set()).add(c[3])
        elif kind == "num":
            _, _, op, value, dim = c
            low, high = bounds.get((fact, dim), ((None, False), (None, False)))
            if op in (">", ">=", "=="):
                strict = op == ">"
                if low[0] is None or value > low[0] or (value == low[0] and strict):
                    low = (value, strict)
            if op in ("<", "<=", "=="):
                strict = op == "<"
                if high[0] is None or value < high[0] or (value == high[0] and strict):
                    high = (value, strict)
            if low[0] is not None and high[0] is not None and (low[0] > high[0] or (low[0] == high[0] and (low[1] or high[1]))):
                return False
            bounds[(fact, dim)] = (low, high)
    return True


def _sides(name: str, declaration: dict | None) -> set[tuple[str, Fraction]]:
    """The sides of values a yes/no fact states in its label or name: {("above", 110)}."""
    text = " ".join([str((declaration or {}).get("label") or ""), name.split(".", 1)[-1].replace("_", " ")])
    out = set()
    for match in _BOUND.finditer(text):
        word = re.sub(r"\s+", " ", match.group(1).lower())
        side = next((s for s, words in _SIDE.items() if word in words or any(word.startswith(w) for w in words if " " not in w)), None)
        if side:
            out.add((side, Fraction(match.group(2).replace(",", "."))))
    return out


def _labels_contradict(constraints: list[tuple], facts: dict) -> bool:
    """Two yes/no facts of one object that are both true and state opposite sides of one value."""
    true = [c[1] for c in constraints if c[0] == "bool" and c[2] is True]
    stated = {f: _sides(f, facts.get(f)) for f in true}
    for a in true:
        for b in true:
            if a >= b or a.split(".", 1)[0] != b.split(".", 1)[0]:
                continue
            for (side_a, value_a) in stated[a]:
                for (side_b, value_b) in stated[b]:
                    if value_a == value_b and ((side_a, side_b) in _OPPOSITE or (side_b, side_a) in _OPPOSITE):
                        return True
    return False


def together(a, b, facts: dict) -> str:
    """Whether conditions `a` and `b` can hold together: "yes", "no" (a contradiction in the logic) or "labels" (only
    the labels of yes/no facts contradict)."""
    pairs = [x + y for x, y in product(dnf(a), dnf(b))]
    if not any(_consistent(p) for p in pairs):
        return "no"
    if not any(_consistent(p) and not _labels_contradict(p, facts) for p in pairs):
        return "labels"
    return "yes"


def implies(a, b, negated: bool = False) -> bool:
    """Whether condition `b` (`negated`: its opposite) holds in every case in which `a` holds, by the logic alone. False
    when `a` never holds, and when the cases are too many to compare."""
    cases, against = [c for c in dnf(a) if _consistent(c)], dnf(b, negate=not negated)
    return bool(cases) and max(len(cases), len(against)) < MAX_DISJUNCTS \
        and not any(_consistent(x + y) for x, y in product(cases, against))


# ── logic checks ────────────────────────────────────────────────────────────────────────────────────────────────────
def _same_state(a, b, facts: dict) -> bool:
    """Whether two expressions state the same thing: the same expression, or two yes/no facts of one object whose names
    share most of their words (parts of one provision name one state twice: `hat_direkten_zugang`, `zugang_direkt`)."""
    from odos.rule_json.fidelity import _roots, _shares
    from odos.rule_json.validate import _same
    if _same(a, b):
        return True
    found = [x.get("fact") if isinstance(x, dict) and set(x) <= {"fact", "src"} else None for x in (a, b)]
    names = [n for n in found if isinstance(n, str) and (facts.get(n) or {}).get("type") == "boolean"]
    if len(names) != 2 or names[0].split(".")[0] != names[1].split(".")[0]:
        return False
    words = [_roots(n.split(".", 1)[1].replace("_", " ")) for n in names]
    shared = [w for w in words[0] if _shares({w}, words[1])]
    return len(shared) >= 2 and len(shared) >= max(len(words[0]), len(words[1])) - 1


def _alternative_as_rule(v) -> None:
    """Two requirements of one provision, the second applying exactly where the first is not met ("Jeder Raum muss einen
    direkten Zugang haben. Sofern der Zugang nicht direkt ist, muss der Vorraum …"): the text permits that case under
    the second requirement, while the first rule, read alone, fails every such object."""
    from odos.rule_json.fidelity import conjuncts
    from odos.rule_json.model import primary_elements
    requirements = [r for r in v.rules if r.get("type") == "requirement" and r.get("modality") in ("must", "should") and "require" in r]
    for a in requirements:
        own = set(primary_elements(a))
        handled = [c.get("args", [None])[0] for e in a.get("exceptions") or [] if isinstance(e, dict)
                   for c in conjuncts(e.get("when")) if isinstance(c, dict) and c.get("op") == "not" and len(c.get("args", [])) == 1]
        for b in requirements:
            if b is a or "when" not in b or not own & set(primary_elements(b)):
                continue
            for c in conjuncts(b["when"]):
                negated = c.get("args", [None])[0] if isinstance(c, dict) and c.get("op") == "not" and len(c.get("args", [])) == 1 else None
                if negated is None or not _same_state(negated, a["require"], v.facts) or any(_same_state(negated, h, v.facts) for h in handled):
                    continue
                if any(isinstance(e, dict) and e.get("effect") in ("alternative", "replace") for e in a.get("exceptions") or []):
                    continue
                v.add("potential_issue", "alternative_as_rule",
                      f"rule {b.get('id')} of the same provision applies exactly where this requirement is not met: the wording "
                      "permits that case under what that rule demands, but this rule alone fails every such object. Give this rule "
                      f"an exception for that case (`when`: the condition of {b.get('id')}; effect `replace` with what must hold "
                      "instead, read through a relation when it concerns another object), unless the text means both duties.",
                      ("exceptions",), rule=a.get("id"))
                break


def _cases_without_default(v) -> None:
    """A requirement that is one table of cases without `else`, in a rule without a condition: an object no case covers
    is left undecided, although a text that lists the cases usually demands nothing of the others. Reported so that
    the rule says which it is: a condition (the rule applies where a case applies) or an `else`. The same of a table for the
    items of an aggregate, where a case reads the item or the rule has no condition."""
    for rule in v.rules:
        require = rule.get("require")
        if (rule.get("type") == "requirement" and isinstance(require, dict) and isinstance(require.get("cases"), list)
                and "else" not in require and rule.get("when") is None and len(require["cases"]) >= 1):
            v.add("potential_issue", "cases_without_default",
                  "the requirement is a table of cases without `else`, and the rule has no condition: an object that no case "
                  "covers stays undecided. If the text demands nothing of such objects, give the rule the condition that "
                  "one of the cases applies (`when`: the cases' conditions joined by `or`); if it demands something, "
                  "state it as `else`", ("require",), rule=rule.get("id"))
        for node, path in walk(rule.get("require")) if rule.get("type") == "requirement" else []:
            table = next(iter(as_list(node.get("args"))), None) if node.get("op") in ("all", "any", "none") else None
            if not isinstance(table, dict) or not isinstance(table.get("cases"), list) or "else" in table:
                continue
            reads_item = any(str(n.get(k) or "").startswith(f"{node.get('as')}.") for c in table["cases"] if isinstance(c, dict)
                             for n, _ in walk(c.get("when")) for k in ("fact", "over"))
            if table["cases"] and (reads_item or rule.get("when") is None):
                v.add("potential_issue", "cases_without_default",
                      f"what each item of {node.get('over')} must meet is a table of cases without `else`: an item that no case covers stays "
                      "undecided. If the text demands nothing of such items, add `else`: true; if it demands something, state it as `else`",
                      ("require", *path, "args", 0), rule=rule.get("id"))


def logic(v) -> None:
    """The checks that need only the rule set (`v`: the validator)."""
    from odos.rule_json.fidelity import conjuncts
    from odos.rule_json.validate import _same
    _alternative_as_rule(v)
    _cases_without_default(v)
    by_id = {r.get("id"): r for r in v.rules}
    for rule in v.rules:
        if rule.get("type") != "requirement":
            continue
        rid, require = rule.get("id"), rule.get("require")
        prohibition = rule.get("modality") in ("must_not", "should_not")
        parts = [require, *conjuncts(require)] if require is not None else []
        for i, e in enumerate(rule.get("exceptions", []) or []):
            if not isinstance(e, dict) or "when" not in e:
                continue
            path = ("exceptions", i, "when")
            if (e.get("effect") == "not_applicable" or e.get("effect") == "replace" and prohibition) and parts:
                for c in conjuncts(e["when"]):
                    negated = c.get("args", [None])[0] if isinstance(c, dict) and c.get("op") == "not" and len(c.get("args", [])) == 1 else None
                    hit = any(_same(c, p) for p in parts) if prohibition else negated is not None and any(_same(negated, p) for p in parts)
                    if hit:
                        v.add("invalid_logic", "exception_negates_requirement",
                              "the exception applies exactly when " + ("the forbidden state holds" if prohibition else "the requirement is not met")
                              + ": it releases the objects that violate the rule, so the rule can never be violated. A sentence such as "
                              "\"… genügt nicht\" or \"does not satisfy this requirement\" confirms the requirement; it is no exception.",
                              path, rule=rid)
                        break
            if "when" in rule:
                verdict = together(rule["when"], e["when"], v.facts)
                if verdict != "yes":
                    v.add("invalid_logic" if verdict == "no" else "potential_issue", "exception_never_applies",
                          "the exception's condition contradicts the rule's own condition"
                          + ("" if verdict == "no" else " (by the labels of its yes/no facts, which state opposite sides of one value)")
                          + ": it never applies. Either the rule's condition is too narrow, or the exception belongs to another rule.",
                          path, rule=rid)
    for resolution in v.targets.resolutions:
        derogation, target = by_id.get(resolution.derogation), by_id.get(resolution.rule)
        if resolution.status != "resolved" or not derogation or not target or "when" not in derogation or "when" not in target:
            continue
        verdict = together(target["when"], derogation["when"], v.facts)
        if verdict != "yes":
            v.add("invalid_logic" if verdict == "no" else "potential_issue", "derogation_never_applies",
                  f"the derogation changes {target.get('id')} only for objects {target.get('id')} applies to, but its condition "
                  "contradicts that rule's condition"
                  + ("" if verdict == "no" else " (by the labels of yes/no facts that state opposite sides of one value)")
                  + ": it never changes anything. If the objects it names are not covered by the target, the provision is a "
                  "requirement of its own (or its target is another rule).", ("when",), rule=derogation.get("id"))
    _exclusion_facts(v)


def _positive_facts(x, negated: bool = False) -> list[tuple[str, tuple]]:
    """Yes/no facts read as true conditions in `x` (a bare {"fact"} not under an odd number of `not`), with their paths."""
    out = []
    if isinstance(x, dict):
        if isinstance(x.get("fact"), str) and set(x) - {"src"} == {"fact"} and not negated:
            out.append((x["fact"], ()))
        for key, value in x.items():
            if key in ("src", "text"):
                continue
            inner = negated != (x.get("op") == "not" and key == "args")
            if isinstance(value, (dict, list)):
                out += [(f, (key, *p)) for f, p in _positive_facts(value, inner)]
    elif isinstance(x, list):
        for i, item in enumerate(x):
            out += [(f, (i, *p)) for f, p in _positive_facts(item, negated)]
    return out


def _exclusion_facts(v) -> None:
    for rule in v.rules:
        if rule.get("type") != "requirement":
            continue
        reported = set()
        for scope in governing_scopes(v.rs, rule, v.parent_of):
            excluded = {}
            for j, u in enumerate(scope.get("unless", []) or []):
                for name, _ in _positive_facts(u):
                    if (v.facts.get(name) or {}).get("type") == "boolean":
                        excluded.setdefault(name, j + 1)
            for key in ("when", "require"):
                for name, path in _positive_facts(rule.get(key)):
                    if name in excluded and name not in reported:
                        reported.add(name)
                        v.add("potential_issue", "exclusion_fact_as_condition",
                              f"{name} is exclusion {excluded[name]} of scope {scope.get('id')}, which governs this rule, and the rule "
                              "reads it as a condition: what it opens applies only to objects outside the scope. Either the fact "
                              "means two things (declare one fact per meaning, labelled by the text), or the condition is wrong.",
                              (key, *path), rule=rule.get("id"))


# ── checks against the Legal JSON ───────────────────────────────────────────────────────────────────────────────────
class Index:
    def __init__(self, legal: dict):
        self.nodes, self.parent = {}, {}

        def visit(items, parent):
            for n in items or []:
                if isinstance(n, dict) and isinstance(n.get("id"), str):
                    self.nodes[n["id"]] = n
                    self.parent[n["id"]] = parent
                    visit(n.get("children"), n["id"])
        visit(legal.get("structure"), None)

    def line(self, element: str | None) -> Iterator[str]:
        """An element and the elements it stands in."""
        while element:
            yield element
            element = self.parent.get(element)

    def within(self, element: str, root: str) -> bool:
        return root in self.line(element)

    def descendants(self, root: str) -> set[str]:
        return {e for e in self.nodes if self.within(e, root)}


def applicability_provisions(legal: dict, index: Index | None = None) -> list[str]:
    """The outermost elements that say where the document (or a part) applies: by heading or by a sentence in which the
    document names itself ("Diese Verordnung gilt für …", "This Regulation applies to …")."""
    index = index or Index(legal)
    pattern = APPLICABILITY_TEXT.get(_language({}, legal))
    found = []
    def stated(element: str) -> bool:  # neither it nor an element around it is a recital, the preamble, a closing formula
        while element:
            if (index.nodes.get(element) or {}).get("type") in NOT_A_PROVISION:
                return False
            element = index.parent.get(element)
        return True

    for element, node in index.nodes.items():
        title = str(node.get("title") or "")
        text = str(node.get("text") or "")
        heading = bool(title) and bool(APPLICABILITY_TITLE.search(title)) and node.get("type") not in LIST_TYPES \
            and not REFERRING_TITLE.search(title)
        if (heading or (pattern and pattern.search(text))) and stated(element):
            found.append(element)
    return [e for e in found if not any(o != e and index.within(e, o) for o in found)]


# a sentence about the provisions below it that says when they apply, for what, or that something else may stand in for them
_PROVISIONS = {"de": r"\w*(?:bestimmung|anforderung|vorschrift|pflicht|regelung|vorgabe)\w*", "en": r"(?:provision|requirement|obligation|rule)s?"}
_LIMITED = {"de": r"nur|wenn|sofern|soweit|falls|es\s+sei\s+denn|in\s+der\s+regel|nicht", "en": r"only|if|unless|where|as\s+a\s+(?:general\s+)?rule|not"}
_APPLIED = {"de": r"gilt|gelten|anzuwenden|angewandt|angewendet|anwendbar|anwendung", "en": r"appl(?:y|ies|ied|icable)"}


def _limits_what_follows(text: str, language: str) -> bool:
    return language in _PROVISIONS and any(
        all(re.search(rf"(?i)\b(?:{words[language]})\b", text[start:end]) for words in (_PROVISIONS, _LIMITED, _APPLIED))
        for start, end in sentences(text))


def _cited(record: dict) -> set[str]:
    return {s.element for node, _ in walk(record) if isinstance(node, dict) and "src" in node for s in sources(node["src"])}


def _items(index: Index, element: str) -> list[str]:
    return [c["id"] for c in index.nodes[element].get("children") or [] if isinstance(c, dict) and c.get("type") in LIST_TYPES]


def not_selected(findings: list[dict]) -> list[str]:
    """The provisions that say where the document applies and were not among the selected ones: the rules carry no scope."""
    return sorted({f["element"] for f in findings if f["code"] == "applicability_not_selected" and f.get("element")})


def _general_texts(v, index: Index, language: str, selected) -> None:
    """The general texts above the extracted provisions that are not among them (`model.opening`)."""
    records = [r for key in ("rules", "scopes") for r in v.rs.get(key, []) or [] if isinstance(r, dict)]
    cited = set().union(*map(_cited, records))
    below: dict[str, set[str]] = {}
    for rule in records:
        for element in primary_elements(rule) if rule.get("type") == "requirement" else ():
            for above in list(index.line(index.parent.get(element))):
                for node in opening(index.nodes[above]):
                    below.setdefault(node["id"], set()).add(rule["id"])
    for element, rules in below.items():
        text = str(index.nodes[element].get("text") or "")
        if selected(element) or any(index.within(c, element) for c in cited) or not _limits_what_follows(text, language):
            continue
        v.add("human_review", "general_text_not_selected",
              f"{element} stands above {len(rules)} of these rules and says when such provisions apply or what may stand in for them "
              f"({' '.join(text.split())[:160]!r}), but is not among the selected provisions, and no rule or scope takes it into account. Extract it "
              "as well, or decide it for these rules outside this rule set.", (), rule=None, element=element)


def check_sources(v, legal: dict) -> None:
    """The checks that compare the rule set with the Legal JSON (`v.scope`: the provisions the extraction covered)."""
    index = Index(legal)
    language = _language(v.rs, legal)
    selection = v.scope

    def selected(element: str) -> bool:
        return not selection or any(index.within(element, s) or index.within(s, element) for s in selection)

    scopes = [s for s in v.rs.get("scopes", []) or [] if isinstance(s, dict)]
    cited_by_scope = {s.get("id"): _cited(s) for s in scopes}
    def top(element: str) -> str:
        while index.parent.get(element):
            element = index.parent[element]
        return element

    first = next(iter(index.nodes), None)
    # the rules that no scope reaches by where they stand: only they "carry no scope"
    unreached = [r for r in v.rs.get("rules", []) or [] if isinstance(r, dict) and r.get("type") != "definition"
                 and not r.get("scopes") and not any(scope_reaches(s, primary_elements(r), v.parent_of) for s in scopes)]
    for provision in applicability_provisions(legal, index):
        inside = index.descendants(provision)
        if not selected(provision):
            # only some provisions were extracted, and where the document (or their part) applies is said outside
            # them: the rules carry no scope, so where they apply is not decided by this rule set
            governs = top(provision) == first or any(top(provision) == top(s) for s in selection if s in index.nodes)
            if governs and unreached and not any(cited & inside for cited in cited_by_scope.values()):
                node = index.nodes[provision]
                label = " ".join(str(x) for x in (node.get("number"), node.get("title")) if x) or provision
                v.add("human_review", "applicability_not_selected",
                      f"{label} ({provision}) states where the document applies, but is not among the selected provisions: "
                      "these rules carry no scope, so whether they apply to an object (also one the text excludes) is not "
                      "decided by this rule set. Extract that provision as well, or decide the applicability outside it.",
                      ("scopes",), rule=None, element=provision)
            continue
        if not any(cited & inside for cited in cited_by_scope.values()):
            node = index.nodes[provision]
            label = " ".join(str(x) for x in (node.get("number"), node.get("title")) if x) or provision
            v.add("invalid_logic", "scope_missing",
                  f"{label} ({provision}) states where the document applies, but no scope cites it: without the scope every rule "
                  "applies to every object, also to the objects the text excludes, so a check could report compliance for an "
                  "object the document does not cover. Write the scope (`governs`, `subject`, `when`, one `unless` entry per "
                  "exclusion), citing this provision.", ("scopes",), rule=None, element=provision)
    if selection:
        _general_texts(v, index, language, selected)
    excluding, restricting = EXCLUDING.get(language), RESTRICTING.get(language)
    provisions = applicability_provisions(legal, index)

    def wording(element: str) -> str:
        """The text of an element with the items of its list (their markers are not part of the text)."""
        node = index.nodes.get(element) or {}
        return " ".join([str(node.get("text") or ""), *(str(index.nodes[i].get("text") or "") for i in _items(index, element))])

    def cites(cited: set[str], element: str) -> bool:
        return any(index.within(c, element) for c in cited)

    def is_list(element: str, pattern) -> bool:
        return bool(pattern) and len(_items(index, element)) >= 2 and bool(pattern.search(str(index.nodes[element].get("text") or "")))

    for i, scope in enumerate(scopes):
        unless = [u for u in scope.get("unless", []) or []]
        by_entry = [_cited(u) if isinstance(u, dict) else set() for u in unless]
        cited = cited_by_scope.get(scope.get("id"), set())
        others = [c for sid, c in cited_by_scope.items() if sid != scope.get("id")]
        parts, excepted = scope_parts(scope), scope_exceptions(scope)
        # ── the parts it names exist, and it is not about the provision that states it ──
        for key, elements in (("governs", [p for p in parts if p != "document"]), ("except", excepted)):
            for element in elements:
                if element not in index.nodes:
                    v.add("source_mismatch", "unknown_element", f"scope {scope.get('id')}: `{key}` names {element}, which is not in "
                          "the document", ("scopes", i, key), rule=None, element=element)
        own = [p for p in parts if p in index.nodes and any(index.within(p, a) for a in provisions)]
        if own and len(own) == len(parts):
            v.add("potential_issue", "scope_governs_own_provision",
                  f"scope {scope.get('id')} governs {', '.join(own[:3])}, the provision that states where something applies, so it "
                  "reaches no requirement outside it. `governs` names what the statement is about: \"document\", or the provisions "
                  "it names.", ("scopes", i, "governs"), rule=None, element=own[0])
        # ── the lists of this scope: an exclusion list it cites (or, cited by no other scope, one of a provision it cites) ──
        candidates = sorted({e for p in provisions if any(index.within(c, p) for c in cited) for e in index.descendants(p)
                             if is_list(e, excluding) or is_list(e, restricting)})
        lists = [e for e in candidates if cites(cited, e) or not any(cites(o, e) for o in others)]
        for element in lists:
            items = _items(index, element)
            if not is_list(element, excluding):
                # "... gelten nur: 1. ..., 2. ...": the items are the excluded classes or the provisions that still apply
                have = max(len(unless), len(excepted))
                missing_form = bool(ALLOW_LIST.get(language)) and not excepted and bool(ALLOW_LIST[language].search(wording(element)))
                if cites(cited, element) and have < len(items) and not missing_form:  # that form is reported once, below
                    v.add("potential_issue", "exclusions_incomplete",
                          f"scope {scope.get('id')}: the list {element} has {len(items)} items, but the scope has {len(unless)} "
                          f"`unless` entr{'y' if len(unless) == 1 else 'ies'} and {len(excepted)} `except` provision(s): each listed "
                          "class is one `unless` entry, each listed provision one `except` entry.", ("scopes", i), rule=None, element=element)
                continue
            if any(any(index.within(c, it) for c in entry) for entry in by_entry for it in items):
                missing = [it for it in items if not any(any(index.within(c, it) for c in entry) for entry in by_entry)]
            else:  # no entry cites an item: as many entries as items, at least
                missing = items[len(unless):]
            if missing:
                numbers = ", ".join(str(index.nodes[m].get("number") or m.rsplit("/", 1)[-1]) for m in missing[:24])
                v.add("potential_issue", "exclusions_incomplete",
                      f"scope {scope.get('id')}: the exclusion list {element} has {len(items)} items, {len(missing)} of them "
                      f"({numbers}) are no entry of `unless`: each excluded item is one entry with its own `src`. A missing "
                      "exclusion makes the rules apply to objects the text excludes.", ("scopes", i, "unless"), rule=None, element=element)
        # ── every exclusion is stated: by excluding wording, or (with `except`) by the wording that lets only some provisions apply ──
        allow_wording = ALLOW_LIST.get(language)
        own_texts = [wording(c) for c in sorted(cited) if c in index.nodes]
        allow = bool(allow_wording) and any(allow_wording.search(t) for t in own_texts)
        for j, u in enumerate(unless):
            entry = by_entry[j]
            if not entry or not excluding:
                continue
            around = [str(index.nodes.get(e, {}).get("text") or "") for c in entry for e in [c, *_ancestors(index, c)]]
            stated = any(excluding.search(t) for t in around) or (bool(restricting) and any(restricting.search(t) for t in around))
            if not stated:
                v.add("potential_issue", "exclusion_not_stated",
                      f"scope {scope.get('id')}: exclusion {j + 1} cites {', '.join(sorted(entry)[:3])}, where the text excludes "
                      "nothing: a restriction of applicability the text does not state?", ("scopes", i, "unless", j), rule=None)
        # ── the form of a restricting statement ("nur", "only") ──
        if allow and not excepted:
            v.add("potential_issue", "scope_allow_list_missing",
                  f"scope {scope.get('id')}: the cited wording lets only certain provisions apply, but the scope has no `except`. "
                  "Such a statement governs \"document\" with those provisions in `except` and the class of objects it is about in "
                  "`unless`; otherwise the restriction reaches the wrong requirements.", ("scopes", i), rule=None)
        if (not allow and "when" in scope and "for" not in scope and not excepted
                and class_as_condition(scope, own_texts, language, v.facts, v.entities)):
            v.add("potential_issue", "scope_condition_without_class",
                  f"scope {scope.get('id')} applies only when a condition holds that its wording states as the class of objects "
                  "a restriction is about (\"für … nur …\"). That class is `for` and the restriction `when`: with the class as "
                  "`when`, nothing would apply to any other object.",
                  ("scopes", i, "when"), rule=None)
        if "for" in scope and "when" not in scope and not excepted:
            v.add("potential_issue", "scope_class_without_condition",
                  f"scope {scope.get('id')} names a class of objects (`for`) and no condition that restricts them (`when`): "
                  "`for` X says which objects the scope restricts, and it restricts no other object, so every object outside "
                  "the class stays in scope. A statement that the document applies only to X (\"gilt nur / ausschließlich für "
                  "X\", \"applies only to X\") is `when` X; `for` X stands with the `when` that holds for those objects only.",
                  ("scopes", i, "for"), rule=None)
    _list_items(v, index)
    _conventions(v, legal, language)
    _derogation_wording(v, index)
    _clauses_not_in_logic(v, legal, language)


def _ancestors(index: Index, element: str) -> list[str]:
    out, current = [], index.parent.get(element)
    while current:
        out.append(current)
        current = index.parent.get(current)
    return out


def _list_items(v, index: Index) -> None:
    for rule in v.rules:
        if rule.get("type") != "requirement":
            continue
        own = [s.element for s in sources(rule.get("src")) if s.role == "primary"]
        logic_nodes = {s.element for node, _ in walk({k: rule.get(k) for k in ("when", "require", "exceptions")})
                       if isinstance(node, dict) and "src" in node for s in sources(node["src"])}
        if not logic_nodes:
            continue
        groups: dict[str, list[str]] = {}
        for element in own:
            if (index.nodes.get(element) or {}).get("type") in LIST_TYPES and index.parent.get(element):
                groups.setdefault(index.parent[element], []).append(element)
        for parent, items in groups.items():
            covered = [it for it in items if any(index.within(n, it) or index.within(it, n) for n in logic_nodes)]
            missing = [it for it in items if it not in covered]
            if len(covered) >= 2 and missing:
                v.add("potential_issue", "list_item_not_in_logic",
                      f"the rule cites {len(items)} items of {parent}; its logic states {len(covered)} of them by `src`, but not "
                      f"{', '.join(m.rsplit('/', 1)[-1] for m in missing[:6])}: an item the rule cites and does not state is a "
                      "requirement left out.", ("require",), rule=rule.get("id"), element=missing[0])


def _conventions(v, legal: dict, language: str) -> None:
    from odos.rule_json import fidelity
    if language not in fidelity.CONVENTION:
        return
    wording = fidelity.wording_of(legal)
    read, subjects = set(), set()
    for r in v.rules:
        if r.get("type") not in ("requirement", "definition"):
            continue
        subjects.add(r.get("subject") if r["type"] == "requirement" else None)
        # by a requirement, or by the definition of what a requirement reads, also through a relation or `$item.property`
        read |= read_facts({k: r.get(k) for k in ("when", "require", "exceptions", "means")}, v.rs) - {r.get("defines")}
    owners = {name.split(".", 1)[0] for name in read} | {(v.facts.get(name) or {}).get("items") for name in read} | subjects
    for rule in v.rules:
        if rule.get("type") != "definition" or not isinstance(rule.get("defines"), str):
            continue
        primary = wording.cited(rule, roles=("primary",), introductions=True)
        if not primary or not fidelity._convention(primary, language):
            continue
        name = rule["defines"]
        if (name in read) if "." in name else (name in owners):
            continue
        v.add("potential_issue", "convention_not_applied",
              f"the wording says what is disregarded when something is measured, and {name} defines it, but no rule "
              "reads it: the measurement the requirements check still includes what the text disregards. State in the "
              "requirement whose value is measured that these objects or parts are left out.", ("defines",), rule=rule.get("id"))


# ── a derogation whose wording states the other side of its target's condition ─────────────────────────────────────
_STATED = re.compile(_BOUND.pattern + r"\s*([^\s,;:()]+)?")
_FLIP = {"above": "atmost", "atleast": "below", "atmost": "above", "below": "atleast"}
_OP_SIDE = {">": "above", ">=": "atleast", "<=": "atmost", "<": "below"}


def _quantity(value, unit) -> tuple | None:
    from odos.rule_json import units
    try:
        u = units.parse(unit) if unit else None
    except units.UnknownUnit:
        return None
    number = Fraction(str(value).replace(",", "."))
    return (u.dim, number * Fraction(u.factor) + Fraction(u.offset)) if u else ((), number)


def _stated_sides(text: str) -> list[tuple[str, tuple, str]]:
    """(side, quantity, quote) of every bound the text states; "nicht über 110 °C" is at most 110 °C."""
    out = []
    for m in _STATED.finditer(text):
        word = re.sub(r"\s+", " ", m.group(1).lower())
        side = next((s for s, words in _SIDE.items() if word in words or any(word.startswith(w) for w in words if " " not in w)), None)
        if not side:
            continue
        quote = m.group(0).strip()
        negation = re.search(r"(?i)\b(?:nicht|not|kein\w*|no)\s*$", text[max(0, m.start() - 12):m.start()])
        if negation:
            side = _FLIP[side]
            quote = negation.group(0) + quote
        q = _quantity(m.group(2), m.group(3)) or _quantity(m.group(2), None)
        if q:
            out.append((side, q, quote))
    return out


def _target_sides(when) -> list[tuple[str, tuple, str]]:
    from odos.rule_json.fidelity import conjuncts
    out = []
    for c in conjuncts(when):
        if not isinstance(c, dict) or c.get("op") not in _OP_SIDE or len(c.get("args") or []) != 2:
            continue
        a, b = c["args"]
        if isinstance(a, dict) and "fact" in a and isinstance(b, dict) and "value" in b:
            q = _quantity(b["value"], b.get("unit"))
            if q:
                out.append((_OP_SIDE[c["op"]], q, a["fact"]))
    return out


def opposite_bound(condition: dict, text: str) -> bool:
    """Whether a comparison demands the other side of a bound that the text states ("weniger als 100 m²", at least 100 m²). A
    text whose bound cannot be read is taken to state it."""
    stated = _stated_sides(text)
    return not stated or any(q == quantity and ((side, s) in _OPPOSITE or (s, side) in _OPPOSITE)
                             for side, quantity, _ in _target_sides(condition) for s, q, _ in stated)


def _derogation_wording(v, index: Index) -> None:
    by_id = {r.get("id"): r for r in v.rules}
    reported = {f.get("rule") for f in v.report.findings if f.get("code") == "derogation_never_applies"}
    for resolution in getattr(v.targets, "resolutions", []):
        derogation, target = by_id.get(resolution.derogation), by_id.get(resolution.rule)
        if resolution.status != "resolved" or not derogation or not target or derogation.get("id") in reported or "when" not in target:
            continue
        text = " ".join(str(index.nodes.get(s.element, {}).get("text") or "") for s in sources(derogation.get("src")) if s.role == "primary")
        reading = derogation.get("reading") if isinstance(derogation.get("reading"), dict) else {}
        text += " " + " ".join(q for q in reading.get("conditions") or [] if isinstance(q, str))
        stated = _stated_sides(text)
        for side, quantity, fact in _target_sides(target["when"]):
            hit = next((quote for s, q, quote in stated if q == quantity and ((side, s) in _OPPOSITE or (s, side) in _OPPOSITE)), None)
            if hit:
                v.add("potential_issue", "derogation_never_applies",
                      f"the derogation's wording states {hit!r}, but its target {target.get('id')} applies only when {fact} is "
                      f"{side.replace('atleast', 'at least').replace('atmost', 'at most')} that value: the objects the derogation "
                      "names are never covered by its target, so it changes nothing. Target the rule that covers them, or write the "
                      "provision as a requirement of its own.", ("target",), rule=derogation.get("id"))
                break


# ── a normative clause of a cited sentence that no record holds ─────────────────────────────────────────────────────
_CLAUSE_MODAL = {"de": re.compile(r"(?i)\b(?:darf|dürfen|muss|müssen|soll|sollen|unzulässig|verboten)\b"),
                 "en": re.compile(r"(?i)\b(?:shall|must|may)\b")}
_CLAUSE_OWNERS = ("requirement", "derogation")
_WORD = re.compile(r"[A-Za-zÄÖÜäöüß]{6,}")


def _clauses_not_in_logic(v, legal: dict, language: str) -> None:
    from odos.rule_json.fidelity import Wording
    modal = _CLAUSE_MODAL.get(language)
    if not modal:
        return
    wording = Wording(legal)
    citing: dict[str, list[dict]] = {}
    owned: set[str] = set()  # sentences a requirement or derogation cites as its wording (lists of definitions or exclusions are not)
    for record in v.rules:
        for node, _ in walk(record):
            if isinstance(node, dict) and "src" in node:
                for src in sources(node["src"]):
                    if src.sentence:
                        citing.setdefault(src.sentence, []).append(record)
                        if record.get("type") in _CLAUSE_OWNERS and src.role == "primary":
                            owned.add(src.sentence)
    for sentence, records in citing.items():
        if sentence not in owned:
            continue
        text = wording.sentences.get(sentence) or ""
        clauses = [c.strip() for c in text.split(";")]
        if len(clauses) < 2:
            continue
        held = " ".join(_record_words(r) for r in records).lower()
        for clause in clauses[1:]:
            words = {w.lower() for w in _WORD.findall(clause)}
            if not words or not modal.search(clause):
                continue
            if len([w for w in words if w in held]) / len(words) < 0.5:
                first = next((r for r in records if r.get("type") in _CLAUSE_OWNERS), records[0])
                v.add("potential_issue", "clause_not_in_logic",
                      f"the cited sentence {sentence} has a further normative clause that no record citing it holds "
                      f"({clause[:140]!r}): a requirement may be missing. Write it as a rule (or as part of this one), or "
                      "confirm in review that it states nothing new.", ("src",), rule=first.get("id"))


def _record_words(record: dict) -> str:
    """The words a record states: its text, reading and logic (not its review notes, which may quote what is missing)."""
    out = [record["text"]] if isinstance(record.get("text"), str) else []
    for node, _ in walk({k: record.get(k) for k in ("reading", "when", "require", "forbid", "exceptions", "unless", "means",
                                                   "defines", "effect", "values") if k in record}):
        if isinstance(node, dict):
            for key in ("text", "unresolved", "action", "evidence", "judgement", "modal", "label"):
                if isinstance(node.get(key), str):
                    out.append(node[key])
            for key in ("conditions", "exceptions"):
                out += [q for q in node.get(key) or [] if isinstance(q, str)] if isinstance(node.get(key), list) else []
    return " ".join(out)
