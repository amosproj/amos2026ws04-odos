"""Findings fixed at their cause in the stabilization of 2026-12-04, on an invented regulation about bathing sites (no
benchmark document, rule or expected outcome is used; the archived answers are replayed outside the suite).

Every false positive has a counterpart that must still be found, and every new finding a faithful rule that must not be
flagged:

* an object is named by its own word, not by a word that begins alike;
* a sentence belongs to the provision around the element it stands in;
* a rule that cites one item of a list is not answerable for the clauses of the other items;
* the negation of a fact named by an absence, and the absent condition of a restrictive permission, are what a
  prohibition forbids;
* restrictive permission wording ("darf nur …, wenn", "may only … if") is a duty or a prohibition, never a permission,
  also when the quoted modal words leave the restricting word out;
* a duty softened to what is possible may be read as a recommendation;
* a condition is held by an exception, by an implication inside the requirement, or as the requirement of a restrictive
  duty; a result clause and an emphasis are no conditions;
* a condition carried on from the sentence before, in the same provision, is not invented;
* a quantity in front of a noun ("ausreichend Schatten") is no alternative; a page of an official journal is no value;
* a further clause that the rule states as evidence is not missing;
* a restricting relative clause on the subject that the logic drops is reported;
* a selected subdivision is given the definition of a term that only its heading names."""

from __future__ import annotations

import copy
import json

import pytest

from odos.llm.bedrock import BedrockConfig
from odos.llm.chunking.chunk_planner import plan_chunks
from odos.llm.extraction.request_context import prepare_chunk
from odos.rule_json.source_text import stated_quantities
from odos.rule_json.fidelity import modal_readings, norm
from odos.rule_json.validate import validate


def node(id_, text, number=None, type_="paragraph", **more):
    return {"id": id_, "type": type_, **({"number": number} if number else {}), "text": text, **more}


P = {
    1: "Stege müssen sicher begehbar sein.",
    2: "Der Rettungsring des Stegs muss geprüft sein.",
    3: "Das Wasser darf keine Trübung aufweisen.",
    4: "Der Sprungturm darf nur benutzt werden, wenn eine Aufsicht anwesend ist.",
    5: "Stege sind nach Möglichkeit mit Geländern auszustatten.",
    6: "Stege sind mit Haltegriffen auszustatten.",
    7: "Die Messwerte sind zu veröffentlichen, soweit der Schutz von Betriebsgeheimnissen dem nicht entgegensteht.",
    8: "Der Lärm ist so weit zu mindern, dass Badegäste nicht gestört werden.",
    9: "Türme müssen, wenn sie höher als 3 m sind, ein Geländer haben.",
    10: "Für Badegäste ist ausreichend Schatten vorzusehen.",
    11: "Bei kleinen Badestellen ist ein Sonnensegel ausreichend.",
    12: "Ist ein Sprungturm vorhanden, muss das Becken mindestens 4 m tief sein. Es ist täglich zu kontrollieren.",
    13: "Umkleiden müssen abschließbar sein; dazu müssen Schlösser und Kleiderhaken vorhanden sein.",
    14: "Stege, die dem Fährverkehr dienen, müssen beleuchtet sein.",
    15: "Der Betreiber darf nur solche Boote verleihen, die über Schwimmwesten verfügen.",
    16: "Imbissstände sind zulässig.",
}
LIST = ["Bei Sturmwarnung sind", "die Stege zu sperren,", "die Boote an Land zu ziehen, wenn der Wind zunimmt."]
WAIVER = ["Die Behörde kann Ausnahmen zulassen, wenn", "der Betreiber andere Maßnahmen trifft oder", "die Einhaltung unzumutbar ist."]
TRAIL = ["Am Ufer sind bereitzuhalten", "Rettungsringe,", "Wurfleinen.", "Sie sind monatlich zu prüfen."]


