"""What the live comparison of 2026-12-12 changed in the extraction (prompt 18), on an invented reading-room ordinance:
the alternative written as a second rule, the qualifier of a demanded object, the relation a rule reads as a path, the
value lists of one enum, and a correction that replaces an invalid rule."""

from __future__ import annotations

import copy

from odos.llm.extraction import correction, prompt
from odos.llm.extraction.vocabulary import Part, merge
from odos.rule_json.validate import validate

from .test_v3_fidelity import node, rule

LEGAL = {"schemaVersion": "2.0", "id": "lesesaalordnung", "title": "Fiktive Lesesaalordnung", "documentType": "de_legislation",
         "legalSystem": "de", "language": "de", "structure": [
             node("doc/par-1", "section", number="1", title="Zugang", children=[
                 node("doc/par-1/abs-1", "subsection", "Jeder Lesesaal muss einen stufenlosen Zugang haben. Sofern der Zugang eines "
                                                       "Lesesaals nicht stufenlos ist, muss die Rampe davor mindestens 120 cm breit sein."),
                 node("doc/par-1/abs-2", "subsection", "Die Tragfähigkeit des Regals muss durch ein regalbezogenes Gutachten mit Nummer belegt sein."),
                 node("doc/par-1/abs-3", "subsection", "Die Differenz zwischen der größten Fachhöhe und der kleinsten Fachhöhe darf 4 cm nicht überschreiten.")])]}
ENTITIES = {"lesesaal": {"label": "Lesesaal"}, "rampe": {"label": "Rampe"}, "regal": {"label": "Regal"}, "gutachten": {"label": "Gutachten"},
            "fach": {"label": "Fach"}}
FACTS = {"lesesaal.zugang_stufenlos": {"label": "stufenloser Zugang", "type": "boolean"},
         "lesesaal.rampe": {"label": "Rampe", "type": "relation", "items": "rampe"},
         "rampe.breite": {"label": "Breite", "type": "quantity", "unit": "cm"},
         "regal.gutachten": {"label": "Gutachten zur Tragfähigkeit", "type": "collection", "items": "gutachten"},
         "gutachten.nummer": {"label": "Nummer", "type": "text"},
         "gutachten.regalbezogen": {"label": "regalbezogen", "type": "boolean"},
         "regal.faecher": {"label": "Fächer", "type": "collection", "items": "fach"},
         "fach.fachhoehe": {"label": "Fachhöhe", "type": "quantity", "unit": "cm"}}
S1 = {"element": "doc/par-1/abs-1", "sentence": "doc/par-1/abs-1/s1"}
LEGAL["sentences"] = [{"id": "doc/par-1/abs-1/s1", "ranges": [{"elementId": "doc/par-1/abs-1", "start": 0, "end": 51}]},
                      {"id": "doc/par-1/abs-1/s2", "ranges": [{"elementId": "doc/par-1/abs-1", "start": 52, "end": 163}]}]
STEPLESS = rule("r-1-1", "lesesaal", "doc/par-1/abs-1", reading={"modal": "muss … haben"}, require={"fact": "lesesaal.zugang_stufenlos"})
RAMP = rule("r-1-1b", "lesesaal", "doc/par-1/abs-1", reading={"modal": "muss", "conditions": ["Sofern der Zugang eines Lesesaals nicht stufenlos ist"]},
            when={"op": "not", "args": [{"fact": "lesesaal.zugang_stufenlos"}]},
            require={"op": ">=", "args": [{"fact": "lesesaal.rampe.breite"}, {"value": 120, "unit": "cm"}]})
MERGED = copy.deepcopy(STEPLESS) | {"exceptions": [{"when": RAMP["when"], "effect": "replace", "require": RAMP["require"], "src": "doc/par-1/abs-1"}],
                                    "reading": {"modal": "muss … haben", "exceptions": ["Sofern der Zugang eines Lesesaals nicht stufenlos ist"]}}
