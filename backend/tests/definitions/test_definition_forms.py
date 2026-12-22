"""Sentence forms that define a term, and their counterparts that only look like one (`forms`, `abbreviations`,
`validation`). Every text is invented; the forms are general forms of legal and technical drafting."""

import time

import pytest

from odos.definitions import extract_definitions


def extract(*texts: str, lang: str = "de", title: str = "Betrieb") -> dict:
    """The texts as the provisions of one article ("Betrieb": no definitions unit)."""
    children = [{"id": f"p{k}", "type": "subsection", "text": t} for k, t in enumerate(texts)]
    return extract_definitions({"id": "x", "language": lang, "structure": [{"id": "a1", "type": "article", "title": title, "children": children}]}).dump()


def read(*texts: str, **options) -> list[tuple[str, str]]:
    return [(d["term"]["original"], (d["definiens"] or {}).get("text", "")) for d in extract(*texts, **options)["definitions"]]


def rejected(*texts: str, **options) -> list[tuple[str, str]]:
    return [(x["term"], x["reason"]) for x in extract(*texts, **options)["diagnostics"]]


@pytest.mark.parametrize(("text", "term", "meaning"), [
    ("Unter den Begriff Lagerfläche fallen alle Flächen, die der Aufbewahrung dienen.", "Lagerfläche", "alle Flächen, die der Aufbewahrung dienen"),
    ("Der Ausdruck „Charge“ steht für eine einheitlich hergestellte Menge.", "Charge", "eine einheitlich hergestellte Menge"),
    ("Mit „Lager“ ist jeder Raum gemeint, in dem Waren aufbewahrt werden.", "Lager", "jeder Raum in dem Waren aufbewahrt werden"),
    ("Räume, in denen Waren aufbewahrt werden, sind Lager im Sinne dieser Verordnung.", "Lager", "Räume, in denen Waren aufbewahrt werden"),
    ("Ein Behälter ist „ortsfest“, wenn er fest mit dem Boden verbunden ist.", "ortsfest", "wenn er fest mit dem Boden verbunden ist"),
    ("Kleinlager, das heißt Lager mit einer Fläche von höchstens 50 m², sind ausgenommen.", "Kleinlager", "Lager mit einer Fläche von höchstens 50 m²"),
    ("Die Strecke zwischen zwei Masten wird in diesem Dokument als Spannfeld bezeichnet.", "Spannfeld", "Die Strecke zwischen zwei Masten"),
])
def test_german_forms_state_a_meaning_with_their_own_cue(text, term, meaning):
    assert read(text) == [(term, meaning)]


@pytest.mark.parametrize(("text", "term", "meaning"), [
    ("A person is a “close relative” if the person is a parent or a child.", "close relative", "if the person is a parent or a child"),
    ("‘berth’ in this Article refers to a place where a vessel may lie.", "berth", "a place where a vessel may lie"),
    ("The word “vessel” shall be taken to mean any craft used on water.", "vessel", "any craft used on water"),
    ("References in this Act to the value of a boat are to its price on the open market.", "value", "its price on the open market"),
    ("For the purposes of this Part there is a total loss of a boat if it cannot be repaired.", "total loss", "if it cannot be repaired"),
    ("Vessels which are not under way are referred to as ‘moored vessels’.", "moored vessels", "Vessels which are not under way"),
    ("The mooring period, that is to say the period between arrival and departure, must be recorded.", "mooring period", "the period between arrival and departure"),
    ("Any period of more than an hour without contact shall be deemed to be a signal failure.", "signal failure", "Any period of more than an hour without contact"),
    ("The logbook and the crew list of a vessel, together referred to as the ‘voyage file’, shall be kept.", "voyage file", "The logbook and the crew list of a vessel"),
])
def test_english_forms_state_a_meaning_with_their_own_cue(text, term, meaning):
    assert read(text, lang="en") == [(term, meaning)]


def test_what_a_quoted_term_is_said_of_is_no_part_of_its_meaning():
    assert read("“master”, in relation to a vessel, means the person in charge of it;", lang="en", title="Definitions") == \
        [("master", "the person in charge of it")]


