from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
from typing import Any

import numpy as np

from .errors import ERROR_CODES, business_error

FORMAT_VERSION = "garden-texture-pipeline/v1"
PACKAGE_NAME = "landscape_texture"
LATENT_DIM = 8
DEFAULT_TILE_SIZE = 16
DEFAULT_STEPS = 8
DEFAULT_COLOR_THRESHOLD = 18.0
DEFAULT_DENSITY_THRESHOLD = 0.15

VIEW_ORDER = ["front", "left_oblique", "right_oblique", "overhead"]
VIEW_NAMES = {
    "front": "正视",
    "left_oblique": "左斜",
    "right_oblique": "右斜",
    "overhead": "俯瞰",
}


def block_id(block_index: int, block_grid: tuple[int, int] | list[int]) -> str:
    return f"B{int(block_index):05d}"


def block_index_from_rc(block_row: int, block_col: int, block_cols: int) -> int:
    return int(block_row * block_cols + block_col)


def ensure_dir(path: str | Path) -> Path:
    result = Path(path)
    result.mkdir(parents=True, exist_ok=True)
    return result


def canonical_json_bytes(obj: Any) -> bytes:
    text = json.dumps(obj, ensure_ascii=False, indent=2, sort_keys=True, allow_nan=False)
    return (text + "\n").encode("utf-8")


def write_json(path: str | Path, obj: Any) -> Path:
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    data = canonical_json_bytes(obj)
    tmp = target.with_name(f".{target.name}.tmp-{os.getpid()}")
    tmp.write_bytes(data)
    os.replace(tmp, target)
    return target


def read_json(path: str | Path) -> Any:
    return json.loads(Path(path).read_text(encoding="utf-8"))


def write_bytes(path: str | Path, data: bytes) -> Path:
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = target.with_name(f".{target.name}.tmp-{os.getpid()}")
    tmp.write_bytes(data)
    os.replace(tmp, target)
    return target


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def sha256_file(path: str | Path, chunk_size: int = 1 << 20) -> str:
    digest = hashlib.sha256()
    with Path(path).open("rb") as handle:
        while True:
            chunk = handle.read(chunk_size)
            if not chunk:
                break
            digest.update(chunk)
    return digest.hexdigest()


def array_sha256(array: np.ndarray) -> str:
    return sha256_bytes(np.ascontiguousarray(array).tobytes())


def _finite_number(value: Any) -> float:
    try:
        result = float(value)
    except (TypeError, ValueError) as exc:
        raise ValueError("not a number") from exc
    if not np.isfinite(result):
        raise ValueError("non-finite number")
    return result


def _validate_matrix(value: Any, shape: tuple[int, ...], code: str, label: str) -> np.ndarray:
    try:
        array = np.asarray(value, dtype=np.float64)
    except (TypeError, ValueError) as exc:
        raise business_error(code, {"field": label, "expected_shape": list(shape)}, f"{label} 无法转换为数值矩阵。") from exc
    if array.shape != shape or not np.all(np.isfinite(array)):
        raise business_error(
            code,
            {"field": label, "expected_shape": list(shape), "actual_shape": list(array.shape)},
            f"{label} 维度不符：期望 {list(shape)}，实际 {list(array.shape)}。",
        )
    return array


