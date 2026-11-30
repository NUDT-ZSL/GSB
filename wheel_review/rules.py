from __future__ import annotations

import csv
import io
import re
from dataclasses import dataclass
from pathlib import Path

from .models import KNOWN_STATES


REQUIRED_COLUMNS = ("源状态", "目标状态", "是否允许")
OPTIONAL_COLUMNS = ("条件说明",)

_TRUE_VALUES = {"是", "允许", "true", "yes", "y", "1"}
_FALSE_VALUES = {"否", "不允许", "false", "no", "n", "0"}
@dataclass
class RuleTableError(ValueError):
    path: str
    errors: list[tuple[int, str]]

    def __str__(self) -> str:
        details = "; ".join(f"第 {line} 行：{message}" for line, message in self.errors)
        return f"规则表加载失败（{self.path}）：{details}"


@dataclass(frozen=True)
class TransitionRule:
    line_number: int
    source: str
    target: str
    allowed: bool
    condition: str

    @property
    def rule_id(self) -> str:
        return f"R{self.line_number:03d}"

    @property
    def required_states(self) -> tuple[str, ...]:
        if not self.condition:
            return ()
        required: list[str] = []
        for match in re.finditer(
            r"(?:必须|需|须|应|先)?(?:经过|途经|包含|包含有|存在)([^；;。]*)",
            self.condition,
        ):
            tail = match.group(1)
            for state in KNOWN_STATES:
                if (
                    state in tail
                    and state not in {self.source, self.target}
                    and state not in required
                ):
                    required.append(state)
        return tuple(required)

    def condition_met(self, intermediate_states: list[str]) -> bool:
        return all(state in intermediate_states for state in self.required_states)

    def describe(self) -> str:
        permission = "允许" if self.allowed else "禁止"
        suffix = f"；条件：{self.condition}" if self.condition else ""
        return (
            f"{self.source} -> {self.target}（{permission}，"
            f"规则表第 {self.line_number} 行{suffix}）"
        )

    def to_dict(self) -> dict:
        return {
            "rule_id": self.rule_id,
            "line_number": self.line_number,
            "source": self.source,
            "target": self.target,
            "allowed": self.allowed,
            "condition": self.condition,
            "required_states": list(self.required_states),
        }


@dataclass
class RuleTable:
    path: str
    rules: list[TransitionRule]
    columns: tuple[str, ...]

    def matching(self, source: str, target: str) -> list[TransitionRule]:
        return [
            rule
            for rule in self.rules
            if rule.source == source and rule.target == target
        ]

    def to_dict(self) -> dict:
        return {
            "path": self.path,
            "columns": list(self.columns),
            "rules": [rule.to_dict() for rule in self.rules],
        }


def _detect_delimiter(header: str) -> str:
    candidates = (",", "\t", "|", "，")
    counts = {delimiter: header.count(delimiter) for delimiter in candidates}
    delimiter = max(candidates, key=counts.get)
    return delimiter if counts[delimiter] else ","


def load_rule_table(path: str | Path) -> RuleTable:
    file_path = Path(path)
    try:
        text = file_path.read_text(encoding="utf-8-sig")
    except UnicodeDecodeError as exc:
        raise RuleTableError(str(file_path), [(1, "文件不是有效的 UTF-8 编码")]) from exc
    except OSError as exc:
        raise RuleTableError(str(file_path), [(1, f"无法读取规则表：{exc}")]) from exc

    if not text.strip():
        raise RuleTableError(str(file_path), [(1, "规则表为空")])

    first_line = next((line for line in text.splitlines() if line.strip()), "")
    delimiter = _detect_delimiter(first_line)
    reader = csv.reader(io.StringIO(text), delimiter=delimiter)
    errors: list[tuple[int, str]] = []
    columns: list[str] | None = None
    header_line = 1
    rules: list[TransitionRule] = []
    invalid_header = False

    for row in reader:
        line_number = reader.line_num
        if not row or all(not field.strip() for field in row):
            continue
        if columns is None:
            columns = [field.strip().lstrip("\ufeff") for field in row]
            header_line = line_number
            missing = [column for column in REQUIRED_COLUMNS if column not in columns]
            if missing:
                invalid_header = True
                errors.append(
                    (
                        line_number,
                        "缺少必填列：" + "、".join(missing)
                        + f"（必填列：{'、'.join(REQUIRED_COLUMNS)}）",
                    )
                )
            continue

        if invalid_header:
            continue

        if len(row) != len(columns):
            errors.append(
                (
                    line_number,
                    f"列数不匹配：期望 {len(columns)} 列，实际 {len(row)} 列",
                )
            )
            continue

        data = {
            column: row[index].strip()
            for index, column in enumerate(columns)
        }
        missing_values = [
            column
            for column in REQUIRED_COLUMNS
            if not data.get(column)
        ]
        if missing_values:
            errors.append(
                (
                    line_number,
                    "必填单元格为空：" + "、".join(missing_values),
                )
            )
            continue

        source = data["源状态"]
        target = data["目标状态"]
        if source not in KNOWN_STATES:
            errors.append((line_number, f"未知源状态：{source}"))
        if target not in KNOWN_STATES:
            errors.append((line_number, f"未知目标状态：{target}"))

        allow_raw = data["是否允许"].lower()
        if allow_raw in _TRUE_VALUES:
            allowed = True
        elif allow_raw in _FALSE_VALUES:
            allowed = False
        else:
            errors.append(
                (
                    line_number,
                    f"“是否允许”值无效：{data['是否允许']}（应为是/否）",
                )
            )
            continue

        if source in KNOWN_STATES and target in KNOWN_STATES:
            rules.append(
                TransitionRule(
                    line_number=line_number,
                    source=source,
                    target=target,
                    allowed=allowed,
                    condition=data.get("条件说明", ""),
                )
            )

    if columns is None:
        errors.append((1, "缺少表头"))
    if errors:
        raise RuleTableError(str(file_path), errors)
    if not rules:
        raise RuleTableError(str(file_path), [(header_line, "规则表没有有效规则行")])

    return RuleTable(path=str(file_path), rules=rules, columns=tuple(columns or ()))
