"""Rule JSON 3.0 semantics with the isolated oracle: the 12 Annex B cases of the fictional test specification, 28
further cases, 25 invented German-law, EU and technical-standard cases, exact boundaries and truth tables.

Expected results come from the source texts (Annex B of the specification, the invented provisions), never from a
run of the oracle. The rule sets are handwritten (`review.origin` is not "llm")."""

from __future__ import annotations

import itertools
import json
from pathlib import Path

import pytest

from rule_json_v3 import oracle as H

FIX = Path(__file__).parent / "fixtures"


def load(name):
    return json.loads((FIX / name).read_text(encoding="utf-8"))


SPEC = load("spec.rules-3.0.json")
RS = H.RuleSet(SPEC)
DE, EU, STD = (H.RuleSet(load(f"{n}.rules-3.0.json")) for n in ("de-law", "eu", "std"))

SCOPE_OK = {"access_component.purpose": "Wartungszugang", "access_component.powered": False,
            "access_component.escape_route": False, "access_component.model_category": "Modelltreppe"}


def mm(v):
    return {"value": v, "unit": "mm"}


def obj(entity, facts=None, evidence=None, scope=True):
    return {"entity": entity, "facts": {**(SCOPE_OK if scope else {}), **(facts or {})}, "evidence": evidence or {}}


def edge(hp, wall=False, guard=None, scope=True):
    f = {"edge.platform_height": mm(hp), "edge.closed_wall": wall}
    if guard is not None:
        f["edge.guard_assigned"] = guard
    return obj("edge", f, scope=scope)


def steps(*pairs):
    return [{"entity": "step", "facts": {"step.riser_height": mm(h), "step.tread_depth": mm(a)}} for h, a in pairs]


def status(rs, rule_id, o):
    return H.evaluate(rs, rs.rules[rule_id], o)["status"]


# ── Annex B (12) ──────────────────────────────────────────────────────────────────────────────────────────────────────
EXPECT = {"ERFÜLLT": {"COMPLIANT"}, "NICHT ERFÜLLT": {"NON_COMPLIANT"}, "UNKLAR": {"UNKNOWN", "UNKNOWN_APPLICABILITY"},
          "NICHT ANWENDBAR": {"NOT_APPLICABLE"}}
ANNEX_B = [
    ("B01", "r-5.1.1", "ERFÜLLT", obj("stair", {"access_component.usage_class": "T2", "stair.clear_width": {"value": 1.03, "unit": "m"}})),
    ("B02", "r-5.1.1", "NICHT ERFÜLLT", obj("stair", {"access_component.usage_class": "T2", "stair.clear_width": mm(1029)})),
    ("B03", "r-5.1.1", "ERFÜLLT", obj("stair", {"access_component.usage_class": "T1", "stair.clear_width": mm(760), "stair.single_person_access": True},
                                       {"dokumentierte Zutrittskontrolle": True})),
    ("B04", "r-5.1.1", "UNKLAR", obj("stair", {"access_component.usage_class": "T1", "stair.clear_width": mm(800), "stair.single_person_access": True})),
    ("B05", "r-5.2.2", "ERFÜLLT", obj("stair", {"stair.steps": steps((180, 260))})),
    ("B06", "r-5.2.2", "NICHT ERFÜLLT", obj("stair", {"stair.steps": steps((195, 270))})),
    ("B07", "r-6.1.1", "NICHT ERFÜLLT", obj("stair_ladder", {"stair_ladder.pitch_angle": {"value": 52, "unit": "deg"}})),
    ("B08", "r-7.1.1", "NICHT ANWENDBAR", edge(480, False, False)),
    ("B09", "r-7.2.1", "UNKLAR", obj("guard", {"guard.edge": edge(1500, False, True)})),
    ("B10", "r-7.3.1", "ERFÜLLT", obj("guard", {"access_component.usage_class": "T3", "guard.obstacle_present": True,
                                                "guard.platform_height": mm(3000), "guard.obstacle_clearance": mm(450)})),
    ("B11", "r-8.1.2", "ERFÜLLT", obj("gate", {"gate.closing_time": {"value": 4.5, "unit": "s"}}, scope=False)),
    ("B12", "r-8.1.2", "NICHT ERFÜLLT", obj("gate", {"gate.closing_time": {"value": 0, "unit": "s"}}, scope=False)),
]


