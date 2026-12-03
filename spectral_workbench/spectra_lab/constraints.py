"""反事实可执行性约束检查。

读取 config/instrument_ranges.json（仪器量程表）与
config/physical_constraints.json（样品物性约束表），对反事实的每个改动特征
逐项判定是否可测、可调、物理可行；越界项产出含约束名称与阈值的拒绝原因。
"""

from __future__ import annotations

from typing import Any, Dict, List, Sequence

from .validation import FIELD_LABELS_ZH


def _check(
    *,
    code: str,
    constraint_name: str,
    feature: str,
    passed: bool,
    observed: Any,
    threshold: Any,
    rule: str,
    message: str,
) -> Dict[str, Any]:
    return {
        "check_code": code,
        "constraint_name_zh": constraint_name,
        "feature": feature,
        "feature_label_zh": FIELD_LABELS_ZH.get(feature, feature),
        "passed": bool(passed),
        "observed": observed,
        "threshold": threshold,
        "rule": rule,
        "message_zh": message,
    }


def check_instrument_feature(feature: str, new_value: float, instrument_config: Dict[str, Any]) -> List[Dict[str, Any]]:
    """对单个被改动特征做仪器量程检查，返回该特征的全部检查项。"""
    spec = instrument_config["features"][feature]
    kind = spec["kind"]
    checks: List[Dict[str, Any]] = []
    label = FIELD_LABELS_ZH.get(feature, feature)
    unit = instrument_config.get("instrument", {}).get("units", {}).get(feature, "")

    if kind == "peak_position":
        low = float(spec["adjustable_min"])
        high = float(spec["adjustable_max"])
        passed = low <= new_value <= high
        if new_value < low:
            side = "低于可调下限"
        elif new_value > high:
            side = "高于可调上限"
        else:
            side = ""
        checks.append(
            _check(
                code="INSTR_POSITION_ADJUSTABLE_RANGE",
                constraint_name="仪器峰位可调区间",
                feature=feature,
                passed=passed,
                observed=round(float(new_value), 4),
                threshold={"adjustable_min": low, "adjustable_max": high, "unit": unit},
                rule=f"{low} <= {feature} <= {high} {unit}",
                message=(
                    f"仪器量程表《峰位可调区间》：{label}（{feature}）反事实新值 {new_value:.2f} {unit}，"
                    f"{side}仪器可调工作窗口 [{low}, {high}] {unit}，该峰位改动在仪器上不可执行。"
                    if not passed
                    else f"{label}新值 {new_value:.2f} {unit} 位于仪器可调工作窗口 [{low}, {high}] {unit} 内。"
                ),
            )
        )

    elif kind == "peak_height":
        upper = float(spec["max"])
        lower = float(spec.get("min", 0.0))
        passed = lower <= new_value <= upper
        checks.append(
            _check(
                code="INSTR_PEAK_HEIGHT_LIMIT",
                constraint_name="仪器峰高上限",
                feature=feature,
                passed=passed,
                observed=round(float(new_value), 4),
                threshold={"min": lower, "max": upper, "unit": unit},
                rule=f"{lower} <= {feature} <= max={upper} {unit}",
                message=(
                    f"仪器量程表：{label}（{feature}）反事实新值 {new_value:.3f} {unit} "
                    f"超出峰高上限 {upper} {unit}（允许区间 [{lower}, {upper}]），仪器无法采集。"
                    if not passed
                    else f"{label}新值 {new_value:.3f} {unit} 未超过峰高上限 {upper} {unit}。"
                ),
            )
        )

    elif kind == "fwhm":
        floor = float(spec["min"])
        ceiling = float(spec.get("max", 200.0))
        passed = floor <= new_value <= ceiling
        checks.append(
            _check(
                code="INSTR_FWHM_FLOOR",
                constraint_name="仪器半高宽下限",
                feature=feature,
                passed=passed,
                observed=round(float(new_value), 4),
                threshold={"min": floor, "max": ceiling, "unit": unit},
                rule=f"fwhm {feature} >= min={floor} {unit}",
                message=(
                    f"仪器量程表：{label}（{feature}）反事实新值 {new_value:.2f} {unit} "
                    f"低于半高宽下限 {floor} {unit}（仪器分辨率无法支撑更窄峰），该改动不可测。"
                    if not passed
                    else f"{label}新值 {new_value:.2f} {unit} 不低于半高宽下限 {floor} {unit}。"
                ),
            )
        )

    elif kind == "baseline_slope":
        low = float(spec["min"])
        high = float(spec["max"])
        passed = low <= new_value <= high
        checks.append(
            _check(
                code="INSTR_SLOPE_RANGE",
                constraint_name="仪器基线斜率量程",
                feature=feature,
                passed=passed,
                observed=round(float(new_value), 6),
                threshold={"min": low, "max": high, "unit": unit},
                rule=f"{low} <= {feature} <= {high} {unit}",
                message=(
                    f"仪器量程表：基线斜率反事实新值 {new_value:.6f} {unit} 超出量程 [{low}, {high}]。"
                    if not passed
                    else f"基线斜率新值 {new_value:.6f} 在仪器量程 [{low}, {high}] 内。"
                ),
            )
        )

    return checks


