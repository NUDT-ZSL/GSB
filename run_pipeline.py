#!/usr/bin/env python3
"""乳品发酵曲线形态分析 —— 实现入口。

用法：
    python run_pipeline.py generate   # 用固定种子生成 samples/ 样本与真值
    python run_pipeline.py analyze    # 读取 samples/ 分析并写出 output/ 档案与清单
    python run_pipeline.py all        # 生成 + 分析 + 验收（推荐）
    python run_pipeline.py verify     # 对 output/ 结果运行验收核对
    python run_pipeline.py read B003  # 按批号读取批次档案摘要
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))


def _ensure_numpy() -> None:
    try:
        import numpy  # noqa: F401
    except ImportError:
        print("缺少 NumPy，请先安装运行依赖：python3 -m pip install -r requirements.txt", file=sys.stderr)
        raise SystemExit(2)


def main(argv: list[str] | None = None) -> int:
    _ensure_numpy()
    from dairy_lab import config as C
    from dairy_lab.archive import archive_path_for, load_batch_archive
    from dairy_lab.generator import generate_and_write
    from dairy_lab.pipeline import run_analysis
    from dairy_lab.verify import run_acceptance

    parser = argparse.ArgumentParser(description="发酵乳曲线形态平滑/特征/距离/归因/分级流水线")
    sub = parser.add_subparsers(dest="cmd")
    sub.add_parser("generate", help="生成确定性样本数据（samples/）")
    sub.add_parser("analyze", help="读取样本并写出批次档案与分级清单（output/）")
    sub.add_parser("all", help="依次执行 generate、analyze、验收")
    sub.add_parser("verify", help="运行验收并写出 output/acceptance_report.json")
    read_parser = sub.add_parser("read", help="按批号读取批次档案")
    read_parser.add_argument("batch_id", help="批号，如 B003")
    args = parser.parse_args(argv)
    if args.cmd is None:
        args.cmd = "all"

    if args.cmd == "generate":
        dataset = generate_and_write()
        print(f"已生成 {len(dataset.batches)} 个批号曲线与标准样到 {C.SAMPLES_DIR}")
        print(f"注入异常真值 {len(dataset.truth_records)} 条 -> {C.INJECTION_TRUTH_JSON}")
        return 0

    if args.cmd == "analyze":
        summary = run_analysis()
        print("分析完成：")
        print(json.dumps({
            "batch_count": summary["batch_count"],
            "grade_counts": summary["grade_counts"],
            "threshold": summary["detection"]["threshold"],
            "threshold_method": summary["detection"]["threshold_method"],
            "density_bandwidth": summary["detection"]["density"]["bandwidth"],
            "archives": str(C.ARCHIVE_DIR),
            "grading_list": str(C.GRADING_CSV),
            "report": str(C.REPORT_MD),
        }, ensure_ascii=False, indent=2))
        return 0

    if args.cmd == "all":
        generate_and_write()
        summary = run_analysis()
        report = run_acceptance()
        print(f"\n分级计数：{summary['grade_counts']}")
        print(f"自适应阈值：{summary['detection']['threshold']}（{summary['detection']['threshold_method']}），"
              f"KDE 带宽 h={summary['detection']['density']['bandwidth']}")
        print(f"验收：{report['passed_count']}/{report['check_count']} 项通过 -> {C.ACCEPTANCE_JSON}")
        for check in report["checks"]:
            mark = "PASS" if check["passed"] else "FAIL"
            print(f"  [{mark}] {check['name']}")
        if not report["overall_passed"]:
            print("\n验收未全部通过，请查看 output/acceptance_report.json", file=sys.stderr)
            return 1
        print(f"\n报告：{C.REPORT_MD}")
        print(f"分级清单：{C.GRADING_CSV}")
        return 0

    if args.cmd == "verify":
        report = run_acceptance()
        print(f"验收：{report['passed_count']}/{report['check_count']} 项通过")
        for check in report["checks"]:
            mark = "PASS" if check["passed"] else "FAIL"
            print(f"  [{mark}] {check['name']} :: {json.dumps(check['detail'], ensure_ascii=False)[:200]}")
        return 0 if report["overall_passed"] else 1

    if args.cmd == "read":
        record = load_batch_archive(args.batch_id)
        feat = record["morphological_features"]
        det = record["detection"]["per_batch"]
        grade = record["grading"]
        print(f"批号 {record['batch_id']}  等级：{grade['grade']}  异常判定：{det['conclusion']}")
        print(f"异常分数 {det['anomaly_score']}（阈值 {record['detection']['cohort']['threshold']}，"
              f"方法 {record['detection']['cohort']['threshold_method']}，KDE h={record['detection']['cohort']['density']['bandwidth']}）")
        print(f"峰位 {feat['peak_t_min']} min；FWHM {feat['fwhm_min']} min；"
              f"上升/下降斜率 {feat['rise_slope_abs_ru_per_min']}/{feat['fall_slope_abs_ru_per_min']} RU/min")
        print(f"候选峰记录 {len(feat['candidate_peaks'])} 条：")
        for cand in feat["candidate_peaks"]:
            print(f"  - {cand.get('candidate_id')} {cand['kind']} @ {cand.get('time_min', cand.get('time_center_min'))} min")
        print(f"归因：{record['attribution']['conclusion']}")
        for ev in record["evidence_index"]:
            print(f"  [{ev['evidence_id']}] {ev['evidence_text']}")
        print(f"\n完整档案：{archive_path_for(args.batch_id)}")
        return 0

    return 2


if __name__ == "__main__":
    raise SystemExit(main())