@pytest.mark.parametrize("case, rule_id, expected, o", ANNEX_B, ids=[c[0] for c in ANNEX_B])
def test_annex_b(case, rule_id, expected, o):
    assert status(RS, rule_id, o) in EXPECT[expected]


def test_annex_b_has_twelve_cases():
    assert len(ANNEX_B) == 12


# ── further cases (28) ────────────────────────────────────────────────────────────────────────────────────────────────
def guard_on(e, **kw):
    return obj("guard", {"guard.edge": e, **kw})


def passage(guard, gate=None, lock=None, **kw):
    f = {"passage.guard": guard, **kw}
    if gate is not None:
        f["passage.gate"] = gate
    if lock is not None:
        f["passage.sliding_lock"] = lock
    return obj("passage", f)


REQ_GUARD = guard_on(edge(1500, False, True))
GATE_OK = obj("gate", {"gate.closing_time": {"value": 3, "unit": "s"}}, scope=False)
GATE_BAD = obj("gate", {"gate.closing_time": {"value": 6, "unit": "s"}}, scope=False)
MT = {"passage.material_transfer": True, "passage.double_barrier": True}
PAIR = {"Nachweis der gegenseitigen Sperrung": {"present": True, "states": ["betreffendes Sperrenpaar"]}}
REPS = lambda *vs: [{"entity": "repetition", "facts": {"repetition.closing_time": {"value": v, "unit": "s"}}} for v in vs]  # noqa: E731
FURTHER = [
    ("T3 stair, w = 900 mm", "r-5.1.1", obj("stair", {"access_component.usage_class": "T3", "stair.clear_width": mm(900)}), "NON_COMPLIANT"),
    ("usage class missing, w = 1200 mm (clause 1.3)", "r-5.1.1", obj("stair", {"stair.clear_width": mm(1200)}), "UNKNOWN"),
    ("stair ladder, riser 300 mm (6.1.3 must apply)", "r-6.1.3", obj("stair_ladder", {"stair_ladder.steps": steps((300, 140))}), "NON_COMPLIANT"),
    ("guard on a 300 mm edge (not required), H_G = 900 mm", "r-7.2.1", guard_on(edge(300), **{"guard.height": mm(900)}), "NOT_APPLICABLE"),
    ("risers 180/186/190 mm (5.2.3: 10 mm spread)", "r-5.2.3", obj("stair", {"stair.steps": steps((180, 260), (186, 260), (190, 260))}), "NON_COMPLIANT"),
    ("passage with gate t_C = 3 s", "r-8.1.1", passage(REQ_GUARD, gate=GATE_OK, lock=[], **{"passage.material_transfer": False}), "COMPLIANT"),
    ("passage with gate t_C = 6 s, no lock, not a material transfer", "r-8.1.1", passage(REQ_GUARD, gate=GATE_BAD, lock=[], **{"passage.material_transfer": False}), "NON_COMPLIANT"),
    ("same, material-transfer classification missing", "r-8.1.1", passage(REQ_GUARD, gate=GATE_BAD, lock=[]), "UNKNOWN"),
    ("material transfer, double barrier proven, no gate", "r-8.1.1", {**passage(REQ_GUARD, gate=[], lock=[], **MT, **{"passage.person_passage": False}), "evidence": PAIR}, "COMPLIANT"),
    ("same, but also a person passage (exception to the exception)", "r-8.1.1", {**passage(REQ_GUARD, gate=[], lock=[], **MT, **{"passage.person_passage": True}), "evidence": PAIR}, "NON_COMPLIANT"),
    ("same, person-passage status missing", "r-8.1.1", {**passage(REQ_GUARD, gate=[], lock=[], **MT), "evidence": PAIR}, "UNKNOWN"),
    ("passage linked to two guards (8.3.1)", "r-8.1.1", passage([REQ_GUARD, REQ_GUARD], gate=GATE_OK), "UNKNOWN_APPLICABILITY"),
    ("passage in a guard that is not required", "r-8.1.1", passage(guard_on(edge(400)), gate=[], lock=[]), "NOT_APPLICABLE"),
    ("damages: known empty list (4.2.2)", "r-4.2.1", obj("stair", {"access_component.damages": []}), "COMPLIANT"),
    ("damages: no entry (4.2.2)", "r-4.2.1", obj("stair", {}), "UNKNOWN"),
    ("damages: open, zugangssperrend", "r-4.2.1", obj("stair", {"access_component.damages": [{"entity": "damage", "facts": {"damage.open": True, "damage.status": "zugangssperrend"}}]}), "NON_COMPLIANT"),
    ("escape route (scope exclusion)", "r-5.1.2", obj("stair", {"access_component.escape_route": True, "stair.pitch_angle": {"value": 30, "unit": "deg"}}), "NOT_APPLICABLE"),
    ("purpose missing (scope unknown)", "r-5.1.2", {"entity": "stair", "facts": {"access_component.powered": False, "stair.pitch_angle": {"value": 30, "unit": "deg"}}}, "UNKNOWN_APPLICABILITY"),
    ("scope excluded although requirement fails", "r-5.1.2", obj("stair", {"access_component.model_category": "temporärer Transport", "stair.pitch_angle": {"value": 50, "unit": "deg"}}), "NOT_APPLICABLE"),
    ("recommendation not followed (4.3.1)", "r-4.3.1", obj("stair", {}, {"kontrastreiche Textmarkierung der Wartungskennzeichnung": False}), "RECOMMENDATION_NOT_MET"),
    ("lock test documented, sufficiency is a judgement (9.2.2)", "r-9.2.2", obj("sliding_lock", {}, {"Test der Schiebesperre": {"present": True, "states": ["Sollzustand", "Ergebnis des Verriegelungstests"]}}, scope=False), "REVIEW"),
    ("lock test missing a stated item", "r-9.2.2", obj("sliding_lock", {}, {"Test der Schiebesperre": {"present": True, "states": ["Sollzustand"]}}, scope=False), "NON_COMPLIANT"),
    ("three repetitions, one at 4.6 s (9.2.1)", "r-9.2.1", obj("gate", {"gate.test_repetitions": REPS(4.0, 4.4, 4.6)}, scope=False), "NON_COMPLIANT"),
    ("two repetitions, both fine", "r-9.2.1", obj("gate", {"gate.test_repetitions": REPS(4.0, 4.4)}, scope=False), "NON_COMPLIANT"),
    ("handrail geometry incomplete, test result proven (6.3.1)", "r-6.2.1", obj("stair_ladder", {"stair_ladder.geometry_complete": False},
        {"objektspezifisches Prüfergebnis zur Handlaufkontinuität": {"present": True, "states": ["geprüfter Verlauf", "prüfende Person"]}}), "COMPLIANT"),
    ("handrail geometry complete, right rail missing", "r-6.2.1", obj("stair_ladder", {"stair_ladder.geometry_complete": True, "stair_ladder.continuous_handrail_left": True, "stair_ladder.continuous_handrail_right": False}), "NON_COMPLIANT"),
    ("T3 ladder, approval evidence lacks the date (6.2.3)", "r-6.2.3", obj("stair_ladder", {"access_component.usage_class": "T3"}, {"Zugangsfreigabe": {"present": True, "states": ["verantwortliche Person"]}}), "NON_COMPLIANT"),
    ("T2 ladder: 6.2.3 not applicable", "r-6.2.3", obj("stair_ladder", {"access_component.usage_class": "T2"}), "NOT_APPLICABLE"),
]


