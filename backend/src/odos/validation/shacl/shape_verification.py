"""Does a generated shape say the same as its rule?

The model that wrote a shape cannot answer that, and neither can a second model that agrees with it. So the shape is compared with something that
is not a model: the logic of the Rule JSON itself, evaluated by `rule_reading`.

1. **A blind reading of the data.** A separate request asks only where the twin records each fact of the rule. It sees the rule and the catalogue, not
   the shape, its analysis or the examples. The answer is a list of paths. It contains no limit, operator, condition or exception: those come from
   the Rule JSON. Units come from the twin. If the twin records a fact only in part, the answer gives a pair of values in which they differ. The program
   derives from it in which direction the data is still conclusive (`usable_reading`). Differences that the model claims are judged by a request of their own.
2. **Every object of the twin.** For each one, shape and rule must not contradict each other.
3. **Changed twins.** Objects of the twin are changed one or two values at a time: exactly at a limit and just beside it, true and false, linked and recorded
   as not linked, stated and missing. The changes are searched so that every condition, exception and comparison of the rule decides the result
   at least once. Data that only the shape reads is changed too: it must make no difference. A rule that the twin can only decide one way is tested at the
   point where a recorded value crosses the limit: the shape has to tell a certain violation from a case that stays open.
4. **The independent examples** (`shape_examples`), written from the text of the rule, must agree with its logic. This finds a Rule JSON that says something else
   than its text. An example can be wrong as well: one that disagrees is judged again without saying what it was compared with, and left out only if this
   judgement decides it the other way and enough other examples confirm the rule.

One contradiction is enough to leave the shape unverified, and so is a condition that no test could decide. The reading can be looked at again, but only
because of its own form or its own doubts. It never learns anything about shape, examples or results: a reading corrected until both agree would prove nothing.

What this cannot find: a property that both readings, independently of each other, take for the wrong fact, and a Rule JSON whose error the shape and the
examples share. The reading is therefore part of the report (`facts`).

A verified shape gives no verdict by itself. `shacl_executor` compares it with the rule again on every run, object by object.
"""

from __future__ import annotations

import itertools
import json
import logging
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from datetime import date, timedelta
from fractions import Fraction
from typing import Any

import pyshacl
from rdflib import BNode, Graph, Literal, RDF, URIRef, XSD

from odos.validation.shacl.completeness import link_properties
from odos.validation.shacl.isolated import run_isolated
from odos.validation.shacl.query_checks import shape_properties
from odos.validation.shacl.rule_reading import (
    FULFILLED, NOT_APPLICABLE, NOT_VIOLATED, POSSIBLY_VIOLATED, UNKNOWN, VIOLATED, NotReadable, RuleReading, Step, Trace, TwinData, facts_of,
)
from odos.validation.shacl.shacl_executor import find_shape_targets
from odos.validation.shacl.shape_examples import Example, example_graph
from odos.validation.shacl.shape_safety import SH
from odos.validation.shacl.sparql_semantics import _exact, with_exact_numbers
from odos.validation.shacl.twin_catalog import TwinCatalog
from odos.validation.shared.models import FactReading
from odos.validation.shared.twin_indexer import TwinGraph, recorded_empty

VERIFIER = "3"
"""Raise it when the comparison changes: shapes verified by an older version are then written and checked again."""
TIME_LIMIT_S = 90.0
_MAX_STATES = 1200
"""Changed twins per class of objects that are evaluated with the rule (cheap)."""
_MAX_TESTS = 100
"""Changed twins per class of objects that are evaluated with the shape as well."""
_BASES = 3
_BAD, _GOOD = (VIOLATED, POSSIBLY_VIOLATED), (FULFILLED, NOT_APPLICABLE, NOT_VIOLATED)

READING_SYSTEM_PROMPT = """\
You say where an RDF digital twin records the facts that ONE legal rule needs. You get the rule as JSON, the list of its facts, and a catalogue of the whole twin. A program evaluates the logic of the rule itself (limits, conditions, exceptions, negation) with your answer, so give only the place of the data and never the result of the rule.

Answer with one JSON object and nothing else:
{
 "objects": [{"class": "ex:Door", "where": "[ex:external=true]", "why": "a few words"}],
 "unsure": ["ex:Hatch"],
 "facts": {"<name from the list>": {"says": "what the properties literally record", "twin": <expression> | null, "check": "...", "counterexample": "...", "pair": [<expression>, <fact>] | null, "opposite": "...", "meaning": "same" | "one-sided" | "similar" | "absent"}}
}

objects: every class whose objects the rule is about (its `subject`), all kinds of them. "where" only if a value of the object decides whether it is one; leave it out otherwise. The paths of all facts start at these objects, so choose the class the facts belong to. "unsure": classes of which the twin leaves open whether the rule is about them. Name a class only once, and none that the rule is clearly not about.

facts: one entry for every name of the list. Expressions:
- {"path": "ex:frame/ex:width_mm"}: the value at the end of a path of properties. "^ex:doors" follows a link backwards, "." is the object itself. A filter in brackets keeps only some nodes: "ex:lamps[ex:kind=\\"emergency\\"]", "ex:parts[a=ex:Lock]", "ex:doors[ex:lock/ex:electric=true]", "ex:levels[ex:name in [\\"U1\\", \\"U2\\"]]". For name/value nodes: "ex:has[ex:name=\\"Weight\\"]/ex:value".
- {"stated": "ex:label"}: is something stated at the end of this path (a text that is not empty, a number, a linked object)? For facts of the kind "X is given".
- {"op": "==" | "!=" | "<" | "<=" | ">" | ">=" | "+" | "-" | "*" | "/" | "min" | "max" | "and" | "or" | "not", "args": [expressions, numbers, texts or true/false]}. A number with a unit: {"value": 3, "unit": "m"}. Dates are texts "2025-01-31".
- {"op": "in", "args": [expression, ["a", "b"]]}
- {"op": "all" | "any" | "none" | "count" | "sum" | "min" | "max", "over": "path", "args": [expression]}: over the linked objects at the end of the path; the paths in args start at each of them. "count" needs no args.
- {"cases": [{"when": condition, "then": expression}], "else": expression}
- {"at_least": expression, "at_most": expression}: a number of which the twin records only that it lies between two others.
- {"not_recorded": "what"}: a condition that the twin does not record, inside of "and" and "or".
- {"excluded_by": condition}: a fact that the twin does not record, but that is certainly false wherever this recorded condition is true.
"use" says what a fact needs: "objects" a plain {"path": ...} to the linked objects (the program counts them), "condition" an expression that is true or false, "value" one that gives the number or text. A fact named "x[].y" is about one object of the collection x: its paths start there.

Units: write no conversion. The program knows the unit of every property (from its name or a unit stated beside it) and converts.

check: look for a counterexample here, in a few words: one concrete situation in which the expression has its answer and the fact is nevertheless another one. The recorded values are taken as true and up to date, and the parts marked as not_recorded as unknown, so none of these is a counterexample: a value or link missing for some objects (a program takes it as unknown, not as false, unless the twin states that there is none), a doubt about the data, another wording, that the value was negated, compared, counted or calculated, that it is recorded at a linked object, that a legal text sets further requirements for the same thing.
counterexample: the one that holds, in a few words. "" if none does; never write here why there is none.
pair: this counterexample as two plain values, first the answer of the expression, then the fact: [52, 60] or [true, false]. null without a counterexample.
opposite: a counterexample in which the difference goes the other way: [52, 40], or [false, true]. "" if there can be none.
meaning: how the expression and the fact are related.
- "same": no counterexample holds.
- "one-sided": there is a counterexample, but none the other way, because what is not recorded can only add to the number, or only reduce it; or because the condition is certainly false without the expression, or certainly true with it. A program then uses the side that is certain. Examples: the length of a part of a way is recorded, the fact is the whole way. A door is there, the fact is a door that can be locked.
- "similar": there are counterexamples both ways: another quantity (the level of a floor instead of a height above ground), a neighbouring duty, a planned instead of an actual value, a state that merely makes the fact likely.
- "absent": the twin records nothing of it; "twin" is null then.
Read every property literally, by its name, its values and its place in the twin. A legal category (for example a kind of room or machine) is recorded if classes or values decide it for each object.

Facts that the twin rules out: a condition is often settled although the twin does not record it. "Is in a hotel with more than 60 beds" is not recorded in a twin of an office, but it is certainly false there: {"excluded_by": {"op": "==", "args": [{"path": "ex:building/ex:use"}, "office"]}}, meaning "same". Write so whenever a recorded class, use, kind or value makes a condition impossible for an object, also for collections: the hotels a room belongs to, {"excluded_by": ...}, are none in an office. A class rules out as well: {"excluded_by": {"stated": "ex:building[a=ex:Office]"}}. It has to be impossible, not just unlikely or unknown. If some objects could still have the fact, prefer {"op": "and", "args": [recorded part, {"not_recorded": "the rest"}]}."""


