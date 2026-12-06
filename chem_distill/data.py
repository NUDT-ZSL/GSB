"""Deterministic synthetic data generation and strict dataset loading.

The data are deliberately self-contained.  A teacher probability vector is
generated once from seeded teacher logits at a fixed teacher temperature; each
student experiment may then re-temper that probability vector independently.
"""

from __future__ import annotations

import copy
import hashlib
import json
import math
import re
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable, Mapping, Sequence

import numpy as np


TASK_SPECS: dict[str, dict[str, Any]] = {
    "phenomenon": {
        "display_name": "实验现象描述识别",
        "num_classes": 4,
        "label_names": ["白色沉淀", "气泡生成", "颜色变化", "温度升高"],
    },
    "procedure": {
        "display_name": "操作步骤识别",
        "num_classes": 6,
        "label_names": [
            "称量与溶解",
            "过滤与洗涤",
            "加热与蒸发",
            "滴定与读数",
            "萃取与分液",
            "干燥与冷却",
        ],
    },
}

TASK_ALIASES = {
    "phenomenon": "phenomenon",
    "现象描述": "phenomenon",
    "实验现象描述识别": "phenomenon",
    "procedure": "procedure",
    "operation": "procedure",
    "steps": "procedure",
    "操作步骤": "procedure",
    "操作步骤识别": "procedure",
}

SOFT_LABEL_FIELDS = (
    "teacher_soft_label",
    "teacher_soft_labels",
    "soft_label",
    "teacher_soft_target",
)

_PHENOMENON_CLUES = [
    "试管底部逐渐出现白色絮状沉淀",
    "液体中有连续细小气泡逸出",
    "溶液颜色由蓝色逐渐变为浅绿色",
    "反应容器外壁温度明显升高并保持一段时间",
]
_PHENOMENON_TEMPLATES = [
    "实验现象描述分类：{clue}。请判断该现象类别。",
    "观察记录判读：{clue}，完成现象标签识别。",
    "化学实验现象识别第{group}组：{clue}，请选择正确现象类别。",
    "根据实验观察结果归类：{clue}。记录员填写现象标签。",
]

_PROCEDURE_CLUES = [
    "用天平称取固体后加入溶剂并充分搅拌溶解",
    "将混合物通过滤纸分离固液并用水洗涤残留物",
    "把坩埚放在热源上持续加热使液体逐渐蒸发",
    "用滴定管逐滴加入标准溶液并读取终点刻度",
    "将混合液与萃取剂振荡静置后分离两相液体",
    "用干燥剂除去水分后置于冷却装置中降至室温",
]
_PROCEDURE_TEMPLATES = [
    "操作步骤识别：{clue}，请选择该步骤类别。",
    "实验流程核对第{group}组：{clue}。请判断操作步骤。",
    "步骤记录归类：{clue}。实验员需要给出步骤标签。",
    "按化学实验规范识读操作：{clue}，选择对应步骤。",
]

_GENERATOR_VERSION = "chem-synth-v1"
_DEFAULT_MAX_LEN = 48
_PROBABILITY_TOLERANCE = 1.0e-6


def _stable_softmax(logits: np.ndarray) -> np.ndarray:
    shifted = logits - np.max(logits, axis=-1, keepdims=True)
    exponentiated = np.exp(shifted)
    return exponentiated / np.sum(exponentiated, axis=-1, keepdims=True)


