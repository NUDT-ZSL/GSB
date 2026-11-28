"""Deterministic sample generation.

The generator is intentionally self-contained: page definitions, damaged page
binaries, SQLite snapshots/segments and truth files are all derived from the
same fixed seed and stable ordering.
"""

from __future__ import annotations

import hashlib
import json
import shutil
import sqlite3
from pathlib import Path
from typing import Any

from .constants import DEFAULT_SEED, RECORD_DATA_FIELDS
from .page_codec import build_page, encode_field, rewrite_page_checksum
from .page_defs import DefinitionSet, load_definitions
from .pages import parse_page


PAGE_SPECS: list[dict[str, Any]] = [
    {"page_no": 1, "version": 1, "page_type": 1, "parent": 6, "left": 0, "right": 2, "first_child": 0, "next_sibling": 2},
    {"page_no": 2, "version": 1, "page_type": 1, "parent": 6, "left": 1, "right": 3, "first_child": 0, "next_sibling": 3},
    {"page_no": 3, "version": 1, "page_type": 1, "parent": 6, "left": 2, "right": 4, "first_child": 0, "next_sibling": 4},
    {"page_no": 4, "version": 2, "page_type": 1, "parent": 6, "left": 3, "right": 5, "first_child": 0, "next_sibling": 5},
    {"page_no": 5, "version": 2, "page_type": 1, "parent": 6, "left": 4, "right": 14, "first_child": 0, "next_sibling": 14},
    {"page_no": 6, "version": 2, "page_type": 2, "parent": 0, "left": 0, "right": 0, "first_child": 1, "next_sibling": 0},
    {"page_no": 7, "version": 2, "page_type": 1, "parent": 10, "left": 14, "right": 8, "first_child": 0, "next_sibling": 8},
    {"page_no": 8, "version": 2, "page_type": 1, "parent": 10, "left": 7, "right": 9, "first_child": 0, "next_sibling": 9},
    {"page_no": 9, "version": 3, "page_type": 1, "parent": 10, "left": 8, "right": 11, "first_child": 0, "next_sibling": 0},
    {"page_no": 10, "version": 3, "page_type": 2, "parent": 0, "left": 0, "right": 0, "first_child": 7, "next_sibling": 0},
    {"page_no": 11, "version": 3, "page_type": 1, "parent": 13, "left": 9, "right": 12, "first_child": 0, "next_sibling": 12},
    {"page_no": 12, "version": 3, "page_type": 1, "parent": 13, "left": 11, "right": 0, "first_child": 0, "next_sibling": 0},
    {"page_no": 13, "version": 1, "page_type": 2, "parent": 0, "left": 0, "right": 0, "first_child": 11, "next_sibling": 0},
    {"page_no": 14, "version": 1, "page_type": 1, "parent": 6, "left": 5, "right": 7, "first_child": 0, "next_sibling": 0},
    {"page_no": 15, "version": 3, "page_type": 2, "parent": 0, "left": 0, "right": 0, "first_child": 0, "next_sibling": 0},
]

PAGE_VERSION_PAGES = {
    1: [1, 2, 3, 13, 14],
    2: [4, 5, 6, 7, 8],
    3: [9, 10, 11, 12, 15],
}

ALL_KEYS = [f"P{index:07d}" for index in range(1, 13)] + [
    f"C{index:07d}" for index in range(1, 11)
]

LEAF_ORDER = [1, 2, 3, 4, 5, 14, 7, 8, 9, 11, 12]


def _field(
    name: str,
    offset: int,
    length: int,
    field_type: str,
    *,
    endian: str = "big",
    default: Any = None,
    label: str = "",
) -> dict[str, Any]:
    result: dict[str, Any] = {
        "name": name,
        "offset": offset,
        "length": length,
        "type": field_type,
        "endian": endian,
    }
    if default is not None:
        result["default"] = default
    if label:
        result["label"] = label
    return result