REVIEW_PROMPT = """\
Look at your answer once more before a program uses it. Both can be wrong: a meaning that promises too much, and a "similar" with a counterexample that does not hold. Go through every fact and every class.

1. Read again what the text of the rule asks to know for this fact, no more and no less. Its definitions count.
2. Test the counterexample, or look for one if you gave none. It holds only if all of this is true: every recorded value is exactly right, up to date and means what its name, its values and its place in the twin say; the situation can occur with what this twin records; the fact is then really another one, so that the rule could come to another result. It does not hold if it only says that something might be broken, unsuitable, badly made, measured differently or recorded wrongly, that a thing of the recorded kind might not be one, that details are not recorded which the rule does not ask for, or that further things could exist which the twin does not mention, although it records things of this kind.
3. If the difference is real, look for an expression without it: another property, a calculation (a level minus another level), a linked object, a filter, all parts instead of one. Then the meaning is "same".
4. If no counterexample holds, the meaning is "same", even if the property has another name. Only if a real difference remains, write it as a "pair" and look for an "opposite", a real one by the same test. Without one the meaning is "one-sided", with one it is "similar".
5. For a condition that is not recorded: is it certainly false wherever a recorded class, use, kind or value is given ("excluded_by")? Is a part of it recorded ("and" with "not_recorded")?
6. If you had overlooked a difference, correct the meaning. "same" goes only with an empty "counterexample".
7. "where" and "unsure": a filter must state exactly what the rule says about its subject, not what it requires of it or a condition that is a fact of its own. An object that lacks what the rule requires is still an object of the rule.
<<problems>>
Answer with the complete JSON object in the same form, with all facts, and nothing else."""

CONDITIONS_SYSTEM_PROMPT = """\
A program evaluates ONE legal rule with the facts listed below. Somebody else read the same rule and noted things that an automatic check of a digital twin leaves open. Say for each note how it relates to the evaluation. Compare what the texts mean, nothing else.

- "covered": the note is about a circumstance (a condition, an exception or a quantity) that one or more of the listed facts state completely, so the evaluation asks for it itself. Name these facts. It is not covered if the note goes further than the facts, or if they are merely related.
- "requirement": the note is a further demand that the rule makes on the object, in addition to what the facts ask. An object that breaks the facts breaks the rule, whether it meets this demand or not. Also a note that the rule covers further objects of another kind: nothing is open about the listed ones then.
- "open": everything else, above all a circumstance in which the rule does not apply, or an exception, that no fact states. In doubt "open".

Answer with one JSON object and nothing else: {"notes": [{"note": n, "relation": "covered" | "requirement" | "open", "facts": ["names from the list"], "why": "a few words"}]}"""

JUDGE_SYSTEM_PROMPT = """\
You get the text of ONE legal rule and small numbered cases. Each case is a piece of data (RDF Turtle) about a named object. Decide for each case from the text of the rule whether the object, or the thing it is a part of, breaks the rule.
The data is right and complete: a thing that is not linked does not exist, and `()` means "none". A value that is absent is unknown. Read every property literally by its name and value. Take each number, unit and date from the data and write the comparison down before you decide: which value must be at least, at most, before or after which other one.
Answer with one JSON object and nothing else: {"cases": [{"case": n, "steps": "what the rule demands of this object, the values, the comparison", "result": "violation" | "no violation" | "open"}]}
"violation": the data shows that the rule applies and is broken. "no violation": the rule is kept, or it does not apply. "open": a value or a condition that decides is not in the data."""


DIFFERENCES_SYSTEM_PROMPT = """\
You get ONE legal rule and some facts that it asks for. For each fact somebody named the place where a digital twin records it, and cases in which the answer of the twin and the fact are said to differ. Decide for each case whether it is a real difference.
Take as certain: every value and link that the twin records is exactly right and up to date, and every property and class means what its name, its values and its place say. The text of the rule and the description of the fact say what the fact asks, no more.
- "real": with everything recorded being right, the fact can still be another one, because the properties say something else than the fact, or less: another quantity or another reference point, only a part of the whole, a state that is needed but not enough, a further condition that the fact itself names.
- "wrong data": the case needs a recorded value to be wrong or to mean something else than it says ("17 is recorded, but it was 15", "recorded as reachable, but nobody can reach it"), a recorded thing that is no proper one, or a thing that is there although the twin, which records such things, says that there is none.
- "gap": a value or a link is merely missing in the twin.
- "not asked": the case is about something that neither the rule nor the description of the fact asks for: quality, durability, another rule.
Answer with one JSON object and nothing else: {"cases": [{"case": n, "why": "what is recorded, what the fact asks, whether they can differ if the record is right", "result": "real" | "wrong data" | "gap" | "not asked"}]}"""


def claimed_differences(answer: dict[str, Any]) -> list[tuple[str, str]]:
    """The cases in a reading in which the twin and a fact are said to differ: the name of the fact, and "counterexample" or "opposite"."""
    return [(name, side) for name, f in (answer.get("facts") or {}).items() if isinstance(f, dict) and f.get("twin") is not None
            for side in ("counterexample", "opposite") if str(f.get(side) or "").strip()]


def differences_request(rule: dict[str, Any], definitions: list[str], answer: dict[str, Any], cases: list[tuple[str, str]]) -> str:
    """The question whether they can happen. It shows neither the shape nor what follows from the answer."""
    known = (rule.get("_v3Context") or {}).get("facts") or {}
    names = {f.key: f.name for f in facts_of(rule)}
    rows = []
    for name in dict.fromkeys(name for name, _ in cases):
        found, stated = answer["facts"][name], known.get(names.get(name, name))
        rows.append(json.dumps({
            "fact": name, **{k: stated[k] for k in ("label", "description", "unit") if isinstance(stated, dict) and stated.get(k)},
            "recorded as": found.get("says"), "place": found["twin"],
            "cases": [{"case": n, "text": found[side]} for n, (other, side) in enumerate(cases, 1) if other == name]}, ensure_ascii=False))
    return "The rule:\n" + "\n".join(dict.fromkeys(_texts_of(rule) + definitions)) + "\n\nThe facts:\n" + "\n".join(rows)


