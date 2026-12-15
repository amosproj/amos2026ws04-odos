"""Final semantic corrections of the definition extraction: what a formula result means, statement ownership, branches
of deemings, designations of durations and actions, cited and annex scopes, and context that reaches the primary term.

Each test names the generic pattern it checks. Every document here is invented: no term, provision number, formula or
symbol of a real act, standard or benchmark document is used."""

import pytest
from test_definitions_extraction import legal, node
from test_definitions_quality import definiens, diagnostics, one, run, verbatim

from odos.definitions import patterns
from odos.definitions.context import participle_of
from odos.definitions.structure import Document


def par(*subsections: dict, eid: str = "par-1", marker: str = "§ 1", title: str | None = None) -> dict:
    return node(eid, "section", None, *subsections, germanType="Paragraph", marker=marker, **({"title": title} if title else {}))


def context(d: dict, type_: str) -> list[dict]:
    return [c for c in d["context"] if c["type"] == type_]


def qualifications(d: dict) -> list[tuple[str, str]]:
    return [(q["kind"], q["text"]) for q in d["qualifications"]]


def scope(d: dict) -> tuple[str, str | None, str]:
    return d["scope"]["kind"], d["scope"]["governsElementId"], d["scope"]["status"]


# ── formulas: the quantity a result symbol stands for ─────────────────────────────────────────────────────────────────
QUANTITY = legal(
    par(node("par-1/abs-1", "subsection", "Die Leuchtgüte ist das Maß für die Helligkeit eines Leuchtpunkts.", marker="(1)"),
        title="Begriffsbestimmungen"),
    par(node("par-3/abs-1", "subsection", "Die Leuchtgüte ζ wird als Quotient aus Helligkeit H und Fläche A berechnet: ζ = H / A.", marker="(1)"),
        node("par-3/abs-2", "subsection", "Ein Leuchtpunkt gilt als hell, wenn seine Leuchtgüte mindestens 0,8 beträgt.", marker="(2)"),
        eid="par-3", marker="§ 3"))


def test_a_named_result_symbol_means_its_quantity_and_keeps_its_equation_as_context():
    out = run(QUANTITY)
    zeta = one(out, "ζ")
    assert (zeta["category"], definiens(zeta)) == ("symbol", "Die Leuchtgüte")  # not the equation, not "… wird als Quotient"
    assert [(g["text"], g["type"]) for g in zeta["term"]["designations"]] == [("Leuchtgüte", "full_form")]
    assert [c["text"] for c in context(zeta, "formula")] == ["ζ = H / A"]
    assert [(c["text"], c["symbol"]) for c in context(zeta, "result_symbol")] == [("ζ = H / A", "ζ")]
    assert scope(zeta) == ("paragraph", "par-3/abs-1", "inferred")  # local to the provision of its equation
    verbatim(QUANTITY, out)


def test_a_symbol_named_after_a_defined_term_denotes_it_and_uses_go_to_that_term():
    out = run(QUANTITY)
    term, zeta = one(out, "Leuchtgüte"), one(out, "ζ")
    assert [c["targetDefinitionId"] for c in context(zeta, "denotes")] == [term["id"]]
    assert [c["targetDefinitionId"] for c in context(one(out, "hell"), "uses_definition")] == [term["id"]]  # once, not also ζ
    assert context(term, "uses_definition") == []  # no circle through the symbol that carries its name


def test_a_quantity_named_only_with_its_symbol_is_used_by_its_name():
    doc = legal(par(node("par-3/abs-1", "subsection", "Die Leuchtgüte ζ wird nach der Formel ζ = H / A berechnet.", marker="(1)"),
                    node("par-3/abs-2", "subsection", "Ein Leuchtpunkt gilt als hell, wenn seine Leuchtgüte mindestens 0,8 beträgt.", marker="(2)"),
                    eid="par-3", marker="§ 3"))
    out = run(doc)
    assert [c["targetDefinitionId"] for c in context(one(out, "hell"), "uses_definition")] == [one(out, "ζ")["id"]]


