"""Command-line entry points for the local buoy merge workbench."""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
from pathlib import Path

from .acceptance import run_acceptance
from .errors import BusinessError
from .io_utils import load_tensors, read_json, save_tensors, write_json
from .lora import builtin_adapter_paths, load_adapter, merge_adapters
from .model_np import ModelConfig
from .paths import (
    ADAPTER_DIR,
    BASE_CONFIG,
    BASE_WEIGHTS,
    MERGED_DIR,
    ROOT,
)


def _merge(args: argparse.Namespace) -> int:
    base = load_tensors(args.base_weights)
    config = ModelConfig.from_dict(read_json(args.base_config))
    adapters = [
        load_adapter(path, base, config)
        for path in builtin_adapter_paths(args.adapter_dir)
    ]
    merged, stats = merge_adapters(base, adapters, config, budget=args.budget)
    output = Path(args.output)
    save_tensors(output, merged)
    write_json(output.with_name("merge_stats.json"), stats)
    print(
        json.dumps(
            {
                "output": str(output),
                "max_abs_base_diff": stats["max_abs_base_diff"],
                "canonical_order": stats["canonical_order"],
                "covered_modules": len(stats["coverage"]),
                "uncovered_modules": len(stats["uncovered_modules"]),
            },
            ensure_ascii=False,
            indent=2,
        )
    )
    return 0


def _acceptance(args: argparse.Namespace) -> int:
    report = run_acceptance(budget=args.budget)
    print(
        json.dumps(
            {
                "overall_pass": report["overall_pass"],
                "accuracy": report["accuracy"],
                "reload": {
                    "max_abs_diff": report["reload"]["max_abs_diff"],
                    "predictions_identical": report["reload"]["predictions_identical"],
                },
                "order_scale": report["order_scale"]["per_task"],
                "resource": report["resource"],
            },
            ensure_ascii=False,
            indent=2,
        )
    )
    return 0 if report["overall_pass"] else 1


def _validate(args: argparse.Namespace) -> int:
    base = load_tensors(args.base_weights)
    config = ModelConfig.from_dict(read_json(args.base_config))
    adapters = [
        load_adapter(path, base, config)
        for path in builtin_adapter_paths(args.adapter_dir)
    ]
    print(
        json.dumps(
            [
                {
                    "adapter_id": adapter.adapter_id,
                    "task": adapter.task,
                    "rank": adapter.rank,
                    "alpha": adapter.alpha,
                    "declared_scaling": adapter.declared_scale,
                    "target_modules": adapter.declared_targets,
                }
                for adapter in adapters
            ],
            ensure_ascii=False,
            indent=2,
        )
    )
    return 0


def _build(args: argparse.Namespace) -> int:
    command = [
        sys.executable,
        str(ROOT / "scripts" / "build_local_env.py"),
        "--root",
        str(args.root),
        "--seed",
        str(args.seed),
        "--base-epochs",
        str(args.base_epochs),
        "--adapter-epochs",
        str(args.adapter_epochs),
    ]
    return subprocess.run(command, check=False).returncode


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Buoy LoRA merge workbench")
    sub = parser.add_subparsers(dest="command", required=True)

    build = sub.add_parser("build", help="build base model, adapters and 600-sample DB")
    build.add_argument("--root", default=str(ROOT))
    build.add_argument("--seed", type=int, default=20260311)
    build.add_argument("--base-epochs", type=int, default=10)
    build.add_argument("--adapter-epochs", type=int, default=4)
    build.set_defaults(func=_build)

    merge = sub.add_parser("merge", help="merge the three adapters into one safetensors file")
    merge.add_argument("--base-weights", default=str(BASE_WEIGHTS))
    merge.add_argument("--base-config", default=str(BASE_CONFIG))
    merge.add_argument("--adapter-dir", default=str(ADAPTER_DIR))
    merge.add_argument("--output", default=str(MERGED_DIR / "merged_model.safetensors"))
    merge.add_argument("--budget", type=float, default=9.0e-4)
    merge.set_defaults(func=_merge)

    acceptance = sub.add_parser("acceptance", help="run all acceptance checks")
    acceptance.add_argument("--budget", type=float, default=9.0e-4)
    acceptance.set_defaults(func=_acceptance)

    validate = sub.add_parser("validate", help="validate adapter declarations against the base")
    validate.add_argument("--base-weights", default=str(BASE_WEIGHTS))
    validate.add_argument("--base-config", default=str(BASE_CONFIG))
    validate.add_argument("--adapter-dir", default=str(ADAPTER_DIR))
    validate.set_defaults(func=_validate)
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return int(args.func(args))
    except BusinessError as exc:
        print(json.dumps({"business_error": exc.as_dict()}, ensure_ascii=False), file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())

