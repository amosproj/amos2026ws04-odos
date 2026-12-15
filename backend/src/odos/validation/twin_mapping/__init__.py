"""Automatic twin-mapping proposals (Issue #145): an engine-independent component that proposes an `odos-twin-mapping`
for a Rule JSON 3.0 rule set and a digital twin, for users without an ontology.

Every generated entry is `proposed`; only a person's confirmation (`review.apply_review`) makes an entry `confirmed`,
and only confirmed entries are ever read by a validation engine (`odos.validation.ruml.mapping.compile_mapping`). The
component does not evaluate rules and does not depend on RUML or SHACL evaluation; it reuses the mapping contract
(`parse_mapping`, `check_mapping`, `Schema`) from `odos.validation.ruml.mapping`.

Modules: `demand` (what the rules need), `profile` (what the twin offers), `generate` (candidates, gates, ranking,
classification, output), `semantic` (optional pinned multilingual models), `assist` (optional language-model assistant), `review` (applying a
person's decisions), `router` (the API)."""

from odos.validation.twin_mapping.generate import GENERATOR, ClassConflict, Settings, generate

__all__ = ["GENERATOR", "ClassConflict", "Settings", "generate"]
