"""Correction of one part of a Rule JSON 3.0 extraction: what is sent back to the model, and what is taken from its reply.

A correction request names the rules and scopes with problems: schema errors, invalid logic, the deterministic
source-fidelity findings a model can act on (`CORRECTABLE`) and the grounded findings of the source check
(`odos.llm.extraction.verification`). The reply is a **patch**: only those rules and scopes, each complete, and the
declarations it adds. Every other rule of the part is not touched and stays byte for byte what it was, so anything
bound to it (a review decision, a hash) stays valid.

A corrected record replaces the original only if it passes the guards (`apply`):

* it is valid Rule JSON 3.0 and has no invalid logic or correctable finding that the original did not have;
* it resolves at least one deterministic problem, or answers a source-check finding;
* it does not regress (`regression`): no value, condition, exception or source of the original is dropped, the modality
  and type are not changed, unless a problem says so; and no comparison, collection, relation or requirement on another
  object is replaced by a newly declared yes/no fact (a correction that only satisfies the validator).

Since the benchmark of 2026-12-03 (three corrections there made faithful rules wrong):

* a **lexical** finding (word patterns of the cited text, `LEXICAL`) is *confirmed* only by a grounded source-check
  finding on the same record with a matching defect (`CONFIRMED_BY`). An unconfirmed finding that would remove or
  reinterpret something (`SUBTRACTIVE`) is not sent at all: it stays on the rule for the reviewer. An unconfirmed
  finding that asks for something to be added is sent marked "unconfirmed", and it permits no removal;
* a correction that drops quotes from the rule's `reading` instead of stating them in the logic is not taken;
* a missing scope (`scope_missing`) may be answered by a new scope that cites the provision.

Since the error analysis of 2026-12-24 (6 of 48 applied corrections had made a rule say less, or something else):

* a problem that asks only for a case (a condition, an exception, a question "where necessary") leaves everything else the rule
  says as it is, and a question "where necessary" is answered by that one condition. A case that names nothing of the quoted
  clause, or says its opposite, is a suggestion for the reviewer (`odos.llm.extraction.case_guard`);
* no correction brings in a number that the text does not have;
* a fact the reply declares in place of another, for another object, keeps the words of its label (`_whole_labels`);
* a new rule for a passage nothing states quotes a verb that carries its duty, not only "where necessary".

Since the targeted benchmark of 2026-12-04 (two corrections there made faithful rules wrong):

* a new modality must be one the quoted modal words can carry ("ist nur zulässig, wenn" carries must or must_not, never
  may);
* a new subject must be reachable from the rule set as it was (`subject_change`): a declared object type, a subtype of
  one, the items of a declared relation, or a subtype of a scope's subject.

What is done with a correction that passes the guards depends on what it changes (two corrections of 2026-12-04 moved
faithful rules to another kind of object, so nothing that restates a sound rule is taken over by itself):

* a **technical repair** (`technical`) is applied: what the record states (its type, subject, actor, modality,
  conditions, exceptions, derogation, scope reach, thresholds, units of the same quantity, requirement) is unchanged and
  it cites the same provisions; only sources, quotes, wording or declarations differ;
* a record with **invalid logic** (`repairs`) or a **decisive** finding (`corrects`, `DECISIVE`: a check of the logic
  shows that it states something else than its wording) is replaced when the correction has neither: the first version
  could not be evaluated, or is known to be wrong. A rule may be split for it when the wording holds two (`MAY_SPLIT`);
* an **addition** that a confirmed problem asked for is applied (`completes`: it keeps every operand of the original);
* a passage no rule states (`uncited_normative`) and a provision no scope cited (`scope_missing`) may be answered by a
  new rule or scope, and a record the schema had rejected by a valid one: there is no original to keep;
* every other correction is a **suggestion** (outcome `suggested`): the original stays with its findings and
  source-check questions, and the corrected record goes to the reviewer, who may take it over as an edit.

Whatever changes what a rule states is marked on the rule as an open point with what was wrong, the original is kept in
the report (`replaced`), and every rule remains a draft until a person has reviewed it.

A correction the guards refuse leaves the original with its findings, and the report says why. The guards are
deterministic. They cannot tell whether an accepted correction is right, only that it is not one of the known ways of
making a problem disappear."""

from __future__ import annotations

import copy
import re
from collections.abc import Sequence
from dataclasses import replace
from typing import Any

from odos.rule_json import model
from odos.rule_json.fidelity import (
    MARKERS, NUMBER, WHERE_NECESSARY, Wording, _plain, _roots, _shares, condition_words, conjuncts, grounded, modal_readings, norm, qualifies,
    quoted_in,
)
from odos.rule_json.statement import logic, statement
from odos.llm.extraction.case_guard import ASKS_FOR_A_CASE, changed_elsewhere, quoted_clauses, unclear
from odos.llm.extraction.vocabulary import Part, no_unit

# findings that show an error in the logic itself, like invalid logic, or a passage without its rule: with a budget of two
# requests only these are worth the second one, and only a correction of these may change what a rule states. In 34 graded
# runs 80 % of the rules they named were not fully correct (of all graded rules 32 %, of those the other hints named 37 %)
DECISIVE = frozenset({
    # a rule that states the opposite of its wording, or more than its wording releases (`odos.rule_json.meaning`)
    "restriction_inverted", "negation_counted_twice", "inverted_limit", "cannot_be_met", "limit_boundary", "exception_wider_than_part",
    "exception_condition_missing", "exception_without_effect", "alternative_voids_limit", "addition_as_alternative",
    "special_case_not_excepted", "waiver_not_excepted", "several_as_one", "rest_not_stated", "either_or_not_in_logic",
    "criterion_not_stated", "condition_always_met", "defined_twice",
    # a part of the wording the logic leaves out or turns around, and a passage no rule states
    "necessity_not_in_logic", "condition_only_quoted", "exception_only_quoted", "exception_left_out", "restriction_as_permission",
    "convention_not_applied", "uncited_normative",
    # a limit of the rule's own sentence that its logic lacks, and objects or items the logic leaves undecided
    "description_only", "alternative_as_rule", "cases_without_default", "item_not_named",
})
# findings of the deterministic checks that a correction request carries besides invalid logic
CORRECTABLE = DECISIVE | frozenset({
    "negated_prohibition", "condition_as_requirement", "condition_not_in_logic", "condition_only_as_question", "condition_not_grounded",
    "exception_not_in_logic", "quote_not_in_source", "quote_outside_sources", "modality_wording", "convention_as_duty",
    "known_relation", "exclusion_unresolved", "boolean_for_object", "list_not_in_logic", "source_value_missing",
    "alternative_not_integrated", "quantifier_not_expressed", "unconditional_derogation",
    "scope_as_obligation", "cardinality_fixed",
    # since 2026-12-04 (`odos.rule_json.completeness`)
    "exclusions_incomplete", "exclusion_not_stated", "exclusion_fact_as_condition", "list_item_not_in_logic",
    "derogation_never_applies", "exception_never_applies",
    # the form of a scope (stabilization 2026-12-04)
    "scope_governs_own_provision", "scope_allow_list_missing", "scope_condition_without_class", "scope_class_without_condition",
    # since 2026-12-12: what the wording states beside the requirement
    "qualifier_not_in_logic",
})
# findings of word patterns: a claim about the wording that the source check may confirm (`CONFIRMED_BY`)
CONFIRMED_BY = {
    "condition_not_grounded": {"invented_condition"},
    "exclusion_not_stated": {"invented_condition"},
    "modality_wording": {"wrong_modality", "reversed_polarity"},
    "convention_as_duty": {"wrong_modality"},
    "condition_not_in_logic": {"missing_condition"},
    "condition_only_as_question": {"missing_condition"},
    "exception_not_in_logic": {"incomplete_exception"},
    "boolean_for_object": {"vague_fact"},
    "list_item_not_in_logic": {"missing_requirement"},
    "exclusions_incomplete": {"incomplete_exception", "missing_condition"},
    "qualifier_not_in_logic": {"missing_condition", "missing_requirement", "vague_fact"},
}
LEXICAL = frozenset(CONFIRMED_BY)
# problems whose answer may be a rule of its own beside the corrected one
MAY_SPLIT = frozenset({"addition_as_alternative", "exception_wider_than_part"})
# lexical findings whose correction removes or reinterprets: never sent unconfirmed
SUBTRACTIVE = frozenset({"condition_not_grounded", "exclusion_not_stated", "modality_wording", "convention_as_duty"})
# lexical findings with too many false alarms to ask for a correction on the word pattern alone
NEEDS_CONFIRMATION = SUBTRACTIVE | frozenset({"qualifier_not_in_logic"})
# word-pattern findings that ask a question about the wording and say nothing against the logic: a correction that
# makes an invalid rule valid may bring them along (they stay on the rule for the reviewer)
QUESTIONS = frozenset({"condition_not_grounded", "condition_not_in_logic", "condition_only_as_question",
                       "exception_not_in_logic", "qualifier_not_in_logic"})
# a reference to a rule the part does not hold: another part may have it, so it is checked only after the merge. What is
# said of a rule the part does hold (`rule_ref_type`, `rule_ref_subject`) is certain
CROSS_PART = frozenset({"unknown_rule"})
# findings that compare a rule with all the wording it cites: for a rule that cites text of another part, the part alone
# cannot judge them (the value may be in the definition that part writes); the whole rule set is checked after the merge
NEEDS_CITED_PARTS = frozenset({"source_value_missing"})
MAX_PROBLEMS = 40
# what a problem permits the correction to do
MAY_REMOVE = frozenset({"condition_not_grounded", "quote_not_in_source", "quote_outside_sources", "excluded_by_scope", "always_true",
                        "always_false", "condition_always_met", "self_disabling", "invented_condition", "unused_require", "same_alternative",
                        "exception_and_derogation", "cannot_be_violated", "cannot_be_met", "exception_wider_than_part",
                        "addition_as_alternative", "schema"})
MAY_CHANGE_MODALITY = frozenset({"modality_wording", "negated_prohibition", "inverted_limit", "condition_as_requirement",
                                 "convention_as_duty", "wrong_modality", "reversed_polarity", "scope_as_obligation",
                                 "alternative_not_integrated", "restriction_inverted", "restriction_as_permission",
                                 "negation_counted_twice", "schema"})
