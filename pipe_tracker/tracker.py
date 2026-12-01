"""轨迹恢复核心：逐帧关联、遮挡中断识别、重连分配、置信度与计数核对。

处理流程
--------
1. :func:`load_sample` 读取并校验样本（缺帧 / 特征维度不一致抛业务错误）；
2. 第一阶段逐帧匈牙利关联，产出连续片段（fragment），未匹配轨迹进入待定；
3. 第二阶段对每个待定片段的尾部空帧段做原因分类，并以“最近有效帧特征
   均值 + 匀速预测”为参考评估所有重现候选，构建代价矩阵后用匈牙利做
   全局一对一重连分配，竞争候选仅保留代价最小者；
4. 合并被链接的片段为恢复轨迹，计算置信度并生成复核清单与计数核对报告。
"""

from __future__ import annotations

import json
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import numpy as np

from .errors import (
    BusinessError,
    E_FEATURE_DIM_MISMATCH,
    E_FRAME_MISSING,
    E_SAMPLE_FORMAT,
    E_SAMPLE_NOT_FOUND,
)
from .hungarian import BIG_COST, hungarian_assignment

REASON_OTHER = "occluded_by_other"
REASON_MISS = "missed_or_no_candidate"

REASON_LABELS = {
    REASON_OTHER: "被其他目标遮挡",
    REASON_MISS: "漏检或遮挡物无候选",
}


# ---------------------------------------------------------------------------
# 数据结构
# ---------------------------------------------------------------------------

@dataclass
class Detection:
    frame: int
    det_id: str
    bbox: np.ndarray  # [x, y, w, h]
    center: np.ndarray  # [cx, cy]
    feature: np.ndarray
    score: float
    truth_target_id: str | None


@dataclass
class FrameMatch:
    frame: int
    det_id: str
    app_distance: float
    pos_deviation: float
    cost: float
    kind: str = "frame_association"


@dataclass
class Fragment:
    frag_index: int
    detections: list[Detection]
    matches: list[FrameMatch]
    last_frame: int
    last_center: np.ndarray
    velocity: np.ndarray
    ref_feature: np.ndarray
    segment_id: str = "SEG-00"
    pending: bool = False
    miss_count: int = 0
    closed_at_segment_end: bool = False


@dataclass
class Edge:
    row_index: int           # 在 pending 列表中的下标
    row_frag: Fragment
    col_frag: Fragment
    candidate: Detection
    reappear_frame: int
    gap_start: int
    gap_end: int
    missing_frames: int
    app_distance: float
    pos_deviation: float
    cost: float
    reason: str
    overlap: dict[str, Any]
    tolerance: int
    tolerance_pass: bool
    app_pass: bool
    pos_pass: bool
    valid: bool


@dataclass
class Sample:
    sample_dir: Path
    meta: dict[str, Any]
    frames: list[dict[str, Any]]
    detections: list[Detection]
    detections_by_frame: dict[int, list[Detection]]
    detections_by_id: dict[str, Detection]
    shot_boundaries: list[dict[str, Any]]
    ground_truth: dict[str, Any] | None
    frame_count: int
    width: int
    height: int
    feature_dim: int
    frame_segment: dict[int, str]
    segment_end: dict[str, int]


# ---------------------------------------------------------------------------
# 几何 / 距离工具
# ---------------------------------------------------------------------------

def cosine_distance(a: np.ndarray, b: np.ndarray) -> float:
    na = float(np.linalg.norm(a))
    nb = float(np.linalg.norm(b))
    if na == 0.0 or nb == 0.0:
        return 1.0
    return float(1.0 - np.dot(a, b) / (na * nb))


def iou_boxes(box_a: np.ndarray | tuple[float, float, float, float],
              box_b: np.ndarray | list[float] | tuple[float, ...]) -> float:
    ax, ay, aw, ah = (float(v) for v in box_a)
    bx, by, bw, bh = (float(v) for v in box_b)
    inter_w = max(0.0, min(ax + aw, bx + bw) - max(ax, bx))
    inter_h = max(0.0, min(ay + ah, by + bh) - max(ay, by))
    inter = inter_w * inter_h
    union = aw * ah + bw * bh - inter
    return inter / union if union > 0 else 0.0


def synthesize_cost(app_distance: float, pos_deviation: float,
                    config: dict[str, Any]) -> float:
    """按可配置权重合成代价；位置偏差按位置阈值归一化到 [0, 1]。"""
    w_app = float(config["appearance_weight"])
    w_pos = float(config["position_weight"])
    pos_norm = min(pos_deviation / float(config["position_threshold_px"]), 1.0)
    return float((w_app * app_distance + w_pos * pos_norm) / (w_app + w_pos))


def _json_safe(value: Any) -> Any:
    if isinstance(value, np.ndarray):
        return value.tolist()
    if isinstance(value, (np.floating,)):
        return float(value)
    if isinstance(value, (np.integer,)):
        return int(value)
    return value


# ---------------------------------------------------------------------------
# 样本读取与校验
# ---------------------------------------------------------------------------

def _load_json(path: Path, code: str = E_SAMPLE_FORMAT) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise BusinessError(code, f"JSON 文件无法解析 {path.name}: {exc}") from exc
    except OSError as exc:
        raise BusinessError(code, f"无法读取文件 {path}: {exc}") from exc


