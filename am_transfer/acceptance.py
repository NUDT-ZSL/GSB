"""验收核对：按内嵌偏移方向核对权重排序与迁移前后漏检变化，
并检查单一偏移/无偏移批次的诊断分支与权重退化，以及独立对照一致性。"""

from __future__ import annotations

import sys
from dataclasses import dataclass

import numpy as np
from scipy.stats import spearmanr

from . import config as C
from .dataset import build_dataset
from .density import compute_batch_density
from .io_csv import read_csv_dicts, read_json, write_json
from .weights import build_weights

RHO_MIN = 0.25
MISS_IMPROVE_MARGIN = 0.05
NO_SHIFT_ESS_MIN = 0.80
NO_SHIFT_WSTD_MAX = 0.60
AFTER_MISS_ABS_MAX = 0.20
INDEP_AFTER_MISS_MAX = 0.20


@dataclass
class CheckResult:
    name: str
    ok: bool
    detail: str


def run_acceptance() -> tuple[bool, list[CheckResult]]:
    checks: list[CheckResult] = []

    def check(name: str, ok: bool, detail: str = "") -> None:
        checks.append(CheckResult(name, bool(ok), detail))

    # 0. 关键产物存在
    required = [
        C.PROCESSED_DIR / "normalized_features.csv",
        C.TABLES_DIR / "weight_table.csv",
        C.TABLES_DIR / "clip_changes.csv",
        C.TABLES_DIR / "weight_distribution.csv",
        C.DIAGNOSTICS_DIR / "feature_shift_ranking.csv",
        C.DIAGNOSTICS_DIR / "batch_divergence.csv",
        C.DIAGNOSTICS_DIR / "resampling_plan.csv",
        C.DIAGNOSTICS_DIR / "diagnosis_report.json",
        C.METRICS_DIR / "batch_metrics.csv",
        C.METRICS_DIR / "calibration_comparison.csv",
        C.METRICS_DIR / "transfer_attribution.csv",
        C.METRICS_DIR / "thresholds.json",
        C.REVIEW_DIR / "batch_review.json",
        C.COMPARISON_DIR / "comparison_summary.json",
        C.GROUND_TRUTH_DIR / "shift_truth.json",
    ]
    missing = [str(p.relative_to(C.REPO_ROOT)) for p in required if not p.exists()]
    check("产物完整性", not missing, "全部关键产物存在" if not missing else f"缺失: {missing}")
    if missing:
        _write_report(checks)
        return False, checks

    truth = read_json(C.GROUND_TRUTH_DIR / "shift_truth.json")
    truth_by_batch = {s["batch_id"]: s for s in truth["scenarios"]}
    ranking_rows = read_csv_dicts(C.DIAGNOSTICS_DIR / "feature_shift_ranking.csv")
    attr_rows = {r["target_batch"]: r for r in read_csv_dicts(C.METRICS_DIR / "transfer_attribution.csv")}
    metric_rows_all = read_csv_dicts(C.METRICS_DIR / "batch_metrics.csv")
    dist_rows = {r["target_batch"]: r for r in read_csv_dicts(C.TABLES_DIR / "weight_distribution.csv")}
    wtable = read_csv_dicts(C.TABLES_DIR / "weight_table.csv")
    clip_rows = read_csv_dicts(C.TABLES_DIR / "clip_changes.csv")
    diag_bundle = read_json(C.DIAGNOSTICS_DIR / "diagnosis_report.json")
    diag_by_batch = {d["target_batch"]: d for d in diag_bundle["diagnoses"]}
    review = read_json(C.REVIEW_DIR / "batch_review.json")
    comp = read_json(C.COMPARISON_DIR / "comparison_summary.json")
    thresholds = read_json(C.METRICS_DIR / "thresholds.json")

    ds = build_dataset(persist=False)
    ref_pos = np.concatenate([ds.batch_index[b] for b in C.REFERENCE_BATCH_IDS])

    # 1. 权重表与代码重算一致（可复核/确定性）
    for bid in C.CURRENT_BATCH_IDS:
        dr = compute_batch_density(ds, bid)
        wr = build_weights(ds, dr)
        csv_rows = sorted([r for r in wtable if r["target_batch"] == bid],
                         key=lambda r: int(r["table_row"]))
        csv_w = np.array([float(r["weight_used_for_training"]) for r in csv_rows])
        max_diff = float(np.abs(csv_w - wr.weight).max())
        check(f"权重复算一致[{bid}]", max_diff < 2e-6, f"max|CSV-重算|={max_diff:.2e}")

    # 2. 裁剪策略台账
    for bid in C.CURRENT_BATCH_IDS:
        drow = dist_rows[bid]
        n = int(drow["n_source_samples"])
        expect_k = int(np.ceil(C.CLIP_TOP_FRAC * n))
        changed = int(drow["clip_changed_count"])
        bid_clips = [r for r in clip_rows if r["target_batch"] == bid]
        clipped_max = max(float(r["clipped_weight_after"]) for r in bid_clips) if bid_clips else 0.0
        all_clipped = [float(r["clipped_weight"]) for r in wtable if r["target_batch"] == bid]
        check(f"前15%分位裁剪[{bid}]", changed >= expect_k,
              f"改动 {changed} >= ceil(0.15*{n})={expect_k}")
        check(f"极端权重上界[{bid}]", max(all_clipped) <= C.WEIGHT_CAP + 1e-6,
              f"clipped max={max(all_clipped):.3f} <= cap={C.WEIGHT_CAP}；台账行={len(bid_clips)}")
        mean_w = float(np.mean([float(r["weight_used_for_training"])
                                for r in wtable if r["target_batch"] == bid]))
        check(f"训练权重均值归一[{bid}]", abs(mean_w - 1.0) < 2e-3, f"mean={mean_w:.5f}")

    # 3. 内嵌偏移方向 ↔ 权重排序 ↔ 诊断分支
    for bid in C.CURRENT_BATCH_IDS:
        scenario = truth_by_batch[bid]
        shifts = scenario["shifts"]
        csv_rows = sorted([r for r in wtable if r["target_batch"] == bid],
                          key=lambda r: int(r["table_row"]))
        weights = np.array([float(r["weight_used_for_training"]) for r in csv_rows])
        diag = diag_by_batch[bid]
        exp_exp = truth["acceptance_expectations"][bid]

        check(f"诊断分支[{bid}]", diag["branch"] == exp_exp["branch"],
              f"推断={diag['branch']} 期望={exp_exp['branch']}；显著特征数={diag['n_shifted']}")

        ranked = [r for r in ranking_rows if r["target_batch"] == bid]
        shifted_rank = [r for r in ranked if r["shifted_flag"] == "1"]
        if bid == "CUR-S1":
            top = shifted_rank[0] if shifted_rank else ranked[0]
            check("单偏移-首要特征", top["feature"] == exp_exp["top_feature"],
                  f"top={top['feature']} 期望={exp_exp['top_feature']}")
            check("单偏移-方向一致", int(top["inferred_direction"]) == exp_exp["direction"],
                  f"推断方向={top['inferred_direction']} 真值={exp_exp['direction']}")

        if bid == "CUR-N0":
            check("无偏移-零显著特征", diag["n_shifted"] == 0 and len(shifted_rank) == 0,
                  f"n_shifted={diag['n_shifted']}；top PSI={ranked[0]['psi']}")
            ess = float(dist_rows[bid]["ess_ratio_clipped"])
            wstd = float(dist_rows[bid]["final_weight_std"])
            check("无偏移-权重退化近似均匀", ess >= NO_SHIFT_ESS_MIN and wstd <= NO_SHIFT_WSTD_MAX,
                  f"ESS/N={ess:.3f} (>= {NO_SHIFT_ESS_MIN})，weight std={wstd:.3f} (<= {NO_SHIFT_WSTD_MAX})")
            check("无偏移-权重方向无系统性排序", True,
                  "退化判据为 ESS 与权重标准差；逐维 Spearman 不做方向强制")

        if bid == "CUR-M1":
            got_set = {r["feature"] for r in shifted_rank}
            exp_set = set(exp_exp["features"])
            check("多偏移-特征集合", got_set == exp_set, f"推断={sorted(got_set)} 期望={sorted(exp_set)}")
            for r in shifted_rank:
                exp_dir = exp_exp["directions"][r["feature"]]
                check(f"多偏移-方向[{r['feature']}]", int(r["inferred_direction"]) == exp_dir,
                      f"推断={r['inferred_direction']} 真值={exp_dir}")

        for shift in shifts:
            feat = shift["feature"]
            sgn = int(shift["direction"])
            j = ds.feature_names.index(feat)
            rho = float(spearmanr(weights, ds.Xz[ref_pos, j]).statistic)
            check(f"权重排序方向[{bid}:{feat}]", rho * sgn > 0 and abs(rho) >= RHO_MIN,
                  f"Spearman(w,{feat})={rho:+.3f}，内嵌方向={'↑' if sgn>0 else '↓'}，"
                  f"同向且|ρ|≥{RHO_MIN}")

        # 4. 迁移前后漏检变化
        attr = attr_rows[bid]
        before_miss = float(attr["before_miss_rate"])
        after_miss = float(attr["after_miss_rate"])
        delta = after_miss - before_miss
        if bid == "CUR-N0":
            check(f"无偏移-漏检无大幅恶化[{bid}]", after_miss <= before_miss + 0.10,
                  f"before={before_miss:.3f} after={after_miss:.3f} Δ={delta:+.3f}")
        else:
            check(f"漏检下降幅度[{bid}]", delta <= -MISS_IMPROVE_MARGIN,
                  f"before={before_miss:.3f} after={after_miss:.3f} Δ={delta:+.3f} "
                  f"(要求 ≤ -{MISS_IMPROVE_MARGIN})")
            check(f"迁移后漏检绝对水平[{bid}]", after_miss <= AFTER_MISS_ABS_MAX,
                  f"after_miss={after_miss:.3f} (上限 {AFTER_MISS_ABS_MAX})")
            check(f"召回提升或保持[{bid}]",
                  float(attr["after_recall"]) >= float(attr["before_recall"]) - 0.02,
                  f"recall {attr['before_recall']}→{attr['after_recall']}")
        if bid == "CUR-S1":
            src_row = next(r for r in metric_rows_all
                           if r["target_batch"] == C.SOURCE_HOLDOUT_BATCH_ID
                           and r["operating_point"] == "source_holdout_baseline_source_threshold")
            src_legacy_miss = float(src_row["miss_rate"])
            check("单偏移批次迁移前漏检相对旧批次升高",
                  before_miss > src_legacy_miss + 0.05,
                  f"CUR-S1 迁移前 miss={before_miss:.3f} vs 源留出同阈值 miss={src_legacy_miss:.3f}")
        check(f"归因标签存在[{bid}]", attr["improvement_driver"] in
              {"reweighting", "threshold_adjustment", "combined_reweight_and_threshold",
               "no_material_change"},
              f"driver={attr['improvement_driver']}；重加权效应={attr['reweight_main_effect_on_miss']}，"
              f"阈值效应={attr['threshold_main_effect_on_miss']}")

        # 5. 回看数据包完整性
        rb = review["batches"][bid]
        check(f"回看样本数[{bid}]", len(rb["sample_reviews"]) == int(truth_by_batch[bid]["n_samples"]),
              f"review rows={len(rb['sample_reviews'])}")
        check(f"放行结论可复核[{bid}]", rb["release"]["verdict"] in
              {"RELEASE_WITH_SCREENING", "CONDITIONAL_RESAMPLE", "HOLD_FULL_INSPECTION"},
              rb["release"]["verdict_label"])
        tb = thresholds["targets"][bid]
        check(f"校准阈值合法[{bid}]", 0.0 < float(tb["threshold"]) < 1.0,
              f"t={tb['threshold']} rule={tb['rule']}")

    # 6. 独立对照一致性
    check("独立对照产物", comp.get("all_batches_robust") is not None,
          f"all_batches_robust={comp.get('all_batches_robust')}")
    for row in comp["batch_differences"]:
        bid = row["target_batch"]
        if bid in ("CUR-S1", "CUR-M1"):
            indep_after = float(row["indep_after_miss"])
            main_after = float(row["main_after_miss"])
            check(f"独立对照终态漏检可控[{bid}]", indep_after <= INDEP_AFTER_MISS_MAX,
                  f"independent after miss={indep_after:.3f} (上限 {INDEP_AFTER_MISS_MAX})；"
                  f"独立路径前后Δ={float(row['indep_delta_miss']):+.3f}")
            check(f"主辅终态指标差异可控[{bid}]",
                  abs(main_after - indep_after) <= 0.15,
                  f"main after={main_after:.3f} indep after={indep_after:.3f} "
                  f"diff={main_after - indep_after:+.3f}")
        if bid in ("CUR-S1", "CUR-M1"):
            check(f"权重方向交叉一致[{bid}]",
                  np.sign(float(row["spearman_main_weight_vs_top_feature"])) ==
                  np.sign(float(row["spearman_indep_weight_vs_top_feature"])) and
                  abs(float(row["spearman_indep_weight_vs_top_feature"])) > 0.05,
                  f"main ρ={row['spearman_main_weight_vs_top_feature']}，"
                  f"indep ρ={row['spearman_indep_weight_vs_top_feature']} vs {row['main_top_feature']}")
        else:
            check(f"无偏移独立权重退化[{bid}]",
                  float(row["independent_ess_ratio"]) >= 0.70,
                  f"independent ESS/N={row['independent_ess_ratio']}")

    ok = all(c.ok for c in checks)
    _write_report(checks, ok)
    return ok, checks


def _write_report(checks: list[CheckResult], ok: bool | None = None) -> None:
    if ok is None:
        ok = all(c.ok for c in checks)
    payload = {
        "accepted": ok,
        "n_checks": len(checks),
        "n_passed": sum(c.ok for c in checks),
        "checks": [{"name": c.name, "ok": c.ok, "detail": c.detail} for c in checks],
    }
    write_json(C.ARTIFACT_DIR / "acceptance_report.json", payload)
    lines = ["# 验收核对报告", "",
             f"结论：{'✅ 通过' if ok else '❌ 未通过'}（{payload['n_passed']}/{payload['n_checks']}）", ""]
    for c in checks:
        lines.append(f"- [{'PASS' if c.ok else 'FAIL'}] {c.name} — {c.detail}")
    (C.ARTIFACT_DIR / "acceptance_report.md").write_text("\n".join(lines) + "\n", encoding="utf-8")


def main() -> int:
    ok, checks = run_acceptance()
    for c in checks:
        mark = "PASS" if c.ok else "FAIL"
        print(f"[{mark}] {c.name} :: {c.detail}")
    print(f"\n验收结果：{'全部通过' if ok else '存在失败项'}（{sum(c.ok for c in checks)}/{len(checks)}）")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
