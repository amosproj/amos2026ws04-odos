"""Defects the final acceptance benchmark of 2026-12-05 showed, reproduced on invented documents (a fictional pond
ordinance, a fictional EU regulation on cable winches and a fictional test standard). No benchmark document, rule or
expected outcome is used here.

* D-1: a list read as one sentence ("Im Sinne dieser Verordnung sind 1. … 2. … 3. …") counted as cited when one record
  cited one item. Each item is now a coverage unit of its own, reported with what it states (definition, exclusion,
  obligation, prohibition, …); a descriptive list is not normative; a nested item is reported on its own.
* D-2: a scope declaration the schema rejected was neither counted nor shown as rejected.
* D-3: a "wording only" repair could narrow the human-readable text (or drop a quoted condition) to fit a logic that
  misses part of the provision.
* D-4: the same out-of-reach requirements were reported on every restricting scope.
* D-5: recitals, the closing formula and titles that only refer to the applicability ("Produkte, die in den
  Anwendungsbereich dieser Verordnung fallen") were taken as statements of applicability, and the notice that the rules
  carry no scope was shown although a scope reaches them."""

from __future__ import annotations

import copy

from odos.llm.extraction import correction
from odos.rule_json import list_coverage
from odos.rule_json.completeness import applicability_provisions
from odos.rule_json.validate import coverage, validate
from odos.llm.extraction.vocabulary import Part

from .test_v3_correction import answer, extract, part_report
from .test_v3_fidelity import ENTITIES, FACTS, HEATED, ORDINANCE, SCOPE, WEIGHT, changed


def node(element, kind, text=None, children=(), **extra):
    return {"id": element, "type": kind, **({"text": text} if text else {}), "children": list(children), **extra}


def document(structure, sentences, document_type, language="de"):
    """A Legal JSON whose sentences run over whole elements: `sentences` maps a sentence ID to its elements."""
    texts = {}

    def visit(nodes):
        for n in nodes:
            if n.get("text"):
                texts[n["id"]] = n["text"]
            visit(n.get("children") or [])
    visit(structure)
    return {"schemaVersion": "2.0", "id": f"test-{document_type}", "title": "Fiktives Testdokument", "documentType": document_type,
            "language": language, "structure": structure,
            "sentences": [{"id": sid, "ranges": [{"elementId": e, "start": 0, "end": len(texts[e])} for e in elements]}
                          for sid, elements in sentences.items()]}


def ruleset(*rules, scopes=()):
    return {"schemaVersion": "3.0", "document": {"id": "test"}, "entities": {}, "facts": {}, "scopes": list(scopes), "rules": list(rules)}


def cites(rule_id, *src, kind="requirement"):
    return {"id": rule_id, "type": kind, "src": list(src)}


def uncited(rs, legal, rejected=None):
    """id -> kind of the list items reported as possibly missing; and of those only a rejected candidate cites."""
    result = coverage(rs, legal, rejected=rejected)
    missing = {e["id"]: e["kind"] for e in result["uncitedNormative"] if e.get("listItem")}
    held = {e["id"]: e["kind"] for e in result["uncitedExplained"] if e.get("listItem") and e["reason"] == "cited_only_by_rejected"}
    return missing, held, result


