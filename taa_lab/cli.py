"""Command-line entry points."""

from __future__ import annotations

import argparse
import json
import sys
import tempfile
from pathlib import Path
from typing import Any

from .config import default_config, load_config
from .errors import TaaError
from .generator import generate_scene
from .incremental import run_incremental
from .pipeline import write_json
from .runner import run_scene
from .scene import load_scene
from .verify import verify_run


def _print(message: str) -> None:
    print(message, flush=True)


def _write_error(path: Path | None, error: TaaError) -> None:
    if path is None:
        return
    try:
        path.mkdir(parents=True, exist_ok=True)
        write_json(path / "error_report.json", error.to_dict())
    except OSError:
        pass


def _read_json(path: str | Path) -> dict[str, Any]:
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except FileNotFoundError as exc:
        raise TaaError("E_CONFIG", "JSON file does not exist", path=str(path)) from exc
    except json.JSONDecodeError as exc:
        raise TaaError(
            "E_CONFIG",
            f"JSON is invalid: {exc.msg}",
            path=str(path),
            details={"line": exc.lineno, "column": exc.colno},
        ) from exc
    if not isinstance(data, dict):
        raise TaaError("E_CONFIG", "JSON root must be an object", path=str(path))
    return data


def _cmd_generate(args: argparse.Namespace) -> int:
    config = load_config(args.config) if args.config else default_config()
    generate_scene(config, args.out, overwrite=not args.no_overwrite)
    _print(f"generated scene: {Path(args.out).resolve()}")
    return 0


def _cmd_run(args: argparse.Namespace) -> int:
    manifest = run_scene(
        args.scene,
        args.out,
        resume=not args.no_resume,
        progress=None if args.quiet else _print,
    )
    report = verify_run(args.scene, args.out)
    quality = json.loads((Path(args.out) / "quality_report.json").read_text(encoding="utf-8"))
    _print(
        f"run complete: {manifest['frame_count']} frames, "
        f"quality_pass={quality['aggregate']['pass']}, "
        f"verification_pass={report['summary']['pass']}"
    )
    if not report["summary"]["pass"]:
        return 1
    if args.strict_quality and not quality["aggregate"]["pass"]:
        return 3
    return 0


def _cmd_verify(args: argparse.Namespace) -> int:
    report = verify_run(args.scene, args.run)
    summary = report["summary"]
    _print(
        f"verification pass={summary['pass']} "
        f"motion_error={summary['max_motion_error_vs_independent_reprojection_px']:.3g}px "
        f"validity_mismatch={summary['validity_mismatch_pixels']} "
        f"fast_iou={summary['mean_fast_motion_iou']:.4f}"
    )
    return 0 if summary["pass"] else 1


def _cmd_incremental(args: argparse.Namespace) -> int:
    change = _read_json(args.change) if args.change else None
    patched_config = _read_json(args.patched_config) if args.patched_config else None
    report = run_incremental(
        args.scene,
        args.run,
        change,
        args.out,
        patched_config=patched_config,
        progress=None if args.quiet else _print,
    )
    _print(
        f"incremental pass={report['pass']} "
        f"recomputed={report['recomputed_frame_count']} "
        f"reused={report['reused_frame_count']} "
        f"pixel_exact={report['pixel_comparison']['all_frames_pixel_exact']}"
    )
    return 0 if report["pass"] else 1


def _cmd_validate(args: argparse.Namespace) -> int:
    scene = load_scene(args.scene, validate_all=True)
    _print(f"scene valid: {scene.frame_count} frames, signature={scene.signature}")
    return 0


