from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Any, Iterable

import numpy as np

from .models import (
    EditEvent,
    KernelConfig,
    LoadedDataset,
    SessionConfig,
    VersionMetadata,
)


@dataclass(slots=True)
class SessionRun:
    session_id: str
    config: SessionConfig
    events: list[EditEvent]
    trajectory: list[dict[str, Any]]
    topic_scores: dict[str, float]
    distribution: dict[str, float]
    final_time: float
    dominant_topic: str | None
    dominant_topics: list[str]
    runner_up_topic: str | None
    is_tie: bool
    no_interest: bool
    supporting_events: list[dict[str, Any]]
    recommendations: list[dict[str, Any]]
    crossover_events: list[dict[str, Any]] = field(default_factory=list)
    previous_recommendations: list[dict[str, Any]] = field(default_factory=list)
    previous_distribution: dict[str, float] = field(default_factory=dict)

    @property
    def top_version_ids(self) -> list[str]:
        return [item["version_id"] for item in self.recommendations]

    def recommendation_map(self) -> dict[str, dict[str, Any]]:
        return {item["version_id"]: item for item in self.recommendations}

    def snapshot_payload(self) -> dict[str, Any]:
        return {
            "session_id": self.session_id,
            "final_time": self.final_time,
            "event_count": len(self.events),
            "event_ids": [event.event_id for event in self.events],
            "topic_scores": dict(self.topic_scores),
            "interest_distribution": dict(self.distribution),
            "dominant_topic": self.dominant_topic,
            "dominant_topics": list(self.dominant_topics),
            "runner_up_topic": self.runner_up_topic,
            "is_tie": self.is_tie,
            "no_interest": self.no_interest,
            "recommendations": list(self.recommendations),
        }


def decay_factor(elapsed_seconds: float, half_life_seconds: float) -> float:
    if elapsed_seconds <= 0:
        return 1.0
    return float(math.pow(0.5, elapsed_seconds / half_life_seconds))


def interval_increment_factor(elapsed_seconds: float, tau_seconds: float) -> float:
    if elapsed_seconds <= 0:
        return 1.0
    return float(tau_seconds / (tau_seconds + elapsed_seconds))


def _ordered_topics(dataset: LoadedDataset) -> list[str]:
    return list(dataset.canonical_topics)


def _normalize_scores(
    scores: dict[str, float], topics: Iterable[str]
) -> dict[str, float]:
    total = float(sum(max(0.0, scores.get(topic, 0.0)) for topic in topics))
    if total <= 0:
        return {topic: 0.0 for topic in topics}
    return {
        topic: float(max(0.0, scores.get(topic, 0.0)) / total)
        for topic in topics
    }


def _topic_ordering(
    distribution: dict[str, float], topics: list[str]
) -> list[str]:
    return sorted(
        topics,
        key=lambda topic: (-distribution.get(topic, 0.0), topic),
    )


def _dominant_summary(
    distribution: dict[str, float], topics: list[str], tie_threshold: float
) -> tuple[str | None, list[str], str | None, bool, bool]:
    ordered = _topic_ordering(distribution, topics)
    positive = [topic for topic in ordered if distribution.get(topic, 0.0) > 0.0]
    if not positive:
        return None, [], None, False, True
    top = positive[0]
    if len(positive) == 1:
        return top, [top], None, False, False
    second = positive[1]
    gap = float(distribution[top] - distribution[second])
    if gap < tie_threshold:
        return None, [top, second], second, True, False
    return top, [top], second, False, False


def _component_scores(
    version: VersionMetadata,
    distribution: dict[str, float],
    config: KernelConfig,
) -> dict[str, Any]:
    tag_values = np.asarray(
        [max(0.0, float(distribution.get(tag, 0.0))) for tag in version.topic_tags],
        dtype=np.float64,
    )
    if tag_values.size == 0:
        interest = 0.0
        similarity = 0.0
    else:
        interest = float(np.mean(tag_values))
        norm = float(np.linalg.norm(tag_values))
        if norm <= 0.0:
            similarity = 0.0
        else:
            uniform = np.full(tag_values.shape, 1.0 / math.sqrt(tag_values.size))
            similarity = float(np.dot(tag_values, uniform) / norm)

    interest_contribution = float(
        config.recommendation_interest_weight * interest
    )
    similarity_contribution = float(
        config.recommendation_similarity_weight * similarity
    )
    return {
        "topic_interest_score": interest,
        "similarity_score": similarity,
        "interest_contribution": interest_contribution,
        "similarity_contribution": similarity_contribution,
        "recommendation_score": float(
            interest_contribution + similarity_contribution
        ),
        "tag_values": tag_values,
    }


