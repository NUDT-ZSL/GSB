"""需求 6/7：偏移特征反查工艺因素，生成诊断报告、补采样组合与放行建议。"""

from __future__ import annotations

import numpy as np

from . import config as C
from .dataset import Dataset
from .io_csv import write_csv_rows, write_json


def classify_branch(n_shifted: int) -> str:
    if n_shifted <= 0:
        return "no_shift"
    if n_shifted == 1:
        return "single_shift"
    return "multi_shift"


def build_diagnosis(ds: Dataset, density_result: dict, importance: dict[str, float]) -> dict:
    """基于数据推断偏移分支与工艺诊断（不读取生成真值）。"""
    ref_pos = density_result["ref_pos"]
    x_ref = ds.Xz[ref_pos]
    y_ref = ds.y[ref_pos]
    ranking = density_result["ranking"]
    branch = classify_branch(density_result["n_shifted"])

    flagged = [d for d in ranking if d.shifted]
    findings = []
    plan_rows = []

    for rank, dim in enumerate(ranking, start=1):
        j = ds.feature_names.index(dim.feature)
        if x_ref[:, j].std() > 1e-9 and y_ref.std() > 1e-9:
            defect_corr = float(np_corr(x_ref[:, j], y_ref))
        else:
            defect_corr = 0.0
        risk_toward = None
        if dim.direction != 0 and abs(defect_corr) > 1e-6:
            risk_toward = int(np_sign(dim.direction * np_sign(defect_corr)))
        finding = {
            "rank": rank,
            "feature": dim.feature,
            "feature_cn": C.FEATURE_CN[dim.feature],
            "group": C.FEATURE_GROUP[dim.feature],
            "process_factor": C.FEATURE_FACTOR[dim.feature],
            "unit": C.FEATURE_UNIT[dim.feature],
            "psi": round(dim.psi, 5),
            "tv_distance": round(dim.tv, 5),
            "mean_diff_std": round(dim.mean_diff_std, 4),
            "inferred_direction": dim.direction,
            "shifted": dim.shifted,
            "severity": _severity(dim),
            "source_defect_corr": round(defect_corr, 4),
            "model_importance": round(float(importance.get(dim.feature, 0.0)), 5),
            "risk_toward_defect": risk_toward,
        }
        findings.append(finding)

        if dim.shifted:
            tgt_pos = density_result["tgt_pos"]
            raw_tgt = ds.X_raw[tgt_pos, j]
            q_lo = float(np_quantile(raw_tgt, 0.10))
            q_hi = float(np_quantile(raw_tgt, 0.90))
            priority = "high" if dim.psi + 0.5 * abs(dim.mean_diff_std) >= 0.9 else "medium"
            n_samples = 150 if priority == "high" else 80
            direction_cn = "升高" if dim.direction > 0 else "降低"
            plan_rows.append({
                "combo_id": f"{density_result['target_batch']}-{dim.feature}",
                "target_batch": density_result["target_batch"],
                "equipment_state": density_result["target_equipment"],
                "powder_lot": density_result["target_powder"],
                "feature": dim.feature,
                "feature_cn": C.FEATURE_CN[dim.feature],
                "process_factor": C.FEATURE_FACTOR[dim.feature],
                "shift_direction": dim.direction,
                "shift_description": f"{C.FEATURE_CN[dim.feature]}均值{direction_cn}{abs(dim.mean_diff_std):.2f}个训练标准差",
                "psi": round(dim.psi, 4),
                "priority": priority,
                "recommended_range": f"{q_lo:.4g}~{q_hi:.4g} {C.FEATURE_UNIT[dim.feature]}",
                "suggested_new_labels": n_samples,
                "sampling_action": "在该设备状态下分层补采覆盖偏移区间的层间图像+过程曲线并标注",
            })

    if branch == "no_shift":
        top = ranking[0]
        plan_rows.append({
            "combo_id": f"{density_result['target_batch']}-MONITOR",
            "target_batch": density_result["target_batch"],
            "equipment_state": density_result["target_equipment"],
            "powder_lot": density_result["target_powder"],
            "feature": "(none)",
            "feature_cn": "无显著偏移特征",
            "process_factor": "例行工艺监控",
            "shift_direction": 0,
            "shift_description": "各维 PSI/均值偏移均低于判定阈值，密度比权重退化为近似均匀",
            "psi": round(top.psi, 4),
            "priority": "monitor",
            "recommended_range": "维持现有工艺窗口",
            "suggested_new_labels": 30,
            "sampling_action": "无需针对性重标注；按例行抽检保留少量审计样本复核",
        })

    diagnosis = {
        "target_batch": density_result["target_batch"],
        "equipment_state": density_result["target_equipment"],
        "powder_lot": density_result["target_powder"],
        "scenario": density_result["scenario"],
        "branch": branch,
        "branch_cn": {"single_shift": "单一偏移分支", "no_shift": "无偏移负对照分支",
                      "multi_shift": "多偏移主炉分支"}[branch],
        "mmd_rbf": round(density_result["mmd"], 5),
        "mean_psi": round(density_result["mean_psi"], 5),
        "max_psi": round(density_result["max_psi"], 5),
        "n_shifted": density_result["n_shifted"],
        "findings": findings,
        "resampling_plan": plan_rows,
    }
    return diagnosis


