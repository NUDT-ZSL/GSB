from __future__ import annotations

import json
import os
import shutil
import tempfile
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import numpy as np
from PIL import Image

from .analysis import (
    HALO_ALLOWED_RADIUS_PX,
    HALO_STRENGTH_THRESHOLD,
    ORDER_COLOR_TOLERANCE,
    ORDER_LUMINANCE_TOLERANCE,
    SPILL_ALPHA_THRESHOLD,
    SPILL_RGB_THRESHOLD,
    TEXT_CONTRAST_THRESHOLD,
)
from .compositor import CompositeResult
from .model import ChapterProject
from .utils import (
    array_digest,
    bytes_digest,
    canonical_json,
    file_digest,
    flatten_preview,
    jsonable,
    rgba_to_uint8,
    to_mask_image,
    to_rgba_image,
    write_json,
    write_json_atomic,
)


SNAPSHOT_SCHEMA = "chapter-studio-snapshot/v1"
INDEX_SCHEMA = "chapter-studio-index/v1"


@dataclass
class SnapshotWriteResult:
    version: int
    snapshot_id: str
    path: Path
    fingerprint: str
    created: bool

    def public_dict(self, out_dir: Path) -> dict[str, Any]:
        return {
            "version": self.version,
            "snapshot_id": self.snapshot_id,
            "path": str(self.path.relative_to(out_dir)),
            "fingerprint": self.fingerprint,
            "created": self.created,
        }


def _compositing_parameters() -> dict[str, Any]:
    return {
        "representation": "premultiplied_alpha_float32",
        "starting_state": [0.0, 0.0, 0.0, 0.0],
        "source_over": "W3C alpha compositing",
        "blend_functions": {
            "normal": "Cs",
            "multiply": "Cb * Cs",
            "screen": "Cb + Cs - Cb*Cs",
            "add": "min(1, Cb + Cs)",
        },
        "opacity_weighting": "layer_alpha * layer_opacity",
        "ledger_contribution": "premultiplied state delta after clamping",
        "ledger_weighted_source": "[RGB * effective_alpha, effective_alpha]",
        "analysis": {
            "halo_allowed_radius_px": HALO_ALLOWED_RADIUS_PX,
            "halo_strength_threshold": HALO_STRENGTH_THRESHOLD,
            "spill_rgb_threshold": SPILL_RGB_THRESHOLD,
            "spill_alpha_threshold": SPILL_ALPHA_THRESHOLD,
            "text_contrast_threshold": TEXT_CONTRAST_THRESHOLD,
            "order_color_tolerance": ORDER_COLOR_TOLERANCE,
            "order_luminance_tolerance": ORDER_LUMINANCE_TOLERANCE,
        },
    }


def compute_snapshot_fingerprint(
    project: ChapterProject,
    adjustments: list[dict[str, Any]],
) -> str:
    payload = {
        "schema": SNAPSHOT_SCHEMA,
        "seed": project.seed,
        "chapter": project.chapter,
        "chapter_id": project.chapter_id,
        "width": project.width,
        "height": project.height,
        "layers": [
            {
                "layer_id": layer.layer_id,
                "category": layer.category,
                "blend_mode": layer.blend_mode,
                "opacity": round(float(layer.opacity), 10),
                "pixels_sha256": array_digest(layer.pixels),
            }
            for layer in project.layers
        ],
        "foreground_mask_sha256": array_digest(project.foreground_mask),
        "foreground_outline_sha256": array_digest(project.foreground_outline),
        "text_regions": [region.public_dict() for region in project.text_regions],
        "compositing": _compositing_parameters(),
        "adjustments": adjustments,
    }
    return bytes_digest(canonical_json(payload).encode("utf-8"))


def _default_index() -> dict[str, Any]:
    return {"schema": INDEX_SCHEMA, "snapshots": [], "latest": None}


def _update_latest(index: dict[str, Any], entry: dict[str, Any]) -> None:
    current = index.get("latest")
    if current is None or int(entry["version"]) >= int(current["version"]):
        index["latest"] = entry


def _load_index(out_dir: Path) -> dict[str, Any]:
    index_path = out_dir / "index.json"
    if not index_path.exists():
        return _default_index()
    try:
        value = json.loads(index_path.read_text(encoding="utf-8"))
        if value.get("schema") != INDEX_SCHEMA:
            raise ValueError("Unexpected index schema")
        return value
    except (json.JSONDecodeError, ValueError):
        return _default_index()


