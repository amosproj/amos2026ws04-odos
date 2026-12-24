"""The Rule JSON schema (`backend/schemas/rule-json/3.0/rule.schema.json`), its validators and readable schema errors.

Rule JSON 3.0 is the only format ODOS writes and reads. A rule set is `{"schemaVersion": "3.0", "document", "entities",
"facts", "scopes", "rules"}`; one rule is checked with `rule_validator()` against `$defs/Rule`, its vocabulary with the
rule set (`rule_set_validator()`).

The Rule JSON 2.0 schema is kept for the record in `backend/schemas/rule-json/2.0/` and is not used. `file_version` only
recognises a stored 2.0 file, so that a job extracted before 3.0 is reported as needing a new extraction instead of being
read as something it is not."""

from __future__ import annotations

import functools
import json
import re
from pathlib import Path
from typing import Any

from jsonschema import Draft202012Validator, FormatChecker, ValidationError
from jsonschema.exceptions import best_match

SCHEMA_DIR = Path(__file__).resolve().parents[3] / "schemas" / "rule-json"
VERSION = "3.0"
HISTORICAL_VERSIONS = ("2.0",)  # kept in SCHEMA_DIR for the record; never used to read or write rules


def schema_path(version: str = VERSION) -> Path:
    if version != VERSION and version not in HISTORICAL_VERSIONS:
        raise ValueError(f"Unknown Rule JSON version {version!r}")
    return SCHEMA_DIR / version / "rule.schema.json"


@functools.cache
def rule_schema() -> dict:
    """The schema of a Rule JSON 3.0 rule set."""
    return json.loads(schema_path().read_text(encoding="utf-8"))


@functools.cache
def rule_validator() -> Draft202012Validator:
    """Validates one rule (`$defs/Rule`); use `rule_set_validator` for a whole rule set."""
    schema = {**rule_schema(), "$ref": "#/$defs/Rule"}
    for key in ("type", "required", "properties", "additionalProperties"):
        schema.pop(key, None)
    return Draft202012Validator(schema, format_checker=FormatChecker())


@functools.cache
def rule_set_validator() -> Draft202012Validator:
    return Draft202012Validator(rule_schema(), format_checker=FormatChecker())


def file_version(data) -> str | None:
    """The Rule JSON version of a parsed rules file: "3.0" for a 3.0 rule set, "2.0" for a stored 2.0 file (a list of 2.0
    records, or an envelope with such a list), None when it is neither."""
    if isinstance(data, dict) and data.get("schemaVersion") == VERSION:
        return VERSION
    rules = data.get("rules") if isinstance(data, dict) else data
    if isinstance(rules, list) and "schemaVersion" not in (data if isinstance(data, dict) else {}):
        versions = {r.get("schemaVersion") for r in rules if isinstance(r, dict)}
        if versions <= {"2.0", None}:
            return "2.0"
    return None


# ── readable schema errors ────────────────────────────────────────────────────────────────────────────────────────────

_NAME = re.compile(r"^[A-Za-z0-9_.-]{1,60}$")


def _compact(value: Any, limit: int = 160) -> str:
    text = json.dumps(value, ensure_ascii=False, separators=(",", ":"))
    return text if len(text) <= limit else text[: limit - 1] + "…"


def _closest_branch(error: ValidationError) -> ValidationError:
    """The error of the `oneOf` / `anyOf` branch the value was evidently meant for. jsonschema's `best_match` may pick
    a branch for another kind of value ("expected type number, string, boolean" for an operation whose fact name is
    wrong). A branch fits unless it fails at the value itself on its type, or requires keys of which the value has
    none (an operation has `op`, a fact reference `fact`); of the fitting branches the one whose error lies deepest wins,
    then the one with the fewest errors."""
    branches: dict = {}
    for sub in error.context:
        branches.setdefault(sub.relative_schema_path[0] if sub.relative_schema_path else None, []).append(sub)
    instance = error.instance

    def fits(errors) -> bool:
        for e in errors:
            if e.relative_path:
                continue
            if e.validator == "type":
                return False
            if e.validator == "required" and isinstance(instance, dict) and not any(k in instance for k in e.validator_value):
                return False
            if e.validator == "additionalProperties" and isinstance(instance, dict) and isinstance(e.schema, dict) \
                    and not set(instance) & set(e.schema.get("properties", {})):
                return False
        return True

    fitting = [errors for errors in branches.values() if fits(errors)]
    if len(fitting) >= 1:
        return best_match(max(fitting, key=lambda errors: (max(len(e.absolute_path) for e in errors), -len(errors))))
    return best_match(error.context)


