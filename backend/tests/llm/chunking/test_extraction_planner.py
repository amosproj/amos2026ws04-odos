"""The planner of rule extraction targets and the bounded recovery of cut-off parts (issue #151). Fictional documents,
fake answers; nothing is sent to Bedrock."""

import copy
import json
from dataclasses import replace
from unittest.mock import patch

import pytest

from odos import rule_extraction_jobs as rx
from odos.llm.chunking import output_budget
from odos.llm.bedrock import BedrockConfig, BedrockConfigError, BedrockContextLimitError
from odos.llm.chunking.chunk_planner import plan_chunks
from odos.llm.extraction.request_context import prepare_chunk
from odos.llm.chunking.chunk_planner import Budget, describe, lead_in, source_coverage, split_target
from odos.llm.extraction.replay import StoredRunMismatch, reprocess
from odos.llm.inputs.common import walk
from odos.llm.chunking.selection import sample_groups, selected_groups
from odos.llm.extraction.runner import extract_document
from test_document_extraction import PAR1, SequenceClient
from test_rule_extraction import ABS1, LEGAL, answer, model_rule
from test_v2_document_input import document

ABS2 = PAR1 + "/abs-2"
LEAD = "Hersteller stellen sicher, dass jede Leiter die folgenden Anforderungen erfüllt, sofern Artikel 4 nichts anderes bestimmt:"


def eu_nested(points: int = 30) -> dict:
    """An invented EU regulation: articles in a chapter and in sections of a chapter, chapter text of its own, a
    definitions article and an annex whose lead-in governs a long list."""
    filler = " Die Prüfung erfolgt an einer erfundenen Musterleiter unter Laborbedingungen und wird dokumentiert." * 3
    return {
        "schemaVersion": "2.0", "id": "demo-eu-nested", "title": "Erfundene Verordnung über Leitern", "documentType": "eu_regulation",
        "legalSystem": "eu", "language": "de", "structure": [
            {"id": "doc/chp-1", "type": "chapter", "number": "I", "title": "ALLGEMEINE BESTIMMUNGEN", "children": [
                {"id": "doc/chp-1/art-1", "type": "article", "number": "1", "title": "Begriffsbestimmungen", "children": [
                    {"id": "doc/chp-1/art-1/pt-1", "type": "point", "number": "1", "text": "„Leiter“ bezeichnet ein erfundenes Steiggerät;"}]}]},
            {"id": "doc/chp-2", "type": "chapter", "number": "II", "title": "PFLICHTEN",
             "text": "Dieses Kapitel gilt für Hersteller und Einführer.", "children": [
                {"id": "doc/chp-2/sec-1", "type": "section", "number": "1", "title": "Hersteller", "children": [
                    {"id": "doc/chp-2/sec-1/art-2", "type": "article", "number": "2", "title": "Pflichten der Hersteller", "children": [
                        {"id": "doc/chp-2/sec-1/art-2/para-1", "type": "paragraph", "number": "1",
                         "text": "Hersteller stellen sicher, dass jede Leiter die Anforderungen nach Anhang I erfüllt."}]},
                    {"id": "doc/chp-2/sec-1/art-3", "type": "article", "number": "3", "title": "Kennzeichnung", "children": [
                        {"id": "doc/chp-2/sec-1/art-3/para-1", "type": "paragraph", "number": "1", "text": "Jede Leiter trägt eine Nummer."},
                        {"id": "doc/chp-2/sec-1/art-3/para-2", "type": "paragraph", "number": "2", "text": "Die Nummer ist dauerhaft."}]}]},
                {"id": "doc/chp-2/art-4", "type": "article", "number": "4", "title": "Ausnahmen", "children": [
                    {"id": "doc/chp-2/art-4/para-1", "type": "paragraph", "number": "1",
                     "text": "Abweichend von Anhang I genügt bei Klappleitern eine Sprosse von 20 mm."}]}]},
            {"id": "doc/annex-1", "type": "annex", "number": "I", "title": "ANFORDERUNGEN", "text": LEAD, "children": [
                {"id": f"doc/annex-1/pt-{i}", "type": "point", "number": str(i),
                 "text": f"Die Leiter hat Sprossen von mindestens {i + 20} mm Tiefe.{filler}"} for i in range(1, points + 1)]},
        ]}


