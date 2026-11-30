"""Feature contribution ranking via two independent lenses."""

from __future__ import annotations

import numpy as np
import pandas as pd
from sklearn.inspection import permutation_importance


def split_gain_importance(model, feature_cols: list[str]) -> pd.DataFrame:
    """Tree split-gain importance (sklearn's normalized impurity decrease)."""
    gains = getattr(model, "feature_importances_", None)
    if gains is None:
        raise ValueError("Model does not expose feature_importances_")
    total = float(np.sum(gains))
    frame = pd.DataFrame(
        {
            "feature": feature_cols,
            "split_gain_importance": gains,
            "split_gain_share": gains / total if total > 0 else 0.0,
        }
    )
    return frame.sort_values(
        "split_gain_importance", ascending=False, kind="mergesort"
    ).reset_index(drop=True)


def permutation_importance_table(
    model,
    X: pd.DataFrame,
    y: pd.Series,
    seed: int,
    repeats: int,
) -> pd.DataFrame:
    """Holdout permutation importance (mean RMSE increase across repeats)."""
    result = permutation_importance(
        model,
        X,
        y,
        n_repeats=repeats,
        random_state=seed,
        scoring="neg_root_mean_squared_error",
    )
    # neg RMSE: importance = baseline_score - permuted_score, so positive values
    # represent an RMSE increase when the column is shuffled.
    frame = pd.DataFrame(
        {
            "feature": X.columns,
            "perm_importance_mean": result.importances_mean,
            "perm_importance_sd": result.importances_std,
        }
    )
    return frame.sort_values(
        "perm_importance_mean", ascending=False, kind="mergesort"
    ).reset_index(drop=True)


def combined_importance(
    model,
    X_holdout: pd.DataFrame,
    y_holdout: pd.Series,
    seed: int,
    repeats: int,
) -> pd.DataFrame:
    perm = permutation_importance_table(model, X_holdout, y_holdout, seed, repeats)
    gain = split_gain_importance(model, list(X_holdout.columns))
    combined = perm.merge(gain, on="feature", how="outer", validate="one_to_one")
    combined["is_cross_feature"] = combined["feature"].str.contains("__x__")
    combined["perm_rank"] = combined["perm_importance_mean"].rank(
        ascending=False, method="min"
    ).astype(int)
    combined["split_gain_rank"] = combined["split_gain_importance"].rank(
        ascending=False, method="min"
    ).astype(int)
    return combined.sort_values(
        "perm_importance_mean", ascending=False, kind="mergesort"
    ).reset_index(drop=True)