# ── a fictional pond ordinance (German legislation) ───────────────────────────────────────────────────────────────────
POND = document([
    node("doc/par-1", "section", number="1", title="Anwendungsbereich", children=[
        node("doc/par-1/abs-1", "subsection", "Diese Verordnung gilt für Teichanlagen."),
        node("doc/par-1/abs-2", "subsection", "Sie gilt nicht für", [
            node("doc/par-1/abs-2/nr-1", "number", "Zierbrunnen,"),
            node("doc/par-1/abs-2/nr-2", "number", "Löschteiche.")])]),
    node("doc/par-2", "section", number="2", title="Begriffsbestimmungen", children=[
        node("doc/par-2/abs-1", "subsection", "Im Sinne dieser Verordnung sind", [
            node("doc/par-2/abs-1/nr-1", "number", "„Teichanlage“ eine künstlich angelegte Wasserfläche mit Ufer,"),
            node("doc/par-2/abs-1/nr-2", "number", "„Uferzone“ der zwei Meter breite Streifen um die Wasserfläche,"),
            node("doc/par-2/abs-1/nr-3", "number", "„Betreiber“ die Person, die die Teichanlage unterhält.")])]),
    node("doc/par-3", "section", number="3", title="Pflichten des Betreibers", children=[
        node("doc/par-3/abs-1", "subsection", "Der Betreiber muss", [
            node("doc/par-3/abs-1/nr-1", "number", "die Uferzone gegen Absturz sichern,"),
            node("doc/par-3/abs-1/nr-2", "number", "den Wasserstand wöchentlich prüfen und"),
            node("doc/par-3/abs-1/nr-3", "number", "Rettungsmittel bereithalten.")]),
        node("doc/par-3/abs-2", "subsection", "Der Betreiber darf nicht", [
            node("doc/par-3/abs-2/nr-1", "number", "Chemikalien in die Wasserfläche einleiten,"),
            node("doc/par-3/abs-2/nr-2", "number", "die Uferzone bebauen.")]),
        node("doc/par-3/abs-3", "subsection", "Eine Teichanlage besteht aus", [
            node("doc/par-3/abs-3/nr-1", "number", "dem Becken,"),
            node("doc/par-3/abs-3/nr-2", "number", "der Uferzone.")])]),
], {"doc/par-1/abs-1/s1": ["doc/par-1/abs-1"],
    "doc/par-1/abs-2/s1": ["doc/par-1/abs-2", "doc/par-1/abs-2/nr-1", "doc/par-1/abs-2/nr-2"],
    "doc/par-2/abs-1/s1": ["doc/par-2/abs-1", "doc/par-2/abs-1/nr-1", "doc/par-2/abs-1/nr-2", "doc/par-2/abs-1/nr-3"],
    "doc/par-3/abs-1/s1": ["doc/par-3/abs-1", "doc/par-3/abs-1/nr-1", "doc/par-3/abs-1/nr-2", "doc/par-3/abs-1/nr-3"],
    "doc/par-3/abs-2/s1": ["doc/par-3/abs-2", "doc/par-3/abs-2/nr-1", "doc/par-3/abs-2/nr-2"],
    "doc/par-3/abs-3/s1": ["doc/par-3/abs-3", "doc/par-3/abs-3/nr-1", "doc/par-3/abs-3/nr-2"]}, "de_legislation")

POND_SCOPE = {"id": "s-1", "src": ["doc/par-1/abs-1", "doc/par-1/abs-2/nr-1", "doc/par-1/abs-2/nr-2"]}
POND_ALL = [cites("d-1", {"element": "doc/par-2/abs-1/nr-1", "sentence": "doc/par-2/abs-1/s1", "role": "definition"}, kind="definition"),
            cites("d-2", {"element": "doc/par-2/abs-1/nr-2", "sentence": "doc/par-2/abs-1/s1", "role": "definition"}, kind="definition"),
            cites("d-3", {"element": "doc/par-2/abs-1/nr-3", "sentence": "doc/par-2/abs-1/s1", "role": "definition"}, kind="definition"),
            cites("r-1", "doc/par-3/abs-1/nr-1"), cites("r-2", "doc/par-3/abs-1/nr-2"), cites("r-3", "doc/par-3/abs-1/nr-3"),
            cites("r-4", "doc/par-3/abs-2")]


def test_a_complete_extraction_leaves_no_list_item_uncited():
    missing, held, result = uncited(ruleset(*POND_ALL, scopes=[POND_SCOPE]), POND)
    assert missing == {} and held == {}
    assert result["listItems"]["byKind"]["descriptive"] == {"items": 2, "cited": 0}  # "besteht aus": no requirement


def test_one_cited_definition_does_not_cover_the_others_of_its_sentence():
    """The defect of the benchmark: the definition cites its item with the sentence of the whole list."""
    missing, _, result = uncited(ruleset(POND_ALL[0], *POND_ALL[3:], scopes=[POND_SCOPE]), POND)
    assert missing == {"doc/par-2/abs-1/nr-2": "definition", "doc/par-2/abs-1/nr-3": "definition"}
    assert result["listItems"]["uncitedByKind"]["definition"] == 2
    assert "doc/par-2/abs-1/s1" not in {e["id"] for e in result["uncitedNormative"]}  # reported by its items


