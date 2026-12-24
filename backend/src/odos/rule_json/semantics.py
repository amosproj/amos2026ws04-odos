"""Set-level checks of a Rule JSON 3.0 rule set for structures that are valid but probably do not say what the text
says. Each is a `potential_issue` for the reviewer, never a repair: the rule set is left as the model wrote it.

They catch what parts extracted in parallel cannot see of each other, and shortcuts a model takes in one part:

* `overlapping_scope`: two scopes of the same kind state where the same document or part applies, for the same objects;
* `scope_without_rules`: a scope's subject is the subject of no requirement, or a restricting scope cannot reach
  requirements of its part (other objects without a declared relation to its subject);
* `scope_relation_ambiguous`: a scope reaches a rule's subject through more than one declared relation;
* `restates_rule`: a rule restates the requirement of a provision it cites (an annex supplying a clause's values),
  possibly without that provision's exceptions;
* `exception_and_derogation`: one provision is written twice, as another rule's exception and as a derogation;
* `unconditional_derogation`: a derogation without `when` changes every case of its target;
* `cardinality_fixed`: a cardinality is marked unclear, but the logic fixes it with `==`;
* `quantifier_not_expressed`: the text speaks of every object of a kind ("jede Stufe"), the logic checks one value;
* `part_without_whole`: the subject is a part of another object (its items), so the rule applies to every such part,
  also to those of objects the provision is not about;
* `alternative_not_integrated`: the cited wording allows another way to meet or prove a requirement, but it stands
  as a requirement of its own instead of an `alternative` exception of the requirement it relaxes;
* `defined_twice`: two definitions define the same name (one term twice, or a kind of it without a name of its own);
* `list_not_in_logic`: a rule, exception or scope cites three or more items of one list, but its logic holds fewer
  than half as many conditions and nothing `unresolved` (a list replaced by one summarising fact);
* `condition_as_requirement`: the wording states a value as a condition ("…, wenn sie nicht mehr als 0,25 m …"), the
  logic requires it: a condition of a permission or exemption written as a duty;
* `negated_prohibition`: a prohibition whose forbidden state is a negation ("dürfen nicht angerechnet werden" as
  `must_not` of "not angerechnet") requires what the text forbids, unless the text forbids an absence ("ohne");
* `inverted_limit`: a prohibition forbids the limit its wording permits ("darf 15 m nicht überschreiten" as `must_not`
  of `<= 15 m`): the forbidden state of a maximum is above it, of a minimum below it.

The wording patterns are per language (German and English); a language without patterns is not checked for the last
three and for `condition_as_requirement` and `inverted_limit`. Nothing here is specific to one document or document type."""

from __future__ import annotations

import json
import re
from collections.abc import Iterator
from typing import NamedTuple

from odos.rule_json.fidelity import NEG, in_language, norm
from odos.rule_json.list_coverage import LIST_TYPES
from odos.rule_json.model import (
    OPPOSITE, TURNED, all_sources, as_dict, as_list, derived_facts, lineage, primary_elements, related, scope_exceptions, scope_parts,
    scope_reaches, scope_relations, scope_restricts, sources, unlinked_requirements, walk,
)
from odos.rule_json.source_units import to_base

QUANTIFIER = {
    "de": re.compile(r"\b(?i:jede[rsnm]?|alle[nrs]?|sämtliche[nrs]?)\s+(?:[a-zäöüß][\w-]*\s+){0,2}([A-ZÄÖÜ][\w-]*)"),
    "en": re.compile(r"\b(?:each|every|all)\s+(?:[a-z][\w-]*\s+){0,2}?([a-z][\w-]*)\b", re.I),
}
ALTERNATIVE = {
    "de": re.compile(r"\bdarf\b[^.;]{0,120}?\b(?:nachgewiesen|belegt)\s+werden|\b(?:genügt|genügen)\b|"
                     # "sind Waschgelegenheiten ausreichend", "ist ausreichend, wenn …", "gilt als ausreichend": said of what
                     # suffices. "ist ausreichend Raum vorzusehen", "sind ausreichend zu bemessen": how much is required.
                     r"\b(?:ist|sind|als|wird|werden)\s+(?:\w+\s+){0,2}?ausreichend(?=\s*(?:[.;,:)]|$)|\s+(?:wenn|sofern|soweit|falls|und|oder|anzusehen|angesehen|zu\s+betrachten|betrachtet)\b)|"
                     r"\breich(?:t|en)\b[^.;]{0,40}\baus\b|\balternativ\b|\bersatzweise\b", re.I),
    "en": re.compile(r"\bmay\s+be\s+(?:demonstrated|shown|proven|proved|verified|evidenced)\b|\bsuffices?\b|"
                     r"\bis\s+sufficient\b|\balternatively\b", re.I),
}
# "den Anforderungen genügen": to comply, not "X suffices"
COMPLIES = re.compile(r"\b(?:Anforderung(?:en)?|Vorschrift(?:en)?|Bestimmung(?:en)?|Vorgaben?|Voraussetzung(?:en)?|Norm(?:en)?)\b[^.;:]{0,90}$", re.I)
CONDITIONAL = {
    "de": re.compile(r"\b(?:wenn|sofern|soweit|falls)\b", re.I),
    "en": re.compile(r"\b(?:if|provided\s+that|where|when)\b", re.I),
}
# a sentence that opens with the conjunction: its condition governs the whole sentence
OPENING = {
    "de": re.compile(r"^\W*(?:wenn|sofern|soweit|falls)\b", re.I),
    "en": re.compile(r"^\W*(?:if|provided\s+that|where|when)\b", re.I),
}
CLAUSE_END = re.compile(r"[;:]|[.!?](?:\s|$)|,\s")
AGGREGATES = {"all", "any", "none", "count", "sum", "min", "max"}  # each aggregate states "every …" of its collection
_ENDING = re.compile(r"(?:en|er|es|n|s|e)$")


