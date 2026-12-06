from __future__ import annotations

import math
from typing import Any

from .engine import (
    SessionRun,
    _dominant_summary,
    _normalize_scores,
    _supporting_events,
    _topic_ordering,
    decay_factor,
    finalize_recommendations,
    interval_increment_factor,
    run_session,
    score_version_entry,
)
from .models import EditEvent, LoadedDataset


def _with_ranks_removed(entry: dict[str, Any]) -> dict[str, Any]:
    cached = dict(entry)
    for key in (
        "rank",
        "rank_scope",
        "interest_component_rank",
        "similarity_component_rank",
        "rank_basis",
    ):
        cached.pop(key, None)
    return cached


def _entry_map(
    recommendations: list[dict[str, Any]]
) -> dict[str, dict[str, Any]]:
    return {item["version_id"]: item for item in recommendations}


def _topic_value_map(entry: dict[str, Any], field: str) -> dict[str, float]:
    return {
        item["topic"]: float(item[field])
        for item in entry.get("version_interest", [])
    }


def compare_incremental_with_full(
    incremental_run: SessionRun,
    full_run: SessionRun,
    dataset: LoadedDataset,
    *,
    tolerance: float = 1e-12,
) -> dict[str, Any]:
    incremental_map = _entry_map(incremental_run.recommendations)
    full_map = _entry_map(full_run.recommendations)
    first_difference: dict[str, Any] | None = None
    max_abs_difference = 0.0
    version_checks: list[dict[str, Any]] = []
    dimensions_compared = 0

    def record_difference(
        version_id: str | None,
        topic: str | None,
        field: str,
        incremental_value: Any,
        full_value: Any,
        difference: float,
    ) -> None:
        nonlocal first_difference
        if first_difference is None:
            first_difference = {
                "version_id": version_id,
                "topic": topic,
                "field": field,
                "incremental_score": incremental_value,
                "full_score": full_value,
                "abs_difference": difference,
            }

    for version_id in dataset.version_order:
        incremental_entry = incremental_map[version_id]
        full_entry = full_map[version_id]
        version_differences = 0
        topics_compared = 0

        incremental_topics = _topic_value_map(
            incremental_entry, "raw_topic_score"
        )
        full_topics = _topic_value_map(full_entry, "raw_topic_score")
        incremental_norm_topics = _topic_value_map(
            incremental_entry, "normalized_interest"
        )
        full_norm_topics = _topic_value_map(
            full_entry, "normalized_interest"
        )
        for topic in dataset.versions[version_id].topic_tags:
            for field, left_map, right_map in (
                ("raw_topic_score", incremental_topics, full_topics),
                (
                    "normalized_interest",
                    incremental_norm_topics,
                    full_norm_topics,
                ),
            ):
                left = float(left_map.get(topic, 0.0))
                right = float(right_map.get(topic, 0.0))
                diff = abs(left - right)
                max_abs_difference = max(max_abs_difference, diff)
                dimensions_compared += 1
                topics_compared += 1
                if diff > tolerance:
                    version_differences += 1
                    record_difference(
                        version_id,
                        topic,
                        field,
                        left,
                        right,
                        diff,
                    )

        for field in (
            "recommendation_score",
            "topic_interest_score",
            "similarity_score",
            "interest_contribution",
            "similarity_contribution",
        ):
            left = float(incremental_entry[field])
            right = float(full_entry[field])
            diff = abs(left - right)
            max_abs_difference = max(max_abs_difference, diff)
            dimensions_compared += 1
            if diff > tolerance:
                version_differences += 1
                record_difference(
                    version_id,
                    None,
                    field,
                    left,
                    right,
                    diff,
                )

        left_rank = int(incremental_entry["rank"])
        right_rank = int(full_entry["rank"])
        rank_diff = abs(left_rank - right_rank)
        max_abs_difference = max(max_abs_difference, float(rank_diff))
        dimensions_compared += 1
        if rank_diff != 0:
            version_differences += 1
            record_difference(
                version_id,
                None,
                "rank",
                left_rank,
                right_rank,
                float(rank_diff),
            )

        version_checks.append(
            {
                "version_id": version_id,
                "consistent": version_differences == 0,
                "differences": version_differences,
                "topics_compared": topics_compared,
                "incremental_rank": left_rank,
                "full_rank": right_rank,
            }
        )

    topic_checks: list[dict[str, Any]] = []
    for topic in dataset.canonical_topics:
        left_raw = float(incremental_run.topic_scores.get(topic, 0.0))
        right_raw = float(full_run.topic_scores.get(topic, 0.0))
        left_norm = float(incremental_run.distribution.get(topic, 0.0))
        right_norm = float(full_run.distribution.get(topic, 0.0))
        raw_diff = abs(left_raw - right_raw)
        norm_diff = abs(left_norm - right_norm)
        max_abs_difference = max(
            max_abs_difference, raw_diff, norm_diff
        )
        dimensions_compared += 2
        consistent = raw_diff <= tolerance and norm_diff <= tolerance
        if not consistent and first_difference is None:
            if raw_diff > tolerance:
                record_difference(
                    None, topic, "topic_score", left_raw, right_raw, raw_diff
                )
            else:
                record_difference(
                    None,
                    topic,
                    "topic_normalized_score",
                    left_norm,
                    right_norm,
                    norm_diff,
                )
        topic_checks.append(
            {
                "topic": topic,
                "consistent": consistent,
                "incremental_score": left_raw,
                "full_score": right_raw,
                "incremental_normalized": left_norm,
                "full_normalized": right_norm,
            }
        )

    return {
        "consistent": first_difference is None,
        "verification_basis": "numeric_value_comparison",
        "tolerance": tolerance,
        "dimensions_compared": dimensions_compared,
        "max_abs_difference": max_abs_difference,
        "first_difference": first_difference,
        "version_checks": version_checks,
        "topic_checks": topic_checks,
        "statement": (
            "区间回溯重算与独立全量重算逐版本、逐主题数值一致"
            if first_difference is None
            else "发现区间回溯重算与全量重算的首个数值差异"
        ),
    }


