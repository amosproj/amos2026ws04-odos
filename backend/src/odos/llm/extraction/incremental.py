"""Extracting a document again: the new candidates are merged with the job's previous Rule JSON 3.0 rule set.

What a person decided on stays exactly as it was: accepted, rejected and edited rules and scopes keep their record, their
ID, their declarations and their decision. Two records are one statement only where `readings.compare` says so: a sentence or
a fact in common proves nothing. Where that cannot be told, both stay, and an open point asks a person.

| the new candidate, compared with the previous rules of the passages it states | |
|---|---|
| says what a previous rule says, or nothing beyond it, or what several of them say together | not added: the previous rules stay |
| says everything a draft nobody decided on says, and more | takes the draft's place under its ID, which keeps what the draft said as another reading |
| another version of a rule that stays, which demands nothing beyond it (in other words, under other conditions), or of a definition | kept with that rule as another reading |
| another version of a rule that stays, which demands something more, or the same in a further case | added, with an open point that names the rule |
| what an earlier run kept as another reading of a rule | not added again; added, with an open point, when this run states the rule as well: they are two statements |
| a statement of its own, also from the same sentence | added; with an open point that names the earlier rule of this passage, if there is one that the run did not state again |
| what a person rejected as wrongly extracted, said once more | not added; anything else is, whatever the rejected rule says |

A draft gives way only when all its passages were read again, and never when a decision depends on it. Another reading is
kept outside the rule set, with the declarations it needs (`_generation.otherReadings`): the review offers it with its rule,
and an edit can take it over. A previous draft the new run did not find again stays (a requirement is never lost to the
variation between two runs) and says so in its notes when the run did read its passage. The complete previous rule set is
stored with the run (`previous-rules.json`), and `_generation.incremental` lists every rule that was replaced, repeated or
put aside. A reference that the run could only write as a provision is resolved against the previous rules as well
(`resolvedReferences`). Nothing depends on the order of the rules."""

from __future__ import annotations

import copy
import functools
import itertools
from collections import defaultdict
from collections.abc import Callable
from dataclasses import dataclass, replace

from odos.llm.extraction import vocabulary as vocab
from odos.llm.extraction.answer_names import Renaming
from odos.llm.extraction.readings import CONDITION, DEMAND, SUBJECT, Names, Reading, Relation, compare, passages, stated_by
from odos.llm.extraction.recovery import open_point
from odos.rule_json import classification, model
from odos.rule_json.completeness import not_selected
from odos.rule_json.fidelity import wording_of
from odos.rule_json.review import (
    Context, closure, decision_payload, dependency_sha256, effective_ruleset, other_readings, read_facts, scope_declarations, scope_key,
    sha256, suggestions, ways,
)
from odos.rule_json.validate import coverage, reader, validate

