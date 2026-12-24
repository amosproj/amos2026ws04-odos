"""Names, units and declarations when a document is extracted again: a valid rule stays valid, and a decision keeps what it
was made on, however another run declared the same names. The rules are invented."""

from __future__ import annotations

import copy

import pytest

from odos.llm.extraction.incremental import merge_previous
from odos.llm.extraction.results import ExtractionResult
from odos.llm.extraction.runner import correction_suggestions
from odos.llm.extraction.vocabulary import Part, Vocabulary, merge
from odos.rule_json.review import dependency_sha256, sha256
from odos.rule_json.validate import reader, validate

from .records import document, f, op, q, quantity, yes_no


def rule(id, text, n=1, **parts):
    return {"id": id, "type": "requirement", "modality": "must", "src": [f"doc/par-1/abs-{n}"], "text": text, "review": {"status": "draft", "origin": "llm"}, **parts}


def ruleset(rules, facts, entities, scopes=()):
    return {"schemaVersion": "3.0", "document": {"id": "seilordnung", "title": "Seilordnung (erfunden)", "language": "de"}, "entities": copy.deepcopy(entities),
            "facts": copy.deepcopy(facts), **({"scopes": copy.deepcopy(list(scopes))} if scopes else {}), "rules": copy.deepcopy(list(rules)),
            "_generation": {"runId": "f" * 32, "coverage": {"scope": ["doc/par-1"]}, "counts": {}}}


def again(previous, rules, facts, entities, legal, decisions=None, run=2, scopes=()):
    """The rule set after another run, as the job makes it: its answer is first put into the names the rule set knows."""
    part = Part("p1", 0, copy.deepcopy(entities), copy.deepcopy(facts), copy.deepcopy(list(scopes)), copy.deepcopy(list(rules)))
    known = merge([part], Vocabulary.from_rulesets(("previous", previous)))
    found = ruleset(known.rules, known.facts, known.entities, known.scopes)
    generation, records = {**found.pop("_generation"), "runId": f"{run:08d}" * 4}, found.pop("rules")
    result = merge_previous(ExtractionResult(rules=records, generation=generation, report={}, header=found), copy.deepcopy(previous),
                            {"extractionId": "first", "rules": decisions or {}, "scopes": {}}, legal)
    return {**result.header, "rules": result.rules, "_generation": result.generation}


def decided(rs, id, state="accepted", **entry):
    record = next(r for r in rs["rules"] if r["id"] == id)
    return {id: {"state": state, "edited": False, "ruleSha256": sha256(record), "dependencySha256": dependency_sha256(rs, id), "effectiveRule": None, **entry}}


def invalid(rs, legal=None):
    return [(x["rule"], x["code"], x["message"]) for x in validate(rs, legal).findings if x["category"] == "invalid_logic"]


def ids(rs):
    return [r["id"] for r in rs["rules"]]


def said(rs):
    """The rules without the notes and open points for the reviewer."""
    return [{k: v for k, v in r.items() if k != "review"} for r in rs["rules"]]


SEIL = {"seil": {"label": "Seil"}}
CHILDREN = "Neue Seile für Kinder müssen mindestens 8 mm dick sein."
THICK = rule("r-1", CHILDREN, subject="seil", when=f("seil.fuer_kinder"), require=op(">=", f("seil.dicke"), q(8, "mm")))
THICKNESS = {**quantity("seil.dicke", "Dicke", "mm"), **yes_no(("seil.fuer_kinder", "für Kinder"))}


def test_a_reading_put_aside_beside_a_decided_rule_is_not_added_by_a_later_run():
    """Its facts used to stay declared after the second run, and the third one then took the same reading for a statement of
    its own: every second extraction of a reviewed document added such rules."""
    reading = {**THICK, "id": "r-5", "when": op("and", f("seil.fuer_kinder"), f("seil.neu"))}
    names = {**THICKNESS, **yes_no(("seil.neu", "neu"))}
    current = ruleset([THICK], THICKNESS, SEIL)
    decisions, legal = decided(current, "r-1"), document(CHILDREN)
    for run in range(2, 12):
        current = again(current, [reading], names, SEIL, legal, decisions, run)
        assert ids(current) == ["r-1"] and len(current["_generation"]["otherReadings"]) == 1
        assert dependency_sha256(current, "r-1") == decisions["r-1"]["dependencySha256"]


def test_an_edit_made_of_a_reading_that_was_put_aside_is_the_one_that_later_runs_are_compared_with():
    reading = {**THICK, "id": "r-5", "when": op("and", f("seil.fuer_kinder"), f("seil.neu"))}
    names, legal = {**THICKNESS, **yes_no(("seil.neu", "neu"))}, document(CHILDREN)
    current = again(ruleset([THICK], THICKNESS, SEIL), [reading], names, SEIL, legal, decided(ruleset([THICK], THICKNESS, SEIL), "r-1"))
    [offered] = current["_generation"]["otherReadings"]
    edited = {**offered["record"], "id": "r-1"}
    now = again(current, [reading], names, SEIL, legal, decided(current, "r-1", edited=True, effectiveRule=edited), run=3)
    assert ids(now) == ["r-1"] and now["_generation"]["incremental"]["alreadyStated"] == [{"id": "r-1", "candidate": "r-5"}]
    assert now["_generation"]["carriedReviews"]["r-1"]["effectiveRule"] == edited


CLASSES = ["Seile müssen der Klasse A entsprechen.", "Seile für Kinder müssen der Klasse C entsprechen."]


