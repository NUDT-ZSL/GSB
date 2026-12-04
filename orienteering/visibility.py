"""Ray-cast and angular-sweep visibility algorithms."""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Any

from .model import Point, Terrain, points_to_lists

EPSILON = 1e-9


def line_cells(x0: int, y0: int, x1: int, y1: int) -> list[Point]:
    """Return grid cells crossed by a segment using an Amanatides-Woo walk.

    The walk includes both endpoints. At an exact diagonal corner crossing it
    advances diagonally once, which keeps the ray symmetric.
    """
    dx = x1 - x0
    dy = y1 - y0
    nx = abs(dx)
    ny = abs(dy)
    if nx == 0 and ny == 0:
        return [(x0, y0)]
    sign_x = 0 if dx == 0 else (1 if dx > 0 else -1)
    sign_y = 0 if dy == 0 else (1 if dy > 0 else -1)
    x, y = x0, y0
    ix = iy = 0
    result: list[Point] = [(x, y)]
    while ix < nx or iy < ny:
        if ix == nx:
            y += sign_y
            iy += 1
        elif iy == ny:
            x += sign_x
            ix += 1
        else:
            tx = (2 * ix + 1) / (2 * nx)
            ty = (2 * iy + 1) / (2 * ny)
            if tx < ty - EPSILON:
                x += sign_x
                ix += 1
            elif ty < tx - EPSILON:
                y += sign_y
                iy += 1
            else:
                x += sign_x
                y += sign_y
                ix += 1
                iy += 1
        result.append((x, y))
    return result


def distance(a: Point, b: Point) -> float:
    return math.hypot(a[0] - b[0], a[1] - b[1])


def cells_in_radius(
    terrain: Terrain, center: Point, radius: float
) -> list[Point]:
    if not terrain.in_bounds(*center):
        return []
    cx, cy = center
    extent = int(math.ceil(radius))
    cells: list[Point] = []
    for y in range(max(0, cy - extent), min(terrain.height - 1, cy + extent) + 1):
        for x in range(max(0, cx - extent), min(terrain.width - 1, cx + extent) + 1):
            if (x - cx) ** 2 + (y - cy) ** 2 <= radius ** 2 + EPSILON:
                cells.append((x, y))
    return cells


@dataclass(frozen=True)
class Blocker:
    source: Point | None
    kind: str
    reason: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "source": list(self.source) if self.source is not None else None,
            "kind": self.kind,
            "reason": self.reason,
        }


def _ray_blocker(
    terrain: Terrain,
    center: Point,
    target: Point,
    observer_height: float,
) -> Blocker | None:
    cells = line_cells(center[0], center[1], target[0], target[1])
    if len(cells) <= 2:
        return None
    sx, sy = center
    tx, ty = target
    eye_height = terrain.elevation(sx, sy) + observer_height
    target_height = float(terrain.elevation(tx, ty))
    total = math.hypot(tx - sx, ty - sy)
    if total <= EPSILON:
        return None
    for x, y in cells[1:-1]:
        if not terrain.in_bounds(x, y):
            return Blocker(
                (min(max(x, 0), terrain.width - 1), min(max(y, 0), terrain.height - 1)),
                "bounds",
                "视线离开地形格网边界",
            )
        cell = terrain.cell(x, y)
        fraction = math.hypot(x - sx, y - sy) / total
        sight_height = eye_height + (target_height - eye_height) * fraction
        if not cell.passable:
            return Blocker(
                (x, y),
                "ridge",
                f"不可通行山脊格 ({x},{y}) 高于或截断通视剖面",
            )
        if cell.elevation > sight_height + 0.05:
            return Blocker(
                (x, y),
                "ridge",
                f"地形格 ({x},{y}) 高程 {cell.elevation} 超过通视剖面 "
                f"{sight_height:.2f}",
            )
    return None


