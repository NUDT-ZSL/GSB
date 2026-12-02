"""俯视布局可视化：区分视锥外、候选被遮挡剔除、最终保留实例，并按批次着色。"""
from __future__ import annotations

import html
import json
import os
from pathlib import Path
from typing import Any, Sequence

import matplotlib

matplotlib.use("Agg")
import matplotlib.font_manager as fm  # noqa: E402
import matplotlib.pyplot as plt  # noqa: E402
from matplotlib.collections import PolyCollection  # noqa: E402
from matplotlib.lines import Line2D  # noqa: E402
from matplotlib.patches import Patch  # noqa: E402
import numpy as np  # noqa: E402

from .camera import camera_basis, frustum_corners
from .model import Scene, ViewResult

PALETTE = [
    "#1f77b4", "#ff7f0e", "#2ca02c", "#d62728", "#9467bd", "#8c564b",
    "#e377c2", "#bcbd22", "#17becf", "#003f5c", "#ffa600", "#58508d",
    "#bc5090", "#00b4d8", "#90be6d", "#f9c74f", "#f8961e", "#f94144",
    "#43aa8b", "#577590",
]

_CJK_CANDIDATES = [
    "/mnt/c/Windows/Fonts/Noto Sans SC (TrueType).otf",
    "/mnt/c/Windows/Fonts/Noto Sans SC Bold (TrueType).otf",
    "/mnt/c/Windows/Fonts/msyh.ttc",
    "/mnt/c/Windows/Fonts/simhei.ttf",
    str(Path.home() / ".local/share/fonts/wqy-microhei.ttc"),
    "/usr/share/fonts/truetype/wqy/wqy-microhei.ttc",
    "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
]


def setup_cjk_font() -> bool:
    chosen = None
    for path in _CJK_CANDIDATES:
        if os.path.exists(path):
            try:
                fm.fontManager.addfont(path)
            except Exception:
                continue
            if chosen is None:
                chosen = fm.FontProperties(fname=path).get_name()
    if chosen:
        plt.rcParams["font.sans-serif"] = [chosen, "DejaVu Sans"]
        plt.rcParams["axes.unicode_minus"] = False
        return True
    return False


HAS_CJK = setup_cjk_font()


def T(zh: str, en: str) -> str:
    """有中文字体时返回中文，否则返回 ASCII 兜底文案。"""
    return zh if HAS_CJK else en


def batch_key_colors(keys: Sequence[tuple[int, int]]) -> dict[tuple[int, int], str]:
    ordered = sorted(set(keys))
    return {key: PALETTE[i % len(PALETTE)] for i, key in enumerate(ordered)}


def _scene_bounds(scene: Scene, margin: float = 0.06) -> tuple[float, float, float, float]:
    xs = [scene.instances.position[:, 0], scene.instances.position[:, 2]]
    x_all = scene.instances.position[:, 0]
    z_all = scene.instances.position[:, 2]
    for occ in scene.occluders:
        wv = occ.world_vertices()
        x_all = np.concatenate([x_all, wv[:, 0]])
        z_all = np.concatenate([z_all, wv[:, 2]])
    xmin, xmax = float(x_all.min()), float(x_all.max())
    zmin, zmax = float(z_all.min()), float(z_all.max())
    mx = (xmax - xmin) * margin + 1.0
    mz = (zmax - zmin) * margin + 1.0
    return xmin - mx, xmax + mx, zmin - mz, zmax + mz


def _draw_occluders(ax, scene: Scene, alpha: float = 0.32) -> None:
    polys: list[np.ndarray] = []
    facecolors: list[str] = []
    for occ in scene.occluders:
        wv = occ.world_vertices()
        for tri in np.asarray(occ.triangles, dtype=np.int64):
            polys.append(wv[list(tri)][:, [0, 2]])
            facecolors.append(occ.color)
    if polys:
        coll = PolyCollection(polys, facecolors=facecolors, edgecolors="#4e4e4e",
                               linewidths=0.12, alpha=alpha, zorder=1)
        ax.add_collection(coll)


