"""Stage 4 (S3): a language model writes the SHACL shape of one rule; what can be checked about it is checked.

1. **Retrieval.** The model sees the whole twin as one compact catalogue (`twin_catalog`), not a few classes picked by word
   overlap. The catalogue stands in the cached part of the prompt, so the rules of one run share its cost.
2. **Analysis before the shape.** The answer states the objects, conditions, facts and units first and decides then whether
   the twin can answer the rule.
3. **Technical Gate.** Syntax, refused constructs (`shape_safety`), meta-SHACL, targets, SPARQL that can never report
   anything (`query_checks`), and a run on the twin in a process of its own. Errors go back to the model.
4. **Independent examples.** A second call writes small test data from the rule without seeing the shape. Where the shape
   gives another result, the model decides who is right and corrects the shape if need be (`shape_examples`). If the shape finds
   nothing wrong in a "possible violation", the writer of the examples decides again first.
5. **Conditions the twin does not record** stay with the shape as a note. Its violations are possible violations then. If both
   calls name such a condition independently of each other, a later correction cannot drop it.
6. **Contradictions in the analysis.** A shape whose requirement the twin does not record, by the model's own analysis, would report
   objects only because the rule applies to them. The same goes for a query that reads nothing about its objects, unless the rule forbids
   that they exist. The other way round, a rule is no less checkable because the twin leaves a condition open. The model is asked once.
   It also has to test a violation that only follows from what the twin records: could an object in this state comply after all? If the requirement stays unrecorded, the rule is not checkable.

7. **Verification.** None of this verifies the meaning of a shape. `verify` does: it asks once where the twin records the facts of the rule and
   compares the shape with the logic of the Rule JSON (`shape_verification`). Its result never goes back into the generation.
"""

from __future__ import annotations

import hashlib
import json
import logging
from dataclasses import asdict
from typing import Any, Protocol

import pyshacl
from rdflib import Graph, Namespace

from odos.validation.shacl.completeness import check_completeness
from odos.validation.shacl.isolated import run_isolated
from odos.validation.shacl.missing_values import classes_without_a_check, recheck_violations
from odos.validation.shacl.models import GeneratedShapeResult, ShapeEvidence, TechnicalGateResult
from odos.validation.shacl.query_checks import query_mistakes, unknown_terms
from odos.validation.shacl.shacl_executor import TargetQueryError, count_shape_targets, unrecorded_conditions, with_forbidden_classes, with_unrecorded_conditions
from odos.validation.shacl.shape_examples import (
    COMPLIANT_PROMPT,
    DISAGREEMENT_PROMPT,
    EXAMPLES_SYSTEM_PROMPT,
    RECHECK_PROMPT,
    Example,
    confirmations,
    disagreement_prompt,
    disagreements,
    doubtful,
    log_entry,
    names_open_condition,
    nothing_complies,
    only_possible,
    opposites,
    read_examples,
    run_examples,
)
from odos.validation.shacl.shape_safety import refused_constructs
from odos.validation.shacl.shape_verification import (
    CONDITIONS_SYSTEM_PROMPT,
    DIFFERENCES_SYSTEM_PROMPT,
    JUDGE_SYSTEM_PROMPT,
    READING_SYSTEM_PROMPT,
    REVIEW_PROMPT,
    VERIFIER,
    NotReadable,
    check_reading,
    compare_examples,
    claimed_differences,
    conditions_request,
    confirmed_enough,
    contradictory_facts,
    differences_request,
    facts_read,
    judge_request,
    needs_review,
    read_conditions,
    reading_request,
    review_request,
    unreliable,
    usable_reading,
    without_refuted,
    without_unusable_facts,
    verify_shape,
)
from odos.validation.shacl.sparql_semantics import with_exact_numbers
from odos.validation.shacl.twin_catalog import TwinCatalog, build_twin_catalog
from odos.validation.shacl.twin_transfer import as_payload, from_payload
from odos.validation.shared.models import RuleScoutBundle
from odos.validation.shared.triage_scout import is_rule_v3

logger = logging.getLogger(__name__)

SH = Namespace("http://www.w3.org/ns/shacl#")

