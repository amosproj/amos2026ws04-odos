"""Gaps between a text and its rules that made later checks undecidable or wrong (found with the SHACL evaluation of
December 2026): a waiver that no rule takes up or that releases too much, a
limit that only the description states, cases that leave objects undecided, and the wording of another list item counted
as a rule's own. The texts are invented (a climbing hall); each stands for a way of writing requirements, not for a domain."""

from __future__ import annotations

import pytest

from odos.rule_json.validate import validate

from .records import ENTITIES, codes, document, excepted, f, op, q, quantity, rule, yes_no

PART = "doc/par-1"


def count(least, over, condition=True):
    return op(">=", {"op": "count", "over": over, "as": "$x", "args": [condition]}, least)


def every(over, condition):
    return {"op": "all", "over": over, "as": "$x", "args": [condition]}


def some(over, condition):
    return {"op": "any", "over": over, "as": "$x", "args": [condition]}


def things(name, label, items, kind="collection"):
    return {name: {"label": label, "type": kind, "items": items}}


def messages(records, facts, *provisions, code, language="de", rule_id="r-1"):
    legal = document(*provisions, language=language)
    rs = {"schemaVersion": "3.0", "document": {"id": legal["id"], "title": legal["title"], "language": language}, "entities": ENTITIES,
          "facts": facts, "rules": records}
    return [x["message"] for x in validate(rs, legal).findings if x["code"] == code and x["rule"] == rule_id]


# ── what another sentence waives ──────────────────────────────────────────────────────────────────────────────────────
EXITS = {**things("halle.ausgaenge", "Ausgänge", "ausgang"), **yes_no(
    ("halle.ebenerdig", "zu ebener Erde"), ("halle.klein", "klein"), ("ausgang.ueber_treppe", "führt über eine Treppe"),
    ("ausgang.beleuchtet", "beleuchtet"), ("halle.zweiter_ausgang_ueber_leiter", "zweiter Ausgang führt über eine Leiter"), ("halle.leiter_geprueft", "Leiter geprüft"))}
TWO = rule("Jede Halle muss mindestens zwei Ausgänge haben.", subject="halle", require=count(2, "halle.ausgaenge"))
NO_SECOND = "Ein zweiter Ausgang ist nicht erforderlich, wenn die Halle zu ebener Erde liegt."


def waiver(text, when=None, require=None, **more):
    return {**rule(text, subject="halle", modality="may", when=when or f("halle.ebenerdig"), require=require or op("not", count(2, "halle.ausgaenge"))), "id": "r-2", **more}


@pytest.fixture(autouse=True)
def _exit(monkeypatch):
    monkeypatch.setitem(ENTITIES, "ausgang", {"label": "Ausgang"})
    monkeypatch.setitem(ENTITIES, "treppe", {"label": "Treppe"})
    monkeypatch.setitem(ENTITIES, "rampe", {"label": "Rampe"})


@pytest.mark.parametrize("text, language", [
    (NO_SECOND, "de"),
    # what is waived, then a list or a relative clause up to the verb
    ("Ein zweiter Ausgang ist für kleine, zu ebener Erde liegende Hallen nicht erforderlich.", "de"),
    ("A second staircase is not required where the hall is at ground level.", "en"),
])
def test_waiving_the_second_of_a_thing_concerns_the_rule_that_demands_two(text, language):
    demand = TWO if language == "de" else {**TWO, "text": "Every hall shall have at least two staircases."}
    facts = EXITS if language == "de" else {**EXITS, **things("halle.ausgaenge", "staircases", "ausgang")}
    said = messages([demand, waiver(text)], facts, f"{demand['text']} {text}", code="waiver_not_excepted", language=language)
    # one exit is still required: releasing the whole rule would be wrong
    assert said and "`replace`" in said[0] and "at least 1" in said[0]


def test_waiving_the_second_says_nothing_about_a_rule_that_demands_one_or_the_first():
    one = {**TWO, "text": "Jede Halle muss einen beleuchteten Ausgang haben.", "require": some("halle.ausgaenge", f("$x.beleuchtet"))}
    first = {**TWO, "text": "Der erste Ausgang muss über eine Treppe führen.", "require": some("halle.ausgaenge", f("$x.ueber_treppe"))}
    for demand in (one, first):
        assert "waiver_not_excepted" not in codes([demand, waiver(NO_SECOND)], EXITS, f"{demand['text']} {NO_SECOND}", rule_id="r-1")


