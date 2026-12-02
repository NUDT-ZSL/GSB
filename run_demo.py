"""本地命令入口：生成数据、跑基准/自适应、输出全部报告。

用法：
  python run_demo.py                 # 全流程（默认阈值）
  python run_demo.py --threshold 0.2 # 指定切换阈值
  python run_demo.py --rerun-threshold 0.6  # 额外做阈值增量复用核验
  python run_demo.py --job job_00    # 只打印单个作业的详细报告
"""

from __future__ import annotations

import argparse
import json
import os

from adaptive_engine import config, pipeline
from adaptive_engine.report import render_text_report


def main():
    parser = argparse.ArgumentParser(description="本地自适应切片查询引擎")
    parser.add_argument("--threshold", type=float,
                        default=config.DEFAULT_SWITCH_THRESHOLD,
                        help="自适应切换阈值（相对偏离比例）")
    parser.add_argument("--rerun-threshold", type=float, default=None,
                        help="修改后的阈值，触发增量复用与全量重跑比对")
    parser.add_argument("--job", default=None, help="只输出指定作业明细")
    parser.add_argument("--seed", type=int, default=config.SEED)
    args = parser.parse_args()

    bundle = pipeline.run_all(args.threshold, config.WORK_DIR, args.seed)
    text_path = pipeline.write_reports(bundle)

    summaries = bundle["summaries"]
    if args.job:
        summaries = [s for s in summaries if s["job_id"] == args.job]
        if not summaries:
            raise SystemExit(f"未找到作业 {args.job}")
    for summary in summaries:
        print(render_text_report(summary))
        print()

    print("=" * 72)
    print("逐作业代价对比:")
    for comp in bundle["cost_comparison"]:
        print(json.dumps(comp, ensure_ascii=False))
    print("-" * 72)
    print("总览:", json.dumps(bundle["overview"], ensure_ascii=False))
    print(f"完整报告已写入: {text_path}")
    print(f"JSON 报告: {os.path.join(config.REPORT_DIR, 'full_report.json')}")

    if args.rerun_threshold is not None:
        delta = pipeline.rerun_with_threshold(bundle, args.rerun_threshold)
        delta_path = os.path.join(config.REPORT_DIR,
                                  "threshold_rerun.json")
        with open(delta_path, "w", encoding="utf-8") as fh:
            json.dump(delta, fh, ensure_ascii=False, indent=2)
        print("-" * 72)
        print("阈值增量复用结果:")
        print(json.dumps(delta, ensure_ascii=False, indent=2))
        print(f"阈值增量报告已写入: {delta_path}")


if __name__ == "__main__":
    main()