def test_a_value_only_later_runs_list_makes_one_new_name_and_not_one_per_run():
    """An accepted rule reads the scale, so its list stays as it is and the later rule gets a name of its own. Compared
    before it had that name, it looked new in every run."""
    first, second = (rule(f"r-{n}", text, n, subject="seil", require=op("==", f("seil.klasse"), value)) for n, (text, value) in enumerate(zip(CLASSES, "AC"), 1))
    second["when"] = f("seil.fuer_kinder")
    def scale(*values): return {"seil.klasse": {"label": "Klasse", "type": "enum", "values": list(values)}}
    current = ruleset([first], scale("A", "B"), SEIL)
    decisions, legal = decided(current, "r-1"), document(*CLASSES)
    for run in range(2, 12):
        current = again(current, [first, second], {**scale(*("BC" if run % 2 else "ABC")), **yes_no(("seil.fuer_kinder", "für Kinder"))}, SEIL, legal, decisions, run)
        assert ids(current) == ["r-1", "r-2"] and not invalid(current, legal)
        assert sorted(n for n in current["facts"] if "klasse" in n) == ["seil.klasse", "seil.klasse_2"]
        assert dependency_sha256(current, "r-1") == decisions["r-1"]["dependencySha256"]


GEAR = {"ausruestung": {"label": "Ausrüstung"}, "seil": {"label": "Seil", "is": "ausruestung"}, "halle": {"label": "Halle"}}
ROPES = {"halle.seil": {"label": "Seil", "type": "relation", "items": "seil"}, "halle.seile": {"label": "Seile", "type": "collection", "items": "seil"}}
INTERVAL = "Die Prüfung von Seilen darf höchstens 365 Tage zurückliegen."


@pytest.mark.parametrize("read, subject", [
    (op("<=", f("ausruestung.pruefung"), q(365, "d")), "seil"),  # by the name it is declared under
    (op("<=", f("seil.pruefung"), q(365, "d")), "seil"),  # by the name of a subtype
    (op("<=", f("halle.seil.pruefung"), q(365, "d")), "halle"),  # at the end of a path
    ({"op": "all", "over": "halle.seile", "as": "$s", "args": [op("<=", f("$s.pruefung"), q(365, "d"))]}, "halle"),  # for each member
])
@pytest.mark.parametrize("state", ["draft", "accepted"])
def test_a_rule_keeps_the_fact_it_means_however_it_reads_it(read, subject, state):
    """The first run declares the test as yes or no, the second as the days since it. Only a fact read by its declared name
    used to get a name of its own; read in another way, it became the other fact, and the valid rule invalid."""
    checked = rule("r-1", "Ausrüstung muss geprüft sein.", subject="ausruestung", require=f("ausruestung.pruefung"))
    second = rule("r-2", INTERVAL, 2, subject=subject, require=read)
    days, legal = {**quantity("ausruestung.pruefung", "Prüfung", "d"), **ROPES}, document("Ausrüstung muss geprüft sein.", INTERVAL)
    first = ruleset([checked], {**yes_no(("ausruestung.pruefung", "Prüfung")), **ROPES}, GEAR)
    assert not invalid(ruleset([second], days, GEAR))
    now = again(first, [second], days, GEAR, legal, decided(first, "r-1") if state == "accepted" else None)
    assert ids(now) == ["r-1", "r-2"] and not invalid(now, legal) and said(now)[0] == said(first)[0]
    assert now["facts"]["ausruestung.pruefung"]["type"] == "boolean"
    once_more = again(now, [second], days, GEAR, legal, run=3)
    assert said(once_more) == said(now) and once_more["facts"] == now["facts"]


def test_a_fact_that_another_answer_declares_for_the_subtype_does_not_hide_the_inherited_one():
    """One answer declares the check of all equipment and reads it for each rope, another one the check of ropes, with other
    values. What the first one reads is still what it declared."""
    inherited, for_ropes = yes_no(("ausruestung.pruefung", "Prüfung")), {"seil.pruefung": {"label": "Prüfung", "type": "enum", "values": ["jährlich", "monatlich"]}}
    each = rule("r-1", INTERVAL, subject="halle", require={"op": "all", "over": "halle.seile", "as": "$s", "args": [f("$s.pruefung")]})
    for order in ((0, 1), (1, 0)):
        merged = merge([Part("a", order[0], copy.deepcopy(GEAR), {**inherited, **ROPES}, [], [copy.deepcopy(each)]), Part("b", order[1], {}, dict(for_ropes), [], [])], Vocabulary())
        assert not invalid(ruleset(merged.rules, merged.facts, merged.entities))


MANUAL = ["Der Maschine muss eine Anleitung beiliegen.", "Die Anleitung der Maschine muss in deutscher Sprache abgefasst sein."]


@pytest.mark.parametrize("kind, read", [
    ("relation", f("anleitung.deutsch")),  # the relation is not named: it is the only one that leads there
    ("relation", f("maschine.anleitung.deutsch")),
    ("collection", {"op": "all", "over": "maschine.anleitung", "as": "$a", "args": [f("$a.deutsch")]}),
])
def test_a_relation_that_another_run_declares_as_yes_or_no_still_leads_to_its_object(kind, read):
    first = ruleset([rule("r-1", MANUAL[0], subject="maschine", require=f("maschine.anleitung"))], yes_no(("maschine.anleitung", "Anleitung")), {"maschine": {"label": "Maschine"}})
    second, legal = rule("r-2", MANUAL[1], 2, subject="maschine", require=read), document(*MANUAL)
    entities = {"maschine": {"label": "Maschine"}, "anleitung": {"label": "Anleitung"}}
    facts = {"maschine.anleitung": {"label": "Anleitung", "type": kind, "items": "anleitung"}, **yes_no(("anleitung.deutsch", "in deutscher Sprache"))}
    assert not invalid(ruleset([second], facts, entities))
    now = again(first, [second], facts, entities, legal, decided(first, "r-1"))
    assert ids(now) == ["r-1", "r-2"] and not invalid(now, legal)


