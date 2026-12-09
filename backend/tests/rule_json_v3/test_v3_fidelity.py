"""Source fidelity of Rule JSON 3.0 rules (`odos.rule_json.fidelity`): valid rules that do not say what their wording
says, each next to the faithful rule, which must stay without a finding.

Counterexamples: a quoted condition that is not in the source or not in the cited text, an applicability restriction
the text does not state, a condition, trigger or exception the logic does not hold, a condition that is only an open
question, a permission or a measuring convention written as a duty, a recommendation the text does not make, an
exclusion kept as text, an invented exclusion, a requirement reduced to a yes/no fact, a prohibition that forbids the
permitted side, and `known` for "there is a".

Both documents are fictional and written for these tests: a German boat-house ordinance and an English regulation on
market kiosks. Nothing here comes from a document the pipeline was measured on."""

from __future__ import annotations

import copy

import pytest

from odos.rule_json import fidelity
from odos.llm.extraction.runner import write_forms
from odos.rule_json.schemas import rule_set_validator, rule_validator
from odos.rule_json.validate import validate


def node(element, kind, text=None, children=(), **extra):
    return {"id": element, "type": kind, **({"text": text} if text else {}), "children": list(children), **extra}


ORDINANCE = {"schemaVersion": "2.0", "id": "bootshausordnung", "title": "Fiktive Bootshausordnung", "documentType": "de_legislation",
             "legalSystem": "de", "language": "de", "structure": [
                 node("doc/par-1", "section", number="1", title="Geltung", children=[
                     node("doc/par-1/abs-1", "subsection", "Diese Ordnung gilt für Bootshäuser."),
                     node("doc/par-1/abs-2", "subsection", "Sie gilt nicht für", [
                         node("doc/par-1/abs-2/nr-1", "number", "Schwimmstege,"),
                         node("doc/par-1/abs-2/nr-2", "number", "Bootshäuser, die kürzer als 4 m sind und keinen Stromanschluss haben.")])]),
                 node("doc/par-2", "section", number="2", title="Betrieb", children=[
                     node("doc/par-2/abs-1", "subsection", "Der Betreiber legt der Hafenbehörde auf Verlangen das Wartungsbuch vor."),
                     node("doc/par-2/abs-2", "subsection", "Ruderboote dürfen nicht länger als 30 Tage ohne Sichtprüfung gelagert werden."),
                     node("doc/par-2/abs-3", "subsection", "Das Gewicht eines Bootswagens darf 400 kg nicht überschreiten."),
                     node("doc/par-2/abs-4", "subsection", "Wenn das Bootshaus beheizt ist, muss der Abstand zum Ufer mindestens 5 m betragen, "
                                                           "es sei denn, eine Brandwand ist vorhanden."),
                     node("doc/par-2/abs-5", "subsection", "Bei der Bemessung der Länge bleiben Dachüberstände außer Betracht, wenn sie nicht mehr "
                                                           "als 0,50 m vortreten."),
                     node("doc/par-2/abs-6", "subsection", "Das Abstellen von Kajaks im Vorraum ist zulässig, wenn der Fluchtweg frei bleibt."),
                     node("doc/par-2/abs-7", "subsection", "Die Seilwinde der Slipanlage muss jährlich geprüft werden."),
                     node("doc/par-2/abs-8", "subsection", "Jedes Bootshaus muss einen Rettungsring besitzen."),
                     node("doc/par-2/abs-9", "subsection", "Liegezeiten dürfen auf die Wartefrist nicht angerechnet werden."),
                     node("doc/par-2/abs-10", "subsection", "In Schutzgebieten genügt ein Abstand zum Ufer von 3 m."),
                     node("doc/par-2/abs-11", "subsection", "Ein Bootshaus darf nicht vermietet werden, wenn ein noch offener Mangel "
                                                            "die Einstufung „gefährlich“ hat."),
                     node("doc/par-2/abs-12", "subsection", "Öffentlich zugängliche Bootshäuser müssen nachts beleuchtet sein.")])]}

