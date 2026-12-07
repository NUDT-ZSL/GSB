from __future__ import annotations

import csv
import json
from pathlib import Path
from typing import Any

import numpy as np
from PIL import Image

from .schema import array_sha256, ensure_dir, read_json, sha256_bytes, sha256_file, write_json
from .visualize import create_review_contact_sheet, render_view_overlay, write_review_html


def _save_png(array: np.ndarray, path: Path, mode: str | None = None) -> Path:
    target = ensure_dir(path.parent) / path.name
    image = Image.fromarray(np.asarray(array), mode=mode)
    image.save(target, format="PNG", optimize=True)
    return target


def _write_jsonl(path: Path, rows: list[dict[str, Any]]) -> Path:
    target = ensure_dir(path.parent) / path.name
    lines = [json.dumps(row, ensure_ascii=False, sort_keys=True, separators=(",", ":")) for row in rows]
    target.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return target


def run_directory(runs_root: str | Path, scheme_id: str, seed: int, run_name: str) -> Path:
    return Path(runs_root) / scheme_id / f"seed_{int(seed)}" / run_name


def persist_run(result: dict[str, Any], run_dir: str | Path, *, make_overlays: bool = True) -> dict[str, Any]:
    root = ensure_dir(run_dir)
    sample = result["sample"]
    condition_set = result["condition_set"]
    latents = result["latents"]
    atlas_rgb = result["atlas_rgb"]
    density_atlas = result["density_atlas"]
    views = result["views"]
    report = result["report"]
    metrics_by_view = result.get("metrics_by_view", {})
    generation_snapshot = result["generation_snapshot"]

    write_json(root / "input_snapshot.json", sample)
    conditions_document = {key: value for key, value in condition_set.items() if key != "vectors"}
    write_json(root / "conditions.json", conditions_document)
    np.save(root / "condition_vectors.npy", np.ascontiguousarray(condition_set["vectors"], dtype=np.float64))
    np.save(root / "latents.npy", np.ascontiguousarray(latents, dtype=np.float64))
    write_json(root / "generation_snapshot.json", generation_snapshot)

    np.save(root / "atlas_rgb.npy", np.ascontiguousarray(atlas_rgb, dtype=np.uint8))
    _save_png(atlas_rgb, root / "atlas_rgb.png", mode="RGB")
    np.save(root / "density_atlas.npy", np.ascontiguousarray(density_atlas, dtype=np.float32))
    density_png = np.clip(np.rint(density_atlas * 255.0), 0, 255).astype(np.uint8)
    _save_png(density_png, root / "density_atlas.png", mode="L")

    palette_document = {
        species: [float(value) for value in color]
        for species, color in result.get("palette", {}).items()
    }
    write_json(root / "species_palette.json", palette_document)

    tiles_dir = ensure_dir(root / "tiles")
    density_tiles_dir = ensure_dir(root / "density_tiles")
    tile_index = []
    block_cols = int(condition_set["block_grid"][1])
    tile_size = int(sample["tile_size"])
    for meta in result["tile_metas"]:
        index = int(meta["block_index"])
        bid = meta["block_id"]
        row = index // block_cols
        col = index % block_cols
        y0, x0 = row * tile_size, col * tile_size
        tile_rgb = atlas_rgb[y0 : y0 + tile_size, x0 : x0 + tile_size, :]
        tile_density = density_atlas[y0 : y0 + tile_size, x0 : x0 + tile_size]
        tile_npy = tiles_dir / f"{bid}.npy"
        tile_png = tiles_dir / f"{bid}.png"
        density_npy = density_tiles_dir / f"{bid}.npy"
        np.save(tile_npy, np.ascontiguousarray(tile_rgb, dtype=np.uint8))
        _save_png(tile_rgb, tile_png, mode="RGB")
        np.save(density_npy, np.ascontiguousarray(tile_density, dtype=np.float32))
        safe_meta = {key: value for key, value in meta.items() if key != "palette"}
        safe_meta["files"] = {
            "rgb_npy": f"tiles/{bid}.npy",
            "rgb_png": f"tiles/{bid}.png",
            "density_npy": f"density_tiles/{bid}.npy",
        }
        safe_meta["sha256_rgb_npy"] = sha256_file(tile_npy)
        safe_meta["sha256_rgb_png"] = sha256_file(tile_png)
        tile_index.append(safe_meta)
    write_json(root / "tile_index.json", {"format": "garden-texture-tile-index/v1", "tiles": tile_index})

    views_dir = ensure_dir(root / "views")
    overlay_dir = ensure_dir(root / "overlays")
    audit_dir = ensure_dir(root / "audits")
    for view_id, view_data in views.items():
        np.save(views_dir / f"view_{view_id}_texture.npy", np.ascontiguousarray(view_data["rgb_texture"], dtype=np.uint8))
        _save_png(view_data["rgb_texture"], views_dir / f"view_{view_id}_texture.png", mode="RGB")
        np.save(views_dir / f"view_{view_id}_composite.npy", np.ascontiguousarray(view_data["composite_rgb"], dtype=np.uint8))
        _save_png(view_data["composite_rgb"], views_dir / f"view_{view_id}.png", mode="RGB")
        np.save(views_dir / f"view_{view_id}_density.npy", np.ascontiguousarray(view_data["density"], dtype=np.float32))
        np.save(views_dir / f"view_{view_id}_occlusion.npy", np.ascontiguousarray(view_data["occlusion_mask"], dtype=bool))

    report_for_disk = {key: value for key, value in report.items() if key != "seam_metrics_by_view"}
    write_json(audit_dir / "consistency_report.json", report_for_disk)
    jsonl_rows = []
    for view_id, metrics in metrics_by_view.items():
        jsonl_rows.extend(metrics)
    _write_jsonl(audit_dir / "seam_metrics.jsonl", jsonl_rows)
    findings_csv = audit_dir / "consistency_findings.csv"
    with findings_csv.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(
            handle,
            fieldnames=[
                "view_id",
                "seam_id",
                "orientation",
                "block_ids",
                "color_delta",
                "density_delta",
                "over_color",
                "over_density",
                "camera_midpoint_x",
                "camera_midpoint_y",
            ],
        )
        writer.writeheader()
        for view in report_for_disk["views"]:
            for finding in view["findings"]:
                writer.writerow(
                    {
                        "view_id": view["view_id"],
                        "seam_id": finding["seam_id"],
                        "orientation": finding["orientation"],
                        "block_ids": "|".join(finding["block_ids"]),
                        "color_delta": round(float(finding["color_delta"]), 6),
                        "density_delta": round(float(finding["density_delta"]), 6),
                        "over_color": finding["over_color"],
                        "over_density": finding["over_density"],
                        "camera_midpoint_x": round(float(finding["position"]["camera_midpoint"][0]), 3),
                        "camera_midpoint_y": round(float(finding["position"]["camera_midpoint"][1]), 3),
                    }
                )

    overlay_files: dict[str, str] = {}
    overlay_paths: list[Path] = []
    if make_overlays:
        report_views = {view["view_id"]: view for view in report["views"]}
        for view_id, view_data in views.items():
            overlay_path = overlay_dir / f"review_{view_id}.png"
            render_view_overlay(
                report_views[view_id],
                metrics_by_view.get(view_id, []),
                view_data,
                overlay_path,
            )
            overlay_files[view_id] = f"overlays/review_{view_id}.png"
            overlay_paths.append(overlay_path)
        if overlay_paths:
            contact_path = create_review_contact_sheet(overlay_paths, overlay_dir / "review_overview.png")
    write_review_html(report_for_disk, overlay_files, root / "review.html")

    if result.get("comparison") is not None:
        write_json(root / "incremental_comparison.json", result["comparison"])
    if result.get("incremental_plan") is not None:
        write_json(root / "incremental_plan.json", result["incremental_plan"])

    manifest = build_manifest(root)
    write_json(root / "manifest.json", manifest)
    return manifest


