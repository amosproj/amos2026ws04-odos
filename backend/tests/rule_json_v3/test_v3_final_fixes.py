"""The defects the targeted benchmark of 2026-12-04 left open, reproduced on invented records and documents (no benchmark
document, rule or expected outcome is used; the archived answers are replayed separately, outside the test suite).

Covered: a correction that reads restrictive permission wording ("nur zulässig, wenn") as a plain permission; a correction
that moves a rule to a newly invented object type no other declaration reaches; the degree sign as an angular unit; a
derogation whose own wording names objects its target never covers; a normative clause of a cited sentence that no rule
holds; EU annexes (and the annexes of other document types) in the provision picker and as context of a provision that
cites them, also when an annex is too long to be given in full; and the approved export, which a scope of another part of
the document (governing no exported rule) must not block."""

from __future__ import annotations

import copy
import json

import pytest

from odos.llm.bedrock import BedrockConfig
from odos.llm.extraction.request_context import prepare_chunk
from odos.llm.chunking.chunk_planner import Index, selectable_units
from odos.llm.chunking.selection import selected_groups
from odos.llm.extraction import correction
from odos.rule_json import units
from odos.rule_json import review as review3
from odos.rule_json.fidelity import modal_readings, norm
from odos.rule_json.model import parent_map
from odos.rule_json.validate import validate

from .test_v3_post_benchmark import FAITHFUL, GH, GREEN, MANUAL, REVIEW, ROOF, SCOPE, cmp, replaced, ruleset, with_rule


# ── 1. correction safety: restrictive permission wording ──────────────────────────────────────────────────────────────
@pytest.mark.parametrize("words, language", [
    ("ist nur zulässig, wenn", "de"), ("sind nur gestattet, sofern", "de"), ("ist erlaubt nur", "de"),
    ("is permitted only if", "en"), ("are allowed only where", "en"),
])
def test_restrictive_permission_wording_carries_a_duty_or_a_prohibition_never_a_plain_permission(words, language):
    assert modal_readings(norm(words), language) == {"must", "must_not"}


@pytest.mark.parametrize("words, language, carried", [("darf", "de", {"may"}), ("ist zulässig", "de", {"may"}), ("may", "en", {"may"})])
def test_plain_permission_wording_still_reads_as_a_permission(words, language, carried):
    assert modal_readings(norm(words), language) == carried


KIOSK = {"id": "r-5-2", "type": "requirement", "modality": "must", "subject": "kiosk", "src": ["doc/par-5/abs-2"],
         "text": "Ein Ausschank im Kiosk ist nur zulässig, wenn ein Handwaschbecken vorhanden ist.",
         "reading": {"modal": "ist nur zulässig, wenn", "conditions": ["wenn ein Handwaschbecken vorhanden ist"]},
         "when": {"fact": "kiosk.ausschank"}, "require": {"fact": "kiosk.handwaschbecken"}}
KIOSK_FACTS = {"kiosk.ausschank": {"label": "Ausschank", "type": "boolean"}, "kiosk.handwaschbecken": {"label": "Handwaschbecken", "type": "boolean"}}


def test_a_correction_that_turns_nur_zulaessig_wenn_into_a_permission_is_rejected_even_when_a_problem_names_the_modality():
    permission = {**copy.deepcopy(KIOSK), "modality": "may"}
    reason = correction.regression(KIOSK, permission, {"modality_wording"}, {}, KIOSK_FACTS)
    assert reason and "cannot carry" in reason and "must or must_not" in reason


def test_a_correction_that_keeps_the_restrictive_reading_or_quotes_a_real_permission_passes():
    assert correction.regression(KIOSK, copy.deepcopy(KIOSK), {"modality_wording"}, {}, KIOSK_FACTS) is None
    requoted = {**copy.deepcopy(KIOSK), "modality": "may", "reading": {**KIOSK["reading"], "modal": "darf"}}
    assert correction.regression(KIOSK, requoted, {"modality_wording"}, {}, KIOSK_FACTS) is None