@pytest.mark.parametrize(("text", "use", "term"), [
    ("Eine erhebliche Störung liegt vor, wenn mehr als hundert Personen betroffen sind.", "Der Betreiber meldet erhebliche Störungen.", "erhebliche Störung"),
    ("Gewerbsmäßig handelt, wer eine Gegenleistung verlangt.", "Die gewerbsmäßige Lagerung bedarf der Erlaubnis.", "Gewerbsmäßig"),
    ("Dauerhaft ist die Lagerung, wenn sie länger als ein Jahr währt.", "Dauerhafte Lagerungen sind anzuzeigen.", "Dauerhaft"),
])
def test_a_conditional_sentence_defines_a_term_only_when_the_document_uses_it(text, use, term):
    """"Eine Störung liegt vor, wenn …" also states when one single rule applies: the use elsewhere tells them apart."""
    assert [t for t, _ in read(text, use)] == [term]
    assert (read(text), rejected(text)) == ([], [(term, "term_not_used")])


@pytest.mark.parametrize(("text", "use", "lang", "term"), [
    ("Ein Betrieb, der höchstens drei Boote vermietet, gilt als Kleinbetrieb.", "Jeder Kleinbetrieb führt ein Bootsbuch.", "de", "Kleinbetrieb"),
    ("A vessel that has been out of use for a year is deemed to be a laid-up vessel.", "Every laid-up vessel shall be marked.", "en", "laid-up vessel"),
    ("Priority vessels are vessels which carry injured persons.", "The harbour admits priority vessels first.", "en", "Priority vessels"),
])
def test_a_class_of_things_defines_a_term_only_when_the_document_uses_it(text, use, lang, term):
    assert [t for t, _ in read(text, use, lang=lang)] == [term]
    assert (read(text, lang=lang), rejected(text, lang=lang)) == ([], [(term, "term_not_used")])


@pytest.mark.parametrize("text", [
    "Zuständig ist die Behörde, in deren Bezirk das Lager liegt.",
    "Zulässig ist ein Verfahren, wenn es erprobt ist.",
    "Ordnungswidrig handelt, wer den Anschluss vornimmt.",
    "Hiervon ist eine Ausnahme zuzulassen, wenn keine Bedenken bestehen.",
    "Die Genehmigung liegt vor, wenn sie dem Betreiber zugestellt ist.",
])
def test_a_legal_effect_or_a_fronted_adverb_is_no_definition(text):
    assert read(text, "Die zuständige Behörde erteilt die zulässige Ausnahme; ordnungswidrige Handlungen meldet sie der Genehmigung.") == []


def test_a_legal_fiction_about_one_procedure_is_no_definition():
    fiction = "An application shall be deemed to be withdrawn if the fee is not paid within a month."
    assert (read(fiction, lang="en"), rejected(fiction, lang="en")) == ([], [("withdrawn", "term_not_used")])
    assert [t for t, _ in read("A sieve is considered blinded when more than half of its openings are closed.", lang="en")] == ["blinded"]


@pytest.mark.parametrize("text", [
    "Lagerverkehr ist Teil der Grundversorgung.",
    "Genaue Messdaten sind eine Grundvoraussetzung für den Betrieb.",
    "Tropfbewässerung ist im Obstbau das sparsamste Verfahren, weil kaum Wasser verdunstet.",
])
def test_a_judgement_about_a_subject_is_no_definition(text):
    assert read(text) == []


def test_a_condition_that_opens_a_list_keeps_the_list():
    legal = {"id": "x", "language": "de", "structure": [{"id": "a1", "type": "article", "title": "Betrieb", "children": [
        {"id": "p1", "type": "subsection", "text": "Eine Anlage gilt als betriebsbereit, wenn:", "children": [
            {"id": "n1", "type": "number", "text": "alle Leitungen gespült sind und"}, {"id": "n2", "type": "number", "text": "der Druck stabil ist."}]}]}]}
    found = extract_definitions(legal).dump()["definitions"]
    assert [d["definiens"]["text"] for d in found] == ["wenn: alle Leitungen gespült sind und der Druck stabil ist"]