# ── statement ownership ───────────────────────────────────────────────────────────────────────────────────────────────
def test_a_definition_in_an_ordinary_provision_owns_its_further_branch_and_its_exclusion_and_no_other_term_inherits_them():
    doc = legal(par(
        node("par-1/abs-1", "subsection", "Ein Leuchtpunkt ist eine Lampe, die dauerhaft leuchtet.", marker="(1)"),
        node("par-1/abs-2", "subsection", "Ein ruhender Leuchtpunkt ist ein Leuchtpunkt, der seine Lage nicht ändert. Als ruhender Leuchtpunkt gilt "
                                          "auch ein Leuchtpunkt, der höchstens einmal im Jahr versetzt wird. Ein Leuchtpunkt auf einem Fahrzeug "
                                          "ist kein ruhender Leuchtpunkt.", marker="(2)")))
    out = run(doc)
    resting = one(out, "ruhender Leuchtpunkt")
    assert definiens(resting) == "ein Leuchtpunkt, der seine Lage nicht ändert"
    assert qualifications(resting) == [
        ("supplementary", "Als ruhender Leuchtpunkt gilt auch ein Leuchtpunkt, der höchstens einmal im Jahr versetzt wird"),
        ("exclusion", "Ein Leuchtpunkt auf einem Fahrzeug ist kein ruhender Leuchtpunkt")]
    plain = one(out, "Leuchtpunkt")
    assert qualifications(plain) == [] and context(plain, "exclusion") == []
    verbatim(doc, out)


def test_labelled_items_after_an_open_sentence_complete_its_definition_and_the_next_sentence_does_not():
    doc = legal(node("c-5", "clause", None, node("c-5/c-5_3", "clause", None,
                     node("c-5/c-5_3/txt-1", "text", "Eine gesperrte Lampe ist eine Lampe, die"),
                     node("c-5/c-5_3/li-a", "listItem", "gegen unbefugtes Öffnen gesichert ist und", marker="a)"),
                     node("c-5/c-5_3/li-b", "listItem", "ein Sperrzeichen trägt.", marker="b)"),
                     node("c-5/c-5_3/txt-2", "text", "Die Sperrung ist jährlich zu prüfen."), marker="5.3", title="Sperrung"),
                     marker="5", title="Betrieb"))  # fmt: skip
    out = run(doc)
    d = one(out, "gesperrte Lampe")
    assert definiens(d) == "eine Lampe, die gegen unbefugtes Öffnen gesichert ist und ein Sperrzeichen trägt"
    assert d["text"] == "Eine gesperrte Lampe ist eine Lampe, die gegen unbefugtes Öffnen gesichert ist und ein Sperrzeichen trägt."
    verbatim(doc, out)


@pytest.mark.parametrize(("document", "term", "meaning", "components"), [
    (legal(par(node("par-1/abs-1", "subsection", "Freiraum ist ein Bereich ohne Lampen, einschließlich der Zugänge, aber ausgenommen die "
                                                 "Wartungsgänge.", marker="(1)"), title="Begriffsbestimmungen")),
     "Freiraum", "ein Bereich ohne Lampen", [("inclusion", "einschließlich der Zugänge"), ("exception", "ausgenommen die Wartungsgänge")]),
    (legal(node("c-3", "clause", None, node("c-3/c-3_1", "definition", None, node(
        "c-3/c-3_1/txt-1", "text", "region containing no lamp, including access ways but excluding service aisles"), title="clear zone"),
        title="Terms and definitions", marker="3"), language="en"),
     "clear zone", "region containing no lamp", [("inclusion", "including access ways"), ("exception", "excluding service aisles")]),
])  # fmt: skip
def test_an_inclusion_and_an_exception_joined_by_an_adversative_are_two_components_outside_the_definiens(document, term, meaning, components):
    d = one(run(document), term)
    assert (definiens(d), qualifications(d)) == (meaning, components)


