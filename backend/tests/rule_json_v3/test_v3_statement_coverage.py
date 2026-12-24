"""Statements of a cited passage that no rule states (`odos.rule_json.statement_coverage`), and numbers of a rule that no
text it cites states (`value_not_stated`).

A passage counts as covered as soon as one rule cites it. When it holds two statements and the rule takes one, the other
is missing without a trace. The documents are invented."""

from __future__ import annotations

import pytest

from odos.rule_json import statement_coverage
from odos.rule_json.validate import validate

from .records import ENTITIES, codes, document, f, op, q, quantity, rule, yes_no

FACTS = {**yes_no(("seil.lesbar_gekennzeichnet", "lesbar gekennzeichnet"), ("seil.trocken_gelagert", "trocken gelagert"),
                  ("rope.legibly_labelled", "legibly labelled"), ("matte.gesichert", "gegen Verrutschen gesichert")),
         **quantity("matte.dicke", "Dicke", "cm")}
TWO = "Seile müssen lesbar gekennzeichnet sein. Seile müssen im Lagerraum trocken gelagert werden."
FIRST = rule("Seile müssen lesbar gekennzeichnet sein.", subject="seil", require=f("seil.lesbar_gekennzeichnet"),
             reading={"modal": "müssen", "conditions": []})
OTHER = {**rule("Seile müssen trocken gelagert werden.", subject="seil", require=f("seil.trocken_gelagert"),
                reading={"modal": "müssen", "conditions": []}), "id": "r-2"}


def coverage(records, *provisions, language="de"):
    legal = document(*provisions, language=language)
    rs = {"schemaVersion": "3.0", "document": {"id": legal["id"], "language": language}, "entities": ENTITIES, "facts": FACTS, "rules": records}
    return validate(rs, legal).coverage


def missing(records, *provisions, language="de"):
    return [e["text"] for e in coverage(records, *provisions, language=language)["uncitedNormative"]]


def test_the_second_statement_of_a_cited_passage_is_reported():
    one = "Seile müssen lesbar gekennzeichnet sein; Seile müssen im Lagerraum trocken gelagert werden."
    [entry] = coverage([FIRST], one)["uncitedNormative"]
    assert entry["statement"] is True and "trocken gelagert" in entry["text"] and "lesbar" not in entry["text"]
    assert missing([FIRST, OTHER], one) == []  # both have a rule


def test_statements_in_english_and_a_recommendation_beside_a_duty():
    text = "Ropes shall be legibly labelled; pictograms should be preferred to written warnings."
    label = rule("Ropes shall be legibly labelled.", subject="rope", require=f("rope.legibly_labelled"), reading={"modal": "shall be"})
    [left] = missing([label], text, language="en")
    assert "pictograms should be preferred" in left


@pytest.mark.parametrize("text", [
    "Seile müssen lesbar gekennzeichnet sein; Näheres steht im Aushang.",  # the second clause demands nothing
    "Seile müssen lesbar gekennzeichnet sein; dies gilt auch.",  # nor does this one say what
    "Seile müssen lesbar gekennzeichnet sein; die Kennzeichnung der Seile muss lesbar sein.",  # the same said again
])
def test_what_adds_no_statement_is_not_reported(text):
    assert missing([FIRST], text) == []


def test_the_modal_verb_and_the_object_two_duties_share_do_not_make_them_one():
    # "müssen" is quoted by the first rule and stands in both clauses, and both are about ropes
    text = "Seile müssen lesbar gekennzeichnet sein; Seile müssen täglich geprüft werden."
    [left] = missing([FIRST], text)
    assert "täglich geprüft" in left
    assert missing([{**FIRST, "reading": {"modal": "müssen täglich geprüft"}}], text) == []


@pytest.mark.parametrize("text, language, left", [
    ("Seile müssen lesbar gekennzeichnet sein; Seile sind zu prüfen.", "de", ["Seile sind zu prüfen."]),  # half of its words are "Seile"
    ("Ropes shall be legibly labelled; ropes shall be inspected.", "en", ["ropes shall be inspected."]),
    ("Seile müssen lesbar gekennzeichnet sein; die Seile sind auch nach der Prüfung lesbar zu kennzeichnen.", "de", []),  # another form of its word
])
def test_a_short_second_duty_about_the_same_object_is_found(text, language, left):
    label = rule("Ropes shall be legibly labelled.", subject="rope", require=f("rope.legibly_labelled"), reading={"modal": "shall be"})
    assert missing([FIRST if language == "de" else label], text, language=language) == left


