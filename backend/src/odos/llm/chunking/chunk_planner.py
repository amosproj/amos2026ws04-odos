"""The one planner of every rule extraction: which text each model request owns (since 2026-12-09, issue #151).

Whole documents, selected elements, checked articles and random samples are planned alike; a selection only decides
which units are planned. Planning has three steps:

1. **Units.** The provisions of the document in source order: articles, §§, annexes and (in a technical standard) its
   top-level clauses. A container (Teil, chapter, EU section) is not a unit: its own text, if any, is a unit of its own
   (`non_provision`) and its provisions are visited. A part without provisions (an annex without §§, the closing
   formula of an act) is one unit. A selected element inside a provision (an Absatz) is a unit as it is: a narrow
   selection stays narrow.
2. **Splitting.** A unit whose expected answer (`odos.llm.chunking.output_budget`) or input exceeds the `Budget` is divided at
   its structure: its children, in source order, consecutive ones sharing a target as long as it stays within the
   budget, a child that is too large divided in turn. The text a divided element states itself (a lead-in "Folgende
   Anforderungen gelten:", the opening of a clause), and its lead-in (`_lead_in`: the unnumbered text before its first
   numbered or structured child, such as an EU article's "Für die Zwecke dieser Verordnung gelten folgende
   Begriffsbestimmungen:", or the general points before the first section of an annex divided into sections; up to
   `LEAD_IN_TOKENS`), belongs to its first part and is given to every other part as governing context
   (`Chunk.governing`), so its conditions and exceptions reach every list item and every section. An element without
   children that is still too large (a long table, a one-sentence catalogue) is not divided: it is planned as it is and
   reported (`Chunk.over_budget`).
3. **Packing** (checked provisions and random samples only). Consecutive whole units of the selection (at most
   `MAX_UNITS_PER_TARGET`) share a target while it stays within the budget, so a sample of four small provisions is one
   request. A whole document or a selection of elements is planned one target per unit.

Every text element of the planned units is owned by exactly one target (`source_coverage` checks it); context given to
a target (definitions, exceptions, cited provisions, governing text) may repeat elements owned elsewhere.

The budget is derived from the answer limit of the request (`ODOS_BEDROCK_MAX_TOKENS`) and a safety factor
(`ODOS_RULE_EXTRACTION_OUTPUT_FACTOR`, default 0.5): the estimate is rough (see `odos.llm.chunking.output_budget`). A target that
is cut off nevertheless is divided once more by `split_target` (bounded recovery in `odos.llm.extraction.runner`)."""

from __future__ import annotations

import copy
import hashlib
import json
import os
import re
from dataclasses import dataclass, field
from typing import Mapping

from odos.llm.chunking import output_budget
from odos.llm.errors import InvalidScopeError, NotApplicableError
from odos.llm.inputs.common import walk
from odos.llm.chunking.scope import estimate_tokens, scope_document
from odos.llm.inputs.artifacts import build_inputs
from odos.llm.inputs.technical_standard import is_technical_standard

OUTPUT_FACTOR_ENV = "ODOS_RULE_EXTRACTION_OUTPUT_FACTOR"
DEFAULT_OUTPUT_FACTOR = 0.5  # the largest archived answer was 1.35 times its estimate (2026-12-09 calibration)
TARGET_INPUT_TOKENS = 60_000  # estimated input tokens of the text one target owns (its context is added on top)
MAX_UNITS_PER_TARGET = 4
MIN_SPLIT_TOKENS = 1_000  # a recovery never plans parts smaller than this
LEAD_IN_TOKENS = 2_000  # estimated input tokens of the lead-in of a divided element given as governing text (`_lead_in`)
UNIT_TYPES = ("article", "annex", "standard_annex")


