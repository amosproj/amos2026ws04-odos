"""Rule JSON 3.0 extraction, the only extraction ODOS runs.

It builds on what is not specific to the rule format: the document's parts and their context (`plan_chunks`, `prepare_chunk`: cross-references, incoming exceptions, scope and
definition context, the LLM Input Builder), Bedrock, quotation-mark repair, raw-answer reports and the per-part status.

Per part, with a budget of one, two or three model requests (`extract_part`):

1. **Extraction** (always): the 3.0 system prompt and the shared vocabulary. The answer quotes, per rule, the words it
   read (`reading`) before the logic; its two write forms (`forbid`, `exists`) are turned into plain 3.0 here.
2. **Deterministic checks** (always, no request): schema, logic, source values and source fidelity
   (`odos.rule_json.validate`, with the Legal JSON, restricted to the part).
3. **Source check** (budget three): an independent request that reads the part's source against its rules and returns
   defects with quotes (`odos.llm.extraction.verification`). Only grounded findings count, and only as claims.
4. **Correction** (budget two or three, only if a check found something): one request that returns a patch for the named
   rules and scopes; a corrected record replaces the original only if it passes the guards
   (`odos.llm.extraction.correction`). Every other rule stays exactly as extracted. With a budget of two it names only
   what shows an error in the logic itself (`correction.DECISIVE`) and passages no rule states.

An unreadable first answer costs one request of the budget (a repair request); the source check is then skipped in
favour of the correction when deterministic problems exist. Every raw answer is kept in the part's report
(`rounds[].rawResponse`), so the run can be reprocessed offline (`odos.llm.extraction.replay`).

The parts are planned by `odos.llm.chunking.chunk_planner` within an answer budget derived from the output limit. A part whose answer
was cut off at a token limit, or whose request did not fit the context window, is extracted again once, divided along
its structure (`split_target`; at most `MAX_RECOVERY_TARGETS` replacement targets per run): its own answer is never used
(it stays in the report, `superseded`), and a replacement that is cut off again, or a part that cannot be divided (one
element without children), stays `truncated` and makes the extraction `incomplete`. The plan the run executed is stored
in its report (`plan`, each part's `plan` entry), so a reprocessing assigns the stored answers to the same targets.

The parts are merged by `odos.llm.extraction.vocabulary.merge` into one self-contained rule set; the result does not depend
on the order in which the parts finished. A part that failed, was stopped or kept only part of its answer makes the
extraction `incomplete`, never `complete`. No finding means internally consistent and not contradicted by these
checks, never correct: every rule stays a draft for a person."""

from __future__ import annotations

import copy
import json
import logging
import os
import time
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from dataclasses import replace
from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4

from odos.llm.bedrock import API_KEY_ENV, BedrockClient, BedrockContextLimitError, BedrockError
from odos.llm.extraction.request_context import (
    RESPONSE_ACTIONS, ExtractionStopped, _chunk_status, document_terms, extraction_status, prepare_chunk,
)
from odos.llm.chunking.chunk_planner import Budget, Index, describe, plan_units, planned_input, split_target, units
from odos.llm.chunking.chunk_planner import source_coverage as planned_coverage_of
from odos.llm.model_output import OutputParseError, parse_model_output, redact
from odos.rule_json.document_profiles import profile_for
from odos.llm.errors import DocumentTooLargeError, InvalidScopeError, NotApplicableError
from odos.llm.extraction.results import ExtractionResult, write_report
from odos.llm.inputs.common import walk
from odos.llm.chunking.scope import estimate_tokens
from odos.rule_json import classification
from odos.llm.extraction import correction, answer_names, prompt, recovery, verification
from odos.rule_json import fidelity, model, schemas
from odos.rule_json.completeness import exclusive_class_as_condition, not_selected
from odos.rule_json.validate import coverage, validate
from odos.llm.extraction.vocabulary import Merged, Part, Vocabulary, consolidate, merge

log = logging.getLogger("odos.llm.extraction.runner")

# 4: one planner within an answer budget, bounded recovery, the executed plan stored (2026-12-09)
# 5: safe repairs of the answer (`recovery`), a budget of two requests, a cached system prompt (2026-12-23)
# 6: a modal verb that binds in the document type ("soll" in a statute), more findings of undecided logic worth a request (2026-12-30)
WORKFLOW_VERSION = 6
CALL_BUDGETS = (1, 2, 3)  # model requests per part, see the module docstring
MAX_PARALLEL_PARTS = 4
# bounded recovery: at most this many replacement targets per run, one level (a replacement is never divided again);
# each costs up to `max_model_calls` requests
MAX_RECOVERY_TARGETS = 8
# what a part may be divided for: its answer reached a token limit, or its request did not fit the context window
RECOVERABLE_ERRORS = ("DocumentTooLargeError", BedrockContextLimitError.__name__)


def document_header(legal: dict) -> dict:
    out = {"id": legal.get("id") or "document"}
    version = legal.get("version")
    if isinstance(version, dict):  # Legal JSON: {"statement": "Ausgabe 2091-01", "date": "2091-01"}
        version = version.get("statement") or version.get("date")
    for key, value in (("title", legal.get("title")), ("version", version),
                       ("language", legal.get("language")), ("type", legal.get("documentType"))):
        if isinstance(value, str) and value:
            out[key] = value
    return out


# ── one part ──────────────────────────────────────────────────────────────────────────────────────────────────────────
def _definition_validator(name: str):
    from jsonschema import Draft202012Validator
    schema = schemas.rule_schema()
    return Draft202012Validator({"$defs": schema["$defs"], "$ref": f"#/$defs/{name}"})


EXPRESSION_KEYS = ("when", "require", "forbid", "exceptions", "means", "unless")


def write_forms(record: dict) -> list[str]:
    """The write forms of the model's answer, turned into plain Rule JSON 3.0 in place (prompt version 13):

    * `forbid` of a prohibition becomes `require` (which, for `must_not` / `should_not`, is the forbidden state); a
      `must` / `should` written with `forbid` becomes the prohibition it states;
    * {"op": "exists", "over": relation} (or `args`: [{"fact": relation}]) becomes a `count` over it `>= 1`; written with
      `as` and one condition ("there is a left handrail that is continuous"), the condition is kept: the count is over
      the items it holds for;
    * {"op": "count", "over": collection} without a condition, written by analogy with `exists`, counts every item: it
      becomes the count over it of `true`, under the item name it has or `$item` (the schema of the answer shows `as`,
      so the model writes it, but not `args`; a rule or a correction must not be lost for it);
    * a number written as a quantity without a unit, {"value": 0.15}, becomes the plain number 0.15 (a factor such as
      the 0,15 of "max(360 mm; 0,15 × H_P)": the schema's Quantity requires a unit, and a rule must not be lost for it).

    Returns what was rewritten. Nothing else of the answer is changed."""
    changed = []
    if "forbid" in record and "require" not in record:
        record["require"] = record.pop("forbid")
        changed.append("forbid")
        if record.get("modality") in ("must", "should"):
            record["modality"] += "_not"
            changed.append("modality")

    def visit(node):
        if isinstance(node, list):
            return [visit(x) for x in node]
        if not isinstance(node, dict):
            return node
        node = {k: (visit(v) if k not in ("src", "table") else v) for k, v in node.items()}
        if set(node) == {"value"} and isinstance(node["value"], (int, float)) and not isinstance(node["value"], bool):
            changed.append("unitless_value")
            return node["value"]
        if node.get("op") == "count" and isinstance(node.get("over"), str) and "args" not in node:
            changed.append("count_all")
            return {**node, "as": node.get("as", "$item"), "args": [True]}
        if node.get("op") == "exists":
            over = node.get("over")
            if not isinstance(over, str) and isinstance(node.get("args"), list) and len(node["args"]) == 1 \
                    and isinstance(node["args"][0], dict) and isinstance(node["args"][0].get("fact"), str):
                over = node["args"][0]["fact"]
            if isinstance(over, str):
                changed.append("exists")
                args = node.get("args")
                # one condition on the items stays (with its item name); the relation written as `args` (above) or `true` is none
                kept = isinstance(node.get("over"), str) and isinstance(args, list) and len(args) == 1 and args[0] is not True
                item, condition = (node.get("as", "$item"), args[0]) if kept else ("$item", True)
                return {"op": ">=", "args": [{"op": "count", "over": over, "as": item, "args": [condition]}, 1],
                        **{k: node[k] for k in ("id", "src") if k in node}}
        return node

    for key in EXPRESSION_KEYS:
        if key in record:
            record[key] = visit(record[key])
    return changed


