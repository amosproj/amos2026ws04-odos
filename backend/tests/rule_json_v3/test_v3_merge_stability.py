"""Extracting a document again and again: what has to hold whatever the runs found and whatever a person decided.

A small invented gym rule book, in which every sentence makes several requirements. The runs are random: each finds some of
them, in its own words, names, units, order and numbering, and declares its facts in its own way. The `title` of every rule
says which requirement it is, so the tests know what the merge has to find out."""

from __future__ import annotations

import copy
import random

import pytest

from odos.llm.extraction.incremental import merge_previous
from odos.llm.extraction.results import ExtractionResult
from odos.llm.extraction.vocabulary import Part, Vocabulary, merge
from odos.rule_json import model
from odos.rule_json.review import closure, dependency_sha256, effective_ruleset, sha256
from odos.rule_json.validate import validate

from .records import document, f, op, q

THINGS = {"matte": "Matten", "haken": "Haken", "helm": "Helme"}
LEGAL = document(*(f"{plural} müssen im Innenbereich mindestens 30 cm, im Außenbereich mindestens 50 cm und für Kinder mindestens 40 cm hoch sein. "
                   f"{plural} müssen geprüft und unbeschädigt sein und dürfen höchstens 90 cm breit sein. Bei Vorführungen müssen sie nicht geprüft sein. "
                   f"Geprüfte {plural} müssen gekennzeichnet sein."
                   for plural in THINGS.values()))
PLACES = {thing: f"doc/par-1/abs-{n}" for n, thing in enumerate(THINGS, 1)}
REQUIREMENTS = {"inside": 30, "outside": 50, "children": 40, "checked": None, "sound": None, "wide": 90}


class Voice:
    """How one run writes: the names, units and forms it chooses. `plain`: only what the merge must recognise as the same.
    Otherwise it may also declare a fact as something else, or say it with a fact of its own."""

    def __init__(self, rng: random.Random, plain: bool):
        self.rng, self.plain, self.facts = rng, plain, {}
        self.height, self.unit = rng.choice([("hoehe", "cm"), ("hoehe", "mm"), ("hoehe_gesamt", "cm"), ("mass_hoehe", "m")])
        self.checked, self.area = rng.choice(["geprueft", "ist_geprueft"]), rng.choice(["bereich", "einsatzbereich"])
        self.own = set() if plain else {x for x in ("checked", "area", "scale") if rng.random() < 0.4}

    def length(self, thing: str, prop: str, label: str, number: int, operator: str) -> dict:
        fact = f"{thing}.{prop}"
        self.facts[fact] = {"label": label, "type": "quantity", "unit": self.unit}
        value = q({"cm": number, "mm": number * 10, "m": number / 100}[self.unit], self.unit)
        return op(operator, f(fact), value) if self.rng.random() < 0.7 else op({">=": "<=", "<=": ">="}[operator], value, f(fact))

    def rule(self, thing: str, what: str) -> dict:
        body: dict = {"modality": "must"}
        if what in ("inside", "outside", "children"):
            body["require"] = self.length(thing, self.height, "Höhe", REQUIREMENTS[what], ">=")
            if what == "children":
                self.facts[f"{thing}.fuer_kinder"] = {"label": "für Kinder", "type": "boolean"}
                body["when"] = f(f"{thing}.fuer_kinder")
            elif "area" in self.own:  # yes or no, under a name of its own
                fact = f"{thing}.{'innenbereich' if what == 'inside' else 'aussenbereich'}"
                self.facts[fact] = {"label": "im Innenbereich" if what == "inside" else "im Außenbereich", "type": "boolean"}
                body["when"] = f(fact)
            else:
                values = ["innen", "aussen", *(["Halle"] if "scale" in self.own else [])]
                self.facts[f"{thing}.{self.area}"] = {"label": "Bereich", "type": "enum", "values": values}
                body["when"] = op("==", f(f"{thing}.{self.area}"), "innen" if what == "inside" else "aussen")
        elif what == "wide":
            body["require"] = self.length(thing, "breite", "Breite", REQUIREMENTS[what], "<=")
        elif what == "checked" and "checked" in self.own:  # the same name, but not yes or no
            self.facts[f"{thing}.{self.checked}"] = {"label": "geprüft", "type": "enum", "values": ["ja", "nein"]}
            body["require"] = op("==", f(f"{thing}.{self.checked}"), "ja")
        else:
            fact, label = (self.checked, "geprüft") if what == "checked" else ("unbeschaedigt", "unbeschädigt")
            self.facts[f"{thing}.{fact}"] = {"label": label, "type": "boolean"}
            body |= {"require": f(f"{thing}.{fact}")} if self.rng.random() < 0.7 else {"modality": "must_not", "require": op("not", f(f"{thing}.{fact}"))}
        text = LEGAL["structure"][0]["children"][list(THINGS).index(thing)]["text"]
        return {"id": "", "type": "requirement", "title": f"{thing}: {what}", "text": text, "src": [PLACES[thing]], "subject": thing,
                "review": {"status": "draft", "origin": "llm"}, **body}