def without_refuted(answer: dict[str, Any], cases: list[tuple[str, str]], judged: dict[str, Any]) -> dict[str, Any]:
    """The reading without the differences that cannot happen. What is left decides the meaning: no difference, one in a single direction, or both."""
    results = {row.get("case"): row.get("result") for row in judged.get("cases") or [] if isinstance(row, dict)}
    refuted = {case for n, case in enumerate(cases, 1) if results.get(n) in ("wrong data", "gap", "not asked")}
    facts = dict(answer["facts"])
    for name in {name for name, _ in refuted}:
        found = facts[name]
        first, other = (("" if (name, side) in refuted else str(found.get(side) or "").strip()) for side in ("counterexample", "opposite"))
        pair = found.get("pair")
        if not first and other:  # only the difference in the other direction is left
            pair = [pair[1], pair[0]] if isinstance(pair, list) and len(pair) == 2 else None
        facts[name] = {**found, "counterexample": first or other, "opposite": other if first else "", "pair": pair if first or other else None,
                       "meaning": "similar" if first and other else "one-sided" if first or other else "same"}
    return {**answer, "facts": facts}


def _texts_of(rule: dict[str, Any]) -> list[str]:
    return [str(rule.get("text") or rule.get("title") or ""), *(str(e.get("text")) for e in rule.get("exceptions") or [] if e.get("text"))]


def review_request(problem: str = "") -> str:
    """The request to look at the reading again. `problem`: why a program could not use the first answer."""
    return REVIEW_PROMPT.replace("<<problems>>", f"\nA program could not use your answer: {problem}\n" if problem else "")


def needs_review(answer: dict[str, Any]) -> bool:
    """Does something in the reading leave the rule open, or decide by a filter which objects it is about?"""
    found, objects = answer.get("facts"), answer.get("objects")
    return (not isinstance(found, dict) or not all(_is_recorded(f) and f["meaning"] == "same" for f in found.values())
            or not isinstance(objects, list) or any(not isinstance(o, dict) or o.get("where") for o in objects))


def conditions_request(rule: dict[str, Any], notes: list[str]) -> str:
    """The question whether the logic of the rule already asks for what the writer of the shape noted as open."""
    known = (rule.get("_v3Context") or {}).get("facts") or {}
    facts = [{"name": f.key, **{k: known[f.name][k] for k in ("label", "description") if isinstance(known.get(f.name), dict) and known[f.name].get(k)}} for f in facts_of(rule)]
    logic = {k: rule[k] for k in ("text", "when", "require", "exceptions") if rule.get(k) is not None}
    listed = [{"note": n, "text": note} for n, note in enumerate(notes, 1)]
    return "\n\n".join(f"{title}:\n{json.dumps(value, ensure_ascii=False)}" for title, value in (("The rule", logic), ("The facts", facts), ("The notes", listed)))


def read_conditions(answer: dict[str, Any], rule: dict[str, Any], notes: list[str]) -> dict[str, str]:
    """The notes that do not leave a violation open: "covered" by the logic of the rule, or a further "requirement"."""
    names, found = {f.key for f in facts_of(rule)}, {}
    for row in answer.get("notes") or []:
        if not isinstance(row, dict) or not isinstance(row.get("note"), int) or not 0 < row["note"] <= len(notes):
            continue
        facts = row.get("facts")
        if row.get("relation") == "covered" and isinstance(facts, list) and facts and set(map(str, facts)) <= names or row.get("relation") == "requirement":
            found[notes[row["note"] - 1]] = str(row["relation"])
    return found


def judge_request(rule: dict[str, Any], definitions: list[str], examples: list[Example]) -> str:
    """Asks for the result of examples without saying what anybody expects, and without the formal logic: only the text of the rule counts."""
    cases = "\n\n".join(f"Case {e.number}, object {e.object}:\n{e.turtle}" for e in examples)
    return "The rule:\n" + "\n".join(dict.fromkeys(_texts_of(rule) + definitions)) + "\n\n" + cases


def unreliable(examples: list[Example], answer: dict[str, Any]) -> set[int]:
    """The examples whose result a second, independent reading of the same case does not share: "violation" against "no violation". They
    prove nothing, neither for a shape nor against it."""
    sides = {"violation": "violation", "possible violation": "violation", "no violation": "no violation"}
    judged = {row.get("case"): sides.get(str(row.get("result"))) for row in answer.get("cases") or [] if isinstance(row, dict)}
    return {e.number for e in examples if judged.get(e.number) is not None and sides.get(e.expected) is not None and judged[e.number] != sides[e.expected]}


def reading_request(rule_text: str, rule: dict[str, Any]) -> str:
    """The question about the facts of a rule. Raises `NotReadable` if its logic cannot be evaluated."""
    known = (rule.get("_v3Context") or {}).get("facts") or {}
    rows = []
    for fact in facts_of(rule):
        stated: dict[str, Any] = known.get(fact.name) or next((v for k, v in known.items() if k.partition(".")[2] == fact.name.partition(".")[2]), {})
        rows.append({"name": fact.key, "use": fact.use, **{k: stated[k] for k in ("label", "description", "unit") if stated.get(k)}})
    return f"{rule_text}\n\nThe facts it needs:\n\n{json.dumps(rows, ensure_ascii=False, separators=(',', ':'))}"


def usable_reading(answer: dict[str, Any], rule: dict[str, Any] | None = None) -> dict[str, Any]:
    """The binding in the answer of the model. A fact of which the twin records only one side (a bound, a condition it needs) keeps the other side open. One that
    it records only similarly counts as not recorded. `rule`: says what each fact is used for, because only a number has a bound. Raises `ValueError` if a part of the
    answer cannot be read: a class that is silently left out would not be missed later."""
    facts, objects, unsure = answer.get("facts"), answer.get("objects") or [], answer.get("unsure") or []
    if not isinstance(facts, dict):
        raise ValueError("it does not say where the facts are recorded")
    if not isinstance(objects, list) or not all(isinstance(o, dict) and isinstance(o.get("class"), str) and isinstance(o.get("where") or "", str) for o in objects):
        raise ValueError("the classes the rule is about cannot be read")
    if not isinstance(unsure, list) or not all(isinstance(c, str) for c in unsure):
        raise ValueError("the classes it is unsure about cannot be read")
    uses = {f.key: f.use for f in facts_of(rule)} if rule else {}
    return {"objects": [{"class": o["class"], "where": o.get("where") or ""} for o in objects], "unsure": unsure,
            "facts": {name: _expression(found, uses.get(name)) for name, found in facts.items()}}


ANY_USE = ""


def _side(found: dict[str, Any]) -> tuple[str, Callable[[Any], dict[str, Any]]] | None:
    """What a fact that is recorded on one side is used for, and what the twin says about it. The direction comes from the two values of the
    counterexample: asked for a word such as "at least", a model that means the right thing often names the wrong one."""
    pair = found.get("pair")
    if str(found.get("opposite") or "").strip() or not isinstance(pair, list) or len(pair) != 2 or pair[0] == pair[1]:
        return None
    here, there = pair
    if here is None:
        return ANY_USE, lambda e: e  # an example without an answer of the expression: a gap in the data, which stays unknown anyway
    if isinstance(here, bool) and isinstance(there, bool):
        if here:
            return "condition", lambda e: {"op": "and", "args": [e, {"not_recorded": "what the fact asks beyond this"}]}
        return "condition", lambda e: {"op": "or", "args": [e, {"not_recorded": "the other cases of the fact"}]}
    if any(isinstance(v, bool) or not isinstance(v, (int, float)) for v in pair):
        return None
    return "value", lambda e: {"at_least" if there > here else "at_most": e}