def test_a_correction_for_a_scope_reads_the_fact_of_the_answer_it_comes_from():
    """Two parts of one run mean different things by one name: the second gets `_2`. A correction the first part suggests for
    its scope was put into the names of the second one, because no rule of the first part could tell where it came from."""
    texts = ["Die Vorschrift gilt für Seile der Klasse.", "Seile müssen mindestens 22 kN tragen.", "Seile der Klasse müssen gekennzeichnet sein.", "Seile der Klasse sind zu prüfen."]
    klass, load = {"label": "Klasse", "type": "boolean"}, {"label": "Klasse", "type": "quantity", "unit": "kN"}
    scope = {"id": "s-1", "src": ["doc/par-1/abs-1"], "text": texts[0], "governs": "document", "subject": "seil"}
    marked = rule("r-3", texts[2], 3, subject="seil", when=f("seil.klasse"), require=f("seil.gekennzeichnet"))
    loaded = rule("r-2", texts[1], 2, subject="seil", require=op(">=", f("seil.klasse"), q(22, "kN")))
    checked = rule("r-4", texts[3], 4, subject="seil", when=f("seil.klasse"), require=f("seil.geprueft"))
    for order in ((0, 1, 2), (2, 0, 1)):
        merged = merge([Part("a", order[0], dict(SEIL), {"seil.klasse": klass, **yes_no(("seil.gekennzeichnet", "gekennzeichnet"))}, [copy.deepcopy(scope)], [copy.deepcopy(marked)]),
                        Part("b", order[1], dict(SEIL), {"seil.klasse": load}, [], [copy.deepcopy(loaded)]),
                        Part("c", order[2], dict(SEIL), {"seil.klasse": klass, **yes_no(("seil.geprueft", "geprüft"))}, [], [copy.deepcopy(checked)])], Vocabulary())
        outcome = {"kind": "scope", "target": "s-1", "outcome": "suggested", "suggestion": {**scope, "when": f("seil.klasse")}, "changes": ["when: added seil.klasse"], "declarations": {}}
        [suggestion] = correction_suggestions([{"targetId": "a", "report": {"correction": {"outcomes": [outcome]}}}], merged,
                                              {"rules": merged.rules, "scopes": merged.scopes, "facts": merged.facts, "entities": merged.entities})
        assert merged.facts[suggestion["record"]["when"]["fact"]]["type"] == "boolean"
        assert not invalid({**ruleset(merged.rules, merged.facts, merged.entities), "scopes": [suggestion["record"]]})


def test_a_decision_keeps_the_unit_it_was_made_on():
    """The reviewer rejected a rule because its unit is none. The next run declares the fact with a proper one: the rejected
    rule keeps the old declaration, and so does the rejection."""
    text = "Die Prüflast muss mindestens das 4-fache der Nennlast betragen."
    crane, legal = {"kran": {"label": "Kran"}}, document(text)
    first = ruleset([rule("r-1", text, subject="kran", require=op(">=", f("kran.prueflast"), q(4, "Q")))], quantity("kran.prueflast", "Prüflast", "Q"), crane)
    rejected = decided(first, "r-1", "rejected", rejection="extraction_error")
    right = rule("r-1", text, subject="kran", require=op(">=", f("kran.prueflast"), op("*", 4, f("kran.nennlast"))))
    now = again(first, [right], {**quantity("kran.prueflast", "Prüflast", "kN"), **quantity("kran.nennlast", "Nennlast", "kN")}, crane, legal, rejected)
    assert now["rules"][0] == first["rules"][0] and dependency_sha256(now, "r-1") == rejected["r-1"]["dependencySha256"]
    assert len(now["rules"]) == 2 and not [x for x in invalid(now, legal) if x[0] == now["rules"][1]["id"]]


LENGTH = ["Seile müssen lang genug sein.", "Seile müssen mindestens 5 m lang sein."]


@pytest.mark.parametrize("state", ["draft", "accepted"])
@pytest.mark.parametrize("before, after, second", [
    ({"label": "Länge", "type": "quantity"}, {"label": "Länge", "type": "quantity", "unit": "m"}, op(">=", f("seil.laenge"), q(5, "m"))),  # no unit yet
    ({"label": "Klasse", "type": "enum", "values": ["1", "2"]}, {"label": "Klasse", "type": "enum", "values": [1, 2, 3]}, op("in", f("seil.laenge"), [2, 3])),
    ({"label": "Klasse", "type": "enum", "values": [1, 2]}, {"label": "Klasse", "type": "enum", "values": ["1", "2", "3"]}, op("in", f("seil.laenge"), ["2", "3"])),
    ({"label": "Klasse", "type": "enum", "values": [1, 2]}, {"label": "Klasse", "type": "enum", "values": ["1", "2"]}, op("==", f("seil.laenge"), "2")),
])
def test_a_missing_unit_and_numbers_listed_as_text_leave_a_valid_comparison_valid(before, after, second, state):
    known = rule("r-1", LENGTH[0], subject="seil", require=op("known", f("seil.laenge")))
    first, legal = ruleset([known], {"seil.laenge": before}, SEIL), document(*LENGTH)
    found = rule("r-2", LENGTH[1], 2, subject="seil", require=second)
    assert not invalid(ruleset([found], {"seil.laenge": after}, SEIL))
    decisions = decided(first, "r-1") if state == "accepted" else None
    now = again(first, [found], {"seil.laenge": after}, SEIL, legal, decisions)
    assert not [x for x in invalid(now, legal) if x[0] == "r-2"]
    if decisions:
        assert now["rules"][0] == known and dependency_sha256(now, "r-1") == decisions["r-1"]["dependencySha256"]


