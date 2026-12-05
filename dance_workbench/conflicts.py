from __future__ import annotations

from typing import Any

from .geometry import (
    as_xy,
    blocker_actors_in_keyframe,
    composition_fit,
    keyframe_for_node,
    queue_actors_in_keyframe,
    queue_centroid,
    sight_blocked,
)


def evaluate_sight_on_doc(
    cfg: dict[str, Any],
    formations_doc: dict[str, Any],
    node: dict[str, Any],
    camera_id: str,
    queue_id: str | None = None,
) -> dict[str, Any]:
    """基于已落盘队形坐标（含注入的前排遮挡演员）判定视线遮挡。"""
    timeline = cfg["timeline"]
    keyframes = {kf["formation_id"]: kf for kf in formations_doc["keyframes"]}
    keyframe = keyframes[node["formation"]]
    camera = next(cam for cam in cfg["cameras"] if cam["id"] == camera_id)
    target_queue = queue_id or node["focus_queue"]
    target_actors = queue_actors_in_keyframe(keyframe, target_queue)
    blockers = blocker_actors_in_keyframe(keyframe)
    camera_xy = as_xy(camera["position_xy"])
    target_points = [actor["xy"] for actor in target_actors]
    hits = sight_blocked(
        camera_xy,
        target_points,
        blockers,
        float(timeline["actor_radius_m"]),
        float(timeline["sight_margin_m"]),
    )
    centroid = queue_centroid(target_actors) if target_actors else None
    orientation = 0.0
    placement = keyframe["placements"].get(target_queue)
    if placement is not None:
        orientation = float(placement.get("orientation_deg", 0.0))
    fit = (
        composition_fit(cfg, camera, target_actors, orientation)
        if target_actors
        else 0.0
    )
    return {
        "node_id": node["id"],
        "node_time_ms": int(node["time_ms"]),
        "camera_id": camera_id,
        "camera_name": camera["name"],
        "camera_xy": [float(camera_xy[0]), float(camera_xy[1])],
        "look_at_xy": camera.get("look_at_xy"),
        "queue_id": target_queue,
        "queue_label": next((q["label"] for q in cfg["queues"] if q["id"] == target_queue), target_queue),
        "target_centroid_xy": [round(float(centroid[0]), 3), round(float(centroid[1]), 3)] if centroid is not None else None,
        "target_actor_ids": [actor["id"] for actor in target_actors],
        "blocker_actor_ids": [actor["id"] for actor in blockers],
        "blocked": bool(hits),
        "hits": hits,
        "composition_fit": fit,
    }


def suggest_alternative(
    cfg: dict[str, Any],
    formations_doc: dict[str, Any],
    node: dict[str, Any],
    blocked_camera_id: str,
    effective_offsets: dict[str, int],
    camera_durations: dict[str, int],
) -> dict[str, Any]:
    """在未被遮挡且录制窗口覆盖切换时刻的机位中，按构图分给出替代建议。"""
    switch_time = int(node["time_ms"])
    candidates: list[dict[str, Any]] = []
    for cam_cfg in cfg["cameras"]:
        cam_id = cam_cfg["id"]
        if cam_id == blocked_camera_id:
            continue
        offset_ms = int(effective_offsets[cam_id])
        window_start = offset_ms
        window_end = offset_ms + int(camera_durations[cam_id])
        covering = window_start <= switch_time <= window_end
        sight = evaluate_sight_on_doc(cfg, formations_doc, node, cam_id)
        candidates.append(
            {
                "camera_id": cam_id,
                "camera_name": cam_cfg["name"],
                "covering_switch_time": covering,
                "blocked": sight["blocked"],
                "composition_fit": sight["composition_fit"],
                "sight": sight,
            }
        )
    feasible = [
        item
        for item in candidates
        if item["covering_switch_time"] and not item["blocked"]
    ]
    order_rank = {cam["id"]: index for index, cam in enumerate(cfg["cameras"])}
    feasible.sort(key=lambda item: (-float(item["composition_fit"]), order_rank[item["camera_id"]]))
    recommended = feasible[0] if feasible else None
    return {
        "suggested_camera_id": recommended["camera_id"] if recommended else None,
        "suggested_camera_name": recommended["camera_name"] if recommended else None,
        "ranking": [
            {
                "camera_id": item["camera_id"],
                "camera_name": item["camera_name"],
                "covering_switch_time": item["covering_switch_time"],
                "blocked": item["blocked"],
                "composition_fit": item["composition_fit"],
            }
            for item in sorted(
                candidates,
                key=lambda item: (
                    item["blocked"],
                    not item["covering_switch_time"],
                    -float(item["composition_fit"]),
                    order_rank[item["camera_id"]],
                ),
            )
        ],
    }


