"""Command-line interface for query execution and audit replay."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

from . import audit
from .kernel import QueryExecutionError, QueryKernel, QueryRequest
from .predicates import QueryParseError
from .sample_data import generate_sample


def _repository_root() -> Path:
    return Path(__file__).resolve().parent.parent


def read_station_file(path: str | Path) -> list[str]:
    text = Path(path).read_text(encoding="utf-8")
    stations: list[str] = []
    for line in text.splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        stations.append(stripped)
    return stations


def _print_json(payload: Any) -> None:
    print(json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=False))


def _write_json(path: str | Path, payload: Any) -> None:
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=False) + "\n",
        encoding="utf-8",
    )


def build_parser() -> argparse.ArgumentParser:
    repository = _repository_root()
    parser = argparse.ArgumentParser(
        description=(
            "按外部时间窗口与重点站点列表裁剪站点/日期分区，"
            "并用全量扫描做独立结果核对。"
        )
    )
    parser.add_argument("--query", "--sql-file", dest="query", help="查询 SQL 文件")
    parser.add_argument(
        "--window-start",
        "--start",
        dest="window_start",
        help="外部时间窗口起点，如 2026-11-30T22:00:00",
    )
    parser.add_argument(
        "--window-end",
        "--end",
        dest="window_end",
        help="外部时间窗口终点，如 2026-11-30T23:59:59",
    )
    parser.add_argument(
        "--stations",
        "--station-file",
        dest="stations_file",
        help="重点站点列表文件，每行一个站点；空文件/仅注释表示空列表",
    )
    parser.add_argument(
        "--partitions",
        default=str(repository / "data" / "partitions"),
        help="站点/日期分区目录",
    )
    parser.add_argument(
        "--inspections",
        default=str(repository / "data" / "inspections"),
        help="按站点存放的巡检记录目录",
    )
    parser.add_argument(
        "--audit-db",
        default=str(repository / "data" / "audit" / "query_audit.sqlite"),
        help="审计账目 SQLite 路径",
    )
    parser.add_argument("--query-id", help="指定查询标识；默认自动生成")
    parser.add_argument("--report-out", help="同时把完整 JSON 报告写入文件")
    parser.add_argument(
        "--generate-sample-if-missing",
        action="store_true",
        help="分区目录不存在时先生成固定样本",
    )
    parser.add_argument(
        "--show-query-id",
        help="从账目库回看指定查询的完整裁剪与命中明细",
    )
    parser.add_argument(
        "--list-queries",
        action="store_true",
        help="列出最近的账目查询",
    )
    parser.add_argument(
        "--limit",
        type=int,
        default=20,
        help="配合 --list-queries 的最大条数",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)

    try:
        if args.show_query_id:
            payload = audit.load_query_report(args.audit_db, args.show_query_id)
            _print_json(payload)
            return 0
        if args.list_queries:
            payload = audit.list_query_runs(args.audit_db, limit=args.limit)
            _print_json(payload)
            return 0

        missing = [
            name
            for name, value in (
                ("--query", args.query),
                ("--window-start", args.window_start),
                ("--window-end", args.window_end),
                ("--stations", args.stations_file),
            )
            if not value
        ]
        if missing:
            parser.error("缺少参数: " + ", ".join(missing))

        partitions_path = Path(args.partitions)
        inspections_path = Path(args.inspections)
        if args.generate_sample_if_missing and not partitions_path.exists():
            generate_sample(
                partitions_path,
                inspections_path,
                force=False,
            )

        query_sql = Path(args.query).read_text(encoding="utf-8")
        station_ids = read_station_file(args.stations_file)
        kernel = QueryKernel(
            partitions_dir=partitions_path,
            inspections_dir=inspections_path,
            audit_db=args.audit_db,
        )
        report = kernel.execute(
            QueryRequest(
                query_sql=query_sql,
                window_start=args.window_start,
                window_end=args.window_end,
                station_ids=station_ids,
                query_id=args.query_id,
            )
        )
        payload = report.as_dict()
        if args.report_out:
            _write_json(args.report_out, payload)
        _print_json(payload)
        return 0
    except (QueryParseError, QueryExecutionError, FileNotFoundError, ValueError, KeyError) as exc:
        print(
            json.dumps(
                {
                    "status": "error",
                    "error_type": type(exc).__name__,
                    "message": str(exc),
                },
                ensure_ascii=False,
                indent=2,
            ),
            file=sys.stderr,
        )
        return 2


if __name__ == "__main__":
    raise SystemExit(main())

