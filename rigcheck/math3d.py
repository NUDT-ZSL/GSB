"""Small deterministic 3D math toolkit built on NumPy.

Conventions (see :mod:`rigcheck.naming`): right-handed, Y-up, metres, radians.
A joint rotation is stored as a rotation vector ``rv = axis * angle`` in the
joint's *local* frame.  A joint transform is ``W_j = W_parent @ T(t_j) @ R(q_j)``
with the root parent being the identity.
"""

from __future__ import annotations

import numpy as np


def rotation_x(angle: float) -> np.ndarray:
    c, s = np.cos(angle), np.sin(angle)
    return np.array([[1.0, 0.0, 0.0], [0.0, c, -s], [0.0, s, c]], dtype=np.float64)


def rotation_y(angle: float) -> np.ndarray:
    c, s = np.cos(angle), np.sin(angle)
    return np.array([[c, 0.0, s], [0.0, 1.0, 0.0], [-s, 0.0, c]], dtype=np.float64)


def rotation_z(angle: float) -> np.ndarray:
    c, s = np.cos(angle), np.sin(angle)
    return np.array([[c, -s, 0.0], [s, c, 0.0], [0.0, 0.0, 1.0]], dtype=np.float64)


def rotation_from_euler_xyz(angles_xyz: np.ndarray) -> np.ndarray:
    """Euler XYZ intrinsic-ish composition ``Rz @ Ry @ Rx``?

    The generator authoring uses explicit axis rotations, so this helper is only
    used for optional Euler reporting.  We compose ``R = Rz(z) @ Ry(y) @ Rx(x)``
    which applies X first to a column vector.
    """
    ax, ay, az = np.asarray(angles_xyz, dtype=np.float64)
    return rotation_z(az) @ rotation_y(ay) @ rotation_x(ax)


def rotvec_to_matrix(rotvec: np.ndarray) -> np.ndarray:
    rv = np.asarray(rotvec, dtype=np.float64).reshape(3)
    theta = float(np.linalg.norm(rv))
    if theta < 1e-12:
        return np.eye(3, dtype=np.float64)
    return axis_angle_to_matrix(rv / theta, theta)


def axis_angle_to_matrix(axis: np.ndarray, theta: float) -> np.ndarray:
    x, y, z = np.asarray(axis, dtype=np.float64).reshape(3)
    c, s = np.cos(theta), np.sin(theta)
    one_minus_c = 1.0 - c
    return np.array([
        [c + x * x * one_minus_c, x * y * one_minus_c - z * s, x * z * one_minus_c + y * s],
        [y * x * one_minus_c + z * s, c + y * y * one_minus_c, y * z * one_minus_c - x * s],
        [z * x * one_minus_c - y * s, z * y * one_minus_c + x * s, c + z * z * one_minus_c],
    ], dtype=np.float64)


def matrix_to_rotvec(matrix: np.ndarray) -> np.ndarray:
    r = np.asarray(matrix, dtype=np.float64).reshape(3, 3)
    cos_theta = np.clip((np.trace(r) - 1.0) * 0.5, -1.0, 1.0)
    theta = float(np.arccos(cos_theta))
    if theta < 1e-10:
        return np.array([
            0.5 * (r[2, 1] - r[1, 2]),
            0.5 * (r[0, 2] - r[2, 0]),
            0.5 * (r[1, 0] - r[0, 1]),
        ], dtype=np.float64)
    if abs(theta - np.pi) < 1e-8:
        # Stable 180-degree axis extraction from the symmetric part.
        symmetric = (r + r.T) * 0.5
        diagonal = np.diag(symmetric)
        axis = np.sqrt(np.maximum(diagonal + 1.0, 0.0)) / np.sqrt(2.0)
        if r[2, 1] < r[1, 2]:
            axis[0] *= -1.0
        if r[0, 2] < r[2, 0]:
            axis[1] *= -1.0
        if r[1, 0] < r[0, 1]:
            axis[2] *= -1.0
        norm = np.linalg.norm(axis)
        return (axis / max(norm, 1e-12)) * theta
    axis = np.array([
        r[2, 1] - r[1, 2],
        r[0, 2] - r[2, 0],
        r[1, 0] - r[0, 1],
    ], dtype=np.float64) / (2.0 * np.sin(theta))
    return axis * theta


def rotation_angle_between(rot_a: np.ndarray, rot_b: np.ndarray) -> float:
    """Geodesic angle (radians) of ``rot_a @ rot_b^{-1}``."""
    relative = np.asarray(rot_a, dtype=np.float64) @ np.asarray(rot_b, dtype=np.float64).T
    cos_angle = np.clip((np.trace(relative) - 1.0) * 0.5, -1.0, 1.0)
    return float(np.arccos(cos_angle))


def quaternion_from_matrix(matrix: np.ndarray) -> np.ndarray:
    """Return unit quaternion ``[w, x, y, z]`` for a rotation matrix."""
    r = np.asarray(matrix, dtype=np.float64).reshape(3, 3)
    trace = float(np.trace(r))
    if trace > 0.0:
        s = np.sqrt(trace + 1.0) * 2.0
        w = 0.25 * s
        x = (r[2, 1] - r[1, 2]) / s
        y = (r[0, 2] - r[2, 0]) / s
        z = (r[1, 0] - r[0, 1]) / s
    elif r[0, 0] > r[1, 1] and r[0, 0] > r[2, 2]:
        s = np.sqrt(1.0 + r[0, 0] - r[1, 1] - r[2, 2]) * 2.0
        w = (r[2, 1] - r[1, 2]) / s
        x = 0.25 * s
        y = (r[0, 1] + r[1, 0]) / s
        z = (r[0, 2] + r[2, 0]) / s
    elif r[1, 1] > r[2, 2]:
        s = np.sqrt(1.0 + r[1, 1] - r[0, 0] - r[2, 2]) * 2.0
        w = (r[0, 2] - r[2, 0]) / s
        x = (r[0, 1] + r[1, 0]) / s
        y = 0.25 * s
        z = (r[1, 2] + r[2, 1]) / s
    else:
        s = np.sqrt(1.0 + r[2, 2] - r[0, 0] - r[1, 1]) * 2.0
        w = (r[1, 0] - r[0, 1]) / s
        x = (r[0, 2] + r[2, 0]) / s
        y = (r[1, 2] + r[2, 1]) / s
        z = 0.25 * s
    quaternion = np.array([w, x, y, z], dtype=np.float64)
    return quaternion / max(np.linalg.norm(quaternion), 1e-12)


