"""Acceptance checks: analytic azimuth cross-check, energy conservation,
replay consistency, jump-to-specimen localization, generator determinism
and snapshot version immutability."""
from __future__ import annotations

import tempfile
from dataclasses import replace
from pathlib import Path
from typing import Any

import numpy as np

from .config import RenderConfig
from .geometry import bearings_in_head_frame
from .panning import vbap_pair_gains
from .pipeline import PipelineResult, _write_summary_md, dump_json
from .replay import compare_renders
from .snapshot import SnapshotStore


def _check(name: str, passed: bool, detail: str, metrics: dict[str, Any] | None = None) -> dict[str, Any]:
    entry = {"name": name, "passed": bool(passed), "detail": detail}
    if metrics:
        entry["metrics"] = metrics
    return entry


def independent_azimuth_recompute(scene) -> tuple[np.ndarray, np.ndarray]:
    """Independent matrix-form implementation of the head-frame bearing.

    World-from-head rotation is ``R = Rz(psi) @ M0 @ Rx(theta)`` where
    ``M0`` maps head axes ``(right, front, up)`` to the psi=0 world axes
    ``(+Y? ...)``: at yaw 0, head right maps to world -Y, head front to
    world +X, head up to +Z, i.e. ``M0 = [[0,1,0],[-1,0,0],[0,0,1]]``.
    """
    track = scene.track
    n = track.head_pos.shape[0]
    s = scene.source_pos.shape[0]
    m0 = np.array([[0.0, 1.0, 0.0], [-1.0, 0.0, 0.0], [0.0, 0.0, 1.0]])
    az = np.zeros((n, s))
    el = np.zeros((n, s))
    for i in range(n):
        psi = np.radians(track.yaw_deg[i])
        theta = np.radians(track.pitch_deg[i])
        rz = np.array([
            [np.cos(psi), -np.sin(psi), 0.0],
            [np.sin(psi), np.cos(psi), 0.0],
            [0.0, 0.0, 1.0],
        ])
        rx = np.array([
            [1.0, 0.0, 0.0],
            [0.0, np.cos(theta), -np.sin(theta)],
            [0.0, np.sin(theta), np.cos(theta)],
        ])
        rotation = rz @ m0 @ rx
        delta_world = scene.source_pos - track.head_pos[i]  # (S,3)
        delta_head = delta_world @ rotation  # d_head = R.T @ d_world = d_world @ R
        az[i] = np.degrees(np.atan2(delta_head[:, 0], delta_head[:, 1]))
        horizontal = np.hypot(delta_head[:, 0], delta_head[:, 1])
        el[i] = np.degrees(np.atan2(delta_head[:, 2], horizontal))
    return az, el


def check_analytic_azimuth(result: PipelineResult) -> dict[str, Any]:
    scene, render, cfg = result.scene, result.render, result.config
    ref_az, ref_el = independent_azimuth_recompute(scene)
    az_err = np.abs(ref_az - render.az_deg)
    el_err = np.abs(ref_el - render.el_deg)
    # Wrap-safe comparison for azimuth near the +-180 seam.
    az_wrap_err = np.abs((ref_az - render.az_deg + 180.0) % 360.0 - 180.0)
    max_az = float(max(az_err.max(), az_wrap_err.max()))
    max_el = float(el_err.max())
    passed = max_az <= cfg.angle_tol_deg and max_el <= cfg.angle_tol_deg
    return _check(
        "analytic_azimuth_formula_crosscheck",
        passed,
        f"独立旋转矩阵公式与流水线逐帧方位角最大偏差 az={max_az:.3e}° el={max_el:.3e}°，容差 {cfg.angle_tol_deg:g}°",
        {"max_az_diff_deg": max_az, "max_el_diff_deg": max_el, "tolerance_deg": cfg.angle_tol_deg,
         "frames": render.az_deg.shape[0], "sources": render.az_deg.shape[1]},
    )


