"""Approved ontology mappings in real rule extraction requests (fake Bedrock: every request is captured, nothing is
sent or paid). Only accepted mappings that apply reach a request, only for the targets that use or define their terms,
and only an accepted exact match becomes a Rule JSON `concept`. Without an ontology the requests are unchanged."""

import json
import threading
from unittest.mock import patch

import pytest
from conftest import fake_pipeline, upload, wait_for
from fastapi.testclient import TestClient
from synthetic_domains import SCHOOL_LEGAL, SCHOOL_ONTOLOGY
from test_mapping_refresh import made_by_an_earlier_version

import odos.api
import odos.rule_extraction_jobs as rx
from odos.api import app
from odos.artifact_names import RULE_JSON
from odos.llm.bedrock import BedrockConfig, BedrockResponse
from odos.llm.extraction import prompt
from odos.llm.extraction.verification import HEADER as VERIFY
from odos.ontology_mapping.llm_context import ONTOLOGY_CONTEXT_TOKEN_BUDGET, SYSTEM_NOTE, OntologyContext, annotate, select
from odos.rule_json.schemas import rule_set_validator

BASE = "https://example.invalid/odos/fixtures/school-building/schema#"
ROOM_TEXT = "Aufenthaltsräume sind Räume, die für einen längeren Aufenthalt von Menschen vorgesehen sind."
ANSWERS = {
    "par-1": {"entities": {}, "facts": {}, "scopes": [], "rules": []},
    "par-2": {"entities": {"room_for_staying": {"label": "Aufenthaltsraum", "src": "par-2/abs-2"},
                           "building": {"label": "Gebäude", "src": "par-2/abs-1"}},
              "facts": {"room_for_staying.long_stay": {"label": "für längeren Aufenthalt vorgesehen", "type": "boolean", "src": "par-2/abs-2"},
                        "building.covered": {"label": "überdacht", "type": "boolean", "src": "par-2/abs-1"}},
              "scopes": [],
              "rules": [{"id": "d-room", "type": "definition", "defines": "room_for_staying", "text": ROOM_TEXT,
                         "src": [{"element": "par-2/abs-2"}], "means": {"fact": "room_for_staying.long_stay"}},
                        {"id": "d-building", "type": "definition", "defines": "building", "text": SCHOOL_LEGAL["structure"][1]["children"][0]["text"],
                         "src": [{"element": "par-2/abs-1"}], "means": {"fact": "building.covered"}}]},
    "par-3": {"entities": {"room_for_staying": {"label": "Aufenthaltsraum", "src": "par-3/abs-1"}},
              "facts": {"room_for_staying.clear_height": {"label": "lichte Höhe", "type": "quantity", "unit": "m", "src": "par-3/abs-1"}},
              "scopes": [],
              "rules": [{"id": "r-height", "type": "requirement", "modality": "must", "subject": "room_for_staying",
                         "text": "Aufenthaltsräume müssen eine lichte Höhe von mindestens 2,40 m haben.", "src": [{"element": "par-3/abs-1"}],
                         "require": {"op": ">=", "args": [{"fact": "room_for_staying.clear_height"}, {"value": 2.4, "unit": "m"}]}}]},
}


class Recorder:
    def __init__(self):
        self.config, self.requests, self.lock = BedrockConfig(), [], threading.Lock()

    def converse(self, system, user, history=None, **_):
        if user.startswith(VERIFY):
            return BedrockResponse('{"findings": []}', "end_turn", 10, 5, 1, "m")
        envelope = json.loads(user.split("\n", 1)[1])
        target = envelope["target"]["structure"][0]["id"]
        with self.lock:
            self.requests.append({"system": system, "user": user, "envelope": envelope, "target": target})
        return BedrockResponse(json.dumps(ANSWERS[target], ensure_ascii=False), "end_turn", 1000, 500, 1, "m")


