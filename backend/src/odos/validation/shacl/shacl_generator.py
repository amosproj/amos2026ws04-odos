"""Stage 4 (S3): Bedrock LLM SHACL / SHACL-SPARQL Generator & 4-Step Technical Gate.

On a cache miss, prompts AWS Bedrock (Claude via `odos.llm.bedrock.BedrockClient`)
with ONE rule + its Top-k Pattern Cards + compact sample Turtle triples (~1.5k tokens).
Every generated SHACL shape is immediately verified through a 4-step Technical Gate. Before anything runs, shapes with network
access or terms that are not evaluated here are refused (`shape_safety`):
  1. RDFLib Turtle syntax parse
  2. W3C meta-SHACL validation (`meta_shacl=True`)
  3. Anti-vacuous-pass target check (`target_count > 0` on the real Twin graph)
  4. Live `pyshacl.validate` dry-run on the Twin graph (catches SHACL-SPARQL runtime errors)

If any gate fails, exact diagnostics are fed back via multi-turn `history` for up to
`max_retries` (default 2) self-repair attempts. Only shapes passing all 4 gates are
eligible to enter the reusable Shape Cache.
"""

from __future__ import annotations

import json
import re
import subprocess
import sys
from typing import Any, Protocol

import pyshacl
from rdflib import Graph, Namespace

from odos.validation.shacl.models import GeneratedShapeResult, TechnicalGateResult
from odos.validation.shacl.shacl_executor import TargetQueryError, count_shape_targets
from odos.validation.shacl.shape_safety import refused_constructs
from odos.validation.shared.models import RuleScoutBundle
from odos.validation.shared.triage_scout import is_rule_v3

SH = Namespace("http://www.w3.org/ns/shacl#")
_FENCE_RE = re.compile(r"```(?:json)?\s*(\{.*\})\s*```", re.DOTALL | re.IGNORECASE)
_SPARQL_FILTER_RE = re.compile(r"FILTER\s*\((?:[^()]*|\([^()]*\))*\)\s*\.?", re.IGNORECASE)

SHACL_SYSTEM_PROMPT = """\
You are an expert W3C SHACL and SHACL-SPARQL compliance engineer for BIM / Digital Twin RDF graphs.

Given ONE legal rule (ODOS Rule JSON 2.0 or 3.0) and the Top-k structural Pattern Cards + real sample triples
extracted from a customer's Digital Twin, synthesize ONE executable W3C SHACL (or SHACL-SPARQL) shape
in Turtle syntax that checks the rule against the exact classes, predicates, and datatypes present in the Twin.

STRICT RULES:
1. Return ONLY a single JSON object (no surrounding prose) with these keys:
   {
     "checkable": true | false,
     "reasoning": "Concise explanation of the class/predicate mapping or why data is missing.",
     "requiredPaths": ["<classIri>|<predicate path>", ...],
     "unitCheck": "Verify unit/datatype alignment (e.g. meters xsd:double vs rule unit m).",
     "shaclTurtle": "@prefix sh: <http://www.w3.org/ns/shacl#> . ..."
   }
2. NEVER invent classes, predicates, or namespaces that do not appear in the provided Pattern Cards / sample triples.
   If the Twin genuinely lacks the properties needed to evaluate the rule, set "checkable": false and "shaclTurtle": "".
3. Use `sh:targetClass` matching an EXACT class IRI from the Twin (or `sh:target [ a sh:SPARQLTarget ; sh:select "..." ]`
   when nodes share a generic class like `bot:Element` and must be filtered by `owl:sameAs` / IFC local name).
4. For simple 1-hop numeric/boolean checks, use standard `sh:property` (`sh:minInclusive`, `sh:maxInclusive`, `sh:hasValue`, etc.).
5. For multi-hop derived geometry (e.g. bounding-box `y-max - y-min` or area per student `area / count`), use `sh:sparql`
   with `sh:select` returning `$this` and `?value` ONLY for violating nodes, and include `sh:prefixes` or full IRIs inside SPARQL.
6. Every shape MUST include a clear human-readable `sh:message` citing the rule ID/citation.
7. Ensure all numeric literal datatypes match the Twin's XSD datatype (e.g. `xsd:double` vs `xsd:decimal`) or cast cleanly with `xsd:double(...)` in SPARQL.
8. For Rule JSON 3.0 inputs: `require` is an expression AST (using shared `v3Context.entities` and `v3Context.facts` with units). If `modality` is `"must_not"`, `require` describes the FORBIDDEN state (so flag nodes matching it as violations). Respect `when`, `v3Context.scopes`, `exceptions`, and `v3Context.derogations` when relevant predicates exist in the Twin.
9. PRAGMATIC BIM MAPPING (CRITICAL): Real-world BIM/LBD models rarely encode statutory legal boolean flags (such as `ist_aufenthaltsraum`, `ist_notwendige_treppe`, `ist_wohnungseingangstuer`, or building-class exceptions like `gebaeudeklasse_1_2`). When the Twin DOES contain the core physical class AND the core physical measurement/attribute (e.g., `bot:Space` with `props:height` / `props:unboundedHeight` / `props:area`, `Door` with `props:width` / `overallWidth`, `Window` with `overallWidth` / `overallHeight`, `Wall` with `fireRating` / `isExternal`), DO set `"checkable": true` and synthesize the executable SHACL check across the physical class instances (note any unchecked legal-scope or exception assumption briefly in `reasoning` and `sh:message`). Set `"checkable": false` ONLY when the core physical measurement/property or target class itself is genuinely absent from the Twin.
"""