def text_ids(chunk) -> list[str]:
    return [n["id"] for n in walk(chunk.target["structure"]) if n.get("text") or n.get("rows")]


def envelope(legal, chunk) -> tuple[dict, list[dict]]:
    request, findings = prepare_chunk(legal, chunk, BedrockConfig())
    return json.loads(request.user.split("\n", 1)[1]), findings


# ── the planning budget ──────────────────────────────────────────────────────────────────────────────────────────────


def test_the_planning_budget_is_the_configured_answer_limit_times_a_safety_factor():
    assert Budget.of(BedrockConfig(max_tokens=32_000), {}).output_tokens == 16_000
    assert Budget.of(BedrockConfig(max_tokens=64_000), {"ODOS_RULE_EXTRACTION_OUTPUT_FACTOR": "0.375"}).output_tokens == 24_000
    assert Budget.of(BedrockConfig(max_tokens=64_000), {"ODOS_RULE_EXTRACTION_OUTPUT_FACTOR": "0.5"}).to_json() == {
        "outputTokens": 32_000, "inputTokens": 60_000, "maxOutputTokens": 64_000, "factor": 0.5}
    for invalid in ("0", "1.5", "half"):
        with pytest.raises(BedrockConfigError):
            Budget.of(BedrockConfig(), {"ODOS_RULE_EXTRACTION_OUTPUT_FACTOR": invalid})


def test_the_answer_estimate_adds_up_over_the_elements_of_a_target():
    one = [{"id": "a", "text": "x" * 100}]
    two = [{"id": "a", "text": "x" * 100, "children": [{"id": "b", "rows": [["1", "2"], ["3", "4"]]}]}]
    assert output_budget.estimate(one).tokens == output_budget.BASE + output_budget.UNIT + 50
    assert output_budget.estimate(two).tokens == output_budget.BASE + 3 * output_budget.UNIT + 52
    assert output_budget.estimate([]).tokens == output_budget.BASE


# ── what a target owns ───────────────────────────────────────────────────────────────────────────────────────────────


def test_eu_articles_in_chapters_and_sections_are_targets_and_chapter_text_is_a_target_of_its_own():
    scoped, chunks = plan_chunks(eu_nested(points=3), None, Budget(16_000))
    assert [(c.id, c.kind) for c in chunks] == [
        ("doc/chp-1/art-1", "provision"), ("doc/chp-2", "non_provision"), ("doc/chp-2/sec-1/art-2", "provision"),
        ("doc/chp-2/sec-1/art-3", "provision"), ("doc/chp-2/art-4", "provision"), ("doc/annex-1", "non_provision")]
    assert text_ids(chunks[1]) == ["doc/chp-2"]  # the chapter's own text only, not its articles
    coverage = source_coverage(scoped, chunks)
    assert (coverage["missing"], coverage["overlapping"], coverage["owned"]) == ([], [], coverage["textElements"])


def test_a_large_annex_is_divided_and_every_part_receives_its_lead_in_and_the_definitions_it_uses():
    legal = eu_nested()
    scoped, chunks = plan_chunks(legal, None, Budget(6_000))
    parts = [c for c in chunks if c.kind == "provision_part"]
    assert len(parts) > 2 and all(c.estimate["outputTokens"] <= 6_000 for c in parts)
    owned = [i for c in parts for i in text_ids(c)]
    assert owned == [n["id"] for n in walk(scoped["structure"]) if n["id"].startswith("doc/annex-1") and n.get("text")]
    assert source_coverage(scoped, chunks)["overlapping"] == []
    assert parts[0].roots()[0] == "doc/annex-1" and parts[0].governing == []  # the first part owns the lead-in
    for part in parts[1:]:
        assert part.governing == ["doc/annex-1"] and "doc/annex-1" not in text_ids(part)
        body, findings = envelope(legal, part)
        (governing,) = body["context"]["governingText"]
        assert [n["text"] for n in walk(governing["document"]["structure"]) if n.get("text")] == [LEAD]
        assert {"context": "governing", "elementId": "doc/annex-1", "status": "included"} in findings
        assert [d["elementId"] for d in body["context"]["definitions"]] == ["doc/chp-1/art-1/pt-1"]  # "Leiter"
        assert "doc/annex-1" not in {n["id"] for n in walk(body["target"]["structure"]) if n.get("text")}


