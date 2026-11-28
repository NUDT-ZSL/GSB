"""Page parsing, checksum checks and affected-record boundaries."""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .checksum import checksum_display, checksum_value, decode_uint
from .constants import (
    KEY_PATTERN,
    STATUS_CHECKSUM,
    STATUS_HEADER,
    STATUS_OK,
    STATUS_TRUNCATED,
)
from .page_defs import DefinitionSet, PageLayout, identify_layout


_KEY_RE = re.compile(KEY_PATTERN)


@dataclass
class SlotResult:
    slot_no: int
    entry_offset: int
    record_offset: int | None
    record_length: int | None
    raw_length: int
    fields: dict[str, Any] = field(default_factory=dict)
    key: str | None = None
    key_valid: bool = False
    key_placeholder: str | None = None
    record_crc_stored: int | None = None
    record_crc_calculated: int | None = None
    record_crc_ok: bool | None = None
    truncated: bool = False
    boundary_issue: str | None = None
    anomaly_offset: int | None = None
    recoverability: str | None = None
    recoverability_basis: str | None = None

    @property
    def byte_range(self) -> list[int] | None:
        if self.record_offset is None or self.record_length is None:
            return None
        return [self.record_offset, self.record_offset + self.record_length]

    def to_dict(self) -> dict[str, Any]:
        return {
            "slot_no": self.slot_no,
            "entry_offset": self.entry_offset,
            "record_offset": self.record_offset,
            "record_length": self.record_length,
            "raw_available_length": self.raw_length,
            "byte_range": self.byte_range,
            "key": self.key,
            "key_valid": self.key_valid,
            "key_placeholder": self.key_placeholder,
            "record_crc_stored": self.record_crc_stored,
            "record_crc_calculated": self.record_crc_calculated,
            "record_crc_ok": self.record_crc_ok,
            "truncated": self.truncated,
            "boundary_issue": self.boundary_issue,
            "anomaly_offset": self.anomaly_offset,
            "recoverability": self.recoverability,
            "recoverability_basis": self.recoverability_basis,
            "fields": self.fields,
        }


@dataclass
class PageResult:
    file_page_no: int
    page_no: int
    file: str
    raw: bytes
    raw_sha256: str
    schema_version: int | None
    header_page_no: int | None = None
    page_type: int | None = None
    page_type_name: str | None = None
    flags: int | None = None
    status: str = STATUS_HEADER
    checksum_calculated: int | None = None
    checksum_stored: int | None = None
    first_anomaly_offset: int | None = None
    fallback_used: bool = False
    fallback_basis: str | None = None
    header_errors: list[dict[str, Any]] = field(default_factory=list)
    slots: list[SlotResult] = field(default_factory=list)
    parent_page: int | None = None
    left_leaf: int | None = None
    right_leaf: int | None = None
    first_child: int | None = None
    next_sibling: int | None = None
    header_values: dict[str, Any] = field(default_factory=dict)
    observed_layout: PageLayout | None = None

    @property
    def keys(self) -> list[str]:
        return [slot.key for slot in self.slots if slot.key_valid and slot.key]

    @property
    def affected_slots(self) -> list[SlotResult]:
        if self.status == STATUS_CHECKSUM:
            return [slot for slot in self.slots if slot.record_crc_ok is False]
        if self.status == STATUS_TRUNCATED:
            return [
                slot
                for slot in self.slots
                if slot.truncated or slot.boundary_issue or slot.record_crc_ok is False
            ]
        return []

    @property
    def recoverable(self) -> bool:
        return not any(
            slot.recoverability == "不可恢复" for slot in self.affected_slots
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "page_no": self.page_no,
            "file_page_no": self.file_page_no,
            "header_page_no": self.header_page_no,
            "file": self.file,
            "schema_version": self.schema_version,
            "page_type": self.page_type,
            "page_type_name": self.page_type_name,
            "flags": self.flags,
            "status": self.status,
            "checksum_calculated": self.checksum_calculated,
            "checksum_calculated_hex": (
                checksum_display(self.checksum_calculated)
                if self.checksum_calculated is not None
                else None
            ),
            "checksum_stored": self.checksum_stored,
            "checksum_stored_hex": (
                checksum_display(self.checksum_stored)
                if self.checksum_stored is not None
                else None
            ),
            "first_anomaly_offset": self.first_anomaly_offset,
            "fallback_used": self.fallback_used,
            "fallback_basis": self.fallback_basis,
            "header_errors": self.header_errors,
            "slot_count": len(self.slots),
            "keys": self.keys,
            "affected_keys": [
                slot.key or slot.key_placeholder for slot in self.affected_slots
            ],
            "parent_page": self.parent_page,
            "left_leaf": self.left_leaf,
            "right_leaf": self.right_leaf,
            "first_child": self.first_child,
            "next_sibling": self.next_sibling,
            "recoverable": self.recoverable,
            "raw_sha256": self.raw_sha256,
            "slots": [slot.to_dict() for slot in self.slots],
        }


