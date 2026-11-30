"""Topic-level early-window feature builder.

All features are aggregated per topic over the de-duplicated events inside the
early window. Numeric missingness is filled with training-set medians and a
traceable ``*_was_missing`` indicator / fill report is emitted. Cold-start
accounts (``is_cold == 1``) are kept, and their prevalence is encoded
explicitly rather than silently imputed.
"""

from __future__ import annotations

import numpy as np
import pandas as pd

from . import config as C
from .dedup import time_bin_index

MISSING_SENTINEL = -1

NUMERIC_FILL_COLS = ("followers", "prior_posts")

# Final feature columns produced by the builder (order is part of the contract).
BASE_NUMERIC_FEATURES = [
    "event_count",
    "unique_accounts",
    "account_reuse_ratio",
    "missing_followers_ratio",
    "cold_event_ratio",
    "decay_weighted_heat",
    "follower_mean",
    "follower_median",
    "follower_q25",
    "follower_q75",
    "follower_max",
    "log_follower_mean",
    "log_follower_q90",
    "prior_posts_mean",
    "prior_posts_median",
    "link_rate",
    "hashtag_rate",
    "retweet_share",
    "quote_share",
    "dangling_edge_ratio",
    "graph_depth_mean",
    "graph_depth_max",
    "max_1h_spike",
    "last_bin_share",
    "first_hour_share",
]

CATEGORICAL_FEATURES = ["platform_mode", "content_mode"]


