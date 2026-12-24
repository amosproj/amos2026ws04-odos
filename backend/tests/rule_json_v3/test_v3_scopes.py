"""The forms a statement of applicability can take, on an invented document (a fictional ordinance on boat jetties that
corresponds to no real provision). Each form has a faithful rule set and the incorrect forms a model has written for
such statements; the oracle shows what the incorrect form does to an object, and the validator must name it, while the
faithful set raises none of the findings.

Covered: a statement that lets only some provisions apply to a class of objects (`except`), a restriction stated for a
class only (`for`), a rule about a part of the scope's subject (governed through a declared relation), a scope of a part
next to the scope of the document, a missing fact (never "not applicable" or "compliant"), the correction guards for
scopes, and what a reviewer's decision on a scope is bound to.

Handwritten reference rule sets (no model output); the oracle is the test evaluator of `oracle.py`."""

from __future__ import annotations

import copy

import pytest
from fastapi import HTTPException

from odos import rule_reviews
from odos.llm.extraction import correction
from odos.rule_json import model, review
from odos.rule_json.validate import validate

from . import oracle


def node(element, kind, text=None, children=(), **more):
    return {"id": element, "type": kind, **({"text": text} if text else {}), **more, **({"children": list(children)} if children else {})}


LEGAL = {
    "schemaVersion": "1.0", "id": "odos-test-bootssteg-001", "title": "Fiktive Verordnung über Bootsstege (Testdokument)",
    "shortTitle": "Fiktive BStV", "documentType": "regulation", "legalSystem": "test", "language": "de",
    "subject": "Erfundenes Testdokument; es entspricht keiner realen Vorschrift.",
    "structure": [
        node("doc/art-1", "article", number="1", title="Anwendungsbereich", children=[
            node("doc/art-1/para-1", "paragraph", "Diese Verordnung gilt für Bootsstege an Binnengewässern.", number="1"),
            node("doc/art-1/para-2", "paragraph", "Für Bootsstege, die an höchstens 30 Tagen im Jahr aufgebaut sind, gelten nur "
                 "Artikel 3 und Anhang Nummer 2.", number="2"),
            node("doc/art-1/para-3", "paragraph", "Für schwimmende Bootsstege gilt diese Verordnung nur, wenn sie länger als 12 m sind.", number="3"),
            node("doc/art-1/para-4", "paragraph", "Diese Verordnung gilt nicht für:", number="4", children=[
                node("doc/art-1/para-4/pt-a", "point", "Bootsstege in Werften;", number="a", marker="a)"),
                node("doc/art-1/para-4/pt-b", "point", "Bootsstege, die ausschließlich dem Rettungsdienst dienen.", number="b", marker="b)")]),
        ]),
        node("doc/art-2", "article", number="2", title="Breite", children=[
            node("doc/art-2/para-1", "paragraph", "Bootsstege müssen mindestens 1,5 m breit sein.", number="1")]),
        node("doc/art-3", "article", number="3", title="Rettungsmittel", children=[
            node("doc/art-3/para-1", "paragraph", "An jedem Bootssteg muss ein Rettungsring vorhanden sein.", number="1")]),
        node("doc/art-4", "article", number="4", title="Leitern", children=[
            node("doc/art-4/para-1", "paragraph", "Leitern an Bootsstegen müssen mindestens 1 m unter die Wasserlinie reichen.", number="1")]),
        node("doc/anh", "annex", title="Zusätzliche Anforderungen", children=[
            node("doc/anh/h-1", "heading", number="1", title="Beleuchtung", children=[
                node("doc/anh/h-1/txt-1", "text", "Bootsstege müssen eine Beleuchtung haben.")]),
            node("doc/anh/h-2", "heading", number="2", title="Kennzeichnung", children=[
                node("doc/anh/h-2/txt-1", "text", "Bootsstege müssen mit der zulässigen Personenzahl gekennzeichnet sein.")]),
        ]),
    ],
}
ENTITIES = {"bootssteg": {"label": "Bootssteg"}, "leiter": {"label": "Leiter"}}
FACTS = {
    "bootssteg.an_binnengewaesser": {"label": "an einem Binnengewässer", "type": "boolean"},
    "bootssteg.in_werft": {"label": "in einer Werft", "type": "boolean"},
    "bootssteg.nur_rettungsdienst": {"label": "nur für den Rettungsdienst", "type": "boolean"},
    "bootssteg.kurzzeitig_aufgebaut": {"label": "höchstens 30 Tage im Jahr aufgebaut", "type": "boolean"},
    "bootssteg.schwimmend": {"label": "schwimmend", "type": "boolean"},
    "bootssteg.laenge": {"label": "Länge", "type": "quantity", "unit": "m"},
    "bootssteg.breite": {"label": "Breite", "type": "quantity", "unit": "m"},
    "bootssteg.hat_rettungsring": {"label": "Rettungsring vorhanden", "type": "boolean"},
    "bootssteg.hat_beleuchtung": {"label": "Beleuchtung vorhanden", "type": "boolean"},
    "bootssteg.personenzahl_gekennzeichnet": {"label": "zulässige Personenzahl gekennzeichnet", "type": "boolean"},
    "leiter.tiefe_unter_wasserlinie": {"label": "Tiefe unter der Wasserlinie", "type": "quantity", "unit": "m"},
    "leiter.bootssteg": {"label": "Bootssteg der Leiter", "type": "relation", "items": "bootssteg"},
}
PUBLIC = {"bootssteg.oeffentlich": {"label": "öffentlich zugänglich", "type": "boolean"}}  # read by the variants only
REVIEW = {"status": "draft", "origin": "handwritten"}


