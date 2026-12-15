"""Definition families beyond the classic "X ist …" / "„X“ bezeichnet …" forms.

Each test names the generic linguistic or structural pattern it checks. No document names, section numbers, terms,
formulas or variables of real acts or standards are used by the extractor; every document here is invented.
"""

from test_definitions_extraction import legal, node
from test_definitions_quality import definiens, diagnostics, one, run, verbatim


def paragraph(*sentences: str, language: str = "de") -> dict:
    """One numbered provision with one subsection per sentence."""
    return legal(node("par-1", "section", None, *[node(f"par-1/abs-{k}", "subsection", s) for k, s in enumerate(sentences, 1)],
                      germanType="Paragraph", marker="§ 1"), language=language)


def terms(out: dict) -> list[str]:
    return [d["term"]["original"] for d in out["definitions"]]


# ── scoped and inverted definitions ───────────────────────────────────────────────────────────────────────────────────
SCOPED = paragraph(
    "Im Sinne dieser Vorschrift sind Klangräume Räume, die dem Lagern von Glimmsteinen dienen.",
    "Im Sinne dieses Abschnitts ist ein Klangspeicher dicht, wenn kein Glimmgas austritt.",
    "Als Glimmwand wird eine Wand aus Glimmstein bezeichnet.",
    "Eine Wand aus Funkenstein wird als Funkenwand bezeichnet.",
)


def test_an_inverted_scoped_definition_names_the_term_before_its_genus():
    out = run(SCOPED)
    d = one(out, "Klangräume")
    assert (d["category"], definiens(d)) == ("definition", "Räume, die dem Lagern von Glimmsteinen dienen")
    assert (d["scope"]["kind"], d["scope"]["status"]) == ("paragraph", "explicit")  # "dieser Vorschrift": the provision it stands in
    verbatim(SCOPED, out)


def test_an_adjective_is_defined_by_its_condition():
    out = run(SCOPED)
    d = one(out, "dicht")
    assert (d["category"], definiens(d)) == ("definition", "wenn kein Glimmgas austritt")
    # "dieses Abschnitts" in a document without such a division: the scope is stated, but no element governs it
    assert (d["scope"]["kind"], d["scope"]["governsElementId"], d["scope"]["status"]) == ("section", None, "unresolved")


def test_unquoted_als_bezeichnet_in_both_word_orders():
    out = run(SCOPED)
    assert definiens(one(out, "Glimmwand")) == "eine Wand aus Glimmstein"
    assert definiens(one(out, "Funkenwand")) == "Eine Wand aus Funkenstein"


ENGLISH_SCOPED = paragraph(
    "Sparkle device, as used in this annex, means any device that emits sparks.",
    "Glow toy, as used in this annex, also includes toys that glow in the dark.",
    "The term glow chamber denotes a closed chamber in which glow stones are kept.",
    "For the purposes of this clause, a test sieve is accurate if its openings deviate by less than 2 %.",
    "The reference value (here: the value measured at 20 °C) shall be recorded.",
    language="en",
)


def test_english_scoped_forms_the_term_form_and_an_adjective_definition():
    out = run(ENGLISH_SCOPED)
    assert (one(out, "Sparkle device")["category"], definiens(one(out, "Sparkle device"))) == ("definition", "any device that emits sparks")
    assert one(out, "Glow toy")["category"] == "supplementary"  # "also includes": an extension
    assert definiens(one(out, "glow chamber")) == "a closed chamber in which glow stones are kept"
    assert definiens(one(out, "accurate")) == "if its openings deviate by less than 2 %"
    assert definiens(one(out, "reference value")) == "the value measured at 20 °C"  # "(here: …)" states what the term means here
    verbatim(ENGLISH_SCOPED, out)


def test_a_deictic_here_after_the_copula_is_not_part_of_the_defining_expression():
    out = run(paragraph("Die Ruhezeit ist hier die Zeit zwischen dem Befüllen und der ersten Messung."))
    d = one(out, "Ruhezeit")
    assert definiens(d) == "die Zeit zwischen dem Befüllen und der ersten Messung"
    assert d["scope"]["status"] == "explicit"


# ── deemings ──────────────────────────────────────────────────────────────────────────────────────────────────────────
DEEMINGS = paragraph(
    "Als Glimmturm gilt auch ein Mast, der nachts leuchtet.",
    "In diesem Abschnitt gilt als Funkenbereich jeder Raum, in dem Funken entstehen können.",
    "Ein Funkengerät gilt als betriebsbereit, wenn es an das Netz angeschlossen ist.",
    "Die Anzeige gilt als erteilt, wenn die Behörde nicht widerspricht.",
    "Als Glimmturm im Sinne dieses Gesetzes gelten nicht Masten unter drei Metern.",
    "Als Funkenturm im Sinne dieses Gesetzes gilt auch ein Schornstein mit Funkenfang.",
)


