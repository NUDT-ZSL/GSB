"""增量重建（业务需求 6）与逐像素一致性比对（业务需求 7）。

变更类型：
  - 替换某一帧（replace_frame）：该帧 LR 数据与其真值变换更新；
    若替换的是参考帧，依据帧间配准依赖闭包，所有帧的相对配准
    都受影响（帧级依赖闭包 = 全部帧）。
  - 调整配准搜索范围（new_search_range）：重新估计全部帧，
    受影响帧 = 估计矩阵发生变化的帧集合（可能为空）。

依赖闭包圈定：
  1) 帧级闭包：配准依赖图（帧 i 依赖 {i, ref}）的传递闭包；
  2) 采样级：受影响帧的旧/新采样位置 + 离群标记发生变化的采样点；
  3) 像素级闭包：脏采样区域按 R_closure 膨胀，
     R_closure = 插值兜底半径 + IBP 迭代次数 × 单步算子半径 + 安全余量，
     单步算子半径由 delta 探针数值测定。

精确性：IBP 闭包外像素按上一版轨迹回放（见 fusion.ibp），
初始估计逐像素独立，因此增量结果与全量重建逐比特一致；
本模块最后执行逐像素比对，输出差异位置、幅度与依赖追踪信息。
"""

from __future__ import annotations

import numpy as np
from scipy.ndimage import distance_transform_edt

from . import fusion, generator, pipeline, registration, stacking
from .transforms import compose

SAFETY_MARGIN = 2.0


