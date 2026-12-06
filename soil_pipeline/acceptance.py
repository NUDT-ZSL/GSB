"""验收 checks（对应任务“验收”四条）：

1. 用生成器内嵌真实空间簇标签核对谱聚类纯度 / ARI / 连续土链完整性；
2. 用连续土链植入的有机质跳变点与孤立异常点检查异常标记与优先区域；
3. 用独立的 NumPy Cholesky GP 实现按落盘核参数复算 LOO 方差与 95% CI；
4. 固定种子重跑：生成器字节级复现 + 管线结果与已交付产物一致；
另含 SQLite 重启后按采样点回查的持久性检查。
"""

from __future__ import annotations

import csv
import json
import shutil
import tempfile
from pathlib import Path
from typing import Any

import numpy as np
from scipy.optimize import linear_sum_assignment
from sklearn.metrics import adjusted_rand_score

from .config import PROPERTIES, load_config, resolve_path
from .generator import write_dataset
from .pipeline import run_pipeline
from .storage import query_sample


def read_csv_dicts(path: Path) -> list[dict[str, str]]:
    with path.open("r", encoding="utf-8-sig", newline="") as handle:
        return list(csv.DictReader(handle))


def _check(name: str, passed: bool, detail: str, metrics: dict[str, Any] | None = None) -> dict[str, Any]:
    return {"check": name, "passed": bool(passed), "detail": detail,
            "metrics": metrics or {}}


def check_cluster_purity(cfg: dict[str, Any], root: Path, out_dir: Path,
                         truth_dir: Path) -> dict[str, Any]:
    truth_rows = read_csv_dicts(truth_dir / "truth.csv")
    cluster_rows = read_csv_dicts(out_dir / "clustering_results.csv")
    truth = {row["sample_id"]: row for row in truth_rows}
    predicted = {row["sample_id"]: row for row in cluster_rows}
    common = sorted(set(truth) & set(predicted))
    y_true = np.array([int(truth[s]["true_cluster"]) for s in common])
    y_pred = np.array([int(predicted[s]["cluster_label"]) for s in common])

    true_labels = sorted(set(y_true.tolist()))
    pred_labels = sorted(set(y_pred.tolist()))
    cm = np.zeros((len(pred_labels), len(true_labels)), dtype=int)
    pred_index = {label: i for i, label in enumerate(pred_labels)}
    true_index = {label: i for i, label in enumerate(true_labels)}
    for pt, tt in zip(y_pred, y_true):
        cm[pred_index[pt], true_index[tt]] += 1
    row_ind, col_ind = linear_sum_assignment(-cm)
    matched = int(cm[row_ind, col_ind].sum())
    purity = matched / len(common)
    mapping = {pred_labels[int(r)]: true_labels[int(c)] for r, c in zip(row_ind, col_ind)}
    ari = float(adjusted_rand_score(y_true, y_pred))

    chain_ids = [s for s in common if truth[s]["scenario"] == "continuous_chain"]
    chain_pred_labels = {int(predicted[s]["cluster_label"]) for s in chain_ids}
    chain_coherent = len(chain_pred_labels) == 1
    min_purity = float(cfg["acceptance"]["min_cluster_purity"])
    passed = purity >= min_purity and chain_coherent
    return _check(
        "cluster_purity_vs_embedded_truth", passed,
        f"匈牙利匹配后纯度 {purity:.4f}（阈值 {min_purity}），ARI={ari:.4f}，"
        f"连续土链 {len(chain_ids)} 点全部落在同一预测簇：{chain_coherent}",
        {"n_compared": len(common), "purity": round(purity, 6), "ari": round(ari, 6),
         "label_mapping_pred_to_true": mapping,
         "chain_n_points": len(chain_ids),
         "chain_predicted_labels": sorted(chain_pred_labels),
         "chosen_k": int(cluster_rows[0]["k_chosen"]) if cluster_rows else None,
         "expected_true_k": int(cfg["clustering"]["expected_true_k"])},
    )