def f(name, src=None):
    return {"fact": name, **({"src": src} if src else {})}


def q(op, name, value, src=None):
    return {"op": op, "args": [{"fact": name}, {"value": value, "unit": "m"}], **({"src": src} if src else {})}


def AND(*xs):
    return {"op": "and", "args": list(xs)}


def req(rule_id, src, require, subject="bootssteg", **more):
    return {"id": rule_id, "type": "requirement", "modality": "must", "subject": subject, "text": rule_id, "src": [src],
            "reading": {"modal": "müssen"}, "require": require, "review": dict(REVIEW), **more}


# "Diese Verordnung gilt für … / gilt nicht für: a), b)"
DOCUMENT = {"id": "s-1", "governs": "document", "subject": "bootssteg", "text": "Bootsstege an Binnengewässern, ohne Werften und Rettungsdienst",
            "src": ["doc/art-1/para-1", "doc/art-1/para-4"], "when": f("bootssteg.an_binnengewaesser", "doc/art-1/para-1"),
            "unless": [f("bootssteg.in_werft", "doc/art-1/para-4/pt-a"), f("bootssteg.nur_rettungsdienst", "doc/art-1/para-4/pt-b")]}
# "Für X gelten nur Artikel 3 und Anhang Nummer 2": everything else does not apply to X
ONLY_SOME = {"id": "s-2", "governs": "document", "except": ["doc/art-3", "doc/anh/h-2"], "subject": "bootssteg",
             "text": "Für kurzzeitig aufgebaute Bootsstege gelten nur Artikel 3 und Anhang Nummer 2", "src": ["doc/art-1/para-2"],
             "unless": [f("bootssteg.kurzzeitig_aufgebaut", "doc/art-1/para-2")]}
# "Für X gilt die Verordnung nur, wenn Y": restricted are the X, by Y
CLASS = {"id": "s-3", "governs": "document", "subject": "bootssteg", "text": "Schwimmende Bootsstege nur über 12 m Länge",
         "src": ["doc/art-1/para-3"], "for": f("bootssteg.schwimmend"), "when": q(">", "bootssteg.laenge", 12)}
SCOPES = [DOCUMENT, ONLY_SOME, CLASS]

WIDTH = req("r-2", "doc/art-2/para-1", q(">=", "bootssteg.breite", 1.5))
RING = req("r-3", "doc/art-3/para-1", f("bootssteg.hat_rettungsring"))
LADDER = req("r-4", "doc/art-4/para-1", q(">=", "leiter.tiefe_unter_wasserlinie", 1), subject="leiter")
LIGHT = req("r-a1", "doc/anh/h-1/txt-1", f("bootssteg.hat_beleuchtung"))
SIGN = req("r-a2", "doc/anh/h-2/txt-1", f("bootssteg.personenzahl_gekennzeichnet"))
RULES = [WIDTH, RING, LADDER, LIGHT, SIGN]
SCOPE_CODES = {"scope_allow_list_missing", "scope_condition_without_class", "scope_class_without_condition", "scope_governs_own_provision", "scope_parts",
               "scope_without_rules", "scope_relation_ambiguous", "overlapping_scope", "exclusions_incomplete", "exclusion_not_stated",
               "scope_missing", "unknown_element", "unused_fact", "constant_condition"}


def ruleset(scopes=SCOPES, rules=RULES, facts=FACTS) -> dict:
    out = {"schemaVersion": "3.0", "document": {"id": LEGAL["id"], "title": LEGAL["title"]}, "entities": copy.deepcopy(ENTITIES),
           "facts": copy.deepcopy(facts), "scopes": copy.deepcopy(list(scopes)), "rules": copy.deepcopy(list(rules))}
    if "bootssteg.oeffentlich" in model.facts_used(out["scopes"]):
        out["facts"].update(copy.deepcopy(PUBLIC))
    return out