def _expression(found: Any, use: str | None) -> Any:
    """What a program may conclude from the place that the model names for a fact."""
    if not _is_recorded(found):
        return None
    if found["meaning"] == "same":
        return found["twin"]
    side = _side(found)
    return None if side is None or use is not None and side[0] not in (use, ANY_USE) else side[1](found["twin"])


def _is_recorded(found: Any) -> bool:
    """Does the twin record this fact, or one side of it? Not if the answer contradicts itself."""
    return (isinstance(found, dict) and found.get("twin") is not None
            and (found.get("meaning") == "same" and not str(found.get("counterexample") or "").strip()
                 or found.get("meaning") == "one-sided" and _side(found) is not None))


def contradictory_facts(answer: dict[str, Any]) -> str:
    """The facts for which an answer says two things at once, in words for its author; empty if there are none."""
    found = [name for name, f in (answer.get("facts") or {}).items() if isinstance(f, dict) and f.get("twin") is not None
             and (f.get("meaning") in ("same", "one-sided") and not _is_recorded(f) or f.get("meaning") == "similar" and not str(f.get("opposite") or "").strip())]
    return "" if not found else (
        f'For {", ".join(found)}: "same" needs an empty "counterexample" (reasons belong in "check"), "one-sided" needs a "pair" of two different values and an '
        'empty "opposite", and "similar" needs an "opposite" that holds.')


def facts_read(answer: dict[str, Any]) -> list[FactReading]:
    """The reading in words, for people."""
    rows = [(str(name), found) for name, found in (answer.get("facts") or {}).items() if isinstance(found, dict)]
    return [FactReading(fact=name, records=str(f.get("says") or ""), recorded=_is_recorded(f),
                        difference=str(f.get("counterexample") or "") if f.get("meaning") != "absent" else "") for name, f in rows]


@dataclass
class Verification:
    """`verified`: the shape agreed with the rule in every test. `reasons`: why not. `classes`: the classes of objects this was shown for."""

    verified: bool = False
    reasons: list[str] = field(default_factory=list)
    classes: list[str] = field(default_factory=list)
    tests: int = 0
    violations: int = 0


def verify_shape(shacl_turtle: str, rule: dict[str, Any], binding: dict[str, Any], catalog: TwinCatalog, twin: Graph,
                 examples: list[Example]) -> Verification:
    """Compares a shape with its rule (see the module text), in a process of its own with a time limit."""
    payload = {
        "data": twin.serialize(format="nt"), "empty": [[str(s), str(p)] for s, p in recorded_empty(twin) if isinstance(s, URIRef)], "shape": shacl_turtle, "rule": rule, "binding": binding, "prefixes": catalog.prefixes, "terms": sorted(catalog.terms),
        "examples": [{"about": e.about, "object": e.object, "expected": e.expected, "turtle": e.turtle} for e in examples]}
    try:
        return Verification(**run_isolated(_verify, payload, TIME_LIMIT_S))
    except (TimeoutError, RuntimeError) as exc:
        return Verification(reasons=[f"The comparison of shape and rule did not finish: {exc}"])


def expected_results(rule: dict[str, Any], binding: dict[str, Any], prefixes: dict[str, str], classes: Iterable[str], twin: Graph) -> dict[str, str]:
    """The result of the rule for every object it may be about, without the shape. Raises only `NotReadable`."""
    try:
        reading = RuleReading(rule, binding, TwinData(twin, prefixes))
        shown = {URIRef(c) for c in classes}
        found = {str(n): reading.outcome(n) if shown & reading.twin.kinds(n) else UNKNOWN for n in reading.subjects()}
        return {**found, **{str(n): UNKNOWN for n in reading.unsure_objects() | reading.overlooked_objects()}}
    except (LookupError, TypeError, ValueError, AttributeError, ArithmeticError, RecursionError) as exc:
        raise NotReadable(f"{type(exc).__name__}: {exc}") from exc


# ── the comparison (runs in a process of its own) ────────────────────────────────────────────────────────────────────

def _verify(payload: dict[str, Any]) -> dict[str, Any]:
    logging.disable(logging.CRITICAL)
    result = Verification()
    try:
        _Comparison(payload, result).run()
    except NotReadable as exc:
        result.reasons.append(f"The rule could not be evaluated on the twin: {exc}.")
    result.verified = not result.reasons
    return vars(result)


Change = tuple[str, Any, Any, Any]
"""("value", object, property, literal or None) or ("link", object, property, object or None): what an object has instead. A value
of None is missing, a link of None is recorded as empty."""


@dataclass
class _State:
    node: Any
    changes: tuple[Change, ...]
    outcome: str
    trace: Trace

    @property
    def key(self) -> tuple[Any, frozenset[Change]]:
        return self.node, frozenset(self.changes)


