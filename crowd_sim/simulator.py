"""群体运动推演内核：按逻辑帧合成力、裁剪速度/加速度、积分位置并输出状态。"""

from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np

from .events import Event, EventDetector
from .forces import (
    ForceConfig,
    formation_forces,
    formation_radius,
    obstacle_force,
    repulsion_forces,
    target_force,
)
from .geometry import (
    EPS,
    point_circle_clearance,
    point_polygon_clearance,
    unit_vector,
)
from .scene import Scene, SceneValidationError, validate_scene


@dataclass
class SimConfig:
    max_frames: int = 1200
    substeps: int = 8
    arrival_radius: float = 0.8
    collision_iterations: int = 6


@dataclass
class FrameOutput:
    frame: int
    time: float
    positions: dict[str, np.ndarray]
    velocities: dict[str, np.ndarray]
    forces: dict[str, dict]
    center: np.ndarray
    events: list[Event] = field(default_factory=list)


class CrowdSimulator:
    """确定性推演器：无随机数参与，相同输入得到逐帧完全一致的输出。"""

    def __init__(
        self,
        scene: Scene,
        force_config: ForceConfig | None = None,
        sim_config: SimConfig | None = None,
    ):
        validate_scene(scene)
        self.scene = scene
        self.force_config = force_config or ForceConfig()
        self.sim_config = sim_config or SimConfig()
        self.positions = {rec.rid: rec.position.copy() for rec in scene.recorders}
        self.velocities = {rec.rid: np.zeros(2) for rec in scene.recorders}
        self._prev_velocities = {rec.rid: np.zeros(2) for rec in scene.recorders}
        self.radii = {rec.rid: rec.avoid_radius for rec in scene.recorders}
        self.records = {
            rec.rid: {"max_speed": rec.max_speed, "accel_limit": rec.accel_limit}
            for rec in scene.recorders
        }
        self.detector = EventDetector(scene)
        self.frames: list[FrameOutput] = []
        self.slide_sides = {rec.rid: 0 for rec in scene.recorders}

    def run(self) -> list[FrameOutput]:
        frame0 = self._collect_frame(0)
        self.frames.append(frame0)
        for frame in range(1, self.sim_config.max_frames + 1):
            output = self.step(frame)
            self.frames.append(output)
            if self._all_arrived():
                break
        return self.frames

    def step(self, frame: int) -> FrameOutput:
        try:
            validate_scene(self.scene)
        except SceneValidationError:
            raise
        config = self.force_config
        center = self._team_center()

        repulsion = repulsion_forces(self.positions, self.radii, config)
        target_distances = {
            rec.rid: float(np.linalg.norm(self.positions[rec.rid] - rec.target))
            for rec in self.scene.recorders
        }
        formation, formation_diag = formation_forces(
            self.positions, center, self.scene, config, target_distances
        )

        force_details: dict[str, dict] = {}
        new_velocities: dict[str, np.ndarray] = {}
        ordered_ids = sorted(self.positions)
        for rec in self.scene.recorders:
            rid = rec.rid
            agent_index = ordered_ids.index(rid)
            # 绕行完全由带记忆的切向避让力完成，目标吸引力始终指向真实记录点。
            guided_target = rec.target
            slide_side = self._pick_slide_side(rid, rec)
            goal, goal_detail = target_force(
                self.positions[rid], guided_target, rec.max_speed, config
            )
            obstacle, obstacle_details = obstacle_force(
                self.positions[rid],
                self.velocities[rid],
                guided_target,
                rec.avoid_radius,
                self.scene,
                config,
                agent_index=agent_index,
                slide_side=slide_side,
            )
            avoid = repulsion[rid] + obstacle
            total = goal + avoid + formation[rid]

            desired_velocity = total / 1.0  # 单位质量
            velocity = self._constrain_velocity(
                self.velocities[rid], desired_velocity, rec.max_speed, rec.accel_limit
            )
            new_velocities[rid] = velocity

            force_details[rid] = {
                "target": {
                    "vector": goal.tolist(),
                    "magnitude": goal_detail["magnitude"],
                    "target_distance": float(
                        np.linalg.norm(self.positions[rid] - rec.target)
                    ),
                },
                "agent_repulsion": {
                    "vector": repulsion[rid].tolist(),
                    "magnitude": float(np.linalg.norm(repulsion[rid])),
                },
                "obstacle": {
                    "vector": obstacle.tolist(),
                    "magnitude": float(np.linalg.norm(obstacle)),
                    "sources": obstacle_details,
                },
                "avoidance": {
                    "vector": avoid.tolist(),
                    "magnitude": float(np.linalg.norm(avoid)),
                },
                "formation": {
                    "vector": formation[rid].tolist(),
                    **formation_diag["details"][rid],
                },
                "total": {
                    "vector": total.tolist(),
                    "magnitude": float(np.linalg.norm(total)),
                },
            }

        self.velocities = new_velocities
        self._integrate()
        # 子步中的壁面速度重定向可能改变方向/速率：帧末先相对上一帧速度
        # 重新裁剪加速度增量，再裁剪最大速度，严格满足两项运动学约束。
        for rec in self.scene.recorders:
            velocity = self.velocities[rec.rid]
            max_delta = rec.accel_limit * self.scene.dt
            delta = velocity - self._prev_velocities[rec.rid]
            delta_norm = float(np.linalg.norm(delta))
            if delta_norm > max_delta + EPS:
                velocity = self._prev_velocities[rec.rid] + delta * (max_delta / delta_norm)
            speed = float(np.linalg.norm(velocity))
            if speed > rec.max_speed + EPS:
                velocity = velocity * (rec.max_speed / speed)
            self.velocities[rec.rid] = velocity
        self._prev_velocities = {rid: vel.copy() for rid, vel in self.velocities.items()}
        center = self._team_center()
        events = self.detector.detect(frame, self.positions, self.radii, center)
        output = FrameOutput(
            frame=frame,
            time=frame * self.scene.dt,
            positions={rid: pos.copy() for rid, pos in self.positions.items()},
            velocities={rid: vel.copy() for rid, vel in self.velocities.items()},
            forces=force_details,
            center=center.copy(),
            events=events,
        )
        return output

    def _pick_slide_side(self, rid: str, rec) -> int:
        """首次贴近障碍时按目标切向分量固定绕行侧，之后保持恒定直到离开影响区。"""
        if self.slide_sides[rid] != 0:
            return self.slide_sides[rid]
        position = self.positions[rid]
        best_side = 0
        for pid, polygon in self.scene.polygons:
            clearance, normal, _ = point_polygon_clearance(position, polygon)
            if clearance > rec.avoid_radius + 0.5:
                continue
            tangent = np.array([-normal[1], normal[0]])
            alignment = float(tangent @ unit_vector(rec.target - position))
            best_side = 1 if alignment >= 0 else -1
            break
        if best_side == 0:
            for obs in self.scene.obstacles:
                clearance, normal, _ = point_circle_clearance(
                    position, obs.center, obs.radius
                )
                if clearance > rec.avoid_radius + 0.5:
                    continue
                tangent = np.array([-normal[1], normal[0]])
                alignment = float(tangent @ unit_vector(rec.target - position))
                best_side = 1 if alignment >= 0 else -1
                break
        if best_side != 0:
            self.slide_sides[rid] = best_side
        return best_side

    def _constrain_velocity(
        self,
        current: np.ndarray,
        desired: np.ndarray,
        max_speed: float,
        accel_limit: float,
    ) -> np.ndarray:
        """先在加速度允许增量内转向/变速，再裁剪最大速度，保证高速下仍可转向。"""
        max_delta = accel_limit * self.scene.dt
        desired_speed = float(np.linalg.norm(desired))
        current_speed = float(np.linalg.norm(current))
        if desired_speed < EPS or current_speed < EPS:
            velocity = current + np.clip(desired - current, -max_delta, max_delta)
        else:
            desired_dir = desired / desired_speed
            current_dir = current / current_speed
            # 转向分量：把当前方向朝期望方向旋转，转角受加速度增量约束。
            lateral = desired_dir - current_dir
            lateral_norm = float(np.linalg.norm(lateral))
            if lateral_norm > EPS:
                # 方向调整使用独立的角向预算（受加速度上限约束但不被高速压成近零），
                # 保证满速航行时仍可逐帧转向，避免被锁死在单方向上滑行。
                turn_budget = min(1.0, 1.7 * max_delta / max(current_speed, EPS))
                turn_step = min(lateral_norm, turn_budget)
                new_dir = current_dir + lateral * (turn_step / lateral_norm)
                new_dir = new_dir / float(np.linalg.norm(new_dir))
            else:
                new_dir = current_dir
            # 纵向分量：速度大小变化同样受加速度增量约束。
            target_speed = min(desired_speed, max_speed)
            new_speed = current_speed + np.clip(
                target_speed - current_speed, -max_delta, max_delta
            )
            velocity = new_dir * new_speed
        speed = float(np.linalg.norm(velocity))
        if speed > max_speed:
            velocity = velocity * (max_speed / speed)
        return velocity

    def _collect_frame(self, frame: int) -> FrameOutput:
        center = self._team_center()
        forces = {
            rec.rid: {
                "target": {"vector": [0.0, 0.0], "magnitude": 0.0},
                "agent_repulsion": {"vector": [0.0, 0.0], "magnitude": 0.0},
                "obstacle": {"vector": [0.0, 0.0], "magnitude": 0.0, "sources": []},
                "avoidance": {"vector": [0.0, 0.0], "magnitude": 0.0},
                "formation": {"vector": [0.0, 0.0], "magnitude": 0.0},
                "total": {"vector": [0.0, 0.0], "magnitude": 0.0},
            }
            for rec in self.scene.recorders
        }
        events = self.detector.detect(frame, self.positions, self.radii, center)
        return FrameOutput(
            frame=0,
            time=0.0,
            positions={rid: pos.copy() for rid, pos in self.positions.items()},
            velocities={rid: vel.copy() for rid, vel in self.velocities.items()},
            forces=forces,
            center=center.copy(),
            events=events,
        )

    def _integrate(self) -> None:
        sub_dt = self.scene.dt / self.sim_config.substeps
        for _ in range(self.sim_config.substeps):
            for rid in self.positions:
                self.positions[rid] = self.positions[rid] + self.velocities[rid] * sub_dt
            self._resolve_agent_collisions()
            self._resolve_surfaces()

    def _resolve_agent_collisions(self) -> None:
        ids = sorted(self.positions)
        for _ in range(self.sim_config.collision_iterations):
            for index, left_id in enumerate(ids):
                for right_id in ids[index + 1 :]:
                    delta = self.positions[left_id] - self.positions[right_id]
                    distance = float(np.linalg.norm(delta))
                    safe = self.radii[left_id] + self.radii[right_id]
                    if distance >= safe:
                        continue
                    if distance < EPS:
                        direction = np.array([1.0, 0.0])
                        distance = 0.0
                    else:
                        direction = delta / distance
                    overlap = safe - distance
                    # 等质量对分修正，位置层面保证不互相穿越。
                    self.positions[left_id] += direction * (overlap / 2.0)
                    self.positions[right_id] -= direction * (overlap / 2.0)
                    # 消除相向速度分量，只保留切向运动，从速度层面抑制下一子步再次穿透。
                    closing = (self.velocities[left_id] - self.velocities[right_id]) @ direction
                    if closing < 0:
                        correction = direction * (closing / 2.0)
                        self.velocities[left_id] -= correction
                        self.velocities[right_id] += correction

    def _resolve_surfaces(self) -> None:
        xmin, ymin, xmax, ymax = self.scene.bounds
        for rid, position in self.positions.items():
            for pid, polygon in self.scene.polygons:
                clearance, normal, _ = point_polygon_clearance(position, polygon)
                if clearance < self.radii[rid]:
                    # 位置层面始终把单位保持在避让半径之外（满足硬性验收）。
                    position += normal * (self.radii[rid] - clearance)
                    self._redirect_inward_velocity(rid, normal, clearance)
            for obs in self.scene.obstacles:
                clearance, normal, _ = point_circle_clearance(
                    position, obs.center, obs.radius
                )
                if clearance < self.radii[rid]:
                    position += normal * (self.radii[rid] - clearance)
                    self._redirect_inward_velocity(rid, normal, clearance)
            position[0] = np.clip(position[0], xmin + self.radii[rid], xmax - self.radii[rid])
            position[1] = np.clip(position[1], ymin + self.radii[rid], ymax - self.radii[rid])

    def _redirect_inward_velocity(
        self, rid: str, normal: np.ndarray, clearance: float
    ) -> None:
        """把指向障碍内部的法向速度分量重定向为切向滑行，避免动能在壁面被浪费。"""
        velocity = self.velocities[rid]
        inward_component = float(velocity @ normal)
        if inward_component >= 0:
            return
        tangent = np.array([-normal[1], normal[0]])
        slide_side = self.slide_sides.get(rid, 1) or 1
        if float(tangent @ velocity) < 0:
            tangent = -tangent
        if slide_side < 0:
            tangent = -tangent
        # 移除内法向分量，把等量速率并入当前绕行切向，保持速率不超过原速度大小。
        tangential = velocity - normal * inward_component
        redirected = tangential + tangent * abs(inward_component)
        original_speed = float(np.linalg.norm(velocity))
        max_speed = self.records[rid]["max_speed"]
        speed = float(np.linalg.norm(redirected))
        # 重定向不允许凭空增加速率，先限制到原速率，再限制到最大速度。
        cap = min(original_speed, max_speed)
        if speed > cap:
            redirected *= cap / speed
        self.velocities[rid] = redirected

    def _team_center(self) -> np.ndarray:
        return np.mean(np.vstack([self.positions[rid] for rid in sorted(self.positions)]), axis=0)

    def _all_arrived(self) -> bool:
        for rec in self.scene.recorders:
            distance = float(np.linalg.norm(self.positions[rec.rid] - rec.target))
            if distance > self.sim_config.arrival_radius:
                return False
        return True


def state_hash(frames: list[FrameOutput]) -> str:
    """对全部帧的位置、速度与事件做确定性摘要，用于两次重放一致性比对。"""
    tokens: list[str] = []
    for output in frames:
        for rid in sorted(output.positions):
            pos = np.round(output.positions[rid], 9)
            vel = np.round(output.velocities[rid], 9)
            tokens.append(f"{output.frame}:{rid}:p={pos.tolist()}:v={vel.tolist()}")
        for event in output.events:
            tokens.append(
                f"{output.frame}:evt:{event.kind}:{event.agent_ids}:{round(event.metric, 9)}"
            )
    import hashlib

    return hashlib.sha256("\n".join(tokens).encode("utf-8")).hexdigest()


def run_simulation(scene: Scene, **kwargs) -> tuple[CrowdSimulator, list[FrameOutput]]:
    simulator = CrowdSimulator(scene, **kwargs)
    frames = simulator.run()
    return simulator, frames


def expected_formation_radius(scene: Scene) -> float:
    return formation_radius(scene)
