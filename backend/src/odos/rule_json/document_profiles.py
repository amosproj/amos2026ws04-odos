"""Document-type profiles: which kind of normative document a Legal JSON is (`profile_for`, by `documentType`, then
`legalSystem`), and the wording of binding rules and recommendations in it. The Rule JSON 3.0 prompt adds a note per
profile (`odos.llm.extraction.prompt.PROFILE_NOTES`); the checks use the modal wording (`recommendation_words`,
`binding_words`). Adding a document type means adding one `ExtractionProfile` to `PROFILES`."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class ExtractionProfile:
    name: str
    document_types: tuple[str, ...]  # Legal JSON 2.0 `documentType` values this profile is for
    legal_systems: tuple[str, ...]  # fallback: Legal JSON `legalSystem` values
    # (language, regular expression) wording of a recommendation and of a binding rule (requirement, prohibition,
    # permission), for the checks of the modality against the cited wording; empty where the document type has no recommendations
    # (German "soll" binds, EU "should" stands only in recitals)
    recommendation_words: tuple[tuple[str, str], ...] = ()
    binding_words: tuple[tuple[str, str], ...] = ()
    # modal verbs that everyday language reads as a recommendation and this document type as a duty: a rule quoting one is
    # binding (`odos.llm.extraction.recovery.binding_modal`)
    binding_modals: tuple[tuple[str, str], ...] = ()


GERMAN_LEGISLATION = ExtractionProfile(
    name="german_legislation",
    document_types=("de_legislation",),
    legal_systems=("de",),
    binding_modals=(("de", r"\bsoll(?:en)?\b"),),
)

EU_LEGISLATION = ExtractionProfile(
    name="eu_legislation",
    document_types=("eu_regulation", "eu_decision", "eu_legislation"),
    legal_systems=("eu",),
)

EU_DIRECTIVE = ExtractionProfile(
    name="eu_directive",
    document_types=("eu_directive",),
    legal_systems=(),
)

TECHNICAL_STANDARD = ExtractionProfile(
    name="technical_standard",
    document_types=("technical_standard",),
    legal_systems=("ts",),
    recommendation_words=(("de", r"\bsollten?\b"), ("en", r"\bshould\b")),
    binding_words=(("de", r"\b(?:muss|müssen|darf|dürfen)\b"), ("en", r"\b(?:shall|must)\b")),
)

GENERIC = ExtractionProfile(
    name="generic",
    document_types=(),
    legal_systems=(),
)

PROFILES: tuple[ExtractionProfile, ...] = (GERMAN_LEGISLATION, EU_LEGISLATION, EU_DIRECTIVE, TECHNICAL_STANDARD)


def profile_for(legal_json: dict) -> ExtractionProfile:
    """The profile for the document's `documentType`, else its `legalSystem`, else the generic one."""
    document_type = legal_json.get("documentType")
    for profile in PROFILES:
        if document_type in profile.document_types:
            return profile
    legal_system = legal_json.get("legalSystem")
    for profile in PROFILES:
        if legal_system in profile.legal_systems:
            return profile
    return GENERIC