def _reading(record: dict) -> None:
    """`reading` in the form of the schema: quotes as strings, lists as lists; anything else of it is dropped (a
    malformed reading must not cost the rule)."""
    reading = record.get("reading")
    if "reading" not in record:
        return
    if not isinstance(reading, dict):
        record.pop("reading")
        return
    out = {}
    if isinstance(reading.get("modal"), str) and reading["modal"].strip():
        out["modal"] = reading["modal"].strip()
    for kind in ("conditions", "exceptions", "exclusions"):
        value = reading.get(kind)
        quotes = [q.strip() for q in ([value] if isinstance(value, str) else value if isinstance(value, list) else [])
                  if isinstance(q, str) and q.strip()]
        if quotes:
            out[kind] = quotes
    if out:
        record["reading"] = out
    else:
        record.pop("reading")


def finalize(data: dict | None, rules: list, key: str, order: int, target_ids: set[str],
             known: Vocabulary | None = None, elsewhere: set[str] | frozenset = frozenset(),
             binding_modal: str | None = None) -> tuple[Part, list[dict], dict]:
    """The model's answer for one part as a `Part`: each rule schema-checked on its own (a rule that is not valid 3.0
    is kept out of the rule set, with its reasons, for the reviewer), declarations checked likewise, `review.status`
    and `review.origin` set by the system. What is written in a wrong form and leaves no doubt about what it says is
    repaired (`odos.llm.extraction.recovery`; `known`: the names declared elsewhere), and `notes.repairs` lists it.
    `elsewhere`: the elements of the document outside the part. What is given as context is no text to extract from: a
    rule whose wording stands only there is set aside with its reason (`kind` "context"), and so is such a scope.
    `binding_modal`: the modal verbs that bind in this type of document, whatever they mean elsewhere."""
    data = data if isinstance(data, dict) else {}
    originals = list(rules)
    data, rules, renaming = answer_names.normalise(data, list(rules))
    data, rules, qualified = recovery.qualify_facts(data, rules)
    renaming["renamed"] += [*qualified, *recovery.unique_ids(rules)]
    rejected, notes = [], {"declarationsRejected": [], "contextOnlyRules": [], "contextOnlyScopes": [],
                           "identifiersNormalised": renaming["renamed"], "identifierCollisions": renaming["collisions"],
                           "singleOperandGroups": [], "writeForms": {}, "repairs": []}

    def prepared(record: dict) -> dict:
        """A copy of a rule or scope with its form repaired and its write forms in plain 3.0. A value of a wrong type
        (a list where a name must stand) can stop that: the record then stays as written, for the schema check to name it."""
        out = copy.deepcopy(record)
        try:
            repairs, forms = recovery.repair_form(out), write_forms(out)
            _reading(out)
        except (TypeError, AttributeError, KeyError, ValueError):
            return copy.deepcopy(record)
        notes["repairs"] += [{"kind": kind, "records": [out.get("id")]} for kind in dict.fromkeys(repairs)]
        for form in forms:
            notes["writeForms"][form] = notes["writeForms"].get(form, 0) + 1
        return out

    kept = []
    validator = schemas.rule_validator()
    for index, (raw, rule) in enumerate(zip(originals, rules)):
        if not isinstance(raw, dict):
            rejected.append({"index": index, "id": None, "reasons": ["not a JSON object"], "candidate": raw})
            continue
        rule = prepared(rule)
        if recovery.binding_modal(rule, binding_modal):
            notes["repairs"].append({"kind": "binding_modal", "records": [rule.get("id")]})
        rule["review"] = {**{k: v for k, v in model.as_dict(rule.get("review")).items() if k not in ("status", "origin")}, "status": "draft", "origin": "llm"}
        if _single_operand_groups(rule):
            notes["singleOperandGroups"].append(rule.get("id"))
        errors = sorted(validator.iter_errors(rule), key=lambda e: [str(p) for p in e.absolute_path])
        if errors:
            reasons = list(dict.fromkeys(schemas.describe_schema_error(e) for e in errors))
            rejected.append({"index": index, "id": rule.get("id") if isinstance(rule.get("id"), str) else None,
                             "reasons": reasons[:6], "candidate": raw, "part": key})
            continue
        wording = {s.element for s, _ in model.all_sources(rule) if primary_like(rule, s)}
        if not wording & target_ids:
            notes["contextOnlyRules"].append(rule["id"])
            if background := sorted(wording & elsewhere):
                rejected.append({"index": index, "id": rule["id"], "kind": "context", "candidate": raw, "part": key, "reasons": [
                    f"it states {', '.join(background[:3])}, which this part was only given as background: the part that holds this text extracts it"]})
                continue
        kept.append(rule)
    declarations = {}
    # a declaration and its name, as the rule set's schema has them (a fact is entity.property: "abschrift_verlangt"
    # alone would make the saved rule set invalid)
    for kind, schema_name, name_schema in (("entities", "Entity", "Name"), ("facts", "Fact", "FactName")):
        validator_of, name_validator = _definition_validator(schema_name), _definition_validator(name_schema)
        declarations[kind] = {}
        for name, decl in (data.get(kind) or {}).items() if isinstance(data.get(kind), dict) else []:
            if isinstance(decl, dict) and "concept" in decl:  # only a reviewed ontology mapping sets it, never the model
                decl = {k: v for k, v in decl.items() if k != "concept"}
                notes.setdefault("conceptsRemoved", []).append({"kind": kind, "name": name})
            if isinstance(decl, dict) and name_validator.is_valid(name) and not list(validator_of.iter_errors(decl)):
                declarations[kind][name] = decl
            else:
                notes["declarationsRejected"].append({"kind": kind, "name": name})
    scope_validator = _definition_validator("Scope")
    scopes = []
    for scope in data.get("scopes") or [] if isinstance(data.get("scopes"), list) else []:
        if isinstance(scope, dict):
            scope = prepared(scope)
        errors = list(scope_validator.iter_errors(scope)) if isinstance(scope, dict) else []
        if not isinstance(scope, dict) or errors:
            name = scope.get("id") if isinstance(scope, dict) else None
            notes["declarationsRejected"].append({"kind": "scopes", "name": name if isinstance(name, str) else None,
                                                  "reasons": list(dict.fromkeys(schemas.describe_schema_error(e) for e in errors))[:4]
                                                  if errors else ["not a JSON object"], "candidate": scope})
        elif not any(s.role == "primary" and s.element in target_ids for s in model.sources(scope.get("src"))):
            # where another part's text says the document applies (given as context): that part states the scope
            notes["contextOnlyScopes"].append(scope)
        else:
            scopes.append(scope)
    known = known or Vocabulary()
    uses = recovery.repair_uses(kept, scopes, declarations["entities"], declarations["facts"], (known.entities, known.facts))
    notes["repairs"] += [*uses, *recovery.about_the_object_read(kept, {**known.entities, **declarations["entities"]},
                                                                {**known.facts, **declarations["facts"]})]
    return Part(key, order, declarations["entities"], declarations["facts"], scopes, kept,
                {u["fact"] for u in uses if u["kind"] == "condition_declared"}), rejected, notes


def primary_like(rule: dict, source) -> bool:
    """Whether `source` is the rule's own wording: role `primary`, or role `definition` in a definition (its own text)."""
    return source.role == "primary" or (rule.get("type") == "definition" and source.role == "definition")


# what of a group its only operand takes over, and the expression forms the schema lets carry it
_CARRIED = {"src": {"op", "lookup", "cases", "evidence", "action"}, "id": {"op", "evidence", "action", "judgement", "unresolved"}}