@dataclass(frozen=True)
class Budget:
    """What one target may hold: its expected answer (`output_tokens`) and the estimated input of its own text."""
    output_tokens: int
    input_tokens: int = TARGET_INPUT_TOKENS
    max_output_tokens: int | None = None  # the answer limit of the request the budget was derived from
    factor: float | None = None

    @classmethod
    def of(cls, config=None, environ: Mapping[str, str] | None = None) -> "Budget":
        """`config.max_tokens` (the request's answer limit) times the safety factor of `ODOS_RULE_EXTRACTION_OUTPUT_FACTOR`."""
        from odos.llm.bedrock import BedrockConfig, BedrockConfigError
        env = os.environ if environ is None else environ
        config = config or BedrockConfig.from_env(env)
        raw = (env.get(OUTPUT_FACTOR_ENV) or "").strip()
        try:
            factor = float(raw) if raw else DEFAULT_OUTPUT_FACTOR
        except ValueError:
            raise BedrockConfigError(f"{OUTPUT_FACTOR_ENV} must be a number, got {raw!r}.") from None
        if not 0 < factor <= 1:
            raise BedrockConfigError(f"{OUTPUT_FACTOR_ENV} must be greater than 0 and at most 1, got {raw!r}.")
        return cls(max(MIN_SPLIT_TOKENS, int(config.max_tokens * factor)), TARGET_INPUT_TOKENS, config.max_tokens, factor)

    def to_json(self) -> dict:
        return {"outputTokens": self.output_tokens, "inputTokens": self.input_tokens,
                "maxOutputTokens": self.max_output_tokens, "factor": self.factor}

    @classmethod
    def from_json(cls, data: dict) -> "Budget":
        return cls(int(data["outputTokens"]), int(data.get("inputTokens") or TARGET_INPUT_TOKENS),
                   data.get("maxOutputTokens"), data.get("factor"))


@dataclass
class Chunk:
    """One extraction target. `selected_ids` are the roots of the subtrees it owns, `exclude` the subtrees inside them
    owned by other targets, `governing` the elements whose own text is given as governing context (the lead-in of a
    divided element)."""
    id: str
    kind: str  # provision, non_provision, random_sample/selected_provisions (whole units), provision_part (of a divided unit)
    target: dict
    path: list[dict]
    selected_ids: list[str] | None = None
    exclude: list[str] = field(default_factory=list)
    governing: list[str] = field(default_factory=list)
    estimate: dict = field(default_factory=dict)
    over_budget: str | None = None

    def roots(self) -> list[str]:
        return list(self.selected_ids or [self.id])

    def owns(self, element: str) -> bool:
        """Whether `element` (an element or sentence ID of the path form) lies in the text this target owns."""
        def within(unit: str, root: str) -> bool:
            return unit == root or unit.startswith(root + "/")
        return any(within(element, r) for r in self.roots()) and not any(within(element, x) for x in self.exclude)

    def plan_entry(self) -> dict:
        """What a stored run keeps of the target, enough to build it again (`chunk_from_plan`)."""
        return {"targetId": self.id, "kind": self.kind, "roots": self.roots(), "exclude": list(self.exclude),
                "governing": list(self.governing), "path": copy.deepcopy(self.path), "estimate": dict(self.estimate),
                **({"overBudget": self.over_budget} if self.over_budget else {})}


# ── the document as the planner sees it ──────────────────────────────────────────────────────────────────────────────


def _is_provision(node: dict) -> bool:
    return (node.get("type") == "section" or node.get("germanType") == "Paragraph"
            or str(node.get("marker", "")).startswith("§")
            or bool(re.search(r"/par-\d+[a-z]?$", node["id"])))


def _has_text(node: dict) -> bool:
    return bool((node.get("text") or "").strip() if isinstance(node.get("text"), str) else False) or bool(node.get("rows"))


def _part(node: dict) -> dict:
    return {k: node[k] for k in ("id", "type", "number", "title") if k in node}


