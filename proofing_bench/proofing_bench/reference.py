"""独立参考模块：不依赖被测流程的函数实现，重算关键结论并比对。

输入复用主流程已落盘的原始通道与统一表示（同一批数据），但模板距离、
聚类指派、扰动与一致性得分均在本模块内以独立代码重写，
使最终判定不依赖被测流程自证。
"""

import math

import numpy as np

from . import config as cfg
from .rng_util import build_rng


def _valid_mask(vector_a, vector_b):
    return [
        index
        for index in range(len(vector_a))
        if not (math.isnan(vector_a[index]) or math.isnan(vector_b[index]))
    ]


def reference_vector_distance(vector_a, vector_b):
    """显式循环 + math.fsum 的参考距离实现。"""
    valid = _valid_mask(vector_a, vector_b)
    if not valid:
        return float("nan")
    squared = [
        (float(vector_a[index]) - float(vector_b[index])) ** 2
        for index in valid
    ]
    return math.sqrt(math.fsum(squared) / len(valid))


def reference_stage_templates(fused, stage_names, eligible_mask):
    templates = []
    for stage_index in range(len(cfg.STAGES)):
        members = [
            row
            for row, name in enumerate(stage_names)
            if name == cfg.STAGES[stage_index] and eligible_mask[row]
        ]
        column_values = []
        for column in range(fused.shape[1]):
            values = [
                float(fused[row, column])
                for row in members
                if not math.isnan(fused[row, column])
            ]
            column_values.append(
                math.fsum(values) / len(values) if values else float("nan")
            )
        templates.append(column_values)
    return np.array(templates, dtype=np.float64)


def reference_template_distances(fused, templates):
    output = np.zeros((fused.shape[0], templates.shape[0]), dtype=np.float64)
    for row in range(fused.shape[0]):
        for stage in range(templates.shape[0]):
            output[row, stage] = reference_vector_distance(
                fused[row], templates[stage]
            )
    return output


def _reference_centroid_distance(sample, center, valid_columns):
    total = 0.0
    for column in valid_columns:
        total += (float(sample[column]) - float(center[column])) ** 2
    # 与主流程一致：按有效维度数归一化的掩码欧氏距离
    return math.sqrt(total / max(len(valid_columns), 1))


