"""Hand-built truth checks and end-to-end acceptance tests for port_drill.

Run with:  python3 -m unittest discover -s tests -v
or:        python3 -m port_drill selftest
"""

from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from port_drill.config import load_plan  # noqa: E402
from port_drill.drill import (  # noqa: E402
    adjudicate_time,
    classify_schedule,
    solve_schedule,
)
from port_drill.engine import run_main_simulation  # noqa: E402
from port_drill.generate import (  # noqa: E402
    build_events,
    build_plan_document,
    build_registry,
    build_windows,
)
from port_drill.pipeline import run_pipeline  # noqa: E402
from port_drill.reference import run_reference  # noqa: E402
from port_drill.validate import (  # noqa: E402
    build_graph,
    canonical_events,
    diagnose_events,
)
from port_drill.verify import compare_simulations  # noqa: E402


DEFAULT_SCORING = {
    "weights": {"downtime": 0.35, "coverage": 0.35, "switch_success": 0.30},
    "downtime": {"reference_ticks": 60},
    "coverage": {"service_weight": 0.6, "edge_weight": 0.4,
                 "grade_factor": {"1": 1.5, "2": 1.0, "3": 0.7}},
    "switch_success": {"center_tolerance_ticks": 0},
    "priority": {"formula": "x"},
    "group_tie_break": ["total_score_desc", "group_id_asc"],
}

EVENT_ORDER = [
    {"kind": "state_switch", "rank": 0},
    {"kind": "cable_alarm", "rank": 1},
    {"kind": "recovery", "rank": 2},
]


class FakePlan:
    def __init__(self, scoring=None, step=1):
        self.logical_step = step
        self.raw = {"window_policy": {"boundary": "closed_inclusive"}}
        self._scoring = scoring or DEFAULT_SCORING

    def event_rank(self, kind):
        for entry in EVENT_ORDER:
            if entry["kind"] == kind:
                return entry["rank"]
        return len(EVENT_ORDER)

    def scoring(self):
        return self._scoring


def mini_registry():
    return {
        "region_catalog": [{"id": "r1", "name": "测试区"}],
        "berths": [{"id": "B1", "name": "测试泊位", "geometry": {"length_m": 100}}],
        "operation_states": [{"id": "S1", "name": "测试状态"}],
        "services": [
            {"id": "root", "name": "根服务", "region": "r1", "grade": 1,
             "drill_phases": ["inject", "verify", "restore"]},
            {"id": "child", "name": "下游服务", "region": "r1", "grade": 2,
             "drill_phases": ["inject", "verify", "restore"]},
        ],
        "edges": [
            {"id": "E1", "upstream": "root", "downstream": "child", "weight": 1.0,
             "trigger": {"type": "upstream_outage_threshold", "threshold_ticks": 2}},
        ],
    }


def mini_windows():
    return {
        "boundary_samples": [],
        "windows": [
            {"window_id": "W_ROOT", "service": "root", "start": 10, "end": 20},
            {"window_id": "W_CHILD", "service": "child", "start": 12, "end": 24},
        ],
    }


def event(event_id, time, kind, target, effect="none", berth="B1", state="S1"):
    return {
        "id": event_id, "time": time, "kind": kind, "berth_id": berth,
        "state_id": state, "target_service": target, "effect": effect,
    }


