"""Stage 4 (S3): a language model writes the SHACL shape of one rule; what can be checked about it is checked.

1. **Retrieval.** The model sees the whole twin as one compact catalogue (`twin_catalog`), not a few classes picked by word
   overlap. The catalogue stands in the cached part of the prompt, so the rules of one run share its cost.
2. **Analysis before the shape.** The answer states the objects, conditions, facts and units first and decides then whether
   the twin can answer the rule.
3. **Technical Gate.** Syntax, refused constructs (`shape_safety`), meta-SHACL, targets, SPARQL that can never report
   anything (`query_checks`), and a run on the twin in a process of its own. Errors go back to the model.
4. **Independent examples.** A second call writes small test data from the rule without seeing the shape. Where the shape
   gives another result, the model decides who is right and corrects the shape if need be (`shape_examples`).
5. **Conditions the twin does not record** stay with the shape as a note. Its violations are possible violations then. If both
   calls name such a condition independently of each other, a later correction cannot drop it.

None of this verifies the meaning of a shape: `CachedShape.verified` stays false.
"""

from __future__ import annotations

import hashlib
import json
import logging
from typing import Any, Protocol

import pyshacl
from rdflib import Graph, Namespace

from odos.validation.shacl.completeness import check_completeness
from odos.validation.shacl.isolated import run_isolated
from odos.validation.shacl.missing_values import recheck_violations
from odos.validation.shacl.models import GeneratedShapeResult, TechnicalGateResult
from odos.validation.shacl.query_checks import query_mistakes, unknown_terms
from odos.validation.shacl.shacl_executor import TargetQueryError, count_shape_targets, with_unrecorded_conditions
from odos.validation.shacl.shape_examples import (
    DISAGREEMENT_PROMPT,
    EXAMPLES_SYSTEM_PROMPT,
    Example,
    confirmations,
    disagreement_prompt,
    disagreements,
    log_entry,
    names_open_condition,
    only_possible,
    read_examples,
    run_examples,
)
from odos.validation.shacl.shape_safety import refused_constructs
from odos.validation.shacl.sparql_semantics import with_exact_numbers
from odos.validation.shacl.twin_catalog import TwinCatalog, build_twin_catalog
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
 "facts": [{"rule": "value the rule needs, with unit", "twin": "class and property path that records it, or null", "difference": "how the recorded value differs in meaning from the value the rule needs, or none", "calculation": "how the needed value is calculated from the properties, with unit conversion, or none"}],
 "checkable": true | false,
 "reasoning": "two sentences for the user: what is checked, or which data is missing; name every condition that the twin does not record",
 "requiredPaths": ["prefix:Class|prefix:property/prefix:property"],
 "shaclTurtle": "the shape in Turtle, or an empty string"
}

Deciding `checkable`
- Compare meanings, not words; the twin may use another language or other terms than the rule. A property that only sounds similar (a type instead of a serial number, a planned instead of an actual value, a neighbouring duty) does not record the fact.
- true when the twin records the objects and the value the rule limits. A legal category (for example a room people stay in) is recorded when the classes or properties allow a sound decision for each object.
- A value that the twin records in parts is recorded: calculate or compare it (the difference of two levels, a sum over linked objects, one date before another).
- false when the value or the objects are not recorded. No proxies: if a `difference` remains after the calculation, find the right properties or answer false.
- A condition the twin does record must be part of the shape. A condition the twin does not record is no reason for false: list it with "twin": null and leave it out of the query. Every violation is then reported as possible only, so list with null exactly the conditions and exceptions that the text states, that can differ between the objects of the shape and whose truth the twin leaves open. Not conditions: the role of whoever has the duty (importer, operator), a legal category that the classes of the twin already decide, a condition or an exception that the twin states in some form, if only without details (check what it states), and "none stated".
- A part of the requirement that the twin does not record is not a condition either. Check the recorded parts and name the rest in `reasoning`. Never report an object that meets everything the twin records of the requirement.

Writing the shape
- Target exactly the objects of the rule: several `sh:targetClass` where several classes are meant, or `sh:target [ a sh:SPARQLTarget ; sh:select "SELECT ?this WHERE {...}" ]`.
- One value and one limit: `sh:property`. Several values, conditions or exceptions: `sh:sparql` with `sh:select` that returns `$this` (and `?value`) for violating objects only.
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

