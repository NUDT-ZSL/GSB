#!/usr/bin/env python3
"""验收脚本：运行全部单元/验收测试并输出逐项结论。

用法: ./verify.py
退出码 0 表示全部验收项通过；非 0 表示存在失败。
"""

from __future__ import annotations

import os
import sys
import unittest

ROOT = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, ROOT)


def main() -> int:
    loader = unittest.TestLoader()
    suite = loader.discover(os.path.join(ROOT, "tests"),
                            pattern="test_*.py",
                            top_level_dir=ROOT)
    runner = unittest.TextTestRunner(verbosity=2, stream=sys.stdout)
    result = runner.run(suite)

    print("\n" + "=" * 72)
    print("验收对照（任务书验收条款）")
    print("=" * 72)
    checks = [
        ("固定种子确定性样本（同种子逐数组一致）",
         "SampleGeneratorTests.test_deterministic_same_seed"),
        ("通道/位深/几何声明可读取校验",
         "SampleGeneratorTests.test_declarations_and_truth"),
        ("E_CHAN 标识缺失/重复/数量不一致",
         "ValidationErrorTests.test_e_chan_*"),
        ("E_DEPTH 位深与取值范围不符",
         "ValidationErrorTests.test_e_depth_range"),
        ("E_ALIGN 偏移超容差/声明不一致/尺寸",
         "ValidationErrorTests.test_e_align_*"),
        ("E_EST 条件数超限并给出实测值",
         "ReportGuardAndCliTests.test_e_est_condition_limit_reported"),
        ("估计矩阵与真值逐元素误差 < 0.02",
         "FullRunAcceptanceTests.test_matrix_matches_ground_truth"),
        ("平坦区相关系数校正后显著下降",
         "FullRunAcceptanceTests.test_flat_correlation_significantly_drops"),
        ("噪声放大比未不合理抬升（max<1.5）",
         "FullRunAcceptanceTests.test_noise_amplification_reasonable"),
        ("边缘梯度/对比度保持且最差片段可追溯",
         "FullRunAcceptanceTests.test_edge_detail_preserved_and_worst_segment_reported"),
        ("边缘下降超限度时标记区域并进入清单",
         "FullRunAcceptanceTests.test_tight_edge_limit_marks_region_and_grades"),
        ("泄漏阶梯分级 L1->L2->L3 严格升级",
         "LadderMonotonicTests.test_leak_ladder_grades_strictly_rise"),
        ("固定种子两次运行逐项一致 + CLI 字节一致",
         "FullRunAcceptanceTests.test_reproducibility_item_by_item / "
         "ReportGuardAndCliTests.test_cli_two_runs_report_byte_identical"),
        ("报告字段/范围异常时非零退出并保留部分产物",
         "ReportGuardAndCliTests.test_report_range_violation_exits_with_partial / "
         "test_cli_report_fault_nonzero_exit"),
    ]
    for name, ref in checks:
        print(f"  - {name}\n      覆盖: {ref}")

    if result.wasSuccessful():
        print("\n[ACCEPTANCE PASS] 全部测试通过，验收条款满足。")
        return 0
    print(f"\n[ACCEPTANCE FAIL] 失败 {len(result.failures)} 项，"
          f"错误 {len(result.errors)} 项。")
    return 1


if __name__ == "__main__":
    sys.exit(main())
