# Continuous integration and quality gates

The workflows are in `.github/workflows/`. `ci.yml` runs on pushes and pull requests to `main` and `develop`;
`nightly.yml` is started by hand and runs the slow tests, which need real PDF files and Docling.

## Jobs of `ci.yml`

| Job | Checks | Services |
|---|---|---|
| Change detection | whether the run changes nothing but `Deliverables/` (see below) | |
| CI gate | the verdict over all jobs below; the check to require in a branch protection rule | |
| Frontend (typecheck · test · build) | `tsc`, Vitest with coverage thresholds (includes the frontend half of the Rule JSON 3.0 contract and the SBOM and license-notice checks), production build | |
| Python Lint (ruff) | `ruff check src/ tests/ scripts/` (rules F and E9) | |
| Backend (pytest, no slow tests) | mypy against a baseline, PostgreSQL integration tests (strict), all other tests, combined coverage threshold | PostgreSQL 17 |
| Browser End-to-End (Playwright, offline) | type check of `frontend/e2e/`, three browser tests against the real API | PostgreSQL 17 |
| Secret Scan (gitleaks) | the whole history of the checked-out commit | |
| Docker Build | `docker compose config`, backend and frontend images | |
| Docker Compose Smoke Test | after Docker Build: starts the stack, checks API, database connection and frontend; audits the Python packages installed in the backend image (reported, does not block) | |
| SBOM Validation | `sbom.spdx.json` exists and has the SPDX 2.3 structure | |
| Dependency Security | `pip-audit` and `npm audit`, each also when the other one fails (reported, does not block); one finding is excluded until 2 January 2027, see `security-cve-2026-137940.md` | |

The two backend jobs install Python through the composite action `.github/actions/setup-backend`.

## Deliverables-only runs, change detection and the CI gate

The Product Owners upload deliverables straight to `main`. Such a run needs no backend, frontend, browser or Docker
check, but it keeps the secret scan, the SBOM validation and the dependency audit. The workflow still always starts and
filters **per job**, never with `paths-ignore` (a skipped workflow leaves required checks pending for ever):

1. **Change detection** (`.github/scripts/detect_changes.py`) answers `deliverables_only=true` only when every changed
   file is under `Deliverables/`. It looks at the files of a push (`before..sha`, net difference *and* every single
   commit, so a code commit undone by a later one still counts) or of a pull request (the merge commit that is checked
   out against its first parent, so changes that arrived on the base later do not count). A rename is a deletion plus
   an addition, so moving a file into or out of `Deliverables/` is seen from both sides.
2. The jobs **Frontend, Python Lint, Backend, Browser End-to-End, Docker Build and Docker Compose Smoke Test** run unless
   the answer is exactly `true` (`needs.changes.outputs.deliverables_only != 'true'`). Python Lint is skipped as well:
   ruff checks only `backend/src`, `backend/tests` and `backend/scripts`.
3. The **CI gate** (`.github/scripts/ci_gate.py`) passes when every job succeeded, or the application jobs were skipped on
   a successful `deliverables_only=true`. It fails for any failed or cancelled job, a job that is skipped without that
   proof, a job missing from its `needs`, a job nobody classified in the script, and an unusable answer of the change
   detection. The informational Dependency Security may report findings (it stays `continue-on-error`) but must run.

**Everything runs** (the answer is `false`) for any file outside `Deliverables/`, including `.github/` (a change of the
workflow or the scripts); for deliverables that a test reads (`TEST_INPUTS` in the script; today
`Deliverables/sprint-05/issue-36-standard-evaluation/`, read by `backend/tests/test_digital_twins.py`); for the release
(a pull request from `develop` into `main`, and any merge commit pushed to `main`); for manual runs
(`workflow_dispatch`), new branches, forced pushes, a missing or unknown previous commit, an empty difference, a merge
commit that does not match its pull request, and any error of the script. If the change detection job itself fails, the
other jobs still run (their condition sees no `true`) and the gate is red.

A test that starts to read `Deliverables/` must be added to `TEST_INPUTS`; `backend/tests/ci/` fails otherwise. The tests
there run the scripts against throw-away git repositories, apply the `if` conditions of `ci.yml` and check the gate
for each scenario.

**Branch protection** (a GitHub setting, not changed here): require the check **CI gate** and not the single jobs, so
a Deliverables-only run, which skips several jobs, still satisfies the rule. The check names of the individual jobs
did not change.

## No paid Bedrock requests

Automated tests never call Amazon Bedrock:

- No workflow reads an AWS or Bedrock secret; `ci.yml` also sets `AWS_BEARER_TOKEN_BEDROCK` to an empty value.
  `tests/llm/test_no_live_bedrock.py` fails if a workflow starts to hand over such a credential.