RESPECTS = {DEMAND: "requirement", CONDITION: "conditions", SUBJECT: "subject"}  # in the words of the review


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
    are) and how many drafts nobody decided on state a passage it reads (it may replace them by a version that says more)."""
    settled = {i: _settled(e) for i, e in (reviews or {}).get("rules", {}).items()}
    rules = [r for r in previous.get("rules", []) if isinstance(r, dict)] if isinstance(previous, dict) else []
    undecided = [r for r in rules if not settled.get(r.get("id"))]
    return {"decided": len(rules) - len(undecided), "drafts": sum(any(owns(e) for e in model.primary_elements(r)) for r in undecided)}


# ── comparing the records of one kind ─────────────────────────────────────────────────────────────────────────────────
@dataclass
class _Known:
    """A previous record. `versions`: the one in force first, which may be a person's edit of the other. `others`: the
    readings of it that earlier runs put aside. `draft`: nobody decided on it, and no decision depends on it. `read`: the new
    run read its passages."""
    record: dict
    versions: list[Reading]
    others: list[Reading]
    settled: str | None
    invalid: bool
    draft: bool
    read: bool

    @property
    def id(self) -> str:
        return self.versions[0].id

    @property
    def free(self) -> bool:
        """Whether a later version may take its place."""
        return self.draft and self.read

    def relation(self, new: Reading) -> Relation:
        """How a new record stands to this one: to the version it is closest to."""
        return min((compare(new, v) for v in self.versions), key=_distance)


def _distance(r: Relation) -> tuple:
    return not r.equal, not r.said, not r.same, DEMAND in r.more.logic, bool(r.more.logic), r.form, r.apart


def _content(record: dict) -> str:
    return vocab.canonical({k: v for k, v in record.items() if k not in ("id", "review")})


class _Merge:
    """The previous records of one kind (rules or scopes) and the candidates of a new run, sorted into what stays and what
    comes. `invalid`: the candidates that are invalid in their own run.

    `equal`: a candidate -> the previous record that says it. `replaced`: a previous draft -> the candidate that takes its
    place. `aside`: a candidate -> the record it is another reading of, and how it stands to it. `beside`: an added
    candidate -> the record it stays beside, and why a person has to look at both."""

    def __init__(self, previous: list[_Known], candidates: list[Reading], invalid: set[str], run: str):
        self.previous, self.new, self.invalid, self.run = previous, {c.id: c for c in candidates}, invalid, run
        self.equal: dict[str, str] = {}
        self.replaced: dict[str, str] = {}
        self.aside: dict[str, tuple[str, Relation]] = {}
        self.beside: dict[str, tuple[str, str]] = {}
        self.earlier: dict[str, set[str]] = {}  # a replaced draft -> in what its new version differs
        self.contained: set[str] = set()  # candidates in `equal` or `aside` that do not say all their record says
        self.repeated: dict[str, Reading] = {}  # a previous record -> the candidate that repeats it
        self.found: set[str] = set()  # those the run read again, in whatever version
        self.released: list[dict] = []  # readings an earlier run put aside, which this one states next to their record
        # sorted by what they say, and compared with every record of the passage: no order and no number decides anything
        order, near = sorted(candidates, key=lambda c: (_content(c.record), c.id)), _index(previous)

        def related(c: Reading, one_kind: bool) -> list[tuple[_Known, Relation]]:
            return sorted(((p, p.relation(c)) for p in near(c, one_kind)), key=lambda pr: (*_distance(pr[1]), not _one_subject(c, pr[0]), pr[0].id != c.id,
                                                                                         _content(pr[0].record)))
        self.relations = {c.id: related(c, True) for c in order}
        self.of_other_kinds = functools.partial(related, one_kind=False)
        self._others(self._versions(self._put_aside_before(self._contained(self._repeated(order)))))
        self._referred_to(order)
        self._number(candidates)

    def _same(self, c: Reading) -> list[tuple[_Known, Relation]]:
        """The records that `c` is a version of. What a person rejected as wrong is no version of anything."""
        return [(p, r) for p, r in self.relations[c.id] if r.same and p.settled != "wrong"]

    def _repeated(self, order: list[Reading]) -> list[Reading]:
        """Leaves out the candidates that say what a previous record says. A record is repeated by one statement of the run,
        first by the one with the same names: see `_told_apart`."""
        pairs = [(p.settled == "wrong", all(c.form.statements != v.form.statements for v in p.versions), n, m, c, p) for n, c in enumerate(order)
                 for m, (p, r) in enumerate(self.relations[c.id]) if r.equal and not (p.free and p.invalid and c.id not in self.invalid)]
        for *_, c, p in sorted(pairs, key=lambda pair: pair[:4]):
            if c.id not in self.equal and not self._told_apart(c, p):
                self.equal[c.id] = p.id
                self.repeated.setdefault(p.id, c)
                self.found.add(p.id)
        return [c for c in order if c.id not in self.equal]

    def _told_apart(self, c: Reading, p: _Known) -> bool:
        """Whether the run states `c` next to what `p` says: what has names of its own there is another statement, although it
        sounds like this one."""
        return p.id in self.repeated and not c.form.statements <= self.repeated[p.id].form.everything

    def _contained(self, order: list[Reading]) -> list[Reading]:
        """Leaves out those that add nothing to a previous record, or to several of them together (one run states two criteria
        in one rule, the other in two). A scope with fewer parts takes less out: it is another reading."""
        left, referred = [], set().union(set(), *(_needs(c.record) for c in order))
        for c in order:
            near = [(p, r) for p, r in self.relations[c.id] if p.settled != "wrong" and r.alike and (not p.invalid or c.id in self.invalid)]
            whole = [p for p, r in near if r.said and not self._told_apart(c, p)][:1]
            if not whole and len(near) > 1 and c.id not in referred:
                parts = stated_by(c, [v for p, _ in near for v in p.versions]) or []
                whole = [p for p, _ in near if any(v in parts for v in p.versions)]
            if whole and c.kind != "scope":
                self.equal[c.id] = whole[0].id
                self.contained.add(c.id)
                self.found |= {p.id for p in whole}
            else:
                left.append(c)
        return left

    def _put_aside_before(self, order: list[Reading]) -> list[Reading]:
        """Leaves out what an earlier run read instead of a previous record and this one reads instead of it again. Where this
        run states both, they are two statements: then the reading becomes a record of its own."""
        left = []
        for c in order:
            p, other = next(((p, o) for p, _ in self.relations[c.id] if p.settled != "wrong" for o in p.others if compare(c, o).equal), (None, None))
            if p is None or other is None:
                left.append(c)
            elif p.id in self.repeated:
                self.beside[c.id] = p.id, "next"
                self.released.append(other.record)
            else:
                self.equal[c.id] = p.id
                self.contained.add(c.id)
                self.found.add(p.id)
        return left

    def _versions(self, order: list[Reading]) -> list[Reading]:
        """Gives a draft up for the candidate that says all it says and more; one that is invalid, or has a value the passage does
        not state, for a version that leaves out nothing of the passage. A draft has one new version at most, and a candidate
        is the version of one draft. What other rules refer to stays about the same object."""
        referred = set().union(set(), *(_needs(p.record) for p in self.previous))

        def better(c: Reading, p: _Known, r: Relation) -> bool:
            wrong_value = bool(r.less.unstated) and r.more.every == {DEMAND} and not (r.less.untold or r.form)
            return ((r.holds or (p.invalid or wrong_value) and not r.less.logic)
                    and (p.id not in referred or c.record.get("subject") == p.record.get("subject")))

        found = sorted((r.apart, _content(c.record), _content(p.record), c.id, p.id, r) for c in order if c.id not in self.invalid
                       for p, r in self._same(c) if p.free and p.id not in self.repeated and better(c, p, r))
        for *_, new, old, r in found:
            if old not in self.replaced and new not in self.replaced.values():
                self.replaced[old] = new
                if differs := r.more.every | r.less.every:
                    self.earlier[old] = differs
        self.found |= self.replaced.keys()
        return [c for c in order if c.id not in self.replaced.values()]

    def _others(self, order: list[Reading]) -> None:
        """The rest: another reading of a record that stays, or a statement of its own."""
        for c in order:
            p, r = next(((p, r) for p, r in self._same(c) if p.id not in self.replaced and p.id not in self.repeated), (None, None))
            if p is not None and r is not None:
                self.found.add(p.id)
                if p.invalid and c.id not in self.invalid:
                    self.beside[c.id] = p.id, "other"
                elif r.demands_more and not _one_definition(c, p):
                    self.beside[c.id] = p.id, "more"
                else:
                    self.aside[c.id] = p.id, r
        again = self.repeated.keys() | self.equal.values() | self.replaced.keys()  # what the run states next to `c`
        for c in order:
            if c.id not in self.aside and c.id not in self.beside:
                near = [(p, r) for p, r in self.relations[c.id] if p.id not in again and (p.settled != "wrong" or r.same)] \
                    or [(p, r) for p, r in self.of_other_kinds(c) if p.id not in again and p.settled != "wrong" and r.alike]
                for p, r in near[:1]:
                    self.beside[c.id] = p.id, "rejected" if p.settled == "wrong" else "apart" if r.told_apart else "other"

    def _referred_to(self, order: list[Reading]) -> None:
        """A rule that an added one refers to has to be about the same object where the reference leads: else it is added too."""
        by_id = {p.id: p for p in self.previous}
        while True:
            left_out = {**self.equal, **{c: p for c, (p, _) in self.aside.items()}}
            needed = set().union(set(), *(_needs(c.record) for c in order if c.id not in left_out))
            moved = [i for i in needed & left_out.keys() if not _one_subject(self.new[i], by_id[left_out[i]])]
            if not moved:
                return
            for i in moved:
                self.beside[i] = left_out[i], "subject"
                self.equal.pop(i, None)
                self.aside.pop(i, None)
                self.contained.discard(i)

    def _number(self, candidates: list[Reading]) -> None:
        """What stays and what comes, and where the merged set says what each candidate says (`ids`). A new record keeps its
        ID unless a previous one has it."""
        self.kept = [p.record for p in self.previous if p.id not in self.replaced]
        self.drafts = [p.record for p in self.previous if p.draft and p.id not in self.replaced]
        drafts = [p for p in self.previous if p.settled is None and p.id not in self.replaced]
        self.found_again, self.not_found = ([p.record for p in drafts if (p.id in self.found) == again] for again in (True, False))
        taken, place = {p.id for p in self.previous}, {new: old for old, new in self.replaced.items()}
        self.renamed: dict[str, str] = {}
        self.added: list[dict] = []
        for c in candidates:
            if c.id in self.equal or c.id in self.aside:
                continue
            numbers = (f"{c.id}-revision-{self.run}{f'-{n}' if n > 1 else ''}" for n in itertools.count(1))
            new = place.get(c.id) or next(i for i in itertools.chain([c.id], numbers) if i not in taken)
            taken.add(new)
            if new != c.id:
                self.renamed[c.id] = new
            self.added.append({**copy.deepcopy(c.record), "id": new})
        self.contained |= self.aside.keys()
        self.ids: dict[str, str] = {**self.equal, **{c: p for c, (p, _) in self.aside.items()}, **self.renamed}

    def left_out(self) -> dict[str, Reading]:
        """The candidates that are not added, each with the record that stands for it."""
        by_id = {p.id: p.versions[0] for p in self.previous}
        return {c: by_id[p] for c, p in {**self.equal, **{c: p for c, (p, _) in self.aside.items()}}.items()}

    def follow(self, left_out: dict[tuple[str, str], Reading]) -> None:
        """Takes back the readings that differ from their record only in what they refer to, where the merged set has one record
        for both: that this one has another reading is said there."""
        by_id = {p.id: p for p in self.previous}
        for new, (old, _) in list(self.aside.items()):
            c = self.new[new]
            named = {("rule", i) for i in _needs(c.record)} | {("scope", i) for i in model.as_list(c.record.get("scopes")) if isinstance(i, str)}
            if named & left_out.keys() and by_id[old].relation(Reading(c.record, c.names.leading_to(left_out))).equal:
                del self.aside[new]
                self.equal[new] = old
                self.contained.discard(new)

    def id_of(self, name: str) -> str:
        """The ID in the merged set for what the run calls `name`. A name the run gives to none of its records must not come
        to mean a previous one."""
        unknown = name not in self.new and any(p.id == name for p in self.previous)
        return f"{name}-revision-{self.run}" if unknown else self.ids.get(name, name)

    def open_points(self) -> list[tuple[dict, str]]:
        """The added records that stay beside another version, with what a person has to decide."""
        added = {r["id"]: r for r in self.added}
        return [(added[self.renamed.get(new, new)], BESIDE[why].format(old)) for new, (old, why) in self.beside.items()]


BESIDE = {"more": "{} states this passage too and demands less than this rule, which a later extraction read there. Check whether both are "
                  "needed, or whether one of them says it all.",
          "other": "{} states this passage in another way, and the extraction that read this rule did not find it again. It could not be told "
                   "whether they are one requirement or two: check both, and reject the one the text does not make.",
          "apart": "{} states something else of this passage, and the extraction that read this rule did not find that again. Check whether "
                   "the text demands both, or whether they are two versions of one requirement.",
          "rejected": "{} states this passage in another way and was rejected as a wrong extraction. Check whether this version is right.",
          "subject": "{} states this too, but about another object, and another rule of the same extraction refers to this one. Check which "
                     "object the text means.",
          "next": "An earlier extraction read this rule in the passage of {} instead of that one, and this extraction read both. Check whether "
                  "both are needed."}


def _needs(record: dict) -> set[str]:
    """The rules a record cannot do without: those its logic refers to, and the one a derogation changes."""
    target = model.as_dict(record.get("target")).get("rule")
    return model.rules_referenced(model.stated(record)) | ({target} if isinstance(target, str) else set())


def _one_subject(new: Reading, previous: _Known) -> bool:
    a, b = new.record.get("subject"), previous.versions[0].record.get("subject")
    return not (a and b) or any(model.related(r.entities, a, b) for r in (new, previous.versions[0]))


def _one_definition(new: Reading, previous: _Known) -> bool:
    """A term has one definition: another version of it, read from the same passages, never stands beside the first one."""
    return new.kind == "definition" and any({e for e, _ in passages(new.record)} <= {e for e, _ in passages(v.record)} for v in previous.versions)


def _index(previous: list[_Known]) -> Callable[[Reading, bool], list[_Known]]:
    """The function that gives the previous records of the passages of a new one: those of its kind, or those of other kinds."""
    of: dict[str | None, dict[int, _Known]] = defaultdict(dict)
    for n, p in enumerate(previous):
        for element in {e for v in p.versions for e, _ in passages(v.record)} or {None}:
            of[element][n] = p

    def near(c: Reading, one_kind: bool) -> list[_Known]:
        cited = passages(c.record)
        found = {n: p for element in {e for e, _ in cited} or {None} for n, p in of.get(element, {}).items()}
        return [p for _, p in sorted(found.items()) if (p.versions[0].kind == c.kind) == one_kind and (not cited or any(c.near(v) for v in p.versions))]
    return near


# ── the two rule sets ─────────────────────────────────────────────────────────────────────────────────────────────────
def _invalid(ruleset: dict) -> set[str]:
    """The invalid rules of a rule set: as its run listed them, else as the validator finds them."""
    listed = model.as_dict(ruleset.get("_generation")).get("rulesWithIssues")
    if isinstance(listed, list):
        return {str(x.get("id")) for x in listed if isinstance(x, dict)}
    return {str(f["rule"]) for f in validate(ruleset).findings if f["category"] == "invalid_logic" and f["rule"]}


def _declared(records: list[dict], ruleset: dict) -> dict[str, dict]:
    """The declarations the records need: of the facts they read, of the relations that lead to these, of their objects."""
    entities, facts = ruleset.get("entities") or {}, ruleset.get("facts") or {}
    read = reader(entities, facts, [r for r in [*records, *(ruleset.get("rules") or [])] if isinstance(r, dict) and "type" in r])
    names: set[str] = set()
    objects: set = set()
    for record in records:
        used = read(record)[0] | {n for n in read_facts(model.stated(record), ruleset) if n in facts}
        names |= used | ways(record.get("subject"), used, entities, facts)
        objects |= {record.get(k) for k in ("subject", "actor", "defines")} | {n.split(".", 1)[0] for n in used}
        names |= {record["defines"]} & facts.keys() if isinstance(record.get("defines"), str) else set()
    objects |= {n.split(".", 1)[0] for n in names} | {model.as_dict(facts[n]).get("items") for n in names}
    objects = {e for o in objects if isinstance(o, str) for e in model.lineage(entities, o)}
    return {"entities": {n: d for n, d in entities.items() if n in objects}, "facts": {n: d for n, d in facts.items() if n in names}}


def _follow_ids(records: list[dict], rules: _Merge, scopes: _Merge) -> None:
    """The rules and scopes new records refer to, by their IDs in the merged set."""
    named = {n["rule"] for r in records for n, _ in model.walk(r) if isinstance(n.get("rule"), str)}
    vocab._rename_rule_ids(records, {name: rules.id_of(name) for name in named})
    for record in records:
        if isinstance(record.get("scopes"), list):
            record["scopes"] = [scopes.id_of(s) for s in record["scopes"]]


def _same_names(rules: _Merge, previous: dict, after: dict) -> Renaming | None:
    """What a definition that is not added defines, under the name of the previous definition that says the same: the rules
    that are added read that one. A name that both rule sets declare means what it means there."""
    before = model.rules_by_id(previous)
    names: dict[str, dict[str, str]] = {"entities": {}, "facts": {}}
    for new, old in rules.equal.items():
        name, known = rules.new[new].record.get("defines"), model.as_dict(before.get(old)).get("defines")
        if new not in rules.contained and isinstance(name, str) and isinstance(known, str):
            kind = "facts" if "." in name else "entities"
            if name in after[kind] and known in (previous.get(kind) or {}) and name not in previous[kind] and known not in after[kind]:
                names[kind][name] = known
    return Renaming(names["entities"], names["facts"], after["entities"], after["facts"]) if any(names.values()) else None


def _was_read(record: dict, read: dict) -> bool:
    """Whether the run read all passages the record states. `read` (`_generation.coverage`): `scope` (None: the whole
    document) without the text of parts that failed (`notRead`)."""
    scope, unread = read.get("scope"), read.get("notRead") or []
    cited = {e for e, _ in passages(record)}
    return bool(cited) and all((scope is None or any(model.within(e, r) for r in scope)) and not any(model.within(u, e) for u in unread) for e in cited)


def _note_not_found(rules: _Merge, read: dict) -> list[str]:
    """Says on each draft this run did not find again that it read the passage, and takes the note back from those it
    found; returns the IDs of the former."""
    lost = []
    for record in rules.found_again:
        review = record.get("review") or {}
        if NOT_FOUND in (review.get("notes") or []):
            review["notes"] = [n for n in review["notes"] if n != NOT_FOUND]
            if not review["notes"]:
                del review["notes"]
    for record in rules.not_found:
        if _was_read(record, read):
            notes = record.setdefault("review", {}).setdefault("notes", [])
            if NOT_FOUND not in notes:
                notes.append(NOT_FOUND)
            lost.append(str(record.get("id")))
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
        if (target := str(new.get("target"))) not in records.contained:
            target = records.ids.get(target, target)
            out[new.get("kind"), target] = followed = merged.follow(new, target, "revision")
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
        context, read = Context(version), reader(version.get("entities") or {}, version.get("facts") or {}, version["rules"])
        closures = [closure(version, r["id"], context=context) for r in version["rules"] if isinstance(r.get("id"), str)]
        used = {id(r): read(r)[0] for r in [*version["rules"], *version["scopes"]]}  # also what a rule reads of a supertype
        needed_facts |= set().union(set(), *(c.facts for c in closures), *(read_facts(s, version) for s in version["scopes"]), *used.values())
        needed |= set().union(set(), *(c.entities for c in closures))
        fixed |= set().union(set(), *(c.facts | c.entities for c in closures if c.rule in decided), *(used[id(r)] for r in version["rules"] if r.get("id") in decided),
                             *(names | used[id(s)] for s in version["scopes"] if scope_key(str(s.get("id"))) in decided for names in scope_declarations(version, s)))
        named |= {r.get(k) for r in [*version["rules"], *version["scopes"]] for k in ("subject", "actor", "defines")}
    known = effective_ruleset(previous, edits)  # with what an edit took over from a suggestion
    gone = [r for r in [*previous.get("rules", []), *(previous.get("scopes") or [])]
            if isinstance(r, dict) and r.get("id") in {*rules.replaced, *scopes.replaced}]
    dropped = set().union(set(), *(read_facts(model.stated(r), previous) for r in gone)) - needed_facts
    declared = {n: d for n, d in (known.get("facts") or {}).items() if n not in dropped}
    entities = known.get("entities") or {}
    named |= {n.split(".", 1)[0] for n in declared} | {d.get("items") for d in declared.values() if isinstance(d, dict)}
    needed |= set().union(set(), *(model.lineage(entities, n) for n in named if isinstance(n, str)))
    orphans = {r.get(k) for r in gone for k in ("subject", "actor", "defines")} | {n.split(".", 1)[0] for n in dropped}
    entities = {n: d for n, d in entities.items() if n in needed or n not in orphans}
    return replace(vocab.Vocabulary.from_rulesets(("previous", {"entities": entities, "facts": declared})), fixed=fixed)


# ── other readings of a record that stays ─────────────────────────────────────────────────────────────────────────────
def _readings_kept(previous: dict, before: dict, after: dict, rules: _Merge, scopes: _Merge, run: str) -> list[dict]:
    """The other readings of the records in the merged set: those of earlier runs, those this run gave, and what the drafts
    said whose place a new version took; each with the declarations it needs."""
    out = [x for x in other_readings(previous) if not any(x["record"] is r for r in rules.released + scopes.released)]
    known = {(x.get("kind"), x.get("target"), _content(model.stated(x["record"]))) for x in out}

    def keep(kind: str, target: str, record: dict, respects: set[str], ruleset: dict, origin) -> None:
        entry = kind, target, _content(model.stated(record))
        if entry not in known:
            known.add(entry)
            out.append({"kind": kind, "target": target, "changes": [RESPECTS[r] for r in RESPECTS if r in respects] or ["requirement"],
                        "runId": origin, "record": copy.deepcopy(record), "declarations": copy.deepcopy(_declared([record], ruleset))})

    for kind, merge in (("rule", rules), ("scope", scopes)):
        drafts = {str(r.get("id")): r for r in before["rules" if kind == "rule" else "scopes"]}
        for old, respects in merge.earlier.items():
            keep(kind, old, drafts[old], respects, before, model.as_dict(previous.get("_generation")).get("runId"))
        for new, (old, r) in merge.aside.items():
            record = copy.deepcopy(merge.new[new].record)
            _follow_ids([record], rules, scopes)
            keep(kind, old, record, r.more.every | r.less.every, after, run)
    return out


def _in_these_names(readings: list[dict], header: dict, suggested: list[dict]) -> list[dict]:
    """The readings in the names of the merged set, so that an edit can take one over: a fact that it declares in another
    way than the reading needs gets a name of its own there."""
    offered = [model.as_dict(s.get("declarations")) for s in suggested]
    names = {key: {**{n: d for o in offered for n, d in (o.get(key) or {}).items()}, **header[key]} for key in ("entities", "facts")}
    parts = []
    for n, x in enumerate(readings):
        records, own = [{**x["record"], "id": f"reading-{n}"}], model.as_dict(x.get("declarations"))
        parts.append(vocab.Part(f"{n:05}", n, own.get("entities") or {}, own.get("facts") or {}, *([], records) if x.get("kind") != "scope" else (records, [])))
    if not parts:
        return []
    merged = vocab.merge(parts, vocab.Vocabulary(names["entities"], names["facts"], fixed={*names["entities"], *names["facts"]}), again=True)
    found = {r["id"]: r for r in [*merged.rules, *merged.scopes]}
    declared = {key: {**names[key], **getattr(merged, key)} for key in ("entities", "facts")}
    out = []
    for n, x in enumerate(readings):
        record = {**found[f"reading-{n}"], "id": x["target"]}
        out.append({**x, "record": record, "declarations": _declared([record], declared)})
    return out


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


def _still_in_force(carry: dict[str, dict], before: dict, after: dict, legal: dict | None) -> None:
    """Binds the decisions to the merged rule set (`after`) where nothing changed that the rule's meaning depends on, although
    its hash covers more (`review.decision_payload`). The others lapse: a person looks at them again."""
    parent_of = model.parent_map(legal) if legal else model.default_parent
    then, now = Context(before, parent_of), Context(after, parent_of)
    for key, entry in carry.items():
        bound = entry.get("dependencySha256")
        if not bound or key not in now.by_id or (new := dependency_sha256(after, key, context=now)) == bound:
            continue
        if dependency_sha256(before, key, context=then) == bound and decision_payload(before, key, context=then) == decision_payload(after, key, context=now):
            entry["dependencySha256"] = new


def _compared(result, previous: dict, before: dict, after: dict, decisions: dict, edits: dict[str, dict], legal: dict | None, run: str) -> tuple[_Merge, _Merge]:
    """The rules and the scopes of both runs, compared."""
    wording = wording_of(legal) if legal else None
    in_force = effective_ruleset({**previous, **before}, edits)
    names, new_names, read = Names(in_force, wording), Names(after, wording), result.generation.get("coverage") or {}
    settled = {key: _settled(e) for key, e in decisions.items()}
    # a decision depends on these, and a node of these is referred to: they stay as they are
    bound = {n["rule"] for r in [*before["rules"], *in_force["rules"]] for n, _ in model.walk(r) if isinstance(n.get("node"), str) and isinstance(n.get("rule"), str)}
    for version in (before, in_force):
        context = Context({**previous, **version})
        bound |= set().union(set(), *(closure(context.ruleset, i, context=context).rules for i in context.by_id if settled.get(i)))
    invalid, others = _invalid({**previous, "rules": before["rules"]}), defaultdict(list)
    for x in other_readings(previous):
        declared = model.as_dict(x.get("declarations"))
        own = Names({**in_force, **{key: {**(in_force.get(key) or {}), **(declared.get(key) or {})} for key in ("entities", "facts")}}, wording)
        others[x.get("kind"), x.get("target")].append(Reading(x["record"], own))

    def known(records: list[dict], kind: str, key: Callable[[str], str]) -> list[_Known]:
        out = []
        for record in records:
            name = str(record.get("id"))
            edited = edits.get(key(name))
            out.append(_Known(record, [Reading(r, names) for r in ([edited] if edited else []) + [record]], others[kind, name], settled.get(key(name)),
                              kind == "rule" and name in invalid, not settled.get(key(name)) and name not in bound, _was_read(record, read)))
        return out

    wrong = _invalid({**after, "_generation": result.generation})
    rules = _Merge(known(before["rules"], "rule", str), [Reading(r, new_names) for r in after["rules"]], wrong, run)
    scopes = _Merge(known(before["scopes"], "scope", scope_key), [Reading(s, new_names) for s in after["scopes"]], set(), run)
    left_out = {(kind, i): r for kind, merge in (("rule", rules), ("scope", scopes)) for i, r in merge.left_out().items()}
    for merge in (rules, scopes):
        merge.follow(left_out)
    return rules, scopes


def merge_previous(result, previous: dict, reviews: dict, legal: dict | None = None):
    """`result` (an `ExtractionResult`) merged with the previous rule set (see the module docstring); returns it."""
    run = str(result.generation.get("runId", ""))[:8]
    previous = {**previous, **{key: {n: d for n, d in (previous.get(key) or {}).items() if isinstance(d, dict)} for key in ("entities", "facts")}}
    before = {"rules": [copy.deepcopy(r) for r in previous.get("rules", []) if isinstance(r, dict)],
              "scopes": [copy.deepcopy(s) for s in previous.get("scopes") or [] if isinstance(s, dict)]}
    after = {**result.header, "entities": result.header.get("entities") or {}, "facts": result.header.get("facts") or {},
             "rules": [r for r in result.rules if isinstance(r, dict)], "scopes": [s for s in result.header.get("scopes") or [] if isinstance(s, dict)]}
    decisions = {**(reviews or {}).get("rules", {}), **(reviews or {}).get("scopes", {})}
    edits = {key: e["effectiveRule"] for key, e in decisions.items() if isinstance(e.get("effectiveRule"), dict)}

    rules, scopes = _compared(result, previous, before, after, decisions, edits, legal, run)
    for record, question in rules.open_points():
        open_point(record, question, about="other")
    lost = _note_not_found(rules, result.generation.get("coverage") or {})

    carry = {key: entry for key, record in [*((str(r.get("id")), r) for r in rules.kept), *((scope_key(s["id"]), s) for s in scopes.kept)]
             if (entry := _carried(decisions.get(key), record, (reviews or {}).get("extractionId")))}
    known = _still_needed({**previous, **before}, rules, scopes, edits, set(carry))
    readings = _readings_kept(previous, {**previous, **before}, after, rules, scopes, str(result.generation.get("runId", "")))
    needed = _declared([*rules.added, *scopes.added], after)
    revision = vocab.Part("revision", 1, needed["entities"], needed["facts"], scopes.added, rules.added)
    if names := _same_names(rules, {**previous, **before}, after):
        revision = replace(revision, rules=[names.rewrite(r, top=True) for r in revision.rules],
                           scopes=[names.rewrite(s, top=True) for s in revision.scopes], renamed=[names])
    _follow_ids(revision.rules, rules, scopes)
    in_force = [e for key, e in edits.items() if key in carry]
    merged = vocab.merge([vocab.Part("previous", 0, known.entities, known.facts, [], []), revision], known, [*rules.kept, *scopes.kept, *in_force], again=True)

    # a rule that one run names by its provision, because only the other one read it
    declared = merged.entities, merged.facts
    resolved = [*vocab.resolve_element_references(merged.rules, *declared, rules.kept),
                *vocab.resolve_element_references(rules.drafts, *declared, [*rules.kept, *merged.rules])]

    result.rules = rules.kept + merged.rules
    result.header = {**result.header, "entities": merged.entities, "facts": merged.facts}
    result.header.pop("scopes", None)
    if scopes.kept or merged.scopes:
        result.header["scopes"] = scopes.kept + merged.scopes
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
    result.generation["correctionSuggestions"] = suggested = _suggestions(previous, result, rules, scopes, merged)
    result.generation["otherReadings"] = readings = _in_these_names(readings, result.header, suggested)
    _still_in_force(carry, effective_ruleset({**previous, **before}, edits),
                    effective_ruleset({**ruleset, "_generation": result.generation}, {key: e for key, e in edits.items() if key in carry}), legal)
    result.generation["carriedReviews"] = carry
    result.generation["incremental"] = {
        "parentExtractionId": (reviews or {}).get("extractionId"), "parentRunId": (previous.get("_generation") or {}).get("runId"),
        "previousRulesRetained": len(rules.kept), "newCandidates": len(merged.rules),
        "alreadyStated": [{"id": old, "candidate": new, **kind} for merge, kind in ((rules, {}), (scopes, {"kind": "scope"})) for new, old in merge.equal.items()],
        "draftsReplaced": [{"id": old, "by": new, **kind} for merge, kind in ((rules, {}), (scopes, {"kind": "scope"})) for old, new in merge.replaced.items()],
        "draftsNotFoundAgain": lost,
        "otherReadings": [{"id": x["target"], "record": x["record"], **({"kind": "scope"} if x["kind"] == "scope" else {})}
                          for x in readings if x.get("runId") == result.generation.get("runId")],
        "besideOthers": [{"id": rules.renamed.get(new, new), "other": old} for new, (old, _) in rules.beside.items()],
        "renamedIds": [{"kind": kind, "from": a, "to": b} for kind, merge in (("rule", rules), ("scope", scopes)) for a, b in merge.renamed.items()],
        "vocabularyConflicts": merged.conflicts, "resolvedReferences": resolved,
        "protectedRules": sum(_settled(e) == "kept" for e in (reviews or {}).get("rules", {}).values()),
        "policy": "decided and edited records are kept with their decisions; a draft nobody decided on is replaced only by a version "
                  "that says all it says and more; other versions are kept as other readings of the record that stays, or are added "
                  "with an open point; carried decisions stay in force while nothing changes that the rule's meaning depends on"}
    if result.report is not None:
        result.report["incremental"] = result.generation["incremental"]
        result.report["carriedReviews"] = carry
        result.report["combinedValidation"] = report.to_json()
    return result


NOT_FOUND = "A later extraction read this passage again and did not find this statement: check that the text really makes it."
