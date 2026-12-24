"""Invented legal documents for the robot and technical-equipment fixtures of dev-fixtures/validation-test-suite, and
the mappings a reviewer is expected to approve (manually curated from each ontology's documentation).

The wording is written for these tests; it is not taken from the Machinery Directive, the Machinery Regulation or any
standard. The documents go through the real definition extractor, so the tests see real Definitions JSON. A term that is
not listed in `*_EXPECTED` is expected to stay unmapped (traps: a term whose word appears in an unrelated description,
the same word with another meaning)."""

from __future__ import annotations

from pathlib import Path

FIXTURES = Path(__file__).resolve().parents[3] / "dev-fixtures" / "validation-test-suite"
ROBOT_ONTOLOGY = FIXTURES / "02-industrial-robot" / "ontology.json"
EQUIPMENT_ONTOLOGY = FIXTURES / "03-fictional-technical-equipment" / "ontology.json"
SCHOOL_ONTOLOGY = FIXTURES / "01-school-building" / "ontology.json"


def node(eid: str, type_: str, text: str | None = None, *children: dict, **extra) -> dict:
    out = {"id": eid, "type": type_, **extra}
    if text is not None:
        out["text"] = text
    if children:
        out["children"] = list(children)
    return out


ROBOT_TERMS = [
    ("robot cell", "an assembly of one or more robot manipulators, their controller and their safeguarding that works as one installation;"),
    ("partly completed machinery", "an assembly which cannot by itself perform a specific application and which is intended to be incorporated into other machinery;"),
    ("manufacturer", "any natural or legal person who designs or builds a robot installation and places it on the market under its own name;"),
    ("authorised representative", "any natural or legal person established in the Union who has a written mandate from a manufacturer to act on its behalf;"),
    ("emergency stop device", "a manually actuated control device used to initiate an emergency stop function of the installation;"),
    ("guard", "a physical barrier, designed as part of the installation, that provides protection by separating persons from the hazard zone;"),
    ("protective device", "a device other than a guard which reduces the risk, either alone or together with a guard;"),
    ("declaration of incorporation", "the document by which the manufacturer of partly completed machinery states which requirements are met;"),
    ("assembly instructions", "the instructions which describe the conditions to be met for the correct incorporation of partly completed machinery;"),
    ("teach pendant", "a hand-held unit used to program the manipulator and to move it in manual mode;"),
    ("end effector", "a device attached to the mechanical interface of the manipulator so that it can perform its task;"),
    ("notified body", "a conformity assessment body that a Member State has notified for the procedures of this Regulation;"),
    ("market surveillance authority", "an authority of a Member State responsible for carrying out market surveillance;"),
    ("harmonised standard", "a European standard adopted on the basis of a request made by the Commission;"),
    ("substantial modification", "a change of an installation after it is placed on the market that its manufacturer did not foresee;"),
    ("controller", "the natural or legal person who decides how the records referred to in Article 4 are kept;"),
    ("placing on the market", "the first making available of a robot installation on the Union market;"),
    ("hand-guided machine", "a machine that is moved by the hands of an operator while it works;"),
]

ROBOT_LEGAL = {
    "id": "fictional-robot-regulation", "language": "en", "legalSystem": "eu", "documentType": "eu_regulation",
    "structure": [
        node("art-1", "article", None,
             node("art-1/para-1", "paragraph", "This Regulation lays down requirements for fictional robot installations.", marker="1.", pages=[1]),
             marker="Article 1", number="1", title="Subject matter", pages=[1]),
        node("art-2", "article", None,
             node("art-2/intro", "text", "For the purposes of this Regulation, the following definitions apply:", pages=[1]),
             *[node(f"art-2/pt-{i}", "point", f"‘{term}’ means {text}", marker=f"({i})", pages=[1])
               for i, (term, text) in enumerate(ROBOT_TERMS, start=1)],
             marker="Article 2", number="2", title="Definitions", pages=[1, 2]),
        node("art-3", "article", None,
             node("art-3/para-1", "paragraph", "Each robot cell shall have at least one emergency stop device at every operating position.",
                  marker="1.", pages=[2]),
             node("art-3/para-2", "paragraph", "A guard shall be fixed or interlocked.", marker="2.", pages=[2]),
             marker="Article 3", number="3", title="Emergency stop", pages=[2]),
    ],
}