def _driver_and_explanation(
    rank_change: int | None,
    score_delta: float,
    interest_delta: float,
    similarity_delta: float,
) -> tuple[str, str]:
    epsilon = 1e-12
    if rank_change is None:
        return (
            "initial_baseline",
            "首个批次基线，尚无可对照的上一批次名次。",
        )
    if rank_change > 0:
        if interest_delta > similarity_delta + epsilon:
            return (
                "interest_rise",
                f"兴趣上升：兴趣分量变化 {interest_delta:+.6f}，是本次升位的主要来源。",
            )
        if similarity_delta > interest_delta + epsilon:
            return (
                "similarity_close",
                f"相似度接近：相似度分量变化 {similarity_delta:+.6f}，是本次升位的主要来源。",
            )
        return (
            "peer_displacement",
            f"同侪让位：自身总分变化 {score_delta:+.6f}，主要因其他版本名次变化而上升。",
        )
    if rank_change < 0:
        if interest_delta < similarity_delta - epsilon:
            return (
                "interest_decay",
                f"兴趣衰减：兴趣分量变化 {interest_delta:+.6f}，是本次降位的主要来源。",
            )
        if similarity_delta < interest_delta - epsilon:
            return (
                "similarity_change",
                f"相似度变化：相似度分量变化 {similarity_delta:+.6f}，是本次降位的主要来源。",
            )
        return (
            "peer_pressure",
            f"同侪挤压：自身总分变化 {score_delta:+.6f}，主要因其他版本升位而下降。",
        )
    if interest_delta > similarity_delta + epsilon:
        return (
            "interest_rise",
            f"名次未变，但兴趣分量上升 {interest_delta:+.6f}。",
        )
    if similarity_delta > interest_delta + epsilon:
        return (
            "similarity_close",
            f"名次未变，但相似度分量上升 {similarity_delta:+.6f}。",
        )
    if interest_delta < similarity_delta - epsilon:
        return (
            "interest_decay",
            f"名次未变，但兴趣分量下降 {interest_delta:+.6f}，已接近降位边缘。",
        )
    return "stable", "名次与得分分量均基本稳定。"


def score_version_entry(
    dataset: LoadedDataset,
    version_id: str,
    distribution: dict[str, float],
    topic_scores: dict[str, float],
) -> dict[str, Any]:
    version = dataset.versions[version_id]
    components = _component_scores(version, distribution, dataset.config)
    tag_values = components.pop("tag_values")
    version_interest = []
    for topic, value in zip(version.topic_tags, tag_values):
        raw_score = float(topic_scores.get(topic, value))
        version_interest.append(
            {
                "topic": topic,
                "normalized_interest": float(value),
                "version_tag_share": float(
                    value / max(1e-15, float(np.sum(tag_values)))
                )
                if tag_values.size
                else 0.0,
                "raw_topic_score": raw_score,
            }
        )
    return {
        "version_id": version_id,
        "topic_tags": list(version.topic_tags),
        "manuscript_year": version.manuscript_year,
        "page_count": version.page_count,
        **components,
        "version_interest": version_interest,
    }


