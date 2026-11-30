"""Numerical geometry helpers implemented with NumPy only."""

from __future__ import annotations

import math
from itertools import combinations

import numpy as np


EPS = 1e-12


def normalize(v, axis=-1):
    v = np.asarray(v, dtype=float)
    n = np.linalg.norm(v, axis=axis, keepdims=True)
    return v / np.maximum(n, EPS)


def skew(v):
    x, y, z = np.asarray(v, dtype=float).reshape(3)
    return np.array([[0.0, -z, y], [z, 0.0, -x], [-y, x, 0.0]])


def rodrigues(rvec):
    rvec = np.asarray(rvec, dtype=float).reshape(3)
    theta = float(np.linalg.norm(rvec))
    if theta < 1e-14:
        K = skew(rvec)
        return np.eye(3) + K + 0.5 * (K @ K)
    axis = rvec / theta
    K = skew(axis)
    return np.eye(3) + math.sin(theta) * K + (1.0 - math.cos(theta)) * (K @ K)


def rotvec_from_matrix(R):
    R = np.asarray(R, dtype=float)
    cosine = np.clip((np.trace(R) - 1.0) * 0.5, -1.0, 1.0)
    theta = math.acos(float(cosine))
    if theta < 1e-9:
        return 0.5 * np.array(
            [R[2, 1] - R[1, 2], R[0, 2] - R[2, 0], R[1, 0] - R[0, 1]]
        )
    if abs(math.pi - theta) < 1e-6:
        values, vectors = np.linalg.eigh((R + np.eye(3)) * 0.5)
        axis = vectors[:, int(np.argmax(values))]
        axis = axis / np.linalg.norm(axis)
        if np.dot(axis, np.array([R[2, 1] - R[1, 2], R[0, 2] - R[2, 0], R[1, 0] - R[0, 1]])) < 0:
            axis = -axis
        return axis * theta
    axis = np.array(
        [R[2, 1] - R[1, 2], R[0, 2] - R[2, 0], R[1, 0] - R[0, 1]]
    ) / (2.0 * math.sin(theta))
    return axis * theta


def orthonormalize(rotation_columns):
    Q = np.asarray(rotation_columns, dtype=float)
    U, _, Vt = np.linalg.svd(Q)
    R = U @ Vt
    if np.linalg.det(R) < 0:
        U[:, -1] *= -1.0
        R = U @ Vt
    return R


def rotation_angle_deg(R_a, R_b):
    cosine = (np.trace(np.asarray(R_a).T @ np.asarray(R_b)) - 1.0) * 0.5
    return math.degrees(math.acos(float(np.clip(cosine, -1.0, 1.0))))


def vector_angle_deg(a, b):
    a = np.asarray(a, dtype=float)
    b = np.asarray(b, dtype=float)
    cosine = np.dot(a, b) / max(np.linalg.norm(a) * np.linalg.norm(b), EPS)
    return math.degrees(math.acos(float(np.clip(cosine, -1.0, 1.0))))


def average_rotations(rotations, weights=None):
    rotations = [np.asarray(R, dtype=float) for R in rotations]
    if not rotations:
        raise ValueError("at least one rotation is required")
    if weights is None:
        weights = np.ones(len(rotations), dtype=float)
    weights = np.asarray(weights, dtype=float)
    matrix = np.zeros((3, 3), dtype=float)
    for weight, R in zip(weights, rotations):
        matrix += weight * R
    U, _, Vt = np.linalg.svd(matrix)
    R_mean = U @ Vt
    if np.linalg.det(R_mean) < 0:
        U[:, -1] *= -1.0
        R_mean = U @ Vt
    return R_mean


def transform_points(points, R, t):
    points = np.asarray(points, dtype=float)
    return points @ np.asarray(R, dtype=float).T + np.asarray(t, dtype=float)


def world_to_camera(points_world, R_world_from_camera, t_world_from_camera):
    points_world = np.asarray(points_world, dtype=float)
    R_wc = np.asarray(R_world_from_camera, dtype=float)
    t_wc = np.asarray(t_world_from_camera, dtype=float).reshape(3)
    return (points_world - t_wc) @ R_wc


def camera_to_world(points_camera, R_world_from_camera, t_world_from_camera):
    return transform_points(points_camera, R_world_from_camera, t_world_from_camera)


