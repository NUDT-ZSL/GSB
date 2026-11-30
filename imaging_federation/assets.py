from __future__ import annotations

import json
import math
from collections import OrderedDict
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterable, Mapping

import numpy as np

from .errors import AssetError, ConfigurationError, ShardValidationError
from .model import PARAMETER_ORDER


@dataclass(frozen=True)
class ShardSegment:
    node_id: str
    parameter: str
    start: int
    end: int

    @property
    def element_count(self) -> int:
        return self.end - self.start


@dataclass
class GradientRound:
    round_index: int
    gradients: OrderedDict[str, np.ndarray]
    segments: dict[str, tuple[ShardSegment, ...]]
    source_path: Path


@dataclass
class TaskAssets:
    model_spec: dict[str, Any]
    manifest: dict[str, Any]
    model_spec_path: Path
    manifest_path: Path
    dataset_path: Path
    rounds: list[GradientRound]
    parameters: OrderedDict[str, np.ndarray]
    train_images: np.ndarray
    train_labels: np.ndarray
    validation_images: np.ndarray
    validation_labels: np.ndarray
    learning_rate: float
    seed: int
    float_bytes: int
    node_ids: tuple[str, ...]

    @property
    def parameter_shapes(self) -> OrderedDict[str, tuple[int, ...]]:
        return OrderedDict(
            (name, tuple(int(value) for value in self.model_spec["parameter_shapes"][name]))
            for name in PARAMETER_ORDER
        )


def _read_json(path: Path) -> dict[str, Any]:
    try:
        with path.open("r", encoding="utf-8") as handle:
            value = json.load(handle)
    except FileNotFoundError as exc:
        raise AssetError(f"asset file not found: {path}") from exc
    except json.JSONDecodeError as exc:
        raise AssetError(f"invalid JSON in {path}: {exc}") from exc
    if not isinstance(value, dict):
        raise AssetError(f"expected a JSON object in {path}")
    return value


def _parameter_shapes(model_spec: Mapping[str, Any]) -> OrderedDict[str, tuple[int, ...]]:
    parameter_specs = model_spec.get("parameters")
    if not isinstance(parameter_specs, list) or not parameter_specs:
        raise AssetError("model spec must contain a non-empty 'parameters' list")

    names: list[str] = []
    shapes: OrderedDict[str, tuple[int, ...]] = OrderedDict()
    for index, parameter in enumerate(parameter_specs):
        if not isinstance(parameter, dict):
            raise AssetError(f"model parameter entry {index} must be an object")
        name = parameter.get("name")
        shape = parameter.get("shape")
        if not isinstance(name, str) or not name:
            raise AssetError(f"model parameter entry {index} has no valid name")
        if name in shapes:
            raise AssetError(f"model parameter '{name}' is declared more than once")
        if not isinstance(shape, list) or not shape:
            raise AssetError(f"model parameter '{name}' has no valid shape")
        normalized_shape: list[int] = []
        for dimension in shape:
            if isinstance(dimension, bool) or not isinstance(dimension, int) or dimension <= 0:
                raise AssetError(
                    f"model parameter '{name}' has invalid shape dimension {dimension!r}"
                )
            normalized_shape.append(dimension)
        names.append(name)
        shapes[name] = tuple(normalized_shape)

    if tuple(names) != PARAMETER_ORDER:
        raise AssetError(
            "model parameter order does not match the supported small segmentation network",
            details={
                "expected_order": list(PARAMETER_ORDER),
                "actual_order": names,
            },
        )
    return shapes