def _header_issue(
    layout: PageLayout,
    field_name: str,
    message: str,
    *,
    offset: int | None = None,
) -> dict[str, Any]:
    definition = layout.fields.get(field_name)
    actual_offset = offset if offset is not None else (definition.offset if definition else None)
    return {
        "code": "E_PAGE_HEADER",
        "field": field_name,
        "offset": actual_offset,
        "message": message,
    }


def _safe_decode(layout: PageLayout, field_name: str, page: bytes) -> Any:
    definition = layout.fields.get(field_name)
    if definition is None:
        return None
    try:
        return definition.decode(page)
    except (ValueError, OverflowError):
        return None


def parse_page(
    path: str | Path,
    definitions: DefinitionSet,
    *,
    file_page_no: int | None = None,
) -> PageResult:
    path = Path(path)
    raw = path.read_bytes()
    if file_page_no is None:
        digits = "".join(char for char in path.stem if char.isdigit())
        file_page_no = int(digits) if digits else 0
    result = PageResult(
        file_page_no=file_page_no,
        page_no=file_page_no,
        file=str(path),
        raw=raw,
        raw_sha256=hashlib.sha256(raw).hexdigest(),
        schema_version=None,
    )
    layout, identify_error = identify_layout(raw, definitions)
    if layout is None:
        result.status = STATUS_HEADER
        result.header_errors.append(
            {
                "code": "E_PAGE_HEADER",
                "field": "magic/schema_version",
                "offset": 0,
                "message": identify_error or "无法确定页 schema 版本",
            }
        )
        result.first_anomaly_offset = 0
        return result
    result.schema_version = layout.schema_version
    result.observed_layout = layout
    if len(raw) != layout.page_size:
        result.header_errors.append(
            _header_issue(
                layout,
                "page_size",
                f"页文件长度 {len(raw)} 与版本页容量 {layout.page_size} 不一致",
                offset=0,
            )
        )
    header = layout.read_header(raw) if len(raw) >= layout.header_length else {}
    result.header_values = header
    page_no = header.get("page_no")
    if isinstance(page_no, int):
        result.header_page_no = page_no
        if page_no != file_page_no:
            result.header_errors.append(
                _header_issue(
                    layout,
                    "page_no",
                    f"页头页号 {page_no} 与文件名页号 {file_page_no} 不一致",
                )
            )
    page_type = header.get("page_type")
    if isinstance(page_type, int):
        result.page_type = page_type
        result.page_type_name = layout.page_types.get(page_type, f"unknown({page_type})")
        if page_type not in layout.page_types:
            result.header_errors.append(
                _header_issue(layout, "page_type", f"未知页类型 {page_type}")
            )
    flags = header.get("flags")
    if isinstance(flags, int):
        result.flags = flags
    result.parent_page = header.get("parent_page") if isinstance(header.get("parent_page"), int) else None
    result.left_leaf = header.get("left_leaf") if isinstance(header.get("left_leaf"), int) else None
    result.right_leaf = header.get("right_leaf") if isinstance(header.get("right_leaf"), int) else None
    result.first_child = (
        header.get("first_child") if isinstance(header.get("first_child"), int) else None
    )
    result.next_sibling = (
        header.get("next_sibling") if isinstance(header.get("next_sibling"), int) else None
    )

    raw_header_len = header.get("header_len")
    header_len_valid = (
        isinstance(raw_header_len, int)
        and raw_header_len == layout.header_length
        and layout.header_length >= layout.slot_offset
    )
    if not header_len_valid:
        result.fallback_used = True
        result.fallback_basis = (
            f"页头长度字段值 {raw_header_len!r} 不等于版本 {layout.schema_version} "
            f"默认布局长度 {layout.header_length}，按默认布局回退解析"
        )
        result.header_errors.append(
            _header_issue(
                layout,
                "header_len",
                result.fallback_basis,
            )
        )
    effective_header_length = layout.header_length
    slot_count = header.get("slot_count")
    if not isinstance(slot_count, int) or slot_count < 0:
        result.header_errors.append(
            _header_issue(layout, "slot_count", "槽位数量字段无法解析")
        )
        slot_count = 0
    max_slots = max(
        0,
        (len(raw) - layout.slot_offset) // max(1, layout.slot_entry_length),
    )
    if slot_count > max_slots:
        result.header_errors.append(
            _header_issue(
                layout,
                "slot_count",
                f"槽位数量 {slot_count} 超出页容量允许值 {max_slots}",
            )
        )
    parsed_slot_count = min(slot_count, max_slots)

    free_start = header.get("free_start")
    free_end = header.get("free_end")
    slot_directory_end = layout.slot_offset + slot_count * layout.slot_entry_length
    if not isinstance(free_start, int) or not isinstance(free_end, int):
        result.header_errors.append(
            _header_issue(layout, "free_start", "空闲区边界字段无法解析")
        )
    else:
        if not (effective_header_length <= free_start <= len(raw)):
            result.header_errors.append(
                _header_issue(
                    layout,
                    "free_start",
                    f"free_start={free_start} 超出页范围/页头范围",
                )
            )
        if not (free_start <= free_end <= len(raw)):
            result.header_errors.append(
                _header_issue(
                    layout,
                    "free_end",
                    f"free_end={free_end} 与 free_start={free_start}/页容量冲突",
                )
            )
        if free_start < slot_directory_end:
            result.header_errors.append(
                _header_issue(
                    layout,
                    "free_start",
                    f"free_start={free_start} 覆盖槽位目录末端 {slot_directory_end}",
                )
            )

    if (
        len(raw) < layout.checksum.offset + layout.checksum.length
        or len(raw) < layout.header_length
    ):
        result.status = STATUS_HEADER
        result.first_anomaly_offset = (
            result.header_errors[0]["offset"] if result.header_errors else 0
        )
        return result

    try:
        result.checksum_stored = decode_uint(
            raw,
            layout.checksum.offset,
            layout.checksum.length,
            layout.checksum.byteorder,
        )
        result.checksum_calculated = checksum_value(
            raw,
            layout.checksum.algorithm,
            layout.checksum.offset,
            layout.checksum.length,
        )
    except (ValueError, IndexError) as exc:
        result.header_errors.append(
            _header_issue(layout, "checksum", f"页校验和无法计算: {exc}")
        )
        result.status = STATUS_HEADER
        result.first_anomaly_offset = layout.checksum.offset
        return result

    slot_bounds: list[tuple[int, int, int]] = []
    slot_dir_end = layout.slot_offset + slot_count * layout.slot_entry_length
    for slot_index in range(parsed_slot_count):
        entry_offset = layout.slot_offset + slot_index * layout.slot_entry_length
        slots: dict[str, Any] = {}
        for name, definition in layout.slot_fields.items():
            try:
                slots[name] = definition.decode(raw[entry_offset : entry_offset + layout.slot_entry_length])
            except ValueError:
                slots[name] = None
        record_offset = slots.get("record_offset")
        record_length = slots.get("record_length")
        slot = SlotResult(
            slot_no=slot_index,
            entry_offset=entry_offset,
            record_offset=record_offset if isinstance(record_offset, int) else None,
            record_length=record_length if isinstance(record_length, int) else None,
            raw_length=0,
        )
        issue_offset: int | None = None
        if not isinstance(record_offset, int) or not isinstance(record_length, int):
            slot.boundary_issue = "槽位偏移/长度字段无法解析"
            issue_offset = entry_offset
        else:
            if record_offset < slot_dir_end:
                slot.boundary_issue = (
                    f"记录偏移 {record_offset} 覆盖槽位目录末端 {slot_dir_end}"
                )
                issue_offset = entry_offset + layout.slot_fields["record_offset"].offset
            elif record_offset >= len(raw):
                slot.boundary_issue = f"记录偏移 {record_offset} 超出页容量"
                issue_offset = entry_offset + layout.slot_fields["record_offset"].offset
            elif record_length != layout.record_length:
                slot.boundary_issue = (
                    f"槽位记录长度 {record_length} 不等于布局记录长度 {layout.record_length}"
                )
                issue_offset = entry_offset + layout.slot_fields["record_length"].offset
            elif record_offset + record_length > len(raw):
                slot.boundary_issue = (
                    f"记录区间 [{record_offset},{record_offset + record_length}) 越出页容量 {len(raw)}"
                )
                issue_offset = entry_offset + layout.slot_fields["record_length"].offset

        available_end = len(raw)
        if isinstance(record_offset, int) and isinstance(record_length, int):
            available_end = min(len(raw), record_offset + record_length)
            if record_offset < 0:
                available_end = record_offset
            slot.raw_length = max(0, available_end - max(record_offset, 0))
            raw_record = raw[max(record_offset, 0) : available_end]
        else:
            raw_record = b""
            slot.raw_length = 0

        if raw_record:
            for name, definition in layout.record_fields.items():
                try:
                    slot.fields[name] = definition.decode(raw_record)
                except ValueError:
                    slot.fields[name] = None
            key_value = slot.fields.get("key")
            if isinstance(key_value, str) and _KEY_RE.match(key_value):
                slot.key = key_value
                slot.key_valid = True
            else:
                slot.key_placeholder = f"SLOT:{result.page_no}:{slot_index}"
            crc_field = layout.record_fields[layout.record_checksum.field]
            if isinstance(slot.fields.get(crc_field.name), int):
                slot.record_crc_stored = slot.fields[crc_field.name]
            if len(raw_record) == layout.record_length:
                try:
                    slot.record_crc_calculated = checksum_value(
                        raw_record,
                        layout.record_checksum.algorithm,
                        layout.record_checksum.offset,
                        layout.record_checksum.length,
                    )
                    slot.record_crc_ok = (
                        slot.record_crc_stored == slot.record_crc_calculated
                    )
                except ValueError as exc:
                    slot.boundary_issue = f"记录校验和无法计算: {exc}"
                    issue_offset = record_offset
            else:
                slot.record_crc_ok = False
        else:
            slot.key_placeholder = f"SLOT:{result.page_no}:{slot_index}"
            slot.record_crc_ok = False
            slot.boundary_issue = slot.boundary_issue or "记录内容为空"
            issue_offset = issue_offset if issue_offset is not None else entry_offset

        if (
            slot.record_crc_stored == 0
            and slot.record_crc_calculated not in (None, 0)
        ):
            slot.truncated = True
            slot.boundary_issue = slot.boundary_issue or "记录尾部被截断（记录校验和归零）"
        if slot.boundary_issue:
            slot.truncated = True
        if slot.truncated and issue_offset is None:
            issue_offset = slot.record_offset if slot.record_offset is not None else entry_offset
        slot.anomaly_offset = issue_offset
        result.slots.append(slot)
        if isinstance(record_offset, int) and isinstance(record_length, int):
            slot_bounds.append((record_offset, record_offset + record_length, slot_index))

    slot_bounds.sort()
    for previous, current in zip(slot_bounds, slot_bounds[1:]):
        current_slot = result.slots[current[2]]
        previous_slot = result.slots[previous[2]]
        if (
            current[0] < previous[1]
            and not current_slot.boundary_issue
            and not previous_slot.boundary_issue
        ):
            current_slot.boundary_issue = (
                f"记录与槽位 {previous[2]} 的字节区间重叠"
            )
            current_slot.truncated = True
            current_slot.anomaly_offset = current_slot.record_offset

    truncated_slots = [slot for slot in result.slots if slot.truncated]
    checksum_bad_slots = [slot for slot in result.slots if slot.record_crc_ok is False]
    if result.header_errors:
        result.status = STATUS_HEADER
        result.first_anomaly_offset = result.header_errors[0].get("offset")
    elif truncated_slots:
        result.status = STATUS_TRUNCATED
        result.first_anomaly_offset = next(
            (
                slot.anomaly_offset
                for slot in result.slots
                if slot.truncated and slot.anomaly_offset is not None
            ),
            None,
        )
    elif (
        result.checksum_stored != result.checksum_calculated
        or checksum_bad_slots
    ):
        result.status = STATUS_CHECKSUM
        result.first_anomaly_offset = (
            checksum_bad_slots[0].record_offset
            if checksum_bad_slots and checksum_bad_slots[0].record_offset is not None
            else layout.checksum.offset
        )
    else:
        result.status = STATUS_OK
        result.first_anomaly_offset = None
    return result


def load_page_files(directory: str | Path) -> list[Path]:
    root = Path(directory)
    if not root.exists():
        return []
    files = sorted(root.glob("page_*.bin"))
    if not files:
        files = sorted(root.glob("*.bin"))

    def numeric_key(path: Path) -> tuple[int, str]:
        digits = "".join(char for char in path.stem if char.isdigit())
        return (int(digits) if digits else 0, path.name)

    return sorted(files, key=numeric_key)


def parse_pages(directory: str | Path, definitions: DefinitionSet) -> list[PageResult]:
    results: list[PageResult] = []
    for index, path in enumerate(load_page_files(directory), start=1):
        digits = "".join(char for char in path.stem if char.isdigit())
        page_no = int(digits) if digits else index
        results.append(parse_page(path, definitions, file_page_no=page_no))
    return sorted(results, key=lambda item: item.file_page_no)

