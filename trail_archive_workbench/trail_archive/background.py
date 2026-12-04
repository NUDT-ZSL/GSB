"""纸张纹理背景修补。

约束掩膜 = 印章掩膜 ∪ 折痕掩膜（适度膨胀覆盖红边/亮边）：
1. 块匹配填充：按边界优先顺序，以掩膜外已填充邻接边为上下文，在随附纸张纹理
   参考样本中检索最佳 16x16 块复制填充；
2. 掩膜内泊松纹理修补：以块匹配结果为引导场求解 Δu=Δv（红黑 SOR），
   边界固定为扫描原图，保证无缝；
3. 叠加与干净纸面同统计量的颗粒纹理，输出无朱红残留/折痕亮边的背景层与残差统计。
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

import numpy as np

from .imaging import blur_float, dilate, sobel_xy
from .imaging import connected_components
from .lab import rgb_to_lab

BLOCK = 16
CANDIDATE_STRIDE = 6


@dataclass
class BackgroundResult:
    background: np.ndarray
    repair_region: np.ndarray
    block_fill: np.ndarray
    stats: dict[str, Any] = field(default_factory=dict)


def _candidate_blocks(ref: np.ndarray, block: int, stride: int) -> np.ndarray:
    rh, rw = ref.shape[:2]
    ys = list(range(0, max(1, rh - block + 1), stride))
    xs = list(range(0, max(1, rw - block + 1), stride))
    if ys[-1] + block > rh:
        ys.append(max(0, rh - block))
    if xs[-1] + block > rw:
        xs.append(max(0, rw - block))
    blocks = []
    for y in ys:
        for x in xs:
            blocks.append(ref[y:y + block, x:x + block, :].astype(np.float32))
    return np.stack(blocks, axis=0)  # M,B,B,3


def _edge_cost(C: np.ndarray, edge: np.ndarray, side: str, bh: int, bw: int) -> np.ndarray:
    """计算候选块某条边与目标邻接上下文的均方误差（向量化）。"""
    if side == "top":
        cand = C[:, 0, :bw, :]
        ctx = edge[:bw, :]
        return ((cand - ctx[None, :, :]) ** 2).mean(axis=(1, 2))
    if side == "bottom":
        cand = C[:, -1, :bw, :]
        ctx = edge[:bw, :]
        return ((cand - ctx[None, :, :]) ** 2).mean(axis=(1, 2))
    if side == "left":
        cand = C[:, :bh, 0, :]
        ctx = edge[:bh, :]
        return ((cand - ctx[None, :, :]) ** 2).mean(axis=(1, 2))
    cand = C[:, :bh, -1, :]
    ctx = edge[:bh, :]
    return ((cand - ctx[None, :, :]) ** 2).mean(axis=(1, 2))


def block_match_fill(scan: np.ndarray, region: np.ndarray, ref: np.ndarray) -> tuple[np.ndarray, dict[str, Any]]:
    h, w = scan.shape[:2]
    bm = scan.astype(np.float32).copy()
    filled = ~region
    C = _candidate_blocks(ref, BLOCK, CANDIDATE_STRIDE)
    n_matches = 0
    costs: list[float] = []

    blocks = []
    for by in range(0, h, BLOCK):
        for bx in range(0, w, BLOCK):
            y1, x1 = min(by + BLOCK, h), min(bx + BLOCK, w)
            if region[by:y1, bx:x1].any():
                known = int(filled[by:y1, bx:x1].sum())
                blocks.append((known, by, bx, y1, x1))
    blocks.sort(key=lambda t: -t[0])  # 边界已知像素多的块先填

    for _known, by, bx, y1, x1 in blocks:
        bh, bw = y1 - by, x1 - bx
        cost = np.zeros(C.shape[0], dtype=np.float32)
        used_edges = 0
        if by > 0 and filled[by - 1, bx:x1].any():
            cost += _edge_cost(C, bm[by - 1, bx:x1].astype(np.float32), "top", bh, bw)
            used_edges += 1
        if y1 < h and filled[y1, bx:x1].any():
            cost += _edge_cost(C, bm[y1, bx:x1].astype(np.float32), "bottom", bh, bw)
            used_edges += 1
        if bx > 0 and filled[by:y1, bx - 1].any():
            cost += _edge_cost(C, bm[by:y1, bx - 1].astype(np.float32), "left", bh, bw)
            used_edges += 1
        if x1 < w and filled[by:y1, x1].any():
            cost += _edge_cost(C, bm[by:y1, x1].astype(np.float32), "right", bh, bw)
            used_edges += 1
        if used_edges == 0:
            # 深区无上下文：用参考块整体均值与周围纸色接近度兜底
            target_mean = scan[~region].mean(axis=0)
            cand_mean = C[:, :bh, :bw, :].mean(axis=(1, 2))
            cost = ((cand_mean - target_mean[None, :]) ** 2).sum(axis=1)
        best = int(np.argmin(cost))
        patch = C[best, :bh, :bw, :]
        sub = bm[by:y1, bx:x1]
        reg = region[by:y1, bx:x1]
        sub[reg] = patch[reg]
        filled[by:y1, bx:x1][reg] = True
        n_matches += 1
        costs.append(float(cost[best]))

    return bm, {"blocks_filled": n_matches, "candidate_blocks": int(C.shape[0]),
                "match_cost_mean": round(float(np.mean(costs)), 3) if costs else 0.0,
                "match_cost_p95": round(float(np.percentile(costs, 95)), 3) if costs else 0.0,
                "source": "paper_texture_ref.png block matching"}


def _mean4(a: np.ndarray) -> np.ndarray:
    p = np.pad(a, ((1, 1), (1, 1), (0, 0)), mode="edge")
    return (p[:-2, 1:-1] + p[2:, 1:-1] + p[1:-1, :-2] + p[1:-1, 2:]) * 0.25


def _harmonic_solve(fill_roi: np.ndarray, U: np.ndarray,
                    *, max_iter: int = 180, omega: float = 1.6) -> tuple[np.ndarray, int]:
    """掩膜内泊松(调和)纹理修补：以块匹配填充为初值做红黑 SOR 拉普拉斯平滑，
    使块间接缝与周边纸色连续；掩膜外像素保持块填充不动。"""
    u = fill_roi.astype(np.float32).copy()
    yy, xx = np.indices(U.shape)
    red = U & (((yy + xx) & 1) == 0)
    black = U & (((yy + xx) & 1) == 1)
    iters = 0
    for it in range(1, max_iter + 1):
        iters = it
        u_prev = u.copy()
        m4 = _mean4(u)
        u[red] += omega * (m4[red] - u[red])
        m4 = _mean4(u)
        u[black] += omega * (m4[black] - u[black])
        if it % 10 == 0:
            change = float(np.abs(u - u_prev)[U].max()) if U.any() else 0.0
            if change < 0.08:
                break
    return u, iters


def poisson_texture_repair(scan: np.ndarray, fill_img: np.ndarray, region: np.ndarray,
                           *, max_iter: int = 180, omega: float = 1.6) -> tuple[np.ndarray, int]:
    """对修补区域的每个连通组件用紧框独立做泊松平滑，避免整页迭代。"""
    h, w = region.shape
    full = scan.astype(np.float32).copy()
    labels, n = connected_components(region, min_area=1)
    max_iters = 0
    for lid in range(1, n + 1):
        comp = labels == lid
        ys, xs = np.where(comp)
        y0 = max(0, int(ys.min()) - 3)
        y1 = min(h, int(ys.max()) + 4)
        x0 = max(0, int(xs.min()) - 3)
        x1 = min(w, int(xs.max()) + 4)
        fill_roi = fill_img[y0:y1, x0:x1, :].astype(np.float32)
        U = comp[y0:y1, x0:x1]
        solved, iters = _harmonic_solve(fill_roi, U, max_iter=max_iter, omega=omega)
        full[y0:y1, x0:x1, :] = solved
        max_iters = max(max_iters, iters)
    return full, max_iters


def _crease_edge_energy(rgb: np.ndarray, mask: np.ndarray) -> float:
    gray = rgb[..., 0] * 0.299 + rgb[..., 1] * 0.587 + rgb[..., 2] * 0.114
    gx, gy = sobel_xy(gray.astype(np.float32))
    mag = np.hypot(gx, gy)
    if not mask.any():
        return 0.0
    return float(mag[mask].mean())


def repair_background(
    scan: np.ndarray,
    seal_mask: np.ndarray,
    crease_mask: np.ndarray,
    paper_ref: np.ndarray,
    *,
    seed: int = 20261205,
) -> BackgroundResult:
    # 印章红边外扩 3px；折痕除核心掩膜外再外扩 6px 以覆盖亮脊/暗阴影晕边
    region = dilate(seal_mask, 8) | dilate(crease_mask, 6)
    bm, bm_stats = block_match_fill(scan, region, paper_ref)
    solved, iters = poisson_texture_repair(scan, bm, region)
    # 调和平滑会柔化块内纸张纤维，回补块匹配结果的高频纹理
    tex_hf = bm - blur_float(bm, 3.0)
    solved = solved + 0.30 * tex_hf

    nrng = np.random.default_rng(seed + 909)
    gray = scan.mean(axis=2)
    hf = gray - blur_float(gray, 2.5)
    clean = ~region
    grain_std = float(np.std(hf[clean])) if clean.any() else 2.5
    grain = nrng.normal(0.0, max(grain_std * 0.9, 1.2), scan.shape[:2]).astype(np.float32)
    grain = blur_float(grain, 1.1)
    solved = solved + grain[..., None]

    alpha = np.clip(blur_float(region.astype(np.float32), 3.0), 0.0, 1.0)
    bg_f = scan.astype(np.float32) * (1 - alpha[..., None]) + solved * alpha[..., None]
    bg = np.clip(np.round(bg_f), 0, 255).astype(np.uint8)

    # ---- 残差统计
    Rch = bg[..., 0].astype(np.float32)
    Gch = bg[..., 1].astype(np.float32)
    Bch = bg[..., 2].astype(np.float32)
    redness = Rch - (Gch + Bch) * 0.5
    red_before = (scan[..., 0].astype(np.float32)
                   - (scan[..., 1].astype(np.float32) + scan[..., 2].astype(np.float32)) * 0.5)
    seal_zone = seal_mask
    bg_L = rgb_to_lab(bg)[..., 0]
    ref_L = rgb_to_lab(paper_ref)[..., 0]
    hf_bg = bg_L - blur_float(bg_L, 2.5)
    hf_ref = ref_L - blur_float(ref_L, 2.5)
    crease_edge_after = _crease_edge_energy(bg, crease_mask)
    crease_edge_before = _crease_edge_energy(scan, crease_mask)

    stats = {
        "repair_region_pixels": int(region.sum()),
        "repair_region_coverage": round(float(region.mean()), 6),
        "block_match": bm_stats,
        "poisson_iterations": iters,
        "red_residual_mean_in_seal": round(float(redness[seal_zone].mean()), 3) if seal_zone.any() else 0.0,
        "red_residual_p95_in_seal": round(float(np.percentile(redness[seal_zone], 95)), 3) if seal_zone.any() else 0.0,
        "redness_before_in_seal": round(float(red_before[seal_zone].mean()), 3) if seal_zone.any() else 0.0,
        "crease_edge_energy_before": round(crease_edge_before, 3),
        "crease_edge_energy_after": round(crease_edge_after, 3),
        "crease_edge_reduction_ratio": round(1 - crease_edge_after / max(crease_edge_before, 1e-6), 4),
        "texture_std_repaired": round(float(hf_bg[region].std()), 3),
        "texture_std_paper_ref": round(float(hf_ref.std()), 3),
        "L_mean_repaired": round(float(bg_L[region].mean()), 2),
        "L_mean_paper_ref": round(float(ref_L.mean()), 2),
    }
    return BackgroundResult(background=bg, repair_region=region, block_fill=bm.astype(np.uint8), stats=stats)
