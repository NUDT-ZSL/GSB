"""Character mesh / blendshape and viseme table loading with strict checks."""

from __future__ import annotations

import math
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np

from .errors import BusinessError, E_ASSET
from .util import file_sha256, load_json


_COMPONENT_ALIASES = {
    "jaw": "jaw_open",
    "jawopen": "jaw_open",
    "jaw_open": "jaw_open",
    "mouthopen": "jaw_open",
    "mouth_open": "jaw_open",
    "open": "jaw_open",
    "mouthwide": "mouth_wide",
    "mouth_wide": "mouth_wide",
    "mouthwidth": "mouth_wide",
    "mouth_width": "mouth_wide",
    "wide": "mouth_wide",
}


@dataclass(frozen=True)
class BlendshapeComponent:
    name: str
    minimum: float
    maximum: float
    deltas: np.ndarray

    @property
    def neutral_value(self) -> float:
        return float(np.clip(0.0, self.minimum, self.maximum))

    @property
    def amplitude(self) -> float:
        return self.maximum - self.minimum


@dataclass(frozen=True)
class CharacterAsset:
    version: str
    vertex_count: int
    base_vertices: np.ndarray
    components: dict[str, BlendshapeComponent]
    triangles: np.ndarray
    source_path: str
    source_sha256: str

    @property
    def component_names(self) -> tuple[str, ...]:
        return tuple(self.components)

    def to_summary(self) -> dict[str, Any]:
        return {
            "version": self.version,
            "vertex_count": self.vertex_count,
            "components": [
                {
                    "name": component.name,
                    "minimum": component.minimum,
                    "maximum": component.maximum,
                }
                for component in self.components.values()
            ],
            "source_sha256": self.source_sha256,
        }


@dataclass(frozen=True)
class VisemeRange:
    phoneme: str
    openness: tuple[float, float]
    width: tuple[float, float]

    @property
    def openness_mid(self) -> float:
        return (self.openness[0] + self.openness[1]) / 2.0

    @property
    def width_mid(self) -> float:
        return (self.width[0] + self.width[1]) / 2.0


@dataclass(frozen=True)
class VisemeTable:
    entries: dict[str, VisemeRange]
    source_path: str
    source_sha256: str

    def require(self, phoneme: str) -> VisemeRange:
        key = _phoneme_key(phoneme)
        entry = self.entries.get(key)
        if entry is None:
            raise BusinessError(
                E_ASSET,
                f"音素-口型对照表缺少分量: {phoneme}",
                component=f"viseme.{phoneme}",
            )
        return entry

    def to_summary(self) -> dict[str, Any]:
        return {
            "source_sha256": self.source_sha256,
            "phonemes": list(self.entries),
        }


def _asset_error(message: str, component: str | None = None) -> BusinessError:
    return BusinessError(E_ASSET, message, component=component)


