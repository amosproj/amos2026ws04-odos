"""Safe repairs of a model's Rule JSON 3.0 answer.

A rule that is not valid Rule JSON is lost as a whole (`runner.finalize`), and a rule whose names or types do not fit
cannot be accepted: the review edits rules, not declarations. Many such rules leave no doubt about what they say and
only write it in a form the format does not have. This module rewrites exactly those forms.

The form of an answer, before the schema check:

* `repair_form`: one operand or entry written without its list; several sources on a node, which holds one; `elementId`
  for `element`; an open point under a heading the format does not list; a detail of a required record or act that the
  format has no key for (a record "for ten years"), kept in its label; a limit on a fact written as the definition of
  that fact, where the quoted modal words are a duty; "above the limit A, otherwise B" with B as a `replace` exception
  outside the rule's own condition;
* `binding_modal`: a recommendation quoting a modal verb that binds in this type of document (the "soll" of a statute);
* `qualify_facts`: a fact named without its object, read only by records about one object;
* `unique_ids`: one ID given to several rules of an answer.

How the rules use their facts, when the declarations are known:

* `about_the_object_read`: the one who must act (`actor`) named as the subject too, in a rule that reads only facts of one
  other object: the subject is the object whose facts decide the rule;
* `repair_uses`: a value (a text, a number, a date) where a requirement must be true or false: that the value is stated;
  a fact nobody declared that every rule reads as true or false: a yes/no fact;
* `listed_values`: a number compared with an enum that lists it as text, or the reverse: the listed value.

Everything else stays as written and is rejected or reported with its place. A repair never decides between two
readings and never removes a finding about what a rule states. Where it reads the answer rather than its form (the
limit, the binding verb, the two cases, the subject, the value, the detail in a label, and the undeclared fact, by `vocabulary.merge`) the
rule gets an open point: a person confirms it, and the rule is not shown as free of findings."""

from __future__ import annotations

import copy
import re
from collections import defaultdict
from collections.abc import Callable
from difflib import SequenceMatcher
from typing import Any

from odos.llm.extraction.answer_names import NAME, Renaming, ascii_text
from odos.rule_json import model, schemas
from odos.rule_json.completeness import implies
from odos.rule_json.fidelity import MODALS, conjuncts, modal_readings, norm
from odos.rule_json.semantics import is_actor

# what the format holds as a list (`args` of an operation, `exceptions` of a rule, …); `src` is a list only on a record
LISTS = {"args", "exceptions", "scopes", "references", "unless", "except", "cases", "states", "ambiguities", "notes"}
AS_WRITTEN = {"text", "title", "table", "reading", "values"}  # wording and data, not expressions
SOURCE_KEYS = {"elementId": "element", "sentenceId": "sentence"}  # as the document and its sentences name them
LABELLED = ("action", "evidence")  # what a person checks by its label: the format has no logic for it
COMPARISONS = {"==", "<", "<=", ">", ">=", "between"}
VALUE_TYPES = {"text", "number", "integer", "quantity", "date", "duration"}  # an enum lacks the value it is compared with
ALIKE = 0.85  # two property names this similar may be one fact: which one was meant is a person's decision


