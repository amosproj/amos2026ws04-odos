"""Reading the model's answer, and preserving an unusable answer for diagnosis.

WHY A MALFORMED ANSWER USED TO FAIL A WHOLE EXTRACTION. The answer is one JSON document of 10k-20k tokens holding every
record. `json.loads` accepts it only if all of it is valid: one defect anywhere (an unescaped quote inside German text,
a missing comma, a comment, prose after the JSON that contains a brace) made the whole answer unusable, every record was
lost with it, and the answer itself was discarded, so the cause could not be found afterwards.

Structured output (Bedrock Converse `outputConfig.textFormat`, JSON schema) would make the answer parseable by
construction, but it accepts only a subset of JSON Schema (no recursive schemas, no `oneOf`/`not`, no numeric bounds,
`additionalProperties: false` on every object, at most 12 optional properties in all; AWS user guide "Structured
outputs"). The Rule JSON schema needs all of these (recursive predicates and requirement expressions, `oneOf` branches,
many optional properties), so it cannot be passed as is, and the schema is not to be changed. Instead:

* `parse_model_output` is conservative: the answer is used only if it is exactly a JSON value, or a JSON value with
  surrounding text (a code fence, a sentence before or after). Strict parsing always comes first. The one edit it makes
  is the QUOTATION-MARK REPAIR below. If that fails it raises `OutputParseError`, which carries the position of the
  defect (never the text), the repairs made and the records that are complete JSON objects before the defect
  (`salvaged`), for the caller to decide about;
* `save_diagnostic` writes the unusable answer to a restricted file (directory 0700, file 0600, newest
  `DIAGNOSTICS_KEPT` kept) so it can be inspected; logs carry only its ID, length and hash.

QUOTATION-MARK REPAIR. Models copy a quotation of the source („Wartungszugang“, “exit door”) but often close it with an
ASCII `"`, which ends the JSON string early: the whole answer becomes unreadable although its content is complete. Only
this defect is repaired, and only where it is unambiguous: the decoder stopped right after a string (at most a `,` or
`:` in between), that string ended on an unescaped `"`, and inside it a typographic quotation is still open. That `"`
becomes the closing mark of the open quotation (“ after „, ” after “). Each repair is listed with its position, at most
`MAX_QUOTE_REPAIRS` per answer; valid JSON, escaped quotes and every other defect are never touched.

Whatever is recovered is only a proposal: every record still goes through provenance rewrite, repair, checks and schema
validation in `odos.llm.rule_extraction`.
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

log = logging.getLogger("odos.llm.model_output")

DIAGNOSTICS_KEPT = 20
_FENCE = re.compile(r"^\s*```(?:json)?\s*\n(.*?)\n\s*```\s*$", re.DOTALL)
# never in a diagnostic file, whatever the model wrote: Bedrock API keys ("ABSK..."), AWS access key IDs, bearer tokens
_SECRETS = re.compile(r"ABSK[A-Za-z0-9+/=]{16,}|\b(?:AKIA|ASIA)[A-Z0-9]{16}\b|(?i:bearer)\s+[A-Za-z0-9._~+/=-]{16,}")


MAX_QUOTE_REPAIRS = 50
# opening typographic quotation mark -> its closing mark (German „…“, English “…”)
_CLOSING_QUOTE = {"„": "“", "“": "”"}
# the decoder messages for "a string ended where the JSON does not allow it"
_STRING_ENDED_EARLY = ("Expecting ',' delimiter", "Expecting ':' delimiter", "Expecting property name enclosed in double quotes")


class OutputParseError(ValueError):
    """The answer is not usable JSON. `reason` and `line`/`column` locate the defect; `salvaged` are the complete
    record objects before it, `repairs` the quotation marks repaired before giving up. No part of the answer's text is in
    the message."""

    def __init__(self, reason: str, *, line: int | None = None, column: int | None = None, salvaged: list | None = None,
                 repairs: list | None = None):
        where = f" at line {line}, column {column}" if line is not None else ""
        super().__init__(f"{reason}{where}")
        self.reason, self.line, self.column, self.salvaged = reason, line, column, salvaged or []
        self.repairs = repairs or []


@dataclass
class ParsedOutput:
    rules: list[Any]
    mode: str  # "exact": the answer is the JSON; "embedded": JSON with text around it (ignored)
    ignored_chars: int = 0  # characters around the JSON that were ignored (their content is not kept)
    notes: list[str] = field(default_factory=list)
    repairs: list[dict] = field(default_factory=list)  # quotation marks repaired: position, line, column, from, to


def _rules_of(data: Any) -> list | None:
    rules = data.get("rules") if isinstance(data, dict) else data
    return rules if isinstance(rules, list) else None


def _open_quotation(body: str) -> str | None:
    """The closing mark of a typographic quotation that is still open at the end of `body`, if any."""
    expected: list[str] = []
    for ch in body:
        if expected and ch == expected[-1]:
            expected.pop()
        elif ch in _CLOSING_QUOTE:
            expected.append(_CLOSING_QUOTE[ch])
    return expected[-1] if expected else None


def _quote_repair(text: str, error: json.JSONDecodeError) -> dict | None:
    """The repair of the ASCII quote that ended a string inside an open quotation at `error`, or None if the defect is
    anything else."""
    if not error.msg.startswith(_STRING_ENDED_EARLY):
        return None
    end = error.pos - 1
    while end >= 0 and text[end].isspace():
        end -= 1
    if end >= 0 and text[end] in ",:":
        end -= 1
        while end >= 0 and text[end].isspace():
            end -= 1
    if end < 1 or text[end] != '"' or _escaped(text, end):
        return None
    start = end - 1  # the opening quote of that string: the previous unescaped `"`
    while start >= 0 and (text[start] != '"' or _escaped(text, start)):
        start -= 1
    closing = _open_quotation(text[start + 1:end]) if start >= 0 else None
    if closing is None:
        return None
    line = text.count("\n", 0, end) + 1
    return {"position": end, "line": line, "column": end - text.rfind("\n", 0, end), "from": '"', "to": closing}


def _escaped(text: str, index: int) -> bool:
    backslashes = 0
    while index - backslashes - 1 >= 0 and text[index - backslashes - 1] == "\\":
        backslashes += 1
    return backslashes % 2 == 1


def parse_model_output(text: str) -> ParsedOutput:
    """The `rules` list of `{"rules": [...]}` (a bare list is tolerated). Raises `OutputParseError`."""
    candidate = text.strip()
    if m := _FENCE.match(candidate):
        candidate = m.group(1).strip()
    fenced = len(text.strip()) - len(candidate)
    try:
        data = json.loads(candidate)
    except json.JSONDecodeError as first:
        error: json.JSONDecodeError = first
    else:
        rules = _rules_of(data)
        if rules is None:
            raise OutputParseError('the answer is JSON but not an object with a "rules" list')
        return ParsedOutput(rules, "exact", fenced)

    decoder = json.JSONDecoder()
    starts = [i for i in (candidate.find("{"), candidate.find("[")) if i >= 0]
    repairs: list[dict] = []
    if starts:
        start = min(starts)
        while True:
            try:
                data, end = decoder.raw_decode(candidate, start)
            except json.JSONDecodeError as e:
                error = e
                repair = _quote_repair(candidate, e) if len(repairs) < MAX_QUOTE_REPAIRS else None
                if repair is None:
                    break
                candidate = candidate[:repair["position"]] + repair["to"] + candidate[repair["position"] + 1:]
                repairs.append(repair)
                continue
            rules = _rules_of(data)
            if rules is None:
                break
            ignored = start + len(candidate) - end
            notes = [f"{len(repairs)} quotation mark(s) repaired"] if repairs else []
            if start == 0 and end == len(candidate):
                return ParsedOutput(rules, "exact", fenced, notes, repairs)
            return ParsedOutput(rules, "embedded", ignored, [f"{ignored} characters of text around the JSON were ignored", *notes], repairs)
    raise OutputParseError(error.msg, line=error.lineno, column=error.colno, salvaged=_salvage(candidate, decoder),
                           repairs=repairs)


def _salvage(text: str, decoder: json.JSONDecoder) -> list:
    """The complete JSON objects at the start of the `rules` array, up to the first that does not parse."""
    m = re.search(r'"rules"\s*:\s*\[', text)
    if not m:
        return []
    position, records = m.end(), []
    while True:
        while position < len(text) and text[position] in " \t\r\n,":
            position += 1
        if position >= len(text) or text[position] != "{":
            return records
        try:
            record, position = decoder.raw_decode(text, position)
        except json.JSONDecodeError:
            return records
        records.append(record)


# ── diagnostics ───────────────────────────────────────────────────────────────────────────────────────────────────────


def redact(text: str, secrets: tuple[str, ...] = ()) -> str:
    for secret in secrets:
        if secret:
            text = text.replace(secret, "***")
    return _SECRETS.sub("***", text)


def save_diagnostic(directory: Path, *, text: str, error: str, metadata: dict, secrets: tuple[str, ...] = (),
                    keep: int = DIAGNOSTICS_KEPT) -> str:
    """Write an unusable answer to `directory` (created 0700; the file is 0600) and return its diagnostic ID. The
    answer is model output about the document and stays on the server: it is never logged or served by the API."""
    directory.mkdir(parents=True, exist_ok=True)
    os.chmod(directory, 0o700)
    diagnostic_id = f"{datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')}-{uuid.uuid4().hex[:12]}"
    body = redact(text, secrets)
    record = {"diagnosticId": diagnostic_id, "error": error, **metadata, "responseChars": len(text),
              "responseSha256": hashlib.sha256(text.encode("utf-8")).hexdigest(), "response": body}
    path = directory / f"{diagnostic_id}.json"
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as out:
        json.dump(record, out, ensure_ascii=False, indent=2)
    for old in sorted(directory.glob("*.json"))[:-keep] if keep > 0 else []:
        old.unlink(missing_ok=True)
    log.warning("unusable model answer kept as diagnostic %s (%d characters, sha256 %s): %s", diagnostic_id, len(text),
                record["responseSha256"][:16], error)
    return diagnostic_id


def default_diagnostics_dir(environ: dict | None = None) -> Path:
    """ODOS_LLM_DIAGNOSTICS_DIR, else a private folder in the user's cache (never inside the repository)."""
    env = os.environ if environ is None else environ
    configured = (env.get("ODOS_LLM_DIAGNOSTICS_DIR") or "").strip()
    return Path(configured) if configured else Path.home() / ".cache" / "odos" / "llm-diagnostics"
