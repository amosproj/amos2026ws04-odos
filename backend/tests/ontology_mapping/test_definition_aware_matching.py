"""Matching by meaning, not by name alone: homonyms, synonyms, hierarchy, languages and what is accepted automatically.
Fictional vocabularies (a bakery, a library, a garden): nothing here comes from a regulation or an ontology ODOS is used with."""

import json

import pytest

from odos.ontology_mapping import store
from odos.ontology_mapping.matching import auto_acceptable, suggest_all
from odos.ontology_mapping.parsers import parse_ontology
from odos.ontology_mapping.text import key, language, privatives

BASE = "https://example.invalid/fiction#"


def cls(ident, *docs, parent=None, **properties):
    """A TerminusDB class; docs: (language, label, comment)."""
    return {"@type": "Class", "@id": ident, "@documentation": [{"@language": la, "@label": label, **({"@comment": c} if c else {})} for la, label, c in docs],
            **({"@inherits": parent} if parent else {}), **properties}


def ontology(*classes):
    return parse_ontology(json.dumps([{"@type": "@context", "@schema": BASE, "@base": "https://example.invalid/data/"}, *classes]).encode(), "o.json")


def definition(term, text, ident="def-1", aliases=(), **extra):
    return {"id": ident, "term": {"original": term, "aliases": list(aliases), "designations": []}, "category": "definition", "text": f"{term}: {text}",
            "definiens": {"text": text}, "scope": {"kind": "document"}, "provenance": {"anchorElementId": ident}, **extra}


def match(onto, *definitions):
    kinds = {t.id: t.kind for t in onto.terms}
    out = []
    for s in suggest_all(list(definitions), onto):
        accepted = auto_acceptable(s.model_dump(), kinds.get(s.candidates[0].objectId) if s.candidates else None)
        out.append(([(c.objectId.removeprefix(BASE), c.suggestedPredicate) for c in s.candidates], accepted["objectId"].removeprefix(BASE) if accepted else None, s.warnings))
    return out[0] if len(out) == 1 else out


SHEET_OF_DOUGH = cls("DoughSheet", ("de", "Blatt", "Dünn ausgerollter Teig, der vor dem Backen belegt wird."))
PAPER = cls("Leaf", ("de", "Buchseite", "Einzelne Lage Papier eines gebundenen Buches, die auf beiden Seiten bedruckt ist."))
PAGE = definition("Blatt", "eine einzelne Lage Papier eines gebundenen Buches mit bedruckten Seiten")


def test_the_same_name_with_another_meaning_is_not_accepted_and_the_concept_that_is_meant_comes_first():
    candidates, accepted, warnings = match(ontology(SHEET_OF_DOUGH, PAPER), PAGE)
    assert accepted is None and candidates[0][0] == "Leaf"
    assert warnings == ["same_name_has_another_meaning"]  # says nothing against the concept that now leads
    assert ("DoughSheet", "skos:relatedMatch") in candidates  # still offered, but no longer as the same thing


def test_a_definition_without_function_words_is_read_in_the_language_of_the_document():
    shed = definition("Laube", "Kleines Gebäude in Gärten")
    onto = ontology(cls("Shed", ("de", "Laube", "Ein kleines Gebäude, das in Gärten steht.")))
    assert match(onto, shed)[1] is None  # nothing says which language it is
    assert match(onto, shed, definition("Beet", "eine Fläche, auf der Blumen wachsen", "def-2"))[0][1] == "Shed"


def test_the_same_name_with_a_matching_or_an_unrelated_neighbour_is_still_accepted():
    dough = definition("Blatt", "dünn ausgerollter Teig, der vor dem Backen mit Früchten belegt wird")
    assert match(ontology(SHEET_OF_DOUGH, PAPER), dough)[1] == "DoughSheet"
    assert match(ontology(SHEET_OF_DOUGH), dough)[1] == "DoughSheet"


