from __future__ import annotations

import numpy as np
from PIL import Image


def clip01(value: float) -> float:
    return max(0.0, min(1.0, float(value)))


def build_appearance_descriptor(
    mask: np.ndarray,
    bright_contrast: np.ndarray,
    fluorescence_contrast: np.ndarray,
    circularity: float,
    area: int,
    mean_bright_contrast: float,
    mean_fluorescence_contrast: float,
    size: int = 12,
) -> np.ndarray:
    """Build a compact masked-crop appearance vector for recovery matching."""
    ys, xs = np.where(mask)
    if ys.size == 0:
        return np.zeros((2 * size * size + 4,), dtype=np.float32)
    y0 = max(0, int(ys.min()) - 2)
    y1 = min(mask.shape[0], int(ys.max()) + 3)
    x0 = max(0, int(xs.min()) - 2)
    x1 = min(mask.shape[1], int(xs.max()) + 3)

    def resize_map(contrast_map: np.ndarray) -> np.ndarray:
        crop = np.clip(contrast_map[y0:y1, x0:x1], 0.0, 1.0)
        image = Image.fromarray((crop * 255.0).astype(np.uint8), mode="L")
        resized = image.resize((size, size), Image.Resampling.BILINEAR)
        return np.asarray(resized, dtype=np.float32) / 255.0

    bright_vector = resize_map(bright_contrast).reshape(-1)
    fluor_vector = resize_map(fluorescence_contrast).reshape(-1)
    shape_vector = np.asarray(
        [
            circularity,
            min(area / 420.0, 1.5),
            min(mean_bright_contrast / 0.25, 1.5),
            min(mean_fluorescence_contrast / 0.80, 1.5),
        ],
        dtype=np.float32,
    )
    return np.concatenate([bright_vector, fluor_vector, shape_vector]).astype(np.float32)


def classify_cell(
    area: int,
    circularity: float,
    mean_bright_contrast: float,
    mean_fluorescence_contrast: float,
) -> tuple[str, dict[str, float], float]:
    """Rule-based class from area, fluorescence and circularity."""
    round_suspension = clip01((circularity - 0.58) / 0.14)
    nuclear_fluorescence = clip01((mean_fluorescence_contrast - 0.24) / 0.10)
    bright_darkness = clip01((mean_bright_contrast - 0.075) / 0.08)
    adherent_area = clip01((area - 130.0) / 220.0)
    suspension_area = clip01(1.0 - abs(area - 105.0) / 115.0)

    suspension_score = (
        0.52 * (1.0 - nuclear_fluorescence)
        + 0.24 * round_suspension
        + 0.14 * suspension_area
        + 0.10 * (1.0 - bright_darkness)
    )
    adherent_score = (
        0.52 * nuclear_fluorescence
        + 0.20 * (1.0 - round_suspension)
        + 0.14 * adherent_area
        + 0.14 * bright_darkness
    )

    is_suspension = (
        mean_fluorescence_contrast < 0.27
        and circularity >= 0.56
        and suspension_score >= adherent_score
    )
    label = "suspension" if is_suspension else "adherent"
    confidence = clip01(max(suspension_score, adherent_score) + 0.18)
    scores = {
        "round_suspension": round(round_suspension, 4),
        "nuclear_fluorescence": round(nuclear_fluorescence, 4),
        "bright_darkness": round(bright_darkness, 4),
        "adherent_area_score": round(adherent_area, 4),
        "suspension_area_score": round(suspension_area, 4),
        "suspension_score": round(suspension_score, 4),
        "adherent_score": round(adherent_score, 4),
        "classification_confidence": round(confidence, 4),
    }
    return label, scores, float(confidence)