def test_a_name_in_brackets_after_another_defined_term_stands_for_the_clause():
    found = extract("“Storage contract” means a written agreement on the storage of goods.",
                    "The keeper must stay within the ranges of temperature and light which are specified in the storage contract (“climate limits”).",
                    lang="en")["definitions"]
    limits = next(d for d in found if d["term"]["original"] == "climate limits")
    assert limits["definiens"]["text"].startswith("The keeper must stay within the ranges")
    assert limits["validation"] == {"status": "ambiguous", "reasons": ["clause_designation"]}


@pytest.mark.parametrize(("text", "meaning"), [
    ("Die Behörde führt ein Verzeichnis aller Lager, die der Aufsicht unterliegen (im Folgenden „Lagerliste“).",
     "Verzeichnis aller Lager, die der Aufsicht unterliegen"),
    ("Erhält er eine Mitteilung, nach der die Wahrscheinlichkeit mehr als 1 : 10 000 beträgt („Warnmeldung“), so schließt er das Lager.",
     "Mitteilung, nach der die Wahrscheinlichkeit mehr als 1 : 10 000 beträgt"),
])
def test_a_designation_names_the_whole_phrase_before_it(text, meaning):
    assert [m for _, m in read(text)] == [meaning]


# ── abbreviations ─────────────────────────────────────────────────────────────────────────────────────────────────────
@pytest.mark.parametrize("text", [
    "Die Daten werden über das Hafen-Meldesystem (QRX) ausgetauscht.",  # the one system, under a name of its own
    "Unfälle sind an die Zentrale Meldestelle Hafensicherheit (ZMH) zu melden.",  # an adjective with a capital: a name
    "Der Betreiber meldet den Bestand an das Landesweite Lagerkataster (LLK).",
    "Zuständig ist das Haus des Ministeriums für Häfen, Fischerei und Handel (MHFH).",
    "Die Prüfung richtet sich nach den Vorgaben der Forschungsgesellschaft Hafenbau (FGH).",
])
def test_the_name_of_one_individual_system_or_body_is_no_definition(text):
    assert read(text) == []


@pytest.mark.parametrize("text", [
    "Die Gebühr beträgt 50 Euro (EUR).", "Die Frist endet nach vier Wochen (QRX).", "Die Maße stehen in der Tabelle (QRX).",  # a unit, a time zone, a standard
    "Der Bericht geht an das Umwelthafenamt (UHA).", "Zuständig ist die Industrie- und Handelskammer (IHK).",
    "Der Export in die Vereinigten Hafenstaaten (QRX) ist verboten.",
])
def test_letters_after_a_unit_or_an_authority_are_no_definition(text):
    assert read(text) == []


@pytest.mark.parametrize("text", [
    "Work starts at noon (QRX).", "The report is sent to the Harbour Parliament (HP).", "The Harbour and Safety Executive (HSE) decides.",
    "The details are entered in the National Register of Harbour Pilots (NRHP).",
    "The holder may appeal to the Harbour Licences Tribunal (HLT).",
    "The method was developed by the Department for Harbours, Fisheries and Trade (HFT).",
    '[7] ABC: "Coordinated Harbour Reporting (CHR) Guide".',  # an entry of a list of references
])
def test_an_english_proper_name_is_no_definition(text):
    assert read(text, lang="en") == []


@pytest.mark.parametrize(("lang", "text", "long", "short"), [
    ("de", "Zum Schutz dient ein Kippschutzaufbau (KSA).", "Kippschutzaufbau", "KSA"),
    ("de", "Kippschutzaufbauten (TPS) sind jährlich zu prüfen.", "Kippschutzaufbauten", "TPS"),  # letters of its English name
    ("de", "Die Behörden und Organisationen mit Hafenaufgaben (BOH) sind anzuhören.", "Behörden und Organisationen mit Hafenaufgaben", "BOH"),
    ("de", "Das Antikippsystem (AKS) muss selbsttätig wirken.", "Antikippsystem", "AKS"),
    ("en", "Each supplier keeps a Cargo Bill of Materials (CBOM).", "Cargo Bill of Materials", "CBOM"),
    ("en", "Access uses a Trusted Harbour Environment (THE) with a key.", "Trusted Harbour Environment", "THE"),
])
def test_the_abbreviation_of_a_kind_of_thing_is_kept_with_its_whole_long_form(lang, text, long, short):
    found = extract(text, lang=lang)["definitions"]
    assert [(d["term"]["original"], d["term"]["aliases"], d["category"]) for d in found] == [(long, [short], "alias")]


