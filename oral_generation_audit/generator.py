from __future__ import annotations

import copy
import random
from pathlib import Path
from typing import Any

from .catalog import (
    INITIAL_CATALOG,
    CatalogHistory,
    CATEGORY_COLUMN_DROPPED,
    CATEGORY_COLUMN_FUTURE,
    CATEGORY_COLUMN_RENAMED_OLD,
    CATEGORY_NOT_NULL,
    CATEGORY_OBJECT_FUTURE,
)
from .common import write_json, write_jsonl


PRESETS: dict[str, dict[str, int]] = {
    "smoke": {
        "generations": 24,
        "changes": 300,
        "queries": 1_200,
        "submissions": 12_000,
        "queues": 8_000,
        "dimensions": 20,
        "duplicates": 80,
    },
    "small": {
        "generations": 50,
        "changes": 2_000,
        "queries": 20_000,
        "submissions": 200_000,
        "queues": 100_000,
        "dimensions": 20,
        "duplicates": 1_000,
    },
    "bench": {
        "generations": 200,
        "changes": 5_000,
        "queries": 60_000,
        "submissions": 500_000,
        "queues": 300_000,
        "dimensions": 20,
        "duplicates": 4_000,
    },
    "full": {
        "generations": 400,
        "changes": 10_000,
        "queries": 120_000,
        "submissions": 819_980,
        "queues": 380_000,
        "dimensions": 20,
        "duplicates": 8_000,
    },
}

FILE_NAMES = {
    "changes": "结构变更流水.jsonl",
    "generations": "代次发布时刻清单.jsonl",
    "queries": "查询请求清单.jsonl",
    "submissions": "提交记录.jsonl",
    "queues": "处理队列条目.jsonl",
    "dimensions": "评测维度记录.jsonl",
    "catalog": "初始对象目录.json",
    "truth": "生成真值.json",
    "manifest": "dataset_manifest.json",
}

REGIONS = ["NORTH", "SOUTH", "EAST", "WEST", "CENTRAL"]
PRACTICE_TYPES = ["SPEAKING", "LISTENING", "READING", "WRITING"]
LEVELS = ["A1", "A2", "B1", "B2", "C1"]
CATEGORIES = ["SPEAKING", "LISTENING", "GRAMMAR", "VOCAB", "PRON"]
QUEUE_STATUSES = ["PROCESSED", "QUEUED", "FAILED", "CANCELLED"]

GROUPABLE_STORAGE = {
    "batch_cohort",
    "region_code",
    "practice_type",
    "level_code",
    "dimension_code",
    "status",
    "worker_id",
    "eval_category",
    "is_active",
}
METRIC_STORAGE = {
    "answer_count",
    "practice_seconds",
    "score_value",
    "bonus_points",
    "proficiency_level",
    "speaking_score",
    "new_metric",
    "item_count",
    "wait_seconds",
    "weight_value",
}
FILTER_DOMAINS: dict[str, list[Any]] = {
    "batch_cohort": ["BEFORE_CONSTRAINT", "BETWEEN_CONSTRAINT_TIE", "AFTER_TIE"],
    "region_code": REGIONS,
    "practice_type": PRACTICE_TYPES,
    "level_code": LEVELS,
    "dimension_code": [f"D-{index:05d}" for index in range(1, 21)],
    "status": QUEUE_STATUSES,
    "worker_id": [f"W-{index:03d}" for index in range(1, 41)],
    "eval_category": CATEGORIES,
    "is_active": [0, 1],
}
TIME_STORAGE: dict[str, str] = {
    "submission_batch": "event_time",
    "processing_queue": "enqueued_at",
    "evaluation_dimension": "updated_at",
}


