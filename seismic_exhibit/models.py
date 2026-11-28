from __future__ import annotations

import copy
import hashlib
import json
import math
from dataclasses import asdict, dataclass, field
from typing import Any, Iterable, Mapping, Sequence

from .errors import BusinessError


def _field_path(*parts: str | int) -> str:
    path = ""
    for part in parts:
        if isinstance(part, int):
            path += f"[{part}]"
        else:
            path = f"{path}.{part}" if path else part
    return path


def _require(mapping: Mapping[str, Any], key: str, path: str) -> Any:
    if key not in mapping:
        raise BusinessError(
            "SCHEMA_FIELD_MISSING",
            _field_path(path, key),
            f"缺少必填字段 {_field_path(path, key)}",
        )
    return mapping[key]


def _number(
    value: Any,
    path: str,
    *,
    positive: bool = False,
    non_negative: bool = False,
    upper_exclusive: float | None = None,
) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise BusinessError(
            "SCHEMA_TYPE_INVALID",
            path,
            f"字段 {path} 必须是数值",
            {"received_type": type(value).__name__},
        )
    number = float(value)
    if not math.isfinite(number):
        raise BusinessError("SCHEMA_NUMBER_NOT_FINITE", path, f"字段 {path} 必须是有限数值")
    if positive and number <= 0.0:
        raise BusinessError("SCHEMA_NUMBER_NOT_POSITIVE", path, f"字段 {path} 必须大于 0")
    if non_negative and number < 0.0:
        raise BusinessError("SCHEMA_NUMBER_NEGATIVE", path, f"字段 {path} 不能小于 0")
    if upper_exclusive is not None and number >= upper_exclusive:
        raise BusinessError(
            "SCHEMA_NUMBER_OUT_OF_RANGE",
            path,
            f"字段 {path} 必须小于 {upper_exclusive}",
        )
    return number


def _integer(value: Any, path: str, *, minimum: int) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise BusinessError(
            "SCHEMA_TYPE_INVALID",
            path,
            f"字段 {path} 必须是整数",
            {"received_type": type(value).__name__},
        )
    if value < minimum:
        raise BusinessError(
            "SCHEMA_INTEGER_OUT_OF_RANGE",
            path,
            f"字段 {path} 必须大于等于 {minimum}",
        )
    return value


