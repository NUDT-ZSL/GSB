"""固定种子掩码 KMeans 与多视图表示一致性评估。"""

import numpy as np

from . import config as cfg
from .rng_util import build_rng


def _masked_distances(matrix, centers, mask):
    """按有效维度归一化的掩码欧氏距离，支持 NaN 缺失维度。"""
    n_rows = matrix.shape[0]
    n_clusters = centers.shape[0]
    distances = np.zeros((n_rows, n_clusters), dtype=np.float64)
    for row_index in range(n_rows):
        valid = mask[row_index]
        count = max(int(valid.sum()), 1)
        for center_index in range(n_clusters):
            delta = matrix[row_index, valid] - centers[center_index, valid]
            distances[row_index, center_index] = np.sqrt(
                np.dot(delta, delta) / count
            )
    return distances


def _forgy_centers(matrix, n_clusters, rng):
    chosen = rng.choice(len(matrix), size=n_clusters, replace=False)
    return matrix[chosen].copy()


def _kmeans_pp_centers(matrix, n_clusters, mask, rng):
    """支持 NaN 掩码的确定性 k-means++ 初始化。"""
    first = int(rng.integers(0, len(matrix)))
    centers = [matrix[first].copy()]
    while len(centers) < n_clusters:
        nearest = np.full(len(matrix), np.inf)
        for row_index in range(len(matrix)):
            valid = mask[row_index]
            distances = []
            for center in centers:
                delta = matrix[row_index, valid] - center[valid]
                distances.append(np.dot(delta, delta) / max(valid.sum(), 1))
            nearest[row_index] = min(distances)
        nearest = np.nan_to_num(nearest, nan=0.0, posinf=0.0)
        total = nearest.sum()
        if total <= 0:
            pick = int(rng.integers(0, len(matrix)))
        else:
            pick = int(rng.choice(len(matrix), p=nearest / total))
        centers.append(matrix[pick].copy())
    return np.array(centers, dtype=np.float64)


def _run_single_kmeans(matrix, n_clusters, centers, mask, max_iter):
    labels = np.zeros(len(matrix), dtype=np.int64)
    centers = centers.copy()
    global_means = np.nanmean(matrix, axis=0)
    for _ in range(max_iter):
        distances = _masked_distances(matrix, centers, mask)
        new_labels = np.argmin(distances, axis=1)
        if np.array_equal(new_labels, labels):
            break
        labels = new_labels
        for cluster in range(n_clusters):
            members = matrix[labels == cluster]
            member_mask = mask[labels == cluster]
            if len(members) == 0:
                # 空簇：取当前到所属中心最远的样本，并回退其缺失列为全局均值
                error = np.nan_to_num(
                    distances[np.arange(len(matrix)), labels], nan=0.0
                )
                replacement = matrix[int(np.nanargmax(error))].copy()
                missing = np.isnan(replacement)
                replacement[missing] = global_means[missing]
                centers[cluster] = replacement
                continue
            column_sum = np.where(member_mask, members, 0.0).sum(axis=0)
            column_count = member_mask.sum(axis=0)
            centers[cluster] = np.where(
                column_count > 0,
                column_sum / np.maximum(column_count, 1),
                centers[cluster],
            )
    final_distances = _masked_distances(matrix, centers, mask)
    if np.isnan(final_distances).any():
        return labels, centers, np.inf
    inertia = float(np.sum(
        final_distances[np.arange(len(matrix)), labels] ** 2
    ))
    return labels, centers, inertia


def masked_kmeans(matrix, n_clusters=cfg.DEFAULT_N_CLUSTERS, seed=0,
                  max_iter=cfg.DEFAULT_KMEANS_ITERS,
                  n_init=cfg.DEFAULT_KMEANS_INIT, use_pp=True):
    """支持 NaN 缺失维度的确定性 KMeans，多重启选最低惯性解。"""
    matrix = np.asarray(matrix, dtype=np.float64)
    mask = ~np.isnan(matrix)
    best = None
    for init_index in range(n_init):
        rng = build_rng(seed, init_index, 717)
        if use_pp:
            initial = _kmeans_pp_centers(matrix, n_clusters, mask, rng)
        else:
            initial = _forgy_centers(matrix, n_clusters, rng)
        labels, centers, inertia = _run_single_kmeans(
            matrix, n_clusters, initial, mask, max_iter
        )
        if not np.isfinite(inertia):
            continue
        if best is None or inertia < best[2]:
            best = (labels, centers, inertia)
    if best is None:
        raise RuntimeError("KMeans 所有重启均退化，无法得到有效聚类")
    return best


