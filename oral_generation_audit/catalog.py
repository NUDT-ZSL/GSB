from __future__ import annotations

import bisect
import copy
from typing import Any

from .common import canonical_object, parse_logic_time, pick


INITIAL_CATALOG: dict[str, Any] = {
    "catalog_version": 1,
    "objects": {
        "evaluation_dimension": {
            "label": "评测维度表",
            "table": "dimension_record",
            "columns": [
                {"name": "dimension_id", "storage_key": "dimension_id", "data_type": "TEXT", "nullable": False},
                {"name": "dimension_code", "storage_key": "dimension_code", "data_type": "TEXT", "nullable": False},
                {"name": "dimension_name", "storage_key": "dimension_name", "data_type": "TEXT", "nullable": True},
                {"name": "eval_category", "storage_key": "eval_category", "data_type": "TEXT", "nullable": True},
                {"name": "weight_value", "storage_key": "weight_value", "data_type": "REAL", "nullable": True},
                {"name": "is_active", "storage_key": "is_active", "data_type": "INTEGER", "nullable": True},
                {"name": "updated_at", "storage_key": "updated_at", "data_type": "INTEGER", "nullable": True},
                {"name": "difficulty_tier", "storage_key": "difficulty_tier", "data_type": "TEXT", "nullable": True},
            ],
        },
        "submission_batch": {
            "label": "提交批表",
            "table": "submission_record",
            "columns": [
                {"name": "submission_id", "storage_key": "submission_id", "data_type": "TEXT", "nullable": False},
                {"name": "batch_no", "storage_key": "batch_no", "data_type": "TEXT", "nullable": False},
                {"name": "batch_seq", "storage_key": "batch_seq", "data_type": "INTEGER", "nullable": True},
                {"name": "batch_cohort", "storage_key": "batch_cohort", "data_type": "TEXT", "nullable": True},
                {"name": "event_time", "storage_key": "event_time", "data_type": "INTEGER", "nullable": False},
                {"name": "region_code", "storage_key": "region_code", "data_type": "TEXT", "nullable": True},
                {"name": "practice_type", "storage_key": "practice_type", "data_type": "TEXT", "nullable": True},
                {"name": "level_code", "storage_key": "level_code", "data_type": "TEXT", "nullable": True},
                {"name": "dimension_code", "storage_key": "dimension_code", "data_type": "TEXT", "nullable": True},
                {"name": "answer_count", "storage_key": "answer_count", "data_type": "INTEGER", "nullable": True},
                {"name": "practice_seconds", "storage_key": "practice_seconds", "data_type": "INTEGER", "nullable": True},
                {"name": "score_value", "storage_key": "score_value", "data_type": "INTEGER", "nullable": True},
                {"name": "bonus_points", "storage_key": "bonus_points", "data_type": "INTEGER", "nullable": True},
                {"name": "legacy_channel", "storage_key": "legacy_channel", "data_type": "TEXT", "nullable": True},
                {"name": "difficulty_tier", "storage_key": "difficulty_tier", "data_type": "TEXT", "nullable": True},
            ],
        },
        "processing_queue": {
            "label": "处理队列表",
            "table": "queue_entry",
            "columns": [
                {"name": "queue_id", "storage_key": "queue_id", "data_type": "TEXT", "nullable": False},
                {"name": "submission_id", "storage_key": "submission_id", "data_type": "TEXT", "nullable": False},
                {"name": "batch_no", "storage_key": "batch_no", "data_type": "TEXT", "nullable": False},
                {"name": "enqueued_at", "storage_key": "enqueued_at", "data_type": "INTEGER", "nullable": False},
                {"name": "processed_at", "storage_key": "processed_at", "data_type": "INTEGER", "nullable": True},
                {"name": "status", "storage_key": "status", "data_type": "TEXT", "nullable": False},
                {"name": "worker_id", "storage_key": "worker_id", "data_type": "TEXT", "nullable": True},
                {"name": "item_count", "storage_key": "item_count", "data_type": "INTEGER", "nullable": True},
                {"name": "wait_seconds", "storage_key": "wait_seconds", "data_type": "INTEGER", "nullable": True},
                {"name": "priority_level", "storage_key": "priority_level", "data_type": "TEXT", "nullable": True},
            ],
        },
    },
}