def incremental_append(
    dataset: LoadedDataset,
    base_run: SessionRun,
    new_events: list[EditEvent],
    *,
    full_run: SessionRun | None = None,
    tolerance: float = 1e-12,
) -> dict[str, Any]:
    """Apply only appended events and recompute the mathematically affected set."""

    session_id = base_run.session_id
    config = dataset.sessions[session_id]
    canonical_topics = list(dataset.canonical_topics)
    if not new_events:
        raise ValueError("new_events must not be empty")
    if any(event.session_id != session_id for event in new_events):
        raise ValueError("all appended events must belong to the base session")
    new_events = sorted(
        new_events, key=lambda item: (item.timestamp, item.input_index)
    )
    if base_run.events and new_events[0].timestamp < base_run.final_time:
        raise ValueError("appended events must not precede the base session end")

    scores = dict(base_run.topic_scores)
    trajectory = list(base_run.trajectory)
    all_events = list(base_run.events)
    crossovers = list(base_run.crossover_events)
    last_time = (
        base_run.final_time
        if base_run.events
        else (
            config.started_at
            if config.started_at is not None
            else new_events[0].timestamp
        )
    )
    previous_top_topic = (
        trajectory[-1]["leading_topic"]
        if trajectory
        else _topic_ordering(base_run.distribution, canonical_topics)[0]
        if any(base_run.distribution.values())
        else None
    )
    event_topics: set[str] = set()

    for offset, event in enumerate(new_events, start=1):
        elapsed = float(event.timestamp - last_time)
        factors: dict[str, float] = {}
        for topic in canonical_topics:
            topic_half = config.topic_half_lives.get(
                topic, config.half_life_seconds
            )
            factors[topic] = decay_factor(elapsed, topic_half)
            scores[topic] = float(scores[topic] * factors[topic])
        increment_factor = interval_increment_factor(
            elapsed, dataset.config.increment_tau_seconds
        )
        raw_increment = float(dataset.config.action_weights[event.action_type])
        increment = float(raw_increment * increment_factor)
        scores[event.topic] = float(scores[event.topic] + increment)
        event_topics.add(event.topic)
        distribution = _normalize_scores(scores, canonical_topics)
        ordered = _topic_ordering(distribution, canonical_topics)
        top_topic = (
            ordered[0]
            if ordered and distribution.get(ordered[0], 0.0) > 0.0
            else None
        )
        if previous_top_topic != top_topic and top_topic is not None:
            if previous_top_topic is not None:
                crossovers.append(
                    {
                        "event_id": event.event_id,
                        "event_index": len(trajectory) + 1,
                        "timestamp": event.timestamp_text,
                        "from_topic": previous_top_topic,
                        "to_topic": top_topic,
                        "from_score": float(
                            distribution.get(previous_top_topic, 0.0)
                        ),
                        "to_score": float(distribution.get(top_topic, 0.0)),
                    }
                )
            previous_top_topic = top_topic
        trajectory.append(
            {
                "event_index": len(trajectory) + 1,
                "event_id": event.event_id,
                "session_id": session_id,
                "timestamp": event.timestamp_text,
                "timestamp_epoch": float(event.timestamp),
                "version_id": event.version_id,
                "action_type": event.action_type,
                "search_term": event.search_term,
                "effective_topic": event.topic,
                "elapsed_seconds": elapsed,
                "increment_factor": increment_factor,
                "raw_increment": raw_increment,
                "increment": increment,
                "topic_half_life_seconds": float(
                    config.topic_half_lives.get(
                        event.topic, config.half_life_seconds
                    )
                ),
                "decay_factor_for_event_topic": float(factors[event.topic]),
                "decay_factors": factors,
                "topic_scores": dict(scores),
                "topic_distribution": distribution,
                "leading_topic": top_topic,
            }
        )
        all_events.append(event)
        last_time = event.timestamp

    distribution = _normalize_scores(scores, canonical_topics)
    (
        dominant_topic,
        dominant_topics,
        runner_up_topic,
        is_tie,
        no_interest,
    ) = _dominant_summary(
        distribution, canonical_topics, dataset.config.tie_threshold
    )

    old_distribution = base_run.distribution
    changed_topics = {
        topic
        for topic in canonical_topics
        if abs(scores.get(topic, 0.0) - base_run.topic_scores.get(topic, 0.0))
        > tolerance
        or abs(
            distribution.get(topic, 0.0)
            - old_distribution.get(topic, 0.0)
        )
        > tolerance
    }
    changed_topics.update(event_topics)

    core_dependency_versions = {
        version_id
        for version_id in dataset.version_order
        if any(
            topic in event_topics
            for topic in dataset.versions[version_id].topic_tags
        )
    }
    core_dependency_versions.update(event.version_id for event in new_events)
    dependency_versions = {
        version_id
        for version_id in dataset.version_order
        if any(
            topic in changed_topics
            for topic in dataset.versions[version_id].topic_tags
        )
    }
    dependency_versions.update(event.version_id for event in new_events)

    base_map = _entry_map(base_run.recommendations)
    raw_entries: list[dict[str, Any]] = []
    for version_id in dataset.version_order:
        if version_id in dependency_versions:
            raw_entries.append(
                score_version_entry(
                    dataset, version_id, distribution, scores
                )
            )
        else:
            raw_entries.append(_with_ranks_removed(base_map[version_id]))
    recommendations = finalize_recommendations(
        raw_entries, base_run.recommendations
    )
    rec_map = _entry_map(recommendations)

    old_ranks = {
        version_id: int(entry["rank"])
        for version_id, entry in base_map.items()
    }
    new_ranks = {
        version_id: int(entry["rank"])
        for version_id, entry in rec_map.items()
    }
    relevant_versions = core_dependency_versions | dependency_versions
    if relevant_versions:
        lower_rank = min(
            min(old_ranks[version_id], new_ranks[version_id])
            for version_id in relevant_versions
        )
        upper_rank = max(
            max(old_ranks[version_id], new_ranks[version_id])
            for version_id in relevant_versions
        )
    else:
        lower_rank = upper_rank = 0

    interval_versions = sorted(
        (
            version_id
            for version_id in dataset.version_order
            if (
                lower_rank <= old_ranks[version_id] <= upper_rank
                or lower_rank <= new_ranks[version_id] <= upper_rank
            )
        ),
        key=lambda version_id: new_ranks[version_id],
    )
    outside_versions = [
        version_id
        for version_id in dataset.version_order
        if version_id not in interval_versions
    ]
    outside_failures: list[dict[str, Any]] = []
    for version_id in outside_versions:
        old_entry = base_map[version_id]
        new_entry = rec_map[version_id]
        score_equal = (
            abs(
                float(old_entry["recommendation_score"])
                - float(new_entry["recommendation_score"])
            )
            <= tolerance
        )
        rank_equal = old_ranks[version_id] == new_ranks[version_id]
        if not (score_equal and rank_equal):
            outside_failures.append(
                {
                    "version_id": version_id,
                    "score_equal": score_equal,
                    "rank_equal": rank_equal,
                    "old_rank": old_ranks[version_id],
                    "new_rank": new_ranks[version_id],
                    "old_score": old_entry["recommendation_score"],
                    "new_score": new_entry["recommendation_score"],
                }
            )

    supporting = _supporting_events(
        all_events, trajectory, dominant_topics
    )
    appended_run = SessionRun(
        session_id=session_id,
        config=config,
        events=all_events,
        trajectory=trajectory,
        topic_scores=scores,
        distribution=distribution,
        final_time=last_time,
        dominant_topic=dominant_topic,
        dominant_topics=dominant_topics,
        runner_up_topic=runner_up_topic,
        is_tie=is_tie,
        no_interest=no_interest,
        supporting_events=supporting,
        recommendations=recommendations,
        crossover_events=crossovers,
        previous_recommendations=list(base_run.previous_recommendations),
        previous_distribution=dict(base_run.previous_distribution),
    )

    rank_changed_versions = {
        version_id
        for version_id in dataset.version_order
        if old_ranks[version_id] != new_ranks[version_id]
    }
    interval_id = (
        f"INC:{session_id}:{','.join(sorted(event_topics))}:"
        f"rank[{lower_rank}-{upper_rank}]"
    )
    dependency_report = {
        "interval_id": interval_id,
        "event_topics": sorted(event_topics),
        "changed_topics": sorted(changed_topics),
        "core_dependency_versions": sorted(
            core_dependency_versions,
            key=lambda item: old_ranks[item],
        ),
        "score_dependency_versions": sorted(
            dependency_versions,
            key=lambda item: old_ranks[item],
        ),
        "rank_interval": [lower_rank, upper_rank],
        "interval_versions": interval_versions,
        "recomputed_score_count": len(dependency_versions),
        "recomputed_rank_count": len(rank_changed_versions),
        "rank_interval_version_count": len(interval_versions),
        "outside_interval_version_count": len(outside_versions),
        "outside_versions": outside_versions,
        "unaffected_verification": {
            "passed": not outside_failures,
            "checked_count": len(outside_versions),
            "score_and_rank_preserved": not outside_failures,
            "failures": outside_failures,
            "statement": (
                "区间外版本得分与名次沿用原值且数值不变"
                if not outside_failures
                else "检测到区间外版本得分或名次发生变化"
            ),
        },
    }

    if full_run is None:
        full_run = run_session(
            dataset,
            session_id,
            events=all_events,
            previous_recommendations=base_run.previous_recommendations,
            previous_distribution=base_run.previous_distribution,
        )
    comparison = compare_incremental_with_full(
        appended_run, full_run, dataset, tolerance=tolerance
    )
    return {
        "run": appended_run,
        "full_run": full_run,
        "added_event_ids": [event.event_id for event in new_events],
        "added_event_count": len(new_events),
        "dependency": dependency_report,
        "full_recompute_comparison": comparison,
    }