@pytest.fixture
def api(monkeypatch, tmp_path):
    monkeypatch.delenv("ODOS_DATABASE_ENABLED", raising=False)
    monkeypatch.setenv("ODOS_STORAGE_DIR", str(tmp_path / "jobs"))
    monkeypatch.setenv("AWS_BEARER_TOKEN_BEDROCK", "test-key-not-real")
    monkeypatch.setattr(odos.api.rv.repo, "latest_events", lambda document_id, extraction_id: {})
    monkeypatch.setattr(odos.api.rv.repo, "earlier_event_count", lambda document_id, extraction_id: 0)
    recorder = Recorder()
    monkeypatch.setattr(rx, "bedrock_client", lambda: recorder)
    with patch("odos.api.run_pipeline", side_effect=fake_pipeline(legal=SCHOOL_LEGAL)):
        with TestClient(app) as client:
            job = wait_for(client, upload(client).json()["id"])
            yield client, job["id"], recorder


def extract(client, job_id) -> dict:
    assert client.post(f"/api/jobs/{job_id}/rule-extraction", json={}).status_code == 202
    for _ in range(500):
        state = client.get(f"/api/jobs/{job_id}/rule-extraction").json()
        if state["status"] not in ("queued", "running"):
            assert state["status"] == "completed", state
            return client.get(f"/api/jobs/{job_id}/files/{RULE_JSON}").json()
        threading.Event().wait(0.02)
    raise AssertionError("extraction did not finish")


def review(client, job_id):
    client.post(f"/api/jobs/{job_id}/ontology-mapping/ontology", files={"file": ("school.json", SCHOOL_ONTOLOGY.read_bytes())})
    rows = {r["definition"]["term"]: r["definition"]["id"] for r in client.get(f"/api/jobs/{job_id}/ontology-mapping").json()["rows"]}

    def post(**body):
        response = client.post(f"/api/jobs/{job_id}/ontology-mapping/decisions", json={"reviewer": "Reviewer A", **body})
        assert response.status_code == 200, response.text

    post(definitionId=rows["Aufenthaltsräume"], objectId=BASE + "OccupiedRoom", action="accept", predicate="skos:exactMatch",
         comment="Same meaning: rooms intended for a longer stay of people; same scope (whole ordinance).")
    post(definitionId=rows["Gebäude"], objectId=BASE + "SchoolBuilding", action="accept", predicate="skos:narrowMatch")
    post(definitionId=rows["Treppenaugen"], objectId=BASE + "StairwellBase/open_well", action="reject", comment="Test: rejected.")
    # Geschosse -> Storey stays a pending suggestion
    return rows


def sent_mappings(request) -> list[dict]:
    return request["envelope"]["context"].get("ontologyMappings", [])


def test_without_an_ontology_requests_and_rules_are_unchanged(api):
    client, job_id, recorder = api
    rules = extract(client, job_id)
    assert recorder.requests and all("ontologyMappings" not in r["user"] and SYSTEM_NOTE not in r["system"] for r in recorder.requests)
    assert all(r["system"] == prompt.system_prompt(SCHOOL_LEGAL, r["system"].split("VOCABULARY (names already in use; reuse them for the same meaning):\n")[1]
                                                   .split("\n\nEXAMPLES")[0]) for r in recorder.requests)
    assert "ontologyMapping" not in rules["_generation"]
    assert all("concept" not in e for e in rules["entities"].values())


