"""Category alignment and encoding across batches.

The training batch defines the canonical vocabulary. The holdout batch may use
different surface strings (aliases), unknown values, or unseen accounts. The
alignment map is built once on training data and applied unchanged to every
other batch, producing a traceable alignment report of every unmapped value.

Encoding choices:
  * platform / content-type: deterministic alignment + one-hot (low cardinality).
  * account_id: smoothed target encoding with K-fold out-of-fold estimates on
    the training set to prevent leakage; unseen / cold accounts fall back to
    the global mean and are flagged with a cold-start ratio feature.
"""

from __future__ import annotations

import numpy as np
import pandas as pd

from . import config as C


class CategoryAligner:
    """Align heterogeneous batch encodings to the training vocabulary."""

    def __init__(self) -> None:
        self.platform_map: dict[str, str] = {}
        self.content_map: dict[str, str] = {}

    def fit(self, events: pd.DataFrame) -> "CategoryAligner":
        # Canonical training values map to themselves; alias maps are added so
        # holdout surface strings resolve back to canonical values.
        self.platform_map = {p: p for p in C.PLATFORMS}
        self.platform_map.update({alias: p for p, alias in C.PLATFORM_ALIASES.items()})
        self.content_map = {ct: ct for ct in C.CONTENT_TYPES}
        self.content_map.update({alias: ct for ct, alias in C.CONTENT_ALIASES.items()})
        # Confirm observed training values are all known.
        unknown_p = set(events["platform"]) - set(self.platform_map)
        unknown_c = set(events["content_type"]) - set(self.content_map)
        if unknown_p or unknown_c:
            raise ValueError(
                f"Training batch contains unmapped categories: {unknown_p | unknown_c}"
            )
        return self

    def transform(
        self, events: pd.DataFrame
    ) -> tuple[pd.DataFrame, pd.DataFrame]:
        events = events.copy()
        raw_platform = events["platform"].astype(str)
        raw_content = events["content_type"].astype(str)
        events["platform"] = raw_platform.map(self.platform_map).fillna(C.UNKNOWN_TOKEN)
        events["content_type"] = raw_content.map(self.content_map).fillna(C.UNKNOWN_TOKEN)

        report = pd.concat(
            [
                pd.DataFrame(
                    {
                        "field": "platform",
                        "raw_value": raw_platform[events["platform"] == C.UNKNOWN_TOKEN],
                        "resolved": C.UNKNOWN_TOKEN,
                    }
                ),
                pd.DataFrame(
                    {
                        "field": "content_type",
                        "raw_value": raw_content[events["content_type"] == C.UNKNOWN_TOKEN],
                        "resolved": C.UNKNOWN_TOKEN,
                    }
                ),
            ],
            ignore_index=True,
        )
        report = (
            report.groupby(["field", "raw_value", "resolved"], as_index=False)
            .size()
            .rename(columns={"size": "event_count"})
            .sort_values(["field", "raw_value"], kind="mergesort")
        )
        return events, report


def add_content_shares(
    features: pd.DataFrame,
    aligned_events: pd.DataFrame,
    aligner: "CategoryAligner",
) -> pd.DataFrame:
    """Add canonical content-type shares and aligned modal categories."""
    features = features.copy()
    share_frames = []
    for topic_id, grp in aligned_events.groupby("topic_id", sort=True):
        n = len(grp)
        counts = grp["content_type"].value_counts()
        platform_counts = grp["platform"].value_counts()
        row = {"topic_id": topic_id}
        for ct in C.CONTENT_TYPES:
            row[f"content_{ct}_share"] = counts.get(ct, 0) / n
        row["content_unk_share"] = counts.get(C.UNKNOWN_TOKEN, 0) / n
        row["platform_unk_share"] = platform_counts.get(C.UNKNOWN_TOKEN, 0) / n
        share_frames.append(row)
    shares = pd.DataFrame(share_frames)
    features = features.merge(shares, on="topic_id", how="left", validate="one_to_one")

    features["platform_mode"] = (
        features["platform_mode"].map(aligner.platform_map).fillna(C.UNKNOWN_TOKEN)
    )
    features["content_mode"] = (
        features["content_mode"].map(aligner.content_map).fillna(C.UNKNOWN_TOKEN)
    )
    return features