def changed(record, **parts):
    out = copy.deepcopy(record)
    for key, value in parts.items():
        key = key.rstrip("_")
        if value is None:
            out.pop(key, None)
        else:
            out[key] = value
    return out


def scope_findings(rs) -> set[tuple[str, str]]:
    return {(x["code"], x["category"]) for x in validate(rs, LEGAL).findings if x["code"] in SCOPE_CODES}


def m(value):
    return {"value": value, "unit": "m"}


def jetty(**facts):
    base = {"an_binnengewaesser": True, "in_werft": False, "nur_rettungsdienst": False, "kurzzeitig_aufgebaut": False, "schwimmend": False,
            "breite": m(2), "hat_rettungsring": True, "hat_beleuchtung": True, "personenzahl_gekennzeichnet": True}
    base.update(facts)
    return {"entity": "bootssteg", "facts": {f"bootssteg.{k}": v for k, v in base.items() if v is not None}}


def ladder(of=..., depth=1.2):
    facts = {"leiter.tiefe_unter_wasserlinie": m(depth)}
    if of is not ...:
        facts["leiter.bootssteg"] = of
    return {"entity": "leiter", "facts": facts}


def status(rs, rule_id, obj) -> str:
    o = oracle.RuleSet(rs)
    return oracle.evaluate(o, o.rules[rule_id], obj)["status"]


# ── the faithful rule set ─────────────────────────────────────────────────────────────────────────────────────────────
def test_the_faithful_scopes_are_valid_and_raise_no_scope_finding():
    rs = ruleset()
    assert scope_findings(rs) == set()
    assert [x for x in validate(rs, LEGAL).findings if x["category"] == "invalid_logic"] == []


def test_the_schema_accepts_the_forms_of_a_scope():
    from odos.rule_json.schemas import rule_set_validator
    assert list(rule_set_validator().iter_errors(ruleset())) == []
    listed = changed(CLASS, governs=["doc/art-2", "doc/anh"])
    assert list(rule_set_validator().iter_errors(ruleset([DOCUMENT, listed]))) == []
    for bad in (changed(CLASS, governs=[]), changed(CLASS, governs=["doc/art-2", "doc/art-2"]), changed(ONLY_SOME, except_="doc/art-3")):
        assert list(rule_set_validator().iter_errors(ruleset([DOCUMENT, bad])))


# ── "Für X gelten nur …": only the named provisions apply to X ────────────────────────────────────────────────────────
@pytest.mark.parametrize("rule_id, obj, expected", [
    ("r-2", jetty(), "COMPLIANT"),
    ("r-2", jetty(breite=m(1)), "NON_COMPLIANT"),
    ("r-2", jetty(kurzzeitig_aufgebaut=True, breite=m(1)), "NOT_APPLICABLE"),          # not among the provisions that apply
    ("r-a1", jetty(kurzzeitig_aufgebaut=True, hat_beleuchtung=False), "NOT_APPLICABLE"),
    ("r-3", jetty(kurzzeitig_aufgebaut=True, hat_rettungsring=False), "NON_COMPLIANT"),  # Artikel 3 still applies
    ("r-a2", jetty(kurzzeitig_aufgebaut=True), "COMPLIANT"),                            # Anhang Nummer 2 still applies
    ("r-3", jetty(kurzzeitig_aufgebaut=True, in_werft=True), "NOT_APPLICABLE"),          # never wider than the document
    ("r-2", jetty(kurzzeitig_aufgebaut=None), "UNKNOWN_APPLICABILITY"),                 # a missing fact is not "false"
    ("r-3", jetty(kurzzeitig_aufgebaut=None), "COMPLIANT"),                             # decided without that fact
])
def test_a_statement_that_lets_only_some_provisions_apply_reaches_exactly_the_others(rule_id, obj, expected):
    assert status(ruleset(), rule_id, obj) == expected


def test_the_allow_list_written_as_a_condition_of_its_provisions_is_inverted_and_reported():
    # the form a model wrote: the provisions that still apply become conditional on the class
    inverted = {"id": "s-2", "governs": ["doc/art-3", "doc/anh/h-2"], "subject": "bootssteg", "text": ONLY_SOME["text"],
                "src": ["doc/art-1/para-2"], "when": f("bootssteg.kurzzeitig_aufgebaut")}
    rs = ruleset([DOCUMENT, inverted, CLASS])
    assert status(rs, "r-3", jetty(hat_rettungsring=False)) == "NOT_APPLICABLE"       # wrong: a permanent jetty needs the ring
    assert status(rs, "r-2", jetty(kurzzeitig_aufgebaut=True, breite=m(1))) == "NON_COMPLIANT"  # wrong: Artikel 2 does not apply
    assert ("scope_allow_list_missing", "potential_issue") in scope_findings(rs)
    assert governed(rs, "s-2") == ["r-3", "r-a2"] and governed(ruleset(), "s-2") == ["r-2", "r-4", "r-a1"]


