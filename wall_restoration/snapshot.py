from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np

from .contrast import measure_damage_contrast
from .errors import SnapshotError, SnapshotStaleError
from .fusion import FusionResult
from .gamut import map_lossless_gamut
from .image_io import write_png
from .params import MappingParams
from .pipeline import PipelineResult
from .quantization import QuantizationResult
from .sample import CLASS_NAMES, LayerSet, validate_layers


SNAPSHOT_FORMAT = 1


def parameter_version_id(params: MappingParams, seed: int, height: int, width: int) -> str:
    payload = params.version_payload(seed, height, width)
    canonical = json.dumps(payload, ensure_ascii=True, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()[:20]


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as file_handle:
        for block in iter(lambda: file_handle.read(65536), b""):
            digest.update(block)
    return digest.hexdigest()


def _write_json(path: Path, payload: dict[str, Any]) -> None:
    path.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )


def _level_palette(levels: int) -> np.ndarray:
    if levels <= 0:
        raise ValueError("levels must be positive.")
    fraction = np.linspace(0.0, 1.0, levels, dtype=np.float64)
    red = 35.0 + 205.0 * fraction
    green = 82.0 + 132.0 * np.sin(np.pi * fraction)
    blue = 132.0 - 96.0 * fraction
    return np.stack((red, green, blue), axis=-1)


def level_map_rgb(level_map: np.ndarray, levels: int) -> np.ndarray:
    palette = _level_palette(levels)
    rgb = np.full((*level_map.shape, 3), (226, 223, 214), dtype=np.uint8)
    damaged = level_map >= 0
    rgb[damaged] = palette[np.clip(level_map[damaged], 0, levels - 1)].astype(np.uint8)
    return rgb


def _snapshot_arrays(result: PipelineResult) -> dict[str, np.ndarray]:
    return {
        "fused_rgb": result.fusion.fused_rgb,
        "region_class": result.fusion.region_class,
        "enhanced_rgb": result.quantization.enhanced_rgb,
        "quantized_rgb": result.quantization.quantized_rgb,
        "level_map": result.quantization.level_map,
        "level_counts": result.quantization.level_counts,
        "boundaries": result.quantization.boundaries,
        "stretched_lightness": result.quantization.stretched_lightness,
        "lower_bound": result.quantization.lower_bound,
        "upper_bound": result.quantization.upper_bound,
        "level_center": result.quantization.level_center,
    }


def commit_snapshot(snapshot_dir: str | Path, result: PipelineResult) -> dict[str, Any]:
    directory = Path(snapshot_dir)
    directory.mkdir(parents=True, exist_ok=True)
    height, width = result.layers.shape
    version_id = parameter_version_id(result.params, result.seed, height, width)
    arrays = _snapshot_arrays(result)
    array_path = directory / "quantization_arrays.npz"
    np.savez_compressed(array_path, **arrays)
    write_png(directory / "quantized_rgb.png", result.quantization.quantized_rgb)
    write_png(
        directory / "quantized_levels.png",
        level_map_rgb(result.quantization.level_map, result.params.levels),
    )
    params_payload: dict[str, Any] = {
        "format": SNAPSHOT_FORMAT,
        "version_id": version_id,
        "version_payload": result.params.version_payload(result.seed, height, width),
        "parameters": result.params.to_dict(),
        "seed": result.seed,
        "height": height,
        "width": width,
        "status": "committed",
        "stage": "quantization_complete",
    }
    _write_json(directory / "params.json", params_payload)
    manifest = {
        "format": SNAPSHOT_FORMAT,
        "version_id": version_id,
        "status": "committed",
        "stage": "quantization_complete",
        "parameters": result.params.to_dict(),
        "seed": int(result.seed),
        "height": int(height),
        "width": int(width),
        "files": {
            "parameters": "params.json",
            "quantization_arrays": "quantization_arrays.npz",
            "quantized_rgb_png": "quantized_rgb.png",
            "quantized_levels_png": "quantized_levels.png",
        },
        "sha256": {
            "params.json": _sha256(directory / "params.json"),
            "quantization_arrays.npz": _sha256(array_path),
            "quantized_rgb.png": _sha256(directory / "quantized_rgb.png"),
            "quantized_levels.png": _sha256(directory / "quantized_levels.png"),
        },
    }
    _write_json(directory / "manifest.json", manifest)
    return manifest