# term -> local ids of the ontology elements a reviewer is expected to approve
ROBOT_EXPECTED = {
    "robot cell": ["RobotCell"],
    "partly completed machinery": ["RobotManipulator"],
    "manufacturer": ["Manufacturer", "RobotCell/manufacturer", "RobotManipulator/manufacturer"],
    "authorised representative": ["AuthorisedRepresentative", "RobotCell/authorised_representative", "RobotManipulator/authorised_representative"],
    "emergency stop device": ["EmergencyStopButton", "CellComponent/emergency_stop_devices"],
    "guard": ["SafeguardingDevice", "PerimeterFence"],
    "protective device": ["SafeguardingDevice", "LightCurtain", "AreaScanner"],
    "declaration of incorporation": ["IncorporationDeclaration", "RobotManipulator/incorporation_declaration"],
    "assembly instructions": ["AssemblyInstructions", "RobotManipulator/assembly_instructions"],
    "teach pendant": ["TeachPendant"],
    "end effector": ["EndEffector"],
    "notified body": ["NotifiedBody", "ConformityDossier/assessment_notified_body"],
    "placing on the market": ["RobotCell/placed_on_market", "RobotManipulator/placed_on_market"],
    "hand-guided machine": ["RobotCell/guidance", "LoadAssistStation"],
}

EQUIPMENT_TERMS = [
    ("Zugangsobjekt", "nicht angetriebenes Objekt des digitalen Anlagenmodells, über das Personen eine Wartungsstelle erreichen"),
    ("Modelltreppe", "Zugangsobjekt mit einer geordneten Folge von Stufen und einem angegebenen Steigungswinkel"),
    ("Modell-Stufenleiter", "Zugangsobjekt mit Sprossen, das steiler als eine Modelltreppe ist"),
    ("Plattform", "begehbare Fläche oberhalb der Bezugsebene, von der aus gewartet wird"),
    ("Umwehrung", "Bauteil an einer begehbaren Kante, das Personen vor dem Absturz schützt"),
    ("Fußleiste", "Aufkantung am unteren Rand einer Umwehrung gegen das Herabfallen von Gegenständen"),
    ("Handlauf", "Bauteil, an dem sich eine Person beim Begehen einer Modell-Stufenleiter festhält"),
    ("Durchgang", "Öffnung in einer Umwehrung, durch die Personen oder Material die Plattform erreichen"),
    ("Plattformhöhe", "senkrechter Abstand der Plattform über der Bezugsebene"),
    ("Steigung", "senkrechter Abstand zwischen den Oberkanten zweier aufeinander folgender Stufen"),
    ("Auftritt", "waagerechte Tiefe der begehbaren Fläche einer Stufe"),
    ("Bezugsebene", "festgelegte Höhenlage, von der aus Höhen im Modell gemessen werden"),
    ("Prüfintervall", "Zeitraum zwischen zwei wiederkehrenden Prüfungen desselben Objekts"),
    ("Nutzungsklasse", "Einstufung eines Zugangsobjekts nach Häufigkeit und Art seiner Benutzung"),
    ("Wartungskennzeichnung", "Angabe am Modellobjekt, wann und von wem es zuletzt gewartet wurde"),
    ("Kennung", "eindeutige Bezeichnung eines Objekts im digitalen Anlagenmodell"),
    ("Begehungszone", "Raum oberhalb einer Plattform, in dem sich Personen beim Gehen bewegen"),
]

EQUIPMENT_LEGAL = {
    "id": "fictional-access-standard", "language": "de", "documentType": "technical_standard",
    "structure": [
        node("c-1", "clause", None,
             node("c-1/txt-1", "text", "Dieses Dokument gilt für Zugangsobjekte erdachter Anlagenmodelle.", pages=[1]),
             number="1", title="Anwendungsbereich", germanType="Abschnitt", pages=[1]),
        node("c-3", "clause", None,
             node("c-3/intro", "text", "Für die Anwendung dieses Dokuments gelten die folgenden Begriffe.", pages=[2]),
             *[node(f"c-3/c-3_{i}", "definition", None, node(f"c-3/c-3_{i}/txt-1", "text", text, pages=[2]),
                    number=f"3.{i}", title=term, pages=[2])
               for i, (term, text) in enumerate(EQUIPMENT_TERMS, start=1)],
             number="3", title="Begriffe", germanType="Abschnitt", pages=[2]),
        node("c-5", "clause", None,
             node("c-5/txt-1", "text", "Jede Plattform mit einer Plattformhöhe über 500 mm muss an jeder begehbaren Kante eine Umwehrung haben.",
                  pages=[3]),
             node("c-5/txt-2", "text", "Eine Modelltreppe muss beidseitig einen Handlauf haben.", pages=[3]),
             number="5", title="Anforderungen", germanType="Abschnitt", pages=[3]),
    ],
}

