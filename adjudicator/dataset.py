"""Clip-set loading, strict format validation, batching and step ownership."""

from __future__ import annotations

from pathlib import Path
from typing import Any, Iterable

import numpy as np
import torch

from .config import FEATURE_DIM, STEP_SHUFFLE_STREAM
from .errors import BizCode, BusinessError
from .io_utils import read_json, read_jsonl


CLIP_REQUIRED_FIELDS = (
    "clip_id", "student_id", "class_id", "n_foot", "n_pad",
    "weight", "arrival_position", "features", "target",
)


def _diagnostic(code: str, message: str, **details) -> BusinessError:
    return BusinessError(code, message, details)


def validate_clip_record(record: Any, line_no: int, seen_ids: set[str],
                        feature_dim: int = FEATURE_DIM) -> dict:
    if not isinstance(record, dict):
        raise _diagnostic(BizCode.FORMAT_INVALID,
                          f"片段文件第 {line_no} 行不是 JSON 对象。", line=line_no)
    for key in CLIP_REQUIRED_FIELDS:
        if key not in record:
            raise _diagnostic(BizCode.FORMAT_INVALID,
                              f"片段记录缺少必填字段 `{key}`（第 {line_no} 行）。",
                              line=line_no, missing=key)
    clip_id = record["clip_id"]
    if not isinstance(clip_id, str) or not clip_id.strip():
        raise _diagnostic(BizCode.FORMAT_INVALID,
                          f"第 {line_no} 行 clip_id 必须是非空字符串。", line=line_no)
    if clip_id in seen_ids:
        raise _diagnostic(BizCode.FORMAT_INVALID,
                          f"片段标识重复: {clip_id}（第 {line_no} 行）；唯一标识不可重复。",
                          clip_id=clip_id, line=line_no)
    seen_ids.add(clip_id)

    for key in ("student_id", "class_id"):
        if not isinstance(record[key], str) or not record[key].strip():
            raise _diagnostic(BizCode.FORMAT_INVALID,
                              f"片段 {clip_id} 的 `{key}` 必须是非空字符串。", clip_id=clip_id)

    n_foot = record["n_foot"]
    n_pad = record["n_pad"]
    if isinstance(n_foot, bool) or not isinstance(n_foot, int) or n_foot < 1:
        raise _diagnostic(BizCode.FORMAT_INVALID,
                          f"片段 {clip_id} 的有效音步数 n_foot 必须是 >=1 的整数，收到 {n_foot!r}。",
                          clip_id=clip_id, value=n_foot)
    if isinstance(n_pad, bool) or not isinstance(n_pad, int) or n_pad < 0:
        raise _diagnostic(BizCode.FORMAT_INVALID,
                          f"片段 {clip_id} 的补齐步数 n_pad 必须是 >=0 的整数，收到 {n_pad!r}。",
                          clip_id=clip_id, value=n_pad)

    weight = record["weight"]
    if isinstance(weight, bool) or not isinstance(weight, (int, float)) or not np.isfinite(weight) or weight <= 0:
        raise _diagnostic(BizCode.FORMAT_INVALID,
                          f"片段 {clip_id} 的份量权重 weight 必须是正有限数，收到 {weight!r}。",
                          clip_id=clip_id, value=weight)

    position = record["arrival_position"]
    if isinstance(position, bool) or not isinstance(position, int) or position < 0:
        raise _diagnostic(BizCode.FORMAT_INVALID,
                          f"片段 {clip_id} 的 arrival_position 必须是 >=0 的整数，收到 {position!r}。",
                          clip_id=clip_id, value=position)

    target = record["target"]
    if isinstance(target, bool) or not isinstance(target, (int, float)) or not np.isfinite(target):
        raise _diagnostic(BizCode.FORMAT_INVALID,
                          f"片段 {clip_id} 的训练目标 target 必须是有限数，收到 {target!r}。",
                          clip_id=clip_id)

    features = record["features"]
    expected_len = n_foot + n_pad
    if not isinstance(features, list) or len(features) != expected_len:
        raise _diagnostic(BizCode.FORMAT_INVALID,
                          f"片段 {clip_id} 的 features 行数 {None if not isinstance(features, list) else len(features)} "
                          f"与 n_foot+n_pad={expected_len} 不一致。", clip_id=clip_id)
    for step_idx, row in enumerate(features):
        if not isinstance(row, list) or len(row) != feature_dim:
            raise _diagnostic(BizCode.FORMAT_INVALID,
                              f"片段 {clip_id} 第 {step_idx} 步特征维度应为 {feature_dim}。",
                              clip_id=clip_id, step=step_idx)
        for coord, value in enumerate(row):
            if isinstance(value, bool) or not isinstance(value, (int, float)) or not np.isfinite(value):
                raise _diagnostic(BizCode.FORMAT_INVALID,
                                  f"片段 {clip_id} 第 {step_idx} 步第 {coord} 维特征非有限数。",
                                  clip_id=clip_id, step=step_idx, coord=coord)
        if step_idx >= n_foot and any(float(v) != 0.0 for v in row):
            raise _diagnostic(BizCode.FORMAT_INVALID,
                              f"片段 {clip_id} 的补齐步（第 {step_idx} 步）特征必须为全零掩码位。",
                              clip_id=clip_id, step=step_idx)

    record["weight"] = float(weight)
    record["target"] = float(target)
    record["_foot_array"] = np.asarray(features[:n_foot], dtype=np.float32)
    record["_full_array"] = np.asarray(features, dtype=np.float32)
    return record


