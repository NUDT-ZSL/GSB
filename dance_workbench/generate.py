from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import numpy as np

from .config import load_config, data_dir_for
from .io_utils import write_json, sha256_file
from .pcm import render_music_track, write_pcm_s16le
from .geometry import as_xy, queue_centroid


def _seeded_rng(seed: int, stream: int) -> np.random.Generator:
    return np.random.default_rng((int(seed) + stream * 1000003) % (2**32))


def _build_queue_actors(
    queue_def: dict[str, Any],
    placement: dict[str, Any],
    rng: np.random.Generator,
) -> list[dict[str, Any]]:
    queue_id = queue_def["id"]
    count = int(placement.get("actor_count", queue_def["actor_count"]))
    spacing = float(placement.get("spacing_m", queue_def["spacing_m"]))
    center = np.asarray(placement["center"], dtype=np.float64)
    orientation = math_radians(float(placement.get("orientation_deg", queue_def["orientation_deg"])))
    axis = np.array([np.cos(orientation), np.sin(orientation)], dtype=np.float64)
    actors: list[dict[str, Any]] = []
    for index in range(count):
        offset = (index - (count - 1) / 2.0) * spacing
        jitter = rng.uniform(-0.02, 0.02, size=2)
        xy = center + offset * axis + jitter
        actors.append(
            {
                "id": f"{queue_id}-A{index + 1:02d}",
                "queue_id": queue_id,
                "role": "target",
                "xy": [round(float(xy[0]), 3), round(float(xy[1]), 3)],
            }
        )
    return actors


def math_radians(deg: float) -> float:
    import math

    return math.radians(deg)


def _build_formations(cfg: dict[str, Any], rng: np.random.Generator) -> dict[str, Any]:
    queue_defs = {q["id"]: q for q in cfg["queues"]}
    node_by_formation = {node["formation"]: node for node in cfg["nodes"]}
    keyframes: list[dict[str, Any]] = []
    for formation_id, formation in cfg["formations"].items():
        node = node_by_formation.get(formation_id)
        placements_out: dict[str, Any] = {}
        for queue_id, placement in formation["placements"].items():
            queue_def = queue_defs.get(queue_id, {"id": queue_id, "actor_count": 3, "spacing_m": 0.8})
            actors = _build_queue_actors(queue_def, placement, rng)
            placements_out[queue_id] = {
                "center": [float(placement["center"][0]), float(placement["center"][1])],
                "orientation_deg": float(placement.get("orientation_deg", queue_def.get("orientation_deg", 0.0))),
                "actor_count": len(actors),
                "actors": actors,
            }
        keyframes.append(
            {
                "formation_id": formation_id,
                "node_id": node["id"] if node else None,
                "time_ms": int(node["time_ms"]) if node else 0,
                "placements": placements_out,
            }
        )
    return {
        "coordinate_unit": "meter",
        "axes": {"x": "舞台左右(观众视角, 右为正)", "y": "舞台纵深(朝向舞台深处为正)"},
        "stage_bounds_m": {"x": [-10.0, 10.0], "y": [-2.0, 9.0]},
        "keyframes": keyframes,
    }


