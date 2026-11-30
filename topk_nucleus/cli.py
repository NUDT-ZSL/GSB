"""Command-line entry point."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys
from typing import Sequence

from .benchmark import benchmark_runtime
from .errors import OperatorError
from .inputs import load_inputs
from .pipeline import execute
from .reporting import write_json


def _benchmark_path(report_path: Path) -> Path:
    return report_path.with_name(f"{report_path.stem}.benchmark{report_path.suffix}")


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Chunked deterministic TopK + nucleus sampling kernel"
    )
    parser.add_argument("--config", required=True, help="JSON configuration file")
    parser.add_argument(
        "--data",
        default=None,
        help="JSON logits data file (overrides config.data_file)",
    )
    parser.add_argument(
        "--output",
        default="reports/report.json",
        help="reproducible execution report path",
    )
    parser.add_argument(
        "--benchmark-output",
        default=None,
        help="wall-clock benchmark path (default: <output stem>.benchmark.json)",
    )
    parser.add_argument(
        "--benchmark-repeats",
        type=int,
        default=3,
        help="wall-clock benchmark repetitions per chunk size",
    )
    parser.add_argument(
        "--no-benchmark",
        action="store_true",
        help="do not emit the separate wall-clock benchmark file",
    )
    return parser


def _emit_error(error: OperatorError, output: str | None) -> None:
    envelope = error.to_envelope()
    if output is not None:
        try:
            write_json(output, envelope)
        except OperatorError as write_error:
            sys.stderr.write(
                json.dumps(
                    {
                        "output_write_error": write_error.to_dict(),
                        "original_error": error.to_dict(),
                    },
                    ensure_ascii=False,
                    sort_keys=True,
                )
                + "\n"
            )
            return
    sys.stderr.write(
        json.dumps({"status": "error", "error": error.to_dict()}, ensure_ascii=False, sort_keys=True)
        + "\n"
    )


def main(argv: Sequence[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    output_path = Path(args.output).expanduser().resolve()
    if not args.no_benchmark and args.benchmark_repeats <= 0:
        _emit_error(
            OperatorError(
                "E_BENCHMARK_INVALID",
                "benchmark repeats must be positive",
                "--benchmark-repeats",
                repeats=args.benchmark_repeats,
            ),
            str(output_path),
        )
        return 2
    report_written = False
    try:
        config, steps = load_inputs(args.config, args.data)
        report = execute(config, steps)
        write_json(output_path, report)
        report_written = True
        if not args.no_benchmark:
            benchmark_path = (
                Path(args.benchmark_output).expanduser().resolve()
                if args.benchmark_output
                else _benchmark_path(output_path)
            )
            try:
                write_json(
                    benchmark_path,
                    benchmark_runtime(config, steps, args.benchmark_repeats),
                )
            except OperatorError as benchmark_error:
                sys.stderr.write(
                    json.dumps(
                        {
                            "status": "benchmark_error",
                            "error": benchmark_error.to_dict(),
                        },
                        ensure_ascii=False,
                        sort_keys=True,
                    )
                    + "\n"
                )
        print(
            json.dumps(
                {
                    "status": report["status"],
                    "report": str(output_path),
                    "validation_passed": report["validation"]["passed"],
                },
                ensure_ascii=False,
                sort_keys=True,
            )
        )
    except OperatorError as error:
        _emit_error(error, None if report_written else str(output_path))
        return 2
    except Exception as error:  # pragma: no cover - defensive CLI boundary
        wrapped = OperatorError(
            "E_INTERNAL",
            f"unexpected internal error: {type(error).__name__}: {error}",
            "runtime",
        )
        _emit_error(wrapped, None if report_written else str(output_path))
        return 4

    if not report["validation"]["passed"]:
        failure = {
            "status": "validation_failed",
            "error": {
                "code": "E_VALIDATION_FAILED",
                "message": "one or more reference/consistency checks failed",
                "location": "report.validation",
                "details": {
                    "failed_steps": report["validation"]["failed_steps"],
                    "failed_block_sizes": report["validation"]["failed_block_sizes"],
                },
            },
        }
        sys.stderr.write(json.dumps(failure, ensure_ascii=False, sort_keys=True) + "\n")
        return 3
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
