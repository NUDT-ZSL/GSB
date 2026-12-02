from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

from archery_replay.engine import run_simulation
from archery_replay.generator import DEFAULT_SEED, generate_scenario_files
from archery_replay.loader import load_scenario
from archery_replay.recompute import compare_local_with_full, local_recompute
from archery_replay.report import (
    dump_json,
    render_local_comparison,
    render_replay_report,
    render_version_diff,
)
from archery_replay.storage import SnapshotStore


def _read_seed(data_dir: Path) -> int:
    config_path = data_dir / "config.json"
    if not config_path.exists():
        return DEFAULT_SEED
    try:
        config = json.loads(config_path.read_text(encoding="utf-8"))
        seed = config.get("seed", DEFAULT_SEED)
        return seed if isinstance(seed, int) and not isinstance(seed, bool) else DEFAULT_SEED
    except (OSError, json.JSONDecodeError):
        return DEFAULT_SEED


def _write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def _console_summary(label: str, result: dict[str, Any]) -> str:
    summary = result["summary"]
    return (
        f"{label}: 出手 {summary['fire_count']}，取消 {summary['cancel_count']}，"
        f"并列 {summary['tie_count']}，溢出记录 {summary['overflow_record_count']}，"
        f"参数错误 {len(result['issues'])}"
    )


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description=(
            "确定性射箭行动队列复盘内核：生成固定种子数据、推进队列、"
            "持久化 SQLite 版本快照并核对局部/全量重算。"
        )
    )
    parser.add_argument(
        "--seed",
        type=int,
        default=None,
        help=f"覆盖生成器种子；数据不存在时默认 {DEFAULT_SEED}",
    )
    parser.add_argument(
        "--regenerate",
        action="store_true",
        help="强制用固定种子重写 data 目录中的参数、动作和事件文件",
    )
    parser.add_argument(
        "--data-dir",
        default="data",
        help="输入数据目录（默认 data）",
    )
    parser.add_argument(
        "--output-dir",
        default="outputs",
        help="结果输出目录（默认 outputs）",
    )
    parser.add_argument(
        "--db",
        default="data/replay.sqlite3",
        help="SQLite 快照数据库路径（默认 data/replay.sqlite3）",
    )
    parser.add_argument(
        "--reset-db",
        action="store_true",
        help="启动前删除旧 SQLite 数据库",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    data_dir = Path(args.data_dir)
    output_dir = Path(args.output_dir)
    db_path = Path(args.db)
    data_dir.mkdir(parents=True, exist_ok=True)
    output_dir.mkdir(parents=True, exist_ok=True)

    required_files = [
        data_dir / "members_v1.json",
        data_dir / "members_v2.json",
        data_dir / "actions.json",
        data_dir / "events.json",
    ]
    seed = _read_seed(data_dir)
    should_generate = args.regenerate or not all(path.exists() for path in required_files)
    if should_generate:
        seed = DEFAULT_SEED if args.seed is None else args.seed
        generate_scenario_files(seed, data_dir)
    else:
        if args.seed is not None and args.seed != seed:
            raise SystemExit(
                f"现有数据种子为 {seed}，与 --seed {args.seed} 不一致；"
                "请加 --regenerate 或移除 --seed。"
            )
        seed = _read_seed(data_dir)

    if args.reset_db and db_path.exists():
        db_path.unlink()

    baseline = run_simulation(
        load_scenario(data_dir, members_file="members_v1.json", version=1),
        version=1,
    )
    revised = run_simulation(
        load_scenario(data_dir, members_file="members_v2.json", version=2),
        version=2,
    )
    local = local_recompute(baseline, revised)
    comparison = compare_local_with_full(local, revised)

    with SnapshotStore(db_path) as store:
        baseline_save = store.save(
            baseline,
            source_files={
                "members": str(data_dir / "members_v1.json"),
                "actions": str(data_dir / "actions.json"),
                "events": str(data_dir / "events.json"),
            },
        )
        revised_save = store.save(
            revised,
            source_files={
                "members": str(data_dir / "members_v2.json"),
                "actions": str(data_dir / "actions.json"),
                "events": str(data_dir / "events.json"),
            },
        )
        version_diff = store.diff_versions(1, 2)
        version_meta = [
            {
                "version": item["version"],
                "fingerprint": item["fingerprint"],
                "seed": item["seed"],
                "change_kind": item["change_kind"],
            }
            for item in store.version_meta()
        ]

    outputs = {
        "replay_v1.txt": render_replay_report(baseline, "射箭训练复盘 - 参数版本 1"),
        "replay_v2.txt": render_replay_report(revised, "射箭训练复盘 - 参数版本 2"),
        "local_recompute.txt": render_local_comparison(local, comparison),
        "version_diff.txt": render_version_diff(version_diff),
    }
    for name, text in outputs.items():
        _write(output_dir / name, text)

    _write(output_dir / "replay_v1.json", dump_json(baseline))
    _write(output_dir / "replay_v2.json", dump_json(revised))
    _write(output_dir / "local_recompute.json", dump_json(local))
    _write(output_dir / "version_diff.json", dump_json(version_diff))
    final_summary = {
        "seed": seed,
        "version": {
            "baseline": baseline_save,
            "revised": revised_save,
            "snapshots": version_meta,
        },
        "baseline_summary": baseline["summary"],
        "revised_summary": revised["summary"],
        "local_recompute": local["local_recompute"],
        "comparison": comparison,
        "version_diff": version_diff,
        "outputs": {
            name: str(output_dir / name) for name in outputs
        },
    }
    _write(output_dir / "replay_summary.json", dump_json(final_summary))

    print(f"数据目录: {data_dir.resolve()} (seed={seed})")
    print(f"SQLite: {db_path.resolve()}")
    print(_console_summary("版本 1", baseline))
    print(_console_summary("版本 2", revised))
    for label, result in (("v1", baseline), ("v2", revised)):
        for issue in result["issues"]:
            print(
                f"{label} {issue['code']} {issue['source']}:{issue['row']} "
                f"{issue['message']}"
            )
    print(
        f"版本快照: v1 {baseline_save['change_kind']}；"
        f"v2 {revised_save['change_kind']}"
    )
    print(
        "局部重算: 受影响队员="
        f"{','.join(local['local_recompute']['affected_member_ids']) or '-'}，"
        f"cutoff={local['local_recompute']['cutoff_time']}，"
        f"核对={comparison['status']}，"
        "不一致单元="
        f"{','.join(comparison['inconsistent_unit_ids']) or '无'}"
    )
    print(
        f"版本差异: {version_diff['summary']}；"
        f"变化轮次={','.join(str(item['round']) for item in version_diff['changed_rounds']) or '无'}"
    )
    print("报告:")
    for name in outputs:
        print(f"  {output_dir / name}")
    print(f"  {output_dir / 'replay_summary.json'}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
