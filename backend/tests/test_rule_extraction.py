"""Shared extraction infrastructure under Rule JSON 3.0: scope, the size check before anything is sent, the atomic
rules.json and the extract-rules command.

Bedrock is always mocked here: the model's answers are canned, so the tests check what ODOS does with an answer, not what
a model would say. The 3.0 answer handling itself is tested in `rule_json_v3`."""

import copy
import json

import pytest

from odos import cli
from odos.artifact_names import RULE_JSON
from odos.llm.bedrock import BedrockConfig, BedrockResponse, BedrockThrottledError
from odos.llm.chunking.chunk_planner import plan_chunks
from odos.llm.extraction.request_context import prepare_chunk
from odos.llm.errors import DocumentTooLargeError, InvalidScopeError
from odos.llm.chunking.scope import scope_document
from odos.llm.extraction.results import write_rules_json
from odos.llm.extraction import prompt, verification
from odos.llm.extraction.runner import extract_document

MODEL = "eu.anthropic.claude-sonnet-4-6"

LEGAL = {
    "schemaVersion": "2.0", "id": "demo", "title": "Demo-Bauordnung", "documentType": "de_legislation", "legalSystem": "de",
    "language": "de", "pageCount": 4,
    "tableOfContentsEntries": [{"id": "doc/toc/entry-1", "text": "§ 1 Abstand " * 50}],
    "frontMatter": [{"id": "doc/front-1", "type": "text", "text": "Fassung 2024", "pages": [1]}],
    "structure": [
        {"id": "doc/teil-1", "type": "part", "title": "Allgemeines", "pages": [1], "children": [
            {"id": "doc/teil-1/par-1", "type": "section", "germanType": "Paragraph", "marker": "§ 1", "title": "Abstand", "pages": [2], "children": [
                {"id": "doc/teil-1/par-1/abs-1", "type": "subsection", "germanType": "Absatz", "marker": "(1)",
                 "text": "Gebäude müssen mindestens 3 m von der Grenze entfernt sein. Das gilt nicht für Garagen.", "pages": [2, 3]},
                {"id": "doc/teil-1/par-1/abs-2", "type": "subsection", "germanType": "Absatz", "marker": "(2)",
                 "text": "Die Behörde kann Ausnahmen zulassen.", "pages": [3]},
            ]},
            {"id": "doc/teil-1/par-2", "type": "section", "marker": "§ 2", "title": "Anderes", "pages": [4], "children": [
                {"id": "doc/teil-1/par-2/abs-1", "type": "subsection", "marker": "(1)", "text": "Anderer Text.", "pages": [4]}]},
        ]},
    ],
    "footnotes": [{"id": "doc/fn-1", "marker": "*", "text": "Notifiziert.", "pages": [2], "anchorElementIds": ["doc/teil-1/par-1/abs-1"]},
                  {"id": "doc/fn-2", "marker": "**", "text": "Fern.", "pages": [4], "anchorElementIds": ["doc/teil-1/par-2/abs-1"]}],
    "sentences": [
        {"id": "doc/teil-1/par-1/abs-1/satz-1", "unitId": "doc/teil-1/par-1/abs-1", "number": "1",
         "ranges": [{"elementId": "doc/teil-1/par-1/abs-1", "start": 0, "end": 56}]},
        {"id": "doc/teil-1/par-2/abs-1/satz-1", "unitId": "doc/teil-1/par-2/abs-1", "number": "1",
         "ranges": [{"elementId": "doc/teil-1/par-2/abs-1", "start": 0, "end": 13}]},
    ],
}
ABS1 = "doc/teil-1/par-1/abs-1"
ABS2 = "doc/teil-1/par-1/abs-2"
SATZ1 = "doc/teil-1/par-1/abs-1/satz-1"




def model_rule(rule_id="par-1-abs-1", element=ABS1, sentence=SATZ1) -> dict:
    src = {"element": element, "sentence": sentence} if sentence else element
    return {"id": rule_id, "type": "requirement", "modality": "must", "subject": "building", "src": [src],
            "text": "Gebäude müssen mindestens 3 m von der Grenze entfernt sein.",
            "require": {"op": ">=", "args": [{"fact": "building.distance_to_boundary"}, {"value": 3, "unit": "m"}]}}


def answer(*rules, stop="end_turn") -> BedrockResponse:
    body = {"entities": {"building": {"label": "Gebäude", "src": ABS1}},
            "facts": {"building.distance_to_boundary": {"label": "Grenzabstand", "type": "quantity", "unit": "m", "src": ABS1}},
            "rules": list(rules)}
    return BedrockResponse(json.dumps(body, ensure_ascii=False), stop, 1200, 300, 900, MODEL)


