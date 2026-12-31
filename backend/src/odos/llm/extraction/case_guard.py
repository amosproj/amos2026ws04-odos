"""What a correction may change that was asked only for a case: a condition or an exception that the wording states and the
logic of the rule does not.

What the rule requires in every other case, its other conditions and its other exceptions are not in question. A reply that
answers the question and turns "geprüft und trocken" into "geprüft oder trocken" on the way makes the finding disappear and
the rule wrong, so `changed_elsewhere` allows only what adds the case: a further condition or exception, another way to meet a
duty beside it, what a prohibition leaves out, and an operand of the requirement that the quoted clause states and that moves
into the condition.

That the added case is the one the wording means cannot be proven. `unclear` names what speaks against it: it names nothing
the quoted clause names ("neu" for "vor dem Verleih"), or it says the opposite ("not a rental rope" for "ausgenommen
Leihseile"). Then a person decides."""

from __future__ import annotations

import functools
import re

from odos.llm.extraction.readings import Passage, words
from odos.rule_json import model
from odos.rule_json.fidelity import (
    ABSENT, NEG, _plain, _roots, _shares, condition_words, conjuncts, exception_entries, in_language, negates, norm,
)
from odos.rule_json.semantics import NEGATIVE_NAME
from odos.rule_json.statement import logic

# the reading quotes a clause that nothing of the logic names: the clause itself says what is missing
QUOTED = frozenset({"condition_only_quoted", "condition_not_in_logic", "missing_condition",
                    "exception_only_quoted", "exception_not_in_logic", "incomplete_exception"})
# problems that ask for a case only
ASKS_FOR_A_CASE = QUOTED | {"necessity_not_in_logic", "exception_left_out", "exception_condition_missing", "waiver_not_excepted",
                            "special_case_not_excepted"}
FORBIDDING = ("must_not", "should_not")
# words by which a clause may say something of before or of others: whether it negates is not read
OPEN_SENSE = re.compile(r"\b(?:ander\w*|sonst\w*|other\w*|vor|bevor|bis|noch|before|until|yet|prior|und|oder|sowie|and|or)\b")

# the words by which a clause releases from a duty: their "not" is said of the duty, not of the case ("für kleine Hallen nicht erforderlich")
RELEASING = re.compile(r"\bnicht\s+(?:erforderlich|notwendig|nötig)\b|\b(?:gilt|gelten)\s+nicht\b|\bnot\s+(?:be\s+)?(?:required|necessary|needed)\b|"
                       r"\bneed\s+not\b|\b(?:do|does|shall)\s+not\s+apply\b")


def quoted_clauses(record: dict, key: str) -> set[str]:
    reading = model.as_dict(record.get("reading"))
    return {" ".join(q.split()) for q in reading.get(key) or [] if isinstance(q, str) and q.strip()}


def same(a, b) -> bool:
    """Whether two expressions say the same."""
    return logic(a) == logic(b)


def _words(name: str, facts: dict) -> set[str]:
    return condition_words({"fact": name}, facts, {})[0]


def _says(node: dict, facts: dict) -> set[str]:
    """The words of what a condition reads and of the listed value it compares with, without those of the object it belongs to."""
    out: set[str] = set()
    for n, _ in model.walk(node):
        for name in (n[k] for k in ("fact", "over") if isinstance(n.get(k), str) and "." in n[k]):
            prop = name.rsplit(".", 1)[1]
            out |= words(prop) | set().union(*(words(str(d.get("label") or "")) for f, d in facts.items() if f.endswith(f".{prop}") and isinstance(d, dict)))
        out |= set().union(*(words(n[k]) for k in ("judgement", "unresolved", "evidence", "action") if isinstance(n.get(k), str)))
        out |= set().union(*(words(a) for a in model.as_list(n.get("args")) if isinstance(a, str)))
    return out


@functools.lru_cache(maxsize=1024)
def _clause(text: str) -> Passage:
    return Passage(text, None)


def _names(clause: str, said: set[str]) -> bool:
    """Whether a clause has one of the words a condition says."""
    return any(_clause(clause).has(w) for w in said)