def _as_number(value: Any, label: str, component: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise _asset_error(f"{component} 的 {label} 必须为数值", component)
    result = float(value)
    if not math.isfinite(result):
        raise _asset_error(f"{component} 的 {label} 必须为有限数值", component)
    return result


def _range_from_mapping(
    value: Any, component: str, label: str
) -> tuple[float, float]:
    lower: Any = None
    upper: Any = None
    if isinstance(value, dict):
        lower = _first_present(value, "min", "minimum", "lower", "lo")
        upper = _first_present(value, "max", "maximum", "upper", "hi")
    elif isinstance(value, (list, tuple)) and len(value) == 2:
        lower, upper = value
    if lower is None or upper is None:
        raise _asset_error(
            f"{component} 缺少幅度区间 {label} 的完整上下限", component
        )
    low = _as_number(lower, f"{label}.min", component)
    high = _as_number(upper, f"{label}.max", component)
    if low > high:
        raise _asset_error(
            f"{component} 的幅度区间上下限颠倒: {low:g} > {high:g}", component
        )
    return low, high


def _first_present(mapping: dict[str, Any], *keys: str) -> Any:
    for key in keys:
        if key in mapping:
            return mapping[key]
    return None


def _component_key(name: str) -> str:
    raw = name.strip()
    lowered = raw.replace(" ", "").replace("-", "_").lower()
    return _COMPONENT_ALIASES.get(lowered, raw)


def _phoneme_key(name: str) -> str:
    return name.strip().upper()


def _parse_base_vertices(
    mesh: dict[str, Any], asset_root: dict[str, Any]
) -> tuple[int, np.ndarray]:
    vertices_raw = _first_present(mesh, "vertices", "base_vertices", "base")
    if vertices_raw is None:
        vertices_raw = _first_present(
            asset_root, "vertices", "base_vertices", "mesh_vertices"
        )
    count_raw = _first_present(mesh, "vertex_count", "vertexCount", "num_vertices")
    if count_raw is None:
        count_raw = _first_present(
            asset_root, "vertex_count", "vertexCount", "num_vertices"
        )

    if vertices_raw is None and count_raw is None:
        raise _asset_error("缺少网格顶点数与顶点坐标", "mesh.vertices")

    if count_raw is None:
        if not isinstance(vertices_raw, (list, tuple)):
            raise _asset_error("mesh.vertices 必须为顶点数组", "mesh.vertices")
        count = len(vertices_raw)
    else:
        if isinstance(count_raw, bool) or not isinstance(count_raw, int):
            raise _asset_error("vertex_count 必须为整数", "mesh.vertex_count")
        count = count_raw
    if count <= 0:
        raise _asset_error("vertex_count 必须大于 0", "mesh.vertex_count")

    if vertices_raw is None:
        return count, np.zeros((count, 3), dtype=np.float64)
    if not isinstance(vertices_raw, (list, tuple)):
        raise _asset_error("mesh.vertices 必须为顶点数组", "mesh.vertices")
    if len(vertices_raw) != count:
        raise _asset_error(
            f"mesh.vertices 顶点维度不一致: 声明 {count} 个，实际 {len(vertices_raw)} 个",
            "mesh.vertices",
        )

    vertices = np.empty((count, 3), dtype=np.float64)
    for index, vertex in enumerate(vertices_raw):
        component = f"mesh.vertices[{index}]"
        if isinstance(vertex, dict):
            coordinates = [
                _first_present(vertex, "x"),
                _first_present(vertex, "y"),
                _first_present(vertex, "z"),
            ]
            if any(value is None for value in coordinates):
                raise _asset_error(
                    f"{component} 顶点维度不一致: 需要 x/y/z 三个分量", component
                )
        elif isinstance(vertex, (list, tuple)):
            coordinates = list(vertex)
        else:
            raise _asset_error(f"{component} 顶点维度不一致: 需要三维坐标", component)
        if len(coordinates) != 3:
            raise _asset_error(
                f"{component} 顶点维度不一致: 需要 3 维，实际 {len(coordinates)} 维",
                component,
            )
        for axis, value in enumerate(coordinates):
            vertices[index, axis] = _as_number(
                value, f"坐标[{axis}]", component
            )
    return count, vertices


def _parse_triangles(
    mesh: dict[str, Any], asset_root: dict[str, Any], vertex_count: int
) -> np.ndarray:
    value = _first_present(mesh, "triangles", "faces", "indices")
    if value is None:
        value = _first_present(asset_root, "triangles", "faces", "indices")
    if value is None:
        return np.empty((0, 3), dtype=np.int64)
    if not isinstance(value, (list, tuple)):
        raise _asset_error("mesh.triangles 必须为三角形数组", "mesh.triangles")
    triangles: list[list[int]] = []
    for index, triangle in enumerate(value):
        component = f"mesh.triangles[{index}]"
        if not isinstance(triangle, (list, tuple)) or len(triangle) != 3:
            raise _asset_error(
                f"{component} 顶点维度不一致: 需要 3 个索引", component
            )
        row: list[int] = []
        for item in triangle:
            if isinstance(item, bool) or not isinstance(item, int):
                raise _asset_error(f"{component} 索引必须为整数", component)
            if not 0 <= item < vertex_count:
                raise _asset_error(f"{component} 索引越界: {item}", component)
            row.append(item)
        triangles.append(row)
    return np.asarray(triangles, dtype=np.int64)


def _parse_component(
    item: dict[str, Any], index: int, vertex_count: int
) -> BlendshapeComponent:
    raw_name = _first_present(item, "name", "component", "id", "blendshape")
    if raw_name is None or not str(raw_name).strip():
        raise _asset_error(
            "表情基分量缺失名称",
            f"blendshape[{index}].name",
        )
    raw_name_string = str(raw_name).strip()
    name = _component_key(raw_name_string)

    amplitude = _first_present(item, "amplitude", "range", "bounds")
    if amplitude is not None:
        minimum, maximum = _range_from_mapping(
            amplitude, raw_name_string, "amplitude"
        )
    else:
        lower_raw = _first_present(item, "min", "minimum", "min_value", "lower")
        upper_raw = _first_present(item, "max", "maximum", "max_value", "upper")
        if lower_raw is None or upper_raw is None:
            raise _asset_error(
                f"{raw_name_string} 缺少幅度区间上下限", raw_name_string
            )
        minimum = _as_number(lower_raw, "min", raw_name_string)
        maximum = _as_number(upper_raw, "max", raw_name_string)
        if minimum > maximum:
            raise _asset_error(
                f"{raw_name_string} 的幅度区间上下限颠倒: "
                f"{minimum:g} > {maximum:g}",
                raw_name_string,
            )

    deltas_raw = _first_present(
        item, "deltas", "delta", "vertex_deltas", "offsets", "values"
    )
    if deltas_raw is None:
        raise _asset_error(
            f"{raw_name_string} 缺少顶点形变分量", raw_name_string
        )
    try:
        deltas = np.asarray(deltas_raw, dtype=np.float64)
    except (TypeError, ValueError):
        raise _asset_error(
            f"{raw_name_string} 顶点形变必须为数值数组", raw_name_string
        ) from None
    if deltas.ndim == 1 and deltas.size == vertex_count * 3:
        deltas = deltas.reshape(vertex_count, 3)
    if deltas.shape != (vertex_count, 3):
        actual_shape = "x".join(str(size) for size in deltas.shape) or "标量"
        raise _asset_error(
            f"{raw_name_string} 顶点维度不一致: 需要 "
            f"{vertex_count}x3，实际 {actual_shape}",
            raw_name_string,
        )
    if not np.all(np.isfinite(deltas)):
        raise _asset_error(
            f"{raw_name_string} 顶点形变包含非有限数值", raw_name_string
        )
    return BlendshapeComponent(
        name=name,
        minimum=minimum,
        maximum=maximum,
        deltas=np.ascontiguousarray(deltas),
    )


def load_character_asset(
    path: str | Path,
    required_components: tuple[str, ...] = ("jaw_open", "mouth_wide"),
) -> CharacterAsset:
    """Load and validate a combined mesh/blendshape JSON description.

    Validation happens before any audio analysis so malformed assets cannot
    accidentally enter the generation stage.
    """

    source = Path(path)
    if not source.is_file():
        raise _asset_error(f"角色资产文件不存在: {source}")
    try:
        root_value = load_json(source)
    except (OSError, ValueError) as exc:
        raise _asset_error(f"角色资产 JSON 无法解析: {exc}") from None
    if not isinstance(root_value, dict):
        raise _asset_error("角色资产根节点必须为对象")
    root = root_value

    mesh_value = root.get("mesh")
    if mesh_value is None:
        mesh = root
    elif isinstance(mesh_value, dict):
        mesh = mesh_value
    else:
        raise _asset_error("mesh 必须为对象", "mesh")

    vertex_count, base_vertices = _parse_base_vertices(mesh, root)
    triangles = _parse_triangles(mesh, root, vertex_count)

    components_value = _first_present(
        root, "blendshapes", "expression_bases", "components", "expressions"
    )
    if components_value is None:
        components_value = _first_present(
            mesh, "blendshapes", "expression_bases", "components", "expressions"
        )
    if components_value is None:
        raise _asset_error("缺少表情基分量定义", "blendshapes")
    if isinstance(components_value, dict):
        component_items = []
        for raw_name, value in components_value.items():
            if not isinstance(value, dict):
                raise _asset_error(
                    f"{raw_name} 表情基分量必须为对象", str(raw_name)
                )
            value = dict(value)
            value.setdefault("name", raw_name)
            component_items.append(value)
    elif isinstance(components_value, (list, tuple)):
        component_items = list(components_value)
    else:
        raise _asset_error("blendshapes 必须为数组或对象", "blendshapes")
    if not component_items:
        raise _asset_error("表情基分量缺失", "blendshapes")

    components: dict[str, BlendshapeComponent] = {}
    for index, item in enumerate(component_items):
        if not isinstance(item, dict):
            raise _asset_error(
                f"blendshape[{index}] 必须为对象", f"blendshape[{index}]"
            )
        component = _parse_component(item, index, vertex_count)
        if component.name in components:
            raise _asset_error(
                f"表情基分量重复: {component.name}", component.name
            )
        components[component.name] = component
    for required in required_components:
        canonical = _component_key(required)
        if canonical not in components:
            raise _asset_error(
                f"表情基必需分量缺失: {required}", canonical
            )

    version_raw = _first_present(
        root, "version", "blendshape_version", "asset_version", "expr_version"
    )
    if version_raw is None:
        version_raw = _first_present(mesh, "version")
    version = str(version_raw).strip() if version_raw is not None else "unversioned"

    digest = file_sha256(source)
    return CharacterAsset(
        version=version,
        vertex_count=vertex_count,
        base_vertices=base_vertices,
        components=components,
        triangles=triangles,
        source_path=str(source),
        source_sha256=digest,
    )


def _parse_viseme_range(
    value: Any, phoneme: str, label: str
) -> tuple[float, float]:
    component = f"viseme.{phoneme}.{label}"
    if isinstance(value, dict):
        lower = _first_present(value, "min", "minimum", "lo")
        upper = _first_present(value, "max", "maximum", "hi")
        if lower is None or upper is None:
            raise _asset_error(
                f"{component} 缺少完整上下限", component
            )
    elif isinstance(value, (list, tuple)) and len(value) == 2:
        lower, upper = value
    elif isinstance(value, (int, float)) and not isinstance(value, bool):
        number = float(value)
        lower, upper = number, number
    else:
        raise _asset_error(f"{component} 必须为区间", component)
    low = _as_number(lower, f"{label}.min", component)
    high = _as_number(upper, f"{label}.max", component)
    if low > high:
        raise _asset_error(
            f"{component} 的区间上下限颠倒: {low:g} > {high:g}", component
        )
    return low, high


def load_viseme_table(path: str | Path) -> VisemeTable:
    source = Path(path)
    if not source.is_file():
        raise _asset_error(f"音素-口型对照表不存在: {source}")
    try:
        root_value = load_json(source)
    except (OSError, ValueError) as exc:
        raise _asset_error(f"音素-口型对照表 JSON 无法解析: {exc}") from None
    if not isinstance(root_value, dict):
        raise _asset_error("音素-口型对照表根节点必须为对象")
    root = root_value
    entries_value = root.get("phonemes", root.get("entries", root))
    if not isinstance(entries_value, dict):
        raise _asset_error(
            "音素-口型对照表必须包含 phonemes 对象", "phonemes"
        )
    entries: dict[str, VisemeRange] = {}
    for raw_phoneme, value in entries_value.items():
        if raw_phoneme in {"schema", "version", "description"}:
            continue
        if not isinstance(value, dict):
            raise _asset_error(
                f"音素 {raw_phoneme} 的对照项必须为对象",
                f"viseme.{raw_phoneme}",
            )
        phoneme = _phoneme_key(str(raw_phoneme))
        openness_raw = _first_present(
            value, "openness", "mouth_open", "open", "jaw_open"
        )
        width_raw = _first_present(
            value, "width", "mouth_wide", "wide", "mouth_width"
        )
        if openness_raw is None or width_raw is None:
            raise _asset_error(
                f"音素 {raw_phoneme} 缺少 openness 或 width 区间",
                f"viseme.{raw_phoneme}",
            )
        openness = _parse_viseme_range(openness_raw, phoneme, "openness")
        width = _parse_viseme_range(width_raw, phoneme, "width")
        entries[phoneme] = VisemeRange(
            phoneme=phoneme,
            openness=openness,
            width=width,
        )
    if not entries:
        raise _asset_error("音素-口型对照表为空", "phonemes")
    return VisemeTable(
        entries=entries,
        source_path=str(source),
        source_sha256=file_sha256(source),
    )