def load_sample(sample_dir: str | Path) -> Sample:
    """读取样本目录并做完整性 / 维度校验，错误以 :class:`BusinessError` 终止。"""
    root = Path(sample_dir)
    if not root.exists() or not root.is_dir():
        raise BusinessError(E_SAMPLE_NOT_FOUND, f"样本目录不存在: {root}")

    required = ["meta.json", "frames.json", "detections.json",
                "shot_boundaries.json"]
    for name in required:
        if not (root / name).is_file():
            raise BusinessError(E_SAMPLE_FORMAT, f"样本缺少必需文件: {name}")

    meta = _load_json(root / "meta.json")
    frames_doc = _load_json(root / "frames.json")
    det_doc = _load_json(root / "detections.json")
    shot_doc = _load_json(root / "shot_boundaries.json")
    truth_path = root / "ground_truth.json"
    ground_truth = _load_json(truth_path) if truth_path.is_file() else None

    if not isinstance(meta, dict):
        raise BusinessError(E_SAMPLE_FORMAT, "meta.json 顶层必须是对象")
    feature_dim = int(meta.get("feature_dim",
                               det_doc.get("feature_dim", 0)))
    width = int(meta.get("frame_width", meta.get("width", 0)))
    height = int(meta.get("frame_height", meta.get("height", 0)))
    if feature_dim <= 0:
        raise BusinessError(E_FEATURE_DIM_MISMATCH,
                            "meta/detections 中 feature_dim 无效或缺失")

    raw_frames = frames_doc.get("frames", frames_doc) if isinstance(
        frames_doc, dict) else frames_doc
    if not isinstance(raw_frames, list) or not raw_frames:
        raise BusinessError(E_FRAME_MISSING, "frames.json 中帧序列为空")

    frames: list[dict[str, Any]] = []
    frame_ids: list[int] = []
    for index, record in enumerate(raw_frames):
        if not isinstance(record, dict):
            raise BusinessError(E_SAMPLE_FORMAT, f"第 {index} 条帧记录不是对象")
        frame_id = int(record.get("frame_id", record.get("frame", index)))
        frames.append(record)
        frame_ids.append(frame_id)

    expected_ids = list(range(len(frames)))
    if sorted(frame_ids) != expected_ids or len(set(frame_ids)) != len(frame_ids):
        present = set(frame_ids)
        missing = [f for f in expected_ids if f not in present]
        raise BusinessError(
            E_FRAME_MISSING,
            f"帧序列不连续或存在重复帧号：应有 0..{len(frames) - 1}，"
            f"缺失帧 {missing[:10]}{'...' if len(missing) > 10 else ''}")
    frame_count = len(frames)
    if int(meta.get("frame_count", frame_count)) != frame_count:
        raise BusinessError(
            E_FRAME_MISSING,
            f"meta.frame_count={meta.get('frame_count')} 与 frames.json "
            f"实际帧数 {frame_count} 不一致")

    for record in frames:
        image_rel = record.get("image")
        if image_rel:
            image_path = root / str(image_rel)
            if not image_path.is_file():
                raise BusinessError(
                    E_FRAME_MISSING,
                    f"帧影像文件缺失: {image_rel}（帧 "
                    f"{record.get('frame_id', record.get('frame'))}）")

    raw_dets = det_doc.get("detections", det_doc) if isinstance(
        det_doc, dict) else det_doc
    if not isinstance(raw_dets, list):
        raise BusinessError(E_SAMPLE_FORMAT, "detections.json 中候选列表无效")

    detections: list[Detection] = []
    seen_det_ids: set[str] = set()
    dims_seen: set[int] = set()
    dim_examples: dict[int, list[str]] = {}
    valid_frames = set(frame_ids)
    for index, raw in enumerate(raw_dets):
        if not isinstance(raw, dict):
            raise BusinessError(E_SAMPLE_FORMAT, f"第 {index} 条候选不是对象")
        frame = int(raw["frame"]) if "frame" in raw else None
        if frame is None or frame not in valid_frames:
            raise BusinessError(
                E_SAMPLE_FORMAT, f"候选 {raw.get('det_id', index)} 引用了不存在的帧 {frame}")
        det_id = str(raw.get("det_id", f"f{frame:04d}-d{index:02d}"))
        if det_id in seen_det_ids:
            raise BusinessError(E_SAMPLE_FORMAT, f"候选 det_id 重复: {det_id}")
        seen_det_ids.add(det_id)
        bbox_raw = raw.get("bbox")
        if not isinstance(bbox_raw, list) or len(bbox_raw) != 4:
            raise BusinessError(E_SAMPLE_FORMAT,
                                f"候选 {det_id} 的 bbox 必须是 [x,y,w,h] 四元组")
        try:
            bbox = np.asarray([float(v) for v in bbox_raw], dtype=float)
        except (TypeError, ValueError) as exc:
            raise BusinessError(E_SAMPLE_FORMAT,
                                f"候选 {det_id} 的 bbox 含非数值") from exc
        if np.any(bbox < 0) or bbox[2] <= 0 or bbox[3] <= 0:
            raise BusinessError(E_SAMPLE_FORMAT,
                                f"候选 {det_id} 的 bbox 尺寸非法: {bbox_raw}")
        feature_raw = raw.get("feature")
        if not isinstance(feature_raw, list) or not feature_raw:
            raise BusinessError(E_FEATURE_DIM_MISMATCH,
                                f"候选 {det_id} 缺少外观特征向量")
        try:
            feature = np.asarray([float(v) for v in feature_raw], dtype=float)
        except (TypeError, ValueError) as exc:
            raise BusinessError(E_FEATURE_DIM_MISMATCH,
                                f"候选 {det_id} 特征含非数值") from exc
        dims_seen.add(int(feature.shape[0]))
        dim_examples.setdefault(int(feature.shape[0]), []).append(det_id)
        if feature.shape[0] != feature_dim:
            raise BusinessError(
                E_FEATURE_DIM_MISMATCH,
                f"候选 {det_id} 特征维度 {feature.shape[0]} 与样本声明维度 "
                f"{feature_dim} 不一致（其他维度: {sorted(dims_seen)}）")

        center = np.array([bbox[0] + bbox[2] / 2.0,
                           bbox[1] + bbox[3] / 2.0])
        detections.append(Detection(
            frame=frame,
            det_id=det_id,
            bbox=bbox,
            center=center,
            feature=feature,
            score=float(raw.get("score", 1.0)),
            truth_target_id=raw.get("truth_target_id"),
        ))

    if len(dims_seen) > 1:
        details = "; ".join(
            f"维度 {dim} 例如 {ids[:3]}" for dim, ids in dim_examples.items())
        raise BusinessError(E_FEATURE_DIM_MISMATCH,
                            f"全部候选特征维度不一致: {details}")

    shot_boundaries = shot_doc.get("shot_boundaries", shot_doc) if isinstance(
        shot_doc, dict) else shot_doc
    if not isinstance(shot_boundaries, list):
        raise BusinessError(E_SAMPLE_FORMAT, "shot_boundaries.json 中清单无效")
    for boundary in shot_boundaries:
        frame = int(boundary.get("frame", -1))
        if frame not in valid_frames:
            raise BusinessError(E_SAMPLE_FORMAT,
                                f"镜头边界帧 {frame} 超出帧序列范围")

    detections_by_frame: dict[int, list[Detection]] = {f: [] for f in frame_ids}
    detections_by_id: dict[str, Detection] = {}
    for det in detections:
        detections_by_frame[det.frame].append(det)
        detections_by_id[det.det_id] = det
    for frame in detections_by_frame:
        detections_by_frame[frame].sort(key=lambda d: d.det_id)

    frame_segment: dict[int, str] = {}
    for record in frames:
        frame_id = int(record.get("frame_id", record.get("frame")))
        frame_segment[frame_id] = str(record.get("segment_id", "SEG-00"))
    segment_end: dict[str, int] = {}
    for frame_id, segment_id in frame_segment.items():
        segment_end[segment_id] = max(segment_end.get(segment_id, frame_id),
                                      frame_id)

    return Sample(
        sample_dir=root,
        meta=meta,
        frames=frames,
        detections=detections,
        detections_by_frame=detections_by_frame,
        detections_by_id=detections_by_id,
        shot_boundaries=shot_boundaries,
        ground_truth=ground_truth if isinstance(ground_truth, dict) else None,
        frame_count=frame_count,
        width=width or int(meta.get("frame_width", 640)),
        height=height or int(meta.get("frame_height", 480)),
        feature_dim=feature_dim,
        frame_segment=frame_segment,
        segment_end=segment_end,
    )


# ---------------------------------------------------------------------------
# 片段状态更新
# ---------------------------------------------------------------------------

def _update_fragment_state(frag: Fragment, recent_k: int) -> None:
    recent = frag.detections[-recent_k:]
    frames = np.asarray([d.frame for d in recent], dtype=float)
    centers = np.stack([d.center for d in recent])
    if len(frames) >= 2:
        design = np.vstack([frames, np.ones_like(frames)]).T
        coef_x, *_ = np.linalg.lstsq(design, centers[:, 0], rcond=None)
        coef_y, *_ = np.linalg.lstsq(design, centers[:, 1], rcond=None)
        frag.velocity = np.array([float(coef_x[0]), float(coef_y[0])])
    else:
        frag.velocity = np.zeros(2)
    mean_feature = np.mean(np.stack([d.feature for d in recent]), axis=0)
    norm = float(np.linalg.norm(mean_feature))
    frag.ref_feature = mean_feature / norm if norm > 0 else mean_feature
    frag.last_frame = frag.detections[-1].frame
    frag.last_center = frag.detections[-1].center.copy()