def check_anomaly_scenarios(cfg: dict[str, Any], out_dir: Path) -> dict[str, Any]:
    om_id = cfg["generator"]["om_decimal_error_sample"]
    iso_id = cfg["generator"]["isolated_sample"]
    anomaly_rows = read_csv_dicts(out_dir / "anomalies.csv")
    type_by_sample: dict[str, set[str]] = {}
    for row in anomaly_rows:
        type_by_sample.setdefault(row["sample_id"], set()).add(row["anomaly_type"])

    om_flagged_mismatch = "spatial_mismatch" in type_by_sample.get(om_id, set())
    iso_flagged_uncertainty = "uncertainty_high" in type_by_sample.get(iso_id, set())

    regions = read_csv_dicts(out_dir / "priority_regions.csv")
    region_cover = []
    for region in regions:
        ids = set(region["anomaly_ids"].split(";"))
        region_cover.append({"region_id": region["region_id"], "radius_m": int(region["radius_m"]),
                             "covers_om_point": om_id in ids,
                             "covers_isolated_point": iso_id in ids})
    om_region = any(item["covers_om_point"] for item in region_cover)
    iso_region = any(item["covers_isolated_point"] for item in region_cover)

    chain_summary = json.loads((out_dir / "chain_break_summary.json").read_text(encoding="utf-8"))
    spatial_preserved = bool(chain_summary.get("spatial_chain_preserved"))
    traditional_breaks = int(chain_summary.get("n_traditional_crossings", 0))
    require_zero = bool(cfg["acceptance"]["require_chain_spatial_breaks_zero"])
    require_trad = bool(cfg["acceptance"]["require_traditional_breaks"])
    chain_ok = (spatial_preserved if require_zero else True) and (
        traditional_breaks >= 1 if require_trad else True)

    passed = om_flagged_mismatch and iso_flagged_uncertainty and om_region and iso_region and chain_ok
    return _check(
        "chain_and_isolated_anomaly_marking", passed,
        f"土链有机质跳变点 {om_id} 被标记 spatial_mismatch={om_flagged_mismatch}；"
        f"孤立异常点 {iso_id} 被标记 uncertainty_high={iso_flagged_uncertainty}；"
        f"优先区域覆盖跳变点={om_region}、孤立点={iso_region}；"
        f"空间聚类保持土链={spatial_preserved}，传统聚类链上断裂边数={traditional_breaks}",
        {"om_sample": om_id, "om_spatial_mismatch": om_flagged_mismatch,
         "isolated_sample": iso_id, "isolated_uncertainty_high": iso_flagged_uncertainty,
         "region_coverage": region_cover,
         "spatial_chain_preserved": spatial_preserved,
         "n_traditional_chain_crossings": traditional_breaks,
         "anomaly_samples": sorted(type_by_sample)},
    )


