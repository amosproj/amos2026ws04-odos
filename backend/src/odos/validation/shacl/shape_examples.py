"""Small test data for a generated shape, written from the rule by a second model call that does not see the shape.

A shape can pass every technical check and still say something else than the rule: an operator the wrong way round, an
exception that is ignored, a missing value taken for "no". Such a shape looks right to the model that wrote it, also when it
sees the result on the twin. Examples written independently from the text of the rule disagree with it instead, and each
disagreement is a concrete case the model can decide. The examples can be wrong too, so the model says who is right.

They are never a verification: rule, examples and shape come from the same model (see `CachedShape.verified`).
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Any

from rdflib import Graph, RDF, URIRef

from odos.validation.shacl.isolated import run_isolated
from odos.validation.shacl.shacl_executor import execute_shacl_for_rule, find_shape_targets

EXAMPLE_PREFIX = "sample"  # not "ex", which twins use themselves
EXAMPLE_NS = "urn:sample:"
TIME_LIMIT_S = 20.0
_RESULTS = ("violation", "no violation", "undecided")

EXAMPLES_SYSTEM_PROMPT = """\
You write test examples for the automatic check of ONE legal rule on an RDF digital twin. You get the rule as JSON and a catalogue of the twin with its classes, properties, data types and links. You do not see the check; write what the RULE says, so that your examples can find mistakes in it.

Write 5 to 8 small examples. Each is a complete, self-contained piece of twin data around one object of the kind that the check looks at. Use only classes and properties of the catalogue, with the data types and units it shows, links in the direction it shows, and everything the rule needs for its decision, including objects elsewhere in the twin that a condition refers to. If the twin does not record a condition of the rule, take it as met and do not invent data for it. A property that is only similar to what the rule names is not the same: a level is not a height above another level, the existence of a document says nothing about its date. Calculate or compare what the rule means from the properties that record it. Cover, as far as the rule has it: clearly fulfilled; clearly violated; exactly at the limit; nothing of the required kind present; a time or an order that the rule demands is not kept; an exception or a condition that takes the object out, although the limit is not met; a needed value not recorded; several linked objects of which one is not fine.

"expected" for the named object:
- "violation": the recorded data shows that the rule is broken
- "no violation": the rule is fulfilled or does not apply
- "undecided": a value the decision depends on is not recorded for the object. A violation must be shown by data; an absent value shows nothing. The absence of a thing (a device, a document) that the rule demands is a violation if the twin records such things as linked objects.

Answer with one JSON object: {"examples": [{"about": "a few words", "object": "sample:a", "expected": "violation" | "no violation" | "undecided", "turtle": "sample:a a ... ."}]}. The prefixes of the catalogue, xsd: and sample: are declared already. Keep the examples short."""

DISAGREEMENT_PROMPT = """\
Somebody who did not see your shape wrote small examples from the text of the rule. For these, your shape gives another result:

<<cases>>

The three results are different answers: "violation", "no violation" (fulfilled or not applicable) and "undecided" (a value the decision depends on is missing). A shape reports violations only; "undecided" comes about by itself when a FILTER compares a value that is missing: `OPTIONAL { $this :p ?v } FILTER(?v = true)`. It is lost when BOUND, COALESCE or an inner FILTER catches the missing value, or when a plain triple pattern drops the object although only one of several alternatives lacks its value. Never add a constraint that reports undecided objects.