class _Comparison:
    def __init__(self, payload: dict[str, Any], result: Verification) -> None:
        self.result = result
        self.payload = payload
        data = TwinGraph()
        data.parse(data=payload["data"], format="nt")
        data.recorded_empty = {(URIRef(s), URIRef(p)) for s, p in payload["empty"]}
        self.graph = with_exact_numbers(data)
        self.shape = with_exact_numbers(Graph().parse(data=payload["shape"], format="turtle"))
        self.links = link_properties(self.graph)
        self.stated_empty = {p for _, p in data.recorded_empty}
        self.targets = set(find_shape_targets(self.graph, self.shape))
        self.twin = TwinData(self.graph, payload["prefixes"])
        self.numbers = self._kinds_of_numbers()
        self.reading = RuleReading(payload["rule"], payload["binding"], self.twin)
        self.atoms, self.later_cases = _conditions(payload["rule"])
        self.toggled: dict[int, set[bool | None]] = {}
        self.skipped: set[int] = set()
        self.decisive: set[int] = set()
        self.tested: set[int] = set()
        self.one_sided: set[int] = set()
        self.not_told_apart: set[int] = set()

    def run(self) -> None:
        self._check_terms()
        if self.result.reasons:
            return
        self._real_objects()
        for cls in self.reading.classes():
            if self.result.reasons:
                return
            if not self._left_out_for_good(cls):
                self._changed_objects(cls)
        self._examples()
        if not self.result.reasons:
            self._coverage()

    def _fail(self, reason: str) -> None:
        if reason not in self.result.reasons:
            self.result.reasons.append(reason)

    def _check_terms(self) -> None:
        for problem in _unknown_to_twin(self.reading, self.payload["binding"], set(self.payload["terms"])):
            self._fail(problem)

    # -- the twin as it is ----------------------------------------------------------------------------------------------

    def _reported(self, nodes: list[Any] | None = None) -> set[Any]:
        """The objects that the shape reports."""
        _, report, text = pyshacl.validate(self.graph, shacl_graph=self.shape, inference="none", advanced=True, focus_nodes=nodes)
        if not isinstance(report, Graph):
            raise NotReadable(f"the shape failed on a changed twin: {text}")
        return set(report.objects(None, SH.focusNode))

    def _real_objects(self) -> None:
        reported = self._reported()
        subjects = list(self.reading.subjects())
        for node in subjects:
            self._compare(self.reading.outcome(node), node in reported, node, ())
        for node in sorted(reported - set(subjects) - self.reading.unsure_objects(), key=str)[:1]:
            self._fail(f"The shape reports a violation for {_name(node)}, but by the reading of the twin the rule is not about such objects.")

    def _left_out_for_good(self, cls: Any) -> bool:
        """Does the shape not target the objects of a class, and the rule not apply to any of them? A shape may leave out power tools if all of them are
        hand-held. Nothing is shown for this class then, so later its objects stay open: an exception that ends is not missed."""
        nodes = list(self.twin.of_class(cls))
        return not self.targets & {str(n) for n in nodes} and all(self.reading.outcome(n) == NOT_APPLICABLE for n in nodes)

    def _compare(self, expected: str, reported: bool, node: Any, changes: tuple[Change, ...]) -> bool:
        """Compares one result. True if it shows something about the shape: what the rule leaves open, no shape can get wrong, because it stays
        undecided, and a shape may leave a violation open that an exception might excuse."""
        if expected == UNKNOWN or (expected == POSSIBLY_VIOLATED and not reported):
            return False
        if (expected in _BAD) != reported and self._invisible(changes, reported):
            return False
        self.result.tests += 1
        self.result.violations += expected in _BAD
        if (expected in _BAD) != reported:
            self._contradiction(expected, reported, node, changes)
        return True

    def _invisible(self, changes: tuple[Change, ...], reported: bool) -> bool:
        """Can a right shape give another result than the rule because of what was taken away? A shape has to be silent about an object with a missing value,
        also if another value breaks the rule already. And RDF does not show it a link that is recorded as empty: for a relation of which the twin
        never says so, nobody had a reason to think of that case. Neither can lead to a verdict: with real data, a contradiction withholds it.
        An object from which nothing was taken away is no excuse: a shape that reads something nobody records would be silent about all of them."""
        missing = any(kind == "value" and new is None for kind, _, _, new in changes)
        return missing and not reported or any(kind == "link" and new is None and predicate not in self.stated_empty for kind, _, predicate, new in changes)

    def _contradiction(self, expected: str, reported: bool, node: Any, changes: tuple[Change, ...]) -> None:
        where = f"{_name(node)}" + (f" with {', '.join(_describe(c) for c in changes)}" if changes else "")
        says = {VIOLATED: "is violated", POSSIBLY_VIOLATED: "may be violated", FULFILLED: "is fulfilled", NOT_APPLICABLE: "does not apply",
                NOT_VIOLATED: "is not violated"}[expected]
        self._fail(f"For {where} the rule {says}, but the shape reports {'a' if reported else 'no'} violation.")

    # -- changed twins --------------------------------------------------------------------------------------------------

    def _changed_objects(self, cls: Any) -> None:
        states = self._explore(self._bases(cls), cls)
        chosen, pairs = self._choose(states)
        edges = self._edges(states, chosen)
        shown: dict[int, bool] = {}
        reports: dict[int, bool] = {}
        possible: dict[Any, dict[bool, _State]] = {}
        for state in chosen:
            undo = self._apply(state.changes)
            try:
                reported = reports[id(state)] = state.node in self._reported([state.node])
                if state.outcome == POSSIBLY_VIOLATED:
                    excused = frozenset(c for c in state.changes if c[1:3] not in state.trace.required_reads or c[3] is None)
                    possible.setdefault((state.node, excused), {})[reported] = state
                if self._compare(state.outcome, reported, state.node, state.changes):
                    shown[id(state)] = state.outcome in _BAD
            finally:
                undo()
            if self.result.reasons:
                return
        for found in possible.values():
            if len(found) == 2:  # the same object with the same data about exceptions and the same gaps: they cannot be the reason for the silence
                self._contradiction(POSSIBLY_VIOLATED, False, found[False].node, found[False].changes)
                return
        for one, other, conditions in pairs:
            if id(one) in shown and id(other) in shown:
                self.tested |= conditions
        if len(set(shown.values())) == 2:
            self.result.classes.append(str(cls))
            self._unrelated_data(chosen)
        told = [(decided, found, reports[id(decided)] != reports[id(other)]) for decided, other, found in edges if id(decided) in shown]
        # one pair that the shape does not tell apart is enough: its limit may be off by one step
        alike = {a for _, found, differs in told if not differs for a in found}
        proved = {a for _, found, differs in told if differs for a in found} - alike
        self.one_sided |= proved
        self.not_told_apart |= alike
        if len(set(shown.values())) < 2 and told and {a for *_, found in edges for a in found} == proved and any(
                decided.outcome != NOT_APPLICABLE for decided, *_ in told):  # that a rule does not apply says nothing about its requirement
            self.result.classes.append(str(cls))
            self._unrelated_data(chosen)

    def _bases(self, cls: Any) -> list[_State]:
        """A few objects of the class that differ in their result and have most of the data."""
        found = []
        for node in self.twin.of_class(cls):
            outcome = self.reading.outcome(node)
            found.append(_State(node, (), outcome, self.twin.trace))
        found.sort(key=lambda s: -len(s.trace.reads))
        first = list({s.outcome: s for s in reversed(found)}.values())
        return [*first, *(s for s in found if s not in first)][:max(_BASES, len(first))]

    def _explore(self, bases: list[_State], cls: Any) -> list[_State]:
        """The objects with up to three changes, evaluated with the rule only."""
        states, seen = list(bases), {s.key for s in bases}
        level = list(bases)
        for _ in range(3):
            following: list[_State] = []
            for state in level:
                for change in self._possible_changes(state):
                    key = (state.node, frozenset({*state.changes, change}))
                    if len(states) >= _MAX_STATES or key in seen or any(change[:3] == c[:3] for c in state.changes):
                        continue
                    seen.add(key)
                    child = self._evaluated(state, change)
                    states.append(child)
                    following.append(child)
            # the states that came close to a decision first
            level = sorted(following, key=lambda s: (s.outcome == UNKNOWN, len(s.changes)))
        for state in states:
            for (atom, _), value in state.trace.atoms.items():
                self.toggled.setdefault(atom, set()).add(value)
            self.skipped |= self.later_cases - {a for a, _ in state.trace.atoms}
        return states

    def _evaluated(self, state: _State, change: Change) -> _State:
        changes = (*state.changes, change)
        undo = self._apply(changes)
        try:
            outcome = self.reading.outcome(state.node)
        finally:
            undo()
        return _State(state.node, changes, outcome, self.twin.trace)

    def _apply(self, changes: tuple[Change, ...]) -> Callable[[], None]:
        before, empty = [(s, p, list(self.graph.objects(s, p))) for _, s, p, _ in changes], set(self.twin.empty)
        for kind, subject, predicate, new in changes:
            self.graph.remove((subject, predicate, None))
            self.twin.empty.discard((subject, predicate))
            if new is not None:
                self.graph.add((subject, predicate, new))
            elif kind == "link":
                self.twin.empty.add((subject, predicate))

        def undo() -> None:
            for subject, predicate, objects in before:
                self.graph.remove((subject, predicate, None))
                for value in objects:
                    self.graph.add((subject, predicate, value))
            self.twin.empty = empty
        return undo

    def _possible_changes(self, state: _State) -> list[Change]:
        found: list[Change] = []
        undo = self._apply(state.changes)
        try:
            for subject, predicate in state.trace.reads:
                objects = list(self.graph.objects(subject, predicate))
                if predicate == RDF.type or len(objects) > 1 and any(isinstance(o, Literal) for o in objects):
                    continue
                if predicate in self.links:
                    others = sorted((o for o in set(self.graph.objects(None, predicate)) - set(objects) if not isinstance(o, Literal)), key=str)
                    found += [("link", subject, predicate, o) for o in ([] if (subject, predicate) in self.twin.empty else [None]) + objects[:1] + others[:1]]
                    continue
                known = objects[0] if objects else self._sample(subject, predicate)
                if known is not None:
                    found += [("value", subject, predicate, v) for v in [*self._values(state, subject, predicate, known), *([None] if objects else [known])]
                              if v is None or v not in objects]
        finally:
            undo()
        return list(dict.fromkeys(found))

    def _sample(self, subject: Any, predicate: Any) -> Any:
        """A value for an object without one, if other objects of its class have the property."""
        kinds = set(self.graph.objects(subject, RDF.type))
        return next((o for s, o in sorted(self.graph.subject_objects(predicate), key=str)
                     if isinstance(o, Literal) and kinds & set(self.graph.objects(s, RDF.type))), None)

    def _values(self, state: _State, subject: Any, predicate: Any, known: Any) -> list[Literal]:
        """Values that may change the result."""
        value = known.value
        if isinstance(value, bool):
            return [Literal(not value)]
        number = self._as_number(known)
        if number is not None:
            return [_exact(v) for v in self._limits(state, subject, predicate, known, number)]
        if isinstance(value, date) or _is_day(str(known)):
            return self._days(state, known)
        texts = sorted({str(o) for o in self.graph.objects(None, predicate) if isinstance(o, Literal)} & set(state.trace.constants.get((subject, predicate), ())))
        wanted = state.trace.constants.get((subject, predicate), set())
        # a text of the twin that the rule does not name stands for all others: a shape may rely on the few values that a property has
        others = sorted({str(o) for o in self.graph.objects(None, predicate) if isinstance(o, Literal)} - set(wanted) - {"", str(known)})[:1]
        texts += sorted(wanted - set(texts)) + ["", *(others or ["something else"])]
        return [Literal(t, datatype=known.datatype, lang=known.language) for t in texts if t != str(known)]

    def _kinds_of_numbers(self) -> tuple[dict[Any, set[Any]], dict[Any, set[Any]]]:
        """Per property of the unchanged twin, the objects with a value that is no whole number, and those with a negative one."""
        broken: dict[Any, set[Any]] = {}
        negative: dict[Any, set[Any]] = {}
        for subject, predicate, value in self.graph:
            if isinstance(value, Literal):
                if value.datatype != XSD.integer:
                    broken.setdefault(predicate, set()).add(subject)
                if (number := self._as_number(value)) is not None and number < 0:
                    negative.setdefault(predicate, set()).add(subject)
        return broken, negative

    def _any_number(self, state: _State, predicate: Any, kind: int) -> bool:
        """Has any object such a value (`_kinds_of_numbers`: 0 or 1) while the changes of `state` are applied? Only the objects it changes are looked at
        again: reading the whole twin for every value that is tried took most of the time of a comparison."""
        changed = {subject for _, subject, changed_predicate, _ in state.changes if changed_predicate == predicate}
        if self.numbers[kind].get(predicate, set()) - changed:
            return True
        now = [o for subject in changed for o in self.graph.objects(subject, predicate) if isinstance(o, Literal)]
        return any(o.datatype != XSD.integer if kind == 0 else (n := self._as_number(o)) is not None and n < 0 for o in now)

    @staticmethod
    def _as_number(literal: Literal) -> Fraction | None:
        value = literal.value
        if value is None or isinstance(value, bool) or literal.ill_typed or type(value).__name__ not in ("int", "float", "Decimal", "long"):
            return None
        return Fraction(str(value))

    def _limits(self, state: _State, subject: Any, predicate: Any, known: Literal, number: Fraction) -> list[Literal]:
        """The values at which a comparison of the rule turns, and the next ones on both sides. No negative ones if the twin has none: there are not
        -1 windows."""
        others = [c for c in state.changes if c[1:3] != (subject, predicate)]
        # JSON writes 25 and 42.5 in one column: whole numbers only if no object has another value there
        whole = known.datatype == XSD.integer and not self._any_number(state, predicate, 0)
        base = _State(state.node, tuple(others), state.outcome, state.trace)
        moved = [self._evaluated(base, ("value", subject, predicate, _exact(_number_like(known, number + step)))).trace.gaps for step in (0, 1)]
        points: set[Fraction] = set()
        for key, gap in moved[0].items():
            slope = moved[1].get(key, gap) - gap
            if slope:
                points.add(number - gap / slope)
        found: set[Fraction] = set()
        for point in points:
            step = Fraction(1) if whole else max(abs(point) / 1000, Fraction(1, 1000))
            exact = point if _finite(point) and (not whole or point.denominator == 1) else None
            middle = Fraction(round(point / step)) * step if exact is None else exact
            found |= {middle - step, middle, middle + step}
        signed = self._any_number(state, predicate, 1)
        return [_number_like(known, v) for v in sorted(found or {number * 2 + 1, Fraction(0)}) if v != number and (v >= 0 or signed)]

    def _days(self, state: _State, known: Literal) -> list[Literal]:
        """The dates in the twin and those at which a comparison of the rule turns, with the days before and after them."""
        days = sorted({date.fromisoformat(str(o)) for o in self.graph.objects() if isinstance(o, Literal) and _is_day(str(o))})[:6]
        if _is_day(str(known)):
            days = [*{date.fromisoformat(str(known)) - timedelta(int(gap)) for gap in state.trace.gaps.values() if gap.denominator == 1 and abs(gap) < 40000}, *days]
        return [Literal(d.isoformat(), datatype=known.datatype) for day in days for d in (day - timedelta(1), day, day + timedelta(1)) if d.isoformat() != str(known)]

    def _choose(self, states: list[_State]) -> tuple[list[_State], list[tuple[_State, _State, set[int]]]]:
        """Per condition of the rule, the changes that decide the result by it, with everything else that was tried on the same value, and one state
        for every other combination of answers. Also the pairs of states between which a condition decides."""
        known = {s.key: s for s in states}
        tried: dict[tuple[Any, frozenset[Change], Any], list[_State]] = {}
        for state in states:
            for change in state.changes:
                tried.setdefault((state.node, frozenset(state.changes) - {change}, change[1:3]), []).append(state)
        chosen: dict[int, _State] = {id(s): s for s in states if not s.changes}
        used: dict[tuple[int, str], int] = {}
        pairs = []
        for (node, others, _), found in tried.items():
            before = known.get((node, others))
            if before is None or before.outcome == UNKNOWN:
                continue
            for state in found:
                if state.outcome == UNKNOWN or (state.outcome in _BAD) == (before.outcome in _BAD):
                    continue
                flipped = {a for a in {k[0] for k in (*state.trace.atoms, *before.trace.atoms)} if _values_of(state.trace, a) != _values_of(before.trace, a)}
                self.decisive |= flipped
                if not any(used.get((a, before.outcome), 0) < 2 for a in flipped) or len(chosen) >= _MAX_TESTS:
                    continue
                for atom in flipped:
                    used[atom, before.outcome] = used.get((atom, before.outcome), 0) + 1
                pairs.append((before, state, flipped))
                chosen |= {id(s): s for s in (before, *found)}
        seen = {_situation(s) for s in chosen.values()}
        for state in sorted(states, key=lambda s: len(s.changes)):
            if state.outcome != UNKNOWN and len(chosen) < _MAX_TESTS and (situation := _situation(state)) not in seen:
                seen.add(situation)
                chosen[id(state)] = state
        return list(chosen.values()), pairs

    @staticmethod
    def _edges(states: list[_State], chosen: list[_State]) -> list[tuple[_State, _State, set[int]]]:
        """For conditions that the twin can only decide one way: a test pressure below 1.43 PS breaks a rule, but whether a higher one is enough depends on a
        load that is not recorded. There are no objects of the other kind to compare the shape with then. So the shape has to tell such an object from
        the next one, at which a recorded value has just crossed the limit. Values that are merely missing do not count: any shape is silent about them.
        The states are added to `chosen`."""
        known = {s.key: s for s in states}
        candidates: list[tuple[Fraction, _State, _State, set[int]]] = []
        for state in states:
            for change in state.changes:
                before = known.get((state.node, frozenset(state.changes) - {change}))
                if before is None or (state.outcome == UNKNOWN) == (before.outcome == UNKNOWN) or change[0] == "value" and change[3] is None:
                    continue
                decided, other = (before, state) if state.outcome == UNKNOWN else (state, before)
                if change[1:3] not in decided.trace.reads or change[1:3] not in other.trace.reads:
                    continue
                settled = {a for a in {k[0] for k in decided.trace.atoms} & {k[0] for k in other.trace.atoms}
                           if _values_of(other.trace, a) != _values_of(decided.trace, a) and None not in _values_of(decided.trace, a)}
                if settled:
                    candidates.append((min((abs(gap) for k, gap in state.trace.gaps.items() if k[0] in settled), default=Fraction(0)), decided, other, settled))
        found = []
        used: dict[int, int] = {}
        for _, decided, other, settled in sorted(candidates, key=lambda c: c[0]):  # the values exactly at a limit and beside it first
            if len(chosen) >= _MAX_TESTS or all(used.get(a, 0) >= 5 for a in settled):
                continue
            for atom in settled:
                used[atom] = used.get(atom, 0) + 1
            found.append((decided, other, settled))
            chosen += [s for s in (decided, other) if all(s is not c for c in chosen)]
        return found

    def _unrelated_data(self, chosen: list[_State]) -> None:
        """Changes what only the shape reads. The rule does not name it, so the result must stay."""
        read_by_shape = shape_properties(self.shape) - {RDF.type}
        for wanted in (_BAD, (FULFILLED, NOT_VIOLATED)):
            state = next((s for s in chosen if s.outcome in wanted), None)
            if state is None:
                continue
            undo = self._apply(state.changes)
            try:
                nodes = _around(self.graph, state.node)
                triples = [(s, p, o) for s in nodes for p, o in sorted(self.graph.predicate_objects(s), key=str)
                           if p in read_by_shape and (s, p) not in state.trace.reads]
            finally:
                undo()
            for subject, predicate, value in triples[:12]:
                if isinstance(value, Literal):
                    number = self._as_number(value)
                    options = [Literal(not value.value)] if isinstance(value.value, bool) else [
                        _exact(_number_like(value, n)) for n in (Fraction(0), number * 1000 + 1)] if number is not None else [Literal("something else")]
                else:
                    options = [None]
                for option in options:
                    child = self._evaluated(state, ("value" if isinstance(value, Literal) else "link", subject, predicate, option))
                    if child.outcome != state.outcome:
                        continue
                    undo = self._apply(child.changes)
                    try:
                        self._compare(child.outcome, state.node in self._reported([state.node]), state.node, child.changes)
                    finally:
                        undo()

    # -- examples and coverage ------------------------------------------------------------------------------------------

    def _examples(self) -> None:
        """The examples come from the text of the rule. If they contradict its logic, one of the two misreads the text."""
        payload = self.payload
        for case, outcome in zip(payload["examples"], _outcomes_of_examples(payload["rule"], payload["binding"], payload["prefixes"], set(payload["terms"]),
                                                                            payload["examples"]), strict=True):
            if _example_agrees(case["expected"], outcome) is False:
                self._fail(f"An independent example expects {case['expected']} for \"{case['about']}\", but by its logic the rule {'is' if outcome == VIOLATED else 'is not'} violated.")

    def _coverage(self) -> None:
        if not self.result.classes:
            self._fail("The twin does not record enough of what the rule needs to test the shape on both a violation and a case without one.")
        for atom, node in self.atoms.items():
            seen = self.toggled.get(atom, set()) - {None}
            if not seen or (len(seen) == 1 and self._cannot_change(node)):
                continue  # never known, so no result rests on it; or no value of the twin can make it another one
            if atom in self.skipped:
                seen = seen | {False}  # an earlier case was taken instead
            if atom in self.one_sided:
                continue
            if len(seen) == 1 or (atom in self.decisive | self.not_told_apart and atom not in self.tested):
                self._fail(f"A part of the rule could not be tested: {node.get('fact') or json.dumps(node, ensure_ascii=False)[:160]}.")

    def _cannot_change(self, node: dict[str, Any]) -> bool:
        """Is a condition answered by the classes of the twin alone ("the building is a school"), or can the twin only rule it out? A shape is
        not used again for a twin with other classes."""
        used = self.reading.expressions(node)
        if any(word in json.dumps(used) for word in ("not_recorded", "excluded_by")):
            return True
        return bool(used) and None not in used and all(step.predicate in (None, RDF.type) or step.predicate in self.links
                                                       for path in _paths(used) for step in _steps(self.twin.steps(path)))


