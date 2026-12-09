"""Input schema discovery and canonicalization.

The public input format is deliberately permissive.  A long table with one
record per sampled well is the primary format, but aggregate stratum rows and
separate reference sheets are also accepted.  All downstream code only sees the
canonical columns defined in :data:`CANONICAL_COLUMNS`.
"""

from __future__ import annotations

import math
import re
from collections import OrderedDict
from dataclasses import dataclass
from typing import Any, Iterable

import numpy as np
import pandas as pd


CANONICAL_COLUMNS = (
    "quarter",
    "stratum",
    "well_id",
    "population_size",
    "sampled",
    "full_inspection",
    "exceed",
    "metric",
    "threshold",
    "sample_count",
    "exceed_count",
    "reference_proportion",
    "reference_n",
    "true_change_quarter",
    "source_sheet",
    "source_row",
)


def normalize_name(value: Any) -> str:
    text = str(value).strip().lower()
    text = text.replace("（", "(").replace("）", ")")
    text = text.replace("％", "%")
    text = re.sub(r"[\s\-_./\\()\[\]{}:,;，。：；]+", "", text)
    return text


ALIASES: dict[str, tuple[str, ...]] = {
    "quarter": (
        "季度",
        "季度编号",
        "统计季度",
        "采样季度",
        "监测季度",
        "period",
        "quarter",
        "qtr",
        "quarterid",
        "season",
    ),
    "stratum": (
        "含水层",
        "含水层编号",
        "含水层名称",
        "分层",
        "层号",
        "地层",
        "aquifer",
        "aquifercode",
        "stratum",
        "stratacode",
        "layer",
        "hydrostratigraphicunit",
    ),
    "well_id": (
        "井号",
        "井编号",
        "监测井号",
        "监测井编号",
        "监测井",
        "样品编号",
        "wellid",
        "well",
        "monitoringwell",
        "sampleid",
    ),
    "population_size": (
        "层内井数",
        "层井数",
        "总井数",
        "井数",
        "监测井数",
        "总体井数",
        "populationsize",
        "population",
        "totalwells",
        "wellcount",
        "nh",
    ),
    "sampled": (
        "是否抽样",
        "抽样标记",
        "被抽取",
        "抽中",
        "样本标记",
        "sampled",
        "issampled",
        "insample",
        "sampleflag",
    ),
    "full_inspection": (
        "全检",
        "是否全检",
        "全检标记",
        "全检子集",
        "普查",
        "fullinspection",
        "isfullinspection",
        "audit",
        "isaudit",
        "census",
        "iscensus",
    ),
    "exceed": (
        "过标标记",
        "超标标记",
        "是否过标",
        "是否超标",
        "超标",
        "过标",
        "exceed",
        "isexceed",
        "exceedance",
        "overstandard",
        "isoverstandard",
    ),
    "metric": (
        "化验指标",
        "指标值",
        "化验值",
        "检测值",
        "监测值",
        "浓度",
        "分析结果",
        "measurement",
        "analytevalue",
        "value",
        "result",
        "concentration",
    ),
    "threshold": (
        "指标阈值",
        "标准限值",
        "限值",
        "阈值",
        "threshold",
        "limit",
        "standardlimit",
        "criteria",
    ),
    "sample_count": (
        "抽样井数",
        "被抽取井数",
        "样本数",
        "抽取井数",
        "samplecount",
        "samplen",
        "n",
    ),
    "exceed_count": (
        "过标井数",
        "超标井数",
        "过标数",
        "超标数",
        "exceedcount",
        "numberexceed",
        "successes",
    ),
    "reference_proportion": (
        "全检比例",
        "真实比例",
        "真实过标比例",
        "参考比例",
        "trueproportion",
        "referenceproportion",
        "ptrue",
        "truep",
    ),
    "reference_n": (
        "全检井数",
        "全检样本数",
        "参考井数",
        "referencen",
        "auditn",
        "censusn",
    ),
    "true_change_quarter": (
        "真实变更季度",
        "真实漂移季度",
        "变更季度",
        "真实变化季度",
        "truechangequarter",
        "truechange",
        "changequarter",
        "driftquarter",
    ),
    "sampled_wells": (
        "被抽取井清单",
        "抽取井清单",
        "抽样井清单",
        "sampledwells",
        "samplewells",
        "welllist",
    ),
}

NORMALIZED_ALIASES = {
    key: tuple(normalize_name(alias) for alias in aliases)
    for key, aliases in ALIASES.items()
}