EQUIPMENT_EXPECTED = {
    "Zugangsobjekt": ["AccessComponent"],
    "Modelltreppe": ["ModelStair"],
    "Modell-Stufenleiter": ["ModelLadder"],
    "Plattform": ["MaintenancePlatform"],
    "Umwehrung": ["Guardrail"],
    "Fußleiste": ["Toeboard"],
    "Handlauf": ["Handrail"],
    "Durchgang": ["GuardrailPassage"],
    "Plattformhöhe": ["MaintenancePlatform/height_above_datum_mm"],
    "Steigung": ["AccessStep/rise_mm"],
    "Auftritt": ["AccessStep/tread_mm"],
    "Nutzungsklasse": ["AccessClassification/use_class"],
    "Wartungskennzeichnung": ["AccessComponent/maintenance_marking"],
    "Kennung": ["Asset/identifier"],
}


# an invented building ordinance in the style of German building law (not the MBO wording)
SCHOOL_TERMS = [
    ("Gebäude", "Gebäude sind selbständig nutzbare, überdachte bauliche Anlagen, die von Menschen betreten werden können."),
    ("Aufenthaltsräume", "Aufenthaltsräume sind Räume, die für einen längeren Aufenthalt von Menschen vorgesehen sind."),
    ("Geschosse", "Geschosse sind Ebenen eines Gebäudes, deren Fußboden über der Geländeoberfläche liegt."),
    ("Treppenaugen", "Treppenaugen sind die offenen Räume zwischen den Läufen einer Treppe."),
    ("Werbeanlagen", "Werbeanlagen sind ortsfeste Einrichtungen, die der Ankündigung oder Anpreisung dienen."),
    ("Bauprodukte", "Bauprodukte sind Produkte, die hergestellt werden, um dauerhaft in bauliche Anlagen eingebaut zu werden."),
]

SCHOOL_LEGAL = {
    "id": "fictional-building-ordinance", "language": "de", "legalSystem": "de", "documentType": "de_legislation",
    "structure": [
        node("par-1", "section", "Dieses Gesetz gilt für erdachte Schulgebäude.", marker="§ 1", title="Anwendungsbereich", pages=[1]),
        node("par-2", "section", None,
             # numbered as the comments of the ontology cite them: rooms for staying in "§ 2 Abs. 5", storeys in "§ 2 Abs. 6"
             *[node(f"par-2/abs-{i}", "subsection", text, marker=f"({n})", pages=[1])
               for i, (n, (_, text)) in enumerate(zip((1, 5, 6, 7, 8, 9), SCHOOL_TERMS, strict=True), start=1)],
             marker="§ 2", title="Begriffe", pages=[1]),
        node("par-3", "section", None,
             node("par-3/abs-1", "subsection", "Aufenthaltsräume müssen eine lichte Höhe von mindestens 2,40 m haben.", marker="(1)", pages=[2]),
             node("par-3/abs-2", "subsection", "Treppenaugen sind zu umwehren.", marker="(2)", pages=[2]),
             marker="§ 3", title="Anforderungen", pages=[2]),
    ],
}

SCHOOL_EXPECTED = {
    "Gebäude": ["SchoolBuilding"],
    "Aufenthaltsräume": ["OccupiedRoom", "Classroom", "SpecialtyRoom", "StaffRoom", "AdministrationRoom"],
    "Geschosse": ["Storey", "Level/floor_elevation_m"],
    "Treppenaugen": ["StairwellBase/open_well", "StairwellBase/well_guardrails", "GuardrailLocation/stair_open_well"],
}