def _apply_occlusion_injections(
    cfg: dict[str, Any],
    formations_doc: dict[str, Any],
) -> list[dict[str, Any]]:
    """按注入样本在指定机位-目标队列视线上布置前排遮挡演员。"""
    half_window = int(cfg["timeline"]["conflict_window_half_ms"])
    program_duration = int(cfg["timeline"]["program_duration_ms"])
    cameras = {cam["id"]: cam for cam in cfg["cameras"]}
    keyframe_by_id = {kf["formation_id"]: kf for kf in formations_doc["keyframes"]}
    node_by_id = {node["id"]: node for node in cfg["nodes"]}
    truths: list[dict[str, Any]] = []

    for spec in cfg.get("occlusion_injections", []):
        node = node_by_id[spec["node_id"]]
        keyframe = keyframe_by_id[node["formation"]]
        target_queue_id = spec["queue_id"]
        target_placement = keyframe["placements"][target_queue_id]
        target_actors = target_placement["actors"]
        centroid = queue_centroid(target_actors)
        camera = cameras[spec["camera_id"]]
        cam_xy = as_xy(camera["position_xy"])

        fraction = float(spec.get("fraction", 0.5))
        blocker_center = cam_xy + fraction * (centroid - cam_xy)
        sight = centroid - cam_xy
        sight_len = float(np.linalg.norm(sight))
        sight_unit = sight / sight_len
        perpendicular = np.array([-sight_unit[1], sight_unit[0]], dtype=np.float64)
        orientation_deg = float(np.degrees(np.arctan2(perpendicular[1], perpendicular[0])))

        count = int(spec.get("blocker_actors", 3))
        spacing = 0.45
        blocker_actors: list[dict[str, Any]] = []
        for index in range(count):
            offset = (index - (count - 1) / 2.0) * spacing
            xy = blocker_center + offset * perpendicular
            blocker_actors.append(
                {
                    "id": f"{spec['blocker_queue_id']}-B{index + 1:02d}",
                    "queue_id": spec["blocker_queue_id"],
                    "role": "front_row",
                    "injected_for": spec["id"],
                    "xy": [round(float(xy[0]), 3), round(float(xy[1]), 3)],
                }
            )
        keyframe["placements"][spec["blocker_queue_id"]] = {
            "center": [round(float(blocker_center[0]), 3), round(float(blocker_center[1]), 3)],
            "orientation_deg": round(orientation_deg, 3),
            "kind": "blocker",
            "actor_count": count,
            "actors": blocker_actors,
        }

        start_ms = max(0, int(node["time_ms"]) - half_window)
        end_ms = min(program_duration, int(node["time_ms"]) + half_window)
        truths.append(
            {
                "id": spec["id"],
                "node_id": spec["node_id"],
                "switch_time_ms": int(node["time_ms"]),
                "camera_id": spec["camera_id"],
                "queue_id": target_queue_id,
                "blocker_queue_id": spec["blocker_queue_id"],
                "blocker_actor_ids": [actor["id"] for actor in blocker_actors],
                "window_start_ms": start_ms,
                "window_end_ms": end_ms,
                "blocker_center_xy": [round(float(blocker_center[0]), 3), round(float(blocker_center[1]), 3)],
                "note": "生成时内嵌的已知前排遮挡样本，检测器必须命中且不得在其他切换点误报",
            }
        )
    return truths


def _beat_grid(cfg: dict[str, Any]) -> tuple[list[int], dict[int, int]]:
    period = int(cfg["music"]["beat_period_ms"])
    phase = int(cfg["music"].get("beat_phase_ms", 0))
    range_start, range_end = cfg["beat_range_ms"]
    times: list[int] = []
    index_by_time: dict[int, int] = {}
    k = 0
    t = range_start + ((phase - range_start) % period)
    while t <= range_end:
        times.append(int(t))
        index_by_time[int(t)] = k
        k += 1
        t += period
    return times, index_by_time


