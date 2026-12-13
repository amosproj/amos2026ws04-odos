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

Since the targeted benchmark of 2026-12-04 (two corrections there made faithful rules wrong):

* a new modality must be one the quoted modal words can carry ("ist nur zulässig, wenn" carries must or must_not, never
  may);
* a new subject must be reachable from the rule set as it was (`subject_change`): a declared object type, a subtype of
  one, the items of a declared relation, or a subtype of a scope's subject.

Since the prompt-15 benchmark of 2026-12-04 (two corrections there moved faithful rules to another kind of object), the
policy is conservative: a correction that passes the guards replaces the original **only if it is a technical repair**
(`technical`): what the record states (its type, subject, actor, modality, conditions, exceptions, derogation, scope
reach, thresholds, units of the same quantity, requirement) is unchanged, and it cites the same provisions; it may fix
sources, quotes, wording and declarations. Every other correction, additive ones included, is a **suggestion**
(outcome `suggested`): the original stays with its findings and source-check questions, and the corrected record goes to
the reviewer, who may take it over as an edit. A record the schema had rejected (there is no original in the rule set)
is taken when the correction makes it valid; if it states something else than the rejected candidate, it carries an open
question, so that it is never classified "no issues". A new scope for a provision no scope cited (`scope_missing`) is
taken, because a governing scope must be accepted in the review before any rule it governs is exported. A correction
that moves a rule to an object type that is neither a kind of the original one nor one of its kinds (a sibling) is
rejected (`subject_change`).

