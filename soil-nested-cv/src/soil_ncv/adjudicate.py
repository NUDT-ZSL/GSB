"""Final adjudication from outer-fold means and dispersion.

Ranking keys: outer mean descending, then outer std ascending, then more
features and smaller k for fully deterministic ordering.

A combination is sent for manual review instead of being force-picked when:

* its outer std exceeds the configured dispersion threshold;
* its outer mean is within ``tie_tolerance`` of the best mean (a tie);
* every outer fold was penalized, so there is no valid score to trust.
"""

from __future__ import annotations

from .nested import combo_key


def _flag_entry(entry: dict, best_mean: float, config: dict) -> list[str]:
    reasons: list[str] = []
    all_penalized = all(entry["outer_penalized"])
    if all_penalized:
        reasons.append("all_outer_folds_penalized")
    if float(entry["outer_std"]) > float(config["dispersion_threshold"]):
        reasons.append(
            f"dispersion_exceeds_threshold:{entry['outer_std']:.6f}"
        )
    if abs(float(entry["outer_mean"]) - float(best_mean)) <= float(
        config["tie_tolerance"]
    ):
        reasons.append("mean_within_tie_tolerance")
    return reasons


def adjudicate(nested_result: dict, config: dict) -> dict:
    entries = nested_result["combo_table"]
    valid_entries = [
        entry for entry in entries if not all(entry["outer_penalized"])
    ]
    ranked = sorted(
        entries,
        key=lambda entry: (
            -float(entry["outer_mean"]),
            float(entry["outer_std"]),
            -len(entry["feature_set"]),
            int(entry["k"]),
            entry["combo_key"],
        ),
    )

    ranking = []
    for position, entry in enumerate(ranked, start=1):
        ranking.append(
            {
                "rank": position,
                "combo_key": entry["combo_key"],
                "feature_set": list(entry["feature_set"]),
                "k": int(entry["k"]),
                "outer_mean": float(entry["outer_mean"]),
                "outer_std": float(entry["outer_std"]),
                "outer_min": float(entry["outer_min"]),
                "outer_max": float(entry["outer_max"]),
                "fold_wins": int(entry["fold_wins"]),
                "any_penalized_fold": bool(any(entry["outer_penalized"])),
            }
        )

    if not valid_entries:
        return {
            "selected_combo_key": None,
            "selected_feature_set": None,
            "selected_k": None,
            "requires_manual_review": True,
            "review_reasons": ["no_combination_with_valid_outer_score"],
            "ranking": ranking,
            "decision_rule": (
                "All combinations were penalized on every outer fold; "
                "manual review is mandatory."
            ),
        }

    best_mean = max(float(entry["outer_mean"]) for entry in valid_entries)
    flagged: dict[str, list[str]] = {}
    for entry in entries:
        reasons = _flag_entry(entry, best_mean, config)
        if reasons:
            flagged[entry["combo_key"]] = reasons

    tied_keys = [
        entry["combo_key"]
        for entry in valid_entries
        if abs(float(entry["outer_mean"]) - best_mean)
        <= float(config["tie_tolerance"])
    ]
    top = ranked[0]
    top_reasons = flagged.get(top["combo_key"], [])
    requires_review = bool(top_reasons) or len(tied_keys) > 1

    review_reasons = sorted({reason for reasons in flagged.values() for reason in reasons})
    decision_rule = (
        "Select the highest outer mean with the smallest outer std; when "
        "means fall inside tie_tolerance or dispersion exceeds the "
        "threshold, keep the combination provisional and request manual "
        "review rather than force-picking."
    )

    return {
        "selected_combo_key": top["combo_key"],
        "selected_feature_set": list(top["feature_set"]),
        "selected_k": int(top["k"]),
        "selected_outer_mean": float(top["outer_mean"]),
        "selected_outer_std": float(top["outer_std"]),
        "requires_manual_review": bool(requires_review),
        "review_reasons": review_reasons,
        "tied_combo_keys": tied_keys,
        "ranking": ranking,
        "decision_rule": decision_rule,
        "dispersion_threshold": float(config["dispersion_threshold"]),
        "tie_tolerance": float(config["tie_tolerance"]),
    }


def expected_key(config: dict) -> str:
    """Helper used by tests to mirror deterministic combo-key construction."""
    feature_set = config["candidate_feature_sets"][0]
    return combo_key(feature_set, config["candidate_ks"][0])
