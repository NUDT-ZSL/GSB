"""Acceptance-oriented tests for the offline voice-to-face pipeline."""

from __future__ import annotations

import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import numpy as np

from voice_face.annotations import load_phoneme_intervals, map_intervals_to_frames
from voice_face.assets import load_character_asset, load_viseme_table
from voice_face.audio import analyze_audio, correct_octave_jumps
from voice_face.config import GenerationConfig
from voice_face.errors import BusinessError
from voice_face.generation import _constrain_to_bounds
from voice_face.pipeline import (
    DEFAULT_ASSET_PATH,
    DEFAULT_VISEME_PATH,
    execute_clip,
    generate_clip,
)
from voice_face.runner import run_batch
from voice_face.snapshot import load_snapshot, replay_snapshot


ROOT = Path(__file__).resolve().parent.parent
ASSETS = ROOT / "assets"
AUDIO = ASSETS / "audio"
PHONEMES = ASSETS / "phonemes"


class AssetValidationTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.asset = json.loads(DEFAULT_ASSET_PATH.read_text(encoding="utf-8"))
        self.temp_path = Path(self.temp.name) / "asset.json"

    def _write(self) -> Path:
        self.temp_path.write_text(
            json.dumps(self.asset, ensure_ascii=False), encoding="utf-8"
        )
        return self.temp_path

    def test_valid_asset(self) -> None:
        asset = load_character_asset(DEFAULT_ASSET_PATH)
        self.assertEqual(asset.vertex_count, 16)
        self.assertIn("jaw_open", asset.components)
        self.assertEqual(asset.components["jaw_open"].maximum, 1.2)

    def test_missing_component_is_e_asset_with_name(self) -> None:
        self.asset["blendshapes"] = [
            component
            for component in self.asset["blendshapes"]
            if component["name"] != "jaw_open"
        ]
        with self.assertRaises(BusinessError) as caught:
            load_character_asset(self._write())
        self.assertEqual(caught.exception.code, "E_ASSET")
        self.assertEqual(caught.exception.component, "jaw_open")

    def test_inverted_bounds_is_e_asset_with_name(self) -> None:
        for component in self.asset["blendshapes"]:
            if component["name"] == "mouth_wide":
                component["min"], component["max"] = 1.2, 0.0
        with self.assertRaises(BusinessError) as caught:
            load_character_asset(self._write())
        self.assertEqual(caught.exception.code, "E_ASSET")
        self.assertEqual(caught.exception.component, "mouth_wide")

    def test_vertex_dimension_is_e_asset_with_name(self) -> None:
        for component in self.asset["blendshapes"]:
            if component["name"] == "smile":
                component["deltas"] = [
                    delta[:2] for delta in component["deltas"]
                ]
        with self.assertRaises(BusinessError) as caught:
            load_character_asset(self._write())
        self.assertEqual(caught.exception.code, "E_ASSET")
        self.assertEqual(caught.exception.component, "smile")


class AnalysisTests(unittest.TestCase):
    def test_f0_octave_correction(self) -> None:
        raw = np.asarray([220.0, 220.0, 440.0, 220.0, 220.0, 110.0, 220.0])
        voiced = np.ones(raw.size, dtype=bool)
        corrected, count = correct_octave_jumps(raw, voiced, 60.0, 500.0)
        np.testing.assert_allclose(corrected, np.full(raw.size, 220.0))
        self.assertEqual(count, 2)

    def test_energy_f0_and_voice_decision(self) -> None:
        features = analyze_audio(
            AUDIO / "bright_focus.wav", GenerationConfig()
        )
        self.assertGreater(int(features.voiced.sum()), 10)
        self.assertGreater(float(features.rms.max()), 0.1)
        self.assertTrue(np.all(features.f0_hz[~features.voiced] == 0.0))

    def test_boundary_frame_energy_split(self) -> None:
        config = GenerationConfig()
        features = analyze_audio(AUDIO / "bright_focus.wav", config)
        intervals, digest = load_phoneme_intervals(
            PHONEMES / "bright_focus.json", features.duration_sec
        )
        frame_map = map_intervals_to_frames(
            intervals,
            features.samples,
            features.sample_rate,
            features.hop_samples,
            features.frame_count,
            PHONEMES / "bright_focus.json",
            digest,
        )
        self.assertGreater(len(frame_map.boundary_frames), 0)
        for frame_index in frame_map.boundary_frames:
            weights = frame_map.weights_by_name[frame_index]
            self.assertGreaterEqual(len(weights), 2)
            self.assertAlmostEqual(sum(weights.values()), 1.0, places=9)
        for interval in frame_map.intervals:
            self.assertGreater(len(frame_map.interval_frames[interval.index]), 0)
        short_t = next(
            interval for interval in intervals if interval.phoneme == "T"
        )
        t_frames = frame_map.interval_frames[short_t.index]
        self.assertGreaterEqual(len(t_frames), 1)
        self.assertLessEqual(len(t_frames), 5)


class GenerationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.asset = load_character_asset(DEFAULT_ASSET_PATH)
        cls.visemes = load_viseme_table(DEFAULT_VISEME_PATH)

    def _execute(self, clip: str, config: GenerationConfig, emotion: str):
        return execute_clip(
            AUDIO / f"{clip}.wav",
            PHONEMES / f"{clip}.json",
            emotion,
            config,
            self.asset,
            self.visemes,
        )

    def test_fixed_seed_is_exactly_reproducible(self) -> None:
        config = GenerationConfig(seed=777, steps=9)
        first = self._execute("calm_greeting", config, "neutral")
        second = self._execute("calm_greeting", config, "neutral")
        self.assertEqual(first.parameters_payload, second.parameters_payload)
        self.assertEqual(first.deformation_payload, second.deformation_payload)
        self.assertEqual(first.parameter_sha256, second.parameter_sha256)

    def test_seed_and_emotion_change_output(self) -> None:
        base = self._execute(
            "calm_greeting", GenerationConfig(seed=10), "neutral"
        )
        other_seed = self._execute(
            "calm_greeting", GenerationConfig(seed=11), "neutral"
        )
        other_emotion = self._execute(
            "calm_greeting", GenerationConfig(seed=10), "happy"
        )
        self.assertNotEqual(
            base.parameters_payload["params_per_frame"],
            other_seed.parameters_payload["params_per_frame"],
        )
        self.assertNotEqual(
            base.parameters_payload["params_per_frame"],
            other_emotion.parameters_payload["params_per_frame"],
        )

    def test_smoothing_protects_plosives_and_energy_transients(self) -> None:
        result = self._execute(
            "bright_focus", GenerationConfig(), "happy"
        )
        t_frames = [
            index
            for index, name in enumerate(result.frame_map.primary_names)
            if name == "T"
        ]
        self.assertGreater(len(t_frames), 0)
        self.assertTrue(
            all(result.generated.protected_frames[index] for index in t_frames)
        )
        self.assertGreater(int(result.generated.protected_frames.sum()), 0)

    def test_extreme_energy_clamps_and_excludes_frames(self) -> None:
        result = self._execute(
            "extreme_peak", GenerationConfig(), "angry"
        )
        clipped = np.flatnonzero(result.generated.clipped_frames)
        self.assertGreater(clipped.size, 0)
        jaw_max = self.asset.components["jaw_open"].maximum
        np.testing.assert_allclose(
            result.generated.mouth_openness()[clipped], jaw_max
        )
        for column, name in enumerate(result.generated.components):
            component = self.asset.components[name]
            values = result.generated.params[:, column]
            self.assertTrue(
                np.all(values >= component.minimum)
                and np.all(values <= component.maximum)
            )
        for segment in result.verification.low_segments:
            self.assertEqual(
                segment["eligible_frame_count"],
                segment["frame_count"] - segment["excluded_frame_count"],
            )

    def test_out_of_range_values_use_neighbor_interpolation(self) -> None:
        raw = np.zeros((5, 4), dtype=np.float64)
        jaw_column = list(self.asset.components).index("jaw_open")
        raw[:, jaw_column] = [0.50, 2.00, 0.40, -0.20, 0.55]
        constrained = _constrain_to_bounds(raw, self.asset)
        self.assertAlmostEqual(constrained[1, jaw_column], 0.45, places=10)
        self.assertAlmostEqual(constrained[3, jaw_column], 0.475, places=10)
        self.assertTrue(
            np.all(constrained[:, jaw_column] >= 0.0)
            and np.all(
                constrained[:, jaw_column]
                <= self.asset.components["jaw_open"].maximum
            )
        )

    def test_whole_silence_is_neutral_and_not_scored(self) -> None:
        result = self._execute(
            "silence", GenerationConfig(), "neutral"
        )
        self.assertTrue(np.all(result.generated.silent_frames))
        np.testing.assert_allclose(result.generated.params, 0.0)
        self.assertEqual(result.verification.low_segments, [])
        self.assertGreater(len(result.verification.skipped_segments), 0)

    def test_independent_phoneme_score_calculation(self) -> None:
        config = GenerationConfig(low_score_threshold=0.99)
        result = self._execute("long_vowel", config, "sad")
        openness = result.generated.mouth_openness()
        width = result.generated.mouth_width()
        self.assertGreater(len(result.verification.all_scores), 0)
        self.assertGreater(len(result.verification.low_segments), 0)
        for segment in result.verification.all_scores:
            interval = result.frame_map.intervals[segment["annotation_index"]]
            frames = np.asarray(
                result.frame_map.interval_frames[interval.index], dtype=int
            )
            eligible = frames[
                ~(
                    result.generated.clipped_frames[frames]
                    | result.generated.silent_frames[frames]
                )
            ]
            if eligible.size == 0:
                continue
            entry = self.visemes.require(interval.phoneme)
            actual_open = float(np.mean(openness[eligible]))
            actual_width = float(np.mean(width[eligible]))

            def interval_score(value: float, bounds: tuple[float, float]) -> float:
                lower, upper = bounds
                span = upper - lower
                if value < lower:
                    distance = (lower - value) / span
                elif value > upper:
                    distance = (value - upper) / span
                else:
                    distance = 0.0
                return max(0.0, 1.0 - min(1.0, distance))

            expected = 0.5 * interval_score(
                actual_open, entry.openness
            ) + 0.5 * interval_score(actual_width, entry.width)
            self.assertAlmostEqual(segment["score"], expected, places=8)


class SnapshotAndBatchTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.asset = load_character_asset(DEFAULT_ASSET_PATH)
        cls.visemes = load_viseme_table(DEFAULT_VISEME_PATH)

    def test_snapshot_replay_is_identical_and_tamper_is_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            first = root / "first"
            second = root / "second"
            generate_clip(
                AUDIO / "calm_greeting.wav",
                PHONEMES / "calm_greeting.json",
                "neutral",
                first,
                config=GenerationConfig(seed=1234, steps=7),
                asset=self.asset,
                visemes=self.visemes,
            )
            replay_snapshot(
                first / "snapshot.json",
                AUDIO,
                PHONEMES,
                second,
                asset=self.asset,
                visemes=self.visemes,
            )
            self.assertEqual(
                (first / "parameters.json").read_bytes(),
                (second / "parameters.json").read_bytes(),
            )
            self.assertEqual(
                (first / "deformation.json").read_bytes(),
                (second / "deformation.json").read_bytes(),
            )
            self.assertEqual(
                (first / "snapshot.json").read_bytes(),
                (second / "snapshot.json").read_bytes(),
            )

            document = json.loads(
                (first / "snapshot.json").read_text(encoding="utf-8")
            )
            document["payload"]["seed"] = 999
            tampered = root / "tampered.json"
            tampered.write_text(
                json.dumps(document, ensure_ascii=False), encoding="utf-8"
            )
            with self.assertRaises(BusinessError) as caught:
                load_snapshot(tampered)
            self.assertEqual(caught.exception.code, "E_SNAPSHOT")

    def test_batch_continues_after_one_clip_failure(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            audio_dir = root / "audio"
            annotation_dir = root / "phonemes"
            audio_dir.mkdir()
            annotation_dir.mkdir()
            shutil.copyfile(
                AUDIO / "calm_greeting.wav", audio_dir / "calm_greeting.wav"
            )
            shutil.copyfile(
                AUDIO / "bright_focus.wav", audio_dir / "bright_focus.wav"
            )
            shutil.copyfile(
                PHONEMES / "calm_greeting.json",
                annotation_dir / "calm_greeting.json",
            )
            emotion = root / "emotions.csv"
            emotion.write_text(
                "clip,emotion\ncalm_greeting,neutral\nbright_focus,happy\n",
                encoding="utf-8",
            )
            output = root / "output"
            summary = run_batch(
                audio_dir,
                annotation_dir,
                emotion,
                output,
                config=GenerationConfig(seed=555),
                asset=self.asset,
                visemes=self.visemes,
            )
            self.assertEqual(summary["status"], "partial_failure")
            self.assertEqual(summary["counts"]["ok"], 1)
            self.assertEqual(summary["counts"]["failed"], 1)
            missing = next(
                result
                for result in summary["results"]
                if result["clip"] == "bright_focus"
            )
            self.assertEqual(missing["code"], "E_INPUT")
            self.assertTrue((output / "summary.json").is_file())

    def test_batch_asset_failure_has_component_and_no_clip_output(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            broken = root / "broken_asset.json"
            value = json.loads(DEFAULT_ASSET_PATH.read_text(encoding="utf-8"))
            for component in value["blendshapes"]:
                if component["name"] == "jaw_open":
                    component["min"] = 2.0
                    component["max"] = 0.0
            broken.write_text(
                json.dumps(value, ensure_ascii=False), encoding="utf-8"
            )
            output = root / "output"
            summary = run_batch(
                AUDIO,
                PHONEMES,
                ASSETS / "emotion_labels.csv",
                output,
                config=GenerationConfig(),
                asset_path=broken,
                viseme_path=DEFAULT_VISEME_PATH,
            )
            self.assertEqual(summary["status"], "failed")
            self.assertEqual(summary["code"], "E_ASSET")
            self.assertEqual(summary["component"], "jaw_open")
            self.assertTrue(all(row["code"] == "E_ASSET" for row in summary["results"]))
            self.assertFalse((output / "clips").exists())


class CliTests(unittest.TestCase):
    def test_cli_batch_and_snapshot_replay(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            batch_out = root / "batch"
            replay_out = root / "replay"
            batch = subprocess.run(
                [
                    sys.executable,
                    "-m",
                    "voice_face",
                    "--audio-dir",
                    str(AUDIO),
                    "--annotation-dir",
                    str(PHONEMES),
                    "--emotion-file",
                    str(ASSETS / "emotion_labels.csv"),
                    "--output-dir",
                    str(batch_out),
                    "--seed",
                    "42",
                    "--steps",
                    "10",
                ],
                cwd=ROOT,
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(batch.returncode, 0, batch.stderr + batch.stdout)
            replay = subprocess.run(
                [
                    sys.executable,
                    "-m",
                    "voice_face",
                    "--snapshot",
                    str(batch_out / "clips" / "calm_greeting" / "snapshot.json"),
                    "--audio-dir",
                    str(AUDIO),
                    "--annotation-dir",
                    str(PHONEMES),
                    "--output-dir",
                    str(replay_out),
                ],
                cwd=ROOT,
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(replay.returncode, 0, replay.stderr + replay.stdout)
            self.assertEqual(
                (
                    batch_out / "clips" / "calm_greeting" / "parameters.json"
                ).read_bytes(),
                (replay_out / "parameters.json").read_bytes(),
            )


if __name__ == "__main__":
    unittest.main()