def _predicted_center(frag: Fragment, frame: int) -> np.ndarray:
    return frag.last_center + frag.velocity * (frame - frag.last_frame)


def _classify_gap(sample: Sample, frag: Fragment, start_frame: int,
                  end_frame: int, config: dict[str, Any]) -> tuple[str, dict[str, Any]]:
    """根据空帧区间内其他候选与预测框的最大 IoU 判定中断原因。"""
    last_box = frag.detections[-1].bbox
    best = {"max_iou": 0.0, "frame": None, "det_id": None,
            "truth_target_id": None}
    for frame in range(start_frame, end_frame + 1):
        pred_center = _predicted_center(frag, frame)
        predicted_box = (
            float(pred_center[0] - last_box[2] / 2.0),
            float(pred_center[1] - last_box[3] / 2.0),
            float(last_box[2]),
            float(last_box[3]),
        )
        for det in sample.detections_by_frame.get(frame, []):
            iou = iou_boxes(predicted_box, det.bbox)
            if iou > best["max_iou"]:
                best = {
                    "max_iou": round(float(iou), 4),
                    "frame": frame,
                    "det_id": det.det_id,
                    "truth_target_id": det.truth_target_id,
                }
    threshold = float(config["overlap_iou_threshold"])
    reason = REASON_OTHER if best["max_iou"] > threshold else REASON_MISS
    best["overlap_iou_threshold"] = threshold
    return reason, best


# ---------------------------------------------------------------------------
# 第一阶段：逐帧匈牙利关联，生成片段
# ---------------------------------------------------------------------------

def stage1_frame_association(sample: Sample,
                             config: dict[str, Any]) -> tuple[list[Fragment], list[Fragment]]:
    recent_k = int(config["recent_feature_frames"])
    app_thr = float(config["appearance_threshold"])
    pos_thr = float(config["position_threshold_px"])

    fragments: list[Fragment] = []
    active: list[Fragment] = []
    pending: list[Fragment] = []

    for frame in range(sample.frame_count):
        current_segment = sample.frame_segment.get(frame, "SEG-00")
        # 同一管段内此前已待定的片段在每一帧累计空帧计数；
        # 跨管段后旧管段待定片段不再累计，其中断按管段末尾收口
        for frag in pending:
            if frag.segment_id == current_segment:
                frag.miss_count += 1

        dets = sample.detections_by_frame.get(frame, [])

        # 管段是轨迹的硬作用域：进入新管段时，上一管段仍活跃的片段
        # 视为在管段末尾正常结束，不参与新管段关联。
        eligible_active = [frag for frag in active
                           if frag.segment_id == current_segment]
        for frag in active:
            if frag.segment_id != current_segment and not frag.pending:
                frag.closed_at_segment_end = True
        active = eligible_active

        if not active:
            for det in dets:
                frag = Fragment(
                    frag_index=len(fragments),
                    detections=[det],
                    matches=[],
                    last_frame=det.frame,
                    last_center=det.center.copy(),
                    velocity=np.zeros(2),
                    ref_feature=det.feature.copy(),
                    segment_id=current_segment,
                )
                _update_fragment_state(frag, recent_k)
                fragments.append(frag)
                active.append(frag)
            continue

        rows = len(active)
        cols = len(dets)
        pad_cols = max(cols, rows)
        cost_matrix = np.full((rows, pad_cols), BIG_COST, dtype=float)
        edge_cache: dict[tuple[int, int], tuple[float, float, float]] = {}

        for i, frag in enumerate(active):
            pred = _predicted_center(frag, frame)
            for j, det in enumerate(dets):
                app_dist = cosine_distance(frag.ref_feature, det.feature)
                pos_dev = float(np.linalg.norm(pred - det.center))
                cost = synthesize_cost(app_dist, pos_dev, config)
                edge_cache[(i, j)] = (app_dist, pos_dev, cost)
                if app_dist < app_thr and pos_dev < pos_thr:
                    cost_matrix[i, j] = cost

        assignment = hungarian_assignment(cost_matrix)
        matched_cols: set[int] = set()
        new_active: list[Fragment] = []

        for i, frag in enumerate(active):
            col = assignment[i] if i < len(assignment) else -1
            if (col >= 0 and col < cols
                    and float(cost_matrix[i, col]) < BIG_COST / 2.0):
                app_dist, pos_dev, cost = edge_cache[(i, col)]
                det = dets[col]
                frag.detections.append(det)
                frag.matches.append(FrameMatch(
                    frame=frame, det_id=det.det_id,
                    app_distance=app_dist, pos_deviation=pos_dev, cost=cost))
                _update_fragment_state(frag, recent_k)
                matched_cols.add(col)
                new_active.append(frag)
            else:
                frag.pending = True
                frag.miss_count = 1
                pending.append(frag)

        for j, det in enumerate(dets):
            if j not in matched_cols:
                frag = Fragment(
                    frag_index=len(fragments),
                    detections=[det],
                    matches=[],
                    last_frame=det.frame,
                    last_center=det.center.copy(),
                    velocity=np.zeros(2),
                    ref_feature=det.feature.copy(),
                    segment_id=current_segment,
                )
                _update_fragment_state(frag, recent_k)
                fragments.append(frag)
                new_active.append(frag)

        active = new_active

    return fragments, pending


# ---------------------------------------------------------------------------
# 第二阶段：中断恢复全局分配
# ---------------------------------------------------------------------------