def describe_schema_error(error: ValidationError) -> str:
    """The most specific reason (for a `oneOf` failure the closest branch), as `path: what is wrong`. The text comes from
    the schema (keyword, expected type, allowed values, required or forbidden property names), never from the record:
    jsonschema's own messages quote the offending value or even the whole record, which is document text, and were cut off
    at 300 characters before the actual defect. Property names of the record are shown only if they are plain identifiers."""
    while error.context:
        error = _closest_branch(error)
    where = "/".join(str(p) for p in error.absolute_path) or "(record)"
    rule, expected, instance = error.validator, error.validator_value, error.instance
    if rule == "required":
        what = "missing required property " + ", ".join(repr(k) for k in expected if not isinstance(instance, dict) or k not in instance)
    elif rule == "dependentRequired" and isinstance(expected, dict) and isinstance(instance, dict):
        what = "; ".join(f"{k!r} needs " + ", ".join(repr(n) for n in needs if n not in instance)
                         for k, needs in expected.items() if k in instance and not set(needs) <= set(instance))
    elif rule == "additionalProperties" and isinstance(instance, dict) and isinstance(error.schema, dict):
        known = set(error.schema.get("properties", {}))
        extra = sorted(k for k in instance if k not in known)
        what = "unexpected property " + ", ".join(repr(k) if isinstance(k, str) and _NAME.match(k) else "<name omitted>" for k in extra)
        if extra == ["forbid"] and "require" in instance:
            what += " beside 'require': a sentence with a prohibition and a duty is two rules"
    elif rule == "enum":
        what = f"not one of {_compact(expected)}"
    elif rule == "const":
        what = f"must be {_compact(expected)}"
    elif rule == "type":
        what = f"expected type {_compact(expected)}"
    elif rule == "pattern" and isinstance(expected, str) and "[a-z][a-z0-9_]*" in expected:
        what = "not a name in ASCII snake_case (a-z, 0-9, _; entity.property for a fact)"
        if isinstance(instance, str) and instance.startswith("$"):
            what = ("an item of a quantifier has no value or list of its own here: compare a fact of it (`$item.property`, for its "
                    "kind an enum); a quantifier over the parts of an item is a fact of that item (a number, or yes/no)")
    elif rule == "minItems":
        what = f"needs at least {expected} item(s)"
    elif rule == "not" and isinstance(expected, dict) and set(expected) == {"required"}:
        what = ("property " + ", ".join(repr(k) for k in expected["required"])
                + " is not allowed here: it is mutually exclusive with another property of the record that is also present")
    elif rule == "not" and isinstance(expected, dict) and isinstance(instance, dict) and isinstance(expected.get("anyOf"), list) \
            and all(isinstance(e, dict) and set(e) == {"required"} for e in expected["anyOf"]):
        extra = [k for e in expected["anyOf"] for k in e["required"] if k in instance]
        kind = instance.get("type") if isinstance(instance.get("type"), str) else "record"
        what = f"a {kind} has no " + ", ".join(repr(k) for k in extra)
        if kind == "definition":
            what += ": a case the text leaves out or treats differently is part of `means`"
    elif rule == "not":
        what = f"must not match {_compact(expected)}"
    else:
        what = f"fails the schema keyword '{rule}' ({_compact(expected)})"
    return f"{where}: {what}"[:400]