# ── 1. correction safety: a subject moved to an unreachable object type ───────────────────────────────────────────────
ENTITIES = {"kiosk": {"label": "Kiosk"}, "imbisswagen": {"label": "Imbisswagen"}, "theke": {"label": "Theke"}}
FACTS = {**KIOSK_FACTS, "kiosk.theken": {"label": "Theken", "type": "relation", "items": "theke"},
         "imbisswagen.ausschank": {"label": "Ausschank", "type": "boolean"}}
SCOPES = [{"id": "s-1", "governs": "document", "subject": "kiosk", "src": ["doc/par-1/abs-1"]}]


@pytest.mark.parametrize("subject, added", [
    ("kiosk_oder_imbisswagen", {"kiosk_oder_imbisswagen": {"label": "Kiosk oder Imbisswagen"}}),   # invented union
    ("verkaufsstelle", {"verkaufsstelle": {"label": "Verkaufsstelle"}}),                            # invented, unrelated
])
def test_a_correction_that_moves_a_rule_to_a_new_unlinked_object_type_is_rejected(subject, added):
    after = {**copy.deepcopy(KIOSK), "subject": subject}
    reason = correction.subject_change(KIOSK, after, ENTITIES, {**ENTITIES, **added}, FACTS, SCOPES)
    assert reason and f"from kiosk to {subject}" in reason and "would no longer apply to kiosk" in reason


def test_a_correction_that_moves_a_rule_to_a_sibling_object_type_is_rejected():
    """Since the prompt-15 benchmark: "Arbeitsraum" moved to "Raum" (both kinds of "Arbeitsstätte") left the rooms the
    rule was written for. A move to a declared type that is neither a kind of the original nor one of its kinds is
    rejected, also when the correction declares the sibling itself."""
    entities = {**ENTITIES, "statte": {"label": "Stätte"}, "arbeitsraum": {"label": "Arbeitsraum", "is": "statte"}}
    room = {**copy.deepcopy(KIOSK), "subject": "arbeitsraum", "require": {"fact": "arbeitsraum.tageslicht"}}
    sibling = {**copy.deepcopy(room), "subject": "raum", "require": {"fact": "raum.tageslicht"}}
    for before, added in ((entities, {"raum": {"label": "Raum", "is": "statte"}}), ({**entities, "raum": {"label": "Raum", "is": "statte"}}, {})):
        reason = correction.subject_change(room, sibling, before, {**before, **added}, FACTS, SCOPES)
        assert reason and "from arbeitsraum to raum" in reason
    assert correction.subject_change(KIOSK, {**copy.deepcopy(KIOSK), "subject": "imbisswagen"}, ENTITIES, ENTITIES, FACTS, SCOPES)


@pytest.mark.parametrize("subject, added", [
    ("strandkiosk", {"strandkiosk": {"label": "Strandkiosk", "is": "kiosk"}}),  # a subtype of a declared type
    ("theke", {}),                                                             # the items of a declared relation
])
def test_a_correction_may_move_a_rule_to_an_object_type_the_rule_set_reaches(subject, added):
    after = {**copy.deepcopy(KIOSK), "subject": subject}
    assert correction.subject_change(KIOSK, after, ENTITIES, {**ENTITIES, **added}, FACTS, SCOPES) is None


def test_a_correction_may_align_the_subject_with_the_object_whose_facts_the_rule_already_reads():
    reads = {**copy.deepcopy(KIOSK), "subject": "theke", "require": {"fact": "pruefung.bestanden"}}
    after = {**copy.deepcopy(reads), "subject": "pruefung"}
    entities = {**ENTITIES, "pruefung": {"label": "Prüfung"}}
    assert correction.subject_change(reads, after, ENTITIES, entities, FACTS, SCOPES) is None


def test_an_undeclared_subject_is_rejected():
    after = {**copy.deepcopy(KIOSK), "subject": "bude"}
    assert "undeclared object type bude" in correction.subject_change(KIOSK, after, ENTITIES, ENTITIES, FACTS, SCOPES)


# ── 3. angular units ──────────────────────────────────────────────────────────────────────────────────────────────────
@pytest.mark.parametrize("sign", ["°", "º", "deg"])
def test_the_degree_sign_is_an_angle(sign):
    assert units.parse(sign).dim == units.parse("deg").dim and units.parse(sign).factor == units.parse("deg").factor


