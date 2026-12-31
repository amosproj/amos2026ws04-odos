"""Gaps between a text and its rules that made later checks undecidable or wrong (found with the SHACL evaluation of
December 2026): a binding "soll" read as a recommendation, a waiver that no rule takes up or that releases too much, a
limit that only the description states, cases that leave objects undecided, and the wording of another list item counted
as a rule's own. The texts are invented (a climbing hall); each stands for a way of writing requirements, not for a domain."""

from __future__ import annotations

import copy

import pytest

from odos.llm.extraction import correction
from odos.llm.extraction.runner import extract_document
from odos.rule_json.source_text import stated_quantities
from odos.rule_json.validate import validate

from .records import ENTITIES, codes, document, excepted, f, op, q, quantity, rule, yes_no
from .test_v3_extraction import Fake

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


def answer(facts, *rules):
    return {"entities": ENTITIES, "facts": facts, "scopes": [], "rules": [copy.deepcopy(r) for r in rules]}


def run(provisions, first, *replies, calls=2, language="de", document_type="de_legislation"):
    fake = Fake({PART: [first, *replies]})
    legal = {**document(*provisions, language=language), "documentType": document_type}
    result = extract_document(legal, client=fake, max_workers=1, max_model_calls=calls)
    return {r["id"]: r for r in result.rules}, [r["kind"] for r in fake.requests], result


# ── "soll" in a statute ───────────────────────────────────────────────────────────────────────────────────────────────
LENGTH = quantity("halle.laenge", "Länge der Kletterwand", "m")
SHOULD = "Die Kletterwand der Halle soll nicht länger als 30 m sein."


def recommended(text, modal, modality="should", require=None):
    return rule(text, subject="halle", modality=modality, reading={"modal": modal}, require=require or op("<=", f("halle.laenge"), q(30, "m")))


@pytest.mark.parametrize("text, modal", [
    (SHOULD, "soll nicht länger als 30 m sein"),
    ("Die Kletterwände sollen höchstens 30 m lang sein.", "sollen … sein"),
])
def test_soll_in_a_statute_is_a_duty(text, modal):
    rules, asked, _ = run([text], answer(LENGTH, recommended(text, modal)), calls=1)
    assert asked == ["initial"] and rules["r-1"]["modality"] == "must"
    # the reader is told, and still decides
    notes = [a["text"] for a in rules["r-1"]["review"]["ambiguities"]]
    assert len(notes) == 1 and "binds" in notes[0] and modal[:20] in notes[0] and rules["r-1"]["review"]["status"] == "draft"


def test_a_prohibition_with_soll_stays_a_prohibition():
    text = "In der Halle soll nicht gelaufen werden."
    rules, _, _ = run([text], answer(yes_no(("halle.gelaufen", "gelaufen")), recommended(text, "soll nicht", "should_not", f("halle.gelaufen"))), calls=1)
    assert rules["r-1"]["modality"] == "must_not"


@pytest.mark.parametrize("text, modal, document_type", [
    ("Die Kletterwand sollte nicht länger als 30 m sein.", "sollte nicht länger als 30 m sein", "de_legislation"),
    ("Es wird empfohlen, dass die Kletterwand nicht länger als 30 m ist; sie soll hell sein.", "wird empfohlen", "de_legislation"),
    (SHOULD, "soll nicht länger als 30 m sein", "technical_standard"),
])
def test_a_recommendation_stays_one(text, modal, document_type):
    rules, _, _ = run([text], answer(LENGTH, recommended(text, modal)), calls=1, document_type=document_type)
    assert rules["r-1"]["modality"] == "should"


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


def test_a_rule_that_leaves_objects_undecided_is_worth_the_second_request():
    first = rule(BY_CLASS, subject="halle", require=table("halle"), reading={"modal": "müssen"})
    right = {**first, "when": op("in", f("halle.klasse"), ["A", "B"])}
    rules, asked, result = run([BY_CLASS], answer(WALLS, first), {"entities": {}, "facts": {}, "scopes": [], "rules": [right]})
    assert asked == ["initial", "correction"] and rules["r-1"]["when"] == right["when"]
    assert "cases_without_default" not in {x["code"] for x in result.report["validation"]["findings"]}


