"""Command line entry for the orienteering audit kernel.

Usage:
    python3 run_audit.py                # generate samples + full audit +
                                        # incremental compare + acceptance
    python3 -m orient_audit.cli all     # same, via module
    python3 -m orient_audit.cli generate --data-dir data
    python3 -m orient_audit.cli audit --data-dir data --out output
    python3 -m orient_audit.cli selftest
"""

from __future__ import annotations

import argparse
import os
import sys

from . import SEED, __version__
from .acceptance import (
    render_acceptance_text,
    run_acceptance_for_bundle,
    run_incremental_suite,
    run_selfcheck,
)
from .audit import audit_bundle
from .errors import AuditError
from .incremental import apply_edit
from .report import write_markdown_report, write_violations_csv, write_json
from .samplegen import generate_data
from .schema import load_bundle


REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DEFAULT_DATA_DIR = os.path.join(REPO_ROOT, "data")
DEFAULT_OUT_DIR = os.path.join(REPO_ROOT, "output")


def _resolve(path: str) -> str:
    return os.path.abspath(path)


def cmd_generate(args: argparse.Namespace) -> int:
    paths = generate_data(_resolve(args.data_dir), seed=args.seed)
    for name, path in paths.items():
        print(f"generated {name}: {path}")
    return 0


def _write_edited_samples(bundle: dict, inc_report: dict, data_dir: str) -> None:
    players_by_id = {player["player_id"]: player for player in bundle["players"]}
    edits_dir = os.path.join(data_dir, "edits")
    for scenario in inc_report["scenarios"]:
        pid = scenario["player_id"]
        edit = scenario["edit"]
        # The compare report stores the public edit (inserted points kept);
        # reconstruct the executable edit by re-reading the scenario spec via
        # the mutation suite is unnecessary: apply_edit only needs op fields.
        executable_edit = dict(edit)
        if "inserted_points" in executable_edit:
            executable_edit["points"] = executable_edit.pop("inserted_points")
        edited = apply_edit(players_by_id[pid], executable_edit)
        doc = {
            "schema": "orient-tracks",
            "version": "1.0",
            "seed": bundle["tracks_obj"].get("seed"),
            "generator": "orient_audit.incremental.local_edit",
            "players": [edited],
        }
        name = edit.get("name", f"{pid}-edit")
        write_json(os.path.join(edits_dir, f"{name}.json"), doc)


def cmd_audit(args: argparse.Namespace) -> int:
    data_dir = _resolve(args.data_dir)
    out_dir = _resolve(args.out)
    bundle = load_bundle(data_dir)
    result = audit_bundle(bundle)
    write_json(os.path.join(out_dir, "audit_result.json"), result)
    write_violations_csv(os.path.join(out_dir, "violations.csv"), result)
    write_markdown_report(os.path.join(out_dir, "audit_report.md"), bundle, result, None)
    print(f"audit complete: {len(result['players'])} players, "
          f"{len(result['violations'])} violations -> {out_dir}")
    return 0


def cmd_all(args: argparse.Namespace) -> int:
    data_dir = _resolve(args.data_dir)
    out_dir = _resolve(args.out)
    os.makedirs(out_dir, exist_ok=True)

    print(f"[1/5] 固定种子生成样本 (seed={args.seed}) -> {data_dir}")
    generate_data(data_dir, seed=args.seed)

    print("[2/5] 装载校验地形/规则/轨迹 ...")
    bundle = load_bundle(data_dir)
    print(f"      栅格 {bundle['terrain_meta']['rows']}x{bundle['terrain_meta']['cols']}, "
          f"检查点 {len(bundle['rules']['checkpoints'])}, 选手 {len(bundle['players'])}")

    print("[3/5] 全量审核 ...")
    result = audit_bundle(bundle)
    for player in result["players"]:
        statuses = ", ".join(f"{cp['cp_id']}={cp['status']}" for cp in player["checkpoints"])
        print(f"      {player['player_id']} {player['verdict']} | {statuses} | "
              f"违规 {len(player['violations'])}")
    print(f"      违规清单合计 {len(result['violations'])} 条")

    print("[4/5] 局部修改增量重算 + 全量比对 ...")
    suite = run_incremental_suite(bundle)
    inc_report = {
        "format": "orient-incremental-compare/1.0",
        "kernel_version": __version__,
        "seed": args.seed,
        "scenarios": suite["headline_scenarios"],
        "mutation_matrix": suite["mutation_matrix"],
    }
    _write_edited_samples(bundle, inc_report, data_dir)
    write_json(os.path.join(out_dir, "incremental_compare.json"), inc_report)

    write_json(os.path.join(out_dir, "audit_result.json"), result)
    write_violations_csv(os.path.join(out_dir, "violations.csv"), result)
    write_markdown_report(
        os.path.join(out_dir, "audit_report.md"), bundle, result, inc_report
    )

    print("[5/5] 构造样本验收 ...")
    checks = run_acceptance_for_bundle(bundle, result, inc_report, output_dir=out_dir)
    acceptance_text = render_acceptance_text(checks)
    with open(os.path.join(out_dir, "acceptance_report.txt"), "w", encoding="utf-8", newline="\n") as handle:
        handle.write(acceptance_text)

    print(acceptance_text)
    failed = [check for check in checks if not check["passed"]]
    print(f"产物目录: {out_dir}")
    if failed:
        print(f"验收未通过 {len(failed)} 项: {[c['id'] for c in failed]}", file=sys.stderr)
        return 1
    print("全部验收项通过。")
    return 0


def build_parser() -> argparse.ArgumentParser:
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--data-dir", default=DEFAULT_DATA_DIR,
                        help=f"输入文件目录 (默认 {DEFAULT_DATA_DIR})")
    common.add_argument("--out", default=DEFAULT_OUT_DIR,
                        help=f"结果输出目录 (默认 {DEFAULT_OUT_DIR})")
    common.add_argument("--seed", type=int, default=SEED, help="样本生成固定种子")

    parser = argparse.ArgumentParser(
        prog="orient-audit",
        description="定向运动成绩卡本机审核内核 (Python 标准库)",
    )
    parser.set_defaults(
        command="all",
        func=cmd_all,
        data_dir=DEFAULT_DATA_DIR,
        out=DEFAULT_OUT_DIR,
        seed=SEED,
    )
    sub = parser.add_subparsers(dest="command")

    gen_parser = sub.add_parser("generate", parents=[common], help="仅生成固定种子输入文件")
    gen_parser.set_defaults(func=cmd_generate)

    audit_parser = sub.add_parser("audit", parents=[common], help="仅对已有输入执行全量审核")
    audit_parser.set_defaults(func=cmd_audit)

    selftest_parser = sub.add_parser("selftest", parents=[common],
                                     help="临时目录生成样本并运行全部验收")
    selftest_parser.set_defaults(func=lambda args: run_selfcheck())

    all_parser = sub.add_parser("all", parents=[common],
                                help="生成+审核+增量比对+验收 (默认)")
    all_parser.set_defaults(func=cmd_all)
    return parser


def main(argv=None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return int(args.func(args))
    except AuditError as exc:
        print(f"[{exc.code}] {exc.message}", file=sys.stderr)
        if exc.object_id or exc.field:
            print(f"  object_id={exc.object_id} field={exc.field}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
