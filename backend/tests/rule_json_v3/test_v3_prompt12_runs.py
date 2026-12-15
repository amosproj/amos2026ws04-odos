"""Regressions from the browser runs of prompt 12 on three document types (a technical standard, a German statute, an EU
regulation), each an extraction of selected provisions:

* a part names a provision of another part by its element ID where a rule ID belongs, and its `for` stops one relation
  short of that rule's subject (the part cannot know either): resolved when exactly one rule and one relation fit;
* prohibitions whose logic says the opposite of the text, which no check reported: a negated forbidden state ("dürfen
  nicht angerechnet werden" as `must_not` of "not angerechnet") and a forbidden maximum ("darf 15 m nicht überschreiten"
  as `must_not` of `<= 15 m`);
* `known` of a relation used as "there is a …": a relation recorded as absent is known too.

The checks are `potential_issue`s for the reviewer; nothing is repaired or relaxed. Every fixture is fictional and
written for these tests."""

from __future__ import annotations

import copy

from odos.rule_json.validate import validate
from odos.llm.extraction.vocabulary import Part, merge, resolve_element_references
from rule_json_v3 import oracle as H
from rule_json_v3.test_v3_profile_runs import node

STEG = {"steg": {"label": "Steg"}, "gelaender": {"label": "Geländer"}, "kante": {"label": "Kante"}, "leiste": {"label": "Leiste"}}
STEG_FACTS = {"steg.gelaender": {"label": "Geländer", "type": "relation", "items": "gelaender"},
              "steg.breite": {"label": "Breite", "type": "quantity", "unit": "mm"},
              "gelaender.kante": {"label": "gesicherte Kante", "type": "relation", "items": "kante"},
              "gelaender.hoehe": {"label": "Höhe", "type": "quantity", "unit": "mm"},
              "kante.hoehe": {"label": "Absturzhöhe", "type": "quantity", "unit": "mm"}}
mm = lambda v: {"value": v, "unit": "mm"}  # noqa: E731


def requirement(rule_id, subject, require, element, **extra):
    return {"id": rule_id, "type": "requirement", "modality": "must", "subject": subject, "text": "Satz.", "require": require,
            "src": [{"element": element}], **extra}


EDGE = requirement("r-7.1", "kante", {"op": "<=", "args": [{"fact": "kante.hoehe"}, mm(2000)]}, "doc/c-7/p-1")
# a rule of another part: "Ist das Geländer nach 7.1 erforderlich, muss es mindestens 1100 mm hoch sein."
NEEDED = {"rule": "doc/c-7/p-1", "is": "applicable", "for": "steg.gelaender"}
HEIGHT = requirement("r-8.1", "steg", {"op": "all", "over": "steg.gelaender", "as": "$g", "args": [{"op": ">=", "args": [{"fact": "$g.hoehe"}, mm(1100)]}]},
                     "doc/c-8/p-1", when=NEEDED)


def rule_set(rules, facts=STEG_FACTS):
    return {"schemaVersion": "3.0", "document": {"id": "doc", "language": "de"}, "entities": STEG, "facts": facts, "scopes": [], "rules": rules}


def codes(rs, legal=None, category=None):
    return {(f.get("rule"), f["code"]) for f in validate(rs, legal).findings if category in (None, f["category"])}


# ── rule references across parts ─────────────────────────────────────────────────────────────────────────────────────
def test_an_element_id_where_a_rule_id_belongs_is_resolved_with_the_relation_path_to_that_rules_subject():
    rules = copy.deepcopy([EDGE, HEIGHT])
    assert ("r-8.1", "unknown_rule") in codes(rule_set(rules), category="invalid_logic")
    resolved = resolve_element_references(rules, STEG, STEG_FACTS)
    assert rules[1]["when"] == {"rule": "r-7.1", "is": "applicable", "for": "steg.gelaender.kante"}
    assert resolved == [{"rule": "r-8.1", "element": "doc/c-7/p-1", "to": "r-7.1"},
                        {"rule": "r-8.1", "for": "steg.gelaender", "to": "steg.gelaender.kante"}]
    assert not codes(rule_set(rules), category="invalid_logic")
    # the outcome is that of the rule about the edge the walkway's guard secures
    data = H.RuleSet(rule_set(rules))
    guard = {"entity": "gelaender", "facts": {"gelaender.hoehe": mm(1000), "gelaender.kante": {"entity": "kante", "facts": {"kante.hoehe": mm(1500)}, "evidence": {}}}, "evidence": {}}
    walkway = {"entity": "steg", "facts": {"steg.gelaender": guard}, "evidence": {}}
    assert H.evaluate(data, data.rules["r-8.1"], walkway)["status"] == "NON_COMPLIANT"


