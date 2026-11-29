"""基于解析真值的端到端验收。"""

from __future__ import annotations

import tempfile
from pathlib import Path
from typing import Any

import numpy as np

from .analysis import dispersion_summary
from .color import delta_e_00_scalar
from .generator import generate_sample
from .models import LIGHT_NAMES
from .reporting import build_report, load_report, save_report
from .workbench import WorkbenchSession


def evaluate_seed(seed: int = 42) -> dict[str, Any]:
    sample = generate_sample(seed)
    session = WorkbenchSession.from_generated(sample)
    analysis = session.analysis
    checks: list[dict[str, Any]] = []

    def check(name: str, passed: bool, detail: str) -> None:
        checks.append({"name": name, "passed": bool(passed), "detail": detail})

    gains_ok = all(np.all(np.isfinite(analysis.gains[name])) for name in LIGHT_NAMES)
    gain_span = max(float(np.ptp(analysis.gains[name])) for name in LIGHT_NAMES)
    check("白平衡增益", gains_ok and gain_span > 0.05, f"最大通道增益跨度={gain_span:.3f}")

    disp = dispersion_summary(analysis)
    per_region_drop = all(
        row["after"] < row["before"] * 0.5 for row in disp["regions"] if row["before"] > 0
    )
    check(
        "三光源校正离散度",
        bool(disp["substantial_drop"] and per_region_drop),
        f"平均离散度 {disp['mean_before']:.2f} → {disp['mean_after']:.2f}",
    )

    residual_ratio = float(analysis.residual_mask.sum() / max(int((analysis.region_mask > 0).sum()), 1))
    l_std_ok = all(
        result.l_std_after <= session.config.l_std_limit
        for result in analysis.region_results.values()
    )
    reflection_region = analysis.region_results.get(4)
    coverage_ok = bool(reflection_region and reflection_region.coverage > 0.08)
    check(
        "反光抑制",
        residual_ratio <= session.config.residual_limit and l_std_ok and coverage_ok,
        f"残余覆盖率={residual_ratio:.4f}，强反光区覆盖率={reflection_region.coverage:.1%}，"
        f"最大分区 L* 标准差={max(r.l_std_after for r in analysis.region_results.values()):.2f}",
    )

    pale_false = [
        rid
        for rid in (1, 6)
        if analysis.region_results[rid].coverage >= 0.08
    ]
    check("浅色区不误判", not pale_false, f"浅色区误判={pale_false or '无'}")

    truth_de = {
        rid: delta_e_00_scalar(sample.truth_actual_mean_lab[rid], np.asarray(sample.truth_region_labs[rid]))
        for rid in analysis.region_results
    }
    measured_order = [result.region_id for result in analysis.sorted_over_limit()]
    truth_order = sorted(
        (rid for rid, value in truth_de.items() if value > analysis.threshold_delta_e),
        key=lambda rid: (-truth_de[rid], rid),
    )
    check(
        "ΔE 排序",
        measured_order == truth_order,
        f"实测={measured_order}，真值={truth_order}，真值ΔE={ {rid: round(value, 2) for rid, value in truth_de.items()} }",
    )

    expected_causes = {2: "recipe_color_shift", 3: "thickness_nonuniformity", 5: "recipe_color_shift"}
    cause_issues = [
        rid for rid, code in expected_causes.items() if analysis.region_results[rid].cause_code != code
    ]
    reflection_wrong_recipe = analysis.region_results[4].cause_code == "recipe_color_shift"
    check(
        "偏差归因",
        not cause_issues and not reflection_wrong_recipe,
        "错误分区="
        + (str(cause_issues) if cause_issues else "无")
        + f"，强反光分区归因={analysis.region_results[4].cause}",
    )

    unaffected = session.analysis.region_results[1]
    recipe = np.asarray(session.sample.recipes[2], dtype=np.float64) + np.array([0.7, -0.4, 0.2])
    verify_recipe = session.update_recipe(2, recipe)
    recipe_same_object = session.analysis.region_results[1] is unaffected
    check(
        "配方局部重算",
        bool(verify_recipe and verify_recipe.ok and recipe_same_object),
        verify_recipe.message if verify_recipe else "未执行",
    )

    patch_images = {}
    region4 = session.analysis.region_mask == 4
    for name in LIGHT_NAMES:
        image = session.sample.images_srgb[name].astype(np.float64)
        tinted = image.copy()
        tinted[region4] = tinted[region4] * np.array([1.06, 0.96, 1.04])
        patch_images[name] = np.rint(np.clip(tinted, 0.0, 255.0)).astype(np.uint8)
    unaffected_after_recipe = session.analysis.region_results[1]
    verify_patch = session.replace_region_images(4, patch_images)
    patch_same_object = session.analysis.region_results[1] is unaffected_after_recipe
    check(
        "补拍局部重算",
        bool(verify_patch and verify_patch.ok and patch_same_object),
        verify_patch.message if verify_patch else "未执行",
    )

    report = build_report(session)
    with tempfile.TemporaryDirectory(prefix="ceramic-eval-") as temp_dir:
        path = save_report(report, Path(temp_dir) / "report.json")
        loaded = load_report(path)
        roundtrip = loaded["sample_id"] == report["sample_id"] and len(loaded["regions"]) == len(report["regions"])
    check(
        "报告回读与处置分离",
        roundtrip and isinstance(report["rework_list"], list) and isinstance(report["reshoot_list"], list),
        f"返工={[item['region_id'] for item in report['rework_list']]}，"
        f"补拍={[item['region_id'] for item in report['reshoot_list']]}",
    )

    return {
        "seed": seed,
        "sample_id": sample.sample_id,
        "passed": all(item["passed"] for item in checks),
        "checks": checks,
        "summary": {
            "dispatch_reduction": disp["mean_reduction"],
            "measured_over_limit": measured_order,
            "truth_delta_e": {str(rid): float(value) for rid, value in truth_de.items()},
            "causes": {
                str(rid): analysis.region_results[rid].cause
                for rid in sorted(analysis.region_results)
            },
        },
    }