def _stem(word: str) -> str:
    word = word.casefold()
    return _ENDING.sub("", word) if len(word) > 4 else word


def _words(label) -> list[str]:
    return [w for w in re.split(r"[\W_]+", str(label or "").casefold()) if w]


def _body(rule: dict) -> dict:
    return {k: rule.get(k) for k in ("when", "require", "exceptions", "means") if k in rule}


def _shape(expr, facts: dict, definitions: dict, depth: int = 0):
    """The expression with fact names replaced by their declared kind (type, unit) and derived facts by their
    definition: two rules with the same shape state the same requirement about possibly differently named facts."""
    if isinstance(expr, list):
        return [_shape(x, facts, definitions, depth) for x in expr]
    if not isinstance(expr, dict):
        return expr
    if isinstance(expr.get("fact"), str):
        name = expr["fact"]
        if name in definitions and depth < 5:
            return _shape(definitions[name], facts, definitions, depth + 1)
        decl = as_dict(facts.get(name))
        return {"fact": [decl.get("type"), decl.get("unit")]}
    return {k: _shape(v, facts, definitions, depth) for k, v in expr.items() if k not in ("src", "id", "text")}


def _has_literal(expr) -> bool:
    if isinstance(expr, bool):
        return False
    if isinstance(expr, (int, float)):
        return True
    if isinstance(expr, list):
        return any(_has_literal(x) for x in expr)
    if isinstance(expr, dict):
        return "value" in expr or "table" in expr or any(_has_literal(v) for k, v in expr.items() if k not in ("src", "id", "text"))
    return False


def check(v) -> None:
    """Add the findings to the validator `v` (an `odos.rule_json.validate.Validator`)."""
    language = ((v.rs.get("document") or {}).get("language") or "").split("-")[0].lower()
    requirements = [r for r in v.rules if r.get("type") == "requirement"]
    _overlapping_scopes(v)
    _scopes_without_rules(v, requirements)
    _restatements(v, requirements)
    _double_exceptions(v)
    _defined_twice(v)
    for rule in v.rules:
        v._rule = rule
        if rule.get("type") == "derogation" and rule.get("when") in (None, True) and not rule.get("subject") \
                and rule.get("effect") in ("not_applicable", "replace", "alternative"):
            v.add("potential_issue", "unconditional_derogation",
                  "the derogation has no condition and no subject: it changes every case of its target. If the text limits "
                  "it (to an object class, a condition), state that as `subject` or `when`.", ("target",))
        if rule.get("type") == "requirement":
            _cardinality(v, rule)
            _quantifier(v, rule, language)
            _part_without_whole(v, rule, requirements)
            _negated_prohibition(v, rule, language)
    v._rule = None


PROHIBITIONS = ("must_not", "should_not")
# a prohibition of an absence ("darf nicht ohne Kennzeichnung …") is the one case where the forbidden state is a negation
ABSENCE = re.compile(r"\b(?:ohne|without)\b", re.I)


def _requirements_of(rule: dict) -> list[tuple[object, tuple]]:
    """The rule's `require` and the `require` of each `replace` / `alternative` exception, with their paths."""
    out = [(rule.get("require"), ("require",))]
    for i, e in enumerate(rule.get("exceptions", []) or []):
        if isinstance(e, dict) and e.get("effect") in ("replace", "alternative") and "require" in e:
            out.append((e["require"], ("exceptions", i, "require")))
    return out


# a fact named by what is absent ("keine_verzerrungen", "nicht_brennbar", "ohne_aufsicht"): its negation states a presence
NEGATIVE_NAME = {"de": r"(?:^|[\s_])(?:kein(?:e[nmrs]?)?|nicht|ohne|nie|niemals|weder)(?:[\s_]|$)",
                 "en": r"(?:^|[\s_])(?:no|not|non|without|never)(?:[\s_]|$)"}
RESTRICTED = re.compile(r"\b(?:nur|ausschließlich|lediglich|erst|only|solely|exclusively)\b", re.I)


