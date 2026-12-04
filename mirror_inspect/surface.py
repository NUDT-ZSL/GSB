"""镜面几何模型：面形网格 -> 可求交曲面。

求交采用固定步进采样 + 二分细化，结果只依赖网格内容与光线参数，
与网格块遍历顺序无关。越界、无解、退化网格均返回 E_GEOM。
"""
from __future__ import annotations

import numpy as np

from .errors import E_GEOM

M_MARCH = 1024      # 步进采样数（固定，保证确定性）
N_BISECT = 60       # 二分迭代次数


class HeightField:
    """规则网格高度场（面形误差）+ 解析名义抛物面。

    网格只存干涉仪导出的面形误差；名义抛物面 z=r^2/(4f) 解析叠加，
    避免名义形引入插值误差。
    """

    def __init__(self, grid: np.ndarray, radius: float, focal_length: float = 4.0):
        self.grid = np.asarray(grid, dtype=np.float64)
        self.n = self.grid.shape[0]
        self.radius = float(radius)
        self.focal_length = float(focal_length)
        self.degenerate = (
            self.grid.ndim != 2
            or self.grid.shape[0] != self.grid.shape[1]
            or self.n < 2
            or not np.all(np.isfinite(self.grid))
        )
        if not self.degenerate:
            g = np.linspace(-self.radius, self.radius, self.n)
            self.coords = g
            self.h = g[1] - g[0]
            self.z_min = float(self.grid.min())
            self.z_max = float(self.grid.max()) + radius ** 2 / (4 * self.focal_length)
            # 角点梯度（中心差分），用于法线插值
            self.gx = np.zeros_like(self.grid)
            self.gy = np.zeros_like(self.grid)
            self.gx[:, 1:-1] = (self.grid[:, 2:] - self.grid[:, :-2]) / (2 * self.h)
            self.gx[:, 0] = (self.grid[:, 1] - self.grid[:, 0]) / self.h
            self.gx[:, -1] = (self.grid[:, -1] - self.grid[:, -2]) / self.h
            self.gy[1:-1, :] = (self.grid[2:, :] - self.grid[:-2, :]) / (2 * self.h)
            self.gy[0, :] = (self.grid[1, :] - self.grid[0, :]) / self.h
            self.gy[-1, :] = (self.grid[-1, :] - self.grid[-2, :]) / self.h

    def _bilinear(self, table, x, y):
        """向量化双线性插值；越界返回 nan，并返回越界掩码。"""
        fx = (x - self.coords[0]) / self.h
        fy = (y - self.coords[0]) / self.h
        inside = (fx >= 0) & (fy >= 0) & (fx <= self.n - 1) & (fy <= self.n - 1)
        fx = np.clip(fx, 0, self.n - 1 - 1e-12)
        fy = np.clip(fy, 0, self.n - 1 - 1e-12)
        i0 = np.floor(fx).astype(np.int64)
        j0 = np.floor(fy).astype(np.int64)
        tx = fx - i0
        ty = fy - j0
        i1 = np.minimum(i0 + 1, self.n - 1)
        j1 = np.minimum(j0 + 1, self.n - 1)
        v00 = table[j0, i0]
        v01 = table[j0, i1]
        v10 = table[j1, i0]
        v11 = table[j1, i1]
        v = ((1 - tx) * (1 - ty) * v00 + tx * (1 - ty) * v01
             + (1 - tx) * ty * v10 + tx * ty * v11)
        return np.where(inside, v, np.nan), inside

    def _nominal(self, x, y):
        return (x ** 2 + y ** 2) / (4.0 * self.focal_length)

    def z_at(self, x, y):
        v, inside = self._bilinear(self.grid, x, y)
        return np.where(inside, v + self._nominal(x, y), np.nan), inside

    def normal_at(self, x, y):
        """角点梯度双线性插值 + 名义形解析梯度 -> 单位法线。"""
        gx, _ = self._bilinear(self.gx, x, y)
        gy, _ = self._bilinear(self.gy, x, y)
        gx = gx + x / (2 * self.focal_length)
        gy = gy + y / (2 * self.focal_length)
        n = np.stack([-gx, -gy, np.ones_like(gx)], axis=-1)
        return n / np.linalg.norm(n, axis=-1, keepdims=True)

    def total_z_grid(self):
        """总面形网格（名义 + 误差），用于渲染。"""
        g = self.coords
        gx, gy = np.meshgrid(g, g)
        return self.grid + self._nominal(gx, gy)

    def cell_of(self, x, y):
        """返回点所在网格单元 (i, j)，越界返回 (-1, -1)。"""
        if not (self.coords[0] - 1e-12 <= x <= self.coords[-1] + 1e-12
                and self.coords[0] - 1e-12 <= y <= self.coords[-1] + 1e-12):
            return (-1, -1)
        i = int((x - self.coords[0]) / self.h)
        j = int((y - self.coords[0]) / self.h)
        i = min(max(i, 0), self.n - 2)
        j = min(max(j, 0), self.n - 2)
        return (i, j)

    def intersect(self, origins, dirs):
        """批量光线求交。

        返回 (t, points, errs)，errs 为 None 或 (code, reason) 的逐光线列表。
        """
        n_rays = origins.shape[0]
        t_out = np.full(n_rays, np.nan)
        pts = np.full((n_rays, 3), np.nan)
        errs = [None] * n_rays

        if self.degenerate:
            for k in range(n_rays):
                errs[k] = (E_GEOM, "退化网格（维度异常或含非有限值）")
            return t_out, pts, errs

        dz = dirs[:, 2]
        downward = dz < -1e-12
        tmax = np.where(downward,
                        (origins[:, 2] - (self.z_min - 0.01))
                        / np.where(downward, -dz, 1.0),
                        0.0)
        s = np.linspace(0.0, 1.0, M_MARCH)[None, :]
        ts = s * tmax[:, None]
        xs = origins[:, 0:1] + ts * dirs[:, 0:1]
        ys = origins[:, 1:2] + ts * dirs[:, 1:2]
        zs = origins[:, 2:3] + ts * dirs[:, 2:3]
        zsurf, inside = self.z_at(xs, ys)
        h = zs - zsurf  # >0 在曲面上方；nan 表示越界

        below = np.where(inside, h < 0, False)
        outside = ~inside
        first_below = np.where(below.any(axis=1),
                               np.argmax(below, axis=1), M_MARCH)
        first_outside = np.where(outside.any(axis=1),
                                 np.argmax(outside, axis=1), M_MARCH)

        idx = np.arange(n_rays)
        escaped = first_outside < first_below
        no_sol = (~escaped) & (first_below == M_MARCH)
        valid = (~escaped) & (~no_sol) & downward
        bad_dir = ~downward

        for k in idx[bad_dir]:
            errs[k] = (E_GEOM, "光线方向不朝向镜面 (dz>=0)")
        for k in idx[escaped & ~bad_dir]:
            errs[k] = (E_GEOM, "光线在镜面边缘逃逸（越出网格口径）")
        for k in idx[no_sol & ~bad_dir]:
            errs[k] = (E_GEOM, "求交无解（光线未到达曲面）")

        kv = idx[valid]
        if kv.size:
            lo = ts[kv, first_below[valid] - 1]
            hi = ts[kv, first_below[valid]]
            o = origins[kv]
            d = dirs[kv]
            for _ in range(N_BISECT):
                mid = 0.5 * (lo + hi)
                mx = o[:, 0] + mid * d[:, 0]
                my = o[:, 1] + mid * d[:, 1]
                mz = o[:, 2] + mid * d[:, 2]
                zv, _ = self.z_at(mx, my)
                above = (mz - zv) > 0
                lo = np.where(above, mid, lo)
                hi = np.where(above, hi, mid)
            t_hit = 0.5 * (lo + hi)
            t_out[kv] = t_hit
            pts[kv] = o + t_hit[:, None] * d
        return t_out, pts, errs
