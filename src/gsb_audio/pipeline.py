"""End-to-end pipeline: sample -> source objects -> bearings/gains ->
analysis -> replay comparison -> diagnostics -> versioned snapshot."""
from __future__ import annotations

import csv
import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import numpy as np

from .analysis import AnalysisResult, analyze_scene
from .config import RenderConfig, load_params
from .diagnostics import write_diagnostic_png, write_diagnostic_svg
from .panning import RenderResult
from .replay import compare_renders, compare_snapshot_arrays, replay_from_sample, render_scene
from .scene import Scene, build_scene, input_fingerprint, write_source_objects_json
from .snapshot import SnapshotStore


def json_default(value: Any) -> Any:
    if isinstance(value, np.ndarray):
        return value.tolist()
    if isinstance(value, (np.floating,)):
        return float(value)
    if isinstance(value, (np.integer,)):
        return int(value)
    if isinstance(value, Path):
        return str(value)
    raise TypeError(f"Object of type {type(value).__name__} is not JSON serializable")


def dump_json(path: Path, payload: Any) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2, default=json_default) + "\n",
        encoding="utf-8",
    )
    return path


@dataclass
class PipelineResult:
    sample_dir: Path
    output_dir: Path
    snapshot_dir: Path
    params: dict[str, Any]
    config: RenderConfig
    scene: Scene
    render: RenderResult
    analysis: AnalysisResult
    replay_report: dict[str, Any]
    snapshot_entry: dict[str, Any] | None = None
    snapshot_reproduction: dict[str, Any] | None = None
    paths: dict[str, str] = field(default_factory=dict)


def _write_azimuth_csv(path: Path, scene: Scene, render: RenderResult) -> None:
    ids = scene.source_ids
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle, lineterminator="\n")
        writer.writerow(["frame", "t_s", "leg", "specimen_id", "azimuth_deg", "elevation_deg", "distance_m"])
        for n in range(render.az_deg.shape[0]):
            leg = scene.track.leg[n]
            t = f"{scene.track.t_s[n]:.4f}"
            for s, sid in enumerate(ids):
                writer.writerow([
                    n, t, leg, sid,
                    f"{render.az_deg[n, s]:.9f}",
                    f"{render.el_deg[n, s]:.9f}",
                    f"{render.distance_m[n, s]:.6f}",
                ])


def _write_gain_curves_csv(path: Path, scene: Scene, render: RenderResult, config: RenderConfig) -> None:
    ids = scene.source_ids
    m = config.channel_count
    header = [
        "frame", "t_s", "leg", "specimen_id", "azimuth_deg", "elevation_deg",
        "distance_m", "emission", "directivity", "attenuation",
    ] + [f"gain_ch{k}" for k in range(m)]
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle, lineterminator="\n")
        writer.writerow(header)
        for n in range(render.gains.shape[0]):
            for s, sid in enumerate(ids):
                row = [
                    n, f"{scene.track.t_s[n]:.4f}", scene.track.leg[n], sid,
                    f"{render.az_deg[n, s]:.9f}", f"{render.el_deg[n, s]:.9f}",
                    f"{render.distance_m[n, s]:.6f}",
                    f"{scene.emission[s]:.6f}",
                    f"{render.directivity[n, s]:.6f}",
                    f"{render.attenuation[n, s]:.6f}",
                ]
                row += [f"{render.gains[n, s, k]:.10f}" for k in range(m)]
                writer.writerow(row)


def _write_before_after_csv(path: Path, scene: Scene, render: RenderResult, config: RenderConfig) -> None:
    ids = scene.source_ids
    m = config.channel_count
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle, lineterminator="\n")
        writer.writerow(["frame", "t_s", "specimen_id", "channel", "gain_raw_before_norm", "gain_normalized_after"])
        for n in range(render.gains_raw.shape[0]):
            t = f"{scene.track.t_s[n]:.4f}"
            for s, sid in enumerate(ids):
                for k in range(m):
                    writer.writerow([
                        n, t, sid, k,
                        f"{render.gains_raw[n, s, k]:.12g}",
                        f"{render.gains[n, s, k]:.12g}",
                    ])


