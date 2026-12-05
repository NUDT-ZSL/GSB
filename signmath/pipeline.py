"""核验流水线：把样本生成、定位、片段聚合、候选评估、达标判定、
局部/全量重排比对、证据渲染与持久化快照串成一次可复现运行。
"""
from __future__ import annotations

import json
from dataclasses import asdict, dataclass
from pathlib import Path

import numpy as np

from .config import DEFAULT_RULES, Rules
from . import snapshot as snapshot_mod
from .assessment import SegmentVerdict, assess_segment
from .datasynth import DEFAULT_SEED, Sample, SegmentConfig, generate_sample
from .detection import detect_key_regions, verify_detections
from .layout import LayoutComparison, local_relayout
from .rendering import render_segment_evidence
from .segments import SegmentAggregate, aggregate_segments

SNAPSHOT_DIR = "snapshot"
REPORT_DIR = "reports"
EVIDENCE_DIR = "evidence"


@dataclass(frozen=True)
class RunArtifacts:
    output_root: Path
    snapshot_path: Path
    report_path: Path
    summary_path: Path
    evidence_paths: dict
    comparison: LayoutComparison
    sample: Sample
    aggregates: list
    verdicts: dict
    detection_report: dict


def _write_json(path: Path, payload: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as handle:
        json.dump(payload, handle, ensure_ascii=False, indent=2, sort_keys=True)


def _candidate_rows(verdict: SegmentVerdict) -> list[dict]:
    return [
        {
            "candidate_id": evaluation.candidate.candidate_id,
            "slot_name": evaluation.candidate.slot_name,
            "font_name": evaluation.candidate.font_name,
            "rect": evaluation.candidate.rect.to_dict(),
            "inside_safe_area": evaluation.candidate.inside_safe_area,
            "overlap_area": evaluation.segment_overlap_area,
            "overlap_ratio": round(evaluation.segment_overlap_ratio, 6),
            "occludes_union": evaluation.occludes_union,
            "gaze_jump_deg": round(evaluation.gaze_jump_deg, 6),
            "composite_score": round(evaluation.composite_score, 6),
        }
        for evaluation in verdict.ranked_evaluations
    ]


def _segment_report(verdict: SegmentVerdict, aggregate: SegmentAggregate) -> dict:
    return {
        "index": verdict.index,
        "label": verdict.label,
        "frame_range": [verdict.start, verdict.end],
        "union_bbox": aggregate.union_bbox.to_dict(),
        "motion": {
            "max_displacement": round(aggregate.max_displacement, 4),
            "mean_displacement": round(aggregate.mean_displacement, 4),
            "height_span_ratio": round(aggregate.height_span_ratio, 4),
            "displacements": [round(v, 4) for v in aggregate.displacements],
        },
        "config": {
            "font_name": verdict.font_name,
            "view_name": verdict.view_name,
        },
        "verdict": {
            "passed": verdict.passed,
            "best_candidate_id": verdict.best_candidate_id,
            "best_slot_name": verdict.best_slot_name,
            "overlap_area": verdict.overlap_area,
            "overlap_ratio": round(verdict.overlap_ratio, 6),
            "gaze_jump_deg": round(verdict.gaze_jump_deg, 6),
            "composite_score": round(verdict.composite_score, 6),
            "threshold_breaches": list(verdict.threshold_breaches),
        },
        "failing_frames": [
            {
                "frame_index": frame.frame_index,
                "overlap_area": frame.overlap_area,
                "overlap_ratio": round(frame.overlap_ratio, 6),
                "parts": list(frame.parts),
            }
            for frame in verdict.failing_frames
        ],
        "remediation": asdict(verdict.remediation),
        "candidates": _candidate_rows(verdict),
    }


def _frame_table(verdicts: dict[int, SegmentVerdict]) -> list[dict]:
    rows: list[dict] = []
    for index in sorted(verdicts):
        verdict = verdicts[index]
        best = verdict.ranked_evaluations[0]
        for occlusion in best.frame_occlusions:
            rows.append(
                {
                    "frame_index": occlusion.frame_index,
                    "segment_index": index,
                    "candidate_id": verdict.best_candidate_id,
                    "occludes": occlusion.occludes,
                    "overlap_area": occlusion.overlap_area,
                    "overlap_ratio": round(occlusion.overlap_ratio, 6),
                    "parts": list(occlusion.parts),
                }
            )
    return rows


def _comparison_dict(comparison: LayoutComparison) -> dict:
    return {
        "consistent": comparison.consistent,
        "recomputed_segments": list(comparison.recomputed_segments),
        "reused_segments": list(comparison.reused_segments),
        "frame_diffs": [asdict(diff) for diff in comparison.frame_diffs],
    }


def run_pipeline(
    output_root: str | Path,
    seed: int = DEFAULT_SEED,
    revisions: dict[int, SegmentConfig] | None = None,
    revised_index: int | None = None,
    rules: Rules | None = None,
) -> RunArtifacts:
    """执行一次完整核验运行。

    revisions 给出修订后的片段参数；revised_index 指明局部重排中心片段。
    基线运行时两者均为 None。
    """
    root = Path(output_root)
    root.mkdir(parents=True, exist_ok=True)

    active_rules = DEFAULT_RULES if rules is None else rules
    sample = generate_sample(seed=seed, rules=active_rules)
    if revisions:
        for index, config in revisions.items():
            sample.configs[index] = config

    detections = detect_key_regions(sample)
    detection_report = verify_detections(detections, sample.rules)
    aggregates = aggregate_segments(sample, detections)

    baseline_verdicts = {
        spec.index: assess_segment(
            aggregates[spec.index],
            sample,
            spec.font_name,
            spec.view_name,
            sample.rules,
        )
        for spec in sample.segments
    }

    if revisions and revised_index is not None:
        current_configs = dict(sample.configs)
        verdicts, comparison = local_relayout(
            sample, aggregates, current_configs, baseline_verdicts, revised_index
        )
        if not comparison.consistent:
            raise RuntimeError(
                "局部重排与全量重排不一致，已在报告中保留差异，禁止静默采用任一侧"
            )
    else:
        verdicts = baseline_verdicts
        comparison = LayoutComparison(
            consistent=True,
            recomputed_segments=tuple(spec.index for spec in sample.segments),
            reused_segments=(),
            frame_diffs=(),
        )

    evidence_paths: dict[int, str] = {}
    evidence_dir = root / EVIDENCE_DIR
    for aggregate in aggregates:
        target = evidence_dir / f"seg_{aggregate.index}_{aggregate.label}.ppm"
        render_segment_evidence(
            sample, aggregate, verdicts[aggregate.index], target
        )
        evidence_paths[aggregate.index] = str(target)

    previous = snapshot_mod.load_snapshot(root / SNAPSHOT_DIR)
    current_hash = snapshot_mod.config_version_hash(sample.seed, sample.configs)
    version_diff = snapshot_mod.diff_versions(
        previous, current_hash, sample.configs
    )
    stored = snapshot_mod.save_snapshot(
        root / SNAPSHOT_DIR,
        sample,
        sample.configs,
        verdicts,
        evidence_paths,
    )

    segment_reports = [
        _segment_report(verdicts[agg.index], agg) for agg in aggregates
    ]
    report = {
        "seed": seed,
        "frame_count": sample.frame_count,
        "rules": {
            "allowed_slot_names": list(sample.rules.allowed_slot_names),
            "fixed_slot": sample.rules.fixed_slot,
            "gaze_pass_threshold_deg": sample.rules.gaze_pass_threshold_deg,
            "iou_tolerance": sample.rules.iou_tolerance,
        },
        "detection": detection_report,
        "version_diff": version_diff,
        "local_vs_full": _comparison_dict(comparison),
        "segments": segment_reports,
        "frame_occlusion_table": _frame_table(verdicts),
    }
    report_path = root / REPORT_DIR / "verification_report.json"
    _write_json(report_path, report)

    summary = {
        "seed": seed,
        "snapshot_version": stored.version_hash,
        "previous_version": version_diff["previous_hash"],
        "version_changes": version_diff["changes"],
        "detection_min_iou": round(detection_report["min_iou"], 4),
        "local_full_consistent": comparison.consistent,
        "segment_outcomes": [
            {
                "index": item["index"],
                "label": item["label"],
                "passed": item["verdict"]["passed"],
                "best_slot": item["verdict"]["best_slot_name"],
                "overlap_ratio": item["verdict"]["overlap_ratio"],
                "gaze_jump_deg": item["verdict"]["gaze_jump_deg"],
                "failing_frame_count": len(item["failing_frames"]),
                "remediation": item["remediation"]["note"],
            }
            for item in segment_reports
        ],
        "failing_frames": [
            row
            for row in report["frame_occlusion_table"]
            if row["occludes"]
        ],
    }
    summary_path = root / REPORT_DIR / "summary.json"
    _write_json(summary_path, summary)

    return RunArtifacts(
        output_root=root,
        snapshot_path=root / SNAPSHOT_DIR,
        report_path=report_path,
        summary_path=summary_path,
        evidence_paths=evidence_paths,
        comparison=comparison,
        sample=sample,
        aggregates=aggregates,
        verdicts=verdicts,
        detection_report=detection_report,
    )


def determinism_check(seed: int = DEFAULT_SEED) -> dict:
    """同一种子两次生成，逐字节核对帧数据与真值矩形。"""
    first = generate_sample(seed=seed)
    second = generate_sample(seed=seed)
    frames_equal = bool(np.array_equal(first.frames, second.frames))
    background_equal = bool(np.array_equal(first.background, second.background))
    truth_equal = all(
        a.union == b.union and a.palm == b.palm and a.fingertip == b.fingertip
        for a, b in zip(first.hand_truth, second.hand_truth)
    )
    return {
        "seed": seed,
        "frames_byte_identical": frames_equal,
        "background_byte_identical": background_equal,
        "truth_rect_identical": truth_equal,
    }
