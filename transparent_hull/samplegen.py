"""Deterministic, self-contained inspection-sample bundle generator."""

from __future__ import annotations

import csv
import hashlib
import json
import shutil
from pathlib import Path

import numpy as np

from .colorref import analytic_shell_reference, write_reference_csv
from .models import Layer, Pit, Scene, ThicknessPoint, Cabin, Camera, InterfaceMesh
from .validation import validate_scene


WIDTH = 80
HEIGHT = 60
LAYER_NAMES = ("primer", "anti_corrosion", "sealer", "topcoat")
LAYER_COLORS = (
    np.array([0.16, 0.36, 0.62]),
    np.array([0.21, 0.49, 0.31]),
    np.array([0.57, 0.39, 0.17]),
    np.array([0.34, 0.30, 0.63]),
)
LAYER_IOR = (1.52, 1.46, 1.58, 1.50)
LAYER_THICKNESS = (0.028, 0.024, 0.018, 0.014)


def _grid_mesh(
    *,
    layer_id: int,
    interface_id: str,
    source: str,
    xmin: float,
    xmax: float,
    ymin: float,
    ymax: float,
    nx: int,
    ny: int,
    zfunc,
) -> InterfaceMesh:
    xs = np.linspace(xmin, xmax, nx, dtype=np.float64)
    ys = np.linspace(ymin, ymax, ny, dtype=np.float64)
    xx, yy = np.meshgrid(xs, ys)
    zz = zfunc(xx, yy)
    vertices = np.stack([xx.ravel(), yy.ravel(), zz.ravel()], axis=1)
    triangles: list[tuple[int, int, int]] = []
    for j in range(ny - 1):
        for i in range(nx - 1):
            a = j * nx + i
            b = a + 1
            c = a + nx
            d = c + 1
            triangles.append((a, c, b))
            triangles.append((b, c, d))
    return InterfaceMesh(
        layer_id=layer_id,
        interface_id=interface_id,
        source=source,
        vertices=vertices,
        triangles=np.asarray(triangles, dtype=np.int64),
    )


def _background(seed: int) -> np.ndarray:
    rng = np.random.default_rng(seed + 91)
    yy, xx = np.mgrid[0:HEIGHT, 0:WIDTH]
    base = 0.055 + 0.035 * xx / WIDTH + 0.025 * yy / HEIGHT
    lights = (
        0.18 * np.exp(-((xx - 14) ** 2 + (yy - 12) ** 2) / 90.0)
        + 0.12 * np.exp(-((xx - 63) ** 2 + (yy - 46) ** 2) / 120.0)
    )
    grain = rng.normal(0.0, 0.012, size=(HEIGHT, WIDTH))
    rgb = np.stack(
        [
            0.55 * base + lights + grain,
            0.60 * base + 0.85 * lights + grain,
            0.70 * base + 0.75 * lights + grain,
        ],
        axis=-1,
    )
    return np.clip(rgb, 0.0, 1.0)


def _weld_image(seed: int) -> np.ndarray:
    rng = np.random.default_rng(seed + 173)
    yy, xx = np.mgrid[0:HEIGHT, 0:WIDTH]
    seam = 0.22 + 0.55 * np.exp(-((xx - (0.56 * WIDTH + 0.07 * yy)) ** 2) / 10.0)
    ripple = 0.05 * np.sin(yy / 4.0 + 0.3 * xx / WIDTH)
    return np.clip(seam + ripple + rng.normal(0.0, 0.025, (HEIGHT, WIDTH)), 0.0, 1.0)


def _pits(seed: int, layer_count: int, occluded: bool) -> tuple[Pit, ...]:
    rng = np.random.default_rng(seed + 211)
    if occluded:
        center_u = 0.50 * WIDTH + rng.uniform(-1.5, 1.5)
        center_v = 0.50 * HEIGHT + rng.uniform(-1.5, 1.5)
        return (
            Pit(
                pit_id="PIT-OCCLUDED-01",
                center_u=float(center_u),
                center_v=float(center_v),
                radius_px=8.0,
                depth_max_m=0.014,
                max_layer_visible_expectation=1,
            ),
        )
    return (
        Pit(
            pit_id="PIT-RIGHT-01",
            center_u=54.0,
            center_v=30.0,
            radius_px=7.0,
            depth_max_m=0.012,
            max_layer_visible_expectation=2 if layer_count >= 4 else 1,
        ),
        Pit(
            pit_id="PIT-LEFT-02",
            center_u=24.0,
            center_v=31.0,
            radius_px=8.0,
            depth_max_m=0.009,
            max_layer_visible_expectation=2 if layer_count >= 4 else 1,
        ),
    )


