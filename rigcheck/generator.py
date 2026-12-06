"""Deterministic local dataset generator.

The generator produces a complete, self-contained sample dataset under an output
directory:

* ``scene.json`` / ``units`` + coordinate contract and pipeline thresholds;
* ``skeleton.json`` reference hierarchy with rest offsets and joint limits;
* ``markers/marker_map.json`` marker->joint clusters with local offsets;
* ``markers/<segment>.csv`` noisy marker trajectories with occlusion masks;
* ``mesh/mesh_vertices.csv``, ``mesh/faces.csv``, ``mesh/edges.csv``,
  ``mesh/weights.csv`` (at most four bones per vertex, sums to one);
* ``truth/joint_angles_<segment>.csv`` ground-truth local rotations;
* ``truth/marker_clean_<segment>.csv`` noiseless complete marker tracks;
* ``truth/reference_vertices_<segment>.npy`` analytic LBS reference vertices
  computed by an independent implementation;
* ``camera.json`` diagnostic camera;
* ``segments.json`` segment registry and ``expected_defects.json`` seeded anomaly
  manifest used as the independent hit-check baseline;
* ``generation_manifest.json`` with the fixed seed and file hashes.

All randomness comes from per-stream ``numpy.random.default_rng`` instances
seeded from the fixed global seed, so regenerating the same configuration is
byte-for-byte reproducible.  No network or external device is used.
"""

from __future__ import annotations

import csv
import hashlib
import json
import shutil
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import numpy as np

from . import DEFAULT_FPS, DEFAULT_SEED
from .math3d import (
    fk_world_matrices,
    homogeneous_transform,
    rotvec_to_matrix,
    transform_matrix,
)
from .naming import CANONICAL_JOINTS
from .topology import build_topology

SCHEMA_VERSION = "1.0"

# ---------------------------------------------------------------------------
# Skeleton definition (canonical order is parent-before-child)
# ---------------------------------------------------------------------------

REST_OFFSETS = np.array([
    [0.00, 0.95, 0.00],   # 0 pelvis (root world position)
    [0.00, 0.22, 0.00],   # 1 spine
    [0.00, 0.13, 0.00],   # 2 chest  -> chest origin y = 1.30
    [0.18, 0.00, 0.00],   # 3 shoulder_L
    [0.30, 0.00, 0.00],   # 4 elbow_L
    [0.27, 0.00, 0.00],   # 5 wrist_L
    [0.11, 0.00, 0.00],   # 6 hand_L
    [-0.18, 0.00, 0.00],  # 7 shoulder_R
    [-0.30, 0.00, 0.00],  # 8 elbow_R
    [-0.27, 0.00, 0.00],  # 9 wrist_R
    [-0.11, 0.00, 0.00],  # 10 hand_R
], dtype=np.float64)

PARENT_INDICES = np.array([-1, 0, 1, 2, 3, 4, 5, 2, 7, 8, 9], dtype=np.int64)

# Per-axis rotation-vector limits in radians (x, y, z components of the local
# rotation vector).  Truth choreography is authored inside these ranges.
JOINT_LIMITS: dict[str, list[list[float]]] = {
    "pelvis": [[-0.25, 0.25], [-0.30, 0.30], [-0.25, 0.25]],
    "spine": [[-0.35, 0.35], [-0.35, 0.35], [-0.35, 0.35]],
    "chest": [[-0.45, 0.45], [-0.45, 0.45], [-0.45, 0.45]],
    "shoulder_L": [[-1.00, 1.00], [-1.90, 1.90], [-2.50, 2.50]],
    "elbow_L": [[-0.60, 0.60], [-0.70, 0.70], [-0.20, 2.40]],
    "wrist_L": [[-0.90, 0.90], [-1.10, 1.10], [-1.30, 1.30]],
    "hand_L": [[-0.60, 0.60], [-0.60, 0.60], [-0.60, 0.60]],
    "shoulder_R": [[-1.00, 1.00], [-1.90, 1.90], [-2.50, 2.50]],
    "elbow_R": [[-0.60, 0.60], [-0.70, 0.70], [-0.20, 2.40]],
    "wrist_R": [[-0.90, 0.90], [-1.10, 1.10], [-1.30, 1.30]],
    "hand_R": [[-0.60, 0.60], [-0.60, 0.60], [-0.60, 0.60]],
}

JOINT_ALIASES: dict[str, list[str]] = {
    "pelvis": ["Pelvis", "pelvis_root", "hips", "root", "骨盆"],
    "spine": ["Spine", "spine1", "waist", "脊柱"],
    "chest": ["Chest", "thorax", "ribcage", "胸腔"],
    "shoulder_L": ["L_Shoulder", "Shoulder.L", "LeftShoulder", "left_shoulder", "左肩"],
    "elbow_L": ["L_Elbow", "Elbow.L", "LeftElbow", "left_elbow", "左肘"],
    "wrist_L": ["L_Wrist", "Wrist.L", "LeftWrist", "left_wrist", "左腕"],
    "hand_L": ["L_Hand", "Hand.L", "LeftHand", "left_hand", "左手"],
    "shoulder_R": ["R_Shoulder", "Shoulder.R", "RightShoulder", "right_shoulder", "右肩"],
    "elbow_R": ["R_Elbow", "Elbow.R", "RightElbow", "right_elbow", "右肘"],
    "wrist_R": ["R_Wrist", "Wrist.R", "RightWrist", "right_wrist", "右腕"],
    "hand_R": ["R_Hand", "Hand.R", "RightHand", "right_hand", "右手"],
}