# ── documents whose sentences have IDs ────────────────────────────────────────────────────────────────────────────────
def numbered(records, text):
    """The missing statements of one paragraph whose sentences have IDs of their own, as the parser writes them for laws."""
    legal, at, start = document(text), "doc/par-1/abs-1", 0
    legal["sentences"] = []
    for n, sentence in enumerate(statement_coverage.statements(text), 1):
        start = text.index(sentence, start)
        legal["sentences"].append({"id": f"{at}/satz-{n}", "unitId": at, "ranges": [{"elementId": at, "start": start, "end": start + len(sentence)}]})
        start += len(sentence)
    rs = {"schemaVersion": "3.0", "document": {"id": legal["id"], "language": "de"}, "entities": ENTITIES, "facts": FACTS, "rules": records}
    return [(e["id"], e["text"]) for e in validate(rs, legal).coverage["uncitedNormative"]]


def test_a_rule_that_cites_the_paragraph_covers_only_the_sentence_it_states():
    second = ("doc/par-1/abs-1/satz-2", "Seile müssen im Lagerraum trocken gelagert werden.")
    assert numbered([FIRST], TWO) == [second]
    assert numbered([FIRST, OTHER], TWO) == []
    # a rule that names its sentence leaves the other one uncited; both named, nothing is missing
    named = [{**r, "src": [{"element": "doc/par-1/abs-1", "sentence": f"doc/par-1/abs-1/satz-{n}"}]} for n, r in enumerate((FIRST, OTHER), 1)]
    assert numbered(named[:1], TWO) == [second] and numbered(named, TWO) == []


def test_a_statement_that_is_quoted_or_said_in_a_rule_has_a_rule():
    text = "Matten müssen mindestens 20 cm dick sein; sie sind so zu legen, dass keine Lücke bleibt."
    thick = rule("Matten müssen mindestens 20 cm dick sein.", subject="matte", require=op(">=", f("matte.dicke"), q(20, "cm")),
                 reading={"modal": "müssen"})
    assert len(missing([thick], text)) == 1
    quoted = {**thick, "reading": {"modal": "müssen", "conditions": ["sie sind so zu legen, dass keine Lücke bleibt"]}}
    assert missing([quoted], text) == []
    said = {**thick, "text": "Matten müssen mindestens 20 cm dick und so zu legen sein, dass keine Lücke bleibt."}
    assert missing([said], text) == []


def test_a_rule_without_quotes_does_not_say_which_statement_it_takes():
    text = "Seile müssen lesbar gekennzeichnet sein; Seile müssen im Lagerraum trocken gelagert werden."
    by_hand = {k: v for k, v in FIRST.items() if k != "reading"}
    assert missing([by_hand], text) == []  # not judged: a rule set written by hand stays without a new finding
    assert missing([by_hand, {**OTHER, "id": "r-3"}], text) == []


def test_a_passage_no_rule_cites_is_reported_once_and_not_by_its_statements():
    text = "Matten müssen gesichert sein; Matten müssen täglich geprüft werden."
    entries = coverage([FIRST], "Seile müssen lesbar gekennzeichnet sein.", text)["uncitedNormative"]
    assert len(entries) == 1 and not entries[0].get("statement")


# ── the beginning of a sentence that a list continues ─────────────────────────────────────────────────────────────────
def test_the_words_that_open_a_list_are_no_statement_of_their_own():
    opening, items = "Seile müssen folgende Anforderungen erfüllen:", ["lesbar gekennzeichnet sein,", "trocken gelagert werden."]
    first = {**FIRST, "src": ["doc/par-1/abs-1/nr-1"]}
    second = {**OTHER, "src": ["doc/par-1/abs-1/nr-2"]}
    result = coverage([first, second], (opening, items))
    assert result["uncitedNormative"] == [] and [e["reason"] for e in result["uncitedExplained"]] == ["introduction"]
    # without a rule for any item, each item is what is missing
    assert missing([{**FIRST, "src": ["doc/par-1/abs-2"]}], (opening, items), "Seile müssen lesbar gekennzeichnet sein.") == items