def _negates_an_absence(v, body: dict, language: str) -> bool:
    args = body.get("args")
    node = args[0] if isinstance(args, list) and len(args) == 1 else None
    name = node.get("fact") if isinstance(node, dict) else None
    if not isinstance(name, str):
        return False
    decl = v.facts.get(name) if isinstance(v.facts.get(name), dict) else {}
    pattern = in_language(NEGATIVE_NAME, language)
    return bool(pattern.search(name.split(".", 1)[-1]) or pattern.search(str(decl.get("label") or "")))


def _negated_prohibition(v, rule: dict, language: str) -> None:
    """Not reported: a prohibition of an absence ("nicht ohne …"); restrictive wording ("darf nur betreten werden, wenn
    …" forbids that the condition is not met); the negation of a fact that is itself named by an absence (`not
    keine_verzerrungen` is the distortion the text forbids)."""
    reading = rule.get("reading") if isinstance(rule.get("reading"), dict) else {}
    words = f"{rule.get('text') or ''} {reading.get('modal') if isinstance(reading.get('modal'), str) else ''}"
    if rule.get("modality") not in PROHIBITIONS or ABSENCE.search(words) or RESTRICTED.search(words):
        return
    for body, path in _requirements_of(rule):
        if isinstance(body, dict) and body.get("op") == "not" and not _negates_an_absence(v, body, language):
            v.add("potential_issue", "negated_prohibition",
                  f"the forbidden state of this {rule['modality']} is a negation, so the rule requires what is negated. For "
                  "\"darf nicht …\" the forbidden state is what the text forbids (`require` without `not`); a negation is "
                  "right only when the text forbids an absence (\"darf nicht ohne …\").", path)


def _overlapping_scopes(v) -> None:
    """Two statements of the same kind about the same parts and objects: two unconditional ones, or two with a condition
    of their own. A scope for a class of objects (`for`), one with excepted provisions (`except`) and one that only lists
    exclusions stand next to the general scope by design: every governing scope must hold."""
    scopes = [s for s in v.rs.get("scopes", []) or [] if isinstance(s, dict)]

    def kind(scope: dict) -> str | None:
        if "for" in scope or scope.get("except"):
            return None
        return "condition" if "when" in scope else None if scope.get("unless") else "plain"

    for i, a in enumerate(scopes):
        for b in scopes[i + 1:]:
            if (kind(a) and kind(a) == kind(b) and sorted(scope_parts(a)) == sorted(scope_parts(b))
                    and (not a.get("subject") or not b.get("subject") or related(v.entities, a.get("subject"), b.get("subject")))):
                where = ", ".join(scope_parts(a))
                v.add("potential_issue", "overlapping_scope",
                      f"scopes {a.get('id')} and {b.get('id')} both state where {where} applies"
                      f"{' for ' + str(b.get('subject') or a.get('subject')) if a.get('subject') or b.get('subject') else ''}: "
                      "one statement of the scope, or two that must be combined?", ("scopes", i + 1 + scopes[i + 1:].index(b)), rule=None)


def _scopes_without_rules(v, requirements: list[dict]) -> None:
    """A scope limits the rules whose subject is its subject, a kind of it, or linked to it by a declared relation.
    Reported: a scope whose subject no requirement is about (it limits none), and a scope that restricts (a condition,
    an exclusion or a class) while requirements of its part are about objects it cannot reach: those rules would apply
    to objects the text excludes."""
    unreached = []  # (index, scope, subject, requirements it cannot reach, requirements located, their subjects)
    for i, scope in enumerate(v.rs.get("scopes", []) or []):
        subject = scope.get("subject") if isinstance(scope, dict) else None
        if subject not in v.entities:
            continue
        located = [r for r in requirements if r.get("subject") and (scope.get("id") in (r.get("scopes") or [])
                                                                    or scope_reaches(scope, primary_elements(r), v.parent_of))]
        unlinked = unlinked_requirements(v.rs, scope, v.parent_of)
        governed = len(located) - len(unlinked)
        others = sorted({r["subject"] for r in unlinked})
        if not located and not requirements:
            continue
        if not governed and not scope_restricts(scope):
            others = others or sorted({r["subject"] for r in requirements if r.get("subject") and not related(v.entities, r["subject"], subject)})
            v.add("potential_issue", "scope_without_rules",
                  f"scope {scope.get('id')} applies to {subject}, which none of the {len(requirements)} requirements is about"
                  f"{' (they are about ' + ', '.join(others[:6]) + (' …' if len(others) > 6 else '') + ')' if others else ''}. "
                  "Are they the same objects under another name, or a kind of it (`is`)?", ("scopes", i), rule=None)
        elif unlinked and scope_restricts(scope):
            unreached.append((i, scope, subject, frozenset(r.get("id") for r in unlinked), len(located), others))
        for j, r in enumerate(requirements):
            links = scope_relations(v.rs, r, scope)
            if len(links) > 1 and scope_reaches(scope, primary_elements(r), v.parent_of):
                v.add("potential_issue", "scope_relation_ambiguous",
                      f"scope {scope.get('id')} reaches {r.get('subject')} through {len(links)} relations ({', '.join(links[:4])}): "
                      f"{links[0]} is used. One relation to the object the scope is about?", ("scopes", i), rule=None)
                break
    # the same requirements out of reach of several restricting scopes (nested scopes of one part, or a part's scope and the
    # document's) are one gap: reported once, on the scope that leaves the most out of reach, naming the others
    unreached.sort(key=lambda u: (-len(u[3]), u[0]))
    reported: list[tuple[tuple, list[str]]] = []
    for entry in unreached:
        covering = next((also for done, also in reported if entry[3] <= done[3]), None)
        if covering is not None:
            covering.append(str(entry[1].get("id")))
        else:
            reported.append((entry, []))
    for (i, scope, subject, ids, located, others), also in sorted(reported, key=lambda r: r[0][0]):
        v.add("potential_issue", "scope_without_rules",
              f"scope {scope.get('id')} restricts {subject}, but {len(ids)} of the {located} requirements of its "
              f"part are about {', '.join(others[:6])}{' …' if len(others) > 6 else ''}, which it cannot reach: they would "
              f"apply to objects the text excludes. The same objects under another name, a kind of it (`is`), or a part, "
              f"place or user of it (declare the relation, e.g. `{others[0]}.{subject}` with items `{subject}`)?"
              + (f" The same requirements are out of reach of scope{'s' if len(also) > 1 else ''} {', '.join(also)}." if also else ""),
              ("scopes", i), rule=None)