def test_the_lead_in_of_a_divided_article_stored_as_an_element_of_its_own_reaches_every_part():
    legal = eu_nested(points=3)
    lead = "Für die Zwecke dieser Verordnung gelten folgende Begriffsbestimmungen:"
    legal["structure"][0]["children"][0]["children"] = [{"id": "doc/chp-1/art-1/txt-1", "type": "text", "text": lead}] + [
        {"id": f"doc/chp-1/art-1/pt-{i}", "type": "point", "number": str(i),
         "text": f"„Leiter {i}“ bezeichnet eine erfundene Leiter der Bauart {i}, " + "die nur in Prüfungen vorkommt. " * 6}
        for i in range(1, 25)]
    scoped, chunks = plan_chunks(legal, None, Budget(4_000))
    parts = [c for c in chunks if c.kind == "provision_part" and c.roots()[0].startswith("doc/chp-1/art-1")]
    assert len(parts) > 1 and text_ids(parts[0])[0] == "doc/chp-1/art-1/txt-1" and parts[0].governing == []
    for part in parts[1:]:
        assert part.governing == ["doc/chp-1/art-1/txt-1"] and "doc/chp-1/art-1/txt-1" not in text_ids(part)
        body, _ = envelope(legal, part)
        assert [g["elementId"] for g in body["context"]["governingText"]] == ["doc/chp-1/art-1/txt-1"]
    assert source_coverage(scoped, chunks)["overlapping"] == [] and source_coverage(scoped, chunks)["missing"] == []


def test_the_general_points_before_the_first_section_of_a_divided_annex_reach_every_later_part():
    """An invented annex like the essential requirements of an EU directive: 'VORBEMERKUNGEN', numbered points that
    govern every section ('Die Anforderungen gelten nur, wenn die Gefahr besteht'), then headed sections 1, 2, …"""
    legal = eu_nested(points=1)
    filler = " Die Prüfung erfolgt an einer erfundenen Musterleiter unter Laborbedingungen und wird dokumentiert." * 3
    preliminary = [{"id": "doc/annex-1/txt-1", "type": "text", "text": "VORBEMERKUNGEN"},
                   {"id": "doc/annex-1/pt-1", "type": "point", "number": "1",
                    "text": "Die Anforderungen dieses Anhangs gelten nur, wenn von der Leiter die entsprechende Gefahr ausgeht.",
                    "children": [{"id": "doc/annex-1/pt-1/lit-a", "type": "point", "number": "a",
                                  "text": "Als Gefahr gilt auch eine Absturzhöhe von mehr als 1 m."}]},
                   {"id": "doc/annex-1/pt-2", "type": "point", "number": "2", "text": "Der Hersteller beurteilt die Gefahren."}]
    sections = [{"id": f"doc/annex-1/h-{s}", "type": "heading", "number": str(s), "title": f"ABSCHNITT {s}", "children": [
        {"id": f"doc/annex-1/h-{s}/pt-{s}.{i}", "type": "point", "number": f"{s}.{i}",
         "text": f"Die Sprossen der Bauart {s} sind mindestens {20 + i} mm tief.{filler}"} for i in range(1, 9)]} for s in (1, 2, 3)]
    legal["structure"][2] = {"id": "doc/annex-1", "type": "annex", "number": "I", "title": "ANFORDERUNGEN",
                             "children": preliminary + sections}
    scoped, chunks = plan_chunks(legal, ["doc/annex-1"], Budget(4_000))
    general = ["doc/annex-1/txt-1", "doc/annex-1/pt-1", "doc/annex-1/pt-1/lit-a", "doc/annex-1/pt-2"]
    assert len(chunks) > 2 and text_ids(chunks[0])[:4] == general and chunks[0].governing == []
    for part in chunks[1:]:
        assert part.governing[-4:] == general and not set(general) & set(text_ids(part))
        body, _ = envelope(legal, part)
        assert [g["elementId"] for g in body["context"]["governingText"]][-4:] == general
    assert source_coverage(scoped, chunks)["overlapping"] == [] and source_coverage(scoped, chunks)["missing"] == []
    with patch("odos.llm.chunking.chunk_planner.LEAD_IN_TOKENS", 10):  # beyond the cap: no general point is repeated
        _, capped = plan_chunks(legal, ["doc/annex-1"], Budget(4_000))
        assert all(not set(general) & set(part.governing) for part in capped)


