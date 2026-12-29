"""Small test data for a generated shape, written from the rule by a second model call that does not see the shape.

A shape can pass every technical check and still say something else than the rule: an operator the wrong way round, an
exception that is ignored, a missing value taken for "no". Such a shape looks right to the model that wrote it, also when it
sees the result on the twin. Examples written independently from the text of the rule disagree with it instead, and each
disagreement is a concrete case the model can decide. The examples can be wrong too, so the model says who is right.

The second call gets the rule and the catalogue, and nothing the first one concluded: neither the classes it checks nor the
data it misses. An example only confirms a shape that evaluated the object of the example. If the object is no target, or the
condition of the query does not hold for it, "no violation" says nothing and is not counted. Whether a missing value is a
violation is not up to rule, example or shape (`missing_values`), so the model is not asked about it either.

They are never a verification: rule, examples and shape come from the same model (see `CachedShape.verified`).
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, replace
from typing import Any

import pyshacl
from rdflib import Graph, RDF, URIRef

from odos.validation.shacl.completeness import NO_TARGET, NOT_APPLICABLE, check_completeness, link_properties
from odos.validation.shacl.isolated import run_isolated
from odos.validation.shacl.missing_values import recheck_violations
from odos.validation.shacl.shacl_executor import SHAPE_FAILURES, TargetQueryError, execute_shacl_for_rule, find_shape_targets
from odos.validation.shacl.shape_safety import SH
from odos.validation.shacl.sparql_semantics import with_exact_numbers
from odos.validation.shacl.twin_catalog import TwinCatalog
from odos.validation.shared.twin_indexer import TwinGraph

EXAMPLE_PREFIX = "sample"  # not "ex", which twins use themselves
EXAMPLE_NS = "urn:sample:"
TIME_LIMIT_S = 20.0
_RESULTS = ("violation", "possible violation", "no violation", "undecided")
_NOT_CHECKED = ("not targeted", "not evaluated")
"""The shape reported nothing, because it did not look at the object."""
_VALUE_MISSING = "value missing"
"""The shape reports the object, but only because a value is not recorded. The object is undecided then."""
_NOT_CONFIRMED = "violation not confirmed"
"""The shape reports the object, but the recheck for missing values ended without a result for it."""

EXAMPLES_SYSTEM_PROMPT = """\
You write test examples for the automatic check of ONE legal rule on an RDF digital twin. You get the rule as JSON and a catalogue of the twin with its classes, properties, data types and links. You do not see the check; write what the RULE says, so that your examples can find mistakes in it.

First list in "notRecorded" the conditions and exceptions that the text of the rule states and that the catalogue has no property or class for, each only if it can differ between the objects and decides whether the rule applies. Not in this list: the requirement or a part of it (also if the twin records only a part), the role of whoever has the duty (importer, operator), what the classes of the twin already decide, and a condition or an exception that the twin states in some form, if only without details. The list is empty for most rules.

Then write 5 to 8 small examples. Each is a complete, self-contained piece of twin data around one object of the kind that the check looks at. Use only classes and properties of the catalogue, with the data types and units it shows, links in the direction it shows, and everything the rule needs for its decision, including objects elsewhere in the twin that a condition refers to. A property that is only similar to what the rule names is not the same: a level is not a height above another level, the existence of a document says nothing about its date. Calculate or compare what the rule means from the properties that record it. Cover, as far as the rule has it: clearly fulfilled; clearly violated; exactly at the limit; nothing of the required kind present; a time or an order that the rule demands is not kept; an exception or a condition that takes the object out, although the limit is not met; a needed value not recorded; several linked objects of which one is not fine.

"expected" for the named object:
- "violation": the recorded data shows that the rule applies and is broken
- "possible violation": the recorded data shows that the requirement is not met, but a condition from "notRecorded" is open for the object, so nobody can tell whether the rule applies. Do not take it as met and do not invent data for it.
- "no violation": the rule is fulfilled or does not apply. If the twin records only some parts of the requirement, these decide: an object that meets all recorded parts has no violation, not even a possible one.
- "undecided": a value the decision depends on is not recorded for the object. A violation must be shown by data; an absent value shows nothing, also if the rule demands that something is stated. An empty text ("") is recorded: it says that nothing is stated there. The absence of a thing (a device, a document) that the rule demands is a violation if the twin records such things as linked objects.

