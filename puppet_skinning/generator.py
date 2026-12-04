"""Deterministic puppet sample generator with analytic rigid-rotation cases."""

from __future__ import annotations

import hashlib
import json
import math
from typing import Sequence

import numpy as np

from .constants import DEFAULT_FRAME_COUNT, DEFAULT_SEED, DEFAULT_TWIST_MAX_DEG, GENERATOR_VERSION
from .hierarchy import build_skinning_palette, compute_inverse_bind_matrices
from .mathutil import (
    IDENTITY_QUAT,
    quat_from_axis_angle,
    safe_normalize,
)
from .model import Bone, FramePose, PuppetSample, Ring, RigidCase
from .skinning import linear_blend_skin
from .weights import normalize_weight_table


def _smoothstep(x: float) -> float:
    t = min(1.0, max(0.0, x))
    return t * t * (3.0 - 2.0 * t)


def _rot_x(angle_deg: float) -> np.ndarray:
    a = math.radians(angle_deg)
    c, s = math.cos(a), math.sin(a)
    return np.array([[1.0, 0.0, 0.0], [0.0, c, -s], [0.0, s, c]], dtype=float)


def _rot_y(angle_deg: float) -> np.ndarray:
    a = math.radians(angle_deg)
    c, s = math.cos(a), math.sin(a)
    return np.array([[c, 0.0, s], [0.0, 1.0, 0.0], [-s, 0.0, c]], dtype=float)


def _rot_z(angle_deg: float) -> np.ndarray:
    a = math.radians(angle_deg)
    c, s = math.cos(a), math.sin(a)
    return np.array([[c, -s, 0.0], [s, c, 0.0], [0.0, 0.0, 1.0]], dtype=float)


def _axis_angle_matrix(axis: np.ndarray, angle_deg: float) -> np.ndarray:
    axis = np.asarray(axis, dtype=float).reshape(3)
    axis = axis / float(np.linalg.norm(axis))
    a = math.radians(angle_deg)
    k = np.array(
        [
            [0.0, -axis[2], axis[1]],
            [axis[2], 0.0, -axis[0]],
            [-axis[1], axis[0], 0.0],
        ],
        dtype=float,
    )
    return np.eye(3) + math.sin(a) * k + (1.0 - math.cos(a)) * (k @ k)


def _homogeneous(rotation: np.ndarray, translation: np.ndarray) -> np.ndarray:
    m = np.eye(4, dtype=float)
    m[:3, :3] = np.asarray(rotation, dtype=float)
    m[:3, 3] = np.asarray(translation, dtype=float).reshape(3)
    return m


def _points(m: np.ndarray, p: np.ndarray) -> np.ndarray:
    p = np.asarray(p, dtype=float)
    return p @ m[:3, :3].T + m[:3, 3]


def _normals(r: np.ndarray, n: np.ndarray) -> np.ndarray:
    n = np.asarray(n, dtype=float)
    out = n @ r.T
    return np.stack([safe_normalize(v, fallback=n[i]) for i, v in enumerate(out)], axis=0)


def _sample_id(seed: int, params: dict[str, object]) -> str:
    payload = {
        "generator_version": GENERATOR_VERSION,
        "seed": int(seed),
        "params": params,
    }
    data = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(data).hexdigest()[:24]


def _make_bones() -> dict[str, Bone]:
    identity = IDENTITY_QUAT.copy()
    return {
        "shoulder": Bone(
            name="shoulder",
            parent=None,
            bind_local_translation=np.array([-1.0, 0.0, 0.0]),
            bind_local_rotation=identity,
            length=1.0,
            label="root at shoulder",
        ),
        "upper_arm": Bone(
            name="upper_arm",
            parent="shoulder",
            bind_local_translation=np.array([0.0, 0.0, 0.0]),
            bind_local_rotation=identity.copy(),
            length=1.0,
            label="upper-arm segment",
        ),
        "forearm": Bone(
            name="forearm",
            parent="upper_arm",
            bind_local_translation=np.array([1.0, 0.0, 0.0]),
            bind_local_rotation=identity.copy(),
            length=1.0,
            label="forearm segment; origin at elbow",
        ),
    }


def _frame_angles(frame_count: int, twist_max_deg: float) -> list[float]:
    if frame_count <= 1:
        return [0.0]
    if frame_count == DEFAULT_FRAME_COUNT:
        base = [0.0, 15.0, 30.0, 45.0, 60.0, 90.0, 120.0, 150.0, 180.0]
        if abs(twist_max_deg - 180.0) <= 1e-9:
            return base
    return [float(x) for x in np.linspace(0.0, float(twist_max_deg), frame_count)]


