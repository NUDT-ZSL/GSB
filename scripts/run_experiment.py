"""端到端对照实验入口。

用法::

    python3 scripts/run_experiment.py [--budget BYTES] [--epochs N]
"""

import argparse
import sys
import os

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from ship_defect.run_experiment import ExperimentConfig, run_experiment
from ship_defect.utils.errors import ShipDefectError


def main():
    parser = argparse.ArgumentParser(description="分块稀疏 vs 全注意力对照实验")
    parser.add_argument("--budget", type=int, default=4_000_000,
                        help="显存预算（字节）")
    parser.add_argument("--epochs", type=int, default=25)
    parser.add_argument("--block-size", type=int, default=8)
    parser.add_argument("--window-blocks", type=int, default=1)
    parser.add_argument("--output-dir", default="outputs")
    args = parser.parse_args()

    cfg = ExperimentConfig(
        epochs=args.epochs,
        memory_budget_bytes=args.budget,
        block_size=args.block_size,
        window_blocks=args.window_blocks,
        output_dir=args.output_dir,
    )
    try:
        result = run_experiment(cfg)
    except ShipDefectError as exc:
        print(f"业务错误 {exc}", file=sys.stderr)
        return 2
    with open(result["report_path"], encoding="utf-8") as f:
        print(f.read())
    print(f"配置: {result['config_path']}")
    print(f"指标: {result['metrics_path']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