def _completed(old, new, clauses: set[str], facts: dict) -> bool:
    """Whether `new` is `old` with the quoted clause in what a fact names ("geprüft", "vor dem Verleih geprüft") or in a detail
    of a record or an act (its `within`, its `before`)."""
    if same(old, new):
        return True
    if not isinstance(old, dict) or not isinstance(new, dict):
        return False
    if isinstance(old.get("fact"), str) and isinstance(new.get("fact"), str):
        said, says = _words(old["fact"], facts), _words(new["fact"], facts)
        more = {w for w in says if not _shares({w}, said)}
        return bool(said and more) and all(_shares({w}, says) for w in said) and any(all(_shares({w}, _roots(_plain(norm(q)))) for w in more) for q in clauses)
    if any(k in old for k in ("evidence", "action")):
        return all(k in new and same(v, new[k]) for k, v in old.items() if k not in ("id", *model.WORDING))
    return old.get("op") == new.get("op") is not None and len(model.as_list(old.get("args"))) == len(model.as_list(new.get("args"))) \
        and all(same(v, new.get(k)) for k, v in old.items() if k not in ("args", "id", *model.WORDING)) \
        and all(_completed(a, b, clauses, facts) for a, b in zip(model.as_list(old.get("args")), model.as_list(new.get("args"))))


def _keeps_requirement(old, new, forbidden: bool, permission: bool, moved: list, clauses: set[str], facts: dict) -> bool:
    """Whether what the rule requires is still required in every other case (see the module docstring). `moved`: the added
    conditions, which may state an operand instead."""
    if same(old, new):
        return True
    if not isinstance(old, dict) or not isinstance(new, dict):
        return False
    args = model.as_list(new.get("args"))
    if not permission and not forbidden and (new.get("op") == "or" and any(same(old, a) for a in args) or "cases" in new and same(old, new.get("else"))):
        return True
    was, now = conjuncts(old), conjuncts(new)
    came = [n for n in now if not any(same(n, o) for o in was)]
    for operand in [o for o in was if not any(same(o, n) for n in now)]:
        if any(same(operand, c) for c in moved) and any(_names(q, _says(operand, facts)) for q in clauses):
            continue
        twin = next((n for n in came if _completed(operand, n, clauses, facts) or isinstance(n, dict) and n.get("op") not in (None, "and") and "over" in n
                     and all(same(operand.get(k), n.get(k)) for k in ("op", "over", "as")) and len(model.as_list(operand.get("args"))) == len(model.as_list(n.get("args"))) == 1
                     and _keeps_requirement(operand["args"][0], n["args"][0], forbidden != (n["op"] == "none"), permission, [], clauses, facts)), None)
        if twin is None:
            return False
        came.remove(twin)
    return bool(now) and (not came or forbidden)


def _keeps_condition(old, new, clauses: set[str], facts: dict) -> bool:
    """Whether a condition still stands: the same, or as one of several that each make the rule apply ("bei Regen oder Schnee")."""
    if _completed(old, new, clauses, facts):
        return True
    ways = model.as_list(new.get("args")) if isinstance(new, dict) and new.get("op") == "or" else []
    return any(same(old, w) for w in ways) and all(same(old, w) or any(_names(q, _says(w, facts)) for q in clauses) for w in ways)


def _keeps_exception(old: dict, new: dict, asked: set[str], clauses: set[str], facts: dict) -> bool:
    """Whether an exception still releases what it released: it may gain a condition or an exception of its own, and the case
    where that was missing."""
    open_case = old.get("when") in (None, True) and "exception_condition_missing" in asked or "unresolved" in model.as_dict(old.get("when"))
    if not open_case:
        if any(not same(old.get(k), new.get(k)) for k in ("effect", "require")):
            return False
        if not all(any(_keeps_condition(c, n, clauses, facts) for n in conjuncts(new.get("when"))) for c in conjuncts(old.get("when"))):
            return False
    nested = [n for n in new.get("exceptions") or [] if isinstance(n, dict)]
    return all(any(same(o.get("when"), n.get("when")) for n in nested) for o in old.get("exceptions") or [] if isinstance(o, dict))


def changed_elsewhere(before: dict, after: dict, asked: set[str], facts: dict) -> str | None:
    """What a correction changes besides adding the case it was asked for, or None."""
    clauses = {q for r in (before, after) for key in ("conditions", "exceptions") for q in quoted_clauses(r, key)}
    had, has = conjuncts(before.get("when")), conjuncts(after.get("when"))
    moved = [c for c in has if not any(same(c, h) for h in had)] if asked & QUOTED else []
    if not _keeps_requirement(before.get("require"), after.get("require"), before.get("modality") in FORBIDDING, before.get("modality") == "may",
                              moved, clauses, facts):
        return "changes what the rule requires, and the problem named asks only for a condition or an exception"
    if not all(any(_keeps_condition(c, n, clauses, facts) for n in has) for c in had):
        return "changes a condition of the original, and the problem named asks only for one that is missing"
    left = [e for e in after.get("exceptions") or [] if isinstance(e, dict)]
    for old in before.get("exceptions") or []:
        twin = next((n for n in left if _keeps_exception(old, n, asked, clauses, facts)), None) if isinstance(old, dict) else None
        if twin is None:
            return "changes an exception of the original, and the problem named asks only for a case that is missing"
        left.remove(twin)
    return None