def reference_kmeans(matrix, n_clusters, seed, max_iter=cfg.DEFAULT_KMEANS_ITERS):
    """独立 k-means++ 多重启 KMeans：距离与中心更新均为显式循环实现。"""
    rows = matrix.shape[0]
    global_means = np.array([
        float(np.nanmean(matrix[:, column]))
        for column in range(matrix.shape[1])
    ])
    best_labels = None
    best_centers = None
    best_inertia = float("inf")

    for init_index in range(cfg.DEFAULT_KMEANS_INIT):
        rng = build_rng(seed, init_index, 717)
        first = int(rng.integers(0, rows))
        centers = [matrix[first].copy()]
        while len(centers) < n_clusters:
            nearest = [float("inf")] * rows
            for row in range(rows):
                valid_columns = [
                    column for column in range(matrix.shape[1])
                    if not math.isnan(matrix[row, column])
                ]
                nearest[row] = min(
                    _reference_centroid_distance(
                        matrix[row], center, valid_columns
                    )
                    ** 2
                    for center in centers
                )
            clean = [0.0 if not math.isfinite(value) else value for value in nearest]
            total = math.fsum(clean)
            if total <= 0.0:
                pick = int(rng.integers(0, rows))
            else:
                pick = int(rng.choice(rows, p=[value / total for value in clean]))
            centers.append(matrix[pick].copy())

        labels = [-1] * rows
        for _ in range(max_iter):
            new_labels = []
            for row in range(rows):
                valid_columns = [
                    column for column in range(matrix.shape[1])
                    if not math.isnan(matrix[row, column])
                ]
                best_cluster = 0
                best_distance = float("inf")
                for cluster in range(n_clusters):
                    distance = _reference_centroid_distance(
                        matrix[row], centers[cluster], valid_columns
                    )
                    if distance < best_distance:
                        best_distance = distance
                        best_cluster = cluster
                new_labels.append(best_cluster)
            if new_labels == labels:
                break
            labels = new_labels

            for cluster in range(n_clusters):
                member_rows = [
                    row for row in range(rows) if labels[row] == cluster
                ]
                if not member_rows:
                    errors = []
                    for row in range(rows):
                        valid_columns = [
                            column for column in range(matrix.shape[1])
                            if not math.isnan(matrix[row, column])
                        ]
                        errors.append(_reference_centroid_distance(
                            matrix[row], centers[labels[row]], valid_columns
                        ))
                    replacement = matrix[int(np.nanargmax(errors))].copy()
                    for column in range(matrix.shape[1]):
                        if math.isnan(replacement[column]):
                            replacement[column] = global_means[column]
                    centers[cluster] = replacement
                    continue
                for column in range(matrix.shape[1]):
                    values = [
                        float(matrix[row, column])
                        for row in member_rows
                        if not math.isnan(matrix[row, column])
                    ]
                    if values:
                        centers[cluster][column] = math.fsum(values) / len(values)

        inertia = 0.0
        for row in range(rows):
            valid_columns = [
                column for column in range(matrix.shape[1])
                if not math.isnan(matrix[row, column])
            ]
            inertia += _reference_centroid_distance(
                matrix[row], centers[labels[row]], valid_columns
            ) ** 2
        if math.isfinite(inertia) and inertia < best_inertia:
            best_inertia = inertia
            best_labels = list(labels)
            best_centers = [center.copy() for center in centers]

    return (
        np.array(best_labels, dtype=np.int64),
        np.array(best_centers, dtype=np.float64),
    )


def _reference_hungarian(cost):
    """参考模块自带的匈牙利实现（显式列表，与主流程代码相互独立）。"""
    n = len(cost)
    u = [0.0] * (n + 1)
    v = [0.0] * (n + 1)
    assignment = [0] * (n + 1)
    for i in range(1, n + 1):
        assignment[0] = i
        min_values = [float("inf")] * (n + 1)
        used = [False] * (n + 1)
        tracker = [0] * (n + 1)
        column = 0
        while True:
            used[column] = True
            row = assignment[column]
            delta = float("inf")
            next_column = 0
            for candidate in range(1, n + 1):
                if used[candidate]:
                    continue
                current = (
                    float(cost[row - 1][candidate - 1])
                    - u[row] - v[candidate]
                )
                if current < min_values[candidate]:
                    min_values[candidate] = current
                    tracker[candidate] = column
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
            previous = tracker[column]
            assignment[column] = assignment[previous]
            column = previous
            if column == 0:
                break
    mapping = [0] * n
    for column in range(1, n + 1):
        mapping[assignment[column] - 1] = column - 1
    return mapping


def _reference_label_mapping(source_labels, baseline_labels, n_clusters):
    """独立标签对齐：列联表上的匈牙利最优匹配。"""
    contingency = [
        [0.0 for _ in range(n_clusters)] for _ in range(n_clusters)
    ]
    for source, target in zip(source_labels, baseline_labels):
        contingency[int(source)][int(target)] += 1.0
    cost = [[-value for value in row] for row in contingency]
    return np.array(
        _reference_hungarian(cost), dtype=np.int64
    )


def _reference_view_plans(seed, n_rounds):
    """独立复现视图采样方案（与主流程同一固定种子序列）。"""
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
            plans.append((
                float(rng.uniform(0.4, 1.6)),
                float(rng.uniform(0.4, 1.6)),
            ))
    return plans


