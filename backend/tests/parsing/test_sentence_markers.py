"""Satz numbers versus numbers inside citations (fictional text).

A printed Satz number is matched to the first number at a sentence start after the previous one. A citation such as
"§ 30 Abs. 2 Nr. 1" puts a number after an abbreviation that ends with a period; taken as Satz 2, it cut Satz 1 after
"Abs." and merged the real Satz 2 into it (found in a German building code: three Absätze of 673 sentences)."""

from odos.parsing.sentences import _number_candidates

TEXT = ("1 Abstände nach § 30 Abs. 2 Nr. 1 und § 32 Abs. 2 müssen auf dem Flurstück liegen. "
        "2 Sie dürfen auch auf Wegen liegen. 3 Abstände im Sinne des Satzes 1 dürfen sich erstrecken.")


def test_a_number_after_a_citation_abbreviation_is_no_satz_number():
    found = _number_candidates(TEXT)
    assert [n for _, n in found] == ["1", "2", "3"]
    assert TEXT[found[1][0]:].startswith("2 Sie dürfen")
    assert TEXT[found[2][0]:].startswith("3 Abstände im Sinne")


def test_every_citation_abbreviation_is_skipped_and_real_sentence_starts_are_kept():
    text = "1 Es gilt Art. 3 Satz 1. 2 Nach Nr. 4 Buchst. 5 Unterabs. 6 Anl. 7 Tab. 8 Wird verfahren. 3 Ende."
    assert [n for _, n in _number_candidates(text)] == ["1", "2", "3"]
    # after a sentence that ends with an ordinary word and a period, a number still starts a sentence
    assert [n for _, n in _number_candidates("1 Der Bau ist zulässig. 2 Die Frist beträgt 3 Monate.")] == ["1", "2"]


def test_a_sentence_may_start_in_the_last_list_item_but_not_in_an_earlier_one():
    from types import SimpleNamespace

    from odos.document_model import ElementType as T
    from odos.parsing.sentences import _punctuation

    def el(id_, type_, text):
        return SimpleNamespace(id=id_, type=type_, title=None, content_text=text)

    lead, one, two = (el("u/t", T.TEXT, "Es gilt:"), el("u/n1", T.NUMMER, "Alpha ist zulässig. Beta entfällt."),
                      el("u/n2", T.NUMMER, "Gamma ist zulässig. Die Sicherung entfällt."))
    unit = SimpleNamespace(id="u")
    sentences, _ = _punctuation(unit, [lead, two], {T.NUMMER})
    assert [[(r.element_id, r.start, r.end) for r in s.ranges] for s in sentences] == [
        [("u/t", 0, 8), ("u/n2", 0, 19)], [("u/n2", 20, len(two.content_text))]]
    assert _punctuation(unit, [lead, one, two], {T.NUMMER})[0] is None  # the sentence of "1." would end inside a list item
