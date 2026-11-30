from __future__ import annotations

import contextlib
import io
import json
import tempfile
import unittest
from pathlib import Path

from generate_samples import generate
from ui_recovery.class_dictionary import load_category_dictionary
from ui_recovery.cli import main
from ui_recovery.config import load_config
from ui_recovery.errors import BusinessError, E_CLASS_DICTIONARY
from ui_recovery.evaluation import evaluate_predictions
from ui_recovery.geometry import iou
from ui_recovery.pipeline import recover_directory
from ui_recovery.versions import find_cross_version_conflicts


class EngineAcceptanceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.temp = tempfile.TemporaryDirectory()
        cls.root = Path(cls.temp.name)
        generate(cls.root)
        cls.config = load_config(cls.root / "config.json")
        cls.dictionary = load_category_dictionary(cls.root / "classes.json")
        cls.result = recover_directory(
            cls.root / "images",
            cls.dictionary,
            cls.config,
            output_path=cls.root / "result.json",
        )

    @classmethod
    def tearDownClass(cls) -> None:
        cls.temp.cleanup()

    def test_detection_categories_states_and_groups(self) -> None:
        metrics = evaluate_predictions(self.result, str(self.root / "truth.json"))
        self.assertGreaterEqual(metrics["recall_at_iou"], 0.98)
        self.assertGreaterEqual(metrics["mean_matched_iou"], 0.85)
        self.assertGreaterEqual(metrics["category_accuracy"], 0.95)
        self.assertGreaterEqual(metrics["state_exact_accuracy"], 0.95)
        self.assertEqual(metrics["row_pair_accuracy"], 1.0)
        for image in self.result["images"]:
            self.assertEqual(len(image["controls"]), 16)
            for row in image["rows"]:
                self.assertEqual(
                    row["category_sequence"],
                    [
                        next(c for c in image["controls"] if c["id"] == control_id)["category"]
                        for control_id in row["control_ids"]
                    ],
                )
                row_controls = [c for c in image["controls"] if c["id"] in row["control_ids"]]
                self.assertTrue(row_controls)
                self.assertTrue(all(c["row_id"] == row["id"] for c in row_controls))
                self.assertTrue(all(c["group_id"] == row["group_id"] for c in row_controls))

    def test_scale_normalized_boxes_match(self) -> None:
        images = {image["image"]: image for image in self.result["images"]}
        pairs = [
            ("form_light_100.png", "form_light_150.png"),
            ("form_dark_100.png", "form_dark_150.png"),
        ]
        for low_name, high_name in pairs:
            low = images[low_name]["controls"]
            high = images[high_name]["controls"]
            matched: list[float] = []
            for control in low:
                best = max(iou(control["bbox_normalized"], item["bbox_normalized"]) for item in high)
                matched.append(best)
            self.assertGreaterEqual(min(matched), 0.66)
            self.assertGreaterEqual(sum(matched) / len(matched), 0.86)

    def test_adhesion_and_hover(self) -> None:
        for image in self.result["images"]:
            touched = [
                control
                for control in image["controls"]
                if control["category"] == "button"
                and control["candidate"]["adjacency_split"]
                and control["bbox"][1] > int(image["height"] * 0.45)
            ]
            self.assertGreaterEqual(len(touched), 2)
            for control in touched:
                self.assertGreaterEqual(control["candidate"]["split_area_coverage"], 0.86)
            hovered = [control for control in image["controls"] if control["overlay"]["estimated_alpha"] > 0]
            self.assertTrue(hovered)
            self.assertTrue(any(0.20 <= control["overlay"]["estimated_alpha"] <= 0.40 for control in hovered))

    def test_missing_dictionary_category_is_business_error(self) -> None:
        broken = json.loads((self.root / "classes.json").read_text(encoding="utf-8"))
        broken["classes"] = [item for item in broken["classes"] if item["name"] != "checkbox"]
        path = self.root / "broken_classes.json"
        path.write_text(json.dumps(broken), encoding="utf-8")
        with self.assertRaises(BusinessError) as raised:
            load_category_dictionary(path)
        self.assertEqual(raised.exception.code, E_CLASS_DICTIONARY)

    def test_conflicts_are_reported_not_resolved_silently(self) -> None:
        images = [
            {
                "image": "sample_light_100.png",
                "screen": "sample",
                "theme": "light",
                "scale": 1.0,
                "controls": [
                    {
                        "id": "a",
                        "category": "button",
                        "bbox_normalized": [0.1, 0.1, 0.2, 0.05],
                        "states": {"enabled": True, "disabled": False, "selected": False, "focused": False},
                    }
                ],
            },
            {
                "image": "sample_dark_150.png",
                "screen": "sample",
                "theme": "dark",
                "scale": 1.5,
                "controls": [
                    {
                        "id": "b",
                        "category": "input",
                        "bbox_normalized": [0.1, 0.1, 0.2, 0.05],
                        "states": {"enabled": False, "disabled": True, "selected": False, "focused": True},
                    }
                ],
            },
        ]
        conflicts = find_cross_version_conflicts(images, self.config)
        kinds = {(item["kind"], item.get("state")) for item in conflicts}
        self.assertIn(("category", None), kinds)
        self.assertIn(("state", "enabled"), kinds)
        self.assertIn(("state", "focused"), kinds)
        self.assertTrue(images[0]["controls"][0]["conflicts"])

    def test_cli_missing_image_directory_code(self) -> None:
        stderr = io.StringIO()
        with contextlib.redirect_stderr(stderr):
            code = main(
                [
                    "--images",
                    str(self.root / "does-not-exist"),
                    "--classes",
                    str(self.root / "classes.json"),
                    "--output",
                    str(self.root / "out.json"),
                ]
            )
        self.assertNotEqual(code, 0)
        payload = json.loads(stderr.getvalue())
        self.assertEqual(payload["error"]["code"], "UI-E001")

    def test_image_size_limit_is_business_error(self) -> None:
        limited = load_config(self.root / "config.json")
        limited["limits"]["max_pixels"] = 100
        with self.assertRaises(BusinessError) as raised:
            recover_directory(self.root / "images", self.dictionary, limited)
        self.assertEqual(raised.exception.code, "UI-E003")

    def test_cli_missing_dictionary_category_code(self) -> None:
        broken = json.loads((self.root / "classes.json").read_text(encoding="utf-8"))
        broken["classes"] = [item for item in broken["classes"] if item["name"] != "dropdown"]
        path = self.root / "cli_broken_classes.json"
        path.write_text(json.dumps(broken), encoding="utf-8")
        stderr = io.StringIO()
        with contextlib.redirect_stderr(stderr):
            code = main(
                [
                    "--images",
                    str(self.root / "images"),
                    "--classes",
                    str(path),
                    "--output",
                    str(self.root / "out.json"),
                ]
            )
        self.assertNotEqual(code, 0)
        self.assertEqual(json.loads(stderr.getvalue())["error"]["code"], "UI-E002")


if __name__ == "__main__":
    unittest.main()