def _write_normalization_records_csv(path: Path, scene: Scene, render: RenderResult) -> None:
    ids = scene.source_ids
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle, lineterminator="\n")
        writer.writerow([
            "frame", "t_s", "specimen_id", "energy_raw", "energy_target",
            "energy_normalized", "norm_factor", "rel_error_raw", "rel_error_normalized",
        ])
        for n in range(render.energy_raw.shape[0]):
            t = f"{scene.track.t_s[n]:.4f}"
            for s, sid in enumerate(ids):
                writer.writerow([
                    n, t, sid,
                    f"{render.energy_raw[n, s]:.12e}",
                    f"{render.energy_target[n, s]:.12e}",
                    f"{render.energy_norm[n, s]:.12e}",
                    f"{render.norm_factor[n, s]:.12g}",
                    f"{render.rel_error_raw[n, s]:.12e}",
                    f"{render.rel_error_norm[n, s]:.12e}",
                ])


def _write_bins_csv(path: Path, scene: Scene, analysis: AnalysisResult) -> None:
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle, lineterminator="\n")
        writer.writerow(["frame", "t_s", "bin_index", "bin_center_deg", "bin_left_edge_deg", "bin_energy", "bin_fraction"])
        width = 360.0 / len(analysis.bin_centers_deg)
        for n in range(analysis.bin_energy.shape[0]):
            t = f"{scene.track.t_s[n]:.4f}"
            for b, center in enumerate(analysis.bin_centers_deg):
                writer.writerow([
                    n, t, b, f"{center:.1f}", f"{center - width / 2:.1f}",
                    f"{analysis.bin_energy[n, b]:.12e}",
                    f"{analysis.bin_fraction[n, b]:.9f}",
                ])


def _write_mix_gains_csv(path: Path, scene: Scene, render: RenderResult, config: RenderConfig) -> None:
    m = config.channel_count
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle, lineterminator="\n")
        writer.writerow(["frame", "t_s", "leg"] + [f"mix_gain_ch{k}" for k in range(m)])
        for n in range(render.mix_gains.shape[0]):
            writer.writerow(
                [n, f"{scene.track.t_s[n]:.4f}", scene.track.leg[n]]
                + [f"{render.mix_gains[n, k]:.10f}" for k in range(m)]
            )


def _write_replay_frame_diff_csv(path: Path, realtime: RenderResult, replay: RenderResult, scene: Scene, config: RenderConfig) -> None:
    az_diff = np.abs(realtime.az_deg - replay.az_deg).max(axis=1)
    el_diff = np.abs(realtime.el_deg - replay.el_deg).max(axis=1)
    gain_diff = np.abs(realtime.gains - replay.gains).max(axis=(1, 2))
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle, lineterminator="\n")
        writer.writerow(["frame", "t_s", "leg", "max_az_diff_deg", "max_el_diff_deg", "max_gain_diff", "mismatch"])
        for n in range(az_diff.size):
            bad = az_diff[n] > config.angle_tol_deg or el_diff[n] > config.angle_tol_deg or gain_diff[n] > config.gain_tol_abs
            writer.writerow([
                n, f"{scene.track.t_s[n]:.4f}", scene.track.leg[n],
                f"{az_diff[n]:.12e}", f"{el_diff[n]:.12e}", f"{gain_diff[n]:.12e}",
                int(bad),
            ])


