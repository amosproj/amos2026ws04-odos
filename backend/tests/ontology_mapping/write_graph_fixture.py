"""Writes the frontend's graph explorer test data (frontend/src/demo/graph/graphTestData.json) from the real API: the
invented robot law of synthetic_domains.py goes through the real definition extractor and matcher against the committed
industrial-robot ontology (dev-fixtures/validation-test-suite/02-industrial-robot), and a reviewer then approves, rejects
and marks a few definitions, so every review state occurs. Nothing is invented by hand and nothing calls a model.

    cd backend && .venv/bin/python tests/ontology_mapping/write_graph_fixture.py
"""

import json
import os
import sys
import tempfile
from pathlib import Path
from unittest.mock import patch

TESTS = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(TESTS), str(TESTS / "ontology_mapping"), str(TESTS.parent / "src")]

OUT = TESTS.parents[1] / "frontend" / "src" / "demo" / "graph" / "graphTestData.json"


def main() -> None:
    os.environ.pop("ODOS_DATABASE_ENABLED", None)
    os.environ["ODOS_STORAGE_DIR"] = tempfile.mkdtemp(prefix="odos-graph-fixture-")
    from conftest import fake_pipeline, upload, wait_for
    from fastapi.testclient import TestClient
    from synthetic_domains import ROBOT_LEGAL, ROBOT_ONTOLOGY

    from odos.api import app

    with patch("odos.api.run_pipeline", side_effect=fake_pipeline(legal=ROBOT_LEGAL)), TestClient(app) as client:
        job = wait_for(client, upload(client).json()["id"])["id"]
        base = f"/api/jobs/{job}/ontology-mapping"
        view = client.post(f"{base}/ontology", data={"source": "industry"},
                           files={"file": ("industrial-robot.ontology.json", ROBOT_ONTOLOGY.read_bytes(), "application/json")}).json()
        rows = {r["definition"]["term"]: r for r in view["rows"]}

        def decide(term: str, **body) -> None:
            r = rows[term]
            client.post(f"{base}/decisions", json={"definitionId": r["definition"]["id"], "reviewer": "Fixture Reviewer",
                                                   "expectedRevision": r["revision"], **body}).raise_for_status()

        # a person approves one suggestion with its suggested relation, rejects another and marks one as having no term
        review = [t for t, r in rows.items() if r["lane"] == "review"]
        if review:
            top = rows[review[0]]["candidates"][0]
            decide(review[0], objectId=top["objectId"], action="accept", predicate=top["suggestedPredicate"])
        if len(review) > 1:
            top = rows[review[1]]["candidates"][0]
            decide(review[1], objectId=top["objectId"], action="reject", predicate=top["suggestedPredicate"])
        unmatched = [t for t, r in rows.items() if r["lane"] == "unmatched"]
        if unmatched:
            decide(unmatched[0], objectId=None, action="unmappable")
        view = client.get(base).json()
        ontology = client.get(f"{base}/ontology").json()
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps({"source": "backend/tests/ontology_mapping/write_graph_fixture.py", "view": view, "ontology": ontology},
                              ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    lanes: dict[str, int] = {}
    for r in view["rows"]:
        lanes[r["lane"]] = lanes.get(r["lane"], 0) + 1
    print(f"{OUT}: {len(view['rows'])} definitions {lanes}, {len(ontology['terms'])} ontology terms")


if __name__ == "__main__":
    main()
