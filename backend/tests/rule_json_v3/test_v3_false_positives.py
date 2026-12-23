"""False-positive findings of the 2026-12-04 benchmark, fixed at their cause, and the review classification, on an invented
document (no benchmark document, rule or expected outcome is used; the archived answers are replayed outside the suite).

Each fixed false positive has a twin that must still be found (no false negative): a quoted "condition" that the logic
holds as a quantifier, a limit, a period, the duty's own wording, the subject or a derogation's reference is no missing
condition, but a conditional clause, a number the logic lacks or an object class it does not name is; a quote with
another multiplication dot or of several passages is in the source, a misquote is not; a sentence reference that names
its own element is that element, an unknown sentence is not; `min`/`max` over the steps state "every step", a single
value does not; a part of the only kind of whole needs no `all` over the whole, a part the wording ties to its whole or
a part of several kinds of whole does; "ausreichend lang" is no alternative, "ist ausreichend" is; a value is reported
once, and the numbers of cited provisions are no values. The classification keeps potential issues, judgements,
assumptions, missing context, unselected provisions and data outside the document apart, and the review decision never
changes it. The context of a part gives definitions and applicability before a long cited annex."""

from __future__ import annotations

import copy
import json

import pytest

from odos import rule_reviews as rv
from odos.llm.bedrock import BedrockConfig
from odos.llm.extraction.request_context import prepare_chunk
from odos.llm.chunking.selection import selected_groups
from odos.rule_json.source_text import stated_quantities
from odos.rule_json import classification, semantics
from odos.rule_json.validate import validate

MM = lambda v: {"value": v, "unit": "mm"}  # noqa: E731


def node(id_, text, number=None, type_="paragraph", **more):
    return {"id": id_, "type": type_, **({"number": number} if number else {}), "text": text, **more}


LEGAL = {
    "schemaVersion": "1.0", "id": "odos-test-treppen-fp", "title": "Fiktive Treppenverordnung (Testdokument)",
    "documentType": "regulation", "legalSystem": "test", "language": "de", "version": "2026-12",
    "structure": [
        {"id": "doc/art-1", "type": "article", "number": "1", "title": "Stufen", "children": [
            node("doc/art-1/para-1", "Bei jeder Stufe muss die Steigung mindestens 145 mm und höchstens 195 mm betragen. "
                                     "Beide Grenzwerte sind eingeschlossen.", "1"),
            node("doc/art-1/para-2", "Wenn die Treppe im Freien liegt, muss jede Stufe rutschhemmend sein.", "2"),
            node("doc/art-1/para-3", "Bei Treppen mit mehr als 3 Stufen muss ein Handlauf vorhanden sein.", "3"),
            node("doc/art-1/para-4", "Bei Sonderbauten muss die Treppe beleuchtet sein.", "4"),
            node("doc/art-1/para-5", "Der Betreiber muss das Prüfprotokoll nach der Abnahme mindestens zehn Jahre lang für "
                                     "die Bauaufsicht aufbewahren.", "5"),
            node("doc/art-1/para-6", "Abweichend von Absatz 1 darf bei Kellertreppen die Steigung höchstens 210 mm betragen.", "6"),
            node("doc/art-1/para-7", "Liegt die Treppe im Freien oder dient sie als Rettungsweg, muss sie beleuchtet sein.", "7"),
            node("doc/art-1/para-8", "Behälter mit einem Produkt PS·V von mehr als 25 bar müssen geprüft werden.", "8"),
            node("doc/art-1/para-9", "Notwendige Treppen sind in einem Zuge zu führen; sie müssen mit dem Dachraum verbunden sein.", "9"),
            node("doc/art-1/para-10", "Notwendige Treppenräume müssen zu beleuchten sein.", "10"),
            node("doc/art-1/para-11", "Der Unterschied der Steigungen aller Stufen darf höchstens 6 mm betragen.", "11"),
        ]},
        {"id": "doc/art-2", "type": "article", "number": "2", "title": "Begriffe", "children": [
            node("doc/art-2/para-1", "Eine Stufe ist eine Trittfläche einer Treppe.", "1"),
        ]},
        {"id": "doc/annex-1", "type": "annex", "number": "I", "title": "Prüfverfahren", "children": [
            node("doc/annex-1/para-1", "Die Prüfung erfolgt nach Verfahren A.", "1"),
        ]},
    ],
}
ENTITIES = {"treppe": {"label": "Treppe"}, "stufe": {"label": "Stufe"}, "betreiber": {"label": "Betreiber"},
            "gebaeude": {"label": "Gebäude"}, "behaelter": {"label": "Behälter"}, "leiter": {"label": "Leiter"}}