def _flat(nodes: list) -> list[dict]:
    """The conditions of an expression one by one, whether all of them or one of them has to hold."""
    return [x for n in nodes if isinstance(n, dict) for x in (_flat(model.as_list(n.get("args"))) if n.get("op") in ("and", "or") else [n])]


def _added(before: dict, after: dict) -> list[tuple[list[dict], bool, str]]:
    """What a correction adds: the conditions of one place, whether they release from the rule (an exception, another way to meet
    a duty, what a prohibition leaves out) or make it apply, and the text the reply gives for it (of an exception)."""
    def new(node, old: list) -> list[dict]:
        return [n for n in _flat([node]) if not any(same(n, o) for o in _flat(old))]

    held = [e.get("when") for e, _ in exception_entries(before)]
    out = [([c], False, "") for c in new(after.get("when"), [before.get("when")])]
    out += [([*came, *_flat([e.get("require")])], True, norm(str(e.get("text") or ""))) for e, _ in exception_entries(after) if (came := new(e.get("when"), held))]
    return out + [([c], before.get("modality") not in FORBIDDING, "") for c in new(after.get("require"), [before.get("require")])]


def _reads_negated(node: dict, facts: dict, language: str) -> bool | None:
    """Whether a condition says that something is not so; None where it is not about one yes or no, or one listed value."""
    inner = node["args"][0] if node.get("op") == "not" and model.as_list(node.get("args")) else node
    args = model.as_list(inner.get("args")) if isinstance(inner, dict) else []
    name = inner.get("fact") if isinstance(inner, dict) and "op" not in inner else args[0].get("fact") \
        if len(args) == 2 and isinstance(args[0], dict) and inner.get("op") in ("==", "!=") and isinstance(args[1], (bool, str)) else None
    if not isinstance(name, str):
        return None
    label = str(model.as_dict(facts.get(name)).get("label") or name.rsplit(".", 1)[-1])
    absent = any(in_language(p, language).search(f" {norm(label)} ") for p in (NEGATIVE_NAME, ABSENT))
    return (node is not inner) ^ negates(inner) ^ absent


def unclear(before: dict, after: dict, asked: set[str], facts: dict, language: str) -> str | None:
    """Why a person has to decide whether the case a correction adds is the one the wording means, or None."""
    given = [(norm(q), releases) for key, releases in (("conditions", False), ("exceptions", True))
             for q in sorted(quoted_clauses(before, key) | (quoted_clauses(after, key) if not asked <= QUOTED else set()))]
    for nodes, releases, text in _added(before, after):
        clauses = given if asked <= QUOTED else [(text, True)] if text else []
        said = [(node, _says(node, facts)) for node in nodes]
        if clauses and any(ws for _, ws in said) and not any(_names(q, ws) for q, _ in clauses for _, ws in said):
            return f"adds {_name(nodes[0])}, which the clause it is for ({clauses[-1][0][:70]!r}) does not name"
        for node, ws in said:
            naming = [(q, kind) for q, kind in {*given, *clauses} if _names(q, ws)]
            naming = sorted([n for n in naming if n[1] == releases] or naming)  # the clauses of its own kind, if there are any
            negated = _reads_negated(node, facts, language)
            if negated is None or not naming or any(OPEN_SENSE.search(q) for q, _ in naming):
                continue
            wanted = {any(in_language(p, language).search(RELEASING.sub(" ", q)) for p in (NEG, ABSENT)) ^ (kind != releases) for q, kind in naming}
            if wanted == {not negated}:
                return f"states {_name(node)} the other way round than the clause {naming[0][0][:70]!r}"
    return None


def _name(node: dict) -> str:
    names = sorted({n[k] for n, _ in model.walk(node) for k in ("fact", "over") if isinstance(n.get(k), str)})
    return ", ".join(names[:2]) or "a condition"
