"""Fuse appearance + motion into a condition latent, propagate by steps, decode."""

from __future__ import annotations

import hashlib
from typing import Any

import numpy as np

from .config import CompletionParams
from .detect import DetectedSegment
from .features import extract_appearance_condition, estimate_motion_condition
from .render import build_background, draw_block

LATENT_EMBED_DIM = 16


def deterministic_projection(
    input_dim: int, output_dim: int, seed: int, salt: int
) -> np.ndarray:
    """Fixed random projection matrix derived solely from the fixed seed."""
    rng = np.random.default_rng(((int(seed) * 2_654_435_761) ^ (int(salt) * 2_246_822_519)) & 0x7FFFFFFF)
    matrix = rng.standard_normal((input_dim, output_dim))
    return matrix / np.sqrt(max(1, input_dim))


def _checksum(vector: np.ndarray) -> str:
    return hashlib.sha1(np.asarray(vector, dtype=np.float64).tobytes()).hexdigest()[:16]


def build_condition_latent(
    frames: np.ndarray,
    mask: np.ndarray,
    segment: DetectedSegment,
    params: CompletionParams,
    flow_fn: Any,
    background: np.ndarray,
) -> dict[str, Any]:
    """Extract features and fuse them into the reusable condition latent."""
    appearance = extract_appearance_condition(frames, segment, background, params)
    motion = estimate_motion_condition(
        frames, mask, segment, params, flow_fn, background=background
    )

    descriptor = appearance["condition_descriptor"]
    proj_app = deterministic_projection(
        descriptor.shape[0], LATENT_EMBED_DIM, params.seed, salt=11
    )
    z_app = descriptor @ proj_app

    motion_vector = np.array(
        [
            motion["v_before"]["dx"],
            motion["v_before"]["dy"],
            motion["v_after"]["dx"],
            motion["v_after"]["dy"],
            motion["v_cross"]["dx"],
            motion["v_cross"]["dy"],
            motion["v_fused"]["dx"],
            motion["v_fused"]["dy"],
        ],
        dtype=np.float64,
    )
    proj_mot = deterministic_projection(8, LATENT_EMBED_DIM, params.seed, salt=23)
    z_mot = motion_vector @ proj_mot

    w_app = float(params.w_appearance)
    w_mot = float(params.w_motion)
    fused_embed = w_app * z_app + w_mot * z_mot

    before_block = appearance["block_at_before"]
    if before_block is None:
        from .errors import E_REF_INSUFFICIENT, BusinessError

        raise BusinessError(
            E_REF_INSUFFICIENT,
            f"缺帧段 [{segment.start}, {segment.end}] 前参考帧中未检测到前景块",
            details={"segment": segment.to_dict()},
        )

    height, width = frames.shape[1], frames.shape[2]
    anchor_x, anchor_y = before_block["top_left"]
    block_color = before_block["color"]
    block_w = int(before_block["width"])
    block_h = int(before_block["height"])
    vx = float(motion["v_fused"]["dx"])
    vy = float(motion["v_fused"]["dy"])

    structured = np.array(
        [
            appearance["road_color"][0] / 255.0,
            appearance["road_color"][1] / 255.0,
            appearance["road_color"][2] / 255.0,
            block_color[0] / 255.0,
            block_color[1] / 255.0,
            block_color[2] / 255.0,
            block_w / float(width),
            block_h / float(height),
            anchor_x / float(width),
            anchor_y / float(height),
            vx,
            vy,
        ],
        dtype=np.float64,
    )
    latent_vector = np.concatenate([structured, fused_embed])

    step = float(segment.step) if segment.step is not None else float(params.short_step)
    latent = {
        "latent_vector": latent_vector,
        "latent_dim": int(latent_vector.shape[0]),
        "latent_norm": float(np.linalg.norm(latent_vector)),
        "latent_checksum": _checksum(latent_vector),
        "fused_embed": fused_embed,
        "fused_embed_norm": float(np.linalg.norm(fused_embed)),
        "weights": {"appearance": w_app, "motion": w_mot},
        "projection": {
            "appearance_input_dim": int(descriptor.shape[0]),
            "motion_input_dim": 8,
            "embed_dim": LATENT_EMBED_DIM,
            "seed": int(params.seed),
        },
        "appearance_summary": {
            "descriptor_dim": appearance["descriptor_dim"],
            "descriptor_norm": appearance["descriptor_norm"],
            "per_ref_descriptor_norms": appearance["per_ref_descriptor_norms"],
            "road_color": appearance["road_color"],
            "block_at_before": before_block,
            "block_at_after": appearance["block_at_after"],
            "reference_indices": appearance["reference_indices"],
        },
        "motion_summary": motion,
        "decode_params": {
            "seed": int(params.seed),
            "height": int(height),
            "width": int(width),
            "block_color": block_color,
            "block_width": block_w,
            "block_height": block_h,
            "anchor_x": float(anchor_x),
            "anchor_y": float(anchor_y),
            "vx": vx,
            "vy": vy,
        },
        "branch": segment.branch,
        "step": step,
    }
    return latent


