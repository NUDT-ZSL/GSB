"""独立的逐样本前向参考路径与打包段一致性比对。

参考路径对每个合法样本在“不打包”状态下单独构造：

- 段内位置编号 ``arange(length)``；
- 单段因果下三角掩码；
- 确定性微型前向输出。

打包侧从批次数组中切出对应段的位置切片、掩码对角块与段输出，
逐字段比对；发现分歧时按 位置编号 -> 掩码 -> 段输出 的顺序定位
首个分歧，并给出批次、段、段内位置与整数业务码
（``E_DIFF_POS=4101`` / ``E_DIFF_MASK=4102``）。
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

import numpy as np

from . import errors as ec
from .config import Config
from .forward import features_for_sample, tiny_forward
from .mask import lower_triangular_causal
from .packing import Segment
from .samples import Sample


@dataclass
class ReferenceSegment:
    sample_id: str
    length: int
    position_ids: np.ndarray
    mask: np.ndarray
    output: np.ndarray
    pooled: np.ndarray


@dataclass
class SegmentComparison:
    batch_id: str
    batch_index: int
    segment_index: int
    sample_id: str
    matched: bool
    position_match: bool
    mask_match: bool
    output_match: bool
    max_output_abs_diff: float
    first_diff: dict[str, Any] | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "batch_id": self.batch_id,
            "batch_index": self.batch_index,
            "segment_index": self.segment_index,
            "sample_id": self.sample_id,
            "matched": self.matched,
            "position_match": self.position_match,
            "mask_match": self.mask_match,
            "output_match": self.output_match,
            "max_output_abs_diff": self.max_output_abs_diff,
            "first_diff": self.first_diff,
        }


def standalone_forward(sample: Sample, config: Config) -> ReferenceSegment:
    """不打包状态下的独立逐样本参考前向。"""
    length = sample.length
    position_ids = np.arange(length, dtype=np.int64)
    mask = lower_triangular_causal(length)
    features = features_for_sample(sample, config)
    output, _ = tiny_forward(features, position_ids, mask)
    return ReferenceSegment(
        sample_id=sample.sample_id,
        length=length,
        position_ids=position_ids,
        mask=mask,
        output=output,
        pooled=output.mean(axis=0) if length else np.zeros(config.model_dim),
    )


def build_all_references(
    samples: list[Sample], config: Config
) -> dict[str, ReferenceSegment]:
    """对每个合法样本计算独立参考结果（含未入批样本）。"""
    return {sample.sample_id: standalone_forward(sample, config) for sample in samples}


def _first_position_diff(
    packed_pos: np.ndarray, expected_pos: np.ndarray
) -> dict[str, Any] | None:
    if packed_pos.shape != expected_pos.shape:
        return {
            "field": "position_ids",
            "code": ec.E_DIFF_POS,
            "code_name": ec.code_name(ec.E_DIFF_POS),
            "reason": "position array shape mismatch",
            "expected_shape": list(expected_pos.shape),
            "actual_shape": list(packed_pos.shape),
            "local_position": 0,
        }
    mismatch = np.flatnonzero(packed_pos != expected_pos)
    if mismatch.size == 0:
        return None
    local = int(mismatch[0])
    return {
        "field": "position_ids",
        "code": ec.E_DIFF_POS,
        "code_name": ec.code_name(ec.E_DIFF_POS),
        "reason": "segment position id diverges from standalone reference",
        "local_position": local,
        "expected": int(expected_pos[local]),
        "actual": int(packed_pos[local]),
    }


def _first_mask_diff(
    packed_mask_block: np.ndarray, expected_mask: np.ndarray
) -> dict[str, Any] | None:
    if packed_mask_block.shape != expected_mask.shape:
        return {
            "field": "mask",
            "code": ec.E_DIFF_MASK,
            "code_name": ec.code_name(ec.E_DIFF_MASK),
            "reason": "mask block shape mismatch",
            "expected_shape": list(expected_mask.shape),
            "actual_shape": list(packed_mask_block.shape),
            "block_row": 0,
            "block_col": 0,
        }
    diff = np.argwhere(packed_mask_block != expected_mask)
    if diff.size == 0:
        return None
    row, col = int(diff[0][0]), int(diff[0][1])
    return {
        "field": "mask",
        "code": ec.E_DIFF_MASK,
        "code_name": ec.code_name(ec.E_DIFF_MASK),
        "reason": "mask value diverges from standalone causal block",
        "block_row": row,
        "block_col": col,
        "flat_index": row * expected_mask.shape[1] + col,
        "expected": bool(expected_mask[row, col]),
        "actual": bool(packed_mask_block[row, col]),
    }


def compare_segment(
    segment: Segment,
    packed_position_slice: np.ndarray,
    packed_mask_block: np.ndarray,
    packed_output: np.ndarray,
    reference: ReferenceSegment,
    output_tol: float = 1e-10,
) -> SegmentComparison:
    """逐字段比对一个打包段与独立参考样本，返回首个分歧（如有）。"""
    pos_diff = _first_position_diff(packed_position_slice, reference.position_ids)
    mask_diff = _first_mask_diff(packed_mask_block, reference.mask)

    output_match = True
    max_diff = 0.0
    output_diff: dict[str, Any] | None = None
    if packed_output.shape != reference.output.shape:
        output_match = False
        output_diff = {
            "field": "segment_output",
            "code": ec.E_DIFF_OUTPUT,
            "code_name": ec.code_name(ec.E_DIFF_OUTPUT),
            "reason": "segment output shape mismatch",
            "expected_shape": list(reference.output.shape),
            "actual_shape": list(packed_output.shape),
        }
    else:
        diff_abs = np.abs(packed_output - reference.output)
        max_diff = float(diff_abs.max()) if diff_abs.size else 0.0
        if not np.allclose(packed_output, reference.output, atol=output_tol, rtol=1e-12):
            output_match = False
            index = np.unravel_index(int(np.argmax(diff_abs)), diff_abs.shape)
            output_diff = {
                "field": "segment_output",
                "code": ec.E_DIFF_OUTPUT,
                "code_name": ec.code_name(ec.E_DIFF_OUTPUT),
                "reason": "segment output diverges beyond tolerance",
                "token_position": int(index[0]),
                "feature_dim": int(index[1]),
                "max_abs_diff": max_diff,
            }

    # 优先级：位置编号 > 掩码取值 > 段输出。
    first_diff = pos_diff or mask_diff or output_diff
    matched = pos_diff is None and mask_diff is None and output_diff is None
    return SegmentComparison(
        batch_id=segment.batch_id,
        batch_index=None,  # 由调用方填充
        segment_index=segment.segment_index,
        sample_id=segment.sample_id,
        matched=matched,
        position_match=pos_diff is None,
        mask_match=mask_diff is None,
        output_match=output_match,
        max_output_abs_diff=max_diff,
        first_diff=first_diff,
    )


def compare_packed_batches(
    packing,
    batch_positions: dict[str, np.ndarray],
    batch_masks: dict[str, np.ndarray],
    batch_outputs: dict[str, np.ndarray],
    references: dict[str, ReferenceSegment],
    config: Config,
) -> tuple[list[SegmentComparison], dict[str, Any]]:
    """遍历所有打包段做比对，并汇总全局首个分歧。"""
    records: list[SegmentComparison] = []
    batch_index_by_id = {
        batch.budget.batch_id: batch.budget.batch_index for batch in packing.batches
    }

    for batch in packing.batches:
        batch_id = batch.budget.batch_id
        positions = batch_positions[batch_id]
        mask = batch_masks[batch_id]
        outputs = batch_outputs[batch_id]
        for segment in batch.segments:
            reference = references[segment.sample_id]
            packed_pos_slice = positions[segment.start : segment.end]
            packed_mask_block = mask[segment.start : segment.end, segment.start : segment.end]
            packed_output_slice = outputs[segment.start : segment.end]
            comparison = compare_segment(
                segment,
                packed_pos_slice,
                packed_mask_block,
                packed_output_slice,
                reference,
                output_tol=config.output_tol,
            )
            comparison.batch_index = batch_index_by_id[batch_id]
            records.append(comparison)

    matched = sum(1 for record in records if record.matched)
    first_global: dict[str, Any] | None = None
    for record in records:
        if record.first_diff is not None:
            first_global = {
                "batch_id": record.batch_id,
                "batch_index": record.batch_index,
                "segment_index": record.segment_index,
                "sample_id": record.sample_id,
                **record.first_diff,
            }
            break

    summary = {
        "total_segments_compared": len(records),
        "matched_segments": matched,
        "mismatched_segments": len(records) - matched,
        "all_match": matched == len(records),
        "reference_samples_computed": len(references),
        "first_divergence": first_global,
        "diff_code_counts": _code_counts(records),
    }
    return records, summary


def _code_counts(records: list[SegmentComparison]) -> dict[str, int]:
    counts: dict[str, int] = {}
    for record in records:
        if record.first_diff is not None:
            name = record.first_diff.get("code_name", str(record.first_diff.get("code")))
            counts[name] = counts.get(name, 0) + 1
    return counts
