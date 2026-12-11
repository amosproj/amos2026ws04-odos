"""Measure definition-to-ontology candidate quality against manually curated expected mappings.

    python scripts/evaluate_ontology_mapping.py --definitions definitions.json --ontology ontology.json --gold gold.json [--json]

`gold.json` has `expected: {term: [ontology local ids]}` (a local id is the part of the term id after the namespace, e.g.
`Stairwell` or `Storey/floor_elevation_m`); a definition whose term is not listed is expected to stay unmapped.
Both the staged matcher (`odos.ontology_mapping.matching`) and the earlier frontend name matcher (ported here as the
baseline) are measured:

- precision@1: the top candidate is an expected element, among definitions that received a candidate;
- recall@1 / recall@5: an expected element is the top candidate / among the candidates, among definitions with an
  expected mapping;
- coverage: definitions that received any candidate;
- false suggestions: definitions without an expected mapping that received a candidate.

No network, no model call.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from odos.ontology_mapping.evaluation import evaluate


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--definitions", required=True, type=Path)
    parser.add_argument("--ontology", required=True, type=Path)
    parser.add_argument("--gold", required=True, type=Path)
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)
    result = evaluate(json.loads(args.definitions.read_text(encoding="utf-8")), args.ontology.read_bytes(),
                      json.loads(args.gold.read_text(encoding="utf-8")), args.ontology.name)
    if args.json:
        print(json.dumps(result, ensure_ascii=False, indent=2))
    else:
        for name in ("baseline", "staged"):
            r = result[name]
            print(f"{name:9} P@1={r['precisionAt1']} R@1={r['recallAt1']} R@5={r['recallAt5']} coverage={r['coverage']} "
                  f"false={r['falseSuggestions']} missed={r['missedTerms']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
