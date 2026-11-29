from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

import numpy as np

from ceramic_workbench.generator import generate_sample, save_generated_sample
from ceramic_workbench.io import InputValidationError, load_generated_workspace, load_light_bundle
from ceramic_workbench.reporting import (
    ReportValidationError,
    build_report,
    load_report,
    save_region_csv,
    save_report,
)
from ceramic_workbench.workbench import WorkbenchSession


class ReportingAndIoTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.temp = tempfile.TemporaryDirectory()
        cls.root = Path(cls.temp.name)
        cls.sample = generate_sample(42)
        cls.workspace_root = save_generated_sample(cls.sample, cls.root / "sample")
        cls.session = WorkbenchSession.from_generated(cls.sample)
        cls.session.update_recipe(2, [63.0, -10.0, 2.0])
        cls.report = build_report(cls.session)

    @classmethod
    def tearDownClass(cls) -> None:
        cls.temp.cleanup()

    def test_report_readback_and_separate_actions(self) -> None:
        path = save_report(self.report, self.root / "report.json")
        loaded = load_report(path)
        self.assertEqual(loaded["schema"], self.report["schema"])
        self.assertEqual(len(loaded["regions"]), 6)
        self.assertIsInstance(loaded["rework_list"], list)
        self.assertIsInstance(loaded["reshoot_list"], list)
        self.assertTrue(all("region_id" in item for item in loaded["rework_list"]))
        self.assertTrue(loaded["verification"]["ok"])
        self.assertEqual(
            [item["rank"] for item in loaded["over_limit_ranking"]],
            list(range(1, len(loaded["over_limit_ranking"]) + 1)),
        )

    def test_csv_export(self) -> None:
        path = save_region_csv(self.report, self.root / "regions.csv")
        text = path.read_text(encoding="utf-8-sig")
        self.assertIn("delta_e_00", text)
        self.assertIn("天青", text)
        self.assertEqual(len(text.strip().splitlines()), 7)

    def test_invalid_report_rejected(self) -> None:
        path = self.root / "invalid.json"
        path.write_text(json.dumps({"schema": "wrong"}), encoding="utf-8")
        with self.assertRaises(ReportValidationError):
            load_report(path)

    def test_workspace_roundtrip(self) -> None:
        workspace = load_generated_workspace(self.workspace_root)
        self.assertEqual(workspace.sample_id, self.sample.sample_id)
        self.assertEqual(workspace.region_mask.shape, self.sample.region_mask.shape)

    def test_missing_light_has_business_message(self) -> None:
        paths = {
            "warm": self.workspace_root / "images" / "warm.png",
            "cool": self.workspace_root / "images" / "cool.png",
        }
        with self.assertRaises(InputValidationError) as caught:
            load_light_bundle(paths)
        self.assertIn("缺失光源图", str(caught.exception))
        self.assertIn("中性光", str(caught.exception))

    def test_mask_size_mismatch_has_business_message(self) -> None:
        from PIL import Image

        bad_mask = self.root / "bad_mask.png"
        Image.fromarray(np.zeros((10, 10), dtype=np.uint8)).save(bad_mask)
        paths = {name: self.workspace_root / "images" / f"{name}.png" for name in ("warm", "cool", "neutral")}
        with self.assertRaises(InputValidationError) as caught:
            load_light_bundle(paths, object_mask_path=bad_mask)
        self.assertIn("尺寸不符", str(caught.exception))


if __name__ == "__main__":
    unittest.main()