ENTITIES = {"bootshaus": {"label": "Bootshaus"}, "ruderboot": {"label": "Ruderboot"}, "bootswagen": {"label": "Bootswagen"},
            "wartungsbuch": {"label": "Wartungsbuch"}, "slipanlage": {"label": "Slipanlage"}, "rettungsring": {"label": "Rettungsring"},
            "kajak": {"label": "Kajak"}, "mangel": {"label": "Mangel"}, "liegezeit": {"label": "Liegezeit"}}
FACTS = {"bootshaus.beheizt": {"label": "beheizt", "type": "boolean"},
         "bootshaus.uferabstand": {"label": "Abstand zum Ufer", "type": "quantity", "unit": "m"},
         "bootshaus.brandwand": {"label": "Brandwand vorhanden", "type": "boolean"},
         "bootshaus.laenge": {"label": "Länge", "type": "quantity", "unit": "m"},
         "bootshaus.stromanschluss": {"label": "Stromanschluss", "type": "boolean"},
         "bootshaus.ist_schwimmsteg": {"label": "Schwimmsteg", "type": "boolean"},
         "bootshaus.gewerblich": {"label": "gewerblich genutzt", "type": "boolean"},
         "bootshaus.lage": {"label": "Lage", "type": "enum", "values": ["Schutzgebiet", "Hafen"]},
         "bootshaus.gesamtlaenge": {"label": "Gesamtlänge", "type": "quantity", "unit": "m"},
         "bootshaus.dachueberstand": {"label": "Dachüberstand", "type": "quantity", "unit": "m"},
         "bootshaus.slipanlage": {"label": "Slipanlage", "type": "relation", "items": "slipanlage"},
         "bootshaus.slipanlage_geprueft": {"label": "Slipanlage geprüft", "type": "boolean"},
         "bootshaus.rettungsring_vorhanden": {"label": "Rettungsring vorhanden", "type": "boolean"},
         "bootshaus.vermietet": {"label": "vermietet", "type": "boolean"},
         "bootshaus.nachts_beleuchtet": {"label": "nachts beleuchtet", "type": "boolean"},
         "bootshaus.oeffentlich_zugaenglich": {"label": "öffentlich zugänglich", "type": "boolean"},
         "bootshaus.maengel": {"label": "Mängel", "type": "collection", "items": "mangel"},
         "mangel.offen": {"label": "offen", "type": "boolean"},
         "mangel.einstufung": {"label": "Einstufung", "type": "enum", "values": ["gefährlich", "gering"]},
         "slipanlage.tage_seit_windenpruefung": {"label": "Tage seit der Prüfung der Seilwinde", "type": "quantity", "unit": "d"},
         "ruderboot.tage_ohne_sichtpruefung": {"label": "Tage ohne Sichtprüfung gelagert", "type": "quantity", "unit": "d"},
         "bootswagen.gewicht": {"label": "Gewicht", "type": "quantity", "unit": "kg"},
         "wartungsbuch.von_hafenbehoerde_verlangt": {"label": "von der Hafenbehörde verlangt", "type": "boolean"},
         "kajak.im_vorraum_abgestellt": {"label": "im Vorraum abgestellt", "type": "boolean"},
         "kajak.fluchtweg_frei": {"label": "Fluchtweg frei", "type": "boolean"},
         "liegezeit.auf_wartefrist_angerechnet": {"label": "auf die Wartefrist angerechnet", "type": "boolean"}}


def rules(*items, scopes=(), legal=ORDINANCE, entities=ENTITIES, facts=FACTS):
    """A rule set of the given rules, written as the model answers (the write forms are applied as the pipeline does)."""
    items, scopes = copy.deepcopy(list(items)), copy.deepcopy(list(scopes))
    for record in [*items, *scopes]:
        write_forms(record)
    rs = {"schemaVersion": "3.0", "document": {"id": legal["id"], "language": legal["language"]}, "entities": entities, "facts": facts,
          "scopes": scopes, "rules": items}
    assert list(rule_set_validator().iter_errors(rs)) == [], "the fixture must be valid Rule JSON 3.0: the checks are about meaning"
    return rs


def codes(rs, legal=ORDINANCE):
    out: dict = {}
    for f in validate(rs, legal).findings:
        if f["category"] in ("potential_issue", "invalid_logic"):
            out.setdefault(f.get("rule") or f.get("path"), set()).add(f["code"])
    return out