TEXT, LONG = {"type": "text", "text": "Es gilt das Folgende."}, {"type": "text", "text": "Es gilt das Folgende. " * 600}
POINT, TABLE, SECTION = {"type": "point", "number": "1", "text": "Eine Leiter ist fest."}, {"type": "table", "rows": [["Leiter", "2 m"]]}, {
    "type": "heading", "number": "1", "title": "Leitern", "children": [TEXT]}


@pytest.mark.parametrize("children, given, left_out", [
    ([TEXT, POINT, POINT], [0], []), ([TEXT, TEXT, TABLE, TABLE], [0, 1], []), ([TEXT, POINT, SECTION, SECTION], [0, 1], []),
    ([TEXT, TEXT, TEXT], [], []), ([TABLE, TABLE], [], []), ([POINT, POINT], [], []), ([], [], []),
    ([LONG, LONG, LONG], [], []),  # running text that is too long is no lead-in either
    ([TEXT, LONG, POINT, SECTION], [0, 2], [1]), ([LONG, TEXT, POINT], [1], [0]),  # a long one does not displace the others
])
def test_what_stands_before_the_first_item_section_or_table_governs_the_rest(children, given, left_out):
    node = {"id": "x", "type": "annex", "children": [{**c, "id": str(k)} for k, c in enumerate(children)]}
    assert lead_in(node) == ([str(k) for k in given], [str(k) for k in left_out])


def test_an_exception_to_a_divided_annex_reaches_every_part_of_it_and_no_other_target():
    legal = eu_nested()
    _, chunks = plan_chunks(legal, None, Budget(6_000))
    exceptions = {c.id: [e["elementId"] for e in envelope(legal, c)[0]["context"].get("incomingExceptions", [])] for c in chunks}
    for chunk in chunks:
        expected = ["doc/chp-2/art-4/para-1"] if chunk.kind == "provision_part" else []
        assert exceptions[chunk.id] == expected, chunk.id


def test_a_narrow_selection_stays_narrow_and_keeps_its_provision_as_target():
    _, chunks = plan_chunks(LEGAL, [ABS1])
    assert [(c.id, c.roots()) for c in chunks] == [(PAR1, [ABS1])]
    assert text_ids(chunks[0]) == [ABS1]
    _, both = plan_chunks(LEGAL, [ABS1, ABS2])
    assert [(c.id, c.roots()) for c in both] == [(PAR1, [ABS1, ABS2])]  # two Absätze of one §: one target


def test_the_input_budget_divides_a_target_like_the_answer_budget():
    scoped, chunks = plan_chunks(eu_nested(), None, Budget(output_tokens=10**6, input_tokens=400))
    assert all(c.estimate["inputTokens"] <= 400 or c.over_budget for c in chunks)
    assert len([c for c in chunks if c.kind == "provision_part"]) > 2
    assert source_coverage(scoped, chunks)["missing"] == []


