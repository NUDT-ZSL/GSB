"""Command-line entry point for the elbow skinning demo."""

from __future__ import annotations

import argparse
import math
from pathlib import Path
from typing import Any

import numpy as np

from .constants import (
    DEFAULT_COLLAPSE_THRESHOLD,
    DEFAULT_FRAME_COUNT,
    DEFAULT_SEED,
    DEFAULT_TWIST_MAX_DEG,
)
from .generator import make_sample, verify_rigid_cases
from .mathutil import quat_from_axis_angle
from .pipeline import AnalysisPipeline
from .reporting import write_artifacts


def _incremental_demo(sample: Any, collapse_threshold: float) -> dict[str, object]:
    """Exercise one-frame pose invalidation and a metric-only threshold update."""
    pipeline = AnalysisPipeline(sample, collapse_threshold)
    pipeline.ensure_all()
    pipeline.verify_against_full_recompute()
    pipeline.reset_run_counters()

    target = int(np.argmax([abs(f.twist_angle_deg) for f in pipeline.frames]))
    old_angle = float(pipeline.frames[target].twist_angle_deg)
    new_angle = old_angle + 20.0
    q_new = quat_from_axis_angle(sample.twist_axis, math.radians(new_angle))
    cache_before = {idx: id(analysis) for idx, analysis in pipeline.cache.items()}
    pipeline.update_pose(
        target,
        rotations={"forearm": q_new},
        label=f"incremental_{new_angle:.1f}deg",
        twist_angle_deg=new_angle,
    )
    stats_pose = pipeline.stats_snapshot()
    unaffected_cache_reused = all(
        id(pipeline.cache[idx]) == cache_before[idx]
        for idx in range(pipeline.frame_count)
        if idx != target
    )
    pose_consistency = pipeline.verify_against_full_recompute()

    pipeline.reset_run_counters()
    positions_before_threshold = {
        idx: analysis.lbs.positions.copy() for idx, analysis in pipeline.cache.items()
    }
    new_threshold = round(max(0.05, float(collapse_threshold) - 0.10), 10)
    pipeline.set_threshold(new_threshold)
    stats_threshold = pipeline.stats_snapshot()
    positions_unchanged = all(
        np.array_equal(positions_before_threshold[idx], pipeline.cache[idx].lbs.positions)
        for idx in range(pipeline.frame_count)
    )
    threshold_consistency = pipeline.verify_against_full_recompute()

    return {
        "description": (
            "Pose change invalidates only the target frame; threshold change recomputes "
            "collapse metrics only and reuses committed deformation."
        ),
        "pose_update": {
            "target_frame": target,
            "old_twist_angle_deg": old_angle,
            "new_twist_angle_deg": new_angle,
            "unaffected_frame_cache_objects_reused": bool(unaffected_cache_reused),
            "stats": stats_pose,
            "full_recompute_consistency": pose_consistency,
        },
        "threshold_update": {
            "old_threshold": float(collapse_threshold),
            "new_threshold": float(new_threshold),
            "palette_recomputed_frames": stats_threshold["palette_recomputed_frames"],
            "deformation_recomputed_frames": stats_threshold["deformation_recomputed_frames"],
            "metric_recomputed_frames": stats_threshold["metric_recomputed_frames"],
            "positions_unchanged": bool(positions_unchanged),
            "stats": stats_threshold,
            "full_recompute_consistency": threshold_consistency,
        },
    }