def test_a_roof_pitch_in_degrees_validates_and_compares_with_its_declared_unit():
    rs = ruleset([replaced(ROOF, require={"op": "and", "args": [cmp(">=", "gartenhaus.dachneigung", 15, "°"),
                                                                  {"fact": "gartenhaus.hat_regenrinne"}]}), *FAITHFUL[1:]])
    codes = {f["code"] for f in validate(rs, GH).findings if f["category"] == "invalid_logic"}
    assert not {c for c in codes if "unit" in c}, codes


# ── 3. a derogation that its target never reaches, detected from its wording ──────────────────────────────────────────
def _with_text(legal: dict, element: str, text: str) -> dict:
    out = copy.deepcopy(legal)
    stack = list(out["structure"])
    while stack:
        n = stack.pop()
        if n.get("id") == element:
            n["text"] = text
        stack += n.get("children") or []
    return out


def test_a_derogation_whose_wording_names_objects_below_the_targets_threshold_is_reported():
    legal = _with_text(GH, "doc/art-2/para-3", "Abweichend von Absatz 1 genügt bei Gartenhäusern mit einer Grundfläche von nicht "
                                               "mehr als 20 m² und einem begrünten Dach eine Dachneigung von mindestens 5 Grad.")
    findings = [f for f in validate(ruleset(), legal).findings if f["code"] == "derogation_never_applies"]
    assert len(findings) == 1 and findings[0]["rule"] == GREEN["id"] and findings[0]["category"] == "potential_issue"
    assert "nicht mehr als 20 m" in findings[0]["message"] and findings[0]["path"] == "/target"


def test_a_derogation_whose_wording_stays_within_its_targets_threshold_is_not_reported():
    legal = _with_text(GH, "doc/art-2/para-3", "Abweichend von Absatz 1 genügt bei Gartenhäusern mit einer Grundfläche von mehr "
                                               "als 20 m² und einem begrünten Dach eine Dachneigung von mindestens 5 Grad.")
    assert not [f for f in validate(ruleset(), legal).findings if f["code"] == "derogation_never_applies"]


# ── 3. missing requirements stay visible: a normative clause no rule holds ────────────────────────────────────────────
SENTENCE = "doc/art-4/para-2/s1"


def _manual_sentence(second: str) -> dict:
    text = "Den Gartenhäusern ist eine Aufbauanleitung beizufügen; " + second
    legal = _with_text(GH, "doc/art-4/para-2", text)
    legal["sentences"] = [{"id": SENTENCE, "ranges": [{"elementId": "doc/art-4/para-2", "start": 0, "end": len(text)}]}]
    return legal


def _cited(rule: dict) -> dict:
    return {**copy.deepcopy(rule), "src": [{"element": "doc/art-4/para-2", "sentence": SENTENCE, "role": "primary"}]}


def test_a_normative_clause_after_a_semicolon_that_no_rule_holds_is_a_coverage_finding():
    legal = _manual_sentence("Gartenhäuser mit Feuerstätte dürfen nur mit einem Funkenschutzgitter aufgestellt werden.")
    findings = [f for f in validate(ruleset(with_rule(_cited(MANUAL))), legal).findings if f["code"] == "clause_not_in_logic"]
    assert len(findings) == 1 and findings[0]["category"] == "potential_issue" and "Funkenschutzgitter" in findings[0]["message"]


def test_a_normative_clause_that_a_rule_holds_is_not_reported_and_a_review_note_does_not_count_as_holding_it():
    legal = _manual_sentence("Gartenhäuser mit Feuerstätte dürfen nur mit einem Funkenschutzgitter aufgestellt werden.")
    noted = {**_cited(MANUAL), "review": {**REVIEW, "notes": ["Feuerstätte dürfen nur mit einem Funkenschutzgitter aufgestellt"]}}
    assert [f for f in validate(ruleset(with_rule(noted)), legal).findings if f["code"] == "clause_not_in_logic"]
    spark = {"id": "r-4-3", "type": "requirement", "modality": "must", "subject": "gartenhaus", "src": _cited(MANUAL)["src"],
             "text": "Gartenhäuser mit Feuerstätte dürfen nur mit einem Funkenschutzgitter aufgestellt werden.",
             "when": {"fact": "gartenhaus.hat_fenster"}, "require": {"fact": "gartenhaus.hat_rauchmelder"}, "review": dict(REVIEW)}
    assert not [f for f in validate(ruleset([*with_rule(_cited(MANUAL)), spark]), legal).findings if f["code"] == "clause_not_in_logic"]