def finalize_recommendations(
    raw_entries: list[dict[str, Any]],
    previous_recommendations: list[dict[str, Any]] | None = None,
) -> list[dict[str, Any]]:
    previous_map = {
        item["version_id"]: item
        for item in (previous_recommendations or [])
    }

    interest_ordered = sorted(
        raw_entries,
        key=lambda item: -item["interest_contribution"],
    )
    similarity_ordered = sorted(
        raw_entries,
        key=lambda item: -item["similarity_contribution"],
    )
    interest_rank = {
        entry["version_id"]: rank
        for rank, entry in enumerate(interest_ordered, start=1)
    }
    similarity_rank = {
        entry["version_id"]: rank
        for rank, entry in enumerate(similarity_ordered, start=1)
    }

    ordered = sorted(raw_entries, key=lambda item: -item["recommendation_score"])
    recommendations: list[dict[str, Any]] = []
    for rank, entry in enumerate(ordered, start=1):
        previous = previous_map.get(entry["version_id"])
        if previous is None:
            rank_change = None
            previous_rank = None
            previous_score = None
            interest_delta = None
            similarity_delta = None
            score_delta = None
        else:
            previous_rank = int(previous["rank"])
            rank_change = previous_rank - rank
            previous_score = float(previous["recommendation_score"])
            score_delta = float(
                entry["recommendation_score"] - previous_score
            )
            interest_delta = float(
                entry["interest_contribution"]
                - previous["interest_contribution"]
            )
            similarity_delta = float(
                entry["similarity_contribution"]
                - previous["similarity_contribution"]
            )

        if rank_change is None:
            primary_driver, explanation = _driver_and_explanation(
                None, 0.0, 0.0, 0.0
            )
        else:
            primary_driver, explanation = _driver_and_explanation(
                rank_change,
                float(score_delta),
                float(interest_delta),
                float(similarity_delta),
            )
        recommendations.append(
            {
                "rank": rank,
                "rank_scope": "all_versions",
                "version_id": entry["version_id"],
                "topic_tags": entry["topic_tags"],
                "recommendation_score": entry["recommendation_score"],
                "topic_interest_score": entry["topic_interest_score"],
                "similarity_score": entry["similarity_score"],
                "interest_contribution": entry["interest_contribution"],
                "similarity_contribution": entry["similarity_contribution"],
                "interest_component_rank": interest_rank[entry["version_id"]],
                "similarity_component_rank": similarity_rank[entry["version_id"]],
                "version_interest": entry["version_interest"],
                "rank_basis": {
                    "previous_rank": previous_rank,
                    "rank_change": rank_change,
                    "previous_score": previous_score,
                    "score_delta": score_delta,
                    "interest_component_delta": interest_delta,
                    "similarity_component_delta": similarity_delta,
                    "primary_driver": primary_driver,
                    "explanation": explanation,
                },
            }
        )
    return recommendations


def recommend_versions(
    dataset: LoadedDataset,
    distribution: dict[str, float],
    previous_recommendations: list[dict[str, Any]] | None = None,
    topic_scores: dict[str, float] | None = None,
) -> list[dict[str, Any]]:
    raw_entries = [
        score_version_entry(
            dataset,
            version_id,
            distribution,
            topic_scores or {},
        )
        for version_id in dataset.version_order
    ]
    return finalize_recommendations(raw_entries, previous_recommendations)


def _supporting_events(
    events: list[EditEvent],
    trajectory: list[dict[str, Any]],
    dominant_topics: list[str],
) -> list[dict[str, Any]]:
    support: list[dict[str, Any]] = []
    for event, step in zip(events, trajectory):
        if event.topic not in dominant_topics:
            continue
        support.append(
            {
                "supports_topic": event.topic,
                "event_id": event.event_id,
                "timestamp": event.timestamp_text,
                "version_id": event.version_id,
                "action_type": event.action_type,
                "search_term": event.search_term,
                "elapsed_seconds": step["elapsed_seconds"],
                "increment_factor": step["increment_factor"],
                "contribution_increment": step["increment"],
                "topic_score_after": step["topic_scores"][event.topic],
            }
        )
    return support


