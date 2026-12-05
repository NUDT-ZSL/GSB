"""Typed normalized level model used by every analysis entry point."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


Point = tuple[int, int]


@dataclass(frozen=True)
class Direction:
    name: str
    dx: int
    dy: int
    angle_degrees: float


@dataclass(frozen=True)
class VisionConfig:
    range_cells: float = 12.0
    half_angle_degrees: float = 60.0
    corner_touch_blocks: bool = True
    edge_touch_blocks: bool = True


@dataclass(frozen=True)
class AlertConfig:
    gain_per_visible_step: float = 12.0
    same_cell_gain_multiplier: float = 1.5
    stationary_decay_per_step: float = 3.0
    unseen_decay_per_step: float = 1.5
    disengaged_after_steps: int = 4
    disengaged_decay_per_step: float = 8.0
    maximum: float = 100.0
    round_digits: int = 6
    thresholds: dict[str, float] = field(
        default_factory=lambda: {"light": 30.0, "focus": 60.0, "converge": 85.0}
    )

    def __post_init__(self) -> None:
        if self.maximum <= 0:
            raise ValueError("alert.maximum must be positive")


@dataclass(frozen=True)
class MemoryConfig:
    suppression: float = 0.45
    auto_explore_player: bool = True
    explore_channels_on_enter: bool = True


@dataclass(frozen=True)
class HintConfig:
    total_budget: int = 4
    max_per_step: int = 1
    cooldown_steps: int = 0
    thresholds: dict[str, float] = field(
        default_factory=lambda: {"light": 40.0, "focus": 65.0, "converge": 85.0}
    )
    labels: dict[str, str] = field(
        default_factory=lambda: {"light": "轻提示", "focus": "重点提示", "converge": "收束提示"}
    )

    def __post_init__(self) -> None:
        if self.total_budget < 0:
            raise ValueError("hint_budget.total must be non-negative")
        if self.max_per_step < 0:
            raise ValueError("hint_budget.per_step must be non-negative")
        if self.cooldown_steps < 0:
            raise ValueError("hint_budget.cooldown_steps must be non-negative")


@dataclass(frozen=True)
class Channel:
    id: str
    cells: tuple[Point, ...]


@dataclass(frozen=True)
class Target:
    id: str
    kind: str
    cells: tuple[Point, ...]
    position: Point
    importance: int = 2
    base_score: float = 20.0
    urgency_per_step: float = 1.0
    max_score: float = 100.0
    suppression: float = 0.45
    start_step: int = 0
    channel_id: str | None = None
    label: str = ""


@dataclass(frozen=True)
class TimelineStep:
    step: int
    time: float
    player: Point
    patrol: Point
    direction: Direction
    event: dict[str, Any] | None = None
    channel_id: str | None = None
    player_time: float | None = None
    patrol_time: float | None = None


@dataclass(frozen=True)
class Level:
    seed: int | None
    width: int
    height: int
    blockers: tuple[Point, ...]
    timeline: tuple[TimelineStep, ...]
    channels: dict[str, Channel]
    targets: tuple[Target, ...]
    explored: frozenset[Point]
    vision: VisionConfig
    alert: AlertConfig
    memory: MemoryConfig
    hints: HintConfig
    metadata: dict[str, Any] = field(default_factory=dict)
    raw: dict[str, Any] = field(default_factory=dict)

    @property
    def step_count(self) -> int:
        return len(self.timeline)


@dataclass
class KernelState:
    """Mutable state between timeline steps; snapshots are copied explicitly."""

    alert: float = 0.0
    visible_streak: int = 0
    unseen_streak: int = 0
    previous_player: Point | None = None
    explored: frozenset[Point] = frozenset()
    introduced: frozenset[str] = frozenset()
    resolved: frozenset[str] = frozenset()
    delivered_levels: dict[str, tuple[str, ...]] = field(default_factory=dict)
    budget_remaining: int = 0
    last_hint_step: int | None = None
    last_hint_step_by_target: dict[str, int] = field(default_factory=dict)

    def clone(self) -> "KernelState":
        return KernelState(
            alert=self.alert,
            visible_streak=self.visible_streak,
            unseen_streak=self.unseen_streak,
            previous_player=self.previous_player,
            explored=frozenset(self.explored),
            introduced=frozenset(self.introduced),
            resolved=frozenset(self.resolved),
            delivered_levels={key: tuple(value) for key, value in self.delivered_levels.items()},
            budget_remaining=self.budget_remaining,
            last_hint_step=self.last_hint_step,
            last_hint_step_by_target=dict(self.last_hint_step_by_target),
        )

    def signature(self) -> tuple[Any, ...]:
        """Ordered signature used for deterministic convergence checks."""

        return (
            self.alert,
            self.visible_streak,
            self.unseen_streak,
            self.previous_player,
            tuple(sorted(self.explored)),
            tuple(sorted(self.introduced)),
            tuple(sorted(self.resolved)),
            tuple(
                sorted(
                    (key, tuple(sorted(value)))
                    for key, value in self.delivered_levels.items()
                )
            ),
            self.budget_remaining,
            self.last_hint_step,
            tuple(sorted(self.last_hint_step_by_target.items())),
        )


DEFAULT_DIRECTIONS: dict[str, Direction] = {
    "E": Direction("E", 1, 0, 0.0),
    "SE": Direction("SE", 1, 1, 45.0),
    "S": Direction("S", 0, 1, 90.0),
    "SW": Direction("SW", -1, 1, 135.0),
    "W": Direction("W", -1, 0, 180.0),
    "NW": Direction("NW", -1, -1, -135.0),
    "N": Direction("N", 0, -1, -90.0),
    "NE": Direction("NE", 1, -1, -45.0),
}


DIRECTION_ALIASES: dict[str, str] = {
    "east": "E",
    "e": "E",
    "东": "E",
    "southeast": "SE",
    "se": "SE",
    "东南": "SE",
    "south": "S",
    "s": "S",
    "南": "S",
    "southwest": "SW",
    "sw": "SW",
    "西南": "SW",
    "west": "W",
    "w": "W",
    "西": "W",
    "northwest": "NW",
    "nw": "NW",
    "西北": "NW",
    "north": "N",
    "n": "N",
    "北": "N",
    "northeast": "NE",
    "ne": "NE",
    "东北": "NE",
}


def normalize_direction(value: Any, fallback: str = "E") -> Direction:
    if value is None:
        value = fallback
    if isinstance(value, Direction):
        return value
    if isinstance(value, (int, float)):
        return _direction_from_degrees(float(value))
    if isinstance(value, str):
        key = value.strip()
        alias = DIRECTION_ALIASES.get(key.lower(), DIRECTION_ALIASES.get(key, key))
        canonical = alias.upper()
        if canonical in DEFAULT_DIRECTIONS:
            return DEFAULT_DIRECTIONS[canonical]
        try:
            return _direction_from_degrees(float(key))
        except ValueError:
            pass
    if isinstance(value, (list, tuple)) and len(value) >= 2:
        dx, dy = int(value[0]), int(value[1])
        if dx == 0 and dy == 0:
            raise ValueError("direction vector cannot be zero")
        from math import atan2, degrees

        return Direction(
            name=f"({dx},{dy})",
            dx=dx,
            dy=dy,
            angle_degrees=degrees(atan2(dy, dx)),
        )
    if isinstance(value, dict):
        for key in ("name", "direction", "facing"):
            if key in value:
                return normalize_direction(value[key], fallback)
        if "dx" in value and "dy" in value:
            return normalize_direction([value["dx"], value["dy"]], fallback)
        if "degrees" in value:
            return _direction_from_degrees(float(value["degrees"]))
    raise ValueError(f"unsupported direction value: {value!r}")


def _direction_from_degrees(angle: float) -> Direction:
    canonical = {
        0: "E",
        45: "SE",
        90: "S",
        135: "SW",
        180: "W",
        -180: "W",
        -135: "NW",
        -90: "N",
        -45: "NE",
    }
    wrapped = ((angle + 180.0) % 360.0) - 180.0
    for exact, name in canonical.items():
        if abs(wrapped - exact) < 1e-9:
            direction = DEFAULT_DIRECTIONS[name]
            return Direction(name, direction.dx, direction.dy, wrapped)
    from math import cos, radians, sin

    radians_value = radians(wrapped)
    dx = 0 if abs(cos(radians_value)) < 1e-12 else int(round(cos(radians_value)))
    dy = 0 if abs(sin(radians_value)) < 1e-12 else int(round(sin(radians_value)))
    return Direction(f"{wrapped:.6g}deg", dx, dy, wrapped)