def _record_layout() -> dict[str, Any]:
    return {
        "length": 44,
        "fields": [
            _field("key", 0, 8, "ascii", label="巡护日志键"),
            _field("logical_time", 8, 4, "u32", label="逻辑时刻"),
            _field("ranger", 12, 8, "ascii", label="巡护员"),
            _field("route", 20, 8, "ascii", label="巡护路线"),
            _field("event", 28, 8, "ascii", label="事件编码"),
            _field("comm_seq", 36, 4, "u32", label="通信序号"),
            _field("record_crc", 40, 4, "u32", label="记录校验和"),
        ],
        "checksum": {
            "algorithm": "crc32",
            "field": "record_crc",
            "offset": 40,
            "length": 4,
            "byteorder": "big",
        },
    }


def _slot_directory() -> dict[str, Any]:
    return {
        "offset": "header_length",
        "entry_length": 4,
        "fields": [
            _field("record_offset", 0, 2, "u16"),
            _field("record_length", 2, 2, "u16"),
        ],
    }


def _definitions() -> list[dict[str, Any]]:
    common_page_types = {"1": "leaf", "2": "internal"}
    return [
        {
            "schema_version": 1,
            "page_size": 512,
            "default_header_length": 32,
            "magic": "FG1",
            "page_numbers": PAGE_VERSION_PAGES[1],
            "header_fields": [
                _field("magic", 0, 3, "ascii", default="FG1"),
                _field("schema_version", 3, 1, "u8", default=1),
                _field("page_no", 4, 2, "u16"),
                _field("page_type", 6, 1, "u8"),
                _field("flags", 7, 1, "u8", default=0),
                _field("slot_count", 8, 2, "u16"),
                _field("header_len", 10, 2, "u16", default=32),
                _field("free_start", 12, 2, "u16"),
                _field("free_end", 14, 2, "u16"),
                _field("checksum", 16, 4, "u32"),
                _field("parent_page", 20, 2, "u16"),
                _field("left_leaf", 22, 2, "u16"),
                _field("right_leaf", 24, 2, "u16"),
                _field("generation_id", 26, 2, "ascii"),
                _field("first_child", 28, 2, "u16"),
                _field("next_sibling", 30, 2, "u16"),
            ],
            "checksum": {
                "algorithm": "crc32",
                "offset": 16,
                "length": 4,
                "byteorder": "big",
            },
            "slot_directory": _slot_directory(),
            "record_layout": _record_layout(),
            "page_types": common_page_types,
        },
        {
            "schema_version": 2,
            "page_size": 1024,
            "default_header_length": 40,
            "magic": "FG2",
            "page_numbers": PAGE_VERSION_PAGES[2],
            "header_fields": [
                _field("magic", 0, 3, "ascii", default="FG2"),
                _field("flags", 3, 1, "u8", default=0),
                _field("page_type", 4, 1, "u8"),
                _field("schema_version", 5, 1, "u8", default=2),
                _field("page_no", 6, 2, "u16"),
                _field("slot_count", 8, 2, "u16"),
                _field("free_start", 10, 2, "u16"),
                _field("free_end", 12, 2, "u16"),
                _field("header_len", 14, 2, "u16", default=40),
                _field("checksum", 16, 4, "u32"),
                _field("parent_page", 20, 2, "u16"),
                _field("left_leaf", 22, 2, "u16"),
                _field("right_leaf", 24, 2, "u16"),
                _field("generation_id", 26, 4, "ascii"),
                _field("first_child", 30, 2, "u16"),
                _field("next_sibling", 32, 2, "u16"),
                _field("reserved", 34, 6, "bytes"),
            ],
            "checksum": {
                "algorithm": "adler32",
                "offset": 16,
                "length": 4,
                "byteorder": "big",
            },
            "slot_directory": _slot_directory(),
            "record_layout": _record_layout(),
            "page_types": common_page_types,
        },
        {
            "schema_version": 3,
            "page_size": 768,
            "default_header_length": 36,
            "magic": "FG3",
            "page_numbers": PAGE_VERSION_PAGES[3],
            "header_fields": [
                _field("magic", 0, 3, "ascii", default="FG3"),
                _field("schema_version", 3, 1, "u8", default=3),
                _field("page_no", 4, 2, "u16"),
                _field("page_type", 6, 1, "u8"),
                _field("flags", 7, 1, "u8", default=0),
                _field("free_start", 8, 2, "u16"),
                _field("free_end", 10, 2, "u16"),
                _field("slot_count", 12, 2, "u16"),
                _field("header_len", 14, 2, "u16", default=36),
                _field("parent_page", 16, 2, "u16"),
                _field("left_leaf", 18, 2, "u16"),
                _field("right_leaf", 20, 2, "u16"),
                _field("checksum", 22, 4, "u32"),
                _field("generation_id", 26, 6, "ascii"),
                _field("first_child", 32, 2, "u16"),
                _field("next_sibling", 34, 2, "u16"),
            ],
            "checksum": {
                "algorithm": "fnv1a32",
                "offset": 22,
                "length": 4,
                "byteorder": "little",
            },
            "slot_directory": _slot_directory(),
            "record_layout": _record_layout(),
            "page_types": common_page_types,
        },
    ]