def _make_frames(
    angles: Sequence[float],
    twist_axis: np.ndarray,
) -> tuple[list[FramePose], int]:
    frames: list[FramePose] = []
    offset_frame = -1
    for i, angle in enumerate(angles):
        rotations = {
            "shoulder": IDENTITY_QUAT.copy(),
            "upper_arm": IDENTITY_QUAT.copy(),
            "forearm": quat_from_axis_angle(twist_axis, math.radians(float(angle))),
        }
        # Pose translations are absolute local translations.  The generator
        # starts from each bone's bind local translation so frame 0 is an
        # exact bind-pose restatement.
        translations = {
            "shoulder": np.array([-1.0, 0.0, 0.0], dtype=float),
            "upper_arm": np.zeros(3, dtype=float),
            "forearm": np.array([1.0, 0.0, 0.0], dtype=float),
        }
        label = f"twist_{float(angle):.1f}deg"
        if abs(float(angle) - 120.0) < 1e-9:
            # A small joint offset exercises the bind-bounding-box check while
            # leaving the twist-collapse demonstration intact.
            translations["forearm"] = np.array([1.06, 0.04, 0.0], dtype=float)
            label += "_with_offset"
            offset_frame = i
        frames.append(
            FramePose(
                index=i,
                rotations=rotations,
                translations=translations,
                label=label,
                twist_angle_deg=float(angle),
            )
        )
    return frames, offset_frame


