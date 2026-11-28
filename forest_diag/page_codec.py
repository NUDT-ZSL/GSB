"""Deterministic page and record encoding helpers."""

from __future__ import annotations

from typing import Any

from .checksum import checksum_bytes, checksum_value, encode_uint
from .page_defs import FieldDef, PageLayout


def encode_field(definition: FieldDef, value: Any) -> bytes:
    if definition.encoding == "ascii":
        if isinstance(value, bytes):
            raw = value
        else:
            raw = str(value).encode("ascii")
        if len(raw) > definition.length:
            raise ValueError(
                f"value for {definition.name} is too long for {definition.length} bytes"
            )
        return raw.ljust(definition.length, b"\x00")
    if definition.encoding == "bytes":
        if isinstance(value, str):
            raw = bytes.fromhex(value)
        else:
            raw = bytes(value)
        if len(raw) != definition.length:
            raise ValueError(
                f"value for {definition.name} must be exactly {definition.length} bytes"
            )
        return raw
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError(f"value for {definition.name} must be an integer")
    return encode_uint(value, definition.length, definition.endian)


def record_crc(layout: PageLayout, record: bytes) -> int:
    return checksum_value(
        record,
        layout.record_checksum.algorithm,
        layout.record_checksum.offset,
        layout.record_checksum.length,
    )


def encode_record(layout: PageLayout, values: dict[str, Any]) -> bytes:
    result = bytearray(layout.record_length)
    for name, definition in layout.record_fields.items():
        if name == layout.record_checksum.field:
            continue
        if name not in values:
            raise ValueError(f"missing record field {name}")
        encoded = encode_field(definition, values[name])
        result[definition.offset : definition.offset + definition.length] = encoded
    crc_field = layout.record_fields[layout.record_checksum.field]
    crc = record_crc(layout, bytes(result))
    result[crc_field.offset : crc_field.offset + crc_field.length] = encode_uint(
        crc, crc_field.length, layout.record_checksum.byteorder
    )
    return bytes(result)


def decode_record_values(layout: PageLayout, raw: bytes) -> dict[str, Any]:
    return {
        name: definition.decode(raw)
        for name, definition in layout.record_fields.items()
    }


def build_page(
    layout: PageLayout,
    *,
    page_no: int,
    page_type: int,
    flags: int,
    parent_page: int,
    left_leaf: int,
    right_leaf: int,
    records: list[dict[str, Any]],
    generation_id: bytes = b"GEN001",
    first_child: int = 0,
    next_sibling: int = 0,
) -> bytes:
    """Build a page from canonical records, returning bytes with valid checksum."""

    encoded_records = [encode_record(layout, record) for record in records]
    page = bytearray(layout.page_size)
    slot_count = len(encoded_records)
    slot_start = layout.slot_offset
    slot_directory_end = slot_start + slot_count * layout.slot_entry_length
    if slot_directory_end > layout.page_size:
        raise ValueError("slot directory exceeds page size")
    cursor = layout.page_size
    slots: list[tuple[int, int]] = []
    for encoded in encoded_records:
        cursor -= len(encoded)
        if cursor < slot_directory_end:
            raise ValueError(f"records do not fit page {page_no}")
        page[cursor : cursor + len(encoded)] = encoded
        slots.append((cursor, len(encoded)))

    values: dict[str, Any] = {
        "magic": layout.magic,
        "schema_version": layout.schema_version,
        "page_no": page_no,
        "page_type": page_type,
        "flags": flags,
        "slot_count": slot_count,
        "header_len": layout.header_length,
        "free_start": slot_directory_end,
        "free_end": cursor if records else layout.page_size,
        "checksum": 0,
        "parent_page": parent_page,
        "left_leaf": left_leaf,
        "right_leaf": right_leaf,
        "first_child": first_child,
        "next_sibling": next_sibling,
        "generation_id": generation_id,
    }
    for name, definition in layout.fields.items():
        if name in values:
            value = values[name]
        elif definition.default is not None:
            value = definition.default
        else:
            value = 0 if definition.encoding.startswith("u") else b"\x00" * definition.length
        encoded = encode_field(definition, value)
        page[definition.offset : definition.offset + definition.length] = encoded
    for slot_index, (offset, length) in enumerate(slots):
        entry_start = slot_start + slot_index * layout.slot_entry_length
        slot_values = {"record_offset": offset, "record_length": length}
        for name, definition in layout.slot_fields.items():
            value = slot_values.get(name, 0)
            encoded = encode_field(definition, value)
            page[entry_start + definition.offset : entry_start + definition.offset + definition.length] = encoded
    checksum = checksum_value(
        bytes(page),
        layout.checksum.algorithm,
        layout.checksum.offset,
        layout.checksum.length,
    )
    checksum_encoded = checksum_bytes(
        bytes(page),
        layout.checksum.algorithm,
        layout.checksum.offset,
        layout.checksum.length,
        layout.checksum.byteorder,
    )
    page[layout.checksum.offset : layout.checksum.offset + layout.checksum.length] = checksum_encoded
    assert checksum == int.from_bytes(checksum_encoded, layout.checksum.byteorder)
    return bytes(page)


def rewrite_page_checksum(layout: PageLayout, page: bytes) -> bytes:
    result = bytearray(page)
    encoded = checksum_bytes(
        bytes(result),
        layout.checksum.algorithm,
        layout.checksum.offset,
        layout.checksum.length,
        layout.checksum.byteorder,
    )
    result[layout.checksum.offset : layout.checksum.offset + layout.checksum.length] = encoded
    return bytes(result)