def test_a_permitted_case_written_as_a_second_duty_is_worth_the_second_request():
    text = "Jede Halle muss einen direkten Zugang haben. Sofern der Zugang nicht direkt ist, muss der Vorraum hell sein."
    direct = rule("Jede Halle muss einen direkten Zugang haben.", subject="halle", require=f("halle.zugang_direkt"), reading={"modal": "muss"})
    case = {**rule("Sofern der Zugang nicht direkt ist, muss der Vorraum hell sein.", subject="halle", when=op("not", f("halle.zugang_direkt")),
                   require=f("halle.vorraum_hell"), reading={"modal": "muss", "conditions": ["Sofern der Zugang nicht direkt ist"]}), "id": "r-2"}
    right = {**direct, "exceptions": [excepted(op("not", f("halle.zugang_direkt")), case["text"], "replace", require=f("halle.vorraum_hell"))]}
    rules, asked, _ = run([text], answer(WALLS, direct, case), {"entities": {}, "facts": {}, "scopes": [], "rules": [right]})
    assert asked == ["initial", "correction"] and rules["r-1"]["exceptions"][0]["effect"] == "replace"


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


def test_a_fact_of_one_of_several_items_is_read_for_an_item():
    text = "Alle Matten der Halle, ausgenommen geliehene Matten, müssen weich sein."
    loose = rule(text, subject="halle", require=every("halle.matten", f("$x.weich")), exceptions=[excepted(f("matte.geliehen"), "ausgenommen geliehene Matten")])
    assert "item_not_named" in codes(loose, MATS)
    right = rule(text, subject="halle", require=every("halle.matten", op("or", f("$x.geliehen"), f("$x.weich"))))
    assert "item_not_named" not in codes(right, MATS)
    # exactly one object is reached: its fact may be read without naming the way
    only_one = {**MATS, **things("halle.matten", "Matte", "matte", "relation")}
    single = rule("Die Matte der Halle muss weich sein.", subject="halle", require=f("matte.weich"))
    assert "item_not_named" not in codes(single, only_one)
    assert "item_not_named" in correction.DECISIVE


def test_the_request_for_an_unbound_item_in_an_exception_says_where_it_belongs():
    text = "Alle Matten der Halle, ausgenommen geliehene Matten, müssen weich sein."
    unbound = rule(text, subject="halle", require=every("halle.matten", f("$x.weich")), exceptions=[excepted(f("$x.geliehen"), "ausgenommen geliehene Matten")])
    said = messages([unbound], MATS, text, code="unbound_variable")
    assert said and "`or`" in said[0] and "halle.matten" in said[0]


# ── a limit only the description states ───────────────────────────────────────────────────────────────────────────────
def test_a_limit_of_the_rules_own_sentence_that_the_logic_lacks_is_worth_the_second_request():
    text = "Die Wand der Halle muss gekennzeichnet sein, sofern sie höher als 4 m ist."
    facts = {**yes_no(("halle.gekennzeichnet", "gekennzeichnet"), ("halle.hoch", "Wand hoch")), **quantity("halle.wandhoehe", "Höhe der Wand", "m")}
    first = rule(text, subject="halle", when=f("halle.hoch"), require=f("halle.gekennzeichnet"),
                 reading={"modal": "muss … sein", "conditions": ["sofern sie höher als 4 m ist"]})
    right = {**first, "when": op(">", f("halle.wandhoehe"), q(4, "m"))}
    rules, asked, _ = run([text], answer(facts, first), {"entities": {}, "facts": {}, "scopes": [], "rules": [right]})
    assert asked == ["initial", "correction"] and rules["r-1"]["when"] == right["when"]
    # a value the rule keeps where a person reads it is not lost, and one that only the sentence next to it states is a question
    label = {**facts, "halle.hoch": {"label": "Wand höher als 4 m", "type": "boolean"}}
    open_point = {**first, "when": {"unresolved": "sofern sie höher als 4 m ist", "reason": "Die Bezugsebene der Höhe fehlt."}}
    assert run([text], answer(label, first), {"rules": []})[1] == run([text], answer(facts, open_point), {"rules": []})[1] == ["initial"]
    apart = {**first, "text": "Die Wand der Halle muss gekennzeichnet sein, sofern sie hoch ist."}
    assert run([text], answer(facts, apart), {"rules": []})[1] == ["initial"]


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