def governed(rs, scope_id):
    return review.governed_rules(rs, scope_id)


# ── "Für X gilt … nur, wenn Y": a restriction for a class of objects ──────────────────────────────────────────────────
@pytest.mark.parametrize("obj, expected", [
    (jetty(schwimmend=True, laenge=m(8), breite=m(1)), "NOT_APPLICABLE"),
    (jetty(schwimmend=True, laenge=m(15), breite=m(1)), "NON_COMPLIANT"),
    (jetty(schwimmend=False, breite=m(1)), "NON_COMPLIANT"),                 # a fixed jetty: its length does not matter
    (jetty(schwimmend=False, laenge=m(8)), "COMPLIANT"),
    (jetty(schwimmend=None, laenge=m(8)), "UNKNOWN_APPLICABILITY"),
    (jetty(schwimmend=True), "UNKNOWN_APPLICABILITY"),                      # length missing
    (jetty(schwimmend=None, laenge=m(15)), "COMPLIANT"),                    # applies whichever class it is
])
def test_a_restriction_for_a_class_restricts_only_that_class(obj, expected):
    assert status(ruleset(), "r-2", obj) == expected


def test_the_class_written_as_the_condition_excludes_every_other_object_and_is_reported():
    inverted = changed(CLASS, for_=None, when=AND(f("bootssteg.schwimmend"), q(">", "bootssteg.laenge", 12)))
    rs = ruleset([DOCUMENT, ONLY_SOME, inverted])
    assert status(rs, "r-2", jetty(schwimmend=False, breite=m(1))) == "NOT_APPLICABLE"  # wrong: the ordinance covers fixed jetties
    assert ("scope_condition_without_class", "potential_issue") in scope_findings(rs)
    # a condition of the whole document in the same wording position is not such a class ("Diese Verordnung gilt für …")
    assert ("scope_condition_without_class", "potential_issue") not in scope_findings(ruleset([DOCUMENT, ONLY_SOME]))


# ── a rule about a part of the scope's subject ────────────────────────────────────────────────────────────────────────
@pytest.mark.parametrize("obj, expected", [
    (ladder(jetty()), "COMPLIANT"),
    (ladder(jetty(), depth=0.5), "NON_COMPLIANT"),
    (ladder(jetty(in_werft=True), depth=0.5), "NOT_APPLICABLE"),             # the jetty is excluded, so is its ladder
    (ladder(jetty(kurzzeitig_aufgebaut=True), depth=0.5), "NOT_APPLICABLE"),  # Artikel 4 is not among the provisions that apply
    (ladder(jetty(schwimmend=True, laenge=m(8)), depth=0.5), "NOT_APPLICABLE"),
    (ladder(depth=0.5), "UNKNOWN_APPLICABILITY"),                            # no jetty recorded: never "non-compliant"
    (ladder(jetty(in_werft=None), depth=0.5), "UNKNOWN_APPLICABILITY"),
])
def test_a_scope_reaches_a_rule_about_a_part_through_the_declared_relation(obj, expected):
    assert status(ruleset(), "r-4", obj) == expected


def test_a_rule_about_a_part_without_a_relation_is_not_governed_and_reported():
    facts = {k: v for k, v in FACTS.items() if k != "leiter.bootssteg"}
    rs = ruleset(facts=facts)
    assert model.governing_scopes(rs, LADDER) == []
    assert status(rs, "r-4", ladder(depth=0.5)) == "NON_COMPLIANT"  # decided although the ordinance may not cover the jetty
    found = [x for x in validate(rs, LEGAL).findings if x["code"] == "scope_without_rules"]
    assert found and all("r-4" in x["message"] or "1 of" in x["message"] for x in found)
    assert not [x for x in validate(ruleset(), LEGAL).findings if x["code"] in ("scope_without_rules", "unused_fact")]
    assert "leiter.bootssteg" in model.dependencies(ruleset(), LADDER).facts


def test_two_relations_to_the_scopes_subject_are_reported_as_ambiguous():
    facts = {**FACTS, "leiter.nachbarsteg": {"label": "benachbarter Bootssteg", "type": "relation", "items": "bootssteg"}}
    assert ("scope_relation_ambiguous", "potential_issue") in scope_findings(ruleset(facts=facts))


# ── a scope of a part next to the scope of the document ───────────────────────────────────────────────────────────────
PART = {"id": "s-4", "governs": "doc/anh", "subject": "bootssteg", "text": "Der Anhang gilt für öffentlich zugängliche Bootsstege",
        "src": ["doc/anh"], "when": f("bootssteg.oeffentlich")}


