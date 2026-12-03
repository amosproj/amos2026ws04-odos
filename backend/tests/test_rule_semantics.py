"""Shared rule semantics and source-grounded checks for every document type: requirement lists, prohibition polarity,
exception effects, recommendations, values against cited text and table rows (with unit conversion), and duplicate
requirements from different sources. The technical-standard content is invented; its figures are fictional."""

import copy

import pytest

from odos.llm.rule_checks import FLAG_PREFIX, check_rule, check_rule_set
from odos.llm.rule_extraction import rule_schema, rule_validator
from odos.llm.source_checks import SourceText, check_sources, check_values
from odos.llm.units import same_quantity

TABLE = "doc/annex-a/tab-1"
CLAUSE = "doc/c-5/c-5_1"
STANDARD = {
    "schemaVersion": "2.0", "id": "fts-9902", "title": "Fiktive Prüfspezifikation 9902", "documentType": "technical_standard",
    "language": "de", "structure": [
        {"id": "doc/c-4", "type": "clause", "number": "4", "title": "Allgemeines", "children": [
            {"id": "doc/c-4/c-4_1", "type": "clause", "number": "4.1", "text": "Ein Laufsteg sollte eine Kennzeichnung tragen."},
            {"id": "doc/c-4/c-4_2", "type": "clause", "number": "4.2", "text": "Ein Laufsteg muss eine Kennzeichnung tragen."}]},
        {"id": "doc/c-5", "type": "clause", "number": "5", "title": "Breite", "children": [
            {"id": CLAUSE, "type": "clause", "number": "5.1", "text": "Die lichte Breite muss mindestens den Wert nach Tabelle A.1 erreichen."},
            {"id": "doc/c-5/c-5_2", "type": "clause", "number": "5.2", "text": "Ein Geländer ist 1300 mm hoch."}]},
        {"id": "doc/annex-a", "type": "annex", "number": "A", "classification": "normative", "children": [
            {"id": TABLE, "type": "table", "rows": [["Klasse", "Beschreibung", "Mindestbreite w [mm]"],
                                                   ["K1", "geringe Nutzung", "870"], ["K2", "mittlere Nutzung", "1 030"],
                                                   ["K3", "hohe Nutzung", "1190"]]}]},
    ]}


def width_rule(value=1030, unit="mm", usage_class="K2", cite=(CLAUSE, TABLE), rule_id="r-5-1"):
    return {
        "schemaVersion": "2.0", "id": rule_id,
        "source": {"documentId": "fts-9902", "citation": "5.1", "elements": [{"elementId": e, "role": "primary"} for e in cite]},
        "classification": {"type": "obligation", "summary": "Mindestbreite je Klasse."},
        "applicability": {"targets": [{"entity": "Laufsteg"}], "conditions": {
            "kind": "comparison", "fact": "walkway.usage_class", "operator": "==", "value": usage_class, "valueType": "string"}},
        "requirements": [{"kind": "numeric", "fact": "walkway.clear_width", "operator": ">=", "value": value, "unit": unit}],
        "review": {"status": "draft"}}


def flags(rules, document=STANDARD):
    return check_sources(rules, SourceText.of(document), document)


# ── schema: one universal Rule JSON, additive ─────────────────────────────────────────────────────────────────────────

def test_recommendation_is_an_additive_type_and_the_schema_states_the_semantics():
    defs = rule_schema()["$defs"]
    assert defs["Classification"]["properties"]["type"]["enum"][-1] == "recommendation"
    assert "logical AND" in defs["Rule"]["properties"]["requirements"]["description"]
    assert "replaces the rule's requirement on the same fact" in defs["Exception"]["properties"]["effect"]["description"]
    rule = width_rule()
    for kind in ("obligation", "prohibition", "permission", "recommendation"):  # existing types stay valid
        rule["classification"]["type"] = kind
        assert not list(rule_validator().iter_errors(rule)), kind


# ── values against the cited source ───────────────────────────────────────────────────────────────────────────────────

