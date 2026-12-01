"""One-call end-to-end pipeline: generate, flow, layers, trajectories,
gesture timeline, quality report and readable result records."""

from __future__ import annotations

import hashlib
import os
from typing import Any, Callable

import numpy as np

from .config import resolve_params, validate_params, write_json
from .errors import PipelineError
from .flow import estimate_dense_flow
from .generator import generate_sequence
from .gesture import segment_gesture
from .ioframes import load_frame_sequence
from .layers import layer_ratios, segment_sequence
from .metrics import (evaluate_quality, write_over_threshold_csv,
                      write_per_frame_metrics_csv)
from .pngio import write_png
from .records import (save_npy, sha256_file, verify_record_readback,
                      write_result_record)
from .trajectories import TRACKED_JOINTS, extract_trajectories
from .visualize import (colorize_labels, contact_sheet, flow_to_rgb,
                        overlay_skeleton)


def _config_hash(params: dict[str, Any]) -> str:
    import json
    blob = json.dumps(params, ensure_ascii=False, sort_keys=True).encode("utf-8")
    return hashlib.sha1(blob).hexdigest()[:8]


def _write_visual_sheets(out_dir: str, params: dict[str, Any], data,
                        flow_int: np.ndarray, labels_est: np.ndarray,
                        traj: dict[str, Any]) -> None:
    pick = np.linspace(0, data.frames.shape[0] - 1, 12).astype(int)
    sheet_dir = os.path.join(out_dir, "visualizations")
    os.makedirs(sheet_dir, exist_ok=True)

    write_png(os.path.join(sheet_dir, "frames_sheet.png"),
              contact_sheet([data.frames[t] for t in pick], cols=4))
    write_png(os.path.join(sheet_dir, "labels_truth_sheet.png"),
              contact_sheet([colorize_labels(data.labels_true[t])
                             for t in pick], cols=4))
    write_png(os.path.join(sheet_dir, "labels_est_sheet.png"),
              contact_sheet([colorize_labels(labels_est[t]) for t in pick],
                            cols=4))
    flow_tiles = [flow_to_rgb(
        flow_int[min(t, flow_int.shape[0] - 1)].astype(np.float64))
        for t in pick]
    write_png(os.path.join(sheet_dir, "flow_est_sheet.png"),
              contact_sheet(flow_tiles, cols=4))
    skel_tiles = [
        overlay_skeleton(data.frames[t], traj["points"][t], TRACKED_JOINTS,
                         active_name=traj["active_joint"])
        for t in pick]
    write_png(os.path.join(sheet_dir, "trajectory_overlay_sheet.png"),
              contact_sheet(skel_tiles, cols=4))