def stage2_reconnect(sample: Sample, fragments: list[Fragment],
                      pending: list[Fragment],
                      config: dict[str, Any]) -> dict[str, Any]:
    app_thr = float(config["appearance_threshold"])
    pos_thr = float(config["position_threshold_px"])
    tol_miss = int(config["max_tolerated_missing_frames"])
    tol_other = int(config["max_tolerated_missing_frames_occluded_by_other"])
    recent_k = int(config["recent_feature_frames"])

    p_count = len(pending)
    q_count = len(fragments)
    edges: dict[tuple[int, int], Edge] = {}
    cost_matrix = np.full((p_count, q_count), BIG_COST, dtype=float)
    valid_matrix = np.zeros((p_count, q_count), dtype=bool)

    for row_index, row_frag in enumerate(pending):
        for col_index, col_frag in enumerate(fragments):
            candidate = col_frag.detections[0]
            reappear_frame = candidate.frame
            if col_frag.segment_id != row_frag.segment_id:
                continue  # 管段硬边界：不跨管段评估重连
            if reappear_frame <= row_frag.last_frame:
                continue  # 重现候选必须晚于片段最后有效帧

            predicted = _predicted_center(row_frag, reappear_frame)
            app_dist = cosine_distance(row_frag.ref_feature, candidate.feature)
            pos_dev = float(np.linalg.norm(predicted - candidate.center))
            cost = synthesize_cost(app_dist, pos_dev, config)

            gap_start = row_frag.last_frame + 1
            gap_end = reappear_frame - 1
            missing = max(0, gap_end - gap_start + 1)
            if gap_start <= gap_end:
                reason, overlap = _classify_gap(
                    sample, row_frag, gap_start, gap_end, config)
            else:
                reason, overlap = REASON_MISS, {
                    "max_iou": 0.0, "frame": None, "det_id": None,
                    "truth_target_id": None,
                    "overlap_iou_threshold": float(
                        config["overlap_iou_threshold"])}
            tolerance = tol_other if reason == REASON_OTHER else tol_miss
            tol_pass = missing <= tolerance
            app_pass = app_dist < app_thr
            pos_pass = pos_dev < pos_thr
            valid = app_pass and pos_pass and tol_pass

            edge = Edge(
                row_index=row_index, row_frag=row_frag, col_frag=col_frag,
                candidate=candidate, reappear_frame=reappear_frame,
                gap_start=gap_start, gap_end=gap_end, missing_frames=missing,
                app_distance=float(app_dist), pos_deviation=pos_dev,
                cost=float(cost), reason=reason, overlap=overlap,
                tolerance=tolerance, tolerance_pass=tol_pass,
                app_pass=app_pass, pos_pass=pos_pass, valid=valid)
            edges[(row_index, col_index)] = edge
            if valid:
                cost_matrix[row_index, col_index] = cost
                valid_matrix[row_index, col_index] = True

    assignment = hungarian_assignment(cost_matrix) if p_count > 0 else []
    accepted_links: list[tuple[int, int, Edge]] = []
    assigned_col_by_row: dict[int, int] = {}
    assigned_row_by_col: dict[int, int] = {}
    for row_index in range(p_count):
        col_index = assignment[row_index] if row_index < len(assignment) else -1
        if (col_index >= 0 and valid_matrix[row_index, col_index]
                and float(cost_matrix[row_index, col_index]) < BIG_COST / 2):
            edge = edges[(row_index, col_index)]
            accepted_links.append((row_index, col_index, edge))
            assigned_col_by_row[row_index] = col_index
            assigned_row_by_col[col_index] = row_index

    # 每个候选列的所有合法竞争者（用于竞争证据与“存在竞争候选”标记）
    contestants: dict[int, list[tuple[int, float]]] = {}
    for (row_index, col_index), edge in edges.items():
        if edge.valid:
            contestants.setdefault(col_index, []).append(
                (row_index, edge.cost))
    for col_index in contestants:
        contestants[col_index].sort(key=lambda item: item[1])

    return {
        "edges": edges,
        "cost_matrix": cost_matrix,
        "valid_matrix": valid_matrix,
        "assignment": assignment,
        "accepted_links": accepted_links,
        "assigned_row_by_col": assigned_row_by_col,
        "contestants": contestants,
        "recent_k": recent_k,
    }


# ---------------------------------------------------------------------------
# 合并片段为轨迹、构造输出
# ---------------------------------------------------------------------------

class _UnionFind:
    def __init__(self, size: int):
        self.parent = list(range(size))

    def find(self, x: int) -> int:
        while self.parent[x] != x:
            self.parent[x] = self.parent[self.parent[x]]
            x = self.parent[x]
        return x

    def union(self, a: int, b: int) -> None:
        ra, rb = self.find(a), self.find(b)
        if ra != rb:
            self.parent[max(ra, rb)] = min(ra, rb)


def _threshold_comparison(value: float, threshold: float, passed: bool,
                          op: str = "<") -> dict[str, Any]:
    return {
        "value": round(float(value), 6),
        "threshold": round(float(threshold), 6),
        "operator": op,
        "pass": bool(passed),
        "expression": f"{value:.4f} {op} {threshold:.4f} -> "
                     f"{'通过' if passed else '不通过'}",
    }