def test_a_rule_whose_condition_names_the_waived_thing_does_not_demand_it():
    text = "Führt der zweite Ausgang über eine Leiter, muss die Leiter des Ausgangs geprüft sein."
    demand = rule(text, subject="halle", when=f("halle.zweiter_ausgang_ueber_leiter"), require=f("halle.leiter_geprueft"),
                  reading={"modal": "muss … sein", "conditions": ["Führt der zweite Ausgang über eine Leiter"]})
    facts = {**EXITS, **yes_no(("halle.leiter_geprueft", "Leiter des Ausgangs geprüft"))}
    assert "waiver_not_excepted" not in codes([demand, waiver(NO_SECOND)], facts, f"{text} {NO_SECOND}", rule_id="r-1")


@pytest.mark.parametrize("general, text, language", [
    ("Jede Halle muss mindestens eine Treppe haben.", "Statt Treppen sind flache Rampen zulässig.", "de"),
    ("Jede Halle muss mindestens eine Treppe haben.", "Anstelle einer Treppe darf eine flache Rampe angeordnet werden.", "de"),
    ("Every hall shall have at least one stair.", "Instead of stairs, gently sloping ramps are permitted.", "en"),
])
def test_what_a_sentence_permits_instead_is_an_alternative_of_the_rule_it_replaces(general, text, language):
    facts = {**things("halle.treppen", "Treppen, stairs", "treppe"), **yes_no(("halle.flache_rampe", "flache Rampe"))}
    demand = rule(general, subject="halle", require=count(1, "halle.treppen"))
    instead = waiver(text, when=None, require=f("halle.flache_rampe"))
    instead.pop("when")
    said = messages([demand, instead], facts, f"{general} {text}", code="waiver_not_excepted", language=language)
    assert said and "`alternative`" in said[0] and "not_applicable" not in said[0]
    right = {**demand, "exceptions": [excepted(True, text, "alternative", require=f("halle.flache_rampe"))]}
    assert "waiver_not_excepted" not in codes([right, instead], facts, f"{general} {text}", language=language, rule_id="r-1")


def test_an_exception_for_the_cases_of_a_permission_takes_it_up_without_citing_it():
    general, text = "Jede Halle muss eine Treppe haben.", "Hallen ohne Treppe sind zulässig, wenn sie klein sind oder zu ebener Erde liegen."
    facts = {**EXITS, **things("halle.treppen", "Treppe", "treppe"), **yes_no(("halle.treppe_fehlt", "ohne Treppe"))}
    cases = op("or", f("halle.klein"), f("halle.ebenerdig"))
    demand, may = rule(general, subject="halle", require=count(1, "halle.treppen")), waiver(text, when=f("halle.treppe_fehlt"), require=cases)
    assert "waiver_not_excepted" in codes([demand, may], facts, f"{general} {text}", rule_id="r-1")
    # (an exception that cited several places holds none of them: the rule cites them)
    taken_up = {k: v for k, v in excepted(cases, text).items() if k != "src"}
    assert "waiver_not_excepted" not in codes([{**demand, "exceptions": [taken_up]}, may], facts, f"{general} {text}", rule_id="r-1")
    elsewhere = {**taken_up, "when": f("halle.leiter_geprueft")}
    assert "waiver_not_excepted" in codes([{**demand, "exceptions": [elsewhere]}, may], facts, f"{general} {text}", rule_id="r-1")


# ── a waiver of one part ──────────────────────────────────────────────────────────────────────────────────────────────
LIFTS = {**things("halle.aufzuege", "Aufzüge", "aufzug"), **yes_no(
    ("aufzug.fuer_rollstuhl", "nimmt einen Rollstuhl auf"), ("aufzug.haltestellen_ueberall", "Haltestellen in allen Ebenen"),
    ("halle.haltestelle_schwierig", "Haltestellen nur unter besonderen Schwierigkeiten herstellbar"))}
LIFT = "Ein Aufzug der Halle muss einen Rollstuhl aufnehmen können und Haltestellen in allen Ebenen haben."
NO_STOP = "Haltestellen im Keller sind nicht erforderlich, wenn sie nur unter besonderen Schwierigkeiten hergestellt werden können."


def lift(*exceptions):
    require = some("halle.aufzuege", op("and", f("$x.fuer_rollstuhl"), f("$x.haltestellen_ueberall")))
    return rule(LIFT, subject="halle", require=require, **({"exceptions": list(exceptions)} if exceptions else {}))


@pytest.fixture
def _lift(monkeypatch):
    monkeypatch.setitem(ENTITIES, "aufzug", {"label": "Aufzug"})