- The pytest run and the browser-test server ignore AWS settings and `.env` and replace botocore's network send with a
  function that raises (`backend/tests/aws_guard.py`).
- Model answers are fakes with invented content. The browser-test server also refuses connections to anything but the
  local machine, and the browser tests fail on any request that leaves it.

The paid commands (`odos extract-rules`, `odos bedrock-check`) are not part of any workflow.

## PostgreSQL integration tests

Every test that uses the `db` fixture carries the marker `postgres` (added in `backend/tests/conftest.py`). CI runs
them in a step of their own with `ODOS_REQUIRE_DATABASE=1`: a database that is unreachable or misconfigured fails the
step. Without that variable (the local default) they are skipped with the reason.

`tests/integration/test_postgres_migrations.py` runs the SQL files of `backend/db` against real PostgreSQL: a fresh database
(as the Compose volume initializes it), applying the files twice, and the upgrade of an existing database to the
`cancelled` status.

With PostgreSQL running, an `odos_test` database and the `POSTGRES_*` variables exported (see
[database-poc.md](database-poc.md#run-the-tests-safely)), from `backend`:

```bash
ODOS_REQUIRE_DATABASE=1 python -m pytest -m "postgres and not slow"
```

## Rule JSON 3.0 contract

`contracts/rule-json-3.0/` holds documents that one side produces and the other side must read: the backend's rule set
and review state, and an edit made by the frontend. `backend/tests/rule_json/test_rule_json_contract.py` and
`frontend/src/demo/rule3Contract.test.ts` check them in the Backend and Frontend jobs. Regeneration after an intended
change is described in [the folder's README](../contracts/rule-json-3.0/README.md).
`frontend/src/demo/ruleSchemaSync.test.ts` additionally compares the type and modality labels with the schema.

## Browser tests

`frontend/e2e/` runs the built frontend in Chromium against `backend/tests/e2e_server.py`: the real API, parser, rule
extraction workflow, review and PostgreSQL. Only the Docling conversion (it downloads layout models) and the Bedrock
model are fakes. The tests cover upload, structure, extraction, review decisions, the blocked and the allowed export,
reopening after a reload, the refusal of a non-PDF, and the Definitions view with its PDF sources, its context items, download and a
structure-review correction.

To run them locally, with the PostgreSQL setup above and the backend installed with `pip install --no-deps -e '.[dev]'`,
from `frontend`:

```bash
npx playwright install chromium
```

```bash
ODOS_E2E_PYTHON=../backend/.venv/bin/python npm run test:e2e
```

`ODOS_E2E_PYTHON` names the Python with the backend installed (default `python`). `PLAYWRIGHT_CHANNEL=chrome` uses an
installed Google Chrome instead of the downloaded Chromium. The server empties the `_test` database when it starts, the
run builds the frontend into `dist/`, and the ports 8765 and 4173 must be free. A failed run in CI uploads the
Playwright report and traces.

## Secret scan

gitleaks runs from its container image, pinned by digest. To run it locally, from the repository root:

```bash
docker run --rm -v "$PWD:/repo:ro" ghcr.io/gitleaks/gitleaks:v8.30.1@sha256:c00b6bd0aeb3071cbcb79009cb16a60dd9e0a7c60e2be9ab65d25e6bc8abbb7f git /repo --log-opts="--full-history HEAD" --redact --no-banner --verbose
```

A real secret must be revoked; removing it from the files does not remove it from the history. `.gitleaksignore` lists
only findings that were checked to be false positives. Files that are not committed are not scanned.

## Static type checking

mypy checks `backend/src/odos` and `backend/scripts` (configuration in `backend/pyproject.toml`, version pinned in
`backend/requirements-ci.txt`). The findings that existed when the check was introduced are recorded in
`backend/mypy-baseline.txt` (384 findings); any other finding fails. The tests are not type checked.

From `backend`:

```bash
pip install -r requirements-ci.txt
```

```bash
python scripts/typecheck.py
```

After fixing recorded findings, `python scripts/typecheck.py --update` shrinks the baseline. Do not record new ones.
A finding is matched by file and message, so a change of a pinned library version can require a reviewed update. The
configuration checks as for Linux, which keeps local results close to those of CI.

## Coverage

| | Measured (2026-12-05) | Threshold | Before |
|---|---|---|---|
| Backend lines (`src/odos`, without slow tests, with PostgreSQL) | 85.6 % | 80 % | 70 % |
| Frontend lines | 90.9 % | 85 % | not measured |
| Frontend statements | 87.5 % | 82 % | not measured |
| Frontend functions | 86.3 % | 80 % | not measured |
| Frontend branches | 79.5 % | 74 % | not measured |

The thresholds are floors about five points under the measured values. The backend threshold is applied to the sum of
both test steps, so running one of them alone does not reach it. Frontend coverage counts all application sources,
also files no test imports; the browser tests do not contribute.

```bash
npm run test:coverage
```

## Caching and run time

- Both backend jobs install the CPU build of PyTorch first, as `backend/Dockerfile` does; PyPI's Linux build brings
  several GB of NVIDIA packages. The pip cache is keyed on `requirements.lock` and `requirements-ci.txt`.
- The lint job installs only ruff and has its own cache key.
- npm downloads and the Playwright browser are cached; the Docker jobs use the GitHub Actions layer cache.
- Newer commits cancel the running workflow of the same pull request.
- The database tests run one after the other, because they share a database. All other backend tests run in parallel, one
  pytest-xdist worker for each processor of the runner (four on `ubuntu-latest`).
- Coverage uses Python 3.12's `sys.monitoring` (`[tool.coverage.run]` in `backend/pyproject.toml`). It reports the same lines
  as coverage's default tracer, which more than doubled the time of the CPU-heavy tests.
- A Deliverables-only run is expected to take one to two minutes (the secret scan, about 45 s, is the longest of the jobs
  that remain; estimated from the job times of earlier runs) instead of 4–8 minutes.

### Time limits of the backend tests

GitHub's hosted runners differ in speed by a factor of two, so a run that needs most of its time limit fails on the next slow
runner. On 24 December 2026 `develop` was cancelled at 20 minutes that way, although the same tests had passed in the pull
request, in 18 minutes. The remaining tests now take 160 to 200 s, an estimated 290 s on the slowest runners. The limits:

| Limit | Database tests | Remaining tests | What happens |
|---|---|---|---|
| One test (`--timeout`) | 60 s | 120 s | the test fails with the stack of every thread, the others go on |
| The step (`--session-timeout`) | 180 s | 600 s | pytest stops, lists the slowest tests and fails |
| Two thirds of the step's limit | | 400 s | the run passes with the warning "Backend tests are getting slow" |
| The job (`timeout-minutes`) | 20 min | | GitHub cancels the job, and the CI gate fails |

On that warning, look at the list of the slowest tests at the end of the step and at the processor that the step "Install
the CI tools" prints: either tests became slow, or the runner is. Make the tests or the code faster before raising a limit.

Tests must not depend on each other's order or files: use `tmp_path`, and wait for a condition instead of a fixed time. To run
them as CI does, from `backend` (without `--numprocesses` they run one after the other):

```bash
pip install -r requirements-ci.txt
```

```bash
python -m pytest -m "not slow and not postgres" --numprocesses=logical --dist=worksteal
```

## Dependencies

An npm package added to the frontend must also appear in `sbom.spdx.json` and the license notices
(`frontend/notices/`), or the frontend tests fail. ruff, mypy, the pytest plugins in `backend/requirements-ci.txt`, pip-audit,
gitleaks and Playwright's browser are CI tools: they are not shipped and not part of the SBOM.

`pip-audit` runs twice, because the lockfile and the backend image can differ:

- *Dependency Security* audits `requirements.lock`. For packages the lock does not pin, pip-audit resolves the newest
  version, which need not be the installed one.
- *Docker Compose Smoke Test* audits the Python packages installed in the built image. A finding appears as a warning.

On 2 January 2027 only the audit of the image showed two outdated packages: `pip` 25.0.1 from the base image, and
`setuptools` 78.1.0, the newest version in the PyTorch package index, from which `backend/Dockerfile` installs torch. The
Dockerfile now pins pip, and `requirements.lock` pins setuptools. Nothing updates these pins automatically; raise them when
an audit reports them.

The Debian packages of the image are not audited: 433 of the 465 known records for them had no fix in Debian 12 on that day.

## Limitations

- The slow tests (Docling on real PDFs) are not part of `ci.yml`; `nightly.yml` needs partner files.
- The browser tests use Chromium only and do not cover the Docling conversion or a real model answer.
- mypy tolerates the recorded findings, and the options that would require annotations everywhere are off.
- Dependency Security does not block (`continue-on-error`, introduced for findings in transitive dependencies). On
  2026-12-05 neither audit reported a vulnerability for the locked dependencies, so it can be made blocking.
- SBOM Validation checks structure only; completeness is checked by `sbom.consistency.test.ts` in the Frontend job.
- Which jobs must pass before a merge is a branch protection setting on GitHub, not part of the repository; require the
  `CI gate` (see above). At the time of writing no rule requires any check.
- Change detection adds one short job in front of the application jobs (about 15–25 s of start-up on every run).