def build_trajectories(sample: Sample,
                       config: dict[str, Any]) -> list[dict[str, Any]]:
    fragments, pending = stage1_frame_association(sample, config)
    recovery = stage2_reconnect(sample, fragments, pending, config)
    edges: dict[tuple[int, int], Edge] = recovery["edges"]
    accepted_links = recovery["accepted_links"]
    assigned_row_by_col = recovery["assigned_row_by_col"]
    contestants = recovery["contestants"]

    union = _UnionFind(len(fragments))
    link_by_row: dict[int, tuple[int, Edge]] = {}
    for row_index, col_index, edge in accepted_links:
        union.union(edge.row_frag.frag_index, edge.col_frag.frag_index)
        link_by_row[row_index] = (col_index, edge)

    components: dict[int, list[int]] = {}
    for frag in fragments:
        root = union.find(frag.frag_index)
        components.setdefault(root, []).append(frag.frag_index)

    ordered_roots = sorted(
        components.keys(),
        key=lambda root: (
            min(fragments[i].detections[0].frame for i in components[root]),
            min(components[root])))

    track_id_by_frag: dict[int, str] = {}
    for order, root in enumerate(ordered_roots, start=1):
        track_id = f"TRK-{order:04d}"
        for frag_index in components[root]:
            track_id_by_frag[frag_index] = track_id

    det_to_track: dict[str, str] = {}
    for frag in fragments:
        tid = track_id_by_frag[frag.frag_index]
        for det in frag.detections:
            det_to_track[det.det_id] = tid

    app_thr = float(config["appearance_threshold"])
    pos_thr = float(config["position_threshold_px"])
    review_thr = float(config["review_confidence_threshold"])

    trajectories: list[dict[str, Any]] = []
    link_occ_map: dict[tuple[int, int], str] = {}
    for order, root in enumerate(ordered_roots, start=1):
        member_indices = sorted(components[root])
        member_frags = [fragments[i] for i in member_indices]
        track_id = f"TRK-{order:04d}"

        all_dets = sorted(
            (det for frag in member_frags for det in frag.detections),
            key=lambda d: (d.frame, d.det_id))
        first_frame = all_dets[0].frame
        last_frame = all_dets[-1].frame
        segment_id = sample.frame_segment.get(first_frame, "SEG-00")

        metric_records: list[dict[str, Any]] = []
        for frag in member_frags:
            for match in frag.matches:
                metric_records.append({
                    "frame": match.frame,
                    "det_id": match.det_id,
                    "appearance_distance": round(match.app_distance, 6),
                    "position_deviation_px": round(match.pos_deviation, 4),
                    "cost": round(match.cost, 6),
                    "match_type": match.kind,
                })

        occlusions: list[dict[str, Any]] = []
        competition_track_ids: set[str] = set()
        occ_number = 0

        def resolve_track(det_id: str | None) -> str | None:
            return det_to_track.get(det_id) if det_id else None

        # 已接受的重连链接 -> 闭合遮挡记录
        for row_index, (col_index, edge) in link_by_row.items():
            if edge.row_frag.frag_index not in member_indices:
                continue
            occ_number += 1
            competing: list[dict[str, Any]] = []
            for other_row, other_cost in contestants.get(col_index, []):
                if other_row == row_index:
                    continue
                other_frag = pending[other_row]
                other_tid = track_id_by_frag.get(other_frag.frag_index)
                winner_row = assigned_row_by_col.get(col_index)
                other_edge = edges.get((other_row, col_index))
                competing.append({
                    "track_id": other_tid,
                    "fragment_id": f"F{other_frag.frag_index + 1:04d}",
                    "cost": round(float(other_cost), 6),
                    "appearance_distance": (
                        round(other_edge.app_distance, 6)
                        if other_edge else None),
                    "position_deviation_px": (
                        round(other_edge.pos_deviation, 4)
                        if other_edge else None),
                    "appearance_check_pass": (
                        other_edge.app_pass if other_edge else None),
                    "position_check_pass": (
                        other_edge.pos_pass if other_edge else None),
                    "tolerance_pass": (
                        other_edge.tolerance_pass if other_edge else None),
                    "candidate_passes_thresholds": bool(
                        recovery["valid_matrix"][other_row, col_index]),
                    "assignment_result": (
                        "winner" if winner_row == other_row else "lost"),
                })
                if other_tid:
                    competition_track_ids.add(other_tid)

            overlap = dict(edge.overlap)
            overlap["overlap_track_id"] = resolve_track(
                overlap.get("det_id"))

            occlusions.append({
                "occlusion_id": f"{track_id}-O{occ_number:02d}",
                "start_frame": edge.gap_start,
                "end_frame": edge.gap_end,
                "missing_frames": edge.missing_frames,
                "open_ended": False,
                "reason": edge.reason,
                "reason_label": REASON_LABELS[edge.reason],
                "overlap_evidence": overlap,
                "max_tolerated_missing_frames": edge.tolerance,
                "tolerance_check": {
                    "missing_frames": edge.missing_frames,
                    "max_tolerated": edge.tolerance,
                    "pass": edge.tolerance_pass,
                    "expression": f"空帧 {edge.missing_frames} <= 容忍 "
                                  f"{edge.tolerance} -> "
                                  f"{'通过（含等号边界）' if edge.tolerance_pass else '不通过'}",
                },
                "status": "reconnected",
                "reconnect_frame": edge.reappear_frame,
                "candidate_det_id": edge.candidate.det_id,
                "reconnection_evidence": {
                    "reference": f"最近 {recovery['recent_k']} 个有效帧外观特征均值 "
                                 "+ 匀速运动模型预测位置",
                    "predicted_center": [
                        round(float(v), 2) for v in
                        _predicted_center(edge.row_frag, edge.reappear_frame)],
                    "candidate_center": [
                        round(float(v), 2) for v in edge.candidate.center],
                    "appearance_distance": round(edge.app_distance, 6),
                    "appearance_check": _threshold_comparison(
                        edge.app_distance, app_thr, edge.app_pass),
                    "position_deviation_px": round(edge.pos_deviation, 4),
                    "position_check": _threshold_comparison(
                        edge.pos_deviation, pos_thr, edge.pos_pass),
                    "weights": {
                        "appearance_weight": float(config["appearance_weight"]),
                        "position_weight": float(config["position_weight"]),
                    },
                    "cost": round(edge.cost, 6),
                    "cost_formula": "(w_app*app_cosine_distance + "
                                    "w_pos*min(pos_dev/position_threshold,1)) "
                                    "/ (w_app+w_pos)",
                    "global_assignment": "匈牙利全局最小一对一分配",
                },
                "competition": {
                    "contested": bool(competing),
                    "contestants": competing,
                    "rule": "同一候选对多条轨迹低于阈值时仅保留代价最小者",
                },
            })
            link_occ_map[(row_index, col_index)] = \
                f"{track_id}-O{occ_number:02d}"
            metric_records.append({
                "frame": edge.reappear_frame,
                "det_id": edge.candidate.det_id,
                "appearance_distance": round(edge.app_distance, 6),
                "position_deviation_px": round(edge.pos_deviation, 4),
                "cost": round(edge.cost, 6),
                "match_type": "reconnection",
            })

        # 链尾片段若仍待定 -> 未闭合遮挡记录（含拒绝 / 竞争证据）
        chain_ends = [frag for frag in member_frags
                       if frag.frag_index not in link_by_row_values(
                           link_by_row)]
        for term_frag in chain_ends:
            if not term_frag.pending:
                continue
            occ_number += 1
            row_index = next(
                ri for ri, frag in enumerate(pending)
                if frag is term_frag)
            tail_start = term_frag.last_frame + 1
            tail_end = sample.segment_end.get(
                term_frag.segment_id, sample.frame_count - 1)
            tail_missing = tail_end - tail_start + 1
            tail_reason, tail_overlap = _classify_gap(
                sample, term_frag, tail_start, tail_end, config)
            tail_overlap["overlap_track_id"] = resolve_track(
                tail_overlap.get("det_id"))

            attempts: list[dict[str, Any]] = []
            row_edges = [e for (ri, _), e in edges.items() if ri == row_index]
            row_edges.sort(key=lambda e: e.cost)
            lost_to_competition = False
            for edge in row_edges:
                col_index = edge.col_frag.frag_index
                winner_row = assigned_row_by_col.get(col_index)
                winner_track = (track_id_by_frag.get(
                    pending[winner_row].frag_index)
                    if winner_row is not None else None)
                accepted_here = (
                    link_by_row.get(row_index, (None, None))[0]
                    if row_index in link_by_row else None) == col_index
                conclusion, conclusion_reason = _rejection_conclusion(
                    edge, accepted_here, winner_track, config)
                if conclusion_reason == "competition_lost":
                    lost_to_competition = True
                    if winner_track:
                        competition_track_ids.add(winner_track)
                comp_other = []
                if edge.valid:
                    for other_row, other_cost in contestants.get(col_index, []):
                        if other_row == row_index:
                            continue
                        other_tid = track_id_by_frag.get(
                            pending[other_row].frag_index)
                        if other_tid:
                            competition_track_ids.add(other_tid)
                        comp_other.append({
                            "track_id": other_tid,
                            "cost": round(float(other_cost), 6)})
                attempts.append({
                    "candidate_det_id": edge.candidate.det_id,
                    "candidate_frame": edge.reappear_frame,
                    "candidate_track_id": track_id_by_frag.get(
                        edge.col_frag.frag_index),
                    "appearance_distance": round(edge.app_distance, 6),
                    "appearance_check": _threshold_comparison(
                        edge.app_distance, app_thr, edge.app_pass),
                    "position_deviation_px": round(edge.pos_deviation, 4),
                    "position_check": _threshold_comparison(
                        edge.pos_deviation, pos_thr, edge.pos_pass),
                    "gap_missing_frames": edge.missing_frames,
                    "tolerance": edge.tolerance,
                    "tolerance_check_pass": edge.tolerance_pass,
                    "cost": round(edge.cost, 6),
                    "all_checks_pass": edge.valid,
                    "global_assignment_accepted": bool(accepted_here),
                    "assigned_winner_track_id": winner_track,
                    "competing_tracks": comp_other,
                    "conclusion": conclusion,
                })

            if lost_to_competition:
                status = "interrupted_competition"
                status_label = "保持中断：存在竞争候选"
            elif row_edges and any(not e.valid for e in row_edges):
                status = "not_reconnected_threshold"
                status_label = "重连被拒绝：阈值/容忍度不满足"
            else:
                status = "open_ended_no_candidate"
                status_label = "遮挡延续至序列末尾且无重现候选"

            occlusions.append({
                "occlusion_id": f"{track_id}-O{occ_number:02d}",
                "start_frame": tail_start,
                "end_frame": tail_end,
                "missing_frames": tail_missing,
                "open_ended": True,
                "reason": tail_reason,
                "reason_label": REASON_LABELS[tail_reason],
                "overlap_evidence": tail_overlap,
                "status": status,
                "status_label": status_label,
                "recovery_attempts": attempts,
                "competing_track_ids": sorted(competition_track_ids),
                "note": "该片段在第一阶段后仍为待定状态；下列候选评估记录"
                        "了阈值比较与全局分配结果",
            })

        occlusions.sort(key=lambda o: o["start_frame"])
        metric_records.sort(key=lambda r: (r["frame"], r["det_id"]))

        mean_app = float(np.mean([r["appearance_distance"]
                                  for r in metric_records])) if metric_records else 0.0
        mean_pos = float(np.mean([r["position_deviation_px"]
                                  for r in metric_records])) if metric_records else 0.0
        total_missing = sum(int(o["missing_frames"]) for o in occlusions)
        span = max(1, last_frame - first_frame + 1)
        occlusion_ratio_raw = total_missing / span
        occlusion_ratio = min(1.0, occlusion_ratio_raw)
        competition_flag = bool(competition_track_ids) or any(
            o.get("competition", {}).get("contested")
            or o.get("status") == "interrupted_competition"
            for o in occlusions)

        w_app_c = float(config["confidence_appearance_weight"])
        w_pos_c = float(config["confidence_position_weight"])
        w_occ_c = float(config["confidence_occlusion_weight"])
        w_comp_c = float(config["confidence_competition_weight"])
        app_score = float(np.clip(1.0 - mean_app / app_thr, 0.0, 1.0))
        pos_score = float(np.clip(1.0 - mean_pos / pos_thr, 0.0, 1.0))
        occ_score = float(1.0 - occlusion_ratio)
        comp_score = float(config["competition_score"]) if competition_flag else 1.0
        confidence = float(
            w_app_c * app_score + w_pos_c * pos_score
            + w_occ_c * occ_score + w_comp_c * comp_score)
        needs_review = confidence < review_thr

        trajectories.append({
            "track_id": track_id,
            "segment_id": segment_id,
            "first_frame": first_frame,
            "last_frame": last_frame,
            "first_det_id": all_dets[0].det_id,
            "last_det_id": all_dets[-1].det_id,
            "detection_count": len(all_dets),
            "detection_ids": [d.det_id for d in all_dets],
            "fragment_ids": [f"F{f.frag_index + 1:04d}" for f in member_frags],
            "occlusion_count": len(occlusions),
            "confidence": round(confidence, 4),
            "needs_review": bool(needs_review),
            "confidence_detail": {
                "mean_appearance_distance": round(mean_app, 6),
                "mean_position_deviation_px": round(mean_pos, 4),
                "occlusion_duration_ratio": round(occlusion_ratio_raw, 4),
                "occlusion_ratio_capped": round(occlusion_ratio, 4),
                "competition_occurred": competition_flag,
                "scores": {
                    "appearance_score": round(app_score, 4),
                    "position_score": round(pos_score, 4),
                    "occlusion_score": round(occ_score, 4),
                    "competition_score": comp_score,
                },
                "weights": {
                    "appearance": w_app_c, "position": w_pos_c,
                    "occlusion": w_occ_c, "competition": w_comp_c,
                },
                "formula": "conf = w_app*(1-mean_app/app_thr) + "
                          "w_pos*(1-mean_pos/pos_thr) + "
                          "w_occ*(1-min(1,total_missing/span)) + "
                          "w_comp*(comp_score if competition else 1)",
                "review_threshold": review_thr,
            },
            "competing_track_ids": sorted(competition_track_ids),
            "associations": metric_records,
            "occlusions": occlusions,
        })

    # 镜头边界清单的可追溯标注：记录每个遮挡区间是否跨越镜头切换帧
    shot_frames = sorted(
        int(boundary.get("frame", -1)) for boundary in sample.shot_boundaries)
    for traj in trajectories:
        crossed: list[int] = []
        for occ in traj["occlusions"]:
            hits = [frame for frame in shot_frames
                    if int(occ["start_frame"]) <= frame
                    <= int(occ["end_frame"])]
            occ["shot_boundary_frames_in_interval"] = hits
            occ["crosses_shot_boundary"] = bool(hits)
            crossed.extend(hits)
        traj["shot_boundary_frames_crossed"] = sorted(set(crossed))

    audit = _build_reconnection_audit(
        sample, config, fragments, pending, recovery,
        track_id_by_frag, link_occ_map)
    return trajectories, audit


