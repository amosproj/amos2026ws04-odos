"""Extracting a document again: the new candidates are merged with the job's previous Rule JSON 3.0 rule set.

What a person decided on stays exactly as it was: accepted, rejected and edited rules and scopes keep their record, their
ID, their declarations and their decision. A draft nobody decided on is replaced where the new run states the same thing
from the same passage: that is its new version, and it takes over the ID, so references to it and the names in later
work stay valid. Everything else is kept or added:

| the new candidate, compared with the previous rules of the passages it states | |
|---|---|
| says exactly the same (the same logic, whatever the order, units, labels and wording) | not added: the previous rule stays |
| another version of a draft nobody decided on | replaces the draft |
| the same, but it leaves out something the draft states | added beside the draft |
| another reading of an accepted or edited rule (or one that does not apply here) | not added, listed in `otherReadings` |
| another reading of a rule rejected as wrongly extracted | added: that is what a new extraction is for |
| a requirement of its own, also from the same sentence | added |

Two records are readings of one statement when neither states a passage that the other does not and they are about the same
facts, or say one thing in the same words; where the runs have no name in common for the facts, when both have the same
number or stand alone there and are not worded as two different things or acts (`_Reading.same_statement`). Each previous
record has at most one new version.

A previous draft the new run did not find again stays (a requirement is never lost to the variation between two runs) and
says so in its notes when the run did read its passage. The complete previous rule set is stored with the run
(`previous-rules.json`), and `_generation.incremental` lists every rule that was replaced, repeated or put aside.

A decision is carried into the new revision with the dependency hash it was made on. Whether it is still in force is
decided again on the new rule set (`odos.rule_reviews`): if the new candidates add something an accepted rule depends on
(a derogation that covers it or a further rule under it, a definition of a fact it reads, a further relation to an object
it reads), the acceptance is shown as stale, not carried. The declarations it was made on stay as they are. One that
lapsed before stays recorded as lapsed."""

from __future__ import annotations

import copy
import re
from collections import Counter, defaultdict
from collections.abc import Callable
from dataclasses import replace

from odos.llm.extraction import vocabulary as vocab
from odos.rule_json import classification, model
from odos.rule_json.completeness import not_selected
from odos.rule_json.fidelity import _roots, _shares
from odos.rule_json.review import Context, closure, effective_ruleset, read_facts, scope_declarations, scope_key, scopes_by_id, sha256, suggestions
from odos.rule_json.statement import statement
from odos.rule_json.validate import coverage, validate

STATEMENT = ("require", "means", "effect", "governs", "unless")  # where a record says what it demands, defines or covers
# two records of one passage whose texts share fewer of their words than this are worded as two different things (two
# readings of one statement shared at least 24 % in 50 graded runs, two statements under one number at most 6 %)
ALIKE = 0.2
# Two texts that share this many of their words are one wording. It is one statement, whatever facts the two runs chose for
# it, unless it joins several ("… are 8 mm thick and undamaged"), of which each run may have found another one.
SAME = 0.9
JOINED = re.compile(r";|\b(?:und|sowie|noch|als auch|bzw|beziehungsweise|and|nor|as well as|respectively)\b", re.IGNORECASE)


def passages(record: dict) -> frozenset:
    """The sentences (or whole elements) whose wording the record itself states."""
    return frozenset((s.element, s.sentence) for s in model.sources(record.get("src")) if s.role == "primary")


def _inside(part: frozenset, whole: frozenset) -> bool:
    """True if every passage of `part` is one of `whole`, or a sentence of an element cited there as a whole."""
    return all(p in whole or (p[0], None) in whole for p in part)


