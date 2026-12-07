"""Normal-group brightness consistency analysis.

Surface points are bucketed into 8 normal groups (4 azimuth sectors x 2
elevation bands).  For each group the measured relit brightness is
compared with the analytic diffuse response of the group mean normal.
Groups with a clearly high deviation are traced back to the view that
contributes most pixels to the group.
"""

import numpy as np

from .metrics import luminance

N_GROUPS = 8
# Measured brightness physically contains the specular lobe while the
# analytic curve is diffuse-only, so a benign baseline gap exists; the
# flag threshold sits above it (before-plan baseline ~0.19).
DEVIATION_FLAG = 0.20


def _group_of(normals):
    az = np.arctan2(normals[..., 1], normals[..., 0])          # [-pi, pi]
    az_bin = np.floor((az + np.pi) / (np.pi / 2)).astype(int)  # 0..3
    az_bin = np.clip(az_bin, 0, 3)
    el_bin = (normals[..., 2] < 0.707).astype(int)             # 0 steep,1 grazing
    return el_bin * 4 + az_bin


def analyse(view_data, light_tables):
    """Return the normal-group consistency curve rows.

    Measured (acquired) brightness and analytic diffuse response are
    compared per group AND per view; the group deviation is the worst
    per-view gap, so a view with a wrong/missing lamp stands out.
    """
    views = list(view_data)
    meas_sum = {v: np.zeros(N_GROUPS) for v in views}
    meas_cnt = np.zeros(N_GROUPS)
    view_cnt = {name: np.zeros(N_GROUPS) for name in view_data}
    normal_sum = np.zeros((N_GROUPS, 3))
    for name, vd in view_data.items():
        nrm = vd["normal_map"][vd["mask"]]
        g = _group_of(nrm)
        lum = luminance(vd["acquired"])[vd["mask"]]
        np.add.at(meas_sum[name], g, lum)
        np.add.at(meas_cnt, g, 1)
        np.add.at(normal_sum, g, nrm)
        np.add.at(view_cnt[name], g, 1)
    # Per-view mean measured brightness per group.
    measured = {}
    for v in views:
        cnt = np.maximum(view_cnt[v], 1)
        measured[v] = meas_sum[v] / cnt
    # Per-view analytic diffuse response of the group mean normal
    # (only that view's valid lamps contribute).
    analytic = {v: np.zeros(N_GROUPS) for v in views}
    for gid in range(N_GROUPS):
        if meas_cnt[gid] == 0:
            continue
        ng = normal_sum[gid] / np.linalg.norm(normal_sum[gid])
        for v in views:
            acc = 0.0
            for lamp in light_tables[v]:
                if not lamp["valid"]:
                    continue
                l = np.asarray(lamp["direction"])
                w = float(np.mean(lamp["cct_weight"]))
                acc += lamp["lux"] * w * max(0.0, float(ng @ l))
            analytic[v][gid] = acc
    # Normalise both families of curves to [0, 1] over all group-view
    # samples so shapes (not exposure) are compared.
    all_m = np.concatenate([measured[v] for v in views])
    all_a = np.concatenate([analytic[v] for v in views])
    m_lo, m_hi = all_m.min(), all_m.max()
    a_lo, a_hi = all_a.min(), all_a.max()
    rows = []
    for gid in range(N_GROUPS):
        if meas_cnt[gid] == 0:
            continue
        top_view = max(view_cnt, key=lambda n: view_cnt[n][gid])
        devs = {}
        for v in views:
            m_n = (measured[v][gid] - m_lo) / max(m_hi - m_lo, 1e-9)
            a_n = (analytic[v][gid] - a_lo) / max(a_hi - a_lo, 1e-9)
            devs[v] = abs(m_n - a_n)
        dev_view = max(devs, key=devs.get)
        m_show = (np.mean([measured[v][gid] for v in views]) - m_lo) \
            / max(m_hi - m_lo, 1e-9)
        a_show = (np.mean([analytic[v][gid] for v in views]) - a_lo) \
            / max(a_hi - a_lo, 1e-9)
        rows.append({
            "group_id": gid,
            "n_pixels": int(meas_cnt[gid]),
            "measured": float(m_show),
            "analytic": float(a_show),
            "deviation": float(devs[dev_view]),
            "dev_view": dev_view,
            "top_view": top_view,
            "flagged": bool(devs[dev_view] > DEVIATION_FLAG),
        })
    return rows