def generate_dataset(
    config_path: str | Path | None = None,
    out_dir: str | Path | None = None,
    seed_override: int | None = None,
) -> dict[str, Any]:
    cfg = load_config(config_path)
    if seed_override is not None:
        cfg["seed"] = int(seed_override)
    seed = int(cfg["seed"])
    data_dir = Path(out_dir) if out_dir else data_dir_for(cfg)
    data_dir.mkdir(parents=True, exist_ok=True)

    clean_cfg = {k: v for k, v in cfg.items() if not k.startswith("_")}
    write_json(data_dir / "config_used.json", clean_cfg)

    timeline_cfg = cfg["timeline"]
    fps = int(cfg["video"]["fps"])
    frame_interval_ms = 1000.0 / fps
    sample_rate = int(cfg["audio"]["sample_rate_hz"])
    beat_times, beat_index_by_time = _beat_grid(cfg)

    score_dir = data_dir / "score"
    write_json(
        score_dir / "beat_grid.json",
        {
            "unit": "millisecond",
            "time_base": "unified_integer_ms",
            "beat_period_ms": int(cfg["music"]["beat_period_ms"]),
            "beat_phase_ms": int(cfg["music"].get("beat_phase_ms", 0)),
            "bpm": int(cfg["music"]["bpm"]),
            "beats_ms": beat_times,
            "beat_indices": list(range(len(beat_times))),
        },
    )
    write_json(
        score_dir / "action_markers.json",
        {
            "unit": "millisecond",
            "time_base": "unified_integer_ms",
            "actions": cfg["actions"],
        },
    )
    write_json(
        score_dir / "constraints.json",
        {
            "program_duration_ms": int(timeline_cfg["program_duration_ms"]),
            "min_switch_interval_ms": int(timeline_cfg["min_switch_interval_ms"]),
            "offset_tolerance_ms": int(timeline_cfg["offset_tolerance_ms"]),
            "action_mapping_tolerance_ms": int(timeline_cfg["action_mapping_tolerance_ms"]),
            "conflict_window_half_ms": int(timeline_cfg["conflict_window_half_ms"]),
            "switch_penalty": float(timeline_cfg["switch_penalty"]),
        },
    )

    formation_rng = _seeded_rng(seed, 11)
    formations_doc = _build_formations(cfg, formation_rng)
    injected_truth = _apply_occlusion_injections(cfg, formations_doc)
    write_json(score_dir / "formations.json", formations_doc)

    camera_records: list[dict[str, Any]] = []
    file_manifest: list[dict[str, Any]] = []

    for cam_index, cam in enumerate(cfg["cameras"]):
        cam_id = cam["id"]
        offset = int(cam["start_offset_ms"])
        duration_ms = int(cam["duration_ms"])
        cam_dir = data_dir / "cameras" / cam_id
        audio_dir = data_dir / "audio"
        cam_dir.mkdir(parents=True, exist_ok=True)
        audio_dir.mkdir(parents=True, exist_ok=True)

        frame_count = int(round(duration_ms / frame_interval_ms))
        frame_times_ms = [int(round(i * frame_interval_ms)) for i in range(frame_count)]
        frames_doc = {
            "camera_id": cam_id,
            "fps": fps,
            "frame_interval_ms": frame_interval_ms,
            "frame_count": frame_count,
            "duration_ms": duration_ms,
            "frame_times_ms": frame_times_ms,
            "note": "逐帧采样时刻为机位本地整数毫秒（自该机录制零点起）",
        }
        write_json(cam_dir / "frames.json", frames_doc)
        file_manifest.append({"path": f"cameras/{cam_id}/frames.json", "bytes": (cam_dir / "frames.json").stat().st_size})

        local_beats: list[int] = []
        local_beat_indices: list[int] = []
        for beat_time in beat_times:
            local_time = beat_time - offset
            if 0 <= local_time <= duration_ms:
                local_beats.append(int(local_time))
                local_beat_indices.append(int(beat_index_by_time[beat_time]))
        beats_doc = {
            "camera_id": cam_id,
            "time_unit": "millisecond_local",
            "beat_period_ms": int(cfg["music"]["beat_period_ms"]),
            "beats_ms": local_beats,
            "beat_indices": local_beat_indices,
        }
        write_json(cam_dir / "beats.json", beats_doc)
        file_manifest.append({"path": f"cameras/{cam_id}/beats.json", "bytes": (cam_dir / "beats.json").stat().st_size})

        action_hits: list[dict[str, Any]] = []
        for action in cfg["actions"]:
            local_marker = int(action["time_ms"]) - offset
            if 0 <= local_marker <= duration_ms:
                frame_index = int(round(local_marker / frame_interval_ms))
                frame_index = min(max(frame_index, 0), frame_count - 1)
                frame_time_ms = frame_times_ms[frame_index]
                action_hits.append(
                    {
                        "action_id": action["action_id"],
                        "name": action["name"],
                        "node_id": action.get("node_id"),
                        "canonical_time_ms": int(action["time_ms"]),
                        "local_time_ms": local_marker,
                        "observable": True,
                        "frame_index": frame_index,
                        "frame_time_ms": frame_time_ms,
                    }
                )
            else:
                action_hits.append(
                    {
                        "action_id": action["action_id"],
                        "name": action["name"],
                        "node_id": action.get("node_id"),
                        "canonical_time_ms": int(action["time_ms"]),
                        "local_time_ms": None,
                        "observable": False,
                        "reason": "动作时刻落在该机录制区间之外",
                    }
                )
        write_json(cam_dir / "action_hits.json", {"camera_id": cam_id, "action_hits": action_hits})
        file_manifest.append(
            {"path": f"cameras/{cam_id}/action_hits.json", "bytes": (cam_dir / "action_hits.json").stat().st_size}
        )

        audio_rng = _seeded_rng(seed, 101 + cam_index * 17)
        track = render_music_track(
            sample_rate,
            duration_ms,
            offset,
            int(cfg["music"]["beat_period_ms"]),
            int(cfg["music"].get("beat_phase_ms", 0)),
            beat_index_by_time,
            audio_rng,
            cfg["audio"],
        )
        pcm_path = audio_dir / f"{cam_id}.pcm"
        write_pcm_s16le(pcm_path, track)
        file_manifest.append({"path": f"audio/{cam_id}.pcm", "bytes": pcm_path.stat().st_size})
        camera_records.append(
            {
                "camera_id": cam_id,
                "name": cam["name"],
                "start_offset_ms_truth": offset,
                "duration_ms": duration_ms,
                "frame_count": frame_count,
                "beat_count": len(local_beats),
                "audio_samples": int(track.shape[0]),
                "pcm_path": f"audio/{cam_id}.pcm",
            }
        )

    audio_manifest = {
        "encoding": cfg["audio"]["encoding"],
        "sample_rate_hz": sample_rate,
        "channels": 1,
        "bit_depth": 16,
        "byte_order": "little-endian",
        "format": "raw_pcm_s16le",
        "tracks": {cam["id"]: f"audio/{cam['id']}.pcm" for cam in cfg["cameras"]},
    }
    write_json(audio_dir / "audio_manifest.json", audio_manifest)

    ground_truth = {
        "schema": "dance-workbench/ground-truth/v1",
        "seed": seed,
        "dataset_id": cfg["dataset_id"],
        "reference_camera": cfg["reference_camera"],
        "time_base": "unified_integer_millisecond",
        "offset_convention": (
            "offset_ms[c] = 机位c录制零点在统一时间基上的时刻 - 参考机位录制零点时刻；"
            "映射公式 T_unified = t_local_ms + offset_ms[c]；参考机位偏移恒为 0。"
        ),
        "start_offsets_ms": {cam["id"]: int(cam["start_offset_ms"]) for cam in cfg["cameras"]},
        "directions": {
            cam["id"]: (
                "reference_zero"
                if int(cam["start_offset_ms"]) == 0
                else ("early" if int(cam["start_offset_ms"]) < 0 else "late")
            )
            for cam in cfg["cameras"]
        },
        "constraints": {
            "program_duration_ms": int(timeline_cfg["program_duration_ms"]),
            "min_switch_interval_ms": int(timeline_cfg["min_switch_interval_ms"]),
        },
        "nodes": [
            {
                "id": node["id"],
                "time_ms": int(node["time_ms"]),
                "formation": node["formation"],
                "focus_queue": node["focus_queue"],
                "within_program": int(node["time_ms"]) <= int(timeline_cfg["program_duration_ms"]),
            }
            for node in cfg["nodes"]
        ],
        "injected_occlusions": injected_truth,
        "camera_geometry": [
            {"camera_id": cam["id"], "position_xy": cam["position_xy"], "look_at_xy": cam["look_at_xy"]}
            for cam in cfg["cameras"]
        ],
        "revision_demo": cfg.get("revision_demo"),
    }
    write_json(data_dir / "ground_truth.json", ground_truth)

    for entry in file_manifest:
        entry["sha256"] = sha256_file(data_dir / entry["path"])
    dataset_manifest = {
        "schema": "dance-workbench/dataset-manifest/v1",
        "seed": seed,
        "dataset_id": cfg["dataset_id"],
        "generated_by": "dance_workbench.generate",
        "deterministic": True,
        "cameras": camera_records,
        "files": file_manifest + [
            {"path": "config_used.json", "sha256": sha256_file(data_dir / "config_used.json")},
            {"path": "ground_truth.json", "sha256": sha256_file(data_dir / "ground_truth.json")},
            {"path": "score/formations.json", "sha256": sha256_file(score_dir / "formations.json")},
            {"path": "score/action_markers.json", "sha256": sha256_file(score_dir / "action_markers.json")},
            {"path": "score/beat_grid.json", "sha256": sha256_file(score_dir / "beat_grid.json")},
            {"path": "score/constraints.json", "sha256": sha256_file(score_dir / "constraints.json")},
            {"path": "audio/audio_manifest.json", "sha256": sha256_file(audio_dir / "audio_manifest.json")},
        ],
    }
    write_json(data_dir / "dataset_manifest.json", dataset_manifest)
    return dataset_manifest


def main() -> None:
    import argparse

    parser = argparse.ArgumentParser(description="生成固定种子三机位排练素材")
    parser.add_argument("--config", default=None)
    parser.add_argument("--out", default=None)
    parser.add_argument("--seed", type=int, default=None)
    args = parser.parse_args()
    manifest = generate_dataset(args.config, args.out, args.seed)
    print(
        f"[generate] seed={manifest['seed']} cameras={len(manifest['cameras'])} "
        f"files={len(manifest['files'])} -> {args.out or 'data/rehearsal'}"
    )


if __name__ == "__main__":
    main()
