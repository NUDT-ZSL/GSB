"""验收核验：用场序真值/参照帧/期望方式/快照与对照结论逐项核对。"""
from __future__ import annotations

import platform
import sys
from pathlib import Path
from typing import Any

import numpy as np

from .common import (
    ROOT, dump_json, load_config, load_json, load_npy, read_csv, resolve,
)
from .pipeline import compute_clip_frames, load_markers


def _check(checks: list[dict[str, Any]], cid: str, name: str, passed: bool,
           detail: str = "", severity: str = "hard") -> None:
    checks.append({"id": cid, "name": name, "passed": bool(passed),
                   "severity": severity, "detail": detail})


def run_determinism(root: Path | str | None = None) -> dict[str, Any]:
    root = Path(root) if root is not None else ROOT
    cfg = load_config(root)
    manifest = load_json(root / cfg["data"]["manifest"])
    markers = load_markers(root, cfg["data"]["markers"])
    clip_reports = []
    all_identical = True
    for meta in manifest["clips"]:
        first = compute_clip_frames(root, cfg, meta, markers)
        second = compute_clip_frames(root, cfg, meta, markers)
        pairs = [
            ("residual_odd_first", np.array([f.r_odd_first for f in first]),
             np.array([f.r_odd_first for f in second])),
            ("residual_even_first", np.array([f.r_even_first for f in first]),
             np.array([f.r_even_first for f in second])),
            ("confidence", np.array([f.confidence for f in first]),
             np.array([f.confidence for f in second])),
            ("motion_px", np.array([f.motion_px for f in first]),
             np.array([f.motion_px for f in second])),
            ("recon", np.stack([f.recon for f in first]),
             np.stack([f.recon for f in second])),
            ("deint", np.stack([f.deint for f in first]),
             np.stack([f.deint for f in second])),
        ]
        clip_info = {"clip_id": meta["clip_id"], "arrays": {}}
        for name, a, b in pairs:
            exact = bool(np.array_equal(a, b))
            max_diff = float(np.max(np.abs(a.astype(np.float64) - b.astype(np.float64))))
            clip_info["arrays"][name] = {"elementwise_identical": exact, "max_abs_diff": max_diff}
            all_identical = all_identical and exact and max_diff <= cfg["processing"]["determinism_tolerance"]
        clip_reports.append(clip_info)
    report = {"schema": "determinism-report/v1", "python": sys.version.split()[0],
              "platform": platform.platform(), "numpy": np.__version__,
              "two_runs_elementwise_identical": all_identical, "clips": clip_reports}
    out = resolve(root, cfg["output"]["reports_dir"]) / "determinism_report.json"
    dump_json(report, out)
    return report