@pytest.mark.parametrize("rule_id, obj, expected", [
    ("r-a1", jetty(oeffentlich=True, hat_beleuchtung=False), "NON_COMPLIANT"),
    ("r-a1", jetty(oeffentlich=False, hat_beleuchtung=False), "NOT_APPLICABLE"),
    ("r-a1", jetty(oeffentlich=True, in_werft=True, hat_beleuchtung=False), "NOT_APPLICABLE"),  # the part scope adds, never widens
    ("r-a1", jetty(hat_beleuchtung=False), "UNKNOWN_APPLICABILITY"),
    ("r-2", jetty(oeffentlich=False, breite=m(1)), "NON_COMPLIANT"),                            # not a rule of the annex
    ("r-a2", jetty(oeffentlich=True, kurzzeitig_aufgebaut=True, personenzahl_gekennzeichnet=False), "NON_COMPLIANT"),
])
def test_the_scope_of_a_part_adds_to_the_scope_of_the_document(rule_id, obj, expected):
    rs = ruleset([*SCOPES, PART])
    assert status(rs, rule_id, obj) == expected
    assert ("overlapping_scope", "potential_issue") not in scope_findings(rs)


def test_two_plain_scopes_of_the_same_part_and_subject_are_still_reported_as_overlapping():
    twice = changed(DOCUMENT, id="s-9", when=f("bootssteg.oeffentlich"), unless=None, src=["doc/art-1/para-1"])
    assert ("overlapping_scope", "potential_issue") in scope_findings(ruleset([*SCOPES, twice]))


# ── what a scope names ────────────────────────────────────────────────────────────────────────────────────────────────
def test_a_scope_that_governs_the_provision_stating_it_is_reported():
    own = changed(DOCUMENT, governs="doc/art-1")
    rs = ruleset([own, ONLY_SOME, CLASS])
    assert ("scope_governs_own_provision", "potential_issue") in scope_findings(rs)
    assert governed(rs, "s-1") == []
    assert status(rs, "r-2", jetty(in_werft=True, breite=m(1))) == "NON_COMPLIANT"  # wrong: the exclusion reaches no rule


def test_parts_that_do_not_fit_or_do_not_exist_are_reported():
    outside = changed(ONLY_SOME, governs=["doc/art-2"], except_=["doc/art-3"])
    assert ("scope_parts", "invalid_logic") in scope_findings(ruleset([DOCUMENT, outside, CLASS]))
    both = changed(CLASS, governs=["document", "doc/art-2"])
    assert ("scope_parts", "invalid_logic") in scope_findings(ruleset([DOCUMENT, ONLY_SOME, both]))
    unknown = changed(ONLY_SOME, except_=["doc/art-3", "doc/art-9"])
    assert ("unknown_element", "source_mismatch") in scope_findings(ruleset([DOCUMENT, unknown, CLASS]))
    constant = changed(CLASS, for_=True)
    assert ("constant_condition", "invalid_logic") in scope_findings(ruleset([DOCUMENT, ONLY_SOME, constant]))


def test_an_exclusion_list_binds_only_the_scope_that_cites_it():
    # the three statements of Artikel 1 are three scopes; the list of paragraph 4 belongs to the first alone
    assert ("exclusions_incomplete", "potential_issue") not in scope_findings(ruleset())
    short = changed(DOCUMENT, unless=DOCUMENT["unless"][:1])
    found = [x for x in validate(ruleset([short, ONLY_SOME, CLASS]), LEGAL).findings if x["code"] == "exclusions_incomplete"]
    assert len(found) == 1 and "s-1" in found[0]["message"]


def test_the_restricting_wording_states_the_exclusion_of_an_allow_list():
    assert ("exclusion_not_stated", "potential_issue") not in scope_findings(ruleset())
    invented = changed(DOCUMENT, unless=[*DOCUMENT["unless"], f("bootssteg.oeffentlich", "doc/art-1/para-1")])
    assert ("exclusion_not_stated", "potential_issue") in scope_findings(ruleset([invented, ONLY_SOME, CLASS]))


# ── corrections of a scope ────────────────────────────────────────────────────────────────────────────────────────────
INVERTED_ALLOW = {"id": "s-2", "governs": ["doc/art-3", "doc/anh/h-2"], "subject": "bootssteg", "text": ONLY_SOME["text"],
                  "src": ["doc/art-1/para-2"], "when": f("bootssteg.kurzzeitig_aufgebaut")}
INVERTED_CLASS = changed(CLASS, for_=None, when=AND(f("bootssteg.schwimmend"), q(">", "bootssteg.laenge", 12)))


def regression(before, after, *codes):
    return correction.regression(before, after, set(codes), {}, {**FACTS, **PUBLIC})


