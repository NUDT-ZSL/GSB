from __future__ import annotations

import argparse
import json
import sys
import tempfile
from pathlib import Path
from typing import Any

from avsync import TOOL_VERSION
from avsync.dataset import load_dataset, effective_starts
from avsync.generator import GeneratorConfig, generate_dataset
from avsync.pipeline import (
    compare_local_to_full,
    run_full_analysis,
    run_incremental_recompute,
    write_incremental_files,
    write_result_files,
)
from avsync.snapshot import (
    assess_history,
    load_snapshot,
    make_snapshot,
    write_snapshot,
)
from avsync.util import read_json, sha256_file


def _parse_csv_floats(value: str, *, name: str) -> list[float]:
    text = value.replace(";", ",")
    if "x" in text:
        text = text.replace("x", ",")
    parts = [part.strip() for part in text.split(",") if part.strip()]
    if not parts:
        raise argparse.ArgumentTypeError(f"{name} must contain at least one value")
    try:
        return [float(part) for part in parts]
    except ValueError as exc:
        raise argparse.ArgumentTypeError(f"invalid {name}: {value}") from exc


def _parse_offset_range(value: str) -> tuple[float, float]:
    parts = [part.strip() for part in value.replace(";", ",").split(",") if part.strip()]
    if len(parts) != 2:
        raise argparse.ArgumentTypeError("offset range must be 'min_ms,max_ms'")
    try:
        low, high = float(parts[0]), float(parts[1])
    except ValueError as exc:
        raise argparse.ArgumentTypeError("offset range values must be numeric") from exc
    if low > high:
        raise argparse.ArgumentTypeError("offset range minimum must be <= maximum")
    return low, high


def _normalize_source(source: str, dataset_manifest: dict[str, Any] | None = None) -> str:
    text = source.strip()
    if text.startswith("camera:"):
        text = text.split(":", 1)[1]
    elif text.startswith("audio:"):
        text = text.split(":", 1)[1]
    if dataset_manifest is not None:
        known = {
            camera["id"] for camera in dataset_manifest.get("cameras", [])
        } | {
            track["id"] for track in dataset_manifest.get("audio_tracks", [])
        }
        if text not in known:
            raise ValueError(
                f"unknown revision source '{source}', known sources: {sorted(known)}"
            )
    return text


def _parse_revision_specs(
    specs: list[str],
    dataset_manifest: dict[str, Any],
    explicit: dict[str, float],
) -> dict[str, float]:
    revisions = dict(explicit)
    manifest_starts = {
        **{
            camera["id"]: float(camera["start_ms"])
            for camera in dataset_manifest["cameras"]
        },
        **{
            track["id"]: float(track["start_ms"])
            for track in dataset_manifest["audio_tracks"]
        },
    }
    for spec in specs:
        if "=" not in spec:
            raise ValueError(f"revision '{spec}' must be source=value_ms or source+=delta_ms")
        source, value_text = spec.split("=", 1)
        source = source.strip()
        value_text = value_text.strip()
        mode = "absolute"
        if source.endswith("+"):
            mode = "delta"
            source = source[:-1]
        elif source.endswith("-"):
            mode = "delta"
            source = source[:-1]
            value_text = "-" + value_text
        elif value_text.startswith("+"):
            mode = "delta"
            value_text = value_text[1:]
        elif value_text.startswith("-"):
            mode = "delta"
        source = _normalize_source(source, dataset_manifest)
        try:
            value = float(value_text)
        except ValueError as exc:
            raise ValueError(f"revision value for {source} is not numeric: {value_text}") from exc
        revisions[source] = (
            manifest_starts[source] + value if mode == "delta" else value
        )
    return revisions


def _write_json(path: Path, value: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(value, ensure_ascii=False, sort_keys=True, indent=2) + "\n",
        encoding="utf-8",
    )


def _remove_output_if_exists(path: Path) -> None:
    if path.exists():
        path.unlink()


