"""Dataset manifest loading and preflight validation."""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np

from .constants import MARKING_NAMES
from .errors import RoadTexError, fail
from .geometry import Camera, SurfaceLayout
from .io import load_gray, load_rgb, read_json, resolve_path


@dataclass
class ViewData:
    index: int
    view_id: str
    camera: Camera
    image: np.ndarray
    marking_mask: np.ndarray
    stain_mask: np.ndarray
    clean_reference: np.ndarray
    ground_valid: np.ndarray | None
    image_path: Path
    marking_path: Path
    stain_path: Path
    reference_path: Path
    camera_path: Path


@dataclass
class Dataset:
    root: Path
    manifest: dict[str, Any]
    layout: SurfaceLayout
    views: list[ViewData]
    marking_names: dict[int, str]
    facility_reference_path: Path | None


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(65536), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _camera_payload(
    record: dict[str, Any],
    root: Path,
    camera_index_payload: dict[str, Any] | None,
) -> tuple[dict[str, Any], Path]:
    camera_file = record.get("camera_file")
    if camera_file:
        path = resolve_path(root, camera_file)
        return read_json(path), path
    view_id = record.get("view_id")
    if camera_index_payload is not None:
        for camera in camera_index_payload.get("cameras", []):
            if camera.get("view_id") == view_id:
                synthetic = root / "cameras.json"
                return camera, synthetic
    fail(
        "E_IMAGE_MISSING",
        f"Camera metadata is missing for view {view_id!r}",
        files=[str(root / "manifest.json")],
    )


def load_dataset(
    root: str | Path,
    *,
    image_overrides: dict[str, Path] | None = None,
    camera_overrides: dict[str, dict[str, Any]] | None = None,
) -> Dataset:
    root = Path(root)
    manifest_path = root / "manifest.json"
    manifest = read_json(manifest_path)
    layout = SurfaceLayout.from_manifest(manifest, manifest_path)
    camera_index: dict[str, Any] | None = None
    if (root / "cameras.json").exists():
        camera_index = read_json(root / "cameras.json")
    records = manifest.get("views")
    if not isinstance(records, list) or len(records) < 2:
        fail("E_SCHEMA", "Dataset must contain at least two views", files=[str(manifest_path)])
    marking_names = {
        int(item["object_id"]): str(item.get("name", MARKING_NAMES.get(int(item["object_id"]), "mark")))
        for item in manifest.get("markings", [])
        if isinstance(item, dict) and "object_id" in item
    }
    if not marking_names:
        marking_names = dict(MARKING_NAMES)

    views: list[ViewData] = []
    for index, record in enumerate(records):
        if not isinstance(record, dict):
            fail("E_SCHEMA", "View record must be an object", files=[str(manifest_path)])
        view_id = str(record.get("view_id", f"view_{index:03d}"))
        camera_payload, camera_path = _camera_payload(record, root, camera_index)
        if camera_overrides and view_id in camera_overrides:
            camera_payload = {**camera_payload, **camera_overrides[view_id]}
        camera = Camera.from_dict(camera_payload, camera_path)
        if camera.view_id != view_id:
            fail(
                "E_SCHEMA",
                f"Camera view id {camera.view_id!r} does not match record {view_id!r}",
                files=[str(camera_path)],
            )

        try:
            image_file = record["image_file"]
            marking_file = record["marking_mask_file"]
            stain_file = record["stain_mask_file"]
            reference_file = record["clean_reference_file"]
        except KeyError as exc:
            fail(
                "E_SCHEMA",
                f"View record lacks required path: {exc}",
                files=[str(manifest_path)],
            )
        image_path = resolve_path(root, image_file)
        marking_path = resolve_path(root, marking_file)
        stain_path = resolve_path(root, stain_file)
        reference_path = resolve_path(root, reference_file)
        if image_overrides and view_id in image_overrides:
            image_path = Path(image_overrides[view_id])

        image = load_rgb(image_path)
        marking = load_gray(marking_path)
        stain = load_gray(stain_path)
        reference = load_rgb(reference_path)
        if image.shape[:2] != (camera.height, camera.width):
            fail(
                "E_IMAGE_SIZE",
                "Photo size does not match camera intrinsics extent",
                files=[str(image_path), str(camera_path)],
                details={
                    "image_size": [int(image.shape[1]), int(image.shape[0])],
                    "camera_size": [camera.width, camera.height],
                },
            )
        for mask, mask_path, label in (
            (marking, marking_path, "marking"),
            (stain, stain_path, "stain"),
        ):
            if mask.shape != image.shape[:2]:
                fail(
                    "E_MASK_SIZE",
                    f"{label} mask size does not match photo",
                    files=[str(mask_path), str(image_path)],
                    details={
                        "mask_size": [int(mask.shape[1]), int(mask.shape[0])],
                        "image_size": [int(image.shape[1]), int(image.shape[0])],
                    },
                )
        if reference.shape[:2] != image.shape[:2]:
            fail(
                "E_IMAGE_SIZE",
                "Reference texture size does not match photo",
                files=[str(reference_path), str(image_path)],
            )
        overlap = (marking > 0) & (stain > 0)
        overlap_count = int(overlap.sum())
        if overlap_count:
            coordinates = np.argwhere(overlap)[:12]
            fail(
                "E_MASK_CONFLICT",
                "Stain and marking masks overlap",
                files=[str(marking_path), str(stain_path), str(image_path)],
                details={
                    "overlap_pixels": overlap_count,
                    "sample_xy": [[int(x), int(y)] for y, x in coordinates],
                },
            )
        ground_valid = None
        ground_path = record.get("ground_valid_file")
        if ground_path:
            path = resolve_path(root, ground_path)
            ground_valid = load_gray(path)
            if ground_valid.shape != image.shape[:2]:
                fail(
                    "E_MASK_SIZE",
                    "Ground validity mask size does not match photo",
                    files=[str(path), str(image_path)],
                )
            ground_valid = ground_valid > 0
        views.append(
            ViewData(
                index=index,
                view_id=view_id,
                camera=camera,
                image=image,
                marking_mask=marking,
                stain_mask=stain,
                clean_reference=reference,
                ground_valid=ground_valid,
                image_path=image_path,
                marking_path=marking_path,
                stain_path=stain_path,
                reference_path=reference_path,
                camera_path=camera_path,
            )
        )
    facility_path = None
    surface_files = manifest.get("surface_files", {})
    if isinstance(surface_files, dict) and surface_files.get("facility_texture_reference"):
        candidate = resolve_path(root, surface_files["facility_texture_reference"])
        if candidate.exists():
            facility_path = candidate
    return Dataset(
        root=root,
        manifest=manifest,
        layout=layout,
        views=views,
        marking_names=marking_names,
        facility_reference_path=facility_path,
    )


def camera_signature(dataset: Dataset, view: ViewData) -> dict[str, Any]:
    return {
        "view_id": view.view_id,
        "image_sha256": _sha256_file(view.image_path),
        "camera_sha256": hashlib.sha256(
            json.dumps(
                {
                    "intrinsics": view.camera.intrinsics.tolist(),
                    "extrinsics": view.camera.extrinsics.tolist(),
                    "width": view.camera.width,
                    "height": view.camera.height,
                },
                sort_keys=True,
            ).encode("utf-8")
        ).hexdigest(),
    }
