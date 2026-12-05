from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np

from .errors import MaskValidationError
from .io_utils import read_json

LAYER_KEYS = ("paper_layer", "fiber_layer", "ink_layer")
MASK_LABELS = (0, 1)
LEGACY_PNG_LABELS = (0, 255)


@dataclass
class SampleBundle:
    source: Path
    paper: np.ndarray
    fiber: np.ndarray
    ink: np.ndarray
    scan: np.ndarray
    stroke_masks: np.ndarray
    bleed_mask: np.ndarray
    bleed_contour: np.ndarray
    stroke_order: np.ndarray
    texture_truth: dict[str, float]
    ground_truth: dict[str, Any]
    manifest: dict[str, Any]

    @property
    def height(self) -> int:
        return int(self.scan.shape[0])

    @property
    def width(self) -> int:
        return int(self.scan.shape[1])

    @property
    def stroke_count(self) -> int:
        return int(self.stroke_masks.shape[0])


def _first_invalid_label(arr: np.ndarray, allowed: tuple[int, ...]) -> tuple[tuple[int, ...], int]:
    invalid = ~np.isin(arr, np.asarray(allowed, dtype=arr.dtype if np.issubdtype(arr.dtype, np.integer) else np.int64))
    coords = np.argwhere(invalid)
    if coords.size == 0:
        return (), -1
    first = tuple(int(v) for v in coords[0])
    return first, int(arr[first])


def validate_binary_mask(arr: np.ndarray, layer_name: str, *, stacked: bool = False) -> np.ndarray:
    if not isinstance(arr, np.ndarray):
        raise MaskValidationError(
            f"{layer_name} 不是 NumPy 掩码数组",
            {"layer": layer_name, "reason": "not_ndarray"},
        )
    if arr.ndim not in (2, 3) or (stacked and arr.ndim != 3) or (not stacked and arr.ndim != 2):
        raise MaskValidationError(
            f"{layer_name} 维度非法: {arr.shape}",
            {"layer": layer_name, "shape": list(arr.shape), "expected_ndim": 3 if stacked else 2},
        )

    unique_values = np.unique(arr)
    canonical_ok = bool(np.all(np.isin(unique_values, np.asarray(MASK_LABELS))))
    png_ok = bool(np.all(np.isin(unique_values, np.asarray(LEGACY_PNG_LABELS))))
    if not (canonical_ok or png_ok):
        coordinate, value = _first_invalid_label(arr, MASK_LABELS + LEGACY_PNG_LABELS)
        details: dict[str, Any] = {
            "layer": layer_name,
            "shape": list(arr.shape),
            "unique_values": [int(v) for v in unique_values[:20]],
            "allowed_labels": ["paper=0", "ink=1"] if canonical_ok else ["paper=0", "ink=1", "legacy_paper=0", "legacy_ink=255"],
            "coordinate": None,
            "value": value,
        }
        if coordinate:
            if stacked and len(coordinate) == 3:
                details["stroke_index"] = coordinate[0]
                details["row"] = coordinate[1]
                details["col"] = coordinate[2]
                details["x"] = coordinate[2]
                details["y"] = coordinate[1]
                details["coordinate"] = {"stroke_index": coordinate[0], "row": coordinate[1], "col": coordinate[2]}
            else:
                details["row"] = coordinate[0]
                details["col"] = coordinate[1]
                details["x"] = coordinate[1]
                details["y"] = coordinate[0]
                details["coordinate"] = {"row": coordinate[0], "col": coordinate[1]}
        raise MaskValidationError(
            f"{layer_name} 存在越界掩码标签 {value}，仅允许墨迹/纸张两类标签",
            details,
        )

    return (arr > 0).astype(np.uint8)


def _check_layer_shape(name: str, arr: np.ndarray, expected_shape: tuple[int, int]) -> None:
    if arr.ndim != 2:
        raise MaskValidationError(
            f"{name} 必须是二维整数灰度图像",
            {"layer": name, "actual_shape": list(arr.shape), "expected_shape": list(expected_shape)},
        )
    if arr.shape != expected_shape:
        raise MaskValidationError(
            f"{name} 尺寸 {arr.shape} 与扫描图尺寸 {expected_shape} 不一致",
            {
                "layer": name,
                "actual_shape": [int(arr.shape[0]), int(arr.shape[1])],
                "expected_shape": [int(expected_shape[0]), int(expected_shape[1])],
                "coordinate": None,
            },
        )
    if not np.issubdtype(arr.dtype, np.integer):
        raise MaskValidationError(
            f"{name} 必须是整数灰度图像，实际 dtype={arr.dtype}",
            {"layer": name, "dtype": str(arr.dtype)},
        )


