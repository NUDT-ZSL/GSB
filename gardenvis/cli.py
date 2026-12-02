"""命令行入口：generate / run / verify / view / compare。"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Sequence

from .config import load_config

REPO_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_CONFIG = REPO_ROOT / "config" / "default_config.json"


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="gardenvis",
        description="园林植被视锥剔除 + 深度金字塔层级遮挡 + 实例化批次 + 增量预演系统",
    )
    parser.add_argument("--config", default=str(DEFAULT_CONFIG), help="JSON 配置路径")
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_gen = sub.add_parser("generate", help="生成固定种子场景与解析参考并落盘")
    p_gen.add_argument("--profile", default="all",
                       help="garden / massive / nearfield / all（逗号分隔多个）")
    p_gen.add_argument("--seed", type=int, default=None)
    p_gen.add_argument("--no-reference", action="store_true")

    p_run = sub.add_parser("run", help="运行全流程并执行验收断言")
    p_run.add_argument("--profiles", default=None, help="逗号分隔，覆盖配置中的剖面")
    p_run.add_argument("--quick", action="store_true", help="快速冒烟（仅 garden+nearfield，降低采样）")
    p_run.add_argument("--no-maps", action="store_true")
    p_run.add_argument("--no-naive", action="store_true")
    p_run.add_argument("--no-incremental", action="store_true")

    sub.add_parser("verify", help="运行全流程 + 验收套件（等价于 run）")

    p_view = sub.add_parser("view", help="视图应用：加载快照并渲染俯视地图（校验遮挡版本）")
    p_view.add_argument("--snapshot", required=True, help="快照目录（含 snapshot.json）")
    p_view.add_argument("--scene-dir", default=None, help="场景目录（默认按快照 profile 从 data_dir 加载）")
    p_view.add_argument("--profile", default=None)
    p_view.add_argument("--view", default=None, help="视角 id（默认第一个）")
    p_view.add_argument("--out", default=None)
    p_view.add_argument("--force", action="store_true", help="跳过版本校验（仅排查用）")

    p_cmp = sub.add_parser("compare", help="比较两轮快照的逐视角可见差异")
    p_cmp.add_argument("--old", required=True)
    p_cmp.add_argument("--new", required=True)
    p_cmp.add_argument("--out", default=None)
    return parser


def _profiles_arg(value: str | None, default: list[str]) -> list[str]:
    if not value:
        return list(default)
    if value == "all":
        return ["garden", "massive", "nearfield"]
    return [p.strip() for p in value.split(",") if p.strip()]


def cmd_generate(args: argparse.Namespace) -> int:
    from .generator import generate_scene

    cfg = load_config(args.config if Path(args.config).exists() else None)
    profiles = _profiles_arg(args.profile, cfg.profiles)
    for profile in profiles:
        scene = generate_scene(profile, cfg, seed=args.seed,
                               compute_reference=not args.no_reference, write=True)
        print(f"[generate] {profile}: {len(scene.instances)} 实例, {len(scene.views)} 视角, "
              f"occluder_version={scene.occluder_version}, 输出 {cfg.data_path(profile)}")
    return 0


def cmd_run(args: argparse.Namespace) -> int:
    overrides = {}
    cfg = load_config(args.config if Path(args.config).exists() else None, overrides)
    if getattr(args, "profiles", None):
        cfg.profiles = _profiles_arg(args.profiles, cfg.profiles)
    if getattr(args, "quick", False):
        cfg.profiles = ["garden", "nearfield"]
        cfg.reference_samples = 16
        cfg.reference_samples_massive = 12
        cfg.query_samples = 24
    if getattr(args, "no_naive", False):
        cfg.run_naive_demo = False
    if getattr(args, "no_incremental", False):
        cfg.run_incremental_demo = False
    from .pipeline import run_full_pipeline
    from .acceptance import run_acceptance

    result = run_full_pipeline(cfg)
    report = run_acceptance(cfg, pipeline_result=result)
    return 0 if report["passed"] else 1


def cmd_view(args: argparse.Namespace) -> int:
    from .generator import load_scene
    from .snapshot import StaleSnapshotError, assert_fresh, load_snapshot, load_snapshot_arrays
    from .visualize import plot_snapshot_view

    cfg = load_config(args.config if Path(args.config).exists() else None)
    snap = load_snapshot(args.snapshot)
    profile = args.profile or snap.meta.get("profile")
    scene_dir = Path(args.scene_dir) if args.scene_dir else cfg.data_path(profile)
    scene = load_scene(scene_dir, cfg)
    if not args.force:
        try:
            assert_fresh(snap, scene)
        except StaleSnapshotError as exc:
            print(f"[viewer] 拒绝显示过期快照：{exc}", file=sys.stderr)
            print(f"[viewer] 快照版本={snap.occluder_version} 当前版本={scene.occluder_version}",
                  file=sys.stderr)
            return 2
    view_id = args.view or snap.meta["views"][0]["view_id"]
    out = Path(args.out) if args.out else Path(cfg.output_dir) / "viewer_maps" / \
        f"{snap.run_id}_{view_id}.png"
    arrays = load_snapshot_arrays(snap)
    path = plot_snapshot_view(scene, snap.meta, arrays, view_id, out)
    print(f"[viewer] 已渲染 {view_id} → {path}")
    return 0


def cmd_compare(args: argparse.Namespace) -> int:
    from .snapshot import compare_snapshots, load_snapshot, write_comparison

    old = load_snapshot(args.old)
    new = load_snapshot(args.new)
    comp = compare_snapshots(old, new)
    out = Path(args.out) if args.out else Path("output/reports/snapshot_compare_cli.json")
    write_comparison(comp, out)
    print(json.dumps({
        "old": old.run_id, "new": new.run_id,
        "total_added": comp["total_added"], "total_removed": comp["total_removed"],
        "out": str(out),
    }, ensure_ascii=False, indent=2))
    return 0


def main(argv: Sequence[str] | None = None) -> int:
    parser = _build_parser()
    args = parser.parse_args(argv)
    if args.cmd == "generate":
        return cmd_generate(args)
    if args.cmd in ("run", "verify"):
        return cmd_run(args)
    if args.cmd == "view":
        return cmd_view(args)
    if args.cmd == "compare":
        return cmd_compare(args)
    parser.error(f"未知命令: {args.cmd}")
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