def test_the_same_name_is_accepted_only_when_the_description_shares_a_word_with_the_definition():
    baker = definition("Blatt", "dünn ausgerollter Teig, der mit Früchten belegt wird")
    tree = cls("TreeLeaf", ("de", "Blatt", "Grünes Organ einer Pflanze, das Licht aufnimmt."))
    candidates, accepted, warnings = match(ontology(tree), baker)
    assert candidates[0] == ("TreeLeaf", "skos:closeMatch") and accepted is None  # offered with a warning, decided by a person
    assert warnings == ["description_does_not_support_the_name"]
    assert "description_does_not_support_the_name" not in match(ontology(tree), definition("Teigblatt", "dünn ausgerollter Teig"))[2]  # another name
    named_only = cls("TreeLeaf", ("de", "Blatt", "Das Blatt."))
    assert match(ontology(named_only), baker)[1] is None  # the name itself supports nothing


def test_a_definition_that_lists_kinds_of_the_term_supports_the_same_name():
    tools = cls("Tool", ("de", "Werkzeug", "Gegenstand, der die Arbeit erleichtert."))
    listed = definition("Werkzeug", "Hammer, Sägen und Zangen")
    assert match(ontology(tools), listed)[1] is None
    assert match(ontology(tools, cls("Hammer", ("de", "Hammer", "Schlägt Nägel ein."), parent="Tool")), listed)[1] == "Tool"


def test_a_description_that_denies_what_the_definition_states_prevents_acceptance():
    onto = ontology(cls("Bench", ("de", "Bank", "Lehnenlose Sitzgelegenheit für Personen im Garten.")))
    _, accepted, warnings = match(onto, definition("Bank", "Sitzgelegenheit mit einer Lehne für mehrere Personen"))
    assert accepted is None and "description_contradicts_definition" in warnings
    assert match(onto, definition("Bank", "Sitzgelegenheit für mehrere Personen in einem Garten"))[1] == "Bench"


def test_another_name_for_the_same_concept_is_found_by_its_description_but_left_to_a_person():
    onto = ontology(PAPER, cls("Shelf", ("de", "Regal", "Möbel mit waagerechten Brettern zum Aufbewahren von Büchern.")))
    candidates, accepted, _ = match(onto, definition("Bücherbord", "Möbel mit mehreren waagerechten Brettern, das zum Aufbewahren von Büchern bestimmt ist"))
    assert candidates[0] == ("Shelf", "skos:closeMatch") and accepted is None


def test_one_shared_word_is_no_agreement_and_a_term_without_a_counterpart_stays_unmatched():
    onto = ontology(PAPER, SHEET_OF_DOUGH)
    assert match(onto, definition("Leihfrist", "Zeitraum, in dem ein Buch behalten werden darf"))[0] == []


def test_the_order_and_choice_of_languages_does_not_change_the_result():
    german, english = ("de", "Blatt", "Dünn ausgerollter Teig, der vor dem Backen belegt wird."), ("en", "Sheet", "Dough rolled out thinly and topped before baking.")
    paper_de = ("de", "Buchseite", "Einzelne Lage Papier eines gebundenen Buches, die auf beiden Seiten bedruckt ist.")
    paper_en = ("en", "Leaf", "Single layer of paper of a bound book, printed on both sides.")
    results = [match(ontology(cls("DoughSheet", *a), cls("Leaf", *b)), PAGE) for a, b in
               (((german, english), (paper_de, paper_en)), ((english, german), (paper_en, paper_de)), ((german,), (paper_de,)))]
    assert all(r[0][0][0] == "Leaf" and r[1] is None for r in results)
    page = definition("sheet", "single layer of paper of a bound book that is printed on both sides")
    assert match(ontology(cls("DoughSheet", german, english), cls("Leaf", paper_de, paper_en)), page)[0][0][0] == "Leaf"


@pytest.mark.parametrize("comment", ["Baked goods. Also called: loaf, bread roll.", "Backware. Auch: Brotlaib, Wecken."])
def test_alternative_names_of_a_comment_are_names(comment):
    term = "Wecken" if "Auch" in comment else "loaf"
    candidates, _, _ = match(ontology(cls("Bread", ("en", "Bread", comment))), definition(term, "small baked item"))
    assert candidates[0] == ("Bread", "skos:closeMatch")


