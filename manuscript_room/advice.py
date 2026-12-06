from __future__ import annotations

from typing import Any

from .engine import SessionRun
from .models import LoadedDataset


def _entry_map(run: SessionRun) -> dict[str, dict[str, Any]]:
    return {item["version_id"]: item for item in run.recommendations}


def _retained_topics(
    entry: dict[str, Any], run: SessionRun, threshold: float
) -> list[dict[str, Any]]:
    retained = []
    for item in entry["version_interest"]:
        topic = item["topic"]
        normalized = float(run.distribution.get(topic, 0.0))
        raw = float(run.topic_scores.get(topic, 0.0))
        if normalized >= threshold and raw > 0.0:
            retained.append(
                {
                    "topic": topic,
                    "raw_score": raw,
                    "normalized_interest": normalized,
                    "reason": "主题仍有当前会话兴趣支撑",
                }
            )
    if retained:
        return retained
    return [
        {
            "topic": item["topic"],
            "raw_score": float(run.topic_scores.get(item["topic"], 0.0)),
            "normalized_interest": float(
                run.distribution.get(item["topic"], 0.0)
            ),
            "reason": "主题得分已低于保留阈值",
        }
        for item in entry["version_interest"]
        if float(run.topic_scores.get(item["topic"], 0.0)) > 0.0
    ]