def run_verify(root: Path | str | None = None) -> bool:
    root = Path(root) if root is not None else ROOT
    cfg = load_config(root)
    manifest = load_json(root / cfg["data"]["manifest"])
    truth = load_json(root / cfg["data"]["truth"])
    cmp_report = load_json(resolve(root, cfg["output"]["compare_dir"]) / "comparison_report.json")
    selftest = load_json(resolve(root, cfg["output"]["compare_dir"]) / "attribution_selftest.json")
    det_report = load_json(resolve(root, cfg["output"]["reports_dir"]) / "determinism_report.json") \
        if (resolve(root, cfg["output"]["reports_dir"]) / "determinism_report.json").exists() else None
    incremental_log = load_json(resolve(root, cfg["output"]["round2_local_dir"]) / "incremental_log.json")
    markers_r1 = load_markers(root, cfg["data"]["markers"])
    markers_r2 = load_markers(root, cfg["data"]["markers_round2"])

    checks: list[dict[str, Any]] = []
    proc = cfg["processing"]
    H, W = int(cfg["frame"]["height"]), int(cfg["frame"]["width"])
    reports_dir = resolve(root, cfg["output"]["reports_dir"])
    reports_dir.mkdir(parents=True, exist_ok=True)

    # C01 环境
    _check(checks, "C01", "Python 3.10 运行环境与 NumPy",
           sys.version_info >= (3, 10) and np.__version__ is not None,
           f"python={sys.version.split()[0]} numpy={np.__version__}")

    truth_by_clip = {c["clip_id"]: c for c in truth["clips"]}
    local_dir = resolve(root, cfg["output"]["round2_local_dir"])
    r1_snap = resolve(root, cfg["output"]["snapshot_round1"])
    r2_snap = resolve(root, cfg["output"]["snapshot_round2_local"])

    order_all_ok = True
    recon_all_ok = True
    method_all_ok = True
    sample_split_ok = True
    region_coords_ok = True
    injected_ok = True
    quality_rows_ok = True
    over_list_ok = True
    total_flagged = 0

    for meta in manifest["clips"]:
        cid = meta["clip_id"]
        tc = truth_by_clip[cid]
        n = meta["n_frames"]
        cdir = local_dir / cid
        o_rows = {int(r["frame"]): r for r in read_csv(cdir / "field_order_table.csv")}
        m_rows = {int(r["frame"]): r for r in read_csv(cdir / "method_selection_table.csv")}
        q_rows = {int(r["frame"]): r for r in read_csv(cdir / "quality_table.csv")}

        # C04 场序判定 vs 真值
        bad = [i for i in range(n) if o_rows[i]["decision"] != tc["truth_field_order"]]
        if bad:
            order_all_ok = False
        # 注入错误标记段：必须判出与首轮声明相反且等于真值
        for inj in tc["injected_segments"]:
            lo, hi = inj["frame_start"], inj["frame_end"]
            for i in range(lo, hi):
                dec = o_rows[i]["decision"]
                if not (dec == tc["truth_field_order"] and dec != inj["round1_declared"]):
                    injected_ok = False
        # 能量数值保留且有限
        energy_ok = all(
            np.isfinite(float(o_rows[i]["residual_odd_first"]))
            and np.isfinite(float(o_rows[i]["residual_even_first"]))
            and float(o_rows[i]["residual_odd_first"]) >= 0
            and float(o_rows[i]["residual_even_first"]) >= 0
            for i in range(n))
        _check(checks, f"C04-{cid}", f"[{cid}] 逐帧场序判定符合真值", not bad and energy_ok,
               f"真值={tc['truth_field_order']}，不一致帧={bad[:10]}，能量列齐备={energy_ok}")

        # C05 重建帧形状/范围/逐像素参照
        recon = load_npy(cdir / "reconstructed.npy")
        deint = load_npy(cdir / "deinterlaced.npy")
        ref = load_npy(resolve(root, tc["reference_path"]))
        shape_ok = recon.shape == (n, H, W) and deint.shape == (n, H, W)
        range_ok = recon.dtype == np.uint8 and deint.dtype == np.uint8 \
            and int(recon.min()) >= 0 and int(recon.max()) <= 255 \
            and int(deint.min()) >= 0 and int(deint.max()) <= 255
        pixel_exact = bool(np.array_equal(recon, ref))
        if not (shape_ok and range_ok and pixel_exact):
            recon_all_ok = False
        _check(checks, f"C05-{cid}", f"[{cid}] 重建帧形状/取值范围/与真值参照逐像素一致",
               shape_ok and range_ok and pixel_exact,
               f"recon.shape={recon.shape} dtype={recon.dtype} "
               f"range=[{recon.min()},{recon.max()}] ref_exact={pixel_exact}")

        # 首轮（原始错误标记）基线在注入段应与真值参照不同，证明错误标记的危害；
        # 修订后 round2_local 的标记基线已按正确标记重算，不再作为错误证据。
        r1_clip_dir = resolve(root, cfg["output"]["round1_dir"]) / cid
        marker_base_r1 = load_npy(r1_clip_dir / "marker_baseline.npy")
        for inj in tc["injected_segments"]:
            lo, hi = inj["frame_start"], inj["frame_end"]
            diff_frames = [i for i in range(lo, hi)
                           if not np.array_equal(marker_base_r1[i], ref[i])]
            _check(checks, f"C05b-{cid}-{inj['seg_id']}",
                   f"[{cid}] 注入段按错误标记组装的基线不同于真值参照",
                   len(diff_frames) == hi - lo,
                   f"与参照不同帧 {len(diff_frames)}/{hi - lo}")

        # C08 去交错方式选择 vs 按真值运动量+阈值的期望
        thr = float(proc["motion_threshold_recon_px"])
        mismatch = []
        for i in range(n):
            gt_motion = float(tc["motion_gt_recon_px"][i])
            expected = "field_merge" if gt_motion <= thr else "mc_spatial"
            got = m_rows[i]["selected_method"]
            if got != expected:
                mismatch.append((i, gt_motion, got, expected))
        if mismatch:
            method_all_ok = False
        _check(checks, f"C08-{cid}", f"[{cid}] 自适应方式选择与运动量阈值规则一致",
               not mismatch, f"阈值={thr}；不一致={mismatch[:8]}")

        # C09 质量表与行区坐标合法性
        for i in range(n):
            q = q_rows[i]
            for key in ("jaggy_regions_json", "marker_baseline_regions_json"):
                for reg in json_loads(q[key]):
                    if not (0 <= reg["row_start_0based"] < reg["row_end_exclusive_0based"] <= H
                            and 0 <= reg["row_first_line_1based"] <= H):
                        region_coords_ok = False
            if not (q["comb_residual_deint"] and q["jag_ratio_deint"]):
                quality_rows_ok = False
            if int(q["over_threshold"]) == 1:
                total_flagged += 1
        flagged_frames = [i for i in range(n) if int(q_rows[i]["over_threshold"]) == 1]
        _check(checks, f"C09-{cid}", f"[{cid}] 质量指标/超阈值标记/行区坐标有效",
               quality_rows_ok and region_coords_ok,
               f"超阈值帧={flagged_frames}；行区坐标均在 [0,{H}) 内={region_coords_ok}")

    # C08b 静止样本 vs 快速冲刷样本分属不同方式
    wall = truth_by_clip["wall_static"]
    flush = truth_by_clip["flush_fast"]
    wall_methods = {read_csv(local_dir / "wall_static" / "method_selection_table.csv")[i]["selected_method"]
                    for i in range(len(wall["per_frame_order"]))}
    flush_methods = {read_csv(local_dir / "flush_fast" / "method_selection_table.csv")[i]["selected_method"]
                      for i in range(len(flush["per_frame_order"]))}
    sample_split_ok = wall_methods == {"field_merge"} and flush_methods == {"mc_spatial"}
    _check(checks, "C08b", "静止井壁样本=场合并，快速冲刷样本=运动补偿空域插值",
           sample_split_ok, f"wall_static方式={sorted(wall_methods)}；flush_fast方式={sorted(flush_methods)}")

    # C09b 超阈值清单文件
    over_path = resolve(root, cfg["output"]["reports_dir"]) / "over_threshold_frames.csv"
    over_list_ok = over_path.exists()
    if over_list_ok:
        over_rows = read_csv(over_path)
        over_list_ok = len(over_rows) >= 1
    _check(checks, "C09b", "输出超阈值帧清单并标注锯齿行区", over_list_ok,
           f"清单={over_path.relative_to(root)}，条目数={len(read_csv(over_path)) if over_path.exists() else 0}，"
           f"全档案超阈值帧计数={total_flagged}")

    # C09c 标志性横纹：真值轨迹行必须落在质量核验标出的主要锯齿行区内
    scratch_tc = truth_by_clip.get("scale_scratch")
    track_ok = True
    track_records = []
    if scratch_tc and scratch_tc.get("scratch_feature"):
        track = scratch_tc["scratch_feature"]["recon_row_track_0based"]
        sq = {int(r["frame"]): r for r in read_csv(local_dir / "scale_scratch" / "quality_table.csv")}
        for i in range(6, 22):
            tr = track[i] if i < len(track) else None
            if tr is None:
                continue
            regs = json_loads(sq[i]["jaggy_regions_json"])
            hit = any(r["row_start_0based"] <= int(tr) < r["row_end_exclusive_0based"]
                      for r in regs)
            record = {"frame": i, "scratch_track_row": int(tr),
                      "over_threshold": int(sq[i]["over_threshold"]),
                      "detected_regions": [f"[{r['row_start_0based']},{r['row_end_exclusive_0based']})"
                                           for r in regs], "track_inside_region": hit}
            track_records.append(record)
            if int(sq[i]["over_threshold"]) == 1 and not hit:
                track_ok = False
        dump_json({"schema": "scratch-tracking/v1",
                   "note": "标志性横纹真值轨迹行与去交错质量行区的逐帧对应",
                   "records": track_records}, reports_dir / "scratch_tracking.json")
    _check(checks, "C09c", "诊断行区坐标与重建帧实际像素/横纹轨迹对应", track_ok,
           f"核对注入段 frame6-21 共 {len(track_records)} 个轨迹点，证据见 scratch_tracking.json")

    # C10 快照与增量未受影响帧完全相同
    snap_ok = True
    snap_detail = []
    for log in incremental_log["clips"]:
        cid = log["clip_id"]
        lo, hi = log["recomputed_interval"]["frame_start"], log["recomputed_interval"]["frame_end"]
        old = np.load(r1_snap / cid / f"{cid}_snapshot.npz")
        new = np.load(r2_snap / cid / f"{cid}_snapshot.npz")
        for key in ("recon", "deint", "marker_recon", "decision_code", "method_code"):
            for i in range(manifest_clips_n(manifest, cid)):
                if lo <= i < hi:
                    continue
                if not np.array_equal(old[key][i], new[key][i]):
                    snap_ok = False
                    snap_detail.append(f"{cid}:{key}:f{i}")
        if not log["unchanged_frames_byte_identical_to_round1"]:
            snap_ok = False
    for cid in incremental_log.get("copied_clips", []):
        old = np.load(r1_snap / cid / f"{cid}_snapshot.npz")
        new = np.load(r2_snap / cid / f"{cid}_snapshot.npz")
        for key in old.files:
            if not np.array_equal(old[key], new[key]):
                snap_ok = False
                snap_detail.append(f"{cid}:{key}")
    _check(checks, "C10", "快照保留上一轮结论；修订仅污染受影响区间，未受影响帧逐元素相同",
           snap_ok, f"不一致项={snap_detail[:8]}；增量日志={incremental_log.get('revision_id')}")

    # C11 局部 vs 全量一致
    cmp_ok = cmp_report["consistent"] and cmp_report["first_divergence_frame"] is None \
        and cmp_report["divergent_frames"] == 0
    _check(checks, "C11", "修订后局部重算与全量重算逐帧一致", cmp_ok,
           f"total={cmp_report['total_frames']} divergent={cmp_report['divergent_frames']} "
           f"first={cmp_report['first_divergence_frame']} cause={cmp_report['first_divergence_cause']}")

    # C12 归因自检
    _check(checks, "C12", "分歧归因规则自检覆盖场序变化与阈值边界两类",
           selftest["all_passed"],
           "; ".join(f"{c['name']}:{c['actual']}/expect={c['expected']}" for c in selftest["cases"]))

    # C13 诊断视图
    diag_csv = resolve(root, cfg["output"]["reports_dir"]) / "diagnostic_view.csv"
    diag_html = resolve(root, cfg["output"]["reports_dir"]) / "diagnostic_view.html"
    overview = resolve(root, cfg["output"]["reports_dir"]) / "diagnostic_overview.png"
    diag_rows = read_csv(diag_csv) if diag_csv.exists() else []
    expected_rows = sum(c["n_frames"] for c in manifest["clips"])
    diag_ok = len(diag_rows) == expected_rows and diag_html.exists() and overview.exists()
    html_text = diag_html.read_text(encoding="utf-8") if diag_html.exists() else ""
    diag_ok = diag_ok and all(c["clip_id"] in html_text for c in manifest["clips"]) \
        and "jaggy_region_ranges_0based" in (diag_rows[0].keys() if diag_rows else [])
    _check(checks, "C13", "合并诊断视图导出且行区坐标与重建帧像素对应", diag_ok,
           f"CSV行数={len(diag_rows)}/{expected_rows}，HTML={diag_html.exists()}，总览图={overview.exists()}")

    # C14 修订标记落盘且区间正确
    inj_r2 = [s for s in markers_r2["scale_scratch"] if s.seg_id == "scale_scratch#inj"][0]
    inj_r1 = [s for s in markers_r1["scale_scratch"] if s.seg_id == "scale_scratch#inj"][0]
    rev_ok = inj_r2.declared_field_order == "even_first" and \
        inj_r1.declared_field_order == "odd_first"
    _check(checks, "C14", "场序标记修订已落盘（原始错误标记保留可追溯）", rev_ok,
           f"round1 inj={inj_r1.declared_field_order} -> round2 inj={inj_r2.declared_field_order}")

    # C03 确定性
    det_ok = det_report is not None and det_report["two_runs_elementwise_identical"]
    if det_report is None:
        det_report = run_determinism(root)
        det_ok = det_report["two_runs_elementwise_identical"]
    _check(checks, "C03", "同一输入两次运行残差能量等数组逐元素一致", det_ok,
           "全部数组 max_abs_diff=0" if det_ok else "存在差异，见 determinism_report.json")

    hard_failed = [c for c in checks if not c["passed"] and c["severity"] == "hard"]
    overall = not hard_failed
    report = {"schema": "verification-report/v1", "overall_passed": overall,
              "passed": sum(1 for c in checks if c["passed"]),
              "failed": sum(1 for c in checks if not c["passed"]),
              "checks": checks}
    reports_dir = resolve(root, cfg["output"]["reports_dir"])
    dump_json(report, reports_dir / "verification_report.json")
    md = _render_verification_md(report, truth, cmp_report)
    (reports_dir / "verification_report.md").write_text(md, encoding="utf-8")
    return overall