SHACL_SYSTEM_PROMPT = """\
You write ONE SHACL shape that checks ONE legal rule against an RDF digital twin. You get the rule as JSON and a catalogue of the whole twin: every class with all its properties, data types, value ranges and links. Only classes and properties of the catalogue exist.

Work in this order. Answer with one JSON object and nothing before or after it; its keys, in this order:
{
 "obligation": "what must hold for whom, in one sentence, from the text of the rule",
 "population": "which twin classes are the objects the rule is about, and why no class is missing or too much",
 "conditions": [{"rule": "condition, exception or scope that the text of the rule states", "twin": "how the twin records it, or null"}],
 "facts": [{"rule": "value the rule needs, with unit", "role": "requirement" (it says whether the duty is met) | "condition" (it says whether the rule applies), "twin": "class and property path that records it, or null", "recorded": "yes" (the properties say exactly this, if need be after the calculation) | "breach" (they do not prove that the duty is met completely, but a recorded state proves that an object breaks it, for example a required part that the object does not have) | "related" (they only suggest it) | "no", "difference": "how the recorded value differs in meaning from the value the rule needs, or none", "calculation": "how the needed value is calculated from the properties, with unit conversion, or none"}],
 "checkable": true | false,
 "reasoning": "two sentences for the user: what is checked, or which data is missing; name every condition that the twin does not record",
 "requiredPaths": ["prefix:Class|prefix:property/prefix:property"],
 "shaclTurtle": "the shape in Turtle, or an empty string"
}

Deciding `checkable`
- Compare meanings, not words; the twin may use another language or other terms than the rule. A property that only sounds similar (a type instead of a serial number, a planned instead of an actual value, a neighbouring duty) does not record the fact.
- true when the twin records the objects and the value the rule limits. A legal category (for example a room people stay in) is recorded when the classes or properties allow a sound decision for each object.
- A value that the twin records in parts is recorded: calculate or compare it (the difference of two levels, a sum over linked objects, one date before another).
- The requirement decides. If no fact with the role "requirement" is recorded with "yes" or "breach", answer false, however well the twin records whom the rule applies to: an object to which it applies is not a violation because the twin is silent about the duty. A requirement that is not recorded never moves to `conditions`.
- false when the value or the objects are not recorded. No proxies: if a `difference` remains after the calculation, find the right properties or answer false.
- A condition the twin does record must be part of the shape. A condition the twin does not record is no reason for false: list it with "twin": null and leave it out of the query. Every violation is then reported as possible only, so list with null exactly the conditions and exceptions that the text states, that can differ between the objects of the shape and whose truth the twin leaves open. Not conditions: the role of whoever has the duty (importer, operator), a legal category that the classes of the twin already decide, a condition or an exception that the twin states in some form, if only without details (check what it states), and "none stated".
- A part of the requirement that the twin does not record is not a condition either. Check the recorded parts and name the rest in `reasoning`. Never report an object that meets everything the twin records of the requirement.

Writing the shape
- Target exactly the objects of the rule: several `sh:targetClass` where several classes are meant, or `sh:target [ a sh:SPARQLTarget ; sh:select "SELECT ?this WHERE {...}" ]`.
- One value and one limit: `sh:property`. Several values, conditions or exceptions: `sh:sparql` with `sh:select` that returns `$this` (and `?value`) for violating objects only. The target decides which classes are checked: do not repeat the class of `$this` in the query. Target a class also if an exception covers all its objects today: exceptions and conditions that depend on a value belong in the query.
- Respect limits exactly ("at least" allows equality), the unit of the property, the direction of every link, and every time or order the rule demands.
- Missing data: a separate step reports an object as undecided when a value that the shape compares is missing. Never report an object only because a value is missing (no `sh:minCount` for that), also if the rule demands that something is stated. An empty text ("") is recorded and says that nothing is stated: that is a violation of such a rule. Read a value that every object needs with a plain triple pattern. Read a value that matters only in some cases (an alternative, an exception, a condition) with OPTIONAL and compare it directly, without BOUND or COALESCE: SPARQL keeps "unknown" apart from true and false. `NOT EXISTS { $this :p true }` would take "not recorded" for "no".
- The absence of a thing is a violation only if the rule demands that this thing exists and the twin records such things as linked objects; then use `FILTER NOT EXISTS` for the link.
- An exception takes an object out only if the twin states it for that object.
- rdflib runs the SPARQL: a variable used in a FILTER must be bound in the same group (each branch of a UNION is a group); no SERVICE, FROM or MINUS. `GROUP BY` returns no row for an object without any match, so "none" needs `FILTER NOT EXISTS`. Sums and counts per object need a sub-select that returns `$this`. Dates stored as text work with `xsd:date(?text)`; a period is `?date + "P30D"^^xsd:dayTimeDuration` or `"P10Y"^^xsd:yearMonthDuration`. Declare prefixes with `sh:prefixes [ sh:declare [ sh:prefix "p" ; sh:namespace "..."^^xsd:anyURI ] ]`, or write full IRIs.
- Give the shape an `sh:message` that names the rule and the limit.
"""

SELECT_SYSTEM_PROMPT = """\
You prepare the check of ONE legal rule on an RDF digital twin that is too large to be shown completely. You get the rule and the numbered classes of the twin with their property names. Name every class that may be needed: the objects the rule is about (all kinds of them), objects that carry a value, a condition or an exception of the rule, and the classes on the way between them. When in doubt, name it. The twin may use another language than the rule.
Answer with one JSON object: {"classes": [numbers]}"""

REQUIREMENT_PROMPT = """\
Your analysis contradicts itself. It says that the rule is checkable, but by your own `facts` the twin does not record what the rule requires:
<<facts>>
A shape would then report objects only because the rule applies to them, or because of something that is merely related. If properties of the catalogue do say whether the requirement is met ("yes"), or if a recorded state proves that an object breaks it ("breach"), name them and correct the analysis and the shape: it reports exactly the objects whose breach is proven. A state from which a breach only seems likely is no proof. Otherwise answer with "checkable": false, an empty shaclTurtle, and a `reasoning` that tells the user which data is missing. Do not list the requirement as a condition. Answer with the complete JSON object with all keys."""

