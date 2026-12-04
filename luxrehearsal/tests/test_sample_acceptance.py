"""对仓库内固定种子样本的手工推演锚点核对（验收第 3 条）。"""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from luxeval.engine import run_evaluation  # noqa: E402
from luxeval.jsonio import canonical_dumps, load_json  # noqa: E402
from luxeval.validate import load_input_dir  # noqa: E402

INPUT_DIR = ROOT / "data" / "input"
TRUTH = ROOT / "data" / "ground_truth.json"


@unittest.skipUnless(INPUT_DIR.is_dir(), "样本未生成：先运行 python run.py generate")
class SampleAcceptanceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.data = load_input_dir(str(INPUT_DIR))
        cls.report = run_evaluation(cls.data, str(INPUT_DIR))
        cls.truth = load_json(str(TRUTH))
        cls.terms = {t["terminal_id"]: t for t in cls.report["terminal_states"]}
        cls.risks = {r["exhibit_id"]: r for r in cls.report["risk"]["exhibits"]}
        cls.comps = {c["exhibit_id"]: c for c in cls.report["baseline_comparison"]["exhibits"]}

    def test_terminal_states_match_embedded_truth(self):
        for tid, expected in self.truth["terminal_states"].items():
            actual = self.terms[tid]
            self.assertEqual(actual["state"], expected["state"], tid)
            self.assertEqual(actual["reason_code"], expected["reason_code"], tid)
            self.assertEqual(int(actual["decision_tick"]), int(expected["decision_tick"]), tid)

    def test_three_failure_layers_present(self):
        reasons = {t["reason_code"] for t in self.report["terminal_states"]}
        self.assertIn("FAIL_CHANNEL_MISSING", reasons)
        self.assertIn("FAIL_UPSTREAM_UNCONFIRMED", reasons)
        self.assertIn("FAIL_CONFIRM_TIMEOUT", reasons)
        states = {t["state"] for t in self.report["terminal_states"]}
        self.assertEqual(states, {"confirmed", "unconfirmed", "stale", "propagation_failed"})

    def test_hand_computed_risk_tiers(self):
        self.assertEqual(self.risks["EX-A1"]["risk_level"], "medium")   # 单采样错位峰值，短时长
        self.assertAlmostEqual(self.risks["EX-A1"]["risk_score"], 42.14, delta=0.05)
        self.assertEqual(self.risks["EX-A2"]["risk_level"], "high")     # LT-A03 未提亮，稳态 -10%
        self.assertAlmostEqual(self.risks["EX-A2"]["risk_score"], 83.52, delta=0.05)
        self.assertEqual(self.risks["EX-A3"]["risk_level"], "medium")   # LT-A04 窗口内未确认
        self.assertAlmostEqual(self.risks["EX-A3"]["risk_score"], 67.44, delta=0.05)
        self.assertEqual(self.risks["EX-B1"]["risk_level"], "medium")   # 确认前单/双采样巨大峰值
        self.assertAlmostEqual(self.risks["EX-B1"]["risk_score"], 66.67, delta=0.05)
        self.assertEqual(self.risks["EX-B2"]["risk_level"], "high")    # B00/B03 双通道未生效
        self.assertAlmostEqual(self.risks["EX-B2"]["risk_score"], 74.82, delta=0.05)
        self.assertEqual(self.risks["EX-B3"]["risk_level"], "medium")
        self.assertEqual(self.risks["EX-C1"]["risk_level"], "low")     # 全部按时确认
        self.assertEqual(self.risks["EX-C2"]["risk_level"], "high")    # CH_LEGACY 通道缺失
        self.assertAlmostEqual(self.risks["EX-C2"]["risk_score"], 100.0, delta=0.01)

    def test_attribution_matches_hand_decomposition(self):
        self.assertAlmostEqual(self.risks["EX-A2"]["model_steady_rel_deviation"], -0.10, places=4)
        self.assertAlmostEqual(self.risks["EX-C2"]["model_steady_rel_deviation"], 0.2356, places=4)
        b2 = {a["terminal_id"]: a for a in self.risks["EX-B2"]["attribution"]}
        self.assertAlmostEqual(b2["LT-B03"]["attributed_rel_deviation"], 0.0854, places=4)

    def test_hand_computed_rollback_diff(self):
        self.assertAlmostEqual(self.comps["EX-A1"]["diff_ratio"], 0.0375, places=5)
        self.assertEqual(self.comps["EX-A1"]["tolerance_status"], "within_tolerance")
        self.assertAlmostEqual(self.comps["EX-A2"]["diff_ratio"], 0.125, places=5)
        self.assertEqual(self.comps["EX-A2"]["tolerance_status"], "intolerable")
        self.assertEqual(self.report["baseline_comparison"]["first_difference"]["exhibit_id"], "EX-A1")
        self.assertEqual(self.report["baseline_comparison"]["first_intolerable"]["exhibit_id"], "EX-A2")
        self.assertEqual(self.comps["EX-A2"]["root_terminal_id"], "LT-A02")
        self.assertEqual(self.report["rollback"]["summary"]["failed_step_ids"], ["RB14", "RB15"])

    def test_approval_and_watch_list(self):
        self.assertEqual(self.report["approval"]["decision"], "block")
        self.assertEqual(
            [w["terminal_id"] for w in self.report["watch_list"]],
            ["LT-LG01", "LT-B03", "LT-A03", "LT-B00", "LT-A02", "LT-A04", "LT-A05"],
        )
        fired = {r["rule_id"] for r in self.report["approval"]["rule_trace"] if r["fired"]}
        self.assertIn("R1_CHANNEL_MISSING", fired)
        self.assertIn("R2_MASS_HIGH_RISK", fired)
        self.assertIn("R3_ROLLBACK_UNRECOVERABLE", fired)

    def test_dossier_chain_for_high_risk(self):
        for eid in ("EX-A2", "EX-C2"):
            dossier = self.report["exhibit_dossiers"][eid]
            self.assertTrue(dossier["reasoning_chain"])
            self.assertTrue(any("传播路径" in c for c in dossier["reasoning_chain"]))
            self.assertTrue(any("基准比对" in c for c in dossier["reasoning_chain"]))

    def test_report_deterministic_in_memory(self):
        again = run_evaluation(self.data, str(INPUT_DIR))
        self.assertEqual(canonical_dumps(self.report), canonical_dumps(again))


if __name__ == "__main__":
    unittest.main(verbosity=2)
