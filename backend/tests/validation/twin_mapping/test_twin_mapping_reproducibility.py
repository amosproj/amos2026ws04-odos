"""Reproducibility of the mapping proposal and of the assistant's requests: the same inputs and configuration give the
same proposal, the same canonical request payloads and the same cache keys, whatever ran before, in which process, in
which thread, and in which order the inputs were listed. All data is fictional (the shared fixtures)."""

from __future__ import annotations

import copy
import hashlib
import json
import os
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor

import numpy as np
import pytest

from odos.validation.twin_mapping import generate, semantic
from odos.validation.twin_mapping.assist import Assistant, AssistSettings, DryRun
from .conftest import BACKEND, case

MODEL = "eu.anthropic.claude-sonnet-4-6"  # a priced model id: the dry run sends nothing
CASES = ["electrical-de", "gewaesser-en", "records-fr", "rack-it", "clinic-nl"]


class HashEmbedder:
    """Deterministic embedder of character trigrams: related spellings are close, and the cosine scale differs between
    the pools of different twins, which is what exposes a baseline cached under the wrong key."""

    spec = semantic.ModelSpec("fake", "fake/fake", "0" * 40, "0" * 64, "static", "none")

    def embed(self, texts):
        out = np.zeros((len(texts), 96), dtype="float32")
        for i, text in enumerate(texts):
            low = f"  {text.lower()}  "
            for k in range(len(low) - 2):
                out[i, int(hashlib.sha256(low[k:k + 3].encode()).hexdigest(), 16) % 96] += 1.0
            out[i] /= max(float(np.linalg.norm(out[i])), 1e-9)
        return out


def canonical(mapping: dict, proposal: dict) -> str:
    """The proposal as a person or a cache sees it: everything except timings."""
    p = copy.deepcopy(proposal)
    p.pop("timing", None)
    (p.get("assistant") or {}).pop("seconds", None)
    return json.dumps([mapping, p], sort_keys=True, ensure_ascii=False, default=str)


def run(name: str, sim: semantic.Similarity | None, *, rules=None, twin=None) -> tuple[str, list[str]]:
    r, t, schema, _ = case(name)
    helper = Assistant(DryRun(MODEL), AssistSettings(max_usd=15), None)
    mapping, proposal = generate(rules or r, twin or t, schema, similarity=sim, created="2026-12-11", assistant=helper)
    return canonical(mapping, proposal), [q["requestSha256"] for q in proposal["assistant"]["requests"]]


# ── the baseline is a function of its pool, not of what was scored before ──────────────────────────────────────────


def test_a_baseline_is_keyed_by_the_content_of_its_pool():
    pool_a, pool_b = ["height", "width", "depth", "volume"], ["colour", "price", "weight", "length"]
    used = semantic.Similarity(HashEmbedder())
    first = used.evidence("clear height", "height", pool_a)
    other = used.evidence("clear height", "height", pool_b)  # the same texts, another pool
    assert other == semantic.Similarity(HashEmbedder()).evidence("clear height", "height", pool_b)
    assert used.evidence("clear height", "height", pool_a) == first
    assert used.pool_id(pool_a) != used.pool_id(pool_b)
    assert used.pool_id(pool_a) == used.pool_id(list(reversed(pool_a)))  # a median ignores the order of its pool


@pytest.mark.parametrize("name", CASES)
def test_a_run_does_not_depend_on_earlier_runs_of_the_same_similarity(name):
    alone = run(name, semantic.Similarity(HashEmbedder()))
    shared = semantic.Similarity(HashEmbedder())
    for earlier in (n for n in CASES if n != name):
        run(earlier, shared)
    after = run(name, shared)
    assert after == alone
    assert run(name, shared) == alone  # and repeating it changes nothing


def test_the_order_of_runs_does_not_matter():
    expected = {n: run(n, semantic.Similarity(HashEmbedder())) for n in CASES}
    shared = semantic.Similarity(HashEmbedder())
    for n in reversed(CASES):
        assert run(n, shared) == expected[n]


