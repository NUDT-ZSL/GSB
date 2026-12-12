"""Rule-and-importance attribution for every model disagreement."""

from __future__ import annotations

from typing import Any

import numpy as np
import pandas as pd

from . import (
    CAUSE_BOUNDARY,
    CAUSE_MISSING,
    CAUSE_OBSERVED,
    CAUSE_RARE_STRUCTURE,
    CAUSE_WAVE_TIDE,
    CAUSE_WET_JUMP,
    CAUSE_INDICATOR_CONFLICT,
    CAUSE_ZH,
)
from .features import FeatureBundle
from .models import MODEL_NAMES


class AttributionEngine:
    def __init__(
        self,
        feature_bundle: FeatureBundle,
        class_order: list[str],
        rf_model: Any | None = None,
    ) -> None:
        self.feature_bundle = feature_bundle
        self.class_order = class_order
        self.numeric = feature_bundle.numeric
        self.categorical = feature_bundle.categorical
        self.observations = None
        self.raw_reference: dict[str, tuple[float, float, float, float]] = {}
        self.aggregate_mean: dict[str, float] = {}
        self.aggregate_std: dict[str, float] = {}
        self.importance_by_aggregate: dict[str, float] = {}
        self._build_statistics(rf_model)

    def bind_observations(self, observations: pd.DataFrame) -> None:
        self.observations = observations
        for column in self.feature_bundle.raw_numeric_cols:
            values = pd.to_numeric(observations[column], errors="coerce").dropna()
            if len(values):
                q25, q75 = np.percentile(values, [25, 75])
                self.raw_reference[column] = (
                    float(values.min()), float(values.max()), float(q25), float(q75)
                )

    def _build_statistics(self, rf_model: Any | None) -> None:
        for column in self.numeric.columns:
            values = pd.to_numeric(self.numeric[column], errors="coerce").dropna()
            if len(values):
                self.aggregate_mean[column] = float(values.mean())
                std = float(values.std(ddof=1)) if len(values) > 1 else 0.0
                self.aggregate_std[column] = std if std > 1e-9 else 1.0
        if rf_model is not None:
            try:
                preprocessor = rf_model.named_steps["preprocess"]
                names = list(preprocessor.get_feature_names_out())
                importances = rf_model.named_steps["classifier"].feature_importances_
                for name, importance in zip(names, importances):
                    if str(name).startswith("num__"):
                        self.importance_by_aggregate[str(name[5:])] = float(importance)
            except Exception:
                self.importance_by_aggregate = {}

    def zscore(self, value: Any, column: str) -> float:
        try:
            number = float(value)
        except (TypeError, ValueError):
            return 0.0
        if not np.isfinite(number):
            return 0.0
        mean = self.aggregate_mean.get(column, 0.0)
        std = self.aggregate_std.get(column, 1.0) or 1.0
        return float(np.clip((number - mean) / std, -5.0, 5.0))

    def _driver_score(self, segment_row: pd.Series, base_column: str) -> tuple[float, list[str]]:
        suffix_weights = {
            "__slope": 1.25,
            "__last_valid": 1.0,
            "__mean": 0.75,
            "__max_abs_qoq_jump": 1.35,
            "__delta_last_first": 1.1,
            "__range": 0.55,
        }
        score = 0.0
        used: list[str] = []
        for aggregate_column in self.numeric.columns:
            if aggregate_column != base_column and not aggregate_column.startswith(base_column + "__"):
                continue
            suffix = aggregate_column[len(base_column):]
            weight = next((multiplier for pattern, multiplier in suffix_weights.items() if suffix.startswith(pattern)), 0.35)
            z = abs(self.zscore(segment_row.get(aggregate_column), aggregate_column))
            importance = self.importance_by_aggregate.get(aggregate_column, 0.004)
            score += importance * (0.35 + z) * weight
            if z >= 1.2:
                used.append(aggregate_column)
        return float(score), used

    def _interval_for_feature(self, sid: str, base_column: str) -> dict[str, Any] | None:
        if self.observations is None or base_column not in self.observations.columns:
            return None
        group = self.observations[self.observations["segment_id"].astype(str) == sid].sort_values("quarter_order", na_position="last")
        values = pd.to_numeric(group[base_column], errors="coerce").dropna()
        if values.empty:
            return None
        reference = self.raw_reference.get(base_column)
        latest_row = group.dropna(subset=[base_column]).iloc[-1] if group[base_column].notna().any() else None
        latest = float(pd.to_numeric(latest_row[base_column], errors="coerce")) if latest_row is not None else float(values.iloc[-1])
        interval = [round(float(values.min()), 6), round(float(values.max()), 6)]
        result = {
            "feature_code": base_column,
            "feature_name": self._zh_name(base_column),
            "observed_interval": interval,
            "dominant_range": interval,
            "latest_observed": round(latest, 6),
            "quarter_count": int(len(values)),
        }
        if reference:
            result["reference_iqr"] = [round(reference[2], 6), round(reference[3], 6)]
            result["full_reference_interval"] = [round(reference[0], 6), round(reference[1], 6)]
        return result

    @staticmethod
    def _zh_name(column: str) -> str:
        from .contracts import NUMERIC_FEATURE_SPECS

        return NUMERIC_FEATURE_SPECS.get(column, {}).get("zh", column)

    def _competing_pair(
        self,
        sid: str,
        model_probabilities: dict[str, pd.DataFrame],
        model_labels: dict[str, str],
    ) -> tuple[str, list[str]]:
        voted = [model_labels[name] for name in MODEL_NAMES if name in model_labels]
        unique_votes = list(dict.fromkeys(voted))
        if {"erosion", "stable"}.issubset(set(unique_votes)):
            pair = ["erosion", "stable"]
        elif len(unique_votes) >= 2:
            confidence = {code: 0.0 for code in self.class_order}
            for name in MODEL_NAMES:
                if name in model_probabilities and sid in model_probabilities[name].index:
                    row = model_probabilities[name].loc[sid, self.class_order]
                    for code in self.class_order:
                        confidence[code] += float(row[code])
            pair = sorted(unique_votes, key=lambda code: confidence.get(code, 0.0), reverse=True)[:2]
            pair = sorted(pair, key=lambda code: self.class_order.index(code) if code in self.class_order else 99)
        else:
            confidence = {
                code: sum(float(model_probabilities[name].loc[sid, code]) for name in MODEL_NAMES if sid in model_probabilities[name].index)
                for code in self.class_order
            }
            pair = sorted(self.class_order, key=lambda code: confidence[code], reverse=True)[:2]
        return "|".join(pair), pair

    def _longest_decisive_missing_block(self, sid: str) -> int:
        if self.observations is None:
            return 0
        columns = [
            column for column in self.feature_bundle.decisive_feature_cols
            if column in self.observations.columns
        ]
        if not columns:
            return 0
        group = self.observations[
            self.observations["segment_id"].astype(str) == sid
        ].sort_values("quarter_order", na_position="last")
        if group.empty:
            return 0
        numeric_missing = pd.DataFrame({
            column: pd.to_numeric(group[column], errors="coerce").isna()
            for column in columns
        }, index=group.index)
        all_missing = numeric_missing.all(axis=1).to_numpy(dtype=bool)
        longest = 0
        current = 0
        for missing in all_missing:
            current = current + 1 if missing else 0
            longest = max(longest, current)
        return int(longest)

    def attribute(
        self,
        sid: str,
        segment_row: pd.Series,
        ledger_row: pd.Series,
        model_probabilities: dict[str, pd.DataFrame],
        model_labels: dict[str, str],
        fusion_code: str,
    ) -> dict[str, Any]:
        pair_text, pair_codes = self._competing_pair(sid, model_probabilities, model_labels)
        missing_ratio = float(ledger_row.get("missing_cell_ratio", 0.0) or 0.0)
        key_missing_ratio = float(ledger_row.get("decisive_feature_missing_ratio", ledger_row.get("key_feature_missing_ratio", 0.0)) or 0.0)
        missing_codes = {item for item in str(ledger_row.get("missing_feature_codes", "") or "").split(";") if item}
        decisive_cols = set(self.feature_bundle.decisive_feature_cols or self.feature_bundle.key_feature_cols)
        key_missing_count = len(missing_codes.intersection(decisive_cols))
        categorical_row = self.categorical.loc[sid] if sid in self.categorical.index else pd.Series(dtype=object)
        material = str(categorical_row.get("shoreline_material", "未知"))
        segment_type = str(categorical_row.get("segment_type", "未知"))

        driver_candidates: list[tuple[float, str]] = []
        for base_column in self.feature_bundle.raw_numeric_cols:
            score, _ = self._driver_score(segment_row, base_column)
            if score > 0:
                driver_candidates.append((score, base_column))
        driver_candidates.sort(key=lambda item: item[0], reverse=True)
        selected_features = [column for _, column in driver_candidates[:3]]
        if not selected_features:
            selected_features = [column for column in self.feature_bundle.key_feature_cols if column in self.feature_bundle.raw_numeric_cols][:2]

        intervals = [item for column in selected_features if (item := self._interval_for_feature(sid, column)) is not None]

        wet_jump_z = self.zscore(segment_row.get("wet_sand_width_m__max_abs_qoq_jump"), "wet_sand_width_m__max_abs_qoq_jump")
        wet_jump_value = float(segment_row.get("wet_sand_width_m__max_abs_qoq_jump", 0.0) or 0.0)
        retreat_slope_z = self.zscore(segment_row.get("shoreline_retreat_m__slope"), "shoreline_retreat_m__slope")
        area_slope_z = self.zscore(segment_row.get("profile_area_change_m2__slope"), "profile_area_change_m2__slope")
        wave_max_z = max(
            self.zscore(segment_row.get("wave_height_m__max"), "wave_height_m__max"),
            self.zscore(segment_row.get("wave_energy_kwm__max"), "wave_energy_kwm__max"),
        )
        structure_signal = material in {"concrete", "riprap"} or segment_type in {"hard_revetment", "seawall", "managed_shore"}
        strong_profile_erosion = retreat_slope_z >= 1.25 or area_slope_z <= -1.25
        decisive_missing_block = self._longest_decisive_missing_block(sid)

        cause_code = CAUSE_BOUNDARY
        evidence: list[str] = []
        if missing_ratio > 0.20:
            missing_dominant = (
                key_missing_ratio >= 0.30
                or key_missing_count >= 3
                or decisive_missing_block >= 3
            )
            if missing_dominant:
                cause_code = CAUSE_MISSING
                evidence.append(
                    f"缺测单元格比例{missing_ratio:.1%}，决定性方向特征缺测占比{key_missing_ratio:.1%}，"
                    f"最长连续缺测{decisive_missing_block}个季次"
                )
            else:
                cause_code = CAUSE_OBSERVED
                evidence.append(f"缺测比例{missing_ratio:.1%}，但关键方向观测仍给出可识别趋势")
        elif wet_jump_z >= 2.0 or wet_jump_value >= 4.0:
            cause_code = CAUSE_WET_JUMP
            evidence.append(f"湿沙带相邻季次最大跳变{wet_jump_value:.2f}m（总体z={wet_jump_z:.2f}）")
        elif wave_max_z >= 1.4:
            cause_code = CAUSE_WAVE_TIDE
            evidence.append(f"潮位/波候极值偏离总体（z={wave_max_z:.2f}）")
        elif structure_signal and ("artificial" in pair_codes or fusion_code == "artificial"):
            cause_code = CAUSE_RARE_STRUCTURE
            evidence.append(f"岸段类型={segment_type}，材料={material}，人工结构信号突出")
        elif strong_profile_erosion and abs(wet_jump_z) >= 1.0:
            cause_code = CAUSE_INDICATOR_CONFLICT
            evidence.append("剖面后退/面积损失趋势与湿沙带或影像指标方向不一致")
        else:
            cause_code = CAUSE_BOUNDARY
            evidence.append("各指标接近类别边界且模型概率分散")

        if cause_code == CAUSE_MISSING:
            cause_family = CAUSE_MISSING
        elif cause_code in {CAUSE_OBSERVED}:
            cause_family = CAUSE_OBSERVED
        else:
            cause_family = CAUSE_OBSERVED if cause_code not in {CAUSE_RARE_STRUCTURE} else "rare_structure"

        dominant_summary = "；".join(
            f"{item['feature_name']}区间{item['observed_interval'][0]:.3g}~{item['observed_interval'][1]:.3g}"
            for item in intervals[:3]
        ) or "未取得有效主导区间"

        return {
            "segment_id": sid,
            "competing_class_pair": pair_text,
            "competing_classes": pair_codes,
            "model_label_votes": dict(model_labels),
            "fusion_label": fusion_code,
            "cause_code": cause_code,
            "cause_label": CAUSE_ZH.get(cause_code, cause_code),
            "cause_family": cause_family,
            "missing_cell_ratio": round(missing_ratio, 6),
            "key_feature_missing_ratio": round(key_missing_ratio, 6),
            "missing_feature_items": str(ledger_row.get("missing_feature_items", "") or ""),
            "dominant_features": [item["feature_code"] for item in intervals],
            "dominant_feature_ranges": intervals,
            "dominant_feature_summary": dominant_summary,
            "evidence_summary": "；".join(evidence) if evidence else dominant_summary,
            "rule_version": "coastal-attribution-v1",
        }
