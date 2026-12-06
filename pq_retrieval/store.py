"""Batch persistence, reload, and cross-batch code/group change comparison."""

from __future__ import annotations

import hashlib
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np

from .attribution import attribute_queries  # noqa: F401  (kept for API symmetry)
from .config import Config
from .errors import BatchNotFoundError
from .generator import SampleData, load_sample
from .index import InvertedIndex
from .io_utils import (
    read_json,
    save_npz,
    stable_hash_json,
    write_csv,
    write_json,
    write_jsonl,
)
from .paths import DEFAULT_OUTPUT_ROOT
from .quantization import QuantizationResult, QueryQuantization
from .search import QueryCandidateResult


@dataclass(slots=True)
class LoadedBatch:
    config: Config
    batch_dir: Path
    sample: SampleData
    quantization: QuantizationResult
    query_quantization: QueryQuantization
    index: InvertedIndex
    evaluation: dict[str, Any]
    attribution: dict[str, Any]
    approx_results: list[dict[str, Any]]
    exact_neighbors: list[list[dict[str, Any]]]


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _candidate_csv_rows(approx_results: list[dict[str, Any]]) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for result in approx_results:
        for candidate in result["all_reranked_candidates"]:
            rows.append(
                {
                    "query_index": candidate["query_index"],
                    "query_id": candidate["query_id"],
                    "item_index": candidate["item_index"],
                    "item_id": candidate["item_id"],
                    "bucket_id": candidate["bucket_id"],
                    "bucket_key": ";".join(str(code) for code in candidate["bucket_key"]),
                    "approx_distance_squared": candidate["approx_distance_squared"],
                    "approx_distance_l2": candidate["approx_distance_l2"],
                    "exact_distance_squared": candidate["distance_squared"],
                    "exact_distance_l2": candidate["distance_l2"],
                    "exact_rank_within_pool": candidate["exact_rank_within_pool"],
                    "approx_rank_within_pool": candidate["approx_rank_within_pool"],
                    "code_mismatch_count": candidate["code_mismatch_count"],
                    "probe_changed_segments": ";".join(
                        str(value) for value in candidate["probe_changed_segments"]
                    ),
                    "probe_code_ranks": ";".join(
                        str(value) for value in candidate["probe_code_ranks"]
                    ),
                }
            )
    return rows


def _metric_csv_rows(evaluation: dict[str, Any]) -> list[dict[str, Any]]:
    fields = [
        "query_index",
        "query_id",
        "requested_top_k",
        "approx_returned_count",
        "candidate_pool_size",
        "matched_exact_topk_count",
        "recall_at_k",
        "hit",
        "top1_exact_match",
        "distance_relative_error",
        "max_distance_relative_error",
        "returned_pq_distance_relative_error",
        "rank_aligned_exact_distance_gap",
        "recall_pass",
        "distance_error_pass",
        "over_tolerance",
        "failure_reasons",
    ]
    rows = []
    for query in evaluation["queries"]:
        row = {key: query.get(key, "") for key in fields}
        row["failure_reasons"] = ";".join(query.get("failure_reasons", []))
        rows.append(row)
    return rows


def _segment_attribution_csv_rows(attribution: dict[str, Any]) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for query in attribution.get("queries", []):
        for segment in query.get("segment_attribution", []):
            rows.append(
                {
                    "query_id": query["query_id"],
                    "cause_tags": ";".join(query.get("cause_tags", [])),
                    "segment_index": segment["segment_index"],
                    "dimension_start": segment["dimension_start"],
                    "dimension_end": segment["dimension_end"],
                    "query_nearest_code": segment["query_nearest_code"],
                    "affected_vector_count": segment["affected_vector_count"],
                    "missing_vector_count": segment["missing_vector_count"],
                    "rank_inversion_vector_count": segment["rank_inversion_vector_count"],
                    "code_mismatch_count": segment["code_mismatch_count"],
                    "target_code_outside_probe_scope_count": segment[
                        "target_code_outside_probe_scope_count"
                    ],
                    "quant_error_mean_sq": segment["quantization_error_sq_distribution"]["mean"],
                    "quant_error_p90_sq": segment["quantization_error_sq_distribution"]["p90"],
                    "quant_error_p95_sq": segment["quantization_error_sq_distribution"]["p95"],
                    "quant_error_max_sq": segment["quantization_error_sq_distribution"]["max"],
                    "segment_delta_abs_mean_sq": segment["segment_distance_delta_sq_distribution"]["mean"],
                    "segment_delta_abs_p95_sq": segment["segment_distance_delta_sq_distribution"]["p95"],
                    "responsible_score": segment["responsible_score"],
                    "segment_cause_tags": ";".join(segment["segment_cause_tags"]),
                    "affected_item_ids": ";".join(segment["affected_item_ids"]),
                    "quant_error_distribution_json": json_dumps(
                        segment["quantization_error_sq_distribution"]
                    ),
                    "responsible_vectors_json": json_dumps(segment["responsible_vectors"]),
                }
            )
    return rows