IN_BRACKETS = {**quantity("halle.druck", "Druck", "kPa"), **quantity("halle.schalldruck", "Schalldruck", "Pa"), **quantity("halle.breite", "Breite", "m"),
               **quantity("halle.last", "Last", "kg"), **quantity("halle.frist", "Frist", "h"), **quantity("halle.anteil", "Anteil", "%")}
VALUE_LOST = {"source_value_missing", "description_only"}


@pytest.mark.parametrize("language, text, require, lost", [
    ("de", "Der Druck in der Halle darf 200 kPa (80 °C) nicht überschreiten.", op("<=", f("halle.druck"), q(200, "kPa")), "80 °C"),
    ("de", "Der Druck in der Halle darf 200 kPa (bei höchstens 80 °C) nicht überschreiten.", op("<=", f("halle.druck"), q(200, "kPa")), "80 °C"),
    ("en", "The pressure in the hall shall not exceed 200 kPa (at most 80 °C).", op("<=", f("halle.druck"), q(200, "kPa")), "80 °C"),
    # "=" gives the value of a symbol, not the pressure once more
    ("de", "Der Druck in der Halle darf 200 kPa (T = 80 °C) nicht überschreiten.", op("<=", f("halle.druck"), q(200, "kPa")), "80 °C"),
    ("de", "Der Druck in der Halle darf 200 kPa (höchstens 30 min) nicht überschreiten.", op("<=", f("halle.druck"), q(200, "kPa")), "30 min"),
    # another length, period or level than the one before the bracket
    ("de", "Der Durchgang der Halle muss mindestens 2 m (Schwelle höchstens 3 cm) breit sein.", op(">=", f("halle.breite"), q(2, "m")), "3 cm"),
    ("de", "Die Halle muss binnen 36 Stunden (höchstens 2 Tage) geräumt sein.", op("<=", f("halle.frist"), q(36, "h")), "2 Tage"),
    ("de", "Der Schalldruck in der Halle darf 63 Pa (am Eingang 85 dB) nicht überschreiten.", op("<=", f("halle.schalldruck"), q(63, "Pa")), "85 dB"),
    # a factor
    ("de", "Der Durchgang der Halle muss mindestens 3 m (0,4 H) breit sein.", op(">=", f("halle.breite"), q(3, "m")), "0,4 H"),
])
def test_a_limit_of_its_own_in_brackets_is_missing(language, text, require, lost):
    legal = document(text, language=language)
    # stated in the text of the rule, or only in the wording it cites
    for own_text, code in ((text, "description_only"), ("Halle", "source_value_missing")):
        rs = {"schemaVersion": "3.0", "document": {"id": legal["id"], "title": legal["title"], "language": language}, "entities": ENTITIES,
              "facts": IN_BRACKETS, "rules": [rule(own_text, subject="halle", require=require)]}
        assert [x["code"] for x in validate(rs, legal).findings if x["code"] in VALUE_LOST and f"'{lost}'" in x["message"]] == [code]


