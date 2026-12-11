"""Package boundaries inside `odos.validation`, checked on the imports themselves.

* `shared` and `shacl` know nothing of `ruml` or `twin_mapping`.
* `ruml` (the validation engine integration) does not import `twin_mapping` (the engine-independent mapping component).
* `twin_mapping` never imports the engine side of `ruml` (engine, pipeline, converter, report, service internals): it
  reads and checks the `odos-twin-mapping` contract and the twin, nothing else. The few `ruml` modules it still uses
  are listed here on purpose, so that the dependency can only shrink (the contract belongs in `shared` in the long run)."""

from __future__ import annotations

import ast
from pathlib import Path

import pytest

import odos.validation as validation

ROOT = Path(validation.__file__).parent

# the ruml modules twin_mapping may import today: the mapping contract, its error type, the twin reader and the
# input-error type of the run API (the router only)
ALLOWED_RUML_FROM_TWIN_MAPPING = {
    "odos.validation.ruml.mapping", "odos.validation.ruml.errors", "odos.validation.ruml.binding", "odos.validation.ruml.service"}
ENGINE_SIDE = ("engine", "pipeline", "convert", "report", "gaps", "expressions", "numeric")


def imports(path: Path) -> set[str]:
    found: set[str] = set()
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        if isinstance(node, ast.ImportFrom) and node.module and node.level == 0:
            found.add(node.module)
            found.update(f"{node.module}.{alias.name}" for alias in node.names)
        elif isinstance(node, ast.Import):
            found.update(alias.name for alias in node.names)
    return found


def modules(package: str) -> list[Path]:
    return sorted((ROOT / package).rglob("*.py"))


@pytest.mark.parametrize("package", ["shared", "shacl"])
def test_shared_and_shacl_do_not_depend_on_ruml_or_twin_mapping(package):
    for path in modules(package):
        bad = {m for m in imports(path) if m.startswith(("odos.validation.ruml", "odos.validation.twin_mapping"))}
        assert not bad, f"{path.relative_to(ROOT)} imports {sorted(bad)}"


def test_ruml_does_not_depend_on_twin_mapping():
    for path in modules("ruml"):
        bad = {m for m in imports(path) if m.startswith("odos.validation.twin_mapping")}
        assert not bad, f"{path.relative_to(ROOT)} imports {sorted(bad)}"


def test_twin_mapping_never_imports_the_engine_side_of_ruml():
    for path in modules("twin_mapping"):
        for module in imports(path):
            if not module.startswith("odos.validation.ruml"):
                continue
            top = ".".join(module.split(".")[:4])
            assert top in ALLOWED_RUML_FROM_TWIN_MAPPING, f"{path.relative_to(ROOT)} imports {module}"
            assert not (top == "odos.validation.ruml.service" and path.name != "router.py"), f"{path.name} imports the run service"
            assert module.split(".")[3] not in ENGINE_SIDE