def json_dumps(value: Any) -> str:
    import json

    return json.dumps(value, ensure_ascii=False, sort_keys=True, default=str)


def update_batch_index(output_root: Path, batch_dir: Path, config: Config) -> Path:
    index_path = output_root / "batch_index.json"
    if index_path.exists():
        index = read_json(index_path)
    else:
        index = {"schema_version": 1, "batches": []}
    entry = {
        "batch_id": config.batch_id,
        "path": str(batch_dir),
        "config_sha256": stable_hash_json(config.to_dict()),
        "dimension": config.dimension,
        "library_size": config.library_size,
        "query_count": config.query_count,
        "segments": config.segments,
        "codebook_size": config.codebook_size,
        "probe_segments": config.probe_segments,
        "probe_codewords_per_segment": config.probe_codewords_per_segment,
        "recall_threshold": config.recall_threshold,
        "relative_error_threshold": config.relative_error_threshold,
    }
    batches = [item for item in index.get("batches", []) if item.get("batch_id") != config.batch_id]
    batches.append(entry)
    batches.sort(key=lambda item: item["batch_id"])
    index["batches"] = batches
    write_json(index_path, index)
    return index_path


def save_batch_bundle(
    *,
    config: Config,
    sample: SampleData,
    quantization: QuantizationResult,
    query_quantization: QueryQuantization,
    index: InvertedIndex,
    candidate_results: list[QueryCandidateResult],
    approx_results: list[dict[str, Any]],
    exact_neighbors: list[list[dict[str, Any]]],
    exact_distance_matrix: np.ndarray,
    evaluation: dict[str, Any],
    attribution: dict[str, Any],
) -> Path:
    batch_dir = config.batch_dir
    batch_dir.mkdir(parents=True, exist_ok=True)
    config.to_json(batch_dir / "config.json")
    write_json(batch_dir / "sample_manifest.json", sample.manifest())
    sample.save(batch_dir / "sample.npz")

    codebook_report = {
        "schema_version": 1,
        "distance_metric": "squared_l2",
        "segments": config.segments,
        "codebook_size": config.codebook_size,
        "segment_width": config.segment_width,
        "codebook_seed": config.codebook_seed,
        "codebooks": quantization.codebooks.tolist(),
        "segments_metadata": [segment.to_dict() for segment in quantization.segment_codebooks],
    }
    write_json(batch_dir / "codebooks.json", codebook_report)
    save_npz(
        batch_dir / "codebooks.npz",
        codebooks=quantization.codebooks,
        codes=quantization.codes,
        reconstructed=quantization.reconstructed,
        segment_errors_sq=quantization.segment_errors_sq,
        reconstruction_errors_sq=quantization.reconstruction_errors_sq,
    )
    save_npz(
        batch_dir / "kernel_state.npz",
        codebooks=quantization.codebooks,
        codes=quantization.codes,
        reconstructed=quantization.reconstructed,
        segment_errors_sq=quantization.segment_errors_sq,
        reconstruction_errors_sq=quantization.reconstruction_errors_sq,
        query_codes=query_quantization.codes,
        query_distance_tables_sq=query_quantization.distance_tables_sq,
        query_reconstructed=query_quantization.reconstructed,
        query_segment_errors_sq=query_quantization.segment_errors_sq,
        exact_distance_matrix=exact_distance_matrix,
        library_ids=np.asarray(sample.library_ids),
        query_ids=np.asarray(sample.query_ids),
        library_item_numbers=sample.library_item_numbers,
        query_item_numbers=sample.query_item_numbers,
    )

    vector_fields = (
        ["item_index", "item_id"]
        + [f"code_m{segment:02d}" for segment in range(config.segments)]
        + [f"segment_error_sq_m{segment:02d}" for segment in range(config.segments)]
        + ["reconstruction_error_sq", "reconstruction_error_l2"]
    )
    write_csv(
        batch_dir / "vector_codes.csv",
        quantization.vector_code_rows(sample.library_ids),
        vector_fields,
    )
    reconstructed_fields = ["item_index", "item_id"] + [
        f"recon_dim_{dimension:03d}" for dimension in range(config.dimension)
    ]
    reconstructed_rows: list[dict[str, Any]] = []
    for item_index, item_id in enumerate(sample.library_ids):
        row: dict[str, Any] = {"item_index": item_index, "item_id": item_id}
        for dimension in range(config.dimension):
            row[f"recon_dim_{dimension:03d}"] = float(
                quantization.reconstructed[item_index, dimension]
            )
        reconstructed_rows.append(row)
    write_csv(
        batch_dir / "reconstructed_vectors.csv",
        reconstructed_rows,
        reconstructed_fields,
    )

    query_code_fields = (
        ["query_index", "query_id"]
        + [f"code_m{segment:02d}" for segment in range(config.segments)]
        + [f"segment_error_sq_m{segment:02d}" for segment in range(config.segments)]
        + ["reconstruction_error_sq", "reconstruction_error_l2"]
    )
    query_code_rows: list[dict[str, Any]] = []
    for query_index, query_id in enumerate(sample.query_ids):
        row = {"query_index": query_index, "query_id": query_id}
        for segment in range(config.segments):
            row[f"code_m{segment:02d}"] = int(query_quantization.codes[query_index, segment])
            row[f"segment_error_sq_m{segment:02d}"] = float(
                query_quantization.segment_errors_sq[query_index, segment]
            )
        total_error_sq = float(query_quantization.segment_errors_sq[query_index].sum())
        row["reconstruction_error_sq"] = total_error_sq
        row["reconstruction_error_l2"] = float(np.sqrt(max(total_error_sq, 0.0)))
        query_code_rows.append(row)
    write_csv(batch_dir / "query_quantization.csv", query_code_rows, query_code_fields)

    query_reconstructed_fields = ["query_index", "query_id"] + [
        f"recon_dim_{dimension:03d}" for dimension in range(config.dimension)
    ]
    query_reconstructed_rows: list[dict[str, Any]] = []
    for query_index, query_id in enumerate(sample.query_ids):
        row = {"query_index": query_index, "query_id": query_id}
        for dimension in range(config.dimension):
            row[f"recon_dim_{dimension:03d}"] = float(
                query_quantization.reconstructed[query_index, dimension]
            )
        query_reconstructed_rows.append(row)
    write_csv(
        batch_dir / "query_reconstructed_vectors.csv",
        query_reconstructed_rows,
        query_reconstructed_fields,
    )
    codebook_fields = (
        ["segment_index", "code_index", "dimension_start", "dimension_end", "iterations", "converged"]
        + [f"dim_{dimension:03d}" for dimension in range(config.dimension)]
    )
    write_csv(batch_dir / "codebooks.csv", quantization.codebook_rows(), codebook_fields)

    bucket_report = {
        "schema_version": 1,
        "statistics": index.statistics(),
        "conflict_audit": index.combo_conflict_audit(),
        "buckets": index.bucket_list(),
    }
    write_json(batch_dir / "buckets.json", bucket_report)
    write_json(batch_dir / "bucket_statistics.json", index.statistics())
    write_json(batch_dir / "code_combo_conflicts.json", index.combo_conflict_audit())
    write_csv(
        batch_dir / "bucket_counts.csv",
        [
            {
                "bucket_id": record.bucket_id,
                "bucket_key": ";".join(str(code) for code in record.bucket_key),
                "packed_key": record.packed_key,
                "vector_count": record.vector_count,
                "item_ids": ";".join(record.item_ids),
            }
            for record in index.records
        ],
        ["bucket_id", "bucket_key", "packed_key", "vector_count", "item_ids"],
    )

    candidate_rows = _candidate_csv_rows(approx_results)
    write_csv(
        batch_dir / "query_candidates.csv",
        candidate_rows,
        [
            "query_index",
            "query_id",
            "item_index",
            "item_id",
            "bucket_id",
            "bucket_key",
            "approx_distance_squared",
            "approx_distance_l2",
            "exact_distance_squared",
            "exact_distance_l2",
            "exact_rank_within_pool",
            "approx_rank_within_pool",
            "code_mismatch_count",
            "probe_changed_segments",
            "probe_code_ranks",
        ],
    )
    neighbor_fields = [
        "query_index",
        "query_id",
        "rank",
        "truncation_position",
        "item_index",
        "item_id",
        "distance_squared",
        "distance_l2",
        "approx_distance_squared",
        "approx_distance_l2",
        "bucket_id",
        "bucket_key",
        "exact_rank_within_pool",
        "approx_rank_within_pool",
        "code_mismatch_count",
    ]
    neighbor_rows: list[dict[str, Any]] = []
    continuation_rows: list[dict[str, Any]] = []
    for result in approx_results:
        for neighbor in result.get("neighbors", []):
            neighbor_rows.append({key: neighbor.get(key, "") for key in neighbor_fields})
        for continued in result.get("continuation_candidates", []):
            continuation_rows.append({key: continued.get(key, "") for key in neighbor_fields})
    write_csv(batch_dir / "query_neighbors.csv", neighbor_rows, neighbor_fields)
    write_csv(batch_dir / "continuation_candidates.csv", continuation_rows, neighbor_fields)
    write_jsonl(
        batch_dir / "candidates.jsonl",
        (candidate for result in approx_results for candidate in result["all_reranked_candidates"]),
    )

    serialized_approx = [
        {key: value for key, value in result.items() if key != "all_reranked_candidates"}
        for result in approx_results
    ]
    write_json(
        batch_dir / "approx_results.json",
        {"schema_version": 1, "results": serialized_approx},
    )
    write_json(
        batch_dir / "exact_baseline.json",
        {
            "schema_version": 1,
            "top_k": config.top_k,
            "queries": [
                {"query_index": query_index, "query_id": sample.query_ids[query_index], "neighbors": neighbors}
                for query_index, neighbors in enumerate(exact_neighbors)
            ],
        },
    )
    write_json(batch_dir / "evaluation.json", evaluation)
    write_csv(batch_dir / "query_metrics.csv", _metric_csv_rows(evaluation), list(_metric_csv_rows(evaluation)[0].keys()))
    write_json(batch_dir / "attribution.json", attribution)
    write_csv(
        batch_dir / "segment_attribution.csv",
        _segment_attribution_csv_rows(attribution),
        [
            "query_id",
            "cause_tags",
            "segment_index",
            "dimension_start",
            "dimension_end",
            "query_nearest_code",
            "affected_vector_count",
            "missing_vector_count",
            "rank_inversion_vector_count",
            "code_mismatch_count",
            "target_code_outside_probe_scope_count",
            "quant_error_mean_sq",
            "quant_error_p90_sq",
            "quant_error_p95_sq",
            "quant_error_max_sq",
            "segment_delta_abs_mean_sq",
            "segment_delta_abs_p95_sq",
            "responsible_score",
            "segment_cause_tags",
            "affected_item_ids",
            "quant_error_distribution_json",
            "responsible_vectors_json",
        ],
    )
    adjustment_records = [
        *attribution.get("expansion_adjustment_records", []),
        *attribution.get("segment_adjustment_records", []),
    ]
    if adjustment_records:
        adjustment_fields = sorted({key for record in adjustment_records for key in record})
        write_csv(batch_dir / "adjustment_records.csv", adjustment_records, adjustment_fields)
    write_json(batch_dir / "adjustment_records.json", adjustment_records)

    update_batch_index(Path(config.output_root), batch_dir, config)

    artifact_names = [
        "config.json",
        "sample_manifest.json",
        "sample.npz",
        "codebooks.json",
        "codebooks.npz",
        "kernel_state.npz",
        "vector_codes.csv",
        "reconstructed_vectors.csv",
        "query_quantization.csv",
        "query_reconstructed_vectors.csv",
        "codebooks.csv",
        "buckets.json",
        "bucket_statistics.json",
        "code_combo_conflicts.json",
        "bucket_counts.csv",
        "query_candidates.csv",
        "query_neighbors.csv",
        "continuation_candidates.csv",
        "candidates.jsonl",
        "approx_results.json",
        "exact_baseline.json",
        "evaluation.json",
        "query_metrics.csv",
        "attribution.json",
        "segment_attribution.csv",
        "adjustment_records.csv",
        "adjustment_records.json",
        "query_neighbors.csv",
        "continuation_candidates.csv",
        "batch_index.json",
    ]
    files = {}
    for name in artifact_names:
        path = batch_dir / name
        if path.exists():
            files[name] = {"sha256": sha256_file(path), "bytes": path.stat().st_size}
    # batch_index.json lives under output root, not batch dir.
    index_path = Path(config.output_root) / "batch_index.json"
    if index_path.exists():
        files["../batch_index.json"] = {"sha256": sha256_file(index_path), "bytes": index_path.stat().st_size}

    write_json(
        batch_dir / "batch_manifest.json",
        {
            "schema_version": 1,
            "batch_id": config.batch_id,
            "software": "pq_retrieval",
            "version": "1.0.0",
            "deterministic_seeds": {
                "master_seed": config.master_seed,
                "sample_seed": config.sample_seed,
                "codebook_seed": config.codebook_seed,
            },
            "artifacts": files,
        },
    )
    return batch_dir


