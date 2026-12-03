"""分箱特征空间中的受限逐步扰动反事实搜索。

搜索目标（字典序）：
  1. 使分类器预测类别发生翻转（argmax != 原预测类别）；
  2. 改动的特征数最少（逐层 k=1,2,3 枚举）；
  3. 在改动特征数相同的解中，加权改动幅度（加权欧氏距离）最小。

“受限逐步扰动”：
  - 峰位在等宽箱序号空间中按相邻箱步进，每特征最多 max_steps 个箱；
  - 连续特征按仪器量程表 candidate_step 定长网格步进，每特征最多 max_steps 步；
  - 候选值集合是有限确定性网格，枚举顺序固定，结果可逐字段复现。
"""

from __future__ import annotations

from itertools import combinations, product
from typing import Any, Dict, List, Optional, Sequence, Tuple

import numpy as np

from .config import FEATURE_ORDER, POSITION_FEATURES
from .scoring import weighted_distance
from .validation import FIELD_LABELS_ZH


def build_candidate_levels(
    feature: str,
    current_value: float,
    encoder: Any,
    model_config: Dict[str, Any],
    instrument_config: Dict[str, Any],
) -> List[Dict[str, Any]]:
    """生成单个特征的全部受限候选新值（不含原值），按确定性顺序排列。"""
    search_cfg = model_config["counterfactual_search"]
    max_steps = int(search_cfg["max_steps"][feature])
    levels: List[Dict[str, Any]] = []

    if feature in POSITION_FEATURES:
        bin_width = float(model_config["encoding"]["position_bin_width_cm-1"])
        from_bin = encoder.bin_of_value(current_value)
        lower_bin = max(0, from_bin - max_steps)
        upper_bin = min(encoder.n_bins - 1, from_bin + max_steps)
        for bin_index in range(lower_bin, upper_bin + 1):
            if bin_index == from_bin:
                continue
            new_value = encoder.center_of_bin(bin_index)
            levels.append(
                {
                    "feature": feature,
                    "new_value": round(float(new_value), 6),
                    "bin_index": int(bin_index),
                    "from_bin": int(from_bin),
                    "step_index": int(bin_index - from_bin),
                    "grid_step": bin_width,
                }
            )
    else:
        step = float(instrument_config["features"][feature]["candidate_step"])
        for step_index in range(-max_steps, max_steps + 1):
            if step_index == 0:
                continue
            new_value = round(float(current_value) + step_index * step, 6)
            # 物理非负约束仅用于候选网格的基本合法性；量程/物性的完整判定仍由约束模块执行。
            if feature.startswith("peak_height") or feature.startswith("fwhm"):
                if new_value <= 0:
                    continue
            levels.append(
                {
                    "feature": feature,
                    "new_value": float(new_value),
                    "bin_index": None,
                    "from_bin": None,
                    "step_index": int(step_index),
                    "grid_step": step,
                }
            )

    # 确定性排序：先按原始量变化幅度，再按新值，保证并列时选择稳定。
    levels.sort(key=lambda level: (abs(float(level["new_value"]) - float(current_value)),
                                   float(level["new_value"]), level["step_index"]))
    return levels


def _make_change(original: Dict[str, float], level: Dict[str, Any], unit: str) -> Dict[str, Any]:
    feature = level["feature"]
    old_value = float(original[feature])
    new_value = float(level["new_value"])
    delta = round(new_value - old_value, 6)
    if abs(delta) <= 1e-9:
        direction = "unchanged"
    elif delta > 0:
        direction = "increase"
    else:
        direction = "decrease"
    return {
        "feature": feature,
        "feature_label_zh": FIELD_LABELS_ZH.get(feature, feature),
        "old_value": round(old_value, 6),
        "new_value": round(new_value, 6),
        "direction": direction,
        "delta": delta,
        "unit": unit,
        "bin_from": level.get("from_bin"),
        "bin_to": level.get("bin_index"),
        "step_index": level.get("step_index"),
        "grid_step": level.get("grid_step"),
    }


def _changes_signature(changes: Sequence[Dict[str, Any]]) -> Tuple[Tuple[str, float], ...]:
    return tuple((change["feature"], round(float(change["new_value"]), 6)) for change in changes)


