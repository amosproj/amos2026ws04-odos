# Issue #131 – Node-by-node validation of the school twin

## Proposal

The partner proposes following links from the school to individual objects and selecting rules by class. For example, each handrail triggers two checks, one for attachment and one for grip. The prototype uses depth-first search and remembers visited IDs so a shared object is checked once.

**Recommendation: keep SHACL for the next sprints.** Keep node-by-node checking in the backlog as a “good to have” performance optimization. The benchmark showed a runtime benefit only. Both methods identified the same violations, and the test established no improvement in rule coverage or LLM cost.

| Criterion | Python traversal | ODOS SHACL approach |
|---|---|---|
| Determinism | Fixed checks are repeatable. | Fixed shapes are repeatable for these rules. |
| Effort | Requires custom traversal and evaluation code. | Reuses the existing executor. |
| Reuse | Checks depend on the twin schema. | Compatible RDF twins can share shapes. |
| LLM cost | Hand-coded checks require no model calls. | Shape generation can use an LLM. Execution needs none. |
| Coverage | More complex relationships need custom logic. | SHACL Core and SPARQL support property and relationship checks. |

### How much does the speedup matter?

Both methods identified the same eight failures and 74 passes across 458 nodes. The four rules covered room height, handrail attachment, smoke section length and handrail grip.

Across 100 local runs, Python averaged **0.538 ms** and standalone pySHACL averaged **4.722 ms** for all four rules. The 8.78× speedup saved **about 4.18 ms per run**. A user is unlikely to notice that saving in a single validation. At the same rate, 1,000 sequential runs would save about 4.2 seconds. This is an illustrative projection for repeated checks on the same twin.

Node-by-node checking could offer greater benefits when ODOS needs to:

- Evaluate thousands of rules in one run.
- Process larger digital twins with many more objects and relationships.
- Recheck updated twins repeatedly against previously generated rules.
- Provide real-time compliance feedback after each change.

**The measured speedup applies only to validation.** The benchmark used hand-written shapes and ODOS execution settings. It did not measure total ODOS runtime or establish how either method scales.

An end-to-end benchmark should compare both approaches on the same workloads, including rule preparation, mapping, data conversion, validation and reporting. Measure the first run separately from repeat runs so the comparison captures both the cost of generating SHACL shapes or equivalent executable rules and the benefit of reusing them. Revisit the sprint priority if these measurements show that node-by-node checking would help ODOS meet a response-time or throughput target.


### Open questions for the partner

- How important is this feature compared with other planned improvements?

## Run the benchmark

From this folder in PowerShell with Python 3.12 installed, run the commands below. The script reads the [existing school fixture](../../../dev-fixtures/validation-test-suite/01-school-building/twin.json) directly. No running ODOS services are required.

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe benchmark.py
```

The script checks the expected results in `school_results.csv` during five warm-ups and 100 measured pairs. It prints the summary and replaces the ignored file `output/timings.csv`. The committed `reference_timings.csv` preserves a separate reference run. This benchmark assumes the supplied fixture and will stop if its expected results change.
