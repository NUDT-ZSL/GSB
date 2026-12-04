"""端到端流水线编排（业务要求 8）。

一个轮次对应一组铅条宽度配置：解析 -> 拓扑/边缘修正 -> 光谱着色 ->
亮度账目 -> 多视点合成 -> 可见性 -> 偏差热力 -> 异常标定 -> 持久化。
"""

from __future__ import annotations

from dataclasses import asdict
from pathlib import Path

from . import audit, persistence, report, spectral
from .compensation import settle_accounts
from .parser import parse_pieces
from .render import render_view
from .topology import build_topology
from .visibility import evaluate_visibility


def run_round(sample: dict, lead_width: float, round_id: str) -> dict:
    """执行单轮完整计算并返回全部中间产物与可入库行数据。"""
    config = sample["config"]
    spectral_config = spectral.default_spectral_config()

    valid_pieces, errors = parse_pieces(sample["pieces"])
    topology = build_topology(valid_pieces, lead_width, config.cell_size)
    errors.extend(topology.declared_mismatch)
    errors.sort(key=lambda e: (e.piece_id, e.code, e.detail))

    colors = spectral.colorize_all(valid_pieces, spectral_config)
    compensation = settle_accounts(topology, colors, config.seam_jump_threshold)
    review_items = audit.build_review_list(
        topology,
        compensation,
        config.neighborhood_dev_threshold,
        config.flux_loss_threshold,
    )
    distribution = audit.window_distribution(compensation)

    view_results = []
    for view in sample["views"]:
        rendered = render_view(
            view,
            topology,
            spectral_config,
            config.layer_spacing,
            config.gap_background,
        )
        rendered = evaluate_visibility(rendered, valid_pieces)
        rendered = audit.deviation_heatmap(rendered, topology, compensation)
        view_results.append(rendered)
        review_items.extend(
            audit.view_review_items(
                rendered,
                topology,
                compensation,
                config.neighborhood_dev_threshold,
            )
        )
    review_items.sort(key=lambda item: (item.piece_id, item.view_id))

    bundle = _build_bundle(
        round_id=round_id,
        lead_width=lead_width,
        config=config,
        topology=topology,
        colors=colors,
        compensation=compensation,
        review_items=review_items,
        distribution=distribution,
        errors=errors,
        view_results=view_results,
    )
    bundle["topology"] = topology
    bundle["colors"] = colors
    bundle["compensation"] = compensation
    bundle["view_results"] = view_results
    bundle["spectral_config"] = spectral_config
    return bundle


