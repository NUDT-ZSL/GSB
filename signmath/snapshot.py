"""持久化快照：按片段与参数版本组织，支持整体替换与版本变化识别。

快照目录布局::

    snapshot_dir/
      manifest.json            # 全局清单：种子、参数版本哈希、各片段参数版本
      frames.npy               # 帧阵列（字节级复现核对用）
      segments/seg_<i>.json    # 逐片段结论与候选评分明细
      evidence/seg_<i>.ppm     # 代表帧证据图

写入采用整体替换：先写临时目录再原子替换，旧版本快照不会与新版本片段
拼接。读回时先核对参数版本哈希，版本不一致直接标记版本变化，由上层
生成变化项，而不是混用新旧片段。
"""
from __future__ import annotations

import hashlib
import json
import os
import tempfile
from dataclasses import dataclass
from pathlib import Path

import numpy as np

from .assessment import SegmentVerdict
from .datasynth import Sample
from .geometry import Rect

MANIFEST_NAME = "manifest.json"
FRAMES_NAME = "frames.npy"
SEGMENTS_DIR = "segments"
EVIDENCE_DIR = "evidence"


def config_version_hash(seed: int, configs: dict) -> str:
    """对种子与全部片段参数做稳定哈希，作为参数版本指纹。"""
    payload = {
        "seed": seed,
        "configs": {
            str(index): [config.font_name, config.view_name]
            for index, config in sorted(configs.items())
        },
    }
    raw = json.dumps(payload, ensure_ascii=False, sort_keys=True).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()[:16]


def _rect_dict(rect: Rect | None) -> dict | None:
    return None if rect is None else rect.to_dict()


def verdict_to_dict(verdict: SegmentVerdict) -> dict:
    best = verdict.ranked_evaluations[0]
    return {
        "index": verdict.index,
        "label": verdict.label,
        "start": verdict.start,
        "end": verdict.end,
        "font_name": verdict.font_name,
        "view_name": verdict.view_name,
        "passed": verdict.passed,
        "best_candidate_id": verdict.best_candidate_id,
        "best_slot_name": verdict.best_slot_name,
        "best_rect": _rect_dict(best.candidate.rect),
        "overlap_area": verdict.overlap_area,
        "overlap_ratio": verdict.overlap_ratio,
        "gaze_jump_deg": verdict.gaze_jump_deg,
        "composite_score": verdict.composite_score,
        "threshold_breaches": list(verdict.threshold_breaches),
        "failing_frames": [
            {
                "frame_index": frame.frame_index,
                "overlap_area": frame.overlap_area,
                "overlap_ratio": frame.overlap_ratio,
                "parts": list(frame.parts),
            }
            for frame in verdict.failing_frames
        ],
        "remediation": {
            "achievable": verdict.remediation.achievable,
            "font_name": verdict.remediation.font_name,
            "view_name": verdict.remediation.view_name,
            "slot_name": verdict.remediation.slot_name,
            "gaze_jump_deg": verdict.remediation.gaze_jump_deg,
            "note": verdict.remediation.note,
        },
        "candidates": [
            {
                "candidate_id": evaluation.candidate.candidate_id,
                "slot_name": evaluation.candidate.slot_name,
                "font_name": evaluation.candidate.font_name,
                "rect": evaluation.candidate.rect.to_dict(),
                "inside_safe_area": evaluation.candidate.inside_safe_area,
                "overlap_area": evaluation.segment_overlap_area,
                "overlap_ratio": evaluation.segment_overlap_ratio,
                "occludes_union": evaluation.occludes_union,
                "gaze_jump_deg": evaluation.gaze_jump_deg,
                "composite_score": evaluation.composite_score,
            }
            for evaluation in verdict.ranked_evaluations
        ],
        "frame_occlusions": [
            {
                "frame_index": row.frame_index,
                "overlap_area": row.overlap_area,
                "overlap_ratio": row.overlap_ratio,
                "occludes": row.occludes,
                "parts": list(row.parts),
            }
            for row in best.frame_occlusions
        ],
    }


@dataclass(frozen=True)
class StoredSnapshot:
    path: Path
    manifest: dict

    @property
    def version_hash(self) -> str:
        return self.manifest["version_hash"]

    def segment_dict(self, index: int) -> dict:
        path = self.path / SEGMENTS_DIR / f"seg_{index}.json"
        with path.open("r", encoding="utf-8") as handle:
            return json.load(handle)