def test_a_reference_stays_as_written_when_no_rule_or_more_than_one_rule_or_relation_fits():
    other = requirement("r-7.1-b", "kante", {"op": ">=", "args": [{"fact": "kante.hoehe"}, mm(0)]}, "doc/c-7/p-1")
    for rules in ([EDGE, other, HEIGHT],                                                 # two rules state that element
                  [HEIGHT],                                                              # no rule states it
                  [{**EDGE, "src": [{"element": "doc/c-7/p-1", "role": "context"}]}, HEIGHT]):  # only cited as context
        rules = copy.deepcopy(rules)
        assert resolve_element_references(rules, STEG, STEG_FACTS) == []
        assert rules[-1]["when"] == NEEDED
    own = copy.deepcopy([{**HEIGHT, "src": [{"element": "doc/c-7/p-1"}]}])  # never a reference to the rule itself
    assert resolve_element_references(own, STEG, STEG_FACTS) == [] and own[0]["when"]["rule"] == "doc/c-7/p-1"
    # two relations lead on to an edge: which one is meant is a person's decision
    facts = {**STEG_FACTS, "gelaender.zweite_kante": {"label": "zweite Kante", "type": "relation", "items": "kante"}}
    rules = copy.deepcopy([EDGE, HEIGHT])
    assert resolve_element_references(rules, STEG, facts) == [{"rule": "r-8.1", "element": "doc/c-7/p-1", "to": "r-7.1"}]
    assert rules[1]["when"]["for"] == "steg.gelaender"
    assert ("r-8.1", "rule_ref_subject") in codes(rule_set(rules, facts), category="invalid_logic")


def test_references_are_resolved_too_and_the_merge_of_two_parts_reports_what_it_resolved():
    cited = {**HEIGHT, "references": [{"citation": "7.1", "element": "doc/c-7/p-1", "rule": "doc/c-7/p-1", "relationship": "depends_on"}]}
    first = Part("doc/c-7", 0, {"kante": {"label": "Kante"}}, {"kante.hoehe": STEG_FACTS["kante.hoehe"]}, [], [copy.deepcopy(EDGE)])
    second = Part("doc/c-8", 1, STEG, STEG_FACTS, [], [copy.deepcopy(cited)])
    merged = merge([first, second])
    assert [r["to"] for r in merged.resolved] == ["r-7.1", "steg.gelaender.kante", "r-7.1"]  # the logic, then `references`
    rule = next(r for r in merged.rules if r["id"] == "r-8.1")
    assert rule["references"][0]["rule"] == "r-7.1" and rule["when"]["for"] == "steg.gelaender.kante"
    rs = {"schemaVersion": "3.0", "document": {"id": "doc"}, "entities": merged.entities, "facts": merged.facts, "rules": merged.rules}
    assert not codes(rs, category="invalid_logic")


# ── prohibitions that say the opposite of the text ───────────────────────────────────────────────────────────────────
LAGER = {"schemaVersion": "2.0", "id": "lager", "title": "Fiktive Lagerordnung", "documentType": "de_legislation", "legalSystem": "de",
         "language": "de", "structure": [node("doc/par-4", "section", number="4", title="Rampen", children=[
             node("doc/par-4/abs-1", "subsection", "Die Länge der Rampen darf auf einem Grundstück insgesamt 15 m nicht überschreiten."),
             node("doc/par-4/abs-2", "subsection", "Rampen dürfen nicht weniger als 2 m von der Grenze entfernt sein."),
             node("doc/par-4/abs-3", "subsection", "Rampenflächen dürfen nicht auf andere Flächen angerechnet werden."),
             node("doc/par-4/abs-4", "subsection", "Rampen dürfen nicht ohne Kennzeichnung betrieben werden.")])]}
RAMPE = {"rampe": {"label": "Rampe"}}
RAMPE_FACTS = {"rampe.laenge": {"label": "Gesamtlänge", "type": "quantity", "unit": "m"},
               "rampe.grenzabstand": {"label": "Grenzabstand", "type": "quantity", "unit": "m"},
               "rampe.angerechnet": {"label": "auf andere Flächen angerechnet", "type": "boolean"},
               "rampe.gekennzeichnet": {"label": "gekennzeichnet", "type": "boolean"}}
m = lambda v: {"value": v, "unit": "m"}  # noqa: E731


def prohibition(rule_id, require, element, text, modality="must_not", **extra):
    return {"id": rule_id, "type": "requirement", "modality": modality, "subject": "rampe", "text": text, "require": require,
            "src": [{"element": element}], **extra}


def flagged(rules):
    rs = {"schemaVersion": "3.0", "document": {"id": "lager", "language": "de"}, "entities": RAMPE, "facts": RAMPE_FACTS, "scopes": [], "rules": rules}
    return {(f["rule"], f["code"], f["path"]) for f in validate(rs, LAGER).findings if f["code"] in ("negated_prohibition", "inverted_limit")}