CATEGORY_OBJECT_UNKNOWN = "E_OBJECT_NOT_VISIBLE"
CATEGORY_OBJECT_FUTURE = "E_OBJECT_NOT_YET_ADDED"
CATEGORY_OBJECT_RENAMED = "E_OBJECT_RENAMED"
CATEGORY_COLUMN_FUTURE = "E_COLUMN_NOT_YET_ADDED"
CATEGORY_COLUMN_RENAMED_OLD = "E_COLUMN_RENAMED_OLD_NAME"
CATEGORY_COLUMN_DROPPED = "E_COLUMN_DROPPED"
CATEGORY_COLUMN_UNKNOWN = "E_COLUMN_UNDEFINED"
CATEGORY_NOT_NULL = "E_NOT_NULL_PRECONDITION_FAILED"
CATEGORY_EXECUTION = "E_EXECUTION_ERROR"


ISSUE_PRIORITY = {
    CATEGORY_COLUMN_DROPPED: 1,
    CATEGORY_COLUMN_RENAMED_OLD: 2,
    CATEGORY_OBJECT_RENAMED: 3,
    CATEGORY_COLUMN_FUTURE: 4,
    CATEGORY_OBJECT_FUTURE: 5,
    CATEGORY_COLUMN_UNKNOWN: 6,
    CATEGORY_OBJECT_UNKNOWN: 7,
    CATEGORY_NOT_NULL: 8,
    CATEGORY_EXECUTION: 9,
}


def normalize_generation(record: dict[str, Any], index: int) -> dict[str, Any]:
    seq = pick(record, ("generation_seq", "sequence", "seq", "index", "代次序号"), index + 1)
    generation_id = str(pick(record, ("generation_id", "generation", "id", "代次号", "代次标识"), f"G{int(seq):03d}"))
    released_at = parse_logic_time(pick(record, ("released_at", "release_at", "published_at", "release_time", "发布时刻", "发布逻辑时刻")))
    if released_at is None:
        released_at = index * 1000
    return {
        "generation_seq": int(seq),
        "generation_id": generation_id,
        "released_at": int(released_at),
        "raw": record,
    }


def normalize_change(record: dict[str, Any], index: int) -> dict[str, Any]:
    seq = pick(record, ("seq", "sequence", "order", "change_sequence", "序号"), index + 1)
    change_id = str(pick(record, ("change_id", "id", "变更号", "变更编号"), f"CHG-{int(seq):06d}"))
    generation_seq = pick(record, ("generation_seq", "generation_no", "代次序号"), None)
    generation_id = pick(record, ("generation_id", "generation", "代次号", "代次标识"), None)
    effective_at = parse_logic_time(pick(record, ("effective_at", "published_at", "released_at", "change_time", "effective_time", "时刻", "发布时刻")))
    obj = canonical_object(pick(record, ("object", "object_name", "table", "table_name", "target_object", "对象", "目标对象")))
    op = str(pick(record, ("op", "operation", "change_type", "type", "变更类别", "操作"), "")).strip().lower()
    column = pick(record, ("column", "column_name", "field", "field_name", "目标列", "列名", "旧列名"))
    new_name = pick(record, ("new_name", "new_column", "new_column_name", "rename_to", "新列名", "新名称"))
    return {
        "change_id": change_id,
        "seq": int(seq),
        "generation_seq": int(generation_seq) if generation_seq is not None and str(generation_seq).isdigit() else None,
        "generation_id": str(generation_id) if generation_id is not None else None,
        "effective_at": effective_at if effective_at is not None else 0,
        "object": obj,
        "object_raw": pick(record, ("object", "object_name", "table", "table_name", "target_object", "对象", "目标对象")),
        "op": op,
        "column": str(column) if column is not None else None,
        "new_name": str(new_name) if new_name is not None else None,
        "data_type": pick(record, ("data_type", "type_name", "column_type", "列类型"), "TEXT"),
        "nullable": bool(pick(record, ("nullable", "is_nullable", "可空"), True)),
        "constraint": pick(record, ("constraint", "constraint_type", "约束"), None),
        "precondition": pick(record, ("precondition", "前置条件", "precondition_json"), None),
        "scenario": pick(record, ("scenario", "case", "场景"), None),
        "raw": record,
    }


