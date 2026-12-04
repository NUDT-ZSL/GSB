"""绑定参数归一：月份 -> 整数年月 YYYYMM，省份 -> 两位编码，年龄段 -> 标准键。

每次归一都返回命中的分支名称（branch）与逐步审计记录，归一口径完全透明，
供账目与诊断视图引用。任何无法归一的参数都给出业务码与原因，由上层安全回退。
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

from . import BUSINESS_CODE_PARAM, BUSINESS_CODE_PROVINCE
from .config import AgeBandSpec, GeneratorConfig, ProvinceSpec

# 月份归一分支名称（同时写入账目 norm_branches）
MONTH_ABSENT = "month_absent"
MONTH_DASH_STRING = "month_dash_string"        # "2023-07" / "2023-7"
MONTH_SLASH_STRING = "month_slash_string"        # "2023/07"
MONTH_DOT_STRING = "month_dot_string"            # "2023.07"
MONTH_CN_STRING = "month_cn_string"             # "2023年7月"
MONTH_YYYYMM_INT = "month_yyyymm_integer"      # 202307（整数）
MONTH_YYYYMM_DIGITS = "month_yyyymm_digit_string"  # "202307"（纯数字串）
MONTH_BARE_INT = "month_bare_integer_default_year"  # 7（整数月份，补默认年）
MONTH_BARE_STRING = "month_bare_digit_string_default_year"  # "7"
MONTH_INVALID = "month_invalid"

PROVINCE_ABSENT = "province_absent"
PROVINCE_FULL_NAME = "province_full_name"
PROVINCE_SHORT_NAME = "province_short_name"
PROVINCE_ALIAS = "province_alias_stripped_suffix"
PROVINCE_CODE_STRING = "province_code_string"
PROVINCE_CODE_INT = "province_code_integer"
PROVINCE_UNKNOWN = "province_unknown"

AGE_ABSENT = "age_absent"
AGE_KEY = "age_band_key"
AGE_LABEL = "age_band_label"
AGE_INVALID = "age_band_invalid"

_SEPARATED_MONTH_RE = re.compile(r"^\s*(\d{4})\s*([\-/.年])\s*(\d{1,2})\s*月?\s*$")
_DIGITS_RE = re.compile(r"^\d+$")
_SUFFIX_RE = re.compile(r"(壮族|回族|维吾尔)?自治区$|特别行政区$|省$|市$")


@dataclass
class NormStep:
    """单个绑定参数的归一过程账目行。"""

    param: str
    raw: Any
    normalized: Any
    branch: str
    ok: bool
    code: str | None = None
    reason: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "param": self.param,
            "raw": self.raw,
            "normalized": self.normalized,
            "branch": self.branch,
            "ok": self.ok,
            "code": self.code,
            "reason": self.reason,
        }


@dataclass
class MonthCondition:
    mode: str | None = None  # "eq" | "range" | None（无月份条件）
    ym: int | None = None
    lo: int | None = None
    hi: int | None = None
    branch: str = MONTH_ABSENT
    branch_lo: str | None = None
    branch_hi: str | None = None

    def describe(self) -> str:
        if self.mode == "eq":
            return f"stat_month = {self.ym}"
        if self.mode == "range":
            return f"stat_month BETWEEN {self.lo} AND {self.hi}"
        return "无月份条件"


@dataclass
class NormalizedQuery:
    """一次查询模板绑定参数的归一结果。"""

    raw_params: dict[str, Any]
    province_code: str | None = None
    province_branch: str = PROVINCE_ABSENT
    month: MonthCondition = field(default_factory=MonthCondition)
    age_band: str | None = None
    age_branch: str = AGE_ABSENT
    steps: list[NormStep] = field(default_factory=list)
    fallback_code: str | None = None
    fallback_reasons: list[str] = field(default_factory=list)

    @property
    def needs_fallback(self) -> bool:
        return self.fallback_code is not None

    def normalized_snapshot(self) -> dict[str, Any]:
        return {
            "province_code": self.province_code,
            "province_branch": self.province_branch,
            "month": {
                "mode": self.month.mode,
                "ym": self.month.ym,
                "lo": self.month.lo,
                "hi": self.month.hi,
                "branch": self.month.branch,
                "branch_lo": self.month.branch_lo,
                "branch_hi": self.month.branch_hi,
            },
            "age_band": self.age_band,
            "age_branch": self.age_branch,
            "fallback_code": self.fallback_code,
            "fallback_reasons": self.fallback_reasons,
        }


def _valid_ym(year: int, month: int) -> bool:
    return 1900 <= year <= 2200 and 1 <= month <= 12


def normalize_month(raw: Any, default_year: int) -> NormStep:
    """把任意月份写法归一为整数 YYYYMM。无法归一返回 ok=False。"""
    param = "month"
    if raw is None:
        return NormStep(param, raw, None, MONTH_ABSENT, True)
    if isinstance(raw, bool):
        return NormStep(
            param, raw, None, MONTH_INVALID, False,
            BUSINESS_CODE_PARAM, "布尔值不能作为月份参数",
        )

    # 整数口径：1..12 视为“月份”，补配置中的默认年；其余按 YYYYMM 解析。
    if isinstance(raw, int):
        value = raw
        if 1 <= value <= 12:
            ym = default_year * 100 + value
            return NormStep(param, raw, ym, MONTH_BARE_INT, True)
        year, month = divmod(value, 100)
        if _valid_ym(year, month):
            return NormStep(param, raw, value, MONTH_YYYYMM_INT, True)
        return NormStep(
            param, raw, None, MONTH_INVALID, False, BUSINESS_CODE_PARAM,
            f"整数月份 {raw} 不是合法 YYYYMM（解析为 {year} 年 {month} 月）或月份越界",
        )

    if isinstance(raw, float):
        if raw.is_integer():
            return normalize_month(int(raw), default_year)
        return NormStep(
            param, raw, None, MONTH_INVALID, False, BUSINESS_CODE_PARAM,
            f"浮点月份 {raw} 无法折算为整数年月",
        )

    if isinstance(raw, str):
        text = raw.strip()
        if not text:
            return NormStep(
                param, raw, None, MONTH_INVALID, False, BUSINESS_CODE_PARAM,
                "月份字符串为空",
            )
        match = _SEPARATED_MONTH_RE.match(text)
        if match:
            year = int(match.group(1))
            separator = match.group(2)
            month = int(match.group(3))
            branch = {
                "-": MONTH_DASH_STRING,
                "/": MONTH_SLASH_STRING,
                ".": MONTH_DOT_STRING,
                "年": MONTH_CN_STRING,
            }[separator]
            if not _valid_ym(year, month):
                return NormStep(
                    param, raw, None, MONTH_INVALID, False, BUSINESS_CODE_PARAM,
                    f"分隔式月份 {text} 的年/月越界（{year} 年 {month} 月）",
                )
            return NormStep(param, raw, year * 100 + month, branch, True)

        if _DIGITS_RE.match(text):
            digits = text
            if len(digits) <= 2:
                month = int(digits)
                if 1 <= month <= 12:
                    return NormStep(
                        param, raw, default_year * 100 + month,
                        MONTH_BARE_STRING, True,
                    )
                return NormStep(
                    param, raw, None, MONTH_INVALID, False, BUSINESS_CODE_PARAM,
                    f"裸月份 {text} 不在 1..12 范围内",
                )
            if len(digits) == 6:
                ym = int(digits)
                year, month = divmod(ym, 100)
                if _valid_ym(year, month):
                    return NormStep(param, raw, ym, MONTH_YYYYMM_DIGITS, True)
                return NormStep(
                    param, raw, None, MONTH_INVALID, False, BUSINESS_CODE_PARAM,
                    f"纯数字月份 {text} 的月份非法（{year} 年 {month} 月）",
                )
            return NormStep(
                param, raw, None, MONTH_INVALID, False, BUSINESS_CODE_PARAM,
                f"纯数字月份 {text} 长度既非 1-2 也非 6，无法识别为年月",
            )

        return NormStep(
            param, raw, None, MONTH_INVALID, False, BUSINESS_CODE_PARAM,
            f"无法识别的月份写法 {raw!r}（支持 2023-07、2023/07、2023年7月、202307、7 等）",
        )

    return NormStep(
        param, raw, None, MONTH_INVALID, False, BUSINESS_CODE_PARAM,
        f"不支持的月份参数类型 {type(raw).__name__}",
    )


class ProvinceDictionary:
    """省份名称/编码到两位编码的查找表（即分区描述表的省份口径）。"""

    def __init__(self, provinces: list[ProvinceSpec]):
        self.by_code: dict[str, ProvinceSpec] = {p.code: p for p in provinces}
        self.by_full_name: dict[str, str] = {p.name: p.code for p in provinces}
        self.by_short_name: dict[str, str] = {p.short: p.code for p in provinces}
        self.by_alias: dict[str, str] = {}
        for spec in provinces:
            base = _SUFFIX_RE.sub("", spec.name).strip()
            self.by_alias[base] = spec.code
            self.by_alias[spec.short] = spec.code

    def normalize(self, raw: Any) -> NormStep:
        param = "province"
        if raw is None:
            return NormStep(param, raw, None, PROVINCE_ABSENT, True)
        if isinstance(raw, bool):
            return NormStep(
                param, raw, None, PROVINCE_UNKNOWN, False, BUSINESS_CODE_PROVINCE,
                "布尔值不能作为省份参数",
            )
        if isinstance(raw, int):
            code = f"{raw:02d}" if raw < 100 else str(raw)
            spec = self.by_code.get(code) or self.by_code.get(str(raw))
            if spec is not None:
                return NormStep(param, raw, spec.code, PROVINCE_CODE_INT, True)
            return NormStep(
                param, raw, None, PROVINCE_UNKNOWN, False, BUSINESS_CODE_PROVINCE,
                f"省份编码 {raw} 不在分区描述表中（已知编码：{sorted(self.by_code)}）",
            )
        if isinstance(raw, str):
            text = raw.strip()
            if not text:
                return NormStep(
                    param, raw, None, PROVINCE_UNKNOWN, False, BUSINESS_CODE_PROVINCE,
                    "省份字符串为空",
                )
            if _DIGITS_RE.match(text):
                code = text.zfill(2) if len(text) <= 2 else text
                spec = self.by_code.get(code)
                if spec is not None:
                    branch = PROVINCE_CODE_STRING if len(text) == 2 else PROVINCE_CODE_STRING
                    return NormStep(param, raw, spec.code, branch, True)
                return NormStep(
                    param, raw, None, PROVINCE_UNKNOWN, False, BUSINESS_CODE_PROVINCE,
                    f"省份两位编码 {text} 不在分区描述表中",
                )
            if text in self.by_full_name:
                return NormStep(param, raw, self.by_full_name[text], PROVINCE_FULL_NAME, True)
            if text in self.by_short_name:
                return NormStep(param, raw, self.by_short_name[text], PROVINCE_SHORT_NAME, True)
            base = _SUFFIX_RE.sub("", text).strip()
            if base in self.by_alias:
                return NormStep(param, raw, self.by_alias[base], PROVINCE_ALIAS, True)
            return NormStep(
                param, raw, None, PROVINCE_UNKNOWN, False, BUSINESS_CODE_PROVINCE,
                f"省份写法 {raw!r} 无法匹配全称/简称/两位编码，且不在分区描述表中",
            )
        return NormStep(
            param, raw, None, PROVINCE_UNKNOWN, False, BUSINESS_CODE_PROVINCE,
            f"不支持的省份参数类型 {type(raw).__name__}",
        )


def normalize_age_band(raw: Any, bands: list[AgeBandSpec]) -> NormStep:
    param = "age_band"
    if raw is None:
        return NormStep(param, raw, None, AGE_ABSENT, True)
    if isinstance(raw, str):
        text = raw.strip()
        for band in bands:
            if text == band.key:
                return NormStep(param, raw, band.key, AGE_KEY, True)
            if text == band.label or text == band.label.replace("岁", ""):
                return NormStep(param, raw, band.key, AGE_LABEL, True)
        return NormStep(
            param, raw, None, AGE_INVALID, False, BUSINESS_CODE_PARAM,
            f"年龄段 {raw!r} 不在标准口径 {[b.key for b in bands]} 中",
        )
    if isinstance(raw, int) and not isinstance(raw, bool):
        for band in bands:
            if band.min_age <= raw <= band.max_age:
                return NormStep(param, raw, band.key, AGE_KEY, True)
        return NormStep(
            param, raw, None, AGE_INVALID, False, BUSINESS_CODE_PARAM,
            f"年龄整数 {raw} 无法落入任何年龄段",
        )
    return NormStep(
        param, raw, None, AGE_INVALID, False, BUSINESS_CODE_PARAM,
        f"不支持的年龄段参数类型 {type(raw).__name__}",
    )


def normalize_query_params(raw_params: dict[str, Any], cfg: GeneratorConfig) -> NormalizedQuery:
    """归一整张查询模板的绑定参数，并汇总回退业务码与原因。"""
    result = NormalizedQuery(raw_params=dict(raw_params))
    dictionary = ProvinceDictionary(cfg.provinces)

    province_raw = raw_params.get("province")
    province_step = dictionary.normalize(province_raw)
    province_step.param = "province"
    result.steps.append(province_step)
    if province_step.ok:
        result.province_code = province_step.normalized
        result.province_branch = province_step.branch
    else:
        result.fallback_code = BUSINESS_CODE_PROVINCE
        result.fallback_reasons.append(province_step.reason or "省份归一失败")

    # 月份支持单值 month，或区间 month_start/month_end（也兼容 month_range=[a,b]）。
    month_range = raw_params.get("month_range")
    has_range_keys = "month_start" in raw_params or "month_end" in raw_params
    if month_range is not None:
        if isinstance(month_range, (list, tuple)) and len(month_range) == 2:
            lo_step = normalize_month(month_range[0], cfg.default_bare_month_year)
            hi_step = normalize_month(month_range[1], cfg.default_bare_month_year)
            lo_step.param = "month_range[0]"
            hi_step.param = "month_range[1]"
            result.steps.extend([lo_step, hi_step])
            _apply_month_range(result, lo_step, hi_step)
        else:
            bad = NormStep(
                "month_range", month_range, None, MONTH_INVALID, False,
                BUSINESS_CODE_PARAM, "month_range 必须是含两个端点的 [起, 止] 列表",
            )
            result.steps.append(bad)
            result.fallback_code = result.fallback_code or BUSINESS_CODE_PARAM
            result.fallback_reasons.append(bad.reason or "month_range 结构非法")
            result.month = MonthCondition(mode=None, branch=MONTH_INVALID)
    elif has_range_keys:
        lo_step = normalize_month(raw_params.get("month_start"), cfg.default_bare_month_year)
        hi_step = normalize_month(raw_params.get("month_end"), cfg.default_bare_month_year)
        lo_step.param = "month_start"
        hi_step.param = "month_end"
        result.steps.extend([lo_step, hi_step])
        _apply_month_range(result, lo_step, hi_step)
    else:
        month_step = normalize_month(raw_params.get("month"), cfg.default_bare_month_year)
        month_step.param = "month"
        result.steps.append(month_step)
        if month_step.ok:
            result.month = MonthCondition(
                mode="eq" if month_step.normalized is not None else None,
                ym=month_step.normalized,
                branch=month_step.branch,
            )
        else:
            result.month = MonthCondition(mode=None, branch=MONTH_INVALID)
            result.fallback_code = result.fallback_code or BUSINESS_CODE_PARAM
            result.fallback_reasons.append(month_step.reason or "月份归一失败")

    age_step = normalize_age_band(raw_params.get("age_band"), cfg.age_bands)
    age_step.param = "age_band"
    result.steps.append(age_step)
    if age_step.ok:
        result.age_band = age_step.normalized
        result.age_branch = age_step.branch
    else:
        result.fallback_code = result.fallback_code or BUSINESS_CODE_PARAM
        result.fallback_reasons.append(age_step.reason or "年龄段归一失败")

    return result


def _apply_month_range(result: NormalizedQuery, lo_step: NormStep, hi_step: NormStep) -> None:
    if lo_step.ok and hi_step.ok and lo_step.normalized is not None and hi_step.normalized is not None:
        lo, hi = int(lo_step.normalized), int(hi_step.normalized)
        if lo > hi:
            result.month = MonthCondition(mode=None, branch=MONTH_INVALID)
            result.fallback_code = result.fallback_code or BUSINESS_CODE_PARAM
            result.fallback_reasons.append(f"月份区间起点 {lo} 大于终点 {hi}，区间为空")
            return
        result.month = MonthCondition(
            mode="range", lo=lo, hi=hi,
            branch=f"{lo_step.branch}+{hi_step.branch}",
            branch_lo=lo_step.branch, branch_hi=hi_step.branch,
        )
    else:
        result.month = MonthCondition(mode=None, branch=MONTH_INVALID)
        for step in (lo_step, hi_step):
            if not step.ok:
                result.fallback_code = result.fallback_code or BUSINESS_CODE_PARAM
                result.fallback_reasons.append(f"{step.param}：{step.reason or '月份端点归一失败'}")