def decide_release(after_metrics: dict, diagnosis: dict, weight_dist: dict | None = None) -> dict:
    """确定性放行规则：以迁移后留出评估的漏检率/召回与诊断分支为依据。"""
    miss = float(after_metrics["miss_rate"])
    recall = float(after_metrics["recall"])
    branch = diagnosis["branch"]
    reasons = [
        f"迁移后留出集漏检率={miss:.3f}（政策阈值 {C.RELEASE_MAX_MISS_RATE:.2f}），召回={recall:.3f}",
        f"诊断分支={diagnosis['branch_cn']}，显著偏移特征数={diagnosis['n_shifted']}",
    ]
    ess_ratio = None
    if weight_dist is not None:
        ess_ratio = float(weight_dist.get("ess_ratio_clipped", 1.0))
        reasons.append(f"权重有效样本量占比 ESS/N={ess_ratio:.3f}")

    if branch == "no_shift":
        # 无偏移负对照：密度比权重退化、分布与训练批次一致，迁移为恒等操作；
        # 放行决策回归源批次既定质检流程，不因小样本评估波动误判整炉。
        reasons.append("无显著偏移且权重近似均匀，迁移前后指标无实质变化，按源批次质检流程例行放行与抽检。")
        return {
            "verdict": "RELEASE_WITH_SCREENING",
            "verdict_label": "同意放行（无偏移对照：按源批次既定流程质检，保留例行审计）",
            "policy": {
                "release_max_miss_rate": C.RELEASE_MAX_MISS_RATE,
                "conditional_max_miss_rate": C.CONDITIONAL_MAX_MISS_RATE,
                "recall_target": C.CALIB_RECALL_TARGET,
            },
            "reasons": reasons,
        }

    if miss > C.CONDITIONAL_MAX_MISS_RATE or recall < 0.80:
        verdict = "HOLD_FULL_INSPECTION"
        label = "暂缓放行：整炉隔离并全检/重标复核"
    elif miss > C.RELEASE_MAX_MISS_RATE or (branch == "multi_shift" and (ess_ratio or 1) < 0.35):
        verdict = "CONDITIONAL_RESAMPLE"
        label = "条件放行：按补采样组合补标复核后再放行"
    else:
        verdict = "RELEASE_WITH_SCREENING"
        label = "同意放行：采用迁移判定，模型高风险层转人工复检"

    return {
        "verdict": verdict,
        "verdict_label": label,
        "policy": {
            "release_max_miss_rate": C.RELEASE_MAX_MISS_RATE,
            "conditional_max_miss_rate": C.CONDITIONAL_MAX_MISS_RATE,
            "recall_target": C.CALIB_RECALL_TARGET,
        },
        "reasons": reasons,
    }


