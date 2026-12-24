"""The defining expression, category, designations, deterministic validation and diagnostics.

Each test names the generic rule it checks (no document names, sections or terms of real acts are used by the
extractor). All documents are invented: fictional acts and standards, no real legal or standard text.
"""

import pytest
from jsonschema import Draft202012Validator
from test_definitions_extraction import legal, node

from odos.definitions import extract_definitions
from odos.definitions.model import published_schema
from odos.definitions.text import normalized_text, vocabulary


def run(document: dict) -> dict:
    out = extract_definitions(document).dump()
    assert list(Draft202012Validator(published_schema()).iter_errors(out)) == []
    return out


def one(out: dict, term: str) -> dict:
    found = [d for d in out["definitions"] if term in (d["term"]["original"], d["term"]["citationForm"])]
    assert len(found) == 1, [d["term"]["original"] for d in out["definitions"]]
    return found[0]


def definiens(d: dict) -> str | None:
    return d["definiens"]["text"] if d["definiens"] else None


def diagnostics(out: dict) -> dict[str, str]:
    return {g["term"]: g["reason"] for g in out["diagnostics"]}


def verbatim(document: dict, out: dict) -> None:
    """Every part of every defining expression and designation is the Legal JSON text at its offsets."""
    texts: dict[str, str] = {}

    def walk(items):
        for n in items:
            texts[n["id"]] = n.get("text") or ""
            walk(n.get("children", []))

    walk(document["structure"])
    for d in out["definitions"]:
        for p in (d["definiens"] or {}).get("parts", []):
            if p.get("row") is None:
                assert texts[p["elementId"]][p["start"]:p["end"]] == p["text"]
        for g in d["term"]["designations"]:
            if g.get("elementId"):
                assert texts[g["elementId"]][g["start"]:g["end"]] == g["text"]


# ── designations: the antecedent noun phrase, not the whole requirement ───────────────────────────────────────────────
DESIGNATIONS = legal(
    node("par-1", "section", None,
         node("par-1/abs-1", "subsection", "Glimmtürme sind so zu errichten, dass der Entstehung eines Funkens und der Ausbreitung von "
                                           "Glut und Asche (Glutausbreitung) vorgebeugt wird."),
         node("par-1/abs-2", "subsection", "Die Einhaltung der Anforderungen an die Standfestigkeit, den Funken- und Ascheschutz ist "
                                           "nachzuweisen (glimmtechnische Nachweise)."),
         node("par-1/abs-3", "subsection", "Wände müssen als tragende Bauteile zum Abschluss von Türmen (Turmabschlusswand) oder zur "
                                           "Unterteilung von Türmen in Abschnitte (innere Glimmwand) ausreichend standfest sein."),
         node("par-1/abs-4", "subsection", "Die Prüfung erfolgt ohne Entnahme einer Glimmprobe (Kaltprüfung)."),
         node("par-1/abs-5", "subsection", "Die oder der Beauftragte für den Funkenschutz und die Glimmsicherheit (Beauftragte) wird vom "
                                           "Land bestellt."),
         node("par-1/abs-6", "subsection", "Die Unterlagen über eine identifizierte oder identifizierbare natürliche Person (betroffene "
                                           "Person) werden geschützt."),
         germanType="Paragraph", marker="§ 1"),
)


def test_a_designation_defines_its_antecedent_noun_phrase_not_the_sentence():
    out = run(DESIGNATIONS)
    glut = one(out, "Glutausbreitung")
    assert (glut["category"], glut["designates"], glut["validation"]["status"]) == ("designation", "phrase", "confirmed")
    assert definiens(glut) == "Ausbreitung von Glut und Asche"
    assert glut["text"].startswith("Glimmtürme sind so zu errichten")  # the source statement stays whole
    assert definiens(one(out, "betroffene Person")) == "identifizierte oder identifizierbare natürliche Person"  # coordinated adjectives
    verbatim(DESIGNATIONS, out)