def _rigid_cases() -> list[RigidCase]:
    cases: list[RigidCase] = []

    # 1) Single-bone rigid rotation: closed-form Z rotation + translation.
    vertices = np.array(
        [[0.1, 0.2, 0.3], [-0.4, 0.5, 0.6], [0.7, -0.2, 0.1], [0.0, 0.0, 0.0]],
        dtype=float,
    )
    normals = np.array(
        [[1.0, 0.0, 0.0], [0.0, 1.0, 0.0], [0.0, 0.0, 1.0], [0.6, 0.8, 0.0]],
        dtype=float,
    )
    rz90 = _rot_z(90.0)
    t1 = np.array([0.2, -0.1, 0.3])
    bones1 = {
        "root": Bone("root", None, np.zeros(3), IDENTITY_QUAT.copy(), 1.0, "single rigid bone")
    }
    inverse1 = {"root": np.eye(4, dtype=float)}
    pose1 = FramePose(0, {"root": quat_from_axis_angle(np.array([0.0, 0.0, 1.0]), math.pi / 2)}, {"root": t1})
    cases.append(
        RigidCase(
            name="single_bone_z90_translation",
            description="R_z(90) applied to a single bone followed by a known translation.",
            bones=bones1,
            vertices=vertices,
            normals=normals,
            weights=[[("root", 1.0)] for _ in range(vertices.shape[0])],
            inverse_bind=inverse1,
            pose=pose1,
            expected_positions=_points(_homogeneous(rz90, t1), vertices),
            expected_normals=_normals(rz90, normals),
        )
    )

    # 2) Two rigid transforms blended 25/75; expected LBS is exact.
    ry45 = _rot_y(45.0)
    t2 = np.array([0.1, 0.0, 0.0])
    bones2 = {
        "a": Bone("a", None, np.zeros(3), IDENTITY_QUAT.copy()),
        "b": Bone("b", None, np.zeros(3), IDENTITY_QUAT.copy()),
    }
    inverse2 = {name: np.eye(4, dtype=float) for name in bones2}
    pose2 = FramePose(
        0,
        {
            "a": quat_from_axis_angle(np.array([0.0, 0.0, 1.0]), math.pi / 2),
            "b": quat_from_axis_angle(np.array([0.0, 1.0, 0.0]), math.radians(45.0)),
        },
        {"a": np.zeros(3), "b": t2},
    )
    expected2 = 0.25 * _points(_homogeneous(rz90, np.zeros(3)), vertices) + 0.75 * _points(
        _homogeneous(ry45, t2), vertices
    )
    blended_normals = 0.25 * (normals @ rz90.T) + 0.75 * (normals @ ry45.T)
    expected_n2 = np.stack(
        [safe_normalize(v, fallback=normals[i]) for i, v in enumerate(blended_normals)], axis=0
    )
    cases.append(
        RigidCase(
            name="two_bone_analytic_blend_25_75",
            description="Analytic weighted average of two rigid transforms, weights 0.25 and 0.75.",
            bones=bones2,
            vertices=vertices,
            normals=normals,
            weights=[[("a", 0.25), ("b", 0.75)] for _ in range(vertices.shape[0])],
            inverse_bind=inverse2,
            pose=pose2,
            expected_positions=expected2,
            expected_normals=expected_n2,
        )
    )

    # 3) Parent/child composition: expected world is computed explicitly.
    rz30 = _rot_z(30.0)
    ry60 = _rot_y(60.0)
    root_t = np.array([0.1, 0.2, 0.0])
    child_t = np.array([0.7, 0.0, 0.0])
    bind_child = np.array([0.5, 0.0, 0.0])
    world_child = (
        _homogeneous(rz30, root_t)
        @ _homogeneous(np.eye(3), child_t)
        @ _homogeneous(ry60, np.zeros(3))
    )
    inv_bind_child = _homogeneous(np.eye(3), -bind_child)
    bones3 = {
        "root": Bone("root", None, np.zeros(3), IDENTITY_QUAT.copy()),
        "child": Bone("child", "root", bind_child, IDENTITY_QUAT.copy()),
    }
    inverse3 = {"root": np.eye(4, dtype=float), "child": inv_bind_child}
    pose3 = FramePose(
        0,
        {
            "root": quat_from_axis_angle(np.array([0.0, 0.0, 1.0]), math.radians(30.0)),
            "child": quat_from_axis_angle(np.array([0.0, 1.0, 0.0]), math.radians(60.0)),
        },
        {"root": root_t, "child": child_t},
    )
    cases.append(
        RigidCase(
            name="parent_child_explicit_world_composition",
            description="Parent translation/rotation composed with child translation/rotation and inverse bind.",
            bones=bones3,
            vertices=vertices,
            normals=normals,
            weights=[[("child", 1.0)] for _ in range(vertices.shape[0])],
            inverse_bind=inverse3,
            pose=pose3,
            expected_positions=_points(world_child @ inv_bind_child, vertices),
            expected_normals=_normals(rz30 @ ry60, normals),
        )
    )

    # 4) Arbitrary-axis rigid rotation, explicit Rodrigues formula.
    axis = np.array([1.0, 2.0, 3.0])
    r_axis = _axis_angle_matrix(axis, 73.0)
    t4 = np.array([-0.2, 0.4, 0.1])
    bones4 = {"root": Bone("root", None, np.zeros(3), IDENTITY_QUAT.copy())}
    inverse4 = {"root": np.eye(4, dtype=float)}
    pose4 = FramePose(
        0,
        {"root": quat_from_axis_angle(axis, math.radians(73.0))},
        {"root": t4},
    )
    cases.append(
        RigidCase(
            name="single_bone_arbitrary_axis_rodrigues",
            description="Rigid rotation about axis (1,2,3) by 73 degrees using Rodrigues formula.",
            bones=bones4,
            vertices=vertices,
            normals=normals,
            weights=[[("root", 1.0)] for _ in range(vertices.shape[0])],
            inverse_bind=inverse4,
            pose=pose4,
            expected_positions=_points(_homogeneous(r_axis, t4), vertices),
            expected_normals=_normals(r_axis, normals),
        )
    )
    return cases


def verify_rigid_cases(cases: Sequence[RigidCase]) -> list[dict[str, object]]:
    reports: list[dict[str, object]] = []
    for case in cases:
        valid = set(case.bones)
        normalized = normalize_weight_table(case.weights, valid)
        palette = build_skinning_palette(case.bones, case.pose, case.inverse_bind)
        if not palette.ok:
            reports.append(
                {
                    "name": case.name,
                    "ok": False,
                    "error": palette.code,
                    "message": palette.message,
                }
            )
            continue
        result = linear_blend_skin(case.vertices, case.normals, normalized, palette)
        position_error = float(np.max(np.abs(result.positions - case.expected_positions)))
        normal_error = float(np.max(np.abs(result.normals - case.expected_normals)))
        ok = position_error <= case.tolerance and normal_error <= case.tolerance
        reports.append(
            {
                "name": case.name,
                "description": case.description,
                "ok": bool(ok),
                "max_position_error": position_error,
                "max_normal_error": normal_error,
                "tolerance": float(case.tolerance),
                "vertex_count": int(case.vertices.shape[0]),
            }
        )
    return reports