def test_a_statement_before_the_words_that_open_a_list_is_looked_at():
    text = "Seile müssen im Lagerraum trocken gelagert werden; sie müssen außerdem:"
    first = {**FIRST, "src": ["doc/par-1/abs-1", "doc/par-1/abs-1/nr-1"]}
    [left] = missing([first], (text, ["lesbar gekennzeichnet sein."]))
    assert "trocken gelagert" in left and "außerdem" not in left


def test_a_list_the_document_structure_holds_as_plain_text_continues_its_introduction():
    """Some acts are read with the items of a list as ordinary text that begins with a dash. A rule that cites one of them
    states the introduction with it; when none is cited, the introduction is all that says a duty is missing."""
    legal = document("Seile müssen:", "Seile müssen lesbar gekennzeichnet sein.")
    paragraph = legal["structure"][0]["children"][0]
    paragraph["children"] = [{"id": f"doc/par-1/abs-1/txt-{n}", "type": "text", "pages": [1], "text": text}
                             for n, text in enumerate(("Seile müssen folgende Angaben tragen:", "- die Traglast,", "- das Baujahr."), 1)]
    del paragraph["text"]

    def left(at):
        rs = {"schemaVersion": "3.0", "document": {"id": legal["id"], "language": "de"}, "entities": ENTITIES, "facts": FACTS, "rules": [{**FIRST, "src": [at]}]}
        found = validate(rs, legal).coverage
        return [e["text"] for e in found["uncitedNormative"]], [e["reason"] for e in found["uncitedExplained"]]
    assert left("doc/par-1/abs-1/txt-2") == (["Seile müssen lesbar gekennzeichnet sein."], ["introduction"])
    assert left("doc/par-1/abs-2") == (["Seile müssen folgende Angaben tragen:"], [])


@pytest.mark.parametrize("text", ["Matten müssen gesichert sein (siehe Bild 3)", "Matten müssen gesichert sein.1)", "Matten müssen gesichert sein. ²"])
def test_a_duty_without_a_full_stop_at_its_end_is_not_taken_for_an_introduction(text):
    assert missing([FIRST], "Seile müssen lesbar gekennzeichnet sein.", text) == [text]


@pytest.mark.parametrize("text, open_end", [
    ("Seile müssen folgende Anforderungen erfüllen:", True), ("Seile müssen", True), ("Seile müssen geprüft sein.", False),
    ("Sie heißen „geprüft“.", False), ("Sie heißen „geprüft.“", False), ("Seile sind zu prüfen;", False), ("Seile sind zu prüfen.1)", False),
])
def test_unfinished_texts(text, open_end):
    assert statement_coverage.unfinished(text) is open_end


def test_a_language_without_patterns_is_not_judged():
    assert missing([FIRST], "Les cordes doivent être lisibles; elles doivent être sèches.", language="fr") == []