def test_a_prohibition_of_the_permitted_side_of_a_limit_is_flagged():
    text = "Die Länge darf 15 m nicht überschreiten."
    forbids_max = prohibition("r-4.1", {"op": "<=", "args": [{"fact": "rampe.laenge"}, m(15)]}, "doc/par-4/abs-1", text)
    assert flagged([forbids_max]) == {("r-4.1", "inverted_limit", "/require")}
    written_left = {**forbids_max, "require": {"op": ">=", "args": [m(15), {"fact": "rampe.laenge"}]}}
    assert flagged([written_left]) == {("r-4.1", "inverted_limit", "/require")}
    forbids_min = prohibition("r-4.2", {"op": ">=", "args": [{"fact": "rampe.grenzabstand"}, m(2)]}, "doc/par-4/abs-2", "Nicht weniger als 2 m.")
    assert flagged([forbids_min]) == {("r-4.2", "inverted_limit", "/require")}
    # the forbidden side, the limit as a duty, and a value the wording does not state are not flagged
    for rule in ({**forbids_max, "require": {"op": ">", "args": [{"fact": "rampe.laenge"}, m(15)]}},
                 {**forbids_max, "modality": "must"},
                 {**forbids_min, "require": {"op": "<", "args": [{"fact": "rampe.grenzabstand"}, m(2)]}},
                 {**forbids_max, "require": {"op": "<=", "args": [{"fact": "rampe.laenge"}, m(20)]}}):
        assert flagged([rule]) == set(), rule["require"]


def test_a_prohibition_of_a_negation_is_flagged_unless_the_text_forbids_an_absence():
    inverted = prohibition("r-4.3", {"op": "not", "args": [{"fact": "rampe.angerechnet"}]}, "doc/par-4/abs-3", "Dürfen nicht angerechnet werden.")
    assert flagged([inverted]) == {("r-4.3", "negated_prohibition", "/require")}
    assert flagged([{**inverted, "require": {"fact": "rampe.angerechnet"}}]) == set()   # the forbidden state itself
    assert flagged([{**inverted, "modality": "must"}]) == set()                       # a duty of a negation is no prohibition
    absence = prohibition("r-4.4", {"op": "not", "args": [{"fact": "rampe.gekennzeichnet"}]}, "doc/par-4/abs-4",
                          "Rampen dürfen nicht ohne Kennzeichnung betrieben werden.")
    assert flagged([absence]) == set()
    replaced = {**inverted, "require": {"fact": "rampe.angerechnet"}, "exceptions": [
        {"when": {"op": ">", "args": [{"fact": "rampe.laenge"}, m(15)]}, "effect": "replace",
         "require": {"op": "not", "args": [{"fact": "rampe.gekennzeichnet"}]}, "src": {"element": "doc/par-4/abs-1"}}]}
    assert ("r-4.3", "negated_prohibition", "/exceptions/0/require") in flagged([replaced])
    # what the flagged form means: a ramp that is not counted is non-compliant
    rs = {"schemaVersion": "3.0", "document": {"id": "lager", "language": "de"}, "entities": RAMPE, "facts": RAMPE_FACTS, "rules": [inverted]}
    data = H.RuleSet(rs)
    ramp = {"entity": "rampe", "facts": {"rampe.angerechnet": False}, "evidence": {}}
    assert H.evaluate(data, data.rules["r-4.3"], ramp)["status"] == "NON_COMPLIANT"


# ── `known` of a relation is no existence test ───────────────────────────────────────────────────────────────────────
def test_known_of_a_relation_or_collection_is_flagged_and_a_count_is_not():
    facts = {**STEG_FACTS, "gelaender.leisten": {"label": "Leisten", "type": "collection", "items": "leiste"}}
    known = requirement("r-9", "steg", {"op": "known", "args": [{"fact": "steg.gelaender"}]}, "doc/c-9/p-1")
    leisten = requirement("r-10", "gelaender", {"op": ">=", "args": [{"fact": "gelaender.hoehe"}, mm(1100)]}, "doc/c-9/p-2",
                          when={"op": "known", "args": [{"fact": "gelaender.leisten"}]})
    count = requirement("r-11", "steg", {"op": ">=", "args": [{"op": "count", "over": "steg.gelaender", "as": "$g", "args": [True]}, 1]}, "doc/c-9/p-3")
    value = requirement("r-12", "steg", {"op": "known", "args": [{"fact": "steg.breite"}]}, "doc/c-9/p-4")
    found = {(f["rule"], f["path"]) for f in validate(rule_set([known, leisten, count, value], facts), None).findings if f["code"] == "known_relation"}
    assert found == {("r-9", "/require"), ("r-10", "/when")}
    # why: a walkway recorded as having no guard meets `known` but not the count
    data = H.RuleSet(rule_set([known, count], facts))
    without = {"entity": "steg", "facts": {"steg.gelaender": False}, "evidence": {}}
    assert H.evaluate(data, data.rules["r-9"], without)["status"] == "COMPLIANT"
    assert H.evaluate(data, data.rules["r-11"], without)["status"] == "NON_COMPLIANT"


