"""三版异构交换策略配置归一化：统一字段命名、结果单位与交换时限单位。

输出每版策略的统一模型，并保留来源版本追溯（原始字段、单位换算、时限换算）
以及该版危急值阈值的计算口径说明。
"""
import json
import os

# 各检验项目的归一（规范）单位
CANONICAL_UNITS = {"GLU": "mmol/L", "K": "mmol/L", "WBC": "10^9/L"}

# 结果单位换算表: (源单位, 目标单位) -> 乘积因子
UNIT_CONVERSIONS = {("mg/dL", "mmol/L"): 1.0 / 18.0}

# 交换时限单位 -> 分钟 的换算因子
LIMIT_UNIT_TO_MINUTES = {"minute": 1.0, "min": 1.0, "hour": 60.0, "second": 1.0 / 60.0}


def convert_value(value, from_unit, to_unit):
    """把结果值从 from_unit 换算到 to_unit；无换算路径时抛错。"""
    if from_unit == to_unit:
        return round(float(value), 4), None
    factor = UNIT_CONVERSIONS.get((from_unit, to_unit))
    if factor is None:
        raise ValueError(f"缺少单位换算路径: {from_unit} -> {to_unit}")
    return round(float(value) * factor, 4), f"{from_unit}->{to_unit} x{factor:.6f}"


def _limit_to_minutes(value, unit):
    factor = LIMIT_UNIT_TO_MINUTES[unit]
    minutes = round(float(value) * factor, 4)
    note = None if unit in ("minute", "min") else f"{value}{unit} -> {minutes}min"
    return minutes, note


def _threshold_rule(low, high):
    if low is not None and high is not None:
        return "two_sided"
    if high is not None:
        return "upper_only"
    return "lower_only"


def _unified_item(code, unit, low, high, limit_minutes):
    return {
        "test_item": code,
        "canonical_unit": unit,
        "critical_low": low,
        "critical_high": high,
        "exchange_limit_minutes": limit_minutes,
        "threshold_rule": _threshold_rule(low, high),
    }


# ---------------------------------------------------------------- 三版解析器

def _parse_v1(raw, source_file):
    items, provenance = {}, {}
    for it in raw["items"]:
        code = it["code"]
        limit_min, limit_note = _limit_to_minutes(it["limit"], it["limitUnit"])
        items[code] = _unified_item(code, it["unit"], it["critLow"], it["critHigh"], limit_min)
        provenance[code] = {
            "original_fields": {"code": code, "critLow": it["critLow"],
                                "critHigh": it["critHigh"], "limit": it["limit"],
                                "limitUnit": it["limitUnit"]},
            "unit_conversion": None,
            "limit_conversion": limit_note,
        }
    return {
        "version": raw["policyVer"],
        "source": {"file": source_file, "raw_format": "v1_legacy_keys"},
        "threshold_caliber": "双侧绝对阈值(critical_low/critical_high)，结果单位直接采用版内声明单位",
        "items": items,
        "provenance": provenance,
    }


def _parse_v2(raw, source_file):
    items, provenance = {}, {}
    for it in raw["items"]:
        code = it["itemCode"]
        canonical = CANONICAL_UNITS[code]
        low, low_cv = convert_value(it["criticalLow"], it["resultUnit"], canonical)
        high, high_cv = convert_value(it["criticalHigh"], it["resultUnit"], canonical)
        limit_min, limit_note = _limit_to_minutes(it["exchangeTimeLimitSec"], "second")
        items[code] = _unified_item(code, canonical, low, high, limit_min)
        provenance[code] = {
            "original_fields": {"itemCode": code, "resultUnit": it["resultUnit"],
                                "criticalLow": it["criticalLow"],
                                "criticalHigh": it["criticalHigh"],
                                "exchangeTimeLimitSec": it["exchangeTimeLimitSec"]},
            "unit_conversion": low_cv or high_cv,
            "limit_conversion": limit_note,
        }
    return {
        "version": raw["version"],
        "source": {"file": source_file, "raw_format": "v2_camelcase_sec"},
        "threshold_caliber": ("双侧绝对阈值；GLU 原始单位 mg/dL 按 1/18 换算为 mmol/L 后比较，"
                              "其余项目直接采用版内声明单位"),
        "items": items,
        "provenance": provenance,
    }


def _parse_v3(raw, source_file):
    items, provenance = {}, {}
    for it in raw["itemPolicies"]:
        code = it["item"]
        th = it["thresholds"]
        low, high = th.get("low"), th.get("high")
        limit_min, limit_note = _limit_to_minutes(it["exchangeLimit"]["value"],
                                                  it["exchangeLimit"]["unit"])
        items[code] = _unified_item(code, it["unit"], low, high, limit_min)
        provenance[code] = {
            "original_fields": {"item": code, "thresholds": dict(th),
                                "exchangeLimit": dict(it["exchangeLimit"])},
            "unit_conversion": None,
            "limit_conversion": limit_note,
        }
    return {
        "version": raw["version"],
        "source": {"file": source_file, "raw_format": "v3_nested_thresholds"},
        "threshold_caliber": ("GLU/K 双侧绝对阈值；WBC 仅上限阈值(upper_only)，"
                              "低于下限时不再判定危急"),
        "items": items,
        "provenance": provenance,
    }


def normalize_policy(raw, source_file):
    """按原始结构自动识别版本格式并归一。"""
    if "policyVer" in raw:
        return _parse_v1(raw, source_file)
    if "itemPolicies" in raw:
        return _parse_v3(raw, source_file)
    return _parse_v2(raw, source_file)


def load_policies(policy_dir):
    """读取目录下全部策略文件，返回 {版本号: 归一模型}（按版本号排序）。"""
    policies = {}
    for name in sorted(os.listdir(policy_dir)):
        if not name.endswith(".json"):
            continue
        path = os.path.join(policy_dir, name)
        with open(path, encoding="utf-8") as fh:
            raw = json.load(fh)
        model = normalize_policy(raw, os.path.relpath(path))
        policies[model["version"]] = model
    return dict(sorted(policies.items()))
