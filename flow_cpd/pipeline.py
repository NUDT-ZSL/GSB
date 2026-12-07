"""End-to-end orchestration: generate/ingest -> decompose -> detect ->
classify -> caliber cross-reference -> sensitivity -> persist.
"""

from __future__ import annotations

import csv
import json
import os
import numpy as np

from .caliber import annotate, caliber_event_months, review_list
from .bursts import detect_bursts
from .classification import classify
from .config import get_config
from .decomposition import decompose
from .detection import detect_segments
from .generator import SampleGenerator
from .ingestion import normalize, load_caliber
from .persistence import connect, save_batch, read_back
from .sensitivity import compare as sensitivity_compare


def write_csv(path: str, rows: list[dict], fieldnames: list[str]) -> None:
    with open(path, "w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(rows)


def read_csv(path: str) -> list[dict]:
    with open(path, newline="", encoding="utf-8") as handle:
        return list(csv.DictReader(handle))


def to_native(obj):
    if isinstance(obj, dict):
        return {key: to_native(value) for key, value in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [to_native(value) for value in obj]
    if isinstance(obj, np.generic):
        return obj.item()
    if isinstance(obj, np.ndarray):
        return obj.tolist()
    return obj


def run_pipeline(seed: int = 20240607,
                 config_name: str = "balanced",
                 db_path: str = "artifacts/flow_cpd.sqlite",
                 batch_id: str | None = None,
                 out_dir: str = "artifacts",
                 write_files: bool = True) -> dict:
    config = get_config(config_name)
    sample = SampleGenerator(seed).generate()
    batch_id = batch_id or f"seed{seed}-{config_name}"
    holiday = set(sample["holiday_months"])

    caliber_table = load_caliber(sample["caliber"])
    report = normalize(sample["observations"], caliber_table,
                       sample["start_month"], sample["end_month"])

    per_series = {}
    decompositions = {}
    for key, norm in sorted(report.series.items()):
        deco = decompose(norm.months, norm.values, norm.imputed, config)
        segments = detect_segments(deco.robust_z, norm.months, config)
        segments = classify(segments, deco.robust_z, deco.baseline,
                            deco.values, deco.scale, config,
                            holiday, norm.months)
        events = caliber_event_months(caliber_table, norm.station)
        if norm.direction != "inflow":
            events = []
        segments = annotate(segments, events, config)
        bursts = detect_bursts(deco.robust_z, norm.months, segments,
                               config, holiday)
        per_series[key] = {
            "segments": [s.to_dict() for s in segments],
            "bursts": bursts,
            "review": review_list(segments),
            "residuals": _residual_rows(norm, deco),
            "missing": {
                "missing_count": norm.missing_count,
                "imputed_months": norm.imputed_months,
            },
        }
        decompositions[key] = deco

    sensitivity = {}
    for key, norm in sorted(report.series.items()):
        sensitivity[key] = sensitivity_compare(norm, holiday)

    ranking = sorted(
        ((f"{key[0]}|{key[1]}", comp["stability"]["count_spread"])
         for key, comp in sensitivity.items()),
        key=lambda item: item[1], reverse=True)
    max_spread = ranking[0][1] if ranking else 0
    sensitivity_summary = {
        "most_sensitive_series": [name for name, spread in ranking
                                   if spread == max_spread],
        "spread_ranking": [{"series": name, "count_spread": spread}
                           for name, spread in ranking],
        "instability_note": (
            "count_spread is the difference between the largest and smallest "
            "segment counts across high/balanced/low presets; a larger value "
            "means the series is more sensitive to the change-point penalty."
        ),
        "recommended_preset": "low" if max_spread >= 3 else "balanced",
    }

    result = to_native({
        "batch_id": batch_id,
        "seed": seed,
        "config": config.to_dict(),
        "duplicates": report.duplicates,
        "missing_stats": report.missing_stats,
        "per_series": {f"{k[0]}|{k[1]}": v for k, v in per_series.items()},
        "sensitivity": {
            f"{k[0]}|{k[1]}": _slim_sensitivity(v)
            for k, v in sensitivity.items()},
        "sensitivity_summary": sensitivity_summary,
        "truth_segments": sample["truth_segments"],
        "truth_bursts": sample["truth_bursts"],
    })

    if write_files:
        os.makedirs(out_dir, exist_ok=True)
        conn = connect(db_path)
        try:
            save_batch(conn, batch_id, sample, config, report,
                       per_series, sensitivity)
        finally:
            conn.close()
        with open(os.path.join(out_dir, f"{batch_id}_result.json"),
                  "w", encoding="utf-8") as handle:
            json.dump(to_native(result), handle, ensure_ascii=False, indent=2)
        _write_inputs(out_dir, sample)
    return result


def read_batch(db_path: str, batch_id: str,
               current_caliber: list[dict] | None = None,
               station: str | None = None) -> dict:
    conn = connect(db_path)
    try:
        return read_back(conn, batch_id, current_caliber, station)
    finally:
        conn.close()


def _residual_rows(norm, deco) -> list[dict]:
    rows = []
    for i, month in enumerate(norm.months):
        rows.append({
            "month": month,
            "value": round(float(deco.values[i]), 3),
            "baseline": round(float(deco.baseline[i]), 3),
            "seasonal": round(float(deco.seasonal[i]), 3),
            "residual": round(float(deco.residual[i]), 3),
            "robust_z": round(float(deco.robust_z[i]), 4),
            "imputed": int(bool(norm.imputed[i])),
            "caliber_version": norm.caliber_versions[i],
        })
    return rows


def _slim_sensitivity(comp: dict) -> dict:
    return {
        "segment_counts": comp["segment_counts"],
        "recommended": comp["recommended"],
        "stability": comp["stability"],
        "boundaries": {
            name: payload["boundary_months"]
            for name, payload in comp["presets"].items()},
        "categories": {
            name: payload["categories"]
            for name, payload in comp["presets"].items()},
    }


def _write_inputs(out_dir: str, sample: dict) -> None:
    write_csv(os.path.join(out_dir, "observations.csv"),
              sample["observations"],
              ["station", "direction", "month", "value", "load_order"])
    write_csv(os.path.join(out_dir, "caliber_versions.csv"),
              sample["caliber"],
              ["station", "effective_month", "version", "inflow_shift"])