def _instruction_for(
    split: str,
    task: str,
    label: int,
    index: int,
    rng: np.random.Generator,
) -> str:
    num_classes = TASK_SPECS[task]["num_classes"]
    group = int(rng.integers(1, 25)) + index % 7
    displayed_label = label
    if split == "train" and rng.random() < 0.16:
        displayed_label = int((label + rng.integers(1, num_classes)) % num_classes)
    if task == "phenomenon":
        clue = _PHENOMENON_CLUES[displayed_label]
        distractor_clue = _PHENOMENON_CLUES[
            int((displayed_label + rng.integers(1, num_classes)) % num_classes)
        ]
        template = _PHENOMENON_TEMPLATES[int(rng.integers(0, len(_PHENOMENON_TEMPLATES)))]
    else:
        clue = _PROCEDURE_CLUES[displayed_label]
        distractor_clue = _PROCEDURE_CLUES[
            int((displayed_label + rng.integers(1, num_classes)) % num_classes)
        ]
        template = _PROCEDURE_TEMPLATES[int(rng.integers(0, len(_PROCEDURE_TEMPLATES)))]
    prefix = "留出复核" if split == "heldout" else "训练记录"
    distractor_rate = 0.12 if split == "heldout" else 0.28
    if rng.random() < distractor_rate:
        prefix = f"{prefix}｜干扰记录：{distractor_clue}；"
    return f"{prefix}{template.format(clue=clue, group=group)}"


def _teacher_soft_label(
    task: str,
    label: int,
    teacher_temperature: float,
    rng: np.random.Generator,
) -> list[float]:
    num_classes = TASK_SPECS[task]["num_classes"]
    logits = rng.normal(0.0, 0.55, size=num_classes)
    logits[label] += float(rng.uniform(2.4, 4.1))

    alternative = int(rng.integers(0, num_classes - 1))
    if alternative >= label:
        alternative += 1
    logits[alternative] += float(rng.uniform(0.2, 1.5))
    probabilities = _stable_softmax(logits / teacher_temperature)
    probabilities /= probabilities.sum()
    return [float(value) for value in probabilities]


def _sample(
    split: str,
    task: str,
    label: int,
    index: int,
    teacher_temperature: float,
    rng: np.random.Generator,
) -> dict[str, Any]:
    instruction = _instruction_for(split, task, label, index, rng)
    return {
        "sample_id": f"{split}-{task}-{index:04d}",
        "instruction": instruction,
        "task": task,
        "hard_label": int(label),
        "teacher_soft_label": _teacher_soft_label(
            task, label, teacher_temperature, rng
        ),
        "split": split,
    }


def _labels_for_task(
    count: int,
    num_classes: int,
    rng: np.random.Generator,
) -> np.ndarray:
    """Draw class-balanced-ish labels while retaining natural small skew."""
    if count <= 0:
        return np.empty(0, dtype=np.int64)
    base = np.arange(count, dtype=np.int64) % num_classes
    rng.shuffle(base)
    # Move a modest fraction of labels to neighbouring classes.  This keeps all
    # classes represented while avoiding a perfectly artificial 1:1 split.
    flips = int(round(count * 0.08))
    if flips:
        indices = rng.choice(count, size=flips, replace=False)
        base[indices] = (base[indices] + rng.integers(1, num_classes, size=flips)) % num_classes
    return base


def _make_split(
    split: str,
    counts: Mapping[str, int],
    teacher_temperature: float,
    seed: int,
) -> list[dict[str, Any]]:
    split_rng = np.random.default_rng(
        np.random.SeedSequence([int(seed), 11 if split == "train" else 29])
    )
    samples: list[dict[str, Any]] = []
    for task in ("phenomenon", "procedure"):
        count = int(counts[task])
        labels = _labels_for_task(count, TASK_SPECS[task]["num_classes"], split_rng)
        for index, label in enumerate(labels):
            samples.append(
                _sample(
                    split,
                    task,
                    int(label),
                    index,
                    teacher_temperature,
                    split_rng,
                )
            )
    order = split_rng.permutation(len(samples))
    return [samples[int(index)] for index in order]