def test_deemings_supplement_a_term():
    out = run(DEEMINGS)
    assert [(one(out, t)["category"], definiens(one(out, t))) for t in ("Funkenbereich", "betriebsbereit")] == [
        ("supplementary", "jeder Raum, in dem Funken entstehen können"), ("supplementary", "wenn es an das Netz angeschlossen ist")]
    funken = one(out, "Funkenturm")  # the scope phrase is not part of the term
    assert (funken["category"], funken["scope"]["kind"], funken["scope"]["status"]) == ("supplementary", "document", "explicit")
    glimm = [d for d in out["definitions"] if d["term"]["original"] == "Glimmturm"]
    assert [(d["category"], definiens(d)) for d in glimm] == [("supplementary", "ein Mast, der nachts leuchtet")]  # not the "nicht" one


def test_a_legal_fiction_about_one_thing_and_a_negated_deeming_are_not_definitions():
    out = run(DEEMINGS)
    assert "erteilt" not in terms(out)  # "Die Anzeige gilt als erteilt": a definite subject, no term
    assert sum(t == "Glimmturm" for t in terms(out)) == 1


def test_an_english_deeming_of_an_adjective():
    out = run(paragraph("A sieve is considered blinded when more than half of its openings are blocked.", language="en"))
    d = one(out, "blinded")
    assert (d["category"], definiens(d)) == ("supplementary", "when more than half of its openings are blocked")


# ── designations, short forms and synonyms ────────────────────────────────────────────────────────────────────────────
DESIGNATIONS = paragraph(
    "Klangspeicher (im Folgenden Speicher) sind jährlich zu prüfen.",
    "Der Betreiber der Anlage – nachfolgend Betreiber – hat die Prüfung zu veranlassen.",
    "Diese Vorschrift legt Anforderungen an erfundene Schwebeplattformen (im Folgenden „Plattformen“) fest.",
    "Der Hersteller bringt das Glimmzeichen und die Kennnummer der prüfenden Stelle (Stellennummer) an.",
    "Feuerstätten und Rauchanlagen (Feuerungsanlagen) sind regelmäßig zu prüfen.",
    "Die Beauftragte oder der Beauftragte für Funkensicherheit (Sicherheitsbeauftragte) überwacht die Türme.",
    "Die Behörde bestätigt den Eingang der Meldung innerhalb einer Woche (Eingangsbestätigung).",
)


def test_unquoted_im_folgenden_and_nachfolgend_designations():
    out = run(DESIGNATIONS)
    assert (one(out, "Speicher")["category"], definiens(one(out, "Speicher"))) == ("designation", "Klangspeicher")
    assert definiens(one(out, "Betreiber")) == "Betreiber der Anlage"
    verbatim(DESIGNATIONS, out)


def test_the_antecedent_starts_at_the_noun_the_designation_repeats():
    out = run(DESIGNATIONS)
    assert definiens(one(out, "Plattformen")) == "erfundene Schwebeplattformen"  # not "Anforderungen an …"
    assert definiens(one(out, "Stellennummer")) == "Kennnummer der prüfenden Stelle"  # its modifier singles out the conjunct


def test_a_designation_after_a_coordination_names_all_conjuncts():
    out = run(DESIGNATIONS)
    d = one(out, "Feuerungsanlagen")
    assert (d["category"], definiens(d)) == ("designation", "Feuerstätten und Rauchanlagen")


def test_a_compound_of_the_phrase_nouns_is_a_short_form():
    out = run(DESIGNATIONS)
    d = one(out, "Beauftragte für Funkensicherheit")
    assert d["category"] == "alias"
    assert [(g["text"], g["type"]) for g in d["term"]["designations"]] == [("Sicherheitsbeauftragte", "short_form")]


def test_a_designation_that_nominalises_the_clause_verb_designates_the_clause():
    out = run(DESIGNATIONS)
    d = one(out, "Eingangsbestätigung")
    assert (d["designates"], d["validation"]["status"]) == ("clause", "ambiguous")
    assert definiens(d) == "bestätigt den Eingang der Meldung innerhalb einer Woche"  # the action, without who acts