@dataclass
class RayVisibility:
    checkpoint_id: int
    center: Point
    radius: float
    visible: set[Point]
    blocked: dict[Point, Blocker]
    target_count: int
    origin_in_bounds: bool = True

    @property
    def blocker_sources(self) -> dict[str, dict[str, Any]]:
        sources: dict[str, dict[str, Any]] = {}
        for target, blocker in sorted(self.blocked.items()):
            key = (
                f"{blocker.source[0]},{blocker.source[1]}"
                if blocker.source is not None
                else "boundary"
            )
            entry = sources.setdefault(
                key,
                {
                    "source": list(blocker.source) if blocker.source else None,
                    "kind": blocker.kind,
                    "occluded_targets": [],
                },
            )
            entry["occluded_targets"].append(list(target))
        return sources

    def sees(self, target: Point) -> bool:
        if not self.origin_in_bounds:
            return False
        return target in self.visible

    def to_dict(
        self,
        include_targets: bool = True,
        max_blocked: int | None = None,
    ) -> dict[str, Any]:
        blocked_items = sorted(self.blocked.items())
        if max_blocked is not None:
            blocked_items = blocked_items[:max_blocked]
        data: dict[str, Any] = {
            "checkpoint_id": self.checkpoint_id,
            "center": list(self.center),
            "radius": self.radius,
            "origin_in_bounds": self.origin_in_bounds,
            "target_count": self.target_count,
            "visible_count": len(self.visible),
            "visible": points_to_lists(self.visible) if include_targets else None,
            "blocked_count": len(self.blocked),
            "blocked": {
                f"{target[0]},{target[1]}": blocker.to_dict()
                for target, blocker in blocked_items
            },
            "blocker_sources": self.blocker_sources,
        }
        if not include_targets:
            data["visible"] = None
        return data


def ray_visibility(
    terrain: Terrain,
    checkpoint_id: int,
    center: Point,
    radius: float,
    observer_height: float = 1.5,
) -> RayVisibility:
    targets = cells_in_radius(terrain, center, radius)
    if not terrain.in_bounds(*center):
        return RayVisibility(
            checkpoint_id=checkpoint_id,
            center=center,
            radius=radius,
            visible=set(),
            blocked={},
            target_count=0,
            origin_in_bounds=False,
        )
    visible: set[Point] = {center}
    blocked: dict[Point, Blocker] = {}
    for target in targets:
        if target == center:
            continue
        blocker = _ray_blocker(terrain, center, target, observer_height)
        if blocker is None:
            visible.add(target)
        else:
            blocked[target] = blocker
    return RayVisibility(
        checkpoint_id=checkpoint_id,
        center=center,
        radius=radius,
        visible=visible,
        blocked=blocked,
        target_count=len(targets),
        origin_in_bounds=True,
    )


@dataclass(frozen=True)
class ScanStep:
    angle_deg: float
    first_blocked: Point | None
    blocker_source: Point | None
    blocker_kind: str | None
    boundary_exit: Point | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "angle_deg": round(self.angle_deg, 4),
            "first_blocked": list(self.first_blocked)
            if self.first_blocked is not None
            else None,
            "blocker_source": list(self.blocker_source)
            if self.blocker_source is not None
            else None,
            "blocker_kind": self.blocker_kind,
            "boundary_exit": list(self.boundary_exit)
            if self.boundary_exit is not None
            else None,
        }