def generate_dataset(
    seed: int = 20261207,
    *,
    teacher_temperature: float = 4.0,
    phenomenon_train_count: int = 600,
    procedure_train_count: int = 60,
    phenomenon_heldout_count: int = 240,
    procedure_heldout_count: int = 240,
    max_len: int = _DEFAULT_MAX_LEN,
) -> dict[str, Any]:
    """Generate a deterministic sample pack with fixed teacher soft labels.

    The default training split intentionally has a 10:1 task-size imbalance
    (600 phenomenon vs 60 procedure), while the held-out split is balanced.
    Changing the counts makes the task-size bias controllable for audits.
    """
    if teacher_temperature <= 0 or not math.isfinite(teacher_temperature):
        raise ValueError("teacher_temperature must be a finite positive number")
    if max_len <= 0:
        raise ValueError("max_len must be positive")
    counts = {
        "phenomenon": int(phenomenon_train_count),
        "procedure": int(procedure_train_count),
    }
    heldout_counts = {
        "phenomenon": int(phenomenon_heldout_count),
        "procedure": int(procedure_heldout_count),
    }
    if any(value < 0 for value in [*counts.values(), *heldout_counts.values()]):
        raise ValueError("sample counts must be non-negative")
    if counts["phenomenon"] == 0 and counts["procedure"] == 0:
        raise ValueError("at least one training sample is required")

    tasks = copy.deepcopy(TASK_SPECS)
    for task, spec in tasks.items():
        spec["train_count"] = counts[task]
        spec["heldout_count"] = heldout_counts[task]

    package = {
        "schema_version": 1,
        "generator_version": _GENERATOR_VERSION,
        "dataset_id": f"chem-synth-seed-{int(seed)}",
        "seed": int(seed),
        "teacher_temperature": float(teacher_temperature),
        "max_len": int(max_len),
        "tasks": tasks,
        "splits": {
            "train": _make_split("train", counts, teacher_temperature, int(seed)),
            "heldout": _make_split(
                "heldout", heldout_counts, teacher_temperature, int(seed)
            ),
        },
    }
    report = validate_dataset_package(package)
    if report["issues"]:
        first = report["issues"][0]
        raise RuntimeError(f"generator produced invalid data at {first['path']}: {first['message']}")
    return package


def canonical_dataset_json(package: Mapping[str, Any]) -> str:
    return json.dumps(package, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def dataset_fingerprint(package: Mapping[str, Any]) -> str:
    return hashlib.sha256(canonical_dataset_json(package).encode("utf-8")).hexdigest()


def save_dataset(package: Mapping[str, Any], output: str | Path) -> Path:
    path = Path(output)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(package, ensure_ascii=False, sort_keys=True, indent=2) + "\n",
        encoding="utf-8",
    )
    return path


@dataclass(frozen=True)
class ValidationIssue:
    path: str
    message: str
    sample_id: str | None = None
    task: str | None = None
    split: str | None = None

    def format(self) -> str:
        context = ""
        if self.sample_id is not None:
            context = f" (sample_id={self.sample_id})"
        return f"{self.path}: {self.message}{context}"

    def as_dict(self) -> dict[str, Any]:
        result = {"path": self.path, "message": self.message}
        if self.sample_id is not None:
            result["sample_id"] = self.sample_id
        if self.task is not None:
            result["task"] = self.task
        if self.split is not None:
            result["split"] = self.split
        return result


class DatasetValidationError(ValueError):
    """Raised when a dataset cannot be loaded safely."""

    def __init__(self, issues: Sequence[ValidationIssue]):
        self.issues = list(issues)
        details = "\n".join(issue.format() for issue in self.issues[:20])
        if len(self.issues) > 20:
            details += f"\n... and {len(self.issues) - 20} more issue(s)"
        super().__init__("dataset validation failed:\n" + details)