def _reference_perturb(fusion_result, texture_factor, thermal_factor,
                       feature_scale, rng):
    """独立重建一轮视图采样后的统一表示。"""
    fused = fusion_result["fused"]
    standardized = fusion_result["standardized"]
    block_weights = fusion_result["block_weights"]
    ledger = fusion_result["ledger"]
    output = np.full(fused.shape, np.nan, dtype=np.float64)
    for index, entry in enumerate(ledger):
        texture_weight = (
            entry["texture_weight"] * texture_factor
            if entry["texture_present"] else 0.0
        )
        thermal_weight = (
            entry["thermal_weight"] * thermal_factor
            if entry["thermal_present"] else 0.0
        )
        if entry["texture_present"] and entry["thermal_present"]:
            total = texture_weight + thermal_weight
            if total <= 1e-9:
                texture_weight, thermal_weight = 0.5, 0.5
            else:
                texture_weight /= total
                thermal_weight /= total
        else:
            if entry["texture_present"]:
                texture_weight, thermal_weight = 1.0, 0.0
            else:
                texture_weight, thermal_weight = 0.0, 1.0
        if entry["texture_present"]:
            output[index, cfg.TEXTURE_SLICE] = (
                standardized[index, cfg.TEXTURE_SLICE]
                * block_weights["texture"] * texture_weight
            )
        if entry["thermal_present"]:
            output[index, cfg.THERMAL_SLICE] = (
                standardized[index, cfg.THERMAL_SLICE]
                * block_weights["thermal"] * thermal_weight
            )
        output[index, cfg.AVAIL_OFFSET:] = fused[index, cfg.AVAIL_OFFSET:]
    valid = ~np.isnan(output)
    noise = rng.normal(0.0, feature_scale, size=output.shape)
    return np.where(valid, output + noise * valid, np.nan)


def reference_consistency(fusion_result, stage_reference=None,
                          seed=cfg.DEFAULT_SEED,
                          n_rounds=cfg.DEFAULT_N_ROUNDS,
                          n_clusters=cfg.DEFAULT_N_CLUSTERS,
                          perturb_scale=cfg.DEFAULT_PERTURB_SCALE,
                          threshold=cfg.DEFAULT_CONSISTENCY_THRESHOLD):
    """独立重算视图采样、聚类指派与逐批次一致性得分。"""
    matrix = np.asarray(fusion_result["fused"], dtype=np.float64)
    baseline, _ = reference_kmeans(matrix, n_clusters, seed=seed)
    plans = _reference_view_plans(seed, n_rounds)
    table = [baseline]
    for round_index in range(1, n_rounds):
        rng = build_rng(seed, round_index, 4242)
        texture_factor, thermal_factor = plans[round_index]
        perturbed = _reference_perturb(
            fusion_result, texture_factor, thermal_factor,
            perturb_scale, rng,
        )
        round_seed = int(
            build_rng(seed, round_index, 909).integers(0, 2 ** 31 - 1)
        )
        labels, _ = reference_kmeans(
            perturbed, n_clusters, seed=round_seed
        )
        mapping = _reference_label_mapping(labels, baseline, n_clusters)
        table.append(mapping[labels])

    assignment_table = np.stack(table, axis=1)
    scores = np.zeros(matrix.shape[0], dtype=np.float64)
    for row in range(matrix.shape[0]):
        counts = {}
        for value in assignment_table[row]:
            value = int(value)
            counts[value] = counts.get(value, 0) + 1
        scores[row] = max(counts.values()) / n_rounds

    texture_only = None
    thermal_only = None
    for round_index, plan in enumerate(plans):
        if round_index == 0:
            continue
        if plan[0] == 1.0 and plan[1] == 0.0:
            texture_only = assignment_table[:, round_index]
        if plan[0] == 0.0 and plan[1] == 1.0:
            thermal_only = assignment_table[:, round_index]
    if texture_only is None or thermal_only is None or stage_reference is None:
        view_flip = np.zeros(matrix.shape[0], dtype=np.int64)
    else:
        reference_rows, reference_stages = stage_reference
        contingency = np.zeros((n_clusters, n_clusters), dtype=np.float64)
        for row, stage_index in zip(reference_rows, reference_stages):
            contingency[int(baseline[row]), int(stage_index)] += 1.0
        cluster_to_stage = np.argmax(contingency, axis=1)
        texture_stage = cluster_to_stage[texture_only]
        thermal_stage = cluster_to_stage[thermal_only]
        view_flip = np.abs(
            texture_stage.astype(np.int64)
            - thermal_stage.astype(np.int64)
        )
    both_views_available = np.array([
        bool(
            entry["texture_present"]
            and entry["thermal_present"]
            and entry["alignable"]
        )
        for entry in fusion_result["ledger"]
    ])
    disagreement = (
        both_views_available
        & (scores < threshold)
        & (view_flip >= cfg.VIEW_FLIP_DISAGREEMENT_LEVEL)
    )
    return {
        "scores": scores,
        "disagreement": disagreement,
        "baseline_labels": baseline,
        "assignment_table": assignment_table,
        "view_flip_levels": view_flip,
    }


