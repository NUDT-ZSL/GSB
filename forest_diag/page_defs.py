"""Load and normalize the three schema-version page definitions."""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable

from .checksum import ALGORITHMS, decode_uint
from .constants import REQUIRED_HEADER_FIELDS, REQUIRED_RECORD_FIELDS
from .errors import BusinessError


_VALID_TYPES = {"u8", "u16", "u32", "u64", "ascii", "bytes"}
_VALID_ENDIAN = {"big", "little"}


def _require_int(
    value: Any,
    *,
    field_name: str,
    schema_version: int | None,
    page_no: int | None,
    offset: int | None,
    errors: list[BusinessError],
    minimum: int = 0,
    maximum: int | None = None,
) -> int | None:
    if isinstance(value, bool) or not isinstance(value, int):
        errors.append(
            BusinessError(
                "E_PAGEDEF",
                page_no,
                field_name,
                offset,
                f"字段 {field_name} 的数值必须是整数",
                schema_version,
            )
        )
        return None
    if value < minimum or (maximum is not None and value > maximum):
        expected = f">={minimum}" if maximum is None else f"{minimum}..{maximum}"
        errors.append(
            BusinessError(
                "E_PAGEDEF",
                page_no,
                field_name,
                offset,
                f"字段 {field_name} 的值 {value} 超出范围 {expected}",
                schema_version,
            )
        )
        return None
    return value


def _normalize_default(value: Any) -> Any:
    if isinstance(value, bytes):
        return value.hex()
    return value


def _default_bytes_for_check(definition: "FieldDef", value: Any) -> bytes:
    if definition.encoding == "ascii":
        raw = value if isinstance(value, bytes) else str(value).encode("ascii")
        return raw.ljust(definition.length, b"\x00")[: definition.length]
    if definition.encoding == "bytes":
        return bytes.fromhex(value) if isinstance(value, str) else bytes(value)
    return int(value).to_bytes(definition.length, definition.endian)


@dataclass(frozen=True)
class FieldDef:
    name: str
    offset: int
    length: int
    encoding: str
    endian: str
    source_version: int
    default: Any = None
    label: str = ""

    def decode(self, data: bytes) -> Any:
        raw = data[self.offset : self.offset + self.length]
        if len(raw) != self.length:
            raise ValueError(f"field {self.name} is truncated")
        if self.encoding == "ascii":
            return raw.split(b"\x00", 1)[0].decode("ascii", "replace")
        if self.encoding == "bytes":
            return raw
        return int.from_bytes(raw, self.endian)

    def to_dict(self) -> dict[str, Any]:
        result: dict[str, Any] = {
            "name": self.name,
            "offset": self.offset,
            "length": self.length,
            "encoding": self.encoding,
            "endian": self.endian,
            "source_version": self.source_version,
        }
        if self.label:
            result["label"] = self.label
        if self.default is not None:
            result["default"] = _normalize_default(self.default)
        return result


@dataclass(frozen=True)
class ChecksumDef:
    algorithm: str
    offset: int
    length: int
    byteorder: str
    source_version: int

    def to_dict(self) -> dict[str, Any]:
        return {
            "algorithm": self.algorithm,
            "offset": self.offset,
            "stored_at": self.offset,
            "storage_offset": self.offset,
            "length": self.length,
            "byteorder": self.byteorder,
            "source_version": self.source_version,
            "covered": "whole_page_with_checksum_zeroed",
        }


@dataclass(frozen=True)
class RecordChecksumDef:
    algorithm: str
    field: str
    offset: int
    length: int
    byteorder: str
    source_version: int

    def to_dict(self) -> dict[str, Any]:
        return {
            "algorithm": self.algorithm,
            "field": self.field,
            "offset": self.offset,
            "stored_at": self.offset,
            "storage_offset": self.offset,
            "length": self.length,
            "byteorder": self.byteorder,
            "source_version": self.source_version,
            "covered": "whole_record_with_checksum_zeroed",
        }


