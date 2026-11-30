"""Restricted, interpretable pairwise cross features.

Only pairs on an explicit whitelist are considered (no exhaustive polynomial
expansion), the total retained count is capped, and selection uses
cross-validated R^2 drop *on the training batch only*, so the holdout batch
never influences feature selection. Each generated column is the product of
two numeric columns, named ``left__x__right`` for direct interpretation.
"""

from __future__ import annotations

import pandas as pd
from sklearn.ensemble import GradientBoostingRegressor
from sklearn.model_selection import KFold
from sklearn.metrics import r2_score

from . import config as C


# Whitelist: each pair encodes a business hypothesis about an interaction.
CROSS_WHITELIST: list[tuple[str, str, str]] = [
    ("log_follower_mean", "link_rate", "high influence accounts carrying links"),
    ("log_follower_mean", "hashtag_rate", "high influence accounts using hashtags"),
    ("follower_max", "link_rate", "peak influencer x link propagation"),
    ("account_te_mean", "link_rate", "target-encoded influence x link rate"),
    ("account_te_mean", "hashtag_rate", "target-encoded influence x hashtag rate"),
    ("link_rate", "platform_P0", "link propagation on platform P0"),
    ("link_rate", "platform_P1", "link propagation on platform P1"),
    ("hashtag_rate", "platform_P0", "hashtag propagation on platform P0"),
    ("decay_weighted_heat", "retweet_share", "recency x retweet structure"),
    ("max_1h_spike", "link_rate", "burst spike x link density"),
    ("cold_account_ratio", "link_rate", "cold-start accounts x link density"),
    ("cold_account_ratio", "platform_P3", "cold-start concentration on platform P3"),
]


def cross_name(left: str, right: str) -> str:
    return f"{left}__x__{right}"


def add_cross_columns(
    frame: pd.DataFrame, pairs: list[tuple[str, str]]
) -> pd.DataFrame:
    out = frame.copy()
    for left, right in pairs:
        out[cross_name(left, right)] = out[left] * out[right]
    return out


def _cv_r2(X: pd.DataFrame, y: pd.Series, seed: int) -> float:
    kf = KFold(n_splits=C.CROSS_CV_FOLDS, shuffle=True, random_state=seed)
    preds = pd.Series(index=X.index, dtype=float)
    for train_idx, valid_idx in kf.split(X):
        model = GradientBoostingRegressor(
            n_estimators=120,
            learning_rate=0.05,
            max_depth=3,
            min_samples_leaf=8,
            subsample=0.85,
            random_state=seed,
        )
        model.fit(X.iloc[train_idx], y.iloc[train_idx])
        preds.iloc[valid_idx] = model.predict(X.iloc[valid_idx])
    return float(r2_score(y, preds))


def select_cross_features(
    base_frame: pd.DataFrame,
    y: pd.Series,
    base_feature_cols: list[str],
    seed: int,
) -> tuple[list[tuple[str, str]], pd.DataFrame]:
    """Select cross features by CV R^2 gain; return kept pairs and an audit table."""
    available = [
        (left, right, reason)
        for left, right, reason in CROSS_WHITELIST
        if left in base_frame.columns and right in base_frame.columns
    ]
    X_base = base_frame[base_feature_cols]
    baseline_r2 = _cv_r2(X_base, y, seed)

    audit_rows = []
    for left, right, reason in available:
        name = cross_name(left, right)
        X_aug = X_base.copy()
        X_aug[name] = base_frame[left] * base_frame[right]
        aug_r2 = _cv_r2(X_aug, y, seed)
        gain = aug_r2 - baseline_r2
        audit_rows.append(
            {
                "cross_feature": name,
                "left": left,
                "right": right,
                "business_hypothesis": reason,
                "cv_r2_baseline": baseline_r2,
                "cv_r2_with_cross": aug_r2,
                "cv_r2_gain": gain,
            }
        )

    audit = pd.DataFrame(audit_rows).sort_values(
        "cv_r2_gain", ascending=False, kind="mergesort"
    ).reset_index(drop=True)

    eligible = audit[audit["cv_r2_gain"] >= C.CROSS_MIN_GAIN_R2]
    kept = [
        (row.left, row.right)
        for row in eligible.head(C.MAX_CROSS_FEATURES).itertuples()
    ]

    kept_names = {cross_name(l, r) for l, r in kept}
    audit["decision"] = audit.apply(
        lambda row: "kept"
        if row["cross_feature"] in kept_names
        else (
            "rejected:cv_gain_below_threshold"
            if row["cv_r2_gain"] < C.CROSS_MIN_GAIN_R2
            else "rejected:total_cap"
        ),
        axis=1,
    )
    return kept, audit