def test_a_correction_changes_what_a_scope_reaches_only_when_a_problem_is_about_it():
    assert "changes what the scope governs" in regression(DOCUMENT, changed(DOCUMENT, governs="doc/art-2"), "exclusions_incomplete")
    assert "excepts doc/art-2" in regression(DOCUMENT, changed(DOCUMENT, except_=["doc/art-2"]), "exclusion_unresolved")
    assert "which the original excepts" in regression(ONLY_SOME, changed(ONLY_SOME, except_=["doc/art-3"]), "scope_allow_list_missing")
    assert "restricts the scope to a class" in regression(DOCUMENT, changed(DOCUMENT, for_=f("bootssteg.schwimmend")), "exclusions_incomplete")
    assert "drops the class" in regression(CLASS, changed(CLASS, for_=None), "exclusion_unresolved")
    # the faithful counterparts: the correction a scope finding asks for is taken
    assert regression(INVERTED_ALLOW, ONLY_SOME, "scope_allow_list_missing") is None
    assert regression(INVERTED_CLASS, CLASS, "scope_condition_without_class") is None
    assert regression(changed(DOCUMENT, governs="doc/art-1"), DOCUMENT, "scope_governs_own_provision") is None


def test_a_correction_of_a_scopes_form_keeps_everything_the_statement_reads():
    lost = changed(CLASS, when=None)  # "for schwimmend" without the length: every floating jetty would be excluded or covered
    assert "no longer reads bootssteg.laenge" in regression(INVERTED_CLASS, lost, "scope_condition_without_class")
    emptied = changed(ONLY_SOME, unless=None)
    assert "no longer reads bootssteg.kurzzeitig_aufgebaut" in regression(INVERTED_ALLOW, emptied, "scope_allow_list_missing")
    assert "drops 1 exclusion(s)" in regression(DOCUMENT, changed(DOCUMENT, unless=DOCUMENT["unless"][:1]), "exclusion_unresolved")


# ── review: what a decision on a scope is bound to ────────────────────────────────────────────────────────────────────
def test_the_rules_a_scope_governs_follow_its_parts_and_its_exceptions():
    rs = ruleset([*SCOPES, PART])
    assert governed(rs, "s-1") == ["r-2", "r-3", "r-4", "r-a1", "r-a2"]
    assert governed(rs, "s-2") == ["r-2", "r-4", "r-a1"]
    assert governed(rs, "s-4") == ["r-a1", "r-a2"]


def test_a_change_of_what_a_scope_reaches_changes_its_hash_and_the_hashes_of_the_rules_concerned():
    rs = ruleset()
    wider = ruleset([DOCUMENT, changed(ONLY_SOME, except_=["doc/art-3"]), CLASS])  # Anhang Nummer 2 is no longer excepted
    assert review.scope_dependency_sha256(rs, "s-2") != review.scope_dependency_sha256(wider, "s-2")
    before, after = review.dependency_hashes(rs), review.dependency_hashes(wider)
    assert before["r-a2"] != after["r-a2"] and before["r-3"] == after["r-3"]
    other_class = ruleset([DOCUMENT, ONLY_SOME, changed(CLASS, for_=f("bootssteg.oeffentlich"))])
    assert review.scope_dependency_sha256(rs, "s-3") != review.scope_dependency_sha256(other_class, "s-3")
    assert review.dependency_hashes(other_class)["r-2"] != before["r-2"]
    relation = ruleset(facts={**FACTS, "leiter.bootssteg": {**FACTS["leiter.bootssteg"], "label": "anderer Steg"}})
    hashes = review.dependency_hashes(relation)
    assert hashes["r-4"] != before["r-4"] and hashes["r-2"] == before["r-2"]


def test_a_reviewer_can_correct_what_a_scope_governs_but_only_to_elements_of_the_document():
    rs = ruleset([DOCUMENT, INVERTED_ALLOW, CLASS])
    stored = rule_reviews.validate_scope_edit(INVERTED_ALLOW, ONLY_SOME, rs, LEGAL)
    assert stored["except"] == ["doc/art-3", "doc/anh/h-2"] and stored["governs"] == "document"
    with pytest.raises(HTTPException, match="cannot be changed to doc/art-9"):
        rule_reviews.validate_scope_edit(ONLY_SOME, changed(ONLY_SOME, except_=["doc/art-9"]), ruleset(), LEGAL)
    with pytest.raises(HTTPException, match="cannot be changed"):
        rule_reviews.validate_scope_edit(ONLY_SOME, changed(ONLY_SOME, governs="doc/art-2"), ruleset(), None)
    with pytest.raises(HTTPException, match="not consistent with its rule set"):
        rule_reviews.validate_scope_edit(ONLY_SOME, changed(ONLY_SOME, governs=["doc/art-2"]), ruleset(), LEGAL)  # except outside


