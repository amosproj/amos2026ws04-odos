"""Independent twin -> Rule JSON 3.0 oracle objects for the fictional FTS-1 twin
(dev-fixtures/validation-test-suite/03-fictional-technical-equipment/twin.json). Test code only.

Written by hand from that fixture's ontology.json and the FTS-1 fact declarations, WITHOUT using
odos.validation.ruml.binding or the binding file, so that a binding error cannot hide in the comparison. Readings that are interpretations (shared with the binding file, but coded
separately here) are marked INTERPRETATION.

Oracle object format (tests/rule_json_v3/oracle.py): {"entity", "facts": {"entity.prop": value}, "evidence": {id: state}}.
A missing fact is omitted (unknown). A relation is an object (or False when known to be absent).

Two readings of the closing time t_C of a self-closing leaf (FTS-1 8.1.2 / 9.2.1 record one t_C per test run):
* `Builder(twin)` (phase 2): the leaf has one t_C only when every run gives the same value, otherwise it is unknown;
* `Builder(twin, series=True)` (phase 3): a requirement on t_C must hold for every run. `status` evaluates the oracle
  once per run (one object per measurement, every combination when several leaves are involved) and takes the status
  of the least satisfied requirement: the Kleene AND over the measurements is their minimum, and with the series only
  in the requirement the status is a monotone function of the requirement's truth value."""

from __future__ import annotations

from decimal import Decimal

ENTITY = {"ModelStair": "stair", "ModelLadder": "stair_ladder", "MaintenancePlatform": "access_component",
          "PlatformEdge": "edge", "Guardrail": "guard", "GuardrailPassage": "passage", "SelfClosingLeaf": "gate",
          "MonitoredSlidingLock": "sliding_lock", "StairStep": "step", "LadderRung": "step", "DamageRecord": "damage",
          "ClosingTestRun": "repetition"}
PURPOSE = {"maintenance_access": "Wartungszugang", "escape_route": "Fluchtweg", "other_access": "sonstiger Zugang"}
CATEGORY = {"permanent_access": "dauerhafter Zugang", "temporary_transport": "temporärer Transport"}
DAMAGE = {"access_blocking": "zugangssperrend", "restricted_use": "nutzungseingeschränkt", "minor": "geringfügig"}


def _num(v):
    return isinstance(v, (int, Decimal)) and not isinstance(v, bool)


# requirement statuses from least to most satisfied (one rule has statuses of one family only)
SATISFACTION = ("NON_COMPLIANT", "RECOMMENDATION_NOT_MET", "REVIEW", "UNKNOWN", "COMPLIANT", "RECOMMENDATION_MET")