def invert_pose(R, t):
    R = np.asarray(R, dtype=float)
    t = np.asarray(t, dtype=float).reshape(3)
    R_inv = R.T
    return R_inv, -R_inv @ t


def compose_poses(R_ab, t_ab, R_bc, t_bc):
    """Return the pose that maps A -> C from A -> B and B -> C."""
    R_ab = np.asarray(R_ab, dtype=float)
    R_bc = np.asarray(R_bc, dtype=float)
    t_ab = np.asarray(t_ab, dtype=float).reshape(3)
    t_bc = np.asarray(t_bc, dtype=float).reshape(3)
    return R_bc @ R_ab, R_bc @ t_ab + t_bc


def intrinsics_vector(intrinsics):
    return np.array(
        [
            intrinsics["fx"],
            intrinsics["fy"],
            intrinsics["cx"],
            intrinsics["cy"],
            intrinsics["k1"],
            intrinsics["k2"],
        ],
        dtype=float,
    )


def vector_to_intrinsics(values):
    values = np.asarray(values, dtype=float).reshape(6)
    return {
        "fx": float(values[0]),
        "fy": float(values[1]),
        "cx": float(values[2]),
        "cy": float(values[3]),
        "k1": float(values[4]),
        "k2": float(values[5]),
    }


def distortion_factor(xn, yn, k1, k2):
    r2 = xn * xn + yn * yn
    return 1.0 + k1 * r2 + k2 * r2 * r2


def project_camera_points(points_camera, intrinsics):
    points_camera = np.asarray(points_camera, dtype=float)
    z = points_camera[:, 2]
    safe_z = np.where(np.abs(z) > 1e-12, z, np.nan)
    xn = points_camera[:, 0] / safe_z
    yn = points_camera[:, 1] / safe_z
    radial = distortion_factor(xn, yn, intrinsics["k1"], intrinsics["k2"])
    xd = xn * radial
    yd = yn * radial
    u = intrinsics["fx"] * xd + intrinsics["cx"]
    v = intrinsics["fy"] * yd + intrinsics["cy"]
    return np.column_stack([u, v]), z


def project_world_points(points_world, R_wc, t_wc, intrinsics):
    points_camera = world_to_camera(points_world, R_wc, t_wc)
    uv, z = project_camera_points(points_camera, intrinsics)
    return uv, z, points_camera


def undistort_pixels(pixels, intrinsics, iterations=12):
    pixels = np.asarray(pixels, dtype=float)
    xd = (pixels[:, 0] - intrinsics["cx"]) / intrinsics["fx"]
    yd = (pixels[:, 1] - intrinsics["cy"]) / intrinsics["fy"]
    x = xd.copy()
    y = yd.copy()
    for _ in range(iterations):
        r2 = x * x + y * y
        factor = 1.0 + intrinsics["k1"] * r2 + intrinsics["k2"] * r2 * r2
        x = xd / np.maximum(factor, 1e-9)
        y = yd / np.maximum(factor, 1e-9)
    return np.column_stack([x, y])


def _normalization_transform(points):
    points = np.asarray(points, dtype=float)
    center = points.mean(axis=0)
    distances = np.linalg.norm(points - center, axis=1)
    scale = math.sqrt(2.0) / max(float(distances.mean()), EPS)
    T = np.array(
        [[scale, 0.0, -scale * center[0]], [0.0, scale, -scale * center[1]], [0.0, 0.0, 1.0]]
    )
    homogeneous = np.column_stack([points, np.ones(len(points))])
    normalized = (T @ homogeneous.T).T
    return normalized[:, :2], T


def estimate_homography(board_xy, pixels):
    board_xy = np.asarray(board_xy, dtype=float)
    pixels = np.asarray(pixels, dtype=float)
    if len(board_xy) < 4 or len(board_xy) != len(pixels):
        raise ValueError("homography needs at least four point pairs")
    src, T_src = _normalization_transform(board_xy)
    dst, T_dst = _normalization_transform(pixels)
    rows = []
    for (x, y), (u, v) in zip(src, dst):
        rows.append([-x, -y, -1.0, 0.0, 0.0, 0.0, u * x, u * y, u])
        rows.append([0.0, 0.0, 0.0, -x, -y, -1.0, v * x, v * y, v])
    A = np.asarray(rows, dtype=float)
    _, singular_values, Vt = np.linalg.svd(A, full_matrices=False)
    H_normalized = Vt[-1].reshape(3, 3)
    H = np.linalg.inv(T_dst) @ H_normalized @ T_src
    if abs(H[2, 2]) > EPS:
        H = H / H[2, 2]
    else:
        H = H / max(np.linalg.norm(H), EPS)
    return H, singular_values