MAY_CHANGE_TYPE = frozenset({"cycle", "convention_as_duty", "wrong_modality", "scope_as_obligation", "alternative_not_integrated", "schema"})
MAY_DROP_SOURCE = frozenset({"unknown_element", "unknown_sentence", "informative_primary", "quote_outside_sources", "schema"})
# an exception read an item of an aggregate: what releases single items belongs into that aggregate
ITEM_READ_OUTSIDE = frozenset({"item_not_named", "unbound_variable"})
MAY_CHANGE_VALUE = frozenset({"wrong_value", "or_of_thresholds", "constant", "empty_interval", "dimension_mismatch", "unknown_unit",
                              "lookup_key", "lookup_values", "enum_value", "schema"})
# what a scope reaches is changed only when a problem is about exactly that
MAY_CHANGE_GOVERNS = frozenset({"scope_governs_own_provision", "scope_allow_list_missing", "schema"})
MAY_CHANGE_EXCEPT = frozenset({"scope_allow_list_missing", "exclusions_incomplete", "schema"})
MAY_CHANGE_CLASS = frozenset({"scope_condition_without_class", "scope_class_without_condition", "schema"})
# what a correction may do to the conditions and the requirement of a rule
MAY_MOVE_REQUIREMENT = frozenset({"condition_as_requirement", "condition_not_in_logic", "condition_only_quoted", "condition_only_as_question",
                                  "restriction_as_permission", "missing_condition", "schema"})
MAY_FLIP = frozenset({"negated_prohibition", "inverted_limit", "reversed_polarity", "wrong_modality", "modality_wording",
                      "exception_negates_requirement", "restriction_inverted", "restriction_as_permission",
                      "negation_counted_twice", "cannot_be_met", "schema"})
MAY_DROP_REQUIREMENT = MAY_REMOVE | frozenset({"condition_as_requirement", "or_of_thresholds", "exception_negates_requirement",
                                               "exclusion_fact_as_condition", "wrong_value", "scope_as_obligation",
                                               "convention_as_duty", "alternative_not_integrated"})
# wording that makes "is recorded" itself the condition ("soweit bekannt", "where known")
KNOWN_WORDING = re.compile(r"(?i)\b(?:bekannt|angegeben|festgelegt|ermittelt|known|recorded|specified|determined)\b")
LOWER, UPPER = frozenset({">=", ">"}), frozenset({"<=", "<"})
SCOPE_FORM = frozenset({"scope_governs_own_provision", "scope_allow_list_missing", "scope_condition_without_class",
                        "scope_class_without_condition"})
STRUCTURE_OPS = frozenset({"==", "!=", "<", "<=", ">", ">=", "between", "in", "not_in", "all", "any", "none", "count", "sum",
                           "+", "-", "*", "/", "min", "max", "abs"})


def _scope_id(ruleset: dict, path: str) -> str | None:
    parts = path.strip("/").split("/")
    scopes = ruleset.get("scopes") or []
    if len(parts) >= 2 and parts[0] == "scopes" and parts[1].isdigit() and int(parts[1]) < len(scopes) and isinstance(scopes[int(parts[1])], dict):
        return scopes[int(parts[1])].get("id")
    return None


def problems(findings: list[dict], rejected: list[dict], ruleset: dict, source_checks: list[dict] = (),
             cites_other_parts: frozenset | set = frozenset(), every: bool = False) -> list[dict]:
    """What a correction request names: {target, kind, path, origin, code, message, severity[, confirmed]}, the invalid
    ones first. `cites_other_parts`: the rules that cite text outside the part (see `NEEDS_CITED_PARTS`). `every`: also
    the unconfirmed subtractive findings (to compare a record before and after a correction)."""
    out = []
    for r in rejected:
        if r.get("kind") == "context":
            continue  # it states another part's text: nothing of this part to write anew
        out.append({"target": r.get("id") or f"#{r.get('index')}", "kind": "rule", "path": "", "origin": "schema", "code": "schema",
                    "severity": "invalid", "message": "not valid Rule JSON 3.0: " + "; ".join(r.get("reasons", [])[:3])})
    scope_ids = {s.get("id") for s in ruleset.get("scopes", []) or [] if isinstance(s, dict)}
    unscoped = {f.get("element") for f in findings if f["code"] == "scope_missing"}
    confirming = {}
    for c in source_checks:
        confirming.setdefault((c.get("kind", "rule"), c["rule"]), set()).add(c["defect"])
    for f in findings:
        if f["code"] == "scope_missing" and f.get("element"):
            out.append({"target": f["element"], "kind": "scope_missing", "path": "", "origin": "check", "code": "scope_missing",
                        "severity": "invalid", "message": f["message"]})
            continue
        if f["code"] == "uncited_normative" and f.get("element"):
            if f["element"] in unscoped:
                continue  # asked for as the scope it is
            out.append({"target": f["element"], "kind": "statement_missing", "path": "", "origin": "check", "code": "uncited_normative",
                        "severity": "semantic", "message": f["message"]})
            continue
        invalid = f["category"] == "invalid_logic"
        if (invalid and f["code"] in CROSS_PART) or (not invalid and f["code"] not in CORRECTABLE):
            continue
        if f["code"] in NEEDS_CITED_PARTS and f.get("rule") in cites_other_parts:
            continue
        target, kind, path = f.get("rule"), "rule", f.get("path") or ""
        if target is None:
            target, kind = _scope_id(ruleset, path), "scope"
            path = "/" + "/".join(path.strip("/").split("/")[2:]) if target else path
        if target is None:
            continue
        entry = {"target": target, "kind": kind, "path": path, "origin": "check", "code": f["code"],
                 "severity": "invalid" if invalid else "semantic", "message": f["message"]}
        if not invalid and f["code"] in LEXICAL:
            entry["confirmed"] = bool(CONFIRMED_BY[f["code"]] & confirming.get((kind, target), set()))
            if not entry["confirmed"] and f["code"] in NEEDS_CONFIRMATION and not every:
                continue  # a word pattern alone does not justify removing or reinterpreting: the reviewer judges it
        out.append(entry)
        if f["code"] == "excluded_by_scope":  # one of the two is wrong: the scope is asked as well
            for scope_id in sorted(s for s in scope_ids if isinstance(s, str) and f"scope {s}," in f["message"]):
                out.append({**entry, "target": scope_id, "kind": "scope", "path": "/unless",
                            "message": f"rule {f.get('rule')} can never apply: " + f["message"]})
    for c in source_checks:
        out.append({"target": c["rule"], "kind": c.get("kind", "rule"), "path": "/" + c["path"] if c.get("path") else "",
                    "origin": "source_check", "code": c["defect"], "severity": "semantic",
                    "message": f"{c.get('explain') or c['defect'].replace('_', ' ')} Wording: „{c['quote'][:240]}“"})
    out.sort(key=lambda p: (p["severity"] != "invalid", p["origin"] == "source_check"))
    return out


def to_send(items: list[dict], budget: int) -> list[dict]:
    """The problems a request names, at most `MAX_PROBLEMS`: with a budget of two only what is worth a request of its own,
    a record that is not valid or whose logic is wrong (`DECISIVE`)."""
    return [p for p in items if budget != 2 or p["severity"] == "invalid" or p["code"] in DECISIVE][:MAX_PROBLEMS]


def problem_lines(items: list[dict]) -> str:
    label = {"schema": "schema", "check": "check", "source_check": "source check"}
    def head(p):
        if p["kind"] == "scope_missing":
            return f"- scope (missing) for {p['target']}"
        if p["kind"] == "statement_missing":
            return f"- passage {p['target']}"
        return f"- {p['kind']} {p['target']} {p['path'] or ''}"

    def mark(p):
        return ", unconfirmed: add only what the wording states, change nothing else; if the rule already states it, list it in `unchanged`" \
            if p.get("confirmed") is False else ""
    return "\n".join(f"{head(p)} [{label[p['origin']]}: {p['code']}{mark(p)}]: {p['message']}".replace("  ", " ") for p in items)


# ── guards ────────────────────────────────────────────────────────────────────────────────────────────────────────────
def _numbers(record: dict) -> set[float]:
    from odos.rule_json.validate import logic_numbers
    return {round(float(v), 9) for v, _ in logic_numbers(record)}


def _structure(body, facts: dict) -> int:
    """How much of a requirement is stated as logic: comparisons, aggregates, arithmetic, lookups, cases, required
    records, acts and assessments, references to other rules, and facts that are not yes/no facts."""
    count = 0
    for node, _ in model.walk(body):
        if node.get("op") in STRUCTURE_OPS or any(k in node for k in ("lookup", "cases", "evidence", "action", "judgement", "rule")):
            count += 1
        for key in ("fact", "over"):
            name = node.get(key)
            if isinstance(name, str) and not name.startswith("$") and (facts.get(name) or {}).get("type") not in (None, "boolean"):
                count += 1
    return count


def _body(record: dict) -> dict:
    return {k: record.get(k) for k in ("when", "require", "exceptions", "means", "unless", "for") if k in record and (k != "for" or "governs" in record)}


QUANTIFIER = re.compile(r"(?i)\b(?:jede[rsmn]?|alle[nrs]?|beide[nrs]?|sämtliche[nrs]?|each|every|all|both)\b")


def _aggregates(record: dict) -> bool:
    return any(node.get("op") in ("all", "any", "none", "count") for node, _ in model.walk(_body(record)))


def _reach(scope: dict) -> tuple:
    """What a scope reaches: its parts, the provisions it excepts and whether it is stated for a class of objects."""
    return (sorted(model.scope_parts(scope)), sorted(model.scope_exceptions(scope)), _key(scope.get("for")))


def _key(node) -> str:
    """An expression without what does not change its meaning, to compare two of them."""
    return repr(logic(node))


def _leaves(node) -> int:
    return sum(any(k in n for k in ("fact", "evidence", "action", "judgement", "unresolved", "rule", "lookup")) for n, _ in model.walk({"x": node}))


def _named(words: set[str], haystack: set[str]) -> bool:
    """True if at least half of the words have a root in the haystack."""
    return bool(words) and 2 * sum(_shares({w}, haystack) for w in words) >= len(words)