BREACH_PROMPT = """\
By your own `facts` the twin does not say whether the requirement is met, but a recorded state proves that an object breaks it:
<<facts>>
Test this before the shape is used. Assume that the rule applies to the object and that no exception does: open conditions are handled elsewhere (`conditions`) and are no reason here. Take the twin as complete and correct: a link or part that it does not have does not exist. Read every property literally, by its name, its values and its place in the twin, and add no meaning that is not written there. Then try to describe an object in exactly this recorded state that nevertheless complies with the rule.
If such an object is possible, the state proves nothing: set "recorded" to "related" and answer with "checkable": false, an empty shaclTurtle, and a `reasoning` that tells the user which data is missing. If it is impossible, repeat your answer with "recorded": "breach". Answer with the complete JSON object with all keys and with "test" as its first key: what the properties literally state, and the object that complies or why there is none."""

CONDITION_PROMPT = """\
Your analysis contradicts itself. It says that the rule is not checkable, but by your own `facts` the twin records what the rule requires:
<<facts>>
A condition or an exception that the twin does not record is no reason for false: list it in `conditions` with "twin": null, and the violations are reported as possible only. If that was the reason, answer with "checkable": true and the shape. If the requirement itself is not recorded after all, correct `facts` and answer with "checkable": false. Answer with the complete JSON object with all keys."""

PRESENCE_PROMPT = """\
Your shape reports every object of <<classes>> and reads nothing about it but its class. That is right only if the text of the rule forbids that such objects exist at all. In that case repeat the complete JSON object and add the key "forbidden": ["prefix:Class"] with these classes. Otherwise the twin does not record for them what the rule needs, which is no violation: take this part out of the shape and say in `reasoning` that these objects cannot be checked ("checkable": false if nothing is left). Answer with the complete JSON object with all keys."""

MAX_CATALOG_CHARS = 100_000
"""About 35,000 tokens. The catalogue of a larger twin is reduced to the classes the model selects for the rule."""
GATE_TIME_LIMIT_S = 30.0
CORRECTION_ROUNDS = 2
_PROMPTS = (SHACL_SYSTEM_PROMPT, SELECT_SYSTEM_PROMPT, EXAMPLES_SYSTEM_PROMPT, COMPLIANT_PROMPT, RECHECK_PROMPT, DISAGREEMENT_PROMPT,
            REQUIREMENT_PROMPT, BREACH_PROMPT, CONDITION_PROMPT, PRESENCE_PROMPT, READING_SYSTEM_PROMPT, REVIEW_PROMPT, DIFFERENCES_SYSTEM_PROMPT,
            CONDITIONS_SYSTEM_PROMPT, JUDGE_SYSTEM_PROMPT, VERIFIER)


def _dry_run(data_graph: Graph, shape_graph: Graph) -> list[str]:
    """The shape on the twin, with the check for missing data, as the executor runs them afterwards. pySHACL returns some
    failures (e.g. an invalid sub-select) instead of raising them."""
    try:
        _, report, text = pyshacl.validate(
            data_graph=data_graph, shacl_graph=shape_graph, inference="none", abort_on_first=False, meta_shacl=False, advanced=True)
        if not isinstance(report, Graph):
            return [f"Gate 4 (pySHACL runtime dry-run failed): {text}"]
        check_completeness(data_graph, shape_graph)
        recheck_violations(data_graph, shape_graph, set(report.objects(None, SH.focusNode)))
        return []
    except Exception as exc:
        return [f"Gate 4 (pySHACL runtime dry-run failed): {type(exc).__name__}: {exc}"]


def run_technical_gate(
    data_graph: Graph,
    shacl_turtle: str,
    *,
    dry_run_timeout_s: float = GATE_TIME_LIMIT_S,
) -> TechnicalGateResult:
    """The technical checks before a shape may enter the cache, in a process of their own: the query that selects the targets can run forever as well as
    the one that checks them. They say nothing about its meaning. Raises `Overloaded`, which is no result about the shape."""
    try:
        return TechnicalGateResult.model_validate(
            run_isolated(_gate, {"twin": as_payload(data_graph, prefixes=False), "shape": shacl_turtle}, dry_run_timeout_s))
    except TimeoutError:
        problem = (f"Gate 4 (Timeout): pySHACL / SPARQL dry-run exceeded {dry_run_timeout_s:.0f}s "
                   "(likely unbounded SPARQL Cartesian product). Simplify the SPARQL query or use sh:property.")
    except RuntimeError as exc:
        problem = f"Gate 4 (pySHACL runtime dry-run failed): {exc}"
    return TechnicalGateResult(passed=False, syntaxValid=True, metaShaclValid=True, errors=[problem])