def test_a_predicate_that_only_says_who_is_not_meant_is_an_exclusion_and_no_definiens():
    doc = legal(par(node("par-1/abs-1", "subsection", "Zuverlässig im Sinne dieses Absatzes ist insbesondere nicht, wer in den letzten fünf "
                                                      "Jahren eine Lampe ohne Erlaubnis betrieben hat.", marker="(1)", germanType="Absatz")))
    d = one(run(doc), "Zuverlässig")
    assert (d["definiens"], d["validation"]) == (None, {"status": "ambiguous", "reasons": ["missing_definiens"]})
    assert qualifications(d) == [("exclusion", "insbesondere nicht, wer in den letzten fünf Jahren eine Lampe ohne Erlaubnis betrieben hat")]


# ── deemings: further classes, re-classification ──────────────────────────────────────────────────────────────────────
EXTENSIONS = legal(node("art-2", "article", None,
                        node("art-2/para-1", "paragraph", "„Leuchtturm“ bezeichnet ein Bauwerk, das ein Leuchtfeuer trägt.", marker="(1)"),
                        node("art-2/para-2", "paragraph", "Hebebühnen, die ein Leuchtfeuer tragen, aber nicht fest stehen, gelten ebenfalls als "
                                                          "Leuchttürme im Sinne dieser Verordnung.", marker="(2)"),
                        node("art-2/para-3", "paragraph", "Die Anzeige gilt auch als Antrag.", marker="(3)"),
                        node("art-2/para-4", "paragraph", "Sie gelten ferner als Bauwerke.", marker="(4)"), marker="Artikel 2"))  # fmt: skip


def test_a_further_class_deemed_to_be_the_term_is_a_supplementary_record_that_extends_its_definition():
    out = run(EXTENSIONS)
    extension = one(out, "Leuchttürme")
    assert (extension["category"], extension["method"]) == ("supplementary", ["also-deemed"])
    assert definiens(extension) == "Hebebühnen, die ein Leuchtfeuer tragen, aber nicht fest stehen"
    assert (extension["scope"]["status"], extension["scope"]["phrase"]) == ("explicit", "im Sinne dieser Verordnung")
    tower = one(out, "Leuchtturm")
    assert [c["targetDefinitionId"] for c in context(extension, "extends")] == [tower["id"]]
    assert len(context(tower, "supplementary_definition")) == 1  # and the definition still names the sentence
    verbatim(EXTENSIONS, out)


def test_a_fiction_about_one_definite_thing_and_a_pronoun_without_antecedent_are_no_definitions():
    assert sorted(d["term"]["original"] for d in run(EXTENSIONS)["definitions"]) == ["Leuchtturm", "Leuchttürme"]


def test_english_further_classes_and_re_classification():
    doc = legal(node("art-2", "article", None,
                     node("art-2/para-1", "paragraph", "‘beacon network’ means two or more beacons operated together.", marker="1."),
                     node("art-2/para-2", "paragraph", "Networks operated across a border also count as beacon networks.", marker="2."),
                     node("art-2/para-3", "paragraph", "Where a private body operates a beacon for a public authority, it is to that extent a "
                                                       "public operator within the meaning of this Regulation.", marker="3."),
                     marker="Article 2"), language="en")  # fmt: skip
    out = run(doc)
    assert definiens(one(out, "beacon networks")) == "Networks operated across a border"
    operator = one(out, "public operator")
    assert (operator["category"], definiens(operator)) == ("supplementary", "Where a private body operates a beacon for a public authority")
    assert operator["scope"]["phrase"] == "within the meaning of this Regulation"


def test_what_a_fronted_condition_describes_is_classified_under_the_term_with_the_stated_scope():
    doc = legal(par(node("par-1/abs-1", "subsection", "Private Stellen sind natürliche Personen und Gesellschaften.", marker="(1)"),
                    node("par-1/abs-2", "subsection", "Nimmt eine private Stelle hoheitliche Aufgaben der Leuchtverwaltung wahr, ist sie insoweit "
                                                      "öffentliche Stelle im Sinne dieses Gesetzes.", marker="(2)"), title="Begriffsbestimmungen"))
    out = run(doc)
    public = one(out, "öffentliche Stelle")
    assert (public["category"], public["method"]) == ("supplementary", ["classified-as"])
    assert definiens(public) == "Nimmt eine private Stelle hoheitliche Aufgaben der Leuchtverwaltung wahr"
    assert (public["scope"]["status"], public["scope"]["phrase"]) == ("explicit", "im Sinne dieses Gesetzes")
    assert [c["targetDefinitionId"] for c in context(public, "uses_definition")] == [one(out, "Private Stellen")["id"]]
    verbatim(doc, out)