def _facts_lost(before: dict, after: dict, facts: dict, provision: str, beside: Sequence[dict] = ()) -> list[str]:
    """The facts the original reads and the corrected rule does not, which the provision's wording names and the
    corrected rule no longer states at their place (among the conditions, or in what is required and excepted). A fact
    stated there under another name, or as a record, an act or a question, is not lost; nor is one that a rule written
    `beside` the corrected one reads."""
    gone = model.facts_used(_body(before)) - set().union(*(model.facts_used(_body(r)) for r in (after, *beside)))
    if not gone:
        return []
    # a fact the correction adds that shares a word with one it drops states it under another name
    came: set[str] = set()
    for name in model.facts_used(_body(after)) - model.facts_used(_body(before)):
        came |= condition_words({"fact": name}, facts, {})[0]
    text = _roots(_plain(provision))

    def places(record: dict) -> dict[str, dict]:
        body = _body(record)
        return {"when": {"when": body.get("when")}, "rest": {k: v for k, v in body.items() if k != "when"}}

    def stated(part: dict) -> set[str]:
        words: set[str] = set()
        for node, _ in model.walk(part):
            words |= condition_words({k: v for k, v in node.items() if k in ("fact", "over", "judgement", "unresolved", "evidence", "action")},
                                     facts, {})[0]
        return words

    was, now = places(before), places(after)
    out = []
    for name in sorted(gone):
        words = condition_words({"fact": name}, facts, {})[0]
        if not _named(words, text) or _shares(words, came):
            continue
        held = [place for place, part in was.items() if name in model.facts_used(part)]
        if not any(_named(words, stated(now[place])) for place in held):
            out.append(name)
    return out


def _bare_existence(node) -> list[str]:
    """The relations or collections an expression only tests for an item, without any condition on the item."""
    out = []
    for n, _ in model.walk({"x": node}):
        if n.get("op") in ("count", "exists", "any") and isinstance(n.get("over"), str) and n.get("args", [True]) in ([True], [], None):
            out.append(n["over"])
    return out


def _says_all(over: str, before: dict, after: dict, facts: dict) -> bool:
    """Whether the name of a relation or collection says what every fact said that the correction no longer reads: "partitions
    between lane and seats" as things of a hall, where the original read "partition between lane and seats" as yes or no."""
    gone = model.facts_used(_body(before)) - model.facts_used(_body(after))
    named = condition_words({"over": over}, facts, {})[0]
    said = [condition_words({"fact": name}, facts, {})[0] for name in gone]
    return bool(said) and all(words and all(_shares({w}, named) for w in words) for words in said)


def _negation_of(x, y) -> bool:
    """True if `x` is `not y`."""
    return isinstance(x, dict) and x.get("op") == "not" and isinstance(x.get("args"), list) and len(x["args"]) == 1 \
        and _key(x["args"][0]) == _key(y)


def _limits(node) -> dict[str, set[str]]:
    """fact -> the comparison operators it is limited by (`fact op value`)."""
    out: dict[str, set[str]] = {}
    for n, _ in model.walk({"x": node}):
        args = n.get("args")
        if n.get("op") in LOWER | UPPER and isinstance(args, list) and len(args) == 2 and isinstance(args[0], dict) \
                and isinstance(args[0].get("fact"), str):
            out.setdefault(args[0]["fact"], set()).add(n["op"])
    return out


def condition_regression(before: dict, after: dict, codes: set[str], facts: dict, provision: str = "",
                         named: set[str] | None = None, beside: Sequence[dict] = ()) -> str | None:
    """Why the corrected rule states its conditions or its requirement worse than the original, or None. Each of these
    is a known way of making a finding disappear without making the rule right:

    * a fact that must be recorded for the rule to apply (`known` in `when`): missing data would give "not applicable";
    * a phrase that says by what the requirement is measured ("entsprechend …", "in Abhängigkeit von …") turned into a
      condition of applicability;
    * what the rule required moved into its condition;
    * a condition removed that the rule's provision states in a conditional clause (carried from the sentence before);
    * the requirement replaced by `true`, a part of it dropped, negated, or its limit reversed;
    * another requirement, condition or exception than the original's where only a case was missing (`case_guard`), or more
      conditions than the one asked for.

    `provision`: the normalised text of the provision the rule's primary sources belong to (empty: not checked).
    `named`: every problem named for the rule, also the unconfirmed ones (a finding that a condition is missing asks for
    a condition, also by moving it out of the requirement; it never asks for the requirement to be emptied). `beside`:
    the rules the correction writes for parts of the original (`MAY_SPLIT`): what they state is not lost."""
    quotes = quoted_clauses(before, "conditions") | quoted_clauses(after, "conditions")
    wording = " ".join([*sorted(quotes), str(before.get("text") or ""), str(after.get("text") or "")])
    had = {_key(c) for c in conjuncts(before.get("when"))}
    added = [c for c in conjuncts(after.get("when")) if _key(c) not in had]
    asked = codes | (named or set())
    if asked and asked <= ASKS_FOR_A_CASE and (why := changed_elsewhere(before, after, asked, facts)):
        return why
    if asked == {"necessity_not_in_logic"} and len(added) > 1:
        return "adds more conditions than the one question asked for: the rule would not apply where the wording demands it"
    for c in added:
        if any(n.get("op") == "known" for n, _ in model.walk({"c": c})) and not KNOWN_WORDING.search(wording):
            return ("makes the rule apply only when a fact is recorded (`known`): a missing fact leaves the outcome unknown, it "
                    "never makes the rule inapplicable")
    manner = sorted(q for q in quotes if any(qualifies(q, language) for language in MARKERS))
    other = [norm(q) for q in quotes if q not in manner]
    for c in added:
        if not condition_words(c, facts, {})[0]:
            continue
        if any(grounded(c, norm(q), facts, {}) for q in manner) and not any(grounded(c, q, facts, {}) for q in other):
            return (f"turns a phrase that says by what the requirement is measured ({manner[0][:70]!r}) into a condition of "
                    "applicability: the rule would not apply where that is unknown or different")
    if not asked & MAY_MOVE_REQUIREMENT:
        moved = (model.facts_used({"r": before.get("require")}) & model.facts_used({"w": after.get("when")})) \
            - model.facts_used({"w": before.get("when")})
        if "cases_without_default" in asked and isinstance(before.get("require"), dict):
            # the condition that covers the cases reads what the cases' own conditions read: that is what was asked for
            cases = before["require"].get("cases")
            moved -= model.facts_used({"c": [c.get("when") for c in cases if isinstance(c, dict)]} if isinstance(cases, list) else {})
        if moved:
            return f"moves what the rule requires ({', '.join(sorted(moved)[:3])}) into its condition, which no problem asks for"
    now = {_key(c) for c in conjuncts(after.get("when"))}
    dropped = [c for c in conjuncts(before.get("when")) if _key(c) not in now]
    if dropped and len(now) < len(had) and provision:
        # what the reading quoted as a condition and the provision says in these words; a phrase that only says by
        # what the requirement is measured was no condition
        carried = sorted(q for q in quoted_clauses(before, "conditions") - set().union(*(quoted_clauses(r, "conditions") for r in (after, *beside)))
                         if quoted_in(q, provision) and not any(qualifies(q, language) for language in MARKERS))
        if carried:
            return (f"drops a condition that its provision states ({carried[0][:70]!r}): a condition carried from another "
                    "sentence of the provision is no invention")
    for key, what in (("when", "a condition"), ("require", "what the rule requires")):
        bare = sorted(over for over in set(_bare_existence(after.get(key))) - set(_bare_existence(before.get(key)))
                      if not _says_all(over, before, after, facts))
        if bare and _leaves(after.get(key)) < _leaves(before.get(key)):
            return (f"replaces {what} by the mere existence of {', '.join(bare[:2])}: what the wording says about it is no "
                    "longer stated")
    if provision and (lost := _facts_lost(before, after, facts, provision, beside)):
        return (f"no longer reads {', '.join(lost[:3])}, which the wording of its provision names and the corrected rule "
                "states nowhere: a condition or requirement of the text would be lost")
    if before.get("require") is not True and after.get("require") is True:
        return "replaces the requirement by `true`: the rule would require nothing"
    if not codes & MAY_DROP_REQUIREMENT and _leaves(after.get("require")) < _leaves(before.get("require")) \
            and _leaves(_body(after)) < _leaves(_body(before)):
        return (f"states {_leaves(before.get('require')) - _leaves(after.get('require'))} part(s) of the requirement less than "
                "the original, which no problem asks for")
    if before.get("modality") == after.get("modality") and not codes & MAY_FLIP:
        a, b = before.get("require"), after.get("require")
        if _negation_of(a, b) or _negation_of(b, a):
            return "negates the requirement, which no problem asks for"
        if not codes & MAY_CHANGE_VALUE:
            was, is_ = _limits(a), _limits(b)
            flipped = sorted(f for f in was.keys() & is_.keys()
                             if (was[f] <= LOWER and is_[f] <= UPPER) or (was[f] <= UPPER and is_[f] <= LOWER))
            if flipped:
                return f"reverses the limit on {', '.join(flipped[:3])}, which no problem asks for"
    return None


def heading_text(legal: dict | None):
    """record -> the titles of the provisions around its primary sources ("Zusätzliche Anforderungen an Baustellen"):
    what the reader takes as part of the requirement, for `narrowed`."""
    if not isinstance(legal, dict):
        return lambda record: ""
    wording = Wording(legal)

    def text(record: dict) -> str:
        titles = []
        for source in model.sources(record.get("src")):
            if source.role == "primary" and source.element in wording.nodes:
                titles += [str(wording.nodes[e].get("title") or "") for e in wording._line(source.element)]
        return norm(" ¶ ".join(dict.fromkeys(t for t in titles if t)))
    return text


def provision_text(legal: dict | None):
    """record -> the normalised text of the provisions its primary sources belong to (the cited elements with every
    sentence, and the sentences their list items continue), for `condition_regression`."""
    if not isinstance(legal, dict):
        return lambda record: ""
    wording = Wording(legal)

    def text(record: dict) -> str:
        parts = []
        for source in model.sources(record.get("src")):
            if source.role == "primary" and source.element in wording.nodes:
                parts += [wording._own(wording.nodes[source.element]), *wording.introductions(source.element)]
        return norm(" ¶ ".join(dict.fromkeys(parts)))
    return text