ENGLISH_DESIGNATIONS = legal(
    node("c-3", "clause", None, node("c-3/c-3_1", "definition", None, node("c-3/c-3_1/txt-1", "text", "element that reduces the echo of sound"),
                                     title="absorber"),
         node("c-3/c-3_2", "definition", None, node("c-3/c-3_2/txt-1", "text", "RT"),
              node("c-3/c-3_2/txt-2", "text", "time required for the sound level to decrease by 60 dB"), title="reverberation time"),
         title="Terms and definitions", marker="3"),
    node("c-5", "clause", None,
         node("c-5/txt-1", "text", "The absorber (‘panel’) shall be fixed at a height of at least 2 m."),
         node("c-5/txt-2", "text", "The operator of the chamber (the operator) shall keep records."),
         node("c-5/txt-3", "text", "Lamps may be operated in the chamber only at night (‘night operation’)."),
         title="Installation", marker="5"),
    language="en",
)


def test_an_abbreviation_line_of_a_term_entry_is_a_designation_not_its_definition():
    out = run(ENGLISH_DESIGNATIONS)
    d = one(out, "reverberation time")
    assert definiens(d) == "time required for the sound level to decrease by 60 dB"
    assert [(g["text"], g["type"]) for g in d["term"]["designations"]] == [("RT", "abbreviation")]
    verbatim(ENGLISH_DESIGNATIONS, out)


def test_a_designation_of_a_defined_term_is_its_synonym():
    out = run(ENGLISH_DESIGNATIONS)
    alias = [d for d in out["definitions"] if d["category"] == "alias" and d["term"]["original"] == "absorber"]
    assert [[(g["text"], g["type"]) for g in d["term"]["designations"]] for d in alias] == [[("panel", "synonym")]]


def test_an_english_renaming_and_an_english_clause_designation():
    out = run(ENGLISH_DESIGNATIONS)
    operator = one(out, "operator of the chamber")
    assert operator["category"] == "alias" and [g["text"] for g in operator["term"]["designations"]] == ["operator"]
    night = one(out, "night operation")
    assert (night["designates"], night["validation"]["status"]) == ("clause", "ambiguous")


# ── symbol legends in running text, symbol lists ──────────────────────────────────────────────────────────────────────
LEGENDS = legal(
    node("c-5", "clause", None,
         node("c-5/txt-1", "text", "Die Lichtmenge ergibt sich aus Q = L · A · t, wobei L die Leuchtdichte, A die Fläche und t die Dauer ist."),
         node("c-5/f-1", "formula", "R = m1 / m0"),
         node("c-5/txt-2", "text", "Dabei ist m1 die Masse nach dem Sieben und m0 die Anfangsmasse der Probe."),
         node("c-5/txt-3", "text", "Die Prüfung ist durchzuführen, wobei die Temperatur zu messen ist."),
         title="Berechnung", marker="5"),
)


def test_a_legend_in_running_text_explains_the_symbols_of_its_formula():
    out = run(LEGENDS)
    got = {d["term"]["original"]: (d["category"], definiens(d)) for d in out["definitions"]}
    # the result named as the subject of its sentence ("Die Lichtmenge ergibt sich aus Q = …") is a symbol too (FORM-05):
    # it means the named quantity; its equation stays linked as context
    assert got == {"Q": ("symbol", "Die Lichtmenge"), "L": ("symbol", "die Leuchtdichte"), "A": ("symbol", "die Fläche"), "t": ("symbol", "die Dauer"),
                   "m1": ("symbol", "die Masse nach dem Sieben"), "m0": ("symbol", "die Anfangsmasse der Probe")}
    q = next(d for d in out["definitions"] if d["term"]["original"] == "Q")
    assert q["term"]["aliases"] == ["Lichtmenge"]
    assert [(c["type"], c["text"]) for c in q["context"] if c["type"] in ("formula", "result_symbol")] == [
        ("formula", "Q = L · A · t"), ("result_symbol", "Q = L · A · t")]
    verbatim(LEGENDS, out)


def test_an_english_legend_after_a_formula():
    doc = legal(node("c-6", "clause", None, node("c-6/f-1", "formula", "R = m1 / m0 × 100"),
                     node("c-6/txt-1", "text", "where R is the retention ratio, in percent; m1 is the mass retained and m0 the initial mass."),
                     title="Calculation", marker="6"), language="en")
    out = run(doc)
    got = {d["term"]["original"]: definiens(d) for d in out["definitions"]}
    assert got == {"R": "the retention ratio, in percent", "m1": "the mass retained", "m0": "the initial mass"}


def test_a_legend_line_without_an_equals_sign_skips_its_symbol():
    doc = legal(node("c-7", "clause", None,
                     {**node("c-7/f-1", "formula", "R = m1 / m0"), "variables": [{"symbol": "R", "elementId": "c-7/txt-1"}]},
                     node("c-7/txt-1", "text", "R is the retention ratio, in percent"), title="Calculation", marker="7"), language="en")
    out = run(doc)
    assert definiens(one(out, "R")) == "the retention ratio, in percent"