def _hungarian(cost):
    """方形代价矩阵的匈牙利算法（O(n^3)，仅依赖 NumPy 标量运算）。

    返回 ``(row_ind, col_ind)``，使每行唯一匹配一列且总代价最小。
    """
    n = cost.shape[0]
    u = np.zeros(n + 1)
    v = np.zeros(n + 1)
    assignment = np.zeros(n + 1, dtype=np.int64)
    column_tracker = np.zeros(n + 1, dtype=np.int64)
    for i in range(1, n + 1):
        assignment[0] = i
        min_values = np.full(n + 1, np.inf)
        used = np.zeros(n + 1, dtype=bool)
        column = 0
        while True:
            used[column] = True
            row = assignment[column]
            delta = np.inf
            next_column = 0
            for candidate in range(1, n + 1):
                if used[candidate]:
                    continue
                current = (
                    cost[row - 1, candidate - 1]
                    - u[row] - v[candidate]
                )
                if current < min_values[candidate]:
                    min_values[candidate] = current
                    column_tracker[candidate] = column
                if min_values[candidate] < delta:
                    delta = min_values[candidate]
                    next_column = candidate
            for candidate in range(n + 1):
                if used[candidate]:
                    u[assignment[candidate]] += delta
                    v[candidate] -= delta
                else:
                    min_values[candidate] -= delta
            column = next_column
            if assignment[column] == 0:
                break
        while True:
            previous = column_tracker[column]
            assignment[column] = assignment[previous]
            column = previous
            if column == 0:
                break
    row_ind = np.zeros(n, dtype=np.int64)
    for column in range(1, n + 1):
        row_ind[assignment[column] - 1] = column - 1
    return np.arange(n), row_ind


def map_labels(source_labels, target_labels, n_clusters):
    """把源标签映射到目标标签空间，使匹配一致率最大化。"""
    contingency = np.zeros((n_clusters, n_clusters), dtype=np.float64)
    for source, target in zip(source_labels, target_labels):
        contingency[source, target] += 1.0
    _, target_columns = _hungarian(-contingency)
    mapping = np.zeros(n_clusters, dtype=np.int64)
    for source in range(n_clusters):
        mapping[source] = target_columns[source]
    return mapping


def view_sampling_rounds(seed, n_rounds):
    """确定性生成每轮视图采样方案。

    采样包含：原始双视图、纯纹理视角、纯温度视角以及若干随机视图侧重，
    对应实际复核中“只信一路”或“偏向某一路”的不同判读方式。
    """
    rng = build_rng(seed, 2025)
    plans = [(1.0, 1.0)]
    while len(plans) < n_rounds:
        mode = rng.choice(
            ["dual", "texture_only", "thermal_only", "swing"],
            p=[0.20, 0.30, 0.30, 0.20],
        )
        if mode == "dual":
            plans.append((1.0, 1.0))
        elif mode == "texture_only":
            plans.append((1.0, 0.0))
        elif mode == "thermal_only":
            plans.append((0.0, 1.0))
        else:
            texture_factor = float(rng.uniform(0.4, 1.6))
            thermal_factor = float(rng.uniform(0.4, 1.6))
            plans.append((texture_factor, thermal_factor))
    return plans


def _perturb_view(fused, standardized, block_weights, ledger,
                  texture_factor, thermal_factor, feature_scale, rng):
    """按视图采样系数与特征噪声重建一轮统一表示。"""
    perturbed = np.full_like(fused, np.nan)
    for index, entry in enumerate(ledger):
        if entry["texture_present"]:
            texture_weight = entry["texture_weight"] * texture_factor
        if entry["thermal_present"]:
            thermal_weight = entry["thermal_weight"] * thermal_factor
        if entry["texture_present"] and entry["thermal_present"]:
            total = texture_weight + thermal_weight
            if total <= 1e-9:
                texture_weight, thermal_weight = 0.5, 0.5
            else:
                texture_weight /= total
                thermal_weight /= total
        else:
            texture_weight = 1.0 if entry["texture_present"] else 0.0
            thermal_weight = 1.0 if entry["thermal_present"] else 0.0

        if entry["texture_present"]:
            perturbed[index, cfg.TEXTURE_SLICE] = (
                standardized[index, cfg.TEXTURE_SLICE]
                * block_weights["texture"] * texture_weight
            )
        if entry["thermal_present"]:
            perturbed[index, cfg.THERMAL_SLICE] = (
                standardized[index, cfg.THERMAL_SLICE]
                * block_weights["thermal"] * thermal_weight
            )
        perturbed[index, cfg.AVAIL_OFFSET:] = fused[index, cfg.AVAIL_OFFSET:]

    valid = ~np.isnan(perturbed)
    noise = rng.normal(0.0, feature_scale, size=perturbed.shape)
    return np.where(valid, perturbed + noise * valid, np.nan)