# ── the form of one record ────────────────────────────────────────────────────────────────────────────────────────────
def repair_form(record: dict) -> list[str]:
    """Rewrites a rule or scope in place; returns what was repaired (`single_item`, `node_sources`, `source_keys`,
    `open_point_heading`, `detail_in_label`, `limit_as_definition`, `case_outside_condition`)."""
    done: list[str] = []
    moved: list = []
    kept: list[str] = []
    definitions = schemas.rule_schema()["$defs"]
    headings = definitions["Ambiguity"]["oneOf"][1]["properties"]["about"]["enum"]

    def visit(node, top: bool = False):
        if isinstance(node, list):
            return [visit(x) for x in node]
        if not isinstance(node, dict):
            return node
        if any(key in node and name not in node for key, name in SOURCE_KEYS.items()):
            node = {SOURCE_KEYS.get(key, key) if SOURCE_KEYS.get(key) not in node else key: value for key, value in node.items()}
            done.append("source_keys")
        if isinstance(node.get("about"), str) and node["about"] not in headings and isinstance(node.get("text"), str):
            node = {**node, "about": "other"}
            done.append("open_point_heading")
        form = next((k for k in LABELLED if isinstance(node.get(k), str)), None)
        extra = {k: v for k, v in node.items() if form and k not in definitions[form.capitalize()]["properties"] and k not in LABELLED
                 and isinstance(v, (str, int, float)) and not isinstance(v, bool)}
        if form and extra:
            details = ", ".join(f"{k.replace('_', ' ')}: {v}" for k, v in extra.items() if str(v) not in node[form])
            node = {**{k: v for k, v in node.items() if k not in extra}, form: f"{node[form]} ({details})" if details else node[form]}
            done.append("detail_in_label")
            kept.append(node[form])
        out = {}
        for key, value in node.items():
            if value is not None and not isinstance(value, list) and (key in LISTS or key == "src" and top):
                value = [value]
                done.append("single_item")
            if key == "src":
                value = [visit(v) for v in value] if isinstance(value, list) else visit(value)
                if not top and isinstance(value, list) and value and len(model.sources(value)) == len(value):
                    one = _covering(value)
                    moved.extend(v for v in value if v is not one)
                    done.append("node_sources")
                    if one is None:
                        continue
                    value = one
            elif key not in AS_WRITTEN:
                value = visit(value)
            out[key] = value
        return out

    repaired = visit(record, top=True)
    if moved and isinstance(repaired.get("src"), list):
        cited = {(s.element, s.sentence) for s in model.sources(repaired["src"])}
        for source in moved:  # nothing the answer cites is lost: what the node cannot hold, the record cites
            parsed = model.sources(source)[0]
            if (parsed.element, parsed.sentence) not in cited:
                cited.add((parsed.element, parsed.sentence))
                # as text that completes the rule: as wording of its own (`primary`) it would bring in the scopes of that provision
                repaired["src"] = [*repaired["src"], {"element": parsed.element, **({"sentence": parsed.sentence} if parsed.sentence else {}),
                                                      "role": "reference"}]
    record.clear()
    record.update(repaired)
    for label in kept:
        open_point(record, f"The format has no place for part of what the answer states about {label[:200]!r}; it is kept in this "
                           "label. Check it against the text.", "other")
    if _limit_as_requirement(record):
        done.append("limit_as_definition")
    if _both_cases(record):
        done.append("case_outside_condition")
    return done


def _both_cases(rule: dict) -> bool:
    """"State the level if it exceeds 70 dB; if it does not, state that": a rule for the first case whose `replace`
    exception is the second. Its condition excludes the exception, which would never apply, so the rule is read as what
    both together say: it covers the two cases, and in the second the exception's requirement holds. A condition the
    exception does not contradict ("for machines, …") stays a condition of both."""
    when = rule.get("when")
    other = [e["when"] for e in model.as_list(rule.get("exceptions")) if isinstance(e, dict) and e.get("effect") == "replace"
             and "require" in e and isinstance(e.get("when"), dict)]
    if not other or not isinstance(when, dict):
        return False
    held = [(c, [o for o in other if implies(o, c, negated=True)]) for c in conjuncts(when)]
    if not any(against for _, against in held):
        return False
    widened = [{"op": "or", "args": [c, *copy.deepcopy(against)]} if against else c for c, against in held]
    rule["when"] = {**when, "args": widened} if len(widened) > 1 else widened[0]
    open_point(rule, "The condition of the rule excluded the case of its own exception, which would never have applied. The rule is read "
                     "for both cases: in the exception's case what the exception requires, otherwise what the rule requires. Check "
                     "both cases against the text.", "condition")
    return True


