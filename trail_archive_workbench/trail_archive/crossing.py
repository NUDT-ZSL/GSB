"""印章覆盖文字交叉区：笔顺样例方向场 + 两侧方向连续性归属。

不使用真值：仅依赖扫描图、Lab 分割结果与随图附带的人工笔顺样例 JSON。
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Any

import numpy as np
from PIL import Image, ImageDraw

from .imaging import (
    blur_float,
    connected_components,
    dilate,
    erode,
    resample_polyline,
    structure_tensor,
)
from .lab import line_angle_diff


@dataclass
class CrossingResult:
    assignment: np.ndarray          # HxW uint8: 0 非交叉区 1 判文字 2 判印章
    zone_mask: np.ndarray           # HxW bool 分析走廊
    cross_text_mask: np.ndarray     # HxW bool 交叉区判为文字的像素
    dir_angle: np.ndarray           # HxW float32 方向场（度，模180；-1 无效）
    dir_coh: np.ndarray
    tracks: list[dict[str, Any]] = field(default_factory=list)
    stats: dict[str, Any] = field(default_factory=dict)


def load_exemplars(json_path: str | Path) -> tuple[np.ndarray, list[dict[str, Any]]]:
    import json
    from pathlib import Path

    with Path(json_path).open("r", encoding="utf-8") as fh:
        data = json.load(fh)
    bank = np.asarray(data.get("direction_bank_deg", []), dtype=np.float32)
    return bank, data.get("exemplars", [])


def angle_prior_kde(angle: float, bank: np.ndarray, bandwidth: float = 9.0) -> float:
    """无向角度在笔顺方向库上的高斯核密度（归一化到近似概率）。"""
    if bank.size == 0:
        return 0.5
    d = np.abs((bank - angle + 90.0) % 180.0 - 90.0)
    return float(np.exp(-0.5 * (d / bandwidth) ** 2).mean())


def best_exemplar(angle: float, exemplars: list[dict[str, Any]]) -> dict[str, Any]:
    if not exemplars:
        return {"id": None, "angle_diff_deg": None}
    best = min(exemplars, key=lambda e: line_angle_diff(angle, float(e.get("primary_direction_deg", 0))))
    return {
        "id": best["id"],
        "name": best.get("name"),
        "primary_direction_deg": best.get("primary_direction_deg"),
        "angle_diff_deg": round(float(line_angle_diff(angle, float(best.get("primary_direction_deg", 0)))), 2),
        "prior_kde": round(angle_prior_kde(angle, _bank_from(exemplars)), 3),
    }


def _bank_from(exemplars: list[dict[str, Any]]) -> np.ndarray:
    angles = []
    for ex in exemplars:
        angles.extend(ex.get("sampled_directions_deg", [ex.get("primary_direction_deg", 0)]))
    return np.asarray(angles, dtype=np.float32)


def ribbon_mask(shape: tuple[int, int], centerline: np.ndarray, width: float) -> np.ndarray:
    """沿中心线绘制圆头带状掩膜。"""
    h, w = shape
    img = Image.new("L", (w, h), 0)
    draw = ImageDraw.Draw(img)
    pts = resample_polyline(np.asarray(centerline, dtype=np.float64), spacing=1.6)
    iw = max(1, int(round(width)))
    draw.line([tuple(p) for p in pts], fill=255, width=iw, joint="curve")
    r = width * 0.5
    for x, y in pts[::2]:
        draw.ellipse([x - r, y - r, x + r, y + r], fill=255)
    return np.asarray(img, dtype=np.uint8) > 127


def measure_stroke_width(mask: np.ndarray, x: float, y: float, angle_deg: float,
                         max_half: int = 20) -> float:
    """沿笔画法向剖面测量连续墨迹宽度。"""
    h, w = mask.shape
    nx = -math.sin(math.radians(angle_deg))
    ny = math.cos(math.radians(angle_deg))  # 法向（角度沿笔画方向）
    cx, cy = int(round(x)), int(round(y))
    if not (0 <= cx < w and 0 <= cy < h) or not mask[cy, cx]:
        # 吸附到最近前景
        ys, xs = np.where(mask)
        if xs.size == 0:
            return 8.0
        j = int(np.argmin((xs - x) ** 2 + (ys - y) ** 2))
        cx, cy = int(xs[j]), int(ys[j])
    runs = []
    for sign in (1, -1):
        count = 0
        for k in range(0, max_half + 1):
            px = int(round(cx + sign * k * nx))
            py = int(round(cy + sign * k * ny))
            if 0 <= px < w and 0 <= py < h and mask[py, px]:
                count += 1
            else:
                break
        runs.append(count)
    return float(max(6.0, min(26.0, (runs[0] + runs[1]) * 1.0)))


def _circular_mean_angle(angles: np.ndarray, weights: np.ndarray | None = None) -> float:
    if angles.size == 0:
        return 0.0
    rad = np.radians(angles)
    if weights is None:
        s, c = np.sin(rad).mean(), np.cos(rad).mean()
    else:
        w = weights + 1e-6
        s, c = (np.sin(rad) * w).sum() / w.sum(), (np.cos(rad) * w).sum() / w.sum()
    return float((np.degrees(np.arctan2(s, c)) + 180.0) % 180.0)


def pca_axis_angle(coords: np.ndarray) -> float:
    """对笔画组件像素坐标做 PCA，返回主轴线无向角度（度，模180）。"""
    coords = np.asarray(coords, dtype=np.float64)
    if coords.shape[0] < 3:
        return 0.0
    mean = coords.mean(axis=0)
    cov = np.cov((coords - mean).T)
    eigvals, eigvecs = np.linalg.eigh(cov)
    axis = eigvecs[:, int(np.argmax(eigvals))]
    return float(math.degrees(math.atan2(axis[1], axis[0])) % 180.0)


def analyze_crossing(
    scan: np.ndarray,
    seg,
    exemplar_json: str | Path,
    *,
    seed: int = 20261205,
) -> CrossingResult:
    h, w = scan.shape[:2]
    bank, exemplars = load_exemplars(exemplar_json)
    L = seg.feats["L"]
    seal = seg.seal_mask_init
    text_init = seg.text_mask_init

    # 局部明度亏缺：章内笔画表现为红色印面中的局部变暗脊
    L_local = blur_float(L, 7.0)
    rel_dark = np.clip((L_local - L) / 22.0, 0.0, 1.0).astype(np.float32)
    line_angle, coh, _, _ = structure_tensor(rel_dark, sigma_grad=1.3, sigma_tensor=2.6)

    dir_angle = np.full((h, w), -1.0, dtype=np.float32)
    dir_coh = coh.astype(np.float32)

    # ------------------------------------------------------------ 接触点
    text_out = text_init & ~dilate(seal, 2)
    comp_labels, n_comp = connected_components(text_out, min_area=18)
    seal_d3 = dilate(seal, 3)
    contacts: list[dict[str, Any]] = []
    for lid in range(1, n_comp + 1):
        comp = comp_labels == lid
        if not (comp & seal_d3).any():
            continue
        ys, xs = np.where(comp)
        # 距印章最近的像素作为接触点
        seal_ys, seal_xs = np.where(seal)
        if seal_ys.size == 0:
            continue
        # 分块距离近似：用接触区域膨胀判定即可，取质心最近印章边界
        cy_f, cx_f = float(ys.mean()), float(xs.mean())
        d2 = (seal_ys - cy_f) ** 2 + (seal_xs - cx_f) ** 2
        j = int(np.argmin(d2))
        contact_y, contact_x = int(seal_ys[j]), int(seal_xs[j])
        # 接触点取组件内最靠近该印章点的像素
        jc = int(np.argmin((xs - contact_x) ** 2 + (ys - contact_y) ** 2))
        px, py = float(xs[jc]), float(ys[jc])
        ang = pca_axis_angle(np.stack([xs, ys], axis=1))
        width = measure_stroke_width(text_init, px, py, ang)
        contacts.append({
            "contact_id": f"C{len(contacts) + 1}",
            "comp_id": lid,
            "x": round(px, 2), "y": round(py, 2),
            "angle_deg": round(ang, 2), "width_px": round(width, 2),
            "component_area": int(comp.sum()),
        })

    # ------------------------------------------------------------ 配对
    pairs: list[dict[str, Any]] = []
    used: set[str] = set()
    candidates = []
    for i in range(len(contacts)):
        for j in range(i + 1, len(contacts)):
            a, b = contacts[i], contacts[j]
            dx, dy = b["x"] - a["x"], b["y"] - a["y"]
            dist = math.hypot(dx, dy)
            if dist < 24 or dist > 460:
                continue
            chord = math.degrees(math.atan2(dy, dx)) % 180.0
            ea = line_angle_diff(a["angle_deg"], chord)
            eb = line_angle_diff(b["angle_deg"], chord)
            if ea > 32 or eb > 32:
                continue
            if line_angle_diff(a["angle_deg"], b["angle_deg"]) > 28:
                continue
            mx, my = (a["x"] + b["x"]) / 2, (a["y"] + b["y"]) / 2
            my_i, mx_i = int(round(my)), int(round(mx))
            mid_inside = 0 <= my_i < h and 0 <= mx_i < w and seal[my_i, mx_i]
            score = float(ea + eb + dist * 0.015 + (0.0 if mid_inside else 12.0))
            candidates.append((score, i, j, chord, dist, ea, eb, mid_inside))
    candidates.sort(key=lambda t: t[0])
    for score, i, j, chord, dist, ea, eb, mid_inside in candidates:
        if contacts[i]["contact_id"] in used or contacts[j]["contact_id"] in used:
            continue
        used.add(contacts[i]["contact_id"])
        used.add(contacts[j]["contact_id"])
        pairs.append({"a": contacts[i], "b": contacts[j], "chord": chord, "dist": dist,
                      "err_a": float(ea), "err_b": float(eb), "mid_inside": bool(mid_inside),
                      "score": round(score, 3)})

    tracks: list[dict[str, Any]] = []
    assignment = np.zeros((h, w), dtype=np.uint8)
    zone = np.zeros((h, w), dtype=bool)
    text_pix_total = 0
    conf_sum = 0.0
    conf_w = 0
    low_conf_pixels = 0
    zone_pixels = 0

    def _assign_track(track: dict[str, Any], centerline: np.ndarray, phi: float,
                      width: float, status: str, conf_base: float) -> None:
        nonlocal text_pix_total, conf_sum, conf_w, low_conf_pixels, zone_pixels
        core = ribbon_mask((h, w), centerline, width + 1.5)
        wide = ribbon_mask((h, w), centerline, width + 5.0)
        zone_here = seal & wide
        ys, xs = np.where(zone_here)
        if ys.size == 0:
            track["assignment"] = {"zone_pixels": 0, "text_pixels": 0, "seal_pixels": 0,
                                   "mean_confidence": None}
            return
        ad = line_angle_diff(line_angle[ys, xs], phi)
        coh_v = coh[ys, xs]
        o = coh_v * np.exp(-((ad / 20.0) ** 2)) + (1.0 - coh_v) * 0.5
        c = rel_dark[ys, xs]
        in_core = core[ys, xs]
        in_wide = wide[ys, xs]
        if status == "interior_unresolved":
            is_text = in_core & (c > 0.16)
            conf = np.clip(0.42 + 0.25 * o + 0.25 * c, 0.0, 0.7)
        else:
            is_text = (in_core & ((o > 0.42) | (c > 0.20))) | (
                in_wide & (~in_core) & (c > 0.42) & (o > 0.5))
            conf = np.clip(conf_base + 0.25 * o + 0.2 * c - 0.1 * np.abs(ad) / 90.0, 0.0, 0.99)
        text_idx = np.where(is_text)[0]
        text_yx = (ys[text_idx], xs[text_idx])
        assignment[text_yx] = 1
        zone[ys, xs] = True
        # 区域内未判文字的像素记为印章归属
        seal_idx = np.where(~is_text)[0]
        assignment[ys[seal_idx], xs[seal_idx]] = 2
        zone_pixels += int(ys.size)
        text_pix_total += int(is_text.sum())
        if text_idx.size:
            conf_sum += float(conf[text_idx].sum())
            conf_w += int(text_idx.size)
            low_conf_pixels += int((conf[text_idx] < 0.72).sum())
        low_conf_pixels += int(((~is_text) & (c > 0.25)).sum())
        # 方向场
        dir_angle[core] = phi
        track["assignment"] = {
            "zone_pixels": int(ys.size),
            "text_pixels": int(is_text.sum()),
            "seal_pixels": int((~is_text).sum()),
            "mean_confidence": round(float(conf[text_idx].mean()), 4) if text_idx.size else None,
        }

    # ---- 配对轨道
    for pi, pair in enumerate(pairs):
        a, b = pair["a"], pair["b"]
        p_a = np.array([a["x"], a["y"]], dtype=np.float64)
        p_b = np.array([b["x"], b["y"]], dtype=np.float64)
        centerline = np.stack([p_a, p_b], axis=0)
        phi = pair["chord"]
        width = float(np.clip((a["width_px"] + b["width_px"]) * 0.5, 6.0, 16.0))
        ex = best_exemplar(phi, exemplars)
        side_cont = {
            "left_contact": a["contact_id"], "right_contact": b["contact_id"],
            "side_angles_deg": [a["angle_deg"], b["angle_deg"]],
            "chord_angle_deg": round(phi, 2),
            "angle_errors_deg": [pair["err_a"], pair["err_b"]],
            "distance_px": round(pair["dist"], 1),
            "midpoint_inside_seal": pair["mid_inside"],
        }
        basis = (
            f"两侧接触点 {a['contact_id']}/{b['contact_id']} 处笔画方向 "
            f"{a['angle_deg']}°/{b['angle_deg']}° 与连线方向 {phi:.1f}° 角差 "
            f"{pair['err_a']:.1f}°/{pair['err_b']:.1f}°（均<32°），"
            f"匹配笔顺样例 {ex['id']}（角差 {ex['angle_diff_deg']}°，方向库先验 {ex.get('prior_kde')}）；"
            f"沿带状中心线结构张量方向连续、局部明度亏缺支持墨迹，故交叉像素判归文字层。"
        )
        track = {
            "track_id": f"T{pi + 1:02d}",
            "role": "paired_crossing",
            "status": "paired",
            "centerline_px": [[round(float(x), 2), round(float(y), 2)] for x, y in
                             resample_polyline(centerline, spacing=6.0)],
            "width_px": round(width, 2),
            "direction_deg": round(phi, 2),
            "matched_exemplar": ex,
            "side_continuity": side_cont,
            "confidence": None,
            "basis": basis,
        }
        _assign_track(track, centerline, phi, width, "paired", conf_base=0.72)
        track["confidence"] = track["assignment"]["mean_confidence"]
        tracks.append(track)

    # ---- 未配对接触：单侧延伸轨道（低置信）
    paired_contact_ids = {c["contact_id"] for p in pairs for c in (p["a"], p["b"])}
    for ci, contact in enumerate(contacts):
        if contact["contact_id"] in paired_contact_ids:
            continue
        ang = contact["angle_deg"]
        # 朝向印章中心的方向符号
        seal_ys, seal_xs = np.where(seal)
        if seal_ys.size:
            sc = np.array([seal_xs.mean(), seal_ys.mean()])
            cpos = np.array([contact["x"], contact["y"]])
            inward = sc - cpos
            v = np.array([math.cos(math.radians(ang)), math.sin(math.radians(ang))])
            if float(np.dot(v, inward)) < 0:
                v = -v
            end = cpos + v * 40.0
        else:
            cpos = np.array([contact["x"], contact["y"]])
            end = cpos + np.array([math.cos(math.radians(ang)), math.sin(math.radians(ang))]) * 40
        centerline = np.stack([cpos, end], axis=0)
        phi = math.degrees(math.atan2(end[1] - cpos[1], end[0] - cpos[0])) % 180
        ex = best_exemplar(phi, exemplars)
        track = {
            "track_id": f"T{len(tracks) + 1:02d}",
            "role": "one_sided_extension",
            "status": "one_sided",
            "centerline_px": [[round(float(x), 2), round(float(y), 2)] for x, y in centerline],
            "width_px": contact["width_px"],
            "direction_deg": round(phi, 2),
            "matched_exemplar": ex,
            "side_continuity": {"contact": contact["contact_id"], "contact_angle_deg": ang},
            "confidence": None,
            "basis": f"接触点 {contact['contact_id']} 仅有一侧可见，沿 {ex['id']} 方向先验向内保守延伸 40px，连续性证据不足，标记低置信。",
        }
        _assign_track(track, centerline, phi, contact["width_px"], "one_sided", conf_base=0.5)
        track["confidence"] = track["assignment"]["mean_confidence"]
        tracks.append(track)

    # ---- 章内孤立脊候选（整笔被盖、两侧无可见笔画的难例）
    track_corridor = np.zeros((h, w), dtype=bool)
    for tr in tracks:
        cl = np.asarray(tr["centerline_px"], dtype=np.float64)
        if cl.shape[0] >= 2:
            track_corridor |= ribbon_mask((h, w), cl, float(tr.get("width_px", 8)) + 6.0)
    # 内缩 16px 排除印章外边缘与外圈环纹；剔除已有轨道走廊（真交叉笔画已配对）
    candidate_zone = erode(seal, 16) & ~dilate(track_corridor, 4)
    ridge = (rel_dark > 0.26) & candidate_zone
    ridge_labels, n_ridge = connected_components(ridge, min_area=12)
    for rid in range(1, n_ridge + 1):
        comp = ridge_labels == rid
        area = int(comp.sum())
        strength = float(rel_dark[comp].mean())
        if area < 12 or area > 300 or strength < 0.55:
            continue
        ys, xs = np.where(comp)
        coords = np.stack([xs, ys], axis=1).astype(np.float64)
        mean = coords.mean(axis=0)
        cov = np.cov((coords - mean).T)
        eigvals, eigvecs = np.linalg.eigh(cov)
        order = np.argsort(eigvals)[::-1]
        eigvals = eigvals[order]
        axis = eigvecs[:, order[0]]
        major_len = float(4 * math.sqrt(max(eigvals[0], 1e-6)))
        elong = float(math.sqrt(max(eigvals[0], 1e-6) / max(eigvals[1], 1e-6)))
        if major_len < 12 or major_len > 72 or elong < 2.6:
            continue
        proj = (coords - mean) @ axis
        p0 = mean + axis * (proj.min() - 3)
        p1 = mean + axis * (proj.max() + 3)
        # 孤立性：外扩 9px 环带内其他脊像素稀少
        isolated = dilate(comp, 9) & ~dilate(comp, 2)
        ring_ridge = float((ridge & isolated).sum())
        if ring_ridge > max(12, 0.4 * area):
            continue
        phi = math.degrees(math.atan2(axis[1], axis[0])) % 180
        width = float(np.clip(area / max(major_len, 1) * 1.5, 6.0, 11.0))
        ex = best_exemplar(phi, exemplars)
        track = {
            "track_id": f"T{len(tracks) + 1:02d}",
            "role": "interior_fully_covered",
            "status": "interior_unresolved",
            "centerline_px": [[round(float(p0[0]), 2), round(float(p0[1]), 2)],
                              [round(float(p1[0]), 2), round(float(p1[1]), 2)]],
            "width_px": round(width, 2),
            "direction_deg": round(phi, 2),
            "matched_exemplar": ex,
            "ridge_geometry": {"area": area, "major_len_px": round(major_len, 1),
                              "elongation": round(elong, 2), "ring_ridge_pixels": int(ring_ridge),
                              "strength": round(strength, 3),
                              "centroid_px": [round(float(mean[0]), 1), round(float(mean[1]), 1)]},
            "side_continuity": None,
            "confidence": None,
            "basis": (
                f"印章内部发现孤立暗色脊组件（面积 {area}，长轴 {major_len:.0f}px，延伸率 {elong:.1f}），"
                f"无两侧接触点可做方向连续性验证；其方向 {phi:.1f}° 与笔顺样例 {ex['id']} "
                f"（角差 {ex['angle_diff_deg']}°）一致，按样例方向场低置信归为文字，需人工复核。"
            ),
        }
        _assign_track(track, np.stack([p0, p1], axis=0), phi, width,
                       "interior_unresolved", conf_base=0.5)
        track["confidence"] = track["assignment"]["mean_confidence"]
        tracks.append(track)

    cross_text_mask = assignment == 1
    n_zone = int((assignment > 0).sum())
    n_text = int((assignment == 1).sum())
    n_seal = int((assignment == 2).sum())
    conf_mean = round(conf_sum / conf_w, 4) if conf_w else 1.0
    stats = {
        "crossing_zone_pixels": n_zone,
        "crossing_text_pixels": n_text,
        "crossing_seal_pixels": n_seal,
        "crossing_text_ratio": round(n_text / n_zone, 4) if n_zone else 0.0,
        "crossing_seal_ratio": round(n_seal / n_zone, 4) if n_zone else 0.0,
        "track_count": len(tracks),
        "tracks_paired": sum(1 for t in tracks if t["status"] == "paired"),
        "tracks_one_sided": sum(1 for t in tracks if t["status"] == "one_sided"),
        "tracks_interior": sum(1 for t in tracks if t["status"] == "interior_unresolved"),
        "assignment_conf_mean": conf_mean,
        "low_conf_pixels": int(low_conf_pixels),
        "ambiguous_ratio": round(low_conf_pixels / n_zone, 4) if n_zone else 0.0,
        "contact_count": len(contacts),
        "pair_count": len(pairs),
    }
    return CrossingResult(
        assignment=assignment, zone_mask=zone, cross_text_mask=cross_text_mask,
        dir_angle=dir_angle, dir_coh=dir_coh, tracks=tracks, stats=stats,
    )


def colorize_direction(dir_angle: np.ndarray, coh: np.ndarray) -> np.ndarray:
    """把无向方向角编码为 HSV 彩色方向场图（无效像素白色）。"""
    import colorsys

    h, w = dir_angle.shape
    rgb = np.full((h, w, 3), 255, dtype=np.uint8)
    valid = dir_angle >= 0
    hue = (dir_angle[valid] / 180.0)  # 0..1 对应 0..180 映射到色环半周
    sat = np.clip(0.35 + 0.65 * coh[valid], 0, 1)
    val = np.clip(0.45 + 0.55 * coh[valid], 0, 1)
    out = np.zeros((h, valid.sum(), 3), dtype=np.uint8)
    for i in range(valid.sum()):
        r, g, b = colorsys.hsv_to_rgb(float(hue[i]), float(sat[i]), float(val[i]))
        out[0, i] = [int(r * 255), int(g * 255), int(b * 255)]
    rgb[valid] = out[0]
    return rgb