def test_a_clause_without_a_modal_word_is_not_reported():
    legal = _manual_sentence("die Anleitung ist in deutscher Sprache abgefasst.")
    assert not [f for f in validate(ruleset(with_rule(_cited(MANUAL))), legal).findings if f["code"] == "clause_not_in_logic"]


# ── 4. annexes in the provision picker and as context ─────────────────────────────────────────────────────────────────
def _eu(annex_children=None) -> dict:
    return {
        "schemaVersion": "2.0", "id": "demo-eu-annex", "title": "Erfundene Verordnung über Wetterstationen", "documentType": "eu_regulation",
        "legalSystem": "eu", "language": "de", "structure": [
            {"id": "doc/art-1", "type": "article", "number": "1", "title": "Gegenstand", "children": [
                {"id": "doc/art-1/para-1", "type": "paragraph", "number": "1", "text": "Diese Verordnung gilt für Wetterstationen."}]},
            {"id": "doc/art-4", "type": "article", "number": "4", "title": "Pflichten", "children": [
                {"id": "doc/art-4/para-1", "type": "paragraph", "number": "1",
                 "text": "Hersteller stellen sicher, dass jede Wetterstation die Anforderungen nach Anhang II erfüllt."}]},
            {"id": "doc/annex-1", "type": "annex", "number": "I", "title": "MESSBEREICHE", "children": [
                {"id": "doc/annex-1/txt-1", "type": "text", "text": "Die Temperatur wird von -40 °C bis 60 °C gemessen."}]},
            {"id": "doc/annex-2", "type": "annex", "number": "II", "title": "ANFORDERUNGEN", "children": annex_children or [
                {"id": "doc/annex-2/part-a", "type": "part", "number": "A", "children": [
                    {"id": "doc/annex-2/part-a/txt-1", "type": "text", "text": "Das Gehäuse ist wetterfest."}]}]},
        ]}


def _german() -> dict:
    return {"schemaVersion": "2.0", "id": "demo-de-anlage", "title": "Erfundene Stegverordnung", "documentType": "de_legislation",
            "legalSystem": "de", "language": "de", "structure": [
                {"id": "doc/par-1", "type": "section", "number": "1", "title": "Geltung", "children": [
                    {"id": "doc/par-1/abs-1", "type": "subsection", "number": "1", "text": "Diese Verordnung gilt für Stege."}]},
                {"id": "doc/anlage-1", "type": "annex", "number": "1", "title": "Anlage 1 Mindestbreiten", "children": [
                    {"id": "doc/anlage-1/txt-1", "type": "text", "text": "Stege sind mindestens 1,2 m breit."}]}]}


def _standard() -> dict:
    return {"schemaVersion": "2.0", "id": "fts-9902", "title": "Fiktive Spezifikation 9902", "documentType": "technical_standard", "language": "de",
            "structure": [
                {"id": "doc/c-1", "type": "clause", "number": "1", "title": "Anwendungsbereich", "text": "Gilt für erfundene Rampen."},
                {"id": "doc/c-4", "type": "clause", "number": "4", "title": "Anforderungen", "text": "Rampen sind rutschfest."},
                {"id": "doc/annex-a", "type": "standard_annex", "number": "A", "title": "Prüfverfahren", "children": [
                    {"id": "doc/annex-a/txt-1", "type": "text", "text": "Die Rutschfestigkeit wird nach Verfahren A geprüft."}]}]}


