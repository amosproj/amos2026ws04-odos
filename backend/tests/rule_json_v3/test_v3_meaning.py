"""Rules that are valid and say something else than their wording (`odos.rule_json.meaning`).

Every check has a rule it must report and rules that look alike and are right: a check that reports a correct rule costs
the reviewer more than it saves. The documents are invented (a climbing hall, a tool library); each sentence stands for a
way of writing requirements, not for a domain."""

from __future__ import annotations

import pytest

from odos.rule_json.completeness import implies
from odos.rule_json.validate import validate

from .records import ENTITIES, codes, document, excepted, f, op, q, quantity, rule, yes_no


# ── what a condition says about another ───────────────────────────────────────────────────────────────────────────────
@pytest.mark.parametrize("a, b, holds", [
    (op(">", f("halle.hoehe"), q(5, "m")), op(">", f("halle.hoehe"), q(3, "m")), True),
    (op(">", f("halle.hoehe"), q(3, "m")), op(">", f("halle.hoehe"), q(5, "m")), False),
    (op(">", f("halle.hoehe"), q(500, "cm")), op(">", f("halle.hoehe"), q(3, "m")), True),
    (op("and", f("seil.nass"), f("seil.alt")), f("seil.alt"), True),
    (f("seil.alt"), op("or", f("seil.nass"), f("seil.alt")), True),
    (op("or", f("seil.nass"), f("seil.alt")), f("seil.alt"), False),
    (op("and", f("seil.nass"), op("not", f("seil.nass"))), f("seil.alt"), False),  # never holds: says nothing about another
])
def test_one_condition_implies_another_by_the_logic_alone(a, b, holds):
    assert implies(a, b) is holds
    assert implies(a, op("not", b), negated=True) is holds


# ── polarity ──────────────────────────────────────────────────────────────────────────────────────────────────────────
OPENED = yes_no(("halle.mit_schluessel_geoeffnet", "mit dem Hallenschlüssel geöffnet"))
OPENED_EN = yes_no(("hall.opened_with_the_key", "opened with the hall key"))


@pytest.mark.parametrize("text, facts, parts, language", [
    ("Die Halle darf nur mit dem Hallenschlüssel geöffnet werden.", OPENED,
     dict(subject="halle", modality="must_not", require=f("halle.mit_schluessel_geoeffnet")), "de"),
    ("Die Halle darf nur mit dem Hallenschlüssel geöffnet werden.", OPENED,
     dict(subject="halle", modality="must", require=op("not", f("halle.mit_schluessel_geoeffnet"))), "de"),
    ("The hall may only be opened with the hall key.", OPENED_EN,
     dict(subject="hall", modality="must_not", require=f("hall.opened_with_the_key")), "en"),
    # "before" is what the sentence permits, not the other side of it
    ("Die Halle darf nur vor der Prüfung geputzt werden.", yes_no(("halle.vor_pruefung_geputzt", "vor der Prüfung geputzt")),
     dict(subject="halle", modality="must_not", require=f("halle.vor_pruefung_geputzt")), "de"),
])
def test_what_only_permits_is_not_what_is_forbidden(text, facts, parts, language):
    assert "restriction_inverted" in codes(rule(text, **parts), facts, language=language)


@pytest.mark.parametrize("text, facts, parts, language", [
    ("Die Halle darf nur mit dem Hallenschlüssel geöffnet werden.", OPENED,
     dict(subject="halle", modality="must", require=f("halle.mit_schluessel_geoeffnet")), "de"),
    ("Die Halle darf nur mit dem Hallenschlüssel geöffnet werden.", OPENED,
     dict(subject="halle", modality="must_not", require=op("not", f("halle.mit_schluessel_geoeffnet"))), "de"),
    # the fact names what is not permitted: forbidding it is right
    ("Die Halle darf nur mit dem Hallenschlüssel geöffnet werden.", yes_no(("halle.anders_geoeffnet", "auf andere Weise geöffnet")),
     dict(subject="halle", modality="must_not", require=f("halle.anders_geoeffnet")), "de"),
    # "not only": nothing is restricted
    ("Die Halle darf nicht nur mit dem Hallenschlüssel geöffnet werden.", OPENED,
     dict(subject="halle", modality="must_not", require=f("halle.mit_schluessel_geoeffnet")), "de"),
    # the fact names the other side of what is permitted
    ("Die Halle darf nur nach der Prüfung betreten werden.", yes_no(("halle.vor_pruefung_betreten", "vor der Prüfung betreten")),
     dict(subject="halle", modality="must_not", require=f("halle.vor_pruefung_betreten")), "de"),
    ("Bohrer dürfen nur in Laufrichtung eingespannt werden.", yes_no(("bohrer.falsch_eingespannt", "entgegen der Laufrichtung eingespannt")),
     dict(subject="bohrer", modality="must_not", require=f("bohrer.falsch_eingespannt")), "de"),
    ("Ropes may only be stored below the platform.", yes_no(("rope.stored_high", "stored above the platform")),
     dict(subject="rope", modality="must_not", require=f("rope.stored_high")), "en"),
])
def test_a_restriction_stated_the_right_way_round_is_not_reported(text, facts, parts, language):
    assert "restriction_inverted" not in codes(rule(text, **parts), facts, language=language)


def test_one_negation_of_the_wording_is_stated_once():
    text = "Das Seil darf die Wand nicht berühren."
    twice = codes(rule(text, subject="seil", modality="must_not", require=f("seil.beruehrt_wand_nicht")),
                  yes_no(("seil.beruehrt_wand_nicht", "berührt die Wand nicht")))
    once = codes(rule(text, subject="seil", modality="must_not", require=f("seil.beruehrt_wand")), yes_no(("seil.beruehrt_wand", "berührt die Wand")))
    assert "negation_counted_twice" in twice and "negation_counted_twice" not in once
    # two negations in the wording: "must not be used without being checked" forbids an unchecked use
    text = "Nicht geprüfte Seile dürfen nicht verwendet werden."
    both = codes(rule(text, subject="seil", modality="must_not", require=f("seil.nicht_geprueft")), yes_no(("seil.nicht_geprueft", "nicht geprüft")))
    assert "negation_counted_twice" not in both


@pytest.mark.parametrize("text, label, reported, language", [
    ("Seile dürfen nicht ohne Prüfung ausgegeben werden.", "nicht geprüft und ausgegeben", False, "de"),
    ("The rope shall not be used without a helmet.", "used with no helmet worn", False, "en"),
    ("Das Seil darf die Wand nicht unmittelbar berühren.", "berührt die Wand nicht", True, "de"),  # "un…" that negates nothing
])
def test_an_absence_the_wording_forbids_may_be_a_negation_in_the_fact(text, label, reported, language):
    subject = "seil" if language == "de" else "rope"
    found = codes(rule(text, subject=subject, modality="must_not", require=f(f"{subject}.zustand")), yes_no((f"{subject}.zustand", label)), language=language)
    assert ("negation_counted_twice" in found) is reported


@pytest.mark.parametrize("text, modality, label, reported, language", [
    # the fact repeats the whole sentence, "not without" included: forbidding it demands the opposite
    ("Matten sollten nicht ohne ihre Halterung an der Wand stehen.", "should_not", "steht nicht ohne Halterung an der Wand", True, "de"),
    ("Matten sollten nicht ohne ihre Halterung an der Wand stehen.", "should_not", "steht ohne Halterung an der Wand", False, "de"),
    ("A rope shall not be left without its safety pin.", "must_not", "is not left without its safety pin", True, "en"),
    ("A rope shall not be left without its safety pin.", "must_not", "left without its safety pin", False, "en"),
    # one of two negations: what is forbidden is the unattended use of an unchecked rope
    ("Nicht geprüfte Seile dürfen nicht unbeaufsichtigt benutzt werden.", "must_not", "nicht geprüft und unbeaufsichtigt benutzt", False, "de"),
])
def test_a_fact_that_holds_every_negation_of_the_sentence_is_what_the_text_demands(text, modality, label, reported, language):
    subject = "rope" if language == "en" else "seil" if "Seil" in text else "matte"
    record = rule(text, subject=subject, modality=modality, require=f(f"{subject}.zustand"))
    assert ("negation_counted_twice" in codes(record, yes_no((f"{subject}.zustand", label)), language=language)) is reported


def test_the_negation_of_a_quoted_condition_is_not_the_one_of_the_requirement():
    text = "Ist keine Aufsicht anwesend, darf die Halle nicht geöffnet werden."
    facts = yes_no(("halle.aufsicht", "Aufsicht anwesend"), ("halle.offen", "geöffnet"), ("halle.nicht_offen", "nicht geöffnet"))
    record = rule(text, subject="halle", modality="must_not", when=op("not", f("halle.aufsicht")), require=f("halle.offen"),
                  reading={"modal": "darf … nicht", "conditions": ["Ist keine Aufsicht anwesend"]})
    assert "negation_counted_twice" not in codes(record, facts)
    assert "negation_counted_twice" in codes({**record, "require": f("halle.nicht_offen")}, facts)


