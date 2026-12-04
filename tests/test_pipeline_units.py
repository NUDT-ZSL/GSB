import unittest

from edge_sampler.allocation import allocate_site, evaluate_desired, retained_estimate
from edge_sampler.hierarchy import build_hierarchy_and_arbitrate, find_parent_cycles
from edge_sampler.layering import build_cell_stats
from edge_sampler.registry import load_registry
from edge_sampler.reconcile import reconcile_cell
from edge_sampler.snapshots import build_snapshot, compare_snapshots

CONFIG = {
    "horizon_sec": 600,
    "recent_window_sec": 120,
    "event_types": ["MEASURE", "LINK_STATE", "LINK_QOS", "FAULT", "HEARTBEAT"],
    "layering": {
        "peak_cluster_sec": 60,
        "surge_critical": 4.0, "surge_high": 2.5, "surge_mid": 1.5,
        "error_critical": 0.20, "error_high": 0.08, "error_mid": 0.03,
        "default_stride": 8, "zero_window_stride": 32,
    },
    "allocation": {"stride_ladder": [1, 2, 3, 4, 5, 6, 8, 10, 12, 16, 24, 32, 64],
                   "budget_scale": 1.0},
    "arbitration": {"enabled": True},
    "reconcile": {"relative_tolerance": 0.1, "gate_basis": "expansion",
                  "legacy_uniform_stride": 10},
    "diagnosis": {"candidate_strides": [1, 2, 3, 4, 6, 8]},
}


def event(sid, etype, ts, error=False, eid=None):
    return {"event_id": eid or f"{sid}-{etype}-{ts}-{error}", "site_id": sid,
            "type": etype, "ts": ts, "error": error, "tier": 2}


class LayeringTests(unittest.TestCase):
    def test_zero_sample_not_baseline(self):
        events = [event("S01", "FAULT", t) for t in range(0, 400, 20)]
        sites = {"S01": {"site_id": "S01", "budget": 100,
                         "baseline_rates_per_min": {"FAULT": 5.0}}}
        cells, cell_events, unknown = build_cell_stats(events, sites, CONFIG)
        fault = next(c for c in cells if c["type"] == "FAULT")
        self.assertTrue(fault["zero_sample"])
        self.assertIsNone(fault["surge_ratio"])
        self.assertEqual(fault["window_count"], 0)
        verdict = evaluate_desired(fault, CONFIG["layering"])
        self.assertEqual(verdict["desired_stride"], 32)
        self.assertIn("ZERO_WINDOW_SAMPLE", [t["code"] for t in verdict["triggers"]])

    def test_burst_surge_and_error_trigger_fine_rate(self):
        events = [event("S01", "FAULT", t, error=(t >= 500)) for t in range(0, 500, 50)]
        events += [event("S01", "FAULT", 500 + i * 5, error=True) for i in range(12)]
        sites = {"S01": {"site_id": "S01", "budget": 100,
                         "baseline_rates_per_min": {"FAULT": 0.2}}}
        cells, _, _ = build_cell_stats(events, sites, CONFIG)
        fault = next(c for c in cells if c["type"] == "FAULT")
        self.assertFalse(fault["zero_sample"])
        self.assertGreaterEqual(fault["surge_ratio"], 4.0)
        self.assertGreaterEqual(fault["error_density"], 0.2)
        verdict = evaluate_desired(fault, CONFIG["layering"])
        self.assertEqual(verdict["desired_stride"], 1)
        codes = [t["code"] for t in verdict["triggers"]]
        self.assertTrue(any(c.startswith("SURGE_") for c in codes))
        self.assertIn("ERROR_DENSITY_CRITICAL", codes)


class AllocationTests(unittest.TestCase):
    def test_budget_protects_high_error_type(self):
        cells = [
            {"site_id": "S01", "type": "FAULT", "event_count": 20, "error_density": 0.5,
             "surge_ratio": 8.0, "zero_sample": False},
            {"site_id": "S01", "type": "HEARTBEAT", "event_count": 120, "error_density": 0.0,
             "surge_ratio": 1.0, "zero_sample": False},
        ]
        site = {"site_id": "S01", "budget": 30}
        result = allocate_site(site, cells, CONFIG)
        self.assertEqual(result["cells"]["FAULT"]["allocated_stride"], 1)
        self.assertGreaterEqual(result["cells"]["HEARTBEAT"]["allocated_stride"], 12)
        self.assertTrue(any(f["code"] == "E_BUDGET" and f["type"] == "HEARTBEAT"
                           for f in result["findings"]))
        self.assertTrue(result["feasible"])

    def test_hard_insufficient_budget(self):
        cells = [
            {"site_id": "S01", "type": t, "event_count": 100, "error_density": 0.0,
             "surge_ratio": 1.0, "zero_sample": False}
            for t in CONFIG["event_types"]
        ]
        site = {"site_id": "S01", "budget": 2, "budget_hard": True}
        result = allocate_site(site, cells, CONFIG)
        self.assertFalse(result["feasible"])
        self.assertTrue(any(f["kind"] == "BUDGET_HARD_INSUFFICIENT" for f in result["findings"]))

    def test_retained_estimate(self):
        self.assertEqual(retained_estimate(10, 3), 4)
        self.assertEqual(retained_estimate(9, 3), 3)
        self.assertEqual(retained_estimate(0, 3), 0)


