"""命令行入口：样本生成、管线运行、SQLite 账目/覆盖/归因回看。

示例：
    python -m fiberplatform.cli generate
    python -m fiberplatform.cli run
    python -m fiberplatform.cli ledger --batch MAIN-B01
    python -m fiberplatform.cli coverage --node BASALT_CONT --scenario MAIN
    python -m fiberplatform.cli exposures --node BASALT_CONT --scenario MAIN
    python -m fiberplatform.cli exceptions
    python -m fiberplatform.cli attribution --scenario TIGHT
    python -m fiberplatform.cli stale
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from typing import List, Optional

from . import storage
from .pipeline import DEFAULT_DATA_DIR, DEFAULT_DB_PATH, DEFAULT_OUTPUT_DIR, run_pipeline
from .sample_generator import DEFAULT_SEED, generate_samples


def _print_json(obj) -> None:
    print(json.dumps(obj, ensure_ascii=False, indent=2, default=str))


def cmd_generate(args) -> int:
    files = generate_samples(args.seed, args.data_dir or DEFAULT_DATA_DIR)
    print(f"已生成 {len(files)} 个样本文件（seed={args.seed}）：")
    for name in sorted(files):
        print(f"  {os.path.join(args.data_dir or DEFAULT_DATA_DIR, name)}")
    return 0


def cmd_run(args) -> int:
    artifacts = run_pipeline(
        data_dir=args.data_dir or DEFAULT_DATA_DIR,
        output_dir=args.output_dir or DEFAULT_OUTPUT_DIR,
        db_path=args.db,
        reset_db=not args.no_reset,
        persist=True,
        write_reports=not args.no_reports,
        seed=args.seed,
    )
    print(f"运行完成：version=v{artifacts['ledger_version']}，"
          f"批次 {artifacts['budget_ledger']['summary']['batch_total']}，"
          f"异常 {artifacts['exceptions']['summary']['total']}")
    return 0


def _connect(args):
    db_path = args.db or DEFAULT_DB_PATH
    if not os.path.exists(db_path):
        print(f"数据库不存在：{db_path}，请先运行 `python -m fiberplatform.cli run`")
        raise SystemExit(2)
    return storage.connect(db_path)


def cmd_ledger(args) -> int:
    conn = _connect(args)
    rows = storage.fetch_ledger(conn, batch_no=args.batch)
    if args.verbose:
        for row in rows:
            checks = storage.reconcile_batch(conn, row["ledger_version"], row["batch_no"])
            row["reconcile"] = checks
    _print_json(rows)
    return 0


def cmd_entries(args) -> int:
    conn = _connect(args)
    _print_json(storage.fetch_entries(conn, args.batch))
    return 0


def cmd_coverage(args) -> int:
    conn = _connect(args)
    _print_json(storage.coverage_series(
        conn, args.node, scenario_id=args.scenario))
    return 0


def cmd_exposures(args) -> int:
    conn = _connect(args)
    _print_json(storage.exposure_history(
        conn, args.node, scenario_id=args.scenario))
    return 0


def cmd_exceptions(args) -> int:
    conn = _connect(args)
    _print_json(storage.fetch_exceptions(conn))
    return 0


def cmd_attribution(args) -> int:
    conn = _connect(args)
    rows = storage.fetch_attribution(conn)
    if args.scenario:
        rows = [r for r in rows if r.get("scenario_id") == args.scenario]
    if args.final:
        latest_batch = {}
        for r in rows:
            key = r.get("scenario_id")
            if key not in latest_batch or r["batch_no"] > latest_batch[key]:
                latest_batch[key] = r["batch_no"]
        rows = [r for r in rows if latest_batch.get(r.get("scenario_id")) == r["batch_no"]]
    _print_json(rows)
    return 0


def cmd_stale(args) -> int:
    conn = _connect(args)
    stale = storage.stale_snapshots(conn)
    _print_json(stale)
    print(f"-- 共 {len(stale)} 行旧版本快照已失效（可由 snapshot_versions 指向的当前版本替代）",
          file=sys.stderr)
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="fiberplatform.cli",
                                     description="纤维检索平台离线组件 CLI")
    parser.add_argument("--db", default=None, help=f"SQLite 路径（默认 {DEFAULT_DB_PATH}）")
    sub = parser.add_subparsers(dest="command", required=True)

    p_gen = sub.add_parser("generate", help="生成固定种子样本")
    p_gen.add_argument("--seed", type=int, default=DEFAULT_SEED)
    p_gen.add_argument("--data-dir", default=None)
    p_gen.set_defaults(func=cmd_generate)

    p_run = sub.add_parser("run", help="运行完整管线")
    p_run.add_argument("--seed", type=int, default=None)
    p_run.add_argument("--data-dir", default=None)
    p_run.add_argument("--output-dir", default=None)
    p_run.add_argument("--no-reset", action="store_true", help="保留旧库并递增台账版本")
    p_run.add_argument("--no-reports", action="store_true")
    p_run.set_defaults(func=cmd_run)

    p_led = sub.add_parser("ledger", help="查看批次账目")
    p_led.add_argument("--batch", default=None)
    p_led.add_argument("-v", "--verbose", action="store_true")
    p_led.set_defaults(func=cmd_ledger)

    p_ent = sub.add_parser("entries", help="查看某批次逐项条目")
    p_ent.add_argument("--batch", required=True, help="批次号，如 MAIN-B01")
    p_ent.set_defaults(func=cmd_entries)

    p_cov = sub.add_parser("coverage", help="查看某层级覆盖曲线")
    p_cov.add_argument("--node", required=True, help="层级 node_id，如 BASALT_CONT")
    p_cov.add_argument("--scenario", default=None)
    p_cov.set_defaults(func=cmd_coverage)

    p_exp = sub.add_parser("exposures", help="查看某层级已曝光材料集合与次数")
    p_exp.add_argument("--node", required=True, help="层级 node_id，如 UHMWPE_HM")
    p_exp.add_argument("--scenario", default=None)
    p_exp.set_defaults(func=cmd_exposures)

    p_exc = sub.add_parser("exceptions", help="查看异常清单")
    p_exc.set_defaults(func=cmd_exceptions)

    p_attr = sub.add_parser("attribution", help="查看未覆盖归因")
    p_attr.add_argument("--scenario", default=None)
    p_attr.add_argument("--final", action="store_true", help="仅每场景最后批次")
    p_attr.set_defaults(func=cmd_attribution)

    p_stale = sub.add_parser("stale", help="识别失效旧快照")
    p_stale.set_defaults(func=cmd_stale)
    return parser


def main(argv: Optional[List[str]] = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