class TestValidation(unittest.TestCase):
    def test_valid_graph_has_no_rejections(self):
        graph = build_graph(mini_registry(), mini_windows())
        self.assertEqual(graph.rejections, [])
        self.assertEqual(set(graph.services), {"root", "child"})
        self.assertEqual([e["id"] for e in graph.edges], ["E1"])
        self.assertEqual(graph.windows["root"]["start"], 10)

    def test_invalid_records_produce_rejection_list_and_are_excluded(self):
        registry = mini_registry()
        registry["edges"].append(
            {"id": "E_BAD", "upstream": "root", "downstream": "ghost",
             "trigger": {"threshold_ticks": 1}}
        )
        windows = {"windows": [
            {"service": "root", "start": 5, "end": 5},
            {"service": "child", "start": 20, "end": 10},
        ]}
        graph = build_graph(registry, windows)
        codes = {item["code"] for item in graph.rejections}
        self.assertIn("invalid_dependency_edge", codes)
        self.assertIn("invalid_window", codes)
        bad_edge = next(item for item in graph.rejections if item["code"] == "invalid_dependency_edge")
        self.assertEqual(bad_edge["edge_id"], "E_BAD")
        self.assertIn("ghost", bad_edge["reason"])
        zero_window = [item for item in graph.rejections if "零长" in item["reason"]]
        reversed_window = [item for item in graph.rejections if "起止无序" in item["reason"]]
        self.assertTrue(zero_window and reversed_window)
        self.assertEqual([edge["id"] for edge in graph.edges], ["E1"])
        self.assertEqual(graph.windows, {})
        service_ids = {item.get("service_id") for item in graph.rejections}
        self.assertTrue({"root", "child"} & service_ids)


class TestBoundaryAdjudication(unittest.TestCase):
    def setUp(self):
        self.graph = build_graph(mini_registry(), mini_windows())

    def test_closed_interval_boundaries_are_not_violations(self):
        start = adjudicate_time(self.graph, "root", 10)
        end = adjudicate_time(self.graph, "root", 20)
        self.assertEqual(start["verdict"], "inside_at_start_boundary")
        self.assertEqual(end["verdict"], "inside_at_end_boundary")
        self.assertIn("闭区间", start["reason"])
        self.assertEqual(adjudicate_time(self.graph, "root", 9)["verdict"],
                         "out_of_window_start")
        self.assertEqual(adjudicate_time(self.graph, "root", 9)["magnitude_ticks"], 1)
        self.assertEqual(adjudicate_time(self.graph, "root", 21)["verdict"],
                         "out_of_window_end")
        self.assertEqual(adjudicate_time(self.graph, "root", 21)["magnitude_ticks"], 1)
        center = adjudicate_time(self.graph, "root", 15)
        self.assertEqual(center["boundary_position"], "center")