def _subjects(node, facts: set[str], negated: bool = False) -> set[tuple[str, str | None]]:
    """What a statement is about: the `facts` it reads, one with a limit together with the direction of the limit ("at
    least 8 mm" and "at most 12 mm" are two statements about one thickness)."""
    limited = set()

    def visit(x, negated):
        if isinstance(x, list):
            for item in x:
                visit(item, negated)
        elif isinstance(x, dict):
            op, args = x.get("op"), x.get("args")
            if op in ("<", "<=", ">", ">=") and isinstance(args, list):
                for side, arg in enumerate(args[:2]):
                    above = (op in (">", ">=")) == (side == 0)
                    limited.update((name, "least" if above != negated else "most") for name in model.facts_used(arg) & facts)
            for key, value in x.items():
                if key != "table":
                    visit(value, negated != (op == "not"))

    visit(node, negated)
    return limited | {(name, None) for name in facts - {n for n, _ in limited}}


class _Run:
    """The names in one of the two rule sets. `both`: the facts both of them declare."""

    def __init__(self, ruleset: dict, both: set[str]):
        self.ruleset, self.both = ruleset, both
        self.rules, self.scopes = model.rules_by_id(ruleset), scopes_by_id(ruleset)

    def unnumbered(self, record: dict) -> dict:
        """The record with what the rules and scopes it refers to state in place of their IDs: every run numbers its own."""
        def content(known: dict, name):
            return [sorted(map(str, passages(known[name]))), statement(known[name])] if isinstance(name, str) and name in known else name

        out = copy.deepcopy(record)
        for node, _ in model.walk(out):
            if "rule" in node:
                node["rule"] = content(self.rules, node["rule"])
        if isinstance(out.get("scopes"), list):
            out["scopes"] = [content(self.scopes, s) for s in out["scopes"]]
        return out

    def changed_by(self, target) -> frozenset:
        """The passages of the requirement a derogation changes."""
        target = model.as_dict(target)
        if isinstance(target.get("element"), str):
            return frozenset({(target["element"], None)})
        return passages(self.rules[target["rule"]]) if isinstance(target.get("rule"), str) and target["rule"] in self.rules else frozenset()


class _Reading:
    """A record with what the comparison of two runs needs of it. `edited`: the version a reviewer made of it."""

    def __init__(self, record: dict, run: _Run, position: int, edited: dict | None = None):
        self.record, self.id, self.position = record, str(record.get("id")), position
        effective = edited or record
        self.passages = passages(record) | passages(effective)
        self.statements = {statement(run.unnumbered(r)) for r in (record, effective)}
        self.kind = effective.get("type")
        self.term = effective.get("defines") if self.kind == "definition" else None
        # what a derogation or a scope states is when it applies; a requirement or a definition only applies under conditions
        keys = STATEMENT if self.kind in ("requirement", "definition") else (*STATEMENT, "when", "for")
        self.body = {k: effective[k] for k in keys if k in effective}
        self.subjects = _subjects(self.body, read_facts(self.body, run.ruleset), effective.get("modality") in ("must_not", "should_not"))
        self.named = {name for name, _ in self.subjects} & run.both
        self.words, self.joined = _roots(effective.get("text")), JOINED.search(str(effective.get("text"))) is not None
        self.acts = _roots(" ".join(str(n[k]) for n, _ in model.walk(self.body) for k in ("action", "evidence") if k in n))
        self.governs = frozenset(model.scope_parts(effective)) if "governs" in effective else None
        self.changes = run.changed_by(effective.get("target"))
        self.alone = False  # the only record of its kind that states exactly these passages in its run
        self.own_wording = False  # its text is one statement, and no other record of its passage in its run is worded like it

    def same_passage(self, other: _Reading) -> bool:
        """Neither states a passage that the other does not: two items of a list are two statements, although both
        records cite the sentence that introduces the list. One sentence may also state where several parts apply, or
        that several requirements do not, each in a scope or derogation of its own."""
        if self.governs is not None and other.governs is not None and not self.governs & other.governs:
            return False
        return all(bool(a and b) and (_inside(a, b) or _inside(b, a)) or changed and not (a and b)
                   for a, b, changed in ((self.passages, other.passages, False), (self.changes, other.changes, True)))

    def alike(self, other: _Reading) -> float:
        return _share(self.words, other.words)

    def same_statement(self, other: _Reading) -> bool:
        """Two readings of one statement (see the module docstring)."""
        if (self.kind, self.term) != (other.kind, other.term) or not self.same_passage(other):
            return False
        if self.term or self.subjects & other.subjects:
            return True
        if self.own_wording and other.own_wording and self.alike(other) >= SAME:
            return True
        if self.named or other.named:
            return False  # both runs have a name for what one of them is about, and the other is not about it
        if self.acts and other.acts and not _shares(self.acts, other.acts):
            return False
        return (self.id == other.id or self.passages == other.passages and self.alone and other.alone) and self.alike(other) >= ALIKE

    def closeness(self, other: _Reading) -> float:
        return _share(self.passages, other.passages) + 2 * _share(self.subjects, other.subjects) + self.alike(other) + (self.id == other.id) / 4