def _limit_as_requirement(rule: dict) -> bool:
    """A fact cannot be defined by comparing it with a value (`pressure` means `pressure <= 10 bar`): under a duty ("is to
    be limited to") that is the requirement that the fact keeps the limit."""
    fact, limit, reading = rule.get("defines"), rule.get("means"), rule.get("reading")
    if rule.get("type") != "definition" or not isinstance(fact, str) or "." not in fact or not isinstance(limit, dict) \
            or limit.get("op") not in COMPARISONS or not isinstance(limit.get("args"), list) \
            or not any(isinstance(a, dict) and a.get("fact") == fact for a in limit["args"]):
        return False
    modal = norm(str(reading.get("modal") or "")) if isinstance(reading, dict) else ""
    readings = set().union(*(modal_readings(modal, language) or () for language in MODALS))
    if readings not in ({"must"}, {"should"}):
        return False  # a prohibition may quote either side of the limit, and no duty may be meant at all
    for key in ("defines", "means"):
        rule.pop(key)
    rule.update({"type": "requirement", "subject": rule.get("subject") or fact.split(".", 1)[0], "modality": readings.pop(), "require": limit})
    open_point(rule, f"The answer wrote this as a definition of {fact} that compares {fact} with a limit. It is read as the "
                     "requirement that this limit is kept. Check the limit and what it applies to.", "other")
    return True


def binding_modal(rule: dict, pattern: str | None) -> bool:
    """A recommendation whose modal words the document type binds with (`ExtractionProfile.binding_modals`: "soll" in a
    German statute): a duty, or a prohibition. The quoted modal words decide, else the rule's own text."""
    if not pattern or rule.get("type") != "requirement" or rule.get("modality") not in ("should", "should_not"):
        return False
    modal = model.as_dict(rule.get("reading")).get("modal")
    words = norm(modal if isinstance(modal, str) and modal.strip() else str(rule.get("text") or ""))
    readings = [set(plain) for language in MODALS for form, plain, _ in MODALS[language] if re.search(form, words)]
    if not re.search(pattern, words) or {"should"} in readings:
        return False
    rule["modality"] = {"should": "must", "should_not": "must_not"}[rule["modality"]]
    open_point(rule, f"Written as a recommendation, but {words[:40]!r} binds in this kind of document: read as a "
                     f"{'prohibition' if rule['modality'] == 'must_not' else 'duty'}. It may leave room for a justified deviation in an "
                     "unusual case.", "other")
    return True


def _covering(entries: list):
    """The entry whose element contains the elements of all the others (or the only one), else None."""
    parsed = [model.sources(e)[0] for e in entries]
    return next((entry for entry, s in zip(entries, parsed) if len(entries) == 1 or not s.sentence
                 and all(o.element == s.element or o.element.startswith(s.element + "/") for o in parsed)), None)


def qualify_facts(data: dict, rules: list) -> tuple[dict, list, list[dict]]:
    """A fact always belongs to an object (`boat.length`). A declared fact without one (`length`) that only records
    about one object read is that object's; with several objects, or none, whose fact it is stays open."""
    facts, entities = model.as_dict(data.get("facts")), model.as_dict(data.get("entities"))
    bare = {n for n in facts if isinstance(n, str) and NAME.match(n) and n not in entities}
    if not bare:
        return data, rules, []
    scopes = model.as_list(data.get("scopes"))
    readers: dict[str, set] = defaultdict(set)
    for record in [*rules, *scopes]:
        if isinstance(record, dict):
            defined, subject = (record[k] if isinstance(record.get(k), str) else None for k in ("defines", "subject"))
            for name in bare & (model.facts_used(record) | {defined}):
                readers[name].add(None if defined == name else subject)
    mapping = {}
    for name, subjects in sorted(readers.items()):
        subject = next(iter(subjects)) if len(subjects) == 1 else None
        if isinstance(subject, str) and NAME.match(subject) and f"{subject}.{name}" not in facts:
            mapping[name] = f"{subject}.{name}"
    if not mapping:
        return data, rules, []
    names = Renaming({}, mapping)
    data = {**data, "facts": {mapping.get(k, k): v for k, v in facts.items()}}
    if scopes:
        data["scopes"] = [names.rewrite(s, top=True) for s in scopes]
    return data, [names.rewrite(r, top=True) if isinstance(r, dict) else r for r in rules], \
        [{"kind": "fact", "from": a, "to": b} for a, b in mapping.items()]


