"""验收测试：确定性复现、估算/调度不变量、构造裁决样本、聚合空标记、
独立核算一致性与 SQLite 中断续算逐轮一致。

运行：python3 -m unittest discover -s tests -v  或  pytest -q
"""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from ocean_fl import config as C
from ocean_fl.acceptance import run_acceptance_checks
from ocean_fl.adjudication import rule_update
from ocean_fl.aggregation import weighted_aggregate
from ocean_fl.estimation import estimate_report
from ocean_fl.model import ReportEvent, StationProfile
from ocean_fl.persistence import connect, load_settled_rounds
from ocean_fl.pipeline import run_pipeline
from ocean_fl.scenario import build_scenario, load_event_stream, serialize_event_stream, write_event_stream
from ocean_fl.verification import independent_weighted_aggregate


def profile(rate: float = 1000.0, latency: float = 5.0,
             ws: float = 0.0, we: float = 100.0, prior: float = 0.9) -> StationProfile:
    return StationProfile(
        station_id="BUOY-T", tier="remote", tier_label="测试站",
        link_rate_bps=rate, avg_latency_s=latency,
        window_start_offset_s=ws, window_end_offset_s=we,
        prior_inclusion_ratio=prior, distance_km=300.0,
    )


def event(**kw) -> ReportEvent:
    defaults = dict(
        round_idx=0, station_id="BUOY-T", event_start_s=90.0,
        event_complete_s=100.0, size_bytes=10_000, lost=False,
        payload_valid=True, sample_weight=100, vector=[1.0, 2.0, 3.0],
        outcome_kind="normal",
    )
    if "complete" in kw:
        defaults["event_complete_s"] = kw.pop("complete")
    if "start" in kw:
        defaults["event_start_s"] = kw.pop("start")
    if "size" in kw:
        defaults["size_bytes"] = kw.pop("size")
    defaults.update(kw)
    return ReportEvent(**defaults)


class TestDeterministicGenerator(unittest.TestCase):
    def test_same_seed_byte_identical_stream(self):
        a = build_scenario(C.SEED)
        b = build_scenario(C.SEED)
        self.assertEqual(serialize_event_stream(a.events), serialize_event_stream(b.events))
        self.assertEqual(len(a.stations), C.N_STATIONS)
        self.assertEqual(len(a.rounds), C.N_ROUNDS)
        self.assertEqual(len(a.events), sum(len(r.candidates) for r in a.rounds))
        with tempfile.TemporaryDirectory(prefix="ofl_stream_") as tmp:
            stream_path = Path(tmp) / "event_stream.jsonl"
            write_event_stream(stream_path, a.events)
            reloaded = load_event_stream(stream_path)
            self.assertEqual(
                serialize_event_stream(reloaded), serialize_event_stream(a.events)
            )

    def test_different_seed_changes_stream(self):
        a = serialize_event_stream(build_scenario(C.SEED).events)
        b = serialize_event_stream(build_scenario(C.SEED + 1).events)
        self.assertNotEqual(a, b)


class TestEstimation(unittest.TestCase):
    def test_eta_formula_and_feasible(self):
        est = estimate_report(0, profile(), 50_000)
        self.assertTrue(est.feasible)
        self.assertAlmostEqual(est.transfer_seconds, 55.0, places=6)
        self.assertEqual(est.earliest_complete_s, 55.0)
        self.assertEqual(est.budget_occupy_bytes, 50_000)

    def test_infeasible_reasons_no_completion_promise(self):
        est = estimate_report(0, profile(), 200_000)
        self.assertFalse(est.feasible)
        self.assertIn("size_exceeds_window_capacity", est.infeasible_reasons)
        self.assertIn("eta_beyond_online_window", est.infeasible_reasons)


