"""Rule JSON 3.0 requirement -> specification-valid RUML 1.0 document (Issue #145; converter version `CONVERTER_VERSION`).

The converter is driven by the rule's structure: it walks the expression trees of `require`, of the rule's `when`, of
its governing scopes, of its exceptions and of the derogations that change it, and maps each construct it supports to a
RUML node or a guarded `ruml:query` leaf. Nothing about a particular rule, fact or formula is built in.

Shape of every generated rulemap (the ODOS status is derived from the child nodes, never from the root; condition C1):

    1    AND       "rule applies, holds and needs no person"     (root; recorded, not used for the status)
    1.1  AND       applicability: governing scopes, the rule's `when`, NOT_OR(applying `not_applicable` exceptions)
    1.2  ...       requirement in force: the `require` (or a `replace`), OR-ed with applying `alternative`s;
                   for `must_not` / `should_not` the NOT_AND of that (forbidden) state
    1.3  NOT_OR    (only when the rule has `review` exceptions or ambiguous derogations) no person needs to decide

1.1 and 1.2 are the Kleene reading of the rule. Rule JSON 3.0 (proposal §4.6) evaluates an exception whose condition is
unknown "both ways" and keeps the result if both agree; Kleene logic cannot express that. Every exception therefore
keeps its own nodes (its condition and its `require`), and `report.derive_status` combines their engine-evaluated
statuses exactly as §4.6 orders the effects. No expression is evaluated outside the engine.

Supported (everything else is recorded as `Unsupported` and the rule becomes needs-review, never a pass):
* logic: `and`, `or`, `not` as RUML operators (complete mode), `known`, `in`/`not_in`, boolean facts and literals;
* comparisons `== != < <= > >=` and `between` of one dimension, texts (`==`/`!=`), booleans (`==`/`!=`); `==`/`!=` of
  two conditions (or derived boolean facts defined by one) as a Kleene equivalence (since 0.4.0, `equivalence`);
* exact arithmetic: `+ -` of one dimension, `*` and `/` by exact constants (0.15, 4.5 s), `min`, `max`, `abs`;
  constants are kept as fractions and compared by cross-multiplication, twin values are exact scaled integers;
* aggregates over a collection fact: `all`, `any`, `none` (exact Kleene per item), `count`, `sum`, `min`, `max`;
  over a relation fact too, which Rule JSON 3.0 reads as a collection of at most one object (`count` is 0 or 1, `all`
  over a known-absent object holds); the binding refuses a relation with more than one object (`not_unique`);
* `cases` (since 0.4.0): "the `then` of the first case whose `when` holds, else `else`; without `else`, unknown; an
  undecided earlier case is unknown" (proposal §4.6), as a strict if-then-else chain of Kleene operators (`_if_then`).
  A `cases` value inside a comparison or arithmetic (also through a derived fact) is lifted into the branches, which is
  exact because those operators are strict (unknown in, unknown out). Anywhere else (an item predicate, an aggregate
  body, a lookup key) it is refused;
* `lookup` with one key (text or whole-number keys), derived facts (`definition` with `means`), relation paths
  `entity.relation.property`; a derived boolean fact whose definition is a condition (`not`, `and`, comparisons,
  quantifiers, ...) is expanded in place as that condition (Kleene); inside a two-valued test it is evaluated strictly
  (unknown when any value it reads is unknown: sound, possibly less decisive);
* quantities of every declared dimension (`numeric.DEFAULT_POLICY`: length, area, angle, time, dimensionless);
* leaves: `evidence` (present + stated items), `action` (without time limits), `judgement` and `unresolved`
  ("a person must decide", REVIEW);
* `{rule, is: applicable|met, for: relation path}`: the referenced rule is inlined for the related object (cycle check);
  a relation or collection declared on the referenced rule's object that leads to the subject is read from the other
  end (`rule_of_whole`): for the one object that refers to the subject through it;
* exceptions `not_applicable`, `alternative`, `replace` (one at a time), `review`, with nested cancelling exceptions;
  derogations (rule, node or element target, as `odos.rule_json.model.resolve_targets` resolves them);
* scopes restricting the subject or a supertype by `when` / `unless` / `for`;
* modalities `must`, `must_not`, `should`, `should_not`, `may`.

Numbers are exact-or-refuse scaled integers (`numeric.py`); every leaf passes `expressions.check_leaf`."""

from __future__ import annotations

import datetime
import hashlib
import json
import math
import re
from dataclasses import dataclass, field, replace
from fractions import Fraction

from odos.rule_json import units
from odos.rule_json.model import (
    computed_facts,
    governing_scopes,
    implied_link,
    is_a,
    lineage,
    object_links,
    primary_elements,
    related,
    resolve_targets,
    rules_by_id,
    scope_relation,
    whole_links,
    within,
)
from odos.validation.ruml import expressions as X
from odos.validation.ruml.numeric import (
    DATE,
    DAYS,
    DEFAULT_POLICY,
    DIMENSIONLESS,
    SAFE_INTEGER,
    RefusedValue,
    Resolution,
    exact_number,
    resolution_for,
    to_fraction_steps,
)

CONVERTER_VERSION = "odos-ruml-converter/0.4.0"
FIXED_TIMESTAMP = "1970-01-01T00:00:00Z"  # RUML requires created/modified; a constant keeps conversion deterministic
DEFAULT_MAX_ITEMS = 10_000
APPLICABILITY_PATH = "1.1"
REQUIREMENT_PATH = "1.2"
REVIEW_PATH = "1.3"
MODALITIES = ("must", "must_not", "should", "should_not", "may")
NEGATIVE_MODALITIES = ("must_not", "should_not")
EFFECTS = ("not_applicable", "alternative", "replace", "review")
PLACEHOLDER_FIELD = "odos_item"
REALISATIONS = ("series", "difference", "nonEmpty", "allOf", "calendarSpan")
CALENDAR_PARTS = ("start:month", "start:day", "end:month", "end:day", "end:last")
# Roles of subtrees that decide whether a rule or an exception applies (a measurement series may not occur there)
CONDITION_ROLES = ("applicability", "ref-applicability", "condition", "change-applies", "change-when", "change-cancel",
                   "change-cancels", "no-exemption", "unconditional", "cases-when", "equivalence-operand")
# Operators through which a `cases` value is lifted into its branches: strict ones only (an unknown operand makes the
# result unknown), so `op(..., cases(W -> v), ...)` equals `cases(W -> op(..., v, ...))` in Rule JSON 3.0 semantics
LIFT_VALUE_OPS = ("+", "-", "*", "/", "min", "max", "abs")
LIFT_TEST_OPS = ("==", "!=", "<", "<=", ">", ">=", "between", "in", "not_in")
# Expressions that are conditions (boolean-valued) rather than values
CONDITION_OPS = ("and", "or", "not", "known", "all", "any", "none") + LIFT_TEST_OPS
CONDITION_KEYS = ("cases", "evidence", "action", "judgement", "unresolved", "rule")


@dataclass(frozen=True)
class Realisation:
    """How the twin provides one Rule JSON fact, as the external mapping declares it. The converter renders it in RUML;
    it does not know (or care) how the mapping was made.

    * `series`: the fact is measured several times (closing-time test runs); a requirement on it must hold for every
      measurement. Each comparison is evaluated per measurement inside the engine (see `_series_modes`).
    * `difference`: the fact is the difference of two recorded values (H_G = top - standing surface), computed exactly in
      the engine from two integer datapoints.
    * `nonEmpty`: a boolean fact that is true when a recorded list has at least one item (counted in the engine).
    * `allOf`: a boolean fact that holds when all of `operands` recorded booleans hold (Kleene AND, RUML operator).
    * `calendarSpan`: a duration in calendar units (years `a`, months) that the twin records as two dates (start, end),
      e.g. a retention period as "retained until". It can only be compared with a whole number of calendar months or
      years: `span >= n` means `end >= start + n months`, where adding months keeps the day of the month and clamps it
      to the last day of a shorter month (2024-01-31 + 1 month = 2024-02-29; 2024-02-29 + 1 year = 2025-02-28), as
      ISO 8601 / java.time `plusMonths` and BGB § 188 (3) for a missing day. The twin dates are read as month index
      (12·year + month − 1), day and "is the last day of its month"; the comparison is integer-only in the document."""

    kind: str
    operands: int = 0  # allOf: number of boolean operands (>= 2)

    def __post_init__(self) -> None:
        if self.kind not in REALISATIONS:
            raise ValueError(f"unknown realisation {self.kind!r}")
        if self.kind == "allOf" and self.operands < 2:
            raise ValueError("allOf needs at least two operands")


@dataclass(frozen=True)
class Limits:
    """Safe limits, checked at conversion. A rule beyond a limit is refused (needs review), never truncated."""

    max_enumerated_changes: int = 12  # whole-rule exceptions the status assembly may combine both ways (2^n outcomes)
    max_nodes: int = 2000  # RUML nodes per document (inlined references multiply them)
    max_leaf_chars: int = 20_000  # JSONata text of one leaf
    max_datapoints: int = 500  # datapoints (and collections) per document
    max_document_bytes: int = 2_000_000  # canonical JSON size of the document
    max_reference_depth: int = 8  # nested rule references


DEFAULT_LIMITS = Limits()


@dataclass
class DatapointSpec:
    """One RUML datapoint (or one field of a collection's item set) and what it stands for in Rule JSON."""

    id: str
    fact: str | None
    kind: str  # quantity | number | boolean | text | collection | recorded
    label: str
    resolution: Resolution | None = None
    fact_unit: str | None = None
    values: tuple | None = None
    item_entity: str | None = None
    fields: dict[str, "DatapointSpec"] = field(default_factory=dict)
    recorded_flag: str | None = None
    collection: str | None = None
    max_items: int | None = None
    via: tuple[str, ...] = ()  # relation facts from the evaluated object to the object the value is read from
    source: str = "fact"  # fact | evidence | evidence_state | action | relation | entity
    ref: str | None = None  # evidence or action key (its `id`, else its label); entity: the entity tested
    state: str | None = None  # an evidence item that must be stated
    part: str | None = None  # a realised fact: minuend | subtrahend | operand:<i> | series | items
    to_one: bool = False  # a collection read from a relation fact: at most one object (Rule JSON 3.0 aggregates)
    exact_totals: set[str] = field(default_factory=set)  # item fields the document sums: the binding refuses a total of
    #                                                      magnitudes above 2^53 - 1 (the sum would not be exact)

    def identity(self) -> tuple:
        return (self.source, self.fact, self.ref, self.state, self.via, self.kind, self.part, self.to_one)

    @property
    def single_object(self) -> bool:
        """A collection of at most one item is one object in RUML (cardinality max 1, which the engine reads as a single
        object, not a list): its input is that object, or nothing while the recorded flag says there is none."""
        return self.kind == "collection" and self.max_items == 1


@dataclass(frozen=True)
class Unsupported:
    pointer: str
    construct: str
    reason: str


@dataclass(frozen=True)
class NodeInfo:
    path: str
    key: str
    role: str
    label: str
    pointer: str | None
    src: tuple[str, ...]
    expression: str | None
    review: str | None = None  # set on leaves that stand for "a person must decide"
    children: tuple[str, ...] = ()  # child paths
    operator: str | None = None  # AND / OR / NOT_AND / NOT_OR; None for a leaf
    terms: tuple["Term", ...] = ()  # the values this leaf reads and computes (explanation only, see `Term`)
    comparisons: tuple["Comparison", ...] = ()  # the comparisons this leaf makes, by the labels of their operands


@dataclass(frozen=True)
class Term:
    """A value a leaf reads or computes: a fact, a constant of the rule, or an arithmetic, extreme or aggregate term of
    it (`label` is its Rule JSON text). For the explanation of a result only, never for a status: `expression` is the
    guarded integer-valued JSONata of the value (`guard ? value : null`), which the pipeline asks the same engine to
    evaluate in a separate explain request; the engine's value is `value / den` steps of `resolution`. A constant has
    no expression: `constant` is its exact value (steps for a number, the text for a text)."""

    pointer: str
    label: str
    kind: str  # number | text
    expression: str | None = None
    den: int = 1
    resolution: Resolution | None = None
    constant: object = None


@dataclass(frozen=True)
class Comparison:
    """`left op right` of a leaf, by the labels of the terms compared (`in`: right is the list of options)."""

    op: str
    left: str
    right: str


@dataclass
class Conversion:
    rule_id: str
    rule_sha256: str
    subject: str | None
    modality: str | None
    text: str | None
    src: list[str]
    datapoints: dict[str, DatapointSpec]
    unsupported: list[Unsupported]
    document: dict | None = None
    document_sha256: str | None = None
    nodes: dict[str, NodeInfo] = field(default_factory=dict)  # by RUML node path
    plan: dict = field(default_factory=dict)  # node paths `report.derive_status` combines (see module docstring)
    notes: list[str] = field(default_factory=list)  # the rule's ambiguities; the API reports them with the rule's outcome
    relation_targets: dict[str, str] = field(default_factory=dict)  # relation fact -> entity it refers to
    realised: dict[str, str] = field(default_factory=dict)  # fact -> realisation the document renders

    @property
    def supported(self) -> bool:
        return not self.unsupported and self.document is not None


class _Unsupported(Exception):
    def __init__(self, pointer: str, construct: str, reason: str):
        super().__init__(reason)
        self.item = Unsupported(pointer, construct, reason)


@dataclass(frozen=True)
class _Ctx:
    """Where an expression is read: the entity of the object, the relation path to it, and the expansion stack."""

    subject: str | None
    via: tuple[str, ...] = ()
    stack: tuple[str, ...] = ()


@dataclass(frozen=True)
class _Bound:
    """A Rule JSON expression together with the context it must be read in and its JSON pointer. The converter makes
    these when it rewrites an expression (a `cases` lifted into its branches, a definition expanded in place); a Python
    object, so it can never come from the rule set itself."""

    expr: object
    ctx: _Ctx
    pointer: str


@dataclass(frozen=True)
class _Val:
    """A value of an expression: `expr` is an integer-valued JSONata expression and the value is `expr / den`
    resolution steps (`den` > 0 keeps rule constants like 0.15 exact). `guards` are tests the leaf must make first
    (recorded flags, non-empty, every item has a field). `choices` stands for a lookup: ((test, _Val), ...)."""

    expr: object
    kind: str  # number | text | boolean
    resolution: Resolution | None = None
    bound: int = 0  # the largest possible |expr|
    den: int = 1
    guards: tuple = ()
    choices: tuple | None = None


@dataclass
class _Change:
    """An exception of the rule or a derogation that changes it (normalised to the oracle's form)."""

    origin: str
    effect: str
    when: object
    nested: list
    require: object | None
    node: str | None
    subject: str | None
    pointer: str
    src: tuple[str, ...]
    subtype: str | None = None  # the change applies only to objects of this subtype of the rule's subject