def test_a_longer_gloss_in_brackets_is_not_the_name_of_the_word_it_explains():
    text = "Der Abstand ist vom Einfüllstutzen (obere Öffnung des Behälters) aus zu messen."
    assert (read(text), rejected(text)) == ([], [("obere Öffnung des Behälters", "gloss")])


# ── the same sentence means the same inside and outside a definitions section ─────────────────────────────────────────
EVERYDAY_DE = [
    ("Im Sinne dieser Verordnung ist ein Steg eine schwimmende oder feste Anlage, an der Boote festmachen.", "Steg"),
    ("Im Sinne dieser Verordnung sind Stege feste oder schwimmende Anlagen, an denen Boote festmachen.", "Stege"),
    ("Für die Zwecke dieser Verordnung ist ein Steg eine Anlage, an der Boote festmachen.", "Steg"),
    ("In dieser Verordnung ist ein Steg eine Anlage, an der Boote festmachen.", "Steg"),
    ("Im Sinne dieser Verordnung gilt als Steg jede Anlage, an der Boote festmachen.", "Steg"),
    ("Im Sinne dieser Verordnung bezeichnet „Steg“ eine Anlage, an der Boote festmachen.", "Steg"),
    ("Unter dem Begriff Steg ist eine Anlage zu verstehen, an der Boote festmachen.", "Steg"),
    ("Als Stege gelten Anlagen, an denen Boote festmachen.", "Stege"),
    ("Als Stege im Sinne dieser Verordnung gelten Anlagen, an denen Boote festmachen.", "Stege"),
    ("Als Steg wird eine Anlage bezeichnet, an der Boote festmachen.", "Steg"),
    ("Als Steg bezeichnet man eine Anlage, an der Boote festmachen.", "Steg"),
    ("Anlagen, an denen Boote festmachen, werden als Stege bezeichnet.", "Stege"),
    ("Anlagen, an denen Boote festmachen, gelten als Stege.", "Stege"),
    ("Mit Steg ist eine Anlage gemeint, an der Boote festmachen.", "Steg"),
    ("Bei einem Steg handelt es sich um eine Anlage, an der Boote festmachen.", "Steg"),
]
EVERYDAY_EN = [
    ("For the purposes of this Act, a berth is an area of water assigned to one boat.", "berth"),
    ("In this Act, a berth is an area of water assigned to one boat.", "berth"),
    ("For the purposes of this Act, berth means an area of water assigned to one boat.", "berth"),
    ("A berth means an area of water assigned to one boat.", "berth"),
    ("Berth means an area of water assigned to one boat.", "Berth"),
    ("The term berth shall mean an area of water assigned to one boat.", "berth"),
    ("A berth within the meaning of this Act is an area of water assigned to one boat.", "berth"),
    ("An area of water assigned to one boat is referred to as a berth.", "berth"),
]


@pytest.mark.parametrize("title", ["Begriffsbestimmungen", "Betrieb"])
@pytest.mark.parametrize(("text", "term"), EVERYDAY_DE)
def test_everyday_german_forms_define_wherever_they_stand(text, term, title):
    found = read(text, "Eine Muffe ist ein Rohrstück, das zwei Rohre verbindet.", "Jeder Steg und alle Stege sind zu prüfen.", title=title)
    assert [t for t, _ in found] == [term, "Muffe"]
    assert "Boote festmachen" in found[0][1] and found[0][1].startswith(("eine", "jede", "Anlagen", "feste"))


@pytest.mark.parametrize("title", ["Definitions", "Operation"])
@pytest.mark.parametrize(("text", "term"), EVERYDAY_EN)
def test_everyday_english_forms_define_wherever_they_stand(text, term, title):
    found = read(text, "Every berth shall be inspected.", lang="en", title=title)
    assert [t for t, _ in found] == [term] and found[0][1].lower() == "an area of water assigned to one boat"


