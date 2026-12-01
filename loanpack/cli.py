"""本地命令行入口：

    python run_pipeline.py env
    python run_pipeline.py generate [--config ...] [--out output]
    python run_pipeline.py run [--config ...] [--out output] [--db ...]
    python run_pipeline.py verify [--config ...] [--out output]
    python run_pipeline.py edge
    python run_pipeline.py versions [--db output/loanpack_snapshot.db]
    python run_pipeline.py readback --version v_xxxx [--db ...] [--out output]

所有计算均在本机离线完成，仅依赖 NumPy 与标准库。
"""
from __future__ import annotations

import argparse
import json
import platform
import sys
from pathlib import Path

import numpy as np

from . import __version__, errors as ec
from .config import Config
from .pipeline import run_to_disk, write_json
from .snapshot import list_versions, readback_version
from .verify import run_acceptance, run_scenarios

PROJECT_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_CONFIG = PROJECT_ROOT / "configs" / "default_config.json"
DEFAULT_OUT = PROJECT_ROOT / "output"
DEFAULT_DB = DEFAULT_OUT / "loanpack_snapshot.db"


def _load_config(args: argparse.Namespace) -> Config:
    return Config.load(args.config)


def _cmd_env(_args: argparse.Namespace) -> int:
    import sqlite3

    print(f"loanpack {__version__}")
    print(f"python      : {sys.version.split()[0]} ({platform.platform()})")
    print(f"numpy       : {np.__version__}")
    print(f"sqlite3     : {sqlite3.sqlite_version} (stdlib)")
    print(f"project root: {PROJECT_ROOT}")
    print("offline ready: sample generation / packing / mask / reference / sqlite OK")
    return ec.OK


def _cmd_generate(args: argparse.Namespace) -> int:
    from .samples import generate_manifest

    config = _load_config(args)
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    manifest = generate_manifest(config)
    write_json(out / "samples_manifest.json", manifest.to_manifest_dict())
    print(f"config digest : {config.digest()}")
    print(f"version       : {config.version_id}")
    print(f"samples       : {len(manifest.samples)}")
    print(f"batches       : {len(manifest.budgets)}")
    print(f"manifest      : {(out / 'samples_manifest.json').resolve()}")
    return ec.OK


def _cmd_run(args: argparse.Namespace) -> int:
    config = _load_config(args)
    out = Path(args.out)
    db = Path(args.db) if args.db else out / "loanpack_snapshot.db"
    bundle = run_to_disk(config, out, db, write_sqlite=not args.no_sqlite)
    summary = bundle.packing.summary(config)
    print("=== loanpack run ===")
    print(f"version        : {config.version_id}")
    print(f"outcome        : {bundle.report['outcome_code']} "
          f"{bundle.report['outcome_name']}")
    print(f"samples valid  : {bundle.validation and len(bundle.validation.samples)}"
          f" | illegal skipped: {bundle.validation.illegal_count if bundle.validation else 0}")
    print(f"batches        : {summary['batch_count']} "
          f"(non-empty {summary['nonempty_batch_count']}, mixed-type {summary['mixed_task_batch_count']})")
    print(f"placed         : {summary['placed']}")
    print(f"dropped terminal: {summary['dropped_terminal']}")
    print(f"deferred pending: {summary['deferred_pending']}")
    print(f"coverage       : disjoint={summary['lists_disjoint']} "
          f"covers_all={summary['covers_all_valid']}")
    cs = bundle.consistency_summary
    print(f"reference check: {cs['matched_segments']}/{cs['total_segments_compared']} "
          f"segments match (all_match={cs['all_match']})")
    print(f"artifacts dir  : {out.resolve()}")
    if not args.no_sqlite:
        print(f"sqlite snapshot: {db.resolve()}")
    if bundle.report["outcome_code"] != ec.OK:
        print("RUN finished with a consistency/integrity business code; see run_report.json",
              file=sys.stderr)
        return int(bundle.report["outcome_code"])
    return ec.OK


def _cmd_verify(args: argparse.Namespace) -> int:
    config = _load_config(args)
    out = Path(args.out)
    report = run_acceptance(out, config)
    print("=== loanpack acceptance ===")
    print(f"version        : {report['version_id']}")
    print(f"checks         : {report['checks_passed']} passed, "
          f"{report['checks_failed']} failed")
    print(f"scenarios      : {report['scenarios_summary']['passed']} passed / "
          f"{report['scenarios_summary']['failed']} failed")
    print(f"determinism    : report sha256 {report['determinism']['report_sha256'][:16]}")
    print(f"main summary    : placed={report['main_run_summary']['placed']} "
          f"dropped={report['main_run_summary']['dropped_terminal']} "
          f"deferred={report['main_run_summary']['deferred_pending']}")
    print(f"report         : {(out / 'acceptance_report.json').resolve()}")
    if report["ok"]:
        print("ACCEPTANCE: PASS")
        return ec.OK
    print("ACCEPTANCE: FAIL", file=sys.stderr)
    for check in report["checks"]:
        if not check["ok"]:
            print(f"  FAILED: {check['name']}", file=sys.stderr)
    return 2


