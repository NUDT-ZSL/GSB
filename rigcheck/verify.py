"""Self-contained acceptance suite for the rigcheck task.

``run_acceptance_suite`` generates a fresh fixed-seed dataset in a temporary
work directory, exercises every business requirement and returns a structured
report.  It is invoked by ``python -m rigcheck verify`` and by
``tests/test_acceptance.py``.
"""

from __future__ import annotations

import csv
import json
import shutil
import subprocess
import sys
import tempfile
import traceback
from pathlib import Path
from typing import Any, Callable

import numpy as np
from PIL import Image

from . import DEFAULT_SEED
from .errors import RigCheckError
from .generator import generate_dataset, write_corrected_markers
from .ingest import load_dataset
from .naming import canonical_joint_name, build_unit_record
from .pipeline import recompute_segment, run_full, write_input_manifest
from .store import hash_tree, write_json
from .trajectory import StreamingTrajectorySmoother, smooth_trajectory

REPO_ROOT = Path(__file__).resolve().parent.parent


class Suite:
    def __init__(self, workdir: str | Path | None = None) -> None:
        self.workdir = Path(workdir) if workdir else Path(tempfile.mkdtemp(prefix="rigcheck_accept_"))
        self.workdir.mkdir(parents=True, exist_ok=True)
        self.checks: list[dict[str, Any]] = []

    def check(self, name: str, fn: Callable[[], str | dict[str, Any] | None]) -> None:
        try:
            detail = fn()
            if detail is None:
                detail = "ok"
            if isinstance(detail, dict):
                detail = json.dumps(detail, ensure_ascii=False, sort_keys=True)
            self.checks.append({"name": name, "ok": True, "detail": str(detail)[:4000]})
        except Exception as exc:  # noqa: BLE001 - suite records every failure
            self.checks.append({
                "name": name, "ok": False,
                "detail": f"{type(exc).__name__}: {exc}",
                "traceback": traceback.format_exc()[-4000:],
            })

    def report(self) -> dict[str, Any]:
        return {
            "schema": "rigcheck.acceptance/v1",
            "ok": all(check["ok"] for check in self.checks),
            "workdir": str(self.workdir),
            "check_count": len(self.checks),
            "passed_count": sum(1 for check in self.checks if check["ok"]),
            "checks": self.checks,
        }


def _read_csv_dicts(path: Path) -> list[dict[str, str]]:
    with path.open("r", encoding="utf-8", newline="") as handle:
        return list(csv.DictReader(handle))


def _mutate_copy(src: Path, dst: Path, mutator: Callable[[Path], None]) -> Path:
    shutil.copytree(src, dst)
    mutator(dst)
    return dst


def _mutate_marker_unknown_joint(root: Path) -> None:
    path = root / "markers" / "marker_map.json"
    payload = json.loads(path.read_text(encoding="utf-8"))
    payload["markers"][0]["joint"] = "GhostJoint"
    path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")