def test_the_colon_of_the_alternative_names_does_not_turn_the_explanation_into_names():
    onto = ontology(cls("Baker", ("de", "Bäcker", "Person, die Brot backt."), ("en", "Baker", "Person who bakes bread. Also called: bread maker.")))
    assert match(onto, definition("eingewiesene Person", "wer in die Bedienung des Ofens eingewiesen wurde"))[0] == []


# ── an equal name whose meaning cannot be read ───────────────────────────────────────────────────────────────────────
BED = "abgegrenzte Fläche, auf der Pflanzen wachsen"


@pytest.mark.parametrize("comment", [None, "Piece of furniture that people sleep on."])
def test_a_name_alone_is_offered_but_a_person_decides(comment):
    """No description, or one in another language: nothing says whether both mean the same."""
    onto = ontology(cls("Bed", ("de", "Beet", None), ("en", "bed", comment)))
    candidates, accepted, warnings = match(onto, definition("Beet", BED))
    assert candidates == [("Bed", "skos:closeMatch")] and accepted is None and warnings == ["meaning_not_confirmed"]
    first = suggest_all([definition("Beet", BED)], onto)[0].candidates[0]
    assert first.score < 0.9  # no strong match either
    assert any(e.measure == "name_without_meaning" for e in first.evidence)


def supports(suggestion):
    return [e.measure for e in suggestion.candidates[0].evidence if e.stage in ("structural", "description") and not e.measure.startswith(("tfidf", "name_without"))]


def test_a_related_class_in_the_definition_confirms_the_name_in_any_language():
    bed = cls("Bed", ("de", "Beet", None), ("en", "bed", "Area in which something grows."), parent="GardenPart")
    part, plot = cls("GardenPart", ("de", "Gartenteil", None)), definition("Beet", "Gartenteil, auf dem Pflanzen wachsen")
    assert match(ontology(bed, part), plot)[1] == "Bed"
    assert match(ontology({**bed, "@inherits": "Thing"}, part), plot)[1] is None  # named, but nothing connects the two classes


def test_two_classes_that_both_texts_name_confirm_the_name_across_languages():
    """The labels of the ontology are the only dictionary: the German text and the English comment name the same classes."""
    others = [cls("Plant", ("de", "Pflanze", None), ("en", "plant", None)), cls("Compost", ("de", "Kompost", None), ("en", "compost", None))]
    planted = definition("Beet", "Fläche mit Kompost, auf der Pflanzen wachsen")
    bed = lambda comment: ontology(cls("Bed", ("de", "Beet", None), ("en", "bed", comment)), *others)
    both = bed("Area with compost in which a plant grows.")
    assert match(both, planted)[1] == "Bed" and supports(suggest_all([planted], both)[0]) == ["classes_named_in_both_texts"]
    assert match(bed("Furniture next to which a plant may stand."), planted)[1] is None  # one of them is no agreement


def test_a_neighbour_that_the_document_defines_too_confirms_the_name():
    kinds = [cls("Bed", ("de", "Beet", None), parent="GardenPart"), cls("Path", ("de", "Gartenweg", None), parent="GardenPart"),
             cls("GardenPart", ("de", "Gartenteil", None)), *[cls(f"Other{k}", ("de", f"Sonstiges{k}", None)) for k in range(6)]]
    bed, path = definition("Beet", BED), definition("Gartenweg", "befestigter Streifen zum Begehen", "def-2")
    assert [accepted for _, accepted, _ in match(ontology(*kinds), bed, path)] == ["Bed", "Path"]
    assert match(ontology(*kinds), bed)[1] is None  # nothing else of that part of the ontology is defined
    # the same term defined twice does not confirm itself, and a parent of nearly everything connects nothing
    assert all(accepted is None for _, accepted, _ in match(ontology(*kinds), bed, {**bed, "id": "def-2"}))
    assert match(ontology(*kinds[:3]), bed, path)[0][1] is None