def test_a_closing_sentence_with_a_role_of_its_own_is_not_a_further_item_of_the_condition_list_before_it():
    doc = legal(par(node("par-2/abs-1", "subsection", "Vereine, die Türme pflegen, gelten als Turmstellen, wenn",
                         node("par-2/abs-1/nr-1", "number", "sie eingetragen sind oder", marker="1."),
                         node("par-2/abs-1/nr-2", "number", "ihnen ein Turm gehört.", marker="2."),
                         node("par-2/abs-1/txt-1", "text", "Andernfalls gelten sie als Turmfreunde."), marker="(1)"),
                    eid="par-2", marker="§ 2", title="Begriffsbestimmungen"))
    out = run(doc)
    assert qualifications(one(out, "Turmstellen")) == [("condition", "sie eingetragen sind"), ("condition", "ihnen ein Turm gehört"),
                                                      ("complementary", "Andernfalls gelten sie als Turmfreunde")]
    friends = one(out, "Turmfreunde")  # "sie": the class the deeming before it names, from the element above
    assert (definiens(friends), friends["validation"]["status"]) == ("Vereine, die Türme pflegen", "confirmed")
    assert friends["provenance"]["anchorElementId"] == "par-2/abs-1/txt-1"
    verbatim(doc, out)


def test_the_evidence_of_an_extension_is_the_sentence_that_extends_not_the_meaning_it_takes_from_the_sentence_before():
    doc = legal(par(node("par-2/abs-1", "subsection", "Turmfreunde sind Personen, die einen Turm fördern.", marker="(1)"),
                    node("par-2/abs-2", "subsection", "Vereine, die Türme pflegen, gelten als Turmstellen, wenn sie eingetragen sind. Andernfalls gelten "
                                                      "sie als Turmfreunde.", marker="(2)"),
                    eid="par-2", marker="§ 2", title="Begriffsbestimmungen"))
    out = run(doc)
    friends = next(d for d in out["definitions"] if d["term"]["original"] == "Turmfreunde" and d["category"] == "supplementary")
    assert definiens(friends) == "Vereine, die Türme pflegen"
    assert [c["text"] for c in context(friends, "extends")] == ["Andernfalls gelten sie als Turmfreunde."]


# ── designations ──────────────────────────────────────────────────────────────────────────────────────────────────────
DESIGNATED = legal(par(
    node("par-1/abs-1", "subsection", "Der Betreiber bewahrt die Messdaten zehn Jahre auf (Aufbewahrungsfrist).", marker="(1)"),
    node("par-1/abs-2", "subsection", "Die Prüfstelle prüft das Muster ohne Zerlegung der Lampe (zerstörungsfreie Prüfung).", marker="(2)"),
    node("par-1/abs-3", "subsection", "Zuständige Leuchtstelle ist das Amt für Leuchtwesen (Leuchtamt).", marker="(3)")))


def test_a_designation_of_a_span_of_time_designates_the_stated_duration():
    d = one(run(DESIGNATED), "Aufbewahrungsfrist")
    assert (d["category"], d["designates"], definiens(d), d["validation"]["status"]) == ("designation", "phrase", "zehn Jahre", "confirmed")


def test_a_designation_of_an_action_designates_what_is_done_not_who_does_it():
    d = one(run(DESIGNATED), "zerstörungsfreie Prüfung")
    assert (d["designates"], definiens(d)) == ("clause", "prüft das Muster ohne Zerlegung der Lampe")
    assert d["validation"] == {"status": "ambiguous", "reasons": ["clause_designation"]}