def resolve_batch_dir(batch_ref: str | Path, output_root: str | Path = DEFAULT_OUTPUT_ROOT) -> Path:
    path = Path(batch_ref)
    if not path.is_absolute():
        if (Path.cwd() / path).exists():
            return (Path.cwd() / path).resolve()
        candidate = Path(output_root) / path
        if candidate.exists():
            return candidate.resolve()
        candidate = DEFAULT_OUTPUT_ROOT / path
        if candidate.exists():
            return candidate.resolve()
    if path.exists():
        return path.resolve()
    raise BatchNotFoundError(
        f"找不到取件批次目录: {batch_ref}",
        {"batch_ref": str(batch_ref), "output_root": str(output_root)},
    )


def load_batch(batch_ref: str | Path, output_root: str | Path = DEFAULT_OUTPUT_ROOT) -> LoadedBatch:
    batch_dir = resolve_batch_dir(batch_ref, output_root)
    config = Config.from_json(batch_dir / "config.json")
    sample = load_sample(batch_dir / "sample.npz")
    state = np.load(batch_dir / "kernel_state.npz", allow_pickle=False)
    quantization = QuantizationResult(
        config=config,
        codebooks=state["codebooks"],
        codes=state["codes"],
        reconstructed=state["reconstructed"],
        segment_errors_sq=state["segment_errors_sq"],
        reconstruction_errors_sq=state["reconstruction_errors_sq"],
        segment_codebooks=[],
    )
    query_quantization = QueryQuantization(
        codes=state["query_codes"],
        distance_tables_sq=state["query_distance_tables_sq"],
        reconstructed=state["query_reconstructed"],
        segment_errors_sq=state["query_segment_errors_sq"],
    )
    bucket_report = read_json(batch_dir / "buckets.json")
    index = InvertedIndex.from_bucket_records(
        bucket_report["buckets"],
        segments=config.segments,
        codebook_size=config.codebook_size,
    )
    evaluation = read_json(batch_dir / "evaluation.json")
    attribution = read_json(batch_dir / "attribution.json")
    approx_payload = read_json(batch_dir / "approx_results.json")
    approx_results = approx_payload["results"]
    for result in approx_results:
        result.setdefault(
            "all_reranked_candidates",
            result.get("neighbors", []) + result.get("continuation_candidates", []),
        )
    exact_payload = read_json(batch_dir / "exact_baseline.json")
    exact_neighbors = [query["neighbors"] for query in exact_payload["queries"]]
    return LoadedBatch(
        config=config,
        batch_dir=batch_dir,
        sample=sample,
        quantization=quantization,
        query_quantization=query_quantization,
        index=index,
        evaluation=evaluation,
        attribution=attribution,
        approx_results=approx_results,
        exact_neighbors=exact_neighbors,
    )