@pytest.mark.parametrize("text, modal, label, reported", [
    ("Das Seil darf die Wand nicht berühren.", "darf … nicht berühren", "berührt die Wand nicht", True),
    ("Das Seil darf die Wand nicht berühren.", "darf … nicht berühren", "berührt die Wand", False),
    # the sentence demands an absence: its "not" describes what must be absent
    ("Das Seil muss frei von nicht zugelassenen Knoten sein.", "muss … sein", "enthält nicht zugelassene Knoten", False),
])
def test_a_not_in_the_logic_negates_like_a_prohibition(text, modal, label, reported):
    record = rule(text, subject="seil", modality="must", require=op("not", f("seil.zustand")), reading={"modal": modal})
    assert ("negation_counted_twice" in codes(record, yes_no(("seil.zustand", label)))) is reported


def test_wording_kept_as_it_stands_holds_its_own_negation():
    text = "Wenn das Seil nicht mehr belastet wird, ist es abzunehmen."
    facts = yes_no(("seil.abgenommen", "abgenommen"))
    kept = {"unresolved": "das Seil nicht mehr belastet wird", "reason": "Zustand während der Nutzung"}
    twice = rule(text, subject="seil", when=op("not", kept), require=f("seil.abgenommen"))
    assert "negation_counted_twice" in codes(twice, facts)
    assert "negation_counted_twice" not in codes({**twice, "when": kept}, facts)
    # wording without a negation may well be negated by the logic
    assert "negation_counted_twice" not in codes({**twice, "when": op("not", {**kept, "unresolved": "das Seil belastet wird"})}, facts)


@pytest.mark.parametrize("fact, label, modality, reported", [
    ("halle.ohne_aufsicht_geoeffnet", "ohne Aufsicht geöffnet", "must_not", False),  # the fact is what the sentence rules out
    ("halle.mit_aufsicht_geoeffnet", "mit Aufsicht geöffnet", "must_not", True),
])
def test_the_only_of_a_sentence_may_stand_in_the_fact_of_a_prohibition(fact, label, modality, reported):
    text = "Die Halle darf nur mit Aufsicht geöffnet werden."
    found = codes(rule(text, subject="halle", modality=modality, require=f(fact), reading={"modal": "darf nur"}), yes_no((fact, label)))
    assert ("restriction_inverted" in found) is reported


# ── how many ──────────────────────────────────────────────────────────────────────────────────────────────────────────
MATS = {"halle.matten": {"label": "Matten", "type": "collection", "items": "matte"}, "halle.seile": {"label": "Seile", "type": "collection", "items": "seil"}}


def at_least(n, over):
    return op(">=", {"op": "count", "over": over, "as": "$x", "args": [True]}, n)


@pytest.mark.parametrize("text, logic, reported, language", [
    ("In der Halle müssen mehrere Matten ausliegen.", at_least(1, "halle.matten"), True, "de"),

    ("In der Halle müssen mehrere Matten ausliegen.", at_least(2, "halle.matten"), False, "de"),
    ("In der Halle müssen eine oder mehrere Matten ausliegen.", at_least(1, "halle.matten"), False, "de"),
    ("The hall shall provide several Matten.", at_least(1, "halle.matten"), True, "en"),
    # several of something else than what is counted
    ("Für mehrere Seile muss eine Matte in der Halle ausliegen.", at_least(1, "halle.matten"), False, "de"),
])
def test_several_are_two_at_least(text, logic, reported, language):
    assert ("several_as_one" in codes(rule(text, subject="halle", require=logic), MATS, language=language)) is reported


def test_one_of_several_is_enough_where_the_condition_counts_them():
    text = "Hat eine Halle mehrere Matten, so muss mindestens eine Matte rot sein."
    facts = {**MATS, **yes_no(("matte.rot", "rot"))}
    one_red = op(">=", {"op": "count", "over": "halle.matten", "as": "$x", "args": [f("$x.rot")]}, 1)
    assert "several_as_one" not in codes(rule(text, subject="halle", when=at_least(2, "halle.matten"), require=one_red), facts)
    assert "several_as_one" in codes(rule(text, subject="halle", when=at_least(1, "halle.matten"), require=one_red), facts)


# ── rules that decide nothing ─────────────────────────────────────────────────────────────────────────────────────────
def test_a_requirement_that_repeats_its_condition_can_never_be_violated():
    facts = yes_no(("seil.beschaedigt", "beschädigt"), ("seil.ausgesondert", "ausgesondert"))
    text = "Beschädigte Seile sind auszusondern."
    assert "cannot_be_violated" in codes(rule(text, subject="seil", when=f("seil.beschaedigt"), require=f("seil.beschaedigt")), facts)
    assert "cannot_be_violated" not in codes(rule(text, subject="seil", when=f("seil.beschaedigt"), require=f("seil.ausgesondert")), facts)


def test_a_duty_that_contradicts_its_condition_or_whose_exception_releases_only_what_complies_can_never_be_met():
    facts = yes_no(("matte.gesichert", "gegen Verrutschen gesichert"), ("matte.verklebt", "fest verklebt"))
    text = "Matten sind gegen Verrutschen zu sichern."
    contradiction = codes(rule(text, subject="matte", when=op("not", f("matte.gesichert")), require=f("matte.gesichert")), facts)
    assert "cannot_be_met" in contradiction
    text = "Matten sind gegen Verrutschen zu sichern; dies gilt nicht, wenn sie fest verklebt sind."
    released = {"when": f("matte.gesichert"), "effect": "not_applicable", "text": "dies gilt nicht, wenn sie fest verklebt sind", "src": "doc/par-1/abs-1"}
    assert "cannot_be_met" in codes(rule(text, subject="matte", require=f("matte.gesichert"), exceptions=[released]), facts)
    right = {**released, "when": f("matte.verklebt")}
    assert "cannot_be_met" not in codes(rule(text, subject="matte", require=f("matte.gesichert"), exceptions=[right]), facts)


# ── exceptions ────────────────────────────────────────────────────────────────────────────────────────────────────────
DOOR = yes_no(("halle.tueren_beschriftet", "Türen beschriftet"), ("halle.fenster_vergittert", "Fenster vergittert"),
              ("halle.fenster_im_obergeschoss", "Fenster im Obergeschoss"), ("halle.stillgelegt", "stillgelegt"))
BOTH = op("and", f("halle.tueren_beschriftet"), f("halle.fenster_vergittert"))


def test_an_exception_of_one_part_does_not_release_the_others():
    text = "Türen der Halle sind zu beschriften und Fenster zu vergittern; Fenster im Obergeschoss brauchen kein Gitter."
    wide = rule(text, subject="halle", require=BOTH, exceptions=[excepted(f("halle.fenster_im_obergeschoss"), "Fenster im Obergeschoss brauchen kein Gitter")])
    assert "exception_wider_than_part" in codes(wide, DOOR)
    text = "Türen der Halle sind zu beschriften und Fenster zu vergittern; dies gilt nicht für stillgelegte Hallen."
    whole = rule(text, subject="halle", require=BOTH, exceptions=[excepted(f("halle.stillgelegt"), "dies gilt nicht für stillgelegte Hallen")])
    assert "exception_wider_than_part" not in codes(whole, DOOR)
    # what "dies gilt nicht" sets apart is set apart from all of it, also when a word of it stands in one part
    text = "Türen der Halle sind zu beschriften und Fenster zu vergittern. Dies gilt nicht für Hallen, deren Fenster im Obergeschoss liegen."
    whole = rule(text, subject="halle", require=BOTH, exceptions=[
        excepted(f("halle.fenster_im_obergeschoss"), "Dies gilt nicht für Hallen, deren Fenster im Obergeschoss liegen.")])
    assert "exception_wider_than_part" not in codes(whole, DOOR)


def test_an_exception_after_a_list_is_an_exception_of_the_whole_list():
    legal = document(("In der Halle sind:", ["Türen zu beschriften,", "Fenster zu vergittern,", "Matten auszulegen."]))
    paragraph = legal["structure"][0]["children"][0]
    paragraph["children"].append({"id": "doc/par-1/abs-1/txt-1", "type": "text", "pages": [1], "text": "Stillgelegte Hallen sind ausgenommen."})

    def found(at):
        record = rule("In der Halle sind Türen zu beschriften, Fenster zu vergittern und Matten auszulegen.", at=[f"doc/par-1/abs-1/nr-{n}" for n in (1, 2, 3)],
                      subject="halle", require=op("and", *BOTH["args"], f("halle.matten_ausgelegt")),
                      exceptions=[{**excepted(f("halle.stillgelegt"), "Stillgelegte Hallen sind ausgenommen."), "src": at}])
        rs = {"schemaVersion": "3.0", "document": {"id": legal["id"], "title": legal["title"], "language": "de"}, "entities": ENTITIES,
              "facts": {**DOOR, **yes_no(("halle.matten_ausgelegt", "Matten ausgelegt"))}, "rules": [record]}
        return {x["code"] for x in validate(rs, legal).findings}
    assert "exception_wider_than_part" not in found("doc/par-1/abs-1/txt-1")
    assert "exception_wider_than_part" in found("doc/par-1/abs-1/nr-3")  # a sentence that stands in one item is about that item


