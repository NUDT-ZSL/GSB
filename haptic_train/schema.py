from __future__ import annotations

import math
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Sequence

import numpy as np

from .errors import SampleFormatError

MAX_SEQUENCE_LENGTH = 256
FIELD_COUNT = 7

_INTEGER_RE = re.compile(r"^[+-]?\d+$")
_NUMBER_RE = re.compile(r"[+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?$")
_TOKEN_RE = re.compile(r"[+-]?\d+")


@dataclass(frozen=True)
class Record:
    record_id: int
    line_number: int
    label: int
    length: int
    indices: tuple[int, ...]
    mask: tuple[int, ...]
    tail_padding: int
    order_number: int
    weight: float

    @property
    def valid_positions(self) -> tuple[int, ...]:
        return tuple(position for position, value in enumerate(self.mask) if value == 1)

    @property
    def valid_count(self) -> int:
        return sum(self.mask)

    @property
    def weighted_valid_contacts(self) -> float:
        return self.weight * self.valid_count

    @property
    def weighted_tail_slots(self) -> float:
        return self.weight * self.tail_padding


def _parse_integer(raw: str, line_number: int, field_name: str, *, non_negative: bool = True) -> int:
    text = raw.strip()
    if not _INTEGER_RE.match(text):
        raise SampleFormatError(line_number, f"{field_name}必须是整数，实际为 {raw!r}")
    value = int(text)
    if non_negative and value < 0:
        raise SampleFormatError(line_number, f"{field_name}不能为负数，实际为 {value}")
    return value


def _parse_weight(raw: str, line_number: int) -> float:
    text = raw.strip()
    if not _NUMBER_RE.match(text):
        raise SampleFormatError(line_number, f"样本权重必须是有限非负数值，实际为 {raw!r}")
    value = float(text)
    if not math.isfinite(value) or value < 0.0:
        raise SampleFormatError(line_number, f"样本权重必须是有限非负数值，实际为 {raw!r}")
    return value


def _parse_index_sequence(raw: str, line_number: int, declared_length: int) -> tuple[int, ...]:
    text = raw.strip()
    if not text:
        return ()

    compact = text.replace("[", " ").replace("]", " ").replace("(", " ").replace(")", " ")
    if any(separator in text for separator in (",", ";", "|", " ", "\t")):
        tokens = _TOKEN_RE.findall(compact)
        values = tuple(int(token) for token in tokens)
    elif re.fullmatch(r"[+-]?\d+", text):
        values = (int(text),)
    else:
        raise SampleFormatError(
            line_number,
            "触点索引序列无法解析；请使用逗号或空白分隔的整数列表，空序列请留空",
        )

    if len(values) != declared_length:
        raise SampleFormatError(
            line_number,
            f"触点索引实际有 {len(values)} 项，但声明触点序列长度为 {declared_length}",
        )
    return values


def _parse_mask(raw: str, line_number: int, declared_length: int) -> tuple[int, ...]:
    text = raw.strip()
    if not text:
        if declared_length == 0:
            return ()
        raise SampleFormatError(line_number, "有效触点掩码不能为空且长度必须与触点序列长度一致")

    bit_compact = re.sub(r"[\s,;|[\\]()]", "", text)
    if re.fullmatch(r"[01]+", bit_compact) and len(bit_compact) == declared_length:
        return tuple(int(bit) for bit in bit_compact)

    tokens = _TOKEN_RE.findall(text)
    if not tokens:
        raise SampleFormatError(line_number, "有效触点掩码无法解析；请使用 0/1 位串或分隔的 0/1 列表")
    values = tuple(int(token) for token in tokens)
    if any(value not in (0, 1) for value in values):
        raise SampleFormatError(line_number, "有效触点掩码只能包含 0 和 1")
    if len(values) != declared_length:
        raise SampleFormatError(
            line_number,
            f"有效触点掩码实际有 {len(values)} 项，但声明触点序列长度为 {declared_length}",
        )
    return values