# ── the same with the real pinned model (skipped where it is not installed) ────────────────────────────────────────


def potion() -> semantic.Embedder:
    try:
        return semantic.load("potion-multilingual-128M", os.environ.get(semantic.ENV_MODEL_DIR) or None)
    except semantic.ModelUnavailable as exc:
        pytest.skip(f"the pinned model is not installed: {exc}")


def test_the_pinned_model_gives_the_same_requests_whatever_ran_before():
    embedder = potion()
    names = ["", *CASES]
    expected = {n: run(n, semantic.Similarity(embedder)) for n in CASES}
    # Exercise multiple independent fixtures and distinct requests.
    # An exact request count is not part of reproducibility.
    request_hashes = [
        digest
        for _, hashes in expected.values()
        for digest in hashes
    ]
    datasets_exercised = sum(
        bool(hashes) for _, hashes in expected.values()
    )
    assert datasets_exercised >= 2, (
        "multiple fixtures must exercise assistant requests"
    )
    assert len(set(request_hashes)) >= 2, (
        "fixtures must produce distinct assistant requests"
    )
    shared = semantic.Similarity(embedder)
    for n in reversed(names[1:]):
        assert run(n, shared) == expected[n]
    for n in CASES:  # a second pass over the same, now fully warmed object
        assert run(n, shared) == expected[n]


# ── process state, threads, input order ───────────────────────────────────────────────────────────────────────────

CHILD = """
import json, sys
sys.path.insert(0, "tests/validation")  # the shared case helpers live in the `ruml` test package
from odos.validation.twin_mapping import generate
from odos.validation.twin_mapping.assist import Assistant, AssistSettings, DryRun
from tests.validation.twin_mapping.conftest import case
out = {}
for name in sys.argv[1:]:
    rules, twin, schema, _ = case(name)
    h = Assistant(DryRun("eu.anthropic.claude-sonnet-4-6"), AssistSettings(max_usd=15), None)
    m, p = generate(rules, twin, schema, created="2026-12-11", assistant=h)
    p["assistant"].pop("seconds", None)
    p.pop("timing", None)
    out[name] = [m, p]
print(json.dumps(out, sort_keys=True, default=str))
"""


def test_the_proposal_does_not_depend_on_the_hash_seed_of_the_process():
    digests = set()
    for seed in ("0", "1", "4242"):
        env = {**os.environ, "PYTHONHASHSEED": seed}
        done = subprocess.run([sys.executable, "-c", CHILD, "electrical-de", "fts1-twin03", "robot-twin02"], cwd=BACKEND,
                              env=env, capture_output=True, text=True, timeout=300, check=True)
        digests.add(hashlib.sha256(done.stdout.encode()).hexdigest())
    assert len(digests) == 1


def test_concurrent_requests_do_not_influence_each_other():
    embedder = HashEmbedder()  # one embedder is shared by all requests; every request has its own Similarity
    expected = {n: run(n, semantic.Similarity(embedder)) for n in CASES}
    with ThreadPoolExecutor(max_workers=6) as pool:
        results = list(pool.map(lambda n: (n, run(n, semantic.Similarity(embedder))), CASES * 3))
    assert all(got == expected[n] for n, got in results)


@pytest.mark.parametrize("name", ["electrical-de", "rack-it"])
def test_the_order_of_the_inputs_does_not_change_the_requests(name):
    rules, twin, _, _ = case(name)
    base = run(name, None)
    reordered_twin = list(reversed(twin))
    shuffled_rules = {**rules, "rules": list(reversed(rules["rules"]))}
    assert run(name, None, twin=reordered_twin)[1] == base[1]
    assert run(name, None, rules=shuffled_rules)[1] == base[1]


def test_generating_does_not_change_its_inputs():
    rules, twin, schema, _ = case("electrical-de")
    before = copy.deepcopy((rules, twin, schema))
    generate(rules, twin, schema, similarity=semantic.Similarity(HashEmbedder()),
             assistant=Assistant(DryRun(MODEL), AssistSettings(max_usd=15), None))
    assert (rules, twin, schema) == before