def listed(base: str, texts: list[str], trailing: bool = False) -> dict:
    items = texts[1:-1] if trailing else texts[1:]
    children = [node(f"{base}/lit-{chr(97 + i)}", t, chr(97 + i), "letter") for i, t in enumerate(items)]
    if trailing:
        children.append(node(f"{base}/txt-1", texts[-1], type_="text"))
    return node(base, texts[0], base.rsplit("-", 1)[1], children=children)


LEGAL = {
    "schemaVersion": "1.0", "id": "odos-test-badestellen", "title": "Fiktive Verordnung über Badestellen (Testdokument)",
    "documentType": "regulation", "legalSystem": "test", "language": "de", "version": "2026-12",
    "structure": [
        {"id": "doc/art-1", "type": "article", "number": "1", "title": "Anforderungen",
         "children": [node(f"doc/art-1/para-{n}", text, str(n)) for n, text in P.items()]},
        {"id": "doc/art-2", "type": "article", "number": "2", "title": "Sturm, Ausnahmen, Rettungsmittel",
         "children": [listed("doc/art-2/para-1", LIST), listed("doc/art-2/para-2", WAIVER), listed("doc/art-2/para-3", TRAIL, trailing=True)]},
    ],
    "sentences": [
        {"id": "doc/art-1/para-12/s1", "unitId": "doc/art-1/para-12", "ranges": [{"elementId": "doc/art-1/para-12", "start": 0, "end": 71}]},
        {"id": "doc/art-1/para-12/s2", "unitId": "doc/art-1/para-12", "ranges": [{"elementId": "doc/art-1/para-12", "start": 72, "end": len(P[12])}]},
        {"id": "doc/art-1/para-13/s1", "unitId": "doc/art-1/para-13", "ranges": [{"elementId": "doc/art-1/para-13", "start": 0, "end": len(P[13])}]},
        *[{"id": f"doc/art-2/para-{n}/s1", "unitId": f"doc/art-2/para-{n}", "ranges": [
            {"elementId": f"doc/art-2/para-{n}", "start": 0, "end": len(texts[0])},
            {"elementId": f"doc/art-2/para-{n}/lit-a", "start": 0, "end": len(texts[1])},
            {"elementId": f"doc/art-2/para-{n}/lit-b", "start": 0, "end": len(texts[2])}]} for n, texts in ((1, LIST), (2, WAIVER), (3, TRAIL))],
        {"id": "doc/art-2/para-3/s2", "unitId": "doc/art-2/para-3", "ranges": [{"elementId": "doc/art-2/para-3/txt-1", "start": 0, "end": len(TRAIL[3])}]},
    ],
}
assert P[12][:71].endswith("tief sein.") and P[12][72:].startswith("Es ist")

ENTITIES = {e: {"label": label} for e, label in {
    "steg": "Steg", "sicherungsposten": "Sicherungsposten", "rettungsring": "Rettungsring", "badestelle": "Badestelle",
    "sprungturm": "Sprungturm", "turm": "Turm", "becken": "Becken", "umkleide": "Umkleide", "boot": "Boot", "faehrsteg": "Fährsteg",
    "imbissstand": "Imbissstand"}.items()}
BOOL = {
    "steg.sicher_begehbar": "sicher begehbar", "steg.rettungsring_geprueft": "Rettungsring geprüft",
    "badestelle.keine_truebung": "keine Trübung", "badestelle.truebung": "Trübung", "sprungturm.benutzt": "benutzt",
    "sprungturm.aufsicht_anwesend": "Aufsicht anwesend", "steg.gelaender": "Geländer", "steg.haltegriffe": "Haltegriffe",
    "badestelle.messwerte_veroeffentlicht": "Messwerte veröffentlicht", "turm.gelaender": "Geländer",
    "badestelle.schatten": "ausreichend Schatten", "badestelle.sonnensegel": "Sonnensegel", "badestelle.klein": "kleine Badestelle",
    "badestelle.sprungturm_vorhanden": "Sprungturm vorhanden", "badestelle.hochwasser": "Hochwasser",
    "becken.taeglich_kontrolliert": "täglich kontrolliert", "steg.beleuchtet": "beleuchtet", "steg.faehrverkehr": "dient dem Fährverkehr",
    "faehrsteg.beleuchtet": "beleuchtet", "boot.schwimmwesten": "Schwimmwesten", "badestelle.stege_gesperrt": "Stege gesperrt",
    "badestelle.boote_an_land": "Boote an Land", "badestelle.sturmwarnung": "Sturmwarnung", "badestelle.wind_nimmt_zu": "Wind nimmt zu",
    "badestelle.andere_massnahmen": "andere Maßnahmen", "badestelle.einhaltung_unzumutbar": "Einhaltung unzumutbar",
    "badestelle.rettungsmittel_geprueft": "Rettungsmittel monatlich geprüft",
}
FACTS = {**{name: {"label": label, "type": "boolean"} for name, label in BOOL.items()},
         "turm.hoehe": {"label": "Höhe", "type": "quantity", "unit": "m"}}


