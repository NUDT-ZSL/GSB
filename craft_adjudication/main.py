"""Command line entry: offline pipeline run or FastAPI loopback service."""

from __future__ import annotations

import argparse
import logging
from pathlib import Path

import uvicorn

from .generator import DEFAULT_SEED
from .pipeline import Pipeline, dump_json


def _configure_logging(log_dir: Path) -> logging.Logger:
    log_dir.mkdir(parents=True, exist_ok=True)
    logger = logging.getLogger("craft_adjudication")
    logger.setLevel(logging.INFO)
    if not logger.handlers:
        handler = logging.FileHandler(log_dir / "service.log", encoding="utf-8")
        handler.setFormatter(
            logging.Formatter("%(asctime)s %(levelname)s %(name)s %(message)s")
        )
        logger.addHandler(handler)
    return logger


def run_offline(base_dir: Path, seed: int, misuse_threshold: int) -> None:
    logger = _configure_logging(base_dir / "logs")
    pipeline = Pipeline(base_dir)
    logger.info("offline run start seed=%s", seed)
    summary = pipeline.run_all(seed, misuse_threshold)
    dump_json(base_dir / "data" / "run_summary.json", summary)
    logger.info("offline run complete summary=%s", summary)
    print("离线裁决完成，落盘目录：", base_dir / "data")
    for key, value in summary.items():
        print(f"- {key}: {value}")


def serve(base_dir: Path, host: str, port: int, seed: int) -> None:
    logger = _configure_logging(base_dir / "logs")
    logger.info("uvicorn start host=%s port=%s seed=%s", host, port, seed)
    uvicorn.run(
        "craft_adjudication.api:app",
        host=host,
        port=port,
        log_level="info",
    )


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="工艺候选偏好裁决工程")
    sub = parser.add_subparsers(dest="command", required=True)

    run_parser = sub.add_parser("run", help="离线生成样本并完成裁决落盘")
    run_parser.add_argument("--seed", type=int, default=DEFAULT_SEED)
    run_parser.add_argument("--misuse-threshold", type=int, default=0)
    run_parser.add_argument(
        "--base-dir",
        type=Path,
        default=Path(__file__).resolve().parent,
    )

    serve_parser = sub.add_parser("serve", help="在回环端口启动 FastAPI 服务")
    serve_parser.add_argument("--host", default="127.0.0.1")
    serve_parser.add_argument("--port", type=int, default=8107)
    serve_parser.add_argument("--seed", type=int, default=DEFAULT_SEED)
    serve_parser.add_argument(
        "--base-dir",
        type=Path,
        default=Path(__file__).resolve().parent,
    )
    return parser


def main() -> None:
    args = build_parser().parse_args()
    if args.command == "run":
        run_offline(args.base_dir, args.seed, args.misuse_threshold)
    else:
        serve(args.base_dir, args.host, args.port, args.seed)


if __name__ == "__main__":
    main()