@dataclass
class ScanVisibility:
    checkpoint_id: int
    center: Point
    radius: float
    angle_step_deg: float
    radial_step: float
    visible: set[Point]
    blocked: dict[Point, Blocker]
    steps: list[ScanStep] = field(default_factory=list)
    origin_in_bounds: bool = True

    def sees(self, target: Point) -> bool:
        return self.origin_in_bounds and target in self.visible

    def to_dict(
        self,
        include_steps: bool = False,
        include_targets: bool = True,
        max_blocked: int | None = None,
    ) -> dict[str, Any]:
        blocked_items = sorted(self.blocked.items())
        if max_blocked is not None:
            blocked_items = blocked_items[:max_blocked]
        data: dict[str, Any] = {
            "checkpoint_id": self.checkpoint_id,
            "center": list(self.center),
            "radius": self.radius,
            "angle_step_deg": self.angle_step_deg,
            "radial_step": self.radial_step,
            "origin_in_bounds": self.origin_in_bounds,
            "visible_count": len(self.visible),
            "visible": points_to_lists(self.visible) if include_targets else None,
            "blocked_count": len(self.blocked),
            "blocked": {
                f"{target[0]},{target[1]}": blocker.to_dict()
                for target, blocker in blocked_items
            },
            "steps": [step.to_dict() for step in self.steps] if include_steps else None,
        }
        if not include_steps:
            data.pop("steps")
        return data


def scan_visibility(
    terrain: Terrain,
    checkpoint_id: int,
    center: Point,
    radius: float,
    angle_step_deg: float = 2.0,
    radial_step: float = 0.5,
    observer_height: float = 1.5,
) -> ScanVisibility:
    """Angular sweep with a per-ray terrain horizon.

    Each angular step follows the cell sequence along its ray. The first cell
    below the current terrain horizon is recorded as blocked. The sweep is
    deliberately approximate: a narrow obstruction can fall between angles.
    """
    if not terrain.in_bounds(*center):
        return ScanVisibility(
            checkpoint_id=checkpoint_id,
            center=center,
            radius=radius,
            angle_step_deg=angle_step_deg,
            radial_step=radial_step,
            visible=set(),
            blocked={},
            origin_in_bounds=False,
        )
    if angle_step_deg <= 0 or angle_step_deg > 360:
        raise ValueError("angle_step_deg must be in (0, 360]")
    if radial_step <= 0:
        raise ValueError("radial_step must be positive")

    cx, cy = center
    eye_height = terrain.elevation(cx, cy) + observer_height
    visible: set[Point] = {(cx, cy)}
    candidate_blockers: dict[Point, Blocker] = {}
    steps: list[ScanStep] = []

    count = int(math.ceil(360.0 / angle_step_deg))
    for index in range(count):
        angle_deg = round(index * angle_step_deg, 10)
        if angle_deg >= 360.0 - EPSILON:
            break
        angle = math.radians(angle_deg)
        dx = math.cos(angle)
        dy = math.sin(angle)
        horizon_slope: float | None = None
        horizon_source: Point | None = None
        horizon_kind = "ridge"
        last_cell = (cx, cy)
        first_blocked: Point | None = None
        first_source: Point | None = None
        first_kind: str | None = None
        boundary_exit: Point | None = None

        step_distance = radial_step
        while step_distance <= radius + EPSILON:
            x = int(math.floor(cx + dx * step_distance + 0.5))
            y = int(math.floor(cy + dy * step_distance + 0.5))
            if not terrain.in_bounds(x, y):
                boundary_exit = (
                    min(max(x, 0), terrain.width - 1),
                    min(max(y, 0), terrain.height - 1),
                )
                if first_blocked is None:
                    first_blocked = boundary_exit
                    first_source = boundary_exit
                    first_kind = "bounds"
                break
            cell_point = (x, y)
            if cell_point == last_cell:
                step_distance += radial_step
                continue
            last_cell = cell_point
            cell_distance = math.hypot(x - cx, y - cy)
            if cell_distance > radius + EPSILON:
                step_distance += radial_step
                continue
            cell = terrain.cell(x, y)
            slope = (cell.elevation - eye_height) / max(cell_distance, EPSILON)
            if horizon_slope is None or slope > horizon_slope + 0.01:
                visible.add(cell_point)
                horizon_slope = slope
                horizon_source = cell_point
                horizon_kind = "ridge"
            else:
                source = horizon_source if horizon_source is not None else (cx, cy)
                blocker = Blocker(
                    source,
                    horizon_kind,
                    f"角度 {angle_deg:.2f}° 的视线低于前向地形天际线",
                )
                candidate_blockers[cell_point] = blocker
                if first_blocked is None:
                    first_blocked = cell_point
                    first_source = source
                    first_kind = horizon_kind
            step_distance += radial_step

        steps.append(
            ScanStep(
                angle_deg=angle_deg,
                first_blocked=first_blocked,
                blocker_source=first_source,
                blocker_kind=first_kind,
                boundary_exit=boundary_exit,
            )
        )

    # A cell seen by any angular sample is visible; discard provisional blockers.
    blocked = {
        target: blocker
        for target, blocker in candidate_blockers.items()
        if target not in visible
    }
    return ScanVisibility(
        checkpoint_id=checkpoint_id,
        center=center,
        radius=radius,
        angle_step_deg=angle_step_deg,
        radial_step=radial_step,
        visible=visible,
        blocked=blocked,
        steps=steps,
        origin_in_bounds=True,
    )