def test_a_second_name_of_the_defined_entity_is_its_designation_and_no_definition_of_its_own():
    out = run(DESIGNATED)
    assert [d["term"]["original"] for d in out["definitions"] if "Leucht" in d["term"]["original"]] == ["Zuständige Leuchtstelle"]
    office = one(out, "Zuständige Leuchtstelle")
    assert [g["text"] for g in office["term"]["designations"]] == ["Leuchtamt"] and office["term"]["aliases"] == ["Leuchtamt"]
    assert diagnostics(out)["Leuchtamt"] == "designation_of_other"
    verbatim(DESIGNATED, out)


# ── scopes ────────────────────────────────────────────────────────────────────────────────────────────────────────────
def test_a_term_defined_for_a_cited_provision_governs_that_provision():
    doc = legal(node("annex-1", "annex", None,
                     node("annex-1/h-4", "heading", None,
                          node("annex-1/h-4/pt-4.1", "point", "Werkstoffe müssen",
                               node("annex-1/h-4/pt-4.1/pt-a", "point", "ausreichend hell sein;", marker="a)", germanType="Buchstabe"),
                               node("annex-1/h-4/pt-4.1/pt-b", "point", "dauerhaft sein.", marker="b)", germanType="Buchstabe"),
                               marker="4.1.", germanType="Nummer"), marker="4.", title="Werkstoffe", germanType="Nummer"),
                     node("annex-1/h-7", "heading", None,
                          node("annex-1/h-7/txt-1", "text", "Ein Werkstoff gilt als ausreichend hell im Sinne von Nummer 4.1 Buchstabe a, wenn "
                                                            "seine Leuchtkraft mindestens 14 Einheiten beträgt."),
                          node("annex-1/h-7/txt-2", "text", "Ein Antrag gilt als nicht gestellt, wenn die Gebühr fehlt."),
                          marker="7.", title="Kennwerte", germanType="Nummer"), marker="ANHANG I", title="Anforderungen", germanType="Anhang"))  # fmt: skip
    out = run(doc)
    assert [d["term"]["original"] for d in out["definitions"]] == ["ausreichend hell"]  # "nicht gestellt" is no term
    bright = one(out, "ausreichend hell")
    assert definiens(bright) == "wenn seine Leuchtkraft mindestens 14 Einheiten beträgt"
    assert scope(bright) == ("paragraph", "annex-1/h-4/pt-4.1/pt-a", "explicit")
    assert (bright["scope"]["basis"], bright["scope"]["phrase"]) == ("text", "im Sinne von Nummer 4.1 Buchstabe a")
    assert [(r["text"], r["targetElementId"], r["status"]) for r in bright["references"]] == [
        ("Nummer 4.1 Buchstabe a", "annex-1/h-4/pt-4.1/pt-a", "resolved")]


UNITS = legal(
    node("art-6", "article", None, node("art-6/txt-1", "text", "Die Hersteller prüfen jedes Muster."),
         node("art-6/txt-2", "text", "Für die Zwecke dieses Anhangs ist ein abgedecktes Muster eine Lampe, deren Schirm geschlossen bleibt."),
         marker="Artikel 6", germanType="Artikel"),
    node("annex-2", "annex", None,
         node("annex-2/txt-1", "text", "Für die Zwecke dieses Anhangs ist ein offenes Muster eine Lampe, deren Schirm fehlt."),
         marker="ANHANG II", germanType="Anhang"),
    node("annex-3", "annex", None, node("annex-3/h-3", "heading", None, node("annex-3/h-3/h-3.1", "heading", None,
         node("annex-3/h-3/h-3.1/pt-1", "point", "Für die Zwecke dieses Abschnitts gelten folgende Begriffsbestimmungen:",
              node("annex-3/h-3/h-3.1/pt-1/pt-a", "point", "„Fahrer“ bezeichnet eine Person, die eine Lampe führt;", marker="a)"),
              node("annex-3/h-3/h-3.1/pt-1/pt-b", "point", "„Träger“ bezeichnet eine Person, die eine Lampe trägt.", marker="b)"), marker="3.1.1."),
         marker="3.1.", title="Allgemeines", germanType="Nummer"), marker="3.", title="Bewegliche Lampen", germanType="Nummer"),
         marker="ANHANG III", germanType="Anhang"))  # fmt: skip


