import json
import sys
import tempfile
import unittest
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from legal_aid_review.dictionary import expand_text, tokenize_text
from legal_aid_review.reference_scorer import spearman_rank_correlation
from legal_aid_review.report import query_report
from legal_aid_review.wavio import read_wav, write_wav
from legal_aid_review.embeddings import classify_pair
from legal_aid_review.vad import detect_speech


class CoreTests(unittest.TestCase):
    def test_dictionary_expansion(self):
        symbols, tokens = expand_text("法律援助")
        self.assertEqual(symbols[:4], ["f", "a", "l", "v"])
        self.assertEqual(len(symbols), len(tokens))
        self.assertTrue(all(t.index == i for i, t in enumerate(tokens)))
        self.assertEqual(tokenize_text("咨询"), ["咨询"])

    def test_wav_roundtrip_and_metadata(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "t.wav"
            audio = (0.3 * np.sin(2 * np.pi * 440 * np.arange(16000) / 16000)).astype(np.float64)
            write_wav(path, audio, 16000, metadata={"recording_id": "X1", "speaker_id": "C01"})
            sr, back, meta = read_wav(path)
            self.assertEqual(sr, 16000)
            self.assertEqual(back.shape[0], audio.shape[0])
            self.assertLess(float(np.max(np.abs(back - audio))), 2e-4)
            self.assertEqual(meta["recording_id"], "X1")

    def test_classify_pair_tiers(self):
        self.assertEqual(classify_pair(0.9, 0.7, 0.4), "accept")
        self.assertEqual(classify_pair(0.5, 0.7, 0.4), "manual_review")
        self.assertEqual(classify_pair(0.2, 0.7, 0.4), "reject")
        self.assertEqual(classify_pair(0.7, 0.7, 0.4), "accept")
        self.assertEqual(classify_pair(0.4, 0.7, 0.4), "reject")

    def test_spearman_known(self):
        self.assertAlmostEqual(spearman_rank_correlation(np.array([1, 2, 3]), np.array([4, 5, 6])), 1.0, places=6)
        self.assertAlmostEqual(spearman_rank_correlation(np.array([1, 2, 3]), np.array([3, 2, 1])), -1.0, places=6)

    def test_vad_silence(self):
        rms = np.zeros(50)
        vad = detect_speech(rms, 400, 160)
        self.assertFalse(vad.has_speech)
        self.assertEqual(vad.segments, [])
        rms2 = np.concatenate([np.zeros(20), np.full(30, 0.2)])
        vad2 = detect_speech(rms2, 400, 160)
        self.assertTrue(vad2.has_speech)

    def test_query_filter(self):
        report = {
            "recording_matches": [
                {"recording_id": "Q-C01-phone", "registered_speaker": "C01", "channel": "phone_narrowband",
                 "identity_verdict": "manual_review", "registered_score": 0.5, "best_candidate": "C01",
                 "best_score": 0.5, "candidate_margin": 0.01, "text": "x"},
                {"recording_id": "Q-C02-desk", "registered_speaker": "C02", "channel": "desktop_mic",
                 "identity_verdict": "accept", "registered_score": 0.9, "best_candidate": "C02",
                 "best_score": 0.9, "candidate_margin": 0.2, "text": "y"},
            ],
        }
        out = query_report(report, review_only=True, speaker="C01", output_format="json")
        rows = json.loads(out)
        self.assertEqual([r["recording_id"] for r in rows], ["Q-C01-phone"])


if __name__ == "__main__":
    unittest.main()