def regression(before: dict, after: dict, codes: set[str], added_facts: dict, facts: dict, provision: str = "",
               named: set[str] | None = None, beside: Sequence[dict] = ()) -> str | None:
    """Why `after` must not replace `before`, or None. `codes`: the problems named for the record that permit a change
    (confirmed ones); `added_facts`: the facts the correction declares; `facts`: every declaration (old and added);
    `provision`, `named`, `beside`: see `condition_regression`."""
    if before.get("type") != after.get("type") and not codes & MAY_CHANGE_TYPE:
        return f"changes the rule's type from {before.get('type')} to {after.get('type')}, which no problem asks for"
    if before.get("modality") != after.get("modality") and before.get("type") == after.get("type") and not codes & MAY_CHANGE_MODALITY:
        return f"changes the modality from {before.get('modality')} to {after.get('modality')}, which no problem asks for"
    if before.get("modality") != after.get("modality") and after.get("modality") and before.get("type") == after.get("type") \
            and (why := _modality_against_wording(before, after)):
        return why
    if "governs" in before:  # a scope: the provisions and the class of objects it reaches
        if sorted(model.scope_parts(before)) != sorted(model.scope_parts(after)) and not codes & MAY_CHANGE_GOVERNS:
            return "changes what the scope governs, which no problem asks for"
        was, now = set(model.scope_exceptions(before)), set(model.scope_exceptions(after))
        if was - now and "schema" not in codes:
            return f"lets the scope reach {', '.join(sorted(was - now)[:3])}, which the original excepts"
        if now - was and not codes & MAY_CHANGE_EXCEPT:
            return f"excepts {', '.join(sorted(now - was)[:3])} from the scope, which no problem asks for"
        if ("for" in before) != ("for" in after) and not codes & MAY_CHANGE_CLASS:
            return ("restricts the scope to a class of objects" if "for" in after else "drops the class of objects the scope "
                    "is stated for") + ", which no problem asks for"
        if codes & SCOPE_FORM:  # the statement is written in another form: nothing it reads may get lost on the way
            lost = sorted(model.facts_used(_body(before)) - model.facts_used(_body(after)))
            if lost and not codes & MAY_REMOVE:
                return f"no longer reads {', '.join(lost[:3])}, which the original scope states"
    lost_sources = {s.element for s in model.sources(before.get("src")) if s.role == "primary"} \
        - {s.element for s, _ in model.all_sources(after)}
    if lost_sources and not codes & MAY_DROP_SOURCE:
        return f"no longer cites {', '.join(sorted(lost_sources)[:3])}"
    if "exception_condition_missing" in codes:
        before = _with_exceptions_of_cases(before)
    lost_values = _numbers(before) - set().union(*(_numbers(r) for r in (after, *beside)))
    if lost_values and not codes & MAY_CHANGE_VALUE:
        return f"drops the value(s) {', '.join(f'{v:g}' for v in sorted(lost_values)[:4])} of the original"
    reformed = "governs" in before and bool(codes & SCOPE_FORM)  # a class moves from `when` to `for` or `unless`: checked above
    if not codes & MAY_REMOVE and before.get("type") == after.get("type") and not reformed:
        for key, what in (("when", "condition(s)"), ("unless", "exclusion(s)")):
            had = len(before.get(key) or []) if key == "unless" else len(conjuncts(before.get(key))) + len(conjuncts(before.get("for")))
            has = len(after.get(key) or []) if key == "unless" else len(conjuncts(after.get(key))) + len(conjuncts(after.get("for")))
            if has < had:
                return f"drops {had - has} {what} of the original, which no problem asks for"
        kept = [e for e in before.get("exceptions") or [] if not _stated_beside(e, after, beside)
                and not (codes & ITEM_READ_OUTSIDE and _released_in_aggregate(e, after))]
        if len(after.get("exceptions") or []) < len(kept):
            return "drops an exception of the original, which no problem asks for"
    if not codes & MAY_REMOVE and before.get("type") == after.get("type"):
        for key in ("conditions", "exceptions"):
            quoted, now = quoted_clauses(before, key), quoted_clauses(after, key)
            moved = set().union(*(quoted_clauses(r, kind) for r in beside for kind in ("conditions", "exceptions")))
            quoted = {q for q in quoted if not any(q in m or m in q for m in moved)}
            # a quantifier the logic states as an aggregate ("bei jeder Stufe": `all` over the steps) is no condition
            if _aggregates(after):
                quoted = {q for q in quoted if not QUANTIFIER.search(q)}
            if "restriction_as_permission" in codes:  # what follows "only" is what the rule requires now, not its condition
                quoted = {q for q in quoted if not grounded(after.get("require"), norm(q), facts, {})}
            if quoted - now and len(now) < len(quoted):
                return (f"drops {len(quoted - now)} quote(s) of its reading's {key} instead of stating them in the logic "
                        f"({'; '.join(repr(q[:50]) for q in sorted(quoted - now)[:2])})")
    if "governs" not in before and before.get("type") == after.get("type") == "requirement" \
            and (why := condition_regression(before, after, codes, facts, provision, named, beside)):
        return why
    new_booleans = sorted({n["fact"] for n, _ in model.walk(_body(after)) if isinstance(n.get("fact"), str)
                           and (added_facts.get(n["fact"]) or {}).get("type") == "boolean"})
    if new_booleans and "unless" not in before and _structure(_body(after), facts) < _structure(_body(before), facts):
        return (f"replaces logic of the original by the new yes/no fact {', '.join(new_booleans[:3])}: the requirement is no "
                "longer stated, only named")
    return None


def _with_exceptions_of_cases(record: dict) -> dict:
    """The record without what an exception for every case requires, unless its wording states a value of it. The case
    its wording names is missing; once it is the condition, the exception may release it and need not require anything."""
    def required_by_case(e: dict) -> dict:
        stated = {float(n.replace(",", ".")) for n in NUMBER.findall(str(e.get("text") or ""))}
        return e if e.get("when") not in (None, True) or stated & _numbers({"require": e.get("require")}) \
            else {k: v for k, v in e.items() if k != "require"}
    return {**record, "exceptions": [required_by_case(e) for e in record.get("exceptions") or []]} if record.get("exceptions") else record


def _released_in_aggregate(exception: dict, after: dict) -> bool:
    """Whether the case of an exception now releases the single item: it stands as an alternative (`or`) inside an
    aggregate of the requirement. What it reads is compared by the names of the properties, not by how the item is reached."""
    def by_property(node):
        if isinstance(node, list):
            return [by_property(n) for n in node]
        if not isinstance(node, dict):
            return node
        return {k: v.rsplit(".", 1)[-1] if k in ("fact", "over") and isinstance(v, str) else by_property(v) for k, v in node.items()}
    case = logic(by_property(exception.get("when")))
    return any(way.get("op") == "or" and any(logic(by_property(a)) == case for a in model.as_list(way.get("args")))
               for node, _ in model.walk(after.get("require")) if node.get("op") in ("all", "any", "none") and "over" in node
               for way, _ in model.walk(node.get("args")))


def _with_sources_taken_over(before: dict, after: dict) -> dict:
    """A corrected rule that also cites what an exception cited that it now states inside its requirement."""
    held = {(s.element, s.sentence) for s, _ in model.all_sources(after)}
    moved = [e for e in before.get("exceptions") or [] if isinstance(e, dict) and e not in (after.get("exceptions") or []) and _released_in_aggregate(e, after)]
    more = [src for e in moved for src in (e["src"] if isinstance(e.get("src"), list) else [e.get("src")])
            if src and any((s.element, s.sentence) not in held for s in model.sources(src))]
    own = after.get("src")
    return {**after, "src": [*(own if isinstance(own, list) else [own] if own else []), *copy.deepcopy(more)]} if more else after


def _without_new_quotes(before: dict, after: dict) -> dict:
    """A corrected rule without the conditions and exceptions it quotes anew. A quote documents the logic and does not carry it:
    one that the text does not contain is no reason to refuse a logic that passes every check without it."""
    reading = model.as_dict(after.get("reading"))
    kept = {key: [q for q in model.as_list(reading.get(key)) if q in model.as_list(model.as_dict(before.get("reading")).get(key))]
            for key in ("conditions", "exceptions") if key in reading}
    return {**after, "reading": {**{k: v for k, v in reading.items() if k not in kept}, **{k: v for k, v in kept.items() if v}}}


def _stated_beside(exception: dict, after: dict, beside: Sequence[dict]) -> bool:
    """Whether a rule written beside the corrected one says what this exception said: it cites the same passage, and the
    two together read every fact the exception read (by its name: the path to it may have been corrected)."""
    def names(node) -> set[str]:
        return {name.rsplit(".", 1)[-1] for name in model.facts_used(node)}
    said = names({k: exception.get(k) for k in ("when", "require")}) - names(_body(after))
    cited = {s.element for s in model.sources(exception.get("src"))}
    return bool(said) and any(said <= names(_body(r)) and (not cited or cited & {s.element for s, _ in model.all_sources(r)}) for r in beside)


def _modality_against_wording(before: dict, after: dict) -> str | None:
    """A new modality that the quoted modal words cannot carry ("ist nur zulässig, wenn" carries must or must_not, never
    may): the correction reinterprets the wording instead of reading it."""
    for record in (after, before):
        reading = record.get("reading") if isinstance(record.get("reading"), dict) else {}
        modal = reading.get("modal")
        if not isinstance(modal, str) or not modal.strip():
            continue
        for language in ("de", "en"):
            carried = modal_readings(norm(modal), language)
            if carried is not None:
                if after.get("modality") not in carried:
                    return (f"changes the modality to {after.get('modality')}, which the quoted modal words ({modal[:60]!r}) "
                            f"cannot carry (they read as {' or '.join(sorted(carried))})")
                return None
    return None