def test_an_ontology_that_models_the_terms_of_the_document_confirms_their_names():
    words = ["Beet", "Hecke", "Laube", "Teich", "Zaun", "Kompost", "Brunnen", "Rasen", "Pforte", "Terrasse"]
    terms = [definition(w, f"Teil {k} der Anlage", f"def-{k}") for k, w in enumerate(words)]
    classes = [cls(f"C{k}", ("de", w, None)) for k, w in enumerate(words)]
    unrelated = [cls(f"Other{k}", ("de", f"Sonstiges{k}", None)) for k in range(12)]
    assert all(accepted for _, accepted, _ in match(ontology(*classes), *terms))
    assert not any(accepted for _, accepted, _ in match(ontology(*classes, *unrelated), *terms))  # it is about more than this document
    assert not any(accepted for _, accepted, _ in match(ontology(*classes[:9]), *terms[:9]))  # a few names prove nothing


@pytest.mark.parametrize(("term", "meaning", "comment"), [
    ("Leiter", "eine Person, die einen Betrieb führt", "Gerät mit Sprossen, auf dem eine Person nach oben steigt."),
    ("Bank", "ein Kreditinstitut, das Konten für Kunden führt", "Sitzgelegenheit für mehrere Kunden."),
    ("Tor", "eine Öffnung in einem Zaun, durch die Fahrzeuge fahren", "Rahmen auf dem Spielfeld, in dessen Öffnung der Ball treffen muss."),
    ("Schalter", "eine Einrichtung, die einen Stromkreis öffnet", "Einrichtung, an der Besucher Fahrkarten kaufen."),  # the same general genus
    ("Leiter", "eine Person, die Arbeiten in einem Betrieb anleitet", "Gerät mit Sprossen, auf dem eine Person Arbeiten in der Höhe ausführt."),
    ("Bank", "ein Unternehmen, das Geld von Kunden verwahrt", "Sitzmöbel, das ein Unternehmen seinen Kunden im Freien bereitstellt."),
])
def test_one_or_two_everyday_words_in_common_do_not_support_the_name(term, meaning, comment):
    assert match(ontology(cls("X", ("de", term, comment))), definition(term, meaning))[1:] == (None, ["meaning_not_confirmed"])


def test_one_word_supports_a_name_that_is_specific_already():
    lease = cls("X", ("en", "berth lease", "Contract between a harbour and a boat owner."))
    assert match(ontology(lease), definition("berth lease", "a written contract on the use of a mooring"))[1] == "X"


@pytest.mark.parametrize(("term", "meaning", "label", "comment"), [
    ("Verbraucher", "eine Person, die Energie für einen Haushalt kauft", "Verbrauch", "Menge der Energie, die ein Haushalt kauft."),
    ("Mieter", "eine Person, die eine Wohnung gegen Entgelt nutzt", "Miete", "Entgelt für eine Wohnung, die eine Person nutzt."),
    ("officer", "a person who holds a position in the harbour administration", "office", "Room in which a person of the harbour administration works."),
])
def test_a_person_and_the_thing_named_alike_are_not_the_same(term, meaning, label, comment):
    onto = ontology(cls("X", ("en" if term == "officer" else "de", label, comment)))
    assert match(onto, definition(term, meaning))[1] is None and "names_differ_in_their_ending" in match(onto, definition(term, meaning))[2]


def test_a_plural_in_er_is_the_same_word_when_the_superclass_agrees():
    house, tower = cls("House", ("de", "Haus", "Gebäude zum Wohnen.")), cls("Tower", ("de", "Hochhaus", "Haus mit großer Höhe."), parent="House")
    assert match(ontology(house, tower), definition("Hochhäuser", "Häuser mit einer Höhe von mehr als 22 m"))[1] == "Tower"


def test_a_description_that_cites_the_provision_confirms_the_name():
    bed = lambda comment: ontology(cls("Bed", ("de", "Beet", None), ("en", "bed", comment)))
    at = lambda citation: definition("Beet", BED, provenance={"anchorElementId": "def-1", "citation": citation})
    assert match(bed("See § 4 Abs. 2 of the garden rules."), at("Erster Teil § 4 (2)"))[1] == "Bed"
    assert match(bed("Defined in Article 3(1), point (9)."), at("KAPITEL 1 Artikel 3 (1) 9."))[1] == "Bed"
    assert match(bed("See § 4 Abs. 3 of the garden rules."), at("Erster Teil § 4 (2)"))[1] is None
    assert match(bed("See § 4 of the garden rules."), at("Erster Teil § 4"))[1] is None  # the section alone holds many terms


