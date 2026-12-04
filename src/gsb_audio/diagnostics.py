"""Diagnostic views: deterministic SVG hall schematic + optional PNG render."""
from __future__ import annotations

from pathlib import Path
from typing import Any
from xml.sax.saxutils import escape

import numpy as np

from .analysis import AnalysisResult
from .panning import RenderResult
from .scene import Scene


CATEGORY_COLORS = {
    "CAT_RICE": "#d9a441",
    "CAT_WHEAT": "#c07f2a",
    "CAT_MAIZE": "#f2c14e",
    "CAT_SOYBEAN": "#6f9a4a",
    "CAT_RAPESEED": "#e6d24a",
    "CAT_SUNFLOWER": "#e07b39",
}
ZONE_FILLS = {"Z1": "#eaf2fb", "Z2": "#eef7ea", "Z3": "#fdf3e7"}


def _color_for_category(category_id: str) -> str:
    return CATEGORY_COLORS.get(category_id, "#8a8f98")


def _bin_bar_color(index: int, count: int) -> str:
    """Portable hex blue ramp for azimuth bin bars (no CSS hsl dependency)."""
    t = index / max(1, count - 1)
    start = (37, 99, 235)   # #2563eb
    end = (147, 197, 253)   # #93c5fd
    rgb = tuple(int(round(start[c] + (end[c] - start[c]) * t)) for c in range(3))
    return f"#{rgb[0]:02x}{rgb[1]:02x}{rgb[2]:02x}"


