"""Batch screenshot recovery pipeline."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import numpy as np
from PIL import Image

from .candidates import build_image_context, propose_candidates
from .class_dictionary import CategoryDictionary
from .classifier import classify_candidate
from .errors import BusinessError, E_IMAGE_READ, E_IMAGE_SIZE, E_MISSING_IMAGES
from .features import FeatureBundle, extract_features, refine_neutral_overlays
from .geometry import clamp, median
from .grouping import build_rows_and_groups, detect_text_labels
from .imaging import load_image
from .states import decide_states
from .versions import annotate_identities, find_cross_version_conflicts


IMAGE_SUFFIXES = {".png", ".jpg", ".jpeg", ".bmp", ".webp", ".tif", ".tiff"}


def discover_images(directory: str | Path, explicit: list[str] | None = None) -> list[Path]:
    root = Path(directory)
    if not root.is_dir():
        raise BusinessError(
            E_MISSING_IMAGES,
            f"screenshot directory not found: {root}",
            {"path": str(root)},
        )
    if explicit:
        paths = [root / item for item in explicit]
    else:
        paths = sorted(
            path for path in root.rglob("*") if path.is_file() and path.suffix.lower() in IMAGE_SUFFIXES
        )
    missing = [str(path) for path in paths if not path.is_file()]
    if missing:
        raise BusinessError(
            E_MISSING_IMAGES,
            "one or more requested screenshots are missing",
            {"missing": missing, "directory": str(root)},
        )
    if not paths:
        raise BusinessError(
            E_MISSING_IMAGES,
            "no supported screenshot images found",
            {"directory": str(root), "suffixes": sorted(IMAGE_SUFFIXES)},
        )
    return paths


def _validate_dimensions(width: int, height: int, path: Path, config: dict[str, Any]) -> None:
    limits = config["limits"]
    if (
        width > int(limits["max_width"])
        or height > int(limits["max_height"])
        or width * height > int(limits["max_pixels"])
    ):
        raise BusinessError(
            E_IMAGE_SIZE,
            "image dimensions exceed configured limits",
            {
                "path": str(path),
                "width": width,
                "height": height,
                "max_width": limits["max_width"],
                "max_height": limits["max_height"],
                "max_pixels": limits["max_pixels"],
            },
            exit_code=4,
        )


def _bbox_normalized(box: list[int], width: int, height: int) -> list[float]:
    x, y, w, h = box
    return [round(x / width, 7), round(y / height, 7), round(w / width, 7), round(h / height, 7)]


def _bbox_reference(
    normalized: list[float], config: dict[str, Any], image_width: int, image_height: int
) -> list[float]:
    base_width = float(config["normalization"]["base_width"])
    base_height = float(config["normalization"]["base_height"])
    return [
        round(normalized[0] * base_width, 4),
        round(normalized[1] * base_height, 4),
        round(normalized[2] * base_width, 4),
        round(normalized[3] * base_height, 4),
    ]


def _confidence(
    candidate: Any,
    classification: Any,
    state_decision: Any,
    features: FeatureBundle,
) -> tuple[float, dict[str, Any]]:
    region = clamp(candidate.region_quality)
    category_margin = clamp(classification.margin)
    state_margin = clamp(state_decision.margin)
    penalty = 0.0
    if candidate.adjacency_split:
        penalty += 0.035
    if features.overlay_alpha > 0.0:
        penalty += 0.020
    confidence = clamp(0.34 * region + 0.38 * category_margin + 0.28 * state_margin - penalty)
    return confidence, {
        "region": round(region, 6),
        "category_margin": round(category_margin, 6),
        "state_margin": round(state_margin, 6),
        "penalty": round(penalty, 6),
        "formula": "0.34*region + 0.38*category_margin + 0.28*state_margin - penalty",
    }


def _detect_single_image(
    path: Path,
    image_index: int,
    dictionary: CategoryDictionary,
    config: dict[str, Any],
    relative_name: str | None = None,
) -> dict[str, Any]:
    try:
        with Image.open(path) as probe:
            header_width, header_height = probe.size
    except (OSError, ValueError) as exc:
        raise BusinessError(
            E_IMAGE_READ,
            f"cannot decode screenshot: {path}",
            {"path": str(path), "reason": str(exc)},
        ) from exc
    _validate_dimensions(header_width, header_height, path, config)
    try:
        rgb, alpha, (width, height) = load_image(str(path))
    except (OSError, ValueError) as exc:
        raise BusinessError(
            E_IMAGE_READ,
            f"cannot decode screenshot: {path}",
            {"path": str(path), "reason": str(exc)},
        ) from exc
    _validate_dimensions(width, height, path, config)
    context = build_image_context(rgb, alpha, config)
    candidates = propose_candidates(context, config)
    feature_rows = [(candidate, extract_features(context, candidate, config)) for candidate in candidates]
    refine_neutral_overlays([features for _, features in feature_rows], context.theme, config)
    neutral_rows = [
        features
        for _, features in feature_rows
        if features.fill_saturation <= 0.24
    ]
    if len(neutral_rows) < 2:
        neutral_rows = [features for _, features in feature_rows]
    baseline = {
        "border_contrast": median(
            [features.border_contrast for features in neutral_rows if features.border_contrast > 0],
            32.0,
        ),
        "ink_contrast": median(
            [features.ink_contrast for features in neutral_rows if features.ink_contrast > 0],
            48.0,
        ),
        "fill_distance_bg": median(
            [features.fill_distance_bg for features in neutral_rows if features.fill_distance_bg > 0],
            26.0,
        ),
    }
    image_name = relative_name or path.name
    image_stem = image_name.rsplit(".", 1)[0].replace("/", "_").replace("\\", "_")
    controls: list[dict[str, Any]] = []
    ignored: list[dict[str, Any]] = []
    for local_index, (candidate, features) in enumerate(feature_rows, start=1):
        classification = classify_candidate(candidate, features, dictionary, config)
        bbox = [
            int(candidate.bbox[0]),
            int(candidate.bbox[1]),
            int(candidate.bbox[2] - candidate.bbox[0]),
            int(candidate.bbox[3] - candidate.bbox[1]),
        ]
        normalized = _bbox_normalized(bbox, width, height)
        if not classification.is_control or classification.category is None:
            ignored.append(
                {
                    "candidate_index": local_index,
                    "bbox": bbox,
                    "bbox_normalized": normalized,
                    "reason": classification.reason,
                    "source": candidate.source,
                    "scores": {key: round(value, 5) for key, value in classification.scores.items()},
                }
            )
            continue
        state_decision = decide_states(features, classification.category, baseline, config)
        confidence, confidence_parts = _confidence(candidate, classification, state_decision, features)
        control_id = f"{image_stem}:{len(controls) + 1:03d}"
        template = dictionary.get(classification.category)
        control: dict[str, Any] = {
            "id": control_id,
            "name": None,
            "category": classification.category,
            "class": classification.category,
            "dictionary_name": template.name,
            "bbox": bbox,
            "bbox_xyxy": [bbox[0], bbox[1], bbox[0] + bbox[2], bbox[1] + bbox[3]],
            "bbox_normalized": normalized,
            "bbox_reference": _bbox_reference(normalized, config, width, height),
            "states": state_decision.labels,
            "enabled": state_decision.labels["enabled"],
            "disabled": state_decision.labels["disabled"],
            "selected": state_decision.labels["selected"],
            "focused": state_decision.labels["focused"],
            "state_scores": {key: round(value, 6) for key, value in state_decision.scores.items()},
            "state_evidence": state_decision.evidence,
            "confidence": round(confidence, 6),
            "confidence_parts": confidence_parts,
            "classification": {
                "scores": {key: round(value, 5) for key, value in classification.scores.items()},
                "probabilities": {
                    key: round(value, 6) for key, value in classification.probabilities.items()
                },
                "margin": round(classification.margin, 6),
                "reason": classification.reason,
            },
            "candidate": {
                "source": candidate.source,
                "region_quality": round(candidate.region_quality, 6),
                "border_coverage": round(candidate.border_coverage, 6),
                "fill_ratio": round(candidate.fill_ratio, 6),
                "interior_contrast": round(candidate.interior_contrast, 5),
                "adjacency_split": candidate.adjacency_split,
                "split_parent": list(candidate.split_parent) if candidate.split_parent else None,
                "split_area_coverage": round(candidate.split_area_coverage, 6),
            },
            "overlay": {
                "estimated_alpha": round(features.overlay_alpha, 6),
                "estimated_color": [round(float(value), 3) for value in features.overlay_color],
                "restored": features.restored,
                "restored_fill_color": [round(float(value), 3) for value in features.restored_fill_color],
            },
            "aligned_features": {
                "interior_gray_mean": round(features.interior_gray_mean, 4),
                "ink_contrast_p95_p05": round(features.ink_contrast, 4),
                "border_highlight_band_px": round(features.border_width_px, 4),
                "marker_area_ratio": round(features.mark_fraction, 6),
                "border_contrast": round(features.border_contrast, 4),
                "outer_ring_accent_fraction": round(features.outer_accent_fraction, 6),
                "evidence": features.local_evidence,
            },
            "conflicts": [],
            "in_review": False,
            "row_id": None,
            "group_id": None,
        }
        controls.append(control)
    control_boxes = [
        (control["bbox"][0], control["bbox"][1], control["bbox"][0] + control["bbox"][2],
         control["bbox"][1] + control["bbox"][3])
        for control in controls
    ]
    labels = detect_text_labels(context, control_boxes, config)
    rows = build_rows_and_groups(controls, labels, width, height, config)
    control_tree = []
    for row in rows:
        row_controls = [control for control in controls if control["id"] in row["control_ids"]]
        control_tree.append(
            {
                "row_id": row["id"],
                "group_id": row["group_id"],
                "category_sequence": row["category_sequence"],
                "controls": [
                    {
                        "id": control["id"],
                        "name": control["name"],
                        "category": control["category"],
                        "bbox": control["bbox"],
                        "states": control["states"],
                        "confidence": control["confidence"],
                    }
                    for control in row_controls
                ],
                "labels": [
                    {
                        "id": element["id"],
                        "bbox": element["bbox"],
                        "bound_control_id": element["bound_control_id"],
                    }
                    for element in row["elements"]
                    if element["kind"] == "label"
                ],
            }
        )
    image_record: dict[str, Any] = {
        "id": f"image_{image_index:03d}",
        "image": image_name,
        "filename": path.name,
        "relative_path": str(path),
        "width": width,
        "height": height,
        "theme": context.theme,
        "scale": None,
        "background_rgb": [round(float(value), 3) for value in context.background],
        "control_count": len(controls),
        "ignored_candidate_count": len(ignored),
        "controls": controls,
        "control_tree": control_tree,
        "rows": rows,
        "groups": [
            {
                "id": row["group_id"],
                "row_id": row["id"],
                "control_ids": row["control_ids"],
                "category_sequence": row["category_sequence"],
                "element_sequence": row["element_sequence"],
                "bindings": row["bindings"],
            }
            for row in rows
        ],
        "ignored_candidates": ignored,
    }
    annotate_identities(image_record)
    return image_record


def _uncertainty_reasons(
    control: dict[str, Any],
    features_overlay_alpha: float,
    threshold: float,
) -> list[str]:
    reasons: list[str] = []
    parts = control["confidence_parts"]
    classification = control["classification"]
    if parts["category_margin"] < 0.32:
        ordered = sorted(classification["scores"].items(), key=lambda item: item[1], reverse=True)
        if len(ordered) >= 2:
            reasons.append(
                f"ambiguous_category:{ordered[0][0]}_vs_{ordered[1][0]}"
                f"(margin={parts['category_margin']:.3f})"
            )
    if parts["state_margin"] < 0.30:
        reasons.append(f"state_decision_margin_low({parts['state_margin']:.3f})")
    if parts["region"] < 0.40:
        reasons.append(f"weak_rectangle_support(region={parts['region']:.3f})")
    if features_overlay_alpha > 0.0:
        reasons.append(f"hover_overlay_restored(alpha={features_overlay_alpha:.3f})")
    if control["candidate"]["adjacency_split"]:
        reasons.append("adjacent_control_seam_split")
    if control.get("conflicts"):
        reasons.append("cross_version_conflict:" + ",".join(control["conflicts"]))
    if control["confidence"] < threshold and not reasons:
        if parts["state_margin"] <= min(parts["region"], parts["category_margin"]):
            reasons.append("low_state_decision_margin")
        elif parts["category_margin"] <= parts["region"]:
            reasons.append("low_category_decision_margin")
        else:
            reasons.append("weak_candidate_region")
    return reasons or ["below_confidence_threshold"]


def _build_review(
    images: list[dict[str, Any]],
    config: dict[str, Any],
    output_path: Path | None,
) -> dict[str, Any]:
    threshold = float(config["review"]["confidence_threshold"])
    max_items = int(config["review"]["max_items"])
    items: list[dict[str, Any]] = []
    for image in images:
        for control in image["controls"]:
            if control["confidence"] >= threshold:
                continue
            reasons = _uncertainty_reasons(control, control["overlay"]["estimated_alpha"], threshold)
            item = {
                "control_id": control["id"],
                "image": image["image"],
                "screen": image.get("screen"),
                "theme": image.get("theme"),
                "scale": image.get("scale"),
                "confidence": control["confidence"],
                "bbox": control["bbox"],
                "bbox_normalized": control["bbox_normalized"],
                "thumbnail_position": {
                    "x_ratio": control["bbox_normalized"][0],
                    "y_ratio": control["bbox_normalized"][1],
                    "width_ratio": control["bbox_normalized"][2],
                    "height_ratio": control["bbox_normalized"][3],
                },
                "primary_reasons": reasons,
                "confidence_parts": control["confidence_parts"],
            }
            items.append(item)
            control["in_review"] = True
    items.sort(key=lambda item: (item["confidence"], item["image"], item["control_id"]))
    items = items[:max_items]
    if bool(config["review"].get("write_thumbnails", False)):
        _write_thumbnails(images, items, config, output_path)
    return {
        "threshold": threshold,
        "sort": "confidence_ascending",
        "count": len(items),
        "items": items,
    }


def _write_thumbnails(
    images: list[dict[str, Any]],
    items: list[dict[str, Any]],
    config: dict[str, Any],
    output_path: Path | None,
) -> None:
    if output_path is None:
        return
    thumb_dir = output_path.parent / (output_path.stem + "_review_thumbs")
    thumb_dir.mkdir(parents=True, exist_ok=True)
    by_image = {image["image"]: image for image in images}
    size = tuple(int(value) for value in config["review"]["thumbnail_size"])
    for item in items:
        record = by_image.get(item["image"])
        if record is None:
            continue
        source_path = Path(record["relative_path"])
        x, y, w, h = item["bbox"]
        try:
            with Image.open(source_path) as image:
                crop = image.convert("RGB").crop((x, y, x + w, y + h))
                crop.thumbnail(size, Image.Resampling.LANCZOS)
                filename = item["control_id"].replace(":", "_") + ".png"
                destination = thumb_dir / filename
                crop.save(destination)
                item["thumbnail_type"] = "local_crop"
                item["thumbnail_path"] = str(destination)
        except (OSError, ValueError):
            item["thumbnail_type"] = "position_only"


def recover_directory(
    image_directory: str | Path,
    dictionary: CategoryDictionary,
    config: dict[str, Any],
    *,
    explicit_images: list[str] | None = None,
    output_path: str | Path | None = None,
) -> dict[str, Any]:
    paths = discover_images(image_directory, explicit_images)
    root = Path(image_directory)
    images = [
        _detect_single_image(
            path,
            index,
            dictionary,
            config,
            relative_name=path.relative_to(root).as_posix() if path.is_relative_to(root) else path.name,
        )
        for index, path in enumerate(paths, start=1)
    ]
    # Add image-level identity fields before matching.
    conflicts = find_cross_version_conflicts(images, config)
    output_file = Path(output_path) if output_path is not None else None
    review = _build_review(images, config, output_file)
    category_counts: dict[str, int] = {}
    ignored_total = 0
    for image in images:
        ignored_total += len(image["ignored_candidates"])
        for control in image["controls"]:
            category_counts[control["category"]] = category_counts.get(control["category"], 0) + 1
    result = {
        "schema_version": config["output"]["schema_version"],
        "normalization": {
            "method": "image_relative",
            "base_width": config["normalization"]["base_width"],
            "base_height": config["normalization"]["base_height"],
            "bbox_fields": {
                "bbox": "pixels in source screenshot [x,y,width,height]",
                "bbox_normalized": "source-relative fractions [x,y,width,height]",
                "bbox_reference": "pixels in configured normalization base",
            },
        },
        "category_dictionary": dictionary.metadata(),
        "summary": {
            "image_count": len(images),
            "control_count": sum(len(image["controls"]) for image in images),
            "ignored_candidate_count": ignored_total,
            "category_counts": category_counts,
            "conflict_count": len(conflicts),
            "review_count": review["count"],
        },
        "images": images,
        "conflicts": conflicts,
        "review": review,
    }
    result["control_tree"] = [
        {"image": image["image"], "rows": image["control_tree"]} for image in images
    ]
    result["cross_version_conflicts"] = conflicts
    result["low_confidence_review"] = review
    return result