def run_pipeline(overrides: dict[str, Any] | None = None,
                 output_dir: str | None = None,
                 log: Callable[[str], None] = print,
                 strict: bool = False) -> dict[str, Any]:
    if strict:
        params = dict(overrides or {})
    else:
        params = resolve_params(overrides or {})
    default_out = os.path.join("results", "uv_run")
    out_dir = os.path.abspath(
        output_dir or params.get("output", {}).get("dir", default_out))
    os.makedirs(out_dir, exist_ok=True)
    validate_params(params)

    # Optional external input: dimension preflight (business error E_*).
    if params.get("input_frames"):
        src = params["input_frames"]
        src_path = src["path"] if isinstance(src, dict) else str(src)
        external = load_frame_sequence(src_path)
        validate_params(params,
                         actual_frame_hw=(external.shape[1], external.shape[2]),
                         frame_source=src_path)
        log(f"input frame preflight passed: {src_path} {external.shape}")

    write_json(os.path.join(out_dir, "config.json"), params)

    log("[1/7] generating fixed-seed underwater sequence + analytic truth")
    data = generate_sequence(params)

    array_files = {
        "frames": "frames.npy",
        "flow_true": "flow_true.npy",
        "labels_true": "labels_true.npy",
        "joints_true": "joints_true.npy",
    }
    save_npy(os.path.join(out_dir, "frames.npy"), data.frames)
    save_npy(os.path.join(out_dir, "flow_true.npy"), data.flow_true)
    save_npy(os.path.join(out_dir, "labels_true.npy"), data.labels_true)
    save_npy(os.path.join(out_dir, "joints_true.npy"), data.joints_true)
    write_json(os.path.join(out_dir, "gesture_truth.json"),
               data.gesture_truth)

    if params["output"].get("write_png_frames", True):
        frame_dir = os.path.join(out_dir, "frames")
        os.makedirs(frame_dir, exist_ok=True)
        for t in range(data.frames.shape[0]):
            write_png(os.path.join(frame_dir, f"frame_{t:04d}.png"),
                      data.frames[t])

    log("[2/7] estimating dense integer optical flow + confidence")
    flow_int, flow_conf = estimate_dense_flow(
        data.frames, params["flow"], progress=True)
    save_npy(os.path.join(out_dir, "flow_int.npy"), flow_int)
    save_npy(os.path.join(out_dir, "flow_conf.npy"), flow_conf)

    log("[3/7] clustering flow consistency + texture into 3 layers")
    labels_est, layer_infos, cluster_labels = segment_sequence(
        data.frames, flow_int, flow_conf, params["layers"])
    save_npy(os.path.join(out_dir, "layers.npy"), labels_est)
    save_npy(os.path.join(out_dir, "cluster_labels.npy"), cluster_labels)
    ratios_per_frame = layer_ratios(labels_est)
    mean_ratios = {
        key: round(float(np.mean([r[key] for r in ratios_per_frame])), 6)
        for key in ("background", "particle", "diver")
    }
    write_json(os.path.join(out_dir, "layer_ratios.json"), {
        "per_frame": ratios_per_frame,
        "mean": mean_ratios,
    })

    log("[4/7] extracting hand/torso trajectories under layer masks")
    traj = extract_trajectories(
        data.frames, labels_est, flow_int, flow_conf, params,
        joints_true=data.joints_true,
        joint_names_true=data.joint_names)
    save_npy(os.path.join(out_dir, "traj_points.npy"), traj["points"])
    save_npy(os.path.join(out_dir, "traj_observed.npy"), traj["observed"])
    trajectories_record = {
        "joint_names": traj["joint_names"],
        "active_joint": traj["active_joint"],
        "scale_k": traj["scale_k"],
        "skin_detections_per_frame": traj["skin_detections_per_frame"],
        "joints": traj["joints"],
    }
    write_json(os.path.join(out_dir, "trajectories.json"),
               trajectories_record)

    log("[5/7] segmenting gesture phases and building activity timeline")
    active_idx = traj["joint_names"].index(traj["active_joint"])
    timeline = segment_gesture(
        traj["points"][:, active_idx, :], params,
        active_joint=traj["active_joint"],
        truth_switches=data.gesture_truth["switch_frames"],
        tolerance=int(params["gesture"]["switch_tolerance"]))
    timeline_file = dict(timeline)
    timeline_file["gesture_truth_switch_frames"] = \
        data.gesture_truth["switch_frames"]
    timeline_file["gesture_truth_phases"] = data.gesture_truth["phases"]
    write_json(os.path.join(out_dir, "gesture_timeline.json"), timeline_file)

    log("[6/7] computing quality report and over-threshold frame list")
    report = evaluate_quality(
        flow_int, data.flow_true, labels_est, data.labels_true,
        params["thresholds"], layer_infos)
    write_json(os.path.join(out_dir, "quality_report.json"), report)
    write_over_threshold_csv(
        os.path.join(out_dir, "over_threshold_frames.csv"), report)
    write_per_frame_metrics_csv(
        os.path.join(out_dir, "per_frame_metrics.csv"), report)

    if params["output"].get("write_overlays", True):
        _write_visual_sheets(out_dir, params, data, flow_int, labels_est,
                              traj)

    log("[7/7] writing result record and verifying readback")
    video_id = (f"seed{params['seed']}_n{params['num_frames']}_"
                f"{params['height']}x{params['width']}_{_config_hash(params)}")
    record_files = {
        "frames": "frames.npy",
        "flow_true": "flow_true.npy",
        "flow_int": "flow_int.npy",
        "flow_conf": "flow_conf.npy",
        "labels_true": "labels_true.npy",
        "layers": "layers.npy",
        "cluster_labels": "cluster_labels.npy",
        "joints_true": "joints_true.npy",
        "traj_points": "traj_points.npy",
        "traj_observed": "traj_observed.npy",
    }
    hashes = {name: sha256_file(os.path.join(out_dir, fname))
              for name, fname in record_files.items()}
    record = {
        "record_schema": "uvkernel.result_record/v1",
        "video_id": video_id,
        "generator_version": data.generator_version,
        "seed": params["seed"],
        "width": params["width"],
        "height": params["height"],
        "num_frames": params["num_frames"],
        "camera": params["camera"],
        "config": params,
        "layer_ids": {"background": 0, "particle": 1, "diver": 2},
        "files": record_files,
        "sha256": hashes,
        "layer_ratios_per_frame": ratios_per_frame,
        "layer_ratios_mean": mean_ratios,
        "trajectories": {
            "joint_names": traj["joint_names"],
            "active_joint": traj["active_joint"],
            "joints": [{"name": j["name"], "point_count": j["point_count"],
                        "observed_frames": j["observed_frames"],
                        "smoothness": j["smoothness"],
                        "drift_vs_truth": j["drift_vs_truth"],
                        "gap_intervals": j["gap_intervals"]}
                       for j in traj["joints"]],
        },
        "gesture_timeline": {
            "active_joint": timeline["active_joint"],
            "phase_sequence": timeline["phase_sequence"],
            "switch_frames": timeline["switch_frames"],
            "phases": timeline["phases"],
            "events": timeline["events"],
            "switch_matches": timeline["switch_matches"],
            "all_truth_switches_matched":
                timeline["all_truth_switches_matched"],
            "extra_switch_frames": timeline["extra_switch_frames"],
        },
        "quality_summary": report["summary"],
        "thresholds": report["thresholds"],
    }
    write_result_record(out_dir, record)
    readback = verify_record_readback(out_dir)

    # Internal acceptance summary against strict target bands.
    target_aepe = 1.2
    target_agreement = 0.95
    switch_ok = bool(timeline["all_truth_switches_matched"])
    acceptance_checks = [
        {"name": "mean_aepe_below_target",
         "value": report["summary"]["mean_aepe"], "target": target_aepe,
         "passed": report["summary"]["mean_aepe"] <= target_aepe},
        {"name": "mean_layer_agreement_above_target",
         "value": report["summary"]["mean_layer_agreement"],
         "target": target_agreement,
         "passed": report["summary"]["mean_layer_agreement"] >= target_agreement},
        {"name": "gesture_switches_within_tolerance",
         "value": timeline["switch_matches"],
         "tolerance": int(params["gesture"]["switch_tolerance"]),
         "passed": switch_ok},
        {"name": "record_readback_consistent",
         "value": readback["consistent"], "passed": readback["consistent"]},
    ]
    acceptance = {
        "schema": "uvkernel.acceptance_summary/v1",
        "video_id": video_id,
        "passed": all(c["passed"] for c in acceptance_checks),
        "checks": acceptance_checks,
        "quality_summary": report["summary"],
        "readback": readback["consistent"],
    }
    write_json(os.path.join(out_dir, "acceptance_summary.json"), acceptance)

    latest_path = os.path.join(os.path.dirname(out_dir.rstrip(os.sep)) or ".",
                               "LATEST.txt")
    try:
        with open(latest_path, "w", encoding="utf-8", newline="\n") as h:
            h.write(out_dir + "\n")
    except OSError:
        pass

    log(f"PIPELINE_COMPLETE video_id={video_id}")
    log(f"  mean AEPE={report['summary']['mean_aepe']} "
        f"mean agreement={report['summary']['mean_layer_agreement']} "
        f"over_threshold={report['summary']['over_threshold_count']}")
    log(f"  gesture switches={timeline['switch_frames']} "
        f"truth matches={timeline['all_truth_switches_matched']}")
    log(f"RESULT_DIR={out_dir}")
    return {
        "output_dir": out_dir,
        "video_id": video_id,
        "quality_summary": report["summary"],
        "report": report,
        "timeline": timeline,
        "readback": readback,
        "acceptance": acceptance,
    }