def para(n: int) -> str:
    return f"doc/art-1/para-{n}"


def req(id_, src, subject, require, text, reading=None, **more):
    return {"id": id_, "type": "requirement", "modality": more.pop("modality", "must"), "subject": subject,
            "src": src if isinstance(src, list) else [src], "text": text, **({"reading": reading} if reading else {}),
            "require": require, **more}


def codes(*rules, legal=None) -> set[str]:
    used = {n.get("fact") or n.get("over") for r in rules for n in _nodes(r)} - {None}
    rs = {"schemaVersion": "3.0", "document": {"id": LEGAL["id"], "title": LEGAL["title"], "language": "de"},
          "entities": ENTITIES, "facts": {k: v for k, v in FACTS.items() if k in used}, "rules": copy.deepcopy(list(rules))}
    return {f["code"] for f in validate(rs, legal or LEGAL).findings if f["rule"] == rules[0]["id"]}


def _nodes(x):
    if isinstance(x, dict):
        yield x
        for v in x.values():
            yield from _nodes(v)
    elif isinstance(x, list):
        for v in x:
            yield from _nodes(v)


def fact(name):
    return {"fact": name}


def no(x):
    return {"op": "not", "args": [x]}


# ── objects ───────────────────────────────────────────────────────────────────────────────────────────────────────────
def test_a_fact_names_an_object_by_its_word_not_by_a_word_that_begins_alike():
    safe = req("r-1", para(1), "steg", fact("steg.sicher_begehbar"), P[1], {"modal": "müssen"})
    assert "boolean_for_object" not in codes(safe)  # "sicher" is not the Sicherungsposten
    ring = req("r-2", para(2), "steg", fact("steg.rettungsring_geprueft"), P[2], {"modal": "muss"})
    assert "boolean_for_object" in codes(ring)  # the requirement on the Rettungsring as one yes/no fact of the Steg


# ── sources ───────────────────────────────────────────────────────────────────────────────────────────────────────────
def test_a_sentence_in_the_text_after_a_list_is_a_sentence_of_its_provision_but_of_no_other():
    cite = lambda element: req("r-3", [{"element": element, "sentence": "doc/art-2/para-3/s2", "role": "primary"}], "badestelle",  # noqa: E731
                               fact("badestelle.rettungsmittel_geprueft"), TRAIL[3], {"modal": "sind … zu prüfen"})
    assert "unknown_sentence" not in codes(cite("doc/art-2/para-3"))
    assert "unknown_sentence" not in codes(cite("doc/art-2/para-3/txt-1"))
    assert "unknown_sentence" in codes(cite("doc/art-2/para-2"))