def command_generate(args: argparse.Namespace) -> int:
    fps = tuple(_parse_csv_floats(args.fps, name="fps"))
    config = GeneratorConfig(
        seed=args.seed,
        cameras=args.cameras,
        segments=args.segments,
        fps=fps,
        offset_min_ms=args.offset_min_ms,
        offset_max_ms=args.offset_max_ms,
        audio_tracks=args.audio_tracks,
        sample_rate=args.sample_rate,
        segment_duration_ms=args.segment_duration_ms,
        show_start_ms=args.show_start_ms,
        pre_tail_ms=args.pre_tail_ms,
        anchors_per_segment=args.anchors_per_segment,
        anchor_spacing_ms=args.anchor_spacing_ms,
        anchor_first_ms=args.anchor_first_ms,
        bias_max_ms=args.bias_max_ms,
        discrete_camera_index=args.discrete_camera_index,
        discrete_segment_index=args.discrete_segment_index,
        discrete_amplitude_ms=args.discrete_amplitude_ms,
    )
    manifest = generate_dataset(args.out, config)
    print(f"generated: {Path(args.out).resolve()}")
    print(f"  schema: {manifest['schema_version']}  digest: {manifest['content_digest']}")
    print(
        "  cameras: "
        + ", ".join(
            f"{camera['id']}@{camera['fps']:g}fps"
            for camera in manifest["cameras"]
        )
    )
    print(
        "  audio tracks: "
        + ", ".join(
            f"{track['id']}@{track['sample_rate']}Hz"
            for track in manifest["audio_tracks"]
        )
    )
    return 0


