"""分析流水线编排：批次读取 -> 基线 -> 切分 -> 特征 -> 判定 -> 目录/清单/产物落盘。"""
from __future__ import annotations

import platform
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import numpy as np

from .baseline import compute_change_frames, edge_truncation_check, robust_noise_sigma, sliding_median_baseline
from .catalog import catalog_dir_for, make_recurrence_key, make_segment_id, reconcile_and_store
from .classify import LABEL_ZH, classify_segment
from .features import extract_segment_features
from .loading import BatchData, load_batch
from .paths import REPO_ROOT, dump_json, load_json, sha256_file, write_csv
from .review import build_review_rows, render_review_markdown, write_review_csv
from .segmentation import segment_spectrogram

SEGMENT_CSV_FIELDS = [
    "segment_id",
    "batch_id",
    "label",
    "label_zh",
    "confidence",
    "confidence_band",
    "decision_rule_id",
    "t0",
    "t1",
    "start_time_s",
    "end_time_s",
    "f0",
    "f1",
    "center_freq_mhz",
    "bandwidth_mhz",
    "duration_s",
    "peak_mean_ratio",
    "fluctuation_periods",
    "best_astro_ref",
    "best_rfi_ref",
    "has_contradiction",
    "unresolved_contradiction",
    "verdict_source",
    "from_history",
    "inherited_from",
    "merged_gap_count",
    "evidence_count",
]

FRAME_CSV_FIELDS = [
    "frame_index",
    "time_s",
    "baseline_dev_median",
    "baseline_dev_p95",
    "baseline_dev_max",
    "frame_diff_max",
    "frame_diff_median",
    "frame_diff_energy",
    "change_z",
    "is_change_frame",
]


def analyze_batch(batch: BatchData, ana_cfg: dict[str, Any], refs_doc: dict[str, Any]) -> dict[str, Any]:
    """纯分析过程（不读写片段目录），供 CLI、扫描与验收复用。"""
    baseline_cfg = ana_cfg["baseline"]
    detection_cfg = ana_cfg["detection"]
    merge_cfg = ana_cfg["merge"]
    feature_cfg = ana_cfg["features"]

    baseline = sliding_median_baseline(batch.intensity, int(baseline_cfg["window_frames"]))
    deviation = batch.intensity - baseline
    noise_sigma = robust_noise_sigma(deviation)
    changes = compute_change_frames(batch.intensity, baseline, baseline_cfg, batch.time_s)
    edge_check = edge_truncation_check(batch.intensity, int(baseline_cfg["window_frames"]))

    raw_segments = segment_spectrogram(deviation, noise_sigma, detection_cfg, merge_cfg)

    segments: list[dict[str, Any]] = []
    for raw in raw_segments:
        seg = dict(raw)
        seg["batch_id"] = batch.batch_id
        seg["start_time_s"] = float(batch.time_s[raw["t0"]])
        seg["end_time_s"] = float(batch.time_s[raw["t1"]])
        seg["features"] = extract_segment_features(seg, batch, deviation, refs_doc, feature_cfg)
        seg["classification"] = classify_segment(seg, ana_cfg)
        seg["segment_id"] = make_segment_id(batch.batch_id, ana_cfg["config_version"], seg)
        seg["recurrence_key"] = make_recurrence_key(seg)
        segments.append(seg)

    review_rows = build_review_rows(segments)
    return {
        "batch_id": batch.batch_id,
        "segments": segments,
        "review_rows": review_rows,
        "baseline": baseline,
        "deviation": deviation,
        "noise_sigma": noise_sigma,
        "changes": changes,
        "edge_check": edge_check,
    }


def _segment_csv_row(seg: dict[str, Any]) -> dict[str, Any]:
    cls = seg["classification"]
    vals = seg["features"]["values"]
    return {
        "segment_id": seg["segment_id"],
        "batch_id": seg["batch_id"],
        "label": cls["label"],
        "label_zh": cls["label_zh"],
        "confidence": cls["confidence"],
        "confidence_band": cls["confidence_band"],
        "decision_rule_id": cls["decision_rule_id"],
        "t0": seg["t0"],
        "t1": seg["t1"],
        "start_time_s": seg["start_time_s"],
        "end_time_s": seg["end_time_s"],
        "f0": seg["f0"],
        "f1": seg["f1"],
        "center_freq_mhz": vals["center_freq_mhz"],
        "bandwidth_mhz": vals["bandwidth_mhz"],
        "duration_s": vals["duration_s"],
        "peak_mean_ratio": vals["peak_mean_ratio"],
        "fluctuation_periods": vals["fluctuation_periods"],
        "best_astro_ref": cls["scores"]["best_astro_ref"],
        "best_rfi_ref": cls["scores"]["best_rfi_ref"],
        "has_contradiction": cls["has_contradiction"],
        "unresolved_contradiction": cls["unresolved_contradiction"],
        "verdict_source": cls.get("verdict_source", "rule_engine"),
        "from_history": cls.get("from_history", False),
        "inherited_from": cls.get("inherited_from", ""),
        "merged_gap_count": len(seg.get("merged_gaps", [])),
        "evidence_count": len(cls.get("evidence", [])),
    }


