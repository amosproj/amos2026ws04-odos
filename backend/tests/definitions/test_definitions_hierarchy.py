"""Definition hierarchies, deemings and designations as they occur in any standard or act: entries nested in entries,
notes that open lists, admitted terms, abbreviations and brackets that only explain. All texts are invented."""

import pytest
from test_definitions_extraction import by_term, legal, node, run


def entry(number: str, title: str, *children: dict, type_: str = "definition") -> dict:
    return node(f"c-{number}", type_, None, *children, title=title, number=number, marker=number)


def text(eid: str, value: str, type_: str = "text") -> dict:
    return node(eid, type_, value)


def terms_clause(*entries: dict, after: tuple[dict, ...] = (), language: str = "de") -> dict:
    return legal(node("c-3", "clause", None, *entries, title="Begriffe", number="3", marker="3"), *after, language=language)


def meanings(output: dict) -> dict[str, str]:
    return {d["term"]["original"]: d["text"] for d in output["definitions"]}


def test_an_entry_and_the_entries_nested_in_it_are_all_definitions_at_any_depth():
    document = terms_clause(
        entry("3.1", "Lampe", text("t1", "Gerät, das Licht abgibt"),
              entry("3.1.1", "Tischlampe", text("t2", "Lampe, die auf einem Tisch steht"),
                    entry("3.1.1.1", "Klemmlampe", text("t3", "Tischlampe mit einer Klemme")), type_="clause"),
              entry("3.1.2", "Wandlampe", text("t4", "Lampe zur Befestigung an einer Wand")), type_="clause"))
    output = run(document)
    assert meanings(output) == {"Lampe": "Gerät, das Licht abgibt", "Tischlampe": "Lampe, die auf einem Tisch steht",
                                "Klemmlampe": "Tischlampe mit einer Klemme", "Wandlampe": "Lampe zur Befestigung an einer Wand"}
    assert [d["provenance"]["citation"] for d in output["definitions"]] == ["3 3.1", "3 3.1 3.1.1", "3 3.1 3.1.1 3.1.1.1", "3 3.1 3.1.2"]
    assert len({d["id"] for d in output["definitions"]}) == 4


@pytest.mark.parametrize(("title", "own"), [
    ("Begriffe zu Lampen", ()),
    ("Allgemeine Begriffe", (text("t1", "Bauart und Verwendung"),)),
    ("Lampen", (text("t1", "Die folgenden Benennungen sind nach der Bauart geordnet."),)),
])
def test_a_heading_that_only_groups_entries_is_no_definition(title, own):
    document = terms_clause(entry("3.1", title, *own, entry("3.1.1", "Tischlampe", text("t2", "Lampe auf einem Tisch")), type_="clause"))
    assert meanings(run(document)) == {"Tischlampe": "Lampe auf einem Tisch"}


def test_levels_without_text_in_a_definitions_provision_lead_to_their_items():
    document = legal(node("par-2", "section", None, node("abs-1", "subsection", None,
                                                         node("nr-1", "number", "„Quirl“ ein Gerät zum Mischen;"), node("nr-2", "number", "„Sieb“ ein Gerät zum Trennen.")),
                          title="Begriffsbestimmungen", marker="§ 2"))
    assert set(by_term(run(document))) == {"Quirl", "Sieb"}


def test_the_list_a_note_opens_belongs_to_the_note_and_the_list_of_the_definition_to_the_definition():
    document = terms_clause(
        entry("3.1", "Störung", text("t1", "Zustand, in dem die Lampe"), text("d1", "flackert oder", "dashItem"), text("d2", "ausfällt", "dashItem"),
              text("n1", "Eine Störung kann auftreten", "note"), text("d3", "beim Einschalten;", "dashItem"), text("d4", "beim Reinigen.", "dashItem")))
    definition = run(document)["definitions"][0]
    assert definition["text"] == "Zustand, in dem die Lampe flackert oder ausfällt"
    assert [n["elementId"] for n in definition["notes"]] == ["n1", "d3", "d4"]