def test_a_rule_that_cites_one_item_of_a_list_answers_for_that_item_only():
    item = lambda letter: [{"element": f"doc/art-2/para-1/lit-{letter}", "sentence": "doc/art-2/para-1/s1", "role": "primary"}]  # noqa: E731
    close = req("r-4a", item("a"), "badestelle", fact("badestelle.stege_gesperrt"), "Bei Sturmwarnung sind die Stege zu sperren.",
                when=fact("badestelle.sturmwarnung"))
    ashore = req("r-4b", item("b"), "badestelle", fact("badestelle.boote_an_land"), "Bei Sturmwarnung sind die Boote an Land zu ziehen.")
    assert "condition_not_in_logic" not in codes(close, ashore)  # "wenn der Wind zunimmt" is said of the boats only
    assert "condition_not_in_logic" in codes(ashore, close)
    held = {**ashore, "when": {"op": "and", "args": [fact("badestelle.sturmwarnung"), fact("badestelle.wind_nimmt_zu")]}}
    assert "condition_not_in_logic" not in codes(held, close)


def test_a_quote_that_runs_through_the_cited_items_of_a_list_covers_their_clauses():
    src = [{"element": e, "sentence": "doc/art-2/para-2/s1", "role": "primary"}
           for e in ("doc/art-2/para-2", "doc/art-2/para-2/lit-a", "doc/art-2/para-2/lit-b")]
    waiver = req("r-5", src, "badestelle", {"action": "Ausnahme zulassen", "id": "ausnahme"}, " ".join(WAIVER), modality="may",
                 reading={"modal": "kann … zulassen", "conditions": ["der Betreiber andere Maßnahmen trifft oder die Einhaltung unzumutbar ist"]},
                 when={"op": "or", "args": [fact("badestelle.andere_massnahmen"), fact("badestelle.einhaltung_unzumutbar")]})
    assert not {"condition_not_in_logic", "quote_not_in_source", "quote_outside_sources"} & codes(waiver)


# ── prohibitions and restrictive permissions ──────────────────────────────────────────────────────────────────────────
def test_the_negation_of_a_fact_named_by_an_absence_is_the_state_a_prohibition_forbids():
    clear = req("r-6", para(3), "badestelle", no(fact("badestelle.keine_truebung")), P[3], {"modal": "darf keine … aufweisen"}, modality="must_not")
    assert "negated_prohibition" not in codes(clear)
    inverted = {**clear, "require": no(fact("badestelle.truebung"))}  # forbids clear water
    assert "negated_prohibition" in codes(inverted)


TOWER = req("r-7", para(4), "sprungturm", no(fact("sprungturm.aufsicht_anwesend")), P[4],
            {"modal": "darf nur benutzt werden, wenn", "conditions": ["wenn eine Aufsicht anwesend ist"]}, modality="must_not",
            when=fact("sprungturm.benutzt"))


def test_a_restrictive_permission_forbids_the_absence_of_its_condition_and_requires_the_condition():
    assert not {"negated_prohibition", "condition_not_in_logic", "modality_wording"} & codes(TOWER)
    duty = {**TOWER, "modality": "must", "require": fact("sprungturm.aufsicht_anwesend")}
    assert not {"condition_not_in_logic", "modality_wording", "restriction_as_permission"} & codes(duty)


@pytest.mark.parametrize("quoted", ["darf nur benutzt werden, wenn", "darf … benutzt werden, wenn"])
def test_a_restrictive_permission_written_as_a_permission_is_reported_also_when_the_quote_leaves_nur_out(quoted):
    permission = {**TOWER, "modality": "may", "require": fact("sprungturm.aufsicht_anwesend"), "reading": {**TOWER["reading"], "modal": quoted}}
    assert "restriction_as_permission" in codes(permission)  # as `may` the rule would never fail
    plain = req("r-16", para(16), "imbissstand", True, P[16], {"modal": "sind zulässig"}, modality="may")
    assert "modality_wording" not in codes(plain)


@pytest.mark.parametrize("words, language", [("darf nur betreten werden, wenn", "de"), ("dürfen nur solche boote verleihen", "de"),
                                             ("may only be used if", "en"), ("shall only be opened", "en")])
def test_restrictive_wording_with_a_verb_of_permission_carries_a_duty_or_a_prohibition(words, language):
    assert modal_readings(norm(words), language) == {"must", "must_not"}


