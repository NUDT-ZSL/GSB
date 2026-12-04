#!/usr/bin/env python3
"""海底设施双波段融合工具命令行入口。

用法（在项目根目录的 Linux 终端执行）：

    python3 run.py                      # 固定种子生成 -> 全流程融合 -> 快照 -> 验收
    python3 run.py run --seed 20261205 --levels 4 --out snapshots
    python3 run.py list-snapshots
    python3 run.py check-snapshot snapshots/run_xxxx_pv-yyyy
    python3 run.py reconstruct-snapshot snapshots/run_xxxx_pv-yyyy

仅依赖 NumPy 与 Pillow（测试另需 pytest）。
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import numpy as np

from fusionlab.config import FusionConfig
from fusionlab.pipeline import run_pipeline
from fusionlab.pyramid import reconstruct_from_top
from fusionlab.snapshots import (
    SnapshotStore,
    StaleSnapshotError,
    SnapshotVersionError,
)


def _build_config(args: argparse.Namespace) -> FusionConfig:
    overrides = {}
    if getattr(args, "seed", None) is not None:
        overrides["seed"] = args.seed
    if getattr(args, "levels", None) is not None:
        overrides["pyramid_levels"] = args.levels
    if getattr(args, "size", None) is not None:
        overrides["size"] = args.size
    if getattr(args, "out", None) is not None:
        overrides["snapshots_root"] = args.out
    return FusionConfig(**overrides)


def cmd_run(args: argparse.Namespace) -> int:
    config = _build_config(args)
    result = run_pipeline(config, verbose=not args.quiet)
    print("\n=== 验收结果 ===")
    print(json.dumps({
        "passed": result.acceptance["passed"],
        "passed_count": result.acceptance["passed_count"],
        "total_count": result.acceptance["total_count"],
        "run_dir": str(result.run_dir),
        "param_version": config.param_version,
    }, ensure_ascii=False, indent=2))
    if not result.passed:
        print("\n存在未通过验收项，详见 reports/acceptance_report.json", file=sys.stderr)
        return 1
    print(f"\n完整报告: {result.paths['report_md']}")
    print(f"综合底图: {result.paths['fused_base_png']}")
    print(f"叠加图层: {result.paths['overlay_combined']}")
    return 0


def cmd_list(args: argparse.Namespace) -> int:
    store = SnapshotStore(args.out or "snapshots")
    runs = store.list_runs()
    if not runs:
        print(f"快照目录 {store.root} 下暂无运行记录。")
        return 0
    for path in runs:
        try:
            manifest = store.load_manifest(path)
            print(f"{path.name}  schema={manifest.get('schema_version')} "
                  f"param={manifest.get('param_version')} "
                  f"acceptance={manifest.get('acceptance_passed')} "
                  f"created={manifest.get('created_at_utc')}")
        except Exception as exc:  # noqa: BLE001
            print(f"{path.name}  [manifest 读取失败: {exc}]")
    return 0


def cmd_check_snapshot(args: argparse.Namespace) -> int:
    config = _build_config(args)
    store = SnapshotStore(config.snapshots_root)
    target = Path(args.snapshot)
    try:
        manifest = store.gate_for_reconstruction(target, config)
    except StaleSnapshotError as exc:
        print(f"[STALE] {exc}", file=sys.stderr)
        return 3
    except SnapshotVersionError as exc:
        print(f"[VERSION-ERROR] {exc}", file=sys.stderr)
        return 4
    print(f"[OK] 快照 {target} 通过版本闸门：{manifest['param_version']} "
          f"与当前参数版本 {config.param_version} 一致，层级结果可参与重构。")
    return 0


def cmd_reconstruct_snapshot(args: argparse.Namespace) -> int:
    config = _build_config(args)
    store = SnapshotStore(config.snapshots_root)
    target = Path(args.snapshot)
    try:
        loaded = store.load_fused_pyramid(target, config)
    except StaleSnapshotError as exc:
        print(f"[STALE] {exc}", file=sys.stderr)
        return 3
    except SnapshotVersionError as exc:
        print(f"[VERSION-ERROR] {exc}", file=sys.stderr)
        return 4

    rebuilt = reconstruct_from_top(loaded["fused_top"], loaded["fused_details"])
    rebuilt = np.clip(rebuilt, 0.0, 1.0)
    error = float(np.max(np.abs(rebuilt - loaded["fused_base"])))
    out_path = target / "reports" / "reconstructed_from_layers_check.json"
    payload = {
        "snapshot": str(target),
        "param_version": config.param_version,
        "reconstructed_pixels": int(rebuilt.size),
        "max_abs_error_vs_saved_base": error,
        "exact_within_1e-10": bool(error < 1e-10),
    }
    out_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(payload, ensure_ascii=False, indent=2))
    return 0 if error < 1e-10 else 5


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="run.py",
        description="深海观测站可见光/声学伪彩双波段拉普拉斯金字塔融合与核验工具",
    )
    def add_common_options(target: argparse.ArgumentParser) -> None:
        target.add_argument("--seed", type=int, default=None,
                            help="固定随机种子（默认 20261205）")
        target.add_argument("--levels", type=int, default=None,
                            help="拉普拉斯金字塔级数（默认 4）")
        target.add_argument("--size", type=int, default=None,
                            help="图像边长（默认 256）")
        target.add_argument("--out", type=str, default=None,
                            help="快照根目录（默认 snapshots）")

    add_common_options(parser)
    sub = parser.add_subparsers(dest="command")

    run_parser = sub.add_parser("run", help="执行完整融合流程（默认命令）")
    add_common_options(run_parser)
    run_parser.add_argument("--quiet", action="store_true", help="减少过程输出")
    run_parser.set_defaults(func=cmd_run)

    list_parser = sub.add_parser("list-snapshots", help="列出全部版本快照")
    list_parser.set_defaults(func=cmd_list)

    check_parser = sub.add_parser("check-snapshot", help="校验快照参数版本闸门")
    check_parser.add_argument("snapshot", type=str, help="快照目录路径")
    check_parser.set_defaults(func=cmd_check_snapshot)

    recon_parser = sub.add_parser("reconstruct-snapshot", help="通过闸门后用快照层级重构底图")
    recon_parser.add_argument("snapshot", type=str, help="快照目录路径")
    recon_parser.set_defaults(func=cmd_reconstruct_snapshot)

    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if getattr(args, "command", None) is None:
        args.command = "run"
        args.func = cmd_run
        args.quiet = False
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