def test_only_accepted_applicable_mappings_reach_the_requests_that_use_their_terms(api):
    client, job_id, recorder = api
    rows = review(client, job_id)
    preview = client.post(f"/api/jobs/{job_id}/rule-extraction/preview", json={}).json()
    assert preview["ontologyContext"]["applicableMappings"] == 2
    assert preview["ontologyContext"]["excluded"] == {"rejected": 1}
    rules = extract(client, job_id)
    by_target = {r["target"]: r for r in recorder.requests}
    assert set(by_target) >= {"par-2", "par-3"}
    assert all(SYSTEM_NOTE in r["system"] for r in recorder.requests)
    # § 3 uses "Aufenthaltsräume": it receives that definition's exact match, and not the Gebäude mapping it does not use
    par3 = sent_mappings(by_target["par-3"])
    assert [(m["term"], [x["ontologyTerm"]["id"] for x in m["mappings"]], [x["relation"] for x in m["mappings"]]) for m in par3] == [
        ("Aufenthaltsräume", [BASE + "OccupiedRoom"], ["skos:exactMatch"])]
    assert par3[0]["citation"] and par3[0]["elementId"] == "par-2/abs-2"
    # the definition itself is already given as definition context: referenced; its words are never part of a mapping
    assert "par-2/abs-2" in [d["elementId"] for d in by_target["par-3"]["envelope"]["context"]["definitions"]]
    assert "definitionText" not in par3[0] and par3[0]["definitionSupplied"] == "context"
    assert "confirmed" not in par3[0]["mappings"][0]  # a reviewer decided it
    assert par3[0]["mappings"][0]["ontologyTerm"]["parents"] == ["Room (school_building:Room)"]
    # § 2 defines both terms: both mappings, the definitions themselves are in the target and are not repeated
    par2 = {m["term"]: m for m in sent_mappings(by_target["par-2"])}
    assert set(par2) == {"Gebäude", "Aufenthaltsräume"} and par2["Gebäude"]["mappings"][0]["relation"] == "skos:narrowMatch"
    assert "definitionText" not in par2["Gebäude"] and par2["Gebäude"]["definitionSupplied"] == "target"
    # rejected and pending mappings influence no request
    for r in recorder.requests:
        assert BASE + "StairwellBase/open_well" not in r["user"] and BASE + "Storey" not in r["user"]
        assert rows["Treppenaugen"] not in r["user"] and rows["Geschosse"] not in r["user"]
    # Rule JSON 3.0: still valid, still traceable to the legal elements; concept only for the exact match
    assert not list(rule_set_validator().iter_errors({k: v for k, v in rules.items() if k != "_generation"}))
    assert rules["entities"]["room_for_staying"]["concept"] == BASE + "OccupiedRoom"
    assert "concept" not in rules["entities"]["building"]
    record = rules["_generation"]["ontologyMapping"]
    assert record["conceptsAttached"] == [{"rule": "d-room", "defines": "room_for_staying", "definitionId": rows["Aufenthaltsräume"],
                                           "concept": BASE + "OccupiedRoom"}]
    assert {u["targetId"] for u in record["requests"]} >= {"par-2", "par-3"}
    assert record["applicableMappings"] == 2 and record["excluded"] == {"rejected": 1}
    assert all(src["element"].startswith("par-") for rule in rules["rules"] for src in rule["src"])


# ── selection per target (unit) ───────────────────────────────────────────────────────────────────────────────────────


def context(*entries) -> OntologyContext:
    return OntologyContext({"id": "o"}, "urn:set", list(entries))


def entry(term, element="par-2/abs-1", governs=None, size=0):
    return {"definitionId": f"def-{term}", "term": term, "names": [term], "elementId": element, "elementIds": [element],
            "citation": "§ 2" + "x" * size, "scope": {"kind": "document" if governs is None else "section", "governsElementId": governs},
            "mappings": [{"relation": "skos:closeMatch", "ontologyTerm": {"id": f"urn:{term}"}}]}


def estimate(text):
    return len(text) // 3


def test_ontology_descriptions_never_reach_a_request(api):
    """The ontology's own descriptions often cite the law ("Sonderbau nach MBO § 2 Abs. 4 Nr. 13"). Sent as context they
    would be a second source of normative wording, so a mapping carries identifiers, labels and structure only."""
    client, job_id, recorder = api
    review(client, job_id)
    extract(client, job_id)
    sent = [m for r in recorder.requests for m in sent_mappings(r)]
    assert sent and all("description" not in x["ontologyTerm"] for m in sent for x in m["mappings"])
    for r in recorder.requests:
        assert "MBO § 2 Abs." not in r["user"] and "Sonderbau nach MBO" not in r["user"] and '"description"' not in r["user"]