def test_only_such_objects_that_meet_a_description_requires_the_description():
    vests = req("r-8", para(15), "boot", fact("boot.schwimmwesten"), P[15],
                {"modal": "darf nur … verleihen", "conditions": ["die über Schwimmwesten verfügen"]})
    assert not {"condition_not_in_logic", "modality_wording"} & codes(vests)
    assert "restriction_as_permission" in codes({**vests, "modality": "may"})


# ── softened duties ───────────────────────────────────────────────────────────────────────────────────────────────────
def test_a_duty_as_far_as_possible_may_be_a_recommendation_a_plain_duty_may_not():
    rails = req("r-9", para(5), "steg", fact("steg.gelaender"), P[5], {"modal": "sind … auszustatten", "conditions": ["nach Möglichkeit"]}, modality="should")
    assert not {"modality_wording", "condition_not_in_logic"} & codes(rails)
    assert not {"modality_wording", "condition_not_in_logic"} & codes({**rails, "modality": "must"})
    grips = req("r-10", para(6), "steg", fact("steg.haltegriffe"), P[6], {"modal": "sind … auszustatten"}, modality="should")
    assert "modality_wording" in codes(grips)


# ── where a condition is held ─────────────────────────────────────────────────────────────────────────────────────────
def test_a_quoted_condition_is_held_by_the_exception_that_states_it():
    publish = req("r-11", para(7), "badestelle", fact("badestelle.messwerte_veroeffentlicht"), P[7],
                  {"modal": "sind zu veröffentlichen", "conditions": ["soweit der Schutz von Betriebsgeheimnissen dem nicht entgegensteht"]},
                  exceptions=[{"when": {"judgement": "Steht der Schutz von Betriebsgeheimnissen der Veröffentlichung entgegen?", "id": "geheimnis"},
                               "effect": "not_applicable", "text": "soweit der Schutz von Betriebsgeheimnissen dem nicht entgegensteht", "src": para(7)}])
    assert not {"condition_not_in_logic", "condition_only_quoted"} & codes(publish)
    always = {k: v for k, v in publish.items() if k != "exceptions"}
    assert "condition_only_quoted" in codes(always)


def test_a_result_clause_and_an_emphasis_are_no_conditions_a_conditional_clause_is():
    quiet = req("r-12", para(8), "badestelle", {"judgement": "Ist der Lärm so weit gemindert, dass Badegäste nicht gestört werden?", "id": "laerm"},
                P[8], {"modal": "ist … zu mindern", "conditions": ["so weit zu mindern, dass Badegäste nicht gestört werden"]})
    assert not {"condition_not_in_logic", "condition_only_quoted"} & codes(quiet)
    stressed = {**quiet, "reading": {"modal": "ist … zu mindern", "conditions": ["insbesondere dass Badegäste nicht gestört werden"]}}
    assert not {"condition_not_in_logic", "condition_only_quoted"} & codes(stressed)


def test_a_condition_held_as_an_implication_inside_the_requirement_has_its_place():
    higher = {"op": ">", "args": [fact("turm.hoehe"), {"value": 3, "unit": "m"}]}
    tower = req("r-13", para(9), "turm", {"op": "or", "args": [no(higher), fact("turm.gelaender")]}, P[9],
                {"modal": "müssen … haben", "conditions": ["wenn sie höher als 3 m sind"]})
    assert not {"condition_not_in_logic", "condition_only_quoted"} & codes(tower)
    every = {**tower, "require": fact("turm.gelaender")}
    assert {"condition_not_in_logic", "source_value_missing"} & codes(every)


