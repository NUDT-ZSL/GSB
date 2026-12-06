"""Segment-level attribution for recall misses and distance/ranking errors."""

from __future__ import annotations

from typing import Any

import numpy as np

from .config import Config
from .generator import SampleData
from .index import InvertedIndex
from .quantization import QuantizationResult, QueryQuantization, split_into_segments
from .search import QueryCandidateResult


def divisors_of(value: int) -> list[int]:
    return [candidate for candidate in range(1, int(value) + 1) if int(value) % candidate == 0]


def distribution(values: list[float]) -> dict[str, float]:
    if not values:
        return {
            "count": 0,
            "mean": 0.0,
            "median": 0.0,
            "p90": 0.0,
            "p95": 0.0,
            "max": 0.0,
            "min": 0.0,
        }
    array = np.asarray(values, dtype=np.float64)
    return {
        "count": int(array.size),
        "mean": float(np.mean(array)),
        "median": float(np.median(array)),
        "p90": float(np.percentile(array, 90)),
        "p95": float(np.percentile(array, 95)),
        "max": float(np.max(array)),
        "min": float(np.min(array)),
    }


def attribute_queries(
    sample: SampleData,
    quantization: QuantizationResult,
    query_quantization: QueryQuantization,
    index: InvertedIndex,
    candidate_results: list[QueryCandidateResult],
    approx_results: list[dict[str, Any]],
    evaluation: dict[str, Any],
    config: Config,
) -> dict[str, Any]:
    library_blocks = split_into_segments(sample.library_features, config.segments)
    query_blocks = split_into_segments(sample.query_features, config.segments)
    id_to_index = {item_id: index for index, item_id in enumerate(sample.library_ids)}
    valid_segment_counts = divisors_of(config.dimension)

    attributed_queries: list[dict[str, Any]] = []
    segment_adjustment_records: list[dict[str, Any]] = []
    expansion_records: list[dict[str, Any]] = []
    hotspot_counts = np.zeros(config.segments, dtype=np.int64)
    hotspot_scores = np.zeros(config.segments, dtype=np.float64)

    for query_metric in evaluation.get("over_tolerance_queries", []):
        query_index = int(query_metric["query_index"])
        query_id = str(query_metric["query_id"])
        candidate_result = candidate_results[query_index]
        plan = candidate_result.plan
        approx_result = approx_results[query_index]
        q_table = query_quantization.distance_tables_sq[query_index]
        q_block = query_blocks[query_index]

        affected: dict[int, dict[str, Any]] = {}

        def add_affected(item_index: int, role: str) -> None:
            entry = affected.setdefault(
                item_index,
                {
                    "item_index": int(item_index),
                    "item_id": sample.library_ids[int(item_index)],
                    "roles": set(),
                },
            )
            entry["roles"].add(role)

        missing_vectors: list[dict[str, Any]] = []
        for item_id in query_metric.get("missing_exact_topk_ids", []):
            item_index = id_to_index[item_id]
            add_affected(item_index, "missing_from_candidate_pool")
            target_key = tuple(int(code) for code in quantization.codes[item_index])
            target_adc_sq = float(
                sum(q_table[segment_index, target_key[segment_index]] for segment_index in range(config.segments))
            )
            mismatch_count = sum(
                target_key[m] != int(plan.query_codes[m]) for m in range(config.segments)
            )
            target_ranks = [
                int(plan.ranked_codewords[m].index(target_key[m]))
                for m in range(config.segments)
                if target_key[m] != int(plan.query_codes[m])
            ]
            within_probe_segments = mismatch_count <= config.probe_segments
            within_alternative_scope = all(rank < config.probe_codewords_per_segment for rank in target_ranks)
            enumerated = target_key in set(plan.probe_keys)
            adc_rank_among_eligible: int | None = None
            eligible_bucket_count: int | None = None
            selected_by_bucket_limit = True
            if config.expansion_rule == "hamming_adc_bucket_scan":
                eligible_buckets: list[tuple[float, int, int, tuple[int, ...]]] = []
                for bucket_record in index.records:
                    bucket_key = bucket_record.bucket_key
                    bucket_mismatch = sum(
                        bucket_key[m] != int(plan.query_codes[m]) for m in range(config.segments)
                    )
                    if bucket_mismatch > config.probe_segments:
                        continue
                    bucket_adc = float(
                        sum(q_table[m, bucket_key[m]] for m in range(config.segments))
                    )
                    eligible_buckets.append(
                        (bucket_adc, bucket_mismatch, bucket_record.packed_key, bucket_key)
                    )
                eligible_buckets.sort(key=lambda row: (row[0], row[1], row[2]))
                eligible_bucket_count = len(eligible_buckets)
                adc_rank_among_eligible = next(
                    (rank for rank, row in enumerate(eligible_buckets, start=1) if row[3] == target_key),
                    None,
                )
                if config.probe_bucket_limit > 0 and adc_rank_among_eligible is not None:
                    selected_by_bucket_limit = adc_rank_among_eligible <= config.probe_bucket_limit

            if config.expansion_rule == "hamming_adc_bucket_scan":
                if not within_probe_segments:
                    omission_cause = "probe_segments_too_small"
                elif not selected_by_bucket_limit:
                    omission_cause = "probe_bucket_limit_too_narrow"
                elif not enumerated:
                    omission_cause = "scan_selection_gap"
                else:
                    omission_cause = "index_or_candidate_collection_gap"
            elif not within_probe_segments:
                omission_cause = "probe_segments_too_small"
            elif not within_alternative_scope:
                omission_cause = "probe_codeword_scope_too_narrow"
            elif not enumerated:
                omission_cause = "probe_enumeration_gap"
            else:
                omission_cause = "index_or_candidate_collection_gap"

            missing_record = {
                "item_id": item_id,
                "item_index": item_index,
                "target_code_combo": list(target_key),
                "query_nearest_code_combo": list(plan.query_codes),
                "mismatch_segment_count": int(mismatch_count),
                "target_code_ranks_in_query_table": target_ranks,
                "within_probe_segments_limit": bool(within_probe_segments),
                "within_probe_codeword_scope": bool(within_alternative_scope),
                "target_bucket_key_enumerated": bool(enumerated),
                "target_adc_distance_squared": target_adc_sq,
                "adc_rank_among_hamming_eligible_buckets": adc_rank_among_eligible,
                "hamming_eligible_bucket_count": eligible_bucket_count,
                "selected_by_probe_bucket_limit": bool(selected_by_bucket_limit),
                "omission_cause": omission_cause,
            }
            missing_vectors.append(missing_record)

        for estimate in query_metric.get("exact_topk_pq_estimates", []):
            if float(estimate["relative_distance_error_l2"]) > config.relative_error_threshold:
                add_affected(int(estimate["item_index"]), "high_pq_distance_error")

        inversion_examples: list[dict[str, Any]] = []
        for record in approx_result.get("all_reranked_candidates", []):
            approx_rank = int(record["approx_rank_within_pool"])
            exact_rank = int(record["exact_rank_within_pool"])
            if (approx_rank <= config.top_k < exact_rank) or (
                exact_rank <= config.top_k < approx_rank
            ):
                add_affected(int(record["item_index"]), "adc_rank_inversion_across_cutoff")
                inversion_examples.append(
                    {
                        "item_id": record["item_id"],
                        "approx_rank_within_pool": approx_rank,
                        "exact_rank_within_pool": exact_rank,
                        "approx_distance_l2": record["approx_distance_l2"],
                        "exact_distance_l2": record["distance_l2"],
                        "rank_difference": abs(approx_rank - exact_rank),
                        "bucket_key": record["bucket_key"],
                    }
                )
        inversion_examples.sort(key=lambda row: (-row["rank_difference"], row["item_id"]))
        inversion_examples = inversion_examples[: config.max_inversion_examples]

        segment_attribution: list[dict[str, Any]] = []
        for segment_index in range(config.segments):
            details: list[dict[str, Any]] = []
            quant_errors: list[float] = []
            abs_delta_values: list[float] = []
            signed_delta_values: list[float] = []
            mismatch_count = 0
            outside_scope_count = 0
            missing_role_count = 0
            inversion_role_count = 0

            for item_index, entry in sorted(affected.items()):
                roles = entry["roles"]
                quant_error_sq = float(quantization.segment_errors_sq[item_index, segment_index])
                target_code = int(quantization.codes[item_index, segment_index])
                query_code = int(plan.query_codes[segment_index])
                code_rank = int(plan.ranked_codewords[segment_index].index(target_code))
                adc_segment_sq = float(q_table[segment_index, target_code])
                exact_segment_sq = float(
                    np.sum((library_blocks[item_index, segment_index] - q_block[segment_index]) ** 2)
                )
                delta_sq = adc_segment_sq - exact_segment_sq
                is_mismatch = target_code != query_code
                if is_mismatch:
                    mismatch_count += 1
                if code_rank >= config.probe_codewords_per_segment:
                    outside_scope_count += 1
                if "missing_from_candidate_pool" in roles:
                    missing_role_count += 1
                if "adc_rank_inversion_across_cutoff" in roles:
                    inversion_role_count += 1

                detail = {
                    "item_id": entry["item_id"],
                    "item_index": item_index,
                    "roles": sorted(roles),
                    "quantization_error_squared": quant_error_sq,
                    "quantization_error_l2": float(np.sqrt(max(quant_error_sq, 0.0))),
                    "target_code": target_code,
                    "query_nearest_code": query_code,
                    "code_rank_in_query_distance_table": code_rank,
                    "code_differs_from_query_nearest": bool(is_mismatch),
                    "adc_segment_distance_squared": adc_segment_sq,
                    "exact_segment_distance_squared": exact_segment_sq,
                    "adc_minus_exact_delta_squared": float(delta_sq),
                    "abs_segment_distance_delta_squared": float(abs(delta_sq)),
                }
                details.append(detail)
                quant_errors.append(quant_error_sq)
                abs_delta_values.append(abs(delta_sq))
                signed_delta_values.append(delta_sq)

            score = (
                float(sum(abs_delta_values))
                + 0.25 * float(sum(quant_errors))
                + 5.0 * missing_role_count
                + 2.0 * inversion_role_count
            )
            if affected:
                hotspot_counts[segment_index] += 1
                hotspot_scores[segment_index] += score

            segment_causes: list[str] = []
            if missing_role_count and outside_scope_count:
                segment_causes.append("probe_scope_excludes_target_code")
            elif missing_role_count and mismatch_count:
                segment_causes.append("code_combo_mismatch_needs_probe")
            if distribution(quant_errors)["p90"] > 0 and (
                float(np.mean(abs_delta_values)) if abs_delta_values else 0.0
            ) > 0:
                segment_causes.append("segment_quantization_distance_error")

            segment_attribution.append(
                {
                    "segment_index": segment_index,
                    "dimension_start": segment_index * config.segment_width,
                    "dimension_end": (segment_index + 1) * config.segment_width,
                    "query_nearest_code": int(plan.query_codes[segment_index]),
                    "affected_vector_count": len(details),
                    "affected_item_ids": [detail["item_id"] for detail in details],
                    "missing_vector_count": missing_role_count,
                    "rank_inversion_vector_count": inversion_role_count,
                    "code_mismatch_count": mismatch_count,
                    "target_code_outside_probe_scope_count": outside_scope_count,
                    "quantization_error_sq_distribution": distribution(quant_errors),
                    "segment_distance_delta_sq_distribution": distribution(abs_delta_values),
                    "signed_segment_distance_delta_sq_mean": float(np.mean(signed_delta_values))
                    if signed_delta_values
                    else 0.0,
                    "responsible_score": float(score),
                    "segment_cause_tags": segment_causes,
                    "responsible_vectors": details[: config.max_inversion_examples],
                }
            )

        segment_attribution.sort(key=lambda row: (-row["responsible_score"], row["segment_index"]))
        expansion_cause_names = {
            "probe_segments_too_small",
            "probe_codeword_scope_too_narrow",
            "probe_bucket_limit_too_narrow",
        }
        expansion_insufficient = bool(missing_vectors) and any(
            record["omission_cause"] in expansion_cause_names
            for record in missing_vectors
        )
        quantization_excessive = bool(
            not query_metric.get("distance_error_pass", True)
            or query_metric["distance_relative_error"] > config.relative_error_threshold
        )
        ranking_inversion_detected = bool(inversion_examples)
        cause_tags: list[str] = []
        if expansion_insufficient:
            cause_tags.append("candidate_expansion_insufficient")
        if quantization_excessive:
            cause_tags.append("quantization_error_excessive")
        if ranking_inversion_detected:
            cause_tags.append("adc_ranking_inversion_risk")
        if not cause_tags:
            cause_tags.append("threshold_boundary_or_tie")

        recommendations: list[dict[str, Any]] = []
        if missing_vectors:
            max_mismatch = max(record["mismatch_segment_count"] for record in missing_vectors)
            max_rank_plus_one = max(
                [rank + 1 for record in missing_vectors for rank in record["target_code_ranks_in_query_table"]]
                or [0]
            )
            required_probe_segments = min(config.segments, max(config.probe_segments, max_mismatch))
            required_codeword_scope = min(
                config.codebook_size,
                max(config.probe_codewords_per_segment, max_rank_plus_one),
            )
            max_adc_bucket_rank = max(
                [
                    record.get("adc_rank_among_hamming_eligible_buckets") or 0
                    for record in missing_vectors
                ]
                or [0]
            )
            if required_probe_segments > config.probe_segments:
                record = {
                    "record_type": "probe_segment_adjustment",
                    "query_id": query_id,
                    "current_value": config.probe_segments,
                    "recommended_value": required_probe_segments,
                    "unit": "segments_allowed_to_differ",
                    "evidence": {
                        "max_mismatch_segment_count": max_mismatch,
                        "missing_item_ids": [row["item_id"] for row in missing_vectors],
                    },
                    "requires_reencoding": False,
                    "status": "suggested_not_applied",
                }
                recommendations.append(record)
                expansion_records.append(record)
            if config.expansion_rule == "hamming_adc_bucket_scan":
                if (
                    config.probe_bucket_limit > 0
                    and max_adc_bucket_rank > config.probe_bucket_limit
                ):
                    record = {
                        "record_type": "probe_bucket_limit_adjustment",
                        "query_id": query_id,
                        "current_value": config.probe_bucket_limit,
                        "recommended_value": min(
                            len(index.records), max_adc_bucket_rank
                        ),
                        "unit": "selected_buckets_per_query",
                        "evidence": {
                            "max_adc_rank_among_eligible": max_adc_bucket_rank,
                            "missing_item_ids": [row["item_id"] for row in missing_vectors],
                        },
                        "requires_reencoding": False,
                        "status": "suggested_not_applied",
                    }
                    recommendations.append(record)
                    expansion_records.append(record)
            elif required_codeword_scope > config.probe_codewords_per_segment:
                record = {
                    "record_type": "probe_codeword_scope_adjustment",
                    "query_id": query_id,
                    "current_value": config.probe_codewords_per_segment,
                    "recommended_value": required_codeword_scope,
                    "unit": "top_codewords_per_segment",
                    "evidence": {
                        "max_target_code_rank_plus_one": max_rank_plus_one,
                        "missing_item_ids": [row["item_id"] for row in missing_vectors],
                    },
                    "requires_reencoding": False,
                    "status": "suggested_not_applied",
                }
                recommendations.append(record)
                expansion_records.append(record)

        if quantization_excessive:
            next_segment_counts = [count for count in valid_segment_counts if count > config.segments]
            recommended_segments = next_segment_counts[0] if next_segment_counts else config.segments
            top_segments = [
                row["segment_index"]
                for row in segment_attribution[:3]
                if row["responsible_score"] > 0
            ]
            record = {
                "record_type": "segment_count_adjustment",
                "query_id": query_id,
                "current_segments": config.segments,
                "current_segment_width": config.segment_width,
                "dimension": config.dimension,
                "valid_segment_counts_dividing_dimension": valid_segment_counts,
                "recommended_segments": recommended_segments,
                "recommended_segment_width": config.dimension // recommended_segments,
                "top_responsible_segments": top_segments,
                "distance_relative_error": query_metric["distance_relative_error"],
                "relative_error_threshold": config.relative_error_threshold,
                "evidence": {
                    segment["segment_index"]: segment["quantization_error_sq_distribution"]
                    for segment in segment_attribution[:3]
                },
                "requires_reencoding": True,
                "note": "增加段数会改变连续维度切分与全部码本，必须用固定种子重训并重跑索引；扩探针可先复用现有编码。",
                "status": "suggested_not_applied",
            }
            recommendations.append(record)
            segment_adjustment_records.append(record)
            if config.codebook_size < config.library_size:
                recommendations.append(
                    {
                        "record_type": "codebook_size_adjustment",
                        "query_id": query_id,
                        "current_codebook_size": config.codebook_size,
                        "recommended_codebook_size": min(config.codebook_size * 2, config.library_size),
                        "requires_reencoding": True,
                        "status": "suggested_not_applied",
                    }
                )

        attributed_queries.append(
            {
                "query_index": query_index,
                "query_id": query_id,
                "over_tolerance": True,
                "failure_reasons": query_metric.get("failure_reasons", []),
                "recall_at_k": query_metric["recall_at_k"],
                "distance_relative_error": query_metric["distance_relative_error"],
                "cause_tags": cause_tags,
                "primary_cause": cause_tags[0],
                "missing_vectors": missing_vectors,
                "rank_inversion_examples": inversion_examples,
                "segment_attribution": segment_attribution,
                "recommendations": recommendations,
            }
        )

    hotspot_ranking = [
        {
            "segment_index": int(segment_index),
            "dimension_start": segment_index * config.segment_width,
            "dimension_end": (segment_index + 1) * config.segment_width,
            "affected_over_query_count": int(hotspot_counts[segment_index]),
            "total_responsible_score": float(hotspot_scores[segment_index]),
        }
        for segment_index in range(config.segments)
    ]
    hotspot_ranking.sort(key=lambda row: (-row["total_responsible_score"], row["segment_index"]))

    batch_recommendations = _deduplicate_records(segment_adjustment_records, expansion_records)
    return {
        "schema_version": 1,
        "attribution_method": (
            "对超差查询的缺失精确 Top-k、高 PQ 距离误差向量与跨截断 ADC/精确排名倒挂向量，"
            "逐段统计重构误差分布、段距离偏差和探针可达性；缺失原因按探针段数与每段码字范围判定。"
        ),
        "config_snapshot": {
            "segments": config.segments,
            "codebook_size": config.codebook_size,
            "probe_segments": config.probe_segments,
            "probe_codewords_per_segment": config.probe_codewords_per_segment,
            "recall_threshold": config.recall_threshold,
            "relative_error_threshold": config.relative_error_threshold,
            "dimension": config.dimension,
            "valid_segment_counts": valid_segment_counts,
        },
        "summary": {
            "over_tolerance_query_count": len(attributed_queries),
            "expansion_insufficient_query_count": sum(
                "candidate_expansion_insufficient" in query["cause_tags"] for query in attributed_queries
            ),
            "quantization_excessive_query_count": sum(
                "quantization_error_excessive" in query["cause_tags"] for query in attributed_queries
            ),
            "mixed_cause_query_count": sum(
                "candidate_expansion_insufficient" in query["cause_tags"]
                and "quantization_error_excessive" in query["cause_tags"]
                for query in attributed_queries
            ),
            "ranking_inversion_query_count": sum(
                "adc_ranking_inversion_risk" in query["cause_tags"] for query in attributed_queries
            ),
            "segment_adjustment_record_count": len(segment_adjustment_records),
            "expansion_adjustment_record_count": len(expansion_records),
            "segment_hotspot_ranking": hotspot_ranking,
        },
        "queries": attributed_queries,
        "segment_adjustment_records": segment_adjustment_records,
        "expansion_adjustment_records": expansion_records,
        "batch_recommendations": batch_recommendations,
    }


def _deduplicate_records(
    segment_records: list[dict[str, Any]], expansion_records: list[dict[str, Any]]
) -> list[dict[str, Any]]:
    merged: list[dict[str, Any]] = []
    seen: set[tuple[str, str, Any, Any]] = set()
    for record in [*expansion_records, *segment_records]:
        key = (
            str(record.get("record_type")),
            str(record.get("current_value") or record.get("current_segments")),
            record.get("recommended_value") or record.get("recommended_segments"),
            str(record.get("query_id", "")),
        )
        # Query-specific records remain separate; batch summary also contains unique type/config changes.
        dedup_key = (
            str(record.get("record_type")),
            str(record.get("current_value") or record.get("current_segments")),
            str(record.get("recommended_value") or record.get("recommended_segments")),
        )
        if dedup_key in seen:
            continue
        seen.add(dedup_key)
        batch_record = dict(record)
        batch_record["scope"] = "batch_config_change"
        merged.append(batch_record)
    return merged
