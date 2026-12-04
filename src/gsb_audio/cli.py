"""Command line interface for the GSB seed-hall spatial audio pipeline."""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

from . import __version__
from .config import DEFAULT_PARAMS
from .generator import generate_sample
from .pipeline import run_pipeline
from .verify import run_acceptance


REPO_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_SAMPLE_DIR = REPO_ROOT / "samples" / "seed_hall"
DEFAULT_OUTPUT_DIR = REPO_ROOT / "outputs"
DEFAULT_SNAPSHOT_DIR = REPO_ROOT / "snapshots"


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="gsb-audio",
        description="种质资源库数字展厅：种子形态声源建模、VBAP 多声道渲染、焦点一致性与回放核对",
    )
    parser.add_argument("--version", action="version", version=f"gsb-audio {__version__}")
    sub = parser.add_subparsers(dest="command")

    p_gen = sub.add_parser("generate", help="用固定种子（重新）生成确定性样本目录")
    p_gen.add_argument("--sample-dir", type=Path, default=DEFAULT_SAMPLE_DIR)
    p_gen.add_argument("--seed", type=int, default=None, help="覆盖 master_seed（其余派生种子不变）")

    p_run = sub.add_parser("run", help="从样本目录读取并运行完整流水线 + 验收")
    p_run.add_argument("--sample-dir", type=Path, default=DEFAULT_SAMPLE_DIR)
    p_run.add_argument("--output-dir", type=Path, default=DEFAULT_OUTPUT_DIR)
    p_run.add_argument("--snapshot-dir", type=Path, default=DEFAULT_SNAPSHOT_DIR)
    p_run.add_argument("--no-snapshot", action="store_true", help="不写版本快照")
    p_run.add_argument("--skip-generate", action="store_true", help="样本缺失时不自动生成而报错")

    p_replay = sub.add_parser("replay-snapshot", help="按版本号识别快照并复现校验")
    p_replay.add_argument("--route-id", default=DEFAULT_PARAMS["output"]["snapshot_route_dir"])
    p_replay.add_argument("--version", required=True, help="如 v001")
    p_replay.add_argument("--sample-dir", type=Path, default=DEFAULT_SAMPLE_DIR)
    p_replay.add_argument("--snapshot-dir", type=Path, default=DEFAULT_SNAPSHOT_DIR)

    return parser


def cmd_generate(args: argparse.Namespace) -> int:
    params = dict(DEFAULT_PARAMS)
    if args.seed is not None:
        params["master_seed"] = int(args.seed)
        seeds = dict(params["generator_seeds"])
        for offset, key in enumerate(sorted(seeds)):
            seeds[key] = int(args.seed) * 1009 + offset * 7919
        params["generator_seeds"] = seeds
    info = generate_sample(args.sample_dir, params)
    print(f"[generate] 样本目录: {info['sample_dir']}")
    print(f"[generate] 标本 {info['specimen_count']} 件, 帧 {info['n_frames']} "
          f"(outbound {info['outbound_frame_count']} + return {info['return_frame_count']})")
    return 0


def cmd_run(args: argparse.Namespace) -> int:
    sample_dir = Path(args.sample_dir)
    if not (sample_dir / "params.json").exists():
        if args.skip_generate:
            print(f"[run] 样本目录缺少 params.json: {sample_dir}", file=sys.stderr)
            return 2
        print(f"[run] 未发现样本，使用固定种子生成到 {sample_dir}")
        generate_sample(sample_dir, DEFAULT_PARAMS)
    result = run_pipeline(
        sample_dir=sample_dir,
        output_dir=args.output_dir,
        snapshot_dir=args.snapshot_dir,
        make_snapshot=not args.no_snapshot,
    )
    report = run_acceptance(result)
    print("\n===== 验收结果 =====")
    for check in report["checks"]:
        mark = "PASS" if check["passed"] else "FAIL"
        print(f"[{mark}] {check['name']}: {check['detail']}")
    print(f"\n总计 {report['passed_count']}/{report['total_count']} 通过；总判定 "
          f"{'PASS' if report['all_passed'] else 'FAIL'}")
    print(f"报告: {Path(args.output_dir) / 'acceptance_report.json'}")
    print(f"诊断视图: {result.paths.get('diagnostic_svg')}")
    return 0 if report["all_passed"] else 1


def cmd_replay_snapshot(args: argparse.Namespace) -> int:
    import json

    from .config import RenderConfig, load_params
    from .panning import render_route
    from .scene import build_scene
    from .snapshot import SnapshotStore

    store = SnapshotStore(args.snapshot_dir)
    snapshot, arrays = store.load_snapshot(args.route_id, args.version)
    params = load_params(args.sample_dir)
    scene = build_scene(args.sample_dir, params)
    config = RenderConfig.from_params(params)
    current = render_route(
        scene.track.head_pos, scene.track.yaw_deg, scene.track.pitch_deg,
        scene.source_pos, scene.emission, scene.display_yaw_deg, config,
    )
    from .replay import compare_snapshot_arrays

    reproduction = compare_snapshot_arrays(current, arrays or {}, config)
    out = {
        "route_id": args.route_id,
        "version": args.version,
        "snapshot_written_utc": snapshot.get("written_utc"),
        "input_fingerprint": snapshot.get("input_fingerprint"),
        "reproduction": reproduction,
    }
    print(json.dumps(out, ensure_ascii=False, indent=2))
    return 0 if reproduction["snapshot_reproduction_consistent"] else 1


def main(argv: list[str] | None = None) -> int:
    parser = _build_parser()
    if argv is None:
        argv = sys.argv[1:]
    if not argv or argv[0] not in {"generate", "run", "replay-snapshot", "--version", "-h", "--help"}:
        argv = ["run", *argv]
    args = parser.parse_args(argv)
    if args.command == "run":
        return cmd_run(args)
    if args.command == "generate":
        return cmd_generate(args)
    if args.command == "replay-snapshot":
        return cmd_replay_snapshot(args)
    parser.print_help()
    return 2