def test_a_condition_carried_on_from_the_sentence_before_is_not_invented_one_from_nowhere_is():
    second = [{"element": para(12), "sentence": "doc/art-1/para-12/s2", "role": "primary"}]
    daily = req("r-14", second, "becken", fact("becken.taeglich_kontrolliert"), "Es ist täglich zu kontrollieren.",
                {"modal": "ist … zu kontrollieren", "conditions": ["Ist ein Sprungturm vorhanden"]}, when=fact("badestelle.sprungturm_vorhanden"))
    daily["subject"] = "badestelle"
    assert not {"condition_not_grounded", "quote_outside_sources", "quote_not_in_source"} & codes(daily)
    invented = {**daily, "when": fact("badestelle.hochwasser"), "reading": {"modal": "ist … zu kontrollieren"}}
    assert "condition_not_grounded" in codes(invented)
    elsewhere = {**daily, "reading": {"modal": "ist … zu kontrollieren", "conditions": ["Bei kleinen Badestellen"]}}
    assert "quote_outside_sources" in codes(elsewhere)  # another provision: cite it, or it supports nothing here
    borrowed_modal = {**daily, "reading": {"modal": "muss … tief sein"}}
    assert "quote_outside_sources" in codes(borrowed_modal)  # the modal words are the cited sentence's own


# ── alternatives, values, clauses ─────────────────────────────────────────────────────────────────────────────────────
def test_enough_of_something_is_required_something_that_is_enough_is_an_alternative():
    shade = req("r-15", para(10), "badestelle", fact("badestelle.schatten"), P[10], {"modal": "ist … vorzusehen"})
    assert "alternative_not_integrated" not in codes(shade)
    sail = req("r-17", para(11), "badestelle", fact("badestelle.sonnensegel"), P[11], {"modal": "ist … ausreichend"}, when=fact("badestelle.klein"))
    assert "alternative_not_integrated" in codes(sail)


def test_the_page_of_an_official_journal_is_no_value_a_duration_in_seconds_is():
    cited = "Es gilt die Fiktive Badegewässerrichtlinie 2031/99/XY (ABl. L 393 S. 1) in der jeweils geltenden Fassung."
    assert not stated_quantities(cited, "de")
    assert not stated_quantities("Die Fiktive Uferverordnung vom 3. Mai 2031 (BGBl. I S. 2179) bleibt unberührt.", "de")
    assert [q.text for q in stated_quantities("Die Pumpe muss nach 393 s abschalten.", "de")] == ["393 s"]


def test_a_further_clause_that_the_rule_states_as_evidence_is_not_missing():
    cite = [{"element": para(13), "sentence": "doc/art-1/para-13/s1", "role": "primary"}]
    lockers = req("r-18", cite, "umkleide", {"evidence": "abschließbar; Schlösser und Kleiderhaken vorhanden", "id": "abschliessbar"}, "Umkleiden müssen abschließbar sein.",
                  {"modal": "müssen"})
    assert "clause_not_in_logic" not in codes(lockers)
    short = {**lockers, "require": {"evidence": "abschließbar", "id": "abschliessbar"}}
    assert "clause_not_in_logic" in codes(short)


# ── a restricting clause on the subject ───────────────────────────────────────────────────────────────────────────────
def test_a_restricting_relative_clause_that_the_logic_drops_is_reported_and_held_by_a_condition_or_a_kind():
    every = req("r-19", para(14), "steg", fact("steg.beleuchtet"), P[14], {"modal": "müssen"})
    assert "condition_not_in_logic" in codes(every)  # every Steg, though the text says only those of the ferry service
    assert "condition_not_in_logic" not in codes({**every, "when": fact("steg.faehrverkehr")})
    kind = {**every, "subject": "faehrsteg", "require": fact("faehrsteg.beleuchtet")}
    assert "condition_not_in_logic" not in codes(kind)