def _check_sparql_body_bindings(data_graph: Graph, shape_graph: Graph) -> list[str]:
    """Gate 4b: verify every `sh:sparql` constraint body binds > 0 rows on the Twin with FILTER removed."""
    issues: list[str] = []
    for _, _, sparql_node in shape_graph.triples((None, SH.sparql, None)):
        select_lit = shape_graph.value(sparql_node, SH.select)
        if select_lit is None:
            continue
        prefixes: list[str] = []
        for pref_root in shape_graph.objects(sparql_node, SH.prefixes):
            for decl in shape_graph.objects(pref_root, SH.declare):
                pfx = shape_graph.value(decl, SH.prefix)
                ns = shape_graph.value(decl, SH.namespace)
                if pfx is not None and ns is not None:
                    prefixes.append(f"PREFIX {pfx}: <{ns}>")

        # Also inherit Turtle-level prefixes if not declared via sh:prefixes.
        declared_names = {p.split()[1].rstrip(":") for p in prefixes}
        for ns_pfx, ns_uri in shape_graph.namespaces():
            if ns_pfx and ns_pfx not in declared_names:
                prefixes.append(f"PREFIX {ns_pfx}: <{ns_uri}>")

        probe_body = str(select_lit).replace("$this", "?this")
        probe_body = _SPARQL_FILTER_RE.sub("", probe_body)
        if not re.search(r"\bLIMIT\s+\d+\b", probe_body, re.IGNORECASE):
            probe_body = probe_body.rstrip() + "\nLIMIT 1"
        probe_query = "\n".join(prefixes) + "\n" + probe_body
        try:
            has_row = next(iter(data_graph.query(probe_query)), None) is not None
        except Exception:
            # Let Gate 4's real pySHACL execution report any syntax errors.
            continue
        if not has_row:
            issues.append(
                "Gate 4b (Anti-empty-SPARQL-body): sh:sparql WHERE clause bound 0 rows on the Twin graph "
                "even after removing FILTER. Check the exact multi-hop predicate path in sampleTurtle."
            )
    return issues


def _dry_run(data_graph: Graph, shape_graph: Graph) -> list[str]:
    """Gate 4 + 4b in this process. pySHACL returns some failures (e.g. an invalid sub-select) instead of raising them."""
    _, report, text = pyshacl.validate(
        data_graph=data_graph,
        shacl_graph=shape_graph,
        inference="none",
        abort_on_first=False,
        meta_shacl=False,
        advanced=True,
    )
    if not isinstance(report, Graph):
        return [f"Gate 4 (pySHACL runtime dry-run failed): {text}"]
    return _check_sparql_body_bindings(data_graph, shape_graph)


