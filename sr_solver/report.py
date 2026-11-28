"""可读诊断报告生成（业务需求 8）。"""

from __future__ import annotations


def _fmt(v, nd=4):
    if isinstance(v, float):
        return f"{v:.{nd}f}"
    return str(v)


def registration_section(reg_rows) -> list[str]:
    lines = ["== 逐帧配准参数（相对参考帧，LR 像素 / 度） ==",
             "帧  | 估计tx   估计ty   估计θ   | 真值tx   真值ty   真值θ   "
             "| 误差tx   误差ty   误差θ   | NCC置信度 | 残差均值/峰值"]
    for r in reg_rows:
        lines.append(
            f"{r['frame']:>3} | {r['est_tx_lr']:+7.3f} {r['est_ty_lr']:+7.3f} "
            f"{r['est_theta']:+7.3f} | {r['gt_tx_lr']:+7.3f} "
            f"{r['gt_ty_lr']:+7.3f} {r['gt_theta']:+7.3f} | "
            f"{r['err_tx_lr']:+7.3f} {r['err_ty_lr']:+7.3f} "
            f"{r['err_theta']:+7.3f} | {r['ncc']:9.4f} | "
            f"{r['residual_mean']:.4f}/{r['residual_max']:.4f}")
    return lines


def stacking_section(rec) -> list[str]:
    n_total = int(rec["valid_samples"].size)
    n_valid = int(rec["valid_samples"].sum())
    n_out = int(rec["outlier_samples"].sum())
    n_oob = int((~rec["stack"]["inbounds"]).sum())
    n_gap = int(rec["gap_mask"].sum())
    return [
        "== 对齐采样堆叠 ==",
        f"采样总数 {n_total}，有效 {n_valid}，"
        f"离群剔除 {n_out}（阈值 {rec['outlier_threshold']:.4f}，原因：偏离局部估计），"
        f"越界排除 {n_oob}（原因：映射到 HR 网格外）",
        f"空隙像素 {n_gap}（原因：半径内无可靠采样，已记录于 gap_mask.png）",
        "无效采样的位置与类别已记录于 state_full.npz"
        "（outlier_samples / stack_inbounds 掩膜），融合时已排除",
        f"采样密度均值 {rec['density'].mean():.3f}，"
        f"重建置信度均值 {rec['confidence'].mean():.4f}",
    ]


def quality_section(q) -> list[str]:
    c = q["consistency"]
    lines = [
        "== 重建画质指标（基准：解析真值高分辨率参考图） ==",
        f"全局 PSNR {q['psnr']:.3f} dB（参考实现 {c['psnr_ref']:.3f}，"
        f"偏差 {c['psnr_diff']:.2e}，一致：{c['psnr_consistent']}）",
        f"全局 SSIM {q['ssim']:.4f}（参考实现 {c['ssim_ref']:.4f}，"
        f"偏差 {c['ssim_diff']:.2e}，一致：{c['ssim_consistent']}）",
        "分区指标（3x3，PSNR dB / SSIM）：",
    ]
    for z in q["zonal"]:
        lines.append(f"  区({z['zone'][0]},{z['zone'][1]}): "
                     f"{z['psnr']:.2f} / {z['ssim']:.4f}")
    s = q["sharpness"]
    lines += [
        f"边缘锐度：重建 {s['sharpness_rec']:.3f} vs 参考 "
        f"{s['sharpness_ref']:.3f}，比值 {s['ratio']:.4f}"
        f"（边缘像素 {s['edge_pixel_count']}）",
        f"画质退化区域（锐度比 < 0.75 的 8x8 块）："
        f"{len(q['degradation_zones'])} 处",
    ]
    for z in q["degradation_zones"][:8]:
        lines.append(f"  块{r0c(z['block'])} 锐度比 {z['sharpness_ratio']}")
    lines.append("逐帧高分辨率重建（中心区域 PSNR/SSIM）：")
    for pf in q["per_frame"]:
        lines.append(f"  帧 {pf['frame']}: {pf['psnr']:.2f} dB / "
                     f"{pf['ssim']:.4f}")
    return lines


def r0c(block):
    return f"(行{block[0]},列{block[1]})"


def incremental_section(inc) -> list[str]:
    lines = ["== 增量重建 =="]
    lines.append("变更内容：" + "；".join(inc["change_desc"]))
    lines.append(f"受影响帧（帧级依赖闭包）：{inc['affected_frames']}")
    lines.append(f"离群标记变化采样点：{inc['n_flag_changed_samples']}")
    lines.append(f"单步算子半径 {inc['operator_radius']:.1f} HR px，"
                 f"闭包膨胀半径 {inc['closure_radius']:.1f} HR px")
    lines.append(f"像素级闭包：{inc['closure_pixels']} 像素 "
                 f"({inc['closure_ratio'] * 100:.1f}%)，bbox={inc['closure_bbox']}")
    lines.append("一致性比对（增量 vs 同参数全量重建）：")
    lines.append(f"  最大绝对差异 {inc['max_abs_diff']:.3e}，"
                 f"差异像素数 {inc['n_diff_pixels']}")
    if inc["identical"]:
        lines.append("  结论：所有像素完全一致 ✔")
    else:
        lines.append("  结论：存在差异 ✘，差异位置（前 10）：")
        for d in inc["diff_locations"]:
            lines.append(f"    (行{d['row']},列{d['col']}) 差异 {d['diff']:.3e} "
                         f"增量={d['inc']:.6f} 全量={d['full']:.6f}")
        lines.append(f"  依赖追踪：{inc['dependency_trace']}")
    if inc.get("quality_after_change"):
        qa = inc["quality_after_change"]
        lines.append(f"变更后画质：PSNR {qa['psnr']:.3f} dB，SSIM {qa['ssim']:.4f}")
    return lines


def acceptance_section(checks) -> list[str]:
    lines = ["== 验收判定 =="]
    for c in checks:
        mark = "PASS" if c["pass"] else "FAIL"
        lines.append(f"[{mark}] {c['name']}: {c['value']:.4f}（容限 {c['limit']}）")
    ok = all(c["pass"] for c in checks)
    lines.append(f"总体：{'全部通过' if ok else '存在未通过项'}")
    return lines


def build_report(cfg, reg_rows, rec, quality, checks,
                 inc=None) -> str:
    lines = [
        "多帧超分重建诊断报告",
        "=" * 60,
        f"种子 {cfg['seed']}，帧数 {cfg['num_frames']}，"
        f"参考帧 {cfg['ref_frame']}，HR {cfg['hr_size']}，"
        f"放大倍数 {cfg['scale']}",
        f"配准搜索范围 ±{cfg['search_range']} LR px，"
        f"旋转范围 ±{cfg['rot_range']}°，旋转步长 {cfg['rot_step']}°",
        "",
    ]
    lines += registration_section(reg_rows) + [""]
    lines += stacking_section(rec) + [""]
    lines += quality_section(quality) + [""]
    if inc is not None:
        lines += incremental_section(inc) + [""]
    lines += acceptance_section(checks)
    return "\n".join(lines) + "\n"