def _mutate_weight_sum(root: Path) -> None:
    path = root / "mesh" / "weights.csv"
    rows = _read_csv_dicts(path)
    rows[0]["weight"] = "0.123456"
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=["vertex_id", "bone_id", "weight"],
                                lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def _mutate_weight_unknown_bone(root: Path) -> None:
    path = root / "mesh" / "weights.csv"
    rows = _read_csv_dicts(path)
    rows[0]["bone_id"] = "BogusBone"
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=["vertex_id", "bone_id", "weight"],
                                lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def _mutate_weight_too_many(root: Path) -> None:
    path = root / "mesh" / "weights.csv"
    rows = _read_csv_dicts(path)
    # Find a vertex with a single binding (the seeded spike rows are weight=1).
    counts: dict[str, int] = {}
    for row in rows:
        counts[row["vertex_id"]] = counts.get(row["vertex_id"], 0) + 1
    target_vertex = next(vid for vid, count in counts.items() if count == 1)
    for bone in ("pelvis", "spine", "chest", "hand_L"):
        rows.append({"vertex_id": target_vertex, "bone_id": bone, "weight": "0.01"})
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=["vertex_id", "bone_id", "weight"],
                                lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def _mutate_face_bad_vertex(root: Path) -> None:
    path = root / "mesh" / "faces.csv"
    rows = _read_csv_dicts(path)
    rows[0]["a"] = "9999"
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=["face_id", "a", "b", "c"],
                                lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def run_acceptance_suite(workdir: str | Path | None = None, *, seed: int = DEFAULT_SEED) -> dict[str, Any]:
    suite = Suite(workdir)
    work = suite.workdir
    ds_a = work / "ds_a"
    ds_b = work / "ds_b"
    out_a = work / "out_full"
    out_det2 = work / "out_determinism"
    out_corr = work / "out_corrected_full"
    out_incr = work / "out_incremental"
    correction_csv = work / "corrected" / "seg_marker_bad.csv"

    # 7. Fixed-seed generation + byte reproducibility.
    def check_generation() -> dict[str, Any]:
        manifest_a = generate_dataset(ds_a, seed=seed)
        generate_dataset(ds_b, seed=seed)
        hashes_a = hash_tree(ds_a)
        hashes_b = hash_tree(ds_b)
        assert hashes_a == hashes_b, "generated datasets differ byte-for-byte"
        assert manifest_a["seed"] == seed
        assert manifest_a["mesh"]["vertices"] == 268
        assert manifest_a["marker_count"] == 33
        return {"files": manifest_a["file_count"], "hash_files": len(hashes_a),
                "segments": manifest_a["segments"]}

    suite.check("01_generation_fixed_seed_byte_reproducible", check_generation)

    # 1. Parsing, naming aliases, units and the input manifest.
    def check_inputs() -> dict[str, Any]:
        dataset = load_dataset(ds_a)
        manifest_path = write_input_manifest(dataset, work / "manifest_check")
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        assert manifest["units"]["canonical"]["position"] == "m"
        assert manifest["units"]["canonical"]["angle"] == "rad"
        assert manifest["fps"] == 30.0
        assert len(manifest["joint_index_table"]) == 11
        assert len(manifest["marker_index_table"]) == 33
        assert [segment["segment_id"] for segment in manifest["segments"]] == [
            "seg_baseline", "seg_weight_spike", "seg_marker_bad", "seg_mixed"]
        for alias in ("LeftElbow", "L_Shoulder", "Shoulder.R", "left_wrist", "左肩", "RightHand"):
            canonical_joint_name(alias)
        assert canonical_joint_name("LeftElbow") == "elbow_L"
        assert canonical_joint_name("Shoulder.R") == "shoulder_R"
        scene_mm = {"coordinate_system": "right_handed_y_up",
                    "units": {"position": "mm", "angle": "deg", "time": "s"}, "fps": 60}
        unit = build_unit_record(scene_mm)
        assert abs(unit.position_scale_to_metre - 0.001) < 1e-12
        assert abs(unit.angle_scale_to_radian - np.pi / 180.0) < 1e-15
        assert unit.dt_seconds == 1.0 / 60.0
        return {"joints": len(manifest["joint_index_table"]),
                "markers": len(manifest["marker_index_table"]),
                "aliases_checked": 6, "unit_fixture": "mm/deg @60fps normalized"}

    suite.check("02_parsing_naming_units_manifest", check_inputs)

    # 1. Structured error codes for malformed deliveries (no silent fixes).
    def check_error_codes() -> dict[str, Any]:
        cases = [
            ("err_marker_joint", _mutate_marker_unknown_joint, "E_MARKER_JOINT_MISSING"),
            ("err_weight_sum", _mutate_weight_sum, "E_WEIGHT_SUM"),
            ("err_weight_bone", _mutate_weight_unknown_bone, "E_WEIGHT_BONE_UNKNOWN"),
            ("err_weight_many", _mutate_weight_too_many, "E_WEIGHT_STRUCTURE"),
            ("err_face_index", _mutate_face_bad_vertex, "E_MESH_STRUCTURE"),
        ]
        results = []
        for name, mutator, expected_code in cases:
            bad = work / name
            _mutate_copy(ds_a, bad, mutator)
            try:
                load_dataset(bad)
            except RigCheckError as exc:
                assert exc.code == expected_code, f"{name}: expected {expected_code}, got {exc.code}"
                results.append({"case": name, "code": exc.code})
            else:
                raise AssertionError(f"{name}: expected RigCheckError {expected_code}")
        # CLI boundary: exit code 2 and the code on stderr.
        cli_bad = work / "err_cli_weight_sum"
        _mutate_copy(ds_a, cli_bad, _mutate_weight_sum)
        proc = subprocess.run(
            [sys.executable, "-m", "rigcheck", "validate", "--data", str(cli_bad),
             "--out", str(work / "cli_validate_out")],
            cwd=str(REPO_ROOT), capture_output=True, text=True, timeout=120)
        assert proc.returncode == 2, f"CLI exit {proc.returncode}: {proc.stdout}\n{proc.stderr}"
        assert "E_WEIGHT_SUM" in proc.stderr, proc.stderr
        help_proc = subprocess.run([sys.executable, "-m", "rigcheck", "--help"],
                                    cwd=str(REPO_ROOT), capture_output=True, text=True, timeout=60)
        assert help_proc.returncode == 0 and "generate" in help_proc.stdout
        return {"cases": results, "cli_exit": 2, "cli_code": "E_WEIGHT_SUM"}

    suite.check("03_input_error_codes_and_cli", check_error_codes)

    # Full pipeline run used by the remaining checks.
    def check_full_run() -> dict[str, Any]:
        report = run_full(ds_a, out_a)
        assert report["segment_count"] == 4
        return {"out": str(out_a), "verdicts": {
            item["segment_id"]: item["verdict"] for item in report["segments"]}}

    suite.check("04_full_pipeline_run", check_full_run)

    # 2. IK accuracy against embedded truth + limit projection.
    def check_ik() -> dict[str, Any]:
        report = json.loads((out_a / "report.json").read_text(encoding="utf-8"))
        metrics = {item["segment_id"]: item["metrics"]["ik"] for item in report["segments"]}
        baseline = metrics["seg_baseline"]
        spike = metrics["seg_weight_spike"]
        bad = metrics["seg_marker_bad"]
        mixed = metrics["seg_mixed"]
        assert baseline["angle_error_max_deg"] < 10.0, baseline
        assert baseline["angle_error_mean_deg"] < 3.0, baseline
        assert spike["angle_error_max_deg"] < 10.0, spike
        assert bad["angle_error_max_deg"] > 20.0, bad
        assert bad["angle_error_p95_deg"] > 10.0, bad
        assert mixed["angle_error_max_deg"] > 20.0, mixed
        # Limit projection on an impossible one-frame cluster (elbow z = 2.6 > 2.4).
        from .generator import build_marker_map, marker_positions_from_truth
        from .ingest import load_dataset as _load
        from .ik import solve_segment_ik

        dataset = _load(ds_a)
        angles = np.zeros((1, 11, 3))
        angles[0, dataset.skeleton.order.index("elbow_L"), 2] = 2.6
        positions = marker_positions_from_truth(build_marker_map(), angles)
        track_result = smooth_trajectory("limit_fixture", positions,
                                          np.ones(positions.shape[:2], dtype=bool),
                                          [marker["marker_id"] for marker in build_marker_map()],
                                          window=7)
        ik = solve_segment_ik(track_result, dataset.marker_map, dataset.skeleton, None, 2.0)
        violations = [v for v in ik.limit_violations if v["joint_id"] == "elbow_L"]
        assert violations and violations[0]["axis"] == "z" and violations[0]["violation_rad"] > 0.1
        assert ik.rotvec[0, dataset.skeleton.order.index("elbow_L"), 2] <= 2.4 + 1e-9
        assert abs(ik.rotvec[0, dataset.skeleton.order.index("elbow_L"), 2] - 2.4) < 1e-9
        return {"baseline_max_deg": round(baseline["angle_error_max_deg"], 3),
                "weight_spike_max_deg": round(spike["angle_error_max_deg"], 3),
                "marker_bad_max_deg": round(bad["angle_error_max_deg"], 3),
                "limit_violation": violations[0]}

    suite.check("05_ik_accuracy_and_limit_projection", check_ik)

    # 3. Missing-frame interpolation residual + commit immutability.
    def check_trajectory() -> dict[str, Any]:
        report = json.loads((out_a / "report.json").read_text(encoding="utf-8"))
        recon = {item["segment_id"]: item["metrics"]["reconstruction"] for item in report["segments"]}
        bad_recon = recon["seg_marker_bad"]
        config = load_dataset(ds_a).config
        assert bad_recon["missing_frames_rmse_m"] <= config["interp_recon_rmse_limit_m"], bad_recon
        assert bad_recon["missing_frames_max_m"] <= config["interp_recon_max_limit_m"], bad_recon
        # Streaming commit ledger: a window change after commits cannot alter
        # frozen committed residuals.
        dataset = load_dataset(ds_a)
        segment = dataset.segment("seg_marker_bad")
        from .ingest import load_segment_markers

        track = load_segment_markers(dataset, segment)
        ledger = StreamingTrajectorySmoother(len(track.marker_ids), window=5)
        for frame in range(21):
            ledger.push(frame, track.positions[frame], track.observed[frame])
        snapshot = ledger.residual_snapshot()
        assert set(snapshot).intersection(range(0, 19))
        ledger.set_window(9)
        for frame in range(21, track.frame_count):
            ledger.push(frame, track.positions[frame], track.observed[frame])
        ledger.flush()
        after = ledger.residual_snapshot()
        for frame, frozen in snapshot.items():
            assert np.array_equal(after[frame], frozen), f"committed residual {frame} changed"
        assert all(commit.window == 5 for frame, commit in ledger.committed.items() if frame <= 18)
        assert any(commit.window == 9 for frame, commit in ledger.committed.items() if frame >= 40)
        return {"marker_bad_gap_rmse_m": round(bad_recon["missing_frames_rmse_m"], 5),
                "marker_bad_gap_max_m": round(bad_recon["missing_frames_max_m"], 5),
                "committed_frames_frozen": len(snapshot),
                "window_change_only_affects_later_commits": True}

    suite.check("06_interpolation_residual_and_commit_immutability", check_trajectory)

    # Skinning implementation cross-check against the independent reference.
    def check_skinning_reference() -> dict[str, Any]:
        dataset = load_dataset(ds_a)
        worst = 0.0
        for segment in dataset.segments:
            check = json.loads((out_a / "segments" / segment["segment_id"]
                                 / "skinning_reference_check.json").read_text(encoding="utf-8"))
            assert check["passed"], check
            worst = max(worst, check["max_abs_diff_m"])
            # Independent recomputation from truth angles + delivered weights.
            from .ingest import load_reference_vertices, load_truth_angles
            from .math3d import fk_world_matrices, linear_blend_skinning, rotvec_to_matrix

            frame_count = int(segment["frame_count"])
            truth = load_truth_angles(dataset.path(segment["truth_angles_file"]),
                                        dataset.skeleton, frame_count)
            reference = load_reference_vertices(dataset.path(segment["reference_vertices_file"]),
                                                   dataset.mesh.vertices.shape[0], frame_count)
            bind = fk_world_matrices(dataset.skeleton.rest_offsets,
                                      dataset.skeleton.parent_indices, None)
            for frame in range(frame_count):
                rotations = np.stack([rotvec_to_matrix(truth[frame, j])
                                      for j in range(len(dataset.skeleton.order))])
                world = fk_world_matrices(dataset.skeleton.rest_offsets,
                                           dataset.skeleton.parent_indices, rotations)
                skinned = linear_blend_skinning(dataset.mesh.vertices, dataset.mesh.weights,
                                                 world, bind)
                worst = max(worst, float(np.abs(skinned - reference[frame]).max()))
        assert worst < 1e-8, worst
        return {"worst_max_abs_diff_m": f"{worst:.3e}"}

    suite.check("07_skinning_matches_analytic_reference", check_skinning_reference)

    # 4/5. Seeded defect hit lists + per-segment diagnosis classification.
    def check_defect_hits_and_diagnosis() -> dict[str, Any]:
        expected = json.loads((ds_a / "expected_defects.json").read_text(encoding="utf-8"))["defects"]
        hit_report = []
        for entry in expected:
            sid = entry["segment_id"]
            lo, hi = entry["frame_window"]
            seg_dir = out_a / "segments" / sid
            if entry["type"] == "stretch":
                rows = _read_csv_dicts(seg_dir / "stretch_edges.csv")
                hit_ids = {int(row["edge_id"]) for row in rows
                           if lo <= int(row["frame"]) <= hi and int(row["edge_id"]) in entry["edge_ids"]}
                assert hit_ids == set(entry["edge_ids"]), (sid, "stretch", hit_ids)
                hit_report.append({"segment": sid, "type": "stretch",
                                    "hits": len(hit_ids), "expected": len(entry["edge_ids"])})
            else:
                rows = _read_csv_dicts(seg_dir / "penetration_vertices.csv")
                hit_vertices = {int(row["vertex_id"]) for row in rows
                                if lo <= int(row["frame"]) <= hi
                                and int(row["vertex_id"]) in entry["vertex_ids"]}
                assert set(entry["vertex_ids"]) <= hit_vertices, (sid, "penetration", hit_vertices)
                hit_report.append({"segment": sid, "type": "penetration",
                                    "hits": sorted(hit_vertices), "expected": entry["vertex_ids"]})
        report = json.loads((out_a / "report.json").read_text(encoding="utf-8"))
        verdicts = {item["segment_id"]: item for item in report["segments"]}
        assert verdicts["seg_baseline"]["verdict"] == "OK"
        assert verdicts["seg_marker_bad"]["verdict"] == "RECATURE_MARKERS"
        assert verdicts["seg_weight_spike"]["verdict"] == "REWORK_WEIGHTS"
        assert verdicts["seg_mixed"]["verdict"] == "BOTH"
        mixed_diag = json.loads((out_a / "segments" / "seg_mixed" / "diagnosis.json").read_text())
        assert mixed_diag["marker_evidence"]["requires_action"]
        assert mixed_diag["weight_evidence"]["requires_action"]
        assert mixed_diag["marker_evidence"]["metrics"]["ik_angle_max_deg"] > 20
        assert mixed_diag["weight_evidence"]["metrics"]["max_stretch_ratio"] > 10
        summary = report["diagnosis_report"]["summary"]
        assert summary["recapture_marker_segments"] == ["seg_marker_bad", "seg_mixed"]
        assert summary["rework_weight_segments"] == ["seg_weight_spike", "seg_mixed"]
        return {"seed_hits": hit_report, "summary": summary}

    suite.check("08_defect_hits_and_segment_diagnosis", check_defect_hits_and_diagnosis)

    # 6. Single-segment correction + incremental recompute equals full recompute.
    def check_incremental() -> dict[str, Any]:
        write_corrected_markers(ds_a, "seg_marker_bad", correction_csv)
        ds_corr = work / "ds_corrected"
        shutil.copytree(ds_a, ds_corr)
        shutil.copyfile(correction_csv, ds_corr / "markers" / "seg_marker_bad.csv")
        run_full(ds_corr, out_corr)
        shutil.copytree(out_a, out_incr)
        recompute_segment(ds_a, out_incr, "seg_marker_bad", marker_file=correction_csv)
        incr_skinned = np.load(out_incr / "segments" / "seg_marker_bad" / "skinned_positions.npy")
        full_skinned = np.load(out_corr / "segments" / "seg_marker_bad" / "skinned_positions.npy")
        assert incr_skinned.shape == full_skinned.shape
        assert np.array_equal(incr_skinned, full_skinned), "incremental vs full skinned vertices differ"
        incr_fk = np.load(out_incr / "segments" / "seg_marker_bad" / "fk_joint_positions.npy")
        full_fk = np.load(out_corr / "segments" / "seg_marker_bad" / "fk_joint_positions.npy")
        assert np.array_equal(incr_fk, full_fk)
        # Other segments' artifacts are byte-identical to the original full run.
        untouched = ["seg_baseline", "seg_weight_spike", "seg_mixed"]
        for sid in untouched:
            before = hash_tree(out_a / "segments" / sid)
            after = hash_tree(out_incr / "segments" / sid)
            assert before == after, f"segment {sid} artifacts changed during incremental recompute"
        assert hash_tree(out_a)["input_manifest.json"] == hash_tree(out_incr)["input_manifest.json"]
        report_before = json.loads((out_a / "report.json").read_text())
        report_after = json.loads((out_incr / "report.json").read_text())
        before_entries = {item["segment_id"]: item for item in report_before["segments"]}
        after_entries = {item["segment_id"]: item for item in report_after["segments"]}
        for sid in untouched:
            assert before_entries[sid] == after_entries[sid], f"report field for {sid} changed"
        before_diag = {d["segment_id"]: d for d in report_before["diagnosis_report"]["segment_diagnoses"]}
        after_diag = {d["segment_id"]: d for d in report_after["diagnosis_report"]["segment_diagnoses"]}
        for sid in untouched:
            assert before_diag[sid] == after_diag[sid]
        return {"skinned_vertices_exact_equal": int(incr_skinned.shape[0] * incr_skinned.shape[1]),
                "untouched_segments_byte_identical": untouched}

    suite.check("09_incremental_segment_recompute_equivalence", check_incremental)

    # Determinism: two independent full runs produce identical artifact trees.
    def check_determinism() -> dict[str, Any]:
        run_full(ds_a, out_det2)
        first = hash_tree(out_a)
        second = hash_tree(out_det2)
        assert first == second, "two full runs produced different output files"
        return {"compared_files": len(first), "all_byte_identical": True}

    suite.check("10_two_full_runs_byte_identical", check_determinism)

    # 8. Diagnostic images exist, are valid and use the dataset camera size.
    def check_render_views() -> dict[str, Any]:
        dataset = load_dataset(ds_a)
        width = int(dataset.camera["image_width"])
        height = int(dataset.camera["image_height"])
        pngs = sorted((out_a / "segments").rglob("*.png"))
        assert len(pngs) >= 20, len(pngs)
        checked = 0
        red_pixels = 0
        for path in pngs:
            with Image.open(path) as image:
                image.load()
                assert image.mode in ("RGB", "RGBA")
                colors = image.getcolors(maxcolors=1_000_000)
                assert colors is not None and len(colors) > 20
                if path.name != f"{path.parent.parent.name}_contact.png" and "f030" in path.name:
                    rgb = image.convert("RGB")
                    arr = np.asarray(rgb)
                    red_mask = (arr[:, :, 0] > 200) & (arr[:, :, 1] < 110) & (arr[:, :, 2] < 110)
                    red_pixels += int(red_mask.sum())
                if "_contact" not in path.name:
                    assert image.size == (width, height), (path.name, image.size, (width, height))
                checked += 1
        assert red_pixels > 500, red_pixels
        report = json.loads((out_a / "report.json").read_text())
        for segment in report["segments"]:
            for view in segment["view_files"]:
                assert (out_a / view).exists(), view
        return {"png_count": len(pngs), "frame_images_checked": checked,
                "camera_size": [width, height], "red_overlay_pixels_peak": red_pixels}

    suite.check("11_diagnostic_views_rendered", check_render_views)

    return suite.report()


def main() -> int:  # pragma: no cover - thin wrapper
    result = run_acceptance_suite()
    write_json(REPO_ROOT / "output" / "acceptance_report.json", result)
    for check in result["checks"]:
        print(f"[{'PASS' if check['ok'] else 'FAIL'}] {check['name']}: {check['detail']}")
    return 0 if result["ok"] else 1


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
