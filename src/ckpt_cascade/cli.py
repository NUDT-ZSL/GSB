"""命令行入口：分析员提交样本配置、批规模序列与分片失败事件。"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

import numpy as np

from . import __version__
from .acceptance import run_acceptance
from .generator import generate_raw_job, write_job_bundle
from .pipeline import load_config, repo_root, resolve_path, run_mutation_drill, run_pipeline
from .scheduler import InventoryItem, run_scheduling
from .storage import Storage, ensure_db_dir_writable


def _width(text: str) -> int:
    return sum(2 if ord(char) > 0x2E7F else 1 for char in str(text))


def _pad(text: Any, width: int) -> str:
    text = str(text)
    return text + " " * max(0, width - _width(text))


def _table(headers: list[str], rows: list[list[Any]]) -> str:
    widths = [_width(header) for header in headers]
    for row in rows:
        for index, cell in enumerate(row):
            widths[index] = max(widths[index], _width(cell))
    lines = ["  ".join(_pad(header, widths[index]) for index, header in enumerate(headers))]
    lines.append("  ".join("-" * widths[index] for index in range(len(headers))))
    for row in rows:
        lines.append("  ".join(_pad(cell, widths[index]) for index, cell in enumerate(row)))
    return "\n".join(lines)


def _resolve_config(args: argparse.Namespace) -> tuple[dict[str, Any], Path]:
    root = repo_root()
    config_path = Path(args.config) if args.config else root / "configs" / "sample_config.json"
    if not config_path.is_absolute():
        config_path = Path.cwd() / config_path if Path(args.config) else root / "configs" / "sample_config.json"
    config = load_config(config_path)
    return config, config_path


def cmd_env_check(args: argparse.Namespace) -> int:
    import sqlite3

    root = repo_root()
    config = None
    db_path = args.db
    if args.config or not db_path:
        try:
            config, config_path = _resolve_config(args)
            if not db_path:
                db_path = config.get("db_path", "data/gsb_ledger.db")
        except Exception:
            config = None
            if not db_path:
                db_path = "data/gsb_ledger.db"
    db_file = resolve_path(db_path, root)
    print(f"[env] Python {sys.version.split()[0]} ({sys.executable})")
    print(f"[env] NumPy {np.__version__}")
    print(f"[env] SQLite {sqlite3.sqlite_version}")
    try:
        ensure_db_dir_writable(db_file)
        print(f"[env] SQLite 目录可写且连接正常: {db_file.parent} (db={db_file})")
    except PermissionError as exc:
        print(f"[env][ERROR] {exc}", file=sys.stderr)
        return 2
    print("[env] 环境检查通过：可运行 generate / run / verify / query")
    return 0


def cmd_generate(args: argparse.Namespace) -> int:
    root = repo_root()
    config, config_path = _resolve_config(args)
    schema_dir = resolve_path(config.get("schema_dir", "schemas"), root)
    job = generate_raw_job(config, schema_dir, seed=args.seed)
    out_dir = Path(args.out) if args.out else resolve_path(
        config.get("generated_dir", f"data/{config.get('job_id', 'GSB-JOB')}"), root
    )
    blocks_path, expectations_path = write_job_bundle(job, out_dir)
    print(f"[generate] seed={job.seed} 块数={len(job.raw_blocks)} "
          f"总行数={job.expectations['total_rows']} 预期异常={job.expectations['total_abnormal']}")
    print(f"[generate] 列式块: {blocks_path}")
    print(f"[generate] 内嵌预期: {expectations_path}")
    return 0


def cmd_run(args: argparse.Namespace) -> int:
    root = repo_root()
    config, config_path = _resolve_config(args)
    db_path = resolve_path(args.db or config.get("db_path", "data/gsb_ledger.db"), root)
    report_path = resolve_path(
        args.report or config.get("report_path", "reports/latest_report.json"), root
    )
    blocks_path = args.blocks
    expectations_path = args.expectations
    result = run_pipeline(
        config,
        root=root,
        db_path=db_path,
        report_path=report_path,
        blocks_path=blocks_path,
        expectations_path=expectations_path,
        persist=not args.no_db,
        run_schedule=not args.no_schedule,
    )
    report = result.report
    print(f"[run] run_id={result.run_id}")
    print(f"[run] 三版本 schema: {', '.join(report['schema_versions'])}; "
          f"块={len(report['blocks'])}; 字段来源记录={report['field_provenance_count']}")
    print("[run] 谓词选择率排序（估算 -> 实测）:")
    for item in report["selectivity_order"]:
        est = "-" if item["estimated_selectivity"] is None else f"{item['estimated_selectivity']:.4f}"
        print(f"    {item['level_id']:10s} 估算={est:>7s} 实测={item['empirical_selectivity']:.4f} "
              f"真/假/未知={item['empirical_true']}/{item['empirical_false']}/{item['empirical_unknown']}  {item['label']}")
    print("[run] 列车-作业阶段异常计数（向量 / 独立逐行 / 内嵌预期）:")
    rows = [
        [r["train_id"], r["stage"], r["anomaly_count"], r["reference_count"], r["expected_count"],
         "OK" if r["oracle_match"] and r["reference_match"] else "DIFF"]
        for r in report["counts"]
    ]
    print(_table(["列车", "阶段", "向量计数", "逐行重算", "内嵌预期", "核对"], rows))
    print("[run] 批次状态汇总:")
    for sweep in report["batch_sweeps"]:
        print(f"    batch_size={sweep['batch_size']:>3d}  {sweep['status_counts']}")
    comp = report["comparison"]
    print(f"[run] 独立逐行比对: matched={comp['matched']} diffs={comp['diff_count']}")
    if comp["first_mismatch"]:
        fm = comp["first_mismatch"]
        print(f"[run][DIFF] 首个不一致: batch={fm.get('batch_id')} level={fm.get('level_id')} "
              f"block={fm.get('block_id')} rows={fm.get('row_start')}-{fm.get('row_end')}")
    bf = report["backfill_preservation"]
    print(f"[run] 补传行保留核对: {bf['preserved']}/{bf['backfill_abnormal_expected']} "
          f"误清={len(bf['mis_cleared'])}")
    print("[run] 调度与重试:")
    for plan in report["schedule"]:
        rounds = [f"R{r['round']}->{r['partitions']}" for r in plan["retry_rounds"]]
        print(f"    P={plan['partition_count']} status={plan['final_status']} "
              f"重试轮次={rounds or '无'} 每任务重试={plan['retries_per_task']}")
    print(f"[run] 报告: {report_path}")
    if result.db_path:
        print(f"[run] SQLite 账目: {result.db_path}")
    result.close()
    if not result.ok:
        print("[run][WARN] 存在核对差异，请用 `python3 run.py query --kind diffs` 回看", file=sys.stderr)
        return 3
    print("[run] 全部核对通过。")
    return 0


def cmd_verify(args: argparse.Namespace) -> int:
    workdir = Path(args.workdir) if args.workdir else repo_root() / "verify_work"
    summary = run_acceptance(workdir)
    print("=" * 78)
    print("验收自检（固定种子确定性样本：空值密集 / 全选 / 全不选 / 指定分片失败）")
    print("=" * 78)
    for check in summary["checks"]:
        mark = "PASS" if check["ok"] else "FAIL"
        print(f"[{mark}] {check['id']:9s} {check['name']}")
        if check["detail"]:
            print(f"           {check['detail']}")
    print("-" * 78)
    print(f"结果: {summary['passed']}/{summary['total']} 项通过; "
          f"明细见 {workdir / 'verify_report.json'}")
    return 0 if summary["all_ok"] else 1


def _open_query_storage(args: argparse.Namespace) -> tuple[Storage, str]:
    root = repo_root()
    config = None
    config_job = None
    config_db = None
    if args.config:
        config, _ = _resolve_config(args)
        config_job = config.get("job_id")
        config_db = config.get("db_path")
    elif not args.db and Path(root / "configs" / "sample_config.json").exists():
        config = load_config(root / "configs" / "sample_config.json")
        config_job = config.get("job_id")
        config_db = config.get("db_path")
    db_value = args.db or config_db or "data/gsb_ledger.db"
    db_path = resolve_path(db_value, root)
    job_id = args.job_id or config_job or "GSB-PEAK-20261208"
    ensure_db_dir_writable(db_path)
    return Storage(db_path), job_id


def cmd_query(args: argparse.Namespace) -> int:
    storage, job_id = _open_query_storage(args)
    try:
        if args.kind == "counts":
            rows = storage.query_counts(job_id, train_id=args.train, stage=args.stage)
            if args.json:
                print(json.dumps(rows, ensure_ascii=False, indent=2, default=str))
                return 0
            table_rows = [[r["train_id"], r["stage"], r["anomaly_count"], r["expected_count"],
                           r["reference_count"], "OK" if r["oracle_match"] and r["reference_match"] else "DIFF"]
                          for r in rows]
            print(_table(["列车", "阶段", "异常计数", "预期", "逐行重算", "核对"], table_rows))
            print("\n证据链：`evidence.batch_evidence` 含每档批规模的批号/行号/各级计数，"
                  "`evidence.level_contraction` 含每级位图与补传存活。")
        elif args.kind == "levels":
            if not args.train or not args.stage:
                print("levels 查询需要 --train 与 --stage", file=sys.stderr)
                return 2
            rows = storage.query_levels(job_id, args.train, args.stage)
            if args.json:
                print(json.dumps(rows, ensure_ascii=False, indent=2, default=str))
                return 0
            table_rows = [[r["block_id"], r["level_order"], r["level_id"],
                           f"{r['estimated_selectivity']:.3f}" if r["estimated_selectivity"] is not None else "-",
                           r["rows_in"], r["survivors"], f"{r['selectivity_after']:.4f}",
                           r["vector_bytes"], f"{r['bf_survivors']}/{r['bf_rows_in']}"]
                          for r in rows]
            print(_table(["块", "级序", "过滤级", "估算选择率", "入级行", "存活", "级后选择率",
                          "位图字节", "补传存活/入级"], table_rows))
        elif args.kind == "batches":
            rows = storage.query_batches(job_id, train_id=args.train, stage=args.stage,
                                         batch_size=args.batch_size)
            if args.json:
                print(json.dumps(rows, ensure_ascii=False, indent=2, default=str))
                return 0
            table_rows = []
            for r in rows:
                seq = r["selection_sequence"] or ""
                if len(seq) > 24:
                    seq = seq[:24] + "…"
                hits = r["selected_row_ids"]
                hit_text = ",".join(str(v) for v in hits[:10]) + ("…" if len(hits) > 10 else "")
                table_rows.append([r["sweep_batch_size"], r["batch_id"].split(":")[-1],
                                   r["block_id"], f"{r['row_start']}-{r['row_end']}",
                                   r["n_rows"], r["status"], r["selected_count"], seq, hit_text])
            print(_table(["批规模", "批号", "块", "行区间", "行数", "状态", "命中", "选择序列(截断)", "命中行号"],
                         table_rows))
        elif args.kind == "retries":
            rows = storage.query_retries(job_id, partition_count=args.partition_count)
            if args.json:
                print(json.dumps(rows, ensure_ascii=False, indent=2, default=str))
                return 0
            table_rows = [[r["partition_count"], r["round"], r["retry_attempt"],
                           ",".join(str(p) for p in r["partitions"]),
                           "; ".join(r["range_labels"])] for r in rows]
            print(_table(["分区数", "重试轮", "重试尝试号", "覆盖分片", "覆盖范围"], table_rows))
        elif args.kind == "attempts":
            rows = storage.query_attempts(job_id, partition_count=args.partition_count)
            if args.json:
                print(json.dumps(rows, ensure_ascii=False, indent=2, default=str))
                return 0
            table_rows = [[r["partition_count"], r["task_id"], r["attempt"], r["status"],
                           r["reason"] or ""] for r in rows]
            print(_table(["分区数", "任务", "尝试", "状态", "原因"], table_rows))
        elif args.kind == "diffs":
            rows = storage.query_diffs(job_id)
            if args.json:
                print(json.dumps(rows, ensure_ascii=False, indent=2, default=str))
                return 0
            if not rows:
                print("无差异：向量选择传播与独立逐行重算完全一致。")
            else:
                for row in rows:
                    detail = row["detail"]
                    print(f"[{row['scope']}] {row['train_id']}/{row['stage']} "
                          f"batch={row['batch_id']} level={row['level_id']}")
                    print(f"    {json.dumps(detail, ensure_ascii=False)[:400]}")
        elif args.kind == "rows":
            if not args.train or not args.stage:
                print("rows 查询需要 --train 与 --stage", file=sys.stderr)
                return 2
            rows = storage.query_row_paths(job_id, args.train, args.stage, selected_only=not args.all_rows)
            if args.json:
                print(json.dumps(rows, ensure_ascii=False, indent=2, default=str))
                return 0
            table_rows = [[r["block_id"], r["row_id"], r["source_code"],
                           "是" if r["is_backfill"] else "", "是" if r["source_conflict"] else "",
                           r["expected_abnormal"], "命中" if r["selected"] else f"剔除@{r['fail_level_id']}",
                           r["anomaly_kind"] or ""] for r in rows]
            print(_table(["块", "行号", "来源码", "补传", "冲突", "预期异常", "向量结果", "异常类型"],
                         table_rows))
        return 0
    finally:
        storage.close()


def cmd_schedule(args: argparse.Namespace) -> int:
    root = repo_root()
    config, _ = _resolve_config(args)
    schema_dir = resolve_path(config.get("schema_dir", "schemas"), root)
    job = generate_raw_job(config, schema_dir, seed=args.seed)
    inventory = [InventoryItem.from_dict(block) for block in job.raw_blocks]
    db_path = resolve_path(args.db or config.get("db_path", "data/gsb_ledger.db"), root)
    storage = None
    if not args.no_db:
        ensure_db_dir_writable(db_path)
        storage = Storage(db_path)
    run_id = f"CLI-SCHEDULE-{np.random.randint(10**6)}" if not args.resume else "CLI-RESUME"
    reports = run_scheduling(
        config.get("scheduling", {}),
        inventory,
        job_id=config.get("job_id", "GSB-JOB"),
        ledger=storage,
        run_id=run_id,
        resume=args.resume,
    )
    for report in reports:
        print(f"[schedule] 分区数={report.partition_count} 最终状态={report.final_status}")
        for round_ in report.retry_rounds:
            print(f"    重试第 {round_.round} 轮（第 {round_.retry_attempt} 次尝试）"
                  f"覆盖分片 {round_.partitions}:")
            for label in round_.range_labels:
                print(f"        - {label}")
        print(f"    每分片重试次数: {report.retries_per_task}")
        if report.reused_tasks:
            print(f"    断点续跑复用已完成任务 {len(report.reused_tasks)} 个")
    if storage is not None:
        storage.close()
    return 0 if all(r.final_status == "success" for r in reports) else 3


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="gsb-ckpt",
        description="流动作业卡口异常级联筛选、选择向量逐级账目、批次物化与分片重试记账",
    )
    parser.add_argument("--version", action="version", version=f"gsb-checkpoint-cascade {__version__}")
    sub = parser.add_subparsers(dest="command", required=True)

    p_env = sub.add_parser("env-check", help="检查 Python/NumPy/SQLite 与数据库目录可写性")
    p_env.add_argument("--config", help="样本配置路径（默认 configs/sample_config.json）")
    p_env.add_argument("--db", help="SQLite 数据库路径（默认取配置 db_path）")
    p_env.set_defaults(func=cmd_env_check)

    p_gen = sub.add_parser("generate", help="按固定种子生成确定性列式卡口块与内嵌预期")
    p_gen.add_argument("--config", help="样本配置路径")
    p_gen.add_argument("--out", help="输出目录（默认 data/<job_id>）")
    p_gen.add_argument("--seed", type=int, help="覆盖配置中的整数种子")
    p_gen.set_defaults(func=cmd_generate)

    p_run = sub.add_parser("run", help="运行完整流水线并持久化账目")
    p_run.add_argument("--config", help="样本配置路径")
    p_run.add_argument("--blocks", help="已生成的 blocks.json（默认按配置种子即时生成）")
    p_run.add_argument("--expectations", help="expectations.json（默认从 blocks 内联预期派生）")
    p_run.add_argument("--db", help="SQLite 数据库路径")
    p_run.add_argument("--report", help="JSON 报告输出路径")
    p_run.add_argument("--no-db", action="store_true", help="不写 SQLite")
    p_run.add_argument("--no-schedule", action="store_true", help="跳过调度重试模拟")
    p_run.set_defaults(func=cmd_run)

    p_verify = sub.add_parser("verify", help="运行验收自检（含故障注入定位演练）")
    p_verify.add_argument("--workdir", help="验收工作目录（默认 verify_work）")
    p_verify.set_defaults(func=cmd_verify)

    p_query = sub.add_parser("query", help="按列车/作业阶段回看账目与证据")
    p_query.add_argument("--config", help="配置路径（用于继承 job_id 与 db_path）")
    p_query.add_argument("--db", help="SQLite 数据库路径")
    p_query.add_argument("--job-id", help="作业 ID（默认取配置）")
    p_query.add_argument("--kind", choices=["counts", "levels", "batches", "retries",
                                             "attempts", "diffs", "rows"], default="counts")
    p_query.add_argument("--train", help="列车号，如 T-003")
    p_query.add_argument("--stage", help="作业阶段码，如 TURN")
    p_query.add_argument("--batch-size", type=int, help="批次规模过滤")
    p_query.add_argument("--partition-count", type=int, help="分区数过滤（重试/尝试）")
    p_query.add_argument("--all-rows", action="store_true", help="rows 视图包含被剔除行")
    p_query.add_argument("--json", action="store_true", help="输出 JSON")
    p_query.set_defaults(func=cmd_query)

    p_sched = sub.add_parser("schedule", help="仅运行 Stage 重切分与分片失败重试调度")
    p_sched.add_argument("--config", help="样本配置路径")
    p_sched.add_argument("--db", help="SQLite 数据库路径")
    p_sched.add_argument("--seed", type=int)
    p_sched.add_argument("--resume", action="store_true", help="断点续跑：复用已成功分片结果")
    p_sched.add_argument("--no-db", action="store_true")
    p_sched.set_defaults(func=cmd_schedule)
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return int(args.func(args))
    except (KeyError, ValueError, FileNotFoundError) as exc:
        print(f"[ERROR] {type(exc).__name__}: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
