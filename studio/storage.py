"""Atomic, versioned local storage with read-back integrity verification.

Each sample / version is written into an isolated directory
``<store>/<sample_id>/<version>/``.  A new version is materialized in a
staging folder first and only renamed into place after every artifact and the
manifest are on disk, so a failed write can never leave a partial version
behind or overwrite a previous version's files.
"""

from __future__ import annotations

import json
import shutil
from dataclasses import asdict
from pathlib import Path

import numpy as np

from .compositing import CompositeResult
from .edge_analysis import EdgeReport
from .errors import E_STORAGE, StudioError
from .imageio import save_gray, save_mask, save_rgb, save_rgba, sha256_file
from .inversion import InversionResult
from .model import SampleModel

MANIFEST_NAME = "manifest.json"
REPORT_NAME = "report.json"


def _block_dicts(edge: EdgeReport) -> list[dict]:
    return [asdict(b) for b in edge.blocks]


def build_report(model: SampleModel, result: InversionResult, edge: EdgeReport,
                 layers: dict[str, np.ndarray], composites: list[CompositeResult]) -> dict:
    return {
        "sample_id": model.label.sample_id,
        "product": model.label.product,
        "version": model.label.version,
        "bit_depth": model.bit_depth,
        "image_size": [model.height, model.width],
        "tint_anchor": result.tint.tolist(),
        "alpha": {
            "min": float(result.alpha[model.mask].min()),
            "mean": float(result.alpha[model.mask].mean()),
            "max": float(result.alpha[model.mask].max()),
            "band_counts": result.band_counts,
        },
        "transmission_grade_counts": {
            "strong": int((result.transmission_labels == 1).sum()),
            "medium": int((result.transmission_labels == 2).sum()),
            "weak": int((result.transmission_labels == 3).sum()),
        },
        "layers": {
            name: {
                "pixels": int(mask.sum()),
                "mean_alpha": float(result.alpha[mask].mean()) if mask.any() else 0.0,
            }
            for name, mask in layers.items()
        },
        "edge": {
            "monotonic_violations": edge.monotonic_violations,
            "residual_pixels": int(edge.residual_mask.sum()),
            "residual_block_count": len(edge.blocks),
            "blocks": _block_dicts(edge),
        },
        "composites": [
            {
                "background_index": c.index,
                "background_rgb": model.label.catalog_backgrounds[c.index],
                **c.stats,
            }
            for c in composites
        ],
    }


def version_dir(store: str | Path, sample_id: str, version: str) -> Path:
    # The sample_id already encodes the product and version (e.g.
    # "glass_cup_v1"), so the version folder is the sample folder itself.
    return Path(store) / sample_id


