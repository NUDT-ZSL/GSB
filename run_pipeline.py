#!/usr/bin/env python3
"""组件入口：python3 run_pipeline.py --input data --output outputs"""

import argparse

from rfi_pipeline.pipeline import run


def main():
    ap = argparse.ArgumentParser(description="多模型频谱片段分类与干扰归因流水线")
    ap.add_argument("--input", default="data", help="输入目录")
    ap.add_argument("--output", default="outputs", help="输出目录")
    ap.add_argument("--threshold", type=float, default=0.5,
                    help="高分歧阈值（研究员给定）")
    ap.add_argument("--trust-confidence", type=float, default=0.7,
                    help="可信天体信号最低融合置信度")
    args = ap.parse_args()
    report = run(args.input, args.output, args.threshold, args.trust_confidence)
    c = report["counts"]
    print(f"片段总数={c['segments_total']} 高分歧={c['high_disagreement']} "
          f"可信={c['trusted']} 复核={c['review']} 错误={c['errors']}")
    if report["label_check"]:
        lc = report["label_check"]
        print(f"标注核对: {lc['n_correct']}/{lc['n_checked']} "
              f"准确率={lc['accuracy']}")
    print(f"运行指纹={report['run_fingerprint']} 输出目录={args.output}")


if __name__ == "__main__":
    main()