def load_snapshot(path: str | os.PathLike) -> StoredSnapshot | None:
    """读回上一轮快照；目录或清单不存在时返回 None。"""
    root = Path(path)
    manifest_path = root / MANIFEST_NAME
    if not manifest_path.exists():
        return None
    with manifest_path.open("r", encoding="utf-8") as handle:
        manifest = json.load(handle)
    return StoredSnapshot(path=root, manifest=manifest)


def save_snapshot(
    path: str | os.PathLike,
    sample: Sample,
    configs: dict,
    verdicts: dict[int, SegmentVerdict],
    evidence_paths: dict[int, str],
) -> StoredSnapshot:
    """整体替换写入新快照，返回读回句柄。"""
    root = Path(path)
    root.parent.mkdir(parents=True, exist_ok=True)
    temp_dir = Path(tempfile.mkdtemp(prefix=".snap_", dir=root.parent))

    (temp_dir / SEGMENTS_DIR).mkdir()
    (temp_dir / EVIDENCE_DIR).mkdir()
    np.save(temp_dir / FRAMES_NAME, sample.frames, allow_pickle=False)

    manifest = {
        "seed": sample.seed,
        "frame_count": sample.frame_count,
        "version_hash": config_version_hash(sample.seed, configs),
        "segment_configs": {
            str(index): {
                "font_name": config.font_name,
                "view_name": config.view_name,
            }
            for index, config in sorted(configs.items())
        },
        "segments": sorted(verdicts.keys()),
        "evidence": {
            str(index): os.path.basename(evidence_paths[index])
            for index in sorted(evidence_paths)
        },
    }
    with (temp_dir / MANIFEST_NAME).open("w", encoding="utf-8") as handle:
        json.dump(manifest, handle, ensure_ascii=False, indent=2, sort_keys=True)

    for index, verdict in verdicts.items():
        target = temp_dir / SEGMENTS_DIR / f"seg_{index}.json"
        with target.open("w", encoding="utf-8") as handle:
            json.dump(
                verdict_to_dict(verdict),
                handle,
                ensure_ascii=False,
                indent=2,
                sort_keys=True,
            )

    for index, evidence in evidence_paths.items():
        source = Path(evidence)
        (temp_dir / EVIDENCE_DIR / source.name).write_bytes(source.read_bytes())

    if root.exists():
        backup = root.with_name(root.name + ".old")
        if backup.exists():
            backup_rm(backup)
        os.replace(root, backup)
    os.replace(temp_dir, root)
    previous_backup = root.with_name(root.name + ".old")
    if previous_backup.exists():
        backup_rm(previous_backup)
    loaded = load_snapshot(root)
    assert loaded is not None
    return loaded


def backup_rm(path: Path) -> None:
    """递归删除旧快照备份（仅用于快照整体替换的临时目录）。"""
    for child in path.iterdir():
        if child.is_dir():
            backup_rm(child)
        else:
            child.unlink()
    path.rmdir()


def diff_versions(
    previous: StoredSnapshot | None,
    current_hash: str,
    current_configs: dict,
) -> dict:
    """识别参数版本变化，逐片段列出与上一轮的配置/结论差异。"""
    if previous is None:
        return {
            "version_changed": True,
            "previous_hash": None,
            "current_hash": current_hash,
            "changes": ["无上一轮快照，本轮为基线版本"],
        }

    changes: list[str] = []
    old_configs = previous.manifest.get("segment_configs", {})
    for index, config in sorted(current_configs.items()):
        old = old_configs.get(str(index))
        if old is None:
            changes.append(f"片段 {index}：上一轮不存在，新增")
            continue
        if old["font_name"] != config.font_name:
            changes.append(
                f"片段 {index}：字号 {old['font_name']} → {config.font_name}"
            )
        if old["view_name"] != config.view_name:
            changes.append(
                f"片段 {index}：视角 {old['view_name']} → {config.view_name}"
            )
    return {
        "version_changed": previous.version_hash != current_hash,
        "previous_hash": previous.version_hash,
        "current_hash": current_hash,
        "changes": changes if changes else ["参数版本未变化，结论应与上一轮一致"],
    }