def _build_reconnection_audit(
        sample: Sample, config: dict[str, Any],
        fragments: list[Fragment], pending: list[Fragment],
        recovery: dict[str, Any],
        track_id_by_frag: dict[int, str],
        link_occ_map: dict[tuple[int, int], str]) -> dict[str, Any]:
    """汇总第二阶段全部候选边、阈值比较与匈牙利指派，供边界行为核对。"""
    app_thr = float(config["appearance_threshold"])
    pos_thr = float(config["position_threshold_px"])
    edges: dict[tuple[int, int], Edge] = recovery["edges"]

    evaluations = []
    for (row_index, col_index), edge in sorted(
            edges.items(), key=lambda kv: (kv[0][0], kv[0][1])):
        evaluations.append({
            "row_fragment_id": f"F{edge.row_frag.frag_index + 1:04d}",
            "row_track_id": track_id_by_frag.get(edge.row_frag.frag_index),
            "col_fragment_id": f"F{edge.col_frag.frag_index + 1:04d}",
            "col_track_id": track_id_by_frag.get(edge.col_frag.frag_index),
            "candidate_det_id": edge.candidate.det_id,
            "candidate_frame": edge.reappear_frame,
            "gap_start_frame": edge.gap_start,
            "gap_end_frame": edge.gap_end,
            "missing_frames": edge.missing_frames,
            "interruption_reason": edge.reason,
            "reason_label": REASON_LABELS[edge.reason],
            "overlap_max_iou": edge.overlap.get("max_iou"),
            "overlap_det_id": edge.overlap.get("det_id"),
            "max_tolerated_missing_frames": edge.tolerance,
            "tolerance_check_pass": edge.tolerance_pass,
            "appearance_distance": round(edge.app_distance, 6),
            "appearance_threshold": app_thr,
            "appearance_check_pass": edge.app_pass,
            "position_deviation_px": round(edge.pos_deviation, 4),
            "position_threshold_px": pos_thr,
            "position_check_pass": edge.pos_pass,
            "weighted_cost": round(edge.cost, 6),
            "edge_valid": edge.valid,
        })

    assignment_records = []
    for row_index, col_index in enumerate(recovery["assignment"]):
        if col_index is None or col_index < 0:
            continue
        edge = edges.get((row_index, col_index))
        assignment_records.append({
            "row_index": row_index,
            "col_index": col_index,
            "row_fragment_id": f"F{pending[row_index].frag_index + 1:04d}",
            "col_fragment_id": f"F{fragments[col_index].frag_index + 1:04d}",
            "selected_edge_valid": bool(edge is not None and edge.valid),
            "matrix_cost": round(
                float(recovery["cost_matrix"][row_index, col_index]), 6),
        })

    accepted = []
    for row_index, col_index, edge in recovery["accepted_links"]:
        accepted.append({
            "row_fragment_id": f"F{edge.row_frag.frag_index + 1:04d}",
            "col_fragment_id": f"F{edge.col_frag.frag_index + 1:04d}",
            "track_id": track_id_by_frag.get(edge.row_frag.frag_index),
            "occlusion_id": link_occ_map.get((row_index, col_index)),
            "reconnect_frame": edge.reappear_frame,
            "candidate_det_id": edge.candidate.det_id,
            "cost": round(edge.cost, 6),
        })

    return {
        "schema": "pipe-tracker.reconnection_audit/v1",
        "assignment_algorithm": "匈牙利算法（全局最小代价一对一指派）",
        "thresholds": {
            "appearance_threshold": app_thr,
            "position_threshold_px": pos_thr,
            "appearance_weight": float(config["appearance_weight"]),
            "position_weight": float(config["position_weight"]),
            "overlap_iou_threshold": float(config["overlap_iou_threshold"]),
            "max_tolerated_missing_frames_missed": int(
                config["max_tolerated_missing_frames"]),
            "max_tolerated_missing_frames_occluded_by_other": int(
                config["max_tolerated_missing_frames_occluded_by_other"]),
        },
        "pending_fragments": [
            {
                "row_index": index,
                "fragment_id": f"F{frag.frag_index + 1:04d}",
                "track_id": track_id_by_frag.get(frag.frag_index),
                "segment_id": frag.segment_id,
                "last_valid_frame": frag.last_frame,
                "accumulated_miss_count": frag.miss_count,
            }
            for index, frag in enumerate(pending)
        ],
        "candidate_fragments": [
            {
                "col_index": index,
                "fragment_id": f"F{frag.frag_index + 1:04d}",
                "track_id": track_id_by_frag.get(frag.frag_index),
                "segment_id": frag.segment_id,
                "first_frame": frag.detections[0].frame,
                "candidate_det_id": frag.detections[0].det_id,
            }
            for index, frag in enumerate(fragments)
        ],
        "evaluations": evaluations,
        "hungarian_assignment": assignment_records,
        "accepted_links": accepted,
    }


