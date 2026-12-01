"""Command-line entry point for generation, search, batch and evaluation."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

from .dataset import generate_dataset
from .evaluation import evaluate_comparison, load_queries, summary_markdown
from .service import ROUTE_NAMES, RetrievalService, SearchConfig


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="component-retrieval",
        description="本地离线 UI 组件多路检索服务",
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    generate = subparsers.add_parser("generate", help="生成确定性组件库与查询集")
    generate.add_argument("--data-root", default="data")
    generate.add_argument("--per-type", type=int, default=20)
    generate.add_argument("--no-overwrite", action="store_true")

    evaluate = subparsers.add_parser("evaluate", help="执行离线 Top-k/NDCG 评价")
    evaluate.add_argument("--data-root", default="data")
    evaluate.add_argument("--components", default="")
    evaluate.add_argument("--queries", default="")
    evaluate.add_argument("--k", type=int, default=10)
    evaluate.add_argument("--output", default="artifacts/evaluation_report.json")
    evaluate.add_argument("--markdown", default="artifacts/evaluation_report.md")
    evaluate.add_argument("--quiet", action="store_true")

    search = subparsers.add_parser("search", help="执行单条查询")
    search.add_argument("--data-root", default="data")
    search.add_argument("--components", default="")
    search.add_argument("--query-id", default="cli_query")
    search.add_argument("--text", default="")
    search.add_argument("--screenshot", default="")
    search.add_argument("--screenshot-constraints", default="")
    search.add_argument("--layout", default="")
    search.add_argument("--disable-vision", action="store_true")
    search.add_argument("--routes", default="text,vision,layout")
    search.add_argument("--top-k", type=int, default=10)

    batch = subparsers.add_parser("batch", help="批量执行查询并返回逐条错误")
    batch.add_argument("--data-root", default="data")
    batch.add_argument("--components", default="")
    batch.add_argument("--queries", default="")
    batch.add_argument("--routes", default="text,vision,layout")
    batch.add_argument("--output", default="")

    validate = subparsers.add_parser("validate", help="校验组件库并列出装载错误")
    validate.add_argument("--data-root", default="data")
    validate.add_argument("--components", default="")
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.command == "generate":
        summary = generate_dataset(
            args.data_root,
            per_type=args.per_type,
            overwrite=not args.no_overwrite,
        )
        print(json.dumps(summary, ensure_ascii=False, indent=2))
        return 0

    if args.command == "evaluate":
        data_root = Path(args.data_root)
        component_file = args.components or str(data_root / "components.jsonl")
        query_file = args.queries or str(data_root / "queries.json")
        service = RetrievalService.from_files(
            component_file,
            data_root=data_root,
            config=SearchConfig(top_k=args.k),
        )
        queries = load_queries(query_file)
        report = evaluate_comparison(service, queries, k=args.k)
        report["metadata"] = {
            "component_file": str(component_file),
            "query_file": str(query_file),
            "valid_component_count": len(service.components),
            "component_ingestion_errors": service.ingestion_errors,
        }
        output = Path(args.output)
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_text(
            json.dumps(report, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )
        markdown = Path(args.markdown)
        markdown.parent.mkdir(parents=True, exist_ok=True)
        markdown.write_text(
            summary_markdown(report, service.ingestion_errors),
            encoding="utf-8",
        )
        if not args.quiet:
            print(
                "三路融合: "
                f"hit@{args.k}={report['fusion']['top_k_hit_rate']:.4f}, "
                f"NDCG@{args.k}={report['fusion']['mean_ndcg']:.4f}, "
                f"MRR={report['fusion']['mean_reciprocal_rank']:.4f}"
            )
            print(
                "仅文本:   "
                f"hit@{args.k}={report['text_only']['top_k_hit_rate']:.4f}, "
                f"NDCG@{args.k}={report['text_only']['mean_ndcg']:.4f}, "
                f"MRR={report['text_only']['mean_reciprocal_rank']:.4f}"
            )
            print(
                "差值:     "
                f"hit={report['delta']['top_k_hit_rate']:+.4f}, "
                f"NDCG={report['delta']['mean_ndcg']:+.4f}, "
                f"MRR={report['delta']['mean_reciprocal_rank']:+.4f}"
            )
            print(f"JSON 报告: {output}")
            print(f"Markdown 报告: {markdown}")
        return 0

    if args.command == "search":
        service = _load_service(args.data_root, args.components)
        query = _build_cli_query(args)
        response = service.search(query, enabled_routes=_parse_routes(args.routes))
        print(json.dumps(response, ensure_ascii=False, indent=2))
        return 0 if response.get("ok") else 1

    if args.command == "batch":
        service = _load_service(args.data_root, args.components)
        query_file = args.queries or str(Path(args.data_root) / "queries.json")
        queries = load_queries(query_file)
        response = service.search_batch(
            queries, enabled_routes=_parse_routes(args.routes)
        )
        if args.output:
            output = Path(args.output)
            output.parent.mkdir(parents=True, exist_ok=True)
            output.write_text(
                json.dumps(response, ensure_ascii=False, indent=2) + "\n",
                encoding="utf-8",
            )
        print(
            json.dumps(
                {
                    "library_size": response["library_size"],
                    "result_count": response["result_count"],
                    "success_count": response["success_count"],
                    "error_count": response["error_count"],
                    "errors": response["errors"],
                    "component_ingestion_errors": response[
                        "component_ingestion_errors"
                    ],
                },
                ensure_ascii=False,
                indent=2,
            )
        )
        return 0

    if args.command == "validate":
        service = _load_service(args.data_root, args.components)
        print(
            json.dumps(
                {
                    "valid_component_count": len(service.components),
                    "error_count": len(service.ingestion_errors),
                    "errors": service.ingestion_errors,
                },
                ensure_ascii=False,
                indent=2,
            )
        )
        return 0 if not service.ingestion_errors else 2

    parser.print_help()
    return 2


def _load_service(data_root: str, component_file: str) -> RetrievalService:
    root = Path(data_root)
    return RetrievalService.from_files(
        component_file or str(root / "components.jsonl"),
        data_root=root,
    )


def _build_cli_query(args: argparse.Namespace) -> dict[str, Any]:
    query: dict[str, Any] = {
        "query_id": args.query_id,
        "text": args.text,
        "top_k": args.top_k,
    }
    if args.screenshot:
        query["screenshot"] = args.screenshot
    if args.screenshot_constraints:
        try:
            query["screenshot_constraints"] = json.loads(
                args.screenshot_constraints
            )
        except json.JSONDecodeError as exc:
            raise SystemExit(
                f"--screenshot-constraints 不是合法 JSON: {exc}"
            ) from exc
    if args.layout:
        try:
            query["layout"] = json.loads(args.layout)
        except json.JSONDecodeError as exc:
            raise SystemExit(f"--layout 不是合法 JSON: {exc}") from exc
    if args.disable_vision:
        query["disable_vision"] = True
    return query


def _parse_routes(value: str) -> tuple[str, ...]:
    routes = tuple(
        route.strip() for route in value.split(",") if route.strip()
    )
    unknown = set(routes) - set(ROUTE_NAMES)
    if unknown:
        raise SystemExit(f"未知召回路径: {', '.join(sorted(unknown))}")
    return routes


if __name__ == "__main__":
    sys.exit(main())
