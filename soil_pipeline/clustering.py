"""空间嵌入上的谱聚类、簇数联合选择、簇中心性质与土链断裂证据。"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

import numpy as np
from sklearn.cluster import KMeans
from sklearn.metrics import silhouette_score
from sklearn.preprocessing import StandardScaler

from .config import PROPERTIES, PROPERTY_CN
from .graph import GraphData, detect_chain_path
from .ledger_loader import ValidSample


@dataclass
class KSelectionRow:
    k: int
    silhouette: float
    inertia: float
    silhouette_norm: float
    inertia_norm: float
    joint_score: float
    selected: bool

    def as_row(self) -> dict[str, Any]:
        return {
            "k": self.k,
            "silhouette": round(self.silhouette, 6),
            "inertia": round(self.inertia, 6),
            "silhouette_norm": round(self.silhouette_norm, 6),
            "inertia_norm": round(self.inertia_norm, 6),
            "joint_score": round(self.joint_score, 6),
            "selected": int(self.selected),
        }


@dataclass
class ClusterResult:
    k_chosen: int
    labels: np.ndarray
    k_table: list[KSelectionRow]
    centroids_embed: np.ndarray
    distances_to_centroids: np.ndarray
    cluster_names: dict[int, str]
    cluster_profiles: list[dict[str, Any]]
    traditional_labels: np.ndarray
    traditional_silhouette: float
    chain_evidence: dict[str, Any] = field(default_factory=dict)
    elbow_k: int | None = None


def _elbow_chord_distances(k_values: list[int], inertia: list[float]) -> np.ndarray:
    """每个 (k, I(k)) 点到惯性曲线首尾弦的垂直距离（WSS 肘部强度）。"""
    if len(k_values) < 3:
        return np.zeros(len(k_values))
    x = np.asarray(k_values, dtype=float)
    y = np.asarray(inertia, dtype=float)
    x1, y1 = x[0], y[0]
    x2, y2 = x[-1], y[-1]
    line_len = np.hypot(x2 - x1, y2 - y1)
    if line_len == 0:
        return np.zeros(len(k_values))
    return np.abs((y2 - y1) * x - (x2 - x1) * y + x2 * y1 - y2 * x1) / line_len


def _njw_row_normalize(embedding: np.ndarray) -> np.ndarray:
    """Ng-Jordan-Weiss 行归一化：消除节点度造成的嵌入坐标尺度差异。"""
    norms = np.linalg.norm(embedding, axis=1, keepdims=True)
    return embedding / np.maximum(norms, 1e-12)


def select_k_and_cluster(graph: GraphData, cfg: dict[str, Any],
                         seed: int) -> tuple[int, np.ndarray, list[KSelectionRow],
                                             KMeans, int | None, np.ndarray]:
    """谱聚类簇数选择：候选 k 取前 k 个归一化拉普拉斯特征向量并做 NJW 行归一化，
    再运行 KMeans；以轮廓系数与簇内平方和曲线肘部强度联合归一化打分。"""
    ccfg = cfg["clustering"]
    n = len(graph.sample_ids)
    k_min = int(ccfg["k_min"])
    k_max = min(int(ccfg["k_max"]), n - 1)
    weight_s = float(ccfg["silhouette_weight"])
    weight_i = float(ccfg["inertia_weight"])

    models: dict[int, KMeans] = {}
    cluster_embeddings: dict[int, np.ndarray] = {}
    raw: list[tuple[int, float, float]] = []
    for k in range(k_min, k_max + 1):
        spectral_embedding = _njw_row_normalize(graph.eigvecs[:, :k])
        model = KMeans(
            n_clusters=k, init="k-means++", n_init=int(ccfg["n_init"]),
            random_state=seed, algorithm="lloyd",
        )
        labels = model.fit_predict(spectral_embedding)
        sil = float(silhouette_score(spectral_embedding, labels, metric="euclidean"))
        raw.append((k, sil, float(model.inertia_)))
        models[k] = model
        cluster_embeddings[k] = spectral_embedding

    sil_arr = np.array([item[1] for item in raw])
    ine_arr = np.array([item[2] for item in raw])
    sil_span = sil_arr.max() - sil_arr.min()
    elbow_dist = _elbow_chord_distances([item[0] for item in raw], ine_arr.tolist())
    elbow_span = elbow_dist.max()

    table: list[KSelectionRow] = []
    scores: list[float] = []
    for pos, (k, sil, inertia) in enumerate(raw):
        sil_norm = float((sil - sil_arr.min()) / sil_span) if sil_span > 1e-12 else 0.5
        ine_norm = float(elbow_dist[pos] / elbow_span) if elbow_span > 1e-12 else 0.5
        joint = weight_s * sil_norm + weight_i * ine_norm
        scores.append(joint)
        table.append(KSelectionRow(k=k, silhouette=sil, inertia=inertia,
                                 silhouette_norm=sil_norm, inertia_norm=ine_norm,
                                 joint_score=joint, selected=False))
    # 联合分最高；并列时取更小的 k（更简约）
    best_pos = min(range(len(table)), key=lambda pos: (-scores[pos], table[pos].k))
    chosen_k = table[best_pos].k
    table[best_pos].selected = True
    elbow = table[int(np.argmax(elbow_dist))].k
    best_model = models[chosen_k]
    return (chosen_k, best_model.labels_.copy(), table, best_model, elbow,
            cluster_embeddings[chosen_k])


def property_matrix(samples: list[ValidSample]) -> np.ndarray:
    return np.array([[sample.measurements[prop] for prop in PROPERTIES]
                     for sample in samples], dtype=float)


def cluster_property_centers(samples: list[ValidSample], labels: np.ndarray
                            ) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for label in sorted(set(labels.tolist())):
        members = [sample for sample, lab in zip(samples, labels) if lab == label]
        for prop in PROPERTIES:
            values = np.array([sample.measurements[prop] for sample in members])
            rows.append({
                "cluster_label": int(label),
                "property": prop,
                "property_cn": PROPERTY_CN[prop],
                "n_points": len(members),
                "center_mean": round(float(values.mean()), 4),
                "center_std": round(float(values.std(ddof=0)), 4),
                "center_median": round(float(np.median(values)), 4),
            })
    return rows


def _layer_codes(text: str) -> set[str]:
    return set(re.findall(r"\b[A-Z][a-z]?[kgtw]?\d?\b", text))


def build_cluster_profiles(samples: list[ValidSample], labels: np.ndarray,
                           graph: GraphData, chain_path: dict[str, Any] | None
                           ) -> tuple[dict[int, str], list[dict[str, Any]]]:
    """根据簇内性质中心与图结构生成可读簇名与画像（不使用真值标签）。"""
    x_matrix = property_matrix(samples)
    global_mean = x_matrix.mean(axis=0)
    global_std = x_matrix.std(axis=0) + 1e-12
    prop_index = {prop: i for i, prop in enumerate(PROPERTIES)}

    chain_label: int | None = None
    if chain_path is not None:
        path_labels = [int(labels[i]) for i in chain_path["ordered_indices"]]
        chain_label = max(set(path_labels), key=path_labels.count)

    names: dict[int, str] = {}
    profiles: list[dict[str, Any]] = []
    for label in sorted(set(labels.tolist())):
        member_idx = [i for i, lab in enumerate(labels) if lab == label]
        member_ids = [samples[i].sample_id for i in member_idx]
        means = x_matrix[member_idx].mean(axis=0)
        z_means = (means - global_mean) / global_std
        profile = {
            "cluster_label": int(label),
            "size": len(member_idx),
            "member_ids": member_ids,
            "property_means": {prop: round(float(means[prop_index[prop]]), 4) for prop in PROPERTIES},
            "property_z_means": {prop: round(float(z_means[prop_index[prop]]), 3) for prop in PROPERTIES},
        }
        if len(member_idx) == 1:
            name = "孤立特异点位簇"
        elif chain_label is not None and label == chain_label:
            name = "连续土链土壤类"
        elif z_means[prop_index["ph_h2o"]] >= 0.8:
            name = "石灰性高pH片区土壤类"
        elif z_means[prop_index["organic_matter_gkg"]] >= 0.8:
            name = "高有机质草甸土壤类"
        elif z_means[prop_index["clay_pct"]] >= 0.8:
            name = "黏质农田土壤类"
        else:
            name = f"常规农田土壤类-{label}"
        names[int(label)] = name
        profile["cluster_name"] = name
        profiles.append(profile)
    return names, profiles


def traditional_property_clustering(samples: list[ValidSample], cfg: dict[str, Any],
                                    seed: int) -> tuple[np.ndarray, float, StandardScaler]:
    """传统非空间聚类基线：仅用标准化实验室性质做 KMeans。"""
    x_matrix = property_matrix(samples)
    scaler = StandardScaler()
    x_scaled = scaler.fit_transform(x_matrix)
    k = int(cfg["clustering"]["traditional_k"])
    model = KMeans(n_clusters=k, init="k-means++", n_init=int(cfg["clustering"]["n_init"]),
                   random_state=seed, algorithm="lloyd")
    labels = model.fit_predict(x_scaled)
    sil = float(silhouette_score(x_scaled, labels, metric="euclidean"))
    return labels, sil, scaler


def build_chain_break_evidence(graph: GraphData, samples: list[ValidSample],
                                spatial_labels: np.ndarray,
                                traditional_labels: np.ndarray,
                                cfg: dict[str, Any]) -> dict[str, Any]:
    """沿识别出的连续土链路径逐条边核对聚类标签是否把链切断。"""
    min_size = int(cfg["clustering"].get("chain_path_min_size", 6))
    path = detect_chain_path(graph, min_size=min_size)
    if path is None:
        return {"path_found": False, "rows": [],
                "summary": {"conclusion": "图中未识别到简单长路径分量，无法构造土链断裂证据"}}

    sample_by_id = {sample.sample_id: sample for sample in samples}
    error_id = cfg.get("generator", {}).get("om_decimal_error_sample", "")
    rows: list[dict[str, Any]] = []

    for position, (ia, ib) in enumerate(zip(path["ordered_indices"][:-1],
                                            path["ordered_indices"][1:])):
        sid_a, sid_b = graph.sample_ids[ia], graph.sample_ids[ib]
        edge_id = path["ordered_edge_ids"][position]
        sa, sb = sample_by_id[sid_a], sample_by_id[sid_b]
        distance = float(np.hypot(sa.x - sb.x, sa.y - sb.y))
        prop_diffs = {
            prop: round(abs(sa.measurements[prop] - sb.measurements[prop]), 4)
            for prop in PROPERTIES
        }
        shared_layers = sorted(_layer_codes(sa.horizon) & _layer_codes(sb.horizon))
        base = {
            "path_id": f"chain_component_{path['component_id']}",
            "chain_position_a": position,
            "chain_position_b": position + 1,
            "edge_id": edge_id,
            "sample_id_a": sid_a,
            "sample_id_b": sid_b,
            "distance_m": round(distance, 3),
            "horizon_a": sa.horizon,
            "horizon_b": sb.horizon,
            "shared_horizon_layers": ",".join(shared_layers),
            "same_horizon_text": int(sa.horizon == sb.horizon),
            "om_diff": prop_diffs["organic_matter_gkg"],
            "ph_diff": prop_diffs["ph_h2o"],
            "tn_diff": prop_diffs["total_nitrogen_gkg"],
            "clay_diff": prop_diffs["clay_pct"],
            "involves_planted_error_point": int(error_id in (sid_a, sid_b)),
        }
        for scope, labels in (("spatial_spectral", spatial_labels),
                              ("traditional_property_kmeans", traditional_labels)):
            la, lb = int(labels[ia]), int(labels[ib])
            row = dict(base)
            row.update({
                "evidence_scope": scope,
                "cluster_label_a": la,
                "cluster_label_b": lb,
                "crosses_cluster": int(la != lb),
                "evidence_note": (
                    "空间谱聚类保持土链连续" if scope == "spatial_spectral" and la == lb
                    else "空间谱聚类在该土链邻接边上发生簇间断裂，需核查" if scope == "spatial_spectral"
                    else "传统非空间聚类在此连续土链边上切分，构成簇间邻接断裂证据"
                ),
            })
            rows.append(row)

    def crossing_edges(scope: str) -> list[dict[str, Any]]:
        return [
            {key: row[key] for key in ("edge_id", "sample_id_a", "sample_id_b",
                                       "chain_position_a", "chain_position_b",
                                       "distance_m", "om_diff",
                                       "involves_planted_error_point")}
            for row in rows if row["evidence_scope"] == scope and row["crosses_cluster"]
        ]

    spatial_crossings = crossing_edges("spatial_spectral")
    traditional_crossings = crossing_edges("traditional_property_kmeans")
    summary = {
        "path_found": True,
        "path_component_id": path["component_id"],
        "ordered_sample_ids": path["ordered_sample_ids"],
        "n_chain_points": len(path["ordered_sample_ids"]),
        "n_chain_edges": len(path["ordered_edge_ids"]),
        "spatial_crossing_edges": spatial_crossings,
        "traditional_crossing_edges": traditional_crossings,
        "n_spatial_crossings": len(spatial_crossings),
        "n_traditional_crossings": len(traditional_crossings),
        "spatial_chain_preserved": len(spatial_crossings) == 0,
        "conclusion": (
            "空间谱聚类将整条连续土链归入同一土壤类别；传统性质聚类出现 "
            f"{len(traditional_crossings)} 处链上切分，与实地连续土链冲突，"
            "应以空间邻接图聚类结果为准并对断裂边附近补采核查。"
            if not spatial_crossings else
            f"空间谱聚类仍有 {len(spatial_crossings)} 处链上断裂，需要人工复核图与嵌入参数。"
        ),
    }
    return {"path_found": True, "rows": rows, "summary": summary}


def run_clustering(graph: GraphData, samples: list[ValidSample],
                   cfg: dict[str, Any], seed: int) -> ClusterResult:
    """完整聚类流程：选 k -> 谱聚类 -> 中心/命名 -> 传统基线 -> 断裂证据。"""
    chosen_k, labels, k_table, model, elbow_k, cluster_embedding = select_k_and_cluster(
        graph, cfg, seed)

    centroids_embed = model.cluster_centers_
    distances = np.linalg.norm(
        cluster_embedding[:, None, :] - centroids_embed[None, :, :], axis=2)

    chain_path = detect_chain_path(graph, min_size=int(cfg["clustering"].get("chain_path_min_size", 6)))
    names, profiles = build_cluster_profiles(samples, labels, graph, chain_path)
    trad_labels, trad_sil, _scaler = traditional_property_clustering(samples, cfg, seed)
    evidence = build_chain_break_evidence(graph, samples, labels, trad_labels, cfg)

    return ClusterResult(
        k_chosen=chosen_k, labels=labels, k_table=k_table,
        centroids_embed=centroids_embed, distances_to_centroids=distances,
        cluster_names=names, cluster_profiles=profiles,
        traditional_labels=trad_labels, traditional_silhouette=trad_sil,
        chain_evidence=evidence, elbow_k=elbow_k,
    )
