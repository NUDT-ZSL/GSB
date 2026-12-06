"""Probe expansion, ADC candidate gathering, and exact candidate reranking."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import numpy as np

from .config import Config
from .generator import SampleData
from .index import InvertedIndex
from .quantization import QueryQuantization, asymmetric_distance_sq


@dataclass(slots=True)
class ProbePlan:
    query_index: int
    query_id: str
    query_codes: list[int]
    ranked_codewords: list[list[int]]
    allowed_codewords: list[list[int]]
    probe_keys: list[tuple[int, ...]]
    key_paths: dict[str, dict[str, Any]]
    scan_statistics: dict[str, Any] | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "query_index": self.query_index,
            "query_id": self.query_id,
            "query_codes": self.query_codes,
            "ranked_codewords_by_segment": self.ranked_codewords,
            "allowed_codewords_by_segment": self.allowed_codewords,
            "probe_keys": [list(key) for key in self.probe_keys],
            "key_paths": {key: path for key, path in self.key_paths.items()},
            "generated_probe_key_count": len(self.probe_keys),
            "scan_statistics": self.scan_statistics,
        }


def build_scan_probe_plan(
    query_index: int,
    query_id: str,
    query_quantization: QueryQuantization,
    index: InvertedIndex,
    config: Config,
) -> ProbePlan:
    """Scan existing buckets, cap Hamming mismatches, rank buckets by ADC."""
    table = query_quantization.distance_tables_sq[query_index]
    segments = config.segments
    codebook_size = config.codebook_size
    q_codes = [int(code) for code in query_quantization.codes[query_index]]
    ranked_codewords: list[list[int]] = []
    rank_table = np.empty((segments, codebook_size), dtype=np.int64)
    for segment_index in range(segments):
        ranked = np.argsort(table[segment_index], kind="stable").astype(np.int64).tolist()
        ranked_codewords.append(ranked)
        for rank, code in enumerate(ranked):
            rank_table[segment_index, int(code)] = rank
        if ranked[0] != q_codes[segment_index]:
            q_codes[segment_index] = int(ranked[0])

    allowed_codewords = [
        [int(code) for code in ranked[: config.probe_codewords_per_segment]]
        for ranked in ranked_codewords
    ]
    candidates_buckets: list[dict[str, Any]] = []
    excluded_by_hamming = 0
    for record in index.records:
        key = record.bucket_key
        mismatch_positions = [
            segment_index
            for segment_index in range(segments)
            if key[segment_index] != q_codes[segment_index]
        ]
        mismatch_count = len(mismatch_positions)
        if mismatch_count > config.probe_segments:
            excluded_by_hamming += 1
            continue
        segment_distances = [
            float(table[segment_index, key[segment_index]]) for segment_index in range(segments)
        ]
        adc_distance_sq = float(sum(segment_distances))
        changed_segments = [
            {
                "segment_index": segment_index,
                "query_nearest_code": q_codes[segment_index],
                "probed_code": int(key[segment_index]),
                "code_rank_in_query_distance_table": int(
                    rank_table[segment_index, key[segment_index]]
                ),
                "segment_distance_sq": segment_distances[segment_index],
            }
            for segment_index in mismatch_positions
        ]
        candidates_buckets.append(
            {
                "record": record,
                "key": key,
                "adc_distance_sq": adc_distance_sq,
                "mismatch_count": mismatch_count,
                "segment_distances": segment_distances,
                "changed_segments": changed_segments,
                "max_code_rank": max(
                    int(rank_table[segment_index, key[segment_index]])
                    for segment_index in range(segments)
                ),
            }
        )

    candidates_buckets.sort(
        key=lambda item: (
            item["adc_distance_sq"],
            item["mismatch_count"],
            item["record"].packed_key,
        )
    )
    selected = (
        candidates_buckets[: config.probe_bucket_limit]
        if config.probe_bucket_limit > 0
        else candidates_buckets
    )
    probe_keys = [item["key"] for item in selected]
    key_paths: dict[str, dict[str, Any]] = {}
    for selection_rank, item in enumerate(selected, start=1):
        key = item["key"]
        key_paths[str(list(key))] = {
            "bucket_key": list(key),
            "mismatch_segment_count": item["mismatch_count"],
            "changed_segments": item["changed_segments"],
            "bucket_adc_distance_squared": item["adc_distance_sq"],
            "max_code_rank": item["max_code_rank"],
            "selection_rank_by_adc": selection_rank,
        }

    return ProbePlan(
        query_index=query_index,
        query_id=query_id,
        query_codes=q_codes,
        ranked_codewords=ranked_codewords,
        allowed_codewords=allowed_codewords,
        probe_keys=probe_keys,
        key_paths=key_paths,
        scan_statistics={
            "rule": "hamming_adc_bucket_scan",
            "total_existing_buckets": len(index.records),
            "eligible_within_probe_segments": len(candidates_buckets),
            "excluded_by_hamming": excluded_by_hamming,
            "selected_bucket_count": len(selected),
            "probe_bucket_limit": config.probe_bucket_limit,
            "probe_segments": config.probe_segments,
        },
    )


def build_probe_plan(
    query_index: int,
    query_id: str,
    query_quantization: QueryQuantization,
    config: Config,
) -> ProbePlan:
    table = query_quantization.distance_tables_sq[query_index]
    segments = config.segments
    codebook_size = config.codebook_size
    query_codes = [int(code) for code in query_quantization.codes[query_index]]
    ranked_codewords: list[list[int]] = []
    allowed_codewords: list[list[int]] = []

    for segment_index in range(segments):
        ranked = np.argsort(table[segment_index], kind="stable").astype(np.int64).tolist()
        ranked_codewords.append(ranked)
        allowed = [int(code) for code in ranked[: config.probe_codewords_per_segment]]
        allowed_codewords.append(allowed)
        if allowed[0] != query_codes[segment_index]:
            # The stable argmin code is the nearest code; keep the report consistent.
            query_codes[segment_index] = allowed[0]

    probe_keys: list[tuple[int, ...]] = []
    key_paths: dict[str, dict[str, Any]] = {}

    def enumerate_segment(segment_index: int, current: list[int], changed_segments: list[dict[str, Any]]) -> None:
        if segment_index == segments:
            mismatch_count = len(changed_segments)
            if mismatch_count <= config.probe_segments:
                key = tuple(current)
                probe_keys.append(key)
                key_paths[str(list(key))] = {
                    "bucket_key": list(key),
                    "mismatch_segment_count": mismatch_count,
                    "changed_segments": list(changed_segments),
                }
            return

        for code in allowed_codewords[segment_index]:
            code = int(code)
            next_changed = list(changed_segments)
            if code != query_codes[segment_index]:
                if len(changed_segments) >= config.probe_segments:
                    continue
                code_rank = ranked_codewords[segment_index].index(code)
                next_changed.append(
                    {
                        "segment_index": segment_index,
                        "query_nearest_code": query_codes[segment_index],
                        "probed_code": code,
                        "code_rank_in_query_distance_table": code_rank,
                        "segment_distance_sq": float(table[segment_index, code]),
                    }
                )
            current.append(code)
            enumerate_segment(segment_index + 1, current, next_changed)
            current.pop()

    enumerate_segment(0, [], [])
    return ProbePlan(
        query_index=query_index,
        query_id=query_id,
        query_codes=query_codes,
        ranked_codewords=ranked_codewords,
        allowed_codewords=allowed_codewords,
        probe_keys=probe_keys,
        key_paths=key_paths,
    )


def _bucket_key_string(key: tuple[int, ...]) -> str:
    return ",".join(str(code) for code in key)


def diagnose_empty_candidates(
    query_id: str,
    plan: ProbePlan,
    index: InvertedIndex,
    config: Config,
) -> dict[str, Any]:
    nearest_buckets: list[dict[str, Any]] = []
    for record in index.records:
        mismatches: list[dict[str, Any]] = []
        for segment_index, bucket_code in enumerate(record.bucket_key):
            if bucket_code != plan.query_codes[segment_index]:
                rank = plan.ranked_codewords[segment_index].index(bucket_code)
                mismatches.append(
                    {
                        "segment_index": segment_index,
                        "query_code": plan.query_codes[segment_index],
                        "bucket_code": int(bucket_code),
                        "code_rank": int(rank),
                    }
                )
        nearest_buckets.append(
            {
                "bucket_id": record.bucket_id,
                "bucket_key": list(record.bucket_key),
                "vector_count": record.vector_count,
                "mismatch_segment_count": len(mismatches),
                "mismatches": mismatches,
                "would_be_enumerated": (
                    len(mismatches) <= config.probe_segments
                    and all(
                        item["code_rank"] < config.probe_codewords_per_segment
                        for item in mismatches
                    )
                ),
            }
        )
    nearest_buckets.sort(
        key=lambda item: (
            item["mismatch_segment_count"],
            sum(mismatch["code_rank"] for mismatch in item["mismatches"]),
            item["bucket_key"],
        )
    )
    return {
        "diagnostic_code": "E_EMPTY_PROBE_CANDIDATES",
        "query_id": query_id,
        "message": "探针枚举到的桶键均无向量，候选集为空；未静默返回空近邻。",
        "expansion_rule": config.expansion_rule,
        "query_code_combo": plan.query_codes,
        "probe_segments": config.probe_segments,
        "probe_codewords_per_segment": config.probe_codewords_per_segment,
        "generated_probe_key_count": len(plan.probe_keys),
        "hit_bucket_count": 0,
        "candidate_count": 0,
        "nearest_existing_buckets": nearest_buckets[:10],
        "suggested_actions": [
            "增大 probe_segments 以允许更多段的码字不同",
            "增大 probe_codewords_per_segment 以纳入查询距离表中更靠后的码字",
            "检查码本规模或分段数是否过粗",
        ],
    }


@dataclass(slots=True)
class QueryCandidateResult:
    query_index: int
    query_id: str
    plan: ProbePlan
    hit_buckets: list[dict[str, Any]]
    candidates: list[dict[str, Any]]
    empty_diagnostic: dict[str, Any] | None

    def to_summary(self) -> dict[str, Any]:
        return {
            "query_index": self.query_index,
            "query_id": self.query_id,
            "probe_plan": self.plan.to_dict(),
            "hit_buckets": self.hit_buckets,
            "candidate_count": len(self.candidates),
            "candidate_ids": [candidate["item_id"] for candidate in self.candidates],
            "empty_diagnostic": self.empty_diagnostic,
        }


def retrieve_query_candidates(
    query_index: int,
    sample: SampleData,
    query_quantization: QueryQuantization,
    index: InvertedIndex,
    config: Config,
) -> QueryCandidateResult:
    query_id = sample.query_ids[query_index]
    if config.expansion_rule == "hamming_adc_bucket_scan":
        plan = build_scan_probe_plan(
            query_index, query_id, query_quantization, index, config
        )
    else:
        plan = build_probe_plan(query_index, query_id, query_quantization, config)
    table = query_quantization.distance_tables_sq[query_index]
    candidates_by_item: dict[int, dict[str, Any]] = {}
    hit_buckets: list[dict[str, Any]] = []
    probed_key_reports: list[dict[str, Any]] = []

    for key in plan.probe_keys:
        key_text = _bucket_key_string(key)
        path = plan.key_paths.get(str(list(key)), {})
        bucket = index.get(key)
        probed_key_reports.append(
            {
                "bucket_key": list(key),
                "hit": bucket is not None,
                "bucket_id": bucket.bucket_id if bucket else None,
                "mismatch_segment_count": path.get("mismatch_segment_count", 0),
            }
        )
        if bucket is None:
            continue

        segment_distances = [float(table[segment_index, key[segment_index]]) for segment_index in range(config.segments)]
        approx_distance_sq = float(sum(segment_distances))
        hit_buckets.append(
            {
                "bucket_id": bucket.bucket_id,
                "bucket_key": list(key),
                "bucket_key_text": key_text,
                "vector_count": bucket.vector_count,
                "approx_distance_squared": approx_distance_sq,
                "approx_distance_l2": float(np.sqrt(max(approx_distance_sq, 0.0))),
                "segment_approx_distances_sq": segment_distances,
                "mismatch_segment_count": path.get("mismatch_segment_count", 0),
                "changed_segments": path.get("changed_segments", []),
            }
        )

        for item_index, item_id in zip(bucket.vector_indices, bucket.item_ids, strict=True):
            candidate = {
                "query_index": query_index,
                "query_id": query_id,
                "item_index": int(item_index),
                "item_id": item_id,
                "bucket_id": bucket.bucket_id,
                "bucket_key": list(key),
                "bucket_key_text": key_text,
                "approx_distance_squared": approx_distance_sq,
                "approx_distance_l2": float(np.sqrt(max(approx_distance_sq, 0.0))),
                "segment_approx_distances_sq": segment_distances,
                "code_mismatch_count": int(path.get("mismatch_segment_count", 0)),
                "probe_changed_segments": [
                    int(change["segment_index"]) for change in path.get("changed_segments", [])
                ],
                "probe_code_ranks": [
                    int(change["code_rank_in_query_distance_table"])
                    for change in path.get("changed_segments", [])
                ],
            }
            candidates_by_item[int(item_index)] = candidate

    candidates = sorted(
        candidates_by_item.values(),
        key=lambda candidate: (
            candidate["approx_distance_squared"],
            int(sample.library_item_numbers[candidate["item_index"]]),
        ),
    )
    empty_diagnostic = None
    if not candidates:
        empty_diagnostic = diagnose_empty_candidates(query_id, plan, index, config)
        empty_diagnostic["probed_keys"] = probed_key_reports
    else:
        # Keep probe coverage with every non-empty query result for audit.
        plan.to_dict()["probed_key_reports"] = probed_key_reports

    return QueryCandidateResult(
        query_index=query_index,
        query_id=query_id,
        plan=plan,
        hit_buckets=hit_buckets,
        candidates=candidates,
        empty_diagnostic=empty_diagnostic,
    )


def retrieve_all_candidates(
    sample: SampleData,
    query_quantization: QueryQuantization,
    index: InvertedIndex,
    config: Config,
) -> list[QueryCandidateResult]:
    return [
        retrieve_query_candidates(query_index, sample, query_quantization, index, config)
        for query_index in range(sample.query_count)
    ]


def exact_search(
    sample: SampleData,
    top_k: int,
) -> tuple[list[list[dict[str, Any]]], np.ndarray]:
    """Exact full-library squared-L2 search with ID-stable tie breaking."""
    queries = sample.query_features
    library = sample.library_features
    distance_matrix = np.empty((queries.shape[0], library.shape[0]), dtype=np.float64)
    neighbors_by_query: list[list[dict[str, Any]]] = []

    for query_index, query in enumerate(queries):
        distances_sq = np.sum((library - query[None, :]) ** 2, axis=1)
        distance_matrix[query_index] = distances_sq
        order = np.lexsort((sample.library_item_numbers, distances_sq))
        top_order = order[:top_k]
        neighbors: list[dict[str, Any]] = []
        for rank, item_index in enumerate(top_order, start=1):
            item_index = int(item_index)
            distance_sq = float(distances_sq[item_index])
            neighbors.append(
                {
                    "rank": rank,
                    "item_index": item_index,
                    "item_id": sample.library_ids[item_index],
                    "item_number": int(sample.library_item_numbers[item_index]),
                    "distance_squared": distance_sq,
                    "distance_l2": float(np.sqrt(max(distance_sq, 0.0))),
                }
            )
        neighbors_by_query.append(neighbors)
    return neighbors_by_query, distance_matrix


def rerank_candidates(
    sample: SampleData,
    result: QueryCandidateResult,
    config: Config,
) -> dict[str, Any]:
    """Recompute raw-feature distances, exact-sort, cut at ``top_k``."""
    candidate_records = result.candidates
    if not candidate_records:
        return {
            "query_index": result.query_index,
            "query_id": result.query_id,
            "candidate_count": 0,
            "requested_top_k": config.top_k,
            "truncation_position": 0,
            "retained_count": 0,
            "neighbors": [],
            "continuation_candidates": [],
            "all_reranked_candidates": [],
            "empty_diagnostic": result.empty_diagnostic,
            "hit_buckets": result.hit_buckets,
            "probe_plan": result.plan.to_dict(),
        }

    query_vector = sample.query_features[result.query_index]
    item_indices = np.asarray([candidate["item_index"] for candidate in candidate_records], dtype=np.int64)
    exact_distances_sq = np.sum(
        (sample.library_features[item_indices] - query_vector[None, :]) ** 2, axis=1
    )
    item_numbers = sample.library_item_numbers[item_indices]
    exact_order = np.lexsort((item_numbers, exact_distances_sq))

    approx_values = np.asarray(
        [candidate["approx_distance_squared"] for candidate in candidate_records], dtype=np.float64
    )
    approx_order = np.lexsort((item_numbers, approx_values))
    approx_rank_by_position = {
        int(candidate_records[position]["item_index"]): int(rank + 1)
        for rank, position in enumerate(approx_order)
    }

    reranked: list[dict[str, Any]] = []
    for exact_rank, position in enumerate(exact_order, start=1):
        candidate = candidate_records[int(position)]
        item_index = int(candidate["item_index"])
        distance_sq = float(exact_distances_sq[int(position)])
        record = dict(candidate)
        record.update(
            {
                "exact_rank_within_pool": exact_rank,
                "approx_rank_within_pool": approx_rank_by_position[item_index],
                "distance_squared": distance_sq,
                "distance_l2": float(np.sqrt(max(distance_sq, 0.0))),
                "approx_distance_l2": float(np.sqrt(max(candidate["approx_distance_squared"], 0.0))),
            }
        )
        reranked.append(record)

    actual_cutoff = min(config.top_k, len(reranked))
    neighbors = []
    for rank, record in enumerate(reranked[:actual_cutoff], start=1):
        neighbor = dict(record)
        neighbor["rank"] = rank
        neighbor["truncation_position"] = actual_cutoff
        neighbor["selected_by_exact_rerank"] = True
        neighbors.append(neighbor)
    continuation = []
    for rank, record in enumerate(reranked[actual_cutoff:], start=actual_cutoff + 1):
        continued = dict(record)
        continued["rank"] = rank
        continued["truncation_position"] = actual_cutoff
        continued["selected_by_exact_rerank"] = False
        continuation.append(continued)

    return {
        "query_index": result.query_index,
        "query_id": result.query_id,
        "candidate_count": len(reranked),
        "requested_top_k": config.top_k,
        "truncation_position": actual_cutoff,
        "retained_count": len(neighbors),
        "continuation_count": len(continuation),
        "neighbors": neighbors,
        "continuation_candidates": continuation,
        "all_reranked_candidates": reranked,
        "empty_diagnostic": result.empty_diagnostic,
        "hit_buckets": result.hit_buckets,
        "probe_plan": result.plan.to_dict(),
    }


def rerank_all(
    sample: SampleData,
    candidate_results: list[QueryCandidateResult],
    config: Config,
) -> list[dict[str, Any]]:
    return [rerank_candidates(sample, result, config) for result in candidate_results]
