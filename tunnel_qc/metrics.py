"""Multi-scale local quality metrics over the panorama."""

from __future__ import annotations

from typing import Any, Iterable

import numpy as np

from .config import CLASS_IDS, CLASS_NAMES, METRIC_SCALES, SCALE_WEIGHTS
from .imageops import gradient_magnitude, highfreq_energy


def psnr(a: np.ndarray, b: np.ndarray, cap_db: float = 60.0) -> float:
    a = np.asarray(a, dtype=np.float64)
    b = np.asarray(b, dtype=np.float64)
    mse = float(np.mean((a - b) ** 2))
    if mse <= 0.0:
        return float(cap_db)
    value = 10.0 * np.log10((255.0 ** 2) / mse)
    return float(min(cap_db, value))


def patch_ssim(a: np.ndarray, b: np.ndarray, c1: float = 0.01,
               c2: float = 0.03) -> float:
    """Structural similarity of one window.

    The window is treated as one local region: mean, variance and covariance
    are measured over the whole patch.  This keeps the per-window number easy
    to audit against an independent implementation.
    """
    a = np.asarray(a, dtype=np.float64).ravel()
    b = np.asarray(b, dtype=np.float64).ravel()
    if a.size == 0 or b.size == 0:
        return 0.0
    mu_a = float(a.mean())
    mu_b = float(b.mean())
    var_a = float(a.var())
    var_b = float(b.var())
    cov = float(np.mean((a - mu_a) * (b - mu_b)))
    num = (2.0 * mu_a * mu_b + c1) * (2.0 * cov + c2)
    den = (mu_a * mu_a + mu_b * mu_b + c1) * (var_a + var_b + c2)
    return float(num / den) if den else 0.0


def window_positions(length: int, window: int, stride: int) -> list[int]:
    if length <= window:
        return [0]
    last = length - window
    positions = list(range(0, last + 1, stride))
    if positions[-1] != last:
        positions.append(last)
    return positions


def _scale_cfg(cfg: dict[str, Any]) -> list[dict[str, Any]]:
    scales = cfg.get("metric_scales")
    if scales:
        return scales
    return list(METRIC_SCALES)


def _classify_window(features: dict[str, float], cfg: dict[str, Any]) -> tuple[str, float, dict[str, float]]:
    c = cfg["classification"]
    mean_delta = features["mean_delta"]
    grad_res = features["structural_residual"]
    hf_ratio = features["hf_ratio"]
    ssim = features["ssim"]

    scores = {"clear": 0.0, "blur": 0.0, "misalignment": 0.0, "brightness": 0.0}
    gates = {"blur": False, "misalignment": False, "brightness": False}

    if abs(mean_delta) >= float(c["brightness_min_luma"]):
        gates["brightness"] = True
        span = max(1e-9, float(c["brightness_full_scale"]) - float(c["brightness_min_luma"]))
        scores["brightness"] = float(np.clip(
            (abs(mean_delta) - float(c["brightness_min_luma"])) / span, 0.0, 1.0
        ))

    hf_margin = float(c["blur_max_hf_ratio"]) - hf_ratio
    if hf_margin >= float(c["blur_min_drop"]):
        gates["blur"] = True
        scores["blur"] = float(np.clip(
            hf_margin / max(1e-9, float(c["blur_max_hf_ratio"]) - 0.35), 0.0, 1.0
        ))

    # A shifted frame keeps its high-frequency content but misregisters edges;
    # a blurry frame loses high-frequency energy.  Requiring the HF ratio near
    # one keeps the two signatures from being conflated.
    if grad_res >= float(c["misalign_min_grad_residual"]) and hf_ratio >= 0.80 \
            and abs(mean_delta) < float(c["brightness_min_luma"]):
        gates["misalignment"] = True
        span = max(1e-9, float(c["misalign_full_scale"]) - float(c["misalign_min_grad_residual"]))
        grad_score = np.clip(
            (grad_res - float(c["misalign_min_grad_residual"])) / span, 0.0, 1.0
        )
        ssim_drop = max(0.0, 1.0 - ssim - float(c["misalign_min_ssim_drop"]))
        ssim_score = np.clip(ssim_drop / 0.15, 0.0, 1.0)
        scores["misalignment"] = float(max(grad_score, ssim_score))

    best_class = "clear"
    best_score = 0.0
    for cls in ("misalignment", "brightness", "blur"):
        if gates[cls] and scores[cls] > best_score:
            best_class = cls
            best_score = scores[cls]
    min_conf = float(c["min_window_confidence"])
    if best_score < min_conf:
        best_class = "clear"
        best_score = 0.0
    scores["clear"] = max(0.0, 1.0 - best_score)
    return best_class, float(best_score), scores