def _build_bundle(
    round_id,
    lead_width,
    config,
    topology,
    colors,
    compensation,
    review_items,
    distribution,
    errors,
    view_results,
) -> dict:
    piece_rows = []
    for pid in sorted(topology.pieces):
        account = compensation.accounts[pid]
        piece = topology.pieces[pid]
        rgb = colors[pid].rgb_linear
        piece_rows.append(
            (
                pid,
                piece.install_layer,
                piece.thickness_mm,
                piece.refractive_index,
                account.gross_area,
                account.raster_area,
                account.lead_area,
                account.overlapped_area,
                account.effective_area_pre,
                account.effective_area,
                account.intrinsic_luminance,
                account.flux_pre,
                account.flux_post,
                account.lead_compensation,
                rgb[0],
                rgb[1],
                rgb[2],
            )
        )
    seam_rows = [
        (
            jump.seam_id,
            jump.piece_a,
            jump.piece_b,
            next(s.length for s in topology.seams if s.seam_id == jump.seam_id),
            jump.jump,
            int(jump.exceeds),
        )
        for jump in compensation.seam_jumps
    ]
    overlap_rows = [
        (
            rel.front_id,
            rel.back_id,
            rel.front_layer,
            rel.back_layer,
            rel.overlapped_area,
        )
        for rel in topology.overlaps
    ]
    view_rows = [
        (
            vr.spec.view_id,
            vr.spec.width_px,
            vr.spec.height_px,
            vr.rays_hit,
            vr.rays_lead,
            vr.rays_gap,
            len(vr.conflicts),
        )
        for vr in view_results
    ]
    conflict_rows = [
        (
            c.view_id,
            c.pixel_x,
            c.pixel_y,
            c.winner_id,
            ",".join(c.loser_ids),
            c.depth_gap,
        )
        for vr in view_results
        for c in vr.conflicts
    ]
    visibility_rows = [
        (
            vr.spec.view_id,
            vis.piece_id,
            vis.state,
            vis.footprint_px,
            vis.visible_px,
            vis.visible_ratio,
            ",".join(vis.front_chain),
        )
        for vr in view_results
        for vis in (vr.visibility[pid] for pid in sorted(vr.visibility))
    ]
    review_rows = [
        (item.piece_id, item.source, item.deviation, item.view_id, item.detail)
        for item in review_items
    ]
    error_rows = [err.as_row() for err in errors]

    return {
        "round_id": round_id,
        "lead_width": lead_width,
        "cell_size": config.cell_size,
        "layer_spacing": config.layer_spacing,
        "seam_jump_threshold": config.seam_jump_threshold,
        "neighborhood_dev_threshold": config.neighborhood_dev_threshold,
        "flux_loss_threshold": config.flux_loss_threshold,
        "piece_count": len(topology.pieces),
        "total_flux_pre": compensation.total_flux_pre,
        "total_flux_post": compensation.total_flux_post,
        "total_compensation": compensation.total_compensation,
        "piece_rows": piece_rows,
        "seam_rows": seam_rows,
        "overlap_rows": overlap_rows,
        "view_rows": view_rows,
        "conflict_rows": conflict_rows,
        "visibility_rows": visibility_rows,
        "review_rows": review_rows,
        "error_rows": error_rows,
        "distribution": distribution,
        "errors": [asdict(err) for err in errors],
        "review_items": [asdict(item) for item in review_items],
        "seam_jumps": [asdict(jump) for jump in compensation.seam_jumps],
        "seam_count": len(topology.seams),
        "overlap_count": len(topology.overlaps),
        "error_count": len(errors),
    }


def persist_round(bundle: dict, out_dir: str | Path, db_name: str = "stainedglass.db") -> dict:
    """落盘单轮诊断数据并写入 SQLite。"""
    out = Path(out_dir)
    view_dir = out / bundle["round_id"]
    npz_paths: dict[str, str] = {}
    view_payloads = []
    for vr in bundle["view_results"]:
        npz_path = report.save_view_npz(vr, view_dir)
        report.save_heatmap_pgm(vr, view_dir)
        report.save_owner_ppm(vr, view_dir)
        npz_paths[vr.spec.view_id] = str(npz_path)
        view_payloads.append(
            {
                "view_id": vr.spec.view_id,
                "rays_hit": vr.rays_hit,
                "rays_lead": vr.rays_lead,
                "rays_gap": vr.rays_gap,
                "conflict_count": len(vr.conflicts),
                "visibility": [asdict(v) for v in vr.visibility.values()],
                "occlusion_order": vr.occlusion_order,
                "conflicts": [asdict(c) for c in vr.conflicts],
            }
        )

    conn = persistence.connect(out / db_name)
    persistence.save_round(conn, bundle["round_id"], bundle, npz_paths)
    conn.close()

    piece_payload = [
        {
            "piece_id": row[0],
            "install_layer": row[1],
            "gross_area": row[4],
            "raster_area": row[5],
            "lead_area": row[6],
            "overlapped_area": row[7],
            "effective_area_pre": row[8],
            "effective_area": row[9],
            "intrinsic_luminance": row[10],
            "flux_pre": row[11],
            "flux_post": row[12],
            "lead_compensation": row[13],
        }
        for row in bundle["piece_rows"]
    ]
    json_payload = {
        "round_id": bundle["round_id"],
        "lead_width": bundle["lead_width"],
        "piece_count": bundle["piece_count"],
        "seam_count": bundle["seam_count"],
        "overlap_count": bundle["overlap_count"],
        "error_count": bundle["error_count"],
        "distribution": bundle["distribution"],
        "piece_rows": piece_payload,
        "seam_jumps": bundle["seam_jumps"],
        "review_items": bundle["review_items"],
        "errors": bundle["errors"],
        "views": view_payloads,
    }
    report.save_json(json_payload, view_dir / "report.json")
    report.write_text_report(json_payload, view_dir / "report.txt")
    return {"npz_paths": npz_paths, "view_dir": str(view_dir)}