SOME = {"op": ">=", "args": [{"op": "count", "over": "regal.gutachten", "as": "$g", "args": [True]}, 1]}
PROOF = rule("r-1-2", "regal", "doc/par-1/abs-2", reading={"modal": "muss … belegt sein"},
             require={"op": "and", "args": [SOME, {"op": "all", "over": "regal.gutachten", "as": "$g", "args": [{"op": "known", "args": [{"fact": "$g.nummer"}]}]}]})
PROOF_OF_THE_SHELF = copy.deepcopy(PROOF)
PROOF_OF_THE_SHELF["require"]["args"][1]["args"] = [{"op": "and", "args": [{"op": "known", "args": [{"fact": "$g.nummer"}]}, {"fact": "$g.regalbezogen"}]}]
SPREAD = rule("r-1-3", "regal", "doc/par-1/abs-3", modality="must_not", reading={"modal": "darf … nicht überschreiten"},
              require={"op": ">", "args": [{"op": "-", "args": [{"op": "max", "over": "regal.faecher", "as": "$f", "args": [{"fact": "$f.fachhoehe"}]},
                                                                 {"op": "min", "over": "regal.faecher", "as": "$f", "args": [{"fact": "$f.fachhoehe"}]}]},
                                           {"value": 4, "unit": "cm"}]})


def codes(*rules):
    rs = {"schemaVersion": "3.0", "document": {"id": "lesesaalordnung", "language": "de"}, "entities": ENTITIES, "facts": FACTS,
          "rules": copy.deepcopy(list(rules))}
    out: dict = {}
    for f in validate(rs, LEGAL).findings:
        if f["category"] in ("potential_issue", "invalid_logic"):
            out.setdefault(f.get("rule"), set()).add(f["code"])
    return out


def test_a_rule_that_applies_exactly_where_another_is_not_met_is_reported_on_that_other_rule():
    found = codes(STEPLESS, RAMP)
    assert "alternative_as_rule" in found["r-1-1"] and "alternative_as_rule" not in found.get("r-1-1b", set())
    assert "alternative_as_rule" in correction.CORRECTABLE and "alternative_as_rule" in correction.COMPLETING


def test_the_unmet_case_as_a_replace_exception_is_valid_and_ends_the_finding():
    found = codes(MERGED)
    assert not found.get("r-1-1", set()) & {"alternative_as_rule", "exception_negates_requirement"}
    assert correction.adds_only(STEPLESS, MERGED)  # the correction that states it keeps the requirement and adds the exception
    released = copy.deepcopy(MERGED)
    released["exceptions"][0] = {"when": RAMP["when"], "effect": "not_applicable", "src": "doc/par-1/abs-1"}
    assert "exception_negates_requirement" in codes(released)["r-1-1"]  # released where it is violated: never violated


def test_two_names_of_one_state_are_recognised_and_a_remedial_duty_about_something_else_is_not():
    facts = {**FACTS, "lesesaal.hat_stufenlosen_zugang": {"label": "hat stufenlosen Zugang", "type": "boolean"},
             "lesesaal.beheizt": {"label": "beheizt", "type": "boolean"}}
    def found(condition):
        rs = {"schemaVersion": "3.0", "document": {"id": "lesesaalordnung", "language": "de"}, "entities": ENTITIES, "facts": facts,
              "rules": [copy.deepcopy(STEPLESS), {**copy.deepcopy(RAMP), "when": {"op": "not", "args": [{"fact": condition}]}}]}
        return {f["code"] for f in validate(rs, LEGAL).findings if f.get("rule") == "r-1-1"}
    assert "alternative_as_rule" in found("lesesaal.hat_stufenlosen_zugang")
    assert "alternative_as_rule" not in found("lesesaal.beheizt")