class FeatureBuilder:
    """Fit fill statistics on the training batch and transform any batch."""

    def __init__(self) -> None:
        self.fill_values: dict[str, float] = {}
        self.feature_order: list[str] = []

    def fit(self, events: pd.DataFrame) -> "FeatureBuilder":
        for col in NUMERIC_FILL_COLS:
            valid = events.loc[events[col] != MISSING_SENTINEL, col]
            self.fill_values[col] = float(valid.median())
        return self

    def _fill_missing(self, events: pd.DataFrame) -> tuple[pd.DataFrame, dict]:
        events = events.copy()
        report: dict[str, int] = {}
        for col in NUMERIC_FILL_COLS:
            mask = events[col] == MISSING_SENTINEL
            report[col] = int(mask.sum())
            events.loc[mask, col] = self.fill_values[col]
        return events, report

    def transform(
        self,
        events: pd.DataFrame,
        edges: pd.DataFrame,
        dedup_report: pd.DataFrame,
    ) -> tuple[pd.DataFrame, pd.DataFrame]:
        missing_markers = events.assign(
            _follower_missing=(events["followers"] == MISSING_SENTINEL).astype(int),
            _posts_missing=(events["prior_posts"] == MISSING_SENTINEL).astype(int),
        )[["event_id", "_follower_missing", "_posts_missing"]]
        filled, fill_report = self._fill_missing(events)
        filled = filled.merge(missing_markers, on="event_id", how="left", validate="one_to_one")
        t0_map = filled.groupby("topic_id")["ts_hour"].min()

        depth_map, graph_stats = self._graph_depths(filled, edges)

        rows: list[dict] = []
        fill_rows: list[dict] = []
        for topic_id, grp in filled.groupby("topic_id", sort=True):
            t0 = float(t0_map.loc[topic_id])
            row = self._topic_features(topic_id, grp, t0, depth_map, graph_stats)
            rows.append(row)
            n_missing_followers = int(grp["_follower_missing"].sum())
            fill_rows.append(
                {
                    "topic_id": topic_id,
                    "followers_filled_with_median": n_missing_followers,
                    "median_followers_fill": self.fill_values["followers"],
                    "median_prior_posts_fill": self.fill_values["prior_posts"],
                    "rule": "missing sentinel -1 replaced by training-batch median; "
                    "cold-start accounts retained and summarized via cold_event_ratio",
                }
            )

        features = pd.DataFrame(rows).sort_values("topic_id").reset_index(drop=True)
        fill_log = pd.DataFrame(fill_rows)
        # Merge deterministic de-dup counts for traceability.
        fill_log = fill_log.merge(
            dedup_report[["topic_id", "raw_rows", "unique_events", "duplicates_removed"]],
            on="topic_id",
            how="left",
            validate="one_to_one",
        )
        self.feature_order = list(features.columns)
        return features, fill_log

    # ------------------------------------------------------------------
    def _topic_features(
        self,
        topic_id: str,
        grp: pd.DataFrame,
        t0: float,
        depth_map: dict[str, int],
        graph_stats: dict[str, dict],
    ) -> dict:
        n = len(grp)
        followers = grp["followers"].to_numpy(dtype=float)
        prior_posts = grp["prior_posts"].to_numpy(dtype=float)
        rel_ts = grp["ts_hour"].to_numpy(dtype=float) - t0

        # Time-window counts for every configured bin width.
        row: dict = {"topic_id": topic_id}
        for width in C.TIME_BIN_HOURS:
            bins = time_bin_index(grp["ts_hour"], t0, width, C.EARLY_WINDOW_HOURS)
            n_bins = int(round(C.EARLY_WINDOW_HOURS / width))
            counts = bins.value_counts()
            for k in range(n_bins):
                row[f"cnt_bin_{int(width)}h_{k:02d}"] = int(counts.get(k, 0))

        weights = np.exp(-C.DECAY_LAMBDA * rel_ts)
        row["event_count"] = n
        row["unique_accounts"] = int(grp["account_id"].nunique())
        row["account_reuse_ratio"] = n / max(row["unique_accounts"], 1)
        row["missing_followers_ratio"] = float(grp["_follower_missing"].mean())
        row["cold_event_ratio"] = float(grp["is_cold"].mean())
        row["decay_weighted_heat"] = float(weights.sum())

        row["follower_mean"] = float(followers.mean())
        row["follower_median"] = float(np.median(followers))
        row["follower_q25"] = float(np.quantile(followers, 0.25))
        row["follower_q75"] = float(np.quantile(followers, 0.75))
        row["follower_max"] = float(followers.max())
        log_f = np.log1p(followers)
        row["log_follower_mean"] = float(log_f.mean())
        row["log_follower_q90"] = float(np.quantile(log_f, 0.90))

        row["prior_posts_mean"] = float(prior_posts.mean())
        row["prior_posts_median"] = float(np.median(prior_posts))

        row["link_rate"] = float(grp["has_link"].mean())
        row["hashtag_rate"] = float(grp["has_hashtag"].mean())

        stats = graph_stats.get(topic_id, {})
        n_edges = stats.get("n_edges", 0)
        row["retweet_share"] = stats.get("retweet", 0) / max(n_edges, 1)
        row["quote_share"] = stats.get("quote", 0) / max(n_edges, 1)
        row["dangling_edge_ratio"] = stats.get("dangling", 0) / max(n_edges, 1)

        depths = np.array([depth_map.get(eid, 0) for eid in grp["event_id"]], dtype=float)
        row["graph_depth_mean"] = float(depths.mean())
        row["graph_depth_max"] = int(depths.max()) if n else 0

        row["max_1h_spike"] = float(_max_rolling_count(rel_ts, 1.0))
        bins_1h = time_bin_index(grp["ts_hour"], t0, 1.0, C.EARLY_WINDOW_HOURS)
        first_counts = bins_1h.value_counts()
        row["first_hour_share"] = first_counts.get(0, 0) / max(n, 1)
        bins_6h = time_bin_index(grp["ts_hour"], t0, 6.0, C.EARLY_WINDOW_HOURS)
        row["last_bin_share"] = (
            bins_6h.value_counts().get(int(C.EARLY_WINDOW_HOURS / 6.0) - 1, 0) / max(n, 1)
        )

        # Deterministic modal categorical values (first value wins ties).
        # Raw batch-specific values are aligned to the canonical vocabulary in
        # the encoding module; content shares are computed there as well.
        row["platform_mode"] = _modal(grp["platform"])
        row["content_mode"] = _modal(grp["content_type"])
        return row

    def _graph_depths(
        self, events: pd.DataFrame, edges: pd.DataFrame
    ) -> tuple[dict[str, int], dict[str, dict]]:
        parents: dict[str, list[str]] = {}
        stats: dict[str, dict] = {}
        valid_ids = set(events["event_id"])
        for rec in edges.itertuples(index=False):
            bucket = stats.setdefault(
                rec.topic_id, {"n_edges": 0, "retweet": 0, "quote": 0, "dangling": 0}
            )
            bucket["n_edges"] += 1
            bucket[rec.edge_kind] = bucket.get(rec.edge_kind, 0) + 1
            if rec.src_event_id not in valid_ids:
                bucket["dangling"] += 1
                continue
            parents.setdefault(rec.dst_event_id, []).append(rec.src_event_id)

        depth_cache: dict[str, int] = {}

        def depth(event_id: str, visiting: frozenset) -> int:
            if event_id in depth_cache:
                return depth_cache[event_id]
            ups = parents.get(event_id)
            if not ups:
                depth_cache[event_id] = 0
                return 0
            if event_id in visiting:  # defensive cycle guard
                return 0
            next_visiting = visiting | {event_id}
            value = 1 + max(depth(p, next_visiting) for p in ups)
            depth_cache[event_id] = value
            return value

        depth_map = {event_id: depth(event_id, frozenset()) for event_id in valid_ids}
        return depth_map, stats


def _modal(series: pd.Series) -> str:
    counts = series.value_counts()
    if counts.empty:
        return C.UNKNOWN_TOKEN
    return str(counts.index[0])


def _max_rolling_count(rel_ts: np.ndarray, width: float) -> int:
    """Largest number of events inside any sliding ``width``-hour window."""
    ordered = np.sort(rel_ts)
    left = 0
    best = 0
    for right in range(len(ordered)):
        while ordered[right] - ordered[left] > width:
            left += 1
        best = max(best, right - left + 1)
    return best