def _independent_gp_recompute(cfg: dict[str, Any], out_dir: Path) -> dict[str, Any]:
    """不调用 soil_pipeline.gpr，用独立的 Cholesky 实现复算全部 LOO 预测。"""
    z_ci = float(cfg["gpr"]["ci_z"])
    pred_rows = read_csv_dicts(out_dir / "gp_predictions.csv")
    params_payload = json.loads((out_dir / "gp_kernel_params.json").read_text(encoding="utf-8"))
    sample_rows = read_csv_dicts(out_dir / "valid_samples.csv")
    sample_ids = [row["sample_id"] for row in sample_rows]
    coords = np.array([[float(row["x_m"]), float(row["y_m"])] for row in sample_rows])
    data_by_sid = {row["sample_id"]: row for row in sample_rows}

    def sqdist(a: np.ndarray, b: np.ndarray) -> np.ndarray:
        return np.sum((a[:, None, :] - b[None, :, :]) ** 2, axis=2)

    def kernel(zc1, za1, zc2, za2, p):
        return (p["amp_s"] ** 2 * np.exp(-0.5 * sqdist(zc1, zc2) / p["ell_s"] ** 2)
                + p["amp_a"] ** 2 * np.exp(-0.5 * sqdist(za1, za2) / p["ell_a"] ** 2))

    max_mean_diff = 0.0
    max_var_rel = 0.0
    max_ci_diff = 0.0
    n_checked = 0
    per_property = {}
    for prop in PROPERTIES:
        payload = params_payload[prop]
        params = payload["params"]
        sc = payload["scalers"]
        attr_features = sc["attr_features"]
        c_mean = np.asarray(sc["coord_mean"], dtype=float)
        c_std = np.asarray(sc["coord_std"], dtype=float)
        a_mean = np.asarray(sc["attr_mean"], dtype=float)
        a_std = np.asarray(sc["attr_std"], dtype=float)
        y_mean = float(sc["y_mean"])
        y_std = float(sc["y_std"])
        jitter = float(sc["jitter"])
        effective_noise = params["noise_var"] + jitter

        zc = (coords - c_mean) / c_std
        attr = np.array([[float(data_by_sid[sid][name]) for name in attr_features]
                         for sid in sample_ids])
        za = (attr - a_mean) / a_std
        y_raw = np.array([float(data_by_sid[sid][prop]) for sid in sample_ids])
        zy = (y_raw - y_mean) / y_std
        n = len(sample_ids)
        k_full = kernel(zc, za, zc, za, params)

        recomputed = {}
        for i in range(n):
            train = np.ones(n, dtype=bool)
            train[i] = False
            k_train = k_full[np.ix_(train, train)] + effective_noise * np.eye(n - 1)
            k_star = kernel(zc[i:i + 1], za[i:i + 1], zc[train], za[train], params)[0]
            k_self = params["amp_s"] ** 2 + params["amp_a"] ** 2
            chol = np.linalg.cholesky(k_train)
            alpha = np.linalg.solve(chol.T, np.linalg.solve(chol, zy[train]))
            k_inv_kstar = np.linalg.solve(chol.T, np.linalg.solve(chol, k_star))
            m_std = float(k_star @ alpha)
            v_std = max(float(k_self + effective_noise - k_star @ k_inv_kstar), 1e-12)
            mean_orig = y_mean + y_std * m_std
            var_orig = y_std ** 2 * v_std
            std_orig = math_sqrt(var_orig)
            recomputed[sample_ids[i]] = (mean_orig, var_orig,
                                         mean_orig - z_ci * std_orig,
                                         mean_orig + z_ci * std_orig)

        prop_max_mean = 0.0
        prop_max_var_rel = 0.0
        prop_max_ci = 0.0
        for row in pred_rows:
            if row["property"] != prop:
                continue
            sid = row["sample_id"]
            mean_r, var_r, low_r, high_r = recomputed[sid]
            mean_file = float(row["pred_mean"])
            var_file = float(row["pred_var"])
            low_file = float(row["ci_low_95"])
            high_file = float(row["ci_high_95"])
            prop_max_mean = max(prop_max_mean, abs(mean_r - mean_file))
            prop_max_var_rel = max(prop_max_var_rel, abs(var_r - var_file) / max(abs(var_file), 1e-12))
            prop_max_ci = max(prop_max_ci, abs(low_r - low_file), abs(high_r - high_file))
            n_checked += 1
        max_mean_diff = max(max_mean_diff, prop_max_mean)
        max_var_rel = max(max_var_rel, prop_max_var_rel)
        max_ci_diff = max(max_ci_diff, prop_max_ci)
        per_property[prop] = {"max_abs_mean_diff": round(prop_max_mean, 8),
                              "max_rel_var_diff": f"{prop_max_var_rel:.3e}",
                              "max_abs_ci_diff": round(prop_max_ci, 8)}

    passed = (max_mean_diff < 1e-4 and max_var_rel < 1e-4 and max_ci_diff < 1e-4)
    return _check(
        "independent_gp_variance_ci_recompute", passed,
        f"独立 Cholesky GP 复算 {n_checked} 个性质-点位预测：最大均值绝对差 "
        f"{max_mean_diff:.2e}，最大方差相对差 {max_var_rel:.2e}，最大 CI 端点差 {max_ci_diff:.2e}",
        {"n_predictions_checked": n_checked, "max_abs_mean_diff": max_mean_diff,
         "max_rel_var_diff": max_var_rel, "max_abs_ci_diff": max_ci_diff,
         "tolerance": {"mean_atol": 1e-4, "var_rtol": 1e-4, "ci_atol": 1e-4},
         "per_property": per_property},
    )


def math_sqrt(value: float) -> float:
    return float(np.sqrt(value))


def check_sqlite_roundtrip(cfg: dict[str, Any], root: Path, out_dir: Path) -> dict[str, Any]:
    db_path = out_dir / "soil_pipeline.sqlite"
    om_id = cfg["generator"]["om_decimal_error_sample"]
    iso_id = cfg["generator"]["isolated_sample"]
    om = query_sample(db_path, om_id)
    iso = query_sample(db_path, iso_id)
    om_ok = (om.get("found") and om.get("cluster") and len(om.get("gp_predictions", [])) == len(PROPERTIES)
             and any(a["anomaly_type"] == "spatial_mismatch" for a in om.get("anomalies", [])))
    iso_ok = (iso.get("found") and iso.get("cluster") and len(iso.get("gp_predictions", [])) == len(PROPERTIES)
              and any(a["anomaly_type"] == "uncertainty_high" for a in iso.get("anomalies", [])))
    # 再次打开（模拟进程重启）回查同一编号
    om_again = query_sample(db_path, om_id)
    restart_consistent = (
        om_again.get("cluster", {}).get("cluster_label") == om.get("cluster", {}).get("cluster_label")
        and len(om_again.get("gp_predictions", [])) == len(PROPERTIES))
    passed = bool(om_ok and iso_ok and restart_consistent)
    return _check(
        "sqlite_persistence_and_restart_lookup", passed,
        f"SQLite 回查 {om_id} 与 {iso_id} 的簇依据/5 性质预测/异常证据齐全；"
        f"重新打开数据库回查结果一致={restart_consistent}",
        {"db_path": str(db_path), "om_query_ok": om_ok, "iso_query_ok": iso_ok,
         "restart_consistent": restart_consistent,
         "om_cluster": om.get("cluster", {}).get("cluster_label"),
         "iso_cluster": iso.get("cluster", {}).get("cluster_label")},
    )


