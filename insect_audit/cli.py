"""Command-line entry points for generation, audit, verification, and lookup."""

from __future__ import annotations

import argparse
import csv
import json
import shutil
import sys
from pathlib import Path
from typing import Any

from .config import AnalysisConfig
from .db import list_runs, persist_analysis, query_batch, query_photo
from .pipeline import build_report, snapshot_from_report
from .synthetic import generate_synthetic_dataset


def _config_from_args(args: argparse.Namespace) -> AnalysisConfig:
    return AnalysisConfig(
        match_iou_threshold=args.match_iou,
        confusion_iou_threshold=args.confusion_iou,
        denominator_mode=args.denominator,
        baseline_policy=args.baseline_policy,
        cluster_eps=args.cluster_eps,
        cluster_min_samples=args.cluster_min_samples,
        cluster_min_photos=args.cluster_min_photos,
        training_min_samples=args.training_min_samples,
        seed=args.seed,
    )


def _write_json(path: Path, payload: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as handle:
        json.dump(payload, handle, ensure_ascii=False, indent=2, sort_keys=False)
        handle.write("\n")


def _flat_value(value: Any) -> Any:
    if isinstance(value, (dict, list)):
        return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    if value is None:
        return ""
    return value


def _write_csv(path: Path, rows: list[dict[str, Any]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fieldnames = sorted({key for row in rows for key in row})
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fieldnames)
        writer.writeheader()
        for row in rows:
            writer.writerow({key: _flat_value(row.get(key)) for key in fieldnames})


def export_tables(report: dict[str, Any], output_dir: str | Path) -> dict[str, str]:
    """Write review-friendly CSV projections of the canonical report."""

    root = Path(output_dir).resolve()
    root.mkdir(parents=True, exist_ok=True)
    consistency_rows = list(report["photo_metrics"])
    consistency_rows.extend(report["photo_class_metrics"])
    consistency_rows.extend(report["class_metrics"])
    consistency_rows.append(report["batch_metric"])
    consistency_rows.sort(
        key=lambda row: (
            {"batch": 0, "class": 1, "photo": 2, "photo_class": 3}.get(
                row["scope"], 9
            ),
            row["scope_key"],
        )
    )
    cluster_members: list[dict[str, Any]] = []
    clusters: list[dict[str, Any]] = []
    for cluster in report["clusters"]:
        clusters.append(
            {
                key: value for key, value in cluster.items() if key != "members"
            }
        )
        for member in cluster["members"]:
            cluster_members.append(
                {"cluster_id": cluster["cluster_id"], **member}
            )
    tables = {
        "parse_anomalies.csv": report["parse_anomalies"],
        "consistency_metrics.csv": consistency_rows,
        "matches.csv": report["matches"],
        "unmatched_boxes.csv": report["unmatched_boxes"],
        "category_confusions.csv": report["category_confusions"],
        "category_confusion_summary.csv": report["category_confusion_summary"],
        "clusters.csv": clusters,
        "cluster_members.csv": cluster_members,
        "photo_rankings.csv": report["photo_rankings"],
        "difficult_photos.csv": report["difficult_photos"],
        "annotator_summary.csv": report["annotator_summary"],
    }
    paths: dict[str, str] = {}
    for filename, rows in tables.items():
        path = root / filename
        _write_csv(path, rows)
        paths[filename] = str(path)
    return paths


def _resolve_truth(input_dir: Path, value: str) -> str | None:
    if value == "none":
        return None
    if value == "auto":
        candidate = input_dir / "truth.json"
        return str(candidate) if candidate.exists() else None
    return str(Path(value).resolve())


def _execute_run(
    input_dir: Path,
    config: AnalysisConfig,
    db_path: Path,
    output_path: Path | None,
    tables_dir: Path | None,
    truth_value: str,
    write_database: bool,
) -> dict[str, Any]:
    truth_path = _resolve_truth(input_dir, truth_value)
    report = build_report(input_dir, config, truth_path)
    snapshot = snapshot_from_report(report)
    persistence: dict[str, Any] | None = None
    if write_database:
        persistence = persist_analysis(db_path, snapshot)
        report["persistence"] = persistence
        report["rerun_check"] = {
            key: persistence[key]
            for key in (
                "status",
                "attempt_number",
                "identical",
                "previous_digest",
                "current_digest",
                "difference_count",
                "differences",
            )
        }
    else:
        report["persistence"] = None
        report["rerun_check"] = None
    if output_path is not None:
        _write_json(output_path, report)
    if tables_dir is not None:
        report["csv_export"] = export_tables(report, tables_dir)
    return report


def _print_run_summary(
    report: dict[str, Any],
    output_path: Path | None,
    db_path: Path | None,
    tables_dir: Path | None,
) -> None:
    summary = report["summary"]
    print(f"批次: {report['batch_id']}")
    print(
        "装载: "
        f"{report['parse_summary']['loaded_photo_count']} 张照片, "
        f"{report['parse_summary']['loaded_annotator_count']} 位标注者, "
        f"{report['parse_summary']['valid_box_count']} 个有效框"
    )
    print(
        "解析异常: "
        f"{report['parse_summary']['rejected_record_count']} 条"
    )
    print(
        "匹配: "
        f"{summary['matched_pair_count']} 对; "
        f"唯一孤立框 {summary['unique_unmatched_box_count']} 个; "
        f"类别混淆对 {summary['category_confusion_pair_count']} 个"
    )
    print(
        "归因: "
        f"口径分歧簇 {summary['systematic_cluster_count']} 个, "
        f"随机笔误簇 {summary['random_typo_cluster_count']} 个"
    )
    print(
        "建议: "
        f"专家仲裁 {summary['action_counts']['expert_arbitration']} 张, "
        f"补充标注 {summary['action_counts']['supplemental_labeling']} 张, "
        f"可直接入库 {summary['action_counts']['accept']} 张"
    )
    persistence = report.get("persistence")
    if persistence:
        if persistence["status"] == "stored":
            print(f"SQLite: 首次写入 {db_path}")
        else:
            print(
                f"SQLite 重跑核对: "
                f"{'逐字段完全一致' if persistence['identical'] else '发现差异'} "
                f"(差异 {persistence['difference_count']} 项, "
                f"尝试 #{persistence['attempt_number']})"
            )
    verification = report.get("truth_verification")
    if verification:
        print(
            f"合成真值验收: "
            f"{'通过' if verification['passed'] else '未通过'} "
            f"({verification['passed_check_count']}/{verification['check_count']})"
        )
    if output_path is not None:
        print(f"报告: {output_path}")
    if tables_dir is not None:
        print(f"CSV 表: {tables_dir}")


def _add_run_arguments(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--input", required=True, help="数据集目录")
    parser.add_argument("--db", default="artifacts/audit.db", help="SQLite 路径")
    parser.add_argument("--out", default="artifacts/report.json", help="JSON 报告路径")
    parser.add_argument(
        "--tables-dir",
        default=None,
        help="CSV 输出目录；默认 <out 父目录>/<batch>_tables",
    )
    parser.add_argument(
        "--no-csv", action="store_true", help="不输出 CSV 投影"
    )
    parser.add_argument(
        "--truth",
        default="auto",
        help="truth.json 路径；auto 自动查找，none 跳过真值验收",
    )
    parser.add_argument(
        "--denominator",
        choices=("baseline", "union"),
        default="baseline",
        help="一致率分母口径",
    )
    parser.add_argument(
        "--baseline-policy",
        choices=("history", "most_boxes", "lexical"),
        default="history",
        help="匹配基准标注者选择策略",
    )
    parser.add_argument("--match-iou", type=float, default=0.10)
    parser.add_argument("--confusion-iou", type=float, default=0.10)
    parser.add_argument("--cluster-eps", type=float, default=0.64)
    parser.add_argument("--cluster-min-samples", type=int, default=2)
    parser.add_argument("--cluster-min-photos", type=int, default=2)
    parser.add_argument("--training-min-samples", type=int, default=20)
    parser.add_argument("--seed", type=int, default=20261208)
    parser.add_argument(
        "--no-db", action="store_true", help="只分析，不写 SQLite"
    )


def _cmd_generate(args: argparse.Namespace) -> int:
    output_dir = Path(args.out).resolve()
    truth = generate_synthetic_dataset(
        output_dir,
        seed=args.seed,
        photo_count=args.photos,
        inject_invalid=not args.no_invalid,
    )
    print(f"合成样本: {output_dir}")
    print(f"批次: {truth['batch_id']}")
    print(f"照片: {len(truth['photos'])}")
    print(f"真值框映射: {len(truth['box_truth_refs'])}")
    print(f"注入口径簇: {len(truth['injected']['systematic_caliber_disagreements'])}")
    print(f"注入孤立笔误: {len(truth['injected']['isolated_typos'])}")
    print(f"注入非法记录: {len(truth['injected']['expected_rejections'])}")
    return 0


def _cmd_run(args: argparse.Namespace) -> int:
    input_dir = Path(args.input).resolve()
    config = _config_from_args(args)
    config.validate()
    output_path = Path(args.out).resolve()
    db_path = Path(args.db).resolve()
    tables_dir = (
        None
        if args.no_csv
        else (
            Path(args.tables_dir).resolve()
            if args.tables_dir
            else output_path.parent / f"{input_dir.name}_tables"
        )
    )
    report = _execute_run(
        input_dir=input_dir,
        config=config,
        db_path=db_path,
        output_path=output_path,
        tables_dir=tables_dir,
        truth_value=args.truth,
        write_database=not args.no_db,
    )
    _print_run_summary(
        report,
        output_path,
        None if args.no_db else db_path,
        tables_dir,
    )
    if report.get("truth_verification") and not report["truth_verification"]["passed"]:
        print("真值验收失败详情已写入 JSON 报告的 truth_verification 字段", file=sys.stderr)
        return 1
    return 0


def _cmd_verify(args: argparse.Namespace) -> int:
    input_dir = Path(args.input).resolve()
    truth_path = _resolve_truth(input_dir, args.truth)
    if truth_path is None:
        print("未找到 truth.json，无法执行真值验收", file=sys.stderr)
        return 2
    config = _config_from_args(args)
    config.validate()
    report = build_report(input_dir, config, truth_path)
    verification = report["truth_verification"]
    print(
        f"真值验收: {'通过' if verification['passed'] else '未通过'} "
        f"({verification['passed_check_count']}/{verification['check_count']})"
    )
    for check in verification["checks"]:
        print(f"- {'PASS' if check['passed'] else 'FAIL'} {check['check']}")
    if args.out:
        _write_json(Path(args.out).resolve(), report)
    return 0 if verification["passed"] else 1


def _cmd_query(args: argparse.Namespace) -> int:
    db_path = Path(args.db).resolve()
    if args.batch is None:
        result = {"runs": list_runs(db_path)}
    elif args.photo is None:
        result = query_batch(db_path, args.batch)
    else:
        result = query_photo(db_path, args.batch, args.photo)
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0 if result.get("found", True) else 1


def _cmd_demo(args: argparse.Namespace) -> int:
    root = Path(args.workdir).resolve()
    dataset_dir = root / "dataset"
    db_path = root / "audit.db"
    report_path = root / "report.json"
    tables_dir = root / "tables"
    root.mkdir(parents=True, exist_ok=True)
    if args.reset:
        if db_path.exists():
            db_path.unlink()
        shutil.rmtree(dataset_dir, ignore_errors=True)
        shutil.rmtree(tables_dir, ignore_errors=True)
    truth = generate_synthetic_dataset(
        dataset_dir,
        seed=args.seed,
        photo_count=args.photos,
        inject_invalid=True,
    )
    config = AnalysisConfig(seed=args.seed)
    config.validate()
    first = _execute_run(
        dataset_dir,
        config,
        db_path,
        report_path,
        tables_dir,
        "auto",
        True,
    )
    second = _execute_run(
        dataset_dir,
        config,
        db_path,
        report_path,
        tables_dir,
        "auto",
        True,
    )
    print(f"演示目录: {root}")
    print(f"合成批次: {truth['batch_id']}")
    _print_run_summary(second, report_path, db_path, tables_dir)
    print(
        f"首次持久化: {first['persistence']['status']}; "
        f"重跑: {'一致' if second['persistence']['identical'] else '不一致'}"
    )
    passed = bool(
        second.get("truth_verification", {}).get("passed")
        and second["persistence"]["identical"]
    )
    return 0 if passed else 1


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="insect-audit",
        description="离线多标注者昆虫观测一致性审计与仲裁建议",
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    generate = subparsers.add_parser("generate", help="生成固定种子合成样本")
    generate.add_argument("--out", required=True, help="输出数据集目录")
    generate.add_argument("--seed", type=int, default=20261208)
    generate.add_argument("--photos", type=int, default=24)
    generate.add_argument("--no-invalid", action="store_true")
    generate.set_defaults(func=_cmd_generate)

    run = subparsers.add_parser("run", help="执行完整审计并持久化")
    _add_run_arguments(run)
    run.set_defaults(func=_cmd_run)

    verify = subparsers.add_parser("verify", help="使用合成真值自动验收")
    _add_run_arguments(verify)
    verify.set_defaults(func=_cmd_verify)

    query = subparsers.add_parser("query", help="从 SQLite 回查批次或照片")
    query.add_argument("--db", default="artifacts/audit.db")
    query.add_argument("--batch", default=None)
    query.add_argument("--photo", default=None)
    query.set_defaults(func=_cmd_query)

    demo = subparsers.add_parser("demo", help="生成样本、审计、真值验收并重跑")
    demo.add_argument("--workdir", default="artifacts/demo")
    demo.add_argument("--seed", type=int, default=20261208)
    demo.add_argument("--photos", type=int, default=24)
    demo.add_argument("--reset", action="store_true", default=True)
    demo.add_argument("--no-reset", action="store_false", dest="reset")
    demo.set_defaults(func=_cmd_demo)
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return int(args.func(args))
    except Exception as exc:
        print(f"错误: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