SYMBOL_LIST = legal(
    node("c-4", "clause", None, node("c-4/txt-1", "text", "V Volumen des Resonanzraums, in Litern"),
         node("c-4/txt-2", "text", "KSP Klangspeicherprüfung"), node("c-4/txt-3", "text", "LW Lautwert, in Dezibel"),
         title="Symbole und Abkürzungen", marker="4"),
    node("c-5", "clause", None, node("c-5/txt-1", "text", "Der Lautwert muss LW < 3 dB sein."), title="Anforderungen", marker="5"),
)


def test_an_abbreviation_in_a_symbol_list_is_an_alias_and_a_quantity_stays_a_symbol():
    out = run(SYMBOL_LIST)
    ksp = one(out, "Klangspeicherprüfung")
    assert ksp["category"] == "alias" and [(g["text"], g["type"]) for g in ksp["term"]["designations"]] == [("KSP", "abbreviation")]
    assert one(out, "LW")["category"] == "symbol"  # used with an operator: a quantity
    assert one(out, "V")["category"] == "symbol"
    assert diagnostics(out) == {}


# ── tables ────────────────────────────────────────────────────────────────────────────────────────────────────────────
TABLES = legal(
    node("c-3", "clause", None,
         node("c-3/tab-1", "table", None, rows=[["Begriff", "Erklärung"], ["Glimmstufe", "Helligkeitsstufe eines erfundenen Glimmturms"],
                                                 ["Ruhelicht", "Licht, das ein Glimmturm ohne Last abgibt"]]),
         node("c-3/tab-2", "table", None, rows=[["Symbol", "Bedeutung", "Einheit"], ["H", "Glimmhöhe", "m"]]),
         node("c-3/tab-3", "table", None, rows=[["Begriff", "Abschnitt"], ["Glimmstufe", "4.2"]]),
         title="Begriffe und Symbole", marker="3"),
)


def test_a_definitions_table_defines_its_terms_and_a_symbol_table_its_symbols():
    out = run(TABLES)
    got = {(d["term"]["original"], d["provenance"]["anchorElementId"]): (d["category"], definiens(d)) for d in out["definitions"]}
    assert got == {("Glimmstufe", "c-3/tab-1"): ("definition", "Helligkeitsstufe eines erfundenen Glimmturms"),
                   ("Ruhelicht", "c-3/tab-1"): ("definition", "Licht, das ein Glimmturm ohne Last abgibt"),
                   ("H", "c-3/tab-2"): ("symbol", "Glimmhöhe")}  # "Begriff | Abschnitt" is an index of terms, not definitions


def test_bedeutet_is_a_defining_verb_like_bezeichnet():
    out = run(paragraph("„Glimmzeit“ bedeutet die Dauer, während der ein Glimmturm leuchtet.",
                        "Der Begriff „Funkenpause“ bedeutet die Zeit zwischen zwei Funken."))
    assert definiens(one(out, "Glimmzeit")) == "die Dauer, während der ein Glimmturm leuchtet"
    assert definiens(one(out, "Funkenpause")) == "die Zeit zwischen zwei Funken"


def test_an_unfinished_defining_sentence_takes_its_list_items():
    doc = legal(node("par-4", "section", None,
                     node("par-4/abs-2", "subsection", "Turmprüfberechtigt ist, wer",
                          node("par-4/abs-2/nr-1", "number", "die Berufsbezeichnung „Turmmeister“ führen darf,", marker="1."),
                          node("par-4/abs-2/nr-2", "number", "in die Liste der Turmprüfer eingetragen ist.", marker="2.")),
                     germanType="Paragraph", marker="§ 4"))
    out = run(doc)
    assert definiens(one(out, "Turmprüfberechtigt")) == ("wer die Berufsbezeichnung „Turmmeister“ führen darf, "
                                                        "in die Liste der Turmprüfer eingetragen ist")