def _share(a, b) -> float:
    return len(a & b) / len(a | b) if a | b else 0.0


def _readings(records: list[dict], run: _Run, edits: dict[str, dict | None]) -> list[_Reading]:
    out = [_Reading(r, run, n, edits.get(str(r.get("id")))) for n, r in enumerate(records)]
    count = Counter((r.kind, r.passages) for r in out)
    of: dict[str, list[_Reading]] = defaultdict(list)
    for reading in out:
        for element in {e for e, _ in reading.passages}:
            of[element].append(reading)
    for reading in out:
        reading.alone = count[reading.kind, reading.passages] == 1
        reading.own_wording = bool(reading.words) and not reading.joined and all(
            reading.alike(r) < SAME for e, _ in reading.passages for r in of[e] if r is not reading and r.kind == reading.kind)
    return out


def _beside(readings: list[_Reading]) -> Callable[[_Reading], list[_Reading]]:
    """The function that gives those of the `readings` that are of the kind and the passage of another one."""
    of: dict[str, list[_Reading]] = defaultdict(list)
    for reading in readings:
        for element in sorted({e for e, _ in reading.passages}):
            of[element].append(reading)

    def find(other: _Reading) -> list[_Reading]:
        near = {r.position: r for e, _ in other.passages for r in of.get(e, ())}
        return [near[n] for n in sorted(near) if near[n].kind == other.kind and near[n].same_passage(other)]
    return find


def _pairs(previous: list[_Reading], candidates: list[_Reading]) -> dict[int, _Reading]:
    """{position of a candidate: the previous record it is another reading of}, each used once, the closest pairs first."""
    near = _beside(previous)
    possible = sorted(((c.closeness(p), c.position, p) for c in candidates for p in near(c) if c.same_statement(p)),
                      key=lambda t: (-t[0], t[1], t[2].position))
    found, used = {}, set()
    for _, i, p in possible:
        if i not in found and p.position not in used:
            found[i] = p
            used.add(p.position)
    return found


def _says_less(draft: _Reading, new: list[_Reading], facts: dict) -> bool:
    """True if the new records of the draft's passage (`new`) leave out something it states: then it stays beside its new
    version. Not when they hold wording, an act or a record, or a fact the document did not have before (`facts`: those it
    had), which may be the same thing in another form or under another name; nor for a relation that is only walked along
    or a fact nobody declared, which states nothing."""
    said = set().union(set(), *(c.subjects for c in new))
    left_out = {name for name, limit in draft.subjects - said if name in facts and (limit or facts[name].get("type") != "relation")}
    return bool(left_out) and all(name in facts for name, _ in said) and not any(
        leaf in node for c in new for node, _ in model.walk(c.body) for leaf in model.LEAVES)


def _refers_to(record: dict | None) -> set[str]:
    """The rules a record refers to: in a condition, as the target of a derogation, or in a reference."""
    return {n["rule"] for n, _ in model.walk(record or {}) if isinstance(n.get("rule"), str)}


def _settled(entry: dict | None) -> str | None:
    """How a person decided on a record: "kept" (accepted, edited, or rejected because it does not apply), "wrong"
    (rejected as wrongly extracted), or None. A decision that lapsed because something it depends on changed still counts."""
    if not entry:
        return None
    state = entry.get("staleDecision") or entry.get("state")
    if state == "rejected":
        return "kept" if entry.get("rejection") == "not_applicable" else "wrong"
    return "kept" if state == "accepted" or entry.get("edited") else None


