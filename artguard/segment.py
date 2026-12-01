"""部件级前景分离。

依据：
1. 估计位姿下作品几何模型的投影覆盖（逐部件三角形光栅化）；
2. z-buffer 深度排序确定每个像素所属部件，处理部件间遮挡；
3. 照片 RGB 颜色模型（前景/背景各一个小 GMM）剔除投影区内的行人、树木等
   外来遮挡，并以检测到的关键点标靶作为强前景锚点；
4. 统计各部件遮挡比例，超过阈值标记 ``incomplete``。

部件掩码严格限制在模型投影覆盖内（标靶锚点除外），因此背景行人/树木
不会被并入任何部件掩码。
"""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import numpy as np

from .imgutil import binary_dilate, binary_erode, connected_components, save_rgb
from .markers import MarkerDetection
from .render import rasterize_part_labels, save_label_png, save_png

INCOMPLETE_RATIO = 0.18

PART_PALETTE = [
    (230, 57, 70), (29, 127, 214), (255, 176, 0), (0, 168, 112),
    (138, 84, 255), (255, 110, 199), (0, 199, 190),
]


class _DiagGMM:
    """对角协方差小 GMM（EM），用于 RGB 前景/背景似然。"""

    def __init__(self, k: int = 4, seed: int = 7) -> None:
        self.k = k
        self.rng = np.random.default_rng(seed)
        self.means: np.ndarray | None = None
        self.vars: np.ndarray | None = None
        self.weights: np.ndarray | None = None

    def fit(self, X: np.ndarray, iterations: int = 12) -> "_DiagGMM":
        X = np.asarray(X, dtype=np.float64)
        if len(X) > 20000:
            X = X[self.rng.choice(len(X), 20000, replace=False)]
        k = min(self.k, max(1, len(X)))
        idx = self.rng.choice(len(X), size=k, replace=False)
        self.means = X[idx].copy()
        self.vars = np.full((k, 3), 0.01, dtype=np.float64)
        self.weights = np.full(k, 1.0 / k, dtype=np.float64)
        for _ in range(iterations):
            log_resp = self._log_likelihood(X)  # (N,k)
            log_norm = np.max(log_resp, axis=1, keepdims=True)
            resp = np.exp(log_resp - log_norm)
            resp /= np.maximum(resp.sum(axis=1, keepdims=True), 1e-12)
            nk = resp.sum(axis=0) + 1e-9
            self.weights = nk / len(X)
            self.means = (resp[:, :, None] * X[:, None, :]).sum(axis=0) / nk[:, None]
            diff2 = (X[:, None, :] - self.means[None, :, :]) ** 2
            self.vars = (resp[:, :, None] * diff2).sum(axis=0) / nk[:, None] + 1e-4
        return self

    def _log_likelihood(self, X: np.ndarray) -> np.ndarray:
        assert self.means is not None
        X = X.astype(np.float64)
        diff = X[:, None, :] - self.means[None, :, :]
        log_gauss = -0.5 * (
            np.sum(diff ** 2 / self.vars[None, :, :] + np.log(2.0 * np.pi * self.vars[None, :, :]), axis=2)
        )
        return log_gauss + np.log(np.maximum(self.weights[None, :], 1e-12))

    def score(self, X: np.ndarray) -> np.ndarray:
        ll = self._log_likelihood(X)
        return np.logaddexp.reduce(ll, axis=1)


@dataclass
class SegmentViewResult:
    view_index: int
    label_map: np.ndarray
    part_masks: dict[str, np.ndarray]
    stats: dict[str, dict]
    occluder_components: list[dict]
    files: dict[str, str]


def _overlay(rgb: np.ndarray, label_map: np.ndarray) -> np.ndarray:
    out = rgb.astype(np.float32).copy()
    for code, color in enumerate(PART_PALETTE, start=1):
        m = label_map == code
        if not np.any(m):
            continue
        tint = np.array(color, dtype=np.float32) / 255.0
        out[m] = out[m] * 0.55 + tint * 255.0 * 0.45
    # 轮廓
    edge = np.zeros(label_map.shape, dtype=bool)
    edge[1:, :] |= label_map[1:, :] != label_map[:-1, :]
    edge[:-1, :] |= label_map[1:, :] != label_map[:-1, :]
    edge[:, 1:] |= label_map[:, 1:] != label_map[:, :-1]
    edge[:, :-1] |= label_map[:, 1:] != label_map[:, :-1]
    out[edge & (label_map > 0)] = (255, 255, 255)
    return np.clip(out, 0, 255).astype(np.uint8)


