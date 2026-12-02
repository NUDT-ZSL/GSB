"""引擎验收测试：一致性、低估样本切换且降代价、阈值增量、持久化恢复。"""

from __future__ import annotations

import tempfile
import unittest

from adaptive_engine import config, pipeline


class EngineAcceptanceTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="adaptive_engine_")
        self.bundle = pipeline.run_all(
            config.DEFAULT_SWITCH_THRESHOLD, self.tmp, config.SEED)

    def test_consistency_row_by_row(self):
        for summary in self.bundle["summaries"]:
            self.assertTrue(
                summary["consistency"]["identical"],
                msg=f"{summary['job_id']} 存在不一致 "
                    f"{summary['consistency']['mismatches']}",
            )

    def test_persistence_roundtrip(self):
        for summary in self.bundle["summaries"]:
            for check in summary["persistence_checks"]:
                self.assertTrue(check["row_identical"])
                self.assertEqual(check["restored_rows"], check["direct_rows"])

    def test_underestimated_switches_and_lower_cost(self):
        under = [c for c in self.bundle["cost_comparison"]
                 if c["bias"] == "under"]
        self.assertTrue(under)
        switched = [c for c in under if c["switched"]]
        self.assertTrue(switched, "低估样本应至少有一个触发切换")
        for comp in switched:
            self.assertTrue(comp["adaptive_lower_cost"],
                            msg=f"{comp['job_id']} 切换后扫描代价未下降")
            self.assertLess(comp["adaptive_scan_rows"],
                            comp["baseline_scan_rows"])

    def test_candidate_plans_ranked_and_bounded(self):
        for summary in self.bundle["summaries"]:
            costs = [p["est_cost"] for p in summary["candidate_plans"]]
            self.assertEqual(costs, sorted(costs))
            names = {p["name"] for p in summary["candidate_plans"]}
            self.assertEqual(names, {"spatial_first", "version_first"})

    def test_threshold_incremental_matches_full_rerun(self):
        for new_threshold in (0.6, 0.2):
            delta = pipeline.rerun_with_threshold(
                self.bundle, new_threshold, self.tmp)
            self.assertTrue(delta["all_partition_checks_passed"],
                            msg=f"阈值 {new_threshold} 增量分区核验失败")
            self.assertTrue(delta["partition"]["recomputed"]
                            or delta["partition"]["reused"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