def kabsch_rotation(src_vectors: np.ndarray, dst_vectors: np.ndarray) -> np.ndarray:
    """Rotation ``R`` minimizing ``sum ||dst_i - R src_i||^2`` (SVD Kabsch).

    Inputs are ``(k, 3)`` arrays of corresponding direction vectors.  A
    reflection correction guarantees a proper rotation (det = +1).
    """
    src = np.asarray(src_vectors, dtype=np.float64)
    dst = np.asarray(dst_vectors, dtype=np.float64)
    if src.shape != dst.shape or src.shape[1] != 3 or src.shape[0] < 2:
        raise ValueError("kabsch_rotation expects matching (k>=2, 3) vector arrays")
    centroid_src = src.mean(axis=0)
    centroid_dst = dst.mean(axis=0)
    src_c = src - centroid_src
    dst_c = dst - centroid_dst
    covariance = src_c.T @ dst_c
    u, _, vt = np.linalg.svd(covariance)
    rotation = vt.T @ u.T
    if np.linalg.det(rotation) < 0.0:
        correction = np.eye(3)
        correction[2, 2] = -1.0
        rotation = vt.T @ correction @ u.T
    return rotation


def transform_matrix(rotation: np.ndarray, translation: np.ndarray) -> np.ndarray:
    matrix = np.eye(4, dtype=np.float64)
    matrix[:3, :3] = rotation
    matrix[:3, 3] = np.asarray(translation, dtype=np.float64).reshape(3)
    return matrix


def homogeneous_transform(matrix4: np.ndarray, points: np.ndarray) -> np.ndarray:
    """Apply a 4x4 matrix to ``(..., 3)`` points, returning ``(..., 3)``."""
    points = np.asarray(points, dtype=np.float64)
    shape = points.shape
    flat = points.reshape(-1, 3)
    homogeneous = np.concatenate([flat, np.ones((flat.shape[0], 1), dtype=np.float64)], axis=1)
    transformed = homogeneous @ matrix4.T
    return transformed[:, :3].reshape(shape)


def fk_world_matrices(
    rest_offsets: np.ndarray,
    parent_indices: np.ndarray,
    rotations: np.ndarray | None = None,
) -> np.ndarray:
    """Forward kinematics for the canonical joint order.

    Parameters
    ----------
    rest_offsets:
        ``(J, 3)`` rest translation of each joint origin in its parent frame
        (world frame for the root).
    parent_indices:
        ``(J,)`` parent index, ``-1`` for the root.  Order must be
        parent-before-child.
    rotations:
        Optional ``(J, 3, 3)`` local rotations; identity when ``None`` (bind pose).

    Returns
    -------
    world_mats : ``(J, 4, 4)``
    """
    joint_count = rest_offsets.shape[0]
    if rotations is None:
        rotations = np.broadcast_to(np.eye(3), (joint_count, 3, 3)).copy()
    world = np.zeros((joint_count, 4, 4), dtype=np.float64)
    for joint in range(joint_count):
        local = transform_matrix(rotations[joint], rest_offsets[joint])
        parent = int(parent_indices[joint])
        if parent < 0:
            world[joint] = local
        else:
            world[joint] = world[parent] @ local
    return world


def world_joint_positions(world_mats: np.ndarray) -> np.ndarray:
    return world_mats[:, :3, 3].copy()


def linear_blend_skinning(
    rest_vertices: np.ndarray,
    weights: np.ndarray,
    bone_world_anim: np.ndarray,
    bone_world_bind: np.ndarray,
) -> np.ndarray:
    """Classic linear blend skinning.

    ``weights`` is dense ``(N, J)`` with rows summing to 1; each vertex is bound
    to at most four bones by construction of the weight table.  The bind matrix
    is the rest-pose FK matrix of the same joint.
    """
    rest_vertices = np.asarray(rest_vertices, dtype=np.float64)
    weights = np.asarray(weights, dtype=np.float64)
    vertex_count = rest_vertices.shape[0]
    joint_count = bone_world_anim.shape[0]
    if weights.shape != (vertex_count, joint_count):
        raise ValueError(
            f"weights shape {weights.shape} incompatible with "
            f"vertices {rest_vertices.shape} and bones {joint_count}"
        )
    pose_matrices = bone_world_anim @ np.linalg.inv(bone_world_bind)
    skinned = np.zeros_like(rest_vertices)
    for joint in range(joint_count):
        transformed = homogeneous_transform(pose_matrices[joint], rest_vertices)
        skinned += weights[:, joint:joint + 1] * transformed
    return skinned


def rms(values: np.ndarray) -> float:
    array = np.asarray(values, dtype=np.float64)
    if array.size == 0:
        return 0.0
    return float(np.sqrt(np.mean(array ** 2)))


def percentile(values: np.ndarray, percent: float) -> float:
    array = np.asarray(values, dtype=np.float64)
    if array.size == 0:
        return 0.0
    return float(np.percentile(array, percent))