def _string(value: Any, path: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise BusinessError("SCHEMA_STRING_INVALID", path, f"字段 {path} 必须是非空字符串")
    return value.strip()


def _mapping(value: Any, path: str) -> Mapping[str, Any]:
    if not isinstance(value, Mapping):
        raise BusinessError(
            "SCHEMA_TYPE_INVALID",
            path,
            f"字段 {path} 必须是对象",
            {"received_type": type(value).__name__},
        )
    return value


def _sequence(value: Any, path: str) -> Sequence[Any]:
    if not isinstance(value, Sequence) or isinstance(value, (str, bytes, bytearray)):
        raise BusinessError(
            "SCHEMA_TYPE_INVALID",
            path,
            f"字段 {path} 必须是数组",
            {"received_type": type(value).__name__},
        )
    return value


@dataclass(frozen=True)
class Layer:
    id: str
    top_depth: float
    thickness: float
    vs: float
    density: float
    damping: float

    @property
    def bottom_depth(self) -> float:
        return self.top_depth + self.thickness

    @property
    def impedance(self) -> float:
        return self.density * self.vs

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class Site:
    layers: tuple[Layer, ...]

    @property
    def total_depth(self) -> float:
        return self.layers[-1].bottom_depth

    def layer_index_at_depth(self, depth: float) -> int:
        if depth < -1e-9 or depth > self.total_depth + 1e-9:
            raise ValueError(f"depth {depth} outside site")
        for index, layer in enumerate(self.layers):
            if depth < layer.bottom_depth - 1e-12:
                return index
        return len(self.layers) - 1

    def layer_at_depth(self, depth: float) -> Layer:
        return self.layers[self.layer_index_at_depth(depth)]

    @property
    def interfaces(self) -> tuple[float, ...]:
        return tuple(layer.bottom_depth for layer in self.layers[:-1])

    def to_dict(self) -> dict[str, Any]:
        return {"layers": [layer.to_dict() for layer in self.layers]}


@dataclass(frozen=True)
class Source:
    x: float
    depth: float
    magnitude: float
    amplitude: float
    dominant_frequency_hz: float
    rise_time: float
    decay_time: float

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class Grid:
    x_min: float
    x_max: float
    nx: int
    z_min: float
    z_max: float
    nz: int

    def x_values(self) -> list[float]:
        if self.nx == 1:
            return [self.x_min]
        return [self.x_min + (self.x_max - self.x_min) * i / (self.nx - 1) for i in range(self.nx)]

    def z_values(self) -> list[float]:
        if self.nz == 1:
            return [self.z_min]
        return [self.z_min + (self.z_max - self.z_min) * i / (self.nz - 1) for i in range(self.nz)]

    @property
    def dx(self) -> float:
        return (self.x_max - self.x_min) / (self.nx - 1)

    @property
    def dz(self) -> float:
        return (self.z_max - self.z_min) / (self.nz - 1)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class Foundation:
    x: float
    depth: float

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class Floor:
    level: int
    mass: float
    story_stiffness: float
    story_height: float

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class Building:
    foundation: Foundation
    damping_ratio: float
    floors: tuple[Floor, ...]

    def to_dict(self) -> dict[str, Any]:
        return {
            "foundation": self.foundation.to_dict(),
            "damping_ratio": self.damping_ratio,
            "floors": [floor.to_dict() for floor in self.floors],
        }


@dataclass(frozen=True)
class TimeSlice:
    id: str
    time: float
    input_index: int
    sorted_index: int = field(default=-1, compare=False)

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "time": self.time,
            "input_index": self.input_index,
            "sorted_index": self.sorted_index,
        }


@dataclass(frozen=True)
class TimeConfig:
    dt: float
    duration: float
    alignment_tolerance: float
    slices: tuple[TimeSlice, ...]
    sequence_anomalies: tuple[dict[str, Any], ...] = ()

    @property
    def steps(self) -> int:
        return max(1, int(math.ceil(self.duration / self.dt - 1e-12)))

    @property
    def dt_effective(self) -> float:
        return self.duration / self.steps

    def axis(self) -> Iterable[float]:
        for index in range(self.steps + 1):
            yield index * self.dt_effective

    def to_dict(self) -> dict[str, Any]:
        return {
            "dt": self.dt,
            "dt_effective": self.dt_effective,
            "duration": self.duration,
            "alignment_tolerance": self.alignment_tolerance,
            "steps": self.steps,
            "slices": [item.to_dict() for item in self.slices],
            "sequence_anomalies": list(self.sequence_anomalies),
        }