def _build_focus_report(scene: Scene, analysis: AnalysisResult) -> dict[str, Any]:
    return {
        "schema": "gsb-focus-consistency/1.0",
        "route_id": scene.params["route_id"],
        "narration_segment_count": len(scene.narration),
        "focus_switch_events": analysis.focus_switch_events,
        "pan_jump_events": analysis.pan_jump_events,
        "azimuth_mutation_events": analysis.azimuth_jump_events,
        "zone_boundary_mutations": analysis.zone_mutations,
        "consistency_rows": analysis.consistency_rows,
        "inconsistent_segments": analysis.inconsistent_segments,
        "summary": {
            "consistent_paragraphs": sum(1 for r in analysis.consistency_rows if r["status"] == "consistent"),
            "inconsistent_paragraphs": len(analysis.inconsistent_segments),
            "focus_switch_count": len(analysis.focus_switch_events),
            "pan_jump_cluster_count": len(analysis.pan_jump_events),
            "azimuth_mutation_cluster_count": len(analysis.azimuth_jump_events),
            "zone_crossing_count": len(analysis.zone_mutations),
            "zone_mutation_detected_count": sum(1 for z in analysis.zone_mutations if z["mutation_detected"]),
        },
    }


def _write_consistency_csv(path: Path, analysis: AnalysisResult) -> None:
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle, lineterminator="\n")
        writer.writerow([
            "segment_index", "narration_specimen_id", "zone_id", "start_s", "end_s",
            "auditory_focus_specimen_id", "aligned", "mismatch_frame_ratio",
            "narrated_rank_at_mid", "narrated_to_dominant_energy_ratio", "status", "reasons",
        ])
        for row in analysis.consistency_rows:
            writer.writerow([
                row["segment_index"], row["narration_specimen_id"], row["zone_id"],
                row["time_range_s"][0], row["time_range_s"][1],
                row["auditory_focus_specimen_id"], int(row["aligned"]),
                f"{row['mismatch_frame_ratio']:.4f}", row["narrated_rank_at_mid"],
                f"{row['narrated_to_dominant_energy_ratio']:.6f}", row["status"],
                " | ".join(row["reasons"]),
            ])


def _write_source_objects_csv(path: Path, scene: Scene) -> None:
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle, lineterminator="\n")
        writer.writerow([
            "specimen_id", "category_id", "category_name", "zone_id", "zone_name",
            "x_m", "y_m", "z_m", "display_yaw_deg", "display_pitch_deg",
            "mesh_file", "mesh_volume_mm3", "curve_feature", "curve_amplitude",
            "category_base_gain", "emission_amplitude",
            "valid_start_s", "valid_end_s", "valid_start_frame", "valid_end_frame",
        ])
        for src in scene.sources:
            interval = src.narration_interval
            writer.writerow([
                src.specimen_id, src.category_id, src.category_name, src.zone_id, src.zone_name,
                f"{src.position[0]:.6f}", f"{src.position[1]:.6f}", f"{src.position[2]:.6f}",
                f"{src.display_yaw_deg:.6f}", f"{src.display_pitch_deg:.6f}",
                src.mesh_file, f"{src.curve_feature_value:.6f}", src.curve_feature,
                f"{src.curve_amplitude:.6f}", f"{src.category_base_gain:.6f}",
                f"{src.emission_amplitude:.6f}",
                interval["start_s"], interval["end_s"], interval["start_frame"], interval["end_frame"],
            ])