def load_clips(path: str | Path, feature_dim: int = FEATURE_DIM) -> list[dict]:
    """Load and strictly validate a JSONL clip set; raise business codes."""
    path = Path(path)
    if not path.exists():
        raise _diagnostic(BizCode.DATA_MISSING,
                          f"片段集文件缺失: {path}；请先运行 `python -m adjudicator.cli generate` "
                          "在工作区从零生成固定种子片段集。", path=str(path))
    if not path.is_file():
        raise _diagnostic(BizCode.FORMAT_INVALID, f"片段集路径不是文件: {path}", path=str(path))
    try:
        raw_records = read_jsonl(path)
    except ValueError as exc:
        raise _diagnostic(BizCode.FORMAT_INVALID, f"片段文件无法解析: {exc}", path=str(path)) from exc
    if not raw_records:
        raise _diagnostic(BizCode.FORMAT_INVALID, f"片段集为空: {path}", path=str(path))
    seen: set[str] = set()
    clips = [validate_clip_record(rec, idx + 1, seen, feature_dim)
             for idx, rec in enumerate(raw_records)]
    positions = [c["arrival_position"] for c in clips]
    if len(set(positions)) != len(positions):
        raise _diagnostic(BizCode.FORMAT_INVALID,
                          "片段 arrival_position 存在重复；到达快照位置必须唯一。", path=str(path))
    return clips


def load_snapshot(path: str | Path, clips: list[dict] | None = None) -> dict:
    """Load the arrival snapshot and cross-check its order against clip records."""
    path = Path(path)
    if not path.exists():
        raise _diagnostic(BizCode.DATA_MISSING,
                          f"到达顺序快照缺失: {path}；请先运行 generate 生成。", path=str(path))
    try:
        snap = read_json(path)
    except Exception as exc:
        raise _diagnostic(BizCode.FORMAT_INVALID, f"到达快照无法解析: {exc}", path=str(path)) from exc
    for key in ("seed", "order", "out_of_order_order"):
        if key not in snap:
            raise _diagnostic(BizCode.FORMAT_INVALID,
                              f"到达快照缺少字段 `{key}`: {path}", path=str(path), missing=key)
    order = snap["order"]
    if not isinstance(order, list) or not all(isinstance(x, str) for x in order):
        raise _diagnostic(BizCode.FORMAT_INVALID, "快照 `order` 必须是 clip_id 字符串列表。", path=str(path))
    if clips is not None:
        ids = {c["clip_id"] for c in clips}
        if set(order) != ids or len(order) != len(ids):
            raise _diagnostic(BizCode.FORMAT_INVALID,
                               "快照 canonical order 与片段集 clip_id 集合不一致"
                               "（缺失/多余/重复）；拒绝在不一致快照上继续推进。",
                               path=str(path), snapshot_n=len(order), clips_n=len(ids))
        positions = {c["clip_id"]: c["arrival_position"] for c in clips}
        for pos, clip_id in enumerate(order):
            if positions.get(clip_id) != pos:
                raise _diagnostic(BizCode.FORMAT_INVALID,
                                  f"片段 {clip_id} 的 arrival_position={positions.get(clip_id)} "
                                  f"与快照位置 {pos} 不一致。", clip_id=clip_id)
        oo = snap["out_of_order_order"]
        if not isinstance(oo, list) or set(oo) != ids or len(oo) != len(ids):
            raise _diagnostic(BizCode.FORMAT_INVALID,
                               "快照 out_of_order_order 与片段集 clip_id 集合不一致。", path=str(path))
    return snap