def test_a_namesake_with_as_much_in_common_leaves_the_choice_to_a_person():
    guest = definition("Gast", "Person, die im Garten am Abend einen Baum pflanzt")
    plain, other = cls("Guest", ("de", "Gast", "Person, die einen Garten am Abend besucht.")), cls("GardenGuest", ("de", "Gartengast", "Person, die am Abend einen Baum setzt."))
    assert match(ontology(plain), guest)[1] == "Guest"
    assert match(ontology(plain, other), guest)[1] is None
    assert match(ontology(plain, {**other, "@inherits": "Guest"}), guest)[1] == "Guest"  # a kind of it is no rival


def test_two_terms_of_the_same_name_are_weighed_alike():
    onto = ontology(cls("Bed", ("de", "Beet", None)), cls("Other", ("de", "Beet", None)))
    candidates, accepted, warnings = match(onto, definition("Beet", BED))
    assert len(candidates) == 2 and accepted is None and set(warnings) == {"meaning_not_confirmed", "several_candidates_score_alike"}


@pytest.mark.parametrize(("docs", "gap"), [
    ([("en", "bed", "Area in which something grows.")], {"document": "de", "ontology": ["en"]}),
    ([(None, "bed", "Area in which something grows for the house.")], {"document": "de", "ontology": ["en"]}),  # no language stated
    ([("en", "Beet", "Area in which something grows.")], None),  # the name is found all the same
    ([("en", "bed", None), ("de", "Liegefläche", None)], None),
    ([(None, "bed", None)], None),  # nothing says which language it is in
])
def test_an_ontology_without_a_word_in_the_language_of_the_document_is_reported(tmp_path, docs, gap):
    classes = [{"@type": "@context", "@schema": BASE, "@base": "https://example.invalid/data/"}, cls("Bed", *docs)]
    onto = parse_ontology(json.dumps(classes).encode(), "o.json")
    definitions = {"legalJsonSha256": "a" * 64, "extractor": {"version": "1"}, "definitions": [definition(
        "Beet", BED, validation={"status": "confirmed", "reasons": []}, provenance={"anchorElementId": "def-1", "citation": "§ 1", "pages": [1]})]}
    store.upload(tmp_path, onto, json.dumps(classes).encode(), "upload", definitions)
    assert store.view(tmp_path, definitions)["languageGap"] == gap


# ── relations ─────────────────────────────────────────────────────────────────────────────────────────────────────────
def test_the_same_words_with_another_head_are_another_thing():
    onto = ontology(cls("Visitor", ("en", "garden guest", "Someone who visits.")))
    assert ("Visitor", "skos:closeMatch") not in match(onto, definition("guest garden", "a plot kept for visitors"))[0]
    turned = ontology(cls("CareOfPlants", ("en", "plant care", None)))
    assert match(turned, definition("care of plants", "watering and cutting"))[0][0] == ("CareOfPlants", "skos:closeMatch")


@pytest.mark.parametrize(("text", "expected"), [
    ("Beet, das mindestens eine Hecke oder Laube enthält", [("Bed", "skos:broadMatch")]),  # a relative clause is no list
    ("alte Beete und Hecken, die niemand pflegt", []),  # the first of several things is not what the term is a kind of
    ("das Beet, die Hecke und die Laube", [("Bed", "skos:narrowMatch"), ("Hedge", "skos:narrowMatch")]),
])
def test_what_a_definition_opens_with_is_its_genus_only_when_it_stands_alone(text, expected):
    onto = ontology(cls("Bed", ("de", "Beet", None)), cls("Hedge", ("de", "Hecke", None)))
    assert match(onto, definition("Anlagenteil", text))[0] == expected