def _features(pano: np.ndarray, ref: np.ndarray, cfg: dict[str, Any]) -> dict[str, float]:
    m = cfg["metrics"]
    cap = float(m["psnr_cap_db"])
    c1 = float(m["ssim_c1"])
    c2 = float(m["ssim_c2"])
    a = np.asarray(pano, dtype=np.float64)
    b = np.asarray(ref, dtype=np.float64)
    diff = a - b
    grad_a = gradient_magnitude(a)
    grad_b = gradient_magnitude(b)
    hf_a = highfreq_energy(a)
    hf_b = highfreq_energy(b)
    hf_ratio = float(np.sqrt((hf_a + 1e-12) / (hf_b + 1e-12)))
    feats = {
        "psnr": psnr(a, b, cap),
        "ssim": patch_ssim(a, b, c1, c2),
        "mae": float(np.mean(np.abs(diff))),
        "mean_delta": float(np.mean(diff)),
        "structural_residual": float(np.mean(np.abs(grad_a - grad_b))),
        "gradient_energy_pano": float(np.mean(grad_a)),
        "gradient_energy_ref": float(np.mean(grad_b)),
        "hf_ratio": hf_ratio,
        "contrast_ref": float(np.std(b)),
    }
    cls, conf, scores = _classify_window(feats, cfg)
    # A clear window gets quality 1; a defect window is coloured by severity.
    quality = 1.0 if cls == "clear" else float(np.clip(1.0 - conf, 0.0, 1.0))
    feats.update({
        "class": cls,
        "class_confidence": conf,
        "quality": quality,
        "brightness_score": scores["brightness"],
        "misalignment_score": scores["misalignment"],
        "blur_score": scores["blur"],
    })
    return feats


def compute_window_table(pano: np.ndarray, ref: np.ndarray,
                         cfg: dict[str, Any]) -> list[dict[str, Any]]:
    """Return one metric row per sliding window at every configured scale."""
    height, width = pano.shape
    rows: list[dict[str, Any]] = []
    scales = _scale_cfg(cfg)
    for scale in scales:
        w = int(scale["window"])
        stride = int(scale["stride"])
        name = str(scale["name"])
        for y0 in window_positions(height, w, stride):
            for x0 in window_positions(width, w, stride):
                feats = _features(pano[y0:y0 + w, x0:x0 + w],
                                  ref[y0:y0 + w, x0:x0 + w], cfg)
                rows.append({
                    "scale": name,
                    "window_px": w,
                    "x0": x0,
                    "y0": y0,
                    "x1": x0 + w,
                    "y1": y0 + w,
                    **{k: feats[k] for k in (
                        "psnr", "ssim", "mae", "mean_delta", "structural_residual",
                        "gradient_energy_pano", "gradient_energy_ref", "hf_ratio",
                        "class", "class_confidence", "quality", "brightness_score",
                        "misalignment_score", "blur_score")},
                })
    return rows


def aggregate_heatmaps(rows: Iterable[dict[str, Any]], shape: tuple[int, int],
                       cfg: dict[str, Any]) -> dict[str, Any]:
    """Aggregate window metrics into per-scale and combined pixel maps."""
    height, width = shape
    scales = _scale_cfg(cfg)
    scale_maps: dict[str, dict[str, np.ndarray]] = {}
    for scale in scales:
        name = str(scale["name"])
        scale_maps[name] = {
            "quality_sum": np.zeros((height, width), dtype=np.float64),
            "quality_n": np.zeros((height, width), dtype=np.float64),
            "ssim_sum": np.zeros((height, width), dtype=np.float64),
            "psnr_sum": np.zeros((height, width), dtype=np.float64),
        }
    vote_sum = {
        name: np.zeros((height, width), dtype=np.float64)
        for name in CLASS_IDS
    }
    total_weights = np.zeros((height, width), dtype=np.float64)
    for row in rows:
        name = row["scale"]
        if name not in scale_maps:
            continue
        w = int(row["window_px"])
        x0, x1 = int(row["x0"]), int(row["x1"])
        y0, y1 = int(row["y0"]), int(row["y1"])
        maps = scale_maps[name]
        maps["quality_sum"][y0:y1, x0:x1] += float(row["quality"])
        maps["ssim_sum"][y0:y1, x0:x1] += float(row["ssim"])
        maps["psnr_sum"][y0:y1, x0:x1] += float(row["psnr"])
        maps["quality_n"][y0:y1, x0:x1] += 1.0

        scale_weight = float(SCALE_WEIGHTS.get(name, 1.0))
        cls = str(row["class"])
        if cls not in vote_sum:
            cls = "clear"
        conf = float(row["class_confidence"])
        vote = scale_weight * (float(cfg["classification"]["vote_confidence_floor"])
                               + (conf if cls != "clear" else max(0.15, 1.0 - conf)))
        vote_sum[cls][y0:y1, x0:x1] += vote
        total_weights[y0:y1, x0:x1] += scale_weight

    per_scale: dict[str, np.ndarray] = {}
    per_scale_ssim: dict[str, np.ndarray] = {}
    for name, maps in scale_maps.items():
        n = np.maximum(1.0, maps["quality_n"])
        per_scale[name] = maps["quality_sum"] / n
        per_scale_ssim[name] = maps["ssim_sum"] / n

    # Combined quality: weighted average of per-scale maps.
    qsum = np.zeros((height, width), dtype=np.float64)
    qweight = np.zeros((height, width), dtype=np.float64)
    for name, qmap in per_scale.items():
        weight = float(SCALE_WEIGHTS.get(name, 1.0))
        qsum += weight * qmap
        qweight += weight
    combined_quality = qsum / np.maximum(qweight, 1e-12)

    labels = np.zeros((height, width), dtype=np.uint8)
    best_vote = vote_sum["clear"].copy()
    for cls in ("misalignment", "brightness", "blur"):
        mask = vote_sum[cls] > best_vote
        labels[mask] = CLASS_IDS[cls]
        best_vote[mask] = vote_sum[cls][mask]
    return {
        "per_scale_quality": per_scale,
        "per_scale_ssim": per_scale_ssim,
        "combined_quality": combined_quality,
        "class_vote_sum": {CLASS_NAMES[i]: vote_sum[CLASS_NAMES[i]] for i in range(1, 4)},
        "labels": labels,
        "total_weights": total_weights,
    }
