"""The sentence patterns of odos.definitions, one invented sentence each: which wording defines which term, and which
look-alikes do not define anything. German and English; all wording fictional."""

import pytest

from odos.definitions import patterns

EMBEDDED = [  # (sentence, language, expected (term, rule))
    ("Ein Nebelzähler ist ein Messgerät, das die durchgeleitete Nebelmenge erfasst.", "de", ("Nebelzähler", "copula")),
    ("Inselbetreiber ist, wer ein Inselnetz betreibt.", "de", ("Inselbetreiber", "ist-wer")),
    ("Nebelleitungen im Sinne dieses Gesetzes sind unterirdische Rohre, durch die Nebel geleitet wird.", "de", ("Nebelleitungen", "im-sinne")),
    ("Für Zwecke dieser Verordnung ist Betreiber auch, wer eine Anlage vermietet.", "de", ("Betreiber", "im-sinne-pre")),
    ("Im Sinne dieses Gesetzes ist Nebelhändler, wer Nebel verkauft.", "de", ("Nebelhändler", "im-sinne-pre")),
    ("Als kleiner Nebelhändler gilt, wer weniger als zwei Kannen im Jahr verkauft.", "de", ("kleiner Nebelhändler", "als-gilt")),
    ("Bei der internen Nebelprüfung handelt es sich um das Verfahren, bei dem der Hersteller selbst prüft.", "de",
     ("internen Nebelprüfung", "handelt-es-sich")),
    ("„Nebelwart“ bezeichnet eine Person, die Nebelleitungen wartet.", "de", ("Nebelwart", "quoted-bezeichnet")),
    ("In dieser Richtlinie bezeichnet „Dunst“ einen leichten Nebel.", "de", ("Dunst", "bezeichnet-enum")),
    ("D bezeichnet den Nenndurchmesser des Rohres.", "de", ("D", "symbol-bezeichnet")),
    ("Leitungen, die mehrere Gebäude versorgen, werden als „Sammelleitungen“ bezeichnet.", "de", ("Sammelleitungen", "als-bezeichnet")),
    ("Eine Leitung ohne Absperrung gilt als „offene Leitung“.", "de", ("offene Leitung", "gilt-als")),
    ("Als „Nebelspeicher“ wird jeder Behälter bezeichnet, in dem Nebel lagert.", "de", ("Nebelspeicher", "als-wird-bezeichnet")),
    ("For the purposes of this Article, a ‘small pipe’ is a pipe narrower than 10 mm.", "en", ("small pipe", "article-quoted-term")),
    ("Unter Nebelwerken ist jede Anlage zu verstehen, die Nebel erzeugt.", "de", ("Nebelwerken", "unter-zu-verstehen")),
    ("Die Anlage des Betreibers (im Folgenden „Hauptanlage“) wird jährlich geprüft.", "de", ("Hauptanlage", "im-folgenden")),
    ("Die zuständige Stelle des Landes (Nebelaufsicht) prüft die Anlagen.", "de", ("Nebelaufsicht", "klammer")),
    ("For the purposes of this Regulation, fog means water droplets suspended in air.", "en", ("fog", "means")),
    ("‘Fog pipe’ shall mean a pipe that carries fog.", "en", ("Fog pipe", "means")),
    ("In this clause, a sample is a quantity of fog taken from a pipe.", "en", ("sample", "in-this-clause")),
    ("The Commission (hereinafter ‘the Agency’) keeps the register.", "en", ("Agency", "hereinafter")),
    ("Each harbour shall appoint a person trained in fog detection (hereinafter: ‘fog warden’).", "en", ("fog warden", "hereinafter")),
    ("In this section “fog bank” means a dense layer of fog above water.", "en", ("fog bank", "means")),
    ("Boats may sail only under a written permission of the harbour (a “fog permit”).", "en", ("fog permit", "quoted-designation")),
    ("Fog is a suspension of water droplets in air.", "en", ("Fog", "copula")),
]
NOT_DEFINITIONS = [
    ("Der Antrag ist schriftlich zu stellen.", "de"),
    ("Die Behörde kann Ausnahmen zulassen.", "de"),
    ("Zuständig ist die Nebelaufsicht.", "de"),
    ("Die Messung ist Sache des Betreibers.", "de"),
    ("Das Gesetz über erfundene Nebelleitungen (Nebelleitungsgesetz – NebLG) gilt ab 2086.", "de"),
    ("Die Anlage nach Anhang II (Modul B) ist zu prüfen.", "de"),
    ("Member States shall designate a competent authority.", "en"),
    ("The operator is responsible for the measurement.", "en"),
]


