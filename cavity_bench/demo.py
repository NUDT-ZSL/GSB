"""End-to-end demonstration: generate -> round 1 -> attribution -> tuned incremental
-> full recompute -> pixel equivalence -> snapshot version audit -> round comparison."""

from __future__ import annotations

import json
import shutil
from pathlib import Path
from typing import Any

from . import FIXED_SEED
from .acceptance import verify_all
from .config import dump_config, load_config
from .generator import generate_dataset
from .pipeline import execute_full_run, execute_incremental_run
from .snapshot import (
    SnapshotVersionError,
    compare_enhanced_images,
    equivalence_check,
    strict_load_for_reconstruction,
    version_audit,
)
from .tuning import derive_adjusted_config


def _write_json(path: Path, payload: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def run_demo(root: str | Path = ".") -> dict[str, Any]:
    root = Path(root).resolve()
    data_dir = root / "data"
    snap_root = root / "snapshots"
    report_dir = root / "reports"
    config_dir = root / "configs"
    report_dir.mkdir(parents=True, exist_ok=True)
    config_dir.mkdir(parents=True, exist_ok=True)

    # 1) Fixed-seed dataset (regenerated deterministically every run).
    data = generate_dataset(data_dir, seed=FIXED_SEED)

    # 2) Round 1: checked-in under-tuned starting parameters.
    base_config_path = config_dir / "round_base.json"
    if not base_config_path.exists():
        raise FileNotFoundError(f"缺少基础参数文件 {base_config_path}")
    cfg_base = load_config(base_config_path)
    cfg_base.tag = "round1_base"
    result1, snap1, _ = execute_full_run(
        cfg_base, data, snapshot_root=snap_root, report_dir=report_dir,
        tag="round1_base", data_dir=data_dir,
    )

    # 3) Attribution-driven adjustment (filter strength at k0 + extra band).
    cfg_final = derive_adjusted_config(cfg_base, result1.report)
    cfg_final.tag = "round2_tuned"
    resolved_path = config_dir / "round_tuned.resolved.json"
    dump_config(cfg_final, resolved_path)

    # 4) Snapshot version audit + strict rejection of the stale global version.
    audit = version_audit(snap1, cfg_final)
    strict_message = None
    try:
        strict_load_for_reconstruction(snap1, cfg_final)
    except SnapshotVersionError as exc:
        strict_message = str(exc)
    audit["strict_load_refused"] = strict_message is not None
    audit["strict_load_message"] = strict_message
    audit["resolved_final_config"] = str(resolved_path.relative_to(root))
    _write_json(report_dir / "snapshot_version_audit.json", audit)

    # 5) Round 2a: incremental recompute using per-layer hash reconciliation.
    result2, snap2, inc_info = execute_incremental_run(
        cfg_final, snap1, data, snapshot_root=snap_root, report_dir=report_dir,
        tag="round2_incremental", data_dir=data_dir,
    )

    # 6) Round 2b: full recompute with the identical final parameters.
    result3, snap3, _ = execute_full_run(
        cfg_final, data, snapshot_root=snap_root, report_dir=report_dir,
        tag="round2_full", parent_dir=snap1, data_dir=data_dir,
    )

    # 7) Incremental vs full pixel-level equivalence.
    eq = equivalence_check(snap2, snap3, report_dir / "incremental_equivalence.json")
    _write_json(snap2 / "equivalence_vs_full.json", eq)

    # 8) Keep previous snapshot and localize the real round-over-round changes.
    comparison = compare_enhanced_images(
        snap1, snap2,
        csv_path=snap2 / "diff_pixels_prev_vs_cur.csv",
        overlay_path=snap2 / "diff_regions_overlay.png",
        label_old="round1_base", label_new="round2_incremental",
        zone_masks={
            "structural_edge_band": result2.regions["edge_band"],
            "flat_wood": result2.regions["flat"],
            "raw_edge_mask": data.edge_mask,
        },
        change_threshold=5,
    )
    _write_json(snap2 / "comparison_vs_prev.json", comparison)
    _write_json(report_dir / "round_comparison.json", comparison)
    shutil.copyfile(snap2 / "diff_pixels_prev_vs_cur.csv",
                    report_dir / "diff_pixels_round1_vs_round2.csv")
    if (snap2 / "diff_regions_overlay.png").exists():
        shutil.copyfile(snap2 / "diff_regions_overlay.png",
                        report_dir / "diff_regions_round1_vs_round2.png")
    shutil.copyfile(snap3 / "decomposition_params.json",
                    report_dir / "decomposition_params.json")

    # 9) Aggregate acceptance report.
    r1_metrics = result1.metrics
    r2_metrics = result3.metrics
    acceptance = {
        "demo_schema": "cavity-bench.demo-acceptance/v1",
        "seed": FIXED_SEED,
        "round1": {
            "snapshot": snap1.name,
            "param_version": result1.report["param_version"],
            "edge_retention": r1_metrics["edge_gradient_retention"],
            "flat_amp": r1_metrics["flat_noise_amplification"],
            "edge_pass": r1_metrics["edge_retention_pass"],
            "flat_pass": r1_metrics["flat_amp_pass"],
            "attribution": [
                {"metric": f["metric"], "cause": f["suspect_cause"],
                 "status": f["status"], "rerun_scope": f["rerun_scope"]}
                for f in result1.report["attribution"]
            ],
        },
        "round2_final": {
            "incremental_snapshot": snap2.name,
            "full_snapshot": snap3.name,
            "resolved_config": str(resolved_path.relative_to(root)),
            "param_version": result3.report["param_version"],
            "edge_retention": r2_metrics["edge_gradient_retention"],
            "flat_amp": r2_metrics["flat_noise_amplification"],
            "thresholds": r2_metrics["thresholds"],
            "edge_pass": r2_metrics["edge_retention_pass"],
            "flat_pass": r2_metrics["flat_amp_pass"],
            "identity_exact": result3.identity["exact_match"],
        },
        "incremental_equivalence": {
            "uint8_pixel_exact": eq["uint8_pixel_exact"],
            "differing_pixels": eq["differing_pixels"],
            "float64_max_abs_diff": eq["float64_max_abs_diff"],
        },
        "snapshot_version_audit": {
            "global_version_match": audit["global_version_match"],
            "strict_load_refused": audit["strict_load_refused"],
            "changed_parameter_paths": audit["changed_parameter_paths"],
        },
        "reuse_plan_summary": result2.reuse_plan["summary"],
        "round_change": {
            "differing_pixels": comparison["differing_pixels"],
            "significant_pixels": comparison["significant_change"]["significant_pixels"],
            "region_count": comparison["regions_total"],
            "pixels_csv": comparison["pixels_csv"],
            "zone_change_stats": comparison["zone_change_stats"],
        },
    }
    acceptance["accepted"] = bool(
        r2_metrics["overall_pass"]
        and result3.identity["exact_match"]
        and eq["uint8_pixel_exact"] and eq["differing_pixels"] == 0
        and audit["strict_load_refused"]
        and comparison["differing_pixels"] > 0
    )
    _write_json(report_dir / "acceptance_report.json", acceptance)

    verified = verify_all(root)
    acceptance["verify_accepted"] = verified["accepted"]
    _write_json(report_dir / "acceptance_report.json", acceptance)
    return acceptance