class FakeClient:
    """A BedrockClient stand-in that records the prompt and returns `response` (or raises it); a source check finds
    nothing."""

    def __init__(self, response=None, **config):
        self.config = BedrockConfig(**config)
        self.response = response
        self.calls: list[tuple[str, str]] = []

    def converse(self, system, user, **kwargs):
        self.calls.append((system, user))
        if user.startswith(verification.HEADER):
            return BedrockResponse('{"findings": []}', "end_turn", 1, 1, 1, MODEL)
        if isinstance(self.response, Exception):
            raise self.response
        return self.response


@pytest.fixture(autouse=True)
def _no_real_env_file(monkeypatch, tmp_path):
    """The CLI commands read a .env; the tests must never pick up a developer's real one (and its key)."""
    monkeypatch.setenv("ODOS_ENV_FILE", str(tmp_path / "no-such.env"))


def test_a_document_without_structure_is_refused():
    with pytest.raises(InvalidScopeError):
        plan_chunks({"id": "x", "structure": []})


# ── scope ─────────────────────────────────────────────────────────────────────────────────────────────────────────────


def test_a_scope_keeps_the_subtree_and_its_ancestors_with_unchanged_ids_and_pages():
    scoped = scope_document(LEGAL, [ABS1])
    part = scoped["structure"][0]
    assert part["id"] == "doc/teil-1" and part["title"] == "Allgemeines"
    section = part["children"][0]
    assert [section["id"], section["marker"], section["title"]] == ["doc/teil-1/par-1", "§ 1", "Abstand"]
    assert [c["id"] for c in section["children"]] == [ABS1]  # the sibling Absatz and § 2 are not sent
    assert section["children"][0] == LEGAL["structure"][0]["children"][0]["children"][0]


def test_selecting_a_provision_keeps_its_whole_subtree():
    scoped = scope_document(LEGAL, ["doc/teil-1/par-1"])
    assert [c["id"] for c in scoped["structure"][0]["children"][0]["children"]] == [ABS1, ABS2]


def test_a_scope_keeps_the_sentences_and_footnotes_of_the_kept_nodes_only():
    scoped = scope_document(LEGAL, [ABS1])
    assert [s["id"] for s in scoped["sentences"]] == [SATZ1]
    assert [f["id"] for f in scoped["footnotes"]] == ["doc/fn-1"]


def test_a_scope_drops_bulky_document_level_parts_but_keeps_the_identity():
    scoped = scope_document(LEGAL, [ABS1])
    assert "tableOfContentsEntries" not in scoped and "frontMatter" not in scoped
    assert (scoped["id"], scoped["title"], scoped["language"], scoped["schemaVersion"]) == ("demo", "Demo-Bauordnung", "de", "2.0")


def test_an_unknown_element_id_is_refused_and_named():
    with pytest.raises(InvalidScopeError, match="doc/nope"):
        plan_chunks(LEGAL, ["doc/nope"])


def test_scoping_does_not_modify_the_input():
    before = copy.deepcopy(LEGAL)
    scope_document(LEGAL, [ABS1])
    assert LEGAL == before


# ── context window ────────────────────────────────────────────────────────────────────────────────────────────────────


def first_part(legal=LEGAL, ids=None):
    return plan_chunks(legal, ids)[1][0]


def test_a_part_beyond_the_context_window_is_reported_and_nothing_is_sent():
    client = FakeClient(answer(model_rule()), context_tokens=5000)
    with pytest.raises(DocumentTooLargeError, match="context window"):
        extract_document(LEGAL, client=client, element_ids=[ABS1])
    assert client.calls == []


def test_the_output_limit_and_the_system_prompt_count_towards_the_context_window():
    system = prompt.system_prompt(LEGAL)
    needed = prepare_chunk(LEGAL, first_part(), BedrockConfig(), system)[0].estimated_input_tokens
    assert prepare_chunk(LEGAL, first_part(), BedrockConfig(context_tokens=needed + 100, max_tokens=100), system)[0].fits
    with pytest.raises(DocumentTooLargeError):
        prepare_chunk(LEGAL, first_part(), BedrockConfig(context_tokens=needed + 100, max_tokens=101), system)


# ── rules.json ────────────────────────────────────────────────────────────────────────────────────────────────────────


def test_rules_json_is_a_complete_rule_set(tmp_path):
    result = extract_document(LEGAL, client=FakeClient(answer(model_rule())), element_ids=[ABS1])
    path = write_rules_json(result, tmp_path / RULE_JSON)
    data = json.loads(path.read_text(encoding="utf-8"))
    assert data["schemaVersion"] == "3.0" and [r["id"] for r in data["rules"]] == ["par-1-abs-1"]
    assert data["document"]["id"] == "demo" and "building.distance_to_boundary" in data["facts"]
    assert data["_generation"]["provider"] == "aws-bedrock"
    assert sorted(p.name for p in tmp_path.iterdir()) == ["rule_extraction_report.json", RULE_JSON]  # no temporary file