def homography_condition(singular_values):
    singular_values = np.asarray(singular_values, dtype=float)
    positive = singular_values[singular_values > EPS]
    if len(positive) < 2:
        return float("inf")
    return float(positive[0] / positive[-1])


def pose_from_homography(H, K):
    H = np.asarray(H, dtype=float)
    A = np.linalg.inv(np.asarray(K, dtype=float)) @ H
    scale = 2.0 / max(np.linalg.norm(A[:, 0]) + np.linalg.norm(A[:, 1]), EPS)
    if A[2, 2] < 0:
        scale = -scale
    r1 = scale * A[:, 0]
    r2 = scale * A[:, 1]
    t = scale * A[:, 2]
    r3 = np.cross(r1, r2)
    R = orthonormalize(np.column_stack([r1, r2, r3]))
    if t[2] < 0:
        R = orthonormalize(np.column_stack([-r1, -r2, r3]))
        t = -t
    return R, t


def zhang_intrinsics(homographies, image_size):
    rows = []
    for H in homographies:
        h = np.asarray(H, dtype=float)
        h1 = h[:, 0]
        h2 = h[:, 1]

        def v_ij(a, b):
            return np.array(
                [
                    a[0] * b[0],
                    a[0] * b[1] + a[1] * b[0],
                    a[1] * b[1],
                    a[2] * b[0] + a[0] * b[2],
                    a[2] * b[1] + a[1] * b[2],
                    a[2] * b[2],
                ],
                dtype=float,
            )

        rows.append(v_ij(h1, h2))
        rows.append(v_ij(h1, h1) - v_ij(h2, h2))
    if len(rows) < 2:
        return None, False
    _, _, Vt = np.linalg.svd(np.asarray(rows), full_matrices=False)
    b = Vt[-1]
    b = b / max(float(np.max(np.abs(b))), EPS)
    if b[5] < 0:
        b = -b
    B11, B12, B22, B13, B23, B33 = b
    denominator = B11 * B22 - B12 * B12
    if abs(B11) < 1e-18 or abs(denominator) < 1e-18 * max(abs(B11 * B22), EPS):
        return None, False
    v0 = (B12 * B13 - B11 * B23) / denominator
    lam = B33 - (B13 * B13 + v0 * (B12 * B13 - B11 * B23)) / B11
    if lam / B11 <= 0 or lam * B11 / denominator <= 0:
        return None, False
    fx = math.sqrt(lam / B11)
    fy = math.sqrt(lam * B11 / denominator)
    cx = -B13 / B11
    cy = -B23 / B22
    width, height = image_size
    reasonable = (
        math.isfinite(fx)
        and math.isfinite(fy)
        and math.isfinite(cx)
        and math.isfinite(cy)
        and 0.2 * max(width, height) < fx < 8.0 * max(width, height)
        and 0.2 * max(width, height) < fy < 8.0 * max(width, height)
        and -0.5 * width < cx < 1.5 * width
        and -0.5 * height < cy < 1.5 * height
    )
    if not reasonable:
        return None, False
    return {
        "fx": float(fx),
        "fy": float(fy),
        "cx": float(cx),
        "cy": float(cy),
        "k1": 0.0,
        "k2": 0.0,
    }, True


def intrinsics_to_matrix(intrinsics):
    return np.array(
        [
            [intrinsics["fx"], 0.0, intrinsics["cx"]],
            [0.0, intrinsics["fy"], intrinsics["cy"]],
            [0.0, 0.0, 1.0],
        ],
        dtype=float,
    )


def image_quadrant_counts(points, width, height):
    points = np.asarray(points, dtype=float)
    counts = [0, 0, 0, 0]
    if len(points) == 0:
        return counts
    left = points[:, 0] < width * 0.5
    top = points[:, 1] < height * 0.5
    indices = np.where(left, np.where(top, 0, 2), np.where(top, 1, 3))
    for index in indices:
        counts[int(index)] += 1
    return counts


def board_quadrant_counts(points):
    points = np.asarray(points, dtype=float)
    counts = [0, 0, 0, 0]
    if len(points) == 0:
        return counts
    center = np.median(points, axis=0)
    left = points[:, 0] < center[0]
    bottom = points[:, 1] < center[1]
    indices = np.where(left, np.where(bottom, 0, 2), np.where(bottom, 1, 3))
    for index in indices:
        counts[int(index)] += 1
    return counts


