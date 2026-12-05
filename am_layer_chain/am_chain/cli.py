from __future__ import annotations

import argparse
import sys
from pathlib import Path
from typing import Any, Dict, Optional

from .config import PipelineConfig
from .io_utils import read_json
from .sample import generate_sample_directory, load_sample, retarget_sample_layer_height
from .snapshots import compare_snapshots, list_snapshots, save_snapshot

PROJECT_ROOT = Path(__file__).resolve().parents[1]


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="am-layer-chain",
        description="离线增材制造层间结构重建、属性传递、偏差统计与悬空判定链",
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    subparsers.add_parser("doctor", help="检查 Python、NumPy、Matplotlib 与图形后端")

    sample_parser = subparsers.add_parser("sample", help="生成固定种子样本")
    sample_parser.add_argument("--seed", type=int, default=1008)
    sample_parser.add_argument("--layer-height", type=float, default=0.5)
    sample_parser.add_argument("--sparse-keep-prob", type=float, default=0.08)
    sample_parser.add_argument("--out", default=None, help="样本目录，默认 data/sample_seed<seed>_h<h>")

    reconstruct_parser = subparsers.add_parser("reconstruct", help="运行重建核验链并写快照")
    reconstruct_parser.add_argument("--sample", required=True, help="sample 命令输出的样本目录")
    reconstruct_parser.add_argument("--out", default=None, help="运行结果目录，默认 runs/current")
    reconstruct_parser.add_argument("--layer-height", type=float, default=None, help="层高参数，覆盖样本清单")
    reconstruct_parser.add_argument("--tolerance", type=float, default=None, help="超差容差，默认 0.10")
    reconstruct_parser.add_argument("--normal-angle-tol", type=float, default=None)
    reconstruct_parser.add_argument("--overhang-threshold", type=float, default=None)
    reconstruct_parser.add_argument("--lookback-layers", type=int, default=None)
    reconstruct_parser.add_argument("--voxel-size", type=float, default=None)
    reconstruct_parser.add_argument("--ray-spacing", type=float, default=None)
    reconstruct_parser.add_argument("--seed", type=int, default=None)
    reconstruct_parser.add_argument("--mode", choices=["full", "incremental"], default="full")
    reconstruct_parser.add_argument("--base-snapshot", default=None, help="增量模式的上一版快照目录")
    reconstruct_parser.add_argument("--affected-layers", default=None, help="受影响层区间，如 3:5 或 3,4")
    reconstruct_parser.add_argument("--snapshot-root", default=None, help="快照根目录，默认 snapshots")
    reconstruct_parser.add_argument("--snapshot-version", default=None)
    reconstruct_parser.add_argument("--no-snapshot", action="store_true")

    view_parser = subparsers.add_parser("view", help="打开交互诊断视图或导出 PNG")
    view_parser.add_argument("--run", default=None, help="reconstruct 输出目录，默认 runs/current")
    view_parser.add_argument("--save", default=None, help="保存诊断 PNG 后退出（使用 Agg 后端）")
    view_parser.add_argument("--layer", type=int, default=None, help="初始高亮层号")
    view_parser.add_argument("--segment", default=None, help="初始高亮支撑段编号")

    snapshot_parser = subparsers.add_parser("snapshot", help="快照管理与比对")
    snapshot_subparsers = snapshot_parser.add_subparsers(dest="snapshot_command", required=True)
    snapshot_list = snapshot_subparsers.add_parser("list")
    snapshot_list.add_argument("--root", default=str(PROJECT_ROOT / "snapshots"))
    snapshot_compare = snapshot_subparsers.add_parser("compare")
    snapshot_compare.add_argument("--old", required=True)
    snapshot_compare.add_argument("--new", required=True)
    snapshot_compare.add_argument("--out", default=None, help="比对报告 JSON 路径")

    verify_parser = subparsers.add_parser("verify", help="运行验收自检：样本、判定、增量一致性与视图")
    verify_parser.add_argument("--project-root", default=str(PROJECT_ROOT))
    return parser