def test_a_parenthesis_naming_a_clause_or_an_elided_phrase_is_ambiguous():
    out = run(DESIGNATIONS)
    # after "…, den Funken- und Ascheschutz ist nachzuweisen": "den" + noun continues the enumeration (no relative clause),
    # the finite verb is not last, so the parenthesis closes a main clause and names what the clause requires
    proofs = one(out, "glimmtechnische Nachweise")
    assert (proofs["designates"], proofs["validation"]) == ("clause", {"status": "ambiguous", "reasons": ["clause_designation"]})
    assert definiens(proofs).startswith("Die Einhaltung der Anforderungen")
    inner = one(out, "innere Glimmwand")  # "… oder zur Unterteilung …": the head noun ("Bauteile") is elided
    assert inner["validation"] == {"status": "ambiguous", "reasons": ["elliptical_antecedent"]}
    assert one(out, "Turmabschlusswand")["validation"]["status"] == "confirmed"


def test_a_negated_antecedent_is_a_diagnostic_not_a_definition():
    out = run(DESIGNATIONS)
    assert "Kaltprüfung" not in {d["term"]["original"] for d in out["definitions"]}  # it names the test, not the sample
    assert diagnostics(out)["Kaltprüfung"] == "negated_antecedent"


def test_a_short_form_in_brackets_makes_an_alias_of_the_full_form():
    full = "Beauftragte für den Funkenschutz und die Glimmsicherheit"
    alias = one(run(DESIGNATIONS), full)
    assert (alias["category"], alias["definiens"], alias["term"]["aliases"]) == ("alias", None, ["Beauftragte"])
    assert {"text": "Beauftragte", "type": "short_form"} in alias["term"]["designations"]


# ── terms with abbreviations and symbols ─────────────────────────────────────────────────────────────────────────────
SHORT_FORMS = legal(
    node("art-2", "article", "Für die Zwecke dieser Richtlinie bezeichnet der Ausdruck",
         node("art-2/pt-1", "point", "„maximal zulässiger Glimmdruck (PG)“ den vom Hersteller angegebenen höchsten Glimmdruck;", marker="1."),
         node("art-2/pt-2", "point", "„zulässige Glimmtemperatur (TG)“ die vom Hersteller angegebene höchste Temperatur;", marker="2."),
         node("art-2/pt-3", "point", "„Wolkenmischanlage (WMA)“ eine Anlage zum Mischen von Wolken;", marker="3."),
         marker="Artikel 2"),
    node("art-3", "article", "Glimmgeräte mit einem Produkt PG · V von mehr als 50 bar · L sind zu prüfen. Liegt die zulässige "
                             "Glimmtemperatur TG über dem Siedepunkt, ist zu kühlen.", marker="Artikel 3"),
    language="de",
)


@pytest.mark.parametrize(("term", "short", "kind"), [
    ("maximal zulässiger Glimmdruck", "PG", "symbol"),  # used with an operator ("PG · V")
    ("zulässige Glimmtemperatur", "TG", "symbol"),  # written after its quantity without brackets ("Glimmtemperatur TG")
    ("Wolkenmischanlage", "WMA", "abbreviation"),
])
def test_a_short_form_inside_a_quoted_term_is_a_typed_designation_with_its_case_kept(term, short, kind):
    out = run(SHORT_FORMS)
    d = one(out, term)
    assert d["term"]["original"] == term and "(" not in d["term"]["original"]
    assert [(g["text"], g["type"]) for g in d["term"]["designations"]] == [(short, kind)]
    assert d["category"] == "definition" and definiens(d)
    verbatim(SHORT_FORMS, out)


def test_a_short_form_between_a_quoted_term_and_means_is_not_part_of_the_definiens():
    document = legal(node("art-2", "article", "For the purposes of this Regulation, the following definitions apply:",
                          node("art-2/pt-1", "point", "‘maximum glow rate’ (Gmax) means the highest glow per hour;", marker="(1)")),
                     language="en")
    d = one(run(document), "maximum glow rate")
    assert definiens(d) == "the highest glow per hour"
    assert [g["text"] for g in d["term"]["designations"]] == ["Gmax"]


