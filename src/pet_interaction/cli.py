from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

from .analysis import analyze_project
from .diagnostics import render_diagnostics, render_summary
from .errors import BusinessError
from .generator import VALID_ANOMALIES, generate_project
from .incremental import run_incremental
from .loader import load_project


def _json_text(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, indent=2)


def _write_json(path: str | Path, value: Any) -> None:
    Path(path).write_text(_json_text(value) + "\n", encoding="utf-8")


def _load_patch(path: str | Path) -> dict[str, Any]:
    try:
        value = json.loads(Path(path).read_text(encoding="utf-8"))
    except OSError as exc:
        raise BusinessError("E_IO", f"cannot read patch: {exc}", path=str(path)) from exc
    except json.JSONDecodeError as exc:
        raise BusinessError(
            "E_JSON_PARSE",
            f"invalid patch JSON: {exc.msg}",
            path=f"line {exc.lineno}, column {exc.colno}",
        ) from exc
    if not isinstance(value, dict):
        raise BusinessError("E_PATCH_INVALID", "patch root must be a JSON object", path="$")
    return value


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="pet-workbench",
        description="宠物互动标注工作台：生成、校验、回合判定、增量重算与诊断",
    )
    parser.add_argument("--version", action="version", version="pet-interaction-workbench 0.1.0")
    subparsers = parser.add_subparsers(dest="command", required=True)

    generate = subparsers.add_parser("generate", help="生成固定种子的互动教学工程")
    generate.add_argument("--seed", type=int, default=20261129)
    generate.add_argument("--frames", type=int, default=150)
    generate.add_argument("--fps", type=float, default=30.0)
    generate.add_argument(
        "--anomaly",
        action="append",
        choices=sorted(VALID_ANOMALIES),
        default=[],
        help="注入业务异常，可重复",
    )
    generate.add_argument("--out", help="输出工程路径；省略时写到标准输出")

    validate = subparsers.add_parser("validate", help="结构校验与业务完整性校验")
    validate.add_argument("project")

    analyze = subparsers.add_parser("analyze", help="执行全量注视与回合计判定")
    analyze.add_argument("project")
    analyze.add_argument("--out", help="可选结果文件")

    diagnose = subparsers.add_parser("diagnose", help="命令行诊断视图")
    diagnose.add_argument("project")
    diagnose.add_argument("--turn", help="只显示指定回合")
    diagnose.add_argument("--start-frame", type=int)
    diagnose.add_argument("--end-frame", type=int)

    summary = subparsers.add_parser("summary", help="输出可读互动质量摘要")
    summary.add_argument("project")
    summary.add_argument("--json", action="store_true", help="输出 JSON 摘要")

    incremental = subparsers.add_parser("incremental", help="局部修订增量重算并做全量一致性比对")
    incremental.add_argument("--project", required=True, help="基础工程")
    incremental.add_argument("--patch", required=True, help="局部修订 JSON 文件")
    incremental.add_argument("--out", help="可选增量结果文件")
    return parser


def _run(args: argparse.Namespace) -> int:
    if args.command == "generate":
        project = generate_project(
            seed=args.seed,
            frame_count=args.frames,
            fps=args.fps,
            anomalies=args.anomaly,
        )
        if args.out:
            _write_json(args.out, project)
            print(
                _json_text(
                    {
                        "ok": True,
                        "output": str(Path(args.out)),
                        "project_id": project["project_id"],
                        "frame_count": project["video"]["frame_count"],
                        "anomalies": args.anomaly,
                    }
                )
            )
        else:
            print(_json_text(project))
        return 0

    if args.command == "validate":
        project = load_project(args.project)
        print(
            _json_text(
                {
                    "ok": True,
                    "project_id": project.project_id,
                    "seed": project.seed,
                    "frame_count": project.frame_count,
                    "fps": project.fps,
                    "prop_ids": sorted(project.props),
                    "event_count": len(project.events),
                }
            )
        )
        return 0

    if args.command == "analyze":
        result = analyze_project(args.project)
        if args.out:
            _write_json(args.out, result)
            print(
                _json_text(
                    {
                        "ok": True,
                        "output": str(Path(args.out)),
                        "turn_count": len(result["turns"]),
                        "summary": {
                            "completeness_ratio": result["summary"]["completeness_ratio"],
                            "average_gaze_hold_ms": result["summary"]["average_gaze_hold_ms"],
                            "average_response_delay_ms": result["summary"]["average_response_delay_ms"],
                        },
                    }
                )
            )
        else:
            print(_json_text(result))
        return 0

    if args.command == "diagnose":
        result = analyze_project(args.project)
        print(
            render_diagnostics(
                result,
                turn_id=args.turn,
                start_frame=args.start_frame,
                end_frame=args.end_frame,
            )
        )
        return 0

    if args.command == "summary":
        result = analyze_project(args.project)
        if args.json:
            print(_json_text(result["summary"]))
        else:
            print(render_summary(result))
        return 0

    if args.command == "incremental":
        project = load_project(args.project)
        patch = _load_patch(args.patch)
        result = run_incremental(project, patch)
        if args.out:
            _write_json(args.out, result)
            print(_json_text({"ok": True, "output": str(Path(args.out)), **result["incremental"]}))
        else:
            print(_json_text(result))
        return 0 if result["incremental"]["consistent"] else 1

    raise AssertionError(f"unhandled command: {args.command}")


def main(argv: list[str] | None = None) -> int:
    parser = _parser()
    args = parser.parse_args(argv)
    try:
        return _run(args)
    except BusinessError as exc:
        sys.stderr.write(_json_text({"ok": False, "error": exc.to_dict()}) + "\n")
        return 2
    except KeyError as exc:
        sys.stderr.write(_json_text({"ok": False, "error": {"code": "E_DIAGNOSTIC", "message": str(exc)}}) + "\n")
        return 2