def _unknown_to_twin(reading: RuleReading, binding: dict[str, Any], terms: set[str]) -> list[str]:
    """A reading with a class or property that the twin does not have would call everything unknown. One that looks for a text that the twin uses
    nowhere would find none of these objects, whatever the twin calls them."""
    twin, found = reading.twin, []
    if not reading.classes():
        found.append("The twin has no class that the rule is certainly about.")
    found += [f"The reading of the rule names a class the twin does not have: {_name(cls)}." for cls in reading.named_classes() if str(cls) not in terms]
    paths = [twin.steps(path) for path in _paths(binding["facts"])]
    for step in (s for path in [*paths, *reading.filters()] for s in _steps(path)):
        if step.predicate not in (None, RDF.type) and str(step.predicate) not in terms:
            found.append(f"The reading of the rule names a property the twin does not have: {_name(step.predicate)}.")
        for inner, asked in step.filters:
            known = terms if inner[-1].predicate == RDF.type else {str(o) for o in twin.graph.objects(None, inner[-1].predicate)}
            for wanted in asked if isinstance(asked, tuple) else (asked,):
                if isinstance(wanted, str) and str(wanted) not in known:  # a class, another object or a text
                    found.append(f"The reading of the rule looks for something the twin does not have: {_name(wanted)}.")
    return found