def _load_dataset(
    path: Path,
    shapes: Mapping[str, tuple[int, ...]],
    model_spec: Mapping[str, Any],
) -> tuple[
    OrderedDict[str, np.ndarray],
    np.ndarray,
    np.ndarray,
    np.ndarray,
    np.ndarray,
    float,
    int,
]:
    try:
        data = np.load(path, allow_pickle=False)
    except FileNotFoundError as exc:
        raise AssetError(f"dataset file not found: {path}") from exc
    except Exception as exc:
        raise AssetError(f"could not read dataset file {path}: {exc}") from exc

    required = (
        "train_images",
        "train_labels",
        "validation_images",
        "validation_labels",
        "learning_rate",
        "seed",
    )
    missing = [key for key in required if key not in data]
    if missing:
        raise AssetError(
            f"dataset file {path} is missing required arrays",
            details={"missing": missing},
        )

    parameters: OrderedDict[str, np.ndarray] = OrderedDict()
    for name, shape in shapes.items():
        key = f"initial::{name}"
        if key not in data:
            raise AssetError(
                f"dataset file is missing initial values for parameter '{name}'",
                details={"parameter": name, "array_key": key},
            )
        values = np.asarray(data[key], dtype=np.float64)
        if values.shape != shape:
            raise AssetError(
                f"parameter '{name}' initial shape {list(values.shape)} does not match "
                f"model shape {list(shape)}",
                details={"parameter": name, "expected_shape": list(shape)},
            )
        if not np.all(np.isfinite(values)):
            raise AssetError(f"parameter '{name}' initial values contain NaN or infinity")
        parameters[name] = values.copy()

    input_spec = model_spec.get("input", {})
    channels = int(input_spec.get("channels", 0))
    height = int(input_spec.get("height", 0))
    width = int(input_spec.get("width", 0))
    if min(channels, height, width) <= 0:
        raise AssetError("model spec input must define positive channels, height, and width")

    train_images = np.asarray(data["train_images"], dtype=np.float64)
    train_labels = np.asarray(data["train_labels"], dtype=np.int64)
    validation_images = np.asarray(data["validation_images"], dtype=np.float64)
    validation_labels = np.asarray(data["validation_labels"], dtype=np.int64)

    expected_image_tail = (channels, height, width)
    for name, images, labels in (
        ("train", train_images, train_labels),
        ("validation", validation_images, validation_labels),
    ):
        if images.ndim != 4 or images.shape[1:] != expected_image_tail:
            raise AssetError(
                f"{name} images have shape {list(images.shape)}, expected "
                f"[N, {channels}, {height}, {width}]"
            )
        if labels.shape != (images.shape[0], height, width):
            raise AssetError(
                f"{name} labels have shape {list(labels.shape)}, expected "
                f"[{images.shape[0]}, {height}, {width}]"
            )
        if images.shape[0] == 0:
            raise AssetError(f"{name} dataset is empty")
        if not np.all(np.isfinite(images)):
            raise AssetError(f"{name} images contain NaN or infinity")

    learning_rate = float(np.asarray(data["learning_rate"]).reshape(()).item())
    seed = int(np.asarray(data["seed"]).reshape(()).item())
    if not math.isfinite(learning_rate) or learning_rate <= 0.0:
        raise AssetError("dataset learning_rate must be a positive finite number")
    return (
        parameters,
        train_images,
        train_labels,
        validation_images,
        validation_labels,
        learning_rate,
        seed,
    )


def _shape_from_json(value: Any, context: str) -> tuple[int, ...]:
    if not isinstance(value, list) or not value:
        raise ShardValidationError(f"{context} has no valid shape")
    normalized: list[int] = []
    for dimension in value:
        if isinstance(dimension, bool) or not isinstance(dimension, int) or dimension <= 0:
            raise ShardValidationError(f"{context} has invalid shape {value!r}")
        normalized.append(dimension)
    return tuple(normalized)