def link_by_row_values(link_by_row: dict[int, tuple[int, Edge]]) -> set[int]:
    return {edge.row_frag.frag_index for _, (_, edge) in link_by_row.items()}


def _rejection_conclusion(edge: Edge, accepted_here: bool,
                           winner_track: str | None,
                           config: dict[str, Any]) -> tuple[str, str]:
    """给出候选评估的明确结论文案与原因码。"""
    if accepted_here:
        return "reconnected", "reconnected"
    if edge.valid and winner_track is not None:
        return (f"rejected:competition_lost（候选已按全局最小代价分配给 "
                f"{winner_track}，本轨迹保持中断并标记存在竞争候选）"), \
            "competition_lost"
    failed = []
    if not edge.app_pass:
        failed.append(f"外观距离 {edge.app_distance:.4f} >= 阈值 "
                      f"{float(config['appearance_threshold']):.2f}")
    if not edge.pos_pass:
        failed.append(f"位置偏差 {edge.pos_deviation:.2f}px >= 阈值 "
                      f"{float(config['position_threshold_px']):.1f}px")
    if not edge.tolerance_pass:
        failed.append(f"空帧 {edge.missing_frames} > 容忍 {edge.tolerance}")
    if failed:
        return ("rejected:threshold_exceeded（" + "；".join(failed) + "）"), \
            "threshold_exceeded"
    return "rejected:no_valid_global_assignment", "unassigned"


# ---------------------------------------------------------------------------
# 复核清单
# ---------------------------------------------------------------------------

def build_review_list(trajectories: list[dict[str, Any]],
                      config: dict[str, Any]) -> dict[str, Any]:
    threshold = float(config["review_confidence_threshold"])
    items: list[dict[str, Any]] = []
    for traj in trajectories:
        if not traj["needs_review"]:
            continue
        reasons = [f"置信度 {traj['confidence']:.4f} 低于复核阈值 {threshold:.2f}"]
        occlusion_brief = []
        evidence_brief = []
        competing: set[str] = set(traj.get("competing_track_ids", []))
        for occ in traj["occlusions"]:
            occlusion_brief.append({
                "occlusion_id": occ["occlusion_id"],
                "start_frame": occ["start_frame"],
                "end_frame": occ["end_frame"],
                "open_ended": occ.get("open_ended", False),
                "reason": occ["reason"],
                "reason_label": occ["reason_label"],
                "status": occ["status"],
                "status_label": occ.get("status_label", occ["status"]),
            })
            if occ["status"] == "reconnected":
                ev = occ.get("reconnection_evidence", {})
                evidence_brief.append({
                    "occlusion_id": occ["occlusion_id"],
                    "reconnect_frame": occ.get("reconnect_frame"),
                    "candidate_det_id": occ.get("candidate_det_id"),
                    "appearance_distance": ev.get("appearance_distance"),
                    "appearance_check": ev.get("appearance_check"),
                    "position_deviation_px": ev.get("position_deviation_px"),
                    "position_check": ev.get("position_check"),
                    "cost": ev.get("cost"),
                })
                for contestant in occ.get("competition", {}).get("contestants", []):
                    if contestant.get("track_id"):
                        competing.add(contestant["track_id"])
            for attempt in occ.get("recovery_attempts", []):
                evidence_brief.append({
                    "occlusion_id": occ["occlusion_id"],
                    "candidate_det_id": attempt["candidate_det_id"],
                    "candidate_frame": attempt["candidate_frame"],
                    "appearance_distance": attempt["appearance_distance"],
                    "appearance_check": attempt["appearance_check"],
                    "position_deviation_px": attempt["position_deviation_px"],
                    "position_check": attempt["position_check"],
                    "cost": attempt["cost"],
                    "conclusion": attempt["conclusion"],
                    "assigned_winner_track_id":
                        attempt.get("assigned_winner_track_id"),
                })
                for comp in attempt.get("competing_tracks", []):
                    if comp.get("track_id"):
                        competing.add(comp["track_id"])
            if occ.get("status") == "interrupted_competition":
                reasons.append("遮挡重连存在竞争候选，本轨迹未获得候选")
            if occ.get("status") == "not_reconnected_threshold":
                reasons.append("重现候选未通过外观/位置/容忍阈值，未重连")
            if occ.get("open_ended") and occ["status"] == "open_ended_no_candidate":
                reasons.append("遮挡延续至序列末尾且无满足条件的重现候选")
        if competing:
            reasons.append("涉及竞争轨迹: " + ", ".join(sorted(competing)))

        items.append({
            "track_id": traj["track_id"],
            "segment_id": traj["segment_id"],
            "confidence": traj["confidence"],
            "review_confidence_threshold": threshold,
            "review_reasons": reasons,
            "occlusion_intervals": occlusion_brief,
            "reconnection_evidence": evidence_brief,
            "competing_track_ids": sorted(competing),
            "first_frame": traj["first_frame"],
            "last_frame": traj["last_frame"],
            "suggested_action": "请巡检员对照输出目录样本 frames/ 中对应前后帧"
                                "影像，确认遮挡前后是否为同一缺陷，并核定缺陷计数",
        })
    return {
        "schema": "pipe-tracker.review_list/v1",
        "sample_id": None,  # 由 CLI 填充
        "review_confidence_threshold": threshold,
        "review_item_count": len(items),
        "review_items": items,
    }


# ---------------------------------------------------------------------------
# 计数核对报告（含内嵌真值 reconciliation）
# ---------------------------------------------------------------------------