def extraction(rng: random.Random, plain: bool, things=tuple(THINGS), share: float = 0.7) -> dict:
    """What one run finds in the provisions of `things`."""
    voice = Voice(rng, plain)
    rules = [voice.rule(thing, what) for thing in things for what in REQUIREMENTS if rng.random() < share]
    rng.shuffle(rules)
    for n, r in enumerate(rules, 1):
        r["id"] = f"r-{n}"
    for r in [r for r in rules if r["title"].endswith("checked") and rng.random() < 0.5]:
        thing = r["subject"]
        voice.facts[f"{thing}.vorfuehrung"] = {"label": "Vorführung", "type": "boolean"}
        rules.append({"id": f"g-{len(rules)}", "type": "derogation", "title": f"{thing}: show", "text": "Bei Vorführungen müssen sie nicht geprüft sein.",
                      "src": [PLACES[thing]], "subject": thing, "target": {"rule": r["id"]}, "effect": "not_applicable", "when": f(f"{thing}.vorfuehrung"),
                      "review": {"status": "draft", "origin": "llm"}})
    for r in [r for r in rules if r["title"].endswith("checked") and rng.random() < 0.5]:  # a rule that needs another one
        thing = r["subject"]
        voice.facts[f"{thing}.gekennzeichnet"] = {"label": "gekennzeichnet", "type": "boolean"}
        rules.append({"id": f"k-{len(rules)}", "type": "requirement", "modality": "must", "title": f"{thing}: marked", "text": f"Geprüfte {THINGS[thing]} müssen gekennzeichnet sein.",
                      "src": [PLACES[thing]], "subject": thing, "when": {"rule": r["id"], "is": "met"}, "require": f(f"{thing}.gekennzeichnet"),
                      "review": {"status": "draft", "origin": "llm"}})
    return {"entities": {t: {"label": t.capitalize()} for t in things}, "facts": voice.facts, "rules": rules, "scope": [PLACES[t] for t in things]}


def ruleset(found: dict, run: int) -> dict:
    return {"schemaVersion": "3.0", "document": {"id": LEGAL["id"], "title": LEGAL["title"], "language": "de"}, "entities": copy.deepcopy(found["entities"]),
            "facts": copy.deepcopy(found["facts"]), "rules": copy.deepcopy(found["rules"]),
            "_generation": {"runId": f"{run:08d}" * 4, "coverage": {"scope": found["scope"]}, "counts": {}}}


def again(current: dict, found: dict, run: int, reviews: dict) -> dict:
    """The rule set after another run, as the job makes it: the answer is first put into the names the rule set knows."""
    part = Part("p1", 0, copy.deepcopy(found["entities"]), copy.deepcopy(found["facts"]), [], copy.deepcopy(found["rules"]))
    known = merge([part], Vocabulary.from_rulesets(("previous", current)))
    new = ruleset({**found, "entities": known.entities, "facts": known.facts, "rules": known.rules}, run)
    generation, rules = new.pop("_generation"), new.pop("rules")
    result = merge_previous(ExtractionResult(rules=rules, generation=generation, report={}, header=new), copy.deepcopy(current),
                            {"extractionId": "e", "rules": copy.deepcopy(reviews), "scopes": {}}, LEGAL)
    return {**result.header, "rules": result.rules, "_generation": result.generation}


def decide(rng: random.Random, current: dict, reviews: dict) -> dict:
    """The decisions with a few more: accepted, edited, rejected as wrong or as not applicable."""
    out = dict(reviews)
    for r in current["rules"]:
        if r["id"] not in out and rng.random() < 0.3:
            what = rng.choice(["accepted", "edited", "wrong", "not_applicable"])
            edited = {**copy.deepcopy(r), "title": r["title"], "text": r["text"] + " (bearbeitet)"} if what == "edited" else None
            out[r["id"]] = {"state": "accepted" if what in ("accepted", "edited") else "rejected", "edited": what == "edited", "ruleSha256": sha256(r), "effectiveRule": edited,
                            **({"rejection": "extraction_error" if what == "wrong" else what} if what in ("wrong", "not_applicable") else {})}
    effective = effective_ruleset(current, {i: e["effectiveRule"] for i, e in out.items() if e["effectiveRule"]})
    return {i: {**e, "dependencySha256": e.get("dependencySha256") or dependency_sha256(effective, i)} for i, e in out.items()}


def invalid(rs: dict) -> set[str]:
    return {x["rule"] for x in validate(rs, LEGAL).findings if x["category"] == "invalid_logic"}


def in_force(rs: dict, reviews: dict) -> set[str]:
    """The rules whose decision still holds for what the rule set says."""
    effective = effective_ruleset(rs, {i: e["effectiveRule"] for i, e in reviews.items() if e.get("effectiveRule")})
    return {i for i, e in reviews.items() if e["dependencySha256"] == dependency_sha256(effective, i)}