def subject_change(before: dict, after: dict, entities_before: dict, entities: dict, facts: dict, scopes: list[dict]) -> str | None:
    """Why the corrected record's subject must not replace the original's, or None. A correction may move a rule to
    another object type only if that type is reachable from the rule set as it was: an object type declared before the
    correction, a subtype of one (`is`), the items of a declared relation, a subtype of a scope's subject, or the type
    whose facts the original rule already read. A newly
    declared type with none of these links (e.g. "device or assembly" invented to answer "the wording also names
    assemblies") reaches no object the other rules, scopes and facts describe, so the rule would silently never apply."""
    old, new = before.get("subject"), after.get("subject")
    if not isinstance(old, str) or not isinstance(new, str) or old == new:
        return None
    if new not in entities:
        return f"moves the rule to the undeclared object type {new}"
    if old in entities and not model.related(entities, old, new):
        # a sibling ("Arbeitsraum" to "Raum"): the rule would leave the objects it was written for and reach others. Only
        # the objects of a relation of the original type, or the type the original logic alone reads, may be meant
        reads = {n["fact"].split(".", 1)[0] for n, _ in model.walk(_body(before)) if isinstance(n.get("fact"), str)}
        via_relation = any(isinstance(d, dict) and d.get("type") == "relation" and d.get("items") == new
                           and model.is_a(entities, old, name.split(".", 1)[0]) for name, d in facts.items())
        # … or the type a condition of the original reads, when the rule still speaks of the original's objects: "every
        # machine whose assessment demands it: all its stop devices …" is the same rule, read from the other end
        still_reached = new in reads and any(isinstance(d := facts.get(name), dict) and d.get("type") in ("relation", "collection")
                                             and isinstance(d.get("items"), str) and model.related(entities, d["items"], old)
                                             for name in model.facts_used(_body(after)) if name.split(".", 1)[0] == new)
        if not via_relation and not still_reached and not (new in reads and old not in reads):
            return (f"moves the rule from {old} to {new}, another kind of object (neither is a kind of the other): the rule "
                    f"would no longer apply to {old} and would apply to every {new}. A wrong subject is corrected by the "
                    "reviewer")
    if new in entities_before:
        return None
    # the original already read facts of the new type: the correction aligns the subject with the rule's own logic
    if any(isinstance(n.get("fact"), str) and n["fact"].split(".", 1)[0] == new for n, _ in model.walk(_body(before))):
        return None
    if any(t in entities_before for t in model.lineage(entities, new)[1:]):
        return None
    if any(isinstance(d, dict) and d.get("type") == "relation" and d.get("items") == new
           and name.split(".", 1)[0] in entities_before for name, d in facts.items()):
        return None
    if any(isinstance(sc, dict) and isinstance(sc.get("subject"), str) and model.is_a(entities, new, sc["subject"]) for sc in scopes):
        return None
    governed = sorted(sc.get("id") for sc in scopes if isinstance(sc, dict) and isinstance(sc.get("subject"), str)
                      and model.is_a(entities, old, sc["subject"]))
    return (f"moves the rule from {old} to the new object type {new}, which is no subtype of a declared object type, is "
            "reached by no declared relation" + (f" and is not governed by scope {', '.join(governed)}" if governed else "")
            + ": the rule would apply to no object the rule set describes. Keep the subject (and write a second rule, or "
            "declare the new type with `is`, for the other object type the wording names)")


# ── what a correction may change on its own (the conservative policy) ───────────────────────────────────────────────────
# problems whose repair may drop a primary source (an element the document does not have, an informative one)
SOURCE_REPAIR = frozenset({"unknown_element", "unknown_sentence", "informative_primary"})
# problems of how a record is written, which a technical repair resolves. Any other problem is about what the record
# states: a correction that leaves the meaning as it was and only rewords its quotes does not resolve it, it hides it
TECHNICAL_PROBLEMS = SOURCE_REPAIR | frozenset({"quote_not_in_source", "quote_outside_sources", "schema"})
# what a changed key of a record means for the reviewer
CHANGE_OF = {"type": "type", "subject": "subject", "actor": "actor", "modality": "modality", "when": "conditions",
             "unless": "exclusions", "for": "class of objects", "exceptions": "exceptions", "target": "derogation target",
             "effect": "derogation effect", "require": "requirement", "means": "definition", "defines": "defined term",
             "governs": "provisions governed", "except": "provisions excepted", "id": "identifier"}


def changed(before: dict, after: dict) -> list[str]:
    """What a correction changes in what a record states (the keys whose meaning differs), in reviewer terms."""
    a, b = logic(before, ids=True), logic(after, ids=True)
    return sorted({CHANGE_OF.get(k, k) for k in set(a) | set(b) if a.get(k) != b.get(k)})


# words the human-readable wording may lose without losing content: function words, modal verbs and their forms
_FUNCTION_WORDS = frozenset("""
aber alle allen aller alles also auch auf aus beim bzw dabei damit dann darf dass deren derer dessen diese diesem diesen dieser
dieses durch eine einem einen einer eines etwa für gegen haben hat hier ihre ihrem ihren ihrer jede jedem jeden jeder jedes
kann können muss müssen nach nicht noch oder ohne sein seine seinem seinen seiner sich sind soll sollen sowie über unter vom
von vor wenn werden wird während zum zur zwischen also
about after also been before both each either from have into must neither only other shall should such than that their them
then there these this those under unless upon very what when where whether which while with within without would
""".split())


def _content_words(text) -> set[str]:
    """Content words of a text, by stem (the first six letters: "Arbeitsräumen" and "Arbeitsraum" are one word)."""
    words = re.findall(r"[^\W\d_]{4,}", norm(str(text or "")).lower())
    return {w[:6] for w in words if w not in _FUNCTION_WORDS}


def _dropped(before, after) -> set[str]:
    """The content words (stems) of `before` that `after` no longer has, also not inside a compound ("Abstand zum Ufer"
    rewritten as "Uferabstand" loses nothing)."""
    kept = norm(str(after or "")).lower()
    return {w for w in _content_words(before) - _content_words(after) if w not in kept}


def _reading_quotes(reading) -> str:
    """The quotes a record's `reading` gives for its conditions and exceptions."""
    if not isinstance(reading, dict):
        return ""
    out = []

    def walk(node):
        if isinstance(node, str):
            out.append(node)
        elif isinstance(node, list):
            for x in node:
                walk(x)
        elif isinstance(node, dict):
            for x in node.values():
                walk(x)
    for key in ("conditions", "exceptions", "unless"):
        walk(reading.get(key))
    return " ".join(out)


def narrowed(before: dict, after: dict, provision: str = "", beside: Sequence[dict] = ()) -> list[str]:
    """What a correction drops from how a record is documented that the provision states: content words of its
    human-readable `text`, or of the quotes its `reading` gives for conditions and exceptions ("In Arbeitsräumen und
    Sanitärräumen …" rewritten to "In Arbeitsräumen …", "auf Baustellen" removed). Such a rewrite may only make the text
    match an incomplete logic: it narrows the requirement the reviewer reads, so it is no technical repair. Without the
    provision's text every dropped content word counts. What a rule written `beside` it says is not dropped."""
    source = _content_words(provision) if provision else None
    out = []
    texts = " ".join(str(r.get("text") or "") for r in (after, *beside))
    text_dropped = _dropped(before.get("text"), texts)
    if source is not None:
        text_dropped &= source
    if text_dropped:
        out.append("human-readable wording")
    reading_dropped = _dropped(_reading_quotes(before.get("reading")), " ".join([texts, *(_reading_quotes(r.get("reading")) for r in (after, *beside))]))
    if source is not None:
        reading_dropped &= source
    if reading_dropped:
        out.append("quoted conditions or exceptions")
    return out


# problems that ask to state more of the wording (never to remove or reinterpret); a lexical one counts when confirmed
COMPLETING = frozenset({"condition_not_in_logic", "condition_only_as_question", "exception_not_in_logic", "alternative_not_integrated",
                        "alternative_as_rule", "qualifier_not_in_logic", "cases_without_default", "list_item_not_in_logic",
                        "list_not_in_logic", "special_case_not_excepted", "waiver_not_excepted", "necessity_not_in_logic",
                        "condition_only_quoted", "exception_only_quoted", "exception_left_out",
                        "source_value_missing", "description_only", "missing_condition", "incomplete_exception", "missing_requirement"})


def _embeds(old, new) -> bool:
    """Whether expression `new` holds everything `old` holds: the same expression, or `old` (each of its conjuncts) is
    a conjunct of an `and` in `new`, or the same operation whose operands embed one by one (a criterion added inside
    `all` over a list)."""
    if logic(old) == logic(new):
        return True
    if isinstance(new, dict) and new.get("op") == "and" and isinstance(new.get("args"), list):
        parts = old["args"] if isinstance(old, dict) and old.get("op") == "and" and isinstance(old.get("args"), list) else [old]
        return all(any(_embeds(part, operand) for operand in new["args"]) for part in parts)
    if isinstance(old, dict) and isinstance(new, dict) and isinstance(old.get("op"), str) and old.get("op") == new.get("op") \
            and isinstance(old.get("args"), list) and isinstance(new.get("args"), list) and len(old["args"]) == len(new["args"]) \
            and all(old.get(k) == new.get(k) for k in ("over", "as", "bounds")):
        return all(_embeds(a, b) for a, b in zip(old["args"], new["args"]))
    return False


def adds_only(before: dict, after: dict) -> bool:
    """Whether a corrected rule only adds to the original: the same kind of rule about the same object, every condition,
    every part of the requirement and every exception of the original still there, and at least one more. In a
    prohibition the forbidden state itself must be unchanged (a conjunct added to it would forbid less)."""
    if any(before.get(k) != after.get(k) for k in ("type", "subject", "actor", "modality", "defines", "target", "effect")) \
            or logic(before.get("means")) != logic(after.get("means")):
        return False
    if "when" in before and not ("when" in after and _embeds(before["when"], after["when"])):
        return False
    if before.get("modality") in ("must_not", "should_not"):
        if logic(before.get("require")) != logic(after.get("require")):
            return False
    elif "require" in before and not ("require" in after and _embeds(before["require"], after["require"])):
        return False
    kept = [logic(e) for e in after.get("exceptions") or []]
    if any(logic(e) not in kept for e in before.get("exceptions") or []):
        return False
    return bool(changed(before, after))