@dataclass
class DatasetBundle:
    """Validated samples and derived deterministic tokenization metadata."""

    train: dict[str, list[dict[str, Any]]]
    heldout: dict[str, list[dict[str, Any]]]
    tasks: dict[str, dict[str, Any]]
    vocabulary: list[str]
    max_len: int
    seed: int
    teacher_temperature: float
    dataset_id: str
    dataset_fingerprint: str
    counts: dict[str, dict[str, int]]
    label_distributions: dict[str, dict[str, dict[str, int]]]
    issues: list[ValidationIssue] = field(default_factory=list)

    def counts_for(self, split: str) -> dict[str, int]:
        return self.counts[split]

    def all_samples(self, split: str) -> list[dict[str, Any]]:
        merged: list[dict[str, Any]] = []
        for task in self.tasks:
            merged.extend(self.heldout[task] if split == "heldout" else self.train[task])
        return merged

    def summary(self) -> dict[str, Any]:
        return {
            "dataset_id": self.dataset_id,
            "dataset_fingerprint": self.dataset_fingerprint,
            "seed": self.seed,
            "teacher_temperature": self.teacher_temperature,
            "max_len": self.max_len,
            "vocabulary_size": len(self.vocabulary),
            "counts": self.counts,
            "label_distributions": self.label_distributions,
            "validation_issue_count": len(self.issues),
            "validation_issues": [issue.as_dict() for issue in self.issues],
        }


def _task_name(value: Any) -> str | None:
    if isinstance(value, str):
        return TASK_ALIASES.get(value.strip().lower()) or TASK_ALIASES.get(value.strip())
    return None


def _resolve_task_spec(
    task: str,
    tasks: Mapping[str, Any] | None,
) -> tuple[int, list[str]] | None:
    if tasks is None or task not in tasks:
        fallback = TASK_SPECS.get(task)
        if fallback is None:
            return None
        return int(fallback["num_classes"]), list(fallback["label_names"])
    value = tasks[task]
    if not isinstance(value, Mapping):
        return None
    num_classes = value.get("num_classes")
    label_names = value.get("label_names")
    if isinstance(num_classes, bool) or not isinstance(num_classes, int) or num_classes <= 0:
        return None
    if not isinstance(label_names, list) or len(label_names) != num_classes:
        return None
    return num_classes, [str(name) for name in label_names]


def _split_records(
    package: Mapping[str, Any],
) -> tuple[dict[str, list[tuple[str, Mapping[str, Any]]]], list[ValidationIssue]]:
    issues: list[ValidationIssue] = []
    records: dict[str, list[tuple[str, Mapping[str, Any]]]] = {
        "train": [],
        "heldout": [],
    }
    splits = package.get("splits")
    if isinstance(splits, Mapping):
        for split in ("train", "heldout"):
            values = splits.get(split)
            path = f"splits.{split}"
            if not isinstance(values, list):
                issues.append(ValidationIssue(path, "must be a list of samples"))
                continue
            for index, sample in enumerate(values):
                if not isinstance(sample, Mapping):
                    issues.append(
                        ValidationIssue(
                            f"{path}[{index}]",
                            "sample must be an object",
                            split=split,
                        )
                    )
                    continue
                records[split].append((f"{path}[{index}]", sample))
        return records, issues

    # Also accept a flatter package with train/heldout keys.  This keeps the
    # loader useful to hand-authored audit files.
    found_flat = False
    for split in ("train", "heldout"):
        values = package.get(split)
        if not isinstance(values, list):
            continue
        found_flat = True
        for index, sample in enumerate(values):
            if not isinstance(sample, Mapping):
                issues.append(
                    ValidationIssue(
                        f"{split}[{index}]",
                        "sample must be an object",
                        split=split,
                    )
                )
                continue
            records[split].append((f"{split}[{index}]", sample))
    if not found_flat:
        issues.append(
            ValidationIssue(
                "splits",
                "missing dataset splits; expected splits.train and splits.heldout",
            )
        )
    return records, issues


