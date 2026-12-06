"""清单解析与校验。

职责：
- 读取 data/corpus.json 与每段 16-bit 小端 PCM；
- 校验位宽、采样率、参考波形长度与清单一致性；
- 输出逐段采样摘要、时长与对齐结果；
- 校验敏感区间标注：序号类型、越界、起止有序、列表有序；
  非法标注逐条拒绝并给出明确原因，绝不静默截断坐标。
"""
from __future__ import annotations

import json
import math
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import numpy as np

from . import config as C


@dataclass
class AnnotationCheck:
    annotation_id: str
    accepted: bool
    reason: Optional[str] = None
    start: Optional[int] = None
    end: Optional[int] = None
    kind: Optional[str] = None

    def to_dict(self) -> Dict[str, Any]:
        return {
            "annotation_id": self.annotation_id,
            "accepted": self.accepted,
            "reason": self.reason,
            "start": self.start,
            "end": self.end,
            "kind": self.kind,
        }


@dataclass
class SegmentValidation:
    segment_id: str
    condition: str
    is_probe: bool
    sample_rate: int
    bit_depth: int
    manifest_n_samples: int
    pcm_n_samples: int
    length_match: bool
    duration_s: float
    aligned: bool
    sample_summary: Dict[str, Any]
    annotations_total: int
    annotations_accepted: List[Dict[str, Any]] = field(default_factory=list)
    annotations_rejected: List[Dict[str, Any]] = field(default_factory=list)
    errors: List[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return self.length_match and not self.errors and not self.annotations_rejected

    def to_dict(self) -> Dict[str, Any]:
        return {
            "segment_id": self.segment_id,
            "condition": self.condition,
            "is_probe": self.is_probe,
            "sample_rate": self.sample_rate,
            "bit_depth": self.bit_depth,
            "manifest_n_samples": self.manifest_n_samples,
            "pcm_n_samples": self.pcm_n_samples,
            "length_match": self.length_match,
            "duration_s": round(self.duration_s, 6),
            "aligned": self.aligned,
            "sample_summary": self.sample_summary,
            "annotations_total": self.annotations_total,
            "annotations_accepted": self.annotations_accepted,
            "annotations_rejected": self.annotations_rejected,
            "errors": self.errors,
            "ok": self.ok,
        }


def load_manifest(path: Path = C.MANIFEST_PATH) -> Dict[str, Any]:
    with open(path, "r", encoding="utf-8") as fh:
        return json.load(fh)


def load_pcm(segment_entry: Dict[str, Any], data_root: Path = C.DATA_DIR) -> np.ndarray:
    """按清单读取 int16 小端 PCM，返回 int16 一维数组。"""
    pcm_path = Path(segment_entry["pcm_path"])
    if not pcm_path.is_absolute():
        pcm_path = data_root / pcm_path
    return np.fromfile(pcm_path, dtype="<i2")


def sample_summary(wave: np.ndarray) -> Dict[str, Any]:
    w = wave.astype(np.float64)
    return {
        "dtype": str(wave.dtype),
        "n_samples": int(wave.size),
        "min": int(wave.min()) if wave.size else 0,
        "max": int(wave.max()) if wave.size else 0,
        "peak_abs": int(np.max(np.abs(wave))) if wave.size else 0,
        "rms_i16": round(float(np.sqrt(np.mean(w ** 2))) if wave.size else 0.0, 3),
        "dc_offset": round(float(np.mean(w)) if wave.size else 0.0, 3),
        "nonzero_samples": int(np.count_nonzero(wave)),
    }


def _is_int_index(value: Any) -> bool:
    if isinstance(value, bool):
        return False
    if isinstance(value, int):
        return True
    if isinstance(value, np.integer):
        return True
    if isinstance(value, float) and math.isfinite(value) and float(value).is_integer():
        return True
    return False


def validate_annotation(ann: Dict[str, Any], n_samples: int,
                        previous_end: Optional[int] = None,
                        previous_start: Optional[int] = None) -> AnnotationCheck:
    """校验单条标注；previous_* 用于列表级有序检查。

    任何失败都返回带原因的结果（不抛异常、不截断坐标）。
    """
    ann_id = str(ann.get("id", "<missing-id>"))
    raw_start = ann.get("start")
    raw_end = ann.get("end")

    if "start" not in ann or "end" not in ann:
        return AnnotationCheck(ann_id, False, "缺少 start/end 字段", None, None)
    if not _is_int_index(raw_start) or not _is_int_index(raw_end):
        return AnnotationCheck(
            ann_id, False,
            f"起止序号必须为整数，收到 start={raw_start!r} end={raw_end!r}",
        )
    start = int(raw_start)
    end = int(raw_end)

    if start < 0 or end < 0:
        return AnnotationCheck(
            ann_id, False,
            f"起止序号不能为负：start={start}, end={end}（段长 {n_samples}）",
            start, end, str(ann.get("kind")),
        )
    if start >= n_samples or end > n_samples:
        return AnnotationCheck(
            ann_id, False,
            f"区间越界：start={start}, end={end} 超出段范围 [0, {n_samples}]；"
            f"保留原始坐标，不做截断",
            start, end, str(ann.get("kind")),
        )
    if start >= end:
        return AnnotationCheck(
            ann_id, False,
            f"区间首尾无序：start={start} 必须小于 end={end}",
            start, end, str(ann.get("kind")),
        )
    if previous_start is not None and start < previous_start:
        return AnnotationCheck(
            ann_id, False,
            f"标注列表乱序：当前 start={start} 早于上一条 start={previous_start}；"
            f"区间应按 start 非递减排列",
            start, end, str(ann.get("kind")),
        )
    if previous_end is not None and start < previous_end:
        return AnnotationCheck(
            ann_id, False,
            f"标注区间重叠/回退：当前 start={start} 落在上一区间 end={previous_end} 之前",
            start, end, str(ann.get("kind")),
        )
    return AnnotationCheck(ann_id, True, None, start, end, str(ann.get("kind", "event")))


def validate_annotations(annotations: List[Dict[str, Any]], n_samples: int
                         ) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
    """校验一组标注，返回 (accepted, rejected) 字典列表。"""
    accepted: List[Dict[str, Any]] = []
    rejected: List[Dict[str, Any]] = []
    prev_start: Optional[int] = None
    prev_end: Optional[int] = None
    for ann in annotations:
        check = validate_annotation(ann, n_samples, previous_end=prev_end,
                                    previous_start=prev_start)
        record = check.to_dict()
        if check.accepted:
            accepted.append({
                "id": check.annotation_id,
                "start": check.start,
                "end": check.end,
                "kind": check.kind,
                **{k: v for k, v in ann.items()
                   if k not in ("id", "start", "end", "kind")},
            })
            prev_start = check.start
            prev_end = check.end
        else:
            rejected.append(record)
    return accepted, rejected


def validate_segment(entry: Dict[str, Any], data_root: Path = C.DATA_DIR
                     ) -> Tuple[SegmentValidation, np.ndarray]:
    """校验单个清单段，返回 (校验结果, PCM 波形)。"""
    seg_id = entry["segment_id"]
    errors: List[str] = []

    sr = int(entry.get("sample_rate", -1))
    bit_depth = int(entry.get("bit_depth", -1))
    manifest_n = int(entry.get("n_samples", -1))

    if sr != C.SAMPLE_RATE:
        errors.append(f"采样率不一致：清单 {sr} != 期望 {C.SAMPLE_RATE}")
    if bit_depth != C.BIT_DEPTH:
        errors.append(f"位宽不一致：清单 {bit_depth} != 期望 {C.BIT_DEPTH}")

    wave = load_pcm(entry, data_root=data_root)
    pcm_n = int(wave.size)
    length_match = pcm_n == manifest_n
    if not length_match:
        errors.append(f"参考波形长度不一致：PCM {pcm_n} 样本 != 清单 {manifest_n}")
    if wave.dtype != np.dtype("<i2"):
        errors.append(f"PCM dtype 不是 int16：{wave.dtype}")

    duration = pcm_n / float(sr) if sr > 0 else 0.0
    expected_duration = manifest_n / float(C.SAMPLE_RATE)
    aligned = (length_match and sr == C.SAMPLE_RATE and bit_depth == C.BIT_DEPTH
               and abs(duration - expected_duration) < 1e-9)

    accepted_anns, rejected_anns = validate_annotations(
        entry.get("annotations", []), pcm_n if pcm_n > 0 else manifest_n
    )
    for rej in rejected_anns:
        errors.append(f"标注被拒绝 {rej['annotation_id']}: {rej['reason']}")

    result = SegmentValidation(
        segment_id=seg_id,
        condition=str(entry.get("condition", "unknown")),
        is_probe=bool(entry.get("is_probe", False)),
        sample_rate=sr,
        bit_depth=bit_depth,
        manifest_n_samples=manifest_n,
        pcm_n_samples=pcm_n,
        length_match=length_match,
        duration_s=duration,
        aligned=aligned,
        sample_summary=sample_summary(wave),
        annotations_total=len(entry.get("annotations", [])),
        annotations_accepted=accepted_anns,
        annotations_rejected=rejected_anns,
        errors=errors,
    )
    return result, wave


def validate_corpus(manifest: Optional[Dict[str, Any]] = None
                    ) -> Tuple[Dict[str, Any], Dict[str, np.ndarray], List[SegmentValidation]]:
    """校验整个语料，返回 (报告字典, {seg_id: wave}, 逐段结果)。"""
    if manifest is None:
        manifest = load_manifest()
    waves: Dict[str, np.ndarray] = {}
    results: List[SegmentValidation] = []
    for entry in manifest["segments"]:
        result, wave = validate_segment(entry)
        results.append(result)
        waves[entry["segment_id"]] = wave

    fixture_report: List[Dict[str, Any]] = []
    if C.INVALID_ANNOTATIONS_PATH.exists():
        with open(C.INVALID_ANNOTATIONS_PATH, "r", encoding="utf-8") as fh:
            fixture = json.load(fh)
        target_entry = next(
            (e for e in manifest["segments"]
             if e["segment_id"] == fixture["target_segment_id"]),
            None,
        )
        n_target = int(target_entry["n_samples"]) if target_entry else C.SEGMENT_N_SAMPLES
        for case in fixture["cases"]:
            accepted, rejected = validate_annotations(case["annotations"], n_target)
            if case["case_id"] == "mixed_valid_and_invalid":
                handled = len(accepted) == 1 and len(rejected) == 1
            elif case["case_id"] == "list_disordered":
                handled = (len(accepted) == 1 and len(rejected) == 1
                           and "乱序" in (rejected[0].get("reason") or ""))
            else:
                handled = len(rejected) == len(case["annotations"]) and len(accepted) == 0
            fixture_report.append({
                "case_id": case["case_id"],
                "segment_id": case["segment_id"],
                "input_annotations": case["annotations"],
                "accepted": accepted,
                "rejected": rejected,
                "handled_as_expected": handled,
            })

    main_segments = [r for r in results if not r.is_probe]
    report = {
        "format": "alab-validation-v1",
        "n_segments_total": len(results),
        "n_stimulus_segments": len(main_segments),
        "all_main_segments_ok": all(r.ok for r in main_segments),
        "all_aligned": all(r.aligned for r in results),
        "segments": [r.to_dict() for r in results],
        "invalid_annotation_fixture": fixture_report,
        "fixture_all_handled": all(c["handled_as_expected"] for c in fixture_report),
    }
    return report, waves, results


def write_validation_report(report: Dict[str, Any], path: Path = C.VALIDATION_PATH) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(report, fh, ensure_ascii=False, indent=2)