def cross_check(fusion_result, stage_names, eligible_mask, main_result,
                tolerance_distance=cfg.REF_DIST_TOL,
                tolerance_consistency=cfg.REF_CONSISTENCY_TOL):
    """逐批次比对参考实现与主流程，输出偏差分布与一致性判定。"""
    fused = fusion_result["fused"]
    templates = reference_stage_templates(
        fused, stage_names, eligible_mask
    )
    distances = reference_template_distances(fused, templates)
    reference_rows = [
        index for index, eligible in enumerate(eligible_mask) if eligible
    ]
    reference_stages = [
        cfg.STAGE_INDEX[stage_names[index]] for index in reference_rows
    ]
    consistency = reference_consistency(
        fusion_result,
        stage_reference=(reference_rows, reference_stages),
    )

    distance_delta = np.abs(distances - main_result["template_distances"])
    score_delta = np.abs(
        consistency["scores"] - main_result["consistency_scores"]
    )
    assignment_match = np.array_equal(
        consistency["assignment_table"],
        main_result["assignment_table"],
    )
    disagreement_match = np.array_equal(
        consistency["disagreement"], main_result["disagreement"]
    )
    main_review_ids = [
        entry["batch_id"] for entry in main_result["review_entries"]
    ]
    reference_review_ids = [
        main_result["batch_ids"][index]
        for index, flag in enumerate(consistency["disagreement"])
        if flag
    ]
    review_ids_match = (
        set(main_review_ids) == set(reference_review_ids)
    )
    review_sorted_by_score = all(
        main_result["review_entries"][index]["consistency_score"]
        <= main_result["review_entries"][index + 1]["consistency_score"]
        for index in range(len(main_result["review_entries"]) - 1)
    )

    verdict = bool(
        np.nanmax(distance_delta) <= tolerance_distance
        and np.nanmax(score_delta) <= tolerance_consistency
        and assignment_match
        and disagreement_match
        and review_ids_match
    )
    return {
        "verdict_pass": verdict,
        "distance_deviation": {
            "max": float(np.nanmax(distance_delta)),
            "mean": float(np.nanmean(distance_delta)),
            "p95": float(np.nanquantile(distance_delta, 0.95)),
            "tolerance": tolerance_distance,
        },
        "consistency_deviation": {
            "max": float(np.nanmax(score_delta)),
            "mean": float(np.nanmean(score_delta)),
            "tolerance": tolerance_consistency,
        },
        "assignment_table_identical": bool(assignment_match),
        "disagreement_membership_identical": bool(disagreement_match),
        "review_list_identical": bool(
            review_ids_match and review_sorted_by_score
        ),
        "review_membership_identical": bool(review_ids_match),
        "review_sorted_ascending": bool(review_sorted_by_score),
        "reference_disagreement_ids": [
            main_result["batch_ids"][index]
            for index, flag in enumerate(consistency["disagreement"])
            if flag
        ],
        "main_disagreement_ids": [
            main_result["batch_ids"][index]
            for index, flag in enumerate(main_result["disagreement"])
            if flag
        ],
    }
