"""命令行入口。"""

from __future__ import annotations

import argparse
import json
import sys

from .errors import MixtureError
from .inventory import validate_inventory
from .pipeline import (
    DEFAULT_BATCH,
    DEFAULT_MAX_EPOCHS,
    DEFAULT_STAGES,
    DEFAULT_STEPS,
    run_full_pipeline,
    verify_outputs,
)
from .synthesis import build_inventory, generate_synthetic_corpus


def _print(payload: dict) -> None:
    print(json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True))


def cmd_run(args: argparse.Namespace) -> int:
    summary = run_full_pipeline(
        args.output_dir,
        seed=args.seed,
        stages=args.stages,
        total_steps=args.steps,
        batch_size=args.batch_size,
        max_epochs=args.max_epochs,
    )
    _print(summary)
    return 0


def cmd_verify(args: argparse.Namespace) -> int:
    _print(verify_outputs(args.output_dir))
    return 0


def cmd_check_errors(args: argparse.Namespace) -> int:
    """以程序化坏数据演示业务错误码拒绝，且不进入训练。"""
    corpus = generate_synthetic_corpus(seed=args.seed)
    inventory = build_inventory(corpus)
    cases = {
        "domain_missing": _mutate(inventory, lambda inv: inv["sources"][0].pop("domain")),
        "target_not_normalized": {
            "inventory": inventory,
            "targets": {"terminology": 0.4, "technical": 0.4, "general": 0.4},
        },
        "zero_token_source": _mutate(
            inventory, lambda inv: inv["sources"][0].__setitem__("token_count", 0)
        ),
    }
    results = {}
    for name, payload in cases.items():
        inv = payload["inventory"] if "inventory" in payload else payload
        targets = payload.get("targets")
        try:
            validate_inventory(inv, targets)
        except MixtureError as exc:
            results[name] = exc.to_dict()
        else:
            results[name] = {"error_code": "UNEXPECTED_PASS", "message": name}
    _print(results)
    return 0


def _mutate(inventory: dict, operation) -> dict:
    import copy

    cloned = copy.deepcopy(inventory)
    operation(cloned)
    return cloned


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="domain-mixture",
        description="领域适配预训练数据配比决策与 NumPy 小模型训练流水线",
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    run_parser = subparsers.add_parser("run", help="生成数据并运行完整流水线")
    run_parser.add_argument("--output-dir", default="artifacts/run")
    run_parser.add_argument("--seed", type=int, default=20261201)
    run_parser.add_argument("--stages", type=int, default=DEFAULT_STAGES)
    run_parser.add_argument("--steps", type=int, default=DEFAULT_STEPS)
    run_parser.add_argument("--batch-size", type=int, default=DEFAULT_BATCH)
    run_parser.add_argument("--max-epochs", type=float, default=DEFAULT_MAX_EPOCHS)
    run_parser.set_defaults(func=cmd_run)

    verify_parser = subparsers.add_parser("verify", help="重跑并逐字节校验可复现性")
    verify_parser.add_argument("--output-dir", default="artifacts/run")
    verify_parser.set_defaults(func=cmd_verify)

    error_parser = subparsers.add_parser(
        "check-errors", help="演示领域缺失/目标不归一/零 token 的错误码"
    )
    error_parser.add_argument("--seed", type=int, default=20261201)
    error_parser.set_defaults(func=cmd_check_errors)
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return args.func(args)
    except MixtureError as exc:
        print(json.dumps(exc.to_dict(), ensure_ascii=False), file=sys.stderr)
        return int(exc.code[1:])


if __name__ == "__main__":
    raise SystemExit(main())