def command_run(args: argparse.Namespace) -> int:
    data_dir = Path(args.data)
    out_dir = Path(args.out)
    dataset = load_dataset(data_dir)
    manifest_starts = {
        **{
            camera["id"]: float(camera["start_ms"])
            for camera in dataset.cameras
        },
        **{
            track["id"]: float(track["start_ms"])
            for track in dataset.tracks
        },
    }
    explicit: dict[str, float] = {}
    for value in args.camera_start:
        source, number = value.split("=", 1)
        explicit[_normalize_source(source, dataset.manifest)] = float(number)
    for value in args.audio_start:
        source, number = value.split("=", 1)
        explicit[_normalize_source(source, dataset.manifest)] = float(number)
    revisions = _parse_revision_specs(args.revision, dataset.manifest, explicit)
    if args.revision_json:
        payload = read_json(args.revision_json)
        if not isinstance(payload, dict):
            raise ValueError("revision JSON must be an object of source -> start_ms")
        if isinstance(payload.get("start_ms"), dict):
            payload = payload["start_ms"]
        elif isinstance(payload.get("revisions"), dict):
            payload = payload["revisions"]
        for source, value in payload.items():
            revisions[_normalize_source(str(source), dataset.manifest)] = float(value)
    revisions = {
        source: value
        for source, value in revisions.items()
        if abs(value - manifest_starts[source]) > 1e-12
    }

    snapshot_path = Path(args.snapshot) if args.snapshot else out_dir / "snapshot.json"
    history = load_snapshot(snapshot_path)
    assessment = assess_history(history, dataset)
    if (
        not revisions
        and history is not None
        and assessment["status"] == "manifest_clock_revision"
    ):
        revisions = {
            source: manifest_starts[source]
            for source in assessment["manifest_clock_changes"]
        }
    if not revisions:
        _remove_output_if_exists(out_dir / "local_recompute.json")
        _remove_output_if_exists(out_dir / "local_full_comparison.json")
        analysis = run_full_analysis(dataset, manifest_starts, args.tolerance_ms)
        written = write_result_files(analysis.result, out_dir)
        snapshot = make_snapshot(
            dataset, manifest_starts, args.tolerance_ms, analysis.result
        )
        write_snapshot(snapshot_path, snapshot)
        replacement_notice = None
        if history is not None and assessment["replacement_required"]:
            replacement_notice = {
                "schema": "snapshot_replacement_notice",
                "history": assessment,
                "replacement": "full",
                "version_changed": assessment["version_changed"],
                "new_snapshot": {
                    "tool_version": snapshot["tool_version"],
                    "generated_at_utc": snapshot["generated_at_utc"],
                },
            }
            _write_json(out_dir / "snapshot_replacement.json", replacement_notice)
        else:
            _remove_output_if_exists(out_dir / "snapshot_replacement.json")
        _write_json(
            out_dir / "snapshot_meta.json",
            {
                "tool_version": snapshot["tool_version"],
                "snapshot_schema_version": snapshot["snapshot_schema_version"],
                "generated_at_utc": snapshot["generated_at_utc"],
                "history_mode": (
                    "full_replacement"
                    if replacement_notice is not None
                    else "full"
                ),
                "history_status": assessment["status"],
            },
        )
        print(f"full analysis complete: {out_dir.resolve()}")
        print(
            f"  timebase max error: {analysis.result['summary']['timebase_max_truth_error_ms']} ms"
        )
        print(
            "  corrected sync: "
            f"{analysis.result['summary']['within_tolerance_count']} within tolerance, "
            f"{analysis.result['summary']['over_tolerance_count']} over tolerance"
        )
        print(f"  snapshot: {snapshot_path.resolve()}")
        print(f"  timeline: {written['timeline_exchange']}")
        if replacement_notice is not None:
            print(f"  overall replacement: {assessment['reason']}")
        return 0

    if history is None:
        baseline = run_full_analysis(dataset, manifest_starts, args.tolerance_ms)
        history = make_snapshot(
            dataset, manifest_starts, args.tolerance_ms, baseline.result
        )
        write_snapshot(snapshot_path, history)
        assessment = assess_history(history, dataset)
        assessment["status"] = "baseline_created_for_incremental"
        assessment["replacement_required"] = False
        assessment["reason"] = "未找到历史快照，已先建立基线并继续局部重算"
    elif assessment["replacement_required"]:
        _remove_output_if_exists(out_dir / "local_recompute.json")
        _remove_output_if_exists(out_dir / "local_full_comparison.json")
        # Explicit revisions are relative to the manifest baseline in this branch.
        effective = dict(manifest_starts)
        effective.update(revisions)
        analysis = run_full_analysis(dataset, effective, args.tolerance_ms)
        written = write_result_files(analysis.result, out_dir)
        snapshot = make_snapshot(
            dataset,
            effective,
            args.tolerance_ms,
            analysis.result,
            revision={
                "active": True,
                "changes": {
                    source: {
                        "old_start_ms": manifest_starts[source],
                        "new_start_ms": value,
                    }
                    for source, value in revisions.items()
                },
            },
        )
        write_snapshot(snapshot_path, snapshot)
        replacement = {
            "schema": "snapshot_replacement_notice",
            "history": assessment,
            "replacement": "full",
            "version_changed": assessment["version_changed"],
            "new_snapshot": {
                "tool_version": snapshot["tool_version"],
                "generated_at_utc": snapshot["generated_at_utc"],
            },
        }
        _write_json(out_dir / "snapshot_replacement.json", replacement)
        print(f"snapshot replacement required: {assessment['reason']}")
        print(f"  full revised analysis written to {out_dir.resolve()}")
        print(f"  new snapshot: {snapshot_path.resolve()}")
        return 0

    local = run_incremental_recompute(
        dataset, history, revisions, args.tolerance_ms
    )
    full = run_full_analysis(dataset, local["starts"], args.tolerance_ms)
    comparison = compare_local_to_full(
        dataset,
        local["result"],
        full.result,
        local["affected"]["camera_segment_pairs"],
    )
    written = write_incremental_files(local, comparison, assessment, out_dir)
    _remove_output_if_exists(out_dir / "snapshot_replacement.json")
    snapshot = make_snapshot(
        dataset,
        local["starts"],
        args.tolerance_ms,
        local["result"],
        revision={
            "active": True,
            "changes": local["result"]["incremental"]["revisions"],
        },
    )
    write_snapshot(snapshot_path, snapshot)
    _write_json(
        out_dir / "snapshot_meta.json",
        {
            "tool_version": snapshot["tool_version"],
            "snapshot_schema_version": snapshot["snapshot_schema_version"],
            "generated_at_utc": snapshot["generated_at_utc"],
            "history_mode": "incremental",
            "history_status": assessment["status"],
        },
    )
    print(f"incremental recompute complete: {out_dir.resolve()}")
    print(
        "  affected segments: "
        f"{local['result']['summary']['affected_segment_count']}, "
        "reused: "
        f"{local['result']['summary']['reused_segment_count']}, "
        "affected camera/segment pairs: "
        f"{local['result']['summary']['affected_pair_count']}"
    )
    print(f"  local vs full: {comparison['conclusion']}")
    print(
        "  corrected sync: "
        f"{local['result']['summary']['within_tolerance_count']} within tolerance, "
        f"{local['result']['summary']['over_tolerance_count']} over tolerance"
    )
    print(f"  comparison: {written['local_full_comparison']}")
    print(f"  snapshot: {snapshot_path.resolve()}")
    return 0


