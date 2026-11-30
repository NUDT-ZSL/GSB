"""端到端与单元测试，使用标准库 unittest，无额外依赖。"""

from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path

from PIL import Image

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT / "scripts"))

from generate_sample_data import make_first_frame  # noqa: E402

from pet_motion import (
    ERR_FRAME_RANGE,
    ERR_NO_PET,
    ERR_STATE,
    ERR_TEXT_DIRECTION,
    GenerationConfig,
    PetMotionError,
    replay_from_log,
    run_generation,
)
from pet_motion.text_parser import parse_behavior_text
from pet_motion.vision import load_rgb, segment_pet

REPO_ROOT = Path(__file__).resolve().parents[1]

WALK_TEXT = "猫从坐姿起身向画面右侧行走并转头，持续8帧"


class PetMotionPipelineTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.image_path = self.root / "first.png"
        make_first_frame(seed=42).save(self.image_path)

    def tearDown(self) -> None:
        self.temp.cleanup()

    def _config(self, output: str, frames: int = 10, text: str = WALK_TEXT,
                seed: int = 42, step_length: float = 1.0) -> GenerationConfig:
        return GenerationConfig(
            image_path=str(self.image_path),
            behavior_text=text,
            seed=seed,
            num_frames=frames,
            step_length=step_length,
            output_dir=output,
        )

    def test_text_parser_direction_and_action(self) -> None:
        motion = parse_behavior_text(WALK_TEXT)
        self.assertEqual(motion.primary_action, "walk")
        self.assertEqual(motion.direction_word, "right")
        self.assertTrue(motion.turn_head)
        self.assertEqual(motion.duration_frames, 8)

    def test_missing_direction_raises_business_code(self) -> None:
        with self.assertRaises(PetMotionError) as context:
            parse_behavior_text("猫在房间里行走")
        self.assertEqual(context.exception.code, ERR_TEXT_DIRECTION)

    def test_no_pet_raises_business_code(self) -> None:
        blank = Image.new("RGB", (128, 128), color=(200, 200, 200))
        blank_path = self.root / "blank.png"
        blank.save(blank_path)
        with self.assertRaises(PetMotionError) as context:
            segment_pet(load_rgb(str(blank_path)))
        self.assertEqual(context.exception.code, ERR_NO_PET)

    def test_frame_range_validation_before_output(self) -> None:
        out_dir = self.root / "no_output"
        config = self._config(str(out_dir), frames=9999)
        with self.assertRaises(PetMotionError) as context:
            run_generation(config)
        self.assertEqual(context.exception.code, ERR_FRAME_RANGE)
        self.assertFalse(out_dir.exists())

    def test_deterministic_repeat_is_byte_identical(self) -> None:
        out_a = self.root / "run_a"
        out_b = self.root / "run_b"
        log_a = run_generation(self._config(str(out_a)))
        log_b = run_generation(self._config(str(out_b)))
        self.assertEqual(log_a["frame_checksums"], log_b["frame_checksums"])
        self.assertEqual(
            [s["latent"] for s in log_a["motion_states"]],
            [s["latent"] for s in log_b["motion_states"]],
        )
        for index, checksum in enumerate(log_a["frame_checksums"]):
            frame = load_rgb(str(out_a / f"frames/frame_{index:04d}.png"))
            self.assertEqual(
                hashlib_sha(frame.tobytes()), checksum
            )

    def test_direction_trajectory_and_appearance(self) -> None:
        output = self.root / "output"
        log = run_generation(self._config(str(output), frames=10))
        trajectory = log["metrics"]["trajectory_continuity"]
        appearance = log["metrics"]["appearance_preservation"]
        consistency = log["metrics"]["condition_consistency"]

        self.assertGreater(trajectory["direction_consistency"], 0.9)
        self.assertGreater(trajectory["monotonicity"], 0.8)
        self.assertGreaterEqual(trajectory["straightness"], 0.8)
        self.assertLessEqual(appearance["hist_distance_max"], 0.05)
        self.assertTrue(appearance["within_threshold"])
        self.assertGreaterEqual(consistency["match_score"], 0.75)
        self.assertFalse(consistency["low_confidence"])

    def test_replay_matches_log(self) -> None:
        output = self.root / "output"
        run_generation(self._config(str(output)))
        result = replay_from_log(str(output / "generation_log.json"))
        self.assertTrue(result["frame_checksums_match"])
        self.assertEqual(result["frames_replayed"], 10)

    def test_incremental_recompute_keeps_unchanged_frames(self) -> None:
        output = self.root / "output"
        first = run_generation(self._config(str(output), frames=8))
        initial_checksums = list(first["frame_checksums"])

        second = run_generation(self._config(str(output), frames=12))
        self.assertEqual(second["incremental"]["recompute_from_step"], 8)
        self.assertEqual(
            second["frame_checksums"][:8], initial_checksums
        )
        self.assertEqual(second["incremental"]["reused_steps"], 8)
        self.assertEqual(second["incremental"]["recomputed_steps"], 4)

    def test_text_change_triggers_full_recompute(self) -> None:
        output = self.root / "output"
        run_generation(self._config(str(output), frames=8))
        left_text = "狗缓慢向画面左侧行走，持续8帧"
        changed = run_generation(self._config(str(output), frames=8, text=left_text))
        self.assertEqual(changed["incremental"]["recompute_from_step"], 0)
        self.assertIn("全量重算", changed["incremental"]["range_note"])

    def test_corrupt_state_raises_state_error(self) -> None:
        output = self.root / "output"
        run_generation(self._config(str(output), frames=8))
        state = output / "incremental_state.json"
        state.write_text("{broken json", encoding="utf-8")
        with self.assertRaises(PetMotionError) as context:
            run_generation(self._config(str(output), frames=10))
        self.assertEqual(context.exception.code, ERR_STATE)

    def test_log_contains_required_sections(self) -> None:
        output = self.root / "output"
        log = run_generation(self._config(str(output), frames=6))
        for key in (
            "inputs",
            "input_signature",
            "parsed_text_motion",
            "condition_latent_summary",
            "motion_states",
            "metrics",
            "frame_checksums",
            "incremental",
        ):
            self.assertIn(key, log)
        with (output / "metrics_report.json").open(encoding="utf-8") as handle:
            report = json.load(handle)
        self.assertIn("flow_smoothness", report)
        self.assertIn("trajectory_continuity", report)


def hashlib_sha(payload: bytes) -> str:
    import hashlib

    return hashlib.sha256(payload).hexdigest()


if __name__ == "__main__":
    unittest.main()