@dataclass(frozen=True)
class LoadedSnapshot:
    version_id: str
    params: MappingParams
    seed: int
    arrays: dict[str, np.ndarray]
    manifest: dict[str, Any]


def load_snapshot(
    snapshot_dir: str | Path,
    current_params: MappingParams,
    seed: int,
    height: int,
    width: int,
) -> LoadedSnapshot:
    directory = Path(snapshot_dir)
    params_path = directory / "params.json"
    manifest_path = directory / "manifest.json"
    array_path = directory / "quantization_arrays.npz"
    if not params_path.exists() or not manifest_path.exists() or not array_path.exists():
        raise SnapshotError("The committed snapshot is incomplete.")
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    persisted = json.loads(params_path.read_text(encoding="utf-8"))
    loaded_version = str(persisted.get("version_id", ""))
    current_version = parameter_version_id(current_params, seed, height, width)
    if loaded_version != current_version:
        raise SnapshotStaleError(loaded_version, current_version)
    if manifest.get("status") != "committed":
        raise SnapshotError("The snapshot was not committed.")
    for relative_path, expected_hash in manifest.get("sha256", {}).items():
        candidate = directory / relative_path
        if not candidate.exists() or _sha256(candidate) != expected_hash:
            raise SnapshotError(f"Snapshot checksum verification failed for {relative_path}.")
    with np.load(array_path, allow_pickle=False) as loaded:
        arrays = {name: loaded[name].copy() for name in loaded.files}
    persisted_params = MappingParams.from_dict(persisted.get("parameters", {}))
    if persisted_params.to_dict() != current_params.to_dict():
        raise SnapshotStaleError(loaded_version, current_version)
    return LoadedSnapshot(
        version_id=loaded_version,
        params=persisted_params,
        seed=int(persisted["seed"]),
        arrays=arrays,
        manifest=manifest,
    )


def resume_pipeline(
    snapshot: LoadedSnapshot,
    layers: LayerSet,
    params: MappingParams,
) -> PipelineResult:
    validate_layers(
        layers.base,
        layers.retouch,
        layers.damage,
        layers.damage_mask,
        layers.category_labels,
    )
    fused = snapshot.arrays["fused_rgb"].astype(np.uint8)
    region_class = snapshot.arrays["region_class"].astype(np.uint8)
    counts = np.bincount(region_class.ravel(), minlength=4)
    pixel_counts = {
        CLASS_NAMES[index]: int(counts[index])
        for index in range(4)
    }
    pixel_counts["total"] = int(region_class.size)
    fusion = FusionResult(
        fused_rgb=fused,
        region_class=region_class,
        pixel_counts=pixel_counts,
        opacity=params.opacity,
    )
    quantization = QuantizationResult(
        enhanced_rgb=snapshot.arrays["enhanced_rgb"].astype(np.uint8),
        quantized_rgb=snapshot.arrays["quantized_rgb"].astype(np.uint8),
        level_map=snapshot.arrays["level_map"].astype(np.int16),
        level_counts=snapshot.arrays["level_counts"].astype(np.int64),
        boundaries=snapshot.arrays["boundaries"].astype(np.float64),
        stretched_lightness=snapshot.arrays["stretched_lightness"].astype(np.float64),
        lower_bound=snapshot.arrays["lower_bound"].astype(np.float64),
        upper_bound=snapshot.arrays["upper_bound"].astype(np.float64),
        level_center=snapshot.arrays["level_center"].astype(np.float64),
        emphasis=params.emphasis,
        levels=params.levels,
    )
    gamut = map_lossless_gamut(fused, region_class, params)
    contrast = measure_damage_contrast(
        quantization.enhanced_rgb,
        quantization.quantized_rgb,
        region_class,
        window=params.window,
        low_contrast_threshold=params.low_contrast_threshold,
    )
    return PipelineResult(
        seed=snapshot.seed,
        layers=layers,
        params=params,
        fusion=fusion,
        quantization=quantization,
        gamut=gamut,
        contrast=contrast,
    )