@pytest.mark.parametrize("name, rule_id, o, expected", FURTHER, ids=[c[0] for c in FURTHER])
def test_further_cases(name, rule_id, o, expected):
    assert status(RS, rule_id, o) == expected


def test_further_has_twenty_eight_cases():
    assert len(FURTHER) == 28


# ── invented German law, EU and standards cases (25) ──────────────────────────────────────────────────────────────────
def anl(ev=None, actions=None, complete=True, **f):
    base = {"anlage.feuerungswaermeleistung": {"value": 2, "unit": "MW"}, "anlage.bauart": "ortsfest"}
    return {"entity": "anlage", "facts": {**base, **{k.replace("__", "."): v for k, v in f.items()}}, "evidence": ev or {},
            "actions": actions or {}, "records_complete": complete}


def prod(ev=None, actions=None, **f):
    base = {"product.placed_on_union_market": True, "product.military_use_only": False}
    return {"entity": "product", "facts": {**base, **{k.replace("__", "."): v for k, v in f.items()}}, "evidence": ev or {}, "actions": actions or {}}


def W(v):
    return {"value": v, "unit": "W"}


def m(v):
    return {"value": v, "unit": "m"}


def circuit(**f):
    return {"entity": "circuit", "facts": {k.replace("__", "."): v for k, v in f.items()}}