def test_an_exception_for_every_case_whose_wording_names_one_is_reported():
    text = "Türen der Halle sind zu beschriften; eine Tafel genügt, wenn die Halle nur einen Raum hat."
    facts = {**DOOR, **yes_no(("halle.tafel", "Tafel"), ("halle.nur_ein_raum", "nur ein Raum"))}
    always = excepted(True, "eine Tafel genügt, wenn die Halle nur einen Raum hat", "alternative", require=f("halle.tafel"))
    stated = {**always, "when": f("halle.nur_ein_raum")}
    assert "exception_condition_missing" in codes(rule(text, subject="halle", require=f("halle.tueren_beschriftet"), exceptions=[always]), facts)
    assert "exception_condition_missing" not in codes(rule(text, subject="halle", require=f("halle.tueren_beschriftet"), exceptions=[stated]), facts)
    # a condition of short words only cannot be compared with what the alternative states
    short = excepted(True, "eine Tafel genügt, wenn sie rot ist", "alternative", require=f("halle.tafel"))
    text = "Türen der Halle sind zu beschriften; eine Tafel genügt, wenn sie rot ist."
    assert "exception_condition_missing" not in codes(rule(text, subject="halle", require=f("halle.tueren_beschriftet"), exceptions=[short]), facts)


def test_an_exception_that_requires_what_the_rule_requires_changes_nothing():
    text = "Das Gewicht der Matte ist anzugeben, wenn es 20 kg übersteigt; ist es kleiner oder gleich 20 kg, so ist dies anzugeben."
    facts = {**quantity("matte.gewicht", "Gewicht", "kg"),
             **yes_no(("matte.gewicht_angegeben", "Gewicht angegeben"), ("matte.angabe_hoechstens_20_kg", "Angabe, dass das Gewicht höchstens 20 kg beträgt"))}
    same = excepted(op("<=", f("matte.gewicht"), q(20, "kg")), "ist es kleiner oder gleich 20 kg, so ist dies anzugeben", "replace",
                    require=f("matte.gewicht_angegeben"))
    assert "exception_without_effect" in codes(rule(text, subject="matte", require=f("matte.gewicht_angegeben"), exceptions=[same]), facts)
    own = {**same, "require": f("matte.angabe_hoechstens_20_kg")}
    assert "exception_without_effect" not in codes(rule(text, subject="matte", require=f("matte.gewicht_angegeben"), exceptions=[own]), facts)


def test_an_alternative_for_everyone_that_permits_more_than_the_limit_voids_it():
    facts = {**quantity("seil.laenge", "Länge", "m"), **yes_no(("seil.fuer_aussenwand", "für die Außenwand"))}
    text = "Seile dürfen höchstens 60 m lang sein; für die Außenwand genügen 80 m."
    more = {"effect": "alternative", "require": op("<=", f("seil.laenge"), q(80, "m")), "text": "für die Außenwand genügen 80 m", "src": "doc/par-1/abs-1"}
    limit = op("<=", f("seil.laenge"), q(60, "m"))
    assert "alternative_voids_limit" in codes(rule(text, subject="seil", require=limit, exceptions=[{**more, "when": True}]), facts)
    assert "alternative_voids_limit" not in codes(rule(text, subject="seil", require=limit, exceptions=[{**more, "when": f("seil.fuer_aussenwand")}]), facts)


@pytest.mark.parametrize("sentence, reported", [
    ("auf Verlangen auch in einfacher Sprache", True),
    ("zusätzlich in einfacher Sprache", True),
    ("stattdessen auf Verlangen auch in einfacher Sprache", False),  # instead: a real alternative
    ("ein Aushang in einfacher Sprache genügt", False),
    ("ein Aushang in einfacher Sprache genügt, wenn zusätzlich ein Plan der Halle aushängt", False),  # an addition inside its condition
])
def test_what_is_demanded_in_addition_is_no_way_to_comply_instead(sentence, reported):
    facts = yes_no(("halle.regeln_ausgehaengt", "Regeln ausgehängt"), ("halle.aushang_einfache_sprache", "Aushang in einfacher Sprache"))
    record = rule(f"Die Regeln der Halle sind auszuhängen; {sentence}.", subject="halle", require=f("halle.regeln_ausgehaengt"),
                  exceptions=[excepted(True, sentence, "alternative", require=f("halle.aushang_einfache_sprache"))])
    assert ("addition_as_alternative" in codes(record, facts)) is reported
    # an exception may have no text of its own: its words are then those the reading quotes at its place
    record["reading"] = {"modal": "sind auszuhängen", "exceptions": [record["exceptions"][0].pop("text")]}
    assert ("addition_as_alternative" in codes(record, facts)) is reported


# ── two rules of one provision ────────────────────────────────────────────────────────────────────────────────────────
def test_a_weaker_limit_for_one_case_is_an_exception_of_the_general_one():
    facts = {**quantity("matte.dicke", "Dicke", "cm"), **yes_no(("matte.fuer_kinder", "für Kinder"))}
    texts = ("Matten müssen eine Dicke von mindestens 30 cm haben.", "Matten für Kinder müssen eine Dicke von mindestens 20 cm haben.")
    general = rule(texts[0], subject="matte", require=op(">=", f("matte.dicke"), q(30, "cm")))
    special = {**rule(texts[1], subject="matte", when=f("matte.fuer_kinder"), require=op(">=", f("matte.dicke"), q(20, "cm"))), "id": "r-2"}
    text = " ".join(texts)
    assert "special_case_not_excepted" in codes([general, special], facts, text, rule_id="r-1")
    set_apart = {**general, "exceptions": [excepted(f("matte.fuer_kinder"), texts[1])]}
    assert "special_case_not_excepted" not in codes([set_apart, special], facts, text, rule_id="r-1")
    # a stricter limit for the case is met together with the general one
    stricter = {**special, "text": texts[1].replace("20", "40"), "require": op(">=", f("matte.dicke"), q(40, "cm"))}
    assert "special_case_not_excepted" not in codes([general, stricter], facts, text.replace("20", "40"), rule_id="r-1")


@pytest.mark.parametrize("general, special, fact, reported", [
    ("Matten müssen mindestens 30 cm dick sein.", "Matten für Kinder müssen mindestens 20 cm dick sein.", "dicke", True),
    ("Matten müssen mindestens 30 cm dick sein.", "Matten für Kinder müssen mindestens 20 cm breit sein.", "breite", False),
    ("Matten müssen eine lichte Dicke von mindestens 30 cm haben.", "Matten für Kinder müssen eine lichte Breite von mindestens 20 cm haben.", "breite", False),
    # the case is measured in another way: its limit is one of the same thing all the same
    ("Matten müssen eine lichte Dicke von mindestens 30 cm haben.", "Matten für Kinder müssen eine lichte Dicke von mindestens 20 cm in ihrer Mitte haben.", "mitte", True),
    # where the wording does not say what is limited, the facts do
    ("Bei Matten sind mindestens 30 cm einzuhalten.", "Bei Matten für Kinder sind mindestens 20 cm einzuhalten.", "dicke", True),
    ("Bei Matten sind mindestens 30 cm einzuhalten.", "Bei Matten für Kinder sind mindestens 20 cm einzuhalten.", "breite", False),
])
def test_a_weaker_limit_of_another_property_is_no_special_case(general, special, fact, reported):
    facts = {**quantity("matte.dicke", "Dicke", "cm"), **quantity("matte.breite", "Breite", "cm"), **quantity("matte.mitte", "Mitte", "cm"),
             **yes_no(("matte.fuer_kinder", "für Kinder"))}
    records = [rule(general, subject="matte", require=op(">=", f("matte.dicke"), q(30, "cm"))),
               {**rule(special, subject="matte", when=f("matte.fuer_kinder"), require=op(">=", f(f"matte.{fact}"), q(20, "cm"))), "id": "r-2"}]
    assert ("special_case_not_excepted" in codes(records, facts, f"{general} {special}", rule_id="r-1")) is reported


def test_what_another_sentence_allows_to_be_missing_is_an_exception_of_the_rule_that_demands_it():
    facts = yes_no(("halle.aufsicht_anwesend", "Aufsicht anwesend"), ("halle.nur_vereinsmitglieder", "nur Vereinsmitglieder"), ("halle.betrieb", "Betrieb"))
    demanded = rule("Während des Betriebs muss eine Aufsicht anwesend sein.", subject="halle", require=f("halle.aufsicht_anwesend"))
    waived = {**rule("Der Betrieb ohne Aufsicht ist zulässig, wenn nur Vereinsmitglieder klettern.", subject="halle", modality="may",
                     when=f("halle.nur_vereinsmitglieder"), require=f("halle.betrieb")), "id": "r-2"}
    text = demanded["text"] + " " + waived["text"]
    assert "waiver_not_excepted" in codes([demanded, waived], facts, text, rule_id="r-1")
    right = {**demanded, "exceptions": [excepted(f("halle.nur_vereinsmitglieder"), waived["text"])]}
    assert "waiver_not_excepted" not in codes([right, waived], facts, text, rule_id="r-1")
    # "must work without …" waives nothing
    duty = {**waived, "modality": "must", "text": "Der Betrieb muss ohne Aufsicht der Behörde möglich sein."}
    assert "waiver_not_excepted" not in codes([demanded, duty], facts, demanded["text"] + " " + duty["text"], rule_id="r-1")