def build_count_report(sample: Sample,
                        trajectories: list[dict[str, Any]],
                        config: dict[str, Any]) -> dict[str, Any]:
    segment_totals: dict[str, list[str]] = {}
    defect_list: list[dict[str, Any]] = []
    for traj in trajectories:
        sid = traj["segment_id"]
        segment_totals.setdefault(sid, []).append(traj["track_id"])
        defect_list.append({
            "track_id": traj["track_id"],
            "segment_id": sid,
            "first_frame": traj["first_frame"],
            "last_frame": traj["last_frame"],
            "detection_count": traj["detection_count"],
            "occlusion_count": traj["occlusion_count"],
            "confidence": traj["confidence"],
            "needs_review": traj["needs_review"],
            "occlusions": [
                {
                    "occlusion_id": o["occlusion_id"],
                    "start_frame": o["start_frame"],
                    "end_frame": o["end_frame"],
                    "open_ended": o.get("open_ended", False),
                    "missing_frames": o["missing_frames"],
                    "reason": o["reason"],
                    "reason_label": o["reason_label"],
                    "status": o["status"],
                    "reconnected": o["status"] == "reconnected",
                    "reconnect_frame": o.get("reconnect_frame"),
                }
                for o in traj["occlusions"]
            ],
        })

    segment_blocks = []
    truth_segments = {s["segment_id"]: s for s in
                      (sample.ground_truth or {}).get("segments", [])}
    all_segment_ids = sorted(set(segment_totals) | set(truth_segments))
    for sid in all_segment_ids:
        track_ids = segment_totals.get(sid, [])
        truth_count = None
        if sample.ground_truth:
            truth_count = sum(
                1 for t in sample.ground_truth.get("targets", [])
                if t.get("segment_id") == sid)
        segment_blocks.append({
            "segment_id": sid,
            "track_count": len(track_ids),
            "track_ids": track_ids,
            "truth_target_count": truth_count,
            "count_match": (truth_count == len(track_ids))
                           if truth_count is not None else None,
        })

    reconciliation = _reconcile_truth(sample, trajectories)

    return {
        "schema": "pipe-tracker.count_report/v1",
        "sample_id": sample.meta.get("sample_id", sample.sample_dir.name),
        "sample_dir": str(sample.sample_dir),
        "frame_count": sample.frame_count,
        "config_used": config,
        "shot_boundaries": sample.shot_boundaries,
        "total_defect_targets_by_trajectory": len(trajectories),
        "segment_count": len(all_segment_ids),
        "defect_count_by_segment": segment_blocks,
        "defect_count_list": defect_list,
        "truth_reconciliation": reconciliation,
    }


def _reconcile_truth(sample: Sample,
                     trajectories: list[dict[str, Any]]) -> dict[str, Any]:
    if not sample.ground_truth:
        return {"available": False, "note": "样本未提供 ground_truth.json"}

    truth_targets = sample.ground_truth.get("targets", [])
    track_label_counts: dict[str, Counter] = {}
    for traj in trajectories:
        counts: Counter = Counter()
        for det_id in traj["detection_ids"]:
            det = sample.detections_by_id.get(det_id)
            if det is not None and det.truth_target_id:
                counts[det.truth_target_id] += 1
        track_label_counts[traj["track_id"]] = counts

    truth_to_tracks: dict[str, list[dict[str, Any]]] = {
        t["target_id"]: [] for t in truth_targets}
    track_matches = []
    for traj in trajectories:
        counts = track_label_counts[traj["track_id"]]
        total = sum(counts.values())
        if counts:
            majority, majority_count = counts.most_common(1)[0]
            match_entry = {
                "track_id": traj["track_id"],
                "majority_truth_target_id": majority,
                "labeled_detections": total,
                "majority_labeled_detections": majority_count,
                "agreement_ratio": round(majority_count / total, 4) if total else 0.0,
                "label_distribution": dict(counts),
            }
            track_matches.append(match_entry)
            for truth_id, label_count in counts.items():
                if truth_id in truth_to_tracks:
                    truth_to_tracks[truth_id].append({
                        "track_id": traj["track_id"],
                        "labeled_detections": label_count,
                    })

    duplicate_counts = []
    missing_truth_targets = []
    occlusion_checks = []
    for truth in truth_targets:
        tid = truth["target_id"]
        mapped = truth_to_tracks.get(tid, [])
        mapped_track_ids = [m["track_id"] for m in mapped]
        if len(mapped_track_ids) > 1:
            duplicate_counts.append({
                "truth_target_id": tid,
                "truth_defect_type": truth.get("defect_type"),
                "duplicate_track_ids": mapped_track_ids,
                "track_count": len(mapped_track_ids),
                "detail": "同一真值目标被恢复为多条轨迹，属于重复计数",
            })
        if not mapped_track_ids:
            missing_truth_targets.append({
                "truth_target_id": tid,
                "truth_defect_type": truth.get("defect_type"),
                "segment_id": truth.get("segment_id"),
                "detail": "没有任何轨迹的候选携带该真值标识，属于漏计",
            })

        for occ in truth.get("occlusions", []):
            check = _check_occlusion_against_tracks(
                occ, mapped_track_ids, trajectories, tid)
            occlusion_checks.append(check)

    unmatched_tracks = [
        traj["track_id"] for traj in trajectories
        if not track_label_counts[traj["track_id"]]
    ]

    segment_checks = []
    for seg in sample.ground_truth.get("segments", []):
        sid = seg["segment_id"]
        truth_n = sum(1 for t in truth_targets if t.get("segment_id") == sid)
        tool_n = sum(1 for traj in trajectories if traj["segment_id"] == sid)
        segment_checks.append({
            "segment_id": sid,
            "truth_target_count": truth_n,
            "trajectory_count": tool_n,
            "match": truth_n == tool_n,
        })

    duplicates_ok = not duplicate_counts
    missing_ok = not missing_truth_targets
    segments_ok = all(item["match"] for item in segment_checks)
    return {
        "available": True,
        "mapping_basis": "生成器在每条候选中内嵌 truth_target_id，"
                         "按轨迹包含候选的真值标签多数/分布映射",
        "track_truth_matches": track_matches,
        "truth_to_tracks": truth_to_tracks,
        "duplicate_counts": duplicate_counts,
        "missing_truth_targets": missing_truth_targets,
        "unmatched_tracks": unmatched_tracks,
        "occlusion_checks": occlusion_checks,
        "segment_count_checks": segment_checks,
        "summary": {
            "truth_target_count": len(truth_targets),
            "trajectory_count": len(trajectories),
            "duplicate_truth_targets": len(duplicate_counts),
            "missing_truth_targets": len(missing_truth_targets),
            "segment_counts_match": segments_ok,
            "counts_consistent": duplicates_ok and missing_ok and segments_ok,
        },
    }


def _check_occlusion_against_tracks(occ: dict[str, Any],
                                    mapped_track_ids: list[str],
                                    trajectories: list[dict[str, Any]],
                                    truth_target_id: str) -> dict[str, Any]:
    start = int(occ["start_frame"])
    end = int(occ["end_frame"])
    matched = []
    for tid in mapped_track_ids:
        traj = next((t for t in trajectories if t["track_id"] == tid), None)
        if traj is None:
            continue
        for tool_occ in traj["occlusions"]:
            interval_hit = (tool_occ["start_frame"] == start
                            and (tool_occ["end_frame"] == end
                                 or tool_occ.get("open_ended")))
            reconnect_hit = (tool_occ["status"] == "reconnected"
                             and tool_occ.get("reconnect_frame") == end + 1)
            attempt_hit = any(
                a.get("candidate_frame") == end + 1
                for a in tool_occ.get("recovery_attempts", []))
            if interval_hit or reconnect_hit or attempt_hit:
                matched.append({
                    "track_id": tid,
                    "tool_occlusion_id": tool_occ["occlusion_id"],
                    "tool_interval": [tool_occ["start_frame"],
                                      tool_occ["end_frame"]],
                    "tool_open_ended": tool_occ.get("open_ended", False),
                    "tool_reason": tool_occ["reason"],
                    "status": tool_occ["status"],
                    "interval_exact_match": (
                        tool_occ["start_frame"] == start
                        and tool_occ["end_frame"] == end),
                    "reconnected_as_truth": reconnect_hit,
                    "recovery_attempt_at_expected_frame": attempt_hit,
                })
    return {
        "truth_target_id": truth_target_id,
        "truth_interval": [start, end],
        "truth_reason": occ.get("reason"),
        "truth_by_target_id": occ.get("by_target_id"),
        "matched_tool_occlusions": matched,
        "has_match": bool(matched),
    }