Answer with one JSON object: {"notRecorded": ["condition"], "examples": [{"about": "a few words", "object": "sample:a", "expected": "violation" | "possible violation" | "no violation" | "undecided", "turtle": "sample:a a ... ."}]}. The prefixes of the catalogue, xsd: and sample: are declared already. Keep the examples short."""

_DECIDE_AGAIN = """\
An open condition alone is no violation, not even a possible one. Decide each example again in this order: take the rule as applicable and look only at what the twin records of the requirement. Met: "no violation". Not met: "possible violation" if a condition from "notRecorded" is open for the object, else "violation". The value is missing: "undecided". Correct the results, and add an example that is clearly fulfilled if there is none. Answer with the complete JSON object."""

COMPLIANT_PROMPT = 'None of your examples complies with the rule, although some of them have a "possible violation". ' + _DECIDE_AGAIN
RECHECK_PROMPT = 'Check the examples with a "possible violation" once more. ' + _DECIDE_AGAIN

DISAGREEMENT_PROMPT = """\
Somebody who did not see your shape wrote small examples from the text of the rule. For these, your shape gives another result:

<<cases>>

The results are different answers: "violation", "possible violation" (a violation if the rule applies, because your `conditions` name a condition with "twin": null), "no violation" (fulfilled or not applicable) and "undecided" (a value the decision depends on is missing). "not targeted" and "not evaluated" mean that your shape did not look at the object. To change between "violation" and "possible violation", correct `conditions`, not the query: a condition or an exception stays there with null if the text of the rule states it and the twin does not record it, however clearly the requirement is missed; it does not belong there if it is a part of the requirement, the role of whoever has the duty, or something the twin states in some form. Never report an object that meets everything the twin records of the requirement, not even as possible. A shape reports violations only; "undecided" comes about by itself when a FILTER compares a value that is missing: `OPTIONAL { $this :p ?v } FILTER(?v = true)`. A shape can never turn a missing value into a violation, and need not try. "undecided" is lost when a plain triple pattern drops the object although only one of several alternatives lacks its value. Never add a constraint that reports undecided objects.