def test_a_rule_that_others_refer_to_stays_about_its_object():
    """A later version of a draft may be about another object. Rules that refer to the draft would then refer to a rule about
    something else (EMC directive: "that person", once the device and once its manufacturer)."""
    texts = ["Für das Gerät liegen Unterlagen vor, die vollständig und aktuell sind.", "Liegen sie vor, trägt das Gerät ein Zeichen."]
    entities = {"geraet": {"label": "Gerät"}, "hersteller": {"label": "Hersteller"}}
    maker = {"geraet.hersteller": {"label": "Hersteller", "type": "relation", "items": "hersteller"}}
    papers = {**maker, **yes_no(("geraet.unterlagen_vollstaendig", "Unterlagen vollständig"), ("geraet.unterlagen_aktuell", "Unterlagen aktuell"), ("geraet.zeichen", "Zeichen"))}
    first = ruleset([rule("r-1", texts[0], subject="geraet", require=f("geraet.unterlagen_vollstaendig")),
                     rule("r-2", texts[1], 2, subject="geraet", when={"rule": "r-1", "is": "met"}, require=f("geraet.zeichen"))], papers, entities)
    more = rule("r-1", texts[0], subject="hersteller", require=op("and", f("geraet.unterlagen_vollstaendig"), f("geraet.unterlagen_aktuell")))
    legal = document(*texts)
    assert not invalid(first, legal)
    now = again(first, [more], papers, entities, legal)
    assert not [x for x in invalid(now, legal) if x[0] == "r-2"] and next(r for r in now["rules"] if r["id"] == "r-1")["subject"] == "geraet"


def test_answers_without_a_unit_do_not_take_the_name_from_one_with_a_unit():
    """Three answers declare one name as a list, as a length and as a length without a unit. The rule of the second one used
    to be tested against a declaration that was not the one kept, and read the list in the end."""
    declared = ({"label": "Teil", "type": "enum", "values": ["1", "2"]}, {"label": "Teil", "type": "quantity", "unit": "mm"}, {"label": "Teil", "type": "quantity"})
    rules = ([], [rule("r-1", "a", subject="seil", require=op("<=", f("seil.teil"), q(3, "mm")))], [rule("r-2", "b", 2, subject="seil", require=op(">=", f("seil.teil"), 2))])
    results = [merge([Part(key, order[n], dict(SEIL), {"seil.teil": dict(declared[n])}, [], copy.deepcopy(rules[n])) for n, key in enumerate("abc")], Vocabulary())
               for order in ((0, 1, 2), (2, 1, 0), (1, 2, 0))]
    for merged in results:
        assert not [x for x in invalid(ruleset(merged.rules, merged.facts, merged.entities)) if x[0]] and merged.facts == results[0].facts


# ── the way from one object to another, which a rule reads through without naming it ──────────────────────────────────
HALL = {"halle": {"label": "Kletterhalle"}, "seil": {"label": "Seil"}}
INDOOR = ["Seile in beheizten Hallen müssen imprägniert sein.", "Reserveseile müssen beschriftet sein."]
WAY = {**yes_no(("halle.beheizt", "beheizt"), ("seil.impraegniert", "imprägniert"), ("seil.beschriftet", "beschriftet")),
       "halle.seile": {"label": "Seile", "type": "collection", "items": "seil"}}
IMPREGNATED = rule("r-1", INDOOR[0], subject="seil", when=f("halle.beheizt"), require=f("seil.impraegniert"))
def labelled(ropes): return rule("r-2", INDOOR[1], 2, subject="halle", require={"op": "all", "over": ropes, "as": "$s", "args": [f("$s.beschriftet")]})


@pytest.mark.parametrize("state", [None, "accepted"])
@pytest.mark.parametrize("name, decl, rules, kept", [
    ("halle.bestand", {"label": "Bestand", "type": "collection", "items": "seil"}, [IMPREGNATED], ["halle.seile"]),  # named by no rule
    ("seil.halle", {"label": "Halle", "type": "relation", "items": "halle"}, [IMPREGNATED], ["halle.seile"]),  # the same way back
    ("halle.seil", {"label": "Seil", "type": "collection", "items": "seil"}, [IMPREGNATED, labelled("halle.seil")], ["halle.seile"]),  # one or several
    ("halle.reserve", {"label": "Reserveseile", "type": "collection", "items": "seil"}, [IMPREGNATED, labelled("halle.reserve")],
     ["halle.reserve", "halle.seile"]),  # really another one
], ids=["not-named", "way-back", "number", "another"])
def test_a_second_way_to_an_object_takes_no_decision_from_a_rule_that_reads_it_through_the_first(name, decl, rules, kept, state):
    """ "beheizt" of the hall in a rule about ropes is read through the collection that has the ropes, which the rule does not
    name. Another way is left out where nobody needs it, and it never changes what was decided."""
    first, legal = ruleset([IMPREGNATED], WAY, HALL), document(*INDOOR)
    assert not invalid(first, legal)
    decisions = decided(first, "r-1", state) if state else None
    current = first
    for run in range(2, 6):
        current = again(current, rules, {**{n: d for n, d in WAY.items() if n != "halle.seile"}, name: decl}, HALL, legal, decisions, run)
        assert not invalid(current, legal) and ids(current) == [r["id"] for r in rules]
        assert sorted(n for n, d in current["facts"].items() if "items" in d) == kept
        decisions = current["_generation"]["carriedReviews"]
        assert not state or decisions["r-1"]["dependencySha256"] == dependency_sha256(current, "r-1")


