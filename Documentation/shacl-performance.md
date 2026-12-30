# Speed, cost and stability of the SHACL validation

What a validation waits for, what it pays for, and what happens when something goes wrong. How shapes are written is described in
[shacl-generation-quality.md](shacl-generation-quality.md), when a result is a verdict in [shacl-semantic-verification.md](shacl-semantic-verification.md).
None of this decides about a rule: prompts, verification and the handling of undecided results are the same as before.

## Several rules at the same time

The rules of a run do not depend on each other, and most of the time is spent waiting for the language model. `run_validation_pipeline(workers=…)`
checks several at once; the application uses `ODOS_VALIDATION_WORKERS` (default 4, 1 to 8). The report keeps the order of the Rule JSON. Two rules with the same content
share one shape: the second waits for the first. Runs are still handled one after the other.

## Processes and time limits

Every query of a generated shape runs in another process (`isolated.py`), because nothing else can stop an endless SPARQL query.

| | Limit (processor time) | When it is used up |
|---|---|---|
| technical gate, with the query that selects the targets | 30 s | the model gets the problem and corrects the shape |
| examples, comparison with the rule | as before | the shape is not verified |
| run of a stored or new shape on the twin (`shape_run.py`) | 60 s | this rule needs review, the shape is kept |

- The limit is processor time, so a busy machine does not turn a good shape into one that is "too slow". If a process gets too little time
  altogether, the rule needs review and nothing is stored.
- Handing over the twin counts as well: a process that reads nothing any more is ended when the time is over or the run is stopped.
- The processes are used again during a run (at most 200 jobs each, 3 GB of address space) and end with it.
- A query is parsed once per process. rdflib parsed it again for every object, which took longer than running it.

## Stopping a run

A stopped run ends within a second. No further rule, request or process is started. Requests that were already sent are paid for; their answers are used by the next run.
When the server stops, running validations are cancelled in the same way. They are not resumed, but their finished rules are stored.

## Requests to the model

`model_requests.py` stands between the generator and Bedrock:

- **Prompt cache.** The first request with a shared prompt goes alone and writes the cache, the others read it. The conversation about a shape is cached as well, because
  every further question repeats it.
- **An interruption costs nothing.** After a stopped run, a used-up quota or a lost connection, the next run gets the answers that were already paid for (in memory only, the
  last 1,000, for 24 hours). A rule that was finished without a usable shape is really tried again, as before.
  Every run settles only its own questions. An answer that arrives after a later run has settled its question is dropped.
- **Too many requests**: three more attempts after 5, 15 and 45 s. **Quota used up or key refused**: no further request in this run.
- An answer may take 200 s (5,000 tokens at 25 per second) instead of 1,280 s, unless `ODOS_BEDROCK_READ_TIMEOUT_SECONDS` is set.

## Stored shapes

With `ODOS_DATABASE_ENABLED`, shapes, their evidence and final refusals are kept in the table `shape_cache` and outlive a restart. The server creates the table at its start if it is
missing (same schema as `backend/db/004_shape_cache.sql` and `006_shape_evidence.sql`). Without the database, shapes live as long as the server.

If the database does not answer, the run goes on. New shapes, rejections and lost verifications wait in the server and are delivered before the database is asked for anything
else. Until then every shape is read with the changes it has not got yet, so a rejected shape does not come back together with the database. The file `shape_cache_waiting.json` in
`ODOS_STORAGE_DIR` keeps them if the server stops first. Only refusals ("not checkable") wait in memory alone: if one is lost, the model is asked again.

A shape is only stored if the model could also be asked for its examples. Before, a failed request left a shape without this independent check in the cache.

## Errors

An unexpected error concerns its rule only: it needs review, the log has the details, nothing is stored. Before, it ended the whole run.

## Measurements

Recorded answers of an earlier live run (42 generated rules, 234 requests, six pairs of document and twin) were replayed with the code before and after. All 252 rule
results (126 rules, first and second run) have the same status for the same objects. 10 cores, `ODOS_VALIDATION_WORKERS=4`.

| | Before | After |
|---|---|---|
| All six documents, with the recorded response times | 2,249 s | 766 s |
| – largest one (36 rules, 17 generated) | 1,074 s | 282 s |
| – smallest ones (2 rules; 21 rules, 2 generated) | 89 s; 10 s | 76 s; 10 s |
| Without waiting for the model | 306 s | 26 to 40 s |
| Processor time | 292 s | 55 to 82 s |
| Second run (one rule without a usable shape is tried again) | 55 s, 5 requests | 50 s, 5 requests |
| Cost of the first run | $7.25 | about $6.6 (calculated: conversations in the prompt cache) |

Before, the times are the sum of measured work and recorded response times, because everything ran one after the other. After, the response times were really waited for. The two
ranges are the same replay at different load of the machine. In the second run, 46 s are the five requests for that one rule; all others take 4 s together instead of 9 s.

Live in Docker, started in the browser, six rules of the Machinery Regulation: stopped after 34 s (shown as stopped 0.5 s after the click), started again and finished in 64 s; 35 requests with 264 s
of response time, at most $0.90; 300 MB of memory. After a restart of the backend the same validation took 1 s, without a request and with identical findings.

## Known limits

- A document with few generated rules gains little: the questions about one rule build on each other.
- Four rules at once reach the request limits of a Bedrock account sooner. Then lower `ODOS_VALIDATION_WORKERS`.
- The first run still costs about $0.16 per generated rule. Most of it is the output of the model.
- Remembered answers and running validations are lost at a restart. A single API process is assumed.
- On Windows the limits are time on the clock, and there is no memory limit. macOS has no memory limit either.

Regression tests: `backend/tests/validation/shacl/test_performance_and_reliability.py`. The recorded answers are kept outside the repository, because they contain extracts of the
development system.
