"""固定种子的内窥影像样本生成器。

运行 ``python -m pipe_tracker.generator --output-dir data/samples`` 后，
在每个样本目录产出：

- ``meta.json``：样本元信息、种子、分辨率、特征维度、管段与构造用例期望；
- ``frames.json``：帧序列清单（帧号、时间戳、所属管段、PGM 影像路径）；
- ``frames/frame_XXXX.pgm``：纯 NumPy 渲染的灰度内窥帧序列；
- ``detections.json``：逐帧候选框、分数、外观特征向量及内嵌真值目标标识；
- ``shot_boundaries.json``：镜头边界清单；
- ``ground_truth.json``：内嵌目标标识与遮挡真值（起止帧、原因、关联目标）。

生成五个样本：

- ``sample_main``：主样本，2 个管段、7 个缺陷目标、多种遮挡原因与时长；
- ``case_exact_tolerance``：中断空帧数恰好等于最大容忍帧数（边界等式）；
- ``case_appearance_drift``：遮挡后外观明显漂移，应拒绝重连并新建轨迹；
- ``case_crossing``：多目标交叉后重现，需全局一对一正确重连；
- ``case_competition``：一个重现候选同时满足两条待定轨迹，竞争分配。

所有随机数均来自固定种子（``numpy.random.default_rng`` 与
``random.Random`` 分别派生），重复运行产物一致。
"""

from __future__ import annotations

import argparse
import json
import random
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import numpy as np

from .config import DEFAULT_CONFIG

WIDTH = 640
HEIGHT = 480
FEATURE_DIM = 16


# ---------------------------------------------------------------------------
# 小工具
# ---------------------------------------------------------------------------

def cosine_distance(a: np.ndarray, b: np.ndarray) -> float:
    na = float(np.linalg.norm(a))
    nb = float(np.linalg.norm(b))
    if na == 0.0 or nb == 0.0:
        return 1.0
    return float(1.0 - np.dot(a, b) / (na * nb))


def _unit(vector: np.ndarray) -> np.ndarray:
    norm = float(np.linalg.norm(vector))
    return vector / norm if norm > 0 else vector


def write_pgm(path: Path, image: np.ndarray) -> None:
    """以二进制 P5 PGM 写出 uint8 灰度图（仅依赖 NumPy）。"""
    image = np.clip(image, 0, 255).astype(np.uint8)
    header = f"P5\n{image.shape[1]} {image.shape[0]}\n255\n".encode("ascii")
    path.write_bytes(header + image.tobytes())


def _draw_ellipse(img: np.ndarray, cx: float, cy: float, rx: float, ry: float,
                  value: int) -> None:
    h, w = img.shape
    x0 = max(0, int(np.floor(cx - rx - 1)))
    x1 = min(w, int(np.ceil(cx + rx + 2)))
    y0 = max(0, int(np.floor(cy - ry - 1)))
    y1 = min(h, int(np.ceil(cy + ry + 2)))
    if x1 <= x0 or y1 <= y0:
        return
    yy, xx = np.mgrid[y0:y1, x0:x1]
    mask = (((xx - cx) / max(rx, 0.5)) ** 2 +
            ((yy - cy) / max(ry, 0.5)) ** 2) <= 1.0
    region = img[y0:y1, x0:x1]
    region[mask] = np.uint8(value)


def _draw_ellipse_ring(img: np.ndarray, cx: float, cy: float, rx: float,
                       ry: float, value: int, inner: float = 0.82) -> None:
    h, w = img.shape
    x0 = max(0, int(np.floor(cx - rx - 1)))
    x1 = min(w, int(np.ceil(cx + rx + 2)))
    y0 = max(0, int(np.floor(cy - ry - 1)))
    y1 = min(h, int(np.ceil(cy + ry + 2)))
    if x1 <= x0 or y1 <= y0:
        return
    yy, xx = np.mgrid[y0:y1, x0:x1]
    ratio = (((xx - cx) / max(rx, 0.5)) ** 2 +
             ((yy - cy) / max(ry, 0.5)) ** 2)
    mask = (ratio <= 1.0) & (ratio >= inner ** 2)
    img[y0:y1, x0:x1][mask] = np.uint8(value)


