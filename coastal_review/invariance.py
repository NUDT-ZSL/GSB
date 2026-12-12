"""Order/chunk invariance variants and deterministic output comparison."""

from __future__ import annotations

import json
import shutil
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

from .pipeline import run_pipeline


CSV_SUFFIXES = {".csv", ".tsv", ".txt"}


def _read_text_table(path: Path) -> pd.DataFrame:
    sep = "\t" if path.suffix.lower() == ".tsv" else ","
    return pd.read_csv(path, sep=sep, dtype=str, keep_default_na=False, encoding="utf-8-sig")


def _write_text_table(frame: pd.DataFrame, path: Path, source: Path) -> None:
    sep = "\t" if source.suffix.lower() == ".tsv" else ","
    frame.to_csv(path, index=False, sep=sep, encoding="utf-8-sig", lineterminator="\n")


def _copy_non_table_or_csv(source_dir: Path, target_dir: Path) -> None:
    target_dir.mkdir(parents=True, exist_ok=True)
    for path in source_dir.rglob("*"):
        if not path.is_file():
            continue
        relative = path.relative_to(source_dir)
        if path.suffix.lower() in CSV_SUFFIXES:
            continue
        destination = target_dir / relative
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(path, destination)


def make_column_permuted_input(input_dir: str | Path, output_dir: str | Path, seed: int = 20261212) -> Path:
    source = Path(input_dir)
    target = Path(output_dir)
    if target.exists():
        shutil.rmtree(target)
    _copy_non_table_or_csv(source, target)
    rng = np.random.default_rng(seed + 1)
    for path in sorted(source.rglob("*")):
        if not path.is_file() or path.suffix.lower() not in CSV_SUFFIXES:
            continue
        frame = _read_text_table(path)
        columns = list(frame.columns)
        rng.shuffle(columns)
        destination = target / path.relative_to(source)
        destination.parent.mkdir(parents=True, exist_ok=True)
        _write_text_table(frame[columns], destination, path)
    return target


def make_shuffled_input(input_dir: str | Path, output_dir: str | Path, seed: int = 20261212) -> Path:
    source = Path(input_dir)
    target = Path(output_dir)
    if target.exists():
        shutil.rmtree(target)
    _copy_non_table_or_csv(source, target)
    for index, path in enumerate(sorted(source.rglob("*"))):
        if not path.is_file() or path.suffix.lower() not in CSV_SUFFIXES:
            continue
        frame = _read_text_table(path)
        shuffled = frame.sample(frac=1.0, random_state=seed + 2 + index, replace=False).reset_index(drop=True)
        destination = target / path.relative_to(source)
        destination.parent.mkdir(parents=True, exist_ok=True)
        _write_text_table(shuffled, destination, path)
    return target


def make_chunked_input(input_dir: str | Path, output_dir: str | Path, chunks: int, seed: int = 20261212) -> Path:
    source = Path(input_dir)
    target = Path(output_dir)
    if target.exists():
        shutil.rmtree(target)
    _copy_non_table_or_csv(source, target)
    chunk_root = target / "chunks"
    chunk_root.mkdir(parents=True, exist_ok=True)
    for path in sorted(source.rglob("*")):
        if not path.is_file() or path.suffix.lower() not in CSV_SUFFIXES:
            continue
        frame = _read_text_table(path)
        is_observation_like = any(token in path.name.lower() for token in (
            "observation", "profile", "image", "metric", "tide", "wave", "观测", "剖面", "影像", "指标"
        ))
        if len(frame) < chunks * 2 or not is_observation_like:
            destination = target / path.relative_to(source)
            destination.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(path, destination)
            continue
        boundaries = np.array_split(np.arange(len(frame)), chunks)
        for chunk_index, indices in enumerate(boundaries):
            if len(indices) == 0:
                continue
            chunk_frame = frame.iloc[indices].reset_index(drop=True)
            destination = chunk_root / f"{path.stem}__chunk-{chunk_index + 1:03d}-of-{chunks}{path.suffix}"
            _write_text_table(chunk_frame, destination, path)
    return target


def _read_key_outputs(output_dir: str | Path) -> tuple[pd.DataFrame, pd.DataFrame]:
    output = Path(output_dir)
    predictions = pd.read_csv(output / "segment_predictions.csv")
    disagreements = pd.read_csv(output / "disagreement_list.csv")
    predictions = predictions.sort_values("segment_id", kind="stable").reset_index(drop=True)
    if "review_rank" in disagreements.columns:
        disagreements = disagreements.sort_values("review_rank", kind="stable").reset_index(drop=True)
    else:
        disagreements = disagreements.sort_values(["urgency_score", "segment_id"], ascending=[False, True], kind="stable").reset_index(drop=True)
    return predictions, disagreements