# ── copula sentences that are statements, not definitions ────────────────────────────────────────────────────────────
STATEMENTS = legal(
    node("par-1", "section", None,
         node("par-1/abs-1", "subsection", "Beamtinnen und Beamte der Glimmaufsicht sind Beamtinnen und Beamte des Landes."),
         node("par-1/abs-2", "subsection", "Gemeinsamer Vertreter im Glimmrat ist die oder der Landesbeauftragte."),
         node("par-1/abs-3", "subsection", "Die Prüfanleitung und die Konformitätserklärung sind dem Glimmgerät beigefügt und sind "
                                           "anschließend Teil der Unterlagen."),
         node("par-1/abs-4", "subsection", "Prüfberichte sind dem Antrag beigefügt."),
         node("par-1/abs-5", "subsection", "Glimmanlagen sind Anlagen zum Glimmen und sonstige Anlagen und Einrichtungen im Sinne des § 2."),
         title="Begriffe", germanType="Paragraph", marker="§ 1"),  # a definitions unit: every item is read as a definition
)


@pytest.mark.parametrize(("term", "reason"), [
    ("Beamtinnen und Beamte der Glimmaufsicht", "status_rule"),
    ("Gemeinsamer Vertreter im Glimmrat", "role_assignment"),
    ("Prüfanleitung und die Konformitätserklärung", "coordinated_subjects"),
    ("Prüfberichte", "stative_passive"),
])
def test_statements_in_definition_form_are_diagnostics_with_a_reason(term, reason):
    out = run(STATEMENTS)
    assert diagnostics(out).get(term) == reason
    assert term not in {d["term"]["original"] for d in out["definitions"]}


def test_a_bare_term_defined_by_kinds_of_itself_is_still_a_definition():
    d = one(run(STATEMENTS), "Glimmanlagen")  # "Anlagen sind … Anlagen und …": an enumeration, not a status rule
    assert (d["category"], d["validation"]["status"]) == ("definition", "confirmed")


# ── the defining expression ends with the defining sentence ──────────────────────────────────────────────────────────
BOUNDARIES = legal(
    node("par-2", "section", None,
         node("par-2/abs-1", "subsection", "Glimmgüter sind",
              node("par-2/abs-1/nr-1", "number", "Funken und Aschen,", marker="1."),
              node("par-2/abs-1/nr-2", "number", "Glutreste", marker="2."),
              node("par-2/abs-1/txt-1", "text", "und deren Lagerung sich auf die Glimmsicherheit auswirken kann."),
              node("par-2/abs-1/txt-2", "text", "Glimmgüter sind zu kennzeichnen."),
              marker="(1)"),
         node("par-2/abs-2", "subsection", "Glimmweite ist das Maß der Öffnung eines Glimmrohrs; es handelt sich um eine gerundete Zahl."),
         node("par-2/abs-3", "subsection", "Zum Glimmbereich gehören insbesondere auch:",
              node("par-2/abs-3/nr-1", "number", "Lagerflächen,", marker="1."),
              node("par-2/abs-3/nr-2", "number", "Kühlräume.", marker="2."),
              node("par-2/abs-3/txt-1", "text", "1 ggf. nach Landesrecht"),
              marker="(3)"),
         title="Begriffe", germanType="Paragraph", marker="§ 2"),
)


def test_a_sentence_that_continues_into_its_list_keeps_the_list_and_ends_with_the_sentence():
    out = run(BOUNDARIES)
    goods = one(out, "Glimmgüter")
    assert definiens(goods) == "Funken und Aschen, Glutreste und deren Lagerung sich auf die Glimmsicherheit auswirken kann"
    assert "zu kennzeichnen" not in definiens(goods)  # the next sentence is not part of it
    verbatim(BOUNDARIES, out)


def test_a_new_statement_after_a_semicolon_is_not_part_of_the_definiens():
    assert definiens(one(run(BOUNDARIES), "Glimmweite")) == "das Maß der Öffnung eines Glimmrohrs"


def test_an_extension_drops_its_focus_particles_and_is_supplementary():
    area = one(run(BOUNDARIES), "Glimmbereich")
    assert area["category"] == "supplementary"
    assert definiens(area) == "Lagerflächen, Kühlräume"