def _draw_path_and_camera(ax, scene: Scene, highlight_view_id: str | None = None) -> None:
    views = sorted(scene.views, key=lambda v: v.index)
    if not views:
        return
    px = [float(v.eye[0]) for v in views]
    pz = [float(v.eye[2]) for v in views]
    ax.plot(px, pz, color="#1565c0", lw=1.6, ls="--", alpha=0.8, zorder=4,
            label=T("游览路径", "camera path"))
    ax.scatter(px, pz, s=22, color="#1565c0", zorder=5, edgecolors="white", linewidths=0.5)
    for v in views:
        ax.annotate(v.view_id.replace("g_", "").replace("m_", "").replace("n_", ""),
                    (float(v.eye[0]), float(v.eye[2])),
                    textcoords="offset points", xytext=(4, 4), fontsize=7, color="#0d47a1", zorder=6)
    if highlight_view_id is not None:
        cam = scene.get_view(highlight_view_id)
        ex, ez = float(cam.eye[0]), float(cam.eye[2])
        fwd, _, _ = camera_basis(cam)
        ax.scatter([ex], [ez], marker="^", s=130, color="#d32f2f",
                   edgecolors="white", linewidths=1.0, zorder=7)
        fx, fz = float(fwd[0]), float(fwd[2])
        norm = max(np.hypot(fx, fz), 1e-9)
        ax.annotate("", xy=(ex + fx / norm * 9.0, ez + fz / norm * 9.0),
                    xytext=(ex, ez),
                    arrowprops=dict(arrowstyle="-|>", color="#d32f2f", lw=2.0), zorder=7)
        # 俯视布局只绘制覆盖场景范围的视锥锥段（远平面可能在数百米外，
        # 直接画 full far quad 会让锥线穿过整张图）。
        fwd3, right3, up3 = camera_basis(cam)
        tan_half = np.tan(np.deg2rad(cam.fovy_deg) * 0.5)
        draw_depth = min(float(cam.far), 150.0)

        def _xz_quad(depth: float) -> np.ndarray:
            half_h = tan_half * depth
            half_w = half_h * float(cam.aspect)
            center = np.asarray(cam.eye, dtype=np.float64) + fwd3 * depth
            pts = [center + right3 * (sx * half_w) + up3 * (sy * half_h)
                   for sx, sy in ((-1, -1), (1, -1), (1, 1), (-1, 1))]
            return np.asarray(pts)[:, [0, 2]]

        near_q = _xz_quad(max(float(cam.near), 0.5))
        far_q = _xz_quad(draw_depth)
        for q in (near_q, far_q):
            ax.plot(np.r_[q[:, 0], q[0, 0]], np.r_[q[:, 1], q[1, 1]],
                    color="#1e88e5", lw=0.9, alpha=0.65, zorder=3)
        for i in range(4):
            ax.plot([near_q[i, 0], far_q[i, 0]], [near_q[i, 1], far_q[i, 1]],
                    color="#1e88e5", lw=0.6, alpha=0.45, zorder=3)


def _apply_map_axes(ax, scene: Scene, title: str) -> None:
    xmin, xmax, zmin, zmax = _scene_bounds(scene)
    ax.set_xlim(xmin, xmax)
    ax.set_ylim(zmin, zmax)
    ax.set_aspect("equal", adjustable="datalim")
    ax.set_xlabel(T("X 东向 (m)", "X east (m)"), fontsize=9)
    ax.set_ylabel(T("Z 纵深 (m)", "Z depth (m)"), fontsize=9)
    ax.set_title(title, fontsize=11, fontweight="bold")
    ax.grid(True, ls=":", lw=0.4, alpha=0.4)
    ax.tick_params(labelsize=7)