def check_physical_constraints(
    original: Dict[str, float],
    candidate: Dict[str, float],
    physical_config: Dict[str, Any],
) -> List[Dict[str, Any]]:
    """在完整反事实状态上检查样品物性约束（含未改动的关联特征）。"""
    checks: List[Dict[str, Any]] = []
    for constraint in physical_config["constraints"]:
        code = constraint["code"]
        name = constraint["name_zh"]
        ctype = constraint["type"]

        if ctype == "peak_order":
            left = constraint["left_feature"]
            right = constraint["right_feature"]
            min_gap = float(constraint["min_separation_cm-1"])
            left_new = float(candidate[left])
            right_new = float(candidate[right])
            gap = left_new - right_new
            passed = gap + 1e-9 >= min_gap
            if not passed and gap <= 0:
                message = (
                    f"物性约束《{name}》({code}) 被违反：{left}={left_new:.2f} cm^-1 与 "
                    f"{right}={right_new:.2f} cm^-1 顺序颠倒（间距 {gap:.2f} < 0），"
                    f"阈值：两峰最小间距 {min_gap} cm^-1 且高波数峰必须在右侧。"
                )
            elif not passed:
                message = (
                    f"物性约束《{name}》({code}) 被违反：{left}-{right} 间距={gap:.2f} cm^-1 "
                    f"小于最小间距阈值 {min_gap} cm^-1。"
                )
            else:
                message = (
                    f"《{name}》通过：{left}-{right} 间距={gap:.2f} cm^-1 >= 阈值 {min_gap} cm^-1。"
                )
            checks.append(
                _check(
                    code=code,
                    constraint_name=name,
                    feature=f"{left}|{right}",
                    passed=passed,
                    observed={"left": round(left_new, 4), "right": round(right_new, 4), "gap": round(gap, 4)},
                    threshold={"min_separation_cm-1": min_gap, "rule": constraint["rule"]},
                    rule=constraint["rule"],
                    message=message,
                )
            )

        elif ctype == "slope_sign_preserve":
            feature = constraint["feature"]
            s0 = float(original[feature])
            s1 = float(candidate[feature])
            same_sign = (s0 > 0 and s1 > 0) or (s0 < 0 and s1 < 0)
            passed = same_sign
            if not passed:
                message = (
                    f"物性约束《{name}》({code}) 被违反：原始基线斜率={s0:.6f}（{'正' if s0 > 0 else '负'}），"
                    f"反事实新值={s1:.6f}（{'正' if s1 > 0 else '负' if s1 < 0 else '零'}），"
                    "符号发生反向或过零；阈值：斜率必须保持原符号且不等于 0（零点阈值 0.0）。"
                )
            else:
                message = f"《{name}》通过：基线斜率保持 {'正' if s1 > 0 else '负'} 号（{s1:.6f}）。"
            checks.append(
                _check(
                    code=code,
                    constraint_name=name,
                    feature=feature,
                    passed=passed,
                    observed={"original": round(s0, 6), "new": round(s1, 6)},
                    threshold={"zero_threshold": float(constraint.get("zero_threshold", 0.0)),
                               "rule": constraint["rule"]},
                    rule=constraint["rule"],
                    message=message,
                )
            )

    return checks


