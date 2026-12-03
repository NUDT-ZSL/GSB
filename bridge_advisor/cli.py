"""Command-line entry point."""

from __future__ import annotations

import argparse
import sys
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Sequence

from .adjudicator import adjudicate
from .catalog import build_catalog
from .cost import CostModel
from .errors import ParseError
from .generator import connect_readonly, database_digest, generate_sample_database
from .manifest import build_manifest, catalog_digest, write_manifest
from .report import render_report
from .schema import PAGE_SIZE_BYTES, SCHEMA
from .sqlparser import parse_query


def _decimal_argument(value: str) -> Decimal:
    try:
        parsed = Decimal(value)
    except InvalidOperation as exc:
        raise argparse.ArgumentTypeError(f"invalid decimal value: {value}") from exc
    return parsed


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="bridge-adjudicator",
        description=(
            "生成确定性桥梁样例库，解析慢查询，按链路读数估算代价，"
            "裁决改写并逐行核对结果。"
        ),
    )
    parser.add_argument("--workdir", default=".", help="项目输出目录")
    parser.add_argument("--seed", type=int, default=20260101, help="样例数据种子")
    parser.add_argument("--db-name", default="sample.db", help="样例数据库文件名")
    parser.add_argument(
        "--report",
        default="bridge_decision_report.txt",
        help="裁决报告路径（相对路径以 workdir 为根）",
    )
    parser.add_argument(
        "--manifest",
        default="generated_catalog.json",
        help="确定性查询/候选清单 JSON 路径",
    )
    parser.add_argument(
        "--page-size",
        type=int,
        default=PAGE_SIZE_BYTES,
        help="页面大小（字节）",
    )
    parser.add_argument(
        "--link-rtt-ms",
        type=_decimal_argument,
        default=Decimal("120"),
        help="主库到只读副本实测往返时延（ms）",
    )
    parser.add_argument(
        "--link-bandwidth-bytes-per-ms",
        type=_decimal_argument,
        default=Decimal("64"),
        help="实测链路带宽（字节/ms）",
    )
    parser.add_argument(
        "--replica-backfill-page-ms",
        type=_decimal_argument,
        default=Decimal("0.4"),
        help="副本回表页单页代价（ms）",
    )
    parser.add_argument(
        "--local-read-page-ms",
        type=_decimal_argument,
        default=Decimal("0.02"),
        help="本地顺序读取单页代价（ms）",
    )
    parser.add_argument(
        "--local-backfill-page-ms",
        type=_decimal_argument,
        default=Decimal("0.05"),
        help="本地回表单页代价（ms）",
    )
    parser.add_argument(
        "--quiet",
        action="store_true",
        help="只写报告文件，不向标准输出打印报告",
    )
    parser.add_argument(
        "--validate-sql",
        metavar="SQL",
        default=None,
        help="仅校验一条 SQL 并输出 E_PARSE/OK；不做代价估算或候选裁决",
    )
    return parser


def _resolve_output(workdir: Path, value: str) -> Path:
    path = Path(value)
    if path.is_absolute():
        return path
    return workdir / path


def _render_validation_probe(sql: str, conn) -> str:
    lines = [
        "query_id=CLI_VALIDATE",
        "input_sql:",
        sql,
    ]
    try:
        parsed = parse_query(
            sql,
            SCHEMA,
            "CLI_VALIDATE",
            validate_conn=conn,
        )
    except ParseError as exc:
        lines.extend(
            [
                "parse_status=REJECTED_E_PARSE",
                f"parse_error={exc}",
                "cost_estimation=SKIPPED",
                "candidate_adjudication=SKIPPED",
            ]
        )
        return "\n".join(lines) + "\n"
    lines.append("parse_status=OK")
    lines.append(
        "scan_nodes="
        + "|".join(
            f"{relation.table}[{relation.alias}]" for relation in parsed.relations
        )
    )
    lines.append(
        "projection_nodes="
        + "|".join(item.output_name for item in parsed.select_items)
    )
    lines.append(
        "join_nodes="
        + (
            "|".join(
                f"{relation.table}[{relation.alias}]"
                for relation in parsed.relations[1:]
            )
            or "NONE"
        )
    )
    lines.append(
        "aggregate_nodes="
        + ("|".join(parsed.aggregate_functions) if parsed.aggregate_functions else "NONE")
    )
    lines.append("predicates:")
    for conjunct in parsed.where_conjuncts:
        labels = []
        for alias in conjunct.tables:
            relation = parsed.relation(alias)
            labels.append(f"{alias}:{relation.table}" if relation else alias)
        lines.append(
            f"  {conjunct.predicate_id} tables={','.join(labels) or '-'} "
            f"pushable={'YES' if conjunct.pushable else 'NO'} "
            f"reason={conjunct.reason} text={conjunct.text}"
        )
        for branch in conjunct.branches:
            branch_labels = []
            for alias in branch.tables:
                relation = parsed.relation(alias)
                branch_labels.append(f"{alias}:{relation.table}" if relation else alias)
            lines.append(
                f"    {branch.branch_id} tables={','.join(branch_labels) or '-'} "
                f"null_sensitive={'YES' if branch.null_sensitive else 'NO'} "
                f"pushable={'YES' if branch.pushable else 'NO'} "
                f"reason={branch.reason} text={branch.text}"
            )
    lines.extend(
        [
            "cost_estimation=SKIPPED_VALIDATE_ONLY",
            "candidate_adjudication=SKIPPED_VALIDATE_ONLY",
        ]
    )
    return "\n".join(lines) + "\n"


def main(argv: Sequence[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    workdir = Path(args.workdir)
    workdir.mkdir(parents=True, exist_ok=True)
    report_path = _resolve_output(workdir, args.report)
    manifest_path = _resolve_output(workdir, args.manifest)
    model = CostModel(
        page_size_bytes=args.page_size,
        link_rtt_ms=args.link_rtt_ms,
        link_bandwidth_bytes_per_ms=args.link_bandwidth_bytes_per_ms,
        replica_backfill_page_ms=args.replica_backfill_page_ms,
        local_read_page_ms=args.local_read_page_ms,
        local_backfill_page_ms=args.local_backfill_page_ms,
    )
    generated = generate_sample_database(
        workdir,
        seed=args.seed,
        filename=args.db_name,
    )
    conn = connect_readonly(generated.path)
    try:
        if args.validate_sql is not None:
            sys.stdout.write(_render_validation_probe(args.validate_sql, conn))
            return 0
        digest = database_digest(conn)
        catalog = build_catalog()
        analyses = adjudicate(conn, catalog, model)
        catalog_sha256 = catalog_digest(catalog)
        report_text = render_report(
            generated=generated,
            catalog=catalog,
            analyses=analyses,
            model=model,
            data_digest=digest,
            catalog_sha256=catalog_sha256,
        )
        manifest = build_manifest(
            generated=generated,
            catalog=catalog,
            analyses=analyses,
            model=model,
            data_digest=digest,
        )
    finally:
        conn.close()

    write_manifest(manifest_path, manifest)
    report_path.parent.mkdir(parents=True, exist_ok=True)
    report_text += "\n"
    report_path.write_text(report_text, encoding="utf-8")
    if not args.quiet:
        sys.stdout.write(report_text)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