def test_a_deeming_after_a_fronted_adverb_takes_its_subject_after_the_verb():
    doc = legal(node("par-2", "section", None,
                     node("par-2/abs-1", "subsection", "Turmstellen sind Stellen, die Türme betreiben."),
                     node("par-2/abs-2", "subsection", "Vereine, die Türme pflegen, gelten als Turmstellen, wenn sie eingetragen sind. "
                                                       "Andernfalls gelten sie als Turmfreunde."),
                     node("par-2/abs-3", "subsection", "Turmfreunde sind Personen, die Türme besuchen."),
                     node("par-2/abs-4", "subsection", "Ferner gelten die Turmwächter als Turmfreunde."),
                     germanType="Paragraph", marker="§ 2", title="Begriffsbestimmungen"))
    found = [d for d in run(doc)["definitions"] if d["term"]["original"] == "Turmfreunde" and d["category"] == "supplementary"]
    assert {definiens(d) for d in found} == {"Vereine, die Türme pflegen", "die Turmwächter"}  # never "Andernfalls" or "Ferner"
    pronoun = next(d for d in found if definiens(d) == "Vereine, die Türme pflegen")  # "sie": what the deeming before it names
    assert pronoun["text"] == "Vereine, die Türme pflegen Andernfalls gelten sie als Turmfreunde."
    assert [(q["kind"], q["text"]) for q in pronoun["qualifications"]] == [("complementary", "Andernfalls gelten sie als Turmfreunde")]
    first = next(d for d in run(doc)["definitions"] if d["term"]["original"] == "Turmstellen" and d["category"] == "supplementary")
    assert ("complementary", "Andernfalls gelten sie als Turmfreunde") in [(q["kind"], q["text"]) for q in first["qualifications"]]


def test_a_deeming_after_a_scope_lead_takes_what_follows_the_term():
    doc = legal(node("art-4", "article", None,
                     node("art-4/para-1", "paragraph", "Im Sinne dieser Richtlinie gilt als ‚Glockenturm' ein Bauwerk, das mindestens zwei Glocken trägt."),
                     node("art-4/para-2", "paragraph", "Als ‚Glockenstuhl' wird der Teil des Glockenturms bezeichnet, in dem die Glocken hängen."),
                     node("art-4/para-3", "paragraph", "Als ,Klöppel' wird der Teil der Glocke bezeichnet, der sie anschlägt."),
                     title="Glockentürme"))
    out = run(doc)
    assert definiens(one(out, "Glockenturm")) == "ein Bauwerk, das mindestens zwei Glocken trägt"  # not "Im Sinne dieser Richtlinie"
    chair = one(out, "Glockenstuhl")
    assert [p["text"] for p in chair["definiens"]["parts"]] == ["der Teil des Glockenturms", "in dem die Glocken hängen"]
    assert chair["validation"]["status"] == "confirmed"
    assert definiens(one(out, "Klöppel")) == "der Teil der Glocke der sie anschlägt"  # a low quote printed as a comma


def test_a_definition_deep_inside_a_quoted_amendment_is_marked_as_amending_text():
    doc = legal(node("art-9", "article", None,
                     node("art-9/txt-1", "text", "Die Richtlinie 2099/99014/EU wird wie folgt geändert:"),
                     node("art-9/pt-1", "point", "In Artikel 1 erhält Absatz 2 folgende Fassung:",
                          node("art-9/pt-1/txt-1", "text", "\"(2) Diese Richtlinie gilt für Glockenspiele."),
                          node("art-9/pt-1/txt-2", "text", "Als ‚Glockenbank' wird der Teil des Glockenspiels bezeichnet, in dem die Glocken ruhen."),
                          node("art-9/pt-1/txt-3", "text", "Sie gilt nicht für Kirchenglocken.\""),
                          node("art-9/pt-1/txt-4", "text", "Als ‚Glockenlade' wird der Kasten bezeichnet, in dem die Klöppel liegen."), marker="1."),
                     title="Änderung der Richtlinie 2099/99014/EU"))
    out = run(doc)
    assert one(out, "Glockenbank")["validation"] == {"status": "ambiguous", "reasons": ["amending_text"]}
    assert one(out, "Glockenlade")["validation"]["status"] == "confirmed"  # after the closing quote: this act's own text


def test_a_designation_in_a_sentence_its_conditions_continue_keeps_only_its_sentence():
    doc = legal(node("par-6", "section", None,
                     node("par-6/abs-1", "subsection", "Die Abfrage eines Leuchtwerts zum Zweck der Turmvergabe (Glimmprüfung) ist nur zulässig, wenn",
                          node("par-6/abs-1/nr-1", "number", "der Turm frei ist,", marker="1."),
                          node("par-6/abs-1/nr-2", "number", "der Turmmeister zustimmt.", marker="2.")),
                     germanType="Paragraph", marker="§ 6"))
    d = one(run(doc), "Glimmprüfung")
    assert definiens(d) == "Abfrage eines Leuchtwerts zum Zweck der Turmvergabe"
    assert [p["elementId"] for p in d["parts"]] == ["par-6/abs-1"]  # the conditions belong to the requirement