@pytest.mark.parametrize("title", ["Begriffsbestimmungen", "Betrieb"])
@pytest.mark.parametrize("text", [
    "Im Sinne dieser Verordnung sind Betriebe verpflichtet, Nachweise zu führen.",
    "In dieser Verordnung ist der Betreiber für den Zustand der Stege verantwortlich.",
    "Als Nachweise gelten insbesondere Bescheinigungen, die eine Prüfstelle ausstellt.",
    "Mit dem Antrag ist ein Lageplan einzureichen, der die Stege zeigt.",
])
def test_sentences_that_only_look_like_these_forms(text, title):
    assert read(text, "Betriebe und Stege sind zu prüfen, Nachweise sind aufzubewahren.", title=title) == []


@pytest.mark.parametrize("title", ["Begriffsbestimmungen", "Betrieb"])
@pytest.mark.parametrize("text", ["Ein Feld ist „ “, wenn kein Wert eingetragen ist.", "Mit „ “ ist ein leeres Feld gemeint.", "The term “ ” means nothing here.", ";"])
def test_a_blank_quotation_or_a_lone_mark_costs_no_other_definition(text, title):
    """A pictogram the parser dropped leaves empty quotation marks."""
    assert [t for t, _ in read(text, "Eine Muffe ist ein Rohrstück, das zwei Rohre verbindet.", title=title)] == ["Muffe"]


@pytest.mark.parametrize("text", [
    "In dieser Anlage ist ein Muster der Bescheinigung enthalten.",
    "In diesem Abschnitt ist die Prüfung der Leitungen beschrieben.",
    "In diesem Teil ist der Betreiber, der die Anlage führt, verantwortlich.",
    "Unverzüglich wird die Behörde unterrichtet, wenn ein Schaden eintritt.",
    "Vorzulegen ist ein Nachweis, der nicht älter als drei Monate ist.",
    "Abzulehnen ist der Antrag, wenn er unvollständig ist.",
    "Zusätzlich ist ein Nachweis, der nicht älter als ein Jahr ist, vorzulegen.",
])
def test_what_a_provision_contains_or_demands_is_no_definition(text):
    used = "Muster, Prüfung und zusätzliche Nachweise sind unverzüglich vorzulegen; der Betreiber hat den Antrag abzulehnen."
    assert read(text, used) == []


@pytest.mark.parametrize("text", [
    "A red lamp means that the machine is stopped.",
    "A lower temperature means a longer drying time.",
    "A fault means the machine stops.",
    "A delay means a loss of production.",
    "In this Annex there is a table if values are needed.",
])
def test_what_a_sign_or_a_change_means_is_no_definition(text):
    assert read(text, "Every table, fault, red lamp and lower temperature shall be recorded.", lang="en") == []


@pytest.mark.parametrize(("text", "lang", "expected"), [
    ("Der Betreiber prüft die Außenwand, das heißt die Wand zum Freien, jährlich.", "de", ("Außenwand", "die Wand zum Freien")),
    ("Besteht eine Außenwand, das heißt eine Wand, die an das Freie grenzt, so ist sie zu dämmen.", "de", ("Außenwand", "eine Wand, die an das Freie grenzt")),
    ("Kleinlager, d. h. Lager mit Holz, Papier und Pappe bis 1,5 m Höhe, sind ausgenommen.", "de", ("Kleinlager", "Lager mit Holz, Papier und Pappe bis 1,5 m Höhe")),
    ("Anzugeben sind das Baujahr, das heißt das Jahr, in dem die Fertigung endet, das Modell und die Serie.", "de", ("Baujahr", "das Jahr, in dem die Fertigung endet")),
    ("Für Kleinlager, das heißt Lager mit höchstens 50 m², Garagen und Schuppen gilt Absatz 2.", "de", ("Kleinlager", "Lager mit höchstens 50 m²")),
    ("The outer wall, that is the wall made of brick, stone or concrete, is insulated.", "en", ("outer wall", "the wall made of brick, stone or concrete")),
    ("The operator inspects the outer wall, that is, the wall facing the street, annually.", "en", ("outer wall", "the wall facing the street")),
])
def test_an_inserted_explanation_ends_with_its_comma_and_names_only_the_noun(text, lang, expected):
    assert read(text, lang=lang) == [expected]