def _single_operand_groups(rule: dict) -> int:
    """An `and` / `or` with one operand means that operand; it is read so (the schema requires two) and the rule gets a
    review ambiguity, because the text may name a further alternative or condition the model left out. A group that
    only adds a citation (`src`) is read the same way: rejecting the rule for it would lose a whole provision (a list
    of twenty alternatives with one such group) over a form that changes nothing of what the rule states."""
    found = 0

    def visit(node):
        nonlocal found
        if isinstance(node, list):
            return [visit(x) for x in node]
        if not isinstance(node, dict):
            return node
        if node.get("op") in ("and", "or") and isinstance(node.get("args"), list) and len(node["args"]) == 1 \
                and set(node) <= {"op", "args", "src", "id"}:
            found += 1
            only = visit(node["args"][0])
            # the group's citation and ID stay on what it is read as, where that form may carry them (a bare fact may
            # not: the rule's own `src` still cites the element)
            for key, forms in _CARRIED.items():
                if key in node and isinstance(only, dict) and key not in only and forms & set(only):
                    only = {**only, key: node[key]}
            return only
        return {k: visit(v) if k not in ("src", "text", "review") else v for k, v in node.items()}

    for key in ("when", "require", "means", "exceptions"):
        if key in rule:
            rule[key] = visit(rule[key])
    if found:
        recovery.open_point(rule, f"The model wrote {found} AND/OR group(s) with a single operand; each is read as that operand. "
                                  "Check whether the text names a further alternative or condition.", "condition")
    return found


def _part_ruleset(part: Part, vocabulary: Vocabulary, header: dict) -> tuple[dict, Merged]:
    merged = merge([part], vocabulary)
    return {"schemaVersion": "3.0", "document": header, "entities": merged.entities, "facts": merged.facts,
            **({"scopes": merged.scopes} if merged.scopes else {}), "rules": merged.rules}, merged


def _part_scope(chunk) -> list[str]:
    """The roots of the subtrees a part owns (a group of provisions: each of them; see `Chunk.exclude`)."""
    return list(getattr(chunk, "selected_ids", None) or [chunk.id])


def _owns(chunk, element: str) -> bool:
    owns = getattr(chunk, "owns", None)
    if owns is not None:
        return owns(element)
    return any(element == root or element.startswith(root + "/") for root in _part_scope(chunk))


def _usable(parsed_rules: list, data) -> bool:
    return bool(parsed_rules) or (isinstance(data, dict) and bool(data.get("scopes")))


