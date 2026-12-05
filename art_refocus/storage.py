"""Versioned local artifact cache for resumable refocus processing."""

from __future__ import annotations

import json
import os
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np

from .canonical import canonical_json, stable_hash
from .estimator import FrameRadiusResult, LayerRadiusEstimate
from .io_utils import atomic_save_npz, json_safe, read_json, write_json
from .refocus import RefocusResult


def _restore_nonfinite(value: Any) -> Any:
    if value is None:
        return float("nan")
    if isinstance(value, dict):
        return {key: _restore_nonfinite(item) for key, item in value.items()}
    if isinstance(value, list):
        return [_restore_nonfinite(item) for item in value]
    return value


@dataclass
class CacheStats:
    estimate_hits: int = 0
    estimate_misses: int = 0
    synthesis_hits: int = 0
    synthesis_misses: int = 0
    corrupt_records: int = 0

    def as_dict(self) -> dict[str, int]:
        return {
            "estimate_hits": self.estimate_hits,
            "estimate_misses": self.estimate_misses,
            "synthesis_hits": self.synthesis_hits,
            "synthesis_misses": self.synthesis_misses,
            "corrupt_records": self.corrupt_records,
        }


class ArtifactCache:
    def __init__(self, root: str | Path, *, enabled: bool = True) -> None:
        self.root = Path(root)
        self.objects_dir = self.root / "objects"
        self.index_path = self.root / "index.json"
        self.objects_dir.mkdir(parents=True, exist_ok=True)
        self.enabled = enabled
        self.stats = CacheStats()
        self.index: dict[str, Any] = {"schema_version": 1, "entries": {}}
        if self.index_path.exists():
            try:
                loaded = read_json(self.index_path)
                if isinstance(loaded, dict) and isinstance(loaded.get("entries"), dict):
                    self.index = loaded
            except Exception:
                self.index = {"schema_version": 1, "entries": {}}

    def key(self, namespace: str, specification: dict[str, Any]) -> str:
        return stable_hash({"namespace": namespace, "specification": specification})

    def _path(self, namespace: str, key: str) -> Path:
        return self.objects_dir / namespace / f"{key}.npz"

    def load(
        self, namespace: str, key: str, specification: dict[str, Any]
    ) -> dict[str, np.ndarray] | None:
        if not self.enabled:
            return None
        path = self._path(namespace, key)
        if not path.exists():
            return None
        try:
            with np.load(path, allow_pickle=False) as data:
                metadata_text = str(data["metadata_json"].item())
                metadata = json.loads(metadata_text)
                if metadata.get("key") != key:
                    raise ValueError("cache key metadata mismatch")
                if metadata.get("specification_fingerprint") != stable_hash(specification):
                    raise ValueError("cache specification fingerprint mismatch")
                return {name: np.asarray(data[name]) for name in data.files}
        except Exception:
            self.stats.corrupt_records += 1
            return None

    def save(
        self,
        namespace: str,
        key: str,
        specification: dict[str, Any],
        arrays: dict[str, np.ndarray],
        metadata: dict[str, Any],
    ) -> None:
        if not self.enabled:
            return
        payload: dict[str, np.ndarray] = dict(arrays)
        record_metadata = {
            **metadata,
            "key": key,
            "namespace": namespace,
            "specification": specification,
            "specification_fingerprint": stable_hash(specification),
        }
        payload["metadata_json"] = np.asarray(canonical_json(json_safe(record_metadata)))
        path = self._path(namespace, key)
        atomic_save_npz(path, **payload)
        self.index["entries"][key] = {
            "namespace": namespace,
            "file": str(path.relative_to(self.root)),
            "metadata": metadata,
        }
        write_json(self.index_path, self.index)

    def save_estimate(
        self,
        key: str,
        specification: dict[str, Any],
        result: FrameRadiusResult,
    ) -> None:
        layer_indices = np.asarray(
            [layer.layer_index for layer in result.layers], dtype=np.int32
        )
        arrays = {
            "frame_id": np.asarray(result.frame_id, dtype=np.int64),
            "mask_version": np.asarray(result.mask_version),
            "focus_depth": np.asarray(result.focus_depth, dtype=np.float64),
            "layer_indices": layer_indices,
            "raw_radii": np.asarray(
                [layer.raw_radius for layer in result.layers], dtype=np.float64
            ),
            "radii": np.asarray([layer.radius for layer in result.layers], dtype=np.float64),
            "synthesis_radii": np.asarray(
                [layer.synthesis_radius for layer in result.layers], dtype=np.float64
            ),
            "truth": np.asarray([layer.truth for layer in result.layers], dtype=np.float64),
            "applied": np.asarray(
                [np.nan if layer.applied is None else layer.applied for layer in result.layers],
                dtype=np.float64,
            ),
            "bias": np.asarray([layer.bias for layer in result.layers], dtype=np.float64),
            "reliable": np.asarray([layer.reliable for layer in result.layers], dtype=bool),
            "fallback_used": np.asarray(
                [layer.fallback_used for layer in result.layers], dtype=bool
            ),
            "features": np.stack([layer.features for layer in result.layers], axis=0),
            "families": np.asarray(
                [layer.calibration_family for layer in result.layers], dtype="U24"
            ),
        }
        # JSON cannot serialize NaN with allow_nan=False; reasons are plain strings.
        reasons = [
            None if layer.reason is None else str(layer.reason) for layer in result.layers
        ]
        metadata = {
            "frame_id": result.frame_id,
            "mask_version": result.mask_version,
            "reasons": reasons,
        }
        self.save("estimate", key, specification, arrays, metadata)

    def load_estimate(
        self, key: str, specification: dict[str, Any]
    ) -> FrameRadiusResult | None:
        arrays = self.load("estimate", key, specification)
        if arrays is None:
            return None
        try:
            metadata = json.loads(str(arrays["metadata_json"].item()))
            reasons = metadata.get("reasons", [])
            layers = []
            for index, layer_index in enumerate(arrays["layer_indices"]):
                applied_value = float(arrays["applied"][index])
                layers.append(
                    LayerRadiusEstimate(
                        layer_index=int(layer_index),
                        raw_radius=float(arrays["raw_radii"][index]),
                        radius=float(arrays["radii"][index]),
                        synthesis_radius=float(arrays["synthesis_radii"][index]),
                        truth=float(arrays["truth"][index]),
                        applied=None if not np.isfinite(applied_value) else applied_value,
                        bias=float(arrays["bias"][index]),
                        reliable=bool(arrays["reliable"][index]),
                        fallback_used=bool(arrays["fallback_used"][index]),
                        reason=reasons[index] if index < len(reasons) else None,
                        features=np.asarray(arrays["features"][index], dtype=np.float64),
                        calibration_family=str(arrays["families"][index]),
                    )
                )
            return FrameRadiusResult(
                frame_id=int(arrays["frame_id"]),
                mask_version=str(arrays["mask_version"].item()),
                focus_depth=float(arrays["focus_depth"]),
                layers=tuple(layers),
            )
        except Exception:
            self.stats.corrupt_records += 1
            return None

    def save_refocus(
        self,
        key: str,
        specification: dict[str, Any],
        result: RefocusResult,
    ) -> None:
        arrays = result.as_arrays()
        metadata = {
            "frame_id": result.frame_id,
            "focus_id": result.focus_id,
            "mask_version": result.mask_version,
            "metrics": result.metrics,
        }
        self.save("refocus", key, specification, arrays, metadata)

    def load_refocus(
        self, key: str, specification: dict[str, Any]
    ) -> RefocusResult | None:
        arrays = self.load("refocus", key, specification)
        if arrays is None:
            return None
        try:
            metadata = json.loads(str(arrays["metadata_json"].item()))
            return RefocusResult(
                frame_id=int(arrays["frame_id"]),
                focus_id=str(arrays["focus_id"].item()),
                focus_depth=float(arrays["focus_depth"]),
                target_layer=int(arrays["target_layer"]),
                image=np.asarray(arrays["image"], dtype=np.float32),
                layer_weights=np.asarray(arrays["layer_weights"], dtype=np.float32),
                transition_mask=np.asarray(arrays["transition_mask"], dtype=np.float32),
                desired_sigma=np.asarray(arrays["desired_sigma"], dtype=np.float32),
                disk_radius=np.asarray(arrays["disk_radius"], dtype=np.float32),
                metrics=_restore_nonfinite(metadata["metrics"]),
                mask_version=str(arrays["mask_version"].item()),
                synthesis_version=str(arrays["synthesis_version"].item()),
            )
        except Exception:
            self.stats.corrupt_records += 1
            return None

    def list_objects(self) -> list[dict[str, Any]]:
        entries = []
        for key, value in sorted(self.index.get("entries", {}).items()):
            path = self.root / value["file"]
            entries.append(
                {
                    "key": key,
                    "namespace": value.get("namespace"),
                    "file": value["file"],
                    "exists": path.exists(),
                    "metadata": value.get("metadata", {}),
                }
            )
        return entries

