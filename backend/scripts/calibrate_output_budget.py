"""Calibrate the answer-size estimate of `odos.llm.chunking.output_budget` on stored Rule JSON 3.0 runs (offline, no requests).

Reads every `rule_extraction_report.json` below the given folders, takes each first extraction answer that ended normally
(`stopReason` end_turn) and whose owned target text can be identified (a run with an execution plan: the part's
planned roots without its excluded subtrees; an earlier run: a single provision's target ID, or a group of selected
provisions from the run's recorded selection), and compares the actual output tokens with the estimate.

    PYTHONPATH=src .venv/bin/python scripts/calibrate_output_budget.py <folder with stored runs> [--json out.json]

Identical answers (replays and copies of one run) are counted once. Prints, per document type, how often and by how
much the current constants underestimate an answer (`coverage`: the share of answers within their estimate) and a
least-squares fit of the features for review; it changes nothing and promises nothing for other documents."""

from __future__ import annotations

import argparse
import json
import statistics
from pathlib import Path

from odos.llm.chunking import output_budget
from odos.llm.chunking.scope import _walk


def _subtrees(structure: list, roots: set[str], exclude: set[str] | frozenset[str] = frozenset()) -> list[dict]:
    """The first occurrence of each root's subtree (the target comes before the context in a stored input document),
    without the excluded subtrees."""
    found: dict[str, dict] = {}
    for node in _walk(structure or []):
        if isinstance(node, dict) and node.get("id") in roots and node["id"] not in found:
            found[node["id"]] = node
    if len(found) != len(roots):
        return []

    def prune(node: dict) -> dict:
        return {**node, "children": [prune(c) for c in node.get("children") or [] if c.get("id") not in exclude]}
    return [prune(n) for n in found.values()]


def samples(folders: list[Path]) -> list[dict]:
    out, seen = [], set()
    for folder in folders:
        for path in sorted(folder.rglob("rule_extraction_report.json")):
            try:
                report = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                continue
            if report.get("ruleJsonVersion") != "3.0":
                continue
            groups: dict[int, list[str]] = {}
            for article in (report.get("selection") or {}).get("sampleArticles") or []:
                if isinstance(article, dict) and isinstance(article.get("group"), int):
                    groups.setdefault(article["group"], []).append(article["id"])
            grouped = [c for c in report.get("chunks", []) if c.get("kind") in ("selected_provisions", "random_sample")]
            for chunk in report.get("chunks", []):
                part = chunk.get("report") or {}
                rounds = part.get("rounds") or []
                if not rounds or rounds[0].get("mode") != "initial" or rounds[0].get("stopReason") != "end_turn":
                    continue
                exclude: list[str] = []
                if isinstance(chunk.get("plan"), dict):
                    roots, exclude = chunk["plan"].get("roots") or [], chunk["plan"].get("exclude") or []
                elif chunk.get("kind") == "provision":
                    roots = [chunk["targetId"]]
                elif chunk in grouped and len(groups) == len(grouped):
                    roots = groups.get(grouped.index(chunk) + 1) or []
                else:
                    continue  # the owned text of this target cannot be identified from the report
                document = part.get("inputDocument") or {}
                nodes = _subtrees(document.get("structure") or [], set(roots), set(exclude))
                if not nodes:
                    continue
                actual = int(rounds[0].get("outputTokens") or 0)
                key = (report.get("documentId"), tuple(roots), actual, (rounds[0].get("rawResponse") or "")[:120])
                if key in seen or actual <= 0:
                    continue
                seen.add(key)
                estimate = output_budget.estimate(nodes)
                out.append({"document": report.get("documentId"), "documentType": document.get("documentType") or "unknown",
                            "roots": roots, "actual": actual, **estimate.to_json()})
    return out


def quantile(values: list[float], q: float) -> float:
    values = sorted(values)
    return values[min(len(values) - 1, int(q * len(values)))]


def summary(rows: list[dict]) -> dict:
    ratios = [r["actual"] / r["tokens"] for r in rows]
    return {"n": len(rows), "median": round(statistics.median(ratios), 3), "p90": round(quantile(ratios, 0.9), 3),
            "p95": round(quantile(ratios, 0.95), 3), "max": round(max(ratios), 3),
            "underestimated": sum(x > 1 for x in ratios), "above2x": sum(x > 2 for x in ratios),
            "coverage": round(sum(x <= 1 for x in ratios) / len(ratios), 3),
            "medianAbsoluteErrorTokens": round(statistics.median(abs(r["actual"] - r["tokens"]) for r in rows)),
            "largestActual": max(r["actual"] for r in rows)}


def fit(rows: list[dict]) -> dict:
    """Ordinary least squares of actual tokens on [1, characters, units] (for review only: a mean, not an envelope)."""
    import numpy as np
    x = np.array([[1, r["characters"], r["units"]] for r in rows], dtype=float)
    y = np.array([r["actual"] for r in rows], dtype=float)
    coefficients, *_ = np.linalg.lstsq(x, y, rcond=None)
    return dict(zip(("base", "perCharacter", "perUnit"), (round(float(c), 3) for c in coefficients)))


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("folders", nargs="+", type=Path)
    parser.add_argument("--json", type=Path)
    args = parser.parse_args()
    rows = samples(args.folders)
    if not rows:
        raise SystemExit("no usable answers found")
    by_type: dict[str, list[dict]] = {}
    for r in rows:
        by_type.setdefault(r["documentType"], []).append(r)
    result = {"constants": {"BASE": output_budget.BASE, "CHAR": output_budget.CHAR, "UNIT": output_budget.UNIT},
              "all": summary(rows), "byDocumentType": {t: summary(v) for t, v in sorted(by_type.items())},
              "documents": sorted({r["document"] for r in rows}), "leastSquares": fit(rows)}
    print(json.dumps(result, indent=2, ensure_ascii=False))
    if args.json:
        args.json.write_text(json.dumps({**result, "samples": rows}, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