def test_a_rule_keeps_the_collection_it_reads_its_whole_through():
    """The first answer declared the name as a relation (one rope), which does not lead from the rope back to its hall."""
    first = ruleset([rule("r-2", INDOOR[1], 2, subject="halle", require=f("halle.beheizt"))],
                    {**yes_no(("halle.beheizt", "beheizt")), "halle.seile": {"label": "Seil", "type": "relation", "items": "seil"}}, HALL)
    after = again(first, [IMPREGNATED], WAY, HALL, document(*INDOOR))
    assert sorted(ids(after)) == ["r-1", "r-2"] and not invalid(after)
    assert {d["type"] for d in after["facts"].values() if "items" in d} == {"relation", "collection"}


def test_a_second_way_stays_where_a_rule_can_read_the_object_only_through_it():
    """The hall of a rope is not one of the ropes of a hall that has a single rope: from the hall, "the rope" leads there only."""
    way = {**yes_no(("halle.beheizt", "beheizt"), ("seil.neu", "neu")), "seil.halle": {"label": "Halle", "type": "relation", "items": "halle"}}
    texts = ["Seile dürfen nur in beheizten Hallen hängen.", "Hallen mit neuem Seil müssen beheizt sein."]
    first = ruleset([rule("r-1", texts[0], subject="seil", require=f("halle.beheizt"))], way, HALL)
    back = rule("r-2", texts[1], 2, subject="halle", when=f("seil.neu"), require=f("halle.beheizt"))
    ropes = {**{n: d for n, d in way.items() if "items" not in d}, "halle.seil": {"label": "Seil", "type": "relation", "items": "seil"}}
    after = again(first, [back], ropes, HALL, document(*texts))
    assert ids(after) == ["r-1", "r-2"] and not invalid(after, document(*texts))


# ── what rules refer to ───────────────────────────────────────────────────────────────────────────────────────────────
MAT = {"matte": {"label": "Matte"}, "halle": {"label": "Halle"}}
MAT_FACTS = {**quantity("matte.hoehe", "Höhe", "cm"),
             **yes_no(("matte.geprueft", "geprüft"), ("matte.gekennzeichnet", "gekennzeichnet"), ("matte.vorfuehrung", "Vorführung"), ("halle.geoeffnet", "geöffnet"))}
CHAIN = ["Matten müssen mindestens 30 cm hoch sein.", "Matten, für die Absatz 1 gilt, müssen geprüft sein.",
         "Matten, die nach Absatz 2 zu prüfen sind, müssen gekennzeichnet sein.", "Absatz 2 gilt nicht bei Vorführungen.", "Die Halle muss geöffnet sein."]
OPEN = rule("r-1", CHAIN[4], 5, subject="halle", require=f("halle.geoeffnet"))
def applies(to): return {"rule": to, "is": "applicable"}


def chain(high="r-1", checked="r-2", marked="r-3"):
    """Four rules of which each needs another one."""
    show = {k: v for k, v in rule("g-1", CHAIN[3], 4, subject="matte", when=f("matte.vorfuehrung")).items() if k != "modality"}
    return [rule(high, CHAIN[0], 1, subject="matte", require=op(">=", f("matte.hoehe"), q(30, "cm"))),
            rule(checked, CHAIN[1], 2, subject="matte", when=applies(high), require=f("matte.geprueft")),
            rule(marked, CHAIN[2], 3, subject="matte", when=applies(checked), require=f("matte.gekennzeichnet")),
            {**show, "type": "derogation", "target": {"rule": checked}, "effect": "not_applicable"}]


@pytest.mark.parametrize("state", ["draft", "accepted"])
@pytest.mark.parametrize("first, later", [([OPEN], chain()),  # another provision already has the ID: the references follow the new ones
                                          (chain(), chain("r-10", "r-20", "r-30"))], ids=["id-taken", "other-numbers"])
def test_rules_that_refer_to_one_another_are_added_once(first, later, state):
    """Such a rule was compared by the ID it refers to. When that changed, so did the rule, and the next one in the chain: every
    run added all of them again."""
    legal, current, decisions = document(*CHAIN), ruleset(first, MAT_FACTS, MAT), {}
    assert not invalid(ruleset(later, MAT_FACTS, MAT), legal)
    sizes = []
    for run in range(2, 12):
        current = again(current, later, MAT_FACTS, MAT, legal, decisions, run)
        if state == "accepted" and run == 2:
            decisions = {k: v for i in ids(current) for k, v in decided(current, i).items()}
        elif state == "accepted":
            decisions = current["_generation"]["carriedReviews"]
            assert all(d["dependencySha256"] == dependency_sha256(current, i) for i, d in decisions.items())
        sizes.append(len(current["rules"]))
        assert not invalid(current, legal)
    assert {*sizes} == {4 + (first == [OPEN])}
    by_text = {r["text"]: r for r in current["rules"]}
    high, checked, marked, show = (by_text[t] for t in CHAIN[:4])
    assert checked["when"] == applies(high["id"]) and marked["when"] == applies(checked["id"]) and show["target"] == {"rule": checked["id"]}