def test_missing_obligations_prohibitions_and_exclusions_are_reported_each_with_what_it_states():
    rs = ruleset(*POND_ALL[:3], cites("r-1", "doc/par-3/abs-1/nr-1"), cites("r-4", "doc/par-3/abs-2/nr-2"),
                 scopes=[{"id": "s-1", "src": ["doc/par-1/abs-1", "doc/par-1/abs-2/nr-1"]}])
    missing, _, _ = uncited(rs, POND)
    assert missing == {"doc/par-3/abs-1/nr-2": "obligation", "doc/par-3/abs-1/nr-3": "obligation",
                       "doc/par-3/abs-2/nr-1": "prohibition", "doc/par-1/abs-2/nr-2": "exclusion"}


def test_a_record_citing_the_whole_provision_covers_its_items_and_the_intro_covers_none():
    rs = ruleset(*POND_ALL[:3], cites("r-1", "doc/par-3/abs-1"), cites("r-4", "doc/par-3/abs-2"), scopes=[POND_SCOPE])
    assert uncited(rs, POND)[0] == {}
    intro = ruleset(*POND_ALL[:3], cites("r-1", {"element": "doc/par-3/abs-1", "sentence": "doc/par-3/abs-1/s1"}),
                    cites("r-4", "doc/par-3/abs-2"), scopes=[POND_SCOPE])
    assert uncited(intro, POND)[0] == {}  # the element of the provision contains its items
    only_intro = copy.deepcopy(POND)
    only_intro["structure"][2]["children"][0] = node("doc/par-3/abs-1", "subsection", children=[
        node("doc/par-3/abs-1/txt-1", "text", "Der Betreiber muss"),
        *POND["structure"][2]["children"][0]["children"]])
    only_intro["sentences"][3]["ranges"][0] = {"elementId": "doc/par-3/abs-1/txt-1", "start": 0, "end": 18}
    rs = ruleset(*POND_ALL[:3], cites("r-1", "doc/par-3/abs-1/txt-1"), cites("r-4", "doc/par-3/abs-2"), scopes=[POND_SCOPE])
    assert set(uncited(rs, only_intro)[0]) == {"doc/par-3/abs-1/nr-1", "doc/par-3/abs-1/nr-2", "doc/par-3/abs-1/nr-3"}


def test_a_list_item_only_a_rejected_candidate_cites_is_reported_as_such():
    rejected = [{"id": "d-2", "reasons": ["schema"], "candidate": POND_ALL[1]}]
    missing, held, _ = uncited(ruleset(POND_ALL[0], *POND_ALL[3:], scopes=[POND_SCOPE]), POND, rejected)
    assert missing == {"doc/par-2/abs-1/nr-3": "definition"} and held == {"doc/par-2/abs-1/nr-2": "definition"}
    found = [f for f in validate(ruleset(POND_ALL[0], *POND_ALL[3:], scopes=[POND_SCOPE]), POND, rejected=rejected).findings
             if f["code"] == "cited_only_by_rejected"]
    assert [f["element"] for f in found] == ["doc/par-2/abs-1/nr-2"] and "definition" in found[0]["message"]


def test_the_finding_names_what_the_missing_list_item_states():
    findings = validate(ruleset(POND_ALL[0], *POND_ALL[3:], scopes=[POND_SCOPE]), POND).findings
    messages = sorted(f["message"] for f in findings if f["code"] == "uncited_normative")
    assert len(messages) == 2 and all(m.startswith("possibly missing definition (list item nr-") for m in messages)
    assert "„Uferzone“" in messages[0] and "„Betreiber“" in messages[1]


