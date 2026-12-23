"""Reading the model's answer.

The answer is one JSON object of up to 20k tokens holding every record. `json.loads` accepts it only if all of it is
valid: one defect anywhere (an unescaped quote inside German text, a missing comma, a comment, prose around the JSON)
would make the whole answer unusable. Structured output (Bedrock Converse `outputConfig.textFormat`, JSON schema) would
make the answer parseable by construction, but it accepts only a subset of JSON Schema (no recursive schemas, no
`oneOf`/`not`, at most 12 optional properties in all; AWS user guide "Structured outputs"), which the Rule JSON schema
needs. Instead `parse_model_output` is conservative: strict parsing comes first, the only edits it makes are the two
repairs below, and if the answer still does not decode it raises `OutputParseError`, which carries the
position of the defect (never the text), the repairs made and the records that are complete JSON objects before the
defect (`salvaged`), for the caller to decide about. Every raw answer is kept in the extraction report, never in a log.

QUOTATION-MARK REPAIR. Models copy a quotation of the source („Wartungszugang“, “exit door”) but often close it with an
ASCII `"`, which ends the JSON string early: the whole answer becomes unreadable although its content is complete. Only
this defect is repaired, and only where it is unambiguous: the decoder stopped right after a string (at most a `,` or
`:` in between), that string ended on an unescaped `"`, and inside it a typographic quotation is still open. That `"`
becomes the closing mark of the open quotation (“ after „, ” after “). Each repair is listed with its position, at most
`MAX_QUOTE_REPAIRS` per answer; valid JSON, escaped quotes and every other defect are never touched.

BRACKET THAT CLOSES NOTHING. In deeply nested logic a model writes one closing bracket too many ("…]}}}],": live
comparison of 2026-12-23, a whole correction was lost for it). Where the decoder expects the next element or the end of
a list and finds a `}` (or, in an object, a `]`), that bracket has no partner in any reading: it becomes a blank. A
missing bracket is not repaired: where it belongs would decide what the logic says.

Whatever is recovered is only a proposal: every record still goes through the checks and schema validation of
`odos.llm.extraction.runner`.

WHICH OBJECT IS THE ANSWER. A model that reasons before it answers writes prose around the JSON: a number pair like
`[145, 195]`, a quoted snippet `{"op": "not", …}`, a first draft in a code fence and, after "let me correct that", the
answer it means. Reading from the first bracket then takes the wrong thing: in the benchmark of 2026-12-03 a pair of
numbers was read as "two rules" and a complete answer of 10,000 tokens was lost while the part was reported as
complete, and twice the draft was used instead of the revised answer. The answer is therefore chosen, not found: only an
OBJECT with a `rules` list counts, every such object of the reply is looked at, and the LAST one is the answer. An object
that starts a line, carries `"rules": [` and does not decode is a broken answer: nothing inside it is read as an answer,
and if no complete answer follows it the reply is unreadable (with the position of its defect and its complete records
as `salvaged`), so the caller asks for a repair instead of going on with a fragment. `json_objects` is the same scan for
the other replies (source check).
"""

from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any


_FENCE = re.compile(r"^\s*```(?:json)?\s*\n(.*?)\n\s*```\s*$", re.DOTALL)
# never in a stored report, whatever the model wrote: Bedrock API keys ("ABSK..."), AWS access key IDs, bearer tokens
_SECRETS = re.compile(r"ABSK[A-Za-z0-9+/=]{16,}|\b(?:AKIA|ASIA)[A-Z0-9]{16}\b|(?i:bearer)\s+[A-Za-z0-9._~+/=-]{16,}")


MAX_QUOTE_REPAIRS = 50
# opening typographic quotation mark -> its closing mark (German „…“, English “…”)
_CLOSING_QUOTE = {"„": "“", "“": "”"}
# the decoder messages for "a string ended where the JSON does not allow it"
_STRING_ENDED_EARLY = ("Expecting ',' delimiter", "Expecting ':' delimiter", "Expecting property name enclosed in double quotes")


class OutputParseError(ValueError):
    """The answer is not usable JSON. `reason` and `line`/`column` locate the defect; `salvaged` are the complete
    record objects before it, `repairs` the characters repaired before giving up. No part of the answer's text is in
    the message. `salvaged_data` are the members of the answer object that are complete before the defect (the
    declarations `entities`, `facts`, `scopes` come before `rules` in the answer format), without `rules`."""

    def __init__(self, reason: str, *, line: int | None = None, column: int | None = None, salvaged: list | None = None,
                 repairs: list | None = None, salvaged_data: dict | None = None):
        where = f" at line {line}, column {column}" if line is not None else ""
        super().__init__(f"{reason}{where}")
        self.reason, self.line, self.column, self.salvaged = reason, line, column, salvaged or []
        self.repairs = repairs or []
        self.salvaged_data = salvaged_data or {}