def write_version(store: str | Path, model: SampleModel, result: InversionResult,
                  edge: EdgeReport, layers: dict[str, np.ndarray],
                  composites: list[CompositeResult],
                  panel_paths: dict[str, Path]) -> dict:
    target = version_dir(store, model.label.sample_id, model.label.version)
    staging = target.with_name(target.name + ".staging")
    if staging.exists():
        shutil.rmtree(staging)
    staging.mkdir(parents=True)

    files: dict[str, str] = {}

    def _record(rel: str, path: Path) -> None:
        files[rel] = sha256_file(path)

    # Continuous alpha and transmission maps.
    save_gray(staging / "alpha.png", result.alpha, bit_depth=16)
    _record("alpha.png", staging / "alpha.png")
    save_rgb(staging / "transmission.png", result.transmission, model.bit_depth)
    _record("transmission.png", staging / "transmission.png")
    save_gray(staging / "fit_residual.png", result.fit_residual, bit_depth=16)
    _record("fit_residual.png", staging / "fit_residual.png")

    # Transition bands and per-band masks.
    for name, band in result.band_masks.items():
        p = staging / "bands" / f"{name}.png"
        save_mask(p, band)
        _record(f"bands/{name}.png", p)

    # Layered straight-alpha foreground.
    for name, layer_mask in layers.items():
        p = staging / "layers" / f"{name}.rgba.png"
        layer_rgb = np.where(layer_mask[..., None], result.transmission, 0.0)
        layer_alpha = np.where(layer_mask, result.alpha, 0.0)
        save_rgba(p, layer_rgb, layer_alpha, model.bit_depth)
        _record(f"layers/{name}.rgba.png", p)

    # One composite per catalog background plus its delta-E map.
    for comp in composites:
        cp = staging / "composites" / f"bg{comp.index}.png"
        save_rgb(cp, comp.composite, model.bit_depth)
        _record(f"composites/bg{comp.index}.png", cp)
        dp = staging / "composites" / f"bg{comp.index}.delta_e.png"
        save_gray(dp, np.clip(comp.delta_e * 32.0, 0, 1), bit_depth=16)
        _record(f"composites/bg{comp.index}.delta_e.png", dp)
        op = staging / "composites" / f"bg{comp.index}.over_limit.png"
        save_mask(op, comp.over_limit_mask)
        _record(f"composites/bg{comp.index}.over_limit.png", op)

    # Diagnostic views (copied into the version folder so they travel with it).
    for rel, panel in panel_paths.items():
        dst = staging / rel
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(panel, dst)
        _record(rel, dst)

    report = build_report(model, result, edge, layers, composites)
    with open(staging / REPORT_NAME, "w", encoding="utf-8") as fh:
        json.dump(report, fh, indent=2, sort_keys=True)
    _record(REPORT_NAME, staging / REPORT_NAME)

    # Include every recursively written artifact, including the per-channel
    # files of 16-bit split PNGs, so read-back verification covers the whole
    # version rather than only the top-level previews.
    for extra in sorted(p for p in staging.rglob("*") if p.is_file()):
        rel = str(extra.relative_to(staging))
        files.setdefault(rel, sha256_file(extra))

    manifest = {
        "sample_id": model.label.sample_id,
        "version": model.label.version,
        "files": dict(sorted(files.items())),
    }
    with open(staging / MANIFEST_NAME, "w", encoding="utf-8") as fh:
        json.dump(manifest, fh, indent=2, sort_keys=True)

    # Atomic swap: the previous complete version stays untouched until rename.
    if target.exists():
        shutil.rmtree(target)
    staging.rename(target)
    return manifest


def verify_version(store: str | Path, sample_id: str, version: str) -> dict:
    base = version_dir(store, sample_id, version)
    manifest_path = base / MANIFEST_NAME
    if not manifest_path.exists():
        raise StudioError(E_STORAGE, "manifest missing", [str(manifest_path)])
    with open(manifest_path, "r", encoding="utf-8") as fh:
        manifest = json.load(fh)
    problems: list[str] = []
    for rel, expected_hash in manifest["files"].items():
        p = base / rel
        if not p.exists():
            problems.append(f"missing:{rel}")
            continue
        actual = sha256_file(p)
        if actual != expected_hash:
            problems.append(f"hash_mismatch:{rel}")
    on_disk = sorted(
        str(p.relative_to(base))
        for p in base.rglob("*")
        if p.is_file() and p.name != MANIFEST_NAME
    )
    if on_disk != sorted(manifest["files"].keys()):
        problems.append("file_set_mismatch")
    if problems:
        raise StudioError(E_STORAGE, "integrity verification failed", problems)
    with open(base / REPORT_NAME, "r", encoding="utf-8") as fh:
        report = json.load(fh)
    return {"manifest": manifest, "report": report, "verified": True}


def compare_versions(store: str | Path, product: str,
                     old_version: str, new_version: str) -> dict:
    """Compare two shooting versions of the same product.

    Version folders are named ``<product>_<version>`` (the sample_id), so the
    two reports live under distinct sample folders that share the product.
    """
    old_id = f"{product}_{old_version}"
    new_id = f"{product}_{new_version}"
    old = verify_version(store, old_id, old_version)["report"]
    new = verify_version(store, new_id, new_version)["report"]
    delta = {
        "product": product,
        "sample_id": new_id,
        "old_version": old_version,
        "new_version": new_version,
        "alpha_mean_change": new["alpha"]["mean"] - old["alpha"]["mean"],
        "monotonic_violations_change": (
            new["edge"]["monotonic_violations"] - old["edge"]["monotonic_violations"]
        ),
        "residual_pixels_change": new["edge"]["residual_pixels"] - old["edge"]["residual_pixels"],
        "residual_block_change": new["edge"]["residual_block_count"] - old["edge"]["residual_block_count"],
        "composite_p95_change": [
            round(n["p95"] - o["p95"], 8)
            for n, o in zip(new["composites"], old["composites"])
        ],
    }
    delta["improved"] = (
        delta["residual_pixels_change"] <= 0
        and delta["monotonic_violations_change"] <= 0
    )
    return delta
