"""逐帧剪影分割、连通体分析与帧间亮度互相关位移。

处理流程：
  1. 用时间中位数估计背景并做暗角/暗基线补偿；
  2. 自适应阈值得到前景，4-连通连通体分析；
  3. 按面积与帧间静止性剔除孤立亮斑/暗角亮斑；
  4. 对每个剪影按帧间亮度互相关(NCC)提取质心位移。
"""

from dataclasses import dataclass

import numpy as np

from .config import THRESH


@dataclass
class Segment:
    """单帧中的一个剪影连通体。"""

    frame: int
    centroid: np.ndarray          # (x, y)
    area: int
    bbox: tuple                   # (x0, y0, x1, y1)
    ncc_shift: np.ndarray         # (dx, dy) 亮度互相关位移
    static: bool
    merged: bool                  # 是否为多只叠压的连通体
    patch: np.ndarray             # 前景区域灰度 patch（用于 NCC）


def label_components(mask: np.ndarray):
    """4-连通连通体标注（两遍并查集），返回标签图与标签列表。"""
    h, w = mask.shape
    labels = np.zeros((h, w), dtype=np.int32)
    parent = {}

    def find(x):
        root = x
        while parent[root] != root:
            root = parent[root]
        while parent[x] != x:
            parent[x], x = root, parent[x]
        return root

    def union(a, b):
        ra, rb = find(a), find(b)
        if ra != rb:
            parent[max(ra, rb)] = min(ra, rb)

    next_label = 1
    for y in range(h):
        for x in range(w):
            if not mask[y, x]:
                continue
            up = labels[y - 1, x] if y > 0 else 0
            left = labels[y, x - 1] if x > 0 else 0
            if up == 0 and left == 0:
                labels[y, x] = next_label
                parent[next_label] = next_label
                next_label += 1
            elif up != 0 and left == 0:
                labels[y, x] = up
            elif up == 0 and left != 0:
                labels[y, x] = left
            else:
                labels[y, x] = min(up, left)
                union(up, left)

    remap = {}
    out = np.zeros_like(labels)
    for lab in range(1, next_label):
        root = find(lab)
        if root not in remap:
            remap[root] = len(remap) + 1
    for y in range(h):
        for x in range(w):
            if labels[y, x]:
                out[y, x] = remap[find(labels[y, x])]
    return out, list(range(1, len(remap) + 1))


def estimate_background(observed: np.ndarray) -> np.ndarray:
    """时间中位数背景估计（动物只占少数帧，中位数即静态背景）。"""
    return np.median(observed, axis=0)


def _ncc_shift(prev_patch: np.ndarray, curr_patch: np.ndarray,
               max_shift: int = 12) -> np.ndarray:
    """在搜索窗内做归一化互相关，返回使相关最大的 (dx, dy)。

    信号过弱或退化时回退为零，由上层用质心差兜底。
    """
    ph, pw = prev_patch.shape
    ch, cw = curr_patch.shape
    if ph < 3 or pw < 3 or ch < 3 or cw < 3:
        return np.zeros(2)
    prev = prev_patch.astype(np.float64)
    curr = curr_patch.astype(np.float64)
    prev_n = prev - prev.mean()
    p_norm = np.sqrt((prev_n ** 2).sum())
    if p_norm < 1e-8:
        return np.zeros(2)
    best, best_shift = -np.inf, np.zeros(2)
    for dy in range(-max_shift, max_shift + 1):
        for dx in range(-max_shift, max_shift + 1):
            ys0, ys1 = max(0, dy), min(ch, ph + dy)
            xs0, xs1 = max(0, dx), min(cw, pw + dx)
            if ys1 <= ys0 or xs1 <= xs0:
                continue
            win = curr[ys0:ys1, xs0:xs1]
            sub = prev_n[ys0 - dy:ys1 - dy, xs0 - dx:xs1 - dx]
            win_n = win - win.mean()
            denom = np.sqrt((win_n ** 2).sum()) * p_norm
            if denom < 1e-8:
                continue
            score = float((sub * win_n).sum() / denom)
            if score > best:
                best, best_shift = score, np.array([dx, dy], dtype=np.float64)
    return best_shift


def _extract_patch(frame: np.ndarray, fg: np.ndarray, bbox, pad=4):
    h, w = frame.shape
    x0, y0, x1, y1 = bbox
    x0 = max(0, x0 - pad)
    y0 = max(0, y0 - pad)
    x1 = min(w, x1 + pad + 1)
    y1 = min(h, y1 + pad + 1)
    return frame[y0:y1, x0:x1] - frame[y0:y1, x0:x1].mean()


def segment_frames(observed: np.ndarray, noise_sigma: float):
    """全序列分割，返回 (每帧 Segment 列表, 背景, 每帧前景掩码)。"""
    n = observed.shape[0]
    background = estimate_background(observed)
    foregrounds, all_segments = [], []

    # 先做连通体与质心，再判定静止性与 NCC
    raw = []
    for f in range(n):
        resid = observed[f] - background
        thr = THRESH.foreground_sigma * max(noise_sigma, 1.0)
        fg = resid > thr
        lab_map, lab_ids = label_components(fg)
        frame_segs = []
        for lab in lab_ids:
            ys, xs = np.nonzero(lab_map == lab)
            area = len(xs)
            centroid = np.array([xs.mean(), ys.mean()])
            bbox = (xs.min(), ys.min(), xs.max(), ys.max())
            patch = _extract_patch(observed[f], fg, bbox)
            frame_segs.append({
                "centroid": centroid, "area": area, "bbox": bbox,
                "patch": patch})
        raw.append(frame_segs)
        foregrounds.append(fg)

    # 先做面积过滤：读出噪声形成的单像素/微小连通体直接剔除；
    # 孤立亮斑、暗角亮斑面积同样远小于动物剪影（min_component_area）。
    for f in range(n):
        raw[f] = [item for item in raw[f]
                  if item["area"] >= THRESH.min_component_area]

    # 静止性：与上一帧最近质心的距离
    prev_centroids = None
    for f in range(n):
        segs = []
        curr_centroids = []
        for item in raw[f]:
            static = False
            if prev_centroids is not None and len(prev_centroids):
                d = np.linalg.norm(
                    np.asarray(prev_centroids) - item["centroid"], axis=1)
                static = float(d.min()) < THRESH.static_radius and f > 0
            # 面积小且逐帧静止 => 孤立/暗角亮斑（双重判据留档）
            is_clutter = (item["area"] <= THRESH.max_clutter_area and
                          (static or f == 0))
            if is_clutter:
                continue
            curr_centroids.append(item["centroid"])
            segs.append(Segment(
                frame=f, centroid=item["centroid"], area=item["area"],
                bbox=item["bbox"], ncc_shift=np.zeros(2), static=static,
                merged=False, patch=item["patch"]))
        all_segments.append(segs)
        prev_centroids = curr_centroids

    # NCC 位移：与上一帧最近邻剪影匹配
    for f in range(1, n):
        for seg in all_segments[f]:
            best_d, best_prev = np.inf, None
            for prev in all_segments[f - 1]:
                d = np.linalg.norm(prev.centroid - seg.centroid)
                if d < best_d:
                    best_d, best_prev = d, prev
            if best_prev is not None and best_d < THRESH.max_gate:
                seg.ncc_shift = _ncc_shift(best_prev.patch, seg.patch)
                # NCC 退化（零位移）时用质心差兜底
                if np.allclose(seg.ncc_shift, 0.0):
                    seg.ncc_shift = seg.centroid - best_prev.centroid
            else:
                seg.ncc_shift = np.zeros(2)
    return all_segments, background, foregrounds