def run_demo(
    seed: int = DEFAULT_SEED,
    collapse_threshold: float = DEFAULT_COLLAPSE_THRESHOLD,
    output_dir: str | Path = "artifacts/elbow_demo",
    frame_count: int = DEFAULT_FRAME_COUNT,
    twist_max_deg: float = DEFAULT_TWIST_MAX_DEG,
    ring_vertices: int = 16,
    write_obj: bool = True,
    strict_degenerate: bool = False,
) -> dict[str, object]:
    sample = make_sample(
        seed=seed,
        twist_max_deg=twist_max_deg,
        frame_count=frame_count,
        ring_vertices=ring_vertices,
    )
    rigid_report = verify_rigid_cases(sample.rigid_cases)
    pipeline = AnalysisPipeline(
        sample,
        collapse_threshold,
        strict_degenerate=strict_degenerate,
    )
    pipeline.ensure_all()
    consistency = pipeline.verify_against_full_recompute()
    incremental = _incremental_demo(sample, collapse_threshold)
    manifest = write_artifacts(
        sample,
        pipeline,
        output_dir,
        rigid_report=rigid_report,
        consistency=consistency,
        incremental=incremental,
        write_obj=write_obj,
    )
    return {
        "sample": sample,
        "pipeline": pipeline,
        "rigid_report": rigid_report,
        "consistency": consistency,
        "incremental": incremental,
        "manifest": manifest,
        "output_dir": str(Path(output_dir)),
    }


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="puppet-skinning",
        description="Deterministic elbow-joint LBS / DQS skinning classroom diagnostic.",
    )
    parser.add_argument("--seed", type=int, default=DEFAULT_SEED, help="fixed sample seed")
    parser.add_argument(
        "--collapse-threshold",
        type=float,
        default=DEFAULT_COLLAPSE_THRESHOLD,
        help="ring volume/perimeter ratio below which a twist vertex is collapsed",
    )
    parser.add_argument(
        "--output-dir",
        type=Path,
        default=Path("artifacts/elbow_demo"),
        help="directory for JSON/NPZ/OBJ diagnostics",
    )
    parser.add_argument(
        "--frames",
        type=int,
        default=DEFAULT_FRAME_COUNT,
        help="number of animation frames",
    )
    parser.add_argument(
        "--twist-max-deg",
        type=float,
        default=DEFAULT_TWIST_MAX_DEG,
        help="maximum forearm twist angle in degrees",
    )
    parser.add_argument(
        "--ring-vertices",
        type=int,
        default=16,
        help="vertices per cross-section ring",
    )
    parser.add_argument("--no-obj", action="store_true", help="skip OBJ mesh export")
    parser.add_argument(
        "--strict-degenerate",
        action="store_true",
        help="freeze every flagged degenerate vertex at bind pose instead of applying repaired fallback weights",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = _build_parser()
    args = parser.parse_args(argv)
    try:
        run = run_demo(
            seed=args.seed,
            collapse_threshold=args.collapse_threshold,
            output_dir=args.output_dir,
            frame_count=args.frames,
            twist_max_deg=args.twist_max_deg,
            ring_vertices=args.ring_vertices,
            write_obj=not args.no_obj,
            strict_degenerate=args.strict_degenerate,
        )
    except ValueError as exc:
        parser.error(str(exc))
        return 2

    sample = run["sample"]
    pipeline = run["pipeline"]
    rigid = run["rigid_report"]
    consistency = run["consistency"]
    incremental = run["incremental"]
    assert isinstance(sample, object)
    assert isinstance(pipeline, AnalysisPipeline)
    assert isinstance(rigid, list)
    assert isinstance(consistency, dict)
    assert isinstance(incremental, dict)

    print(f"sample_id: {sample.sample_id}")
    print(f"seed: {sample.seed}")
    print(f"threshold: {pipeline.collapse_threshold:.3f}")
    print(f"vertices/triangles/frames: {sample.vertex_count}/{sample.triangle_count}/{pipeline.frame_count}")
    print(f"rigid truth cases: {'PASS' if all(c.get('ok') for c in rigid) else 'FAIL'}")
    print(
        "degenerate weights: "
        f"{len(pipeline.normalization.degenerate_vertices)} "
        f"({pipeline.normalization.reason_counts()})"
    )
    print("frame | angle | collapsed | max_collapse | DQS +/+/- | new bbox out")
    for idx in range(pipeline.frame_count):
        analysis = pipeline.cache[idx]
        print(
            f"{idx:5d} | {analysis.pose.twist_angle_deg:6.1f} | "
            f"{len(analysis.metrics.collapsed_vertices):9d} | "
            f"{analysis.metrics.max_collapse_ratio:12.4f} | "
            f"{analysis.comparison.positive_count:3d}/{analysis.comparison.negative_count:3d}/"
            f"{analysis.comparison.zero_count:3d} | {analysis.comparison.new_outside_count:3d}"
        )
    print(f"local/full recompute: {'PASS' if consistency.get('ok') else 'FAIL'}")
    pose_check = incremental["pose_update"]["full_recompute_consistency"]
    threshold_check = incremental["threshold_update"]["full_recompute_consistency"]
    print(
        "incremental pose check: "
        f"{'PASS' if pose_check.get('ok') else 'FAIL'} "
        f"(recomputed frames={incremental['pose_update']['stats']['deformation_recomputed_frames']})"
    )
    print(
        "incremental threshold check: "
        f"{'PASS' if threshold_check.get('ok') else 'FAIL'} "
        f"(palette/deform recomputed={incremental['threshold_update']['palette_recomputed_frames']}/"
        f"{incremental['threshold_update']['deformation_recomputed_frames']})"
    )
    print(f"artifacts: {run['output_dir']}")

    ok = (
        all(bool(c.get("ok")) for c in rigid)
        and bool(consistency.get("ok"))
        and bool(pose_check.get("ok"))
        and bool(threshold_check.get("ok"))
    )
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())

