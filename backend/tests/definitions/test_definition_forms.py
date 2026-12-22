"""Sentence forms that define a term, and their counterparts that only look like one (`forms`, `abbreviations`,
`validation`). Every text is invented; the forms are general forms of legal and technical drafting."""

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


@pytest.mark.parametrize("text", [
    "Zuschüsse können aus dem Förderplan Nachhaltige Häfen (FNH) gewährt werden.",
    "Tabellen gibt der Bund der Seeleute in Norddeutschland (BSN) heraus.",
    "Der Rat der Hafenbetreiber (RH) legt die Termine fest.",
])
def test_the_short_name_of_one_programme_or_body_is_no_definition(text):
    assert read(text) == []
