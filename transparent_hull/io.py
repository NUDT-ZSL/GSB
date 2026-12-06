"""Deterministic sample-bundle loading."""

from __future__ import annotations

import csv
import json
from pathlib import Path
from typing import Any

import numpy as np

from .colorref import load_reference_csv
from .errors import SceneValidationError
from .models import (
    Cabin,
    Camera,
    InterfaceMesh,
    Layer,
    Pit,
    Scene,
    ThicknessPoint,
)
from .validation import validate_scene


def _required(mapping: dict[str, Any], key: str, *, what: str) -> Any:
    if key not in mapping:
        raise SceneValidationError(
            "E_ATTR", f"missing required attribute: {key}", attribute=key, object=what
        )
    return mapping[key]


def _mesh_from_npz(
    npz: Any,
    meta: dict[str, Any],
    *,
    layer_id: int,
    interface_id: str,
    path: Path,
) -> InterfaceMesh:
    try:
        vertex_key = meta["vertex_key"]
        triangle_key = meta["triangle_key"]
    except KeyError as exc:
        raise SceneValidationError(
            "E_ATTR",
            f"missing interface mesh key: {exc.args[0]}",
            layer_id=layer_id,
            interface_id=interface_id,
            source=str(path.name),
        ) from exc
    if vertex_key not in npz or triangle_key not in npz:
        missing = vertex_key if vertex_key not in npz else triangle_key
        raise SceneValidationError(
            "E_GEOM",
            f"interface mesh array missing from bundle: {missing}",
            layer_id=layer_id,
            interface_id=interface_id,
            source=f"{path.name}:{missing}",
        )
    return InterfaceMesh(
        layer_id=layer_id,
        interface_id=interface_id,
        source=f"{path.name}:{vertex_key}",
        vertices=np.asarray(npz[vertex_key], dtype=np.float64),
        triangles=np.asarray(npz[triangle_key], dtype=np.int64),
    )


def load_scene(directory: str | Path, *, validate: bool = True) -> Scene:
    root = Path(directory)
    meta_path = root / "metadata.json"
    npz_path = root / "scene.npz"
    if not meta_path.exists():
        raise SceneValidationError("E_ATTR", "missing metadata.json", path=str(meta_path))
    if not npz_path.exists():
        raise SceneValidationError("E_ATTR", "missing scene.npz", path=str(npz_path))
    metadata = json.loads(meta_path.read_text(encoding="utf-8"))
    with np.load(npz_path, allow_pickle=False) as npz:
        cam_meta = _required(metadata, "camera", what="camera")
        try:
            camera = Camera(
                width=int(cam_meta["width"]),
                height=int(cam_meta["height"]),
                position=np.asarray(cam_meta["position"], dtype=np.float64),
                target=np.asarray(cam_meta["target"], dtype=np.float64),
                up=np.asarray(cam_meta["up"], dtype=np.float64),
                fov_y_deg=float(cam_meta["fov_y_deg"]),
                background_rgb=np.load(root / "background_cabin.npy"),
            )
        except (KeyError, ValueError, TypeError) as exc:
            raise SceneValidationError(
                "E_ATTR", f"invalid camera attribute: {exc}", object="camera"
            ) from exc

        layers_meta = _required(metadata, "layers", what="layers")
        layers: list[Layer] = []
        for item in layers_meta:
            try:
                layer_id = int(item["layer_id"])
                interface_meta = item["interface"]
                opacity = float(item["opacity"])
                ior = float(item["ior"])
                nominal_thickness = float(item["nominal_thickness"])
                base_rgb = np.asarray(item["base_rgb"], dtype=np.float64)
                name = str(item["name"])
            except KeyError as exc:
                raise SceneValidationError(
                    "E_ATTR",
                    f"missing coating layer attribute: {exc.args[0]}",
                    layer_id=item.get("layer_id"),
                    interface_id=item.get("interface", {}).get("interface_id"),
                ) from exc
            interface_id = str(interface_meta["interface_id"])
            mesh = _mesh_from_npz(
                npz,
                interface_meta,
                layer_id=layer_id,
                interface_id=interface_id,
                path=npz_path,
            )
            layers.append(
                Layer(
                    layer_id=layer_id,
                    name=name,
                    opacity=opacity,
                    ior=ior,
                    nominal_thickness=nominal_thickness,
                    base_rgb=base_rgb,
                    mesh=mesh,
                )
            )

        substrate_meta = _required(metadata, "substrate", what="substrate")
        substrate_interface_id = str(
            _required(substrate_meta, "interface_id", what="substrate")
        )
        substrate = _mesh_from_npz(
            npz,
            substrate_meta,
            layer_id=-1,
            interface_id=substrate_interface_id,
            path=npz_path,
        )
        pit_depth = np.asarray(
            npz[_required(metadata, "pit_depth_key", what="pit depth")],
            dtype=np.float64,
        )

    pits_meta = _required(metadata, "pits", what="pits")
    pits = tuple(
        Pit(
            pit_id=str(item["pit_id"]),
            center_u=float(item["center_u"]),
            center_v=float(item["center_v"]),
            radius_px=float(item["radius_px"]),
            depth_max_m=float(item["depth_max_m"]),
            max_layer_visible_expectation=item.get("max_layer_visible_expectation"),
        )
        for item in pits_meta
    )
    with (root / "measurements.csv").open("r", newline="", encoding="utf-8") as f:
        measurements = tuple(
            ThicknessPoint(
                point_id=row["point_id"],
                cabin_id=row["cabin_id"],
                x=float(row["x"]),
                y=float(row["y"]),
                thickness_mm=float(row["thickness_mm"]),
            )
            for row in csv.DictReader(f)
        )
    cabins_raw = json.loads((root / "cabins.json").read_text(encoding="utf-8"))
    cabins = tuple(
        Cabin(
            cabin_id=str(item["cabin_id"]),
            position=np.asarray(item["position"], dtype=np.float64),
        )
        for item in cabins_raw
    )
    color_ref = load_reference_csv(root / "sphere_shell_reference.csv")
    extent_raw = _required(metadata, "panel_extent", what="panel extent")
    scene = Scene(
        scene_id=str(_required(metadata, "scene_id", what="scene")),
        seed=int(_required(metadata, "seed", what="scene")),
        camera=camera,
        layers=tuple(layers),
        substrate=substrate,
        pit_depth=pit_depth,
        pits=pits,
        color_reference=color_ref,
        measurements=measurements,
        cabins=cabins,
        weld_image=np.load(root / "weld_image.npy"),
        panel_extent=tuple(float(x) for x in extent_raw),
        source_dir=str(root),
        metadata=metadata,
    )
    if validate:
        validate_scene(scene)
    return scene
