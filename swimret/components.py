"""四类字段的字段内相关性分量（NumPy 向量化）。

四类分量：
- stroke / cycle：归一值与查询条件是否匹配 -> {1, 0}，缺失 -> 中性 0.5 + 缺失标记
- split：分段计时按“相对查询阈值的偏差 / 字段自身离散度”的连续分量
- cadence_turn：划频连续分量 + 转身标记匹配分量的等权混合（按查询激活的子信号）

稳定性通过固定种子的候选集重复采样（bootstrap）估计分量均值方差。
"""
from __future__ import annotations

import hashlib
from typing import Any, Optional

import numpy as np

from . import BOOTSTRAP_REPEATS, FIELD_ORDER, NEUTRAL_COMPONENT

DEFAULT_SCALE = {"split": 1.5, "cadence": 5.0}
SCALE_FLOOR = {"split": 0.25, "cadence": 0.5}


def _seed_for(seed: int, query_id: str, field: str) -> int:
    digest = hashlib.sha256(f"{seed}|{query_id}|{field}".encode("utf-8")).hexdigest()
    return int(digest[:12], 16)


def robust_scale(values: np.ndarray, field: str) -> dict[str, Any]:
    """返回稳健离散度：优先 MAD->1.4826，其次样本标准差，最后字段默认尺度。"""
    valid = values[np.isfinite(values)]
    n = int(valid.size)
    if n == 0:
        return {"scale": DEFAULT_SCALE[field], "center": None, "estimator": "default_no_values",
                "n_valid": 0, "floor_applied": True}
    center = float(np.median(valid))
    mad = float(np.median(np.abs(valid - center)))
    if mad > 1e-9:
        scale = 1.4826 * mad
        estimator = "mad_1.4826"
        floor_applied = False
    elif n > 1:
        std = float(np.std(valid, ddof=1))
        if std > 1e-9:
            scale = std
            estimator = "sample_std"
            floor_applied = False
        else:
            scale = DEFAULT_SCALE[field]
            estimator = "default_constant_field"
            floor_applied = True
    else:
        scale = DEFAULT_SCALE[field]
        estimator = "default_single_value"
        floor_applied = True
    floor = SCALE_FLOOR[field]
    if scale < floor:
        scale = floor
        floor_applied = True
    return {"scale": float(scale), "center": center, "estimator": estimator,
            "n_valid": n, "floor_applied": bool(floor_applied)}


def continuous_component(
    values: np.ndarray,
    cond: dict[str, Any],
    field: str,
) -> tuple[np.ndarray, dict[str, Any]]:
    """连续分量主公式。values 中缺失用 NaN 表示。"""
    dispersion = robust_scale(values, field)
    sigma = dispersion["scale"]
    op = cond.get("op") or "anomaly"
    threshold = cond.get("threshold")
    threshold2 = cond.get("threshold2")
    scores = np.full(values.shape, NEUTRAL_COMPONENT, dtype=float)
    detail_z = np.full(values.shape, np.nan)
    detail_dev = np.full(values.shape, np.nan)
    valid = np.isfinite(values)
    x = values[valid]

    if op == "gt" and threshold is not None:
        z = (x - float(threshold)) / sigma
        c = np.clip(0.5 + 0.5 * np.tanh(z), 0.0, 1.0)
        detail_z[valid] = z
        detail_dev[valid] = x - float(threshold)
        scores[valid] = c
        method = "threshold_tanh_gt"
    elif op == "lt" and threshold is not None:
        z = (float(threshold) - x) / sigma
        c = np.clip(0.5 + 0.5 * np.tanh(z), 0.0, 1.0)
        detail_z[valid] = z
        detail_dev[valid] = float(threshold) - x
        scores[valid] = c
        method = "threshold_tanh_lt"
    elif op == "between" and threshold is not None and threshold2 is not None:
        lo, hi = min(float(threshold), float(threshold2)), max(float(threshold), float(threshold2))
        dist = np.maximum.reduce([lo - x, np.zeros_like(x), x - hi])
        c = np.exp(-((dist / sigma) ** 2))
        detail_dev[valid] = dist
        detail_z[valid] = dist / sigma
        scores[valid] = c
        method = "interval_gaussian_distance"
    elif op == "near" and threshold is not None:
        z = (x - float(threshold)) / sigma
        c = np.exp(-(z ** 2))
        detail_z[valid] = z
        detail_dev[valid] = x - float(threshold)
        scores[valid] = c
        method = "threshold_gaussian_near"
    else:  # anomaly：相对字段中心的稳健离群度
        center = dispersion["center"] if dispersion["center"] is not None else float(np.mean(x))
        z = (x - center) / sigma
        c = 1.0 - np.exp(-0.5 * (z ** 2))
        detail_z[valid] = z
        detail_dev[valid] = x - center
        scores[valid] = np.clip(c, 0.0, 1.0)
        method = "robust_outlier_gaussian"

    info = {"method": method, "dispersion": dispersion, "sigma": sigma,
            "op": op, "threshold": threshold, "threshold2": threshold2,
            "unit": cond.get("unit")}
    return scores, {**info, "_z": detail_z, "_dev": detail_dev}