def test_the_genus_and_the_own_properties_of_a_concept_are_no_rivals():
    onto = ontology(cls("Furniture", ("de", "Möbel", "Beweglicher Gegenstand zur Einrichtung von Räumen und Wohnungen.")),
                    cls("Shelf", ("de", "Regal", "Dient der Aufbewahrung."), parent="Furniture"))
    assert match(onto, definition("Regal", "beweglicher Gegenstand zur Einrichtung von Räumen, der aus Brettern besteht"))[1] == "Shelf"


def test_a_definition_names_its_broader_concept_or_lists_narrower_ones():
    onto = ontology(cls("Furniture", ("de", "Möbel", None)), cls("Chair", ("de", "Stuhl", None)), cls("Stool", ("de", "Hocker", None)))
    broader, members, start_of_a_list = match(
        onto, definition("Bücherbord", "Möbel, das an der Wand befestigt wird", "d1"), definition("Sitzgelegenheit", "der Stuhl, der Hocker und die Bank", "d2"),
        definition("Inventar", "Möbel, Teppiche und sonstige Gegenstände, die zu einer Wohnung gehören", "d3"))
    assert broader[0] == [("Furniture", "skos:broadMatch")]
    assert sorted(members[0]) == [("Chair", "skos:narrowMatch"), ("Stool", "skos:narrowMatch")]
    assert start_of_a_list[0] == [] and not any(r[1] for r in (broader, members, start_of_a_list))


def test_a_name_that_only_ends_with_the_term_after_a_preposition_is_related_not_narrower():
    onto = ontology(cls("Book", ("de", "Buch", None), lent_on={"@type": "Optional", "@class": "xsd:date"}), cls("LendingDate", ("de", "Datum der Ausleihe", None)))
    assert match(onto, definition("Ausleihe", "Überlassen auf Zeit"))[0] == [("LendingDate", "skos:relatedMatch")]


def test_word_keys_do_not_depend_on_the_inflection():
    for forms in (["Verkäufer", "Verkäufers", "Verkäufern"], ["Portion", "Portionen"], ["Erlebnis", "Erlebnisse", "Erlebnissen"], ["Person", "Personen"],
                  ["story", "stories"], ["station", "stations"]):
        assert len({key(f) for f in forms}) == 1, forms
    assert key("Verkauf") != key("Kauf")


def test_what_a_text_denies_and_its_language():
    assert privatives("lehnenlos, nichtmetallisch, non-metallic, wartungsfrei") >= {"metallisch", "metallic", "wartung"}
    assert language("Möbel mit Brettern für die Bücher") == "de" and language("piece of furniture for the books") == "en" and language("DN 50") is None
    assert language("Sitzgelegenheit in einem Garten") == "de" and language("Raum in Gebäuden") is None and language("a seat in a garden") == "en"


def test_an_automatic_decision_that_no_longer_qualifies_is_withdrawn_and_a_human_one_stays(tmp_path):
    onto = ontology(SHEET_OF_DOUGH, PAPER)
    data = json.dumps([{"@type": "@context", "@schema": BASE, "@base": "https://example.invalid/data/"}, SHEET_OF_DOUGH, PAPER]).encode()
    definitions = {"legalJsonSha256": "a" * 64, "extractor": {"version": "1"}, "definitions": [PAGE]}
    state = store.upload(tmp_path, onto, data, "upload", definitions)
    assert not state["decisions"]
    old = {"definitionId": "def-1", "objectId": BASE + "DoughSheet", "status": "accepted", "predicate": "skos:closeMatch", "reviewer": store.AUTO_REVIEWER,
           "decidedAt": "2026-01-01T00:00:00Z", "ontologySha256": onto.sha256, "approval": "automatic",
           "objectFingerprint": store.term_fingerprint(onto.by_id()[BASE + "DoughSheet"]), "definitionFingerprint": store.definition_fingerprint(PAGE)}
    assert store.auto_accept({**state, "decisions": [old]}, onto, definitions)["decisions"] == []
    human = {**old, "approval": "human", "reviewer": "A"}
    assert [d["approval"] for d in store.auto_accept({**state, "decisions": [human]}, onto, definitions)["decisions"]] == ["human"]