class Index:
    """The nodes of a (scoped) Legal JSON with their parents, own sizes and subtrees."""

    def __init__(self, scoped: dict):
        self.scoped = scoped
        self.nodes: dict[str, dict] = {}
        self.parent: dict[str, str | None] = {}
        self.order: dict[str, int] = {}
        for top in scoped.get("structure") or []:
            self._add(top, None)
        self.standard = is_technical_standard(scoped)
        self.top = [n["id"] for n in scoped.get("structure") or []]
        self._subtree: dict[str, frozenset[str]] = {}
        self.own_out: dict[str, float] = {}
        self.own_in: dict[str, int] = {}
        for nid, node in self.nodes.items():
            own = {k: v for k, v in node.items() if k != "children"}
            text_bearing = _has_text(node)
            self.own_out[nid] = output_budget.estimate([own]).tokens - output_budget.BASE if text_bearing else 0
            self.own_in[nid] = estimate_tokens(json.dumps(own, ensure_ascii=False, separators=(",", ":"))) if text_bearing else 0
        self._candidates = {nid for nid, n in self.nodes.items() if self._candidate(n)}

    def _add(self, node: dict, parent: str | None) -> None:
        self.nodes[node["id"]] = node
        self.parent[node["id"]] = parent
        self.order[node["id"]] = len(self.order)
        for child in node.get("children") or []:
            self._add(child, node["id"])

    def _candidate(self, node: dict) -> bool:
        if self.standard:
            return node["id"] in self.top
        return node.get("type") in UNIT_TYPES or _is_provision(node)

    def children(self, nid: str) -> list[str]:
        return [c["id"] for c in self.nodes[nid].get("children") or []]

    def subtree(self, nid: str) -> frozenset[str]:
        if nid not in self._subtree:
            self._subtree[nid] = frozenset(n["id"] for n in walk([self.nodes[nid]]))
        return self._subtree[nid]

    def ancestors(self, nid: str) -> list[str]:
        out, current = [], self.parent.get(nid)
        while current is not None:
            out.append(current)
            current = self.parent.get(current)
        return out[::-1]

    def is_unit(self, nid: str) -> bool:
        """A provision that contains no other provision (an EU section holding articles is a container)."""
        return nid in self._candidates and not any(d in self._candidates for d in self.subtree(nid) if d != nid)

    def holds_units(self, nid: str) -> bool:
        return any(d in self._candidates for d in self.subtree(nid))

    def output(self, ids) -> int:
        return round(output_budget.BASE + sum(self.own_out[i] for i in ids))

    def input(self, ids) -> int:
        return sum(self.own_in[i] for i in ids)

    def text_elements(self, ids=None) -> set[str]:
        return {i for i in (self.nodes if ids is None else ids) if _has_text(self.nodes[i])}

    def sorted(self, ids) -> list[str]:
        return sorted(ids, key=self.order.__getitem__)


@dataclass
class Unit:
    id: str  # the provision (also for selected elements inside it), the annex or the element with text of its own
    kind: str  # provision (a §, article or clause, or selected elements of one) or non_provision (an annex, own text)
    owned: frozenset[str]
    selectable: bool = False  # a provision a person can check or a sample can draw (`selectable_units`)


def units(index: Index, roots: list[str] | None = None) -> list[Unit]:
    """The units of the subtrees `roots` (the whole document when None), in source order (see the module text)."""
    out: list[Unit] = []

    def kind(nid: str) -> str:
        node = index.nodes[nid]
        return "provision" if _is_provision(node) or node.get("type") == "article" or index.standard else "non_provision"

    def visit(nid: str) -> None:
        if index.is_unit(nid):
            out.append(Unit(nid, kind(nid), index.subtree(nid), True))
            return
        provision = next((a for a in reversed(index.ancestors(nid)) if index.is_unit(a)), None)
        if provision is not None:  # a selected element inside a provision: the provision's target, narrowed to it
            previous = out[-1] if out else None
            if previous is not None and previous.id == provision:  # several selected elements of one provision
                out[-1] = Unit(provision, previous.kind, previous.owned | index.subtree(nid))
            else:
                out.append(Unit(provision, kind(provision), index.subtree(nid)))
            return
        if not index.holds_units(nid):  # a part without provisions (an annex without §§, a closing formula)
            out.append(Unit(nid, "non_provision", index.subtree(nid)))
            return
        if _has_text(index.nodes[nid]):
            out.append(Unit(nid, "non_provision", frozenset({nid})))
        for child in index.children(nid):
            visit(child)

    if roots is None:
        roots = index.top
    else:  # an element inside another selected element is part of it
        roots = [r for r in index.sorted(set(roots)) if not any(a in roots for a in index.ancestors(r))]
    for root in roots:
        visit(root)
    return out