def test_a_table_value_must_stand_in_the_row_the_condition_selects():
    assert flags([width_rule()]) == {}
    assert flags([width_rule(1.03, "m")]) == {}  # an equivalent unit
    [wrong] = flags([width_rule(1300)])["r-5-1"]
    assert "1300 mm is not stated in the cited source" in wrong  # 1300 mm stands in 5.2, which this record does not cite
    [row] = flags([width_rule(870)])["r-5-1"]
    assert "only in row 'K1'" in row and "k2" in row
    assert "not stated" in flags([width_rule(1030, "cm")])["r-5-1"][0]  # the wrong unit is not the same quantity


def test_a_value_elsewhere_in_the_document_or_in_the_summary_is_no_evidence():
    rule = width_rule(1300, cite=(CLAUSE,))
    rule["classification"]["summary"] = "Die Mindestbreite beträgt 1300 mm."
    assert any("1300 mm is not stated in the cited source" in f for f in check_values([rule], STANDARD)["r-5-1"])


def test_a_calculated_result_is_not_checked_but_its_constants_are():
    rule = width_rule()
    rule["requirements"] = [{"kind": "formula", "fact": "walkway.clear_width", "operator": ">=", "unit": "mm", "expression": {
        "kind": "operation", "operator": "max", "operands": [{"kind": "fact", "name": "walkway.base_width", "unit": "mm"},
                                                             {"kind": "literal", "value": 1030, "unit": "mm"}]}}]
    assert check_values([rule], STANDARD) == {}
    rule["requirements"][0]["expression"]["operands"][1]["value"] = 999
    assert "999 mm is not stated" in check_values([rule], STANDARD)["r-5-1"][0]


def test_an_unresolvable_row_is_not_guessed():
    rule = width_rule(usage_class="mittel")  # no cell names the class: the row cannot be checked, the value is in the table
    assert check_values([rule], STANDARD) == {}


GERMAN = {"id": "demo-law", "documentType": "de_legislation", "legalSystem": "de", "language": "de", "structure": [
    {"id": "doc/par-1", "type": "section", "children": [
        {"id": "doc/par-1/abs-1", "type": "subsection", "text": "Garagen dürfen nicht mehr als 10 000 m³ umbauten Raum und mindestens 2,5 m Abstand haben."}]}]}


@pytest.mark.parametrize(("value", "unit", "ok"), [(2.5, "m", True), (2500, "mm", True), (3, "m", False), (10, "m3", False), (10000, "m3", True)])
def test_german_law_values_are_checked_with_units_and_spaced_thousands(value, unit, ok):
    rule = width_rule(value, unit, cite=("doc/par-1/abs-1",))
    assert (check_values([rule], GERMAN) == {}) is ok


def test_unit_conversion_is_exact_and_never_across_dimensions():
    assert same_quantity(1.03, "m", 1030, "mm") and same_quantity(40, "%", 0.4, "1")
    assert not same_quantity(3, "m", 3, "s") and not same_quantity(5, "lx", 5, "dB") and same_quantity(5, "lx", 5, None)


# ── modality: recommendations, prohibitions ───────────────────────────────────────────────────────────────────────────

def marking_rule(kind, element):
    return {"schemaVersion": "2.0", "id": f"r-{kind}", "classification": {"type": kind, "summary": "Kennzeichnung."},
            "source": {"documentId": "x", "elements": [{"elementId": element, "role": "primary"}]},
            "requirements": [{"kind": "boolean", "fact": "walkway.marking_present", "value": True}], "review": {"status": "draft"}}


def test_a_technical_standard_recommendation_is_not_an_obligation():
    assert flags([marking_rule("recommendation", "doc/c-4/c-4_1"), marking_rule("obligation", "doc/c-4/c-4_2")]) == {}
    [wrong] = flags([marking_rule("obligation", "doc/c-4/c-4_1")])["r-obligation"]
    assert "wording is a recommendation" in wrong and "no non-compliance" in wrong
    assert "wording is binding" in flags([marking_rule("recommendation", "doc/c-4/c-4_2")])["r-recommendation"][0]


