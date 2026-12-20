"""Run python benchmark.py from this folder."""

import csv, json, sys
from pathlib import Path
from decimal import Decimal

if not __debug__:
    raise RuntimeError("Run without -O to enable result verification.")
base = Path(__file__).resolve().parent
path = (
    Path(sys.argv[1])
    if len(sys.argv) > 1
    else base.parents[2]
    / "dev-fixtures/validation-test-suite/01-school-building/twin.json"
)
objects = json.loads(path.read_text(encoding="utf8"), parse_float=Decimal)
nodes = {n["@id"]: n for n in objects}
assert len(nodes) == len(objects)
rooms = {"Classroom", "StaffRoom", "SpecialtyRoom", "AdministrationRoom"}
sections = {
    ref
    for n in objects
    if n["@type"] == "Corridor" and n["necessary_corridor"]
    for ref in n["smoke_sections"]
}


def dfs():
    seen, rows = set(), []
    stack = ["SchoolBuilding/school-1"]
    while stack:
        key = stack.pop()
        if key in seen:
            continue
        seen.add(key)
        n = nodes[key]
        kind = n["@type"]
        children = [
            v
            for k, x in n.items()
            if not k.startswith("@")
            for v in (x if isinstance(x, list) else [x])
            if isinstance(v, str) and v in nodes
        ]
        stack.extend(reversed(children))
        if kind in rooms:
            rule, field, condition = "R1", "clear_height_m", ">= 2.40 m"
            test = lambda x: x >= Decimal("2.40")
        elif kind == "Handrail":
            rule, field, condition = "R2", "fixed", "true"
            test = lambda x: x is True
        elif kind == "SmokeSection" and key in sections:
            rule, field, condition = "R3", "section_length_m", "<= 30 m"
            test = lambda x: x <= 30
        else:
            continue
        value = n.get(field)
        result = "Missing" if value is None else ("Pass" if test(value) else "Fail")
        rows.append([len(seen), key, rule, field, value, condition, result])
        if kind == "Handrail":
            grip = n.get("grip_secure")
            status = "Missing" if grip is None else ("Pass" if grip is True else "Fail")
            rows.append([len(seen), key, "R4", "grip_secure", grip, "true", status])
    return rows, len(seen)


import pyshacl, rdflib, statistics, time, platform
from rdflib import Graph, Namespace, RDF, SH, Literal, BNode

ex = Namespace("https://example.org/school/")
data = Graph()
for key, n in nodes.items():
    data.add((ex[key], RDF.type, ex[n["@type"]]))
    for k, x in n.items():
        if k.startswith("@"):
            continue
        for v in (x if isinstance(x, list) else [x]):
            data.add((ex[key], ex[k], ex[v] if v in nodes else Literal(v)))
# All smoke sections in this fixture belong to necessary corridors.
assert sections == {k for k, n in nodes.items() if n["@type"] == "SmokeSection"}
rules = {
    "R1": (rooms, "clear_height_m", SH.minInclusive, Decimal("2.40")),
    "R2": ({"Handrail"}, "fixed", SH.hasValue, True),
    "R3": ({"SmokeSection"}, "section_length_m", SH.maxInclusive, 30),
    "R4": ({"Handrail"}, "grip_secure", SH.hasValue, True),
}
shapes = {}
targets = set()
for r, (classes, prop, op, value) in rules.items():
    g = Graph()
    g.add((ex[r], RDF.type, SH.NodeShape))
    for c in classes:
        g.add((ex[r], SH.targetClass, ex[c]))
        targets.update((r, str(x)[len(ex) :]) for x in data.subjects(RDF.type, ex[c]))
    b = BNode()
    g.add((ex[r], SH.property, b))
    g.add((b, SH.path, ex[prop]))
    g.add((b, SH.minCount, Literal(1)))
    g.add((b, op, Literal(value)))
    shapes[r] = g


def shacl():
    return {
        r: pyshacl.validate(
            data_graph=data,
            shacl_graph=g,
            inference="none",
            abort_on_first=False,
            meta_shacl=False,
        )
        for r, g in shapes.items()
    }


with open(base / "school_results.csv", encoding="utf8") as f:
    expected = {(x["Rule"], x["Node"]): x["Result"] for x in csv.DictReader(f)}
assert targets == set(expected) and len(targets) == 82


def verify(d, s):
    rows, count = d
    assert count == len(nodes) == 458 and len(rows) == 82
    assert {(x[2], x[1]): x[-1] for x in rows} == expected
    failed = set()
    for r, (ok, report, _) in s.items():
        assert not ok
        failed.update(
            (r, str(x)[len(ex) :]) for x in report.objects(None, SH.focusNode)
        )
    assert (
        failed == {k for k, v in expected.items() if v == "Fail"} and len(failed) == 8
    )


print(
    "Python, pySHACL, RDFLib, triples:",
    platform.python_version(),
    pyshacl.__version__,
    rdflib.__version__,
    len(data),
)
for _ in range(5):
    verify(dfs(), shacl())
times = []
for i in range(100):
    elapsed, results = {}, {}
    for fn in ([dfs, shacl] if i % 2 == 0 else [shacl, dfs]):
        start = time.perf_counter_ns()
        output = fn()
        elapsed[fn] = (time.perf_counter_ns() - start) / 1e6
        results[fn] = output
        del output
    verify(results[dfs], results[shacl])
    times.append((i + 1, elapsed[dfs], elapsed[shacl]))
(base / "output").mkdir(exist_ok=True)
with open(base / "output/timings.csv", "w", newline="") as f:
    w = csv.writer(f)
    w.writerow(["run", "dfs_ms", "pyshacl_ms"])
    w.writerows(times)
print("Verified 100 paired runs: 458 nodes, 74 passes, 8 failures per method per run.")
print("Method             Mean     Median    Min      Max (ms)")
for label, col in zip(["Python DFS", "pySHACL"], list(zip(*times))[1:]):
    print(
        f"{label:16} {statistics.mean(col):8.4f} {statistics.median(col):8.4f} {min(col):8.4f} {max(col):8.4f}"
    )
print("Raw timings:", base / "output/timings.csv")