@pytest.mark.parametrize("legal, expected", [
    (_eu(), ["doc/art-1", "doc/art-4", "doc/annex-1", "doc/annex-2"]),
    (_german(), ["doc/par-1", "doc/anlage-1"]),
    (_standard(), ["doc/c-1", "doc/c-4", "doc/annex-a"]),
], ids=["eu", "german", "standard"])
def test_annexes_can_be_selected_as_provisions_in_every_document_type(legal, expected):
    assert [c.id for c in selectable_units(Index(legal))] == expected


def test_an_annex_part_is_not_offered_apart_from_its_annex():
    assert "doc/annex-2/part-a" not in [c.id for c in selectable_units(Index(_eu()))]


def _body(legal: dict, element_ids: list[str]):
    """The request of the provisions as the browser selects them (`articleIds`: one group of up to four)."""
    chunks = selected_groups(legal, {}, {}, element_ids)[0]
    assert len(chunks) == 1
    request, findings = prepare_chunk(legal, chunks[0], BedrockConfig())
    return json.loads(request.user.split("\n", 1)[1]), findings


def test_a_cited_annex_that_is_not_selected_is_supporting_context_not_a_target():
    body, findings = _body(_eu(), ["doc/art-4"])
    context = {c["elementId"]: c for c in body["context"]["referencedProvisions"]}
    assert "doc/annex-2" in context and not context["doc/annex-2"].get("outline")
    assert "Das Gehäuse ist wetterfest." in json.dumps(context["doc/annex-2"]["document"], ensure_ascii=False)
    assert "doc/annex-2" not in json.dumps(body.get("target") or body.get("document") or {}, ensure_ascii=False)
    assert any(f.get("elementId") == "doc/annex-2" and f.get("status") == "included" for f in findings)


def test_a_selected_annex_is_an_extraction_target_and_not_given_again_as_context():
    body, findings = _body(_eu(), ["doc/art-4", "doc/annex-2"])
    assert "doc/annex-2" not in [c["elementId"] for c in body["context"]["referencedProvisions"]]
    assert any(f.get("elementId") == "doc/annex-2" and f.get("status") == "in_target" for f in findings)


def test_a_cited_annex_too_long_for_the_context_is_given_as_an_outline_and_reported():
    long = [{"id": f"doc/annex-2/sec-{i}", "type": "section", "number": str(i), "title": f"Abschnitt {i}", "children": [
        {"id": f"doc/annex-2/sec-{i}/txt-{j}", "type": "text", "text": " ".join(["Die Messung ist rückführbar dokumentiert."] * 30)}
        for j in range(8)]} for i in range(1, 25)]
    body, findings = _body(_eu(long), ["doc/art-4"])
    item = next(c for c in body["context"]["referencedProvisions"] if c["elementId"] == "doc/annex-2")
    assert item["outline"] is True and item["document"]["outline"] is True and item["document"]["sentences"] == []
    assert "Abschnitt 24" in json.dumps(item["document"], ensure_ascii=False)
    assert any(f.get("elementId") == "doc/annex-2" and f.get("status") == "outline" for f in findings)


# ── 2. the approved export and scopes of other parts of the document ──────────────────────────────────────────────────
def _with_heated_article() -> dict:
    legal = copy.deepcopy(GH)
    legal["structure"].append({"id": "doc/art-5", "type": "article", "number": "5", "title": "Anwendungsbereich dieses Artikels", "children": [
        {"id": "doc/art-5/para-1", "type": "paragraph", "number": "1", "text": "Dieser Artikel gilt für Gartenhäuser mit Rauchmelder."},
        {"id": "doc/art-5/para-2", "type": "paragraph", "number": "2", "text": "Gartenhäuser mit Rauchmelder müssen ein Fenster haben."}]})
    return legal


PART_SCOPE = {"id": "s-5", "governs": "doc/art-5", "subject": "gartenhaus", "src": ["doc/art-5/para-1"], "when": {"fact": "gartenhaus.hat_rauchmelder"}}
SMOKE = {"id": "r-5-2", "type": "requirement", "modality": "must", "subject": "gartenhaus", "text": "Fenster", "src": ["doc/art-5/para-2"],
         "require": {"fact": "gartenhaus.hat_fenster"}, "review": dict(REVIEW)}


