"""Command line interface `odos`: process (the whole pipeline), extract, normalize, legal-json, the optional Amazon
Bedrock steps bedrock-check and extract-rules (Rule JSON 3.0), and the offline steps reprocess-rules and validate-rules
(see `odos --help`)."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from odos.docling_extraction import extract_pdf
from odos.parsing import parse_document
from odos.parsing.profiles import for_model, structured_modes


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="odos")
    sub = parser.add_subparsers(dest="command", required=True)
    extract = sub.add_parser("extract", help="Extract a PDF with Docling")
    extract.add_argument("pdf", type=Path)
    extract.add_argument("-o", "--output-dir", type=Path, default=Path("output"))
    extract.add_argument("--ocr", action="store_true", help="enable OCR")
    norm = sub.add_parser("normalize", help="Build document_model.json from an existing docling_raw.json")
    norm.add_argument("docling_json", type=Path)
    norm.add_argument("-o", "--output-dir", type=Path, default=None, help="default: directory of the input")
    norm.add_argument("--mode", choices=list(structured_modes()), default="german_law", help="parser profile (explicit)")
    norm.add_argument("--pdf", type=Path, default=None, help="the source PDF: writes pdf_text_lines.json (text-layer evidence used to verify/repair the reading order where layout boxes overlap)")  # fmt: skip
    lj = sub.add_parser("legal-json", help="Serialize a document_model.json to document.json (public JSON) and validate it")
    lj.add_argument("document_model", type=Path)
    lj.add_argument("--docling-json", type=Path, default=None, help="locates the PDF text-layer evidence for the source-fidelity check; default: docling_raw.json next to the model")
    lj.add_argument("-o", "--output-dir", type=Path, default=None, help="default: directory of the model")
    proc = sub.add_parser("process", help="Run the whole pipeline (extraction, parsing, Legal JSON) on a PDF")
    proc.add_argument("pdf", type=Path)
    proc.add_argument("-o", "--output-dir", type=Path, required=True)
    proc.add_argument("--mode", choices=list(structured_modes()), required=True, help="parser profile (explicit, never guessed)")
    sub.add_parser("bedrock-check", help="One minimal request to Amazon Bedrock (checks the API key, region and model; a few tokens)")
    rules = sub.add_parser("extract-rules", help="Extract a Rule JSON 3.0 rule set from a document.json with Amazon Bedrock (paid API calls)")
    rules.add_argument("legal_json", type=Path, help="document.json (Custom Legal JSON 2.0)")
    rules.add_argument("-o", "--output", type=Path, default=None, help="default: rules.json next to the input")
    rules.add_argument("--element-id", action="append", default=None, metavar="ID", help="only this element with its subtree (repeatable); default: the whole document")  # fmt: skip
    rules.add_argument("--max-model-calls", type=int, choices=(1, 2, 3), default=1, help="maximum calls per chunk: 1 the extraction (default), 2 also a correction where a check finds an error in the logic, 3 also a source check")
    rules.add_argument("--dry-run", action="store_true", help="show the scope and the estimated size, do not call Bedrock")
    rules.add_argument("--accept-partial", action="store_true",
                       help="if the answer is still not valid JSON after the allowed retry, use the complete records before the defect (marked partial)")
    rules.add_argument("--vocabulary", type=Path, default=None,
                       help="a Rule JSON 3.0 file whose entities and facts every part is given as shared vocabulary")
    again = sub.add_parser("reprocess-rules", help="Parse and check the stored answers of an earlier extraction again, offline (no Bedrock call)")
    again.add_argument("report", type=Path, help="rule_extraction_report.json of the earlier extraction (only read)")
    again.add_argument("legal_json", type=Path, help="document.json the earlier extraction was made from")
    again.add_argument("-o", "--output", type=Path, required=True, help="new rules file; the report is written next to it")
    again.add_argument("--rules", type=Path, default=None, help="rules.json of the earlier extraction, for its metadata (only read)")
    check = sub.add_parser("validate-rules", help="Validate a Rule JSON 3.0 rule set (schema, logic, sources, coverage), offline")
    check.add_argument("rules", type=Path, help="Rule JSON 3.0 file")
    check.add_argument("--legal-json", type=Path, default=None, help="document.json for the source checks and coverage")
    check.add_argument("--json", action="store_true", help="print the whole report as JSON")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if args.command == "process":
        return run_process(args)
    if args.command == "bedrock-check":
        return run_bedrock_check()
    if args.command == "extract-rules":
        return run_extract_rules(args)
    if args.command == "reprocess-rules":
        return run_reprocess_rules(args)
    if args.command == "validate-rules":
        return run_validate_rules(args)
    if args.command == "legal-json":
        return run_legal_json(args)
    if args.command == "normalize":
        if not args.docling_json.is_file():
            print(f"error: file not found: {args.docling_json}", file=sys.stderr)
            return 1
        if args.pdf is not None:
            from odos.normalization.reading_order import write_evidence

            print(f"evidence:   {write_evidence(args.pdf, args.docling_json)}")
        model = parse_document(args.docling_json, args.mode)
        out = args.output_dir or args.docling_json.parent
        paths = for_model(model).write_reports(model, args.docling_json, out)
        print(f"elements:   {len(model.elements)}")
        print(f"warnings:   {len(model.warnings)}")
        for p in paths:
            print(f"wrote:      {p}")
        return 0
    try:
        res = extract_pdf(args.pdf, args.output_dir, do_ocr=args.ocr)
    except FileNotFoundError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    print(f"status:     {res.status}")
    print(f"pages:      {res.pages}")
    print(f"text items: {res.text_items}")
    print(f"tables:     {res.tables}")
    print(f"json:       {res.json_path}")
    print(f"markdown:   {res.markdown_path}")
    for w in res.warnings:
        print(f"warning: {w}", file=sys.stderr)
    return 0


def run_process(args) -> int:
    from odos.pipeline import Outcome, ProcessingMode, run_pipeline

    if not args.pdf.is_file():
        print(f"error: file not found: {args.pdf}", file=sys.stderr)
        return 1
    res = run_pipeline(args.pdf, args.output_dir, ProcessingMode(args.mode), progress=lambda stage: print(f"stage:      {stage}"))
    print(f"outcome:    {res.outcome.value}")
    if res.message:
        print(f"message:    {res.message}")
    print(f"output:     {args.output_dir}")
    return 0 if res.outcome == Outcome.COMPLETED else 2


def run_legal_json(args) -> int:
    from odos.artifact_names import DOCLING_RAW, LEGAL_JSON, LEGAL_JSON_REPORT
    from odos.legal_json.artifacts import build_legal_json_artifacts
    from odos.document_model import DocumentModel

    if not args.document_model.is_file():
        print(f"error: file not found: {args.document_model}", file=sys.stderr)
        return 1
    model = DocumentModel.model_validate_json(args.document_model.read_text(encoding="utf-8"))
    out = args.output_dir or args.document_model.parent
    rep = build_legal_json_artifacts(model, args.docling_json or args.document_model.parent / DOCLING_RAW, out)["report"]
    t = rep["text_preservation"]
    print(f"json:       {out / LEGAL_JSON}")
    print(f"report:     {out / LEGAL_JSON_REPORT}")
    print(f"schema:     {'valid' if rep['schema_valid'] else 'INVALID'}")
    print(f"structure:  {'valid' if rep['structure_valid'] else 'INVALID'}")
    print(f"text:       {'identical to the model' if t['identical_to_model'] else 'DIFFERENCES'} ({t['elements_exported']} elements)")
    print(f"footnotes:  {rep['footnotes']['anchored']} of {rep['footnotes']['total']} anchored by source evidence")
    for e in (rep["schema_errors"] + rep["structure_errors"])[:10]:
        print(f"  {e}", file=sys.stderr)
    return 0 if rep["valid"] else 2


def run_bedrock_check() -> int:
    from odos.llm.bedrock import API_KEY_ENV, BedrockClient, BedrockError, load_bedrock_env

    env = load_bedrock_env()  # the Bedrock settings of .env; only names and the file path are ever shown
    print("env file:   " + (f"{env.path} ({len(env.loaded)} Bedrock setting(s) applied)" if env.path else "none found (working directory, its parents, repository root)"))
    try:
        client = BedrockClient()
        cfg = client.config
        print(f"region:     {cfg.region}")
        print(f"model:      {cfg.model_id}")
        res = client.converse("Reply with the single word: ok", "ping", max_tokens=16, temperature=0.0)
    except BedrockError as e:
        print(f"error: {e}", file=sys.stderr)
        if env.path and API_KEY_ENV not in env.present:
            print(f"hint: {env.path} has no non-empty {API_KEY_ENV} line (is the file saved?)", file=sys.stderr)
        return 2
    print(f"answer:     {res.text.strip()[:80]!r}")
    print(f"stop:       {res.stop_reason}")
    print(f"tokens:     {res.input_tokens} in, {res.output_tokens} out ({res.latency_ms} ms)")
    return 0


def run_reprocess_rules(args) -> int:
    import json

    from odos.llm.extraction.replay import StoredRunMismatch, reprocess
    from odos.llm.extraction.results import write_report

    try:
        report = json.loads(args.report.read_text(encoding="utf-8"))
        legal = json.loads(args.legal_json.read_text(encoding="utf-8"))
        original = json.loads(args.rules.read_text(encoding="utf-8")).get("_generation") if args.rules else None
    except (OSError, ValueError) as e:
        print(f"error: {e}", file=sys.stderr)
        return 1
    report_path = args.output.with_name(f"{args.output.stem}.report.json")
    if existing := [str(p) for p in (args.output, report_path) if p.exists()]:  # also never a stored run's own files
        print(f"error: will not overwrite {', '.join(existing)}; choose a new output name", file=sys.stderr)
        return 1
    try:
        result = reprocess(report, legal, original)
    except StoredRunMismatch as e:
        print(f"error: {e}", file=sys.stderr)
        return 2
    # written beside each other under their own names: the stored run's files are never replaced or archived again
    write_report(result.to_json_dict(), args.output)
    write_report(result.report, report_path)
    g, status = result.generation, result.generation["extractionStatus"]
    print(f"rules:      {len(result.rules)} ({g['counts']['flagged']} flagged), prompt version {g['promptVersion']}, no request sent")
    print(f"parts:      {len(status['parts'])}, {status['failed']} failed, {status['partial']} partial, {status['repaired']} repaired")
    print(f"output:     {args.output}")
    print(f"report:     {report_path}")
    return 0


def run_validate_rules(args) -> int:
    import json

    from odos.rule_json.validate import validate

    try:
        data = json.loads(args.rules.read_text(encoding="utf-8"))
        legal = json.loads(args.legal_json.read_text(encoding="utf-8")) if args.legal_json else None
    except (OSError, ValueError) as e:
        print(f"error: {e}", file=sys.stderr)
        return 1
    report = validate(data, legal).to_json()
    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    else:
        print("findings:   " + ", ".join(f"{k} {v}" for k, v in report["counts"].items()))
        for f in report["findings"]:
            print(f"{f['category']:<16} {f['code']:<22} {f['rule'] or '(rule set)'} {f['path'] or ''}: {f['message']}")
        print(f"note:       {report['notVerified']}")
    return 0 if report["counts"]["invalid_logic"] == 0 else 2


def run_extract_rules(args) -> int:
    import json

    from odos.artifact_names import RULE_JSON
    from odos.llm.bedrock import BedrockClient, BedrockConfig, BedrockError, load_bedrock_env
    from odos.llm.chunking.chunk_planner import plan_chunks
    from odos.llm.extraction.request_context import document_terms, prepare_chunk
    from odos.llm.model_output import default_runs_dir
    from odos.llm.errors import RuleExtractionError
    from odos.llm.chunking.scope import estimate_tokens
    from odos.llm.extraction.results import write_rules_json
    from odos.llm.extraction import prompt
    from odos.llm.extraction.runner import extract_document
    from odos.llm.extraction.vocabulary import Vocabulary

    load_bedrock_env()
    if not args.legal_json.is_file():
        print(f"error: file not found: {args.legal_json}", file=sys.stderr)
        return 1
    try:
        legal = json.loads(args.legal_json.read_text(encoding="utf-8"))
        seed = json.loads(args.vocabulary.read_text(encoding="utf-8")) if args.vocabulary else None
        vocabulary = Vocabulary.from_rulesets(("seed", seed))
        from odos.llm.inputs.artifacts import write_input_artifacts
        write_input_artifacts(legal, args.legal_json.parent)
        if args.dry_run:
            config = BedrockConfig.from_env()
            system = prompt.system_prompt(legal, vocabulary.prompt_text())
            from odos.llm.chunking.chunk_planner import Budget
            from odos.llm.extraction.runner import MAX_RECOVERY_TARGETS
            budget = Budget.of(config)
            _, chunks = plan_chunks(legal, args.element_id, budget)
            terms = document_terms(legal)
            requests = [prepare_chunk(legal, chunk, config, system, terms=terms)[0] for chunk in chunks]
            print(f"scope:      {', '.join(args.element_id) if args.element_id else 'document'}")
            print(f"chunks:     {len(chunks)} targets within an estimated answer of {budget.output_tokens:,} tokens "
                  f"({sum(bool(c.over_budget) for c in chunks)} over it, not divisible), up to 4 concurrent workers")
            print(f"recovery:   at most {MAX_RECOVERY_TARGETS} more targets if answers are cut off "
                  f"(worst case {(len(chunks) + MAX_RECOVERY_TARGETS) * args.max_model_calls} model calls)")
            print(f"model:      {config.model_id} ({config.region})")
            print(f"input:      about {sum(r.estimated_input_tokens for r in requests):,} initial tokens across all chunks")
            print(f"output:     up to {config.max_tokens:,} tokens per call, at most {args.max_model_calls} model calls per chunk")
            print(f"prompt:     Rule JSON 3.0, prompt version {prompt.PROMPT_VERSION} (system prompt about {estimate_tokens(system):,} tokens)")
            print("dry run:    nothing was sent")
            return 0
        result = extract_document(legal, client=BedrockClient(), element_ids=args.element_id, runs_dir=default_runs_dir(),
                                  accept_partial=args.accept_partial, max_model_calls=args.max_model_calls,
                                  vocabulary=vocabulary)
    except (RuleExtractionError, BedrockError) as e:
        print(f"error: {e}", file=sys.stderr)
        return 2
    except ValueError as e:
        print(f"error: {args.legal_json} or the vocabulary file is not valid JSON: {e}", file=sys.stderr)
        return 1
    out = write_rules_json(result, args.output or args.legal_json.parent / RULE_JSON)
    g = result.generation
    c = g["counts"]
    print(f"rules:      {c.get('retained', c['accepted'])} retained, {c['accepted']} passed validation, "
          f"{c.get('invalid', 0)} with validation issues, {c['flagged']} flagged for review")
    cov = g["coverage"]
    print(f"coverage:   {cov['sentencesCited']}/{cov['sentences']} sentences and {cov['elementsCited']}/{cov['elements']} "
          f"elements cited; {len(cov['citedOnlyByRejected'])} only by a rejected record")
    out_info = g["modelOutput"]
    print(f"tokens:     {g['inputTokens']} in, {g['outputTokens']} out ({out_info['requests']} model request(s))")
    if out_info["partial"]:
        print("warning:    extraction is partial; inspect the report for failed or truncated chunks", file=sys.stderr)
    print(f"rules.json: {out}")
    if result.report is not None:
        print(f"report:     {out.with_name('rule_extraction_report.json')}")
    for record in g.get("rulesWithIssues", []):
        print(f"retained with issues: {record['id']} (see the report's validation findings)", file=sys.stderr)
    for r in result.rejected:
        what = "scope" if r.get("kind") == "scope" else f"#{r['index']}"
        print(f"rejected:   {what} {r['id']}: {'; '.join(r['reasons'])}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