# ── a fictional EU regulation (nested points, "bezeichnet der Ausdruck") ─────────────────────────────────────────────
WINCH = document([
    node("doc/chp-1", "chapter", number="I", title="Allgemeine Bestimmungen", children=[
        node("doc/chp-1/art-2", "article", number="2", title="Anwendungsbereich", children=[
            node("doc/chp-1/art-2/para-1", "paragraph", "(1) Diese Verordnung gilt für Seilwinden."),
            node("doc/chp-1/art-2/para-2", "paragraph", "(2) Diese Verordnung gilt nicht für:", [
                node("doc/chp-1/art-2/para-2/pt-a", "point", "a) Seilwinden, die speziell für militärische Zwecke konstruiert sind;"),
                node("doc/chp-1/art-2/para-2/pt-b", "point", "b) Seilwinden auf Seeschiffen;"),
                node("doc/chp-1/art-2/para-2/pt-c", "point", "c) die folgenden Geräte:", [
                    node("doc/chp-1/art-2/para-2/pt-c/pt-i", "subpoint", "i) Handwinden ohne Antrieb,"),
                    node("doc/chp-1/art-2/para-2/pt-c/pt-ii", "subpoint", "ii) Spielzeugwinden.")])])]),
        node("doc/chp-1/art-3", "article", number="3", title="Begriffsbestimmungen", children=[
            node("doc/chp-1/art-3/txt-1", "text", "Für die Zwecke dieser Verordnung bezeichnet der Ausdruck"),
            node("doc/chp-1/art-3/pt-1", "point", "1. „Seilwinde“ eine Maschine zum Heben oder Ziehen von Lasten mit einem Seil;"),
            node("doc/chp-1/art-3/pt-2", "point", "2. „Hersteller“ jede natürliche oder juristische Person, die eine Seilwinde herstellt;"),
            node("doc/chp-1/art-3/pt-3", "point", "3. „Inverkehrbringen“ die erstmalige Bereitstellung einer Seilwinde auf dem Unionsmarkt.")])]),
    node("doc/chp-2", "chapter", number="II", title="Pflichten der in den Anwendungsbereich dieser Verordnung fallenden Wirtschaftsakteure",
         children=[node("doc/chp-2/art-4", "article", number="4", title="Pflichten der Hersteller", children=[
             node("doc/chp-2/art-4/para-1", "paragraph", "Hersteller müssen jeder Seilwinde eine Betriebsanleitung beifügen.")])]),
    node("doc/conclusions", "conclusions", children=[
        node("doc/conclusions/formula-1", "finalFormula", "Diese Verordnung ist in allen ihren Teilen verbindlich und gilt unmittelbar in jedem Mitgliedstaat.")]),
], {"doc/chp-1/art-2/para-1/s1": ["doc/chp-1/art-2/para-1"],
    "doc/chp-1/art-2/para-2/s1": ["doc/chp-1/art-2/para-2", "doc/chp-1/art-2/para-2/pt-a", "doc/chp-1/art-2/para-2/pt-b",
                                  "doc/chp-1/art-2/para-2/pt-c", "doc/chp-1/art-2/para-2/pt-c/pt-i", "doc/chp-1/art-2/para-2/pt-c/pt-ii"],
    "doc/chp-1/art-3/s1": ["doc/chp-1/art-3/txt-1", "doc/chp-1/art-3/pt-1", "doc/chp-1/art-3/pt-2", "doc/chp-1/art-3/pt-3"],
    "doc/chp-2/art-4/para-1/s1": ["doc/chp-2/art-4/para-1"]}, "eu_regulation")
WINCH.setdefault("structure", []).insert(0, node("doc/preamble", "preamble", children=[
    node("doc/preamble/rec-4", "recital", "(4) Diese Verordnung sollte für alle Seilwinden gelten, die neu auf den Markt kommen.")]))


def test_eu_definitions_and_nested_exclusions_are_tracked_item_by_item():
    scope = {"id": "s-1", "src": ["doc/chp-1/art-2/para-1", "doc/chp-1/art-2/para-2/pt-a", "doc/chp-1/art-2/para-2/pt-c/pt-i"]}
    rs = ruleset(cites("d-1", {"element": "doc/chp-1/art-3/pt-1", "sentence": "doc/chp-1/art-3/s1", "role": "definition"}, kind="definition"),
                 cites("r-4", "doc/chp-2/art-4/para-1"), scopes=[scope])
    missing, _, result = uncited(rs, WINCH)
    assert missing == {"doc/chp-1/art-2/para-2/pt-b": "exclusion", "doc/chp-1/art-2/para-2/pt-c/pt-ii": "exclusion",
                       "doc/chp-1/art-3/pt-2": "definition", "doc/chp-1/art-3/pt-3": "definition"}
    nested = next(e for e in result["uncitedNormative"] if e["id"].endswith("pt-ii"))
    assert nested["nestedIn"] == "doc/chp-1/art-2/para-2/pt-c"
    # a top-level item no record cites is one exclusion, with its nested items
    rs["scopes"] = [{"id": "s-1", "src": ["doc/chp-1/art-2/para-1", "doc/chp-1/art-2/para-2/pt-a", "doc/chp-1/art-2/para-2/pt-b"]}]
    assert uncited(rs, WINCH)[0]["doc/chp-1/art-2/para-2/pt-c"] == "exclusion"
    assert "doc/chp-1/art-2/para-2/pt-c/pt-i" not in uncited(rs, WINCH)[0]