@pytest.mark.parametrize("document", [GERMAN, {**GERMAN, "documentType": "eu_regulation", "legalSystem": "eu"}], ids=["german", "eu"])
def test_german_and_eu_documents_have_no_recommendations(document):
    def modality(kind):  # the cited sentence's thresholds are flagged as well: the record states none of them
        return [f for f in flags([marking_rule(kind, "doc/par-1/abs-1")], document).get(f"r-{kind}", []) if "recommendation" in f]
    [flag] = modality("recommendation")
    assert "German legislation, EU recitals" in flag
    assert modality("obligation") == []  # "soll" and "muss" stay binding


def test_a_prohibition_states_the_compliant_state():
    rule = marking_rule("prohibition", "doc/c-4/c-4_2")
    rule["requirements"] = [{"kind": "boolean", "fact": "access.vehicles_parked", "value": False}]
    assert check_rule(rule).flags == []
    rule["requirements"] = [{"kind": "boolean", "fact": "access.parking_prohibited", "value": True}]
    assert "names the prohibition" in check_rule(rule).flags[0]


# ── exceptions ────────────────────────────────────────────────────────────────────────────────────────────────────────

CONDITION = {"kind": "comparison", "fact": "walkway.is_temporary", "operator": "==", "value": True, "valueType": "boolean"}
NARROW = [{"kind": "numeric", "fact": "walkway.clear_width", "operator": ">=", "value": 870, "unit": "mm"}]


@pytest.mark.parametrize(("exception", "expected"), [
    ({"effect": "disapplies_rule", "condition": CONDITION}, None),
    ({"effect": "modifies_rule", "condition": CONDITION, "requirements": NARROW}, None),
    ({"effect": "adds_alternative", "condition": CONDITION, "requirements": NARROW}, None),
    ({"effect": "disapplies_rule"}, "has no condition"),
    ({"effect": "modifies_rule", "condition": CONDITION}, "states no requirements that apply instead"),
    ({"effect": "disapplies_rule", "condition": CONDITION, "requirements": NARROW}, "which this effect ignores"),
    # another fact: whether the rule's width still holds is open, so it is flagged; as an alternative it is clear
    ({"effect": "modifies_rule", "condition": CONDITION, "requirements": [{**NARROW[0], "fact": "walkway.handrail_height"}]},
     "it is unclear whether the rule's requirements still hold"),
    ({"effect": "adds_alternative", "condition": CONDITION, "requirements": [{**NARROW[0], "fact": "walkway.handrail_height"}]}, None),
])
def test_an_exception_fits_its_effect(exception, expected):
    rule = width_rule()
    rule["exceptions"] = [{"kind": "exception", "description": "Ausnahme.", **exception}]
    found = [f for f in check_rule(rule).flags if "operator" not in f]
    assert (found == []) if expected is None else (expected in found[0])



def test_records_written_before_the_semantics_keep_their_meaning_and_only_undecidable_ones_are_flagged():
    """Shapes of stored prompt-version-4 records (invented values): what the v7 semantics read as before stays unflagged;
    what they cannot decide is flagged, never reinterpreted."""
    def flags_of(kind, requirements, exceptions=()):
        rule = {**width_rule(), "classification": {"type": kind, "summary": "Bestand."}, "requirements": requirements,
                "exceptions": list(exceptions)}
        return check_rule(rule).flags
    # a list whose wording contains "oder" inside one requirement is still AND
    assert flags_of("obligation", [{"kind": "boolean", "fact": "dwelling.has_bath_or_shower", "value": True},
                                   {"kind": "boolean", "fact": "dwelling.has_toilet", "value": True}]) == []
    # "dürfen nur verwendet werden, wenn ..." stored as a compliant fact with value true
    assert flags_of("prohibition", [{"kind": "boolean", "fact": "building_material.at_least_normally_flammable", "value": True}]) == []
    assert flags_of("prohibition", [{"kind": "boolean", "fact": "opening_in_fire_wall.prohibited", "value": True}])
    # the old "applies in a changed form": replacing the value of a fact the rule constrains reads as before
    same_fact = {"kind": "alternative", "description": "Wartungsstege.", "condition": CONDITION, "effect": "modifies_rule",
                 "requirements": NARROW}
    other_fact = {**same_fact, "requirements": [{**NARROW[0], "fact": "walkway.handrail_height"}]}
    two = [*width_rule()["requirements"], {"kind": "boolean", "fact": "walkway.non_slip", "value": True}]
    assert [f for f in flags_of("obligation", two, [same_fact]) if "operator" not in f] == []
    assert "it is unclear whether the rule's requirements still hold" in flags_of("obligation", two, [other_fact])[0]