For each example decide from the text of the rule who is right. The example can be wrong too: it may misread the rule, use a property that means something else, or leave out data the rule needs. Correct the shape where it is wrong; do not bend it to a wrong example. Answer with one JSON object: {"decisions": [{"example": n, "right": "shape" | "example", "why": "a few words"}]} and, if the shape changes, add all keys of the first answer with the complete corrected content."""


@dataclass
class Example:
    number: int
    about: str
    object: str
    expected: str
    turtle: str


def not_recorded(answer: dict[str, Any]) -> list[str]:
    """What the twin does not record, as the analysis states it: examples about it would test data nobody has. From where the
    check reads the rest is not passed on, since the examples then repeat its mistakes."""
    rows = [r for key in ("facts", "conditions") for r in answer.get(key) or [] if isinstance(r, dict)]
    return [str(r["rule"]) for r in rows if r.get("rule") and str(r.get("twin") or "null").strip().lower().startswith("null")]


def target_classes(data_graph: Graph, shacl_turtle: str) -> list[str]:
    """The classes of the objects a shape checks."""
    targets = {URIRef(t) for t in find_shape_targets(data_graph, Graph().parse(data=shacl_turtle, format="turtle"))}
    return sorted({cls.n3(data_graph.namespace_manager) for s, cls in data_graph.subject_objects(RDF.type) if URIRef(str(s)) in targets})


def read_examples(answer: dict[str, Any]) -> list[Example]:
    """The usable examples of a model answer."""
    found: list[Example] = []
    for raw in answer.get("examples") or []:
        if isinstance(raw, dict) and raw.get("expected") in _RESULTS and raw.get("object") and raw.get("turtle"):
            found.append(Example(len(found) + 1, str(raw.get("about") or ""), str(raw["object"]), raw["expected"], str(raw["turtle"])))
    return found


def run_examples(shacl_turtle: str, examples: list[Example], prefixes: dict[str, str]) -> list[str]:
    """The result of the shape per example: one of the three results, "unusable" for an example that is no valid data, or
    "error". In a process of its own, because a query can run forever even on small data."""
    head = "".join(f"@prefix {p}: <{ns}> .\n" for p, ns in {**prefixes, EXAMPLE_PREFIX: EXAMPLE_NS}.items())
    cases = [{"object": e.object, "turtle": head + e.turtle} for e in examples]
    try:
        return run_isolated(_results, {"shape": shacl_turtle, "cases": cases}, TIME_LIMIT_S)
    except (TimeoutError, RuntimeError):
        return ["error"] * len(examples)


def _results(payload: dict[str, Any]) -> list[str]:
    logging.disable(logging.CRITICAL)  # rdflib logs every malformed literal
    return [_result(payload["shape"], case) for case in payload["cases"]]


def _result(shacl_turtle: str, case: dict[str, str]) -> str:
    try:
        graph = Graph().parse(data=case["turtle"], format="turtle")
    except Exception:
        return "unusable"
    name = case["object"].strip("<>")
    prefix, _, local = name.partition(":")
    node = str(graph.store.namespace(prefix) or f"{prefix}:") + local
    if (URIRef(node), None, None) not in graph:
        return "unusable"
    findings = execute_shacl_for_rule(graph, shacl_turtle, {"id": "example"}, shape_verified=True)
    provenance = [f.provenance for f in findings if f.provenance]
    if any(f.status == "fail" and f.provenance and f.provenance.focusNodeIri == node for f in findings):
        return "violation"
    if any(node in p.undecidedEntityIris for p in provenance):
        return "undecided"
    if any({"refused_shape", "execution_failed", "target_query_failed"} & set(p.undecidedReasons) for p in provenance):
        return "error"
    return "no violation"


def disagreements(examples: list[Example], results: list[str], settled: set[int]) -> list[tuple[Example, str]]:
    """The examples with another result than expected, without those decided in favour of the shape before (`settled`)."""
    return [(e, r) for e, r in zip(examples, results, strict=True) if r not in (e.expected, "unusable") and e.number not in settled]


def disagreement_prompt(cases: list[tuple[Example, str]]) -> str:
    listed = "\n\n".join(
        f"Example {e.number} ({e.about}): expected for {e.object}: {e.expected}; your shape: {result}\n{e.turtle}" for e, result in cases)
    return DISAGREEMENT_PROMPT.replace("<<cases>>", listed)


def log_entry(examples: list[Example], results: list[str]) -> dict[str, Any]:
    return {"stage": "examples", "examples": [
        {"about": e.about, "expected": e.expected, "result": r} for e, r in zip(examples, results, strict=True)]}
