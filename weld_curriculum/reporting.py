from __future__ import annotations

import csv
import json
import math
import sqlite3
from collections import defaultdict
from pathlib import Path
from typing import Any, Sequence

from .config import CLASS_NAMES, RoundConfig
from .errors import BusinessError


def _wilson_interval(correct: int, total: int, z: float = 1.959963984540054) -> list[float]:
    if total <= 0:
        return [0.0, 0.0]
    p = correct / total
    denominator = 1.0 + z * z / total
    centre = (p + z * z / (2.0 * total)) / denominator
    half = (
        z
        * math.sqrt((p * (1.0 - p) + z * z / (4.0 * total)) / total)
        / denominator
    )
    return [max(0.0, centre - half), min(1.0, centre + half)]


def _mcnemar_exact(b: int, c: int) -> float:
    discordant = b + c
    if discordant == 0:
        return 1.0
    tail = sum(
        math.comb(discordant, index)
        for index in range(min(b, c) + 1)
    ) / (2.0**discordant)
    return min(1.0, 2.0 * tail)


def build_hard_subset_comparison(
    connection: sqlite3.Connection,
    samples: Sequence[dict[str, Any]],
    *,
    curriculum_strategy: str = "curriculum",
    control_strategy: str = "control",
) -> dict[str, Any]:
    hard_samples = [sample for sample in samples if sample["bucket"] == "hard"]
    if not hard_samples:
        raise BusinessError(
            "E_HARD_SUBSET_EMPTY",
            "bucket",
            "no hard-bucket samples are available for comparison",
        )
    curricula = connection.execute(
        """
        SELECT sample_id, round_no, predicted_label, correct, loss
        FROM sample_round_metrics
        WHERE strategy = ?
        ORDER BY sample_id, round_no
        """,
        (curriculum_strategy,),
    ).fetchall()
    controls = connection.execute(
        """
        SELECT sample_id, round_no, predicted_label, correct, loss
        FROM sample_round_metrics
        WHERE strategy = ?
        ORDER BY sample_id, round_no
        """,
        (control_strategy,),
    ).fetchall()
    final_rounds = connection.execute(
        """
        SELECT strategy, MAX(round_no) AS final_round
        FROM round_metrics
        WHERE strategy IN (?, ?)
        GROUP BY strategy
        """,
        (curriculum_strategy, control_strategy),
    ).fetchall()
    final_round_map = {row["strategy"]: row["final_round"] for row in final_rounds}
    curriculum_final = {
        row["sample_id"]: row
        for row in curricula
        if row["round_no"] == final_round_map.get(curriculum_strategy)
    }
    control_final = {
        row["sample_id"]: row
        for row in controls
        if row["round_no"] == final_round_map.get(control_strategy)
    }
    unknown = [
        sample["sample_id"]
        for sample in hard_samples
        if sample["sample_id"] not in curriculum_final
        or sample["sample_id"] not in control_final
    ]
    if unknown:
        raise BusinessError(
            "E_HARD_COMPARISON_TRACE_MISSING",
            "sample_id",
            "final-round sample trace is missing for hard-subset comparison",
            sample_id=unknown[0],
            details={"missing_count": len(unknown), "missing_sample_ids": unknown},
        )

    by_class: dict[str, dict[str, Any]] = {}
    total_curr = 0
    total_ctrl = 0
    for class_name in CLASS_NAMES:
        members = [
            sample for sample in hard_samples if sample["label"] == class_name
        ]
        if not members:
            by_class[class_name] = {
                "hard_sample_count": 0,
                "curriculum_correct": 0,
                "control_correct": 0,
                "curriculum_recall": 0.0,
                "control_recall": 0.0,
                "recall_difference_curriculum_minus_control": 0.0,
                "curriculum_wilson_95": [0.0, 0.0],
                "control_wilson_95": [0.0, 0.0],
                "discordant_curriculum_only_correct": 0,
                "discordant_control_only_correct": 0,
                "mcnemar_exact_p": 1.0,
            }
            continue
        curr_correct = sum(
            int(curriculum_final[sample["sample_id"]]["correct"]) for sample in members
        )
        ctrl_correct = sum(
            int(control_final[sample["sample_id"]]["correct"]) for sample in members
        )
        curr_only = sum(
            1
            for sample in members
            if int(curriculum_final[sample["sample_id"]]["correct"]) == 1
            and int(control_final[sample["sample_id"]]["correct"]) == 0
        )
        ctrl_only = sum(
            1
            for sample in members
            if int(curriculum_final[sample["sample_id"]]["correct"]) == 0
            and int(control_final[sample["sample_id"]]["correct"]) == 1
        )
        count = len(members)
        curr_recall = curr_correct / count
        ctrl_recall = ctrl_correct / count
        by_class[class_name] = {
            "hard_sample_count": count,
            "curriculum_correct": curr_correct,
            "control_correct": ctrl_correct,
            "curriculum_recall": curr_recall,
            "control_recall": ctrl_recall,
            "recall_difference_curriculum_minus_control": curr_recall - ctrl_recall,
            "curriculum_wilson_95": _wilson_interval(curr_correct, count),
            "control_wilson_95": _wilson_interval(ctrl_correct, count),
            "discordant_curriculum_only_correct": curr_only,
            "discordant_control_only_correct": ctrl_only,
            "mcnemar_exact_p": _mcnemar_exact(curr_only, ctrl_only),
        }
        total_curr += curr_correct
        total_ctrl += ctrl_correct

    count = len(hard_samples)
    curr_only = sum(
        1
        for sample in hard_samples
        if int(curriculum_final[sample["sample_id"]]["correct"]) == 1
        and int(control_final[sample["sample_id"]]["correct"]) == 0
    )
    ctrl_only = sum(
        1
        for sample in hard_samples
        if int(curriculum_final[sample["sample_id"]]["correct"]) == 0
        and int(control_final[sample["sample_id"]]["correct"]) == 1
    )
    return {
        "hard_sample_count": count,
        "hard_sample_ids": sorted(sample["sample_id"] for sample in hard_samples),
        "curriculum_strategy": curriculum_strategy,
        "control_strategy": control_strategy,
        "overall": {
            "curriculum_correct": total_curr,
            "control_correct": total_ctrl,
            "curriculum_recall": total_curr / count,
            "control_recall": total_ctrl / count,
            "recall_difference_curriculum_minus_control": (total_curr - total_ctrl) / count,
            "discordant_curriculum_only_correct": curr_only,
            "discordant_control_only_correct": ctrl_only,
            "mcnemar_exact_p": _mcnemar_exact(curr_only, ctrl_only),
        },
        "by_class": by_class,
        "statistical_basis": (
            "The hard subset is fixed from the analytic truth boundary and is "
            "evaluated once per model at the final round. Recall is correct_count/"
            "hard_class_count. The difference is in percentage points (0-1 scale). "
            "The exact two-sided McNemar test is appropriate for paired predictions "
            "on the same hard samples and uses only discordant pairs."
        ),
    }