MARKER_AXIS_X_OFFSET = 0.10
MARKER_AXIS_Y_OFFSET = 0.08


def build_marker_map() -> list[dict[str, Any]]:
    markers: list[dict[str, Any]] = []
    for joint_index, joint_id in enumerate(CANONICAL_JOINTS):
        markers.append({
            "marker_index": len(markers),
            "marker_id": f"M_{joint_id}",
            "joint": joint_id,
            "joint_index": joint_index,
            "role": "origin",
            "local_offset_m": [0.0, 0.0, 0.0],
        })
        markers.append({
            "marker_index": len(markers),
            "marker_id": f"M_{joint_id}_AX",
            "joint": joint_id,
            "joint_index": joint_index,
            "role": "axis_x",
            "local_offset_m": [MARKER_AXIS_X_OFFSET, 0.0, 0.0],
        })
        markers.append({
            "marker_index": len(markers),
            "marker_id": f"M_{joint_id}_AY",
            "joint": joint_id,
            "joint_index": joint_index,
            "role": "axis_y",
            "local_offset_m": [0.0, MARKER_AXIS_Y_OFFSET, 0.0],
        })
    return markers


# ---------------------------------------------------------------------------
# Arm tube mesh (left arm is the defect stage; topology is shared with checks)
# ---------------------------------------------------------------------------

# Arc-length stations along shoulder_L -> elbow_L -> wrist_L -> hand stub.
RING_ARCS: list[float] = [
    0.000, 0.0375, 0.075, 0.1125, 0.150, 0.1875, 0.225, 0.2625, 0.300,
    0.330, 0.370, 0.410, 0.450, 0.490, 0.530, 0.570,
    0.600, 0.630, 0.660,
]
RING_RADII: list[float] = [
    0.062, 0.060, 0.0585, 0.057, 0.056, 0.055, 0.054, 0.053, 0.055,
    0.053, 0.050, 0.047, 0.045, 0.043, 0.041, 0.039,
    0.036, 0.033, 0.030,
]
SIDES = 14

# Polyline control points (rest world coordinates), matching REST_OFFSETS chain.
ARM_PATH_POINTS = np.array([
    [0.18, 1.30, 0.0],   # shoulder_L origin
    [0.48, 1.30, 0.0],   # elbow_L origin
    [0.75, 1.30, 0.0],   # wrist_L origin
    [0.84, 1.30, 0.0],   # hand stub end
], dtype=np.float64)
ARM_PATH_ARC = np.array([0.0, 0.30, 0.57, 0.66], dtype=np.float64)


def _path_point_at_arc(arc: float) -> tuple[np.ndarray, np.ndarray]:
    """Return center point and unit tangent at arc length ``arc``."""
    arc = float(np.clip(arc, 0.0, ARM_PATH_ARC[-1]))
    segment = int(np.searchsorted(ARM_PATH_ARC, arc, side="right") - 1)
    segment = min(max(segment, 0), len(ARM_PATH_POINTS) - 2)
    arc_a, arc_b = ARM_PATH_ARC[segment], ARM_PATH_ARC[segment + 1]
    blend = 0.0 if arc_b == arc_a else (arc - arc_a) / (arc_b - arc_a)
    center = ARM_PATH_POINTS[segment] * (1.0 - blend) + ARM_PATH_POINTS[segment + 1] * blend
    tangent = ARM_PATH_POINTS[segment + 1] - ARM_PATH_POINTS[segment]
    tangent /= np.linalg.norm(tangent)
    return center, tangent


@dataclass
class ArmMesh:
    vertices: np.ndarray
    faces: np.ndarray
    rings: list[np.ndarray]          # vertex ids per ring, shape (SIDES,)
    ring_arcs: np.ndarray
    cap_prox: int
    cap_dist: int
    ring_of_vertex: np.ndarray


