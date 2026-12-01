"""Acceptance verification against embedded truth and human annotations."""

from __future__ import annotations

import json
import tempfile
from pathlib import Path
from typing import Any

import numpy as np

from .config import PipelineConfig
from .judge import judge_pairs
from .pipeline import run_pipeline
from .schema import discover_sample_dirs, load_sample
from .snapshot import load_snapshot_manifest, compare_snapshot_hashes


def _load_json(path: Path) -> dict[str, Any]:
    with path.open("r", encoding="utf-8") as handle:
        return json.load(handle)


def _match_holes(report_holes: list[dict[str, Any]], truth_holes: list[Any]) -> list[dict[str, Any]]:
    """Greedy nearest-centroid matching between kernel components and generator specs."""
    truth_records = [
        {"hole_id": h.hole_id, "kind_truth": h.kind_truth, "owner": h.owner,
         "cx": h.center[0] if len(h.center) == 2 else None,
         "cy": h.center[1] if len(h.center) == 2 else None}
        for h in truth_holes
    ]
    matches: list[dict[str, Any]] = []
    used: set[int] = set()
    for hole in report_holes:
        kx, ky = hole["centroid_xy"]
        best = None
        best_dist = float("inf")
        for j, truth in enumerate(truth_records):
            if j in used or truth["cx"] is None:
                continue
            distance = float(np.hypot(kx - truth["cx"], ky - truth["cy"]))
            if distance < best_dist:
                best_dist = distance
                best = j
        if best is not None and best_dist <= 14.0:
            used.add(best)
            truth = truth_records[best]
            expected_code = 2 if truth["kind_truth"] == "intra_stroke" else 1
            matches.append({
                "kernel_hole_id": hole["hole_id"],
                "matched_truth_hole_id": truth["hole_id"],
                "centroid_distance": round(best_dist, 3),
                "kernel_kind": hole["kind"],
                "truth_kind": truth["kind_truth"],
                "label_match": hole["label_code"] == expected_code,
                "kernel_owner": hole["owner_stroke"],
                "truth_owner": truth["owner"],
                "owner_match": (hole["owner_stroke"] == truth["owner"])
                if truth["owner"] else None,
            })
        else:
            matches.append({
                "kernel_hole_id": hole["hole_id"],
                "matched_truth_hole_id": None,
                "centroid_distance": round(best_dist, 3) if best is not None else None,
                "label_match": False,
                "note": "no nearby truth hole spec",
            })
    return matches


