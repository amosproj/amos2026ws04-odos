"""Safe repairs of an answer (`odos.llm.extraction.recovery`), read through `finalize` as the extraction does.

Every repair has a counterpart that looks alike and leaves a doubt: there nothing is changed, and the rule is rejected or
reported. The document is invented (a library that lends tools)."""

from __future__ import annotations

from dataclasses import replace

import pytest

from odos.llm.extraction import recovery
from odos.llm.extraction.runner import _wave_vocabulary, extract_document, finalize
from odos.llm.extraction.vocabulary import Part, Vocabulary, merge
from odos.rule_json import model, schemas

from .test_v3_extraction import Fake
from .records import document

PART, P = "doc/par-1", "doc/par-1/abs-1"
ENTITIES = {"geraet": {"label": "Gerät"}, "ausweis": {"label": "Ausweis"}}
FACTS = {
    "geraet.gewicht": {"label": "Gewicht", "type": "quantity", "unit": "kg"},
    "geraet.geprueft": {"label": "geprüft", "type": "boolean"},
    "geraet.elektrisch": {"label": "elektrisch", "type": "boolean"},
    "geraet.inventarnummer": {"label": "Inventarnummer", "type": "text"},
    "geraet.klasse": {"label": "Geräteklasse", "type": "enum", "values": ["1", "2"]},
    "geraet.teile": {"label": "Teile", "type": "collection", "items": "teil"},
}
CHECKED = {"fact": "geraet.geprueft"}
ELECTRIC = {"fact": "geraet.elektrisch"}


def heavier(kg, op=">"):
    return {"op": op, "args": [{"fact": "geraet.gewicht"}, {"value": kg, "unit": "kg"}]}


def rule(text="Geräte sind zu prüfen.", rule_id="r-1", **parts):
    return {"id": rule_id, "type": "requirement", "src": [P], "reading": {"modal": "sind"}, "subject": "geraet", "modality": "must",
            "require": CHECKED, "text": text, **parts}


def read(*rules, facts=None, scopes=(), known=None, entities=None):
    """(accepted rules by ID, rejected, notes, declared facts) of an answer."""
    data = {"entities": entities or ENTITIES, "facts": {**FACTS, **(facts or {})}, "scopes": list(scopes), "rules": list(rules)}
    part, rejected, notes = finalize(data, data["rules"], PART, 0, {P, f"{P}/nr-1", f"{P}/nr-2"}, known)
    for accepted in part.rules:
        assert not list(schemas.rule_validator().iter_errors(accepted)), accepted
    return {r["id"]: r for r in part.rules}, rejected, notes, part


def kinds(notes):
    return [n["kind"] for n in notes["repairs"]]


def open_points(accepted):
    return [a["text"] if isinstance(a, dict) else a for a in accepted["review"].get("ambiguities", [])]


# ── the form ──────────────────────────────────────────────────────────────────────────────────────────────────────────
def test_what_stands_without_its_list_is_the_only_entry_of_it():
    accepted, rejected, notes, _ = read(rule(
        src=P, require={"op": "not", "args": ELECTRIC}, review={"ambiguities": "Gilt das auch für Leihteile?"},
        exceptions={"when": ELECTRIC, "effect": "not_applicable", "text": "ausgenommen elektrische"}))
    kept = accepted["r-1"]
    assert not rejected and kinds(notes) == ["single_item"]
    assert kept["src"] == [P] and kept["require"]["args"] == [ELECTRIC] and kept["exceptions"][0]["when"] == ELECTRIC
    assert kept["review"]["ambiguities"] == ["Gilt das auch für Leihteile?"]