def test_a_qualifier_of_the_demanded_object_that_the_logic_lacks_is_reported():
    assert "qualifier_not_in_logic" in codes(PROOF)["r-1-2"]
    assert "qualifier_not_in_logic" not in codes(PROOF_OF_THE_SHELF).get("r-1-2", set())
    assert correction.adds_only(PROOF, PROOF_OF_THE_SHELF)  # one more criterion inside `all`
    # "größte", "kleinste" are what `max` and `min` state
    assert "qualifier_not_in_logic" not in codes(SPREAD).get("r-1-3", set())
    # the word pattern alone asks for no correction; a second reading that confirms it does
    finding = next(f for f in validate({"schemaVersion": "3.0", "document": {"id": "lesesaalordnung", "language": "de"}, "entities": ENTITIES,
                                        "facts": FACTS, "rules": [copy.deepcopy(PROOF)]}, LEGAL).findings if f["code"] == "qualifier_not_in_logic")
    rs = {"rules": [PROOF], "scopes": []}
    assert not [p for p in correction.problems([finding], [], rs) if p["code"] == "qualifier_not_in_logic"]
    claim = {"rule": "r-1-2", "defect": "missing_requirement", "quote": "regalbezogenes Gutachten", "path": "require", "explain": "…"}
    [problem] = [p for p in correction.problems([finding], [], rs, [claim]) if p["code"] == "qualifier_not_in_logic"]
    assert problem["confirmed"] is True


def test_the_merge_declares_a_relation_a_rule_reads_as_a_path_and_nothing_for_a_bare_fact_of_another_object():
    facts = {k: v for k, v in FACTS.items() if k != "lesesaal.rampe"}
    bare = rule("r-1-9", "lesesaal", "doc/par-1/abs-1", require={"op": ">=", "args": [{"fact": "rampe.breite"}, {"value": 120, "unit": "cm"}]})
    merged = merge([Part("doc/par-1", 0, dict(ENTITIES), dict(facts), [], [copy.deepcopy(RAMP), bare])])
    assert merged.facts["lesesaal.rampe"] == {"label": "Rampe", "type": "relation", "items": "rampe"}
    assert merged.implied_relations == [{"relation": "lesesaal.rampe", "items": "rampe", "rule": "r-1-1b"}]
    by_id = {r["id"]: r for r in merged.rules}
    assert "lesesaal.rampe" in by_id["r-1-1b"]["review"]["ambiguities"][-1]["text"] and "review" not in by_id["r-1-9"]
    # a path whose last step is no fact of that entity names nothing the system could declare
    odd = rule("r-1-8", "lesesaal", "doc/par-1/abs-1", require={"fact": "lesesaal.rampe.farbe"})
    assert "lesesaal.rampe" not in merge([Part("doc/par-1", 0, dict(ENTITIES), dict(facts), [], [odd])]).facts


def test_enums_of_one_term_share_their_values_and_other_enums_do_not():
    facts = {"regal.lastklasse": {"label": "Lastklasse", "type": "enum", "values": ["L1", "L2", "L3"]},
             "fach.lastklasse": {"label": "Lastklasse", "type": "enum", "values": ["L3"]},
             "fach.farbe": {"label": "Farbe", "type": "enum", "values": ["rot"]},
             "regal.farbe": {"label": "Regalfarbe", "type": "enum", "values": ["blau"]}}
    merged = merge([Part("doc/par-1", 0, dict(ENTITIES), facts, [], [])])
    assert merged.facts["fach.lastklasse"]["values"] == ["L3", "L1", "L2"] and merged.facts["regal.lastklasse"]["values"] == ["L1", "L2", "L3"]
    assert merged.facts["fach.farbe"]["values"] == ["rot"] and merged.facts["regal.farbe"]["values"] == ["blau"]
    assert merged.shared_values == [{"facts": ["fach.lastklasse", "regal.lastklasse"], "values": ["L1", "L2", "L3"], "widened": ["fach.lastklasse"]}]


def test_prompt_18_names_the_four_structures_with_invented_examples():
    assert prompt.PROMPT_VERSION == "18"
    for phrase in ("`replace` exception of that requirement", "which kind of the demanded object", "every value the document names",
                   "`cases` without `else`", "never a bare `akku.ladezustand`"):
        assert phrase in prompt.INSTRUCTIONS
    assert "effect `replace`" in prompt.CORRECTION