class RegistryHierarchyTests(unittest.TestCase):
    def test_registry_conflicts_e_site(self):
        payload = {"sites": [
            {"site_id": "S01", "parent_id": None, "level": 0, "budget": 10},
            {"site_id": "S02", "parent_id": "S01", "level": 1, "budget": 10},
            {"site_id": "S02", "parent_id": "S01", "level": 1, "budget": 10},
            {"site_id": "S03", "parent_id": "S99", "level": 2, "budget": 10},
        ]}
        sites, findings = load_registry(payload)
        kinds = {(f["code"], f["kind"]) for f in findings}
        self.assertIn(("E_SITE", "DUPLICATE_SITE_ID"), kinds)
        self.assertIn(("E_SITE", "PARENT_MISSING"), kinds)
        self.assertNotIn("S99", sites)
        self.assertIsNone(sites["S03"]["parent_id"])

    def test_cycle_detection_and_arbitration(self):
        parent_map = {"S01": None, "S02": "S03", "S03": "S02"}
        cycles = find_parent_cycles(parent_map)
        self.assertEqual({frozenset(c) for c in cycles}, {frozenset({"S02", "S03"})})

    def test_downstream_inherits_upstream(self):
        sites = {
            "S01": {"site_id": "S01", "parent_id": None, "level": 0, "budget": 100},
            "S02": {"site_id": "S02", "parent_id": "S01", "level": 1, "budget": 100},
        }
        cells = [
            {"site_id": "S01", "type": "FAULT", "event_count": 20},
            {"site_id": "S02", "type": "FAULT", "event_count": 20},
        ]
        allocations = {
            "S01": {"budget_effective": 100, "hard_insufficient": False,
                    "cells": {"FAULT": {"desired_stride": 8, "allocated_stride": 8,
                                        "budget_downgraded": False, "error_density": 0.0}}},
            "S02": {"budget_effective": 100, "hard_insufficient": False,
                    "cells": {"FAULT": {"desired_stride": 1, "allocated_stride": 1,
                                        "budget_downgraded": True, "error_density": 0.5}}},
        }
        result = build_hierarchy_and_arbitrate(sites, allocations, cells, CONFIG)
        self.assertEqual(result["final_strides"]["S02|FAULT"], 8)
        self.assertEqual(len(result["arbitrations"]), 1)
        arb = result["arbitrations"][0]
        self.assertEqual(arb["direction"], "DOWNSTREAM_INHERITS_UPSTREAM")
        self.assertEqual(arb["inherited_from"], "S01")
        self.assertEqual(result["arb_findings"], [])


class ReconcileSnapshotTests(unittest.TestCase):
    def test_residual_closure_identity(self):
        events = [event("S01", "FAULT", i) for i in range(13)]
        cell = {"site_id": "S01", "type": "FAULT", "event_count": 13,
                "peak_cluster": {"events": []}}
        row = reconcile_cell(cell, events, 6, 0.1, gate_basis="expansion")
        self.assertEqual(row["reconstructed_total"], 13)
        self.assertEqual(row["corrected_deviation"], 0)
        self.assertEqual(row["kept_count"] + row["discarded_count"], 13)
        self.assertFalse(row["reconstructable"])  # 展开偏差 5/13 > 0.1

    def test_snapshot_compare_transition_and_e_ver(self):
        common = {"seed": 1, "config": CONFIG, "findings": [], "summary": {}}
        snap1 = build_snapshot(version=1, tag="a", cells=[
            {"site_id": "S01", "type": "FAULT", "final_stride": 1,
             "relative_deviation": 0.0, "reconstructable": True}], **common)
        snap2 = build_snapshot(version=2, tag="b", cells=[
            {"site_id": "S01", "type": "FAULT", "final_stride": 8,
             "relative_deviation": 0.4, "reconstructable": False}], **common)
        diff = compare_snapshots(snap1, snap2)
        self.assertEqual(diff["summary"]["reconstructable_to_unreconstructable"], 1)
        self.assertIsNone(diff["e_ver"])

        snap_same = build_snapshot(version=2, tag="c", cells=[
            {"site_id": "S01", "type": "FAULT", "final_stride": 4,
             "relative_deviation": 0.2, "reconstructable": False}], **common)
        ever = compare_snapshots(snap2, snap_same)
        self.assertIsNotNone(ever["e_ver"])
        self.assertEqual(ever["e_ver"]["code"], "E_VER")


if __name__ == "__main__":
    unittest.main()