FACTS = {
    "treppe.stufen": {"label": "Stufen", "type": "collection", "items": "stufe"},
    "stufe.steigung": {"label": "Steigung", "type": "quantity", "unit": "mm"},
    "stufe.rutschhemmend": {"label": "rutschhemmend", "type": "boolean"},
    "stufe.trittsicher": {"label": "trittsicher", "type": "boolean"},
    "treppe.im_freien": {"label": "im Freien", "type": "boolean"},
    "treppe.rettungsweg": {"label": "Rettungsweg", "type": "boolean"},
    "treppe.ist_kellertreppe": {"label": "Kellertreppe", "type": "boolean"},
    "treppe.handlauf": {"label": "Handlauf", "type": "boolean"},
    "treppe.beleuchtet": {"label": "beleuchtet", "type": "boolean"},
    "treppe.steigungsunterschied": {"label": "Steigungsunterschied", "type": "quantity", "unit": "mm"},
    "gebaeude.treppe_beleuchtet": {"label": "Treppe beleuchtet", "type": "boolean"},
    "behaelter.geprueft": {"label": "geprüft", "type": "boolean"},
    "treppe.in_einem_zuge": {"label": "in einem Zuge geführt", "type": "boolean"},
    "treppe.mit_dachraum_verbunden": {"label": "mit dem Dachraum verbunden", "type": "boolean"},
}


def req(id_, src, subject, require, text, reading, **more):
    return {"id": id_, "type": "requirement", "modality": more.pop("modality", "must"), "subject": subject, "src": src,
            "text": text, "reading": reading, "require": require, **more}


def ruleset(rules, facts=None, entities=None):
    return {"schemaVersion": "3.0", "document": {"id": LEGAL["id"], "title": LEGAL["title"], "language": "de"},
            "entities": entities or ENTITIES, "facts": facts or FACTS, "rules": copy.deepcopy(rules)}


MISQUOTE = {"quote_not_in_source", "quote_outside_sources"}


def codes(rules, rule_id, **kw) -> set[str]:
    return {f["code"] for f in validate(ruleset(rules, **kw), LEGAL).findings if f["rule"] == rule_id}


STEPS = req("r-1", ["doc/art-1/para-1"], "treppe",
            {"op": "all", "over": "treppe.stufen", "as": "$s", "args": [
                {"op": "between", "bounds": "[]", "args": [MM(145), {"fact": "$s.steigung"}, MM(195)]}]},
            "Bei jeder Stufe muss die Steigung mindestens 145 mm und höchstens 195 mm betragen. Beide Grenzwerte sind eingeschlossen.",
            {"modal": "muss", "conditions": ["Bei jeder Stufe", "mindestens 145 mm und höchstens 195 mm",
                                             "Beide Grenzwerte sind eingeschlossen"]})


# ── quoted "conditions" that the logic holds otherwise ────────────────────────────────────────────────────────────────
def test_a_quantifier_and_the_limits_of_the_requirement_are_no_missing_conditions():
    assert "condition_not_in_logic" not in codes([STEPS], "r-1")


def test_a_period_an_event_and_the_wording_of_the_duty_are_no_missing_conditions():
    keep = req("r-5", ["doc/art-1/para-5"], "betreiber",
               {"action": "Prüfprotokoll für die Bauaufsicht aufbewahren", "id": "aufbewahren", "for": "P10Y", "from": "Abnahme"},
               LEGAL["structure"][0]["children"][4]["text"],
               {"modal": "muss … aufbewahren", "conditions": ["nach der Abnahme", "mindestens zehn Jahre lang", "für die Bauaufsicht"]})
    assert "condition_not_in_logic" not in codes([keep], "r-5")