INVENTED = [
    (DE, "r-7", "2 m, Brandwand, keine brennbaren Flüssigkeiten", anl(anlage__grenzabstand=m(2), anlage__brandwand=True, anlage__lagert_brennbare_fluessigkeiten=False), "COMPLIANT"),
    (DE, "r-7", "2 m, Brandwand, aber brennbare Flüssigkeiten (Ausnahme von der Ausnahme)", anl(anlage__grenzabstand=m(2), anlage__brandwand=True, anlage__lagert_brennbare_fluessigkeiten=True), "NON_COMPLIANT"),
    (DE, "r-7", "2 m, Brandwand, Lagerung unbekannt", anl(anlage__grenzabstand=m(2), anlage__brandwand=True), "UNKNOWN"),
    (DE, "r-7", "2 m, Brandwand, ohne Flüssigkeiten; Nachweisliste nicht als vollständig erklärt", anl(complete=False, anlage__grenzabstand=m(2), anlage__brandwand=True, anlage__lagert_brennbare_fluessigkeiten=False), "UNKNOWN"),
    (DE, "r-7", "1 m, aber behördliche Abweichung nach § 9 nachgewiesen", anl({"Zulassung einer Abweichung von § 7": True}, anlage__grenzabstand=m(1)), "NOT_APPLICABLE"),
    (DE, "r-7", "Zelt (Ausschluss im Anwendungsbereich, kein Verstoß)", anl(anlage__bauart="Zelt", anlage__grenzabstand=m(1)), "NOT_APPLICABLE"),
    (DE, "r-7", "Feuerungswärmeleistung fehlt", {"entity": "anlage", "facts": {"anlage.bauart": "ortsfest", "anlage.grenzabstand": m(4)}}, "UNKNOWN_APPLICABILITY"),
    (DE, "r-5-2", "keine Störung", anl(anlage__stoerung_eingetreten=False), "NOT_APPLICABLE"),
    (DE, "r-5-2", "Störung, Anzeige fristgerecht dokumentiert", anl(actions={"Störung anzeigen": True}, anlage__stoerung_eingetreten=True), "COMPLIANT"),
    (DE, "r-6", "Genehmigung ohne Aktenzeichen", anl({"Genehmigung der Inbetriebnahme": {"present": True, "states": ["Datum"]}}), "NON_COMPLIANT"),
    (DE, "r-8", "öffentliche Sicherheit", anl(), "REVIEW"),
    (DE, "r-10-2", "Verweis auf Rechtsverordnung", anl(), "UNKNOWN"),
    (EU, "r-art5-2", "exclusively military (scope exclusion, not a prohibition)", prod(product__military_use_only=True), "NOT_APPLICABLE"),
    (EU, "r-art6-1", "professional users only, digital instructions", prod({"instructions in digital form": True, "instructions in paper form": False}, product__professional_users_only=True), "COMPLIANT"),
    (EU, "r-art6-1", "consumer product, digital instructions only", prod({"instructions in digital form": True, "instructions in paper form": False}, product__professional_users_only=False), "NON_COMPLIANT"),
    (EU, "r-art7", "risk identified, authorities informed", prod(actions={"inform the market surveillance authorities": True}, product__risk_identified=True), "REVIEW"),
    (EU, "r-art7", "risk identified, authorities not informed", prod(actions={"inform the market surveillance authorities": False}, product__risk_identified=True), "NON_COMPLIANT"),
    (EU, "r-art8", "networked standby, 1.5 W", prod(product__network_standby=True, product__standby_power=W(1.5)), "COMPLIANT"),
    (EU, "r-art8", "no networked standby, 1.5 W", prod(product__network_standby=False, product__standby_power=W(1.5)), "NON_COMPLIANT"),
    (EU, "r-art8", "networked standby unknown, 1.5 W", prod(product__standby_power=W(1.5)), "UNKNOWN"),
    (STD, "r-4.1", "Cu, 20 A, 2.5 mm²", circuit(circuit__conductor_material="Cu", circuit__rated_current={"value": 20, "unit": "A"}, circuit__cross_section={"value": 2.5, "unit": "mm2"}), "COMPLIANT"),
    (STD, "r-4.1", "Cu, 20 A, 1.5 mm²", circuit(circuit__conductor_material="Cu", circuit__rated_current={"value": 20, "unit": "A"}, circuit__cross_section={"value": 1.5, "unit": "mm2"}), "NON_COMPLIANT"),
    (STD, "r-4.1", "Cu, 32 A (no table row)", circuit(circuit__conductor_material="Cu", circuit__rated_current={"value": 32, "unit": "A"}, circuit__cross_section={"value": 6, "unit": "mm2"}), "UNKNOWN"),
    (STD, "r-4.2", "Z_s 1.2 Ω, U_0 230 V, I_a 200 A (limit 1.15 Ω)", circuit(circuit__loop_impedance={"value": 1.2, "unit": "ohm"}, circuit__nominal_voltage={"value": 230, "unit": "V"}, circuit__trip_current={"value": 200, "unit": "A"}), "NON_COMPLIANT"),
    (STD, "r-5.3", "R_iso 1500 kΩ", circuit(circuit__insulation_resistance={"value": 1500, "unit": "kohm"}), "COMPLIANT"),
]


