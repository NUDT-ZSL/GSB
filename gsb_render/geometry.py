from __future__ import annotations

import numpy as np


EPS = 1e-10


def normalize(v: np.ndarray, axis: int = -1, eps: float = 1e-12) -> np.ndarray:
    v = np.asarray(v, dtype=float)
    length = np.linalg.norm(v, axis=axis, keepdims=True)
    return v / np.maximum(length, eps)


def orthonormal_frame(normal: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    n = normalize(normal)
    reference = np.zeros_like(n)
    reference[..., 2] = 1.0
    use_x = np.abs(n[..., 2]) > 0.92
    reference[use_x, 0] = 1.0
    reference[use_x, 2] = 0.0
    tangent = normalize(np.cross(reference, n))
    bitangent = normalize(np.cross(n, tangent))
    return tangent, bitangent


def reflect_direction(direction: np.ndarray, normal: np.ndarray) -> np.ndarray:
    return direction - 2.0 * np.sum(direction * normal, axis=-1, keepdims=True) * normal


def refract_direction(
    direction: np.ndarray, normal: np.ndarray, eta_in_over_out: float | np.ndarray
) -> np.ndarray | None:
    d = np.asarray(direction, dtype=float)
    n = normalize(normal)
    cos_i = -np.sum(d * n, axis=-1)
    cos_i = np.clip(cos_i, 0.0, 1.0)
    eta = np.asarray(eta_in_over_out, dtype=float)
    if eta.ndim == 0:
        eta_value = float(eta)
        k = 1.0 - eta_value * eta_value * (1.0 - cos_i * cos_i)
        if np.all(k < 0.0):
            return None
        cos_t = np.sqrt(np.maximum(k, 0.0))
        refracted = eta_value * d + (eta_value * cos_i - cos_t)[..., None] * n
        return normalize(refracted)
    k = 1.0 - eta * eta * (1.0 - cos_i * cos_i)
    if np.any(k < 0.0):
        result = np.zeros_like(d)
        valid = k >= 0.0
        cos_t = np.sqrt(np.maximum(k, 0.0))
        result[valid] = normalize(
            eta[valid, None] * d[valid]
            + (eta[valid] * cos_i[valid] - cos_t[valid])[:, None] * n[valid]
        )
        return result
    cos_t = np.sqrt(k)
    return normalize(eta[:, None] * d + (eta * cos_i - cos_t)[:, None] * n)


def camera_rays(camera: dict, width: int, height: int) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    position = np.asarray(camera["position"], dtype=float)
    target = np.asarray(camera["target"], dtype=float)
    forward = normalize(target - position)
    world_up = np.array([0.0, 0.0, 1.0])
    right = normalize(np.cross(forward, world_up))
    camera_up = normalize(np.cross(right, forward))
    fov = float(camera.get("fov_deg", 50.0))
    tan_vertical = np.tan(np.radians(fov) / 2.0)
    tan_horizontal = tan_vertical * (width / height)

    u = ((np.arange(width, dtype=float) + 0.5) / width * 2.0 - 1.0)
    v = 1.0 - ((np.arange(height, dtype=float) + 0.5) / height * 2.0)
    uu, vv = np.meshgrid(u, v, indexing="xy")
    directions = (
        forward[None, None, :]
        + uu[..., None] * tan_horizontal * right[None, None, :]
        + vv[..., None] * tan_vertical * camera_up[None, None, :]
    )
    directions = normalize(directions.reshape(-1, 3))
    origins = np.repeat(position[None, :], width * height, axis=0)
    pixel_coords = np.stack(
        np.meshgrid(np.arange(width), np.arange(height), indexing="xy"), axis=-1
    ).reshape(-1, 2)
    return origins, directions, pixel_coords


def _height_grid_sample(hf: dict, x: np.ndarray, y: np.ndarray) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    bounds = hf["bounds"]
    xmin, ymin, xmax, ymax = map(float, bounds)
    heights = np.asarray(hf["heights"], dtype=float)
    ny, nx = heights.shape
    dx = (xmax - xmin) / (nx - 1)
    dy = (ymax - ymin) / (ny - 1)
    gx = np.asarray(hf.get("grad_x"), dtype=float)
    gy = np.asarray(hf.get("grad_y"), dtype=float)
    if gx is None or gy is None:
        gy, gx = np.gradient(heights, dy, dx)

    fx = np.clip((x - xmin) / dx, 0.0, nx - 1.0 + 1e-9)
    fy = np.clip((y - ymin) / dy, 0.0, ny - 1.0 + 1e-9)
    ix = np.floor(fx).astype(int)
    iy = np.floor(fy).astype(int)
    ix1 = np.minimum(ix + 1, nx - 1)
    iy1 = np.minimum(iy + 1, ny - 1)
    tx = fx - ix
    ty = fy - iy

    def bilinear(field: np.ndarray) -> np.ndarray:
        top = field[iy, ix] * (1.0 - tx) + field[iy, ix1] * tx
        bottom = field[iy1, ix] * (1.0 - tx) + field[iy1, ix1] * tx
        return top * (1.0 - ty) + bottom * ty

    return bilinear(heights), bilinear(gx), bilinear(gy)


def intersect_heightfield(
    origins: np.ndarray, directions: np.ndarray, hf: dict
) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    n = len(origins)
    miss_t = np.full(n, np.inf)
    point = np.zeros((n, 3))
    normal = np.zeros((n, 3))
    xmin, ymin, xmax, ymax = map(float, hf["bounds"])
    z_mean = float(np.mean(np.asarray(hf["heights"], dtype=float)))
    d_z = directions[:, 2]
    t = np.where(np.abs(d_z) > 1e-8, (z_mean - origins[:, 2]) / np.where(np.abs(d_z) > 1e-8, d_z, 1.0), 0.0)
    t = np.clip(t, 0.0, 1.0e4)

    for _ in range(14):
        p = origins + directions * t[:, None]
        height, grad_x, grad_y = _height_grid_sample(hf, p[:, 0], p[:, 1])
        candidate_t = np.where(np.abs(d_z) > 1e-8, (height - origins[:, 2]) / np.where(np.abs(d_z) > 1e-8, d_z, 1.0), t)
        t = 0.35 * t + 0.65 * candidate_t
        t = np.maximum(t, 1e-6)

    p = origins + directions * t[:, None]
    height, grad_x, grad_y = _height_grid_sample(hf, p[:, 0], p[:, 1])
    residual = np.abs(p[:, 2] - height)
    in_bounds = (
        (p[:, 0] >= xmin - 1e-4) & (p[:, 0] <= xmax + 1e-4)
        & (p[:, 1] >= ymin - 1e-4) & (p[:, 1] <= ymax + 1e-4)
    )
    valid = in_bounds & (residual < 2.0e-3) & (t > 1e-5) & (np.abs(d_z) > 1e-7)
    if not np.any(valid):
        return miss_t, point, normal
    nrm = normalize(np.stack([-grad_x, -grad_y, np.ones_like(grad_x)], axis=1))
    facing = np.sum(nrm * directions, axis=1) > 0.0
    nrm[facing] = -nrm[facing]
    point[valid] = p[valid]
    normal[valid] = nrm[valid]
    miss_t[valid] = t[valid]
    return miss_t, point, normal


def intersect_sphere_batch(
    origins: np.ndarray, directions: np.ndarray, center: np.ndarray, radius: float
) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    oc = origins - center[None, :]
    b = np.sum(oc * directions, axis=1)
    c = np.sum(oc * oc, axis=1) - radius * radius
    discriminant = b * b - c
    hit = discriminant >= 0.0
    disc = np.sqrt(np.maximum(discriminant, 0.0))
    t = -b - disc
    second = -b + disc
    t = np.where(t > 1e-5, t, second)
    valid = hit & (t > 1e-5) & np.isfinite(t)
    point = origins + directions * np.where(valid, t, 0.0)[:, None]
    normal = normalize(point - center[None, :])
    normal = np.where(np.sum(normal * directions, axis=1, keepdims=True) > 0.0, -normal, normal)
    out_t = np.where(valid, t, np.inf)
    return out_t, point, normal


def intersect_scene(
    scene: "object",
    origins: np.ndarray,
    directions: np.ndarray,
    *,
    ray_chunk: int = 4096,
) -> dict[str, np.ndarray]:
    origins = np.asarray(origins, dtype=float)
    directions = normalize(np.asarray(directions, dtype=float))
    n_rays = len(origins)
    best_t = np.full(n_rays, np.inf)
    best_point = np.zeros((n_rays, 3))
    best_normal = np.zeros((n_rays, 3))
    best_material = np.full(n_rays, -1, dtype=int)
    best_emission = np.zeros((n_rays, 3))
    best_surface = np.full(n_rays, -1, dtype=int)

    triangles = scene.triangles
    tri_material = scene.tri_material
    tri_emission = scene.tri_emission
    tri_surface = scene.tri_surface

    for start in range(0, n_rays, ray_chunk):
        stop = min(start + ray_chunk, n_rays)
        o = origins[start:stop]
        d = directions[start:stop]
        nc = stop - start
        local_t = np.full(nc, np.inf)
        local_point = np.zeros((nc, 3))
        local_normal = np.zeros((nc, 3))
        local_material = np.full(nc, -1, dtype=int)
        local_emission = np.zeros((nc, 3))
        local_surface = np.full(nc, -1, dtype=int)

        tri_chunk = 32
        for t0 in range(0, len(triangles), tri_chunk):
            t1 = min(t0 + tri_chunk, len(triangles))
            tris = triangles[t0:t1]
            c = len(tris)
            v0 = tris[:, 0, :]
            e1 = tris[:, 1, :] - v0
            e2 = tris[:, 2, :] - v0
            pvec = np.cross(d[None, :, :], e2[:, None, :])
            det = np.einsum("cnj,cnj->cn", e1[:, None, :], pvec)
            tvec = o[None, :, :] - v0[:, None, :]
            u = np.einsum("cnj,cnj->cn", tvec, pvec) / np.where(np.abs(det) > 1e-12, det, 1e-12)
            qvec = np.cross(tvec, e1[:, None, :])
            v = np.einsum("cnj,cnj->cn", d[None, :, :], qvec) / np.where(np.abs(det) > 1e-12, det, 1e-12)
            t = np.einsum("cnj,cnj->cn", e2[:, None, :], qvec) / np.where(np.abs(det) > 1e-12, det, 1e-12)
            valid = (
                (np.abs(det) > 1e-12)
                & (u >= -1e-5) & (u <= 1.0 + 1e-5)
                & (v >= -1e-5) & (u + v <= 1.0 + 1e-5)
                & (t > 1e-5)
            )
            t_masked = np.where(valid, t, np.inf)
            chunk_best_t = np.min(t_masked, axis=0)
            update = np.isfinite(chunk_best_t) & (chunk_best_t < local_t)
            ray_idx = np.nonzero(update)[0]
            if len(ray_idx):
                tri_local = np.argmin(t_masked[:, ray_idx], axis=0)
                tri_global = t0 + tri_local
                chosen_t = chunk_best_t[ray_idx]
                chosen_point = o[ray_idx] + d[ray_idx] * chosen_t[:, None]
                nrm = normalize(np.cross(e1[tri_local], e2[tri_local]))
                flip = np.sum(nrm * d[ray_idx], axis=1) > 0.0
                nrm[flip] = -nrm[flip]
                local_t[ray_idx] = chosen_t
                local_point[ray_idx] = chosen_point
                local_normal[ray_idx] = nrm
                local_material[ray_idx] = tri_material[tri_global]
                local_emission[ray_idx] = tri_emission[tri_global]
                local_surface[ray_idx] = tri_surface[tri_global]

        for hf_index, hf in enumerate(scene.heightfields):
            hf_t, hf_p, hf_n = intersect_heightfield(o, d, hf)
            update = np.isfinite(hf_t) & (hf_t < local_t)
            idx = np.nonzero(update)[0]
            if len(idx):
                local_t[idx] = hf_t[idx]
                local_point[idx] = hf_p[idx]
                local_normal[idx] = hf_n[idx]
                local_material[idx] = scene.heightfield_material[hf_index]
                local_emission[idx] = 0.0
                local_surface[idx] = scene.heightfield_surface[hf_index]

        for sphere_index, sphere in enumerate(scene.sphere_emitters):
            sp_t, sp_p, sp_n = intersect_sphere_batch(o, d, sphere["center"], sphere["radius"])
            update = np.isfinite(sp_t) & (sp_t < local_t)
            idx = np.nonzero(update)[0]
            if len(idx):
                local_t[idx] = sp_t[idx]
                local_point[idx] = sp_p[idx]
                local_normal[idx] = sp_n[idx]
                local_material[idx] = -1
                local_emission[idx] = sphere["emission"]
                local_surface[idx] = sphere["surface_id"]

        global_idx = np.arange(start, stop)
        update_global = np.isfinite(local_t) & (local_t < best_t[global_idx])
        # local_t already stores nearest within chunk; copy all hits.
        best_t[global_idx] = np.where(np.isfinite(local_t), local_t, best_t[global_idx])
        best_point[global_idx] = np.where(np.isfinite(local_t)[:, None], local_point, best_point[global_idx])
        best_normal[global_idx] = np.where(np.isfinite(local_t)[:, None], local_normal, best_normal[global_idx])
        best_material[global_idx] = np.where(np.isfinite(local_t), local_material, best_material[global_idx])
        best_emission[global_idx] = np.where(np.isfinite(local_t)[:, None], local_emission, best_emission[global_idx])
        best_surface[global_idx] = np.where(np.isfinite(local_t), local_surface, best_surface[global_idx])

    hit = np.isfinite(best_t)
    return {
        "t": best_t,
        "hit": hit,
        "point": best_point,
        "normal": best_normal,
        "material": best_material,
        "emission": best_emission,
        "surface": best_surface,
    }