def make_sample(
    seed: int = DEFAULT_SEED,
    twist_max_deg: float = DEFAULT_TWIST_MAX_DEG,
    frame_count: int = DEFAULT_FRAME_COUNT,
    ring_vertices: int = 16,
) -> PuppetSample:
    seed = int(seed)
    twist_max_deg = float(twist_max_deg)
    frame_count = int(frame_count)
    ring_vertices = int(ring_vertices)
    if frame_count < 1:
        raise ValueError("frame_count must be >= 1")
    if ring_vertices < 3:
        raise ValueError("ring_vertices must be >= 3")

    rng = np.random.default_rng(seed)
    radius = 0.12 * (1.0 + float(rng.uniform(-0.03, 0.03)))
    # Align with world axes so the discrete bind AABB contains the exact
    # circle extrema; otherwise a legal rigid twist can look like a bbox
    # escape only because of polygon sampling phase.
    phase = 0.0
    ring_x = np.array(
        [-1.0, -0.8, -0.6, -0.4, -0.25, -0.12, 0.0, 0.12, 0.25, 0.4, 0.6, 0.8, 1.0],
        dtype=float,
    )
    jitter = np.zeros_like(ring_x)
    jitter[1:-1] = rng.uniform(-0.003, 0.003, size=ring_x.size - 2)
    jitter[6] = 0.0
    ring_x = ring_x + jitter

    bone_weights_hi = 1.45 + float(rng.uniform(0.0, 0.30))
    bone_weights_lo = 0.60 + float(rng.uniform(0.0, 0.20))
    negative_weight = -(0.15 + float(rng.uniform(0.0, 0.15)))
    ghost_elbow_weight = 0.35 + float(rng.uniform(0.0, 0.08))

    twist_axis = np.array([1.0, 0.0, 0.0], dtype=float)
    bones = _make_bones()
    inverse_bind = compute_inverse_bind_matrices(bones)

    vertex_positions: list[list[float]] = []
    bind_normals: list[list[float]] = []
    weights: list[list[tuple[str, float]]] = []
    rings: list[Ring] = []
    segment_indices: dict[str, list[int]] = {
        "upper_arm": [],
        "forearm": [],
        "elbow_blend": [],
    }

    for ring_index, x in enumerate(ring_x):
        ring_vertex_indices: list[int] = []
        for k in range(ring_vertices):
            theta = phase + 2.0 * math.pi * k / ring_vertices
            pos = [float(x), float(radius * math.cos(theta)), float(radius * math.sin(theta))]
            normal = [0.0, float(math.cos(theta)), float(math.sin(theta))]
            vertex_positions.append(pos)
            bind_normals.append(normal)
            s = _smoothstep((float(x) + 0.25) / 0.5)
            weights.append([("upper_arm", 1.0 - s), ("forearm", s)])
            ring_vertex_indices.append(len(vertex_positions) - 1)
        segment = "elbow_blend" if abs(float(x)) <= 0.25 else ("upper_arm" if x < 0.0 else "forearm")
        segment_indices[segment].extend(ring_vertex_indices)
        rings.append(
            Ring(
                index=ring_index,
                axis_position=float(x),
                vertex_indices=ring_vertex_indices,
                segment=segment,
                center=np.array([float(x), 0.0, 0.0]),
            )
        )

    def ring_vertex(ring_index: int, k: int) -> int:
        return int(rings[ring_index].vertex_indices[k % ring_vertices])

    # Intentional teaching-demo anomalies.  They are reported individually and
    # the repair policy is applied by normalize_weight_table.
    anomaly_specs = [
        (1, 2, [("upper_arm", float(bone_weights_hi))], "raw_sum_not_one"),
        (11, 4, [("upper_arm", 0.15), ("forearm", float(bone_weights_lo - 0.15))], "raw_sum_not_one"),
        (10, 3, [("forearm", 1.30)], "raw_sum_not_one"),
        (10, 9, [("upper_arm", 0.24), ("forearm", 0.36), ("ghost_elbow", float(ghost_elbow_weight))], "missing_joint_with_fallback"),
        (11, 7, [("upper_arm", float(negative_weight)), ("forearm", 1.0)], "negative_weight"),
        (11, 10, [], "all_zero_weights"),
        (3, 13, [("ghost_other", 1.0)], "missing_joint_without_fallback"),
    ]
    anomaly_records: list[dict[str, object]] = []
    for ring_index, k, override, note in anomaly_specs:
        vertex = ring_vertex(ring_index, k)
        weights[vertex] = list(override)
        anomaly_records.append(
            {
                "vertex": vertex,
                "ring_index": ring_index,
                "ring_vertex": k,
                "note": note,
                "weights": [[bone, float(w)] for bone, w in override],
            }
        )

    # Closed tube caps.  The cap centers use the first/last ring axis values.
    start_center = len(vertex_positions)
    vertex_positions.append([float(ring_x[0]), 0.0, 0.0])
    bind_normals.append([-1.0, 0.0, 0.0])
    weights.append([("upper_arm", 1.0)])
    segment_indices["upper_arm"].append(start_center)
    end_center = len(vertex_positions)
    vertex_positions.append([float(ring_x[-1]), 0.0, 0.0])
    bind_normals.append([1.0, 0.0, 0.0])
    weights.append([("forearm", 1.0)])
    segment_indices["forearm"].append(end_center)

    triangles: list[list[int]] = []
    face_segments: list[str] = []
    for r in range(len(rings) - 1):
        for k in range(ring_vertices):
            a = ring_vertex(r, k)
            b = ring_vertex(r, k + 1)
            c = ring_vertex(r + 1, k)
            d = ring_vertex(r + 1, k + 1)
            triangles.append([a, b, c])
            triangles.append([b, d, c])
            cx = (vertex_positions[a][0] + vertex_positions[b][0] + vertex_positions[c][0]) / 3.0
            region = "upper_arm" if cx < -0.25 else ("forearm" if cx > 0.25 else "elbow_blend")
            face_segments.extend([region, region])

    for k in range(ring_vertices):
        b = ring_vertex(0, k + 1)
        a = ring_vertex(0, k)
        triangles.append([start_center, b, a])
        face_segments.append("upper_arm")
    for k in range(ring_vertices):
        a = ring_vertex(len(rings) - 1, k)
        b = ring_vertex(len(rings) - 1, k + 1)
        triangles.append([end_center, a, b])
        face_segments.append("forearm")

    frames, offset_frame = _make_frames(
        _frame_angles(frame_count, twist_max_deg),
        twist_axis,
    )

    removed_joints = {
        "ghost_elbow": {
            "fallback": "forearm",
            "reason": "joint removed from hierarchy",
        },
        "ghost_hand": {
            "fallback": None,
            "reason": "joint removed from hierarchy; no fallback target",
        },
        "ghost_other": {
            "fallback": None,
            "reason": "joint removed from hierarchy; no fallback target",
        },
    }

    params = {
        "twist_max_deg": float(twist_max_deg),
        "frame_count": int(frame_count),
        "ring_vertices": int(ring_vertices),
        "radius": float(radius),
        "phase": float(phase),
        "ring_x": [float(x) for x in ring_x],
    }
    sample_id = _sample_id(seed, params)

    joint_pairs: list[tuple[str, str]] = []
    for name, bone in bones.items():
        if bone.parent is not None:
            joint_pairs.append((bone.parent, name))

    metadata = {
        "generator_version": GENERATOR_VERSION,
        "radius": float(radius),
        "phase": float(phase),
        "ring_x": [float(x) for x in ring_x],
        "ring_vertices": int(ring_vertices),
        "blend_half_width": 0.25,
        "omitted_zero_weight_entries": True,
        "anomalies": anomaly_records,
        "diagnostic_offset_frame": int(offset_frame),
        "frame_angles_deg": [float(f.twist_angle_deg) for f in frames],
        "triangle_count": len(triangles),
        "cap_vertices": {"start": start_center, "end": end_center},
        "twist_axis": [float(x) for x in twist_axis],
        "sample_source": "built-in deterministic generator",
    }

    return PuppetSample(
        sample_id=sample_id,
        source_sample_id=sample_id,
        seed=seed,
        generator_version=GENERATOR_VERSION,
        vertices=np.asarray(vertex_positions, dtype=float),
        triangles=np.asarray(triangles, dtype=np.int64),
        bind_normals=np.asarray(bind_normals, dtype=float),
        weights=weights,
        bones=bones,
        inverse_bind=inverse_bind,
        frames=frames,
        rings=rings,
        segments=segment_indices,
        face_segments=face_segments,
        joint_pairs=joint_pairs,
        twist_pair=("upper_arm", "forearm"),
        twist_axis=twist_axis,
        removed_joints=removed_joints,
        rigid_cases=_rigid_cases(),
        metadata=metadata,
    )

