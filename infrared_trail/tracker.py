"""轨迹关联：把逐帧剪影串成个体轨迹并处理交叉叠压。

关联依据：门限内的位置衔接 + 位移方向连续性 + 变速范围内可衔接的速度。
交叉帧（两个连通体合并为一个）不产生新轨迹，而是依据交叉前后的
方向与质心速度连续性把叠压位置同时归属给两条轨迹，确保不被合并成一条。
"""

from dataclasses import dataclass, field

import numpy as np

from .config import THRESH
from .segments import Segment


@dataclass
class Track:
    track_id: int
    positions: dict = field(default_factory=dict)   # frame -> (x, y)
    velocities: dict = field(default_factory=dict)  # frame -> (vx, vy)
    merged_frames: list = field(default_factory=list)
    active: bool = True

    def last_frame(self):
        return max(self.positions)

    def reference_velocity(self):
        """交叉预测用速度：优先取最近的非叠压实测帧速度。"""
        for f in sorted(self.positions, reverse=True):
            if f not in self.merged_frames and \
                    np.linalg.norm(self.velocities[f]) > 1e-6:
                return self.velocities[f].copy()
        return self.velocities[self.last_frame()].copy()

    def predict(self, frame):
        f0 = self.last_frame()
        v = self.reference_velocity()
        return self.positions[f0] + v * (frame - f0)


def _assoc_cost(track: Track, seg: Segment, frame):
    """门限 + 方向 + 速度连续性的关联代价；不可关联返回 inf。"""
    pred = track.predict(frame)
    dist = float(np.linalg.norm(seg.centroid - pred))
    if dist > THRESH.max_gate:
        return np.inf
    v_prev = track.reference_velocity()
    speed_prev = float(np.linalg.norm(v_prev))
    v_new = seg.centroid - track.positions[track.last_frame()]
    speed_new = float(np.linalg.norm(v_new))
    gap = frame - track.last_frame()
    if speed_prev > 1e-6:
        ratio = speed_new / (speed_prev * max(gap, 1))
        if not (THRESH.speed_ratio_lo <= ratio <= THRESH.speed_ratio_hi):
            return np.inf
        cos_ang = float(np.dot(v_prev, v_new) /
                         (np.linalg.norm(v_prev) * np.linalg.norm(v_new) + 1e-9))
        cos_ang = np.clip(cos_ang, -1, 1)
        if np.degrees(np.arccos(cos_ang)) > THRESH.direction_tol_deg:
            return np.inf
    return dist