def test_the_reference_of_a_derogation_is_no_condition_of_it():
    cellar = {"id": "d-6", "type": "derogation", "subject": "treppe", "src": ["doc/art-1/para-6"], "target": {"rule": "r-1"},
              "effect": "replace", "when": {"fact": "treppe.ist_kellertreppe"},
              "require": {"op": "all", "over": "treppe.stufen", "as": "$s", "args": [{"op": "<=", "args": [{"fact": "$s.steigung"}, MM(210)]}]},
              "text": LEGAL["structure"][0]["children"][5]["text"],
              "reading": {"modal": "darf", "conditions": ["Abweichend von Absatz 1", "bei Kellertreppen"]}}
    assert "condition_not_in_logic" not in codes([STEPS, cellar], "d-6")


def test_each_alternative_of_an_or_in_when_holds_one_quoted_condition():
    lit = req("r-7", ["doc/art-1/para-7"], "treppe", {"fact": "treppe.beleuchtet"}, LEGAL["structure"][0]["children"][6]["text"],
              {"modal": "muss", "conditions": ["Liegt die Treppe im Freien", "dient sie als Rettungsweg"]},
              when={"op": "or", "args": [{"fact": "treppe.im_freien"}, {"fact": "treppe.rettungsweg"}]})
    assert "condition_not_in_logic" not in codes([lit], "r-7")


@pytest.mark.parametrize("id_, element, subject, require, quote", [
    ("r-2", "doc/art-1/para-2", "treppe", {"op": "all", "over": "treppe.stufen", "as": "$s", "args": [{"fact": "$s.rutschhemmend"}]},
     "Wenn die Treppe im Freien liegt"),                                    # a conditional clause
    ("r-3", "doc/art-1/para-3", "treppe", {"fact": "treppe.handlauf"}, "Bei Treppen mit mehr als 3 Stufen"),  # a number the logic lacks
    ("r-4", "doc/art-1/para-4", "gebaeude", {"fact": "gebaeude.treppe_beleuchtet"}, "Bei Sonderbauten"),       # a class it does not name
], ids=["conditional clause", "number not in logic", "object class not named"])
def test_a_real_condition_the_logic_lacks_is_still_found(id_, element, subject, require, quote):
    text = next(n["text"] for n in LEGAL["structure"][0]["children"] if n["id"] == element)
    rule = req(id_, [element], subject, require, text, {"modal": "muss", "conditions": [quote]})
    assert "condition_not_in_logic" in codes([rule], id_)


def test_a_quantifier_over_another_collection_than_the_one_quoted_is_still_found():
    rule = req("r-2", ["doc/art-1/para-2"], "treppe", {"fact": "treppe.handlauf"}, "Jede Leiter muss einen Handlauf haben.",
               {"modal": "muss", "conditions": ["Jede Leiter"]})
    assert "condition_not_in_logic" in codes([rule], "r-2")


# ── quotes, sentences, aggregates ─────────────────────────────────────────────────────────────────────────────────────
def test_a_quote_with_another_multiplication_dot_is_in_the_source_a_misquote_is_not():
    vessel = lambda quote: req("r-8", ["doc/art-1/para-8"], "behaelter", {"fact": "behaelter.geprueft"},  # noqa: E731
                               "Behälter mit PS·V über 25 bar müssen geprüft werden.", {"modal": "müssen", "conditions": [quote]})
    assert "quote_not_in_source" not in codes([vessel("mit einem Produkt PS·V von mehr als 25 bar")], "r-8")
    assert "quote_not_in_source" in codes([vessel("mit einem Produkt PS·V von mehr als 30 bar")], "r-8")


def test_a_modal_quote_of_two_passages_is_in_the_source_a_paraphrased_modal_is_not():
    stair = req("r-9", ["doc/art-1/para-9"], "treppe",
                {"op": "and", "args": [{"fact": "treppe.in_einem_zuge"}, {"fact": "treppe.mit_dachraum_verbunden"}]},
                LEGAL["structure"][0]["children"][8]["text"], {"modal": "sind … zu führen; müssen … verbunden sein"})
    assert not MISQUOTE & codes([stair], "r-9")
    lit = req("r-10", ["doc/art-1/para-10"], "treppe", {"fact": "treppe.beleuchtet"}, "Notwendige Treppenräume müssen zu beleuchten sein.",
              {"modal": "müssen … beleuchtet sein"})
    assert MISQUOTE & codes([lit], "r-10")