def compare_batches(
    old_ref: str | Path,
    new_ref: str | Path,
    *,
    output_root: str | Path = DEFAULT_OUTPUT_ROOT,
    output_path: str | Path | None = None,
) -> dict[str, Any]:
    old = load_batch(old_ref, output_root)
    new = load_batch(new_ref, output_root)
    old_codes = {
        item_id: [int(code) for code in row]
        for item_id, row in zip(old.sample.library_ids, old.quantization.codes, strict=True)
    }
    new_codes = {
        item_id: [int(code) for code in row]
        for item_id, row in zip(new.sample.library_ids, new.quantization.codes, strict=True)
    }
    common_ids = sorted(set(old_codes) & set(new_codes))
    changes: list[dict[str, Any]] = []
    segment_change_counts: dict[int, int] = {}
    code_id_changed_items = 0
    combo_changed_items = 0
    feature_identical = (
        old.sample.library_features.shape == new.sample.library_features.shape
        and np.array_equal(old.sample.library_features, new.sample.library_features)
    )
    old_id_to_index = {item_id: index for index, item_id in enumerate(old.sample.library_ids)}
    new_id_to_index = {item_id: index for index, item_id in enumerate(new.sample.library_ids)}

    for item_id in common_ids:
        old_code = old_codes[item_id]
        new_code = new_codes[item_id]
        segment_diffs: list[dict[str, Any]] = []
        for segment_index in range(max(len(old_code), len(new_code))):
            old_value = old_code[segment_index] if segment_index < len(old_code) else None
            new_value = new_code[segment_index] if segment_index < len(new_code) else None
            if old_value != new_value:
                segment_diffs.append(
                    {
                        "segment_index": segment_index,
                        "old_code": old_value,
                        "new_code": new_value,
                        "old_dimension_range": [
                            segment_index * old.config.segment_width,
                            (segment_index + 1) * old.config.segment_width,
                        ]
                        if segment_index < old.config.segments
                        else None,
                        "new_dimension_range": [
                            segment_index * new.config.segment_width,
                            (segment_index + 1) * new.config.segment_width,
                        ]
                        if segment_index < new.config.segments
                        else None,
                    }
                )
                segment_change_counts[segment_index] = segment_change_counts.get(segment_index, 0) + 1

        old_key = tuple(old_code)
        new_key = tuple(new_code)
        old_bucket = old.index.key_to_bucket.get(old_key)
        new_bucket = new.index.key_to_bucket.get(new_key)
        group_changed = old_key != new_key
        if segment_diffs:
            code_id_changed_items += 1
        if group_changed:
            combo_changed_items += 1
        if segment_diffs or group_changed:
            changes.append(
                {
                    "item_id": item_id,
                    "old_sample_group_label": old.sample.group_labels[
                        int(old.sample.group_indices[old_id_to_index[item_id]])
                    ],
                    "new_sample_group_label": new.sample.group_labels[
                        int(new.sample.group_indices[new_id_to_index[item_id]])
                    ],
                    "old_code_combo": old_code,
                    "new_code_combo": new_code,
                    "segment_code_differences": segment_diffs,
                    "old_bucket": {
                        "bucket_id": old_bucket.bucket_id if old_bucket else None,
                        "bucket_key": list(old_key),
                        "vector_count": old_bucket.vector_count if old_bucket else None,
                    },
                    "new_bucket": {
                        "bucket_id": new_bucket.bucket_id if new_bucket else None,
                        "bucket_key": list(new_key),
                        "vector_count": new_bucket.vector_count if new_bucket else None,
                    },
                    "group_changed": bool(group_changed),
                }
            )

    report = {
        "schema_version": 1,
        "comparison_type": "confirmed_codebook_and_bucket_group_change",
        "old_batch": {
            "batch_id": old.config.batch_id,
            "batch_dir": str(old.batch_dir),
            "config": old.config.to_dict(),
            "bucket_statistics": old.index.statistics(),
            "codebook_fingerprint": stable_hash_json(old.quantization.codebooks.tolist()),
        },
        "new_batch": {
            "batch_id": new.config.batch_id,
            "batch_dir": str(new.batch_dir),
            "config": new.config.to_dict(),
            "bucket_statistics": new.index.statistics(),
            "codebook_fingerprint": stable_hash_json(new.quantization.codebooks.tolist()),
        },
        "sample_feature_identical": bool(feature_identical),
        "common_item_count": len(common_ids),
        "code_id_changed_item_count": code_id_changed_items,
        "code_combo_or_bucket_group_changed_count": combo_changed_items,
        "segment_code_change_counts": dict(sorted(segment_change_counts.items())),
        "group_change_records": changes,
        "summary": {
            "old_nonempty_buckets": old.index.statistics()["nonempty_bucket_count"],
            "new_nonempty_buckets": new.index.statistics()["nonempty_bucket_count"],
            "old_empty_bucket_ratio": old.index.statistics()["empty_bucket_ratio"],
            "new_empty_bucket_ratio": new.index.statistics()["empty_bucket_ratio"],
        },
    }
    if output_path is None:
        comparison_dir = Path(DEFAULT_OUTPUT_ROOT) / "batch_comparisons"
        output_path = comparison_dir / f"{old.config.batch_id}__vs__{new.config.batch_id}.json"
    output_path = Path(output_path)
    write_json(output_path, report)
    report["output_path"] = str(output_path)
    return report