def _restatements(v, requirements: list[dict]) -> None:
    definitions = {name: rule.get("means") for name, rid in derived_facts(v.rs).items()
                   for rule in [v.by_id.get(rid) or {}] if "means" in rule}
    shapes = {}
    for r in requirements:
        shape = _shape(r.get("require"), v.facts, definitions)
        if isinstance(r.get("id"), str) and _has_literal(shape):
            shapes[r["id"]] = json.dumps([r.get("modality"), shape], sort_keys=True)
    cites = {r.get("id"): _cited(r) for r in requirements}
    for a in requirements:
        for b in requirements:
            if a is b or a.get("id") not in shapes or shapes.get(a.get("id")) != shapes.get(b.get("id")):
                continue
            own_a, own_b = set(primary_elements(a)), set(primary_elements(b))
            if not own_a or own_a & own_b or not _cites(cites[b.get("id")], a):
                continue
            lacking = len(a.get("exceptions", [])) - len(b.get("exceptions", []))
            # both cite each other: the one with fewer exceptions (else the later ID) is the restatement
            if _cites(cites[a.get("id")], b) and (lacking < 0 or (lacking == 0 and str(b.get("id")) < str(a.get("id")))):
                continue
            v._rule = b
            v.add("potential_issue", "restates_rule",
                  f"states the same requirement as {a['id']} of the provision it cites"
                  + (f", without {lacking} of its exception(s)" if lacking > 0 else "")
                  + ": the requirement belongs to that provision; keep this rule only if it adds something.", ("require",))
    v._rule = None


def _cited(rule: dict) -> set[str]:
    out = {s.element for s, _ in all_sources(rule)}
    for ref in rule.get("references", []) or []:
        if isinstance(ref, dict):
            out |= {str(ref[k]) for k in ("element", "rule") if ref.get(k)}
    return out


def _cites(cited: set[str], rule: dict) -> bool:
    """Whether `cited` names the rule or an element of its own wording (or something inside it)."""
    own = primary_elements(rule)
    return rule.get("id") in cited or any(c == e or c.startswith(e + "/") for e in own for c in cited)


def _double_exceptions(v) -> None:
    derogating: dict[str, list[str]] = {}
    for rule in v.rules:
        if rule.get("type") == "derogation":
            for element in primary_elements(rule):
                derogating.setdefault(element, []).append(rule.get("id"))
    for rule in v.rules:
        for i, e in enumerate(rule.get("exceptions", []) or []):
            if not isinstance(e, dict):
                continue
            cited = {s.element for s in sources(e.get("src"))}
            others = sorted({d for element in cited for d in derogating.get(element, []) if d != rule.get("id")})
            if others:
                v._rule = rule
                v.add("potential_issue", "exception_and_derogation",
                      f"this exception and derogation {', '.join(others)} come from the same provision: one provision written "
                      "twice. Keep one of them.", ("exceptions", i))
    v._rule = None


def _cardinality(v, rule: dict) -> None:
    ambiguities = (rule.get("review") or {}).get("ambiguities") or []
    if not any(isinstance(a, dict) and a.get("about") == "cardinality" for a in ambiguities):
        return
    for node, path in walk(_body(rule)):
        args = node.get("args") if isinstance(node.get("args"), list) else []
        if node.get("op") == "==" and any(isinstance(a, int) and not isinstance(a, bool) for a in args):
            v.add("potential_issue", "cardinality_fixed",
                  "the cardinality is marked unclear, but the logic fixes it with `==`: write the unclear part as "
                  "`unresolved`, or state the reading the text supports.", path)
            return