def test_recitals_closing_formulas_and_referring_titles_state_no_applicability():
    assert applicability_provisions(WINCH) == ["doc/chp-1/art-2"]


def test_no_unselected_applicability_notice_when_a_scope_reaches_every_rule():
    rule = {"id": "r-4", "type": "requirement", "subject": "seilwinde", "modality": "must", "text": "…",
            "src": ["doc/chp-2/art-4/para-1"], "require": {"fact": "seilwinde.betriebsanleitung"}}
    scope = {"id": "s-1", "governs": "document", "subject": "seilwinde", "src": ["doc/chp-2/art-4/para-1"], "text": "…"}
    base = {**ruleset(rule), "entities": {"seilwinde": {"label": "Seilwinde"}},
            "facts": {"seilwinde.betriebsanleitung": {"label": "Betriebsanleitung beigefügt", "type": "boolean"}}}
    legal = copy.deepcopy(WINCH)  # the duty in the chapter of the applicability provision, which is not selected
    chapters = {n["id"]: n for n in legal["structure"]}
    chapters["doc/chp-1"]["children"].append(chapters.pop("doc/chp-2")["children"][0])
    legal["structure"] = list(chapters.values())
    selection = ["doc/chp-2/art-4"]
    codes = {f["code"] for f in validate(base, legal, scope=selection).findings}
    assert "applicability_not_selected" in codes  # the rules carry no scope: the notice is right
    codes = {f["code"] for f in validate({**base, "scopes": [scope]}, legal, scope=selection).findings}
    assert "applicability_not_selected" not in codes  # a scope reaches them: "they carry no scope" would be false


# ── a fictional test standard (English, list items) ───────────────────────────────────────────────────────────────────
STANDARD = document([
    node("doc/c-5", "clause", number="5", title="Test report", children=[
        node("doc/c-5/c-5_1", "clause", "The test report shall include:", [
            node("doc/c-5/c-5_1/item-a", "listItem", "a) the identification of the specimen;"),
            node("doc/c-5/c-5_1/item-b", "listItem", "b) the test temperature;"),
            node("doc/c-5/c-5_1/item-c", "listItem", "c) the measured maximum load.")]),
        node("doc/c-5/c-5_2", "clause", "The laboratory may use the following equipment:", [
            node("doc/c-5/c-5_2/item-a", "listItem", "a) a tensile tester;"),
            node("doc/c-5/c-5_2/item-b", "listItem", "b) a climate chamber.")])]),
    node("doc/c-6", "clause", number="6", title="Apparatus", children=[
        node("doc/c-6/c-6_1", "clause", "The apparatus consists of", [
            node("doc/c-6/c-6_1/item-a", "dashItem", "— a frame,"),
            node("doc/c-6/c-6_1/item-b", "dashItem", "— a load cell.")])]),
], {"doc/c-5/c-5_1/s1": ["doc/c-5/c-5_1", "doc/c-5/c-5_1/item-a", "doc/c-5/c-5_1/item-b", "doc/c-5/c-5_1/item-c"],
    "doc/c-5/c-5_2/s1": ["doc/c-5/c-5_2", "doc/c-5/c-5_2/item-a", "doc/c-5/c-5_2/item-b"],
    "doc/c-6/c-6_1/s1": ["doc/c-6/c-6_1", "doc/c-6/c-6_1/item-a", "doc/c-6/c-6_1/item-b"]}, "technical_standard", "en")