def rule(rule_id, subject, src, text="Satz.", modality="must", **body):
    return {"id": rule_id, "type": "requirement", "src": [src] if isinstance(src, str) else src, "subject": subject,
            "modality": modality, "text": text, **body}


def cmp(op, fact, value, unit):
    return {"op": op, "args": [{"fact": fact}, {"value": value, "unit": unit}]}


HEATED = rule("r-2-4", "bootshaus", "doc/par-2/abs-4",
              reading={"modal": "muss", "conditions": ["Wenn das Bootshaus beheizt ist"], "exceptions": ["es sei denn, eine Brandwand ist vorhanden"]},
              when={"fact": "bootshaus.beheizt"}, require=cmp(">=", "bootshaus.uferabstand", 5, "m"),
              exceptions=[{"when": {"fact": "bootshaus.brandwand"}, "effect": "not_applicable", "src": "doc/par-2/abs-4"}])
LOGBOOK = rule("r-2-1", "wartungsbuch", "doc/par-2/abs-1", actor="Betreiber",
               reading={"modal": "legt … vor", "conditions": ["auf Verlangen"]},
               when={"fact": "wartungsbuch.von_hafenbehoerde_verlangt"},
               require={"action": "Wartungsbuch vorlegen", "id": "vorlage", "to": "Hafenbehörde"})
STORAGE = rule("r-2-2", "ruderboot", "doc/par-2/abs-2", modality="must_not", reading={"modal": "dürfen nicht"},
               forbid=cmp(">", "ruderboot.tage_ohne_sichtpruefung", 30, "d"))
WEIGHT = rule("r-2-3", "bootswagen", "doc/par-2/abs-3", modality="must_not", reading={"modal": "darf … nicht überschreiten"},
              forbid=cmp(">", "bootswagen.gewicht", 400, "kg"))
KAYAKS = rule("r-2-6", "kajak", "doc/par-2/abs-6", modality="may",
              reading={"modal": "ist zulässig", "conditions": ["wenn der Fluchtweg frei bleibt"]},
              when={"fact": "kajak.fluchtweg_frei"}, require={"fact": "kajak.im_vorraum_abgestellt"})
WINCH = rule("r-2-7", "bootshaus", "doc/par-2/abs-7", reading={"modal": "muss"},
             require=cmp("<=", "bootshaus.slipanlage.tage_seit_windenpruefung", 365, "d"))
LENGTH = {"id": "d-2-5", "type": "definition", "src": ["doc/par-2/abs-5"], "defines": "bootshaus.laenge",
          "means": {"op": "-", "args": [{"fact": "bootshaus.gesamtlaenge"}, {"fact": "bootshaus.dachueberstand"}]},
          "text": "Dachüberstände bis 0,50 m bleiben bei der Länge außer Betracht."}
SCOPE = {"id": "s-1", "governs": "document", "subject": "bootshaus",
         "src": ["doc/par-1/abs-1", "doc/par-1/abs-2", "doc/par-1/abs-2/nr-1", "doc/par-1/abs-2/nr-2"],
         "reading": {"exclusions": ["Schwimmstege", "Bootshäuser, die kürzer als 4 m sind und keinen Stromanschluss haben"]},
         "unless": [{"fact": "bootshaus.ist_schwimmsteg", "src": "doc/par-1/abs-2/nr-1"},
                    {"op": "and", "src": "doc/par-1/abs-2/nr-2", "args": [cmp("<", "bootshaus.laenge", 4, "m"),
                                                                           {"op": "not", "args": [{"fact": "bootshaus.stromanschluss"}]}]}],
         "text": "Gilt für Bootshäuser, nicht für Schwimmstege und kurze Bootshäuser ohne Stromanschluss."}
FIDELITY_CODES = {"quote_not_in_source", "quote_outside_sources", "condition_not_grounded", "condition_not_in_logic",
                  "condition_only_as_question", "exception_not_in_logic", "modality_wording", "convention_as_duty",
                  "exclusion_unresolved", "boolean_for_object", "inverted_limit", "negated_prohibition", "known_relation",
                  "condition_as_requirement"}


