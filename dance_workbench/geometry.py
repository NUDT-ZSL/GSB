from __future__ import annotations

import math
from typing import Any, Iterable

import numpy as np


def as_xy(point: Iterable[float]) -> np.ndarray:
    arr = np.asarray(list(point), dtype=np.float64)
    if arr.shape != (2,):
        raise ValueError(f"坐标必须是 [x, y]，得到 {arr.shape}")
    return arr


def queue_centroid(actors: list[dict[str, Any]]) -> np.ndarray:
    coords = np.array([as_xy(actor["xy"]) for actor in actors], dtype=np.float64)
    return coords.mean(axis=0)


def queue_axis(orientation_deg: float) -> np.ndarray:
    angle = math.radians(float(orientation_deg))
    return np.array([math.cos(angle), math.sin(angle)], dtype=np.float64)


def segment_disk_distance(p1: Iterable[float], p2: Iterable[float], center: Iterable[float]) -> float:
    """圆心 center 到线段 p1-p2 的最短距离（米）。"""
    start = as_xy(p1)
    end = as_xy(p2)
    disk = as_xy(center)
    direction = end - start
    length_sq = float(direction @ direction)
    if length_sq <= 1e-12:
        return float(np.linalg.norm(disk - start))
    projection = float(((disk - start) @ direction) / length_sq)
    projection = min(1.0, max(0.0, projection))
    closest = start + projection * direction
    return float(np.linalg.norm(disk - closest))


def sight_blocked(
    camera_xy: Iterable[float],
    target_points: Iterable[Iterable[float]],
    blocker_actors: Iterable[dict[str, Any]],
    actor_radius_m: float,
    sight_margin_m: float,
) -> list[dict[str, Any]]:
    """判定机位到目标队列的视线是否被前排演员圆盘遮挡。

    返回命中的遮挡明细（去重到 目标点-遮挡演员 粒度）。
    """
    cam = as_xy(camera_xy)
    radius = float(actor_radius_m) + float(sight_margin_m)
    hits: list[dict[str, Any]] = []
    seen: set[tuple[str, str]] = set()
    for target_index, target in enumerate(target_points):
        for blocker in blocker_actors:
            distance = segment_disk_distance(cam, target, blocker["xy"])
            if distance <= radius:
                key = (str(target_index), str(blocker["id"]))
                if key in seen:
                    continue
                seen.add(key)
                hits.append(
                    {
                        "target_index": target_index,
                        "blocker_id": str(blocker["id"]),
                        "distance_m": round(distance, 4),
                        "clearance_radius_m": round(radius, 4),
                    }
                )
    return hits


def keyframe_for_node(cfg: dict[str, Any], node: dict[str, Any]) -> dict[str, Any]:
    formation_id = node["formation"]
    return cfg["formations"][formation_id]


def queue_actors_in_keyframe(keyframe: dict[str, Any], queue_id: str) -> list[dict[str, Any]]:
    placement = keyframe["placements"].get(queue_id)
    if placement is None:
        return []
    return list(placement.get("actors", []))


def blocker_actors_in_keyframe(keyframe: dict[str, Any]) -> list[dict[str, Any]]:
    actors: list[dict[str, Any]] = []
    for queue_id, placement in keyframe["placements"].items():
        if queue_id.startswith("QF") or placement.get("kind") == "blocker":
            actors.extend(placement.get("actors", []))
    return actors


def evaluate_camera_sight(
    cfg: dict[str, Any],
    node: dict[str, Any],
    camera_id: str,
    queue_id: str | None = None,
) -> dict[str, Any]:
    """对某个节点队形下某机位观察某队列的视线做几何判定。"""
    timeline = cfg["timeline"]
    camera = next(cam for cam in cfg["cameras"] if cam["id"] == camera_id)
    target_queue = queue_id or node["focus_queue"]
    keyframe = keyframe_for_node(cfg, node)
    target_actors = queue_actors_in_keyframe(keyframe, target_queue)
    blockers = blocker_actors_in_keyframe(keyframe)
    camera_xy = camera["position_xy"]
    target_points = [actor["xy"] for actor in target_actors]
    hits = sight_blocked(
        camera_xy,
        target_points,
        blockers,
        float(timeline["actor_radius_m"]),
        float(timeline["sight_margin_m"]),
    )
    centroid = queue_centroid(target_actors) if target_actors else np.array([0.0, 0.0])
    return {
        "node_id": node["id"],
        "node_time_ms": int(node["time_ms"]),
        "camera_id": camera_id,
        "camera_xy": [float(camera_xy[0]), float(camera_xy[1])],
        "queue_id": target_queue,
        "target_centroid_xy": [round(float(centroid[0]), 3), round(float(centroid[1]), 3)],
        "target_actor_ids": [actor["id"] for actor in target_actors],
        "blocker_actor_ids": [actor["id"] for actor in blockers],
        "blocked": bool(hits),
        "hits": hits,
    }


def composition_fit(
    cfg: dict[str, Any],
    camera: dict[str, Any],
    queue_actors: list[dict[str, Any]],
    orientation_deg: float,
) -> float:
    """机位对目标队列的构图适配分（0..1，越大越好）。

    由距离适配与正面/侧向视角（视线与队列走向的垂直程度）组成，
    不包含前排遮挡（遮挡由冲突检测单独裁决）。
    """
    timeline = cfg["timeline"]
    centroid = queue_centroid(queue_actors)
    cam_xy = as_xy(camera["position_xy"])
    sight = centroid - cam_xy
    distance = float(np.linalg.norm(sight))
    ideal = float(timeline["fit_distance_ideal_m"])
    scale = float(timeline["fit_distance_scale_m"])
    distance_score = math.exp(-(((distance - ideal) / scale) ** 2))

    sight_unit = sight / distance if distance > 1e-9 else np.array([0.0, 1.0])
    axis = queue_axis(orientation_deg)
    cross_2d = float(sight_unit[0] * axis[1] - sight_unit[1] * axis[0])
    frontal_score = abs(cross_2d)
    fit = 0.5 * distance_score + 0.5 * frontal_score
    return round(min(1.0, max(0.0, fit)), 6)