def test_standard_list_items_are_obligations_or_permissions_and_a_description_is_not_counted():
    rs = ruleset(cites("r-1", {"element": "doc/c-5/c-5_1/item-a", "sentence": "doc/c-5/c-5_1/s1"}),
                 cites("r-2", "doc/c-5/c-5_2/item-a"))
    missing, _, result = uncited(rs, STANDARD)
    assert missing == {"doc/c-5/c-5_1/item-b": "obligation", "doc/c-5/c-5_1/item-c": "obligation", "doc/c-5/c-5_2/item-b": "permission"}
    assert result["listItems"]["byKind"]["descriptive"]["items"] == 2


def test_items_with_sentences_of_their_own_are_reported_with_their_kind_once():
    own = copy.deepcopy(POND)
    own["sentences"] = [s for s in own["sentences"] if s["id"] != "doc/par-2/abs-1/s1"] + [
        {"id": f"doc/par-2/abs-1/nr-{i}/s1", "ranges": [{"elementId": f"doc/par-2/abs-1/nr-{i}", "start": 0, "end": 10}]} for i in (1, 2, 3)]
    missing, _, result = uncited(ruleset(POND_ALL[0], *POND_ALL[3:], scopes=[POND_SCOPE]), own)
    assert missing == {"doc/par-2/abs-1/nr-2": "definition", "doc/par-2/abs-1/nr-3": "definition"}
    ids = [e["id"] for e in result["uncitedNormative"]]
    assert "doc/par-2/abs-1/nr-2/s1" not in ids and len(ids) == len(set(ids))


# ── D-2: a rejected scope declaration ─────────────────────────────────────────────────────────────────────────────────
INVALID_SCOPE = {**copy.deepcopy(SCOPE), "review": {"status": "draft"}}  # `review` is no property of a scope


def test_a_rejected_scope_declaration_is_counted_and_shown_apart_from_rejected_rules():
    result, _ = extract(answer(HEATED, WEIGHT), par_1=[{"rules": [], "scopes": [INVALID_SCOPE]}, {"rules": [], "scopes": [INVALID_SCOPE]}])
    [scope] = [r for r in result.rejected if r.get("kind") == "scope"]
    assert scope["id"] == "s-1" and scope["part"] == "doc/par-1" and "review" in scope["reasons"][0]
    assert scope["candidate"]["unless"] == SCOPE["unless"]
    generation = result.to_json_dict()["_generation"]
    assert generation["counts"]["rejected"] == 0 and generation["counts"]["scopesRejected"] == 1
    assert generation["extractionStatus"]["scopesRejected"] == 1
    part = next(p for p in generation["extractionStatus"]["parts"] if p["targetId"] == "doc/par-1")
    assert part["scopesRejected"] == 1 and part["rulesRejected"] == 0 and "scope declaration" in part["notice"]
    assert part_report(result, "doc/par-1")["scopesRejected"] == 1
    # its passages are cited only by the rejected declaration, not "uncited"
    explained = {e["id"]: e["reason"] for e in generation["coverage"]["uncitedExplained"]}
    assert explained.get("doc/par-1/abs-2/nr-1") == "cited_only_by_rejected" or "doc/par-1/abs-2/nr-1" in generation["coverage"]["citedOnlyByRejected"]


def test_a_rejected_scope_the_correction_replaces_is_not_reported():
    result, _ = extract(answer(HEATED, WEIGHT), par_1=[{"rules": [], "scopes": [INVALID_SCOPE]}, answer(scopes=[SCOPE])])
    assert not [r for r in result.rejected if r.get("kind") == "scope"]
    assert result.to_json_dict()["_generation"]["counts"]["scopesRejected"] == 0


# ── D-3: a wording repair that narrows the requirement ────────────────────────────────────────────────────────────────
ROOMS = "In Bootshäusern und Werkstätten muss der Abstand zum Ufer mindestens 5 m betragen."
PROVISION = "In Bootshäusern und Werkstätten muss der Abstand zum Ufer mindestens 5 m betragen."