def test_a_statement_after_a_semicolon_ends_the_defining_expression_even_after_a_relative_clause():
    doc = legal(node("par-5", "section", None, node("par-5/abs-1", "subsection", "Im Sinne dieses Gesetzes bezeichnet der Ausdruck"),
                     node("par-5/nr-1", "number", "„Turmgast“ eine Person, der Zutritt gewährt wird; Personen, die den Turm warten, gelten jedoch "
                                                  "nicht als Turmgäste;", marker="1."),
                     germanType="Paragraph", marker="§ 5", title="Begriffsbestimmungen"))
    assert definiens(one(run(doc), "Turmgast")) == "eine Person, der Zutritt gewährt wird"


# ── fixes after the first blind run of held-out set 4 (disclosed; invented content, none from the held-out documents) ──
UNIT_WITH_CUES = legal(
    node("par-2", "section", None,
         node("par-2/abs-1", "subsection", "Im Sinne dieses Gesetzes sind",
              node("par-2/abs-1/nr-1", "number", "Läutanlage (LA): jede Anlage, die Glocken elektrisch bewegt,", marker="1."),
              node("par-2/abs-1/nr-2", "number", "Glockenstube: der Raum, in dem die Glocken hängen.", marker="2."), marker="(1)"),
         node("par-2/abs-2", "subsection", "Als Läutbetrieb gilt auch das Probeläuten von mehr als zehn Minuten.", marker="(2)"),
         node("par-2/abs-3", "subsection", "Als Schlagfolge wird die Zahl der Glockenschläge je Minute bezeichnet.", marker="(3)"),
         title="Begriffsbestimmungen", germanType="Paragraph", marker="§ 2"),
)


def test_cue_anchored_forms_are_read_inside_a_definitions_unit_and_a_label_keeps_its_short_form():
    out = run(UNIT_WITH_CUES)
    betrieb, folge = one(out, "Läutbetrieb"), one(out, "Schlagfolge")
    assert (betrieb["category"], definiens(betrieb)) == ("supplementary", "das Probeläuten von mehr als zehn Minuten")
    assert (folge["category"], definiens(folge)) == ("definition", "die Zahl der Glockenschläge je Minute")
    anlage = one(out, "Läutanlage")
    assert definiens(anlage) == "jede Anlage, die Glocken elektrisch bewegt"
    assert [(g["text"], g["type"]) for g in anlage["term"]["designations"]] == [("LA", "abbreviation")]
    verbatim(UNIT_WITH_CUES, out)


CUE_LINE_LEGENDS = legal(
    node("annex-1", "annex", None,
         node("annex-1/txt-1", "text", "Die Läutleistung W ist wie folgt zu berechnen:"),
         node("annex-1/txt-2", "text", "W = g · z · h"),
         node("annex-1/txt-3", "text", "Hierin bedeuten"),
         node("annex-1/txt-4", "text", "g die Glockenmasse in kg, z die Schlagzahl, h die Hubhöhe in m."),
         node("annex-1/txt-5", "text", "Die Läutzeit T ist wie folgt zu berechnen:"),
         {**node("annex-1/f-1", "formula", "T = n / r"), "variables": [{"symbol": "n", "elementId": "annex-1/txt-7"}]},
         node("annex-1/txt-6", "text", "Dabei ist"),
         node("annex-1/txt-7", "text", "n die Zahl der Schläge;"),
         node("annex-1/txt-8", "text", "r die Schlagrate."),
         title="Berechnung", marker="ANHANG I"),
)


def test_legend_lines_after_a_cue_on_its_own_line_explain_the_formula_before_the_cue():
    out = run(CUE_LINE_LEGENDS)
    legends = {d["term"]["original"]: definiens(d) for d in out["definitions"] if "legend" in d["method"]}
    # the second formula's legend has `variables` for n only: its line for r is still read, the line for n is the parser's
    assert legends == {"g": "die Glockenmasse in kg", "z": "die Schlagzahl", "h": "die Hubhöhe in m", "r": "die Schlagrate"}
    assert definiens(one(out, "n")) == "die Zahl der Schläge"
    verbatim(CUE_LINE_LEGENDS, out)