@dataclass
class PageLayout:
    schema_version: int
    page_size: int
    header_length: int
    magic: bytes
    fields: dict[str, FieldDef]
    checksum: ChecksumDef
    slot_offset: int
    slot_entry_length: int
    slot_fields: dict[str, FieldDef]
    record_length: int
    record_fields: dict[str, FieldDef]
    record_checksum: RecordChecksumDef
    page_types: dict[int, str]
    page_numbers: list[int] = field(default_factory=list)
    definition_file: str | None = None

    @property
    def slot_directory_length(self) -> int:
        return self.slot_entry_length

    def field(self, name: str) -> FieldDef:
        return self.fields[name]

    def record_field(self, name: str) -> FieldDef:
        return self.record_fields[name]

    def read_header(self, page: bytes) -> dict[str, Any]:
        return {name: definition.decode(page) for name, definition in self.fields.items()}

    def read_record(self, raw_record: bytes) -> dict[str, Any]:
        result: dict[str, Any] = {}
        for name, definition in self.record_fields.items():
            result[name] = definition.decode(raw_record)
        return result

    def to_normalized(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "page_size": self.page_size,
            "default_header_length": self.header_length,
            "magic_hex": self.magic.hex(),
            "fields": [self.fields[name].to_dict() for name in self.fields],
            "checksum": self.checksum.to_dict(),
            "slot_directory": {
                "offset": self.slot_offset,
                "entry_length": self.slot_entry_length,
                "fields": [self.slot_fields[name].to_dict() for name in self.slot_fields],
            },
            "record": {
                "length": self.record_length,
                "fields": [self.record_fields[name].to_dict() for name in self.record_fields],
                "checksum": self.record_checksum.to_dict(),
            },
            "page_types": {str(k): v for k, v in sorted(self.page_types.items())},
            "page_numbers": self.page_numbers,
            "source_version": self.schema_version,
            "definition_file": self.definition_file,
        }


@dataclass
class DefinitionSet:
    versions: dict[int, PageLayout]
    errors: list[BusinessError]
    source_files: list[str]
    input_format: str = "forest-page-def-set/v1"

    @property
    def ok(self) -> bool:
        return not self.errors and bool(self.versions)

    def layout_for(self, schema_version: int) -> PageLayout | None:
        return self.versions.get(schema_version)

    def to_dict(self) -> dict[str, Any]:
        return {
            "format": "normalized-page-layouts/v1",
            "source_files": self.source_files,
            "versions": {
                str(version): layout.to_normalized()
                for version, layout in sorted(self.versions.items())
            },
            "fields_by_source_version": {
                str(version): [
                    {
                        "name": name,
                        "offset": definition.offset,
                        "length": definition.length,
                        "source_version": definition.source_version,
                    }
                    for name, definition in layout.fields.items()
                ]
                for version, layout in sorted(self.versions.items())
            },
            "validation": {
                "ok": self.ok,
                "error_count": len(self.errors),
                "errors": [error.to_dict() for error in self.errors],
            },
        }


def _read_json(path: Path) -> Any:
    with path.open("r", encoding="utf-8") as handle:
        return json.load(handle)


def _collect_documents(source: Path) -> tuple[list[tuple[dict[str, Any], str]], str]:
    if source.is_dir():
        index_path = source / "index.json"
        if index_path.exists():
            document = _read_json(index_path)
            versions = document.get("versions", [])
            if isinstance(versions, dict):
                values = list(versions.values())
            elif isinstance(versions, list):
                values = versions
            else:
                values = []
            return [(value, str(index_path)) for value in values], document.get(
                "format", "forest-page-def-set/v1"
            )
        documents: list[tuple[dict[str, Any], str]] = []
        for path in sorted(source.glob("*.json")):
            document = _read_json(path)
            if isinstance(document, dict) and "versions" in document:
                versions = document.get("versions", [])
                values = list(versions.values()) if isinstance(versions, dict) else versions
                documents.extend((value, str(path)) for value in values)
            elif isinstance(document, dict):
                documents.append((document, str(path)))
        return documents, "forest-page-def-set/v1"

    document = _read_json(source)
    if isinstance(document, dict) and "versions" in document:
        versions = document.get("versions", [])
        values = list(versions.values()) if isinstance(versions, dict) else versions
        return [(value, str(source)) for value in values], document.get(
            "format", "forest-page-def-set/v1"
        )
    if isinstance(document, list):
        return [(value, str(source)) for value in document], "forest-page-def-set/v1"
    return [(document, str(source))], "forest-page-def/v1"