class TestPropagationSemantics(unittest.TestCase):
    def test_threshold_fires_exactly_at_start_plus_threshold(self):
        graph = build_graph(mini_registry(), mini_windows())
        plan = FakePlan()
        events = canonical_events([
            event("EV-ALM", 4, "cable_alarm", "root", "disable"),
            event("EV-T5", 5, "state_switch", "root"),
            event("EV-T6", 6, "state_switch", "root"),
            event("EV-RCV", 10, "recovery", "root", "recover"),
        ], plan)
        main = run_main_simulation(graph, plan, events)
        ref = run_reference(graph, plan, events)
        report = compare_simulations(graph, main, ref)
        self.assertTrue(report["match"], msg=json.dumps(report["first_mismatch"], ensure_ascii=False))

        by_id = {snap["event_id"]: snap for snap in main["event_snapshots"]}
        self.assertEqual(by_id["EV-ALM"]["affected_services"], ["root"])
        self.assertEqual(by_id["EV-T5"]["affected_services"], ["root"])
        self.assertEqual(by_id["EV-T6"]["affected_services"], ["child", "root"])
        self.assertEqual(by_id["EV-RCV"]["affected_services"], [])

        child_intervals = main["interval_table"]["child"]["intervals"]
        self.assertEqual([(i["first_affected"], i["last_recovered"]) for i in child_intervals],
                         [(6, 10)])
        root_intervals = main["interval_table"]["root"]["intervals"]
        self.assertEqual([(i["first_affected"], i["last_recovered"]) for i in root_intervals],
                         [(4, 10)])
        self.assertEqual(main["total_downtime_ticks"], 6 + 4)

    def test_same_moment_ordering_state_switch_before_recovery_and_id_lex(self):
        graph = build_graph(mini_registry(), mini_windows())
        plan = FakePlan()
        raw = [
            event("EV-REC", 5, "recovery", "root", "recover"),
            event("EV-ZSTATE", 5, "state_switch", "root"),
            event("EV-ASTATE", 5, "state_switch", "root"),
            event("EV-ALM", 1, "cable_alarm", "root", "disable"),
        ]
        ordered = canonical_events(raw, plan)
        self.assertEqual([e["id"] for e in ordered],
                         ["EV-ALM", "EV-ASTATE", "EV-ZSTATE", "EV-REC"])
        main = run_main_simulation(graph, plan, ordered)
        by_id = {snap["event_id"]: snap for snap in main["event_snapshots"]}
        self.assertIn("root", by_id["EV-ASTATE"]["affected_services"])
        self.assertIn("root", by_id["EV-ZSTATE"]["affected_services"])
        self.assertEqual(by_id["EV-REC"]["affected_services"], [])

    def test_unrecognizable_event_is_aborted_but_others_continue(self):
        graph = build_graph(mini_registry(), mini_windows())
        plan = FakePlan()
        raw = [
            event("EV-BAD-BERTH", 3, "cable_alarm", "root", "disable", berth="B99"),
            event("EV-BAD-STATE", 3, "state_switch", "root", state="S_GHOST"),
            event("EV-GOOD-ALM", 4, "cable_alarm", "root", "disable"),
            event("EV-GOOD-RCV", 8, "recovery", "root", "recover"),
        ]
        ordered = canonical_events(raw, plan)
        processable, diagnostics = diagnose_events(ordered, graph)
        diag_ids = {d["event_id"] for d in diagnostics}
        self.assertEqual(diag_ids, {"EV-BAD-BERTH", "EV-BAD-STATE"})
        self.assertTrue(all(d["action"] == "abort_this_event_only" for d in diagnostics))
        self.assertEqual([e["id"] for e in processable], ["EV-GOOD-ALM", "EV-GOOD-RCV"])
        main = run_main_simulation(graph, plan, processable)
        root_bounds = [(i["first_affected"], i["last_recovered"])
                        for i in main["interval_table"]["root"]["intervals"]]
        self.assertEqual(root_bounds, [(4, 8)])
        ref = run_reference(graph, plan, processable)
        self.assertTrue(compare_simulations(graph, main, ref)["match"])


class TestConflictClassificationAndSolver(unittest.TestCase):
    def test_four_conflict_types_and_solver_resolution(self):
        graph = build_graph(mini_registry(), mini_windows())
        group = {
            "id": "t", "label": "t", "strategy": "test",
            "steps": [
                {"step_no": 1, "step_id": "S1", "service": "root", "phase": "inject",
                 "requested_time": 5, "duration_ticks": 3},
                {"step_no": 2, "step_id": "S2", "service": "root", "phase": "verify",
                 "requested_time": 11, "duration_ticks": 3},
                {"step_no": 3, "step_id": "S3", "service": "child", "phase": "inject",
                 "requested_time": 25, "duration_ticks": 1},
            ],
        }
        pairs = [
            {"pred_step_no": 1, "succ_step_no": 2, "pred_step_id": "S1", "succ_step_id": "S2",
             "pred_service": "root", "succ_service": "root", "gap_ticks": 1,
             "basis": {"kind": "phase_order", "service": "root"}},
        ]
        times = {1: 5, 2: 11, 3: 25}
        conflicts = classify_schedule(group, graph, pairs, times, "请求")
        types = {c["type"] for c in conflicts}
        self.assertIn("out_of_window_start", types)
        self.assertIn("out_of_window_end", types)
        overlap_schedule = classify_schedule(
            group, graph, [], {1: 10, 2: 11, 3: 20}, "请求"
        )
        overlap = next(c for c in overlap_schedule if c["type"] == "overlap_in_window")
        self.assertEqual(overlap["magnitude_ticks"], 2)
        reversed_conflict = classify_schedule(
            group, graph, pairs, {1: 15, 2: 10, 3: 25}, "请求"
        )
        rev = next(c for c in reversed_conflict if c["type"] == "dependency_reversed")
        self.assertEqual(rev["magnitude_ticks"], 5)

        result = solve_schedule(group, graph, FakePlan(), affected_services={"root", "child"})
        self.assertTrue(result["feasible"], msg=result["infeasible_items"])
        self.assertEqual(result["residual_conflicts"], [])
        for entry in result["timeline"]:
            window = graph.window_of(entry["service"])
            self.assertLessEqual(window["start"], entry["scheduled_time"])
            self.assertLessEqual(entry["scheduled_time"], window["end"])
        by_no = {e["step_no"]: e for e in result["timeline"]}
        self.assertGreaterEqual(by_no[2]["scheduled_time"],
                               by_no[1]["scheduled_time"] + 1)