@pytest.mark.parametrize("rs, rule_id, name, o, expected", INVENTED, ids=[c[2] for c in INVENTED])
def test_invented_cases(rs, rule_id, name, o, expected):
    assert status(rs, rule_id, o) == expected


def test_invented_has_twenty_five_cases():
    assert len(INVENTED) == 25


# ── exact boundaries (refinement F) ───────────────────────────────────────────────────────────────────────────────────
BOUNDARIES = [
    ("r-5.1.2", "stair", "stair.pitch_angle", "deg", {23.999: "NON_COMPLIANT", 24: "COMPLIANT", 37: "COMPLIANT", 37.001: "NON_COMPLIANT"}),
    ("r-6.1.1", "stair_ladder", "stair_ladder.pitch_angle", "deg", {52: "NON_COMPLIANT", 52.001: "COMPLIANT", 66: "COMPLIANT", 66.001: "NON_COMPLIANT"}),
    ("r-8.1.2", "gate", "gate.closing_time", "s", {0: "NON_COMPLIANT", 0.001: "COMPLIANT", 4.5: "COMPLIANT", 4.501: "NON_COMPLIANT"}),
]


@pytest.mark.parametrize("rule_id, entity, fact, unit, expected", BOUNDARIES, ids=[b[0] for b in BOUNDARIES])
def test_inclusive_and_strict_bounds(rule_id, entity, fact, unit, expected):
    for value, result in expected.items():
        assert status(RS, rule_id, obj(entity, {fact: {"value": value, "unit": unit}}, scope=entity != "gate")) == result, value


def test_strict_platform_height_threshold():
    assert [status(RS, "r-7.1.1", edge(hp, False, False)) for hp in (479.999, 480, 480.001)] == ["NOT_APPLICABLE", "NOT_APPLICABLE", "NON_COMPLIANT"]


def test_formula_boundary_is_exact():
    """g_min = max(360 mm, 0.15 H_P): at H_P = 2400 mm, g = 360 mm is exactly enough; at 2401 mm it is 0.15 mm short.
    A tolerance would wrongly report the second case as compliant."""
    def case(hp):
        return obj("guard", {"access_component.usage_class": "T3", "guard.obstacle_present": True,
                             "guard.platform_height": mm(hp), "guard.obstacle_clearance": mm(360)})
    assert [status(RS, "r-7.3.1", case(hp)) for hp in (2399, 2400, 2401)] == ["COMPLIANT", "COMPLIANT", "NON_COMPLIANT"]


def test_value_in_another_unit_converts_exactly():
    o = lambda w: obj("stair", {"access_component.usage_class": "T2", "stair.clear_width": w})  # noqa: E731
    assert status(RS, "r-5.1.1", o({"value": 1.03, "unit": "m"})) == "COMPLIANT"
    assert status(RS, "r-5.1.1", o({"value": 102.9, "unit": "cm"})) == "NON_COMPLIANT"


# ── truth tables ──────────────────────────────────────────────────────────────────────────────────────────────────────
TV = {"T": True, "F": False, "U": None}


def test_kleene_truth_tables():
    name = lambda v: {True: "T", False: "F"}.get(v, "U")  # noqa: E731
    table = {(a, b): (name(H.k_and([TV[a], TV[b]])), name(H.k_or([TV[a], TV[b]]))) for a, b in itertools.product("TFU", repeat=2)}
    assert table == {("T", "T"): ("T", "T"), ("T", "F"): ("F", "T"), ("T", "U"): ("U", "T"), ("F", "T"): ("F", "T"),
                     ("F", "F"): ("F", "F"), ("F", "U"): ("F", "U"), ("U", "T"): ("U", "T"), ("U", "F"): ("F", "U"),
                     ("U", "U"): ("U", "U")}
    assert [name(H.k_not(TV[a])) for a in "TFU"] == ["F", "T", "U"]