def test_a_provision_read_alone_refers_to_the_rule_an_earlier_run_has_for_it():
    """The model names a provision it was not given rules for by its element, as the prompt asks. In one run with that provision
    the reference became its rule; a run of paragraph 2 alone left a reference that leads nowhere."""
    legal, (high, checked, *_) = document(*CHAIN), chain()
    alone = {**checked, "when": applies("doc/par-1/abs-1")}
    now = again(ruleset([high], MAT_FACTS, MAT), [alone], MAT_FACTS, MAT, legal)
    assert ids(now) == ["r-1", "r-2"] and now["rules"][1]["when"] == applies("r-1") and not invalid(now, legal)
    assert [x["rule"] for x in now["_generation"]["incremental"]["resolvedReferences"]] == ["r-2"]
    # the rule comes later: the draft that waits for it is completed then
    waiting = again(ruleset([OPEN | {"id": "r-7"}], MAT_FACTS, MAT), [alone], MAT_FACTS, MAT, legal)
    assert invalid(waiting, legal)
    now = again(waiting, [high], MAT_FACTS, MAT, legal, run=3)
    assert next(r for r in now["rules"] if r["id"] == "r-2")["when"] == applies("r-1") and not invalid(now, legal)


def test_an_id_the_run_gave_to_no_rule_does_not_come_to_mean_another_one():
    legal, (_, checked, *_) = document(*CHAIN), chain()
    now = again(ruleset([OPEN], MAT_FACTS, MAT), [checked], MAT_FACTS, MAT, legal)  # "r-1" is what the first run called the opening
    assert now["rules"][1]["when"] != applies("r-1") and [x[:2] for x in invalid(now, legal)] == [("r-2", "unknown_rule")]


def test_a_rule_that_applies_in_a_scope_only_is_another_reading_of_one_that_applies_everywhere():
    texts = ["Matten müssen geprüft sein.", "Die folgenden Vorschriften gelten nur bei Vorführungen."]
    scope = {"id": "s-1", "src": ["doc/par-1/abs-2"], "text": texts[1], "governs": "doc/par-1/abs-2", "subject": "matte", "when": f("matte.vorfuehrung")}
    everywhere = rule("r-1", texts[0], subject="matte", require=f("matte.geprueft"))
    first = {**ruleset([everywhere], MAT_FACTS, MAT), "scopes": [scope]}
    now = again(first, [{**everywhere, "id": "r-9", "scopes": ["s-1"]}], MAT_FACTS, MAT, document(*texts), decided(first, "r-1"), scopes=[scope])
    assert ids(now) == ["r-1"] and [x["id"] for x in now["_generation"]["incremental"]["alreadyStated"]] == ["s-1"]
    assert [(x["target"], x["record"]["scopes"]) for x in now["_generation"]["otherReadings"]] == [("r-1", ["s-1"])]


# ── how the names are declared ────────────────────────────────────────────────────────────────────────────────────────
@pytest.mark.parametrize("name, label, other, other_label", [("matte.hoehe", "Maß", "matte.breite", "Maß"), ("matte.vor_gebrauch_geprueft", "geprüft", "matte.jaehrlich_geprueft", "geprüft")])
def test_two_properties_with_one_general_label_stay_two(name, label, other, other_label):
    """The height read as the width: the labels were the same, and the names that tell them apart were not looked at."""
    texts = ["Die Höhe der Matte muss mindestens 30 cm betragen, und sie muss vor Gebrauch geprüft sein.", "Die Breite der Matte muss mindestens 50 cm betragen, und sie muss jährlich geprüft sein."]
    measured = "hoehe" in name
    def declared(fact, called): return quantity(fact, called, "cm") if measured else yes_no((fact, called))
    def of(id, n, fact, value): return rule(id, texts[n - 1], n, subject="matte", require=op(">=", f(fact), q(value, "cm")) if measured else f(fact))
    current, legal = ruleset([of("r-1", 1, name, 30)], declared(name, label), MAT), document(*texts)
    for run in range(2, 6):
        current = again(current, [of("r-2", 2, other, 50)], declared(other, other_label), MAT, legal, run=run)
        assert ids(current) == ["r-1", "r-2"] and sorted(current["facts"]) == sorted([name, other])
        assert said(current)[1]["require"] == {k: v for k, v in of("r-2", 2, other, 50).items() if k != "review"}["require"]


@pytest.mark.parametrize("owner", ["seil", "geraet"])  # whose class it is: that of the rope itself, or of every kind of equipment
def test_the_number_a_merge_gave_a_fact_is_no_part_of_its_name(owner):
    """A decided rule keeps the scale "1, 2", so the later rule about the classes 1a and 1b reads `klasse_2`. The next run called that
    `klasse` again, and the rule was taken for a new one in every run (building code: building classes)."""
    kinds = {"geraet": {"label": "Gerät"}, "seil": {"label": "Seil", "is": "geraet"}}
    text = "Seile der Klassen 1a und 1b müssen unbeschädigt sein, wenn mindestens 2 Personen klettern."
    def scale(of, *values): return {f"{of}.klasse": {"label": "Klasse", "type": "enum", "values": list(values)}, **yes_no(("seil.unbeschaedigt", "unbeschädigt"))}
    first = ruleset([rule("r-1", text, subject="seil", when=op("==", f("seil.klasse"), "1"), require=f("seil.unbeschaedigt"))], scale(owner, "1", "2"), kinds)
    found = rule("r-1", text, subject="seil", when=op("in", f("seil.klasse"), ["1a", "1b"]), require=f("seil.unbeschaedigt"))
    current, decisions, sizes = first, decided(first, "r-1", "rejected", rejection="extraction_error"), []
    for run in range(2, 8):
        current = again(current, [found], scale("seil", "1a", "1b", "2"), kinds, document(text), decisions, run)
        decisions = current["_generation"]["carriedReviews"]
        sizes.append((len(current["rules"]), len(current["facts"]), len(current["_generation"]["otherReadings"])))
    assert sizes == [(2, 3, 0)] * 6 and not invalid(current, document(text))


