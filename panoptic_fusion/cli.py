"""Command-line entry point."""

from __future__ import annotations

from collections import Counter
import copy
import json
import os
from pathlib import Path
import sys
from typing import Any, Iterable

import numpy as np

from .categories import load_category_space
from .errors import BusinessError
from .fusion import (
    CATEGORY_SHIFT,
    INSTANCE_MASK,
    decode_panoptic,
    decode_panoptic_names,
    fuse_frame,
)
from .io import load_frame_input, load_manifest
from .output import (
    prepare_output_directory,
    save_frame_artifacts,
    write_json,
    write_jsonl,
)
from .reference import verify_output
from .tracking import Tracker


def _add_common_processing_args(parser: Any) -> None:
    parser.add_argument("--manifest", required=True, help="frame list JSON")
    parser.add_argument("--categories", required=True, help="category inventory JSON")
    parser.add_argument("--output", required=True, help="output directory")
    parser.add_argument(
        "--confidence-threshold",
        "--min-instance-confidence",
        type=float,
        default=0.5,
        help="fallback to semantic label below this fused confidence (default: 0.5)",
    )
    parser.add_argument(
        "--association-overlap-threshold",
        type=float,
        default=0.1,
        help="minimum cross-frame containment overlap for the same track (default: 0.1)",
    )