def outlook(previous: dict, reviews: dict, owns: Callable[[str], bool]) -> dict[str, int]:
    """Before a run that reads the elements `owns` names: how many previous rules a person decided on (they stay as they
    are) and how many drafts nobody decided on state a passage it reads (it may replace them by their new version)."""
    settled = {i: _settled(e) for i, e in (reviews or {}).get("rules", {}).items()}
    rules = [r for r in previous.get("rules", []) if isinstance(r, dict)] if isinstance(previous, dict) else []
    undecided = [r for r in rules if not settled.get(r.get("id"))]
    return {"decided": len(rules) - len(undecided), "drafts": sum(any(owns(e) for e in model.primary_elements(r)) for r in undecided)}


class _Merge:
    """The previous records of one kind (rules or scopes) and the new candidates, sorted into what stays and what comes.
    `key`: the review key of a record; `before` and `after`: the two rule sets."""

    def __init__(self, previous: list[dict], candidates: list[dict], entries: dict, run: str, key: Callable[[str], str],
                 before: dict, after: dict):
        both = set(before.get("facts") or {}) & set(after.get("facts") or {})
        edits = {str(r.get("id")): (entries.get(key(str(r.get("id")))) or {}).get("effectiveRule") for r in previous}
        old, new = _readings(previous, _Run(before, both), edits), _readings(candidates, _Run(after, both), {})
        settled = {p.id: _settled(entries.get(key(p.id))) for p in old}
        self.equal, repeated, remaining = [], set(), []
        near, stating = _beside(old), defaultdict(list)
        for p in old:
            for said in p.statements:
                stating[said].append(p)
        for c in new:
            same = next((p for said in c.statements for p in stating[said] if c.same_passage(p) or not c.passages), None)
            if same is None and not c.body:  # it names a term whose meaning the previous definition states
                same = next((p for p in near(c) if p.body and c.same_statement(p)), None)
            if same is None:
                remaining.append(c)
            else:
                self.equal.append({"id": same.id, "candidate": c.id})
                repeated.add(same.id)
        self.found_again = [p.record for p in old if settled[p.id] is None and p.id in repeated]
        drafts = [p for p in old if settled[p.id] is None and p.id not in repeated]
        versions = _pairs([p for p in old if settled[p.id] != "wrong" and p.id not in repeated], remaining)

        # another reading of what a person decided on; also a second one that repeats the rest of it (one of its criteria)
        aside = {i: p for i, p in versions.items() if settled[p.id] == "kept"}
        near = _beside(remaining)
        for i, p in list(aside.items()):
            read = set(new[i].subjects)
            for c in near(p):
                if c.position not in versions and c.position not in aside and c.subjects and c.same_statement(p) and c.subjects <= p.subjects - read:
                    aside[c.position] = p
                    read |= c.subjects
        self.other_readings = [{"id": aside[i].id, "record": new[i].record} for i in sorted(aside)]
        self.aside = {new[i].id for i in aside}

        # drafts with a new version, and those whose content the new records state in another division: in what they say
        # beyond the draft each of them replaces. One that a record which stays refers to is never dropped
        near_all = _beside(new)
        versions = {i: p for i, p in versions.items() if i not in aside and not _says_less(p, near_all(p), before.get("facts") or {})}
        self.replaced: list[dict[str, str | None]] = [{"id": p.id, "by": new[i].id} for i, p in sorted(versions.items())]
        self.gone = {p.id for p in versions.values()}
        referred = set().union(set(), *(_refers_to(r) for p in old if p.id not in self.gone for r in (p.record, edits.get(p.id))))
        for p in drafts:
            if p.id in self.gone | referred or not p.subjects:
                continue
            beyond = [(c, c.subjects - (versions[c.position].subjects if c.position in versions else set())) for c in near(p) if c.position not in aside]
            if p.subjects <= set().union(set(), *(said for _, said in beyond)) \
                    and _inside(p.passages, frozenset().union(*(c.passages for c, _ in beyond))):
                self.gone.add(p.id)
                self.replaced.append({"id": p.id, "by": None})
        self.kept = [p.record for p in old if p.id not in self.gone]
        self.not_found = [p for p in drafts if p.id not in self.gone]

        self.added: list[dict] = []
        self.renamed: dict[str, str] = {}
        reserved = {r.get("id") for r in self.kept} | {p.id for p in versions.values()}
        for c in remaining:
            if c.position in aside:
                continue
            new_id = versions[c.position].id if c.position in versions else c.id
            if c.position not in versions and new_id in reserved:
                new_id, n = f"{c.id}-revision-{run}", 1
                while new_id in reserved:
                    n += 1
                    new_id = f"{c.id}-revision-{run}-{n}"
            reserved.add(new_id)
            if new_id != c.id:
                self.renamed[c.id] = new_id
            self.added.append({**copy.deepcopy(c.record), "id": new_id})
        # where the merged set says what a candidate says
        self.ids: dict[str, str] = {**{e["candidate"]: e["id"] for e in self.equal}, **{new[i].id: aside[i].id for i in aside}, **self.renamed}