def cmd_doctor(_args: argparse.Namespace) -> int:
    import matplotlib
    import numpy as np

    print(f"Python: {sys.version.split()[0]} ({sys.executable})")
    print(f"NumPy: {np.__version__}")
    print(f"Matplotlib: {matplotlib.__version__}")
    print(f"Matplotlib backend: {matplotlib.get_backend()}")
    print(f"DISPLAY: {__import__('os').environ.get('DISPLAY', '<unset>')}")
    try:
        import tkinter

        root = tkinter.Tk()
        root.destroy()
        print("Tk graphical terminal: OK")
    except Exception as exc:  # noqa: BLE001
        print(f"Tk graphical terminal: UNAVAILABLE ({type(exc).__name__}: {exc})")
        print("交互视图可改用 `python run.py view --run <run> --save diagnostic.png` 导出。")
    return 0


def cmd_sample(args: argparse.Namespace) -> int:
    from .sample import generate_sample_directory

    output = args.out or PROJECT_ROOT / "data" / f"sample_seed{args.seed}_h{args.layer_height:.3f}"
    path = generate_sample_directory(args.seed, args.layer_height, output, args.sparse_keep_prob)
    manifest = read_json(path / "sample_manifest.json")
    print(f"样本目录: {path}")
    print(f"种子={manifest['seed']} 层高={manifest['layer_height']} 点数={manifest['point_count']} 层数={manifest['layer_count']}")
    print(f"稀疏层区间: {manifest['sparse_layer_intervals']}")
    print("悬空段标记:")
    for marker in manifest["dangling_markers"]:
        print(f"  - {marker['marker_id']} {marker['segment_id']} {marker['kind']} start=L{marker['start_layer']}")
    return 0


def _config_from_sample(sample: Dict[str, Any], args: argparse.Namespace) -> PipelineConfig:
    manifest = sample["manifest"]
    cfg = PipelineConfig(seed=int(manifest.get("seed", 1008)), layer_height=float(manifest.get("layer_height", 0.5)))
    overrides = {
        "layer_height": args.layer_height,
        "tolerance": args.tolerance,
        "normal_angle_tol_deg": args.normal_angle_tol,
        "overhang_threshold": args.overhang_threshold,
        "lookback_layers": args.lookback_layers,
        "voxel_size": args.voxel_size,
        "ray_spacing": args.ray_spacing,
        "seed": args.seed,
    }
    for key, value in overrides.items():
        if value is not None:
            setattr(cfg, key, value)
    return cfg


def cmd_reconstruct(args: argparse.Namespace) -> int:
    from .pipeline import run_pipeline

    sample_dir = Path(args.sample)
    if not sample_dir.exists():
        sample_dir = PROJECT_ROOT / args.sample
    sample = load_sample(sample_dir)
    cfg = _config_from_sample(sample, args)
    if args.layer_height is not None and abs(float(args.layer_height) - float(sample["manifest"]["layer_height"])) > 1.0e-12:
        retarget_sample_layer_height(sample, cfg.layer_height)

    out_dir = Path(args.out) if args.out else PROJECT_ROOT / "runs" / "current"
    if not out_dir.is_absolute():
        out_dir = PROJECT_ROOT / out_dir

    result = run_pipeline(
        sample,
        cfg,
        output_dir=out_dir,
        mode=args.mode,
        base_snapshot=args.base_snapshot,
        affected_layers=args.affected_layers,
        write_files=True,
    )

    snapshot_path = None
    if not args.no_snapshot:
        snapshot_root = Path(args.snapshot_root) if args.snapshot_root else PROJECT_ROOT / "snapshots"
        if not snapshot_root.is_absolute():
            snapshot_root = PROJECT_ROOT / snapshot_root
        snapshot_path = save_snapshot(
            snapshot_root,
            result["mesh"],
            result["atlas_bundle"]["atlas"],
            result["atlas_bundle"]["vertex_mapping_rows"],
            cfg,
            sample_dir,
            version=args.snapshot_version,
            layer_cache_dir=out_dir / "layer_cache",
            extra_meta={"run_dir": str(out_dir), "mode": args.mode},
        )

    print(f"运行目录: {out_dir}")
    print(f"网格顶点={len(result['mesh']['vertices'])} 三角面={len(result['mesh']['faces'])}")
    print(f"射线={result['ray_summary']['ray_count']} 命中={result['ray_summary']['hit_ray_count']} "
          f"截断={result['ray_summary']['truncated_ray_count']} 平均步数={result['ray_summary']['mean_steps']:.2f}")
    print(f"稀疏层: {result['sparse_layers']}")
    print(f"法线补齐最大夹角={result['normal_report']['sparse_max_angle_deg']:.2f}° "
          f"阈值={cfg.normal_angle_tol_deg}° 通过={result['normal_report']['passed']}")
    print(f"超差层: {result['deviation']['over_layer_ids']}")
    print(f"结构动作: {len(result['actions_report']['actions'])} 项")
    for action in result["actions_report"]["actions"]:
        print(f"  - {action['action_id']} {action['segment_id']} L{action['start_layer']} {action['judgement_type']}")
    if snapshot_path is not None:
        print(f"快照目录: {snapshot_path}")
    print("诊断视图: `python run.py view --run " + str(out_dir) + "`")
    return 0


