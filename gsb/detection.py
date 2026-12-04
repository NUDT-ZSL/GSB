import copy
from pathlib import Path

import numpy as np
from PIL import Image

from .errors import InputError
from .utils import clamp, percentile, read_json, safe_div, sha256_file


MANIFEST_NAMES = ("manifest.json", "sample.json", "meta.json")


def find_manifest(input_dir):
    input_dir = Path(input_dir)
    for name in MANIFEST_NAMES:
        candidate = input_dir / name
        if candidate.exists():
            return candidate
    raise InputError(
        f"样本目录 {input_dir} 缺少 manifest.json、sample.json 或 meta.json",
        code="E_INPUT_MANIFEST_MISSING",
        details={"input": str(input_dir)},
    )


def _frame_paths(input_dir, manifest):
    input_dir = Path(input_dir)
    frames = manifest.get("frames")
    paths = []
    if isinstance(frames, list) and frames:
        for entry in frames:
            if isinstance(entry, str):
                name = entry
            elif isinstance(entry, dict):
                name = entry.get("path") or entry.get("file") or entry.get("name")
            else:
                name = None
            if not name:
                raise InputError(
                    "manifest.frames 中存在无法识别的帧路径",
                    code="E_INPUT_FRAME_PATH",
                )
            path = input_dir / name
            if not path.exists():
                raise InputError(
                    f"帧文件不存在：{path}",
                    code="E_INPUT_FRAME_MISSING",
                    details={"path": str(path)},
                )
            paths.append(path)
    if not paths:
        pattern = manifest.get("image_pattern") or "frames/frame_*.png"
        paths = sorted(input_dir.glob(pattern))
    if not paths:
        paths = sorted(
            path
            for path in input_dir.rglob("*")
            if path.suffix.lower() in {".png", ".jpg", ".jpeg", ".bmp"}
        )
    if not paths:
        raise InputError(
            f"样本目录 {input_dir} 中没有可读取的帧图像",
            code="E_INPUT_FRAME_MISSING",
            details={"input": str(input_dir)},
        )
    return paths


def _normalise_priors(config_priors, manifest):
    priors = copy.deepcopy(config_priors)
    incoming = manifest.get("priors") or manifest.get("spatial_prior") or {}
    if not isinstance(incoming, dict):
        return priors
    for key, value in incoming.items():
        if isinstance(value, dict) and isinstance(priors.get(key), dict):
            def merge(dst, src):
                for k, v in src.items():
                    if isinstance(v, dict) and isinstance(dst.get(k), dict):
                        merge(dst[k], v)
                    else:
                        dst[k] = copy.deepcopy(v)

            merge(priors[key], value)
        else:
            priors[key] = copy.deepcopy(value)
    return priors


def _components(mask, min_area, max_count):
    height, width = mask.shape
    visited = np.zeros_like(mask, dtype=bool)
    result = []
    for start_y, start_x in zip(*np.nonzero(mask)):
        if visited[start_y, start_x]:
            continue
        stack = [(int(start_y), int(start_x))]
        visited[start_y, start_x] = True
        ys = []
        xs = []
        while stack:
            y, x = stack.pop()
            ys.append(y)
            xs.append(x)
            for ny, nx in ((y - 1, x), (y + 1, x), (y, x - 1), (y, x + 1)):
                if 0 <= ny < height and 0 <= nx < width and mask[ny, nx] and not visited[ny, nx]:
                    visited[ny, nx] = True
                    stack.append((ny, nx))
        area = len(xs)
        if area >= min_area:
            y0, y1 = min(ys), max(ys)
            x0, x1 = min(xs), max(xs)
            result.append(
                {
                    "area": int(area),
                    "bbox": [int(x0), int(y0), int(x1 - x0 + 1), int(y1 - y0 + 1)],
                    "pixels": (np.asarray(ys, dtype=np.int32), np.asarray(xs, dtype=np.int32)),
                }
            )
    result.sort(key=lambda item: (-item["area"], item["bbox"][1], item["bbox"][0]))
    return result[:max_count]