def _quantifier(v, rule: dict, language: str) -> None:
    pattern = QUANTIFIER.get(language)
    subject = rule.get("subject")
    nodes = [n for n, _ in walk(_body(rule))]
    # only a check of values can miss the quantifier; a duty to act or to prove ("jedes Protokoll aufbewahren") cannot
    if not pattern or not subject or any(n.get("op") in AGGREGATES for n in nodes) \
            or not any("fact" in n for n, _ in walk({"require": rule.get("require")})):
        return
    labels = [w for e in lineage(v.entities, subject) for w in _words((v.entities.get(e) or {}).get("label")) + _words(e)]
    # a fact whose own name or label says what holds for every one of them ("alle Eingabemittel variabel anordenbar")
    # checks the quantified objects as one statement: the quantifier is held there
    checked = [w for n, _ in walk({"require": rule.get("require")}) if isinstance(n.get("fact"), str)
               for w in _words((v.facts.get(n["fact"]) or {}).get("label")) + _words(n["fact"].split(".", 1)[-1])]
    # only objects are counted: "bei jeder Witterung", "alle geeigneten Vorkehrungen" quantify no kind of object the rule
    # set declares, so no `all` over a collection is missing
    kinds = [w for e, d in v.entities.items() for w in _words((d or {}).get("label") if isinstance(d, dict) else None) + _words(e)]
    for match in pattern.finditer(str(rule.get("text") or "")):
        noun = match.group(1)
        if not any(_stem(w).endswith(_stem(noun)) or _stem(noun).endswith(_stem(w)) for w in kinds if len(_stem(w)) >= 4):
            continue
        if not any(_stem(w).endswith(_stem(noun)) for w in labels + checked):
            v.add("potential_issue", "quantifier_not_expressed",
                  f"the text speaks of every {noun!r}, but the logic checks one value of {subject}: is it about each of "
                  "several objects (`all` over a collection fact)?", ("require",))
            return


def is_actor(entities: dict, name: str, actor) -> bool:
    """Whether the entity `name` is the one who must act, as a rule names them ("Hersteller", "the manufacturers",
    "Hersteller oder Einführer"). Not what they belong to: the plant in "Betreiber der Anlage" and in "plant operator"."""
    names = {norm(as_dict(entities.get(name)).get("label")), name.replace("_", " ")} - {""}
    return re.search(rf"(?:^|[,/]|\b(?:und|oder|and|or)\b)\s*(?:(?:der|die|das|jede[rs]?|the|an?|each|every)\s+)?"
                     rf"(?:{'|'.join(map(re.escape, names))})(?:e?[nrs])?"
                     r"(?=$|[,/]|\s+(?:und|oder|and|or|der|des|eine[rs]|von|of|for|für|in)\b)", norm(actor)) is not None


def _part_without_whole(v, rule: dict, requirements: list[dict]) -> None:
    """A rule about a part beside rules about the whole in the same provision. It holds for every such part; that is
    wrong only where a part may belong to something else: when the rule's own wording speaks of the parts of the whole
    ("jedes Druckgerät der Baugruppe", "bei Baugruppen …"), or when the part is a part of several kinds of whole (steps
    of a stair and of a ladder). A part that only one kind of whole has needs no `all` over the whole. The one who must
    act for an object (`actor`) is no whole of it: "the lender keeps the test report of the bicycle"."""
    subject = rule.get("subject")
    # parts, not associations: two kinds of objects that each hold the other (a lift its shaft, a shaft its lifts) are neither
    linked = {decl.get("items") for name, decl in v.facts.items() if isinstance(decl, dict) and name.split(".", 1)[0] == subject}
    wholes = sorted({name.split(".", 1)[0] for name, decl in v.facts.items() if isinstance(decl, dict)
                     and decl.get("type") == "collection" and decl.get("items") == subject
                     and name.split(".", 1)[0] != subject} - linked)
    wholes = [w for w in wholes if not is_actor(v.entities, w, rule.get("actor"))]
    if not wholes:
        return
    roots = {"/".join(e.split("/")[:2]) for e in primary_elements(rule)}
    text = [_stem(w) for w in _words(rule.get("text")) if len(w) >= 4]
    for whole in wholes:
        if not any(whole in lineage(v.entities, r.get("subject"))
                   for r in requirements if r is not rule and {"/".join(e.split("/")[:2]) for e in primary_elements(r)} & roots):
            continue
        names = {_stem(w) for w in _words((v.entities.get(whole) or {}).get("label")) + _words(whole) if len(w) >= 4}
        named = any(t.endswith(n) for t in text for n in names)
        several = any(not related(v.entities, whole, other) for other in wholes if other != whole)
        if not (named or several):
            continue
        collection = next(n for n, d in v.facts.items() if isinstance(d, dict) and d.get("type") == "collection"
                          and d.get("items") == subject and n.split(".", 1)[0] == whole)
        v.add("potential_issue", "part_without_whole",
              f"the rule is evaluated for every {subject}, also for those that are not part of a {whole}"
              + (f" (a {subject} is also a part of {', '.join(o for o in wholes if o != whole)})" if several else "")
              + f"; when the provision is about the {subject} of a {whole}, write it for {whole} with `all` over {collection}.",
              ("subject",))
        return