def compare_visibility(
    ray: RayVisibility,
    scan: ScanVisibility,
) -> dict[str, Any]:
    """Compare exact rays with the angular sweep.

    The exact ray result is the strict evidence source. When the sweep reports
    visibility that the ray rejects, the ray blocker is attached to the
    difference record so the cause remains auditable.
    """
    all_cells = set(ray.visible) | set(ray.blocked) | set(scan.visible) | set(
        scan.blocked
    )
    differences: list[dict[str, Any]] = []
    for cell in sorted(all_cells):
        ray_visible = cell in ray.visible
        scan_visible = cell in scan.visible
        ray_blocker = ray.blocked.get(cell)
        scan_blocker = scan.blocked.get(cell)
        if ray_visible == scan_visible:
            if ray_visible:
                continue
            if (
                ray_blocker is None
                or scan_blocker is None
                or (
                    ray_blocker.source == scan_blocker.source
                    and ray_blocker.kind == scan_blocker.kind
                )
            ):
                continue
            differences.append(
                {
                    "cell": list(cell),
                    "ray_visible": False,
                    "scan_visible": False,
                    "cause": "blocker_source_mismatch",
                    "strict_source": list(ray_blocker.source)
                    if ray_blocker.source
                    else None,
                    "strict_kind": ray_blocker.kind,
                    "ray_blocker": ray_blocker.to_dict(),
                    "scan_blocker": scan_blocker.to_dict(),
                }
            )
            continue
        if ray_visible and not scan_visible:
            cause = (
                "scan_angular_gap"
                if scan_blocker is None
                else "scan_horizon_false_negative"
            )
            differences.append(
                {
                    "cell": list(cell),
                    "ray_visible": True,
                    "scan_visible": False,
                    "cause": cause,
                    "strict_source": None,
                    "strict_kind": "visible",
                    "ray_blocker": None,
                    "scan_blocker": scan_blocker.to_dict()
                    if scan_blocker is not None
                    else None,
                }
            )
            continue
        differences.append(
            {
                "cell": list(cell),
                "ray_visible": False,
                "scan_visible": True,
                "cause": "scan_false_positive_narrow_occluder",
                "strict_source": list(ray_blocker.source)
                if ray_blocker is not None and ray_blocker.source is not None
                else None,
                "strict_kind": ray_blocker.kind
                if ray_blocker is not None
                else "ridge",
                "ray_blocker": ray_blocker.to_dict()
                if ray_blocker is not None
                else None,
                "scan_blocker": None,
            }
        )

    counts: dict[str, int] = {}
    for item in differences:
        counts[item["cause"]] = counts.get(item["cause"], 0) + 1
    return {
        "checkpoint_id": ray.checkpoint_id,
        "strict_method": "ray",
        "difference_count": len(differences),
        "difference_causes": counts,
        "differences": differences,
        "summary": (
            "射线与扫描一致"
            if not differences
            else f"发现 {len(differences)} 个差异格，严格证据以逐格射线为准"
        ),
    }