def _follow_ids(records: list[dict], rules: _Merge, scopes: _Merge) -> None:
    """The rules and scopes new records refer to, by their IDs in the merged set."""
    vocab._rename_rule_ids(records, rules.ids)
    for record in records:
        if isinstance(record.get("scopes"), list):
            record["scopes"] = [scopes.ids.get(s, s) for s in record["scopes"]]


def _note_not_found(rules: _Merge, read: dict) -> list[str]:
    """Says on each draft this run did not find again that it read the passage, and takes the note back from those it
    found; returns the IDs of the former. `read` (`_generation.coverage`): `scope` (None: the whole document) without the
    text of parts that failed (`notRead`)."""
    scope, unread, lost = read.get("scope"), read.get("notRead") or [], []
    for record in rules.found_again:
        review = record.get("review") or {}
        if NOT_FOUND in (review.get("notes") or []):
            review["notes"] = [n for n in review["notes"] if n != NOT_FOUND]
            if not review["notes"]:
                del review["notes"]
    for reading in rules.not_found:
        if reading.passages and all((scope is None or any(model.within(e, r) for r in scope)) and not any(model.within(u, e) for u in unread)
                                    for e, _ in reading.passages):
            notes = reading.record.setdefault("review", {}).setdefault("notes", [])
            if NOT_FOUND not in notes:
                notes.append(NOT_FOUND)
            lost.append(reading.id)
    return lost


def _suggestions(previous: dict, result, rules: _Merge, scopes: _Merge, merged: vocab.Merged) -> list[dict]:
    """The corrections both runs kept for the reviewer, each for the record that is in the merged set. A new one takes the
    place of the previous one for the same record; one for a reading that was put aside or replaced goes with it."""
    out = {}
    for old in suggestions(previous):
        if old.get("target") in {r.get("id") for r in (scopes if old.get("kind") == "scope" else rules).kept}:
            out[old.get("kind"), old["target"]] = old
    for new in suggestions({"_generation": result.generation}):
        records = scopes if new.get("kind") == "scope" else rules
        if (target := str(new.get("target"))) not in records.aside:
            target = records.ids.get(target, target)
            out[new.get("kind"), target] = followed = merged.follow(new, target)
            _follow_ids([followed["record"]], rules, scopes)
    return list(out.values())