ENTRY_LINES = legal(
    node("c-3", "clause", None,
         node("c-3/c-3_1", "definition", None, node("c-3/c-3_1/txt-1", "text", "r"),
              node("c-3/c-3_1/txt-2", "text", "Abstand zwischen zwei benachbarten Linien eines Rasters"), title="Rasterweite"),
         node("c-3/c-3_2", "definition", None, node("c-3/c-3_2/txt-1", "text", "Zusetzen"),
              node("c-3/c-3_2/txt-2", "text", "Verringerung der offenen Fläche eines Rasters durch Partikel"), title="Verstopfung"),
         node("c-3/c-3_3", "definition", None, node("c-3/c-3_3/txt-1", "text", "verbindlich vorgeschrieben"),
              node("c-3/c-3_3/txt-2", "text", "Anmerkung 1 zum Begriff: Das Gegenteil ist informativ."), title="normativ"),
         title="Begriffe", marker="3"),
)


def test_an_admitted_term_or_symbol_line_of_a_term_entry_is_a_designation_not_its_definition():
    out = run(ENTRY_LINES)
    weite, stopf, normativ = one(out, "Rasterweite"), one(out, "Verstopfung"), one(out, "normativ")
    assert definiens(weite) == "Abstand zwischen zwei benachbarten Linien eines Rasters"
    assert [(g["text"], g["type"]) for g in weite["term"]["designations"]] == [("r", "symbol")]
    assert definiens(stopf) == "Verringerung der offenen Fläche eines Rasters durch Partikel"
    assert [(g["text"], g["type"]) for g in stopf["term"]["designations"]] == [("Zusetzen", "synonym")]
    assert definiens(normativ) == "verbindlich vorgeschrieben" and not normativ["term"]["designations"]  # a note follows
    verbatim(ENTRY_LINES, out)


def test_a_designation_right_after_a_quoted_term_and_an_english_includes_are_not_part_of_the_meaning():
    de = legal(node("art-2", "article", None,
                    node("art-2/txt-1", "text", "Für die Zwecke dieser Verordnung bezeichnet der Ausdruck"),
                    node("art-2/pt-1", "point", "„Glockenprüfstelle“ (im Folgenden „Prüfstelle“) eine Stelle, die Glocken prüft;", marker="1."),
                    title="Begriffsbestimmungen", marker="Artikel 2"))
    out = run(de)
    stelle = one(out, "Glockenprüfstelle")
    assert definiens(stelle) == "eine Stelle, die Glocken prüft"
    assert [g["text"] for g in stelle["term"]["designations"]] == ["Prüfstelle"]
    en = paragraph("For the purposes of this Article, ‘chime’ includes a chime at dusk.", language="en")
    chime = one(run(en), "chime")
    assert (chime["category"], definiens(chime)) == ("supplementary", "a chime at dusk")


# ── classifications, graded designations and the sentence a definition is written for ─────────────────────────────────
def test_a_classification_defines_the_class_it_names_and_its_complement_not_the_kind_it_sorts():
    doc = legal(node("par-2", "section", None,
                     node("par-2/abs-1", "subsection", "Kammern sind helle Kammern, wenn sie ein Fenster zum Hof haben; im Übrigen sind sie "
                                                       "Dunkelkammern. Nischen ohne Tür sind keine Kammern.", marker="(1)"),
                     germanType="Paragraph", marker="§ 2", title="Begriffsbestimmungen"))
    out = run(doc)
    assert sorted(terms(out)) == ["Dunkelkammern", "helle Kammern"]  # "Kammern" is sorted here, not defined
    bright, dark = one(out, "helle Kammern"), one(out, "Dunkelkammern")
    assert (bright["category"], bright["method"], definiens(bright)) == ("definition", ["classified-if"], "wenn sie ein Fenster zum Hof haben")
    assert [(q["kind"], q["text"]) for q in bright["qualifications"]] == [("complementary", "im Übrigen sind sie Dunkelkammern"),
                                                                         ("exclusion", "Nischen ohne Tür sind keine Kammern")]
    # the complement: all of the kind that the condition does not sort; its statement keeps the condition it is read with
    assert (dark["category"], dark["method"], definiens(dark)) == ("definition", ["classified-otherwise"], "Kammern im Übrigen")
    assert dark["text"] == "Kammern sind helle Kammern, wenn sie ein Fenster zum Hof haben; im Übrigen sind sie Dunkelkammern."
    assert [(q["kind"], q["text"]) for q in dark["qualifications"]] == [("complementary", "im Übrigen sind sie Dunkelkammern")]
    verbatim(doc, out)


def test_a_classification_outside_a_definitions_unit_with_its_complement_in_the_next_sentence():
    doc = paragraph("Ein Turm ist ein hoher Turm, sofern seine Spitze mehr als 30 m über dem Platz liegt. Andernfalls ist er ein Kleinturm.")
    out = run(doc)
    assert terms(out) == ["hoher Turm", "Kleinturm"]
    assert definiens(one(out, "hoher Turm")) == "sofern seine Spitze mehr als 30 m über dem Platz liegt"
    assert definiens(one(out, "Kleinturm")) == "Turm Andernfalls"  # verbatim: the kind and the words for the rest of it
    verbatim(doc, out)