@dataclass(frozen=True)
class Project:
    schema_version: str
    project_id: str
    title: str
    site: Site
    source: Source
    grid: Grid
    building: Building
    time: TimeConfig
    raw: dict[str, Any] = field(compare=False, repr=False)

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "project_id": self.project_id,
            "title": self.title,
            "site": self.site.to_dict(),
            "source": self.source.to_dict(),
            "grid": self.grid.to_dict(),
            "building": self.building.to_dict(),
            "time": {
                "dt": self.time.dt,
                "duration": self.time.duration,
                "alignment_tolerance": self.time.alignment_tolerance,
                "slices": [
                    {"id": item.id, "time": item.time}
                    for item in sorted(self.time.slices, key=lambda item: item.sorted_index)
                ],
            },
        }

    def fingerprint(self) -> str:
        payload = json.dumps(self.to_dict(), sort_keys=True, separators=(",", ":"), ensure_ascii=False)
        return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def _parse_layers(raw_site: Mapping[str, Any]) -> Site:
    raw_layers = _sequence(_require(raw_site, "layers", "site"), "site.layers")
    if not raw_layers:
        raise BusinessError("SITE_LAYERS_EMPTY", "site.layers", "场地至少需要一个土层")

    layers: list[Layer] = []
    seen_ids: set[str] = set()
    expected_top = 0.0
    for index, raw_layer in enumerate(raw_layers):
        path = f"site.layers[{index}]"
        item = _mapping(raw_layer, path)
        layer_id = _string(_require(item, "id", path), f"{path}.id")
        if layer_id in seen_ids:
            raise BusinessError(
                "SITE_LAYER_ID_DUPLICATE",
                f"{path}.id",
                f"土层 id {layer_id!r} 重复",
            )
        seen_ids.add(layer_id)

        top_depth = _number(_require(item, "top_depth", path), f"{path}.top_depth")
        thickness = _number(_require(item, "thickness", path), f"{path}.thickness")
        vs = _number(_require(item, "vs", path), f"{path}.vs")
        density = _number(_require(item, "density", path), f"{path}.density")
        damping = _number(_require(item, "damping", path), f"{path}.damping")

        if thickness <= 0.0:
            raise BusinessError(
                "SITE_LAYER_THICKNESS_NON_POSITIVE",
                f"{path}.thickness",
                "土层厚度必须大于 0",
                {"layer_id": layer_id, "value": thickness},
            )
        if vs <= 0.0:
            raise BusinessError(
                "SITE_LAYER_VS_NON_POSITIVE",
                f"{path}.vs",
                "剪切波速必须大于 0",
                {"layer_id": layer_id, "value": vs},
            )
        if density <= 0.0:
            raise BusinessError(
                "SITE_LAYER_DENSITY_NON_POSITIVE",
                f"{path}.density",
                "土层密度必须大于 0",
                {"layer_id": layer_id, "value": density},
            )
        if damping < 0.0 or damping >= 0.5:
            raise BusinessError(
                "SITE_LAYER_DAMPING_INVALID",
                f"{path}.damping",
                "土层阻尼比必须在 [0, 0.5) 内",
                {"layer_id": layer_id, "value": damping},
            )
        if index == 0 and abs(top_depth) > 1e-9:
            raise BusinessError(
                "SITE_FIRST_LAYER_TOP_NOT_ZERO",
                f"{path}.top_depth",
                "首层顶面深度必须为 0",
                {"value": top_depth},
            )
        if abs(top_depth - expected_top) > 1e-9:
            raise BusinessError(
                "SITE_LAYER_DEPTH_DISCONTINUITY",
                f"{path}.top_depth",
                "层序深度不连续：本层顶面必须等于上一层底面",
                {
                    "layer_id": layer_id,
                    "expected_top_depth": expected_top,
                    "actual_top_depth": top_depth,
                },
            )

        layer = Layer(layer_id, top_depth, thickness, vs, density, damping)
        layers.append(layer)
        expected_top = layer.bottom_depth

    return Site(tuple(layers))


def _parse_source(raw_source: Mapping[str, Any]) -> Source:
    path = "source"
    return Source(
        x=_number(_require(raw_source, "x", path), f"{path}.x"),
        depth=_number(_require(raw_source, "depth", path), f"{path}.depth"),
        magnitude=_number(_require(raw_source, "magnitude", path), f"{path}.magnitude"),
        amplitude=_number(_require(raw_source, "amplitude", path), f"{path}.amplitude"),
        dominant_frequency_hz=_number(
            _require(raw_source, "dominant_frequency_hz", path),
            f"{path}.dominant_frequency_hz",
        ),
        rise_time=_number(_require(raw_source, "rise_time", path), f"{path}.rise_time"),
        decay_time=_number(_require(raw_source, "decay_time", path), f"{path}.decay_time"),
    )


def _parse_grid(raw_grid: Mapping[str, Any]) -> Grid:
    path = "grid"
    return Grid(
        x_min=_number(_require(raw_grid, "x_min", path), f"{path}.x_min"),
        x_max=_number(_require(raw_grid, "x_max", path), f"{path}.x_max"),
        nx=_integer(_require(raw_grid, "nx", path), f"{path}.nx", minimum=2),
        z_min=_number(_require(raw_grid, "z_min", path), f"{path}.z_min"),
        z_max=_number(_require(raw_grid, "z_max", path), f"{path}.z_max"),
        nz=_integer(_require(raw_grid, "nz", path), f"{path}.nz", minimum=2),
    )


