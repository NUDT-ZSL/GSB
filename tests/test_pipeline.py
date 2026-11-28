from __future__ import annotations

import json
import shutil
import tempfile
import unittest
from pathlib import Path

import numpy as np

from ceramic_restoration.config import clone_config
from ceramic_restoration.generator import generate_sample
from ceramic_restoration.holes import extract_holes
from ceramic_restoration.io import load_mesh_descriptor
from ceramic_restoration.mesh import Mesh
from ceramic_restoration.service import RestorationService
from ceramic_restoration.verification import verify_latest


class PipelineTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.temp = tempfile.TemporaryDirectory(prefix="ceramic-restoration-test-")
        cls.root = Path(cls.temp.name)
        cls.sample_dir = cls.root / "sample"
        cls.artifacts_dir = cls.root / "artifacts"
        cls.config = clone_config()
        cls.config["sample"]["render_size"] = 128
        cls.config["rendering"]["supersample"] = 1
        generate_sample(cls.sample_dir, cls.config)
        cls.service = RestorationService(
            sample_dir=cls.sample_dir,
            artifacts_dir=cls.artifacts_dir,
        )
        cls.baseline = cls.service.bootstrap(cls.config)

    @classmethod
    def tearDownClass(cls) -> None:
        cls.temp.cleanup()

    def test_01_generator_and_hole_truth(self) -> None:
        truth = json.loads((self.sample_dir / "truth.json").read_text(encoding="utf-8"))
        vertices, faces, _ = load_mesh_descriptor(self.sample_dir / "scan_mesh.json")
        holes = extract_holes(Mesh(vertices, faces), sample_dir=self.sample_dir, truth=truth)
        self.assertEqual(len(holes), 2)
        truth_by_id = {
            record["hole_id"]: record["vertex_indices"]
            for record in truth["boundary_loops"]
        }
        for hole in holes:
            self.assertEqual(hole.vertex_indices, truth_by_id[hole.hole_id])
            self.assertGreater(hole.polygon_area, 0.0)
            self.assertGreater(hole.perimeter, 0.0)

    def test_02_baseline_is_watertight_and_records_match(self) -> None:
        summary = self.service.repository.latest_snapshot()["summary"]
        self.assertTrue(summary["mesh"]["watertight_after_stitch"])
        self.assertEqual(self.service.last_core.stitched.summary["residual_boundary_loop_count"], 0)
        self.assertGreater(
            self.service.last_core.stitched.summary["inserted_transition_vertex_count"],
            0,
        )
        payload = self.service.repository.published_payload()
        self.assertEqual(
            len(payload["patch_records"] if "patch_records" in payload else payload["patches"]),
            summary["sqlite_expectations"]["patch_record_count"],
        )
        self.assertEqual(len(payload["stitch_edges"]), summary["sqlite_expectations"]["stitch_edge_count"])
        self.assertEqual(len(payload["renders"]), 4)
        seam = {
            item["edge_id"]: item
            for item in self.service.last_core.diagnostics.items
            if item["kind"] == "boundary_seam"
        }
        for edge in self.service.last_core.stitched.edge_report:
            self.assertAlmostEqual(
                seam[edge["edge_id"]]["normal_angle_deg"],
                edge["normal_angle_deg"],
                places=9,
            )

    def test_03_incremental_recompute_is_local_and_exact(self) -> None:
        result = self.service.incremental_recompute(
            {
                "kind": "displacement_resolution",
                "region_id": "belly_spall",
                "operation_id": "belly-op-02",
                "resolution": 256,
            },
            label="test local recompute",
        )
        verification = result["local_full_verification"]
        self.assertTrue(verification["passed"])
        self.assertEqual(verification["max_displacement_delta"], 0.0)
        self.assertEqual(verification["max_normal_delta"], 0.0)
        self.assertEqual(result["affected_regions"], ["belly_spall"])
        self.assertEqual(result["reused_regions"], ["rim_notch"])
        self.assertTrue(result["reused_views"])

    def test_04_staged_edits_do_not_survive_recovery(self) -> None:
        before = self.service.repository.published_payload()
        self.service.stage_edit(
            {
                "kind": "displacement_resolution",
                "region_id": "rim_notch",
                "operation_id": "rim-op-02",
                "resolution": 64,
            }
        )
        self.assertTrue(self.service.state()["dirty"])
        restarted = RestorationService(
            sample_dir=self.sample_dir,
            artifacts_dir=self.artifacts_dir,
        )
        restarted_state = restarted.bootstrap()
        self.assertTrue(restarted_state["dirty"])
        recovered = restarted.recover()
        after = restarted.repository.published_payload()
        self.assertFalse(recovered["recovered_working_state"]["dirty"])
        self.assertEqual(recovered["recovered_working_state"]["staged_edits"], [])
        self.assertEqual(
            [(row["patch_id"], row["source_kind"], row["params_json"]) for row in before["patches"]],
            [(row["patch_id"], row["source_kind"], row["params_json"]) for row in after["patches"]],
        )
        self.assertEqual(
            [
                (
                    row["region_id"],
                    row["sequence"],
                    row["source_kind"],
                    row["map_resolution"],
                    row["params_json"],
                )
                for row in before["displacement_sources"]
            ],
            [
                (
                    row["region_id"],
                    row["sequence"],
                    row["source_kind"],
                    row["map_resolution"],
                    row["params_json"],
                )
                for row in after["displacement_sources"]
            ],
        )
        type(self).service = restarted

    def test_05_full_acceptance_verifier(self) -> None:
        verification = verify_latest(self.service)
        self.assertTrue(verification["passed"], verification["summary"])
        self.assertEqual(
            verification["summary"]["failed_check_ids"],
            [],
        )


if __name__ == "__main__":
    unittest.main()
