# Node-by-node rule checking on the digital twin graph

ODOS · [Issue #131](https://github.com/amosproj/amos2026ws04-odos/issues/131)

## Objective

The industry partner proposes walking through a digital twin one object at a time. At each object, the checker uses its class to find relevant rules, then uses its properties to evaluate them. A seven-node example illustrates the traversal. A separate benchmark compares both implementations on the ODOS school twin.

## Key definitions

| Term | Meaning | School example |
|---|---|---|
| Digital twin | A digital representation of a physical system and its parts | A model of the school |
| Graph | A set of objects connected by relationships | The school, its classrooms and their doors and windows |
| Node | One object in the graph | Door 01 |
| Edge | A relationship between two nodes | Classroom 01 has Door 01 |
| Class | The type of an object | `Door` |
| Property | A recorded attribute of an object | Door 01 has a clear width of 0.75 m |
| Rule | A requirement for objects of a given class | Doors must be at least 0.80 m wide |
| Traversal | The process of visiting nodes by following edges | Visiting each classroom and its contents |

## How rules link to classes

Each rule names a target class. Both Door 01 and Door 02 belong to the `Door` class, so the checker applies R2 to each door separately. The same rule can produce different results because each door has its own measured width.

| Rule | Target class | Property | Condition |
|---|---|---|---|
| R1 | `EscapeWindow` | Clear width | ≥ 0.90 m |
| R2 | `Door` | Clear width | ≥ 0.80 m |

At each node, the checker finds rules for the object's class and checks any additional conditions that determine whether they apply. For each applicable rule, it reads the required properties and records the object, rule and outcome. If a measurement is missing, the checker can flag it for review. If no rule applies, it still follows the node's links.

## School graph and traversal

The numbers show the order in which the checker first visits each node. The arrows represent relationships in the twin.

```mermaid
flowchart TD
    A["1. School building"] -->|contains| B["2. Classroom 01"]
    A -->|contains| C["5. Classroom 02"]
    B -->|has| D["3. Escape Window 01 (1.00 m)"]
    B -->|has| E["4. Door 01 (0.75 m)"]
    C -->|has| F["6. Escape Window 02 (0.85 m)"]
    C -->|has| G["7. Door 02 (0.90 m)"]
```

This example uses **depth-first search (DFS)**. The checker finishes one classroom before moving to the next.

1. Start at the school and follow the first containment link to Classroom 01.
2. Visit Escape Window 01 and apply R1. Return to Classroom 01 and apply R2 to Door 01.
3. Backtrack through Classroom 01 to the school and follow the second containment link to Classroom 02.
4. Visit Escape Window 02 and apply R1. Return to Classroom 02 and apply R2 to Door 02.

Backtracking lets the checker find the next unexplored link. Tracking visited nodes prevents repeated visits when multiple paths lead to the same object or when links form a cycle.

## Manual validation results

| Step | Object | Clear width | Rule | Minimum | Outcome |
|---|---|---:|---|---:|---|
| 1 | School building | — | — | — | No applicable rule |
| 2 | Classroom 01 | — | — | — | No applicable rule |
| 3 | Escape Window 01 | 1.00 m | R1 | 0.90 m | Pass |
| 4 | Door 01 | 0.75 m | R2 | 0.80 m | Fail |
| 5 | Classroom 02 | — | — | — | No applicable rule |
| 6 | Escape Window 02 | 0.85 m | R1 | 0.90 m | Fail |
| 7 | Door 02 | 0.90 m | R2 | 0.80 m | Pass |

Door 01 and Escape Window 02 each fall 5 cm short of their minimum.

## Comparison with the ODOS SHACL plan

The proposed checker visits each object and looks up its rules. ODOS runs pySHACL once per rule and uses the shape’s target to select the objects to check.

| Criterion | Custom node-by-node checker | ODOS SHACL plan |
|---|---|---|
| Determinism | Fixed checks give repeatable results on the same twin. | Fixed shapes give repeatable results on the same twin for checks like R1 and R2. |
| Implementation effort | The team would build and test traversal, rule matching and evaluation. | The team can reuse the existing pipeline and pySHACL engine. |
| Reuse | One check applies to every matching object. Other projects would need compatible code and data. | The same shapes can run across compatible RDF twins and SHACL engines. |
| LLM cost | An LLM is optional for writing checks. Executing them requires no LLM calls. | ODOS uses an LLM to generate shapes. Validating with saved shapes requires no LLM calls. |
| Rule coverage | Width checks are straightforward. Rules involving several objects need explicit logic to follow their relationships. | SHACL Core handles width limits. SHACL-SPARQL can express more complex checks across related objects. |

## Test on the ODOS school twin

The Python checker started at `SchoolBuilding/school-1` in `dev-fixtures/validation-test-suite/01-school-building/twin.json` and reached all **458 nodes**. The benchmark uses its own rule IDs, separate from the two width examples above.

| Rule | Target and condition | Passed | Failed |
|---|---|---:|---:|
| R1 | Occupied rooms with clear height ≥ 2.40 m | 25 | 3 |
| R2 | Handrails with fixed attachments | 19 | 3 |
| R3 | Smoke sections in necessary corridors with length ≤ 30 m | 9 | 1 |
| R4 | Handrails with a secure grip | 21 | 1 |
| **Total** | **82 checks** | **74** | **8** |

Both implementations flagged the same eight objects in every run. Each of the 22 handrails received two independent checks. No required values were missing.

| Rule | Object ID | Recorded value |
|---|---|---|
| R1 | `StaffRoom/eg-lz` | 2.39 m |
| R1 | `Classroom/og3-k32` | 2.35 m |
| R1 | `Classroom/og1-k15` | 2.3 m |
| R2 | `Handrail/handrail-b-og1-og2-1-left` | false |
| R2 | `Handrail/handrail-b-og1-og2-1-right` | false |
| R2 | `Handrail/handrail-a-og2-og3-2-right` | false |
| R3 | `SmokeSection/smoke-og3-1` | 32.5 m |
| R4 | `Handrail/handrail-a-og2-og3-2-left` | false |

## ODOS implementation and standalone benchmark

**The benchmark measures validation time for four hand-written rules.** It reproduces the ODOS pySHACL call pattern. The 4.722 ms mean below applies to the standalone benchmark only.

| Component | ODOS SHACL pipeline | Standalone SHACL benchmark |
|---|---|---|
| Validation engine | pySHACL through `shacl_executor.py` | Direct calls to pySHACL 0.40.2 from `benchmark.py` |
| Execution strategy | One validation call per rule | Four calls per run, one per rule |
| Settings | Inference off, no early exit, meta-SHACL off | Same settings |
| Input | RDF graph supplied by the ODOS pipeline | Same school fixture used by the Python checker, converted to 2,802 RDF triples by the benchmark |
| Shape generation | ODOS can generate shapes using an LLM | Four manually written shapes matching the Python checks |
| Reporting | ODOS converts validation results into application findings | pySHACL produces native reports. The script checks failed objects against expected results after timing. |
| Measurement scope | Full ODOS application runtime remains unmeasured | Validation only, with data and shapes already in memory |

## Local benchmark results

**Environment.** Python 3.12.10, pySHACL 0.40.2 and RDFLib 7.6.0.

Each run covered the entire school twin and all four rules. Python visited 458 nodes and built result rows. Each pySHACL call received the full graph and selected the objects relevant to its rule. Both approaches covered 82 rule–object pairs per run, with **74 passes and the same 8 failures**. The script inferred SHACL passes from targeted pairs without violations.

Each method ran five times before timing began to reduce the effect of initialization. The script then timed 100 runs per method, alternating which ran first. The table shows milliseconds for all four rules together.

| Statistic | Node-by-node Python | Standalone pySHACL |
|---|---:|---:|
| Mean | 0.538 ms | 4.722 ms |
| Median | 0.527 ms | 4.364 ms |
| Minimum | 0.427 ms | 3.663 ms |
| Maximum | 1.287 ms | 16.071 ms |

Timing included Python result rows and native pySHACL reports. It excluded file I/O, data loading, indexing, RDF conversion, shape generation, LLM calls and verification of the results.

### Reproducing the benchmark

Follow the [run instructions](README.md#run-the-benchmark). The script compares both methods with [the expected outcomes](school_results.csv) and writes fresh measurements to `output/timings.csv`.

The [reference timings](reference_timings.csv) come from a separate Python 3.12.16 run (means of 0.950 ms and 8.040 ms). Only summary statistics were available for the Python 3.12.10 run reported above. Timings vary by machine and system load.

## Conclusion

On this school twin, the Python checker saved **4.185 ms per run** on average, an **88.61% reduction** in validation time (8.78× speedup). Both methods identified the same eight violations. These figures describe four simplified rules on one twin. They do not establish an end-to-end ODOS speedup or predict performance for batched SHACL validation or more complex rules.