def _truth_check(
    manifest: dict[str, Any],
    result: dict[str, Any],
    tolerance_ms: float,
) -> dict[str, Any]:
    truth_bias = manifest["truth"]["segment_bias_ms"]
    measurement_rows = result["initial_measurements"]["measurements"]
    errors: list[dict[str, Any]] = []
    for row in measurement_rows:
        if not row.get("measurable"):
            continue
        expected = float(truth_bias[row["camera_id"]][row["segment_id"]])
        actual = float(row["bias_float_ms"])
        errors.append(
            {
                "segment_id": row["segment_id"],
                "camera_id": row["camera_id"],
                "expected_ms": expected,
                "measured_ms": actual,
                "error_ms": round(actual - expected, 6),
            }
        )
    max_error = max((abs(row["error_ms"]) for row in errors), default=0.0)
    recheck_errors = [
        abs(float(row["recheck_bias_ms"]))
        for row in result["sync_result"]["segment_camera_results"]
        if row.get("measurable") and row.get("recheck_bias_ms") is not None
    ]
    max_recheck = max(recheck_errors, default=0.0)
    mapping = result["timebase_truth_check"]
    return {
        "mapping_within_1ms": mapping["within_1ms"],
        "mapping_max_error_ms": mapping["max_error_ms"],
        "initial_measurement_max_error_vs_truth_ms": round(max_error, 6),
        "initial_measurement_within_10ms": max_error <= 10.0,
        "max_abs_recheck_error_ms": round(max_recheck, 6),
        "recheck_rounding_within_1ms": max_recheck <= 1.0 + 1e-9,
        "tolerance_ms": tolerance_ms,
        "measurable_count": len(errors),
        "over_tolerance_count": result["sync_result"]["summary"][
            "over_tolerance_count"
        ],
    }