def measure_operator_radius(hr_size, psf, scale):
    """数值测定 IBP 单步（前向+反投影）算子的影响半径（HR 像素）。"""
    X = np.zeros((hr_size, hr_size))
    c = hr_size // 2
    X[c, c] = 1.0
    lr = np.zeros((1, hr_size // scale, hr_size // scale))
    M = compose(0.3, -0.2, 0.5, (hr_size - 1) / 2.0, (hr_size - 1) / 2.0)
    upd, _ = fusion._correction(X, lr, [M], [1.0], psf, scale)
    ys, xs = np.nonzero(np.abs(upd) > 1e-12 * max(float(upd.max()), 1e-30))
    if ys.size == 0:
        return 1.0
    r = np.maximum(np.abs(ys - c), np.abs(xs - c)).max()
    return float(r) + 1.0


def closure_radius(hr_size, psf, scale, iters):
    """像素级闭包膨胀半径与单步算子半径。"""
    r_op = measure_operator_radius(hr_size, psf, scale)
    return fusion.INIT_FALLBACK_RADIUS + iters * r_op + SAFETY_MARGIN, r_op


def apply_change(state, cfg, change):
    """应用变更。返回 (new_inputs, affected_frames, change_desc)。"""
    lr_frames = state["lr_frames"].copy()
    transforms_abs = state["transforms_abs"].copy()
    hr_clean = state["hr_clean"].copy()
    reg_matrices = state["reg_matrices"].copy()
    reg_ncc = state["reg_ncc"].copy()
    ref = cfg["ref_frame"]
    n = cfg["num_frames"]
    search_range = cfg["search_range"]
    desc = []
    affected = set()

    if change.get("replace_frame") is not None:
        k = int(change["replace_frame"])
        rep = generator.replacement_frame(
            seed=cfg["seed"], frame_idx=k, hr_size=cfg["hr_size"],
            scale=cfg["scale"], max_trans_hr=5.0, max_rot_deg=2.0,
            photons=cfg["photons"], replace_seed=change.get("replace_seed"))
        lr_frames[k] = rep["lr"]
        transforms_abs[k] = rep["A_new"]
        hr_clean[k] = rep["hr_clean"]
        desc.append(f"替换帧 {k}（replace_seed={rep['replace_seed']}，"
                    f"新噪声实现与新变换）")
        if k == ref:
            affected = set(range(n))
            desc.append("被替换的是参考帧：帧级配准依赖闭包 = 全部帧")
        else:
            affected.add(k)

    range_changed = change.get("new_search_range") is not None
    if range_changed:
        search_range = float(change["new_search_range"])
        desc.append(f"配准搜索范围 {cfg['search_range']} -> {search_range} LR px")

    # 帧级依赖闭包决定需要重估配准的帧集合
    if range_changed or (change.get("replace_frame") == ref):
        rereg = [i for i in range(n) if i != ref]
    else:
        rereg = sorted(affected - {ref})

    for i in rereg:
        est = registration.estimate_transform(
            lr_frames[i], lr_frames[ref], search_range,
            cfg["rot_range"], cfg["rot_step"])
        changed = not np.allclose(est["matrix"], reg_matrices[i],
                                  rtol=0.0, atol=1e-12)
        reg_matrices[i] = est["matrix"]
        reg_ncc[i] = est["ncc"]
        if range_changed and changed:
            affected.add(i)
    if change.get("replace_frame") == ref:
        reg_matrices[ref] = np.eye(3)
        reg_ncc[ref] = 1.0

    transforms_true = np.stack([
        np.linalg.inv(transforms_abs[ref]) @ transforms_abs[i]
        for i in range(n)])
    hr_reference = hr_clean[ref]

    new_inputs = {
        "lr_frames": lr_frames,
        "reg_matrices": reg_matrices,
        "reg_ncc": reg_ncc,
        "transforms_true": transforms_true,
        "hr_clean": hr_clean,
        "hr_reference": hr_reference,
        "search_range": search_range,
    }
    return new_inputs, sorted(affected), desc


def _frame_sample_slice(cfg, frame_idx):
    """帧 i 的采样在堆叠数组中的连续切片。"""
    lr_h = cfg["hr_size"] // cfg["scale"]
    lr_w = cfg["hr_size"] // cfg["scale"]
    per = lr_h * lr_w
    return slice(frame_idx * per, (frame_idx + 1) * per)


def run_incremental(state, cfg, change):
    """执行增量重建并与全量重建逐像素比对。返回结果 dict。"""
    hr_size, scale = cfg["hr_size"], cfg["scale"]
    psf = state["psf"]
    n = cfg["num_frames"]

    new_inputs, affected, desc = apply_change(state, cfg, change)
    lr_new = new_inputs["lr_frames"]

    # ---- 采样堆叠：仅重算受影响帧的采样块，其余复用 ----
    xs = state["stack_xs"].copy()
    ys = state["stack_ys"].copy()
    zs = state["stack_zs"].copy()
    ws = state["stack_ws"].copy()
    inbounds = state["stack_inbounds"].copy()
    old_positions = {}
    M_hr = [stacking.hr_matrix(new_inputs["reg_matrices"][i], scale)
            for i in range(n)]
    for i in affected:
        sl = _frame_sample_slice(cfg, i)
        old_positions[i] = (xs[sl].copy(), ys[sl].copy())
        part = stacking.frame_samples(
            lr_new[i], M_hr[i], float(new_inputs["reg_ncc"][i]),
            i, scale, hr_size)
        xs[sl] = part["xs"]
        ys[sl] = part["ys"]
        zs[sl] = part["zs"]
        ws[sl] = part["ws"]
        inbounds[sl] = part["inbounds"]

    # ---- 离群检测（稠密检测遍，与全量重建同一代码路径） ----
    X0a, _, _ = fusion.normalized_convolution(
        xs[inbounds], ys[inbounds], zs[inbounds], ws[inbounds], hr_size)
    outlier, _, thr = fusion.detect_outliers(
        xs[inbounds], ys[inbounds], zs[inbounds], X0a)
    valid = np.zeros_like(inbounds)
    inb_idx = np.flatnonzero(inbounds)
    valid[inb_idx[~outlier]] = True
    flag_changed = valid != state["valid_samples"]

    # ---- 像素级依赖闭包 ----
    R, r_op = closure_radius(hr_size, psf, scale, cfg["ibp_iters"])
    dirty = np.zeros((hr_size, hr_size), dtype=bool)
    for i in affected:
        sl = _frame_sample_slice(cfg, i)
        ox, oy = old_positions[i]
        dirty |= _disk_mask_new((hr_size, hr_size), ox, oy,
                                fusion.INIT_FALLBACK_RADIUS)
        dirty |= _disk_mask_new((hr_size, hr_size), xs[sl], ys[sl],
                                fusion.INIT_FALLBACK_RADIUS)
    if flag_changed.any():
        idx = np.flatnonzero(flag_changed)
        dirty |= _disk_mask_new((hr_size, hr_size), xs[idx], ys[idx],
                                fusion.INIT_FALLBACK_RADIUS)
    closure = distance_transform_edt(~dirty) <= R if dirty.any() \
        else np.zeros((hr_size, hr_size), dtype=bool)

    # ---- 增量融合：仅闭包内重算，闭包外按旧轨迹回放 ----
    X0_new, density_new, gap_new = fusion.normalized_convolution(
        xs[valid], ys[valid], zs[valid], ws[valid], hr_size,
        update_mask=closure)
    X0_merged = np.where(closure, X0_new, state["X0"])
    confs = [float(np.clip(new_inputs["reg_ncc"][i], 1e-3, 1.0))
             for i in range(n)]
    X_inc, back_err_new, _ = fusion.ibp(
        X0_merged, lr_new, M_hr, confs, psf, scale,
        iters=cfg["ibp_iters"], lam=cfg["ibp_lam"],
        update_mask=closure, traj_old=list(state["traj"]))
    density_m = np.where(closure, density_new, state["density"])
    back_err_m = np.where(closure, back_err_new, state["back_err"])
    conf_new = fusion.confidence_map(density_m, back_err_m, n)
    conf_m = np.where(closure, conf_new, state["confidence"])
    X_inc = np.clip(X_inc, 0.0, 1.0)

    # ---- 同参数全量重建（比对基准） ----
    regs_full = registration.estimate_all(
        lr_new, cfg["ref_frame"], new_inputs["search_range"],
        cfg["rot_range"], cfg["rot_step"])
    rec_full = pipeline.reconstruct(lr_new, regs_full, psf, scale, hr_size,
                                    iters=cfg["ibp_iters"], lam=cfg["ibp_lam"])
    X_full = rec_full["X"]

    # ---- 逐像素比对 ----
    diff = np.abs(X_inc - X_full)
    max_diff = float(diff.max())
    n_diff = int((diff > 0).sum())
    diff_locations = []
    if n_diff:
        flat = np.argsort(diff.ravel())[::-1][:10]
        for j in flat:
            r, c = divmod(int(j), hr_size)
            diff_locations.append({"row": r, "col": c,
                                   "diff": float(diff[r, c]),
                                   "inc": float(X_inc[r, c]),
                                   "full": float(X_full[r, c])})
    identical = n_diff == 0

    ys_c, xs_c = np.nonzero(closure)
    closure_bbox = None
    if ys_c.size:
        closure_bbox = [int(ys_c.min()), int(ys_c.max()),
                        int(xs_c.min()), int(xs_c.max())]

    quality = None
    if identical:
        from . import metrics
        quality = {
            "psnr": metrics.psnr(X_inc, new_inputs["hr_reference"]),
            "ssim": metrics.ssim(X_inc, new_inputs["hr_reference"]),
        }

    return {
        "change_desc": desc,
        "affected_frames": affected,
        "n_flag_changed_samples": int(flag_changed.sum()),
        "outlier_threshold": float(thr),
        "operator_radius": r_op,
        "closure_radius": R,
        "closure_pixels": int(closure.sum()),
        "closure_ratio": float(closure.mean()),
        "closure_bbox": closure_bbox,
        "closure_mask": closure,
        "X_inc": X_inc,
        "X_full": X_full,
        "max_abs_diff": max_diff,
        "n_diff_pixels": n_diff,
        "diff_locations": diff_locations,
        "identical": identical,
        "quality_after_change": quality,
        "dependency_trace": {
            "frame_level_closure": affected,
            "reregistered_frames": affected if not change.get("new_search_range")
                                   else list(range(n)),
            "dirty_from_frames": affected,
            "dirty_from_flag_changes": int(flag_changed.sum()),
            "search_range_used": new_inputs["search_range"],
        },
    }


def _disk_mask_new(shape, xs, ys, radius):
    m = np.zeros(shape, dtype=bool)
    if np.asarray(xs).size == 0:
        return m
    xi = np.clip(np.round(np.asarray(xs)).astype(int), 0, shape[1] - 1)
    yi = np.clip(np.round(np.asarray(ys)).astype(int), 0, shape[0] - 1)
    m[yi, xi] = True
    return distance_transform_edt(~m) <= radius