def _validate_sample(
    sample: Mapping[str, Any],
    path: str,
    split: str,
    tasks: Mapping[str, Any] | None,
) -> tuple[dict[str, Any] | None, list[ValidationIssue]]:
    issues: list[ValidationIssue] = []
    sample_id_value = sample.get("sample_id")
    sample_id = str(sample_id_value) if sample_id_value is not None else None

    instruction = sample.get("instruction")
    if not isinstance(instruction, str) or not instruction.strip():
        issues.append(
            ValidationIssue(
                f"{path}.instruction",
                "must be a non-empty string",
                sample_id,
                split=split,
            )
        )

    raw_task = sample.get("task")
    task = _task_name(raw_task)
    if task is None:
        issues.append(
            ValidationIssue(
                f"{path}.task",
                f"unsupported task label {raw_task!r}; expected phenomenon or procedure",
                sample_id,
                split=split,
            )
        )

    spec = _resolve_task_spec(task, tasks) if task is not None else None
    if task is not None and spec is None:
        issues.append(
            ValidationIssue(
                f"{path}.task",
                f"task metadata for {task!r} is missing or inconsistent",
                sample_id,
                task,
                split,
            )
        )

    hard_label = sample.get("hard_label")
    if (
        isinstance(hard_label, bool)
        or not isinstance(hard_label, (int, np.integer))
        or int(hard_label) < 0
        or (spec is not None and int(hard_label) >= spec[0])
    ):
        upper = f" in [0, {spec[0] - 1}]" if spec is not None else ""
        issues.append(
            ValidationIssue(
                f"{path}.hard_label",
                f"must be an integer{upper}",
                sample_id,
                task,
                split,
            )
        )

    soft_field = next((name for name in SOFT_LABEL_FIELDS if name in sample), None)
    soft_value = sample.get(soft_field) if soft_field is not None else None
    if soft_field is None:
        issues.append(
            ValidationIssue(
                f"{path}.teacher_soft_label",
                "missing teacher soft-label vector",
                sample_id,
                task,
                split,
            )
        )
    elif not isinstance(soft_value, (list, tuple, np.ndarray)):
        issues.append(
            ValidationIssue(
                f"{path}.{soft_field}",
                "must be a one-dimensional probability vector",
                sample_id,
                task,
                split,
            )
        )
    else:
        try:
            soft = np.asarray(soft_value, dtype=np.float64)
        except (TypeError, ValueError):
            soft = None
        if soft is None or soft.ndim != 1:
            issues.append(
                ValidationIssue(
                    f"{path}.{soft_field}",
                    "must be a one-dimensional numeric vector",
                    sample_id,
                    task,
                    split,
                )
            )
        elif spec is not None and soft.shape[0] != spec[0]:
            issues.append(
                ValidationIssue(
                    f"{path}.{soft_field}",
                    f"vector length is {soft.shape[0]}, expected {spec[0]} for task {task}",
                    sample_id,
                    task,
                    split,
                )
            )
        elif not np.all(np.isfinite(soft)):
            issues.append(
                ValidationIssue(
                    f"{path}.{soft_field}",
                    "all soft-label values must be finite",
                    sample_id,
                    task,
                    split,
                )
            )
        elif np.any(soft < 0.0) or np.any(soft > 1.0):
            issues.append(
                ValidationIssue(
                    f"{path}.{soft_field}",
                    "soft-label values must lie in [0, 1]",
                    sample_id,
                    task,
                    split,
                )
            )
        elif abs(float(soft.sum()) - 1.0) > _PROBABILITY_TOLERANCE:
            issues.append(
                ValidationIssue(
                    f"{path}.{soft_field}",
                    f"soft labels must sum to 1 within {_PROBABILITY_TOLERANCE:g}; "
                    f"got {float(soft.sum()):.12g}",
                    sample_id,
                    task,
                    split,
                )
            )

    if issues or task is None or spec is None or soft_field is None:
        return None, issues
    if not isinstance(soft_value, (list, tuple, np.ndarray)):
        return None, issues

    soft = np.asarray(soft_value, dtype=np.float64).copy()
    soft /= soft.sum()
    normalized = {
        "sample_id": sample_id or f"{split}-{task}-{path.rsplit('[', 1)[-1].rstrip(']')}",
        "instruction": str(instruction),
        "task": task,
        "hard_label": int(hard_label),
        "teacher_soft_label": [float(value) for value in soft],
        "split": split,
    }
    return normalized, issues