def _recover_index_from_directories(out_dir: Path) -> dict[str, Any]:
    index = _default_index()
    snapshots_root = out_dir / "snapshots"
    if not snapshots_root.exists():
        return index
    for manifest_path in sorted(snapshots_root.glob("v*/manifest.json")):
        try:
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
            entry = {
                "version": manifest["snapshot_version"],
                "snapshot_id": manifest["snapshot_id"],
                "path": str(manifest_path.parent.relative_to(out_dir)),
                "fingerprint": manifest["fingerprint"],
                "seed": manifest["project"]["seed"],
                "chapter": manifest["project"]["chapter"],
                "branch_name": manifest["project"]["branch_name"],
                "adjustments": manifest.get("adjustments", []),
                "created_utc": manifest.get("created_utc"),
                "validation_passed": manifest.get("validation", {}).get("passed"),
            }
            index["snapshots"].append(entry)
        except (KeyError, json.JSONDecodeError):
            continue
    if index["snapshots"]:
        index["snapshots"].sort(key=lambda item: item["version"])
        index["latest"] = index["snapshots"][-1]
    return index


def _write_ledger(
    directory: Path,
    project: ChapterProject,
    result: CompositeResult,
) -> None:
    assert result.contributions is not None
    assert result.weighted_source is not None
    ledger_dir = directory / "ledger"
    ledger_dir.mkdir(parents=True, exist_ok=True)
    np.savez_compressed(
        ledger_dir / "contributions.npz",
        contributions=result.contributions.astype(np.float32),
        weighted_source=result.weighted_source.astype(np.float16),
        mode_codes=np.asarray(
            [
                {"normal": 0, "multiply": 1, "screen": 2, "add": 3}[mode]
                for mode in result.layer_modes
            ],
            dtype=np.uint8,
        ),
    )
    metadata = {
        "array_file": "contributions.npz",
        "contributions_key": "contributions",
        "weighted_source_key": "weighted_source",
        "shape": [
            len(result.layer_ids),
            project.height,
            project.width,
            4,
        ],
        "dtype": "float32 (weighted_source stored as float16)",
        "channel_order": "premultiplied_delta_rgba",
        "starting_state": [0.0, 0.0, 0.0, 0.0],
        "reconstruction": (
            "sum(contributions[layer_index], axis=0) + starting_state "
            "== composite_premultiplied.npz:premultiplied"
        ),
        "weighted_source_definition": (
            "RGB*effective_alpha and effective_alpha, where effective_alpha "
            "= source_alpha * opacity"
        ),
        "mode_codes": {
            "normal": 0,
            "multiply": 1,
            "screen": 2,
            "add": 3,
        },
        "layers": [
            {
                "index": index,
                "layer_id": layer.layer_id,
                "blend_mode": layer.blend_mode,
                "mode_code": {
                    "normal": 0,
                    "multiply": 1,
                    "screen": 2,
                    "add": 3,
                }[layer.blend_mode],
                "opacity": round(float(layer.opacity), 8),
            }
            for index, layer in enumerate(project.layers)
        ],
    }
    write_json(ledger_dir / "ledger.json", metadata)


def _save_analysis_arrays(
    directory: Path, name: str, arrays: dict[str, np.ndarray]
) -> str:
    analysis_dir = directory / "analysis"
    analysis_dir.mkdir(parents=True, exist_ok=True)
    output_path = analysis_dir / f"{name}.npz"
    payload = {}
    for key, value in arrays.items():
        safe_key = key.replace("-", "_")
        payload[safe_key] = np.asarray(value)
    np.savez_compressed(output_path, **payload)
    return output_path.name


def _save_local_arrays(
    directory: Path, arrays: dict[str, np.ndarray]
) -> None:
    validation_dir = directory / "validation"
    validation_dir.mkdir(parents=True, exist_ok=True)
    np.savez_compressed(
        validation_dir / "local_recompute_arrays.npz",
        **{key: np.asarray(value) for key, value in arrays.items()},
    )


def _write_checksums(directory: Path) -> dict[str, Any]:
    records = {}
    for path in sorted(directory.rglob("*")):
        if not path.is_file():
            continue
        relative = str(path.relative_to(directory))
        if relative in {"checksums.json", "manifest.json"}:
            continue
        records[relative] = {
            "sha256": file_digest(path),
            "size_bytes": path.stat().st_size,
        }
    value = {"algorithm": "sha256", "files": records}
    write_json(directory / "checksums.json", value)
    return value