def parse_samples(
    path: str | Path,
    *,
    vocab_size: int | None = None,
    num_classes: int | None = None,
    max_sequence_length: int = MAX_SEQUENCE_LENGTH,
) -> list[Record]:
    sample_path = Path(path)
    records: list[Record] = []

    try:
        handle = sample_path.open("r", encoding="utf-8-sig", newline="")
    except OSError as exc:
        raise SampleFormatError(1, f"无法读取样本文件：{exc}", sample_path) from exc

    with handle:
        for line_number, raw_line in enumerate(handle, start=1):
            line = raw_line.rstrip("\r\n")
            if not line.strip():
                raise SampleFormatError(
                    line_number,
                    "存在空行；每条记录必须占一行且包含 7 个制表分隔字段",
                    sample_path,
                )

            fields = line.split("\t")
            if len(fields) != FIELD_COUNT:
                raise SampleFormatError(
                    line_number,
                    f"字段数为 {len(fields)}，期望 {FIELD_COUNT}（标记类别、触点序列长度、触点索引序列、"
                    "有效触点掩码、尾部补齐长度、采集顺序号、样本权重）",
                    sample_path,
                )

            label_raw, length_raw, indices_raw, mask_raw, padding_raw, order_raw, weight_raw = fields
            label = _parse_integer(label_raw, line_number, "标记类别")
            length = _parse_integer(length_raw, line_number, "触点序列长度")
            if length > max_sequence_length:
                raise SampleFormatError(
                    line_number,
                    f"触点序列长度 {length} 超过单条上限 {max_sequence_length}",
                    sample_path,
                )

            indices = _parse_index_sequence(indices_raw, line_number, length)
            mask = _parse_mask(mask_raw, line_number, length)
            tail_padding = _parse_integer(padding_raw, line_number, "尾部补齐长度")
            order_number = _parse_integer(order_raw, line_number, "采集顺序号")
            weight = _parse_weight(weight_raw, line_number)

            if tail_padding > length:
                raise SampleFormatError(
                    line_number,
                    f"尾部补齐长度 {tail_padding} 大于触点序列长度 {length}",
                    sample_path,
                )

            tail_start = length - tail_padding
            tail_valid_positions = [
                position for position in range(tail_start, length) if mask[position] == 1
            ]
            if tail_valid_positions:
                raise SampleFormatError(
                    line_number,
                    "尾部补齐区段的掩码必须全部为 0；发现有效位置 "
                    + ",".join(str(position) for position in tail_valid_positions[:8]),
                    sample_path,
                )

            if vocab_size is not None:
                out_of_range = [index for index in indices if index < 0 or index >= vocab_size]
                if out_of_range:
                    raise SampleFormatError(
                        line_number,
                        f"触点索引 {sorted(set(out_of_range))[:8]} 超出嵌入表范围 [0, {vocab_size - 1}]",
                        sample_path,
                    )

            if num_classes is not None and label >= num_classes:
                raise SampleFormatError(
                    line_number,
                    f"标记类别 {label} 超出分类层范围 [0, {num_classes - 1}]",
                    sample_path,
                )

            records.append(
                Record(
                    record_id=line_number,
                    line_number=line_number,
                    label=label,
                    length=length,
                    indices=indices,
                    mask=mask,
                    tail_padding=tail_padding,
                    order_number=order_number,
                    weight=weight,
                )
            )

    if not records:
        raise SampleFormatError(1, "样本文件没有任何记录", sample_path)
    return records


def direct_sample_summary(path: str | Path) -> dict[str, float | int]:
    return summarize_records(parse_samples(path))


def summarize_records(records: Sequence[Record]) -> dict[str, float | int]:
    return {
        "record_count": len(records),
        "declared_length_total": sum(record.length for record in records),
        "valid_contact_hits": sum(record.valid_count for record in records),
        "weighted_valid_contact_sum": math.fsum(
            record.weighted_valid_contacts for record in records
        ),
        "tail_padding_slots": sum(record.tail_padding for record in records),
        "weighted_tail_slots": math.fsum(record.weighted_tail_slots for record in records),
        "sample_weight_sum": math.fsum(record.weight for record in records),
        "empty_sequence_records": sum(record.length == 0 for record in records),
        "whole_padding_records": sum(
            record.length > 0
            and record.valid_count == 0
            and record.tail_padding == record.length
            for record in records
        ),
        "high_padding_records": sum(
            record.length > 0 and record.valid_count / record.length < 0.3
            for record in records
        ),
    }