def selectable_units(index: Index) -> list[Unit]:
    """The provisions a person can select (articles, §§, annexes, the top-level clauses of a standard)."""
    return [u for u in units(index) if u.selectable]


# ── splitting and packing ────────────────────────────────────────────────────────────────────────────────────────────


def _fits(index: Index, ids, budget: Budget) -> bool:
    return index.output(ids) <= budget.output_tokens and index.input(ids) <= budget.input_tokens


def _partition(index: Index, members: list[str], allowed: frozenset[str], budget: Budget, head: str | None = None) -> list[set[str]]:
    """Pieces covering the allowed part of the subtrees `members` (consecutive siblings) within the budget. `head` is
    their parent when it is divided: it (and its own text) joins the first piece."""
    pieces: list[set[str]] = []
    current: set[str] = set()
    pending = head  # the parent, not yet placed

    def flush() -> None:
        nonlocal current, pending
        if current:
            if pending is not None:
                current.add(pending)
                pending = None
            pieces.append(current)
        current = set()

    for member in members:
        own = index.subtree(member) & allowed
        if not own:
            continue
        if not _fits(index, own | ({pending} if pending and not current and not pieces else set()), budget) \
                and len([c for c in index.children(member) if index.subtree(c) & allowed]) > 0:
            flush()
            divided = _split(index, member, allowed, budget)
            if pending is not None:
                divided[0].add(pending)
                pending = None
            pieces += divided
            continue
        if current and not _fits(index, current | own | ({pending} if pending else set()), budget):
            flush()
        current |= own
    flush()
    if pending is not None:  # nothing was placed (no allowed member): the parent's own text alone
        pieces.append({pending})
    return pieces


def _split(index: Index, nid: str, allowed: frozenset[str], budget: Budget) -> list[set[str]]:
    """The allowed part of `nid`'s subtree as pieces within the budget, divided along its children when it does not fit;
    an element without (allowed) children stays one piece, even over the budget."""
    mine = index.subtree(nid) & allowed
    kids = [c for c in index.children(nid) if index.subtree(c) & allowed]
    if _fits(index, mine, budget) or not kids:
        return [set(mine)]
    return _partition(index, kids, allowed, budget, head=nid if nid in allowed else None)


def _cover(index: Index, owned: set[str]) -> tuple[list[str], list[str]]:
    """The roots of the subtrees an owned set consists of, and the subtrees inside them it does not own."""
    roots = index.sorted(n for n in owned if index.parent.get(n) not in owned)
    exclude = index.sorted(c for n in owned for c in index.children(n) if c not in owned)
    return roots, exclude


def _lead_in(index: Index, element: str) -> list[str]:
    """The text at the start of `element` that governs all of it, within `LEAD_IN_TOKENS`:

    * an element divided into headed sections (an EU annex: "VORBEMERKUNGEN" or "ALLGEMEINE GRUNDSÄTZE", numbered
      points such as "Die Pflichten … gelten nur, wenn … die entsprechende Gefahr besteht", then sections 1, 2, …):
      everything before its first section, with its sub-items;
    * otherwise the unnumbered text elements without children before its first numbered or structured child (none when
      all its children are such text: then there is no list)."""
    out, used, children = [], 0, index.children(element)
    if any(index.nodes[c].get("type") == "heading" for c in children):
        for child in children:
            if index.nodes[child].get("type") == "heading":
                break
            texts = index.text_elements(index.subtree(child))
            used += index.input(texts)
            if used > LEAD_IN_TOKENS:
                break
            out.extend(index.sorted(texts))
        return out
    for child in children:
        node = index.nodes[child]
        if node.get("children") or node.get("number") or not _has_text(node):
            break
        used += index.own_in[child]
        if used > LEAD_IN_TOKENS:
            break
        out.append(child)
    return out if len(out) < len(children) else []


