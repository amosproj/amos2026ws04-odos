//! JSON-lines wrapper around ruml-parser 0.3.0 (feasibility test, outside the ODOS repository).
//!
//! stdin, one JSON object per line:
//!   {"op": "evaluate"|"validate", "caseId": str, "evaluationId": uuid, "mode": "complete"|"optimized",
//!    "ruml": {…RUML document…}, "inputs": {…datapoint values…}}
//! stdout, one JSON object per line, same order:
//!   {"caseId", "op", "valid": bool, "issues": [...], "status": "true"|"false"|"undefined"|null,
//!    "result": RUML-Result|null, "inputIssues": [...], "error": str|null}
//! The evaluation mode is mandatory in every evaluate request (there is no default) and the clock is a mandatory
//! command-line argument (`--clock <RFC 3339>`), so that output is a pure function of the input.

use ruml::{Engine, EvalOptions, Issue, Mode, Parser, Role};
use serde_json::{json, Map, Value};
use std::io::{self, BufRead, Write};
use std::panic::{catch_unwind, AssertUnwindSafe};

fn issue_json(i: &Issue) -> Value {
    json!({
        "severity": format!("{:?}", i.severity).to_lowercase(),
        "rule": i.rule,
        "path": i.path,
        "message": i.message,
    })
}

fn handle(line: &str, clock: &str, caps: &[(String, Role)]) -> Value {
    let req: Value = match serde_json::from_str(line) {
        Ok(v) => v,
        Err(e) => return json!({"caseId": null, "valid": false, "error": format!("request is not JSON: {e}")}),
    };
    let case_id = req.get("caseId").cloned().unwrap_or(Value::Null);
    let op = req.get("op").and_then(Value::as_str).unwrap_or("evaluate");
    let fail = |msg: String| {
        json!({"caseId": case_id, "op": op, "valid": false, "issues": [], "status": null,
               "result": null, "inputIssues": [], "error": msg})
    };
    // `rumlText` carries the document verbatim (needed for conformance fixtures that are deliberately not valid JSON);
    // otherwise `ruml` is a JSON value that is serialised.
    let text = if let Some(t) = req.get("rumlText").and_then(Value::as_str) {
        t.to_string()
    } else if let Some(doc) = req.get("ruml") {
        match serde_json::to_string(doc) {
            Ok(t) => t,
            Err(e) => return fail(format!("cannot serialise `ruml`: {e}")),
        }
    } else {
        return fail("request has neither `ruml` nor `rumlText`".into());
    };
    let mut parser = Parser::new();
    for (id, role) in caps {
        parser = parser.with_capability(id.clone(), *role);
    }
    let report = parser.validate_str(&text);
    let issues: Vec<Value> = report.issues.iter().map(issue_json).collect();
    let valid = report.is_valid();
    if op == "validate" || !valid {
        return json!({"caseId": case_id, "op": op, "valid": valid, "issues": issues, "status": null,
                      "result": null, "inputIssues": [], "error": null});
    }
    if op != "evaluate" {
        return fail(format!("unknown op {op:?}"));
    }
    let mode = match req.get("mode").and_then(Value::as_str) {
        Some("complete") => Mode::Complete,
        Some("optimized") => Mode::Optimized,
        other => return fail(format!("`mode` is mandatory and must be complete|optimized, got {other:?}")),
    };
    let Some(inputs) = req.get("inputs").and_then(Value::as_object) else {
        return fail("`inputs` must be a JSON object".into());
    };
    let Some(eval_id) = req.get("evaluationId").and_then(Value::as_str) else {
        return fail("`evaluationId` (UUID) is mandatory for reproducible output".into());
    };
    let Some(clock) = ruml::util::parse_rfc3339(clock) else { return fail("bad --clock".into()) };
    let parsed = match parser.parse_str(&text) {
        Ok(p) => p,
        Err(e) => return fail(format!("parse failed after successful validation: {e}")),
    };
    let opts = EvalOptions {
        mode,
        clock: Some(clock),
        evaluation_id: Some(eval_id.to_string()),
        case_id: case_id.as_str().map(str::to_string),
        ..Default::default()
    };
    let inputs: Map<String, Value> = inputs.clone();
    match Engine::new().evaluate(&parsed.document, &inputs, &opts) {
        Ok(ev) => json!({
            "caseId": case_id, "op": op, "valid": true, "issues": issues,
            "status": ev.status().as_str(),
            "result": ev.to_json(),
            "inputIssues": ev.input_issues.iter().map(issue_json).collect::<Vec<_>>(),
            "error": null
        }),
        Err(e) => fail(format!("evaluation failed: {e}")),
    }
}

fn main() {
    let args: Vec<String> = std::env::args().skip(1).collect();
    let clock = match args.iter().position(|a| a == "--clock").and_then(|i| args.get(i + 1)) {
        Some(c) => c.clone(),
        None => {
            eprintln!("usage: ruml-cli --clock <RFC 3339 instant> < requests.jsonl > responses.jsonl");
            std::process::exit(2);
        }
    };
    // `--register <id>=<data|decision|combiner|reaction>` (repeatable): third-party capabilities, needed only for the
    // conformance suite, whose fixtures use the `org.ruml.test/*` capabilities (the crate's own runner registers them too).
    let mut caps: Vec<(String, Role)> = Vec::new();
    for w in args.windows(2).filter(|w| w[0] == "--register") {
        let (id, role) = w[1].split_once('=').expect("--register id=role");
        let role = match role {
            "data" => Role::Data,
            "decision" => Role::Decision,
            "combiner" => Role::Combiner,
            "reaction" => Role::Reaction,
            other => panic!("unknown role {other}"),
        };
        caps.push((id.to_string(), role));
    }
    let stdin = io::stdin();
    let mut out = io::stdout().lock();
    for line in stdin.lock().lines() {
        let line = line.expect("stdin");
        if line.trim().is_empty() {
            continue;
        }
        let resp = catch_unwind(AssertUnwindSafe(|| handle(&line, &clock, &caps)))
            .unwrap_or_else(|_| json!({"caseId": null, "valid": false, "error": "PANIC in engine"}));
        writeln!(out, "{}", serde_json::to_string(&resp).unwrap()).unwrap();
    }
}
