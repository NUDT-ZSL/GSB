"""Input readers and schema validation."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Iterable, Mapping

import numpy as np
from PIL import Image, UnidentifiedImageError

from .categories import Category, CategorySpace
from .errors import BusinessError
from .model import FrameInput, FrameSpec, InstanceInput


def _read_json(path: Path, *, source: str, frame_id: str | None = None) -> Any:
    try:
        with path.open("r", encoding="utf-8") as handle:
            return json.load(handle)
    except (OSError, json.JSONDecodeError) as exc:
        raise BusinessError(
            "PF-001",
            f"cannot read JSON: {exc}",
            source=source,
            frame_id=frame_id,
            details={"path": str(path)},
        ) from exc


def _resolve_path(base: Path, value: Any) -> Path:
    if not isinstance(value, (str, Path)) or not str(value):
        raise ValueError("path must be a non-empty string")
    path = Path(value)
    if not path.is_absolute():
        path = base / path
    return path


def _validate_frame_id(frame_id: Any, index: int) -> str:
    if not isinstance(frame_id, str) or not frame_id:
        raise BusinessError(
            "PF-001",
            f"frame at position {index} needs a non-empty string frame_id",
            source="manifest",
        )
    if (
        frame_id in {".", ".."}
        or "/" in frame_id
        or "\\" in frame_id
        or "\x00" in frame_id
    ):
        raise BusinessError(
            "PF-001",
            f"frame_id {frame_id!r} is not a safe filename component",
            source="manifest",
            frame_id=frame_id,
        )
    return frame_id


def load_manifest(path: str | Path) -> list[FrameSpec]:
    """Load frame records in manifest order (never sorted)."""

    manifest_path = Path(path)
    data = _read_json(manifest_path, source="manifest")
    if isinstance(data, list):
        raw_frames = data
    elif isinstance(data, Mapping):
        raw_frames = data.get("frames")
    else:
        raw_frames = None
    if not isinstance(raw_frames, list):
        raise BusinessError(
            "PF-001",
            "manifest must be a JSON list or an object with a 'frames' list",
            source="manifest",
            details={"path": str(manifest_path)},
        )

    base = manifest_path.parent
    frames: list[FrameSpec] = []
    seen_ids: set[str] = set()
    for index, raw in enumerate(raw_frames):
        if not isinstance(raw, Mapping):
            raise BusinessError(
                "PF-001",
                f"frame at position {index} must be an object",
                source="manifest",
            )
        frame_id = _validate_frame_id(raw.get("frame_id", raw.get("id")), index)
        if frame_id in seen_ids:
            raise BusinessError(
                "PF-001",
                f"duplicate frame_id {frame_id!r}",
                source="manifest",
                frame_id=frame_id,
            )
        seen_ids.add(frame_id)
        try:
            image_path = _resolve_path(base, raw.get("image", raw.get("frame")))
            instances_path = _resolve_path(
                base, raw.get("instances", raw.get("instance_masks"))
            )
            semantic_path = _resolve_path(base, raw.get("semantic"))
        except ValueError as exc:
            raise BusinessError(
                "PF-001",
                f"frame {frame_id!r} has an invalid path: {exc}",
                source="manifest",
                frame_id=frame_id,
            ) from exc
        score_raw = raw.get("scores", raw.get("instance_scores"))
        try:
            scores_path = (
                _resolve_path(base, score_raw) if score_raw is not None else None
            )
        except ValueError as exc:
            raise BusinessError(
                "PF-001",
                f"frame {frame_id!r} has an invalid scores path: {exc}",
                source="manifest",
                frame_id=frame_id,
            ) from exc

        sequence_id = raw.get(
            "sequence_id", raw.get("sequence", raw.get("split", "default"))
        )
        if not isinstance(sequence_id, str) or not sequence_id:
            raise BusinessError(
                "PF-001",
                f"frame {frame_id!r} has an invalid sequence_id",
                source="manifest",
                frame_id=frame_id,
            )
        semantic_categories = raw.get(
            "semantic_categories", raw.get("semantic_classes")
        )
        if semantic_categories is not None and not isinstance(
            semantic_categories, list
        ):
            raise BusinessError(
                "PF-001",
                f"frame {frame_id!r} semantic_categories must be a list",
                source="manifest",
                frame_id=frame_id,
            )
        frames.append(
            FrameSpec(
                index=index,
                frame_id=frame_id,
                sequence_id=sequence_id,
                image_path=image_path,
                instances_path=instances_path,
                semantic_path=semantic_path,
                scores_path=scores_path,
                semantic_categories=(
                    tuple(semantic_categories)
                    if semantic_categories is not None
                    else None
                ),
                raw=dict(raw),
            )
        )
    return frames


def _read_image_size(path: Path, *, frame_id: str) -> tuple[int, int]:
    try:
        with Image.open(path) as image:
            width, height = image.size
            image.verify()
    except (OSError, UnidentifiedImageError) as exc:
        raise BusinessError(
            "PF-001",
            f"cannot read frame image: {exc}",
            source="image",
            frame_id=frame_id,
            details={"path": str(path)},
        ) from exc
    return width, height


def _load_array(path: Path, *, source: str, frame_id: str) -> np.ndarray:
    suffix = path.suffix.lower()
    try:
        if suffix == ".npy":
            return np.load(path, allow_pickle=False)
        if suffix == ".npz":
            with np.load(path, allow_pickle=False) as archive:
                for key in ("probabilities", "prob", "probs", "semantic"):
                    if key in archive:
                        return archive[key]
            raise BusinessError(
                "PF-001",
                "NPZ semantic probability file has no probabilities/prob/semantic key",
                source=source,
                frame_id=frame_id,
                details={"path": str(path)},
            )
        with Image.open(path) as image:
            return np.asarray(image)
    except BusinessError:
        raise
    except (OSError, ValueError, UnidentifiedImageError) as exc:
        raise BusinessError(
            "PF-001",
            f"cannot read array: {exc}",
            source=source,
            frame_id=frame_id,
            details={"path": str(path)},
        ) from exc


def _load_semantic_probabilities(
    spec: FrameSpec,
    space: CategorySpace,
) -> np.ndarray:
    path_value = spec.semantic_path
    # A list is accepted for one grayscale probability image per channel.
    if path_value.suffix.lower() in {".json"}:
        raw_listing = _read_json(path_value, source="semantic", frame_id=spec.frame_id)
        if not isinstance(raw_listing, list):
            raise BusinessError(
                "PF-004",
                "semantic JSON must list one probability image per channel",
                source="semantic",
                frame_id=spec.frame_id,
            )
        channels = [
            np.asarray(Image.open(_resolve_path(path_value.parent, item)))
            for item in raw_listing
        ]
        try:
            probabilities = np.stack(channels, axis=-1)
        except ValueError as exc:
            raise BusinessError(
                "PF-004",
                f"semantic channel images have different sizes: {exc}",
                source="semantic",
                frame_id=spec.frame_id,
            ) from exc
    else:
        probabilities = _load_array(
            path_value, source="semantic", frame_id=spec.frame_id
        )

    probabilities = np.asarray(probabilities)
    if probabilities.ndim == 2:
        probabilities = probabilities[:, :, None]
    if probabilities.ndim != 3:
        raise BusinessError(
            "PF-004",
            f"semantic probabilities must be HxWxC, got shape {probabilities.shape}",
            source="semantic",
            frame_id=spec.frame_id,
        )
    if probabilities.shape[0] == space.channel_count and probabilities.shape[2] != (
        space.channel_count
    ):
        probabilities = np.transpose(probabilities, (1, 2, 0))
    if probabilities.shape[2] != space.channel_count:
        raise BusinessError(
            "PF-004",
            f"semantic probability channel count {probabilities.shape[2]} does not "
            f"match category space ({space.channel_count})",
            source="semantic",
            frame_id=spec.frame_id,
            details={"shape": list(probabilities.shape)},
        )
    if not np.issubdtype(probabilities.dtype, np.number):
        raise BusinessError(
            "PF-004",
            f"semantic probabilities have non-numeric dtype {probabilities.dtype}",
            source="semantic",
            frame_id=spec.frame_id,
        )
    probabilities = probabilities.astype(np.float64, copy=False)
    if not np.all(np.isfinite(probabilities)):
        raise BusinessError(
            "PF-004",
            "semantic probabilities contain NaN or infinity",
            source="semantic",
            frame_id=spec.frame_id,
        )
    if np.any(probabilities < -1e-7):
        raise BusinessError(
            "PF-004",
            "semantic probabilities contain negative values",
            source="semantic",
            frame_id=spec.frame_id,
        )
    if np.any(probabilities > 1.0 + 1e-5):
        raise BusinessError(
            "PF-004",
            "semantic probabilities contain values greater than 1",
            source="semantic",
            frame_id=spec.frame_id,
        )
    if np.any(np.sum(probabilities, axis=2) <= 0):
        raise BusinessError(
            "PF-004",
            "semantic probability map has pixels whose channel sum is zero",
            source="semantic",
            frame_id=spec.frame_id,
        )

    if spec.semantic_categories is not None:
        if len(spec.semantic_categories) != probabilities.shape[2]:
            raise BusinessError(
                "PF-002",
                "semantic_categories length does not match probability channels",
                source="semantic",
                frame_id=spec.frame_id,
            )
        for channel, raw_category in enumerate(spec.semantic_categories):
            if isinstance(raw_category, Mapping):
                name = raw_category.get("name", raw_category.get("category_name"))
                category_id = raw_category.get(
                    "category_id", raw_category.get("class_id", raw_category.get("id"))
                )
                color_index = raw_category.get(
                    "color_index", raw_category.get("palette_index", raw_category.get("color_idx"))
                )
                semantic_index = raw_category.get(
                    "semantic_index", raw_category.get("channel")
                )
            else:
                name, category_id, color_index, semantic_index = (
                    raw_category,
                    None,
                    None,
                    None,
                )
            category, mapping_error = space.resolve(
                name=name,
                category_id=category_id,
                color_index=color_index,
                semantic_index=semantic_index,
            )
            if category is None:
                raise BusinessError(
                    "PF-002",
                    f"semantic channel {channel} cannot be mapped: {mapping_error}",
                    source="semantic",
                    frame_id=spec.frame_id,
                    details={"channel": channel, "category": raw_category},
                )
            if category.semantic_index != channel:
                raise BusinessError(
                    "PF-002",
                    f"semantic channel {channel} maps to category {category.name!r} "
                    f"with semantic_index {category.semantic_index}",
                    source="semantic",
                    frame_id=spec.frame_id,
                    details={"channel": channel, "category": category.name},
                )
    return probabilities


def _load_mask(path: Path, *, frame_id: str) -> np.ndarray:
    suffix = path.suffix.lower()
    try:
        if suffix == ".npy":
            raw = np.load(path, allow_pickle=False)
        elif suffix == ".npz":
            with np.load(path, allow_pickle=False) as archive:
                if "mask" not in archive:
                    raise BusinessError(
                        "PF-003",
                        "instance mask NPZ has no 'mask' array",
                        source="instances",
                        frame_id=frame_id,
                        details={"path": str(path)},
                    )
                raw = archive["mask"]
        else:
            with Image.open(path) as image:
                raw = np.asarray(image.convert("L"))
    except BusinessError:
        raise
    except (OSError, ValueError, UnidentifiedImageError) as exc:
        raise BusinessError(
            "PF-003",
            f"cannot read instance mask: {exc}",
            source="instances",
            frame_id=frame_id,
            details={"path": str(path)},
        ) from exc
    raw = np.asarray(raw)
    if raw.ndim == 3 and 1 in raw.shape:
        raw = np.squeeze(raw)
    if raw.ndim != 2:
        raise BusinessError(
            "PF-003",
            f"instance mask must be 2-D, got shape {raw.shape}",
            source="instances",
            frame_id=frame_id,
            details={"path": str(path)},
        )
    if not np.issubdtype(raw.dtype, np.number) and raw.dtype != np.bool_:
        raise BusinessError(
            "PF-003",
            f"instance mask has non-numeric dtype {raw.dtype}",
            source="instances",
            frame_id=frame_id,
        )
    return raw


def _load_score_file(path: Path, *, frame_id: str) -> Any:
    suffix = path.suffix.lower()
    if suffix == ".json":
        return _read_json(path, source="scores", frame_id=frame_id)
    try:
        if suffix == ".npy":
            return np.load(path, allow_pickle=False)
        if suffix == ".npz":
            with np.load(path, allow_pickle=False) as archive:
                for key in ("scores", "score"):
                    if key in archive:
                        return archive[key]
            raise BusinessError(
                "PF-005",
                "score NPZ has no scores/score array",
                source="scores",
                frame_id=frame_id,
            )
    except BusinessError:
        raise
    except (OSError, ValueError) as exc:
        raise BusinessError(
            "PF-005",
            f"cannot read score file: {exc}",
            source="scores",
            frame_id=frame_id,
        ) from exc
    raise BusinessError(
        "PF-005",
        f"unsupported score file type {path.suffix!r}",
        source="scores",
        frame_id=frame_id,
    )


def _score_lookup(raw_scores: Any, source_id: str, order: int) -> Any:
    if isinstance(raw_scores, Mapping):
        if source_id in raw_scores:
            return raw_scores[source_id]
        try:
            numeric_id = int(source_id)
        except ValueError:
            numeric_id = None
        if numeric_id is not None and numeric_id in raw_scores:
            return raw_scores[numeric_id]
        return None
    if isinstance(raw_scores, np.ndarray):
        values = raw_scores.reshape(-1).tolist()
    elif isinstance(raw_scores, list):
        values = raw_scores
    else:
        return None
    if order < len(values):
        return values[order]
    return None


def _bbox_from(raw: Any, *, frame_id: str, source_id: str) -> tuple[int, int, int, int] | None:
    if raw is None:
        return None
    if not isinstance(raw, (list, tuple)) or len(raw) != 4:
        raise BusinessError(
            "PF-003",
            f"instance {source_id!r} bbox must be [x, y, width, height]",
            source="instances",
            frame_id=frame_id,
        )
    try:
        x, y, width, height = (int(value) for value in raw)
    except (TypeError, ValueError) as exc:
        raise BusinessError(
            "PF-003",
            f"instance {source_id!r} bbox contains non-integers",
            source="instances",
            frame_id=frame_id,
        ) from exc
    if width <= 0 or height <= 0:
        raise BusinessError(
            "PF-003",
            f"instance {source_id!r} bbox has non-positive width/height",
            source="instances",
            frame_id=frame_id,
        )
    return x, y, width, height


def _load_instances(
    spec: FrameSpec,
    space: CategorySpace,
    width: int,
    height: int,
) -> list[InstanceInput]:
    raw_data = _read_json(
        spec.instances_path, source="instances", frame_id=spec.frame_id
    )
    if isinstance(raw_data, list):
        raw_instances = raw_data
    elif isinstance(raw_data, Mapping):
        raw_instances = raw_data.get("instances", raw_data.get("objects"))
        embedded_scores = raw_data.get("scores")
    else:
        raw_instances = None
        embedded_scores = None
    if not isinstance(raw_instances, list):
        raise BusinessError(
            "PF-005",
            "instance file must contain an 'instances' list",
            source="instances",
            frame_id=spec.frame_id,
        )

    if spec.scores_path is not None:
        score_data = _load_score_file(spec.scores_path, frame_id=spec.frame_id)
    elif isinstance(raw_data, Mapping) and embedded_scores is not None:
        score_data = embedded_scores
    else:
        score_data = None

    instances: list[InstanceInput] = []
    seen_ids: set[str] = set()
    for order, raw in enumerate(raw_instances):
        if not isinstance(raw, Mapping):
            raise BusinessError(
                "PF-005",
                f"instance at position {order} must be an object",
                source="instances",
                frame_id=spec.frame_id,
            )
        raw_id = raw.get(
            "instance_id", raw.get("id", raw.get("source_instance_id", order))
        )
        source_id = str(raw_id)
        if source_id in seen_ids:
            raise BusinessError(
                "PF-005",
                f"duplicate source instance_id {source_id!r}",
                source="instances",
                frame_id=spec.frame_id,
            )
        seen_ids.add(source_id)

        raw_category = raw.get(
            "category", raw.get("category_name", raw.get("class", raw.get("class_id")))
        )
        category_name: Any = None
        category_id: Any = raw.get("category_id", raw.get("class_id"))
        color_index: Any = raw.get(
            "color_index", raw.get("palette_index", raw.get("color_idx"))
        )
        semantic_index: Any = raw.get(
            "semantic_index", raw.get("semantic_channel", raw.get("channel"))
        )
        if isinstance(raw_category, Mapping):
            category_name = raw_category.get(
                "name", raw_category.get("category_name")
            )
            category_id = category_id or raw_category.get(
                "category_id", raw_category.get("class_id", raw_category.get("id"))
            )
            color_index = color_index or raw_category.get(
                "color_index", raw_category.get("palette_index")
            )
            semantic_index = semantic_index or raw_category.get("semantic_index")
        elif isinstance(raw_category, (int, np.integer)) and not isinstance(
            raw_category, bool
        ):
            category_id = int(raw_category)
        else:
            category_name = raw_category

        category, mapping_error = space.resolve(
            name=category_name,
            category_id=category_id,
            color_index=color_index,
            semantic_index=semantic_index,
        )
        if category is None:
            raise BusinessError(
                "PF-002",
                f"instance {source_id!r} category cannot be mapped: {mapping_error}",
                source="instances",
                frame_id=spec.frame_id,
                details={
                    "instance_id": source_id,
                    "instance_position": order,
                    "category": raw_category,
                },
            )
        if not category.countable:
            raise BusinessError(
                "PF-002",
                f"instance {source_id!r} uses uncountable category {category.name!r}",
                source="instances",
                frame_id=spec.frame_id,
                details={"instance_id": source_id, "category": category.name},
            )

        raw_score = raw.get("score", raw.get("confidence"))
        if raw_score is None and score_data is not None:
            raw_score = _score_lookup(score_data, source_id, order)
        if raw_score is None:
            raise BusinessError(
                "PF-005",
                f"instance {source_id!r} has no score",
                source="instances",
                frame_id=spec.frame_id,
                details={"instance_id": source_id},
            )
        try:
            score = float(raw_score)
        except (TypeError, ValueError) as exc:
            raise BusinessError(
                "PF-005",
                f"instance {source_id!r} has invalid score {raw_score!r}",
                source="instances",
                frame_id=spec.frame_id,
            ) from exc
        if not np.isfinite(score) or not 0.0 <= score <= 1.0:
            raise BusinessError(
                "PF-005",
                f"instance {source_id!r} score must be finite and in [0, 1]",
                source="instances",
                frame_id=spec.frame_id,
                details={"instance_id": source_id, "score": raw_score},
            )

        raw_mask_path = raw.get("mask", raw.get("mask_path"))
        try:
            mask_path = _resolve_path(spec.instances_path.parent, raw_mask_path)
        except ValueError as exc:
            raise BusinessError(
                "PF-005",
                f"instance {source_id!r} has an invalid mask path: {exc}",
                source="instances",
                frame_id=spec.frame_id,
            ) from exc
        bbox = _bbox_from(
            raw.get("bbox", raw.get("box")),
            frame_id=spec.frame_id,
            source_id=source_id,
        )
        raw_mask = _load_mask(mask_path, frame_id=spec.frame_id)
        if bbox is not None:
            x, y, box_width, box_height = bbox
            if (
                x < 0
                or y < 0
                or x + box_width > width
                or y + box_height > height
            ):
                raise BusinessError(
                    "PF-003",
                    f"instance {source_id!r} bbox {list(bbox)} exceeds frame "
                    f"{width}x{height}",
                    source="instances",
                    frame_id=spec.frame_id,
                    details={"instance_id": source_id, "bbox": list(bbox)},
                )
            if raw_mask.shape == (height, width):
                mask = np.asarray(raw_mask) > 0
            elif raw_mask.shape == (box_height, box_width):
                mask = np.zeros((height, width), dtype=bool)
                mask[y : y + box_height, x : x + box_width] = raw_mask > 0
            else:
                raise BusinessError(
                    "PF-003",
                    f"instance {source_id!r} mask shape {raw_mask.shape} is neither "
                    f"frame size {(height, width)} nor bbox size "
                    f"{(box_height, box_width)}",
                    source="instances",
                    frame_id=spec.frame_id,
                    details={"instance_id": source_id},
                )
        else:
            if raw_mask.shape != (height, width):
                raise BusinessError(
                    "PF-003",
                    f"instance {source_id!r} mask shape {raw_mask.shape} does not "
                    f"match frame {(height, width)}",
                    source="instances",
                    frame_id=spec.frame_id,
                    details={"instance_id": source_id},
                )
            mask = np.asarray(raw_mask) > 0
        if not np.any(mask):
            raise BusinessError(
                "PF-005",
                f"instance {source_id!r} has an empty effective mask",
                source="instances",
                frame_id=spec.frame_id,
                details={"instance_id": source_id},
            )
        instances.append(
            InstanceInput(
                source_instance_id=source_id,
                category=category,
                score=score,
                mask=mask,
                order=order,
                bbox=bbox,
            )
        )
    return instances


def load_frame_input(spec: FrameSpec, space: CategorySpace) -> FrameInput:
    """Read and validate one frame. Raises a frame-scoped ``BusinessError``."""

    probabilities = _load_semantic_probabilities(spec, space)
    height, width = probabilities.shape[:2]

    image_width, image_height = _read_image_size(
        spec.image_path, frame_id=spec.frame_id
    )
    if (image_width, image_height) != (width, height):
        raise BusinessError(
            "PF-004",
            f"frame image is {image_width}x{image_height} but semantic map is "
            f"{width}x{height}",
            source="semantic",
            frame_id=spec.frame_id,
            details={
                "image_size": [image_width, image_height],
                "semantic_size": [width, height],
            },
        )

    instances = _load_instances(spec, space, width, height)
    return FrameInput(
        spec=spec,
        width=width,
        height=height,
        probabilities=probabilities,
        instances=instances,
    )
