"""逐三角形切线基构建与 UV 退化标记（要求 2）。

对每个三角形由位置差分与逐顶点 UV 差分求解原始切线/副法线:

    det_uv = duv1.x*duv2.y - duv2.x*duv1.y
    T_raw  = (e1*duv2.y - e2*duv1.y) / det_uv
    B_raw  = (e2*duv1.x - e1*duv2.x) / det_uv

再以该三角形三个顶点平滑法线的平均（三角形平滑法线 ``N_tri``）做
Gram-Schmidt 正交化，输出右手/左手朝向均可辨的 ``(T, B, N)`` 与
行列式 ``det(T,B,N)``：正常 UV 绕序为 +1，UV 镜像导致的翻转保留为 -1。
UV 差分零或接近奇异时只输出标记与安全兜底基，绝不产生 NaN。
"""
from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np

from . import config
from .meshutil import face_normals, normalize_rows


@dataclass
class TangentBases:
    component: str
    T: np.ndarray          # (m,3) 切线（单位）
    B: np.ndarray          # (m,3) 副法线（单位）
    Ntri: np.ndarray       # (m,3) 三角形平滑法线（单位）
    det: np.ndarray        # (m,) det([T,B,N])，±1 附近
    valid: np.ndarray      # (m,) UV/位置差分是否正常
    det_uv: np.ndarray     # (m,) UV 雅可比行列式
    uv_sine: np.ndarray    # (m,) UV 两边夹角正弦
    markers: list[dict] = field(default_factory=list)

    def as_dict(self) -> dict:
        return dict(T=self.T, B=self.B, Ntri=self.Ntri, det=self.det,
                    valid=self.valid, det_uv=self.det_uv, uv_sine=self.uv_sine)


def _safe_orthonormal_to(n: np.ndarray, hint: np.ndarray | None = None) -> np.ndarray:
    """构造垂直于 n 的单位向量（优先用 hint 投影）。"""
    if hint is not None:
        t = hint - n * float(np.dot(hint, n))
        if np.linalg.norm(t) > 1e-8:
            return t / np.linalg.norm(t)
    candidates = [np.array([1.0, 0.0, 0.0]), np.array([0.0, 1.0, 0.0]),
                  np.array([0.0, 0.0, 1.0])]
    for axis in candidates:
        t = axis - n * float(np.dot(axis, n))
        if np.linalg.norm(t) > 1e-8:
            return t / np.linalg.norm(t)
    return np.array([1.0, 0.0, 0.0])