def test_a_mapping_whose_definition_governs_another_part_is_not_sent():
    items, findings = select(context(entry("Anlage", governs="teil-2")), "Die Anlage ist zu prüfen.", {"teil-1", "teil-1/par-5"},
                             {"teil-1/par-5"}, set(), estimate)
    assert items == [] and findings[0]["status"] == "out_of_scope"
    items, _ = select(context(entry("Anlage", governs="teil-1")), "Die Anlage ist zu prüfen.", {"teil-1", "teil-1/par-5"},
                      {"teil-1/par-5"}, set(), estimate)
    assert [i["term"] for i in items] == ["Anlage"]


def test_unused_terms_are_not_sent_and_the_budget_is_kept():
    items, findings = select(context(entry("Treppe"), entry("Flur")), "Jede Treppe braucht einen Handlauf.", set(), {"x"}, set(), estimate)
    assert [i["term"] for i in items] == ["Treppe"] and len(findings) == 1
    big = [entry(f"Begriff{i}", size=1500) for i in range(10)]
    wording = " ".join(f"Begriff{i}" for i in range(10))
    items, findings = select(context(*big), wording, set(), {"x"}, set(), estimate)
    assert 0 < len(items) < 10 and any(f["status"] == "omitted" for f in findings)
    assert sum(estimate(json.dumps(i, ensure_ascii=False)) for i in items) <= ONTOLOGY_CONTEXT_TOKEN_BUDGET


@pytest.mark.parametrize("state, sent, finding", [("given", True, "included"), ("own_rule", True, "included"), ("unused", False, None),
                                                  ("superseded", False, "superseded"), ("out_of_scope", False, "out_of_scope")])
def test_a_mapping_follows_what_the_choice_of_the_definitions_came_to(state, sent, finding):
    """The definitions of a request are chosen with the nearest scope and the longer term in mind; a mapping of a definition
    that does not apply would bring its term back in through the ontology."""
    ctx = context(entry("Anlage", element="par-1/abs-1"))
    items, findings = select(ctx, "Die Anlage ist zu prüfen.", {"par-9"}, {"par-9"}, set(), estimate, {"def-Anlage": state})
    assert [i["term"] for i in items] == ["Anlage"] * sent and [f["status"] for f in findings] == ([finding] if finding else [])
    # the part that states the definition always gets its mapping
    items, _ = select(ctx, "Die Anlage ist zu prüfen.", {"par-1"}, {"par-1/abs-1"}, set(), estimate, {"def-Anlage": state})
    assert [i["term"] for i in items] == ["Anlage"]


def test_no_context_means_nothing_selected():
    assert select(None, "anything", set(), set(), set(), estimate) == ([], [])
    assert select(context(), "anything", set(), set(), set(), estimate) == ([], [])


# ── concept attachment (unit): only an unambiguous, reviewed exact match becomes `concept` ────────────────────────────


def mapped(term, element, concept, relation="skos:exactMatch", kind="class", governs=None, uncertainty=None, more=()):
    e = entry(term, element, governs)
    e["mappings"] = [{"relation": relation, "ontologyTerm": {"id": concept, "kind": kind}}, *more]
    if uncertainty:
        e["uncertainty"] = uncertainty
    return e


def definition_rule(defines, element, text="", rule_id="d-1"):
    return {"id": rule_id, "type": "definition", "defines": defines, "text": text, "src": [{"element": element}]}


def header(*entities, facts=()):
    return {"entities": {n: {"label": n} for n in entities}, "facts": {n: {"label": n, "type": "boolean"} for n in facts}}