def one_hot_categories(features: pd.DataFrame) -> tuple[pd.DataFrame, list[str]]:
    """Deterministic one-hot encoding with fixed column order."""
    out = features.copy()
    dummy_cols: list[str] = []
    platform_cats = list(C.PLATFORMS) + [C.UNKNOWN_TOKEN]
    content_cats = list(C.CONTENT_TYPES) + [C.UNKNOWN_TOKEN]
    for cat in platform_cats:
        col = f"platform_{cat}"
        out[col] = (out["platform_mode"] == cat).astype(int)
        dummy_cols.append(col)
    for cat in content_cats:
        col = f"content_{cat}_mode"
        out[col] = (out["content_mode"] == cat).astype(int)
        dummy_cols.append(col)
    out = out.drop(columns=["platform_mode", "content_mode"])
    return out, dummy_cols


class AccountTargetEncoder:
    """Smoothed target encoding of the dominant topic account.

    The per-topic account influence signal is the mean target encoding of the
    accounts participating in the topic, computed from training labels.
    """

    def __init__(self, alpha: float = C.TE_ALPHA, folds: int = C.TE_FOLDS) -> None:
        self.alpha = alpha
        self.folds = folds
        self.global_mean = 0.0
        self.account_te: dict[str, float] = {}

    def fit(self, events: pd.DataFrame, topics: pd.DataFrame) -> "AccountTargetEncoder":
        labeled = events.merge(
            topics[["topic_id", "true_heat"]], on="topic_id", how="inner", validate="many_to_one"
        )
        self.global_mean = float(topics["true_heat"].mean())
        agg = labeled.groupby("account_id")["true_heat"].agg(["sum", "count"])
        self.account_te = (
            ((agg["sum"] + self.alpha * self.global_mean) / (agg["count"] + self.alpha))
            .to_dict()
        )
        return self

    def _encode_account(self, account_id: str) -> float:
        return float(self.account_te.get(account_id, self.global_mean))

    def fit_transform_oof(
        self, events: pd.DataFrame, topics: pd.DataFrame
    ) -> pd.DataFrame:
        """Out-of-fold topic-level TE for the training set (leakage free)."""
        rng = np.random.default_rng(0)
        topic_ids = topics["topic_id"].to_numpy()
        folds = rng.integers(0, self.folds, size=len(topic_ids))
        fold_of = dict(zip(topic_ids, folds))
        labeled = events.merge(
            topics[["topic_id", "true_heat"]], on="topic_id", how="inner", validate="many_to_one"
        )
        global_mean = float(topics["true_heat"].mean())

        oof_rows: list[dict] = []
        for fold in range(self.folds):
            train_part = labeled[labeled["topic_id"].map(fold_of) != fold]
            hold_part = labeled[labeled["topic_id"].map(fold_of) == fold]
            agg = train_part.groupby("account_id")["true_heat"].agg(["sum", "count"])
            te = (
                (agg["sum"] + self.alpha * global_mean) / (agg["count"] + self.alpha)
            ).to_dict()
            for topic_id, grp in hold_part.groupby("topic_id", sort=True):
                encoded = grp["account_id"].map(te).fillna(global_mean)
                cold_ratio = float(grp["is_cold"].mean())
                oof_rows.append(
                    {
                        "topic_id": topic_id,
                        "account_te_mean": float(encoded.mean()),
                        "account_te_max": float(encoded.max()),
                        "account_unseen_ratio": float(
                            grp["account_id"].map(lambda a: a not in te).mean()
                        ),
                        "cold_account_ratio": cold_ratio,
                    }
                )
        return pd.DataFrame(oof_rows).sort_values("topic_id").reset_index(drop=True)

    def transform(self, events: pd.DataFrame) -> pd.DataFrame:
        rows = []
        for topic_id, grp in events.groupby("topic_id", sort=True):
            encoded = grp["account_id"].map(self._encode_account)
            unseen = grp["account_id"].map(lambda a: a not in self.account_te)
            rows.append(
                {
                    "topic_id": topic_id,
                    "account_te_mean": float(encoded.mean()),
                    "account_te_max": float(encoded.max()),
                    "account_unseen_ratio": float(unseen.mean()),
                    "cold_account_ratio": float(grp["is_cold"].mean()),
                }
            )
        return pd.DataFrame(rows)
