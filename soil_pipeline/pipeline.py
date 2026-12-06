"""端到端管线编排：装载校验 -> 图/嵌入 -> 聚类 -> 特征选择 -> GP -> 异常 -> SQLite。"""

from __future__ import annotations

import csv
import json
from pathlib import Path
from typing import Any

import numpy as np

from .anomalies import detect_anomalies
from .clustering import cluster_property_centers, run_clustering
from .config import PROPERTIES, PROPERTY_CN, resolve_path
from .features import compute_feature_importance
from .gpr import predictions_long_rows, run_gpr
from .graph import build_graph, geometry_audit
from .ledger_loader import load_ledger
from .storage import persist_all


def write_csv(path: Path, rows: list[dict[str, Any]], fieldnames: list[str] | None = None) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    if fieldnames is None:
        fieldnames = list(rows[0].keys()) if rows else []
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fieldnames, lineterminator="\n",
                                extrasaction="ignore")
        writer.writeheader()
        for row in rows:
            writer.writerow(row)
    return path


def write_json(path: Path, payload: Any) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2, default=str) + "\n",
                    encoding="utf-8")
    return path


def run_pipeline(cfg: dict[str, Any], root: Path,
                 output_dir: str | Path | None = None,
                 db_path: str | Path | None = None,
                 ledger_dir: str | Path | None = None) -> dict[str, Any]:
    """执行完整分析管线并写出结果文件与 SQLite，返回内存 bundle。"""
    seed = int(cfg["seed"])
    out_dir = Path(output_dir) if output_dir else resolve_path(cfg, root, "output_dir")
    ledger = Path(ledger_dir) if ledger_dir else resolve_path(cfg, root, "ledger_dir")
    database = Path(db_path) if db_path else resolve_path(cfg, root, "database")
    out_dir.mkdir(parents=True, exist_ok=True)

    # 1. 装载与校验 -------------------------------------------------------
    load_result = load_ledger(cfg, ledger)
    issue_rows = [issue.as_row() for issue in load_result.issues]
    write_csv(out_dir / "load_errors.csv", issue_rows,
              ["severity", "table", "source_file", "record_key", "field_path",
               "code", "message", "raw_value"])
    load_report = {
        "ledger_dir": str(ledger),
        "table_row_counts": load_result.table_row_counts,
        "n_registered_sample_ids": len(load_result.registered_ids),
        "n_valid_samples": len(load_result.samples),
        "n_issues": len(load_result.issues),
        "n_errors": len(load_result.errors),
        "n_warnings": sum(1 for i in load_result.issues if i.severity == "warning"),
        "issues_by_code": _count_by(load_result.issues, "code"),
        "errors": [issue.as_row() for issue in load_result.errors],
    }
    write_json(out_dir / "load_report.json", load_report)

    valid_rows = []
    for sample in load_result.samples:
        row = {"sample_id": sample.sample_id, "x_m": round(sample.x, 4),
               "y_m": round(sample.y, 4), "horizon_description": sample.horizon}
        for prop in PROPERTIES:
            row[prop] = round(sample.measurements[prop], 6)
        valid_rows.append(row)
    write_csv(out_dir / "valid_samples.csv", valid_rows,
               ["sample_id", "x_m", "y_m", "horizon_description"] + PROPERTIES)

    # 2. 图、拉普拉斯嵌入、连通分量 ---------------------------------------
    graph = build_graph(load_result, cfg)
    edge_rows = [edge.as_row() for edge in graph.edges]
    write_csv(out_dir / "graph_edges.csv", edge_rows,
              ["edge_id", "source", "sample_id_a", "sample_id_b", "distance_m", "weight"])

    component_rows = []
    for comp, members in enumerate(graph.component_members):
        component_rows.append({
            "component_id": comp,
            "size": len(members),
            "member_ids": ";".join(graph.sample_ids[i] for i in members),
            "is_isolated": int(len(members) == 1),
        })
    write_csv(out_dir / "graph_components.csv", component_rows,
              ["component_id", "size", "member_ids", "is_isolated"])

    dim = int(cfg["graph"]["embedding_dim"])
    embedding_rows: list[dict[str, Any]] = []
    for i, sid in enumerate(graph.sample_ids):
        row = {
            "sample_id": sid,
            "component_id": int(graph.components[i]),
            "component_size": len(graph.component_members[graph.components[i]]),
            "degree": round(float(graph.degree[i]), 6),
            "cross_component_incomparable": int(graph.n_components > 1),
        }
        for j in range(dim):
            row[f"spec_e{j}"] = round(float(graph.embed_spec[i, j]), 8)
            row[f"nontriv_e{j}"] = round(float(graph.embed_nontrivial[i, j]), 8)
            row[f"local_e{j}"] = round(float(_local_coord(graph, i, j)), 8)
        embedding_rows.append(row)
    emb_fields = ["sample_id", "component_id", "component_size", "degree",
                  "cross_component_incomparable"] + \
                [f"spec_e{j}" for j in range(dim)] + \
                [f"nontriv_e{j}" for j in range(dim)] + \
                [f"local_e{j}" for j in range(dim)]
    write_csv(out_dir / "embeddings.csv", embedding_rows, emb_fields)

    audit_rows = geometry_audit(graph, cfg)
    write_csv(out_dir / "geometry_audit.csv", audit_rows,
              ["sample_id_a", "sample_id_b", "distance_m", "within_radius_m",
               "registered_in_ledger", "suggestion"])

    # 3. 谱聚类与土链断裂证据 --------------------------------------------
    cluster_result = run_clustering(graph, load_result.samples, cfg, seed)
    k_rows = [row.as_row() for row in cluster_result.k_table]
    write_csv(out_dir / "k_selection.csv", k_rows,
              ["k", "silhouette", "inertia", "silhouette_norm", "inertia_norm",
               "joint_score", "selected"])

    cluster_rows: list[dict[str, Any]] = []
    for i, sample in enumerate(load_result.samples):
        label = int(cluster_result.labels[i])
        dist_dict = {str(k): round(float(cluster_result.distances_to_centroids[i, k]), 6)
                     for k in range(cluster_result.k_chosen)}
        selected_k_row = next(row for row in cluster_result.k_table if row.k == cluster_result.k_chosen)
        basis = {
            "method": "spectral_clustering_on_normalized_laplacian_embedding_with_kmeans",
            "embedding_columns": [f"spec_e{j}" for j in range(dim)],
            "k_chosen": cluster_result.k_chosen,
            "k_selection": {"silhouette": selected_k_row.silhouette,
                            "inertia": selected_k_row.inertia,
                            "joint_score": selected_k_row.joint_score},
            "distances_to_embedding_centroids": dist_dict,
            "assigned_label": label,
            "cluster_name": cluster_result.cluster_names[label],
            "graph_component_id": int(graph.components[i]),
            "graph_component_size": len(graph.component_members[graph.components[i]]),
            "note": "簇归属依据空间图谱嵌入；实验室性质仅用于簇中心画像与特征筛选",
        }
        cluster_rows.append({
            "sample_id": sample.sample_id,
            "cluster_label": label,
            "cluster_name": cluster_result.cluster_names[label],
            "k_chosen": cluster_result.k_chosen,
            "traditional_label": int(cluster_result.traditional_labels[i]),
            "x_m": round(sample.x, 4),
            "y_m": round(sample.y, 4),
            "component_id": int(graph.components[i]),
            "distances_to_centroids_json": json.dumps(dist_dict, ensure_ascii=False, sort_keys=True),
            "assignment_basis_json": json.dumps(basis, ensure_ascii=False, sort_keys=True),
        })
    write_csv(out_dir / "clustering_results.csv", cluster_rows,
              ["sample_id", "cluster_label", "cluster_name", "k_chosen",
               "traditional_label", "x_m", "y_m", "component_id",
               "distances_to_centroids_json", "assignment_basis_json"])

    center_rows = cluster_property_centers(load_result.samples, cluster_result.labels)
    write_csv(out_dir / "cluster_centers.csv", center_rows,
              ["cluster_label", "property", "property_cn", "n_points",
               "center_mean", "center_std", "center_median"])
    write_json(out_dir / "cluster_profiles.json", cluster_result.cluster_profiles)

    evidence_rows = cluster_result.chain_evidence.get("rows", [])
    evidence_fields = ["evidence_scope", "path_id", "chain_position_a", "chain_position_b",
                       "edge_id", "sample_id_a", "sample_id_b", "distance_m",
                       "cluster_label_a", "cluster_label_b", "crosses_cluster",
                       "om_diff", "ph_diff", "tn_diff", "clay_diff",
                       "involves_planted_error_point", "same_horizon_text",
                       "shared_horizon_layers", "horizon_a", "horizon_b", "evidence_note"]
    write_csv(out_dir / "chain_break_evidence.csv", evidence_rows, evidence_fields)
    write_json(out_dir / "chain_break_summary.json", cluster_result.chain_evidence.get("summary", {}))

    # 4. 置换特征重要性与筛选 ---------------------------------------------
    feature_selection = compute_feature_importance(
        load_result.samples, cluster_result.labels, cfg, seed)
    write_csv(out_dir / "feature_importance.csv", feature_selection["ranking"],
              ["rank", "property", "property_cn", "perm_importance_mean",
               "perm_importance_std", "anova_f", "anova_p", "max_abs_corr_with",
               "max_abs_corr", "selected", "rejection_reason"])
    write_json(out_dir / "feature_selection.json", feature_selection)

    # 5. 高斯过程回归 -----------------------------------------------------
    gp_results = run_gpr(load_result.samples, graph.coords, graph.unweighted_degree, cfg)
    gp_pred_rows = predictions_long_rows(load_result.samples, gp_results)
    write_csv(out_dir / "gp_predictions.csv", gp_pred_rows,
              ["sample_id", "property", "observed", "pred_mean", "pred_var", "pred_std",
               "ci_low_95", "ci_high_95", "ci_width_95", "prediction_mode"])

    gp_param_payload = {}
    gp_param_rows = []
    spike_rows: list[dict[str, Any]] = []
    for prop, result in gp_results.items():
        gp_param_payload[prop] = {
            "params": result.params,
            "param_names": ["amp_s", "ell_s", "amp_a", "ell_a", "noise_var"],
            "scalers": result.scalers,
            "nll": result.nll,
            "fit": "L-BFGS-B on log marginal likelihood, 3 deterministic starts",
        }
        gp_param_rows.append({
            "property": prop,
            "params_json": json.dumps(result.params, ensure_ascii=False, sort_keys=True),
            "scalers_json": json.dumps(result.scalers, ensure_ascii=False, sort_keys=True),
            "nll": round(result.nll, 6),
        })
        spike_rows.extend(result.spike_records)
    write_json(out_dir / "gp_kernel_params.json", gp_param_payload)
    write_csv(out_dir / "gp_kernel_params.csv", gp_param_rows,
              ["property", "params_json", "scalers_json", "nll"])
    write_csv(out_dir / "variance_spikes.csv", spike_rows,
              ["sample_id", "property", "pred_var", "pred_std", "ci_width",
               "var_median", "var_ratio_to_median", "robust_mad_z",
               "kernel_params_json", "neighborhood_size", "loo_train_n", "diagnosis"])

    # 6. 异常与优先补采区域 -----------------------------------------------
    anomaly_result = detect_anomalies(load_result.samples, graph, gp_results, cfg)
    write_csv(out_dir / "neighbor_stats.csv", anomaly_result.neighbor_stats_rows,
              ["sample_id", "property", "property_cn", "observed",
               "neighbor_expected_weighted", "neighbor_mean", "neighbor_weighted_std",
               "neighbor_median", "neighbor_max_abs_diff", "neighbor_z",
               "robust_neighbor_z", "gp_loo_mean", "gp_loo_std", "gp_residual_z",
               "edge_robust_z", "edge_diff_threshold", "mismatch_flag", "neighbor_ids"])
    write_csv(out_dir / "anomalies.csv", anomaly_result.anomaly_rows,
              ["sample_id", "anomaly_type", "severity", "severity_weight",
               "flagged_properties", "max_score", "x_m", "y_m", "graph_degree",
               "component_id", "component_size", "suggested_radius_m", "evidence_json"])
    write_csv(out_dir / "priority_regions.csv", anomaly_result.regions,
              ["region_id", "priority_rank", "center_x_m", "center_y_m", "radius_m",
               "n_anomaly_points", "anomaly_ids", "member_ids_expanded",
               "anomaly_types", "properties", "priority_score", "reason"])

    # 8. SQLite 持久化 ----------------------------------------------------
    bundle = {
        "issues": issue_rows,
        "valid_sample_rows": valid_rows,
        "graph_edge_rows": edge_rows,
        "component_rows": component_rows,
        "embedding_rows": embedding_rows,
        "k_selection_rows": k_rows,
        "cluster_rows": cluster_rows,
        "cluster_center_rows": center_rows,
        "feature_rows": feature_selection["ranking"],
        "feature_selection": feature_selection,
        "gp_param_rows": gp_param_rows,
        "gp_prediction_rows": gp_pred_rows,
        "spike_rows": spike_rows,
        "anomaly_rows": anomaly_result.anomaly_rows,
        "region_rows": anomaly_result.regions,
    }
    persist_all(database, cfg, bundle)

    summary = _build_summary(cfg, load_result, graph, cluster_result,
                             feature_selection, gp_results, spike_rows,
                             anomaly_result, out_dir, database)
    write_json(out_dir / "pipeline_summary.json", summary)
    bundle["summary"] = summary
    bundle["paths"] = {"output_dir": str(out_dir), "database": str(database),
                       "ledger_dir": str(ledger)}
    return bundle


