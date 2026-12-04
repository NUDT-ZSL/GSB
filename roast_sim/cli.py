"""Command-line interface."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

from .config import BusinessError, ConfigValidationError, load_config
from .engine import simulate
from .generator import DEFAULT_SEED, write_sample
from .render import render_diagnostics, render_replay
from .replay import local_replay
from .verify import verify_sample


def _read_json(path: str) -> Any:
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except OSError as exc:
        raise ConfigValidationError(
            [
                BusinessError(
                    code="FILE_READ_ERROR",
                    message=str(exc),
                    field_path=path,
                )
            ]
        ) from exc
    except json.JSONDecodeError as exc:
        raise ConfigValidationError(
            [
                BusinessError(
                    code="JSON_INVALID",
                    message=exc.msg,
                    field_path=f"{path}:{exc.lineno}:{exc.colno}",
                )
            ]
        ) from exc


def _print_json(payload: Any) -> None:
    print(json.dumps(payload, ensure_ascii=False, indent=2))


def _write_output(payload: Any, output: str | None) -> None:
    text = json.dumps(payload, ensure_ascii=False, indent=2) + "\n"
    if output:
        Path(output).write_text(text, encoding="utf-8")
        print(f"已写入 {output}")
    else:
        print(text, end="")


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="roast_sim",
        description="确定性咖啡烘焙卡牌推演内核",
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    generate_parser = subparsers.add_parser("generate", help="生成固定种子样本")
    generate_parser.add_argument("--seed", type=int, default=DEFAULT_SEED)
    generate_parser.add_argument("--out", default="samples/fixed")
    generate_parser.add_argument("--output", help="可选 JSON 结果输出路径")

    validate_parser = subparsers.add_parser("validate", help="校验配置")
    validate_parser.add_argument("--config", required=True)
    validate_parser.add_argument("--output")

    run_parser = subparsers.add_parser("run", help="执行全量推演并输出 JSON")
    run_parser.add_argument("--config", required=True)
    run_parser.add_argument("--output")

    diagnose_parser = subparsers.add_parser("diagnose", help="输出逐轮人读诊断")
    diagnose_parser.add_argument("--config", required=True)
    diagnose_parser.add_argument("--output")

    replay_parser = subparsers.add_parser("replay", help="修订后局部重推")
    replay_parser.add_argument("--config", required=True)
    replay_parser.add_argument("--revision", required=True)
    replay_parser.add_argument("--from-round", type=int)
    replay_parser.add_argument("--output")

    verify_parser = subparsers.add_parser("verify", help="用生成器真值核对")
    verify_parser.add_argument("--config", required=True)
    verify_parser.add_argument("--truth", required=True)
    verify_parser.add_argument("--revision")
    verify_parser.add_argument("--output")
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = _build_parser()
    args = parser.parse_args(argv)
    try:
        if args.command == "generate":
            paths = write_sample(args.out, args.seed)
            payload = {
                "ok": True,
                "seed": args.seed,
                "config": str(paths["config"]),
                "truth": str(paths["truth"]),
                "revision": str(paths["revision"]),
            }
            _write_output(payload, args.output)
            return 0

        if args.command == "validate":
            config = load_config(args.config)
            payload = {
                "ok": True,
                "card_count": len(config.cards),
                "max_rounds": config.recipe.max_rounds,
                "stage_count": len(config.stages),
            }
            if args.output:
                _write_output(payload, args.output)
            else:
                _print_json(payload)
            return 0

        if args.command == "run":
            config = load_config(args.config)
            payload = simulate(config).to_dict()
            _write_output(payload, args.output)
            return 0

        if args.command == "diagnose":
            config = load_config(args.config)
            text = render_diagnostics(simulate(config).to_dict())
            if args.output:
                Path(args.output).write_text(text + "\n", encoding="utf-8")
                print(f"已写入 {args.output}")
            else:
                print(text)
            return 0

        if args.command == "replay":
            config = load_config(args.config)
            revision = _read_json(args.revision)
            result = local_replay(
                config,
                revision,
                from_round=args.from_round,
            )
            _write_output(result.to_dict(), args.output)
            return 0

        if args.command == "verify":
            config = load_config(args.config)
            truth = _read_json(args.truth)
            revision = _read_json(args.revision) if args.revision else None
            payload = verify_sample(
                config,
                truth,
                revision=revision,
            )
            _write_output(payload, args.output)
            return 0 if payload["ok"] else 1

        parser.error("unknown command")
    except ConfigValidationError as exc:
        print(
            json.dumps(exc.to_dict(), ensure_ascii=False, indent=2),
            file=sys.stderr,
        )
        return 2
    except KeyError as exc:
        print(
            json.dumps(
                {
                    "ok": False,
                    "error": {
                        "code": "REPLAY_SNAPSHOT_MISSING",
                        "message": str(exc),
                    },
                },
                ensure_ascii=False,
                indent=2,
            ),
            file=sys.stderr,
        )
        return 2
    return 0