def technical(before: dict, after: dict, codes: set[str] = frozenset()) -> bool:
    """Whether a correction only repairs how a record is written: it states the same (`changed` is empty) and cites the
    same provisions as its own wording (a primary source it drops was reported as unknown or informative). Which
    provisions a record states decides which scopes govern it, so a new or moved primary source is no technical repair."""
    if changed(before, after):
        return False
    was = {s.element for s in model.sources(before.get("src")) if s.role == "primary"}
    now = {s.element for s in model.sources(after.get("src")) if s.role == "primary"}
    return now == was or (now < was and bool(codes & SOURCE_REPAIR))


# ── applying a patch ──────────────────────────────────────────────────────────────────────────────────────────────────
def _codes(findings: list[dict], target: str, kind: str, ruleset: dict) -> list[tuple[str, str]]:
    """(severity, code) of every problem the deterministic checks report for one rule or scope."""
    return [(p["severity"], p["code"]) for p in problems(findings, [], ruleset, every=True) if p["target"] == target and p["kind"] == kind]


def _path_relations(name: str, facts: dict) -> set[str]:
    """The declared relations a fact path `a.b.c` is read through (`a.b`, then the relation of its object, …). The
    last step may be a fact another part declares: the relations of this part are used all the same."""
    out, steps = set(), name.split(".")
    owner = steps[0]
    for step in steps[1:-1]:
        decl = facts.get(f"{owner}.{step}")
        if not isinstance(decl, dict) or not isinstance(decl.get("items"), str):
            break
        out.add(f"{owner}.{step}")
        owner = decl["items"]
    return out


def _used_names(part: Part) -> tuple[set[str], set[str]]:
    from odos.rule_json.review import read_facts
    probe = {"facts": part.facts, "entities": part.entities}
    facts = set()
    for record in [*part.rules, *part.scopes]:
        facts |= read_facts(model.stated(record), probe)
        if isinstance(record.get("defines"), str) and "." in record["defines"]:
            facts.add(record["defines"])
    for name in list(facts):
        facts |= _path_relations(name, part.facts)
    entities = {r.get("subject") for r in [*part.rules, *part.scopes] if isinstance(r.get("subject"), str)}
    entities |= {r["defines"] for r in part.rules if isinstance(r.get("defines"), str) and "." not in r["defines"]}
    for name in facts:
        entities.add(name.split(".", 1)[0])
        if isinstance((part.facts.get(name) or {}).get("items"), str):
            entities.add(part.facts[name]["items"])
    for name in list(entities):
        entities |= set(model.lineage(part.entities, name))
    return facts, entities


def _whole_labels(added: dict, declared: dict, rules: dict[str, dict], corrected: dict[str, dict]) -> dict:
    """The facts a reply declares, those that take the place of another fact with that one's label where their own only leaves
    words of it out: "Name angegeben" of the device in place of "Name auf dem Gerät angegeben" of its maker says less than the text."""
    out = dict(added)
    for rid, after in corrected.items():
        full: dict[str, list[str]] = {}
        before = model.facts_used(_body(rules.get(rid) or {}))
        came, gone = model.facts_used(_body(after)) & added.keys(), before - model.facts_used(_body(after))
        for name in sorted(came if before else ()):
            words = _content_words(added[name].get("label"))
            fuller = [declared[g].get("label") for g in sorted(gone & declared.keys()) if declared[g].get("type") == added[name].get("type")
                      and words and words < _content_words(declared[g].get("label"))]
            if len(set(fuller)) == 1:
                full.setdefault(fuller[0], []).append(name)
        out.update({names[0]: {**added[names[0]], "label": label} for label, names in full.items() if len(names) == 1})  # not one for each of its words
    return out


def _level(codes: list[tuple[str, str]]) -> int:
    """How wrong a record is by its findings: 2 it cannot be evaluated, 1 its logic states something else than its wording
    (`DECISIVE`), 0 neither."""
    return 2 if any(severity == "invalid" for severity, _ in codes) else int(any(code in DECISIVE for _, code in codes))


def _first_sentences(items: list[dict], codes: list[str]) -> str:
    """What the checks said about these problems, one short sentence each, for the reviewer."""
    said = [re.split(r"(?<=[a-z)`\"])[.:;](?:\s|$)", p["message"], maxsplit=1)[0].strip() for p in items if p["code"] in codes]
    return "; ".join(dict.fromkeys(said))