def _validate_round(
    round_spec: Mapping[str, Any],
    round_path: Path,
    shapes: Mapping[str, tuple[int, ...]],
    float_bytes: int,
    declared_node_ids: tuple[str, ...],
) -> GradientRound:
    round_index_value = round_spec.get("round_index", 0)
    if isinstance(round_index_value, bool) or not isinstance(round_index_value, int):
        raise ShardValidationError("gradient round must have an integer round_index")
    round_index = int(round_index_value)
    if round_index <= 0:
        raise ShardValidationError("gradient round must have a positive round_index")

    try:
        archive = np.load(round_path, allow_pickle=False)
    except FileNotFoundError as exc:
        raise ShardValidationError(
            f"gradient round {round_index}: shard file not found: {round_path}"
        ) from exc
    except Exception as exc:
        raise ShardValidationError(
            f"gradient round {round_index}: could not read shard file {round_path}: {exc}"
        ) from exc

    raw_shards = round_spec.get("shards")
    if not isinstance(raw_shards, list) or not raw_shards:
        raise ShardValidationError(
            f"gradient round {round_index}: 'shards' must be a non-empty list"
        )

    issues: list[str] = []
    segments_by_parameter: dict[str, list[ShardSegment]] = {
        name: [] for name in shapes
    }
    arrays_by_parameter: dict[str, list[tuple[ShardSegment, np.ndarray]]] = {
        name: [] for name in shapes
    }
    seen_array_keys: set[str] = set()
    all_node_ids: set[str] = set()

    for shard_index, shard in enumerate(raw_shards):
        context = f"gradient round {round_index}, shard entry {shard_index}"
        if not isinstance(shard, dict):
            issues.append(f"{context}: shard must be an object")
            continue
        node_id = shard.get("node_id")
        parameter = shard.get("parameter")
        if not isinstance(node_id, str) or not node_id:
            issues.append(f"{context}: missing node_id")
            node_label = "<missing-node>"
        else:
            node_label = node_id
            all_node_ids.add(node_id)
        if not isinstance(parameter, str) or not parameter:
            issues.append(f"{context}: node '{node_label}' has no parameter name")
            continue
        if parameter not in shapes:
            issues.append(
                f"{context}: node '{node_label}' references unknown parameter '{parameter}'"
            )
            continue

        expected_shape = shapes[parameter]
        declared_shape = shard.get("shape")
        if declared_shape is not None:
            try:
                parsed_shape = _shape_from_json(
                    declared_shape,
                    f"gradient round {round_index}, parameter '{parameter}', node '{node_label}'",
                )
            except ShardValidationError as exc:
                issues.append(str(exc))
                parsed_shape = None
            if parsed_shape is not None and parsed_shape != expected_shape:
                issues.append(
                    f"gradient round {round_index}: parameter '{parameter}', node "
                    f"'{node_label}' declares shape {list(parsed_shape)} but model shape is "
                    f"{list(expected_shape)}"
                )

        start = shard.get("start")
        end = shard.get("end")
        if (
            isinstance(start, bool)
            or isinstance(end, bool)
            or not isinstance(start, int)
            or not isinstance(end, int)
        ):
            issues.append(
                f"gradient round {round_index}: parameter '{parameter}', node "
                f"'{node_label}' must declare integer start and end offsets"
            )
            continue
        element_count = int(np.prod(expected_shape))
        if not (0 <= start < end <= element_count):
            issues.append(
                f"gradient round {round_index}: parameter '{parameter}', node "
                f"'{node_label}' range [{start}, {end}) is outside [0, {element_count})"
            )
            continue

        array_key = shard.get("array")
        if not isinstance(array_key, str) or not array_key:
            issues.append(
                f"gradient round {round_index}: parameter '{parameter}', node "
                f"'{node_label}' has no array key"
            )
            continue
        if array_key in seen_array_keys:
            issues.append(
                f"gradient round {round_index}: parameter '{parameter}', node "
                f"'{node_label}' reuses array key '{array_key}'"
            )
            continue
        seen_array_keys.add(array_key)
        if array_key not in archive:
            issues.append(
                f"gradient round {round_index}: parameter '{parameter}', node "
                f"'{node_label}' array '{array_key}' is missing from {round_path.name}"
            )
            continue

        values = np.asarray(archive[array_key])
        if values.size != end - start:
            issues.append(
                f"gradient round {round_index}: parameter '{parameter}', node "
                f"'{node_label}' has {values.size} values for range [{start}, {end})"
            )
            continue
        if values.ndim != 1:
            issues.append(
                f"gradient round {round_index}: parameter '{parameter}', node "
                f"'{node_label}' shard array '{array_key}' has shape "
                f"{list(values.shape)}; shard payloads must be flat arrays"
            )
            continue
        if not np.all(np.isfinite(values)):
            issues.append(
                f"gradient round {round_index}: parameter '{parameter}', node "
                f"'{node_label}' contains NaN or infinity"
            )
            continue

        segment = ShardSegment(
            node_id=node_id,
            parameter=parameter,
            start=start,
            end=end,
        )
        segments_by_parameter[parameter].append(segment)
        arrays_by_parameter[parameter].append(
            (segment, np.asarray(values, dtype=np.float64).reshape(-1))
        )

    revealed_node_ids = sorted(set(declared_node_ids) | all_node_ids)
    for parameter, expected_shape in shapes.items():
        element_count = int(np.prod(expected_shape))
        segments = sorted(
            segments_by_parameter[parameter], key=lambda item: (item.start, item.end)
        )
        cursor = 0
        previous: ShardSegment | None = None
        for segment in segments:
            if segment.start > cursor:
                issues.append(
                    f"gradient round {round_index}: parameter '{parameter}' is missing "
                    f"flat range [{cursor}, {segment.start}) across nodes "
                    f"{revealed_node_ids or ['<none>']}"
                )
            if segment.start < cursor and previous is not None:
                issues.append(
                    f"gradient round {round_index}: parameter '{parameter}' overlap "
                    f"between node '{previous.node_id}' shard [{previous.start}, "
                    f"{previous.end}) and node '{segment.node_id}' shard "
                    f"[{segment.start}, {segment.end})"
                )
            cursor = max(cursor, segment.end)
            previous = segment
        if cursor < element_count:
            issues.append(
                f"gradient round {round_index}: parameter '{parameter}' is missing "
                f"flat range [{cursor}, {element_count}) across nodes "
                f"{revealed_node_ids or ['<none>']}"
            )

    if issues:
        raise ShardValidationError(
            f"gradient shard validation failed for round {round_index}",
            details={"round_index": round_index, "issues": issues},
        )

    gradients: OrderedDict[str, np.ndarray] = OrderedDict()
    normalized_segments: dict[str, tuple[ShardSegment, ...]] = {}
    for parameter, shape in shapes.items():
        element_count = int(np.prod(shape))
        assembled = np.empty(element_count, dtype=np.float64)
        filled = np.zeros(element_count, dtype=bool)
        for segment, values in arrays_by_parameter[parameter]:
            assembled[segment.start : segment.end] = values
            filled[segment.start : segment.end] = True
        if not np.all(filled):
            raise ShardValidationError(
                f"gradient round {round_index}: parameter '{parameter}' has uncovered "
                f"elements after assembly",
                details={"parameter": parameter, "round_index": round_index},
            )
        gradients[parameter] = assembled.reshape(shape)
        normalized_segments[parameter] = tuple(
            sorted(segments_by_parameter[parameter], key=lambda item: item.start)
        )

    return GradientRound(
        round_index=round_index,
        gradients=gradients,
        segments=normalized_segments,
        source_path=round_path,
    )