def canonical_sha256(value: object) -> str:
    return hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode()).hexdigest()


def uuid4_from(seed: str) -> str:
    """A deterministic id in UUID v4 form (RUML requires v4: version nibble 4, variant 8..b)."""
    h = hashlib.sha256(seed.encode()).hexdigest()
    return f"{h[:8]}-{h[8:12]}-4{h[13:16]}-{'89ab'[int(h[16], 16) % 4]}{h[17:20]}-{h[20:32]}"


def datapoint_id(name: str) -> str:
    out = re.sub(r"[^a-z0-9_]", "_", name.lower().replace(".", "__"))
    return out if re.match(r"^[a-z_]", out) else "f_" + out


WHOLE = "^"  # a step of `via`: from a part to the object whose collection (the fact named after it) holds the part


def via_prefix(via: tuple[str, ...]) -> str:
    return "" if not via else "via_" + "_".join(
        "whole_of_" + datapoint_id(v[1:]) if v.startswith(WHOLE) else datapoint_id(v) for v in via) + "__"


class _Converter:
    def __init__(self, ruleset: dict, rule: dict, pointer: str, policy: dict, max_items: int,
                 realisations: dict[str, Realisation] | None = None, limits: Limits = DEFAULT_LIMITS):
        self.rs, self.rule, self.base, self.policy, self.max_items = ruleset, rule, pointer, policy, max_items
        self.realisations = realisations or {}
        self.limits = limits
        self.realised: dict[str, str] = {}
        self.series_fields: dict[str, str] = {}  # item field of a measurement series -> its collection datapoint
        self.series_leaves: dict[str, tuple[str, object, str]] = {}  # leaf key -> (series collection, `any` form, pointer)
        self.entities = ruleset.get("entities") or {}
        self.facts = ruleset.get("facts") or {}
        self.derived = computed_facts(ruleset)  # a definition that only says how a value is measured: read like a fact
        self.rules = rules_by_id(ruleset)
        self.rule_index = {r.get("id"): i for i, r in enumerate(ruleset.get("rules") or []) if isinstance(r, dict)}
        self.datapoints: dict[str, DatapointSpec] = {}
        self.nodes: dict[str, dict] = {}
        self.roles: dict[str, tuple] = {}
        self.unsupported: list[Unsupported] = []
        self.node_changes: dict[str, list[_Change]] = {}  # targeted node id -> changes (top-level rule only)
        self.seen_ids: set[str] = set()
        self.relation_targets: dict[str, str] = {}  # `id`s of the rule's expression nodes that were converted
        self.notes: list[str] = []  # readings the document makes that a reader of its result must know
        # explanation only (never part of the document): the terms and comparisons of each leaf, by node key
        self._terms: list[Term] | None = None
        self._cmps: list[Comparison] | None = None
        self.explains: dict[str, tuple[tuple[Term, ...], tuple[Comparison, ...]]] = {}

    # ── nodes ─────────────────────────────────────────────────────────────────────────────────────────────────────────
    def _add(self, node: dict, role: str, pointer: str | None, src=(), expression: str | None = None,
             review: str | None = None) -> str:
        if len(self.nodes) >= self.limits.max_nodes:
            raise _Unsupported(pointer or self.base, "limit", f"the document would have more than {self.limits.max_nodes} nodes")
        key = str(len(self.nodes) + 1)
        self.nodes[key] = node
        self.roles[key] = (role, pointer, tuple(src), expression, review)
        return key

    def operator(self, op: str, children: list[str], label: str, role: str, pointer: str | None, src=()) -> str:
        if not children:
            raise _Unsupported(pointer or self.base, op, "an operator without operands")
        return self._add({"label": label[:200] or role, "operator": op, "children": children}, role, pointer, src)

    def leaf(self, expr: object, label: str, role: str, pointer: str, src=(), review: str | None = None) -> str:
        text = X.check_leaf(expr, self._declared())
        if len(text) > self.limits.max_leaf_chars:
            raise _Unsupported(pointer, "limit", f"a condition of {len(text)} characters exceeds {self.limits.max_leaf_chars}")
        node = {"label": label[:200] or role, "capabilities": [{"id": "ruml:query", "payload": {"expression": text}}]}
        return self._add(node, role, pointer, src, text, review)

    def const(self, value: bool, label: str, role: str, pointer: str) -> str:
        return self.leaf(X.Bool(value), label, role, pointer)

    def _declared(self) -> dict[str, set[str] | None]:
        return {dp.id: (set(dp.fields) if dp.kind == "collection" else None) for dp in self.datapoints.values()}

    def _register(self, spec: DatapointSpec, pointer: str) -> DatapointSpec:
        existing = self.datapoints.get(spec.id)
        if existing:
            if existing.identity() != spec.identity():
                raise _Unsupported(pointer, "name collision", f"{spec.id} would stand for two different values")
            return existing
        if len(self.datapoints) >= self.limits.max_datapoints:
            raise _Unsupported(pointer, "limit", f"the document would read more than {self.limits.max_datapoints} datapoints")
        self.datapoints[spec.id] = spec
        return spec

    # ── facts and datapoints ──────────────────────────────────────────────────────────────────────────────────────────
    def _fact_decl(self, owner: str | None, prop: str, pointer: str) -> tuple[str, dict | None, str | None]:
        """(declared fact name, declaration, derived-by) for `prop` of `owner` or a supertype."""
        for entity in lineage(self.entities, owner) or ([owner] if owner else []):
            name = f"{entity}.{prop}"
            if name in self.derived:
                return name, None, self.derived[name]
            if isinstance(self.facts.get(name), dict):
                return name, self.facts[name], None
        raise _Unsupported(pointer, "undeclared fact", f"no declared fact {prop!r} for {owner!r} or its supertypes")

    def _scalar_spec(self, dp_id: str, name: str, decl: dict, pointer: str, via=()) -> DatapointSpec:
        kind = decl.get("type")
        label = decl.get("label") or name
        if kind == "quantity":
            try:
                res = resolution_for(decl["unit"], self.policy)
            except RefusedValue as exc:
                raise _Unsupported(pointer, "unit", f"{name}: {exc}") from exc
            return DatapointSpec(dp_id, name, "quantity", label, res, decl["unit"], via=via)
        if kind in ("number", "integer"):
            return DatapointSpec(dp_id, name, "number", label, self.policy[DIMENSIONLESS], "1", via=via)
        if kind == "boolean":
            return DatapointSpec(dp_id, name, "boolean", label, via=via)
        if kind == "date":
            return DatapointSpec(dp_id, name, "date", label, DATE, "date", via=via)
        if kind in ("text", "enum"):
            values = tuple(decl["values"]) if kind == "enum" else None
            if values and not all(isinstance(v, str) for v in values):
                raise _Unsupported(pointer, "numeric enum", f"{name}: enum values that are not texts")
            return DatapointSpec(dp_id, name, "text", label, values=values, via=via)
        raise _Unsupported(pointer, f"fact type {kind}", f"{name}: facts of type {kind!r} are not supported yet")

    def _owner_check(self, owner: str, ctx: _Ctx, fact: str, pointer: str) -> None:
        if ctx.subject and owner not in lineage(self.entities, ctx.subject):
            raise _Unsupported(pointer, "fact of another object", f"{fact!r} is not a fact of {ctx.subject!r} or a supertype")

    def relation_chain(self, path: str, ctx: _Ctx, pointer: str) -> tuple[tuple[str, ...], str]:
        """`entity.rel1.rel2` -> (relation fact names, entity reached)."""
        segs = path.split(".")
        if len(segs) < 2:
            raise _Unsupported(pointer, "relation path", f"{path!r} is not a relation path")
        owner = segs[0]
        self._owner_check(owner, ctx, path, pointer)
        chain = []
        for seg in segs[1:]:
            name, decl, derived = self._fact_decl(owner, seg, pointer)
            if derived or not decl or decl.get("type") != "relation" or not decl.get("items"):
                raise _Unsupported(pointer, "relation path", f"{name} is not a relation")
            chain.append(name)
            owner = decl["items"]
            self.relation_targets[name] = owner
        return tuple(chain), owner

    def _resolve_fact(self, fact: str, ctx: _Ctx, pointer: str) -> tuple[str, dict | None, str | None, _Ctx]:
        """A fact path `entity.prop` or `entity.rel....prop` -> (name, declaration, derived-by, context it is read in)."""
        segs = fact.split(".")
        if len(segs) < 2:
            raise _Unsupported(pointer, "fact path", f"{fact!r}: a fact is `entity.property`")
        if len(segs) > 2:
            chain, owner = self.relation_chain(".".join(segs[:-1]), ctx, pointer)
            ctx = _Ctx(owner, ctx.via + chain, ctx.stack)
        else:
            owner = segs[0]
            if ctx.subject and owner not in lineage(self.entities, ctx.subject):
                ctx = self._whole_ctx(owner, ctx, fact, pointer)
        name, decl, derived = self._fact_decl(owner, segs[-1], pointer)
        return name, decl, derived, ctx

    def facts_decl(self, name: str) -> dict:
        return (self.rs.get("facts") or {}).get(name) or {}

    def _whole_ctx(self, owner: str, ctx: _Ctx, fact: str, pointer: str) -> _Ctx:
        """The context a fact of ANOTHER entity is read in when the rule names it without a path. Through the single
        relation of the subject to that object (`maschine.montageanleitung` for `montageanleitung.beigefuegt`): the one
        related object. Else the whole a part belongs to (Rule JSON 3.0 `fact_of_whole`): a rule about a smoke section
        reads a fact of its corridor, the one object whose collection holds the part; the binding finds it (unknown
        when no such object is recorded, refused when several hold the part). Neither unique: refused, which object
        is meant is not decided here."""
        found = implied_link(self.rs, ctx.subject, owner)
        if found is None:
            several = object_links(self.rs, ctx.subject, owner) or whole_links(self.rs, ctx.subject, owner)
            raise _Unsupported(pointer, "fact of another object", f"{fact!r} is not a fact of {ctx.subject!r} or a supertype"
                               + (f", and {len(several)} relations or collections lead to {owner!r} ({', '.join(several)})"
                                  if several else ""))
        kind, link = found
        if kind == "object":  # the one related object, as if the rule had written `subject.relation.property`
            self.relation_targets[link] = self.facts_decl(link)["items"]
            return _Ctx(owner, ctx.via + (link,), ctx.stack)
        step = WHOLE + link
        self.relation_targets[step] = link.split(".", 1)[0]
        return _Ctx(owner, ctx.via + (step,), ctx.stack)

    def scalar(self, fact: str, ctx: _Ctx, pointer: str) -> DatapointSpec | tuple[str, _Ctx]:
        """The datapoint of a scalar fact, or ("derived", ctx) for a fact a definition rule defines."""
        name, decl, derived, ctx = self._resolve_fact(fact, ctx, pointer)
        if derived:
            return (name, ctx)  # type: ignore[return-value]
        assert decl is not None
        if decl.get("type") in ("collection", "relation"):
            raise _Unsupported(pointer, f"{decl.get('type')} as value", f"{name} is a {decl.get('type')}, not a value")
        spec = self._scalar_spec(via_prefix(ctx.via) + datapoint_id(name), name, decl, pointer, ctx.via)
        return self._register(spec, pointer)

    def collection(self, fact: str, ctx: _Ctx, pointer: str) -> DatapointSpec:
        """The datapoint of the set an aggregate ranges over: a collection fact, or a relation fact, which Rule JSON 3.0
        reads as a collection of at most one object (rule-json-3.md, "Aggregates"). A relation set holds the related
        object, nothing when the relation is known to be absent, and is unknown when it is not recorded; the binding
        refuses a relation with more than one object (`not_unique`), so its cardinality is never guessed."""
        name, decl, derived, ctx = self._resolve_fact(fact, ctx, pointer)
        kind = None if derived or not decl else decl.get("type")
        if kind not in ("collection", "relation") or (kind == "relation" and not isinstance(decl.get("items"), str)):  # type: ignore[union-attr]
            raise _Unsupported(pointer, "aggregate over a non-collection", f"{name} is not a collection or a relation")
        assert decl is not None
        to_one = kind == "relation"
        if to_one:
            self.relation_targets[name] = decl["items"]
        dp_id = via_prefix(ctx.via) + datapoint_id(name)
        flag = f"{dp_id}__recorded"
        spec = self._register(DatapointSpec(dp_id, name, "collection", decl.get("label") or name, item_entity=decl.get("items"),
                                            recorded_flag=flag, max_items=1 if to_one else self.max_items, via=ctx.via,
                                            to_one=to_one), pointer)
        self._register(DatapointSpec(flag, name, "recorded", f"{spec.label}: erfasst (auch leer)", collection=dp_id, via=ctx.via),
                       pointer)
        return spec

    def item_field(self, coll: DatapointSpec, prop: str, pointer: str) -> DatapointSpec:
        name, decl, derived = self._fact_decl(coll.item_entity, prop, pointer)
        if derived or not decl:
            raise _Unsupported(pointer, "derived item fact", f"{name} is derived; not supported for collection items")
        if name in self.realisations:
            raise _Unsupported(pointer, "realised item fact", f"{name} is realised as {self.realisations[name].kind}; "
                                                              "not supported for collection items")
        fid = datapoint_id(prop)
        existing = coll.fields.get(fid)
        if existing:
            if existing.fact != name:
                raise _Unsupported(pointer, "name collision", f"{name} and {existing.fact} map to the same field id")
            return existing
        spec = self._scalar_spec(fid, name, decl, pointer)
        coll.fields[fid] = spec
        return spec

    def _boolean_dp(self, ctx: _Ctx, source: str, key: str, label: str, pointer: str, state: str | None = None) -> DatapointSpec:
        short = {"evidence": "ev_", "evidence_state": "ev_", "action": "act_", "relation": "", "entity": "is_"}[source]
        dp_id = via_prefix(ctx.via) + short + datapoint_id(key)[:48]
        if state is not None:
            dp_id += "__st_" + datapoint_id(state)[:40]
        if source == "relation":
            dp_id = via_prefix(ctx.via) + "present"
        return self._register(DatapointSpec(dp_id, None, "boolean", label[:120], via=ctx.via, source=source, ref=key, state=state),
                              pointer)

    # ── values ────────────────────────────────────────────────────────────────────────────────────────────────────────
    def _number(self, f: Fraction, res: Resolution, pointer: str) -> _Val:
        if abs(f.numerator) > SAFE_INTEGER or f.denominator > SAFE_INTEGER:
            raise _Unsupported(pointer, "number bound", f"{f} exceeds the safe bound")
        return _Val(X.Num(f.numerator), "number", res, abs(f.numerator), f.denominator)

    def value(self, x: object, pointer: str, ctx: _Ctx, env: dict) -> _Val:
        v = self._value(x, pointer, ctx, env)
        plain_number = isinstance(x, (int, float)) and not isinstance(x, bool)
        if self._terms is not None and not env and (isinstance(x, dict) or plain_number) and v.kind in ("number", "text") \
                and not v.choices:
            self._terms.append(self._term(x, pointer, v))
        return v

    def _term(self, x: object, pointer: str, v: _Val) -> Term:
        label = _describe(x)
        if isinstance(v.expr, X.Num):
            return Term(pointer, label, v.kind, None, v.den, v.resolution, Fraction(v.expr.value, v.den))
        if isinstance(v.expr, X.Str):
            return Term(pointer, label, v.kind, constant=v.expr.value)
        tests = tuple(v.guards) + tuple(X.Exists(X.Ref(r)) for r in sorted(_scalar_refs(v.expr)))
        try:
            text: str | None = X.check_leaf(X.Cond(X.And(tests) if tests else X.Bool(True), v.expr, X.Null()), self._declared())
        except Exception:  # noqa: BLE001 - a term that cannot be asked safely is simply not explained
            text = None
        return Term(pointer, label, v.kind, text, v.den, v.resolution)

    def _value(self, x: object, pointer: str, ctx: _Ctx, env: dict) -> _Val:
        if isinstance(x, _Bound):
            return self.value(x.expr, x.pointer, x.ctx, env)
        if isinstance(x, bool):
            return _Val(X.Bool(x), "boolean")
        if isinstance(x, str):
            return _Val(X.Str(x), "text")
        if isinstance(x, (int, float)):
            return self._number(exact_number(x), self.policy[DIMENSIONLESS], pointer)
        if not isinstance(x, dict):
            raise _Unsupported(pointer, type(x).__name__, "unsupported value")
        if "value" in x and "unit" in x:
            try:
                res = resolution_for(x["unit"], self.policy)
                steps = to_fraction_steps(x["value"], x["unit"], res)
            except RefusedValue as exc:
                raise _Unsupported(pointer, "quantity", f"{x['value']} {x['unit']}: {exc}") from exc
            return self._number(steps, res, pointer)
        if "date" in x and not x.keys() - {"date", "src"}:
            return self._number(Fraction(_day_number(x["date"], pointer)), DATE, pointer)
        if "duration" in x and not x.keys() - {"duration", "src"}:
            return self._number(Fraction(_duration_days(x["duration"], pointer)), DAYS, pointer)
        if "fact" in x:
            return self.fact_value(x["fact"], pointer, ctx, env)
        if "lookup" in x:
            return self.lookup(x, pointer, ctx, env)
        op = x.get("op")
        args = x.get("args", [])
        if "over" in x and op in ("count", "sum", "min", "max"):
            return self.aggregate(x, pointer, ctx, env)
        if op in ("+", "-"):
            vals = [self.value(a, f"{pointer}/args/{i}", ctx, env) for i, a in enumerate(args)]
            return self._sum(op, vals, pointer)
        if op == "*":
            return self._product([self.value(a, f"{pointer}/args/{i}", ctx, env) for i, a in enumerate(args)], pointer)
        if op == "/":
            a, b = (self.value(v, f"{pointer}/args/{i}", ctx, env) for i, v in enumerate(args))
            return self._quotient(a, b, pointer)
        if op in ("min", "max"):
            vals = [self.value(a, f"{pointer}/args/{i}", ctx, env) for i, a in enumerate(args)]
            return self._extreme(op, vals, pointer)
        if op == "abs":
            v = self.value(args[0], f"{pointer}/args/0", ctx, env)
            self._numeric([v], pointer, "abs")
            neg = X.Arith("-", (X.Num(0), v.expr))
            return replace(v, expr=X.Cond(X.Cmp(">=", v.expr, X.Num(0)), v.expr, neg))
        if op in ("and", "or", "not") or op in LIFT_TEST_OPS:
            # a condition used as a value where no three-valued subtree can be built (an operand of `in`, or the
            # definition of a boolean fact read inside a two-valued test): evaluated strictly in the leaf, whose guard
            # makes it unknown when any value it reads is unknown. Sound; Kleene would sometimes decide (`a or b` with a
            # true and b unknown). In condition position the same definition is expanded as a Kleene subtree instead
            # (`condition`), and `==` / `!=` of two conditions becomes a Kleene equivalence (`equivalence`).
            read: list[_Val] = []
            body = self.predicate(x, pointer, ctx, env, read)
            if any(v.choices for v in read):
                raise _Unsupported(pointer, op, "a lookup inside a condition used as a value")
            return _Val(body, "boolean", guards=_merge(read))
        if "cases" in x:
            raise _Unsupported(pointer, "cases", "a `cases` value inside an aggregate, a lookup, an item predicate or a "
                                                 "two-valued test: its first-matching-case selection cannot be kept exact there")
        raise _Unsupported(pointer, _construct(x), f"value construct {_construct(x)!r} is not supported yet")

    @staticmethod
    def _numeric(vals: list[_Val], pointer: str, op: str) -> None:
        if any(v.kind != "number" for v in vals):
            raise _Unsupported(pointer, op, "arithmetic on values that are not numbers")
        if any(v.choices for v in vals):
            raise _Unsupported(pointer, op, "arithmetic on a lookup (only direct comparisons with a lookup are supported)")

    @staticmethod
    def _scaled(v: _Val, m: int) -> tuple[object, int]:
        return (v.expr if m == 1 else X.Arith("*", (X.Num(m), v.expr))), v.bound * m

    def _check_bound(self, bound: int, pointer: str, op: str) -> None:
        if bound > SAFE_INTEGER:
            raise _Unsupported(pointer, op, "an intermediate value may exceed 2^53 - 1 (not exact in JSONata)")

    def _sum(self, op: str, vals: list[_Val], pointer: str) -> _Val:
        self._numeric(vals, pointer, op)
        result = vals[0].resolution
        if any(v.resolution in (DATE, DAYS) for v in vals):
            result = self._date_arithmetic(op, vals, pointer)
        elif any(v.resolution != vals[0].resolution for v in vals):
            raise _Unsupported(pointer, op, "sum or difference of different dimensions")
        den = math.lcm(*(v.den for v in vals))
        parts = [self._scaled(v, den // v.den) for v in vals]
        bound = sum(b for _, b in parts)
        self._check_bound(bound, pointer, op)
        return _Val(X.Arith(op, tuple(e for e, _ in parts)), "number", result, bound, den, _merge(vals))

    @staticmethod
    def _date_arithmetic(op: str, vals: list[_Val], pointer: str) -> Resolution:
        """date + days, date - days -> date; date - date -> days; days +- days -> days. Day counts are exact integers."""
        kinds = [v.resolution for v in vals]
        if len(vals) == 2 and kinds == [DATE, DATE] and op == "-":
            return DAYS
        if len(vals) == 2 and kinds[0] == DATE and kinds[1] == DAYS:
            return DATE
        if len(vals) == 2 and op == "+" and kinds == [DAYS, DATE]:
            return DATE
        if all(k == DAYS for k in kinds):
            return DAYS
        raise _Unsupported(pointer, op, "date arithmetic other than date ± days or date - date")

    @staticmethod
    def _constant(v: _Val) -> Fraction | None:
        return Fraction(v.expr.value, v.den) if isinstance(v.expr, X.Num) else None

    def _product(self, vals: list[_Val], pointer: str) -> _Val:
        self._numeric(vals, pointer, "*")
        dimless = self.policy[DIMENSIONLESS]
        constants = [v for v in vals if self._constant(v) is not None and v.resolution == dimless]
        others = [v for v in vals if v not in constants]
        if len(others) > 1:
            raise _Unsupported(pointer, "*", "product of two measured values (scale of the result) is not supported yet")
        factor = Fraction(1)
        for c in constants:
            factor *= self._constant(c)  # type: ignore[operator]
        if not others:
            return self._number(factor, dimless, pointer)
        base = others[0]
        num, den = factor.numerator, factor.denominator
        bound = abs(num) * base.bound
        self._check_bound(bound, pointer, "*")
        self._check_bound(base.den * den, pointer, "*")
        expr = base.expr if num == 1 else X.Arith("*", (X.Num(num), base.expr))
        return _Val(expr, "number", base.resolution, bound, base.den * den, base.guards)

    def _quotient(self, a: _Val, b: _Val, pointer: str) -> _Val:
        self._numeric([a, b], pointer, "/")
        c = self._constant(b)
        if c is None or b.resolution != self.policy[DIMENSIONLESS]:
            raise _Unsupported(pointer, "/", "division by a measured value (unknown divisor, scale) is not supported yet")
        if c == 0:
            raise _Unsupported(pointer, "/", "division by zero")
        return self._product([a, self._number(1 / c, self.policy[DIMENSIONLESS], pointer)], pointer)

    def _extreme(self, op: str, vals: list[_Val], pointer: str) -> _Val:
        self._numeric(vals, pointer, op)
        if len(vals) < 2 or any(v.resolution != vals[0].resolution for v in vals):
            raise _Unsupported(pointer, op, f"{op} of fewer than two values or of different dimensions")
        den = math.lcm(*(v.den for v in vals))
        parts = [self._scaled(v, den // v.den) for v in vals]
        self._check_bound(max(b for _, b in parts), pointer, op)
        expr, bound = parts[0]
        for e, b in parts[1:]:
            better = ">=" if op == "max" else "<="
            expr, bound = X.Cond(X.Cmp(better, expr, e), expr, e), max(bound, b)
        return _Val(expr, "number", vals[0].resolution, bound, den, _merge(vals))

    def fact_value(self, fact: str, pointer: str, ctx: _Ctx, env: dict) -> _Val:
        if fact.startswith("$"):
            var, _, prop = fact.partition(".")
            if var not in env or not prop or "." in prop:
                raise _Unsupported(pointer, "variable", f"{fact!r} is not a field of a bound item")
            spec = self.item_field(env[var], prop, pointer)
            ref: object = X.Field(spec.id)
        else:
            if env:
                raise _Unsupported(pointer, "outer fact in item predicate", f"{fact!r} inside an aggregate (needs the item's context)")
            name, decl, derived, rctx = self._resolve_fact(fact, ctx, pointer)
            if not derived and name in self.realisations:
                assert decl is not None
                return self.realised_value(name, decl, self.realisations[name], rctx, pointer)
            found = self.scalar(fact, ctx, pointer)
            if isinstance(found, tuple):
                return self.derived_value(found[0], found[1], pointer)
            spec = found
            ref = X.Ref(spec.id)
        if spec.kind in ("quantity", "number", "date"):
            assert spec.resolution is not None
            return _Val(ref, "number", spec.resolution, spec.resolution.max_abs_steps)
        return _Val(ref, spec.kind)

    def realised_value(self, name: str, decl: dict, real: Realisation, ctx: _Ctx, pointer: str) -> _Val:
        """The value of a fact the twin provides in another form (see `Realisation`), computed in the engine."""
        base = via_prefix(ctx.via) + datapoint_id(name)
        kind = decl.get("type")
        self.realised[name] = real.kind
        if real.kind == "difference":
            if kind not in ("quantity", "number", "integer"):
                raise _Unsupported(pointer, "difference", f"{name} is a {kind}, not a number")
            a = self._register(replace(self._scalar_spec(base + "__minuend", name, decl, pointer, ctx.via), part="minuend"), pointer)
            b = self._register(replace(self._scalar_spec(base + "__subtrahend", name, decl, pointer, ctx.via), part="subtrahend"), pointer)
            assert a.resolution is not None
            bound = 2 * a.resolution.max_abs_steps
            self._check_bound(bound, pointer, "difference")
            return _Val(X.Arith("-", (X.Ref(a.id), X.Ref(b.id))), "number", a.resolution, bound)
        if real.kind == "nonEmpty":
            if kind != "boolean":
                raise _Unsupported(pointer, "nonEmpty", f"{name} is a {kind}, not a boolean")
            coll = self._realised_collection(base + "__items", name, decl, "items", ctx, pointer)
            assert coll.recorded_flag is not None
            count = X.Count(X.Filter(X.Ref(coll.id), X.Bool(True)))
            return _Val(X.Cmp(">", count, X.Num(0)), "boolean", guards=(X.Recorded(coll.recorded_flag, coll.id),))
        if real.kind == "series":
            if kind not in ("quantity", "number", "integer", "date"):
                raise _Unsupported(pointer, "series", f"{name} is a {kind}; a measurement series holds numbers or dates")
            coll = self._realised_collection(base + "__series", name, decl, "series", ctx, pointer)
            fid = "m__" + datapoint_id(name)[:60]
            spec = coll.fields.get(fid) or self._scalar_spec(fid, name, decl, pointer)
            coll.fields[fid] = spec
            self.series_fields[fid] = coll.id
            assert spec.resolution is not None
            return _Val(X.Field(fid), "number", spec.resolution, spec.resolution.max_abs_steps)
        if real.kind == "calendarSpan":
            raise _Unsupported(pointer, "calendarSpan", f"{name} is a span between two dates in calendar units: it can only be "
                                                        "compared directly with a whole number of calendar months or years")
        raise _Unsupported(pointer, real.kind, f"{name} is realised as {real.kind}; it can only be used as a condition")

    def calendar_comparison(self, x: dict, pointer: str, ctx: _Ctx) -> object | None:
        """`span op n a` (or `n a op span`) for a fact realised as `calendarSpan`, else None. See `Realisation`."""
        args = x.get("args")
        if x.get("op") not in self.COMPARE or not isinstance(args, list) or len(args) != 2:
            return None
        flips = {"<": ">", "<=": ">=", ">": "<", ">=": "<=", "==": "==", "!=": "!="}
        for i, (a, b) in enumerate((args, args[::-1])):
            if not (isinstance(a, dict) and isinstance(a.get("fact"), str) and not a["fact"].startswith("$")):
                continue
            name, decl, derived, rctx = self._resolve_fact(a["fact"], ctx, pointer)
            real = self.realisations.get(name)
            if derived or real is None or real.kind != "calendarSpan":
                continue
            op = x["op"] if i == 0 else flips[x["op"]]
            months = self._calendar_months(b, f"{pointer}/args/{1 - i}")
            return self._calendar_leaf(name, decl or {}, rctx, op, months, pointer)
        return None

    def _calendar_months(self, b: object, pointer: str) -> int:
        if not (isinstance(b, dict) and set(b) - {"src"} == {"value", "unit"}):
            raise _Unsupported(pointer, "calendarSpan", "a calendar span can only be compared with a constant (value and unit)")
        try:
            unit = units.parse(b["unit"])
        except Exception as exc:
            raise _Unsupported(pointer, "calendarSpan", f"unit {b['unit']!r}: {exc}") from exc
        if unit.dim != (("calendar", 1),):
            raise _Unsupported(pointer, "calendarSpan", f"{b['unit']!r} is not a calendar unit: a span in calendar units is "
                                                        "never compared with a fixed length of time")
        months = exact_number(b["value"]) * unit.factor
        if months.denominator != 1 or abs(months) > 10**6:
            raise _Unsupported(pointer, "calendarSpan", f"{b['value']} {b['unit']} is not a whole number of calendar months")
        return int(months)

    def _calendar_leaf(self, name: str, decl: dict, ctx: _Ctx, op: str, months: int, pointer: str) -> object:
        self.realised[name] = "calendarSpan"
        base = via_prefix(ctx.via) + datapoint_id(name)
        label = decl.get("label") or name
        refs = {}
        for part in CALENDAR_PARTS:
            kind = "boolean" if part == "end:last" else "number"
            spec = DatapointSpec(f"{base}__{part.replace(':', '_')}", name, kind, f"{label} ({part})",
                                 None if kind == "boolean" else self.policy[DIMENSIONLESS], None if kind == "boolean" else "1",
                                 via=ctx.via, part=part)
            refs[part] = X.Ref(self._register(spec, pointer).id)
        target = X.Arith("+", (refs["start:month"], X.Num(months)))
        later = X.Cmp(">", refs["end:month"], target)
        same = X.Cmp("=", refs["end:month"], target)
        ge = X.Or((later, X.And((same, X.Or((X.Cmp(">=", refs["end:day"], refs["start:day"]),
                                              X.Cmp("=", refs["end:last"], X.Bool(True))))))))
        gt = X.Or((later, X.And((same, X.Cmp(">", refs["end:day"], refs["start:day"])))))
        t, f = X.Bool(True), X.Bool(False)
        body = {">=": ge, ">": gt, "<": X.Cond(ge, f, t), "<=": X.Cond(gt, f, t),
                "==": X.Cond(gt, f, X.Cond(ge, t, f)), "!=": X.Cond(gt, t, X.Cond(ge, f, t))}[op]
        return X.Cond(X.And(tuple(X.Exists(r) for r in refs.values())), body, X.Null())

    def _realised_collection(self, dp_id: str, name: str, decl: dict, part: str, ctx: _Ctx, pointer: str) -> DatapointSpec:
        flag = f"{dp_id}__recorded"
        label = (decl.get("label") or name) + (" (Messreihe)" if part == "series" else " (Liste)")
        spec = self._register(DatapointSpec(dp_id, name, "collection", label, recorded_flag=flag, max_items=self.max_items,
                                            via=ctx.via, part=part), pointer)
        self._register(DatapointSpec(flag, name, "recorded", f"{label}: erfasst (auch leer)", collection=dp_id, via=ctx.via,
                                     part=part), pointer)
        return spec

    def all_of(self, name: str, real: Realisation, ctx: _Ctx, pointer: str, role: str, label: str, src) -> str:
        """A boolean fact realised as the Kleene AND of recorded booleans: an AND node over one guarded leaf each."""
        self.realised[name] = real.kind
        decl = self.facts.get(name) or {}
        base = via_prefix(ctx.via) + datapoint_id(name)
        leaves = []
        for i in range(real.operands):
            dp = self._register(DatapointSpec(f"{base}__op{i + 1}", name, "boolean", f"{decl.get('label') or name} ({i + 1})",
                                              via=ctx.via, part=f"operand:{i}"), pointer)
            r = X.Ref(dp.id)
            leaves.append(self.leaf(X.Cond(X.Exists(r), X.Cmp("=", r, X.Bool(True)), X.Null()), f"{dp.label}", "part", pointer, src))
        return self.operator("AND", leaves, label, role, pointer, src)

    def derived_value(self, name: str, ctx: _Ctx, pointer: str) -> _Val:
        key = f"def:{name}"
        if key in ctx.stack:
            raise _Unsupported(pointer, "cycle", f"the definition of {name} refers to itself")
        definition = self.rules.get(self.derived[name], {})
        means = definition.get("means")
        if means is None:
            raise _Unsupported(pointer, "derived fact", f"{name} has no `means`")
        index = self.rule_index.get(self.derived[name])
        return self.value(means, f"/rules/{index}/means", _Ctx(ctx.subject, ctx.via, ctx.stack + (key,)), {})

    def lookup(self, x: dict, pointer: str, ctx: _Ctx, env: dict) -> _Val:
        keys = x["lookup"]
        if isinstance(keys, list):
            raise _Unsupported(pointer, "lookup", "a lookup with several keys is not supported yet")
        key = self.value(keys, f"{pointer}/lookup", ctx, env)
        table = x.get("table")
        if not isinstance(table, dict) or not table:
            raise _Unsupported(pointer, "lookup", "a lookup without rows")
        if key.kind == "number" and (key.resolution != self.policy[DIMENSIONLESS] or key.den != 1):
            raise _Unsupported(pointer, "lookup", "a lookup keyed by a measured value")
        if key.kind not in ("text", "number") or key.choices:
            raise _Unsupported(pointer, "lookup", f"a lookup keyed by a {key.kind}")
        choices = []
        for row_key, row in sorted(table.items()):
            if isinstance(row, dict):
                raise _Unsupported(pointer, "lookup", "a nested (multi-key) table")
            if key.kind == "number":
                if not re.fullmatch(r"-?\d+", row_key):
                    raise _Unsupported(pointer, "lookup", f"row key {row_key!r} is not a whole number")
                test = X.Cmp("=", key.expr, X.Num(int(row_key)))
            else:
                test = X.Cmp("=", key.expr, X.Str(row_key))
            v = self.value({"value": row, "unit": x["unit"]} if x.get("unit") else row, f"{pointer}/table/{row_key}", ctx, env)
            choices.append((test, v))
        kinds = {(v.kind, v.resolution) for _, v in choices}
        if len(kinds) != 1:
            raise _Unsupported(pointer, "lookup", "rows of different kinds or dimensions")
        first = choices[0][1]
        return _Val(first.expr, first.kind, first.resolution, max(v.bound for _, v in choices), first.den,
                    key.guards, tuple(choices))

    def aggregate(self, x: dict, pointer: str, ctx: _Ctx, env: dict) -> _Val:
        if env:
            raise _Unsupported(pointer, "nested aggregate", "an aggregate inside an item predicate")
        op = x["op"]
        coll = self.collection(x["over"], ctx, pointer)
        var, args = x.get("as"), x.get("args", [])
        assert coll.recorded_flag is not None
        src = X.Ref(coll.id)
        recorded = X.Recorded(coll.recorded_flag, coll.id)
        dimless = self.policy[DIMENSIONLESS]
        if op == "count":
            if not args or args[0] is True:
                return _Val(X.Count(X.Filter(src, X.Bool(True))), "number", dimless, coll.max_items or 0, 1, (recorded,))
            if not isinstance(var, str) or len(args) != 1:
                raise _Unsupported(pointer, op, "count without `as` or with more than one argument")
            t, f = self.tf(args[0], f"{pointer}/args/0", {var: coll})
            decided = X.Cmp("=", X.Count(X.Filter(src, X.Not(X.Or((t, f))))), X.Num(0))
            return _Val(X.Count(X.Filter(src, t)), "number", dimless, coll.max_items or 0, 1, (recorded, decided))
        if not isinstance(var, str) or len(args) != 1:
            raise _Unsupported(pointer, op, "aggregate without `as` or with more than one argument")
        item = self.value(args[0], f"{pointer}/args/0", ctx, {var: coll})
        self._numeric([item], pointer, op)
        if item.guards or _has(item.expr, (X.Ref, X.AggFn)):
            raise _Unsupported(pointer, op, "an item expression that reads more than the item's own fields")
        used = tuple(sorted(_fields(item.expr)))
        if not used:
            raise _Unsupported(pointer, op, "an item expression that uses no field of the item")
        bound = item.bound * (coll.max_items or 0) if op == "sum" else item.bound
        if op == "sum" and bound > SAFE_INTEGER and isinstance(item.expr, X.Field) and item.den == 1:
            # The largest permitted values on the largest permitted list would leave the exact range, the values a twin
            # records do not: the total of one field is checked where the items are read (`exact_totals`), which
            # refuses the list instead of summing beyond 2^53 - 1. Every partial sum the engine forms is then exact.
            coll.exact_totals.add(item.expr.name)
            bound = SAFE_INTEGER
        self._check_bound(bound, pointer, op)
        guards = (recorded, X.NonEmpty(src), X.ItemsHave(src, used))
        return _Val(X.AggFn(op, src, item.expr), "number", item.resolution, bound, item.den, guards)

    # ── two-valued predicates (inside a guarded leaf) and three-valued item predicates ──────────────────────────────
    COMPARE = {"==": "=", "!=": "!=", "<": "<", "<=": "<=", ">": ">", ">=": ">="}

    def compare(self, op: str, a: _Val, b: _Val, pointer: str) -> object:
        if a.choices and b.choices:
            raise _Unsupported(pointer, op, "a comparison of two lookups")
        if a.choices or b.choices:
            chosen = a if a.choices else b
            body: object = X.Null()
            for test, v in reversed(chosen.choices or ()):
                left, right = (v, b) if a.choices else (a, v)
                body = X.Cond(test, self.compare(op, left, right, pointer), body)
            return body
        if a.kind != b.kind:
            raise _Unsupported(pointer, op, f"comparison of {a.kind} with {b.kind}")
        if a.kind == "number":
            if a.resolution != b.resolution:
                raise _Unsupported(pointer, op, "comparison across dimensions")
            den = math.lcm(a.den, b.den)
            (ea, ba), (eb, bb) = self._scaled(a, den // a.den), self._scaled(b, den // b.den)
            self._check_bound(max(ba, bb), pointer, op)
            return X.Cmp(self.COMPARE[op], ea, eb)
        if op not in ("==", "!="):
            raise _Unsupported(pointer, op, f"ordering of {a.kind} values")
        return X.Cmp(self.COMPARE[op], a.expr, b.expr)

    def predicate(self, x: object, pointer: str, ctx: _Ctx, env: dict, vals: list) -> object:
        """A two-valued JSONata predicate; every value read is appended to `vals` (for the leaf's guards)."""
        if isinstance(x, _Bound):
            return self.predicate(x.expr, x.pointer, x.ctx, env, vals)
        if isinstance(x, bool):
            return X.Bool(x)
        if not isinstance(x, dict):
            raise _Unsupported(pointer, type(x).__name__, "not a condition")
        if "fact" in x:
            v = self.fact_value(x["fact"], pointer, ctx, env)
            if v.kind != "boolean":
                raise _Unsupported(pointer, "fact", f"{x['fact']} is not a boolean")
            vals.append(v)
            return X.Cmp("=", v.expr, X.Bool(True))
        op = x.get("op")
        args = x.get("args", [])
        if op in ("and", "or"):
            parts = tuple(self.predicate(a, f"{pointer}/args/{i}", ctx, env, vals) for i, a in enumerate(args))
            return X.And(parts) if op == "and" else X.Or(parts)
        if op == "not":
            return X.Not(self.predicate(args[0], f"{pointer}/args/0", ctx, env, vals))
        if op in self.COMPARE:
            a, b = (self.value(v, f"{pointer}/args/{i}", ctx, env) for i, v in enumerate(args))
            vals += [a, b]
            if self._cmps is not None and not env:
                self._cmps.append(Comparison(op, _describe(args[0]), _describe(args[1])))
            return self.compare(op, a, b, pointer)
        if op == "between":
            lo, mid, hi = (self.value(v, f"{pointer}/args/{i}", ctx, env) for i, v in enumerate(args))
            vals += [lo, mid, hi]
            bounds = x.get("bounds")
            if bounds not in ("[]", "[)", "(]", "()"):
                raise _Unsupported(pointer, "between", f"bounds {bounds!r}")
            if mid.choices:
                raise _Unsupported(pointer, "between", "a lookup as the tested value of `between`")
            if self._cmps is not None and not env:
                self._cmps += [Comparison("<=" if bounds[0] == "[" else "<", _describe(args[0]), _describe(args[1])),
                               Comparison("<=" if bounds[1] == "]" else "<", _describe(args[1]), _describe(args[2]))]
            low = self.compare("<=" if bounds[0] == "[" else "<", lo, mid, pointer)
            high = self.compare("<=" if bounds[1] == "]" else "<", mid, hi, pointer)
            if lo.choices or hi.choices:
                raise _Unsupported(pointer, "between", "a lookup as a bound of `between`")
            return X.And((low, high))
        if op in ("in", "not_in"):
            if len(args) != 2 or not isinstance(args[1], list):
                raise _Unsupported(pointer, op, f"`{op}` needs a value and a literal list")
            v = self.value(args[0], f"{pointer}/args/0", ctx, env)
            vals.append(v)
            if self._cmps is not None and not env:
                self._cmps.append(Comparison(op, _describe(args[0]), _describe(args[1])))
            options = [self.value(o, f"{pointer}/args/1/{i}", ctx, env) for i, o in enumerate(args[1])]
            if not options:
                body: object = X.Bool(False)
            else:
                body = X.Or(tuple(self.compare("==", v, o, pointer) for o in options))
            return body if op == "in" else X.Not(body)
        if "cases" in x:
            raise _Unsupported(pointer, "cases", "`cases` inside an item predicate or a two-valued test: each branch needs "
                                                 "its own three-valued condition, which is only built in condition position")
        raise _Unsupported(pointer, _construct(x), f"condition {_construct(x)!r} is not supported yet")

    def tf(self, x: object, pointer: str, env: dict) -> tuple[object, object]:
        """(definitely true, definitely false) of an item predicate, both two-valued and self-guarded: the item's value
        is unknown when neither holds. This is Kleene logic per item, so `all`/`any`/`none` decide exactly as Rule JSON
        3.0 does even when some fields of an item are missing."""
        if isinstance(x, _Bound):
            return self.tf(x.expr, x.pointer, env)
        if isinstance(x, bool):
            return X.Bool(x), X.Bool(not x)
        if not isinstance(x, dict):
            raise _Unsupported(pointer, type(x).__name__, "not a condition")
        op = x.get("op")
        args = x.get("args", [])
        if op in ("and", "or"):
            parts = [self.tf(a, f"{pointer}/args/{i}", env) for i, a in enumerate(args)]
            ts, fs = tuple(p[0] for p in parts), tuple(p[1] for p in parts)
            return (X.And(ts), X.Or(fs)) if op == "and" else (X.Or(ts), X.And(fs))
        if op == "not":
            t, f = self.tf(args[0], f"{pointer}/args/0", env)
            return f, t
        if op == "known":
            v = self.value(args[0], f"{pointer}/args/0", _Ctx(None), env)
            if not isinstance(v.expr, X.Field):
                raise _Unsupported(pointer, "known", "`known` of something that is not an item field")
            return X.Exists(v.expr), X.Not(X.Exists(v.expr))
        vals: list[_Val] = []
        body = self.predicate(x, pointer, _Ctx(None), env, vals)
        if any(v.choices or v.guards for v in vals):
            raise _Unsupported(pointer, _construct(x), "a lookup or aggregate inside an item predicate")
        fields = sorted(_fields(body))
        if _has(body, (X.Ref,)):
            raise _Unsupported(pointer, "outer fact in item predicate", "an item predicate that reads the object's own facts")
        guards = tuple(X.Exists(X.Field(f)) for f in fields)
        return X.And(guards + (body,)), X.And(guards + (X.Not(body),))

    # ── conditions (three-valued, RUML subtrees) ──────────────────────────────────────────────────────────────────────
    def condition(self, x: object, pointer: str, role: str, label: str, ctx: _Ctx, default_src: tuple[str, ...] = ()) -> str:
        """A three-valued condition as a RUML subtree: Kleene operators as RUML operators, atoms as guarded leaves."""
        if isinstance(x, _Bound):
            return self.condition(x.expr, x.pointer, role, label, x.ctx, default_src)
        if isinstance(x, dict) and isinstance(x.get("id"), str) and not ctx.via and not ctx.stack:
            self.seen_ids.add(x["id"])
        if isinstance(x, dict) and x.get("id") in self.node_changes and not ctx.via and not ctx.stack:
            changes = self.node_changes.pop(x["id"])
            try:
                return self._changed_node(x, changes, pointer, role, label, ctx, default_src)
            finally:
                self.node_changes[x["id"]] = changes
        src = self._src(x) or default_src
        if isinstance(x, bool):
            return self.leaf(X.Bool(x), label, role, pointer, src)
        if not isinstance(x, dict):
            raise _Unsupported(pointer, type(x).__name__, "not a condition")
        op = x.get("op")
        if "cases" in x:
            branches, other = self._cases_branches(x, pointer, ctx)
            return self.cases_condition(branches, other, pointer, role, label, src)
        if op in ("and", "or"):
            children = [self.condition(a, f"{pointer}/args/{i}", "part", self._label(a), ctx) for i, a in enumerate(x["args"])]
            return self.operator("AND" if op == "and" else "OR", children, label, role, pointer, src)
        if op == "not":
            child = self.condition(x["args"][0], f"{pointer}/args/0", "part", self._label(x["args"][0]), ctx)
            return self.operator("NOT_AND", [child], label, role, pointer, src)
        if op in ("all", "any", "none") and "over" in x:
            return self.leaf(self.quantifier(x, pointer, ctx), label, role, pointer, src)
        if op == "known":
            return self.leaf(self.known(x, pointer, ctx), label, role, pointer, src)
        if "evidence" in x:
            return self.leaf(self.evidence(x, pointer, ctx), label, role, pointer, src)
        if "action" in x:
            return self.leaf(self.action(x, pointer, ctx), label, role, pointer, src)
        if "judgement" in x or "unresolved" in x:
            kind = "judgement" if "judgement" in x else "unresolved"
            text = str(x.get(kind) if kind == "judgement" else x.get("text") or x.get("unresolved"))
            return self.leaf(X.Null(), f"{kind}: {text}", role, pointer, src, review=f"{kind}: {text}")
        if "rule" in x:
            return self.rule_ref(x, pointer, role, label, ctx, src)
        if "over" in x:
            raise _Unsupported(pointer, _construct(x), f"aggregate {op!r} as a condition")
        if op in LIFT_TEST_OPS and (lifted := self._lift(x, pointer, ctx)) is not None:
            return self.cases_condition(lifted[0], lifted[1], pointer, role, label, src)
        if op in ("==", "!=") and isinstance(x.get("args"), list) and len(x["args"]) == 2 and \
                any(self._compound_boolean(a, ctx, f"{pointer}/args/{i}") for i, a in enumerate(x["args"])):
            return self.equivalence(x, pointer, role, label, ctx, src)
        if self.realisations and (calendar := self.calendar_comparison(x, pointer, ctx)) is not None:
            return self.leaf(calendar, label, role, pointer, src)
        if "fact" in x and isinstance(x["fact"], str) and not x["fact"].startswith("$"):
            name, _, derived, rctx = self._resolve_fact(x["fact"], ctx, pointer)
            real = self.realisations.get(name)
            if real and real.kind == "allOf" and not derived:
                return self.all_of(name, real, rctx, pointer, role, label, src)
            declared = (self.facts.get(name) or {}).get("type") if isinstance(self.facts.get(name), dict) else None
            if derived and declared in (None, "boolean"):
                definition = self._definition(name, rctx, pointer)
                if _is_condition(definition.expr):  # a boolean fact defined by a condition: that condition, in place
                    return self.condition(definition, definition.pointer, role, label, definition.ctx, src)
        vals: list[_Val] = []
        saved = (self._terms, self._cmps)
        self._terms, self._cmps = [], []
        try:
            body = self.predicate(x, pointer, ctx, {}, vals)
        finally:
            terms, cmps = self._terms or [], self._cmps or []
            self._terms, self._cmps = saved
        explain = (tuple(dict.fromkeys(terms)), tuple(dict.fromkeys(cmps)))
        guards = list(_merge(vals))
        refs = sorted(_scalar_refs(body))
        series = sorted({self.series_fields[f] for f in _fields(body) if f in self.series_fields})
        if series:
            key = self.series_leaf(body, series, guards, refs, pointer, role, label, src)
        else:
            tests = tuple(guards) + tuple(X.Exists(X.Ref(r)) for r in refs)
            guard: object = X.And(tests) if tests else X.Bool(True)
            key = self.leaf(X.Cond(guard, body, X.Null()), label, role, pointer, src)
        self.explains[key] = explain
        return key

    def series_leaf(self, body: object, series: list[str], guards: list, refs: list[str], pointer: str, role: str,
                    label: str, src) -> str:
        """A comparison of a measurement series, evaluated per measurement: the leaf is built in its `all` form
        (holds for every measurement) and in its `any` form (holds for some measurement); `_series_modes` chooses the
        form its position in the requirement needs. No measurement, or one without a value that could decide, is unknown."""
        if len(series) > 1:
            raise _Unsupported(pointer, "series", "a condition that compares two measurement series")
        if guards or refs:
            raise _Unsupported(pointer, "series", "a measurement series compared with other recorded values in one condition")
        coll = self.datapoints[series[0]]
        assert coll.recorded_flag is not None
        fields = sorted(_fields(body))
        exists = tuple(X.Exists(X.Field(f)) for f in fields)
        t, f = X.And(exists + (body,)), X.And(exists + (X.Not(body),))
        src_ref, zero = X.Ref(coll.id), X.Num(0)

        def some(pred: object) -> object:
            return X.Cmp(">", X.Count(X.Filter(src_ref, pred)), zero)

        guard = X.And((X.Recorded(coll.recorded_flag, coll.id), X.NonEmpty(src_ref)))
        every = X.Cond(guard, X.Cond(some(f), X.Bool(False), X.Cond(some(X.Not(t)), X.Null(), X.Bool(True))), X.Null())
        exists_one = X.Cond(guard, X.Cond(some(t), X.Bool(True), X.Cond(some(X.Not(f)), X.Null(), X.Bool(False))), X.Null())
        X.check_leaf(exists_one, self._declared())
        key = self.leaf(every, label, role, pointer, src)
        self.series_leaves[key] = (coll.id, exists_one, pointer)
        return key

    # ── cases and definitions in place ────────────────────────────────────────────────────────────────────────────────
    def _definition(self, name: str, ctx: _Ctx, pointer: str) -> _Bound:
        """The `means` of a derived fact, bound to the context the fact is read in (cycle-checked)."""
        key = f"def:{name}"
        if key in ctx.stack:
            raise _Unsupported(pointer, "cycle", f"the definition of {name} refers to itself")
        means = self.rules.get(self.derived[name], {}).get("means")
        if means is None:
            raise _Unsupported(pointer, "derived fact", f"{name} has no `means`")
        index = self.rule_index.get(self.derived[name])
        return _Bound(means, _Ctx(ctx.subject, ctx.via, ctx.stack + (key,)), f"/rules/{index}/means")

    def _cases_branches(self, x: dict, pointer: str, ctx: _Ctx) -> tuple[list[tuple[_Bound, _Bound, tuple]], _Bound | None]:
        cases = x.get("cases")
        if not isinstance(cases, list) or not cases or not all(isinstance(c, dict) and "when" in c and "then" in c for c in cases):
            raise _Unsupported(pointer, "cases", "`cases` needs a non-empty list of cases with `when` and `then`")
        branches = [(_Bound(c["when"], ctx, f"{pointer}/cases/{i}/when"), _Bound(c["then"], ctx, f"{pointer}/cases/{i}/then"),
                     self._src(c) or self._src(x)) for i, c in enumerate(cases)]
        return branches, (_Bound(x["else"], ctx, f"{pointer}/else") if "else" in x else None)

    def _lift(self, x: object, pointer: str, ctx: _Ctx) -> tuple[list[tuple[_Bound, _Bound, tuple]], _Bound | None] | None:
        """The first `cases` reachable from `x` through strict operators (arithmetic, comparisons, a derived fact's
        definition), with `x` rebuilt around each branch: `op(..., cases(W_i -> v_i; else e), ...)` becomes
        `cases(W_i -> op(..., v_i, ...); else op(..., e, ...))`. Exact in Rule JSON 3.0: an unknown operand makes these
        operators unknown, so an undecided selection is unknown on both sides. None when no `cases` is reachable (the
        expression is then converted exactly as before). Aggregates, lookups and item predicates are not entered."""
        if isinstance(x, _Bound):
            return self._lift(x.expr, x.pointer, x.ctx)
        if not isinstance(x, dict):
            return None
        if "cases" in x:
            return self._cases_branches(x, pointer, ctx)
        if isinstance(x.get("fact"), str) and not x["fact"].startswith("$"):
            name, _, derived, rctx = self._resolve_fact(x["fact"], ctx, pointer)
            if not derived:
                return None
            definition = self._definition(name, rctx, pointer)
            return self._lift(definition, definition.pointer, definition.ctx)
        op, args = x.get("op"), x.get("args")
        if "over" in x or not isinstance(args, list) or op not in LIFT_VALUE_OPS + LIFT_TEST_OPS:
            return None
        for i in (0,) if op in ("in", "not_in") else range(len(args)):
            found = self._lift(args[i], f"{pointer}/args/{i}", ctx)
            if found is None:
                continue
            branches, other = found

            def rebuild(v: _Bound, i: int = i) -> _Bound:
                new_args = list(args)
                new_args[i] = v
                return _Bound({**x, "args": new_args}, ctx, pointer)

            return [(w, rebuild(t), s) for w, t, s in branches], (None if other is None else rebuild(other))
        return None

    def cases_condition(self, branches: list[tuple[_Bound, _Bound, tuple]], other: _Bound | None, pointer: str, role: str,
                        label: str, src) -> str:
        """`cases` as a condition: a chain of strict if-then-else (`_if_then`) ending in `else`, or, without `else`, in
        a leaf that is unknown (Rule JSON 3.0: no case holds -> unknown; the rule's notes say so)."""
        if other is not None:
            rest = self.condition(other, other.pointer, "cases-else", "sonst: " + self._label(other.expr), other.ctx)
        else:
            rest = self.leaf(X.Null(), "kein Fall trifft zu, und die Regel nennt keinen anderen Fall: unbekannt", "cases-none",
                             pointer, src)
            note = (f"`cases` at {pointer} has no `else`: where none of its cases holds, the rule gives no result "
                    "(unknown in Rule JSON 3.0), neither a pass nor a failure")
            if note not in self.notes:
                self.notes.append(note)
        for i in range(len(branches) - 1, -1, -1):
            w, t, s = branches[i]
            outer = i == 0
            rest = self._if_then(w, t, rest, i + 1, role if outer else "cases-next-case",
                                 label if outer else f"Fall {i + 1} oder später", pointer, s or src)
        return rest

    def _if_then(self, w: _Bound, t: _Bound, rest: str, n: int, role: str, label: str, pointer: str, src) -> str:
        """Strict if-then-else of three-valued conditions: OR(AND(W, T), AND(NOT W, REST), NOT_OR(W, NOT W)).
        W true -> T; W false -> REST; W unknown -> unknown (the last operand is unknown exactly when W is, and the first
        two are then at most unknown), as Rule JSON 3.0 requires for an undecided earlier case. W is converted four
        times (RUML nodes form a tree), T and REST once, so a chain of n cases has O(n) nodes."""
        def when() -> str:
            return self.condition(w, w.pointer, "cases-when", f"Fall {n}: " + self._label(w.expr), w.ctx)

        def negated(node: str) -> str:
            return self.operator("NOT_AND", [node], f"Fall {n} trifft nicht zu", "cases-when", w.pointer)

        hit = self.operator("AND", [when(), self.condition(t, t.pointer, "cases-then", "dann: " + self._label(t.expr), t.ctx)],
                            f"Fall {n} trifft zu, und seine Folge hält", "cases-branch", w.pointer, src)
        skip = self.operator("AND", [negated(when()), rest], f"Fall {n} trifft nicht zu: nächster Fall", "cases-next", w.pointer)
        undecided = self.operator("NOT_OR", [when(), negated(when())], f"ob Fall {n} zutrifft, ist offen", "cases-undecided",
                                  w.pointer)
        return self.operator("OR", [hit, skip, undecided], label, role, pointer, src)

    def _compound_boolean(self, x: object, ctx: _Ctx, pointer: str) -> bool:
        """Whether a comparison operand is a condition built from other conditions (a test, `and`, `or`, `not`, an
        aggregate test, `cases`, ...) or a boolean fact defined by one. Such an operand has a three-valued result of its
        own; comparing it as a strict value would make an `or` with one true and one unknown operand unknown."""
        if isinstance(x, _Bound):
            return self._compound_boolean(x.expr, x.ctx, x.pointer)
        if _is_condition(x):
            return True
        fact = x.get("fact") if isinstance(x, dict) else None
        if not isinstance(fact, str) or fact.startswith("$"):
            return False
        try:
            name, decl, derived, rctx = self._resolve_fact(fact, ctx, pointer)
            if not derived or (decl or {}).get("type") not in (None, "boolean"):
                return False
            return _is_condition(self._definition(name, rctx, pointer).expr)
        except _Unsupported:
            return False  # the ordinary conversion reports it

    def equivalence(self, x: dict, pointer: str, role: str, label: str, ctx: _Ctx, src) -> str:
        """`==` / `!=` of two conditions, in Kleene logic: A == B is (A and B) or (not A and not B); A != B is
        (A and not B) or (not A and B). Unknown exactly when A or B is unknown, as a strict comparison of the two
        truth values; each operand keeps its own three-valued result (an `or` with a true operand is true)."""
        same = x.get("op") == "=="
        a, b = x["args"]

        def side(e: object, i: int, negate: bool) -> str:
            node = self.condition(e, f"{pointer}/args/{i}", "equivalence-operand", self._label(e), ctx)
            if not negate:
                return node
            return self.operator("NOT_AND", [node], "nicht: " + self._label(e), "equivalence-operand", f"{pointer}/args/{i}")

        first = self.operator("AND", [side(a, 0, False), side(b, 1, not same)],
                              "beide gelten" if same else "nur die erste Seite gilt", "equivalence-case", pointer)
        second = self.operator("AND", [side(a, 0, True), side(b, 1, same)],
                               "beide gelten nicht" if same else "nur die zweite Seite gilt", "equivalence-case", pointer)
        return self.operator("OR", [first, second], label, role, pointer, src)

    def known(self, x: dict, pointer: str, ctx: _Ctx) -> object:
        arg = (x.get("args") or [None])[0]
        if not isinstance(arg, dict) or "fact" not in arg or arg["fact"].startswith("$"):
            raise _Unsupported(pointer, "known", "`known` of something that is not a fact")
        name, decl, derived, rctx = self._resolve_fact(arg["fact"], ctx, pointer)
        if derived or not decl:
            raise _Unsupported(pointer, "known", "`known` of a derived fact")
        if name in self.realisations:
            raise _Unsupported(pointer, "known", f"`known` of {name}, which the twin provides as {self.realisations[name].kind}")
        if decl.get("type") == "collection":
            coll = self.collection(arg["fact"], ctx, pointer)
            assert coll.recorded_flag is not None
            return X.Cond(X.Recorded(coll.recorded_flag, coll.id), X.Bool(True), X.Bool(False))
        if decl.get("type") == "relation":
            raise _Unsupported(pointer, "known", "`known` of a relation")
        found = self.scalar(arg["fact"], ctx, pointer)
        assert isinstance(found, DatapointSpec)
        return X.Cond(X.Exists(X.Ref(found.id)), X.Bool(True), X.Bool(False))

    def evidence(self, x: dict, pointer: str, ctx: _Ctx) -> object:
        if x.get("assess"):
            raise _Unsupported(pointer, "evidence assess", "evidence whose content a person must assess is not supported yet")
        key = str(x.get("id") or x["evidence"])
        present = self._boolean_dp(ctx, "evidence", key, f"Nachweis: {x['evidence']}", pointer)
        p = X.Ref(present.id)
        states = []
        for s in x.get("states") or []:
            dp = self._boolean_dp(ctx, "evidence_state", key, f"{x['evidence']}: {s}", pointer, state=str(s))
            states.append(X.Ref(dp.id))
        if states:
            all_stated = X.And(tuple(c for r in states for c in (X.Exists(r), X.Cmp("=", r, X.Bool(True)))))
            one_missing = X.Or(tuple(X.And((X.Exists(r), X.Cmp("=", r, X.Bool(False)))) for r in states))
            stated: object = X.Cond(all_stated, X.Bool(True), X.Cond(one_missing, X.Bool(False), X.Null()))
        else:
            stated = X.Bool(True)
        return X.Cond(X.And((X.Exists(p),)), X.Cond(X.Cmp("=", p, X.Bool(False)), X.Bool(False), stated), X.Null())

    def is_entity(self, entity: str, ctx: _Ctx, pointer: str) -> str:
        """A leaf: the object is of `entity` (true / false / unknown when it is only classified as a supertype). The
        binding answers from the mapping's class -> entity assignment; the converter only asks."""
        label = (self.entities.get(entity) or {}).get("label") or entity
        dp = self._boolean_dp(ctx, "entity", entity, f"ist {label}", pointer)
        r = X.Ref(dp.id)
        return self.leaf(X.Cond(X.And((X.Exists(r),)), X.Cmp("=", r, X.Bool(True)), X.Null()), f"Objekt ist {label}",
                         "change-when", pointer, ())

    def action(self, x: dict, pointer: str, ctx: _Ctx) -> object:
        timed = [k for k in ("within", "for", "before", "from") if k in x]
        if timed:
            raise _Unsupported(pointer, "action time limit", f"actions with {timed} are not supported yet")
        key = str(x.get("id") or x["action"])
        dp = self._boolean_dp(ctx, "action", key, f"Handlung: {x['action']}", pointer)
        r = X.Ref(dp.id)
        return X.Cond(X.And((X.Exists(r),)), X.Cmp("=", r, X.Bool(True)), X.Null())

    def quantifier(self, x: dict, pointer: str, ctx: _Ctx) -> X.Cond:
        coll = self.collection(x["over"], ctx, pointer)
        var = x.get("as")
        if not isinstance(var, str) or len(x.get("args", [])) != 1:
            raise _Unsupported(pointer, x["op"], "aggregate without `as` or with more than one argument")
        t, f = self.tf(x["args"][0], f"{pointer}/args/0", {var: coll})
        if not _fields(t):
            raise _Unsupported(pointer, x["op"], "item predicate that uses no field of the item")
        src, zero = X.Ref(coll.id), X.Num(0)

        def some(pred):
            return X.Cmp(">", X.Count(X.Filter(src, pred)), zero)

        if x["op"] == "all":
            body = X.Cond(some(f), X.Bool(False), X.Cond(some(X.Not(t)), X.Null(), X.Bool(True)))
        else:
            hit, miss = (X.Bool(True), X.Bool(False)) if x["op"] == "any" else (X.Bool(False), X.Bool(True))
            body = X.Cond(some(t), hit, X.Cond(some(X.Not(f)), X.Null(), miss))
        assert coll.recorded_flag is not None
        return X.Cond(X.Recorded(coll.recorded_flag, coll.id), body, X.Null())

    # ── rule references ───────────────────────────────────────────────────────────────────────────────────────────────
    def rule_ref(self, x: dict, pointer: str, role: str, label: str, ctx: _Ctx, src) -> str:
        target_id, is_ = x.get("rule"), x.get("is")
        target = self.rules.get(target_id) if isinstance(target_id, str) else None
        if not target or target.get("type") != "requirement" or is_ not in ("applicable", "met"):
            raise _Unsupported(pointer, "rule", f"reference to {target_id!r} ({is_!r}) is not a reference to a requirement")
        chain: tuple[str, ...] = ()
        reached = ctx.subject
        if x.get("for"):
            inverse = self._inverse_link(x["for"], ctx, target)
            if inverse:  # the relation is declared on the other rule's object and leads here: read from the other end
                chain, reached = (WHOLE + x["for"],), inverse
                self.relation_targets[chain[0]] = reached
            else:
                chain, reached = self.relation_chain(x["for"], ctx, pointer)
        key = f"rule:{target_id}@{'/'.join(ctx.via + chain)}"
        # Any repetition of a rule on the reference path is refused: through relations it could expand without end
        # (the oracle stops only when it meets the same object again, which a conversion cannot know).
        if target_id == self.rule.get("id") or any(k.startswith(f"rule:{target_id}@") for k in ctx.stack):
            raise _Unsupported(pointer, "recursive rule reference", f"{target_id} is referenced again on its own reference path")
        if sum(k.startswith("rule:") for k in ctx.stack) >= self.limits.max_reference_depth:
            raise _Unsupported(pointer, "limit", f"rule references nested deeper than {self.limits.max_reference_depth}")
        tsubject = target.get("subject")
        new_ctx = _Ctx(reached, ctx.via + chain, ctx.stack + (key,))
        if tsubject and reached and not is_a(self.entities, reached, tsubject):
            if is_a(self.entities, tsubject, reached):
                raise _Unsupported(pointer, "rule", f"the related {reached!r} may or may not be a {tsubject!r}")
            node = self.const(False, f"{target_id} gilt nicht für {reached}", "rule-ref", pointer)
        else:
            tpointer = f"/rules/{self.rule_index[target_id]}"
            if is_ == "applicable":
                node = self.applicability(target, new_ctx, tpointer, f"{target_id} ist anwendbar", role="ref-applicability")
            else:
                node = self._met(target, new_ctx, tpointer)
        if chain:
            present = self._boolean_dp(_Ctx(reached, ctx.via + chain), "relation", x["for"], f"{x['for']} vorhanden", pointer)
            r = X.Ref(present.id)
            p = self.leaf(X.Cond(X.And((X.Exists(r),)), X.Cmp("=", r, X.Bool(True)), X.Null()), f"{x['for']} ist erfasst",
                          "relation", pointer)
            node = self.operator("AND", [p, node], label, role, pointer, src)
        else:
            node = self.operator("AND", [node], label, role, pointer, src)
        return node

    def _inverse_link(self, path: str, ctx: _Ctx, target: dict) -> str | None:
        """The owner of `path` when a rule reference names a relation or collection of the referenced rule's object
        that leads to this rule's subject (Rule JSON 3.0 `rule_of_whole`: "the guard a platform edge requires" names
        `edge.guard` in a rule about the guard). The referenced rule is then read for the one object that refers to the
        subject through it; the binding finds it (unknown when none is recorded or several refer to it)."""
        decl, owner = self.facts_decl(path), path.split(".", 1)[0]
        if (path.count(".") == 1 and decl.get("type") in ("relation", "collection") and ctx.subject
                and not related(self.entities, ctx.subject, owner) and related(self.entities, target.get("subject"), owner)
                and is_a(self.entities, ctx.subject, decl.get("items"))):
            return owner
        return None

    def _met(self, target: dict, ctx: _Ctx, tpointer: str) -> str:
        """`is: met` = the referenced rule is COMPLIANT: OR(AND(app, req), AND(app, NOT app)). The second branch keeps
        the reference unknown while the referenced rule's applicability is unknown (Rule JSON oracle: an
        UNKNOWN_APPLICABILITY rule is neither met nor not met), where Kleene AND(app, req) alone would say false."""
        tid = target["id"]
        app = self.applicability(target, ctx, tpointer, f"{tid} ist anwendbar", role="ref-applicability")
        req = self.requirement(target, ctx, tpointer, top=False)
        app2 = self.applicability(target, ctx, tpointer, f"{tid} ist anwendbar", role="ref-applicability")
        app3 = self.applicability(target, ctx, tpointer, f"{tid} ist anwendbar", role="ref-applicability")
        held = self.operator("AND", [app, req], f"{tid} ist anwendbar und erfüllt", "rule-met", tpointer)
        undecided = self.operator("AND", [app2, self.operator("NOT_AND", [app3], f"{tid} ist nicht anwendbar", "part", tpointer)],
                                  f"Anwendbarkeit von {tid} ist offen", "rule-met-unknown", tpointer)
        return self.operator("OR", [held, undecided], f"{tid} ist erfüllt", "rule-met", tpointer)

    # ── applicability, requirement, exceptions ────────────────────────────────────────────────────────────────────────
    def changes_of(self, rule: dict, ctx: _Ctx, pointer: str) -> list[_Change]:
        out = []
        for i, e in enumerate(rule.get("exceptions") or []):
            effect = e.get("effect", "not_applicable")
            out.append(_Change(f"exception {i}", effect, e.get("when", True), [n.get("when", True) for n in e.get("exceptions") or []],
                               e.get("require"), None, None, f"{pointer}/exceptions/{i}", self._src(e)))
        derogations = {r.get("id"): r for r in self.rs.get("rules") or [] if isinstance(r, dict) and r.get("type") == "derogation"}
        for res in resolve_targets(self.rs).resolutions:
            if res.rule != rule.get("id") or res.status not in ("resolved", "ambiguous"):
                continue
            d = derogations[res.derogation]
            effect = str(d.get("effect")) if res.status == "resolved" else "review"
            out.append(_Change(f"derogation {d['id']}", effect, d.get("when", True), [n.get("when", True) for n in d.get("exceptions") or []],
                               d.get("require"), res.node if res.status == "resolved" else None, d.get("subject"),
                               f"/rules/{self.rule_index[d['id']]}", self._src(d)))
        kept = []
        for ch in out:
            if ch.effect not in EFFECTS:
                raise _Unsupported(ch.pointer, f"effect {ch.effect}", f"{ch.origin}: unknown effect")
            if ch.effect in ("replace", "alternative") and ch.require is None:
                raise _Unsupported(ch.pointer, ch.effect, f"{ch.origin}: {ch.effect} without `require`")
            if ch.subject and ctx.subject and not is_a(self.entities, ctx.subject, ch.subject):
                if not is_a(self.entities, ch.subject, ctx.subject):
                    continue  # no object of this rule's subject can be of the derogation's subject
                ch = replace(ch, subtype=ch.subject)  # only for objects of the subtype: tested per object
            kept.append(ch)
        return kept

    def applies(self, ch: _Change, ctx: _Ctx) -> str:
        label = f"{ch.origin} greift"
        when = self.condition(ch.when, f"{ch.pointer}/when", "change-when", "wenn: " + self._label(ch.when), ctx, ch.src)
        if ch.subtype:  # the change is about a subtype of the rule's subject: it applies only to such objects
            when = self.operator("AND", [self.is_entity(ch.subtype, ctx, f"{ch.pointer}/subject"), when],
                                 f"{ch.subtype} und " + self._label(ch.when), "change-when", ch.pointer, ch.src)
        if not ch.nested:
            return self.operator("AND", [when], label, "change-applies", ch.pointer, ch.src)
        cancels = [self.condition(w, f"{ch.pointer}/exceptions/{i}/when", "change-cancel", "aufgehoben, wenn: " + self._label(w), ctx)
                   for i, w in enumerate(ch.nested)]
        nor = self.operator("NOT_OR", cancels, "keine Gegenausnahme", "change-cancels", f"{ch.pointer}/exceptions")
        return self.operator("AND", [when, nor], label, "change-applies", ch.pointer, ch.src)

    def applicability(self, rule: dict, ctx: _Ctx, pointer: str, label: str, plan: dict | None = None,
                      role: str = "applicability") -> str:
        parts: list[str] = []
        for scope in governing_scopes(self.rs, rule):
            sp = f"/scopes/{self.rs['scopes'].index(scope)}"
            node = _scope_node(self, rule, scope, sp, ctx)
            if node:
                parts.append(node)
        if "when" in rule:
            parts.append(self.condition(rule["when"], f"{pointer}/when", "condition", "Bedingung: " + self._label(rule["when"]), ctx))
        changes = [c for c in self.changes_of(rule, ctx, pointer) if not c.node]
        if plan is not None:
            plan["applicability"] = list(parts)
        na = []
        for ch in changes:
            if ch.effect == "not_applicable":
                a = self.applies(ch, ctx)
                na.append(a)
                if plan is not None:
                    plan["changes"].append({"origin": ch.origin, "effect": ch.effect, "applies": a, "require": None})
        if na:
            parts.append(self.operator("NOT_OR", na, "keine Ausnahme 'nicht anwendbar' greift", "no-exemption", pointer))
        if not parts:
            parts = [self.const(True, "keine Anwendbarkeitsbedingung", "unconditional", pointer)]
        return self.operator("AND", parts, label, role, pointer)

    def requirement(self, rule: dict, ctx: _Ctx, pointer: str, top: bool, plan: dict | None = None) -> str:
        rid = rule["id"]
        if "require" not in rule:
            raise _Unsupported(pointer, "require", f"{rid} has no `require`")
        modality = rule.get("modality")
        if modality not in MODALITIES:
            raise _Unsupported(f"{pointer}/modality", f"modality {modality}", "unknown modality")
        src = self._src(rule)
        changes = [c for c in self.changes_of(rule, ctx, pointer) if not c.node]
        if not top:
            if any(c.effect == "review" for c in changes):
                raise _Unsupported(pointer, "review in a referenced rule", f"{rid} has a review exception")
            if any(c.node for c in self.changes_of(rule, ctx, pointer)):
                raise _Unsupported(pointer, "node change in a referenced rule", f"{rid} is changed at a node")
        text = (rule.get("text") or rid)[:200]
        replaces = [c for c in changes if c.effect == "replace"]
        alternatives = [c for c in changes if c.effect == "alternative"]
        if len(replaces) > 1:  # pointed at the second replacement: the one that competes
            raise _Unsupported(replaces[1].pointer, "replace", f"{rid} has {len(replaces)} replace exceptions (competing replacements)")

        negative = modality in NEGATIVE_MODALITIES
        plain = top and not negative and not replaces and not alternatives
        base_role = "requirement" if plain else "forbidden-state" if negative else "require"

        def base() -> str:
            return self.condition(rule["require"], f"{pointer}/require", base_role, text, ctx, src)

        if replaces:
            ch = replaces[0]

            def new() -> str:
                return self.condition(ch.require, f"{ch.pointer}/require", "replacement", self._label(ch.require), ctx, ch.src)

            a1 = self.applies(ch, ctx)
            n1 = new()
            old = base()
            a2 = self.applies(ch, ctx)
            in_force = self.operator("OR", [
                self.operator("AND", [a1, n1], f"{ch.origin} ersetzt die Anforderung", "replaced", ch.pointer),
                self.operator("AND", [self.operator("NOT_AND", [a2], f"{ch.origin} greift nicht", "part", ch.pointer), old],
                              "ursprüngliche Anforderung gilt", "kept", pointer),
                self.operator("AND", [new(), base()], "beide Fassungen erfüllt", "consensus", pointer),
            ], "geltende Anforderung", "in-force", pointer)
            if plan is not None:
                plan["base"] = old
                plan["changes"].append({"origin": ch.origin, "effect": "replace", "applies": a1, "require": n1})
        else:
            in_force = old = base()
            if plan is not None:
                plan["base"] = old
        if alternatives:
            options = [in_force]
            for ch in alternatives:
                a = self.applies(ch, ctx)
                alt = self.condition(ch.require, f"{ch.pointer}/require", "alternative", self._label(ch.require), ctx, ch.src)
                options.append(self.operator("AND", [a, alt], f"{ch.origin}: andere Art der Erfüllung", "alternative-option", ch.pointer))
                if plan is not None:
                    plan["changes"].append({"origin": ch.origin, "effect": "alternative", "applies": a, "require": alt})
            state = self.operator("OR", options, "Anforderung oder Alternative erfüllt", "with-alternatives", pointer)
        else:
            state = in_force
        if negative:
            return self.operator("NOT_AND", [state], f"{rid}: verbotener Zustand liegt nicht vor", "requirement", pointer, src)
        if plain:
            return state
        return self.operator("AND", [state], f"{rid}: Anforderung erfüllt", "requirement", pointer, src) if top else state

    def review_triggers(self, rule: dict, ctx: _Ctx, pointer: str, plan: dict) -> str | None:
        triggers = []
        for ch in self.changes_of(rule, ctx, pointer):
            if ch.effect == "review":
                a = self.applies(ch, ctx)
                triggers.append(a)
                plan["changes"].append({"origin": ch.origin, "effect": "review", "applies": a, "require": None})
        if not triggers:
            return None
        return self.operator("NOT_OR", triggers, "keine Person muss entscheiden", "no-review", pointer)

    def _changed_node(self, x: dict, changes: list[_Change], pointer, role, label, ctx, default_src) -> str:
        """A node targeted by derogations: OR(applying not_applicable, the node or its replacement, applying
        alternatives), in Kleene logic (§4.6 `override`)."""
        reps = [c for c in changes if c.effect == "replace"]
        if len(reps) > 1:
            raise _Unsupported(pointer, "replace", f"node {x.get('id')} has competing replacements")
        if reps:
            ch = reps[0]
            value = self.operator("OR", [
                self.operator("AND", [self.applies(ch, ctx), self.condition(ch.require, f"{ch.pointer}/require", "replacement",
                                                                            self._label(ch.require), ctx, ch.src)], "ersetzt", "replaced", ch.pointer),
                self.operator("AND", [self.operator("NOT_AND", [self.applies(ch, ctx)], "greift nicht", "part", ch.pointer),
                                      self.condition(x, pointer, "part", label, ctx, default_src)], "ursprünglich", "kept", pointer),
                self.operator("AND", [self.condition(ch.require, f"{ch.pointer}/require", "replacement", self._label(ch.require), ctx, ch.src),
                                      self.condition(x, pointer, "part", label, ctx, default_src)], "beide", "consensus", pointer),
            ], label, "in-force", pointer)
        else:
            value = self.condition(x, pointer, "part", label, ctx, default_src)
        options = [self.applies(c, ctx) for c in changes if c.effect == "not_applicable"] + [value]
        for ch in changes:
            if ch.effect == "alternative":
                alt = self.condition(ch.require, f"{ch.pointer}/require", "alternative", self._label(ch.require), ctx, ch.src)
                options.append(self.operator("AND", [self.applies(ch, ctx), alt], f"{ch.origin}: Alternative", "alternative-option", ch.pointer))
        return self.operator("OR", options, f"{label} (geändert durch {', '.join(c.origin for c in changes)})", role, pointer, default_src)

    # ── labels and sources ────────────────────────────────────────────────────────────────────────────────────────────
    @staticmethod
    def _src(x: object) -> tuple[str, ...]:
        src = x.get("src") if isinstance(x, dict) else None
        return tuple(_elements(src))

    @classmethod
    def _label(cls, x: object) -> str:
        text = _describe(x)
        return text if len(text) <= 200 else text[:197] + "..."


def _merge(vals: list[_Val]) -> tuple:
    out: list = []
    for v in vals:
        for g in v.guards:
            if g not in out:
                out.append(g)
    return tuple(out)


def _elements(src: object) -> list[str]:
    """The element ids of a Rule JSON `src` (a string, or a list of strings and {"element": ...} objects)."""
    if isinstance(src, str):
        return [src]
    out = []
    for s in src if isinstance(src, list) else ():
        element = s if isinstance(s, str) else s.get("element") if isinstance(s, dict) else None
        if isinstance(element, str):
            out.append(element)
    return out


KINDS = ("evidence", "action", "judgement", "lookup", "cases", "rule", "unresolved", "fact")


def _construct(x: object) -> str:
    """A short name of a Rule JSON expression construct for messages (`op`, or the key that identifies it)."""
    if isinstance(x, dict):
        if x.get("op"):
            return str(x["op"])
        return next((k for k in KINDS if k in x), "unknown")
    return type(x).__name__


def _is_condition(x: object) -> bool:
    """Whether a Rule JSON expression is a condition (boolean-valued construct) rather than a value."""
    if isinstance(x, _Bound):
        return _is_condition(x.expr)
    return isinstance(x, dict) and (x.get("op") in CONDITION_OPS or any(k in x for k in CONDITION_KEYS))


def _describe(x: object) -> str:
    if isinstance(x, _Bound):
        return _describe(x.expr)
    if isinstance(x, bool):
        return "wahr" if x else "falsch"
    if isinstance(x, (int, float, str)):
        return json.dumps(x, ensure_ascii=False)
    if isinstance(x, list):
        return "[" + ", ".join(_describe(a) for a in x) + "]"
    if not isinstance(x, dict):
        return "?"
    if "value" in x and "unit" in x:
        return f"{x['value']} {x['unit']}"
    if "fact" in x:
        return x["fact"]
    if "evidence" in x:
        return f"Nachweis „{x['evidence']}“" + (f" ({', '.join(x['states'])})" if x.get("states") else "")
    if "action" in x:
        return f"Handlung „{x['action']}“"
    if "judgement" in x:
        return f"Beurteilung: {x['judgement']}"
    if "rule" in x:
        return f"{x['rule']} ist {'erfüllt' if x.get('is') == 'met' else 'anwendbar'}" + (f" für {x['for']}" if x.get("for") else "")
    if "lookup" in x:
        return f"Tabelle[{_describe(x['lookup'])}]"
    if isinstance(x.get("cases"), list):
        parts = [f"wenn {_describe(c.get('when'))}: {_describe(c.get('then'))}" for c in x["cases"] if isinstance(c, dict)]
        return "Fälle (" + "; ".join(parts + ([f"sonst {_describe(x['else'])}"] if "else" in x else [])) + ")"
    op, args = x.get("op"), [_describe(a) for a in x.get("args", [])]
    if op == "between":
        b = x.get("bounds", "[]")
        return f"{args[1]} ∈ {b[0]}{args[0]}, {args[2]}{b[1]}"
    if op in ("all", "any", "none", "count", "sum", "min", "max") and "over" in x:
        return f"{op} {x.get('as')} in {x.get('over')}: {args[0] if args else ''}"
    if op == "not":
        return f"nicht ({args[0]})"
    if op in ("and", "or", "+", "-", "*", "/", "==", "!=", "<", "<=", ">", ">="):
        return "(" + f" {op} ".join(args) + ")"
    return f"{op}({', '.join(args)})"


def _walk(e: object):
    yield e
    for v in getattr(e, "__dict__", {}).values():
        for item in v if isinstance(v, tuple) else (v,):
            if not isinstance(item, (str, int, bool)) and item is not None:
                yield from _walk(item)


def _has(e: object, types: tuple) -> bool:
    return any(isinstance(n, types) for n in _walk(e))


def _fields(e: object) -> set[str]:
    return {n.name for n in _walk(e) if isinstance(n, X.Field)}


def _scalar_refs(e: object) -> set[str]:
    """Datapoints read as scalar values (collections are guarded by their recorded flag, never by $exists)."""
    if isinstance(e, X.Ref):
        return {e.name}
    if isinstance(e, (X.Filter, X.AggFn, X.ItemsHave, X.NonEmpty, X.Recorded)):
        return set()
    out: set[str] = set()
    for v in getattr(e, "__dict__", {}).values():
        for item in v if isinstance(v, tuple) else (v,):
            if not isinstance(item, (str, int, bool)) and item is not None:
                out |= _scalar_refs(item)
    return out


def _unresolved_changes(ruleset: dict, rule: dict) -> list[str]:
    """Derogations that could not be resolved and point into the rule's wording (review needed)."""
    out = []
    rule_elements = primary_elements(rule) + [s for s in rule.get("src", []) if isinstance(s, str)]
    by_id = rules_by_id(ruleset)
    for res in resolve_targets(ruleset).resolutions:
        if res.status == "unresolved":
            derogation = by_id.get(res.derogation, {})
            target = (derogation.get("target") or {}).get("element") if isinstance(derogation.get("target"), dict) else None
            if target and any(within(target, e) or within(e, target) for e in rule_elements):
                out.append(f"{res.derogation} (unresolved, targets {target})")
    return out


def convert_rule(ruleset: dict, rule_id: str, *, policy: dict | None = None, max_items: int = DEFAULT_MAX_ITEMS,
                 realisations: dict[str, Realisation] | None = None, limits: Limits = DEFAULT_LIMITS) -> Conversion:
    """Convert one Rule JSON 3.0 requirement. Unsupported constructs are collected (the document is then None).

    `realisations` (fact -> Realisation) say how the twin provides facts in another form than one recorded value; they
    come from the external mapping. A realised fact changes the document's datapoints and leaves, so the document hash
    depends on them."""
    policy = policy or DEFAULT_POLICY
    rules = ruleset.get("rules") or []
    index = next((i for i, r in enumerate(rules) if isinstance(r, dict) and r.get("id") == rule_id), None)
    if index is None:
        raise KeyError(f"rule {rule_id!r} not found")
    rule = rules[index]
    pointer = f"/rules/{index}"
    src = _elements(rule.get("src"))
    conv = Conversion(rule_id, canonical_sha256(rule), rule.get("subject"), rule.get("modality"), rule.get("text"), src, {}, [])
    for amb in (rule.get("review") or {}).get("ambiguities") or []:
        conv.notes.append("Ambiguity: " + (amb if isinstance(amb, str) else str(amb.get("text") or amb)))
    c = _Converter(ruleset, rule, pointer, policy, max_items, realisations, limits)
    ctx = _Ctx(rule.get("subject"))

    def guard(fn, *args, **kw):
        try:
            return fn(*args, **kw)
        except _Unsupported as exc:
            c.unsupported.append(exc.item)
            return None

    if rule.get("type") != "requirement":
        c.unsupported.append(Unsupported(pointer, f"type {rule.get('type')}", "only requirements are converted"))
    if rule.get("modality") not in MODALITIES:
        c.unsupported.append(Unsupported(f"{pointer}/modality", f"modality {rule.get('modality')}", "unknown modality"))
    for change in _unresolved_changes(ruleset, rule):
        c.unsupported.append(Unsupported(pointer, "derogation", f"derogation {change} may change this rule"))
    changes = guard(c.changes_of, rule, ctx, pointer) or []
    for ch in changes:
        if ch.node:
            c.node_changes.setdefault(ch.node, []).append(ch)
    plan: dict = {"changes": [], "modality": rule.get("modality")}
    if c.unsupported:
        conv.unsupported = list(c.unsupported)
        return conv

    app = guard(c.applicability, rule, ctx, pointer, f"Anwendbarkeit von {rule_id}", plan)
    req = guard(c.requirement, rule, ctx, pointer, True, plan)
    rev = guard(c.review_triggers, rule, ctx, pointer, plan)
    for n in sorted(set(c.node_changes) - c.seen_ids):
        c.unsupported.append(Unsupported(pointer, "derogation", f"a derogation targets node {n!r}, which is not a condition of `require` "
                                                              "the converter can change (inside a quantifier or aggregate body, "
                                                              "or not in `require`): refused, not ignored"))
    if len(plan["changes"]) > limits.max_enumerated_changes:
        c.unsupported.append(Unsupported(pointer, "limit", f"{len(plan['changes'])} exceptions and derogations would be combined "
                                                           f"both ways (more than {limits.max_enumerated_changes})"))
    conv.datapoints = c.datapoints
    conv.notes += [n for n in c.notes if n not in conv.notes]
    conv.relation_targets = dict(sorted(c.relation_targets.items()))
    conv.realised = dict(sorted(c.realised.items()))
    conv.unsupported = list(c.unsupported)
    if conv.unsupported or not app or not req:
        return conv
    children = [app, req] + ([rev] if rev else [])
    root = guard(c.operator, "AND", children, f"{rule_id} gilt, ist erfüllt und braucht keine Person", "root", pointer, src)
    if root is not None and guard(_series_modes, c, app, req, rev) is True:
        _finalize(conv, c, ruleset, rule, root, plan)
        size = len(json.dumps(conv.document, ensure_ascii=False, separators=(",", ":")).encode())
        if size > limits.max_document_bytes:
            c.unsupported.append(Unsupported(pointer, "limit", f"the document has {size} bytes (more than {limits.max_document_bytes})"))
    conv.unsupported = list(c.unsupported)
    if conv.unsupported:
        conv.document = conv.document_sha256 = None
        conv.nodes, conv.plan = {}, {}
    return conv


def _series_modes(c: _Converter, app: str, req: str, rev: str | None) -> bool:
    """Choose, for every comparison of a measurement series, whether it must hold for every measurement or for some.

    The requirement (1.2) is read as "holds for every measurement". Kleene logic is a distributive lattice, so a
    requirement in which a series occurs once equals that requirement with the comparison evaluated for every
    measurement (in a negated position: for some measurement). Several occurrences of one series are exact only below
    an AND (for every) or an OR (for some), where the quantifier distributes; anywhere else the rule is refused. A
    series in an applicability or exception condition is refused: whether a rule applies "per measurement" is not
    defined."""
    if not c.series_leaves:
        return True
    contains: dict[str, frozenset] = {}

    def collect(key: str) -> frozenset:
        own = frozenset({c.series_leaves[key][0]}) if key in c.series_leaves else frozenset()
        for child in c.nodes[key].get("children", []):
            own |= collect(child)
        contains[key] = own
        return own

    for top in (app, req) + ((rev,) if rev else ()):
        collect(top)

    def walk(key: str, mode: str | None, in_condition: bool) -> None:
        if not contains[key]:
            return
        role, pointer = c.roles[key][0], c.roles[key][1] or c.base
        in_condition = in_condition or role in CONDITION_ROLES or role.startswith("scope")
        if key in c.series_leaves:
            if mode is None or in_condition:
                raise _Unsupported(pointer, "series", "a measurement series in a condition of the rule or an exception "
                                                      "(applicability per measurement is not defined)")
            if mode == "any":
                coll, expr, _ = c.series_leaves[key]
                text = X.check_leaf(expr, c._declared())
                c.nodes[key]["capabilities"][0]["payload"]["expression"] = text
                r = c.roles[key]
                c.roles[key] = (r[0], r[1], r[2], text, r[4])
            return
        op = c.nodes[key]["operator"]
        base_op, inner = (op[4:], _flip(mode)) if op.startswith("NOT_") else (op, mode)
        distributes = (base_op == "AND" and inner == "all") or (base_op == "OR" and inner == "any")
        children = c.nodes[key]["children"]
        if not distributes and mode is not None:
            for coll in contains[key]:
                if sum(coll in contains[ch] for ch in children) > 1:
                    raise _Unsupported(pointer, "series", f"the measurement series {coll} occurs in several operands of "
                                                          f"{op}; evaluating it per measurement would not be exact")
        for child in children:
            walk(child, inner, in_condition)

    walk(app, None, True)
    walk(req, "all", False)
    if rev:
        walk(rev, None, True)
    return True


def _flip(mode: str | None) -> str | None:
    return {"all": "any", "any": "all"}.get(mode or "")


def _day_number(text: object, pointer: str) -> int:
    """An ISO calendar date `YYYY-MM-DD` as days since 1970-01-01 (proleptic Gregorian, exact)."""
    if not isinstance(text, str) or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", text):
        raise _Unsupported(pointer, "date", f"{text!r} is not a calendar date YYYY-MM-DD")
    try:
        return (datetime.date.fromisoformat(text) - datetime.date(1970, 1, 1)).days
    except ValueError as exc:
        raise _Unsupported(pointer, "date", f"{text!r} is not a valid date") from exc


def _duration_days(text: object, pointer: str) -> int:
    """An ISO 8601 duration of whole days or weeks (`P14D`, `P2W`) as days. Years and months are not a fixed number
    of days (calendar arithmetic) and times of day are not modelled: both are refused."""
    m = re.fullmatch(r"P(?:(\d+)W)?(?:(\d+)D)?", text) if isinstance(text, str) else None
    if not m or not any(m.groups()):
        raise _Unsupported(pointer, "duration", f"{text!r}: only whole days or weeks are supported (years and months are "
                                                 "calendar arithmetic, not a fixed number of days)")
    return int(m.group(1) or 0) * 7 + int(m.group(2) or 0)


def _scope_node(c: _Converter, rule: dict, scope: dict, pointer: str, ctx: _Ctx) -> str | None:
    """The node of a scope that governs `rule`. A scope about another kind of object that reaches the rule through a
    declared relation of the rule's subject (`stufe.zugangsobjekt`) is decided for the related object (Rule JSON 3.0,
    scopes): its conditions are read through the relation, it stays unknown while that object is not recorded, and it
    does not restrict an object that is known to have none."""
    link = scope_relation(c.rs, rule, scope)
    if not link:
        return _scope_holds(c, scope, pointer, ctx)
    other = ((c.rs.get("facts") or {}).get(link) or {}).get("items")
    if not isinstance(other, str):
        raise _Unsupported(pointer, "scope through relation", f"{link} names no entity")
    c.relation_targets[link] = other
    there = _Ctx(other, ctx.via + (link,), ctx.stack)
    inner = _scope_holds(c, scope, pointer, there)
    if inner is None:
        return None
    r = X.Ref(c._boolean_dp(there, "relation", link, f"{link} vorhanden", pointer).id)
    none = c.leaf(X.Cond(X.And((X.Exists(r),)), X.Cmp("=", r, X.Bool(False)), X.Null()), f"{link}: kein Objekt erfasst",
                  "relation", pointer)
    return c.operator("OR", [none, inner], f"Geltungsbereich {scope.get('id')} über {link}", f"scope:{scope.get('id')}", pointer,
                      c._src(scope))


def _scope_holds(c: _Converter, scope: dict, pointer: str, ctx: _Ctx) -> str | None:
    target = scope.get("subject")
    if target and ctx.subject and not is_a(c.entities, ctx.subject, target):
        if is_a(c.entities, target, ctx.subject):
            raise _Unsupported(pointer, "scope of a subtype", f"scope {scope.get('id')} restricts only objects of {target!r}")
        return None  # a scope of an unrelated subject does not restrict objects of this subject
    parts: list[str] = []
    if "when" in scope:
        parts.append(c.condition(scope["when"], f"{pointer}/when", "scope-when", "wenn: " + c._label(scope["when"]), ctx))
    unless = scope.get("unless") or []
    if unless:
        children = [c.condition(u, f"{pointer}/unless/{i}", "scope-unless", "ausgenommen: " + c._label(u), ctx) for i, u in enumerate(unless)]
        parts.append(c.operator("NOT_OR", children, "keine Ausnahme des Geltungsbereichs", "scope-unless-any", f"{pointer}/unless"))
    if not parts:
        return None
    holds = c.operator("AND", parts, f"Geltungsbereich {scope.get('id')} hält", "scope-holds", pointer, c._src(scope))
    if "for" not in scope:
        return c.operator("AND", [holds], f"Geltungsbereich {scope.get('id')}", f"scope:{scope.get('id')}", pointer, c._src(scope))
    # `for` X: the scope restricts only the objects for which X holds (oracle: OR(NOT for, holds))
    restricted = c.condition(scope["for"], f"{pointer}/for", "scope-for", "für: " + c._label(scope["for"]), ctx)
    not_restricted = c.operator("NOT_AND", [restricted], "Geltungsbereich beschränkt dieses Objekt nicht", "part", f"{pointer}/for")
    return c.operator("OR", [not_restricted, holds], f"Geltungsbereich {scope.get('id')}", f"scope:{scope.get('id')}", pointer, c._src(scope))


def _finalize(conv: Conversion, c: _Converter, ruleset: dict, rule: dict, root: str, plan: dict) -> None:
    # renumber so that the root is "1" (RUML requires it) and keys follow a depth-first walk
    order: list[str] = []

    def walk(key: str) -> None:
        order.append(key)
        for child in c.nodes[key].get("children", []):
            walk(child)

    walk(root)
    new_key = {old: str(i + 1) for i, old in enumerate(order)}
    paths: dict[str, str] = {root: "1"}
    for key in order:
        for i, child in enumerate(c.nodes[key].get("children", [])):
            paths[child] = f"{paths[key]}.{i + 1}"
    seed = conv.rule_sha256 + ":" + canonical_sha256(sorted(rule.get("src", []), key=str))
    nodes: dict[str, dict] = {}
    for old in order:
        node = dict(c.nodes[old])
        role, pointer, src, expression, review = c.roles[old]
        path = paths[old]
        children = tuple(paths[ch] for ch in node.get("children", []))
        if "children" in node:
            node["children"] = [new_key[ch] for ch in node["children"]]
        odos: dict[str, object] = {"ruleId": conv.rule_id, "role": role, "path": path}
        if pointer:
            odos["pointer"] = pointer
        if src:
            odos["src"] = list(src)
        if review:
            odos["review"] = review
        if old == root:
            odos.update({"modality": conv.modality, "subject": conv.subject, "ruleSha256": conv.rule_sha256,
                         "evaluationMode": "complete", "converter": CONVERTER_VERSION,
                         "statusFrom": [APPLICABILITY_PATH, REQUIREMENT_PATH] + ([REVIEW_PATH] if len(children) > 2 else []),
                         "note": "The ODOS status is derived from 1.1 (applicability), 1.2 (requirement), 1.3 (review, if "
                                 "present) and the exception nodes, not from this root. Evaluate in complete mode."})
        node = {"id": uuid4_from(f"{seed}:{path}"), **node, "metadata": {"odos": odos}}
        nodes[new_key[old]] = node
        terms, comparisons = c.explains.get(old, ((), ()))
        conv.nodes[path] = NodeInfo(path, new_key[old], role, node["label"], pointer, tuple(src), expression, review, children,
                                    node.get("operator"), terms, comparisons)
    conv.plan = {
        "modality": plan["modality"],
        "applicability": [paths[k] for k in plan.get("applicability", [])],
        "base": paths[plan["base"]],
        "changes": [{"origin": ch["origin"], "effect": ch["effect"], "applies": paths[ch["applies"]],
                     "require": paths[ch["require"]] if ch["require"] else None} for ch in plan["changes"]],
    }
    document = ruleset.get("document") or {}
    doc = {
        "$format": "RUML",
        "$specVersion": "1.0",
        "metadata": {
            "id": uuid4_from(f"{seed}:document"),
            "title": f"{document.get('title') or 'Rule JSON 3.0'}: {conv.rule_id}",
            "version": "0.2.0",
            "created": FIXED_TIMESTAMP,
            "modified": FIXED_TIMESTAMP,
            "status": "draft",
            "documentType": "decision",
            **({"language": document["language"]} if isinstance(document.get("language"), str) else {}),
            "comment": f"Generated by {CONVERTER_VERSION} from Rule JSON 3.0 rule {conv.rule_id} "
                       f"of document {document.get('id', '?')}. Evaluate in complete mode.",
        },
        "capabilities": [
            {"id": "ruml:datapoints", "required": True, "payload": _datapoints_payload(conv.datapoints)},
            {"id": "ruml:query", "required": True},
        ],
        "rulemap": {"nodes": nodes},
    }
    conv.document = doc
    conv.document_sha256 = canonical_sha256(doc)


def _datapoint_json(dp: DatapointSpec) -> dict:
    out: dict = {"name": dp.label}
    if dp.kind in ("quantity", "number", "date"):
        assert dp.resolution is not None
        out.update({"type": "number", "unit": dp.resolution.label})
    elif dp.kind in ("boolean", "recorded"):
        out["type"] = "boolean"
    elif dp.kind == "text":
        out["type"] = "string"
    out["binding"] = {"type": "input"}
    return out


def _datapoints_payload(datapoints: dict[str, DatapointSpec]) -> dict:
    sets: dict[str, dict] = {}
    data: dict[str, dict] = {}
    for dp in datapoints.values():
        if dp.kind == "collection":
            set_id = f"set_{datapoint_id(dp.item_entity or dp.id)}"
            fields = {f.id: _datapoint_json(f) for f in dp.fields.values()}
            if not fields:  # RUML requires at least one field per set; only the number of items is read (`count`)
                fields = {PLACEHOLDER_FIELD: {"name": "(Platzhalter: es wird nur die Anzahl gelesen; nie gesetzt)",
                                              "type": "boolean", "binding": {"type": "input"}}}
            if set_id in sets and sets[set_id]["fields"] != fields:
                set_id = f"set_{dp.id}"
            sets[set_id] = {"name": dp.item_entity or dp.label, "fields": fields}
            data[dp.id] = {"name": dp.label, "type": "object", "set": set_id, "cardinality": {"min": 0, "max": dp.max_items},
                           "binding": {"type": "input"}}
        else:
            data[dp.id] = _datapoint_json(dp)
    payload: dict = {}
    if sets:
        payload["sets"] = sets
    payload["data"] = data
    return payload


__all__ = ["APPLICABILITY_PATH", "CONVERTER_VERSION", "DEFAULT_LIMITS", "REQUIREMENT_PATH", "REVIEW_PATH", "Conversion",
           "DatapointSpec", "Limits", "NodeInfo", "Realisation", "Unsupported", "canonical_sha256", "convert_rule",
           "datapoint_id", "uuid4_from", "via_prefix", "WHOLE"]
