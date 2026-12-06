from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any, Dict, List, Tuple

import cv2
import numpy as np


def load_json(path: str | Path) -> Dict[str, Any]:
    with Path(path).open("r", encoding="utf-8") as handle:
        return json.load(handle)


def save_json(path: str | Path, payload: Any) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as handle:
        json.dump(payload, handle, ensure_ascii=False, indent=2, allow_nan=False)


def frame_sort_key(frame_id: str) -> Tuple[int, str]:
    match = re.search(r"(\d+)$", frame_id)
    return (int(match.group(1)) if match else 0, frame_id)


def load_manifest(dataset_dir: str | Path) -> Tuple[Path, Dict[str, Any]]:
    root = Path(dataset_dir).resolve()
    manifest_path = root / "manifest.json"
    if not manifest_path.exists():
        raise FileNotFoundError(f"Missing dataset manifest: {manifest_path}")
    manifest = load_json(manifest_path)
    if "frames" not in manifest or not manifest["frames"]:
        raise ValueError("Manifest does not contain any frames")
    manifest["frames"] = sorted(manifest["frames"], key=lambda item: frame_sort_key(item["id"]))
    return root, manifest


def load_gray_image(path: str | Path) -> np.ndarray:
    """Load a grayscale image as float32 in [0, 1], preserving 16-bit samples."""
    path = Path(path)
    image = cv2.imread(str(path), cv2.IMREAD_UNCHANGED)
    if image is None:
        raise FileNotFoundError(f"Could not read image: {path}")
    if image.ndim == 3:
        image = cv2.cvtColor(image, cv2.COLOR_BGR2GRAY)
    if image.dtype == np.uint16:
        return image.astype(np.float32) / 65535.0
    if image.dtype == np.uint8:
        return image.astype(np.float32) / 255.0
    image = image.astype(np.float32)
    if np.nanmax(image) > 1.5:
        image /= 65535.0 if np.nanmax(image) > 255.0 else 255.0
    return np.clip(image, 0.0, 1.0)


def save_gray_image(path: str | Path, image: np.ndarray) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    image = np.clip(image, 0.0, 1.0)
    cv2.imwrite(str(path), np.round(image * 65535.0).astype(np.uint16))


def save_mask_image(path: str | Path, mask: np.ndarray) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    cv2.imwrite(str(path), (np.asarray(mask, dtype=bool).astype(np.uint8) * 255))


def save_visual_image(path: str | Path, image: np.ndarray) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    image = np.clip(image, 0.0, 1.0)
    cv2.imwrite(str(path), np.round(image * 255.0).astype(np.uint8))


def bbox_dict(x: int, y: int, w: int, h: int) -> Dict[str, int]:
    return {"x": int(x), "y": int(y), "width": int(w), "height": int(h)}


def bbox_from_mask(mask: np.ndarray) -> Dict[str, int] | None:
    mask = np.asarray(mask, dtype=bool)
    ys, xs = np.nonzero(mask)
    if xs.size == 0:
        return None
    x0, x1 = int(xs.min()), int(xs.max())
    y0, y1 = int(ys.min()), int(ys.max())
    return bbox_dict(x0, y0, x1 - x0 + 1, y1 - y0 + 1)


def finite_float(value: Any, default: float = 0.0) -> float:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return default
    return number if np.isfinite(number) else default


def matrix_to_list(matrix: np.ndarray | None) -> List[List[float]] | None:
    if matrix is None:
        return None
    return [[finite_float(v) for v in row] for row in np.asarray(matrix, dtype=np.float64)]