def alternative_wording(v, rule: dict, text: str, language: str) -> None:
    """Called with the rule's own cited wording (`Validator._sources`)."""
    pattern = ALTERNATIVE.get(language)
    if not pattern or rule.get("type") != "requirement" or not text:
        return
    if any(isinstance(e, dict) and e.get("effect") in ("alternative", "replace") for e in rule.get("exceptions", []) or []):
        return
    if any(n.get("op") == "or" or "cases" in n or "table" in n for n, _ in walk({"require": rule.get("require")})):
        return  # the alternatives are in the rule's own requirement ("… oder alternativ …", a value that suffices in one case)
    match = next((m for m in pattern.finditer(text)
                  if not in_language(NEG, language).search(text[max(0, m.start() - 25):m.end() + 15])
                  and not (m.group(0).casefold().startswith("genüg") and COMPLIES.search(text[:m.start()]))), None)
    if match:
        v.add("potential_issue", "alternative_not_integrated",
              f"the cited wording allows another way to meet or prove a requirement ({match.group(0)[:60]!r}): that is an "
              "`alternative` exception of the requirement it relaxes, not a requirement of its own.", ("require",))


def _defined_twice(v) -> None:
    defining: dict[str, list[dict]] = {}
    for rule in v.rules:
        if rule.get("type") == "definition" and isinstance(rule.get("defines"), str):
            defining.setdefault(rule["defines"], []).append(rule)
    for name, rules in defining.items():
        for rule in rules[1:]:
            v._rule = rule
            v.add("potential_issue", "defined_twice",
                  f"{name} is also defined by {rules[0].get('id')}, and a check reads only that definition. What defines the same thing for "
                  "another case belongs into it as one of its `cases`; something else (a kind of it, a process, what is left out of it) needs "
                  "a name of its own.", ("defines",))
    v._rule = None


def _conditions(body) -> tuple[int, bool]:
    """How many conditions an expression holds (facts, evidence, actions, judgements, rule references, the values of an
    `in` list, the rows of a table), and whether a part of it is `unresolved`."""
    count, unresolved = 0, False
    for node, _ in walk(body):
        unresolved |= "unresolved" in node
        count += any(k in node for k in ("fact", "evidence", "action", "judgement", "rule"))
        if node.get("op") == "in" and isinstance(node.get("args"), list) and len(node["args"]) == 2 and isinstance(node["args"][1], list):
            count += max(0, len(node["args"][1]) - 1)
        if isinstance(node.get("table"), dict):
            count += len(node["table"])
    return count, unresolved


def list_items(v, holder: dict, body, nodes: dict, path: tuple, rule=...) -> None:
    """`holder` (a rule or a scope) and each of its exceptions against the list items they cite. `nodes`: the Legal
    JSON elements by ID."""
    def check(cited: list[str], logic, where: tuple) -> None:
        lists: dict[str, set[str]] = {}
        for element in cited:
            if (nodes.get(element) or {}).get("type") in LIST_TYPES:
                lists.setdefault(element.rsplit("/", 1)[0], set()).add(element)
        items = max((len(group) for group in lists.values()), default=0)
        count, unresolved = _conditions(logic)
        if where == path and "governs" in holder:
            # a scope: a listed provision that still applies is an entry of `except`, or one of the provisions it governs;
            # a listed class of objects a condition of `for`
            count += len(scope_exceptions(holder)) + (len(scope_parts(holder)) if isinstance(holder.get("governs"), list) else 0)
        if items >= 3 and not unresolved and count * 2 < items:
            extra = {} if rule is ... else {"rule": rule}
            v.add("potential_issue", "list_not_in_logic",
                  f"cites {items} items of a list, but the logic holds {count} condition(s): each item is a condition or "
                  "alternative of its own (or `unresolved`), never one summarising fact.", where, **extra)

    exceptions = [e for e in holder.get("exceptions", []) or [] if isinstance(e, dict)]
    own = {s.element for e in exceptions for s in sources(e.get("src"))}
    check([s.element for s in sources(holder.get("src")) if s.element not in own], body, path)
    for i, e in enumerate(exceptions):
        check([s.element for s in sources(e.get("src"))], {k: e.get(k) for k in ("when", "require", "exceptions")}, (*path, "exceptions", i))