def compare_runs(baseline_dir: str | Path, variant_dir: str | Path) -> dict[str, Any]:
    base_pred, base_dis = _read_key_outputs(baseline_dir)
    variant_pred, variant_dis = _read_key_outputs(variant_dir)
    merged = base_pred.merge(variant_pred, on="segment_id", suffixes=("_base", "_variant"), how="inner", validate="one_to_one")
    fusion_columns = [column for column in base_pred.columns if column.startswith("fusion_prob_")]
    max_prob_diff = 0.0
    for column in fusion_columns:
        left = pd.to_numeric(merged[f"{column}_base"], errors="coerce").to_numpy(dtype=float)
        right = pd.to_numeric(merged[f"{column}_variant"], errors="coerce").to_numpy(dtype=float)
        max_prob_diff = max(max_prob_diff, float(np.nanmax(np.abs(left - right))) if len(left) else 0.0)
    decision_changes = int((merged["fusion_code_base"].astype(str) != merged["fusion_code_variant"].astype(str)).sum())
    base_order = [str(sid) for sid in base_dis["segment_id"]]
    variant_order = [str(sid) for sid in variant_dis["segment_id"]]
    disagreement_set_equal = set(base_order) == set(variant_order)
    order_exact = base_order == variant_order
    rank_movement = 0
    base_rank = {sid: index for index, sid in enumerate(base_order)}
    variant_rank = {sid: index for index, sid in enumerate(variant_order)}
    common = set(base_rank) & set(variant_rank)
    if common:
        rank_movement = int(max(abs(base_rank[sid] - variant_rank[sid]) for sid in common))
    model_prob_max_diff = 0.0
    for name in ("hgb", "logreg", "rf"):
        columns = [c for c in base_pred.columns if c.startswith(f"model_prob_{name}_")]
        for column in columns:
            left = pd.to_numeric(merged[f"{column}_base"], errors="coerce").to_numpy(dtype=float)
            right = pd.to_numeric(merged[f"{column}_variant"], errors="coerce").to_numpy(dtype=float)
            model_prob_max_diff = max(model_prob_max_diff, float(np.nanmax(np.abs(left - right))) if len(left) else 0.0)
    return {
        "segments_compared": int(len(merged)),
        "fusion_probability_max_abs_diff": max_prob_diff,
        "model_probability_max_abs_diff": model_prob_max_diff,
        "decision_changes": decision_changes,
        "disagreement_set_equal": bool(disagreement_set_equal),
        "disagreement_order_exact": bool(order_exact),
        "max_rank_position_movement": rank_movement,
        "passed": bool(
            decision_changes == 0
            and disagreement_set_equal
            and order_exact
            and max_prob_diff <= 1e-10
            and model_prob_max_diff <= 1e-10
        ),
    }


def run_invariance_check(
    input_dir: str | Path,
    workdir: str | Path,
    baseline_output: str | Path | None = None,
    seed: int = 20261212,
) -> dict[str, Any]:
    work = Path(workdir)
    variant_root = work / "variants"
    run_root = work / "variant-runs"
    variant_root.mkdir(parents=True, exist_ok=True)
    run_root.mkdir(parents=True, exist_ok=True)
    baseline = Path(baseline_output) if baseline_output else work / "baseline-run"
    variants = {
        "column_order": make_column_permuted_input(input_dir, variant_root / "column-order", seed),
        "quarter_row_shuffle": make_shuffled_input(input_dir, variant_root / "row-shuffle", seed),
        "chunks_2": make_chunked_input(input_dir, variant_root / "chunks-2", 2, seed),
        "chunks_3": make_chunked_input(input_dir, variant_root / "chunks-3", 3, seed),
        "chunks_7": make_chunked_input(input_dir, variant_root / "chunks-7", 7, seed),
    }
    results: dict[str, Any] = {}
    for name, variant_input in variants.items():
        output_dir = run_root / name
        run_result = run_pipeline(variant_input, output_dir, seed=seed, write_db=False)
        comparison = compare_runs(baseline, output_dir)
        comparison["elapsed_seconds"] = run_result["resource"]["elapsed_seconds"]
        comparison["peak_rss_mib_self"] = run_result["resource"]["peak_rss_mib_self"]
        results[name] = comparison
    summary = {
        "all_passed": all(item["passed"] for item in results.values()),
        "variants": results,
    }
    (work / "invariance_report.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    return summary
