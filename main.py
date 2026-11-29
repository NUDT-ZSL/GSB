from __future__ import annotations

import argparse
import json
import sys
from collections import Counter
from pathlib import Path
from typing import Any

from signguide.analysis import analyze_project
from signguide.diagnostics import run_diagnostics
from signguide.incremental import incremental_update
from signguide.model import dump_project, project_fingerprint
from signguide.reference import compare_with_production
from signguide.sample import generate_project
from signguide.storage import ProjectStore, SnapshotError, StaleSnapshotError
from signguide.timeline import build_timeline


ROOT = Path(__file__).resolve().parent


def _project_path(out_dir: Path, version: int) -> Path:
    return out_dir / f"guide_project_v{version}.json"


def _save_json(value: Any, path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def _report_version(
    project: dict[str, Any],
    result: dict[str, Any],
    out_dir: Path,
    reference: dict[str, Any] | None = None,
    incremental: dict[str, Any] | None = None,
) -> dict[str, Any]:
    collisions = [record for frame in result["frames"] for record in frame["collisions"]]
    reach = [record for frame in result["frames"] for record in frame["reach_violations"]]
    try:
        project_file = str(_project_path(out_dir, int(project["version"])).relative_to(ROOT))
    except ValueError:
        project_file = str(_project_path(out_dir, int(project["version"])))
    compact_incremental = None
    if incremental is not None:
        compact_incremental = {
            "edit": incremental["edit"],
            "closure": incremental["closure"],
            "comparison": incremental["comparison"],
            "incremental_summary": incremental["incremental"]["summary"],
            "full_summary": incremental["full"]["summary"],
        }
    return {
        "version": int(project["version"]),
        "project_file": project_file,
        "fingerprint": project_fingerprint(project),
        "summary": result["summary"],
        "timeline": result["timeline"],
        "reference_fk": reference,
        "incremental": compact_incremental,
        "collision_rollup": {
            "by_collider": {
                f"{key[0]}/{key[1]}": count
                for key, count in sorted(
                    Counter((record["collider_id"], record["hand"]) for record in collisions).items()
                )
            },
            "top_frames": _top_collision_frames(result),
        },
        "reach_rollup": {
            "by_cause": dict(Counter(record["cause"] for record in reach)),
            "by_constraint": dict(Counter(record["constraint"] for record in reach)),
        },
    }


def _top_collision_frames(result: dict[str, Any], limit: int = 12) -> list[dict[str, Any]]:
    rows = []
    for frame in result["frames"]:
        if not frame["collisions"]:
            continue
        rows.append(
            {
                "frame": frame["frame"],
                "segment": frame["segment"],
                "max_depth": frame["collisions"][0]["depth"],
                "primary": frame["collisions"][0],
                "collision_count": len(frame["collisions"]),
            }
        )
    rows.sort(key=lambda row: (-row["max_depth"], row["frame"]))
    return rows[:limit]


def _print_summary(report: dict[str, Any]) -> None:
    print("手语导览工程校验完成")
    for version in report["versions"]:
        print(
            f"  v{version['version']}: {version['summary']['frame_count']} 帧, "
            f"穿插 {version['summary']['collision_count']} 条, "
            f"越界 {version['summary']['reach_violation_count']} 条, "
            f"竞态裁决 {version['summary']['race_decision_count']} 条"
        )
        if version["reference_fk"] is not None:
            reference = version["reference_fk"]
            print(
                "    独立参考 FK: "
                f"{'一致' if reference['match'] else '分歧'} "
                f"(旋转误差 {reference['max_rotation_error']:.3e}, "
                f"手部误差 {reference['max_hand_position_error']:.3e})"
            )
        if version["incremental"] is not None:
            incremental = version["incremental"]
            closure = incremental["closure"]
            comparison = incremental["comparison"]
            print(
                f"    增量闭包 {closure['affected_frame_intervals']}: "
                f"复用 {incremental['incremental_summary']['reused_frame_count']} 帧, "
                f"重算 {incremental['incremental_summary']['recomputed_frame_count']} 帧, "
                f"全量比对 {'一致' if comparison['match'] else '分歧'}"
            )
            if not comparison["match"]:
                print(
                    f"    首个分歧帧 {comparison['first_divergence_frame']}: "
                    f"{', '.join(comparison['first_divergence_fields'])}"
                )
    print(f"  陈旧快照守卫: {report['stale_guard']['result']} ({report['stale_guard']['message']})")
    print(f"  详细报告: {report['report_file']}")
    print(f"  SQLite: {report['database']}")


def command_demo(args: argparse.Namespace) -> int:
    out_dir = Path(args.out_dir).resolve()
    out_dir.mkdir(parents=True, exist_ok=True)
    db_path = Path(args.db).resolve()
    store = ProjectStore(db_path)
    if not args.keep_database:
        store.reset()

    project_v1 = generate_project(seed=args.seed, version=1)
    dump_project(project_v1, _project_path(out_dir, 1))
    result_v1 = analyze_project(project_v1)
    reference_v1 = compare_with_production(project_v1, result_v1["frames"])
    fingerprint_v1 = store.commit_version(project_v1, result_v1["frames"], expected_base_version=None)

    edit_sentence = {
        "target": "sentence",
        "id": "S3",
        "changes": {
            "translation": "展板标明无障碍设施分布图。",
            "subtitle_text": "展板标明无障碍设施分布图。",
        },
    }
    update_v2 = incremental_update(project_v1, result_v1, edit_sentence)
    project_v2 = update_v2["project"]
    dump_project(project_v2, _project_path(out_dir, 2))
    reference_v2 = compare_with_production(project_v2, update_v2["incremental"]["frames"])
    store.commit_version(project_v2, update_v2["incremental"]["frames"], expected_base_version=1)

    edit_hotspot = {
        "target": "hotspot",
        "id": "H2",
        "changes": {"anchor": [0.62, 0.92], "label": "右侧等候区（扩展热区）"},
    }
    update_v3 = incremental_update(project_v2, update_v2["incremental"], edit_hotspot)
    project_v3 = update_v3["project"]
    dump_project(project_v3, _project_path(out_dir, 3))
    reference_v3 = compare_with_production(project_v3, update_v3["incremental"]["frames"])
    store.commit_version(project_v3, update_v3["incremental"]["frames"], expected_base_version=2)

    stale_guard: dict[str, Any]
    try:
        store.load_snapshot(1)
    except StaleSnapshotError as exc:
        stale_guard = {"result": "rejected", "message": str(exc)}
    else:
        stale_guard = {"result": "FAILED", "message": "stale snapshot was accepted"}

    snapshot_v3 = store.load_snapshot(3, expected_fingerprint=project_fingerprint(project_v3))
    repository_guard = {
        "loaded_current_version": store.current_version(),
        "loaded_current_snapshot_frames": len(snapshot_v3),
        "v1_fingerprint": fingerprint_v1,
    }

    report = {
        "schema": "signguide.report.v1",
        "seed": args.seed,
        "database": str(db_path),
        "report_file": str((out_dir / "demo_report.json").resolve()),
        "versions": [
            _report_version(project_v1, result_v1, out_dir, reference=reference_v1),
            _report_version(
                project_v2,
                update_v2["incremental"],
                out_dir,
                reference=reference_v2,
                incremental=update_v2,
            ),
            _report_version(
                project_v3,
                update_v3["incremental"],
                out_dir,
                reference=reference_v3,
                incremental=update_v3,
            ),
        ],
        "stale_guard": stale_guard,
        "repository_guard": repository_guard,
        "acceptance": {
            "timeline_contiguous": all(
                timeline["integrity"]["contiguous"] for timeline in [
                    result_v1["timeline"],
                    update_v2["incremental"]["timeline"],
                    update_v3["incremental"]["timeline"],
                ]
            ),
            "reference_fk_all_match": all(
                comparison["match"] for comparison in (reference_v1, reference_v2, reference_v3)
            ),
            "incremental_all_match": all(
                update["comparison"]["match"] for update in (update_v2, update_v3)
            ),
            "stale_snapshot_rejected": stale_guard["result"] == "rejected",
        },
    }
    report_path = out_dir / "demo_report.json"
    _save_json(report, report_path)
    _print_summary(report)
    if not all(report["acceptance"].values()):
        print("验收检查存在失败项，请查看报告。", file=sys.stderr)
        return 1
    return 0


def command_gui(args: argparse.Namespace) -> int:
    store = ProjectStore(Path(args.db).resolve())
    project = store.load_project(args.version)
    frames = store.load_snapshot(
        int(project["version"]),
        expected_fingerprint=project_fingerprint(project),
    )
    timeline = build_timeline(project)
    result = {
        "project_version": int(project["version"]),
        "timeline": timeline,
        "frames": frames,
        "provenance": ["snapshot"] * len(frames),
    }
    return run_diagnostics(project, result)


def command_analyze(args: argparse.Namespace) -> int:
    from signguide.model import load_project

    project = load_project(args.project)
    result = analyze_project(project)
    reference = compare_with_production(project, result["frames"])
    payload = {
        "project": args.project,
        "reference_fk": reference,
        "summary": result["summary"],
        "timeline": result["timeline"],
        "frames": result["frames"],
    }
    _save_json(payload, Path(args.output).resolve())
    print(
        f"{result['summary']['frame_count']} 帧 -> {Path(args.output).resolve()}；"
        f"参考 FK {'一致' if reference['match'] else '分歧'}。"
    )
    return 0 if reference["match"] else 1


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="市级公共服务大厅远程手语导览工程")
    subparsers = parser.add_subparsers(dest="command")

    demo = subparsers.add_parser("demo", help="生成固定种子工程、执行两次局部编辑并验收")
    demo.add_argument("--seed", type=int, default=20261130)
    demo.add_argument("--db", default=str(ROOT / "data" / "guide.sqlite3"))
    demo.add_argument("--out-dir", default=str(ROOT / "artifacts"))
    demo.add_argument("--keep-database", action="store_true", help="不清理已有演示数据库")
    demo.set_defaults(func=command_demo)

    gui = subparsers.add_parser("gui", help="打开逐帧姿态、字幕和热区同步诊断视图")
    gui.add_argument("--db", default=str(ROOT / "data" / "guide.sqlite3"))
    gui.add_argument("--version", type=int, default=None)
    gui.set_defaults(func=command_gui)

    analyze = subparsers.add_parser("analyze", help="对指定工程 JSON 做全量分析")
    analyze.add_argument("project")
    analyze.add_argument("--output", default=str(ROOT / "artifacts" / "analysis.json"))
    analyze.set_defaults(func=command_analyze)
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if not hasattr(args, "func"):
        args = parser.parse_args(["demo", *(argv or [])])
    try:
        return int(args.func(args))
    except (SnapshotError, ValueError, OSError) as exc:
        print(f"错误：{exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())