def _merge_components(components):
    if not components:
        return None
    x0 = min(item["bbox"][0] for item in components)
    y0 = min(item["bbox"][1] for item in components)
    x1 = max(item["bbox"][0] + item["bbox"][2] for item in components)
    y1 = max(item["bbox"][1] + item["bbox"][3] for item in components)
    ys = np.concatenate([item["pixels"][0] for item in components])
    xs = np.concatenate([item["pixels"][1] for item in components])
    return {
        "area": int(sum(item["area"] for item in components)),
        "bbox": [int(x0), int(y0), int(x1 - x0), int(y1 - y0)],
        "count": len(components),
        "pixels": (ys, xs),
    }


def _histogram_match(image, pixels, bbox, bins, expected_color):
    ys, xs = pixels
    if len(xs) == 0:
        return 0.0
    crop = image[ys, xs].astype(np.float32)
    quantized = np.floor(crop / (256.0 / bins)).astype(np.int32)
    quantized = np.clip(quantized, 0, bins - 1)
    index = (quantized[:, 0] * bins + quantized[:, 1]) * bins + quantized[:, 2]
    hist = np.bincount(index, minlength=bins**3).astype(np.float64)
    hist /= max(1.0, hist.sum())

    expected = np.floor(np.asarray(expected_color, dtype=np.float64) / (256.0 / bins))
    expected = np.clip(expected.astype(np.int32), 0, bins - 1)
    expected_index = int((expected[0] * bins + expected[1]) * bins + expected[2])
    # Add a modest neighbourhood prior to represent sensor colour jitter.
    reference = np.zeros(bins**3, dtype=np.float64)
    reference[expected_index] = 1.0
    coeff = float(np.sqrt(hist[expected_index] / max(1e-9, reference[expected_index])))
    mean_rgb = crop.mean(axis=0)
    colour_dev = clamp(np.linalg.norm(mean_rgb - np.asarray(expected_color)) / 255.0)
    return clamp(0.70 * coeff + 0.30 * (1.0 - colour_dev))


def _bbox_overlap_signal(first, second, tolerance=0):
    if first is None or second is None:
        return 0.0, [0, 0, 0, 0]
    ax, ay, aw, ah = first
    bx, by, bw, bh = second
    bx -= tolerance
    by -= tolerance
    bw += 2 * tolerance
    bh += 2 * tolerance
    x0, y0 = max(ax, bx), max(ay, by)
    x1, y1 = min(ax + aw, bx + bw), min(ay + ah, by + bh)
    if x1 <= x0 or y1 <= y0:
        return 0.0, [int(x0), int(y0), 0, 0]
    overlap = (x1 - x0) * (y1 - y0)
    ratio = safe_div(overlap, min(max(1, aw * ah), max(1, bw * bh)))
    return clamp(ratio), [int(x0), int(y0), int(x1 - x0), int(y1 - y0)]


def _horizontal_contact(tool_bbox, workpiece_bbox):
    if tool_bbox is None or workpiece_bbox is None:
        return 0.0, [0, 0, 0, 0]
    tx, ty, tw, th = tool_bbox
    wx, wy, ww, wh = workpiece_bbox
    x0, x1 = max(tx, wx), min(tx + tw, wx + ww)
    y0, y1 = max(ty, wy), min(ty + th, wy + wh)
    if x1 <= x0 or y1 <= y0:
        return 0.0, [0, 0, 0, 0]
    # Horizontal penetration is stable even when a hand hides the upper tool.
    ratio = safe_div(x1 - x0, max(1, tw))
    return clamp(ratio), [int(x0), int(y0), int(x1 - x0), int(y1 - y0)]


def _region_dict(category, bbox, area, visible_ratio, expected_area, hist_match, tool_category=None):
    return {
        "category": category,
        "tool_category": tool_category,
        "bbox": [int(v) for v in bbox],
        "area_pixels": int(area),
        "visible_ratio": float(round(clamp(visible_ratio), 6)),
        "expected_area_pixels": int(expected_area),
        "histogram_match": float(round(hist_match, 6)),
        "partially_visible": bool(visible_ratio < 0.999),
    }