def test_an_exception_for_one_of_the_things_every_item_needs_does_not_release_the_others(_lift):
    released = excepted(f("halle.haltestelle_schwierig"), NO_STOP)
    assert "exception_wider_than_part" in codes(lift(released), LIFTS, f"{LIFT} {NO_STOP}")
    # what is left is stated: nothing to report
    rest = {**released, "effect": "replace", "require": some("halle.aufzuege", f("$x.fuer_rollstuhl"))}
    assert "exception_wider_than_part" not in codes(lift(rest), LIFTS, f"{LIFT} {NO_STOP}")
    # an exception of the whole duty
    whole = excepted(f("halle.klein"), "Dies gilt nicht für kleine Hallen.")
    assert "exception_wider_than_part" not in codes(lift(whole), {**LIFTS, **yes_no(("halle.klein", "klein"))}, f"{LIFT} Dies gilt nicht für kleine Hallen.")


def test_the_request_for_the_exception_says_that_the_rest_stays_required(_lift):
    waived = {**rule(NO_STOP, subject="halle", modality="may", when=f("halle.haltestelle_schwierig"), require=True), "id": "r-2"}
    said = messages([lift(), waived], LIFTS, f"{LIFT} {NO_STOP}", code="waiver_not_excepted")
    assert said and "`replace`" in said[0] and "not_applicable" not in said[0]


# ── cases and alternatives that leave an object undecided ─────────────────────────────────────────────────────────────
WALLS = {**things("halle.waende", "Wände", "wand"), "halle.klasse": {"label": "Klasse", "type": "enum", "values": ["A", "B", "C"]},
         **yes_no(("wand.fest", "fest"), ("wand.hart", "hart"), ("halle.fest", "fest"), ("halle.hart", "hart"), ("halle.zugang_direkt", "Zugang direkt"), ("halle.vorraum_hell", "Vorraum hell"))}
BY_CLASS = "In Hallen der Klasse A müssen die Wände fest, in Hallen der Klasse B müssen sie hart sein."


def table(prefix, **more):
    return {"cases": [{"when": op("==", f("halle.klasse"), c), "then": f(f"{prefix}.{p}")} for c, p in (("A", "fest"), ("B", "hart"))], **more}


def test_a_table_of_cases_for_every_item_needs_a_default_as_well(monkeypatch):
    monkeypatch.setitem(ENTITIES, "wand", {"label": "Wand"})
    inside = rule(BY_CLASS, subject="halle", require=every("halle.waende", table("$x")))
    assert "cases_without_default" in codes(inside, WALLS)
    covered = {**inside, "when": op("in", f("halle.klasse"), ["A", "B"])}
    decided = {**inside, "require": every("halle.waende", table("$x", **{"else": True}))}
    assert "cases_without_default" not in codes(covered, WALLS) and "cases_without_default" not in codes(decided, WALLS)


# ── the wording of a rule about one list item ─────────────────────────────────────────────────────────────────────────
ITEMS = ("Der Vorraum muss", ["mindestens 2 m breit sein,", "ohne Fenster, ausgenommen zu Fluren, sein,", "höchstens 40 m² groß sein."])
ROOM = {**quantity("halle.breite", "Breite des Vorraums", "m"), **quantity("halle.groesse", "Größe des Vorraums", "m2"), **yes_no(("halle.fenster", "Fenster im Vorraum"))}


def listed(records, *names):
    """The findings on rules about list items of one sentence, by rule."""
    legal = document(ITEMS)
    intro, items = "doc/par-1/abs-1", [f"doc/par-1/abs-1/nr-{n}" for n in (1, 2, 3)]
    legal["sentences"] = [{"id": f"{intro}/satz-1", "unitId": intro, "ranges": [{"elementId": e, "start": 0, "end": len(t)} for e, t in zip([intro, *items], [ITEMS[0], *ITEMS[1]])]}]
    rs = {"schemaVersion": "3.0", "document": {"id": legal["id"], "title": legal["title"], "language": "de"}, "entities": ENTITIES, "facts": ROOM, "rules": records}
    found = validate(rs, legal).findings
    return {(x["rule"], x["code"]) for x in found if x["code"] in names}


@pytest.mark.parametrize("introduction_cited, with_sentence", [(True, True), (True, False), (False, True), (False, False)])
def test_what_another_list_item_says_is_no_wording_of_this_rule(introduction_cited, with_sentence):
    def at(n):
        cited = [*(["doc/par-1/abs-1"] if introduction_cited else []), f"doc/par-1/abs-1/nr-{n}"]
        return [{"element": e, **({"sentence": "doc/par-1/abs-1/satz-1"} if with_sentence else {})} for e in cited]
    wide = rule("Der Vorraum muss mindestens 2 m breit sein.", at=at(1), subject="halle", require=op(">=", f("halle.breite"), q(2, "m")), reading={"modal": "muss … sein"})
    blind = {**rule("Der Vorraum muss ohne Fenster, ausgenommen zu Fluren, sein.", at=at(2), subject="halle", require=op("not", f("halle.fenster")), reading={"modal": "muss … sein"}), "id": "r-2"}
    small = {**rule("Der Vorraum muss höchstens 40 m² groß sein.", at=at(3), subject="halle", require=f("halle.fenster"), reading={"modal": "muss … sein"}), "id": "r-3"}
    found = listed([wide, blind, small], "exception_left_out", "source_value_missing", "description_only")
    # each finding only on the rule whose own item says it
    assert found == {("r-2", "exception_left_out"), ("r-3", "description_only")}