TRUE_TOKENS = {
    "1",
    "true",
    "yes",
    "y",
    "是",
    "有",
    "抽中",
    "已抽",
    "全检",
    "超标",
    "过标",
    "over",
    "exceed",
    "exceeded",
    "fail",
}
FALSE_TOKENS = {
    "0",
    "false",
    "no",
    "n",
    "否",
    "无",
    "未抽",
    "未抽中",
    "未超标",
    "未过标",
    "合格",
    "ok",
    "pass",
    "normal",
}
NORMALIZED_TRUE_TOKENS = {normalize_name(token) for token in TRUE_TOKENS}
NORMALIZED_FALSE_TOKENS = {normalize_name(token) for token in FALSE_TOKENS}


def parse_bool_series(series: pd.Series) -> pd.Series:
    """Parse common Chinese/English boolean spellings; unknown -> NaN."""

    def one(value: Any) -> float:
        if value is None or (isinstance(value, float) and math.isnan(value)):
            return np.nan
        if isinstance(value, (bool, np.bool_)):
            return float(value)
        if isinstance(value, (int, np.integer)):
            return 1.0 if int(value) == 1 else 0.0 if int(value) == 0 else np.nan
        if isinstance(value, (float, np.floating)):
            if math.isnan(float(value)):
                return np.nan
            if float(value) == 1.0:
                return 1.0
            if float(value) == 0.0:
                return 0.0
            return np.nan
        text = normalize_name(value)
        if text in NORMALIZED_TRUE_TOKENS:
            return 1.0
        if text in NORMALIZED_FALSE_TOKENS:
            return 0.0
        return np.nan

    return series.map(one).astype("float64")


def parse_number_series(series: pd.Series) -> pd.Series:
    if series.dtype.kind in "ifu":
        return pd.to_numeric(series, errors="coerce").astype("float64")
    text = (
        series.astype("string")
        .str.replace(",", "", regex=False)
        .str.replace("，", "", regex=False)
        .str.replace("%", "", regex=False)
        .str.strip()
    )
    return pd.to_numeric(text, errors="coerce").astype("float64")


_QUARTER_RE = re.compile(
    r"(?P<year>(?:19|20)\d{2})\s*(?:年|-|/|\.|_)?\s*(?:q|qtr|季度|第)?\s*(?P<q>[1-4])\s*(?:季度)?",
    re.IGNORECASE,
)


def normalize_quarter(value: Any) -> str:
    if value is None or (isinstance(value, float) and math.isnan(value)):
        return ""
    if isinstance(value, (int, np.integer)):
        return str(int(value))
    if isinstance(value, (float, np.floating)):
        number = float(value)
        if math.isnan(number):
            return ""
        if number.is_integer():
            return str(int(number))
        return f"{number:g}"
    if isinstance(value, pd.Timestamp):
        return f"{value.year}Q{(value.month - 1) // 3 + 1}"
    if isinstance(value, (pd.Period,)):
        return f"{value.year}Q{value.quarter}"

    text = str(value).strip()
    match = _QUARTER_RE.search(text)
    if match:
        return f"{int(match.group('year'))}Q{int(match.group('q'))}"
    date = pd.to_datetime(text, errors="coerce")
    if not pd.isna(date):
        return f"{date.year}Q{(date.month - 1) // 3 + 1}"
    return text


def quarter_sort_key(value: str) -> tuple:
    text = str(value)
    match = re.fullmatch(r"((?:19|20)\d{2})Q([1-4])", text)
    if match:
        return (0, int(match.group(1)), int(match.group(2)))
    if re.fullmatch(r"-?\d+", text):
        return (1, int(text), 0)
    return (2, 0, text)


def _split_well_list(value: Any) -> list[str]:
    if value is None or (isinstance(value, float) and math.isnan(value)):
        return []
    if isinstance(value, (list, tuple, set)):
        return [str(item).strip() for item in value if str(item).strip()]
    text = str(value).strip()
    if not text:
        return []
    try:
        import json

        parsed = json.loads(text)
        if isinstance(parsed, list):
            return [str(item).strip() for item in parsed if str(item).strip()]
    except Exception:
        pass
    return [
        item.strip()
        for item in re.split(r"[\s,;|，；、]+", text)
        if item.strip()
    ]


def _alias_contains(header: str, alias: str) -> bool:
    if not alias:
        return False
    if header == alias:
        return True
    # Short English aliases such as "n" must match exactly to avoid chaos.
    if len(alias) <= 2 and alias.isascii():
        return False
    return alias in header