@pytest.mark.parametrize("text, language", [
    ("Wenn eine Aufsicht anwesend ist, sind Schutzhelme nicht erforderlich.", "de"),
    ("Schutzhelme sind bei Anwesenheit einer Aufsicht nicht erforderlich.", "de"),
    ("In diesem Fall sind Schutzhelme nicht erforderlich.", "de"),
    ("Wenn eine Aufsicht anwesend ist, kann auf Schutzhelme verzichtet werden.", "de"),
    ("Wenn eine Aufsicht anwesend ist, dürfen Schutzhelme entfallen.", "de"),
    ("Where supervision is present, helmets are not required.", "en"),
    ("Helmets need not be worn where supervision is present.", "en"),
    ("The hall may be operated without helmets if supervision is present.", "en"),
])
def test_what_a_waiver_waives_is_not_the_case_it_is_for(text, language):
    """The condition of the waiver names another duty of the provision, which stays as it is."""
    facts = yes_no(("halle.aufsicht", "Aufsicht anwesend, supervision present"), ("halle.helme", "Schutzhelme getragen, helmets worn"))
    supervised = rule("Eine Aufsicht muss anwesend sein; supervision shall be present.", subject="halle", require=f("halle.aufsicht"))
    helmets = {**rule("Schutzhelme müssen getragen werden; helmets shall be worn.", subject="halle", require=f("halle.helme")), "id": "r-2"}
    waiver = {**rule(text, subject="halle", modality="may", when=f("halle.aufsicht"), require=op("not", f("halle.helme"))), "id": "r-3"}
    provision = " ".join(r["text"] for r in (supervised, helmets, waiver))
    assert [r for r in ("r-1", "r-2", "r-3") if "waiver_not_excepted" in codes([supervised, helmets, waiver], facts, provision, language=language, rule_id=r)] == ["r-2"]


HALL = {**MATS, **yes_no(("matte.im_lager", "im Lager"), ("matte.fuer_kinder", "für Kinder"), ("halle.nur_mitglieder", "nur Mitglieder in der Halle"),
                 ("matte.gereinigt", "gereinigt")), **quantity("matte.dicke", "Dicke", "cm")}


@pytest.mark.parametrize("text, reported", [
    ("Matten sind nicht erforderlich, wenn nur Mitglieder in der Halle sind.", True),
    ("Matten im Lager, im Keller und im Hof sind nicht erforderlich.", True),       # a list between what is waived and the verb
    ("Matten, die nur Mitglieder benutzen, sind nicht erforderlich.", True),         # a relative clause
    ("Helme im Lager, im Keller und im Hof sind nicht erforderlich.", False),        # another duty is waived
    ("Im Lager, im Keller und im Hof ist eine Reinigung nicht erforderlich.", False),
    ("Während der Pausen sind Matten nicht erforderlich.", True),                    # what the sentence opens with is not waived
    ("Neben Matten sind Polster nicht erforderlich.", False),
    ("Zum Schutz der Matten sind Abdeckungen nicht erforderlich.", False),
])
def test_what_is_waived_may_be_what_the_rule_counts(text, reported):
    """The duty names what it demands only by the collection it counts, and the waiver is a sentence of its own."""
    duty = rule("Jede Halle muss mindestens zwei Matten haben.", subject="halle", require=at_least(2, "halle.matten"))
    waiver = {**rule(text, subject="halle", modality="may", when=f("halle.nur_mitglieder"), require=op("not", at_least(1, "halle.matten"))), "id": "r-2"}
    assert ("waiver_not_excepted" in codes([duty, waiver], HALL, f"{duty['text']} {text}", rule_id="r-1")) is reported


def test_a_duty_of_the_whole_and_a_waiver_for_its_parts_are_compared():
    """The hall must have mats, and mats in the store are not required: two kinds of objects, one of them a part of the other."""
    duty = rule("Unter jeder Wand muss die Halle Matten haben.", subject="halle", require=at_least(1, "halle.matten"))
    waiver = {**rule("Matten im Lager sind nicht erforderlich.", subject="matte", modality="may", when=f("matte.im_lager"), require=True), "id": "r-2"}
    # what the waiver names is the kind of object both speak of: nothing the duty demands of it is waived
    clean = {**rule("Die Matten der Halle müssen gereinigt sein.", subject="halle",
                    require={"op": "all", "over": "halle.matten", "as": "$m", "args": [f("$m.gereinigt")]}), "id": "r-3"}
    text = " ".join(r["text"] for r in (duty, waiver, clean))
    assert "waiver_not_excepted" not in codes([duty, waiver, clean], HALL, text, rule_id="r-3")
    general = {**rule("Die Matten der Halle müssen mindestens 30 cm dick sein.", subject="halle",
                      require={"op": "all", "over": "halle.matten", "as": "$m", "args": [op(">=", f("$m.dicke"), q(30, "cm"))]}), "id": "r-4"}
    special = {**rule("Matten für Kinder müssen mindestens 20 cm dick sein.", subject="matte", when=f("matte.fuer_kinder"),
                      require=op(">=", f("matte.dicke"), q(20, "cm"))), "id": "r-5"}
    assert "special_case_not_excepted" in codes([general, special], HALL, f"{general['text']} {special['text']}", rule_id="r-4")


def test_a_sentence_both_rules_except_does_not_set_the_case_of_one_apart_in_the_other():
    facts = {**HALL, **yes_no(("matte.geliehen", "geliehen"))}
    texts = ("Matten müssen mindestens 30 cm dick sein.", "Matten für Kinder müssen mindestens 20 cm dick sein.", "Die Sätze 1 und 2 gelten nicht für geliehene Matten.")
    released = excepted(f("matte.geliehen"), texts[2])
    general = rule(texts[0], subject="matte", require=op(">=", f("matte.dicke"), q(30, "cm")), exceptions=[released])
    special = {**rule(texts[1], subject="matte", when=f("matte.fuer_kinder"), require=op(">=", f("matte.dicke"), q(20, "cm")), exceptions=[released]), "id": "r-2"}
    legal = document(" ".join(texts))
    at = [sum(map(len, texts[:n])) + n for n in range(4)]
    legal["sentences"] = [{"id": f"s-{n}", "ranges": [{"elementId": "doc/par-1/abs-1", "start": at[n - 1], "end": at[n] - 1}]} for n in (1, 2, 3)]
    cite = lambda r, n: {**r, "src": [{"element": "doc/par-1/abs-1", "sentence": f"s-{n}"}],  # noqa: E731
                         "exceptions": [{**released, "src": {"element": "doc/par-1/abs-1", "sentence": "s-3"}}]}
    rs = {"schemaVersion": "3.0", "document": {"id": legal["id"], "title": legal["title"], "language": "de"}, "entities": ENTITIES, "facts": facts,
          "rules": [cite(general, 1), cite(special, 2)]}
    assert ("special_case_not_excepted", "r-1") in {(x["code"], x["rule"]) for x in validate(rs, legal).findings}
    apart = {**cite(general, 1), "exceptions": [*cite(general, 1)["exceptions"],
                                                {**excepted(f("matte.fuer_kinder"), texts[1]), "src": {"element": "doc/par-1/abs-1", "sentence": "s-2"}}]}
    assert ("special_case_not_excepted", "r-1") not in {(x["code"], x["rule"]) for x in validate({**rs, "rules": [apart, cite(special, 2)]}, legal).findings}


@pytest.mark.parametrize("condition, reported", [
    (op("not", f("matte.fuer_kinder")), True),   # a negation of something else
    (op("not", f("matte.im_lager")), False),     # the exception, stated as a condition
])
def test_an_unrelated_negation_does_not_state_the_exception(condition, reported):
    text = "Matten, die nicht für Kinder sind, müssen gereinigt werden, ausgenommen Matten im Lager."
    record = rule(text, subject="matte", when=condition, require=f("matte.gereinigt"),
                  reading={"modal": "müssen", "conditions": ["die nicht für Kinder sind"]})
    assert ("exception_left_out" in codes(record, HALL)) is reported


# ── quoted, and not in the logic ──────────────────────────────────────────────────────────────────────────────────────
@pytest.mark.parametrize("text, quote, parts, reported, language", [
    ("Matten sind vor dem Verleihen zu reinigen.", "vor dem Verleihen", {}, True, "de"),
    ("Mats shall be cleaned if they were used outdoors.", "if they were used outdoors", {}, True, "en"),
    # another condition is stated, and not this one
    ("Matten für Kinder sind zu reinigen, wenn sie verschmutzt sind.", "wenn sie verschmutzt sind", {"when": f("matte.fuer_kinder")}, True, "de"),
    ("Matten sind zu reinigen, wenn sie im Lager liegen.", "wenn sie im Lager liegen", {"when": f("matte.im_lager")}, False, "de"),
    ("Matten sind zu reinigen, wenn sie dicker als 40 cm sind.", "wenn sie dicker als 40 cm sind", {"when": op(">", f("matte.dicke"), q(40, "cm"))}, False, "de"),
    # kept as open wording, or left to a person
    ("Matten sind vor dem Verleihen zu reinigen.", "vor dem Verleihen", {"when": {"unresolved": "vor dem Verleihen", "reason": "Zeitpunkt"}}, False, "de"),
    # a phrase that says how, and no condition by its own words
    ("Matten sind mit einem feuchten Tuch zu reinigen.", "mit einem feuchten Tuch", {}, False, "de"),
])
def test_a_condition_that_only_the_reading_quotes_is_missing(text, quote, parts, reported, language):
    record = rule(text, subject="matte", require=f("matte.gereinigt"), reading={"modal": "sind … zu", "conditions": [quote]}, **parts)
    if "wenn sie verschmutzt" in text:
        record["reading"]["conditions"].insert(0, "für Kinder")
    found = codes(record, HALL, language=language)
    assert ("condition_only_quoted" in found) is reported and not (reported and "condition_not_in_logic" in found)