def extract_part(legal: dict, chunk, *, client, vocabulary: Vocabulary, order: int = 0, max_model_calls: int = 1,
                 accept_partial: bool = False, should_stop=None, on_stage=None, on_request=None,
                 ontology=None, terms=None) -> tuple[Part, list, dict]:
    """Extract one part. Returns the part, its rejected candidates and its report (with every raw answer).

    `max_model_calls` 1: the extraction and the deterministic checks. 2: also one correction where a check found an
    error in the logic. 3: also the source check, and a correction of what either found (see the module docstring);
    fewer requests are sent when there is nothing to check or to correct."""
    if max_model_calls not in CALL_BUDGETS:
        raise ValueError("max_model_calls must be 1, 2 or 3")
    request, findings = prepare_chunk(legal, chunk, client.config, ontology=ontology, terms=terms)  # target and context; size check below
    request = replace(request, user=prompt.user_message(request.user))  # the 3.0 header line: the answer format
    vocabulary_text = vocabulary.prompt_text()
    system = prompt.system_prompt(legal, vocabulary_text, ontology_note=bool(ontology))
    estimated = estimate_tokens(system) + estimate_tokens(request.user)
    if estimated + request.max_output_tokens > request.context_tokens:
        raise DocumentTooLargeError(f"Target {chunk.id} plus its context exceeds the configured context window.")
    target_structure = request.target_document["structure"]
    target_ids = {n["id"] for n in walk(target_structure)}
    elsewhere = {n["id"] for n in walk(legal["structure"])} - target_ids
    header = document_header(legal)
    binding = dict(profile_for(legal).binding_modals).get(str(legal.get("language") or "").split("-")[0].lower())
    scope = _part_scope(chunk)
    exclude = list(getattr(chunk, "exclude", None) or [])
    report = {"targetId": chunk.id, "ruleJsonVersion": "3.0", "promptVersion": prompt.PROMPT_VERSION,
              "modelId": client.config.model_id, "region": client.config.region,
              "inputDocument": copy.deepcopy(request.document), "contextFindings": findings,
              "estimatedInputTokens": estimated, "vocabulary": {"entities": len(vocabulary.entities), "facts": len(vocabulary.facts),
                                                                "estimatedTokens": estimate_tokens(vocabulary_text)},
              "maxModelCalls": max_model_calls, "rounds": []}
    responses: list = []
    part, rejected, notes, state, incomplete = Part(chunk.id, order, {}, {}, [], []), [], {}, None, False

    def check(candidate: Part) -> tuple[list[dict], dict]:
        """The deterministic findings of a part (with the Legal JSON, restricted to this part) and its rule set."""
        ruleset, _ = _part_ruleset(candidate, vocabulary, header)
        return validate(ruleset, legal, scope=scope, exclude=exclude).findings, ruleset

    def ask(mode: str, user: str, history=None, system_text: str = system):
        """One request of the budget; None when it was not sent or failed after the first answer."""
        if len(responses) >= max_model_calls:
            return None, None
        if should_stop and should_stop():
            if not responses:
                raise ExtractionStopped("Stopped before a model request")
            report.setdefault("stoppedBecause", f"Stopped by user before the {mode.replace('_', ' ')} request")
            return None, None
        if on_stage:
            on_stage("finding" if mode in ("initial", "json_repair") else "checking")
        if on_request:
            on_request()
        entry = {"round": len(report["rounds"]) + 1, "mode": mode}
        try:
            response = client.converse(system_text, user, history=history or None, cache_until=prompt.shared_length(system_text))
        except BedrockError as error:
            if not responses:
                raise
            report["rounds"].append({**entry, "requestFailed": type(error).__name__})
            report.setdefault("stoppedBecause", f"The {mode.replace('_', ' ')} request failed: {type(error).__name__}")
            return None, None
        responses.append(response)
        entry.update({"rawResponse": response.text, "inputTokens": response.input_tokens,
                      "outputTokens": response.output_tokens, "stopReason": response.stop_reason})
        if response.cache_read_tokens or response.cache_write_tokens:  # parts of the input tokens, at other prices
            entry.update({"cacheReadTokens": response.cache_read_tokens, "cacheWriteTokens": response.cache_write_tokens})
        report["rounds"].append(entry)
        return response, entry

    def read(response, entry) -> str | None:
        """The answer of an extraction (or repair) request as this part; returns the parse error, if any."""
        nonlocal part, rejected, notes, state, incomplete
        repairs, parse_error = [], None
        try:
            if response.stop_reason == "malformed_model_output":
                raise OutputParseError("Bedrock reported malformed model output")
            parsed = parse_model_output(response.text)
            repairs = parsed.repairs
            if parsed.answer_objects > 1:
                entry["answerObjects"] = parsed.answer_objects  # a draft and a revised answer: the last one was read
            part, rejected, notes = finalize(parsed.data, parsed.rules, chunk.id, order, target_ids, vocabulary, elsewhere, binding)
            if response.truncated:
                raise ValueError("Model response reached its output token limit")
            state, incomplete = ("repaired" if repairs else "complete" if _usable(parsed.rules, parsed.data) else "empty"), False
        except (OutputParseError, ValueError) as error:
            parse_error = str(error)
            entry["parseError"] = parse_error
            if isinstance(error, OutputParseError):
                repairs = error.repairs
                if error.salvaged and accept_partial and not part.rules:
                    # the declarations and scopes complete before the defect stay with the records that use them
                    part, rejected, notes = finalize(error.salvaged_data, error.salvaged, chunk.id, order, target_ids, vocabulary, elsewhere,
                                                     binding)
                    entry["recoveredRecords"] = len(error.salvaged)
                    entry["recoveredDeclarations"] = sorted(k for k in error.salvaged_data if k in ("entities", "facts", "scopes"))
            incomplete = True
            state = "truncated" if response.truncated else "partially_recovered" if part.rules else "unreadable"
            log.warning("3.0 answer for %s is not usable (%s); %d rules kept", chunk.id, parse_error, len(part.rules))
        if repairs:
            entry["quoteRepairs"] = repairs
        return parse_error

    # 1. extraction (and, for an unreadable answer, one repair request)
    response, entry = ask("initial", request.user)
    parse_error = read(response, entry)
    first_answer = response
    if parse_error and not part.rules and not response.truncated:
        feedback = prompt.JSON_REPAIR.format(error=parse_error)
        repaired, repair_entry = ask("json_repair", feedback, [("user", request.user), ("assistant", response.text)])
        if repaired is not None:
            entry["feedback"] = feedback
            read(repaired, repair_entry)
            first_answer = repaired

    # 2. deterministic checks
    if on_stage:
        on_stage("checking")
    part_findings, ruleset = check(part)
    outside = {r.get("id") for r in ruleset["rules"] if any(not _owns(chunk, s.element) for s, _ in model.all_sources(r))}
    requested = correction.problems(part_findings, rejected, ruleset, cites_other_parts=outside)
    report["rounds"][-1]["problems"] = [f"{p['kind']} {p['target']} {p['path']}: [{p['code']}] {p['message']}" for p in requested]
    requested = correction.to_send(requested, max_model_calls)

    # 3. source check: only with a request left for the correction it may ask for, or when nothing else needs one
    checks = []
    remaining = max_model_calls - len(responses)
    usable = bool(part.rules or part.scopes) and not incomplete
    # what became of the source check, always stated: performed, unreadable (asked, answer not usable), not_sent
    # (asked for, but stopped or failed), skipped (no request left, or nothing usable to check), not_planned (budget below three)
    planned = max_model_calls == 3
    verification_report = {"performed": False, "status": "skipped" if planned else "not_planned",
                           "reason": f"at most {max_model_calls} call(s) per part: no source check" if not planned else
                           "no usable rules to check" if not usable else "the repair of an unreadable answer used the request"}
    if planned and usable and (remaining >= 2 or (remaining == 1 and not requested)):
        user = verification.request(target_structure, ruleset)
        response, entry = ask("verify", user, system_text=verification.SYSTEM)
        if response is None:
            verification_report = {"performed": False, "status": "not_sent", "reason": "the request was stopped or failed"}
        else:
            found = verification.parse(response.text)
            source_text = fidelity.norm(" ¶ ".join(json.dumps(line, ensure_ascii=False) for line in verification.source_lines(target_structure)))
            if found is None:
                entry["parseError"] = "the answer is not an object with a `findings` list"
                verification_report = {"performed": False, "status": "unreadable",
                                       "reason": "the answer of the source check could not be read; its rules were checked "
                                                 "only deterministically"}
            else:
                checks, dropped = verification.ground(found, ruleset, source_text)
                entry.update({"findings": checks, "dropped": dropped})
                verification_report = {"performed": True, "status": "performed", "reported": len(found), "grounded": len(checks), "dropped": len(dropped),
                                       "meaning": "Claims of a model about rules it read against the source. A grounded finding "
                                                  "quotes the source; it is checked by the correction or by the reviewer. No "
                                                  "finding does not confirm a rule."}
            requested = correction.to_send(correction.problems(part_findings, rejected, ruleset, checks, outside), max_model_calls)

    # 4. correction: a patch for the named records, taken only where it passes the guards
    outcomes: list[dict] = []
    # a missing scope or statement is asked for also when the part has nothing else (its provision was read as no rule)
    if requested and (part.rules or part.scopes or rejected or any(p["kind"] in ("scope_missing", "statement_missing") for p in requested)) \
            and len(responses) < max_model_calls and not incomplete:
        user = prompt.CORRECTION.format(problems=correction.problem_lines(requested))
        response, entry = ask("correction", user, [("user", request.user), ("assistant", first_answer.text)])
        if response is not None:
            entry["feedback"] = user
            try:
                parsed = parse_model_output(response.text)
                if response.truncated:
                    raise ValueError("Model response reached its output token limit")
                declared = Vocabulary({**vocabulary.entities, **part.entities}, {**vocabulary.facts, **part.facts})
                patch, patch_rejected, patch_notes = finalize(parsed.data, parsed.rules, chunk.id, order, target_ids, declared, elsewhere, binding)
                declined = parsed.data.get("unchanged") if isinstance(parsed.data, dict) and isinstance(parsed.data.get("unchanged"), list) else []
                if parsed.repairs:
                    entry["quoteRepairs"] = parsed.repairs
                before_rejected = {r.get("id") for r in rejected}
                # a scope of the reply the schema rejected is a rejected correction, not a missing one
                not_valid = [*patch_rejected, *({"id": d["name"], "kind": "scope", "reasons": d.get("reasons", [])}
                                               for d in patch_notes.get("declarationsRejected", [])
                                               if d.get("kind") == "scopes" and isinstance(d.get("name"), str))]
                part, outcomes = correction.apply(part, patch, not_valid, declined, requested, check,
                                                  correction.provision_text(legal), candidates=rejected,
                                                  headings=correction.heading_text(legal))
                applied = {o["target"] for o in outcomes if o["outcome"] == "applied" and o["kind"] == "rule"}
                rejected = [r for r in rejected if not (r.get("id") in applied and r.get("id") in before_rejected)]
                for form, count in patch_notes.get("writeForms", {}).items():
                    notes.setdefault("writeForms", {})[form] = notes.get("writeForms", {}).get(form, 0) + count
            except (OutputParseError, ValueError) as error:
                entry["parseError"] = str(error)
                outcomes = [{"target": None, "kind": "reply", "outcome": "rejected", "reason": f"the correction could not be read: {error}"}]
            except Exception as error:  # the first answer is valid and paid for: an error in weighing its correction never costs it
                log.exception("the correction of %s could not be applied", chunk.id)
                outcomes = [{"target": None, "kind": "reply", "outcome": "rejected",
                             "reason": f"the correction could not be applied ({type(error).__name__}); the first answer is kept"}]
            entry["outcomes"] = outcomes
            part_findings, ruleset = check(part)

    # a source-check finding that no accepted correction answered stays on its rule as a question for the reviewer
    # (a technical repair leaves what the rule states as it was, so the claim still stands; a rule written anew answers)
    answered = {(o["kind"], o["target"]) for o in outcomes if o["outcome"] == "applied" and o.get("changes")}
    open_checks = [c for c in checks if (c["kind"], c["rule"]) not in answered]
    by_id = {r.get("id"): r for r in part.rules}
    for finding in open_checks:
        rule = by_id.get(finding["rule"])
        if rule is not None:
            rule.setdefault("review", {}).setdefault("ambiguities", []).append(verification.question(finding))
    verification_report["open"] = len(open_checks)
    # a scope declaration the schema rejected and no valid scope of the part replaced: shown to the reviewer with its
    # reasons like a rejected rule (`kind` "scope"), so the text it cites is "cited only by a rejected candidate"
    kept_scopes = {s.get("id") for s in part.scopes if isinstance(s, dict)}
    rejected = [r for r in rejected if r.get("kind") != "scope"]
    rejected += [{"index": None, "id": d.get("name"), "kind": "scope", "reasons": d.get("reasons", []),
                  "candidate": d.get("candidate"), "part": chunk.id}
                 for d in notes.get("declarationsRejected", []) if d.get("kind") == "scopes" and d.get("name") not in kept_scopes]
    asked = [r for r in report["rounds"] if r["mode"] == "correction"]
    taken = [o for o in outcomes if o["outcome"] == "applied"]
    correction_report = {"requested": len({(p["kind"], p["target"]) for p in requested}) if asked else 0,
                         # the request failed, or its answer could not be used: the first answer stands as it is
                         "failed": int(any("requestFailed" in r for r in asked) or any(o["kind"] == "reply" for o in outcomes)),
                         "applied": len(taken), "suggested": sum(o["outcome"] == "suggested" for o in outcomes),
                         # of the applied ones: records whose form was repaired, records that now state something else,
                         # and records written beside them (one may state several passages)
                         "technical": sum(bool(o.get("technical")) for o in taken),
                         "changed": sum(bool(o.get("changes")) for o in taken),
                         "added": len({r for o in taken for r in o.get("rules") or []}) + len({o["scope"] for o in taken if o.get("scope")}),
                         "rejected": sum(o["outcome"] == "rejected" and o["kind"] != "reply" for o in outcomes),
                         "declined": sum(o["outcome"] in ("declined", "not_returned") for o in outcomes),
                         "outcomes": outcomes}
    modes = [r["mode"] for r in report["rounds"] if "rawResponse" in r]
    report.update({"response": state or ("unreadable" if report["rounds"] else "not_sent"), "partial": incomplete,
                   "quoteRepairs": sum(len(r.get("quoteRepairs", [])) for r in report["rounds"]),
                   "modelCalls": len(responses), "feedbackRounds": sum(m in ("json_repair", "correction") for m in modes),
                   "verificationCalls": modes.count("verify"),
                   "inputTokens": sum(r.input_tokens for r in responses), "outputTokens": sum(r.output_tokens for r in responses),
                   "cacheReadTokens": sum(r.cache_read_tokens for r in responses),
                   "cacheWriteTokens": sum(r.cache_write_tokens for r in responses),
                   "rulesRejected": sum(r.get("kind") is None for r in rejected),
                   "scopesRejected": sum(r.get("kind") == "scope" for r in rejected), "notes": notes, "verification": verification_report,
                   "correction": correction_report,
                   "invalidLogic": sum(f["category"] == "invalid_logic" for f in part_findings)})
    report = json.loads(redact(json.dumps(report, ensure_ascii=False), secrets=(os.environ.get(API_KEY_ENV, ""),)))
    return part, rejected, report


