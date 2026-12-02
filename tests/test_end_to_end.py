from __future__ import annotations

import json
import tempfile
import unittest
from contextlib import redirect_stdout
from io import StringIO
from pathlib import Path

from petro_connectivity.cli import main
from petro_connectivity.config import load_config, validate_config
from petro_connectivity.errors import PetroError
from petro_connectivity.generator import generate_sample
from petro_connectivity.pipeline import analyze_sample
from petro_connectivity.snapshot import read_latest, read_snapshot


ROOT = Path(__file__).resolve().parent.parent


class EndToEndTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.config = load_config(ROOT / "configs" / "default_sample.json")
        generate_sample(self.config, self.root / "data")

    def tearDown(self) -> None:
        self.temp.cleanup()

    def test_two_round_verification_and_snapshot_history(self) -> None:
        first = analyze_sample(
            "CARB-001",
            3,
            1,
            self.root / "data",
            self.root / "snapshots",
        )
        second = analyze_sample(
            "CARB-001",
            5,
            2,
            self.root / "data",
            self.root / "snapshots",
        )

        first_report = first["connectivity_report"]
        self.assertEqual(first_report["route_count"], 3)
        self.assertEqual(first_report["expected_route_count"], 3)
        self.assertEqual(first["topology_diff_summary"]["missing_connection_count"], 1)
        self.assertEqual(first["topology_diff_summary"]["extra_connection_count"], 1)
        self.assertEqual(
            first["topology_diff_summary"]["endpoint_ownership_mismatch_count"], 2
        )
        self.assertEqual(len(first["breaks"]), 1)
        self.assertEqual(first["breaks"][0]["attribution"]["code"], "ORIGINAL_MASK_GAP")
        self.assertEqual(len(first["false_connections"]), 1)
        self.assertEqual(first["false_connections"][0]["attribution"]["code"], "NOISE_RESIDUE")
        self.assertEqual(first["false_connections"][0]["throat_ids"], ["T1", "T3"])
        self.assertEqual(first["morphology"]["removed_noise_pixels"], 1150)
        self.assertGreater(first["morphology"]["retained_linear_structure_pixels"], 4000)
        self.assertTrue(first["skeleton"]["contained"])
        self.assertTrue(first["skeleton"]["contained_in_original_mask"])
        self.assertTrue(first["skeleton"]["connectivity_preserved"])

        first_routes = {route["route_id"]: route for route in first_report["routes"]}
        self.assertTrue(first_routes["R1"]["connected"])
        self.assertTrue(first_routes["R2"]["connected"])
        self.assertFalse(first_routes["R3"]["connected"])
        self.assertEqual(first_routes["R1"]["connectivity_verdict"], "CONNECTED_WITH_FALSE_PATH")
        self.assertEqual(first_routes["R2"]["connectivity_verdict"], "CONNECTED_WITH_FALSE_PATH")
        self.assertFalse(first_report["usable_for_permeability_simulation"])

        second_report = second["connectivity_report"]
        self.assertEqual(second["previous_round"], 1)
        self.assertEqual(second["topology_diff_summary"]["extra_connection_count"], 0)
        self.assertEqual(second["morphology"]["residual_noise_pixels"], 0)
        second_routes = {route["route_id"]: route for route in second_report["routes"]}
        self.assertEqual(second_routes["R1"]["connectivity_verdict"], "CONNECTED_VALID")
        self.assertEqual(second_routes["R2"]["connectivity_verdict"], "CONNECTED_VALID")
        self.assertFalse(second_routes["R3"]["connected"])
        self.assertEqual(
            second["comparison_to_previous"]["changed_connection_count"], 2
        )
        self.assertEqual(
            second["comparison_to_previous"]["topology_event_changes"][
                "false_connections_removed"
            ],
            ["FC1"],
        )
        self.assertFalse(second_report["overall_verdict"].startswith("VALID"))

        snapshot_dir = self.root / "snapshots" / "CARB-001"
        for filename in (
            "denoised_mask.png",
            "skeleton.png",
            "topology_diff.json",
            "connectivity_report.json",
            "discontinuities.json",
            "diagnostic_overlay.png",
            "snapshot.json",
            "comparison_to_previous.json",
        ):
            self.assertTrue((snapshot_dir / "round_002" / filename).is_file())
        latest = read_latest(self.root / "snapshots", "CARB-001")
        self.assertEqual(latest["round"], 2)
        round_one = read_snapshot(self.root / "snapshots", "CARB-001", 1)
        self.assertEqual(round_one["route_conclusions"][0]["route_id"], "R1")
        self.assertEqual(
            round_one["route_conclusions"][0]["connectivity_verdict"],
            "CONNECTED_WITH_FALSE_PATH",
        )

        report_json = json.loads(
            (snapshot_dir / "round_002" / "connectivity_report.json").read_text(
                encoding="utf-8"
            )
        )
        self.assertEqual(len(report_json["routes"]), 3)

    def test_changed_fingerprint_cannot_reuse_sample_id(self) -> None:
        analyze_sample(
            "CARB-001",
            3,
            1,
            self.root / "data",
            self.root / "snapshots",
        )
        payload = self.config.to_dict()
        payload["seed"] = int(payload["seed"]) + 1
        generate_sample(
            validate_config(payload),
            self.root / "data",
        )
        with self.assertRaises(PetroError) as context:
            analyze_sample(
                "CARB-001",
                5,
                2,
                self.root / "data",
                self.root / "snapshots",
            )
        error = context.exception
        self.assertEqual(error.code, "E_SNAPSHOT")
        self.assertEqual(error.field_name, "sample_id")

    def test_cli_error_contracts(self) -> None:
        buffer = StringIO()
        with redirect_stdout(buffer):
            exit_code = main(
                ["generate", "--width", "32", "--data-root", str(self.root / "unused")]
            )
        self.assertEqual(exit_code, 2)
        payload = json.loads(buffer.getvalue())
        self.assertEqual(payload["error"]["code"], "E_PARAM")
        self.assertEqual(payload["error"]["field"], "width")

        buffer = StringIO()
        with redirect_stdout(buffer):
            exit_code = main(
                [
                    "analyze",
                    "--sample-id",
                    "CARB-001",
                    "--se-scale",
                    "4",
                    "--data-root",
                    str(self.root / "data"),
                    "--snapshot-root",
                    str(self.root / "snapshots_error"),
                ]
            )
        self.assertEqual(exit_code, 2)
        payload = json.loads(buffer.getvalue())
        self.assertEqual(payload["error"]["code"], "E_SE")
        self.assertEqual(payload["error"]["field"], "se_scale")
        self.assertEqual(payload["error"]["allowed"]["min"], 3)
        self.assertEqual(payload["error"]["allowed"]["max"], 15)


if __name__ == "__main__":
    unittest.main()
