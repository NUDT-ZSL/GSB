"""沿估计轨迹逐帧合成曝光区间内的拖影点扩散函数(PSF)。

由轨迹逐点速度确定该帧直线拖影方向与长度，在曝光区间的多个
子时刻上累加剪影位置，生成方向/长度随帧变化的归一化线性核，
并与样本内嵌的解析核真值逐帧比对方向角与长度偏差。
"""

import numpy as np

from .config import CONFIG, THRESH
from .tracker import Track


def line_kernel_from_delta(delta: np.ndarray) -> np.ndarray:
    """根据位移向量 (dx, dy) 生成归一化线性 PSF。"""
    length = float(np.hypot(delta[0], delta[1]))
    steps = max(int(np.ceil(length)) + 1, 2)
    ts = np.linspace(0.0, 1.0, steps)
    pts = ts[:, None] * delta[None, :]
    rint = np.rint(pts).astype(np.int64)
    min_xy = rint.min(axis=0)
    max_xy = rint.max(axis=0)
    kernel = np.zeros((max_xy[1] - min_xy[1] + 1,
                       max_xy[0] - min_xy[0] + 1), dtype=np.float64)
    for x, y in rint:
        kernel[y - min_xy[1], x - min_xy[0]] += 1.0
    kernel /= kernel.sum()
    return kernel


def synthesize_psf(track: Track, n_frames: int,
                   exposure: float = CONFIG.exposure,
                   substeps: int = CONFIG.psf_substeps):
    """逐帧返回 (angle, length, kernel)，并给出曝光起止位置。"""
    result = {}
    frames = sorted(track.positions)
    pos = np.array([track.positions[f] for f in frames])

    def interp(q):
        q = np.clip(q, frames[0], frames[-1])
        lo = int(np.floor(q))
        hi = min(lo + 1, frames[-1])
        frac = q - lo
        p_lo = track.positions.get(lo, track.positions[frames[0]])
        p_hi = track.positions.get(hi, p_lo)
        return p_lo * (1 - frac) + p_hi * frac

    for f in frames:
        ts = f + np.linspace(-0.5, 0.5, substeps) * exposure
        sub = np.stack([interp(q) for q in ts])
        delta = sub[-1] - sub[0]
        length = float(np.hypot(delta[0], delta[1]))
        angle = float(np.arctan2(delta[1], delta[0]))
        kernel = line_kernel_from_delta(delta)
        result[f] = {"angle": angle, "length": length,
                     "kernel": kernel, "start": sub[0], "end": sub[-1]}
    return result


def _angle_diff(a, b):
    """方向角的最小夹角（拖影无极性，限制在 [0, pi/2]）。"""
    d = abs((a - b + np.pi / 2) % np.pi - np.pi / 2)
    return min(d, np.pi - d)


def compare_psf(est_psf_by_track, sample):
    """逐帧比对估计核与解析核的方向角/长度偏差。"""
    reports = []
    for est_id, psf_map in est_psf_by_track.items():
        gt = next((g for g in sample.tracks if g.track_id == est_id), None)
        if gt is None:
            # 退化情况下按顺序匹配
            gt = sample.tracks[est_id] if est_id < len(sample.tracks) else None
        if gt is None:
            continue
        violations = []
        rows = []
        for f, item in sorted(psf_map.items()):
            ang_err = np.degrees(_angle_diff(item["angle"],
                                             gt.psf_angles[f]))
            len_err = abs(item["length"] - gt.psf_lengths[f])
            rows.append((f, float(ang_err), float(len_err)))
            if (ang_err > THRESH.kernel_angle_tol_deg or
                    len_err > THRESH.kernel_len_tol):
                violations.append({
                    "frame": f, "angle_err_deg": float(ang_err),
                    "len_err_px": float(len_err),
                    "est_angle": float(item["angle"]),
                    "truth_angle": float(gt.psf_angles[f]),
                    "est_len": float(item["length"]),
                    "truth_len": float(gt.psf_lengths[f])})
        reports.append({
            "track_id": gt.track_id, "name": gt.name,
            "mean_angle_err": float(np.mean([r[1] for r in rows])),
            "max_angle_err": float(max(r[1] for r in rows)),
            "mean_len_err": float(np.mean([r[2] for r in rows])),
            "max_len_err": float(max(r[2] for r in rows)),
            "violations": violations})
    return reports