# ── the document ──────────────────────────────────────────────────────────────────────────────────────────────────────
def defining_parts(chunks: list, terms: list) -> list[int]:
    """Positions of the parts that define terms for the whole document in a definitions provision or terminology entries
    ("Begriffe", "Begriffsbestimmungen", "Definitions", "Terms and definitions")."""
    defining = {t.anchor for t in terms if t.dedicated and t.governs is None and t.category == "definition"}
    return [i for i, chunk in enumerate(chunks)
            if defining & {n["id"] for n in walk(chunk.target.get("structure", []))}]


def _wave_vocabulary(given: Vocabulary, parts: list[Part], keys: list[str]) -> Vocabulary:
    """The vocabulary of the second wave: the given one and the names the defining parts declared (merged, so that
    their own conflicts and synonyms are resolved as in the final rule set). It costs no model request."""
    if not parts:
        return given
    merged = merge(parts, given)
    return Vocabulary({**merged.entities, **given.entities}, {**merged.facts, **given.facts},
                      [*given.sources, *(f"definitions of {k}" for k in keys)], merged.guessed - given.facts.keys())


def coverage_scope(element_ids, chunks: list) -> list[str] | None:
    """The subtrees the run's targets own (the selected elements, if any); None without targets. Text outside them
    was not planned as a target, so it is not "uncited"."""
    if element_ids:
        return list(element_ids)
    roots = list(dict.fromkeys(i for c in chunks for i in _part_scope(c)))
    return [r for r in roots if not any(r != o and r.startswith(o + "/") for o in roots)] or None


def correction_suggestions(entries: list[dict], merged: Merged, ruleset: dict) -> list[dict]:
    """The corrections each part kept as suggestions, under the IDs and names the merged rule set gives their records (a
    record the merge consolidated away has none)."""
    renamed = {(r.get("kind"), r.get("part"), r.get("from")): r.get("to") for r in merged.renamed}
    rules = {r.get("id") for r in ruleset.get("rules", []) if isinstance(r, dict)}
    scopes = {s.get("id") for s in ruleset.get("scopes", []) or [] if isinstance(s, dict)}
    out = []
    for entry in entries:
        part = entry.get("targetId")
        for o in ((entry.get("report") or {}).get("correction") or {}).get("outcomes") or []:
            if o.get("outcome") != "suggested" or not isinstance(o.get("suggestion"), dict):
                continue
            target = renamed.get((o["kind"], part, o["target"]), o["target"])
            if target not in (rules if o["kind"] == "rule" else scopes):
                continue
            out.append(merged.follow({"kind": o["kind"], "target": target, "part": part, "problems": o.get("problems", []),
                                      "resolves": o.get("resolved", []), "changes": o.get("changes", []), "reason": o.get("reason"),
                                      "record": o["suggestion"], "declarations": o.get("declarations")}, target))
    return out


def _status_of_rules(status: dict, chunks: list, origin: dict, invalid: list[str], rejected: list[dict], cov: dict,
                     missing_scopes: list[dict] = ()) -> None:
    """Per part, what became of its rules: candidates rejected by the schema, rules kept with invalid logic, and text
    that may hold a missing requirement. A part whose answer was complete is still `completed`; its notice says it."""
    def inside(unit, chunk):  # a group of provisions owns the text of each of them; a part only its own
        return _owns(chunk, unit)
    by_id = {c.id: c for c in chunks}
    for part in status["parts"]:
        chunk = by_id.get(part["targetId"])
        part["rulesRejected"] = sum(r.get("part") == part["targetId"] and r.get("kind") is None for r in rejected)
        part["scopesRejected"] = sum(r.get("part") == part["targetId"] and r.get("kind") == "scope" for r in rejected)
        part["rulesInvalid"] = sum(origin.get(r) == part["targetId"] for r in invalid)
        part["uncitedNormative"] = sum(inside(e["id"], chunk) for e in cov.get("uncitedNormative", [])) if chunk else 0
        notes = [part["notice"]] if part.get("notice") else []
        missing = [f["element"] for f in missing_scopes if chunk and (inside(f["element"], chunk)
                   or any(root.startswith(f["element"] + "/") for root in (getattr(chunk, "selected_ids", None) or [chunk.id])))]
        if missing:
            part["scopeMissing"] = missing
            notes.append(f"The text states where the document applies ({', '.join(missing[:3])}), but no scope was extracted: "
                         "the rules would apply to every object, also to objects the text excludes. They cannot be exported "
                         "until a scope cites this provision.")
        if part["rulesRejected"]:
            notes.append(f"{part['rulesRejected']} candidate rule(s) were rejected as not valid Rule JSON 3.0; their reasons "
                         "are listed with the rejected candidates.")
        if part["scopesRejected"]:
            notes.append(f"{part['scopesRejected']} scope declaration(s) were rejected as not valid Rule JSON 3.0: where the "
                         "text applies or does not apply is not in the rule set; their reasons are listed with the rejected "
                         "candidates.")
        if part["rulesInvalid"]:
            notes.append(f"{part['rulesInvalid']} rule(s) were kept with invalid logic and cannot be accepted until edited.")
        if notes:
            part["notice"] = " ".join(notes)
    status["rejected"] = sum(r.get("kind") is None for r in rejected)
    status["scopesRejected"] = sum(r.get("kind") == "scope" for r in rejected)
    status["invalid"] = len(invalid)
    status["withUncitedNormativeText"] = sum(bool(p["uncitedNormative"]) for p in status["parts"])
    status["scopeMissing"] = sorted({f["element"] for f in missing_scopes})



