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
    assert "condition_not_in_logic" in codes(rule(text, subject="seil", require=require, reading={"modal": "sind", "conditions": [quote]}), facts)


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