class CounterfactualSearcher:
    def __init__(self, model: Any, encoder: Any, model_config: Dict[str, Any],
                 instrument_config: Dict[str, Any]):
        self.model = model
        self.encoder = encoder
        self.config = model_config
        self.instrument = instrument_config
        search_cfg = model_config["counterfactual_search"]
        self.scales = search_cfg["distance_scales"]
        self.weights = search_cfg["distance_weights"]
        self.max_k = int(search_cfg["max_changed_features"])
        self.units = instrument_config.get("instrument", {}).get("units", {})
        self.evaluated = 0

    def _predict(self, records: List[Dict[str, float]]) -> np.ndarray:
        self.evaluated += len(records)
        return self.model.predict_proba(self.encoder.encode(records))

    def _solution_from_rows(
        self,
        original: Dict[str, float],
        feature_set: Sequence[str],
        combo_levels: Sequence[Sequence[Dict[str, Any]]],
        proba_rows: np.ndarray,
        original_pred_index: int,
        layer_k: int,
    ) -> Optional[Dict[str, Any]]:
        """从一批组合的预测结果中挑选该层内最优翻转解。"""
        best: Optional[Dict[str, Any]] = None
        class_codes = self.model.class_codes
        for row_index, level_combo in enumerate(combo_levels):
            proba = proba_rows[row_index]
            target_index = int(np.argmax(proba))
            if target_index == original_pred_index:
                continue
            changes = [
                _make_change(original, level, self.units.get(level["feature"], ""))
                for level in level_combo
            ]
            distance = weighted_distance(changes, self.scales, self.weights)
            candidate = dict(original)
            for change in changes:
                candidate[change["feature"]] = change["new_value"]
            candidate_proba = proba
            candidate_solution = {
                "changes": changes,
                "candidate": candidate,
                "target_index": target_index,
                "target_class": class_codes[target_index],
                "distance": float(distance),
                "proba_after": candidate_proba,
                "layer_k": layer_k,
                "tie_key": (round(float(distance), 12), _changes_signature(changes)),
            }
            if best is None or candidate_solution["tie_key"] < best["tie_key"]:
                best = candidate_solution
        return best

    def search(self, sample: Dict[str, Any], predicted_class: str) -> Dict[str, Any]:
        original = {feature: float(sample[feature]) for feature in FEATURE_ORDER}
        pred_index = self.model.class_codes.index(predicted_class)
        orig_proba = self.model.predict_proba(self.encoder.encode_one(original))[0]
        self.evaluated = 1  # 原始样本自身的一次预测

        levels_by_feature: Dict[str, List[Dict[str, Any]]] = {
            feature: build_candidate_levels(
                feature, original[feature], self.encoder, self.config, self.instrument
            )
            for feature in FEATURE_ORDER
        }
        level_counts = {feature: len(levels_by_feature[feature]) for feature in FEATURE_ORDER}

        best_solution: Optional[Dict[str, Any]] = None
        layers_tried: List[int] = []

        for k in range(1, self.max_k + 1):
            layers_tried.append(k)
            layer_best: Optional[Dict[str, Any]] = None

            if k == 1:
                for feature in FEATURE_ORDER:
                    levels = levels_by_feature[feature]
                    if not levels:
                        continue
                    records = []
                    combo_levels = []
                    for level in levels:
                        record = dict(original)
                        record[feature] = level["new_value"]
                        records.append(record)
                        combo_levels.append([level])
                    proba_rows = self._predict(records)
                    solution = self._solution_from_rows(
                        original, [feature], combo_levels, proba_rows, pred_index, k
                    )
                    if solution and (layer_best is None or solution["tie_key"] < layer_best["tie_key"]):
                        layer_best = solution

            elif k == 2:
                for feature_a, feature_b in combinations(FEATURE_ORDER, 2):
                    levels_a = levels_by_feature[feature_a]
                    levels_b = levels_by_feature[feature_b]
                    if not levels_a or not levels_b:
                        continue
                    records: List[Dict[str, float]] = []
                    combo_levels: List[List[Dict[str, Any]]] = []
                    for level_a, level_b in product(levels_a, levels_b):
                        record = dict(original)
                        record[feature_a] = level_a["new_value"]
                        record[feature_b] = level_b["new_value"]
                        records.append(record)
                        combo_levels.append([level_a, level_b])
                    proba_rows = self._predict(records)
                    solution = self._solution_from_rows(
                        original, [feature_a, feature_b], combo_levels, proba_rows, pred_index, k
                    )
                    if solution and (layer_best is None or solution["tie_key"] < layer_best["tie_key"]):
                        layer_best = solution

            else:
                # k=3：生成全部组合后按加权距离升序分批预测，第一个翻转即该层最优。
                for triple in combinations(FEATURE_ORDER, 3):
                    level_lists = [levels_by_feature[feature] for feature in triple]
                    if any(not levels for levels in level_lists):
                        continue
                    combos: List[List[Dict[str, Any]]] = []
                    combo_distances: List[float] = []
                    for combo in product(*level_lists):
                        changes_preview = [
                            _make_change(original, level, self.units.get(level["feature"], ""))
                            for level in combo
                        ]
                        combos.append(list(combo))
                        combo_distances.append(weighted_distance(changes_preview, self.scales, self.weights))
                    order = np.argsort(np.asarray(combo_distances), kind="stable")
                    chunk_size = 4096
                    triple_best: Optional[Dict[str, Any]] = None
                    for start in range(0, len(order), chunk_size):
                        index_chunk = order[start:start + chunk_size]
                        records = []
                        chunk_combos = []
                        for combo_index in index_chunk:
                            combo = combos[int(combo_index)]
                            record = dict(original)
                            for level in combo:
                                record[level["feature"]] = level["new_value"]
                            records.append(record)
                            chunk_combos.append(combo)
                        proba_rows = self._predict(records)
                        solution = self._solution_from_rows(
                            original, list(triple), chunk_combos, proba_rows, pred_index, k
                        )
                        if solution is not None:
                            triple_best = solution
                            break
                    if triple_best and (layer_best is None or triple_best["tie_key"] < layer_best["tie_key"]):
                        layer_best = triple_best

            if layer_best is not None:
                best_solution = layer_best
                break

        result: Dict[str, Any] = {
            "sample_id": sample["sample_id"],
            "predicted_class": predicted_class,
            "original_probability": {
                code: round(float(orig_proba[index]), 9)
                for index, code in enumerate(self.model.class_codes)
            },
            "search_strategy": "layered_exhaustive_step_grid_min_features_then_distance",
            "layers_tried": layers_tried,
            "candidates_evaluated": int(self.evaluated),
            "candidate_level_counts": level_counts,
            "max_changed_features_allowed": self.max_k,
        }

        if best_solution is None:
            result.update({"flip_found": False, "target_class": None, "changes": [],
                           "changed_feature_count": 0, "weighted_distance": None})
            return result

        after_proba = best_solution["proba_after"]
        target_index = best_solution["target_index"]
        target_code = best_solution["target_class"]
        confidence_before = float(orig_proba[target_index])
        confidence_after = float(after_proba[target_index])
        result.update(
            {
                "flip_found": True,
                "target_class": target_code,
                "changed_feature_count": len(best_solution["changes"]),
                "changes": best_solution["changes"],
                "weighted_distance": round(best_solution["distance"], 9),
                "probability_after": {
                    code: round(float(after_proba[index]), 9)
                    for index, code in enumerate(self.model.class_codes)
                },
                "target_confidence_before": round(confidence_before, 9),
                "target_confidence_after": round(confidence_after, 9),
                "confidence_gain": round(confidence_after - confidence_before, 9),
                "final_prediction_check": self.model.class_codes[int(np.argmax(after_proba))],
            }
        )
        return result


def search_counterfactual(
    sample: Dict[str, Any],
    predicted_class: str,
    model: Any,
    encoder: Any,
    model_config: Dict[str, Any],
    instrument_config: Dict[str, Any],
) -> Dict[str, Any]:
    return CounterfactualSearcher(
        model, encoder, model_config, instrument_config
    ).search(sample, predicted_class)