@dataclass
class ParsedOutput:
    rules: list[Any]
    mode: str  # "exact": the answer is the JSON; "embedded": JSON with text around it (ignored)
    ignored_chars: int = 0  # characters around the JSON that were ignored (their content is not kept)
    notes: list[str] = field(default_factory=list)
    repairs: list[dict] = field(default_factory=list)  # characters repaired: position, line, column, from, to
    data: dict | None = None  # the whole answer object (with entities, facts and scopes)
    answer_objects: int = 1  # complete answer objects in the reply; the last one was used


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


def _bracket_repair(text: str, start: int, error: json.JSONDecodeError) -> dict | None:
    """The closing bracket at `error` that has no partner in the JSON that starts at `start`, or None."""
    at = error.pos
    if not error.msg.startswith("Expecting ',' delimiter") or at >= len(text) or text[at] not in "]}":
        return None
    open_, in_string, i = [], False, start
    while i < at:
        ch = text[i]
        if in_string:
            i += ch == "\\"
            in_string = ch != '"'
        elif ch == '"':
            in_string = True
        elif ch in "[{":
            open_.append(ch)
        elif ch in "]}":
            open_.pop()  # the decoder accepted everything before `at`: every bracket there has its partner
        i += 1
    if in_string or not open_ or open_[-1] == {"]": "[", "}": "{"}[text[at]]:
        return None
    return {"position": at, "line": text.count("\n", 0, at) + 1, "column": at - text.rfind("\n", 0, at), "from": text[at], "to": " "}


def _escaped(text: str, index: int) -> bool:
    backslashes = 0
    while index - backslashes - 1 >= 0 and text[index - backslashes - 1] == "\\":
        backslashes += 1
    return backslashes % 2 == 1


_RULES_KEY = re.compile(r'"rules"\s*:\s*\[')
# words with which a reply announces, after its JSON, that the answer is still to be changed (German and English)
_REVISION = re.compile(r"(?i)\b(?:wait|actually|hold on|let me (?:fix|correct|redo|revise|reconsider|re-?check|rewrite|update)|"
                       r"i (?:need|have|must) to (?:fix|correct|reconsider|revise|redo|rewrite|update)|i made (?:a|an) (?:mistake|error)|"
                       r"that (?:was|is) (?:wrong|malformed|incorrect|incomplete)|correction:|corrected version|"
                       r"moment|ich muss (?:\w+ ){0,3}(?:korrigieren|überarbeiten|ändern|neu schreiben)|korrektur:|"
                       r"das (?:war|ist) (?:falsch|fehlerhaft|unvollständig))\b")


def _line_start(text: str, index: int) -> bool:
    return index == 0 or text[index - 1] == "\n"


def _block_end(text: str, index: int) -> int:
    """Where the block that contains `index` ends: the next code fence, else the end of the text."""
    end = text.find("```", index)
    return len(text) if end < 0 else end


def json_objects(text: str) -> list[tuple[int, int, Any]]:
    """Every JSON object of `text` that decodes, outermost first and in order: (start, end, value). Objects inside a
    decoded object are not listed; text that does not decode is skipped. Nothing is repaired."""
    decoder, found, position = json.JSONDecoder(), [], 0
    while (start := text.find("{", position)) >= 0:
        try:
            value, end = decoder.raw_decode(text, start)
        except json.JSONDecodeError:
            position = start + 1
            continue
        found.append((start, end, value))
        position = end
    return found


def decode_object(text: str, start: int, *, repair: bool = True):
    """The JSON value that starts at `start`: (value, end, text, repairs, None), or (None, start, text, repairs, error)
    when it does not decode. With `repair` the two repairs are applied; `text` is then the repaired text (each
    repair replaces one character by one, so positions stay)."""
    decoder, repairs = json.JSONDecoder(), []
    while True:
        try:
            value, end = decoder.raw_decode(text, start)
            return value, end, text, repairs, None
        except json.JSONDecodeError as error:
            fix = (_quote_repair(text, error) or _bracket_repair(text, start, error)) if repair and len(repairs) < MAX_QUOTE_REPAIRS else None
            if fix is None or fix["position"] < start:
                return None, start, text, repairs, error
            text = text[:fix["position"]] + fix["to"] + text[fix["position"] + 1:]
            repairs.append(fix)