def condition_as_requirement(v, rule: dict, cited: set[str], source, nodes: dict, language: str) -> None:
    """A duty whose required value the wording states as a condition: "bleiben außer Betracht, wenn sie nicht mehr als
    0,25 m …" is no duty to stay below 0,25 m. Only a value that the wording states nowhere outside a conditional
    clause, and that the logic holds only in `require`, is reported."""
    from odos.rule_json.source_text import stated_quantities
    from odos.rule_json.validate import _matches, logic_numbers
    pattern = CONDITIONAL.get(language)
    if not pattern or rule.get("modality") not in ("must", "must_not", "should", "should_not") or "require" not in rule:
        return
    required = logic_numbers({"require": rule["require"]})
    elsewhere = logic_numbers({k: rule[k] for k in ("when", "exceptions") if k in rule})
    if not required:
        return
    conditional, plain = [], []
    for unit in sorted(cited):
        text = source.text_of(unit)
        element = source.element_of(unit)
        parent = (nodes.get(element.rsplit("/", 1)[0]) or {}).get("text") if (nodes.get(element) or {}).get("type") in LIST_TYPES else None
        # a list whose introduction ends with the conjunction ("…, wenn sie"): every item is a condition
        introduced = bool(parent and re.search(pattern.pattern + r"(?:\s+[\w-]+){0,3}\s*[:,]?\s*$", parent, re.I))
        for q in stated_quantities(text, language, source):
            at = text.find(q.text)
            before = text[:at] if at >= 0 else ""
            marker = max((m.end() for m in pattern.finditer(before)), default=None)
            inside = introduced or (marker is not None and not CLAUSE_END.search(before[marker:]))
            (conditional if inside else plain).append(q)
    found = [q.text for q in conditional if _matches(q, required) and not _matches(q, elsewhere)
             and not any(p.text == q.text for p in plain)]
    if found:
        v.add("potential_issue", "condition_as_requirement",
              f"the wording states {', '.join(map(repr, dict.fromkeys(found)))} as a condition, but the logic requires it: is it "
              "the condition (`when`) of a permission or exemption rather than a duty?", ("require",))


def condition_not_in_logic(v, rule: dict, cited: set[str], source, language: str) -> None:
    """A sentence (the cited one, or the rule's own) that opens with a conditional conjunction ("Wenn …, muss …") states when the rule applies. A
    rule that holds no condition at all (no `when`, no exception, no case, nothing `unresolved`, no ambiguity about a
    condition) applies in every case: the condition was left in the description."""
    pattern = OPENING.get(language)
    if not pattern or rule.get("when") not in (None, True) or rule.get("exceptions"):
        return
    if any(k in node for node, _ in walk({"require": rule.get("require")}) for k in ("cases", "table", "unresolved", "when")):
        return
    if any(isinstance(a, dict) and a.get("about") == "condition" for a in (rule.get("review") or {}).get("ambiguities") or []):
        return
    own = str(rule.get("text") or "")
    opening = next((t for t in [own, *(_own_part(source.text_of(u), own) for u in sorted(cited))] if pattern.search(t)), None)
    if opening:
        v.add("potential_issue", "condition_not_in_logic",
              f"the sentence opens with a condition ({opening[:70]!r}…), but the rule has no `when`: it would apply in "
              "every case. State the condition as `when`, or as `unresolved` when it cannot be expressed.", ("when",))


def _own_part(sentence: str, text: str) -> str:
    """The part of a sentence of several duties ("Wenn A, muss B; C darf nicht …") that a rule's own text restates: a
    condition governs the part it opens."""
    from odos.rule_json.fidelity import _roots
    parts, words = [p for p in sentence.split(";") if p.strip()], _roots(text)
    return max(parts, key=lambda p: len(_roots(p) & words)) if len(parts) > 1 and words else sentence


# the wording of a limit by the side it permits (a maximum permits its value and less, a minimum its value and more): what
# stands before the value ("höchstens 15 m", "bis zu einer Höhe von 15 m") and what stands after it ("15 m … nicht überschreiten")
_OF = {"de": r"(?:\s+(?:ein\w*|der|die|das)\s+(?:[^\W\d]+\s+){1,3}von)?", "en": r"(?:\s+(?:an?|the)\s+(?:[^\W\d]+\s+){1,3}of)?"}
_BETWEEN = r"(?:[^\W\d]+\s+){0,3}"
LIMIT = {
    "de": {"max": (r"(?:höchstens|maximal|bis\s+zu|nicht\s+über|überschreiten\s+nicht|"
                   r"nicht\s+(?:mehr|größer|höher|länger|breiter|tiefer|schwerer|später)\s+als)" + _OF["de"],
                   _BETWEEN + r"nicht\s+über(?:schreiten|steigen|schritten)"),
           "min": (r"(?:mindestens|wenigstens|nicht\s+unter|unterschreiten\s+nicht|"
                   r"nicht\s+(?:weniger|kleiner|niedriger|kürzer|schmaler|leichter|früher)\s+als)" + _OF["de"],
                   _BETWEEN + r"nicht\s+unterschr(?:eiten|itten)")},
    "en": {"max": (r"(?:at\s+most|up\s+to|a\s+maximum\s+of|not\s+exceed(?:ing)?|not\s+(?:be\s+)?(?:above|over)|"
                   r"(?:not|no)\s+(?:be\s+)?(?:more|greater|higher|longer|wider|deeper|heavier|later)\s+than)" + _OF["en"],
                   _BETWEEN + r"not\s+be\s+exceeded"),
           "min": (r"(?:at\s+least|a\s+minimum\s+of|not\s+(?:be\s+)?(?:below|under)|"
                   r"(?:not|no)\s+(?:be\s+)?(?:less|fewer|smaller|lower|shorter|narrower|lighter|earlier)\s+than)" + _OF["en"], r"(?!)")},
}
# the side a comparison of a value with a literal states: fact <= literal states the maximum side
PERMITTED_SIDE = {"<=": "max", "<": "max", ">=": "min", ">": "min"}
# what a thing must stand ("loads up to 5 kN"): the end of a range, no maximum of what is measured of the thing
RANGE = re.compile(r"(?:bis|up\s+to|a\s+maximum)\b", re.I)