def _still_needed(previous: dict, rules: _Merge, scopes: _Merge, edits: dict[str, dict], decided: set[str]) -> vocab.Vocabulary:
    """The previous declarations without those only replaced drafts needed: the new run declares its own names for what
    it states instead, and an outdated declaration of the same name must not overrule them. What a kept record needs is
    what its decision is bound to (`review.closure`), for the record itself and for the version a reviewer made of it. What
    a decision is bound to (`decided`: the review keys) is fixed: a changed declaration would make the decision lapse."""
    kept = {**previous, "rules": rules.kept, "scopes": scopes.kept}
    needed_facts, needed, named, fixed = set(), set(), set(), set()
    for version in (kept, effective_ruleset(kept, edits)):
        context = Context(version)
        closures = [closure(version, r["id"], context=context) for r in version["rules"] if isinstance(r.get("id"), str)]
        needed_facts |= set().union(set(), *(c.facts for c in closures), *(read_facts(s, version) for s in version["scopes"]))
        needed |= set().union(set(), *(c.entities for c in closures))
        fixed |= set().union(set(), *(c.facts | c.entities for c in closures if c.rule in decided),
                             *(names for s in version["scopes"] if scope_key(str(s.get("id"))) in decided for names in scope_declarations(version, s)))
        named |= {r.get(k) for r in [*version["rules"], *version["scopes"]] for k in ("subject", "actor", "defines")}
    known = effective_ruleset(previous, edits)  # with what an edit took over from a suggestion
    gone = [r for r in [*previous.get("rules", []), *(previous.get("scopes") or [])]
            if isinstance(r, dict) and r.get("id") in rules.gone | scopes.gone]
    dropped = set().union(set(), *(read_facts(model.stated(r), previous) for r in gone)) - needed_facts
    declared = {n: d for n, d in (known.get("facts") or {}).items() if n not in dropped}
    entities = known.get("entities") or {}
    named |= {n.split(".", 1)[0] for n in declared} | {d.get("items") for d in declared.values() if isinstance(d, dict)}
    needed |= set().union(set(), *(model.lineage(entities, n) for n in named if isinstance(n, str)))
    orphans = {r.get(k) for r in gone for k in ("subject", "actor", "defines")} | {n.split(".", 1)[0] for n in dropped}
    entities = {n: d for n, d in entities.items() if n in needed or n not in orphans}
    return replace(vocab.Vocabulary.from_rulesets(("previous", {"entities": entities, "facts": declared})), fixed=fixed)


def _carried(entry: dict | None, record: dict, extraction: str | None) -> dict | None:
    """The decision on a record that stays, for the new revision, or None when there is none."""
    if not entry or entry.get("ruleSha256") != sha256(record):
        return None
    lapsed = entry.get("staleDecision")
    if entry["state"] == "pending" and not entry["edited"] and not lapsed:
        return None
    # without the hash it was made on, a decision that lapsed stays lapsed
    return {**copy.deepcopy(entry), "fromExtractionId": extraction, "lastEventId": 0,
            **({"state": lapsed, "dependencySha256": None} if lapsed else {})}