@pytest.mark.parametrize("exceptions, reported", [
    ([], True),
    ([excepted(f("matte.fuer_kinder"), "Matten für Kinder")], True),   # an exception, and not this one
    ([excepted(f("matte.im_lager"), "ausgenommen bei Lagerung im Keller")], False),
    ([excepted({"unresolved": "Lagerung im Keller", "reason": "Ort"}, "bei Lagerung im Keller")], False),
])
def test_an_exception_that_only_the_reading_quotes_is_missing(exceptions, reported):
    text = "Matten müssen gereinigt werden, ausgenommen bei Lagerung im Keller; Matten für Kinder dürfen ungereinigt bleiben."
    record = rule(text, subject="matte", require=f("matte.gereinigt"), exceptions=exceptions,
                  reading={"modal": "müssen", "exceptions": ["ausgenommen bei Lagerung im Keller", *(["Matten für Kinder"] if exceptions else [])]})
    assert ("exception_only_quoted" in codes(record, HALL)) is reported


# ── limits ────────────────────────────────────────────────────────────────────────────────────────────────────────────
@pytest.mark.parametrize("text, comparison, reported, language", [
    ("Ein Seil von mehr als 60 m Länge ist zu kennzeichnen.", ">=", True, "de"),
    ("Ein Seil von mehr als 60 m Länge ist zu kennzeichnen.", ">", False, "de"),
    ("Ein Seil von mindestens 60 m Länge ist zu kennzeichnen.", ">", True, "de"),
    ("Ein Seil von mindestens 60 m Länge ist zu kennzeichnen.", ">=", False, "de"),
    ("Ein Seil, dessen Länge 60 m überschreitet, ist zu kennzeichnen.", ">=", True, "de"),
    ("Ein Seil von 60 m Länge oder mehr ist zu kennzeichnen.", ">", False, "de"),  # the comparing word stands apart: not judged
    ("A rope of more than 60 m shall be marked.", ">=", True, "en"),
    ("A rope of at least 60 m shall be marked.", ">=", False, "en"),
])
def test_the_limit_itself_is_on_the_side_the_wording_puts_it(text, comparison, reported, language):
    kind = "seil" if language == "de" else "rope"
    facts = {**quantity(f"{kind}.laenge", "Länge" if language == "de" else "length", "m"), **yes_no((f"{kind}.gekennzeichnet", "gekennzeichnet" if language == "de" else "marked"))}
    record = rule(text, subject=kind, when=op(comparison, f(f"{kind}.laenge"), q(60, "m")), require=f(f"{kind}.gekennzeichnet"))
    assert ("limit_boundary" in codes(record, facts, language=language)) is reported


@pytest.mark.parametrize("text, comparison, modality, reported, language", [
    ("Seile müssen Lasten bis zu 5 kN tragen.", ">=", "must", False, "de"),
    ("Ropes shall withstand loads up to 5 kN.", ">=", "must", False, "en"),
    ("Ropes shall withstand loads up to 5 kN.", ">", "must", False, "en"),  # stated too strictly, but not on the other side of the text
    ("Seile dürfen mit bis zu 5 kN belastet werden.", ">=", "must_not", True, "de"),  # 5 kN is permitted
])
def test_what_a_thing_must_stand_up_to_is_no_maximum_of_it(text, comparison, modality, reported, language):
    subject = "seil" if language == "de" else "rope"
    record = rule(text, subject=subject, modality=modality, require=op(comparison, f(f"{subject}.last"), q(5, "kN")))
    found = codes(record, quantity(f"{subject}.last", "Last", "kN"), language=language)
    assert ("limit_boundary" in found) is reported and "inverted_limit" not in found


def test_a_number_of_places_is_no_length_of_the_same_number():
    text = "Seile von mehr als 5 m Länge müssen an mindestens 5 Stellen befestigt sein."
    facts = {**quantity("seil.laenge", "Länge", "m"), "seil.stellen": {"label": "Anzahl der Stellen", "type": "integer"}}
    record = rule(text, subject="seil", when=op(">", f("seil.laenge"), q(5, "m")), require=op(">=", f("seil.stellen"), 5))
    assert "limit_boundary" not in codes(record, facts)
    assert "limit_boundary" in codes({**record, "when": op(">=", f("seil.laenge"), q(5, "m"))}, facts)


@pytest.mark.parametrize("text, modal, right, wrong, language", [
    ("Der Fluchtweg der Halle darf eine Breite von 2 m nicht unterschreiten.", "darf … nicht unterschreiten", ">=", "<=", "de"),
    ("Der Fluchtweg der Halle darf eine Breite von 2 m nicht überschreiten.", "darf … nicht überschreiten", "<=", ">", "de"),
    ("Der Fluchtweg der Halle muss mindestens 2 m breit sein.", "muss", ">=", "<=", "de"),
    ("The width of the hall shall not be less than 2 m.", "shall not be less than", ">=", "<", "en"),
])
def test_a_limit_stated_as_a_duty_still_needs_the_right_direction(text, modal, right, wrong, language):
    subject = "halle" if language == "de" else "hall"
    facts = quantity(f"{subject}.breite", "Breite, width", "m")

    def found(comparison):
        return codes(rule(text, subject=subject, require=op(comparison, f(f"{subject}.breite"), q(2, "m")), reading={"modal": modal}), facts, language=language)
    assert "inverted_limit" in found(wrong) and not found(right) & {"inverted_limit", "limit_boundary", "modality_wording"}


# ── choices and examples ──────────────────────────────────────────────────────────────────────────────────────────────
def test_either_or_of_the_requirement_is_a_choice_in_its_logic():
    facts = yes_no(("matte.verklebt", "verklebt"), ("matte.verschraubt", "verschraubt"), ("matte.verklebt_oder_verschraubt", "verklebt oder verschraubt"))
    text = "Matten sind entweder zu verkleben oder zu verschrauben."
    parts = [f("matte.verklebt"), f("matte.verschraubt")]
    assert "either_or_not_in_logic" in codes(rule(text, subject="matte", require=op("and", *parts)), facts)
    assert "either_or_not_in_logic" not in codes(rule(text, subject="matte", require=op("or", *parts)), facts)
    assert "either_or_not_in_logic" not in codes(rule(text, subject="matte", require=f("matte.verklebt_oder_verschraubt")), facts)  # its label states the choice
    # a choice inside a quoted condition is no choice of the requirement
    text = "Matten, die entweder feucht oder beschädigt sind, sind zu entfernen."
    facts = yes_no(("matte.feucht_beschaedigt", "Zustand mangelhaft"), ("matte.entfernt", "entfernt"))
    record = rule(text, subject="matte", when=f("matte.feucht_beschaedigt"), require=f("matte.entfernt"),
                  reading={"modal": "sind zu", "conditions": ["die entweder feucht oder beschädigt sind"]})
    assert "either_or_not_in_logic" not in codes(record, facts)
    # "either side" is both sides
    record = rule("Mats shall be laid on either side of ropes or ladders.", subject="rope", require=f("rope.mats"))
    assert "either_or_not_in_logic" not in codes(record, yes_no(("rope.mats", "mats laid on both sides")), language="en")


@pytest.mark.parametrize("introduction, reported", [
    ("Am Bohrer sind Angaben für den sicheren Gebrauch anzubringen, z. B.:", True),
    ("Am Bohrer sind Angaben für den sicheren Gebrauch anzubringen, zum Beispiel", True),
    ("Am Bohrer sind folgende Angaben anzubringen:", False),
    ("Am Bohrer mit Akku (z. B. Handbohrer) müssen stehen:", False),  # an example of the object
    ("Am Bohrer, z. B. Handbohrer, müssen stehen:", False),
])
def test_items_introduced_as_examples_are_not_demanded_one_by_one(introduction, reported):
    facts = yes_no(("bohrer.drehzahl_angegeben", "Drehzahl angegeben"), ("bohrer.gewicht_angegeben", "Gewicht angegeben"))
    record = rule("Am Bohrer sind die Drehzahl und das Gewicht anzugeben.", subject="bohrer", at=["doc/par-1/abs-1/nr-1", "doc/par-1/abs-1/nr-2"],
                  require=op("and", f("bohrer.drehzahl_angegeben"), f("bohrer.gewicht_angegeben")))
    assert ("examples_as_duty" in codes(record, facts, (introduction, ["die größte Drehzahl", "das Gewicht"]))) is reported