_GATE4_SUBPROCESS_SCRIPT = """
import json, sys
from rdflib import Graph
from odos.validation.shacl.shacl_generator import _dry_run

payload = json.loads(sys.stdin.read())
dg = Graph()
dg.parse(data=payload["data_nt"], format="nt")
sg = Graph()
sg.parse(data=payload["shacl_ttl"], format="turtle")

print(json.dumps({"issues": _dry_run(dg, sg)}))
"""


def _run_gate4_isolated(data_graph: Graph, shacl_turtle: str, timeout_s: float) -> list[str]:
    """Run Gate 4 + 4b in an isolated subprocess with a hard kill timeout to prevent SPARQL hangs/OOM."""
    payload = json.dumps(
        {
            "data_nt": data_graph.serialize(format="nt"),
            "shacl_ttl": shacl_turtle,
        }
    )
    proc = subprocess.run(
        [sys.executable, "-c", _GATE4_SUBPROCESS_SCRIPT],
        input=payload,
        text=True,
        capture_output=True,
        timeout=timeout_s,
        check=False,
    )
    if proc.returncode != 0:
        err = (proc.stderr or proc.stdout or "Unknown pySHACL subprocess error").strip()
        raise RuntimeError(err.splitlines()[-1] if err else "Unknown pySHACL subprocess error")
    out = json.loads(proc.stdout.strip().splitlines()[-1])
    return [str(x) for x in out.get("issues", [])]


def run_technical_gate(
    data_graph: Graph,
    shacl_turtle: str,
    *,
    dry_run_timeout_s: float = 15.0,
) -> TechnicalGateResult:
    """4-step automated verification before any shape may enter the Shape Cache."""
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

    # Gate 4: Live pySHACL dry-run execution + Gate 4b anti-empty-SPARQL-body probe
    dry_run_ok = False
    if meta_ok and target_count > 0:
        try:
            if dry_run_timeout_s > 0 and len(data_graph) >= 100:
                sparql_issues = _run_gate4_isolated(data_graph, shacl_turtle, dry_run_timeout_s)
            else:
                sparql_issues = _dry_run(data_graph, shape_graph)
            if sparql_issues:
                errors.extend(sparql_issues)
            else:
                dry_run_ok = True
        except subprocess.TimeoutExpired:
            errors.append(
                f"Gate 4 (Timeout): pySHACL / SPARQL dry-run exceeded {dry_run_timeout_s:.0f}s "
                "(likely unbounded SPARQL Cartesian product). Simplify the SPARQL query or use sh:property."
            )
        except Exception as exc:
            errors.append(f"Gate 4 (pySHACL runtime dry-run failed): {exc}")

    return TechnicalGateResult(
        passed=meta_ok and target_count > 0 and dry_run_ok and not errors,
        syntaxValid=True,
        metaShaclValid=meta_ok,
        dryRunValid=dry_run_ok,
        targetCount=target_count,
        errors=errors,
    )


def _filter_used_required_paths(shacl_turtle: str, candidate_paths: list[str]) -> list[str]:
    """Keep only `classIri|predicatePath` entries whose predicate local names actually appear in `shacl_turtle`."""
    used: list[str] = []
    for cp in candidate_paths:
        if "|" not in cp:
            continue
        _, pred_path = cp.split("|", 1)
        leaf_pred = pred_path.split("/")[-1].strip()
        leaf_local = leaf_pred.split(":", 1)[-1]
        if leaf_local and leaf_local in shacl_turtle:
            used.append(cp)
    return used or candidate_paths


def _extract_json_object(raw_text: str) -> dict[str, Any]:
    text = raw_text.strip()
    m = _FENCE_RE.search(text)
    if m:
        text = m.group(1).strip()
    else:
        start = text.find("{")
        end = text.rfind("}")
        if start != -1 and end > start:
            text = text[start : end + 1]
    parsed = json.loads(text)
    if not isinstance(parsed, dict):
        raise ValueError("Model response JSON root must be an object.")
    return parsed