def check_reading(rule: dict[str, Any], binding: dict[str, Any], catalog: TwinCatalog, twin: Graph) -> str:
    """Why a program cannot use a reading; empty if it can. This is about its form and its names, not about the result of the rule."""
    try:
        reading = RuleReading(rule, binding, TwinData(twin, catalog.prefixes))
        problems = _unknown_to_twin(reading, binding, set(catalog.terms))
        missing = [f.key for f in facts_of(rule) if f.key not in binding["facts"]]
        if missing:
            problems.append(f"There is no entry for {', '.join(missing)}.")
        for node in itertools.islice(reading.subjects(), 200):
            reading.outcome(node)
        return " ".join(problems)
    except NotReadable as exc:
        return f"{exc}."
    except (LookupError, TypeError, ValueError, AttributeError, ArithmeticError, RecursionError) as exc:
        return f"{type(exc).__name__}: {exc}."


def without_unusable_facts(rule: dict[str, Any], binding: dict[str, Any], catalog: TwinCatalog, twin: Graph) -> dict[str, Any]:
    """The reading without the one fact that a program cannot evaluate. The fact counts as not recorded then, so it can only leave more open. The reading as it
    is if that does not help, or if nothing is wrong with it."""
    if not check_reading(rule, binding, catalog, twin):
        return binding
    for name in binding["facts"]:
        less = {**binding, "facts": {**binding["facts"], name: None}}
        if binding["facts"][name] is not None and not check_reading(rule, less, catalog, twin):
            return less
    return binding