@pytest.mark.parametrize("kind", ["listItem", "dashItem"])
def test_the_list_items_of_a_standard_are_list_items_for_every_check(kind):
    """The two types the standard profile writes were unknown to the list checks: they never ran on a standard."""
    from odos.rule_json.completeness import LIST_TYPES as completeness_types
    from odos.rule_json.list_coverage import introducing
    from odos.rule_json.semantics import LIST_TYPES as semantics_types
    assert kind in completeness_types and kind in semantics_types
    structure = [{"id": "doc/c-1", "type": "clause", "children": [
        {"id": "doc/c-1/txt-1", "type": "text", "text": "The label states, for example:"}, {"id": "doc/c-1/i-1", "type": kind, "text": "the mass"},
        {"id": "doc/c-1/i-2", "type": kind, "text": "the speed", "children": [{"id": "doc/c-1/i-2/i-1", "type": kind, "text": "in rpm"}]},
        {"id": "doc/c-1/txt-2", "type": "text", "text": "- the year"}, {"id": "doc/c-1/txt-3", "type": "text", "text": "Labels are white."}]}]
    assert {item: element["id"] for item, element in introducing(structure).items()} == {
        "doc/c-1/i-1": "doc/c-1/txt-1", "doc/c-1/i-2": "doc/c-1/txt-1", "doc/c-1/i-2/i-1": "doc/c-1/i-2", "doc/c-1/txt-2": "doc/c-1/txt-1"}


# ── what a rule leaves out ────────────────────────────────────────────────────────────────────────────────────────────
@pytest.mark.parametrize("quote", ["gegebenenfalls", "falls erforderlich", "soweit dies erforderlich ist"])
def test_where_it_is_called_for_is_a_condition_a_person_decides(quote):
    facts = yes_no(("bohrer.ersatzakku_beigelegt", "Ersatzakku beigelegt"))
    record = rule(f"Dem Bohrer ist {quote} ein Ersatzakku beizulegen.", subject="bohrer", require=f("bohrer.ersatzakku_beigelegt"),
                  reading={"modal": "ist beizulegen", "conditions": [quote]})
    assert "necessity_not_in_logic" in codes(record, facts)
    judged = {**record, "when": {"judgement": "Ist ein Ersatzakku erforderlich?", "id": "erforderlich"}}
    assert not {"necessity_not_in_logic", "condition_not_in_logic"} & codes(judged, facts)


def test_a_condition_that_merely_contains_the_word_is_not_a_question_of_necessity():
    facts = yes_no(("halle.aufzug_vorhanden", "Aufzug vorhanden"))
    record = rule("Wenn ein Aufzug erforderlich ist, muss er vorhanden sein.", subject="halle", require=f("halle.aufzug_vorhanden"),
                  reading={"modal": "muss", "conditions": ["Wenn ein Aufzug erforderlich ist"]})
    found = codes(record, facts)
    assert "necessity_not_in_logic" not in found and "condition_not_in_logic" in found


def test_a_definition_that_names_a_value_states_it_as_a_criterion():
    facts = quantity("seil.laenge", "Länge", "m")
    text = "Langes Seil: Seil von mehr als 60 m Länge."
    defined = {"id": "d-1", "type": "definition", "defines": "langes_seil", "text": text, "src": ["doc/par-1/abs-1"], "review": {"status": "draft"}}
    legal = document(text)
    base = {"schemaVersion": "3.0", "document": {"id": legal["id"], "title": legal["title"], "language": "de"},
            "entities": {**ENTITIES, "langes_seil": {"label": "Langes Seil", "is": "seil"}}, "facts": facts}
    without = validate({**base, "rules": [defined]}, legal)
    stated = validate({**base, "rules": [{**defined, "means": op(">", f("seil.laenge"), q(60, "m"))}]}, legal)
    assert "criterion_not_stated" in {x["code"] for x in without.findings}
    left_open = {**defined, "means": {"unresolved": "von mehr als 60 m Länge", "reason": "keine Formel"}}
    assert "criterion_not_stated" in {x["code"] for x in validate({**base, "rules": [left_open]}, legal).findings}
    assert "criterion_not_stated" not in {x["code"] for x in stated.findings}
    prose = {**defined, "text": "Langes Seil: ein Seil für die Außenwand."}
    assert "criterion_not_stated" not in {x["code"] for x in validate({**base, "rules": [prose]}, document(prose["text"])).findings}
    third = {**defined, "defines": "rope", "text": "Rope: a rope of the owner or of a third party."}  # no third of anything
    assert "criterion_not_stated" not in codes(third, {}, language="en")


@pytest.mark.parametrize("last, reported", [
    ("Klasse C: alle übrigen Seile.", True),
    ("Klasse C: sonstige Seile, auch gebrauchte.", True),
    ("Klasse C: Seile über 80 m.", False),            # a class with a criterion of its own
    ("Klasse C: sonstige Seile bis 120 m.", False),   # and another object may still belong to none
    ("Andere Vorschriften bleiben unberührt.", False),  # no class at all
])
def test_the_class_of_all_others_needs_no_criterion(last, reported):
    facts = {**quantity("seil.laenge", "Länge", "m"), "seil.klasse": {"label": "Seilklasse", "type": "enum", "values": ["A", "B", "C"]}}
    text = f"Seile werden eingeteilt in Klasse A: Seile bis 40 m; Klasse B: Seile über 40 m bis 80 m; {last}"
    cases = [{"when": op("<=", f("seil.laenge"), q(40, "m")), "then": "A"}, {"when": op("<=", f("seil.laenge"), q(80, "m")), "then": "B"}]
    definition = {"id": "d-1", "type": "definition", "text": text, "src": ["doc/par-1/abs-1"], "defines": "seil.klasse", "review": {"status": "draft"}}
    third = {"when": op(">", f("seil.laenge"), q(80, "m")), "then": "C"}
    assert ("rest_not_stated" in codes({**definition, "means": {"cases": [*cases, third]}}, facts)) is reported
    assert "rest_not_stated" not in codes({**definition, "means": {"cases": cases, "else": "C"}}, facts)
    assert "rest_not_stated" not in codes({**definition, "means": {"cases": [*cases, {"when": True, "then": "C"}]}}, facts)  # `else` in other words


# ── quoted conditions that the logic holds elsewhere than in `when` ───────────────────────────────────────────────────
OUTDOOR = {"label": "Matte zum Schutz im Außenbereich"}


@pytest.mark.parametrize("text, quote, subject, facts, require", [
    # the kind of object the rule is about
    ("Matten, die dem Schutz im Außenbereich dienen, sind abzudecken.", "Matten, die dem Schutz im Außenbereich dienen", "matte_aussen",
     yes_no(("matte_aussen.abgedeckt", "abgedeckt")), f("matte_aussen.abgedeckt")),
    # what is required: named by the requirement's own fact, with an explanation or a reference behind it
    ("Matten müssen die Prüfnummer (siehe Anhang 2) tragen.", "Prüfnummer (siehe Anhang 2)", "matte",
     yes_no(("matte.pruefnummer", "Prüfnummer")), f("matte.pruefnummer")),
    ("Auf Matten sind anzugeben: Kaufjahr, d. h. das Jahr, in dem die Halle sie erworben hat.", "Kaufjahr, d. h. das Jahr, in dem die Halle sie erworben hat",
     "matte", yes_no(("matte.kaufjahr", "Kaufjahr")), f("matte.kaufjahr")),
    # what it is for
    ("Seile sind zu beschriften, um den Besitzer leicht zu erkennen.", "um den Besitzer leicht zu erkennen", "seil",
     yes_no(("seil.beschriftet", "beschriftet")), f("seil.beschriftet")),
    # a point in time that the fact itself states
    ("Seile sind vor der Ausgabe zu prüfen.", "vor der Ausgabe", "seil", yes_no(("seil.vor_ausgabe_geprueft", "vor der Ausgabe geprüft")), f("seil.vor_ausgabe_geprueft")),
])
def test_what_the_subject_the_requirement_or_its_purpose_says_is_no_missing_condition(text, quote, subject, facts, require, monkeypatch):
    monkeypatch.setitem(ENTITIES, "matte_aussen", OUTDOOR)
    assert "condition_not_in_logic" not in codes(rule(text, subject=subject, require=require, reading={"modal": "sind", "conditions": [quote]}), facts)


@pytest.mark.parametrize("text, quote, facts, require", [
    ("Seile sind vor der Ausgabe zu prüfen.", "vor der Ausgabe", yes_no(("seil.geprueft", "geprüft")), f("seil.geprueft")),
    ("Seile zum Schutz gegen Abstürze an Außenwänden sind zu prüfen.", "zum Schutz gegen Abstürze an Außenwänden", yes_no(("seil.geprueft", "geprüft")), f("seil.geprueft")),
    ("Bei jeder Ausleihe von Seilen ist die Länge anzugeben.", "Bei jeder Ausleihe von Seilen", yes_no(("seil.laenge_angegeben", "Länge angegeben")), f("seil.laenge_angegeben")),
])
def test_a_condition_that_nothing_of_the_logic_names_is_still_missing(text, quote, facts, require):
    assert {"condition_not_in_logic", "condition_only_quoted"} & codes(rule(text, subject="seil", require=require, reading={"modal": "sind", "conditions": [quote]}), facts)


