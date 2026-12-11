"""Shared fixtures of the RUML and twin-mapping tests. Test data is fictional (FTS-1, validation-test-suite 02/03, the case
bundles in `tests/validation/fixtures`). `real_engine` / `engine` give the real RUML engine, a skip without one, and a
failure with ODOS_RUML_ENGINE_TESTS=required."""

from __future__ import annotations

import copy
import functools
import json
import os
from decimal import Decimal
from pathlib import Path

import pytest

from odos.validation.ruml.binding import load_twin, parse_binding
from odos.validation.ruml.engine import ENV_BINARY, RumlCliEngine
from odos.validation.ruml.errors import EngineUnavailable

HERE = Path(__file__).resolve().parent
BACKEND = HERE.parents[2]
REPO = BACKEND.parent
SPEC_RULES = BACKEND / "tests" / "rule_json_v3" / "fixtures" / "spec.rules-3.0.json"
TWIN_03 = REPO / "dev-fixtures" / "validation-test-suite" / "03-fictional-technical-equipment" / "twin.json"
FIXTURES = HERE.parent / "fixtures"
BINDING_03 = FIXTURES / "fts1-twin03.binding.json"
RULE = "r-5.2.2"

REQUIRED = os.environ.get("ODOS_RUML_ENGINE_TESTS") == "required"

_SPEC = json.loads(SPEC_RULES.read_text(encoding="utf-8"))


class Part:
    """One section of a case bundle with the small file interface the tests use (`read_text`, `read_bytes`). It keeps the
    section's exact text, so number literals (`2.50`) stay as written."""

    def __init__(self, raw: str, name: str):
        self.raw, self.name = raw, name

    def read_text(self, encoding: str = "utf-8") -> str:
        return self.raw

    def read_bytes(self) -> bytes:
        return self.raw.encode("utf-8")


@functools.lru_cache(maxsize=None)
def bundle(name: str) -> dict[str, Part]:
    """A case bundle `fixtures/<name>.case.json`: a JSON object whose top-level sections are returned as `Part`s."""
    text = (FIXTURES / f"{name}.case.json").read_text(encoding="utf-8")
    decoder, parts = json.JSONDecoder(), {}
    i = text.index("{") + 1
    while True:
        i += len(text[i:]) - len(text[i:].lstrip())
        if text[i] == "}":
            return parts
        key, i = decoder.raw_decode(text, i)
        i = text.index(":", i) + 1
        i += len(text[i:]) - len(text[i:].lstrip())
        _, end = decoder.raw_decode(text, i)
        parts[key] = Part(text[i:end], f"{name}.{key}")
        i = end
        i += len(text[i:]) - len(text[i:].lstrip())
        if text[i] == ",":
            i += 1


def real_engine(clock: str = "2026-12-10T12:00:00Z", timeout_s: int = 600) -> RumlCliEngine:
    """The real engine, or a skip when none is configured (a failure with ODOS_RUML_ENGINE_TESTS=required)."""
    eng = RumlCliEngine(clock=clock, timeout_s=timeout_s)
    try:
        eng.check_available()
    except EngineUnavailable as exc:
        if REQUIRED:
            pytest.fail(f"ODOS_RUML_ENGINE_TESTS=required but the RUML engine is unavailable: {exc}")
        pytest.skip(f"RUML engine not configured ({exc}); run with ODOS_RUML_ENGINE_TESTS=required {ENV_BINARY}=<path>")
    return eng


@pytest.fixture(scope="module")
def engine():
    return real_engine()


@pytest.fixture
def spec_rules() -> dict:
    return copy.deepcopy(_SPEC)


@pytest.fixture
def binding_data() -> dict:
    return json.loads(BINDING_03.read_text(encoding="utf-8"))


@pytest.fixture
def binding(binding_data):
    return parse_binding(binding_data)


@pytest.fixture
def twin03() -> list[dict]:
    return load_twin(TWIN_03)


def _dec(v):
    return Decimal(v) if isinstance(v, str) else v


def stair_objects(sid: str, steps, *, purpose="maintenance_access", drive="non_powered", category="permanent_access",
                  classification=True) -> list[dict]:
    """Twin objects of one model stair. `steps`: list of (rise, tread) with None for a missing value, None for no step
    list at all, or any other value to be stored verbatim as `steps`. Values given as strings become exact Decimals."""
    stair: dict = {"@type": "ModelStair", "@id": f"ModelStair/{sid}", "identifier": sid}
    out = [stair]
    if classification:
        cls = {"@type": "AccessClassification", "@id": f"AccessClassification/{sid}-classification",
               "evidence_id": f"ev-{sid}"}  # the classification is proven (FTS-1 1.1)
        for key, value in (("purpose", purpose), ("drive", drive), ("model_category", category)):
            if value is not None:
                cls[key] = value
        stair["classification"] = cls["@id"]
        out.append(cls)
    if isinstance(steps, list):
        refs = []
        for n, (h, a) in enumerate(steps, 1):
            step = {"@type": "StairStep", "@id": f"StairStep/{sid}-{n:02d}"}
            if h is not None:
                step["rise_mm"] = _dec(h)
            if a is not None:
                step["tread_mm"] = _dec(a)
            refs.append(step["@id"])
            out.append(step)
        stair["steps"] = refs
    elif steps is not None:
        stair["steps"] = steps
    return out


@pytest.fixture
def make_stair():
    return stair_objects