class Beside(NamedTuple):
    """Words that stand next to a quantity: the pattern they match, and both in the text."""
    key: str
    wording: str
    start: int
    stop: int


def beside(text: str, quantity: str, patterns: dict[str, tuple[str, str]]) -> list[Beside | None]:
    """For each mention of a quantity in a text, which of the `patterns` ({key: (what stands before it, what stands after
    it)}) stands directly next to it, or None."""
    out: list[Beside | None] = []
    at = text.find(quantity)
    while at >= 0:
        end, found = at + len(quantity), None
        for key, (pre, post) in patterns.items():
            before, after = re.search(rf"\b(?:{pre})\s+$", text[max(0, at - 80):at], re.I), re.match(rf"\s*(?:{post})\b", text[end:end + 80], re.I)
            if before or after:
                start, stop = at - len(before.group(0)) if before else at, end + len(after.group(0)) if after else end
                found = Beside(key, text[start:stop], start, stop)
                break
        out.append(found)
        at = text.find(quantity, end)
    return out


def with_literal(node: dict) -> tuple[str, float, str | None] | None:
    """(operator, value, unit) of a comparison of something with a number, as read with the number on its right side."""
    from odos.rule_json.validate import _number
    op, args = node.get("op"), as_list(node.get("args"))
    literals = [i for i, a in enumerate(args) if _number(a) or isinstance(a, dict) and _number(a.get("value")) and "fact" not in a]
    if op not in PERMITTED_SIDE or len(args) != 2 or len(literals) != 1:
        return None
    value = args[literals[0]]
    op = op if literals[0] == 1 else TURNED[op]
    return (op, float(value), None) if _number(value) else (op, float(value["value"]), value.get("unit"))


def states(quantity, value: float, unit: str | None) -> bool:
    """Whether a quantity of the wording is the number of a comparison. A number without a unit is a count or a share, no
    quantity with a unit ("Seile von 5 m Länge … an mindestens 5 Stellen")."""
    from odos.rule_json.validate import _matches
    counted = unit is None and quantity.unit is not None and (to_base(1, quantity.unit) or ("",))[0] != "ratio"
    return not counted and _matches(quantity, [(value, unit)])


def _demanded(node, negated: bool, path: tuple = ()) -> Iterator[tuple[dict, tuple]]:
    """The comparisons that must each hold for an expression to hold (`negated`: for its opposite), as they then read, with
    their paths. Not those that decide only together with something else: the condition in "every part of at least 5 m is
    marked" demands no length."""
    op, args = (node.get("op"), as_list(node.get("args"))) if isinstance(node, dict) else (None, [])
    if op in PERMITTED_SIDE:
        yield {**node, "op": OPPOSITE[op]} if negated else node, path
    elif op in ("not", "none") or op in ("all", "any", "or" if negated else "and"):
        for i, arg in enumerate(args):
            yield from _demanded(arg, negated != (op in ("not", "none")), (*path, "args", i))


def inverted_limit(v, rule: dict, cited: set[str], source, language: str) -> None:
    """A rule on the other side of a limit than its wording: a prohibition of what a maximum permits ("höchstens 15 m" as
    `must_not` of `<= 15`), or a duty to exceed it ("darf 15 m nicht überschreiten" as `must` of `> 15`). Reported is only
    a comparison with a value next to which the cited wording has the words of a maximum or minimum."""
    from odos.rule_json.source_text import stated_quantities
    patterns, modality = LIMIT.get(language), rule.get("modality")
    if not patterns or modality not in (*PROHIBITIONS, "must", "should"):
        return
    texts = [source.text_of(u) for u in sorted(cited)]
    for body, path in _requirements_of(rule):
        # what an alternative demands suffices, also in a prohibition
        forbids = modality in PROHIBITIONS and not (path[0] == "exceptions" and rule["exceptions"][path[1]].get("effect") == "alternative")
        for node, where in _demanded(body, forbids):
            op, value, unit = with_literal(node) or (None, 0.0, None)
            if op is None:
                continue
            side = PERMITTED_SIDE[op]
            stated = [hit for text in texts for q in stated_quantities(text, language, source) if states(q, value, unit)
                      for hit in beside(text, q.text, patterns)]
            if stated and all(hit and hit.key != side and (forbids or not RANGE.match(hit.wording)) for hit in stated):
                limit, wording = "maximum" if side == "min" else "minimum", next(hit.wording for hit in stated if hit)
                v.add("potential_issue", "inverted_limit",
                      f"the wording states the value as a {limit} ({wording!r}), and this {modality} {'forbids' if forbids else 'demands'} the "
                      f"wrong side of it: what a {limit} permits is `{'<=' if limit == 'maximum' else '>='}` (as `must`), what it forbids is "
                      f"`{'>' if limit == 'maximum' else '<'}` (as `must_not`).", (*path, *where))
                return