def build_arm_mesh() -> ArmMesh:
    vertices: list[list[float]] = []
    rings: list[np.ndarray] = []
    up_hint = np.array([0.0, 1.0, 0.0])
    for ring_id, arc in enumerate(RING_ARCS):
        center, tangent = _path_point_at_arc(arc)
        axis_u = np.cross(up_hint, tangent)
        axis_u /= np.linalg.norm(axis_u)
        axis_v = np.cross(tangent, axis_u)
        axis_v /= np.linalg.norm(axis_v)
        ring_ids: list[int] = []
        radius = RING_RADII[ring_id]
        for side in range(SIDES):
            theta = 2.0 * np.pi * side / SIDES
            offset = radius * (np.cos(theta) * axis_u + np.sin(theta) * axis_v)
            ring_ids.append(len(vertices))
            vertices.append((center + offset).tolist())
        rings.append(np.array(ring_ids, dtype=np.int64))

    cap_prox = len(vertices)
    vertices.append(ARM_PATH_POINTS[0].tolist())
    cap_dist = len(vertices)
    vertices.append(ARM_PATH_POINTS[-1].tolist())

    faces: list[list[int]] = []
    for ring_id in range(len(rings) - 1):
        current = rings[ring_id]
        following = rings[ring_id + 1]
        for side in range(SIDES):
            nxt = (side + 1) % SIDES
            a, b = int(current[side]), int(current[nxt])
            c, d = int(following[nxt]), int(following[side])
            faces.append([a, b, c])
            faces.append([a, c, d])
    for side in range(SIDES):
        nxt = (side + 1) % SIDES
        faces.append([cap_prox, int(rings[0][nxt]), int(rings[0][side])])
        faces.append([cap_dist, int(rings[-1][side]), int(rings[-1][nxt])])

    vertex_count = len(vertices)
    ring_of_vertex = np.full(vertex_count, -1, dtype=np.int64)
    for ring_id, ring in enumerate(rings):
        ring_of_vertex[ring] = ring_id

    return ArmMesh(
        vertices=np.asarray(vertices, dtype=np.float64),
        faces=np.asarray(faces, dtype=np.int64),
        rings=rings,
        ring_arcs=np.asarray(RING_ARCS, dtype=np.float64),
        cap_prox=cap_prox,
        cap_dist=cap_dist,
        ring_of_vertex=ring_of_vertex,
    )


# ---------------------------------------------------------------------------
# Weight binding
# ---------------------------------------------------------------------------

# Influence segments: (bone_a index, bone_b index, start point, end point).
WEIGHT_SEGMENTS = [
    (2, 3, np.array([0.00, 1.30, 0.0]), np.array([0.18, 1.30, 0.0])),   # chest->shoulder_L
    (3, 4, np.array([0.18, 1.30, 0.0]), np.array([0.48, 1.30, 0.0])),   # shoulder->elbow
    (4, 5, np.array([0.48, 1.30, 0.0]), np.array([0.75, 1.30, 0.0])),   # elbow->wrist
    (5, 6, np.array([0.75, 1.30, 0.0]), np.array([0.84, 1.30, 0.0])),   # wrist->hand
]
WEIGHT_SCALE_M = 0.055


def _point_segment_projection(point: np.ndarray, start: np.ndarray, end: np.ndarray) -> tuple[float, float]:
    direction = end - start
    length_sq = float(direction @ direction)
    blend = float(np.clip((point - start) @ direction / length_sq, 0.0, 1.0)) if length_sq > 0 else 0.0
    closest = start + blend * direction
    return blend, float(np.linalg.norm(point - closest))


def build_correct_weights(vertices: np.ndarray) -> np.ndarray:
    joint_count = len(CANONICAL_JOINTS)
    weights = np.zeros((vertices.shape[0], joint_count), dtype=np.float64)
    for vertex_id, point in enumerate(vertices):
        segment_weights: list[tuple[int, int, float, float]] = []
        for bone_a, bone_b, start, end in WEIGHT_SEGMENTS:
            blend, distance = _point_segment_projection(point, start, end)
            influence = np.exp(-distance / WEIGHT_SCALE_M)
            segment_weights.append((bone_a, bone_b, blend, influence))
        total = sum(item[3] for item in segment_weights)
        for bone_a, bone_b, blend, influence in segment_weights:
            share = influence / total
            weights[vertex_id, bone_a] += share * (1.0 - blend)
            weights[vertex_id, bone_b] += share * blend
        # Keep at most four bones per vertex and renormalize exactly.
        nonzero = np.nonzero(weights[vertex_id] > 1e-12)[0]
        if nonzero.shape[0] > 4:
            top = nonzero[np.argsort(weights[vertex_id][nonzero])[::-1][:4]]
            masked = np.zeros_like(weights[vertex_id])
            masked[top] = weights[vertex_id][top]
            weights[vertex_id] = masked / masked.sum()
        else:
            weights[vertex_id] /= weights[vertex_id].sum()
    return weights


def apply_seeded_weight_defects(weights: np.ndarray, mesh: ArmMesh) -> dict[str, Any]:
    """Inject the delivered (semantically wrong) binding defects.

    The table stays structurally valid (sums to 1, <=4 bones, known bones); the
    defects are wrong *associations* that only surface under extreme poses.
    Returns the seed manifest fragment with exact entity ids.
    """
    shoulder_l = CANONICAL_JOINTS.index("shoulder_L")
    wrist_l = CANONICAL_JOINTS.index("wrist_L")

    forearm_mid_ring = int(np.where(np.isclose(mesh.ring_arcs, 0.450))[0][0])
    spike_vertices = [int(mesh.rings[forearm_mid_ring][side]) for side in (0, 3, 7, 10)]
    for vertex_id in spike_vertices:
        weights[vertex_id, :] = 0.0
        weights[vertex_id, shoulder_l] = 1.0

    penetration_vertices = [int(mesh.rings[0][side]) for side in (2, 6, 11)]
    for vertex_id in penetration_vertices:
        weights[vertex_id, :] = 0.0
        weights[vertex_id, wrist_l] = 1.0

    topology = build_topology(mesh.vertices, mesh.faces)
    spike_edges = sorted({
        topology.edge_id(vertex_id, neighbor)
        for vertex_id in spike_vertices
        for face_id in topology.vertex_faces[vertex_id]
        for neighbor in mesh.faces[face_id]
        if int(neighbor) != vertex_id
    })
    penetration_edges = sorted({
        topology.edge_id(vertex_id, neighbor)
        for vertex_id in penetration_vertices
        for face_id in topology.vertex_faces[vertex_id]
        for neighbor in mesh.faces[face_id]
        if int(neighbor) != vertex_id
    })
    return {
        "spike_vertex_ids": spike_vertices,
        "spike_target_joint": "shoulder_L",
        "spike_edge_ids": spike_edges,
        "penetration_vertex_ids": penetration_vertices,
        "penetration_target_joint": "wrist_L",
        "penetration_edges": penetration_edges,
    }


