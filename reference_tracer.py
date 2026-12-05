#!/usr/bin/env python3
"""独立参考路径追踪器（仅依赖 NumPy 和标准库）。

该脚本不导入 gsb_render 包，使用单独编写的场景解析、求交和路径追踪实现，
用于与 gsb_render 主核验器在相同场景与采样配置下交叉比对。
"""
from __future__ import annotations

import argparse
import json
import math
from pathlib import Path
from typing import Any

import numpy as np

LUM = np.array([0.2126, 0.7152, 0.0722])


def normalize(v: np.ndarray, axis: int = -1) -> np.ndarray:
    v = np.asarray(v, dtype=float)
    return v / np.maximum(np.linalg.norm(v, axis=axis, keepdims=True), 1e-12)


def frame(n: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    n = normalize(n)
    ref = np.zeros_like(n)
    ref[..., 2] = 1.0
    mask = np.abs(n[..., 2]) > 0.92
    ref[mask, 0] = 1.0
    ref[mask, 2] = 0.0
    t = normalize(np.cross(ref, n))
    b = normalize(np.cross(n, t))
    return t, b


def camera_rays(cam: dict[str, Any], width: int, height: int) -> tuple[np.ndarray, np.ndarray]:
    pos = np.asarray(cam["position"], float)
    target = np.asarray(cam["target"], float)
    f = normalize(target - pos)
    up = np.array([0.0, 0.0, 1.0])
    right = normalize(np.cross(f, up))
    cup = normalize(np.cross(right, f))
    tan_v = math.tan(math.radians(float(cam.get("fov_deg", 50))) / 2)
    tan_h = tan_v * width / height
    u = (np.arange(width) + 0.5) / width * 2 - 1
    v = 1 - (np.arange(height) + 0.5) / height * 2
    uu, vv = np.meshgrid(u, v, indexing="xy")
    d = normalize((f[None, None] + uu[..., None] * tan_h * right + vv[..., None] * tan_v * cup).reshape(-1, 3))
    o = np.repeat(pos[None], width * height, axis=0)
    return o, d


class ReferenceScene:
    def __init__(self, data: dict[str, Any]):
        self.data = data
        self.materials = data["materials"]
        self.mat_names = list(self.materials)
        self.mat_index = {name: i for i, name in enumerate(self.mat_names)}
        self.lights = data["lights"]
        self.triangles = np.zeros((0, 3, 3))
        self.tri_mat = np.zeros(0, int)
        self.tri_emit = np.zeros((0, 3))
        self.heightfields: list[dict[str, Any]] = []
        self.spheres: list[dict[str, Any]] = []
        self._build()

    def _add_tris(self, tris: np.ndarray, mat: str | None, emit: np.ndarray | None = None) -> None:
        tris = np.asarray(tris, float).reshape(-1, 3, 3)
        self.triangles = np.concatenate([self.triangles, tris]) if len(self.triangles) else tris
        idx = self.mat_index.get(mat, -1) if mat else -1
        self.tri_mat = np.concatenate([self.tri_mat, np.full(len(tris), idx, int)])
        em = np.zeros((len(tris), 3)) if emit is None else np.repeat(np.asarray(emit, float)[None], len(tris), 0)
        self.tri_emit = np.concatenate([self.tri_emit, em], axis=0)

    def _build(self) -> None:
        for p in self.data["primitives"]:
            if p["kind"] == "triangle_mesh":
                self._add_tris(p["triangles"], p.get("material"))
            elif p["kind"] == "quad":
                v = np.asarray(p["vertices"], float)
                self._add_tris(np.stack([v[[0, 1, 2]], v[[0, 2, 3]]]), p.get("material"))
            elif p["kind"] == "heightfield":
                h = np.asarray(p["heights"], float)
                xmin, ymin, xmax, ymax = p["bounds"]
                dy = (ymax - ymin) / (h.shape[0] - 1)
                dx = (xmax - xmin) / (h.shape[1] - 1)
                gy, gx = np.gradient(h, dy, dx)
                hf = dict(p)
                hf["gx"], hf["gy"] = gx, gy
                self.heightfields.append(hf)
            elif p["kind"] == "sphere":
                self.spheres.append({"center": np.asarray(p["center"], float), "radius": float(p["radius"]), "emit": np.zeros(3)})

        for light in self.lights:
            if light["type"] == "area":
                c = np.asarray(light["position"], float)
                hu = np.asarray(light["half_u"], float)
                hv = np.asarray(light["half_v"], float)
                corners = np.array([c - hu - hv, c + hu - hv, c + hu + hv, c - hu + hv])
                self._add_tris(np.stack([corners[[0, 1, 2]], corners[[0, 2, 3]]]), None, light["radiance"])
            else:
                self.spheres.append({
                    "center": np.asarray(light["position"], float),
                    "radius": float(light["radius"]),
                    "emit": np.asarray(light["radiance"], float),
                })

    def height_hit(self, o: np.ndarray, d: np.ndarray, hf: dict[str, Any]) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
        n = len(o)
        inf = np.full(n, np.inf)
        pts = np.zeros((n, 3))
        nrm = np.zeros((n, 3))
        xmin, ymin, xmax, ymax = hf["bounds"]
        h = np.asarray(hf["heights"], float)
        nx, ny = h.shape[1], h.shape[0]
        dx = (xmax - xmin) / (nx - 1)
        dy = (ymax - ymin) / (ny - 1)
        dz = d[:, 2]
        t = np.where(np.abs(dz) > 1e-8, (float(h.mean()) - o[:, 2]) / np.where(np.abs(dz) > 1e-8, dz, 1), 0)
        for _ in range(10):
            p = o + d * t[:, None]
            fx = np.clip((p[:, 0] - xmin) / dx, 0, nx - 1 + 1e-9)
            fy = np.clip((p[:, 1] - ymin) / dy, 0, ny - 1 + 1e-9)
            ix, iy = np.floor(fx).astype(int), np.floor(fy).astype(int)
            ix1, iy1 = np.minimum(ix + 1, nx - 1), np.minimum(iy + 1, ny - 1)
            tx, ty = fx - ix, fy - iy
            def bilin(field: np.ndarray) -> np.ndarray:
                return (field[iy, ix] * (1 - tx) + field[iy, ix1] * tx) * (1 - ty) + (field[iy1, ix] * (1 - tx) + field[iy1, ix1] * tx) * ty
            hh = bilin(h)
            t_new = np.where(np.abs(dz) > 1e-8, (hh - o[:, 2]) / np.where(np.abs(dz) > 1e-8, dz, 1), t)
            t = 0.5 * t + 0.5 * t_new
        p = o + d * t[:, None]
        fx = np.clip((p[:, 0] - xmin) / dx, 0, nx - 1 + 1e-9)
        fy = np.clip((p[:, 1] - ymin) / dy, 0, ny - 1 + 1e-9)
        ix, iy = np.floor(fx).astype(int), np.floor(fy).astype(int)
        ix1, iy1 = np.minimum(ix + 1, nx - 1), np.minimum(iy + 1, ny - 1)
        tx, ty = fx - ix, fy - iy
        def bilin2(field: np.ndarray) -> np.ndarray:
            return (field[iy, ix] * (1 - tx) + field[iy, ix1] * tx) * (1 - ty) + (field[iy1, ix] * (1 - tx) + field[iy1, ix1] * tx) * ty
        gx, gy = bilin2(hf["gx"]), bilin2(hf["gy"])
        ok = (p[:, 0] >= xmin - 1e-4) & (p[:, 0] <= xmax + 1e-4) & (p[:, 1] >= ymin - 1e-4) & (p[:, 1] <= ymax + 1e-4)
        ok &= (np.abs(p[:, 2] - bilin2(h)) < 2e-3) & (t > 1e-5)
        nrm_h = normalize(np.stack([-gx, -gy, np.ones(n)], 1))
        flip = np.sum(nrm_h * d, 1) > 0
        nrm_h[flip] = -nrm_h[flip]
        inf[ok] = t[ok]
        pts[ok] = p[ok]
        nrm[ok] = nrm_h[ok]
        return inf, pts, nrm

    def intersect(self, o: np.ndarray, d: np.ndarray) -> dict[str, np.ndarray]:
        n = len(o)
        best_t = np.full(n, np.inf)
        best_p = np.zeros((n, 3))
        best_n = np.zeros((n, 3))
        best_mat = np.full(n, -1, int)
        best_emit = np.zeros((n, 3))
        for start in range(0, n, 4096):
            sl = slice(start, min(start + 4096, n))
            oo, dd = o[sl], normalize(d[sl])
            nc = len(oo)
            lt = np.full(nc, np.inf)
            lp = np.zeros((nc, 3))
            ln = np.zeros((nc, 3))
            lm = np.full(nc, -1, int)
            le = np.zeros((nc, 3))
            for t0 in range(0, len(self.triangles), 32):
                tr = self.triangles[t0:t0 + 32]
                c = len(tr)
                e1 = tr[:, 1] - tr[:, 0]
                e2 = tr[:, 2] - tr[:, 0]
                pv = np.cross(dd[None], e2[:, None])
                det = np.einsum("cnj,cnj->cn", e1[:, None], pv)
                safe_det = np.where(np.abs(det) > 1e-12, det, 1.0e-12)
                tv = oo[None] - tr[:, 0][:, None]
                u = np.einsum("cnj,cnj->cn", tv, pv) / safe_det
                qv = np.cross(tv, e1[:, None])
                v = np.einsum("cnj,cnj->cn", dd[None], qv) / safe_det
                tt = np.einsum("cnj,cnj->cn", e2[:, None], qv) / safe_det
                valid = (np.abs(det) > 1e-12) & (u >= -1e-5) & (u <= 1 + 1e-5) & (v >= -1e-5) & (u + v <= 1 + 1e-5) & (tt > 1e-5)
                masked = np.where(valid, tt, np.inf)
                ct = masked.min(0)
                upd = np.isfinite(ct) & (ct < lt)
                idx = np.nonzero(upd)[0]
                if len(idx):
                    ti = np.argmin(masked[:, idx], 0)
                    gi = t0 + ti
                    pt = oo[idx] + dd[idx] * ct[idx][:, None]
                    nn = normalize(np.cross(e1[ti], e2[ti]))
                    flip = np.sum(nn * dd[idx], 1) > 0
                    nn[flip] = -nn[flip]
                    lt[idx] = ct[idx]
                    lp[idx] = pt
                    ln[idx] = nn
                    lm[idx] = self.tri_mat[gi]
                    le[idx] = self.tri_emit[gi]
            for hf in self.heightfields:
                ht, hp, hn = self.height_hit(oo, dd, hf)
                upd = np.isfinite(ht) & (ht < lt)
                idx = np.nonzero(upd)[0]
                if len(idx):
                    lt[idx], lp[idx], ln[idx] = ht[idx], hp[idx], hn[idx]
                    lm[idx] = self.mat_index.get(hf["material"], -1)
            for sp in self.spheres:
                oc = oo - sp["center"]
                b = np.sum(oc * dd, 1)
                disc = b * b - (np.sum(oc * oc, 1) - sp["radius"] ** 2)
                t = -b - np.sqrt(np.maximum(disc, 0))
                ok = (disc >= 0) & (t > 1e-5) & (t < lt)
                idx = np.nonzero(ok)[0]
                if len(idx):
                    lt[idx] = t[idx]
                    lp[idx] = oo[idx] + dd[idx] * t[idx][:, None]
                    nn = normalize(lp[idx] - sp["center"])
                    flip = np.sum(nn * dd[idx], 1) > 0
                    nn[flip] = -nn[flip]
                    ln[idx] = nn
                    lm[idx] = -1
                    le[idx] = sp["emit"]
            gi = np.arange(start, start + nc)
            best_t[gi] = np.where(np.isfinite(lt), lt, best_t[gi])
            best_p[gi] = np.where(np.isfinite(lt)[:, None], lp, best_p[gi])
            best_n[gi] = np.where(np.isfinite(lt)[:, None], ln, best_n[gi])
            best_mat[gi] = np.where(np.isfinite(lt), lm, best_mat[gi])
            best_emit[gi] = np.where(np.isfinite(lt)[:, None], le, best_emit[gi])
        return {"t": best_t, "hit": np.isfinite(best_t), "p": best_p, "n": best_n, "mat": best_mat, "emit": best_emit}


def sample_bsdf(ref: ReferenceScene, mat_idx: np.ndarray, d: np.ndarray, n: np.ndarray, rng: np.random.Generator) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    n_count = len(d)
    wi = np.zeros((n_count, 3))
    pdf = np.zeros(n_count)
    energy = np.zeros((n_count, 3))
    for mi in np.unique(mat_idx[mat_idx >= 0]):
        mask = mat_idx == mi
        mat = ref.materials[ref.mat_names[int(mi)]]
        dd, nn = d[mask], normalize(n[mask])
        r1, r2 = rng.random(mask.sum()), rng.random(mask.sum())
        if str(mat.get("type", "diffuse")).lower() in {"dielectric", "glass", "water"}:
            ior = float(mat.get("ior", 1.5))
            rough = max(float(mat.get("roughness", 0.02)), 0.002)
            cos_i = np.clip(-np.sum(dd * nn, 1), 0, 1)
            f0 = ((1 - ior) / (1 + ior)) ** 2
            fres = f0 + (1 - f0) * (1 - cos_i) ** 5
            r_axis = normalize(dd - 2 * np.sum(dd * nn, 1, keepdims=True) * nn)
            eta = 1 / ior
            k = 1 - eta * eta * (1 - cos_i ** 2)
            t_axis = normalize(eta * dd + (eta * cos_i - np.sqrt(np.maximum(k, 0)))[:, None] * nn)
            use_r = rng.random(mask.sum()) < fres
            axis = np.where(use_r[:, None], r_axis, t_axis)
            k_exp = max(2.0, 1.0 / rough ** 2)
            z = np.power(np.clip(r2, 1e-12, 1), 1 / (k_exp + 1))
            rad = np.sqrt(np.maximum(1 - z * z, 0))
            phi = 2 * np.pi * r1
            tg, bt = frame(axis)
            w = normalize(z[:, None] * axis + rad[:, None] * (np.cos(phi)[:, None] * tg + np.sin(phi)[:, None] * bt))
            p_r = (k_exp + 1) / (2 * np.pi) * np.power(np.maximum(np.sum(w * r_axis, 1), 0), k_exp)
            p_t = (k_exp + 1) / (2 * np.pi) * np.power(np.maximum(np.sum(w * t_axis, 1), 0), k_exp)
            p = fres * p_r + (1 - fres) * p_t
            col = np.asarray(mat.get("base_color", [1, 1, 1]), float)
            e = col[None] * (fres * p_r + (1 - fres) * float(mat.get("transmission", 1)) * p_t)[:, None]
        else:
            cos_t = np.sqrt(np.clip(1 - r2, 0, 1))
            sin_t = np.sqrt(np.clip(r2, 0, 1))
            phi = 2 * np.pi * r1
            tg, bt = frame(nn)
            w = normalize(cos_t[:, None] * nn + sin_t[:, None] * (np.cos(phi)[:, None] * tg + np.sin(phi)[:, None] * bt))
            p = np.maximum(np.sum(w * nn, 1), 0) / np.pi
            albedo = np.asarray(mat.get("albedo", [0.8, 0.8, 0.8]), float)
            e = (albedo[None, :] / np.pi) * np.maximum(np.sum(w * nn, 1), 0)[:, None]
        wi[mask] = w
        pdf[mask] = p
        energy[mask] = e
    return wi, np.maximum(pdf, 1e-12), energy


def render_view(ref: ReferenceScene, camera: dict[str, Any], config: dict[str, Any], seed: int) -> dict[str, np.ndarray]:
    width, height = int(camera.get("width", config["width"])), int(camera.get("height", config["height"]))
    samples = int(config.get("reference_samples", config.get("samples_per_round", 32)))
    depth = int(config["max_depth"])
    o0, d0 = camera_rays(camera, width, height)
    pcount = width * height
    count = pcount * samples
    origin = np.repeat(o0, samples, 0).copy()
    direction = np.repeat(d0, samples, 0).copy()
    throughput = np.ones((count, 3))
    radiance = np.zeros((count, 3))
    alive = np.ones(count, bool)
    bounce = np.zeros(count, int)
    rng = np.random.default_rng(seed)
    background = np.asarray(ref.data.get("background_radiance", [0, 0, 0]), float)
    for _ in range(depth + 2):
        if not alive.any():
            break
        active = np.nonzero(alive)[0]
        hit = ref.intersect(origin[active], direction[active])
        ht = np.full(count, np.inf)
        hp = np.zeros((count, 3))
        hn = np.zeros((count, 3))
        hm = np.full(count, -1, int)
        he = np.zeros((count, 3))
        hf = np.zeros(count, bool)
        ht[active], hp[active], hn[active], hm[active], he[active], hf[active] = hit["t"], hit["p"], hit["n"], hit["mat"], hit["emit"], hit["hit"]
        emitter = alive & hf & (hm == -1)
        radiance[emitter] += throughput[emitter] * he[emitter]
        alive[emitter] = False
        miss = alive & ~hf
        radiance[miss] += throughput[miss] * background[None]
        alive[miss] = False
        surface = alive & hf & (hm >= 0)
        cut = surface & (bounce >= depth)
        alive[cut] = False
        scatter = np.nonzero(surface & (bounce < depth))[0]
        if len(scatter) == 0:
            continue
        wi, pdf, energy = sample_bsdf(ref, hm[scatter], direction[scatter], hn[scatter], rng)
        throughput[scatter] *= energy / pdf[:, None]
        origin[scatter] = hp[scatter] + wi * 1e-4
        direction[scatter] = wi
        bounce[scatter] += 1
    return {
        "rgb": radiance.reshape(height, width, samples, 3).mean(axis=2),
        "sample_luminance": np.sum(radiance * LUM, axis=1).reshape(height, width, samples),
        "variance": np.var(np.sum(radiance * LUM, axis=1).reshape(height, width, samples), axis=2, ddof=1),
    }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--scene", required=True)
    parser.add_argument("--config", required=True)
    parser.add_argument("--output", required=True)
    parser.add_argument("--seed", type=int, default=20261206)
    args = parser.parse_args()
    scene_data = json.loads(Path(args.scene).read_text(encoding="utf-8"))
    config = json.loads(Path(args.config).read_text(encoding="utf-8"))
    ref = ReferenceScene(scene_data)
    maps, variances, ids = [], [], []
    for index, camera in enumerate(scene_data["cameras"]):
        result = render_view(ref, camera, config, args.seed + index * 1009)
        maps.append(result["rgb"])
        variances.append(result["variance"])
        ids.append(camera.get("id", f"cam_{index}"))
        print(f"reference view {index} {ids[-1]}: mean={result['rgb'].mean():.6f} var={result['variance'].mean():.6g}")
    out = Path(args.output)
    out.parent.mkdir(parents=True, exist_ok=True)
    np.savez_compressed(
        out,
        rgb=np.stack(maps),
        variance=np.stack(variances),
        camera_ids=np.array(ids),
        seed=np.array(args.seed),
        samples=np.array(int(config.get("reference_samples", config.get("samples_per_round", 32)))),
    )
    print(f"reference map written: {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