def _export(rules, scopes, accepted_ids):
    legal = _with_heated_article()
    rs = ruleset(rules, scopes)
    accepted = {r["id"]: copy.deepcopy(r) for r in rs["rules"] if r["id"] in accepted_ids}
    return review3.export(rs, accepted, set(), parent_map(legal), legal)


def test_a_scope_of_another_part_with_no_exported_rule_does_not_block_the_export():
    out = _export([*FAITHFUL, SMOKE], [SCOPE, PART_SCOPE], {MANUAL["id"]})["ruleset"]
    assert [r["id"] for r in out["rules"]] == [MANUAL["id"]] and [s["id"] for s in out["scopes"]] == ["s-1"]


def test_an_exported_rule_of_that_part_carries_its_scope():
    out = _export([*FAITHFUL, SMOKE], [SCOPE, PART_SCOPE], {SMOKE["id"]})["ruleset"]
    assert {s["id"] for s in out["scopes"]} == {"s-1", "s-5"}


def test_an_applicability_provision_that_no_scope_cites_still_blocks_the_export():
    with pytest.raises(review3.Incomplete) as blocked:
        _export([*FAITHFUL, SMOKE], [SCOPE], {MANUAL["id"]})
    assert any("scope_missing" in issue and "doc/art-5" in issue for p in blocked.value.problems for issue in p["issues"])


# ── 4. annex citations in national law and in a technical standard ────────────────────────────────────────────────────
def _german_citing(text: str, annexes: int = 1) -> dict:
    legal = _german()
    legal["structure"][0]["children"].append({"id": "doc/par-1/abs-2", "type": "subsection", "number": "2", "text": text})
    if annexes == 2:
        legal["structure"].append({"id": "doc/anlage-2", "type": "annex", "number": "2", "title": "Anlage 2 Geländer", "children": [
            {"id": "doc/anlage-2/nr-1", "type": "point", "number": "1", "text": "Geländer sind 1,0 m hoch."}]})
    return legal


@pytest.mark.parametrize("text, annexes, expected", [
    ("Stege müssen den Breiten der Anlage 1 entsprechen.", 1, "doc/anlage-1"),
    ("Geländer müssen der Anlage 2 Nummer 1 entsprechen.", 2, "doc/anlage-2/nr-1"),
    ("Es gelten die Anforderungen des Anhangs.", 1, "doc/anlage-1"),
], ids=["anlage-n", "anlage-n-nummer", "single-anhang"])
def test_a_german_law_supplies_the_annex_it_cites_as_context(text, annexes, expected):
    body, findings = _body(_german_citing(text, annexes), ["doc/par-1"])
    assert expected in [c["elementId"] for c in body["context"]["referencedProvisions"]]
    assert any(f.get("elementId") == expected and f.get("status") == "included" for f in findings)


def test_anlage_as_a_facility_is_no_citation_and_an_ambiguous_anhang_is_reported():
    body, findings = _body(_german_citing("Bauliche Anlagen und jede Anlage am Ufer sind zu sichern."), ["doc/par-1"])
    assert body["context"]["referencedProvisions"] == [] and not [f for f in findings if "Anlage" in str(f.get("citation"))]
    _, findings = _body(_german_citing("Es gelten die Anforderungen des Anhangs.", annexes=2), ["doc/par-1"])
    assert any(f.get("reason") == "Referenced annex is missing or ambiguous" for f in findings)


def test_a_standard_supplies_the_annex_its_parser_resolved_as_context():
    legal = _standard()
    legal["structure"][1]["text"] = "Rampen sind rutschfest; die Prüfung erfolgt nach Anhang A."
    legal["crossReferences"] = [{"id": "xref-1", "sourceElementId": "doc/c-4", "targetElementId": "doc/annex-a", "text": "Anhang A",
                                 "status": "resolved", "start": 41, "end": 49}]
    body, findings = _body(legal, ["doc/c-4"])
    assert "doc/annex-a" in [c["elementId"] for c in body["context"]["referencedProvisions"]]
    body, findings = _body(legal, ["doc/c-4", "doc/annex-a"])
    assert "doc/annex-a" not in [c["elementId"] for c in body["context"]["referencedProvisions"]]
