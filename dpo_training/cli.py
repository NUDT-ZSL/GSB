"""Command-line interface for the DPO alignment workflow."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from .config import load_config
from .errors import BusinessError
from .pipeline import run_training


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Train a small NumPy DPO policy on paired equipment instructions."
    )
    parser.add_argument(
        "-c",
        "--config",
        default="config.json",
        help="path to the JSON configuration file (default: config.json)",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    try:
        config = load_config(args.config)
        result = run_training(config)
    except BusinessError as exc:
        print(f"ERROR {exc.render()}", file=sys.stderr)
        return exc.exit_code
    except KeyboardInterrupt:
        print("ERROR E2003: interrupted by user", file=sys.stderr)
        return 203

    summary = {
        "status": result.status,
        "report_path": str(result.report_path),
        "checkpoint_path": str(result.checkpoint_path),
        "epochs_completed": result.report["training"]["epochs_completed"],
        "holdout_accuracy_before": result.report["alignment"]["holdout_accuracy_before"],
        "holdout_accuracy_after": result.report["alignment"]["holdout_accuracy_after"],
        "alignment_insufficient": result.report["alignment"]["alignment_insufficient"],
        "reference_numerically_consistent": result.report["reference_check"][
            "numerically_consistent"
        ],
    }
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    if result.exit_code != 0:
        business_error = result.report.get("business_error") or {
            "code": "E2001",
            "exit_code": result.exit_code,
            "message": result.error_message or "training terminated",
        }
        print(
            f"ERROR {business_error['code']}: {business_error['message']}",
            file=sys.stderr,
        )
    return result.exit_code


if __name__ == "__main__":
    raise SystemExit(main())
