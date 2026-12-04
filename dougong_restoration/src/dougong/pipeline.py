"""端到端流水线：生成样本 -> 法线/切线/接缝/核对 -> 渲染预览 -> 快照比对。"""
from __future__ import annotations

import csv
import json
import time
from pathlib import Path
from typing import Any

import numpy as np

from . import config, generator as gen, pngio
from .model import save_scene
from .normals import estimate_vertex_normals
from .tangent import build_triangle_bases
from .seams import analyze_seams
from .verify import reference_error_table, cross_annotate
from .snapshot import write_snapshot, diff_snapshots, snapshot_hash_fingerprint
from .raster import render_scene
from .overlay import tint_anomaly, draw_seam_overlay, draw_error_vertices, angle_colormap


def write_csv(path: Path, rows: list[dict[str, Any]], fields: list[str] | None = None) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    if not rows:
        if fields:
            with path.open("w", encoding="utf-8-sig", newline="") as fh:
                csv.DictWriter(fh, fieldnames=fields).writeheader()
        return
    if fields is None:
        fields = list(rows[0].keys())
        for row in rows[1:]:
            for k in row.keys():
                if k not in fields:
                    fields.append(k)
    with path.open("w", encoding="utf-8-sig", newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=fields, extrasaction="ignore")
        writer.writeheader()
        for row in rows:
            writer.writerow(row)


def analyze_scene(scene):
    """对场景跑法线 + 切线基，返回 smooth/bases 与合并数组。"""
    smooth: dict[str, tuple[np.ndarray, np.ndarray, np.ndarray]] = {}
    bases: dict[str, Any] = {}
    for comp in scene.components:
        n_smooth, area, count, _deg = estimate_vertex_normals(comp.V, comp.F)
        smooth[comp.cid] = (n_smooth, area, count)
        bases[comp.cid] = build_triangle_bases(comp, n_smooth)
    return smooth, bases


def global_component_offsets(scene) -> dict[str, int]:
    offsets: dict[str, int] = {}
    off = 0
    for comp in scene.components:
        offsets[comp.cid] = off
        off += len(comp.F)
    return offsets


def render_all_cameras(scene, smooth, bases, seam_analysis, annotated,
                       tag: str, image_dir: Path, save_npy: bool = True,
                       camera_filter: list[str] | None = None) -> list[dict]:
    """渲染全部（或指定）相机，保存预览/着色/热力图与逐像素诊断数组。"""
    image_dir.mkdir(parents=True, exist_ok=True)
    summary_rows = []
    cams = [c for c in scene.cameras if camera_filter is None or c.name in camera_filter]
    offsets = global_component_offsets(scene)
    cid_by_global_tri = []
    for comp in scene.components:
        cid_by_global_tri.extend([comp.cid] * len(comp.F))

    for cam in cams:
        t0 = time.time()
        res = render_scene(scene, cam, smooth, bases)
        dt = time.time() - t0
        preview = tint_anomaly(res["rgb_srgb"], res["anomaly_mask"])
        img_u8 = (np.clip(preview, 0, 1) * 255).astype(np.uint8)
        n_lines = draw_seam_overlay(img_u8, res["frame"], scene, seam_analysis)
        if annotated is not None:
            draw_error_vertices(img_u8, res["frame"], scene, annotated)

        prefix = f"render_{tag}_{cam.name}" if tag else f"render_{cam.name}"
        pngio.write_png(image_dir / f"{prefix}.png", img_u8)
        pngio.write_png(image_dir / f"shaded_{tag}_{cam.name}.png" if tag
                        else image_dir / f"shaded_{cam.name}.png",
                        (res["rgb_srgb"] * 255).astype(np.uint8))
        pngio.write_png(image_dir / f"angle_{tag}_{cam.name}.png" if tag
                        else image_dir / f"angle_{cam.name}.png",
                        angle_colormap(res["angle_map"]))
        if save_npy:
            np.save(image_dir / f"angle_{tag}_{cam.name}.npy" if tag
                    else image_dir / f"angle_{cam.name}.npy",
                    res["angle_map"].astype(np.float32))
            np.save(image_dir / f"trimap_{tag}_{cam.name}.npy" if tag
                    else image_dir / f"trimap_{cam.name}.npy",
                    res["tri_map"])

        anom_by_comp: dict[str, int] = {}
        if res["n_anomaly_pixels"] > 0:
            tri_ids = res["tri_map"][res["anomaly_mask"]]
            tri_ids = tri_ids[tri_ids >= 0]
            for ti in tri_ids:
                cid = cid_by_global_tri[int(ti)]
                anom_by_comp[cid] = anom_by_comp.get(cid, 0) + 1
        total_covered = max(res["n_pixels_covered"], 1)
        summary_rows.append({
            "camera": cam.name, "purpose": cam.purpose,
            "width": cam.width, "height": cam.height,
            "render_seconds": round(dt, 2),
            "covered_pixels": res["n_pixels_covered"],
            "anomaly_pixels": res["n_anomaly_pixels"],
            "anomaly_fraction_of_covered": round(res["n_anomaly_pixels"] / total_covered, 5),
            "seam_overlay_lines": n_lines,
            "anomaly_by_component": json.dumps(anom_by_comp, ensure_ascii=False),
        })
    return summary_rows


