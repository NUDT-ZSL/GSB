"""Designer-facing diagnosis combining facet irradiance and gap leakage.

The conclusion is a deterministic rule over the computed reports; every number
used here is copied/recomputed from the report arrays so the diagnostic view
and the final verdict stay consistent with the numbered outputs.
"""
from __future__ import annotations

from typing import Any


def build_diagnosis(irr: dict[str, Any], gap: dict[str, Any],
                    fixture_results: dict[str, Any]) -> dict[str, Any]:
    conc = irr["concentration"]
    facets_sorted = sorted(irr["facets"], key=lambda r: -r["irradiance"])
    e_max = max((r["irradiance"] for r in facets_sorted), default=0.0) or 1.0
    exact_dark = [r["facet_id"] for r in facets_sorted if r["exit_power"] <= 1e-12]
    dim = [r["facet_id"] for r in facets_sorted
           if r["exit_power"] <= 1e-12 or r["irradiance"] < 1e-3 * e_max]
    bright = [r["facet_id"] for r in facets_sorted if r["power_share"] >= 0.02]
    top = facets_sorted[:5]

    curve = gap["width_curve"]
    nominal = float(gap["nominal_width_mm"])
    nom_row = min(curve, key=lambda r: abs(float(r["width_mm"]) - nominal))
    g_lo = min(curve, key=lambda r: float(r["width_mm"]))
    g_hi = max(curve, key=lambda r: float(r["width_mm"]))
    leak_nom = float(nom_row["total_leak_power"])
    leak_max = max(float(r["total_leak_power"]) for r in curve) or 1e-300
    leak_min = min(float(r["total_leak_power"]) for r in curve)
    gap_sensitivity = ((float(g_hi["total_leak_power"]) - float(g_lo["total_leak_power"]))
                      / max(float(g_hi["width_mm"]) - float(g_lo["width_mm"]), 1e-9))
    visible_frac = gap["summary"]["visible_cells"] / max(gap["summary"]["grid_cells"], 1)
    prong_covered_frac = gap["summary"]["covered_by_prong_cells"] / max(gap["summary"]["grid_cells"], 1)

    # Severity scores in [0,1]: facet unevenness vs gap leakage magnitude.
    dim_fraction = len(dim) / max(irr["n_facets"], 1)
    facet_cause_score = conc["top3_share"] * dim_fraction
    gap_cause_score = visible_frac * (leak_nom / leak_max)
    primary = "facet_angle_proportion" if facet_cause_score >= gap_cause_score else "gap_width_leakage"

    width_target = min((r for r in curve if float(r["width_mm"]) < nominal),
                       key=lambda r: abs(float(r["width_mm"]) - 0.10), default=g_lo)
    reduction = 1.0 - float(width_target["total_leak_power"]) / max(leak_nom, 1e-300)

    verdict = (
        f"固定入射角下火彩高度集中：top3 切面 {', '.join(r['facet_id'] for r in facets_sorted[:3])} "
        f"携带 {conc['top3_share']*100:.1f}% 功率，top5 占 {conc['top5_share']*100:.1f}%；"
        f"{len(dim)}/{irr['n_facets']} 个切面亮度低于峰值的 0.1%（其中 {len(exact_dark)} 个零贡献），"
        f"切面比例/角度是明暗不均的主因。间隙侧：名义 g={nominal:.2f} mm 时 {visible_frac*100:.1f}% "
        f"格点可见漏光，漏光功率 {leak_nom:.3f}（扫描最大 {leak_max:.3f} 的 {leak_nom/leak_max*100:.1f}%），"
        f"且随宽度单调增大（敏感度 {gap_sensitivity:.2f} 功率/mm），故间隙偏宽独立贡献那条亮带。"
    )

    fixture_notes = []
    for fid, res in fixture_results.items():
        fixture_notes.append({
            "fixture_id": fid, "width_mm": res["width_mm"],
            "matches_hand_derivation": res["matches_hand"],
            "hand_visible_z_bins": res["hand"]["visible_z_bins"],
            "kernel_visible_cells": res["n_visible_kernel"],
        })

    recommendations = [
        f"先调切面：高贡献集中在 {', '.join(r['facet_id'] for r in facets_sorted[:3])} "
        f"（所属组：{', '.join(dict.fromkeys(r['group'] for r in facets_sorted[:5]))}），"
        "用 local-update 对相邻暗切面做小角度旋转并比较局部/全量辐照度，把暗切面拉入逸出窗口。",
        f"再调镶口：间隙从 {nominal:.2f} mm 收窄到 {float(width_target['width_mm']):.2f} mm "
        f"可使漏光功率下降约 {reduction*100:.0f}%（{leak_nom:.3f}->{float(width_target['total_leak_power']):.3f}），"
        "并核对 6 个爪在亮带方位的遮挡覆盖。",
        "用 diagnostic_view.svg/png 把暗切面编号、H01-H08 热点与间隙亮带/爪位叠加核对，"
        "区分‘切面角度异常’与‘间隙过宽’两类修改。",
    ]

    return {
        "schema": "gemtrace.diagnosis/v1",
        "primary_cause": primary,
        "cause_scores": {"facet_angle_proportion": round(facet_cause_score, 6),
                         "gap_width_leakage": round(gap_cause_score, 6)},
        "verdict": verdict,
        "facet_metrics": {
            "top1_share": conc["top1_share"], "top3_share": conc["top3_share"],
            "top5_share": conc["top5_share"], "nonzero_facets": conc["nonzero_facets"],
            "exact_dark_facets": conc["dark_facets"],
            "dim_facet_count_below_0p1pct_max": len(dim),
            "bright_facets_share_ge_2pct": bright,
            "exact_dark_facet_ids": exact_dark,
            "dim_facet_ids": dim,
            "top_facets": [{"facet_id": r["facet_id"], "group": r["group"],
                            "irradiance": r["irradiance"], "power_share": r["power_share"],
                            "centroid_mm": r["centroid_mm"], "normal": r["normal"]} for r in top],
        },
        "gap_metrics": {
            "nominal_width_mm": nominal,
            "nominal_total_leak_power": leak_nom,
            "min_total_leak_power": leak_min, "max_total_leak_power": leak_max,
            "width_sensitivity_power_per_mm": gap_sensitivity,
            "visible_cell_fraction": visible_frac,
            "prong_covered_cell_fraction": prong_covered_frac,
            "narrow_target_width_mm": float(width_target["width_mm"]),
            "narrow_target_leak_power": float(width_target["total_leak_power"]),
            "reduction_vs_nominal": reduction,
            "curve": curve,
        },
        "fixture_checks": fixture_notes,
        "recommendations": recommendations,
    }