def plot_view_map(
    scene: Scene,
    result: ViewResult,
    out_path: str | Path,
    *,
    diff_records: list[dict[str, Any]] | None = None,
    color_mode: str = "batch",
    dpi: int = 130,
    title: str | None = None,
) -> Path:
    """绘制单视角俯视分类图。"""
    out_path = Path(out_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    inst = scene.instances
    fig, ax = plt.subplots(figsize=(13.5, 8.0))
    _draw_occluders(ax, scene)
    _draw_path_and_camera(ax, scene, result.view_id)

    labels = result.frustum.labels
    outside = labels == 0
    ax.scatter(inst.position[outside, 0], inst.position[outside, 2],
               s=2.0, color="#b0bec5", alpha=0.30, zorder=2,
               label=T("视锥外（粗剔除）", "outside frustum"))

    if result.occluded_ids.size:
        ax.scatter(inst.position[result.occluded_ids, 0],
                   inst.position[result.occluded_ids, 2],
                   marker="x", s=16, color="#e53935", linewidths=0.8, alpha=0.85,
                   zorder=5, label=T("被遮挡剔除（完全遮挡）", "occluded culled"))

    if color_mode == "batch" and result.batches:
        key_colors = batch_key_colors([(b.species_id, b.material_id) for b in result.batches])
        point_colors = np.full(len(inst), "#43a047", dtype=object)
        for b in result.batches:
            point_colors[b.instance_ids] = key_colors[(b.species_id, b.material_id)]
        vis = result.visible_ids
        size = 7 if vis.size < 8000 else (4 if vis.size < 25000 else 2.6)
        ax.scatter(inst.position[vis, 0], inst.position[vis, 2],
                   s=size, c=list(point_colors[vis]), alpha=0.8,
                   edgecolors="none", zorder=6)
        legend_handles = [
            Line2D([0], [0], marker="o", color="none", markerfacecolor=key_colors[k],
                   markersize=8,
                   label=f"S{k[0]} {scene.species_name(k[0])} / M{k[1]} "
                         f"{scene.material_name(k[1])}")
            for k in sorted(key_colors)
        ]
    else:
        vis = result.visible_ids
        size = 7 if vis.size < 8000 else (4 if vis.size < 25000 else 2.6)
        ax.scatter(inst.position[vis, 0], inst.position[vis, 2],
                   s=size, color="#2e7d32", alpha=0.75, edgecolors="none", zorder=6,
                   label=T("最终保留（绘制实例）", "retained / drawn"))
        legend_handles = []

    if diff_records:
        diff_ids = np.array([r["instance_id"] for r in diff_records], dtype=np.int64)
        if diff_ids.size:
            ax.scatter(inst.position[diff_ids, 0], inst.position[diff_ids, 2],
                       s=90, facecolors="none", edgecolors="#aa00ff",
                       linewidths=1.6, zorder=8,
                       label=T("差异清单实例", "diff instance"))
            if diff_ids.size <= 40:
                for r in diff_records:
                    iid = int(r["instance_id"])
                    ax.annotate(str(iid),
                                (float(inst.position[iid, 0]), float(inst.position[iid, 2])),
                                textcoords="offset points", xytext=(5, 5),
                                fontsize=7, color="#7b1fa2", zorder=9)

    fc = result.frustum.counts()
    oc = result.occlusion.counts() if result.occlusion is not None else {}
    if title is None:
        title = T(
            f"{scene.profile} · {result.view_id} 俯视预演 | 候选 {fc['n_candidate']} "
            f"遮挡剔除 {oc.get('n_full', 0)} 保留 {result.visible_ids.size} 批次 {len(result.batches)}",
            f"{scene.profile} · {result.view_id} top-down | candidates {fc['n_candidate']} "
            f"occluded {oc.get('n_full', 0)} retained {result.visible_ids.size} batches {len(result.batches)}",
        )
    _apply_map_axes(ax, scene, title)

    base_handles = [
        Patch(facecolor="#9e9e9e", edgecolor="#4e4e4e", alpha=0.5,
              label=T("遮挡体网格", "occluder mesh")),
        Line2D([0], [0], color="#1e88e5", lw=1.2, label=T("视锥范围", "frustum")),
        Line2D([0], [0], marker="^", color="none", markerfacecolor="#d32f2f",
               markersize=10, label=T("当前机位/朝向", "camera")),
    ]
    handles, labels = ax.get_legend_handles_labels()
    ax.legend(handles=handles + base_handles + legend_handles,
              loc="upper left", bbox_to_anchor=(1.01, 1.0), fontsize=7.5,
              framealpha=0.92, title=T("图例", "legend"), title_fontsize=9)
    fig.savefig(out_path, dpi=dpi, bbox_inches="tight")
    plt.close(fig)
    return out_path


def plot_overview(
    scene: Scene,
    results: dict[str, ViewResult],
    out_path: str | Path,
    dpi: int = 110,
) -> Path:
    """全部视角的多面板俯视总览（状态着色）。"""
    out_path = Path(out_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    views = sorted(scene.views, key=lambda v: v.index)
    n = len(views)
    ncols = 3
    nrows = int(np.ceil(n / ncols))
    fig, axes = plt.subplots(nrows, ncols, figsize=(15, 4.6 * nrows))
    axes = np.atleast_1d(axes).ravel()
    inst = scene.instances
    xmin, xmax, zmin, zmax = _scene_bounds(scene)
    for ax, view in zip(axes, views):
        vr = results[view.view_id]
        _draw_occluders(ax, scene, alpha=0.22)
        _draw_path_and_camera(ax, scene, view.view_id)
        labels = vr.frustum.labels
        ax.scatter(inst.position[labels == 0, 0], inst.position[labels == 0, 2],
                   s=1.2, color="#cfd8dc", alpha=0.35)
        if vr.occluded_ids.size:
            ax.scatter(inst.position[vr.occluded_ids, 0], inst.position[vr.occluded_ids, 2],
                       marker="x", s=7, color="#e53935", linewidths=0.5, alpha=0.8)
        vis = vr.visible_ids
        ax.scatter(inst.position[vis, 0], inst.position[vis, 2],
                   s=2.2, color="#2e7d32", alpha=0.7)
        ax.set_xlim(xmin, xmax); ax.set_ylim(zmin, zmax)
        ax.set_aspect("equal")
        oc = vr.occlusion.counts() if vr.occlusion is not None else {"n_full": 0}
        ax.set_title(f"{view.view_id}  cand={vr.frustum.counts()['n_candidate']} "
                     f"full={oc['n_full']} vis={vis.size} batch={len(vr.batches)}",
                     fontsize=9)
        ax.tick_params(labelsize=6)
        ax.grid(True, ls=":", lw=0.3, alpha=0.4)
    for ax in axes[n:]:
        ax.axis("off")
    fig.suptitle(T(f"{scene.profile} 逐视角俯视预演总览（灰=视锥外 红×=遮挡剔除 绿=保留）",
                   f"{scene.profile} overview (gray=outside red x=occluded green=retained)"),
                 fontsize=13, fontweight="bold")
    fig.tight_layout(rect=(0, 0, 1, 0.98))
    fig.savefig(out_path, dpi=dpi, bbox_inches="tight")
    plt.close(fig)
    return out_path


def plot_diff_map(
    scene: Scene,
    result: ViewResult,
    records: list[dict[str, Any]],
    out_path: str | Path,
    dpi: int = 130,
) -> Path:
    """差异位置专题图：在状态底图上高亮差异实例并按类别着色。"""
    out_path = Path(out_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    inst = scene.instances
    fig, ax = plt.subplots(figsize=(13.5, 8.0))
    _draw_occluders(ax, scene)
    _draw_path_and_camera(ax, scene, result.view_id)
    labels = result.frustum.labels
    ax.scatter(inst.position[labels == 0, 0], inst.position[labels == 0, 2],
               s=2, color="#cfd8dc", alpha=0.3)
    vis = result.visible_ids
    ax.scatter(inst.position[vis, 0], inst.position[vis, 2],
               s=3, color="#2e7d32", alpha=0.35)
    cat_color = {
        "ref_visible_but_culled": "#d50000",
        "ref_fully_occluded_but_retained": "#ff6d00",
        "ref_partial_but_wholly_culled": "#aa00ff",
    }
    for cat, color in cat_color.items():
        ids = [int(r["instance_id"]) for r in records if r["category"] == cat]
        if not ids:
            continue
        ids_arr = np.asarray(ids, dtype=np.int64)
        ax.scatter(inst.position[ids_arr, 0], inst.position[ids_arr, 2],
                   marker="o", s=46, facecolors="none", edgecolors=color,
                   linewidths=1.5, zorder=8,
                   label=f"{cat} (n={len(ids)})")
    title = T(f"{scene.profile} · {result.view_id} 可见性差异位置（共 {len(records)} 条）",
              f"{scene.profile} · {result.view_id} visibility diff locations ({len(records)})")
    _apply_map_axes(ax, scene, title)
    ax.legend(loc="upper left", bbox_to_anchor=(1.01, 1.0), fontsize=8.5, framealpha=0.92)
    fig.savefig(out_path, dpi=dpi, bbox_inches="tight")
    plt.close(fig)
    return out_path


def write_gallery_html(
    out_path: str | Path,
    title: str,
    image_entries: list[dict[str, str]],
    tables_html: str = "",
    badges: list[dict[str, str]] | None = None,
) -> Path:
    """生成自包含图库 HTML（图片以相对路径引用）。"""
    out_path = Path(out_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    badges_html = "".join(
        f'<span class="badge {html.escape(b.get("tone", ""))}">'
        f'{html.escape(b["label"])}: {html.escape(b["value"])}</span>'
        for b in (badges or []))
    cards = []
    for entry in image_entries:
        cards.append(
            f'<figure><img src="{html.escape(entry["src"])}" alt="{html.escape(entry.get("caption",""))}">'
            f'<figcaption>{html.escape(entry.get("caption", ""))}</figcaption></figure>'
        )
    doc = f"""<!DOCTYPE html>
<html lang="zh-CN"><head><meta charset="utf-8">
<title>{html.escape(title)}</title>
<style>
body {{ font-family: "Noto Sans SC","Microsoft YaHei",sans-serif; margin: 0; background:#f4f6f8; color:#1f2933; }}
header {{ background:#102a43; color:#fff; padding: 22px 28px; }}
header h1 {{ margin:0 0 8px; font-size: 22px; }}
.badges {{ display:flex; flex-wrap:wrap; gap:8px; }}
.badge {{ background:#243b53; border-radius: 14px; padding: 4px 12px; font-size: 13px; }}
.badge.ok {{ background:#1b5e20; }} .badge.warn {{ background:#b7791f; }} .badge.bad {{ background:#b71c1c; }}
main {{ padding: 20px 28px; }}
.grid {{ display:grid; grid-template-columns: repeat(auto-fill, minmax(520px, 1fr)); gap: 18px; }}
figure {{ background:#fff; border:1px solid #d9e2ec; border-radius:10px; margin:0; padding:10px; box-shadow:0 1px 3px rgba(0,0,0,.08); }}
figure img {{ width:100%; height:auto; border-radius:6px; display:block; }}
figcaption {{ font-size:13px; padding:8px 4px 2px; color:#334e68; }}
section {{ background:#fff; border:1px solid #d9e2ec; border-radius:10px; padding:16px 20px; margin:18px 0; }}
table {{ border-collapse:collapse; width:100%; font-size:12.5px; }}
th,td {{ border:1px solid #d9e2ec; padding:5px 8px; text-align:right; }}
th {{ background:#f0f4f8; }} td:first-child,th:first-child {{ text-align:left; }}
</style></head><body>
<header><h1>{html.escape(title)}</h1><div class="badges">{badges_html}</div></header>
<main>
<section><div class="grid">{''.join(cards)}</div></section>
{tables_html}
</main></body></html>"""
    out_path.write_text(doc, encoding="utf-8")
    return out_path


def stats_table_html(rows: list[dict[str, Any]], columns: list[tuple[str, str]]) -> str:
    head = "".join(f"<th>{html.escape(label)}</th>" for _, label in columns)
    body = []
    for row in rows:
        cells = "".join(f"<td>{html.escape(str(row.get(key, '')))}</td>" for key, _ in columns)
        body.append(f"<tr>{cells}</tr>")
    return f"<section><table><thead><tr>{head}</tr></thead><tbody>{''.join(body)}</tbody></table></section>"


def plot_snapshot_view(
    scene: Scene,
    snap_meta: dict[str, Any],
    arrays: np.lib.npyio.NpzFile,
    view_id: str,
    out_path: str | Path,
    dpi: int = 130,
) -> Path:
    """视图应用从快照加载后绘制单视角地图（不依赖内存中的 ViewResult）。"""
    out_path = Path(out_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    inst = scene.instances
    frust_labels = arrays[f"frustum_labels__{view_id}"]
    visible = arrays[f"visible__{view_id}"]
    candidate = arrays[f"candidate__{view_id}"]
    batch_assign = arrays[f"batch_assign__{view_id}"] if f"batch_assign__{view_id}" in arrays.files \
        else np.full(visible.shape[0], 0, dtype=np.int32)
    occ_labels = arrays[f"occ_labels__{view_id}"] if f"occ_labels__{view_id}" in arrays.files else None
    occluded = candidate[occ_labels == 0] if occ_labels is not None else np.empty(0, dtype=np.int64)

    view_meta = next((v for v in snap_meta["views"] if v["view_id"] == view_id), {})
    # 快照顶层 batches 按视角、批次序号顺序追加；batch_assign 的序号对应该顺序。
    batch_keys = [b for b in snap_meta.get("batches", []) if b.get("view_id") == view_id]
    key_colors = batch_key_colors([(b["species_id"], b["material_id"]) for b in batch_keys])

    fig, ax = plt.subplots(figsize=(13.5, 8.0))
    _draw_occluders(ax, scene)
    _draw_path_and_camera(ax, scene, view_id)
    ax.scatter(inst.position[frust_labels == 0, 0], inst.position[frust_labels == 0, 2],
               s=2.0, color="#b0bec5", alpha=0.3, zorder=2)
    if occluded.size:
        ax.scatter(inst.position[occluded, 0], inst.position[occluded, 2],
                   marker="x", s=16, color="#e53935", linewidths=0.8, alpha=0.85, zorder=5)
    point_colors = np.full(visible.shape[0], "#2e7d32", dtype=object)
    for ordinal, bk in enumerate(batch_keys):
        mask = batch_assign == ordinal
        key = (bk["species_id"], bk["material_id"])
        point_colors[mask] = key_colors.get(key, "#2e7d32")
    size = 7 if visible.size < 8000 else (4 if visible.size < 25000 else 2.6)
    ax.scatter(inst.position[visible, 0], inst.position[visible, 2],
               s=size, c=list(point_colors), alpha=0.8, edgecolors="none", zorder=6)
    title = T(f"[快照 {snap_meta.get('run_id','')}] {scene.profile} · {view_id} "
              f"保留 {visible.size} 批次 {view_meta.get('n_batches', len(batch_keys))}",
              f"[snapshot {snap_meta.get('run_id','')}] {scene.profile} · {view_id} "
              f"retained {visible.size} batches {view_meta.get('n_batches', len(batch_keys))}")
    _apply_map_axes(ax, scene, title)
    fig.savefig(out_path, dpi=dpi, bbox_inches="tight")
    plt.close(fig)
    return out_path
