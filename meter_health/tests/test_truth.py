"""人工标注真值核验（验收用例，仅依赖标准库 unittest）。"""
from __future__ import annotations

import unittest

from meter_health import pipeline, sample
from meter_health.common import (
    ANOM_DANGLING,
    ANOM_DUP_METER,
    ANOM_DUP_SLOT,
    ANOM_OFF_SLOT,
    ANOM_PROTOCOL,
    ANOM_UNKNOWN_MP,
    GRADE_INTERRUPTED,
)


class TruthTestCase(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.bundle = sample.generate(sample.SEED)
        cls.v1 = pipeline.evaluate_pipeline(
            cls.bundle["meters"],
            cls.bundle["records"],
            cls.bundle["tasks"],
            cls.bundle["health"],
            cls.bundle["horizon"],
            cls.bundle["policy_v1"],
        )
        cls.v2 = pipeline.evaluate_pipeline(
            cls.bundle["meters"],
            cls.bundle["records"],
            cls.bundle["tasks"],
            cls.bundle["health"],
            cls.bundle["horizon"],
            cls.bundle["policy_v2"],
        )
        cls.inc = pipeline.incremental_evaluate(
            cls.bundle["meters"],
            cls.bundle["records"],
            cls.bundle["tasks"],
            cls.bundle["health"],
            cls.bundle["horizon"],
            cls.bundle["policy_v1"],
            cls.bundle["policy_v2"],
            cls.bundle["adjustment"],
            cls.v1,
        )

    def _gaps_of(self, meter_id: str) -> list[dict]:
        return [gap for gap in self.v1["gaps"] if gap["meter_id"] == meter_id]

    def test_injected_anomalies(self) -> None:
        by_type = {item["type"]: set(item["meter_ids"]) for item in self.v1["anomalies"]}
        expected = self.bundle["annotations"]["injected_anomalies"]
        for kind, meter_ids in expected.items():
            self.assertIn(kind, by_type, f"缺少异常类型 {kind}")
            self.assertEqual(by_type[kind], set(meter_ids), f"{kind} 对应计量点集合不符")
        self.assertEqual(
            set(by_type),
            {
                ANOM_DUP_METER,
                ANOM_OFF_SLOT,
                ANOM_PROTOCOL,
                ANOM_DANGLING,
                ANOM_UNKNOWN_MP,
                ANOM_DUP_SLOT,
            },
        )

    def test_boundary_patterns(self) -> None:
        # 整段连续成功：无缺口
        self.assertEqual(self._gaps_of("MP-ALL-OK"), [])
        # 整段全失败：单缺口覆盖全部 144 个周期且超限
        all_fail = self._gaps_of("MP-ALL-FAIL")
        self.assertEqual(len(all_fail), 1)
        self.assertEqual(all_fail[0]["missing_points"], 144)
        self.assertTrue(all_fail[0]["over_limit"])
        # 单点交替：每个缺口长度恰为 1，且均不超限
        alternating = self._gaps_of("MP-ALT")
        self.assertTrue(alternating)
        self.assertTrue(all(gap["missing_points"] == 1 for gap in alternating))
        self.assertTrue(all(not gap["over_limit"] for gap in alternating))
        # 跨窗口边界缺口：单区间 12 周期，落在多个窗口上且只出现一次
        cross = self._gaps_of("MP-CROSS")
        self.assertEqual(len(cross), 1)
        self.assertEqual(cross[0]["missing_points"], 12)
        self.assertGreater(len(cross[0]["touched_windows"]), 1)
        # 超长中断：单区间 18 周期且超过等级 1 的 8 tick 上限
        long_gap = self._gaps_of("MP-LONG")
        self.assertEqual(len(long_gap), 1)
        self.assertEqual(long_gap[0]["missing_points"], 18)
        self.assertTrue(long_gap[0]["over_limit"])

    def test_gap_intervals_do_not_duplicate_or_split(self) -> None:
        for meter_id in self.v1["model"]["meters"]:
            meter_gaps = self._gaps_of(meter_id)
            for earlier, later in zip(meter_gaps, meter_gaps[1:]):
                self.assertLessEqual(earlier["slot_end"], later["slot_start"])
                self.assertNotEqual(
                    earlier["gap_id"], later["gap_id"]
                )

    def test_window_grade_and_permille(self) -> None:
        all_fail_windows = self.v1["windows"]["MP-ALL-FAIL"]
        self.assertTrue(
            all(window["grade"] == GRADE_INTERRUPTED for window in all_fail_windows)
        )
        for window in all_fail_windows:
            self.assertEqual(window["missing_permille"], 1000)
            self.assertEqual(window["longest_run_permille"], 1000)
        ok_windows = self.v1["windows"]["MP-ALL-OK"]
        self.assertTrue(all(window["missing_points"] == 0 for window in ok_windows))

    def test_attribution_roots_and_candidates(self) -> None:
        by_gap = {item["gap_id"]: item for item in self.v1["attributions"]}
        # 终端单独故障：唯一归因 TERMINAL
        long_attr = next(
            item for item in self.v1["attributions"] if item["meter_id"] == "MP-LONG"
        )
        self.assertTrue(long_attr["unique_attribution"])
        self.assertEqual(long_attr["attributed_segment"], "TERMINAL")
        # 主站全链故障：主站为根因且置信度最高
        all_fail_attr = next(
            item for item in self.v1["attributions"]
            if item["meter_id"] == "MP-ALL-FAIL"
        )
        top = all_fail_attr["candidates"][0]
        self.assertEqual(top["segment"], "MASTER_CHANNEL")
        self.assertTrue(top["is_root"])
        self.assertEqual(
            sum(c["confidence_permille"] for c in all_fail_attr["candidates"]), 1000
        )
        # 终端+集中器并存：多候选，置信度和为 1000
        cross_attr = by_gap["MP-CROSS#G0000"]
        self.assertFalse(cross_attr["unique_attribution"])
        self.assertEqual(len(cross_attr["candidates"]), 2)
        self.assertEqual(
            sum(c["confidence_permille"] for c in cross_attr["candidates"]), 1000
        )

    def test_actions_cover_each_over_limit_gap_once(self) -> None:
        for result in (self.v1, self.v2):
            check = result["action_plan"]["coverage_check"]
            self.assertTrue(check["all_covered_exactly_once"])
            over_ids = sorted(
                gap["gap_id"] for gap in result["gaps"] if gap["over_limit"]
            )
            self.assertEqual(check["covered_gap_ids"], over_ids)
            # 排序：业务等级升序、严重程度降序、代价升序
            actions = result["action_plan"]["actions"]
            keys = [
                (
                    record["service_level"],
                    -record["severity_permille"],
                    record["cost"],
                    record["gap_id"],
                )
                for record in actions
            ]
            self.assertEqual(keys, sorted(keys))

    def test_incremental_matches_full_point_by_point(self) -> None:
        self.assertTrue(self.inc["diff_report"]["identical"])
        self.assertEqual(self.inc["diff_report"]["mismatches"], [])
        # 本次调整覆盖全部业务等级，因此计量点全量受影响，但仍需验证窗口级重算统计真实存在
        stats = self.inc["recompute_stats"]
        self.assertEqual(stats["recomputed_meter_count"], stats["full_meter_count"])
        self.assertGreater(stats["recomputed_window_count"], 0)
        self.assertEqual(stats["recomputed_window_count"], stats["full_window_count"])

    def test_partial_incremental_only_recomputes_affected_meters(self) -> None:
        """构造仅调整等级 1 上限的声明，验证增量范围确实是真子集。"""
        from dataclasses import replace

        from meter_health.model import Adjustment

        partial_policy = replace(
            self.bundle["policy_v1"],
            version="POLICY-PARTIAL",
            allowed_gap_ticks={1: 4, 2: 16, 3: 32},
        )
        adjustment = Adjustment(
            from_version="POLICY-V1",
            to_version="POLICY-PARTIAL",
            changes={"allowed_gap_ticks": {1: {"old": 8, "new": 4}}},
            reason="仅收紧等级1缺口上限",
        )
        report = pipeline.incremental_evaluate(
            self.bundle["meters"],
            self.bundle["records"],
            self.bundle["tasks"],
            self.bundle["health"],
            self.bundle["horizon"],
            self.bundle["policy_v1"],
            partial_policy,
            adjustment,
            self.v1,
        )
        self.assertTrue(report["diff_report"]["identical"])
        stats = report["recompute_stats"]
        self.assertLess(stats["recomputed_meter_count"], stats["full_meter_count"])
        self.assertLess(stats["recomputed_window_count"], stats["full_window_count"])
        affected = report["scope"]["recompute_meter_ids"]
        self.assertTrue(
            all(self.v1["model"]["meters"][mid]["service_level"] == 1 for mid in affected)
        )

    def test_action_only_adjustment_keeps_windows_unchanged(self) -> None:
        """只调整补采重试次数：窗口几何零重算，仅动作模拟与账目更新。"""
        from dataclasses import replace

        from meter_health.model import Adjustment

        action_policy = replace(
            self.bundle["policy_v1"],
            version="POLICY-ACTION",
            recall_max_retries=5,
        )
        adjustment = Adjustment(
            from_version="POLICY-V1",
            to_version="POLICY-ACTION",
            changes={"recall_max_retries": {"old": 2, "new": 5}},
            reason="仅提高补采重试次数",
        )
        report = pipeline.incremental_evaluate(
            self.bundle["meters"],
            self.bundle["records"],
            self.bundle["tasks"],
            self.bundle["health"],
            self.bundle["horizon"],
            self.bundle["policy_v1"],
            action_policy,
            adjustment,
            self.v1,
        )
        self.assertTrue(report["diff_report"]["identical"])
        self.assertEqual(report["scope"]["window_recompute_meters"], [])
        self.assertIn("recall_max_retries", report["scope"]["changed_parameters"])

    def test_affected_scope_identifies_changed_levels(self) -> None:
        scope = self.inc["scope"]
        self.assertEqual(
            set(scope["changed_service_levels"]), {1, 2, 3}
        )
        self.assertIn("recall_max_retries", scope["changed_parameters"])
        self.assertIn("bypass_switch_score_permille", scope["changed_parameters"])
        self.assertIn("degrade", scope["changed_parameters"])

    def test_accounting_adds_up(self) -> None:
        for result in (self.v1, self.v2):
            reconciliation = result["accounting"]["reconciliation"]
            self.assertTrue(reconciliation["adds_up"])
            detail = result["accounting"]["meter_detail"]
            totals = result["accounting"]["totals"]
            self.assertEqual(
                sum(item["total_periods"] for item in detail),
                totals["total_periods"],
            )
            self.assertEqual(
                sum(item["success_points"] for item in detail),
                totals["success_points"],
            )
            self.assertEqual(
                sum(item["over_limit_gap_count"] for item in detail),
                totals["over_limit_gap_count"],
            )

    def test_snapshot_versions_distinct(self) -> None:
        snap_v1 = self.v1["accounting"]["snapshot"]
        snap_v2 = self.v2["accounting"]["snapshot"]
        self.assertEqual(snap_v1["policy_version"], "POLICY-V1")
        self.assertEqual(snap_v2["policy_version"], "POLICY-V2")
        self.assertNotEqual(snap_v1["snapshot_id"], snap_v2["snapshot_id"])


if __name__ == "__main__":
    unittest.main()