def _governing(index: Index, owned: set[str], within: frozenset[str]) -> list[str]:
    """The text of the divided elements (inside `within`) above the target that the target does not own: their own
    text and their lead-in (`_lead_in`)."""
    roots, _ = _cover(index, owned)
    above = {a for r in roots for a in index.ancestors(r)} & within
    governing = {a for a in above if a not in owned and _has_text(index.nodes[a])}
    governing |= {e for a in above for e in _lead_in(index, a) if e not in owned}
    return index.sorted(governing)


def _target(index: Index, owned: set[str]) -> dict:
    """The Legal JSON of a target: the owned elements with their ancestors as path (ancestors keep no text)."""
    roots, exclude = _cover(index, owned)
    target = scope_document(index.scoped, roots)
    dropped = set(exclude)

    def prune(nodes: list) -> list:
        out = []
        for node in nodes:
            if node["id"] in dropped:
                continue
            if node["id"] not in owned:
                node.pop("text", None)
                node.pop("rows", None)
            if node.get("children"):
                node["children"] = prune(node["children"])
            out.append(node)
        return out

    target["structure"] = prune(copy.deepcopy(target["structure"]))
    target["sentences"] = [s for s in target.get("sentences", []) if s.get("ranges")
                           and all(r["elementId"] in owned for r in s["ranges"])]
    target["footnotes"] = [f for f in target.get("footnotes", []) if any(a in owned for a in f.get("anchorElementIds", []))]
    return target


def _identifier(prefix: str, owned: set[str], index: Index) -> str:
    roots, exclude = _cover(index, owned)
    return f"{prefix}-" + hashlib.sha256("\n".join([*roots, "-", *exclude]).encode()).hexdigest()[:16]


def _label(node: dict) -> str:
    kind, number = node.get("type") or "", node.get("number")
    marker = {"section": "§", "article": "Art.", "annex": "Annex", "clause": "", "standard_annex": "Annex"}.get(kind, kind)
    return " ".join(str(x) for x in (marker, number) if x) or (node.get("title") or node["id"])


def _make(index: Index, owned: set[str], kind: str, path: list[dict], identifier: str, budget: Budget,
          within: frozenset[str] | None = None) -> Chunk:
    roots, exclude = _cover(index, owned)
    out, inp = index.output(owned), index.input(owned)
    texts = index.text_elements(owned)
    over = None
    if out > budget.output_tokens or inp > budget.input_tokens:
        over = (f"estimated answer {out} / input {inp} tokens exceeds the budget ({budget.output_tokens} / "
                f"{budget.input_tokens}); it holds no smaller structural part")
    return Chunk(identifier, kind, _target(index, owned), path, roots, exclude,
                 _governing(index, owned, within) if within else [],
                 {"outputTokens": out, "inputTokens": inp, "textElements": len(texts)}, over)


GROUPS = {"random_sample": "Random sample {n}", "selected_provisions": "Selected provisions, group {n}"}