def test_a_scope_that_names_an_annex_governs_the_annex_and_never_a_text_of_another_unit():
    out = run(UNITS)
    assert scope(one(out, "offenes Muster")) == ("annex", "annex-2", "explicit")
    # the phrase names an annex, but the text stands in an article (the structure has no annex around it): stated and open
    covered = one(out, "abgedecktes Muster")
    assert scope(covered) == ("annex", None, "unresolved") and covered["scope"]["phrase"] == "Für die Zwecke dieses Anhangs"


def test_dieses_abschnitts_in_an_annex_is_its_numbered_section_not_the_definition_item():
    out = run(UNITS)
    assert scope(one(out, "Fahrer")) == scope(one(out, "Träger")) == ("section", "annex-3/h-3", "explicit")


# ── context that reaches the primary term ─────────────────────────────────────────────────────────────────────────────
def test_an_exclusion_stated_with_the_participle_of_an_action_term_belongs_to_that_term_too():
    doc = legal(node("art-2", "article", None,
                     node("art-2/pt-1", "point", "„Bereitstellung im Hof“ bezeichnet jede Abgabe einer Lampe zur Verwendung im Hof;", marker="1."),
                     node("art-2/pt-2", "point", "„Gerät“ bezeichnet eine Lampe oder einen Schirm.", marker="2."),
                     marker="Artikel 2", title="Begriffsbestimmungen"),
                node("art-3", "article", None,
                     node("art-3/txt-1", "text", "Bausätze, die von Bastlern zusammenzubauen sind, gelten nicht als im Hof bereitgestellte Geräte."),
                     node("art-3/txt-2", "text", "Im Hof gelagerte Geräte sind zu kennzeichnen."), marker="Artikel 3"))  # fmt: skip
    out = run(doc)
    sentence = "Bausätze, die von Bastlern zusammenzubauen sind, gelten nicht als im Hof bereitgestellte Geräte."
    assert [c["text"] for c in context(one(out, "Bereitstellung im Hof"), "exclusion")] == [sentence]
    assert [c["text"] for c in context(one(out, "Gerät"), "exclusion")] == [sentence]  # the class it is said of keeps it


@pytest.mark.parametrize(("word", "verb", "expected"), [
    ("bereitgestellte", "bereitstell", True), ("bereitgestellt", "bereitstell", True), ("verwendeten", "verwend", True),
    ("bereitstellen", "bereitstell", False), ("Bereitstellung", "bereitstell", False), ("gestellte", "bereitstell", False)])
def test_the_weak_participle_of_an_action_noun_s_verb(word, verb, expected):
    assert participle_of(word, verb) is expected


# ── navigation and shared primitives the simplifications rely on ──────────────────────────────────────────────────────
def test_sibling_navigation_is_nearest_first_and_empty_at_the_edges():
    d = Document(UNITS)
    assert d.following_siblings("art-6/txt-1") == ["art-6/txt-2"] and d.following_siblings("art-6/txt-2") == []
    assert d.preceding_siblings("annex-3") == ["annex-2", "art-6"] and d.preceding_siblings("art-6") == []  # top level too
    assert d.following_siblings("unknown") == d.preceding_siblings("unknown") == []


def test_following_items_are_dash_items_or_labelled_items_after_a_text_that_is_no_item():
    d = Document(legal(node("c-1", "clause", None,
                            node("c-1/txt-1", "text", "Eine Lampe ist gesperrt, wenn sie"),
                            node("c-1/li-a", "listItem", "verriegelt ist und", marker="a)"),
                            node("c-1/li-b", "listItem", "ein Zeichen trägt.", marker="b)"),
                            node("c-1/txt-2", "text", "Zu prüfen sind"), node("c-1/txt-3", "text", "— der Schirm,"),
                            node("c-1/txt-4", "text", "— der Sockel."), node("c-1/txt-5", "text", "Die Prüfung ist zu dokumentieren."))))  # fmt: skip
    assert d.following_items("c-1/txt-1") == ["c-1/li-a", "c-1/li-b"]
    assert d.following_items("c-1/li-a") == []  # an item does not open the items after it
    assert d.following_items("c-1/txt-2") == ["c-1/txt-3", "c-1/txt-4"] and d.following_items("c-1/txt-4") == []


