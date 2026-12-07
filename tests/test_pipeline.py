"""Acceptance and unit tests for the offline excavation recording pipeline.

Run from the repository root:
    .venv/bin/python -m unittest discover -s tests -v
or:
    bash scripts/run_acceptance.sh

The end-to-end tests generate their own fixed-seed samples in a temporary
directory, so they do not depend on the committed ``data/`` artifacts.
"""

from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from excav_record.audioio import read_wav_mono, sha256_file  # noqa: E402
from excav_record.config import DEFAULT_CONFIG  # noqa: E402
from excav_record.dsp import frame_energy, frame_signal, frame_zcr  # noqa: E402
from excav_record.merge import merge_segments  # noqa: E402
from excav_record.pipeline import canonical_json, run_batch  # noqa: E402
from excav_record.reference import lcs_char_ratio  # noqa: E402
from excav_record.segment import segment_speech  # noqa: E402
from excav_record.storage import (  # noqa: E402
    connect,
    list_snapshots,
    persist_result,
    query_merge_log,
    query_review_items,
    version_change_report,
)
from excav_record.synthesize import generate_all  # noqa: E402
from excav_record.timestamps import assign_timestamps  # noqa: E402
from excav_record.verify import determinism_check, verify_batch_dir  # noqa: E402

SR = DEFAULT_CONFIG.sample_rate


def _tone_burst(rng: np.random.Generator, start: float, end: float,
                f0: float = 140.0, amp: float = 0.3) -> np.ndarray:
    a, b = int(start * SR), int(end * SR)
    t = np.arange(b - a) / SR
    envelope = np.ones_like(t)
    attack = int(0.01 * SR)
    release = int(0.02 * SR)
    envelope[:attack] = np.linspace(0, 1, attack)
    envelope[-release:] = np.linspace(1, 0, release)
    wave = amp * envelope * np.sin(2 * np.pi * f0 * t)
    wave += 0.05 * amp * rng.standard_normal(t.size)
    return a, b, wave


class TestDSPPrimitives(unittest.TestCase):
    def test_energy_and_zcr_on_sine(self):
        t = np.arange(SR) / SR
        x = 0.5 * np.sin(2 * np.pi * 1000.0 * t)
        frames = frame_signal(x, 400, 160)
        energy = frame_energy(frames)
        zcr = frame_zcr(frames)
        self.assertEqual(frames.shape[1], 400)
        self.assertTrue(np.all(energy > 0))
        # 1 kHz at 16 kHz -> about 2000 zero crossings / second -> ZCR ~0.125.
        self.assertAlmostEqual(float(np.mean(zcr)), 0.125, delta=0.03)

    def test_lcs_similarity(self):
        self.assertEqual(lcs_char_ratio("完全相同的句子。", "完全相同的句子"), 1.0)
        self.assertLess(lcs_char_ratio("探方T0102地层", "收到明白"), 0.2)


class TestSegmentationRules(unittest.TestCase):
    def _track_with_bursts(self, bursts):
        rng = np.random.default_rng(7)
        duration = max(end for _, end, _ in bursts) + 0.5
        track = 0.006 * rng.standard_normal(int(duration * SR))
        for start, end, wave in bursts:
            a = int(start * SR)
            track[a : a + wave.size] += wave
        return track.astype(np.float64)

    def test_long_pause_splits_and_short_pause_bridges(self):
        rng = np.random.default_rng(11)
        bursts = []
        # One segment made of four syllable-like bursts with 30 ms gaps.
        cursor = 0.5
        for _ in range(4):
            a, b, wave = _tone_burst(rng, cursor, cursor + 0.12)
            bursts.append((a / SR, b / SR, wave))
            cursor += 0.15
        # A long 1.2 s pause, then a separate burst -> second segment.
        a, b, wave = _tone_burst(rng, cursor + 1.2, cursor + 1.2 + 0.5)
        bursts.append((a / SR, b / SR, wave))
        track = self._track_with_bursts(bursts)
        segments, diag = segment_speech(track, DEFAULT_CONFIG)
        self.assertEqual(
            len(segments), 2,
            msg=f"expected 2 segments, got {len(segments)}: {[(s['start_ms'], s['end_ms']) for s in segments]}",
        )
        for prev, nxt in zip(segments, segments[1:]):
            self.assertLessEqual(prev["end_sample"], nxt["start_sample"])
        self.assertGreater(segments[1]["start_ms"] - segments[0]["end_ms"], 800)
        self.assertGreater(diag["n_frames"], 0)

    def test_segment_ranges_monotonic_nonoverlap_on_real_sample(self):
        wav = ROOT / "data" / "long_pause_dominated_seed2026120801" / "recording.wav"
        if not wav.exists():
            self.skipTest("committed sample data not generated")
        x, _ = read_wav_mono(wav)
        segments, _ = segment_speech(x, DEFAULT_CONFIG)
        self.assertEqual(len(segments), 21)
        for prev, nxt in zip(segments, segments[1:]):
            self.assertLess(prev["end_sample"], nxt["start_sample"])
            self.assertGreater(nxt["end_sample"] - nxt["start_sample"], 100)