def build_manifest(root: str | Path) -> dict[str, Any]:
    root_path = Path(root)
    files = []
    for path in sorted(item for item in root_path.rglob("*") if item.is_file() and item.name != "manifest.json"):
        relative = path.relative_to(root_path).as_posix()
        files.append(
            {
                "path": relative,
                "size_bytes": int(path.stat().st_size),
                "sha256": sha256_file(path),
            }
        )
    return {
        "format": "garden-texture-run-manifest/v1",
        "root": str(root_path.resolve()),
        "file_count": len(files),
        "files": files,
    }


def verify_run(run_dir: str | Path, *, check_pixels: bool = True) -> dict[str, Any]:
    root = Path(run_dir)
    manifest = read_json(root / "manifest.json")
    checked_files = 0
    hash_failures: list[dict[str, str]] = []
    size_failures: list[dict[str, Any]] = []
    for item in manifest["files"]:
        path = root / item["path"]
        if not path.exists():
            hash_failures.append({"path": item["path"], "reason": "missing"})
            continue
        actual_size = path.stat().st_size
        if actual_size != item["size_bytes"]:
            size_failures.append({"path": item["path"], "expected": item["size_bytes"], "actual": actual_size})
        actual_hash = sha256_file(path)
        if actual_hash != item["sha256"]:
            hash_failures.append({"path": item["path"], "expected": item["sha256"], "actual": actual_hash})
        checked_files += 1

    pixel_checks: list[dict[str, Any]] = []
    pixel_ok = True
    if check_pixels:
        atlas_npy = np.load(root / "atlas_rgb.npy")
        atlas_png = np.asarray(Image.open(root / "atlas_rgb.png").convert("RGB"))
        atlas_match = bool(np.array_equal(atlas_npy, atlas_png))
        pixel_checks.append({"object": "atlas_rgb", "png_vs_npy_exact": atlas_match})
        pixel_ok &= atlas_match

        tile_index = read_json(root / "tile_index.json")["tiles"]
        mismatched_tiles = []
        for meta in tile_index:
            bid = meta["block_id"]
            tile_npy = np.load(root / meta["files"]["rgb_npy"])
            tile_png = np.asarray(Image.open(root / meta["files"]["rgb_png"]).convert("RGB"))
            if not np.array_equal(tile_npy, tile_png):
                mismatched_tiles.append(bid)
        tile_match = not mismatched_tiles
        pixel_checks.append({"object": "tiles", "tile_count": len(tile_index), "png_vs_npy_exact": tile_match, "mismatched": mismatched_tiles[:20]})
        pixel_ok &= tile_match

        report_bytes = (root / "audits" / "consistency_report.json").read_bytes()
        report_manifest = next(item for item in manifest["files"] if item["path"] == "audits/consistency_report.json")
        report_byte_match = sha256_bytes(report_bytes) == report_manifest["sha256"]
        pixel_checks.append({"object": "consistency_report", "bytes_match_manifest": report_byte_match})
        pixel_ok &= report_byte_match

    integrity_ok = not hash_failures and not size_failures and pixel_ok
    return {
        "run_dir": str(root),
        "checked_files": checked_files,
        "manifest_file_count": manifest["file_count"],
        "hash_failures": hash_failures,
        "size_failures": size_failures,
        "pixel_checks": pixel_checks,
        "integrity_ok": integrity_ok,
    }


