"""样本输入校验：非法样本逐条拒绝并产出含字段名与业务码的异常记录。

拦截规则（对应业务要求 7）：
  - 缺失峰位            -> DATA_E_MISSING_PEAK_POSITION
  - 负半高宽            -> DATA_E_NEGATIVE_FWHM
  - 峰高超出量程表上限  -> DATA_E_PEAK_HEIGHT_OUT_OF_RANGE
  - 数值字段无法解析    -> DATA_E_UNPARSEABLE_NUMBER（兜底）

被拒绝的样本不会进入训练集、特征工程或反事实搜索路径。
"""

from __future__ import annotations

import csv
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional

from .config import FEATURE_ORDER, HEIGHT_FEATURES, POSITION_FEATURES, FWHM_FEATURES

CODE_MISSING_POSITION = "DATA_E_MISSING_PEAK_POSITION"
CODE_NEGATIVE_FWHM = "DATA_E_NEGATIVE_FWHM"
CODE_HEIGHT_OUT_OF_RANGE = "DATA_E_PEAK_HEIGHT_OUT_OF_RANGE"
CODE_UNPARSEABLE = "DATA_E_UNPARSEABLE_NUMBER"

FIELD_LABELS_ZH = {
    "peak_pos_hi": "高波数峰位",
    "peak_pos_lo": "低波数峰位",
    "peak_height_hi": "高波数峰峰高",
    "peak_height_lo": "低波数峰峰高",
    "fwhm_hi": "高波数峰半高宽",
    "fwhm_lo": "低波数峰半高宽",
    "baseline_slope": "基线斜率",
}


def parse_float(raw: Any) -> Optional[float]:
    if raw is None:
        return None
    if isinstance(raw, (int, float)):
        value = float(raw)
        return value if value == value else None  # NaN 检查
    text = str(raw).strip()
    if text == "" or text.lower() in {"nan", "null", "none", "na"}:
        return None
    try:
        return float(text)
    except ValueError:
        return None


def load_raw_rows(csv_path: Path | str) -> List[Dict[str, str]]:
    with open(csv_path, "r", encoding="utf-8", newline="") as handle:
        return list(csv.DictReader(handle))


@dataclass
class ValidationResult:
    valid_records: List[Dict[str, Any]] = field(default_factory=list)
    anomalies: List[Dict[str, Any]] = field(default_factory=list)
    rejected_ids: List[str] = field(default_factory=list)
    total_rows: int = 0

    def to_summary(self) -> Dict[str, Any]:
        code_counts: Dict[str, int] = {}
        for anomaly in self.anomalies:
            code_counts[anomaly["business_code"]] = code_counts.get(anomaly["business_code"], 0) + 1
        return {
            "total_rows": self.total_rows,
            "valid_samples": len(self.valid_records),
            "rejected_samples": len(self.rejected_ids),
            "anomaly_records": len(self.anomalies),
            "business_code_counts": code_counts,
            "rejected_ids": self.rejected_ids,
        }


