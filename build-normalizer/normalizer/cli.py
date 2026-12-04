"""build-normalizer 命令行入口。"""

from __future__ import annotations

import argparse
from pathlib import Path

from .aggregate import build_aggregate_view
from .config import load_rules
from .generator import SEED, write_manifests
from .io_utils import read_yaml_documents, write_yaml
from .parser import parse_all
from .reports import (
    build_compatibility,
    build_diff,
    build_normalized,
    build_overage_markers,
)

PROJECT_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_RULES = PROJECT_ROOT / "config" / "rules.yaml"
DEFAULT_MANIFESTS = PROJECT_ROOT / "data" / "workloads.yaml"
DEFAULT_OUTPUT = PROJECT_ROOT / "output"


def _cmd_generate(args: argparse.Namespace) -> None:
    workloads = write_manifests(args.manifests, seed=args.seed)
    print(f"generated {len(workloads)} workloads -> {args.manifests}")


def _cmd_run(args: argparse.Namespace) -> None:
    rules = load_rules(args.rules)
    manifests = read_yaml_documents(args.manifests)
    normalized, errors = parse_all(manifests, rules)

    output_dir = Path(args.output)
    write_yaml(
        output_dir / "normalized_requests.yaml",
        {"workload_count": len(normalized), "workloads": build_normalized(normalized)},
    )
    write_yaml(
        output_dir / "overage_markers.yaml",
        {"marker_count": len(build_overage_markers(normalized)),
         "markers": build_overage_markers(normalized)},
    )
    write_yaml(
        output_dir / "diff_report.yaml",
        {"entry_count": len(build_diff(normalized)), "diffs": build_diff(normalized)},
    )
    write_yaml(
        output_dir / "compatibility_report.yaml",
        build_compatibility(normalized, errors),
    )
    write_yaml(
        output_dir / "parse_errors.yaml",
        {"error_count": len(errors), "errors": [error.as_dict() for error in errors]},
    )

    view, ledger = build_aggregate_view(
        normalized, output_dir / "aggregate_state.json"
    )
    write_yaml(output_dir / "aggregate_view.yaml", view)
    write_yaml(output_dir / "aggregate_ledger.yaml", ledger)

    print(
        f"parsed {len(manifests)} manifests: {len(normalized)} normalized, "
        f"{len(errors)} business errors -> {output_dir}"
    )


def _cmd_aggregate(args: argparse.Namespace) -> None:
    rules = load_rules(args.rules)
    manifests = read_yaml_documents(args.manifests)
    normalized, _ = parse_all(manifests, rules)
    view, ledger = build_aggregate_view(
        normalized, Path(args.output) / "aggregate_state.json"
    )
    write_yaml(Path(args.output) / "aggregate_view.yaml", view)
    write_yaml(Path(args.output) / "aggregate_ledger.yaml", ledger)
    print(
        "aggregate view: recomputed "
        f"{ledger['summary']['recomputed_count']}, "
        f"reused {ledger['summary']['reused_count']}"
    )


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m normalizer.cli",
        description="多版本工作负载资源请求确定性整形工具",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    generate = sub.add_parser("generate", help="生成固定种子的多版本工作负载清单")
    generate.add_argument("--manifests", default=str(DEFAULT_MANIFESTS))
    generate.add_argument("--seed", type=int, default=SEED)
    generate.set_defaults(func=_cmd_generate)

    run = sub.add_parser("run", help="整形并输出全部报告与聚合视图")
    run.add_argument("--manifests", default=str(DEFAULT_MANIFESTS))
    run.add_argument("--rules", default=str(DEFAULT_RULES))
    run.add_argument("--output", default=str(DEFAULT_OUTPUT))
    run.set_defaults(func=_cmd_run)

    aggregate = sub.add_parser("aggregate", help="仅（重）计算增量聚合视图")
    aggregate.add_argument("--manifests", default=str(DEFAULT_MANIFESTS))
    aggregate.add_argument("--rules", default=str(DEFAULT_RULES))
    aggregate.add_argument("--output", default=str(DEFAULT_OUTPUT))
    aggregate.set_defaults(func=_cmd_aggregate)
    return parser


def main(argv: list[str] | None = None) -> None:
    parser = build_parser()
    args = parser.parse_args(argv)
    args.func(args)


if __name__ == "__main__":
    main()
