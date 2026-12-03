#!/usr/bin/env python3
"""Offline acceptance checks for the glass-furnace contrast pipeline.

Run from any directory:
    python3 furnace_contrast_pipeline/scripts/acceptance_check.py
"""
from __future__ import annotations

import csv
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import numpy as np

PROJECT_DIR = Path(__file__).resolve().parents[1]
WORKSPACE_ROOT = PROJECT_DIR.parent
RESULTS_DIR = WORKSPACE_ROOT / "results"
ACCEPT_DIR = RESULTS_DIR / "acceptance"
MAIN_RUN = RESULTS_DIR / "run_main"


class CheckRecorder:
    def __init__(self) -> None:
        self.checks: list[dict] = []
        self.failures: list[str] = []

    def check(self, name: str, condition: bool, details: object = "") -> None:
        status = "pass" if condition else "fail"
        self.checks.append({"name": name, "status": status, "details": details})
        if not condition:
            self.failures.append(name)
            print(f"[FAIL] {name}: {details}")
        else:
            print(f"[PASS] {name}")

    def require(self, name: str, condition: bool, details: object = "") -> None:
        self.check(name, condition, details)
        if not condition:
            raise AssertionError(f"{name}: {details}")


def run_cli(*args: str, expect_success: bool = True) -> subprocess.CompletedProcess[str]:
    env = os.environ.copy()
    env["PYTHONPATH"] = str(PROJECT_DIR) + (os.pathsep + env["PYTHONPATH"] if env.get("PYTHONPATH") else "")
    command = [sys.executable, "-m", "furnace_contrast.cli", *args]
    completed = subprocess.run(
        command,
        cwd=PROJECT_DIR,
        env=env,
        text=True,
        capture_output=True,
        check=False,
    )
    if expect_success and completed.returncode != 0:
        raise AssertionError(
            f"Command failed ({completed.returncode}): {' '.join(command)}\n"
            f"stdout:\n{completed.stdout[-2000:]}\nstderr:\n{completed.stderr[-4000:]}"
        )
    return completed


def read_losses(run_dir: Path) -> list[float]:
    with (run_dir / "loss_curve.csv").open(encoding="utf-8") as handle:
        rows = list(csv.DictReader(handle))
    return [float(row["loss_total"]) for row in rows]


def read_json(path: Path) -> object:
    return json.loads(path.read_text(encoding="utf-8"))