def plan_units(index: Index, planned: list[Unit], budget: Budget, *, group: str | None = None) -> list[Chunk]:
    """The targets of the given units (see the module text). `group` ("random_sample", "selected_provisions") packs
    whole units into groups of that kind; without it each whole unit is a target of its own."""
    chunks: list[Chunk] = []
    pending: list[Unit] = []
    groups = 0

    def flush_group() -> None:
        nonlocal pending, groups
        if not pending:
            return
        if group is None:
            unit = pending[0]
            chunks.append(_make(index, set(unit.owned), unit.kind, [_part(index.nodes[a]) for a in index.ancestors(unit.id)]
                                + [_part(index.nodes[unit.id])], unit.id, budget))
        else:
            groups += 1
            ids = [u.id for u in pending]
            identifier = "sample-" + hashlib.sha256("\n".join(ids).encode()).hexdigest()[:16]
            chunks.append(_make(index, set().union(*(u.owned for u in pending)), group,
                                [{"id": identifier, "type": "sample", "title": GROUPS[group].format(n=groups)}],
                                identifier, budget))
        pending = []

    for unit in planned:
        whole = _fits(index, unit.owned, budget)
        if not whole:
            flush_group()
            pieces = _split(index, unit.id, unit.owned, budget)
            if len(pieces) == 1:
                chunks.append(_make(index, pieces[0], unit.kind, [_part(index.nodes[a]) for a in index.ancestors(unit.id)]
                                    + [_part(index.nodes[unit.id])], unit.id, budget, unit.owned))
                continue
            base = [_part(index.nodes[a]) for a in index.ancestors(unit.id)] + [_part(index.nodes[unit.id])]
            for number, piece in enumerate(pieces, start=1):
                identifier = _identifier("part", piece, index)
                chunks.append(_make(index, piece, "provision_part", base + [{"id": identifier, "type": "part",
                                    "title": f"{_label(index.nodes[unit.id])}, part {number} of {len(pieces)}"}],
                                    identifier, budget, unit.owned))
            continue
        if group is None or not unit.selectable:
            flush_group()
            pending = [unit]
            if group is not None:  # not a provision of the selection: not packed
                pending = []
                chunks.append(_make(index, set(unit.owned), unit.kind, [_part(index.nodes[a]) for a in index.ancestors(unit.id)]
                                    + [_part(index.nodes[unit.id])], unit.id, budget))
            flush_group()
            continue
        combined = set().union(unit.owned, *(u.owned for u in pending))
        if pending and (len(pending) >= MAX_UNITS_PER_TARGET or not _fits(index, combined, budget)):
            flush_group()
        pending.append(unit)
    flush_group()
    return chunks


def effective_input(legal: dict, element_ids: list[str] | None = None) -> tuple[dict, list[str] | None]:
    """The LLM input after reduction and applicability filtering, and the selected IDs it still holds. Raises
    `InvalidScopeError` for an unknown ID and `NotApplicableError` when nothing is left."""
    if not legal.get("structure"):
        raise InvalidScopeError("The Legal JSON has no structure to extract rules from.")
    if element_ids:
        known = {n["id"] for n in walk(legal["structure"])}
        unknown = [i for i in element_ids if i not in known]
        if unknown:
            raise InvalidScopeError(f"Not an element ID of this document: {', '.join(unknown)}")
    _, effective, _ = build_inputs(legal)
    if not effective.get("structure"):
        raise NotApplicableError("No provisions remain in LLM input V2.")
    if element_ids:
        remaining = {n["id"] for n in walk(effective["structure"])}
        element_ids = [i for i in element_ids if i in remaining]
        if not element_ids:
            raise NotApplicableError("The selected provisions were removed by applicability filtering.")
    return effective, element_ids or None


def planned_input(legal: dict, element_ids: list[str] | None = None) -> tuple[dict, list[str] | None]:
    """The input a run plans its targets on: the effective input (`effective_input`), reduced to the selected elements
    with their ancestors when there is a selection, and the selected IDs it still holds. Raises like `effective_input`."""
    effective, selected = effective_input(legal, element_ids)
    return (scope_document(effective, selected) if selected else effective), selected


def plan_chunks(legal: dict, element_ids: list[str] | None = None, budget: Budget | None = None) -> tuple[dict, list[Chunk]]:
    """The targets of the whole document or of the selected elements (a narrower selection, an Absatz, stays narrow),
    in source order. Returns the planned LLM input and the targets."""
    scoped, element_ids = planned_input(legal, element_ids)
    budget = budget or Budget.of()
    index = Index(scoped)
    chunks = plan_units(index, units(index, element_ids), budget)
    if not chunks:
        raise InvalidScopeError("The selected scope contains no extraction targets.")
    return scoped, chunks