# ---------------------------------------------------------------------------
# Choreography / truth angles
# ---------------------------------------------------------------------------


def _smoothstep(value: np.ndarray | float) -> np.ndarray:
    value = np.clip(value, 0.0, 1.0)
    return value * value * (3.0 - 2.0 * value)


def motion_truth(kind: str, frame_count: int, fps: float = DEFAULT_FPS) -> np.ndarray:
    """Return ``(F, J, 3)`` local rotation vectors for a scenario kind."""
    angles = np.zeros((frame_count, len(CANONICAL_JOINTS), 3), dtype=np.float64)
    frames = np.arange(frame_count, dtype=np.float64)
    time = frames / fps

    def set_joint(joint_id: str, component: int, values: np.ndarray | float) -> None:
        angles[:, CANONICAL_JOINTS.index(joint_id), component] = np.asarray(values, dtype=np.float64)

    if kind == "calm":
        # Near-static control clip: amplitudes stay far below the activation
        # range of the seeded weight defects, so the rig stays artifact-free.
        set_joint("pelvis", 1, 0.004 * np.sin(2.0 * np.pi * time / 4.0))
        set_joint("spine", 1, 0.006 * np.sin(2.0 * np.pi * time / 3.6 + 0.4))
        set_joint("chest", 2, 0.004 * np.sin(2.0 * np.pi * time / 3.0))
        set_joint("shoulder_L", 2, 0.006 + 0.008 * np.sin(2.0 * np.pi * time / 3.2))
        set_joint("shoulder_L", 1, 0.007 * np.sin(2.0 * np.pi * time / 2.8 + 1.0))
        set_joint("elbow_L", 2, 0.020 + 0.008 * np.sin(2.0 * np.pi * time / 2.2 + 0.7))
        set_joint("wrist_L", 2, 0.010 * np.sin(2.0 * np.pi * time / 1.8))
        set_joint("shoulder_R", 2, -0.004 - 0.007 * np.sin(2.0 * np.pi * time / 3.4 + 0.2))
        set_joint("elbow_R", 2, 0.018 + 0.006 * np.sin(2.0 * np.pi * time / 2.3 + 0.3))
        set_joint("wrist_R", 2, -0.009 * np.sin(2.0 * np.pi * time / 1.9))
    elif kind == "calm_arm":
        # Marker-fault clip uses only small arm motion; all diagnostic signal
        # comes from the capture corruption (burst/outliers/occlusion).
        set_joint("pelvis", 1, 0.005 * np.sin(2.0 * np.pi * time / 3.6))
        set_joint("spine", 1, 0.008 * np.sin(2.0 * np.pi * time / 3.0))
        set_joint("chest", 2, 0.008 * np.sin(2.0 * np.pi * time / 2.8))
        set_joint("shoulder_L", 2, 0.015 + 0.012 * np.sin(2.0 * np.pi * time / 2.8))
        set_joint("shoulder_L", 1, 0.012 * np.sin(2.0 * np.pi * time / 3.2 + 0.6))
        set_joint("elbow_L", 2, 0.025 + 0.012 * np.sin(2.0 * np.pi * time / 2.4 + 0.5))
        set_joint("wrist_L", 2, 0.015 * np.sin(2.0 * np.pi * time / 1.7))
        set_joint("wrist_L", 1, 0.008 * np.sin(2.0 * np.pi * time / 2.1))
        set_joint("shoulder_R", 2, -0.015 - 0.010 * np.sin(2.0 * np.pi * time / 2.9))
        set_joint("elbow_R", 2, 0.022 + 0.008 * np.sin(2.0 * np.pi * time / 2.4))
    elif kind == "swing_extreme":
        attack = _smoothstep((frames - 16.0) / 14.0)
        release = _smoothstep((frames - 42.0) / 12.0)
        envelope = attack * (1.0 - release)
        whip = np.sin(2.0 * np.pi * frames / 11.0) * envelope
        set_joint("pelvis", 1, 0.05 * envelope)
        set_joint("spine", 1, -0.08 * envelope)
        set_joint("chest", 1, -0.12 * envelope)
        set_joint("chest", 2, 0.10 * envelope)
        set_joint("shoulder_L", 2, -0.35 + 1.50 * envelope + 0.05 * whip)
        set_joint("shoulder_L", 1, 0.35 * envelope + 0.04 * np.sin(2.0 * np.pi * frames / 13.0) * envelope)
        set_joint("shoulder_L", 0, 0.10 * envelope)
        set_joint("elbow_L", 2, 0.30 + 1.75 * envelope + 0.06 * whip)
        set_joint("elbow_L", 1, -0.10 * envelope)
        set_joint("wrist_L", 2, 0.15 + 0.50 * envelope + 0.10 * np.sin(2.0 * np.pi * frames / 5.0) * envelope)
        set_joint("wrist_L", 1, 0.20 * envelope)
        set_joint("hand_L", 2, 0.20 + 0.25 * envelope)
        set_joint("shoulder_R", 2, -0.10 - 0.55 * envelope)
        set_joint("elbow_R", 2, 0.25 + 0.90 * envelope)
        set_joint("wrist_R", 2, -0.10 - 0.25 * envelope)
    else:  # pragma: no cover - defensive
        raise ValueError(f"Unknown motion kind {kind!r}")

    _assert_within_limits(angles)
    return angles


