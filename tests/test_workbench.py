from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from dance_workbench.dataset import load_dataset
from dance_workbench.generate import generate_dataset
from dance_workbench.incremental import run_revision_workflow
from dance_workbench.pipeline import analyze_dataset
from dance_workbench.verify import build_acceptance_report
from dance_workbench.switching import (
    build_timeline_segments,
    evaluate_plan_constraints,
    solve_switch_plan,
)
from dance_workbench.independent_greedy import greedy_node_select

REPO_ROOT = Path(__file__).resolve().parent.parent
CONFIG = REPO_ROOT / "configs" / "rehearsal.json"


class SharedScenario:
    data_dir: Path
    dataset: dict
    analysis: dict
    acceptance: dict
    incremental: dict


def setUpModule() -> None:
    tmp = Path(tempfile.mkdtemp(prefix="dance-test-"))
    SharedScenario.data_dir = tmp / "rehearsal"
    generate_dataset(str(CONFIG), SharedScenario.data_dir)
    SharedScenario.dataset = load_dataset(SharedScenario.data_dir)
    SharedScenario.analysis = analyze_dataset(SharedScenario.dataset)
    demo = SharedScenario.dataset["cfg"]["revision_demo"]
    SharedScenario.incremental = run_revision_workflow(
        SharedScenario.dataset,
        SharedScenario.analysis,
        demo["camera_id"],
        int(demo["revised_start_offset_ms"]),
        reason=demo.get("reason"),
    )
    SharedScenario.acceptance = build_acceptance_report(
        SharedScenario.dataset, SharedScenario.analysis, SharedScenario.incremental
    )


class TestGeneration(unittest.TestCase):
    def test_seed_reproducible_bytes(self):
        with tempfile.TemporaryDirectory(prefix="dance-gen-") as tmp:
            root = Path(tmp)
            first = root / "a"
            second = root / "b"
            manifest_a = generate_dataset(str(CONFIG), first)
            manifest_b = generate_dataset(str(CONFIG), second)
            self.assertEqual(manifest_a["seed"], manifest_b["seed"])
            files_a = {p.relative_to(first).as_posix() for p in first.rglob("*") if p.is_file()}
            files_b = {p.relative_to(second).as_posix() for p in second.rglob("*") if p.is_file()}
            self.assertEqual(files_a, files_b)
            for rel in sorted(files_a):
                self.assertEqual(
                    (first / rel).read_bytes(),
                    (second / rel).read_bytes(),
                    msg=f"生成文件两次不一致: {rel}",
                )

    def test_ground_truth_offsets_present(self):
        gt = SharedScenario.dataset["ground_truth"]
        self.assertEqual(gt["start_offsets_ms"]["cam_A"], 0)
        self.assertEqual(gt["start_offsets_ms"]["cam_B"], -1370)
        self.assertEqual(gt["start_offsets_ms"]["cam_C"], 2450)
        self.assertEqual(len(gt["injected_occlusions"]), 3)
        pcm = SharedScenario.data_dir / "audio" / "cam_B.pcm"
        self.assertGreater(pcm.stat().st_size, 0)
        self.assertEqual(pcm.stat().st_size % 2, 0)


class TestOffsetEstimation(unittest.TestCase):
    def test_offsets_match_truth_within_2ms(self):
        rows = {r["camera_id"]: r for r in SharedScenario.analysis["offset_table"]["cameras"]}
        truth = SharedScenario.dataset["ground_truth"]["start_offsets_ms"]
        for cam_id, expected in truth.items():
            with self.subTest(camera=cam_id):
                est = rows[cam_id]["estimated_offset_ms"]
                self.assertLessEqual(abs(est - expected), 2)
                self.assertEqual(est, expected)  # 本固定素材为整数偏移，应精确命中
                self.assertTrue(rows[cam_id]["audio_beat_agree_within_2ms"])
                self.assertLessEqual(
                    rows[cam_id]["beat_pairs"]["max_abs_residual_vs_estimate_ms"], 2
                )
        self.assertEqual(rows["cam_A"]["estimated_offset_ms"], 0)
        self.assertEqual(rows["cam_B"]["direction"], "early")
        self.assertEqual(rows["cam_C"]["direction"], "late")