def test_a_table_of_cases_without_default_in_a_rule_without_condition_is_reported():
    table = rule("r-1-4", "regal", "doc/par-1/abs-3", reading={"modal": "muss"}, require={"cases": [
        {"when": {"op": ">", "args": [{"op": "count", "over": "regal.faecher", "as": "$f", "args": [True]}, 6]},
         "then": {"op": ">=", "args": [{"op": "count", "over": "regal.gutachten", "as": "$g", "args": [True]}, 1]}}]})
    assert "cases_without_default" in codes(table)["r-1-4"]
    covered = copy.deepcopy(table) | {"when": table["require"]["cases"][0]["when"]}
    assert "cases_without_default" not in codes(covered).get("r-1-4", set())
    assert correction.adds_only(table, covered)  # the condition is an addition: every case stays
    with_default = copy.deepcopy(table)
    with_default["require"]["else"] = True
    assert "cases_without_default" not in codes(with_default).get("r-1-4", set())
    assert "cases_without_default" in correction.CORRECTABLE and "cases_without_default" in correction.COMPLETING
    # the covering condition reads what the cases' conditions read: asked for by this finding, refused without it;
    # a fact the cases only require stays out of the condition
    assert correction.condition_regression(table, covered, {"cases_without_default"}, FACTS) is None
    assert "moves what the rule requires" in correction.condition_regression(table, covered, {"vague_fact"}, FACTS)
    emptied = copy.deepcopy(table) | {"when": table["require"]["cases"][0]["then"]}
    assert "moves what the rule requires" in correction.condition_regression(table, emptied, {"cases_without_default"}, FACTS)


def test_a_correction_keeps_the_relation_it_declares_for_a_path_whose_last_step_another_part_declares():
    # `regal.raum` is declared by the correction; `lesesaal.zugang_stufenlos` by another part: the relation is still used
    facts = {"regal.raum": {"label": "Lesesaal", "type": "relation", "items": "lesesaal"}}
    assert correction._path_relations("regal.raum.zugang_stufenlos", facts) == {"regal.raum"}
    assert correction._path_relations("regal.raum.zugang_stufenlos", {}) == set()
    part = Part("doc/par-1", 0, {"regal": ENTITIES["regal"]}, dict(facts), [],
                [rule("r-1-5", "regal", "doc/par-1/abs-2", require={"fact": "regal.raum.zugang_stufenlos"})])
    used, entities = correction._used_names(part)
    assert "regal.raum" in used and {"regal", "lesesaal"} <= entities


def test_the_source_check_is_told_to_look_for_the_kind_of_the_demanded_object():
    from odos.llm.extraction import verification
    assert "which kind of the demanded object" in verification.DEFECTS["missing_requirement"]


def test_a_valid_correction_of_an_invalid_rule_may_bring_a_question_about_the_wording_but_no_vague_fact():
    assert {"condition_not_in_logic", "condition_not_grounded"} <= correction.QUESTIONS
    assert "boolean_for_object" not in correction.QUESTIONS and correction.QUESTIONS <= correction.LEXICAL


def test_a_relation_the_rules_only_count_or_read_from_the_other_end_becomes_a_collection():
    facts = {**FACTS, "regal.gutachten": {"label": "Gutachten", "type": "relation", "items": "gutachten"},
             "regal.lesesaal": {"label": "Lesesaal", "type": "relation", "items": "lesesaal"}}
    counted = rule("r-1-6", "regal", "doc/par-1/abs-2", require=SOME)
    from_the_other_end = rule("r-1-7", "gutachten", "doc/par-1/abs-2", when={"rule": "r-1-6", "is": "applicable", "for": "regal.gutachten"},
                              require={"fact": "gutachten.regalbezogen"})
    through = rule("r-1-8", "regal", "doc/par-1/abs-1", require={"fact": "regal.lesesaal.zugang_stufenlos"})
    merged = merge([Part("doc/par-1", 0, dict(ENTITIES), dict(facts), [], [counted, from_the_other_end, through])])
    assert merged.facts["regal.gutachten"]["type"] == "collection" and merged.facts["regal.lesesaal"]["type"] == "relation"
    assert merged.relations_as_sets == [{"fact": "regal.gutachten", "rules": ["r-1-6", "r-1-7"]}]
    assert "collection" in next(r for r in merged.rules if r["id"] == "r-1-6")["review"]["notes"][-1]
    # one rule that reads the object's fact keeps the relation: it speaks of the one object
    single = rule("r-1-9", "regal", "doc/par-1/abs-2", require={"op": "known", "args": [{"fact": "regal.gutachten.nummer"}]})
    kept = merge([Part("doc/par-1", 0, dict(ENTITIES), dict(facts), [], [counted, single])])
    assert kept.facts["regal.gutachten"]["type"] == "relation" and kept.relations_as_sets == []


