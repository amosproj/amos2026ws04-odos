"""How long the model's answer to an extraction target is expected to be, from the text the target owns.

    tokens = BASE + UNIT × units + CHAR × characters

`units` are the target's text-bearing elements and table rows (each Absatz, list item or row yields records or
conditions of its own), `characters` the length of their text and cells. The estimate is additive, so the planner adds up
the own share (`tokens - BASE`) of the elements it puts into one target.

Calibrated on 2026-12-09 (`scripts/calibrate_output_budget.py`) against the complete first answers of the archived Rule
JSON 3.0 runs whose owned text can be identified (German laws, EU acts, technical standards): an upper envelope, not a
fit. Few answers are longer than their estimate (the largest by a factor of about 1.35), which is why the planner keeps
the estimate of a target at a fraction of the answer limit (`odos.llm.chunking.chunk_planner.Budget`). The archive is small and comes
from one prompt version: the estimate guarantees nothing for other documents or prompts, and a target cut off anyway is
divided by the bounded recovery of `odos.llm.extraction.runner`.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass

from odos.llm.chunking.scope import _walk

BASE = 2_000  # the answer object, declarations and scopes of a target, whatever its size
UNIT = 300  # per text-bearing element or table row
CHAR = 0.5  # per character of text or table cell


@dataclass(frozen=True)
class Estimate:
    characters: int
    units: int
    tokens: int

    def to_json(self) -> dict:
        return asdict(self)


def estimate(structure: list) -> Estimate:
    """The expected answer, in tokens, to a target holding `structure` (Legal JSON nodes with their children)."""
    characters = units = 0
    for node in _walk(structure or []):
        if not isinstance(node, dict):
            continue
        text = node["text"] if isinstance(node.get("text"), str) else ""
        rows = node["rows"] if isinstance(node.get("rows"), list) else []
        if text.strip():
            characters += len(text)
            units += 1
        for row in rows:
            units += 1
            characters += sum(len(str(cell)) for cell in row) if isinstance(row, list) else len(str(row))
    return Estimate(characters, units, round(BASE + UNIT * units + CHAR * characters))