def _gate(payload: dict[str, Any]) -> dict[str, Any]:
    errors: list[str] = []
    shape_graph = Graph()

    # Gate 1: Turtle syntax parse
    try:
        shape_graph.parse(data=payload["shape"], format="turtle")
    except Exception as exc:
        return TechnicalGateResult(
            passed=False,
            syntaxValid=False,
            metaShaclValid=False,
            dryRunValid=False,
            targetCount=0,
            errors=[f"Gate 1 (Turtle syntax error): {exc}"],
        ).model_dump()

    # Untrusted input: nothing of it is executed (not even its target query) before this check.
    refused = refused_constructs(shape_graph)
    if refused:
        return TechnicalGateResult(
            passed=False,
            syntaxValid=True,
            metaShaclValid=False,
            dryRunValid=False,
            targetCount=0,
            errors=[f"Refused construct: {problem}" for problem in refused],
        ).model_dump()

    data_graph, shape_graph = from_payload(payload["twin"]), with_exact_numbers(shape_graph)

    # Gate 2: W3C Meta-SHACL structural validation
    meta_ok = True
    try:
        pyshacl.validate(
            data_graph=Graph(),
            shacl_graph=shape_graph,
            inference="none",
            meta_shacl=True,
            advanced=True,
        )
    except Exception as exc:
        meta_ok = False
        errors.append(f"Gate 2 (Meta-SHACL invalid): {exc}")

    # Gate 3: Anti-vacuous-pass target check
    target_count = 0
    try:
        target_count = count_shape_targets(data_graph, shape_graph)
    except TargetQueryError as exc:
        errors.append(f"Gate 3 (Target query failed): {exc}")
    if target_count == 0 and not any(e.startswith("Gate 3") for e in errors):
        errors.append(
            "Gate 3 (Anti-vacuous-pass): SHACL shape matched 0 target entities in the Twin graph. "
            "Check sh:targetClass / sh:target SPARQL against the exact IRIs in the sample triples."
        )

    errors.extend(query_mistakes(shape_graph))

    # Gate 4: a run on the twin
    dry_run_ok = False
    if meta_ok and target_count > 0 and not errors:
        errors.extend(_dry_run(data_graph, shape_graph))
        dry_run_ok = not errors

    return TechnicalGateResult(
        passed=meta_ok and target_count > 0 and dry_run_ok and not errors,
        syntaxValid=True,
        metaShaclValid=meta_ok,
        dryRunValid=dry_run_ok,
        targetCount=target_count,
        errors=errors,
    ).model_dump()


def _extract_json_object(raw_text: str) -> dict[str, Any]:
    """The first JSON object of an answer; text and code fences around it are ignored."""
    start = raw_text.find("{")
    if start < 0:
        raise ValueError("the answer contains no JSON object")
    parsed, _ = json.JSONDecoder(strict=False).raw_decode(raw_text, start)
    return parsed


def build_shacl_user_prompt(bundle: RuleScoutBundle) -> str:
    """The rule (Rule JSON 2.0 or 3.0) with its context and definitions."""
    rule = bundle.triagedRule.rawRule
    if is_rule_v3(rule):
        compact: dict[str, Any] = {k: rule.get(k) for k in (
            "id", "title", "text", "type", "modality", "subject", "when", "require", "exceptions", "src")}
        compact["v3Context"] = rule.get("_v3Context")
    else:
        compact = {"id": rule.get("id"), "citation": (rule.get("source") or {}).get("citation")}
        compact |= {k: rule.get(k) for k in (
            "classification", "applicability", "requirements", "requirementExpression", "exceptions")}
        compact["ambiguities"] = (rule.get("review") or {}).get("ambiguities")
    definitions = [{"term": d.term, "citation": d.citation, "text": d.text} for d in bundle.triagedRule.attachedDefinitions]
    payload = {"rule": {k: v for k, v in compact.items() if v not in (None, [], {})}, "definitions": definitions}
    return "The rule:\n\n" + json.dumps(payload, ensure_ascii=False, separators=(",", ":"))


def unrecorded(answer: dict[str, Any]) -> list[str]:
    """The conditions of the rule that the twin does not record, as the analysis states them."""
    rows = [c for c in answer.get("conditions") or [] if isinstance(c, dict)]
    return [str(c["rule"]) for c in rows if c.get("rule") and str(c.get("twin") or "null").strip().lower().startswith("null")]


def recorded_conditions(answer: dict[str, Any]) -> set[str]:
    """The conditions of the rule that the twin records, as the analysis states them."""
    rows = [c for c in answer.get("conditions") or [] if isinstance(c, dict) and c.get("rule")]
    return {str(c["rule"]).strip().lower() for c in rows} - {c.strip().lower() for c in unrecorded(answer)}


def requirement(answer: dict[str, Any]) -> tuple[list[str], list[str]]:
    """What the rule requires, according to the analysis: the parts that can show a violation in this twin, and the others."""
    rows = [f for f in answer.get("facts") or [] if isinstance(f, dict) and str(f.get("role") or "").strip().lower().startswith("requirement")]
    recorded: list[str] = []
    missing: list[str] = []
    for fact in rows:
        state = next((s for s in ("breach", "related", "no") if str(fact.get("recorded")).strip().lower().startswith(s)), "yes")
        (recorded if state in ("yes", "breach") else missing).append(f"{fact.get('rule')} ({fact.get('twin') or 'null'}: {state})")
    return recorded, missing


