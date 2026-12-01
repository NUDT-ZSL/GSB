"""可重复执行的运行入口：生成样本、模式划分、写出并重新读取批次档案。"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

from wafer_gmm.config import load_config
from wafer_gmm.pipeline import run_pipeline


def main() -> None:
    parser = argparse.ArgumentParser(description="晶圆缺陷 GMM 模式划分流水线")
    parser.add_argument("--config", default="config/default_config.json",
                        help="JSON 配置文件路径")
    parser.add_argument("--report", default="artifacts/pipeline_report.json",
                        help="汇总报告输出路径")
    args = parser.parse_args()

    cfg = load_config(args.config)
    result = run_pipeline(cfg)
    report_path = Path(args.report)
    report_path.parent.mkdir(parents=True, exist_ok=True)
    report_path.write_text(
        json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")

    print(f"批次: {result['process_summary']['batch_id']}")
    print(f"晶圆数: {result['n_wafers']}  特征维度: {result['feature_dimension']}")
    print(f"选择成分数: {result['selected_k']}（参考实现: "
          f"{result['reference_selected_k']}）")
    print(f"隐藏标签一致率: "
          f"{result['hidden_label_agreement']['agreement_rate']:.3f}")
    print(f"独立复核一致: {result['cross_check']['consistent']}")
    print(f"人工构造晶圆复核一致: "
          f"{result['synthetic_check']['posterior_match']}，"
          f"过渡检出: {result['synthetic_check']['any_transition_detected']}")
    print(f"异常晶圆数: {len(result['anomalies'])}")
    print(f"档案重读复算: {result['reload_report']}")
    print(f"档案目录: {result['archive_dir']}")
    print(f"汇总报告: {report_path}")


if __name__ == "__main__":
    main()