def verify_run(
    samples_dir: str | Path,
    run_dir: str | Path,
    *,
    rerun_snapshots: bool = True,
    verbose: bool = False,
) -> dict[str, Any]:
    """Run all acceptance checks and write ``acceptance.json`` into ``run_dir``."""
    run_path = Path(run_dir)
    manifest = _load_json(run_path / "run_manifest.json")
    config = PipelineConfig.from_dict(manifest.get("config"))
    samples_root = Path(samples_dir)

    acceptance: dict[str, Any] = {
        "schema": "brushdepth-acceptance/v1",
        "run_dir": str(run_path),
        "config_hash": config.config_hash(),
        "samples": [],
        "checks": {},
        "passed": False,
    }
    all_pass = True
    totals = {"pairs": 0, "pairs_correct": 0, "holes": 0, "holes_label_correct": 0,
              "holes_owner_correct": 0, "holes_owner_evaluable": 0}

    for sample_dir in discover_sample_dirs(samples_root):
        sample = load_sample(sample_dir)
        sample_dir_out = run_path / sample.sample_id
        repaired = np.load(sample_dir_out / "repaired_depth.npy").astype(np.float64)
        labels = np.load(sample_dir_out / "hole_labels.npy")
        hole_report = _load_json(sample_dir_out / "hole_report.json")
        judgment_doc = _load_json(sample_dir_out / "overlap_judgments.json")
        reference_doc = _load_json(sample_dir_out / "reference_check.json")
        naive_doc = _load_json(sample_dir_out / "diagnostics_naive_baseline.json")

        hole_mask = sample.hole_mask.astype(bool)
        error_all = np.abs(repaired - sample.depth_truth.astype(np.float64))
        error_hole = error_all[hole_mask]
        repair_check = {
            "depth_tol": sample.depth_tol,
            "max_abs_error_all_pixels": round(float(error_all.max()), 8),
            "max_abs_error_hole_pixels": round(float(error_hole.max()), 8),
            "mean_abs_error_hole_pixels": round(float(error_hole.mean()), 8),
            "rmse_error_hole_pixels": round(float(np.sqrt(np.mean(error_hole ** 2))), 8),
            "pixels_checked": int(error_all.size),
            "hole_pixels_checked": int(hole_mask.sum()),
            "passed": bool(error_hole.max() <= sample.depth_tol
                          and error_all.max() <= max(sample.depth_tol, 0.03)),
        }
        if not repair_check["passed"]:
            all_pass = False

        matches = _match_holes(hole_report["holes"], sample.hole_truth)
        label_correct = sum(1 for m in matches if m.get("label_match"))
        owner_eval = [m for m in matches if m.get("owner_match") is not None]
        owner_correct = sum(1 for m in owner_eval if m["owner_match"])
        classification_check = {
            "components": len(hole_report["holes"]),
            "matched": len(matches),
            "label_correct": label_correct,
            "label_accuracy": round(label_correct / max(len(matches), 1), 4),
            "owner_correct": owner_correct,
            "owner_evaluable": len(owner_eval),
            "matches": matches,
            "passed": len(matches) == len(sample.hole_truth) and label_correct == len(matches),
        }
        if not classification_check["passed"]:
            all_pass = False
        totals["holes"] += len(matches)
        totals["holes_label_correct"] += label_correct
        totals["holes_owner_correct"] += owner_correct
        totals["holes_owner_evaluable"] += len(owner_eval)

        judgments = judgment_doc["judgments"]
        pair_records = []
        for item in judgments:
            pair_records.append({
                "pair_id": item["pair_id"],
                "human_order": item["human_order"],
                "judged_order": item["judged_order"],
                "correct": item["correct"],
                "reversed": item["reversed"],
                "junction_normal_gradient": item["signals"]["junction_normal_gradient"],
                "mean_depth_a": item["signals"]["mean_depth_a"],
                "mean_depth_b": item["signals"]["mean_depth_b"],
                "pixels_a": item["signals"]["pixels_participating_a"],
                "pixels_b": item["signals"]["pixels_participating_b"],
            })
        pairs_correct = judgment_doc["correct_count"]
        order_check = {
            "pair_count": len(judgments),
            "correct": pairs_correct,
            "reversed": judgment_doc["reversed_count"],
            "accuracy": round(pairs_correct / max(len(judgments), 1), 4),
            "pairs": pair_records,
            "reversed_evidence": judgment_doc["reversed_pairs"],
            "passed": judgment_doc["reversed_count"] == 0
            and pairs_correct == len(sample.pairs),
        }
        if not order_check["passed"]:
            all_pass = False
        totals["pairs"] += len(judgments)
        totals["pairs_correct"] += pairs_correct

        # Gradient preservation: same judgment on embedded truth vs repaired field.
        truth_judgments = judge_pairs(sample, sample.depth_truth.astype(np.float64), config)
        grad_retention = []
        for rep_item, truth_item in zip(judgments, truth_judgments):
            g_rep = rep_item["signals"]["junction_normal_gradient"]
            g_true = truth_item["signals"]["junction_normal_gradient"]
            retention = abs(g_rep) / max(abs(g_true), 1e-12)
            sign_agree = (g_rep >= 0) == (g_true >= 0) or abs(g_true) < 1e-9
            grad_retention.append({
                "pair_id": rep_item["pair_id"],
                "gradient_repaired": g_rep,
                "gradient_truth": g_true,
                "retention_ratio": round(float(retention), 4),
                "sign_agreement": bool(sign_agree),
                "above_decision_threshold": bool(
                    abs(g_rep) >= config.gradient_min_per_px),
            })
        gradient_check = {
            "per_pair": grad_retention,
            "min_retention": round(min((g["retention_ratio"] for g in grad_retention), default=0.0), 4),
            "all_signs_agree": all(g["sign_agreement"] for g in grad_retention),
            "all_above_threshold": all(g["above_decision_threshold"] for g in grad_retention),
            "passed": all(g["sign_agreement"] and g["above_decision_threshold"]
                          and g["retention_ratio"] >= 0.9 for g in grad_retention),
        }
        if not gradient_check["passed"]:
            all_pass = False

        ref_stats = reference_doc["cross_check"]
        reference_check = {
            "stats": ref_stats,
            "top_differences": reference_doc["top_differences"],
            "attribution": reference_doc["attribution"],
            "passed": bool(ref_stats["within_threshold"]),
        }
        if not reference_check["passed"]:
            all_pass = False

        naive_summary = {
            "naive_correct": naive_doc["correct_count"],
            "naive_reversed": naive_doc["reversed_count"],
            "naive_reversed_pairs": naive_doc["reversed_pairs"],
        }

        sample_acceptance = {
            "sample_id": sample.sample_id,
            "seed": sample.seed,
            "repair_vs_truth": repair_check,
            "hole_classification": classification_check,
            "overlap_order": order_check,
            "junction_gradient_preservation": gradient_check,
            "reference_cross_check": reference_check,
            "naive_baseline": naive_summary,
            "passed": all([
                repair_check["passed"], classification_check["passed"],
                order_check["passed"], gradient_check["passed"], reference_check["passed"]]),
        }
        acceptance["samples"].append(sample_acceptance)
        if verbose:
            print(f"[verify] {sample.sample_id}: repair maxhole={repair_check['max_abs_error_hole_pixels']:.2e} "
                  f"labels={label_correct}/{len(matches)} order={pairs_correct}/{len(judgments)} "
                  f"refmax={ref_stats['main_vs_ref_max_abs']:.2e}")

    # Snapshot determinism: re-run the same configuration into a temp dir.
    snapshot_check: dict[str, Any] = {"rerun_performed": rerun_snapshots}
    if rerun_snapshots:
        with tempfile.TemporaryDirectory(prefix="brushdepth_snap_") as tmp:
            rerun_dir = Path(tmp) / "rerun"
            run_pipeline(samples_root, rerun_dir, config, write_outputs=True)
            first_manifest = load_snapshot_manifest(run_path)
            rerun_manifest = load_snapshot_manifest(rerun_dir)
            mismatches = compare_snapshot_hashes(first_manifest, rerun_manifest)
            snapshot_check.update({
                "first_snapshot_count": first_manifest.get("snapshot_count"),
                "rerun_snapshot_count": rerun_manifest.get("snapshot_count"),
                "mismatches": mismatches,
                "passed": len(mismatches) == 0,
            })
        if not snapshot_check["passed"]:
            all_pass = False
    acceptance["checks"]["snapshot_determinism"] = snapshot_check
    acceptance["checks"]["totals"] = totals
    acceptance["passed"] = all_pass

    _write_acceptance(run_path / "acceptance.json", acceptance)
    return acceptance


def _write_acceptance(path: Path, payload: dict[str, Any]) -> None:
    with path.open("w", encoding="utf-8") as handle:
        json.dump(payload, handle, ensure_ascii=False, indent=2, sort_keys=False)
        handle.write("\n")