def test_the_words_that_open_a_list_of_exceptions_are_no_exception_of_their_own():
    facts = yes_no(("matte.gesichert", "gegen Verrutschen gesichert"), ("matte.verklebt", "fest verklebt"), ("matte.im_lager", "im Lager"))
    provision = ("Matten müssen gegen Verrutschen gesichert sein. Ausgenommen sind:", ["fest verklebte Matten;", "Matten im Lager."])
    listed = [{"when": f(fact), "effect": "not_applicable", "text": words, "src": f"doc/par-1/abs-1/nr-{n}"}
              for n, (fact, words) in enumerate((("matte.verklebt", "fest verklebte Matten"), ("matte.im_lager", "Matten im Lager")), 1)]
    whole = rule("Matten müssen gegen Verrutschen gesichert sein, ausgenommen fest verklebte Matten und Matten im Lager.", subject="matte",
                 require=f("matte.gesichert"), exceptions=listed,
                 reading={"modal": "müssen … gesichert sein", "exceptions": ["fest verklebte Matten", "Matten im Lager"]})
    assert not {"condition_not_in_logic", "exception_left_out"} & codes(whole, facts, provision)
    without = {k: v for k, v in whole.items() if k != "exceptions"} | {"reading": {"modal": "müssen … gesichert sein"}}
    assert {"condition_not_in_logic", "exception_left_out"} & codes(without, facts, provision)


def test_a_clause_that_the_fact_of_a_list_member_states_is_no_missing_condition():
    facts = {"halle.matten": {"label": "Matten", "type": "collection", "items": "matte"},
             **yes_no(("matte.meldet_wenn_verrutscht", "löst ein Signal aus, wenn sie verrutscht ist"))}
    text = "Die Halle muss Matten haben, die ein Signal auslösen, wenn sie verrutscht sind."
    logic = {"op": "all", "over": "halle.matten", "as": "$m", "args": [f("$m.meldet_wenn_verrutscht")]}
    assert "condition_not_in_logic" not in codes(rule(text, subject="halle", require=logic, reading={"modal": "muss … haben"}), facts)


# ── exceptions and conditions in another form than the wording ────────────────────────────────────────────────────────
MISSING = {"condition_only_quoted", "condition_not_in_logic", "exception_only_quoted", "exception_left_out"}
AREA = {**yes_no(("halle.notausgang", "Notausgang vorhanden")), **quantity("halle.grundflaeche", "Grundfläche", "m²")}
SMALL = "Hallen müssen einen Notausgang haben, ausgenommen Hallen mit weniger als 100 m² Grundfläche."
STORED = {**yes_no(("matte.gereinigt", "gereinigt"), ("matte.fuer_kinder", "Kindermatte"), ("matte.verschmutzt", "sichtbar verschmutzt"), ("matte.im_freien", "liegt im Freien"),
                   ("matte.nach_angaben_gereinigt", "nach den Angaben des Herstellers gereinigt")), **MATS}
CHECKED = yes_no(("seil.geprueft", "jährlich geprüft"), ("seil.benutzt", "benutzt"), ("seil.leihseil", "Leihseil"), ("seil.uebungsseil", "Übungsseil"), ("seil.zertifikat", "Nachweis liegt vor"),
                 ("rope.checked", "checked yearly"), ("rope.rental", "rental rope"), ("rope.damaged", "visibly damaged"))
CLEAN = "Matten müssen täglich gereinigt werden, ausgenommen Kindermatten, es sei denn, sie sind sichtbar verschmutzt."
CHILDREN, DIRTY = "ausgenommen Kindermatten", "es sei denn, sie sind sichtbar verschmutzt"
YEARLY, RENTED, DAMAGED = "Ropes shall be checked yearly, except rental ropes, unless they are visibly damaged.", "except rental ropes", "unless they are visibly damaged"
UNUSED = "Seile sind jährlich zu prüfen, ausgenommen unbenutzte Seile."
def of_the_exception(fact, text): return [{"when": f(fact), "text": text, "src": "doc/par-1/abs-1"}]


@pytest.mark.parametrize("text, reading, facts, parts, reported, language", [
    # what cancels an exception stands in it
    (CLEAN, {"exceptions": [CHILDREN, DIRTY]}, STORED, dict(subject="matte", require=f("matte.gereinigt"), exceptions=[
        excepted(f("matte.fuer_kinder"), CHILDREN, exceptions=of_the_exception("matte.verschmutzt", DIRTY))]), False, "de"),
    (CLEAN, {"exceptions": [CHILDREN, DIRTY]}, STORED, dict(subject="matte", require=f("matte.gereinigt"), exceptions=[excepted(f("matte.fuer_kinder"), CHILDREN)]), True, "de"),
    (YEARLY, {"exceptions": [RENTED, DAMAGED]}, CHECKED, dict(subject="rope", require=f("rope.checked"), exceptions=[
        excepted(f("rope.rental"), RENTED, exceptions=of_the_exception("rope.damaged", DAMAGED))]), False, "en"),
    (YEARLY, {"exceptions": [RENTED, DAMAGED]}, CHECKED, dict(subject="rope", require=f("rope.checked"), exceptions=[excepted(f("rope.rental"), RENTED)]), True, "en"),
    # an exception as the condition that is left without it, and the wrong way round
    (SMALL, {"exceptions": ["ausgenommen Hallen mit weniger als 100 m² Grundfläche"]}, AREA,
     dict(subject="halle", when=op(">=", f("halle.grundflaeche"), q(100, "m²")), require=f("halle.notausgang")), False, "de"),
    (SMALL, {"exceptions": ["ausgenommen Hallen mit weniger als 100 m² Grundfläche"]}, AREA,
     dict(subject="halle", when=op("<", f("halle.grundflaeche"), q(100, "m²")), require=f("halle.notausgang")), True, "de"),
    (UNUSED, {"exceptions": ["ausgenommen unbenutzte Seile"]}, CHECKED, dict(subject="seil", when=f("seil.benutzt"), require=f("seil.geprueft")), False, "de"),
    (UNUSED, {"exceptions": ["ausgenommen unbenutzte Seile"]}, CHECKED, dict(subject="seil", require=f("seil.geprueft")), True, "de"),
    # one entry for two exceptions, and a choice instead of an exception
    ("Seile sind jährlich zu prüfen. Ausgenommen sind Leihseile und Übungsseile.", {"exceptions": ["Ausgenommen sind Leihseile und Übungsseile"]}, CHECKED,
     dict(subject="seil", require=f("seil.geprueft"), exceptions=[excepted(op("or", f("seil.leihseil"), f("seil.uebungsseil")), "Ausgenommen sind Leihseile und Übungsseile")]), False, "de"),
    ("Seile müssen geprüft sein. Statt der Prüfung kann ein Zertifikat vorgelegt werden.", {"exceptions": ["Statt der Prüfung kann ein Zertifikat vorgelegt werden"]}, CHECKED,
     dict(subject="seil", require=op("or", f("seil.geprueft"), f("seil.zertifikat"))), False, "de"),
    # a condition of each member of a collection, and one that says how
    ("Matten der Halle müssen gereinigt werden, wenn sie im Freien liegen.", {"conditions": ["wenn sie im Freien liegen"]}, STORED,
     dict(subject="halle", require={"op": "all", "over": "halle.matten", "as": "$m", "args": [op("or", op("not", f("$m.im_freien")), f("$m.gereinigt"))]}), False, "de"),
    ("Matten der Halle müssen gereinigt werden, wenn sie im Freien liegen.", {"conditions": ["wenn sie im Freien liegen"]}, STORED,
     dict(subject="halle", require={"op": "all", "over": "halle.matten", "as": "$m", "args": [f("$m.gereinigt")]}), True, "de"),
    ("Matten sind nach den Angaben des Herstellers zu reinigen.", {"conditions": ["nach den Angaben des Herstellers"]}, STORED,
     dict(subject="matte", require=f("matte.nach_angaben_gereinigt")), False, "de"),
])
def test_what_the_logic_states_in_another_form_is_not_missing(text, reading, facts, parts, reported, language):
    """Each form is right and used to be reported as missing: a second request was paid for, and its answer made a right rule
    worse. The same rule without it is still reported."""
    found = codes(rule(text, reading={"modal": "müssen" if language == "de" else "shall", **reading}, **parts), facts, language=language)
    assert bool(MISSING & found) is reported, found


def test_a_condition_the_kind_of_object_states_is_not_missing(monkeypatch):
    text, facts = "Seile sind jährlich zu prüfen, wenn es sich um Außenseile handelt.", {**CHECKED, **yes_no(("aussenseil.geprueft", "jährlich geprüft"))}
    monkeypatch.setitem(ENTITIES, "aussenseil", {"label": "Außenseil", "is": "seil"})
    reading = {"modal": "sind … zu prüfen", "conditions": ["wenn es sich um Außenseile handelt"]}
    assert not MISSING & codes(rule(text, subject="aussenseil", require=f("aussenseil.geprueft"), reading=reading), facts)
    assert MISSING & codes(rule(text, subject="seil", require=f("seil.geprueft"), reading=reading), facts)