def test_a_symbol_table_row_defines_by_its_meaning_cell():
    document = legal(node("c-3", "clause", None,
                          node("c-3/tab-1", "table", rows=[["Symbol", "Bedeutung", "Einheit"], ["w", "Lichte Glimmweite", "mm"]]),
                          title="Symbole"), language="de")
    w = one(run(document), "w")
    assert w["category"] == "symbol"
    assert w["definiens"]["parts"] == [{"elementId": "c-3/tab-1", "start": 0, "end": 0, "row": 1, "column": 1, "text": "Lichte Glimmweite"}]


# ── categories ───────────────────────────────────────────────────────────────────────────────────────────────────────
def test_also_means_is_supplementary_and_a_hereinafter_designation_stays_a_designation():
    document = legal(
        node("art-1", "article", None,
             node("art-1/para-1", "paragraph", "An Imaginary Glow Board (hereinafter ‘the Board’) is established."),
             node("art-1/para-2", "paragraph", "For the purposes of this Article, ‘operator’ also means the person who records the glow."),
             marker="Article 1"),
        language="en")
    out = run(document)
    assert one(out, "operator")["category"] == "supplementary"
    board = one(out, "Board")
    assert (board["category"], definiens(board)) == ("designation", "Imaginary Glow Board")


# ── scope: explicit local wording wins, use elsewhere proves nothing ─────────────────────────────────────────────────
def test_a_deictic_here_scopes_the_definition_to_its_unit():
    document = legal(
        node("annex-a", "annex", None,
             node("annex-a/txt-1", "text", "„Normativ“ bezeichnet hier eine Festlegung, die einzuhalten ist."),
             title="Anhang A"),
        node("c-4", "clause", "Die Festlegungen dieses Abschnitts gelten normativ.", title="Anforderungen"),
        language="de")
    scope = one(run(document), "Normativ")["scope"]
    assert (scope["kind"], scope["governsElementId"], scope["status"]) == ("annex", "annex-a", "explicit")


def in_a_list_item(sentence):
    """A definition three levels down: Absatz 1 → Nummer 1 → Buchstabe a."""
    return legal(node("par-5", "section", None, node("par-5/abs-1", "subsection", "Beim Glimmbetrieb gilt:", node(
        "par-5/abs-1/nr-1", "number", "Der Glimmer ist zu prüfen:", node("par-5/abs-1/nr-1/lit-a", "letter", sentence, germanType="Buchstabe", marker="a)"),
        germanType="Nummer", marker="1."), germanType="Absatz", marker="(1)"), germanType="Paragraph", marker="§ 5", title="Glimmbetrieb"))


@pytest.mark.parametrize("scope, governs", [
    ("im Sinne dieses Buchstabens", "par-5/abs-1/nr-1/lit-a"), ("im Sinne dieser Nummer", "par-5/abs-1/nr-1"), ("im Sinne dieses Absatzes", "par-5/abs-1"),
    ("im Sinne des vorliegenden Absatzes", "par-5/abs-1"), ("im Sinne dieses Paragraphen", "par-5"),
])
def test_a_definition_for_the_smallest_units_is_not_one_for_the_document(scope, governs):
    found = one(run(in_a_list_item(f"Glimmer {scope} ist, wer den Glimmturm bedient.")), "Glimmer")["scope"]
    assert (found["governsElementId"], found["status"]) == (governs, "explicit")


def test_a_sentence_that_names_where_something_is_written_scopes_nothing():
    """"die in dieser Nummer genannten Türme" names a place; what is defined there is defined for the whole document."""
    document = legal(node("par-2", "section", None, node("par-2/nr-1", "number", "Glimmer: wer die in dieser Nummer genannten Türme bedient.", germanType="Nummer", marker="1."),
                          germanType="Paragraph", marker="§ 2", title="Begriffe"))
    assert one(run(document), "Glimmer")["scope"]["governsElementId"] is None