def parse_model_output(text: str) -> ParsedOutput:
    """The answer object of the reply: the last JSON object with a `rules` list (see the module text). Raises
    `OutputParseError`."""
    body = text.strip()
    if m := _FENCE.match(body):
        body = m.group(1).strip()
    fenced = len(text.strip()) - len(body)
    try:
        data = json.loads(body)
    except json.JSONDecodeError:
        pass
    else:
        if not isinstance(data, dict) or not isinstance(data.get("rules"), list):
            raise OutputParseError('the answer is JSON but not an object with a "rules" list')
        return ParsedOutput(data["rules"], "exact", fenced, data=data)

    decoder = json.JSONDecoder()
    chosen: tuple[int, int, dict, list[dict]] | None = None  # start, end, object, quotation repairs made for it
    broken: tuple[json.JSONDecodeError, int, list[dict]] | None = None  # a broken answer after `chosen`
    first_error: json.JSONDecodeError | None = None
    count, position = 0, 0
    while (start := body.find("{", position)) >= 0:
        # an object that starts a line (or the reply) may be the answer: only there quotation marks are repaired
        outer = _line_start(body, start)
        data, end, attempt, repairs, error = decode_object(body, start, repair=outer)
        if error is not None:
            first_error = first_error or error
            block_end = _block_end(body, start)
            if outer and _RULES_KEY.search(body, start, block_end):
                body = attempt  # keep the repairs: the position of the remaining defect and the salvage refer to them
                broken, position = (error, start, repairs), block_end
            else:
                position = start + 1
            continue
        if isinstance(data, dict) and isinstance(data.get("rules"), list):
            body = attempt  # a repair replaces one character by one: positions stay
            chosen, broken, count = (start, end, data, repairs), None, count + 1
        position = end
    if chosen is None or broken is not None:
        error, start, repairs = broken if broken is not None else (first_error, 0, [])
        if error is None:
            raise OutputParseError('the answer holds no JSON object with a "rules" list')
        raise OutputParseError(error.msg, line=error.lineno, column=error.colno, salvaged=_salvage(body[start:], decoder),
                               repairs=repairs, salvaged_data=_salvage_members(body[start:], decoder))
    start, end, data, repairs = chosen
    if _REVISION.search(body[end:]):
        # the reply announces after its last answer that this answer is to be changed, but no changed answer follows: an
        # unfinished revision is no answer (the caller asks for a repair instead of using the draft)
        line = body.count("\n", 0, end) + 1
        raise OutputParseError("the reply revises its answer after the JSON but holds no complete revised answer",
                               line=line, column=end - body.rfind("\n", 0, end), salvaged=[], repairs=repairs)
    brackets = sum(r["to"] == " " for r in repairs)
    notes = [f"{n} {what}" for n, what in ((len(repairs) - brackets, "quotation mark(s) repaired"), (brackets, "unpaired bracket(s) removed")) if n]
    if count > 1:
        notes.append(f"the reply holds {count} answer objects; the last one was used")
    if start == 0 and end == len(body):
        return ParsedOutput(data["rules"], "exact", fenced, notes, repairs, data, count)
    ignored = start + len(body) - end
    return ParsedOutput(data["rules"], "embedded", ignored, [f"{ignored} characters of text around the JSON were ignored", *notes],
                        repairs, data, count)


def _salvage_members(text: str, decoder: json.JSONDecoder) -> dict:
    """The members of the object at the start of `text` that decode completely, up to the first that does not (or up to
    `rules`, which `_salvage` reads record by record)."""
    members: dict = {}
    position = text.find("{")
    if position < 0:
        return members
    position += 1
    while True:
        while position < len(text) and text[position] in " \t\r\n,":
            position += 1
        if position >= len(text) or text[position] != '"':
            return members
        try:
            key, position = decoder.raw_decode(text, position)
        except json.JSONDecodeError:
            return members
        while position < len(text) and text[position] in " \t\r\n:":
            position += 1
        if key == "rules" or not isinstance(key, str):
            return members
        try:
            value, position = decoder.raw_decode(text, position)
        except json.JSONDecodeError:
            return members
        members[key] = value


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


# ── redaction ───────────────────────────────────────────────────────────────────────────────────────────────────────


def redact(text: str, secrets: tuple[str, ...] = ()) -> str:
    for secret in secrets:
        if secret:
            text = text.replace(secret, "***")
    return _SECRETS.sub("***", text)


def default_runs_dir(environ: dict | None = None) -> Path:
    """Where the CLI keeps run reports with the raw model answers: ODOS_LLM_RUNS_DIR, else a folder in the user's cache
    (never inside the repository)."""
    env = os.environ if environ is None else environ
    configured = (env.get("ODOS_LLM_RUNS_DIR") or "").strip()
    return Path(configured) if configured else Path.home() / ".cache" / "odos" / "extraction-runs"
