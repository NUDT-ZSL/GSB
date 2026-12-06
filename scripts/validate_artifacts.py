#!/usr/bin/env python3
"""Independently cross-check persisted PQ batches against raw samples."""

from __future__ import annotations

import sys
from pathlib import Path

import numpy as np

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from pq_retrieval.io_utils import read_json  # noqa: E402
from pq_retrieval.store import load_batch  # noqa: E402


def main() -> int:
    output_root = REPO_ROOT / "outputs"
    failures: list[str] = []
    checked_batches = 0

    index_path = output_root / "batch_index.json"
    if not index_path.exists():
        print(f"FAIL missing {index_path}")
        return 2

    batch_index = read_json(index_path)
    for entry in batch_index.get("batches", []):
        batch_id = entry["batch_id"]
        batch = load_batch(batch_id, output_root)
        checked_batches += 1
        config = batch.config
        sample = batch.sample
        quantization = batch.quantization
        evaluation = batch.evaluation
        attribution = batch.attribution

        code_by_item = {
            item_id: quantization.codes[index]
            for index, item_id in enumerate(sample.library_ids)
        }
        for bucket in batch.index.records:
            combo_keys = {
                tuple(int(code) for code in code_by_item[item_id])
                for item_id in bucket.item_ids
            }
            if len(combo_keys) != 1 or list(next(iter(combo_keys))) != list(bucket.bucket_key):
                failures.append(f"{batch_id}: bucket {bucket.bucket_id} violates code-key invariant")

        for query_metric, approx_result, exact_neighbors in zip(
            evaluation["queries"], batch.approx_results, batch.exact_neighbors, strict=True
        ):
            query_index = int(query_metric["query_index"])
            query_vector = sample.query_features[query_index]
            exact_ids = [neighbor["item_id"] for neighbor in exact_neighbors]
            approx_ids = [neighbor["item_id"] for neighbor in approx_result["neighbors"]]
            recall = len(set(exact_ids) & set(approx_ids)) / config.top_k
            if abs(recall - float(query_metric["recall_at_k"])) > 1e-12:
                failures.append(f"{batch_id}/{query_metric['query_id']}: persisted recall mismatch")

            for neighbor in approx_result["neighbors"]:
                item_index = sample.library_ids.index(neighbor["item_id"])
                recomputed_distance_sq = float(
                    np.sum((sample.library_features[item_index] - query_vector) ** 2)
                )
                if abs(recomputed_distance_sq - float(neighbor["distance_squared"])) > 1e-8:
                    failures.append(
                        f"{batch_id}/{query_metric['query_id']}: distance mismatch "
                        f"for {neighbor['item_id']}"
                    )

            retained = len(approx_result["neighbors"]) + len(approx_result["continuation_candidates"])
            if retained != int(approx_result["candidate_count"]):
                failures.append(
                    f"{batch_id}/{query_metric['query_id']}: top/continuation partition mismatch"
                )
            distances = [float(row["distance_squared"]) for row in approx_result["neighbors"]]
            if distances != sorted(distances):
                failures.append(f"{batch_id}/{query_metric['query_id']}: top neighbors not sorted")

        over_ids = set(evaluation["summary"]["over_tolerance_query_ids"])
        attributed_ids = {query["query_id"] for query in attribution.get("queries", [])}
        if over_ids != attributed_ids:
            failures.append(
                f"{batch_id}: attribution IDs {sorted(attributed_ids)} != over IDs {sorted(over_ids)}"
            )
        for query in attribution.get("queries", []):
            if len(query.get("segment_attribution", [])) != config.segments:
                failures.append(f"{batch_id}/{query['query_id']}: missing segment attribution rows")

        recompute_path = batch.batch_dir / "evaluation_threshold_recompute.json"
        if recompute_path.exists():
            recompute = read_json(recompute_path)
            expected = len(recompute.get("over_tolerance_queries", []))
            actual = int(recompute["recomputed_summary"]["over_tolerance_query_count"])
            if expected != actual:
                failures.append(f"{batch_id}: threshold recompute summary count mismatch")

    acceptance_path = output_root / "acceptance_report.json"
    if acceptance_path.exists():
        acceptance = read_json(acceptance_path)
        if acceptance.get("status") != "passed" or not all(acceptance.get("checks", {}).values()):
            failures.append("acceptance_report.json is not passed")
    else:
        failures.append("missing outputs/acceptance_report.json")

    comparison_files = list((output_root / "batch_comparisons").glob("*.json")) if (output_root / "batch_comparisons").exists() else []
    if not comparison_files:
        failures.append("missing batch comparison reports")

    print(f"Validated {checked_batches} persisted batches and {len(comparison_files)} comparison reports")
    if failures:
        print(f"FAILED with {len(failures)} issue(s):")
        for failure in failures:
            print(f"- {failure}")
        return 1
    print("All persisted artifact cross-checks passed")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