def unique_ids(rules: list) -> list[dict]:
    """Gives each later rule of an answer that repeats an ID its own (`r-1-2`), in place. References keep the first."""
    named = [r for r in rules if isinstance(r, dict) and isinstance(r.get("id"), str)]
    taken, seen, renamed = {r["id"] for r in named}, set(), []
    for rule in named:
        identifier, n = rule["id"], 2
        if identifier in seen:
            while f"{identifier}-{n}" in taken:
                n += 1
            rule["id"] = f"{identifier}-{n}"
            taken.add(rule["id"])
            renamed.append({"kind": "rule", "from": identifier, "to": rule["id"]})
        seen.add(rule["id"])
    return renamed


# ── how the rules use their facts ─────────────────────────────────────────────────────────────────────────────────────
def _expressions(record: dict) -> list[tuple[Any, Any, bool]]:
    """(container, key, whether it is a requirement) of every place of a record where a condition stands."""
    places: list = [(record, "when", False), (record, "for", False), (record, "require", True)]
    if "." not in str(record.get("defines", "")):  # the definition of a fact has its value as `means`, of any type
        places.append((record, "means", False))
    for exception in record.get("exceptions") or []:
        places += [(exception, "when", False), (exception, "require", True)]
        places += [(nested, "when", False) for nested in exception.get("exceptions") or []]
    unless = record.get("unless") or []
    return [p for p in places if p[1] in p[0]] + [(unless, i, False) for i in range(len(unless))]


def _map(node, env: dict, condition: bool, read: Callable, operation: Callable | None = None):
    """`node` rebuilt: every fact passed through `read(node, env, condition)`, every operation through `operation(node,
    env)`. `condition`: whether the place needs a truth value; `env`: item variable -> the collection it runs over."""
    if isinstance(node, list):
        return [_map(x, env, condition, read, operation) for x in node]
    if not isinstance(node, dict):
        return node
    if isinstance(node.get("fact"), str):
        return read(node, env, condition)
    if isinstance(node.get("cases"), list):
        out = {**node, "cases": [{**c, "when": _map(c.get("when"), env, True, read, operation),
                                  "then": _map(c.get("then"), env, condition, read, operation)} for c in node["cases"]]}
        return {**out, "else": _map(node["else"], env, condition, read, operation)} if "else" in node else out
    if "lookup" in node:
        return {**node, "lookup": _map(node["lookup"], env, False, read, operation)}
    if not isinstance(node.get("args"), list):
        return node
    if isinstance(node.get("over"), str):
        read({"fact": node["over"]}, env, False)
        env = {**env, node.get("as", "$item"): node["over"]}
    truth = node.get("op") in ("and", "or", "not", "all", "any", "none", "count") \
        or node.get("op") in ("==", "!=") and any(isinstance(a, bool) for a in node["args"])
    node = {**node, "args": _map(node["args"], env, truth, read, operation)}
    return operation(node, env) if operation else node