def _recover(scoped: dict, chunks: list, finished: dict, divided: list, budget: Budget, should_stop=None) -> list[int]:
    """Replace each part whose answer reached a token limit, or whose request did not fit, by the smaller targets of
    `split_target`, within `MAX_RECOVERY_TARGETS` for the run. The part's entry stays, `superseded`, without its rules:
    a cut-off answer is never used. Returns the positions of the new targets (appended to `chunks`). One level only:
    a replacement is not divided again, and a part that cannot be divided keeps its status and says why."""
    left, added = MAX_RECOVERY_TARGETS, list[int]()
    for position in range(len(chunks)):
        entry = finished.get(position, (None,))[0]
        if not entry or entry.get("recoveryOf"):
            continue
        cut = entry.get("response") == "truncated"
        too_large = entry.get("status") == "failed" and entry.get("errorType") in RECOVERABLE_ERRORS
        if not (cut or too_large) or (should_stop and should_stop()):
            continue
        targets = split_target(scoped, chunks[position], budget)
        if len(targets) < 2:
            entry["recovery"] = {"status": "not_possible", "reason": "one element without smaller structural parts: it is "
                                                                     "not divided, and its answer stays incomplete"}
            continue
        if len(targets) > left:
            entry["recovery"] = {"status": "not_possible",
                                 "reason": f"the run's limit of {MAX_RECOVERY_TARGETS} replacement targets is reached"}
            continue
        left -= len(targets)
        first = len(chunks)
        chunks.extend(targets)
        added += range(first, len(chunks))
        ids = [t.id for t in targets]
        why = "the answer reached a token limit" if cut else "the request did not fit the context window"
        entry.update({"status": "superseded", "partial": False, "ruleCount": 0,
                      "recovery": {"status": "superseded", "replacedBy": ids, "reason": f"{why}; its text was extracted "
                                                                                     "again in smaller targets"},
                      "notice": f"Not used: {why}. Its text was divided and extracted again in {len(ids)} smaller targets."})
        entry.pop("actionRequired", None)
        finished[position] = (entry, None, [], None)
        divided.append({"targetId": chunks[position].id, "reason": "truncated" if cut else entry.get("errorType"),
                        "replacedBy": ids})
    return added


def _processed_coverage(scoped: dict, chunks: list, entries: list[dict]) -> tuple[dict, list[str]]:
    """Which planned text elements a target with a complete answer owns (not: which of them a rule represents), and
    all others."""
    index = Index(scoped)
    texts = index.text_elements()
    planned, processed = set(), set()
    for chunk, entry in zip(chunks, entries):
        if entry["status"] == "superseded":
            continue
        owned = {e for e in texts if _owns(chunk, e)}
        planned |= owned
        if entry["status"] == "completed":
            processed |= owned
    missing = index.sorted(planned - processed)
    return {"textElements": len(processed), "of": len(planned),
            "ratio": round(len(processed) / len(planned), 4) if planned else None,
            "notProcessedCount": len(missing), "notProcessed": missing[:50]}, missing


def link_citations(rules: list, legal: dict) -> list[dict]:
    """A reference without an element (`{"citation": "Artikel 14"}`: the cited provision was not in the part's request,
    so the model could not know its ID) gets the element of the document's own provision the whole citation names
    (`request_context.own_citation`). Another act, a list or a range stays as written. Each link is reported with
    the other resolved references (`integration.ruleReferencesResolved`)."""
    from odos.llm.extraction.request_context import _citation_formats, own_citation
    formats, linked = _citation_formats(legal), []
    for rule in rules:
        for ref in (rule.get("references") or []) if isinstance(rule, dict) else []:
            if isinstance(ref, dict) and not ref.get("element") and isinstance(ref.get("citation"), str):
                if element := own_citation(formats, ref["citation"]):
                    ref["element"] = element
                    linked.append({"rule": rule.get("id"), "citation": ref["citation"], "element": element})
    return linked


