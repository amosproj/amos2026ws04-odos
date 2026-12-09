# Continuous integration and quality gates

The workflows are in `.github/workflows/`. `ci.yml` runs on pushes and pull requests to `main` and `develop`;
`nightly.yml` is started by hand and runs the slow tests, which need real PDF files and Docling.

## Jobs of `ci.yml`

| Job | Checks | Services |
|---|---|---|
| Frontend (typecheck · test · build) | `tsc`, Vitest with coverage thresholds (includes the frontend half of the Rule JSON 3.0 contract and the SBOM and license-notice checks), production build | |
| Python Lint (ruff) | `ruff check src/ tests/ scripts/` (rules F and E9) | |
| Backend (pytest, no slow tests) | mypy against a baseline, PostgreSQL integration tests (strict), all other tests, combined coverage threshold | PostgreSQL 17 |
| Browser End-to-End (Playwright, offline) | type check of `frontend/e2e/`, three browser tests against the real API | PostgreSQL 17 |
| Secret Scan (gitleaks) | the whole history of the checked-out commit | |
| Docker Build | `docker compose config`, backend and frontend images | |
| Docker Compose Smoke Test | starts the stack, checks API, database connection and frontend (after Docker Build) | |
| SBOM Validation | `sbom.spdx.json` exists and has the SPDX 2.3 structure | |
| Dependency Security | `pip-audit`, `npm audit` (reported, does not block) | |

The two backend jobs install Python through the composite action `.github/actions/setup-backend`.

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

## Dependencies

An npm package added to the frontend must also appear in `sbom.spdx.json` and the license notices
(`frontend/notices/`), or the frontend tests fail. ruff, mypy, pip-audit, gitleaks and Playwright's browser are CI
tools: they are not shipped and not part of the SBOM.

## Limitations

- The slow tests (Docling on real PDFs) are not part of `ci.yml`; `nightly.yml` needs partner files.
- The browser tests use Chromium only and do not cover the Docling conversion or a real model answer.
- mypy tolerates the recorded findings, and the options that would require annotations everywhere are off.
- Dependency Security does not block (`continue-on-error`, introduced for findings in transitive dependencies). On
  2026-12-05 neither audit reported a vulnerability for the locked dependencies, so it can be made blocking.
- SBOM Validation checks structure only; completeness is checked by `sbom.consistency.test.ts` in the Frontend job.
- Which jobs must pass before a merge is a branch protection setting on GitHub, not part of the repository.