def test_the_export_carries_the_scopes_and_the_relation_a_rule_is_governed_through():
    rs = ruleset()
    out = review.export(rs, {"r-4": copy.deepcopy(LADDER)}, legal=LEGAL)["ruleset"]
    assert [s["id"] for s in out["scopes"]] == ["s-1", "s-2", "s-3"]
    assert "leiter.bootssteg" in out["facts"] and "bootssteg" in out["entities"]
    assert out["scopes"][1]["except"] == ["doc/art-3", "doc/anh/h-2"] and "for" in out["scopes"][2]
    only_ring = review.export(rs, {"r-3": copy.deepcopy(RING)}, legal=LEGAL)["ruleset"]
    assert [s["id"] for s in only_ring["scopes"]] == ["s-1", "s-3"]  # the allow-list does not restrict Artikel 3


# ── applicability that a selection of provisions leaves out ───────────────────────────────────────────────────────────
def findings_of(rs, selection=None) -> set[tuple[str, str | None]]:
    return {(x["code"], x.get("element")) for x in validate(rs, LEGAL, scope=selection).findings}


def test_a_selection_without_the_applicability_provision_says_that_its_rules_carry_no_scope():
    width_only = {k: v for k, v in ruleset(scopes=[], rules=[WIDTH], facts={"bootssteg.breite": FACTS["bootssteg.breite"]}).items() if k != "scopes"}
    partial = findings_of(width_only, ["doc/art-2"])
    assert ("applicability_not_selected", "doc/art-1") in partial and not any(code == "scope_missing" for code, _ in partial)
    # the whole document, or a selection that holds the provision, without a scope: the scope is missing (the export is refused)
    for selection in (None, ["doc/art-1", "doc/art-2"]):
        found = findings_of(width_only, selection)
        assert ("scope_missing", "doc/art-1") in found and not any(code == "applicability_not_selected" for code, _ in found)
    # a rule set that carries the scopes says nothing, whatever was selected
    assert not {"applicability_not_selected", "scope_missing"} & {code for code, _ in findings_of(ruleset(), ["doc/art-2"])}


def test_the_finding_is_a_note_for_a_person_and_no_issue_of_a_rule():
    width_only = {k: v for k, v in ruleset(scopes=[], rules=[WIDTH], facts={"bootssteg.breite": FACTS["bootssteg.breite"]}).items() if k != "scopes"}
    note = next(x for x in validate(width_only, LEGAL, scope=["doc/art-2"]).findings if x["code"] == "applicability_not_selected")
    assert note["category"] == "human_review" and note["rule"] is None


def test_the_export_of_such_a_selection_names_the_provision_it_lacks():
    partial = {k: v for k, v in ruleset(scopes=[], rules=[WIDTH], facts={"bootssteg.breite": FACTS["bootssteg.breite"]}).items() if k != "scopes"}
    partial["_generation"] = {"coverage": {"scope": ["doc/art-2"]}}
    built = review.export(partial, {"r-2": copy.deepcopy(WIDTH)}, legal=LEGAL)
    assert built["applicabilityNotSelected"] == ["doc/art-1"] and "scopes" not in built["ruleset"]
    assert review.export(ruleset(), {"r-2": copy.deepcopy(WIDTH)}, legal=LEGAL)["applicabilityNotSelected"] == []


def test_a_class_of_objects_without_a_condition_leaves_every_other_object_in_scope_and_is_reported():
    """"Die Verordnung gilt nur für schwimmende Bootsstege", written as `for` schwimmend without `when`: the scope
    restricts the floating jetties by nothing and no other jetty at all, so a fixed jetty is checked."""
    only_for = changed(CLASS, when=None)
    rs = ruleset([DOCUMENT, ONLY_SOME, only_for])
    assert status(rs, "r-2", jetty(schwimmend=False, breite=m(1))) == "NON_COMPLIANT"  # wrong: out of scope by the wording
    assert ("scope_class_without_condition", "potential_issue") in scope_findings(rs)
    assert ("scope_class_without_condition", "potential_issue") not in scope_findings(ruleset())  # `for` with its `when`
    # the correction that states the class as the condition is taken; one that loses what the scope reads is not
    as_condition = changed(only_for, for_=None, when=f("bootssteg.schwimmend"))
    assert regression(only_for, as_condition, "scope_class_without_condition") is None
    assert status(ruleset([DOCUMENT, ONLY_SOME, as_condition]), "r-2", jetty(schwimmend=False, breite=m(1))) == "NOT_APPLICABLE"
    assert "drops the class" in regression(only_for, as_condition, "exclusion_unresolved")
    assert "scope_class_without_condition" in correction.CORRECTABLE


