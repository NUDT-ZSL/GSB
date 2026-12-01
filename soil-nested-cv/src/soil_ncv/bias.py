"""Quantify selection bias between nested and direct full-sample workflows."""

from __future__ import annotations


def compare_workflows(
    nested_result: dict,
    direct_result: dict,
    adjudicated: dict,
) -> dict:
    """Compare winners and quantify the direction and size of optimism."""
    table = {entry["combo_key"]: entry for entry in nested_result["combo_table"]}
    direct_records = {
        entry["combo_key"]: entry for entry in direct_result["records"]
    }

    direct_winner = direct_result["winner"]
    nested_winner_key = adjudicated["selected_combo_key"]

    direct_key = direct_winner["combo_key"]
    direct_outer = table[direct_key]
    direct_in_sample = float(direct_winner["internal_score"])
    direct_outer_mean = float(direct_outer["outer_mean"])
    direct_optimism = direct_in_sample - direct_outer_mean

    if nested_winner_key is not None:
        nested_outer = table[nested_winner_key]
        nested_in_sample = float(
            direct_records[nested_winner_key]["internal_score"]
        )
        nested_outer_mean = float(nested_outer["outer_mean"])
        nested_optimism = nested_in_sample - nested_outer_mean
    else:
        nested_in_sample = None
        nested_outer_mean = None
        nested_optimism = None

    same_combo = nested_winner_key == direct_key
    return {
        "direct_winner": {
            "combo_key": direct_key,
            "feature_set": direct_winner["feature_set"],
            "k": direct_winner["k"],
            "in_sample_score": direct_in_sample,
            "nested_outer_mean": direct_outer_mean,
            "nested_outer_std": float(direct_outer["outer_std"]),
            "optimism": direct_optimism,
        },
        "nested_winner": {
            "combo_key": nested_winner_key,
            "feature_set": adjudicated["selected_feature_set"],
            "k": adjudicated["selected_k"],
            "in_sample_score": nested_in_sample,
            "nested_outer_mean": nested_outer_mean,
            "optimism": nested_optimism,
        },
        "same_combination": bool(same_combo),
        "bias_direction": (
            "in_sample_optimism" if direct_optimism > 0 else "no_positive_optimism"
        ),
        "explanation": (
            "The direct workflow fits preprocessing and clustering on all "
            "points and then scores those same points, so its silhouette is "
            "an in-sample metric optimized by the selection itself. The "
            "nested score averages held-out folds whose points never entered "
            "standardization, feature selection or k comparisons. The two "
            "numbers use different sample sets and selection exposures, so "
            "their raw scores are not directly comparable; the gap measures "
            "in-sample optimism (selection bias), not a performance delta on "
            "identical data."
        ),
    }