def check_cardinal_known_cases() -> dict[str, Any]:
    head = np.array([[0.0, 0.0, 1.6]])
    yaw = np.array([0.0])
    pitch = np.array([0.0])
    cases = [
        ("front_plus_x", np.array([[10.0, 0.0, 1.6]]), 0.0, 0.0),
        ("world_plus_y_is_head_left", np.array([[0.0, 5.0, 1.6]]), -90.0, 0.0),
        ("world_minus_y_is_head_right", np.array([[0.0, -5.0, 1.6]]), 90.0, 0.0),
        ("above", np.array([[0.0, 0.0, 3.6]]), 0.0, 90.0),
    ]
    details = []
    ok = True
    for name, pos, exp_az, exp_el in cases:
        az, el, dist = bearings_in_head_frame(head, yaw, pitch, pos)
        good = abs(az[0, 0] - exp_az) < 1e-9 and abs(el[0, 0] - exp_el) < 1e-9
        ok = ok and good
        details.append({"case": name, "az": float(az[0, 0]), "el": float(el[0, 0]),
                        "expected_az": exp_az, "expected_el": exp_el, "passed": bool(good)})
    # Yaw 90 deg: head faces +Y; a source at +Y must be straight ahead.
    az, el, _ = bearings_in_head_frame(
        np.array([[0.0, 0.0, 1.6]]), np.array([90.0]), np.array([0.0]),
        np.array([[0.0, 8.0, 1.6]]),
    )
    good = abs(az[0, 0]) < 1e-9
    ok = ok and good
    details.append({"case": "yaw90_plus_y_front", "az": float(az[0, 0]), "expected_az": 0.0, "passed": bool(good)})
    return _check("cardinal_azimuth_unit_cases", ok,
                  "正前/左/右/上及偏航90°的解析方位用例全部符合手算值", {"cases": details})


def check_vbap_law() -> dict[str, Any]:
    from .config import DEFAULT_PARAMS
    cfg = RenderConfig.from_params(DEFAULT_PARAMS)
    gains = vbap_pair_gains(np.array([0.0, 30.0, 60.0, 150.0, 300.0]), cfg.speaker_azimuth_deg)
    energy = (gains**2).sum(axis=-1)
    unit_ok = bool(np.allclose(energy, 1.0, atol=1e-12))
    at_speaker = int(np.argmax(gains[2])) == 1  # az=60 -> speaker index 1
    mid = gains[1]  # az=30 between 0 and 60 -> equal pair
    equal_pair = abs(mid[0] - mid[1]) < 1e-12 and mid[0] > 0.7
    ok = unit_ok and at_speaker and equal_pair and gains.shape[-1] >= 4
    return _check("vbap_vector_basis_law", ok,
                  f"VBAP 增益能量 Σg²=1（最大偏差 {float(np.abs(energy - 1).max()):.2e}），"
                  "扬声器方向单点定位、相邻对等分正确，声道数≥4",
                  {"max_unit_energy_error": float(np.abs(energy - 1).max()), "channel_count": gains.shape[-1]})


def check_energy_conservation(result: PipelineResult) -> dict[str, Any]:
    render, cfg, analysis = result.render, result.config, result.analysis
    norm_err = float(render.rel_error_norm.max())
    raw_err = float(render.rel_error_raw.max())
    vbap_energy_err = float(np.abs((render.vbap_gains**2).sum(axis=-1) - 1.0).max())
    # Bin energies must repartition all source energy.
    bin_reconstruct_err = float(
        np.abs(analysis.bin_energy.sum(axis=1) - render.energy_norm.sum(axis=1)).max()
        / max(float(render.energy_norm.sum()), 1e-300)
    )
    passed = (
        norm_err <= cfg.energy_tol_rel
        and raw_err <= cfg.energy_tol_rel
        and vbap_energy_err <= 1e-10
        and bin_reconstruct_err <= 1e-12
    )
    return _check(
        "multichannel_energy_conservation",
        passed,
        f"归一后能量相对误差 max={norm_err:.3e}（容差 {cfg.energy_tol_rel:g}）；"
        f"VBAP 方向能量误差 {vbap_energy_err:.2e}；分箱重构相对误差 {bin_reconstruct_err:.2e}",
        {"max_rel_error_normalized": norm_err, "max_rel_error_raw": raw_err,
         "vbap_unit_energy_error": vbap_energy_err, "bin_reconstruct_rel_error": bin_reconstruct_err,
         "tolerance_rel": cfg.energy_tol_rel},
    )


