"""探方场景：数据模型、固定种子确定性生成、JSON 读写与非法输入校验。"""

from __future__ import annotations

import json
from dataclasses import dataclass, field

import numpy as np

from .geometry import EPS, point_circle_clearance, point_polygon_clearance


class SceneValidationError(ValueError):
    """场景校验失败，错误条目定位到具体记录员、器物或地层边界。"""

    def __init__(self, errors: list[dict]):
        self.errors = errors
        super().__init__("; ".join(f"[{e['entity']}] {e['reason']}" for e in errors))


@dataclass
class Recorder:
    rid: str
    position: np.ndarray
    target: np.ndarray
    max_speed: float
    avoid_radius: float
    accel_limit: float

    def to_dict(self) -> dict:
        return {
            "id": self.rid,
            "position": [float(self.position[0]), float(self.position[1])],
            "target": [float(self.target[0]), float(self.target[1])],
            "max_speed": float(self.max_speed),
            "avoid_radius": float(self.avoid_radius),
            "accel_limit": float(self.accel_limit),
        }


@dataclass
class CircleObstacle:
    oid: str
    center: np.ndarray
    radius: float

    def to_dict(self) -> dict:
        return {
            "id": self.oid,
            "kind": "circle",
            "center": [float(self.center[0]), float(self.center[1])],
            "radius": float(self.radius),
        }


@dataclass
class FormationSpec:
    kind: str  # "circle" 松散圆形 | "queue" 单列队列
    spacing: float
    strength: float
    break_tolerance: float

    def to_dict(self) -> dict:
        return {
            "kind": self.kind,
            "spacing": float(self.spacing),
            "strength": float(self.strength),
            "break_tolerance": float(self.break_tolerance),
        }


@dataclass
class Scene:
    seed: int
    bounds: tuple[float, float, float, float]
    polygons: list[tuple[str, np.ndarray]]
    obstacles: list[CircleObstacle]
    recorders: list[Recorder]
    formation: FormationSpec
    dt: float = 0.1
    meta: dict = field(default_factory=dict)

    @property
    def ids(self) -> list[str]:
        return [r.rid for r in self.recorders]

    def to_dict(self) -> dict:
        return {
            "seed": self.seed,
            "bounds": [float(v) for v in self.bounds],
            "dt": self.dt,
            "polygons": [
                {"id": pid, "vertices": [[float(x), float(y)] for x, y in poly]}
                for pid, poly in self.polygons
            ],
            "obstacles": [obs.to_dict() for obs in self.obstacles],
            "recorders": [rec.to_dict() for rec in self.recorders],
            "formation": self.formation.to_dict(),
            "meta": dict(self.meta),
        }

    def save_json(self, path: str) -> None:
        with open(path, "w", encoding="utf-8") as handle:
            json.dump(self.to_dict(), handle, ensure_ascii=False, indent=2)


def generate_scene(seed: int = 20261203, n_recorders: int = 6) -> Scene:
    """以固定种子确定性生成探方场景，重复调用结果逐字节一致。"""
    rng = np.random.default_rng(seed)
    bounds = (0.0, 0.0, 100.0, 100.0)

    polygon = np.array(
        [[38.0, 18.0], [54.0, 18.0], [54.0, 44.0], [38.0, 44.0]], dtype=float
    )
    polygons = [("P1", polygon)]

    obstacle_specs = [
        ("O1", (62.0, 72.0), 6.0),
        ("O2", (72.0, 30.0), 7.0),
        ("O3", (30.0, 74.0), 5.0),
    ]
    obstacles = [
        CircleObstacle(oid, np.asarray(center, dtype=float), radius)
        for oid, center, radius in obstacle_specs
    ]

    recorders: list[Recorder] = []
    ys = np.linspace(14.0, 86.0, n_recorders)
    target_ys = np.linspace(12.0, 88.0, n_recorders)
    for index in range(n_recorders):
        rid = f"R{index + 1}"
        start = np.array(
            [5.0 + rng.uniform(0.0, 4.0), float(ys[index]) + rng.uniform(-2.5, 2.5)]
        )
        target = np.array(
            [90.0 + rng.uniform(0.0, 5.0), float(target_ys[index]) + rng.uniform(-2.0, 2.0)]
        )
        for _ in range(50):
            if _point_blocked(target, polygons, obstacles):
                target = np.array(
                    [90.0 + rng.uniform(0.0, 5.0), rng.uniform(10.0, 90.0)]
                )
                continue
            break
        recorders.append(
            Recorder(
                rid=rid,
                position=start,
                target=target,
                max_speed=float(2.3 + rng.uniform(-0.2, 0.3)),
                avoid_radius=float(1.7 + rng.uniform(0.0, 0.5)),
                accel_limit=float(3.6 + rng.uniform(-0.3, 0.6)),
            )
        )

    formation = FormationSpec(
        kind="circle",
        spacing=4.4,
        strength=0.9,
        break_tolerance=2.2,
    )
    scene = Scene(
        seed=int(seed),
        bounds=bounds,
        polygons=polygons,
        obstacles=obstacles,
        recorders=recorders,
        formation=formation,
        dt=0.1,
        meta={"generator": "deterministic_default_rng", "n_recorders": n_recorders},
    )
    validate_scene(scene)
    return scene


def _point_blocked(
    point: np.ndarray,
    polygons: list[tuple[str, np.ndarray]],
    obstacles: list[CircleObstacle],
) -> bool:
    for _, poly in polygons:
        clearance, _, _ = point_polygon_clearance(point, poly)
        if clearance <= EPS:
            return True
    for obs in obstacles:
        clearance, _, _ = point_circle_clearance(point, obs.center, obs.radius)
        if clearance <= EPS:
            return True
    return False