def _local_coord(graph, i: int, j: int) -> float:
    comp = int(graph.components[i])
    members = graph.component_members[comp]
    local_pos = members.index(i)
    return float(graph.local_embeddings[comp][local_pos, j])


def _count_by(items: list[Any], key: str) -> dict[str, int]:
    counts: dict[str, int] = {}
    for item in items:
        value = getattr(item, key, None)
        if value is None and isinstance(item, dict):
            value = item.get(key)
        counts[str(value)] = counts.get(str(value), 0) + 1
    return dict(sorted(counts.items()))


def _build_summary(cfg, load_result, graph, cluster_result, feature_selection,
                   gp_results, spike_rows, anomaly_result, out_dir, database) -> dict[str, Any]:
    chain_summary = cluster_result.chain_evidence.get("summary", {})
    anomaly_type_counts: dict[str, int] = {}
    for row in anomaly_result.anomaly_rows:
        anomaly_type_counts[row["anomaly_type"]] = anomaly_type_counts.get(row["anomaly_type"], 0) + 1
    return {
        "seed": int(cfg["seed"]),
        "pipeline_version": cfg.get("pipeline_version", "1.0.0"),
        "output_dir": str(out_dir),
        "database": str(database),
        "loading": {
            "registered_ids": len(load_result.registered_ids),
            "valid_samples": len(load_result.samples),
            "errors": len(load_result.errors),
            "warnings": sum(1 for i in load_result.issues if i.severity == "warning"),
            "error_codes": _count_by(load_result.errors, "code"),
        },
        "graph": {
            "n_edges": len(graph.edges),
            "weight_scale_m": round(graph.weight_scale_m, 3),
            "n_components": graph.n_components,
            "component_sizes": [len(members) for members in graph.component_members],
            "smallest_eigenvalues": [round(float(v), 6) for v in graph.eigvals[:10]],
            "cross_component_incomparable": graph.n_components > 1,
            "unregistered_close_pairs": len(geometry_audit(graph, cfg)),
        },
        "clustering": {
            "k_chosen": cluster_result.k_chosen,
            "elbow_k": cluster_result.elbow_k,
            "k_table": [row.as_row() for row in cluster_result.k_table],
            "label_counts": {
                str(label): int((cluster_result.labels == label).sum())
                for label in sorted(set(cluster_result.labels.tolist()))
            },
            "cluster_names": {str(k): v for k, v in cluster_result.cluster_names.items()},
            "traditional_silhouette": round(cluster_result.traditional_silhouette, 6),
            "chain_preserved_by_spatial": chain_summary.get("spatial_chain_preserved"),
            "n_spatial_chain_crossings": chain_summary.get("n_spatial_crossings"),
            "n_traditional_chain_crossings": chain_summary.get("n_traditional_crossings"),
        },
        "feature_selection": {
            "selected_features": [item["property"] for item in feature_selection["selected_features"]],
            "ranking": [(row["property"], row["perm_importance_mean"]) for row in feature_selection["ranking"]],
        },
        "gpr": {
            "properties": list(gp_results.keys()),
            "n_variance_spike_records": len(spike_rows),
            "spike_samples": sorted({row["sample_id"] for row in spike_rows}),
            "median_pred_var": {
                prop: round(float(np.median(result.pred_var)), 6)
                for prop, result in gp_results.items()
            },
        },
        "anomalies": {
            "n_anomaly_rows": len(anomaly_result.anomaly_rows),
            "counts_by_type": anomaly_type_counts,
            "anomaly_samples": sorted({row["sample_id"] for row in anomaly_result.anomaly_rows}),
            "priority_regions": [
                {"region_id": region["region_id"], "radius_m": region["radius_m"],
                 "anomaly_ids": region["anomaly_ids"], "priority_score": region["priority_score"]}
                for region in anomaly_result.regions
            ],
        },
        "output_files": sorted(
            path.name for path in out_dir.iterdir()
            if path.is_file() and path.suffix in {".csv", ".json"}),
    }