def test_an_element_without_parts_over_the_budget_is_planned_whole_and_reported():
    scoped, chunks = plan_chunks(eu_nested(points=3), None, Budget(2_100))
    plan = describe(scoped, chunks, Budget(2_100))
    over = {o["targetId"] for o in plan["overBudget"]}
    assert over and all(c.estimate["outputTokens"] <= 2_100 for c in chunks if c.id not in over)
    assert all("no smaller structural part" in o["reason"] for o in plan["overBudget"])
    assert plan["sourceCoverage"]["missing"] == [] and plan["sourceCoverage"]["overlapping"] == []
    assert [p["targetId"] for p in plan["parts"]] == [c.id for c in chunks]


# ── selections ───────────────────────────────────────────────────────────────────────────────────────────────────────


def test_a_sample_packs_at_most_four_provisions_and_divides_a_large_one_like_a_whole_document():
    legal = eu_nested()
    scoped, _ = plan_chunks(legal, None, Budget(6_000))
    first = sample_groups(scoped, {}, {}, 2, seed=7, budget=Budget(6_000))
    again = sample_groups(scoped, {}, {}, 2, seed=7, budget=Budget(6_000))
    assert [c.id for c in first[0]] == [c.id for c in again[0]]  # reproducible
    chosen = ["doc/chp-1/art-1", "doc/chp-2/sec-1/art-2", "doc/chp-2/sec-1/art-3", "doc/chp-2/art-4", "doc/annex-1"]
    groups = selected_groups(scoped, {}, {}, chosen, Budget(6_000))[0]
    whole = [g for g in groups if g.kind == "selected_provisions"]
    assert [g.roots() for g in whole] == [chosen[:4]]  # four small provisions, one request
    parts = [g for g in groups if g.kind == "provision_part"]
    assert len(parts) > 2 and all(r.startswith("doc/annex-1") for g in parts for r in g.roots())
    assert source_coverage(scoped, groups, chosen)["missing"] == []


# ── bounded recovery ─────────────────────────────────────────────────────────────────────────────────────────────────


def cut(*rules):
    return replace(answer(*rules), stop_reason="max_tokens")


def test_a_replacement_that_is_cut_off_again_is_not_divided_again():
    client = SequenceClient(cut(model_rule()), cut(model_rule()), answer(model_rule("par-1-abs-2", ABS2, None)))
    result = extract_document(LEGAL, client=client, element_ids=[PAR1])
    assert len(client.calls) == 3  # one level: no fourth request
    entries = result.report["chunks"]
    assert [e["status"] for e in entries] == ["superseded", "partial", "completed"]
    assert entries[1]["recovery"] == {"status": "not_possible", "reason": "a replacement target is not divided again"}
    assert result.report["partial"] is True and result.generation["extractionStatus"]["complete"] is False
    assert result.report["sourceCoverage"]["processed"]["notProcessed"] == [ABS1]  # the text of the cut-off replacement


def test_the_recovery_of_a_run_is_capped(monkeypatch):
    monkeypatch.setattr("odos.llm.extraction.runner.MAX_RECOVERY_TARGETS", 1)
    client = SequenceClient(cut(model_rule()))
    result = extract_document(LEGAL, client=client, element_ids=[PAR1])
    assert len(client.calls) == 1
    entry = result.report["chunks"][0]
    assert entry["status"] == "partial" and "limit of 1 replacement targets" in entry["recovery"]["reason"]
    assert result.report["integration"]["recovery"]["notPossible"] == [{"targetId": PAR1, "reason": entry["recovery"]["reason"]}]


def test_a_request_that_does_not_fit_the_context_window_is_divided_once():
    client = SequenceClient(BedrockContextLimitError("too long"), answer(model_rule()), answer(model_rule("par-1-abs-2", ABS2, None)))
    result = extract_document(LEGAL, client=client, element_ids=[PAR1])
    entries = result.report["chunks"]
    assert [e["status"] for e in entries] == ["superseded", "completed", "completed"]
    assert result.report["integration"]["recovery"]["parts"][0]["reason"] == "BedrockContextLimitError"
    assert entries[0]["errorType"] == "BedrockContextLimitError"  # the failed request stays in the report
    assert result.report["integration"]["failedChunks"] == []  # replaced, not failed
    assert result.generation["extractionStatus"]["complete"] is True