@pytest.mark.parametrize("language, text, require", [
    ("de", "Der Schalldruck in der Halle darf 63 Pa (130 dB bezogen auf 20 µPa) nicht überschreiten.", op("<=", f("halle.schalldruck"), q(63, "Pa"))),
    ("de", "Der Schalldruck in der Halle darf 0,2 kPa (höchstens 140 dB(C)) nicht überschreiten.", op("<=", f("halle.schalldruck"), q(200, "Pa"))),
    ("en", "The sound pressure in the hall shall not exceed 112 Pa (135 dB(C) in relation to 20 µPa).", op("<=", f("halle.schalldruck"), q(112, "Pa"))),
    ("de", "Die Halle muss binnen 72 Stunden (drei Tagen) geräumt sein.", op("<=", f("halle.frist"), q(72, "h"))),
    ("en", "The hall shall be cleared within 336 hours (2 weeks).", op("<=", f("halle.frist"), q(336, "h"))),
    ("de", "Die Last der Halle darf 200 kg (0,2 t) nicht überschreiten.", op("<=", f("halle.last"), q(200, "kg"))),
    # the text says that both are the same
    ("de", "Der Anteil in der Halle darf 100 ppm (= 100 cm³/m³) nicht überschreiten.", op("<=", f("halle.anteil"), q(0.01, "%"))),
    ("de", "Die Last der Halle darf 200 kg (entspricht rund 1962 N) nicht überschreiten.", op("<=", f("halle.last"), q(200, "kg"))),
])
def test_a_limit_given_once_more_in_brackets_is_not_missing(language, text, require):
    record = rule(text, subject="halle", require=require)
    assert not codes(record, IN_BRACKETS, language=language) & VALUE_LOST


# ── pressures in bar ──────────────────────────────────────────────────────────────────────────────────────────────────
PRESSURE = {**quantity("halle.druck", "Druck", "bar"), **quantity("halle.breite", "Breite", "m")}


@pytest.mark.parametrize("language, text, require, lost", [
    ("de", "Der Druck in der Halle muss mindestens 2 bar und darf höchstens 5 bar betragen.", op(">=", f("halle.druck"), q(2, "bar")), "5 bar"),
    ("en", "The pressure in the hall shall be at least 2 bar and at most 5 bar.", op(">=", f("halle.druck"), q(2, "bar")), "5 bar"),
    ("de", "Der Druck in der Halle darf 0,5 bar über dem Umgebungsdruck nicht überschreiten.", op("<=", f("halle.druck"), q(5, "bar")), "0,5 bar"),
    ("de", "Der Druck in der Halle darf 1 000 bar nicht überschreiten.", op("<=", f("halle.druck"), q(100, "bar")), "1 000 bar"),
    # a limit of its own in brackets, and a conversion that is wrong
    ("de", "Der Durchgang der Halle muss mindestens 2 m (bei höchstens 5 bar) breit sein.", op(">=", f("halle.breite"), q(2, "m")), "5 bar"),
    ("de", "Der Druck in der Halle darf 5 bar nicht überschreiten.", op("<=", f("halle.druck"), q(50, "kPa")), "5 bar"),
])
def test_a_missing_pressure_in_bar_is_reported(language, text, require, lost):
    legal = document(text, language=language)
    for own_text, code in ((text, "description_only"), ("Halle", "source_value_missing")):
        rs = {"schemaVersion": "3.0", "document": {"id": legal["id"], "title": legal["title"], "language": language}, "entities": ENTITIES,
              "facts": PRESSURE, "rules": [rule(own_text, subject="halle", require=require)]}
        assert [x["code"] for x in validate(rs, legal).findings if x["code"] in VALUE_LOST and f"'{lost}'" in x["message"]] == [code]


@pytest.mark.parametrize("stated, value, unit", [
    ("5 bar", 5, "bar"), ("5 bar", 500, "kPa"), ("5 bar", 500000, "Pa"), ("5 bar", 0.5, "MPa"), ("0,5 bar", 50, "kPa"), ("0,5 bar", 50000, "Pa"),
    ("500 kPa", 5, "bar"), ("50000 Pa", 0.5, "bar"),
    ("5 bar (500 kPa)", 5, "bar"), ("500 kPa (5 bar)", 500000, "Pa"), ("5 bar (= 500 kPa)", 0.5, "MPa"),
])
def test_a_pressure_held_in_another_unit_is_not_missing(stated, value, unit):
    text = f"Der Druck in der Halle darf {stated} nicht überschreiten."
    record = rule(text, subject="halle", require=op("<=", f("halle.druck"), q(value, unit)))
    assert not codes(record, PRESSURE) & VALUE_LOST