def cmd_view(args: argparse.Namespace) -> int:
    run_dir = Path(args.run) if args.run else PROJECT_ROOT / "runs" / "current"
    if not run_dir.is_absolute():
        run_dir = PROJECT_ROOT / run_dir
    if args.save:
        from .view import render_run_to_png

        output = Path(args.save)
        if not output.is_absolute():
            output = PROJECT_ROOT / output
        path = render_run_to_png(run_dir, output, initial_layer=args.layer, initial_segment=args.segment)
        print(f"诊断视图已保存: {path}")
        return 0
    from .view import show_run_interactive

    show_run_interactive(run_dir, initial_layer=args.layer, initial_segment=args.segment)
    return 0


def cmd_snapshot(args: argparse.Namespace) -> int:
    if args.snapshot_command == "list":
        rows = list_snapshots(args.root)
        if not rows:
            print(f"暂无快照: {args.root}")
            return 0
        for row in rows:
            print(f"{row['version']}  {row['path']}  vertices={row['meta'].get('vertex_count')}")
        return 0
    report = compare_snapshots(args.old, args.new, args.out)
    print(f"比对报告: {args.out or '(stdout)'}")
    print(
        f"顶点 old={report['old_vertex_count']} new={report['new_vertex_count']} "
        f"common={report['common_vertices_by_ray_uid']} "
        f"pos_max={report['position_max_abs_diff']:.3e} "
        f"normal_max_angle={report['normal_max_angle_deg']:.3e}°"
    )
    for interval in report["changed_layer_intervals"]:
        print(
            f"变化层区间 L{interval['start_layer']}:L{interval['end_layer']} "
            f"old_vertices={interval['old_vertex_count']} new_vertices={interval['new_vertex_count']}"
        )
    if args.out is None:
        import json

        print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0


def cmd_verify(args: argparse.Namespace) -> int:
    from .selfcheck import run_verification

    report = run_verification(Path(args.project_root))
    print("\n=== 验收自检 ===")
    for check in report["checks"]:
        status = "PASS" if check["passed"] else "FAIL"
        print(f"[{status}] {check['name']}: {check['detail']}")
    print(f"报告: {report['report_path']}")
    return 0 if report["passed"] else 1


def main(argv: Optional[list[str]] = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    handlers = {
        "doctor": cmd_doctor,
        "sample": cmd_sample,
        "reconstruct": cmd_reconstruct,
        "view": cmd_view,
        "snapshot": cmd_snapshot,
        "verify": cmd_verify,
    }
    try:
        return handlers[args.command](args)
    except KeyboardInterrupt:
        print("\n已中断。")
        return 130
    except Exception as exc:  # noqa: BLE001
        print(f"命令失败: {type(exc).__name__}: {exc}", file=sys.stderr)
        raise


if __name__ == "__main__":
    raise SystemExit(main())