def build_triangle_bases(comp, N_vertex: np.ndarray,
                         singular_sine: float = config.UV_SINGULAR_SINE
                         ) -> TangentBases:
    """为一个构件的全部三角形构建切线基。``N_vertex`` 为该构件逐顶点平滑法线。"""
    V, F, UV = comp.V, comp.F, comp.UV
    m = len(F)
    T = np.zeros((m, 3), dtype=np.float64)
    B = np.zeros((m, 3), dtype=np.float64)
    Ntri = np.zeros((m, 3), dtype=np.float64)
    det = np.ones(m, dtype=np.float64)
    valid = np.ones(m, dtype=bool)
    det_uv_arr = np.zeros(m, dtype=np.float64)
    uv_sine_arr = np.zeros(m, dtype=np.float64)
    markers: list[dict] = []

    fn = face_normals(V, F)

    for ti, (a, b, c) in enumerate(F):
        p0, p1, p2 = V[a], V[b], V[c]
        uv0, uv1, uv2 = UV[a], UV[b], UV[c]
        e1 = p1 - p0
        e2 = p2 - p0
        duv1 = uv1 - uv0
        duv2 = uv2 - uv0
        det_uv = float(duv1[0] * duv2[1] - duv2[0] * duv1[1])
        len_u = float(np.linalg.norm(duv1))
        len_v = float(np.linalg.norm(duv2))
        uv_sine = abs(det_uv) / (len_u * len_v + 1e-18)
        det_uv_arr[ti] = det_uv
        uv_sine_arr[ti] = uv_sine

        # 三角形平滑法线：三顶点平滑法线平均；退化时回退几何面法线
        n_smooth_sum = N_vertex[a] + N_vertex[b] + N_vertex[c]
        if np.linalg.norm(n_smooth_sum) > 1e-8:
            n_tri = n_smooth_sum / np.linalg.norm(n_smooth_sum)
            n_source = "vertex_smooth_avg"
        else:
            face_n = fn[ti]
            n_tri = face_n / max(np.linalg.norm(face_n), 1e-12)
            n_source = "face_geometric_fallback"
        Ntri[ti] = n_tri

        pos_degenerate = float(np.linalg.norm(fn[ti])) < 1e-12
        uv_degenerate = abs(det_uv) <= 1e-12
        uv_near = (not uv_degenerate) and uv_sine < singular_sine

        reasons = []
        if pos_degenerate:
            reasons.append("position_degenerate")
        if uv_degenerate:
            reasons.append("uv_degenerate")
        elif uv_near:
            reasons.append("uv_near_singular")
        if n_source == "face_geometric_fallback":
            reasons.append("smooth_normal_fallback_face")

        if reasons:
            markers.append({
                "component": comp.cid, "triangle_local": int(ti),
                "reasons": ";".join(reasons),
                "det_uv": det_uv, "uv_sine": uv_sine,
                "uv_edge1_len": len_u, "uv_edge2_len": len_v,
            })

        if uv_degenerate or pos_degenerate:
            # 安全兜底基：以位置边投影构造 T，B = N×T（恒为右手系），不产生 NaN
            valid[ti] = False
            t_fb = _safe_orthonormal_to(n_tri, e1 if not pos_degenerate else None)
            b_fb = np.cross(n_tri, t_fb)
            b_fb = b_fb / max(np.linalg.norm(b_fb), 1e-12)
            T[ti] = t_fb
            B[ti] = b_fb
            det[ti] = float(np.dot(t_fb, np.cross(b_fb, n_tri)))
            continue

        if uv_near:
            # 近奇异仍尝试求解，但标记保留；若数值不稳则走兜底
            valid[ti] = False

        # 标准 UV-位置差分求解: T_raw = (e1*duv2.y - e2*duv1.y)/det_uv
        t_raw = (e1 * duv2[1] - e2 * duv1[1]) / det_uv
        b_raw = (e2 * duv1[0] - e1 * duv2[0]) / det_uv

        t_proj = t_raw - n_tri * float(np.dot(t_raw, n_tri))
        if np.linalg.norm(t_proj) < 1e-8:
            reasons.append("tangent_gs_fallback")
            markers.append({"component": comp.cid, "triangle_local": int(ti),
                            "reasons": "tangent_gs_fallback", "det_uv": det_uv,
                            "uv_sine": uv_sine, "uv_edge1_len": len_u,
                            "uv_edge2_len": len_v})
            t_orth = _safe_orthonormal_to(n_tri, e1)
        else:
            t_orth = t_proj / np.linalg.norm(t_proj)

        b_proj = (b_raw - n_tri * float(np.dot(b_raw, n_tri))
                  - t_orth * float(np.dot(b_raw, t_orth)))
        if np.linalg.norm(b_proj) < 1e-8:
            reasons.append("binormal_gs_fallback")
            markers.append({"component": comp.cid, "triangle_local": int(ti),
                            "reasons": "binormal_gs_fallback", "det_uv": det_uv,
                            "uv_sine": uv_sine, "uv_edge1_len": len_u,
                            "uv_edge2_len": len_v})
            b_orth = np.cross(n_tri, t_orth)
            b_orth = b_orth / max(np.linalg.norm(b_orth), 1e-12)
        else:
            b_orth = b_proj / np.linalg.norm(b_proj)

        T[ti] = t_orth
        B[ti] = b_orth
        det[ti] = float(np.dot(t_orth, np.cross(b_orth, n_tri)))

    # 数值安全网：任何非有限值都替换为兜底基
    bad = ~(np.all(np.isfinite(T), axis=1) & np.all(np.isfinite(B), axis=1)
             & np.all(np.isfinite(Ntri), axis=1))
    for ti in np.where(bad)[0]:
        n = Ntri[ti] if np.isfinite(Ntri[ti]).all() else np.array([0., 0., 1.])
        n = n / max(np.linalg.norm(n), 1e-12)
        t = _safe_orthonormal_to(n)
        b = np.cross(n, t)
        T[ti], B[ti], Ntri[ti] = t, b / np.linalg.norm(b), n
        det[ti] = 1.0
        valid[ti] = False
        markers.append({"component": comp.cid, "triangle_local": int(ti),
                        "reasons": "nonfinite_safety_fallback", "det_uv": det_uv_arr[ti],
                        "uv_sine": uv_sine_arr[ti], "uv_edge1_len": 0.0,
                        "uv_edge2_len": 0.0})

    return TangentBases(component=comp.cid, T=T, B=B, Ntri=Ntri, det=det,
                       valid=valid, det_uv=det_uv_arr, uv_sine=uv_sine_arr,
                       markers=markers)
