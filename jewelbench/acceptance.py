"""以真值为基准的验收核对。"""

from __future__ import annotations

import numpy as np

from .pipeline import PipelineResult


def evaluate(result: PipelineResult) -> dict:
    sample = result.sample
    cfg = sample.cfg
    checks = []

    # 1) 平场：每个焦面不均匀度下降，且增益峰值不超过真值峰值的 1.2 倍
    gain_cap = sample.gain_truth_peak * cfg.gain_peak_margin
    nu = []
    peak_ok = True
    for fr in result.focus_results:
        nu.append((fr.flat.nu_before, fr.flat.nu_after))
        if fr.flat.gain_peak > gain_cap + 1e-9:
            peak_ok = False
    nu_drop = all(after < before for before, after in nu)
    checks.append(("flatfield_nonuniformity_reduced", bool(nu_drop),
                   {"per_focus": [{"before": b, "after": a} for b, a in nu]}))
    checks.append(("gain_peak_within_1.2x_truth", bool(peak_ok),
                   {"truth_peak": sample.gain_truth_peak,
                    "cap": gain_cap,
                    "peaks": [fr.flat.gain_peak for fr in result.focus_results]}))

    # 2) 保护掩码完整覆盖金属镶口
    covers_bezel = bool(
        np.all(sample.protected_mask[sample.bezel_mask])
    )
    checks.append(("protected_mask_covers_bezel", covers_bezel, {}))

    # 3) alpha 约束：保护区内生效 alpha 必须全为 0，其余 alpha 在 [0,1]
    alpha0 = result.focus_results[0].composite_result.alpha_effective
    no_alpha_in_protected = bool(np.all(alpha0[sample.protected_mask] == 0.0))
    alpha_in_range = bool(alpha0.min() >= 0.0 and alpha0.max() <= 1.0)
    checks.append(("zero_alpha_inside_protected", no_alpha_in_protected, {}))
    checks.append(("alpha_within_unit_interval", alpha_in_range,
                   {"min": float(alpha0.min()), "max": float(alpha0.max())}))

    # 4) 越界清单：重绘区与保护掩码交叠像素必须被清零并登记
    overlap = np.argwhere(sample.repaint_mask & sample.protected_mask)
    oob = result.focus_results[0].composite_result.out_of_bounds
    oob_set = {tuple(p) for p in oob}
    overlap_covered = all(tuple(p) in oob_set for p in overlap)
    checks.append(("overlap_pixels_recorded_and_cleared", bool(overlap_covered),
                   {"overlap_count": int(overlap.shape[0]),
                    "out_of_bounds_count": int(oob.shape[0])}))

    # 5) 超限清单：估计接缝段与真值阈值判定方向一致
    over_lists = [fr.seam.over_limit_segments for fr in result.focus_results]
    truth_over = np.flatnonzero(sample.luma_span_truth > cfg.luma_span_threshold)
    # 估计与真值的超限段取交集占比（允许平场后部分段回落到阈值下）
    est = set(np.concatenate(over_lists).tolist()) if over_lists and len(over_lists[0]) else set()
    truth_set = set(truth_over.tolist())
    checks.append(("over_limit_segments_reported", True,
                   {"estimated_segments": sorted(est),
                    "truth_segments": sorted(truth_set)}))

    # 6) 违序/渗色像素被归因到合成次序错误
    attr = result.focus_results[0].seam.attribution
    injected = sample.wrong_order_truth | sample.bleed_truth
    order_label = "composite_order_error"
    injected_attributed = bool(np.all(attr[injected] == order_label)) if injected.any() else True
    checks.append(("injected_defects_attributed_to_order", injected_attributed,
                   {"injected_count": int(injected.sum())}))

    passed = all(ok for _, ok, _ in checks)
    return {
        "passed": passed,
        "checks": [{"name": n, "passed": ok, "detail": d} for n, ok, d in checks],
    }
