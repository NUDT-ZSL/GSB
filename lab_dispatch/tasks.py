import csv
from dataclasses import dataclass
from pathlib import Path
from typing import Any


FIELD_ALIASES: dict[str, list[str]] = {
    "task_id": ["任务编号", "task_id", "taskid", "id"],
    "shard_key": ["分片键", "shard_key", "shard", "partition_key"],
    "period_seconds": ["执行周期", "执行周期(秒)", "period_seconds", "period", "interval_seconds"],
    "priority": ["优先级", "priority", "node_priority"],
    "idempotency_prefix": ["幂等键前缀", "幂等前缀", "idempotency_prefix", "idem_prefix", "prefix"],
}

REQUIRED_FIELDS = tuple(FIELD_ALIASES.keys())


@dataclass(frozen=True)
class Task:
    task_id: str
    shard_key: str
    period_seconds: int
    priority: int
    idempotency_prefix: str
    source_file: str
    source_line: int


@dataclass(frozen=True)
class TaskRejection:
    source_file: str
    line_no: int
    raw_row: dict[str, str]
    reasons: tuple[str, ...]


@dataclass
class TaskManifest:
    tasks: list[Task]
    rejections: list[TaskRejection]
    source_file: str

    def by_shard(self) -> dict[str, list[Task]]:
        result: dict[str, list[Task]] = {}
        for task in self.tasks:
            result.setdefault(task.shard_key, []).append(task)
        return result

    def lookup(self, shard_key: str, task_id: str) -> Task | None:
        for task in self.tasks:
            if task.shard_key == shard_key and task.task_id == task_id:
                return task
        return None

    def lookup_by_task_id(self, task_id: str) -> list[Task]:
        return [task for task in self.tasks if task.task_id == task_id]


def build_idempotency_key(prefix: str, task_id: str, exec_seq: Any) -> str:
    return f"{prefix}:{task_id}:{int(exec_seq):06d}"


def _normalize_header(value: str | None) -> str:
    return (value or "").strip().lstrip("\ufeff")


def _parse_positive_int(value: str, field_name: str, line_no: int) -> int:
    text = value.strip()
    if not text or not all(ch.isdigit() for ch in text):
        raise ValueError(f"第{line_no}行 {field_name} 必须是正整数，实际为 {value!r}")
    parsed = int(text)
    if parsed <= 0:
        raise ValueError(f"第{line_no}行 {field_name} 必须大于 0，实际为 {parsed}")
    return parsed


def _parse_int(value: str, field_name: str, line_no: int) -> int:
    text = value.strip()
    if not text or not (text.lstrip("+-").isdigit()):
        raise ValueError(f"第{line_no}行 {field_name} 必须是整数，实际为 {value!r}")
    return int(text)


def load_task_manifest(path: str | Path) -> TaskManifest:
    source = Path(path).resolve()
    if not source.is_file():
        raise FileNotFoundError(f"任务清单不存在: {source}")

    tasks: list[Task] = []
    rejections: list[TaskRejection] = []
    seen_shard_task: set[tuple[str, str]] = set()

    with source.open("r", encoding="utf-8-sig", newline="") as handle:
        reader = csv.DictReader(handle)
        if not reader.fieldnames:
            raise ValueError(f"任务清单缺少表头: {source}")

        header_map: dict[str, str] = {}
        normalized_headers = {_normalize_header(name): name for name in reader.fieldnames}
        for canonical, aliases in FIELD_ALIASES.items():
            for alias in aliases:
                if alias in normalized_headers:
                    header_map[canonical] = normalized_headers[alias]
                    break

        missing_header_fields = [field for field in REQUIRED_FIELDS if field not in header_map]
        if missing_header_fields:
            raise ValueError(
                f"任务清单表头缺少字段 {missing_header_fields}; 支持别名: "
                f"{ {key: value for key, value in FIELD_ALIASES.items()} }"
            )

        for row in reader:
            line_no = reader.line_num
            raw_row = {
                key: ("" if value is None else str(value))
                for key, value in row.items()
                if key is not None
            }
            values = {
                canonical: str(row.get(header_name, "") or "").strip()
                for canonical, header_name in header_map.items()
            }

            reasons: list[str] = []
            missing = [field for field in REQUIRED_FIELDS if not values.get(field)]
            if missing:
                reasons.append("missing_fields:" + ",".join(missing))

            period_seconds: int | None = None
            priority: int | None = None
            if values.get("period_seconds"):
                try:
                    period_seconds = _parse_positive_int(values["period_seconds"], "执行周期", line_no)
                except ValueError as exc:
                    reasons.append(f"invalid_period:{exc}")
            if values.get("priority"):
                try:
                    priority = _parse_int(values["priority"], "优先级", line_no)
                except ValueError as exc:
                    reasons.append(f"invalid_priority:{exc}")

            shard_key = values.get("shard_key", "")
            task_id = values.get("task_id", "")
            duplicate_key = (shard_key, task_id)
            if not reasons and duplicate_key in seen_shard_task:
                reasons.append(
                    f"duplicate_task_id_in_shard: 分片 {shard_key} 内任务编号 {task_id} 重复"
                )

            if reasons:
                rejections.append(
                    TaskRejection(
                        source_file=str(source),
                        line_no=line_no,
                        raw_row=raw_row,
                        reasons=tuple(reasons),
                    )
                )
                continue

            assert period_seconds is not None and priority is not None
            seen_shard_task.add(duplicate_key)
            tasks.append(
                Task(
                    task_id=task_id,
                    shard_key=shard_key,
                    period_seconds=period_seconds,
                    priority=priority,
                    idempotency_prefix=values["idempotency_prefix"],
                    source_file=str(source),
                    source_line=line_no,
                )
            )

    return TaskManifest(tasks=tasks, rejections=rejections, source_file=str(source))