def changed(base, **changes):
    out = copy.deepcopy(base)
    for key, value in changes.items():
        if value is None:
            out.pop(key, None)
        else:
            out[key] = value
    return out


# ── the faithful rules ────────────────────────────────────────────────────────────────────────────────────────────────
def test_rules_that_say_what_their_wording_says_have_no_fidelity_finding():
    found = codes(rules(HEATED, LOGBOOK, STORAGE, WEIGHT, KAYAKS, WINCH, LENGTH, scopes=[SCOPE]))
    assert {c for cs in found.values() for c in cs} & FIDELITY_CODES == set(), found


def test_the_write_forms_become_plain_rule_json_3_0():
    answer = copy.deepcopy(STORAGE)
    assert write_forms(answer) == ["forbid"] and "forbid" not in answer and answer["modality"] == "must_not"
    assert answer["require"] == cmp(">", "ruderboot.tage_ohne_sichtpruefung", 30, "d")  # the forbidden state, as written
    as_duty = changed(STORAGE, modality="must")  # "must" with a forbidden state is the prohibition it states
    assert write_forms(as_duty) == ["forbid", "modality"] and as_duty["modality"] == "must_not"
    there_is = rule("r", "bootshaus", "doc/par-2/abs-7", when={"op": "exists", "over": "bootshaus.slipanlage"}, require=True)
    assert write_forms(there_is) == ["exists"]
    assert there_is["when"] == {"op": ">=", "args": [{"op": "count", "over": "bootshaus.slipanlage", "as": "$item", "args": [True]}, 1]}
    both = changed(STORAGE, require=cmp("<=", "ruderboot.tage_ohne_sichtpruefung", 30, "d"))  # both keys: nothing is guessed
    assert write_forms(both) == [] and "forbid" in both


def test_a_factor_written_as_a_quantity_without_a_unit_is_the_plain_number_and_keeps_its_rule():
    """'Der Abstand muss mindestens max(360 mm; 0,15 × H) betragen': the factor 0,15 has no unit. Written as
    {"value": 0.15} it failed the schema's Quantity (which requires a unit) and the whole rule was rejected."""
    factor = {"op": "*", "args": [{"value": 0.15}, {"fact": "steg.hoehe"}]}
    answer = rule("r", "steg", "doc/par-2/abs-7", require={"op": ">=", "args": [
        {"fact": "steg.abstand"}, {"op": "max", "args": [{"value": 360, "unit": "mm"}, factor]}]})
    assert rule_validator().is_valid(answer) is False
    assert write_forms(answer) == ["unitless_value"]
    assert answer["require"]["args"][1] == {"op": "max", "args": [{"value": 360, "unit": "mm"}, {"op": "*", "args": [0.15, {"fact": "steg.hoehe"}]}]}
    assert rule_validator().is_valid(answer)
    for kept in ({"value": 3, "unit": "m"}, {"value": True}, {"value": "hoch"}, {"value": 2, "src": "doc/par-2/abs-7"}):
        untouched = rule("r", "steg", "doc/par-2/abs-7", require={"op": ">=", "args": [{"fact": "steg.abstand"}, kept]})
        assert write_forms(untouched) == [] and untouched["require"]["args"][1] == kept  # a quantity, or not a bare number


# ── the reading: quotes ───────────────────────────────────────────────────────────────────────────────────────────────
def test_a_quoted_condition_that_the_document_does_not_contain_is_an_invented_condition():
    invented = changed(HEATED, reading={"modal": "muss", "conditions": ["Wenn das Bootshaus beheizt ist", "sofern es gewerblich genutzt wird"]},
                       when={"op": "and", "args": [{"fact": "bootshaus.beheizt"}, {"fact": "bootshaus.gewerblich"}]})
    found = codes(rules(invented))["r-2-4"]
    assert "quote_not_in_source" in found and "condition_not_grounded" in found