def _pit_depth_field(pits: tuple[Pit, ...]) -> np.ndarray:
    yy, xx = np.mgrid[0:HEIGHT, 0:WIDTH]
    field = np.zeros((HEIGHT, WIDTH), dtype=np.float64)
    for pit in pits:
        r2 = (xx - pit.center_u) ** 2 + (yy - pit.center_v) ** 2
        rho = np.sqrt(r2) / pit.radius_px
        bowl = np.where(rho <= 1.0, (1.0 - rho**2) ** 2, 0.0)
        field += pit.depth_max_m * bowl
    return field


def _boundary_z(
    index: int,
    layer_count: int,
    x: np.ndarray,
    y: np.ndarray,
    phases: np.ndarray,
) -> np.ndarray:
    thicknesses = LAYER_THICKNESS[:layer_count]
    base = -float(np.sum(thicknesses[index:]))
    undulation = (
        0.0016 * np.sin((x + phases[index, 0]) / 0.17 * 2.0 * np.pi)
        * np.cos((y + phases[index, 1]) / 0.13 * 2.0 * np.pi)
        + 0.0009 * np.sin((x + y + phases[index, 2]) / 0.09 * 2.0 * np.pi)
    )
    anomaly = np.zeros_like(x)
    if index == 1:
        anomaly = -0.0048 * np.exp(
            -((x + 0.205) ** 2 / (2 * 0.075**2) + (y - 0.015) ** 2 / (2 * 0.055**2))
        )
    return base + undulation + anomaly


def _partial_mask(index: int, layer_count: int, occluded: bool) -> bool:
    return (not occluded) and layer_count >= 4 and index == 3


