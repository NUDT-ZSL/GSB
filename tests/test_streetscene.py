"""End-to-end and regression tests for the streetscene package."""

from __future__ import annotations

import contextlib
import hashlib
import io
import json
import tempfile
import unittest
from pathlib import Path

import numpy as np

from streetscene.cli import main
from streetscene.coverage import build_coverage_report
from streetscene.builder import build_scene
from streetscene.parser import parse_file, parse_text
from streetscene.pipeline import run_pipeline
from streetscene.samples import (
    all_specs,
    generate_sample_pack,
    render_labels,
    render_sample_text,
)


class StreetsceneTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tempdir = tempfile.TemporaryDirectory()
        self.root = Path(self.tempdir.name)
        self.samples = self.root / "samples"
        generate_sample_pack(self.samples, 42)

    def tearDown(self) -> None:
        self.tempdir.cleanup()

    def test_truth_labels_validate_parser_builder_coverage(self) -> None:
        for spec in all_specs():
            text = render_sample_text(spec, 42)
            result = parse_text(
                text,
                source_path=f"{spec['sample_id']}.txt",
                seed=42,
                default_sample_id=spec["sample_id"],
            )
            build = build_scene(result, seed=42)
            labels = render_labels(spec, 42, f"{spec['sample_id']}.txt")
            coverage = build_coverage_report(result, build, truth=labels)
            self.assertTrue(coverage["truth_validation"]["passed"], spec["sample_id"])
            self.assertTrue(coverage["summary"]["all_described_elements_present"])
            self.assertEqual(build.scene["collision_check"]["overlapping_block_pairs_after_layout"], 0)
            self.assertTrue(build.scene["collision_check"]["passed"])
            if spec["expected_conflicts"]:
                self.assertEqual(len(coverage["conflicted_elements"]), len(spec["expected_conflicts"]))
                self.assertTrue(coverage["conflict_choice_trace_complete"])
                for trace in coverage["conflicted_elements"]:
                    self.assertGreaterEqual(len(trace["all_variants_preserved"]), 2)
                    self.assertIsNotNone(trace["selected_variant_id"])
                    self.assertIsNotNone(trace["realized_scene_value"])

    def test_unnamed_prior_reference_keeps_interval_conflict(self) -> None:
        text = (
            "访谈编号: plain\n"
            "街道走向: 东西向\n"
            "描述: 南侧沿街有三到四层连续砖楼，进深8到10米，面宽12到15米。\n"
            "描述: 同一栋楼另一户说进深5到6米，层数五到六层。\n"
            "描述: 街道宽度4到6米。\n"
        )
        result = parse_text(
            text,
            source_path="plain.txt",
            seed=7,
            default_sample_id="plain",
        )
        buildings = [item for item in result.elements if item.kind == "building"]
        self.assertEqual(len(buildings), 1)
        self.assertEqual(buildings[0].element_id, "B001")
        self.assertEqual({conflict.parameter for conflict in result.conflicts}, {"depth_m", "floors"})
        self.assertTrue(all(len(conflict.variants) == 2 for conflict in result.conflicts))
        self.assertTrue(all(conflict.selected_variant_id for conflict in result.conflicts))

    def test_end_to_end_artifacts_and_reference(self) -> None:
        output = self.root / "out"
        truth = self.samples / "labels" / "sample_interval_conflict.json"
        report = run_pipeline(
            self.samples / "sample_interval_conflict.txt",
            output,
            seed=42,
            view_order=["north", "south", "east"],
            width=64,
            height=48,
            fov_deg=60.0,
            near_clip_m=0.1,
            far_clip_m=500.0,
            depth_threshold_m=0.25,
            min_region_pixels=3,
            truth_path=truth,
        )
        self.assertTrue(report["truth_validation"]["passed"])
        self.assertTrue(report["reference_verification"]["passed"])
        self.assertTrue(report["reference_verification"]["all_views_depth_match"])
        self.assertEqual(report["reference_verification"]["max_abs_depth_difference_m"], 0.0)
        self.assertEqual(report["reference_verification"]["multiview_region_iou"], 1.0)
        for relative in (
            "scene.json",
            "blocks.json",
            "space_elements.json",
            "conflicts.json",
            "coverage.json",
            "consistency.json",
            "reference_report.json",
            "views/cameras.json",
            "views/north/color.png",
            "views/north/depth.npy",
            "views/north/depth_metadata.json",
            "reference/depth/north.npy",
        ):
            self.assertTrue((output / relative).is_file(), relative)
        coverage = json.loads((output / "coverage.json").read_text(encoding="utf-8"))
        self.assertEqual(len(coverage["conflicted_elements"]), 2)
        for view in ("north", "south", "east"):
            depth = np.load(output / "views" / view / "depth.npy")
            mask = np.load(output / "views" / view / "valid_mask.npy")
            self.assertEqual(depth.dtype, np.float32)
            self.assertGreater(int(mask.sum()), 0)
            self.assertTrue(np.all(depth[mask] <= 500.0))

    def test_same_seed_is_byte_reproducible(self) -> None:
        first = self.root / "repro_a"
        second = self.root / "repro_b"
        kwargs = dict(
            seed=77,
            view_order=["north", "south"],
            width=48,
            height=32,
            fov_deg=60.0,
            near_clip_m=0.1,
            far_clip_m=500.0,
            depth_threshold_m=0.25,
            min_region_pixels=3,
            truth_path=self.samples / "labels" / "sample_clean.json",
        )
        run_pipeline(self.samples / "sample_clean.txt", first, **kwargs)
        run_pipeline(self.samples / "sample_clean.txt", second, **kwargs)
        first_files = sorted(
            str(path.relative_to(first)) for path in first.rglob("*") if path.is_file()
        )
        second_files = sorted(
            str(path.relative_to(second)) for path in second.rglob("*") if path.is_file()
        )
        self.assertEqual(first_files, second_files)
        for relative in first_files:
            self.assertEqual(
                _sha256(first / relative),
                _sha256(second / relative),
                relative,
            )

    def test_batch_parse_failure_does_not_stop_other_inputs(self) -> None:
        batch = self.root / "batch_inputs"
        batch.mkdir()
        good = batch / "good.txt"
        bad = batch / "bad.txt"
        good.write_text(
            (self.samples / "sample_clean.txt").read_text(encoding="utf-8"),
            encoding="utf-8",
        )
        bad.write_text("这里只是闲聊，没有可识别的空间描述。\n", encoding="utf-8")
        output = self.root / "batch_out"
        stdout = io.StringIO()
        with contextlib.redirect_stdout(stdout):
            code = main(
                [
                    "run",
                    str(good),
                    str(bad),
                    "--output-dir",
                    str(output),
                    "--seed",
                    "5",
                    "--views",
                    "north,south",
                    "--width",
                    "48",
                    "--height",
                    "32",
                ]
            )
        self.assertEqual(code, 4)
        batch_report = json.loads((output / "batch_report.json").read_text(encoding="utf-8"))
        self.assertEqual(batch_report["business_error_code"], "E_PARTIAL_PARSE_FAILURE")
        self.assertEqual(len(batch_report["samples"]), 1)
        self.assertEqual(len(batch_report["failures"]), 1)
        self.assertEqual(batch_report["failures"][0]["error_code"], "E_NO_DESCRIPTIONS")
        self.assertTrue((output / batch_report["samples"][0]["artifacts_dir"] / "scene.json").is_file())
        summary = json.loads(stdout.getvalue())
        self.assertEqual(summary["exit_code"], 4)

    def test_cli_business_error_codes(self) -> None:
        stdout = io.StringIO()
        with contextlib.redirect_stdout(stdout):
            missing_code = main(["run", "--output-dir", str(self.root / "missing")])
        self.assertEqual(missing_code, 2)
        missing = json.loads((self.root / "missing" / "run_error.json").read_text(encoding="utf-8"))
        self.assertEqual(missing["business_error_code"], "E_INPUT_MISSING")

        stdout = io.StringIO()
        with contextlib.redirect_stdout(stdout):
            view_code = main(
                [
                    "run",
                    str(self.samples / "sample_clean.txt"),
                    "--output-dir",
                    str(self.root / "view_error"),
                    "--views",
                    "north,not-a-view",
                ]
            )
        self.assertEqual(view_code, 3)
        view_error = json.loads((self.root / "view_error" / "run_error.json").read_text(encoding="utf-8"))
        self.assertEqual(view_error["business_error_code"], "E_VIEW_NAME_INVALID")

        stdout = io.StringIO()
        with contextlib.redirect_stdout(stdout):
            range_code = main(
                [
                    "run",
                    str(self.samples / "sample_clean.txt"),
                    "--output-dir",
                    str(self.root / "range_error"),
                    "--width",
                    "8",
                ]
            )
        self.assertEqual(range_code, 3)
        range_error = json.loads((self.root / "range_error" / "run_error.json").read_text(encoding="utf-8"))
        self.assertEqual(range_error["business_error_code"], "E_VIEW_WIDTH_OUT_OF_RANGE")


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(65536), b""):
            digest.update(chunk)
    return digest.hexdigest()


if __name__ == "__main__":
    unittest.main()