def test_a_sentence_reference_that_names_its_own_element_is_that_element_an_unknown_sentence_is_not():
    own = replaced_src(STEPS, [{"element": "doc/art-1/para-1", "sentence": "doc/art-1/para-1", "role": "primary"}])
    assert "unknown_sentence" not in codes([own], "r-1")
    wrong = replaced_src(STEPS, [{"element": "doc/art-1/para-1", "sentence": "doc/art-1/para-1/s9", "role": "primary"}])
    assert "unknown_sentence" in codes([wrong], "r-1")


def replaced_src(rule, src):
    out = copy.deepcopy(rule)
    out["src"] = src
    return out


def test_min_and_max_over_the_steps_state_every_step_a_single_value_does_not():
    text = "Der Unterschied der Steigungen aller Stufen darf höchstens 6 mm betragen."
    spread = {"op": "<=", "args": [{"op": "-", "args": [
        {"op": "max", "over": "treppe.stufen", "as": "$s", "args": [{"fact": "$s.steigung"}]},
        {"op": "min", "over": "treppe.stufen", "as": "$s", "args": [{"fact": "$s.steigung"}]}]}, MM(6)]}
    assert "quantifier_not_expressed" not in codes([req("r-11", ["doc/art-1/para-11"], "treppe", spread, text, {"modal": "darf"})], "r-11")
    single = {"op": "<=", "args": [{"fact": "treppe.steigungsunterschied"}, MM(6)]}
    assert "quantifier_not_expressed" in codes([req("r-11", ["doc/art-1/para-11"], "treppe", single, text, {"modal": "darf"})], "r-11")


# ── parts and wholes ──────────────────────────────────────────────────────────────────────────────────────────────────
WHOLE = req("r-w", ["doc/art-1/para-1"], "treppe", {"fact": "treppe.handlauf"}, "Die Treppe muss einen Handlauf haben.", {"modal": "muss"})


def part(text):
    return req("r-p", ["doc/art-1/para-2"], "stufe", {"fact": "stufe.trittsicher"}, text, {"modal": "müssen"})


def test_a_part_of_the_only_kind_of_whole_needs_no_aggregate_over_the_whole():
    assert "part_without_whole" not in codes([WHOLE, part("Stufen müssen trittsicher sein.")], "r-p")


def test_a_part_the_wording_ties_to_its_whole_or_a_part_of_several_kinds_of_whole_is_still_found():
    assert "part_without_whole" in codes([WHOLE, part("Jede Stufe der Treppe muss trittsicher sein.")], "r-p")
    facts = {**FACTS, "leiter.stufen": {"label": "Sprossen", "type": "collection", "items": "stufe"}}
    assert "part_without_whole" in codes([WHOLE, part("Stufen müssen trittsicher sein.")], "r-p", facts=facts)


def test_two_kinds_of_objects_that_each_hold_the_other_are_no_part_and_whole():
    facts = {**FACTS, "stufe.treppen": {"label": "Treppen, zu denen die Stufe gehört", "type": "collection", "items": "treppe"}}
    assert "part_without_whole" not in codes([WHOLE, part("Jede Stufe der Treppe muss trittsicher sein.")], "r-p", facts=facts)


def test_the_one_who_must_act_for_an_object_is_no_whole_of_it():
    facts = {**FACTS, "betreiber.treppen": {"label": "Treppen des Betreibers", "type": "collection", "items": "treppe"},
             "betreiber.pruefbuch": {"label": "Prüfbuch wird geführt", "type": "boolean"}}
    book = req("r-w", ["doc/art-1/para-1"], "betreiber", {"fact": "betreiber.pruefbuch"}, "Der Betreiber muss ein Prüfbuch führen.", {"modal": "muss"})
    stair = req("r-p", ["doc/art-1/para-2"], "treppe", {"fact": "treppe.handlauf"}, "Der Betreiber muss Treppen mit einem Handlauf versehen.", {"modal": "muss"})
    assert "part_without_whole" in codes([book, stair], "r-p", facts=facts)
    assert "part_without_whole" not in codes([book, {**stair, "actor": "Betreiber"}], "r-p", facts=facts)