def test_an_expression_cites_one_source_and_the_rule_the_others():
    whole = {**heavier(20, "<="), "src": [P, {"element": f"{P}/nr-1"}]}
    apart = {**heavier(20, "<="), "src": [f"{P}/nr-1", f"{P}/nr-2"]}
    accepted, _, notes, _ = read(rule(require=whole), rule(rule_id="r-2", require=apart))
    assert kinds(notes) == ["node_sources", "node_sources"]
    assert accepted["r-1"]["require"]["src"] == P and {"element": f"{P}/nr-1", "role": "reference"} in accepted["r-1"]["src"]
    # neither contains the other: no one source stands for both, and nothing the answer cites is lost
    assert "src" not in accepted["r-2"]["require"] and {s.element for s in model.sources(accepted["r-2"]["src"])} == {P, f"{P}/nr-1", f"{P}/nr-2"}
    # as wording of the rule itself, text of another provision would put the rule under the scopes of that provision
    assert model.primary_elements(accepted["r-2"]) == [P]


def test_the_names_the_document_uses_for_its_elements_and_an_unlisted_heading_are_read():
    accepted, rejected, notes, _ = read(rule(src=[{"elementId": P, "sentenceId": f"{P}/satz-1"}],
                                             review={"ambiguities": [{"about": "Zeitpunkt", "text": "Vor der Ausgabe?"}]}))
    assert not rejected and set(kinds(notes)) == {"source_keys", "open_point_heading"}
    assert accepted["r-1"]["src"] == [{"element": P, "sentence": f"{P}/satz-1"}]
    assert accepted["r-1"]["review"]["ambiguities"] == [{"about": "other", "text": "Vor der Ausgabe?"}]


def test_a_detail_the_format_has_no_place_for_stays_in_the_label_and_is_asked_about():
    accepted, rejected, notes, _ = read(rule("Quittungen sind zwei Jahre aufzubewahren.", require={"evidence": "Quittung", "id": "quittung", "for": "P2Y"}))
    assert not rejected and kinds(notes) == ["detail_in_label"]
    assert accepted["r-1"]["require"] == {"evidence": "Quittung (for: P2Y)", "id": "quittung"}
    assert "kept in this label" in open_points(accepted["r-1"])[0]


@pytest.mark.parametrize("broken", [
    {"type": "definition", "defines": "geraet.gewicht", "means": {"op": ["<="], "args": [{"fact": "geraet.gewicht"}, 20]}},
    {"when": {"op": ">", "args": [{"fact": "geraet.gewicht"}, {"value": 20, "unit": ["kg"]}]},
     "exceptions": [{"when": heavier(20, "<="), "effect": "replace", "require": ELECTRIC, "text": "sonst"}]},
    {"subject": ["geraet", "ausweis"], "require": {"fact": "sauber"}},
])
def test_a_value_of_a_wrong_type_costs_only_its_own_rule(broken):
    accepted, rejected, _, _ = read(rule(**broken), rule(rule_id="r-2"), facts={"sauber": {"label": "sauber", "type": "boolean"}})
    assert set(accepted) == {"r-2"} and [r["id"] for r in rejected] == ["r-1"] and rejected[0]["reasons"]


def test_a_scope_whose_name_is_no_text_costs_only_the_scope():
    text = "Geräte sind zu prüfen."
    scope = {"id": ["s-1"], "governs": "document", "src": [P], "text": text}
    data = {"entities": ENTITIES, "facts": FACTS, "scopes": [scope], "rules": [rule(text)]}
    result = extract_document(document(text), client=Fake({PART: [data]}), max_workers=1)
    assert [r["id"] for r in result.rules] == ["r-1"] and [(r["kind"], r["id"]) for r in result.rejected] == [("scope", None)]


def test_a_group_of_one_condition_is_that_condition_whatever_the_review_field_holds():
    accepted, rejected, _, _ = read(rule(require={"op": "and", "args": [CHECKED]}, review={"ambiguities": None}))
    assert not rejected and accepted["r-1"]["require"] == CHECKED and "single operand" in open_points(accepted["r-1"])[0]


def test_a_time_limit_without_the_event_it_runs_from_is_rejected_with_what_is_missing():
    rules, rejected, _, _ = read(rule(require={"id": "pruefung", "action": "Gerät prüfen", "within": "P3M"}))
    assert not rules and rejected[0]["reasons"] == ["require: 'within' needs 'from'"]


