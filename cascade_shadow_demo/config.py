"""Configuration loading and dotted overrides for the CSM demo."""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass, field, fields
from pathlib import Path
from typing import Any


@dataclass
class RenderConfig:
    width: int = 640
    height: int = 480
    fov_y_deg: float = 52.0
    clear_color: tuple[float, float, float] = (0.70, 0.77, 0.82)
    ambient: float = 0.46
    directional_intensity: float = 0.82
    pcf_taps: int = 16
    pcf_radius_world: float = 0.022
    pcf_radius_max_texels: float = 7.0
    output_uint8: bool = True


@dataclass
class LightConfig:
    # Direction in which light rays travel, from the light toward the scene.
    direction: tuple[float, float, float] = (-0.42, -1.0, 0.34)
    color: tuple[float, float, float] = (1.0, 0.95, 0.84)
    bias: float = 0.0012
    normal_bias: float = 0.028
    fit_margin: float = 0.32
    light_distance: float = 14.0


@dataclass
class CascadeConfig:
    count: int = 4
    near: float = 0.12
    far: float = 18.0
    split_mode: str = "density_adaptive"
    split_log_weight: float = 0.58
    valley_window_fraction: float = 0.16
    transition_width: float = 0.42
    min_resolution: int = 256
    max_resolution: int = 2048
    resolution_step: int = 1
    budget_pixels: int = 4_194_304
    budget_mode: str = "shared_pool"
    level_budget_pixels: list[int] | None = None
    metric_percentile: float = 95.0


@dataclass
class SeamConfig:
    luminance_tolerance: float = 0.06
    stripe_tolerance: float = 0.10
    diagnostic_cols: int = 88
    diagnostic_rows: int = 28
    hotspot_percentile: float = 90.0
    metric_percentile: float = 95.0


@dataclass
class AppConfig:
    seed: int = 20261203
    frame_index: int | str = "key"
    output_dir: str = "outputs/run"
    snapshot_store: str = "snapshots"
    save_snapshot: bool = True
    raster_version: str = "csm-numpy-1"
    render: RenderConfig = field(default_factory=RenderConfig)
    light: LightConfig = field(default_factory=LightConfig)
    cascades: CascadeConfig = field(default_factory=CascadeConfig)
    seams: SeamConfig = field(default_factory=SeamConfig)


def _merge_dataclass(cls: type, value: Any) -> Any:
    if value is None:
        return cls()
    if isinstance(value, cls):
        return value
    if not isinstance(value, dict):
        raise TypeError(f"{cls.__name__} expects an object, got {type(value).__name__}")
    known = {item.name for item in fields(cls)}
    unknown = set(value) - known
    if unknown:
        raise ValueError(f"Unknown configuration keys for {cls.__name__}: {sorted(unknown)}")
    kwargs: dict[str, Any] = {}
    for item in fields(cls):
        if item.name not in value:
            continue
        raw = value[item.name]
        if item.type in ("tuple[float, float, float]", "tuple[float,float,float]"):
            kwargs[item.name] = tuple(float(v) for v in raw)
        elif item.name in {"render", "light", "cascades", "seams"}:
            child_cls = {
                "render": RenderConfig,
                "light": LightConfig,
                "cascades": CascadeConfig,
                "seams": SeamConfig,
            }[item.name]
            kwargs[item.name] = _merge_dataclass(child_cls, raw)
        elif isinstance(raw, list):
            kwargs[item.name] = list(raw)
        else:
            kwargs[item.name] = raw
    return cls(**kwargs)


def config_from_dict(data: dict[str, Any]) -> AppConfig:
    return _merge_dataclass(AppConfig, data)


def load_config(path: str | Path) -> AppConfig:
    config_path = Path(path)
    with config_path.open("r", encoding="utf-8") as handle:
        data = json.load(handle)
    config = config_from_dict(data)
    return config


def config_to_dict(config: AppConfig) -> dict[str, Any]:
    return asdict(config)


def _parse_path(path: str) -> list[str | int]:
    tokens: list[str | int] = []
    current = ""
    i = 0
    while i < len(path):
        ch = path[i]
        if ch == ".":
            if current:
                tokens.append(current)
                current = ""
        elif ch == "[":
            if current:
                tokens.append(current)
                current = ""
            end = path.find("]", i)
            if end < 0:
                raise ValueError(f"Malformed override path: {path}")
            index_text = path[i + 1 : end].strip()
            if not index_text.isdigit():
                raise ValueError(f"Override index must be integer: {path}")
            tokens.append(int(index_text))
            i = end
        else:
            current += ch
        i += 1
    if current:
        tokens.append(current)
    return tokens


def _coerce_value(raw: str) -> Any:
    try:
        return json.loads(raw)
    except json.JSONDecodeError:
        return raw


def apply_overrides(config: AppConfig, overrides: list[str]) -> AppConfig:
    data = config_to_dict(config)
    for override in overrides:
        if "=" not in override:
            raise ValueError(f"Override must be dotted.path=value: {override}")
        path_text, raw_value = override.split("=", 1)
        tokens = _parse_path(path_text.strip())
        value = _coerce_value(raw_value.strip())
        node: Any = data
        for token in tokens[:-1]:
            node = node[token]
        last = tokens[-1]
        if isinstance(last, int):
            node[last] = value
        else:
            node[last] = value
    return config_from_dict(data)


def canonical_config_json(config: AppConfig) -> str:
    return json.dumps(config_to_dict(config), sort_keys=True, separators=(",", ":"), ensure_ascii=False)