def command_verify(args: argparse.Namespace) -> int:
    data_dir = Path(args.data)
    if not (data_dir / "manifest.json").exists():
        print(f"dataset not found: {data_dir}", file=sys.stderr)
        return 2
    dataset = load_dataset(data_dir)
    starts = effective_starts(dataset)
    baseline = run_full_analysis(dataset, starts, args.tolerance_ms)
    truth = _truth_check(dataset.manifest, baseline.result, args.tolerance_ms)
    checks: list[dict[str, Any]] = []
    checks.append(
        {
            "name": "unified_integer_timebase_within_1ms",
            "passed": truth["mapping_within_1ms"],
            "detail": truth["mapping_max_error_ms"],
        }
    )
    checks.append(
        {
            "name": "initial_bias_matches_generator_truth_within_10ms",
            "passed": truth["initial_measurement_within_10ms"],
            "detail": truth["initial_measurement_max_error_vs_truth_ms"],
        }
    )
    checks.append(
        {
            "name": "recheck_rounding_residual_within_1ms",
            "passed": truth["recheck_rounding_within_1ms"],
            "detail": truth["max_abs_recheck_error_ms"],
        }
    )

    with tempfile.TemporaryDirectory(prefix="avsync_verify_") as tempdir:
        temp_out = Path(tempdir)
        snapshot = make_snapshot(
            dataset, starts, args.tolerance_ms, baseline.result
        )
        snapshot_path = temp_out / "snapshot.json"
        write_snapshot(snapshot_path, snapshot)
        source = dataset.cameras[0]["id"]
        revisions = {source: starts[source] + 5.0}
        local = run_incremental_recompute(
            dataset, snapshot, revisions, args.tolerance_ms
        )
        full = run_full_analysis(dataset, local["starts"], args.tolerance_ms)
        comparison = compare_local_to_full(
            dataset,
            local["result"],
            full.result,
            local["affected"]["camera_segment_pairs"],
        )
        checks.append(
            {
                "name": "incremental_equals_full_field_by_field",
                "passed": comparison["all_consistent"],
                "detail": comparison["conclusion"],
            }
        )
        if args.check_determinism:
            digest_one_dir = temp_out / "gen1"
            digest_two_dir = temp_out / "gen2"
            config = GeneratorConfig(
                seed=args.seed,
                cameras=args.cameras,
                segments=args.segments,
                fps=tuple(_parse_csv_floats(args.fps, name="fps")),
                offset_min_ms=args.offset_min_ms,
                offset_max_ms=args.offset_max_ms,
                audio_tracks=args.audio_tracks,
            )
            generate_dataset(digest_one_dir, config)
            generate_dataset(digest_two_dir, config)
            paths_one = sorted(
                path.relative_to(digest_one_dir)
                for path in digest_one_dir.rglob("*")
                if path.is_file()
            )
            paths_two = sorted(
                path.relative_to(digest_two_dir)
                for path in digest_two_dir.rglob("*")
                if path.is_file()
            )
            deterministic = paths_one == paths_two and all(
                sha256_file(digest_one_dir / rel)
                == sha256_file(digest_two_dir / rel)
                for rel in paths_one
            )
            checks.append(
                {
                    "name": "fixed_seed_generator_byte_identical",
                    "passed": deterministic,
                    "detail": len(paths_one),
                }
            )

    report = {
        "schema": "acceptance_verification",
        "tool_version": TOOL_VERSION,
        "all_passed": all(check["passed"] for check in checks),
        "checks": checks,
        "truth": truth,
        "incremental_comparison": {
            "rows": len(comparison["rows"]),
            "affected_pairs": comparison["affected_pair_count"],
            "all_consistent": comparison["all_consistent"],
        },
    }
    _write_json(Path(args.out) / "verification.json", report)
    print(f"verification: {'PASS' if report['all_passed'] else 'FAIL'}")
    for check in checks:
        print(f"  [{'ok' if check['passed'] else 'xx'}] {check['name']}: {check['detail']}")
    print(f"  report: {(Path(args.out) / 'verification.json').resolve()}")
    return 0 if report["all_passed"] else 2


