"""异常点识别：预测不确定性 + 空间邻接性质矛盾 + 补采半径 + 优先补采区域。"""

from __future__ import annotations

import json
import math
from dataclasses import dataclass, field
from typing import Any

import numpy as np

from .config import PROPERTIES, PROPERTY_CN
from .gpr import GPPropertyResult
from .graph import GraphData
from .ledger_loader import ValidSample


@dataclass
class AnomalyResult:
    anomaly_rows: list[dict[str, Any]] = field(default_factory=list)
    regions: list[dict[str, Any]] = field(default_factory=list)
    neighbor_stats_rows: list[dict[str, Any]] = field(default_factory=list)
    edge_thresholds: dict[str, float] = field(default_factory=dict)


def _round10(value: float) -> int:
    return int(max(10, round(value / 10.0) * 10))


def build_neighbor_sets(graph: GraphData, cfg: dict[str, Any]) -> list[list[dict[str, Any]]]:
    """每个点位的邻域：已登记图邻居优先，不足 k 个时用坐标最近邻兜底。"""
    k_fallback = int(cfg["gpr"].get("neighbor_k_fallback", 4))
    scale = max(graph.weight_scale_m, 1e-6)
    neighbor_sets: list[list[dict[str, Any]]] = []
    for i in range(len(graph.sample_ids)):
        neighbors: list[dict[str, Any]] = []
        seen: set[int] = set()
        for j, weight, distance, edge_id in graph.neighbors(i):
            if j in seen:
                continue
            seen.add(j)
            neighbors.append({"index": j, "sample_id": graph.sample_ids[j],
                              "distance_m": distance, "weight": weight,
                              "source": "ledger", "edge_id": edge_id})
        if len(neighbors) < k_fallback:
            distances = [
                (float(np.hypot(graph.coords[i, 0] - graph.coords[j, 0],
                                graph.coords[i, 1] - graph.coords[j, 1])), j)
                for j in range(len(graph.sample_ids)) if j != i
            ]
            distances.sort(key=lambda item: (item[0], item[1]))
            for distance, j in distances:
                if len(neighbors) >= k_fallback:
                    break
                if j in seen:
                    continue
                seen.add(j)
                weight = float(np.exp(-((distance / scale) ** 2)))
                neighbors.append({"index": j, "sample_id": graph.sample_ids[j],
                                  "distance_m": distance, "weight": weight,
                                  "source": "geometry_fallback", "edge_id": ""})
        neighbor_sets.append(neighbors)
    return neighbor_sets


def _edge_diff_statistics(samples: list[ValidSample], graph: GraphData,
                         cfg: dict[str, Any]) -> tuple[dict[str, float], dict[str, dict[str, float]]]:
    """用全部已登记局部边的性质差分布估计稳健中心/尺度与异常阈值。"""
    z_k = float(cfg["anomaly"]["edge_diff_mad_z"])
    min_weight = float(cfg["anomaly"]["local_edge_weight_min"])
    thresholds: dict[str, float] = {}
    stats: dict[str, dict[str, float]] = {}
    for prop in PROPERTIES:
        diffs = []
        for edge in graph.edges:
            if edge.weight < min_weight:
                continue
            ia = graph.sample_ids.index(edge.sample_id_a)
            ib = graph.sample_ids.index(edge.sample_id_b)
            diffs.append(abs(samples[ia].measurements[prop] - samples[ib].measurements[prop]))
        if len(diffs) >= 3:
            arr = np.asarray(diffs)
            median = float(np.median(arr))
            mad = float(np.median(np.abs(arr - median)))
            scale = 1.4826 * mad if mad > 1e-9 else float(arr.std(ddof=0))
            thresholds[prop] = median + z_k * max(scale, 1e-6)
            stats[prop] = {"median": median, "mad_scale": max(scale, 1e-9)}
        elif diffs:
            median = float(np.median(diffs))
            scale = max(float(np.std(diffs)), 1e-9)
            thresholds[prop] = float(np.max(diffs)) * 1.5
            stats[prop] = {"median": median, "mad_scale": scale}
        else:
            thresholds[prop] = float("inf")
            stats[prop] = {"median": 0.0, "mad_scale": 1.0}
    return thresholds, stats