def _parse_building(raw_building: Mapping[str, Any]) -> Building:
    path = "building"
    foundation_raw = _mapping(_require(raw_building, "foundation", path), f"{path}.foundation")
    foundation = Foundation(
        x=_number(_require(foundation_raw, "x", f"{path}.foundation"), f"{path}.foundation.x"),
        depth=_number(
            _require(foundation_raw, "depth", f"{path}.foundation"),
            f"{path}.foundation.depth",
        ),
    )
    damping_ratio = _number(
        _require(raw_building, "damping_ratio", path),
        f"{path}.damping_ratio",
    )
    if damping_ratio <= 0.0 or damping_ratio >= 1.0:
        raise BusinessError(
            "BUILDING_DAMPING_INVALID",
            f"{path}.damping_ratio",
            "结构阻尼比必须在 (0, 1) 内",
        )

    floors_raw = _sequence(_require(raw_building, "floors", path), f"{path}.floors")
    if not floors_raw:
        raise BusinessError("BUILDING_FLOORS_EMPTY", f"{path}.floors", "楼层模型不能为空")

    floors: list[Floor] = []
    seen_levels: set[int] = set()
    for index, raw_floor in enumerate(floors_raw):
        floor_path = f"{path}.floors[{index}]"
        item = _mapping(raw_floor, floor_path)
        level = _integer(_require(item, "level", floor_path), f"{floor_path}.level", minimum=1)
        if level in seen_levels:
            raise BusinessError(
                "BUILDING_FLOOR_LEVEL_DUPLICATE",
                f"{floor_path}.level",
                f"楼层 level {level} 重复",
            )
        seen_levels.add(level)
        if "story_stiffness" not in item:
            raise BusinessError(
                "BUILDING_FLOOR_STIFFNESS_MISSING",
                f"{floor_path}.story_stiffness",
                "楼层层间刚度缺失",
                {"level": level},
            )
        mass = _number(_require(item, "mass", floor_path), f"{floor_path}.mass")
        stiffness = _number(
            _require(item, "story_stiffness", floor_path),
            f"{floor_path}.story_stiffness",
        )
        story_height = _number(
            _require(item, "story_height", floor_path),
            f"{floor_path}.story_height",
        )
        if mass <= 0.0:
            raise BusinessError(
                "BUILDING_FLOOR_MASS_NON_POSITIVE",
                f"{floor_path}.mass",
                "楼层质量必须大于 0",
                {"level": level},
            )
        if stiffness <= 0.0:
            raise BusinessError(
                "BUILDING_FLOOR_STIFFNESS_NON_POSITIVE",
                f"{floor_path}.story_stiffness",
                "层间刚度必须大于 0",
                {"level": level, "value": stiffness},
            )
        if story_height <= 0.0:
            raise BusinessError(
                "BUILDING_STORY_HEIGHT_NON_POSITIVE",
                f"{floor_path}.story_height",
                "层高必须大于 0",
                {"level": level},
            )
        floors.append(Floor(level, mass, stiffness, story_height))

    levels = [floor.level for floor in floors]
    if levels != list(range(1, len(floors) + 1)):
        raise BusinessError(
            "BUILDING_FLOOR_LEVEL_SEQUENCE",
            f"{path}.floors",
            "楼层 level 必须从 1 开始连续递增",
            {"levels": levels},
        )
    return Building(foundation, damping_ratio, tuple(floors))