@pytest.mark.parametrize("state", [None, "accepted"])
@pytest.mark.parametrize("stored", [None, "cm", [], {"label": "Höhe"}, {"label": None, "type": "quantity", "unit": "cm"}, {"label": "Höhe", "type": "quantity", "unit": None},
                                    {"label": "Höhe", "type": "enum", "values": "cm"}, {"label": "Höhe", "type": "bogus"}])
def test_a_stored_declaration_that_is_none_stops_no_extraction(stored, state):
    """An older or edited rule set may hold one. The validator reports it, and the rule that is found again stays one; only beside
    a decided rule that compares a list with a number there is the valid one too."""
    [high, *_], legal = chain(), document(*CHAIN)
    first = ruleset([high], {"matte.hoehe": stored}, MAT)
    now = again(first, [high], quantity("matte.hoehe", "Höhe", "cm"), MAT, legal, decided(first, "r-1", state) if state else None)
    listed = isinstance(stored, dict) and stored.get("type") == "enum"
    assert len(now["rules"]) == (2 if listed and state else 1) and (said(now)[0] == said(first)[0]) == (not listed or state is not None)
    once_more = again(now, [high], quantity("matte.hoehe", "Höhe", "cm"), MAT, legal, now["_generation"]["carriedReviews"], run=3)
    assert said(once_more) == said(now)


KINDS = {"seil": {"label": "Seil"}, "kinderseil": {"label": "Kinderseil", "is": "seil"}}


@pytest.mark.parametrize("entities", [{"seil": {"label": "Seil"}, "kinderseil": {"label": "Kinderseil"}},
                                      {"seil": {"label": "Seil"}, "geraet": {"label": "Gerät"}, "kinderseil": {"label": "Kinderseil", "is": "geraet"}}], ids=["no-kind", "another-kind"])
@pytest.mark.parametrize("used", [True, False])
def test_a_new_rule_keeps_the_property_its_object_inherits_in_its_own_run(used, entities):
    """The stored rule set declares a number `kinderseil.klasse`; the new run reads the class every rope has, A to C, and declares
    that a children's rope is a rope. Under the stored declarations its valid rule became invalid."""
    texts = ["Kinderseile müssen der Klasse B entsprechen.", "Die Klasse der Kinderseile ist mindestens 3.", "Seile müssen geprüft sein."]
    own = {"kinderseil.klasse": {"label": "Klasse", "type": "integer"}, **yes_no(("seil.geprueft", "geprüft"))}
    stored = rule("r-1", texts[1], 2, subject="kinderseil", require=op(">=", f("kinderseil.klasse"), 3)) if used else rule("r-1", texts[2], 3, subject="seil", require=f("seil.geprueft"))
    new, classes, legal = rule("r-9", texts[0], subject="kinderseil", require=op("==", f("kinderseil.klasse"), "B")), {"seil.klasse": {"label": "Klasse", "type": "enum", "values": ["A", "B", "C"]}}, document(*texts)
    current = ruleset([stored], own, entities)
    assert not invalid(current, legal) and not invalid(ruleset([new], classes, KINDS), legal)
    for run in range(2, 5):
        current = again(current, [new], classes, KINDS, legal, run=run)
        assert ids(current) == ["r-1", "r-9"] and not invalid(current, legal) and said(current)[0] == said(ruleset([stored], own, entities))[0]


def test_a_property_of_every_kind_is_not_read_as_one_of_a_kind_with_the_same_name():
    """The ropes of the first run are tested or not, the equipment of the second one is tested every year. What a rope has as a kind of
    equipment got a name of its own, and the third run read it as the property of the rope again: its valid rule compared a yes/no with
    a number, and stood there as another reading."""
    texts, legal = ["Seile müssen vor Gebrauch eine Prüfung haben.", "Seile brauchen alle 2 Jahre eine Prüfung."], None
    kinds, legal = {"geraet": {"label": "Gerät"}, "seil": {"label": "Seil", "is": "geraet"}}, document(*texts)
    first = ruleset([rule("r-1", texts[0], 1, subject="seil", require=f("seil.pruefung"))], yes_no(("seil.pruefung", "Prüfung")), kinds)
    found = rule("r-1", texts[1], 2, subject="seil", require=op("<=", f("seil.pruefung"), q(2, "a")))
    current, decisions, runs = first, decided(first, "r-1"), []
    for run in range(2, 7):
        current = again(current, [found], quantity("geraet.pruefung", "Prüfung", "a"), kinds, legal, decisions, run)
        decisions = current["_generation"]["carriedReviews"]
        runs.append((ids(current), sorted(current["facts"]), len(current["_generation"]["otherReadings"])))
    assert runs == [(["r-1", "r-1-revision-00000002"], ["geraet.pruefung_2", "seil.pruefung"], 0)] * 5
    assert not invalid(current, legal) and said(current)[1]["require"] == op("<=", f("seil.pruefung_2"), q(2, "a"))


