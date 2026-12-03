"""Command-line entry point."""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from .errors import BusinessError
from .runner import _json_default, run_pipeline


_PROJECT_ROOT = Path(__file__).resolve().parent.parent
_DEFAULT_CONFIG = str(_PROJECT_ROOT / "configs" / "sample_pipeline.json")


def _parse_sizes(value: str | None) -> list[int] | None:
    if value is None:
        return None
    result = []
    for token in value.split(","):
        token = token.strip()
        if not token:
            continue
        try:
            result.append(int(token))
        except ValueError as exc:
            raise BusinessError(
                code="E_INVALID_BLOCK_SIZE",
                message=f"invalid comparison block size {token!r}",
                field="comparison_block_sizes",
            ) from exc
    return result


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description=(
            "Run a deterministic fused LayerNorm + online Softmax audit for "
            "wastewater assay matrices."
        )
    )
    parser.add_argument(
        "--config",
        default=_DEFAULT_CONFIG,
        help="sample/generator configuration JSON",
    )
    parser.add_argument(
        "--case",
        action="append",
        default=None,
        help="case name to run; repeat for multiple cases (default: all)",
    )
    parser.add_argument(
        "--block-size",
        type=int,
        default=None,
        help="primary feature-block size (default: config run.default_block_size)",
    )
    parser.add_argument(
        "--precision",
        default="all",
        help="fp32, fp16, bf16, or all (default: all)",
    )
    parser.add_argument(
        "--block-sizes",
        default=None,
        help="comma-separated comparison block sizes (default: config)",
    )
    parser.add_argument(
        "--output-dir",
        default="outputs/latest",
        help="directory for NPZ/JSON/CSV artifacts",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        comparison_sizes = _parse_sizes(args.block_sizes)
        summary = run_pipeline(
            config_path=args.config,
            output_dir=args.output_dir,
            selected_cases=args.case,
            block_size=args.block_size,
            precision=args.precision,
            comparison_block_sizes=comparison_sizes,
        )
    except BusinessError as exc:
        output_path = Path(args.output_dir)
        payload = {"ok": False, "error": exc.to_dict()}
        try:
            output_path.mkdir(parents=True, exist_ok=True)
            with (output_path / "error.json").open("w", encoding="utf-8") as handle:
                json.dump(payload, handle, indent=2, ensure_ascii=False, default=_json_default)
        except OSError:
            pass
        print(json.dumps(payload, ensure_ascii=False, default=_json_default))
        return 2

    compact = {
        "ok": True,
        "output_dir": str(Path(args.output_dir)),
        "primary_block_size": summary["primary_block_size"],
        "precisions": summary["requested_precisions"],
        "cases": summary["cases"],
        "recommendation": summary["recommendation"],
        "block_size_invariance": summary["block_size_invariance"],
        "artifacts": summary["artifacts"],
    }
    print(json.dumps(compact, indent=2, ensure_ascii=False, default=_json_default))
    return 0
