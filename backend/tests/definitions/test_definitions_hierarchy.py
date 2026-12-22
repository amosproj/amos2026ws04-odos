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


def test_a_list_of_what_counts_as_a_term_defines_the_term_and_its_items():
    document = legal(node("art-3", "article", None, node(
        "p-2", "paragraph", "Für die Zwecke dieser Verordnung gelten als Lampen",
        node("pt-1", "point", "„Leuchtstäbe“, die von Hand geführt werden;"), node("pt-2", "point", "„Leuchtbänder“, die verlegt werden.")),
        title="Begriffsbestimmungen", marker="Artikel 3"))
    found = by_term(run(document))
    assert set(found) == {"Lampen", "Leuchtstäbe", "Leuchtbänder"}
    assert found["Lampen"][0]["category"] == "supplementary"
    assert [p["elementId"] for p in found["Lampen"][0]["definiens"]["parts"]] == ["pt-1", "pt-2"]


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