@pytest.mark.parametrize("actor, expected", [
    ("Betreiber", True), ("die Betreiber", True), ("Betreiber der Anlage", True), ("Eigentümer oder Betreiber", True), ("betreiber", True),
    ("Anlagenbetreiber", False), ("Beauftragter des Betreibers", False), (None, False), ("", False)])
def test_who_must_act_is_read_from_the_name_of_the_actor_not_from_what_they_belong_to(actor, expected):
    assert semantics.is_actor({"betreiber": {"label": "Betreiber"}}, "betreiber", actor) is expected
    assert not semantics.is_actor({"anlage": {"label": "Anlage"}}, "anlage", "Betreiber der Anlage")
    assert not semantics.is_actor({"plant": {"label": "plant"}}, "plant", "plant operator") and semantics.is_actor({"operator": {}}, "operator", "the operators of the plant")


# ── wording patterns and values ───────────────────────────────────────────────────────────────────────────────────────
@pytest.mark.parametrize("text, alternative", [
    ("Die Nutzung der Treppe muss im Brandfall ausreichend lang möglich sein.", False),
    ("Der Treppenraum muss ausreichend belüftet sein.", False),
    ("Eine Beleuchtung durch Tageslicht ist ausreichend.", True),
    ("Als Nachweis ist ein Prüfbericht ausreichend.", True),
    ("Der Nachweis darf auch durch eine Messung erbracht werden; eine Berechnung genügt.", True),
])
def test_ausreichend_as_a_degree_is_no_alternative_as_a_sufficient_means_it_is(text, alternative):
    assert bool(semantics.ALTERNATIVE["de"].search(text)) is alternative


def test_the_numbers_of_cited_provisions_are_no_values_the_values_stay():
    found = [q.text for q in stated_quantities("Es gelten die Anforderungen der Nummern 2.10, 2.11, 3.4 des Anhangs I; "
                                               "die Tiefe beträgt 0,4 H, mindestens 3 m.", "de")]
    assert "2.11" not in found and "3.4" not in found and "0,4 H" in found and "3 m" in found


def test_a_value_the_logic_lacks_is_reported_once():
    rule = req("r-1", ["doc/art-1/para-1"], "treppe",
               {"op": "all", "over": "treppe.stufen", "as": "$s", "args": [{"op": ">=", "args": [{"fact": "$s.steigung"}, MM(145)]}]},
               "Bei jeder Stufe muss die Steigung mindestens 145 mm und höchstens 195 mm betragen.", {"modal": "muss"})
    found = [f for f in validate(ruleset([rule]), LEGAL).findings if f["rule"] == "r-1" and "195" in f["message"]]
    assert [f["code"] for f in found] == ["source_value_missing"]


# ── classification ────────────────────────────────────────────────────────────────────────────────────────────────────
def finding(category, code, message="…", **more):
    return {"category": category, "code": code, "message": message, "path": "", "rule": "r-x", **more}


CONTEXT = classification.Context(LEGAL, ["doc/art-1"])


@pytest.mark.parametrize("findings, valid, expected", [
    ([], True, "no_issues"),
    ([finding("human_review", "judgement")], True, "requires_judgement"),
    ([finding("human_review", "evidence_assessment"), finding("human_review", "ambiguity_term")], True, "requires_judgement"),
    ([finding("potential_issue", "fact_of_whole")], True, "requires_judgement"),
    ([finding("human_review", "judgement"), finding("potential_issue", "condition_not_in_logic")], True, "potential_issues"),
    ([finding("source_mismatch", "source_value_missing")], True, "potential_issues"),
    ([finding("human_review", "judgement")], False, "invalid"),
])
def test_the_class_of_a_rule_follows_its_findings_only(findings, valid, expected):
    assert classification.classify(findings, valid, CONTEXT)["classification"] == expected