def apply(part: Part, patch: Part, patch_rejected: list[dict], declined: list, requested: list[dict], check,
          provision=None, candidates: list[dict] = (), headings=None) -> tuple[Part, list[dict]]:
    """`part` with the corrections of `patch` that pass the guards and that the policy above takes, and what became of each
    requested record.

    `requested`: the problems the request named (`problems`). `check(part)` returns (findings, ruleset) of a part under
    the deterministic checks. `provision(record)`: the text of the provision a record belongs to (`provision_text`);
    `headings(record)`: the titles around it (`heading_text`).
    `patch_rejected`: the records of the reply the schema rejected (rules and scopes, each {id, reasons}); `candidates`:
    the part's records the schema had rejected before (to compare a schema repair with). Returns the new part and one
    outcome per requested rule, scope or passage: {target, kind, problems, outcome: applied | suggested | rejected | declined |
    not_returned, reason, resolved}; a suggested one carries `suggestion` (the corrected record), `changes` (what it
    changes) and `declarations` (the names it declares that the rule set does not have)."""
    by_target: dict[tuple[str, str], list[dict]] = {}
    for p in requested:
        by_target.setdefault((p["kind"], p["target"]), []).append(p)
    added_entities = {n: d for n, d in patch.entities.items() if n not in part.entities}
    added_facts = _whole_labels({n: d for n, d in patch.facts.items() if n not in part.facts}, part.facts,
                                {str(r.get("id")): r for r in part.rules}, {str(r.get("id")): r for r in patch.rules if isinstance(r, dict)})
    # a declared unit that is none ("Q", the symbol of a quantity) is the defect itself, and a fact the first answer did not
    # declare is a guess of the system: the declaration of the reply replaces both
    mended = {n: d for n, d in patch.facts.items() if no_unit(part.facts.get(n)) and not no_unit(d) or n in part.guessed}
    redeclared = sorted(n for n, d in {**patch.entities, **patch.facts}.items() if n not in mended
                        and n in {**part.entities, **part.facts} and {**part.entities, **part.facts}[n] != d)
    base = replace(part, entities={**part.entities, **added_entities}, facts={**part.facts, **added_facts, **mended},
                   guessed=part.guessed - mended.keys() | patch.guessed)
    base_findings, base_ruleset = check(part)
    new_rules = {str(r.get("id")): r for r in patch.rules if isinstance(r, dict)}
    new_scopes = {s.get("id"): s for s in patch.scopes if isinstance(s, dict)}
    not_valid = {r.get("id"): r for r in patch_rejected if r.get("id")}
    declined_by = {d[key]: str(d.get("reason") or "")[:300] for d in declined if isinstance(d, dict)
                   for key in ("passage", "scope", "rule") if isinstance(d.get(key), str)}
    old_rules = {r.get("id"): r for r in part.rules}
    old_scopes = {s.get("id"): s for s in part.scopes}
    # what a convention disregards is left out in the rule that measures, not in the convention itself: a changed rule of the
    # reply that now reads what the convention defines answers the problem named for the convention (`of`)
    for (_, convention), items in list(by_target.items()):
        asked = [p for p in items if p["code"] == "convention_not_applied"]
        name = (old_rules.get(convention) or {}).get("defines") if asked else None
        for rid, r in new_rules.items() if name else ():
            if rid in old_rules and ("rule", rid) not in by_target and name in model.facts_used(_body(r)) - model.facts_used(_body(old_rules[rid])):
                by_target[("rule", rid)] = [{**p, "target": rid, "of": convention} for p in asked]
    # rules under an ID nobody asked for: rules of their own beside a corrected one, or for a passage without a rule
    spare = {rid: r for rid, r in new_rules.items() if rid not in old_rules and ("rule", rid) not in by_target}

    def swapped(source: Part, kind: str, target: str, record: dict) -> Part:
        if kind == "rule":
            rules = [record if r.get("id") == target else r for r in source.rules]
            return replace(source, rules=rules if target in old_rules else [*rules, record])
        scopes = [record if s.get("id") == target else s for s in source.scopes]
        return replace(source, scopes=scopes if target in old_scopes or any(s.get("id") == target for s in source.scopes) else [*scopes, record])

    def beside(record: dict) -> list[dict]:
        """Takes the spare rules that state a part of the passage of `record`."""
        cited = set(model.primary_elements(record))
        return [spare.pop(rid) for rid in [rid for rid, r in spare.items() if cited & set(model.primary_elements(r))]]

    def codes_of(findings: list[dict], target: str, kind: str, ruleset: dict) -> list[tuple[str, str]]:
        """The problems of a record, with those of a convention it answers."""
        about = {(p["of"], p["code"]) for p in by_target.get((kind, target), []) if "of" in p}
        return _codes(findings, target, kind, ruleset) + [
            (severity, code) for of, asked in sorted(about) for severity, code in _codes(findings, of, "rule", ruleset) if code == asked]

    def said(code: str, target: str, findings: list[dict], at: str = "") -> str | None:
        """What a check says about a rule, if it did not say it of the first version."""
        def first(found: list[dict]) -> str | None:
            return next((f["message"] for f in found if f["code"] == code and f["rule"] == target and str(f["path"]).strip("/").startswith(at)), None)
        return None if first(base_findings) else first(findings)

    language = str((base_ruleset.get("document") or {}).get("language") or "").split("-")[0].lower()
    outcomes: list[dict] = []
    accepted: list[tuple[str, str, dict, list[dict]]] = []  # kind, target, the corrected record, the rules written beside it
    marks: dict[str, str] = {}  # rule -> what the reviewer is told about a correction that changed what the rule states
    for (kind, target), items in by_target.items():
        if kind == "statement_missing" and not _citing(new_scopes, old_scopes, target):
            continue  # after the corrections: one of them may state the passage
        # what the problems permit: an unconfirmed lexical finding permits adding only
        codes = {p["code"] for p in items if p.get("confirmed", True)}
        outcome: dict[str, Any] = {"target": target, "kind": kind, "problems": sorted({p["code"] for p in items})}
        outcomes.append(outcome)
        if kind in ("scope_missing", "statement_missing"):
            outcome.update(_new_scope(base, base_findings, target, items[0]["code"], new_scopes, old_scopes, check, accepted))
            continue
        original = (old_rules if kind == "rule" else old_scopes).get(target)
        record = (new_rules if kind == "rule" else new_scopes).get(target)
        if record is None:
            if target in not_valid:
                outcome.update(outcome="rejected", reason=f"the corrected {kind} is not valid Rule JSON 3.0: "
                               + ("; ".join(not_valid[target].get("reasons", [])[:2]) or "it does not match the schema"))
            elif target in declined_by:
                outcome.update(outcome="declined", reason=declined_by[target])
            else:
                outcome.update(outcome="not_returned", reason="the reply does not contain it")
            continue
        if original is None and kind == "scope":
            outcome.update(outcome="rejected", reason="the part has no such scope")
            continue
        if original is not None and model_equal(original, record):
            outcome.update(outcome="declined", reason=declined_by.get(target) or "returned unchanged")
            continue
        own = beside(original) if original is not None and kind == "rule" and (
            codes & MAY_SPLIT or len(record.get("exceptions") or []) < len(original.get("exceptions") or [])) else []
        before = codes_of(base_findings, target, kind, base_ruleset) if original is not None else [("invalid", "schema")]
        if original is not None and kind == "rule" and codes & ITEM_READ_OUTSIDE:
            record = _with_sources_taken_over(original, record)
        for attempt in (record, _without_new_quotes(original, record) if original is not None and kind == "rule" else record):
            candidate = swapped(base, kind, target, attempt)
            candidate = replace(candidate, rules=[*candidate.rules, *own])
            findings, ruleset = check(candidate)
            after = codes_of(findings, target, kind, ruleset)
            introduced = sorted({code for _, code in after} - {code for _, code in before})
            if introduced != ["quote_not_in_source"]:
                record = attempt
                break
        resolved = sorted({code for _, code in before} - {code for _, code in after})
        if original is None:
            # a candidate the schema had rejected: a valid rule is kept unless its logic is invalid; what the checks
            # still find stays on it for the reviewer
            invalid = sorted({code for severity, code in after if severity == "invalid"})
            if invalid:
                outcome.update(outcome="rejected", reason=f"the corrected rule has invalid logic: {', '.join(invalid[:4])}")
            else:
                outcome.update(outcome="applied", resolved=["schema"], remaining=sorted({code for _, code in after}))
                candidate_record = next((c.get("candidate") for c in candidates if c.get("id") == target
                                         and isinstance(c.get("candidate"), dict)), None)
                if candidate_record is None or changed(candidate_record, record):
                    outcome["changes"] = changed(candidate_record, record) if candidate_record is not None else ["written anew"]
                    # the first version was not valid, so there is no original to keep: the rule is the model's second answer
                    marks[target] = ("Written anew by the correction, because the first version was not valid Rule JSON 3.0 ("
                                     + ", ".join(outcome["problems"]) + "). Confirm it against the source.")
                else:
                    outcome["technical"] = True
                accepted.append((kind, target, record, []))
        elif introduced and not (_level(after) < _level(before) and set(introduced) <= QUESTIONS):
            # ... unless the original could not be evaluated, or stated something else than its wording, and all the
            # correction adds are word-pattern findings: a sound rule with a question for the reviewer is worth more
            outcome.update(outcome="rejected", reason=f"the correction introduces {', '.join(introduced[:4])}")
        elif (faults := sorted({c for r in own for c in _faults(findings, str(r.get("id")), ruleset)})):
            outcome.update(outcome="rejected", reason=f"the rule written beside it ({', '.join(str(r.get('id')) for r in own)}) has "
                                                      f"{', '.join(faults[:4])}")
        elif (value := said("value_not_stated", target, findings)) and _level(before) < 2:
            # (a rule that could not be evaluated may be written in another unit: the finding stays on it for the reviewer)
            outcome.update(outcome="rejected", reason=f"in the corrected rule {value}")
        elif kind == "scope" and _reach(original) != _reach(record) and (left := sorted({code for _, code in after} & SCOPE_FORM)):
            # a scope that reaches other provisions or objects than before must be right in form: half a change (the
            # whole document under the condition of a class) restricts rules the statement does not restrict
            outcome.update(outcome="rejected", reason="the correction changes what the scope reaches, but its form is still "
                                                      f"reported ({', '.join(left)}): the original stays, with its findings")
        elif (why := regression(original, record, codes, added_facts, base.facts, provision(original) if provision else "",
                                {p["code"] for p in items}, own)):
            outcome.update(outcome="rejected", reason="the correction " + why)
        elif (why := subject_change(original, record, {**(base_ruleset.get("entities") or {}), **part.entities},
                                    {**(ruleset.get("entities") or {}), **base.entities},
                                    {**(ruleset.get("facts") or {}), **base.facts}, list(ruleset.get("scopes") or base.scopes))):
            outcome.update(outcome="rejected", reason="the correction " + why)
        elif not resolved and len(after) >= len(before) and not any(p["origin"] == "source_check" for p in items):
            outcome.update(outcome="rejected", reason="the correction resolves none of the problems")
        else:
            outcome.update(resolved=resolved, remaining=sorted({code for _, code in after}))
            hidden = sorted(set(resolved) - TECHNICAL_PROBLEMS)
            # a rewrite of the wording that drops what the provision states narrows the requirement the reviewer reads
            # (it can make the text match a logic that misses part of it): never applied by itself
            lost = narrowed(original, record, " ¶ ".join(f(original) for f in (provision, headings) if f), own)
            changes = changed(original, record) or lost or ["provisions cited"]
            errors = sorted({code for _, code in before} & DECISIVE)
            asked_for = {p["code"] for p in items}
            doubt = None
            if kind == "rule" and asked_for <= ASKS_FOR_A_CASE:
                doubt = value and f"is not certain: {value}" or unclear(original, record, asked_for, {**(ruleset.get("facts") or {}), **base.facts}, language) \
                    or said("condition_not_grounded", target, findings, at="when") and "adds a condition that names nothing the wording names"
            if technical(original, record, codes) and not own and not lost:
                if hidden:
                    outcome.update(outcome="rejected", reason="the correction rewrites only how the record is documented (its "
                                                              f"quotes or wording), which does not resolve {', '.join(hidden[:4])}: "
                                                              "the original stays with its findings")
                    outcome.pop("resolved", None)
                else:
                    outcome.update(outcome="applied", technical=True)
                    accepted.append((kind, target, record, []))
            elif kind == "rule" and not doubt and (repairs := sorted({c for sev, c in before if sev == "invalid"})) \
                    and not any(sev == "invalid" for sev, _ in after):
                # the original has invalid logic: it can be neither evaluated nor exported, so nothing usable is lost.
                # The correction is valid, passed every guard above (it drops no value, condition or exception, moves
                # to no other kind of object, introduces no finding) and replaces it, marked for the reviewer; the
                # original stays in the report
                outcome.update(outcome="applied", changes=changes, repairs=repairs, replaced=copy.deepcopy(original))
                marks[target] = ("Corrected by a second request, because the first version had invalid logic (" + ", ".join(repairs)
                                 + ") and could not be evaluated. The correction changes the " + ", ".join(changes)
                                 + ". Confirm it against the source.")
                accepted.append((kind, target, record, own))
            elif kind == "rule" and not doubt and not lost and not own and adds_only(original, record) and (completed := sorted(
                    {p["code"] for p in items if p.get("confirmed", True) and p["code"] in COMPLETING} - {code for _, code in after})):
                # the correction states more of the wording (a condition, an exception, a part of the requirement) and
                # keeps every operand of the original: what a confirmed problem asked for, nothing reinterpreted
                outcome.update(outcome="applied", changes=changes, completes=completed, replaced=copy.deepcopy(original))
                marks[target] = ("Completed by a second request (" + ", ".join(completed) + "): it adds to the " + ", ".join(changes)
                                 + " and keeps every part of the first version. Confirm the addition against the source.")
                accepted.append((kind, target, record, []))
            elif kind == "rule" and not doubt and not lost and errors and not _level(after):
                # the logic of the original states something else than its wording, by a check of the logic (`DECISIVE`);
                # the correction no longer does, and passed every guard above. Keeping a rule known to be wrong in the
                # draft and the right one in a suggestion would only make the reviewer do the exchange
                outcome.update(outcome="applied", changes=changes, corrects=errors, replaced=copy.deepcopy(original))
                marks[target] = ("Corrected by a second request, because of what a check found in the first version ("
                                 + _first_sentences(items, errors) + "). The correction changes the " + ", ".join(changes)
                                 + (f", and {', '.join(str(r.get('id')) for r in own)} states the other part of the passage" if own else "")
                                 + ". Confirm it against the source.")
                accepted.append((kind, target, record, own))
            elif own:
                outcome.update(outcome="rejected", reason=f"the correction moves a part of the {kind} into {', '.join(str(r.get('id')) for r in own)}, "
                                                          "and the two together do not say all of the original")
            else:
                # what the record states would change: never automatically, only by the reviewer
                outcome.update(outcome="suggested", changes=changes, suggestion=copy.deepcopy(record),
                               declarations=_declarations(record, added_entities, added_facts, base),
                               reason=f"the correction {doubt or 'changes the ' + ', '.join(changes) + ' of the ' + kind}: kept as a suggestion "
                                      "for the reviewer, the original stays with its findings")

    applied_in = {p["of"]: target for kind, target, _, _ in accepted for p in by_target.get((kind, target), []) if "of" in p}
    for outcome in outcomes:
        if outcome["target"] in applied_in and outcome["outcome"] in ("declined", "not_returned"):
            outcome.update(outcome="applied", resolved=["convention_not_applied"], reason=f"{applied_in[outcome['target']]} now leaves it out")

    result = base
    for kind, target, record, own in accepted:
        record = copy.deepcopy(record)
        if kind == "rule" and target in marks:
            record.setdefault("review", {}).setdefault("ambiguities", []).append({"about": "other", "text": marks[target]})
        elif kind == "rule":
            names = sorted({p["code"] for p in by_target[(kind, target)]})
            fixed = [n for n in names if n in TECHNICAL_PROBLEMS]
            still = [n for n in names if n not in TECHNICAL_PROBLEMS]
            record.setdefault("review", {}).setdefault("notes", []).append(
                "Technical repair by the correction" + (f" ({', '.join(fixed)})" if fixed else " (wording only)")
                + ": what the rule states is unchanged." + (f" Not resolved by it: {', '.join(still)}." if still else ""))
        result = swapped(result, kind, target, record)
        for rule in own:
            result = _added(result, rule, f"Written by a second request as a rule of its own, beside {target}.")
        if own:
            next(o for o in outcomes if (o["kind"], o["target"]) == (kind, target))["rules"] = [r.get("id") for r in own]
    # the accepted corrections together must not be worse than each alone (two of them may interact)
    if accepted:
        findings, ruleset = check(result)
        for kind, target, _, own in accepted:
            before = {c for _, c in codes_of(base_findings, target, kind, base_ruleset)}
            worse = sorted({c for s, c in _codes(findings, target, kind, ruleset) if s == "invalid"} - before)
            if worse and (old_rules if kind == "rule" else old_scopes).get(target) is not None:
                result = swapped(result, kind, target, (old_rules if kind == "rule" else old_scopes)[target])
                written = {r.get("id") for r in own}
                result = replace(result, rules=[r for r in result.rules if r.get("id") not in written])
                for outcome in outcomes:
                    if outcome["target"] == target and outcome["kind"] == kind:
                        outcome.update(outcome="rejected", reason=f"together with the other corrections it introduces {', '.join(worse[:3])}")
                        for key in ("resolved", "repairs", "completes", "corrects", "replaced", "changes", "technical", "rules"):
                            outcome.pop(key, None)
    answered = {o["target"] for o in outcomes if o["kind"] == "statement_missing"}  # by a scope
    if wanted := [target for kind, target in by_target if kind == "statement_missing" and target not in answered]:
        result, answers = _new_statements(result, wanted, spare, declined_by, check)
        outcomes += [{"target": t, "kind": "statement_missing", "problems": ["uncited_normative"], **answers[t]} for t in wanted]
    facts_used, entities_used = _used_names(result)
    result = replace(result,
                     facts={n: d for n, d in result.facts.items() if n in part.facts or n in facts_used},
                     entities={n: d for n, d in result.entities.items() if n in part.entities or n in entities_used})
    if redeclared:
        outcomes.append({"target": None, "kind": "declarations", "outcome": "ignored",
                         "reason": f"the reply declares {', '.join(redeclared[:6])} differently; declared names are not changed by a correction"})
    extra = sorted([*spare, *(rid for rid in new_rules if rid in old_rules and ("rule", rid) not in by_target)])
    asked_scopes = {t for (k, t, _, _) in accepted if k == "scope"} | {t for (k, t) in by_target if k == "scope"}
    extra_scopes = sorted(str(sid) for sid, s in new_scopes.items() if sid not in asked_scopes
                          and not (sid in old_scopes and model_equal(old_scopes[sid], s)))
    if extra_scopes:
        outcomes.append({"target": None, "kind": "scopes", "outcome": "ignored",
                         "reason": f"the reply also returns the scope(s) {', '.join(extra_scopes[:4])}, which no problem asks for; "
                                   "no scope is added or changed for it"})
    if extra:
        outcomes.append({"target": None, "kind": "rules", "outcome": "ignored",
                         "reason": f"the reply also returns {', '.join(map(str, extra[:8]))}, which no problem names; they are not changed"})
    return result, outcomes