def test_a_path_through_an_entity_of_the_vocabulary_is_declared_with_what_the_vocabulary_knows():
    """Another part declared `lesesaal` and its fact; this part reads it from a shelf through `regal.lesesaal.…` and
    declares nothing: the entity and the fact come from the vocabulary, the relation is declared by the system."""
    from odos.llm.extraction.vocabulary import Vocabulary
    vocabulary = Vocabulary(entities={"lesesaal": {"label": "Lesesaal"}},
                            facts={"lesesaal.zugang_stufenlos": {"label": "stufenloser Zugang", "type": "boolean"}})
    reads = rule("r-1-8", "regal", "doc/par-1/abs-1", require={"fact": "regal.lesesaal.zugang_stufenlos"})
    merged = merge([Part("doc/par-1", 0, {"regal": {"label": "Regal"}}, {}, [], [reads])], vocabulary)
    assert merged.facts["regal.lesesaal"] == {"label": "Lesesaal", "type": "relation", "items": "lesesaal"}
    assert {"lesesaal", "lesesaal.zugang_stufenlos"} <= set(merged.from_vocabulary)
    ruleset = {"schemaVersion": "3.0", "document": {"id": "x", "title": "x", "language": "de"}, "entities": merged.entities,
               "facts": merged.facts, "rules": merged.rules}
    assert not [f for f in validate(ruleset).findings if f["category"] == "invalid_logic"]
    # nothing is taken for a step the vocabulary does not know as an entity with that fact
    unknown = rule("r-1-9", "regal", "doc/par-1/abs-1", require={"fact": "regal.keller.trocken"})
    assert "regal.keller" not in merge([Part("doc/par-1", 0, {"regal": {"label": "Regal"}}, {}, [], [unknown])], vocabulary).facts


def test_a_qualifier_of_the_subject_at_the_start_of_a_sentence_is_reported():
    """"Jede öffentliche Leseecke muss …": the determiner opens the sentence (upper case). The rule is written for every
    Leseecke; without the qualifier in the logic it is evaluated for the ones that are not public too."""
    legal = {**LEGAL, "structure": [node("doc/par-2", "section", number="2", title="Leseecken", children=[
        node("doc/par-2/abs-1", "subsection", "Jede öffentliche Leseecke muss eine Leselampe haben. Ein zweiter Stuhl ist nicht erforderlich.")])]}
    legal.pop("sentences", None)
    entities = {"leseecke": {"label": "Leseecke"}}
    facts = {"leseecke.hat_leselampe": {"label": "hat Leselampe", "type": "boolean"},
             "leseecke.oeffentlich": {"label": "öffentlich", "type": "boolean"}}

    def found(r):
        rs = {"schemaVersion": "3.0", "document": {"id": "lesesaalordnung", "language": "de"}, "entities": entities, "facts": facts,
              "rules": [r]}
        return [f["message"] for f in validate(rs, legal).findings if f["code"] == "qualifier_not_in_logic"]

    lamp = rule("r-2-1", "leseecke", "doc/par-2/abs-1", reading={"modal": "muss … haben"}, require={"fact": "leseecke.hat_leselampe"})
    [message] = found(lamp)
    assert "öffentliche Leseecke" in message and "zweiter" not in message  # an ordinal says nothing about the kind of object
    assert not found({**lamp, "when": {"fact": "leseecke.oeffentlich"}})