def apply_changes(original: Dict[str, float], changes: Sequence[Dict[str, Any]]) -> Dict[str, float]:
    candidate = dict(original)
    for change in changes:
        candidate[change["feature"]] = float(change["new_value"])
    return candidate


def evaluate_feasibility(
    original: Dict[str, float],
    changes: Sequence[Dict[str, Any]],
    instrument_config: Dict[str, Any],
    physical_config: Dict[str, Any],
) -> Dict[str, Any]:
    """对一条反事实做完整可行性判定。"""
    candidate = apply_changes(original, changes)
    physical_checks = check_physical_constraints(original, candidate, physical_config)

    feature_checks: List[Dict[str, Any]] = []
    rejection_reasons: List[Dict[str, Any]] = []
    for change in changes:
        feature = change["feature"]
        new_value = float(change["new_value"])
        instrument_checks = check_instrument_feature(feature, new_value, instrument_config)

        # 把与该改动特征相关的物性约束检查挂到对应改动行上，便于 UI 逐项审阅。
        related_physical = []
        for physical in physical_checks:
            target = physical["feature"]
            if target == feature or (isinstance(target, str) and feature in target.split("|")):
                related_physical.append(physical)

        all_checks = instrument_checks + related_physical
        feature_passed = all(item["passed"] for item in all_checks)
        feature_checks.append(
            {
                "feature": feature,
                "feature_label_zh": FIELD_LABELS_ZH.get(feature, feature),
                "old_value": round(float(change["old_value"]), 6),
                "new_value": round(new_value, 6),
                "direction": change.get("direction", ""),
                "delta": round(new_value - float(change["old_value"]), 6),
                "unit": instrument_config.get("instrument", {}).get("units", {}).get(feature, ""),
                "passed": feature_passed,
                "checks": all_checks,
            }
        )
        for item in all_checks:
            if not item["passed"]:
                rejection_reasons.append(
                    {
                        "code": item["check_code"],
                        "constraint_name_zh": item["constraint_name_zh"],
                        "feature": item["feature"],
                        "feature_label_zh": item["feature_label_zh"],
                        "observed": item["observed"],
                        "threshold": item["threshold"],
                        "rule": item["rule"],
                        "message_zh": item["message_zh"],
                    }
                )

    # 物性约束中未被任何改动行挂载的失败项（理论上关联特征都在 changes 中时不会遗漏）。
    mounted_codes = {reason["code"] + "|" + str(reason["feature"]) for reason in rejection_reasons}
    for physical in physical_checks:
        if not physical["passed"]:
            marker = physical["check_code"] + "|" + str(physical["feature"])
            if marker not in mounted_codes:
                rejection_reasons.append(
                    {
                        "code": physical["check_code"],
                        "constraint_name_zh": physical["constraint_name_zh"],
                        "feature": physical["feature"],
                        "feature_label_zh": physical["feature_label_zh"],
                        "observed": physical["observed"],
                        "threshold": physical["threshold"],
                        "rule": physical["rule"],
                        "message_zh": physical["message_zh"],
                    }
                )

    return {
        "feasible": len(rejection_reasons) == 0,
        "candidate_values": {key: round(float(value), 6) for key, value in candidate.items()},
        "feature_checks": feature_checks,
        "physical_checks": physical_checks,
        "rejection_reasons": rejection_reasons,
        "violation_count": len(rejection_reasons),
    }