def load_scene(data: dict) -> Scene:
    """从 JSON 兼容字典构建场景并立即执行全量校验。"""
    polygons = [
        (
            str(item["id"]),
            np.asarray(item["vertices"], dtype=float),
        )
        for item in data.get("polygons", [])
    ]
    obstacles = [
        CircleObstacle(
            str(item["id"]),
            np.asarray(item["center"], dtype=float),
            float(item["radius"]),
        )
        for item in data.get("obstacles", [])
    ]
    recorders = [
        Recorder(
            rid=str(item["id"]),
            position=np.asarray(item["position"], dtype=float),
            target=np.asarray(item["target"], dtype=float),
            max_speed=float(item["max_speed"]),
            avoid_radius=float(item["avoid_radius"]),
            accel_limit=float(item["accel_limit"]),
        )
        for item in data.get("recorders", [])
    ]
    formation_data = data["formation"]
    formation = FormationSpec(
        kind=str(formation_data["kind"]),
        spacing=float(formation_data["spacing"]),
        strength=float(formation_data["strength"]),
        break_tolerance=float(formation_data["break_tolerance"]),
    )
    scene = Scene(
        seed=int(data["seed"]),
        bounds=tuple(float(v) for v in data["bounds"]),
        polygons=polygons,
        obstacles=obstacles,
        recorders=recorders,
        formation=formation,
        dt=float(data.get("dt", 0.1)),
        meta=dict(data.get("meta", {})),
    )
    validate_scene(scene)
    return scene


def load_scene_file(path: str) -> Scene:
    with open(path, "r", encoding="utf-8") as handle:
        return load_scene(json.load(handle))


def validate_scene(scene: Scene) -> None:
    """全量非法输入校验，聚合所有错误后一次性抛出，拒绝后续帧推进。"""
    errors: list[dict] = []
    xmin, ymin, xmax, ymax = scene.bounds
    if not (xmin < xmax and ymin < ymax):
        errors.append({"entity": "探方边界", "reason": "边界范围无效，需满足 xmin<xmax 且 ymin<ymax"})
    if scene.dt <= 0:
        errors.append({"entity": "时间步长", "reason": f"dt 必须为正数，实际 {scene.dt}"})

    def in_bounds(point: np.ndarray) -> bool:
        return (
            np.isfinite(point).all()
            and xmin <= point[0] <= xmax
            and ymin <= point[1] <= ymax
        )

    seen_ids: set[str] = set()
    for rec in scene.recorders:
        entity = f"记录员 {rec.rid}"
        if not rec.rid or rec.rid in seen_ids:
            errors.append({"entity": entity, "reason": "标识缺失或重复"})
        seen_ids.add(rec.rid)
        if not np.isfinite(rec.position).all() or not in_bounds(rec.position):
            errors.append({"entity": entity, "reason": f"初始位置越界或非有限值 {rec.position.tolist()}"})
        if not np.isfinite(rec.target).all() or not in_bounds(rec.target):
            errors.append({"entity": entity, "reason": f"目标点越界或非有限值 {rec.target.tolist()}"})
        if rec.avoid_radius < 0:
            errors.append({"entity": entity, "reason": f"避让半径不得小于零，实际 {rec.avoid_radius}"})
        if rec.max_speed <= 0:
            errors.append({"entity": entity, "reason": f"最大速度必须为正数，实际 {rec.max_speed}"})
        if rec.accel_limit <= 0:
            errors.append({"entity": entity, "reason": f"加速上限必须为正数，实际 {rec.accel_limit}"})
        if _point_blocked(rec.position, scene.polygons, scene.obstacles):
            errors.append({"entity": entity, "reason": "初始位置位于地层边界或器物障碍内部"})
        if _point_blocked(rec.target, scene.polygons, scene.obstacles):
            errors.append({"entity": entity, "reason": "目标点位于地层边界或器物障碍内部"})

    for index, (pid, poly) in enumerate(scene.polygons):
        entity = f"地层边界 {pid}"
        if poly.shape[0] < 3 or not np.isfinite(poly).all():
            errors.append({"entity": entity, "reason": "多边形至少需要 3 个有限二维顶点"})
            continue
        if not all(in_bounds(vertex) for vertex in poly):
            errors.append({"entity": entity, "reason": "存在越界顶点"})

    for obs in scene.obstacles:
        entity = f"器物 {obs.oid}"
        if not np.isfinite(obs.center).all() or not in_bounds(obs.center):
            errors.append({"entity": entity, "reason": f"圆心越界或非有限值 {obs.center.tolist()}"})
        if obs.radius <= 0:
            errors.append({"entity": entity, "reason": f"障碍半径必须为正数，实际 {obs.radius}"})

    for i, left in enumerate(scene.recorders):
        for right in scene.recorders[i + 1 :]:
            distance = float(np.linalg.norm(left.position - right.position))
            safe = left.avoid_radius + right.avoid_radius
            if distance < safe - EPS:
                errors.append(
                    {
                        "entity": f"记录员 {left.rid}/{right.rid}",
                        "reason": f"初始位置相互重叠，距离 {distance:.3f} 小于安全间距 {safe:.3f}",
                    }
                )

    if scene.formation.kind not in ("circle", "queue"):
        errors.append({"entity": "队形配置", "reason": f"不支持的队形类型 {scene.formation.kind}"})
    if scene.formation.spacing <= 0 or scene.formation.strength <= 0:
        errors.append({"entity": "队形配置", "reason": "队形间距与强度系数必须为正数"})
    if scene.formation.break_tolerance <= 0:
        errors.append({"entity": "队形配置", "reason": "脱队容忍倍数必须为正数"})

    if errors:
        raise SceneValidationError(errors)
