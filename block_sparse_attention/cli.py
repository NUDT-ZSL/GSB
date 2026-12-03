"""Command-line entry point."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys
from typing import Sequence

from .errors import BusinessError, ConfigError, E_BAD_CONFIG
from .runner import (
    invalid_result,
    run_experiment,
    write_result_json,
)


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="block-sparse-attention",
        description=(
            "Run fixed-seed block-sparse molecular attention and compare it "
            "with a dense reference."
        ),
    )
    parser.add_argument(
        "--config",
        "--config-file",
        "--config-path",
        "-c",
        dest="config",
        help="path to a JSON configuration file (or JSON list of configurations)",
    )
    parser.add_argument(
        "--output-dir",
        "--output",
        "-o",
        dest="output_dir",
        help="directory for result.json and attention artifacts",
    )
    parser.add_argument(
        "config_positional",
        nargs="?",
        help="optional positional configuration path",
    )
    parser.add_argument(
        "output_positional",
        nargs="?",
        help="optional positional output directory",
    )
    return parser


def _load_document(config_path: Path) -> object:
    try:
        return json.loads(config_path.read_text(encoding="utf-8"))
    except FileNotFoundError as exc:
        raise ConfigError(
            "config", f"configuration file not found: {config_path}"
        ) from exc
    except json.JSONDecodeError as exc:
        raise ConfigError(
            "config",
            f"configuration file is not valid JSON: {exc.msg}",
            line=exc.lineno,
            column=exc.colno,
        ) from exc


def main(argv: Sequence[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    config_name = args.config or args.config_positional
    output_name = args.output_dir or args.output_positional
    if not config_name:
        _parser().error("--config is required")
    if not output_name:
        _parser().error("--output-dir is required")

    config_path = Path(config_name)
    output_directory = Path(output_name)

    try:
        document = _load_document(config_path)
        result = run_experiment(document, output_directory)
        result_path = write_result_json(result, output_directory)
        print(str(result_path))
        return 0
    except ConfigError as exc:
        result = invalid_result(exc, config_path)
        write_result_json(result, output_directory)
        print(
            f"{exc.code} field={exc.field} {exc.message}",
            file=sys.stderr,
        )
        return 2
    except BusinessError as exc:
        result = {
            "ok": False,
            "schema_version": "1.0",
            "error": exc.as_dict(),
            "config_path": str(config_path),
        }
        write_result_json(result, output_directory)
        print(f"{exc.code} {exc.message}", file=sys.stderr)
        return 1
    except Exception as exc:  # pragma: no cover - defensive CLI boundary
        result = {
            "ok": False,
            "schema_version": "1.0",
            "error": {
                "code": "E_RUNTIME",
                "message": f"{type(exc).__name__}: {exc}",
            },
            "config_path": str(config_path),
        }
        write_result_json(result, output_directory)
        print(f"E_RUNTIME {type(exc).__name__}: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
