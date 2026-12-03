"""Per-fragment representation extraction and strict input validation.

A valid fragment representation contains, one-to-one:

* outer contour resampled at equal arc length + dimensionless curvature
  sequence + tangent-relative shape-context descriptors;
* each annotated fracture edge resampled the same way with tangent/normal
  angles and curvature;
* a texture signature (or an explicit ``usable=False`` marker with code).

Input defects raise :class:`FragmentInputError` with a stable business code;
the caller records the error and must not produce matching/grouping results
for that fragment.
"""

from __future__ import annotations

from pathlib import Path

import numpy as np
from PIL import Image

from .errors import BoneErrorCode, FragmentInputError
from .geometry import (
    as_points,
    curvature_profile,
    extract_image_contour,
    mask_iou,
    polygon_area,
    polygon_mask,
    resample_closed,
    resample_open,
    shape_context,
    tangent_angles,
    polyline_length,
)
from .texture import compute_texture_signature


def load_gray_image(image_path: str | Path) -> np.ndarray:
    p = Path(image_path)
    if not p.exists():
        raise FragmentInputError(
            BoneErrorCode.IMAGE_MISSING,
            f"碎片影像不存在: {p}",
            {"path": str(p)},
        )
    try:
        with Image.open(p) as im:
            gray = im.convert("L")
            return np.asarray(gray, dtype=np.uint8)
    except Exception as exc:  # unreadable / corrupt
        raise FragmentInputError(
            BoneErrorCode.IMAGE_MISSING,
            f"碎片影像无法读取: {p} ({exc})",
            {"path": str(p), "error": str(exc)},
        ) from exc


def _validate_point_list(value, min_points: int, code_missing: str, code_few: str,
                         what: str, fragment_id: str, edge_id: str | None = None):
    if value is None:
        raise FragmentInputError(
            code_missing,
            f"[{fragment_id}] {what}缺失",
            {"fragment_id": fragment_id, "edge_id": edge_id},
        )
    if not isinstance(value, list):
        raise FragmentInputError(
            code_missing,
            f"[{fragment_id}] {what}不是坐标列表",
            {"fragment_id": fragment_id, "edge_id": edge_id, "actual_type": type(value).__name__},
        )
    if len(value) < min_points:
        raise FragmentInputError(
            code_few,
            f"[{fragment_id}] {what}点数不足: {len(value)} < {min_points}",
            {"fragment_id": fragment_id, "edge_id": edge_id,
             "point_count": len(value), "min_points": min_points},
        )
    try:
        pts = as_points(value)
    except Exception as exc:
        raise FragmentInputError(
            code_missing,
            f"[{fragment_id}] {what}坐标格式无效: {exc}",
            {"fragment_id": fragment_id, "edge_id": edge_id},
        ) from exc
    return pts


def validate_annotation(annotation: dict, cfg: dict) -> None:
    """Validate the annotation structure; raise FragmentInputError on defect."""
    fragment_id = str(annotation.get("fragment_id", "<unknown>"))
    min_contour = int(cfg.get("min_contour_vertices", 6))
    min_edge_points = int(cfg.get("min_edge_points", 4))
    min_edge_len = float(cfg.get("min_edge_length_px", 24.0))

    contour_value = annotation.get("contour")
    contour = _validate_point_list(
        contour_value, min_contour,
        BoneErrorCode.CONTOUR_POLYGON_MISSING,
        BoneErrorCode.CONTOUR_TOO_FEW_POINTS,
        "外轮廓多边形", fragment_id,
    )
    if polygon_area(contour) <= 1.0:
        raise FragmentInputError(
            BoneErrorCode.CONTOUR_DEGENERATE,
            f"[{fragment_id}] 外轮廓多边形面积退化（近零面积）",
            {"fragment_id": fragment_id, "area": polygon_area(contour)},
        )

    edges = annotation.get("fracture_edges", [])
    if edges is None:
        edges = []
    if not isinstance(edges, list):
        raise FragmentInputError(
            BoneErrorCode.FRACTURE_ANNOTATION_INCOMPLETE,
            f"[{fragment_id}] fracture_edges 不是列表",
            {"fragment_id": fragment_id},
        )
    for edge in edges:
        if not isinstance(edge, dict):
            raise FragmentInputError(
                BoneErrorCode.FRACTURE_ANNOTATION_INCOMPLETE,
                f"[{fragment_id}] 断裂边标注项不是对象: {edge!r}",
                {"fragment_id": fragment_id},
            )
        edge_id = str(edge.get("edge_id", "<unnamed>"))
        pts = _validate_point_list(
            edge.get("points"), min_edge_points,
            BoneErrorCode.FRACTURE_ANNOTATION_INCOMPLETE,
            BoneErrorCode.FRACTURE_ANNOTATION_INCOMPLETE,
            f"断裂边 {edge_id} 轮廓段", fragment_id, edge_id,
        )
        length = polyline_length(pts, closed=False)
        if length < min_edge_len:
            raise FragmentInputError(
                BoneErrorCode.FRACTURE_EDGE_TOO_SHORT,
                f"[{fragment_id}] 断裂边 {edge_id} 弧长过短无法几何验证: "
                f"{length:.2f}px < {min_edge_len:.2f}px",
                {"fragment_id": fragment_id, "edge_id": edge_id,
                 "edge_length_px": round(length, 3), "min_length_px": min_edge_len},
            )