def _draw_line(img: np.ndarray, x0: float, y0: float, x1: float, y1: float,
               value: int, thickness: int = 2) -> None:
    length = float(np.hypot(x1 - x0, y1 - y0))
    steps = max(1, int(length / 0.6))
    radius = max(0, thickness // 2)
    for k in range(steps + 1):
        ratio = k / steps
        x = x0 + (x1 - x0) * ratio
        y = y0 + (y1 - y0) * ratio
        _draw_ellipse(img, x, y, radius + 0.4, radius + 0.4, value)


def _draw_rect(img: np.ndarray, x: float, y: float, w: float, h: float,
               value: int) -> None:
    h_img, w_img = img.shape
    x0 = max(0, int(round(x))); y0 = max(0, int(round(y)))
    x1 = min(w_img, int(round(x + w))); y1 = min(h_img, int(round(y + h)))
    if x1 > x0 and y1 > y0:
        img[y0:y1, x0:x1] = np.uint8(value)


# ---------------------------------------------------------------------------
# 场景数据结构
# ---------------------------------------------------------------------------

@dataclass
class OcclusionSpec:
    start: int
    end: int
    reason: str  # missed_or_no_candidate | occluded_by_other
    by_target_id: str | None = None
    note: str = ""


@dataclass
class TargetSpec:
    target_id: str
    segment_id: str
    defect_type: str
    start_frame: int
    end_frame: int
    center_start: tuple[float, float]
    velocity: tuple[float, float]
    bbox_wh: tuple[float, float]
    base_feature: np.ndarray
    feature_noise_sigma: float = 0.05
    occlusions: list[OcclusionSpec] = field(default_factory=list)
    drift_magnitude: float = 0.0
    drift_direction: np.ndarray | None = None

    def center_at(self, frame: int) -> tuple[float, float]:
        dt = frame - self.start_frame
        return (
            self.center_start[0] + self.velocity[0] * dt,
            self.center_start[1] + self.velocity[1] * dt,
        )

    def is_occluded(self, frame: int) -> OcclusionSpec | None:
        for occ in self.occlusions:
            if occ.start <= frame <= occ.end:
                return occ
        return None

    def is_present(self, frame: int) -> bool:
        if not (self.start_frame <= frame <= self.end_frame):
            return False
        return self.is_occluded(frame) is None


class SampleBuilder:
    """按场景描述生成一个样本目录的全部产物。"""

    def __init__(self, sample_id: str, title: str, seed: int,
                 frame_count: int, case_kind: str,
                 expectations: list[dict[str, Any]]):
        self.sample_id = sample_id
        self.title = title
        self.seed = seed
        self.frame_count = frame_count
        self.case_kind = case_kind
        self.expectations = expectations
        self.rng = np.random.default_rng(seed)
        self.py_rng = random.Random(seed)
        self.targets: list[TargetSpec] = []
        self.segments: list[dict[str, Any]] = []
        self.shot_boundaries: list[dict[str, Any]] = []
        self._bases: list[np.ndarray] = []

    def add_segment(self, segment_id: str, start_frame: int, end_frame: int) -> None:
        self.segments.append({
            "segment_id": segment_id,
            "start_frame": start_frame,
            "end_frame": end_frame,
        })

    def add_shot_boundary(self, frame: int, shot_id: str) -> None:
        self.shot_boundaries.append({
            "frame": frame,
            "shot_id": shot_id,
            "boundary_type": "cut",
            "note": "内窥镜头切换/镜头边界",
        })

    def new_base_feature(self, min_cosine_distance: float = 0.5) -> np.ndarray:
        """生成与已有基向量保持角度间隔的单位外观向量。"""
        for _ in range(200):
            candidate = _unit(self.rng.normal(size=FEATURE_DIM))
            if all(cosine_distance(candidate, base) >= min_cosine_distance
                   for base in self._bases):
                self._bases.append(candidate)
                return candidate
        candidate = _unit(self.rng.normal(size=FEATURE_DIM))
        self._bases.append(candidate)
        return candidate

    def similar_base_feature(self, reference_index: int,
                              offset: float = 0.55) -> np.ndarray:
        """生成与指定基向量相近但可区分的外观向量（用于交叉/竞争样本）。"""
        ref = self._bases[reference_index]
        direction = self.rng.normal(size=FEATURE_DIM)
        direction = direction - np.dot(direction, ref) * ref
        direction = _unit(direction)
        base = _unit(ref + offset * direction)
        self._bases.append(base)
        return base

    def add_target(self, **kwargs: Any) -> TargetSpec:
        if "base_feature" not in kwargs:
            kwargs["base_feature"] = self.new_base_feature()
        if kwargs.get("drift_magnitude", 0.0) > 0 and kwargs.get(
                "drift_direction") is None:
            direction = self.rng.normal(size=FEATURE_DIM)
            direction = direction - np.dot(direction, kwargs["base_feature"]) * \
                kwargs["base_feature"]
            kwargs["drift_direction"] = _unit(direction)
        target = TargetSpec(**kwargs)
        self.targets.append(target)
        return target

    # -- 生成检测与特征 -----------------------------------------------------

    def _feature_at(self, target: TargetSpec, frame: int) -> np.ndarray:
        feature = target.base_feature.copy()
        if target.drift_magnitude > 0 and target.drift_direction is not None:
            drift_start = min((o.start for o in target.occlusions),
                              default=frame)
            drift_end = max((o.end for o in target.occlusions),
                            default=drift_start)
            if frame >= drift_end:
                ramp = 1.0
            elif frame > drift_start:
                ramp = (frame - drift_start) / max(1, drift_end - drift_start + 1)
            else:
                ramp = 0.0
            feature = feature + target.drift_magnitude * ramp * \
                target.drift_direction
        feature = feature + self.rng.normal(
            scale=target.feature_noise_sigma, size=FEATURE_DIM)
        return _unit(feature)

    def build_detections(self) -> list[dict[str, Any]]:
        detections: list[dict[str, Any]] = []
        for frame in range(self.frame_count):
            frame_dets: list[dict[str, Any]] = []
            for target in self.targets:
                if not target.is_present(frame):
                    continue
                cx_nom, cy_nom = target.center_at(frame)
                cx = cx_nom + float(self.rng.normal(0.0, 2.0))
                cy = cy_nom + float(self.rng.normal(0.0, 2.0))
                bw = target.bbox_wh[0] * float(
                    1.0 + self.rng.normal(0.0, 0.02))
                bh = target.bbox_wh[1] * float(
                    1.0 + self.rng.normal(0.0, 0.02))
                x = cx - bw / 2.0
                y = cy - bh / 2.0
                feature = self._feature_at(target, frame)
                score = float(np.clip(0.86 + self.rng.normal(0.0, 0.05),
                                      0.70, 0.99))
                frame_dets.append({
                    "frame": frame,
                    "bbox": [round(x, 2), round(y, 2),
                             round(bw, 2), round(bh, 2)],
                    "score": round(score, 4),
                    "feature": [round(float(v), 6) for v in feature],
                    "truth_target_id": target.target_id,
                    "_nominal_center": [cx_nom, cy_nom],
                    "_target_index": self.targets.index(target),
                })
            for idx, det in enumerate(frame_dets):
                det["det_id"] = f"f{frame:04d}-d{idx:02d}"
                det.pop("_nominal_center")
                det.pop("_target_index")
                detections.append(det)
        return detections

    # -- 遮挡原因几何自检（与追踪器同一 IoU 定义） --------------------------

    def _iou(self, box_a: tuple[float, float, float, float],
             box_b: list[float] | tuple[float, float, float, float]) -> float:
        ax, ay, aw, ah = box_a
        bx, by, bw, bh = box_b
        inter_w = max(0.0, min(ax + aw, bx + bw) - max(ax, bx))
        inter_h = max(0.0, min(ay + ah, by + bh) - max(ay, by))
        inter = inter_w * inter_h
        union = aw * ah + bw * bh - inter
        return inter / union if union > 0 else 0.0

    def validate_occlusion_geometry(self,
                                    detections: list[dict[str, Any]]) -> None:
        by_frame: dict[int, list[dict[str, Any]]] = {}
        for det in detections:
            by_frame.setdefault(det["frame"], []).append(det)
        threshold = float(DEFAULT_CONFIG["overlap_iou_threshold"])
        for target in self.targets:
            for occ in target.occlusions:
                max_iou = 0.0
                hit_det = None
                for frame in range(occ.start, occ.end + 1):
                    cx, cy = target.center_at(frame)
                    predicted_box = (
                        cx - target.bbox_wh[0] / 2,
                        cy - target.bbox_wh[1] / 2,
                        target.bbox_wh[0],
                        target.bbox_wh[1],
                    )
                    for det in by_frame.get(frame, []):
                        iou = self._iou(predicted_box, det["bbox"])
                        if iou > max_iou:
                            max_iou = iou
                            hit_det = det["det_id"]
                if occ.reason == "occluded_by_other":
                    if max_iou <= threshold:
                        raise RuntimeError(
                            f"样本 {self.sample_id} 目标 {target.target_id} "
                            f"遮挡 {occ.start}-{occ.end} 标注为被其他目标遮挡，"
                            f"但最大 IoU={max_iou:.3f} 未超过 {threshold} "
                            f"(最近候选 {hit_det})，请调整场景几何")
                elif max_iou > threshold + 0.15:
                    raise RuntimeError(
                        f"样本 {self.sample_id} 目标 {target.target_id} "
                        f"遮挡 {occ.start}-{occ.end} 标注为无候选类，"
                        f"但最大 IoU={max_iou:.3f} 过高 (最近 {hit_det})")

    # -- 帧渲染 -------------------------------------------------------------

    def _render_background(self, frame: int) -> np.ndarray:
        yy, xx = np.mgrid[0:HEIGHT, 0:WIDTH]
        radial = np.sqrt(((xx - WIDTH / 2) / (WIDTH / 2)) ** 2 +
                         ((yy - HEIGHT / 2) / (HEIGHT / 2)) ** 2)
        image = 118.0 - 42.0 * np.clip(radial, 0.0, 1.25)
        image = image + self.rng.normal(0.0, 5.0, size=(HEIGHT, WIDTH))
        # 管道接缝同心环，随帧轻微移动，模拟内窥推进
        ring_r = 150.0 + (frame * 6.0) % 260.0
        ring = (np.abs(np.sqrt((xx - WIDTH / 2) ** 2 +
                               (yy - HEIGHT / 2) ** 2) - ring_r) < 2.0)
        image[ring] -= 18.0
        return np.clip(image, 0, 255).astype(np.uint8)

    def _draw_defect(self, img: np.ndarray, target: TargetSpec,
                     box: list[float] | None, frame: int) -> None:
        if box is None:
            cx, cy = target.center_at(frame)
            bw, bh = target.bbox_wh
            x, y = cx - bw / 2, cy - bh / 2
        else:
            x, y, bw, bh = box
            cx, cy = x + bw / 2, y + bh / 2
        rnd = random.Random(f"{self.sample_id}/{target.target_id}/glyph")
        if target.defect_type == "crack":
            points = []
            px, py = x + 4, cy + rnd.uniform(-bh * 0.2, bh * 0.2)
            points.append((px, py))
            steps = 6
            for k in range(1, steps + 1):
                px = x + 4 + (bw - 8) * k / steps
                py = cy + rnd.uniform(-bh * 0.35, bh * 0.35)
                points.append((px, py))
            for a, b in zip(points[:-1], points[1:]):
                _draw_line(img, a[0], a[1], b[0], b[1], 32, thickness=3)
            for _ in range(2):
                base = points[rnd.randint(1, len(points) - 2)]
                branch_end = (base[0] + rnd.uniform(8, 20),
                              base[1] + rnd.choice([-1, 1]) *
                              rnd.uniform(6, 16))
                _draw_line(img, base[0], base[1], branch_end[0],
                           branch_end[1], 48, thickness=2)
        elif target.defect_type == "corrosion":
            _draw_ellipse(img, cx, cy, bw * 0.42, bh * 0.42, 46)
            _draw_ellipse_ring(img, cx, cy, bw * 0.46, bh * 0.46, 158)
            for _ in range(7):
                ex = cx + rnd.uniform(-bw * 0.32, bw * 0.32)
                ey = cy + rnd.uniform(-bh * 0.32, bh * 0.32)
                _draw_ellipse(img, ex, ey, rnd.uniform(3, 9),
                              rnd.uniform(2, 7), rnd.randint(30, 70))
            for _ in range(24):
                sx = int(cx + rnd.uniform(-bw * 0.4, bw * 0.4))
                sy = int(cy + rnd.uniform(-bh * 0.4, bh * 0.4))
                if 0 <= sx < WIDTH and 0 <= sy < HEIGHT:
                    img[sy, sx] = rnd.choice([20, 90, 170])
        else:  # misalignment 错口
            offset = bh * 0.28
            _draw_line(img, x + 2, cy - offset, x + bw * 0.55,
                       cy - offset, 30, thickness=5)
            _draw_line(img, x + bw * 0.45, cy + offset, x + bw - 2,
                       cy + offset, 30, thickness=5)
            _draw_line(img, x + bw * 0.5, cy - offset, x + bw * 0.5,
                       cy + offset, 30, thickness=5)
            _draw_line(img, x + 2, cy - offset - 4, x + bw * 0.55,
                       cy - offset - 4, 175, thickness=1)
            _draw_line(img, x + bw * 0.45, cy + offset + 4, x + bw - 2,
                       cy + offset + 4, 175, thickness=1)

    def _draw_occluder(self, img: np.ndarray, target: TargetSpec,
                       frame: int) -> None:
        cx, cy = target.center_at(frame)
        bw, bh = target.bbox_wh
        _draw_ellipse(img, cx, cy, bw * 0.78, bh * 0.78, 74)
        rnd = random.Random(f"{self.sample_id}/{target.target_id}/occ/{frame}")
        for _ in range(10):
            _draw_ellipse(img,
                          cx + rnd.uniform(-bw * 0.5, bw * 0.5),
                          cy + rnd.uniform(-bh * 0.5, bh * 0.5),
                          rnd.uniform(4, 14), rnd.uniform(3, 10),
                          rnd.randint(58, 92))
        for _ in range(6):
            sx = int(cx + rnd.uniform(-bw * 0.55, bw * 0.55))
            sy = int(cy + rnd.uniform(-bh * 0.55, bh * 0.55))
            if 0 <= sx < WIDTH and 0 <= sy < HEIGHT:
                img[sy, sx] = 168  # 积水反光

    def render_frames(self, out_dir: Path,
                      detections: list[dict[str, Any]]) -> list[dict[str, Any]]:
        frames_dir = out_dir / "frames"
        frames_dir.mkdir(parents=True, exist_ok=True)
        det_by_frame: dict[int, list[dict[str, Any]]] = {}
        for det in detections:
            det_by_frame.setdefault(det["frame"], []).append(det)
        segment_of_frame = {}
        for seg in self.segments:
            for frame in range(seg["start_frame"], seg["end_frame"] + 1):
                segment_of_frame[frame] = seg["segment_id"]

        frame_records: list[dict[str, Any]] = []
        for frame in range(self.frame_count):
            image = self._render_background(frame)
            # 先画遮挡物（缺失目标区域的积水/污物）
            for target in self.targets:
                if target.is_occluded(frame) is not None and \
                        not target.is_present(frame):
                    self._draw_occluder(image, target, frame)
            # 再画在场缺陷候选对应的影像内容
            for det in det_by_frame.get(frame, []):
                target = next(t for t in self.targets
                               if t.target_id == det["truth_target_id"])
                self._draw_defect(image, target, det["bbox"], frame)
            rel_path = f"frames/frame_{frame:04d}.pgm"
            write_pgm(frames_dir / f"frame_{frame:04d}.pgm", image)
            frame_records.append({
                "frame_id": frame,
                "timestamp": round(frame * 0.5, 2),
                "segment_id": segment_of_frame.get(frame,
                                                   self.segments[0]["segment_id"]
                                                   if self.segments else "SEG-00"),
                "image": rel_path,
                "width": WIDTH,
                "height": HEIGHT,
            })
        return frame_records

    # -- 写出 ---------------------------------------------------------------

    def write(self, output_root: Path) -> Path:
        sample_dir = output_root / self.sample_id
        sample_dir.mkdir(parents=True, exist_ok=True)

        detections = self.build_detections()
        self.validate_occlusion_geometry(detections)
        frame_records = self.render_frames(sample_dir, detections)

        (sample_dir / "frames.json").write_text(json.dumps({
            "sample_id": self.sample_id,
            "frame_count": self.frame_count,
            "width": WIDTH,
            "height": HEIGHT,
            "frames": frame_records,
        }, ensure_ascii=False, indent=2), encoding="utf-8")

        (sample_dir / "detections.json").write_text(json.dumps({
            "sample_id": self.sample_id,
            "feature_dim": FEATURE_DIM,
            "detection_count": len(detections),
            "detections": detections,
        }, ensure_ascii=False, indent=2), encoding="utf-8")

        (sample_dir / "shot_boundaries.json").write_text(json.dumps({
            "sample_id": self.sample_id,
            "shot_boundary_count": len(self.shot_boundaries),
            "shot_boundaries": self.shot_boundaries,
        }, ensure_ascii=False, indent=2), encoding="utf-8")

        truth_targets = []
        for target in self.targets:
            truth_targets.append({
                "target_id": target.target_id,
                "segment_id": target.segment_id,
                "defect_type": target.defect_type,
                "start_frame": target.start_frame,
                "end_frame": target.end_frame,
                "feature_dim": FEATURE_DIM,
                "occlusions": [
                    {
                        "start_frame": occ.start,
                        "end_frame": occ.end,
                        "missing_frames": occ.end - occ.start + 1,
                        "reason": occ.reason,
                        "by_target_id": occ.by_target_id,
                        "note": occ.note,
                    }
                    for occ in target.occlusions
                ],
                "feature_drift_magnitude": target.drift_magnitude,
            })
        (sample_dir / "ground_truth.json").write_text(json.dumps({
            "sample_id": self.sample_id,
            "seed": self.seed,
            "feature_dim": FEATURE_DIM,
            "segments": self.segments,
            "target_count": len(truth_targets),
            "targets": truth_targets,
        }, ensure_ascii=False, indent=2), encoding="utf-8")

        meta = {
            "sample_id": self.sample_id,
            "title": self.title,
            "generator": "pipe_tracker.generator",
            "generator_version": "1.0.0",
            "seed": self.seed,
            "frame_width": WIDTH,
            "frame_height": HEIGHT,
            "feature_dim": FEATURE_DIM,
            "frame_count": self.frame_count,
            "segments": self.segments,
            "shot_boundaries": self.shot_boundaries,
            "case": {
                "kind": self.case_kind,
                "expectations": self.expectations,
            },
        }
        (sample_dir / "meta.json").write_text(
            json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
        return sample_dir


# ---------------------------------------------------------------------------
# 五个样本的场景定义
# ---------------------------------------------------------------------------

def _build_main(seed: int) -> SampleBuilder:
    builder = SampleBuilder(
        "sample_main", "主样本：双管段、多目标、多类遮挡",
        seed, frame_count=44, case_kind="main", expectations=[
            {"truth_target_id": "T01-CRACK", "expect": "reconnect",
             "occlusion": [8, 10], "reason": "missed_or_no_candidate"},
            {"truth_target_id": "T02-CORROSION", "expect": "reconnect",
             "occlusion": [15, 18], "reason": "occluded_by_other",
             "by_target_id": "T03-MISALIGN"},
            {"truth_target_id": "T03-MISALIGN", "expect": "continuous"},
            {"truth_target_id": "T04-CRACK", "expect": "reconnect",
             "occlusion": [29, 34], "reason": "occluded_by_other",
             "by_target_id": "T05-CORROSION"},
            {"truth_target_id": "T05-CORROSION", "expect": "continuous"},
            {"truth_target_id": "T06-CRACK", "expect": "reconnect",
             "occlusion": [37, 38], "reason": "missed_or_no_candidate"},
            {"truth_target_id": "T07-MISALIGN", "expect": "open_ended",
             "occlusion": [39, 43], "reason": "missed_or_no_candidate"},
        ])
    builder.add_segment("SEG-01", 0, 21)
    builder.add_segment("SEG-02", 22, 43)
    builder.add_shot_boundary(10, "SHOT-02")
    builder.add_shot_boundary(27, "SHOT-03")

    builder.add_target(
        target_id="T01-CRACK", segment_id="SEG-01", defect_type="crack",
        start_frame=0, end_frame=21, center_start=(150, 240),
        velocity=(14, 0), bbox_wh=(70, 26),
        occlusions=[OcclusionSpec(8, 10, "missed_or_no_candidate",
                                  note="管内污物附着，连续3帧无候选")])
    builder.add_target(
        target_id="T02-CORROSION", segment_id="SEG-01",
        defect_type="corrosion", start_frame=1, end_frame=21,
        center_start=(520, 150), velocity=(-12, 6), bbox_wh=(80, 64),
        occlusions=[OcclusionSpec(15, 18, "occluded_by_other",
                                  by_target_id="T03-MISALIGN",
                                  note="错口目标 T03 经过重叠区域")])
    builder.add_target(
        target_id="T03-MISALIGN", segment_id="SEG-01",
        defect_type="misalignment", start_frame=0, end_frame=21,
        center_start=(600, 120), velocity=(-16, 7), bbox_wh=(60, 40))
    builder.add_target(
        target_id="T04-CRACK", segment_id="SEG-02", defect_type="crack",
        start_frame=22, end_frame=43, center_start=(120, 330),
        velocity=(12, 0), bbox_wh=(90, 30),
        occlusions=[OcclusionSpec(29, 34, "occluded_by_other",
                                  by_target_id="T05-CORROSION",
                                  note="腐蚀目标 T05 交叉遮挡6帧")])
    builder.add_target(
        target_id="T05-CORROSION", segment_id="SEG-02",
        defect_type="corrosion", start_frame=22, end_frame=43,
        center_start=(273, 315), velocity=(-5, 1.5), bbox_wh=(90, 72))
    builder.add_target(
        target_id="T06-CRACK", segment_id="SEG-02", defect_type="crack",
        start_frame=24, end_frame=43, center_start=(520, 110),
        velocity=(-8, 3), bbox_wh=(72, 28),
        occlusions=[OcclusionSpec(37, 38, "missed_or_no_candidate",
                                  note="积水遮挡2帧后重现")])
    builder.add_target(
        target_id="T07-MISALIGN", segment_id="SEG-02",
        defect_type="misalignment", start_frame=23, end_frame=43,
        center_start=(560, 420), velocity=(-10, -2), bbox_wh=(64, 40),
        occlusions=[OcclusionSpec(39, 43, "missed_or_no_candidate",
                                  note="遮挡持续到序列末尾，未重现")])
    return builder


def _build_exact_tolerance(seed: int) -> SampleBuilder:
    builder = SampleBuilder(
        "case_exact_tolerance", "边界样本：中断空帧数恰好等于最大容忍值",
        seed, frame_count=18, case_kind="exact_tolerance", expectations=[
            {"truth_target_id": "E1-EXACT", "expect": "reconnect",
             "occlusion": [7, 11], "missing_frames": 5,
             "tolerance_key": "max_tolerated_missing_frames",
             "tolerance_value": DEFAULT_CONFIG["max_tolerated_missing_frames"]},
        ])
    builder.add_segment("SEG-C1", 0, 17)
    builder.add_shot_boundary(9, "SHOT-EXACT")
    builder.add_target(
        target_id="E1-EXACT", segment_id="SEG-C1", defect_type="crack",
        start_frame=0, end_frame=17, center_start=(200, 240),
        velocity=(18, 0), bbox_wh=(80, 28),
        occlusions=[OcclusionSpec(7, 11, "missed_or_no_candidate",
                                  note="连续空帧=5，恰好等于漏检类最大容忍5帧")])
    return builder


def _build_appearance_drift(seed: int) -> SampleBuilder:
    builder = SampleBuilder(
        "case_appearance_drift", "边界样本：遮挡期间外观明显漂移",
        seed, frame_count=24, case_kind="appearance_drift", expectations=[
            {"truth_target_id": "D1-DRIFT", "expect": "new_track",
             "occlusion": [8, 11], "reappear_frame": 12,
             "appearance_distance_min": 0.30},
        ])
    builder.add_segment("SEG-D1", 0, 23)
    builder.add_shot_boundary(12, "SHOT-DRIFT")
    builder.add_target(
        target_id="D1-DRIFT", segment_id="SEG-D1", defect_type="corrosion",
        start_frame=0, end_frame=23, center_start=(160, 250),
        velocity=(16, 0), bbox_wh=(84, 60),
        feature_noise_sigma=0.04, drift_magnitude=1.3,
        occlusions=[OcclusionSpec(8, 11, "missed_or_no_candidate",
                                  note="遮挡后外观特征发生明显漂移")])
    return builder


def _build_crossing(seed: int) -> SampleBuilder:
    builder = SampleBuilder(
        "case_crossing", "边界样本：多目标交叉后重现",
        seed, frame_count=28, case_kind="crossing", expectations=[
            {"truth_target_id": "X-CROSS", "expect": "reconnect",
             "occlusion": [11, 12], "reappear_frame": 13,
             "match_truth_track": "TRK-0001"},
            {"truth_target_id": "Y-CROSS", "expect": "reconnect",
             "occlusion": [11, 12], "reappear_frame": 13,
             "match_truth_track": "TRK-0002"},
        ])
    builder.add_segment("SEG-X1", 0, 27)
    builder.add_shot_boundary(14, "SHOT-CROSS")
    base_x = builder.new_base_feature(min_cosine_distance=0.0)
    base_y = builder.similar_base_feature(reference_index=0, offset=0.55)
    builder.add_target(
        target_id="X-CROSS", segment_id="SEG-X1", defect_type="crack",
        start_frame=0, end_frame=27, center_start=(120, 160),
        velocity=(17, 7), bbox_wh=(76, 26), base_feature=base_x,
        feature_noise_sigma=0.05,
        occlusions=[OcclusionSpec(11, 12, "missed_or_no_candidate",
                                  note="两目标交叉区域候选同时缺失2帧")])
    builder.add_target(
        target_id="Y-CROSS", segment_id="SEG-X1", defect_type="corrosion",
        start_frame=0, end_frame=27, center_start=(520, 330),
        velocity=(-17, -7), bbox_wh=(80, 60), base_feature=base_y,
        feature_noise_sigma=0.05,
        occlusions=[OcclusionSpec(11, 12, "missed_or_no_candidate",
                                  note="交叉后分别沿原匀速方向重现")])
    return builder


def _build_competition(seed: int) -> SampleBuilder:
    builder = SampleBuilder(
        "case_competition", "竞争样本：一个候选同时满足两条待定轨迹",
        seed, frame_count=20, case_kind="competition", expectations=[
            {"truth_target_id": "CMP-A", "expect": "reconnect",
             "occlusion": [6, 9], "reappear_frame": 10,
             "winner": True},
            {"truth_target_id": "CMP-B", "expect": "competition_lost",
             "occlusion": [6, 19], "reappear_frame": 10,
             "competing_candidate_frame": 10},
        ])
    builder.add_segment("SEG-CP", 0, 19)
    base_a = builder.new_base_feature(min_cosine_distance=0.0)
    base_b = builder.similar_base_feature(reference_index=0, offset=0.18)
    builder.add_target(
        target_id="CMP-A", segment_id="SEG-CP", defect_type="corrosion",
        start_frame=0, end_frame=19, center_start=(180, 180),
        velocity=(10, 4), bbox_wh=(70, 56), base_feature=base_a,
        feature_noise_sigma=0.05,
        occlusions=[OcclusionSpec(6, 9, "missed_or_no_candidate",
                                  note="第10帧以唯一候选重现并被A赢得")])
    builder.add_target(
        target_id="CMP-B", segment_id="SEG-CP", defect_type="corrosion",
        start_frame=0, end_frame=19, center_start=(520, 420),
        velocity=(-24, -18), bbox_wh=(70, 56), base_feature=base_b,
        feature_noise_sigma=0.05,
        occlusions=[OcclusionSpec(6, 19, "occluded_by_other",
                                  by_target_id="CMP-A",
                                  note="前4帧无候选；第10帧起A候选与B预测"
                                       "位置重叠且同时满足阈值，竞争失败")])
    return builder


BUILDERS = {
    "sample_main": _build_main,
    "case_exact_tolerance": _build_exact_tolerance,
    "case_appearance_drift": _build_appearance_drift,
    "case_crossing": _build_crossing,
    "case_competition": _build_competition,
}


def generate_samples(output_dir: str | Path = "data/samples",
                     seed: int = 20261202,
                     only: str | None = None) -> list[Path]:
    """生成全部（或指定）样本目录，返回样本目录列表。"""
    output_root = Path(output_dir)
    output_root.mkdir(parents=True, exist_ok=True)
    names = [only] if only else list(BUILDERS.keys())
    generated: list[Path] = []
    for name in names:
        if name not in BUILDERS:
            raise ValueError(f"未知样本名 {name}，可选: {list(BUILDERS)}")
        sample_seed = seed + sum(ord(ch) for ch in name)
        builder = BUILDERS[name](sample_seed)
        path = builder.write(output_root)
        generated.append(path)
        print(f"[generator] 已生成 {name}: {path} "
              f"({builder.frame_count} 帧, {len(builder.targets)} 目标)")
    return generated


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="生成固定种子的内窥缺陷追踪样本（帧序列/候选/特征/镜头边界/真值）")
    parser.add_argument("--output-dir", default="data/samples",
                        help="样本输出根目录（默认 data/samples）")
    parser.add_argument("--seed", type=int, default=20261202,
                        help="固定随机种子（默认 20261202）")
    parser.add_argument("--only", choices=list(BUILDERS.keys()),
                        default=None, help="只生成指定样本")
    args = parser.parse_args(argv)
    generate_samples(args.output_dir, args.seed, args.only)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