# ── the correction round's feedback says how a collection becomes a condition ────────────────────────────────────────
def test_the_finding_for_a_collection_used_as_a_condition_names_the_aggregate_forms():
    rule = requirement("r-13", "steg", {"fact": "steg.gelaender"}, "doc/c-9/p-5")
    [found] = [f for f in validate(rule_set([rule]), None).findings if f["code"] == "not_a_condition"]
    assert found["category"] == "invalid_logic" and found["path"] == "/require"
    assert "`all` / `any` over it" in found["message"] and "`count` over it >= 1" in found["message"]
    value = requirement("r-14", "steg", {"fact": "steg.breite"}, "doc/c-9/p-6")
    [plain] = [f for f in validate(rule_set([value]), None).findings if f["code"] == "not_a_condition"]
    assert plain["message"] == "expected a condition, found a num value"


# ── a rule that its own scope excludes never applies ─────────────────────────────────────────────────────────────────
GERAET = {"geraet": {"label": "Gerät"}, "pumpe": {"label": "Pumpe", "is": "geraet"}, "anlage": {"label": "Anlage"}}
GERAET_FACTS = {"geraet.hochrisiko": {"label": "in der Hochrisikoliste", "type": "boolean"},
                "geraet.verfahren": {"label": "Verfahren", "type": "enum", "values": ["intern", "extern"]},
                "geraet.militaerisch": {"label": "für militärische Zwecke", "type": "boolean"},
                "geraet.gewicht": {"label": "Gewicht", "type": "quantity", "unit": "kg"}}


def geraete(rules, unless, subject="geraet", governs="document"):
    scope = {"id": "s-2", "governs": governs, "subject": subject, "unless": unless, "src": [{"element": "doc/art-2/p-1"}]}
    return {"schemaVersion": "3.0", "document": {"id": "doc", "language": "de"}, "entities": GERAET, "facts": GERAET_FACTS,
            "scopes": [scope], "rules": rules}


def test_a_requirement_whose_condition_implies_an_exclusion_of_its_scope_is_invalid():
    external = {"op": "==", "args": [{"fact": "geraet.verfahren"}, "extern"]}
    risky = {"id": "r-25", "type": "requirement", "modality": "must", "subject": "geraet", "text": "Satz.", "when": {"fact": "geraet.hochrisiko"},
             "require": external, "src": [{"element": "doc/art-25/p-2"}]}
    invented = {"op": "==", "args": [{"fact": "geraet.hochrisiko"}, True]}  # an exclusion the scope's wording does not state
    military = {"fact": "geraet.militaerisch"}
    found = [(f["rule"], f["path"]) for f in validate(geraete([risky], [military, invented]), None).findings if f["code"] == "excluded_by_scope"]
    assert found == [("r-25", "/when")]
    assert ("r-25", "excluded_by_scope") in codes(geraete([risky], [military, invented]), category="invalid_logic")
    both = {**risky, "when": {"op": "and", "args": [{"fact": "geraet.militaerisch"}, {"op": ">", "args": [{"fact": "geraet.gewicht"}, {"value": 5, "unit": "kg"}]}]}}
    assert ("r-25", "excluded_by_scope") in codes(geraete([both], [military]))
    # not excluded: another condition, a negated one, a comparison with 1, a scope of another part, or a rule about a supertype
    heavy = {"op": ">", "args": [{"fact": "geraet.gewicht"}, {"value": 1, "unit": "kg"}]}
    for rs in (geraete([risky], [military]),
               geraete([{**risky, "when": {"op": "not", "args": [invented]}}], [invented]),
               geraete([{**risky, "when": {"op": "==", "args": [{"fact": "geraet.gewicht"}, 1]}}], [{"op": "==", "args": [{"fact": "geraet.gewicht"}, True]}]),
               geraete([risky], [invented], governs="doc/art-9"),
               geraete([risky], [invented], subject="pumpe")):
        assert ("r-25", "excluded_by_scope") not in codes(rs)
    assert ("r-25", "excluded_by_scope") in codes(geraete([{**risky, "subject": "pumpe"}], [invented]))  # a subtype is governed
    assert ("r-25", "excluded_by_scope") not in codes(geraete([{**risky, "when": heavy}], [invented]))