def detect_conflicts(
    cfg: dict[str, Any],
    formations_doc: dict[str, Any],
    plan: dict[str, Any],
    effective_offsets: dict[str, int],
    camera_durations: dict[str, int],
) -> dict[str, Any]:
    """对切换清单中的每个切换点，检查前/后机位对目标队列的视线遮挡。"""
    half_window = int(cfg["timeline"]["conflict_window_half_ms"])
    program_duration = int(cfg["timeline"]["program_duration_ms"])
    nodes_by_id = {node["id"]: node for node in cfg["nodes"]}
    conflicts: list[dict[str, Any]] = []

    for switch in sorted(plan["switch_list"], key=lambda sw: (sw["switch_time_ms"], sw["switch_id"])):
        node = nodes_by_id[switch["node_id"]]
        for camera_id in (switch["prev_camera_id"], switch["next_camera_id"]):
            sight = evaluate_sight_on_doc(cfg, formations_doc, node, camera_id)
            if not sight["blocked"]:
                continue
            start_ms = max(0, int(switch["switch_time_ms"]) - half_window)
            end_ms = min(program_duration, int(switch["switch_time_ms"]) + half_window)
            alternative = suggest_alternative(
                cfg, formations_doc, node, camera_id, effective_offsets, camera_durations
            )
            conflict_id = f"CF-{switch['node_id']}-{camera_id}"
            conflicts.append(
                {
                    "conflict_id": conflict_id,
                    "switch_id": switch["switch_id"],
                    "node_id": switch["node_id"],
                    "node_label": switch.get("trigger_node_label"),
                    "switch_time_ms": int(switch["switch_time_ms"]),
                    "start_ms": int(start_ms),
                    "end_ms": int(end_ms),
                    "window_half_ms": half_window,
                    "cameras_in_switch": [switch["prev_camera_id"], switch["next_camera_id"]],
                    "prev_camera_id": switch["prev_camera_id"],
                    "next_camera_id": switch["next_camera_id"],
                    "blocked_camera_id": camera_id,
                    "blocked_camera_name": sight["camera_name"],
                    "blocked_queue_id": sight["queue_id"],
                    "blocked_queue_label": sight["queue_label"],
                    "camera_xy": sight["camera_xy"],
                    "target_centroid_xy": sight["target_centroid_xy"],
                    "target_actor_ids": sight["target_actor_ids"],
                    "blocker_actor_ids": sight["blocker_actor_ids"],
                    "geometry_hits": sight["hits"],
                    "suggested_camera_id": alternative["suggested_camera_id"],
                    "suggested_camera_name": alternative["suggested_camera_name"],
                    "alternative_ranking": alternative["ranking"],
                    "diagnosis": (
                        f"{node['id']} 切换点 {switch['switch_time_ms']}ms 处，"
                        f"{sight['camera_name']}({camera_id}) 望向 {sight['queue_label']}"
                        f"({sight['queue_id']}) 的视线被前排演员 {', '.join(sight['hits'][i]['blocker_id'] for i in range(min(2, len(sight['hits']))))} 遮挡；"
                        f"建议改用 {alternative['suggested_camera_name']}({alternative['suggested_camera_id']})。"
                        if alternative["suggested_camera_id"]
                        else "存在遮挡且无可行替代机位"
                    ),
                }
            )

    conflicts.sort(key=lambda item: (item["start_ms"], item["conflict_id"]))
    for index, conflict in enumerate(conflicts, start=1):
        conflict["sequence"] = index
    return {
        "schema": "dance-workbench/conflict-list/v1",
        "detection_model": "camera-ray vs front-row actor disks (radius=actor_radius+sight_margin)",
        "actor_radius_m": float(cfg["timeline"]["actor_radius_m"]),
        "sight_margin_m": float(cfg["timeline"]["sight_margin_m"]),
        "conflict_count": len(conflicts),
        "conflicts": conflicts,
    }


def audit_all_node_sights(
    cfg: dict[str, Any],
    formations_doc: dict[str, Any],
) -> dict[str, Any]:
    """扫描成片时长内全部节点 × 全部机位 × 焦点队列的视线，供误报核对。"""
    program_duration = int(cfg["timeline"]["program_duration_ms"])
    records: list[dict[str, Any]] = []
    blocked_keys: list[dict[str, str]] = []
    for node in cfg["nodes"]:
        if int(node["time_ms"]) > program_duration:
            continue
        for cam_cfg in cfg["cameras"]:
            sight = evaluate_sight_on_doc(cfg, formations_doc, node, cam_cfg["id"])
            records.append(
                {
                    "node_id": node["id"],
                    "node_time_ms": int(node["time_ms"]),
                    "camera_id": cam_cfg["id"],
                    "queue_id": node["focus_queue"],
                    "blocked": sight["blocked"],
                    "hit_blocker_ids": sorted({hit["blocker_id"] for hit in sight["hits"]}),
                }
            )
            if sight["blocked"]:
                blocked_keys.append(
                    {"node_id": node["id"], "camera_id": cam_cfg["id"], "queue_id": node["focus_queue"]}
                )
    return {
        "schema": "dance-workbench/sight-audit/v1",
        "scanned_pairs": len(records),
        "blocked_pairs": blocked_keys,
        "records": records,
    }