def propagate_latents(
    latent: dict[str, Any], length: int, step: float
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Advance the trajectory latent in fixed-size pushes and sample every frame.

    Push key times are ``step, 2*step, ...`` with the final push shortened to
    land exactly on ``length``. Per-frame latents at integer tau are linearly
    interpolated between bracketing key latents.
    """
    params = latent["decode_params"]
    anchor_x = params["anchor_x"]
    anchor_y = params["anchor_y"]
    velocity_x = params["vx"]
    velocity_y = params["vy"]

    key_times: list[float] = [0.0]
    current = 0.0
    while current < length - 1e-12:
        current = min(current + float(step), float(length))
        key_times.append(round(current, 9))

    key_states: list[dict[str, Any]] = [{"tau": 0.0, "x": anchor_x, "y": anchor_y}]
    cur_x, cur_y = anchor_x, anchor_y
    previous_tau = 0.0
    pushes: list[dict[str, Any]] = []
    for tau in key_times[1:]:
        delta_t = tau - previous_tau
        cur_x += delta_t * velocity_x
        cur_y += delta_t * velocity_y
        key_states.append({"tau": float(tau), "x": float(cur_x), "y": float(cur_y)})
        pushes.append(
            {
                "from_tau": float(previous_tau),
                "to_tau": float(tau),
                "delta_t": float(delta_t),
                "latent_dx": float(delta_t * velocity_x),
                "latent_dy": float(delta_t * velocity_y),
            }
        )
        previous_tau = tau

    frame_states: list[dict[str, Any]] = []
    for tau_int in range(1, length + 1):
        tau = float(tau_int)
        left = key_states[0]
        right = key_states[-1]
        for index in range(len(key_states) - 1):
            if key_states[index]["tau"] <= tau <= key_states[index + 1]["tau"]:
                left = key_states[index]
                right = key_states[index + 1]
                break
        span = right["tau"] - left["tau"]
        alpha = 0.0 if span <= 1e-12 else (tau - left["tau"]) / span
        x = left["x"] + alpha * (right["x"] - left["x"])
        y = left["y"] + alpha * (right["y"] - left["y"])
        frame_states.append({"tau": tau_int, "x": float(x), "y": float(y)})

    schedule = {
        "length": int(length),
        "step": float(step),
        "key_times": key_times,
        "pushes": pushes,
        "frame_states": frame_states,
    }
    return frame_states, schedule


def decode_frames(
    latent: dict[str, Any],
    frame_states: list[dict[str, Any]],
) -> np.ndarray:
    """Decode per-frame trajectory latents into RGB frames via the renderer."""
    decode_params = latent["decode_params"]
    background = build_background(
        decode_params["seed"], decode_params["height"], decode_params["width"]
    )
    completed = np.empty(
        (len(frame_states), decode_params["height"], decode_params["width"], 3),
        dtype=np.uint8,
    )
    for index, state in enumerate(frame_states):
        frame = background.copy()
        draw_block(
            frame,
            state["x"],
            state["y"],
            int(decode_params["block_width"]),
            int(decode_params["block_height"]),
            tuple(decode_params["block_color"]),
        )
        completed[index] = frame
    return completed


def check_pixel_range(completed: np.ndarray, intact_frames: np.ndarray) -> dict[str, Any]:
    intact_min = int(np.min(intact_frames))
    intact_max = int(np.max(intact_frames))
    decoded_min = int(np.min(completed))
    decoded_max = int(np.max(completed))
    return {
        "decoded_min": decoded_min,
        "decoded_max": decoded_max,
        "intact_min": intact_min,
        "intact_max": intact_max,
        "within_uint8": bool(completed.dtype == np.uint8 and decoded_min >= 0 and decoded_max <= 255),
        "within_original_range": bool(decoded_min >= intact_min and decoded_max <= intact_max),
    }
