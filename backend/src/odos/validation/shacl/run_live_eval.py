"""Live evaluation runner for ODOS 08C Validation Layer (auto-cache mode, no human gate).

Usage (from backend/):
    PYTHONPATH=src python -m odos.validation.shacl.run_live_eval --max-rules 3

Reads `.env` safely via `odos.llm.bedrock.load_bedrock_env()`, runs the full 08C
pipeline on `dev-fixtures/digital-twins/Duplex_LBD.ttl` (plus an optional second
pass to verify 0-token cache reuse), and writes all core artifacts to:
    dev-fixtures/validation-results/<run-timestamp>/
        ├── validation_report.json
        ├── run_log.json
        ├── twin_index.json
        └── generated_shapes/<rule_id>.ttl
"""

from __future__ import annotations

import argparse
import json
from datetime import datetime, timezone
from pathlib import Path

from odos.llm.bedrock import BedrockClient, load_bedrock_env
from odos.validation import (
    BedrockRuleEvaluator,
    BedrockShaclGenerator,
    InMemoryShapeCache,
    load_rule_json,
    run_validation_pipeline,
    triage_rules,
)

REPO_ROOT = Path(__file__).resolve().parents[5]
DEFAULT_TWIN = REPO_ROOT / "dev-fixtures" / "digital-twins" / "Duplex_LBD.ttl"
DEFAULT_RULES = (
    REPO_ROOT / "dev-fixtures" / "bedrock-extraction-results" / "mbo_2026-11-24_16-41-41-908546Z.rules.json"
)
DEFAULT_OUT_ROOT = REPO_ROOT / "dev-fixtures" / "validation-results"

# Classic MBO § 37(5) escape window width rule (matches Duplex_LBD IfcWindow bounding boxes).
MBO_WINDOW_RULE = {
    "schemaVersion": "2.0",
    "id": "mbo-par-37-abs-5-window-width",
    "source": {
        "documentId": "mbo",
        "documentTitle": "MUSTERBAUORDNUNG",
        "language": "de",
        "citation": "§ 37 Abs. 5",
        "elements": [{"elementId": "doc/teil-3/par-37/abs-5", "role": "primary", "pdfPages": [31]}],
    },
    "classification": {
        "type": "obligation",
        "normativeCategory": "substantive",
        "summary": "Fenster, die als Rettungswege dienen, müssen im Lichten mindestens 0,90 m breit sein.",
    },
    "applicability": {
        "targets": [{"entity": "Fenster", "entityType": "IfcWindow", "description": "Rettungswegfenster"}]
    },
    "requirements": [
        {"kind": "numeric", "fact": "clear_width", "operator": ">=", "value": 0.90, "unit": "m"}
    ],
    "review": {"status": "approved", "machineCheckable": True},
}


def main() -> None:
    parser = argparse.ArgumentParser(description="Run live Bedrock 08C SHACL validation & save logs.")
    parser.add_argument("--twin", type=Path, default=DEFAULT_TWIN)
    parser.add_argument("--rules", type=Path, default=DEFAULT_RULES)
    parser.add_argument("--max-rules", type=int, default=2, help="Max SHACL-candidate rules from rules.json to include.")
    parser.add_argument("--max-qualitative", type=int, default=1, help="Max qualitative_review rules to route to LLM evaluator.")
    parser.add_argument("--include-window-rule", action="store_true", default=True)
    parser.add_argument("--out-dir", type=Path, default=None)
    args = parser.parse_args()

    env = load_bedrock_env()
    print(f"Loaded Bedrock env from: {env.path} (keys present: {env.present})")

    all_rules = load_rule_json(args.rules)
    triaged = triage_rules(all_rules)
    shacl_rules = [t.rawRule for t in triaged if t.category == "shacl_candidate"][: args.max_rules]
    qual_rules = [t.rawRule for t in triaged if t.category == "qualitative_review"][: args.max_qualitative]
    selected_rules = ([MBO_WINDOW_RULE] if args.include_window_rule else []) + shacl_rules + qual_rules

    ts = datetime.now(timezone.utc).strftime("%Y-%m-%d_%H-%M-%SZ")
    out_dir = args.out_dir or (DEFAULT_OUT_ROOT / f"{args.twin.stem}_{ts}")

    client = BedrockClient()
    generator = BedrockShaclGenerator(client)
    evaluator = BedrockRuleEvaluator(client)
    cache = InMemoryShapeCache()

    print(f"Pass 1 (Cold Cache): validating {len(selected_rules)} rules against {args.twin.name} ...")
    rep1 = run_validation_pipeline(
        args.twin,
        selected_rules,
        twin_name=args.twin.name,
        rule_source_name=args.rules.name,
        cache=cache,
        generator=generator,
        evaluator=evaluator,
        auto_approve_generated=True,
        output_dir=out_dir,
    )
    print("Pass 1 Summary:", json.dumps(rep1.summary.model_dump(by_alias=True), ensure_ascii=False))

    print("Pass 2 (Warm Cache): re-running same Twin to verify 0-token per-rule EXACT HIT reuse ...")
    rep2 = run_validation_pipeline(
        args.twin,
        selected_rules,
        twin_name=args.twin.name,
        rule_source_name=args.rules.name,
        cache=cache,
        generator=generator,
        evaluator=evaluator,
        auto_approve_generated=True,
    )
    (out_dir / "warm_cache_report.json").write_text(
        json.dumps(rep2.model_dump(by_alias=True), indent=2, ensure_ascii=False),
        encoding="utf-8",
    )
    print("Pass 2 Summary:", json.dumps(rep2.summary.model_dump(by_alias=True), ensure_ascii=False))
    print(f"Artifacts saved to: {out_dir}")


if __name__ == "__main__":
    main()