def _snapshot_files_manifest(directory: Path) -> list[dict[str, Any]]:
    files = []
    for path in sorted(directory.rglob("*")):
        if path.is_file() and path.name not in {"manifest.json", "checksums.json"}:
            files.append(
                {
                    "path": str(path.relative_to(directory)),
                    "size_bytes": path.stat().st_size,
                    "sha256": file_digest(path),
                }
            )
    return files


def write_snapshot(
    out_dir: Path,
    project: ChapterProject,
    result: CompositeResult,
    analyses: dict[str, Any],
    validation: dict[str, Any],
    adjustments: list[dict[str, Any]] | None = None,
    local_recompute: dict[str, Any] | None = None,
    local_arrays: dict[str, np.ndarray] | None = None,
) -> SnapshotWriteResult:
    out_dir = Path(out_dir).resolve()
    snapshots_root = out_dir / "snapshots"
    snapshots_root.mkdir(parents=True, exist_ok=True)
    adjustments = adjustments or []
    fingerprint = compute_snapshot_fingerprint(project, adjustments)
    index = _load_index(out_dir)
    if not index["snapshots"]:
        recovered = _recover_index_from_directories(out_dir)
        if recovered["snapshots"]:
            index = recovered
    for entry in index["snapshots"]:
        if entry.get("fingerprint") == fingerprint:
            path = out_dir / entry["path"]
            if path.exists():
                _update_latest(index, entry)
                write_json_atomic(out_dir / "index.json", index)
                write_json_atomic(out_dir / "latest.json", index["latest"])
                return SnapshotWriteResult(
                    version=int(entry["version"]),
                    snapshot_id=entry["snapshot_id"],
                    path=path,
                    fingerprint=fingerprint,
                    created=False,
                )
    for manifest_path in snapshots_root.glob("v*/manifest.json"):
        try:
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            continue
        if manifest.get("fingerprint") == fingerprint:
            entry = {
                "version": int(manifest["snapshot_version"]),
                "snapshot_id": manifest["snapshot_id"],
                "path": str(manifest_path.parent.relative_to(out_dir)),
                "fingerprint": fingerprint,
                "seed": manifest["project"]["seed"],
                "chapter": manifest["project"]["chapter"],
                "chapter_id": manifest["project"].get("chapter_id"),
                "branch_name": manifest["project"].get("branch_name"),
                "adjustments": manifest.get("adjustments", []),
                "created_utc": manifest.get("created_utc"),
                "validation_passed": manifest.get("validation", {}).get("passed"),
                "composite_sha256": next(
                    (
                        item["sha256"]
                        for item in manifest.get("files", [])
                        if item["path"] == "composite.png"
                    ),
                    None,
                ),
            }
            if not any(
                item.get("fingerprint") == fingerprint
                for item in index["snapshots"]
            ):
                index["snapshots"].append(entry)
                index["snapshots"].sort(key=lambda item: item["version"])
            _update_latest(index, entry)
            write_json_atomic(out_dir / "index.json", index)
            write_json_atomic(out_dir / "latest.json", index["latest"])
            return SnapshotWriteResult(
                version=int(manifest["snapshot_version"]),
                snapshot_id=manifest["snapshot_id"],
                path=manifest_path.parent,
                fingerprint=fingerprint,
                created=False,
            )

    version = max(
        [int(entry["version"]) for entry in index["snapshots"]], default=0
    ) + 1
    snapshot_id = f"v{version:04d}-{fingerprint[:12]}"
    final_path = snapshots_root / snapshot_id
    temporary = Path(
        tempfile.mkdtemp(prefix=f".{snapshot_id}.", dir=str(snapshots_root))
    )

    try:
        (temporary / "layers").mkdir(parents=True, exist_ok=True)
        (temporary / "truth").mkdir(parents=True, exist_ok=True)
        (temporary / "analysis").mkdir(parents=True, exist_ok=True)
        (temporary / "validation").mkdir(parents=True, exist_ok=True)
        (temporary / "adjustments").mkdir(parents=True, exist_ok=True)

        project_dict = project.public_dict()
        project_dict["compositing"] = _compositing_parameters()
        project_dict["adjustment_history"] = adjustments
        write_json(temporary / "project.json", project_dict)

        for layer_number, layer in enumerate(project.layers):
            stem = f"{layer_number:02d}_{layer.layer_id}"
            to_rgba_image(layer.pixels).save(
                temporary / "layers" / f"{stem}_rgba.png"
            )
            to_mask_image(layer.pixels[:, :, 3]).save(
                temporary / "layers" / f"{stem}_alpha.png"
            )

        to_rgba_image(result.rgba).save(temporary / "composite.png")
        preview = rgba_to_uint8(
            np.dstack(
                [
                    flatten_preview(result.rgba),
                    np.ones((*project.shape, 1), dtype=np.float32),
                ]
            )
        )
        Image.fromarray(preview, mode="RGBA").save(
            temporary / "composite_preview.png"
        )
        np.savez_compressed(
            temporary / "composite_premultiplied.npz",
            rgba=result.rgba.astype(np.float32),
            premultiplied=result.premultiplied.astype(np.float32),
        )

        to_mask_image(project.foreground_mask).save(
            temporary / "truth" / "foreground_mask.png"
        )
        to_mask_image(project.foreground_outline).save(
            temporary / "truth" / "foreground_outline.png"
        )
        write_json(
            temporary / "truth" / "text_regions.json",
            [region.public_dict() for region in project.text_regions],
        )

        _write_ledger(temporary, project, result)

        halo_arrays = analyses["halo"]["arrays"]
        spill_arrays = analyses["spill"]["arrays"]
        order_arrays = analyses["order"]["arrays"]
        text_arrays = analyses["text"]["arrays"]
        halo_array_file = _save_analysis_arrays(
            temporary, "halo_overflow_arrays", halo_arrays
        )
        spill_array_file = _save_analysis_arrays(
            temporary, "edge_spill_arrays", spill_arrays
        )
        order_array_file = _save_analysis_arrays(
            temporary, "order_sensitivity_arrays", order_arrays
        )
        text_payload = {
            key: np.asarray(value) for key, value in text_arrays.items()
        }
        np.savez_compressed(
            temporary / "analysis" / "text_region_masks.npz", **text_payload
        )
        write_json(
            temporary / "analysis" / "halo_overflow.json",
            {
                **analyses["halo"]["report"],
                "array_file": f"analysis/{halo_array_file}",
            },
        )
        write_json(
            temporary / "analysis" / "edge_spill.json",
            {
                **analyses["spill"]["report"],
                "array_file": f"analysis/{spill_array_file}",
            },
        )
        write_json(
            temporary / "analysis" / "text_contrast.json",
            {
                **analyses["text"]["report"],
                "array_file": "analysis/text_region_masks.npz",
            },
        )
        write_json(
            temporary / "analysis" / "order_sensitivity.json",
            {
                **analyses["order"]["report"],
                "array_file": f"analysis/{order_array_file}",
            },
        )

        write_json(
            temporary / "adjustments" / "history.json",
            {
                "count": len(adjustments),
                "records": adjustments,
            },
        )
        if local_recompute is not None:
            write_json(
                temporary / "validation" / "local_recompute.json",
                local_recompute,
            )
        if local_arrays is not None:
            _save_local_arrays(temporary, local_arrays)
        write_json(temporary / "validation" / "checks.json", validation)

        (temporary / "README.txt").write_text(
            "Chapter Studio immutable snapshot\n"
            "================================\n\n"
            "composite.png                  Final straight RGBA chapter image\n"
            "composite_preview.png         Checkerboard preview\n"
            "composite_premultiplied.npz    Straight and premultiplied arrays\n"
            "layers/                       Per-layer RGBA and alpha PNGs\n"
            "truth/                        Analytic foreground/text annotations\n"
            "ledger/                       Per-layer, per-pixel contribution ledger\n"
            "analysis/                     Halo, spill, text, order diagnostics\n"
            "adjustments/history.json      Ordered adjustment records\n"
            "validation/                   Full-run and local-recompute checks\n"
            "manifest.json                 Snapshot identity and parameters\n"
            "checksums.json                SHA-256 integrity manifest\n",
            encoding="utf-8",
        )
        created_utc = datetime.now(timezone.utc).isoformat()
        _write_checksums(temporary)
        files = _snapshot_files_manifest(temporary)
        manifest = {
            "schema": SNAPSHOT_SCHEMA,
            "immutable": True,
            "snapshot_version": version,
            "snapshot_id": snapshot_id,
            "fingerprint": fingerprint,
            "created_utc": created_utc,
            "project": {
                "seed": project.seed,
                "chapter": project.chapter,
                "chapter_id": project.chapter_id,
                "branch_name": project.branch_name,
                "width": project.width,
                "height": project.height,
                "layers": [layer.public_dict(i) for i, layer in enumerate(project.layers)],
            },
            "compositing": _compositing_parameters(),
            "adjustments": adjustments,
            "analysis_summary": {
                "halo": {
                    "violation_pixel_count": analyses["halo"]["report"].get(
                        "violation_pixel_count", 0
                    ),
                    "by_level": analyses["halo"]["report"].get("by_level", {}),
                    "band_count": analyses["halo"]["report"].get("band_count", 0),
                },
                "edge_spill": {
                    "spill_pixel_count": analyses["spill"]["report"].get(
                        "spill_pixel_count", 0
                    ),
                    "band_count": analyses["spill"]["report"].get("band_count", 0),
                    "alpha_consistent": analyses["spill"]["report"].get(
                        "alpha_consistent"
                    ),
                },
                "text": {
                    "unreadable_region_count": analyses["text"]["report"].get(
                        "unreadable_region_count", 0
                    ),
                    "region_count": analyses["text"]["report"].get(
                        "region_count", 0
                    ),
                },
                "order": {
                    "sensitive_pixel_count": analyses["order"]["report"].get(
                        "sensitive_pixel_count", 0
                    ),
                    "region_count": analyses["order"]["report"].get(
                        "region_count", 0
                    ),
                },
            },
            "validation": {
                "passed": validation.get("passed"),
                "failed_check_count": validation.get("failed_check_count"),
            },
            "local_recompute": (
                {
                    "consistent": local_recompute.get("consistent"),
                    "first_divergence": local_recompute.get("first_divergence"),
                }
                if local_recompute is not None
                else None
            ),
            "checksums_file": "checksums.json",
            "checksums_sha256": file_digest(temporary / "checksums.json"),
            "file_count": len(files),
            "files": files,
        }
        write_json(temporary / "manifest.json", manifest)
        if final_path.exists():
            shutil.rmtree(temporary)
            existing_manifest = json.loads(
                (final_path / "manifest.json").read_text(encoding="utf-8")
            )
            return SnapshotWriteResult(
                version=int(existing_manifest["snapshot_version"]),
                snapshot_id=existing_manifest["snapshot_id"],
                path=final_path,
                fingerprint=fingerprint,
                created=False,
            )
        os.replace(temporary, final_path)
    except Exception:
        if temporary.exists():
            shutil.rmtree(temporary)
        raise

    entry = {
        "version": version,
        "snapshot_id": snapshot_id,
        "path": str(final_path.relative_to(out_dir)),
        "fingerprint": fingerprint,
        "seed": project.seed,
        "chapter": project.chapter,
        "chapter_id": project.chapter_id,
        "branch_name": project.branch_name,
        "adjustments": adjustments,
        "created_utc": created_utc,
        "validation_passed": validation.get("passed"),
        "composite_sha256": next(
            (
                item["sha256"]
                for item in files
                if item["path"] == "composite.png"
            ),
            None,
        ),
    }
    index["snapshots"].append(entry)
    index["snapshots"].sort(key=lambda item: item["version"])
    index["latest"] = entry
    write_json_atomic(out_dir / "index.json", index)
    write_json_atomic(out_dir / "latest.json", entry)
    return SnapshotWriteResult(
        version=version,
        snapshot_id=snapshot_id,
        path=final_path,
        fingerprint=fingerprint,
        created=True,
    )


def verify_snapshot_checksums(snapshot_path: Path) -> dict[str, Any]:
    checksums_path = snapshot_path / "checksums.json"
    if not checksums_path.exists():
        return {"passed": False, "reason": "checksums.json is missing"}
    checksums = json.loads(checksums_path.read_text(encoding="utf-8"))
    mismatches = []
    missing = []
    for relative, record in checksums["files"].items():
        path = snapshot_path / relative
        if not path.exists():
            missing.append(relative)
            continue
        if file_digest(path) != record["sha256"]:
            mismatches.append(relative)
    manifest_path = snapshot_path / "manifest.json"
    manifest_ok = False
    if manifest_path.exists():
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        manifest_ok = (
            manifest.get("checksums_sha256")
            == file_digest(checksums_path)
        )
    return {
        "passed": not mismatches and not missing and manifest_ok,
        "missing": missing,
        "mismatches": mismatches,
        "manifest_checksum_valid": manifest_ok,
        "file_count": len(checksums["files"]),
    }

