"""Command line entry: ``python -m acoustic_audit.cli run``."""
from __future__ import annotations

import argparse
import sys
import time

import numpy as np

from . import __version__
from .config import OUTPUTS_DIR, SEED
from .pipeline import run_all


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="固定种子房间声学计算图：图变换与梯度核对离线审计")
    parser.add_argument("command", nargs="?", default="run",
                        choices=["run", "generate"], help="run=全流程；generate=仅生成样例图")
    parser.add_argument("--out", default=None, help="输出目录（默认 outputs/）")
    parser.add_argument("--no-regenerate", action="store_true",
                        help="复用 data/graphs 中已有样例图，不重新生成")
    args = parser.parse_args(argv)

    print(f"[acoustic_audit {__version__}] seed={SEED} numpy={np.__version__} "
          f"python={sys.version.split()[0]}")
    if args.command == "generate":
        from .generator import generate_all
        paths = generate_all()
        for name, path in paths.items():
            print(f"  generated {name} -> {path}")
        return 0

    started = time.time()
    result = run_all(outputs_root=args.out or OUTPUTS_DIR,
                     regenerate=not args.no_regenerate)
    index = result["index"]
    main_run = index["main_run"]
    boundary = index["boundary_scenario"]
    fp = index["fp_scenario"]
    print("-" * 72)
    print(f"验证: {index['validation']['graph_count']} 张图，"
          f"非法跳过 {index['validation']['invalid_files']}")
    print(f"主图梯度核对: all_within={main_run['comparison_all_within']} "
          f"over={main_run['n_over_tolerance']} "
          f"worst_node_max_rel={main_run['worst_node_max_rel_err']:.3e} "
          f"tol={main_run['comparison_tolerance']}")
    print(f"安全融合等价: {main_run['safe_fusion_equivalent']}；"
          f"融合产物 {len(main_run['safe_fusion_products'])} 个")
    print(f"边界样本: 安全融合等价={boundary['safe_fusion_equivalent']}；"
          f"激进合并判定={boundary['naive_verdict']}；"
          f"受影响节点={boundary['affected_original_nodes']}；"
          f"频段={boundary['affected_bands'].get('range_hz')} Hz")
    print(f"有限精度样本归因类: {fp['primary_classes']}")
    for kind, info in index["incremental"].items():
        print(f"增量重算[{kind}]: 重算 {info['recomputed_node_count']} 节点 / "
              f"复用 {info['reused_node_count']} 节点；"
              f"缓存复用严格一致={info['reuse_exact']}")
    print("-" * 72)
    print("总体判定: " + result["consolidated"]["overall_verdict"])
    print(f"完成，用时 {time.time() - started:.1f}s；产物目录: "
          f"{args.out or OUTPUTS_DIR}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
