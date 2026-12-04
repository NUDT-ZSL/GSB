#!/usr/bin/env python3
"""采样裁决与守恒比对入口。

子命令：
  run          按配置默认路径执行 分层统计→预算分配→层级仲裁→抽样→折算比对→诊断→快照
  verify       以构造器内嵌真值重新执行验收核对并刷新 acceptance_report.json
  compare      载入两个快照逐站点逐类型比对（同版本不同内容报 E_VER）
  ever-demo    生成同版本号不同内容的快照对并演示 E_VER 比对
  snapshots    列出快照目录中的版本

示例：
  python3 run_sampling.py run
  python3 run_sampling.py run --config config/sampling_config_stress.json
  python3 run_sampling.py verify
  python3 run_sampling.py compare --old outputs/snapshots/snapshot_v001.json \
      --new outputs/snapshots/snapshot_v002.json --out outputs/snapshot_compare_v1_v2.json

仅使用 Python 标准库。
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from edge_sampler.io_utils import PROJECT_ROOT, dump_json, load_json
from edge_sampler.pipeline import run_pipeline, verify_from_outputs
from edge_sampler.snapshots import (
    build_snapshot,
    compare_snapshots,
    load_snapshot,
    next_version,
    save_snapshot,
    snapshot_from_report,
)


def _add_common_path_args(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--config", default=str(PROJECT_ROOT / "config" / "sampling_config.json"),
                        help="裁决配置 JSON（默认 config/sampling_config.json）")
    parser.add_argument("--events", default=None, help="事件流 JSONL 路径（覆盖配置）")
    parser.add_argument("--manifest", default=None, help="真值清单 JSON 路径（覆盖配置）")
    parser.add_argument("--sites", default=None, help="站点登记表 JSON 路径（覆盖配置）")
    parser.add_argument("--out-dir", default=None, help="输出目录（覆盖配置 paths.out_dir）")
    parser.add_argument("--snapshot-dir", default=None, help="快照目录（覆盖配置 paths.snapshot_dir）")


def cmd_run(args: argparse.Namespace) -> int:
    report = run_pipeline(
        args.config,
        path_overrides={
            "events": args.events,
            "manifest": args.manifest,
            "sites": args.sites,
            "out_dir": args.out_dir,
            "snapshot_dir": args.snapshot_dir,
        },
        snapshot_version=args.version,
        tag=args.tag,
        write_snapshot=not args.no_snapshot,
    )
    s = report["summary"]
    print("=" * 72)
    print(f"[run] tag={s['tag']} seed={s['seed']} sites={s['site_count']} cells={s['cell_count']}")
    print(f"[run] events={s['total_events']} retained={s['retained_events']} "
          f"unreconstructable={s['unreconstructable_count']}")
    print(f"[run] findings={s['finding_counts']} arb_conflicts={s['arb_conflict_count']}")
    print(f"[run] acceptance_passed={report['acceptance_passed']}")
    if report.get("snapshot"):
        print(f"[run] snapshot v{report['snapshot']['version']} -> {report['snapshot']['path']}")
    out_dir = Path(report["paths"]["out_dir"])
    print(f"[run] outputs -> {out_dir}")
    print("  - sampling_report.json / diagnostic_view.json / diagnostic_view.md")
    print("  - unreconstructable.json / findings.json / acceptance_report.json")
    print("  - legacy_comparison.json / retained_events.jsonl")
    return 0 if report["acceptance_passed"] else 2


def cmd_verify(args: argparse.Namespace) -> int:
    acceptance = verify_from_outputs(args.config)
    print("=" * 72)
    print(f"[verify] passed={acceptance['passed']}")
    for check in acceptance["checks"]:
        mark = "PASS" if check["passed"] else "FAIL"
        print(f"  [{mark}] {check['id']}: {check['name']}")
        if not check["passed"]:
            print(f"         detail={check.get('detail')}")
    return 0 if acceptance["passed"] else 2


def cmd_compare(args: argparse.Namespace) -> int:
    old = load_snapshot(args.old)
    new = load_snapshot(args.new)
    result = compare_snapshots(old, new)
    out_path = Path(args.out) if args.out else (
        PROJECT_ROOT / "outputs" / f"snapshot_compare_v{old.get('version')}_v{new.get('version')}.json"
    )
    dump_json(out_path, result)
    print(f"[compare] v{result['old_version']}({result.get('old_tag')}) -> "
          f"v{result['new_version']}({result.get('new_tag')})")
    print(f"[compare] summary={result['summary']}")
    if result["e_ver"]:
        print(f"[compare] E_VER: {result['e_ver']['message']}")
    for transition in result["transitions"]:
        print(f"  [transition] {transition['site_id']}/{transition['type']}: "
              f"{transition['transition']} k {transition['old_stride']}->{transition['new_stride']}")
    print(f"[compare] wrote {out_path}")
    return 0


def cmd_ever_demo(args: argparse.Namespace) -> int:
    """构造版本号相同、内容不同的两个快照，演示 E_VER 检测并落盘比对结果。"""
    demo_dir = Path(args.out_dir) if args.out_dir else PROJECT_ROOT / "outputs" / "ever_demo"
    demo_dir.mkdir(parents=True, exist_ok=True)
    base_config = load_json(PROJECT_ROOT / "config" / "sampling_config.json")
    cells_a = [
        {"site_id": "S01", "type": "FAULT", "final_stride": 1, "relative_deviation": 0.0,
         "reconstructable": True},
        {"site_id": "S02", "type": "LINK_STATE", "final_stride": 4, "relative_deviation": 0.02,
         "reconstructable": True},
    ]
    cells_b = [
        {"site_id": "S01", "type": "FAULT", "final_stride": 6, "relative_deviation": 0.31,
         "reconstructable": False},
        {"site_id": "S02", "type": "LINK_STATE", "final_stride": 4, "relative_deviation": 0.02,
         "reconstructable": True},
    ]
    snapshot_a = build_snapshot(
        version=99, tag="ever-demo-a", seed=20260601, config=base_config,
        cells=cells_a, findings=[], summary={"demo": "same-version-a"},
    )
    snapshot_b = build_snapshot(
        version=99, tag="ever-demo-b", seed=20260601, config=base_config,
        cells=cells_b, findings=[], summary={"demo": "same-version-b-changed"},
    )
    path_a = demo_dir / "snapshot_same_version_a.json"
    path_b = demo_dir / "snapshot_same_version_b.json"
    dump_json(path_a, snapshot_a)
    dump_json(path_b, snapshot_b)
    result = compare_snapshots(snapshot_a, snapshot_b)
    out_path = PROJECT_ROOT / "outputs" / "snapshot_compare_ever.json"
    dump_json(out_path, result)
    print(f"[ever-demo] pair: {path_a} / {path_b} (both version=99)")
    print(f"[ever-demo] E_VER emitted: {bool(result['e_ver'])} -> {out_path}")
    return 0 if result["e_ver"] else 2


def cmd_compare_current(args: argparse.Namespace) -> int:
    """载入旧快照，与当前 outputs/sampling_report.json 的结果逐单元比对。"""
    old = load_snapshot(args.old)
    report_path = Path(args.report) if args.report else PROJECT_ROOT / "outputs" / "sampling_report.json"
    report = load_json(report_path)
    current = snapshot_from_report(report, tag="current-report")
    result = compare_snapshots(old, current)
    out_path = Path(args.out) if args.out else (
        PROJECT_ROOT / "outputs" / f"snapshot_compare_v{old.get('version')}_current.json"
    )
    dump_json(out_path, result)
    print(f"[compare-current] old v{result['old_version']}({result.get('old_tag')}) "
          f"vs current report v{result['new_version']}")
    print(f"[compare-current] summary={result['summary']}")
    if result["e_ver"]:
        print(f"[compare-current] E_VER: {result['e_ver']['message']}")
    for transition in result["transitions"]:
        print(f"  [transition] {transition['site_id']}/{transition['type']}: "
              f"{transition['transition']} k {transition['old_stride']}->{transition['new_stride']}")
    print(f"[compare-current] wrote {out_path}")
    return 0


def cmd_snapshots(args: argparse.Namespace) -> int:
    snapshot_dir = Path(args.snapshot_dir) if args.snapshot_dir else PROJECT_ROOT / "outputs" / "snapshots"
    if not snapshot_dir.exists():
        print(f"[snapshots] 目录不存在: {snapshot_dir}")
        return 0
    for path in sorted(snapshot_dir.glob("snapshot_v*.json")):
        snapshot = load_snapshot(path)
        print(f"v{snapshot.get('version'):03d}  {path.name}  tag={snapshot.get('tag')}  "
              f"cells={len(snapshot.get('cells', []))}  hash={str(snapshot.get('content_hash'))[:12]}")
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="边缘观测网络自适应采样裁决台")
    sub = parser.add_subparsers(dest="command")

    run_parser = sub.add_parser("run", help="执行完整采样裁决流水线（默认子命令）")
    _add_common_path_args(run_parser)
    run_parser.add_argument("--version", type=int, default=None, help="快照版本号（默认递增）")
    run_parser.add_argument("--tag", default="default-adaptive", help="本次调整标签")
    run_parser.add_argument("--no-snapshot", action="store_true", help="不写版本快照")
    run_parser.set_defaults(func=cmd_run)

    verify_parser = sub.add_parser("verify", help="执行验收核对")
    verify_parser.add_argument("--config", default=str(PROJECT_ROOT / "config" / "sampling_config.json"))
    verify_parser.set_defaults(func=cmd_verify)

    compare_parser = sub.add_parser("compare", help="比对两个快照")
    compare_parser.add_argument("--old", required=True)
    compare_parser.add_argument("--new", required=True)
    compare_parser.add_argument("--out", default=None)
    compare_parser.set_defaults(func=cmd_compare)

    ever_parser = sub.add_parser("ever-demo", help="演示 E_VER 同版本内容变化")
    ever_parser.add_argument("--out-dir", default=None)
    ever_parser.set_defaults(func=cmd_ever_demo)

    current_parser = sub.add_parser("compare-current", help="旧快照与当前报告比对")
    current_parser.add_argument("--old", required=True)
    current_parser.add_argument("--report", default=None, help="当前 sampling_report.json")
    current_parser.add_argument("--out", default=None)
    current_parser.set_defaults(func=cmd_compare_current)

    list_parser = sub.add_parser("snapshots", help="列出快照版本")
    list_parser.add_argument("--snapshot-dir", default=None)
    list_parser.set_defaults(func=cmd_snapshots)

    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.command is None:
        args = parser.parse_args(["run"] + (argv or []))
    return int(args.func(args))


if __name__ == "__main__":
    raise SystemExit(main())