@pytest.mark.parametrize("language, text, found", [
    ("de", "Der Druck darf 0,5 bar über dem Umgebungsdruck betragen.", [(0.5, "bar")]),
    ("en", "The hall shall have 10 bar hoses and a gauge up to 16 bar.", [(10, "bar"), (16, "bar")]),
    ("en", "The pressure shall not exceed 5 bar/500 kPa.", [(5, "bar"), (500, "kPa")]),
    # a room, a thing or cash
    ("de", "Die Halle darf höchstens 1 Bar haben.", []),
    ("de", "Die Halle darf höchstens 2 Bars und 5 Barhocker haben.", []),
    ("de", "Die Halle muss 5 barrierefreie Plätze haben.", []),
    ("de", "Ein bar gezahlter Eintritt muss quittiert werden.", []),
    ("en", "The hall shall have a bar and not more than two bar counters.", []),
    ("en", "The label shall show 2 bar codes or 3 bar-codes.", []),
    ("en", "The hall shall have 5 bars.", []),
    # a product with a volume, a rate
    ("de", "Das Produkt darf 50 bar·L, 60 bar · l oder 500 bar L nicht überschreiten.", []),
    ("de", "Das Produkt darf 50 bar\u0387L nicht überschreiten.", []),  # the dot of the Official Journal
    ("en", "The pressure shall not rise by more than 3 bar/min.", []),
])
def test_bar_is_a_pressure_only_as_the_symbol_after_a_figure(language, text, found):
    assert [(x.value, x.unit) for x in stated_quantities(text, language)] == found


# ── a permission written as a definition of itself ────────────────────────────────────────────────────────────────────
def test_a_definition_in_terms_of_itself_may_be_corrected_into_the_rule_it_is():
    text = "Der zweite Ausgang kann eine Treppe oder eine Leiter sein."
    facts = yes_no(("halle.ausgang_treppe", "Ausgang über Treppe"), ("halle.ausgang_leiter", "Ausgang über Leiter"))
    either = op("or", f("halle.ausgang_treppe"), f("halle.ausgang_leiter"))
    circular = {"id": "r-1", "type": "definition", "defines": "halle.ausgang_leiter", "means": either, "text": text, "src": ["doc/par-1/abs-1"],
                "reading": {"modal": "kann … sein"}, "review": {"status": "draft"}}
    right = rule(text, subject="halle", modality="may", require=either, reading={"modal": "kann … sein"})
    rules, asked, result = run([text], answer(facts, circular), {"entities": {}, "facts": {}, "scopes": [], "rules": [right]})
    assert asked == ["initial", "correction"] and rules["r-1"]["type"] == "requirement" and rules["r-1"]["modality"] == "may"
    assert not [x for x in result.report["validation"]["findings"] if x["category"] == "invalid_logic"]


# ── the corrections these findings ask for are taken ──────────────────────────────────────────────────────────────────
def reply(*rules):
    return {"entities": {}, "facts": {}, "scopes": [], "rules": list(rules)}


def test_what_releases_single_items_may_move_from_an_exception_into_the_requirement():
    texts = ["Alle Matten der Halle müssen weich sein.", "Dies gilt nicht für geliehene Matten."]
    released = {**excepted(f("matte.geliehen"), texts[1]), "src": {"element": "doc/par-1/abs-2"}}
    loose = rule(texts[0], subject="halle", require=every("halle.matten", f("$x.weich")), exceptions=[released],
                 reading={"modal": "müssen … sein", "exceptions": [texts[1]]})
    right = {**loose, "require": every("halle.matten", op("or", f("$x.geliehen"), f("$x.weich")))}
    right.pop("exceptions")
    for exception in (released, {**released, "when": f("$x.geliehen")}):
        rules, _, result = run(texts, answer(MATS, {**loose, "exceptions": [exception]}), reply(right))
        assert rules["r-1"]["require"] == right["require"] and "exceptions" not in rules["r-1"]
        # the sentence the exception cited stays cited
        assert "doc/par-1/abs-2" in {s if isinstance(s, str) else s["element"] for s in rules["r-1"]["src"]}
    # an exception that is simply gone is still refused
    lost = {**right, "require": loose["require"]}
    rules, _, _ = run(texts, answer(MATS, loose), reply(lost))
    assert rules["r-1"]["exceptions"]


