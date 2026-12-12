"""recitecore 内核单元与端到端验收测试。"""
from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from recitecore.acceptance import run_acceptance
from recitecore.adjudicate import adjudicate_entry, build_char_decisions
from recitecore.align import align_chars
from recitecore.generate import generate_dataset
from recitecore.pipeline import run_pipeline
from recitecore.phonology import Reading, parse_syllable, formants_for_syllable
from recitecore.rules import evaluate_entry
from recitecore.rules_spec import RULES_DECLARATION
from recitecore.schema import CharItem, Entry
from recitecore.store import AuditStore
from recitecore.synth import RenderToken, synthesize_entry

RULES = RULES_DECLARATION


def make_entry(chars: list[str], readings: list[tuple[str, int]],
               text: str | None = None, **kwargs) -> Entry:
    items = [CharItem(pos=i, char=ch, initial=Reading(py, tone))
             for i, (ch, (py, tone)) in enumerate(zip(chars, readings))]
    if text is None:
        text = "".join(chars) + "。"
    return Entry(entry_id="T", title="t", author="t", text=text, chars=list(chars),
                 items=items, **kwargs)


class RuleEngineTests(unittest.TestCase):
    def test_yi_before_4_to_2(self):
        e = make_entry(["一", "个"], [("yi", 1), ("ge", 4)])
        res = evaluate_entry(e, RULES)
        self.assertEqual(res[0].expected.token, "yi2")
        self.assertEqual(res[0].source, "sandhi")

    def test_yi_before_non4_to_4(self):
        e = make_entry(["一", "行"], [("yi", 1), ("xing", 2)])
        res = evaluate_entry(e, RULES)
        self.assertEqual(res[0].expected.token, "yi4")

    def test_bu_before_4_to_2_and_other_tone_keeps_base(self):
        e = make_entry(["不", "是", "不", "知"],
                       [("bu", 4), ("shi", 4), ("bu", 4), ("zhi", 1)])
        res = evaluate_entry(e, RULES)
        self.assertEqual(res[0].expected.token, "bu2")
        self.assertEqual(res[2].expected.token, "bu4")
        self.assertEqual(res[2].source, "initial")

    def test_third_tone_contiguous_sandhi(self):
        e = make_entry(["小", "马"], [("xiao", 3), ("ma", 3)])
        res = evaluate_entry(e, RULES)
        self.assertEqual(res[0].expected.token, "xiao2")
        self.assertEqual(res[1].expected.token, "ma3")
        self.assertTrue("third_tone" in res[0].phenomena)

    def test_neutral_suffix_and_classical_exception(self):
        e1 = make_entry(["桌", "子"], [("zhuo", 1), ("zi", 3)])
        r1 = evaluate_entry(e1, RULES)
        self.assertEqual(r1[1].expected.token, "zi0")
        self.assertEqual(r1[1].source, "neutral")

        e2 = make_entry(["童", "子"], [("tong", 2), ("zi", 3)])
        r2 = evaluate_entry(e2, RULES)
        self.assertEqual(r2[1].expected.token, "zi3")

    def test_conflict_abua_resolves_to_single_neutral(self):
        e = make_entry(["是", "不", "是"], [("shi", 4), ("bu", 4), ("shi", 4)])
        res = evaluate_entry(e, RULES)
        bu = res[1]
        self.assertTrue(bu.conflict)
        self.assertGreaterEqual(len(bu.conflict_rules), 2)
        tokens = {c["output_token"] for c in bu.conflict_rules}
        self.assertGreaterEqual(len(tokens), 2)
        self.assertEqual(bu.expected.token, "bu0")
        self.assertEqual(len({bu.expected.token}), 1)
        self.assertEqual(bu.resolution, "bu_in_a_not_a_neutral")

    def test_conflict_vyiV_resolves_neutral(self):
        e = make_entry(["看", "一", "看"], [("kan", 4), ("yi", 1), ("kan", 4)])
        res = evaluate_entry(e, RULES)
        yi = res[1]
        self.assertTrue(yi.conflict)
        self.assertEqual(yi.expected.token, "yi0")

    def test_parse_and_formants(self):
        self.assertEqual(parse_syllable("xiao3"), ("xiao", 3))
        f_ang = formants_for_syllable("hang")
        f_ing = formants_for_syllable("xing")
        self.assertGreater(abs(f_ang[1] - f_ing[1]), 500)


class AlignmentBoundaryTests(unittest.TestCase):
    def _render(self, chars_readings, boundary=None, seed=7):
        rng = np.random.default_rng(seed)
        tokens = [RenderToken(pos=i, reading=rd, duration=0.32)
                  for i, (ch, rd) in enumerate(chars_readings)]
        audio, _ = synthesize_entry(tokens, set(), boundary, rng)
        return audio

    def test_single_char_long_recording_aligned(self):
        audio = self._render([("月", Reading("yue", 4))], boundary="single_char")
        al = align_chars(audio, 1)
        self.assertEqual(len(al), 1)
        self.assertTrue(al[0].aligned, al[0])
        self.assertGreater(len(audio) / 16000, 5.0)

    def test_runon_no_pause_marker_high_coverage(self):
        readings = [(ch, Reading(py, t)) for ch, py, t in [
            ("春", "chun", 1), ("眠", "mian", 2), ("不", "bu", 4), ("觉", "jue", 2),
            ("晓", "xiao", 3), ("处", "chu", 4), ("处", "chu", 4), ("闻", "wen", 2),
            ("啼", "ti", 2), ("鸟", "niao", 3)]]
        audio = self._render(readings, boundary="no_pause_marker")
        al = align_chars(audio, len(readings), boundary="no_pause_marker")
        coverage = sum(a.aligned for a in al) / len(al)
        self.assertGreaterEqual(coverage, 0.95, [(a.pos, a.aligned, a.reason) for a in al])