def synthetic(effect, nested=False, modality="must"):
    ex = {"when": {"fact": "x.e"}, "effect": effect}
    if effect in ("alternative", "replace"):
        ex["require"] = {"fact": "x.alt"}
    if nested:
        ex["exceptions"] = [{"when": {"fact": "x.n"}}]
    return H.RuleSet({"schemaVersion": "3.0", "document": {"id": "t"}, "entities": {"x": {"label": "X"}},
                      "facts": {f"x.{k}": {"label": k, "type": "boolean"} for k in ("w", "m", "e", "alt", "n")},
                      "rules": [{"id": "r", "type": "requirement", "modality": modality, "subject": "x", "text": "t", "src": ["doc/x"],
                                 "when": {"fact": "x.w"}, "require": {"fact": "x.m"}, "exceptions": [ex]}]})


def run(rs, **vals):
    return H.evaluate(rs, rs.rules["r"], {"entity": "x", "facts": {f"x.{k}": TV[v] for k, v in vals.items() if TV[v] is not None}})["status"]


S = {"COMPLIANT": "C", "NON_COMPLIANT": "NC", "NOT_APPLICABLE": "NA", "UNKNOWN": "U", "UNKNOWN_APPLICABILITY": "UA", "REVIEW": "R"}


def _table(text):
    """Rows of the proposal's truth tables (exception when T/F/U) as {(e, m, alt): status}."""
    cols = [(m, a) for m in "TFU" for a in "TFU"]
    out = {}
    for e, row in zip("TFU", text.strip().splitlines()):
        for (m, a), cell in zip(cols, row.split()):
            out[(e, m, a)] = cell
    return out


def test_not_applicable_exception_table():
    rs = synthetic("not_applicable")
    assert {(e, m): S[run(rs, w="T", m=m, e=e)] for e in "TFU" for m in "TFU"} == {
        ("T", "T"): "NA", ("T", "F"): "NA", ("T", "U"): "NA", ("F", "T"): "C", ("F", "F"): "NC", ("F", "U"): "U",
        ("U", "T"): "U", ("U", "F"): "U", ("U", "U"): "UA"}


def test_alternative_exception_table():
    rs = synthetic("alternative")
    assert {k: S[run(rs, w="T", m=k[1], e=k[0], alt=k[2])] for k in itertools.product("TFU", repeat=3)} == _table("""
        C C C C NC U C U U
        C C C NC NC NC U U U
        C C C U NC U U U U""")


def test_replace_exception_table():
    rs = synthetic("replace")
    assert {k: S[run(rs, w="T", m=k[1], e=k[0], alt=k[2])] for k in itertools.product("TFU", repeat=3)} == _table("""
        C NC U C NC U C NC U
        C C C NC NC NC U U U
        C U U U NC U U U U""")


def test_nested_exception_cancels_alternative():
    rs = synthetic("alternative", nested=True)
    assert {(e, n): S[run(rs, w="T", m="F", e=e, alt="T", n=n)] for e in "TFU" for n in "TFU"} == {
        ("T", "T"): "NC", ("T", "F"): "C", ("T", "U"): "U", ("F", "T"): "NC", ("F", "F"): "NC", ("F", "U"): "NC",
        ("U", "T"): "NC", ("U", "F"): "U", ("U", "U"): "U"}


def test_modalities():
    rows = {m: [run(synthetic("not_applicable", modality=mod), w="T", m=m, e="F") for mod in ("must", "must_not", "should", "may")] for m in "TFU"}
    assert rows == {"T": ["COMPLIANT", "NON_COMPLIANT", "RECOMMENDATION_MET", "PERMITTED_USED"],
                    "F": ["NON_COMPLIANT", "COMPLIANT", "RECOMMENDATION_NOT_MET", "PERMITTED_NOT_USED"],
                    "U": ["UNKNOWN", "UNKNOWN", "UNKNOWN", "UNKNOWN"]}


def test_applicability_table():
    rs = synthetic("not_applicable")
    assert {(w, m): S[run(rs, w=w, m=m, e="F")] for w in "TFU" for m in "TFU"} == {
        ("T", "T"): "C", ("T", "F"): "NC", ("T", "U"): "U", ("F", "T"): "NA", ("F", "F"): "NA", ("F", "U"): "NA",
        ("U", "T"): "UA", ("U", "F"): "UA", ("U", "U"): "UA"}