def test_admitted_terms_short_forms_and_foreign_names_are_designations_not_the_meaning():
    document = terms_clause(entry("3.1", "leuchtende Haltevorrichtung", text("t1", "LHD"), text("t2", "(en: luminous holding device)"),
                                  text("t3", "Einrichtung, die eine Lampe hält und selbst leuchtet")))
    definition = run(document)["definitions"][0]
    assert definition["definiens"]["text"] == definition["text"] == "Einrichtung, die eine Lampe hält und selbst leuchtet"
    assert [(g["text"], g.get("type")) for g in definition["term"]["designations"]] == [("LHD", "abbreviation"), ("luminous holding device", None)]
    # an admitted term followed by a short form: both are names, neither is the meaning
    document = terms_clause(entry("3.1", "Lampenhalter", text("t1", "leuchtende Haltevorrichtung"), text("t2", "LHV"),
                                  text("t3", "Einrichtung, die eine Lampe hält und selbst leuchtet")))
    definition = run(document)["definitions"][0]
    assert definition["definiens"]["text"] == "Einrichtung, die eine Lampe hält und selbst leuchtet"
    assert [(g["text"], g.get("type")) for g in definition["term"]["designations"]] == [("leuchtende Haltevorrichtung", "synonym"), ("LHV", "abbreviation")]
    # a short meaning with a remark after it stays the meaning
    document = terms_clause(entry("3.1", "Lampenhalter", text("t1", "leuchtende Haltevorrichtung"), text("t2", "Der Lampenhalter ist auf dem Schild angegeben.")))
    assert run(document)["definitions"][0]["definiens"]["text"] == "leuchtende Haltevorrichtung"


@pytest.mark.parametrize(("sentence", "terms", "meaning"), [
    ("Ein Verleiher oder Verwalter gilt als Betreiber für die Zwecke dieser Verordnung und trägt dessen Pflichten, wenn er die Lampe umbaut.",
     ["Betreiber"], "Ein Verleiher oder Verwalter wenn er die Lampe umbaut"),
    ("Eine Person, die eine Lampe umbaut, gilt für die Zwecke dieser Verordnung als Betreiber.", ["Betreiber"], "Eine Person, die eine Lampe umbaut"),
    # the last clause says for what the duties hold, not when the person counts as a producer
    ("Eine Person, die eine Lampe umbaut, gilt für die Zwecke dieser Verordnung als Hersteller und unterliegt den Pflichten für diese Lampe oder, "
     "wenn der Umbau nur den Schirm betrifft, für den Schirm.", ["Hersteller"], "Eine Person, die eine Lampe umbaut"),
    ("Verleiher und Verwalter gelten für die Zwecke dieser Verordnung als Betreiber und tragen dessen Pflichten.", ["Betreiber"], "Verleiher und Verwalter"),
    ("Ein Verleiher gilt für die Zwecke dieser Verordnung als Betreiber oder verantwortlicher Halter und haftet.", ["Betreiber", "verantwortlicher Halter"], "Ein Verleiher"),
    ("Ein Dimmer gilt für die Zwecke dieser Verordnung als eine Lampe.", ["Lampe"], "Ein Dimmer"),
])
def test_a_deeming_for_the_purposes_of_the_act_supplements_the_term(sentence, terms, meaning):
    output = run(legal(node("art-9", "article", sentence, marker="Artikel 9")))
    assert [d["term"]["original"] for d in output["definitions"]] == terms
    assert {d["category"] for d in output["definitions"]} == {"supplementary"}
    assert output["definitions"][0]["definiens"]["text"] == meaning
    assert output["definitions"][0]["scope"]["kind"] == "document"


def test_an_english_deeming_for_the_purposes_of_the_act():
    output = run(legal(node("art-9", "article", "A dealer shall be considered a producer for the purposes of this Regulation, where he alters the lamp.",
                            marker="Article 9"), language="en"))
    assert [(d["term"]["original"], d["category"], d["definiens"]["text"]) for d in output["definitions"]] == [("producer", "supplementary", "A dealer where he alters the lamp")]


@pytest.mark.parametrize("sentence", [
    "Ein Nutzer gilt für die Zwecke dieser Verordnung nicht als Betreiber.",  # an exclusion, kept as context of a defined term
    "Bezugnahmen auf die alte Verordnung gelten als Bezugnahmen auf die vorliegende Verordnung.",
    "Der Antrag gilt als genehmigt, wenn die Frist verstrichen ist.",
])
def test_exclusions_and_legal_fictions_define_no_term(sentence):
    assert run(legal(node("art-9", "article", sentence, marker="Artikel 9")))["definitions"] == []


def test_an_anaphoric_deeming_quotes_the_sentence_it_refers_to_and_stays_open():
    document = legal(node("art-5", "article", None, node("p-5", "paragraph", "Eine Stelle darf nur nach Zustimmung der Behörde tätig werden.",
                                                         text("t1", "Nur eine solche Stelle gilt für die Zwecke dieser Verordnung als anerkannte Stelle.")), marker="Artikel 5"))
    definition = run(document)["definitions"][0]
    assert definition["term"]["original"] == "anerkannte Stelle"
    assert definition["text"].startswith("Eine Stelle darf nur nach Zustimmung") and definition["definiens"] is None
    assert definition["validation"] == {"status": "ambiguous", "reasons": ["missing_definiens"]}
    assert definition["scope"]["status"] == "explicit"