def load_task_assets(
    model_spec_path: str | Path,
    manifest_path: str | Path,
    dataset_path: str | Path,
    *,
    rounds: int | None = None,
    seed: int | None = None,
) -> TaskAssets:
    model_path = Path(model_spec_path).expanduser().resolve()
    manifest_file = Path(manifest_path).expanduser().resolve()
    dataset_file = Path(dataset_path).expanduser().resolve()

    model_spec = _read_json(model_path)
    manifest = _read_json(manifest_file)
    shapes = _parameter_shapes(model_spec)
    model_spec["parameter_shapes"] = {
        name: list(shape) for name, shape in shapes.items()
    }

    (
        parameters,
        train_images,
        train_labels,
        validation_images,
        validation_labels,
        learning_rate,
        dataset_seed,
    ) = _load_dataset(dataset_file, shapes, model_spec)

    manifest_seed = manifest.get("seed")
    if isinstance(manifest_seed, bool) or not isinstance(manifest_seed, int):
        raise AssetError("gradient manifest must contain an integer seed")
    if seed is not None and int(seed) != int(dataset_seed):
        raise ConfigurationError(
            f"requested seed {seed} does not match local dataset seed {dataset_seed}"
        )
    if int(manifest_seed) != int(dataset_seed):
        raise AssetError(
            f"gradient manifest seed {manifest_seed} does not match dataset seed "
            f"{dataset_seed}"
        )

    raw_rounds = manifest.get("rounds")
    if not isinstance(raw_rounds, list) or not raw_rounds:
        raise AssetError("gradient manifest must contain a non-empty 'rounds' list")
    requested_rounds = len(raw_rounds) if rounds is None else int(rounds)
    if requested_rounds <= 0:
        raise ConfigurationError("rounds must be a positive integer")
    if requested_rounds > len(raw_rounds):
        raise ConfigurationError(
            f"requested {requested_rounds} rounds but only {len(raw_rounds)} gradient "
            "rounds are available",
            details={"available_rounds": len(raw_rounds)},
        )

    float_bytes = manifest.get("uncompressed_float_bytes", 4)
    if isinstance(float_bytes, bool) or not isinstance(float_bytes, int) or float_bytes <= 0:
        raise AssetError("manifest uncompressed_float_bytes must be a positive integer")

    raw_node_ids = manifest.get("nodes", [])
    if not isinstance(raw_node_ids, list) or not all(
        isinstance(node_id, str) and node_id for node_id in raw_node_ids
    ):
        raise AssetError("manifest 'nodes' must be a list of non-empty node identifiers")
    declared_node_ids = tuple(str(node_id) for node_id in raw_node_ids)

    loaded_rounds: list[GradientRound] = []
    round_indices: set[int] = set()
    node_ids: set[str] = set()
    for raw_round in raw_rounds[:requested_rounds]:
        if not isinstance(raw_round, dict):
            raise AssetError("every gradient round entry must be an object")
        round_file_value = raw_round.get("file")
        if not isinstance(round_file_value, str) or not round_file_value:
            raise AssetError("gradient round entry has no shard file")
        round_file = (manifest_file.parent / round_file_value).resolve()
        loaded = _validate_round(
            raw_round,
            round_file,
            shapes,
            float_bytes,
            declared_node_ids,
        )
        if loaded.round_index in round_indices:
            raise ShardValidationError(
                f"gradient round index {loaded.round_index} appears more than once"
            )
        round_indices.add(loaded.round_index)
        for segments in loaded.segments.values():
            node_ids.update(segment.node_id for segment in segments)
        loaded_rounds.append(loaded)

    loaded_rounds.sort(key=lambda item: item.round_index)
    return TaskAssets(
        model_spec=model_spec,
        manifest=manifest,
        model_spec_path=model_path,
        manifest_path=manifest_file,
        dataset_path=dataset_file,
        rounds=loaded_rounds,
        parameters=parameters,
        train_images=train_images,
        train_labels=train_labels,
        validation_images=validation_images,
        validation_labels=validation_labels,
        learning_rate=learning_rate,
        seed=dataset_seed,
        float_bytes=float_bytes,
        node_ids=tuple(sorted(node_ids)),
    )


def referenced_asset_paths(
    model_spec_path: Path,
    manifest_path: Path,
    dataset_path: Path,
    rounds: int | None = None,
) -> Iterable[Path]:
    yield model_spec_path.resolve()
    yield manifest_path.resolve()
    yield dataset_path.resolve()
    manifest = _read_json(manifest_path.resolve())
    raw_rounds = manifest.get("rounds", [])
    if not isinstance(raw_rounds, list):
        return
    selected = raw_rounds if rounds is None else raw_rounds[: int(rounds)]
    for raw_round in selected:
        if isinstance(raw_round, dict) and isinstance(raw_round.get("file"), str):
            yield (manifest_path.resolve().parent / raw_round["file"]).resolve()