def _parse_field(
    raw: dict[str, Any],
    *,
    version: int,
    page_no: int | None,
    page_size: int,
    scope: str,
    errors: list[BusinessError],
) -> FieldDef | None:
    if not isinstance(raw, dict):
        errors.append(
            BusinessError(
                "E_PAGEDEF",
                page_no,
                None,
                None,
                f"{scope} 字段定义必须是对象",
                version,
            )
        )
        return None
    name = raw.get("name")
    if not isinstance(name, str) or not name:
        errors.append(
            BusinessError(
                "E_PAGEDEF",
                page_no,
                None,
                raw.get("offset") if isinstance(raw.get("offset"), int) else None,
                f"{scope} 字段缺少合法 name",
                version,
            )
        )
        return None
    offset = _require_int(
        raw.get("offset"),
        field_name=name,
        schema_version=version,
        page_no=page_no,
        offset=None,
        errors=errors,
    )
    length = _require_int(
        raw.get("length"),
        field_name=name,
        schema_version=version,
        page_no=page_no,
        offset=offset,
        errors=errors,
        minimum=1,
    )
    if offset is None or length is None:
        return None
    if offset + length > page_size:
        errors.append(
            BusinessError(
                "E_PAGEDEF",
                page_no,
                name,
                offset,
                f"{scope} 字段 {name} 的字节区间 [{offset},{offset + length}) 超出页容量 {page_size}",
                version,
            )
        )
        return None
    encoding = raw.get("type", raw.get("encoding", "bytes"))
    if isinstance(encoding, str):
        encoding = encoding.lower()
    if encoding not in _VALID_TYPES:
        errors.append(
            BusinessError(
                "E_PAGEDEF",
                page_no,
                name,
                offset,
                f"{scope} 字段 {name} 的类型 {encoding!r} 未知",
                version,
            )
        )
        return None
    endian = raw.get("endian", "big")
    if isinstance(endian, str):
        endian = endian.lower()
    if endian not in _VALID_ENDIAN:
        errors.append(
            BusinessError(
                "E_PAGEDEF",
                page_no,
                name,
                offset,
                f"{scope} 字段 {name} 的字节序 {endian!r} 未知",
                version,
            )
        )
        return None
    if encoding.startswith("u") and int(encoding[1:]) // 8 != length:
        errors.append(
            BusinessError(
                "E_PAGEDEF",
                page_no,
                name,
                offset,
                f"{scope} 字段 {name} 的类型 {encoding} 与长度 {length} 冲突",
                version,
            )
        )
        return None
    return FieldDef(
        name=name,
        offset=offset,
        length=length,
        encoding=encoding,
        endian=endian,
        source_version=version,
        default=raw.get("default"),
        label=raw.get("label", ""),
    )


def _check_overlaps(
    fields: dict[str, FieldDef],
    *,
    version: int,
    page_no: int | None,
    scope: str,
    errors: list[BusinessError],
) -> None:
    ordered = sorted(fields.values(), key=lambda item: (item.offset, item.length, item.name))
    for index, left in enumerate(ordered):
        for right in ordered[index + 1 :]:
            if right.offset >= left.offset + left.length:
                break
            errors.append(
                BusinessError(
                    "E_PAGEDEF",
                    page_no,
                    right.name,
                    right.offset,
                    f"{scope} 字段 {left.name}@{left.offset}+{left.length} 与 "
                    f"{right.name}@{right.offset}+{right.length} 重叠",
                    version,
                    {
                        "first_field": left.name,
                        "first_offset": left.offset,
                        "second_field": right.name,
                        "second_offset": right.offset,
                    },
                )
            )