def main() -> int:
    ACCEPT_DIR.mkdir(parents=True, exist_ok=True)
    recorder = CheckRecorder()

    try:
        recorder.require("numpy_available", np.__version__ is not None, np.__version__)

        # Fresh fixed-seed reruns with the same short schedule must match exactly.
        ref_dir = ACCEPT_DIR / "ref8"
        repro_dir = ACCEPT_DIR / "repro8"
        run_cli("run", "--config", "configs/default.json", "--output-dir", str(ref_dir), "--epochs", "8")
        run_cli("run", "--config", "configs/default.json", "--output-dir", str(repro_dir), "--epochs", "8")
        ref_losses = read_losses(ref_dir)
        repro_losses = read_losses(repro_dir)
        recorder.require("loss_sequence_reproducible", ref_losses == repro_losses, {
            "ref": ref_losses,
            "repro": repro_losses,
        })

        # Interrupt after three rounds, then resume to eight and compare with uninterrupted run.
        interrupt_dir = ACCEPT_DIR / "interrupt3"
        run_cli("run", "--config", "configs/default.json", "--output-dir", str(interrupt_dir), "--epochs", "3")
        bad_fp_dir = ACCEPT_DIR / "fingerprint_mismatch"
        shutil.copytree(interrupt_dir, bad_fp_dir, dirs_exist_ok=True)
        bad_config_path = bad_fp_dir / "run_config.json"
        bad_config = read_json(bad_config_path)
        assert isinstance(bad_config, dict)
        bad_config["temperature"] = 0.31
        bad_config_path.write_text(json.dumps(bad_config, ensure_ascii=False, indent=2), encoding="utf-8")

        mismatch = run_cli("resume", "--run-dir", str(bad_fp_dir), "--target-epochs", "4", expect_success=False)
        recorder.check(
            "checkpoint_config_fingerprint_rejected",
            mismatch.returncode == 4 and "E_CHECKPOINT_CONFIG_MISMATCH" in mismatch.stderr,
            {"returncode": mismatch.returncode, "stderr": mismatch.stderr.strip()[:500]},
        )

        resume = run_cli("resume", "--run-dir", str(interrupt_dir), "--target-epochs", "8")
        resumed_losses = read_losses(interrupt_dir)
        recorder.require("resume_loss_sequence_matches_uninterrupted", resumed_losses == ref_losses, {
            "resumed": resumed_losses,
            "reference": ref_losses,
        })
        recorder.check("resume_cli_success", resume.returncode == 0, resume.stdout[-500:])

        # Business error codes for missing/invalid configuration and query arguments.
        missing_config = run_cli(
            "run", "--config", str(ACCEPT_DIR / "missing_config.json"), "--output-dir", str(ACCEPT_DIR / "x"),
            expect_success=False,
        )
        recorder.check(
            "missing_config_ecode",
            missing_config.returncode != 0 and missing_config.stderr.lstrip().startswith("E_CONFIG_NOT_FOUND"),
            missing_config.stderr.strip()[:300],
        )

        invalid_config_path = ACCEPT_DIR / "invalid_config.json"
        default_config = read_json(PROJECT_DIR / "configs" / "default.json")
        assert isinstance(default_config, dict)
        default_config["temperature"] = -1.0
        invalid_config_path.write_text(json.dumps(default_config, ensure_ascii=False, indent=2), encoding="utf-8")
        invalid_config = run_cli(
            "run", "--config", str(invalid_config_path), "--output-dir", str(ACCEPT_DIR / "bad_config_run"),
            expect_success=False,
        )
        recorder.check(
            "invalid_config_ecode",
            invalid_config.returncode != 0 and "E_CONFIG_INVALID" in invalid_config.stderr,
            invalid_config.stderr.strip()[:300],
        )

        empty_query = run_cli("query", "--run-dir", str(MAIN_RUN), expect_success=False)
        recorder.check(
            "query_target_required_ecode",
            empty_query.returncode == 2 and "E_QUERY_TARGET_REQUIRED" in empty_query.stderr,
            empty_query.stderr.strip()[:300],
        )

        # Main run artifacts and scientific acceptance metrics.
        required_files = [
            "generator_manifest.json",
            "sample_statistics.json",
            "segment_manifest.json",
            "fragment_pair_stats.csv",
            "pair_statistics.json",
            "loss_curve.csv",
            "training_history.json",
            "hard_negative_stats.json",
            "hard_negative_curve.csv",
            "validation_metrics.json",
            "query_results.json",
            "query_summary.json",
            "run_summary.json",
            "run_config.json",
            "synthetic_series.npz",
            "segments.npz",
            "vector_store/vector_store.npz",
            "vector_store/vector_store_metadata.json",
            "model/encoder_params.npz",
            "model/projection_params.npz",
            "model/model_params.npz",
            "checkpoints/latest_checkpoint.npz",
        ]
        existing = {path for path in required_files if (MAIN_RUN / path).is_file()}
        recorder.require("all_required_artifacts_exist", len(existing) == len(required_files), {
            "missing": sorted(set(required_files) - existing),
        })

        manifest = read_json(MAIN_RUN / "generator_manifest.json")
        assert isinstance(manifest, dict)
        recorder.check(
            "generator_truth_mapping_complete",
            len(manifest.get("events", [])) == 24
            and len(manifest.get("batch_defect_reports", [])) == 24
            and len(manifest.get("defect_records", [])) == 3
            and set(manifest.get("defect_mapping", {})) == {
                "temperature_ramp",
                "surface_texture_fluctuation",
                "pressure_drop",
            },
            {"events": len(manifest.get("events", [])), "mapping": manifest.get("defect_mapping")},
        )

        sample_stats = read_json(MAIN_RUN / "sample_statistics.json")
        assert isinstance(sample_stats, dict)
        pair_counts = sample_stats["pair_counts"]
        recorder.check(
            "pair_statistics_valid",
            pair_counts["positive_pairs"] > 0
            and pair_counts["negative_pairs"] > 0
            and 0.0 < pair_counts["cross_kiln_negative_ratio"] < 1.0
            and sample_stats["counts"]["train_segments"] == 88
            and sample_stats["counts"]["validation_segments"] == 24,
            pair_counts,
        )

        main_losses = read_losses(MAIN_RUN)
        recorder.check("main_loss_curve_length_and_finite", len(main_losses) == 60 and all(np.isfinite(main_losses)), {
            "epochs": len(main_losses), "first": main_losses[0], "last": main_losses[-1],
        })

        hard_history = read_json(MAIN_RUN / "hard_negative_stats.json")
        assert isinstance(hard_history, list) and hard_history
        final_hard = hard_history[-1]["hard_negative_stats"]
        any_same_kiln_hard = any(
            item["hard_negative_stats"].get("same_kiln_diff_defect", 0) > 0 for item in hard_history
        )
        any_cross_same_defect_hard = any(
            item["hard_negative_stats"].get("cross_kiln_same_defect", 0) > 0 for item in hard_history
        )
        any_suppressed_pseudo = any(
            item["hard_negative_stats"].get("cross_kiln_same_defect_suppressed", 0) > 0
            for item in hard_history
        )
        weights = final_hard["weight_config"]
        recorder.check(
            "hard_negative_category_reweighting_distinguished",
            any_same_kiln_hard
            and any_cross_same_defect_hard
            and any_suppressed_pseudo
            and weights["same_kiln_diff_defect"] == 2.5
            and weights["cross_kiln_same_defect_soft"] == 0.25
            and weights["cross_kiln_same_defect_suppressed"] == 0.0
            and final_hard["pseudo_suppression_threshold"] == 0.72,
            {
                "final": {
                    key: final_hard.get(key)
                    for key in (
                        "hard_pair_total",
                        "same_kiln_diff_defect",
                        "cross_kiln_same_defect",
                        "cross_kiln_same_defect_soft",
                        "cross_kiln_same_defect_suppressed",
                    )
                },
                "weights": weights,
            },
        )

        history = read_json(MAIN_RUN / "training_history.json")
        assert isinstance(history, list)
        reweight_deltas = [float(row["loss_reweight_delta"]) for row in history]
        recorder.check(
            "reweight_loss_change_recorded",
            all("loss_before_reweight" in row and "loss_after_reweight" in row for row in history)
            and any(abs(delta) > 1e-12 for delta in reweight_deltas),
            {"first_delta": reweight_deltas[0], "last_delta": reweight_deltas[-1]},
        )

        metrics = read_json(MAIN_RUN / "validation_metrics.json")
        assert isinstance(metrics, dict)
        overall = metrics["overall"]
        recorder.check(
            "validation_association_metrics",
            overall["category_hit_rate"] == 1.0
            and overall["record_hit_at_1"] == 1.0
            and overall["mean_association_rank"] == 1.0
            and len(metrics["per_segment"]) == 24
            and all(group["category_hit_rate"] == 1.0 for group in metrics["by_defect_category"].values())
            and all(group["record_hit_at_1"] == 1.0 for group in metrics["by_anomaly_type"].values()),
            {"overall": overall, "by_category": metrics["by_defect_category"]},
        )

        query_summary = read_json(MAIN_RUN / "query_summary.json")
        assert isinstance(query_summary, dict)
        representative_id = query_summary["representative_segment_queries"][0]["segment_id"]
        cli_query_a = ACCEPT_DIR / "cli_query_a.json"
        cli_query_b = ACCEPT_DIR / "cli_query_b.json"
        run_cli(
            "query", "--run-dir", str(MAIN_RUN), "--segment-id", representative_id,
            "--top-k", "10", "--output", str(cli_query_a),
        )
        run_cli(
            "query", "--run-dir", str(MAIN_RUN), "--segment-id", representative_id,
            "--top-k", "10", "--output", str(cli_query_b),
        )
        query_a = read_json(cli_query_a)
        query_b = read_json(cli_query_b)
        recorder.require("cli_query_reload_reproducible", query_a == query_b, representative_id)

        sys.path.insert(0, str(PROJECT_DIR))
        from furnace_contrast.query import AssociationQueryService
        from furnace_contrast.vectorstore import VectorStore

        store = VectorStore.load(MAIN_RUN)
        api_result = AssociationQueryService(store).query_segment(representative_id, top_k=10)
        recorder.check(
            "cli_query_matches_disk_vector_store_api",
            query_a["segment_query"] == api_result,
            {"segment_id": representative_id, "record": api_result["associated_defect_record_id"]},
        )

        reverse = run_cli("query", "--run-dir", str(MAIN_RUN), "--category", "边部气泡", "--top-k", "5")
        reverse_payload = json.loads(reverse.stdout)
        reverse_data = reverse_payload["category_reverse_query"]
        recorder.check(
            "reverse_category_search_works",
            reverse_data["category_code"] == "EDGE_BUBBLE"
            and reverse_data["total_matching_anomaly_segments"] > 0
            and len(reverse_data["matched_anomaly_segments"]) == 5,
            {"count": reverse_data["total_matching_anomaly_segments"], "ids": [x["segment_id"] for x in reverse_data["matched_anomaly_segments"]]},
        )

        query_results = read_json(MAIN_RUN / "query_results.json")
        assert isinstance(query_results, dict)
        recorder.check(
            "pipeline_disk_reload_check_passed",
            all(item["identical_after_disk_reload"] for item in query_results["persistence_reload_check"]),
            query_results["persistence_reload_check"],
        )

        checkpoint = np.load(MAIN_RUN / "checkpoints" / "latest_checkpoint.npz", allow_pickle=False)
        recorder.check(
            "checkpoint_contains_optimizer_and_epoch",
            int(checkpoint["epoch_completed"]) == 60
            and int(checkpoint["optimizer_step"]) == 60
            and any(name.startswith("moment_") for name in checkpoint.files)
            and any(name.startswith("variance_") for name in checkpoint.files)
            and any(name.startswith("param_proj2_w") for name in checkpoint.files),
            {"epoch": int(checkpoint["epoch_completed"]), "files": len(checkpoint.files)},
        )

        from furnace_contrast.checkpoint import load_model_params
        from furnace_contrast.config import Config
        from furnace_contrast.model import encode

        saved_config = read_json(MAIN_RUN / "run_config.json")
        assert isinstance(saved_config, dict)
        saved_config.pop("config_fingerprint", None)
        reloaded_cfg = Config(**saved_config)
        reloaded_params = load_model_params(MAIN_RUN)
        segments_npz = np.load(MAIN_RUN / "segments.npz", allow_pickle=False)
        vector_npz = np.load(MAIN_RUN / "vector_store" / "vector_store.npz", allow_pickle=False)
        reloaded_train_embeddings = encode(
            reloaded_params, segments_npz["x"][segments_npz["train_indices"]], reloaded_cfg
        )
        reloaded_validation_embeddings = encode(
            reloaded_params, segments_npz["x"][segments_npz["validation_indices"]], reloaded_cfg
        )
        train_max_diff = float(
            np.max(np.abs(reloaded_train_embeddings - vector_npz["embedding_train"]))
        )
        validation_max_diff = float(
            np.max(np.abs(reloaded_validation_embeddings - vector_npz["embedding_validation"]))
        )
        recorder.check(
            "saved_encoder_projection_reproduces_vector_store",
            train_max_diff < 1e-10 and validation_max_diff < 1e-10,
            {"train_max_abs_diff": train_max_diff, "validation_max_abs_diff": validation_max_diff},
        )

    except Exception as exc:  # noqa: BLE001 - acceptance report must capture all failures
        recorder.check("acceptance_execution", False, f"{type(exc).__name__}: {exc}")
        import traceback
        traceback.print_exc()

    report = {
        "passed": not recorder.failures,
        "check_count": len(recorder.checks),
        "failed_checks": recorder.failures,
        "checks": recorder.checks,
    }
    report_path = ACCEPT_DIR / "acceptance_report.json"
    report_path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"\nAcceptance report: {report_path}")
    print(f"PASSED={report['passed']} ({len(recorder.checks)} checks, {len(recorder.failures)} failures)")
    return 0 if report["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