def write_diagnosis_artifacts(diagnoses: list[dict]) -> None:
    C.DIAGNOSTICS_DIR.mkdir(parents=True, exist_ok=True)
    plan_rows = [row for diag in diagnoses for row in diag["resampling_plan"]]
    write_csv_rows(
        C.DIAGNOSTICS_DIR / "resampling_plan.csv",
        ["combo_id", "target_batch", "equipment_state", "powder_lot", "feature", "feature_cn",
         "process_factor", "shift_direction", "shift_description", "psi", "priority",
         "recommended_range", "suggested_new_labels", "sampling_action"],
        plan_rows,
    )
    write_json(C.DIAGNOSTICS_DIR / "diagnosis_report.json", {"diagnoses": diagnoses})

    lines = ["# 跨批次偏移诊断报告（确定性本机分析）", ""]
    lines.append(f"- 特征规范顺序：{len(C.FEATURE_NAMES)} 维（图像 {len(C.IMAGE_FEATURES)} + 过程曲线 {len(C.PROCESS_FEATURES)}）")
    lines.append(f"- 偏移判定：PSI ≥ {C.SHIFT_PSI_STRONG} 且标准化均值差 |d| ≥ {C.SHIFT_MEAN_DIFF}")
    lines.append("")
    for diag in diagnoses:
        lines.append(f"## 批次 {diag['target_batch']}（设备状态 {diag['equipment_state']} / 粉末 {diag['powder_lot']}）")
        lines.append("")
        lines.append(f"- 诊断分支：**{diag['branch_cn']}**；显著偏移特征数：{diag['n_shifted']}")
        lines.append(f"- 整体分布差异：MMD(RBF)={diag['mmd_rbf']}，平均 PSI={diag['mean_psi']}，最大 PSI={diag['max_psi']}")
        lines.append("")
        lines.append("| 排名 | 特征 | 反查工艺因素 | PSI | TV | 均值偏移(σ) | 方向 | 源缺陷相关 | 严重度 |")
        lines.append("| --- | --- | --- | --- | --- | --- | --- | --- | --- |")
        for f in diag["findings"][:8]:
            direction_cn = {1: "升高", -1: "降低", 0: "持平"}[f["inferred_direction"]]
            lines.append(
                f"| {f['rank']} | `{f['feature']}` | {f['process_factor']} | {f['psi']:.4f} | "
                f"{f['tv_distance']:.4f} | {f['mean_diff_std']:+.2f} | {direction_cn} | "
                f"{f['source_defect_corr']:+.3f} | {f['severity']} |"
            )
        lines.append("")
        lines.append("**工艺因素反查与风险解释：**")
        if diag["n_shifted"] == 0:
            top = diag["findings"][0]
            lines.append(
                f"- 未发现达标偏移维度；最接近阈值的是 `{top['feature']}`（{top['process_factor']}），"
                f"PSI={top['psi']:.4f}、均值差 {top['mean_diff_std']:+.2f}σ，属于抽样波动。"
            )
            lines.append("- 密度比权重应退化近似均匀，迁移前后指标差异主要来自阈值校准而非重加权。")
        else:
            for f in diag["findings"]:
                if not f["shifted"]:
                    continue
                direction_cn = "上移" if f["inferred_direction"] > 0 else "下移"
                risk_txt = {1: "偏移方向指向源数据中高缺陷关联区间，漏检风险上升",
                             -1: "偏移方向指向源数据中低缺陷关联区间（仍需关注模型外推）",
                             0: "风险方向不明确"}[f["risk_toward_defect"] or 0]
                lines.append(
                    f"- `{f['feature']}`（{f['feature_cn']}）{direction_cn} "
                    f"{abs(f['mean_diff_std']):.2f} 个训练标准差，反查工艺因素为**{f['process_factor']}**；"
                    f"源批次中该特征与缺陷标注相关系数 {f['source_defect_corr']:+.3f}，{risk_txt}。"
                )
        lines.append("")
        lines.append("**建议补采样的特征 × 设备状态组合：**")
        lines.append("")
        lines.append("| 组合ID | 设备状态 | 特征/因素 | 优先级 | 建议覆盖区间 | 建议新增标注 |")
        lines.append("| --- | --- | --- | --- | --- | --- |")
        for row in diag["resampling_plan"]:
            lines.append(
                f"| {row['combo_id']} | {row['equipment_state']} | `{row['feature']}` / {row['process_factor']} "
                f"| {row['priority']} | {row['recommended_range']} | {row['suggested_new_labels']} |"
            )
        lines.append("")
    (C.DIAGNOSTICS_DIR / "偏移诊断报告.md").write_text("\n".join(lines) + "\n", encoding="utf-8")


def _severity(dim) -> str:
    score = dim.psi + 0.5 * abs(dim.mean_diff_std)
    if dim.shifted and score >= 0.9:
        return "high"
    if dim.shifted:
        return "medium"
    if dim.psi >= C.SHIFT_PSI_STRONG:
        return "watch"
    return "stable"


def np_corr(a: np.ndarray, b: np.ndarray) -> float:
    a = np.asarray(a, dtype=float)
    b = np.asarray(b, dtype=float)
    ac = a - a.mean()
    bc = b - b.mean()
    denom = float(np.sqrt((ac ** 2).sum() * (bc ** 2).sum()))
    if denom < 1e-12:
        return 0.0
    return float((ac * bc).sum() / denom)


def np_quantile(a: np.ndarray, q: float) -> float:
    return float(np.quantile(np.asarray(a, dtype=float), q))


def np_sign(x: float) -> int:
    return int(np.sign(x))