def detect_anomalies(samples: list[ValidSample], graph: GraphData,
                     gp_results: dict[str, GPPropertyResult],
                     cfg: dict[str, Any]) -> AnomalyResult:
    acfg = cfg["anomaly"]
    z_threshold = float(acfg["mismatch_z_threshold"])
    z_high = float(acfg["severity_z_high"])
    radius_min = float(acfg["radius_min_m"])
    radius_max = float(acfg["radius_max_m"])
    factor_mismatch = float(acfg["radius_factor_mismatch"])
    factor_uncertainty = float(acfg["radius_factor_uncertainty"])

    neighbor_sets = build_neighbor_sets(graph, cfg)
    edge_thresholds, edge_stats = _edge_diff_statistics(samples, graph, cfg)
    result = AnomalyResult(edge_thresholds=edge_thresholds)

    # 每条已登记边的极端差异记录，供点级证据引用
    extreme_edge_by_point: dict[int, list[dict[str, Any]]] = {i: [] for i in range(len(samples))}
    for edge in graph.edges:
        ia = graph.sample_ids.index(edge.sample_id_a)
        ib = graph.sample_ids.index(edge.sample_id_b)
        for prop in PROPERTIES:
            diff = abs(samples[ia].measurements[prop] - samples[ib].measurements[prop])
            threshold = edge_thresholds[prop]
            if math.isfinite(threshold) and diff > threshold:
                est = edge_stats[prop]
                edge_z = (diff - est["median"]) / max(est["mad_scale"], 1e-9)
                base_record = {"property": prop, "property_cn": PROPERTY_CN[prop],
                               "edge_id": edge.edge_id,
                               "abs_diff": round(diff, 4),
                               "edge_threshold": round(threshold, 4),
                               "edge_z": round(edge_z, 3),
                               "distance_m": round(edge.distance_m, 3)}
                extreme_edge_by_point[ia].append(
                    {**base_record, "other_sample": graph.sample_ids[ib]})
                extreme_edge_by_point[ib].append(
                    {**base_record, "other_sample": graph.sample_ids[ia]})

    anomaly_index: dict[tuple[str, str], dict[str, Any]] = {}

    def upsert_row(sample_id: str, anomaly_type: str) -> dict[str, Any]:
        key = (sample_id, anomaly_type)
        if key not in anomaly_index:
            anomaly_index[key] = {
                "sample_id": sample_id,
                "anomaly_type": anomaly_type,
                "severity": "low",
                "flagged_properties": [],
                "max_score": 0.0,
                "evidence": {},
                "suggested_radius_m": radius_min,
            }
        return anomaly_index[key]

    for i, sample in enumerate(samples):
        neighbors = neighbor_sets[i]
        neighbor_ids = [item["sample_id"] for item in neighbors]
        median_nb_distance = float(np.median([item["distance_m"] for item in neighbors])) if neighbors \
            else max(graph.weight_scale_m, 50.0)
        graph_degree = int(graph.unweighted_degree[i])
        component_id = int(graph.components[i])
        component_size = len(graph.component_members[component_id])

        mismatch_props: list[dict[str, Any]] = []
        stats_rows: list[dict[str, Any]] = []
        for prop in PROPERTIES:
            gp = gp_results[prop]
            observed = sample.measurements[prop]
            nb_values = np.array([samples[item["index"]].measurements[prop] for item in neighbors])
            weights = np.array([item["weight"] for item in neighbors], dtype=float)
            w_sum = float(weights.sum())
            nb_expected = float((weights * nb_values).sum() / w_sum) if w_sum > 1e-12 else float(nb_values.mean())
            nb_var = float((weights * (nb_values - nb_expected) ** 2).sum() / w_sum) if w_sum > 1e-12 else float(nb_values.var())
            noise_sd_orig = float(gp.scalers["y_std"]) * math.sqrt(
                gp.params["noise_var"] + float(gp.scalers["jitter"]))
            nb_z = abs(observed - nb_expected) / math.sqrt(max(nb_var + noise_sd_orig ** 2, 1e-12))
            nb_median = float(np.median(nb_values)) if len(nb_values) else observed
            nb_mad = float(np.median(np.abs(nb_values - nb_median))) if len(nb_values) else 0.0
            robust_nb_scale = max(1.4826 * nb_mad, 0.02 * abs(nb_median), 1e-6)
            robust_nb_z = abs(observed - nb_median) / robust_nb_scale
            gp_mean = float(gp.pred_mean[i])
            gp_std = float(gp.pred_std[i])
            gp_z = abs(observed - gp_mean) / max(gp_std, 1e-12)
            max_abs_diff = float(np.max(np.abs(nb_values - observed))) if len(nb_values) else 0.0
            edge_hits = [hit for hit in extreme_edge_by_point[i] if hit["property"] == prop]
            edge_z = max((hit.get("edge_z", 0.0) for hit in edge_hits), default=0.0)
            score = max(nb_z, robust_nb_z, gp_z, edge_z)
            # 判定以校准后的加权邻域 z、GP 留一残差 z 与全局稳健边差阈值为准；
            # 小样本 MAD 的 robust_nb_z 仅作诊断列，避免把连续土链的平滑渐变误判为矛盾。
            is_flag = nb_z >= z_threshold or gp_z >= z_threshold or bool(edge_hits)

            stats_rows.append({
                "sample_id": sample.sample_id,
                "property": prop,
                "property_cn": PROPERTY_CN[prop],
                "observed": round(observed, 4),
                "neighbor_expected_weighted": round(nb_expected, 4),
                "neighbor_mean": round(float(nb_values.mean()), 4) if len(nb_values) else "",
                "neighbor_weighted_std": round(math.sqrt(max(nb_var, 0.0)), 4),
                "neighbor_median": round(nb_median, 4),
                "neighbor_max_abs_diff": round(max_abs_diff, 4),
                "neighbor_z": round(nb_z, 3),
                "robust_neighbor_z": round(robust_nb_z, 3),
                "gp_loo_mean": round(gp_mean, 4),
                "gp_loo_std": round(gp_std, 4),
                "gp_residual_z": round(gp_z, 3),
                "edge_robust_z": round(edge_z, 3),
                "edge_diff_threshold": round(edge_thresholds[prop], 4)
                if math.isfinite(edge_thresholds[prop]) else "inf",
                "mismatch_flag": int(is_flag),
                "neighbor_ids": ";".join(neighbor_ids),
            })
            if is_flag:
                mismatch_props.append({
                    "property": prop,
                    "property_cn": PROPERTY_CN[prop],
                    "observed": round(observed, 4),
                    "neighbor_expected": round(nb_expected, 4),
                    "neighbor_mean": round(float(nb_values.mean()), 4),
                    "neighbor_median": round(nb_median, 4),
                    "neighbor_max_abs_diff": round(max_abs_diff, 4),
                    "neighbor_z": round(nb_z, 3),
                    "robust_neighbor_z": round(robust_nb_z, 3),
                    "gp_loo_mean": round(gp_mean, 4),
                    "gp_loo_std": round(gp_std, 4),
                    "gp_residual_z": round(gp_z, 3),
                    "edge_robust_z": round(edge_z, 3),
                    "mismatch_score": round(score, 3),
                    "extreme_edges": edge_hits,
                    "neighbors": [
                        {"sample_id": item["sample_id"], "distance_m": round(item["distance_m"], 2),
                         "weight": round(item["weight"], 4), "source": item["source"]}
                        for item in neighbors
                    ],
                })

        result.neighbor_stats_rows.extend(stats_rows)

        # ---- 异常类型一：空间性质矛盾 ----
        if mismatch_props:
            row = upsert_row(sample.sample_id, "spatial_mismatch")
            worst = max(mismatch_props, key=lambda item: item["mismatch_score"])
            row["flagged_properties"] = sorted({item["property"] for item in mismatch_props})
            row["max_score"] = max(row["max_score"], worst["mismatch_score"])
            row["severity"] = "high" if worst["mismatch_score"] >= z_high else "medium"
            row["evidence"]["mismatch"] = {
                "worst_property": worst["property"],
                "worst_property_cn": worst["property_cn"],
                "worst_score": worst["mismatch_score"],
                "property_details": mismatch_props,
                "graph_degree": graph_degree,
                "component_id": component_id,
                "component_size": component_size,
                "is_isolated_component": int(component_size == 1),
                "median_neighbor_distance_m": round(median_nb_distance, 2),
            }
            radius = _round10(min(radius_max, max(radius_min,
                                                  median_nb_distance * factor_mismatch)))
            row["suggested_radius_m"] = max(row["suggested_radius_m"], radius)

        # ---- 异常类型二：预测不确定性过高（GP 方差尖峰） ----
        spike_props: list[dict[str, Any]] = []
        for prop in PROPERTIES:
            gp = gp_results[prop]
            if bool(gp.spike_mask[i]):
                record = next(rec for rec in gp.spike_records
                              if rec["sample_id"] == sample.sample_id and rec["property"] == prop)
                spike_props.append({
                    "property": prop,
                    "pred_var": record["pred_var"],
                    "ci_width": record["ci_width"],
                    "var_ratio_to_median": record["var_ratio_to_median"],
                    "robust_mad_z": record["robust_mad_z"],
                    "kernel_params": json.loads(record["kernel_params_json"]),
                    "neighborhood_size": record["neighborhood_size"],
                })
        if spike_props:
            row = upsert_row(sample.sample_id, "uncertainty_high")
            max_ratio = max(item["var_ratio_to_median"] for item in spike_props)
            max_z = max(item["robust_mad_z"] for item in spike_props)
            row["flagged_properties"] = sorted(set(row["flagged_properties"]) |
                                               {item["property"] for item in spike_props})
            row["max_score"] = max(row["max_score"], float(max_z))
            row["severity"] = "high" if max_ratio >= 8 or max_z >= 20 else "medium"
            row["evidence"]["uncertainty"] = {
                "spike_properties": spike_props,
                "max_var_ratio": max_ratio,
                "max_robust_z": max_z,
                "graph_degree": graph_degree,
                "component_id": component_id,
                "component_size": component_size,
                "is_isolated_component": int(component_size == 1),
                "median_neighbor_distance_m": round(median_nb_distance, 2),
            }
            radius = _round10(min(radius_max, max(radius_min,
                                                  median_nb_distance * factor_uncertainty)))
            row["suggested_radius_m"] = max(row["suggested_radius_m"], radius)

    # ---- 展开异常清单行为 CSV 友好结构 ----
    severity_weight = {"high": 3.0, "medium": 2.0, "low": 1.0}
    anomaly_rows: list[dict[str, Any]] = []
    for (sid, atype), row in anomaly_index.items():
        idx = graph.sample_ids.index(sid)
        anomaly_rows.append({
            "sample_id": sid,
            "anomaly_type": atype,
            "severity": row["severity"],
            "severity_weight": severity_weight[row["severity"]],
            "flagged_properties": ";".join(row["flagged_properties"]),
            "max_score": round(row["max_score"], 3),
            "x_m": round(graph.coords[idx, 0], 3),
            "y_m": round(graph.coords[idx, 1], 3),
            "graph_degree": int(graph.unweighted_degree[idx]),
            "component_id": int(graph.components[idx]),
            "component_size": int(len(graph.component_members[graph.components[idx]])),
            "suggested_radius_m": int(row["suggested_radius_m"]),
            "evidence_json": json.dumps(row["evidence"], ensure_ascii=False, sort_keys=True),
        })
    anomaly_rows.sort(key=lambda row: (-row["severity_weight"], -row["max_score"],
                                       row["sample_id"], row["anomaly_type"]))
    result.anomaly_rows = anomaly_rows

    # ---- 优先补采区域：按异常点坐标距离做连通分组，并扩入其邻点 ----
    result.regions = build_priority_regions(anomaly_rows, graph, neighbor_sets, cfg)
    return result