def read_run(run_dir: str | Path, *, verify: bool = True) -> dict[str, Any]:
    root = Path(run_dir)
    bundle: dict[str, Any] = {
        "run_dir": str(root),
        "input_snapshot": read_json(root / "input_snapshot.json"),
        "conditions": read_json(root / "conditions.json"),
        "generation_snapshot": read_json(root / "generation_snapshot.json"),
        "consistency_report": read_json(root / "audits" / "consistency_report.json"),
        "tile_index": read_json(root / "tile_index.json"),
        "condition_vectors": np.load(root / "condition_vectors.npy"),
        "latents": np.load(root / "latents.npy"),
        "atlas_rgb": np.load(root / "atlas_rgb.npy"),
        "density_atlas": np.load(root / "density_atlas.npy"),
    }
    if verify:
        bundle["verification"] = verify_run(root)
    return bundle


def load_block_texture(run_dir: str | Path, block_id: str) -> dict[str, Any]:
    root = Path(run_dir)
    tile = np.load(root / "tiles" / f"{block_id}.npy")
    image = Image.open(root / "tiles" / f"{block_id}.png").convert("RGB")
    return {"block_id": block_id, "rgb_npy": tile, "rgb_png": np.asarray(image), "exact": bool(np.array_equal(tile, np.asarray(image)))}