# ── duplicates from different sources ─────────────────────────────────────────────────────────────────────────────────

def test_the_same_requirement_from_a_clause_and_its_annex_is_flagged_not_merged():
    clause, annex = width_rule(cite=(CLAUSE,), rule_id="r-clause"), width_rule(1.03, "m", cite=(TABLE,), rule_id="r-annex")
    annex["classification"]["summary"] = "Anders formuliert."
    kept, duplicates, set_flags = check_rule_set([clause, annex])
    assert len(kept) == 2 and not duplicates
    assert "same logic as rule 'r-annex'" in set_flags["r-clause"][0] and "'r-clause'" in set_flags["r-annex"][0]


@pytest.mark.parametrize("change", [
    lambda r: r["applicability"]["conditions"].update(value="K3"),  # another condition
    lambda r: r["applicability"]["targets"][0].update(entity="Treppe"),  # another target
    lambda r: r.update(exceptions=[{"kind": "exception", "description": "x", "effect": "disapplies_rule", "condition": CONDITION}]),
    lambda r: r["requirements"][0].update(operator=">"),
])
def test_rules_that_differ_in_logic_are_not_duplicates(change):
    other = width_rule(cite=(TABLE,), rule_id="r-other")
    change(other)
    assert check_rule_set([width_rule(cite=(CLAUSE,)), other])[2] == {}


def test_rules_from_the_same_sentence_are_left_to_the_existing_checks():
    first, second = width_rule(rule_id="a"), copy.deepcopy(width_rule(rule_id="b"))
    second["classification"]["summary"] = "Andere Worte."
    assert not any(FLAG_PREFIX in f or "same logic" in f for f in check_rule_set([first, second])[2].get("a", []))


# ── end to end, with a mocked model: the checks reach the stored records of a chunked extraction ──────────────────────

def test_a_chunked_standard_extraction_flags_a_wrong_table_value_and_a_cross_chunk_duplicate(monkeypatch):
    from odos.llm.document_extraction import extract_document, plan_chunks
    from test_extraction_workflow import SequenceClient

    monkeypatch.setattr("odos.llm.document_extraction.MAX_PARALLEL_CHUNKS", 1)
    monkeypatch.delenv("ODOS_RULE_EXTRACTION_ARCHIVE_DIR", raising=False)
    targets = [c.id for c in plan_chunks(STANDARD)[1]]
    assert targets == ["doc/c-4", "doc/c-5", "doc/annex-a"]
    from_clause = width_rule(1300, cite=(CLAUSE, TABLE), rule_id="r-clause")  # the model misread 1 030 as 1300
    from_annex = width_rule(1.3, "m", cite=(TABLE,), rule_id="r-annex")  # the same logic again from the annex chunk
    answers = [{"rules": []}, {"rules": [from_clause]}, {"rules": [from_annex]}]
    result = extract_document(STANDARD, client=SequenceClient(*answers))
    by_id = {r["id"].removeprefix("fts-9902-"): r["review"].get("ambiguities", []) for r in result.rules}
    assert any("1300 mm is not stated in the cited source" in f for f in by_id["r-clause"])
    assert any("same logic as rule" in f for f in by_id["r-clause"]) and any("same logic as rule" in f for f in by_id["r-annex"])
    assert len(result.rules) == 2  # flagged for review, never merged or dropped