def _parse_layout(
    raw: dict[str, Any],
    *,
    fallback_version: int | None,
    source_file: str,
) -> tuple[PageLayout | None, list[BusinessError]]:
    errors: list[BusinessError] = []
    if not isinstance(raw, dict):
        return (
            None,
            [
                BusinessError(
                    "E_PAGEDEF",
                    0,
                    None,
                    None,
                    f"页定义 {source_file} 不是对象",
                    fallback_version,
                )
            ],
        )
    version = raw.get("schema_version", fallback_version)
    if isinstance(version, bool) or not isinstance(version, int) or version < 1:
        return (
            None,
            [
                BusinessError(
                    "E_PAGEDEF",
                    0,
                    "schema_version",
                    None,
                    "schema_version 必须是正整数",
                    fallback_version,
                )
            ],
        )
    page_numbers = raw.get("page_numbers") or ([raw["sample_page_no"]] if "sample_page_no" in raw else [])
    page_no = page_numbers[0] if page_numbers and isinstance(page_numbers[0], int) else 0
    page_size = _require_int(
        raw.get("page_size"),
        field_name="page_size",
        schema_version=version,
        page_no=page_no,
        offset=None,
        errors=errors,
        minimum=128,
        maximum=65535,
    )
    header_length = _require_int(
        raw.get("default_header_length", raw.get("header_length")),
        field_name="header_len",
        schema_version=version,
        page_no=page_no,
        offset=None,
        errors=errors,
        minimum=1,
    )
    if page_size is None or header_length is None:
        return None, errors
    if header_length > page_size:
        errors.append(
            BusinessError(
                "E_PAGEDEF",
                page_no,
                "header_len",
                None,
                f"页头默认长度 {header_length} 超出页容量 {page_size}",
                version,
            )
        )
        return None, errors

    header_raw = raw.get("header_fields", raw.get("header", {}).get("fields", []))
    if not isinstance(header_raw, list):
        errors.append(
            BusinessError(
                "E_PAGEDEF",
                page_no,
                "header_fields",
                None,
                "header_fields 必须是数组",
                version,
            )
        )
        return None, errors
    fields: dict[str, FieldDef] = {}
    for item in header_raw:
        definition = _parse_field(
            item,
            version=version,
            page_no=page_no,
            page_size=page_size,
            scope="页头",
            errors=errors,
        )
        if definition is None:
            continue
        if definition.name in fields:
            errors.append(
                BusinessError(
                    "E_PAGEDEF",
                    page_no,
                    definition.name,
                    definition.offset,
                    f"页头字段 {definition.name} 重复定义",
                    version,
                )
            )
            continue
        if definition.offset + definition.length > header_length:
            errors.append(
                BusinessError(
                    "E_PAGEDEF",
                    page_no,
                    definition.name,
                    definition.offset,
                    f"页头字段 {definition.name} 超出默认页头长度 {header_length}",
                    version,
                )
            )
        fields[definition.name] = definition
    missing = [name for name in REQUIRED_HEADER_FIELDS if name not in fields]
    for name in missing:
        errors.append(
            BusinessError(
                "E_PAGEDEF",
                page_no,
                name,
                None,
                f"页头缺少必需字段 {name}",
                version,
            )
        )
    _check_overlaps(fields, version=version, page_no=page_no, scope="页头", errors=errors)
    for required_name in (
        "schema_version",
        "page_no",
        "page_type",
        "flags",
        "slot_count",
        "header_len",
        "free_start",
        "free_end",
        "checksum",
        "parent_page",
        "left_leaf",
        "right_leaf",
    ):
        field_definition = fields.get(required_name)
        if field_definition and not field_definition.encoding.startswith("u"):
            errors.append(
                BusinessError(
                    "E_PAGEDEF",
                    page_no,
                    required_name,
                    field_definition.offset,
                    f"页头字段 {required_name} 必须使用无符号整数编码",
                    version,
                )
            )
    magic_definition = fields.get("magic")
    if magic_definition and magic_definition.encoding not in ("ascii", "bytes"):
        errors.append(
            BusinessError(
                "E_PAGEDEF",
                page_no,
                "magic",
                magic_definition.offset,
                "magic 必须使用 ascii/bytes 编码",
                version,
            )
        )
    schema_field = fields.get("schema_version")
    if (
        schema_field
        and schema_field.default is not None
        and schema_field.default != version
    ):
        errors.append(
            BusinessError(
                "E_PAGEDEF",
                page_no,
                "schema_version",
                schema_field.offset,
                f"schema_version 字段默认值 {schema_field.default!r} 与版本 {version} 冲突",
                version,
            )
        )
    header_len_field = fields.get("header_len")
    if (
        header_len_field
        and header_len_field.default is not None
        and header_len_field.default != header_length
    ):
        errors.append(
            BusinessError(
                "E_PAGEDEF",
                page_no,
                "header_len",
                header_len_field.offset,
                f"header_len 字段默认值 {header_len_field.default!r} "
                f"与默认页头长度 {header_length} 冲突",
                version,
            )
        )

    checksum_raw = raw.get("checksum")
    checksum: ChecksumDef | None = None
    if not isinstance(checksum_raw, dict):
        errors.append(
            BusinessError(
                "E_PAGEDEF",
                page_no,
                "checksum",
                None,
                "缺少页校验和定义",
                version,
            )
        )
    else:
        algorithm = checksum_raw.get("algorithm")
        if isinstance(algorithm, str):
            algorithm = algorithm.lower()
        checksum_offset = checksum_raw.get(
            "offset", checksum_raw.get("stored_at", fields.get("checksum", FieldDef("", -1, 0, "", "", 0)).offset)
        )
        checksum_length = checksum_raw.get("length", fields.get("checksum", FieldDef("", -1, 0, "", "", 0)).length)
        byteorder = checksum_raw.get("byteorder", "big")
        if isinstance(byteorder, str):
            byteorder = byteorder.lower()
        offset_value = _require_int(
            checksum_offset,
            field_name="checksum",
            schema_version=version,
            page_no=page_no,
            offset=None,
            errors=errors,
        )
        length_value = _require_int(
            checksum_length,
            field_name="checksum",
            schema_version=version,
            page_no=page_no,
            offset=offset_value,
            errors=errors,
            minimum=1,
            maximum=8,
        )
        if algorithm not in ALGORITHMS:
            errors.append(
                BusinessError(
                    "E_PAGEDEF",
                    page_no,
                    "checksum",
                    offset_value,
                    f"页校验和算法 {algorithm!r} 未知",
                    version,
                )
            )
        if byteorder not in _VALID_ENDIAN:
            errors.append(
                BusinessError(
                    "E_PAGEDEF",
                    page_no,
                    "checksum",
                    offset_value,
                    f"页校验和字节序 {byteorder!r} 未知",
                    version,
                )
            )
        if offset_value is not None and length_value is not None:
            if algorithm in ALGORITHMS and length_value < 4:
                errors.append(
                    BusinessError(
                        "E_PAGEDEF",
                        page_no,
                        "checksum",
                        offset_value,
                        f"32 位校验和算法 {algorithm} 的存储长度 {length_value} 不足 4 字节",
                        version,
                    )
                )
            if offset_value + length_value > page_size:
                errors.append(
                    BusinessError(
                        "E_PAGEDEF",
                        page_no,
                        "checksum",
                        offset_value,
                        "页校验和存储区间超出页容量",
                        version,
                    )
                )
            checksum_field = fields.get("checksum")
            if checksum_field and (
                checksum_field.offset != offset_value or checksum_field.length != length_value
            ):
                errors.append(
                    BusinessError(
                        "E_PAGEDEF",
                        page_no,
                        "checksum",
                        offset_value,
                        "页校验和存储位置与页头 checksum 字段不一致",
                        version,
                    )
                )
            checksum = ChecksumDef(
                algorithm=algorithm,
                offset=offset_value,
                length=length_value,
                byteorder=byteorder,
                source_version=version,
            )

    slot_raw = raw.get("slot_directory", {})
    slot_offset_raw = slot_raw.get("offset", "header_length")
    if slot_offset_raw == "header_length":
        slot_offset = header_length
    else:
        slot_offset = _require_int(
            slot_offset_raw,
            field_name="slot_directory.offset",
            schema_version=version,
            page_no=page_no,
            offset=None,
            errors=errors,
        )
    slot_entry_length = _require_int(
        slot_raw.get("entry_length", 4),
        field_name="slot_directory.entry_length",
        schema_version=version,
        page_no=page_no,
        offset=slot_offset,
        errors=errors,
        minimum=2,
    )
    slot_fields: dict[str, FieldDef] = {}
    if slot_offset is not None and slot_entry_length is not None:
        if slot_offset < 0 or slot_offset + slot_entry_length > page_size:
            errors.append(
                BusinessError(
                    "E_PAGEDEF",
                    page_no,
                    "slot_directory.offset",
                    slot_offset,
                    "槽位目录超出页容量",
                    version,
                )
            )
        if slot_offset < header_length:
            errors.append(
                BusinessError(
                    "E_PAGEDEF",
                    page_no,
                    "slot_directory.offset",
                    slot_offset,
                    f"槽位目录偏移 {slot_offset} 位于默认页头长度 {header_length} 之前",
                    version,
                )
            )
        for item in slot_raw.get("fields", []):
            definition = _parse_field(
                item,
                version=version,
                page_no=page_no,
                page_size=page_size,
                scope="槽位",
                errors=errors,
            )
            if definition is None:
                continue
            if definition.offset + definition.length > slot_entry_length:
                errors.append(
                    BusinessError(
                        "E_PAGEDEF",
                        page_no,
                        definition.name,
                        definition.offset,
                        f"槽位字段 {definition.name} 超出条目长度 {slot_entry_length}",
                        version,
                    )
                )
            slot_fields[definition.name] = definition
        for required in ("record_offset", "record_length"):
            if required not in slot_fields:
                errors.append(
                    BusinessError(
                        "E_PAGEDEF",
                        page_no,
                        required,
                        None,
                        f"槽位目录缺少必需字段 {required}",
                        version,
                    )
                )
        _check_overlaps(
            slot_fields,
            version=version,
            page_no=page_no,
            scope="槽位",
            errors=errors,
        )

    record_raw = raw.get("record_layout", raw.get("record", {}))
    record_length = _require_int(
        record_raw.get("length"),
        field_name="record.length",
        schema_version=version,
        page_no=page_no,
        offset=None,
        errors=errors,
        minimum=1,
    )
    record_fields: dict[str, FieldDef] = {}
    if record_length is not None:
        for item in record_raw.get("fields", []):
            definition = _parse_field(
                item,
                version=version,
                page_no=page_no,
                page_size=page_size,
                scope="记录",
                errors=errors,
            )
            if definition is None:
                continue
            if definition.offset + definition.length > record_length:
                errors.append(
                    BusinessError(
                        "E_PAGEDEF",
                        page_no,
                        definition.name,
                        definition.offset,
                        f"记录字段 {definition.name} 超出记录长度 {record_length}",
                        version,
                    )
                )
            record_fields[definition.name] = definition
        for required in REQUIRED_RECORD_FIELDS:
            if required not in record_fields:
                errors.append(
                    BusinessError(
                        "E_PAGEDEF",
                        page_no,
                        required,
                        None,
                        f"记录缺少必需字段 {required}",
                        version,
                    )
                )
        _check_overlaps(
            record_fields,
            version=version,
            page_no=page_no,
            scope="记录",
            errors=errors,
        )
        if (
            slot_offset is not None
            and slot_entry_length is not None
            and slot_offset + slot_entry_length + record_length > page_size
        ):
            errors.append(
                BusinessError(
                    "E_PAGEDEF",
                    page_no,
                    "record.length",
                    record_length,
                    "槽位目录、一个槽位与一条记录无法容纳于页容量",
                    version,
                )
            )

    record_checksum_raw = record_raw.get("checksum", {})
    record_checksum: RecordChecksumDef | None = None
    if not isinstance(record_checksum_raw, dict):
        errors.append(
            BusinessError(
                "E_PAGEDEF",
                page_no,
                "record_crc",
                None,
                "记录校验和配置必须是对象",
                version,
            )
        )
    else:
        rc_algorithm = record_checksum_raw.get("algorithm", "crc32")
        if isinstance(rc_algorithm, str):
            rc_algorithm = rc_algorithm.lower()
        rc_field = record_checksum_raw.get("field", "record_crc")
        rc_definition = record_fields.get(rc_field)
        rc_byteorder = record_checksum_raw.get("byteorder", "big")
        if isinstance(rc_byteorder, str):
            rc_byteorder = rc_byteorder.lower()
        if rc_algorithm not in ALGORITHMS:
            errors.append(
                BusinessError(
                    "E_PAGEDEF",
                    page_no,
                    rc_field,
                    rc_definition.offset if rc_definition else None,
                    f"记录校验和算法 {rc_algorithm!r} 未知",
                    version,
                )
            )
        if rc_definition is None:
            errors.append(
                BusinessError(
                    "E_PAGEDEF",
                    page_no,
                    rc_field,
                    None,
                    f"记录校验和字段 {rc_field} 未定义",
                    version,
                )
            )
        elif rc_byteorder not in _VALID_ENDIAN:
            errors.append(
                BusinessError(
                    "E_PAGEDEF",
                    page_no,
                    rc_field,
                    rc_definition.offset,
                    f"记录校验和字节序 {rc_byteorder!r} 未知",
                    version,
                )
            )
        else:
            if rc_algorithm in ALGORITHMS and rc_definition.length < 4:
                errors.append(
                    BusinessError(
                        "E_PAGEDEF",
                        page_no,
                        rc_field,
                        rc_definition.offset,
                        f"32 位记录校验和算法 {rc_algorithm} 的存储长度 "
                        f"{rc_definition.length} 不足 4 字节",
                        version,
                    )
                )
            record_checksum = RecordChecksumDef(
                algorithm=rc_algorithm,
                field=rc_field,
                offset=rc_definition.offset,
                length=rc_definition.length,
                byteorder=rc_byteorder,
                source_version=version,
            )

    magic = raw.get("magic", "")
    if not isinstance(magic, str):
        magic = ""
    magic_field = fields.get("magic")
    if magic_field is not None:
        try:
            encoded_magic = magic.encode("ascii")
        except UnicodeEncodeError:
            encoded_magic = b""
        if len(encoded_magic) != magic_field.length:
            errors.append(
                BusinessError(
                    "E_PAGEDEF",
                    page_no,
                    "magic",
                    magic_field.offset,
                    "magic 长度与页头 magic 字段不一致",
                    version,
                )
            )
            encoded_magic = b""
    else:
        encoded_magic = b""
        if (
            magic_field.default is not None
            and _default_bytes_for_check(magic_field, magic_field.default) != encoded_magic
        ):
            errors.append(
                BusinessError(
                    "E_PAGEDEF",
                    page_no,
                    "magic",
                    magic_field.offset,
                    f"magic 字段默认值 {magic_field.default!r} 与定义 magic {magic!r} 冲突",
                    version,
                )
            )

    page_types_raw = raw.get("page_types", {"1": "leaf", "2": "internal"})
    page_types: dict[int, str] = {}
    if isinstance(page_types_raw, dict):
        for key, value in page_types_raw.items():
            try:
                page_types[int(key)] = str(value)
            except (TypeError, ValueError):
                errors.append(
                    BusinessError(
                        "E_PAGEDEF",
                        page_no,
                        "page_types",
                        None,
                        f"页类型键 {key!r} 不是整数",
                        version,
                    )
                )

    if errors:
        return None, errors
    assert page_size is not None
    assert header_length is not None
    assert checksum is not None
    assert slot_offset is not None
    assert slot_entry_length is not None
    assert record_length is not None
    assert record_checksum is not None
    return (
        PageLayout(
            schema_version=version,
            page_size=page_size,
            header_length=header_length,
            magic=encoded_magic,
            fields=fields,
            checksum=checksum,
            slot_offset=slot_offset,
            slot_entry_length=slot_entry_length,
            slot_fields=slot_fields,
            record_length=record_length,
            record_fields=record_fields,
            record_checksum=record_checksum,
            page_types=page_types,
            page_numbers=[value for value in page_numbers if isinstance(value, int)],
            definition_file=source_file,
        ),
        [],
    )