def test_a_definition_sharing_its_element_with_another_gets_only_its_own_concept():
    ctx = context(mapped("Anlagen", "p2/abs-1", "urn:Facility"), mapped("Bauliche Anlagen", "p2/abs-1", "urn:Structure"))
    h = header("bauliche_anlage", "anlage")
    record = annotate(h, [definition_rule("bauliche_anlage", "p2/abs-1", "Bauliche Anlagen sind mit dem Erdboden verbundene Anlagen."),
                          definition_rule("anlage", "p2/abs-1", "Anlagen sind bauliche Anlagen und sonstige Anlagen.", "d-2")], ctx)
    assert h["entities"]["bauliche_anlage"]["concept"] == "urn:Structure" and h["entities"]["anlage"]["concept"] == "urn:Facility"
    assert len(record["conceptsAttached"]) == 2
    # a rule whose name and text do not single out one of them gets nothing
    h = header("thing")
    record = annotate(h, [definition_rule("thing", "p2/abs-1", "Bauliche Anlagen und Anlagen sind ...")], ctx)
    assert "concept" not in h["entities"]["thing"] and record["conceptsNotAttached"][0]["reason"] == "the rule cannot be attributed to one definition"


@pytest.mark.parametrize("ctx_entry, reason", [
    (mapped("Raum", "p2/abs-2", "urn:A", more=[{"relation": "skos:exactMatch", "ontologyTerm": {"id": "urn:B", "kind": "class"}}]),
     "more than one accepted exact match"),
    (mapped("Raum", "p2/abs-2", "urn:A", governs="teil-3"), "applies to a part of the document only"),
    (mapped("Raum", "p2/abs-2", "urn:A", uncertainty=["ambiguous_term"]), "marked as uncertain"),
    (mapped("Raum", "p2/abs-2", "urn:A", uncertainty=["deeming"]), "marked as uncertain"),
    ({**mapped("Raum", "p2/abs-2", "urn:A"), "validation": "ambiguous"}, "marked as uncertain"),
    (mapped("Raum", "p2/abs-2", "urn:A", relation="skos:closeMatch"), None),
])
def test_ambiguous_scoped_uncertain_or_approximate_mappings_never_become_a_concept(ctx_entry, reason):
    h = header("raum")
    record = annotate(h, [definition_rule("raum", "p2/abs-2", "Räume sind ...")], context(ctx_entry))
    assert "concept" not in h["entities"]["raum"] and record["conceptsAttached"] == []
    if reason:
        assert reason in record["conceptsNotAttached"][0]["reason"]
    else:
        assert record["conceptsNotAttached"] == []


def test_a_match_nobody_has_reviewed_never_becomes_a_concept():
    unreviewed = mapped("Raum", "p2/abs-2", "urn:A")
    unreviewed["mappings"][0]["confirmed"] = False
    h = header("raum")
    record = annotate(h, [definition_rule("raum", "p2/abs-2", "Räume sind ...")], context(unreviewed))
    assert "concept" not in h["entities"]["raum"] and record["conceptsAttached"] == []


def test_a_mapping_withdrawn_while_the_requests_run_is_no_concept_any_more(api):
    client, job_id, recorder = api
    rows = review(client, job_id)
    answer = recorder.converse

    def withdraw_first(system, user, **kwargs):
        recorder.converse = answer
        client.post(f"/api/jobs/{job_id}/ontology-mapping/decisions", json={
            "definitionId": rows["Aufenthaltsräume"], "objectId": BASE + "OccupiedRoom", "action": "reject", "reviewer": "Reviewer A"})
        return answer(system, user, **kwargs)
    recorder.converse = withdraw_first
    rules = extract(client, job_id)
    assert any(BASE + "OccupiedRoom" in r["user"] for r in recorder.requests)  # sent before it was withdrawn
    assert "concept" not in rules["entities"]["room_for_staying"] and rules["_generation"]["ontologyMapping"]["conceptsAttached"] == []


def test_a_layout_flag_is_not_uncertainty_about_the_meaning():
    h = header("raum")
    annotate(h, [definition_rule("raum", "p2/abs-2", "Räume sind ...")], context(mapped("Raum", "p2/abs-2", "urn:A", uncertainty=["spans_pages"])))
    assert h["entities"]["raum"]["concept"] == "urn:A"


