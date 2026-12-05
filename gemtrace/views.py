"""Diagnostic views: deterministic SVG overlay + matplotlib PNG dashboard.

The SVG embeds ``data-*`` attributes carrying the exact report facet ids,
irradiance and hotspot/gap-cell values so ``verify`` can cross-check that the
view and the reports use the same numbering and intensities.
"""
from __future__ import annotations

import html
import math
from pathlib import Path
from typing import Any

import numpy as np

from .geom import Mesh, mesh_from_dict
from .optics import normalize


# ---------------------------------------------------------------------------
# Colormap (deterministic, dependency free)
# ---------------------------------------------------------------------------

_CMAP_STOPS = [
    (0.00, (18, 22, 40)),
    (0.18, (38, 32, 96)),
    (0.38, (70, 42, 140)),
    (0.58, (150, 52, 120)),
    (0.76, (214, 96, 64)),
    (0.90, (248, 176, 64)),
    (1.00, (255, 246, 200)),
]


def irradiance_color(value: float, vmax: float) -> tuple[int, int, int]:
    if vmax <= 0 or value <= 0:
        return _CMAP_STOPS[0][1]
    t = min(1.0, max(0.0, value / vmax))
    for k in range(len(_CMAP_STOPS) - 1):
        t0, c0 = _CMAP_STOPS[k]
        t1, c1 = _CMAP_STOPS[k + 1]
        if t0 <= t <= t1:
            f = (t - t0) / max(t1 - t0, 1e-12)
            return tuple(int(round(c0[i] + (c1[i] - c0[i]) * f)) for i in range(3))  # type: ignore[return-value]
    return _CMAP_STOPS[-1][1]


def hex_color(rgb: tuple[int, int, int]) -> str:
    return "#%02x%02x%02x" % rgb


def gap_color(t: float) -> tuple[int, int, int]:
    t = min(1.0, max(0.0, t))
    return irradiance_color(0.25 + 0.75 * t, 1.0)


def _layout_hotspot_labels(items: list[dict[str, Any]], x_min: float, x_max: float,
                           y_min: float, y_max: float) -> list[dict[str, Any]]:
    """Greedy non-overlapping label placement with leader anchor points.

    Each item needs ``mx, my`` (projected marker) and ``label`` text.  Returns
    the items augmented with ``lx, ty`` (text baseline), ``box`` and leader end.
    """
    placed: list[tuple[float, float, float, float]] = []
    out: list[dict[str, Any]] = []
    for item in items:
        text = item["label"]
        width = len(text) * 7.4 + 12.0
        height = 19.0
        mx, my = item["mx"], item["my"]
        chosen = None
        candidates: list[tuple[float, float, str]] = []
        for dy in range(-72, 73, 12):
            candidates.append((mx + 16.0, my - 8.0 + dy, "right"))
        for dy in range(-72, 73, 12):
            candidates.append((mx - width - 16.0, my - 8.0 + dy, "left"))
        for lx, ty, side in candidates:
            box = (lx - 4.0, ty - 14.0, lx + width + 4.0, ty + 6.0)
            if box[0] < x_min or box[2] > x_max or box[1] < y_min or box[3] > y_max:
                continue
            overlap = any(not (box[2] < p[0] + 2 or box[0] > p[2] - 2
                               or box[3] < p[1] + 2 or box[1] > p[3] - 2) for p in placed)
            if overlap:
                continue
            chosen = (lx, ty, side, box)
            break
        if chosen is None:
            lx, ty, side = mx + 16.0, my - 8.0
            box = (lx - 4.0, ty - 14.0, lx + width + 4.0, ty + 6.0)
            chosen = (lx, ty, "right", box)
        lx, ty, side, box = chosen
        placed.append(box)
        if side == "right":
            leader = (lx - 6.0, ty - 5.0)
        else:
            leader = (lx + width + 6.0, ty - 5.0)
        out.append({**item, "lx": lx, "ty": ty, "width": width, "box": box,
                    "leader_end": leader})
    return out