def detect_frames(input_dir, config, manifest=None):
    input_dir = Path(input_dir)
    manifest_path = find_manifest(input_dir)
    manifest = manifest if manifest is not None else read_json(manifest_path)
    frame_paths = _frame_paths(input_dir, manifest)
    priors = _normalise_priors(config.get("priors", {}), manifest)
    detection_config = config.get("detection", {})
    fps = float(manifest.get("fps", config.get("default_fps", 12.0)))
    fps = fps if fps > 0 else float(config.get("default_fps", 12.0))
    colors = priors.get("colors", {})
    expected_areas = priors.get("expected_area", {})
    spatial = priors.get("spatial", {})
    workpiece_prior = spatial.get("workpiece")
    tool_zones = spatial.get("tool_zones", {})
    tool_colors = colors.get("tools", {})
    tool_areas = expected_areas.get("tools", {})
    hand_color = colors.get("hand", [235, 150, 130])
    workpiece_color = colors.get("workpiece", [185, 170, 45])
    distance_max = float(detection_config.get("color_distance_max", 76.0))
    min_area = int(detection_config.get("min_region_area", 10))
    min_hand_area = int(detection_config.get("min_hand_area", 36))
    max_components = int(detection_config.get("max_components_per_class", 3))
    hist_bins = int(detection_config.get("histogram_bins", 8))
    contact_thresholds = detection_config.get("contact_level_thresholds", [0.08, 0.30])
    low_contact, high_contact = float(contact_thresholds[0]), float(contact_thresholds[1])
    occlusion_ratio = float(detection_config.get("tool_occluded_visibility_ratio", 0.45))
    weights = detection_config.get(
        "interaction_weights",
        {
            "hand_tool": 0.40,
            "tool_workpiece": 0.25,
            "tool_present": 0.20,
            "visibility": 0.10,
            "motion": 0.05,
        },
    )

    palette = [np.asarray(hand_color, dtype=np.float64), np.asarray(workpiece_color, dtype=np.float64)]
    tool_order = sorted(tool_colors)
    for category in tool_order:
        palette.append(np.asarray(tool_colors[category], dtype=np.float64))
    palette_array = np.stack(palette, axis=0)

    frames = []
    frame_hashes = {}
    previous_gray = None
    previous_dominant = tool_order[0] if tool_order else None
    max_visible_area = {category: 0 for category in tool_order}

    for frame_index, path in enumerate(frame_paths):
        try:
            image = np.asarray(Image.open(path).convert("RGB"), dtype=np.uint8)
        except Exception as exc:
            raise InputError(
                f"无法读取帧图像：{path}",
                code="E_INPUT_IMAGE",
                details={"path": str(path)},
            ) from exc
        frame_hashes[str(path.relative_to(input_dir))] = sha256_file(path)
        rgb = image.astype(np.float64)
        distances = ((rgb[:, :, None, :] - palette_array[None, None, :, :]) ** 2).sum(axis=3)
        nearest = distances.argmin(axis=2)
        nearest_distance = np.sqrt(distances.min(axis=2))
        valid = nearest_distance <= distance_max

        hand_components = _components(valid & (nearest == 0), min_hand_area, max_components)
        workpiece_mask = valid & (nearest == 1)
        workpiece_components = _components(workpiece_mask, min_area, max_components)
        hand_region = _merge_components(hand_components)
        workpiece_region = _merge_components(workpiece_components)

        gray = image.astype(np.float32).mean(axis=2)
        if previous_gray is None:
            difference = np.zeros_like(gray)
        else:
            difference = np.abs(gray - previous_gray)
        previous_gray = gray

        regions = []
        hand_present = bool(hand_region and hand_region["area"] >= min_hand_area)
        hand_bbox = hand_region["bbox"] if hand_present else None
        if hand_present:
            hand_hist = _histogram_match(
                image, hand_region["pixels"], hand_region["bbox"], hist_bins, hand_color
            )
            hand_expected = int(expected_areas.get("hand", max(1, hand_region["area"])))
            regions.append(
                _region_dict(
                    "hand",
                    hand_region["bbox"],
                    hand_region["area"],
                    safe_div(hand_region["area"], hand_expected, 1.0),
                    hand_expected,
                    hand_hist,
                )
            )

        workpiece_bbox_detected = workpiece_region["bbox"] if workpiece_region else None
        workpiece_bbox = workpiece_prior or workpiece_bbox_detected
        if workpiece_region:
            workpiece_hist = _histogram_match(
                image, workpiece_region["pixels"], workpiece_region["bbox"], hist_bins, workpiece_color
            )
            expected_workpiece = int(
                expected_areas.get("workpiece", max(1, workpiece_region["area"]))
            )
            regions.append(
                _region_dict(
                    "workpiece",
                    workpiece_region["bbox"],
                    workpiece_region["area"],
                    safe_div(workpiece_region["area"], expected_workpiece, 1.0),
                    expected_workpiece,
                    workpiece_hist,
                )
            )
        elif workpiece_bbox:
            regions.append(
                _region_dict(
                    "workpiece",
                    workpiece_bbox,
                    0,
                    0.0,
                    int(expected_areas.get("workpiece", 1)),
                    0.0,
                )
            )

        tool_regions = []
        tool_visibility_by_category = {}
        for palette_index, category in enumerate(tool_order):
            mask = valid & (nearest == 2 + palette_index)
            components = _components(mask, min_area, max_components)
            merged = _merge_components(components)
            expected_area = int(tool_areas.get(category, 1))
            visible_area = merged["area"] if merged else 0
            max_visible_area[category] = max(max_visible_area[category], visible_area)
            visible_ratio = clamp(safe_div(visible_area, expected_area))
            if visible_ratio < occlusion_ratio:
                # Visible tool pixels give a better occlusion estimate when the
                # prior area is slightly too large.
                visible_ratio = clamp(
                    safe_div(visible_area, max(expected_area, max_visible_area[category]))
                )
            if merged:
                bbox = merged["bbox"]
            else:
                bbox = list(tool_zones.get(category, [0, 0, 0, 0]))
            tool_visibility_by_category[category] = visible_ratio
            hist = _histogram_match(
                image,
                merged["pixels"] if merged else (np.array([], dtype=np.int32), np.array([], dtype=np.int32)),
                bbox,
                hist_bins,
                tool_colors[category],
            )
            region = _region_dict(
                "tool",
                bbox,
                visible_area,
                visible_ratio,
                expected_area,
                hist,
                tool_category=category,
            )
            region["fully_occluded"] = visible_area == 0
            region["component_count"] = merged["count"] if merged else 0
            region["detected_bbox"] = merged["bbox"] if merged else None
            region["prior_bbox"] = list(tool_zones.get(category, [])) or None
            tool_regions.append(region)
            if visible_area > 0:
                regions.append(region)

        if not any(region["area_pixels"] > 0 for region in tool_regions):
            fallback_category = previous_dominant if previous_dominant in tool_order else (tool_order[0] if tool_order else None)
            if fallback_category:
                for region in tool_regions:
                    if region["tool_category"] == fallback_category:
                        region["fully_occluded"] = True
                        regions.append(region)
                        break

        if tool_order:
            dominant_tool = max(
                tool_order,
                key=lambda category: (
                    tool_visibility_by_category.get(category, 0.0),
                    category == previous_dominant,
                ),
            )
            if tool_visibility_by_category.get(dominant_tool, 0.0) <= 0 and previous_dominant:
                dominant_tool = previous_dominant
            previous_dominant = dominant_tool
        else:
            dominant_tool = None

        dominant_bbox = None
        dominant_visibility = 0.0
        for region in tool_regions:
            if region["tool_category"] == dominant_tool:
                dominant_bbox = region["bbox"] if region["area_pixels"] > 0 else region["prior_bbox"]
                dominant_visibility = region["visible_ratio"]
                break

        hand_tool_contact, hand_tool_bbox = _bbox_overlap_signal(hand_bbox, dominant_bbox, tolerance=16)
        tool_workpiece_contact, tool_workpiece_bbox = _horizontal_contact(dominant_bbox, workpiece_bbox)
        if tool_workpiece_contact < low_contact:
            contact_level = 0
        elif tool_workpiece_contact < high_contact:
            contact_level = 1
        else:
            contact_level = 2

        relevant_boxes = [box for box in (hand_bbox, dominant_bbox, workpiece_bbox) if box]
        if relevant_boxes:
            x0 = min(box[0] for box in relevant_boxes)
            y0 = min(box[1] for box in relevant_boxes)
            x1 = max(box[0] + box[2] for box in relevant_boxes)
            y1 = max(box[1] + box[3] for box in relevant_boxes)
            crop = difference[
                max(0, y0 - 3) : min(difference.shape[0], y1 + 3),
                max(0, x0 - 3) : min(difference.shape[1], x1 + 3),
            ]
            motion_support = clamp(safe_div(float(crop.mean()) if crop.size else 0.0, 64.0) * 2.0)
        else:
            motion_support = 0.0

        tool_present = 1.0 if dominant_visibility > 0 else 0.0
        interaction_strength = clamp(
            weights["hand_tool"] * hand_tool_contact
            + weights["tool_workpiece"] * tool_workpiece_contact
            + weights["tool_present"] * tool_present
            + weights["visibility"] * dominant_visibility
            + weights["motion"] * motion_support
        )
        tool_occluded = dominant_visibility < occlusion_ratio
        key_state = {
            "tool_category": dominant_tool,
            "hand_present": hand_present,
            "contact_level": contact_level,
        }
        hand_area = float(
            sum(region["area_pixels"] for region in regions if region["category"] == "hand")
        )
        tool_area = float(
            sum(
                region["area_pixels"]
                for region in tool_regions
                if region.get("tool_category") == dominant_tool
            )
        )
        workpiece_area = float(
            sum(
                region["area_pixels"]
                for region in regions
                if region["category"] == "workpiece"
            )
        )
        interaction_area = hand_area + tool_area + workpiece_area

        regions.sort(key=lambda item: (item["category"], item.get("tool_category") or ""))
        pairs = [
            {
                "pair": "hand-tool",
                "tool_category": dominant_tool,
                "contact_ratio": round(hand_tool_contact, 6),
                "overlap_bbox": hand_tool_bbox,
                "visible_tool_ratio": round(dominant_visibility, 6),
            },
            {
                "pair": "tool-workpiece",
                "tool_category": dominant_tool,
                "contact_ratio": round(tool_workpiece_contact, 6),
                "overlap_bbox": tool_workpiece_bbox,
                "tool_visible_ratio": round(dominant_visibility, 6),
            },
        ]
        frame = {
            "frame_index": frame_index,
            "time_sec": round(frame_index / fps, 6),
            "regions": regions,
            "pairs": pairs,
            "dominant_tool": dominant_tool,
            "hand_present": hand_present,
            "hand_tool_contact": round(hand_tool_contact, 6),
            "tool_workpiece_contact": round(tool_workpiece_contact, 6),
            "contact_level": contact_level,
            "interaction_strength": round(interaction_strength, 6),
            "interaction_area": round(interaction_area, 6),
            "hand_area": round(hand_area, 6),
            "tool_visible_area": round(tool_area, 6),
            "workpiece_visible_area": round(workpiece_area, 6),
            "motion_support": round(motion_support, 6),
            "tool_visible_ratio": round(dominant_visibility, 6),
            "tool_occluded": bool(tool_occluded),
            "key_visual_state": key_state,
            "frame_sha256": frame_hashes[str(path.relative_to(input_dir))],
        }
        frames.append(frame)

    manifest_frame_count = manifest.get("frame_count")
    if manifest_frame_count is not None and int(manifest_frame_count) != len(frames):
        raise InputError(
            f"manifest.frame_count={manifest_frame_count} 与实际帧数 {len(frames)} 不一致",
            code="E_INPUT_FRAME_COUNT",
            details={
                "declared": int(manifest_frame_count),
                "actual": len(frames),
            },
        )

    tool_visible_values = [frame["tool_visible_ratio"] for frame in frames if frame["dominant_tool"]]
    summary = {
        "frame_count": len(frames),
        "fps": fps,
        "frames_with_tool": sum(1 for frame in frames if frame["dominant_tool"]),
        "frames_with_occluded_tool": sum(1 for frame in frames if frame["tool_occluded"]),
        "interaction_records_per_frame": len(frames),
        "tool_visible_ratio_mean": round(
            float(np.mean(tool_visible_values)) if tool_visible_values else 0.0, 6
        ),
        "tool_visible_ratio_p10": round(percentile(tool_visible_values, 10), 6),
    }
    return {
        "fps": fps,
        "frame_count": len(frames),
        "frames": frames,
        "summary": summary,
        "manifest": manifest,
        "manifest_path": str(manifest_path),
        "frame_hashes": frame_hashes,
        "priors": priors,
    }