def test_a_target_divides_along_its_structure_into_disjoint_parts_or_not_at_all():
    scoped, (chunk,) = plan_chunks(LEGAL, [PAR1])
    first, second = split_target(scoped, chunk, Budget(16_000))
    assert (first.roots(), first.exclude, second.roots()) == ([PAR1], [ABS2], [ABS2])
    _, (leaf,) = plan_chunks(LEGAL, [ABS1])
    assert split_target(scoped, leaf, Budget(16_000)) == []


def test_a_cut_off_answer_keeps_the_declarations_before_the_cut_for_the_records_it_keeps():
    body = json.loads(answer(model_rule(), model_rule("par-1-abs-1-b")).text)
    text = json.dumps(body, ensure_ascii=False)
    broken = text[: text.index('"par-1-abs-1-b"') + 20]  # cut inside the second record
    response = replace(answer(), text=broken, stop_reason="max_tokens")
    result = extract_document(LEGAL, client=SequenceClient(response), element_ids=[ABS1], accept_partial=True)
    entry = result.report["chunks"][0]
    assert entry["status"] == "partial" and entry["response"] == "truncated"
    assert entry["report"]["rounds"][0]["recoveredDeclarations"] == ["entities", "facts"]
    assert [r["id"] for r in result.rules] == ["par-1-abs-1"]
    assert "building" in result.header["entities"] and "building.distance_to_boundary" in result.header["facts"]


# ── the stored plan ──────────────────────────────────────────────────────────────────────────────────────────────────


def test_a_recovered_run_is_reprocessed_from_its_stored_plan_with_the_same_parts_and_rules():
    client = SequenceClient(cut(model_rule()), answer(model_rule()), answer(model_rule("par-1-abs-2", ABS2, None)))
    result = extract_document(LEGAL, client=client, element_ids=[PAR1])
    report = json.loads(json.dumps(result.report))
    again = reprocess(copy.deepcopy(report), copy.deepcopy(LEGAL), result.generation)
    assert [c["targetId"] for c in again.report["chunks"]] == [c["targetId"] for c in report["chunks"]]
    assert again.rules == result.rules and again.generation["reprocessing"]["modelCalls"] == 0
    assert report["plan"]["budget"]["outputTokens"] == 16_000


def test_a_run_stored_without_its_plan_is_not_reprocessed():
    result = extract_document(LEGAL, client=SequenceClient(answer(model_rule())), element_ids=[ABS1])
    report = json.loads(json.dumps(result.report))
    report.pop("plan")
    with pytest.raises(StoredRunMismatch, match="no execution plan"):
        reprocess(report, LEGAL, result.generation)


# ── the preview ──────────────────────────────────────────────────────────────────────────────────────────────────────


def test_the_preview_names_the_plan_and_the_worst_case_with_recovery():
    config = BedrockConfig()
    with patch.object(rx, "load_bedrock_env"), patch.object(rx.BedrockConfig, "from_env", return_value=config):
        preview = rx.preview_request(document(), rx.RuleExtractionRequest(maxModelCalls=3))
    assert preview["plan"]["budget"]["outputTokens"] == config.max_tokens // 2
    assert preview["recovery"] == {"maximumTargets": 8, "maximumModelCalls": 24, "maximumOutputTokens": 24 * config.max_tokens}
    assert preview["worstCaseModelCalls"] == preview["maximumModelCalls"] + 24
    assert preview["worstCaseOutputTokens"] == preview["worstCaseModelCalls"] * config.max_tokens
    assert all(d["estimatedOutputTokens"] <= preview["plan"]["budget"]["outputTokens"] for d in preview["details"])
