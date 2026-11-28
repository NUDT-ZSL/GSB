"""Command-line entry points for generation, validation, search and serving."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

from .engine import Engine, SearchLimitError
from .errors import EventError, ProjectLoadError, ProjectValidationError
from .incremental import apply_event
from .parser import load_project_file, parse_project
from .sample_generator import DEFAULT_SEED, generate_sample


def _read_json(path: str | Path) -> Any:
    with Path(path).open("r", encoding="utf-8") as handle:
        return json.load(handle)


def _dump(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, indent=2, sort_keys=False)


def _write_or_print(value: Any, output: str | None) -> None:
    text = _dump(value)
    if output:
        path = Path(output)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text + "\n", encoding="utf-8")
        print(f"已写入 {path}")
    else:
        print(text)


def _parse_attribute_filters(values: list[str]) -> dict[str, float]:
    result: dict[str, float] = {}
    for item in values:
        if "=" not in item:
            raise ValueError(f"attribute filter must be name=value: {item}")
        name, raw = item.split("=", 1)
        if not name:
            raise ValueError(f"attribute filter name is empty: {item}")
        result[name] = float(raw)
    return result


def _handle_error(exc: Exception) -> int:
    if isinstance(exc, (ProjectValidationError, ProjectLoadError, EventError)):
        payload = exc.to_dict()
    elif isinstance(exc, SearchLimitError):
        payload = {
            "ok": False,
            "issues": [
                {
                    "code": "search_limit",
                    "path": "$.search",
                    "message": str(exc),
                }
            ],
        }
    else:
        payload = {
            "ok": False,
            "issues": [{"code": "error", "path": "$", "message": str(exc)}],
        }
    print(_dump(payload), file=sys.stderr)
    return 2 if not isinstance(exc, SearchLimitError) else 3


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="asset-composer",
        description="离线后期资产合成内核",
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    generate = subparsers.add_parser("generate", help="生成确定性样本与解析真值")
    generate.add_argument("--seed", type=int, default=DEFAULT_SEED)
    generate.add_argument("--out", default="artifacts/generated")

    validate = subparsers.add_parser("validate", help="校验工程并输出合成图摘要")
    validate.add_argument("project")
    validate.add_argument("--output")

    run = subparsers.add_parser("run", help="全量分析工程")
    run.add_argument("project")
    run.add_argument("--output")
    run.add_argument(
        "--no-project",
        action="store_true",
        help="输出中省略原始工程",
    )

    search = subparsers.add_parser("search", help="检索可复用素材与配方")
    search.add_argument("project")
    search.add_argument("--material-type")
    search.add_argument("--attr", action="append", default=[])
    search.add_argument("--query")
    search.add_argument("--output")

    event = subparsers.add_parser("event", help="应用事件并输出增量/全量比对")
    event.add_argument("project")
    event.add_argument("event_file")
    event.add_argument("--output")
    event.add_argument(
        "--report-only",
        action="store_true",
        help="只输出受影响范围和一致性报告",
    )

    serve = subparsers.add_parser("serve", help="启动本地交互式演示")
    serve.add_argument("--project", default="artifacts/generated/sample_project.json")
    serve.add_argument("--host", default="127.0.0.1")
    serve.add_argument("--port", type=int, default=8000)
    serve.add_argument("--no-browser", action="store_true")
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        if args.command == "generate":
            truth = generate_sample(args.out, seed=args.seed)
            print(
                _dump(
                    {
                        "ok": True,
                        "output_dir": str(Path(args.out)),
                        "project_sha256": truth["project_sha256"],
                        "invalid_cases": len(truth["invalid_cases"]),
                        "summary": truth["parse_truth"]["canonical_run"]["summary"],
                    }
                )
            )
            return 0
        if args.command == "validate":
            project = load_project_file(args.project)
            engine = Engine(project)
            payload = {
                "ok": True,
                "project_id": project.project_id,
                "counts": {
                    "materials": len(project.materials),
                    "recipes": len(project.recipes),
                    "demands": len(project.demands),
                },
                "graph": engine.graph,
            }
            _write_or_print(payload, args.output)
            return 0
        if args.command == "run":
            project = load_project_file(args.project)
            result = Engine(project).analyze()
            _write_or_print(
                result.to_dict(include_project=not args.no_project),
                args.output,
            )
            return 0
        if args.command == "search":
            project = load_project_file(args.project)
            result = Engine(project).analyze()
            filters = _parse_attribute_filters(args.attr)
            payload = result.search_assets(
                material_type=args.material_type,
                attributes=filters,
                query=args.query,
            )
            _write_or_print(payload, args.output)
            return 0
        if args.command == "event":
            project = load_project_file(args.project)
            event_data = _read_json(args.event_file)
            if isinstance(event_data, dict) and "event" in event_data:
                event_data = event_data["event"]
            engine = Engine(project)
            engine.analyze()
            incremental = apply_event(engine, event_data)
            if args.report_only:
                payload = {
                    "event": incremental.event,
                    "affected": incremental.affected,
                    "consistency": incremental.consistency,
                }
            else:
                payload = incremental.to_dict()
            _write_or_print(payload, args.output)
            return 0
        if args.command == "serve":
            from .web import serve

            serve(
                project_path=args.project,
                host=args.host,
                port=args.port,
                open_browser=not args.no_browser,
            )
            return 0
    except (
        ProjectLoadError,
        ProjectValidationError,
        EventError,
        SearchLimitError,
        OSError,
        ValueError,
    ) as exc:
        return _handle_error(exc)
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