@pytest.mark.parametrize("text", ["A vessel means any craft.", "A rated load means the maximum mass a hoist may carry."])
def test_a_definitions_section_needs_no_further_sign(text):
    assert len(read(text, lang="en", title="Definitions")) == 1


@pytest.mark.parametrize(("text", "use"), [
    ("Gewerbsmäßig handelt, wer Waren anbietet, um Gewinn zu erzielen.", "Der gewerbsmäßige Handel ist verboten."),
    ("Bienengefährlich ist ein Mittel, das geeignet ist, Bienen zu schädigen.", "Bienengefährliche Mittel sind verboten."),
])
def test_a_meaning_may_end_with_a_purpose(text, use):
    assert [t for t, _ in read(text, use)] == [text.split()[0]]


def test_a_statement_about_the_sentence_before_has_no_meaning_of_its_own():
    assert read("Die Anlage wird vom Netz getrennt.", "Dies wird im Folgenden als Stillsetzung bezeichnet.") == [("Stillsetzung", "")]


def test_a_term_that_contains_the_word_of_a_group_title_is_an_entry():
    def entry(ident, name, text, *children):
        return {"id": ident, "type": "clause", "number": ident, "title": name, "children": [{"id": ident + "t", "type": "text", "text": text}, *children]}
    legal = {"id": "x", "language": "en", "structure": [{"id": "3", "type": "clause", "number": "3", "title": "Terms and definitions", "children": [
        entry("3.1", "general contractor", "contractor who carries out all works", entry("3.1.1", "main contractor", "contractor with a contract of its own"))]}]}
    assert [d["term"]["original"] for d in extract_definitions(legal).dump()["definitions"]] == ["general contractor", "main contractor"]


def test_an_effect_on_things_of_one_kind_is_no_definition_of_a_word_the_document_never_uses():
    assert rejected("Anträge, die verspätet eingehen, gelten als Verzicht.") == [("Verzicht", "term_not_used")]


def test_an_introductory_definition_before_the_numbered_items_is_read_once():
    """The first paragraph of a definitions section defines in a sentence, the next ones as items: each term once."""
    assert [t for t, _ in read("Im Sinne dieser Verordnung ist ein Steg eine Anlage, an der Boote festmachen.",
                               "Liegeplatz ist die Wasserfläche, die einem Boot zugewiesen ist.",
                               "Als Leinen gelten Seile, die ein Boot am Steg halten.", title="Begriffsbestimmungen")] == ["Steg", "Liegeplatz", "Leinen"]


@pytest.mark.parametrize("title", ["Operation", "Definitions"])
@pytest.mark.parametrize(("text", "term", "meaning"), [
    ("“Owners’ meeting” means a meeting of all persons who own a flat.", "Owners’ meeting", "a meeting of all persons who own a flat"),
    ("‘Owners’ meeting’ means a meeting of all persons who own a flat.", "Owners’ meeting", "a meeting of all persons who own a flat"),
    ("“Ship’s agent” means a person who acts for the owner in a port.", "Ship’s agent", "a person who acts for the owner in a port"),
    ("A meeting is an “owners’ meeting” if all owners were invited.", "owners’ meeting", "if all owners were invited"),
    # the closing mark after an "s" looks like an apostrophe, and so does the possessive in the meaning
    ("‘goods’ means the seller’s wares;", "goods", "the seller’s wares"),
    ("The term 'proceeds' refers to the owner's income.", "proceeds", "the owner's income"),
])
def test_an_apostrophe_does_not_end_a_quoted_term(text, term, meaning, title):
    assert read(text, lang="en", title=title) == [(term, meaning)]