def test_dropping_words_of_the_provision_from_the_text_or_a_quoted_condition_is_narrowing():
    before = changed(HEATED, text=ROOMS)
    assert correction.narrowed(before, changed(HEATED, text="In Bootshäusern muss der Abstand zum Ufer mindestens 5 m betragen."),
                               PROVISION) == ["human-readable wording"]
    assert correction.narrowed(before, changed(HEATED, text="In Bootshäusern und in Werkstätten muss der Uferabstand mindestens "
                                                            "5 m betragen."), PROVISION) == []  # reworded, nothing lost
    quoted = changed(HEATED, reading={"modal": "muss"})  # the quoted condition and exception are gone
    assert correction.narrowed(HEATED, quoted, "Wenn das Bootshaus beheizt ist, muss … es sei denn, eine Brandwand ist vorhanden") \
        == ["quoted conditions or exceptions"]
    # the modal wording may change ("darf … nicht" to "darf … keine"): no content word is lost
    assert correction.narrowed(changed(WEIGHT, reading={"modal": "darf … nicht überschreiten"}),
                               changed(WEIGHT, reading={"modal": "darf … keinesfalls überschreiten"}), "") == []


def apply(original, corrected, code, provision=None, headings=None):
    part = Part("doc/par-2", 0, dict(ENTITIES), dict(FACTS), [], [copy.deepcopy(original)])
    patch = Part("doc/par-2", 0, {}, {}, [], [copy.deepcopy(corrected)])
    requested = [{"target": original["id"], "kind": "rule", "path": "/reading", "origin": "source_check", "code": code,
                  "severity": "semantic", "message": "…"}]

    def check(candidate):
        rs = {"schemaVersion": "3.0", "document": {"id": "bootshausordnung", "language": "de"}, "entities": candidate.entities,
              "facts": candidate.facts, "rules": candidate.rules}
        return validate(rs, ORDINANCE, scope=["doc/par-2"]).findings, rs

    return correction.apply(part, patch, [], [], requested, check, provision, headings=headings)


def test_a_wording_only_repair_that_narrows_the_text_is_a_suggestion_not_a_repair():
    legal = correction.provision_text(ORDINANCE)
    original = changed(HEATED, text="Wenn das Bootshaus beheizt ist, muss der Abstand zum Ufer mindestens 5 m betragen, "
                                    "es sei denn, eine Brandwand ist vorhanden.")
    narrowed = changed(original, text="Der Abstand zum Ufer muss mindestens 5 m betragen.")
    result, [outcome] = apply(original, narrowed, "missing_condition", legal, correction.heading_text(ORDINANCE))
    assert outcome["outcome"] == "suggested" and outcome["changes"] == ["human-readable wording"]
    assert result.rules[0]["text"] == original["text"]  # the original stays, with its findings


def test_a_quote_dropped_with_the_heading_that_states_it_is_narrowing():
    """The condition is in the title of the provision ("Betrieb"), not in its sentence."""
    original = changed(HEATED, text="Im Betrieb muss der Abstand zum Ufer mindestens 5 m betragen.")
    rewritten = changed(original, text="Der Abstand zum Ufer muss mindestens 5 m betragen.")
    _, [outcome] = apply(original, rewritten, "invented_condition", correction.provision_text(ORDINANCE), correction.heading_text(ORDINANCE))
    assert outcome["outcome"] == "suggested"
    _, [outcome] = apply(original, rewritten, "invented_condition", correction.provision_text(ORDINANCE))
    assert outcome["outcome"] == "applied"  # without the heading the word is not the provision's: a quote repair


# ── D-4: one gap of several restricting scopes is reported once ───────────────────────────────────────────────────────
def test_requirements_out_of_reach_of_nested_scopes_are_reported_once():
    from .test_v3_fidelity import rules as valid
    outer = {**copy.deepcopy(SCOPE), "id": "s-1"}
    inner = {**copy.deepcopy(SCOPE), "id": "s-2", "governs": ["doc/par-2"]}
    rs = valid(HEATED, WEIGHT, scopes=[outer, inner])
    found = [f for f in validate(rs, ORDINANCE).findings if f["code"] == "scope_without_rules"]
    assert len(found) == 1 and "bootswagen" in found[0]["message"]
    assert "out of reach of scope s-" in found[0]["message"]
    alone = [f for f in validate(valid(HEATED, WEIGHT, scopes=[outer]), ORDINANCE).findings if f["code"] == "scope_without_rules"]
    assert len(alone) == 1  # the genuine finding stays


def test_list_coverage_kinds_are_generic_and_documented():
    assert set(list_coverage.KIND_LABEL) == {"definition", "exclusion", "scope", "obligation", "prohibition", "permission",
                                            "recommendation", "requirement"}