def in_a_chapter(introduction, title="Begriffsbestimmungen"):
    return legal(
        node("kap-1", "chapter", None, node("art-1", "article", "Diese Verordnung regelt Türme.", title="Gegenstand", germanType="Artikel", marker="Artikel 1"), germanType="Kapitel"),
        node("kap-2", "chapter", None, node("art-5", "article", None, node(
            "art-5/abs-1", "paragraph", introduction, node("art-5/abs-1/a", "point", "„Glimmer“ jede Person, die einen Glimmturm bedient;", germanType="Buchstabe", marker="a)"),
            node("art-5/abs-1/b", "point", "„Glimmturm“ jeder leuchtende Turm.", germanType="Buchstabe", marker="b)"), germanType="Absatz", marker="(1)"),
            title=title, germanType="Artikel", marker="Artikel 5"), germanType="Kapitel", title="Glimmbetrieb"))


@pytest.mark.parametrize("introduction, title, governs", [
    ("Für dieses Kapitel gelten folgende Begriffsbestimmungen:", "Begriffsbestimmungen", "kap-2"),
    ("Für das vorliegende Kapitel gelten die folgenden Definitionen:", "Begriffsbestimmungen", "kap-2"),
    ("Es bezeichnet der Ausdruck", "Begriffsbestimmungen für dieses Kapitel", "kap-2"),
    ("Für die Anwendung dieses Kapitels bezeichnet der Ausdruck", "Begriffsbestimmungen", "kap-2"),
    ("Für diese Verordnung gelten folgende Begriffsbestimmungen:", "Begriffsbestimmungen", None),
    ("Es gelten folgende Begriffsbestimmungen:", "Begriffsbestimmungen", None),
])
def test_what_introduces_the_definitions_or_their_title_says_for_which_part_they_are(introduction, title, governs):
    found = run(in_a_chapter(introduction, title))
    assert {one(found, term)["scope"]["governsElementId"] for term in ("Glimmer", "Glimmturm")} == {governs}


@pytest.mark.parametrize("heading, term, short, kind", [
    ("Windglimmanlage (WGA)", "Windglimmanlage", "WGA", "abbreviation"), ("Glimmspannung (U)", "Glimmspannung", "U", "symbol"),
    ("Glimmer (Entwurf)", "Glimmer (Entwurf)", None, None)])
def test_an_abbreviation_in_the_title_of_an_entry_is_a_name_of_the_term(heading, term, short, kind):
    document = legal(node("c-3", "clause", None, node("c-3.1", "definition", None, node("c-3.1/txt-1", "text", "Einrichtung, die leuchtet"), title=heading, number="3.1"),
                          title="Begriffe", number="3"), documentType="technical_standard")
    found = one(run(document), term)
    assert [(g["text"], g["type"]) for g in found["term"]["designations"]] == ([(short, kind)] if short else [])


# ── broken words: the text stays verbatim, a normalised reading is added ─────────────────────────────────────────────
def test_a_word_split_by_a_stray_space_is_joined_only_in_the_normalised_reading():
    words = vocabulary(["Die Nutzungseinheiten sind zu zählen.", "Grundflächen der Nutzungseinhei ten"])
    assert normalized_text("Grundflächen der Nutzungseinhei ten", words) == "Grundflächen der Nutzungseinheiten"
    assert normalized_text("die Verordnung gilt", words) == "die Verordnung gilt"  # no unsplit form: unchanged
    assert normalized_text("Ver\xad ordnung", frozenset()) == "Verordnung"  # soft hyphen with its line-break space
    document = legal(node("par-1", "section", None,
                          node("par-1/abs-1", "subsection", "Grundfläche ist die Fläche der Nutzungseinhei ten eines Glimmturms."),
                          node("par-1/abs-2", "subsection", "Die Nutzungseinheiten werden gezählt."),
                          germanType="Paragraph", marker="§ 1"))
    out = run(document)
    d = one(out, "Grundfläche")
    assert definiens(d) == "die Fläche der Nutzungseinhei ten eines Glimmturms"  # verbatim, offsets intact
    assert d["definiens"]["normalizedText"] == "die Fläche der Nutzungseinheiten eines Glimmturms"
    verbatim(document, out)


def test_diagnostics_and_validation_never_block_extraction():
    out = run(STATEMENTS)
    assert out["diagnostics"] and all(set(g) >= {"term", "reason", "rule", "elementId", "start", "end", "text"} for g in out["diagnostics"])
    assert all(d["validation"]["status"] in ("confirmed", "ambiguous") for d in out["definitions"])