class Projector:
    def __init__(self, camera: dict[str, Any], width: int, height: int,
                 box: tuple[float, float, float, float], focal_scale: float = 1.15):
        self.cam = np.asarray(camera["position"], dtype=np.float64)
        target = np.asarray(camera.get("target", [0, 0, -0.2]), dtype=np.float64)
        up = np.asarray(camera.get("up", [0, 0, 1.0]), dtype=np.float64)
        self.fwd = normalize(target - self.cam)
        self.right = normalize(np.cross(self.fwd, up))
        self.cam_up = normalize(np.cross(self.right, self.fwd))
        self.x0, self.y0, self.w, self.h = box
        self.cx = self.x0 + self.w / 2
        self.cy = self.y0 + self.h / 2
        self.focal = self.h * focal_scale

    def project(self, points: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
        p = np.asarray(points, dtype=np.float64)
        if p.ndim == 1:
            p = p[None, :]
        rel = p - self.cam[None, :]
        zc = rel @ self.fwd
        xc = rel @ self.right
        yc = rel @ self.cam_up
        safe_z = np.maximum(zc, 1e-6)
        sx = self.cx + self.focal * xc / safe_z
        sy = self.cy - self.focal * yc / safe_z
        return np.stack([sx, sy], axis=1), zc


def _svg_escape(text: str) -> str:
    return html.escape(str(text), quote=True)


def render_svg(path: Path, gem: Mesh, irr_report: dict[str, Any],
               hotspots: list[dict[str, Any]], gap: dict[str, Any],
               camera: dict[str, Any], setting: dict[str, Any]) -> Path:
    W, H = 1680, 1040
    proj = Projector(camera, W, H, box=(30, 70, 1000, 920))
    facet_by_id = {r["facet_id"]: r for r in irr_report["facets"]}
    vmax = max((r["irradiance"] for r in irr_report["facets"]), default=1.0) or 1.0
    gap_max = max((c["leak_intensity"] for c in gap["cells"]), default=1.0) or 1.0

    parts: list[str] = [
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{W}" height="{H}" viewBox="0 0 {W} {H}" font-family="DejaVu Sans, Arial, sans-serif">',
        '<rect width="100%" height="100%" fill="#0b0e17"/>',
        f'<text x="40" y="38" fill="#e8ecf8" font-size="24" font-weight="bold">GemTrace diagnostic — facet irradiance / caustic hotspots / gap leakage</text>',
        f'<text x="40" y="62" fill="#9aa6c4" font-size="14">seed={irr_report["seed"]} · MC samples={irr_report["n_mc_samples"]} · '
        f'facets={irr_report["n_facets"]} · nominal gap={gap["nominal_width_mm"]} mm · camera={camera["position"]}</text>',
        '<rect x="1060" y="70" width="580" height="920" rx="10" fill="#111524" stroke="#2a3350"/>',
        '<text x="1080" y="100" fill="#e8ecf8" font-size="18" font-weight="bold">Gap leak map (azimuth × height)</text>',
        '<text x="1080" y="122" fill="#9aa6c4" font-size="12">cell intensity = source × camera visibility × view factor</text>',
    ]

    # ---- 3D overlay: metal setting first (context), then gem facets ---------
    metal = mesh_from_dict(setting["metal_mesh"])
    drawables: list[tuple[float, str]] = []
    m_proj, m_depth = proj.project(metal.centroids)
    for fi in range(metal.n_faces):
        tri2, _ = proj.project(metal.tri_verts[fi])
        pts = " ".join(f"{x:.1f},{y:.1f}" for x, y in tri2)
        drawables.append((float(m_depth[fi]),
                          f'<polygon points="{pts}" fill="#5b6478" fill-opacity="0.28" '
                          f'stroke="#8b95ad" stroke-opacity="0.35" stroke-width="0.6" '
                          f'data-metal-facet="{_svg_escape(metal.facet_ids[fi])}"/>'))
    g_proj, g_depth = proj.project(gem.centroids)
    for fi, fid in enumerate(gem.facet_ids):
        rec = facet_by_id[fid]
        color = hex_color(irradiance_color(rec["irradiance"], vmax))
        tri2, _ = proj.project(gem.tri_verts[fi])
        pts = " ".join(f"{x:.1f},{y:.1f}" for x, y in tri2)
        bright = rec["irradiance"] > 0
        stroke = "#0b0e17" if bright else "#39415c"
        sw = 0.8 if bright else 0.5
        drawables.append((float(g_depth[fi]),
                          f'<polygon points="{pts}" fill="{color}" fill-opacity="0.92" '
                          f'stroke="{stroke}" stroke-width="{sw}" '
                          f'data-facet-id="{_svg_escape(fid)}" data-irradiance="{rec["irradiance"]:.10g}" '
                          f'data-power-share="{rec["power_share"]:.10g}"><title>{_svg_escape(fid)} '
                          f'[{_svg_escape(rec["group"])}] E={rec["irradiance"]:.6e} '
                          f'share={rec["power_share"]*100:.2f}%</title></polygon>'))
    drawables.sort(key=lambda item: -item[0])  # far first
    parts.append('<g id="model-overlay">')
    parts.extend(svg for _, svg in drawables)
    parts.append('</g>')

    # ---- gap leak cells projected onto the 3D view --------------------------
    gap_cells = gap["cells"]
    cell_pts = np.asarray([c["position"] for c in gap_cells], dtype=np.float64)
    c2, cdepth = proj.project(cell_pts)
    order = np.argsort(-cdepth)
    parts.append('<g id="gap-leak-overlay">')
    for ci in order:
        c = gap_cells[int(ci)]
        x, y = c2[int(ci)]
        if c["status"] == "covered_by_prong":
            continue
        t = c["leak_intensity"] / gap_max
        if c["leak_intensity"] <= 1e-12:
            continue
        color = hex_color(gap_color(t))
        r = 1.6 + 2.6 * t
        parts.append(f'<circle cx="{x:.1f}" cy="{y:.1f}" r="{r:.2f}" fill="{color}" '
                     f'fill-opacity="{0.30 + 0.55 * t:.2f}" data-phi-bin="{c["phi_bin"]}" '
                     f'data-z-bin="{c["z_bin"]}" data-intensity="{c["leak_intensity"]:.10g}"/>')
    parts.append('</g>')

    # ---- hotspots ------------------------------------------------------------
    label_items = []
    for h in hotspots:
        hp = np.asarray(h["position_mm"], dtype=np.float64)
        hp2, _ = proj.project(hp)
        label_items.append({
            "h": h, "mx": float(hp2[0, 0]), "my": float(hp2[0, 1]),
            "label": f'{h["id"]} {h["facet_id"]}  I={h["intensity"]:.3e}',
        })
    laid = _layout_hotspot_labels(label_items, x_min=40, x_max=1052, y_min=78, y_max=985)
    parts.append('<g id="hotspot-leaders" stroke="#ffd98a" stroke-width="1" stroke-opacity="0.7">')
    for item in laid:
        parts.append(f'<line x1="{item["mx"]:.1f}" y1="{item["my"]:.1f}" '
                     f'x2="{item["leader_end"][0]:.1f}" y2="{item["leader_end"][1]:.1f}"/>')
    parts.append('</g>')
    parts.append('<g id="hotspots">')
    for item in laid:
        h = item["h"]
        hx, hy = item["mx"], item["my"]
        lx, ty = item["lx"], item["ty"]
        bx0, by0, bx1, by1 = item["box"]
        parts.append(
            f'<g class="hotspot" data-hotspot-id="{h["id"]}" data-facet-id="{h["facet_id"]}" '
            f'data-intensity="{h["intensity"]:.10g}" data-x="{h["position_mm"][0]:.10g}" '
            f'data-y="{h["position_mm"][1]:.10g}" data-z="{h["position_mm"][2]:.10g}">'
            f'<circle cx="{hx:.1f}" cy="{hy:.1f}" r="10" fill="none" stroke="#ffef9a" stroke-width="2"/>'
            f'<path d="M {hx:.1f},{hy-14:.1f} L {hx+4.2:.1f},{hy-4.2:.1f} L {hx+14:.1f},{hy:.1f} '
            f'L {hx+4.2:.1f},{hy+4.2:.1f} L {hx:.1f},{hy+14:.1f} L {hx-4.2:.1f},{hy+4.2:.1f} '
            f'L {hx-14:.1f},{hy:.1f} L {hx-4.2:.1f},{hy-4.2:.1f} Z" '
            f'fill="#ffe066" stroke="#7a5b00" stroke-width="1"/>'
            f'<rect x="{bx0:.1f}" y="{by0:.1f}" width="{bx1-bx0:.1f}" height="{by1-by0:.1f}" '
            f'rx="4" fill="#0b0e17" fill-opacity="0.72" stroke="#5a4a12" stroke-width="0.6"/>'
            f'<text x="{lx:.1f}" y="{ty:.1f}" fill="#fff3b0" font-size="13" font-weight="bold">'
            f'{_svg_escape(item["label"])}</text></g>')
    parts.append('</g>')

    # ---- color legend --------------------------------------------------------
    lx, ly, lw, lh = 60, 940, 360, 16
    for i in range(120):
        t = i / 119
        c = hex_color(irradiance_color(t * vmax, vmax))
        parts.append(f'<rect x="{lx + i*lw/120:.1f}" y="{ly}" width="{lw/120+1:.1f}" height="{lh}" fill="{c}"/>')
    parts.append(f'<rect x="{lx}" y="{ly}" width="{lw}" height="{lh}" fill="none" stroke="#5a678c"/>')
    parts.append(f'<text x="{lx}" y="{ly+34}" fill="#9aa6c4" font-size="12">dark / zero E</text>')
    parts.append(f'<text x="{lx+lw}" y="{ly+34}" fill="#9aa6c4" font-size="12" text-anchor="end">max E={vmax:.3e}</text>')

    # ---- right panel: unwrapped gap heatmap ----------------------------------
    hx0, hy0, hw, hh = 1080, 150, 540, 640
    z_min = gap["grid"]["z_min_mm"]
    z_max = gap["grid"]["z_max_mm"]
    n_phi = gap["grid"]["phi_bins"]
    n_z = gap["grid"]["z_bins"]
    cw = hw / n_phi
    ch = hh / n_z
    parts.append(f'<rect x="{hx0}" y="{hy0}" width="{hw}" height="{hh}" fill="#0a0d18" stroke="#3a466e"/>')
    for c in gap["cells"]:
        px = hx0 + c["phi_bin"] * cw
        py = hy0 + (n_z - 1 - c["z_bin"]) * ch
        t = c["leak_intensity"] / gap_max
        color = hex_color(gap_color(t))
        op = 0.25 + 0.75 * t if c["status"] == "free_gap" else 0.05
        parts.append(f'<rect x="{px:.2f}" y="{py:.2f}" width="{cw+0.4:.2f}" height="{ch+0.4:.2f}" '
                     f'fill="{color}" fill-opacity="{op:.3f}" data-phi-bin="{c["phi_bin"]}" '
                     f'data-z-bin="{c["z_bin"]}" data-intensity="{c["leak_intensity"]:.10g}" '
                     f'data-visibility="{c["visibility"]:.10g}"/>')
    for prong in setting.get("prong_boxes", []):
        phi = float(prong["phi_deg"])
        half_phi = math.degrees(math.atan2(float(prong["half"][1]), float(prong["center"][0])))
        px = hx0 + (phi - half_phi) / 360.0 * hw
        pw = 2 * half_phi / 360.0 * hw
        parts.append(f'<rect x="{px:.1f}" y="{hy0}" width="{pw:.1f}" height="{hh}" '
                     f'fill="#ff5d73" fill-opacity="0.22" stroke="#ff8fa0" stroke-width="1"/>')
        parts.append(f'<text x="{px+pw/2:.1f}" y="{hy0+hh-9:.0f}" fill="#ffc2cd" font-size="11" '
                     f'font-weight="bold" text-anchor="middle">claw {int(round(phi))}°</text>')
    parts.append(f'<text x="{hx0}" y="{hy0+hh+22}" fill="#9aa6c4" font-size="12">0°</text>')
    parts.append(f'<text x="{hx0+hw}" y="{hy0+hh+22}" fill="#9aa6c4" font-size="12" text-anchor="end">360° azimuth</text>')
    parts.append(f'<text x="{hx0-8}" y="{hy0}" fill="#9aa6c4" font-size="12" text-anchor="end" '
                 f'dominant-baseline="middle">z={z_max:g}</text>')
    parts.append(f'<text x="{hx0-8}" y="{hy0+hh}" fill="#9aa6c4" font-size="12" text-anchor="end" '
                 f'dominant-baseline="middle">z={z_min:g}</text>')
    parts.append(f'<text x="1080" y="922" fill="#9aa6c4" font-size="12">Red bands = metal claws covering the gap; '
                 f'bright cells = visible leak corridor.</text>')
    parts.append(f'<text x="1080" y="944" fill="#9aa6c4" font-size="12">Every colored value matches the data-* attributes and JSON/CSV reports.</text>')
    parts.append('</svg>')
    path.write_text("\n".join(parts) + "\n", encoding="utf-8")
    return path


def render_png(path: Path, gem: Mesh, irr_report: dict[str, Any],
               hotspots: list[dict[str, Any]], gap: dict[str, Any],
               camera: dict[str, Any], setting: dict[str, Any]) -> Path | None:
    try:
        import matplotlib
        matplotlib.use("Agg")
        import matplotlib.pyplot as plt
        from matplotlib.patches import Patch
        from mpl_toolkits.mplot3d.art3d import Poly3DCollection
        from matplotlib.colors import PowerNorm
    except Exception as exc:  # pragma: no cover - optional dependency
        print(f"[views] matplotlib unavailable ({exc}); SVG only")
        return None

    fig = plt.figure(figsize=(17, 9.5), dpi=130)
    fig.patch.set_facecolor("#0b0e17")
    gs = fig.add_gridspec(2, 2, width_ratios=[1.35, 1.0], height_ratios=[1.0, 0.62],
                          left=0.04, right=0.97, top=0.92, bottom=0.08, wspace=0.18, hspace=0.32)
    ax3d = fig.add_subplot(gs[:, 0], projection="3d")
    facet_by_id = {r["facet_id"]: r for r in irr_report["facets"]}
    vmax = max((r["irradiance"] for r in irr_report["facets"]), default=1.0) or 1.0
    polys, colors = [], []
    for fi, fid in enumerate(gem.facet_ids):
        polys.append(gem.tri_verts[fi])
        colors.append(np.array(irradiance_color(facet_by_id[fid]["irradiance"], vmax)) / 255.0)
    coll = Poly3DCollection(polys, facecolors=colors, edgecolors=(0.05, 0.06, 0.12, 0.9),
                            linewidths=0.25, alpha=0.95)
    ax3d.add_collection3d(coll)
    metal = mesh_from_dict(setting["metal_mesh"])
    mpolys = [metal.tri_verts[fi] for fi in range(metal.n_faces)]
    mcoll = Poly3DCollection(mpolys, facecolor=(0.45, 0.5, 0.62, 0.16),
                             edgecolor=(0.72, 0.78, 0.9, 0.22), linewidths=0.2)
    ax3d.add_collection3d(mcoll)
    label_offsets = [(0.55, 0.45, 0.55), (0.95, -0.25, 0.25), (-1.05, 0.35, 0.45),
                     (0.25, 0.95, 0.65), (-0.95, -0.55, 0.35), (1.05, 0.55, -0.15),
                     (0.45, -0.95, 0.35), (-0.55, 0.85, -0.25)]
    for rank, h in enumerate(hotspots):
        x, y, z = h["position_mm"]
        ax3d.scatter([x], [y], [z], marker="*", s=260, c="#ffe066", edgecolors="#7a5b00",
                     linewidths=0.8, zorder=10)
        if rank < 4:
            ox, oy, oz = label_offsets[rank % len(label_offsets)]
            ax3d.text(x + ox, y + oy, z + oz, f'{h["id"]} {h["facet_id"]}',
                      color="#fff3b0", fontsize=8, fontweight="bold", zorder=11)
    ax3d.set_xlim(-7, 7); ax3d.set_ylim(-7, 7); ax3d.set_zlim(-4.2, 4.2)
    ax3d.set_box_aspect((1, 1, 0.72))
    cam = np.asarray(camera["position"])
    target = np.asarray(camera.get("target", [0, 0, -0.2]))
    azim = math.degrees(math.atan2(cam[1] - target[1], cam[0] - target[0]))
    elev = math.degrees(math.atan2(cam[2] - target[2],
                                  math.hypot(cam[0] - target[0], cam[1] - target[1])))
    ax3d.view_init(elev=elev, azim=azim)
    ax3d.set_title("Gem facets colored by exit irradiance + caustic hotspots", color="#e8ecf8", fontsize=12)
    ax3d.set_xlabel("x mm"); ax3d.set_ylabel("y mm"); ax3d.set_zlabel("z mm")
    ax3d.tick_params(colors="#9aa6c4", labelsize=8)
    ax3d.set_facecolor("#0b0e17")
    for pane in (ax3d.xaxis.pane, ax3d.yaxis.pane, ax3d.zaxis.pane):
        pane.set_facecolor((0.05, 0.07, 0.13, 0.0))
        pane.set_edgecolor((0.22, 0.28, 0.45, 0.7))
    try:
        ax3d.grid(True, color="#2a3350", alpha=0.5)
    except Exception:
        pass

    axgap = fig.add_subplot(gs[0, 1])
    n_phi = gap["grid"]["phi_bins"]; n_z = gap["grid"]["z_bins"]
    mat = np.zeros((n_z, n_phi))
    for c in gap["cells"]:
        mat[c["z_bin"], c["phi_bin"]] = c["leak_intensity"]
    gap_max = mat.max() if mat.size and mat.max() > 0 else 1.0
    im = axgap.imshow(mat, origin="lower", aspect="auto", cmap="inferno",
                      extent=[0, 360, gap["grid"]["z_min_mm"], gap["grid"]["z_max_mm"]],
                      norm=PowerNorm(gamma=1.6, vmin=0.0, vmax=gap_max))
    for prong in setting.get("prong_boxes", []):
        phi = float(prong["phi_deg"])
        half_phi = math.degrees(math.atan2(float(prong["half"][1]), float(prong["center"][0])))
        axgap.axvspan(phi - half_phi, phi + half_phi, color="#ff5d73", alpha=0.25)
        axgap.text(phi, gap["grid"]["z_max_mm"] - 0.06, f"claw {int(round(phi))}",
                   color="#ffd3da", fontsize=7, ha="center", fontweight="bold")
    axgap.set_title("Gap leak region (azimuth × z)", color="#e8ecf8", fontsize=12)
    axgap.set_ylim(gap["grid"]["z_min_mm"], gap["grid"]["z_max_mm"])
    axgap.set_xlim(0, 360)
    axgap.set_xticks([0, 60, 120, 180, 240, 300, 360])
    axgap.set_xlabel("azimuth deg"); axgap.set_ylabel("z mm")
    axgap.tick_params(colors="#9aa6c4", labelsize=8)
    axgap.set_facecolor("#0b0e17")
    cbar = fig.colorbar(im, ax=axgap, fraction=0.046, pad=0.02)
    cbar.ax.tick_params(colors="#9aa6c4", labelsize=7)
    cbar.set_label("leak intensity", color="#9aa6c4", fontsize=8)

    axbar = fig.add_subplot(gs[1, 1])
    top = sorted(irr_report["facets"], key=lambda r: -r["irradiance"])[:15]
    ids = [r["facet_id"] for r in top][::-1]
    vals = [r["irradiance"] for r in top][::-1]
    bar_colors = [np.array(irradiance_color(v, vmax)) / 255.0 for v in vals]
    axbar.barh(ids, vals, color=bar_colors, edgecolor="#0b0e17")
    axbar.set_xlim(0, max(vals) * 1.18)
    axbar.set_title("Top 15 facet exit irradiance", color="#e8ecf8", fontsize=12)
    axbar.tick_params(colors="#9aa6c4", labelsize=7)
    axbar.set_facecolor("#0b0e17")
    for spine in axbar.spines.values():
        spine.set_color("#2a3350")
    axbar.set_xlabel("E (normalized W/mm²)", color="#9aa6c4", fontsize=8)
    for y_pos, val in enumerate(vals):
        axbar.text(val * 1.01, y_pos, f"{val:.2e}", va="center", color="#9aa6c4", fontsize=6.5)

    fig.suptitle(f"GemTrace diagnostic — seed {irr_report['seed']} · "
                 f"top3 power share {irr_report['concentration']['top3_share']*100:.1f}% · "
                 f"gap g={gap['nominal_width_mm']} mm",
                 color="#e8ecf8", fontsize=15, fontweight="bold")
    fig.savefig(path, dpi=130, facecolor="#0b0e17",
                metadata={"Software": "GemTrace", "Schema": "gemtrace.views/v1"})
    plt.close(fig)
    return path


def render_views(out_dir: str | Path, gem: Mesh, irr_report: dict[str, Any],
                 hotspots: list[dict[str, Any]], gap: dict[str, Any],
                 camera: dict[str, Any], setting: dict[str, Any]) -> list[Path]:
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    svg_path = out / "diagnostic_view.svg"
    render_svg(svg_path, gem, irr_report, hotspots, gap, camera, setting)
    png_path = out / "diagnostic_view.png"
    rendered = render_png(png_path, gem, irr_report, hotspots, gap, camera, setting)
    paths = [svg_path]
    if rendered is not None:
        paths.append(rendered)
    return paths