def _parse_time(raw_time: Mapping[str, Any]) -> TimeConfig:
    path = "time"
    dt = _number(_require(raw_time, "dt", path), f"{path}.dt")
    duration = _number(_require(raw_time, "duration", path), f"{path}.duration")
    tolerance = _number(
        _require(raw_time, "alignment_tolerance", path),
        f"{path}.alignment_tolerance",
    )
    if dt <= 0.0:
        raise BusinessError("TIME_DT_NON_POSITIVE", f"{path}.dt", "时间步长必须大于 0")
    if duration <= 0.0:
        raise BusinessError("TIME_DURATION_NON_POSITIVE", f"{path}.duration", "积分时长必须大于 0")
    if tolerance <= 0.0:
        raise BusinessError(
            "TIME_ALIGNMENT_TOLERANCE_NON_POSITIVE",
            f"{path}.alignment_tolerance",
            "到时一致性容差必须大于 0",
        )

    raw_slices = _sequence(_require(raw_time, "slices", path), f"{path}.slices")
    if not raw_slices:
        raise BusinessError("TIME_SLICES_EMPTY", f"{path}.slices", "时间切片清单不能为空")
    slices: list[TimeSlice] = []
    seen_ids: set[str] = set()
    for index, raw_slice in enumerate(raw_slices):
        slice_path = f"{path}.slices[{index}]"
        if isinstance(raw_slice, Mapping):
            item = raw_slice
            slice_id = _string(_require(item, "id", slice_path), f"{slice_path}.id")
            slice_time = _number(_require(item, "time", slice_path), f"{slice_path}.time")
        else:
            raise BusinessError(
                "SCHEMA_TYPE_INVALID",
                slice_path,
                "时间切片必须是包含 id 和 time 的对象",
                {"received_type": type(raw_slice).__name__},
            )
        if slice_id in seen_ids:
            raise BusinessError(
                "TIME_SLICE_ID_DUPLICATE",
                f"{slice_path}.id",
                f"时间切片 id {slice_id!r} 重复",
            )
        seen_ids.add(slice_id)
        if slice_time < -1e-12 or slice_time > duration + 1e-12:
            raise BusinessError(
                "TIME_SLICE_OUT_OF_RANGE",
                f"{slice_path}.time",
                "时间切片越出结构积分区间 [0, duration]",
                {
                    "slice_id": slice_id,
                    "time": slice_time,
                    "integration_interval": [0.0, duration],
                },
            )
        slices.append(TimeSlice(slice_id, max(0.0, slice_time), index))

    input_times = [item.time for item in slices]
    sorted_pairs = sorted(enumerate(slices), key=lambda pair: (pair[1].time, pair[0]))
    sorted_slices = tuple(
        TimeSlice(item.id, item.time, item.input_index, sorted_index)
        for sorted_index, (_, item) in enumerate(sorted_pairs)
    )

    anomalies: list[dict[str, Any]] = []
    if input_times != sorted(input_times):
        anomalies.append(
            {
                "code": "TIME_SLICE_ORDER_REORDERED",
                "message": "输入切片非时间升序，已按时间基准归位",
                "input_order": [item.id for item in slices],
                "display_order": [item.id for item in sorted_slices],
            }
        )
    for index in range(1, len(sorted_slices)):
        if abs(sorted_slices[index].time - sorted_slices[index - 1].time) <= 1e-12:
            anomalies.append(
                {
                    "code": "TIME_SLICE_DUPLICATE_TIME",
                    "message": "两个切片使用同一时间基准",
                    "slice_ids": [sorted_slices[index - 1].id, sorted_slices[index].id],
                    "time": sorted_slices[index].time,
                }
            )
    if len(sorted_slices) >= 3:
        differences = [
            sorted_slices[index].time - sorted_slices[index - 1].time
            for index in range(1, len(sorted_slices))
        ]
        median_gap = sorted(differences)[len(differences) // 2]
        if median_gap > 0:
            for index, gap in enumerate(differences, start=1):
                if gap > 1.75 * median_gap + 1e-12:
                    anomalies.append(
                        {
                            "code": "TIME_SLICE_LARGE_GAP",
                            "message": "切片序列存在明显跳跃",
                            "slice_ids": [
                                sorted_slices[index - 1].id,
                                sorted_slices[index].id,
                            ],
                            "gap": gap,
                            "median_gap": median_gap,
                        }
                    )

    return TimeConfig(dt, duration, tolerance, sorted_slices, tuple(anomalies))


def parse_project(payload: Mapping[str, Any]) -> Project:
    raw = copy.deepcopy(dict(payload))
    root = _mapping(raw, "project")
    schema_version = _string(
        _require(root, "schema_version", "project"),
        "project.schema_version",
    )
    if schema_version != "1.0":
        raise BusinessError(
            "SCHEMA_VERSION_UNSUPPORTED",
            "project.schema_version",
            "仅支持 schema_version=1.0",
            {"received": schema_version},
        )
    project_id = _string(_require(root, "project_id", "project"), "project.project_id")
    title = _string(_require(root, "title", "project"), "project.title")
    site = _parse_layers(_mapping(_require(root, "site", "project"), "site"))
    source = _parse_source(_mapping(_require(root, "source", "project"), "source"))
    grid = _parse_grid(_mapping(_require(root, "grid", "project"), "grid"))
    building = _parse_building(_mapping(_require(root, "building", "project"), "building"))
    time_config = _parse_time(_mapping(_require(root, "time", "project"), "time"))

    if grid.x_min >= grid.x_max:
        raise BusinessError(
            "GRID_X_BOUNDS_INVALID",
            "grid.x_min",
            "网格横向范围必须满足 x_min < x_max",
        )
    if grid.z_min < -1e-9 or grid.z_min >= grid.z_max:
        raise BusinessError(
            "GRID_Z_BOUNDS_INVALID",
            "grid.z_min",
            "网格深度范围必须满足 0 <= z_min < z_max",
        )
    if grid.z_max > site.total_depth + 1e-9:
        raise BusinessError(
            "GRID_Z_EXCEEDS_SITE_DEPTH",
            "grid.z_max",
            "网格深度不能超过场地总深度",
            {"z_max": grid.z_max, "site_depth": site.total_depth},
        )
    if not (grid.x_min - 1e-9 <= source.x <= grid.x_max + 1e-9):
        raise BusinessError(
            "SOURCE_X_OUTSIDE_GRID",
            "source.x",
            "震源水平位置必须位于波场网格横向范围内",
        )
    if source.depth < -1e-9 or source.depth > site.total_depth + 1e-9:
        raise BusinessError(
            "SOURCE_DEPTH_OUT_OF_SITE",
            "source.depth",
            "震源深度必须位于场地范围内",
            {"depth": source.depth, "site_depth": site.total_depth},
        )
    if source.amplitude <= 0.0:
        raise BusinessError("SOURCE_AMPLITUDE_NON_POSITIVE", "source.amplitude", "震源幅值必须大于 0")
    if source.dominant_frequency_hz <= 0.0:
        raise BusinessError(
            "SOURCE_FREQUENCY_NON_POSITIVE",
            "source.dominant_frequency_hz",
            "震源主频必须大于 0",
        )
    if source.rise_time <= 0.0:
        raise BusinessError("SOURCE_RISE_TIME_NON_POSITIVE", "source.rise_time", "上升时间必须大于 0")
    if source.decay_time <= 0.0:
        raise BusinessError(
            "SOURCE_DECAY_TIME_NON_POSITIVE",
            "source.decay_time",
            "衰减时间必须大于 0",
        )
    foundation = building.foundation
    if not (grid.x_min - 1e-9 <= foundation.x <= grid.x_max + 1e-9):
        raise BusinessError(
            "FOUNDATION_X_OUTSIDE_GRID",
            "building.foundation.x",
            "建筑基础水平位置必须位于波场网格横向范围内",
        )
    if foundation.depth < -1e-9 or foundation.depth > site.total_depth + 1e-9:
        raise BusinessError(
            "FOUNDATION_DEPTH_OUT_OF_SITE",
            "building.foundation.depth",
            "建筑基础深度必须位于场地范围内",
            {"depth": foundation.depth, "site_depth": site.total_depth},
        )

    return Project(
        schema_version=schema_version,
        project_id=project_id,
        title=title,
        site=site,
        source=source,
        grid=grid,
        building=building,
        time=time_config,
        raw=raw,
    )


def parse_path_target(path: str) -> list[str | int]:
    """Parse paths such as ``site.layers[2].vs`` into normalized components."""
    if not path:
        raise BusinessError("PATCH_PATH_INVALID", "changes", "变更路径不能为空")
    parts: list[str | int] = []
    token = ""
    index = 0
    just_closed_bracket = False
    while index < len(path):
        char = path[index]
        if char == ".":
            if not token:
                if just_closed_bracket:
                    just_closed_bracket = False
                    index += 1
                    continue
                raise BusinessError("PATCH_PATH_INVALID", path, "变更路径中存在空字段")
            parts.append(token)
            token = ""
            just_closed_bracket = False
            index += 1
            continue
        if char == "[":
            if token:
                parts.append(token)
                token = ""
            end = path.find("]", index)
            if end < 0:
                raise BusinessError("PATCH_PATH_INVALID", path, "变更路径缺失右括号")
            raw_index = path[index + 1 : end]
            try:
                parts.append(int(raw_index))
            except ValueError as exc:
                raise BusinessError("PATCH_PATH_INVALID", path, "数组索引必须是非负整数") from exc
            index = end + 1
            just_closed_bracket = True
            continue
        token += char
        just_closed_bracket = False
        index += 1
    if token:
        parts.append(token)
    if not parts:
        raise BusinessError("PATCH_PATH_INVALID", path, "变更路径不能为空")
    return parts


def apply_path_changes(payload: Mapping[str, Any], changes: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    updated = copy.deepcopy(dict(payload))
    for change_index, change in enumerate(changes):
        if not isinstance(change, Mapping):
            raise BusinessError(
                "PATCH_ITEM_INVALID",
                f"changes[{change_index}]",
                "每个变更必须是包含 path 和 value 的对象",
            )
        if "path" not in change or "value" not in change:
            raise BusinessError(
                "PATCH_ITEM_INVALID",
                f"changes[{change_index}]",
                "每个变更必须同时包含 path 和 value",
            )
        path = _string(change["path"], f"changes[{change_index}].path")
        parts = parse_path_target(path)
        cursor: Any = updated
        for part_index, part in enumerate(parts[:-1]):
            current_path = ".".join(str(item) for item in parts[: part_index + 1])
            if isinstance(part, int):
                if not isinstance(cursor, list):
                    raise BusinessError(
                        "PATCH_PATH_INVALID",
                        current_path,
                        "数组索引只能用于数组节点",
                    )
                if part < 0 or part >= len(cursor):
                    raise BusinessError(
                        "PATCH_PATH_OUT_OF_RANGE",
                        current_path,
                        "数组索引越界",
                    )
                cursor = cursor[part]
            else:
                if not isinstance(cursor, dict) or part not in cursor:
                    raise BusinessError(
                        "PATCH_PATH_NOT_FOUND",
                        current_path,
                        "变更路径不存在",
                    )
                cursor = cursor[part]

        leaf = parts[-1]
        if isinstance(leaf, int):
            if not isinstance(cursor, list) or leaf < 0 or leaf >= len(cursor):
                raise BusinessError("PATCH_PATH_OUT_OF_RANGE", path, "数组索引越界")
            cursor[leaf] = copy.deepcopy(change["value"])
        else:
            if not isinstance(cursor, dict):
                raise BusinessError("PATCH_PATH_INVALID", path, "变更路径父节点不是对象")
            if leaf not in cursor:
                raise BusinessError("PATCH_PATH_NOT_FOUND", path, "变更路径不存在")
            cursor[leaf] = copy.deepcopy(change["value"])
    return updated


def deep_merge(base: Mapping[str, Any], patch: Mapping[str, Any]) -> dict[str, Any]:
    merged = copy.deepcopy(dict(base))
    for key, value in patch.items():
        if isinstance(value, Mapping) and isinstance(merged.get(key), Mapping):
            merged[key] = deep_merge(merged[key], value)
        else:
            merged[key] = copy.deepcopy(value)
    return merged
