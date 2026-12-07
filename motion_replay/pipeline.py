"""端到端流水线编排：输入装载 -> 标记处理 -> 文本对齐 -> 生成 -> 约束 -> 偏差 -> 快照/落库。"""
from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np

from .config import PipelineConfig, canonical_hash
from .constraints import attribution_summary, check_slips, check_violations
from .database import MotionDB
from .deviation import analyze_deviation
from .generator import decode_generated_positions, generate_pose
from .markers import load_marker_dataset, process_markers
from .skeleton import Skeleton
from .snapshot import build_snapshot, compare_rerun_sections, utc_now_iso
from .textparse import parse_action_text


@dataclass
class PipelineResult:
    bundle: dict[str, Any]
    skeleton: Skeleton
    marker_result: Any
    alignment: Any
    pose: Any
    generated_positions: np.ndarray
    violations: list[dict[str, Any]]
    slips: list[dict[str, Any]]
    deviation: dict[str, Any]
    snapshot: dict[str, Any]
    version: int
    result_hash: str
    created_at: str


def load_config_file(data_dir: str | Path) -> PipelineConfig:
    path = Path(data_dir) / "run_config.json"
    if path.exists():
        payload = json.loads(path.read_text(encoding="utf-8"))
        return PipelineConfig.from_dict(payload)
    return PipelineConfig()


def run_pipeline(
    data_dir: str | Path,
    config: PipelineConfig | None = None,
    *,
    text_override: str | None = None,
    db: MotionDB | None = None,
    persist: bool = True,
    out_dir: str | Path | None = None,
    note: str | None = None,
) -> PipelineResult:
    data_dir = Path(data_dir).resolve()
    if config is None:
        config = load_config_file(data_dir)

    skeleton_path = data_dir / "skeleton.json"
    markers_path = data_dir / "markers.json"
    text_path = data_dir / "action_text.txt"
    skeleton = Skeleton.from_file(skeleton_path)
    dataset = load_marker_dataset(markers_path)
    text = text_override if text_override is not None else text_path.read_text(encoding="utf-8")

    num_frames = len(dataset.frame_numbers)
    if config.gen_steps <= 0:
        config.gen_steps = num_frames

    alignment = parse_action_text(text, num_frames)
    marker_result = process_markers(dataset, skeleton, config)
    pose = generate_pose(alignment, skeleton, config)
    generated_positions = decode_generated_positions(pose, skeleton)
    violations = check_violations(
        skeleton, config, pose, generated_positions, marker_result
    )
    slips = check_slips(skeleton, config, generated_positions, marker_result)
    deviation = analyze_deviation(
        skeleton,
        config,
        pose,
        generated_positions,
        marker_result,
        alignment,
        violation_rows=violations,
        slip_rows=slips,
    )

    input_hashes = {
        "skeleton_hash": skeleton.topology_hash(),
        "text_hash": alignment.text_hash,
    }

    pose_dict = pose.to_dict()
    pose_dict["fps"] = config.fps
    bundle: dict[str, Any] = {
        "format": "gsb-pipeline-result-v1",
        "record_id": config.record_id,
        "inputs": {
            "data_dir": str(data_dir),
            "skeleton_version": skeleton.version,
            "skeleton_hash": input_hashes["skeleton_hash"],
            "text_hash": input_hashes["text_hash"],
            "marker_frame_count": num_frames,
            "marker_fps": dataset.fps,
            "frame_index_base": dataset.frame_base,
        },
        "config": config.to_dict(),
        "alignment": alignment.to_dict(),
        "marker_issues": marker_result.to_summary_dict(),
        "pose": pose_dict,
        "generated_keypoints": generated_positions.tolist(),
        "violations": violations,
        "slips": slips,
        "deviation": deviation,
        "diagnosis_summary": {
            "alignment_warning_count": len(alignment.warnings),
            "alignment_warning_codes": [w.code for w in alignment.warnings],
            "occlusion_count": len(marker_result.occlusion_issues),
            "noise_count": len(marker_result.noise_issues),
            "violation_count": len(violations),
            "violation_attribution": attribution_summary(violations),
            "slip_count": len(slips),
            "slip_attribution": attribution_summary(slips),
            "deviation_interval_count": len(deviation["intervals"]),
            "deviation_attribution": deviation["attribution_summary"],
        },
    }
    result_hash = canonical_hash(bundle)
    created_at = utc_now_iso()

    if db is not None and persist:
        version = db.next_version(config.record_id)
    else:
        version = 1

    snapshot = build_snapshot(
        record_id=config.record_id,
        version=version,
        config=config,
        skeleton=skeleton,
        alignment=alignment,
        input_hashes=input_hashes,
        data_dir=str(data_dir),
        skeleton_path=str(skeleton_path),
        text_path=str(text_path),
        created_at=created_at,
    )

    if db is not None and persist:
        db.save_run(
            record_id=config.record_id,
            version=version,
            created_at=created_at,
            data_dir=str(data_dir),
            note=note,
            config=config,
            input_hashes=input_hashes,
            snapshot=snapshot,
            bundle=bundle,
            result_hash=result_hash,
        )

    if out_dir is not None:
        from .report import write_outputs

        write_outputs(Path(out_dir), bundle, marker_result, snapshot)

    return PipelineResult(
        bundle=bundle,
        skeleton=skeleton,
        marker_result=marker_result,
        alignment=alignment,
        pose=pose,
        generated_positions=generated_positions,
        violations=violations,
        slips=slips,
        deviation=deviation,
        snapshot=snapshot,
        version=version,
        result_hash=result_hash,
        created_at=created_at,
    )


def rerun_from_snapshot(
    db: MotionDB,
    snapshot_id: str,
    *,
    out_dir: str | Path | None = None,
) -> dict[str, Any]:
    """按快照重跑并与首次结果逐字段核对；哈希不符由 guard 抛业务错误码。"""
    from .snapshot import guard_snapshot_hashes, load_snapshot_or_raise

    snapshot_row = load_snapshot_or_raise(db, snapshot_id)
    snapshot = dict(snapshot_row)
    guard_snapshot_hashes(snapshot)

    config = PipelineConfig.from_dict(json.loads(snapshot["config_json"]))
    record_id = snapshot["record_id"]
    version = int(snapshot["version"])
    first_bundle, hit_version = db.get_result_bundle(record_id, version)
    if hit_version != version:
        raise RuntimeError(
            f"快照版本 v{version} 与库内命中版本 v{hit_version} 不一致"
        )

    rerun = run_pipeline(
        snapshot["data_dir"],
        config=config,
        db=None,
        persist=False,
        out_dir=None,
    )
    comparison = compare_rerun_sections(first_bundle, rerun.bundle)

    report = {
        "rerun_id": "RERUN-" + canonical_hash(
            [snapshot_id, utc_now_iso(), comparison["match"]]
        )[:12],
        "snapshot_id": snapshot_id,
        "record_id": record_id,
        "version": version,
        "ran_at": utc_now_iso(),
        "match": comparison["match"],
        "diff_count": comparison["diff_count"],
        "diffs": comparison["diffs"],
        "section_hashes": comparison["section_hashes"],
        "rerun_result_hash": rerun.result_hash,
        "first_result_hash": snapshot["result_hash"],
    }
    db.save_rerun(report)

    if out_dir is not None:
        out_path = Path(out_dir)
        out_path.mkdir(parents=True, exist_ok=True)
        (out_path / f"rerun_{snapshot_id}.json").write_text(
            json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )

    return report
