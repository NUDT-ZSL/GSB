"""Command-line entry point: ``python -m observatory.run``."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

from .config import Settings, load_settings
from .data import generate_observations, write_demo_reviews
from .errors import BusinessError
from .reports import write_error_report, write_json
from .state import load_state, status_payload
from .workbench import (
    ensure_directories,
    resolve_workspace,
    review_workbench,
    train_workbench,
)


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m observatory.run",
        description="公众科学观测类别判定与专家复核离线工作台",
    )
    parser.add_argument(
        "--root",
        default=".",
        help="工作区根目录，默认当前目录",
    )
    subparsers = parser.add_subparsers(dest="command")

    init_parser = subparsers.add_parser("init", help="只创建 data/state/reports 目录")
    init_parser.add_argument("--root", default=argparse.SUPPRESS)

    generate_parser = subparsers.add_parser("generate", help="生成固定种子观测样本")
    generate_parser.add_argument("--root", default=argparse.SUPPRESS)
    generate_parser.add_argument("--seed", type=int)
    generate_parser.add_argument("--n-observations", type=int)
    generate_parser.add_argument("--config")
    generate_parser.add_argument("--output")
    generate_parser.add_argument("--demo-reviews", default="data/demo_reviews.csv")
    generate_parser.add_argument("--demo-review-limit", type=int, default=6)

    train_parser = subparsers.add_parser("train", help="训练并持久化模型、映射与复核队列")
    train_parser.add_argument("--root", default=argparse.SUPPRESS)
    train_parser.add_argument("--seed", type=int)
    train_parser.add_argument("--n-observations", type=int)
    train_parser.add_argument("--config")
    train_parser.add_argument("--data", default="data/observations.csv")

    queue_parser = subparsers.add_parser("queue", help="读取重启后持久化的复核队列")
    queue_parser.add_argument("--root", default=argparse.SUPPRESS)
    queue_parser.add_argument("--limit", type=int, default=20)

    review_parser = subparsers.add_parser("review", help="回写专家复核并增量更新")
    review_parser.add_argument("--root", default=argparse.SUPPRESS)
    review_parser.add_argument("--seed", type=int)
    review_parser.add_argument("--n-observations", type=int)
    review_parser.add_argument("--config")
    review_parser.add_argument("--reviews", default="data/demo_reviews.csv")
    review_parser.add_argument("--data", default="data/observations.csv")

    status_parser = subparsers.add_parser("status", help="查看持久化状态")
    status_parser.add_argument("--root", default=argparse.SUPPRESS)

    pipeline_parser = subparsers.add_parser("pipeline", help="生成、训练、演示复核的完整流水线")
    pipeline_parser.add_argument("--root", default=argparse.SUPPRESS)
    pipeline_parser.add_argument("--seed", type=int)
    pipeline_parser.add_argument("--n-observations", type=int)
    pipeline_parser.add_argument("--config")
    pipeline_parser.add_argument("--skip-review", action="store_true")
    pipeline_parser.add_argument("--demo-review-limit", type=int, default=6)
    return parser


def _settings(args: argparse.Namespace, root: Path) -> Settings:
    overrides: dict[str, Any] = {}
    if getattr(args, "seed", None) is not None:
        overrides["seed"] = args.seed
    if getattr(args, "n_observations", None) is not None:
        overrides["n_observations"] = args.n_observations
    config_path = getattr(args, "config", None)
    if config_path:
        supplied_config = Path(config_path)
        if supplied_config.is_absolute():
            config_path = supplied_config
        else:
            workspace_config = root / supplied_config
            config_path = workspace_config if workspace_config.exists() else supplied_config
    return load_settings(config_path, overrides)


def _root(args: argparse.Namespace) -> Path:
    return Path(getattr(args, "root", ".")).resolve()


def _generate_payload(
    root: Path,
    settings: Settings,
    output: str | Path | None,
    demo_reviews_path: str | Path,
    demo_review_limit: int,
) -> dict[str, Any]:
    paths = resolve_workspace(root)
    ensure_directories(paths)
    destination = Path(output) if output else paths.data / "observations.csv"
    if not destination.is_absolute():
        destination = root / destination
    frame, generation = generate_observations(settings, destination)
    review_path = Path(demo_reviews_path)
    if not review_path.is_absolute():
        review_path = root / review_path
    reviews = write_demo_reviews(frame, review_path, limit=demo_review_limit)
    report = {
        "schema_version": 1,
        "status": "completed",
        "settings": settings.to_dict(),
        "generation": generation,
        "demo_reviews": {
            "path": str(review_path),
            "rows": int(len(reviews)),
        },
    }
    report_path = write_json(paths.reports / "generation_report.json", report)
    return {
        "status": "completed",
        "data": str(destination),
        "demo_reviews": str(review_path),
        "report": str(report_path),
        **generation,
    }


def _queue_payload(root: Path, limit: int) -> dict[str, Any]:
    paths = resolve_workspace(root)
    bundle = load_state(paths.state)
    queue = bundle["queue"].head(max(1, limit))
    return {
        "status": "ready",
        "state": str(paths.state / "state.json"),
        "queue_csv": str(paths.state / "queue.csv"),
        "unreviewed_rows": int(len(bundle["scored"])),
        "rows": queue.to_dict(orient="records"),
    }


def _run(args: argparse.Namespace) -> tuple[dict[str, Any], int]:
    root = _root(args)
    command = args.command or "pipeline"
    paths = resolve_workspace(root)
    ensure_directories(paths)
    if command == "init":
        return {
            "status": "initialized",
            "data": str(paths.data),
            "state": str(paths.state),
            "reports": str(paths.reports),
        }, 0
    if command == "status":
        return status_payload(paths.state), 0
    if command == "queue":
        return _queue_payload(root, args.limit), 0
    if command == "generate":
        settings = _settings(args, root)
        return _generate_payload(
            root,
            settings,
            args.output,
            args.demo_reviews,
            args.demo_review_limit,
        ), 0
    if command == "train":
        settings = _settings(args, root)
        data_path = Path(args.data)
        if not data_path.is_absolute():
            data_path = root / data_path
        summary = train_workbench(data_path, settings, paths, getattr(args, "config", None))
        return summary, 0
    if command == "review":
        settings = _settings(args, root)
        data_path = Path(args.data)
        if not data_path.is_absolute():
            data_path = root / data_path
        review_path = Path(args.reviews)
        if not review_path.is_absolute():
            review_path = root / review_path
        summary = review_workbench(review_path, data_path, settings, paths)
        return summary, 0
    if command == "pipeline":
        settings = _settings(args, root)
        generation = _generate_payload(
            root,
            settings,
            None,
            paths.data / "demo_reviews.csv",
            args.demo_review_limit,
        )
        training = train_workbench(
            paths.data / "observations.csv",
            settings,
            paths,
            getattr(args, "config", None),
        )
        if args.skip_review:
            return {
                "status": "completed",
                "generation": generation,
                "training": training,
                "review": None,
                "state": str(paths.state / "state.json"),
            }, 0
        review = review_workbench(
            paths.data / "demo_reviews.csv",
            paths.data / "observations.csv",
            settings,
            paths,
        )
        return {
            "status": review["status"],
            "generation": generation,
            "training": training,
            "review": review,
            "state": str(paths.state / "state.json"),
        }, 0
    raise BusinessError("CLI_001", f"未知命令: {command}")


def main(argv: list[str] | None = None) -> int:
    parser = _build_parser()
    args = parser.parse_args(argv)
    if args.command is None:
        args.command = "pipeline"
        args.skip_review = False
        args.demo_review_limit = 6
        args.config = None
        args.seed = None
        args.n_observations = None
    root = _root(args)
    reports_dir = root / "reports"
    reports_dir.mkdir(parents=True, exist_ok=True)
    try:
        payload, exit_code = _run(args)
    except BusinessError as error:
        error_path = write_error_report(reports_dir, error)
        payload = {
            "status": "failed",
            "error": error.as_dict(),
            "error_report": str(error_path),
        }
        exit_code = 1
    except Exception as error:  # unexpected failures still produce a business report
        wrapped = BusinessError(
            "SYS_001",
            "未预期的系统错误",
            {"detail": str(error), "type": type(error).__name__},
        )
        error_path = write_error_report(reports_dir, wrapped)
        payload = {
            "status": "failed",
            "error": wrapped.as_dict(),
            "error_report": str(error_path),
        }
        exit_code = 1
    if exit_code == 0:
        stale_error = reports_dir / "error_report.json"
        if stale_error.exists():
            stale_error.unlink()
    print(json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True, default=str))
    return exit_code


if __name__ == "__main__":
    sys.exit(main())

