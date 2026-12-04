"""掩码内基于块匹配的纹理合成修补与接缝连续性指标（纯 NumPy）。

策略：
1. 仅在疵点掩码内写入；掩码外像素与输入逐点保持。
2. 以 ``patch`` 为块、``stride`` 为步长在掩码上布置目标块，按块内已知像素
   数量降序（边界优先）处理。
3. 每个目标块在邻近 ``search_radius`` 窗口内、完全位于原无瑕区域的源块中，
   用“仅统计目标块已知像素”的掩码 SSD 做块匹配，取最优源块复制到未填充位置。
4. 输出接缝跨边缘灰度跳变（与参考图同边对照）与 Sobel 梯度连续性指标。
"""

from __future__ import annotations

import time
from typing import Dict, List, Optional, Tuple

import numpy as np
from numpy.lib.stride_tricks import sliding_window_view


def inpaint_block_match(
    image: np.ndarray,
    mask: np.ndarray,
    patch: int = 11,
    stride: int = 4,
    search_radius: int = 72,
    chunk: int = 4096,
) -> Tuple[np.ndarray, Dict]:
    """返回修补后的浮点图（掩码外与输入完全相同）与统计信息。"""
    img = np.asarray(image, dtype=np.float64)
    h, w = img.shape
    mask = np.asarray(mask, dtype=bool)
    if patch % 2 == 0:
        patch += 1
    work = img.copy()
    filled = ~mask

    mask_windows = sliding_window_view(mask.astype(np.uint8), (patch, patch))
    source_ok = mask_windows.sum(axis=(2, 3)) == 0
    image_windows = sliding_window_view(work, (patch, patch))

    targets: List[Tuple[int, int, int]] = []
    for top in range(0, h - patch + 1, stride):
        for left in range(0, w - patch + 1, stride):
            if mask[top:top + patch, left:left + patch].any():
                known = int(filled[top:top + patch, left:left + patch].sum())
                targets.append((known, top, left))
    targets.sort(key=lambda item: (-item[0], item[1], item[2]))

    blocks_done = 0
    pixels_filled = 0
    best_ssd_sum = 0.0
    started = time.perf_counter()
    all_source_candidates = np.argwhere(source_ok)

    for _known_count, top, left in targets:
        validity = filled[top:top + patch, left:left + patch]
        if validity.all():
            continue
        target_patch = work[top:top + patch, left:left + patch]

        r0 = max(0, top - search_radius)
        r1 = min(h - patch + 1, top + search_radius + 1)
        c0 = max(0, left - search_radius)
        c1 = min(w - patch + 1, left + search_radius + 1)
        candidates = np.argwhere(source_ok[r0:r1, c0:c1])
        if candidates.size == 0:
            candidates = all_source_candidates.copy()
            offset = np.array([0, 0])
        else:
            offset = np.array([r0, c0])
        candidates = candidates + offset

        best_ssd = np.inf
        best_top = best_left = 0
        for start in range(0, len(candidates), chunk):
            batch = candidates[start:start + chunk]
            source_patches = image_windows[batch[:, 0], batch[:, 1]]
            ssd = ((source_patches - target_patch) ** 2 * validity).sum(axis=(1, 2))
            local_best = int(np.argmin(ssd))
            if ssd[local_best] < best_ssd:
                best_ssd = float(ssd[local_best])
                best_top = int(batch[local_best, 0])
                best_left = int(batch[local_best, 1])

        source_patch = image_windows[best_top, best_left]
        unfilled = ~validity
        target_view = work[top:top + patch, left:left + patch]
        target_view[unfilled] = source_patch[unfilled]
        filled[top:top + patch, left:left + patch] = True
        pixels_filled += int(unfilled.sum())
        best_ssd_sum += best_ssd
        blocks_done += 1

    elapsed = time.perf_counter() - started
    info = {
        "algorithm": "block-matching exemplar texture synthesis (masked SSD, boundary-first)",
        "patch_size": patch,
        "stride": stride,
        "search_radius": search_radius,
        "target_blocks": len(targets),
        "blocks_processed": blocks_done,
        "pixels_written": pixels_filled,
        "mask_pixel_count": int(mask.sum()),
        "mean_best_ssd": round(best_ssd_sum / max(blocks_done, 1), 3),
        "elapsed_seconds": round(elapsed, 2),
    }
    return work, info


def repair_to_uint8(repaired_float: np.ndarray) -> np.ndarray:
    return np.clip(np.round(repaired_float), 0, 255).astype(np.uint8)