def test_an_unknown_form_is_still_rejected_with_its_place():
    accepted, rejected, notes, _ = read(rule(require={"formula": "gewicht < 20"}))
    assert not accepted and not notes["repairs"] and rejected[0]["id"] == "r-1" and "require" in " ".join(rejected[0]["reasons"])


DEFINED = {"id": "d-1", "type": "definition", "defines": "geraet.gewicht", "text": "Gewicht", "src": [P], "review": {"status": "draft"}}


@pytest.mark.parametrize("record, reason", [
    ({**rule(), "forbid": {"fact": "geraet.beschaedigt"}}, "a sentence with a prohibition and a duty is two rules"),
    ({**DEFINED, "exceptions": [{"when": ELECTRIC, "effect": "not_applicable", "text": "elektrisch", "src": P}]}, "is part of `means`"),
    (rule(require={"op": "==", "args": [{"fact": "$teil"}, 2]}), "compare a fact of it"),
])
def test_the_reason_of_a_rejection_says_how_the_record_is_to_be_written(record, reason):
    reasons = [schemas.describe_schema_error(e) for e in schemas.rule_validator().iter_errors({**record, "review": {"status": "draft"}})]
    assert any(reason in r for r in reasons), reasons


# ── a limit written as a definition ───────────────────────────────────────────────────────────────────────────────────
@pytest.mark.parametrize("modal, repaired", [("ist zu begrenzen", True), ("muss", True), ("darf nicht", False), ("ist", False), (None, False)])
def test_a_limit_on_a_fact_defines_nothing_and_under_a_duty_is_the_requirement(modal, repaired):
    limit = {"id": "d-1", "type": "definition", "src": [P], "defines": "geraet.gewicht", "means": heavier(20, "<="),
             "text": "Das Gewicht ist auf 20 kg zu begrenzen.", **({"reading": {"modal": modal}} if modal else {})}
    accepted, _, notes, _ = read(limit)
    assert ("limit_as_definition" in kinds(notes)) is repaired
    if repaired:
        kept = accepted["d-1"]
        assert kept["type"] == "requirement" and kept["modality"] == "must" and kept["subject"] == "geraet" and kept["require"] == heavier(20, "<=")
        assert "means" not in kept and "defines" not in kept and "definition of geraet.gewicht" in open_points(kept)[0]
    else:
        assert "d-1" not in accepted or accepted["d-1"]["type"] == "definition"  # left as written, for the checks


# ── the case of an exception outside the rule's own condition ─────────────────────────────────────────────────────────
STATED = {"geraet.gewicht_angegeben": {"label": "Gewicht angegeben", "type": "boolean"}, "geraet.hinweis_leicht": {"label": "Hinweis „leicht“", "type": "boolean"}}


@pytest.mark.parametrize("effect, case, repaired", [
    ("replace", heavier(20, "<="), True),
    ("replace", heavier(30), False),         # a case inside the rule's own: an ordinary exception
    ("alternative", heavier(20, "<="), False),
    ("not_applicable", heavier(20, "<="), False),
])
def test_a_rule_for_one_case_with_the_other_as_its_exception_covers_both(effect, case, repaired):
    text = "Das Gewicht ist anzugeben, wenn es 20 kg übersteigt, sonst der Hinweis „leicht“."
    exception = {"when": case, "effect": effect, "text": "sonst der Hinweis „leicht“",
                 **({} if effect == "not_applicable" else {"require": {"fact": "geraet.hinweis_leicht"}})}
    accepted, _, notes, _ = read(rule(text, when=heavier(20), require={"fact": "geraet.gewicht_angegeben"}, exceptions=[exception]), facts=STATED)
    kept = accepted["r-1"]
    assert ("case_outside_condition" in kinds(notes)) is repaired
    assert kept["when"] == ({"op": "or", "args": [heavier(20), case]} if repaired else heavier(20))
    assert bool(open_points(kept)) is repaired