@pytest.mark.parametrize("message, concern", [
    ("unresolved wording: gemäß Anhang I (Anhang I not available in context)", "not_selected"),
    ("unresolved wording: nach Artikel 2 (Artikel 2 not available in context)", "not_selected"),
    ("unresolved wording: nach Artikel 1 Absatz 3 (Artikel 1 Absatz 3 not available in context)", "missing_context"),
    ("unresolved wording: gemäß Anhang IX (Anhang IX not available in context)", "external"),
    ("unresolved wording: entzündbare Gase der Kategorie 1 (Requires CLP classification data)", "external"),
    ("unresolved wording: in angemessener Weise (Kriterium erfordert Wertung)", "judgement"),
])
def test_open_wording_is_told_apart_by_what_it_lacks(message, concern):
    assert classification.concern(finding("human_review", "unresolved", message), CONTEXT) == concern


def test_open_wording_for_want_of_a_provision_another_part_states_names_its_rules():
    rs = ruleset([STEPS, req("r-def", ["doc/art-2/para-1"], "stufe", {"fact": "stufe.trittsicher"}, "Eine Stufe …", {"modal": "ist"})])
    context = classification.Context(LEGAL, None, None, rs)
    out = classification.classify([finding("human_review", "unresolved", "unresolved wording: nach Artikel 2 (not available in context)")],
                                  True, context, "r-1")
    assert out["reasons"][0]["concern"] == "missing_context" and out["reasons"][0]["extractedBy"] == ["r-def"]


def test_the_review_state_classifies_rules_and_the_decision_does_not_change_the_class():
    rule = req("r-j", ["doc/art-1/para-4"], "gebaeude", {"judgement": "Ist die Treppe ausreichend beleuchtet?", "id": "j"},
               "Bei Sonderbauten muss die Treppe beleuchtet sein.", {"modal": "muss"})
    data = {**ruleset([STEPS, rule]), "_generation": {"selection": {"articleIds": ["doc/art-1"]}}}
    v3 = rv._RuleSet(data, {}, LEGAL)
    pending = v3.entry(data["rules"][1], None)
    event = {"decision": "accepted", "edited_rule": None, "rule_sha256": v3.hashes["r-j"], "id": 1, "reviewer": "Test",
             "reason": None, "created_at": __import__("datetime").datetime(2026, 12, 4)}
    accepted = v3.entry(data["rules"][1], event)
    assert pending["classification"] == accepted["classification"] == "requires_judgement"
    assert accepted["state"] == "accepted" and [r["concern"] for r in accepted["reasons"]] == ["judgement"]
    assert v3.entry(data["rules"][0], None)["classification"] == "no_issues"


def test_extraction_analytics_count_potential_issues_not_judgements():
    rs = ruleset([STEPS])
    findings = [finding("human_review", "judgement", rule="r-1")]
    classes = classification.rule_classes(rs, findings, LEGAL, None)
    assert classes == {"r-1": "requires_judgement"}
    assert classification.class_counts(classes) == {"no_issues": 0, "potential_issues": 0, "requires_judgement": 1, "invalid": 0}


# ── context: framing before a long cited annex ────────────────────────────────────────────────────────────────────────
def test_definitions_and_applicability_are_given_before_a_long_cited_annex(monkeypatch):
    legal = {**copy.deepcopy(LEGAL), "legalSystem": "de"}
    legal["structure"][0]["children"][0]["text"] += " Die Prüfung der Stufe erfolgt nach Anhang I."
    legal["structure"].insert(0, {"id": "doc/art-0", "type": "article", "number": "0", "title": "Anwendungsbereich", "children": [
        node("doc/art-0/para-1", "Diese Verordnung gilt für Treppen in Gebäuden.", "1")]})
    legal["structure"][2]["title"] = "Begriffsbestimmungen"
    legal["structure"][-1]["children"] = [node(f"doc/annex-1/para-{i}", " ".join(["Die Messung wird dokumentiert."] * 40), str(i))
                                          for i in range(1, 30)]
    chunk = selected_groups(legal, {}, {}, ["doc/art-1"])[0][0]
    request, findings = prepare_chunk(legal, chunk, BedrockConfig())
    body = json.loads(request.user.split("\n", 1)[1])
    given = {f.get("context", "ref"): f.get("status") for f in findings if f.get("context") or f.get("elementId") == "doc/annex-1"}
    assert given.get("applicability") == "included" and given.get("definition") == "included"
    assert any(f.get("elementId") == "doc/annex-1" and f.get("status") in ("outline", "included", "unresolved") for f in findings)
    assert "applicability" in body["context"]