def load_sample(source: str | Path) -> SampleBundle:
    source_path = Path(source).expanduser().resolve()
    if source_path.is_dir():
        bundle_path = source_path / "sample_bundle.npz"
        if not bundle_path.exists():
            candidates = sorted(source_path.glob("*.npz"))
            if len(candidates) == 1:
                bundle_path = candidates[0]
            else:
                raise MaskValidationError(
                    f"样本目录中找不到唯一 sample_bundle.npz: {source_path}",
                    {"layer": "sample_bundle", "directory": str(source_path)},
                )
        base_dir = source_path
    else:
        bundle_path = source_path
        base_dir = bundle_path.parent

    if not bundle_path.exists():
        raise MaskValidationError(
            f"样本包不存在: {bundle_path}",
            {"layer": "sample_bundle", "path": str(bundle_path)},
        )

    with np.load(bundle_path, allow_pickle=False) as archive:
        keys = set(archive.files)
        required = set(LAYER_KEYS) | {"scan", "stroke_masks", "bleed_boundary_mask", "stroke_order"}
        missing = sorted(required - keys)
        if missing:
            raise MaskValidationError(
                f"样本包缺少必需数组: {missing}",
                {"layer": "sample_bundle", "missing": missing, "path": str(bundle_path)},
            )

        scan = archive["scan"].copy()
        expected_shape = (int(scan.shape[0]), int(scan.shape[1]))
        for key in LAYER_KEYS:
            _check_layer_shape(key, archive[key], expected_shape)
        _check_layer_shape("scan", scan, expected_shape)

        paper = archive["paper_layer"].copy()
        fiber = archive["fiber_layer"].copy()
        ink = archive["ink_layer"].copy()
        stroke_masks = validate_binary_mask(archive["stroke_masks"], "stroke_masks", stacked=True)
        if stroke_masks.shape[1:] != expected_shape:
            raise MaskValidationError(
                "stroke_masks 空间尺寸与三层图像不一致",
                {
                    "layer": "stroke_masks",
                    "actual_shape": list(stroke_masks.shape),
                    "expected_shape": [len(stroke_masks), *expected_shape],
                    "coordinate": None,
                },
            )

        bleed_mask = validate_binary_mask(archive["bleed_boundary_mask"], "bleed_boundary_mask")
        if bleed_mask.shape != expected_shape:
            raise MaskValidationError(
                "bleed_boundary_mask 尺寸与三层图像不一致",
                {
                    "layer": "bleed_boundary_mask",
                    "actual_shape": list(bleed_mask.shape),
                    "expected_shape": list(expected_shape),
                    "coordinate": None,
                },
            )

        if "bleed_contour_mask" in keys:
            bleed_contour = validate_binary_mask(archive["bleed_contour_mask"], "bleed_contour_mask")
        else:
            bleed_contour = np.zeros(expected_shape, dtype=np.uint8)
        if bleed_contour.shape != expected_shape:
            raise MaskValidationError(
                "bleed_contour_mask 尺寸与三层图像不一致",
                {"layer": "bleed_contour_mask", "actual_shape": list(bleed_contour.shape)},
            )

        stroke_order = np.asarray(archive["stroke_order"], dtype=np.int64).reshape(-1).copy()
        if stroke_order.size != stroke_masks.shape[0]:
            raise MaskValidationError(
                "stroke_order 数量与逐笔画掩码数量不一致",
                {
                    "layer": "stroke_order",
                    "order_count": int(stroke_order.size),
                    "mask_count": int(stroke_masks.shape[0]),
                },
            )

        texture_truth = {
            "period_px": float(archive["texture_period_px"]) if "texture_period_px" in keys else None,
            "direction_deg": float(archive["texture_direction_deg"]) if "texture_direction_deg" in keys else None,
        }

    ground_truth: dict[str, Any] = {}
    truth_path = base_dir / "ground_truth.json"
    if truth_path.exists():
        ground_truth = read_json(truth_path)

    manifest: dict[str, Any] = {}
    manifest_path = base_dir / "sample_manifest.json"
    if manifest_path.exists():
        manifest = read_json(manifest_path)

    return SampleBundle(
        source=bundle_path,
        paper=paper,
        fiber=fiber,
        ink=ink,
        scan=scan,
        stroke_masks=stroke_masks,
        bleed_mask=bleed_mask,
        bleed_contour=bleed_contour,
        stroke_order=stroke_order,
        texture_truth=texture_truth,
        ground_truth=ground_truth,
        manifest=manifest,
    )