@pytest.mark.parametrize(("sentence", "rule", "meaning"), [
    ("Im Sinne dieser Vor\xad schrift ist Klangraum ein Raum, der dem Lagern von Glimmsteinen dient.", "im-sinne-pre", "ein Raum,"),
    ("2 Bei der Glimmprüfung handelt es sich um das Ver\xad fahren zur Messung des Glimmdrucks.", "handelt-es-sich", "das Ver\xad fahren"),
])
def test_the_pattern_that_finds_a_definition_says_where_its_meaning_starts_in_the_verbatim_sentence(sentence, rule, meaning):
    hit = next(h for h in patterns.embedded(sentence, "de", inside_unit=False) if h.rule == rule)
    assert hit.after is not None and sentence[hit.after:].startswith(meaning)  # offsets of the sentence as written


def test_copula_rules_are_one_family_for_definiens_and_validation():
    assert {"copula", "copula-lenient", "im-sinne", "im-sinne-pre", "in-this-clause"} <= patterns.COPULA_RULES


# ── the term's own name, printed sentence numbers and annotated parentheses ───────────────────────────────────────────
def test_the_name_of_a_term_uses_the_definition_of_its_head_and_not_a_record_that_only_deems_something_to_be_it():
    doc = legal(par(node("par-1/abs-1", "subsection", "Turmstellen sind Stellen, die Leuchttürme betreiben.", marker="(1)"),
                    node("par-1/abs-2", "subsection", "Öffentliche Turmstellen des Bundes sind die Behörden des Bundes, die Leuchttürme "
                                                      "betreiben.", marker="(2)"),
                    node("par-1/abs-3", "subsection", "Nimmt eine private Stelle hoheitliche Aufgaben der Turmverwaltung wahr, ist sie "
                                                      "insoweit öffentliche Turmstelle im Sinne dieses Gesetzes.", marker="(3)"),
                    title="Begriffsbestimmungen"))
    out = run(doc)
    federal, heads = one(out, "Öffentliche Turmstellen des Bundes"), one(out, "Turmstellen")
    assert one(out, "öffentliche Turmstelle")["category"] == "supplementary"
    assert [(c["text"], c["targetDefinitionId"]) for c in context(federal, "uses_definition")] == [("Turmstellen", heads["id"])]


def test_a_printed_sentence_number_is_no_part_of_a_component_of_the_statement():
    doc = legal(par(node("par-1/abs-1", "subsection", "1 Leuchtbojen sind schwimmende Träger eines Leuchtfeuers. 2 Treibende Netze sind "
                                                      "keine Leuchtbojen.", marker="(1)"), title="Begriffsbestimmungen"))
    out = run(doc)
    assert qualifications(one(out, "Leuchtbojen")) == [("exclusion", "Treibende Netze sind keine Leuchtbojen")]
    verbatim(doc, out)


def test_a_parenthesis_with_a_footnote_reference_of_its_own_names_a_variant_and_no_designation():
    text = "Die Aufsicht kann auf kreisangehörige Gemeinden (Turmbezirke) widerruflich übertragen werden."
    note = {"id": "fn-1", "marker": "3", "text": "nach Landesrecht", "references": [{"elementId": "par-2/abs-1", "offset": text.index(")")}]}
    plain = legal(par(node("par-2/abs-1", "subsection", text, marker="(1)"), eid="par-2", marker="§ 2"))
    assert [d["term"]["original"] for d in run(plain)["definitions"]] == ["Turmbezirke"]
    out = run({**plain, "footnotes": [note]})  # "(Turmbezirke³)": the note qualifies the word
    assert out["definitions"] == [] and diagnostics(out) == {"Turmbezirke": "variant_qualifier"}
    elsewhere = {**note, "references": [{"elementId": "par-2/abs-1", "offset": len(text) - 1}]}  # a mark at the end of the sentence
    assert [d["term"]["original"] for d in run({**plain, "footnotes": [elsewhere]})["definitions"]] == ["Turmbezirke"]
