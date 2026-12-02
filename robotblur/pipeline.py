"""End-to-end blur pipeline with persistence and parameter-change recompute."""

from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Any, Callable

import numpy as np

from . import TOOL, VERSION
from .blur import accumulate_block
from .config import RunConfig
from .diagnostics import build_diagnostics
from .motion import MotionEstimator, evaluate_motion
from .sampling import adaptive_counts, plan_fingerprint, sampling_distribution
from .schema import load_bundle
from .store import ARRAY_FILES, RunStore, compare_run_dirs


def _diff_config(old: dict[str, Any] | None, new: RunConfig) -> list[str]:
    if not old:
        return list(new.to_dict().keys())
    new_dict = new.to_dict()
    return sorted(key for key, value in new_dict.items()
                  if old.get(key) != value)


def run_pipeline(samples_dir: str | Path, out_dir: str | Path,
                 config: RunConfig | None = None, *,
                 mode: str = "auto",
                 build_diagnostics_views: bool = True,
                 log: Callable[[str], None] = print) -> dict[str, Any]:
    """Run the blur kernel into ``out_dir``.

    Modes:
      * ``full``        - recompute every pixel and overwrite the store.
      * ``incremental`` - require an existing store; recompute only plan-changed
                          pixels and reuse persisted aggregation elsewhere.
      * ``auto``        - incremental when a store exists with a different
                          config hash, otherwise full.
    """
    started = time.perf_counter()
    bundle = load_bundle(samples_dir)
    cfg = config or RunConfig(exposure=bundle.exposure)
    cfg.validate(frame_dt=bundle.frame_dt)

    store = RunStore(out_dir)
    old_manifest = store.load_manifest() if store.exists() else None
    if mode == "incremental" and old_manifest is None:
        from .errors import ConfigError
        raise ConfigError("incremental run requires an existing run store",
                          details={"out_dir": str(out_dir)})
    incremental = (mode == "incremental"
                  or (mode == "auto" and old_manifest is not None
                      and old_manifest.get("config_hash") != cfg.config_hash()))

    estimator = MotionEstimator(bundle)
    motion_fields = estimator.estimate_fields(cfg)
    motion_report = evaluate_motion(bundle, motion_fields, cfg)

    h, w, n = bundle.height, bundle.width, bundle.n_frames
    paths = np.zeros((n, h, w), dtype=np.float64)
    counts = np.zeros((n, h, w), dtype=np.int32)
    signatures = np.zeros((n, h, w), dtype=np.uint64)
    for f in range(n):
        paths[f] = estimator.path_length_grid(f, cfg.exposure)
        counts[f] = adaptive_counts(paths[f], cfg.step_px, cfg.max_samples)
        signatures[f] = plan_fingerprint(counts[f], cfg.exposure)

    arrays: dict[str, np.ndarray]
    incremental_report: dict[str, Any] | None = None

    if incremental:
        arrays = store.load_arrays()
        for key in ("blur", "accum_color", "weight_sum", "sampling_counts",
                    "plan_signature", "path_length", "motion_vectors",
                    "motion_confidence", "motion_roundtrip", "color"):
            if key not in arrays:
                raise RuntimeError(f"existing store missing array {key}")
        frame_reports: list[dict[str, Any]] = []
        total_affected = 0
        total_recomputed = 0
        affected_frames: list[int] = []
        all_idx = np.arange(h * w)
        for f in range(n):
            old_sig = arrays["plan_signature"][f]
            affected = np.flatnonzero(signatures[f].ravel() != old_sig.ravel())
            total_affected += int(affected.size)
            frame_entry: dict[str, Any] = {
                "frame": f,
                "affected_pixels": int(affected.size),
                "frame_pixels": h * w,
                "affected_fraction": round(float(affected.size / (h * w)), 6),
                "recomputed": bool(affected.size > 0),
            }
            if affected.size:
                result = accumulate_block(
                    bundle, estimator, f, affected,
                    counts[f].ravel()[affected], cfg)
                arrays["blur"][f].reshape(h * w, 3)[affected] = result.blur_u8
                arrays["accum_color"][f].reshape(h * w, 3)[affected] = result.accum_color
                arrays["weight_sum"][f].ravel()[affected] = result.weight_sum
                total_recomputed += int(affected.size)
                affected_frames.append(f)
            frame_reports.append(frame_entry)
        arrays["sampling_counts"] = counts
        arrays["plan_signature"] = signatures
        arrays["path_length"] = paths
        arrays["motion_vectors"] = motion_fields.vectors
        arrays["motion_confidence"] = motion_fields.confidence
        arrays["motion_roundtrip"] = motion_fields.roundtrip
        arrays["color"] = bundle.color
        incremental_report = {
            "mode": "incremental",
            "old_config_hash": old_manifest.get("config_hash"),
            "new_config_hash": cfg.config_hash(),
            "changed_config_fields": _diff_config(old_manifest.get("config"), cfg),
            "affected_frames": affected_frames,
            "frames": frame_reports,
            "total_affected_pixels": total_affected,
            "recomputed_pixels": total_recomputed,
            "reused_pixels": int(n * h * w - total_recomputed),
            "recomputed_fraction": round(total_recomputed / (n * h * w), 6),
        }
        log(f"incremental: changed fields {incremental_report['changed_config_fields']}; "
            f"affected frames {affected_frames}; recomputed "
            f"{total_recomputed}/{n * h * w} pixels "
            f"({incremental_report['recomputed_fraction'] * 100:.1f}%)")
    else:
        blur = np.zeros((n, h, w, 3), dtype=np.uint8)
        accum_color = np.zeros((n, h, w, 3), dtype=np.float64)
        weight_sum = np.zeros((n, h, w), dtype=np.float64)
        all_idx = np.arange(h * w)
        for f in range(n):
            result = accumulate_block(bundle, estimator, f, all_idx,
                                      counts[f].ravel(), cfg)
            blur[f] = result.blur_u8.reshape(h, w, 3)
            accum_color[f] = result.accum_color.reshape(h, w, 3)
            weight_sum[f] = result.weight_sum.reshape(h, w)
        arrays = {
            "blur": blur,
            "color": bundle.color,
            "motion_vectors": motion_fields.vectors,
            "motion_confidence": motion_fields.confidence,
            "motion_roundtrip": motion_fields.roundtrip,
            "sampling_counts": counts,
            "plan_signature": signatures,
            "path_length": paths,
            "accum_color": accum_color,
            "weight_sum": weight_sum,
        }
        log(f"full run: {n} frames {w}x{h}; "
            f"multi-sample pixels {int((counts > 1).sum())}")

    store.save_arrays(arrays)
    distribution = sampling_distribution(counts, cfg.max_samples)
    (store.dir / "sampling_distribution.json").write_text(
        json.dumps(distribution, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8")
    (store.dir / "motion_report.json").write_text(
        json.dumps(motion_report, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8")

    diagnostic_report = None
    if build_diagnostics_views:
        diagnostic_report = build_diagnostics(
            bundle, arrays, cfg, store.dir, motion_report=motion_report)

    elapsed = time.perf_counter() - started
    manifest_document = {
        "schema": "robotblur-run-store/v1",
        "tool": TOOL,
        "tool_version": VERSION,
        "samples_dir": str(Path(samples_dir).resolve()),
        "seed": bundle.manifest.get("seed"),
        "camera_view": bundle.manifest.get("camera_view"),
        "config": cfg.to_dict(),
        "config_hash": cfg.config_hash(),
        "bundle_baseline_order": bundle.baseline.get("frame_order"),
        "run_mode": "incremental" if incremental else "full",
        "elapsed_seconds": round(elapsed, 3),
        "arrays": store.file_index(),
    }
    store.write_manifest(manifest_document)

    report = {
        "schema": "robotblur-run-report/v1",
        "out_dir": str(store.dir),
        "config_hash": cfg.config_hash(),
        "config": cfg.to_dict(),
        "elapsed_seconds": round(elapsed, 3),
        "sampling_distribution": distribution,
        "motion": {k: v for k, v in motion_report.items() if k != "per_frame"},
        "incremental": incremental_report,
        "diagnostics": {
            "report": "diagnostic_report.json",
            "all_fast_pixels_meet_step":
                diagnostic_report["all_fast_pixels_meet_step"]
                if diagnostic_report else None,
            "totals": diagnostic_report["totals"] if diagnostic_report else None,
        },
    }
    (store.dir / "run_report.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return report


def run_incremental_demo(samples_dir: str | Path, work_dir: str | Path,
                         scenarios: list[dict[str, RunConfig]] | None = None
                         ) -> dict[str, Any]:
    """A->B incremental store vs a fresh full B store, pixel-by-pixel."""
    work = Path(work_dir)
    work.mkdir(parents=True, exist_ok=True)
    if scenarios is None:
        scenarios = [
            {
                "name": "exposure_change",
                "config_a": RunConfig(exposure=0.09, max_samples=64, step_px=1.0),
                "config_b": RunConfig(exposure=0.12, max_samples=64, step_px=1.0),
            },
            {
                "name": "max_samples_change",
                "config_a": RunConfig(exposure=0.09, max_samples=64, step_px=1.0),
                "config_b": RunConfig(exposure=0.09, max_samples=8, step_px=1.0),
            },
        ]
    results: list[dict[str, Any]] = []
    for scenario in scenarios:
        name = scenario["name"]
        cfg_a: RunConfig = scenario["config_a"]
        cfg_b: RunConfig = scenario["config_b"]
        scenario_dir = work / name
        store_dir = scenario_dir / "store"
        full_b_dir = scenario_dir / "full_B"
        run_pipeline(samples_dir, store_dir, cfg_a, mode="full",
                     build_diagnostics_views=False, log=lambda _m: None)
        inc_report = run_pipeline(samples_dir, store_dir, cfg_b, mode="auto",
                                  build_diagnostics_views=False, log=lambda _m: None)
        run_pipeline(samples_dir, full_b_dir, cfg_b, mode="full",
                    build_diagnostics_views=False, log=lambda _m: None)
        comparison = compare_run_dirs(store_dir, full_b_dir)
        inc = inc_report["incremental"] or {}
        results.append({
            "scenario": name,
            "config_a": cfg_a.to_dict(),
            "config_b": cfg_b.to_dict(),
            "changed_config_fields": inc.get("changed_config_fields", []),
            "affected_frames": inc.get("affected_frames", []),
            "total_affected_pixels": inc.get("total_affected_pixels", 0),
            "recomputed_pixels": inc.get("recomputed_pixels", 0),
            "reused_pixels": inc.get("reused_pixels", 0),
            "recomputed_fraction": inc.get("recomputed_fraction", 0.0),
            "comparison": comparison,
            "passed": bool(comparison["pixel_identical"]),
        })
    document = {
        "schema": "robotblur-incremental-consistency/v1",
        "work_dir": str(work.resolve()),
        "scenarios": results,
        "passed": all(item["passed"] for item in results),
    }
    (work / "incremental_consistency.json").write_text(
        json.dumps(document, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return document


__all__ = ["run_pipeline", "run_incremental_demo", "ARRAY_FILES"]
