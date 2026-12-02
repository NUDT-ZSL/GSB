"""逐帧力学：目标吸引力、记录员互斥力、障碍滑动避让与队形保持力。"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from .geometry import (
    EPS,
    point_circle_clearance,
    point_polygon_clearance,
    unit_vector,
)
from .scene import Scene


@dataclass
class ForceConfig:
    target_gain: float = 6.0
    repulsion_gain: float = 22.0
    max_repulsion: float = 60.0
    obstacle_gain: float = 12.0
    max_obstacle_force: float = 70.0
    slide_gain: float = 1.8
    slide_bias: float = 4.5
    formation_gain: float = 0.9
    max_formation_force: float = 7.0
    # 到达减速区取约 2 秒全速行程，保证高速单位能在目标前平稳减速而不是冲过折返。
    arrival_radius: float = 4.5
    formation_release_distance: float = 22.0
    formation_release_span: float = 14.0


def target_force(
    position: np.ndarray,
    target: np.ndarray,
    max_speed: float,
    config: ForceConfig,
) -> tuple[np.ndarray, dict]:
    """目标吸引力：以期望速度方向构造，接近目标时平滑减速。"""
    delta = target - position
    distance = float(np.linalg.norm(delta))
    if distance < EPS:
        return np.zeros(2), {"distance": 0.0, "magnitude": 0.0}
    direction = delta / distance
    desired_speed = max_speed * min(1.0, distance / config.arrival_radius)
    force = direction * (config.target_gain * desired_speed)
    return force, {"distance": distance, "magnitude": float(np.linalg.norm(force))}


def repulsion_forces(
    positions: dict[str, np.ndarray],
    radii: dict[str, float],
    config: ForceConfig,
) -> dict[str, np.ndarray]:
    """两两互斥：间距小于避让半径之和时按反比平方衰减，逐单位求和并截断。"""
    forces = {rid: np.zeros(2) for rid in positions}
    ids = sorted(positions)
    for idx, left_id in enumerate(ids):
        for right_id in ids[idx + 1 :]:
            delta = positions[left_id] - positions[right_id]
            distance = float(np.linalg.norm(delta))
            safe = radii[left_id] + radii[right_id]
            if distance >= safe:
                continue
            direction = unit_vector(delta)
            if float(np.linalg.norm(direction)) < EPS:
                direction = np.array([1.0, 0.0])
            softened = max(distance, 0.05)
            magnitude = config.repulsion_gain * (safe - softened) ** 2 / softened**2
            push = direction * magnitude
            forces[left_id] += push
            forces[right_id] -= push
    for rid in forces:
        magnitude = float(np.linalg.norm(forces[rid]))
        if magnitude > config.max_repulsion:
            forces[rid] *= config.max_repulsion / magnitude
    return forces


def obstacle_force(
    position: np.ndarray,
    velocity: np.ndarray,
    target: np.ndarray,
    avoid_radius: float,
    scene: Scene,
    config: ForceConfig,
    agent_index: int = 0,
    slide_side: int = 0,
) -> tuple[np.ndarray, list[dict]]:
    """地层多边形与器物圆的法向排斥 + 切向滑动分量。"""
    total = np.zeros(2)
    details: list[dict] = []

    def add_surface(
        entity_id: str,
        kind: str,
        clearance: float,
        normal: np.ndarray,
        closest: np.ndarray | None = None,
    ) -> None:
        nonlocal total
        # 影响区略大于硬约束半径，保证单位贴近表面时就能获得切向绕行引导，
        # 而不是停在 clearance == avoid_radius 的临界线上失去避让力。
        influence = avoid_radius + 0.5
        if clearance > influence:
            return
        if clearance <= 0:
            magnitude = config.obstacle_gain * influence
        else:
            magnitude = config.obstacle_gain * (influence - clearance) ** 2 / max(clearance, 0.05)
        normal_push = normal * magnitude
        target_dir = unit_vector(target - position)
        if float(np.linalg.norm(target_dir)) < EPS:
            target_dir = unit_vector(velocity)
        tangent = np.array([-normal[1], normal[0]])
        # 绕行侧由带记忆的 slide_side 决定（+1/-1），保证贴边期间方向恒定不翻转；
        # 首次接近且目标切向分量明确时按目标方向选侧，否则用记录员索引确定性选侧。
        tangent_alignment = float(tangent @ target_dir)
        if slide_side < 0:
            tangent = -tangent
        elif slide_side == 0:
            if tangent_alignment < -0.05:
                tangent = -tangent
            elif abs(tangent_alignment) <= 0.05 and agent_index % 2 == 1:
                tangent = -tangent
        # 切向绕行：除随法向力增长的滑动分量外，再叠加一个稳定的绕行引导，
        # 保证单位贴边时能主动沿表面滑过而不是停在壁面上。
        slide = tangent * (
            config.slide_gain * magnitude + config.slide_bias
        )
        component = normal_push + slide
        total += component
        details.append(
            {
                "id": entity_id,
                "kind": kind,
                "clearance": float(clearance),
                "normal": [float(normal[0]), float(normal[1])],
                "normal_force": float(np.linalg.norm(normal_push)),
                "slide_force": float(np.linalg.norm(slide)),
                "magnitude": float(np.linalg.norm(component)),
            }
        )

    for pid, polygon in scene.polygons:
        clearance, normal, closest = point_polygon_clearance(position, polygon)
        add_surface(pid, "polygon", clearance, normal, closest)
    for obs in scene.obstacles:
        clearance, normal, closest = point_circle_clearance(
            position, obs.center, obs.radius
        )
        add_surface(obs.oid, "circle", clearance, normal, closest)

    magnitude = float(np.linalg.norm(total))
    if magnitude > config.max_obstacle_force:
        total *= config.max_obstacle_force / magnitude
    return total, details


def formation_slots(
    center: np.ndarray, scene: Scene
) -> dict[str, np.ndarray]:
    """按标识排序固定槽位，保证同种子下队形期望位置确定、不发生抖动。"""
    ids = sorted(r.rid for r in scene.recorders)
    spec = scene.formation
    count = len(ids)
    slots: dict[str, np.ndarray] = {}
    if spec.kind == "circle":
        # 松散圆形：槽位半径取相邻槽位间距等于期望间距，保证不小于安全间距。
        radius = spec.spacing / (2.0 * np.sin(np.pi / max(count, 1)))
        for index, rid in enumerate(ids):
            angle = 2.0 * np.pi * index / count
            slots[rid] = center + radius * np.array([np.cos(angle), np.sin(angle)])
    else:
        span = (count - 1) * spec.spacing
        for index, rid in enumerate(ids):
            offset = index * spec.spacing - span / 2.0
            slots[rid] = center + np.array([0.0, offset])
    return slots


def formation_radius(scene: Scene) -> float:
    ids = sorted(r.rid for r in scene.recorders)
    count = len(ids)
    if scene.formation.kind == "circle":
        return scene.formation.spacing / (2.0 * np.sin(np.pi / max(count, 1)))
    return (count - 1) * scene.formation.spacing / 2.0


def formation_forces(
    positions: dict[str, np.ndarray],
    center: np.ndarray,
    scene: Scene,
    config: ForceConfig,
    target_distances: dict[str, float] | None = None,
) -> tuple[dict[str, np.ndarray], dict]:
    """队形保持力：朝期望槽位偏差方向施加，散开/拥挤时自适应权重。"""
    spec = scene.formation
    targets = {rec.rid: rec.target for rec in scene.recorders}
    # 队形锚点在当前队伍中心与目标中心之间按整体推进度插值：
    # 行进中锚定队伍本身（脱队判定稳定），末端前移到目标中心（自然散开就位）。
    target_center = np.mean(
        np.vstack([targets[rid] for rid in sorted(targets)]), axis=0
    )
    travel = float(np.linalg.norm(target_center - center))
    initial_spread = float(
        np.mean(
            [
                np.linalg.norm(positions[rid] - center)
                for rid in positions
            ]
        )
    )
    progress = float(
        np.clip(1.0 - travel / max(initial_spread + travel, EPS), 0.0, 1.0)
    )
    anchor = center + (target_center - center) * progress
    slots = formation_slots(anchor, scene)
    distances = {rid: float(np.linalg.norm(positions[rid] - center)) for rid in positions}
    mean_distance = float(np.mean(list(distances.values())))
    expected_radius = formation_radius(scene)
    if expected_radius < EPS:
        density_ratio = 1.0
    else:
        density_ratio = mean_distance / expected_radius
    if density_ratio > 1.0:
        # 过度散开：提高权重收拢队伍。
        weight = spec.strength * min(2.0, density_ratio)
    else:
        # 过度拥挤：适度降低权重，避免队形力把成员重新压回彼此。
        weight = spec.strength * max(0.5, density_ratio)

    forces: dict[str, np.ndarray] = {}
    details: dict[str, dict] = {}
    target_distances = target_distances or {}
    for rid in sorted(positions):
        deviation = slots[rid] - positions[rid]
        # 远距时保持队形；进入记录点附近后在一段距离内线性释放，末端完全让位于目标吸引力。
        remaining = target_distances.get(rid, config.formation_release_distance)
        release = float(
            np.clip(
                (remaining - config.formation_release_span)
                / (config.formation_release_distance - config.formation_release_span),
                0.0,
                1.0,
            )
        )
        force = deviation * (config.formation_gain * weight * release)
        magnitude = float(np.linalg.norm(force))
        if magnitude > config.max_formation_force:
            force = force * (config.max_formation_force / magnitude)
        forces[rid] = force
        details[rid] = {
            "slot": [float(slots[rid][0]), float(slots[rid][1])],
            "deviation": [float(deviation[0]), float(deviation[1])],
            "center_distance": distances[rid],
            "weight": float(weight),
            "release": float(release),
            "target_center_distance": float(np.linalg.norm(center - target_center)),
            "magnitude": float(np.linalg.norm(force)),
        }
    diagnostics = {
        "details": details,
        "mean_center_distance": mean_distance,
        "expected_radius": expected_radius,
        "density_ratio": float(density_ratio),
        "weight": float(weight),
        "progress": progress,
        "anchor": [float(anchor[0]), float(anchor[1])],
    }
    return forces, diagnostics