def run_session(
    dataset: LoadedDataset,
    session_id: str,
    *,
    events: list[EditEvent] | None = None,
    previous_recommendations: list[dict[str, Any]] | None = None,
    previous_distribution: dict[str, float] | None = None,
) -> SessionRun:
    config = dataset.sessions[session_id]
    canonical_topics = _ordered_topics(dataset)
    session_events = (
        list(events)
        if events is not None
        else list(dataset.events_by_session.get(session_id, []))
    )
    scores = {
        topic: float(config.initial_weights.get(topic, 0.0))
        for topic in canonical_topics
    }
    if session_events:
        start_time = (
            config.started_at
            if config.started_at is not None
            else session_events[0].timestamp
        )
    else:
        start_time = (
            config.started_at
            if config.started_at is not None
            else 0.0
        )

    previous_timestamp = start_time
    trajectory: list[dict[str, Any]] = []
    crossover_events: list[dict[str, Any]] = []
    previous_top_topic: str | None = None

    for event_index, event in enumerate(session_events, start=1):
        elapsed = float(event.timestamp - previous_timestamp)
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
        distribution = _normalize_scores(scores, canonical_topics)
        ordered_topics = _topic_ordering(distribution, canonical_topics)
        top_topic = (
            ordered_topics[0]
            if ordered_topics
            and distribution.get(ordered_topics[0], 0.0) > 0.0
            else None
        )
        if previous_top_topic != top_topic and top_topic is not None:
            if previous_top_topic is not None:
                crossover_events.append(
                    {
                        "event_id": event.event_id,
                        "event_index": event_index,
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

        step = {
            "event_index": event_index,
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
        trajectory.append(step)
        previous_timestamp = event.timestamp

    final_time = (
        session_events[-1].timestamp
        if session_events
        else float(start_time)
    )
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
    supporting = _supporting_events(
        session_events, trajectory, dominant_topics
    )
    recommendations = recommend_versions(
        dataset, distribution, previous_recommendations, topic_scores=scores
    )

    run = SessionRun(
        session_id=session_id,
        config=config,
        events=session_events,
        trajectory=trajectory,
        topic_scores=scores,
        distribution=distribution,
        final_time=final_time,
        dominant_topic=dominant_topic,
        dominant_topics=dominant_topics,
        runner_up_topic=runner_up_topic,
        is_tie=is_tie,
        no_interest=no_interest,
        supporting_events=supporting,
        recommendations=recommendations,
        crossover_events=crossover_events,
        previous_recommendations=list(previous_recommendations or []),
        previous_distribution=dict(previous_distribution or {}),
    )
    return run


def evaluate_dataset(dataset: LoadedDataset) -> dict[str, SessionRun]:
    runs: dict[str, SessionRun] = {}
    for session_id in dataset.sessions:
        config = dataset.sessions[session_id]
        previous_recommendations: list[dict[str, Any]] | None = None
        previous_distribution: dict[str, float] | None = None
        compare_id = config.compare_to_session_id
        if compare_id and compare_id in runs:
            previous_recommendations = runs[compare_id].recommendations
            previous_distribution = runs[compare_id].distribution
        elif not compare_id and runs:
            previous_run = next(reversed(runs.values()))
            previous_recommendations = previous_run.recommendations
            previous_distribution = previous_run.distribution
        runs[session_id] = run_session(
            dataset,
            session_id,
            previous_recommendations=previous_recommendations,
            previous_distribution=previous_distribution,
        )
    return runs


def truth_check(
    run: SessionRun, truth: dict[str, Any], dataset: LoadedDataset
) -> dict[str, Any]:
    checks: list[dict[str, Any]] = []
    expected_dominants = truth.get("dominant_topics")
    if isinstance(expected_dominants, list):
        expected = [str(item) for item in expected_dominants]
        actual = list(run.dominant_topics)
        checks.append(
            {
                "check": "dominant_topics",
                "passed": expected == actual,
                "expected": expected,
                "actual": actual,
            }
        )
    expected_top = truth.get("top_version_ids")
    if isinstance(expected_top, list):
        expected_ids = [str(item) for item in expected_top]
        actual_ids = [
            item["version_id"]
            for item in run.recommendations[: len(expected_ids)]
        ]
        checks.append(
            {
                "check": "top_version_ids",
                "passed": expected_ids == actual_ids,
                "expected": expected_ids,
                "actual": actual_ids,
            }
        )
    expected_first = truth.get("first_version_id")
    if expected_first is not None:
        actual_first = (
            run.recommendations[0]["version_id"]
            if run.recommendations
            else None
        )
        checks.append(
            {
                "check": "first_version_id",
                "passed": str(expected_first) == actual_first,
                "expected": str(expected_first),
                "actual": actual_first,
            }
        )
    expected_crossover = truth.get("crossover_to_topic")
    if expected_crossover is not None:
        crossovers = run.crossover_events
        actual_targets = [
            item["to_topic"]
            for item in crossovers
        ]
        checks.append(
            {
                "check": "crossover_to_topic",
                "passed": str(expected_crossover) in actual_targets,
                "expected": str(expected_crossover),
                "actual": actual_targets,
            }
        )
    return {
        "passed": all(item["passed"] for item in checks) if checks else True,
        "truth_source": "generator_embedded",
        "checks": checks,
    }


def half_life_monotonicity_check(
    dataset: LoadedDataset,
    *,
    short_half_life: float = 300.0,
    long_half_life: float = 1200.0,
    elapsed_seconds: float = 600.0,
) -> dict[str, Any]:
    short_factor = decay_factor(elapsed_seconds, short_half_life)
    long_factor = decay_factor(elapsed_seconds, long_half_life)
    short_remaining = float(1.0 * short_factor + 0.0)
    long_remaining = float(1.0 * long_factor + 0.0)
    return {
        "passed": (
            short_factor < long_factor
            and short_remaining < long_remaining
        ),
        "elapsed_seconds": elapsed_seconds,
        "short_half_life_seconds": short_half_life,
        "long_half_life_seconds": long_half_life,
        "short_decay_factor": short_factor,
        "long_decay_factor": long_factor,
        "short_remaining_score": short_remaining,
        "long_remaining_score": long_remaining,
        "relation": "larger_half_life_implies_slower_decay",
    }
