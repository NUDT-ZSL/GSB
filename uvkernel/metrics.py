"""Quality metrics against the analytic generator truth.

* average endpoint error (AEPE) per flow pair and over the whole sequence;
* per-frame three-class layer agreement plus confusion/recall diagnostics;
* over-threshold frame list driven by the parameter dictionary thresholds
  (AEPE above ``aepe_max`` or agreement below ``layer_agreement_min``).
"""

from __future__ import annotations

from typing import Any

import numpy as np

LAYER_NAMES = ["background", "particle", "diver"]


def flow_endpoint_error(flow_est: np.ndarray,
                        flow_true: np.ndarray) -> np.ndarray:
    est = flow_est.astype(np.float64)
    true = flow_true.astype(np.float64)
    return np.sqrt(((est - true) ** 2).sum(axis=-1))


def evaluate_quality(flow_est: np.ndarray, flow_true: np.ndarray,
                     labels_est: np.ndarray, labels_true: np.ndarray,
                     thresholds: dict[str, Any],
                     layer_infos: list[dict[str, Any]] | None = None
                     ) -> dict[str, Any]:
    aepe_max = float(thresholds.get("aepe_max", 1.6))
    agree_min = float(thresholds.get("layer_agreement_min", 0.92))

    epe = flow_endpoint_error(flow_est, flow_true)  # (T-1,H,W)
    pair_aepe = epe.reshape(epe.shape[0], -1).mean(axis=1)

    n_frames = labels_true.shape[0]
    per_frame: list[dict[str, Any]] = []
    over_threshold: list[dict[str, Any]] = []
    agree_values = []
    for t in range(n_frames):
        agreement = float((labels_est[t] == labels_true[t]).mean())
        agree_values.append(agreement)
        aepe_t = float(pair_aepe[t]) if t < len(pair_aepe) else None
        reasons = []
        if aepe_t is not None and aepe_t > aepe_max:
            reasons.append(f"aepe {aepe_t:.3f} > {aepe_max:g}")
        if agreement < agree_min:
            reasons.append(f"agreement {agreement:.4f} < {agree_min:g}")
        entry = {
            "frame": int(t),
            "aepe": round(aepe_t, 4) if aepe_t is not None else None,
            "layer_agreement": round(agreement, 4),
            "layer_ratios_est": (layer_infos[t]["ratios"]
                                 if layer_infos and t < len(layer_infos)
                                 else None),
            "over_threshold": bool(reasons),
            "reasons": reasons,
        }
        per_frame.append(entry)
        if reasons:
            over_threshold.append({
                "frame": int(t),
                "aepe": entry["aepe"],
                "layer_agreement": entry["layer_agreement"],
                "reasons": reasons,
            })

    # Aggregate confusion over all frames (vectorized).
    cm = np.zeros((3, 3), dtype=np.int64)
    for t in range(n_frames):
        pair_index = labels_true[t].astype(np.int64) * 3 + labels_est[t].astype(np.int64)
        counts = np.bincount(pair_index.ravel(), minlength=9)
        cm += counts.reshape(3, 3)
    per_class = {}
    for cid, name in enumerate(LAYER_NAMES):
        recall = float(cm[cid, cid] / max(cm[cid].sum(), 1))
        precision = float(cm[cid, cid] / max(cm[:, cid].sum(), 1))
        per_class[name] = {
            "recall": round(recall, 4),
            "precision": round(precision, 4),
            "true_pixels": int(cm[cid].sum()),
            "est_pixels": int(cm[:, cid].sum()),
        }

    mean_aepe = float(pair_aepe.mean())
    mean_agreement = float(np.mean(agree_values))
    report = {
        "schema": "uvkernel/quality_report/v1",
        "thresholds": {
            "aepe_max": aepe_max,
            "layer_agreement_min": agree_min,
        },
        "summary": {
            "num_frames": int(n_frames),
            "num_flow_pairs": int(len(pair_aepe)),
            "mean_aepe": round(mean_aepe, 4),
            "median_aepe": round(float(np.median(pair_aepe)), 4),
            "max_frame_aepe": round(float(pair_aepe.max()), 4),
            "max_frame_aepe_frame": int(pair_aepe.argmax()),
            "mean_layer_agreement": round(mean_agreement, 4),
            "min_layer_agreement": round(float(min(agree_values)), 4),
            "min_layer_agreement_frame": int(int(np.argmin(agree_values))),
            "over_threshold_count": int(len(over_threshold)),
        },
        "per_class_layer_metrics": per_class,
        "confusion_matrix_rows_true_cols_est": cm.tolist(),
        "per_frame": per_frame,
        "over_threshold_frames": over_threshold,
    }
    return report


def write_over_threshold_csv(path: str, report: dict[str, Any]) -> None:
    import csv
    with open(path, "w", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(["frame", "aepe", "layer_agreement", "reasons"])
        for item in report["over_threshold_frames"]:
            writer.writerow([item["frame"], item["aepe"],
                             item["layer_agreement"],
                             "; ".join(item["reasons"])])


def write_per_frame_metrics_csv(path: str, report: dict[str, Any]) -> None:
    import csv
    with open(path, "w", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(["frame", "aepe", "layer_agreement",
                         "over_threshold", "reasons"])
        for entry in report["per_frame"]:
            writer.writerow([entry["frame"], entry["aepe"],
                             entry["layer_agreement"],
                             int(entry["over_threshold"]),
                             "; ".join(entry["reasons"])])