def test_a_quote_from_another_provision_than_the_cited_one_is_reported():
    elsewhere = changed(HEATED, reading={"modal": "muss", "conditions": ["Wenn das Bootshaus beheizt ist", "wenn der Fluchtweg frei bleibt"]},
                        when={"op": "and", "args": [{"fact": "bootshaus.beheizt"}, {"fact": "kajak.fluchtweg_frei"}]})
    assert "quote_outside_sources" in codes(rules(elsewhere))["r-2-4"]


def test_quotes_may_leave_words_out_and_differ_in_case_spacing_and_quotation_marks():
    for quote in ("Wenn das Bootshaus … ist", "wenn  das bootshaus beheizt ist", "Wenn das Bootshaus [...] ist"):
        loose = changed(HEATED, reading={"modal": "muss", "conditions": [quote], "exceptions": ["es sei denn, eine Brandwand ist vorhanden"]})
        assert "quote_not_in_source" not in codes(rules(loose)).get("r-2-4", set()), quote
    assert fidelity.quoted_in("die Einstufung \"gefährlich\" hat", fidelity.wording_of(ORDINANCE).document)


def test_the_quote_checks_do_not_depend_on_the_language():
    french = {**copy.deepcopy(ORDINANCE), "language": "fr"}
    invented = changed(HEATED, reading={"modal": "muss", "conditions": ["sofern es gewerblich genutzt wird"]})
    found = codes(rules(invented, legal=french), french)["r-2-4"]
    assert "quote_not_in_source" in found
    bare = changed(LOGBOOK, when=None, reading=None)  # the word lists are German and English: no lexical finding in French
    assert "condition_not_in_logic" not in codes(rules(bare, legal=french), french).get("r-2-1", set())


# ── conditions, triggers, exceptions ──────────────────────────────────────────────────────────────────────────────────
def test_a_restriction_the_cited_wording_does_not_state_is_not_grounded():
    restricted = changed(WEIGHT, when={"fact": "bootshaus.gewerblich"})
    assert "condition_not_grounded" in codes(rules(restricted))["r-2-3"]
    protected = rule("r-2-10", "bootshaus", "doc/par-2/abs-10", modality="may",
                     when={"op": "==", "args": [{"fact": "bootshaus.lage"}, "Schutzgebiet"]}, require=cmp(">=", "bootshaus.uferabstand", 3, "m"))
    assert "condition_not_grounded" not in codes(rules(protected)).get("r-2-10", set())  # "in Schutzgebieten": an inflected class


def test_a_trigger_the_logic_does_not_hold_is_reported_with_and_without_a_reading():
    for missing in (changed(LOGBOOK, when=None, reading=None),  # no reading: the wording has a trigger, the rule no condition
                    changed(LOGBOOK, when=None, reading={"modal": "legt … vor"}),  # a reading that does not quote it
                    changed(LOGBOOK, when=None)):  # quoted, but in no place of the logic
        assert "condition_not_in_logic" in codes(rules(missing))["r-2-1"]
    assert "condition_not_in_logic" not in codes(rules(LOGBOOK)).get("r-2-1", set())


def test_a_condition_that_is_only_an_open_question_is_not_logic():
    asked = changed(LOGBOOK, when=None, reading=None, review={"ambiguities": [{"about": "condition", "text": "Wann verlangt die Behörde?"}]})
    found = codes(rules(asked))["r-2-1"]
    assert "condition_only_as_question" in found and "condition_not_in_logic" not in found
    kept = changed(asked, when={"unresolved": "auf Verlangen", "reason": "Auslöser unbestimmt"})
    assert "condition_only_as_question" not in codes(rules(kept)).get("r-2-1", set())


def test_a_condition_and_an_exception_the_reading_quotes_need_a_place_in_the_logic():
    no_exception = changed(HEATED, exceptions=None)
    assert "exception_not_in_logic" in codes(rules(no_exception))["r-2-4"]
    no_condition = changed(HEATED, when=None)
    assert "condition_not_in_logic" in codes(rules(no_condition))["r-2-4"]
    unread = changed(HEATED, reading=None, when=None, exceptions=None)  # without a reading: the conjunction and "es sei denn"
    assert "condition_not_in_logic" in codes(rules(unread))["r-2-4"]


