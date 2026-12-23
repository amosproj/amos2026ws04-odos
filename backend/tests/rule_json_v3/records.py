"""Invented records for the tests of the 3.0 checks: a climbing hall and a tool library, the parts an expression is built
from, a document with the texts under test, and the findings on a rule."""

from __future__ import annotations

from odos.rule_json.validate import validate

ENTITIES = {"seil": {"label": "Seil"}, "halle": {"label": "Kletterhalle"}, "matte": {"label": "Matte"}, "bohrer": {"label": "Bohrer"},
            "rope": {"label": "rope"}, "hall": {"label": "climbing hall"}}


def f(name):
    return {"fact": name}


def op(name, *args):
    return {"op": name, "args": list(args)}


def q(value, unit):
    return {"value": value, "unit": unit}


def yes_no(*names_and_labels):
    return {name: {"label": label, "type": "boolean"} for name, label in names_and_labels}


def quantity(name, label, unit):
    return {name: {"label": label, "type": "quantity", "unit": unit}}


def document(*provisions, language="de"):
    """Provisions as texts, or as (introduction, [list items])."""
    structure = []
    for i, p in enumerate(provisions, 1):
        text, items = p if isinstance(p, tuple) else (p, [])
        structure.append({"id": f"doc/par-1/abs-{i}", "type": "subsection", "number": f"({i})", "pages": [1], "text": text, "children": [
            {"id": f"doc/par-1/abs-{i}/nr-{n}", "type": "number", "number": f"{n}.", "pages": [1], "text": item} for n, item in enumerate(items, 1)]})
    return {"schemaVersion": "2.0", "id": "hallenordnung", "title": "Hallenordnung (erfunden)", "documentType": "de_legislation", "language": language,
            "structure": [{"id": "doc/par-1", "type": "section", "number": "§ 1", "pages": [1], "children": structure}]}


def rule(text, facts=None, at="doc/par-1/abs-1", **parts):
    return {"id": "r-1", "type": "requirement", "modality": "must", "text": text, "src": at if isinstance(at, list) else [at],
            "review": {"status": "draft"}, **parts}


def codes(records, facts, *provisions, language="de", rule_id=None):
    records = records if isinstance(records, list) else [records]
    legal = document(*(provisions or [records[0]["text"]]), language=language)
    rs = {"schemaVersion": "3.0", "document": {"id": legal["id"], "title": legal["title"], "language": language}, "entities": ENTITIES,
          "facts": facts, "rules": records}
    report = validate(rs, legal)
    assert not [x for x in report.findings if x["code"] == "schema"], report.findings
    return {x["code"] for x in report.findings if rule_id is None or x["rule"] == rule_id}


def excepted(when, text, effect="not_applicable", **more):
    return {"when": when, "effect": effect, "text": text, "src": "doc/par-1/abs-1", **more}
