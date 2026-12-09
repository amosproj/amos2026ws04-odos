"""Compare rule extraction plans of Legal JSON documents under several answer limits and safety factors (offline, no
requests, nothing written unless `--json` is given).

    PYTHONPATH=src .venv/bin/python scripts/plan_extraction_budgets.py doc.json [...] \
        --config 32000:0.5 --config 64000:0.375 --config 64000:0.5 [--json out.json]

`--config MAX_TOKENS:FACTOR` plans with the budget `MAX_TOKENS × FACTOR` (`ODOS_BEDROCK_MAX_TOKENS`,
`ODOS_RULE_EXTRACTION_OUTPUT_FACTOR`). Per document and configuration it prints the targets, the targets over the
budget, the largest estimated answer, the targets whose answer would exceed the answer limit if it were `--worst-ratio`
times its estimate (the largest ratio of the calibration), the estimated input of all initial requests and how much of
it is repeated prompt and context rather than the text the targets own, and the planned source coverage. Estimates
only: an answer may still be longer than any of them."""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from odos.llm.bedrock import BedrockConfig
from odos.llm.chunking.chunk_planner import plan_chunks
from odos.llm.extraction.request_context import prepare_chunk
from odos.llm.chunking.chunk_planner import Budget, describe
from odos.llm.errors import DocumentTooLargeError, NotApplicableError
from odos.llm.chunking.scope import estimate_tokens
from odos.rule_extraction_jobs import _vocabulary
from odos.llm.extraction import prompt
from odos.llm.extraction.runner import MAX_RECOVERY_TARGETS


def plan_statistics(legal: dict, max_tokens: int, factor: float, worst_ratio: float) -> dict:
    config = BedrockConfig(max_tokens=max_tokens)
    budget = Budget.of(config, {"ODOS_RULE_EXTRACTION_OUTPUT_FACTOR": str(factor)})
    scoped, chunks = plan_chunks(legal, None, budget)
    plan = describe(scoped, chunks, budget)
    system = prompt.system_prompt(legal, _vocabulary(None).prompt_text())
    inputs, own, blocked, skipped = [], 0, 0, 0
    for chunk in chunks:
        try:
            request, _ = prepare_chunk(legal, chunk, config, system)
        except NotApplicableError:
            skipped += 1
            continue
        except DocumentTooLargeError:
            blocked += 1
            continue
        inputs.append(estimate_tokens(system) + estimate_tokens(prompt.user_message(request.user)))
        own += chunk.estimate.get("inputTokens", 0)
    estimates = [c.estimate.get("outputTokens", 0) for c in chunks]
    total_input = sum(inputs)
    return {"maxTokens": max_tokens, "factor": factor, "budget": budget.output_tokens, "targets": len(chunks),
            "byKind": plan["byKind"], "overBudget": len(plan["overBudget"]),
            "largestEstimate": max(estimates, default=0),
            "atRiskAtWorstRatio": sum(e * worst_ratio > max_tokens for e in estimates),
            "estimatedOutputEnvelope": sum(estimates), "initialRequests": len(inputs), "notApplicable": skipped,
            "blocked": blocked, "worstCaseRequests": len(inputs) + MAX_RECOVERY_TARGETS,
            "estimatedInputTokens": total_input, "ownTextInputTokens": own,
            "contextOverheadShare": round(1 - own / total_input, 3) if total_input else None,
            "plannedMissing": len(plan["sourceCoverage"]["missing"]),
            "plannedOverlapping": len(plan["sourceCoverage"]["overlapping"])}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("documents", nargs="+", type=Path)
    parser.add_argument("--config", action="append", default=[], help="MAX_TOKENS:FACTOR (repeatable)")
    parser.add_argument("--worst-ratio", type=float, default=1.35)
    parser.add_argument("--json", type=Path)
    args = parser.parse_args()
    configs = [(int(m), float(f)) for m, f in (c.split(":") for c in args.config or ["32000:0.5"])]
    result = {}
    for path in args.documents:
        legal = json.loads(path.read_text(encoding="utf-8"))
        name = legal.get("id") or path.stem
        result[name] = {"documentType": legal.get("documentType"),
                        "plans": [plan_statistics(legal, m, f, args.worst_ratio) for m, f in configs]}
        for row in result[name]["plans"]:
            print(f"{name:28s} {row['maxTokens']:>6d}/{row['budget']:<6d} targets={row['targets']:4d} "
                  f"over={row['overBudget']:3d} largest={row['largestEstimate']:6d} risk={row['atRiskAtWorstRatio']:3d} "
                  f"input={row['estimatedInputTokens']:8d} overhead={row['contextOverheadShare']} "
                  f"missing={row['plannedMissing']} overlapping={row['plannedOverlapping']}")
    if args.json:
        args.json.write_text(json.dumps(result, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