def test_a_prohibition_may_state_the_condition_of_its_sentence_as_the_forbidden_state():
    forbidden = rule("r-2-11", "bootshaus", "doc/par-2/abs-11", modality="must_not",
                     forbid={"op": "and", "args": [{"fact": "bootshaus.vermietet"},
                                                   {"op": "any", "over": "bootshaus.maengel", "as": "$m", "args": [
                                                       {"op": "and", "args": [{"fact": "$m.offen"}, {"op": "==", "args": [{"fact": "$m.einstufung"}, "gefährlich"]}]}]}]})
    assert "condition_not_in_logic" not in codes(rules(forbidden)).get("r-2-11", set())
    dropped = rule("r-2-11", "bootshaus", "doc/par-2/abs-11", modality="must_not", forbid={"fact": "bootshaus.vermietet"})
    assert "condition_not_in_logic" in codes(rules(dropped))["r-2-11"]  # the forbidden state does not name the defect
    duty = changed(HEATED, reading=None, when=None, exceptions=None,  # a duty never holds its condition in `require`
                   require={"op": "and", "args": [{"fact": "bootshaus.beheizt"}, cmp(">=", "bootshaus.uferabstand", 5, "m")]})
    assert codes(rules(duty))["r-2-4"] & {"condition_not_in_logic", "condition_as_requirement"}


# ── modality ──────────────────────────────────────────────────────────────────────────────────────────────────────────
def test_a_permission_written_as_a_duty_and_a_recommendation_the_text_does_not_make_are_reported():
    as_duty = changed(KAYAKS, modality="must")
    assert "modality_wording" in codes(rules(as_duty))["r-2-6"]
    as_duty_unread = changed(KAYAKS, modality="must", reading=None)
    assert "modality_wording" in codes(rules(as_duty_unread))["r-2-6"]
    recommended = changed(LOGBOOK, modality="should")  # an indicative statement in a statute is a duty
    assert "modality_wording" in codes(rules(recommended))["r-2-1"]
    recommended_unread = changed(LOGBOOK, modality="should", reading=None)
    assert "modality_wording" in codes(rules(recommended_unread))["r-2-1"]
    permitted = changed(STORAGE, modality="may", forbid=None, require=cmp("<=", "ruderboot.tage_ohne_sichtpruefung", 30, "d"))
    assert "modality_wording" in codes(rules(permitted))["r-2-2"]  # "dürfen nicht" does not permit


def test_a_measuring_convention_is_a_definition_and_never_a_duty():
    as_prohibition = rule("r-2-5", "bootshaus", "doc/par-2/abs-5", modality="must_not",
                          forbid=cmp(">", "bootshaus.dachueberstand", 0.5, "m"))
    assert "convention_as_duty" in codes(rules(as_prohibition))["r-2-5"]
    assert "convention_as_duty" not in {c for cs in codes(rules(LENGTH)).values() for c in cs}
    # worded with a verb of permission, "not counted" is the prohibition the text states
    credit = rule("r-2-9", "liegezeit", "doc/par-2/abs-9", modality="must_not", forbid={"fact": "liegezeit.auf_wartefrist_angerechnet"})
    assert "convention_as_duty" not in codes(rules(credit)).get("r-2-9", set())


# ── polarity ──────────────────────────────────────────────────────────────────────────────────────────────────────────
def test_a_prohibition_that_forbids_the_permitted_side_is_reported():
    inverted = changed(WEIGHT, forbid=cmp("<=", "bootswagen.gewicht", 400, "kg"))  # forbids what the text permits
    assert "inverted_limit" in codes(rules(inverted))["r-2-3"]
    negated = changed(STORAGE, forbid={"op": "not", "args": [cmp("<=", "ruderboot.tage_ohne_sichtpruefung", 30, "d")]})
    assert "negated_prohibition" in codes(rules(negated))["r-2-2"]
    assert codes(rules(WEIGHT, STORAGE)).keys() & {"r-2-3", "r-2-2"} == set()


