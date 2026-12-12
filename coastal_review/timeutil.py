"""Deterministic quarter parsing and ordering."""

from __future__ import annotations

import re
from typing import Any

import pandas as pd


_CN_QUARTER = {"一": 1, "二": 2, "三": 3, "四": 4, "1": 1, "2": 2, "3": 3, "4": 4}


def parse_quarter_order(value: Any, date_value: Any = None) -> int | None:
    """Return a monotonic integer key such as ``202401`` for 2024Q1.

    Plain 1..12 quarter indices are returned as-is.  Dates are converted to
    year*10+quarter when they carry year information.
    """
    if value is not None:
        if isinstance(value, (int, float)) and not pd.isna(value):
            number = int(value)
            if 1 <= number <= 12:
                return number
            if 190001 <= number <= 210012 and number % 100 in (1, 2, 3, 4):
                return number
        text = str(value).strip()
        if text:
            compact = re.sub(r"\s+", "", text)
            match = re.search(r"(20\d{2}|19\d{2})\s*[-_/年.]?\s*(?:q|Q|季度)?\s*([1-4一二三四])", compact)
            if match:
                year = int(match.group(1))
                quarter = _CN_QUARTER.get(match.group(2), int(match.group(2)) if match.group(2).isdigit() else None)
                if quarter:
                    return year * 10 + quarter
            match = re.search(r"第([1-4一二三四])季度", compact)
            if match:
                quarter = _CN_QUARTER[match.group(1)]
                year_match = re.search(r"(20\d{2}|19\d{2})", compact)
                if year_match:
                    return int(year_match.group(1)) * 10 + quarter
                return quarter
            if re.fullmatch(r"[1-9]|1[0-2]", compact):
                return int(compact)
            parsed_date = pd.to_datetime(text, errors="coerce")
            if not pd.isna(parsed_date):
                return int(parsed_date.year) * 10 + ((parsed_date.month - 1) // 3 + 1)
    if date_value is not None:
        parsed_date = pd.to_datetime(date_value, errors="coerce")
        if not pd.isna(parsed_date):
            return int(parsed_date.year) * 10 + ((parsed_date.month - 1) // 3 + 1)
    return None


def add_quarter_keys(df: pd.DataFrame) -> pd.DataFrame:
    df = df.copy()
    quarter_col = "quarter_index" if "quarter_index" in df.columns else (
        "quarter_label" if "quarter_label" in df.columns else None
    )
    date_col = "observation_date" if "observation_date" in df.columns else None
    if quarter_col is None and date_col is None:
        df["quarter_order"] = pd.Series([None] * len(df), dtype="Float64")
        df["quarter_key"] = ""
        return df
    orders = []
    keys = []
    for idx in range(len(df)):
        qval = df.iloc[idx][quarter_col] if quarter_col else None
        dval = df.iloc[idx][date_col] if date_col else None
        order = parse_quarter_order(qval, dval)
        orders.append(order)
        if order is None:
            keys.append("")
        elif order <= 12:
            keys.append(f"Q{order:02d}")
        else:
            keys.append(f"{order // 10}-Q{order % 10}")
    df["quarter_order"] = pd.array(orders, dtype="Int64")
    df["quarter_key"] = keys
    return df


def quarter_sort_values(series: pd.Series) -> pd.Series:
    return pd.to_numeric(series, errors="coerce")
