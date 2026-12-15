"""Shared inputs of the mapping-generator tests. All data is fictional: the three cross-domain fixtures (written for
these tests, with gold mappings written before the generator existed), FTS-1 with twin 03, and the synthetic robot rules
with twin 02."""

from __future__ import annotations

import json
from decimal import Decimal
from pathlib import Path

from fastapi import FastAPI
from fastapi.testclient import TestClient

from odos.validation.twin_mapping.router import create_router
from ruml.conftest import FIXTURES, bundle, real_engine  # noqa: F401  (real_engine: used by the engine tests)

HERE = Path(__file__).resolve().parent
BACKEND = HERE.parents[2]
REPO = BACKEND.parent
FIX = FIXTURES
VTS = REPO / "dev-fixtures" / "validation-test-suite"


def load(path, decimals: bool = False):
    return json.loads(path.read_text(encoding="utf-8"), parse_float=Decimal if decimals else float)


# name -> (rules, twin, schema, gold mapping): `Part`s of a case bundle, or files of the shared fictional test suite
def _bundled(name: str):
    b = bundle(name)
    return (b["rules"], b["twin"], b["schema"], b["gold"])


CASES = {
    "electrical-de": _bundled("electrical-de"),
    "gewaesser-en": _bundled("gewaesser-en"),
    "records-fr": _bundled("records-fr"),
    "fts1-twin03": (BACKEND / "tests" / "rule_json_v3" / "fixtures" / "spec.rules-3.0.json",
                    VTS / "03-fictional-technical-equipment" / "twin.json",
                    VTS / "03-fictional-technical-equipment" / "ontology.json", FIX / "fts1-twin03.mapping.json"),
    "robot-twin02": (bundle("robot")["rules"], VTS / "02-industrial-robot" / "twin.json",
                     VTS / "02-industrial-robot" / "ontology.json", bundle("robot")["mapping"]),
    # Generator 2.0 blind fixtures (written with their gold before any 2.0 change): a technical and a legal domain
    "rack-it": _bundled("rack-it"),
    "clinic-nl": _bundled("clinic-nl"),
}
CROSS_DOMAIN = ("electrical-de", "gewaesser-en", "records-fr")
BLIND2 = ("rack-it", "clinic-nl")


def case(name: str):
    rules, twin, schema, gold = CASES[name]
    return load(rules), load(twin, decimals=True), load(schema), load(gold)


def gold_entities(gold: dict) -> dict[str, list[str]]:
    return {n: list(e["classes"]) for n, e in gold["entities"].items()}


def make_client(monkeypatch, job_rules, env: dict | None = None, *, raise_server_exceptions: bool = True) -> TestClient:
    """An API client for the twin-mapping router. `env` names the variables to set (a value) or remove (None): the suite
    must not depend on which optional model or assistant a machine has configured."""
    for key, value in (env or {}).items():
        monkeypatch.setenv(key, value) if value else monkeypatch.delenv(key, raising=False)
    app = FastAPI()
    app.include_router(create_router(job_rules))
    return TestClient(app, raise_server_exceptions=raise_server_exceptions)