def run_all() -> dict[str, Any]:
    t_start = time.time()
    config.TABLE_DIR.mkdir(parents=True, exist_ok=True)
    config.IMAGE_DIR.mkdir(parents=True, exist_ok=True)
    config.SNAPSHOT_DIR.mkdir(parents=True, exist_ok=True)
    config.REPORT_DIR.mkdir(parents=True, exist_ok=True)
    summary: dict[str, Any] = {"thresholds": config.thresholds(), "stages": {}}

    # ---- 1. 生成并落盘 v1 样本 ----
    scene_v1 = gen.build_scene(version="sample_v1")
    manifest_v1 = save_scene(scene_v1, config.SAMPLE_V1_DIR)
    summary["stages"]["generate_v1"] = {"components": len(scene_v1.components),
                                         "seams": len(scene_v1.seams),
                                         "cameras": len(scene_v1.cameras)}

    # ---- 2. v1 法线 + 切线基 ----
    smooth_v1, bases_v1 = analyze_scene(scene_v1)
    norm_rows: list[dict] = []
    tangent_rows: list[dict] = []
    marker_rows: list[dict] = []
    npz_norm: dict[str, np.ndarray] = {}
    tb_T, tb_B, tb_N, tb_off = [], [], [], {}
    off = 0
    for comp in scene_v1.components:
        n_smooth, area, count = smooth_v1[comp.cid]
        tb = bases_v1[comp.cid]
        tb_off[comp.cid] = off
        npz_norm[f"N_{comp.cid}"] = n_smooth
        npz_norm[f"area_{comp.cid}"] = area
        npz_norm[f"count_{comp.cid}"] = count
        for vid in range(len(comp.V)):
            norm_rows.append({
                "component": comp.cid, "component_name": comp.name,
                "vertex_local": vid, "region": str(comp.region[vid]),
                "x": round(float(comp.V[vid, 0]), 5),
                "y": round(float(comp.V[vid, 1]), 5),
                "z": round(float(comp.V[vid, 2]), 5),
                "nx": round(float(n_smooth[vid, 0]), 6),
                "ny": round(float(n_smooth[vid, 1]), 6),
                "nz": round(float(n_smooth[vid, 2]), 6),
                "neighbor_area_m2": round(float(area[vid]), 8),
                "neighbor_triangle_count": int(count[vid]),
            })
        for ti in range(len(comp.F)):
            tangent_rows.append({
                "component": comp.cid, "triangle_local": ti,
                "T_x": round(float(tb.T[ti, 0]), 6), "T_y": round(float(tb.T[ti, 1]), 6),
                "T_z": round(float(tb.T[ti, 2]), 6),
                "B_x": round(float(tb.B[ti, 0]), 6), "B_y": round(float(tb.B[ti, 1]), 6),
                "B_z": round(float(tb.B[ti, 2]), 6),
                "Ntri_x": round(float(tb.Ntri[ti, 0]), 6),
                "Ntri_y": round(float(tb.Ntri[ti, 1]), 6),
                "Ntri_z": round(float(tb.Ntri[ti, 2]), 6),
                "basis_det": round(float(tb.det[ti]), 5),
                "basis_valid": int(bool(tb.valid[ti])),
                "det_uv": f"{tb.det_uv[ti]:.3e}",
                "uv_sine": f"{tb.uv_sine[ti]:.3e}",
            })
        for m in tb.markers:
            marker_rows.append(m)
        tb_T.append(tb.T); tb_B.append(tb.B); tb_N.append(tb.Ntri)
        off += len(comp.F)
    write_csv(config.TABLE_DIR / "vertex_normals.csv", norm_rows)
    write_csv(config.TABLE_DIR / "tangent_bases.csv", tangent_rows)
    write_csv(config.TABLE_DIR / "tangent_markers.csv", marker_rows,
              fields=["component", "triangle_local", "reasons", "det_uv",
                      "uv_sine", "uv_edge1_len", "uv_edge2_len"])
    np.savez_compressed(config.TABLE_DIR / "normal_field.npz", **npz_norm)
    np.savez_compressed(config.TABLE_DIR / "tangent_bases.npz",
                        T=np.vstack(tb_T), B=np.vstack(tb_B), Ntri=np.vstack(tb_N),
                        component_offsets=json.dumps(tb_off))
    summary["stages"]["normals_tangents"] = {
        "vertices": len(norm_rows), "triangles": len(tangent_rows),
        "tangent_markers": len(marker_rows),
        "det_negative_triangles": int(sum(1 for r in tangent_rows if float(r["basis_det"]) < -0.5)),
    }

    # ---- 3. 接缝翻转 + 突变 ----
    seam = analyze_seams(scene_v1, smooth_v1, bases_v1)
    write_csv(config.TABLE_DIR / "seam_flip_list.csv", seam["flip_list"])
    write_csv(config.TABLE_DIR / "seam_flip_records.csv", seam["flip_rows"])
    write_csv(config.TABLE_DIR / "seam_normal_jump_list.csv", seam["jump_list"])
    write_csv(config.TABLE_DIR / "seam_normal_angles.csv", seam["jump_rows"])
    write_csv(config.TABLE_DIR / "seam_jump_group_by_seam.csv", seam["by_seam"])
    write_csv(config.TABLE_DIR / "seam_jump_group_by_region.csv", seam["by_region"])
    summary["stages"]["seams"] = {
        "flip_records": len(seam["flip_list"]),
        "flip_by_seam": seam["flip_count_by_seam"],
        "jump_records": len(seam["jump_list"]),
        "jump_by_seam": {g["seam_id"]: g["jump_records"] for g in seam["by_seam"]},
    }

    # ---- 4. 解析参考核对 + 交叉标注 ----
    err_rows = reference_error_table(scene_v1, smooth_v1)
    over_rows = [r for r in err_rows if r["over_tol"] == 1]
    annotated, seam_diag = cross_annotate(scene_v1, err_rows, seam)
    write_csv(config.TABLE_DIR / "vertex_normal_check.csv", err_rows)
    write_csv(config.TABLE_DIR / "reference_error_vertices.csv", over_rows)
    write_csv(config.TABLE_DIR / "cross_annotation.csv", annotated)
    write_csv(config.TABLE_DIR / "seam_diagnosis_summary.csv", seam_diag)
    err_by_comp: dict[str, dict] = {}
    for r in err_rows:
        g = err_by_comp.setdefault(r["component"], {"vertices": 0, "over_tol": 0,
                                                   "max_err": 0.0, "sum_err": 0.0})
        g["vertices"] += 1
        g["over_tol"] += r["over_tol"]
        g["max_err"] = max(g["max_err"], r["normal_error_deg"])
        g["sum_err"] += r["normal_error_deg"]
    for g in err_by_comp.values():
        g["mean_err"] = round(g["sum_err"] / g["vertices"], 3)
        g["max_err"] = round(g["max_err"], 3)
        del g["sum_err"]
    summary["stages"]["reference_check"] = {"by_component": err_by_comp,
                                            "over_tol_total": len(over_rows)}
    summary["seam_diagnosis"] = seam_diag

    # ---- 5. v1 快照 ----
    man_v1 = write_snapshot(config.SNAPSHOT_DIR, "v1", scene_v1, smooth_v1, bases_v1,
                            note="基线样本（含 T1/T2/G1/X1 植入问题）")
    summary["stages"]["snapshot_v1"] = {"components": len(man_v1["components"])}

    # ---- 6. v1 全相机渲染 ----
    render_rows = render_all_cameras(scene_v1, smooth_v1, bases_v1, seam, annotated,
                                     tag="v1", image_dir=config.IMAGE_DIR)
    write_csv(config.TABLE_DIR / "render_anomaly_summary.csv", render_rows)
    summary["stages"]["render_v1"] = render_rows

    # ---- 7. v2 重测样本（修复 G1 几何粗差）+ 快照比对 ----
    scene_v2 = gen.build_scene(retest_fix=True, version="sample_v2_retest")
    save_scene(scene_v2, config.SAMPLE_V2_RETEST_DIR)
    smooth_v2, bases_v2 = analyze_scene(scene_v2)
    seam_v2 = analyze_seams(scene_v2, smooth_v2, bases_v2)
    err_v2 = reference_error_table(scene_v2, smooth_v2)
    over_v2 = [r for r in err_v2 if r["over_tol"] == 1]
    man_v2 = write_snapshot(config.SNAPSHOT_DIR, "v2_retest", scene_v2, smooth_v2,
                            bases_v2, note="重测后样本（carved_panel 测量粗差已修正）")
    diff = diff_snapshots(config.SNAPSHOT_DIR, "v1", "v2_retest")
    write_csv(config.TABLE_DIR / "snapshot_diff_v1_to_v2retest.csv", diff["rows"])
    write_csv(config.TABLE_DIR / "snapshot_update_list.csv",
              [{"component": cid, "status": "updated"} for cid in diff["updated_components"]]
              + [{"component": cid, "status": "unchanged"} for cid in diff["unchanged_components"]])
    (config.TABLE_DIR / "snapshot_diff.json").write_text(
        json.dumps(diff, ensure_ascii=False, indent=2), encoding="utf-8")
    # v2 关键视角复渲染（G1 特写 + 总览）
    annotated_v2, _ = cross_annotate(scene_v2, err_v2, seam_v2)
    render_v2_rows = render_all_cameras(
        scene_v2, smooth_v2, bases_v2, seam_v2, annotated_v2,
        tag="v2retest", image_dir=config.IMAGE_DIR,
        camera_filter=["cam_seam_L2_G", "cam_overview_3q", "cam_seam_L1"])
    write_csv(config.TABLE_DIR / "render_v2retest_summary.csv", render_v2_rows)
    err_v2_panel = [r for r in err_v2 if r["component"] == "carved_panel"]
    summary["stages"]["retest_v2"] = {
        "over_tol_total": len(over_v2),
        "panel_over_tol": sum(r["over_tol"] for r in err_v2_panel),
        "panel_max_err": max(r["normal_error_deg"] for r in err_v2_panel),
        "snapshot_diff": diff,
        "render_rows": render_v2_rows,
    }

    # ---- 8. 贴图更换场景（修复 X1）+ 挂落特写复渲染 ----
    scene_tf = gen.build_scene(texture_fix=True, version="sample_v2_texture")
    save_scene(scene_tf, config.SAMPLE_V2_TEXTURE_DIR)
    smooth_tf, bases_tf = analyze_scene(scene_tf)
    seam_tf = analyze_seams(scene_tf, smooth_tf, bases_tf)
    tf_rows = render_all_cameras(
        scene_tf, smooth_tf, bases_tf, seam_tf, None,
        tag="texturefix", image_dir=config.IMAGE_DIR,
        camera_filter=["cam_frieze"])
    # 几何快照指纹应与 v1 完全一致（仅贴图变化）
    fp_tf = snapshot_hash_fingerprint(scene_tf, smooth_tf, bases_tf)
    fp_v1 = snapshot_hash_fingerprint(scene_v1, smooth_v1, bases_v1)
    geometry_unchanged = all(fp_tf[c] == fp_v1[c] for c in fp_v1)
    # 挂落区域异常像素对比（用保存的角度/三角图在流水线内重算统计）
    tf_compare = _texture_compare(scene_v1, smooth_v1, bases_v1,
                                   scene_tf, smooth_tf, bases_tf)
    tf_compare["geometry_snapshot_fingerprints_identical"] = bool(geometry_unchanged)
    tf_compare["render_rows"] = tf_rows
    (config.TABLE_DIR / "texture_replace_compare.json").write_text(
        json.dumps(tf_compare, ensure_ascii=False, indent=2), encoding="utf-8")
    tf_csv_rows = []
    for zone, stats in tf_compare["zone_stats"].items():
        for metric in ("frieze_pixels", "angle_median", "angle_p90", "angle_max",
                       "anomaly_pixels_frieze", "anomaly_rate"):
            tf_csv_rows.append({"zone": zone, "metric": metric,
                                "v1_bad_texture": stats["v1"].get(metric),
                                "v2_replaced_texture": stats["v2"].get(metric)})
        tf_csv_rows.append({"zone": zone, "metric": "anomaly_drop_percent",
                            "v1_bad_texture": stats.get("anomaly_drop_percent"),
                            "v2_replaced_texture": ""})
    write_csv(config.TABLE_DIR / "texture_replace_compare.csv", tf_csv_rows)
    summary["stages"]["texture_replace"] = tf_compare

    summary["elapsed_seconds"] = round(time.time() - t_start, 1)
    (config.TABLE_DIR / "run_summary.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    return summary


def _texture_compare(scene_v1, smooth_v1, bases_v1, scene_tf, smooth_tf, bases_tf
                     ) -> dict[str, Any]:
    """对比坏贴图/换贴图后 cam_frieze 中挂落三角形的角度异常统计。"""
    cam = next(c for c in scene_v1.cameras if c.name == "cam_frieze")
    fr_v1 = scene_v1.component("carved_frieze")
    off = 0
    for comp in scene_v1.components:
        if comp.cid == "carved_frieze":
            break
        off += len(comp.F)
    fr_global = np.arange(off, off + len(fr_v1.F))

    def stats(scene, smooth, bases):
        res = render_scene(scene, cam, smooth, bases)
        tm, amap, am = res["tri_map"], res["angle_map"], res["anomaly_mask"]
        mask = np.isin(tm, fr_global) & (amap >= 0)
        ang = amap[mask]
        anom_fr = int((am & np.isin(tm, fr_global)).sum())
        return {"frieze_pixels": int(mask.sum()),
                "angle_median": round(float(np.median(ang)), 2),
                "angle_p90": round(float(np.percentile(ang, 90)), 2),
                "angle_max": round(float(ang.max()), 2),
                "anomaly_pixels_frieze": anom_fr,
                "anomaly_rate": round(anom_fr / max(int(mask.sum()), 1), 4)}

    s1 = stats(scene_v1, smooth_v1, bases_v1)
    s2 = stats(scene_tf, smooth_tf, bases_tf)
    drop = (1 - s2["anomaly_pixels_frieze"] / max(s1["anomaly_pixels_frieze"], 1)) * 100
    return {"zone_stats": {"carved_frieze": {"v1": s1, "v2": s2,
                                             "anomaly_drop_percent": round(drop, 1)}}}