def _parser() -> Any:
    import argparse

    parser = argparse.ArgumentParser(
        prog="panoptic-fusion",
        description=(
            "Fuse instance masks/scores with semantic probabilities into a "
            "deterministic, traceable panoptic annotation."
        ),
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    build = subparsers.add_parser("build", help="build panoptic outputs")
    _add_common_processing_args(build)
    build.add_argument(
        "--overwrite",
        action="store_true",
        help="clear an existing output directory before writing",
    )
    build.add_argument(
        "--verify-reference",
        "--reference-check",
        action="store_true",
        dest="verify_reference",
        help="verify every processed frame with the independent reference",
    )

    verify = subparsers.add_parser(
        "verify", help="verify an existing output with the independent reference"
    )
    _add_common_processing_args(verify)
    verify.add_argument(
        "--report",
        help="optional path for a machine-readable verification report",
    )

    decode = subparsers.add_parser(
        "decode", help="decode a panoptic label NPY into category/instance NPZ"
    )
    decode.add_argument("--label", required=True, help="panoptic label .npy")
    decode.add_argument("--categories", required=True, help="category inventory JSON")
    decode.add_argument("--output", required=True, help="output .npz path")
    return parser


class _StreamingJsonl:
    def __init__(self, final_path: Path) -> None:
        self.final_path = final_path
        self.tmp_path = final_path.with_name(final_path.name + ".tmp")
        self.handle: Any = None
        self.count = 0

    def __enter__(self) -> "_StreamingJsonl":
        self.final_path.parent.mkdir(parents=True, exist_ok=True)
        self.handle = self.tmp_path.open("w", encoding="utf-8", newline="\n")
        return self

    def write(self, records: Iterable[dict[str, Any]]) -> None:
        for record in records:
            self.handle.write(
                json.dumps(
                    record,
                    ensure_ascii=False,
                    separators=(",", ":"),
                    sort_keys=False,
                )
            )
            self.handle.write("\n")
            self.count += 1

    def __exit__(self, exc_type: Any, exc: Any, traceback: Any) -> None:
        self.handle.close()
        if exc_type is None:
            os.replace(self.tmp_path, self.final_path)
        else:
            try:
                self.tmp_path.unlink()
            except FileNotFoundError:
                pass


def _print_business_error(error: BusinessError) -> None:
    print(error.stderr_line(), file=sys.stderr)


def _fatal(code: str, message: str, source: str = "cli") -> int:
    print(f"{code} source={source} {message}", file=sys.stderr)
    return 2


def _validate_options(
    confidence_threshold: float,
    association_overlap_threshold: float,
) -> str | None:
    if not 0.0 <= confidence_threshold <= 1.0:
        return "confidence threshold must be in [0, 1]"
    if not 0.0 <= association_overlap_threshold <= 1.0:
        return "association overlap threshold must be in [0, 1]"
    return None


def _build(args: Any) -> int:
    option_error = _validate_options(
        args.confidence_threshold, args.association_overlap_threshold
    )
    if option_error is not None:
        return _fatal("PF-001", option_error, "options")
    try:
        space = load_category_space(args.categories)
        frames = load_manifest(args.manifest)
    except BusinessError as error:
        _print_business_error(error)
        return 2
    if not frames:
        return _fatal("PF-001", "manifest contains no frames", "manifest")

    output_dir = Path(args.output)
    try:
        prepare_output_directory(output_dir, args.overwrite)
    except FileExistsError as exc:
        return _fatal("PF-006", str(exc), "output")
    except (OSError, ValueError) as exc:
        return _fatal("PF-001", f"cannot prepare output directory: {exc}", "output")

    write_json(output_dir / "category_space.json", space.as_dict())

    tracker = Tracker(args.association_overlap_threshold)
    processed_frame_stats: list[dict[str, Any]] = []
    mapping_frames: dict[str, dict[str, Any]] = {}
    all_mapping_records: list[dict[str, Any]] = []
    errors: list[dict[str, Any]] = []
    mapping_failures: list[dict[str, Any]] = []
    skipped_frames = 0

    conflicts_path = output_dir / "conflicts.jsonl"
    errors_path = output_dir / "errors.jsonl"
    failures_path = output_dir / "mapping_failures.jsonl"

    with _StreamingJsonl(conflicts_path) as conflict_writer, _StreamingJsonl(
        errors_path
    ) as error_writer, _StreamingJsonl(failures_path) as failure_writer:
        for spec in frames:
            try:
                frame = load_frame_input(spec, space)
                trial_tracker = copy.deepcopy(tracker)
                association = trial_tracker.associate(frame)
                result = fuse_frame(
                    frame,
                    space,
                    association,
                    args.confidence_threshold,
                )
                artifacts = save_frame_artifacts(
                    output_dir, frame, result, space
                )
                result.stats["artifacts"] = artifacts

                tracker = trial_tracker
                processed_frame_stats.append(result.stats)
                mapping_frames[spec.frame_id] = {
                    "frame_id": spec.frame_id,
                    "frame_index": spec.index,
                    "sequence_id": spec.sequence_id,
                    "width": frame.width,
                    "height": frame.height,
                    "instances": result.instance_records,
                }
                all_mapping_records.extend(result.instance_records)
                conflict_writer.write(result.conflicts)
            except BusinessError as error:
                skipped_frames += 1
                error_record = error.as_dict()
                errors.append(error_record)
                error_writer.write([error_record])
                if error.code == "PF-002":
                    failure_record = {
                        "frame_id": spec.frame_id,
                        "frame_index": spec.index,
                        "sequence_id": spec.sequence_id,
                        "source": error.source,
                        "code": error.code,
                        "reason": error.message,
                        "details": error.details,
                    }
                    mapping_failures.append(failure_record)
                    failure_writer.write([failure_record])
                _print_business_error(error)
            except (OSError, ValueError) as error:
                skipped_frames += 1
                business_error = BusinessError(
                    "PF-001",
                    f"failed while writing or computing frame: {error}",
                    source="output",
                    frame_id=spec.frame_id,
                )
                error_record = business_error.as_dict()
                errors.append(error_record)
                error_writer.write([error_record])
                _print_business_error(business_error)

    processed_count = len(processed_frame_stats)
    conflict_total = sum(
        item["conflict_pixels"] for item in processed_frame_stats
    )
    uncountable_total = sum(
        item["uncountable_pixels"] for item in processed_frame_stats
    )
    pixel_total = sum(item["pixel_count"] for item in processed_frame_stats)
    basis_total: Counter[str] = Counter()
    for item in processed_frame_stats:
        basis_total.update(item["conflict_basis_counts"])
    tracking_breaks = sum(
        item["tracking"]["track_breaks"] for item in processed_frame_stats
    )
    tracking_id_changes = sum(
        item["tracking"]["id_changes"] for item in processed_frame_stats
    )

    instance_mappings = {
        "schema_version": 1,
        "encoding": {
            "dtype": "uint32",
            "formula": "(category_id << 16) | instance_id",
            "category_shift": CATEGORY_SHIFT,
            "instance_mask": INSTANCE_MASK,
            "instance_zero_meaning": "category-only pixel (semantic-only or uncountable)",
            "countable_instances_only": True,
        },
        "frames": mapping_frames,
        "records": all_mapping_records,
    }
    write_json(output_dir / "instance_mappings.json", instance_mappings)

    tracking = tracker.as_dict()
    tracking["track_breaks"] = tracking_breaks
    tracking["id_changes"] = tracking_id_changes
    tracking["event_count"] = len(tracker.events)
    write_json(output_dir / "tracking.json", tracking)

    total_basis = {
        "instance_confidence": basis_total.get("instance_confidence", 0),
        "instance_overlap_priority": basis_total.get(
            "instance_overlap_priority", 0
        ),
        "semantic_fallback_low_confidence": basis_total.get(
            "semantic_fallback_low_confidence", 0
        ),
    }
    totals = {
        "manifest_frame_count": len(frames),
        "processed_frame_count": processed_count,
        "skipped_frame_count": skipped_frames,
        "error_count": len(errors),
        "mapping_failure_count": len(mapping_failures),
        "processed_pixel_count": pixel_total,
        "conflict_pixels": conflict_total,
        "conflict_basis_counts": total_basis,
        "semantic_conflict_pixels": sum(
            item["semantic_conflict_pixels"] for item in processed_frame_stats
        ),
        "instance_overlap_pixels": sum(
            item["instance_overlap_pixels"] for item in processed_frame_stats
        ),
        "low_confidence_fallback_pixels": sum(
            item["low_confidence_fallback_pixels"]
            for item in processed_frame_stats
        ),
        "countable_instance_pixels": sum(
            item["countable_instance_pixels"] for item in processed_frame_stats
        ),
        "semantic_only_countable_pixels": sum(
            item["semantic_only_countable_pixels"]
            for item in processed_frame_stats
        ),
        "uncountable_pixels": uncountable_total,
        "uncountable_fraction": (
            round(uncountable_total / pixel_total, 8) if pixel_total else 0.0
        ),
        "track_breaks": tracking_breaks,
        "track_id_changes": tracking_id_changes,
        "track_count": len(tracker.tracks),
    }
    if (
        totals["countable_instance_pixels"]
        + totals["semantic_only_countable_pixels"]
        + totals["uncountable_pixels"]
        != totals["processed_pixel_count"]
    ):
        raise RuntimeError("internal pixel accounting invariant failed")

    stats = {
        "schema_version": 1,
        "config": {
            "confidence_threshold": args.confidence_threshold,
            "association_overlap_threshold": args.association_overlap_threshold,
            "manifest": str(Path(args.manifest)),
            "categories": str(Path(args.categories)),
            "output": str(output_dir),
        },
        "category_space": {
            "countable": [item.name for item in space.countable],
            "uncountable": [item.name for item in space.uncountable],
            "channel_count": space.channel_count,
        },
        "frames": processed_frame_stats,
        "totals": totals,
        "tracking": {
            "track_count": len(tracker.tracks),
            "track_breaks": tracking_breaks,
            "id_changes": tracking_id_changes,
        },
        "reports": {
            "conflicts": "conflicts.jsonl",
            "conflict_summary": "conflict_report.json",
            "cross_frame": "tracking.json",
            "mapping_failures": "mapping_failures.jsonl",
            "errors": "errors.jsonl",
        },
    }
    write_json(output_dir / "cross_frame_stats.json", stats)
    write_json(
        output_dir / "conflict_report.json",
        {
            "schema_version": 1,
            "record_file": "conflicts.jsonl",
            "frame_count": processed_count,
            "total_conflict_pixels": conflict_total,
            "basis_counts": total_basis,
            "frames": [
                {
                    "frame_id": item["frame_id"],
                    "frame_index": item["frame_index"],
                    "conflict_pixels": item["conflict_pixels"],
                    "conflict_basis_counts": item["conflict_basis_counts"],
                    "semantic_conflict_pixels": item[
                        "semantic_conflict_pixels"
                    ],
                    "instance_overlap_pixels": item[
                        "instance_overlap_pixels"
                    ],
                    "low_confidence_fallback_pixels": item[
                        "low_confidence_fallback_pixels"
                    ],
                }
                for item in processed_frame_stats
            ],
        },
    )
    write_json(output_dir / "errors.json", errors)
    write_json(output_dir / "mapping_failures.json", mapping_failures)
    write_json(
        output_dir / "run_manifest.json",
        {
            "schema_version": 1,
            "frame_order": [spec.frame_id for spec in frames],
            "processed_frames": [
                item["frame_id"] for item in processed_frame_stats
            ],
            "skipped_frames": [
                record["frame_id"] for record in errors
            ],
            "overwrite": bool(args.overwrite),
        },
    )

    if args.verify_reference:
        report = verify_output(
            args.manifest,
            args.categories,
            output_dir,
            args.confidence_threshold,
        )
        write_json(output_dir / "reference_check.json", report)
        if not report["ok"]:
            print(
                "PF-001 source=reference independent reference check failed",
                file=sys.stderr,
            )
            return 4

    if errors:
        return 3
    return 0


def _verify(args: Any) -> int:
    try:
        report = verify_output(
            args.manifest,
            args.categories,
            args.output,
            args.confidence_threshold,
        )
    except BusinessError as error:
        _print_business_error(error)
        return 2
    except (OSError, KeyError, json.JSONDecodeError) as error:
        return _fatal("PF-001", f"cannot read existing output: {error}", "output")
    if args.report:
        write_json(Path(args.report), report)
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0 if report["ok"] else 4


def _decode(args: Any) -> int:
    try:
        space = load_category_space(args.categories)
    except BusinessError as error:
        _print_business_error(error)
        return 2
    try:
        labels = np.load(args.label, allow_pickle=False)
    except (OSError, ValueError) as error:
        return _fatal("PF-001", f"cannot read label NPY: {error}", "label")
    if labels.ndim != 2:
        return _fatal("PF-001", "panoptic label NPY must be 2-D", "label")
    category_ids, instance_ids = decode_panoptic(labels)
    names, instance_ids = decode_panoptic_names(labels, space)
    output_path = Path(args.output)
    try:
        output_path.parent.mkdir(parents=True, exist_ok=True)
        with output_path.open("wb") as handle:
            np.savez_compressed(
                handle,
                category_id=category_ids.astype(np.uint16),
                instance_id=instance_ids.astype(np.uint16),
                category_name=names.astype(str),
                panoptic_label=labels.astype(np.uint32),
            )
    except OSError as error:
        return _fatal("PF-001", f"cannot write decoded NPZ: {error}", "output")
    print(
        json.dumps(
            {
                "ok": True,
                "output": str(output_path),
                "shape": list(labels.shape),
            },
            ensure_ascii=False,
        )
    )
    return 0


def main(argv: list[str] | None = None) -> int:
    raw = list(sys.argv[1:] if argv is None else argv)
    if (
        raw
        and raw[0] not in {"build", "verify", "decode"}
        and raw[0] not in {"-h", "--help"}
    ):
        raw = ["build"] + raw
    parser = _parser()
    args = parser.parse_args(raw)
    if args.command == "build":
        return _build(args)
    if args.command == "verify":
        return _verify(args)
    if args.command == "decode":
        return _decode(args)
    return _fatal("PF-001", f"unknown command {args.command!r}", "cli")


if __name__ == "__main__":
    raise SystemExit(main())
