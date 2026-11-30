"""Deterministic de-duplication and time-window boundary conventions.

Rules (fixed and traceable):
  * An event is uniquely identified by ``event_id``. Exact duplicate rows
    (re-emitted by the collector) are collapsed to the first occurrence.
  * The early observation window of a topic is ``[t0, t0 + W]`` (both ends
    inclusive, ``t0`` = first non-duplicated event timestamp), so boundary
    events landing exactly at ``t0 + W`` are retained.
  * Time bins use half-open intervals ``[t0 + k*w, t0 + (k+1)*w)`` via
    ``floor((t - t0) / w)``; an event exactly at the window end is assigned
    explicitly to the last bin during feature construction.
"""

from __future__ import annotations

import pandas as pd

from . import config as C


def dedup_events(events: pd.DataFrame) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Drop exact duplicate event rows, keeping the first occurrence.

    Returns the de-duplicated frame and a per-topic duplicate count report.
    """
    before = len(events)
    deduped = events.drop_duplicates(subset=["event_id"], keep="first")
    deduped = deduped.sort_values(
        ["topic_id", "ts_hour", "event_id"], kind="mergesort"
    ).reset_index(drop=True)
    removed = before - len(deduped)

    counts = events.groupby("topic_id").size().rename("raw_rows")
    unique_counts = deduped.groupby("topic_id").size().rename("unique_events")
    report = (
        pd.concat([counts, unique_counts], axis=1)
        .fillna(0)
        .astype(int)
        .reset_index()
    )
    report["duplicates_removed"] = report["raw_rows"] - report["unique_events"]
    report.attrs["total_removed"] = int(removed)
    return deduped, report


def topic_origins(events: pd.DataFrame) -> pd.Series:
    """First observed timestamp t0 per topic (after de-duplication)."""
    return events.groupby("topic_id")["ts_hour"].min().rename("t0")


def filter_early_window(
    events: pd.DataFrame, window_hours: float = C.EARLY_WINDOW_HOURS
) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Keep events inside ``[t0, t0 + window_hours]`` per topic.

    Returns the filtered frame and a report of events outside the window.
    """
    origins = topic_origins(events)
    merged = events.merge(origins, on="topic_id", how="left", validate="many_to_one")
    upper = merged["t0"] + window_hours
    inside = (merged["ts_hour"] >= merged["t0"]) & (merged["ts_hour"] <= upper)
    kept = merged.loc[inside, events.columns].reset_index(drop=True)
    outside_report = (
        merged.loc[~inside]
        .groupby("topic_id")
        .size()
        .rename("events_outside_window")
        .reset_index()
    )
    return kept, outside_report


def time_bin_index(
    timestamps: pd.Series, t0: float, width: float, window_hours: float
) -> pd.Series:
    """Deterministic bin index; the window-end point maps to the last bin."""
    rel = timestamps - t0
    idx = np_floor_div(rel, width)
    last_bin = int(round(window_hours / width)) - 1
    return idx.clip(upper=last_bin)


def np_floor_div(values: pd.Series, width: float) -> pd.Series:
    import numpy as np

    return pd.Series(np.floor(values.to_numpy() / width), index=values.index, dtype="int64")
