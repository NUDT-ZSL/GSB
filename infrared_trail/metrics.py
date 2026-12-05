"""量化指标：SSIM、质心逐帧偏差、确定性逐字节校验。"""

import hashlib

import numpy as np

from .config import THRESH


def _gaussian_window(size=7, sigma=1.5):
    ax = np.arange(size) - (size - 1) / 2.0
    g = np.exp(-(ax ** 2) / (2 * sigma ** 2))
    g /= g.sum()
    return np.outer(g, g)


def _filter2d(img, window):
    """same 尺寸的二维相关，FFT 实现（等价于高斯窗滑动统计）。"""
    h, w = img.shape
    kh, kw = window.shape
    padded = np.pad(img, ((kh // 2, kh // 2), (kw // 2, kw // 2)),
                    mode="edge")
    full = np.real(np.fft.ifft2(
        np.fft.fft2(padded) * np.fft.fft2(np.flip(window), padded.shape)))
    return full[kh - 1:kh - 1 + h, kw - 1:kw - 1 + w]


def ssim(img_a: np.ndarray, img_b: np.ndarray,
         data_range: float = 255.0) -> float:
    """单帧结构相似度（7x7 高斯窗，Wang 等 2004 定义）。"""
    a = img_a.astype(np.float64)
    b = img_b.astype(np.float64)
    window = _gaussian_window()
    c1 = (0.01 * data_range) ** 2
    c2 = (0.03 * data_range) ** 2
    mu_a = _filter2d(a, window)
    mu_b = _filter2d(b, window)
    va = _filter2d(a * a, window) - mu_a ** 2
    vb = _filter2d(b * b, window) - mu_b ** 2
    vab = _filter2d(a * b, window) - mu_a * mu_b
    num = (2 * mu_a * mu_b + c1) * (2 * vab + c2)
    den = (mu_a ** 2 + mu_b ** 2 + c1) * (va + vb + c2)
    return float(np.mean(num / den))


def mean_ssim(seq_a, seq_b):
    return float(np.mean([ssim(seq_a[f], seq_b[f])
                          for f in range(seq_a.shape[0])]))


def compare_centroids(segments_per_frame, sample):
    """逐帧质心与解析真值比对，超容差列出偏差分量。"""
    rows, violations = [], []
    merged_notes = []
    for f, segs in enumerate(segments_per_frame):
        is_merged = any(getattr(s, "merged", False) for s in segs)
        if is_merged:
            # 交叉叠压帧只有一个合并连通体，个体质心无法直接分割，
            # 改由轨迹模块的预测/插值归属，这里仅记录不按个体计偏差。
            merged_notes.append({
                "frame": f,
                "merged_centroid": [float(v) for v in segs[0].centroid],
                "truth_centroids": {
                    str(k): list(v) for k, v in sample.centroids[f].items()}})
            continue
        for track_id, (gx, gy) in sample.centroids[f].items():
            if not segs:
                continue
            seg = min(segs, key=lambda s: np.hypot(
                s.centroid[0] - gx, s.centroid[1] - gy))
            dx = float(seg.centroid[0] - gx)
            dy = float(seg.centroid[1] - gy)
            err = float(np.hypot(dx, dy))
            rows.append((f, track_id, err))
            if err > THRESH.centroid_tol:
                violations.append({"frame": f, "track_id": track_id,
                                   "dx": dx, "dy": dy, "err": err})
    return {
        "mean_err": float(np.mean([r[2] for r in rows])) if rows else None,
        "max_err": float(max(r[2] for r in rows)) if rows else None,
        "violations": violations,
        "n_compared": len(rows),
        "merged_frames_excluded": merged_notes}


def digest_sample(sample) -> str:
    """对帧数据与核心真值做 SHA256，用于确定性校验。"""
    h = hashlib.sha256()
    h.update(sample.observed.tobytes())
    h.update(sample.sharp.tobytes())
    for t in sample.tracks:
        h.update(t.positions.tobytes())
        h.update(t.psf_angles.tobytes())
        h.update(t.psf_lengths.tobytes())
        for k in t.psf_kernels:
            h.update(k.tobytes())
    return h.hexdigest()


def pixel_diff_count(a: np.ndarray, b: np.ndarray) -> int:
    """两个数组逐像素不一致的元素个数（精确相等比较）。"""
    return int(np.count_nonzero(~np.equal(a, b)))