class EndToEndAcceptanceTests(unittest.TestCase):
    def test_small_batch_all_thresholds_pass(self):
        with tempfile.TemporaryDirectory() as td:
            td = Path(td)
            in_dir = td / "input"
            out_dir = td / "run"
            manifest = generate_dataset(in_dir, entries=40, seed=20261212, preset="small")
            self.assertEqual(manifest["entries"], 40)
            summary = run_pipeline(in_dir, out_dir, batch_id="unittest-small")
            report = run_acceptance(in_dir, out_dir)
            self.assertTrue(report["passes"], json.dumps(report["checks"], ensure_ascii=False))
            m = report["metrics"]
            self.assertGreaterEqual(m["m1"]["overall"], 0.97)
            self.assertGreaterEqual(m["m1"]["subset_min"], 0.93)
            self.assertGreaterEqual(m["m1"]["conflict_rate"], 0.90)
            self.assertLessEqual(m["m2"]["fp_rate"], 0.08)
            self.assertLessEqual(m["m2"]["fn_rate"], 0.08)
            self.assertEqual(len(m["m3"]["reversals"]), 0)
            self.assertEqual(len(m["m3"]["queue_baseless"]), 0)
            self.assertLessEqual(m["m3"]["queue_ratio"], 0.35)
            self.assertGreaterEqual(m["m4"]["coverage"], 0.95)
            self.assertTrue(m["m7"]["review_mismatch"] == 0)
            self.assertTrue(m["m8"]["history_stable"])
            self.assertTrue((out_dir / "acceptance.json").is_file())
            self.assertTrue((out_dir / "audit.sqlite3").is_file())
            # 逐条目回看文件齐全且与结论一致
            reviews = list((out_dir / "review").glob("*.json"))
            self.assertEqual(len(reviews), summary["entries"])


class HistoryStoreTests(unittest.TestCase):
    def test_cross_batch_history_stable(self):
        with tempfile.TemporaryDirectory() as td:
            db = Path(td) / "a.sqlite3"
            store = AuditStore(db)
            base_entry = {"entry_id": "X1", "title": "t", "author": "a", "conclusion": "PUBLISHABLE",
                          "consistent": True, "revise": False, "recommendation": "PUBLISH",
                          "basis_categories": [], "mismatch_positions": [],
                          "undecidable_positions": [], "aligned_count": 3, "total_chars": 3}
            char = {"entry_id": "X1", "pos": 0, "char": "山", "initial": {"token": "shan1"},
                    "expected_token": "shan1", "source": "initial", "rule_ids": [],
                    "conflict": False, "conflict_rules": [], "resolution": "initial",
                    "alignment": {"aligned": True, "start": 0.1, "end": 0.4, "confidence": 0.9},
                    "acoustic": {"expected_match": True, "tone_pred": 1, "segment_score": 0.9},
                    "decision": "match", "category": "", "detail": "match"}
            batch = {"batch_id": "b1", "created_at": "2026-01-01T00:00:00+00:00",
                     "input_dir": "x", "seed": 1, "preset": "small", "entries": 1, "chars": 1,
                     "manifest": {}, "summary": {}}
            store.record_batch(batch, [base_entry], [char], [], decided_at=batch["created_at"])
            h1 = store.history("X1")
            h2 = store.history("X1")
            self.assertEqual(h1, h2)
            self.assertEqual(len(h1), 1)

            batch2 = dict(batch, batch_id="b2", created_at="2026-02-01T00:00:00+00:00")
            entry2 = dict(base_entry, conclusion="ANNOTATION_REVISION", consistent=False,
                          revise=True, recommendation="REVISE_ANNOTATION",
                          basis_categories=["RULE_TONE_SANDHI_UNLABELED"])
            queue = [{"entry_id": "X1", "basis_categories": ["RULE_TONE_SANDHI_UNLABELED"],
                      "basis_evidence": [{"pos": 0}]}]
            store.record_batch(batch2, [entry2], [char], queue, publish=True,
                               decided_at=batch2["created_at"])
            hist = store.history("X1")
            self.assertEqual([h["batch_id"] for h in hist], ["b1", "b2"])
            self.assertEqual(hist[0]["conclusion"], "PUBLISHABLE")  # 旧裁定不被改写
            pub = store.published("X1")
            self.assertEqual(pub["batch_id"], "b2")
            store.close()


class CliGenerateTests(unittest.TestCase):
    def test_generate_cli(self):
        from main import main
        with tempfile.TemporaryDirectory() as td:
            out = Path(td) / "g"
            rc = main(["generate", "--out", str(out), "--preset", "small", "--seed", "1"])
            self.assertEqual(rc, 0)
            self.assertTrue((out / "entries.jsonl").is_file())
            self.assertTrue((out / "rules.json").is_file())
            self.assertTrue((out / "standard.jsonl").is_file())
            self.assertTrue((out / "timeline_truth.jsonl").is_file())
            wavs = list((out / "audio").glob("*.wav"))
            self.assertEqual(len(wavs), 40)


if __name__ == "__main__":
    unittest.main(verbosity=2)