class CatalogHistory:
    def __init__(
        self,
        generations: list[dict[str, Any]],
        changes: list[dict[str, Any]],
        initial_catalog: dict[str, Any] | None = None,
    ) -> None:
        self.generations = sorted(generations, key=lambda item: (item["released_at"], item["generation_seq"]))
        self.changes = sorted(changes, key=lambda item: (item["effective_at"], item["seq"], item["change_id"]))
        self.initial_catalog = initial_catalog or INITIAL_CATALOG
        self.release_times = [item["released_at"] for item in self.generations]
        self.generation_by_seq = {item["generation_seq"]: item for item in self.generations}
        self.generation_id_to_seq = {item["generation_id"]: item["generation_seq"] for item in self.generations}
        self.state: dict[str, dict[str, dict[str, Any]]] = {}
        self.snapshots: dict[int, dict[str, list[dict[str, Any]]]] = {}
        self.intervals: dict[tuple[str, str], list[dict[str, Any]]] = {}
        self.object_intervals: dict[str, list[dict[str, Any]]] = {}
        self.name_change_refs: dict[tuple[str, str], list[tuple[int, str]]] = {}
        self.constraints: list[dict[str, Any]] = []
        self.constraint_storage: dict[str, tuple[str, str, str]] = {}
        self._build_initial_state()

    def _build_initial_state(self) -> None:
        objects = self.initial_catalog.get("objects", {})
        for obj, definition in objects.items():
            canonical = canonical_object(obj) or obj
            self.state[canonical] = {}
            self.object_intervals.setdefault(canonical, []).append(
                {"from_gen": 0, "to_gen": None, "change_id": None, "kind": "initial"}
            )
            for column in definition.get("columns", []):
                name = str(column["name"])
                storage_key = str(column.get("storage_key") or name)
                self.state[canonical][name] = dict(column, name=name, storage_key=storage_key)
                self.intervals.setdefault((canonical, name), []).append(
                    {
                        "from_gen": 0,
                        "to_gen": None,
                        "storage_key": storage_key,
                        "change_id": None,
                        "kind": "initial",
                    }
                )

    def bind_generation(self, accepted_at: int | None) -> int:
        if accepted_at is None:
            return self.generations[0]["generation_seq"] if self.generations else 0
        index = bisect.bisect_right(self.release_times, int(accepted_at)) - 1
        if index < 0:
            return 0
        return self.generations[index]["generation_seq"]

    def generation(self, seq: int) -> dict[str, Any] | None:
        return self.generation_by_seq.get(seq)

    def _change_generation(self, change: dict[str, Any]) -> int:
        if change["generation_seq"] in self.generation_by_seq:
            return change["generation_seq"]
        if change["generation_id"] in self.generation_id_to_seq:
            return self.generation_id_to_seq[change["generation_id"]]
        return self.bind_generation(change["effective_at"])

    def _add_name_ref(self, obj: str, name: str | None, gen: int, change_id: str) -> None:
        if not name:
            return
        self.name_change_refs.setdefault((obj, name), []).append((gen, change_id))

    def build(self) -> "CatalogHistory":
        grouped: dict[int, list[dict[str, Any]]] = {gen["generation_seq"]: [] for gen in self.generations}
        for change in self.changes:
            gen = self._change_generation(change)
            grouped.setdefault(gen, []).append(change)

        for gen_seq in sorted(grouped):
            for change in sorted(grouped[gen_seq], key=lambda item: (item["seq"], item["change_id"])):
                self._apply_change(change, gen_seq)
            if gen_seq in self.generation_by_seq:
                self.snapshots[gen_seq] = self._compact_state()
        return self

    def _compact_state(self) -> dict[str, list[dict[str, Any]]]:
        result: dict[str, list[dict[str, Any]]] = {}
        for obj, columns in self.state.items():
            result[obj] = [
                {
                    "name": name,
                    "storage_key": column.get("storage_key", name),
                    "data_type": column.get("data_type", "TEXT"),
                    "nullable": bool(column.get("nullable", True)),
                }
                for name, column in columns.items()
            ]
        return result

    def _close_interval(self, key: tuple[str, str], gen: int, change_id: str, reason: str) -> None:
        for interval in reversed(self.intervals.get(key, [])):
            if interval["to_gen"] is None:
                interval["to_gen"] = gen
                interval["removal_change_id"] = change_id
                interval["removal_reason"] = reason
                return

    def _apply_change(self, change: dict[str, Any], gen: int) -> None:
        op = change["op"]
        obj = change["object"] or canonical_object(change["object_raw"])
        if not obj:
            return
        self.state.setdefault(obj, {})
        self._add_name_ref(obj, change.get("column"), gen, change["change_id"])
        self._add_name_ref(obj, change.get("new_name"), gen, change["change_id"])

        if op in {"create_object", "add_table", "create_table"}:
            if obj not in self.object_intervals:
                self.object_intervals.setdefault(obj, []).append(
                    {"from_gen": gen, "to_gen": None, "change_id": change["change_id"], "kind": "add"}
                )
            for column in change.get("raw", {}).get("columns", []) or []:
                if isinstance(column, dict):
                    name = str(column.get("name"))
                    storage = str(column.get("storage_key") or name)
                    self.state[obj][name] = dict(column, name=name, storage_key=storage)
                    self.intervals.setdefault((obj, name), []).append({"from_gen": gen, "to_gen": None, "storage_key": storage, "change_id": change["change_id"], "kind": "add"})
            return

        if op in {"rename_object", "rename_table"}:
            new_object = canonical_object(change.get("new_name")) or str(change.get("new_name") or "")
            if new_object and new_object != obj:
                self.state[new_object] = self.state.pop(obj, {})
                self.object_intervals.setdefault(new_object, []).append({"from_gen": gen, "to_gen": None, "change_id": change["change_id"], "kind": "rename"})
                self.object_intervals[obj].append({"from_gen": 0, "to_gen": gen, "change_id": change["change_id"], "kind": "rename_old"})
            return

        column = change.get("column")
        if not column:
            return
        column_state = self.state[obj].get(column)
        storage_key = str((column_state or {}).get("storage_key") or column)

        if op in {"add_column", "add_field", "create_column"}:
            metadata = {
                "name": column,
                "storage_key": change.get("raw", {}).get("storage_key") or storage_key,
                "data_type": change.get("data_type") or "TEXT",
                "nullable": change.get("nullable", True),
                "introduced_change_id": change["change_id"],
            }
            self.state[obj][column] = metadata
            self.intervals.setdefault((obj, column), []).append(
                {"from_gen": gen, "to_gen": None, "storage_key": metadata["storage_key"], "change_id": change["change_id"], "kind": "add"}
            )
            return

        if op in {"rename_column", "rename_field", "rename"}:
            new_name = change.get("new_name") or column
            old_metadata = self.state[obj].pop(column, {})
            new_metadata = dict(old_metadata)
            new_metadata.update({"name": new_name, "storage_key": old_metadata.get("storage_key", storage_key), "renamed_by_change": change["change_id"]})
            self.state[obj][new_name] = new_metadata
            self._close_interval((obj, column), gen, change["change_id"], CATEGORY_COLUMN_RENAMED_OLD)
            self.intervals.setdefault((obj, new_name), []).append(
                {
                    "from_gen": gen,
                    "to_gen": None,
                    "storage_key": new_metadata["storage_key"],
                    "change_id": change["change_id"],
                    "kind": "rename",
                    "source_name": column,
                }
            )
            return

        if op in {"drop_column", "drop_field", "delete_column", "remove_column"}:
            self.state[obj].pop(column, None)
            self._close_interval((obj, column), gen, change["change_id"], CATEGORY_COLUMN_DROPPED)
            return

        if op in {"add_not_null_constraint", "add_constraint", "not_null", "add_not_null"}:
            if column in self.state[obj]:
                self.state[obj][column]["nullable"] = False
            self.constraints.append(change)
            self.constraint_storage[change["change_id"]] = (obj, column, storage_key)
            return

        if op in {"alter_column", "modify_column", "change_column_type"}:
            if column in self.state[obj]:
                self.state[obj][column]["data_type"] = change.get("data_type") or self.state[obj][column].get("data_type")
                if "nullable" in change["raw"]:
                    self.state[obj][column]["nullable"] = change["nullable"]

    def resolve_object(self, obj: str | None, gen: int) -> dict[str, Any]:
        if not obj:
            return {"ok": False, "category": CATEGORY_OBJECT_UNKNOWN, "change_id": None, "message": "missing object"}
        intervals = self.object_intervals.get(obj, [])
        active = [item for item in intervals if item["from_gen"] <= gen and (item["to_gen"] is None or gen < item["to_gen"])]
        if active:
            return {"ok": True, "object": obj}
        future = [item for item in intervals if item["from_gen"] > gen]
        if future:
            item = min(future, key=lambda value: (value["from_gen"], value["change_id"] or ""))
            return {"ok": False, "category": CATEGORY_OBJECT_FUTURE, "change_id": item.get("change_id"), "object": obj}
        closed = [item for item in intervals if item["to_gen"] is not None and item["to_gen"] <= gen]
        if closed:
            item = max(closed, key=lambda value: (value["to_gen"], value.get("change_id") or ""))
            return {"ok": False, "category": CATEGORY_OBJECT_RENAMED, "change_id": item.get("change_id"), "object": obj}
        return {"ok": False, "category": CATEGORY_OBJECT_UNKNOWN, "change_id": None, "object": obj}

    def resolve_column(self, obj: str, name: str, gen: int) -> dict[str, Any]:
        key = (obj, name)
        intervals = self.intervals.get(key, [])
        active = [item for item in intervals if item["from_gen"] <= gen and (item["to_gen"] is None or gen < item["to_gen"])]
        if active:
            item = active[-1]
            return {"ok": True, "object": obj, "column": name, "storage_key": item["storage_key"], "introduced_change_id": item.get("change_id")}

        future = [item for item in intervals if item["from_gen"] > gen]
        if future:
            item = min(future, key=lambda value: (value["from_gen"], value["change_id"] or ""))
            category = CATEGORY_COLUMN_FUTURE
            return {"ok": False, "category": category, "change_id": item.get("change_id"), "object": obj, "column": name}

        closed = [item for item in intervals if item["to_gen"] is not None and item["to_gen"] <= gen]
        if closed:
            item = max(closed, key=lambda value: (value["to_gen"], value.get("removal_change_id") or value.get("change_id") or ""))
            reason = item.get("removal_reason")
            category = reason or CATEGORY_COLUMN_DROPPED
            change_id = item.get("removal_change_id") or item.get("change_id")
            return {"ok": False, "category": category, "change_id": change_id, "object": obj, "column": name}

        return {"ok": False, "category": CATEGORY_COLUMN_UNKNOWN, "change_id": None, "object": obj, "column": name}

    def related_change_ids(self, obj: str, name: str, gen: int) -> list[str]:
        refs = [(g, change_id) for g, change_id in self.name_change_refs.get((obj, name), []) if g <= gen and change_id]
        intervals = self.intervals.get((obj, name), [])
        for interval in intervals:
            if interval["from_gen"] <= gen and interval.get("change_id"):
                refs.append((interval["from_gen"], interval["change_id"]))
            if interval.get("removal_change_id") and (interval["to_gen"] or 0) <= gen:
                refs.append((interval["to_gen"] or 0, interval["removal_change_id"]))
        return sorted({change_id for _, change_id in refs})

    def catalog_snapshot(self, gen: int) -> dict[str, Any]:
        return copy.deepcopy(self.snapshots.get(gen, {}))

    def catalog_counts(self, gen: int) -> dict[str, int]:
        return {object_name: len(columns) for object_name, columns in self.snapshots.get(gen, {}).items()}

    def catalog_records(self) -> list[dict[str, Any]]:
        records = []
        for generation in self.generations:
            seq = generation["generation_seq"]
            records.append(
                {
                    "generation_seq": seq,
                    "generation_id": generation["generation_id"],
                    "released_at": generation["released_at"],
                    "catalog": self.catalog_snapshot(seq),
                }
            )
        return records
