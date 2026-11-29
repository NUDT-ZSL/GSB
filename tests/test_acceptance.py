from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import unittest
from collections import defaultdict
from pathlib import Path

from seasonal_studio.assets import inspect_asset, load_annotations
from seasonal_studio.classifier import classify_assets
from seasonal_studio.design import load_design
from seasonal_studio.features import extract_feature_summary
from seasonal_studio.utils import read_json, write_json


ROOT = Path(__file__).resolve().parents[1]
SAMPLE = ROOT / "sample_data"


def _run_cli(*arguments: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "-m", "seasonal_studio", *arguments],
        cwd=ROOT,
        check=True,
        capture_output=True,
        text=True,
    )


class SeasonStudioAcceptanceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.temporary = tempfile.TemporaryDirectory(prefix="season-studio-test-")
        cls.root = Path(cls.temporary.name)
        cls.store = cls.root / "store"
        cls.v1 = cls.root / "v1"
        cls.v2 = cls.root / "v2"
        common = [
            "--assets",
            str(SAMPLE / "assets"),
            "--design",
            str(SAMPLE / "design" / "planting_design.json"),
            "--store",
            str(cls.store),
            "--width",
            "320",
            "--height",
            "180",
            "--fps",
            "8",
            "--timeline-bitrate-kbps",
            "900",
        ]
        _run_cli(
            "run",
            *common,
            "--rotation",
            str(SAMPLE / "design" / "rotation_v1.json"),
            "--out",
            str(cls.v1),
        )
        _run_cli(
            "revise",
            *common,
            "--rotation",
            str(SAMPLE / "design" / "rotation_v2.json"),
            "--out",
            str(cls.v2),
        )

    @classmethod
    def tearDownClass(cls) -> None:
        cls.temporary.cleanup()

    def test_classifier_is_deterministic_and_accurate(self) -> None:
        annotations, _ = load_annotations(SAMPLE / "assets")
        grouped: dict[str, list] = defaultdict(list)
        for annotation in annotations:
            grouped[annotation.annotated_tier].append(annotation)
        selected = [
            annotation
            for tier in sorted(grouped)
            for annotation in sorted(grouped[tier], key=lambda item: item.asset_id)[:3]
        ]
        first_features = {}
        second_features = {}
        for annotation in selected:
            status = inspect_asset(annotation)
            first_features[annotation.asset_id] = extract_feature_summary(status.frame_files)
            second_features[annotation.asset_id] = extract_feature_summary(status.frame_files)
        self.assertEqual(first_features, second_features)
        first, model = classify_assets(selected, first_features)
        second, second_model = classify_assets(selected, second_features)
        self.assertEqual(model, second_model)
        self.assertEqual(
            {key: value.to_dict() for key, value in first.items()},
            {key: value.to_dict() for key, value in second.items()},
        )
        self.assertGreaterEqual(model["leave_one_out"]["accuracy"], 0.9)
        self.assertTrue(all(result.label_match for result in first.values()))

    def test_v1_coverage_and_constraints(self) -> None:
        summary = read_json(self.v1 / "coverage_summary.json")
        self.assertEqual(len(summary["zones"]), 4)
        self.assertTrue(all(zone["coverage_completeness"] == 1.0 for zone in summary["zones"]))
        verification = read_json(self.v1 / "verification.json")
        self.assertTrue(verification["coverage"]["all_zones_feasible"])
        self.assertTrue(verification["coverage"]["all_requirements_met"])
        self.assertTrue(verification["constraints"]["minimum_shot_duration_satisfied"])
        self.assertTrue(
            verification["constraints"]["zone_first_last_not_below_minimum"]
        )
        self.assertTrue(verification["timeline"]["continuity"]["clip_positions_continuous"])
        self.assertTrue((self.v1 / "final_timeline.mp4").is_file())
        self.assertTrue((self.store / "versions" / "rot-v1.json").is_file())
        self.assertTrue((self.store / "versions" / "rot-v2.json").is_file())

    def test_revision_reuses_only_unaffected_zones(self) -> None:
        old_index = read_json(self.v1 / "clip_index.json")
        new_index = read_json(self.v2 / "clip_index.json")
        revision = read_json(self.v2 / "revision_log.json")
        actions = {row["zone_id"]: row["action"] for row in revision["zone_actions"]}
        self.assertEqual(actions["Z02"], "reselect")
        self.assertEqual(actions["Z01"], "reuse")
        self.assertEqual(actions["Z03"], "reuse")
        self.assertEqual(actions["Z04"], "reuse")
        self.assertTrue(revision["all_unaffected_shots_identical"])
        self.assertTrue(revision["timeline_continuous"])
        self.assertEqual(len(new_index["shots"]), len(old_index["shots"]) + 1)
        old_by_zone: dict[str, list[dict]] = defaultdict(list)
        new_by_zone: dict[str, list[dict]] = defaultdict(list)
        for entry in old_index["shots"]:
            old_by_zone[entry["zone_id"]].append(entry)
        for entry in new_index["shots"]:
            new_by_zone[entry["zone_id"]].append(entry)
        for zone_id in ("Z01", "Z03", "Z04"):
            old_ids = [entry["clip_id"] for entry in old_by_zone[zone_id]]
            new_ids = [entry["clip_id"] for entry in new_by_zone[zone_id]]
            self.assertEqual(old_ids, new_ids)
            for old, new in zip(old_by_zone[zone_id], new_by_zone[zone_id]):
                self.assertTrue(new["reuse"]["reused"])
                self.assertTrue(new["reuse"]["frame_content_matches"])
                self.assertEqual(old["decoded_frame_hashes"], new["decoded_frame_hashes"])
                self.assertEqual(old["transcode"]["target_bitrate_kbps"], new["transcode"]["target_bitrate_kbps"])

    def test_design_validation_reports_missing_tier(self) -> None:
        rotation = read_json(SAMPLE / "design" / "rotation_v1.json")
        rotation["entries"] = [
            entry
            for entry in rotation["entries"]
            if not (entry["species"] == "maple" and entry["tier"] == "autumn")
        ]
        rotation["rotation_version"] = "rot-missing-tier"
        path = self.root / "rotation-missing.json"
        write_json(path, rotation)
        bundle = load_design(
            SAMPLE / "design" / "planting_design.json",
            path,
        )
        codes = {issue["code"] for issue in bundle.issues}
        self.assertIn("D_TIER_NOT_IN_ROTATION", codes)
        z01 = next(zone for zone in bundle.zones if zone.zone_id == "Z01")
        self.assertTrue(
            any(
                item["species"] == "maple" and item["tier"] == "autumn"
                for item in z01.unresolved_requirements
            )
        )

    def test_query_reads_versioned_reasons(self) -> None:
        result = _run_cli(
            "query",
            "--store",
            str(self.store),
            "--rotation-version",
            "rot-v2",
            "--zone",
            "Z02",
        )
        payload = json.loads(result.stdout)
        self.assertEqual(payload["rotation_version"], "rot-v2")
        self.assertTrue(payload["shots"])
        self.assertTrue(all(shot["selection_reason"] for shot in payload["shots"]))


if __name__ == "__main__":
    unittest.main()