def validate_sample(sample: dict[str, Any]) -> dict[str, Any]:
    if not isinstance(sample, dict):
        raise business_error("LT-E1004", {"actual_type": type(sample).__name__}, "样本必须是 JSON 对象。")

    for key in ["scheme_id", "seed", "block_grid", "terrain", "vegetation", "sun", "cameras"]:
        if key not in sample:
            raise business_error("LT-E1004", {"missing_field": key}, f"样本缺少必需字段 `{key}`。")

    if not isinstance(sample["scheme_id"], str) or not sample["scheme_id"].strip():
        raise business_error("LT-E1004", {"field": "scheme_id"}, "scheme_id 必须是非空字符串。")

    try:
        seed = int(sample["seed"])
    except (TypeError, ValueError) as exc:
        raise business_error("LT-E1005", {"field": "seed"}, "随机种子必须是整数。") from exc
    if seed < 0 or seed > 0xFFFFFFFFFFFFFFFF:
        raise business_error("LT-E1005", {"seed": seed}, "随机种子必须在 0 到 2^64-1 之间。")
    sample["seed"] = seed

    steps = int(sample.get("steps", DEFAULT_STEPS))
    if not 1 <= steps <= 256:
        raise business_error("LT-E1005", {"steps": steps}, "生成步数必须在 1 到 256 之间。")
    sample["steps"] = steps

    tile_size = int(sample.get("tile_size", DEFAULT_TILE_SIZE))
    if not 4 <= tile_size <= 128:
        raise business_error("LT-E1005", {"tile_size": tile_size}, "纹理块像素边长必须在 4 到 128 之间。")
    sample["tile_size"] = tile_size

    grid = sample["block_grid"]
    if not isinstance(grid, (list, tuple)) or len(grid) != 2:
        raise business_error("LT-E1004", {"field": "block_grid"}, "block_grid 必须是 [块行数, 块列数]。")
    block_rows, block_cols = int(grid[0]), int(grid[1])
    if not 1 <= block_rows <= 256 or not 1 <= block_cols <= 256:
        raise business_error("LT-E1005", {"block_grid": grid}, "纹理块网格每维必须在 1 到 256 之间。")
    sample["block_grid"] = [block_rows, block_cols]

    terrain = sample["terrain"]
    if not isinstance(terrain, dict):
        raise business_error("LT-E1004", {"field": "terrain"}, "terrain 必须是对象。")
    extent = terrain.get("extent")
    if not isinstance(extent, (list, tuple)) or len(extent) != 4:
        raise business_error("LT-E1004", {"field": "terrain.extent"}, "terrain.extent 必须是 [xmin,xmax,ymin,ymax]。")
    try:
        xmin, xmax, ymin, ymax = (_finite_number(v) for v in extent)
    except ValueError as exc:
        raise business_error("LT-E1004", {"extent": extent}, "场地范围必须是有限数值。") from exc
    if not xmin < xmax or not ymin < ymax:
        raise business_error("LT-E1004", {"extent": extent}, "场地范围必须满足 xmin<xmax 且 ymin<ymax。")
    sample["terrain"]["extent"] = [xmin, xmax, ymin, ymax]

    elevation = terrain.get("elevation")
    if elevation is None:
        raise business_error("LT-E1004", {"field": "terrain.elevation"}, "缺少高程网格 terrain.elevation。")
    try:
        elev_array = np.asarray(elevation, dtype=np.float64)
    except (TypeError, ValueError) as exc:
        raise business_error("LT-E1004", {"field": "terrain.elevation"}, "高程网格必须是二维数值数组。") from exc
    if elev_array.ndim != 2 or not np.all(np.isfinite(elev_array)):
        raise business_error("LT-E1004", {"field": "terrain.elevation", "shape": list(elev_array.shape)}, "高程网格必须是有限二维数组。")
    if elev_array.shape[0] < block_rows or elev_array.shape[1] < block_cols:
        raise business_error(
            "LT-E1004",
            {"elevation_shape": list(elev_array.shape), "block_grid": [block_rows, block_cols]},
            "高程网格分辨率不能小于纹理块网格。",
        )
    sample["terrain"]["elevation"] = elev_array.tolist()

    aspect = terrain.get("aspect")
    if aspect is None:
        raise business_error("LT-E1001", {"field": "terrain.aspect"}, ERROR_CODES["LT-E1001"])
    try:
        aspect_array = np.asarray(aspect, dtype=np.float64)
    except (TypeError, ValueError) as exc:
        raise business_error("LT-E1001", {"field": "terrain.aspect"}, "坡向网格必须是二维数值数组。") from exc
    if aspect_array.ndim != 2 or aspect_array.shape != elev_array.shape or not np.all(np.isfinite(aspect_array)):
        raise business_error(
            "LT-E1001",
            {"aspect_shape": list(aspect_array.shape), "elevation_shape": list(elev_array.shape)},
            "坡向网格缺失、维度与高程网格不符或包含非有限值。",
        )
    sample["terrain"]["aspect"] = aspect_array.tolist()
    if "slope" in terrain and terrain["slope"] is not None:
        slope_array = np.asarray(terrain["slope"], dtype=np.float64)
        if slope_array.shape != elev_array.shape or not np.all(np.isfinite(slope_array)):
            raise business_error("LT-E1004", {"field": "terrain.slope"}, "坡度网格维度或数值非法。")
        sample["terrain"]["slope"] = slope_array.tolist()

    vegetation = sample["vegetation"]
    if not isinstance(vegetation, list) or not vegetation:
        raise business_error("LT-E1004", {"field": "vegetation"}, "植被配置清单必须是非空数组。")
    seen_ids: set[str] = set()
    for position, entry in enumerate(vegetation):
        if not isinstance(entry, dict):
            raise business_error("LT-E1004", {"vegetation_index": position}, "植被条目必须是对象。")
        entry_id = str(entry.get("id", "")).strip()
        species = str(entry.get("species", "")).strip()
        if not entry_id or not species:
            raise business_error("LT-E1004", {"vegetation_index": position}, "植被条目必须包含 id 和 species。")
        if entry_id in seen_ids:
            raise business_error("LT-E1004", {"entry_id": entry_id}, f"植被条目 ID 重复：{entry_id}。")
        seen_ids.add(entry_id)

        if "x" in entry and "y" in entry:
            try:
                entry_x, entry_y = _finite_number(entry["x"]), _finite_number(entry["y"])
            except ValueError as exc:
                raise business_error("LT-E1002", {"entry_id": entry_id}, "植被条目坐标必须是有限数值。") from exc
            entry["x"], entry["y"] = entry_x, entry_y
            if not (xmin <= entry_x <= xmax and ymin <= entry_y <= ymax):
                raise business_error(
                    "LT-E1002",
                    {"entry_id": entry_id, "x": entry_x, "y": entry_y, "extent": [xmin, xmax, ymin, ymax]},
                    ERROR_CODES["LT-E1002"],
                )
        elif isinstance(entry.get("bounds"), (list, tuple)) and len(entry["bounds"]) == 4:
            try:
                bx0, by0, bx1, by1 = (_finite_number(v) for v in entry["bounds"])
            except ValueError as exc:
                raise business_error("LT-E1002", {"entry_id": entry_id}, "植被条目的 bounds 必须是有限数值。") from exc
            if not (xmin <= bx0 <= xmax and xmin <= bx1 <= xmax and ymin <= by0 <= ymax and ymin <= by1 <= ymax):
                raise business_error("LT-E1002", {"entry_id": entry_id, "bounds": list(entry["bounds"]), "extent": [xmin, xmax, ymin, ymax]}, ERROR_CODES["LT-E1002"])
            entry["bounds"] = [bx0, by0, bx1, by1]
        else:
            raise business_error("LT-E1004", {"entry_id": entry_id}, "植被条目必须提供 x/y 或四元 bounds。")

        density = float(entry.get("density", 1.0))
        if not np.isfinite(density) or not 0.0 <= density <= 1.0:
            raise business_error("LT-E1004", {"entry_id": entry_id, "density": density}, "植被密度必须在 [0,1]。")
        entry["density"] = density
        radius = float(entry.get("radius", 1.0))
        if not np.isfinite(radius) or radius < 0:
            raise business_error("LT-E1004", {"entry_id": entry_id, "radius": radius}, "植被半径必须是非负数值。")
        entry["radius"] = radius

    sun = sample["sun"]
    if not isinstance(sun, list) or not sun:
        raise business_error("LT-E1004", {"field": "sun"}, "逐时日照条件必须是非空数组。")
    for index, record in enumerate(sun):
        if not isinstance(record, dict):
            raise business_error("LT-E1004", {"sun_index": index}, "日照记录必须是对象。")
        try:
            azimuth = _finite_number(record.get("azimuth_deg", record.get("azimuth")))
            intensity = _finite_number(record.get("intensity", record.get("strength", 1.0)))
        except ValueError as exc:
            raise business_error("LT-E1004", {"sun_index": index}, "日照方位与强度必须是有限数值。") from exc
        if not 0.0 <= azimuth <= 360.0 or not 0.0 <= intensity <= 1.0:
            raise business_error("LT-E1004", {"sun_index": index, "azimuth_deg": azimuth, "intensity": intensity}, "日照方位应在 [0,360]，强度应在 [0,1]。")
        duration = float(record.get("duration_hours", 1.0))
        if not np.isfinite(duration) or duration <= 0:
            raise business_error("LT-E1004", {"sun_index": index}, "日照时长必须为正数。")
        record["azimuth_deg"] = azimuth
        record["intensity"] = intensity
        record["duration_hours"] = duration

    cameras = sample["cameras"]
    if not isinstance(cameras, list) or not cameras:
        raise business_error("LT-E1004", {"field": "cameras"}, "相机参数必须是非空数组。")
    camera_ids: set[str] = set()
    for index, camera in enumerate(cameras):
        if not isinstance(camera, dict):
            raise business_error("LT-E1003", {"camera_index": index}, "相机参数必须是对象。")
        camera_id = str(camera.get("id", f"camera_{index:02d}"))
        if camera_id in camera_ids:
            raise business_error("LT-E1003", {"camera_id": camera_id}, f"相机 ID 重复：{camera_id}。")
        camera_ids.add(camera_id)
        width = int(camera.get("width", 0))
        height = int(camera.get("height", 0))
        if width <= 0 or height <= 0:
            raise business_error("LT-E1003", {"camera_id": camera_id}, "相机图像宽高必须为正整数。")
        camera["width"], camera["height"] = width, height
        matrix_specs = [
            ("intrinsic_matrix", ["intrinsic_matrix", "K"], (3, 3)),
            ("extrinsic_R", ["extrinsic_R", "R"], (3, 3)),
            ("extrinsic_t", ["extrinsic_t", "t"], (3,)),
        ]
        for canonical, aliases, shape in matrix_specs:
            source_key = next((key for key in aliases if key in camera), None)
            if source_key is None:
                raise business_error("LT-E1003", {"camera_id": camera_id, "field": canonical}, f"相机缺少 {canonical}。")
            matrix = _validate_matrix(camera[source_key], shape, "LT-E1003", f"camera[{camera_id}].{canonical}")
            camera[canonical] = matrix.tolist()
            for alias in aliases:
                if alias != canonical:
                    camera.pop(alias, None)

    occluders = sample.get("occluders", [])
    if occluders is None:
        occluders = []
    if not isinstance(occluders, list):
        raise business_error("LT-E1004", {"field": "occluders"}, "occluders 必须是数组。")
    for index, occluder in enumerate(occluders):
        if not isinstance(occluder, dict) or not occluder.get("id"):
            raise business_error("LT-E1004", {"occluder_index": index}, "遮挡体必须包含 id。")

    style = sample.get("texture_style", "procedural")
    if style not in {"procedural", "analytic"}:
        raise business_error("LT-E1004", {"texture_style": style}, "texture_style 只能是 procedural 或 analytic。")
    sample["texture_style"] = style
    return sample


def load_sample(path: str | Path) -> dict[str, Any]:
    sample = read_json(path)
    return validate_sample(sample)