class TestTimeBaseMapping(unittest.TestCase):
    def test_action_alignment_spread_within_tolerance(self):
        alignment = SharedScenario.analysis["action_alignment"]
        self.assertTrue(alignment["all_actions_within_tolerance"])
        self.assertLessEqual(alignment["max_cross_camera_spread_ms"], 10)
        act04 = next(a for a in alignment["actions"] if a["action_id"] == "ACT-04")
        self.assertEqual(act04["canonical_unified_ms"], 6000)
        for cam_id in ("cam_A", "cam_B", "cam_C"):
            self.assertEqual(act04["per_camera"][cam_id]["mapped_unified_ms"], 6000)

    def test_every_row_records_integer_before_after(self):
        for cam_id, table in SharedScenario.analysis["mapping_table"]["cameras"].items():
            self.assertEqual(table["offset_used_ms"], SharedScenario.analysis["effective_offsets"][cam_id])
            for group in ("frame_schedule", "beat_schedule", "action_mapping"):
                for row in table[group]:
                    if row.get("local_ms_before") is not None:
                        self.assertIsInstance(row["local_ms_before"], int)
                        self.assertIsInstance(row["unified_ms_after"], int)
                        self.assertEqual(
                            row["unified_ms_after"],
                            row["local_ms_before"] + table["offset_used_ms"],
                        )
            self.assertGreater(table["frame_row_count"], 1000)


class TestSwitching(unittest.TestCase):
    def test_dp_matches_independent_greedy_and_brute(self):
        plan = SharedScenario.analysis["switch_plan"]
        cross = plan["independent_greedy"]["comparison"]
        self.assertEqual(cross["verdict"], "exact_match", msg=json.dumps(cross, ensure_ascii=False))
        self.assertTrue(plan["constraints"]["constraints_satisfied"])
        self.assertTrue(plan["brute_force_check"]["objective_match"])
        times = [sw["switch_time_ms"] for sw in plan["switch_list"]]
        min_gap = SharedScenario.dataset["cfg"]["timeline"]["min_switch_interval_ms"]
        for earlier, later in zip(times, times[1:]):
            self.assertGreaterEqual(later - earlier, min_gap)
        node_ids = {sw["node_id"] for sw in plan["switch_list"]}
        self.assertIn("N01", node_ids)
        self.assertIn("N03", node_ids)
        self.assertIn("N05", node_ids)
        self.assertNotIn("N08", node_ids)  # 超出成片时长被排除
        by_node = {sw["node_id"]: sw for sw in plan["switch_list"]}
        self.assertEqual((by_node["N01"]["prev_camera_id"], by_node["N01"]["next_camera_id"]), ("cam_A", "cam_B"))
        self.assertEqual((by_node["N03"]["prev_camera_id"], by_node["N03"]["next_camera_id"]), ("cam_B", "cam_C"))
        self.assertEqual((by_node["N05"]["prev_camera_id"], by_node["N05"]["next_camera_id"]), ("cam_B", "cam_A"))

    def test_min_interval_enforced_in_synthetic_close_pair(self):
        cfg = {
            "timeline": {"min_switch_interval_ms": 4000, "switch_penalty": 0.12, "program_duration_ms": 10000},
            "cameras": [{"id": "cam_A"}, {"id": "cam_B"}, {"id": "cam_C"}],
        }
        segments = [
            {"segment_id": "SEG-00", "index": 0, "start_ms": 0, "end_ms": 5000, "left_node_id": None},
            {"segment_id": "SEG-01", "index": 1, "start_ms": 5000, "end_ms": 6000, "left_node_id": "NX1"},
            {"segment_id": "SEG-02", "index": 2, "start_ms": 6000, "end_ms": 10000, "left_node_id": "NX2"},
        ]
        cost = {
            "SEG-00": {"cam_A": 0.1, "cam_B": 0.9, "cam_C": 0.9},
            "SEG-01": {"cam_A": 0.9, "cam_B": 0.05, "cam_C": 0.9},
            "SEG-02": {"cam_A": 0.9, "cam_B": 0.9, "cam_C": 0.05},
        }
        fit = {sid: {c: 1 - v for c, v in row.items()} for sid, row in cost.items()}
        coverage = {sid: {cam["id"]: True for cam in cfg["cameras"]} for sid in cost}
        dp = solve_switch_plan(cfg, segments, cost, fit, coverage)
        greedy = greedy_node_select(cfg, segments, cost)
        self.assertTrue(dp["constraints"]["constraints_satisfied"])
        dp_nodes = {sw["node_id"] for sw in dp["switch_list"]}
        gr_nodes = {sw["node_id"] for sw in greedy["switch_list"]}
        self.assertFalse({"NX1", "NX2"}.issubset(dp_nodes))
        self.assertFalse({"NX1", "NX2"}.issubset(gr_nodes))
        for plan in (dp, greedy):
            times = sorted(sw["switch_time_ms"] for sw in plan["switch_list"])
            for earlier, later in zip(times, times[1:]):
                self.assertGreaterEqual(later - earlier, 4000)
        suppress = [e for e in greedy["greedy_trace"] if e.get("action") == "suppress"]
        self.assertTrue(any(e["node_id"] == "NX2" for e in suppress))
        constraints = evaluate_plan_constraints(
            cfg, segments, [s["camera_id"] for s in greedy["segment_choices"]], greedy["switch_list"], coverage
        )
        self.assertTrue(constraints["constraints_satisfied"])


