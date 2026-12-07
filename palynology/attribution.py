"""Per-sample error attribution from cross features, PCs and probability gaps."""

from __future__ import annotations

import numpy as np
import pandas as pd

from .features import CROSS_PAIRS
from .features import pair_name


def _class_modal_bins(encoded_train: pd.DataFrame, class_label: str) -> dict:
    subset = encoded_train[encoded_train["class_label"] == class_label]
    modal = {}
    for left, right in CROSS_PAIRS:
        modal[left] = _safe_modal_bin(subset[left], encoded_train[left])
        modal[right] = _safe_modal_bin(subset[right], encoded_train[right])
    return modal


def _safe_modal_bin(series: pd.Series, fallback: pd.Series) -> int:
    modes = series.mode().sort_values()
    if modes.empty:
        modes = fallback.mode().sort_values()
    return int(modes.iloc[0])


def attribute_misclassifications(
    result: dict,
    encoded: pd.DataFrame,
    cross_table: pd.DataFrame,
    selected_cols: list[str],
    scores_full: np.ndarray,
    component_names: list[str],
    train_index: np.ndarray,
    target_name: str,
    label_column: str,
) -> pd.DataFrame:
    """Build one audit row per validation error for either prediction target."""

    labels = result["labels"]
    val_index = result["val_index"]
    y_val = result["y_val"]
    pred_fused = result["pred_fused"]
    prob_lr = result["prob_lr"]
    prob_gbt = result["prob_gbt"]
    encoded_train = encoded.iloc[np.sort(train_index)]
    if target_name == "morphology_anomaly":
        modal_source = encoded_train.assign(class_label=encoded[label_column].astype(str))
    else:
        modal_source = encoded_train

    label_to_position = {label: pos for pos, label in enumerate(labels)}
    selected_pairs = {pair_name(*pair) for pair in CROSS_PAIRS}

    rows = []
    for local_pos, global_index in enumerate(val_index):
        true_label = y_val[local_pos]
        predicted_label = pred_fused[local_pos]
        if predicted_label == true_label:
            continue

        true_pos = label_to_position[true_label]
        pred_pos = label_to_position[predicted_label]
        lr_gap = float(prob_lr[local_pos, pred_pos] - prob_lr[local_pos, true_pos])
        gbt_gap = float(prob_gbt[local_pos, pred_pos] - prob_gbt[local_pos, true_pos])
        disagreement = float(
            np.max(np.abs(prob_lr[local_pos] - prob_gbt[local_pos]))
        )

        modal = _class_modal_bins(modal_source, str(true_label))
        pair_deviations = []
        active_pair_values = []
        for pair in CROSS_PAIRS:
            left, right = pair
            pair_label = pair_name(left, right)
            left_value = int(encoded.at[global_index, left])
            right_value = int(encoded.at[global_index, right])
            deviation = abs(left_value - modal[left]) + abs(right_value - modal[right])
            joint_code = (
                int(cross_table.at[global_index, pair_label])
                if pair_label in selected_pairs
                else left_value * (encoded[left].max() + 1) + right_value
            )
            pair_deviations.append((
                deviation, pair_label, left, right, left_value, right_value,
                modal[left], modal[right], joint_code,
            ))
            active_pair_values.append(
                f"{pair_label}=b{left_value}|b{right_value}|joint{joint_code}"
            )
        pair_deviations.sort(key=lambda item: (-item[0], item[1]))
        worst = pair_deviations[0]

        pc_values = scores_full[global_index, : len(component_names)]
        dominant_pc_pos = int(np.argmax(np.abs(pc_values)))
        pc_direction = "positive" if pc_values[dominant_pc_pos] >= 0 else "negative"

        if target_name == "morphology_anomaly":
            morphology_note = (
                "anomaly boundary error; fused score disagreed with the human "
                "morphological-anomaly label"
            )
        else:
            morphology_note = (
                f"largest bin deviation on {worst[1]}: observed bins "
                f"({worst[4]},{worst[5]}) vs {true_label} modal bins "
                f"({worst[6]},{worst[7]})"
            )

        row = {
            "target": target_name,
            "sample_id": encoded.at[global_index, "sample_id"],
            "depth_m": encoded.at[global_index, "depth_m"],
            "layer_name": encoded.at[global_index, "layer_name"],
            "true_label": true_label,
            "predicted_label": predicted_label,
            "deviating_pair": worst[1],
            "pair_bin_deviation": worst[0],
            "pair_values": "; ".join(active_pair_values),
            "dominant_score_component": component_names[dominant_pc_pos],
            "dominant_score_direction": pc_direction,
            "lr_probability_gap": round(lr_gap, 6),
            "gbt_probability_gap": round(gbt_gap, 6),
            "model_disagreement_l1": round(disagreement, 6),
            "morphology_explanation": morphology_note,
        }
        for pc_index, pc_name in enumerate(component_names):
            row[f"{pc_name}_score"] = round(float(pc_values[pc_index]), 6)
        rows.append(row)

    columns = [
        "target", "sample_id", "depth_m", "layer_name", "true_label",
        "predicted_label", "deviating_pair", "pair_bin_deviation", "pair_values",
        "dominant_score_component", "dominant_score_direction",
        "lr_probability_gap", "gbt_probability_gap",
        "model_disagreement_l1", "morphology_explanation",
    ] + [f"{pc}_score" for pc in component_names]
    if not rows:
        return pd.DataFrame(columns=columns)
    return pd.DataFrame(rows).sort_values(
        ["target", "depth_m", "sample_id"], kind="mergesort"
    ).reset_index(drop=True)[columns]