def convex_hull(points):
    points = np.asarray(points, dtype=float)
    if len(points) == 0:
        return np.empty((0, 2), dtype=float)
    unique = np.unique(points, axis=0)
    if len(unique) <= 2:
        return unique
    sorted_points = sorted(unique.tolist(), key=lambda p: (p[0], p[1]))

    def cross(o, a, b):
        return (a[0] - o[0]) * (b[1] - o[1]) - (a[1] - o[1]) * (b[0] - o[0])

    lower = []
    for point in sorted_points:
        while len(lower) >= 2 and cross(lower[-2], lower[-1], point) <= 0:
            lower.pop()
        lower.append(point)
    upper = []
    for point in reversed(sorted_points):
        while len(upper) >= 2 and cross(upper[-2], upper[-1], point) <= 0:
            upper.pop()
        upper.append(point)
    return np.asarray(lower[:-1] + upper[:-1], dtype=float)


def polygon_area(points):
    points = np.asarray(points, dtype=float)
    if len(points) < 3:
        return 0.0
    x = points[:, 0]
    y = points[:, 1]
    return float(abs(np.dot(x, np.roll(y, -1)) - np.dot(y, np.roll(x, -1))) * 0.5)


def hull_area(points):
    return polygon_area(convex_hull(points))


def angular_parallax_deg(centers, points_3d):
    centers = np.asarray(centers, dtype=float)
    points_3d = np.asarray(points_3d, dtype=float).reshape(3)
    if len(centers) < 2:
        return 0.0
    rays = [points_3d - center for center in centers]
    angles = [vector_angle_deg(rays[i], rays[j]) for i, j in combinations(range(len(rays)), 2)]
    return float(max(angles) if angles else 0.0)


def triangulate_linear(projections, normalized_pixels):
    rows = []
    for P, pixel in zip(projections, normalized_pixels):
        P = np.asarray(P, dtype=float)
        u, v = np.asarray(pixel, dtype=float)
        rows.append(u * P[2, :] - P[0, :])
        rows.append(v * P[2, :] - P[1, :])
    A = np.asarray(rows, dtype=float)
    _, _, Vt = np.linalg.svd(A)
    X_h = Vt[-1]
    if abs(X_h[3]) < EPS:
        return None
    return X_h[:3] / X_h[3]


def projection_matrices(camera_poses, intrinsics_by_camera):
    output = []
    for camera_id in camera_poses:
        R_wc = camera_poses[camera_id]["R"]
        t_wc = camera_poses[camera_id]["t"]
        R_cw = R_wc.T
        t_cw = -R_cw @ t_wc
        output.append(intrinsics_to_matrix(intrinsics_by_camera[camera_id]) @ np.column_stack([R_cw, t_cw]))
    return output


def point_uncertainty(points_3d, camera_observations, camera_poses, intrinsics_by_camera, sigma_px):
    """Covariance of one triangulated point from its reprojection Jacobian."""
    points_3d = np.asarray(points_3d, dtype=float).reshape(3)
    residuals = []
    base_uvs = []
    step = 1e-5
    for obs in camera_observations:
        camera_id = obs["camera_id"]
        pose = camera_poses[camera_id]
        intr = intrinsics_by_camera[camera_id]
        baseline_uv, z, _ = project_world_points(
            points_3d.reshape(1, 3), pose["R"], pose["t"], intr
        )
        if not np.isfinite(baseline_uv).all() or z[0] <= 0:
            return None
        residuals.extend((np.asarray(obs["pixel"], dtype=float) - baseline_uv[0]).tolist())
        base_uvs.append(baseline_uv[0])
    if not base_uvs:
        return None
    J = np.zeros((2 * len(camera_observations), 3), dtype=float)
    for axis in range(3):
        shifted = points_3d.copy()
        shifted[axis] += step
        for index, obs in enumerate(camera_observations):
            camera_id = obs["camera_id"]
            pose = camera_poses[camera_id]
            intr = intrinsics_by_camera[camera_id]
            uv, _, _ = project_world_points(
                shifted.reshape(1, 3), pose["R"], pose["t"], intr
            )
            derivative = (uv[0] - base_uvs[index]) / step
            J[2 * index, axis] = derivative[0]
            J[2 * index + 1, axis] = derivative[1]
    normal = J.T @ J
    covariance = (sigma_px * sigma_px) * np.linalg.pinv(normal + np.eye(3) * 1e-12)
    eigenvalues = np.linalg.eigvalsh(covariance)
    eigenvalues = np.maximum(eigenvalues, 0.0)
    semi_axes = np.sqrt(eigenvalues)
    return {
        "covariance_mm2": covariance,
        "sigma_trace_mm": float(math.sqrt(max(float(np.trace(covariance)), 0.0))),
        "semi_axes_mm": [float(semi_axes[2]), float(semi_axes[1]), float(semi_axes[0])],
        "jacobian_rank": int(np.linalg.matrix_rank(J, tol=1e-10)),
        "residual_rms_px": float(math.sqrt(float(np.mean(np.square(residuals))))),
    }