def test_a_condition_the_other_case_does_not_contradict_holds_for_both():
    """"For electric devices …": the case below the limit is one of electric devices too."""
    exception = {"when": heavier(20, "<="), "effect": "replace", "require": {"fact": "geraet.hinweis_leicht"}, "text": "sonst der Hinweis „leicht“"}
    accepted, _, notes, _ = read(rule("Bei elektrischen Geräten ist das Gewicht anzugeben, wenn es 20 kg übersteigt, sonst der Hinweis „leicht“.",
                                      when={"op": "and", "args": [ELECTRIC, heavier(20)]}, require={"fact": "geraet.gewicht_angegeben"},
                                      exceptions=[exception]), facts=STATED)
    assert kinds(notes) == ["case_outside_condition"]
    assert accepted["r-1"]["when"] == {"op": "and", "args": [ELECTRIC, {"op": "or", "args": [heavier(20), heavier(20, "<=")]}]}


# ── names and identifiers ─────────────────────────────────────────────────────────────────────────────────────────────
def test_a_fact_without_its_object_belongs_to_the_only_object_that_reads_it():
    bare = {"sauber": {"label": "sauber", "type": "boolean"}}
    accepted, _, notes, part = read(rule(require={"fact": "sauber"}), facts=bare)
    assert accepted["r-1"]["require"] == {"fact": "geraet.sauber"} and "geraet.sauber" in part.facts
    assert {"kind": "fact", "from": "sauber", "to": "geraet.sauber"} in notes["identifiersNormalised"]
    two = [rule(require={"fact": "sauber"}), rule(rule_id="r-2", subject="ausweis", require={"fact": "sauber"})]
    accepted, rejected, notes, part = read(*two, facts=bare)  # whose fact it is stays open
    assert not accepted and len(rejected) == 2 and not any(f.endswith(".sauber") for f in part.facts)


def test_two_rules_with_one_id_are_two_rules():
    accepted, rejected, notes, _ = read(rule("Geräte sind zu prüfen."), rule("Geräte sind zu wiegen.", require=heavier(20, "<=")))
    assert not rejected and set(accepted) == {"r-1", "r-1-2"} and accepted["r-1-2"]["text"] == "Geräte sind zu wiegen."
    assert {"kind": "rule", "from": "r-1", "to": "r-1-2"} in notes["identifiersNormalised"]


# ── how the rules use their facts ─────────────────────────────────────────────────────────────────────────────────────
LENDER = {"verleih": {"label": "Verleih"}, "ausweis": {"label": "Ausweis"}, "geraet": {"label": "Gerät"}}
KEPT = {"id": "aufbewahrung", "action": "Prüfprotokoll aufbewahren", "from": "Rückgabe", "for": "P10Y"}


def kept(**parts):
    return rule("Der Verleih bewahrt das Prüfprotokoll jedes elektrischen Geräts zehn Jahre auf.", subject="verleih", actor="Verleih",
                when=ELECTRIC, require=KEPT, **parts)


def test_a_rule_whose_subject_is_the_one_who_must_act_is_about_the_object_it_reads():
    rules, _, notes, _ = read(kept(), entities=LENDER)
    assert rules["r-1"]["subject"] == "geraet" and rules["r-1"]["actor"] == "Verleih" and kinds(notes) == ["actor_as_subject"]
    assert rules["r-1"]["when"] == ELECTRIC and rules["r-1"]["require"] == KEPT and "'Gerät'" in open_points(rules["r-1"])[0]


RELATION, COLLECTION = ({"label": "x", "type": kind, "items": "geraet"} for kind in ("relation", "collection"))


@pytest.mark.parametrize("answer, facts", [
    ([kept()], {"verleih.geraet": RELATION}),  # the facts may be read through it
    ([kept()], {"geraet.verleih": {**RELATION, "items": "verleih"}}),
    ([kept()], {"verleih.geraete": COLLECTION}),
    ([{**kept(), "actor": "Aufsicht"}], {}),  # another person acts: what the rule is about is not known
    ([{k: v for k, v in kept().items() if k != "actor"}], {}),
    ([{**kept(), "when": {"op": "and", "args": [ELECTRIC, {"fact": "verleih.gewerblich"}]}}], {"verleih.gewerblich": {"label": "gewerblich", "type": "boolean"}}),
    ([{**kept(), "when": {"op": "and", "args": [ELECTRIC, {"fact": "ausweis.gueltig"}]}}], {"ausweis.gueltig": {"label": "gültig", "type": "boolean"}}),
    ([kept(), {**kept(), "id": "r-2", "when": {"rule": "r-1", "is": "met"}}], {}),  # both rules must have one subject
])
def test_a_subject_that_may_be_meant_stays(answer, facts):
    rules, _, notes, _ = read(*answer, facts=facts, entities=LENDER)
    assert {r["subject"] for r in rules.values()} == {"verleih"} and "actor_as_subject" not in kinds(notes)