def forbidden_classes(answer: dict[str, Any], catalog: TwinCatalog) -> set[str]:
    """The classes whose objects the rule does not allow at all, according to the model."""
    listed = answer.get("forbidden")
    names = [n.strip().strip("<>") for n in listed if isinstance(n, str)] if isinstance(listed, list) else []
    iris = {n if n in catalog.terms else catalog.prefixes.get(n.partition(":")[0], "") + n.partition(":")[2] for n in names}
    return {iri for iri in iris if iri in catalog.terms}


class ConverseClient(Protocol):
    """Minimal protocol satisfied by `odos.llm.bedrock.BedrockClient` and offline test fakes."""

    def converse(
        self,
        system: str,
        user: str,
        *,
        max_tokens: int | None = None,
        temperature: float | None = None,
        history: list[tuple[str, str]] | None = None,
        cache_until: int | None = None,
        cache_history: bool = False,
    ) -> Any: ...


class ShaclGenerator(Protocol):
    """Stage 4 generator interface. A generator may have a `version` (str): shapes of another version are not reused."""

    def generate(
        self,
        bundle: RuleScoutBundle,
        data_graph: Graph,
        *,
        max_retries: int = 2,
    ) -> GeneratedShapeResult: ...


class RequestFailed(Exception):
    """The model gave no answer. That says nothing about the rule or its shape."""


class _Conversation:
    """The requests for one rule, with their token counts."""

    def __init__(self, client: ConverseClient, max_tokens: int, temperature: float) -> None:
        self._client, self._max_tokens, self._temperature = client, max_tokens, temperature
        self.history: list[tuple[str, str]] = []
        self.input_tokens = self.output_tokens = 0

    def ask(self, system: str, user: str, *, remember: bool = True) -> str:
        """One request. `remember`: part of the running conversation about the shape, not a question on its own. The next question of a conversation repeats
        all of it, so it is kept in the prompt cache. Raises `RequestFailed`."""
        try:
            response = self._client.converse(
                system, user, max_tokens=self._max_tokens, temperature=self._temperature,
                history=(self.history or None) if remember else None, cache_until=len(system), cache_history=remember)
        except Exception as exc:
            raise RequestFailed(str(exc)) from exc
        self.input_tokens += int(getattr(response, "input_tokens", 0) or 0)
        self.output_tokens += int(getattr(response, "output_tokens", 0) or 0)
        text = str(getattr(response, "text", ""))
        if remember:
            self.history += [("user", user), ("assistant", text)]
        return text


class _Unverified(Exception):
    """Why a shape cannot be verified, in words for the report."""