def _cmd_edge(args: argparse.Namespace) -> int:
    out = Path(args.out)
    report = run_scenarios(out)
    print("=== loanpack boundary scenarios ===")
    for scenario in report["scenarios"]:
        status = "PASS" if scenario["ok"] else "FAIL"
        print(f"[{status}] {scenario['name']}")
        for check in scenario["checks"]:
            if not check["ok"]:
                print(f"    - {check['name']} :: {json.dumps(check['detail'], ensure_ascii=False)[:300]}")
    print(f"scenario report: {(out / 'edge_scenarios_report.json').resolve()}")
    return ec.OK if report["all_ok"] else 2


def _cmd_versions(args: argparse.Namespace) -> int:
    db = Path(args.db) if args.db else DEFAULT_DB
    versions = list_versions(db)
    if not versions:
        print(f"no snapshot versions in {db}")
        return ec.OK
    print(f"db: {db.resolve()}")
    for row in versions:
        print(f"{row['version_id']}  seed={row['seed']}  samples={row['n_samples']} "
              f"batches={row['n_batches']}  status={row['status']}  "
              f"created={row['created_at_utc']}")
    return ec.OK


def _cmd_readback(args: argparse.Namespace) -> int:
    db = Path(args.db) if args.db else DEFAULT_DB
    version_id = args.version
    if not version_id:
        versions = list_versions(db)
        if not versions:
            print(f"no versions in {db}", file=sys.stderr)
            return ec.E_SNAPSHOT
        version_id = versions[-1]["version_id"]
    data = readback_version(db, version_id)
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    payload = {
        "version_id": version_id,
        "readback_all_ok": data["readback_all_ok"],
        "readback_checks": data["readback_checks"],
        "dropped_samples": data["dropped_samples"],
        "deferred_samples": data["deferred_samples"],
        "attempt_events": data["attempt_events"],
        "consistency_summary": data["consistency_summary"],
    }
    path = out / f"readback_{version_id}.json"
    write_json(path, payload)
    print(f"readback version: {version_id}")
    print(f"readback checks : {'OK' if data['readback_all_ok'] else 'MISMATCH'}")
    print(f"dropped restored: {len(data['dropped_samples'])}")
    for row in data["dropped_samples"]:
        print(f"  - {row['sample_id']} {row['reason_name']} "
              f"at {row['last_batch_id']} remaining={row['last_remaining_budget']} "
              f"len={row['sample_length']}")
    print(f"deferred restored: {len(data['deferred_samples'])}")
    for row in data["deferred_samples"]:
        print(f"  - {row['sample_id']} last={row['last_batch_id']} "
              f"reason={row['reason_name']} remaining={row['last_remaining_budget']}")
    print(f"readback file   : {path.resolve()}")
    return ec.OK if data["readback_all_ok"] else ec.E_DIFF


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="loanpack",
        description="藏品借展多任务联合训练批次：装箱/位置重置/块对角掩码/一致性比对/SQLite 快照",
    )
    parser.add_argument("--config", default=str(DEFAULT_CONFIG),
                        help="配置 JSON 路径（默认 configs/default_config.json）")
    sub = parser.add_subparsers(dest="command")

    sub.add_parser("env", help="打印 Python/NumPy/SQLite 环境信息")

    p_gen = sub.add_parser("generate", help="只生成确定性样本清单与批预算")
    p_gen.add_argument("--out", default=str(DEFAULT_OUT))

    p_run = sub.add_parser("run", help="运行完整管线并写入产物与 SQLite 快照")
    p_run.add_argument("--out", default=str(DEFAULT_OUT))
    p_run.add_argument("--db", default=None, help="SQLite 路径（默认 <out>/loanpack_snapshot.db）")
    p_run.add_argument("--no-sqlite", action="store_true", help="只写 JSON/掩码产物，不写 SQLite")

    p_verify = sub.add_parser("verify", help="运行全部验收检查并写 acceptance_report.json")
    p_verify.add_argument("--out", default=str(DEFAULT_OUT))

    p_edge = sub.add_parser("edge", help="只运行边界/异常/故障注入场景")
    p_edge.add_argument("--out", default=str(DEFAULT_OUT))

    p_ver = sub.add_parser("versions", help="列出 SQLite 中的快照版本")
    p_ver.add_argument("--db", default=str(DEFAULT_DB))

    p_rb = sub.add_parser("readback", help="按版本回读快照并还原丢弃原因与段编号")
    p_rb.add_argument("--version", default=None, help="version_id（默认最新版本）")
    p_rb.add_argument("--db", default=str(DEFAULT_DB))
    p_rb.add_argument("--out", default=str(DEFAULT_OUT))

    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    command = args.command or "run"
    handlers = {
        "env": _cmd_env,
        "generate": _cmd_generate,
        "run": _cmd_run,
        "verify": _cmd_verify,
        "edge": _cmd_edge,
        "versions": _cmd_versions,
        "readback": _cmd_readback,
    }
    handler = handlers.get(command)
    if handler is None:  # pragma: no cover
        parser.print_help()
        return 2
    return handler(args)