def test_writing_rules_json_replaces_the_old_file_atomically(tmp_path):
    target = tmp_path / RULE_JSON
    target.write_text("old", encoding="utf-8")
    write_rules_json(extract_document(LEGAL, client=FakeClient(answer()), element_ids=[ABS1]), target)
    assert json.loads(target.read_text(encoding="utf-8"))["rules"] == []


# ── command line ──────────────────────────────────────────────────────────────────────────────────────────────────────


@pytest.fixture
def legal_file(tmp_path):
    path = tmp_path / "document.json"
    path.write_text(json.dumps(LEGAL, ensure_ascii=False), encoding="utf-8")
    return path


def test_the_dry_run_reports_the_size_and_calls_nothing(legal_file, capsys, monkeypatch):
    monkeypatch.setattr("odos.llm.bedrock.BedrockClient", lambda *a, **k: pytest.fail("a dry run must not create a client"))
    assert cli.main(["extract-rules", str(legal_file), "--dry-run", "--element-id", ABS1]) == 0
    out = capsys.readouterr().out
    assert "scope:      " + ABS1 in out and "nothing was sent" in out and MODEL in out
    assert f"Rule JSON 3.0, prompt version {prompt.PROMPT_VERSION}" in out
    assert not (legal_file.parent / RULE_JSON).exists()


def test_the_command_writes_rules_json_next_to_the_input(legal_file, capsys, monkeypatch):
    unknown = model_rule("other", "doc/nowhere", None)
    monkeypatch.setattr("odos.llm.bedrock.BedrockClient", lambda: FakeClient(answer(model_rule(), unknown)))
    assert cli.main(["extract-rules", str(legal_file), "--element-id", ABS1]) == 0
    out = capsys.readouterr()
    assert "rules:      2 retained" in out.out and "coverage:" in out.out
    data = json.loads((legal_file.parent / RULE_JSON).read_text(encoding="utf-8"))
    assert data["schemaVersion"] == "3.0" and len(data["rules"]) == 2
    assert (legal_file.parent / "rule_extraction_report.json").is_file()


def test_the_command_reports_a_bedrock_error_and_writes_nothing(legal_file, capsys, monkeypatch):
    monkeypatch.setattr("odos.llm.bedrock.BedrockClient", lambda: FakeClient(BedrockThrottledError("Bedrock ThrottlingException: slow down")))
    assert cli.main(["extract-rules", str(legal_file)]) == 2
    assert "ThrottlingException" in capsys.readouterr().err
    assert not (legal_file.parent / RULE_JSON).exists()


def test_the_command_refuses_a_missing_file(tmp_path, capsys):
    assert cli.main(["extract-rules", str(tmp_path / "missing.json")]) == 1
    assert "file not found" in capsys.readouterr().err


def test_the_connectivity_check_names_the_missing_api_key(capsys, monkeypatch):
    monkeypatch.delenv("AWS_BEARER_TOKEN_BEDROCK", raising=False)
    assert cli.main(["bedrock-check"]) == 2
    assert "AWS_BEARER_TOKEN_BEDROCK" in capsys.readouterr().err


# ── LLM input V2: formerly excluded and explicitly excluded provisions ────────────────────────────────────────────────


def _eu_document_with_formerly_excluded_article():
    return {"id": "verordnung-2023-1230", "documentType": "eu_regulation", "title": "Machinery", "structure": [
        {"id": "art-10", "type": "article", "number": "10", "text": "Keep technical duty."},
        {"id": "art-50", "type": "article", "number": "50", "text": "Penalties provision retained by default."},
    ]}


def test_model_payload_keeps_all_articles_and_their_scope_can_be_requested_by_default():
    legal = _eu_document_with_formerly_excluded_article()
    original = copy.deepcopy(legal)
    assert [c.id for c in plan_chunks(legal)[1]] == ["art-10", "art-50"]
    selected = prepare_chunk(legal, first_part(legal, ["art-50"]), BedrockConfig())[0]
    assert "Penalties provision retained by default." in selected.user
    assert legal == original


def test_model_payload_respects_explicit_article_exclusions(monkeypatch):
    monkeypatch.setattr("odos.llm.inputs.applicability.EU_ARTICLES", {"50"})
    legal = _eu_document_with_formerly_excluded_article()
    original = copy.deepcopy(legal)
    assert [c.id for c in plan_chunks(legal)[1]] == ["art-10"]
    assert "Penalties provision retained by default." not in prepare_chunk(legal, first_part(legal), BedrockConfig())[0].user
    assert legal == original
    with pytest.raises(InvalidScopeError):
        plan_chunks(legal, ["art-50"])
