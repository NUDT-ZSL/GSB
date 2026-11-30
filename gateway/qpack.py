"""QPACK wire-format decoding primitives.

Only the decoder-side pieces needed by the gateway are implemented, together
with a few small encoding helpers used to build deterministic fixtures.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Tuple

from . import huffman
from .static_table import STATIC_TABLE


class QpackError(ValueError):
    pass


class CountError(QpackError):
    pass


def decode_integer(
    data: bytes, pos: int, prefix_bits: int
) -> Tuple[int, int]:
    if not 0 < prefix_bits <= 8:
        raise QpackError("invalid integer prefix")
    if pos >= len(data):
        raise QpackError("truncated prefixed integer")
    mask = (1 << prefix_bits) - 1
    value = data[pos] & mask
    pos += 1
    if value < mask:
        return value, pos
    shift = 0
    while True:
        if pos >= len(data):
            raise QpackError("truncated prefixed integer")
        byte = data[pos]
        pos += 1
        value += (byte & 0x7F) << shift
        if value > (1 << 62):
            raise QpackError("prefixed integer overflow")
        if not byte & 0x80:
            return value, pos
        shift += 7
        if shift > 63:
            raise QpackError("prefixed integer overflow")


def encode_integer(value: int, prefix_bits: int, first_byte: int = 0) -> bytes:
    if value < 0:
        raise ValueError("negative integer")
    mask = (1 << prefix_bits) - 1
    if value < mask:
        return bytes([(first_byte & ~mask) | value])
    output = bytearray([(first_byte & ~mask) | mask])
    value -= mask
    while value >= 128:
        output.append((value % 128) + 128)
        value //= 128
    output.append(value)
    return bytes(output)


def decode_string(
    data: bytes, pos: int, prefix_bits: int
) -> Tuple[str, int, bool]:
    if pos >= len(data):
        raise QpackError("truncated string")
    is_huffman = bool(data[pos] & (1 << prefix_bits))
    length, pos = decode_integer(data, pos, prefix_bits)
    end = pos + length
    if end > len(data):
        raise QpackError("truncated string literal")
    raw = data[pos:end]
    if is_huffman:
        try:
            raw = huffman.decode(raw)
        except huffman.HuffmanError as exc:
            raise QpackError(str(exc)) from exc
    return raw.decode("utf-8", "replace"), end, is_huffman


def encode_string(
    value: str,
    prefix_bits: int = 7,
    first_byte: int = 0,
    use_huffman: bool = False,
) -> bytes:
    raw = value.encode("utf-8")
    if use_huffman:
        encoded = huffman.encode(raw)
        return encode_integer(
            len(encoded), prefix_bits, first_byte | (1 << prefix_bits)
        ) + encoded
    return encode_integer(len(raw), prefix_bits, first_byte) + raw


def required_insert_count(
    encoded: int, total_inserts: int, max_entries: int
) -> int:
    if encoded == 0:
        return 0
    if max_entries <= 0:
        raise CountError("non-zero Required Insert Count with zero capacity")
    full_range = 2 * max_entries
    if encoded > full_range:
        raise CountError("Required Insert Count encoding exceeds full range")
    max_value = total_inserts + max_entries
    max_wrapped = (max_value // full_range) * full_range
    required = max_wrapped + encoded - 1
    if required > max_value:
        if required <= full_range:
            raise CountError("Required Insert Count wrapped below zero")
        required -= full_range
    if required == 0:
        raise CountError("zero Required Insert Count must use encoding 0")
    return required


@dataclass
class FieldLine:
    representation: str
    name: Optional[str] = None
    value: Optional[str] = None
    table: Optional[str] = None
    index: Optional[int] = None
    absolute_index: Optional[int] = None
    never_indexed: bool = False
    huffman_name: bool = False
    huffman_value: bool = False

    def to_dict(self) -> Dict[str, Any]:
        result: Dict[str, Any] = {"representation": self.representation}
        if self.name is not None:
            result["name"] = self.name
        if self.value is not None:
            result["value"] = self.value
        if self.table is not None:
            result["table"] = self.table
        if self.index is not None:
            result["index"] = self.index
        if self.absolute_index is not None:
            result["absolute_index"] = self.absolute_index
        if self.never_indexed:
            result["never_indexed"] = True
        if self.huffman_name:
            result["huffman_name"] = True
        if self.huffman_value:
            result["huffman_value"] = True
        return result


@dataclass
class ParsedFieldSection:
    required_insert_count: int
    base: int
    lines: List[FieldLine] = field(default_factory=list)
    encoded_required_insert_count: Optional[int] = None
    delta_base: Optional[int] = None
    base_negative: bool = False

    @property
    def dynamic_absolute_indices(self) -> List[int]:
        return sorted(
            {
                line.absolute_index
                for line in self.lines
                if line.table == "dynamic" and line.absolute_index is not None
            }
        )

    def minimum_insert_count(self) -> int:
        minimum = self.required_insert_count
        refs = self.dynamic_absolute_indices
        if refs:
            minimum = max(minimum, refs[-1] + 1)
        return minimum


def decode_field_section(
    raw: bytes, decoder_insert_count: int, max_entries: int
) -> ParsedFieldSection:
    if not raw:
        raise QpackError("empty encoded field section")
    encoded_ric, pos = decode_integer(raw, 0, 8)
    required = required_insert_count(
        encoded_ric, decoder_insert_count, max_entries
    )
    if pos >= len(raw):
        raise QpackError("missing Delta Base")
    sign = bool(raw[pos] & 0x80)
    delta_base, pos = decode_integer(raw, pos, 7)
    if sign:
        if required <= delta_base:
            raise QpackError("negative Base")
        base = required - delta_base - 1
    else:
        base = required + delta_base

    section = ParsedFieldSection(
        required_insert_count=required,
        base=base,
        encoded_required_insert_count=encoded_ric,
        delta_base=delta_base,
        base_negative=sign,
    )
    while pos < len(raw):
        first = raw[pos]
        if first & 0x80:
            table = "static" if first & 0x40 else "dynamic"
            index, pos = decode_integer(raw, pos, 6)
            if table == "static":
                if index >= len(STATIC_TABLE):
                    raise QpackError("static table index out of range")
                name, value = STATIC_TABLE[index]
                section.lines.append(
                    FieldLine(
                        "indexed_static",
                        name=name,
                        value=value,
                        table="static",
                        index=index,
                    )
                )
            else:
                absolute = base - index - 1
                if absolute < 0:
                    raise QpackError("relative dynamic index before table start")
                section.lines.append(
                    FieldLine(
                        "indexed_dynamic",
                        table="dynamic",
                        index=index,
                        absolute_index=absolute,
                    )
                )
        elif first & 0xC0 == 0x40:
            never = bool(first & 0x20)
            table = "static" if first & 0x10 else "dynamic"
            index, pos = decode_integer(raw, pos, 4)
            value, pos, value_huffman = decode_string(raw, pos, 7)
            if table == "static":
                if index >= len(STATIC_TABLE):
                    raise QpackError("static table index out of range")
                name = STATIC_TABLE[index][0]
                section.lines.append(
                    FieldLine(
                        "literal_name_ref_static",
                        name=name,
                        value=value,
                        table="static",
                        index=index,
                        never_indexed=never,
                        huffman_value=value_huffman,
                    )
                )
            else:
                absolute = base - index - 1
                if absolute < 0:
                    raise QpackError("relative dynamic index before table start")
                section.lines.append(
                    FieldLine(
                        "literal_name_ref_dynamic",
                        value=value,
                        table="dynamic",
                        index=index,
                        absolute_index=absolute,
                        never_indexed=never,
                        huffman_value=value_huffman,
                    )
                )
        elif first & 0xE0 == 0x20:
            never = bool(first & 0x10)
            name, pos, name_huffman = decode_string(raw, pos, 3)
            value, pos, value_huffman = decode_string(raw, pos, 7)
            section.lines.append(
                FieldLine(
                    "literal",
                    name=name,
                    value=value,
                    never_indexed=never,
                    huffman_name=name_huffman,
                    huffman_value=value_huffman,
                )
            )
        elif first & 0xF0 == 0x10:
            index, pos = decode_integer(raw, pos, 4)
            section.lines.append(
                FieldLine(
                    "post_base_indexed_dynamic",
                    table="dynamic",
                    index=index,
                    absolute_index=base + index,
                )
            )
        elif first & 0xF0 == 0x00:
            never = bool(first & 0x08)
            index, pos = decode_integer(raw, pos, 3)
            value, pos, value_huffman = decode_string(raw, pos, 7)
            section.lines.append(
                FieldLine(
                    "post_base_literal_name_ref_dynamic",
                    value=value,
                    table="dynamic",
                    index=index,
                    absolute_index=base + index,
                    never_indexed=never,
                    huffman_value=value_huffman,
                )
            )
        else:
            raise QpackError(f"unsupported field-line representation: {first:#04x}")
    return section


@dataclass
class EncoderInstruction:
    kind: str
    name: Optional[str] = None
    value: Optional[str] = None
    table: Optional[str] = None
    index: Optional[int] = None
    capacity: Optional[int] = None
    huffman_name: bool = False
    huffman_value: bool = False

    def to_dict(self) -> Dict[str, Any]:
        result = {"kind": self.kind}
        for key in ("name", "value", "table", "index", "capacity"):
            value = getattr(self, key)
            if value is not None:
                result[key] = value
        return result


def decode_encoder_instructions(raw: bytes) -> List[EncoderInstruction]:
    """Parse an encoder-stream byte sequence.

    Dynamic name references and duplicates are resolved by the engine at the
    point where the instruction is applied, because their target depends on
    the encoder table state at that instant.
    """

    instructions: List[EncoderInstruction] = []
    pos = 0
    while pos < len(raw):
        first = raw[pos]
        if first & 0x80:
            table = "static" if first & 0x40 else "dynamic"
            index, pos = decode_integer(raw, pos, 6)
            value, pos, value_huffman = decode_string(raw, pos, 7)
            name = None
            if table == "static":
                if index >= len(STATIC_TABLE):
                    raise QpackError("static table index out of range")
                name = STATIC_TABLE[index][0]
            instructions.append(
                EncoderInstruction(
                    "insert_name_ref",
                    name=name,
                    value=value,
                    table=table,
                    index=index,
                    huffman_value=value_huffman,
                )
            )
        elif first & 0xC0 == 0x40:
            name, pos, name_huffman = decode_string(raw, pos, 5)
            value, pos, value_huffman = decode_string(raw, pos, 7)
            instructions.append(
                EncoderInstruction(
                    "insert_literal",
                    name=name,
                    value=value,
                    huffman_name=name_huffman,
                    huffman_value=value_huffman,
                )
            )
        elif first & 0xE0 == 0x20:
            capacity, pos = decode_integer(raw, pos, 5)
            instructions.append(
                EncoderInstruction("set_capacity", capacity=capacity)
            )
        elif first & 0xE0 == 0x00:
            index, pos = decode_integer(raw, pos, 5)
            instructions.append(
                EncoderInstruction("duplicate", index=index)
            )
        else:
            raise QpackError(
                f"unsupported encoder instruction: {first:#04x}"
            )
    return instructions


def encode_static_index(index: int) -> bytes:
    return encode_integer(index, 6, 0xC0)


def encode_post_base_index(index: int) -> bytes:
    return encode_integer(index, 4, 0x10)


def encode_literal(name: str, value: str) -> bytes:
    return (
        encode_string(name, 3, 0x20)
        + encode_string(value, 7, 0x00)
    )


def encode_prefix(
    required_insert_count_value: int, base: int, max_entries: int = 64
) -> bytes:
    if required_insert_count_value == 0:
        first = encode_integer(0, 8, 0)
    else:
        if max_entries <= 0:
            raise ValueError("max_entries must be positive for a dynamic block")
        full_range = 2 * max_entries
        encoded = (required_insert_count_value % full_range) + 1
        first = encode_integer(encoded, 8, 0)
    if base >= required_insert_count_value:
        second = encode_integer(base - required_insert_count_value, 7, 0)
    else:
        second = encode_integer(
            required_insert_count_value - base - 1, 7, 0x80
        )
    return first + second