MAX_CATALOG_CHARS = 100_000
"""About 35,000 tokens. The catalogue of a larger twin is reduced to the classes the model selects for the rule."""
GATE_TIME_LIMIT_S = 30.0
CORRECTION_ROUNDS = 2
_PROMPTS = (SHACL_SYSTEM_PROMPT, SELECT_SYSTEM_PROMPT, EXAMPLES_SYSTEM_PROMPT, DISAGREEMENT_PROMPT)


def _dry_run(payload: dict[str, str]) -> list[str]:
    """The shape on the twin, with the check for missing data, as the executor runs them afterwards. pySHACL returns some
    failures (e.g. an invalid sub-select) instead of raising them."""
    data_graph = with_exact_numbers(Graph().parse(data=payload["data"], format="nt"))
    shape_graph = with_exact_numbers(Graph().parse(data=payload["shape"], format="turtle"))
    _, report, text = pyshacl.validate(
        data_graph=data_graph, shacl_graph=shape_graph, inference="none", abort_on_first=False, meta_shacl=False, advanced=True)
    if not isinstance(report, Graph):
        return [f"Gate 4 (pySHACL runtime dry-run failed): {text}"]
    check_completeness(data_graph, shape_graph)
    recheck_violations(data_graph, shape_graph, set(report.objects(None, SH.focusNode)))
    return []


def run_technical_gate(
    data_graph: Graph,
    shacl_turtle: str,
    *,
    dry_run_timeout_s: float = GATE_TIME_LIMIT_S,
) -> TechnicalGateResult:
    """The technical checks before a shape may enter the cache. They say nothing about its meaning."""
    errors: list[str] = []
    shape_graph = Graph()

    # Gate 1: Turtle syntax parse
    try:
        shape_graph.parse(data=shacl_turtle, format="turtle")
    except Exception as exc:
        return TechnicalGateResult(
            passed=False,
            syntaxValid=False,
            metaShaclValid=False,
            dryRunValid=False,
            targetCount=0,
            errors=[f"Gate 1 (Turtle syntax error): {exc}"],
        )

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
        )

    data_graph, shape_graph = with_exact_numbers(data_graph), with_exact_numbers(shape_graph)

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

    # Gate 4: a run on the twin in a process of its own
    dry_run_ok = False
    if meta_ok and target_count > 0 and not errors:
        payload = {"data": data_graph.serialize(format="nt"), "shape": shape_graph.serialize(format="turtle")}
        try:
            errors.extend(run_isolated(_dry_run, payload, dry_run_timeout_s))
            dry_run_ok = not errors
        except TimeoutError:
            errors.append(
                f"Gate 4 (Timeout): pySHACL / SPARQL dry-run exceeded {dry_run_timeout_s:.0f}s "
                "(likely unbounded SPARQL Cartesian product). Simplify the SPARQL query or use sh:property."
            )
        except RuntimeError as exc:
            errors.append(f"Gate 4 (pySHACL runtime dry-run failed): {exc}")

    return TechnicalGateResult(
        passed=meta_ok and target_count > 0 and dry_run_ok and not errors,
        syntaxValid=True,
        metaShaclValid=meta_ok,
        dryRunValid=dry_run_ok,
        targetCount=target_count,
        errors=errors,
    )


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


