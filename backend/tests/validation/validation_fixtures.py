"""Test data shared by the validation tests (`tests/validation/shared` and `tests/validation/shacl`)."""

from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
DUPLEX_TTL = REPO_ROOT / "dev-fixtures" / "digital-twins" / "Duplex_LBD.ttl"
GRUNDSCHULE_JSON = REPO_ROOT / "dev-fixtures" / "digital-twins" / "DigitalTwin-grundschule_sachsen-120.json"
MBO_RULES_JSON = (
    REPO_ROOT / "dev-fixtures" / "bedrock-extraction-results" / "mbo_2026-11-24_16-41-41-908546Z.rules.json"
)

FLAT_WINDOW_FAIL_TTL = """
@prefix ex: <http://example.org/twin#> .
@prefix xsd: <http://www.w3.org/2001/XMLSchema#> .

ex:w1 a ex:EscapeWindow ;
    ex:clearWidthM "0.89"^^xsd:decimal .
"""

FLAT_WINDOW_PASS_TTL = """
@prefix ex: <http://example.org/twin#> .
@prefix xsd: <http://www.w3.org/2001/XMLSchema#> .

ex:w1 a ex:EscapeWindow ;
    ex:clearWidthM "0.95"^^xsd:decimal .
"""

FLAT_WINDOW_PASS_WITH_SOLAR_TTL = """
@prefix ex: <http://example.org/twin#> .
@prefix xsd: <http://www.w3.org/2001/XMLSchema#> .

ex:w1 a ex:EscapeWindow ;
    ex:clearWidthM "0.95"^^xsd:decimal .

ex:panel1 a ex:IfcSolarDevice ;
    ex:ratedWatt "420"^^xsd:integer .
"""

SAMPLE_WINDOW_RULE = {
    "schemaVersion": "2.0",
    "id": "mbo-par-37-abs-5",
    "source": {
        "documentId": "mbo",
        "documentTitle": "MUSTERBAUORDNUNG",
        "language": "de",
        "citation": "§ 37 Abs. 5",
        "elements": [{"elementId": "doc/teil-3/par-37/abs-5", "role": "primary", "pdfPages": [31]}],
    },
    "classification": {
        "type": "obligation",
        "normativeCategory": "substantive",
        "summary": "Fenster als Rettungswege müssen im Lichten mindestens 0,90 m breit sein.",
    },
    "applicability": {
        "targets": [{"entity": "Fenster", "entityType": "escape_window", "description": "Rettungswegfenster"}]
    },
    "requirements": [
        {"kind": "numeric", "fact": "clear_width", "operator": ">=", "value": 0.90, "unit": "m"}
    ],
    "review": {"status": "approved", "machineCheckable": True},
}
