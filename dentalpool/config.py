"""Window / pooling configuration loading and validation."""

import json
import os
from dataclasses import dataclass, field, asdict
from typing import Any, Dict, List, Optional

from .errors import ConfigError


POOL_MAX = "max"
POOL_AVG = "avg"
POOL_TYPES = (POOL_MAX, POOL_AVG)

COORD_START_GRID = "start_grid"   # query t = vertex_index / stride, nodes at k
COORD_WINDOW_CENTER = "window_center"  # query x = vertex index, nodes at span centres
COORD_MODES = (COORD_START_GRID, COORD_WINDOW_CENTER)

ATTRIBUTION_EARLIEST_START = "earliest_start_then_pool_type"
POOL_PRIORITY_DEFAULT = [POOL_MAX, POOL_AVG]

FAULT_NONE = "none"
FAULT_AVG_ZERO_PAD = "avg_zero_pad"
FAULT_OVERWRITE_OVERLAP = "overwrite_overlap"
FAULT_MODES = (FAULT_NONE, FAULT_AVG_ZERO_PAD, FAULT_OVERWRITE_OVERLAP)


@dataclass
class PoolConfig:
    window_size: int = 8
    stride: int = 4
    pool_types: List[str] = field(default_factory=lambda: [POOL_MAX, POOL_AVG])
    tolerance: float = 1e-8
    feature_dim: Optional[int] = None
    coordinate_mode: str = COORD_START_GRID
    clamp_edges: bool = True
    attribution_rule: str = ATTRIBUTION_EARLIEST_START
    pool_type_priority: List[str] = field(
        default_factory=lambda: list(POOL_PRIORITY_DEFAULT)
    )
    primary_pool: str = POOL_MAX
    upstream_seed: int = 20261202
    fault_mode: str = FAULT_NONE
    runs_dir: str = "runs"

    def normalized(self) -> "PoolConfig":
        return validate_config(asdict(self))

    def summary(self) -> Dict[str, Any]:
        """JSON-safe configuration summary stored with every run record."""
        return {
            "window_size": self.window_size,
            "stride": self.stride,
            "pool_types": list(self.pool_types),
            "tolerance": self.tolerance,
            "feature_dim": self.feature_dim,
            "upsample": {
                "mode": "bilinear_window_kernel",
                "coordinate_mode": self.coordinate_mode,
                "clamp_edges": self.clamp_edges,
            },
            "attribution": {
                "rule": self.attribution_rule,
                "pool_type_priority": list(self.pool_type_priority),
            },
            "primary_pool": self.primary_pool,
            "upstream_seed": self.upstream_seed,
            "fault_mode": self.fault_mode,
        }


def _require_int(value: Any, name: str, minimum: int = 1) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise ConfigError(
            f"配置字段 `{name}` 必须是整数，实际类型 {type(value).__name__}="
            f"{value!r}",
            {"field": name, "value": value},
        )
    if value < minimum:
        raise ConfigError(
            f"配置字段 `{name}` 必须 >= {minimum}，实际为 {value}",
            {"field": name, "value": value, "minimum": minimum},
        )
    return value