def _outcomes_of_examples(rule: dict[str, Any], binding: dict[str, Any], prefixes: dict[str, str], terms: set[str], examples: list[dict[str, Any]]) -> list[str]:
    """What the logic of the rule says about the object of each example. An example may be told about a part of an object, a nameplate instead of its
    machine. The object of the rule is meant then, if there is only one."""
    results = []
    for case in examples:
        found = example_graph(case, prefixes, terms)
        if found is None:
            results.append(UNKNOWN)
            continue
        graph, node = found
        reading = RuleReading(rule, binding, TwinData(with_exact_numbers(graph), prefixes))
        if not reading.twin.kinds(node) & reading.named_classes():
            subjects = list(reading.subjects())
            if len(subjects) != 1:
                results.append(UNKNOWN)
                continue
            node = subjects[0]
        results.append(reading.outcome(node))
    return results


def _example_agrees(expected: str, outcome: str) -> bool | None:
    """None: the example says nothing about the logic, or the logic nothing about the example. "possible violation" says that the requirement is broken and
    a condition open, so it can confirm the logic. It does not contradict it: its writer may have overlooked what settles the condition."""
    if expected == "possible violation":
        return True if outcome in (VIOLATED, POSSIBLY_VIOLATED) else None
    if expected not in ("violation", "no violation") or outcome not in (VIOLATED, *_GOOD):
        return None
    return (expected == "violation") == (outcome == VIOLATED)


@dataclass(frozen=True)
class ExampleResult:
    """`agrees`: does the logic of the rule give the result that the example expects? None: open. `broken`: does the logic call the rule broken (True) or
    not (False)? None: undecided."""

    agrees: bool | None
    broken: bool | None


def compare_examples(rule: dict[str, Any], binding: dict[str, Any], catalog: TwinCatalog, examples: list[Example]) -> dict[int, ExampleResult]:
    """The examples and the logic of the rule, by the number of the example. Raises only `NotReadable`."""
    cases = [{"about": e.about, "object": e.object, "expected": e.expected, "turtle": e.turtle} for e in examples]
    try:
        outcomes = _outcomes_of_examples(rule, binding, catalog.prefixes, set(catalog.terms), cases)
    except (LookupError, TypeError, ValueError, AttributeError, ArithmeticError, RecursionError) as exc:
        raise NotReadable(f"{type(exc).__name__}: {exc}") from exc
    return {e.number: ExampleResult(_example_agrees(e.expected, outcome), None if outcome == UNKNOWN else outcome in _BAD)
            for e, outcome in zip(examples, outcomes, strict=True)}


def confirmed_enough(results: dict[int, ExampleResult], dropped: set[int]) -> bool:
    """Do the examples that are left still confirm the logic? A violation has to be among them, and a case without one if the logic decides any: what the twin
    records can settle a rule in one direction only."""
    confirmed = {r.broken for number, r in results.items() if r.agrees and number not in dropped}
    return True in confirmed and {r.broken for r in results.values()} - {None} <= confirmed


# ── helpers ──────────────────────────────────────────────────────────────────────────────────────────────────────────

def _situation(state: _State) -> Any:
    """The answers to all conditions, and where the values are: on which side of each limit, exactly on it or just beside it."""
    return (state.outcome, frozenset((a, v) for (a, _), v in state.trace.atoms.items()),
            frozenset((k[0], (gap > 0) - (gap < 0), k in state.trace.close) for k, gap in state.trace.gaps.items()))


def _values_of(trace: Trace, atom: int) -> set[bool | None]:
    return {v for (a, _), v in trace.atoms.items() if a == atom}


def _conditions(rule: dict[str, Any]) -> tuple[dict[int, dict[str, Any]], set[int]]:
    """Every comparison and every true/false fact in the logic of a rule, by id. And which of them decide on a second or later case."""
    found: dict[int, dict[str, Any]] = {}
    later: set[int] = set()

    def walk(node: Any, condition: bool) -> None:
        if isinstance(node, list):
            for value in node:
                walk(value, condition)
        if not isinstance(node, dict):
            return
        op = node.get("op")
        if (condition and isinstance(node.get("fact"), str)) or op in ("==", "!=", "<", "<=", ">", ">=", "between", "in", "not_in"):
            found[id(node)] = node
        for i, case in enumerate(node.get("cases") or []):
            before = set(found)
            walk(case.get("when"), True)
            if i:
                later.update(found.keys() - before)
            walk(case.get("then"), condition)
        walk(node.get("else"), condition)
        walk(node.get("args"), op in ("and", "or", "not", "all", "any", "none", "count"))

    context = rule.get("_v3Context") or {}
    for part in [rule, *(rule.get("exceptions") or []), *(context.get("derogations") or []), *(context.get("scopes") or [])]:
        for key in ("when", "require", "for", "unless"):
            walk(part.get(key), True)
        for inner in part.get("exceptions") or [] if part is not rule else []:
            walk(inner.get("when"), True)
    return found, later


def _paths(expression: Any) -> Iterable[str]:
    if isinstance(expression, dict):
        yield from (expression[k] for k in ("path", "stated", "over") if isinstance(expression.get(k), str))
        for value in expression.values():
            yield from _paths(value)
    elif isinstance(expression, list):
        for value in expression:
            yield from _paths(value)


def _steps(path: tuple[Step, ...]) -> Iterable[Step]:
    """The steps of a path and of its filters."""
    for step in path:
        yield step
        for inner, _ in step.filters:
            yield from _steps(inner)


def _around(graph: Graph, node: Any) -> list[Any]:
    """The object, what it links to within two steps, and what links to it."""
    found = [node]
    for _ in range(2):
        found += [o for n in list(found) for _, o in sorted(graph.predicate_objects(n), key=str) if isinstance(o, (URIRef, BNode)) and o not in found and (o, None, None) in graph]
    return list(dict.fromkeys([*found, *sorted(graph.subjects(None, node), key=str)]))[:40]


def _finite(number: Fraction) -> bool:
    """Has the number a short decimal form?"""
    return (number * 10**6).denominator == 1


def _number_like(literal: Literal, number: Fraction) -> Literal:
    text = str(number.numerator) if number.denominator == 1 else f"{float(round(number, 9)):.9f}".rstrip("0")
    datatype = XSD.decimal if literal.datatype == XSD.integer and number.denominator != 1 else literal.datatype
    return Literal(text, datatype=datatype, normalize=False)


def _is_day(text: str) -> bool:
    try:
        return len(text) == 10 and bool(date.fromisoformat(text))
    except ValueError:
        return False


def _name(term: Any) -> str:
    return str(term).rsplit("#", 1)[-1].rsplit("/", 1)[-1].rsplit(":", 1)[-1]


def _describe(change: Change) -> str:
    kind, subject, predicate, new = change
    return f"{_name(predicate)} of {_name(subject)} " + (("missing" if kind == "value" else "empty") if new is None else f"= {new if kind == 'value' else _name(new)}")