def finite_difference_jacobian(function, x, steps):
    x = np.asarray(x, dtype=float)
    steps = np.asarray(steps, dtype=float)
    r0 = np.asarray(function(x), dtype=float).reshape(-1)
    J = np.zeros((len(r0), len(x)), dtype=float)
    for index in range(len(x)):
        shifted = x.copy()
        shifted[index] += steps[index]
        r1 = np.asarray(function(shifted), dtype=float).reshape(-1)
        J[:, index] = (r1 - r0) / steps[index]
    return r0, J


def levenberg_marquardt(
    x0,
    residual_function,
    jacobian_function,
    max_iterations,
    convergence,
    lambda_initial=1e-3,
    callback=None,
):
    x = np.asarray(x0, dtype=float).copy()
    r = np.asarray(residual_function(x), dtype=float).reshape(-1)
    if not np.isfinite(r).all():
        raise ValueError("initial residual contains non-finite values")
    cost = float(np.dot(r, r))
    lam = float(lambda_initial)
    history = []
    converged = False
    best_x = x.copy()
    best_cost = cost
    for iteration in range(1, int(max_iterations) + 1):
        r, J = jacobian_function(x)
        if not np.isfinite(J).all():
            raise ValueError("Jacobian contains non-finite values")
        normal = J.T @ J
        gradient = J.T @ r
        diagonal = np.maximum(np.diag(normal), 1e-12)
        accepted = False
        relative_change = 0.0
        step_norm = 0.0
        candidate_cost = cost
        for _ in range(8):
            try:
                delta = np.linalg.solve(normal + lam * np.diag(diagonal), -gradient)
            except np.linalg.LinAlgError:
                delta = np.linalg.lstsq(normal + lam * np.diag(diagonal), -gradient, rcond=None)[0]
            candidate = x + delta
            candidate_residual = np.asarray(residual_function(candidate), dtype=float).reshape(-1)
            candidate_cost = float(np.dot(candidate_residual, candidate_residual))
            step_norm = float(np.linalg.norm(delta))
            if np.isfinite(candidate_cost) and candidate_cost < cost:
                relative_change = (cost - candidate_cost) / max(cost, EPS)
                x = candidate
                cost = candidate_cost
                lam = max(lam / 3.0, 1e-12)
                accepted = True
                if cost < best_cost:
                    best_cost = cost
                    best_x = x.copy()
                break
            lam = min(lam * 10.0, 1e12)
        residual_rms = math.sqrt(cost / max(len(r), 1))
        record = {
            "iteration": iteration,
            "residual_rms": float(residual_rms),
            "cost": float(cost),
            "lambda": float(lam),
            "accepted": bool(accepted),
            "relative_cost_change": float(relative_change),
            "step_norm": float(step_norm),
        }
        history.append(record)
        if callback is not None:
            callback(record)
        gradient_norm = float(np.linalg.norm(gradient, ord=np.inf))
        if accepted and (relative_change <= convergence or step_norm <= convergence):
            converged = True
            break
        if gradient_norm <= convergence and iteration > 1:
            converged = True
            break
        if not accepted and lam >= 1e11:
            break
    return {
        "x": x,
        "cost": float(cost),
        "rms": float(math.sqrt(cost / max(len(r), 1))),
        "iterations": history,
        "converged": bool(converged),
        "best_x": best_x,
        "best_cost": float(best_cost),
    }


def robust_rotation_average(rotations, translations):
    R_mean = average_rotations(rotations)
    t_array = np.asarray(translations, dtype=float)
    return R_mean, np.median(t_array, axis=0)