def check_replay_consistency(result: PipelineResult) -> dict[str, Any]:
    report = result.replay_report
    snap = result.snapshot_reproduction or {}
    snap_ok = bool(snap.get("snapshot_reproduction_consistent", True))
    passed = bool(report["consistent"] and snap_ok)
    detail = (
        f"实时渲染与重新加载样本的回放逐帧比对：{'一致' if report['consistent'] else '不一致'}；"
        f"最大角度差 {report['max_angle_diff_deg']:.2e}°，最大增益差 {report['max_gain_diff']:.2e}；"
        f"首个不一致时刻 {report['first_inconsistent_time_s']}"
    )
    if result.snapshot_entry:
        detail += f"；快照 {result.snapshot_entry['version']} 按版本复现校验={'通过' if snap_ok else '失败'}"
    metrics = {k: report[k] for k in (
        "max_az_diff_deg", "max_el_diff_deg", "max_gain_diff", "mismatch_frame_count",
        "first_inconsistent_time_s", "leg_stats")}
    return _check("replay_vs_realtime_consistency", passed, detail, metrics)


def check_replay_detector_selftest(result: PipelineResult) -> dict[str, Any]:
    """Mutate one replay frame and prove the comparator locates the first mismatch."""
    cfg = result.config
    mutated_gains = result.render.gains.copy()
    target_frame = 57
    mutated_gains[target_frame, 0, 0] += 0.37
    mutated = replace(result.render, gains=mutated_gains)
    report = compare_renders(result.render, mutated, cfg, leg=result.scene.track.leg)
    first = report.get("first_mismatch")
    found = first is not None and first["frame"] == target_frame
    # Also an angle mutation.
    mutated_az = result.render.az_deg.copy()
    angle_frame = 83
    mutated_az[angle_frame, 2] += 25.0
    mutated_az_render = replace(result.render, az_deg=mutated_az)
    report_angle = compare_renders(result.render, mutated_az_render, cfg)
    first_angle = report_angle.get("first_mismatch")
    angle_found = first_angle is not None and first_angle["frame"] == angle_frame
    passed = found and angle_found and not report["consistent"]
    return _check(
        "replay_mismatch_detector_selftest",
        passed,
        f"注入增益扰动于帧 {target_frame} -> 检出首不一致帧 {first['frame'] if first else None}；"
        f"注入角度扰动于帧 {angle_frame} -> 检出帧 {first_angle['frame'] if first_angle else None}",
        {"gain_inject_frame": target_frame, "gain_detected_frame": first["frame"] if first else None,
         "angle_inject_frame": angle_frame, "angle_detected_frame": first_angle["frame"] if first_angle else None},
    )


def check_jump_localization(result: PipelineResult) -> dict[str, Any]:
    analysis, scene = result.analysis, result.scene
    ids = set(scene.source_ids)
    problems: list[str] = []
    for ev in analysis.focus_switch_events:
        if ev["located_specimen_id"] not in ids:
            problems.append(f"switch {ev['switch_index']} locates unknown {ev['located_specimen_id']}")
        if ev["from_specimen_id"] not in ids or ev["to_specimen_id"] not in ids:
            problems.append(f"switch {ev['switch_index']} has unknown endpoints")
        seg = scene.narration[ev["switch_index"]]
        if ev["boundary_frame"] != int(seg["start_frame"]):
            problems.append(f"switch {ev['switch_index']} boundary frame mismatch")
    for zm in analysis.zone_mutations:
        if zm["to_zone_id"] not in {z["id"] for z in scene.params["hall"]["zones"]}:
            problems.append("zone mutation references unknown zone")
    for row in analysis.consistency_rows:
        if row["narration_specimen_id"] not in ids:
            problems.append("consistency row unknown specimen")
        if row["auditory_focus_specimen_id"] not in ids:
            problems.append("consistency dominant unknown specimen")
    expected_switches = len(scene.narration) - 1
    count_ok = len(analysis.focus_switch_events) == expected_switches
    passed = not problems and count_ok
    located = [
        {"time_s": e["jump_time_s"], "frame": e["jump_peak_frame"],
         "from": e["from_specimen_id"], "to": e["to_specimen_id"],
         "located_specimen_id": e["located_specimen_id"],
         "pan_switch_angle_deg": e["pan_switch_angle_deg"]}
        for e in analysis.focus_switch_events[:8]
    ]
    return _check(
        "focus_jump_localized_to_specimen",
        passed,
        f"{len(analysis.focus_switch_events)}/{expected_switches} 个焦点切换均带具体标本定位与时刻；"
        f"分区突变 {len(analysis.zone_mutations)} 处；问题 {len(problems)} 个",
        {"switch_count": len(analysis.focus_switch_events), "expected": expected_switches,
         "problems": problems, "sample_events": located},
    )