def test_two_definitions_claiming_one_name_with_different_concepts_attach_none():
    ctx = context(mapped("Raum", "p2/abs-2", "urn:A"), mapped("Räume", "p5/abs-1", "urn:B"))
    h = header("raum")
    record = annotate(h, [definition_rule("raum", "p2/abs-2"), definition_rule("raum", "p5/abs-1", rule_id="d-2")], ctx)
    assert "concept" not in h["entities"]["raum"] and record["conceptsAttached"] == []
    assert {r["reason"] for r in record["conceptsNotAttached"]} == {"different exact matches would be attached to the same name"}


def test_property_and_enum_terms_go_to_facts_and_need_a_fact_of_that_name():
    ctx = context(mapped("Höhe", "p2/abs-3", "urn:height", kind="property"))
    h = header(facts=["gebaeude.hoehe"])
    annotate(h, [definition_rule("gebaeude.hoehe", "p2/abs-3", "Höhe ist das Maß ...")], ctx)
    assert h["facts"]["gebaeude.hoehe"]["concept"] == "urn:height"
    h = header("hoehe")  # declared as an entity: a property is not an entity
    record = annotate(h, [definition_rule("hoehe", "p2/abs-3", "Höhe ist das Maß ...")], ctx)
    assert "concept" not in h["entities"]["hoehe"] and "declares no fact" in record["conceptsNotAttached"][0]["reason"]


def test_a_concept_no_current_mapping_confirms_is_removed():
    h = header("raum")
    h["entities"]["raum"]["concept"] = "urn:old"  # attached by an earlier run whose mapping was reset since
    assert annotate(h, [], None) == {"conceptsRemoved": [{"section": "entities", "name": "raum", "concept": "urn:old"}]}
    assert "concept" not in h["entities"]["raum"]
    assert annotate(header("raum"), [], None) == {}  # without an ontology and without concepts: nothing at all


def test_a_concept_the_model_writes_is_removed():
    from odos.llm.extraction.runner import finalize
    answer = {"entities": {"raum": {"label": "Raum", "concept": BASE + "OccupiedRoom", "src": "par-2/abs-2"}}, "facts": {}}
    part, _, notes = finalize(answer, [], "par-2", 0, {"par-2/abs-2"})
    assert part.entities == {"raum": {"label": "Raum", "src": "par-2/abs-2"}}
    assert notes["conceptsRemoved"] == [{"kind": "entities", "name": "raum"}]


def symbol_entry(symbol, **kw):
    return {**entry(symbol, **kw), "symbols": [symbol]}


@pytest.mark.parametrize("symbol, wording, used", [
    ("q", "Bei jeder Glocke muss der Abstand q mindestens 40 mm betragen.", True),
    ("q", "Die Größen q und r sind in Millimetern einzusetzen.", True),
    ("q", "Mindestwert q [mm]", True),
    ("q", "Der Abstand Q ist frei wählbar.", False),            # another symbol
    ("q", "Die Quote wird quartalsweise geprüft.", False),      # no word of its own
    ("q", "Der Abstand q_min ist einzuhalten.", False),         # another symbol with an index
    ("q", "Je Glocke sind 5 q Bronze zu wiegen.", False),       # a unit after a number
    ("q", "Es gilt Buchstabe q) entsprechend.", False),         # a list marker
    ("z", "Glocken sind z. B. aus Bronze.", False),             # an abbreviation
    ("a", "Es gilt 2 h + a = 630 mm.", True),                   # reads like a function word: only next to an operator
    ("a", "Der Auftritt a muss tief genug sein.", False),
    ("a", "This is a bell.", False),
    ("t_K", "Die Klangzeit t_K darf 4 s nicht überschreiten.", True),
    ("t_K", "Die Klangzeit T_K darf 4 s nicht überschreiten.", False),
])
def test_a_formula_symbol_is_used_where_it_is_written_as_a_word_of_its_own(symbol, wording, used):
    items, findings = select(context(symbol_entry(symbol)), wording, set(), {"x"}, set(), estimate)
    assert [i["term"] for i in items] == ([symbol] if used else []) and len(findings) == (1 if used else 0)
    assert all("symbols" not in i and "names" not in i for i in items)  # how a mapping was selected is not sent