def _anomaly(
    *,
    anomaly_index: int,
    row: Dict[str, str],
    row_index: int,
    feature: str,
    business_code: str,
    raw_value: Any,
    parsed_value: Optional[float],
    message: str,
    threshold: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    return {
        "anomaly_id": f"ANM-{anomaly_index:04d}",
        "sample_id": row.get("sample_id", ""),
        "row_index": row_index,
        "field": feature,
        "field_label_zh": FIELD_LABELS_ZH.get(feature, feature),
        "business_code": business_code,
        "severity": "reject",
        "raw_value": "" if raw_value is None else str(raw_value),
        "parsed_value": parsed_value,
        "threshold": threshold,
        "material_label": row.get("material_label", ""),
        "sample_group": row.get("sample_group", ""),
        "message_zh": message,
    }


def validate_rows(
    raw_rows: List[Dict[str, str]],
    instrument_config: Dict[str, Any],
) -> ValidationResult:
    """逐条校验；同一行可产生多条字段级异常，但该行只进入 rejected_ids 一次。"""
    result = ValidationResult(total_rows=len(raw_rows))
    anomaly_seq = 0
    range_features = instrument_config["features"]

    for row_index, row in enumerate(raw_rows, start=1):
        sample_id = row.get("sample_id", "")
        row_anomalies: List[Dict[str, Any]] = []
        parsed: Dict[str, float] = {}

        for feature in FEATURE_ORDER:
            raw_value = row.get(feature, "")
            value = parse_float(raw_value)
            if value is not None:
                parsed[feature] = value

            if feature in POSITION_FEATURES and value is None:
                anomaly_seq += 1
                row_anomalies.append(
                    _anomaly(
                        anomaly_index=anomaly_seq,
                        row=row,
                        row_index=row_index,
                        feature=feature,
                        business_code=CODE_MISSING_POSITION,
                        raw_value=raw_value,
                        parsed_value=None,
                        message=(
                            f"样本 {sample_id} 的字段 {feature}（{FIELD_LABELS_ZH[feature]}）"
                            f"缺失或不可解析，业务码 {CODE_MISSING_POSITION}："
                            "峰位是分类与反事实搜索的必需特征，该样本被逐条拒绝，"
                            "不得进入训练或反事实搜索路径。"
                        ),
                    )
                )
                continue

            if feature in FWHM_FEATURES and value is not None and value < 0:
                anomaly_seq += 1
                floor = float(range_features[feature]["min"])
                row_anomalies.append(
                    _anomaly(
                        anomaly_index=anomaly_seq,
                        row=row,
                        row_index=row_index,
                        feature=feature,
                        business_code=CODE_NEGATIVE_FWHM,
                        raw_value=raw_value,
                        parsed_value=value,
                        threshold={"min": floor, "rule": "fwhm >= 0（物性非负）"},
                        message=(
                            f"样本 {sample_id} 的字段 {feature}（{FIELD_LABELS_ZH[feature]}）"
                            f"={value} 为负，业务码 {CODE_NEGATIVE_FWHM}："
                            "半高宽物理上必须非负，该样本被逐条拒绝。"
                        ),
                    )
                )
                continue

            if feature in HEIGHT_FEATURES and value is not None:
                spec = range_features[feature]
                upper = float(spec["max"])
                lower = float(spec.get("min", 0.0))
                if value > upper or value < lower:
                    anomaly_seq += 1
                    row_anomalies.append(
                        _anomaly(
                            anomaly_index=anomaly_seq,
                            row=row,
                            row_index=row_index,
                            feature=feature,
                            business_code=CODE_HEIGHT_OUT_OF_RANGE,
                            raw_value=raw_value,
                            parsed_value=value,
                            threshold={"min": lower, "max": upper, "unit": spec.get("label_zh", "")},
                            message=(
                                f"样本 {sample_id} 的字段 {feature}（{FIELD_LABELS_ZH[feature]}）"
                                f"={value} 超出仪器量程表 [{lower}, {upper}]，"
                                f"业务码 {CODE_HEIGHT_OUT_OF_RANGE}：峰高超过量程上限 {upper}，"
                                "该样本被逐条拒绝，不得进入训练或反事实搜索路径。"
                            ),
                        )
                    )
                    continue

            if value is None and feature not in POSITION_FEATURES:
                # 非峰位数值字段缺失/不可解析同样拒绝（兜底业务码）。
                anomaly_seq += 1
                row_anomalies.append(
                    _anomaly(
                        anomaly_index=anomaly_seq,
                        row=row,
                        row_index=row_index,
                        feature=feature,
                        business_code=CODE_UNPARSEABLE,
                        raw_value=raw_value,
                        parsed_value=None,
                        message=(
                            f"样本 {sample_id} 的字段 {feature}（{FIELD_LABELS_ZH[feature]}）"
                            f"数值缺失或无法解析（raw={raw_value!r}），业务码 {CODE_UNPARSEABLE}："
                            "该样本被逐条拒绝。"
                        ),
                    )
                )

        result.anomalies.extend(row_anomalies)
        if row_anomalies:
            result.rejected_ids.append(sample_id)
        else:
            result.valid_records.append(
                {
                    "sample_id": sample_id,
                    "material_label": row.get("material_label", ""),
                    "material_name_zh": row.get("material_name_zh", ""),
                    "sample_group": row.get("sample_group", ""),
                    **parsed,
                }
            )
    return result