def _write_summary_md(path: Path, result: PipelineResult, acceptance: dict[str, Any] | None) -> None:
    scene = result.scene
    analysis = result.analysis
    replay = result.replay_report
    lines = [
        "# 种质展厅空间音频流水线 · 运行摘要",
        "",
        f"- 路线：`{scene.params['route_id']}`，固定种子 `{scene.params['master_seed']}`",
        f"- 样本目录：`{scene.sample_dir}`",
        f"- 标本声源对象：{len(scene.sources)} 件；声道数：{result.config.channel_count}；帧数：{scene.route['n_frames']}（dt={scene.params['trajectory']['dt_s']}s）",
        f"- 分区：{', '.join(z['id'] + ' ' + z['name'] for z in scene.params['hall']['zones'])}",
        "",
        "## 关键结果",
        "",
        f"- 能量守恒最大相对误差（归一后）：`{float(result.render.rel_error_norm.max()):.3e}`，容差 `{result.config.energy_tol_rel:g}`",
        f"- 回放 vs 实时渲染：**{'一致' if replay['consistent'] else '不一致'}**；最大角度差 `{replay['max_angle_diff_deg']:.3e}°`，最大增益差 `{replay['max_gain_diff']:.3e}`",
        f"- 首个不一致时刻：`{replay['first_inconsistent_time_s'] if replay['first_inconsistent_time_s'] is not None else '无'}`",
        f"- 焦点切换事件：{len(analysis.focus_switch_events)}；声像跳变簇：{len(analysis.pan_jump_events)}",
        f"- 分区边界跨越突变：{len(analysis.zone_mutations)} 处（检出突变 {sum(1 for z in analysis.zone_mutations if z['mutation_detected'])} 处）",
        f"- 讲解-听感不一致段落：**{len(analysis.inconsistent_segments)} / {len(analysis.consistency_rows)}**",
        "",
        "## 受干扰段落",
        "",
    ]
    if analysis.inconsistent_segments:
        lines.append("| 时间段(s) | 讲解标本 | 分区 | 听感焦点 | 能量比(讲解/焦点) |")
        lines.append("| --- | --- | --- | --- | --- |")
        for row in analysis.inconsistent_segments:
            lines.append(
                f"| {row['time_range_s'][0]:.1f}-{row['time_range_s'][1]:.1f} | "
                f"{row['narration_specimen_id']} | {row['zone_id']} | "
                f"{row['auditory_focus_specimen_id']} | {row['narrated_to_dominant_energy_ratio']:.3f} |"
            )
    else:
        lines.append("所有段落听感焦点与讲解词指向一致。")
    lines += ["", "## 验收", ""]
    if acceptance is None:
        lines.append("验收报告将在 `verify_acceptance.py` / `main.py` 运行后写入 `acceptance_report.json`。")
    else:
        lines.append(f"- 总判定：**{'PASS' if acceptance.get('all_passed') else 'FAIL'}**")
        for check in acceptance.get("checks", []):
            lines.append(f"  - [{'PASS' if check['passed'] else 'FAIL'}] {check['name']}: {check.get('detail', '')}")
    lines += [
        "",
        "## 产物",
        "",
        "- `source_objects.json`：每个标本的映射参数、有效时间区间、分区、网格特征",
        "- `azimuth_elevation.csv`：逐帧逐标本头坐标系方位角/仰角/距离",
        "- `gain_curves.csv` / `gain_before_after.csv` / `gain_normalization_records.csv`：多声道增益与归一前后对照",
        "- `energy_bins.csv`：水平方位分箱能量",
        "- `focus_switch_report.json` / `focus_consistency.csv`：焦点切换与一致性报告",
        "- `replay_comparison.json` / `replay_frame_diff.csv`：回放比对",
        "- `diagnostic_view.svg` / `diagnostic_view.png`：诊断视图",
        f"- 快照：`{result.snapshot_dir / scene.params['output']['snapshot_route_dir']}` 版本目录",
    ]
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return path