def _split_values(records: list[dict[str, Any]], segment: Optional[str]) -> np.ndarray:
    values = []
    for record in records:
        splits = record.get("splits") or {}
        if segment:
            value = splits.get(segment)
            values.append(np.nan if value is None else float(value))
        elif splits:
            values.append(float(np.mean(list(splits.values()))))
        else:
            values.append(np.nan)
    return np.asarray(values, dtype=float)


def _cadence_values(records: list[dict[str, Any]]) -> np.ndarray:
    return np.asarray([
        np.nan if record.get("cadence") is None else float(record["cadence"]) for record in records
    ], dtype=float)


def _turn_scores(records: list[dict[str, Any]], wanted: bool) -> tuple[np.ndarray, np.ndarray]:
    scores = np.full(len(records), NEUTRAL_COMPONENT, dtype=float)
    missing = np.ones(len(records), dtype=bool)
    for index, record in enumerate(records):
        turn = record.get("turn")
        if turn is None:
            scores[index] = NEUTRAL_COMPONENT
            missing[index] = True
        else:
            missing[index] = False
            actual = bool(turn)
            scores[index] = 1.0 if actual == wanted else 0.0
    return scores, missing


def score_channel(
    field: str,
    records: list[dict[str, Any]],
    conditions: dict[str, Any],
) -> dict[str, Any]:
    """计算单个通道在给定记录集合上的分量。conditions 来自 primary_conditions。"""
    n = len(records)
    neutral = np.full(n, NEUTRAL_COMPONENT, dtype=float)
    availability = np.zeros(n, dtype=float)
    missing = np.zeros(n, dtype=bool)
    details: list[dict[str, Any]] = [{} for _ in range(n)]
    provenance: dict[str, Any] = {"field": field, "active": False}
    subscores: dict[str, list[float]] = {}

    if field == "stroke":
        cond = conditions.get("stroke")
        if not cond:
            return {"scores": neutral, "availability": availability, "missing": missing,
                    "details": details, "provenance": provenance, "subscores": subscores}
        target = cond["canonical"]
        scores = np.full(n, NEUTRAL_COMPONENT, dtype=float)
        for index, record in enumerate(records):
            actual = record.get("stroke")
            if actual is None:
                missing[index] = True
                scores[index] = NEUTRAL_COMPONENT
                details[index] = {"target": target, "actual": None, "kind": "missing"}
            else:
                availability[index] = 1.0
                match = actual == target
                scores[index] = 1.0 if match else 0.0
                details[index] = {"target": target, "actual": actual, "match": bool(match)}
        provenance = {"field": field, "active": True, "method": "canonical_exact_match",
                      "target": target, "target_zh": cond.get("zh"),
                      "alias_matched": cond.get("matched_alias"),
                      "training_sample_source": "内置泳姿别称词典 + 固定种子生成器泳姿词表",
                      "n_valid": int(availability.sum())}
        return {"scores": scores, "availability": availability, "missing": missing,
                "details": details, "provenance": provenance, "subscores": subscores}

    if field == "cycle":
        cond = conditions.get("cycle")
        if not cond:
            return {"scores": neutral, "availability": availability, "missing": missing,
                    "details": details, "provenance": provenance, "subscores": subscores}
        target = int(cond["value"])
        scores = np.full(n, NEUTRAL_COMPONENT, dtype=float)
        for index, record in enumerate(records):
            actual = record.get("cycle")
            if actual is None:
                missing[index] = True
                scores[index] = NEUTRAL_COMPONENT
                details[index] = {"target": target, "actual": None, "kind": "missing"}
            else:
                availability[index] = 1.0
                match = int(actual) == target
                scores[index] = 1.0 if match else 0.0
                details[index] = {"target": target, "actual": int(actual), "match": bool(match)}
        provenance = {"field": field, "active": True, "method": "cycle_number_exact_match",
                      "target": target, "raw_mention": cond.get("raw_mention"),
                      "training_sample_source": "周期短语归一规则（第N周期/Cycle N/C N）+ 种子周期编号域",
                      "n_valid": int(availability.sum())}
        return {"scores": scores, "availability": availability, "missing": missing,
                "details": details, "provenance": provenance, "subscores": subscores}

    if field == "split":
        cond = conditions.get("split")
        if not cond:
            return {"scores": neutral, "availability": availability, "missing": missing,
                    "details": details, "provenance": provenance, "subscores": subscores}
        values = _split_values(records, cond.get("segment"))
        scores, info = continuous_component(values, cond, "split")
        z_array = info.pop("_z")
        dev_array = info.pop("_dev")
        missing = ~np.isfinite(values)
        availability = np.where(missing, 0.0, 1.0).astype(float)
        for index in range(n):
            details[index] = {
                "value": None if not np.isfinite(values[index]) else round(float(values[index]), 4),
                "z": None if not np.isfinite(z_array[index]) else round(float(z_array[index]), 4),
                "deviation": None if not np.isfinite(dev_array[index]) else round(float(dev_array[index]), 4),
                "scale": round(info["sigma"], 4), "missing": bool(missing[index]),
            }
        valid_ids = [records[i]["clip_id"] for i in range(n) if np.isfinite(values[i])]
        provenance = {
            "field": field, "active": True, **{k: v for k, v in info.items() if k != "sigma"},
            "sigma": round(info["sigma"], 4),
            "segment": cond.get("segment"),
            "training_sample_source": (
                f"候选集分段计时实测值（区间 {cond.get('segment') or '各区间均值'}），"
                f"离散度估计样本 {len(valid_ids)} 条；方向由固定种子真值配对校准"),
            "sample_clip_ids": valid_ids, "n_samples": len(valid_ids),
            "missing_policy": "缺失记中性 0.5 并置 missing 标记，不置零",
        }
        return {"scores": scores, "availability": availability, "missing": missing,
                "details": details, "provenance": provenance, "subscores": subscores}

    if field == "cadence_turn":
        cad_cond = conditions.get("cadence")
        turn_cond = conditions.get("turn")
        active_subs: list[str] = []
        sub_vectors: list[np.ndarray] = []
        avail_vectors: list[np.ndarray] = []
        miss_vectors: list[np.ndarray] = []
        sub_detail: dict[str, list[dict[str, Any]]] = {}
        provenance_parts: dict[str, Any] = {}

        if cad_cond:
            active_subs.append("cadence")
            values = _cadence_values(records)
            scores_c, info_c = continuous_component(values, cad_cond, "cadence")
            z_c = info_c.pop("_z")
            dev_c = info_c.pop("_dev")
            miss_c = ~np.isfinite(values)
            avail_c = np.where(miss_c, 0.0, 1.0).astype(float)
            sub_vectors.append(scores_c)
            avail_vectors.append(avail_c)
            miss_vectors.append(miss_c)
            subscores["cadence"] = [round(float(v), 6) for v in scores_c]
            sub_detail["cadence"] = [
                {"value": None if not np.isfinite(values[i]) else round(float(values[i]), 3),
                 "z": None if not np.isfinite(z_c[i]) else round(float(z_c[i]), 4),
                 "scale": round(info_c["sigma"], 4), "missing": bool(miss_c[i])}
                for i in range(n)
            ]
            valid_ids = [records[i]["clip_id"] for i in range(n) if np.isfinite(values[i])]
            provenance_parts["cadence"] = {
                "method": info_c["method"], "dispersion": info_c["dispersion"],
                "sigma": round(info_c["sigma"], 4), "op": info_c["op"],
                "threshold": info_c["threshold"], "unit": info_c["unit"],
                "n_samples": len(valid_ids), "sample_clip_ids": valid_ids,
                "training_sample_source": "候选集划频实测值离散度 + 种子真值划频方向配对",
            }
        if turn_cond:
            active_subs.append("turn")
            scores_t, miss_t = _turn_scores(records, bool(turn_cond.get("wanted", True)))
            avail_t = np.where(miss_t, 0.0, 1.0).astype(float)
            sub_vectors.append(scores_t)
            avail_vectors.append(avail_t)
            miss_vectors.append(miss_t)
            subscores["turn"] = [round(float(v), 6) for v in scores_t]
            sub_detail["turn"] = [
                {"wanted": bool(turn_cond.get("wanted", True)),
                 "actual": records[i].get("turn"), "missing": bool(miss_t[i])}
                for i in range(n)
            ]
            provenance_parts["turn"] = {
                "method": "turn_marker_exact_match", "wanted": bool(turn_cond.get("wanted", True)),
                "raw_mention": turn_cond.get("raw_mention"),
                "n_samples": int(avail_t.sum()),
                "training_sample_source": "转身标记归一词表（有/无/缺失多写法）+ 种子转身真值",
            }

        if not active_subs:
            provenance = {"field": field, "active": False}
            return {"scores": neutral, "availability": availability, "missing": missing,
                    "details": details, "provenance": provenance, "subscores": subscores}

        stacked = np.vstack(sub_vectors)
        scores = stacked.mean(axis=0)
        availability = np.vstack(avail_vectors).mean(axis=0)
        missing = np.vstack(miss_vectors).any(axis=0)
        for index in range(n):
            details[index] = {"active_subs": active_subs,
                              "cadence": sub_detail.get("cadence", [{}] * n)[index] if "cadence" in sub_detail else None,
                              "turn": sub_detail.get("turn", [{}] * n)[index] if "turn" in sub_detail else None,
                              "missing": bool(missing[index])}
        provenance = {"field": field, "active": True, "method": "equal_weight_blend_of_active_subsignals",
                      "active_subs": active_subs, "sub_provenance": provenance_parts,
                      "missing_policy": "缺失子信号记中性 0.5 并置缺失标记"}
        return {"scores": scores, "availability": availability, "missing": missing,
                "details": details, "provenance": provenance, "subscores": subscores}

    raise ValueError(f"未知字段分量: {field}")


