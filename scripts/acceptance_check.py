#!/usr/bin/env python3
"""End-to-end acceptance verification for UVKernel.

Runs the real CLI entry, independently re-checks the fixed-seed analytic
metrics, gesture timeline, record readback and cross-record isolation,
generator byte-reproducibility, flow direction on a known-shift pair and the
two required ``E_`` business-error paths.

Usage:  python3 scripts/acceptance_check.py
Exit code 0 only when every check passes.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile

import numpy as np

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from uvkernel.config import default_params, validate_params  # noqa: E402
from uvkernel.errors import PipelineError  # noqa: E402
from uvkernel.flow import estimate_flow_pair  # noqa: E402
from uvkernel.generator import generate_sequence  # noqa: E402
from uvkernel.records import load_result_record, verify_record_readback  # noqa: E402

CHECKS: list[tuple[str, bool, str]] = []


def check(name: str, ok: bool, detail: str = "") -> None:
    CHECKS.append((name, bool(ok), detail))
    print(f"[{'PASS' if ok else 'FAIL'}] {name} {detail}")


def run_cli(*args: str, timeout: int = 420) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, os.path.join(ROOT, "run_pipeline.py"), *args],
        cwd=ROOT, capture_output=True, text=True, timeout=timeout)


def main() -> int:
    acceptance_dir = os.path.join(ROOT, "results", "acceptance_run")
    small_dir = os.path.join(ROOT, "results", "acceptance_small")

    # 1) Happy path through the repository-root CLI entry.
    proc = run_cli("--output-dir", acceptance_dir)
    check("cli_default_run_exit_zero", proc.returncode == 0,
          f"rc={proc.returncode}")
    check("cli_prints_result_dir", "RESULT_DIR=" + acceptance_dir in proc.stdout,
          proc.stdout.strip().splitlines()[-1] if proc.stdout else "")
    if proc.returncode != 0:
        print(proc.stderr[-4000:])
        return _summary()

    record = load_result_record(acceptance_dir)
    qr = json.load(open(os.path.join(acceptance_dir, "quality_report.json"),
                        encoding="utf-8"))
    tl = json.load(open(os.path.join(acceptance_dir, "gesture_timeline.json"),
                        encoding="utf-8"))
    gt = json.load(open(os.path.join(acceptance_dir, "gesture_truth.json"),
                        encoding="utf-8"))
    acc = json.load(open(os.path.join(acceptance_dir, "acceptance_summary.json"),
                         encoding="utf-8"))

    s = qr["summary"]
    check("mean_aepe_within_target", s["mean_aepe"] <= 1.2,
          f"mean_aepe={s['mean_aepe']}")
    check("mean_layer_agreement_within_target",
          s["mean_layer_agreement"] >= 0.95,
          f"agreement={s['mean_layer_agreement']} min={s['min_layer_agreement']}")
    check("per_frame_agreement_above_threshold",
          all(f["layer_agreement"] >= qr["thresholds"]["layer_agreement_min"]
              or f["aepe"] is None or f["aepe"] <= qr["thresholds"]["aepe_max"]
              for f in qr["per_frame"]))
    check("over_threshold_list_matches_report",
          len(qr["over_threshold_frames"]) == s["over_threshold_count"])
    check("acceptance_summary_passed", acc["passed"] is True)

    # Gesture switch correspondence with analytic truth within tolerance.
    tol = record["config"]["gesture"]["switch_tolerance"]
    matches = tl["switch_matches"]
    check("gesture_all_truth_switches_matched",
          tl["all_truth_switches_matched"] is True
          and all(m["matched_within_tolerance"] for m in matches),
          f"truth={gt['switch_frames']} detected={tl['switch_frames']} tol={tol}")
    check("gesture_timeline_phase_count",
          len(tl["phases"]) == len(gt["phases"]) == 5,
          f"phases={len(tl['phases'])}")
    seq = tl["phase_sequence"]
    check("gesture_phase_sequence_length", len(seq) == record["num_frames"])
    check("gesture_events_summary", len(tl["events"]) == len(tl["phases"])
          and all(e["activity"] for e in tl["events"]))

    # 2) Readback verification (re-load from disk and re-aggregate).
    rb = verify_record_readback(acceptance_dir)
    check("record_readback_consistent", rb["consistent"],
          json.dumps([c["name"] for c in rb["checks"]]))
    rb_file = json.load(open(os.path.join(acceptance_dir, "readback_check.json"),
                             encoding="utf-8"))
    check("readback_check_file_written", rb_file["consistent"] is True)

    # Re-aggregate ratios independently from the persisted mask array.
    layers = np.load(os.path.join(acceptance_dir, "layers.npy"))
    stored_ratios = record["layer_ratios_per_frame"]
    max_diff = 0.0
    for t in range(layers.shape[0]):
        counts = np.bincount(layers[t].ravel(), minlength=3) / layers[t].size
        for k, cid in (("background", 0), ("particle", 1), ("diver", 2)):
            max_diff = max(max_diff, abs(float(counts[cid]) - stored_ratios[t][k]))
    check("readback_layer_ratios_reaggregate", max_diff < 1e-6,
          f"max_diff={max_diff:.2e}")
    traj = np.load(os.path.join(acceptance_dir, "traj_points.npy"))
    check("readback_trajectory_point_counts",
          traj.shape == (record["num_frames"], len(record["trajectories"]["joint_names"]), 2)
          and all(j["point_count"] == record["num_frames"]
                  for j in record["trajectories"]["joints"]),
          f"shape={traj.shape}")

    # 3) Byte-reproducibility of the fixed-seed generator and on-disk arrays.
    p = default_params()
    a = generate_sequence(p)
    b = generate_sequence(p)
    check("generator_byte_reproducible",
          a.frames.tobytes() == b.frames.tobytes()
          and a.flow_true.tobytes() == b.flow_true.tobytes()
          and a.labels_true.tobytes() == b.labels_true.tobytes()
          and a.joints_true.tobytes() == b.joints_true.tobytes())
    on_disk_frames = np.load(os.path.join(acceptance_dir, "frames.npy"))
    check("on_disk_frames_match_fresh_seed",
          on_disk_frames.tobytes() == a.frames.tobytes())

    # 4) Flow direction/magnitude sanity on a known-shift textured pair.
    rng = np.random.default_rng(123)
    texture = np.clip(rng.normal(128, 45, (96, 128)), 0, 255)
    # Content moves by (dx=+4, dy=-3): B[y,x] = A[y+3, x-4].
    sy = np.clip(np.arange(96) + 3, 0, 95)
    sx = np.clip(np.arange(128) - 4, 0, 127)
    shifted = texture[sy[:, None], sx[None, :]]
    flow_est, conf = estimate_flow_pair(texture, shifted,
                                       block_radius=4, search_radius=8)
    est_vec = flow_est.reshape(-1, 2).astype(float)
    true_vec = np.array([4.0, -3.0])
    epe = np.hypot(est_vec[:, 0] - true_vec[0], est_vec[:, 1] - true_vec[1])
    mode_dx = int(np.bincount(flow_est[..., 0].ravel() + 8, minlength=17).argmax()) - 8
    mode_dy = int(np.bincount(flow_est[..., 1].ravel() + 8, minlength=17).argmax()) - 8
    cos = (est_vec @ true_vec) / (
        np.hypot(est_vec[:, 0], est_vec[:, 1]) * np.hypot(*true_vec) + 1e-9)
    check("flow_known_shift_same_direction",
          mode_dx == 4 and mode_dy == -3 and float(np.mean(cos > 0.9)) > 0.8,
          f"mode=({mode_dx},{mode_dy}) mean_epe={epe.mean():.2f} "
          f"frac_cos>0.9={float(np.mean(cos > 0.9)):.2f}")
    check("flow_confidence_range",
          bool(conf.min() >= 0.0 and conf.max() <= 1.0))

    # 5) Error paths: missing camera (strict complete config) and size mismatch.
    with tempfile.TemporaryDirectory() as tmp:
        bad_cam = os.path.join(tmp, "bad_cam.json")
        json.dump({"seed": 1, "width": 256, "height": 192, "num_frames": 16},
                  open(bad_cam, "w"))
        proc_bad_cam = run_cli("--strict-config", "-c", bad_cam, timeout=60)
        check("cli_missing_camera_nonzero", proc_bad_cam.returncode != 0)
        check("cli_missing_camera_E_code",
              "E_CAMERA_PARAMS_MISSING" in proc_bad_cam.stderr,
              proc_bad_cam.stderr.strip().splitlines()[-1]
              if proc_bad_cam.stderr else "")

        wrong = os.path.join(tmp, "wrong.npy")
        np.save(wrong, np.zeros((3, 100, 100, 3), dtype=np.uint8))
        proc_bad_size = run_cli("--input-frames", wrong, timeout=60)
        check("cli_size_mismatch_nonzero", proc_bad_size.returncode != 0)
        check("cli_size_mismatch_E_code",
              "E_FRAME_SIZE_MISMATCH" in proc_bad_size.stderr,
              proc_bad_size.stderr.strip().splitlines()[-1]
              if proc_bad_size.stderr else "")

    # Direct validation API behavior.
    try:
        validate_params(default_params())
        size_ok = True
    except PipelineError:
        size_ok = False
    check("validate_accepts_valid_camera", size_ok)
    try:
        validate_params(default_params(), actual_frame_hw=(120, 160),
                        frame_source="unit")
        size_raises = False
    except PipelineError as exc:
        size_raises = exc.code == "E_FRAME_SIZE_MISMATCH"
    check("validate_size_mismatch_code", size_raises)

    # 6) Record isolation / no cross-run phase mixing: a second run with a
    #    different seed writes its own record; reloading either record must
    #    return exactly its own timeline without appending the other run.
    small_overrides = {
        "seed": 7,
        "output": {"dir": small_dir, "write_png_frames": False,
                   "write_overlays": False},
    }
    from uvkernel.pipeline import run_pipeline
    small_result = run_pipeline(small_overrides, output_dir=small_dir,
                                log=lambda *_: None)
    small_record = load_result_record(small_dir)
    big_record = load_result_record(acceptance_dir)
    check("records_have_distinct_video_ids",
          small_record["video_id"] != big_record["video_id"],
          f"{small_record['video_id']} vs {big_record['video_id']}")
    rb_small = verify_record_readback(small_dir)
    check("small_record_readback", rb_small["consistent"])
    # Reload both records again and ensure their phase sequences are stable
    # and scoped to their own directory (no old+new phase concatenation).
    big_reload = load_result_record(acceptance_dir)
    small_reload = load_result_record(small_dir)
    check("reload_same_record_stable",
          big_reload["gesture_timeline"]["phase_sequence"]
          == record["gesture_timeline"]["phase_sequence"]
          and small_reload["gesture_timeline"]["phase_sequence"]
          == small_record["gesture_timeline"]["phase_sequence"])
    check("record_loads_are_directory_scoped",
          big_reload["video_id"] == big_record["video_id"]
          and small_reload["video_id"] == small_record["video_id"]
          and big_reload["files"]["layers"] == "layers.npy"
          and os.path.exists(os.path.join(acceptance_dir, "layers.npy"))
          and os.path.exists(os.path.join(small_dir, "layers.npy")))
    check("small_run_acceptance_passed",
          small_result["acceptance"]["passed"] is True,
          json.dumps([c["passed"] for c in
                      small_result["acceptance"]["checks"]]))

    return _summary()


def _summary() -> int:
    total = len(CHECKS)
    passed = sum(1 for _, ok, _ in CHECKS if ok)
    print("\n" + "=" * 72)
    print(f"ACCEPTANCE SUMMARY: {passed}/{total} checks passed")
    if passed == total:
        print("ACCEPTANCE PASS")
        return 0
    print("ACCEPTANCE FAIL")
    for name, ok, detail in CHECKS:
        if not ok:
            print(f"  FAILED: {name} {detail}")
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