def build_tracks(segments_per_frame, n_frames):
    """从逐帧 Segment 列表累积轨迹场。"""
    tracks = []
    next_id = 0

    for f in range(n_frames):
        segs = segments_per_frame[f]
        # 一帧只有一个连通体且两条活跃轨迹都预测到其附近 => 交叉叠压
        active = list(tracks)
        if len(segs) == 1 and len(active) >= 2:
            seg = segs[0]
            near = [t for t in active
                    if np.linalg.norm(t.predict(f) - seg.centroid)
                    < THRESH.max_gate]
            if len(near) >= 2:
                seg.merged = True
                for t in near:
                    # 按该轨迹交叉前速度预测各自位置，避免把合并质心
                    # 同时记到两条轨迹上（保证交叉前后方向/速度连续）
                    v = t.velocities[t.last_frame()].copy()
                    t.positions[f] = t.predict(f)
                    t.velocities[f] = v
                    t.merged_frames.append(f)
                    t.active = True
                continue

        # 常规贪心关联：按代价矩阵全局最小匹配
        live = [t for t in active if f - t.last_frame() <= 4]
        costs = np.full((len(live), len(segs)), np.inf)
        for i, t in enumerate(live):
            for j, seg in enumerate(segs):
                costs[i, j] = _assoc_cost(t, seg, f)
        used_seg = set()
        order = np.dstack(np.unravel_index(
            np.argsort(costs, axis=None), costs.shape))[0]
        for i, j in order:
            if j in used_seg or not np.isfinite(costs[i, j]):
                continue
            t = live[i]
            seg = segs[j]
            prev_pos = t.positions[t.last_frame()].copy()
            t.positions[f] = seg.centroid.copy()
            t.velocities[f] = seg.centroid - prev_pos
            t.active = True
            used_seg.add(j)
        for j, seg in enumerate(segs):
            if j not in used_seg:
                # 先尝试挂到门限内最近的失活/交叉轨迹（仅方向连续）
                nearest, nearest_d = None, np.inf
                for t in live:
                    d = float(np.linalg.norm(
                        seg.centroid - t.predict(f)))
                    if d < nearest_d:
                        nearest, nearest_d = t, d
                if nearest is not None and nearest_d < THRESH.max_gate:
                    v_ref = nearest.reference_velocity()
                    v_new = seg.centroid - nearest.positions[nearest.last_frame()]
                    if np.linalg.norm(v_ref) > 1e-6 and \
                            np.linalg.norm(v_new) > 1e-6:
                        cos_ang = float(np.dot(v_ref, v_new) / (
                            np.linalg.norm(v_ref) * np.linalg.norm(v_new)))
                        if np.degrees(np.arccos(
                                np.clip(cos_ang, -1, 1))) <= \
                                THRESH.direction_tol_deg:
                            nearest.positions[f] = seg.centroid.copy()
                            nearest.velocities[f] = v_new
                            nearest.active = True
                            used_seg.add(j)
                            continue
                t = Track(next_id)
                next_id += 1
                t.positions[f] = seg.centroid.copy()
                t.velocities[f] = (seg.ncc_shift.copy()
                                   if np.linalg.norm(seg.ncc_shift) > 0
                                   else np.zeros(2))
                tracks.append(t)

    # 交叉遮挡区间回填：用交叉前后实测位置做线性插值，
    # 保证叠压帧的归属位置与前后速度方向连续、偏差受控。
    for t in tracks:
        merged = sorted(t.merged_frames)
        if not merged:
            continue
        lo, hi = min(merged), max(merged)
        before = max((f for f in t.positions if f < lo), default=None)
        after = min((f for f in t.positions if f > hi), default=None)
        if before is None or after is None:
            continue
        p0, p1 = t.positions[before], t.positions[after]
        for f in range(lo, hi + 1):
            frac = (f - before) / (after - before)
            t.positions[f] = p0 + (p1 - p0) * frac
            t.velocities[f] = (p1 - p0) / (after - before)

    # 用 NCC 位移平滑叠压帧速度（交叉前后方向连续性）
    for t in tracks:
        frames = sorted(t.positions)
        for k in range(1, len(frames)):
            f0, f1 = frames[k - 1], frames[k]
            if f1 - f0 == 1 and np.linalg.norm(t.velocities[f1]) < 1e-6:
                t.velocities[f1] = t.positions[f1] - t.positions[f0]
    return tracks


def compare_tracks(tracks, sample):
    """与解析轨迹真值逐帧比对位置偏差，返回每条估计轨迹的匹配报告。"""
    truth = sample.tracks
    reports = []
    used_truth = set()
    for t in tracks:
        best = None
        for gt in truth:
            if gt.track_id in used_truth:
                continue
            errs = []
            for f in sorted(t.positions):
                if f < len(gt.positions):
                    errs.append(np.linalg.norm(t.positions[f] -
                                                gt.positions[f]))
            if errs and (best is None or np.mean(errs) < best[1]):
                best = (gt, np.mean(errs))
        if best is None:
            continue
        gt = best[0]
        used_truth.add(gt.track_id)
        violations = []
        for f in sorted(t.positions):
            est, gtv = t.positions[f], gt.positions[f]
            dx, dy = est[0] - gtv[0], est[1] - gtv[1]
            if np.hypot(dx, dy) > THRESH.track_tol:
                violations.append((f, float(dx), float(dy)))
        reports.append({
            "est_id": t.track_id, "truth_id": gt.track_id,
            "name": gt.name, "n_frames": len(t.positions),
            "mean_err": float(best[1]),
            "max_err": float(max(
                np.linalg.norm(t.positions[f] - gt.positions[f])
                for f in t.positions)),
            "violations": violations,
            "merged_frames": list(t.merged_frames)})
    return reports