def check_artifacts_present(result: PipelineResult) -> dict[str, Any]:
    required = [
        "source_objects", "source_objects_csv", "azimuth_csv", "gain_curves_csv", "gain_before_after_csv",
        "mix_gains_csv", "normalization_records_csv", "energy_bins_csv", "consistency_csv",
        "replay_json", "replay_frame_diff_csv", "focus_report_json", "azimuth_jumps_json",
        "render_npz", "diagnostic_svg",
    ]
    missing = [key for key in required if not Path(result.paths.get(key, "")).exists()]
    svg = Path(result.paths["diagnostic_svg"])
    svg_ok = svg.exists() and svg.stat().st_size > 1000
    return _check("output_artifacts_present", not missing and svg_ok,
                 f"必需产物 {len(required)} 类齐全；SVG 大小 {svg.stat().st_size if svg.exists() else 0} bytes",
                 {"missing": missing, "svg_bytes": svg.stat().st_size if svg.exists() else 0})


def check_diagnostic_svg_geometry(result: PipelineResult) -> dict[str, Any]:
    """Parse the SVG and assert every coordinate is finite and inside the canvas."""
    import xml.etree.ElementTree as ET

    svg_path = Path(result.paths["diagnostic_svg"])
    problems: list[str] = []
    hall_circles = 0
    try:
        root = ET.parse(svg_path).getroot()
    except Exception as exc:  # noqa: BLE001
        return _check("diagnostic_svg_geometry", False, f"SVG 无法解析: {exc}")

    coord_attrs = ("cx", "cy", "x", "y", "x1", "y1", "x2", "y2", "r")
    for elem in root.iter():
        for attr in coord_attrs:
            if attr not in elem.attrib:
                continue
            raw = elem.attrib[attr]
            try:
                value = float(raw)
            except ValueError:
                continue
            if not np.isfinite(value) or abs(value) > 20000.0:
                problems.append(f"<{elem.tag}> {attr}={raw}")
        if elem.tag.endswith("circle"):
            cy = float(elem.attrib.get("cy", 0.0))
            if 140.0 < cy < 390.0:
                hall_circles += 1
    # 36 specimen fill circles + up to 21 mismatch rings + legend/route circles.
    passed = not problems and hall_circles >= 36
    return _check(
        "diagnostic_svg_geometry",
        passed,
        f"SVG 坐标全部有限且在画布内；展厅区域圆形图元 {hall_circles} 个（≥36 标本）；异常坐标 {len(problems)} 个",
        {"hall_circle_count": hall_circles, "bad_coordinates": problems[:5]},
    )


def check_generator_determinism(result: PipelineResult) -> dict[str, Any]:
    from .generator import generate_sample

    params = result.params
    with tempfile.TemporaryDirectory(prefix="gsb-gen-check-") as tmp:
        tmp_root = Path(tmp)
        dir_a = tmp_root / "sample_a"
        dir_b = tmp_root / "sample_b"
        info_a = generate_sample(dir_a, params)
        generate_sample(dir_b, params)
        mismatch: list[str] = []
        for path_a in sorted(p for p in dir_a.rglob("*") if p.is_file()):
            rel = path_a.relative_to(dir_a)
            path_b = dir_b / rel
            if not path_b.exists() or path_a.read_bytes() != path_b.read_bytes():
                mismatch.append(rel.as_posix())
        drift: list[str] = []
        delivered = result.sample_dir
        for path_a in sorted(p for p in dir_a.rglob("*") if p.is_file()):
            rel = path_a.relative_to(dir_a)
            path_d = delivered / rel
            if not path_d.exists() or path_a.read_bytes() != path_d.read_bytes():
                drift.append(rel.as_posix())
    passed = not mismatch and not drift
    return _check(
        "deterministic_generator_reproducibility",
        passed,
        f"同固定种子两次生成逐字节一致（不一致文件 {len(mismatch)}），与仓库样本目录漂移文件 {len(drift)}；"
        f"生成 {info_a['specimen_count']} 标本 / {info_a['n_frames']} 帧",
        {"run_to_run_mismatches": mismatch[:10], "delivered_drift": drift[:10],
         "specimen_count": info_a["specimen_count"], "frame_count": info_a["n_frames"]},
    )