def test_a_class_the_wording_restricts_the_document_to_becomes_the_condition():
    """"Diese Verordnung gilt ausschließlich für öffentliche Bootsstege": `for` öffentlich would leave private jetties in
    scope. The system writes the class as `when`; "Für schwimmende Bootsstege gilt … nur, wenn …" keeps its `for`."""
    from odos.rule_json.completeness import exclusive_class_as_condition
    legal = copy.deepcopy(LEGAL)
    legal["structure"].append(node("doc/art-9", "article", number="9", title="Geltung", children=[
        node("doc/art-9/para-1", "paragraph", "Diese Verordnung gilt ausschließlich für öffentliche Bootsstege.", number="1")]))
    exclusive = {"id": "s-9", "governs": "document", "subject": "bootssteg", "text": "Nur öffentliche Bootsstege",
                 "src": ["doc/art-9/para-1"], "for": f("bootssteg.oeffentlich")}
    rs = ruleset([DOCUMENT, CLASS, exclusive, changed(CLASS, id="s-10", when=None)])
    [done] = exclusive_class_as_condition(rs, legal)
    assert (done["scope"], done["elements"]) == ("s-9", ["doc/art-9/para-1"]) and "condition of applicability" in done["note"]
    by_id = {s["id"]: s for s in rs["scopes"]}
    assert by_id["s-9"] == {**{k: v for k, v in exclusive.items() if k != "for"}, "when": f("bootssteg.oeffentlich")}  # schema-valid
    assert by_id["s-3"] == CLASS  # `for` with its `when`: untouched
    assert "for" in by_id["s-10"] and "when" not in by_id["s-10"]  # no such wording: reported, not rewritten
    assert exclusive_class_as_condition(rs, legal) == []  # nothing left to do


GENERAL = {
    "de": ("Die Pflichten dieses Anhangs gelten nur, wenn der Steg über tiefem Wasser liegt.", "Dieser Anhang ist jedem Betreiber auszuhändigen.",
           "Die folgenden Anforderungen sind in der Regel anzuwenden. Werden sie nicht angewandt, weist der Betreiber gleichwertige Sicherheit nach.",
           "Das Geländer muss mindestens 1 m hoch sein."),
    "en": ("The obligations of this annex apply only where the jetty stands over deep water.", "A copy of this annex shall be given to every operator.",
           "As a rule, the following requirements apply. An operator who does not apply them shall prove equivalent safety.",
           "The railing shall be at least 1 m high."),
}


@pytest.mark.parametrize("language", GENERAL)
def test_a_general_text_above_a_selected_section_that_no_rule_takes_into_account_is_named(language):
    deep, handed, usually, height = GENERAL[language]
    section, element = "doc/anh/h-1/h-1.1", "doc/anh/h-1/h-1.1/txt-1"
    legal = {**LEGAL, "language": language, "structure": [node("doc/anh", "annex", number="I", children=[
        node("doc/anh/pt-1", "point", deep, number="1"), node("doc/anh/pt-2", "point", handed, number="2"),
        node("doc/anh/h-1", "heading", number="1", title="Railings", children=[
            node("doc/anh/h-1/txt-1", "text", usually), node(section, "heading", number="1.1", title="Height", children=[node(element, "text", height)])])])]}
    rule = {"id": "r-1", "type": "requirement", "modality": "must", "subject": "steg", "text": height, "src": [element], "review": {"status": "draft"},
            "require": {"op": ">=", "args": [{"fact": "steg.gelaender_hoehe"}, {"value": 1, "unit": "m"}]}}
    rs = {"schemaVersion": "3.0", "document": {"id": legal["id"], "title": legal["title"], "language": language}, "entities": {"steg": {"label": "Steg"}},
          "facts": {"steg.gelaender_hoehe": {"label": "Höhe des Geländers", "type": "quantity", "unit": "m"}}, "rules": [rule]}

    def named(rules, selection):
        found = [x for x in validate({**rs, "rules": rules}, legal, scope=selection).findings if x["code"] == "general_text_not_selected"]
        assert all(x["category"] == "human_review" and x["rule"] is None for x in found)
        return {x["element"] for x in found}

    assert named([rule], [section]) == {"doc/anh/pt-1", "doc/anh/h-1/txt-1"}  # not the point that limits nothing
    assert named([rule], [section, "doc/anh/pt-1"]) == {"doc/anh/h-1/txt-1"}  # selected: it gets rules of its own
    assert named([rule], ["doc/anh"]) == named([rule], None) == set()
    takes = {**rule, "when": {"unresolved": deep, "reason": "Annex, point 1", "src": {"element": "doc/anh/pt-1", "role": "context"}}}
    assert named([takes], [section]) == {"doc/anh/h-1/txt-1"}