# ── numbers of the logic ──────────────────────────────────────────────────────────────────────────────────────────────
@pytest.mark.parametrize("text, value, unit, language", [
    ("Das Seil muss mindestens 8 mm dick sein.", 0.8, "cm", "de"),
    ("Das Seil darf die Nennlast um 10 % überschreiten.", 1.1, None, "de"),
    ("Das Seil muss mindestens ein Achtel (1/8) der Rolle messen.", 0.125, None, "de"),
    ("Die Stufen 1 bis 5 des Seils sind zu kennzeichnen.", 4, None, "de"),
    ("Das Seil muss mehr als dreimal gewickelt sein.", 4, None, "de"),
    ("Das Seil ist halbjährlich zu prüfen.", 6, "month", "de"),
    ("Das Seil muss vierzehntägig geprüft werden.", 14, "d", "de"),
    ("Das Seil muss 2 Millionen Lastwechsel ertragen.", 2_000_000, None, "de"),
    ("Das Seil muss bei -20 °C biegsam sein.", -20, "°C", "de"),
    ("The rope shall be checked within fourteen days.", 14, "d", "en"),
    ("Das Seil muss mindestens 1.500.000 m² bedecken.", 1_500_000, "m2", "de"),
    ("Seile ab dem dritten Geschoss sind zu kennzeichnen.", 3, None, "de"),
    ("Ropes above the third floor shall be marked.", 3, None, "en"),
    ("Das Seil muss um ein Viertel länger sein als die Leiter.", 1.25, None, "de"),
    ("The rope shall be longer by a quarter than the ladder.", 1.25, None, "en"),
    ("Das Seil muss um ein Viertel kürzer sein als die Leiter.", 0.75, None, "de"),
])
def test_a_number_written_in_another_form_is_stated(text, value, unit, language):
    subject = "seil" if language == "de" else "rope"
    facts = quantity(f"{subject}.wert", "Wert", unit) if unit else {f"{subject}.wert": {"label": "Wert", "type": "number"}}

    def at_least(limit):
        return rule(text, subject=subject, require=op(">=", f(f"{subject}.wert"), q(limit, unit) if unit else limit))
    assert "value_not_stated" not in codes(at_least(value), facts, language=language)
    assert "value_not_stated" in codes(at_least(value * 7), facts, language=language)


@pytest.mark.parametrize("text, value, unit, language", [
    ("Das Seil muss höchstens zweihundert Personen tragen.", 200, None, "de"),
    ("The rope shall hold not more than twenty-five persons.", 25, None, "en"),
    ("Das Seil muss mindestens eineinhalb Meter lang sein.", 1.5, "m", "de"),
    ("Das Seil muss mindestens eine halbe Stunde trocknen.", 30, "min", "de"),
    ("Das Seil darf höchstens 1:20 geneigt sein.", 5, "%", "de"),
])
def test_a_text_with_a_number_in_a_form_that_is_not_read_is_not_judged(text, value, unit, language):
    subject = "seil" if language == "de" else "rope"
    facts = quantity(f"{subject}.wert", "Wert", unit) if unit else {f"{subject}.wert": {"label": "Wert", "type": "number"}}
    record = rule(text, subject=subject, require=op("<=", f(f"{subject}.wert"), q(value, unit) if unit else value))
    assert "value_not_stated" not in codes(record, facts, language=language)


def test_a_value_in_an_item_or_an_introduction_of_the_cited_text_is_stated():
    items = ("Ein Seil von mehr als 60 m Länge muss haben:", ["eine Dicke von mindestens 9 mm,", "eine Mittelmarkierung."])
    facts = {**quantity("seil.laenge", "Länge", "m"), **quantity("seil.dicke", "Dicke", "mm")}
    held = rule(items[0], subject="seil", when=op(">", f("seil.laenge"), q(60, "m")), require=op(">=", f("seil.dicke"), q(9, "mm")))
    for source in ("doc/par-1/abs-1", "doc/par-1/abs-1/nr-1"):
        assert "value_not_stated" not in codes({**held, "src": [source]}, facts, items)
    assert "value_not_stated" in codes({**held, "src": ["doc/par-1/abs-1/nr-2"]}, facts, items)  # another item: the 9 mm stand elsewhere


def test_a_value_of_another_provision_needs_its_source():
    """What the model reads in the context of its part is no invention, but the reviewer cannot find it at the cited place."""
    texts = ("Die Nennlast des Seils darf kurzzeitig im Einklang mit Absatz 2 überschritten werden.", "Zulässig sind höchstens 15 %.")
    facts = quantity("seil.ueberschreitung", "Überschreitung der Nennlast", "%")
    held = rule(texts[0], subject="seil", modality="may", require=op("<=", f("seil.ueberschreitung"), q(15, "%")))
    assert "value_not_stated" in codes(held, facts, *texts)
    for named in ({"src": [*held["src"], {"element": "doc/par-1/abs-2", "role": "context"}]},
                  {"references": [{"citation": "Absatz 2", "element": "doc/par-1/abs-2", "relationship": "related_to"}]}):
        assert "value_not_stated" not in codes({**held, **named}, facts, *texts)