def _assert_within_limits(angles: np.ndarray, tolerance: float = 1e-9) -> None:
    for joint_id, limits in JOINT_LIMITS.items():
        joint_index = CANONICAL_JOINTS.index(joint_id)
        for axis in range(3):
            low, high = limits[axis]
            values = angles[:, joint_index, axis]
            if np.any(values < low - tolerance) or np.any(values > high + tolerance):
                raise AssertionError(
                    f"Truth motion for {joint_id} axis {axis} violates limits "
                    f"[{low}, {high}] in range [{values.min()}, {values.max()}]"
                )


# ---------------------------------------------------------------------------
# Segment catalogue and marker corruption scenarios
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class SegmentSpec:
    segment_id: str
    title: str
    scenario: str
    frame_count: int
    motion: str
    noise_sigma_m: float
    seed_stream: int
    gap_runs: tuple[tuple[int, int], ...] = ()
    burst: tuple[int, int, float] | None = None
    outliers: tuple[tuple[int, str, tuple[float, float, float]], ...] = ()
    weight_seeds: bool = False
    peak_window: tuple[int, int] = (24, 44)


SEGMENT_SPECS: list[SegmentSpec] = [
    SegmentSpec(
        segment_id="seg_baseline",
        title="平稳待机对照片段",
        scenario="baseline",
        frame_count=56,
        motion="calm",
        noise_sigma_m=0.0020,
        seed_stream=101,
    ),
    SegmentSpec(
        segment_id="seg_weight_spike",
        title="快速挥击-蒙皮权重缺陷",
        scenario="weight_defect",
        frame_count=64,
        motion="swing_extreme",
        noise_sigma_m=0.0022,
        seed_stream=202,
        weight_seeds=True,
        peak_window=(24, 44),
    ),
    SegmentSpec(
        segment_id="seg_marker_bad",
        title="捕捉噪声与连续遮挡",
        scenario="marker_defect",
        frame_count=64,
        motion="calm_arm",
        noise_sigma_m=0.0040,
        seed_stream=303,
        gap_runs=((40, 48),),
        burst=(18, 30, 0.055),
        outliers=(
            (22, "M_elbow_L", (0.0, 0.28, 0.0)),
            (27, "M_shoulder_L", (-0.22, 0.0, 0.08)),
            (25, "M_wrist_L_AX", (0.10, -0.18, 0.0)),
        ),
    ),
    SegmentSpec(
        segment_id="seg_mixed",
        title="标记与权重混合问题",
        scenario="mixed",
        frame_count=64,
        motion="swing_extreme",
        noise_sigma_m=0.0035,
        seed_stream=404,
        gap_runs=((50, 54),),
        burst=(10, 16, 0.045),
        outliers=((13, "M_elbow_L", (0.0, 0.20, 0.0)),),
        weight_seeds=True,
        peak_window=(26, 44),
    ),
]


PIPELINE_CONFIG: dict[str, Any] = {
    "smoothing_window_frames": 7,
    "smoothing_kernel": "triangular",
    "smoothing_method": "local_quadratic",
    "ik_tolerance_deg": 3.0,
    "ik_clean_max_deg": 10.0,
    "marker_residual_p95_warn_m": 0.015,
    "marker_residual_max_warn_m": 0.030,
    "ik_p95_warn_deg": 6.0,
    "ik_max_warn_deg": 10.0,
    "jitter_residual_m": 0.030,
    "stretch_ratio_limit": 2.0,
    "stretch_abs_excess_m": 0.06,
    "penetration_depth_m": 0.015,
    "penetration_max_depth_m": 0.06,
    "penetration_topo_radius": 2,
    "penetration_bary_eps": 1e-6,
    "weight_ratio_severe": 4.0,
    "min_event_records_for_weight": 100,
    "min_event_vertices_for_weight": 8,
    "interp_recon_rmse_limit_m": 0.02,
    "interp_recon_max_limit_m": 0.06,
}

CAMERA_CONFIG: dict[str, Any] = {
    "camera_id": "cam_diagnostic",
    "projection": "perspective",
    "eye_m": [0.42, 1.62, 1.55],
    "target_m": [0.38, 1.58, 0.0],
    "up": [0.0, 1.0, 0.0],
    "fov_y_deg": 42.0,
    "image_width": 1100,
    "image_height": 760,
    "near_m": 0.05,
    "far_m": 20.0,
}