def extract_document(legal_json: dict, *, client=None, element_ids=None, vocabulary: Vocabulary | None = None,
                     runs_dir: Path | None = None, accept_partial: bool = False, max_workers: int | None = None,
                     max_model_calls: int = 1, planned_chunks=None, should_stop=None, on_stage=None,
                     on_request=None, budget: Budget | None = None, recover: bool = True, ontology=None, terms=None) -> ExtractionResult:
    """Extract the document's parts concurrently and merge them into one Rule JSON 3.0 rule set. `budget`: the planning
    budget (default: from the client's answer limit); `recover`: divide and extract again a part cut off at a token limit;
    `terms`: the document's defined terms (default: `document_terms` of the Legal JSON)."""
    if type(max_model_calls) is not int or max_model_calls not in CALL_BUDGETS:
        raise ValueError("max_model_calls must be 1, 2 or 3")
    began = time.perf_counter()
    client = client or BedrockClient()
    vocabulary = vocabulary or Vocabulary()
    budget = budget or Budget.of(client.config)
    terms = document_terms(legal_json) if terms is None else terms
    scoped, selected = planned_input(legal_json, element_ids)
    if planned_chunks is not None:
        chunks = list(planned_chunks)
    else:
        index = Index(scoped)
        chunks = plan_units(index, units(index, selected), budget)
    if not chunks:
        raise InvalidScopeError("No extraction targets remain")
    planned_targets = len(chunks)
    # the subtrees the run covers: the selected elements, else those of its targets; None when that is the whole input
    covered = selected or coverage_scope(None, chunks)
    if not selected and not planned_coverage_of(scoped, chunks)["missing"]:
        covered = None
    plan = describe(scoped, chunks, budget, covered)
    workers = min(MAX_PARALLEL_PARTS if max_workers is None else max_workers, len(chunks))
    if workers < 1:
        raise ValueError("max_workers must be a positive integer")
    if isinstance(client, BedrockClient):
        _ = client.client  # initialise the lazy boto3 client before the worker threads share it
    run_id = uuid4().hex
    run_dir = runs_dir / run_id if runs_dir else None
    submitted = time.perf_counter()

    def process(position, chunk, vocabulary):
        started = time.perf_counter()
        entry = {"index": position, "targetId": chunk.id, "kind": chunk.kind, "chapterPath": chunk.path,
                 "startedAt": datetime.now(timezone.utc).isoformat(), "queueSeconds": round(started - submitted, 4)}
        if hasattr(chunk, "plan_entry"):
            entry["plan"] = chunk.plan_entry()
        part, rejected, failure = None, [], None
        try:
            if should_stop and should_stop():
                raise ExtractionStopped("Stopped before a model request")
            try:
                part, rejected, report = extract_part(legal_json, chunk, client=client, vocabulary=vocabulary, order=position,
                                                      max_model_calls=max_model_calls, accept_partial=accept_partial,
                                                      should_stop=should_stop, on_stage=on_stage, on_request=on_request,
                                                      ontology=ontology, terms=terms)
            except NotApplicableError:
                entry.update({"status": "not_applicable", "ruleCount": None,
                              "reason": "Removed by LLM input reduction and applicability filtering; nothing was sent."})
                return entry, None, [], None
            entry.update({"status": _chunk_status(report["response"], len(part.rules)), "response": report["response"],
                          "ruleCount": len(part.rules), "report": report, "partial": report["partial"],
                          "contextFindings": report["contextFindings"],
                          "rulesWithoutTargetPrimarySource": report["notes"].get("contextOnlyRules", [])})
            if report["response"] in RESPONSE_ACTIONS:
                entry["actionRequired"] = RESPONSE_ACTIONS[report["response"]]
            notices = []
            if report.get("quoteRepairs"):
                notices.append(f"{report['quoteRepairs']} quotation mark(s) or bracket(s) in the model's answer were repaired locally; "
                               "review the rules of this part.")
            check_state = (report.get("verification") or {}).get("status")
            entry["sourceCheck"] = check_state
            if max_model_calls == 3 and check_state in ("unreadable", "not_sent", "skipped"):
                notices.append({"unreadable": "The source check's answer could not be read: no second reading was used, ",
                                "not_sent": "The source check was not sent: ",
                                "skipped": "No source check was made: "}[check_state]
                               + "the rules of this part were checked only by the deterministic checks.")
            if notices:
                entry["notice"] = " ".join(notices)
            if run_dir:
                relative = Path("chunks") / f"{position + 1:04d}"
                write_report({"entities": part.entities, "facts": part.facts, "scopes": part.scopes, "rules": part.rules},
                              run_dir / relative / "rules.json")
                write_report(report, run_dir / relative / "report.json")
                entry["artifacts"] = {"rules": str(relative / "rules.json"), "report": str(relative / "report.json")}
        except ExtractionStopped:
            entry.update({"status": "stopped", "partial": True, "ruleCount": 0})
        except Exception as error:  # noqa: BLE001 - each part is isolated; the others must finish
            failure = error
            entry.update({"status": "failed", "response": "request_failed", "errorType": type(error).__name__,
                          "actionRequired": RESPONSE_ACTIONS.get(type(error).__name__, RESPONSE_ACTIONS["request_failed"])})
        entry["finishedAt"] = datetime.now(timezone.utc).isoformat()
        entry["elapsedSeconds"] = round(time.perf_counter() - started, 4)
        return entry, part, rejected, failure

    finished: dict[int, tuple] = {}
    # the parts that define the document's terms go first; the names they declare are the vocabulary of the others
    waves = defining_parts(chunks, terms)
    waves = [waves, [i for i in range(len(chunks)) if i not in waves]] if waves and len(waves) < len(chunks) else [list(range(len(chunks)))]
    given = vocabulary
    wave_report: list[dict] = []
    divided: list[dict] = []
    replacing: list[int] = []
    with ThreadPoolExecutor(max_workers=workers, thread_name_prefix="rule3-part") as pool:

        def run_parts(positions, vocabulary):
            futures, queue = {}, list(positions)

            def dispatch():
                while len(futures) < workers and queue and not (should_stop and should_stop()):
                    position = queue.pop(0)
                    futures[pool.submit(process, position, chunks[position], vocabulary)] = position
            dispatch()
            while futures:
                done, _ = wait(futures, return_when=FIRST_COMPLETED)
                for future in done:
                    finished[futures.pop(future)] = future.result()
                dispatch()
                if run_dir:
                    write_report({"runId": run_id, "status": "running", "plannedChunks": len(chunks), "completedChunks": len(finished),
                                   "chunks": [finished[i][0] for i in sorted(finished)]}, run_dir / "progress.json")

        for number, positions in enumerate(waves):
            if number:
                vocabulary = _wave_vocabulary(given, [finished[i][1] for i in waves[0] if finished.get(i) and finished[i][1]],
                                              [chunks[i].id for i in waves[0]])
            wave_report.append({"parts": [chunks[i].id for i in positions], "vocabulary": {
                "entities": len(vocabulary.entities), "facts": len(vocabulary.facts), "sources": list(vocabulary.sources)}})
            run_parts(positions, vocabulary)
        # bounded recovery: a part cut off at a token limit is divided and extracted again, once
        replacing = _recover(scoped, chunks, finished, divided, budget, should_stop) if recover else []
        if replacing:
            wave_report.append({"parts": [chunks[i].id for i in replacing], "recovery": True, "vocabulary": {
                "entities": len(vocabulary.entities), "facts": len(vocabulary.facts), "sources": list(vocabulary.sources)}})
            run_parts(replacing, vocabulary)
        for position in range(len(chunks)):
            if position not in finished:
                entry = {"index": position, "targetId": chunks[position].id, "status": "stopped", "partial": True,
                         "ruleCount": 0, "elapsedSeconds": 0}
                if hasattr(chunks[position], "plan_entry"):
                    entry["plan"] = chunks[position].plan_entry()
                finished[position] = (entry, None, [], None)
        # a replacement names the part it replaces (also when it was stopped): a reprocessing makes it again
        of = {target: item["targetId"] for item in divided for target in item["replacedBy"]}
        for position in replacing:
            finished[position][0]["recoveryOf"] = of[chunks[position].id]
            if finished[position][0].get("response") == "truncated":  # one level: a replacement is not divided again
                finished[position][0]["recovery"] = {"status": "not_possible", "reason": "a replacement target is not divided again"}

    entries = [finished[i][0] for i in range(len(chunks))]
    parts = [finished[i][1] for i in range(len(chunks)) if finished[i][1] is not None]
    rejected = [r for i in range(len(chunks)) for r in finished[i][2]]
    # counted apart: rejected scope declarations, and rules set aside because they state text of another part
    rejected_rules, set_aside = ([r for r in rejected if r.get("kind") == kind] for kind in (None, "context"))
    errors = [finished[i][3] for i in range(len(chunks)) if finished[i][3] is not None]
    if errors and len(errors) == sum(e["status"] not in ("not_applicable", "superseded") for e in entries):
        raise errors[0]

    merge_started = time.perf_counter()
    merged = merge(parts, vocabulary)  # with the definitions' names, if a first wave declared them
    merged.resolved += link_citations(merged.rules, legal_json)
    merged.rules, consolidated = consolidate(merged.rules, merged.entities, merged.facts)
    header = {"schemaVersion": "3.0", "document": document_header(legal_json), "entities": merged.entities,
              "facts": merged.facts, **({"scopes": merged.scopes} if merged.scopes else {})}
    ruleset = {**header, "rules": merged.rules}
    scopes_as_condition = exclusive_class_as_condition(ruleset, legal_json)  # "gilt nur für X" written as `for` X
    report_v = validate(ruleset, legal_json, rejected=rejected, scope=covered)
    cov = {**coverage(ruleset, legal_json, covered, rejected=rejected), "scope": covered}
    by_rule: dict[str, set[str]] = {}
    for f in report_v.findings:
        if f["rule"]:
            by_rule.setdefault(f["rule"], set()).add(f["category"])
    invalid = sorted(r for r, cats in by_rule.items() if "invalid_logic" in cats)
    # the classes the review shows: a rule whose findings all ask for a person (a judgement, wording left open, content
    # outside the selection) is not flagged as a potential issue
    classes = classification.rule_classes(ruleset, report_v.findings, legal_json, element_ids)
    flagged = sorted(r for r, c in classes.items() if c == "potential_issues")
    status = extraction_status(entries)
    check_of = {e["targetId"]: e.get("sourceCheck") for e in entries}
    for part_status in status["parts"]:
        if check_of.get(part_status["targetId"]):
            part_status["sourceCheck"] = check_of[part_status["targetId"]]
    missing_scopes = [f for f in report_v.findings if f["code"] == "scope_missing" and f.get("element")]
    set_invalid = [f for f in report_v.findings if f["category"] == "invalid_logic" and not f["rule"]]
    _status_of_rules(status, chunks, merged.origin, invalid, rejected, cov, missing_scopes)
    if unselected := not_selected(report_v.findings):
        status["applicabilityNotSelected"] = unselected
    # a superseded part's answer is not used: its text was extracted again (`recovery`)
    used = [e for e in entries if e["status"] != "superseded"]
    processed, unread = _processed_coverage(scoped, chunks, entries)
    if unread:
        cov["notRead"] = unread
    planned_coverage = plan["sourceCoverage"]
    source_coverage = {"planned": planned_coverage, "processed": processed, "semanticCompletenessVerified": False,
                       "meaning": "planned: every text element of the planned input is owned by exactly one target; "
                                  "processed: the text of targets whose answer was read completely. Neither says that a "
                                  "rule represents the text: semantic completeness is not verified."}
    partial = bool(should_stop and should_stop()) or bool(errors) or any(e.get("partial") for e in used)
    incomplete = bool(errors or not status["complete"] or any(e["status"] == "stopped" for e in entries)
                      or planned_coverage["missing"] or planned_coverage["overlapping"])
    unchecked = max_model_calls == 3 and any(not (e.get("report", {}).get("verification") or {}).get("performed")
                                             for e in used if e.get("report"))
    issues = bool(unchecked or invalid or set_invalid or flagged or merged.conflicts or merged.renamed or rejected or merged.implied
                  or cov["uncitedSentences"] or cov["uncitedElements"])
    outcome = "incomplete" if incomplete else "completed_with_issues" if issues else "completed"
    calls = sum(e.get("report", {}).get("modelCalls", 0) for e in entries)
    verified = [e.get("report", {}).get("verification") or {} for e in entries]
    corrected = [e.get("report", {}).get("correction") or {} for e in entries]
    planned = max_model_calls == 3
    source_check = {"partsChecked": sum(bool(v.get("performed")) for v in verified),
                    "failed": sum(v.get("status") in ("unreadable", "not_sent") for v in verified) if planned else 0,
                    "notPerformed": sum(not v.get("performed") for v in verified) if planned else 0,
                    "grounded": sum(v.get("grounded", 0) for v in verified), "dropped": sum(v.get("dropped", 0) for v in verified),
                    "open": sum(v.get("open", 0) for v in verified),
                    "meaning": "A second reading of the source by a model. Its grounded findings were sent to the correction or "
                               "stand on their rules as questions for the reviewer; none is a verdict, and no finding confirms a rule."}
    corrections = {k: sum(c.get(k, 0) for c in corrected)
                   for k in ("requested", "failed", "applied", "technical", "changed", "added", "suggested", "rejected", "declined")}
    suggestions = correction_suggestions(entries, merged, ruleset)
    tokens_in = sum(e.get("report", {}).get("inputTokens", 0) for e in entries)
    tokens_out = sum(e.get("report", {}).get("outputTokens", 0) for e in entries)
    # what of the input was read from and written to the prompt cache (AWS bills both at other prices than plain input)
    cache = {k: sum(e.get("report", {}).get(k, 0) for e in entries) for k in ("cacheReadTokens", "cacheWriteTokens")}
    vocabulary_tokens = estimate_tokens(vocabulary.prompt_text())
    integration = {"plannedChunks": planned_targets, "completedChunks": sum(e["status"] == "completed" for e in entries),
                   "failedChunks": [e["targetId"] for e in entries if e["status"] == "failed"],
                   "stoppedChunks": [e["targetId"] for e in entries if e["status"] == "stopped"],
                   "partialChunks": [e["targetId"] for e in used if e.get("partial")],
                   "recovery": {"limit": MAX_RECOVERY_TARGETS, "targets": len(chunks) - planned_targets, "parts": divided,
                                "notPossible": [{"targetId": e["targetId"], "reason": e["recovery"]["reason"]} for e in entries
                                                if (e.get("recovery") or {}).get("status") == "not_possible"]},
                   "sourceCoverage": source_coverage,
                   "vocabularyConflicts": merged.conflicts, "possibleSynonyms": merged.synonyms,
                   "renamedIds": merged.renamed, "possibleDuplicateGroups": merged.duplicates, "unifiedNames": merged.unified,
                   "identifiersNormalised": [{"part": e["targetId"], **n} for e in entries
                                             for n in e.get("report", {}).get("notes", {}).get("identifiersNormalised", [])],
                   "scopesOfOtherParts": [{"part": e["targetId"], "scope": s.get("id")} for e in entries
                                          for s in e.get("report", {}).get("notes", {}).get("contextOnlyScopes", [])],
                   "declarationsFromVocabulary": merged.from_vocabulary, "entitiesDeclaredBySystem": merged.implied,
                   "relationsDeclaredBySystem": merged.implied_relations, "enumValuesShared": merged.shared_values,
                   "relationsReadAsSets": merged.relations_as_sets, "scopeClassesAsConditions": scopes_as_condition,
                   "answerRepairs": [*({"part": e["targetId"], **n} for e in entries
                                       for n in e.get("report", {}).get("notes", {}).get("repairs", [])), *merged.listed_values],
                   "ruleReferencesResolved": merged.resolved,
                   "consolidatedRestatements": consolidated,
                   "contextOnlyRules": [{"chunkIndex": e["index"], "ruleIds": e["rulesWithoutTargetPrimarySource"]}
                                        for e in entries if e.get("rulesWithoutTargetPrimarySource")],
                   "semanticCompletenessVerified": False}
    timing = {"extractionSeconds": round(merge_started - submitted, 4), "mergeSeconds": round(time.perf_counter() - merge_started, 4),
              "totalSeconds": round(time.perf_counter() - began, 4)}
    workflow = {"outcome": outcome, "modelCalls": calls, "schemaValid": not any(f["code"] == "schema" for f in report_v.findings),
                "maxModelCallsPerChunk": max_model_calls, "maxFeedbackRoundsPerChunk": 1 if max_model_calls > 1 else 0,
                "sourceCheck": source_check, "corrections": corrections,
                "stopped": bool(should_stop and should_stop()), "workflowVersion": WORKFLOW_VERSION, "ruleJsonVersion": "3.0",
                "strategy": "definitions_first" if len(waves) > 1 else "parallel_provisions", "maxWorkers": workers,
                "timing": timing, "waves": wave_report,
                "feedbackRounds": sum(e.get("report", {}).get("feedbackRounds", 0) for e in entries),
                "reportFile": "rule_extraction_report.json", "plannedChunks": planned_targets,
                "failedChunks": len(integration["failedChunks"]),
                "plan": {"budget": budget.to_json(), "targets": planned_targets, "overBudget": len(plan["overBudget"]),
                         "recoveryTargets": len(chunks) - planned_targets},
                "sourceCoverage": {"plannedTextElements": planned_coverage["textElements"],
                                   "plannedMissing": len(planned_coverage["missing"]),
                                   "processedTextElements": processed["textElements"], "processedOf": processed["of"],
                                   "semanticCompletenessVerified": False}}
    report = {"runId": run_id, "documentId": legal_json.get("id"), "scope": element_ids or "document", "ruleJsonVersion": "3.0",
              "promptVersion": prompt.PROMPT_VERSION, "maxModelCallsPerChunk": max_model_calls, "workflowVersion": WORKFLOW_VERSION,
              "plan": plan, "sourceCoverage": source_coverage,
              "chunks": entries, "integration": integration, "validation": report_v.to_json(), "partial": partial,
              "outcome": outcome, "modelCalls": calls, "inputTokens": tokens_in, "outputTokens": tokens_out, **cache,
              "sourceCheck": source_check, "corrections": corrections,
              "vocabulary": {"sources": vocabulary.sources, "entities": len(vocabulary.entities), "facts": len(vocabulary.facts),
                             "estimatedTokensPerRequest": vocabulary_tokens, "waves": wave_report},
              # what the run was given (the definitions' names are derived again), so that an offline reprocessing
              # merges exactly as this run did
              "vocabularyDeclarations": {"entities": given.entities, "facts": given.facts},
              "runDirectory": str(Path("extraction-runs") / run_id) if run_dir else None, "timing": timing,
              "notVerified": "Schema, logic and source checks do not establish semantic completeness or legal correctness."}
    generation = {"ruleJsonVersion": "3.0", "origin": "llm", "inputView": "llm_applicability_input_v2.json",
                  "provider": "aws-bedrock", "modelId": client.config.model_id, "region": client.config.region,
                  "documentId": legal_json.get("id"), "scope": element_ids or "document", "runId": run_id,
                  "generatedAt": datetime.now(timezone.utc).isoformat(), "promptVersion": prompt.PROMPT_VERSION,
                  "profile": profile_for(legal_json).name, "inputTokens": tokens_in, "outputTokens": tokens_out,
                  **cache, "workflow": workflow, "coverage": cov, "rulesWithIssues": [{"id": r} for r in invalid],
                  "consolidated": [{k: c[k] for k in ("rule", "restatement", "sources")} for c in consolidated],
                  "entitiesDeclaredBySystem": merged.implied,
                  # corrections of what a rule or scope states that were not taken over: for the reviewer to decide
                  "correctionSuggestions": suggestions,
                  "counts": {"proposed": len(merged.rules) + len(rejected_rules) + len(set_aside) + len(consolidated), "consolidated": len(consolidated),
                             "accepted": len(merged.rules) - len(invalid),
                             "retained": len(merged.rules), "invalid": len(invalid), "rejected": len(rejected_rules),
                             "scopesRejected": len(rejected) - len(rejected_rules) - len(set_aside), "setAside": len(set_aside),
                             "flagged": len(flagged), "repaired": corrections["applied"],
                             "classes": classification.class_counts(classes)},
                  "modelOutput": {"requests": calls, "parse": "workflow", "partial": partial,
                                  "quoteRepairs": sum(e.get("report", {}).get("quoteRepairs", 0) for e in entries)},
                  "extractionStatus": status, "vocabulary": report["vocabulary"],
                  "review": {"status": "draft", "humanReviewRequired": True,
                             "reason": "LLM-generated drafts; no rule is a compliance decision until a person has reviewed it."}}
    report["extractionStatus"] = status
    if run_dir:
        write_report({"runId": run_id, "status": "completed", "integration": integration}, run_dir / "progress.json")
        write_report(report, run_dir / "report.json")
    return ExtractionResult(rules=merged.rules, rejected=rejected, generation=generation, report=report,
                         header={k: v for k, v in header.items()})