class TestComparatorReportsFirstMismatch(unittest.TestCase):
    def test_mismatch_report_contains_service_edge_and_boundaries(self):
        graph = build_graph(mini_registry(), mini_windows())
        main_result = {
            "event_snapshots": [
                {"event_id": "E1", "sequence_index": 1, "time": 4,
                 "affected_services": ["root", "child"]}
            ],
            "interval_table": {
                "root": {"intervals": [{"first_affected": 4, "last_recovered": 10}]},
                "child": {"intervals": [{"first_affected": 6, "last_recovered": 10}]},
            },
        }
        ref_result = {
            "event_affected": [
                {"event_id": "E1", "sequence_index": 1, "time": 4,
                 "affected_services": ["root"]}
            ],
            "boundaries": {"root": [[4, 10]], "child": [[6, 10]]},
        }
        report = compare_simulations(graph, main_result, ref_result)
        self.assertFalse(report["match"])
        first = report["first_mismatch"]
        self.assertEqual(first["stage"], "event_affected_set")
        self.assertEqual(first["event_id"], "E1")
        self.assertEqual(first["service"], "child")
        self.assertIn("E1", first["related_dependency_edges"])
        self.assertIn("main_interval_boundaries", first)
        self.assertIn("reference_interval_boundaries", first)