# ---------------------------------------------------------------------------
# Independent analytic reference (separate implementation from skinning.py)
# ---------------------------------------------------------------------------

def _independent_fk(rest_offsets: np.ndarray, parent_indices: np.ndarray,
                    rotvecs: np.ndarray) -> list[np.ndarray]:
    """Plain-matrix FK written independently for the reference baseline."""
    matrices: list[np.ndarray] = []
    for joint in range(rest_offsets.shape[0]):
        rotation = rotvec_to_matrix(rotvecs[joint])
        local = transform_matrix(rotation, rest_offsets[joint])
        parent = int(parent_indices[joint])
        matrices.append(local if parent < 0 else matrices[parent] @ local)
    return matrices


def analytic_reference_vertices(
    rest_vertices: np.ndarray,
    dense_weights: np.ndarray,
    rotvecs_per_frame: np.ndarray,
) -> np.ndarray:
    """Independent LBS reference: ``(F, N, 3)`` using explicit per-bone loop."""
    frame_count = rotvecs_per_frame.shape[0]
    joint_count = REST_OFFSETS.shape[0]
    bind_mats = _independent_fk(REST_OFFSETS, PARENT_INDICES, np.zeros((joint_count, 3)))
    bind_inv = [np.linalg.inv(matrix) for matrix in bind_mats]
    reference = np.zeros((frame_count, rest_vertices.shape[0], 3), dtype=np.float64)
    for frame in range(frame_count):
        anim_mats = _independent_fk(REST_OFFSETS, PARENT_INDICES, rotvecs_per_frame[frame])
        for vertex_id, point in enumerate(rest_vertices):
            accumulated = np.zeros(3, dtype=np.float64)
            for bone in range(joint_count):
                weight = dense_weights[vertex_id, bone]
                if weight == 0.0:
                    continue
                posed = homogeneous_transform(anim_mats[bone] @ bind_inv[bone], point[None, :])[0]
                accumulated += weight * posed
            reference[frame, vertex_id] = accumulated
    return reference


# ---------------------------------------------------------------------------
# File writers
# ---------------------------------------------------------------------------

def _write_json(path: Path, payload: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="\n") as handle:
        json.dump(payload, handle, ensure_ascii=False, indent=2, sort_keys=False)
        handle.write("\n")


def _write_csv(path: Path, header: list[str], rows: list[list[Any]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle, lineterminator="\n")
        writer.writerow(header)
        writer.writerows(rows)


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 16), b""):
            digest.update(chunk)
    return digest.hexdigest()


def marker_positions_from_truth(marker_map: list[dict[str, Any]],
                                truth_angles: np.ndarray) -> np.ndarray:
    """Clean marker world positions ``(F, M, 3)`` via FK + marker offsets."""
    frame_count = truth_angles.shape[0]
    world_mats = np.stack([
        fk_world_matrices(REST_OFFSETS, PARENT_INDICES,
                          np.stack([rotvec_to_matrix(truth_angles[f, j])
                                    for j in range(len(CANONICAL_JOINTS))]))
        for f in range(frame_count)
    ])  # (F, J, 4, 4)
    positions = np.zeros((frame_count, len(marker_map), 3), dtype=np.float64)
    for marker in marker_map:
        joint = marker["joint_index"]
        offset = np.asarray(marker["local_offset_m"], dtype=np.float64)
        for frame in range(frame_count):
            positions[frame, marker["marker_index"]] = homogeneous_transform(
                world_mats[frame, joint], offset[None, :])[0]
    return positions


def _build_marker_csv_rows(spec: SegmentSpec, marker_map: list[dict[str, Any]],
                           clean: np.ndarray, rng: np.random.Generator | None,
                           *, noisy: bool, apply_missing: bool = True) -> tuple[list[list[Any]], np.ndarray]:
    """Build long-format marker rows and the observed mask ``(F, M)``.

    ``apply_missing=False`` is used for the noiseless complete reference track:
    it must contain every marker at every frame with ``observed=1``.
    """
    frame_count = spec.frame_count
    marker_count = len(marker_map)
    observed = np.ones((frame_count, marker_count), dtype=bool)
    positions = clean.copy()

    if noisy:
        assert rng is not None
        noise = rng.normal(0.0, spec.noise_sigma_m, size=(frame_count, marker_count, 3))
        positions = positions + noise
        left_arm_marker_indices = [
            marker["marker_index"] for marker in marker_map
            if marker["joint"] in {"shoulder_L", "elbow_L", "wrist_L", "hand_L"}
        ]
        if spec.burst is not None:
            start, end, sigma_burst = spec.burst
            burst_noise = rng.normal(0.0, sigma_burst,
                                      size=(end - start + 1, len(left_arm_marker_indices), 3))
            for local_index, marker_index in enumerate(left_arm_marker_indices):
                positions[start:end + 1, marker_index] += burst_noise[:, local_index, :]
        for frame, marker_id, offset in spec.outliers:
            marker_index = next(m["marker_index"] for m in marker_map if m["marker_id"] == marker_id)
            positions[frame, marker_index] += np.asarray(offset, dtype=np.float64)

    if apply_missing:
        for start, end in spec.gap_runs:
            gap_marker_indices = [
                marker["marker_index"] for marker in marker_map
                if marker["joint"] in {"shoulder_L", "elbow_L", "wrist_L", "hand_L"}
            ]
            observed[start:end + 1][:, gap_marker_indices] = False

    rows: list[list[Any]] = []
    for frame in range(frame_count):
        time_s = frame / DEFAULT_FPS
        for marker in marker_map:
            marker_index = marker["marker_index"]
            if observed[frame, marker_index]:
                x, y, z = positions[frame, marker_index]
                rows.append([frame, f"{time_s:.6f}", marker["marker_id"],
                             f"{x:.6f}", f"{y:.6f}", f"{z:.6f}", 1])
            else:
                rows.append([frame, f"{time_s:.6f}", marker["marker_id"],
                             "0.000000", "0.000000", "0.000000", 0])
    return rows, observed