def test_an_anaphoric_deeming_finds_its_sentence_in_the_same_paragraph():
    document = legal(node("p-5", "paragraph", "Eine Stelle darf nur nach Zustimmung tätig werden. Nur eine solche Stelle gilt für die Zwecke dieser "
                                              "Verordnung als anerkannte Stelle.", marker="§ 5"))
    definition, = run(document)["definitions"]
    assert definition["text"].startswith("Eine Stelle darf nur nach Zustimmung") and definition["text"].endswith("als anerkannte Stelle.")


def test_an_abbreviation_is_introduced_once():
    sentence = "Zulässig sind mess- und regeltechnische Einrichtungen (MRE)."
    assert len(run(legal(node("c-6", "clause", None, text("t1", sentence), text("t2", sentence), marker="6")))["definitions"]) == 1


def test_a_list_of_what_counts_as_a_term_defines_the_term_and_its_items():
    document = legal(node("art-3", "article", None, node(
        "p-2", "paragraph", "Für die Zwecke dieser Verordnung gelten als Lampen",
        node("pt-1", "point", "„Leuchtstäbe“, die von Hand geführt werden;"), node("pt-2", "point", "„Leuchtbänder“, die verlegt werden.")),
        title="Begriffsbestimmungen", marker="Artikel 3"))
    found = by_term(run(document))
    assert set(found) == {"Lampen", "Leuchtstäbe", "Leuchtbänder"}
    assert found["Lampen"][0]["category"] == "supplementary"
    assert [p["elementId"] for p in found["Lampen"][0]["definiens"]["parts"]] == ["pt-1", "pt-2"]


@pytest.mark.parametrize(("sentence", "full", "short"), [
    ("Geeignet sind Bauteile [z. B. anwendungsspezifische Leuchtbausteine (ALB)].", "anwendungsspezifische Leuchtbausteine", "ALB"),
    ("Schutz bieten Dächer in Form von Schutzdächern gegen herab fallende Zapfen (FCPS) und Gitter.", "Schutzdächern gegen herab fallende Zapfen", "FCPS"),
    ("Zulässig sind Taster sowie mess- und regeltechnische Einrichtungen (MRE).", "mess- und regeltechnische Einrichtungen", "MRE"),
    ("Zu prüfen sind Tastschalter sowie regeltechnische Einrichtungen (XYZ).", "regeltechnische Einrichtungen", "XYZ"),  # a foreign short form
    ("4 Lampendokumentation (XYZ)", "Lampendokumentation", "XYZ"),
])
def test_an_abbreviation_in_running_text_is_an_alias_of_its_long_form(sentence, full, short):
    definition, = run(legal(node("c-6", "clause", None, text("t1", sentence), title="Anforderungen", marker="6")))["definitions"]
    assert (definition["category"], definition["term"]["original"], definition["term"]["aliases"]) == ("alias", full, [short])


@pytest.mark.parametrize("sentence", [
    "Es gilt das Lampengesetz (LMPG) entsprechend.",
    "Zuständig ist die Europäische Lampenagentur (ELA) in allen Fällen.",
    "Es gelten die Pflichten der Verordnung (EU) 2061/12 entsprechend.",
    "Die Prüfung der Muster (AB) erfolgt jährlich.",
])
def test_names_citations_and_unrelated_letters_are_no_abbreviations_of_concepts(sentence):
    assert [d for d in run(legal(node("art-1", "article", sentence, marker="Artikel 1")))["definitions"] if "abbreviation" in d["method"]] == []


def test_the_abbreviation_of_a_defined_term_becomes_its_designation():
    after = node("c-6", "clause", None, text("t9", "Zu prüfen ist die Güte der photometrischen Verträglichkeit (PMV) jeder Lampe."), title="Prüfung", marker="6")
    output = run(terms_clause(entry("3.1", "photometrische Verträglichkeit", text("t1", "Fähigkeit, andere Lampen nicht zu überstrahlen")), after=(after,)))
    assert [(d["term"]["original"], d["term"]["aliases"]) for d in output["definitions"]] == [("photometrische Verträglichkeit", ["PMV"])]