def segment_view(
    rgb: np.ndarray,
    model,
    R: np.ndarray,
    C: np.ndarray,
    K: np.ndarray,
    view_index: int,
    work_dir: str | Path,
    detections: list[MarkerDetection] | None = None,
) -> SegmentViewResult:
    work_dir = Path(work_dir)
    mask_dir = work_dir / "masks"
    mask_dir.mkdir(parents=True, exist_ok=True)
    h, w = rgb.shape[:2]

    geo = rasterize_part_labels(model, R, C, K, w, h)
    geo_labels = geo.labels
    union_geo = geo_labels > 0

    rgb01 = rgb.astype(np.float64) / 255.0
    pixels = rgb01.reshape(-1, 3)

    # 种子：几何覆盖核心=前景；远离投影区=背景
    fg_seed_mask = binary_erode(union_geo, iterations=5)
    bg_seed_mask = ~binary_dilate(union_geo, iterations=12)
    # 标靶检测像素强制加入前景种子
    marker_anchor = np.zeros((h, w), dtype=bool)
    if detections:
        yy, xx = np.mgrid[0:h, 0:w]
        for det in detections:
            marker_anchor |= (xx - det.x) ** 2 + (yy - det.y) ** 2 <= 8.0 ** 2
        fg_seed_mask |= marker_anchor

    fg_gmm = _DiagGMM(k=4, seed=100 + view_index).fit(pixels[fg_seed_mask.reshape(-1)])
    bg_gmm = _DiagGMM(k=4, seed=200 + view_index).fit(pixels[bg_seed_mask.reshape(-1)])
    lf = fg_gmm.score(pixels).reshape(h, w)
    lb = bg_gmm.score(pixels).reshape(h, w)
    fg_prob = 1.0 / (1.0 + np.exp(-(lf - lb)))

    # 几何覆盖核心（内缩 6px）视为确定的雕塑像素，不因金属明暗变化被颜色模型误删；
    # 仅在投影边界环带内用外观后验剔除行人/树木等外来遮挡。
    sure_core = binary_erode(union_geo, iterations=6)
    ring_band = union_geo & (~sure_core)

    # 标靶锚点按部件归属强制保留
    anchor_by_part: dict[str, np.ndarray] = {}
    if detections:
        kp_to_part = {k.kp_id: k.part_id for k in model.points}
        yy, xx = np.mgrid[0:h, 0:w]
        for det in detections:
            pid = kp_to_part.get(det.kp_id)
            if pid is None:
                continue
            disk = (xx - det.x) ** 2 + (yy - det.y) ** 2 <= 9.0 ** 2
            anchor_by_part[pid] = anchor_by_part.get(pid, np.zeros((h, w), bool)) | disk

    refined_labels = np.zeros((h, w), dtype=np.int32)
    part_masks: dict[str, np.ndarray] = {}
    stats: dict[str, dict] = {}
    files: dict[str, str] = {}

    for code, part in enumerate(model.parts, start=1):
        pid = part.part_id
        geo_part = geo_labels == code
        anchor = anchor_by_part.get(pid, np.zeros((h, w), bool))
        ring_remove = ring_band & (fg_prob <= 0.25) & (~anchor)
        mask = geo_part & (~ring_remove)
        if pid in anchor_by_part:
            mask |= anchor_by_part[pid]
        # 闭运算填补标靶/高光造成的小孔
        mask = binary_dilate(binary_erode(mask, iterations=1), iterations=1)
        if pid in anchor_by_part:
            mask |= anchor_by_part[pid]
        part_masks[pid] = mask
        refined_labels[mask] = code

        geo_px = int(geo_part.sum())
        mask_px = int(mask.sum())
        removed_px = max(0, geo_px - int((geo_part & mask).sum()))
        stats[pid] = {
            "part_id": pid,
            "part_name": part.name,
            "zone_id": part.zone_id,
            "separation_basis": [
                "geometry_projection_coverage",
                "zbuffer_depth_order",
                "rgb_gmm_appearance_refine",
                "survey_marker_anchor",
            ],
            "geometry_pixels": geo_px,
            "mask_pixels": mask_px,
            "removed_pixels": removed_px,
            "boundary_loss_ratio": round(float(removed_px / max(geo_px, 1)), 4),
            "occlusion_ratio": 0.0,
            "occlusion_threshold": INCOMPLETE_RATIO,
            "incomplete": False,
        }
        png_path = mask_dir / f"view_{view_index:02d}_{pid}.png"
        save_png(mask.astype(np.uint8) * 255, png_path)
        files[pid] = str(png_path.relative_to(work_dir))

    # 真实外来遮挡证据：投影边界环带内被外观模型强判为背景的连通域（行人/树木等），
    # 按几何深度标签归属到部件；边界抗锯齿/明暗过渡造成的正常细化不计入遮挡。
    occluder_mask = ring_band & (fg_prob < 0.25)
    occ_components: list[dict] = []
    occluder_px_by_code: dict[int, int] = {}
    occluder_kept = np.zeros((h, w), dtype=bool)
    comp_lab, comp_count = connected_components(occluder_mask)
    for cid in range(1, comp_count + 1):
        comp = comp_lab == cid
        area = int(comp.sum())
        if area < 150:
            continue
        mean_fg = float(fg_prob[comp].mean())
        ys_c, xs_c = np.nonzero(comp)
        mean_color = rgb[comp].mean(axis=0).round().astype(int).tolist()
        bbox_w = int(xs_c.max() - xs_c.min() + 1)
        bbox_h = int(ys_c.max() - ys_c.min() + 1)
        fill_ratio = area / max(bbox_w * bbox_h, 1)
        # 真实遮挡块通常面积较大且呈团状（高填充率）；细部件的弧形剪影边缘
        # 是低填充率的细长 fringe，不计为外来遮挡。
        blob_like = area >= 400 and fill_ratio >= 0.30
        if blob_like:
            occluder_kept |= comp
        # 归属部件：该连通域覆盖的几何标签多数投票
        codes_votes = geo_labels[comp & (geo_labels > 0)]
        owner_code = int(np.bincount(codes_votes).argmax()) if len(codes_votes) else 0
        occ_components.append(
            {
                "area_px": area,
                "bbox": [int(xs_c.min()), int(ys_c.min()), int(xs_c.max()), int(ys_c.max())],
                "fill_ratio": round(fill_ratio, 3),
                "blob_like_occluder": bool(blob_like),
                "mean_rgb": mean_color,
                "mean_fg_prob": round(mean_fg, 3),
                "owner_part_code": owner_code,
                "classified_as": "pedestrian_or_tree_occluder",
            }
        )
    for code in range(1, len(model.parts) + 1):
        occluder_px_by_code[code] = int((occluder_kept & (geo_labels == code)).sum())

    for code, part in enumerate(model.parts, start=1):
        geo_px = stats[part.part_id]["geometry_pixels"]
        occ_ratio = float(occluder_px_by_code.get(code, 0) / max(geo_px, 1))
        stats[part.part_id]["occlusion_ratio"] = round(occ_ratio, 4)
        stats[part.part_id]["incomplete"] = bool(occ_ratio > INCOMPLETE_RATIO)
    occ_components.sort(key=lambda c: -c["area_px"])

    label_path = mask_dir / f"part_labels_view_{view_index:02d}.png"
    save_label_png(refined_labels, label_path)
    files["label_map"] = str(label_path.relative_to(work_dir))

    overlay_path = mask_dir / f"overlay_view_{view_index:02d}.png"
    save_rgb(_overlay(rgb, refined_labels), overlay_path)
    files["overlay"] = str(overlay_path.relative_to(work_dir))

    return SegmentViewResult(
        view_index=view_index,
        label_map=refined_labels,
        part_masks=part_masks,
        stats=stats,
        occluder_components=occ_components[:8],
        files=files,
    )