def build_priority_regions(anomaly_rows: list[dict[str, Any]], graph: GraphData,
                           neighbor_sets: list[list[dict[str, Any]]],
                           cfg: dict[str, Any]) -> list[dict[str, Any]]:
    link_distance = float(cfg["anomaly"]["region_link_distance_m"])
    anomaly_points = {}
    for row in anomaly_rows:
        sid = row["sample_id"]
        if sid not in anomaly_points:
            anomaly_points[sid] = {
                "x": row["x_m"], "y": row["y_m"],
                "types": set(), "properties": set(), "weight": 0.0,
                "radius": 0,
            }
        info = anomaly_points[sid]
        info["types"].add(row["anomaly_type"])
        info["properties"].update(p for p in row["flagged_properties"].split(";") if p)
        info["weight"] += float(row["severity_weight"])
        info["radius"] = max(info["radius"], int(row["suggested_radius_m"]))

    ids = sorted(anomaly_points)
    parent = {sid: sid for sid in ids}

    def find(sid: str) -> str:
        while parent[sid] != sid:
            parent[sid] = parent[parent[sid]]
            sid = parent[sid]
        return sid

    def union(a: str, b: str) -> None:
        ra, rb = find(a), find(b)
        if ra != rb:
            parent[rb] = ra

    for pos, a in enumerate(ids):
        for b in ids[pos + 1:]:
            dist = math.hypot(anomaly_points[a]["x"] - anomaly_points[b]["x"],
                              anomaly_points[a]["y"] - anomaly_points[b]["y"])
            if dist <= link_distance:
                union(a, b)

    groups: dict[str, list[str]] = {}
    for sid in ids:
        groups.setdefault(find(sid), []).append(sid)

    regions: list[dict[str, Any]] = []
    for rank, group in enumerate(sorted(groups.values(),
                                        key=lambda members: -sum(anomaly_points[m]["weight"]
                                                                 for m in members)), start=1):
        xs = np.array([anomaly_points[sid]["x"] for sid in group])
        ys = np.array([anomaly_points[sid]["y"] for sid in group])
        weights = np.array([anomaly_points[sid]["weight"] for sid in group])
        center_x = float((xs * weights).sum() / weights.sum())
        center_y = float((ys * weights).sum() / weights.sum())

        expanded = set(group)
        for sid in group:
            idx = graph.sample_ids.index(sid)
            for neighbor in neighbor_sets[idx]:
                expanded.add(neighbor["sample_id"])
        expanded_coords = np.array([
            graph.coords[graph.sample_ids.index(sid)] for sid in expanded
        ])
        max_member_dist = float(np.max(np.hypot(expanded_coords[:, 0] - center_x,
                                                expanded_coords[:, 1] - center_y)))
        region_radius = _round10(max_member_dist + max(anomaly_points[sid]["radius"] for sid in group))
        types = sorted({t for sid in group for t in anomaly_points[sid]["types"]})
        props = sorted({p for sid in group for p in anomaly_points[sid]["properties"]})
        type_cn = {"spatial_mismatch": "空间性质矛盾", "uncertainty_high": "预测不确定性过高"}
        reason = (
            f"区域内异常点 {len(group)} 个（{';'.join(group)}），异常类型："
            f"{'、'.join(type_cn.get(t, t) for t in types)}；涉及性质："
            f"{'、'.join(PROPERTY_CN.get(p, p) for p in props)}。"
            "建议在该半径内加密采样并优先复核实验室测量。"
        )
        priority_score = round(
            sum(anomaly_points[sid]["weight"] for sid in group)
            + 0.5 * len(props) + 0.25 * len(group), 3)
        regions.append({
            "region_id": f"PR{rank:02d}",
            "priority_rank": rank,
            "center_x_m": round(center_x, 3),
            "center_y_m": round(center_y, 3),
            "radius_m": region_radius,
            "n_anomaly_points": len(group),
            "anomaly_ids": ";".join(group),
            "member_ids_expanded": ";".join(sorted(expanded)),
            "anomaly_types": ";".join(types),
            "properties": ";".join(props),
            "priority_score": priority_score,
            "reason": reason,
        })
    return regions