def build_shacl_user_prompt(bundle: RuleScoutBundle) -> str:
    """Build a compact ~1.5k-token prompt containing 1 rule (2.0 or 3.0) + defs + Top-k Pattern Cards."""
    rule = bundle.triagedRule.rawRule
    if is_rule_v3(rule):
        compact_rule: dict[str, Any] = {
            "id": rule.get("id"),
            "schemaVersion": "3.0",
            "title": rule.get("title"),
            "text": rule.get("text"),
            "type": rule.get("type"),
            "modality": rule.get("modality"),
            "subject": rule.get("subject"),
            "when": rule.get("when"),
            "require": rule.get("require"),
            "exceptions": rule.get("exceptions"),
            "src": rule.get("src"),
            "v3Context": rule.get("_v3Context"),
        }
    else:
        compact_rule = {
            "id": rule.get("id"),
            "citation": (rule.get("source") or {}).get("citation"),
            "classification": rule.get("classification"),
            "applicability": rule.get("applicability"),
            "requirements": rule.get("requirements"),
            "requirementExpression": rule.get("requirementExpression"),
            "exceptions": rule.get("exceptions"),
        }

    defs_block = [
        {"term": d.term, "citation": d.citation, "text": d.text}
        for d in bundle.triagedRule.attachedDefinitions
    ]

    cards_block = []
    for m in bundle.matches:
        c = m.patternCard
        one_hop = sorted((p for p in c.paths if p.hopCount == 1), key=lambda p: p.path)[:60]
        multi_hop = sorted((p for p in c.paths if p.hopCount > 1), key=lambda p: (p.hopCount, p.path))
        selected_paths = one_hop + multi_hop[: max(0, 25 - len(one_hop))]
        cards_block.append(
            {
                "classIri": c.classIri,
                "classLabel": c.classLabel,
                "instanceCount": c.instanceCount,
                "paths": [
                    {"path": p.path, "hops": p.hopCount, "datatypes": p.datatypes, "samples": p.sampleValues}
                    for p in selected_paths
                ],
                "sampleEntityIri": c.sampleEntityIri,
                "sampleTurtle": c.sampleTurtle,
            }
        )

    payload = {
        "rule": compact_rule,
        "attachedDefinitions": defs_block,
        "candidateTwinPatternCards": cards_block,
    }
    return (
        "Synthesize ONE W3C SHACL / SHACL-SPARQL shape (in JSON format as specified in the system prompt) "
        "for the following rule and Digital Twin Pattern Cards:\n\n"
        + json.dumps(payload, indent=2, ensure_ascii=False)
    )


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
    ) -> Any: ...


class ShaclGenerator(Protocol):
    """Stage 4 generator interface."""

    def generate(
        self,
        bundle: RuleScoutBundle,
        data_graph: Graph,
        *,
        max_retries: int = 2,
    ) -> GeneratedShapeResult: ...