def split_target(scoped: dict, chunk: Chunk, budget: Budget) -> list[Chunk]:
    """The smaller targets that replace `chunk` after its answer was cut off or its request did not fit: its owned text
    divided along its structure into parts of about half of its text each (the estimate of the text without `BASE`,
    halved; consecutive elements share a part while they fit). Empty when it cannot be divided (one element without
    children): that target stays incomplete."""
    index = Index(scoped)
    owned = {n for n in index.nodes if chunk.owns(n)}
    if not owned:
        return []
    text = index.output(owned) - output_budget.BASE
    smaller = Budget(max(MIN_SPLIT_TOKENS, output_budget.BASE + text // 2), min(budget.input_tokens, max(MIN_SPLIT_TOKENS, index.input(owned) // 2 + 1)),
                     budget.max_output_tokens, budget.factor)
    roots, _ = _cover(index, owned)
    frozen = frozenset(owned)
    if len(roots) > 1:
        pieces = _partition(index, roots, frozen, smaller)
    else:
        kids = [c for c in index.children(roots[0]) if index.subtree(c) & frozen]
        pieces = _partition(index, kids, frozen, smaller, head=roots[0]) if kids else [owned]
    if len(pieces) < 2:
        return []
    within = frozen | frozenset(chunk.governing)
    out = []
    for number, piece in enumerate(pieces, start=1):
        identifier = _identifier("part", piece, index)
        path = [*copy.deepcopy(chunk.path), {"id": identifier, "type": "part",
                                             "title": f"replacement {number} of {len(pieces)} (after the output limit)"}]
        replacement = _make(index, piece, "provision_part", path, identifier, smaller, within)
        replacement.governing = index.sorted(set(replacement.governing) | set(chunk.governing))
        out.append(replacement)
    return out


def chunk_from_plan(scoped: dict, entry: dict) -> Chunk:
    """A target of a stored plan (`Chunk.plan_entry`), built again from the planned input."""
    index = Index(scoped)
    roots, exclude = list(entry.get("roots") or []), list(entry.get("exclude") or [])
    if not roots or any(i not in index.nodes for i in [*roots, *exclude]):
        raise InvalidScopeError("The stored plan names elements the document does not hold.")
    probe = Chunk(entry["targetId"], entry.get("kind") or "provision", {}, [], roots, exclude)
    owned = {n for n in index.nodes if probe.owns(n)}
    chunk = Chunk(entry["targetId"], entry.get("kind") or "provision", _target(index, owned), copy.deepcopy(entry.get("path") or []),
                  roots, exclude, list(entry.get("governing") or []), dict(entry.get("estimate") or {}), entry.get("overBudget"))
    return chunk


def source_coverage(scoped: dict, chunks: list[Chunk], roots: list[str] | None = None) -> dict:
    """Planned source coverage: the text elements of the planned input (or of the subtrees `roots`) and which of them
    no target or more than one target owns."""
    index = Index(scoped)
    expected = index.text_elements(None if roots is None else {d for r in roots if r in index.nodes for d in index.subtree(r)})
    owners: dict[str, int] = {}
    for chunk in chunks:
        for element in index.text_elements({n for n in index.nodes if chunk.owns(n)}):
            owners[element] = owners.get(element, 0) + 1
    missing = index.sorted(expected - set(owners))
    overlapping = index.sorted(e for e, n in owners.items() if n > 1)
    return {"textElements": len(expected), "owned": len(expected & set(owners)), "missing": missing, "overlapping": overlapping}


def describe(scoped: dict, chunks: list[Chunk], budget: Budget, roots: list[str] | None = None) -> dict:
    """The plan of a run, for its report: the budget, the targets by kind, those over the budget, the planned coverage
    and the targets themselves (`parts`)."""
    kinds: dict[str, int] = {}
    for chunk in chunks:
        kinds[chunk.kind] = kinds.get(chunk.kind, 0) + 1
    return {"budget": budget.to_json(), "targets": len(chunks), "byKind": kinds,
            "largestEstimatedAnswer": max((c.estimate.get("outputTokens", 0) for c in chunks), default=0),
            "overBudget": [{"targetId": c.id, "reason": c.over_budget} for c in chunks if c.over_budget],
            "sourceCoverage": source_coverage(scoped, chunks, roots),
            # the executed plan, in order: a reprocessing builds exactly these targets again (`chunk_from_plan`)
            "parts": [c.plan_entry() for c in chunks]}