def check_reproducibility(cfg: dict[str, Any], root: Path, out_dir: Path) -> dict[str, Any]:
    """生成器字节复现 + 固定种子重跑管线与交付产物一致。"""
    ledger_dir = resolve_path(cfg, root, "ledger_dir")
    truth_dir = resolve_path(cfg, root, "truth_dir")
    tmp_root = Path(tempfile.mkdtemp(prefix="soil_accept_repro_"))
    try:
        gen_ledger = tmp_root / "ledger"
        gen_truth = tmp_root / "truth"
        write_dataset(cfg, root, ledger_dir=gen_ledger, truth_dir=gen_truth)
        ledger_files = ["coordinates.csv", "horizons.csv", "measurements.csv", "adjacency.csv"]
        byte_diffs = []
        for name in ledger_files + ["truth.csv"]:
            old = (ledger_dir / name) if name in ledger_files else (truth_dir / name)
            new = (gen_ledger / name) if name in ledger_files else (gen_truth / name)
            if not old.exists() or old.read_bytes() != new.read_bytes():
                byte_diffs.append(name)

        rerun_dir = tmp_root / "rerun_output"
        rerun_db = rerun_dir / "soil_pipeline.sqlite"
        bundle = run_pipeline(cfg, root, output_dir=rerun_dir, db_path=rerun_db)

        comparison = {}
        for filename, key in [("clustering_results.csv", "cluster"),
                              ("feature_importance.csv", "feature"),
                              ("anomalies.csv", "anomaly"),
                              ("k_selection.csv", "k")]:
            old_rows = read_csv_dicts(out_dir / filename)
            new_rows = read_csv_dicts(rerun_dir / filename)
            comparison[filename] = {"old_rows": len(old_rows), "rerun_rows": len(new_rows),
                                     "identical": old_rows == new_rows}

        old_gp = {(r["sample_id"], r["property"]): r for r in read_csv_dicts(out_dir / "gp_predictions.csv")}
        new_gp = {(r["sample_id"], r["property"]): r for r in read_csv_dicts(rerun_dir / "gp_predictions.csv")}
        max_gp_diff = 0.0
        for key, old in old_gp.items():
            new = new_gp[key]
            for col in ("pred_mean", "pred_var", "ci_low_95", "ci_high_95"):
                max_gp_diff = max(max_gp_diff, abs(float(old[col]) - float(new[col])))
        gp_consistent = max_gp_diff < 1e-9

        labels_same = comparison["clustering_results.csv"]["identical"]
        all_csv_same = all(item["identical"] for item in comparison.values())
        passed = not byte_diffs and all_csv_same and gp_consistent
        return _check(
            "fixed_seed_reproducibility", passed,
            f"生成器重跑台账字节差异文件={byte_diffs or '无'}；重跑聚类/特征/异常/k表 CSV "
            f"完全一致={all_csv_same}；GP 预测最大数值差={max_gp_diff:.2e}",
            {"generator_byte_diffs": byte_diffs, "csv_comparison": comparison,
             "gp_max_abs_diff": max_gp_diff, "labels_identical": labels_same},
        )
    finally:
        shutil.rmtree(tmp_root, ignore_errors=True)


def run_acceptance(config_path: str | Path | None = None,
                   out_dir: str | Path | None = None) -> dict[str, Any]:
    cfg, root = load_config(config_path)
    output = Path(out_dir) if out_dir else resolve_path(cfg, root, "output_dir")
    truth_dir = resolve_path(cfg, root, "truth_dir")
    output.mkdir(parents=True, exist_ok=True)

    if not (output / "clustering_results.csv").exists():
        run_pipeline(cfg, root, output_dir=output)

    checks = [
        check_cluster_purity(cfg, root, output, truth_dir),
        check_anomaly_scenarios(cfg, output),
        _independent_gp_recompute(cfg, output),
        check_sqlite_roundtrip(cfg, root, output),
        check_reproducibility(cfg, root, output),
    ]
    report = {
        "all_passed": all(check["passed"] for check in checks),
        "n_checks": len(checks),
        "n_passed": sum(1 for check in checks if check["passed"]),
        "seed": int(cfg["seed"]),
        "checks": checks,
    }
    (output / "acceptance_report.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    print("=" * 72)
    print("验收检查报告")
    print("=" * 72)
    for check in checks:
        mark = "PASS" if check["passed"] else "FAIL"
        print(f"[{mark}] {check['check']}")
        print(f"       {check['detail']}")
    print("-" * 72)
    print(f"总计 {report['n_passed']}/{report['n_checks']} 通过；"
          f"all_passed={report['all_passed']}")
    print(f"报告文件: {output / 'acceptance_report.json'}")
    print("=" * 72)
    return report