def test_in_a_document_with_term_entries_a_bracket_defines_only_a_term_the_text_goes_on_to_use():
    after = node("c-6", "clause", None, text("t8", "Zu vermeiden sind schnelle Bewegungen von Kabeln (Peitschenhiebe)."),
                 text("t9", "Vorzusehen ist ein abgetrennter Bereich des Prüfraums (Ruhezone)."), text("t10", "In der Ruhezone wird nicht gemessen."),
                 title="Anforderungen", marker="6")
    output = run(terms_clause(entry("3.1", "Lampe", text("t1", "Gerät, das Licht abgibt")), after=(after,)))
    assert [d["term"]["original"] for d in output["definitions"]] == ["Lampe", "Ruhezone"]
    assert [(x["term"], x["reason"]) for x in output["diagnostics"]] == [("Peitschenhiebe", "gloss")]
    without_entries = run(legal(after))  # an act introduces terms in brackets without using them again
    assert [d["term"]["original"] for d in without_entries["definitions"]] == ["Peitschenhiebe", "Ruhezone"]


def test_importance_is_no_meaning_but_a_quoted_or_demonstrative_genus_is():
    document = legal(node("c-6", "clause", None,
                          text("t1", "Helles Licht ist der erste und wichtigste Schritt der Gestaltung."),
                          text("t2", "Das Reinigen der Lampe ist ein integraler Bestandteil der Wartung."),
                          text("t3", "„Robuste Fassungen“ sind Fassungen, die einen Sturz überstehen."),
                          text("t4", "Lampen mit „bekanntem Verhalten“ sind solche, bei denen der Ausfall vorhersehbar ist."), title="Gestaltung", marker="6"))
    output = run(document)
    assert {d["term"]["original"]: d["definiens"]["text"] for d in output["definitions"]} == {
        "Robuste Fassungen": "Fassungen, die einen Sturz überstehen",
        "Lampen mit „bekanntem Verhalten“": "solche, bei denen der Ausfall vorhersehbar ist"}
    assert {x["reason"] for x in output["diagnostics"]} == {"evaluation"}


@pytest.mark.parametrize(("lead", "items", "expected"), [
    ("Im Sinne dieses Gesetzes ist:", ("Nebelboot ein Boot, das bei Nebel fährt,", "Nebelhändler, wer Nebel verkauft."),
     {"Nebelboot": "ein Boot, das bei Nebel fährt", "Nebelhändler": "wer Nebel verkauft"}),
    ("Ferner bedeuten im Sinne dieses Gesetzes:", ("Nebelboot: ein Boot, das bei Nebel fährt;", "Nebelhorn: ein Horn."),
     {"Nebelboot": "ein Boot, das bei Nebel fährt", "Nebelhorn": "ein Horn"}),
    ("Für Zwecke dieser Verordnung sind", ("Nebelgäste natürliche Personen, die den Nebel besuchen,", "Nebelkannen: Gefäße für Nebel."),
     {"Nebelkannen": "Gefäße für Nebel", "Nebelgäste": "natürliche Personen, die den Nebel besuchen"}),
])
def test_an_item_that_is_a_sentence_only_with_its_introduction_defines_its_term(lead, items, expected):
    listed = node("p1", "section", None, node("p1/a1", "subsection", lead, *(node(f"p1/a1/n{i}", "number", t) for i, t in enumerate(items))),
                  title="Begriffsbestimmungen")
    assert {d["term"]["original"]: d["definiens"]["text"] for d in run(legal(listed))["definitions"]} == expected


def test_items_of_a_duty_with_the_same_verb_define_nothing():
    listed = node("p1", "section", None, node("p1/a1", "subsection", "Bei Nebel sind:", node("p1/a1/n1", "number", "Boote mit einem Horn auszurüsten,"),
                                              node("p1/a1/n2", "number", "Fahrgäste, die warten, zu unterrichten.")), title="Pflichten")
    assert meanings(run(legal(listed))) == {}


@pytest.mark.parametrize(("sentence", "full", "short"), [
    ("Die Behörde führt eine Datenbank, in der alle Nebelboote verzeichnet sind (im Folgenden „Nebelregister“ oder „NBR“).", "Nebelregister", "NBR"),
    ("The harbour keeps a database of all fog boats (‘Fog Register’ or ‘FR’).", "Fog Register", "FR"),
])
def test_two_designations_in_one_bracket_name_one_term(sentence, full, short):
    output = run(legal(node("p1", "section", sentence), language="en" if sentence.startswith("The") else "de"))
    assert [(d["term"]["original"], d["term"]["aliases"]) for d in output["definitions"]] == [(full, [short])]
