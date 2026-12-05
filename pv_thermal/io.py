from __future__ import annotations

import json
import re
from pathlib import Path

import numpy as np

from .types import SequenceBundle


def _safe_name(value: str) -> str:
    return re.sub(r"[^A-Za-z0-9_.-]+", "_", value)


def _bbox(mask: np.ndarray) -> list[int] | None:
    ys, xs = np.nonzero(mask)
    if xs.size == 0:
        return None
    return [int(xs.min()), int(ys.min()), int(xs.max()), int(ys.max())]


def save_bundle(bundle: SequenceBundle, output_dir: str | Path) -> dict:
    """Persist all frame arrays plus a human-readable manifest."""

    out = Path(output_dir)
    out.mkdir(parents=True, exist_ok=True)
    arrays: dict[str, np.ndarray] = {}
    manifest_frames: list[dict] = []

    for frame in bundle.frames:
        prefix = f"{_safe_name(frame.component_id)}_f{frame.frame_index:04d}"
        arrays[f"{prefix}_raw_c"] = frame.raw_c
        arrays[f"{prefix}_raw_mk"] = frame.raw_mk
        arrays[f"{prefix}_gain_truth"] = frame.gain_truth
        arrays[f"{prefix}_shadow_truth"] = frame.shadow_truth
        arrays[f"{prefix}_shadow_annotation"] = frame.shadow_annotation
        manifest_frames.append(
            {
                "component_id": frame.component_id,
                "frame_index": frame.frame_index,
                "array_prefix": prefix,
                "power_kw": frame.power_kw,
                "vignette_peak_truth": frame.vignette_peak_truth,
                "vignette_offset_truth": list(frame.vignette_offset_truth),
                "shadow_drop_truth_c": frame.shadow_drop_truth_c,
                "shadow_angle_truth_deg": frame.shadow_angle_truth_deg,
                "shadow_bbox": _bbox(frame.shadow_truth),
                "shadow_annotation_bbox": _bbox(frame.shadow_annotation),
                "annotation_mismatch": frame.annotation_mismatch,
                "zero_frame": frame.zero_frame,
                "metadata": frame.metadata,
            }
        )

    np.savez_compressed(out / "frames.npz", **arrays)
    manifest = {
        "seed": bundle.seed,
        "component_ids": bundle.component_ids,
        "frame_count": len(bundle.frames),
        "height": int(bundle.frames[0].raw_c.shape[0]),
        "width": int(bundle.frames[0].raw_c.shape[1]),
        "units": {
            "raw_c": "float32 Celsius",
            "raw_mk": "int32 millikelvin, 1 C = 1000 mK",
            "gain_truth": "float32 multiplicative detector gain",
            "shadow_truth": "bool physical array-shadow band",
            "shadow_annotation": "bool frame annotation; may be perturbed by anomaly injection",
        },
        "frames": manifest_frames,
    }
    (out / "manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2, default=_json_default),
        encoding="utf-8",
    )
    return manifest


def _json_default(value):
    if isinstance(value, np.generic):
        return value.item()
    if isinstance(value, np.ndarray):
        return value.tolist()
    raise TypeError(f"not JSON serializable: {type(value)!r}")
