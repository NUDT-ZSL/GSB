"""Cross-view consistency attribution and suspicious-view evidence.

Pixel rays of the three views are back-projected onto the relief surface
through the per-view surface-point index maps (built from the camera
poses at render time), so pixels observing the same surface point are
paired by surface-point index.  Shadow directions are lifted to world
space with the camera poses before being compared.

For every view we track two observation sets:
  * model    - from the relit (synthesised) images,
  * acquired - from the physically acquired images.
The attribution table reports, per view pair, the shadow-direction angle
and highlight-centroid offset for both sets plus their discrepancy.
Specular highlight slide along the relief is physical, so a raw offset
is not an error; the suspicious criteria fire on the discrepancy
between model and acquisition, which isolates derivation/synthesis
problems from the lighting configuration itself.
"""

import itertools
import json

import numpy as np

from .geometry import image_dir_to_world
from .metrics import highlight_centroid, luminance, shadow_direction

MEAN_NORMAL = np.array([0.0, 0.0, 1.0])


def _observe(img, vd):
    lum = luminance(img) if img.ndim == 3 else img
    mask = vd["mask"]
    sd_img = shadow_direction(lum, mask)
    w = image_dir_to_world(vd["camera"], sd_img[0], sd_img[1])
    w = w - (w @ MEAN_NORMAL) * MEAN_NORMAL
    n = np.linalg.norm(w)
    sd_world = w / n if n > 1e-9 else w
    hc = highlight_centroid(lum, mask)
    hx, hy = int(round(hc[0])), int(round(hc[1]))
    hc_idx = int(vd["index_map"][hy, hx])
    return {
        "lum": lum,
        "shadow_dir_img": sd_img,
        "shadow_dir_world": sd_world,
        "highlight_xy": hc,
        "highlight_point_index": hc_idx,
        "highlight_point_pos": vd["points"][hc_idx],
    }


def view_observations(view_data):
    """Per-view model/acquired observations used by the cross checks."""
    return {name: {"model": _observe(vd["relit"], vd),
                   "acquired": _observe(vd["acquired"], vd)}
            for name, vd in view_data.items()}


def _lum_by_index(img, vd):
    lut = np.full(vd["points"].shape[0], np.nan)
    idx = vd["index_map"][vd["mask"]]
    lut[idx] = luminance(img)[vd["mask"]]
    return lut


def _angle_deg(a, b):
    cos = float(np.clip(a @ b, -1.0, 1.0))
    return float(np.degrees(np.arccos(cos)))


def cross_view(view_data, obs):
    """Attribution table rows + coverage report."""
    names = list(view_data)
    luts = {n: _lum_by_index(view_data[n]["relit"], view_data[n])
            for n in names}
    visible = {n: ~np.isnan(luts[n]) for n in names}
    rows = []
    for a, b in itertools.combinations(names, 2):
        row = {"pair": f"{a}-{b}"}
        for kind in ("model", "acquired"):
            da = obs[a][kind]["shadow_dir_world"]
            db = obs[b][kind]["shadow_dir_world"]
            row[f"shadow_angle_{kind}_deg"] = _angle_deg(da, db)
            row[f"highlight_offset_{kind}_m"] = float(np.linalg.norm(
                obs[a][kind]["highlight_point_pos"]
                - obs[b][kind]["highlight_point_pos"]))
        row["shadow_angle_discrepancy_deg"] = abs(
            row["shadow_angle_model_deg"] - row["shadow_angle_acquired_deg"])
        row["highlight_offset_discrepancy_m"] = abs(
            row["highlight_offset_model_m"]
            - row["highlight_offset_acquired_m"])
        common = visible[a] & visible[b]
        n_common = int(common.sum())
        denom = int(min(visible[a].sum(), visible[b].sum()))
        row["coverage"] = n_common / max(denom, 1)
        row["n_common_points"] = n_common
        if n_common:
            la = luts[a][common]
            lb = luts[b][common]
            la = la / max(la.mean(), 1e-9)
            lb = lb / max(lb.mean(), 1e-9)
            row["mean_point_brightness_diff"] = float(np.mean(np.abs(la - lb)))
        else:
            row["mean_point_brightness_diff"] = float("nan")
        row["highlight_point_indices"] = [
            obs[a]["model"]["highlight_point_index"],
            obs[b]["model"]["highlight_point_index"],
            obs[a]["acquired"]["highlight_point_index"],
            obs[b]["acquired"]["highlight_point_index"],
        ]
        rows.append(row)
    # Surface points with insufficient pairing coverage (visible in fewer
    # than two views) are listed explicitly, never dropped silently.
    count = sum(visible[n].astype(np.int64) for n in names)
    seen = count > 0
    insufficient = np.nonzero(seen & (count < 2))[0]
    coverage_report = {
        "n_surface_points": int(seen.sum()),
        "n_fully_paired": int((count >= 2).sum()),
        "n_insufficient": int(insufficient.size),
        "insufficient_indices": insufficient.tolist(),
    }
    return rows, coverage_report


def suspicious_views(pair_rows, view_data, light_tables, obs,
                     shadow_disc_thr=15.0, highlight_disc_thr=0.02):
    """Suspicious-view evidence: a view is blamed when both pairs
    involving it exceed a discrepancy threshold."""
    exceed = {name: {"shadow": [], "highlight": []} for name in view_data}
    for row in pair_rows:
        a, b = row["pair"].split("-")
        if row["shadow_angle_discrepancy_deg"] > shadow_disc_thr:
            for v in (a, b):
                exceed[v]["shadow"].append(row)
        if row["highlight_offset_discrepancy_m"] > highlight_disc_thr:
            for v in (a, b):
                exceed[v]["highlight"].append(row)
    evidence = []
    for view, kinds in exceed.items():
        for criterion, rows in kinds.items():
            if len(rows) < 2:
                continue
            if criterion == "shadow":
                value = max(r["shadow_angle_discrepancy_deg"] for r in rows)
                thr = shadow_disc_thr
                name = "shadow_angle_discrepancy_deg"
            else:
                value = max(r["highlight_offset_discrepancy_m"] for r in rows)
                thr = highlight_disc_thr
                name = "highlight_offset_discrepancy_m"
            idxs = sorted({i for r in rows
                           for i in r["highlight_point_indices"]})
            evidence.append({
                "view": view,
                "criterion": name,
                "value": value,
                "threshold": thr,
                "point_indices": idxs,
                "lamps": light_tables[view],
                "shadow_dir_img_model":
                    obs[view]["model"]["shadow_dir_img"].tolist(),
                "shadow_dir_img_acquired":
                    obs[view]["acquired"]["shadow_dir_img"].tolist(),
            })
    return evidence


def evidence_to_json(ev):
    return json.dumps(ev, ensure_ascii=False, sort_keys=True)