def test_the_complement_of_a_classification_after_a_comma_is_a_statement_of_its_own():
    doc = paragraph("Glocken sind schwere Glocken, wenn sie mehr als 500 kg wiegen, im Übrigen sind sie Leichtglocken.")
    out = run(doc)
    assert definiens(one(out, "schwere Glocken")) == "wenn sie mehr als 500 kg wiegen"
    light = one(out, "Leichtglocken")
    assert (definiens(light), light["text"]) == ("Glocken im Übrigen", "Glocken sind schwere Glocken, wenn sie mehr als 500 kg wiegen, im Übrigen sind sie "
                                                            "Leichtglocken.")
    verbatim(doc, out)


def test_a_copula_with_another_genus_or_without_a_condition_is_no_classification():
    out = run(paragraph("Kammern sind helle Räume, wenn sie ein Fenster zum Hof haben; im Übrigen sind sie Dunkelkammern.",
                        "Im Übrigen sind sie Nebenräume.",
                        "Glocken sind schwere Glocken und leichte Glocken."))
    assert "Kammern" in terms(out)  # the subject is defined by another genus: the usual copula reading
    assert not {"helle Räume", "Dunkelkammern", "Nebenräume", "schwere Glocken"} & set(terms(out))


def test_an_adverb_before_the_adjective_belongs_to_a_parenthetical_designation():
    doc = paragraph("Wird eine Glocke in drei Lagern zugleich gehalten (dreifach gelagerte Glocke), so ist jedes Lager einzeln zu prüfen.",
                    "Ein Turm, der Tag und Nacht besetzt ist (ständig bewachter Turm), braucht kein Schloss.",
                    "Glocken aus Bronze (beispielsweise gegossene Glocken) sind zu stimmen.",
                    "Der Turm ist mit seinen Glocken (einschließlich montierter Klöppel) zu wiegen.")
    out = run(doc)
    # "beispielsweise …" lists examples and "einschließlich …" adds things: neither names what precedes it
    assert terms(out) == ["dreifach gelagerte Glocke", "ständig bewachter Turm"]
    triple = one(out, "dreifach gelagerte Glocke")
    assert (triple["category"], triple["kind"]) == ("designation", "parenthetical")
    assert definiens(one(out, "ständig bewachter Turm")) == "Turm, der Tag und Nacht besetzt ist"
    verbatim(doc, out)


def sentence_scoped(index: bool) -> dict:
    first = "1 Glockentürme mit einer Läuthöhe von mehr als 20 m sind jährlich zu prüfen."
    second = "2 Läuthöhe im Sinne des Satzes 1 ist das Maß von der Schwelle bis zur Achse der obersten Glocke."
    sentences = [{"id": "par-3/abs-2/satz-1", "unitId": "par-3/abs-2", "number": "1", "marker": {"elementId": "par-3/abs-2", "start": 0, "end": 1},
                  "ranges": [{"elementId": "par-3/abs-2", "start": 0, "end": len(first)}]},
                 {"id": "par-3/abs-2/satz-2", "unitId": "par-3/abs-2", "number": "2", "marker": {"elementId": "par-3/abs-2/txt-1", "start": 0, "end": 1},
                  "ranges": [{"elementId": "par-3/abs-2/txt-1", "start": 0, "end": len(second)}]}]
    return legal(node("par-3", "section", None,
                      node("par-3/abs-2", "subsection", first, node("par-3/abs-2/txt-1", "text", second), marker="(2)"),
                      germanType="Paragraph", marker="§ 3"), **({"sentences": sentences} if index else {}))


def test_a_definition_for_a_numbered_sentence_governs_the_element_of_that_sentence():
    height = one(run(sentence_scoped(index=True)), "Läuthöhe")
    assert definiens(height) == "das Maß von der Schwelle bis zur Achse der obersten Glocke"
    assert (height["scope"]["kind"], height["scope"]["phrase"], height["scope"]["status"]) == ("sentence", "im Sinne des Satzes 1", "explicit")
    assert height["provenance"]["anchorElementId"] == "par-3/abs-2/txt-1"
    assert height["scope"]["governsElementId"] == "par-3/abs-2"  # where Satz 1 stands, not the element of the defining Satz 2
    # without a sentence index the sentence cannot be located: the defining element, as before
    assert one(run(sentence_scoped(index=False)), "Läuthöhe")["scope"]["governsElementId"] == "par-3/abs-2/txt-1"