class TestOcclusion(unittest.TestCase):
    def test_injected_samples_all_hit_and_no_false_positive(self):
        injected = SharedScenario.dataset["ground_truth"]["injected_occlusions"]
        conflicts = SharedScenario.analysis["conflict_list"]["conflicts"]
        keys = {(c["node_id"], c["blocked_camera_id"], c["blocked_queue_id"]) for c in conflicts}
        injected_keys = {(i["node_id"], i["camera_id"], i["queue_id"]) for i in injected}
        self.assertEqual(keys, injected_keys)
        for inj in injected:
            cf = next(c for c in conflicts if c["conflict_id"] == f"CF-{inj['node_id']}-{inj['camera_id']}")
            self.assertEqual((cf["start_ms"], cf["end_ms"]), (inj["window_start_ms"], inj["window_end_ms"]))
            self.assertTrue(cf["suggested_camera_id"] != inj["camera_id"])
            self.assertIn(cf["suggested_camera_id"], ("cam_A", "cam_B", "cam_C"))
        audit_keys = {
            (p["node_id"], p["camera_id"], p["queue_id"])
            for p in SharedScenario.analysis["sight_audit"]["blocked_pairs"]
        }
        self.assertEqual(audit_keys, injected_keys)
        clean_switches = {"SW-N04", "SW-N07"}
        conflict_switch_ids = {c["switch_id"] for c in conflicts}
        self.assertFalse(clean_switches.intersection(conflict_switch_ids))


class TestIncremental(unittest.TestCase):
    def test_closure_subset_and_local_equals_full(self):
        report = SharedScenario.incremental
        comp = report["local_vs_full_comparison"]
        self.assertTrue(comp["all_fragments_match"])
        self.assertIsNone(comp["first_divergent_fragment_id"])
        self.assertTrue(report["non_degenerate_closure"])
        closure = report["closure"]
        self.assertLess(closure["counts"]["segments"], closure["total_counts"]["segments"])
        self.assertEqual(closure["segment_ids"], ["SEG-02", "SEG-03", "SEG-04"])
        self.assertEqual(closure["switch_ids"], ["SW-N03", "SW-N04"])
        self.assertEqual(closure["conflict_ids"], ["CF-N03-cam_C"])
        self.assertGreater(report["recompute_execution"]["local_reused_units_count"], 0)

    def test_acceptance_report_all_passed(self):
        self.assertTrue(SharedScenario.acceptance["all_passed"],
                        msg=json.dumps(SharedScenario.acceptance["failed_check_ids"], ensure_ascii=False))


class TestFlaskApi(unittest.TestCase):
    def test_endpoints_over_http_client(self):
        from dance_workbench.api import create_app

        app = create_app(SharedScenario.data_dir)
        client = app.test_client()
        resp = client.get("/api/health")
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.get_json()["status"], "ok")
        for path in ("/api/offsets", "/api/mapping", "/api/switches", "/api/conflicts",
                     "/api/timeline", "/api/diagnosis", "/api/sight-audit", "/api/acceptance"):
            with self.subTest(path=path):
                response = client.get(path)
                self.assertEqual(response.status_code, 200, msg=response.data[:300])
                self.assertIsInstance(response.get_json(), dict)
        detail = client.get("/api/diagnosis/conflict/CF-N01-cam_B")
        self.assertEqual(detail.status_code, 200)
        self.assertEqual(detail.get_json()["conflict_id"], "CF-N01-cam_B")
        formation = client.get("/api/formation/N01")
        self.assertEqual(formation.status_code, 200)
        self.assertIn("Q2", formation.get_json()["keyframe"]["placements"])
        revise = client.post(
            "/api/revise",
            json={"camera_id": "cam_C", "revised_start_offset_ms": 2200, "reason": "test"},
        )
        self.assertEqual(revise.status_code, 200)
        body = revise.get_json()
        self.assertTrue(body["local_vs_full_comparison"]["all_fragments_match"])
        bad = client.post("/api/revise", json={"camera_id": "cam_C"})
        self.assertEqual(bad.status_code, 400)
        missing = client.get("/api/diagnosis/conflict/NOPE")
        self.assertEqual(missing.status_code, 404)
        index = client.get("/")
        self.assertEqual(index.status_code, 200)
        self.assertIn("群舞", index.get_data(as_text=True))


if __name__ == "__main__":
    unittest.main(verbosity=2)