class TestAdjudicationConstructed(unittest.TestCase):
    def ruling(self, **kw):
        params = dict(
            station_id="BUOY-T", event=event(), selected=True, plan_reason=None,
            hist_ratio=0.9,
        )
        params.update(kw)
        return rule_update(**params)

    def test_on_time_included(self):
        ruling = self.ruling(event=event(complete=1200.0))
        self.assertTrue(ruling.included)
        self.assertEqual(ruling.disposition, C.DISP_ON_TIME)

    def test_small_lateness_good_history_admitted(self):
        ruling = self.ruling(event=event(complete=1260.0), hist_ratio=0.9)
        self.assertTrue(ruling.included)
        self.assertEqual(ruling.disposition, C.DISP_ADMITTED_LATE)
        self.assertTrue(ruling.admitted_by_tolerance)

    def test_small_lateness_low_history_rejected(self):
        ruling = self.ruling(event=event(complete=1260.0), hist_ratio=0.3)
        self.assertFalse(ruling.included)
        self.assertEqual(ruling.attribution_code, C.DISP_LATE_BEYOND)

    def test_large_lateness_beyond_grace(self):
        ruling = self.ruling(event=event(complete=1450.0), hist_ratio=0.9)
        self.assertEqual(ruling.attribution_code, C.DISP_LATE_BEYOND)

    def test_after_final_cutoff_settled(self):
        ruling = self.ruling(event=event(complete=1560.0), hist_ratio=0.9)
        self.assertEqual(ruling.attribution_code, C.DISP_WINDOW_SETTLED)

    def test_lost_and_missing_payload(self):
        self.assertEqual(
            self.ruling(event=event(lost=True, complete=300.0)).attribution_code,
            C.DISP_PAYLOAD_MISSING,
        )
        self.assertEqual(
            self.ruling(event=event(payload_valid=False, size=0)).attribution_code,
            C.DISP_PAYLOAD_MISSING,
        )

    def test_budget_rejected_gate(self):
        ruling = self.ruling(
            event=event(complete=50.0), selected=False,
            plan_reason=C.PLAN_REASON_BUDGET,
        )
        self.assertEqual(ruling.attribution_code, C.DISP_BUDGET_REJECTED)

    def test_infeasible_plan_exclusion_maps_to_window_settled(self):
        ruling = self.ruling(
            event=event(complete=50.0), selected=False,
            plan_reason=C.PLAN_REASON_INFEASIBLE,
        )
        self.assertEqual(ruling.attribution_code, C.DISP_WINDOW_SETTLED)


class TestAggregationKernel(unittest.TestCase):
    def test_weighted_average_matches_independent(self):
        updates = [("A", [1.0, 0.0], 3), ("B", [0.0, 2.0], 1)]
        kernel = weighted_aggregate(0, "final", updates)
        baseline = independent_weighted_aggregate(updates)
        self.assertIsNotNone(kernel.vector)
        for got, expected in zip(kernel.vector, [0.75, 0.5]):
            self.assertAlmostEqual(got, expected, places=12)
        for k, b in zip(kernel.vector, baseline["vector"]):
            self.assertAlmostEqual(k, b, places=12)

    def test_zero_weight_and_empty_marked_not_zero_vector(self):
        zero_w = weighted_aggregate(0, "final", [("A", [1.0, 1.0], 0)])
        self.assertTrue(zero_w.empty)
        self.assertIsNone(zero_w.vector)
        self.assertEqual(zero_w.empty_reason, "zero_total_weight")
        empty = weighted_aggregate(0, "close", [])
        self.assertTrue(empty.empty)
        self.assertIsNone(empty.vector)
        self.assertEqual(empty.empty_reason, "no_effective_updates")


class TestEndToEndAndResume(unittest.TestCase):
    def test_full_run_conservation_verification_and_resume(self):
        report = run_acceptance_checks(write_report=False)
        self.assertTrue(
            report["all_passed"],
            msg="\n".join(f"{c['name']}: {c['detail']}" for c in report["checks"] if not c["ok"]),
        )

    def test_resume_records_match_uninterrupted(self):
        scenario = build_scenario(C.SEED)
        with tempfile.TemporaryDirectory(prefix="ofl_test_") as tmp:
            tmp_path = Path(tmp)
            full = run_pipeline(scenario, tmp_path / "full.db", tmp_path / "full_out")
            interrupted = run_pipeline(
                scenario, tmp_path / "resume.db", tmp_path / "resume_out",
                stop_after=5, export=False,
            )
            self.assertFalse(interrupted.complete)
            self.assertEqual(interrupted.stopped_after, 5)
            conn = connect(tmp_path / "resume.db")
            self.assertEqual(load_settled_rounds(conn), list(range(5)))
            conn.close()

            resumed = run_pipeline(
                scenario, tmp_path / "resume.db", tmp_path / "resume_out", resume=True,
            )
            self.assertTrue(resumed.complete)
            full_map = {r["round_idx"]: r for r in full.records}
            resumed_map = {r["round_idx"]: r for r in resumed.records}
            for idx in range(C.N_ROUNDS):
                self.assertEqual(
                    json.dumps(full_map[idx], sort_keys=True, ensure_ascii=False),
                    json.dumps(resumed_map[idx], sort_keys=True, ensure_ascii=False),
                    msg=f"轮次 {idx} 续算账目与连续运行不一致",
                )

            conn = connect(tmp_path / "resume.db")
            counts = {
                int(r["round_idx"]): int(r["c"])
                for r in conn.execute(
                    "SELECT round_idx, COUNT(*) c FROM station_rounds GROUP BY round_idx"
                )
            }
            conn.close()
            for rc in scenario.rounds:
                self.assertEqual(counts[rc.round_idx], len(rc.candidates))


if __name__ == "__main__":
    unittest.main(verbosity=2)