class _Names:
    """The declared fact a reference in an expression means (`boat.length`, `boat.engine.power`, `$b.length`)."""

    def __init__(self, entities: dict, facts: dict):
        self.entities, self.facts = entities, facts

    def owner(self, name: str, env: dict) -> tuple[str, str] | None:
        """(entity, property) of the last step of a path; None when a step before it cannot be followed."""
        first, *steps = name.split(".")
        head: str | None = first
        if first.startswith("$"):
            over = env.get(first)
            head = self._items(self.fact(over, {k: v for k, v in env.items() if k != first})) if over else None
        for step in steps[:-1]:
            head = self._items(model.fact_of(self.entities, self.facts, head, step), ("relation",))
        return (head, steps[-1]) if head is not None and head in self.entities and steps else None

    def fact(self, name: str, env: dict) -> str | None:
        owner = self.owner(name, env)
        return model.fact_of(self.entities, self.facts, *owner) if owner else None

    def type(self, name: str | None) -> str | None:
        return (self.facts.get(name) or {}).get("type") if name else None

    def _items(self, name: str | None, types: tuple = ("relation", "collection")) -> str | None:
        return self.facts[name].get("items") if self.type(name) in types else None


def about_the_object_read(rules: list[dict], entities: dict, facts: dict) -> list[dict]:
    """"The lender keeps the test report of the bicycle" is a rule about the bicycle for which the lender must act. An
    answer that names the lender as `actor` and as subject too, but reads only facts of the bicycle, cannot be checked for
    a lender: nothing says which bicycles are theirs. Its subject becomes the object it reads, in place. Left as written
    when a relation or collection between the two is declared (the facts may be read through it), and when rules refer to
    each other's result, which must have one subject."""
    referred = {str(model.as_dict(r.get("target")).get("rule")) for r in rules}.union(*(model.rules_referenced(r) for r in rules))
    done = []
    for rule in rules:
        person, actor = rule.get("subject"), rule.get("actor")
        # (a name without a point is the `for` of an act: how long it lasts)
        objects = {name.split(".", 1)[0] for name in model.facts_used(model.stated(rule)) if "." in name}
        if not isinstance(person, str) or not isinstance(actor, str) or len(objects) != 1 or not objects <= set(entities) \
                or rule["id"] in referred or model.rules_referenced(rule):
            continue
        thing = objects.pop()
        if is_actor(entities, person, actor) and not model.related(entities, person, thing) and not _linked(entities, facts, person, thing):
            rule["subject"] = thing
            done.append(_reported("actor_as_subject", thing, [rule],
                                  f"The answer names {actor!r} as the one who must act and as what the rule is about, but every fact it "
                                  f"reads is one of {_label(entities, thing)!r}. It is read as a rule about {_label(entities, thing)!r}. "
                                  "Check that it holds for each of them."))
    return done


def _label(entities: dict, name: str) -> str:
    return str(model.as_dict(entities.get(name)).get("label") or name.replace("_", " "))


def _linked(entities: dict, facts: dict, a: str, b: str) -> bool:
    """Whether a declared relation or collection leads from one of two objects to the other."""
    links = [(name.split(".", 1)[0], d.get("items")) for name, d in facts.items() if d.get("type") in ("relation", "collection")]
    return any(model.related(entities, x, owner) and model.related(entities, y, items) for owner, items in links for x, y in ((a, b), (b, a)))