def test_a_one_letter_name_that_is_no_symbol_is_still_not_looked_up():
    items, _ = select(context(entry("q")), "Der Abstand q muss mindestens 40 mm betragen.", set(), {"x"}, set(), estimate)
    assert items == []


# ── a document of an earlier ODOS version ──────────────────────────────────────────────────────────────────────────────


def test_an_extraction_started_right_after_an_update_sends_the_same_requests_as_before_it(api, tmp_path):
    client, job_id, recorder = api
    review(client, job_id)
    before = extract(client, job_id)
    sent = sorted((r["target"], r["system"], r["user"]) for r in recorder.requests)
    recorder.requests.clear()
    made_by_an_earlier_version(tmp_path / "jobs" / job_id)
    (tmp_path / "jobs" / job_id / RULE_JSON).unlink()
    after = extract(client, job_id)  # no preview, no mapping page
    assert sorted((r["target"], r["system"], r["user"]) for r in recorder.requests) == sent
    assert after["rules"] == before["rules"] and after["entities"] == before["entities"]
    assert after["_generation"]["ontologyMapping"]["applicableMappings"] == 2


# ── automatic acceptance in the real extraction run ─────────────────────────────────────────────────────────────────────


@pytest.mark.auto_accept
def test_automatic_mappings_are_used_by_the_extraction_until_a_person_rejects_them(api):
    client, job_id, recorder = api
    client.post(f"/api/jobs/{job_id}/ontology-mapping/ontology", files={"file": ("school.json", SCHOOL_ONTOLOGY.read_bytes())})
    view = client.get(f"/api/jobs/{job_id}/ontology-mapping").json()
    auto = {r["definition"]["id"]: r for r in view["rows"] if r["lane"] == "auto"}
    waiting = {r["definition"]["id"] for r in view["rows"] if r["lane"] in ("review", "unmatched")}
    assert auto and waiting
    # the preview and the run count exactly the automatic mappings; nothing that waits for a person
    preview = client.post(f"/api/jobs/{job_id}/rule-extraction/preview", json={}).json()
    assert preview["ontologyContext"]["applicableMappings"] == preview["ontologyContext"]["unconfirmedMappings"] == len(auto)
    rules = extract(client, job_id)
    sent = {m["definitionId"]: m for r in recorder.requests for m in sent_mappings(r)}
    assert sent and set(sent) <= set(auto) and not set(sent) & waiting  # only automatic ones, and only where the text uses the term
    for definition_id, m in sent.items():
        d = auto[definition_id]["decisions"][0]
        assert [x["ontologyTerm"]["id"] for x in m["mappings"]] == [d["objectId"]] and m["mappings"][0]["relation"] == d["predicate"]
        assert d["predicate"] not in ("skos:exactMatch", "skos:relatedMatch")
        assert m["mappings"][0]["confirmed"] is False  # nobody has reviewed it, and the model is told so
    assert '"confirmed": false' in SYSTEM_NOTE and "never knowledge about the term" in SYSTEM_NOTE
    # an automatic mapping is never an exact match: no Rule JSON concept comes from it
    assert all("concept" not in e for e in rules["entities"].values()) and rules["_generation"]["ontologyMapping"]["conceptsAttached"] == []
    assert rules["_generation"]["ontologyMapping"]["applicableMappings"] == len(auto)
    # a person rejects one: the next run no longer uses it
    rejected = next(iter(sent))
    client.post(f"/api/jobs/{job_id}/ontology-mapping/decisions",
                json={"definitionId": rejected, "objectId": auto[rejected]["decisions"][0]["objectId"], "action": "reject"})
    recorder.requests.clear()
    again = extract(client, job_id)
    assert rejected not in {m["definitionId"] for r in recorder.requests for m in sent_mappings(r)}
    assert again["_generation"]["ontologyMapping"]["applicableMappings"] == len(auto) - 1
