"""合成指令样本结构、校验与分层任务清单。"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path

from .errors import (
    InvalidDifficultyError,
    MissingDifficultyError,
    MissingFieldError,
    SchemaError,
    UnknownTaskError,
)

DIFFICULTIES: tuple[str, ...] = ("易", "中", "难")
REQUIRED_FIELDS: tuple[str, ...] = ("sample_id", "task", "instruction", "input", "output", "difficulty")


@dataclass(frozen=True)
class Sample:
    """单条指令样本。"""

    sample_id: str
    task: str
    instruction: str
    input_text: str
    output_text: str
    difficulty: str

    def text(self) -> str:
        return f"{self.instruction} {self.input_text}".strip()


@dataclass
class TaskStratum:
    """同一任务下的分层样本清单。"""

    task: str
    samples: list[Sample] = field(default_factory=list)
    difficulty_counts: dict[str, int] = field(
        default_factory=lambda: {level: 0 for level in DIFFICULTIES}
    )

    @property
    def count(self) -> int:
        return len(self.samples)

    def sample_ids(self) -> list[str]:
        return [sample.sample_id for sample in self.samples]


@dataclass
class LoadSummary:
    """数据加载摘要。"""

    total_records: int
    accepted: int
    rejected: int
    tasks: dict[str, dict[str, object]]
    rejected_records: list[dict[str, str]]

    def to_dict(self) -> dict:
        return {
            "total_records": self.total_records,
            "accepted": self.accepted,
            "rejected": self.rejected,
            "tasks": self.tasks,
            "rejected_records": self.rejected_records,
        }


def _validate_record(record: object, index: int, *, strict_difficulty: bool) -> Sample:
    if not isinstance(record, dict):
        raise SchemaError(f"第 {index} 条记录不是 JSON 对象")

    missing = [name for name in REQUIRED_FIELDS if name not in record or record[name] in (None, "")]
    if missing:
        sample_id = str(record.get("sample_id", f"index-{index}")) if isinstance(record, dict) else f"index-{index}"
        if "difficulty" in missing and all(
            name not in missing for name in ("sample_id", "task", "instruction", "input", "output")
        ):
            if strict_difficulty:
                raise MissingDifficultyError(
                    f"样本 {sample_id} 缺失难度标签，不得进入训练批次", sample_id=sample_id
                )
        raise MissingFieldError(
            f"样本 {sample_id} 缺失必填字段: {', '.join(missing)}", sample_id=sample_id
        )

    sample_id = str(record["sample_id"])
    difficulty = str(record["difficulty"])
    if difficulty not in DIFFICULTIES:
        raise InvalidDifficultyError(
            f"样本 {sample_id} 难度标签 {difficulty!r} 非法，仅允许 {list(DIFFICULTIES)}",
            sample_id=sample_id,
        )

    return Sample(
        sample_id=sample_id,
        task=str(record["task"]),
        instruction=str(record["instruction"]),
        input_text=str(record["input"]),
        output_text=str(record["output"]),
        difficulty=difficulty,
    )


def read_jsonl(path: str | Path) -> list[object]:
    file_path = Path(path)
    if not file_path.exists():
        raise SchemaError(f"数据文件不存在: {file_path}")
    records: list[object] = []
    with file_path.open("r", encoding="utf-8") as handle:
        for line_no, line in enumerate(handle, start=1):
            line = line.strip()
            if not line:
                continue
            try:
                records.append(json.loads(line))
            except json.JSONDecodeError as exc:
                raise SchemaError(f"{file_path} 第 {line_no} 行不是合法 JSON: {exc.msg}") from exc
    return records


def build_strata(
    records: list[object],
    *,
    expected_tasks: list[str] | None = None,
    strict: bool = True,
) -> tuple[dict[str, TaskStratum], LoadSummary]:
    """校验记录并构建分层任务清单。

    strict=True（默认）时，任何缺失字段/非法难度都会立即抛出业务异常；
    strict=False 时拒绝非法记录但继续加载，用于加载摘要演示，被拒绝样本
    一律不会进入训练批次。
    """

    strata: dict[str, TaskStratum] = {}
    rejected: list[dict[str, str]] = []
    accepted = 0

    for index, record in enumerate(records):
        try:
            sample = _validate_record(record, index, strict_difficulty=strict)
        except Exception:
            if strict:
                raise
            exc = record if isinstance(record, dict) else {}
            rejected.append(
                {
                    "sample_id": str(exc.get("sample_id", f"index-{index}")),
                    "reason": type(exc).__name__,
                }
            )
            continue

        if expected_tasks is not None and sample.task not in expected_tasks:
            if strict:
                raise UnknownTaskError(
                    f"样本 {sample.sample_id} 属于清单外任务 {sample.task!r}",
                    sample_id=sample.sample_id,
                )
            rejected.append({"sample_id": sample.sample_id, "reason": "E_UNKNOWN_TASK"})
            continue

        stratum = strata.setdefault(sample.task, TaskStratum(task=sample.task))
        stratum.samples.append(sample)
        stratum.difficulty_counts[sample.difficulty] += 1
        accepted += 1

    task_summary: dict[str, dict[str, object]] = {}
    for task_name in sorted(strata):
        stratum = strata[task_name]
        incomplete = [level for level, count in stratum.difficulty_counts.items() if count == 0]
        task_summary[task_name] = {
            "sample_count": stratum.count,
            "difficulty_distribution": dict(stratum.difficulty_counts),
            "sample_ids": stratum.sample_ids(),
            "difficulty_complete": not incomplete,
            "missing_difficulty_levels": incomplete,
        }

    summary = LoadSummary(
        total_records=len(records),
        accepted=accepted,
        rejected=len(rejected),
        tasks=task_summary,
        rejected_records=rejected,
    )
    return strata, summary


def assert_difficulty_complete(strata: dict[str, TaskStratum]) -> None:
    """要求每个任务内部 易/中/难 三个难度等级均有样本。"""

    for task_name in sorted(strata):
        stratum = strata[task_name]
        missing = [level for level, count in stratum.difficulty_counts.items() if count == 0]
        if missing:
            raise SchemaError(
                f"任务 {task_name} 难度标签不完整，缺失等级: {missing}（共 {stratum.count} 条样本）"
            )


def load_dataset(
    path: str | Path,
    *,
    expected_tasks: list[str] | None = None,
    strict: bool = True,
) -> tuple[dict[str, TaskStratum], LoadSummary]:
    records = read_jsonl(path)
    strata, summary = build_strata(records, expected_tasks=expected_tasks, strict=strict)
    if not strata:
        raise SchemaError(f"{path} 未加载到任何合法样本")
    assert_difficulty_complete(strata)
    return strata, summary