def load_definitions(source: str | Path) -> DefinitionSet:
    source_path = Path(source)
    errors: list[BusinessError] = []
    if not source_path.exists():
        return DefinitionSet(
            {},
            [
                BusinessError(
                    "E_PAGEDEF",
                    0,
                    None,
                    None,
                    f"页定义路径不存在: {source_path}",
                )
            ],
            [str(source_path)],
        )
    try:
        documents, input_format = _collect_documents(source_path)
    except (OSError, json.JSONDecodeError) as exc:
        return DefinitionSet(
            {},
            [
                BusinessError(
                    "E_PAGEDEF",
                    0,
                    None,
                    None,
                    f"无法读取页定义: {exc}",
                )
            ],
            [str(source_path)],
        )
    versions: dict[int, PageLayout] = {}
    source_files = sorted({path for _, path in documents})
    for index, (document, path) in enumerate(documents, start=1):
        fallback_version = index
        if isinstance(document, dict):
            candidate = document.get("schema_version")
            if isinstance(candidate, int) and not isinstance(candidate, bool):
                fallback_version = candidate
        try:
            layout, layout_errors = _parse_layout(
                document,
                fallback_version=fallback_version,
                source_file=path,
            )
        except Exception as exc:
            errors.append(
                BusinessError(
                    "E_PAGEDEF",
                    0,
                    None,
                    None,
                    f"页定义 {path} 解析异常: {exc}",
                    fallback_version,
                )
            )
            continue
        errors.extend(layout_errors)
        if layout is None:
            continue
        if layout.schema_version in versions:
            errors.append(
                BusinessError(
                    "E_PAGEDEF",
                    layout.page_numbers[0] if layout.page_numbers else 0,
                    "schema_version",
                    layout.fields["schema_version"].offset,
                    f"schema_version {layout.schema_version} 重复定义",
                    layout.schema_version,
                )
            )
            continue
        versions[layout.schema_version] = layout
    if len(versions) != 3 and not errors:
        errors.append(
            BusinessError(
                "E_PAGEDEF",
                0,
                None,
                None,
                f"需要三个 schema 版本页定义，实际装载 {len(versions)} 个",
            )
        )
    if not versions and not errors:
        errors.append(
            BusinessError(
                "E_PAGEDEF",
                0,
                None,
                None,
                "未装载到任何页定义",
            )
        )
    return DefinitionSet(versions, errors, source_files, input_format)


def identify_layout(page: bytes, definitions: DefinitionSet) -> tuple[PageLayout | None, str | None]:
    """Identify a page's schema version using its magic and version field."""

    matches: list[PageLayout] = []
    for layout in definitions.versions.values():
        magic_field = layout.fields.get("magic")
        version_field = layout.fields.get("schema_version")
        if magic_field is None or version_field is None:
            continue
        if page[magic_field.offset : magic_field.offset + magic_field.length] != layout.magic:
            continue
        try:
            version = version_field.decode(page)
        except ValueError:
            continue
        if version == layout.schema_version:
            matches.append(layout)
    if len(matches) == 1:
        return matches[0], None
    if len(matches) > 1:
        size_matches = [
            layout for layout in matches if len(page) == layout.page_size
        ]
        if len(size_matches) == 1:
            return size_matches[0], None
    if not matches:
        return None, "页头 magic/schema_version 与任何已装载版本不匹配"
    return None, "页头可匹配多个 schema 版本，无法唯一确定布局"


def layout_names(layout: PageLayout) -> Iterable[str]:
    return layout.fields.keys()

