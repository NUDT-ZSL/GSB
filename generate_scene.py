#!/usr/bin/env python3
"""固定种子生成街区展陈核验场景与采样配置。

运行: python generate_scene.py --output generated
同一命令重复运行会写出字节一致的 JSON（所有几何与随机系数均来自固定种子）。
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

import numpy as np

from gsb_render.io_utils import dump_json

SEED = 20261206


def box_triangles(center: list[float], size: list[float]) -> np.ndarray:
    cx, cy, cz = center
    sx, sy, sz = (value / 2.0 for value in size)
    corners = np.array([
        [cx - sx, cy - sy, cz - sz],
        [cx + sx, cy - sy, cz - sz],
        [cx + sx, cy + sy, cz - sz],
        [cx - sx, cy + sy, cz - sz],
        [cx - sx, cy - sy, cz + sz],
        [cx + sx, cy - sy, cz + sz],
        [cx + sx, cy + sy, cz + sz],
        [cx - sx, cy + sy, cz + sz],
    ])
    faces = [
        (0, 3, 2, 1), (4, 5, 6, 7),
        (0, 1, 5, 4), (1, 2, 6, 5),
        (2, 3, 7, 6), (3, 0, 4, 7),
    ]
    triangles = []
    for a, b, c, d in faces:
        triangles.append(corners[[a, b, c]])
        triangles.append(corners[[a, c, d]])
    return np.asarray(triangles)


def grid_panel_triangles(
    *,
    axis: str,
    center: list[float],
    width: float,
    height: float,
    nx: int,
    nz: int,
    curvature: float = 0.0,
) -> np.ndarray:
    """生成 x-z 或 y-z 方向的细分三角面板；axis 为面板法向大致方向。"""
    cx, cy, cz = center
    us = np.linspace(-width / 2.0, width / 2.0, nx + 1)
    zs = np.linspace(cz - height / 2.0, cz + height / 2.0, nz + 1)
    grid = np.zeros((nz + 1, nx + 1, 3), dtype=float)
    for j, z in enumerate(zs):
        for i, u in enumerate(us):
            if axis == "y":
                bow = curvature * (1.0 - (u / (width / 2.0)) ** 2) if curvature else 0.0
                grid[j, i] = [cx + u, cy + bow, z]
            elif axis == "x":
                grid[j, i] = [cx + (curvature * (1.0 - (u / (width / 2.0)) ** 2) if curvature else 0.0), cy + u, z]
            elif axis == "z":
                grid[j, i] = [cx + u, cy + (curvature * (1.0 - (u / (width / 2.0)) ** 2) if curvature else 0.0), cz + z * 0.0]
                grid[j, i, 2] = cz
            else:
                raise ValueError(axis)
    triangles = []
    for j in range(nz):
        for i in range(nx):
            p00 = grid[j, i]
            p10 = grid[j, i + 1]
            p01 = grid[j + 1, i]
            p11 = grid[j + 1, i + 1]
            triangles.append(np.stack([p00, p10, p11]))
            triangles.append(np.stack([p00, p11, p01]))
    return np.asarray(triangles)


def top_panel_triangles(cx: float, cy: float, z: float, width: float, depth: float, nx: int, ny: int) -> np.ndarray:
    xs = np.linspace(cx - width / 2, cx + width / 2, nx + 1)
    ys = np.linspace(cy - depth / 2, cy + depth / 2, ny + 1)
    grid = np.zeros((ny + 1, nx + 1, 3))
    for j, y in enumerate(ys):
        for i, x in enumerate(xs):
            grid[j, i] = [x, y, z]
    triangles = []
    for j in range(ny):
        for i in range(nx):
            p00, p10 = grid[j, i], grid[j, i + 1]
            p01, p11 = grid[j + 1, i], grid[j + 1, i + 1]
            triangles.extend([np.stack([p00, p10, p11]), np.stack([p00, p11, p01])])
    return np.asarray(triangles)


def build_materials() -> dict:
    return {
        "glass_clear": {
            "type": "dielectric",
            "ior": 1.52,
            "roughness": 0.012,
            "transmission": 0.97,
            "base_color": [0.90, 0.97, 1.00],
            "description": "展柜低铁玻璃：I 0R 1.52，微粗糙 0.012",
        },
        "glass_edge": {
            "type": "dielectric",
            "ior": 1.52,
            "roughness": 0.045,
            "transmission": 0.92,
            "base_color": [0.78, 0.92, 0.98],
            "description": "玻璃磨边：粗糙度更高，边缘 Fresnel 更强",
        },
        "water": {
            "type": "water",
            "ior": 1.333,
            "roughness": 0.006,
            "transmission": 0.94,
            "base_color": [0.72, 0.88, 0.96],
            "description": "天井水面：高度场法线 + IOR 1.333",
        },
        "old_photo": {
            "type": "diffuse",
            "albedo": [0.62, 0.52, 0.38],
            "roughness": 0.78,
            "albedo_pattern": "deterministic_old_street_seed_20261206",
            "description": "街区历史照片相纸",
        },
        "street_photo_wall": {
            "type": "diffuse",
            "albedo": [0.48, 0.42, 0.34],
            "roughness": 0.82,
            "albedo_pattern": "panorama_old_block",
            "description": "弧形展陈背景历史长卷",
        },
        "caustic_screen": {
            "type": "diffuse",
            "albedo": [0.86, 0.84, 0.76],
            "roughness": 0.92,
            "description": "焦散接收屏/浅色展墙面",
        },
        "floor_stone": {
            "type": "diffuse",
            "albedo": [0.34, 0.33, 0.31],
            "roughness": 0.68,
            "description": "走廊石材地面",
        },
        "pool_tile": {
            "type": "diffuse",
            "albedo": [0.18, 0.31, 0.34],
            "roughness": 0.55,
            "description": "天井池底釉砖",
        },
        "dark_frame": {
            "type": "diffuse",
            "albedo": [0.075, 0.060, 0.050],
            "roughness": 0.42,
            "description": "展柜深色金属/木框",
        },
        "stone_rim": {
            "type": "diffuse",
            "albedo": [0.43, 0.42, 0.39],
            "roughness": 0.72,
            "description": "天井石材池沿",
        },
    }


def build_lights() -> list[dict]:
    return [
        {
            "id": "area_glass_warm",
            "type": "area",
            "position": [-2.45, -0.72, 3.05],
            "half_u": [0.82, 0.0, 0.0],
            "half_v": [0.0, 0.0, 0.28],
            "radiance": [1.00, 0.82, 0.62],
            "power_weight": 8.0,
            "purpose": "左侧玻璃展柜暖色面光源",
        },
        {
            "id": "area_corridor_cool",
            "type": "area",
            "position": [2.25, 2.15, 3.45],
            "half_u": [0.95, 0.0, 0.0],
            "half_v": [0.0, 0.0, 0.24],
            "radiance": [0.66, 0.80, 1.00],
            "power_weight": 6.0,
            "purpose": "走廊与天井冷色面光源",
        },
        {
            "id": "sphere_glass_edge",
            "type": "sphere",
            "position": [0.92, -0.50, 1.22],
            "radius": 0.055,
            "radiance": [1.00, 0.48, 0.20],
            "power_weight": 3.2,
            "purpose": "靠近中心展柜玻璃右边缘的小立体角暖球灯",
        },
        {
            "id": "sphere_courtyard_water",
            "type": "sphere",
            "position": [0.15, 2.55, 0.72],
            "radius": 0.10,
            "radiance": [0.72, 0.88, 1.00],
            "power_weight": 2.6,
            "purpose": "天井水面上方球光源，产生反射焦散",
        },
    ]


def build_cabinets(primitives: list[dict]) -> None:
    cabinet_centers = [-2.4, 0.0, 2.4]
    for cabinet_index, cx in enumerate(cabinet_centers):
        prefix = f"cabinet_{'left' if cabinet_index == 0 else 'center' if cabinet_index == 1 else 'right'}"
        cy = -1.0
        width = 1.50
        depth = 0.65
        z_bottom = 0.18
        z_top = 2.15
        z_center = (z_bottom + z_top) / 2.0
        height = z_top - z_bottom
        front_y = cy + depth / 2.0

        base_triangles = box_triangles([cx, cy, 0.09], [width + 0.10, depth + 0.10, 0.18])
        primitives.append({
            "id": f"{prefix}_base",
            "kind": "triangle_mesh",
            "material": "dark_frame",
            "triangles": base_triangles.tolist(),
            "metadata": {"cabinet": prefix, "part": "base"},
        })

        front_curvature = 0.055 if prefix == "cabinet_center" else 0.012
        front = grid_panel_triangles(
            axis="y",
            center=[cx, front_y, z_center],
            width=width,
            height=height,
            nx=8,
            nz=6,
            curvature=front_curvature,
        )
        primitives.append({
            "id": f"{prefix}_glass_front",
            "kind": "triangle_mesh",
            "material": "glass_clear",
            "triangles": front.tolist(),
            "metadata": {"cabinet": prefix, "part": "front", "grid": [8, 6], "curvature_m": front_curvature},
        })

        back = grid_panel_triangles(
            axis="y", center=[cx, cy - depth / 2.0, z_center],
            width=width, height=height, nx=6, nz=4,
        )
        primitives.append({
            "id": f"{prefix}_glass_back",
            "kind": "triangle_mesh",
            "material": "glass_clear",
            "triangles": back.tolist(),
            "metadata": {"cabinet": prefix, "part": "back", "grid": [6, 4]},
        })

        for side, sx in (("left", cx - width / 2.0), ("right", cx + width / 2.0)):
            side_panel = grid_panel_triangles(
                axis="x", center=[sx, cy, z_center],
                width=depth, height=height, nx=2, nz=4,
            )
            primitives.append({
                "id": f"{prefix}_glass_{side}",
                "kind": "triangle_mesh",
                "material": "glass_edge",
                "triangles": side_panel.tolist(),
                "metadata": {"cabinet": prefix, "part": f"side_{side}", "grid": [2, 4]},
            })

        top = top_panel_triangles(cx, cy, z_top, width, depth, 6, 2)
        primitives.append({
            "id": f"{prefix}_glass_top",
            "kind": "triangle_mesh",
            "material": "glass_clear",
            "triangles": top.tolist(),
            "metadata": {"cabinet": prefix, "part": "top", "grid": [6, 2]},
        })

        photo_vertices = np.array([
            [cx - 0.62, cy - depth / 2.0 + 0.045, 0.45],
            [cx + 0.62, cy - depth / 2.0 + 0.045, 0.45],
            [cx + 0.62, cy - depth / 2.0 + 0.045, 1.85],
            [cx - 0.62, cy - depth / 2.0 + 0.045, 1.85],
        ])
        primitives.append({
            "id": f"{prefix}_photo",
            "kind": "quad",
            "material": "old_photo",
            "vertices": photo_vertices.tolist(),
            "metadata": {"cabinet": prefix, "part": "old_photo_print"},
        })


def build_water_and_architecture(primitives: list[dict], rng: np.random.Generator) -> None:
    xmin, ymin, xmax, ymax = -4.0, 2.0, 4.0, 3.2
    nx, ny = 49, 25
    xs = np.linspace(xmin, xmax, nx)
    ys = np.linspace(ymin, ymax, ny)
    phase_a = float(rng.uniform(0.0, 2.0 * np.pi))
    phase_b = float(rng.uniform(0.0, 2.0 * np.pi))
    heights = np.zeros((ny, nx), dtype=float)
    for j, y in enumerate(ys):
        for i, x in enumerate(xs):
            wave_a = 0.014 * np.sin(1.7 * x + phase_a) * np.cos(2.2 * y - 0.3 + phase_b * 0.1)
            wave_b = 0.006 * np.sin(4.7 * x + 3.1 * y + phase_b)
            heights[j, i] = 0.020 + wave_a + wave_b
    primitives.append({
        "id": "water_surface",
        "kind": "heightfield",
        "material": "water",
        "bounds": [xmin, ymin, xmax, ymax],
        "grid": [nx, ny],
        "height_function": {
            "base_z": 0.020,
            "wave_a_amplitude": 0.014,
            "wave_a_frequency_x": 1.7,
            "wave_a_frequency_y": 2.2,
            "wave_b_amplitude": 0.006,
            "wave_b_frequency_x": 4.7,
            "wave_b_frequency_y": 3.1,
            "phase_a": phase_a,
            "phase_b": phase_b,
        },
        "heights": heights.tolist(),
        "metadata": {"surface": "courtyard_water", "normal_source": "central_difference"},
    })

    primitives.append({
        "id": "pool_bottom",
        "kind": "quad",
        "material": "pool_tile",
        "vertices": [
            [-4.12, 1.88, -0.18], [4.12, 1.88, -0.18],
            [4.12, 3.32, -0.18], [-4.12, 3.32, -0.18],
        ],
        "metadata": {"part": "pool_bottom"},
    })

    primitives.append({
        "id": "corridor_floor",
        "kind": "quad",
        "material": "floor_stone",
        "vertices": [
            [-6.0, -3.6, 0.0], [6.0, -3.6, 0.0],
            [6.0, 5.0, 0.0], [-6.0, 5.0, 0.0],
        ],
        "metadata": {"part": "corridor_floor"},
    })

    primitives.append({
        "id": "street_photo_wall",
        "kind": "quad",
        "material": "street_photo_wall",
        "vertices": [
            [-5.2, -1.85, 0.0], [5.2, -1.85, 0.0],
            [5.2, -1.85, 2.75], [-5.2, -1.85, 2.75],
        ],
        "metadata": {"part": "arc_exhibition_background_panorama"},
    })

    primitives.append({
        "id": "water_caustic_screen",
        "kind": "quad",
        "material": "caustic_screen",
        "vertices": [
            [-3.55, 1.92, 0.02], [3.55, 1.92, 0.02],
            [3.55, 1.92, 0.92], [-3.55, 1.92, 0.92],
        ],
        "metadata": {"part": "water_reflection_caustic_catcher", "faces": "+y"},
    })

    rim_specs = [
        ("water_rim_far", [0.0, 1.94, 0.08], [8.35, 0.16, 0.16]),
        ("water_rim_near", [0.0, 3.26, 0.08], [8.35, 0.16, 0.16]),
        ("water_rim_left", [-4.08, 2.60, 0.08], [0.16, 1.48, 0.16]),
        ("water_rim_right", [4.08, 2.60, 0.08], [0.16, 1.48, 0.16]),
    ]
    for pid, center, size in rim_specs:
        primitives.append({
            "id": pid,
            "kind": "triangle_mesh",
            "material": "stone_rim",
            "triangles": box_triangles(center, size).tolist(),
            "metadata": {"part": "pool_rim"},
        })


def build_cameras() -> list[dict]:
    return [
        {
            "id": "cam_arc_left",
            "position": [-2.05, 3.78, 1.66],
            "target": [-0.38, -0.78, 1.08],
            "fov_deg": 54.0,
            "width": 48,
            "height": 32,
            "arc_angle_deg": -22.0,
            "sequence_index": 0,
        },
        {
            "id": "cam_arc_center",
            "position": [0.0, 4.28, 1.66],
            "target": [0.0, -0.78, 1.10],
            "fov_deg": 52.0,
            "width": 48,
            "height": 32,
            "arc_angle_deg": 0.0,
            "sequence_index": 1,
        },
        {
            "id": "cam_arc_right",
            "position": [2.05, 3.78, 1.66],
            "target": [0.38, -0.78, 1.08],
            "fov_deg": 54.0,
            "width": 48,
            "height": 32,
            "arc_angle_deg": 22.0,
            "sequence_index": 2,
        },
    ]


def build_anchors() -> list[dict]:
    anchors = []
    for camera_id, x in [("cam_arc_left", -0.49), ("cam_arc_center", 0.0), ("cam_arc_right", 0.49)]:
        anchors.append({
            "id": f"{camera_id}_glass_sphere_direct",
            "camera_id": camera_id,
            "kind": "sphere_direct",
            "light_id": "sphere_glass_edge",
            "material": "old_photo",
            "point": [0.0, -1.275, 1.18],
            "normal": [0.0, 1.0, 0.0],
            "note": "中心展柜照片面上的小玻璃边缘球光源直射解析值",
        })
        anchors.append({
            "id": f"{camera_id}_water_plane_mirror",
            "camera_id": camera_id,
            "kind": "plane_mirror_reflection",
            "light_id": "sphere_courtyard_water",
            "material": "caustic_screen",
            "point": [x, 1.92, 0.42],
            "normal": [0.0, 1.0, 0.0],
            "mirror_primitive_id": "water_surface",
            "mirror_plane_z": 0.020,
            "note": "水面理想平面反射球光源后，在焦散接收屏上的虚像辐照度",
        })
    return anchors


def build_caustic_families() -> list[dict]:
    return [
        {
            "id": "water_reflection_caustic",
            "kind": "heightfield_reflection",
            "light_id": "sphere_courtyard_water",
            "optical_primitive_id": "water_surface",
            "receiver_primitive_id": "water_caustic_screen",
            "receiver_axis": "y",
            "receiver_value": 1.92,
            "receiver_bounds": [-3.20, 0.08, 3.20, 0.86],
            "grid": [180, 100],
            "blur_sigma_m": 0.045,
            "detection_sigma_m": 0.075,
        "region_relative_threshold": 0.18,
        "dilate_iterations": 2,
            "analytic_reference": "sphere_courtyard_water + water plane mirror virtual source",
        },
        {
            "id": "glass_refraction_caustic",
            "kind": "triangle_refraction",
            "light_id": "sphere_glass_edge",
            "optical_primitive_id": "cabinet_center_glass_front",
            "receiver_primitive_id": "cabinet_center_photo",
            "receiver_axis": "y",
            "receiver_value": -1.275,
            "receiver_bounds": [-0.60, 0.48, 0.60, 1.82],
            "grid": [160, 120],
            "blur_sigma_m": 0.026,
            "detection_sigma_m": 0.045,
        "region_relative_threshold": 0.18,
        "dilate_iterations": 2,
            "analytic_reference": "sphere_glass_edge through IOR 1.52 curved glass grid",
        },
    ]


def build_scene() -> dict:
    rng = np.random.default_rng(SEED)
    primitives: list[dict] = []
    build_cabinets(primitives)
    build_water_and_architecture(primitives, rng)
    return {
        "schema_version": "gsb-street-exhibition-scene/1.0",
        "seed": SEED,
        "title": "社区历史影像展陈馆-街区变迁叠加展示线",
        "coordinate_system": {"up": "z", "unit": "meter", "camera_motion": "arc_in_xy_plane"},
        "background_radiance": [0.012, 0.014, 0.018],
        "materials": build_materials(),
        "lights": build_lights(),
        "primitives": primitives,
        "cameras": build_cameras(),
        "reference_anchors": build_anchors(),
        "caustic_families": build_caustic_families(),
        "generator": {"script": "generate_scene.py", "seed": SEED, "numpy": np.__version__},
    }


def build_config(version: str, ratios: dict[str, float], depth: int, *, budgets: list[int]) -> dict:
    return {
        "schema_version": "gsb-render-config/1.0",
        "record_version": version,
        "seed": SEED,
        "width": 48,
        "height": 32,
        "rounds": 4,
        "samples_per_round": 8,
        "max_depth": depth,
        "strategy_ratios": ratios,
        "caustic_layers": 32768,
        "caustic_reference_layers": 65536,
        "caustic_grid": [160, 120],
        "caustic_threshold_quantile": 0.985,
        "convergence_budgets": budgets,
        "reference_samples": 32,
        "output_root": "records/versions",
        "diagnostic_path": "artifacts/last_diagnostic.json",
        "conclusion_thresholds": {
            "max_analytic_anchor_relative_error": 0.12,
            "max_reference_tracer_normalized_mae": 0.18,
            "convergence_error_ratio_max": 0.85,
            "min_caustic_regions": 2,
            "max_caustic_peak_relative_error": 0.12,
            "controlled_mis_variance_reduction_min": 0.20,
        },
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="生成固定种子街区渲染核验场景")
    parser.add_argument("--output", default="generated", help="输出目录")
    args = parser.parse_args()
    output = Path(args.output)
    output.mkdir(parents=True, exist_ok=True)

    scene = build_scene()
    dump_json(output / "street_scene.json", scene)

    configs = [
        build_config(
            "v001_balanced_mis_depth4",
            {"bsdf": 0.45, "light": 0.35, "cosine": 0.20},
            4,
            budgets=[8, 16, 32, 64],
        ),
        build_config(
            "v002_bsdf_heavy_depth2",
            {"bsdf": 0.80, "light": 0.12, "cosine": 0.08},
            2,
            budgets=[8, 16, 32],
        ),
    ]
    for config in configs:
        dump_json(output / f"config_{config['record_version']}.json", config)

    invalid_dir = output / "invalid"
    invalid_dir.mkdir(parents=True, exist_ok=True)
    bad_weight = build_config("invalid_weight", {"bsdf": 0.60, "light": 0.30, "cosine": 0.20}, 4, budgets=[8])
    dump_json(invalid_dir / "config_bad_weight.json", bad_weight)
    bad_depth = build_config("invalid_depth", {"bsdf": 0.45, "light": 0.35, "cosine": 0.20}, 12, budgets=[8])
    dump_json(invalid_dir / "config_bad_depth.json", bad_depth)

    missing_material_scene = json.loads(json.dumps(scene))
    missing_material_scene["primitives"][0]["material"] = "material_does_not_exist"
    dump_json(invalid_dir / "scene_missing_material.json", missing_material_scene)
    missing_light_scene = json.loads(json.dumps(scene))
    missing_light_scene["caustic_families"][0]["light_id"] = "light_does_not_exist"
    dump_json(invalid_dir / "scene_missing_light.json", missing_light_scene)

    print(f"已生成场景: {output / 'street_scene.json'}")
    print(f"已生成配置: {output / 'config_v001_balanced_mis_depth4.json'}")
    print(f"已生成对照版本配置: {output / 'config_v002_bsdf_heavy_depth2.json'}")
    print(f"已生成故障夹具: {invalid_dir}")


if __name__ == "__main__":
    main()