def resolve_columns(
    frame: pd.DataFrame, extra_aliases: dict[str, Iterable[str]] | None = None
) -> dict[str, str]:
    """Map canonical roles to original column names using exact-first aliases."""

    normalized = {column: normalize_name(column) for column in frame.columns}
    aliases = dict(NORMALIZED_ALIASES)
    if extra_aliases:
        for key, values in extra_aliases.items():
            aliases[key] = tuple(normalize_name(value) for value in values)

    resolved: dict[str, str] = {}
    used: set[str] = set()

    # Exact matches are reserved globally before any fuzzy contains matching.
    # This prevents a broad alias such as "井数" from stealing "过标井数".
    for role, role_aliases in aliases.items():
        candidates: list[tuple[int, str]] = []
        for column, header in normalized.items():
            if column in used:
                continue
            for priority, alias in enumerate(role_aliases):
                if header == alias:
                    candidates.append((priority, column))
        if candidates:
            candidates.sort()
            chosen = candidates[0][1]
            resolved[role] = chosen
            used.add(chosen)

    for role, role_aliases in aliases.items():
        if role in resolved:
            continue
        candidates = []
        for column, header in normalized.items():
            if column in used:
                continue
            for priority, alias in enumerate(role_aliases):
                if alias and _alias_contains(header, alias):
                    candidates.append((len(alias), -priority, column))
        if candidates:
            candidates.sort(reverse=True)
            chosen = candidates[0][2]
            resolved[role] = chosen
            used.add(chosen)
    return resolved


def _metadata_value(
    frame: pd.DataFrame, column: str | None, group_key: tuple[str, str]
) -> Any:
    if not column:
        return None
    subset = frame[
        (frame["quarter"] == group_key[0]) & (frame["stratum"] == group_key[1])
    ][column]
    subset = subset.dropna()
    if subset.empty:
        return None
    return subset.iloc[0]


def canonicalize_frame(
    frame: pd.DataFrame,
    *,
    source_sheet: str,
    forced_full_inspection: bool = False,
    extra_aliases: dict[str, Iterable[str]] | None = None,
) -> pd.DataFrame:
    """Return a canonical long frame for one workbook sheet."""

    if frame.empty:
        return pd.DataFrame(columns=CANONICAL_COLUMNS)

    columns = resolve_columns(frame, extra_aliases=extra_aliases)
    if "stratum" not in columns or "quarter" not in columns:
        raise ValueError(
            f"sheet {source_sheet!r} lacks a quarter or aquifer column; "
            f"resolved columns={columns}"
        )

    working = frame.copy()
    source_row = np.arange(len(working), dtype=np.int64)

    quarter = working[columns["quarter"]].map(normalize_quarter).astype("string")
    stratum = working[columns["stratum"]].astype("string").str.strip()
    if "well_id" in columns:
        well_id = working[columns["well_id"]].astype("string").str.strip()
    else:
        well_id = pd.Series(
            [f"row-{int(row):08d}" for row in source_row], dtype="string"
        )

    population_size = pd.Series(np.nan, index=working.index, dtype="float64")
    if "population_size" in columns:
        population_size = parse_number_series(working[columns["population_size"]])

    sampled = pd.Series(np.nan, index=working.index, dtype="float64")
    if "sampled" in columns:
        sampled = parse_bool_series(working[columns["sampled"]])

    if "sampled_wells" in columns:
        lists = working[columns["sampled_wells"]].map(_split_well_list)
        sampled_from_list = pd.Series(
            [1.0 if str(well).strip() in set(items) else 0.0 for well, items in zip(well_id, lists)],
            index=working.index,
            dtype="float64",
        )
        sampled = sampled.fillna(sampled_from_list)
        if "sample_count" not in columns:
            # A list attached to a summary row is enough to infer n if no per-well id exists.
            sample_count_from_list = lists.map(lambda items: float(len(items)) if items else np.nan)
        else:
            sample_count_from_list = pd.Series(np.nan, index=working.index)
    else:
        sample_count_from_list = pd.Series(np.nan, index=working.index)

    full_inspection = pd.Series(
        1.0 if forced_full_inspection else np.nan,
        index=working.index,
        dtype="float64",
    )
    if "full_inspection" in columns:
        parsed_full = parse_bool_series(working[columns["full_inspection"]])
        full_inspection = parsed_full.fillna(full_inspection)

    exceed = pd.Series(np.nan, index=working.index, dtype="float64")
    if "exceed" in columns:
        exceed = parse_bool_series(working[columns["exceed"]])

    metric = pd.Series(np.nan, index=working.index, dtype="float64")
    if "metric" in columns:
        metric = parse_number_series(working[columns["metric"]])

    threshold = pd.Series(np.nan, index=working.index, dtype="float64")
    if "threshold" in columns:
        threshold = parse_number_series(working[columns["threshold"]])
    if exceed.isna().any() and metric.notna().any() and threshold.notna().any():
        inferred = (metric > threshold).astype("float64")
        inferred[metric.isna() | threshold.isna()] = np.nan
        exceed = exceed.fillna(inferred)

    sample_count = sample_count_from_list.astype("float64")
    if "sample_count" in columns:
        sample_count = parse_number_series(working[columns["sample_count"]])
        sample_count = sample_count.where(sample_count.notna(), sample_count_from_list)

    exceed_count = pd.Series(np.nan, index=working.index, dtype="float64")
    if "exceed_count" in columns:
        exceed_count = parse_number_series(working[columns["exceed_count"]])

    reference_proportion = pd.Series(np.nan, index=working.index, dtype="float64")
    if "reference_proportion" in columns:
        reference_proportion = parse_number_series(
            working[columns["reference_proportion"]]
        )
        # Allow percentages entered as 4.0 for 4%.
        reference_proportion = reference_proportion.where(
            reference_proportion <= 1.0, reference_proportion / 100.0
        )

    reference_n = pd.Series(np.nan, index=working.index, dtype="float64")
    if "reference_n" in columns:
        reference_n = parse_number_series(working[columns["reference_n"]])

    true_change_quarter = pd.Series("", index=working.index, dtype="string")
    if "true_change_quarter" in columns:
        true_change_quarter = working[columns["true_change_quarter"]].map(normalize_quarter)

    # Default sampling: if no sampling marker is supplied, non-audit records are
    # treated as the sampled list.  This is the common per-well long format.
    sampled = sampled.where(sampled.notna(), (full_inspection != 1.0).astype("float64"))
    full_inspection = full_inspection.fillna(0.0)

    canonical = pd.DataFrame(
        {
            "quarter": quarter,
            "stratum": stratum,
            "well_id": well_id,
            "population_size": population_size,
            "sampled": sampled,
            "full_inspection": full_inspection,
            "exceed": exceed,
            "metric": metric,
            "threshold": threshold,
            "sample_count": sample_count,
            "exceed_count": exceed_count,
            "reference_proportion": reference_proportion,
            "reference_n": reference_n,
            "true_change_quarter": true_change_quarter,
            "source_sheet": source_sheet,
            "source_row": source_row,
        }
    )
    canonical = canonical[
        canonical["quarter"].ne("") & canonical["stratum"].ne("")
    ].reset_index(drop=True)
    canonical["sampled"] = canonical["sampled"].astype(bool)
    canonical["full_inspection"] = canonical["full_inspection"].astype(bool)
    return canonical