def build_diagnostic_svg(
    scene: Scene,
    render: RenderResult,
    analysis: AnalysisResult,
    replay_report: dict[str, Any],
    acceptance: dict[str, Any] | None = None,
) -> str:
    params = scene.params
    hall = params["hall"]
    x_max = float(hall["length_x_m"])
    y_extent = 4.2
    width, height = 1320, 1060
    x0, x1 = 70.0, 1250.0
    scale_x = (x1 - x0) / x_max
    cy = 268.0
    scale_y = 24.0

    def px(x: float) -> float:
        return x0 + x * scale_x

    def py(y: float) -> float:
        return cy - y * scale_y

    total_t = float(scene.track.t_s[-1]) + float(params["trajectory"]["dt_s"])
    tl_x0, tl_x1 = 70.0, 1250.0

    def tx(t: float) -> float:
        return tl_x0 + float(t) / max(total_t, 1e-9) * (tl_x1 - tl_x0)

    parts: list[str] = []
    parts.append(
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" '
        f'viewBox="0 0 {width} {height}" font-family="Noto Sans CJK SC, WenQuanYi Zen Hei, '
        f'Microsoft YaHei, PingFang SC, sans-serif">'
    )
    parts.append('<rect width="100%" height="100%" fill="#fbfcfe"/>')
    parts.append(
        f'<text x="70" y="38" font-size="24" font-weight="700" fill="#1f2937">'
        f'种质资源库数字展厅 · 声源方位与能量分布诊断视图</text>'
    )
    parts.append(
        f'<text x="70" y="62" font-size="13" fill="#6b7280">'
        f'路线 {escape(str(params["route_id"]))} · 固定种子 {params["master_seed"]} · '
        f'{len(scene.sources)} 件标本声源 · {render.gains.shape[2]} 声道 VBAP · '
        f'{scene.route["n_frames"]} 帧</text>'
    )

    # ---- Hall schematic -------------------------------------------------
    parts.append(f'<text x="{x0}" y="96" font-size="16" font-weight="700" fill="#1f2937">展厅分区示意（俯视，单位 m）</text>')
    hall_top = py(y_extent)
    hall_bottom = py(-y_extent)
    for zone in params["hall"]["zones"]:
        zx0 = px(float(zone["x_start_m"]))
        zx1 = px(float(zone["x_end_m"]))
        fill = ZONE_FILLS.get(zone["id"], "#f1f5f9")
        parts.append(
            f'<rect x="{zx0:.1f}" y="{hall_top:.1f}" width="{zx1 - zx0:.1f}" '
            f'height="{hall_bottom - hall_top:.1f}" fill="{fill}" stroke="#cbd5e1" stroke-width="1"/>'
        )
        parts.append(
            f'<text x="{(zx0 + zx1) / 2:.1f}" y="{hall_top + 20:.1f}" font-size="14" '
            f'font-weight="700" fill="#334155" text-anchor="middle">'
            f'{escape(zone["id"])} {escape(zone["name"])}</text>'
        )
    for boundary in (12.0, 24.0):
        bx = px(boundary)
        parts.append(
            f'<line x1="{bx:.1f}" y1="{hall_top:.1f}" x2="{bx:.1f}" y2="{hall_bottom:.1f}" '
            f'stroke="#94a3b8" stroke-width="1.6" stroke-dasharray="7 5"/>'
        )
        parts.append(
            f'<text x="{bx + 4:.1f}" y="{hall_bottom + 16:.1f}" font-size="11" fill="#64748b">'
            f'分区边界 x={boundary:.0f}m</text>'
        )
    parts.append(
        f'<line x1="{px(0):.1f}" y1="{py(0):.1f}" x2="{px(x_max):.1f}" y2="{py(0):.1f}" '
        f'stroke="#cbd5e1" stroke-width="1.2" stroke-dasharray="3 4"/>'
    )
    parts.append(
        f'<text x="{px(x_max) - 6:.1f}" y="{py(0) - 6:.1f}" font-size="11" fill="#94a3b8" text-anchor="end">中央通道 / 讲解员路径 y=0</text>'
    )
    for ry in hall["rack_y_m"]:
        ry = float(ry)
        parts.append(
            f'<line x1="{px(0):.1f}" y1="{py(ry):.1f}" x2="{px(x_max):.1f}" y2="{py(ry):.1f}" '
            f'stroke="#b08968" stroke-width="5" stroke-linecap="round" opacity="0.55"/>'
        )

    mismatch_ids = {row["narration_specimen_id"] for row in analysis.inconsistent_segments}
    star_ids: dict[str, str] = {}
    for zm in analysis.zone_mutations:
        for jump in zm.get("jump_events", [])[:1]:
            sid = jump.get("located_specimen_id")
            if sid:
                star_ids[sid] = f'分区突变 t={jump["peak_t_s"]:.1f}s'

    e_max = float(analysis.source_total_energy.max()) or 1.0
    category_by_id = {s.specimen_id: s.category_id for s in scene.sources}
    for source in scene.sources:
        sx, sy = px(float(source.position[0])), py(float(source.position[1]))
        energy_norm = float(analysis.source_total_energy[scene.source_ids.index(source.specimen_id)])
        radius = 4.2 + 5.5 * np.sqrt(energy_norm / e_max)
        color = _color_for_category(source.category_id)
        if source.specimen_id in mismatch_ids:
            parts.append(
                f'<circle cx="{sx:.1f}" cy="{sy:.1f}" r="{radius + 4.5:.1f}" fill="none" '
                f'stroke="#dc2626" stroke-width="2.2" opacity="0.9"/>'
            )
        parts.append(
            f'<circle cx="{sx:.1f}" cy="{sy:.1f}" r="{radius:.1f}" fill="{color}" '
            f'stroke="#1f2937" stroke-width="0.8" opacity="0.92">'
            f'<title>{escape(source.specimen_id)} {escape(source.category_name)} '
            f'{escape(source.zone_id)} 发射强度 {source.emission_amplitude:.3f}</title></circle>'
        )
        label_dy = -radius - 3 if source.position[1] > 0 else radius + 12
        parts.append(
            f'<text x="{sx:.1f}" y="{sy + label_dy:.1f}" font-size="8.5" fill="#374151" '
            f'text-anchor="middle">{source.specimen_id}</text>'
        )
        if source.specimen_id in star_ids:
            parts.append(_star(sx, sy, 11, "#f97316"))
            parts.append(
                f'<text x="{sx + 12:.1f}" y="{sy - 12:.1f}" font-size="11" font-weight="700" '
                f'fill="#c2410c">{escape(star_ids[source.specimen_id])}</text>'
            )

    # Route polyline (head track top view).
    route_pts = " ".join(
        f"{px(float(p[0])):.1f},{py(float(p[1])):.1f}" for p in scene.track.head_pos[::3]
    )
    parts.append(f'<polyline points="{route_pts}" fill="none" stroke="#2563eb" stroke-width="1.6" opacity="0.5"/>')
    start = scene.track.head_pos[0]
    end = scene.track.head_pos[-1]
    parts.append(f'<circle cx="{px(start[0]):.1f}" cy="{py(start[1]):.1f}" r="5" fill="#2563eb"/>')
    parts.append(f'<text x="{px(start[0]) + 8:.1f}" y="{py(start[1]) + 4:.1f}" font-size="11" fill="#1d4ed8">起点</text>')
    parts.append(f'<circle cx="{px(end[0]):.1f}" cy="{py(end[1]):.1f}" r="5" fill="#7c3aed"/>')
    parts.append(f'<text x="{px(end[0]) - 8:.1f}" y="{py(end[1]) + 18:.1f}" font-size="11" fill="#6d28d9" text-anchor="end">返程终点</text>')

    # Compact two-row legend strip in the header band (does not cover the hall).
    category_names = {s.category_id: s.category_name for s in scene.sources}
    parts.append('<rect x="548" y="74" width="702" height="60" rx="8" fill="#ffffff" stroke="#e2e8f0"/>')
    parts.append('<text x="562" y="98" font-size="12" font-weight="700" fill="#334155">图例</text>')
    legend_xs = [628, 728, 828, 928, 1028, 1128]
    for (cid, color), lx in zip(CATEGORY_COLORS.items(), legend_xs):
        parts.append(f'<circle cx="{lx}" cy="94" r="5" fill="{color}" stroke="#1f2937" stroke-width="0.6"/>')
        parts.append(
            f'<text x="{lx + 11}" y="98" font-size="11" fill="#374151">'
            f'{escape(category_names.get(cid, cid))}</text>'
        )
    parts.append('<circle cx="575" cy="120" r="6" fill="none" stroke="#dc2626" stroke-width="2"/>')
    parts.append(
        f'<text x="590" y="124" font-size="11" fill="#b91c1c">听感/讲解不一致标本（{len(mismatch_ids)}）</text>'
    )
    parts.append(_star(772, 120, 6, "#f97316"))
    parts.append('<text x="788" y="124" font-size="11" fill="#c2410c">分区边界方位突变定位</text>')
    parts.append('<line x1="952" y1="120" x2="982" y2="120" stroke="#2563eb" stroke-width="2.4" opacity="0.7"/>')
    parts.append('<circle cx="967" cy="120" r="4" fill="#2563eb"/>')
    parts.append('<text x="990" y="124" font-size="11" fill="#1d4ed8">讲解员路径</text>')
    parts.append('<line x1="1080" y1="120" x2="1112" y2="120" stroke="#b08968" stroke-width="5" stroke-linecap="round" opacity="0.7"/>')
    parts.append('<text x="1120" y="124" font-size="11" fill="#8a5a3b">标本架 y=±2.2m</text>')

    # ---- Azimuth bin bar chart ----------------------------------------
    chart_x, chart_y, chart_w, chart_h = 70.0, 408.0, 600.0, 230.0
    parts.append(f'<text x="{chart_x}" y="{chart_y - 14}" font-size="16" font-weight="700" fill="#1f2937">水平方位分箱能量分布（头坐标系，全路线累计）</text>')
    parts.append(f'<rect x="{chart_x}" y="{chart_y}" width="{chart_w}" height="{chart_h}" fill="#ffffff" stroke="#e2e8f0" rx="8"/>')
    bin_total = analysis.bin_total_energy
    b_max = float(bin_total.max()) or 1.0
    n_bins = len(analysis.bin_centers_deg)
    slot = chart_w / n_bins
    base_y = chart_y + chart_h - 34
    bar_max_h = chart_h - 64
    for b in range(n_bins):
        h = bar_max_h * float(bin_total[b]) / b_max
        bx = chart_x + b * slot + 6
        bw = slot - 12
        parts.append(
            f'<rect x="{bx:.1f}" y="{base_y - h:.1f}" width="{bw:.1f}" height="{h:.1f}" '
            f'fill="{_bin_bar_color(b, n_bins)}" rx="2"><title>方位中心 {analysis.bin_centers_deg[b]:.0f}° '
            f'累计能量 {bin_total[b]:.4f}</title></rect>'
        )
        parts.append(
            f'<text x="{bx + bw / 2:.1f}" y="{base_y + 14:.1f}" font-size="9.5" fill="#475569" '
            f'text-anchor="middle">{analysis.bin_centers_deg[b]:.0f}</text>'
        )
    parts.append(f'<line x1="{chart_x + 10}" y1="{base_y}" x2="{chart_x + chart_w - 10}" y2="{base_y}" stroke="#94a3b8"/>')
    parts.append(f'<text x="{chart_x + chart_w / 2}" y="{chart_y + chart_h - 6}" font-size="11" fill="#64748b" text-anchor="middle">方位角（度，0°=头正前，+90°=头右）</text>')

    # ---- Summary panel --------------------------------------------------
    sum_x, sum_y, sum_w, sum_h = 710.0, 408.0, 540.0, 230.0
    parts.append(f'<rect x="{sum_x}" y="{sum_y}" width="{sum_w}" height="{sum_h}" fill="#ffffff" stroke="#e2e8f0" rx="8"/>')
    parts.append(f'<text x="{sum_x + 18}" y="{sum_y + 28}" font-size="16" font-weight="700" fill="#1f2937">核对摘要</text>')
    max_energy_err = float(max(render.rel_error_norm.max(), render.rel_error_raw.max()))
    replay_ok = replay_report.get("consistent") if replay_report else None
    acc_ok = acceptance.get("all_passed") if acceptance else None
    first_t = (replay_report or {}).get("first_inconsistent_time_s")
    first_mismatch_text = "无" if first_t is None else f"{first_t:.2f}s"
    summary_lines = [
        f"声道配置：{render.gains.shape[2]} 声道（VBAP 环形扬声器），帧长 {params['trajectory']['dt_s']}s",
        f"能量守恒最大相对误差：{max_energy_err:.2e}（容差 {params['render']['energy_tol_rel']:.0e}）",
        f"回放 vs 实时：{'一致' if replay_ok else '不一致/未运行'}，最大角度差 "
        f"{(replay_report or {}).get('max_angle_diff_deg', float('nan')):.2e}°，"
        f"最大增益差 {(replay_report or {}).get('max_gain_diff', float('nan')):.2e}",
        f"首个不一致时刻：{first_mismatch_text}",
        f"焦点切换事件：{len(analysis.focus_switch_events)} 次；声像跳变簇：{len(analysis.pan_jump_events)} 个",
        f"分区边界方位突变标记：{len(analysis.zone_mutations)} 处跨越，"
        f"其中 {sum(1 for z in analysis.zone_mutations if z['mutation_detected'])} 处检出突变",
        f"讲解-听感不一致段落：{len(analysis.inconsistent_segments)} / {len(analysis.consistency_rows)}",
        f"验收总判定：{'全部通过' if acc_ok else ('未运行' if acc_ok is None else '存在失败项')}",
    ]
    for i, line in enumerate(summary_lines):
        parts.append(f'<text x="{sum_x + 18}" y="{sum_y + 56 + i * 22}" font-size="12.5" fill="#334155">{escape(line)}</text>')

    # ---- Timeline -------------------------------------------------------
    tl_y = 700.0
    parts.append(f'<text x="{tl_x0}" y="{tl_y - 18}" font-size="16" font-weight="700" fill="#1f2937">讲解路线时间线（绿=听感与讲解一致，红=不一致；橙针=声像跳变，蓝三角=分区跨越）</text>')
    parts.append(f'<rect x="{tl_x0}" y="{tl_y}" width="{tl_x1 - tl_x0}" height="30" fill="#f1f5f9" rx="4"/>')
    return_start_t = next((float(e["t_s"]) for e in scene.events if e["event_type"] == "return_start"), total_t * 0.8)
    parts.append(
        f'<rect x="{tx(return_start_t):.1f}" y="{tl_y}" width="{tl_x1 - tx(return_start_t):.1f}" '
        f'height="30" fill="#e9d5ff" opacity="0.55" rx="4"/>'
    )
    status_by_seg = {row["segment_index"]: row["status"] for row in analysis.consistency_rows}
    for seg in scene.narration:
        color = "#86efac" if status_by_seg.get(seg["segment_index"]) == "consistent" else "#fca5a5"
        a, b = tx(seg["start_s"]), tx(seg["end_s"])
        parts.append(
            f'<rect x="{a:.1f}" y="{tl_y + 4}" width="{max(b - a - 1, 1.5):.1f}" height="22" '
            f'fill="{color}" stroke="#ffffff" stroke-width="0.5">'
            f'<title>段 {seg["segment_index"]} {seg["specimen_id"]} {seg["start_s"]:.1f}-{seg["end_s"]:.1f}s</title></rect>'
        )
    for jump in analysis.pan_jump_events:
        jx = tx(jump["peak_t_s"])
        parts.append(
            f'<line x1="{jx:.1f}" y1="{tl_y - 6}" x2="{jx:.1f}" y2="{tl_y + 36}" '
            f'stroke="#ea580c" stroke-width="1.4" opacity="0.85"/>'
        )
    for ev in scene.events:
        if ev["event_type"] == "zone_boundary_cross":
            ex = tx(float(ev["t_s"]))
            parts.append(_triangle(ex, tl_y - 2, 6, "#2563eb"))
    for tick in range(0, int(total_t) + 1, 10):
        x = tx(float(tick))
        parts.append(f'<line x1="{x:.1f}" y1="{tl_y + 34}" x2="{x:.1f}" y2="{tl_y + 40}" stroke="#94a3b8"/>')
        parts.append(f'<text x="{x:.1f}" y="{tl_y + 54}" font-size="10" fill="#64748b" text-anchor="middle">{tick}s</text>')

    # ---- Inconsistent paragraph list -----------------------------------
    list_y = 800.0
    parts.append(f'<text x="70" y="{list_y}" font-size="16" font-weight="700" fill="#1f2937">受干扰段落与定位标本（前 12 条）</text>')
    if not analysis.inconsistent_segments:
        parts.append(f'<text x="70" y="{list_y + 26}" font-size="13" fill="#16a34a">所有讲解段落的听感焦点均与讲解词指向标本一致。</text>')
    else:
        for i, row in enumerate(analysis.inconsistent_segments[:12]):
            y = list_y + 26 + i * 17
            top = row["top_energy_sources"][0]
            line = (
                f'[{row["time_range_s"][0]:6.1f}-{row["time_range_s"][1]:6.1f}s] 讲解 {row["narration_specimen_id"]} '
                f'({row["zone_id"]}) → 听感焦点 {row["auditory_focus_specimen_id"]} '
                f'(能量占比 {top["energy_share"]:.0%})；能量比 {row["narrated_to_dominant_energy_ratio"]:.2f}'
            )
            parts.append(f'<text x="70" y="{y}" font-size="12" fill="#991b1b">{escape(line)}</text>')

    parts.append(
        f'<text x="70" y="{height - 14}" font-size="11" fill="#9ca3af">'
        f'由 gsb_audio 确定性流水线生成；坐标/角度公式见 src/gsb_audio/geometry.py 与 verify_acceptance.py。</text>'
    )
    parts.append("</svg>")
    return "\n".join(parts)