def bootstrap_stability(
    field: str,
    records: list[dict[str, Any]],
    conditions: dict[str, Any],
    seed: int,
    query_id: str,
    repeats: int = BOOTSTRAP_REPEATS,
) -> dict[str, Any]:
    """重复采样估计该分量通道均值的方差（稳定性来源数值）。"""
    n = len(records)
    if repeats < 2 or n == 0:
        return {"variance": 0.0, "bootstrap_mean": None, "bootstrap_std": 0.0,
                "repeats": repeats, "estimator": "bootstrap_mean_variance"}
    rng = np.random.default_rng(_seed_for(seed, query_id, field))
    means: list[float] = []
    for _ in range(repeats):
        index = rng.integers(0, n, size=n)
        boot_records = [records[i] for i in index]
        result = score_channel(field, boot_records, conditions)
        means.append(float(np.mean(result["scores"])))
    arr = np.asarray(means, dtype=float)
    return {
        "variance": round(float(np.var(arr, ddof=1)), 10),
        "bootstrap_mean": round(float(np.mean(arr)), 6),
        "bootstrap_std": round(float(np.std(arr, ddof=1)), 6),
        "repeats": repeats,
        "estimator": "bootstrap_resample_candidates_channel_mean",
    }


def compute_components(
    records: list[dict[str, Any]],
    parsed: dict[str, Any],
    seed: int = 0,
    bootstrap_repeats: int = BOOTSTRAP_REPEATS,
) -> dict[str, Any]:
    conditions = {
        "stroke": (parsed.get("slots", {}) or {}).get("stroke"),
        "cycle": (parsed.get("slots", {}) or {}).get("cycle"),
        "split": next((t for t in (parsed.get("slots", {}) or {}).get("timing", [])
                       if t.get("target") == "split"), None),
        "cadence": next((t for t in (parsed.get("slots", {}) or {}).get("timing", [])
                         if t.get("target") == "cadence"), None),
        "turn": (parsed.get("slots", {}) or {}).get("turn"),
    }
    query_id = parsed.get("query_id") or "Q?"
    channel_results: dict[str, dict[str, Any]] = {}
    stability: dict[str, dict[str, Any]] = {}
    for field in FIELD_ORDER:
        result = score_channel(field, records, conditions)
        channel_results[field] = result
        if result["provenance"].get("active"):
            stability[field] = bootstrap_stability(
                field, records, conditions, seed, query_id, bootstrap_repeats)
        else:
            stability[field] = {"variance": 0.0, "bootstrap_mean": None,
                                "bootstrap_std": 0.0, "repeats": 0,
                                "estimator": "inactive_channel_not_sampled"}

    clip_components = []
    for index, record in enumerate(records):
        clip_entry = {
            "clip_id": record["clip_id"],
            "scores": {field: round(float(channel_results[field]["scores"][index]), 6) for field in FIELD_ORDER},
            "missing": {field: bool(channel_results[field]["missing"][index]) for field in FIELD_ORDER},
            "active": {field: bool(channel_results[field]["provenance"].get("active")) for field in FIELD_ORDER},
            "availability": {field: round(float(channel_results[field]["availability"][index]), 4)
                            for field in FIELD_ORDER},
            "details": {field: channel_results[field]["details"][index] for field in FIELD_ORDER},
        }
        if channel_results["cadence_turn"]["subscores"]:
            clip_entry["subscores"] = {
                key: values[index] for key, values in channel_results["cadence_turn"]["subscores"].items()
            }
        clip_components.append(clip_entry)

    return {
        "query_id": query_id,
        "raw_text": parsed.get("raw_text", ""),
        "seed": seed,
        "bootstrap_repeats": bootstrap_repeats,
        "field_order": list(FIELD_ORDER),
        "clip_ids": [record["clip_id"] for record in records],
        "clip_components": clip_components,
        "scores_matrix": {
            field: [round(float(v), 6) for v in channel_results[field]["scores"]] for field in FIELD_ORDER
        },
        "availability_matrix": {
            field: [round(float(v), 4) for v in channel_results[field]["availability"]] for field in FIELD_ORDER
        },
        "missing_matrix": {
            field: [bool(v) for v in channel_results[field]["missing"]] for field in FIELD_ORDER
        },
        "stability": stability,
        "provenance": {field: channel_results[field]["provenance"] for field in FIELD_ORDER},
    }