def _make_scene(
    *,
    seed: int,
    layer_count: int,
    occluded: bool,
    scene_id: str,
) -> tuple[Scene, dict, dict]:
    rng = np.random.default_rng(seed)
    phases = rng.uniform(0.0, 0.25, size=(max(layer_count, 1), 3))
    layers: list[Layer] = []
    mesh_arrays: dict[str, np.ndarray] = {}
    layer_meta: list[dict] = []

    if occluded:
        opacities = (0.76, 0.71, 0.66, 0.60)
    else:
        opacities = (0.62, 0.58, 0.54, 0.50)

    for i in range(layer_count):
        partial = _partial_mask(i, layer_count, occluded)
        xmin = 0.0 if partial else -0.48
        zfunc = lambda x, y, idx=i: _boundary_z(idx, layer_count, x, y, phases)
        mesh = _grid_mesh(
            layer_id=i,
            interface_id=f"IF-L{i}",
            source=f"scene.npz:layer_{i}_vertices",
            xmin=xmin,
            xmax=0.48,
            ymin=-0.32,
            ymax=0.32,
            nx=7 if partial else 9,
            ny=7,
            zfunc=zfunc,
        )
        layers.append(
            Layer(
                layer_id=i,
                name=LAYER_NAMES[i],
                opacity=float(opacities[i]),
                ior=float(LAYER_IOR[i]),
                nominal_thickness=float(LAYER_THICKNESS[i]),
                base_rgb=LAYER_COLORS[i].copy(),
                mesh=mesh,
            )
        )
        mesh_arrays[f"layer_{i}_vertices"] = mesh.vertices
        mesh_arrays[f"layer_{i}_triangles"] = mesh.triangles
        layer_meta.append(
            {
                "layer_id": i,
                "name": LAYER_NAMES[i],
                "opacity": float(opacities[i]),
                "ior": float(LAYER_IOR[i]),
                "nominal_thickness": float(LAYER_THICKNESS[i]),
                "base_rgb": [float(x) for x in LAYER_COLORS[i]],
                "interface": {
                    "interface_id": f"IF-L{i}",
                    "vertex_key": f"layer_{i}_vertices",
                    "triangle_key": f"layer_{i}_triangles",
                },
            }
        )

    substrate = _grid_mesh(
        layer_id=-1,
        interface_id="IF-SUBSTRATE",
        source="scene.npz:substrate_vertices",
        xmin=-0.58,
        xmax=0.58,
        ymin=-0.42,
        ymax=0.42,
        nx=2,
        ny=2,
        zfunc=lambda x, y: np.zeros_like(x),
    )
    mesh_arrays["substrate_vertices"] = substrate.vertices
    mesh_arrays["substrate_triangles"] = substrate.triangles

    pits = _pits(seed, layer_count, occluded)
    pit_depth = _pit_depth_field(pits)
    mesh_arrays["pit_depth"] = pit_depth
    background = _background(seed)
    camera = Camera(
        width=WIDTH,
        height=HEIGHT,
        position=np.array([0.0, 0.0, -1.4]),
        target=np.array([0.0, 0.0, 0.0]),
        up=np.array([0.0, 1.0, 0.0]),
        fov_y_deg=50.0,
        background_rgb=background,
    )

    cabins = (
        Cabin("CAB-01", np.array([-0.30, -0.15, 0.02])),
        Cabin("CAB-02", np.array([0.00, 0.18, 0.04])),
        Cabin("CAB-03", np.array([0.31, -0.08, 0.03])),
    )
    n_points = 12
    xs = rng.uniform(-0.42, 0.42, n_points)
    ys = rng.uniform(-0.26, 0.26, n_points)
    values = rng.normal(14.2, 0.7, n_points)
    measurements = tuple(
        ThicknessPoint(
            point_id=f"UT-{i + 1:03d}",
            cabin_id=cabins[i % len(cabins)].cabin_id,
            x=float(xs[i]),
            y=float(ys[i]),
            thickness_mm=float(values[i]),
        )
        for i in range(n_points)
    )
    color_ref = analytic_shell_reference()
    scene = Scene(
        scene_id=scene_id,
        seed=seed,
        camera=camera,
        layers=tuple(layers),
        substrate=substrate,
        pit_depth=pit_depth,
        pits=pits,
        color_reference=color_ref,
        measurements=measurements,
        cabins=cabins,
        weld_image=_weld_image(seed),
        panel_extent=(-0.48, 0.48, -0.32, 0.32),
        source_dir="",
        metadata={},
    )
    metadata = {
        "format_version": 1,
        "seed": seed,
        "scene_id": scene_id,
        "coordinate_system": {
            "units": "m",
            "camera_axis": "camera at negative z looking toward +z",
            "substrate": "z=0, pit depth increases +z",
        },
        "camera": {
            "width": WIDTH,
            "height": HEIGHT,
            "position": [0.0, 0.0, -1.4],
            "target": [0.0, 0.0, 0.0],
            "up": [0.0, 1.0, 0.0],
            "fov_y_deg": 50.0,
            "background_file": "background_cabin.npy",
        },
        "panel_extent": [-0.48, 0.48, -0.32, 0.32],
        "substrate": {
            "interface_id": "IF-SUBSTRATE",
            "vertex_key": "substrate_vertices",
            "triangle_key": "substrate_triangles",
        },
        "pit_depth_key": "pit_depth",
        "layers": layer_meta,
        "pits": [
            {
                "pit_id": p.pit_id,
                "center_u": p.center_u,
                "center_v": p.center_v,
                "radius_px": p.radius_px,
                "depth_max_m": p.depth_max_m,
                "max_layer_visible_expectation": p.max_layer_visible_expectation,
            }
            for p in pits
        ],
        "input_files": {
            "measurements": "measurements.csv",
            "weld_image": "weld_image.npy",
            "cabins": "cabins.json",
            "color_reference": "sphere_shell_reference.csv",
        },
    }
    arrays = mesh_arrays
    validate_scene(scene)
    return scene, metadata, arrays


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def generate_bundle(
    output_dir: str | Path,
    *,
    seed: int = 20261206,
    layer_count: int = 4,
    occluded: bool = False,
    scene_id: str | None = None,
    clean: bool = True,
) -> Path:
    out = Path(output_dir)
    if clean and out.exists():
        shutil.rmtree(out)
    out.mkdir(parents=True, exist_ok=True)
    scene_id = scene_id or f"coating-stack-L{layer_count}-seed{seed}"
    scene, metadata, arrays = _make_scene(
        seed=seed,
        layer_count=layer_count,
        occluded=occluded,
        scene_id=scene_id,
    )
    np.savez_compressed(out / "scene.npz", **arrays)
    np.save(out / "background_cabin.npy", scene.camera.background_rgb)
    np.save(out / "weld_image.npy", scene.weld_image)
    (out / "metadata.json").write_text(
        json.dumps(metadata, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )
    with (out / "measurements.csv").open("w", newline="", encoding="utf-8") as f:
        writer = csv.writer(f)
        writer.writerow(["point_id", "cabin_id", "x", "y", "thickness_mm"])
        for p in scene.measurements:
            writer.writerow(
                [
                    p.point_id,
                    p.cabin_id,
                    f"{p.x:.10f}",
                    f"{p.y:.10f}",
                    f"{p.thickness_mm:.10f}",
                ]
            )
    cabins_payload = [
        {
            "cabin_id": c.cabin_id,
            "position": [float(x) for x in c.position],
        }
        for c in scene.cabins
    ]
    (out / "cabins.json").write_text(
        json.dumps(cabins_payload, indent=2) + "\n", encoding="utf-8"
    )
    write_reference_csv(out / "sphere_shell_reference.csv", scene.color_reference)
    files = [
        "scene.npz",
        "background_cabin.npy",
        "weld_image.npy",
        "metadata.json",
        "measurements.csv",
        "cabins.json",
        "sphere_shell_reference.csv",
    ]
    manifest = {
        "generator": "transparent_hull.samplegen",
        "seed": seed,
        "layer_count": layer_count,
        "occluded_preset": occluded,
        "scene_id": scene_id,
        "files_sha256": {name: _sha256(out / name) for name in files},
    }
    (out / "generation_manifest.json").write_text(
        json.dumps(manifest, indent=2, sort_keys=True) + "\n", encoding="utf-8"
    )
    return out