def _star(cx: float, cy: float, r: float, fill: str) -> str:
    points = []
    for i in range(10):
        radius = r if i % 2 == 0 else r * 0.45
        angle = -np.pi / 2 + i * np.pi / 5
        points.append(f"{cx + radius * np.cos(angle):.1f},{cy + radius * np.sin(angle):.1f}")
    return f'<polygon points="{" ".join(points)}" fill="{fill}" stroke="#7c2d12" stroke-width="0.8"/>'


def _triangle(cx: float, cy: float, r: float, fill: str) -> str:
    return f'<polygon points="{cx:.1f},{cy - r:.1f} {cx - r:.1f},{cy + r:.1f} {cx + r:.1f},{cy + r:.1f}" fill="{fill}"/>'


def write_diagnostic_svg(path: str | Path, **kwargs: Any) -> Path:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(build_diagnostic_svg(**kwargs), encoding="utf-8")
    return path


def write_diagnostic_png(path: str | Path, scene: Scene, analysis: AnalysisResult) -> Path | None:
    """Best-effort Matplotlib PNG companion; returns None if matplotlib absent."""
    try:
        import matplotlib

        matplotlib.use("Agg")
        import matplotlib.pyplot as plt
        from matplotlib import font_manager
    except Exception:
        return None

    try:
        cjk_candidates = [
            "WenQuanYi Micro Hei", "Noto Sans CJK SC", "Noto Sans CJK JP",
            "Source Han Sans SC", "Microsoft YaHei", "SimHei", "PingFang SC",
            "Droid Sans Fallback",
        ]
        available = {f.name for f in font_manager.fontManager.ttflist}
        chosen = [name for name in cjk_candidates if name in available]
        if not chosen:
            import os

            search_dirs = [
                Path(os.path.expanduser("~/.local/share/fonts")),
                Path(os.path.expanduser("~/.fonts")),
                Path("/usr/share/fonts"),
            ]
            for directory in search_dirs:
                if not directory.exists():
                    continue
                for font_path in directory.rglob("*"):
                    if font_path.suffix.lower() not in {".ttf", ".ttc", ".otf"}:
                        continue
                    stem = font_path.name.lower()
                    if any(token in stem for token in ("wqy", "noto", "cjk", "han", "yahei", "simhei", "microhei")):
                        try:
                            font_manager.fontManager.addfont(str(font_path))
                            family = font_manager.FontProperties(fname=str(font_path)).get_name()
                            if family not in chosen:
                                chosen.append(family)
                            break
                        except Exception:  # noqa: BLE001
                            continue
                if chosen:
                    break
        plt.rcParams["font.sans-serif"] = chosen + ["DejaVu Sans"]
        plt.rcParams["axes.unicode_minus"] = False
        fig = plt.figure(figsize=(15, 10), dpi=120)
        gs = fig.add_gridspec(3, 2, height_ratios=[1.5, 1.0, 1.0], hspace=0.45, wspace=0.25)
        ax_hall = fig.add_subplot(gs[0, :])
        ax_bin = fig.add_subplot(gs[1, 0])
        ax_tl = fig.add_subplot(gs[1, 1])
        ax_info = fig.add_subplot(gs[2, :])
        ax_info.axis("off")

        hall = scene.params["hall"]
        for zone in hall["zones"]:
            ax_hall.axvspan(float(zone["x_start_m"]), float(zone["x_end_m"]),
                            color=ZONE_FILLS.get(zone["id"], "#f1f5f9"), zorder=0)
            ax_hall.text((float(zone["x_start_m"]) + float(zone["x_end_m"])) / 2, 3.55,
                         f'{zone["id"]} {zone["name"]}', ha="center", fontsize=10, weight="bold")
        for b in (12.0, 24.0):
            ax_hall.axvline(b, color="#94a3b8", ls="--", lw=1.2)
        for ry in hall["rack_y_m"]:
            ax_hall.plot([0, hall["length_x_m"]], [float(ry), float(ry)], color="#b08968", lw=6, alpha=0.5)
        mismatch_ids = {r["narration_specimen_id"] for r in analysis.inconsistent_segments}
        e_max = float(analysis.source_total_energy.max()) or 1.0
        for source in scene.sources:
            idx = scene.source_ids.index(source.specimen_id)
            size = 60 + 260 * np.sqrt(analysis.source_total_energy[idx] / e_max)
            ax_hall.scatter(source.position[0], source.position[1], s=size,
                            c=_color_for_category(source.category_id), edgecolors="#1f2937", zorder=3)
            if source.specimen_id in mismatch_ids:
                ax_hall.scatter(source.position[0], source.position[1], s=size + 120, facecolors="none",
                                edgecolors="#dc2626", lw=2, zorder=4)
            ax_hall.text(source.position[0], source.position[1] + (0.32 if source.position[1] > 0 else -0.42),
                         source.specimen_id, ha="center", fontsize=7)
        track = scene.track
        ax_hall.plot(track.head_pos[:, 0], track.head_pos[:, 1], color="#2563eb", lw=1.4, alpha=0.6)
        ax_hall.set_xlim(-0.5, hall["length_x_m"] + 0.5)
        ax_hall.set_ylim(-4.2, 4.2)
        ax_hall.set_aspect("equal")
        ax_hall.set_title("Hall schematic: specimen sources, energy radius, mismatch rings", fontsize=13)
        ax_hall.set_xlabel("X (m, route)")
        ax_hall.set_ylabel("Y (m)")

        centers = analysis.bin_centers_deg
        ax_bin.bar(centers, analysis.bin_total_energy, width=26, color="#3b82f6", alpha=0.8)
        ax_bin.set_title("Horizontal azimuth energy bins (head frame, whole route)")
        ax_bin.set_xlabel("Azimuth (deg; 0=front, +90=right)")
        ax_bin.set_ylabel("Cumulative energy")
        ax_bin.set_xticks(centers[::2])

        total_t = float(track.t_s[-1])
        status_by_seg = {r["segment_index"]: r["status"] for r in analysis.consistency_rows}
        for seg in scene.narration:
            color = "#86efac" if status_by_seg.get(seg["segment_index"]) == "consistent" else "#fca5a5"
            ax_tl.barh(0, seg["end_s"] - seg["start_s"], left=seg["start_s"], height=0.5, color=color,
                       edgecolor="white", lw=0.4)
        for jump in analysis.pan_jump_events:
            ax_tl.axvline(jump["peak_t_s"], color="#ea580c", lw=1.0, alpha=0.8)
        for ev in scene.events:
            if ev["event_type"] == "zone_boundary_cross":
                ax_tl.axvline(float(ev["t_s"]), color="#2563eb", ls="--", lw=1.4)
        ax_tl.set_yticks([])
        ax_tl.set_xlim(0, total_t)
        ax_tl.set_title("Route timeline: green=aligned, red=mismatch, orange=pan jumps")
        ax_tl.set_xlabel("Time (s)")

        lines = [
            f"Sources={len(scene.sources)} channels={render_gain_channels(scene)} frames={scene.route['n_frames']}",
            f"Focus switches={len(analysis.focus_switch_events)} pan jumps={len(analysis.pan_jump_events)}",
            f"Inconsistent narration paragraphs={len(analysis.inconsistent_segments)}",
        ]
        for i, row in enumerate(analysis.inconsistent_segments[:8]):
            lines.append(
                f"#{i + 1} {row['time_range_s'][0]:.1f}-{row['time_range_s'][1]:.1f}s "
                f"narration={row['narration_specimen_id']} focus={row['auditory_focus_specimen_id']} "
                f"ratio={row['narrated_to_dominant_energy_ratio']:.2f}"
            )
        ax_info.text(0.01, 0.95, "\n".join(lines), va="top", ha="left", fontsize=10, family="monospace")

        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        fig.savefig(path, bbox_inches="tight")
        plt.close(fig)
        return path
    except Exception as exc:  # noqa: BLE001 - diagnostic PNG is best effort
        print(f"[diagnostics] PNG rendering skipped: {exc}")
        return None


def render_gain_channels(scene: Scene) -> int:
    return int(scene.params["render"]["channel_count"])