def titles(rs: dict) -> dict[str, str]:
    return {r["id"]: r["title"] for r in rs["rules"]}


def check(before: dict, found: dict, reviews: dict, now: dict) -> None:
    changes, are, were, runs = now["_generation"]["incremental"], titles(now), titles(before), {r["id"]: r["title"] for r in found["rules"]}
    assert len(are) == len(now["rules"]) and not invalid(now)
    # nothing the run found is lost, and nothing is taken for another requirement
    for x in changes["alreadyStated"]:
        assert are[x["id"]] == runs[x["candidate"]]
    for x in now["_generation"]["otherReadings"]:
        assert x["record"]["title"] == are[x["target"]]
    for x in changes["draftsReplaced"]:
        assert were[x["id"]] == runs[x["by"]] and x["id"] not in reviews
    assert {*were.values(), *runs.values()} == {*are.values()}
    # what a person decided on stays, with the decision
    kept, by_id = now["_generation"]["carriedReviews"], model.rules_by_id(now)
    for i, entry in reviews.items():
        assert by_id[i] == model.rules_by_id(before)[i] and (kept[i]["state"], kept[i].get("effectiveRule")) == (entry["state"], entry["effectiveRule"])
    was, is_now = in_force(before, reviews), in_force(now, kept)
    for i in was - is_now:  # only what is new about the rule makes a decision lapse: a derogation, which has to be confirmed
        assert closure(now, i).rules != closure(before, i).rules, i
    # every reference leads to the rule it means
    for r in now["rules"]:
        if named := r.get("target", {}).get("rule") or r.get("when", {}).get("rule"):
            assert are[named] == f"{r['subject']}: checked"
    # a provision the run did not read keeps its rules as they are
    for r in before["rules"]:
        if r["src"][0] not in found["scope"]:
            assert by_id[r["id"]] == r


def carried(now: dict) -> dict:
    """The decisions as the review gives them to the next run."""
    return {i: {k: v for k, v in e.items() if k not in ("fromExtractionId", "lastEventId")} for i, e in now["_generation"]["carriedReviews"].items()}


@pytest.mark.parametrize("plain", [True, False])
@pytest.mark.parametrize("seed", range(3))
def test_ten_random_runs_lose_nothing_change_no_decision_and_do_not_pile_up(seed, plain):
    rng = random.Random(f"{seed}{plain}")
    current, reviews = ruleset(extraction(rng, plain), 1), {}
    for run in range(2, 12):
        reviews = decide(rng, current, reviews) if rng.random() < 0.5 else reviews
        things = rng.sample(sorted(THINGS), rng.randint(1, len(THINGS)))
        found = extraction(rng, plain, things)
        now = again(current, found, run, reviews)
        check(current, found, reviews, now)
        if plain:  # the runs differ only in names, units, forms and numbers: one rule for each requirement
            assert sorted(titles(now).values()) == sorted({*titles(now).values()})
        reviews = carried(now)
        repeated = again(now, found, run + 50, reviews)  # the same answer once more: nothing is new
        assert [r["id"] for r in repeated["rules"]] == [r["id"] for r in now["rules"]]
        assert repeated["facts"] == now["facts"] and len(repeated["_generation"]["otherReadings"]) == len(now["_generation"]["otherReadings"])
        current = now


@pytest.mark.parametrize("seed", range(3))
def test_runs_that_take_turns_do_not_grow_the_rule_set(seed):
    """Two extractions with vocabularies and declarations of their own, five times each. Only a decision changes what comes:
    where a person rejects a rule as wrong, the other run's version of it is offered once."""
    rng = random.Random(seed)
    first, second = extraction(rng, False, share=1.0), extraction(rng, False, share=1.0)
    current, reviews, sizes = ruleset(first, 1), {}, []
    for run in range(2, 12):
        current = again(current, (second, first)[run % 2], run, reviews)
        reviews = decide(rng, current, carried(current)) if run in (3, 6) else carried(current)
        sizes.append((len(current["rules"]), len(current["facts"]), len(current["_generation"]["otherReadings"])))
    assert sizes[1] == sizes[0] and sizes[4] == sizes[3] and len({*sizes[6:]}) == 1, sizes


@pytest.mark.parametrize("seed", range(6))
def test_the_order_of_the_rules_changes_nothing(seed):
    rng = random.Random(seed)
    first, second = ruleset(extraction(rng, False), 1), extraction(rng, False)
    reviews = decide(rng, first, {})
    turned = {**first, "rules": first["rules"][::-1], "facts": dict(reversed(first["facts"].items()))}
    one, other = again(first, second, 2, reviews), again(turned, {**second, "rules": second["rules"][::-1]}, 2, reviews)

    def content(rs):
        return sorted(((r["id"], {k: v for k, v in r.items() if k != "id"}) for r in rs["rules"]), key=str), rs["facts"], rs["entities"]
    assert content(one) == content(other)