def test_many_apostrophes_take_no_time():
    start = time.perf_counter()
    assert read("Die 'a" + "'b" * 40 + " sind zu prüfen.") == [] and read("You don't, can't, won't, " * 20 + "and it's done.", lang="en") == []
    assert time.perf_counter() - start < 2  # doubled with every apostrophe once: hours for these


def test_each_of_two_quoted_terms_in_a_sentence_has_its_own_meaning_and_the_same_scope():
    out = extract("For the purposes of this section, “hull” means the body of a vessel, and “deck” means a platform which covers the hull.", lang="en")
    assert {d["term"]["original"]: (d["definiens"]["text"], d["scope"]["kind"]) for d in out["definitions"]} == {
        "hull": ("the body of a vessel", "section"), "deck": ("a platform which covers the hull", "section")}
    assert dict(read("„Rumpf“ bezeichnet den Körper eines Schiffes und „Deck“ bezeichnet eine Plattform.")) == {
        "Rumpf": "den Körper eines Schiffes", "Deck": "eine Plattform"}
    assert read("The notice must say that “hull” means the body and “deck” means the platform.", lang="en") == []
    # names given on the way are no second definition, and two names of one thing are one
    assert read("„Lager“ bezeichnet Räume, die auch als „Depot“ und „Halle“ bezeichnet werden, soweit sie überdacht sind.") == [
        ("Lager", "Räume, die auch als „Depot“ und „Halle“ bezeichnet werden, soweit sie überdacht sind")]
    assert read("“ship” or “vessel” means any craft used on water.", lang="en", title="Definitions") == [("ship", "any craft used on water")]


@pytest.mark.parametrize(("text", "expected", "status"), [
    ("In this Part a berth is a place where a vessel may lie.", ("berth", "a place where a vessel may lie"), "confirmed"),
    ("The person named in the register as the owner of a vessel is the “registered owner”.",
     ("registered owner", "The person named in the register as the owner of a vessel"), "confirmed"),
    ("The authority may set a rate per vessel (referred to in this Act as the “vessel rate”).", ("vessel rate", "rate per vessel"), "confirmed"),
    # the words do not say which of them the term stands for: for a person to settle
    ("The authority may charge an amount for each vessel (referred to in this Act as the “harbour due”).",
     ("harbour due", "The authority may charge an amount for each vessel"), "ambiguous"),
    ("A master may require a passenger to pay for a cabin, and a payment so required is called a “cabin charge”.",
     ("cabin charge", "A master may require a passenger to pay for a cabin"), "ambiguous"),
])
def test_english_acts_name_what_they_have_just_described(text, expected, status):
    out = extract(text, lang="en")["definitions"]
    assert [((d["term"]["original"], d["definiens"]["text"]), d["validation"]["status"]) for d in out] == [(expected, status)]


def test_a_quoted_label_and_a_reference_clause_are_no_definitions():
    assert read("The relevant mark is the “CE mark”.", "The mark required for lifts is the “CE mark”.",
                "In this section a reference to a vessel is a reference to its owner.", lang="en") == []


@pytest.mark.parametrize("text", [
    "The owner receives a document, which is called the “certificate”.",
    "If a person works on board, the person is called a “crew member”.",
    "The ship shall be called “Aurora”.",
    "In this Schedule the first column is the name of the substance.",
    "In this Annex the values are all given in metres.",
])
def test_a_name_or_a_remark_about_a_part_is_no_definition(text):
    assert read(text, lang="en") == []


def test_an_adjective_is_defined_in_small_letters_in_a_list():
    assert read("seetüchtig ist ein Schiff, für das ein gültiges Zeugnis vorliegt;", "Nur seetüchtige Schiffe dürfen auslaufen.") == [
        ("seetüchtig", "ein Schiff, für das ein gültiges Zeugnis vorliegt")]


@pytest.mark.parametrize("text", [
    "Zuschüsse können aus dem Förderplan Nachhaltige Häfen (FNH) gewährt werden.",
    "Tabellen gibt der Bund der Seeleute in Norddeutschland (BSN) heraus.",
    "Der Rat der Hafenbetreiber (RH) legt die Termine fest.",
])
def test_the_short_name_of_one_programme_or_body_is_no_definition(text):
    assert read(text) == []