def _build_edge_representation(edge: dict, cfg: dict) -> dict:
    m = int(cfg.get("edge_resample_points", 64))
    raw_points = as_points(edge["points"])
    resampled, length = resample_open(raw_points, m)
    curv, _ = curvature_profile(resampled, closed=False, smooth_sigma=1.6)
    tangents = tangent_angles(resampled, closed=False)
    normals = tangents + np.pi / 2.0
    return {
        "edge_id": str(edge.get("edge_id", f"EDGE-{len(raw_points)}")),
        "cut_id": edge.get("cut_id"),
        "point_count": int(len(raw_points)),
        "arc_length_px": round(float(length), 3),
        "contour_index_range": edge.get("contour_index_range"),
        "resampled_points": [[round(float(x), 4), round(float(y), 4)] for x, y in resampled],
        "tangent_angle": [round(float(a), 6) for a in tangents],
        "normal_angle": [round(float(a), 6) for a in normals],
        "curvature": [round(float(v), 6) for v in curv],
    }


def extract_representation(*, fragment_id: str, annotation: dict, image_gray: np.ndarray,
                           image_sha256: str | None = None,
                           annotation_sha256: str | None = None,
                           image_path: str = "", annotation_path: str = "",
                           cfg: dict) -> dict:
    """Build the full representation for one validated fragment."""
    validate_annotation(annotation, cfg)

    n_contour = int(cfg.get("contour_resample_points", 128))
    sc_cfg = cfg.get("shape_context", {})
    contour_raw = as_points(annotation["contour"])
    contour_pts, perimeter = resample_closed(contour_raw, n_contour)
    contour_curv, _ = curvature_profile(contour_pts, closed=True, smooth_sigma=2.2)
    sc = shape_context(
        contour_pts,
        radial_bins=int(sc_cfg.get("radial_bins", 5)),
        angular_bins=int(sc_cfg.get("angular_bins", 12)),
        radial_min=float(sc_cfg.get("radial_min", 0.06)),
        radial_max=float(sc_cfg.get("radial_max", 2.2)),
    )

    edges = [_build_edge_representation(e, cfg) for e in annotation.get("fracture_edges", [])]

    texture = compute_texture_signature(image_gray, contour_raw, cfg.get("texture", {}))

    warnings: list[str] = []
    image_contour_info = {"extracted": False, "point_count": 0, "iou_with_annotation": None,
                          "otsu_threshold": None}
    try:
        img_pts, threshold = extract_image_contour(image_gray)
        image_contour_info["otsu_threshold"] = round(float(threshold), 2)
        if len(img_pts) >= 8:
            img_mask = polygon_mask(image_gray.shape, img_pts) if len(img_pts) >= 3 else None
            ann_mask = polygon_mask(image_gray.shape, contour_raw)
            # traced contour is a thin boundary; compare its filled polygon.
            if img_mask is not None and img_mask.any():
                iou = mask_iou(img_mask, ann_mask)
                image_contour_info.update({
                    "extracted": True,
                    "point_count": int(len(img_pts)),
                    "iou_with_annotation": round(float(iou), 4),
                })
                if iou < 0.80:
                    warnings.append(f"IMAGE_CONTOUR_IOU_LOW:{iou:.3f}")
            else:
                image_contour_info.update({"extracted": True, "point_count": int(len(img_pts))})
        else:
            warnings.append("IMAGE_CONTOUR_TOO_SPARSE")
    except Exception as exc:  # contour QC must never block representation
        warnings.append(f"IMAGE_CONTOUR_EXTRACT_FAILED:{type(exc).__name__}")

    rep = {
        "fragment_id": fragment_id,
        "layer": annotation.get("layer", "UNKNOWN"),
        "find_spot": annotation.get("find_spot", {}),
        "cleaning_state": annotation.get("cleaning_state", "unknown"),
        "image_path": image_path,
        "annotation_path": annotation_path,
        "image_sha256": image_sha256,
        "annotation_sha256": annotation_sha256,
        "content_hash": None,  # filled by caller
        "canvas": [int(image_gray.shape[1]), int(image_gray.shape[0])],
        "contour": {
            "raw_vertex_count": int(len(contour_raw)),
            "perimeter_px": round(float(perimeter), 3),
            "resampled_points": [[round(float(x), 3), round(float(y), 3)] for x, y in contour_pts],
            "curvature": [round(float(v), 6) for v in contour_curv],
            "shape_context": sc.tolist(),
        },
        "edges": edges,
        "texture": texture,
        "image_contour_qc": image_contour_info,
        "warnings": warnings,
    }
    return rep