def test_a_value_that_is_required_is_a_value_that_is_stated():
    number = {"fact": "geraet.inventarnummer"}
    accepted, _, notes, _ = read(rule("Geräte tragen eine Inventarnummer.", require=number), rule(rule_id="r-2", when=number))
    assert accepted["r-1"]["require"] == {"op": "known", "args": [number]} and "this value is stated" in open_points(accepted["r-1"])[0]
    # as a condition it may mean a certain value: that is reported, not repaired
    assert accepted["r-2"]["when"] == number and [n["records"] for n in notes["repairs"]] == [["r-1"]]


@pytest.mark.parametrize("use, declared", [
    ({"when": {"fact": "geraet.fuer_kinder"}}, True),
    ({"when": {"op": ">", "args": [{"fact": "geraet.fuer_kinder"}, 3]}}, False),  # compared with a number: no yes/no fact
    ({"when": {"fact": "geraet.geprueftes"}}, False),                             # may be the declared `geprueft`
])
def test_only_a_fact_that_is_read_as_true_or_false_everywhere_is_declared_as_one(use, declared):
    accepted, _, notes, part = read(rule("Geräte für Kinder sind zu prüfen.", **use))
    new = set(part.facts) - set(FACTS)
    assert bool(new) is declared and ("condition_declared" in kinds(notes)) is declared
    if declared:
        assert part.facts["geraet.fuer_kinder"] == {"label": "für kinder", "type": "boolean"}  # the letters of the wording
        [merged] = merge([part], Vocabulary()).rules
        assert "no answer declares it" in open_points(merged)[0]


def test_a_reading_that_declares_nothing_never_outvotes_a_declaration():
    """Two parts read the loan period as true or false without declaring it, a third declares it as a number of days."""
    readings = [replace(read(rule(rule_id=f"r-{n}", when={"fact": "geraet.leihfrist"}))[3], key=f"doc/par-{n}", order=n) for n in (1, 2)]
    days = {"geraet.leihfrist": {"label": "Leihfrist", "type": "quantity", "unit": "d"}}
    limit = {"op": "<=", "args": [{"fact": "geraet.leihfrist"}, {"value": 14, "unit": "d"}]}
    declaring = Part("doc/par-3", 3, dict(ENTITIES), days, [], [rule("Die Leihfrist beträgt höchstens 14 Tage.", "r-3", require=limit)])
    first_wave = _wave_vocabulary(Vocabulary(), readings[:1], ["doc/par-1"])  # the names of the defining parts, given to the others
    assert first_wave.facts["geraet.leihfrist"]["type"] == "boolean"
    for parts, given in (([*readings, declaring], Vocabulary()), ([declaring, *readings], Vocabulary()), ([*readings, declaring], first_wave)):
        merged = merge(parts, given)
        assert merged.facts["geraet.leihfrist"] == days["geraet.leihfrist"] and not merged.conflicts
        assert not any(open_points(r) for r in merged.rules if "ambiguities" in r.get("review", {}))
    # nobody declares it: a yes/no fact, as every rule that reads it says
    assert [bool(open_points(r)) for r in merge(readings, first_wave).rules] == [True, True]