def _add_generate_options(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--out", default="data", help="output dataset directory")
    parser.add_argument("--seed", type=int, default=20261203)
    parser.add_argument(
        "--cameras", "--num-cameras", dest="cameras", type=int, default=3
    )
    parser.add_argument(
        "--segments", "--num-segments", dest="segments", type=int, default=4
    )
    parser.add_argument(
        "--fps", "--fps-combo", dest="fps", default="25,30,24",
        help="comma-separated frame-rate combination, e.g. 25,30,24",
    )
    parser.add_argument(
        "--offset-range-ms",
        "--offset-range",
        dest="offset_range",
        type=_parse_offset_range,
        default=(0.0, 600.0),
        help="start-time offset range in milliseconds, min,max",
    )
    parser.add_argument("--audio-tracks", type=int, default=3)
    parser.add_argument("--sample-rate", type=int, default=48000)
    parser.add_argument("--segment-duration-ms", type=int, default=3000)
    parser.add_argument("--show-start-ms", type=int, default=1000)
    parser.add_argument("--pre-tail-ms", type=int, default=1200)
    parser.add_argument("--anchors-per-segment", type=int, default=4)
    parser.add_argument("--anchor-spacing-ms", type=int, default=700)
    parser.add_argument("--anchor-first-ms", type=int, default=600)
    parser.add_argument("--bias-max-ms", type=int, default=28)
    parser.add_argument("--discrete-camera-index", type=int, default=1)
    parser.add_argument("--discrete-segment-index", type=int, default=2)
    parser.add_argument("--discrete-amplitude-ms", type=int, default=32)


def _apply_offset_range(args: argparse.Namespace) -> None:
    low, high = args.offset_range
    args.offset_min_ms = low
    args.offset_max_ms = high


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description=(
            "Deterministic multi-camera show alignment, anchor detection, "
            "millisecond timebase mapping, correction and incremental recompute."
        )
    )
    parser.add_argument("--version", action="version", version=TOOL_VERSION)
    subparsers = parser.add_subparsers(dest="command")

    generate_parser = subparsers.add_parser(
        "generate", help="generate reproducible sample dataset"
    )
    _add_generate_options(generate_parser)

    run_parser = subparsers.add_parser(
        "run", help="analyze dataset; revision flags trigger incremental recompute"
    )
    run_parser.add_argument("--data", default="data")
    run_parser.add_argument("--out", default="output")
    run_parser.add_argument("--snapshot", default=None, help="historical snapshot path")
    run_parser.add_argument("--tolerance-ms", type=float, default=20.0)
    run_parser.add_argument(
        "--revision",
        "--revise",
        action="append",
        default=[],
        help="SOURCE=VALUE_MS or SOURCE+=DELTA_MS (cam0/track0/camera:cam0/audio:track0)",
    )
    run_parser.add_argument(
        "--camera-start",
        action="append",
        default=[],
        help="camera_id=start_ms",
    )
    run_parser.add_argument(
        "--audio-start",
        action="append",
        default=[],
        help="track_id=start_ms",
    )
    run_parser.add_argument("--revision-json", default=None)

    verify_parser = subparsers.add_parser(
        "verify", help="validate truth, recheck and incremental/full consistency"
    )
    verify_parser.add_argument("--data", default="data")
    verify_parser.add_argument("--out", default="output")
    verify_parser.add_argument("--tolerance-ms", type=float, default=20.0)
    verify_parser.add_argument("--check-determinism", action="store_true")
    verify_parser.add_argument("--seed", type=int, default=20261203)
    verify_parser.add_argument("--cameras", type=int, default=3)
    verify_parser.add_argument("--segments", type=int, default=4)
    verify_parser.add_argument("--fps", default="25,30,24")
    verify_parser.add_argument(
        "--offset-range-ms",
        dest="offset_range",
        type=_parse_offset_range,
        default=(0.0, 600.0),
    )
    verify_parser.add_argument("--audio-tracks", type=int, default=3)
    return parser


def main(argv: list[str] | None = None) -> int:
    if argv is None:
        argv = sys.argv[1:]
    else:
        argv = list(argv)
    if (
        argv
        and argv[0].startswith("-")
        and argv[0] not in ("-h", "--help", "--version")
    ):
        argv.insert(0, "run")
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.command == "generate":
        _apply_offset_range(args)
        return command_generate(args)
    if args.command == "verify":
        _apply_offset_range(args)
        return command_verify(args)
    if args.command == "run":
        return command_run(args)

    # No subcommand: make the one-command path useful. Generate the default
    # dataset only when it is absent, then run a full analysis.
    if not Path("data/manifest.json").exists():
        config = GeneratorConfig()
        generate_dataset("data", config)
        print("generated default dataset: data")
    return command_run(
        argparse.Namespace(
            data="data",
            out="output",
            snapshot=None,
            tolerance_ms=20.0,
            revision=[],
            camera_start=[],
            audio_start=[],
            revision_json=None,
        )
    )


if __name__ == "__main__":
    sys.exit(main())