@pytest.mark.parametrize(("sentence", "language", "expected"), EMBEDDED, ids=[e[2][1] + ":" + e[2][0] for e in EMBEDDED])
def test_embedded_wording_defines_its_term(sentence, language, expected):
    found = {(hit.term, hit.rule) for hit in patterns.embedded(sentence, language, inside_unit=False)}
    assert expected in found


@pytest.mark.parametrize(("sentence", "language"), NOT_DEFINITIONS)
def test_look_alikes_define_nothing(sentence, language):
    assert patterns.embedded(sentence, language, inside_unit=False) == []


def test_inside_a_definitions_unit_only_parenthetical_forms_are_read_here():
    assert patterns.embedded("Ein Nebelzähler ist ein Messgerät.", "de", inside_unit=True) == []
    hits = patterns.embedded("Nebelwarte (Personen, die Nebelleitungen warten und prüfen)", "de", inside_unit=True)
    assert [(h.term, h.rule) for h in hits] == [("Nebelwarte", "term-then-definition")]


@pytest.mark.parametrize(("sentence", "expected"), [
    ("Nebelanlagen umfassen Erzeuger, Leitungen und Speicher.", ("Nebelanlagen", "umfasst")),
    ("Zur Nebelanlage gehören auch die Absperrungen.", ("Nebelanlage", "extension")),
    ("Messstationen gelten als Nebelanlagen.", ("Nebelanlagen", "deeming")),
])
def test_unit_sentences(sentence, expected):
    assert patterns.unit_sentence(sentence) == expected


@pytest.mark.parametrize(("line", "expected"), [
    ("t Taupunkttemperatur, in Grad Celsius", ("t", None)),
    ("R e/t (Elastizitätsgrenze) bezeichnet folgende Werte:", ("R e/t", "Elastizitätsgrenze")),
    ("Prüfung der Leitungen", None),
    ("und weitere Angaben", None),
])
def test_symbol_lines(line, expected):
    assert patterns.symbol_line(line) == expected


def test_spans_point_into_the_original_sentence_with_soft_hyphens_and_a_sentence_number():
    sentence = "2 Die Anlage des Betrei­ bers (im Folgenden „Haupt­ anlage“) wird geprüft."
    hit = next(h for h in patterns.embedded(sentence, "de", inside_unit=False) if h.rule == "im-folgenden")
    assert hit.span is not None and sentence[hit.span[0]:hit.span[1]] == sentence[2:]


def test_a_full_stop_inside_an_editorial_bracket_ends_its_sentence_before_footnote_and_sentence_numbers():
    from odos.definitions.text import sentences
    text = ("[Werden Turmnachweise bescheinigt, entfällt die Prüfung.] 3 3 Einer Prüfung bedarf es nicht, soweit die Nachweise "
            "allgemein geprüft sind (Turmtypenprüfung). 4 Das gilt auch für Abs. 2 Nr. 3.")
    parts = [text[a:b] for a, b in sentences(text)]
    assert parts == ["[Werden Turmnachweise bescheinigt, entfällt die Prüfung.]",
                     "3 3 Einer Prüfung bedarf es nicht, soweit die Nachweise allgemein geprüft sind (Turmtypenprüfung).",
                     "4 Das gilt auch für Abs. 2 Nr. 3."]
    assert patterns._cleaned(parts[1])[0].startswith("Einer Prüfung")  # both printed numbers are not part of the sentence
