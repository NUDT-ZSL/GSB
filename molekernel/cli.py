"""本机命令行入口。

示例：

    python -m molekernel generate --workspace ./work
    python -m molekernel run --workspace ./work --records ./work/records
    python -m molekernel query --records ./work/records --request REQ0007
    python -m molekernel inject --workspace ./work --spec injection.json
"""

from __future__ import annotations

import argparse
import hashlib
from pathlib import Path

from .generator import generate_workspace
from .injection import apply_injection_spec, copy_workspace
from .jsonio import dumps_canonical, read_json
from .pipeline import run_pipeline
from .records import RecordStore


def _print(obj) -> None:
    print(dumps_canonical(obj), end="")


def _cmd_generate(args: argparse.Namespace) -> None:
    truth = generate_workspace(args.workspace, seed=args.seed)
    _print(
        {
            "workspace": str(Path(args.workspace).resolve()),
            "seed": args.seed,
            "versions": sorted(truth["lineage"]),
            "request_count": len(truth["requests"]),
        }
    )


def _cmd_run(args: argparse.Namespace) -> None:
    result = run_pipeline(
        args.workspace,
        args.records,
        budget_bytes=args.budget_bytes,
    )
    _print(result["summary"])


def _cmd_query(args: argparse.Namespace) -> None:
    store = RecordStore(args.records)
    _print(
        store.query(
            request_id=args.request,
            version=args.version,
            since_seq=args.since_seq,
            limit=args.limit,
        )
    )


def _cmd_inject(args: argparse.Namespace) -> None:
    spec = read_json(args.spec)
    target = Path(args.target) if args.target else Path(args.workspace)
    if target != Path(args.workspace):
        copy_workspace(args.workspace, target)
    result = apply_injection_spec(target, spec)
    _print(result)


def _file_fingerprints(root: Path) -> dict[str, str]:
    fingerprints: dict[str, str] = {}
    for path in sorted(root.rglob("*")):
        if path.is_file() and "records" not in path.relative_to(root).parts:
            fingerprints[str(path.relative_to(root))] = hashlib.sha256(
                path.read_bytes()
            ).hexdigest()
    return fingerprints


def _cmd_determinism(args: argparse.Namespace) -> None:
    first = Path(args.workspace) / "__det_a"
    second = Path(args.workspace) / "__det_b"
    generate_workspace(first, seed=args.seed)
    generate_workspace(second, seed=args.seed)
    left = _file_fingerprints(first)
    right = _file_fingerprints(second)
    _print(
        {
            "seed": args.seed,
            "byte_identical": left == right,
            "file_count": len(left),
        }
    )


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="molekernel",
        description="分子模型制品完整性校验、显存核算、路由与回退内核",
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    generate = subparsers.add_parser("generate", help="生成确定性样本工作区")
    generate.add_argument("--workspace", required=True)
    generate.add_argument("--seed", type=int, default=20261206)
    generate.set_defaults(func=_cmd_generate)

    run = subparsers.add_parser("run", help="执行校验/驻留/路由完整流程")
    run.add_argument("--workspace", required=True)
    run.add_argument("--records", required=True)
    run.add_argument("--budget-bytes", type=int, default=None)
    run.set_defaults(func=_cmd_run)

    query = subparsers.add_parser("query", help="按请求/版本/序号回查路由")
    query.add_argument("--records", required=True)
    query.add_argument("--request", default=None)
    query.add_argument("--version", default=None)
    query.add_argument("--since-seq", type=int, default=None)
    query.add_argument("--limit", type=int, default=None)
    query.set_defaults(func=_cmd_query)

    inject = subparsers.add_parser("inject", help="对样本副本注入边界故障")
    inject.add_argument("--workspace", required=True)
    inject.add_argument("--spec", required=True)
    inject.add_argument("--target", default=None)
    inject.set_defaults(func=_cmd_inject)

    determinism = subparsers.add_parser(
        "determinism", help="验证同种子两次生成逐字节一致"
    )
    determinism.add_argument("--workspace", required=True)
    determinism.add_argument("--seed", type=int, default=20261206)
    determinism.set_defaults(func=_cmd_determinism)

    return parser


def main(argv: list[str] | None = None) -> None:
    parser = build_parser()
    args = parser.parse_args(argv)
    args.func(args)


if __name__ == "__main__":
    main()