class Builder:
    def __init__(self, twin: list[dict], *, series: bool = False):
        self.by = {o["@id"]: o for o in twin}
        self.series = series
        self.choice: dict[str, object] = {}  # leaf id -> the run (closing time) this object is built for

    def _leaves(self, o: dict) -> list[str]:
        if o.get("@type") == "SelfClosingLeaf":
            return [o["@id"]]
        if o.get("@type") == "GuardrailPassage" and self.ref(o.get("self_closing_leaf")):
            return [o["self_closing_leaf"]]
        return []

    def variants(self, o: dict) -> list[dict]:
        """One oracle object per measurement (per combination of measurements of the leaves the object reaches)."""
        if not self.series:
            return [self.obj(o)]
        combos: list[dict] = [{}]
        for leaf in self._leaves(o):
            runs = self.by[leaf].get("test_runs")
            times = [(self.ref(r) or {}).get("closing_time_s") for r in runs] if isinstance(runs, list) else [None]
            combos = [{**c, leaf: t} for c in combos for t in (times or [None])]
        out = []
        for c in combos:
            self.choice = c
            try:
                out.append(self.obj(o))
            finally:
                self.choice = {}
        return out

    def status(self, evaluate, o: dict) -> str:
        """The oracle status of `o`: `evaluate(oracle object) -> status`, combined over the measurements."""
        statuses = {evaluate(v) for v in self.variants(o)}
        if len(statuses) == 1:
            return statuses.pop()
        assert statuses <= set(SATISFACTION), statuses  # applicability does not depend on a measurement
        return min(statuses, key=SATISFACTION.index)

    def ref(self, v):
        return self.by.get(v) if isinstance(v, str) else None

    def obj(self, o: dict) -> dict:
        entity = ENTITY.get(o.get("@type"))
        facts: dict = {}
        evidence: dict = {}
        t = o.get("@type")
        if t in ("ModelStair", "ModelLadder", "MaintenancePlatform"):
            self._component(o, facts, evidence)
        if t == "ModelStair":
            self._q(facts, "stair.clear_width", o.get("clear_width_mm"), "mm")
            self._q(facts, "stair.pitch_angle", o.get("pitch_angle_deg"), "deg")
            if isinstance(o.get("single_person_marking"), bool):
                facts["stair.single_person_access"] = o["single_person_marking"]
            if isinstance(o.get("documented_access_control"), bool):
                evidence["dokumentierte_zutrittskontrolle"] = o["documented_access_control"]
            if isinstance(o.get("steps"), list):
                facts["stair.steps"] = [self._step(self.ref(s)) for s in o["steps"]]
        if t == "ModelLadder":
            self._q(facts, "stair_ladder.pitch_angle", o.get("pitch_angle_deg"), "deg")
            if isinstance(o.get("rungs"), list):
                facts["stair_ladder.steps"] = [self._step(self.ref(s)) for s in o["rungs"]]
            # INTERPRETATION: an omitted access release means there is none; a field omitted from a release is not
            # recorded (open world: unknown), not "not stated"
            rel = self.ref(o.get("release"))
            evidence["zugangsfreigabe"] = {"present": True, "states": [s for s, k in (("verantwortliche Person", "released_by"),
                                                                                    ("Datum", "release_date")) if rel.get(k)],
                                           "partial": True} if rel else False
        if t == "PlatformEdge":
            self._edge(o, facts, evidence)
        if t == "Guardrail":
            self._guard(o, facts, evidence)
        if t == "GuardrailPassage":
            self._passage(o, facts, evidence)
        if t == "SelfClosingLeaf":
            self._gate(o, facts)
        if t == "MonitoredSlidingLock":
            self._lock(o, evidence)
        return {"entity": entity, "facts": facts, "evidence": evidence}

    # access component facts; INTERPRETATION: edges, guardrails and passages take them from their platform
    def _component(self, o, facts, evidence):
        cls = self.ref(o.get("classification")) or {}
        proven = bool(cls.get("evidence_id"))  # FTS-1 1.1 / 1.3: an unproven classification leaves applicability open
        if proven and cls.get("purpose") in PURPOSE:
            facts["access_component.purpose"] = PURPOSE[cls["purpose"]]
            facts["access_component.escape_route"] = cls["purpose"] == "escape_route"  # INTERPRETATION (closed enum)
        if proven and cls.get("drive") in ("powered", "non_powered"):
            facts["access_component.powered"] = cls["drive"] == "powered"
        if proven and cls.get("model_category") in CATEGORY:
            facts["access_component.model_category"] = CATEGORY[cls["model_category"]]
        if cls.get("use_class") in ("T1", "T2", "T3"):
            facts["access_component.usage_class"] = cls["use_class"]
        da = self.ref(o.get("damage_assessment"))
        if da is not None and isinstance(da.get("damages"), list):
            items = []
            for d in (self.ref(x) or {} for x in da["damages"]):
                f = {}
                if isinstance(d.get("is_open"), bool):
                    f["damage.open"] = d["is_open"]
                if d.get("status") in DAMAGE:
                    f["damage.status"] = DAMAGE[d["status"]]
                items.append({"entity": "damage", "facts": f})
            facts["access_component.damages"] = items
        proof = self.ref(o.get("surface_proof"))
        if proof is not None and proof.get("proof_kind") in ("object_specific_test", "textual_statement_only"):
            stated = [s for s, k in (("Kennung", "identifier"), ("Datum", "proof_date")) if proof.get(k)]
            evidence["nachweis_oberflaecheneignung_objektspezi"] = {
                "present": proof["proof_kind"] == "object_specific_test", "states": stated, "partial": True}
        if o.get("maintenance_marking") in ("high_contrast_text", "colour_code_only"):
            evidence["kontrastreiche_textmarkierung_wartungske"] = o["maintenance_marking"] == "high_contrast_text"

    def _platform_of(self, o):
        t = o.get("@type")
        if t == "PlatformEdge":
            return self.ref(o.get("platform"))
        if t == "Guardrail":
            edge = self.ref(o.get("edge"))
            return self._platform_of(edge) if edge else None
        if t == "GuardrailPassage":
            g = self.ref(o.get("guardrail"))
            return self._platform_of(g) if g else None
        return None

    def _edge(self, o, facts, evidence):
        platform = self._platform_of(o)
        if platform is not None:
            self._component(platform, facts, evidence)
            self._q(facts, "edge.platform_height", platform.get("height_above_datum_mm"), "mm")
        if o.get("boundary") == "open":
            facts["edge.closed_wall"] = False
        elif o.get("boundary") == "closed_wall_full" and o.get("wall_evidence_id"):  # 7.1.2: proven for this edge
            facts["edge.closed_wall"] = True
        if isinstance(o.get("guardrails"), list):
            facts["edge.guard_assigned"] = len(o["guardrails"]) > 0

    def _guard(self, o, facts, evidence):
        platform = self._platform_of(o)
        if platform is not None:
            self._component(platform, facts, evidence)
        edge = self.ref(o.get("edge"))
        if edge is not None:
            facts["guard.edge"] = self.obj(edge)
        platform_of_edge = self.ref(edge.get("platform")) if edge else None
        if platform_of_edge is not None:
            self._q(facts, "guard.platform_height", platform_of_edge.get("height_above_datum_mm"), "mm")
        top, base = o.get("top_elevation_mm"), o.get("standing_surface_elevation_mm")
        if _num(top) and _num(base):
            facts["guard.height"] = {"value": top - base, "unit": "mm"}

    def _passage(self, o, facts, evidence):
        platform = self._platform_of(o)
        if platform is not None:
            self._component(platform, facts, evidence)
        g = self.ref(o.get("guardrail"))
        if g is not None:
            facts["passage.guard"] = self.obj(g)
        # INTERPRETATION (fixture README: an omitted optional property means the thing is not there):
        # an omitted leaf / lock / barrier pair is known to be absent.
        leaf, lock, pair = self.ref(o.get("self_closing_leaf")), self.ref(o.get("sliding_lock")), self.ref(o.get("barrier_pair"))
        facts["passage.gate"] = self.obj(leaf) if leaf else False
        facts["passage.sliding_lock"] = self.obj(lock) if lock else False
        facts["passage.double_barrier"] = pair is not None
        if isinstance(o.get("serves_material_transfer"), bool):
            facts["passage.material_transfer"] = o["serves_material_transfer"]
        if isinstance(o.get("serves_personnel"), bool):
            facts["passage.person_passage"] = o["serves_personnel"]
        proof = self.ref(pair.get("interlock_proof")) if pair else None
        if proof is not None:
            ok = proof.get("interlock_kind") == "pair_specific_test" and proof.get("proves_pair") == pair["@id"]
            # INTERPRETATION: a proof that names no pair is an incomplete record (whether it states the pair is unknown)
            evidence["nachweis_gegenseitigen_sperrung"] = {"present": True, "states": ["betreffendes Sperrenpaar"] if ok else [],
                                                           "partial": "proves_pair" not in proof}

    def _gate(self, o, facts):
        runs = [self.ref(r) or {} for r in o.get("test_runs", [])] if isinstance(o.get("test_runs"), list) else None
        if runs is not None:
            items = []
            for r in runs:
                f = {}
                self._q(f, "repetition.closing_time", r.get("closing_time_s"), "s")
                items.append({"entity": "repetition", "facts": f})
            facts["gate.test_repetitions"] = items
            times = [r.get("closing_time_s") for r in runs]
            if self.series:  # this object is built for one measurement (None: no runs, or a run without a value)
                t = self.choice.get(o["@id"])
                if _num(t):
                    facts["gate.closing_time"] = {"value": t, "unit": "s"}
                return
            # INTERPRETATION: the leaf has one closing time t_C only when every recorded run gives the same value
            if times and all(_num(t) for t in times) and len(set(times)) == 1:
                facts["gate.closing_time"] = {"value": times[0], "unit": "s"}

    def _lock(self, o, evidence):
        for key, ev in (("locking_state_documented", "dokumentierter_verriegelungszustand"),
                        ("function_test_documented", "dokumentierter_funktionstest")):
            if isinstance(o.get(key), bool):
                evidence[ev] = o[key]

    def _step(self, s):
        f = {}
        if s is not None:
            self._q(f, "step.riser_height", s.get("rise_mm"), "mm")
            self._q(f, "step.tread_depth", s.get("tread_mm"), "mm")
        return {"entity": "step", "facts": f}

    @staticmethod
    def _q(facts, name, v, unit):
        if _num(v):
            facts[name] = {"value": v, "unit": unit}