For each example decide from the text of the rule who is right. The example can be wrong too: it may misread the rule, use a property that means something else, or leave out data the rule needs. Correct the shape where it is wrong; do not bend it to a wrong example. Answer with one JSON object: {"decisions": [{"example": n, "right": "shape" | "example", "why": "a few words"}]} and, if the shape changes, add all keys of the first answer with the complete corrected content."""


@dataclass
class Example:
    number: int
    about: str
    object: str
    expected: str
    turtle: str


def names_open_condition(answer: dict[str, Any]) -> bool:
    """Did the writer of the examples find a condition of the rule that the twin does not record?"""
    listed = answer.get("notRecorded")
    return isinstance(listed, list) and any(isinstance(c, str) and c.strip() for c in listed)


def only_possible(examples: list[Example]) -> list[Example]:
    """The examples of a rule with a condition that is open for every object: no violation is certain."""
    return [replace(e, expected="possible violation") if e.expected == "violation" else e for e in examples]


def nothing_complies(examples: list[Example]) -> bool:
    """Did the writer take an open condition for a violation? Then a shape that reports only what breaks the rule seems wrong."""
    expected = {e.expected for e in examples}
    return "possible violation" in expected and "no violation" not in expected


def doubtful(examples: list[Example], results: list[str]) -> bool:
    """Is there an example with a "possible violation" in which the shape finds nothing wrong? The writer may have taken an open condition
    for a violation there, also if other examples comply, for example because the rule does not apply to them. A shape corrected to such an
    example reports every object. The writer decides again then, without learning about the shape."""
    return any(e.expected == "possible violation" and r == "no violation" for e, r in zip(examples, results, strict=True))


def read_examples(answer: dict[str, Any]) -> list[Example]:
    """The usable examples of a model answer."""
    found: list[Example] = []
    for raw in answer.get("examples") or []:
        if isinstance(raw, dict) and raw.get("expected") in _RESULTS and raw.get("object") and raw.get("turtle"):
            found.append(Example(len(found) + 1, str(raw.get("about") or ""), str(raw["object"]), raw["expected"], str(raw["turtle"])))
    return found


def run_examples(shacl_turtle: str, examples: list[Example], catalog: TwinCatalog, twin: Graph) -> list[str]:
    """What the shape says about each example: one of the four results, "not targeted" or "not evaluated" if it did not look at the
    object, "error", or "unusable" for an example that is no valid data or uses classes, properties or names the twin does not have.
    In a process of its own, because a query can run forever even on small data."""
    payload = {
        "shape": shacl_turtle,
        "cases": [{"object": e.object, "turtle": e.turtle} for e in examples],
        "prefixes": catalog.prefixes,
        "terms": sorted(catalog.terms),
        "names": [[cls, prop, sorted(found)] for (cls, prop), found in catalog.names.items()],
        "links": sorted(str(p) for p in link_properties(twin)),  # an example is too small to tell values from links
    }
    try:
        return run_isolated(_results, payload, TIME_LIMIT_S)
    except (TimeoutError, RuntimeError):
        return ["error"] * len(examples)


def _results(payload: dict[str, Any]) -> list[str]:
    logging.disable(logging.CRITICAL)  # rdflib logs every malformed literal
    links = frozenset(URIRef(p) for p in payload["links"])
    return [_result(payload["shape"], case, payload["prefixes"], set(payload["terms"]), payload["names"], links) for case in payload["cases"]]


def example_graph(case: dict[str, str], prefixes: dict[str, str], terms: set[str]) -> tuple[Graph, URIRef] | None:
    """The data of an example and its object; None if it is no valid data or uses classes or properties the twin does not have."""
    head = "".join(f"@prefix {p}: <{ns}> .\n" for p, ns in {**prefixes, EXAMPLE_PREFIX: EXAMPLE_NS}.items())
    try:
        graph: Graph = Graph().parse(data=head + case["turtle"], format="turtle")
    except Exception:
        return None
    graph = _with_empty_relations(graph)
    prefix, _, local = case["object"].strip("<>").partition(":")
    node = URIRef(str(graph.store.namespace(prefix) or f"{prefix}:") + local)
    used = {str(p) for p in graph.predicates()} | {str(c) for c in graph.objects(None, RDF.type)}
    return (graph, node) if (node, None, None) in graph and used <= terms else None


def _with_empty_relations(graph: Graph) -> TwinGraph:
    """The data with `ex:a ex:devices ()` as what it means in a twin: there are none."""
    out = TwinGraph()
    for prefix, namespace in graph.namespaces():
        out.bind(prefix, namespace)
    for s, p, o in graph:
        if o == RDF.nil:
            out.recorded_empty.add((s, p))
        else:
            out.add((s, p, o))
    return out


def _object_meant(graph: Graph, node: Any, targets: set[str]) -> Any:
    """The object an example is about for the shape. If the example names a part of it (a nameplate instead of the machine), the only
    target that is linked to this part."""
    if str(node) in targets:
        return node
    linked = {str(n) for n in (*graph.subjects(None, node), *graph.objects(node, None)) if str(n) in targets}
    return URIRef(linked.pop()) if len(linked) == 1 and len(targets) == 1 else node


def _result(shacl_turtle: str, case: dict[str, str], prefixes: dict[str, str], terms: set[str], names: list[Any], links: frozenset[Any]) -> str:
    found = example_graph(case, prefixes, terms)
    if found is None:
        return "unusable"
    graph = found[0]
    if any(str(o) not in known for cls, prop, known in names for s in graph.subjects(RDF.type, URIRef(cls)) for o in graph.objects(s, URIRef(prop))):
        return "unusable"
    findings = execute_shacl_for_rule(graph, shacl_turtle, {"id": "example"}, shape_verified=True, links=links)
    provenance = [f.provenance for f in findings if f.provenance]
    reasons = {r for p in provenance for r in p.undecidedReasons}
    data_graph, shape_graph = with_exact_numbers(graph), with_exact_numbers(Graph().parse(data=shacl_turtle, format="turtle"))
    try:
        targets = set(find_shape_targets(data_graph, shape_graph))
    except TargetQueryError:
        return "error"
    node = str(_object_meant(graph, found[1], targets))
    if any(p.focusNodeIri == node for p in provenance):
        if not recheck_violations(data_graph, shape_graph, {URIRef(node)}, links=links).certain(node):
            return _NOT_CONFIRMED
        return "possible violation" if "condition_not_recorded" in reasons else "violation"
    if any(node in p.undecidedEntityIris for p in provenance):
        _, report, _ = pyshacl.validate(data_graph, shacl_graph=shape_graph, inference="none", advanced=True)
        return _VALUE_MISSING if isinstance(report, Graph) and (None, SH.focusNode, URIRef(node)) in report else "undecided"
    if reasons & SHAPE_FAILURES:
        return "error"
    if node not in targets:
        return "not targeted"
    check = check_completeness(data_graph, shape_graph, links=links)
    # another shape or query may have found nothing in so little data; what counts is this object
    skipped = node in check.not_applicable or set(check.not_evaluated) - {NOT_APPLICABLE, NO_TARGET}
    return "not evaluated" if skipped else "no violation"


def agrees(example: Example, result: str) -> bool | None:
    """None: the example says nothing about the shape."""
    if result == "unusable" or (result in _NOT_CHECKED and example.expected == "no violation"):
        return None
    if result == _VALUE_MISSING:
        return {"undecided": True, "no violation": False}.get(example.expected)
    if result == _NOT_CONFIRMED:  # confirms nothing; that the shape reports an object without a violation is still a contradiction
        return False if example.expected == "no violation" else None
    return result == example.expected


def disagreements(examples: list[Example], results: list[str], settled: dict[int, str]) -> list[tuple[Example, str]]:
    """The examples with another result than expected, without those decided in favour of the shape before. Such a decision was about one
    result (`settled`: number of the example → result): a corrected shape that gives another one is questioned again."""
    return [(e, r) for e, r in zip(examples, results, strict=True) if agrees(e, r) is False and settled.get(e.number) != r]


def opposites(examples: list[Example], results: list[str], settled: dict[int, str]) -> dict[int, str]:
    """The open disagreements in which one side sees a violation and the other none: number of the example → in words. Whether a violation is certain, possible or
    undecided is not counted: the comparison of a shape with its rule decides that for each object (`shape_verification`)."""
    reported = ("violation", "possible violation", _VALUE_MISSING, _NOT_CONFIRMED)
    return {e.number: f"{e.about}: expected {e.expected}, the shape says {r}" for e, r in disagreements(examples, results, settled)
            if e.expected != "undecided" and r not in ("undecided", "error") and (e.expected == "no violation") == (r in reported)}


def confirmations(examples: list[Example], results: list[str]) -> int:
    return sum(agrees(e, r) is True for e, r in zip(examples, results, strict=True))


def disagreement_prompt(cases: list[tuple[Example, str]]) -> str:
    listed = "\n\n".join(
        f"Example {e.number} ({e.about}): expected for {e.object}: {e.expected}; your shape: {'violation' if result == _NOT_CONFIRMED else result}\n{e.turtle}" for e, result in cases)
    return DISAGREEMENT_PROMPT.replace("<<cases>>", listed)


def log_entry(examples: list[Example], results: list[str]) -> dict[str, Any]:
    verdicts = [agrees(e, r) for e, r in zip(examples, results, strict=True)]
    return {"stage": "examples", "confirmed": verdicts.count(True), "contradicted": verdicts.count(False), "notChecked": verdicts.count(None),
            "examples": [{"about": e.about, "expected": e.expected, "result": r} for e, r in zip(examples, results, strict=True)]}