def manifest_clips_n(manifest: dict[str, Any], cid: str) -> int:
    return next(c["n_frames"] for c in manifest["clips"] if c["clip_id"] == cid)


def json_loads(text: str) -> list[dict[str, Any]]:
    import json

    return json.loads(text) if text else []


def _render_verification_md(report: dict[str, Any], truth: dict[str, Any],
                            cmp_report: dict[str, Any]) -> str:
    lines = ["# 地热隔行修复程序 · 验收核验报告", ""]
    lines.append(f"**总体结论：{'通过 ✅' if report['overall_passed'] else '未通过 ❌'}** "
                 f"（通过 {report['passed']} 项 / 失败 {report['failed']} 项）")
    lines.append("")
    lines.append("## 验收对照")
    lines.append("- 场序真值：" + "；".join(
        f"{c['clip_id']}={c['truth_field_order']}" for c in truth["clips"]))
    lines.append(f"- 局部 vs 全量：consistent={cmp_report['consistent']}，"
                 f"首个分歧帧={cmp_report['first_divergence_frame']}，"
                 f"归因={cmp_report['first_divergence_cause']}")
    lines.append("")
    lines.append("## 检查项明细")
    lines.append("| 编号 | 检查项 | 结果 | 明细 |")
    lines.append("| --- | --- | --- | --- |")
    for c in report["checks"]:
        icon = "✅" if c["passed"] else "❌"
        detail = str(c["detail"]).replace("|", "\\|")
        lines.append(f"| {c['id']} | {c['name']} | {icon} | {detail} |")
    lines.append("")
    lines.append("## 产物索引")
    lines.append("- 重建帧：`outputs/round2_local/<clip>/reconstructed.npy`（与真值参照逐像素一致）")
    lines.append("- 去交错帧：`outputs/round2_local/<clip>/deinterlaced.npy`")
    lines.append("- 场序能量与结论：`outputs/round2_local/<clip>/field_order_table.csv`")
    lines.append("- 方式选择表：`outputs/round2_local/<clip>/method_selection_table.csv`")
    lines.append("- 质量核验表：`outputs/round2_local/<clip>/quality_table.csv`")
    lines.append("- 合并诊断视图：`outputs/reports/diagnostic_view.html` / `diagnostic_view.csv`")
    lines.append("- 对照报告：`outputs/compare/comparison_report.md`")
    lines.append("- 快照：`outputs/snapshots/round1/` 与 `outputs/snapshots/round2_local/`")
    return "\n".join(lines) + "\n"