def generate_dataset(root: str | Path, seed: int = DEFAULT_SEED,
                     *, clean_corrections: bool = True) -> dict[str, Any]:
    """Generate the full deterministic sample dataset into ``root``."""
    root = Path(root)
    if root.exists() and any(root.iterdir()):
        # Regeneration must be idempotent: remove only generated tree contents.
        shutil.rmtree(root)
    root.mkdir(parents=True, exist_ok=True)

    marker_map = build_marker_map()
    mesh = build_arm_mesh()
    weights = build_correct_weights(mesh.vertices)
    defect_seed = apply_seeded_weight_defects(weights, mesh)
    topology = build_topology(mesh.vertices, mesh.faces)

    scene = {
        "schema": "rigcheck.scene/v1",
        "schema_version": SCHEMA_VERSION,
        "seed": seed,
        "coordinate_system": "right_handed_y_up",
        "units": {"position": "m", "angle": "rad", "time": "s"},
        "fps": DEFAULT_FPS,
        "dt_seconds": 1.0 / DEFAULT_FPS,
        "pipeline": PIPELINE_CONFIG,
        "description": "Deterministic synthetic rig for marker IK / skinning diagnosis.",
    }
    _write_json(root / "scene.json", scene)
    _write_json(root / "camera.json", CAMERA_CONFIG)

    skeleton_payload = {
        "schema": "rigcheck.skeleton/v1",
        "coordinate_system": scene["coordinate_system"],
        "units": scene["units"],
        "joints": [
            {
                "index": index,
                "id": joint_id,
                "aliases": JOINT_ALIASES[joint_id],
                "parent": (CANONICAL_JOINTS[int(PARENT_INDICES[index])]
                           if PARENT_INDICES[index] >= 0 else None),
                "rest_offset_m": [float(v) for v in REST_OFFSETS[index]],
                "limits_rad": {
                    "x": JOINT_LIMITS[joint_id][0],
                    "y": JOINT_LIMITS[joint_id][1],
                    "z": JOINT_LIMITS[joint_id][2],
                },
                "tracked": True,
            }
            for index, joint_id in enumerate(CANONICAL_JOINTS)
        ],
    }
    _write_json(root / "skeleton.json", skeleton_payload)
    _write_json(root / "markers" / "marker_map.json",
                {"schema": "rigcheck.marker_map/v1", "markers": marker_map})

    _write_csv(root / "mesh" / "mesh_vertices.csv",
               ["vertex_id", "x_m", "y_m", "z_m"],
               [[vid, f"{v[0]:.9f}", f"{v[1]:.9f}", f"{v[2]:.9f}"]
                for vid, v in enumerate(mesh.vertices)])
    _write_csv(root / "mesh" / "faces.csv",
               ["face_id", "a", "b", "c"],
               [[fid, int(face[0]), int(face[1]), int(face[2])]
                for fid, face in enumerate(mesh.faces)])
    _write_csv(root / "mesh" / "edges.csv",
               ["edge_id", "a", "b", "rest_length_m"],
               [[eid, int(edge[0]), int(edge[1]), f"{length:.9f}"]
                for eid, (edge, length) in enumerate(zip(topology.edges, topology.edge_rest_length))])
    weight_rows: list[list[Any]] = []
    for vertex_id in range(weights.shape[0]):
        for bone_index, weight in enumerate(weights[vertex_id]):
            if weight > 0.0:
                weight_rows.append([vertex_id, CANONICAL_JOINTS[bone_index], f"{weight:.12f}"])
    _write_csv(root / "mesh" / "weights.csv",
               ["vertex_id", "bone_id", "weight"], weight_rows)

    segment_registry: list[dict[str, Any]] = []
    expected_defects: list[dict[str, Any]] = []
    for spec in SEGMENT_SPECS:
        truth_angles = motion_truth(spec.motion, spec.frame_count)
        truth_rows: list[list[Any]] = []
        for frame in range(spec.frame_count):
            for joint_index, joint_id in enumerate(CANONICAL_JOINTS):
                rx, ry, rz = truth_angles[frame, joint_index]
                truth_rows.append([
                    frame, f"{frame / DEFAULT_FPS:.6f}", joint_index, joint_id,
                    f"{rx:.9f}", f"{ry:.9f}", f"{rz:.9f}",
                ])
        _write_csv(root / "truth" / f"joint_angles_{spec.segment_id}.csv",
                   ["frame", "time_s", "joint_index", "joint_id", "rx", "ry", "rz"],
                   truth_rows)

        clean_positions = marker_positions_from_truth(marker_map, truth_angles)
        clean_rows, _ = _build_marker_csv_rows(
            spec, marker_map, clean_positions,
            None, noisy=False, apply_missing=False)
        _write_csv(root / "truth" / f"marker_clean_{spec.segment_id}.csv",
                   ["frame", "time_s", "marker_id", "x_m", "y_m", "z_m", "observed"],
                   clean_rows)

        noisy_rng = np.random.default_rng(seed + spec.seed_stream + 700000)
        noisy_rows, _ = _build_marker_csv_rows(
            spec, marker_map, clean_positions, noisy_rng, noisy=True)
        marker_rel = f"markers/{spec.segment_id}.csv"
        _write_csv(root / marker_rel,
                   ["frame", "time_s", "marker_id", "x_m", "y_m", "z_m", "observed"],
                   noisy_rows)

        reference = analytic_reference_vertices(mesh.vertices, weights, truth_angles)
        np.save(root / "truth" / f"reference_vertices_{spec.segment_id}.npy", reference)

        segment_registry.append({
            "segment_id": spec.segment_id,
            "title": spec.title,
            "scenario": spec.scenario,
            "frame_count": spec.frame_count,
            "fps": DEFAULT_FPS,
            "marker_file": marker_rel,
            "truth_angles_file": f"truth/joint_angles_{spec.segment_id}.csv",
            "clean_markers_file": f"truth/marker_clean_{spec.segment_id}.csv",
            "reference_vertices_file": f"truth/reference_vertices_{spec.segment_id}.npy",
            "has_weight_seeds": spec.weight_seeds,
        })

        if spec.weight_seeds:
            expected_defects.append({
                "segment_id": spec.segment_id,
                "type": "stretch",
                "seed": "wrong_binding_spike_vertices_to_shoulder_L",
                "vertex_ids": defect_seed["spike_vertex_ids"],
                "edge_ids": defect_seed["spike_edge_ids"],
                "primary_joint": defect_seed["spike_target_joint"],
                "frame_window": list(spec.peak_window),
                "min_ratio": 3.0,
            })
            expected_defects.append({
                "segment_id": spec.segment_id,
                "type": "penetration",
                "seed": "wrong_binding_shoulder_ring_to_wrist_L",
                "vertex_ids": defect_seed["penetration_vertex_ids"],
                "face_ids": [],
                "edge_ids": defect_seed["penetration_edges"],
                "primary_joint": defect_seed["penetration_target_joint"],
                "frame_window": list(spec.peak_window),
                "min_depth_m": PIPELINE_CONFIG["penetration_depth_m"],
            })

    _write_json(root / "segments.json", {"schema": "rigcheck.segments/v1",
                                         "segments": segment_registry})
    _write_json(root / "expected_defects.json",
                {"schema": "rigcheck.expected_defects/v1", "seed": seed,
                 "note": "Seeded anomaly manifest for independent hit checking.",
                 "defects": expected_defects})

    if clean_corrections:
        correction_dir = root / "markers" / "corrected"
        correction_dir.mkdir(parents=True, exist_ok=True)
        for spec in SEGMENT_SPECS:
            source = root / "truth" / f"marker_clean_{spec.segment_id}.csv"
            shutil.copyfile(source, correction_dir / f"{spec.segment_id}.csv")

    files = sorted(path.relative_to(root).as_posix() for path in root.rglob("*") if path.is_file())
    manifest = {
        "schema": "rigcheck.generation_manifest/v1",
        "seed": seed,
        "generator_version": SCHEMA_VERSION,
        "file_count": len(files),
        "files": [{"path": rel, "sha256": _sha256_file(root / rel)} for rel in files],
        "segments": [item["segment_id"] for item in segment_registry],
        "mesh": {"vertices": int(mesh.vertices.shape[0]),
                 "faces": int(mesh.faces.shape[0]),
                 "edges": int(topology.edges.shape[0])},
        "marker_count": len(marker_map),
        "joint_count": len(CANONICAL_JOINTS),
    }
    _write_json(root / "generation_manifest.json", manifest)
    return manifest


def write_corrected_markers(data_dir: str | Path, segment_id: str,
                            out_path: str | Path | None = None) -> Path:
    """Materialize a clean re-captured marker file for one segment.

    In the synthetic workflow the ``truth/marker_clean_<segment>.csv`` track is
    the simulated re-capture; this copies it to a standalone correction file
    that the incremental recompute command consumes.
    """
    data_dir = Path(data_dir)
    registry = json.loads((data_dir / "segments.json").read_text(encoding="utf-8"))
    segment = next((item for item in registry["segments"]
                    if item["segment_id"] == segment_id), None)
    if segment is None:
        from .errors import SegmentNotFoundError

        raise SegmentNotFoundError(
            f"Segment {segment_id!r} not found in {data_dir / 'segments.json'}.",
            details={"segment_id": segment_id},
        )
    source = data_dir / segment["clean_markers_file"]
    if out_path is None:
        out_path = data_dir / "markers" / "corrected" / f"{segment_id}.csv"
    out_path = Path(out_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(source, out_path)
    return out_path