def merge_previous(result, previous: dict, reviews: dict, legal: dict | None = None):
    """`result` (an `ExtractionResult`) merged with the previous rule set (see the module docstring); returns it."""
    run = str(result.generation.get("runId", ""))[:8]
    originals = [copy.deepcopy(r) for r in previous.get("rules", []) if isinstance(r, dict)]
    previous_scopes = [copy.deepcopy(s) for s in previous.get("scopes", []) or [] if isinstance(s, dict)]
    decisions, scope_decisions = (reviews or {}).get("rules", {}), (reviews or {}).get("scopes", {})
    after = {**result.header, "entities": result.header.get("entities") or {}, "facts": result.header.get("facts") or {}, "rules": result.rules}

    rules = _Merge(originals, [r for r in result.rules if isinstance(r, dict)], decisions, run, lambda i: i, previous, after)
    scopes = _Merge(previous_scopes, [s for s in result.header.get("scopes", []) or [] if isinstance(s, dict)],
                    scope_decisions, run, scope_key, previous, after)
    _follow_ids(rules.added, rules, scopes)

    lost = _note_not_found(rules, result.generation.get("coverage") or {})

    edits = {key: e["effectiveRule"] for key, e in {**decisions, **scope_decisions}.items() if isinstance(e.get("effectiveRule"), dict)}
    carry = {key: entry for key, record in [*((r.get("id"), r) for r in rules.kept), *((scope_key(s["id"]), s) for s in scopes.kept)]
             if (entry := _carried({**decisions, **scope_decisions}.get(key), record, (reviews or {}).get("extractionId")))}
    known = _still_needed(previous, rules, scopes, edits, {str(key) for key in carry})
    merged = vocab.merge([vocab.Part("previous", 0, known.entities, known.facts, scopes.kept, []),
                          vocab.Part("revision", 1, after["entities"], after["facts"], scopes.added, rules.added)], known)

    result.rules = rules.kept + merged.rules
    result.header = {**result.header, "entities": merged.entities, "facts": merged.facts}
    result.header.pop("scopes", None)
    if merged.scopes:
        result.header["scopes"] = merged.scopes
    ruleset = {**result.header, "rules": result.rules}
    # what both extractions covered together; the whole document as soon as one of them covered it
    scopes_covered = [((g or {}).get("coverage") or {}).get("scope") for g in (previous.get("_generation"), result.generation)]
    covered = list(dict.fromkeys(i for ids in scopes_covered for i in ids)) if all(isinstance(ids, list) and ids for ids in scopes_covered) else None
    report = validate(ruleset, legal, scope=covered)
    result.generation["coverage"] = ({**coverage(ruleset, legal, covered), "scope": covered} if legal
                                     else result.generation.get("coverage"))
    by_rule: dict[str, set] = {}
    for f in report.findings:
        if f["rule"]:
            by_rule.setdefault(f["rule"], set()).add(f["category"])
    invalid = sorted(r for r, c in by_rule.items() if "invalid_logic" in c)
    if isinstance(status := result.generation.get("extractionStatus"), dict):  # the earlier run may have read the provision
        status.pop("applicabilityNotSelected", None)
        if unselected := not_selected(report.findings):
            status["applicabilityNotSelected"] = unselected
    selection = ((result.generation.get("selection") or {}).get("articleIds") if isinstance(result.generation.get("selection"), dict)
                 else None) or covered
    classes = classification.rule_classes(ruleset, report.findings, legal, selection)
    flagged = sorted(r for r, c in classes.items() if c == "potential_issues")
    result.generation["rulesWithIssues"] = [{"id": r} for r in invalid]
    result.generation["counts"].update({"retained": len(result.rules), "accepted": len(result.rules) - len(invalid),
                                        "invalid": len(invalid), "flagged": len(flagged),
                                        "classes": classification.class_counts(classes)})
    result.generation["correctionSuggestions"] = _suggestions(previous, result, rules, scopes, merged)
    result.generation["carriedReviews"] = carry
    result.generation["incremental"] = {
        "parentExtractionId": (reviews or {}).get("extractionId"), "parentRunId": (previous.get("_generation") or {}).get("runId"),
        "previousRulesRetained": len(rules.kept), "newCandidates": len(merged.rules),
        "alreadyStated": [*rules.equal, *({**e, "kind": "scope"} for e in scopes.equal)],
        "draftsReplaced": [*rules.replaced, *({**r, "kind": "scope"} for r in scopes.replaced)],
        "draftsNotFoundAgain": lost,
        "otherReadings": [*rules.other_readings, *({**r, "kind": "scope"} for r in scopes.other_readings)],
        "renamedIds": [{"kind": "rule", "from": a, "to": b} for a, b in rules.renamed.items()]
                      + [{"kind": "scope", "from": a, "to": b} for a, b in scopes.renamed.items()],
        "vocabularyConflicts": merged.conflicts,
        "protectedRules": sum(_settled(e) == "kept" for e in decisions.values()),
        "policy": "decided and edited records are kept with their decisions; drafts nobody decided on are replaced by their new "
                  "version; other new candidates are added and require review; carried decisions stay in force only while their "
                  "dependency hash is unchanged"}
    if result.report is not None:
        result.report["incremental"] = result.generation["incremental"]
        result.report["carriedReviews"] = carry
        result.report["combinedValidation"] = report.to_json()
    return result


NOT_FOUND = "A later extraction read this passage again and did not find this statement: check that the text really makes it."