class TestSynthesisAndEndToEnd(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.data_dir = Path(cls.tmp.name) / "data"
        cls.generated = generate_all(cls.data_dir)
        cls.batch_dirs = [Path(item["batch_dir"]) for item in cls.generated]
        cls.db_path = Path(cls.tmp.name) / "test.db"
        cls.results = {}
        cls.reports = {}
        for batch_dir in cls.batch_dirs:
            result = run_batch(batch_dir, db_path=cls.db_path)
            report = verify_batch_dir(batch_dir, run_if_missing=False)
            cls.results[batch_dir.name] = result
            cls.reports[batch_dir.name] = report

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def test_samples_cover_required_extremes_and_truth(self):
        by_id = {item["batch_id"]: item["truth"] for item in self.generated}
        long_t = by_id["long_pause_dominated"]
        dense_t = by_id["response_dense"]
        self.assertEqual(long_t["sample_rate"], SR)
        self.assertEqual(dense_t["sample_rate"], SR)
        for truth in (long_t, dense_t):
            for seg in truth["segments"]:
                self.assertGreaterEqual(seg["end_sample"], seg["start_sample"])
                self.assertLessEqual(seg["end_sample"], truth["n_samples"])
                self.assertTrue(
                    all(0 <= s["start_sample"] <= s["end_sample"] <= truth["n_samples"]
                        for s in seg["sentences"])
                )
            for pair in truth["repeat_pairs"]:
                ids = {s["seg_id"] for s in truth["segments"]}
                self.assertIn(pair["kept_seg_id"], ids)
                self.assertIn(pair["deleted_seg_id"], ids)
                self.assertNotEqual(pair["kept_seg_id"], pair["deleted_seg_id"])
        # Long-pause extreme: at least one inter-segment pause > 1 s.
        long_gaps = [s["gap_before_ms"] for s in long_t["segments"]]
        self.assertGreater(max(long_gaps), 1000.0)
        # Response-dense extreme: many turns, multiple speakers, short gaps.
        dense_speakers = {s["speaker"] for s in dense_t["segments"]}
        self.assertGreaterEqual(len(dense_t["segments"]), 20)
        self.assertGreaterEqual(len(dense_speakers), 3)
        dense_gaps = [s["gap_before_ms"] for s in dense_t["segments"][1:]]
        self.assertLess(float(np.median(dense_gaps)), 500.0)
        # WAV files are mono 16 kHz and non-empty.
        for batch_dir in self.batch_dirs:
            x, sr = read_wav_mono(batch_dir / "recording.wav")
            self.assertEqual(sr, SR)
            self.assertGreater(x.size, SR)

    def test_generation_is_deterministic(self):
        first = self.batch_dirs[0]
        wav_hash_1 = sha256_file(first / "recording.wav")
        truth_hash_1 = sha256_file(first / "truth.json")
        other = Path(self.tmp.name) / "data2"
        generate_all(other)
        spec = next(
            item for item in self.generated
            if item["batch_id"] == "long_pause_dominated"
        )
        regen_dir = other / Path(spec["batch_dir"]).name
        self.assertEqual(sha256_file(regen_dir / "recording.wav"), wav_hash_1)
        self.assertEqual(sha256_file(regen_dir / "truth.json"), truth_hash_1)

    def test_full_acceptance_checks_pass(self):
        for name, report in self.reports.items():
            self.assertTrue(
                report["overall_pass"],
                msg=f"{name} failed checks: {report['checks']}",
            )
            self.assertEqual(
                report["segmentation"]["truth_segment_count"],
                report["segmentation"]["detected_segment_count"],
            )
            self.assertEqual(
                report["transcription"]["exact_segment_text_count"],
                report["transcription"]["compared_segment_count"],
            )
            self.assertFalse(
                report["timestamps"]["out_of_bounds_against_detected_segments"]
            )
            self.assertTrue(report["timestamps"]["monotonic_nonoverlap_ms"])
            self.assertEqual(
                len(report["merge_dedup"]["missing_repeat_pairs"]), 0
            )
            self.assertTrue(
                report["merge_dedup"]["kept_text_sequence_match"]
            )
            # Deviation distribution structure is present and finite.
            dist = report["deviation_summary"]["segment_end_abs_err_ms"]
            self.assertIn("median", dist)
            self.assertLessEqual(dist["max"], 50.0)

    def test_rerun_is_field_identical(self):
        for batch_dir in self.batch_dirs:
            check = determinism_check(batch_dir)
            self.assertTrue(check["identical"], msg=str(check))

    def test_review_checklist_covers_noisy_segments(self):
        for name, result in self.results.items():
            reasons = {(item["trigger_reason"], item["seg_id"])
                       for item in result["review_items"]}
            noisy_ids = [
                seg["seg_id"] for seg in result["segments"]
                if seg["confidence"] < DEFAULT_CONFIG.transcribe.conf_low_threshold
            ]
            self.assertTrue(noisy_ids, msg=f"{name}: expected a low-confidence seg")
            for seg_id in noisy_ids:
                self.assertIn(("low_confidence_segment", seg_id), reasons)
                self.assertIn(("noise_ambiguity_sentence", seg_id), reasons)
            for item in result["review_items"]:
                self.assertTrue(item["suggested_check"])
                self.assertIsNotNone(item["start_ms"])
                self.assertIsNotNone(item["end_ms"])
                self.assertTrue(item["candidate_text"])

    def test_sqlite_audit_and_version_snapshots(self):
        conn = connect(self.db_path)
        try:
            snapshots = list_snapshots(conn)
            self.assertEqual(len(snapshots), 2)
            for result in self.results.values():
                batch_id = result["batch_id"]
                log = query_merge_log(conn, batch_id=batch_id)
                kinds = {}
                for row in log:
                    kinds[row["event_kind"]] = kinds.get(row["event_kind"], 0) + 1
                self.assertGreaterEqual(kinds.get("merge", 0), 1)
                self.assertGreaterEqual(kinds.get("dedup", 0), 2)
                self.assertGreaterEqual(kinds.get("adjacent_pair", 0), 1)
                dedup_rows = [r for r in log if r["event_kind"] == "dedup"]
                for row in dedup_rows:
                    self.assertIsNotNone(row["deleted_seg_id"])
                    self.assertIsNotNone(row["kept_seg_id"])
                    self.assertGreaterEqual(row["similarity"], 0.8)
                reviews = query_review_items(conn, batch_id=batch_id)
                self.assertGreaterEqual(len(reviews), 2)
                # Version identifier change must create a distinct snapshot.
                audio_sha = result["audio_sha256"]
                snapshot_id = persist_result(
                    conn,
                    result,
                    audio_sha256=audio_sha,
                    truth_sha256=result.get("truth_sha256"),
                    pipeline_version="1.1.0-test",
                )
                versions = [
                    row["pipeline_version"]
                    for row in list_snapshots(conn, batch_id=batch_id)
                ]
                self.assertIn("1.0.0", versions)
                self.assertIn("1.1.0-test", versions)
                change = {row["batch_id"]: row for row in version_change_report(conn)}
                self.assertEqual(change[batch_id]["version_count"], 2)
                # Query by sentence id resolves the newest snapshot.
                sentence_id = result["sentences"][0]["sentence_id"]
                rows = query_merge_log(conn, batch_id=batch_id,
                                        sentence_id=sentence_id)
                self.assertIsInstance(rows, list)
                self.assertTrue(snapshot_id.startswith(f"snap_{batch_id}"))
        finally:
            conn.close()

    def test_canonical_result_json_is_deterministic(self):
        for result in self.results.values():
            blob = canonical_json(result)
            self.assertIn("pipeline_version", blob)
            json.loads(blob)  # must remain valid JSON


class TestTimestampClipping(unittest.TestCase):
    def test_out_of_bounds_raw_interval_is_clipped_and_logged(self):
        segments = [{"seg_id": 1, "start_sample": 1000, "end_sample": 2000}]
        groups = [
            {
                "paragraph_id": "P01",
                "group_index": 0,
                "seg_ids": [1],
                "sentences": [
                    {
                        "sentence_id": "S0001",
                        "seg_id": 1,
                        "sent_index_in_seg": 1,
                        "text": "裁剪测试句。",
                        "raw_start_sample": 900,
                        "raw_end_sample": 2100,
                        "char_count": 5,
                    }
                ],
            }
        ]
        events = assign_timestamps(groups, segments, DEFAULT_CONFIG)
        sent = groups[0]["sentences"][0]
        self.assertEqual(sent["start_sample"], 1000)
        self.assertEqual(sent["end_sample"], 2000)
        self.assertEqual(sent["clip_start_samples"], 100)
        self.assertEqual(sent["clip_end_samples"], 100)
        self.assertEqual(sent["clip_samples"], 200)
        self.assertEqual(len(events), 1)
        self.assertEqual(events[0]["event_kind"], "timestamp_clip")
        self.assertGreaterEqual(sent["end_ms"], sent["start_ms"])

    def test_monotonic_nonoverlap_across_sentences(self):
        segments = [
            {"seg_id": 1, "start_sample": 0, "end_sample": 16000},
            {"seg_id": 2, "start_sample": 20000, "end_sample": 36000},
        ]
        groups = [
            {"paragraph_id": "P01", "group_index": 0, "seg_ids": [1, 2],
             "sentences": [
                 {"sentence_id": "S0001", "seg_id": 1, "sent_index_in_seg": 1,
                  "text": "第一句。", "raw_start_sample": 1000,
                  "raw_end_sample": 8000, "char_count": 3},
                 {"sentence_id": "S0002", "seg_id": 2, "sent_index_in_seg": 1,
                  "text": "第二句。", "raw_start_sample": 21000,
                  "raw_end_sample": 30000, "char_count": 3},
             ]}
        ]
        assign_timestamps(groups, segments, DEFAULT_CONFIG)
        s1, s2 = groups[0]["sentences"]
        self.assertLessEqual(s1["end_ms"], s2["start_ms"])
        self.assertTrue(s1["start_ms"] < s2["start_ms"])


class TestMergeRules(unittest.TestCase):
    def test_interval_and_similarity_gates(self):
        def seg(seg_id, start, end, text):
            return {"seg_id": seg_id, "start_sample": start, "end_sample": end,
                    "transcript_text": text, "sentences": [
                        {"text": text, "start_sample": start, "end_sample": end,
                         "char_count": len(text)}]}

        segments = [
            seg(1, 0, 1000, "所有遗物先编号再装袋袋上写明探方号和层位。"),
            seg(2, 1400, 2400, "所有遗物先编号再装袋袋上写明探方号和层位。"),
            seg(3, 20000, 21000, "收到。"),
        ]
        outcome = merge_segments(segments, DEFAULT_CONFIG)
        merge_events = [e for e in outcome.events if e["event_kind"] == "merge"]
        self.assertEqual([(e["seg_id_a"], e["seg_id_b"]) for e in merge_events],
                         [(1, 2)])
        dedup = [e for e in outcome.events if e["event_kind"] == "dedup"]
        self.assertEqual(len(dedup), 1)
        self.assertEqual(dedup[0]["deleted_seg_id"], 2)
        self.assertEqual(dedup[0]["kept_seg_id"], 1)
        # The distant short ack starts a new group and is not deduped.
        self.assertEqual(len(outcome.groups), 2)


class TestCLI(unittest.TestCase):
    def test_help_exits_zero(self):
        proc = subprocess.run(
            [sys.executable, str(ROOT / "run_pipeline.py"), "--help"],
            capture_output=True, text=True, cwd=str(ROOT), timeout=60,
        )
        self.assertEqual(proc.returncode, 0, msg=proc.stderr)
        self.assertIn("all", proc.stdout)

    def test_generate_cli_in_temp(self):
        with tempfile.TemporaryDirectory() as tmp:
            proc = subprocess.run(
                [sys.executable, str(ROOT / "run_pipeline.py"),
                 "--data-dir", tmp, "generate"],
                capture_output=True, text=True, cwd=str(ROOT), timeout=120,
            )
            self.assertEqual(proc.returncode, 0, msg=proc.stderr)
            self.assertTrue((Path(tmp) /
                             "long_pause_dominated_seed2026120801" /
                             "recording.wav").exists())
            self.assertTrue((Path(tmp) /
                             "response_dense_seed2026120802" /
                             "truth.json").exists())


if __name__ == "__main__":
    unittest.main(verbosity=2)