def test_a_clause_about_another_provision_is_stated_by_a_reference_to_its_rule():
    texts = ("Matten müssen gereinigt werden.", "Matten, für die Absatz 1 gilt, müssen im Freien liegen.")
    first = rule(texts[0], subject="matte", require=f("matte.gereinigt"), reading={"modal": "müssen"})
    second = {**rule(texts[1], at="doc/par-1/abs-2", subject="matte", when={"rule": "r-1", "is": "applicable"}, require=f("matte.im_freien"),
                     reading={"modal": "müssen", "conditions": ["für die Absatz 1 gilt"]}), "id": "r-2"}
    assert not MISSING & codes([first, second], STORED, *texts, rule_id="r-2")
    assert MISSING & codes([first, {k: v for k, v in second.items() if k != "when"}], STORED, *texts, rule_id="r-2")


def test_an_exception_that_is_left_out_is_reported_beside_a_missing_condition():
    """Only the condition used to be reported. A correction that added it was then refused, because the exception seemed to be
    a problem of its making."""
    text = "Matten, die im Freien liegen, müssen gereinigt werden, ausgenommen Kindermatten."
    record = rule(text, subject="matte", require=f("matte.gereinigt"), reading={"modal": "müssen", "conditions": ["die im Freien liegen"]})
    found = codes(record, STORED)
    assert {"condition_only_quoted", "condition_not_in_logic"} & found and "exception_left_out" in found


# ── two rules or definitions that only look alike ─────────────────────────────────────────────────────────────────────
@pytest.mark.parametrize("measured, reported", [("halle.hoehe", False), ("tuer.hoehe", True)])
def test_the_limit_of_a_part_is_no_special_case_of_the_limit_of_the_whole(measured, reported, monkeypatch):
    """A hall of 5 m and its doors of 2 m: the doors are no kind of hall."""
    monkeypatch.setitem(ENTITIES, "tuer", {"label": "Tür"})
    texts = ("Die Halle muss mindestens 5 m hoch sein." if not reported else "Türen müssen mindestens 5 m hoch sein.", "Türen müssen mindestens 2 m hoch sein, wenn sie innen liegen.")
    facts = {**quantity("halle.hoehe", "Höhe", "m"), **quantity("tuer.hoehe", "Höhe", "m"), **yes_no(("tuer.innen", "liegt innen")),
             "halle.tueren": {"label": "Türen der Halle", "type": "collection", "items": "tuer"}}
    general = rule(texts[0], subject=measured.split(".")[0], require=op(">=", f(measured), q(5, "m")), reading={"modal": "muss"})
    doors = {**rule(texts[1], at="doc/par-1/abs-2", subject="tuer", when=f("tuer.innen"), require=op(">=", f("tuer.hoehe"), q(2, "m")),
                    reading={"modal": "müssen", "conditions": ["wenn sie innen liegen"]}), "id": "r-2"}
    assert ("special_case_not_excepted" in codes([general, doors], facts, *texts, rule_id="r-1")) is reported


def test_how_a_quantity_is_measured_is_no_criterion_of_it():
    """A definition of a kind of object needs its limits as a criterion (more than 60 m long); a quantity has none."""
    text = "Die Raumhöhe ist das Maß vom Boden bis zur Decke, gemessen in einem Abstand von mehr als 1 m von der Wand."
    definition = {"id": "d-1", "type": "definition", "src": ["doc/par-1/abs-1"], "defines": "halle.raumhoehe", "text": text, "reading": {"modal": "ist"}, "review": {"status": "draft"},
                  "means": {"unresolved": "das Maß vom Boden bis zur Decke, gemessen in einem Abstand von mehr als 1 m von der Wand", "reason": "Messvorschrift"}}
    height = quantity("halle.raumhoehe", "Raumhöhe", "m")
    assert "criterion_not_stated" not in codes(definition, height)
    assert "criterion_not_stated" not in codes({k: v for k, v in definition.items() if k != "means"}, height)


def test_a_rule_that_another_provision_derogates_from_is_not_always_applicable():
    """"Matten, für die Absatz 1 gilt": with a derogation from Absatz 1 there are mats it does not apply to."""
    texts = ("Matten müssen gereinigt werden.", "Absatz 1 gilt nicht für Kindermatten.", "Matten, für die Absatz 1 gilt, müssen im Freien liegen.")
    first = rule(texts[0], subject="matte", require=f("matte.gereinigt"), reading={"modal": "müssen"})
    second = {**rule(texts[2], at="doc/par-1/abs-3", subject="matte", when={"rule": "r-1", "is": "applicable"}, require=f("matte.im_freien"),
                     reading={"modal": "müssen", "conditions": ["für die Absatz 1 gilt"]}), "id": "r-3"}
    derogation = {"id": "r-2", "type": "derogation", "text": texts[1], "src": ["doc/par-1/abs-2"], "target": {"rule": "r-1"}, "effect": "not_applicable", "subject": "matte",
                  "when": f("matte.fuer_kinder"), "review": {"status": "draft"}}
    assert "condition_always_met" in codes([first, second], STORED, *texts)
    assert "condition_always_met" not in codes([first, derogation, second], STORED, *texts)


def test_what_defines_a_term_for_another_case_is_asked_for_as_a_case():
    """"A name of its own" was the only way the message offered: right for another thing, wrong for the other case of one term."""
    texts = ("Nutzhöhe ist bei Hallen mit Flachdach die Höhe a.", "Bei Hallen mit Spitzdach ist die Nutzhöhe die Höhe b.")
    facts = {**quantity("halle.nutzhoehe", "Nutzhöhe", "m"), **quantity("halle.a", "Höhe a", "m"), **quantity("halle.b", "Höhe b", "m")}
    records = [{"id": f"d-{n}", "type": "definition", "src": [f"doc/par-1/abs-{n}"], "defines": "halle.nutzhoehe", "text": text, "means": f(name),
                "reading": {"modal": "ist"}, "review": {"status": "draft"}} for n, (text, name) in enumerate(zip(texts, ("halle.a", "halle.b")), 1)]
    legal = document(*texts)
    rs = {"schemaVersion": "3.0", "document": {"id": legal["id"], "title": legal["title"], "language": "de"}, "entities": ENTITIES, "facts": facts, "rules": records}
    [message] = [x["message"] for x in validate(rs, legal).findings if x["code"] == "defined_twice"]
    assert "one of its `cases`" in message and "a name of its own" in message


@pytest.mark.parametrize("text, label, language, reported", [
    ("Das NOT-HALT-Gerät darf nicht verstellt sein.", "NOT-HALT-Gerät verstellt", "de", False),  # an English word in a German text
    ("The rope shall not be wet.", "rope not wet", "en", True),
])
def test_a_negation_is_read_in_the_language_of_the_document(text, label, language, reported):
    subject = "halle" if language == "de" else "rope"
    record = rule(text, subject=subject, modality="must_not", require=f(f"{subject}.zustand"), reading={"modal": "darf nicht" if language == "de" else "shall not"})
    assert ("negation_counted_twice" in codes(record, yes_no((f"{subject}.zustand", label)), language=language)) is reported


# ── stored files need not be valid ────────────────────────────────────────────────────────────────────────────────────
@pytest.mark.parametrize("changed", [
    {"require": {"op": "not", "args": f("seil.nass")}},
    {"require": {"op": ">=", "args": {"fact": "seil.nass"}}},
    {"exceptions": [{"when": f("seil.nass"), "effect": "not_applicable", "text": ["ausgenommen"], "src": "doc/par-1/abs-1"}]},
    {"type": "definition", "defines": "seil", "text": 5},
    {"text": ["Seile"], "reading": {"conditions": "nass"}},
])
def test_a_malformed_record_is_reported_and_stops_no_check(changed):
    record = {**rule("Seile müssen trocken sein.", subject="seil", require=op("not", f("seil.nass"))), **changed}
    legal = document("Seile müssen trocken sein.", "Seile dürfen nicht nass sein.")
    other = {**rule("Seile dürfen nicht nass sein.", at="doc/par-1/abs-2", subject="seil", modality="must_not", require=f("seil.nass")), "id": "r-2"}
    rs = {"schemaVersion": "3.0", "document": {"id": legal["id"], "title": legal["title"], "language": "de"}, "entities": ENTITIES,
          "facts": yes_no(("seil.nass", "nass")), "rules": [record, other]}
    assert "schema" in {x["code"] for x in validate(rs, legal).findings}


# ── what demands nothing ──────────────────────────────────────────────────────────────────────────────────────────────
@pytest.mark.parametrize("text, modal, reported, language", [
    ("Zur Lagerung von Seilen siehe Merkblatt 7.", "siehe", True, "de"),
    ("For the storage of ropes, see also leaflet 7.", "see also", True, "en"),
    ("Für die Lagerung von Seilen gilt Merkblatt 7.", "gilt", False, "de"),  # makes the leaflet binding
    ("Der Hallenwart sieht die Seile durch.", "sieht … durch", False, "de"),
])
def test_a_sentence_that_only_points_to_another_text_is_no_duty(text, modal, reported, language):
    subject = "seil" if language == "de" else "rope"
    kept = {"unresolved": text, "reason": "Merkblatt 7 liegt nicht vor"}
    record = rule(text, subject=subject, require=kept, reading={"modal": modal})
    assert ("reference_as_duty" in codes(record, {}, language=language)) is reported
