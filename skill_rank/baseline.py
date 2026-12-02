from __future__ import annotations

from collections import defaultdict
from typing import Any, Sequence

from .domain import Settings, SkillObservation
from .ranking import RankedSkill, rank_partition
from .storage import SkillRankStore, StateError

REASON_LABELS = {
    "rank_offset": "名次偏移",
    "tie_rule": "并列规则",
    "window_boundary": "窗口边界",
    "quantile_value": "分位取值",
}


def full_rebuild_rows(
    observations: Sequence[SkillObservation], settings: Settings
) -> dict[str, list[RankedSkill]]:
    if settings.merge_policy == "sum":
        totals: dict[str, dict[str, int]] = defaultdict(dict)
        for item in observations:
            category_totals = totals[item.category]
            category_totals[item.skill_name] = (
                category_totals.get(item.skill_name, 0) + item.heat
            )
    else:
        by_batch: dict[int, dict[str, dict[str, int]]] = defaultdict(
            lambda: defaultdict(dict)
        )
        for item in observations:
            category_totals = by_batch[item.batch_seq][item.category]
            category_totals[item.skill_name] = (
                category_totals.get(item.skill_name, 0) + item.heat
            )
        category_replays: dict[str, list[dict[str, int]]] = defaultdict(list)
        for batch_seq in sorted(by_batch):
            for category, category_totals in by_batch[batch_seq].items():
                category_replays[category].append(category_totals)
        totals = {}
        for category, replays in category_replays.items():
            category_totals: dict[str, int] = {}
            for replay in replays:
                category_totals.update(replay)
            totals[category] = category_totals

    categories = set(settings.categories) | set(totals)
    return {
        category: rank_partition(
            category,
            totals.get(category, {}).items(),
            window_width=settings.window_width,
            quantile=settings.quantile,
        )
        for category in sorted(categories)
    }


def compare_with_full_rebuild(store: SkillRankStore) -> dict[str, Any]:
    pending = store.conn.execute(
        "SELECT batch_seq FROM batches WHERE status = 'processing' ORDER BY batch_seq"
    ).fetchall()
    if pending:
        raise StateError(
            "cannot compare while a batch is incomplete; resume processing first "
            f"(batch_seq={int(pending[0]['batch_seq'])})"
        )
    observations = store.accepted_observations()
    expected = full_rebuild_rows(observations, store.settings)
    actual_categories = set(store.all_partition_categories())
    categories = sorted(set(expected) | actual_categories)
    mismatches: list[dict[str, Any]] = []
    partitions: list[dict[str, Any]] = []

    for category in categories:
        expected_rows = expected.get(category, [])
        actual_rows = store.snapshot_partition(category)
        expected_by_name = {row.skill_name: row for row in expected_rows}
        actual_by_name = {row.skill_name: row for row in actual_rows}
        partition_mismatch_count = 0

        expected_order = [row.skill_name for row in expected_rows]
        actual_order = [row.skill_name for row in actual_rows]
        if expected_order != actual_order:
            for row in expected_rows:
                actual = actual_by_name.get(row.skill_name)
                if actual is None or actual.row_number != row.row_number:
                    reasons = ["rank_offset"]
                    mismatches.append(
                        {
                            "category": category,
                            "skill_name": row.skill_name,
                            "reasons": reasons,
                            "reason_labels": [REASON_LABELS[item] for item in reasons],
                            "details": {
                                "ordered_index": {
                                    "expected": expected_order,
                                    "actual": actual_order,
                                }
                            },
                        }
                    )
                    partition_mismatch_count += 1
                    break

        compared_names = sorted(set(expected_by_name) | set(actual_by_name))
        for skill_name in compared_names:
            expected_row = expected_by_name.get(skill_name)
            actual_row = actual_by_name.get(skill_name)
            reasons: list[str] = []
            details: dict[str, Any] = {}
            if expected_row is None or actual_row is None:
                reasons.append("rank_offset")
                details["presence"] = {
                    "expected": expected_row is not None,
                    "actual": actual_row is not None,
                }
            else:
                rank_fields = {
                    "heat": (expected_row.heat, actual_row.heat),
                    "row_number": (expected_row.row_number, actual_row.row_number),
                    "rank": (expected_row.rank, actual_row.rank),
                }
                tie_fields = {
                    "tie_start": (expected_row.tie_start, actual_row.tie_start),
                    "tie_size": (expected_row.tie_size, actual_row.tie_size),
                    "tie_ordinal": (expected_row.tie_ordinal, actual_row.tie_ordinal),
                }
                rank_difference = any(left != right for left, right in rank_fields.values())
                tie_difference = any(left != right for left, right in tie_fields.values())
                if rank_difference:
                    reasons.append(
                        "tie_rule"
                        if tie_difference
                        or expected_row.tie_size > 1
                        or actual_row.tie_size > 1
                        else "rank_offset"
                    )
                if tie_difference and "tie_rule" not in reasons:
                    reasons.append("tie_rule")
                if rank_difference or tie_difference:
                    details["ranking"] = {
                        key: {"expected": pair[0], "actual": pair[1]}
                        for key, pair in {**rank_fields, **tie_fields}.items()
                    }

                window_fields = {
                    "window_start": (expected_row.window_start, actual_row.window_start),
                    "window_end": (expected_row.window_end, actual_row.window_end),
                    "window_size": (expected_row.window_size, actual_row.window_size),
                    "is_tail_window": (
                        expected_row.is_tail_window,
                        actual_row.is_tail_window,
                    ),
                }
                if any(left != right for left, right in window_fields.values()):
                    reasons.append("window_boundary")
                    details["window_boundary"] = {
                        key: {"expected": pair[0], "actual": pair[1]}
                        for key, pair in window_fields.items()
                    }
                if abs(expected_row.window_quantile - actual_row.window_quantile) > 1e-12:
                    reasons.append("quantile_value")
                    details["window_quantile"] = {
                        "expected": expected_row.window_quantile,
                        "actual": actual_row.window_quantile,
                    }

            if reasons:
                mismatches.append(
                    {
                        "category": category,
                        "skill_name": skill_name,
                        "reasons": reasons,
                        "reason_labels": [REASON_LABELS[item] for item in reasons],
                        "details": details,
                    }
                )
                partition_mismatch_count += 1

        partitions.append(
            {
                "category": category,
                "consistent": partition_mismatch_count == 0,
                "expected_size": len(expected_rows),
                "actual_size": len(actual_rows),
                "mismatch_count": partition_mismatch_count,
            }
        )

    checked_skills = sum(item["expected_size"] for item in partitions)
    return {
        "consistent": not mismatches,
        "watermark_seq": store.watermark_seq(),
        "watermark_time": store.watermark_time(),
        "window_width": store.settings.window_width,
        "quantile": store.settings.quantile,
        "reason_labels": REASON_LABELS,
        "checked_partition_count": len(partitions),
        "checked_skill_count": checked_skills,
        "mismatch_count": len(mismatches),
        "partitions": partitions,
        "mismatches": mismatches,
    }
