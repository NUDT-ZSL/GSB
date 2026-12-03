"""Command-line entry point for the offline kernel."""

from __future__ import annotations

import argparse
import json
import sys
from datetime import date
from pathlib import Path
from typing import Any

from .config import ExplorationConfig
from .engine import ExplorationKernel
from .errors import KernelError, as_error


def _load(path: Path) -> Any:
    if not path.exists():
        raise KernelError(
            "E_DATA_NOT_FOUND",
            f"找不到输入文件: {path}",
            path=str(path),
        )
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise KernelError(
            "E_DATA_INVALID",
            f"无法读取 JSON 文件: {path}",
            path=str(path),
            reason=str(exc),
        ) from exc


def _reset_database(path: Path) -> None:
    for suffix in ("", "-wal", "-shm"):
        candidate = Path(str(path) + suffix)
        if candidate.exists():
            candidate.unlink()


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="医学影像教学资源匹配、探索预算、覆盖与归因内核"
    )
    parser.add_argument("--data-dir", default="sample_data")
    parser.add_argument("--db", default="sample_data/exploration.db")
    parser.add_argument("--output", default="sample_data/run_output.json")
    parser.add_argument("--reset", action="store_true", help="运行前清空本地账目库")
    parser.add_argument("--date", help="查询缺省日期 YYYY-MM-DD")
    parser.add_argument("--stdout", action="store_true", help="将完整结果打印到标准输出")
    parser.add_argument("--history-resource", help="仅回看某资源的曝光历史")
    parser.add_argument("--history-date", help="仅回看某日期的曝光历史")
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    data_dir = Path(args.data_dir)
    db_path = Path(args.db)
    output_path = Path(args.output)

    try:
        default_date = (
            date.fromisoformat(args.date) if args.date is not None else None
        )
    except ValueError:
        error = as_error("E_INVALID_DATE", "--date 必须是 YYYY-MM-DD")
        if args.stdout:
            print(json.dumps({"status": "error", "errors": [error]}, ensure_ascii=False))
        else:
            print(error["message"], file=sys.stderr)
        return 2

    try:
        if args.reset:
            _reset_database(db_path)
        kernel = ExplorationKernel(
            ExplorationConfig.from_mapping(_load(data_dir / "config.json")),
            db_path,
        )
        if args.history_resource or args.history_date:
            history = kernel.exposure_history(
                args.history_date,
                args.history_resource,
            )
            print(json.dumps(history, ensure_ascii=False, indent=2, sort_keys=True))
            return 0

        resources = _load(data_dir / "resources.json")
        queries = _load(data_dir / "queries.json")
        exposures = _load(data_dir / "exposures.json")
        result = kernel.run_batch(
            resources,
            queries,
            exposures,
            default_date=default_date,
        )
        output_path.parent.mkdir(parents=True, exist_ok=True)
        output_path.write_text(
            json.dumps(result, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
            encoding="utf-8",
        )

        displays = sum(
            len(query.get("display", []))
            for query in result["queries"]
            if query.get("status") == "ok"
        )
        exploration = sum(
            query.get("exploration_slots_spent", 0)
            for query in result["queries"]
            if query.get("status") == "ok"
        )
        remaining = {
            item["query_date"]: item["remaining"]
            for item in result["daily_budgets"]
        }
        print(
            f"queries={len(result['queries'])} displays={displays} "
            f"exploration={exploration} remaining={remaining}"
        )
        print(f"output={output_path}")
        if args.stdout:
            print(json.dumps(result, ensure_ascii=False, indent=2, sort_keys=True))
        return 0
    except KernelError as exc:
        payload = {"status": "error", "errors": [exc.as_dict()]}
        if args.stdout:
            print(json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True))
        else:
            print(f"{exc.code}: {exc.message}", file=sys.stderr)
            if exc.details:
                print(json.dumps(exc.details, ensure_ascii=False), file=sys.stderr)
        return 2
    except Exception as exc:
        payload = {
            "status": "error",
            "errors": [as_error("E_INTERNAL", f"内核异常: {exc}")],
        }
        if args.stdout:
            print(json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True))
        else:
            print(f"E_INTERNAL: {exc}", file=sys.stderr)
        return 3
    finally:
        if "kernel" in locals():
            kernel.close()

if __name__ == "__main__":
    raise SystemExit(main())