def order_clips(clips: list[dict], order_ids: Iterable[str] | None) -> list[dict]:
    """Reorder clip records according to an id sequence (or keep file order)."""
    if order_ids is None:
        return list(clips)
    by_id = {c["clip_id"]: c for c in clips}
    ordered = [by_id[cid] for cid in order_ids]
    if len(ordered) != len(clips):
        raise BusinessError(BizCode.FORMAT_INVALID, "排序序列与片段集长度不一致。")
    return ordered


def make_step_permutation(seed: int, clip: dict) -> list[int]:
    """Deterministic within-clip permutation of the foot-step order."""
    rng = np.random.default_rng(np.random.SeedSequence(
        [int(seed), STEP_SHUFFLE_STREAM, clip_sequence_number_safe(clip["clip_id"])]))
    return [int(x) for x in rng.permutation(clip["n_foot"])]


def clip_sequence_number_safe(clip_id: str) -> int:
    digits = "".join(ch for ch in clip_id if ch.isdigit())
    return int(digits) if digits else 0


def build_microbatch(clips_mb: list[dict], step_perms: dict[str, list[int]] | None,
                      target_overrides: dict[str, float] | None,
                      device: str = "cpu") -> dict[str, torch.Tensor | list]:
    """Build a padded foot-step tensor batch for one micro-batch.

    Only effective foot steps are copied into the recurrent tensor; pad steps
    are accounted separately by the ledger/ownership audit.  The batch slot
    order equals ``clips_mb`` order, which is the ownership mapping used by the
    audit.
    """
    n_batch = len(clips_mb)
    t_max = max(c["n_foot"] for c in clips_mb)
    x = np.zeros((n_batch, t_max, FEATURE_DIM), dtype=np.float32)
    efoot = np.zeros(n_batch, dtype=np.int64)
    targets = np.zeros(n_batch, dtype=np.float32)
    weights = np.zeros(n_batch, dtype=np.float32)
    clip_ids: list[str] = []
    orig_step_refs: list[tuple[str, int]] = []
    for slot, clip in enumerate(clips_mb):
        foot = clip["_foot_array"]  # (E, D) canonical foot order
        perm = step_perms.get(clip["clip_id"]) if step_perms else None
        if perm is not None:
            ordered = foot[np.asarray(perm, dtype=np.int64)]
            for pos, orig_idx in enumerate(perm):
                orig_step_refs.append((clip["clip_id"], int(orig_idx)))
        else:
            ordered = foot
            for t in range(clip["n_foot"]):
                orig_step_refs.append((clip["clip_id"], t))
        e = clip["n_foot"]
        x[slot, :e, :] = ordered
        efoot[slot] = e
        targets[slot] = target_overrides.get(clip["clip_id"], clip["target"]) \
            if target_overrides else clip["target"]
        weights[slot] = clip["weight"]
        clip_ids.append(clip["clip_id"])
    return {
        "x": torch.from_numpy(x).to(device),
        "efoot": torch.from_numpy(efoot).to(device),
        "targets": torch.from_numpy(targets).to(device),
        "weights": torch.from_numpy(weights).to(device),
        "clip_ids": clip_ids,
        "foot_refs": orig_step_refs,
    }


def expected_step_inventory(clips: list[dict],
                            step_perms: dict[str, list[int]] | None) -> dict[str, int]:
    """Expected ownership inventory: every foot/pad step belongs to its clip."""
    foot_refs: set[str] = set()
    pad_refs: set[str] = set()
    for clip in clips:
        cid = clip["clip_id"]
        if step_perms is not None and cid in step_perms:
            for orig in step_perms[cid]:
                foot_refs.add(f"{cid}#foot#{orig}")
        else:
            for t in range(clip["n_foot"]):
                foot_refs.add(f"{cid}#foot#{t}")
        for p in range(clip["n_pad"]):
            pad_refs.add(f"{cid}#pad#{p}")
    return {"foot": foot_refs, "pad": pad_refs}