class BedrockShaclGenerator:
    """Writes the shape of a rule with a language model (see the module text). `use_examples=False` leaves out step 4."""

    def __init__(
        self,
        client: ConverseClient,
        *,
        max_tokens: int = 5000,
        temperature: float = 0.0,
        use_examples: bool = True,
    ) -> None:
        self._client = client
        self._max_tokens = max_tokens
        self._temperature = temperature
        self._use_examples = use_examples
        self._catalog: tuple[Graph, TwinCatalog] | None = None  # replaced as a whole: the rules of a run ask from several threads
        model = getattr(getattr(client, "config", None), "model_id", "")
        self.version = hashlib.sha256("\n".join((*_PROMPTS, str(model), str(use_examples))).encode("utf-8")).hexdigest()[:16]

    def generate(
        self,
        bundle: RuleScoutBundle,
        data_graph: Graph,
        *,
        max_retries: int = 2,
    ) -> GeneratedShapeResult:
        """`max_retries`: how often an unusable answer (no JSON, a shape that fails the gate) may be repaired."""
        talk = _Conversation(self._client, self._max_tokens, self._temperature)
        rule = build_shacl_user_prompt(bundle)
        logs: list[dict[str, Any]] = []

        def result(**fields: Any) -> GeneratedShapeResult:
            return GeneratedShapeResult(attempts=len(talk.history) // 2, inputTokens=talk.input_tokens,
                                        outputTokens=talk.output_tokens, attemptLogs=logs, **fields)

        try:
            data_graph = with_exact_numbers(data_graph)
            catalog = self._catalog_of(data_graph)
            catalog_text = "\n\nCATALOGUE OF THE TWIN\n\n" + self._shown(catalog, rule, talk, logs)
        except Exception as exc:
            return result(success=False, error=f"The classes of the twin could not be selected: {exc}")

        best: tuple[tuple[int, int], dict[str, Any], str, TechnicalGateResult, list[str]] | None = None  # rank, answer, shape, gate, results
        last_gate: TechnicalGateResult | None = None
        error: str | None = None
        examples: list[Example] | None = None
        agreed: list[str] = []  # conditions the twin does not record, according to both calls
        results: list[str] = []
        settled: dict[int, str] = {}  # decided in favour of the shape: example → the result this was about
        asked: set[str] = set()  # each contradiction is put to the model once for each version of the shape
        repairs, rounds, prompt = max_retries, CORRECTION_ROUNDS, rule
        while True:
            try:
                answer = _extract_json_object(talk.ask(SHACL_SYSTEM_PROMPT + catalog_text, prompt))
            except ValueError as exc:  # json.JSONDecodeError is one
                error = f"JSON parse error: {exc}"
                logs.append({"stage": "json_parse", "error": error})
                prompt = f"Your answer was not valid JSON ({exc}). Answer with the JSON object only."
            except Exception as exc:
                error = f"LLM call failed: {exc}"
                logs.append({"stage": "llm_call", "error": error})
                break
            else:
                if "decisions" in answer:
                    decisions = [d for d in answer["decisions"] or [] if isinstance(d, dict)]
                    logs.append({"stage": "decisions", "decisions": decisions})
                    decided = {int(d["example"]) for d in decisions if d.get("right") == "shape" and str(d.get("example")).isdigit()}
                    settled |= {n: results[n - 1] for n in decided if 0 < n <= len(results)}
                    if best is not None and not answer.get("shaclTurtle") and answer.get("checkable") is not False:
                        break  # every example was wrong, or the shape cannot be improved
                recorded, missing = requirement(answer)
                if answer.get("checkable") is False and recorded and "condition" not in asked:
                    logs.append({"stage": "refused_although_recorded", "requirement": recorded})
                    asked.add("condition")
                    prompt = CONDITION_PROMPT.replace("<<facts>>", "\n".join(f"- {r}" for r in recorded))
                    continue
                if answer.get("checkable") is False:
                    reason = str(answer.get("reasoning") or "").strip()
                    logs.append({"stage": "not_checkable", "reasoning": reason})
                    # after a shape that failed the check, or one that worked, it is a way out and no finding about the twin
                    final = best is None and not recorded and (last_gate is None or last_gate.passed)
                    return result(success=False, checkable=False, refusalFinal=final, reasoning=reason or None,
                                  error=reason or "The Digital Twin lacks the data this rule needs.")
                if missing and not recorded:
                    logs.append({"stage": "requirement_not_recorded", "requirement": missing})
                    if "requirement" in asked:
                        return result(success=False, checkable=False, refusalFinal=best is None and (last_gate is None or last_gate.passed),
                                      error="The Digital Twin does not record what the rule requires: " + "; ".join(missing))
                    asked.add("requirement")
                    prompt = REQUIREMENT_PROMPT.replace("<<facts>>", "\n".join(f"- {r}" for r in missing))
                    continue
                if recorded and all(r.endswith(": breach)") for r in recorded) and "breach" not in asked:
                    logs.append({"stage": "breach_tested", "requirement": recorded})
                    asked.add("breach")
                    prompt = BREACH_PROMPT.replace("<<facts>>", "\n".join(f"- {r}" for r in recorded))
                    continue
                turtle = str(answer.get("shaclTurtle") or "").strip()
                last_gate = run_technical_gate(data_graph, turtle) if turtle else TechnicalGateResult(
                    passed=False, syntaxValid=False, metaShaclValid=False, errors=["shaclTurtle is empty"])
                if last_gate.passed and (unknown := unknown_terms(Graph().parse(data=turtle, format="turtle"), catalog)):
                    last_gate = last_gate.model_copy(update={"passed": False, "errors": unknown})
                logs.append({"stage": "technical_gate", "passed": last_gate.passed, "targetCount": last_gate.targetCount,
                             "errors": last_gate.errors, "reasoning": answer.get("reasoning")})
                if last_gate.passed:
                    turtle = with_forbidden_classes(turtle, sorted(forbidden_classes(answer, catalog)))
                    unread = classes_without_a_check(Graph().parse(data=turtle, format="turtle"))
                    if unread and "presence" not in asked:
                        asked.add("presence")
                        logs.append({"stage": "nothing_read", "classes": sorted(unread)})
                        prompt = PRESENCE_PROMPT.replace("<<classes>>", ", ".join(f"<{c}>" for c in sorted(unread)))
                        continue
                    if examples is None:
                        writer = _Conversation(self._client, self._max_tokens, self._temperature)
                        try:
                            examples, also_open = self._examples(catalog_text, rule, writer, logs)
                            if examples and doubtful(examples, run_examples(turtle, examples, catalog, data_graph)):
                                logs.append({"stage": "examples_rechecked"})
                                again = self._decided_again(catalog_text, RECHECK_PROMPT, writer, logs)
                                examples = examples if again is None else again
                        except RequestFailed as exc:  # without the examples, a wrong shape would be kept for all later runs
                            error = f"LLM call failed: {exc}"
                            logs.append({"stage": "llm_call", "error": error})
                            break
                        finally:
                            talk.input_tokens += writer.input_tokens
                            talk.output_tokens += writer.output_tokens
                        if also_open and unrecorded(answer):
                            agreed, examples = unrecorded(answer), only_possible(examples)
                    agreed = [c for c in agreed if c.strip().lower() not in recorded_conditions(answer)]
                    turtle = with_unrecorded_conditions(turtle, unrecorded(answer) or agreed)
                    results = run_examples(turtle, examples, catalog, data_graph) if examples else []
                    open_cases = disagreements(examples, results, settled)
                    logs.append(log_entry(examples, results))
                    # fewest open disagreements first; a shape that looks at fewer objects has fewer confirmations
                    rank = (len(open_cases), -confirmations(examples, results))
                    if best is None or rank <= best[0]:
                        best = (rank, answer, turtle, last_gate, results)
                    if not open_cases or rounds == 0:
                        break
                    rounds -= 1
                    asked = set()  # the next answer is another analysis with another shape
                    prompt = disagreement_prompt(open_cases)
                    continue
                error = "; ".join(last_gate.errors)
                prompt = ("The shape failed the technical check:\n- " + "\n- ".join(last_gate.errors)
                          + "\nAnswer with the complete corrected JSON object with all keys of the first answer.")
            if repairs == 0:
                break
            repairs -= 1

        if best is None:
            return result(success=False, gateResult=last_gate, error=error or "SHACL generation failed after maximum retries.")
        _, answer, turtle, gate, results = best
        facts = [f for f in answer.get("facts") or [] if isinstance(f, dict)]
        against = opposites(examples or [], results, settled)
        return result(
            success=True,
            shaclTurtle=turtle,
            requiredPaths=[p for p in answer.get("requiredPaths") or [] if isinstance(p, str)],
            reasoning=str(answer.get("reasoning") or "").strip() or None,
            unitCheck="; ".join(f"{f.get('rule')}: {f.get('calculation')}" for f in facts if f.get("calculation")) or None,
            gateResult=gate,
            examples=[asdict(e) for e in examples or []],
            objections=list(against.values()),
            disputed=list(against),
        )

    def verify(self, bundle: RuleScoutBundle, data_graph: Graph, shacl_turtle: str, known: ShapeEvidence) -> tuple[ShapeEvidence, int, int]:
        """Compares a shape with the logic of its rule (`shape_verification`): the evidence and the tokens it took. `known` holds the
        examples from the generation. If a request fails, the evidence stays unchecked, so that a later run tries again."""
        talk = _Conversation(self._client, self._max_tokens, self._temperature)
        rule = bundle.triagedRule.rawRule
        try:
            evidence = self._evidence(bundle, rule, data_graph, shacl_turtle, known, talk)
        except _Unverified as exc:
            evidence = known.model_copy(update={"checked": True, "verified": False, "reasons": [str(exc)]})
        except Exception as exc:
            logger.warning("the shape of rule %s could not be checked: %s", bundle.triagedRule.ruleId, exc)
            evidence = known
        return evidence, talk.input_tokens, talk.output_tokens

    def _evidence(self, bundle: RuleScoutBundle, rule: dict[str, Any], data_graph: Graph, shacl_turtle: str, known: ShapeEvidence,
                  talk: _Conversation) -> ShapeEvidence:
        try:
            question = reading_request(build_shacl_user_prompt(bundle), rule)
        except NotReadable as exc:
            raise _Unverified(f"The logic of the rule cannot be evaluated: {exc}.") from exc
        examples, definitions = read_examples({"examples": known.examples}), [d.text for d in bundle.triagedRule.attachedDefinitions]
        against = {e.number: e for e in examples if e.number in known.disputed}
        dropped = self._unreliable(rule, definitions, list(against.values()), talk) if against else set()
        if known.objections and (not against or set(against) - dropped):
            left = next((o for n, o in zip(known.disputed, known.objections, strict=False) if n not in dropped), known.objections[0])
            raise _Unverified("The shape contradicts an example that was written from the text of the rule: " + left)

        data_graph = with_exact_numbers(data_graph)
        catalog = self._catalog_of(data_graph)
        answer, reading = self._reading(question, self._shown(catalog, question, talk, []), catalog, data_graph, rule, definitions, talk)
        try:
            results = compare_examples(rule, reading, catalog, examples)
        except NotReadable as exc:
            raise _Unverified(f"The rule could not be evaluated on an example: {exc}.") from exc
        contradicting = [e for e in examples if e.number not in dropped and results[e.number].agrees is False]
        if contradicting:
            dropped = dropped | self._unreliable(rule, definitions, contradicting, talk)
        examples = [e for e in examples if e.number not in dropped]
        if dropped and not confirmed_enough(results, dropped):
            raise _Unverified("Too many examples from the text of the rule are doubtful to confirm its logic with the others.")

        found = verify_shape(shacl_turtle, rule, reading, catalog, data_graph, examples)
        notes = unrecorded_conditions(Graph().parse(data=shacl_turtle, format="turtle")) if found.verified else []
        settled = read_conditions(_extract_json_object(talk.ask(CONDITIONS_SYSTEM_PROMPT, conditions_request(rule, notes), remember=False)), rule, notes) if notes else {}
        return known.model_copy(update={**vars(found), "checked": True, "reading": reading, "prefixes": catalog.prefixes, "facts": facts_read(answer),
                                        "conditions": settled})

    def _unreliable(self, rule: dict[str, Any], definitions: list[str], examples: list[Example], talk: _Conversation) -> set[int]:
        """The examples that an independent second look at the case decides the other way round."""
        text = talk.ask(JUDGE_SYSTEM_PROMPT, judge_request(rule, definitions, examples), remember=False)
        try:
            return unreliable(examples, _extract_json_object(text))
        except (ValueError, TypeError, AttributeError):
            return set()

    def _reading(self, question: str, shown: str, catalog: TwinCatalog, data_graph: Graph, rule: dict[str, Any], definitions: list[str],
                 talk: _Conversation) -> tuple[dict[str, Any], dict[str, Any]]:
        """The blind reading: the answer of the model and what a program can use of it. If it leaves something open, the model looks at it once
        more, and a last time if a program cannot use the second answer. The differences it still names between the twin and a fact are judged by a request
        of their own. None of them learns anything about shape, examples or results."""
        system = READING_SYSTEM_PROMPT + "\n\nCATALOGUE OF THE TWIN\n\n" + shown

        def usable(text: str) -> tuple[dict[str, Any], dict[str, Any], str]:
            try:
                answer = _extract_json_object(text)
                reading = usable_reading(answer, rule)
            except (ValueError, TypeError, AttributeError) as exc:
                raise _Unverified(f"The answer about the data of the twin was not usable: {exc}") from exc
            return answer, reading, " ".join(filter(None, [contradictory_facts(answer), check_reading(rule, reading, catalog, data_graph)]))

        found, asked = None, question
        for attempt in range(3):
            try:
                latest = usable(talk.ask(system, asked))
            except _Unverified as exc:
                if found is None and attempt == 2:
                    raise
                asked = review_request(str(exc))
                continue
            if found is None or found[2] or not latest[2]:
                found = latest
            if not latest[2] and (attempt or not needs_review(latest[0])):
                break
            asked = review_request(latest[2])
        assert found is not None
        answer, reading, _ = found
        cases = claimed_differences(answer)
        if cases:
            try:
                judged = _extract_json_object(talk.ask(DIFFERENCES_SYSTEM_PROMPT, differences_request(rule, definitions, answer, cases), remember=False))
                answer = without_refuted(answer, cases, judged)
                reading = usable_reading(answer, rule)
            except (ValueError, TypeError, AttributeError) as exc:
                logger.warning("the differences between twin and facts were not judged, they stay: %s", exc)
        return answer, without_unusable_facts(rule, reading, catalog, data_graph)

    def _catalog_of(self, data_graph: Graph) -> TwinCatalog:
        """The rules of one run ask for the same twin."""
        known = self._catalog
        if known is None or known[0] is not data_graph:
            known = self._catalog = (data_graph, build_twin_catalog(data_graph))
        return known[1]

    def _shown(self, catalog: TwinCatalog, rule: str, talk: _Conversation, logs: list[dict[str, Any]]) -> str:
        """The catalogue, or the part of a very large one that the model selects for the rule."""
        whole = catalog.text()
        if len(whole) <= MAX_CATALOG_CHARS:
            return whole
        listed = catalog.overview()
        answer = _extract_json_object(talk.ask(SELECT_SYSTEM_PROMPT + "\n\n" + listed, rule, remember=False))
        chosen = {catalog.classes[n - 1].key for n in answer.get("classes") or []
                  if isinstance(n, int) and 0 < n <= len(catalog.classes)}
        logs.append({"stage": "class_selection", "classes": sorted(chosen), "of": len(catalog.classes)})
        return catalog.text(chosen)[:MAX_CATALOG_CHARS]

    def _examples(self, catalog_text: str, rule: str, writer: _Conversation, logs: list[dict[str, Any]]) -> tuple[list[Example], bool]:
        """The examples, and whether their writer found a condition that the twin does not record. Written from the rule and the catalogue alone. If the answer
        is not usable, the shape is used without them."""
        if not self._use_examples:
            return [], False
        try:
            answer = _extract_json_object(writer.ask(EXAMPLES_SYSTEM_PROMPT + catalog_text, rule))
            examples = read_examples(answer)
        except RequestFailed:
            raise
        except Exception as exc:
            logger.warning("no test examples for a generated shape: %s", exc)
            logs.append({"stage": "examples", "error": str(exc)})
            return [], False
        if nothing_complies(examples):
            logs.append({"stage": "examples", "error": "no example complies with the rule"})
            examples = self._decided_again(catalog_text, COMPLIANT_PROMPT, writer, logs) or []
        return examples, names_open_condition(answer)

    def _decided_again(self, catalog_text: str, question: str, writer: _Conversation, logs: list[dict[str, Any]]) -> list[Example] | None:
        """The examples after their writer has decided about them again. None: no usable answer."""
        try:
            examples = read_examples(_extract_json_object(writer.ask(EXAMPLES_SYSTEM_PROMPT + catalog_text, question)))
        except RequestFailed:
            raise
        except Exception as exc:
            logger.warning("the test examples for a generated shape were not decided again: %s", exc)
            logs.append({"stage": "examples", "error": str(exc)})
            return None
        return [e for e in examples if e.expected != "possible violation"] if nothing_complies(examples) else examples


class UnconfiguredShaclGenerator:
    """Offline fallback placeholder when no Bedrock client is configured."""

    def generate(
        self,
        bundle: RuleScoutBundle,
        data_graph: Graph,
        *,
        max_retries: int = 2,
    ) -> GeneratedShapeResult:
        return GeneratedShapeResult(
            success=False,
            attempts=0,
            error="LLM SHACL generator is not configured in offline mode.",
        )