class BedrockShaclGenerator:
    """AWS Bedrock SHACL generator with 4-step Technical Gate & bounded self-repair loop."""

    def __init__(
        self,
        client: ConverseClient,
        *,
        max_tokens: int = 2048,
        temperature: float = 0.0,
    ) -> None:
        self._client = client
        self._max_tokens = max_tokens
        self._temperature = temperature

    def generate(
        self,
        bundle: RuleScoutBundle,
        data_graph: Graph,
        *,
        max_retries: int = 2,
    ) -> GeneratedShapeResult:
        if not bundle.matches:
            return GeneratedShapeResult(
                success=False,
                checkable=False,
                attempts=0,
                error="Hybrid RAG Scout found 0 candidate Pattern Cards in this Twin for the rule.",
            )

        initial_prompt = build_shacl_user_prompt(bundle)
        history: list[tuple[str, str]] = []
        current_prompt = initial_prompt
        total_in = 0
        total_out = 0
        attempt_logs: list[dict[str, Any]] = []
        last_gate: TechnicalGateResult | None = None
        last_error: str | None = None

        for attempt in range(1, max_retries + 2):
            try:
                resp = self._client.converse(
                    SHACL_SYSTEM_PROMPT,
                    current_prompt,
                    max_tokens=self._max_tokens,
                    temperature=self._temperature,
                    history=history or None,
                )
            except Exception as exc:
                last_error = f"LLM call failed on attempt {attempt}: {exc}"
                attempt_logs.append({"attempt": attempt, "stage": "llm_call", "error": last_error})
                break

            raw_text = str(getattr(resp, "text", ""))
            total_in += int(getattr(resp, "input_tokens", 0) or 0)
            total_out += int(getattr(resp, "output_tokens", 0) or 0)

            try:
                parsed = _extract_json_object(raw_text)
            except Exception as exc:
                last_error = f"JSON parse error: {exc}"
                attempt_logs.append({"attempt": attempt, "stage": "json_parse", "error": last_error})
                history.append(("user", current_prompt))
                history.append(("assistant", raw_text))
                current_prompt = (
                    f"Your previous answer was not valid JSON ({exc}). "
                    "Return ONLY the raw JSON object with keys checkable, reasoning, requiredPaths, unitCheck, shaclTurtle."
                )
                continue

            checkable = bool(parsed.get("checkable", True))
            reasoning = str(parsed.get("reasoning") or "").strip() or None
            unit_check = str(parsed.get("unitCheck") or "").strip() or None
            req_paths = [str(p) for p in (parsed.get("requiredPaths") or []) if isinstance(p, str)]
            shacl_ttl = str(parsed.get("shaclTurtle") or "").strip()

            if not checkable:
                attempt_logs.append({"attempt": attempt, "stage": "not_checkable", "reasoning": reasoning})
                return GeneratedShapeResult(
                    success=False,
                    checkable=False,
                    reasoning=reasoning,
                    unitCheck=unit_check,
                    attempts=attempt,
                    inputTokens=total_in,
                    outputTokens=total_out,
                    attemptLogs=attempt_logs,
                    error=reasoning or "LLM determined the Digital Twin lacks required properties for this rule.",
                )

            if not shacl_ttl:
                last_error = "Model returned checkable=true but an empty shaclTurtle."
                attempt_logs.append({"attempt": attempt, "stage": "empty_shacl", "error": last_error})
                history.append(("user", current_prompt))
                history.append(("assistant", raw_text))
                current_prompt = (
                    "You returned checkable=true with an empty shaclTurtle. "
                    "Either provide a complete valid Turtle SHACL shape or set checkable=false."
                )
                continue

            gate = run_technical_gate(data_graph, shacl_ttl)
            last_gate = gate
            attempt_logs.append(
                {
                    "attempt": attempt,
                    "stage": "technical_gate",
                    "passed": gate.passed,
                    "targetCount": gate.targetCount,
                    "errors": gate.errors,
                    "reasoning": reasoning,
                }
            )

            if gate.passed:
                filtered_paths = _filter_used_required_paths(shacl_ttl, bundle.candidatePaths)
                # Also filter LLM-provided requiredPaths to entries that exist in Twin's candidatePaths when possible.
                valid_set = set(bundle.candidatePaths)
                normalized_req = [p for p in req_paths if p in valid_set]
                return GeneratedShapeResult(
                    success=True,
                    checkable=True,
                    shaclTurtle=shacl_ttl,
                    requiredPaths=normalized_req or filtered_paths,
                    reasoning=reasoning,
                    unitCheck=unit_check,
                    attempts=attempt,
                    inputTokens=total_in,
                    outputTokens=total_out,
                    gateResult=gate,
                    attemptLogs=attempt_logs,
                )

            last_error = "; ".join(gate.errors)
            history.append(("user", current_prompt))
            history.append(("assistant", raw_text))
            current_prompt = (
                "The generated SHACL shape failed automated verification:\n"
                + "\n".join(f"- {e}" for e in gate.errors)
                + "\n\nFix the SHACL shape using ONLY exact IRIs/predicates from the provided sample triples, "
                "or set checkable=false if the Twin does not contain the needed properties. Return ONLY the JSON object."
            )

        return GeneratedShapeResult(
            success=False,
            checkable=True,
            attempts=len(attempt_logs),
            inputTokens=total_in,
            outputTokens=total_out,
            gateResult=last_gate,
            attemptLogs=attempt_logs,
            error=last_error or "SHACL generation failed after maximum retries.",
        )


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
