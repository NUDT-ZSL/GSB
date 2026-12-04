import copy
import json
import sqlite3
import tempfile
import unittest
from pathlib import Path

from gsb.benchmark import benchmark_samples
from gsb.config import load_config
from gsb.errors import TemplateValidationError
from gsb.pipeline import analyze_sample, PROJECT_ROOT
from gsb.storage import inspect_run, persist_result
from gsb.template import load_template, validate_template
from gsb.utils import canonical_json, read_json


SAMPLES = PROJECT_ROOT / "samples"
TEMPLATE = PROJECT_ROOT / "templates" / "WST-BOLT-INSPECT-v1.json"


class PipelineAcceptanceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.config = load_config()
        cls.template = load_template(TEMPLATE)
        cls.normal = analyze_sample(SAMPLES / "normal", config=cls.config, template_path=TEMPLATE)
        cls.inversion = analyze_sample(
            SAMPLES / "inversion", config=cls.config, template_path=TEMPLATE
        )
        cls.rollback = analyze_sample(
            SAMPLES / "rollback", config=cls.config, template_path=TEMPLATE
        )
        cls.occlusion = analyze_sample(
            SAMPLES / "occlusion", config=cls.config, template_path=TEMPLATE
        )
        cls.mixed = analyze_sample(SAMPLES / "mixed", config=cls.config, template_path=TEMPLATE)

    def test_boundaries_exact_and_jitter_is_suppressed(self):
        truth = read_json(SAMPLES / "normal" / "truth.json")
        detected = [
            item["frame_index"]
            for item in self.normal["segmentation"]["boundaries"]
            if item["frame_index"] != 0
        ]
        self.assertEqual(detected, truth["boundaries"])
        self.assertEqual(len(self.normal["segmentation"]["stages"]), 8)
        self.assertEqual(
            [stage["aligned_step_no"] for stage in self.normal["segmentation"]["stages"]],
            list(range(1, 9)),
        )

    def test_rollback_stage_is_not_merged(self):
        truth = read_json(SAMPLES / "rollback" / "truth.json")
        self.assertEqual(
            [stage["start_frame"] for stage in self.rollback["segmentation"]["stages"]],
            [stage["start_frame"] for stage in truth["stages"]],
        )
        self.assertEqual(
            self.rollback["alignment"]["path_string"],
            "S0:1 → S1:2 → S2:3 → S3:2 → S4:3 → S5:4 → S6:5 → S7:6 → S8:7 → S9:8",
        )
        self.assertEqual(len(self.rollback["findings"]["rollbacks"]), 1)
        self.assertEqual(
            (
                self.rollback["findings"]["rollbacks"][0]["from_step"],
                self.rollback["findings"]["rollbacks"][0]["to_step"],
            ),
            (3, 2),
        )

    def test_inversion_and_omission_are_distinguished(self):
        self.assertEqual(
            [item["position_pair"] for item in self.inversion["findings"]["inversions"]],
            [[4, 3]],
        )
        self.assertEqual(self.inversion["findings"]["omissions"], [])
        mixed_omissions = self.mixed["findings"]["omissions"]
        self.assertEqual([item["step_no"] for item in mixed_omissions], [7])
        self.assertEqual(mixed_omissions[0]["status"], "omitted")
        self.assertFalse(mixed_omissions[0]["in_review"])
        self.assertEqual(
            [
                (item["from_step"], item["to_step"])
                for item in self.mixed["findings"]["rollbacks"]
            ],
            [(3, 2)],
        )

    def test_low_confidence_omission_is_downgraded(self):
        config = copy.deepcopy(self.config)
        config["findings"]["low_confidence_threshold"] = 0.90
        result = analyze_sample(
            SAMPLES / "mixed", config=config, template_path=TEMPLATE
        )
        omission = [
            item for item in result["findings"]["omissions"] if item["step_no"] == 7
        ][0]
        self.assertEqual(omission["status"], "uncertain_missing")
        self.assertTrue(omission["low_confidence"])
        self.assertTrue(omission["downgrade_reasons"])

    def test_occluded_tool_is_never_silently_dropped(self):
        low_frames = [
            frame
            for frame in self.mixed["detection"]["frames"]
            if frame["tool_visible_ratio"] < self.config["review"]["tool_visibility_threshold"]
        ]
        self.assertGreater(len(low_frames), 0)
        for frame in low_frames:
            tool_regions = [
                region
                for region in frame["regions"]
                if region["category"] == "tool"
            ]
            self.assertTrue(tool_regions)
            self.assertTrue(any(region["partially_visible"] for region in tool_regions))
            self.assertIn("tool_visible_ratio", frame)
            self.assertTrue(frame["pairs"])
        self.assertGreaterEqual(len(self.occlusion["review_clips"]), 2)
        self.assertEqual(
            [
                (clip["start_frame"], clip["end_frame"])
                for clip in self.occlusion["review_clips"]
            ],
            [(19, 30), (49, 58)],
        )

    def test_alignment_cost_is_decomposed_and_additive(self):
        alignment = self.mixed["alignment"]
        path = alignment["path"]
        match_sum = sum(entry["match"]["total"] for entry in path)
        transition_sum = sum(entry["transition"]["total"] for entry in path)
        self.assertAlmostEqual(alignment["cumulative_match_cost"], match_sum, places=5)
        self.assertAlmostEqual(
            alignment["cumulative_transition_cost"], transition_sum, places=5
        )
        self.assertAlmostEqual(
            alignment["cumulative_cost"], match_sum + transition_sum, places=5
        )
        for entry in path:
            self.assertAlmostEqual(
                entry["match"]["total"],
                sum(component["cost"] for component in entry["match"]["components"].values()),
                places=5,
            )
            self.assertAlmostEqual(
                entry["transition"]["total"],
                sum(
                    component
                    for component in entry["transition"]["components"].values()
                ),
                places=5,
            )

    def test_sqlite_lookup_and_repeat_determinism(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            database = Path(temp_dir) / "analysis.sqlite"
            persist_result(self.mixed, database)
            first_step = inspect_run(database, step_no=7, case_id="mixed")
            first_time = inspect_run(database, time_sec=2.0, case_id="mixed")
            self.assertTrue(first_step["findings"])
            self.assertTrue(first_step["alignment_path"])
            self.assertGreater(len(first_step["frame_evidence"]), 0)
            self.assertTrue(first_time["review_clips"])
            self.assertTrue(
                any(
                    finding["_storage"]["kind"] == "rollback"
                    for finding in first_time["findings"]
                )
            )
            again = analyze_sample(SAMPLES / "mixed", config=self.config, template_path=TEMPLATE)
            persist_result(again, database)
            second_step = inspect_run(database, step_no=7, case_id="mixed")
            second_time = inspect_run(database, time_sec=2.0, case_id="mixed")
            self.assertEqual(canonical_json(first_step), canonical_json(second_step))
            self.assertEqual(canonical_json(first_time), canonical_json(second_time))
            with sqlite3.connect(database) as connection:
                run_count = connection.execute("SELECT COUNT(*) FROM runs").fetchone()[0]
                stage_count = connection.execute("SELECT COUNT(*) FROM stages").fetchone()[0]
            self.assertEqual(run_count, 1)
            self.assertEqual(stage_count, len(self.mixed["segmentation"]["stages"]))

    def test_benchmark_statistics(self):
        report = benchmark_samples(SAMPLES, config=self.config, template_path=TEMPLATE)
        self.assertEqual(report["summary"]["case_count"], 6)
        self.assertTrue(report["summary"]["all_passed"])
        self.assertEqual(report["summary"]["mean_boundary_abs_deviation_frames"], 0.0)
        self.assertEqual(report["summary"]["mean_stage_alignment_accuracy"], 1.0)
        self.assertEqual(report["summary"]["omission"]["precision"], 1.0)
        self.assertEqual(report["summary"]["omission"]["recall"], 1.0)
        for case in report["cases"]:
            self.assertTrue(case["all_passed"], case["case_id"])


class TemplateValidationTests(unittest.TestCase):
    def test_missing_criteria_field_points_to_step(self):
        template = json.loads(TEMPLATE.read_text(encoding="utf-8"))
        broken = copy.deepcopy(template)
        del broken["steps"][1]["criteria"]["min_tool_visible_ratio"]
        with self.assertRaises(TemplateValidationError) as context:
            validate_template(broken)
        self.assertIn("步骤 2", str(context.exception))
        self.assertIn("min_tool_visible_ratio", str(context.exception))

    def test_transition_cycle_points_to_cycle(self):
        template = json.loads(TEMPLATE.read_text(encoding="utf-8"))
        broken = copy.deepcopy(template)
        broken["steps"][1]["allowed_transitions"] = [3]
        broken["steps"][2]["allowed_transitions"] = [2]
        with self.assertRaises(TemplateValidationError) as context:
            validate_template(broken)
        error = context.exception
        self.assertEqual(error.code, "E_TEMPLATE_CYCLE")
        self.assertIn("2→3→2", str(error))


if __name__ == "__main__":
    unittest.main()