def test_a_waiver_says_when_it_applies_not_that_its_case_is_absent():
    text = "Ein zweiter Ausgang ist für kleine Hallen nicht erforderlich."
    may = waiver(text, when=f("halle.klein"), reading={"modal": "ist … nicht erforderlich", "conditions": ["für kleine Hallen"]})
    first = {**TWO, "reading": {"modal": "muss … haben"}}
    right = {**first, "exceptions": [excepted(f("halle.klein"), text, "replace", require=count(1, "halle.ausgaenge"))],
             "reading": {"modal": "muss … haben", "exceptions": [text]}}
    rules, _, _ = run([f"{TWO['text']} {text}"], answer(EXITS, first, may), reply(right))
    assert rules["r-1"]["exceptions"][0]["effect"] == "replace"
    # the opposite case is not what the sentence waives
    turned = {**right, "exceptions": [excepted(op("not", f("halle.klein")), text, "replace", require=count(1, "halle.ausgaenge"))]}
    rules, _, _ = run([f"{TWO['text']} {text}"], answer(EXITS, first, may), reply(turned))
    assert "exceptions" not in rules["r-1"]


def test_a_quote_the_text_does_not_contain_is_left_out_of_a_right_correction():
    first = rule(BY_CLASS, subject="halle", require=table("halle"), reading={"modal": "müssen"})
    right = {**first, "when": op("in", f("halle.klasse"), ["A", "B"]), "reading": {"modal": "müssen", "conditions": ["in Hallen der Klassen A oder B"]}}
    rules, _, result = run([BY_CLASS], answer(WALLS, first), reply(right))
    assert rules["r-1"]["when"] == right["when"] and not rules["r-1"]["reading"].get("conditions")
    assert "quote_not_in_source" not in {x["code"] for x in result.report["validation"]["findings"]}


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


def test_a_collection_whose_name_says_what_the_replaced_fact_said_is_no_loss():
    text = "Trennwände zwischen Kletterwand und Zuschauern sind nur zulässig, wenn eine Rettung möglich ist."
    facts = {**yes_no(("trennwand.zwischen_wand_und_zuschauern", "Trennwand zwischen Kletterwand und Zuschauern"),
                      ("halle.rettung_moeglich", "Rettung möglich")),
             **things("halle.trennwaende", "Trennwände zwischen Kletterwand und Zuschauern", "trennwand"),
             **things("halle.waende", "Trennwände", "trennwand")}
    before = rule(text, subject="halle", modality="may", when=f("halle.rettung_moeglich"), require=f("trennwand.zwischen_wand_und_zuschauern"))

    def after(over):
        return {**before, "modality": "must", "when": {"op": "exists", "over": over}, "require": f("halle.rettung_moeglich")}
    asked = {"fact_of_other_entity", "restriction_as_permission"}
    assert correction.regression(before, after("halle.trennwaende"), asked, {}, facts, text) is None
    assert correction.regression(before, after("halle.waende"), asked, {}, facts, text)  # (between what is lost)


def test_parts_per_million_are_a_unit():
    text = "Der Gehalt an Kohlenmonoxid einer Halle muss unter 100 ppm liegen."
    facts = quantity("halle.kohlenmonoxid", "Gehalt an Kohlenmonoxid", "ppm")

    def found(value, unit):
        return codes([rule(text, subject="halle", require=op("<", f("halle.kohlenmonoxid"), q(value, unit)))], facts, text, rule_id="r-1")
    assert found(100, "ppm") == found(0.01, "%") == set()
    assert "value_not_stated" in found(50, "ppm")