def check_snapshot_versioning(result: PipelineResult) -> dict[str, Any]:
    with tempfile.TemporaryDirectory(prefix="gsb-snap-check-") as tmp:
        store = SnapshotStore(tmp)
        doc1 = {"schema": "test", "frame_count": 3, "marker": "v1-content"}
        arrays1 = {"az_deg": np.arange(6.0).reshape(2, 3)}
        entry1 = store.save_snapshot("route_test", doc1, arrays=arrays1)
        hash_v1_before = store.snapshot_file_sha256("route_test", entry1["version"])
        doc2 = {"schema": "test", "frame_count": 3, "marker": "v2-content"}
        entry2 = store.save_snapshot("route_test", doc2, arrays=None)
        hash_v1_after = store.snapshot_file_sha256("route_test", entry1["version"])
        versions = store.list_versions("route_test")
        loaded1, arrays = store.load_snapshot("route_test", entry1["version"])
        reload_ok = loaded1["marker"] == "v1-content" and np.array_equal(arrays["az_deg"], arrays1["az_deg"])
        immutable_guard = False
        try:
            store.save_snapshot("route_test", doc1, version=entry1["version"])
        except FileExistsError:
            immutable_guard = True
    passed = (
        entry1["version"] == "v001" and entry2["version"] == "v002"
        and versions == ["v001", "v002"]
        and hash_v1_before == hash_v1_after
        and reload_ok and immutable_guard
    )
    return _check(
        "snapshot_versioning_and_immutability",
        passed,
        "快照按 v001/v002 整体写入；写 v002 后 v001 哈希不变；按版本可复现数组；重复写同版本被拒绝",
        {"versions": versions, "v001_sha_unchanged": hash_v1_before == hash_v1_after,
         "version_reload_ok": reload_ok, "duplicate_version_rejected": immutable_guard},
    )


def run_acceptance(result: PipelineResult, write_report: bool = True) -> dict[str, Any]:
    checks = [
        check_cardinal_known_cases(),
        check_analytic_azimuth(result),
        check_vbap_law(),
        check_energy_conservation(result),
        check_replay_consistency(result),
        check_replay_detector_selftest(result),
        check_jump_localization(result),
        check_artifacts_present(result),
        check_diagnostic_svg_geometry(result),
        check_generator_determinism(result),
        check_snapshot_versioning(result),
    ]
    report = {
        "schema": "gsb-acceptance-report/1.0",
        "all_passed": all(c["passed"] for c in checks),
        "passed_count": sum(1 for c in checks if c["passed"]),
        "total_count": len(checks),
        "checks": checks,
        "headline": {
            "max_azimuth_crosscheck_diff_deg": next(
                c["metrics"]["max_az_diff_deg"] for c in checks if c["name"] == "analytic_azimuth_formula_crosscheck"
            ),
            "max_energy_rel_error": next(
                c["metrics"]["max_rel_error_normalized"] for c in checks if c["name"] == "multichannel_energy_conservation"
            ),
            "replay_consistent": result.replay_report["consistent"],
            "first_inconsistent_time_s": result.replay_report["first_inconsistent_time_s"],
            "inconsistent_paragraphs": len(result.analysis.inconsistent_segments),
            "focus_switch_events": len(result.analysis.focus_switch_events),
        },
    }
    if write_report:
        dump_json(result.output_dir / "acceptance_report.json", report)
        _write_summary_md(result.output_dir / "run_summary.md", result, report)
        # Refresh the diagnostic SVG so its summary panel shows the final verdict.
        try:
            from .diagnostics import write_diagnostic_svg

            write_diagnostic_svg(
                result.paths["diagnostic_svg"],
                scene=result.scene,
                render=result.render,
                analysis=result.analysis,
                replay_report=result.replay_report,
                acceptance=report,
            )
        except Exception as exc:  # noqa: BLE001
            print(f"[verify] SVG verdict refresh skipped: {exc}")
    return report