def verify_outside_preserved(
    repaired_u8: np.ndarray,
    input_u8: np.ndarray,
    mask: np.ndarray,
) -> Dict:
    outside = ~np.asarray(mask, dtype=bool)
    diff = np.abs(repaired_u8.astype(np.int16) - input_u8.astype(np.int16))
    outside_diff = diff[outside]
    return {
        "outside_mask_pixels": int(outside.sum()),
        "max_abs_diff_outside": int(outside_diff.max()) if outside_diff.size else 0,
        "changed_pixels_outside": int((outside_diff > 0).sum()),
        "exact_pointwise_unchanged": bool(np.array_equal(
            repaired_u8[outside], input_u8[outside])),
    }


def _sobel_magnitude(image_u8: np.ndarray) -> np.ndarray:
    img = image_u8.astype(np.float64)
    kernel_x = np.array([[-1, 0, 1], [-2, 0, 2], [-1, 0, 1]], dtype=np.float64)
    kernel_y = kernel_x.T

    def convolve3(mat: np.ndarray, kernel: np.ndarray) -> np.ndarray:
        padded = np.pad(mat, 1, mode="reflect")
        result = np.zeros_like(mat)
        for i in range(3):
            for j in range(3):
                result += kernel[i, j] * padded[i:i + mat.shape[0], j:j + mat.shape[1]]
        return result

    gx = convolve3(img, kernel_x)
    gy = convolve3(img, kernel_y)
    return np.hypot(gx, gy)


def seam_continuity_metrics(
    repaired_u8: np.ndarray,
    destriped_u8: np.ndarray,
    mask: np.ndarray,
    reference_u8: Optional[np.ndarray] = None,
    worst_topn: int = 10,
) -> Dict:
    """沿掩码边界收集“掩码内修补像素 ↔ 掩码外原像素”的跨边跳变。"""
    h, w = mask.shape
    edges: List[Tuple[int, int, int, int]] = []
    for y in range(h):
        for x in range(w):
            if not mask[y, x]:
                continue
            for dy, dx in ((1, 0), (-1, 0), (0, 1), (0, -1)):
                ny, nx = y + dy, x + dx
                if 0 <= ny < h and 0 <= nx < w and not mask[ny, nx]:
                    edges.append((y, x, ny, nx))

    inner_rep = np.array([repaired_u8[y, x] for y, x, _, _ in edges], dtype=np.float64)
    outer_src = np.array([destriped_u8[ny, nx] for _, _, ny, nx in edges], dtype=np.float64)
    jump_rep = np.abs(inner_rep - outer_src)

    grad_rep = _sobel_magnitude(repaired_u8)
    grad_outer = np.array([grad_rep[ny, nx] for _, _, ny, nx in edges])
    grad_inner = np.array([grad_rep[y, x] for y, x, _, _ in edges])
    gradient_gap = np.abs(grad_inner - grad_outer)

    result: Dict = {
        "boundary_edges": len(edges),
        "across_seam_jump_gray": {
            "mean": round(float(jump_rep.mean()), 3),
            "median": round(float(np.median(jump_rep)), 3),
            "p95": round(float(np.percentile(jump_rep, 95)), 3),
            "max": int(jump_rep.max()),
        },
        "sobel_gradient_gap_mean": round(float(gradient_gap.mean()), 3),
        "worst_seam_edges": [],
    }

    if reference_u8 is not None:
        inner_ref = np.array([reference_u8[y, x] for y, x, _, _ in edges], dtype=np.float64)
        outer_ref = np.array([reference_u8[ny, nx] for _, _, ny, nx in edges], dtype=np.float64)
        jump_ref = np.abs(inner_ref - outer_ref)
        result["reference_natural_seam_jump_gray"] = {
            "mean": round(float(jump_ref.mean()), 3),
            "median": round(float(np.median(jump_ref)), 3),
            "p95": round(float(np.percentile(jump_ref, 95)), 3),
            "max": int(jump_ref.max()),
        }
        result["seam_jump_ratio_vs_reference"] = round(
            float(jump_rep.mean() / max(jump_ref.mean(), 1e-9)), 3)

    worst_index = np.argsort(jump_rep)[::-1][:worst_topn]
    for idx in worst_index:
        y, x, ny, nx = edges[int(idx)]
        result["worst_seam_edges"].append({
            "inner_mask_coord_yx": [int(y), int(x)],
            "outer_coord_yx": [int(ny), int(nx)],
            "jump_gray": int(jump_rep[int(idx)]),
            "repaired_inner_value": int(repaired_u8[y, x]),
            "outer_value": int(destriped_u8[ny, nx]),
        })
    return result
