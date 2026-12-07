"""Layer-aware cleaning, robust normalisation and equal-frequency binning."""

from __future__ import annotations

import numpy as np
import pandas as pd

from .config import PipelineConfig
from .generator import MEASUREMENT_COLS


def _robust_z(values: np.ndarray, threshold: float):
    """Return robust z-scores using median/MAD, with documented fallbacks."""

    valid = values[~np.isnan(values)]
    median = float(np.median(valid))
    mad = float(np.median(np.abs(valid - median)))
    if mad > 0.0:
        scale = 1.4826 * mad
        scale_basis = "1.4826*MAD"
    else:
        std = float(np.std(valid))
        scale = std if std > 0.0 else 1.0
        scale_basis = "std" if std > 0.0 else "unit"
    with np.errstate(invalid="ignore"):
        robust_z = (values - median) / scale
    return robust_z, median, scale, scale_basis


def reject_outliers(
    frame: pd.DataFrame, config: PipelineConfig
) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Reject extreme readings per layer via a robust z-score rule."""

    cleaned = frame.copy()
    records = []
    for layer, layer_frame in frame.groupby("layer", sort=True):
        for column in MEASUREMENT_COLS:
            values = layer_frame[column].to_numpy(dtype=float)
            robust_z, median, scale, basis = _robust_z(
                values, config.robust_z_threshold
            )
            for pos, (row_index, _) in enumerate(layer_frame.iterrows()):
                value = values[pos]
                if np.isnan(value):
                    continue
                z_value = robust_z[pos]
                if abs(z_value) > config.robust_z_threshold:
                    records.append(
                        {
                            "sample_id": frame.at[row_index, "sample_id"],
                            "layer_name": frame.at[row_index, "layer_name"],
                            "depth_m": frame.at[row_index, "depth_m"],
                            "measurement": column,
                            "rejected_value": round(float(value), 6),
                            "layer_median": round(median, 6),
                            "robust_scale": round(scale, 6),
                            "scale_basis": basis,
                            "robust_z": round(float(z_value), 6),
                            "criterion": (
                                f"|robust_z|={abs(z_value):.4f}>"
                                f"{config.robust_z_threshold} within layer"
                            ),
                        }
                    )
                    cleaned.at[row_index, column] = np.nan
    rejected = pd.DataFrame(records)
    if not rejected.empty:
        rejected = rejected.sort_values(
            ["sample_id", "measurement"], kind="mergesort"
        ).reset_index(drop=True)
    return cleaned, rejected


def _equal_frequency_edges(values: np.ndarray, n_bins: int) -> np.ndarray:
    quantiles = np.linspace(0.0, 1.0, n_bins + 1)
    edges = np.quantile(values, quantiles, method="linear")
    edges[0] = -np.inf
    edges[-1] = np.inf
    return edges


def preprocess(
    frame: pd.DataFrame, config: PipelineConfig
) -> dict[str, pd.DataFrame]:
    """Clean, impute, robustly scale and equal-frequency bin measurements."""

    cleaned, rejected = reject_outliers(frame, config)
    work = cleaned.copy()

    # Median imputation. A global median avoids creating a layer-wide constant
    # plateau (a per-layer median shared by every missing cell would collapse
    # equal-frequency quantile edges onto ties and erase class information);
    # the per-layer robust scaling below still provides the layer-aware audit
    # view required by the protocol.
    global_medians = work[MEASUREMENT_COLS].median(skipna=True)
    for column in MEASUREMENT_COLS:
        work[column] = work[column].fillna(global_medians[column])

    # Robust per-layer normalisation: median centring with IQR scale.
    scaled_names = []
    for column in MEASUREMENT_COLS:
        scaled_name = f"{column}_scaled"
        scaled_names.append(scaled_name)
        med = work.groupby("layer")[column].transform("median")
        q75 = work.groupby("layer")[column].transform(lambda s: s.quantile(0.75))
        q25 = work.groupby("layer")[column].transform(lambda s: s.quantile(0.25))
        iqr = q75 - q25
        std = work.groupby("layer")[column].transform("std")
        scale = iqr.where(iqr > 0.0, std.where(std > 0.0, 1.0))
        work[scaled_name] = (work[column] - med) / scale

    # Equal-frequency (quantile) binning on the imputed, original measurement
    # scale. Binning is rank-based and therefore keeps the global class ordering
    # intact, while layer robust scaling is retained above as an audit view
    # rather than being used to erase cross-layer class mean differences.
    bin_edges_rows = []
    for column in MEASUREMENT_COLS:
        edges = _equal_frequency_edges(
            work[column].to_numpy(dtype=float), config.n_bins
        )
        interior = edges[1:-1]
        codes = np.digitize(work[column].to_numpy(dtype=float), interior)
        work[f"{column}_bin"] = codes.astype(int)
        for edge_index, edge in enumerate(edges):
            bin_edges_rows.append(
                {
                    "measurement": column,
                    "edge_index": edge_index,
                    "edge_value": (
                        "(-inf)"
                        if np.isneginf(edge)
                        else "(+inf)"
                        if np.isposinf(edge)
                        else round(float(edge), 6)
                    ),
                }
            )

    depth_alignment = work[
        [
            "sample_id",
            "layer",
            "layer_name",
            "depth_m",
            "class_label",
            "morphology_anomaly",
        ]
    ].sort_values("sample_id").reset_index(drop=True)

    bin_columns = [f"{column}_bin" for column in MEASUREMENT_COLS]
    encoded = work[
        ["sample_id", "layer_name", "depth_m", "class_label", "morphology_anomaly"]
        + bin_columns
    ].sort_values("sample_id").reset_index(drop=True)

    work = work.sort_values("sample_id").reset_index(drop=True)
    return {
        "work": work,
        "rejected": rejected,
        "depth_alignment": depth_alignment,
        "encoded": encoded,
        "bin_edges": pd.DataFrame(bin_edges_rows),
        "bin_columns": bin_columns,
        "scaled_names": scaled_names,
        "global_medians": global_medians,
    }