def test_a_run_has_the_inherited_property_its_rules_read_under_the_name_of_an_earlier_run():
    """The thickness of a rope is the thickness every kind of equipment has in the previous rule set. What this run itself calls the
    thickness of equipment is something else and got another name: the declaration the rope needs was missing."""
    text = "Seile müssen mindestens 8 mm dick sein, und ihre Dicke ist anzugeben."
    kinds = {"geraet": {"label": "Gerät"}, "seil": {"label": "Seil", "is": "geraet"}}
    previous = ruleset([rule("r-1", text, subject="geraet", require=op(">=", f("geraet.dicke"), q(8, "mm")))], quantity("geraet.dicke", "Dicke", "mm"), kinds)
    records = [rule("r-1", text, subject="seil", require=op(">=", f("seil.dicke"), q(8, "mm"))), rule("r-2", text, subject="geraet", require=f("geraet.dicke"))]
    facts = {**quantity("seil.dicke", "Stärke", "mm"), **yes_no(("geraet.dicke", "Dicke angegeben"))}
    assert not invalid(ruleset(records, facts, kinds))
    run = merge([Part("p1", 0, copy.deepcopy(kinds), facts, [], records)], Vocabulary.from_rulesets(("previous", previous)))
    assert not invalid(ruleset(run.rules, run.facts, run.entities)) and run.rules[1]["require"] == f("geraet.dicke_2")


def test_a_new_rule_stays_valid_where_a_decision_keeps_the_kinds_of_objects_as_they_were():
    """The first run did not say that a rope is a kind of equipment, and its rule about ropes is decided. The rule about ropes for
    children is one about equipment in its own run, by way of the ropes: both kinds need a name of their own."""
    texts = ["Seile müssen trocken sein.", "Geräte müssen geprüft sein.", "Kinderseile, für die Absatz 2 gilt, müssen gekennzeichnet sein."]
    rope, child, legal = {"label": "Seil"}, {"label": "Kinderseil", "is": "seil"}, document(*texts)
    first = ruleset([rule("r-1", texts[0], 1, subject="seil", require=f("seil.trocken"))], yes_no(("seil.trocken", "trocken")), {"seil": rope, "kinderseil": child})
    records = [rule("r-2", texts[1], 2, subject="geraet", require=f("geraet.geprueft")),
               rule("r-3", texts[2], 3, subject="kinderseil", when={"rule": "r-2", "is": "applicable"}, require=f("kinderseil.gekennzeichnet"))]
    facts = yes_no(("geraet.geprueft", "geprüft"), ("kinderseil.gekennzeichnet", "gekennzeichnet"))
    kinds, current, decisions, sizes = {"geraet": {"label": "Gerät"}, "seil": {**rope, "is": "geraet"}, "kinderseil": child}, first, decided(first, "r-1"), []
    for run in range(2, 6):
        current = again(current, records, facts, kinds, legal, decisions, run)
        decisions = current["_generation"]["carriedReviews"]
        sizes.append((len(current["rules"]), len(current["entities"]), len(current["_generation"]["otherReadings"])))
        assert not invalid(current, legal) and current["entities"]["seil"] == rope
    assert sizes == [(3, 5, 0)] * 4


@pytest.mark.parametrize("text", ["Seile müssen gekennzeichnet sein.", "Diese Ausrüstung muss gekennzeichnet sein."])  # with and without a word for it
def test_an_object_that_only_the_merge_numbered_is_the_same_object(text):
    kinds = {"geraet": {"label": "Gerät"}, "seil": {"label": "Seil", "is": "geraet"}}
    first = ruleset([rule("r-1", "Seile müssen trocken sein.", 1, subject="seil", require=f("seil.trocken"))], yes_no(("seil.trocken", "trocken")), SEIL)
    found, legal = rule("r-1", text, 2, subject="seil", require=f("geraet.zeichen")), document("Seile müssen trocken sein.", text)
    current, decisions, runs = first, decided(first, "r-1"), []
    for run in range(2, 6):
        current = again(current, [found], yes_no(("geraet.zeichen", "Zeichen")), kinds, legal, decisions, run)
        decisions = current["_generation"]["carriedReviews"]
        runs.append((len(current["rules"]), sorted(current["entities"]), len(current["_generation"]["otherReadings"])))
    assert runs == [(2, ["geraet", "seil", "seil_2"], 0)] * 4 and not invalid(current, legal)


def test_a_new_rule_does_not_read_another_property_that_a_kind_of_object_already_has():
    """The class of a rope is a force in the first run. The class of the second run is one of any equipment, and its rule asks only
    whether a rope for children has one: read as the force of the rope, the rule stayed valid and meant something else."""
    texts = ["Seile müssen mindestens die Klasse 5 kN haben.", "Kinderseile müssen eine Klasse haben."]
    legal, kinds = document(*texts), {"geraet": {"label": "Gerät"}, "seil": {"label": "Seil", "is": "geraet"}}
    first = ruleset([rule("r-1", texts[0], 1, subject="seil", require=op(">=", f("seil.klasse"), q(5, "kN")))], quantity("seil.klasse", "Klasse", "kN"), kinds)
    found = rule("r-2", texts[1], 2, subject="kinderseil", require=op("known", f("kinderseil.klasse")))
    facts = {"geraet.klasse": {"label": "Klasse", "type": "enum", "values": ["A", "B"]}}
    current, decisions, sizes = first, decided(first, "r-1"), []
    for run in range(2, 6):
        current = again(current, [found], facts, {**kinds, "kinderseil": {"label": "Kinderseil", "is": "seil"}}, legal, decisions, run)
        decisions = current["_generation"]["carriedReviews"]
        sizes.append((len(current["rules"]), sorted(current["facts"]), len(current["_generation"]["otherReadings"])))
        read = reader(current["entities"], current["facts"], current["rules"])
        assert [sorted(read(r)[0]) for r in current["rules"]] == [["seil.klasse"], ["geraet.klasse_2"]]
    assert sizes == [(2, ["geraet.klasse_2", "seil.klasse"], 0)] * 4 and not invalid(current, legal)