def validate_config(raw: Dict[str, Any]) -> PoolConfig:
    """Validate a raw config dict and return a normalized :class:`PoolConfig`."""
    if not isinstance(raw, dict):
        raise ConfigError("配置内容必须是 JSON 对象", {"raw_type": type(raw).__name__})

    window_size = _require_int(raw.get("window_size", 8), "window_size")
    stride = _require_int(raw.get("stride", 4), "stride")

    pool_types = raw.get("pool_types", [POOL_MAX, POOL_AVG])
    if isinstance(pool_types, str):
        pool_types = [pool_types]
    if not isinstance(pool_types, list) or not pool_types:
        raise ConfigError(
            "`pool_types` 必须是非空数组，可取 'max' / 'avg'",
            {"field": "pool_types", "value": pool_types},
        )
    for pt in pool_types:
        if pt not in POOL_TYPES:
            raise ConfigError(
                f"未知池化类型 {pt!r}，仅支持 {list(POOL_TYPES)}",
                {"field": "pool_types", "bad_value": pt},
            )
    if len(set(pool_types)) != len(pool_types):
        raise ConfigError(
            "`pool_types` 存在重复项", {"field": "pool_types", "value": pool_types}
        )

    tolerance = raw.get("tolerance", 1e-8)
    if isinstance(tolerance, bool) or not isinstance(tolerance, (int, float)):
        raise ConfigError(
            f"`tolerance` 必须是数值，实际 {tolerance!r}",
            {"field": "tolerance", "value": tolerance},
        )
    tolerance = float(tolerance)
    if not (tolerance > 0 and tolerance == tolerance and tolerance != float("inf")):
        raise ConfigError(
            f"`tolerance` 必须是正数，实际 {tolerance!r}",
            {"field": "tolerance", "value": tolerance},
        )

    feature_dim = raw.get("feature_dim", None)
    if feature_dim is not None:
        feature_dim = _require_int(feature_dim, "feature_dim")

    coordinate_mode = raw.get("coordinate_mode", COORD_START_GRID)
    if coordinate_mode not in COORD_MODES:
        raise ConfigError(
            f"未知坐标模式 {coordinate_mode!r}，可选 {list(COORD_MODES)}",
            {"field": "coordinate_mode", "value": coordinate_mode},
        )

    clamp_edges = bool(raw.get("clamp_edges", True))

    attribution_rule = raw.get(
        "attribution_rule", ATTRIBUTION_EARLIEST_START
    )
    if attribution_rule != ATTRIBUTION_EARLIEST_START:
        raise ConfigError(
            f"未知归属规则 {attribution_rule!r}，仅支持 "
            f"{ATTRIBUTION_EARLIEST_START!r}",
            {"field": "attribution_rule", "value": attribution_rule},
        )

    priority = raw.get("pool_type_priority", list(POOL_PRIORITY_DEFAULT))
    if isinstance(priority, str):
        priority = [priority]
    if not isinstance(priority, list) or not priority:
        raise ConfigError(
            "`pool_type_priority` 必须是非空数组",
            {"field": "pool_type_priority", "value": priority},
        )
    for pt in priority:
        if pt not in POOL_TYPES:
            raise ConfigError(
                f"归属池化优先级含未知类型 {pt!r}",
                {"field": "pool_type_priority", "bad_value": pt},
            )
    if sorted(priority) != sorted(POOL_TYPES):
        raise ConfigError(
            "`pool_type_priority` 必须恰好包含 max 与 avg 各一次",
            {"field": "pool_type_priority", "value": priority},
        )

    primary_pool = raw.get("primary_pool", POOL_MAX)
    if primary_pool not in pool_types:
        # Auto-fallback: e.g. the REPL switches pool_types to ["avg"] while
        # primary_pool still says "max".  An explicitly unsupported value in
        # the raw config is still normalised to the first enabled track.
        primary_pool = POOL_MAX if POOL_MAX in pool_types else pool_types[0]

    upstream_seed = raw.get("upstream_seed", 20261202)
    upstream_seed = _require_int(upstream_seed, "upstream_seed", minimum=0)

    fault_mode = raw.get("fault_mode", FAULT_NONE)
    if fault_mode not in FAULT_MODES:
        raise ConfigError(
            f"未知故障注入模式 {fault_mode!r}，可选 {list(FAULT_MODES)}",
            {"field": "fault_mode", "value": fault_mode},
        )

    runs_dir = str(raw.get("runs_dir", "runs"))
    if not runs_dir:
        raise ConfigError("`runs_dir` 不能为空", {"field": "runs_dir"})

    return PoolConfig(
        window_size=window_size,
        stride=stride,
        pool_types=list(pool_types),
        tolerance=tolerance,
        feature_dim=feature_dim,
        coordinate_mode=coordinate_mode,
        clamp_edges=clamp_edges,
        attribution_rule=attribution_rule,
        pool_type_priority=list(priority),
        primary_pool=primary_pool,
        upstream_seed=upstream_seed,
        fault_mode=fault_mode,
        runs_dir=runs_dir,
    )


def load_config(path: str) -> PoolConfig:
    if not os.path.isfile(path):
        from .errors import WorkbenchError, E_INPUT

        raise WorkbenchError(
            E_INPUT, f"窗口配置文件不存在：{path}", {"path": path}
        )
    try:
        with open(path, "r", encoding="utf-8") as handle:
            raw = json.load(handle)
    except json.JSONDecodeError as exc:
        from .errors import WorkbenchError, E_CONFIG

        raise WorkbenchError(
            E_CONFIG,
            f"配置 JSON 解析失败：{path} 第 {exc.lineno} 行第 {exc.colno} 列：{exc.msg}",
            {"path": path, "line": exc.lineno, "column": exc.colno},
        ) from exc
    return validate_config(raw)


def config_from_overrides(base: PoolConfig, overrides: Dict[str, Any]) -> PoolConfig:
    """Return a new config with ``overrides`` applied (REPL parameter edits)."""
    raw = asdict(base)
    raw.update({k: v for k, v in overrides.items() if v is not None})
    return validate_config(raw)