def _write_json(path: Path, value: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(value, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )


def _write_definitions(out: Path) -> list[dict[str, Any]]:
    definitions = _definitions()
    definitions_dir = out / "page_defs"
    definitions_dir.mkdir(parents=True, exist_ok=True)
    for definition in definitions:
        version = definition["schema_version"]
        document = {
            "format": "forest-page-def/v1",
            "seed": DEFAULT_SEED,
            **definition,
        }
        _write_json(definitions_dir / f"v{version}.json", document)
    _write_json(
        definitions_dir / "index.json",
        {
            "format": "forest-page-def-set/v1",
            "seed": DEFAULT_SEED,
            "schema_versions": [1, 2, 3],
            "versions": definitions,
        },
    )
    return definitions


def _canonical_records() -> dict[str, dict[str, Any]]:
    records: dict[str, dict[str, Any]] = {}
    for index, key in enumerate(ALL_KEYS, start=1):
        records[key] = {
            "key": key,
            "logical_time": 1760000000 + index * 60,
            "ranger": f"RNG{index:05d}",
            "route": f"RTE{index:05d}",
            "event": f"EVT{index:05d}",
            "comm_seq": 100 + index * 7,
        }
    return records


def _old_value(field_name: str, value: Any, index: int) -> Any:
    if isinstance(value, int):
        return max(1, value - 10 - index)
    if isinstance(value, str):
        return f"OLD{index:05d}"[-len(value) :]
    return value


def _populate_database(
    db_path: Path,
    records: dict[str, dict[str, Any]],
    page_specs: list[dict[str, Any]],
) -> dict[str, Any]:
    if db_path.exists():
        db_path.unlink()
    connection = sqlite3.connect(db_path)
    try:
        connection.execute("PRAGMA page_size = 4096")
        connection.execute("PRAGMA journal_mode = DELETE")
        connection.execute("PRAGMA synchronous = OFF")
        connection.execute("PRAGMA auto_vacuum = NONE")
        connection.execute("PRAGMA application_id = 1179925316")
        connection.execute("PRAGMA user_version = 1")
        connection.executescript(
            """
            CREATE TABLE metadata (
                name TEXT PRIMARY KEY,
                value TEXT NOT NULL
            );
            CREATE TABLE config_snapshot (
                snapshot_id INTEGER NOT NULL,
                logical_time INTEGER NOT NULL,
                kind TEXT NOT NULL,
                key TEXT NOT NULL,
                field TEXT NOT NULL,
                value TEXT NOT NULL,
                PRIMARY KEY (snapshot_id, kind, key, field)
            );
            CREATE TABLE log_segment (
                segment_seq INTEGER NOT NULL,
                logical_time INTEGER NOT NULL,
                kind TEXT NOT NULL,
                key TEXT NOT NULL,
                field TEXT NOT NULL,
                value TEXT NOT NULL,
                PRIMARY KEY (segment_seq, kind, key, field)
            );
            CREATE TABLE patrol_log (
                key TEXT NOT NULL,
                field TEXT NOT NULL,
                value TEXT NOT NULL,
                logical_time INTEGER NOT NULL,
                source TEXT NOT NULL,
                PRIMARY KEY (key, field)
            );
            CREATE TABLE comm_log (
                key TEXT NOT NULL,
                field TEXT NOT NULL,
                value TEXT NOT NULL,
                logical_time INTEGER NOT NULL,
                source TEXT NOT NULL,
                PRIMARY KEY (key, field)
            );
            CREATE TABLE page_catalog (
                page_no INTEGER PRIMARY KEY,
                file TEXT NOT NULL,
                schema_version INTEGER NOT NULL,
                page_type INTEGER NOT NULL,
                parent_page INTEGER NOT NULL,
                left_leaf INTEGER NOT NULL,
                right_leaf INTEGER NOT NULL,
                first_child INTEGER NOT NULL,
                next_sibling INTEGER NOT NULL,
                corruption_type TEXT,
                expected_status TEXT NOT NULL
            );
            """
        )
        connection.executemany(
            "INSERT INTO metadata(name, value) VALUES (?, ?)",
            [
                ("format", "forest-state/v1"),
                ("seed", str(DEFAULT_SEED)),
                ("logical_time_origin", "100"),
            ],
        )
        snapshot_rows: list[tuple[Any, ...]] = []
        segment_rows: list[tuple[Any, ...]] = []
        final_rows: dict[str, list[tuple[Any, ...]]] = {
            "patrol_log": [],
            "comm_log": [],
        }
        source_summary: dict[str, dict[str, str]] = {}
        segment_seq = 0
        for record_index, (key, record) in enumerate(records.items(), start=1):
            kind = "patrol" if key.startswith("P") else "comm"
            table_name = "patrol_log" if kind == "patrol" else "comm_log"
            source_summary[key] = {}
            for field_index, field_name in enumerate(RECORD_DATA_FIELDS):
                value = record[field_name]
                mode = (record_index * 7 + field_index * 3) % 3
                if mode == 0:
                    snapshot_value = value
                    final_source = "snapshot:1"
                    final_time = 100
                else:
                    snapshot_value = _old_value(field_name, value, record_index)
                    final_source = "pending"
                    final_time = 0
                snapshot_rows.append(
                    (1, 100, kind, key, field_name, str(snapshot_value))
                )
                if mode == 1:
                    segment_seq += 1
                    final_time = 500 + segment_seq
                    segment_rows.append(
                        (
                            segment_seq,
                            final_time,
                            kind,
                            key,
                            field_name,
                            str(value),
                        )
                    )
                    final_source = f"log_segment:{segment_seq}"
                elif mode == 2:
                    stale = _old_value(field_name, value, record_index + 100)
                    segment_seq += 1
                    segment_rows.append(
                        (
                            segment_seq,
                            400 + segment_seq,
                            kind,
                            key,
                            field_name,
                            str(stale),
                        )
                    )
                    segment_seq += 1
                    final_time = 900 + segment_seq
                    segment_rows.append(
                        (
                            segment_seq,
                            final_time,
                            kind,
                            key,
                            field_name,
                            str(value),
                        )
                    )
                    final_source = f"log_segment:{segment_seq}"
                final_rows[table_name].append(
                    (key, field_name, str(value), final_time, final_source)
                )
                source_summary[key][field_name] = final_source
        connection.executemany(
            "INSERT INTO config_snapshot"
            "(snapshot_id, logical_time, kind, key, field, value) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            snapshot_rows,
        )
        connection.executemany(
            "INSERT INTO log_segment"
            "(segment_seq, logical_time, kind, key, field, value) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            segment_rows,
        )
        connection.executemany(
            "INSERT INTO patrol_log(key, field, value, logical_time, source) "
            "VALUES (?, ?, ?, ?, ?)",
            final_rows["patrol_log"],
        )
        connection.executemany(
            "INSERT INTO comm_log(key, field, value, logical_time, source) "
            "VALUES (?, ?, ?, ?, ?)",
            final_rows["comm_log"],
        )
        connection.commit()
    finally:
        connection.close()
    return source_summary


def _page_records(
    records: dict[str, dict[str, Any]],
    page_specs: list[dict[str, Any]],
) -> dict[int, list[dict[str, Any]]]:
    leaf_pages = LEAF_ORDER
    page_records: dict[int, list[dict[str, Any]]] = {
        page_no: [] for page_no in leaf_pages
    }
    for index, key in enumerate(ALL_KEYS):
        page_no = leaf_pages[index // 2]
        page_records[page_no].append(records[key])
    return page_records


def _slot_positions(page: bytes, layout: Any, slot_count: int) -> list[tuple[int, int]]:
    positions: list[tuple[int, int]] = []
    for slot_index in range(slot_count):
        entry = layout.slot_offset + slot_index * layout.slot_entry_length
        offset = layout.slot_fields["record_offset"].decode(page[entry : entry + layout.slot_entry_length])
        length = layout.slot_fields["record_length"].decode(page[entry : entry + layout.slot_entry_length])
        positions.append((int(offset), int(length)))
    return positions


def _set_slot_length(
    page: bytearray,
    layout: Any,
    slot_index: int,
    value: int,
) -> tuple[int, int]:
    entry = layout.slot_offset + slot_index * layout.slot_entry_length
    definition = layout.slot_fields["record_length"]
    start = entry + definition.offset
    old = int.from_bytes(page[start : start + definition.length], definition.endian)
    page[start : start + definition.length] = encode_field(definition, value)
    return start, old


def _apply_corruptions(
    pages: dict[int, bytes],
    definitions: DefinitionSet,
) -> tuple[dict[int, bytes], list[dict[str, Any]]]:
    damaged = dict(pages)
    injections: list[dict[str, Any]] = []

    def add_injection(
        page_no: int,
        corruption_type: str,
        description: str,
        field_name: str,
        offset: int,
        original: bytes,
        damaged_value: bytes,
        expected_status: str,
        affected_keys: list[str],
    ) -> None:
        injections.append(
            {
                "page_no": page_no,
                "type": corruption_type,
                "description": description,
                "field": field_name,
                "offset": offset,
                "length": len(original),
                "original_hex": original.hex(),
                "damaged_hex": damaged_value.hex(),
                "expected_status": expected_status,
                "expected_affected_keys": affected_keys,
            }
        )

    layout = definitions.versions[1]
    page = bytearray(damaged[2])
    positions = _slot_positions(page, layout, len(_slot_positions(page, layout, layout.fields["slot_count"].decode(page))))
    offset, _ = positions[0]
    target = offset + layout.record_fields["ranger"].offset
    original = bytes(page[target : target + 1])
    page[target] = ord("Y") if page[target] != ord("Y") else ord("Z")
    damaged[2] = bytes(page)
    affected_key = layout.record_fields["key"].decode(
        page[offset : offset + layout.record_fields["key"].length]
    )
    add_injection(
        2,
        "checksum_mismatch",
        "翻转首条记录的巡护员字段首字节，仅破坏记录内容，不改写页校验和",
        "ranger",
        target,
        original,
        bytes(page[target : target + 1]),
        "校验和不符",
        [affected_key],
    )

    page = bytearray(damaged[3])
    slot_count = layout.fields["slot_count"].decode(page)
    positions = _slot_positions(page, layout, slot_count)
    offset, length = positions[1]
    target = offset + layout.record_fields["event"].offset
    original = bytes(page[target : target + 16])
    page[target : target + 16] = b"\x00" * 16
    damaged[3] = bytes(page)
    affected_key = layout.record_fields["key"].decode(page[offset : offset + layout.record_fields["key"].length])
    add_injection(
        3,
        "record_truncation",
        "模拟写入中断，第二条记录的事件/通信序号/记录校验和尾部清零",
        "event..record_crc",
        target,
        original,
        b"\x00" * 16,
        "记录截断",
        [affected_key],
    )

    layout = definitions.versions[2]
    page = bytearray(damaged[5])
    definition = layout.fields["header_len"]
    target = definition.offset
    original = bytes(page[target : target + definition.length])
    page[target : target + definition.length] = encode_field(definition, 0xFFFF)
    damaged[5] = rewrite_page_checksum(layout, bytes(page))
    add_injection(
        5,
        "header_corruption",
        "页头长度字段被破坏，解析时按 schema v2 默认页头长度回退",
        "header_len",
        target,
        original,
        encode_field(definition, 0xFFFF),
        "页头损坏",
        [],
    )

    layout = definitions.versions[2]
    page = bytearray(damaged[8])
    slot_count = layout.fields["slot_count"].decode(page)
    positions = _slot_positions(page, layout, slot_count)
    offset, _ = positions[1]
    target = offset + layout.record_fields["route"].offset
    original = bytes(page[target : target + 1])
    page[target] = ord("Q") if page[target] != ord("Q") else ord("W")
    damaged[8] = bytes(page)
    affected_key = layout.record_fields["key"].decode(page[offset : offset + layout.record_fields["key"].length])
    add_injection(
        8,
        "checksum_mismatch",
        "翻转第二条记录的路线字段首字节，页与记录校验和均不符",
        "route",
        target,
        original,
        bytes(page[target : target + 1]),
        "校验和不符",
        [affected_key],
    )

    layout = definitions.versions[3]
    page = bytearray(damaged[11])
    slot_count = layout.fields["slot_count"].decode(page)
    positions = _slot_positions(page, layout, slot_count)
    offset, old_length = positions[1]
    target, _ = _set_slot_length(page, layout, 1, layout.page_size)
    damaged[11] = bytes(page)
    affected_key = layout.record_fields["key"].decode(page[offset : offset + layout.record_fields["key"].length])
    add_injection(
        11,
        "record_truncation",
        "第二条记录的槽位长度被写成整页长度，记录边界越过页尾",
        "record_length",
        target,
        old_length.to_bytes(2, "big"),
        layout.page_size.to_bytes(2, "big"),
        "记录截断",
        [affected_key],
    )

    layout = definitions.versions[1]
    page = bytearray(damaged[14])
    slot_count = layout.fields["slot_count"].decode(page)
    positions = _slot_positions(page, layout, slot_count)
    offset, _ = positions[0]
    target = offset + layout.record_fields["comm_seq"].offset + 3
    original = bytes(page[target : target + 1])
    page[target] ^= 0x01
    damaged[14] = bytes(page)
    affected_key = layout.record_fields["key"].decode(page[offset : offset + layout.record_fields["key"].length])
    add_injection(
        14,
        "checksum_mismatch",
        "翻转首条记录通信序号最低字节，结构边界保持完整",
        "comm_seq",
        target,
        original,
        bytes(page[target : target + 1]),
        "校验和不符",
        [affected_key],
    )
    return damaged, injections


def _generation_id(layout: Any, page_no: int) -> bytes:
    length = layout.fields["generation_id"].length
    return f"G{page_no:0{max(1, length - 1)}d}"[:length].encode("ascii")


def _build_pages(
    definitions: DefinitionSet,
    records: dict[str, dict[str, Any]],
    page_specs: list[dict[str, Any]],
) -> tuple[dict[int, bytes], dict[int, list[dict[str, Any]]]]:
    page_records = _page_records(records, page_specs)
    pages: dict[int, bytes] = {}
    for spec in page_specs:
        layout = definitions.versions[spec["version"]]
        pages[spec["page_no"]] = build_page(
            layout,
            page_no=spec["page_no"],
            page_type=spec["page_type"],
            flags=0,
            parent_page=spec["parent"],
            left_leaf=spec["left"],
            right_leaf=spec["right"],
            records=page_records.get(spec["page_no"], []),
            generation_id=_generation_id(layout, spec["page_no"]),
            first_child=spec["first_child"],
            next_sibling=spec["next_sibling"],
        )
    return pages, page_records


def _file_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def _export_state_files(out: Path) -> None:
    connection = sqlite3.connect(f"file:{out / 'forest_state.sqlite3'}?mode=ro", uri=True)
    try:
        exports = {
            "config_snapshot.jsonl": (
                "SELECT snapshot_id, logical_time, kind, key, field, value "
                "FROM config_snapshot ORDER BY logical_time, snapshot_id, kind, key, field",
                ("snapshot_id", "logical_time", "kind", "key", "field", "value"),
            ),
            "log_segments.jsonl": (
                "SELECT segment_seq, logical_time, kind, key, field, value "
                "FROM log_segment ORDER BY segment_seq, kind, key, field",
                ("segment_seq", "logical_time", "kind", "key", "field", "value"),
            ),
            "patrol_log.jsonl": (
                "SELECT key, field, value, logical_time, source "
                "FROM patrol_log ORDER BY key, field",
                ("key", "field", "value", "logical_time", "source"),
            ),
            "comm_log.jsonl": (
                "SELECT key, field, value, logical_time, source "
                "FROM comm_log ORDER BY key, field",
                ("key", "field", "value", "logical_time", "source"),
            ),
        }
        for filename, (query, columns) in exports.items():
            rows = connection.execute(query).fetchall()
            path = out / filename
            with path.open("w", encoding="utf-8", newline="\n") as handle:
                for row in rows:
                    handle.write(
                        json.dumps(
                            dict(zip(columns, row)),
                            ensure_ascii=False,
                            sort_keys=True,
                        )
                        + "\n"
                    )
    finally:
        connection.close()


def generate_sample(out_dir: str | Path, seed: int = DEFAULT_SEED) -> dict[str, Any]:
    if seed != DEFAULT_SEED:
        raise ValueError(f"本样本格式仅支持固定种子 {DEFAULT_SEED}")
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    for name in ("page_defs", "data_pages", "diagnosis"):
        path = out / name
        if path.exists():
            shutil.rmtree(path)
    for name in (
        "forest_state.sqlite3",
        "truth.json",
        "corruption_manifest.json",
        "config_snapshot.jsonl",
        "log_segments.jsonl",
        "patrol_log.jsonl",
        "comm_log.jsonl",
        "sample_manifest.json",
        "diagnosis.json",
        "summary.txt",
    ):
        path = out / name
        if path.is_file():
            path.unlink()
    for suffix in ("-wal", "-shm", "-journal"):
        path = out / f"forest_state.sqlite3{suffix}"
        if path.is_file():
            path.unlink()

    definitions_json = _write_definitions(out)
    definitions = load_definitions(out / "page_defs" / "index.json")
    if not definitions.ok:
        raise RuntimeError(
            f"生成的页定义未通过自校验: {[e.to_dict() for e in definitions.errors]}"
        )
    records = _canonical_records()
    pages, page_records = _build_pages(definitions, records, PAGE_SPECS)
    damaged_pages, injections = _apply_corruptions(pages, definitions)
    data_dir = out / "data_pages"
    data_dir.mkdir(parents=True, exist_ok=True)
    for page_no, page_bytes in sorted(damaged_pages.items()):
        (data_dir / f"page_{page_no:04d}.bin").write_bytes(page_bytes)

    source_summary = _populate_database(
        out / "forest_state.sqlite3",
        records,
        PAGE_SPECS,
    )
    injections_by_page = {item["page_no"]: item for item in injections}
    expected_status_by_page = {1: "完好", 2: "校验和不符", 3: "记录截断", 4: "完好"}
    for page_no in (5, 8, 11, 14):
        expected_status_by_page[page_no] = injections_by_page[page_no]["expected_status"]
    for spec in PAGE_SPECS:
        expected_status_by_page.setdefault(
            spec["page_no"],
            "完好" if spec["page_type"] == 2 else "完好",
        )
    connection = sqlite3.connect(out / "forest_state.sqlite3")
    try:
        connection.executemany(
            "INSERT INTO page_catalog"
            "(page_no, file, schema_version, page_type, parent_page, left_leaf, "
            "right_leaf, first_child, next_sibling, corruption_type, expected_status) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            [
                (
                    spec["page_no"],
                    f"data_pages/page_{spec['page_no']:04d}.bin",
                    spec["version"],
                    spec["page_type"],
                    spec["parent"],
                    spec["left"],
                    spec["right"],
                    spec["first_child"],
                    spec["next_sibling"],
                    injections_by_page.get(spec["page_no"], {}).get("type"),
                    expected_status_by_page[spec["page_no"]],
                )
                for spec in PAGE_SPECS
            ],
        )
        connection.commit()
    finally:
        connection.close()
    _export_state_files(out)

    page_truth: list[dict[str, Any]] = []
    for path in sorted(data_dir.glob("page_*.bin")):
        page_no = int("".join(char for char in path.stem if char.isdigit()))
        parsed = parse_page(path, definitions, file_page_no=page_no)
        spec = next(item for item in PAGE_SPECS if item["page_no"] == page_no)
        if parsed.status != expected_status_by_page[page_no]:
            raise RuntimeError(
                f"页 {page_no} 生成状态 {parsed.status} "
                f"与期望 {expected_status_by_page[page_no]} 不一致"
            )
        page_truth.append(
            {
                "page_no": page_no,
                "schema_version": spec["version"],
                "page_type": spec["page_type"],
                "parent_page": spec["parent"],
                "left_leaf": spec["left"],
                "right_leaf": spec["right"],
                "first_child": spec["first_child"],
                "next_sibling": spec["next_sibling"],
                "keys": [
                    record["key"] for record in page_records.get(page_no, [])
                ],
                "records": page_records.get(page_no, []),
                "expected_status": expected_status_by_page[page_no],
                "actual_status_at_generation": parsed.status,
                "stored_checksum": parsed.checksum_stored,
                "calculated_checksum": parsed.checksum_calculated,
                "first_anomaly_offset": parsed.first_anomaly_offset,
                "fallback_used": parsed.fallback_used,
                "fallback_basis": parsed.fallback_basis,
                "affected_keys": injections_by_page.get(page_no, {}).get(
                    "expected_affected_keys", []
                ),
                "corruption_type": injections_by_page.get(page_no, {}).get("type"),
            }
        )
    truth = {
        "format": "forest-sample-truth/v1",
        "seed": seed,
        "page_definitions": {
            str(item["schema_version"]): item for item in definitions_json
        },
        "leaf_order": LEAF_ORDER,
        "roots": [6, 10, 13, 15],
        "records": records,
        "replay_sources": source_summary,
        "pages": page_truth,
        "expected_damaged_pages": [2, 3, 5, 8, 11, 14],
        "expected_recoverable_keys": ALL_KEYS,
        "expected_unrecoverable_keys": [],
    }
    _write_json(out / "truth.json", truth)
    _write_json(
        out / "corruption_manifest.json",
        {
            "format": "forest-corruption-manifest/v1",
            "seed": seed,
            "injections": injections,
            "count": len(injections),
        },
    )
    files = collect_manifest_files(out)
    manifest = {
        "format": "forest-sample-manifest/v1",
        "seed": seed,
        "deterministic": True,
        "file_count": len(files) + 1,
        "hashed_file_count": len(files),
        "files": files,
    }
    _write_json(out / "sample_manifest.json", manifest)
    return {
        "output": str(out),
        "seed": seed,
        "file_count": len(files) + 1,
        "damaged_pages": sorted(injections_by_page),
        "db": str(out / "forest_state.sqlite3"),
        "truth": str(out / "truth.json"),
    }


def collect_manifest_files(out: str | Path) -> list[dict[str, Any]]:
    """Return deterministic hashes for sample-owned files only."""

    root = Path(out)
    candidates: list[Path] = []
    for directory in ("page_defs", "data_pages"):
        directory_path = root / directory
        if directory_path.exists():
            candidates.extend(path for path in directory_path.rglob("*") if path.is_file())
    for name in (
        "forest_state.sqlite3",
        "truth.json",
        "corruption_manifest.json",
        "config_snapshot.jsonl",
        "log_segments.jsonl",
        "patrol_log.jsonl",
        "comm_log.jsonl",
    ):
        path = root / name
        if path.is_file():
            candidates.append(path)
    files = []
    for path in sorted(candidates, key=lambda item: str(item.relative_to(root))):
        files.append(
            {
                "path": str(path.relative_to(root)),
                "size": path.stat().st_size,
                "sha256": _file_sha256(path),
            }
        )
    return files

