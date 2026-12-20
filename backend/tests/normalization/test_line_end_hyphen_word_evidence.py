"""A hyphen at a line end that Docling dropped: a word division when its left part is no word of the document.

German typesetting divides words at line ends ("beispiels-|weise"). Docling joins the two parts and drops the hyphen; the
PDF still prints it. Where the document itself shows neither the hyphenated nor the joined form, the left part decides:
a fragment that the document never prints as a word of its own ("beispiels", "zugekehr") cannot stand before a hyphen
of a compound, so the hyphen only divided one word and Docling's join stands. A left part that is a word in its own
right ("Auf-sicht"), an address or an all-caps abbreviation keeps the printed hyphen, still unresolved. A complete
-isch/-lich adjective before a lowercase word of six or more letters ("öffentlich-rechtlich") is a compound of two
adjectives, which German always writes with a hyphen: kept, verified. All texts are invented.
"""

from __future__ import annotations

import pytest

from odos.normalization.source_text import Lexicon, _decide_hyphen

RULE = "left_part_not_a_word_in_document"


@pytest.mark.parametrize(("left", "right"), [
    ("Die Wände, die den Grenzen zugekehr", "ten Wände sind"),
    ("Anlagen wie beispiels", "weise Rolltore"),
    ("Die Pläne sind vorzule", "gen."),
    ("Bauteile der sicherheits", "technischen Anlagen"),
])  # fmt: skip
def test_a_left_part_that_is_no_word_of_the_document_is_a_word_division(left, right):
    lex = Lexicon(["Die Wände sind an der Grenze zu errichten. Rolltore sind zulässig.", "Weitere Anlagen sind technisch zu prüfen."])
    insert, status, rule, evidence = _decide_hyphen(left, right, lex)
    assert (insert, status, rule) == ("", "verified", RULE)
    assert "printed nowhere as a word of its own" in evidence


@pytest.mark.parametrize(("left", "right", "printed"), [
    # the left part is a word of its own in the document: a compound with a hyphen is possible
    ("unter der Auf", "sicht der Behörde", "Die Behörde prüft auf Antrag."),
    ("die Arbeiten werden fort", "gesetzt", "Die Arbeiten gehen fort."),
])  # fmt: skip
def test_a_left_part_that_can_stand_alone_keeps_the_printed_hyphen(left, right, printed):
    insert, status, rule, _ = _decide_hyphen(left, right, Lexicon([printed]))
    assert (insert, status) == ("-", "unresolved") and rule != RULE


@pytest.mark.parametrize(("left", "right"), [
    ("die öffentlich", "rechtlichen Vorschriften"),
    ("die medizinisch", "technischen Geräte"),
    ("Grundlagenwissen im thematisch", "naturwissenschaftlichen Bereich"),
])  # fmt: skip
def test_an_adjective_before_a_word_of_its_own_length_keeps_the_hyphen(left, right):
    insert, status, rule, _ = _decide_hyphen(left, right, Lexicon(["Die Vorschriften gelten."]))
    assert (insert, status, rule) == ("-", "verified", "hyphen_between_adjective_and_word")


def test_a_short_verb_ending_after_an_adjective_form_is_not_taken_for_a_compound():
    """ "ermöglich-|te" divides a verb: the short ending is no word that could follow a compound hyphen."""
    insert, status, rule, _ = _decide_hyphen("die Behörde ermöglich", "te die Prüfung", Lexicon(["Die Behörde prüft."]))
    assert status == "unresolved" and rule != "hyphen_between_adjective_and_word"


def test_an_address_keeps_its_hyphen():
    insert, status, rule, _ = _decide_hyphen("siehe www.beispiel.de/mitwir", "ken/normen", Lexicon(["Sonstiger Text."]))
    assert (insert, status) == ("-", "unresolved") and rule != RULE


def test_an_all_caps_left_part_keeps_its_hyphen():
    insert, status, rule, _ = _decide_hyphen("nach dem Verfahren der ABC", "immissionsschutz", Lexicon(["Sonstiger Text."]))
    assert (insert, status) == ("-", "unresolved") and rule != RULE


def test_a_word_divided_at_a_pdf_line_end_mark_is_no_word_of_its_own():
    """The PDF text layer marks a line-end hyphen with a control character ("zugekehr\\x02ten"): the fragment before
    it is not printed as a word of its own, even though no letter follows it directly."""
    lex = Lexicon(["Die den Grenzen zugekehr\x02ten Wände", "werden be￾grenzt."])
    assert not lex.is_word("zugekehr") and not lex.is_word("be")
    assert _decide_hyphen("die zugekehr", "ten Wände", lex)[2] == RULE


def test_document_evidence_still_decides_first():
    """Where the document prints the hyphenated form mid-line, the hyphen is the word's own, whatever its left part."""
    lex = Lexicon(["Die Kinder-garten-Ordnung gilt.", "Der Kinder-gartenweg ist frei."])
    assert _decide_hyphen("der Kinder", "garten", lex)[:3] == ("-", "verified", "hyphenated_form_elsewhere_in_document")