def evaluate_consistency(fusion_result, seed=cfg.DEFAULT_SEED,
                         n_rounds=cfg.DEFAULT_N_ROUNDS,
                         n_clusters=cfg.DEFAULT_N_CLUSTERS,
                         perturb_scale=cfg.DEFAULT_PERTURB_SCALE,
                         threshold=cfg.DEFAULT_CONSISTENCY_THRESHOLD,
                         stage_reference=None):
    """固定种子视图采样扰动下的聚类一致率与一致性得分。

    每轮对两路视图施加确定性的视图级采样（dropout / 侧重）与小幅特征
    噪声后重新聚类，再用匈牙利算法把簇标签对齐到基线。若某批次在
    不同视图采样下被稳定指派到同一阶段，其一致性得分高；两路视图
    结论撕裂的矛盾批次会在纯纹理/纯温度轮之间翻转，得分显著下降。
    """
    fused = np.asarray(fusion_result["fused"], dtype=np.float64)
    standardized = fusion_result["standardized"]
    block_weights = fusion_result["block_weights"]
    ledger = fusion_result["ledger"]

    baseline_labels, _, _ = masked_kmeans(fused, n_clusters, seed=seed)
    plans = view_sampling_rounds(seed, n_rounds)
    round_labels = [baseline_labels]
    round_plans = [{"texture_factor": 1.0, "thermal_factor": 1.0}]
    for round_index in range(1, n_rounds):
        rng = build_rng(seed, round_index, 4242)
        texture_factor, thermal_factor = plans[round_index]
        perturbed = _perturb_view(
            fused, standardized, block_weights, ledger,
            texture_factor, thermal_factor, perturb_scale, rng,
        )
        labels, _, _ = masked_kmeans(
            perturbed, n_clusters,
            seed=build_rng(seed, round_index, 909).integers(0, 2 ** 31 - 1),
        )
        mapping = map_labels(labels, baseline_labels, n_clusters)
        round_labels.append(mapping[labels])
        round_plans.append({
            "texture_factor": float(texture_factor),
            "thermal_factor": float(thermal_factor),
        })

    assignment_table = np.stack(round_labels, axis=1)
    scores = np.zeros(len(fused), dtype=np.float64)
    for row_index in range(len(fused)):
        votes = assignment_table[row_index]
        values, counts = np.unique(votes, return_counts=True)
        scores[row_index] = counts.max() / len(votes)

    # 视图翻转幅度：纯纹理视角与纯温度视角下的阶段簇指派差异。
    # 正常批次两路至多在相邻阶段分歧，矛盾批次会跨越多个阶段。
    texture_only_labels = None
    thermal_only_labels = None
    for round_index, plan in enumerate(round_plans):
        if plan["texture_factor"] == 1.0 and plan["thermal_factor"] == 0.0:
            texture_only_labels = assignment_table[:, round_index]
        if plan["texture_factor"] == 0.0 and plan["thermal_factor"] == 1.0:
            thermal_only_labels = assignment_table[:, round_index]
    if (
        texture_only_labels is None
        or thermal_only_labels is None
        or stage_reference is None
    ):
        view_flip = np.zeros(len(fused), dtype=np.int64)
    else:
        # 簇编号不保证等于阶段编号，用已标注参考批次把基线簇
        # 映射到阶段编号后再度量跨视图阶段翻转幅度。
        reference_rows, reference_stages = stage_reference
        contingency = np.zeros(
            (n_clusters, n_clusters), dtype=np.float64
        )
        for row, stage_index in zip(reference_rows, reference_stages):
            contingency[baseline_labels[row], int(stage_index)] += 1.0
        cluster_to_stage = np.argmax(contingency, axis=1)
        texture_stage = cluster_to_stage[texture_only_labels]
        thermal_stage = cluster_to_stage[thermal_only_labels]
        view_flip = np.abs(
            texture_stage.astype(np.int64)
            - thermal_stage.astype(np.int64)
        )

    # 分歧判据：一致率低于阈值，且两路视图给出跨阶段（>=2 级）的撕裂结论。
    # 仅一致率波动但视图结论相邻的批次不视为多视图矛盾。
    both_views_available = np.array([
        bool(entry["texture_present"] and entry["thermal_present"]
             and entry["alignable"])
        for entry in fusion_result["ledger"]
    ])
    disagreement = (
        both_views_available
        & (scores < threshold)
        & (view_flip >= cfg.VIEW_FLIP_DISAGREEMENT_LEVEL)
    )
    return {
        "scores": scores,
        "threshold": float(threshold),
        "disagreement": disagreement,
        "baseline_labels": baseline_labels,
        "assignment_table": assignment_table,
        "round_labels": round_labels,
        "round_plans": round_plans,
        "view_flip_levels": view_flip,
    }