class TestGeneratedSampleEndToEnd(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.plan = load_plan(ROOT / "plan.json")
        cls.tmp = tempfile.TemporaryDirectory()
        cls.out_dir = Path(cls.tmp.name) / "output"
        cls.result = run_pipeline(plan_path=ROOT / "plan.json", output_dir=cls.out_dir)

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def test_plan_and_generator_are_seed_deterministic(self):
        seed = self.plan.seed
        plan_doc = build_plan_document(seed)
        self.assertEqual(plan_doc, json.loads((ROOT / "plan.json").read_text(encoding="utf-8")))
        for builder in (build_registry, build_events, build_windows):
            self.assertEqual(json.dumps(builder(seed), ensure_ascii=False),
                             json.dumps(builder(seed), ensure_ascii=False))

    def test_reference_parity_and_diagnostics(self):
        self.assertTrue(self.result["verification"]["match"],
                        msg=json.dumps(self.result["verification"]["first_mismatch"],
                                       ensure_ascii=False))
        self.assertEqual(self.result["verification"]["event_set_difference_count"], 0)
        self.assertEqual(self.result["verification"]["interval_table_difference_count"], 0)
        self.assertEqual(self.result["verification"]["moment_set_difference_count"], 0)
        self.assertEqual(self.result["verification"]["checked_moment_count"], 22)
        diag_ids = {d["event_id"] for d in self.result["diagnostics"]["diagnostics"]}
        self.assertEqual(diag_ids, {"EVT-DIAG-01", "EVT-DIAG-02"})

    def test_all_conflict_types_present_and_solved_timelines_valid(self):
        all_types = set()
        for drill in self.result["drill_results"]:
            self.assertTrue(drill["feasible"])
            self.assertEqual(drill["residual_conflicts"], [])
            self.assertTrue(drill["eligibility"]["all_steps_in_affected_set"])
            for conflict in drill["raw_conflicts"]:
                all_types.add(conflict["type"])
                self.assertTrue(conflict["step_nos"])
                self.assertGreaterEqual(conflict["magnitude_ticks"], 1)
            for entry in drill["timeline"]:
                start, end = entry["window"]
                self.assertGreaterEqual(entry["scheduled_time"], start)
                self.assertLessEqual(entry["scheduled_time"], end)
            for pair in drill["precedence_pairs"]:
                times = {e["step_no"]: e["scheduled_time"] for e in drill["timeline"]}
                self.assertGreaterEqual(
                    times[pair["succ_step_no"]],
                    times[pair["pred_step_no"]] + pair["gap_ticks"],
                )
        self.assertEqual(
            all_types,
            {"out_of_window_start", "out_of_window_end",
             "overlap_in_window", "dependency_reversed"},
        )

    def test_scores_and_recommendation_are_stable(self):
        scores = self.result["score_results"]
        by_id = {s["group_id"]: s for s in scores}
        self.assertAlmostEqual(by_id["alpha"]["total_score"], 0.6017, places=3)
        self.assertAlmostEqual(by_id["beta"]["total_score"], 0.5642, places=3)
        self.assertEqual(self.result["comparison"]["recommended_group"], "alpha")
        delta = self.result["comparison"]["delta_alpha_minus_beta"]
        self.assertAlmostEqual(delta["total_score"], 0.0375, places=3)
        self.assertAlmostEqual(delta["switch_success_component"], 0.125, places=3)
        actions = self.result["actions"]
        self.assertEqual([a["priority_rank"] for a in actions], list(range(1, len(actions) + 1)))
        self.assertEqual(actions[0]["service"], "berth_plan")

    def test_artifacts_written(self):
        expected = [
            "validation_report.json", "identifiability_diagnostics.json",
            "affected_sets.json", "interval_table.json", "verification_report.json",
            "boundary_adjudications.json", "drill_timeline.json", "conflicts.json",
            "scores.json", "candidate_comparison.json", "run_summary.json",
            "summary.md", "run_manifest.json",
        ]
        for name in expected:
            self.assertTrue((self.out_dir / name).is_file(), msg=name)
        summary = (self.out_dir / "summary.md").read_text(encoding="utf-8")
        self.assertIn("推荐执行：`alpha`", summary)

    def test_second_run_produces_identical_key_artifacts(self):
        with tempfile.TemporaryDirectory() as second:
            second_out = Path(second) / "output"
            again = run_pipeline(plan_path=ROOT / "plan.json", output_dir=second_out)
            for name in ("scores.json", "conflicts.json", "interval_table.json",
                          "verification_report.json", "candidate_comparison.json",
                          "boundary_adjudications.json", "affected_sets.json"):
                first = json.loads((self.out_dir / name).read_text(encoding="utf-8"))
                second_payload = json.loads((second_out / name).read_text(encoding="utf-8"))
                self.assertEqual(first, second_payload, msg=name)
            self.assertEqual(
                (self.out_dir / "summary.md").read_text(encoding="utf-8"),
                (second_out / "summary.md").read_text(encoding="utf-8"),
            )
            self.assertTrue(again["verification"]["match"])

    def test_cli_entry_point_runs(self):
        with tempfile.TemporaryDirectory() as tmp:
            proc = subprocess.run(
                [sys.executable, "-m", "port_drill", "run",
                 "--plan", str(ROOT / "plan.json"),
                 "--output-dir", str(Path(tmp) / "out")],
                cwd=str(ROOT), capture_output=True, text=True, timeout=120,
            )
            self.assertEqual(proc.returncode, 0, msg=proc.stderr + proc.stdout)
            self.assertTrue((Path(tmp) / "out" / "summary.md").is_file())
            summary = (Path(tmp) / "out" / "run_summary.json").read_text(encoding="utf-8")
            self.assertIn('"recommended_group": "alpha"', summary)


if __name__ == "__main__":
    unittest.main(verbosity=2)