@dataclass(frozen=True)
class CanonicalLedger:
    records: pd.DataFrame
    quarter_order: list[str]
    target_quarter: str
    true_change_by_stratum: dict[str, str]


def deduplicate_well_records(frame: pd.DataFrame) -> pd.DataFrame:
    """Make one design/audit outcome row per strata-quarter-well."""

    if frame.empty:
        return frame.copy()

    working = frame.copy()
    working["sampled"] = working["sampled"].fillna(False).astype(bool)
    working["full_inspection"] = working["full_inspection"].fillna(False).astype(bool)
    keys = ["quarter", "stratum", "well_id", "sampled", "full_inspection"]
    if not working.duplicated(subset=keys).any():
        return working.reset_index(drop=True)

    working["_order"] = np.arange(len(working), dtype=np.int64)
    working = working.sort_values(keys + ["_order"], kind="stable")

    def first_known(series: pd.Series) -> Any:
        nonnull = series.dropna()
        return nonnull.iloc[0] if not nonnull.empty else np.nan

    grouped = (
        working.groupby(keys, sort=False, dropna=False)
        .agg(
            population_size=("population_size", "max"),
            exceed=("exceed", first_known),
            metric=("metric", first_known),
            threshold=("threshold", first_known),
            sample_count=("sample_count", first_known),
            exceed_count=("exceed_count", first_known),
            reference_proportion=("reference_proportion", first_known),
            reference_n=("reference_n", first_known),
            true_change_quarter=("true_change_quarter", first_known),
            source_sheet=("source_sheet", "first"),
            source_row=("source_row", "min"),
        )
        .reset_index()
    )
    return grouped.sort_values(["quarter", "stratum", "sampled", "full_inspection"], kind="stable").reset_index(drop=True)


def extract_true_changes(frame: pd.DataFrame) -> dict[str, str]:
    if frame.empty or "true_change_quarter" not in frame:
        return {}
    changes: dict[str, str] = {}
    for stratum, group in frame.groupby("stratum", sort=False):
        values = group["true_change_quarter"].dropna().astype("string")
        values = [value for value in values.tolist() if str(value).strip()]
        if values:
            changes[str(stratum)] = str(values[0])
    return changes

