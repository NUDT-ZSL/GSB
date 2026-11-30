"""End-to-end and unit checks for the deterministic workbench."""

from __future__ import annotations

import copy
import hashlib
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import numpy as np
from PIL import Image

from workbench import create_app
from workbench.conditioning import build_condition_tensor
from workbench.image_utils import image_pixel_sha256, load_rgb
from workbench.parser import parse_storyboard
from workbench.references import ReferenceResolver
from workbench.service import TaskService
from workbench.settings import build_paths, load_generation_config


ROOT = Path(__file__).resolve().parent.parent
CONFIG_PATH = ROOT / "data" / "config" / "generation.json"
SAMPLE_PATH = ROOT / "data" / "storyboards" / "rainy_rooftop.txt"
EDGE_PATH = ROOT / "data" / "storyboards" / "edge_cases.txt"


class ParserTests(unittest.TestCase):
    def test_missing_subject_and_duplicate_are_reported_without_dropping(self) -> None:
        parsed = parse_storyboard(EDGE_PATH.read_text(encoding="utf-8"), "edge")
        self.assertEqual(parsed["content_row_count"], 6)
        self.assertEqual(parsed["duplicate_shot_numbers"], [2])
        self.assertEqual(parsed["error_counts"]["SB001_MISSING_SUBJECT"], 1)
        self.assertEqual(parsed["error_counts"]["SB002_DUPLICATE_SHOT_NUMBER"], 2)
        missing = [
            error
            for error in parsed["errors"]
            if error["business_code"] == "SB001_MISSING_SUBJECT"
        ]
        self.assertEqual(missing[0]["ordinal"], 2)
        duplicate_errors = [
            error
            for error in parsed["errors"]
            if error["business_code"] == "SB002_DUPLICATE_SHOT_NUMBER"
        ]
        self.assertEqual(sorted(error["ordinal"] for error in duplicate_errors), [1, 2])


class ConditionTests(unittest.TestCase):
    def test_weight_change_changes_condition_tensor(self) -> None:
        config = load_generation_config(CONFIG_PATH)
        parsed = parse_storyboard(SAMPLE_PATH.read_text(encoding="utf-8"))
        resolver = ReferenceResolver(
            ROOT / "data" / "references", tuple(config["reference_size"])
        )
        shot = parsed["shots"][0]
        resolved = resolver.resolve_for_shot(shot)
        character = ReferenceResolver.load_reference(
            resolved["character_reference"]
        )
        style = ReferenceResolver.load_reference(
            resolver.resolve_style_reference()
        )
        first = build_condition_tensor(shot, character, style, config)

        changed = copy.deepcopy(config)
        changed["weights"] = {"text": 0.2, "reference": 0.65, "style": 0.15}
        second = build_condition_tensor(shot, character, style, changed)

        self.assertNotEqual(first["tensor_sha256"], second["tensor_sha256"])
        self.assertNotEqual(first["l2_norm"], second["l2_norm"])
        self.assertNotEqual(first["block_norms"], second["block_norms"])
        self.assertAlmostEqual(sum(second["weights_normalized"].values()), 1.0, places=7)


class ResumeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.config = load_generation_config(CONFIG_PATH)
        cls.storyboard = SAMPLE_PATH.read_text(encoding="utf-8")

    def _service(self, runtime_directory: str) -> TaskService:
        paths = build_paths(repository_root=ROOT, runtime_root=runtime_directory)
        return TaskService(self.config, paths, start_executor=False)

    def test_full_generation_and_interrupted_resume_are_identical(self) -> None:
        with tempfile.TemporaryDirectory() as full_directory, tempfile.TemporaryDirectory() as resume_directory:
            full_service = self._service(full_directory)
            full_task_id = full_service.submit(
                self.storyboard, seed=9127, storyboard_source="resume-test"
            )["task"]["id"]
            full_service.execute_task(full_task_id)

            resume_service = self._service(resume_directory)
            resume_task_id = resume_service.submit(
                self.storyboard, seed=9127, storyboard_source="resume-test"
            )["task"]["id"]
            self.assertEqual(full_task_id, resume_task_id)
            first_run = resume_service.execute_task(
                resume_task_id, interrupt_after=3
            )
            self.assertTrue(first_run["interrupted"])

            restarted_service = self._service(resume_directory)
            final = restarted_service.execute_task(resume_task_id)
            self.assertEqual(final["status"], "completed")

            full_output = Path(full_directory) / "outputs" / full_task_id
            resume_output = Path(resume_directory) / "outputs" / resume_task_id
            self.assertEqual(
                (full_output / "report.json").read_bytes(),
                (resume_output / "report.json").read_bytes(),
            )
            self.assertEqual(
                (full_output / "generation_log.json").read_bytes(),
                (resume_output / "generation_log.json").read_bytes(),
            )
            self.assertEqual(
                (full_output / "contact_sheet.png").read_bytes(),
                (resume_output / "contact_sheet.png").read_bytes(),
            )
            for frame_path in sorted((full_output / "frames").glob("*.png")):
                full_pixels = np.asarray(Image.open(frame_path))
                resumed_pixels = np.asarray(
                    Image.open(resume_output / "frames" / frame_path.name)
                )
                self.assertTrue(
                    np.array_equal(full_pixels, resumed_pixels),
                    f"pixel mismatch for {frame_path.name}",
                )
            for raw_path in sorted((full_output / "raw").glob("*.png")):
                self.assertEqual(
                    raw_path.read_bytes(),
                    (resume_output / "raw" / raw_path.name).read_bytes(),
                )

            report = json.loads((resume_output / "report.json").read_text())
            self.assertTrue(report["style"]["all_frames_in_constraints"])
            self.assertTrue(report["consistency"]["pass"])
            degradation_codes = {
                item["reason_code"]
                for item in report["references"]["degradations"]
            }
            self.assertEqual(
                degradation_codes,
                {"REFERENCE_INVALID_SIZE", "CHARACTER_REFERENCE_MISSING"},
            )
            for frame in report["generation"]["frames"]:
                raw_path = resume_output / frame["raw_artifact"]
                final_path = resume_output / frame["final_artifact"]
                with Image.open(raw_path) as raw_image:
                    self.assertEqual(
                        image_pixel_sha256(raw_image),
                        frame["raw_pixel_sha256"],
                    )
                with Image.open(final_path) as final_image:
                    self.assertEqual(
                        image_pixel_sha256(final_image),
                        frame["final_pixel_sha256"],
                    )

    def test_one_failed_shot_does_not_stop_other_shots(self) -> None:
        short_storyboard = "\n".join(
            [
                "镜头 1 | 特写 | 林默 | 推开铁门 | 天台 | 紧张",
                "镜头 2 | 中景 | 林默 | 握紧怀表 | 天台 | 警觉",
                "镜头 3 | 全景 | 苏晴 | 停在仓库门口 | 旧仓库 | 克制",
                "镜头 4 | 近景 | 陈岩 | 抬手指向走廊尽头 | 走廊 | 紧迫",
            ]
        )
        with tempfile.TemporaryDirectory() as runtime_directory:
            service = self._service(runtime_directory)
            task_id = service.submit(short_storyboard, seed=33)["task"]["id"]
            original = service._render_shot

            def flaky_render(task, shot, style_reference, config, resolver):
                if shot["ordinal"] == 1:
                    raise RuntimeError("injected decoder failure")
                return original(task, shot, style_reference, config, resolver)

            with patch.object(service, "_render_shot", side_effect=flaky_render):
                result = service.execute_task(task_id)
            self.assertEqual(result["status"], "completed_with_errors")
            report = service.get_report(task_id)
            self.assertEqual(report["conclusion"]["failed_shot_count"], 1)
            self.assertEqual(
                report["generation"]["failed_shots"][0]["shot_number"], 2
            )
            completed = [
                frame
                for frame in report["generation"]["frames"]
                if frame["status"] == "completed"
            ]
            self.assertEqual(len(completed), 3)


class ApiTests(unittest.TestCase):
    def test_async_submit_query_and_idempotence(self) -> None:
        storyboard = "\n".join(
            [
                "镜头 1 | 特写 | 林默 | 推开铁门 | 天台 | 紧张",
                "镜头 2 | 中景 | 林默 | 握紧怀表 | 天台 | 警觉",
            ]
        )
        with tempfile.TemporaryDirectory() as runtime_directory:
            app = create_app(
                config_path=CONFIG_PATH,
                runtime_root=runtime_directory,
                repository_root=ROOT,
                start_executor=True,
                recover_tasks=False,
            )
            client = app.test_client()
            index_response = client.get("/")
            self.assertEqual(index_response.status_code, 200)
            index_response.close()
            stylesheet_response = client.get("/static/workbench.css")
            self.assertEqual(stylesheet_response.status_code, 200)
            stylesheet_response.close()
            first = client.post(
                "/api/tasks",
                json={
                    "storyboard": storyboard,
                    "seed": 127,
                    "storyboard_source": "api-test",
                },
            )
            self.assertEqual(first.status_code, 202)
            task_id = first.json["task_id"]
            status = client.get(
                f"/api/tasks/{task_id}/wait?timeout=20"
            ).json
            self.assertEqual(status["status"], "completed")
            self.assertEqual(status["progress"]["completed"], 2)
            report = client.get(f"/api/tasks/{task_id}/report").json
            self.assertTrue(report["style"]["all_frames_in_constraints"])
            frame_response = client.get(status["links"]["frames"][0])
            self.assertEqual(frame_response.status_code, 200)
            frame_response.close()
            second = client.post(
                "/api/tasks",
                json={
                    "storyboard": storyboard,
                    "seed": 127,
                    "storyboard_source": "api-test",
                },
            )
            self.assertEqual(second.status_code, 200)
            self.assertEqual(second.json["task_id"], task_id)
            self.assertTrue(second.json["idempotent"])
            app.extensions["workbench_service"].shutdown()


if __name__ == "__main__":
    unittest.main()