def test_what_is_declared_elsewhere_is_not_declared_again():
    elsewhere = Vocabulary(dict(ENTITIES), {"geraet.leihfrist": {"label": "Leihfrist", "type": "text"}, "geraet.verliehen": {"label": "verliehen", "type": "boolean"}})
    accepted, _, notes, part = read(rule(when={"fact": "geraet.verliehen"}, require={"fact": "geraet.leihfrist"}), known=elsewhere)
    assert set(part.facts) == set(FACTS) and kinds(notes) == ["value_as_statement"]
    assert accepted["r-1"]["require"]["op"] == "known"


def test_a_scope_is_repaired_without_a_review_field_the_format_does_not_have():
    scope = {"id": "s-1", "src": P, "governs": "document", "subject": "geraet", "when": {"fact": "geraet.fuer_erwachsene"}}
    _, _, notes, part = read(scopes=[scope])
    assert part.scopes[0]["src"] == [P] and "review" not in part.scopes[0] and set(kinds(notes)) == {"single_item", "condition_declared"}
    assert notes["repairs"][-1]["records"] == ["s-1"]  # the run's report names it


def test_a_compared_value_is_written_as_the_enum_lists_it():
    first = rule(when={"op": "in", "args": [{"fact": "geraet.klasse"}, [1, 2]]})
    unknown = rule(rule_id="r-2", when={"op": "==", "args": [{"fact": "geraet.klasse"}, 3]})
    assert recovery.listed_values([first, unknown], [], ENTITIES, FACTS) == [{"kind": "listed_value", "fact": "geraet.klasse", "records": ["r-1"]}]
    assert first["when"]["args"][1] == ["1", "2"] and unknown["when"]["args"][1] == 3  # a value the enum does not list stays reported
    numbers = {"geraet.nummer": {"label": "Nummer", "type": "enum", "values": ["1234567", "1234568"]}}
    long = rule(when={"op": "==", "args": [{"fact": "geraet.nummer"}, 1234568.0]})
    recovery.listed_values([long], [], ENTITIES, numbers)
    assert long["when"]["args"][1] == "1234568"


# ── a unit that is none ───────────────────────────────────────────────────────────────────────────────────────────────
def force_part(key, order, unit, rule_id):
    fact = {"seil.haltekraft": {"label": "Haltekraft", "type": "quantity", "unit": unit}}
    rule = {"id": rule_id, "type": "requirement", "modality": "must", "subject": "seil", "text": "Seile halten mindestens 22.", "src": [f"{key}/abs-1"],
            "require": {"op": ">=", "args": [{"fact": "seil.haltekraft"}, {"value": 22, "unit": unit}]}, "review": {"status": "draft"}}
    return Part(key, order, {"seil": {"label": "Seil"}}, fact, [], [rule])


def test_a_declared_unit_that_is_none_gives_way_to_one_that_is():
    symbol, real = force_part("doc/par-1", 0, "Fk", "r-1"), force_part("doc/par-2", 1, "kN", "r-2")
    for parts in ([symbol, real], [real, symbol]):
        assert merge(parts, Vocabulary()).facts["seil.haltekraft"]["unit"] == "kN"
    # also when an earlier extraction left it in the vocabulary of the document
    assert merge([real], Vocabulary(symbol.entities, symbol.facts)).facts["seil.haltekraft"]["unit"] == "kN"
    # a unit that is one keeps its place: another unit of a later part is a conflict to look at, no correction
    kept = merge([force_part("doc/par-2", 0, "N", "r-2")], Vocabulary(real.entities, real.facts))
    assert kept.facts["seil.haltekraft"]["unit"] == "kN"


def test_an_open_point_is_kept_when_the_defining_parts_go_first():
    """The parts that define terms are read first and merged once to give their names to the others: what a repair left
    open on their rules must still be there after the final merge."""
    part = force_part("doc/par-1", 0, "kN", "r-1")
    recovery.open_point(part.rules[0], "Is this limit meant for wet ropes too?", "condition")
    merge([part], Vocabulary())  # the first wave
    merged = merge([part, force_part("doc/par-2", 1, "kN", "r-2")], Vocabulary())
    [kept] = [r for r in merged.rules if r["id"] == "r-1"]
    assert [a["text"] for a in kept["review"]["ambiguities"]] == ["Is this limit meant for wet ropes too?"]