def run_pipeline(
    sample_dir: str | Path,
    output_dir: str | Path = "outputs",
    snapshot_dir: str | Path = "snapshots",
    params: dict[str, Any] | None = None,
    make_snapshot: bool = True,
) -> PipelineResult:
    sample_dir = Path(sample_dir)
    output_dir = Path(output_dir)
    snapshot_dir = Path(snapshot_dir)
    output_dir.mkdir(parents=True, exist_ok=True)

    scene = build_scene(sample_dir, params)
    config = RenderConfig.from_params(scene.params)
    render = render_scene(scene, config)
    analysis = analyze_scene(scene, render, config)

    # Replay pass: fresh load + recompute of the same route.
    replay_scene, replay_render = replay_from_sample(sample_dir, scene.params, config)
    replay_report = compare_renders(render, replay_render, config, leg=scene.track.leg)

    paths: dict[str, str] = {}
    paths["source_objects"] = str(write_source_objects_json(scene, output_dir / "source_objects.json"))
    _write_source_objects_csv(output_dir / "source_objects.csv", scene)
    paths["source_objects_csv"] = str(output_dir / "source_objects.csv")
    _write_azimuth_csv(output_dir / "azimuth_elevation.csv", scene, render)
    paths["azimuth_csv"] = str(output_dir / "azimuth_elevation.csv")
    paths["gain_curves_csv"] = str(output_dir / "gain_curves.csv")
    _write_gain_curves_csv(output_dir / "gain_curves.csv", scene, render, config)
    _write_mix_gains_csv(output_dir / "mix_gain_curves.csv", scene, render, config)
    paths["mix_gains_csv"] = str(output_dir / "mix_gain_curves.csv")
    paths["gain_before_after_csv"] = str(output_dir / "gain_before_after.csv")
    _write_before_after_csv(output_dir / "gain_before_after.csv", scene, render, config)
    paths["normalization_records_csv"] = str(output_dir / "gain_normalization_records.csv")
    _write_normalization_records_csv(output_dir / "gain_normalization_records.csv", scene, render)
    paths["energy_bins_csv"] = str(output_dir / "energy_bins.csv")
    _write_bins_csv(output_dir / "energy_bins.csv", scene, analysis)
    paths["consistency_csv"] = str(output_dir / "focus_consistency.csv")
    _write_consistency_csv(output_dir / "focus_consistency.csv", analysis)
    paths["replay_frame_diff_csv"] = str(output_dir / "replay_frame_diff.csv")
    _write_replay_frame_diff_csv(output_dir / "replay_frame_diff.csv", render, replay_render, scene, config)

    focus_report = _build_focus_report(scene, analysis)
    paths["focus_report_json"] = str(dump_json(output_dir / "focus_switch_report.json", focus_report))
    paths["replay_json"] = str(dump_json(output_dir / "replay_comparison.json", replay_report))

    jumps_payload = {
        "schema": "gsb-azimuth-jumps/1.0",
        "azimuth_mutation_events": analysis.azimuth_jump_events,
        "zone_boundary_mutations": analysis.zone_mutations,
        "zone_crossing_events": [e for e in scene.events if e["event_type"] == "zone_boundary_cross"],
    }
    paths["azimuth_jumps_json"] = str(dump_json(output_dir / "azimuth_jumps.json", jumps_payload))

    np.savez_compressed(
        output_dir / "render_results.npz",
        az_deg=render.az_deg,
        el_deg=render.el_deg,
        distance_m=render.distance_m,
        attenuation=render.attenuation,
        directivity=render.directivity,
        gains_raw=render.gains_raw,
        gains=render.gains,
        energy_raw=render.energy_raw,
        energy_target=render.energy_target,
        energy_norm=render.energy_norm,
        norm_factor=render.norm_factor,
        vbap_gains=render.vbap_gains,
        mix_gains=render.mix_gains,
        bin_energy=analysis.bin_energy,
        bin_centers_deg=analysis.bin_centers_deg,
        pan_az_deg=analysis.pan_az_deg,
        pan_el_deg=analysis.pan_el_deg,
        dominant_index=analysis.dominant_index,
        source_total_energy=analysis.source_total_energy,
        head_pos=scene.track.head_pos,
        yaw_deg=scene.track.yaw_deg,
        pitch_deg=scene.track.pitch_deg,
        source_pos=scene.source_pos,
    )
    paths["render_npz"] = str(output_dir / "render_results.npz")

    svg_path = output_dir / "diagnostic_view.svg"
    write_diagnostic_svg(
        svg_path,
        scene=scene,
        render=render,
        analysis=analysis,
        replay_report=replay_report,
        acceptance=None,
    )
    paths["diagnostic_svg"] = str(svg_path)
    png_path = write_diagnostic_png(output_dir / "diagnostic_view.png", scene, analysis)
    if png_path is not None:
        paths["diagnostic_png"] = str(png_path)

    fingerprint = input_fingerprint(sample_dir)
    snapshot_entry = None
    snapshot_reproduction = None
    if make_snapshot:
        store = SnapshotStore(snapshot_dir)
        route_id = scene.params["output"]["snapshot_route_dir"]
        snapshot_doc = {
            "schema": "gsb-route-snapshot/1.0",
            "route_id": route_id,
            "master_seed": scene.params["master_seed"],
            "input_fingerprint": fingerprint,
            "sample_dir": str(sample_dir),
            "frame_count": scene.route["n_frames"],
            "source_count": len(scene.sources),
            "channel_count": config.channel_count,
            "dt_s": scene.params["trajectory"]["dt_s"],
            "render_config": scene.params["render"],
            "objects": [s.to_dict() for s in scene.sources],
            "energy_distribution_summary": {
                "bin_centers_deg": analysis.bin_centers_deg.tolist(),
                "bin_total_energy": analysis.bin_total_energy.tolist(),
                "total_route_energy": float(analysis.bin_total_energy.sum()),
                "source_total_energy": {
                    sid: float(analysis.source_total_energy[s])
                    for s, sid in enumerate(scene.source_ids)
                },
            },
            "azimuth_summary": {
                "centroid_pan_az_first_deg": float(analysis.pan_az_deg[0]),
                "dominant_pan_az_first_deg": float(analysis.dom_pan_az_deg[0]),
                "dominant_pan_az_last_deg": float(analysis.dom_pan_az_deg[-1]),
                "dominant_pan_max_frame_delta_deg": float(
                    np.abs(np.diff(np.unwrap(np.radians(analysis.dom_pan_az_deg)))).max() * 180.0 / np.pi
                ),
            },
            "focus_switch_events": analysis.focus_switch_events,
            "pan_jump_events": analysis.pan_jump_events,
            "zone_boundary_mutations": analysis.zone_mutations,
            "consistency_summary": focus_report["summary"],
            "inconsistent_segments": analysis.inconsistent_segments,
            "replay_comparison": replay_report,
            "artifact_paths": {k: str(Path(v).resolve()) for k, v in paths.items()},
        }
        arrays = {
            "az_deg": render.az_deg,
            "el_deg": render.el_deg,
            "gains": render.gains,
            "gains_raw": render.gains_raw,
            "energy_norm": render.energy_norm,
            "energy_target": render.energy_target,
            "bin_energy": analysis.bin_energy,
            "pan_az_deg": analysis.pan_az_deg,
            "head_pos": scene.track.head_pos,
            "yaw_deg": scene.track.yaw_deg,
            "pitch_deg": scene.track.pitch_deg,
            "source_pos": scene.source_pos,
        }
        snapshot_entry = store.save_snapshot(route_id, snapshot_doc, arrays=arrays)
        _snap_doc, snap_arrays = store.load_snapshot(route_id, snapshot_entry["version"])
        snapshot_reproduction = compare_snapshot_arrays(replay_render, snap_arrays or {}, config)
        dump_json(
            output_dir / "snapshot_replay_check.json",
            {
                "route_id": route_id,
                "version": snapshot_entry["version"],
                "fingerprint": fingerprint,
                "reproduction": snapshot_reproduction,
            },
        )
        paths["snapshot"] = str(store.route_dir(route_id) / snapshot_entry["version"])

    result = PipelineResult(
        sample_dir=sample_dir,
        output_dir=output_dir,
        snapshot_dir=snapshot_dir,
        params=scene.params,
        config=config,
        scene=scene,
        render=render,
        analysis=analysis,
        replay_report=replay_report,
        snapshot_entry=snapshot_entry,
        snapshot_reproduction=snapshot_reproduction,
        paths=paths,
    )
    _write_summary_md(output_dir / "run_summary.md", result, None)
    return result