def _faults(findings: list[dict], rule: str, ruleset: dict) -> list[str]:
    """What keeps a new rule of a reply out: invalid logic, or logic that states something else than its wording."""
    return sorted({code for severity, code in _codes(findings, rule, "rule", ruleset) if severity == "invalid" or code in DECISIVE})


def _added(part: Part, rule: dict, note: str) -> Part:
    rule = copy.deepcopy(rule)
    rule.setdefault("review", {}).setdefault("notes", []).append(note)
    return replace(part, rules=[*part.rules, rule])


def _new_statements(part: Part, wanted: list[str], spare: dict[str, dict], declined_by: dict, check) -> tuple[Part, dict[str, dict]]:
    """The rules of a reply for passages no rule stated, and what became of each passage. A rule is taken when it states
    something of the passage no rule stated, its logic is sound, no rule of the part says the same and a duty is quoted with
    more than a "where necessary". What it leaves out of its wording (`COMPLETING`) stays on it as a finding: the reviewer has
    more of it than of a passage without a rule. A passage no rule cited is one finding, however many statements it makes:
    every sound rule of the reply is taken for it."""
    def unstated(findings: list[dict]) -> dict[str, int]:
        elements = [f.get("element") for f in findings if f["code"] == "uncited_normative"]
        return {t: elements.count(t) for t in wanted}

    findings, _ = check(part)
    cited = [e for r in part.rules for e in model.primary_elements(r)]
    unread = {t for t in wanted if not any(model.within(e, t) or model.within(t, e) for e in cited)}
    left, invalid = unstated(findings), {(f["code"], f.get("rule")) for f in findings if f["category"] == "invalid_logic"}
    known = {statement(r): r.get("id") for r in part.rules}
    written: dict[str, list[str]] = {}
    refused: dict[str, str] = {}
    for rid, rule in list(spare.items()):
        cited = model.primary_elements(rule)
        about = [t for t in wanted if any(model.within(e, t) or model.within(t, e) for e in cited)]
        if not about:
            continue
        del spare[rid]
        findings, ruleset = check(replace(part, rules=[*part.rules, rule]))
        now = unstated(findings)
        stated = [t for t in about if now[t] < left[t] or t in unread]
        faults = [c for c in _faults(findings, rid, ruleset) if c not in COMPLETING] or sorted({code for code, _ in {
            (f["code"], f.get("rule")) for f in findings if f["category"] == "invalid_logic"} - invalid})
        modal = norm(model.as_dict(rule.get("reading")).get("modal")).strip(" ,.;:")
        if statement(rule) in known:
            why = f"says the same as {known[statement(rule)]}"
        elif rule.get("type") == "requirement" and WHERE_NECESSARY.fullmatch(modal):
            why = f"quotes no word that demands anything ({modal!r})"
        elif faults:
            why = f"has {', '.join(faults[:3])}"
        elif not stated:
            why = "does not state the passage"
        else:
            part = _added(part, rule, "Written by a second request: no rule of the first answer stated this passage.")
            left, known[statement(rule)] = now, rid
            for t in stated:
                written.setdefault(t, []).append(rid)
            continue
        refused.update({t: f"the new rule {rid} {why}" for t in about})
    answers = {}
    for t in wanted:
        if t in written:
            answers[t] = {"outcome": "applied", "rules": written[t], "resolved": [] if left[t] else ["uncited_normative"],
                          "remaining": ["uncited_normative"] if left[t] else [], **({"reason": refused[t]} if t in refused else {})}
        elif not left[t]:
            answers[t] = {"outcome": "applied", "resolved": ["uncited_normative"], "reason": "a corrected rule states it"}
        elif t in declined_by:
            answers[t] = {"outcome": "declined", "reason": declined_by[t]}
        else:
            answers[t] = {"outcome": "rejected", "reason": refused[t]} if t in refused else \
                {"outcome": "not_returned", "reason": "the reply has no rule that states it"}
    return part, answers


def _declarations(record: dict, added_entities: dict, added_facts: dict, base: Part) -> dict:
    """The declarations of the reply that a suggested record needs and the part does not have."""
    from odos.rule_json.review import read_facts
    probe = {"facts": base.facts, "entities": base.entities}
    read = read_facts(model.stated(record), probe)
    facts = {n for n in read | {r for name in read for r in _path_relations(name, base.facts)} if n in added_facts}
    if isinstance(record.get("defines"), str) and record["defines"] in added_facts:
        facts.add(record["defines"])
    entities = {n.split(".", 1)[0] for n in facts} | {added_facts[n]["items"] for n in facts if isinstance(added_facts[n].get("items"), str)}
    if isinstance(record.get("subject"), str):
        entities.add(record["subject"])
    entities = {e for name in entities for e in model.lineage(base.entities, name) if e in added_entities}
    return {"entities": {n: added_entities[n] for n in sorted(entities)}, "facts": {n: added_facts[n] for n in sorted(facts)}}


def _citing(new_scopes: dict, old_scopes: dict, element: str) -> list[dict]:
    """The new scopes of a reply that cite a provision."""
    return [s for sid, s in new_scopes.items() if sid not in old_scopes
            and any(model.within(src.element, element) for src, _ in model.all_sources(s))]


def _new_scope(base: Part, base_findings: list[dict], element: str, code: str, new_scopes: dict, old_scopes: dict, check,
               accepted: list) -> dict:
    """A new scope for an applicability provision no scope cited (`scope_missing`), or for a passage no record stated
    (`uncited_normative`): taken when it cites the provision, is valid, makes the finding (`code`) disappear and adds no
    invalid logic anywhere in the part."""
    offered = _citing(new_scopes, old_scopes, element)
    if not offered:
        return {"outcome": "not_returned", "reason": f"the reply contains no new scope that cites {element}"}
    record = offered[0]
    candidate = replace(base, scopes=[*base.scopes, record])
    findings, _ = check(candidate)
    before = {(f["code"], f.get("rule"), f.get("path")) for f in base_findings if f["category"] == "invalid_logic"}
    worse = sorted({f["code"] for f in findings if f["category"] == "invalid_logic"
                    and (f["code"], f.get("rule"), f.get("path")) not in before and f["code"] != "scope_missing"})
    if any(f["code"] == code and f.get("element") == element for f in findings):
        return {"outcome": "rejected", "reason": f"scope {record.get('id')} does not cite {element} as its wording"}
    if worse:
        return {"outcome": "rejected", "reason": f"the new scope {record.get('id')} introduces {', '.join(worse[:4])}"}
    accepted.append(("scope", record.get("id"), record, []))
    return {"outcome": "applied", "resolved": [code], "scope": record.get("id"),
            "remaining": sorted({f["code"] for f in findings if f.get("rule") is None and f.get("path", "").startswith(f"/scopes/{len(base.scopes)}")})}


def model_equal(a: dict, b: dict) -> bool:
    """Whether two records say the same (review metadata aside)."""
    strip = lambda r: {k: v for k, v in r.items() if k != "review"}  # noqa: E731
    return strip(a) == strip(b)