# ── context of a partial selection ────────────────────────────────────────────────────────────────────────────────────
def test_a_selected_subdivision_is_given_the_definition_of_a_term_that_only_its_heading_names():
    legal = {"schemaVersion": "1.0", "id": "odos-test-badestellen-kontext", "title": "Fiktive Verordnung über Badestellen (Testdokument)",
             "documentType": "regulation", "legalSystem": "de", "language": "de", "version": "2026-12", "structure": [
                 {"id": "doc/par-1", "type": "paragraph", "number": "1", "title": "Anwendungsbereich", "children": [
                     node("doc/par-1/abs-1", "Diese Verordnung gilt für Badestellen an Seen.", "1", "subsection")]},
                 {"id": "doc/par-2", "type": "paragraph", "number": "2", "title": "Begriffsbestimmungen", "children": [
                     node("doc/par-2/abs-1", "Sprunganlagen sind Türme und Bretter, von denen in das Wasser gesprungen wird.", "1", "subsection"),
                     node("doc/par-2/abs-2", "Liegewiesen sind Flächen, die dem Aufenthalt der Badegäste dienen.", "2", "subsection")]},
                 {"id": "doc/par-3", "type": "paragraph", "number": "3", "title": "Anforderungen an Sprunganlagen", "children": [
                     node("doc/par-3/abs-1", "Die Wassertiefe muss mindestens 4 m betragen.", "1", "subsection")]},
                 {"id": "doc/par-4", "type": "paragraph", "number": "4", "title": "Ordnung", "children": [
                     node("doc/par-4/abs-1", "Abfälle sind täglich zu entfernen.", "1", "subsection")]}]}

    def definitions(selected: str) -> list[str]:
        _, chunks = plan_chunks(legal, [selected])
        request, _ = prepare_chunk(legal, chunks[0], BedrockConfig())
        context = json.loads(request.user.split("\n", 1)[1])["context"]
        assert [item["elementId"] for item in context["applicability"]] == ["doc/par-1"]
        return [item["elementId"] for item in context.get("definitions", [])]

    assert definitions("doc/par-3/abs-1") == ["doc/par-2/abs-1"]  # the heading above the selected Absatz names the term
    assert definitions("doc/par-4") == []  # no definition is given to a provision that uses none of the terms


def test_an_uncited_sentence_of_a_definitions_provision_is_reported_other_descriptive_text_is_not():
    """Definitions worded with "ist" or "umfasst" carry no normative verb. In a definitions provision they still define a
    term: uncited, a definition is missing. A repealed paragraph and a descriptive sentence elsewhere are not reported; a
    definition a rule cites as its definition is explained, and one a record states is cited."""
    from odos.rule_json.validate import coverage

    legal = {"schemaVersion": "1.0", "id": "odos-test-badestellen-begriffe", "title": "Fiktive Verordnung über Badestellen (Testdokument)",
             "documentType": "regulation", "legalSystem": "test", "language": "de", "version": "2026-12", "structure": [
                 {"id": "doc/art-1", "type": "article", "number": "1", "title": "Begriffsbestimmungen", "children": [
                     node("doc/art-1/para-1", "Badestelle ist ein Uferabschnitt, der zum Baden freigegeben ist.", "1"),
                     node("doc/art-1/para-2", "Das Betreiben umfasst das Öffnen, Beaufsichtigen und Reinigen der Badestelle.", "2"),
                     node("doc/art-1/para-3", "(weggefallen)", "3")]},
                 {"id": "doc/art-2", "type": "article", "number": "2", "title": "Beirat", "children": [
                     node("doc/art-2/para-1", "Die Sitzungen des Beirats sind nicht öffentlich.", "1"),
                     node("doc/art-2/para-2", "Badestellen müssen beaufsichtigt sein.", "2")]}]}

    def uncited(*rules):
        found = coverage({"schemaVersion": "3.0", "facts": {}, "entities": {}, "rules": list(rules)}, legal)
        return {e["id"] for e in found["uncitedNormative"]}, {e["id"]: e["reason"] for e in found["uncitedExplained"]}

    duty = {"id": "r-2-2", "type": "requirement", "modality": "must", "subject": "badestelle", "src": ["doc/art-2/para-2"]}
    assert uncited(duty) == ({"doc/art-1/para-1", "doc/art-1/para-2"}, {})
    operating = {"id": "def-1-2", "type": "definition", "defines": "badestelle.betrieben", "src": ["doc/art-1/para-2"]}
    used = {**duty, "src": ["doc/art-2/para-2", {"element": "doc/art-1/para-1", "role": "definition"}]}
    assert uncited(used, operating) == (set(), {"doc/art-1/para-1": "definition_used"})