# ── objects ───────────────────────────────────────────────────────────────────────────────────────────────────────────
def test_a_requirement_on_another_object_reduced_to_a_yes_no_fact_is_reported():
    summarised = changed(WINCH, require={"fact": "bootshaus.slipanlage_geprueft"})
    assert "boolean_for_object" in codes(rules(summarised))["r-2-7"]
    # "muss einen Rettungsring besitzen" demands that there is one: the yes/no fact says all the sentence says
    has_one = rule("r-2-8", "bootshaus", "doc/par-2/abs-8", require={"fact": "bootshaus.rettungsring_vorhanden"})
    assert "boolean_for_object" not in codes(rules(has_one)).get("r-2-8", set())


def test_known_does_not_say_that_there_is_an_object():
    known = changed(WINCH, when={"op": "known", "args": [{"fact": "bootshaus.slipanlage"}]})
    assert "known_relation" in codes(rules(known))["r-2-7"]
    exists = changed(WINCH, when={"op": "exists", "over": "bootshaus.slipanlage"})
    assert "known_relation" not in codes(rules(exists)).get("r-2-7", set())


# ── scopes ────────────────────────────────────────────────────────────────────────────────────────────────────────────
def test_an_exclusion_kept_as_text_and_an_invented_exclusion_are_reported():
    def scope_codes(scope):
        return {f["code"] for f in validate(rules(scopes=[scope]), ORDINANCE).findings if f["category"] == "potential_issue"}
    assert scope_codes(SCOPE) & FIDELITY_CODES == set()
    kept = changed(SCOPE, unless=[SCOPE["unless"][0], {"unresolved": "Bootshäuser, die kürzer als 4 m sind …", "reason": "kein Merkmal", "src": "doc/par-1/abs-2/nr-2"}])
    assert "exclusion_unresolved" in scope_codes(kept)
    invented = changed(SCOPE, unless=[*SCOPE["unless"], {"fact": "bootshaus.gewerblich"}])
    assert {"condition_not_grounded"} <= scope_codes(invented)  # names nothing of the wording, and one more than the reading quotes
    one_fact = changed(SCOPE, unless=[SCOPE["unless"][0]])  # the reading quotes two exclusions
    assert "condition_not_in_logic" in scope_codes(one_fact)
    made_up = changed(SCOPE, reading={"exclusions": ["Schwimmstege", "Zelte"]})
    assert "quote_not_in_source" in scope_codes(made_up)


# ── an English regulation ─────────────────────────────────────────────────────────────────────────────────────────────
KIOSKS = {"schemaVersion": "2.0", "id": "kiosk-regulation", "title": "Fictional regulation on market kiosks", "documentType": "eu_regulation",
          "legalSystem": "eu", "language": "en", "structure": [
              node("doc/art-1", "article", number="1", title="Operation", children=[
                  node("doc/art-1/par-1", "paragraph", "Operators shall, on request of the market authority, provide the cleaning log."),
                  node("doc/art-1/par-2", "paragraph", "Where a kiosk has a refrigeration unit, the temperature of that unit shall not exceed 7 °C."),
                  node("doc/art-1/par-3", "paragraph", "Awnings shall be disregarded when the footprint of a kiosk is measured."),
                  node("doc/art-1/par-4", "paragraph", "A kiosk may be operated at night if it is lit."),
                  node("doc/art-1/par-5", "paragraph", "Operators keep a register of complaints.")])]}
K_ENTITIES = {"kiosk": {"label": "kiosk"}, "cleaning_log": {"label": "cleaning log"}, "refrigeration_unit": {"label": "refrigeration unit"}}
K_FACTS = {"cleaning_log.requested_by_authority": {"label": "requested by the market authority", "type": "boolean"},
           "kiosk.refrigeration_unit": {"label": "refrigeration unit", "type": "relation", "items": "refrigeration_unit"},
           "refrigeration_unit.temperature": {"label": "temperature", "type": "quantity", "unit": "°C"},
           "kiosk.footprint": {"label": "footprint", "type": "quantity", "unit": "m2"},
           "kiosk.awning_area": {"label": "awning area", "type": "quantity", "unit": "m2"},
           "kiosk.total_area": {"label": "total area", "type": "quantity", "unit": "m2"},
           "kiosk.lit": {"label": "lit", "type": "boolean"}, "kiosk.operated_at_night": {"label": "operated at night", "type": "boolean"},
           "kiosk.registered": {"label": "registered", "type": "boolean"}}
