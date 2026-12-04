#!/usr/bin/env python3
"""验收自查：对照题目验收标准校验全部产物与关键因果链。

用法：
    venv/bin/python acceptance_check.py
退出码 0 表示全部通过；结果写入 output/acceptance_summary.json。
"""
from __future__ import annotations

import csv
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT / "src"))

from dougong import config, pngio  # noqa: E402
from dougong import generator as gen  # noqa: E402

TABLE = config.TABLE_DIR
IMAGE = config.IMAGE_DIR
SNAP = config.SNAPSHOT_DIR


def read_csv(name: str) -> list[dict[str, str]]:
    path = TABLE / name
    if not path.exists():
        return []
    with path.open(encoding="utf-8-sig", newline="") as fh:
        return list(csv.DictReader(fh))


def read_json(name: str):
    return json.loads((TABLE / name).read_text(encoding="utf-8"))


def _offsets_from_manifest(sample_dir: Path) -> dict[str, int]:
    manifest = json.loads((sample_dir / "manifest.json").read_text(encoding="utf-8"))
    offsets: dict[str, int] = {}
    off = 0
    for info in manifest["components"]:
        offsets[info["cid"]] = off
        off += int(info["triangles"])
    return offsets


def run_checks() -> dict:
    checks: list[dict] = []

    def add(name: str, ok: bool, detail: str) -> None:
        checks.append({"name": name, "passed": bool(ok), "detail": detail})
        print(f"[{'PASS' if ok else 'FAIL'}] {name}: {detail}")

    # 1. 产物完整性
    required = [
        TABLE / "vertex_normals.csv", TABLE / "tangent_bases.csv",
        TABLE / "tangent_markers.csv", TABLE / "seam_flip_list.csv",
        TABLE / "seam_flip_records.csv", TABLE / "seam_normal_jump_list.csv",
        TABLE / "seam_normal_angles.csv", TABLE / "seam_jump_group_by_seam.csv",
        TABLE / "seam_jump_group_by_region.csv", TABLE / "vertex_normal_check.csv",
        TABLE / "reference_error_vertices.csv", TABLE / "cross_annotation.csv",
        TABLE / "seam_diagnosis_summary.csv", TABLE / "snapshot_diff.json",
        TABLE / "texture_replace_compare.json", TABLE / "render_anomaly_summary.csv",
        config.REPORT_DIR / "构建报告.md",
        IMAGE / "render_v1_cam_seam_L1.png", IMAGE / "render_v1_cam_frieze.png",
        IMAGE / "render_texturefix_cam_frieze.png",
        SNAP / "v1" / "snapshot_manifest.json",
        SNAP / "v2_retest" / "snapshot_manifest.json",
        config.SAMPLE_V1_DIR / "seam_markers.json",
        config.SAMPLE_V1_DIR / "camera_poses.json",
    ]
    missing = [str(p.relative_to(ROOT)) for p in required if not p.exists()]
    add("outputs_complete", not missing,
        "全部关键产物存在" if not missing else f"缺失: {missing[:5]}")

    # 2. 生成器确定性 + 磁盘往返
    s_a = gen.build_scene(version="sample_v1")
    s_b = gen.build_scene(version="sample_v1")
    det = all(np.array_equal(a.V, b.V) and np.array_equal(a.F, b.F)
              and np.array_equal(a.UV, b.UV)
              for a, b in zip(s_a.components, s_b.components))
    from dougong.model import load_scene
    s_disk = load_scene(config.SAMPLE_V1_DIR)
    roundtrip = all(np.array_equal(a.V, b.V) and np.array_equal(a.F, b.F)
                    for a, b in zip(s_a.components, s_disk.components))
    add("generator_deterministic_and_io", det and roundtrip,
        f"同种子重建逐数组一致={det}；NPZ 落盘读回一致={roundtrip}；"
        f"构件 {len(s_disk.components)}、接缝 {len(s_disk.seams)}、相机 {len(s_disk.cameras)}")

    # 3. 参考法线误差
    err_rows = read_csv("vertex_normal_check.csv")
    by_comp: dict[str, list[float]] = {}
    for r in err_rows:
        by_comp.setdefault(r["component"], []).append(float(r["normal_error_deg"]))
    panel_err = np.array(by_comp["carved_panel"])
    panel_over = int((panel_err > config.REF_ANGLE_TOL_DEG).sum())
    clean_stats = {cid: (float(np.median(v)), float(np.percentile(v, 99)),
                         float(np.max(v)), int(np.sum(np.array(v) > config.REF_ANGLE_TOL_DEG)),
                         len(v))
                   for cid, v in by_comp.items() if cid != "carved_panel"}
    clean_ok = all(med < 1.0 and p99 < 9.0 and over / n < 0.03
                   for cid, (med, p99, mx, over, n) in clean_stats.items())
    add("reference_normal_errors", panel_over >= 40 and panel_err.max() > 20 and clean_ok,
        f"雕花板超限 {panel_over} 个、最大 {panel_err.max():.1f}°；"
        f"其余构件 (中位/p99/最大/超限数): "
        + "; ".join(f"{cid} {med:.2f}/{p99:.1f}/{mx:.1f}/{over}"
                    for cid, (med, p99, mx, over, n) in clean_stats.items()))
    err_v2 = None
    v2_check = config.SAMPLE_V2_RETEST_DIR
    if v2_check.exists():
        s_v2 = load_scene(v2_check)
        from dougong.normals import estimate_vertex_normals, angle_errors_deg
        pe = []
        for c in s_v2.components:
            if c.cid == "carved_panel":
                N, _, _, _ = estimate_vertex_normals(c.V, c.F)
                pe = angle_errors_deg(N, c.Nref)
        err_v2 = (int((pe > config.REF_ANGLE_TOL_DEG).sum()), float(pe.max()))
        gt_v1 = json.loads((config.SAMPLE_V1_DIR / "ground_truth.json").read_text(encoding="utf-8"))
        g1 = next(d for d in gt_v1["defects"] if d["id"] == "G1")
        g_ids = np.array(g1["vertex_ids"], dtype=np.int64)
        g_err = pe[g_ids]
        v1_err_vid = {int(r["vertex_local"]): float(r["normal_error_deg"])
                      for r in err_rows if r["component"] == "carved_panel"}
        g_v1_err = np.array([v1_err_vid.get(int(i), 0.0) for i in g_ids])
        g_v1_max, g_v2_max = float(g_v1_err.max()), float(g_err.max())
        g_fixed = g_v2_max < 9.0 and g_v1_max > 20 and g_v2_max < 0.5 * g_v1_max
        v1_panel_over = sum(1 for r in err_rows
                             if r["component"] == "carved_panel" and r["over_tol"] == "1")
        add("retest_panel_normals_fixed",
            g_fixed and err_v2[1] < 12 and err_v2[0] < v1_panel_over,
            f"G1 区域 {len(g_ids)} 顶点参考误差 v1 最大 {g_v1_max:.1f}° -> v2 {g_v2_max:.2f}°；"
            f"v2 雕花板全局超限 {err_v2[0]}（v1 {v1_panel_over}）、全局最大 {err_v2[1]:.2f}°")
    else:
        add("retest_panel_normals_fixed", False, "缺少 sample_v2_retest")

    # 4. 切线基无 NaN + 标记 + 负行列式
    tb_rows = read_csv("tangent_bases.csv")
    finite = all(all(np.isfinite(float(r[k])) for k in
                     ("T_x", "T_y", "T_z", "B_x", "B_y", "B_z", "Ntri_x", "Ntri_y", "Ntri_z", "basis_det"))
                for r in tb_rows)
    panel_det_neg = sum(1 for r in tb_rows if r["component"] == "carved_panel"
                        and float(r["basis_det"]) < -0.5)
    markers = read_csv("tangent_markers.csv")
    deg_markers = [m for m in markers if "uv_degenerate" in m["reasons"]]
    add("tangent_bases_robust", finite and len(tb_rows) > 30000 and panel_det_neg >= 2000
        and len(deg_markers) >= 3,
        f"切线行 {len(tb_rows)}、全部有限={finite}；雕花板 det<-.5 共 {panel_det_neg}；"
        f"UV 退化标记 {len(deg_markers)} 条（总标记 {len(markers)}）")

    # 5. 翻转清单
    flips = read_csv("seam_flip_list.csv")
    flip_records = read_csv("seam_flip_records.csv")
    flip_by_seam = {}
    for r in flip_records:
        if r["is_flip"] == "1":
            flip_by_seam[r["seam_id"]] = flip_by_seam.get(r["seam_id"], 0) + 1
    t1_ok = (len(flips) == 96 and all(r["seam_id"] == "SEAM-01" for r in flips)
             and all("basis_det_negative" in r["flip_discriminator"] for r in flips)
             and flip_by_seam == {"SEAM-01": 96})
    add("seam_flip_list_matches_T1", t1_ok,
        f"翻转清单 {len(flips)} 条；按接缝 {flip_by_seam}；判别依据均含行列式为负")

    # 6. 突变清单
    jumps = read_csv("seam_normal_jump_list.csv")
    jump_by_seam = {}
    for r in jumps:
        jump_by_seam[r["seam_id"]] = jump_by_seam.get(r["seam_id"], 0) + 1
    jump_ok = (jump_by_seam.get("SEAM-CD") == 48
               and 10 <= jump_by_seam.get("SEAM-02", 0) <= 25
               and jump_by_seam.get("SEAM-01", 0) == 0
               and jump_by_seam.get("SEAM-03", 0) == 0)
    add("seam_jump_list_matches", jump_ok, f"突变清单按接缝 {jump_by_seam}")

    # 7. 交叉标注 + 接缝诊断
    cross = read_csv("cross_annotation.csv")
    geo = [r for r in cross if r.get("diagnosis") == "geometry_survey_error_suspect"]
    diag = {r["seam_id"]: r for r in read_csv("seam_diagnosis_summary.csv")}
    diag_ok = (len(geo) >= 10 and all(r["nearest_seam_id"] == "SEAM-02" for r in geo)
               and diag.get("SEAM-02", {}).get("diagnosis") == "geometry_survey_fault"
               and diag.get("SEAM-01", {}).get("diagnosis") == "tangent_uv_flip_fault"
               and diag.get("SEAM-CD", {}).get("diagnosis") == "real_assembly_joint_angle")
    add("cross_annotation_root_cause", diag_ok,
        f"几何可疑顶点 {len(geo)} 个；SEAM-01={diag.get('SEAM-01',{}).get('diagnosis')}，"
        f"SEAM-02={diag.get('SEAM-02',{}).get('diagnosis')}，"
        f"SEAM-CD={diag.get('SEAM-CD',{}).get('diagnosis')}")

    # 8. 渲染异常与清单空间一致（SEAM-01 特写）
    gt = json.loads((config.SAMPLE_V1_DIR / "ground_truth.json").read_text(encoding="utf-8"))
    t1_tris = set(next(d for d in gt["defects"] if d["id"] == "T1")["tri_ids"])
    offsets = _offsets_from_manifest(config.SAMPLE_V1_DIR)
    t1_global = np.array(sorted(t + offsets["carved_panel"] for t in t1_tris))
    ang_path = IMAGE / "angle_v1_cam_seam_L1.npy"
    tri_path = IMAGE / "trimap_v1_cam_seam_L1.npy"
    if ang_path.exists() and tri_path.exists():
        ang = np.load(ang_path)
        trim = np.load(tri_path)
        t1_px = np.isin(trim, t1_global) & (ang >= 0)
        panel_lo, panel_hi = offsets["carved_panel"], offsets["carved_panel"] + 14400
        panel_global = np.arange(panel_lo, panel_hi)
        clean_ids = np.setdiff1d(panel_global, t1_global)
        clean_px = np.isin(trim, clean_ids) & (ang >= 0)
        t1_rate = float(np.mean(ang[t1_px] > config.ANOMALY_ANGLE_THRESHOLD_DEG))
        clean_rate = float(np.mean(ang[clean_px] > config.ANOMALY_ANGLE_THRESHOLD_DEG)) if clean_px.sum() else 0.0
        anom_px = (ang > config.ANOMALY_ANGLE_THRESHOLD_DEG) & (trim >= 0)
        anom_tri = trim[anom_px]
        majority_t1 = float(np.mean(np.isin(anom_tri, t1_global))) if len(anom_tri) else 0.0
        render_ok = t1_rate >= 0.35 and t1_rate > clean_rate + 0.15 and majority_t1 >= 0.5
        add("render_anomaly_matches_flip_zone", render_ok,
            f"SEAM-01 带异常率 {t1_rate:.2f} vs 干净面板 {clean_rate:.3f}；"
            f"异常像素中属 T1 三角形比例 {majority_t1:.2f}（阈值 {config.ANOMALY_ANGLE_THRESHOLD_DEG}°）")
    else:
        add("render_anomaly_matches_flip_zone", False, "缺少角度/三角形逐像素数组")

    # 9. 贴图更换对比
    tf = read_json("texture_replace_compare.json")
    fc = tf["zone_stats"]["carved_frieze"]
    tf_ok = (fc["anomaly_drop_percent"] >= 50
             and tf.get("geometry_snapshot_fingerprints_identical") is True
             and fc["v1"]["anomaly_pixels_frieze"] > fc["v2"]["anomaly_pixels_frieze"])
    add("texture_replace_clears_anomaly", tf_ok,
        f"挂落异常像素 v1={fc['v1']['anomaly_pixels_frieze']} -> v2={fc['v2']['anomaly_pixels_frieze']}，"
        f"下降 {fc['anomaly_drop_percent']}%；几何快照指纹一致={tf.get('geometry_snapshot_fingerprints_identical')}")

    # 10. 快照版本比对：仅 affected 构件更新且未受影响字节一致
    diff = read_json("snapshot_diff.json")
    snap_ok = (diff["updated_components"] == ["carved_panel"]
               and set(diff["unchanged_components"]) ==
               {"column", "dou_block", "arch_arm", "beam", "beam_top", "carved_frieze"}
               and diff["all_unchanged_files_byte_identical"] is True
               and diff["rows"][5]["normal_max_angle_deg"] > 1.0)
    add("snapshot_diff_only_affected_component", snap_ok,
        f"更新构件={diff['updated_components']}；不变={diff['unchanged_components']}；"
        f"未受影响文件字节一致={diff['all_unchanged_files_byte_identical']}；"
        f"carved_panel 法线最大变化={diff['rows'][5]['normal_max_angle_deg']}°")
    # 快照文件哈希与 manifest 一致（确定性写入）
    hash_ok = True
    for ver in ("v1", "v2_retest"):
        man = json.loads((SNAP / ver / "snapshot_manifest.json").read_text(encoding="utf-8"))
        import hashlib
        for cid, info in man["components"].items():
            sha = hashlib.sha256((SNAP / ver / info["file"]).read_bytes()).hexdigest()
            if sha != info["file_sha256"]:
                hash_ok = False
    add("snapshot_manifest_hashes", hash_ok, "两版本快照 NPZ 的 SHA256 与 manifest 全部一致")

    # 11. 图片可打开且非空
    img_ok = True
    img_detail = []
    for name in ["render_v1_cam_seam_L1.png", "render_v1_cam_frieze.png",
                 "render_v1_cam_overview_3q.png", "angle_v1_cam_seam_L1.png",
                 "render_texturefix_cam_frieze.png", "render_v2retest_cam_seam_L2_G.png"]:
        p = IMAGE / name
        try:
            arr = pngio.read_png(p)
            img_detail.append(f"{name}:{arr.shape}")
            if arr.size < 1000:
                img_ok = False
        except Exception as exc:  # noqa: BLE001
            img_ok = False
            img_detail.append(f"{name}:ERR {exc}")
    add("preview_images_valid", img_ok, "; ".join(img_detail))

    # 12. 渲染汇总覆盖 10 个相机且关键相机有异常
    render_rows = read_csv("render_anomaly_summary.csv")
    r_by_cam = {r["camera"]: int(r["anomaly_pixels"]) for r in render_rows}
    render_ok = (len(render_rows) == 10 and r_by_cam.get("cam_seam_L1", 0) > 1000
                 and r_by_cam.get("cam_frieze", 0) > 1000)
    add("all_cameras_rendered", render_ok,
        f"渲染相机 {len(render_rows)} 个；cam_seam_L1 异常像素 {r_by_cam.get('cam_seam_L1')}；"
        f"cam_frieze {r_by_cam.get('cam_frieze')}")

    all_passed = all(c["passed"] for c in checks)
    result = {"all_passed": all_passed,
              "generated_utc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
              "checks": checks}
    (config.OUTPUT_DIR / "acceptance_summary.json").write_text(
        json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"\n验收结果：{'全部通过 ✅' if all_passed else '存在失败项 ❌'}（{len(checks)} 项）")
    return result


if __name__ == "__main__":
    res = run_checks()
    sys.exit(0 if res["all_passed"] else 1)