Otherwise the original stays, with its findings, and the report says why the correction was not taken. The guards are
deterministic. They cannot tell whether an accepted correction is right, only that it is not one of the known ways of
making a problem disappear; an accepted correction is marked on the rule for the reviewer."""

from __future__ import annotations

import copy
import re
from dataclasses import replace

from odos.rule_json import model, units
from odos.rule_json.fidelity import (
    MARKERS, Wording, _plain, _roots, _shares, condition_words, conjuncts, grounded, modal_readings, norm, qualifies, quoted_in,
)
from odos.llm.extraction.vocabulary import Part

# findings of the deterministic checks that a correction request carries besides invalid logic
CORRECTABLE = frozenset({
    "negated_prohibition", "inverted_limit", "condition_as_requirement", "condition_not_in_logic", "condition_only_as_question", "condition_not_grounded",
    "exception_not_in_logic", "quote_not_in_source", "quote_outside_sources", "modality_wording", "convention_as_duty",
    "known_relation", "exclusion_unresolved", "boolean_for_object", "list_not_in_logic", "source_value_missing",
    "description_only", "alternative_not_integrated", "quantifier_not_expressed", "unconditional_derogation",
    "scope_as_obligation", "cardinality_fixed",
    # since 2026-12-04 (`odos.rule_json.completeness`)
    "exclusions_incomplete", "exclusion_not_stated", "exclusion_fact_as_condition", "list_item_not_in_logic",
    "convention_not_applied", "derogation_never_applies", "exception_never_applies",
    # the form of a scope (stabilization 2026-12-04)
    "scope_governs_own_provision", "scope_allow_list_missing", "scope_condition_without_class", "scope_class_without_condition",
    # since 2026-12-12: what the wording states beside the requirement
    "alternative_as_rule", "qualifier_not_in_logic", "cases_without_default",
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
# lexical findings whose correction removes or reinterprets: never sent unconfirmed
SUBTRACTIVE = frozenset({"condition_not_grounded", "exclusion_not_stated", "modality_wording", "convention_as_duty"})
# lexical findings with too many false alarms to ask for a correction on the word pattern alone
NEEDS_CONFIRMATION = SUBTRACTIVE | frozenset({"qualifier_not_in_logic"})
# word-pattern findings that ask a question about the wording and say nothing against the logic: a correction that
# makes an invalid rule valid may bring them along (they stay on the rule for the reviewer)
QUESTIONS = frozenset({"condition_not_grounded", "condition_not_in_logic", "condition_only_as_question",
                       "exception_not_in_logic", "qualifier_not_in_logic"})
# findings about a rule of another part: a part alone cannot know it, so they are checked only after the merge
CROSS_PART = frozenset({"unknown_rule", "rule_ref_type", "rule_ref_subject"})
# findings that compare a rule with all the wording it cites: for a rule that cites text of another part, the part alone
# cannot judge them (the value may be in the definition that part writes); the whole rule set is checked after the merge
NEEDS_CITED_PARTS = frozenset({"source_value_missing"})
MAX_PROBLEMS = 40
# what a problem permits the correction to do
MAY_REMOVE = frozenset({"condition_not_grounded", "quote_not_in_source", "quote_outside_sources", "excluded_by_scope", "always_true",
                        "always_false", "self_disabling", "invented_condition", "unused_require", "same_alternative",
                        "exception_and_derogation", "schema"})
MAY_CHANGE_MODALITY = frozenset({"modality_wording", "negated_prohibition", "inverted_limit", "condition_as_requirement",
                                 "convention_as_duty", "wrong_modality", "reversed_polarity", "scope_as_obligation",
                                 "alternative_not_integrated", "schema"})
MAY_CHANGE_TYPE = frozenset({"convention_as_duty", "wrong_modality", "scope_as_obligation", "alternative_not_integrated", "schema"})
MAY_DROP_SOURCE = frozenset({"unknown_element", "unknown_sentence", "informative_primary", "quote_outside_sources", "schema"})
MAY_CHANGE_VALUE = frozenset({"wrong_value", "or_of_thresholds", "constant", "empty_interval", "dimension_mismatch", "unknown_unit",
                              "lookup_key", "lookup_values", "enum_value", "schema"})
# what a scope reaches is changed only when a problem is about exactly that
MAY_CHANGE_GOVERNS = frozenset({"scope_governs_own_provision", "scope_allow_list_missing", "schema"})
MAY_CHANGE_EXCEPT = frozenset({"scope_allow_list_missing", "exclusions_incomplete", "schema"})
MAY_CHANGE_CLASS = frozenset({"scope_condition_without_class", "scope_class_without_condition", "schema"})
# what a correction may do to the conditions and the requirement of a rule
MAY_MOVE_REQUIREMENT = frozenset({"condition_as_requirement", "condition_not_in_logic", "condition_only_as_question",
                                  "missing_condition", "schema"})
MAY_FLIP = frozenset({"negated_prohibition", "inverted_limit", "reversed_polarity", "wrong_modality", "modality_wording",
                      "exception_negates_requirement", "schema"})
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
        out.append({"target": r.get("id") or f"#{r.get('index')}", "kind": "rule", "path": "", "origin": "schema", "code": "schema",
                    "severity": "invalid", "message": "not valid Rule JSON 3.0: " + "; ".join(r.get("reasons", [])[:3])})
    scope_ids = {s.get("id") for s in ruleset.get("scopes", []) or [] if isinstance(s, dict)}
    confirming = {}
    for c in source_checks:
        confirming.setdefault((c.get("kind", "rule"), c["rule"]), set()).add(c["defect"])
    for f in findings:
        if f["code"] == "scope_missing" and f.get("element"):
            out.append({"target": f["element"], "kind": "scope_missing", "path": "", "origin": "check", "code": "scope_missing",
                        "severity": "invalid", "message": f["message"]})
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
                out.append({**entry, "target": scope_id, "kind": "scope", "path": "/unless", "severity": "semantic",
                            "message": f"rule {f.get('rule')} can never apply: " + f["message"]})
    for c in source_checks:
        out.append({"target": c["rule"], "kind": c.get("kind", "rule"), "path": "/" + c["path"] if c.get("path") else "",
                    "origin": "source_check", "code": c["defect"], "severity": "semantic",
                    "message": f"{c.get('explain') or c['defect'].replace('_', ' ')} Wording: „{c['quote'][:240]}“"})
    out.sort(key=lambda p: (p["severity"] != "invalid", p["origin"] == "source_check"))
    return out if every else out[:MAX_PROBLEMS]


def problem_lines(items: list[dict]) -> str:
    label = {"schema": "schema", "check": "check", "source_check": "source check"}
    def head(p):
        if p["kind"] == "scope_missing":
            return f"- scope (missing) for {p['target']}"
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


def _quotes(record: dict, key: str) -> set[str]:
    reading = record.get("reading") if isinstance(record.get("reading"), dict) else {}
    return {" ".join(q.split()) for q in reading.get(key) or [] if isinstance(q, str) and q.strip()}


def _reach(scope: dict) -> tuple:
    """What a scope reaches: its parts, the provisions it excepts and whether it is stated for a class of objects."""
    return (sorted(model.scope_parts(scope)), sorted(model.scope_exceptions(scope)), _key(scope.get("for")))


def _key(node) -> str:
    """An expression without what does not change its meaning (`src`, node `id`s), to compare two of them."""
    def strip(x):
        if isinstance(x, dict):
            return {k: strip(v) for k, v in sorted(x.items()) if k not in ("src", "id")}
        return [strip(v) for v in x] if isinstance(x, list) else x
    return repr(strip(node))


def _leaves(node) -> int:
    return sum(any(k in n for k in ("fact", "evidence", "action", "judgement", "unresolved", "rule", "lookup")) for n, _ in model.walk({"x": node}))


def _named(words: set[str], haystack: set[str]) -> bool:
    """True if at least half of the words have a root in the haystack."""
    return bool(words) and 2 * sum(_shares({w}, haystack) for w in words) >= len(words)


def _facts_lost(before: dict, after: dict, facts: dict, provision: str) -> list[str]:
    """The facts the original reads and the corrected rule does not, which the provision's wording names and the
    corrected rule no longer states at their place (among the conditions, or in what is required and excepted). A fact
    stated there under another name, or as a record, an act or a question, is not lost."""
    gone = model.facts_used(_body(before)) - model.facts_used(_body(after))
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
                         named: set[str] | None = None) -> str | None:
    """Why the corrected rule states its conditions or its requirement worse than the original, or None. Each of these
    is a known way of making a finding disappear without making the rule right:

    * a fact that must be recorded for the rule to apply (`known` in `when`): missing data would give "not applicable";
    * a phrase that says by what the requirement is measured ("entsprechend …", "in Abhängigkeit von …") turned into a
      condition of applicability;
    * what the rule required moved into its condition;
    * a condition removed that the rule's provision states in a conditional clause (carried from the sentence before);
    * the requirement replaced by `true`, a part of it dropped, negated, or its limit reversed.

    `provision`: the normalised text of the provision the rule's primary sources belong to (empty: not checked).
    `named`: every problem named for the rule, also the unconfirmed ones (a finding that a condition is missing asks for
    a condition, also by moving it out of the requirement; it never asks for the requirement to be emptied)."""
    quotes = _quotes(before, "conditions") | _quotes(after, "conditions")
    wording = " ".join([*sorted(quotes), str(before.get("text") or ""), str(after.get("text") or "")])
    had = {_key(c) for c in conjuncts(before.get("when"))}
    added = [c for c in conjuncts(after.get("when")) if _key(c) not in had]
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
    if not (codes | (named or set())) & MAY_MOVE_REQUIREMENT:
        moved = (model.facts_used({"r": before.get("require")}) & model.facts_used({"w": after.get("when")})) \
            - model.facts_used({"w": before.get("when")})
        if "cases_without_default" in codes | (named or set()) and isinstance(before.get("require"), dict):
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
        carried = sorted(q for q in _quotes(before, "conditions") - _quotes(after, "conditions")
                         if quoted_in(q, provision) and not any(qualifies(q, language) for language in MARKERS))
        if carried:
            return (f"drops a condition that its provision states ({carried[0][:70]!r}): a condition carried from another "
                    "sentence of the provision is no invention")
    for key, what in (("when", "a condition"), ("require", "what the rule requires")):
        bare = sorted(set(_bare_existence(after.get(key))) - set(_bare_existence(before.get(key))))
        if bare and _leaves(after.get(key)) < _leaves(before.get(key)):
            return (f"replaces {what} by the mere existence of {', '.join(bare[:2])}: what the wording says about it is no "
                    "longer stated")
    if provision and (lost := _facts_lost(before, after, facts, provision)):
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
               named: set[str] | None = None) -> str | None:
    """Why `after` must not replace `before`, or None. `codes`: the problems named for the record that permit a change
    (confirmed ones); `added_facts`: the facts the correction declares; `facts`: every declaration (old and added);
    `provision`, `named`: see `condition_regression`."""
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
    lost_values = _numbers(before) - _numbers(after)
    if lost_values and not codes & MAY_CHANGE_VALUE:
        return f"drops the value(s) {', '.join(f'{v:g}' for v in sorted(lost_values)[:4])} of the original"
    reformed = "governs" in before and bool(codes & SCOPE_FORM)  # a class moves from `when` to `for` or `unless`: checked above
    if not codes & MAY_REMOVE and before.get("type") == after.get("type") and not reformed:
        for key, what in (("when", "condition(s)"), ("unless", "exclusion(s)")):
            had = len(before.get(key) or []) if key == "unless" else len(conjuncts(before.get(key))) + len(conjuncts(before.get("for")))
            has = len(after.get(key) or []) if key == "unless" else len(conjuncts(after.get(key))) + len(conjuncts(after.get("for")))
            if has < had:
                return f"drops {had - has} {what} of the original, which no problem asks for"
        if len(after.get("exceptions") or []) < len(before.get("exceptions") or []):
            return "drops an exception of the original, which no problem asks for"
    if not codes & MAY_REMOVE and before.get("type") == after.get("type"):
        for key in ("conditions", "exceptions"):
            had, has = _quotes(before, key), _quotes(after, key)
            # a quantifier the logic states as an aggregate ("bei jeder Stufe": `all` over the steps) is no condition
            if _aggregates(after):
                had = {q for q in had if not QUANTIFIER.search(q)}
            if had - has and len(has) < len(had):
                return (f"drops {len(had - has)} quote(s) of its reading's {key} instead of stating them in the logic "
                        f"({'; '.join(repr(q[:50]) for q in sorted(had - has)[:2])})")
    if "governs" not in before and before.get("type") == after.get("type") == "requirement" \
            and (why := condition_regression(before, after, codes, facts, provision, named)):
        return why
    new_booleans = sorted({n["fact"] for n, _ in model.walk(_body(after)) if isinstance(n.get("fact"), str)
                           and (added_facts.get(n["fact"]) or {}).get("type") == "boolean"})
    if new_booleans and "unless" not in before and _structure(_body(after), facts) < _structure(_body(before), facts):
        return (f"replaces logic of the original by the new yes/no fact {', '.join(new_booleans[:3])}: the requirement is no "
                "longer stated, only named")
    return None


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
        if not via_relation and not (new in reads and old not in reads):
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
# what documents a record without being what it states: its sources, quotes, wording and review metadata
DOCUMENTARY = frozenset({"src", "reading", "text", "title", "review"})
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


def _canonical(node):
    """A record without what only documents it; numbers as numbers, a value of a unit in the base unit of its quantity."""
    if isinstance(node, list):
        return [_canonical(x) for x in node]
    if isinstance(node, bool) or not isinstance(node, (dict, float)):
        return node
    if isinstance(node, float):
        return int(node) if node.is_integer() else node
    out = {k: _canonical(v) for k, v in node.items() if k not in DOCUMENTARY}
    value, unit = out.get("value"), out.get("unit")
    if isinstance(unit, str) and isinstance(value, (int, float)) and not isinstance(value, bool):
        try:
            base, dim = units.to_base(value, unit)
            out["value"], out["unit"] = str(base), repr(dim)
        except Exception:  # an unknown unit stays as written
            pass
    return out


def changed(before: dict, after: dict) -> list[str]:
    """What a correction changes in what a record states (the keys whose meaning differs), in reviewer terms."""
    a, b = _canonical(before), _canonical(after)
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


def narrowed(before: dict, after: dict, provision: str = "") -> list[str]:
    """What a correction drops from how a record is documented that the provision states: content words of its
    human-readable `text`, or of the quotes its `reading` gives for conditions and exceptions ("In Arbeitsräumen und
    Sanitärräumen …" rewritten to "In Arbeitsräumen …", "auf Baustellen" removed). Such a rewrite may only make the text
    match an incomplete logic: it narrows the requirement the reviewer reads, so it is no technical repair. Without the
    provision's text every dropped content word counts."""
    source = _content_words(provision) if provision else None
    out = []
    text_dropped = _dropped(before.get("text"), after.get("text"))
    if source is not None:
        text_dropped &= source
    if text_dropped:
        out.append("human-readable wording")
    reading_dropped = _dropped(_reading_quotes(before.get("reading")), f"{_reading_quotes(after.get('reading'))} {after.get('text') or ''}")
    if source is not None:
        reading_dropped &= source
    if reading_dropped:
        out.append("quoted conditions or exceptions")
    return out


# problems that ask to state more of the wording (never to remove or reinterpret); a lexical one counts when confirmed
COMPLETING = frozenset({"condition_not_in_logic", "condition_only_as_question", "exception_not_in_logic", "alternative_not_integrated",
                        "alternative_as_rule", "qualifier_not_in_logic", "cases_without_default", "list_item_not_in_logic",
                        "list_not_in_logic",
                        "source_value_missing", "missing_condition", "incomplete_exception", "missing_requirement"})


def _embeds(old, new) -> bool:
    """Whether expression `new` holds everything `old` holds: the same expression, or `old` (each of its conjuncts) is
    a conjunct of an `and` in `new`, or the same operation whose operands embed one by one (a criterion added inside
    `all` over a list)."""
    if _canonical(old) == _canonical(new):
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
            or _canonical(before.get("means")) != _canonical(after.get("means")):
        return False
    if "when" in before and not ("when" in after and _embeds(before["when"], after["when"])):
        return False
    if before.get("modality") in ("must_not", "should_not"):
        if _canonical(before.get("require")) != _canonical(after.get("require")):
            return False
    elif "require" in before and not ("require" in after and _embeds(before["require"], after["require"])):
        return False
    kept = [_canonical(e) for e in after.get("exceptions") or []]
    if any(_canonical(e) not in kept for e in before.get("exceptions") or []):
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
        facts |= read_facts({k: v for k, v in record.items() if k not in ("review", "text", "title", "src", "reading")}, probe)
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


def apply(part: Part, patch: Part, patch_rejected: list[dict], declined: list, requested: list[dict], check,
          provision=None, candidates: list[dict] = (), headings=None) -> tuple[Part, list[dict]]:
    """`part` with the corrections of `patch` that pass the guards and are technical repairs (`technical`), and what
    became of each requested record.

    `requested`: the problems the request named (`problems`). `check(part)` returns (findings, ruleset) of a part under
    the deterministic checks. `provision(record)`: the text of the provision a record belongs to (`provision_text`);
    `headings(record)`: the titles around it (`heading_text`).
    `patch_rejected`: the records of the reply the schema rejected (rules and scopes, each {id, reasons}); `candidates`:
    the part's records the schema had rejected before (to compare a schema repair with). Returns the new part and one
    outcome per requested rule or scope: {target, kind, problems, outcome: applied | suggested | rejected | declined |
    not_returned, reason, resolved}; a suggested one carries `suggestion` (the corrected record), `changes` (what it
    changes) and `declarations` (the names it declares that the rule set does not have)."""
    by_target: dict[tuple[str, str], list[dict]] = {}
    for p in requested:
        by_target.setdefault((p["kind"], p["target"]), []).append(p)
    added_entities = {n: d for n, d in patch.entities.items() if n not in part.entities}
    added_facts = {n: d for n, d in patch.facts.items() if n not in part.facts}
    redeclared = sorted(n for n, d in {**patch.entities, **patch.facts}.items()
                        if n in {**part.entities, **part.facts} and {**part.entities, **part.facts}[n] != d)
    base = replace(part, entities={**part.entities, **added_entities}, facts={**part.facts, **added_facts})
    base_findings, base_ruleset = check(part)
    new_rules = {r.get("id"): r for r in patch.rules if isinstance(r, dict)}
    new_scopes = {s.get("id"): s for s in patch.scopes if isinstance(s, dict)}
    not_valid = {r.get("id"): r for r in patch_rejected if r.get("id")}
    declined_by = {d.get("rule") or d.get("scope"): str(d.get("reason") or "")[:300] for d in declined if isinstance(d, dict)}
    old_rules = {r.get("id"): r for r in part.rules}
    old_scopes = {s.get("id"): s for s in part.scopes}

    def swapped(source: Part, kind: str, target: str, record: dict) -> Part:
        if kind == "rule":
            rules = [record if r.get("id") == target else r for r in source.rules]
            return replace(source, rules=rules if target in old_rules else [*rules, record])
        scopes = [record if s.get("id") == target else s for s in source.scopes]
        return replace(source, scopes=scopes if target in old_scopes or any(s.get("id") == target for s in source.scopes) else [*scopes, record])

    outcomes, accepted, rewritten = [], [], set()
    repaired: dict[str, tuple[list[str], list[str]]] = {}  # rule -> (invalid logic the correction repaired, what it changes)
    completed: dict[str, tuple[list[str], list[str]]] = {}  # rule -> (problems the additions answer, what they change)
    for (kind, target), items in by_target.items():
        # what the problems permit: an unconfirmed lexical finding permits adding only
        codes = {p["code"] for p in items if p.get("confirmed", True)}
        outcome = {"target": target, "kind": kind, "problems": sorted({p["code"] for p in items})}
        if kind == "scope_missing":
            outcome.update(_new_scope(base, base_findings, target, new_scopes, old_scopes, check, accepted))
            outcomes.append(outcome)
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
            outcomes.append(outcome)
            continue
        if original is None and kind == "scope":
            outcome.update(outcome="rejected", reason="the part has no such scope")
            outcomes.append(outcome)
            continue
        if original is not None and model_equal(original, record):
            outcome.update(outcome="declined", reason=declined_by.get(target) or "returned unchanged")
            outcomes.append(outcome)
            continue
        candidate = swapped(base, kind, target, record)
        findings, ruleset = check(candidate)
        before = _codes(base_findings, target, kind, base_ruleset) if original is not None else [("invalid", "schema")]
        after = _codes(findings, target, kind, ruleset)
        introduced = sorted({code for _, code in after} - {code for _, code in before})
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
                    rewritten.add(target)
                accepted.append((kind, target, record))
        elif introduced and not (any(sev == "invalid" for sev, _ in before) and not any(sev == "invalid" for sev, _ in after)
                                 and set(introduced) <= QUESTIONS):
            # ... unless the original could not be evaluated, the correction can, and all it adds are word-pattern
            # findings: a valid rule with a question for the reviewer is more than an invalid one
            outcome.update(outcome="rejected", reason=f"the correction introduces {', '.join(introduced[:4])}")
        elif kind == "scope" and original is not None and _reach(original) != _reach(record) \
                and (left := sorted({code for _, code in after} & SCOPE_FORM)):
            # a scope that reaches other provisions or objects than before must be right in form: half a change (the
            # whole document under the condition of a class) restricts rules the statement does not restrict
            outcome.update(outcome="rejected", reason="the correction changes what the scope reaches, but its form is still "
                                                      f"reported ({', '.join(left)}): the original stays, with its findings")
        elif original is not None and (why := regression(original, record, codes, added_facts, base.facts,
                                                         provision(original) if provision else "",
                                                         {p["code"] for p in items})):
            outcome.update(outcome="rejected", reason="the correction " + why)
        elif original is not None and (why := subject_change(original, record, {**(base_ruleset.get("entities") or {}), **part.entities},
                                                              {**(ruleset.get("entities") or {}), **base.entities},
                                                              {**(ruleset.get("facts") or {}), **base.facts},
                                                              list(ruleset.get("scopes") or base.scopes))):
            outcome.update(outcome="rejected", reason="the correction " + why)
        elif len(after) >= len(before) and not any(p["origin"] == "source_check" for p in items):
            outcome.update(outcome="rejected", reason="the correction resolves none of the problems")
        else:
            resolved = sorted({code for _, code in before} - {code for _, code in after})
            outcome.update(resolved=resolved, remaining=sorted({code for _, code in after}))
            hidden = sorted(set(resolved) - TECHNICAL_PROBLEMS)
            # a rewrite of the wording that drops what the provision states narrows the requirement the reviewer reads
            # (it can make the text match a logic that misses part of it): never applied by itself
            lost = narrowed(original, record, " ¶ ".join(f(original) for f in (provision, headings) if f))
            if technical(original, record, codes) and not lost and hidden:
                outcome.update(outcome="rejected", reason="the correction rewrites only how the record is documented (its "
                                                          f"quotes or wording), which does not resolve {', '.join(hidden[:4])}: "
                                                          "the original stays with its findings")
                outcome.pop("resolved", None)
            elif technical(original, record, codes) and not lost:
                outcome["outcome"] = "applied"
                accepted.append((kind, target, record))
            elif kind == "rule" and (repairs := sorted({c for sev, c in before if sev == "invalid"})) \
                    and not any(sev == "invalid" for sev, _ in after):
                # the original has invalid logic: it can be neither evaluated nor exported, so nothing usable is lost.
                # The correction is valid, passed every guard above (it drops no value, condition or exception, moves
                # to no other kind of object, introduces no finding) and replaces it, marked for the reviewer; the
                # original stays in the report
                changes = changed(original, record) or lost or ["provisions cited"]
                outcome.update(outcome="applied", changes=changes, repairs=repairs, replaced=copy.deepcopy(original))
                repaired[target] = (repairs, changes)
                accepted.append((kind, target, record))
            elif kind == "rule" and not lost and adds_only(original, record) and (asked := sorted(
                    {p["code"] for p in items if p.get("confirmed", True) and p["code"] in COMPLETING})):
                # the correction states more of the wording (a condition, an exception, a part of the requirement) and
                # keeps every operand of the original: what a confirmed problem asked for, nothing reinterpreted
                changes = changed(original, record) or ["provisions cited"]
                outcome.update(outcome="applied", changes=changes, completes=asked, replaced=copy.deepcopy(original))
                completed[target] = (asked, changes)
                accepted.append((kind, target, record))
            else:
                # what the record states would change: never automatically, only by the reviewer
                changes = changed(original, record) or lost or ["provisions cited"]
                outcome.update(outcome="suggested", changes=changes, suggestion=copy.deepcopy(record),
                               declarations=_declarations(record, added_entities, added_facts, base),
                               reason=f"the correction changes the {', '.join(changes)} of the {kind}: kept as a suggestion "
                                      "for the reviewer, the original stays with its findings")
        outcomes.append(outcome)

    result = base
    for kind, target, record in accepted:
        record = copy.deepcopy(record)
        if kind == "rule":
            names = sorted({p["code"] for p in by_target[(kind, target)]})
            review = record.setdefault("review", {})
            if target in rewritten:
                # the first version was not valid, so there is no original to keep: the rule is the model's second answer
                review.setdefault("ambiguities", []).append({
                    "about": "other", "text": "Written anew by the correction, because the first version was not valid Rule "
                                              "JSON 3.0 (" + ", ".join(names) + "). Confirm it against the source."})
            elif target in repaired:
                repairs, changes = repaired[target]
                review.setdefault("ambiguities", []).append({
                    "about": "other", "text": "Corrected by a second request, because the first version had invalid logic ("
                                              + ", ".join(repairs) + ") and could not be evaluated. The correction changes the "
                                              + ", ".join(changes) + ". Confirm it against the source."})
            elif target in completed:
                asked, changes = completed[target]
                review.setdefault("ambiguities", []).append({
                    "about": "other", "text": "Completed by a second request (" + ", ".join(asked) + "): it adds to the "
                                              + ", ".join(changes) + " and keeps every part of the first version. Confirm the "
                                              "addition against the source."})
            else:
                fixed = [n for n in names if n in TECHNICAL_PROBLEMS]
                still = [n for n in names if n not in TECHNICAL_PROBLEMS]
                review.setdefault("notes", []).append(
                    "Technical repair by the correction" + (f" ({', '.join(fixed)})" if fixed else " (wording only)")
                    + ": what the rule states is unchanged." + (f" Not resolved by it: {', '.join(still)}." if still else ""))
        result = swapped(result, kind, target, record)
    # the accepted corrections together must not be worse than each alone (two of them may interact)
    if accepted:
        findings, ruleset = check(result)
        for kind, target, _ in list(accepted):
            before = {c for _, c in _codes(base_findings, target, kind, base_ruleset)}
            worse = sorted({c for s, c in _codes(findings, target, kind, ruleset) if s == "invalid"} - before)
            if worse and (old_rules if kind == "rule" else old_scopes).get(target) is not None:
                result = swapped(result, kind, target, (old_rules if kind == "rule" else old_scopes)[target])
                for outcome in outcomes:
                    if outcome["target"] == target and outcome["kind"] == kind:
                        outcome.update(outcome="rejected", reason=f"together with the other corrections it introduces {', '.join(worse[:3])}")
                        for key in ("resolved", "repairs", "completes", "replaced", "changes"):
                            outcome.pop(key, None)
    facts_used, entities_used = _used_names(result)
    result = replace(result,
                     facts={n: d for n, d in result.facts.items() if n in part.facts or n in facts_used},
                     entities={n: d for n, d in result.entities.items() if n in part.entities or n in entities_used})
    if redeclared:
        outcomes.append({"target": None, "kind": "declarations", "outcome": "ignored",
                         "reason": f"the reply declares {', '.join(redeclared[:6])} differently; declared names are not changed by a correction"})
    extra = sorted(set(new_rules) - {t for (k, t) in by_target if k == "rule"})
    taken = {t for (k, t, _) in accepted if k == "scope"}
    extra_scopes = sorted(set(new_scopes) - set(old_scopes) - taken - {t for (k, t) in by_target if k == "scope"})
    if extra_scopes:
        outcomes.append({"target": None, "kind": "scopes", "outcome": "ignored",
                         "reason": f"the reply also returns the new scope(s) {', '.join(map(str, extra_scopes[:4]))}, which no problem asks for"})
    if extra:
        outcomes.append({"target": None, "kind": "rules", "outcome": "ignored",
                         "reason": f"the reply also returns {', '.join(map(str, extra[:8]))}, which no problem names; they are not changed"})
    return result, outcomes


def _declarations(record: dict, added_entities: dict, added_facts: dict, base: Part) -> dict:
    """The declarations of the reply that a suggested record needs and the part does not have."""
    from odos.rule_json.review import read_facts
    probe = {"facts": base.facts, "entities": base.entities}
    read = read_facts({k: v for k, v in record.items() if k not in DOCUMENTARY}, probe)
    facts = {n for n in read | {r for name in read for r in _path_relations(name, base.facts)} if n in added_facts}
    if isinstance(record.get("defines"), str) and record["defines"] in added_facts:
        facts.add(record["defines"])
    entities = {n.split(".", 1)[0] for n in facts} | {added_facts[n]["items"] for n in facts if isinstance(added_facts[n].get("items"), str)}
    if isinstance(record.get("subject"), str):
        entities.add(record["subject"])
    entities = {e for name in entities for e in model.lineage(base.entities, name) if e in added_entities}
    return {"entities": {n: added_entities[n] for n in sorted(entities)}, "facts": {n: added_facts[n] for n in sorted(facts)}}


def _new_scope(base: Part, base_findings: list[dict], element: str, new_scopes: dict, old_scopes: dict, check,
               accepted: list) -> dict:
    """A new scope for an applicability provision no scope cited (`scope_missing`): taken when it cites the provision,
    is valid, makes the finding disappear and adds no invalid logic anywhere in the part."""
    offered = [s for sid, s in new_scopes.items() if sid not in old_scopes
               and any(model.within(src.element, element) for src, _ in model.all_sources(s))]
    if not offered:
        return {"outcome": "not_returned", "reason": f"the reply contains no new scope that cites {element}"}
    record = offered[0]
    candidate = replace(base, scopes=[*base.scopes, record])
    findings, _ = check(candidate)
    before = {(f["code"], f.get("rule"), f.get("path")) for f in base_findings if f["category"] == "invalid_logic"}
    worse = sorted({f["code"] for f in findings if f["category"] == "invalid_logic"
                    and (f["code"], f.get("rule"), f.get("path")) not in before and f["code"] != "scope_missing"})
    if any(f["code"] == "scope_missing" and f.get("element") == element for f in findings):
        return {"outcome": "rejected", "reason": f"scope {record.get('id')} does not cite {element} as its wording"}
    if worse:
        return {"outcome": "rejected", "reason": f"the new scope {record.get('id')} introduces {', '.join(worse[:4])}"}
    accepted.append(("scope", record.get("id"), record))
    return {"outcome": "applied", "resolved": ["scope_missing"], "scope": record.get("id"),
            "remaining": sorted({f["code"] for f in findings if f.get("rule") is None and f.get("path", "").startswith(f"/scopes/{len(base.scopes)}")})}


def model_equal(a: dict, b: dict) -> bool:
    """Whether two records say the same (review metadata aside)."""
    strip = lambda r: {k: v for k, v in r.items() if k != "review"}  # noqa: E731
    return strip(a) == strip(b)