def _cmd_selftest(args: argparse.Namespace) -> int:
    config = default_config()
    config.update({"width": 48, "height": 32, "frame_count": 6, "supersample": 2})
    config["camera"]["path"] = config["camera"]["path"][:6]
    config["showcase"]["open"] = config["showcase"]["open"][:6]
    config["showcase"]["slide_x"] = config["showcase"]["slide_x"][:6]
    config["lighting"] = config["lighting"][:6]
    config["taa"]["history_reset_span"] = 4
    with tempfile.TemporaryDirectory(prefix="taa-lab-selftest-") as temporary:
        root = Path(temporary)
        generate_scene(config, root / "scene")
        run_scene(root / "scene", root / "full", progress=_print)
        verification = verify_run(root / "scene", root / "full")
        change = {
            "camera_path": {"2": {"eye": [0.22, 0.12, 3.4], "target": [0.12, 0.0, -0.2]}},
            "showcase": {"2": {"open": 0.20, "slide_x": 0.02}},
        }
        incremental = run_incremental(
            root / "scene",
            root / "full",
            change,
            root / "incremental",
            progress=_print,
        )
        passed = verification["summary"]["pass"] and incremental["pass"]
        _print(
            f"selftest pass={passed} verification={verification['summary']['pass']} "
            f"incremental_exact={incremental['pixel_comparison']['all_frames_pixel_exact']}"
        )
        return 0 if passed else 1


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="taa-lab",
        description="Deterministic museum-scene temporal anti-aliasing laboratory",
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    generate = subparsers.add_parser("generate", help="generate deterministic museum frames")
    generate.add_argument("--config", help="JSON configuration; defaults are used when omitted")
    generate.add_argument("--out", required=True, help="scene project directory")
    generate.add_argument("--no-overwrite", action="store_true")
    generate.set_defaults(handler=_cmd_generate, error_out=lambda args: Path(args.out))

    run = subparsers.add_parser("run", help="process all frames and write quality reports")
    run.add_argument("--scene", required=True)
    run.add_argument("--out", required=True)
    run.add_argument("--no-resume", action="store_true", help="discard an existing snapshot and restart")
    run.add_argument("--strict-quality", action="store_true", help="exit 3 when a quality threshold fails")
    run.add_argument("--quiet", action="store_true")
    run.set_defaults(handler=_cmd_run, error_out=lambda args: Path(args.out))

    verify = subparsers.add_parser("verify", help="independently verify motion, masks and metrics")
    verify.add_argument("--scene", required=True)
    verify.add_argument("--run", required=True)
    verify.set_defaults(handler=_cmd_verify, error_out=lambda args: Path(args.run))

    incremental = subparsers.add_parser(
        "incremental",
        help="recompute only the changed frame interval and compare with a full recompute",
    )
    incremental.add_argument("--scene", required=True)
    incremental.add_argument("--run", required=True, help="completed baseline run")
    change_group = incremental.add_mutually_exclusive_group(required=True)
    change_group.add_argument("--change", help="local camera/showcase change JSON")
    change_group.add_argument(
        "--patched-config",
        help="partial replacement config, deep-merged over the baseline scene config",
    )
    incremental.add_argument("--out", required=True)
    incremental.add_argument("--quiet", action="store_true")
    incremental.set_defaults(handler=_cmd_incremental, error_out=lambda args: Path(args.out))

    validate = subparsers.add_parser("validate", help="load and validate every scene frame")
    validate.add_argument("--scene", required=True)
    validate.set_defaults(handler=_cmd_validate, error_out=lambda args: None)

    selftest = subparsers.add_parser("selftest", help="run a small end-to-end acceptance test")
    selftest.set_defaults(handler=_cmd_selftest, error_out=lambda args: None)
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return int(args.handler(args))
    except TaaError as error:
        output = args.error_out(args) if hasattr(args, "error_out") else None
        _write_error(output, error)
        print(
            json.dumps({"error": error.to_dict()}, indent=2, ensure_ascii=False),
            file=sys.stderr,
        )
        return 2
    except FileNotFoundError as error:
        output = args.error_out(args) if hasattr(args, "error_out") else None
        _write_error(
            output,
            TaaError("E_METADATA", f"required file is missing: {error}", path=str(error.filename or "")),
        )
        print(json.dumps({"error": {"code": "E_METADATA", "message": str(error)}}, indent=2), file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())