def build_hard_review_list(
    connection: sqlite3.Connection,
    samples: Sequence[dict[str, Any]],
    config: RoundConfig,
    *,
    strategy: str = "curriculum",
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    final_round = config.total_rounds
    recent_start = max(1, final_round - config.hard_review_recent_rounds + 1)
    hard_samples = sorted(
        [sample for sample in samples if sample["bucket"] == "hard"],
        key=lambda sample: (
            -float(sample["difficulty_score"]),
            sample["label"],
            sample["sample_id"],
        ),
    )
    metric_rows = connection.execute(
        """
        SELECT sample_id, round_no, loss, predicted_label, correct, sampled_count
        FROM sample_round_metrics
        WHERE strategy = ?
        ORDER BY sample_id, round_no
        """,
        (strategy,),
    ).fetchall()
    sampling_rows = connection.execute(
        """
        SELECT sample_id, round_no, COUNT(*) AS draw_count
        FROM sampling_events
        WHERE strategy = ?
        GROUP BY sample_id, round_no
        ORDER BY sample_id, round_no
        """,
        (strategy,),
    ).fetchall()
    metric_map: dict[str, list[sqlite3.Row]] = defaultdict(list)
    sampling_map: dict[str, dict[int, int]] = defaultdict(dict)
    for row in metric_rows:
        metric_map[row["sample_id"]].append(row)
    for row in sampling_rows:
        sampling_map[row["sample_id"]][row["round_no"]] = row["draw_count"]

    review_items: list[dict[str, Any]] = []
    inconsistent_count = 0
    for sample in hard_samples:
        sample_id = sample["sample_id"]
        metrics = metric_map.get(sample_id, [])
        sampled_rounds = sampling_map.get(sample_id, {})
        final_metric = next(
            (row for row in metrics if row["round_no"] == final_round), None
        )
        recent_rounds = [
            round_no
            for round_no in range(recent_start, final_round + 1)
            if round_no in sampled_rounds
        ]
        loss_history = [
            {"round_no": row["round_no"], "loss": row["loss"]}
            for row in metrics
        ]
        reasons = ["hard_bucket"]
        consistency_status = "consistent"
        consistency_code = None
        if final_metric is None or not sampled_rounds:
            consistency_status = "inconsistent"
            consistency_code = "E_HARD_LIST_MISSING_TRACE"
            reasons.append("missing_training_trace")
            inconsistent_count += 1
        else:
            if int(final_metric["correct"]) == 0:
                reasons.append("final_misclassified")
            if not recent_rounds:
                reasons.append("not_sampled_in_recent_window")
            reasons.append("retained_for_manual_audit")
        if final_metric is not None:
            final_prediction = final_metric["predicted_label"]
            final_loss = final_metric["loss"]
            final_correct = bool(final_metric["correct"])
        else:
            final_prediction = None
            final_loss = None
            final_correct = None
        recent_draw_count = sum(sampled_rounds.get(round_no, 0) for round_no in recent_rounds)
        review_items.append(
            {
                "sample_id": sample_id,
                "label": sample["label"],
                "difficulty_score": sample["difficulty_score"],
                "analytic_difficulty": sample["analytic_difficulty"],
                "bucket": sample["bucket"],
                "rank": sample["difficulty_rank"],
                "final_prediction": final_prediction,
                "final_correct": final_correct,
                "final_loss": final_loss,
                "loss_change": loss_history,
                "recent_round_window": [recent_start, final_round],
                "sampled_in_recent_rounds": recent_rounds,
                "recent_sampled": bool(recent_rounds),
                "recent_draw_count": recent_draw_count,
                "review_reasons": reasons,
                "consistency_status": consistency_status,
                "consistency_code": consistency_code,
                "trace_locator": {
                    "sample_round_metrics": {
                        "strategy": strategy,
                        "sample_id": sample_id,
                        "rounds": sorted(row["round_no"] for row in metrics),
                    },
                    "sampling_events": {
                        "strategy": strategy,
                        "sample_id": sample_id,
                        "rounds": sorted(sampled_rounds),
                    },
                },
            }
        )
    summary = {
        "strategy": strategy,
        "hard_bucket_count": len(hard_samples),
        "review_item_count": len(review_items),
        "consistent_count": len(review_items) - inconsistent_count,
        "inconsistent_count": inconsistent_count,
        "inconsistent_sample_ids": [
            item["sample_id"]
            for item in review_items
            if item["consistency_status"] == "inconsistent"
        ],
        "by_class": {
            class_name: sum(
                1 for item in review_items if item["label"] == class_name
            )
            for class_name in CLASS_NAMES
        },
        "sort_rule": "difficulty_score descending, label ascending, sample_id ascending",
    }
    return review_items, summary


def write_hard_review_csv(path: Path, items: Sequence[dict[str, Any]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fields = [
        "sample_id",
        "label",
        "difficulty_score",
        "analytic_difficulty",
        "bucket",
        "rank",
        "final_prediction",
        "final_correct",
        "final_loss",
        "recent_sampled",
        "sampled_in_recent_rounds",
        "recent_draw_count",
        "review_reasons",
        "consistency_status",
        "consistency_code",
    ]
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields)
        writer.writeheader()
        for item in items:
            row = dict(item)
            row["sampled_in_recent_rounds"] = "|".join(
                str(value) for value in item["sampled_in_recent_rounds"]
            )
            row["review_reasons"] = "|".join(item["review_reasons"])
            writer.writerow({field: row.get(field) for field in fields})


def export_learning_curves(
    path: Path,
    connection: sqlite3.Connection,
    *,
    strategy_pairs: tuple[tuple[str, str], ...] = (
        ("curriculum", "curriculum_bucket_v1"),
        ("control", "fixed_order_v1"),
    ),
) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "schema_version": "learning_curves_v1",
        "x_axis": "round",
        "series": {},
    }
    for strategy, strategy_id in strategy_pairs:
        rows = connection.execute(
            """
            SELECT round_no, train_loss, eval_loss, accuracy,
                   bucket_weights_json, bucket_distribution_json,
                   class_distribution_json, class_bucket_distribution_json
            FROM round_metrics
            WHERE strategy = ?
            ORDER BY round_no
            """,
            (strategy,),
        ).fetchall()
        recalls = connection.execute(
            """
            SELECT round_no, class_name, recall, support, correct
            FROM class_recalls
            WHERE strategy = ?
            ORDER BY round_no, class_name
            """,
            (strategy,),
        ).fetchall()
        recall_by_round: dict[int, dict[str, Any]] = defaultdict(dict)
        for row in recalls:
            recall_by_round[row["round_no"]][row["class_name"]] = {
                "recall": row["recall"],
                "support": row["support"],
                "correct": row["correct"],
            }
        series = {
            "strategy_id": strategy_id,
            "train_loss": [],
            "eval_loss": [],
            "accuracy": [],
            "recall_macro": [],
            "by_class_recall": {class_name: [] for class_name in CLASS_NAMES},
            "bucket_weights": [],
            "bucket_distribution": [],
            "class_distribution": [],
            "rounds": [],
        }
        for row in rows:
            round_no = row["round_no"]
            recalls_for_round = recall_by_round[round_no]
            series["rounds"].append(round_no)
            series["train_loss"].append(row["train_loss"])
            series["eval_loss"].append(row["eval_loss"])
            series["accuracy"].append(row["accuracy"])
            series["recall_macro"].append(
                sum(recalls_for_round[name]["recall"] for name in CLASS_NAMES)
                / len(CLASS_NAMES)
            )
            for class_name in CLASS_NAMES:
                series["by_class_recall"][class_name].append(
                    recalls_for_round[class_name]["recall"]
                )
            series["bucket_weights"].append(json.loads(row["bucket_weights_json"]))
            series["bucket_distribution"].append(
                json.loads(row["bucket_distribution_json"])
            )
            series["class_distribution"].append(
                json.loads(row["class_distribution_json"])
            )
        payload["series"][strategy] = series
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    return payload