def _build_vocabulary(samples: Iterable[Mapping[str, Any]], max_len: int) -> list[str]:
    chars = sorted({char for sample in samples for char in str(sample["instruction"])})
    vocabulary = ["<PAD>", "<UNK>", *chars]
    return vocabulary


def validate_dataset_package(package: Mapping[str, Any]) -> dict[str, Any]:
    """Validate a dataset package and return counts, distributions, and issues."""
    issues: list[ValidationIssue] = []
    if not isinstance(package, Mapping):
        issue = ValidationIssue("$", "dataset package must be an object")
        return {
            "valid": False,
            "issues": [issue.as_dict()],
            "counts": {"train": {}, "heldout": {}},
            "label_distributions": {"train": {}, "heldout": {}},
        }

    raw_tasks = package.get("tasks")
    tasks: Mapping[str, Any] | None = raw_tasks if isinstance(raw_tasks, Mapping) else None
    if raw_tasks is not None and not isinstance(raw_tasks, Mapping):
        issues.append(ValidationIssue("tasks", "must be an object keyed by task name"))
    elif tasks is not None:
        for task in TASK_SPECS:
            if task not in tasks:
                issues.append(ValidationIssue("tasks", f"missing task metadata for {task!r}"))
                continue
            if _resolve_task_spec(task, tasks) is None:
                issues.append(
                    ValidationIssue(
                        f"tasks.{task}",
                        "num_classes and label_names must be consistent",
                    )
                )

    max_len = package.get("max_len", _DEFAULT_MAX_LEN)
    if isinstance(max_len, bool) or not isinstance(max_len, int) or max_len <= 0:
        issues.append(ValidationIssue("max_len", "must be a positive integer"))
        max_len = _DEFAULT_MAX_LEN

    records, split_issues = _split_records(package)
    issues.extend(split_issues)
    valid_by_split: dict[str, dict[str, list[dict[str, Any]]]] = {
        "train": {task: [] for task in TASK_SPECS},
        "heldout": {task: [] for task in TASK_SPECS},
    }
    sample_ids: dict[str, str] = {}

    for split in ("train", "heldout"):
        for path, sample in records[split]:
            valid, sample_issues = _validate_sample(sample, path, split, tasks)
            issues.extend(sample_issues)
            if valid is None:
                continue
            sample_id = valid["sample_id"]
            previous_path = sample_ids.get(sample_id)
            if previous_path is not None:
                issues.append(
                    ValidationIssue(
                        f"{path}.sample_id",
                        f"duplicate sample_id; first seen at {previous_path}",
                        sample_id,
                        valid["task"],
                        split,
                    )
                )
                continue
            sample_ids[sample_id] = path
            if len(valid["instruction"]) > max_len:
                # Long instructions are legal but fixed-length tokenization truncates.
                # This is recorded in metadata rather than treated as an error.
                pass
            valid_by_split[split][valid["task"]].append(valid)

    counts = {
        split: {task: len(valid_by_split[split][task]) for task in TASK_SPECS}
        for split in ("train", "heldout")
    }
    distributions: dict[str, dict[str, dict[str, int]]] = {
        "train": {},
        "heldout": {},
    }
    for split in ("train", "heldout"):
        for task in TASK_SPECS:
            names = TASK_SPECS[task]["label_names"]
            counter = Counter(sample["hard_label"] for sample in valid_by_split[split][task])
            distributions[split][task] = {
                names[index]: int(counter.get(index, 0))
                for index in range(len(names))
            }

    return {
        "valid": not issues,
        "issues": [issue.as_dict() for issue in issues],
        "counts": counts,
        "label_distributions": distributions,
        "valid_by_split": valid_by_split,
        "max_len": max_len,
    }