def run_and_persist(
    batch_dir: str | Path,
    ana_config_path: str | Path = "config/analysis_config.json",
    refs_path: str | Path = "references/morphology_refs.json",
    output_root: str | Path | None = None,
    catalog_dir: str | Path | None = None,
    use_catalog: bool = True,
    write: bool = True,
) -> dict[str, Any]:
    ana_cfg = load_json(ana_config_path)
    refs_doc = load_json(refs_path)
    batch = load_batch(batch_dir)
    bundle = analyze_batch(batch, ana_cfg, refs_doc)
    segments = bundle["segments"]

    cat_dir = catalog_dir_for(REPO_ROOT, catalog_dir) if use_catalog else None
    if cat_dir is not None:
        reconcile_and_store(cat_dir, segments)
        bundle["review_rows"] = build_review_rows(segments)

    out_dir = None
    if write:
        root = Path(output_root) if output_root else REPO_ROOT / "output"
        if not root.is_absolute():
            root = REPO_ROOT / root
        out_dir = root / batch.batch_id
        out_dir.mkdir(parents=True, exist_ok=True)
        seg_dir = out_dir / "segments"
        seg_dir.mkdir(exist_ok=True)
        for stale in seg_dir.glob("SEG-*.json"):
            stale.unlink()

        np.savez_compressed(
            out_dir / "baseline.npz",
            baseline=bundle["baseline"],
            deviation=bundle["deviation"],
            noise_sigma=bundle["noise_sigma"],
            freq_mhz=batch.freq_mhz,
            time_s=batch.time_s,
        )
        write_csv(out_dir / "baseline_frame_summary.csv", bundle["changes"]["frame_rows"], FRAME_CSV_FIELDS)
        dump_json(
            out_dir / "change_frames.json",
            {
                "batch_id": batch.batch_id,
                "config_version": ana_cfg["config_version"],
                "change_frame_indices": bundle["changes"]["change_frame_indices"],
                "change_clusters": bundle["changes"]["change_clusters"],
                "thresholds": bundle["changes"]["thresholds"],
                "edge_truncation_check": bundle["edge_check"],
            },
        )
        write_csv(out_dir / "segments.csv", [_segment_csv_row(s) for s in segments], SEGMENT_CSV_FIELDS)
        dump_json(
            out_dir / "segments.json",
            {
                "batch_id": batch.batch_id,
                "analysis_config_version": ana_cfg["config_version"],
                "refs_version": refs_doc.get("ref_version"),
                "generated_at_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                "segment_count": len(segments),
                "segments": segments,
            },
        )
        for seg in segments:
            dump_json(out_dir / "segments" / f"{seg['segment_id']}.json", seg)

        write_review_csv(out_dir / "review_list.csv", bundle["review_rows"])
        markdown = render_review_markdown(bundle["review_rows"], batch.batch_id, ana_cfg["config_version"])
        (out_dir / "review_list.md").write_text(markdown, encoding="utf-8")

        manifest = {
            "batch_id": batch.batch_id,
            "created_at_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "python": sys.version.split()[0],
            "platform": platform.platform(),
            "numpy": np.__version__,
            "analysis_config_version": ana_cfg["config_version"],
            "analysis_config_sha256": sha256_file(ana_config_path),
            "refs_version": refs_doc.get("ref_version"),
            "refs_sha256": sha256_file(refs_path),
            "input": {
                "batch_dir": str(Path(batch_dir)),
                "spectrum_sha256": sha256_file(Path(batch_dir) / "spectrum.npz"),
            },
            "counts": {
                "n_frames": batch.n_frames,
                "n_freq": batch.n_freq,
                "segments": len(segments),
                "change_frames": len(bundle["changes"]["change_frame_indices"]),
                "astro": sum(1 for s in segments if s["classification"]["label"] == "astro"),
                "rfi": sum(1 for s in segments if s["classification"]["label"] == "rfi"),
                "contradictions": sum(1 for s in segments if s["classification"]["has_contradiction"]),
                "history_confirmed": sum(1 for s in segments if s["classification"].get("from_history")),
            },
            "outputs": [
                "baseline.npz",
                "baseline_frame_summary.csv",
                "change_frames.json",
                "segments.csv",
                "segments.json",
                "segments/<segment_id>.json",
                "review_list.csv",
                "review_list.md",
                "run_manifest.json",
            ],
            "catalog_dir": str(cat_dir) if cat_dir else None,
        }
        dump_json(out_dir / "run_manifest.json", manifest)
        print(f"[analyze] {batch.batch_id}: {len(segments)} 个片段 -> {out_dir}")

    bundle["out_dir"] = str(out_dir) if out_dir else None
    return bundle