def build_batch_advice(
    dataset: LoadedDataset,
    runs: dict[str, SessionRun],
) -> list[dict[str, Any]]:
    advice: list[dict[str, Any]] = []
    top_n = dataset.config.top_n
    for session_id, run in runs.items():
        compare_id = run.config.compare_to_session_id
        if not compare_id or compare_id not in runs:
            continue
        previous = runs[compare_id]
        previous_map = _entry_map(previous)
        current_map = _entry_map(run)
        previous_top = {
            item["version_id"]
            for item in previous.recommendations
            if item["rank"] <= top_n
        }
        current_top = {
            item["version_id"]
            for item in run.recommendations
            if item["rank"] <= top_n
        }
        removed = sorted(
            previous_top - current_top,
            key=lambda version_id: previous_map[version_id]["rank"],
        )
        entered = sorted(
            current_top - previous_top,
            key=lambda version_id: current_map[version_id]["rank"],
        )
        category_lists: dict[str, list[dict[str, Any]]] = {
            "decay_drop": [],
            "new_topic_rise": [],
            "similarity_change": [],
        }
        dominant_changed = (
            previous.dominant_topics != run.dominant_topics
        )

        for version_id in removed:
            before = previous_map[version_id]
            after = current_map[version_id]
            previous_rank = int(before["rank"])
            current_rank = int(after["rank"])
            position_change = current_rank - previous_rank
            score_before = float(before["recommendation_score"])
            score_after = float(after["recommendation_score"])
            interest_before = float(before["interest_contribution"])
            interest_after = float(after["interest_contribution"])
            similarity_before = float(before["similarity_contribution"])
            similarity_after = float(after["similarity_contribution"])
            interest_delta = interest_after - interest_before
            similarity_delta = similarity_after - similarity_before
            driver = after["rank_basis"]["primary_driver"]
            epsilon = 1e-12
            if (
                driver == "interest_decay"
                or interest_delta < -abs(similarity_delta) - epsilon
            ):
                category = "decay_drop"
                explanation = (
                    "旧主题绝对兴趣随半衰期下降，兴趣分量降幅大于相似度分量变化。"
                )
            elif (
                driver == "similarity_change"
                or abs(similarity_delta) > abs(interest_delta) + epsilon
            ):
                category = "similarity_change"
                explanation = (
                    "版本标签与会话兴趣分布的相似度分量变化是主要降位来源。"
                )
            elif dominant_changed or entered:
                category = "new_topic_rise"
                explanation = (
                    "新主题版本上位，挤占旧版本的前列位置。"
                )
            else:
                category = "decay_drop"
                explanation = (
                    "建议保留旧主题标签，但本批次兴趣保障已减弱。"
                )
            item = {
                "version_id": version_id,
                "previous_rank": previous_rank,
                "current_rank": current_rank,
                "rank_position_change": position_change,
                "rank_change_direction": (
                    "down" if position_change > 0 else "up"
                ),
                "score_before": score_before,
                "score_after": score_after,
                "score_delta": float(score_after - score_before),
                "interest_contribution_before": interest_before,
                "interest_contribution_after": interest_after,
                "interest_delta": interest_delta,
                "similarity_contribution_before": similarity_before,
                "similarity_contribution_after": similarity_after,
                "similarity_delta": similarity_delta,
                "raw_topic_scores_after": {
                    topic: float(run.topic_scores.get(topic, 0.0))
                    for topic in after["topic_tags"]
                },
                "raw_topic_scores_before": {
                    topic: float(previous.topic_scores.get(topic, 0.0))
                    for topic in after["topic_tags"]
                },
                "normalized_interest_before": {
                    topic: float(previous.distribution.get(topic, 0.0))
                    for topic in after["topic_tags"]
                },
                "normalized_interest_after": {
                    topic: float(run.distribution.get(topic, 0.0))
                    for topic in after["topic_tags"]
                },
                "retained_topics": _retained_topics(
                    after,
                    run,
                    dataset.config.retained_topic_threshold,
                ),
                "primary_driver": driver,
                "category_reason": explanation,
            }
            category_lists[category].append(item)

        entered_items = [
            {
                "version_id": version_id,
                "previous_rank": int(previous_map[version_id]["rank"]),
                "current_rank": int(current_map[version_id]["rank"]),
                "rank_position_change": int(
                    current_map[version_id]["rank"]
                    - previous_map[version_id]["rank"]
                ),
                "score_before": float(
                    previous_map[version_id]["recommendation_score"]
                ),
                "score_after": float(
                    current_map[version_id]["recommendation_score"]
                ),
                "topic_tags": current_map[version_id]["topic_tags"],
                "rank_basis": current_map[version_id]["rank_basis"],
            }
            for version_id in entered
        ]
        for entered_item in entered_items:
            version_id = entered_item["version_id"]
            before = previous_map[version_id]
            after = current_map[version_id]
            interest_before = float(before["interest_contribution"])
            interest_after = float(after["interest_contribution"])
            similarity_before = float(before["similarity_contribution"])
            similarity_after = float(after["similarity_contribution"])
            interest_delta = interest_after - interest_before
            similarity_delta = similarity_after - similarity_before
            intersects_new_topic = any(
                topic in run.dominant_topics
                for topic in after["topic_tags"]
            )
            if dominant_changed and intersects_new_topic:
                category_lists["new_topic_rise"].append(
                    {
                        "version_id": version_id,
                        "previous_rank": int(before["rank"]),
                        "current_rank": int(after["rank"]),
                        "rank_position_change": int(
                            after["rank"] - before["rank"]
                        ),
                        "rank_change_direction": "up",
                        "score_before": float(
                            before["recommendation_score"]
                        ),
                        "score_after": float(
                            after["recommendation_score"]
                        ),
                        "score_delta": float(
                            after["recommendation_score"]
                            - before["recommendation_score"]
                        ),
                        "interest_contribution_before": interest_before,
                        "interest_contribution_after": interest_after,
                        "interest_delta": interest_delta,
                        "similarity_contribution_before": similarity_before,
                        "similarity_contribution_after": similarity_after,
                        "similarity_delta": similarity_delta,
                        "raw_topic_scores_after": {
                            topic: float(run.topic_scores.get(topic, 0.0))
                            for topic in after["topic_tags"]
                        },
                        "raw_topic_scores_before": {
                            topic: float(
                                previous.topic_scores.get(topic, 0.0)
                            )
                            for topic in after["topic_tags"]
                        },
                        "normalized_interest_before": {
                            topic: float(
                                previous.distribution.get(topic, 0.0)
                            )
                            for topic in after["topic_tags"]
                        },
                        "normalized_interest_after": {
                            topic: float(
                                run.distribution.get(topic, 0.0)
                            )
                            for topic in after["topic_tags"]
                        },
                        "retained_topics": _retained_topics(
                            after,
                            run,
                            dataset.config.retained_topic_threshold,
                        ),
                        "primary_driver": "new_topic_rise",
                        "category_reason": (
                            "版本携带本批次新主导主题标签并升入推荐前列。"
                        ),
                    }
                )

        classified_ids = {
            item["version_id"]
            for category in category_lists.values()
            for item in category
        }
        for version_id in dataset.version_order:
            if version_id in classified_ids:
                continue
            before = previous_map[version_id]
            after = current_map[version_id]
            if int(before["rank"]) == int(after["rank"]):
                continue
            interest_delta = float(
                after["interest_contribution"]
                - before["interest_contribution"]
            )
            similarity_delta = float(
                after["similarity_contribution"]
                - before["similarity_contribution"]
            )
            if abs(similarity_delta) <= abs(interest_delta) + 1e-12:
                continue
            if abs(similarity_delta) <= 1e-12:
                continue
            category_lists["similarity_change"].append(
                {
                    "version_id": version_id,
                    "previous_rank": int(before["rank"]),
                    "current_rank": int(after["rank"]),
                    "rank_position_change": int(
                        after["rank"] - before["rank"]
                    ),
                    "rank_change_direction": (
                        "down"
                        if int(after["rank"]) > int(before["rank"])
                        else "up"
                    ),
                    "score_before": float(
                        before["recommendation_score"]
                    ),
                    "score_after": float(
                        after["recommendation_score"]
                    ),
                    "score_delta": float(
                        after["recommendation_score"]
                        - before["recommendation_score"]
                    ),
                    "interest_contribution_before": float(
                        before["interest_contribution"]
                    ),
                    "interest_contribution_after": float(
                        after["interest_contribution"]
                    ),
                    "interest_delta": interest_delta,
                    "similarity_contribution_before": float(
                        before["similarity_contribution"]
                    ),
                    "similarity_contribution_after": float(
                        after["similarity_contribution"]
                    ),
                    "similarity_delta": similarity_delta,
                    "raw_topic_scores_after": {
                        topic: float(run.topic_scores.get(topic, 0.0))
                        for topic in after["topic_tags"]
                    },
                    "raw_topic_scores_before": {
                        topic: float(
                            previous.topic_scores.get(topic, 0.0)
                        )
                        for topic in after["topic_tags"]
                    },
                    "normalized_interest_before": {
                        topic: float(
                            previous.distribution.get(topic, 0.0)
                        )
                        for topic in after["topic_tags"]
                    },
                    "normalized_interest_after": {
                        topic: float(
                            run.distribution.get(topic, 0.0)
                        )
                        for topic in after["topic_tags"]
                    },
                    "retained_topics": _retained_topics(
                        after,
                        run,
                        dataset.config.retained_topic_threshold,
                    ),
                    "primary_driver": "similarity_change",
                    "category_reason": (
                        "版本标签与会话兴趣分布的相似度分量变化幅度"
                        "大于兴趣分量变化。"
                    ),
                }
            )

        factors: list[tuple[float, str, str]] = []
        if dominant_changed and entered_items:
            factors.append(
                (
                    float(len(category_lists["new_topic_rise"]) + 1),
                    "new_topic_rise",
                    "主导主题发生切换且新主题版本进入前列",
                )
            )
        if category_lists["decay_drop"]:
            factors.append(
                (
                    float(len(category_lists["decay_drop"]))
                    * 1.05,
                    "decay_drop",
                    "旧主题兴趣绝对得分下降，导致版本跌出前列",
                )
            )
        if category_lists["similarity_change"]:
            factors.append(
                (
                    float(len(category_lists["similarity_change"])) * 0.95,
                    "similarity_change",
                    "标签相似度分量变化影响整理顺序",
                )
            )
        if factors:
            _, dominant_factor, factor_explanation = max(
                factors, key=lambda item: item[0]
            )
        elif previous.recommendations != run.recommendations:
            dominant_factor = "similarity_change"
            factor_explanation = "名次有变化，但未达到新主题或明显衰减阈值。"
        else:
            dominant_factor = "stable"
            factor_explanation = "两批前列顺序与得分未发生实质变化。"

        advice.append(
            {
                "session_id": session_id,
                "previous_session_id": compare_id,
                "top_n": top_n,
                "previous_dominant_topics": list(previous.dominant_topics),
                "current_dominant_topics": list(run.dominant_topics),
                "dominant_topic_changed": dominant_changed,
                "top_order_before": [
                    item["version_id"]
                    for item in previous.recommendations
                    if item["rank"] <= top_n
                ],
                "top_order_after": [
                    item["version_id"]
                    for item in run.recommendations
                    if item["rank"] <= top_n
                ],
                "removed_from_front": removed,
                "entered_front": entered_items,
                "decay_drop": category_lists["decay_drop"],
                "new_topic_rise": category_lists["new_topic_rise"],
                "similarity_change": category_lists["similarity_change"],
                "cross_batch_dominant_factor": dominant_factor,
                "cross_batch_explanation": factor_explanation,
                "editorial_recommendation": (
                    "下一批优先整理 "
                    + "、".join(
                        item["version_id"] for item in run.recommendations[:top_n]
                    )
                    + "；旧版本仅在仍有保留主题支撑时作为备选。"
                ),
            }
        )
    return advice