K_LOG = rule("r-1-1", "cleaning_log", "doc/art-1/par-1", actor="operator", reading={"modal": "shall", "conditions": ["on request of the market authority"]},
             when={"fact": "cleaning_log.requested_by_authority"}, require={"action": "provide the cleaning log", "id": "provide", "to": "market authority"})
K_COLD = rule("r-1-2", "kiosk", "doc/art-1/par-2", modality="must_not",
              reading={"modal": "shall not exceed", "conditions": ["Where a kiosk has a refrigeration unit"]},
              when={"op": "exists", "over": "kiosk.refrigeration_unit"}, forbid=cmp(">", "kiosk.refrigeration_unit.temperature", 7, "°C"))
K_NIGHT = rule("r-1-4", "kiosk", "doc/art-1/par-4", modality="may", reading={"modal": "may", "conditions": ["if it is lit"]},
               when={"fact": "kiosk.lit"}, require={"fact": "kiosk.operated_at_night"})
K_REGISTER = rule("r-1-5", "kiosk", "doc/art-1/par-5", actor="operator", reading={"modal": "keep"},
                  require={"evidence": "register of complaints", "id": "register"})
K_FOOTPRINT = {"id": "d-1-3", "type": "definition", "src": ["doc/art-1/par-3"], "defines": "kiosk.footprint",
               "means": {"op": "-", "args": [{"fact": "kiosk.total_area"}, {"fact": "kiosk.awning_area"}]}, "text": "Awnings are disregarded."}


def k_codes(*items):
    return codes(rules(*items, legal=KIOSKS, entities=K_ENTITIES, facts=K_FACTS), KIOSKS)


def test_the_same_checks_hold_for_an_english_regulation():
    found = k_codes(K_LOG, K_COLD, K_NIGHT, K_REGISTER, K_FOOTPRINT)
    assert {c for cs in found.values() for c in cs} & FIDELITY_CODES == set(), found
    assert "condition_not_in_logic" in k_codes(changed(K_LOG, when=None, reading=None))["r-1-1"]  # "on request"
    assert "condition_not_in_logic" in k_codes(changed(K_COLD, when=None, reading=None))["r-1-2"]  # "Where a kiosk has …"
    assert "condition_not_grounded" in k_codes(changed(K_REGISTER, when={"fact": "kiosk.lit"}))["r-1-5"]
    assert "modality_wording" in k_codes(changed(K_NIGHT, modality="must"))["r-1-4"]  # "may" is no duty
    assert "modality_wording" in k_codes(changed(K_REGISTER, modality="should", reading=None))["r-1-5"]  # indicative: a duty
    as_duty = rule("r-1-3", "kiosk", "doc/art-1/par-3", modality="must_not", forbid=cmp(">", "kiosk.awning_area", 0, "m2"))
    assert "convention_as_duty" in k_codes(as_duty)["r-1-3"]
    assert "inverted_limit" in k_codes(changed(K_COLD, forbid=cmp("<=", "kiosk.refrigeration_unit.temperature", 7, "°C")))["r-1-2"]


@pytest.mark.parametrize("text, language, kinds", [
    ("der betreiber legt auf verlangen der behörde das buch vor.", "de", ["trigger"]),
    ("erforderlichenfalls führt der betreiber ein verzeichnis.", "de", ["trigger"]),
    ("ist das tor höher als 3 m, so muss es gesichert sein.", "de", ["condition"]),
    ("das tor muss gesichert sein, es sei denn, es ist verriegelt.", "de", ["exception"]),
    ("das tor muss auch dann gesichert sein, wenn es klein ist.", "de", ["condition"]),
    ("das tor muss gesichert sein.", "de", []),
    ("operators shall, upon reasoned request, provide the log.", "en", ["trigger"]),
    ("where necessary, operators shall keep a register.", "en", ["trigger"]),
    ("the gate shall be locked unless it is guarded.", "en", ["exception"]),
    ("the gate shall be locked.", "en", []),
])
def test_conditions_triggers_and_exceptions_are_found_in_a_sentence(text, language, kinds):
    assert [kind for kind, _, _ in fidelity._clauses(text, language)] == kinds