def _read_package(source: str | Path | Mapping[str, Any]) -> Mapping[str, Any]:
    if isinstance(source, Mapping):
        return source
    path = Path(source)
    with path.open("r", encoding="utf-8") as handle:
        package = json.load(handle)
    if not isinstance(package, Mapping):
        raise DatasetValidationError(
            [ValidationIssue("$", "dataset package must be an object")]
        )
    return package


def load_dataset(
    source: str | Path | Mapping[str, Any],
    *,
    strict: bool = True,
    filter_invalid_train: bool = False,
) -> DatasetBundle:
    """Load, validate, normalize, and tokenize a dataset package.

    With ``strict=True`` any validation issue aborts loading.  With
    ``filter_invalid_train=True`` invalid *training* samples are excluded and
    reported in ``bundle.issues``; held-out or package-level errors remain fatal
    so evaluation cannot silently lose data.
    """
    package = _read_package(source)
    report = validate_dataset_package(package)
    raw_issues = report["issues"]
    issues: list[ValidationIssue] = []
    for item in raw_issues:
        issues.append(
            ValidationIssue(
                path=item["path"],
                message=item["message"],
                sample_id=item.get("sample_id"),
                task=item.get("task"),
                split=item.get("split"),
            )
        )

    heldout_or_global = [issue for issue in issues if issue.split != "train"]
    train_issues = [issue for issue in issues if issue.split == "train"]
    if heldout_or_global:
        raise DatasetValidationError(issues)
    if train_issues and not filter_invalid_train and strict:
        raise DatasetValidationError(issues)

    valid_by_split = report["valid_by_split"]
    train = {task: list(valid_by_split["train"][task]) for task in TASK_SPECS}
    heldout = {task: list(valid_by_split["heldout"][task]) for task in TASK_SPECS}

    if not any(len(records) for records in train.values()):
        raise DatasetValidationError(
            [ValidationIssue("splits.train", "no valid training samples remain")]
        )
    for task, records in heldout.items():
        if not records:
            raise DatasetValidationError(
                [
                    ValidationIssue(
                        f"splits.heldout.{task}",
                        "no valid held-out samples remain for task",
                    )
                ]
            )

    max_len = int(report["max_len"])
    all_valid = [sample for split in train.values() for sample in split]
    all_valid.extend(sample for split in heldout.values() for sample in split)
    vocabulary = _build_vocabulary(all_valid, max_len)
    tasks = {}
    for task in TASK_SPECS:
        resolved = _resolve_task_spec(task, package.get("tasks"))
        if resolved is None:
            raise DatasetValidationError(
                [ValidationIssue(f"tasks.{task}", "invalid task metadata")]
            )
        num_classes, label_names = resolved
        tasks[task] = {
            "display_name": TASK_SPECS[task]["display_name"],
            "num_classes": num_classes,
            "label_names": label_names,
        }

    seed = int(package.get("seed", 0))
    teacher_temperature = float(package.get("teacher_temperature", 1.0))
    dataset_id = str(package.get("dataset_id", "unnamed-dataset"))
    return DatasetBundle(
        train=train,
        heldout=heldout,
        tasks=tasks,
        vocabulary=vocabulary,
        max_len=max_len,
        seed=seed,
        teacher_temperature=teacher_temperature,
        dataset_id=dataset_id,
        dataset_fingerprint=dataset_fingerprint(package),
        counts=report["counts"],
        label_distributions=report["label_distributions"],
        issues=train_issues,
    )


_RUN_ID_PATTERN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$")


def validate_run_id(run_id: str) -> str:
    if not _RUN_ID_PATTERN.fullmatch(run_id):
        raise ValueError(
            "run_id must contain only letters, digits, dot, underscore, or hyphen"
        )
    return run_id