def repair_uses(rules: list[dict], scopes: list[dict], entities: dict, facts: dict, known: tuple[dict, dict] = ({}, {})) -> list[dict]:
    """Repairs in place how the records of an answer use its facts, and adds to `facts` the yes/no facts it did not
    declare (`condition_declared`: a guess, see `vocabulary.Part`). `known`: entities and facts declared elsewhere (the
    vocabulary). Returns {"kind", "fact", "records"}."""
    subjects: dict[str, dict] = {r["subject"]: {} for r in [*rules, *scopes] if isinstance(r.get("subject"), str)}
    names = _Names({**subjects, **known[0], **entities}, {**known[1], **facts})
    stated: dict[str, list] = defaultdict(list)
    undeclared: dict[str, list[tuple[dict, bool]]] = defaultdict(list)
    for record in [*rules, *scopes]:
        for container, key, requirement in _expressions(record):

            def read(node, env, condition, record=record, requirement=requirement):
                owner = names.owner(node["fact"], env)
                name = names.fact(node["fact"], env)
                if owner and name is None:
                    undeclared[".".join(owner)].append((record, condition))
                elif requirement and condition and names.type(name) in VALUE_TYPES:
                    stated[name].append(record)
                    return {"op": "known", "args": [{"fact": node["fact"]}], **({"src": node["src"]} if "src" in node else {})}
                return node

            container[key] = _map(container[key], {}, True, read)

    done = []
    for name, records in sorted(stated.items()):
        done.append(_reported("value_as_statement", name, records,
                              f"The answer names the value {name} where a requirement must stand. It is read as: this value is "
                              "stated. Check that the text requires no more than that (a certain value, for example)."))
    for name, readers in sorted(undeclared.items()):
        entity, prop = name.split(".", 1)
        own = {n.split(".", 1)[1] for n in names.facts if model.related(names.entities, entity, n.split(".", 1)[0])}
        if all(condition for _, condition in readers) and not any(p == prop or SequenceMatcher(None, p, prop).ratio() >= ALIKE for p in own):
            facts[name] = {"label": _in_words(prop, str(readers[0][0].get("text") or "")), "type": "boolean"}
            done.append(_reported("condition_declared", name, [record for record, _ in readers]))
    return done


def listed_values(rules: list[dict], scopes: list[dict], entities: dict, facts: dict) -> list[dict]:
    """Writes a number that an enum lists as text (`2` and "2"), or the reverse, as the enum lists it, in place."""
    names, changed = _Names(entities, facts), defaultdict(list)
    for record in [*rules, *scopes]:
        for container, key, _ in _expressions(record):

            def operation(node, env, record=record):
                if node["op"] not in ("==", "!=", "in", "not_in"):
                    return node
                read = [names.fact(a["fact"], env) for a in node["args"] if isinstance(a, dict) and isinstance(a.get("fact"), str)]
                enum = next((n for n in read if names.type(n) == "enum"), None)
                args = _as_listed(node["args"], facts[enum].get("values") or []) if enum else node["args"]
                if args != node["args"]:
                    changed[enum].append(record)
                return {**node, "args": args}

            container[key] = _map(container[key], {}, True, lambda node, env, condition: node, operation)
    return [_reported("listed_value", name, records) for name, records in sorted(changed.items())]


def _as_listed(value, values: list):
    if isinstance(value, list):
        return [_as_listed(v, values) for v in value]
    if isinstance(value, (dict, bool)) or value in values:
        return value
    same = [v for v in values if value_text(v) == value_text(value)]
    return same[0] if len(same) == 1 else value


def value_text(value) -> str:
    """The text of an enum's value: 2, 2.0 and "2" are one value."""
    return str(int(value)) if isinstance(value, float) and value.is_integer() else str(value).strip()


def _in_words(name: str, wording: str) -> str:
    """A property name as words, with the letters the wording has (`fuer_druck` for a text with "für Druck")."""
    written = {ascii_text(w).lower(): w.lower() for w in re.findall(r"\w+", wording)}
    return " ".join(written.get(word, word) for word in name.split("_") if word)


def _reported(kind: str, fact: str, records: list[dict], question: str | None = None) -> dict:
    records = list({id(r): r for r in records}.values())
    if question:
        for record in records:
            open_point(record, question)
    return {"kind": kind, "fact": fact, "records": sorted(str(r.get("id")) for r in records)}


def open_point(record: dict, text: str, about: str = "term") -> None:
    """An open point for the reviewer on a rule. A scope has no `review` in the format: the run's report names it."""
    if "type" in record:
        review = model.as_dict(record.get("review"))
        record["review"] = {**review, "ambiguities": [*model.as_list(review.get("ambiguities")), {"about": about, "text": text}]}
