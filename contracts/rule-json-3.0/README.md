# Rule JSON 3.0 contract between backend and frontend

The schema is `backend/schemas/rule-json/3.0/rule.schema.json`. These files check that both sides still agree on it in
practice. All content is invented; the model answer is faked.

| File | Written by | Checked by |
|---|---|---|
| `legal.json`, `model-answer.json` | hand (inputs) | used by the backend test |
| `rules.json` | backend: the real extraction workflow on those inputs | backend: still produced unchanged and schema-valid; frontend: every rule and scope is read and rendered |
| `edited-rule.json` | frontend: the simple rule editor | frontend: still produced unchanged; backend: valid, and accepted by the review API |
| `review-state.json` | backend: `GET /api/jobs/{id}/rule-reviews` after an edit, two acceptances and a rejection | backend: still produced unchanged (needs PostgreSQL); frontend: entries, decisions and the edit are applied |
| `frontend-ruleset.json` | frontend: the rule set its component tests use | frontend: still unchanged; backend: schema-valid |

The frontend also reads and renders every `backend/tests/rule_json_v3/fixtures/*.rules-3.0.json`.

Tests: `backend/tests/rule_json/test_rule_json_contract.py` and `frontend/src/demo/rule3Contract.test.ts`. After an intended
change of either side, regenerate and review the diff of this folder:

```bash
cd backend && ODOS_UPDATE_CONTRACTS=1 python -m pytest tests/rule_json/test_rule_json_contract.py
```

```bash
cd frontend && ODOS_UPDATE_CONTRACTS=1 npx vitest run src/demo/rule3Contract.test.ts
```

The files depend on each other: after changing `model-answer.json` or the extraction output, run the backend command,
then the frontend command, then the backend command again. The first runs may fail while a file is still outdated.
