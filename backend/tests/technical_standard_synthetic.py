"""A technical standard about a fictional device (all content invented) and a fake model, shared by the technical-standard tests."""

import json

from test_technical_standard_parser import Doc

from odos.legal_json.exporter import to_legal_json
from odos.llm.bedrock import BedrockConfig, BedrockResponse
from odos.llm.chunking.scope import _walk
from odos.parsing import parse_document
from odos.llm.extraction import verification

IDENTIFIER, EDITION = "DIN EN ISO 9900001:2091-01", "2091-01"
SCOPE_TEXT = "Dieses erfundene Blatt gilt fuer Quirlophone."
REFERENCE_TEXT = "DIN EN 9900041, Farben fuer Glimmraeder"
TERM, TERM_ID = "Quirlophon", "doc/c-3/c-3_1"
REQUIREMENT_TEXT = "Das Glimmrad muss mindestens 37 mm breit sein."
TABLE_ROWS = [["Bauteil", "Mindestbreite in mm"], ["Summkapsel", "12"], ["Deckel", "58"]]

REQUIREMENT = "doc/c-4/c-4_1/txt-1"
TABLE = "doc/c-4/c-4_1/tab-1"
NOTE = "doc/c-4/c-4_1/note-1"
INFORMATIVE = "doc/annex-a/c-A_1/txt-1"
NORMATIVE_ANNEX = "doc/annex-b/c-B_1/txt-1"


def standard() -> Doc:
    d = Doc(pages=9, header=IDENTIFIER)
    d.h(IDENTIFIER, 1).x("Quirlophone fuer Gedankenspiele", 1)
    d.h("Vorwort", 2).x("Dieses erfundene Blatt hat keinen Vorgaenger.", 2)
    d.h("1 Anwendungsbereich", 3).x(SCOPE_TEXT, 3)
    d.h("2 Normative Verweisungen", 3).x("Diese erfundenen Blaetter werden genannt.", 3).x(REFERENCE_TEXT, 3)
    d.h("3 Begriffe", 4).x("Fuer dieses Spiel gelten diese Woerter.", 4)
    d.h("3.1", 4).h(TERM, 4).x("erdachtes Instrument mit Glimmrad und Summkapsel", 4)
    d.h("4 Spielregeln", 5).h("4.1 Radbreite", 5).x(REQUIREMENT_TEXT, 5)
    d.table(5, TABLE_ROWS, caption="Tabelle 1 - Mindestbreiten")
    d.x("ANMERKUNG Die Breiten gelten nur bei blauem Licht.", 5)
    d.h("Anhang A", 6).x("(informativ)", 6).h("Bastelideen", 6).h("A.1 Vorschlag", 6).x("Das Glimmrad sollte 64 mm breit sein.", 6)
    d.h("Anhang B", 7).x("(normativ)", 7).h("Klangprobe", 7).h("B.1 Probelauf", 7).x("Der Probelauf muss in jeder Spielrunde stattfinden.", 7)
    d.h("Literaturhinweise", 8).x("[1] DIN EN ISO 9900014-1, Lieder fuer Quirlophone", 8)
    d.h("Stichwortverzeichnisse", 9).x("Quirlophon 3.1", 9)
    return d


def standard_legal_json(directory) -> dict:
    raw = standard().save(directory / "docling_raw.json")
    return to_legal_json(parse_document(raw, "technical_standard")).model_dump(mode="json", by_alias=True, exclude_none=True)


def nodes(document: dict) -> dict:
    return {n["id"]: n for n in _walk(document["structure"])}


def rule(identifier: str, element: str, value: int, modality: str = "must") -> dict:
    return {"id": identifier, "type": "requirement", "modality": modality, "subject": "glimmrad",
            "text": f"Die Breite betraegt {value} mm.", "src": [element],
            "require": {"op": ">=", "args": [{"fact": f"glimmrad.width_{identifier}"}, {"value": value, "unit": "mm"}]}}


def primary(rule: dict) -> str:
    first = rule["src"][0]
    return first if isinstance(first, str) else first["element"]


class FakeModel:
    """Answers each target with the prepared Rule JSON 3.0 rules whose first source it contains; a source check finds
    nothing."""

    def __init__(self, *rules: dict):
        self.config, self.rules, self.prompts = BedrockConfig(), rules, []

    def converse(self, system, user, **kwargs):
        if user.startswith(verification.HEADER):
            return BedrockResponse('{"findings": []}', "end_turn", 100, 50, 1, self.config.model_id)
        target = json.loads(user.split("\n", 1)[1])["target"]
        self.prompts.append((system, target))
        ids = {n["id"] for n in _walk(target["structure"])}
        found = [r for r in self.rules if primary(r) in ids]
        element = primary(found[0]) if found else target["structure"][0]["id"]
        answer = {"entities": {"glimmrad": {"label": "Glimmrad", "src": element}},
                  "facts": {f"glimmrad.width_{r['id']}": {"label": "Breite", "type": "quantity", "unit": "mm", "src": primary(r)}
                            for r in found},
                  "scopes": [SCOPE] if SCOPE["src"][0] in ids else [], "rules": found}
        return BedrockResponse(json.dumps(answer), "end_turn", 100, 50, 1, self.config.model_id)


SCOPE = {"id": "scope-document", "governs": "document", "subject": "glimmrad", "text": SCOPE_TEXT, "src": ["doc/c-1/txt-1"]}
RULES = (rule("clause", REQUIREMENT, 37), rule("table", TABLE, 12), rule("note", NOTE, 37),
         rule("informative", INFORMATIVE, 64), rule("annex", NORMATIVE_ANNEX, 1))