def milestone_plan(generation_count: int) -> dict[str, int]:
    return {
        "add_proficiency": max(2, generation_count // 20),
        "rename_dimension": max(3, generation_count // 10),
        "drop_legacy": max(4, generation_count // 7),
        "bad_sub_constraint": max(5, generation_count // 5),
        "rename_answer": max(6, generation_count // 4),
        "ok_queue_constraint": max(7, generation_count // 3),
        "tie": max(8, generation_count // 2),
        "bad_dim_constraint": min(max(9, generation_count - 2), int(generation_count * 0.75)),
        "add_audio": min(generation_count - 1, int(generation_count * 0.6)),
    }


def _batch_for_index(index: int, batch_count: int) -> int:
    return (index * 2654435761) % batch_count


def generate_dataset(
    output_dir: str | Path,
    preset: str = "smoke",
    seed: int = 20261212,
    overrides: dict[str, int] | None = None,
) -> dict[str, Any]:
    if preset not in PRESETS:
        raise ValueError(f"unknown preset: {preset}")
    config = dict(PRESETS[preset])
    if overrides:
        config.update(overrides)
    out = Path(output_dir)
    out.mkdir(parents=True, exist_ok=True)
    rng = random.Random(seed)
    data_rng = random.Random(seed ^ 0x9E3779B9)
    generation_count = int(config["generations"])
    change_count = int(config["changes"])
    query_count = int(config["queries"])
    duplicate_count = int(config["duplicates"])
    unique_query_count = query_count - duplicate_count
    if unique_query_count <= 0:
        raise ValueError("duplicate count must be smaller than query count")
    plan = milestone_plan(generation_count)
    time_max = generation_count * 1000
    batch_count = max(40, generation_count * 2)

    generations = [
        {
            "generation_id": f"G{generation_seq:03d}",
            "generation_seq": generation_seq,
            "released_at": (generation_seq - 1) * 1000,
            "release_label": f"代次 {generation_seq:03d} 发布",
        }
        for generation_seq in range(1, generation_count + 1)
    ]
    write_jsonl(out / FILE_NAMES["generations"], generations)

    changes: list[dict[str, Any]] = []
    scenario_change: dict[str, str] = {}
    sequence = 0
    base_slots, extra_slots = divmod(change_count, generation_count)
    temp_active: list[dict[str, str]] = []
    temp_counter = 0

    def emit(generation_seq: int, **fields: Any) -> dict[str, Any]:
        nonlocal sequence
        sequence += 1
        change = {
            "change_id": f"CHG-{sequence:06d}",
            "seq": sequence,
            "generation_id": f"G{generation_seq:03d}",
            "generation_seq": generation_seq,
            "effective_at": (generation_seq - 1) * 1000,
            **fields,
        }
        changes.append(change)
        scenario = fields.get("scenario")
        if scenario:
            scenario_change[str(scenario)] = change["change_id"]
        return change

    def emit_routine(generation_seq: int) -> None:
        nonlocal temp_counter
        choice = rng.random()
        objects = ["submission_batch", "processing_queue", "evaluation_dimension"]
        if choice < 0.46 or not temp_active:
            temp_counter += 1
            obj = rng.choice(objects)
            name = f"tmp_{obj[:3]}_{temp_counter:05d}"
            emit(generation_seq, object=obj, op="add_column", column=name, data_type="INTEGER", nullable=True)
            temp_active.append({"name": name, "object": obj})
        elif choice < 0.82:
            item = temp_active.pop(rng.randrange(len(temp_active)))
            emit(generation_seq, object=item["object"], op="drop_column", column=item["name"])
        else:
            item = temp_active[rng.randrange(len(temp_active))]
            temp_counter += 1
            new_name = f"{item['name']}_r{temp_counter:04d}"
            emit(generation_seq, object=item["object"], op="rename_column", column=item["name"], new_name=new_name)
            item["name"] = new_name

    for generation_seq in range(1, generation_count + 1):
        slot_count = base_slots + (1 if generation_seq <= extra_slots else 0)
        special_count = 0
        if generation_seq == plan["add_proficiency"]:
            emit(
                generation_seq,
                object="submission_batch",
                op="add_column",
                column="proficiency_level",
                data_type="INTEGER",
                nullable=True,
                scenario="add_proficiency",
            )
            special_count += 1
        if generation_seq == plan["rename_dimension"]:
            emit(
                generation_seq,
                object="evaluation_dimension",
                op="rename_column",
                column="dimension_name",
                new_name="dimension_title",
                scenario="rename_dimension",
            )
            special_count += 1
        if generation_seq == plan["drop_legacy"]:
            emit(
                generation_seq,
                object="submission_batch",
                op="drop_column",
                column="legacy_channel",
                scenario="drop_legacy",
            )
            special_count += 1
        if generation_seq == plan["bad_sub_constraint"]:
            emit(
                generation_seq,
                object="submission_batch",
                op="add_not_null_constraint",
                column="difficulty_tier",
                constraint="NOT_NULL",
                precondition={"rule": "no_null_difficulty_tier", "scope": "submission_record"},
                scenario="bad_sub_constraint",
            )
            special_count += 1
        if generation_seq == plan["rename_answer"]:
            emit(
                generation_seq,
                object="submission_batch",
                op="rename_column",
                column="answer_count",
                new_name="answer_total",
                scenario="rename_answer",
            )
            special_count += 1
        if generation_seq == plan["ok_queue_constraint"]:
            emit(
                generation_seq,
                object="processing_queue",
                op="add_not_null_constraint",
                column="priority_level",
                constraint="NOT_NULL",
                precondition={"rule": "no_null_priority_level", "scope": "queue_entry"},
                scenario="ok_queue_constraint",
            )
            special_count += 1
        if generation_seq == plan["tie"]:
            emit(
                generation_seq,
                object="submission_batch",
                op="add_column",
                column="speaking_score",
                data_type="INTEGER",
                nullable=True,
                scenario="tie_add",
            )
            emit(
                generation_seq,
                object="submission_batch",
                op="rename_column",
                column="level_code",
                new_name="level_name",
                scenario="tie_rename",
            )
            special_count += 2
        if generation_seq == plan["bad_dim_constraint"]:
            emit(
                generation_seq,
                object="evaluation_dimension",
                op="add_not_null_constraint",
                column="difficulty_tier",
                constraint="NOT_NULL",
                precondition={"rule": "no_null_dimension_difficulty", "scope": "dimension_record"},
                scenario="bad_dim_constraint",
            )
            special_count += 1
        if generation_seq == plan["add_audio"]:
            emit(
                generation_seq,
                object="audio_annotation",
                op="add_table",
                columns=[
                    {"name": "annotation_id", "storage_key": "annotation_id", "data_type": "TEXT", "nullable": False},
                    {"name": "submission_id", "storage_key": "submission_id", "data_type": "TEXT", "nullable": True},
                    {"name": "label", "storage_key": "label", "data_type": "TEXT", "nullable": True},
                    {"name": "created_at", "storage_key": "created_at", "data_type": "INTEGER", "nullable": True},
                ],
                scenario="add_audio",
            )
            special_count += 1
        for _ in range(max(0, slot_count - special_count)):
            emit_routine(generation_seq)

    if len(changes) != change_count or sequence != change_count:
        raise RuntimeError(f"change generation mismatch: {len(changes)} != {change_count}")
    write_jsonl(out / FILE_NAMES["changes"], changes)
    write_json(out / FILE_NAMES["catalog"], INITIAL_CATALOG)

    bad_sub_generation = plan["bad_sub_constraint"]
    bad_sub_time = (bad_sub_generation - 1) * 1000
    bad_sub_count = min(800, max(80, int(config["submissions"]) // 1000))
    cohort_cut_two = (plan["tie"] - 1) * 1000

    def submission_records() -> list[dict[str, Any]]:
        records = []
        for index in range(int(config["submissions"])):
            batch_index = _batch_for_index(index, batch_count)
            if index < bad_sub_count:
                event_time = data_rng.randint(0, max(0, bad_sub_time - 1))
                difficulty_tier = None
            else:
                event_time = data_rng.randint(0, time_max)
                difficulty_tier = data_rng.choice(["A", "B", "C"])
            if event_time < bad_sub_time:
                batch_cohort = "BEFORE_CONSTRAINT"
            elif event_time < cohort_cut_two:
                batch_cohort = "BETWEEN_CONSTRAINT_TIE"
            else:
                batch_cohort = "AFTER_TIE"
            records.append(
                {
                    "submission_id": f"SUB-{index + 1:08d}",
                    "batch_no": f"B{batch_index + 1:05d}",
                    "batch_seq": batch_index + 1,
                    "batch_cohort": batch_cohort,
                    "event_time": event_time,
                    "region_code": data_rng.choice(REGIONS),
                    "practice_type": data_rng.choice(PRACTICE_TYPES),
                    "level_code": data_rng.choice(LEVELS),
                    "dimension_code": f"D-{data_rng.randint(1, 20):05d}",
                    "answer_count": data_rng.randint(0, 500),
                    "practice_seconds": data_rng.randint(30, 3600),
                    "score_value": data_rng.randint(0, 100),
                    "bonus_points": 0 if data_rng.random() < 0.35 else data_rng.randint(1, 8),
                    "legacy_channel": data_rng.choice(["APP", "WEB", "MINIPROGRAM", "VOICE"]),
                    "difficulty_tier": difficulty_tier,
                    "proficiency_level": data_rng.randint(1, 5),
                    "speaking_score": data_rng.randint(0, 100),
                    "new_metric": data_rng.randint(0, 100),
                }
            )
        return records

    write_jsonl(out / FILE_NAMES["submissions"], submission_records())

    def queue_records() -> list[dict[str, Any]]:
        records = []
        for index in range(int(config["queues"])):
            submission_index = index % int(config["submissions"])
            batch_index = _batch_for_index(submission_index, batch_count)
            relation_roll = data_rng.random()
            queue_id = f"QUE-{index + 1:08d}"
            submission_id = f"SUB-{submission_index + 1:08d}"
            batch_no = f"B{batch_index + 1:05d}"
            status = "PROCESSED"
            correspondence_ok = 1
            processed_at = None
            if relation_roll < 0.015:
                submission_id = "SUB-99999999"
                batch_no = f"B{data_rng.randint(1, batch_count):05d}"
                correspondence_ok = 0
            elif relation_roll < 0.035:
                batch_no = f"B{((batch_index + 1) % batch_count) + 1:05d}"
                correspondence_ok = 0
            elif relation_roll < 0.060:
                status = data_rng.choice(["QUEUED", "FAILED", "CANCELLED"])
                correspondence_ok = 0
            enqueued_at = data_rng.randint(0, time_max)
            wait_seconds = data_rng.randint(1, 3600)
            if status == "PROCESSED":
                processed_at = enqueued_at + wait_seconds
            records.append(
                {
                    "queue_id": queue_id,
                    "submission_id": submission_id,
                    "batch_no": batch_no,
                    "enqueued_at": enqueued_at,
                    "processed_at": processed_at,
                    "status": status,
                    "worker_id": f"W-{data_rng.randint(1, 40):03d}",
                    "item_count": data_rng.randint(1, 200),
                    "wait_seconds": wait_seconds,
                    "priority_level": data_rng.choice(["P0", "P1", "P2", "P3"]),
                    "correspondence_ok": correspondence_ok,
                }
            )
        return records

    write_jsonl(out / FILE_NAMES["queues"], queue_records())

    bad_dim_generation = plan["bad_dim_constraint"]
    bad_dim_time = (bad_dim_generation - 1) * 1000
    bad_dim_count = min(300, max(20, int(config["dimensions"]) // 100))

    def dimension_records() -> list[dict[str, Any]]:
        records = []
        for index in range(int(config["dimensions"])):
            if index < bad_dim_count:
                updated_at = data_rng.randint(0, max(0, bad_dim_time - 1))
                difficulty_tier = None
            else:
                updated_at = data_rng.randint(0, time_max)
                difficulty_tier = data_rng.choice(["A", "B", "C"])
            records.append(
                {
                    "dimension_id": f"DIM-{index + 1:05d}",
                    "dimension_code": f"D-{index + 1:05d}",
                    "dimension_name": f"评测维度 {index + 1:05d}",
                    "eval_category": data_rng.choice(CATEGORIES),
                    "weight_value": round(data_rng.uniform(0.5, 5.0), 2),
                    "is_active": data_rng.randint(0, 1),
                    "updated_at": updated_at,
                    "difficulty_tier": difficulty_tier,
                }
            )
        return records

    write_jsonl(out / FILE_NAMES["dimensions"], dimension_records())

    history = CatalogHistory(generations, changes, INITIAL_CATALOG).build()
    queries: list[dict[str, Any]] = []
    expectations: list[dict[str, Any]] = []
    query_sequence = 0
    scale = query_count / 120_000

    def scaled(base: int) -> int:
        return max(1, round(base * scale))

    def add_query(
        accepted_at: int,
        obj: str,
        group_by: list[str],
        aggregations: list[dict[str, Any]],
        filters: list[dict[str, Any]] | None = None,
        order_by: list[dict[str, str]] | None = None,
        expectation: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        nonlocal query_sequence
        query_sequence += 1
        query_id = f"Q-{query_sequence:06d}"
        query_filters = list(filters or [])
        if expectation is not None and expectation.get("expected_status") == "executable" and not query_filters:
            time_column = TIME_STORAGE.get(obj)
            if time_column:
                center = int(accepted_at)
                query_filters.extend(
                    [
                        {"column": time_column, "op": ">=", "value": max(0, center - 1_000)},
                        {"column": time_column, "op": "<", "value": center + 1_000},
                    ]
                )
        query = {
            "query_id": query_id,
            "accepted_at": int(accepted_at),
            "object": obj,
            "name": f"deterministic-query-{query_sequence:06d}",
            "group_by": group_by,
            "aggregations": aggregations,
            "filters": query_filters,
            "order_by": order_by or ([{"column": group_by[0], "direction": "asc"}] if group_by else []),
        }
        queries.append(query)
        if expectation is not None:
            bound = history.bind_generation(int(accepted_at))
            expectations.append(
                {"query_id": query_id, "bound_generation_seq": bound, **expectation}
            )
        return query

    def count_agg(alias: str = "record_count") -> dict[str, Any]:
        return {"function": "COUNT", "column": "*", "alias": alias}

    add_prof_g = plan["add_proficiency"]
    add_prof_time = (add_prof_g - 1) * 1000
    add_prof_id = scenario_change["add_proficiency"]
    for _ in range(scaled(1200)):
        accepted = rng.randint(0, max(0, add_prof_time - 1))
        add_query(
            accepted,
            "submission_batch",
            ["region_code"],
            [count_agg(), {"function": "SUM", "column": "proficiency_level", "alias": "proficiency_sum"}],
            expectation={"expected_status": "rejected", "expected_category": CATEGORY_COLUMN_FUTURE, "expected_blocking_change_id": add_prof_id},
        )
    for _ in range(scaled(300)):
        add_query(
            add_prof_time,
            "submission_batch",
            ["region_code"],
            [count_agg(), {"function": "SUM", "column": "proficiency_level", "alias": "proficiency_sum"}],
            expectation={"expected_status": "executable", "expected_category": "OK", "expected_blocking_change_id": None},
        )

    rename_dim_g = plan["rename_dimension"]
    rename_dim_time = (rename_dim_g - 1) * 1000
    rename_dim_id = scenario_change["rename_dimension"]
    for _ in range(scaled(1200)):
        add_query(
            rng.randint(rename_dim_time, time_max),
            "evaluation_dimension",
            ["dimension_name"],
            [count_agg(), {"function": "SUM", "column": "weight_value", "alias": "weight_sum"}],
            expectation={"expected_status": "rejected", "expected_category": CATEGORY_COLUMN_RENAMED_OLD, "expected_blocking_change_id": rename_dim_id},
        )
    for _ in range(scaled(800)):
        add_query(
            rng.randint(rename_dim_time, time_max),
            "evaluation_dimension",
            ["dimension_title"],
            [count_agg(), {"function": "SUM", "column": "weight_value", "alias": "weight_sum"}],
            expectation={"expected_status": "executable", "expected_category": "OK", "expected_blocking_change_id": None},
        )
    for _ in range(scaled(500)):
        add_query(
            rng.randint(0, max(0, rename_dim_time - 1)),
            "evaluation_dimension",
            ["dimension_name"],
            [count_agg(), {"function": "SUM", "column": "weight_value", "alias": "weight_sum"}],
            expectation={"expected_status": "executable", "expected_category": "OK", "expected_blocking_change_id": None},
        )

    drop_g = plan["drop_legacy"]
    drop_time = (drop_g - 1) * 1000
    drop_id = scenario_change["drop_legacy"]
    for _ in range(scaled(1200)):
        add_query(
            rng.randint(drop_time, time_max),
            "submission_batch",
            ["legacy_channel"],
            [count_agg()],
            expectation={"expected_status": "rejected", "expected_category": CATEGORY_COLUMN_DROPPED, "expected_blocking_change_id": drop_id},
        )
    for _ in range(scaled(500)):
        add_query(
            rng.randint(0, max(0, drop_time - 1)),
            "submission_batch",
            ["legacy_channel"],
            [count_agg()],
            expectation={"expected_status": "executable", "expected_category": "OK", "expected_blocking_change_id": None},
        )

    bad_sub_g = plan["bad_sub_constraint"]
    bad_sub_time = (bad_sub_g - 1) * 1000
    bad_sub_id = scenario_change["bad_sub_constraint"]
    for _ in range(scaled(2500)):
        add_query(
            rng.randint(bad_sub_time, time_max),
            "submission_batch",
            ["difficulty_tier"],
            [count_agg(), {"function": "SUM", "column": "bonus_points", "alias": "bonus_sum"}],
            filters=[{"column": "difficulty_tier", "op": "IS NOT NULL", "value": None}],
            expectation={"expected_status": "rejected", "expected_category": CATEGORY_NOT_NULL, "expected_blocking_change_id": bad_sub_id},
        )
    for _ in range(scaled(500)):
        add_query(
            rng.randint(0, max(0, bad_sub_time - 1)),
            "submission_batch",
            ["difficulty_tier"],
            [count_agg()],
            expectation={"expected_status": "executable", "expected_category": "OK", "expected_blocking_change_id": None},
        )

    rename_answer_g = plan["rename_answer"]
    rename_answer_time = (rename_answer_g - 1) * 1000
    rename_answer_id = scenario_change["rename_answer"]
    for _ in range(scaled(1000)):
        add_query(
            rng.randint(rename_answer_time, time_max),
            "submission_batch",
            ["region_code"],
            [count_agg(), {"function": "SUM", "column": "answer_count", "alias": "answer_sum"}],
            expectation={"expected_status": "rejected", "expected_category": CATEGORY_COLUMN_RENAMED_OLD, "expected_blocking_change_id": rename_answer_id},
        )
    for _ in range(scaled(1000)):
        add_query(
            rng.randint(rename_answer_time, time_max),
            "submission_batch",
            ["region_code"],
            [count_agg(), {"function": "SUM", "column": "answer_total", "alias": "answer_sum"}],
            expectation={"expected_status": "executable", "expected_category": "OK", "expected_blocking_change_id": None},
        )
    for _ in range(scaled(500)):
        add_query(
            rng.randint(0, max(0, rename_answer_time - 1)),
            "submission_batch",
            ["region_code"],
            [count_agg(), {"function": "SUM", "column": "answer_count", "alias": "answer_sum"}],
            expectation={"expected_status": "executable", "expected_category": "OK", "expected_blocking_change_id": None},
        )

    ok_queue_g = plan["ok_queue_constraint"]
    ok_queue_time = (ok_queue_g - 1) * 1000
    for _ in range(scaled(500)):
        add_query(
            rng.randint(ok_queue_time, time_max),
            "processing_queue",
            ["priority_level"],
            [count_agg(), {"function": "SUM", "column": "item_count", "alias": "item_sum"}],
            expectation={"expected_status": "executable", "expected_category": "OK", "expected_blocking_change_id": None},
        )

    tie_g = plan["tie"]
    tie_time = (tie_g - 1) * 1000
    tie_add_id = scenario_change["tie_add"]
    tie_rename_id = scenario_change["tie_rename"]
    for _ in range(scaled(150)):
        add_query(
            tie_time,
            "submission_batch",
            ["region_code"],
            [count_agg(), {"function": "SUM", "column": "speaking_score", "alias": "speaking_sum"}],
            expectation={"expected_status": "executable", "expected_category": "OK", "expected_blocking_change_id": None, "expected_bound_generation_seq": tie_g},
        )
    for _ in range(scaled(150)):
        add_query(
            tie_time,
            "submission_batch",
            ["level_code"],
            [count_agg()],
            expectation={"expected_status": "rejected", "expected_category": CATEGORY_COLUMN_RENAMED_OLD, "expected_blocking_change_id": tie_rename_id, "expected_bound_generation_seq": tie_g},
        )
    for _ in range(scaled(100)):
        add_query(
            tie_time,
            "submission_batch",
            ["level_name"],
            [count_agg()],
            expectation={"expected_status": "executable", "expected_category": "OK", "expected_blocking_change_id": None, "expected_bound_generation_seq": tie_g},
        )

    bad_dim_g = plan["bad_dim_constraint"]
    bad_dim_time = (bad_dim_g - 1) * 1000
    bad_dim_id = scenario_change["bad_dim_constraint"]
    for _ in range(scaled(1500)):
        add_query(
            rng.randint(bad_dim_time, time_max),
            "evaluation_dimension",
            ["difficulty_tier"],
            [count_agg()],
            expectation={"expected_status": "rejected", "expected_category": CATEGORY_NOT_NULL, "expected_blocking_change_id": bad_dim_id},
        )

    audio_g = plan["add_audio"]
    audio_time = (audio_g - 1) * 1000
    audio_id = scenario_change["add_audio"]
    for _ in range(scaled(300)):
        add_query(
            rng.randint(0, max(0, audio_time - 1)),
            "audio_annotation",
            ["annotation_id"],
            [count_agg()],
            expectation={"expected_status": "rejected", "expected_category": CATEGORY_OBJECT_FUTURE, "expected_blocking_change_id": audio_id},
        )

    random_count = unique_query_count - len(queries)
    if random_count < 0:
        raise RuntimeError(f"scenario queries exceed unique budget: {len(queries)} > {unique_query_count}")

    for _ in range(random_count):
        accepted_roll = rng.random()
        if accepted_roll < 0.15:
            accepted_at = rng.choice(generations)["released_at"]
        elif accepted_roll < 0.25:
            accepted_at = rng.choice(generations[:: max(1, generation_count // 20)])["released_at"]
        else:
            accepted_at = rng.randint(0, time_max)
        bound_generation = history.bind_generation(accepted_at)
        obj = rng.choices(
            ["submission_batch", "processing_queue", "evaluation_dimension"],
            weights=[65, 25, 10],
            k=1,
        )[0]
        snapshot = history.snapshots.get(bound_generation, {}).get(obj, [])
        group_candidates = [column for column in snapshot if column["storage_key"] in GROUPABLE_STORAGE]
        metric_candidates = [column for column in snapshot if column["storage_key"] in METRIC_STORAGE]
        time_storage = TIME_STORAGE[obj]
        time_candidates = [column for column in snapshot if column["storage_key"] == time_storage]
        group_count = min(len(group_candidates), rng.choice([1, 1, 2])) if group_candidates else 0
        groups = rng.sample(group_candidates, group_count) if group_count else []
        group_names = [column["name"] for column in groups]
        aggregations = [count_agg()]
        if metric_candidates:
            metric_count = min(len(metric_candidates), rng.randint(1, 3))
            for column in rng.sample(metric_candidates, metric_count):
                function = rng.choice(["SUM", "SUM", "AVG", "MAX", "MIN"])
                aggregations.append({"function": function, "column": column["name"], "alias": f"{function.lower()}_{column['storage_key']}"})
        filters: list[dict[str, Any]] = []
        if time_candidates:
            time_name = time_candidates[0]["name"]
            if rng.random() < 0.12:
                width = rng.choice([10_000, 20_000, 50_000])
            else:
                width = rng.choice([100, 250, 500, 1_000, 2_000])
            center = rng.randint(0, time_max)
            start = max(0, center - width // 2)
            end = min(time_max + 1000, center + width // 2)
            filters.append({"column": time_name, "op": ">=", "value": start})
            filters.append({"column": time_name, "op": "<", "value": end})
        if groups and rng.random() < 0.95:
            group_column = rng.choice(groups)
            domain = FILTER_DOMAINS.get(group_column["storage_key"], ["A", "B"])
            if rng.random() < 0.02:
                filter_value: Any = f"NO_SUCH_{group_column['storage_key'].upper()}"
                operator = "="
            elif rng.random() < 0.22 and len(domain) >= 2:
                filter_value = rng.sample(domain, k=min(2, len(domain)))
                operator = "IN"
            else:
                filter_value = rng.choice(domain)
                operator = "="
            filters.append({"column": group_column["name"], "op": operator, "value": filter_value})
        order_by = [{"column": group_names[0], "direction": "asc"}] if group_names else []
        add_query(accepted_at, obj, group_names, aggregations, filters, order_by)

    requests = list(queries)
    for _ in range(duplicate_count):
        requests.append(copy.deepcopy(rng.choice(queries)))
    if len(requests) != query_count:
        raise RuntimeError(f"query request count mismatch: {len(requests)} != {query_count}")
    write_jsonl(out / FILE_NAMES["queries"], requests)

    truth = {
        "seed": seed,
        "preset": preset,
        "config": config,
        "file_names": FILE_NAMES,
        "milestone_plan": plan,
        "scenario_change_ids": scenario_change,
        "scenario_expectations": expectations,
        "expected_total_query_requests": query_count,
        "expected_unique_query_ids": unique_query_count,
        "resource_targets": {
            "baseline_seconds": 180,
            "baseline_rss_mib": 384,
            "low_memory_rss_mib": 192,
            "low_memory_seconds": 300,
            "fast_seconds": 90,
            "fast_rss_mib": 512,
        },
    }
    write_json(out / FILE_NAMES["truth"], truth)
    manifest = {
        "seed": seed,
        "preset": preset,
        "counts": config,
        "files": {role: FILE_NAMES[role] for role in FILE_NAMES if role not in {"truth", "manifest"}},
        "truth_file": FILE_NAMES["truth"],
    }
    write_json(out / FILE_NAMES["manifest"], manifest)
    return manifest
