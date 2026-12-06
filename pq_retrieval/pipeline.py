"""End-to-end deterministic retrieval pipeline and acceptance checks."""

from __future__ import annotations

from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any

import numpy as np
import tempfile

from .attribution import attribute_queries
from .config import Config
from .evaluate import evaluate_pipeline
from .generator import generate_sample, load_sample
from .index import InvertedIndex
from .io_utils import stable_hash_json, write_json
from .quantization import encode_queries, quantize_library
from .search import exact_search, rerank_all, retrieve_all_candidates
from .store import load_batch, save_batch_bundle


@dataclass(slots=True)
class PipelineResult:
    config: Config
    sample: Any
    quantization: Any
    query_quantization: Any
    index: InvertedIndex
    candidate_results: list[Any]
    approx_results: list[dict[str, Any]]
    exact_neighbors: list[list[dict[str, Any]]]
    exact_distance_matrix: np.ndarray
    evaluation: dict[str, Any]
    attribution: dict[str, Any]
    batch_dir: Path | None


def run_pipeline(config: Config, *, save: bool = True) -> PipelineResult:
    config.validate()
    if config.sample_path.exists():
        sample = load_sample(config.sample_path)
    else:
        sample = generate_sample(config)
        if save:
            sample.save(config.sample_path)

    quantization = quantize_library(sample.library_features, config)
    query_quantization = encode_queries(sample.query_features, quantization)
    index = InvertedIndex.build(
        quantization.codes,
        sample.library_ids,
        codebook_size=config.codebook_size,
    )
    candidate_results = retrieve_all_candidates(sample, query_quantization, index, config)
    approx_results = rerank_all(sample, candidate_results, config)
    exact_neighbors, exact_distance_matrix = exact_search(sample, config.top_k)
    evaluation = evaluate_pipeline(
        sample,
        quantization,
        query_quantization,
        approx_results,
        exact_neighbors,
        config,
    )
    attribution = attribute_queries(
        sample,
        quantization,
        query_quantization,
        index,
        candidate_results,
        approx_results,
        evaluation,
        config,
    )

    batch_dir: Path | None = None
    if save:
        batch_dir = save_batch_bundle(
            config=config,
            sample=sample,
            quantization=quantization,
            query_quantization=query_quantization,
            index=index,
            candidate_results=candidate_results,
            approx_results=approx_results,
            exact_neighbors=exact_neighbors,
            exact_distance_matrix=exact_distance_matrix,
            evaluation=evaluation,
            attribution=attribution,
        )

    return PipelineResult(
        config=config,
        sample=sample,
        quantization=quantization,
        query_quantization=query_quantization,
        index=index,
        candidate_results=candidate_results,
        approx_results=approx_results,
        exact_neighbors=exact_neighbors,
        exact_distance_matrix=exact_distance_matrix,
        evaluation=evaluation,
        attribution=attribution,
        batch_dir=batch_dir,
    )


def compact_approx_signature(approx_results: list[dict[str, Any]]) -> list[list[tuple[Any, ...]]]:
    return [
        [
            (
                neighbor["item_id"],
                int(neighbor["rank"]),
                float(neighbor["distance_squared"]),
                float(neighbor["approx_distance_squared"]),
            )
            for neighbor in result["neighbors"]
        ]
        for result in approx_results
    ]


def verify_determinism(config: Config) -> dict[str, Any]:
    """Run the same fixed-seed configuration twice and compare core state."""
    first = run_pipeline(config, save=True)
    with tempfile.TemporaryDirectory(prefix="pq_determinism_") as temporary_root:
        temporary_path = Path(temporary_root)
        rerun_config = replace(
            config,
            batch_id=f"{config.batch_id}_determinism_check",
            output_root=str(temporary_path / "outputs"),
            data_root=str(temporary_path / "data"),
        )
        second = run_pipeline(rerun_config, save=True)
        comparisons = {
            "codebooks_array_equal": bool(np.array_equal(first.quantization.codebooks, second.quantization.codebooks)),
            "library_codes_array_equal": bool(np.array_equal(first.quantization.codes, second.quantization.codes)),
            "query_codes_array_equal": bool(
                np.array_equal(first.query_quantization.codes, second.query_quantization.codes)
            ),
            "reconstructed_array_equal": bool(
                np.array_equal(first.quantization.reconstructed, second.quantization.reconstructed)
            ),
            "bucket_list_hash_equal": stable_hash_json(first.index.bucket_list())
            == stable_hash_json(second.index.bucket_list()),
            "bucket_statistics_hash_equal": stable_hash_json(first.index.statistics())
            == stable_hash_json(second.index.statistics()),
            "approx_neighbor_signature_equal": stable_hash_json(compact_approx_signature(first.approx_results))
            == stable_hash_json(compact_approx_signature(second.approx_results)),
            "evaluation_queries_hash_equal": stable_hash_json(first.evaluation["queries"])
            == stable_hash_json(second.evaluation["queries"]),
            "attribution_hash_equal": stable_hash_json(first.attribution)
            == stable_hash_json(second.attribution),
        }
        rerun_batch_dir = str(second.batch_dir)

    loaded = load_batch(config.batch_id, config.output_root)
    reload_checks = {
        "reload_codebooks_equal": bool(
            np.array_equal(loaded.quantization.codebooks, first.quantization.codebooks)
        ),
        "reload_codes_equal": bool(np.array_equal(loaded.quantization.codes, first.quantization.codes)),
        "reload_bucket_count_equal": len(loaded.index.records) == len(first.index.records),
        "reload_evaluation_recall_equal": loaded.evaluation["summary"]["mean_recall_at_k"]
        == first.evaluation["summary"]["mean_recall_at_k"],
    }

    checks = {**comparisons, **reload_checks}
    passed = all(checks.values())
    report = {
        "schema_version": 1,
        "status": "passed" if passed else "failed",
        "config": config.to_dict(),
        "checks": checks,
        "primary_batch_dir": str(first.batch_dir),
        "rerun_batch_dir": rerun_batch_dir,
        "evaluation_summary": first.evaluation["summary"],
        "attribution_summary": first.attribution["summary"],
        "embedded_truth": {
            "primary_truth_hit_rate": first.evaluation["summary"]["embedded_primary_truth_hit_rate"],
            "embedded_truth_topk_precision_mean": first.evaluation["summary"][
                "embedded_truth_topk_precision_mean"
            ],
        },
    }
    report_path = Path(config.output_root) / "acceptance_report.json"
    write_json(report_path, report)
    report["report_path"] = str(report_path)
    return report
