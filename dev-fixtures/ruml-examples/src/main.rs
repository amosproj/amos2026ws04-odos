use ruml::{Engine, EvalOptions, Parser};
use serde_json::{json, Value};
use std::{fs, path::Path, process};

fn main() -> Result<(), Box<dyn std::error::Error>> {
    let base = Path::new(env!("CARGO_MANIFEST_DIR"));
    let cases: Value = serde_json::from_str(&fs::read_to_string(base.join("cases.json"))?)?;
    let mut report = Vec::new();
    let mut failed = 0;
    for case in cases.as_array().ok_or("cases must be an array")? {
        let id = case["id"].as_str().ok_or("missing case id")?;
        let rule = case["rule"].as_str().ok_or("missing rule filename")?;
        let expected = case["expected"].as_str().ok_or("missing expected status")?;
        let input = case["input"].as_object().ok_or("input must be an object")?;
        let mut error = None;
        let actual = match Parser::new().parse_file(base.join(rule)) {
            Ok(parsed) => match Engine::new().evaluate(&parsed.document, input, &EvalOptions::default()) {
                Ok(result) => result.status().as_str().to_string(),
                Err(err) => { error = Some(format!("evaluation: {err:?}")); "error".to_string() }
            },
            Err(err) => { error = Some(format!("parse/validation: {err:?}")); "error".to_string() }
        };
        let passed = actual == expected;
        if !passed { failed += 1; }
        println!("{id:32} expected={expected:9} actual={actual:9} {}", if passed { "PASS" } else { "FAIL" });
        if let Some(ref detail) = error { eprintln!("  {detail}"); }
        report.push(json!({"case": id, "expected": expected, "actual": actual, "passed": passed, "error": error}));
    }
    fs::write(base.join("rust-results.json"), serde_json::to_string_pretty(&report)?)?;
    println!("{}/{} passed (RUML Rust engine)", report.len()-failed, report.len());
    if failed != 0 { process::exit(1); }
    Ok(())
}
