"""纯 NumPy 几何工具：距离场、胶囊体、法向与确定性高斯斑。

画布坐标约定：x 为列（向右为正），y 为行（向下为正），
角度以 +x 方向为 0 度，逆时针为正（屏幕上即向上抬起）。
"""

import numpy as np


def euclidean_distance_transform(mask):
    """二维欧几里得距离变换。

    返回每个像素到最近的 mask=True 像素的欧几里得距离。
    采用 Felzenszwalb & Huttenlocher 的一维平方距离变换，
    先逐行再逐列，复杂度 O(H*W)。
    """
    mask = np.asarray(mask, dtype=bool)
    if mask.ndim != 2:
        raise ValueError("distance transform expects a 2D mask")
    inf = np.float64(1e18)
    work = np.where(mask, 0.0, inf).astype(np.float64)
    work = _edt_1d(work, axis=1)
    work = _edt_1d(work, axis=0)
    return np.sqrt(work)


def _edt_1d(values, axis):
    result = np.empty_like(values)
    n = values.shape[axis]
    inf = 1e18
    # 沿目标轴取若干条一维序列统一计算
    swapped = np.moveaxis(values, axis, 0)
    out = np.moveaxis(result, axis, 0)
    v = np.empty(n, dtype=np.int64)
    z = np.empty(n + 1, dtype=np.float64)
    for idx in np.ndindex(swapped.shape[1:]):
        f = swapped[(slice(None),) + idx]
        k = 0
        v[0] = 0
        z[0] = -inf
        z[1] = inf
        for q in range(1, n):
            while True:
                center = v[k]
                intersect = (
                    (f[q] + q * q) - (f[center] + center * center)
                ) / (2.0 * (q - center))
                if intersect <= z[k]:
                    k -= 1
                    if k >= 0:
                        continue
                k += 1
                v[k] = q
                z[k] = intersect
                z[k + 1] = inf
                break
        k = 0
        line = out[(slice(None),) + idx]
        for q in range(n):
            while z[k + 1] < q:
                k += 1
            center = v[k]
            line[q] = (q - center) ** 2 + f[center]
    return result


def inner_distance_field(mask):
    """内距场：轮廓内部像素到最近边界像素的距离，外部为 0。"""
    mask = np.asarray(mask, dtype=bool)
    if not mask.any():
        return np.zeros(mask.shape, dtype=np.float32)
    outside = euclidean_distance_transform(mask)
    inside = euclidean_distance_transform(~mask)
    return np.where(mask, inside, 0.0).astype(np.float32)


def outer_distance_field(mask):
    """外距场：轮廓外部像素到最近轮廓像素的距离，内部为 0。"""
    mask = np.asarray(mask, dtype=bool)
    if mask.all():
        return np.zeros(mask.shape, dtype=np.float32)
    outside = euclidean_distance_transform(mask)
    return np.where(mask, 0.0, outside).astype(np.float32)


def boundary_normals(mask):
    """边界法向通道：由外距场梯度给出指向轮廓外部的单位法向。

    返回 (nx, ny) 两个 float32 通道，非边界像素为 0。
    """
    mask = np.asarray(mask, dtype=bool)
    outer = outer_distance_field(mask).astype(np.float64)
    gy, gx = np.gradient(outer)
    boundary = _boundary_pixels(mask)
    norm = np.hypot(gx, gy)
    safe = np.where(norm > 1e-6, norm, 1.0)
    nx = np.where(boundary, gx / safe, 0.0).astype(np.float32)
    ny = np.where(boundary, gy / safe, 0.0).astype(np.float32)
    return nx, ny


def _boundary_pixels(mask):
    mask = np.asarray(mask, dtype=bool)
    padded = np.pad(mask, 1, mode="constant", constant_values=False)
    eroded = (
        padded[1:-1, 1:-1]
        & padded[:-2, 1:-1]
        & padded[2:, 1:-1]
        & padded[1:-1, :-2]
        & padded[1:-1, 2:]
    )
    return mask & ~eroded


def dilate_mask(mask, margin):
    """按欧氏距离外扩 margin 像素（声明余量）。"""
    mask = np.asarray(mask, dtype=bool)
    if margin <= 0:
        return mask.copy()
    if not mask.any():
        return mask.copy()
    outer = euclidean_distance_transform(mask)
    return mask | (outer <= float(margin))


def capsule_mask(shape, p1, p2, radius):
    """以 p1->p2 为轴线、radius 为半径的胶囊体布尔掩码。"""
    height, width = shape
    yy, xx = np.mgrid[0:height, 0:width]
    x1, y1 = p1
    x2, y2 = p2
    dx, dy = x2 - x1, y2 - y1
    length_sq = dx * dx + dy * dy
    if length_sq < 1e-12:
        dist_sq = (xx - x1) ** 2 + (yy - y1) ** 2
    else:
        t = ((xx - x1) * dx + (yy - y1) * dy) / length_sq
        t = np.clip(t, 0.0, 1.0)
        closest_x = x1 + t * dx
        closest_y = y1 + t * dy
        dist_sq = (xx - closest_x) ** 2 + (yy - closest_y) ** 2
    return dist_sq <= radius * radius


def disk_mask(shape, center, radius):
    height, width = shape
    yy, xx = np.mgrid[0:height, 0:width]
    cx, cy = center
    return (xx - cx) ** 2 + (yy - cy) ** 2 <= radius * radius


def splat_gaussian(canvas, center, sigma, rng):
    """在画布上叠加一个确定性二维高斯斑，用于逐步生成的色块细化。"""
    height, width = canvas.shape
    cx, cy = center
    radius = max(1, int(round(3.0 * sigma)))
    x0, x1 = max(0, int(cx) - radius), min(width, int(cx) + radius + 1)
    y0, y1 = max(0, int(cy) - radius), min(height, int(cy) + radius + 1)
    if x0 >= x1 or y0 >= y1:
        return canvas
    yy, xx = np.mgrid[y0:y1, x0:x1]
    # 固定幅度 + 由 rng 决定的轻微明暗抖动，rng 已由种子与步号派生
    amplitude = 0.15 + 0.1 * rng.random()
    blob = amplitude * np.exp(-((xx - cx) ** 2 + (yy - cy) ** 2) / (2.0 * sigma * sigma))
    canvas[y0:y1, x0:x1] += blob
    return canvas


def nearest_components(labels, target_count):
    """连通域分析：返回前 target_count 个最大 4 邻接连通域的质心。

    仅依赖 NumPy，使用 BFS 扫描。质心顺序按域面积从大到小。
    """
    labels = np.asarray(labels, dtype=bool)
    height, width = labels.shape
    visited = np.zeros_like(labels, dtype=bool)
    components = []
    for start_y in range(height):
        for start_x in range(width):
            if not labels[start_y, start_x] or visited[start_y, start_x]:
                continue
            queue = [(start_y, start_x)]
            visited[start_y, start_x] = True
            sum_x = sum_y = count = 0
            head = 0
            while head < len(queue):
                py, px = queue[head]
                head += 1
                sum_x += px
                sum_y += py
                count += 1
                for ny, nx in (
                    (py - 1, px),
                    (py + 1, px),
                    (py, px - 1),
                    (py, px + 1),
                ):
                    if (
                        0 <= ny < height
                        and 0 <= nx < width
                        and labels[ny, nx]
                        and not visited[ny, nx]
                    ):
                        visited[ny, nx] = True
                        queue.append((ny, nx))
            components.append((count, sum_x / count, sum_y / count))
    components.sort(reverse=True)
    return components[:target_count]
