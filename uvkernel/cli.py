"""Command line entry: ``python run_pipeline.py`` or ``python -m uvkernel``."""

from __future__ import annotations

import argparse
import json
import sys
from typing import Any

from .config import default_params, deep_merge, load_params_file, resolve_params
from .errors import PipelineError
from .pipeline import run_pipeline


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="uvkernel",
        description="Local underwater training-video analysis kernel "
                    "(generation -> optical flow -> 3-layer segmentation "
                    "-> trajectories -> gesture timeline -> quality report).")
    parser.add_argument("--config", "-c",
                        help="JSON parameter dictionary file (merged over defaults)")
    parser.add_argument("--params-json",
                        help="Inline JSON parameter dictionary")
    parser.add_argument("--seed", type=int, default=None)
    parser.add_argument("--width", type=int, default=None)
    parser.add_argument("--height", type=int, default=None)
    parser.add_argument("--num-frames", type=int, default=None)
    parser.add_argument("--output-dir", "-o", default=None,
                        help="Result directory (default results/uv_run)")
    parser.add_argument("--aepe-threshold", type=float, default=None)
    parser.add_argument("--agreement-threshold", type=float, default=None)
    parser.add_argument("--input-frames", default=None,
                        help="Optional external frame .npy/.npz/directory for "
                             "the size preflight")
    parser.add_argument("--no-png", action="store_true",
                        help="Do not write per-frame PNG sequence")
    parser.add_argument("--quiet", action="store_true",
                        help="Reduce stage logging")
    parser.add_argument("--strict-config", action="store_true",
                        help="Treat --config/--params-json as the complete "
                             "parameter dictionary (do not merge defaults); "
                             "missing camera params then raise E_CAMERA_PARAMS_MISSING")
    return parser


def overrides_from_args(argv: list[str] | None
                        ) -> tuple[dict[str, Any], str | None, bool]:
    args = build_parser().parse_args(argv)
    overrides: dict[str, Any] = {}
    if args.config:
        overrides = deep_merge(overrides, load_params_file(args.config))
    if args.params_json:
        overrides = deep_merge(overrides, json.loads(args.params_json))
    if args.seed is not None:
        overrides["seed"] = args.seed
    if args.width is not None:
        overrides["width"] = args.width
    if args.height is not None:
        overrides["height"] = args.height
    if args.num_frames is not None:
        overrides["num_frames"] = args.num_frames
    if args.aepe_threshold is not None or args.agreement_threshold is not None:
        thr = dict(overrides.get("thresholds", {}))
        if args.aepe_threshold is not None:
            thr["aepe_max"] = args.aepe_threshold
        if args.agreement_threshold is not None:
            thr["layer_agreement_min"] = args.agreement_threshold
        overrides["thresholds"] = thr
    if args.input_frames is not None:
        overrides["input_frames"] = args.input_frames
    if args.no_png:
        overrides.setdefault("output", {})["write_png_frames"] = False
    if args.quiet:
        overrides.setdefault("output", {})["quiet"] = True
    return overrides, args.output_dir, bool(args.strict_config)


def main(argv: list[str] | None = None) -> int:
    try:
        overrides, output_dir, strict = overrides_from_args(argv)
        from .config import validate_params
        # Validate early so business errors use the E_ code path even before
        # any stage runs. In strict mode the supplied dictionary is complete.
        params = dict(overrides) if strict else resolve_params(overrides)
        validate_params(params)
        result = run_pipeline(overrides, output_dir=output_dir,
                              log=(lambda *_: None) if params.get("output", {}).get(
                                  "quiet") else print,
                              strict=strict)
    except PipelineError as exc:
        print(f"{exc.code}: {exc.message}", file=sys.stderr)
        return exc.exit_code
    except json.JSONDecodeError as exc:
        print(f"E_CONFIG_INVALID: 参数 JSON 解析失败: {exc}", file=sys.stderr)
        return 2
    except Exception as exc:  # noqa: BLE001 - top-level CLI guard
        import traceback
        traceback.print_exc()
        print(f"E_INTERNAL: 管线运行失败: {type(exc).__name__}: {exc}",
              file=sys.stderr)
        return 1

    summary = {
        "status": "ok",
        "result_dir": result["output_dir"],
        "video_id": result["video_id"],
        "mean_aepe": result["quality_summary"]["mean_aepe"],
        "mean_layer_agreement": result["quality_summary"]["mean_layer_agreement"],
        "over_threshold_count": result["quality_summary"]["over_threshold_count"],
        "readback_consistent": result["readback"]["consistent"],
        "acceptance_passed": result["acceptance"]["passed"],
    }
    print("PIPELINE_RESULT " + json.dumps(summary, ensure_ascii=False,
                                          sort_keys=True))
    print(f"RESULT_DIR={result['output_dir']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