class _Conversation:
    """The requests for one rule, with their token counts."""

    def __init__(self, client: ConverseClient, max_tokens: int, temperature: float) -> None:
        self._client, self._max_tokens, self._temperature = client, max_tokens, temperature
        self.history: list[tuple[str, str]] = []
        self.input_tokens = self.output_tokens = 0

    def ask(self, system: str, user: str, *, remember: bool) -> str:
        """One request. `remember`: part of the running conversation about the shape, not a question on its own."""
        response = self._client.converse(
            system, user, max_tokens=self._max_tokens, temperature=self._temperature,
            history=(self.history or None) if remember else None, cache_until=len(system))
        self.input_tokens += int(getattr(response, "input_tokens", 0) or 0)
        self.output_tokens += int(getattr(response, "output_tokens", 0) or 0)
        text = str(getattr(response, "text", ""))
        if remember:
            self.history += [("user", user), ("assistant", text)]
        return text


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
        self._catalog: tuple[Graph, TwinCatalog] | None = None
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

        best: tuple[tuple[int, int], dict[str, Any], str, TechnicalGateResult] | None = None  # rank, answer, shape, gate
        last_gate: TechnicalGateResult | None = None
        error: str | None = None
        examples: list[Example] | None = None
        agreed: list[str] = []  # conditions the twin does not record, according to both calls
        settled: set[int] = set()
        repairs, rounds, prompt = max_retries, CORRECTION_ROUNDS, rule
        while True:
            try:
                answer = _extract_json_object(talk.ask(SHACL_SYSTEM_PROMPT + catalog_text, prompt, remember=True))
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
                    if best is not None and not answer.get("shaclTurtle") and answer.get("checkable") is not False:
                        break  # every example was wrong, or the shape cannot be improved
                    settled |= decided
                if answer.get("checkable") is False:
                    reason = str(answer.get("reasoning") or "").strip()
                    logs.append({"stage": "not_checkable", "reasoning": reason})
                    return result(success=False, checkable=False, reasoning=reason or None,
                                  error=reason or "The Digital Twin lacks the data this rule needs.")
                turtle = str(answer.get("shaclTurtle") or "").strip()
                last_gate = run_technical_gate(data_graph, turtle) if turtle else TechnicalGateResult(
                    passed=False, syntaxValid=False, metaShaclValid=False, errors=["shaclTurtle is empty"])
                if last_gate.passed and (unknown := unknown_terms(Graph().parse(data=turtle, format="turtle"), catalog)):
                    last_gate = last_gate.model_copy(update={"passed": False, "errors": unknown})
                logs.append({"stage": "technical_gate", "passed": last_gate.passed, "targetCount": last_gate.targetCount,
                             "errors": last_gate.errors, "reasoning": answer.get("reasoning")})
                if last_gate.passed:
                    if examples is None:
                        examples, also_open = self._examples(catalog_text, rule, talk, logs)
                        if also_open and unrecorded(answer):
                            agreed, examples = unrecorded(answer), only_possible(examples)
                    turtle = with_unrecorded_conditions(turtle, unrecorded(answer) or agreed)
                    results = run_examples(turtle, examples, catalog, data_graph) if examples else []
                    open_cases = disagreements(examples, results, settled)
                    logs.append(log_entry(examples, results))
                    # fewest open disagreements first; a shape that looks at fewer objects has fewer confirmations
                    rank = (len(open_cases), -confirmations(examples, results))
                    if best is None or rank <= best[0]:
                        best = (rank, answer, turtle, last_gate)
                    if not open_cases or rounds == 0:
                        break
                    rounds -= 1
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
        _, answer, turtle, gate = best
        facts = [f for f in answer.get("facts") or [] if isinstance(f, dict)]
        return result(
            success=True,
            shaclTurtle=turtle,
            requiredPaths=[p for p in answer.get("requiredPaths") or [] if isinstance(p, str)],
            reasoning=str(answer.get("reasoning") or "").strip() or None,
            unitCheck="; ".join(f"{f.get('rule')}: {f.get('calculation')}" for f in facts if f.get("calculation")) or None,
            gateResult=gate,
        )

    def _catalog_of(self, data_graph: Graph) -> TwinCatalog:
        """The rules of one run ask for the same twin."""
        if self._catalog is None or self._catalog[0] is not data_graph:
            self._catalog = (data_graph, build_twin_catalog(data_graph))
        return self._catalog[1]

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

    def _examples(self, catalog_text: str, rule: str, talk: _Conversation, logs: list[dict[str, Any]]) -> tuple[list[Example], bool]:
        """The examples, and whether their writer found a condition that the twin does not record. Written from the rule and the catalogue alone. Without examples the shape is used as it is: they only improve it."""
        if not self._use_examples:
            return [], False
        try:
            answer = _extract_json_object(talk.ask(EXAMPLES_SYSTEM_PROMPT + catalog_text, rule, remember=False))
            return read_examples(answer), names_open_condition(answer)
        except Exception as exc:
            logger.warning("no test examples for a generated shape: %s", exc)
            logs.append({"stage": "examples", "error": str(exc)})
            return [], False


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
