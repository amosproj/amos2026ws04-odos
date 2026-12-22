"""The one way to the definitions and the ontology mapping of a job: both brought up to date first.

Definitions and suggestions are derived data. They are made again when the legal text, the definition extractor or the
matcher changed since they were stored, whoever asks first: a page, an export, the twin mapping or rule extraction. So a
document processed by an earlier ODOS version needs no visit to a particular page and no migration run, and a restart
changes nothing. `store.refresh` decides what happens to the saved decisions.

It writes only when something is out of date, and is called under the API's job lock.
"""

from __future__ import annotations

import json
from pathlib import Path

from odos.artifact_names import DEFINITIONS_JSON
from odos.definitions import artifacts
from odos.ontology_mapping import store

EARLIER = "definitions.earlier.json"  # in the mapping's folder, only while an update runs


def up_to_date(directory: Path, force: bool = False) -> tuple[dict, bool]:
    """(the current definitions, whether the stored mapping had to be updated to them). `force`: extract the definitions
    again in any case. Raises `artifacts.DefinitionsError` and `store.MappingError`.

    The decisions were made on the definitions stored before, so these are kept until the mapping has followed: an update
    that was interrupted, or an extraction that failed, is completed by the next call."""
    directory = Path(directory)
    folder = directory / store.DIRECTORY
    earlier, state = _read(folder / EARLIER), _read(folder / store.STATE)
    if earlier is None or not store.made_for(state or {}, earlier):  # none, or left behind by an update that did finish
        earlier = _read(directory / DEFINITIONS_JSON)
        if earlier is not None and state is not None and (force or artifacts.definitions_status(directory)["state"] != "current"):
            store.write_json(folder / EARLIER, earlier)
    definitions = artifacts.current_definitions(directory, force=force)
    updated = store.refresh(directory, definitions, earlier)
    (folder / EARLIER).unlink(missing_ok=True)
    return definitions, updated


def _read(path: Path) -> dict | None:
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return value if isinstance(value, dict) else None