# ── a fact of one of several items ────────────────────────────────────────────────────────────────────────────────────
MATS = {**things("halle.matten", "Matten", "matte"), **yes_no(("matte.weich", "weich"), ("matte.geliehen", "geliehen"), ("halle.boden", "Boden"))}


def test_the_request_for_an_unbound_item_in_an_exception_says_where_it_belongs():
    text = "Alle Matten der Halle, ausgenommen geliehene Matten, müssen weich sein."
    unbound = rule(text, subject="halle", require=every("halle.matten", f("$x.weich")), exceptions=[excepted(f("$x.geliehen"), "ausgenommen geliehene Matten")])
    said = messages([unbound], MATS, text, code="unbound_variable")
    assert said and "`or`" in said[0] and "halle.matten" in said[0]


# ── a limit only the description states ───────────────────────────────────────────────────────────────────────────────
@pytest.mark.parametrize("text, require", [
    # the same limit given once more in brackets, in another unit
    ("Der Schalldruck in der Halle darf 63 Pa (130 dB) nicht überschreiten.", op("<=", f("halle.druck"), q(63, "Pa"))),
    # an excess of 10 % is a factor of 1.1
    ("Der Schalldruck in der Halle darf den Nenndruck um höchstens 10 % überschreiten.", op("<=", f("halle.druck"), op("*", 1.1, f("halle.nenndruck")))),
    ("Der Schalldruck in der Halle muss mindestens 2,5 v. H. des Nenndrucks betragen.", op(">=", f("halle.druck"), op("*", 0.025, f("halle.nenndruck")))),
    ("Der Schalldruck in der Halle muss mindestens 5 vom Hundert des Nenndrucks betragen.", op(">=", f("halle.druck"), op("*", 0.05, f("halle.nenndruck")))),
])
def test_a_limit_stated_in_another_form_is_not_missing(text, require):
    facts = {**quantity("halle.druck", "Schalldruck", "Pa"), **quantity("halle.nenndruck", "Nenndruck", "Pa")}
    record = rule(text, subject="halle", require=require)
    assert not codes(record, facts) & {"source_value_missing", "description_only"}
    # … and one that is wrong still is
    assert codes({**record, "require": op("<=", f("halle.druck"), q(7, "Pa"))}, facts) & {"source_value_missing", "description_only"}


# ── the corrections these findings ask for are taken ──────────────────────────────────────────────────────────────────
def test_an_exception_the_required_fact_names_is_not_left_out():
    text = "Der Vorraum muss ohne Fenster, ausgenommen zu Fluren, sein."
    named = {"halle.ohne_fenster": {"label": "Vorraum ohne Fenster außer zu Fluren", "type": "boolean"}}
    plain = {"halle.ohne_fenster": {"label": "Vorraum ohne Fenster", "type": "boolean"}}
    record = rule(text, subject="halle", require=f("halle.ohne_fenster"), reading={"modal": "muss … sein"})
    assert "exception_left_out" in codes(record, plain) and "exception_left_out" not in codes(record, named)


def test_the_request_for_a_definition_of_itself_names_the_rule_it_may_be():
    circular = {"id": "r-1", "type": "definition", "defines": "halle.fest", "means": op("or", f("halle.fest"), f("halle.hart")), "text": "Die Halle kann fest oder hart sein.",
                "src": ["doc/par-1/abs-1"], "reading": {"modal": "kann … sein"}, "review": {"status": "draft"}}
    said = messages([circular], WALLS, circular["text"], code="cycle")
    assert said and "permits" in said[0] and "requirement" in said[0]


def test_parts_per_million_are_a_unit():
    text = "Der Gehalt an Kohlenmonoxid einer Halle muss unter 100 ppm liegen."
    facts = quantity("halle.kohlenmonoxid", "Gehalt an Kohlenmonoxid", "ppm")

    def found(value, unit):
        return codes([rule(text, subject="halle", require=op("<", f("halle.kohlenmonoxid"), q(value, unit)))], facts, text, rule_id="r-1")
    assert found(100, "ppm") == found(0.01, "%") == set()
    assert "value_not_stated" in found(50, "ppm")
