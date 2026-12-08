#!/usr/bin/env python3
"""Deterministic corpus and truth generator for the Puppet Archive kernel.

The wire format implemented here is the same PUPARC v1 format documented in
docs/FORMAT.md and decoded by src/puppet_archive.cpp.  The generator is
intentionally dependency-free and uses a fixed seed.
"""

from __future__ import annotations

import argparse
import json
import random
import struct
import zlib
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

SEED = 20261209
ARCHIVE_MAGIC = b"PUPARC01"
END_MAGIC = b"PUPEND01"
MEMBER_MAGIC = b"PUPMEM01"
BLOCK_MAGIC = b"PBLK"

ARCHIVE_HEADER_SIZE = 32
END_MARKER_SIZE = 40
MEMBER_HEADER_SIZE = 64
BLOCK_HEADER_SIZE = 48

OP_LITERAL = 0x10
OP_REF = 0x20
OP_UPDATE = 0x30
REC_RAW = 0x01
REC_ENTRY_REF = 0x02

SHANGHAI_TZ = timezone(timedelta(hours=8))
BASE_TIME_MS = int(datetime(2026, 12, 9, 0, 0, 0, tzinfo=SHANGHAI_TZ).timestamp() * 1000)


def uvarint(value: int) -> bytes:
    if value < 0:
        raise ValueError("unsigned varint cannot be negative")
    out = bytearray()
    while value >= 0x80:
        out.append((value & 0x7F) | 0x80)
        value >>= 7
    out.append(value)
    return bytes(out)


def zigzag(value: int) -> bytes:
    if value >= 0:
        encoded = value << 1
    else:
        encoded = ((-value) << 1) - 1
    return uvarint(encoded)


def crc32(data: bytes) -> int:
    return zlib.crc32(data) & 0xFFFFFFFF


def tlv(tag: int, value: bytes) -> bytes:
    return struct.pack("<H", tag) + uvarint(len(value)) + value


def recipe_raw(data: bytes) -> bytes:
    return bytes([REC_RAW]) + uvarint(len(data)) + data


def recipe_ref(target_entry: int, offset: int, length: int) -> bytes:
    return bytes([REC_ENTRY_REF]) + uvarint(target_entry) + uvarint(offset) + uvarint(length)


class PayloadBuilder:
    def __init__(self) -> None:
        self.buf = bytearray()
        self.updates: list[dict[str, Any]] = []
        self.refs: list[dict[str, Any]] = []

    def literal(self, data: bytes) -> None:
        self.buf.append(OP_LITERAL)
        self.buf += uvarint(len(data))
        self.buf += data

    def ref(self, length: int, offset: int) -> None:
        payload_offset = len(self.buf)
        self.buf.append(OP_REF)
        self.buf += uvarint(length)
        self.buf += uvarint(offset)
        self.refs.append({
            "payload_offset": payload_offset,
            "length": length,
            "dictionary_offset": offset,
        })

    def add_update(self, order: int, entry_id: int, arena_offset: int,
                   entry_length: int, recipe: bytes) -> dict[str, Any]:
        record_offset = len(self.buf)
        self.buf.append(OP_UPDATE)
        self.buf += uvarint(order)
        self.buf += uvarint(entry_id)
        self.buf += uvarint(arena_offset)
        self.buf += uvarint(entry_length)
        self.buf += uvarint(len(recipe))
        self.buf += recipe
        event = {
            "record_offset": record_offset,
            "order": order,
            "entry_id": entry_id,
            "arena_offset": arena_offset,
            "length": entry_length,
        }
        self.updates.append(event)
        return event

    def bytes(self) -> bytes:
        return bytes(self.buf)


def block_frame(block_index: int, encoding: int, payload: bytes,
                decoded_length: int | None = None, flags: int = 0) -> bytes:
    header = bytearray(BLOCK_HEADER_SIZE)
    header[0:4] = BLOCK_MAGIC
    struct.pack_into("<H", header, 4, 1)
    struct.pack_into("<H", header, 6, BLOCK_HEADER_SIZE)
    struct.pack_into("<I", header, 8, block_index & 0xFFFFFFFF)
    struct.pack_into("<I", header, 12, encoding)
    struct.pack_into("<I", header, 16, flags & 0xFFFFFFFF)
    struct.pack_into("<I", header, 20, 0)
    struct.pack_into("<Q", header, 24, len(payload))
    struct.pack_into("<Q", header, 32, len(payload) if decoded_length is None else decoded_length)
    struct.pack_into("<I", header, 40, crc32(payload))
    struct.pack_into("<I", header, 44, crc32(bytes(header[:44])))
    return bytes(header) + payload


def patch_block_index(frame: bytes, block_index: int) -> bytes:
    data = bytearray(frame)
    struct.pack_into("<I", data, 8, block_index & 0xFFFFFFFF)
    struct.pack_into("<I", data, 44, crc32(bytes(data[:44])))
    return bytes(data)


def member_frame(ordinal: int, member_id: str, program_time_ms: int, tool_version: int,
                flags: int, body: bytes, declared_size: int, block_count: int) -> bytes:
    identifier = member_id.encode("utf-8")
    header = bytearray(MEMBER_HEADER_SIZE)
    header[0:8] = MEMBER_MAGIC
    struct.pack_into("<H", header, 8, 1)
    struct.pack_into("<H", header, 10, MEMBER_HEADER_SIZE)
    struct.pack_into("<I", header, 12, ordinal & 0xFFFFFFFF)
    struct.pack_into("<q", header, 16, program_time_ms)
    struct.pack_into("<I", header, 24, tool_version & 0xFFFFFFFF)
    struct.pack_into("<I", header, 28, flags & 0xFFFFFFFF)
    struct.pack_into("<Q", header, 32, len(body))
    struct.pack_into("<Q", header, 40, declared_size)
    struct.pack_into("<I", header, 48, block_count & 0xFFFFFFFF)
    struct.pack_into("<I", header, 52, len(identifier))
    struct.pack_into("<I", header, 56, crc32(bytes(header[:56])))
    struct.pack_into("<I", header, 60, 0)
    return bytes(header) + identifier + body


def archive_bytes(member_frames: list[bytes], seed: int = SEED) -> bytes:
    header = bytearray(ARCHIVE_HEADER_SIZE)
    header[0:8] = ARCHIVE_MAGIC
    struct.pack_into("<H", header, 8, 1)
    struct.pack_into("<H", header, 10, ARCHIVE_HEADER_SIZE)
    struct.pack_into("<I", header, 12, seed & 0xFFFFFFFF)
    struct.pack_into("<Q", header, 16, BASE_TIME_MS)
    struct.pack_into("<I", header, 24, len(member_frames))
    struct.pack_into("<I", header, 28, 0)
    prefix = bytes(header) + b"".join(member_frames)

    marker = bytearray(END_MARKER_SIZE)
    marker[0:8] = END_MAGIC
    struct.pack_into("<H", marker, 8, 1)
    struct.pack_into("<H", marker, 10, END_MARKER_SIZE)
    struct.pack_into("<I", marker, 12, len(member_frames))
    struct.pack_into("<I", marker, 16, 0)
    struct.pack_into("<I", marker, 20, crc32(prefix))
    struct.pack_into("<Q", marker, 24, len(prefix))
    struct.pack_into("<I", marker, 32, crc32(bytes(marker[:32])))
    struct.pack_into("<I", marker, 36, 0)
    return prefix + bytes(marker)


def write_archive(path: Path, member_frames: list[bytes], seed: int = SEED) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(archive_bytes(member_frames, seed))


def write_jsonl(path: Path, rows: list[dict[str, Any]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as out:
        for row in rows:
            out.write(json.dumps(row, ensure_ascii=False, sort_keys=True, separators=(",", ":")))
            out.write("\n")


class ArchiveBuilder:
    def __init__(self, seed: int = SEED) -> None:
        self.seed = seed
        self.frames: list[bytes] = []
        self.truth: list[dict[str, Any]] = []
        self.cursor = ARCHIVE_HEADER_SIZE

    def add(self, frame: bytes, truth: dict[str, Any]) -> None:
        truth["member_archive_offset"] = self.cursor
        truth["member_size"] = len(frame)
        self.frames.append(frame)
        self.truth.append(truth)
        self.cursor += len(frame)

    def write(self, archive_path: Path, truth_path: Path | None = None) -> None:
        write_archive(archive_path, self.frames, self.seed)
        if truth_path is not None:
            write_jsonl(truth_path, self.truth)


def skeleton_truth(ordinal: int, member_id: str, program_time_ms: int,
                    tool_version: int, kind: str, verdict: str) -> dict[str, Any]:
    return {
        "ordinal": ordinal,
        "member_id": member_id,
        "program_time_ms": program_time_ms,
        "tool_version": tool_version,
        "kind": kind,
        "expected_verdict": verdict,
        "expected_error": None,
        "blocks": [],
        "cycles": [],
        "overlaps": [],
        "expected": None,
    }


def make_program(ordinal: int, calibration_length: int, seed: int = SEED) -> dict[str, Any]:
    rng = random.Random((seed * 1_000_003 + ordinal * 1009 + 17) & 0xFFFFFFFF)
    cues = ["提线开场", "木偶登场", "关节校准", "终场谢幕", "暗场换景"]
    cue = rng.choice(cues)
    lengths = [rng.randint(1200, 8800) for _ in range(rng.randint(4, 10))]
    names = [
        "shoulder_left", "shoulder_right", "elbow_left", "elbow_right",
        "wrist_left", "wrist_right", "hip_left", "hip_right",
        "knee_left", "knee_right", "ankle_left", "ankle_right",
    ]
    joint_count = rng.randint(3, 8)
    joints = [
        {
            "name": name,
            "angle_deci_deg": rng.randint(-1800, 1800),
            "tension_percent": rng.randint(12, 100),
            "phase_deci_deg": rng.randint(-900, 900),
        }
        for name in rng.sample(names, joint_count)
    ]
    offsets = [rng.randint(-5000, 120000) for _ in range(rng.randint(3, 9))]
    calibration = rng.randbytes(calibration_length)
    return {
        "member_id": f"PM-{seed % 100000:05d}-{ordinal:05d}",
        "program_time_ms": BASE_TIME_MS + ordinal * 60_000 + rng.randrange(0, 30_000),
        "cue_name": cue,
        "string_lengths_mm": lengths,
        "joints": joints,
        "cue_offsets_ms": offsets,
        "calibration": calibration,
    }


def encode_cue(program: dict[str, Any]) -> bytes:
    return tlv(1, program["cue_name"].encode("utf-8"))


def encode_lengths(program: dict[str, Any]) -> bytes:
    payload = uvarint(len(program["string_lengths_mm"]))
    payload += b"".join(uvarint(value) for value in program["string_lengths_mm"])
    return tlv(2, payload)


def encode_joints(program: dict[str, Any]) -> bytes:
    payload = uvarint(len(program["joints"]))
    for joint in program["joints"]:
        name = joint["name"].encode("utf-8")
        payload += uvarint(len(name)) + name
        payload += zigzag(int(joint["angle_deci_deg"]))
        payload += uvarint(int(joint["tension_percent"]))
        payload += zigzag(int(joint["phase_deci_deg"]))
    return tlv(3, payload)


def encode_offsets(program: dict[str, Any]) -> bytes:
    payload = uvarint(len(program["cue_offsets_ms"]))
    payload += b"".join(zigzag(int(value)) for value in program["cue_offsets_ms"])
    return tlv(5, payload)


def expected_semantics(program: dict[str, Any], include_hex: bool = True) -> dict[str, Any]:
    calibration = program["calibration"]
    result = {
        "cue_name": program["cue_name"],
        "string_lengths_mm": program["string_lengths_mm"],
        "joints": program["joints"],
        "cue_offsets_ms": program["cue_offsets_ms"],
        "calibration_length": len(calibration),
        "calibration_crc32": crc32(calibration),
    }
    if include_hex:
        result["calibration_hex"] = calibration.hex()
    return result


def select_reference_spans(blob: bytes) -> list[tuple[int, int]]:
    spans: list[tuple[int, int]] = []
    if len(blob) >= 64:
        spans.append((0, min(24, len(blob) // 8)))
        middle = len(blob) // 2
        spans.append((middle, middle + min(32, len(blob) - middle)))
    if len(blob) >= 512:
        for fraction in (1 // 4, 3 // 4):
            start = int(len(blob) * fraction)
            end = min(len(blob), start + 48)
            if end > start:
                spans.append((start, end))
    spans.sort()
    merged: list[tuple[int, int]] = []
    for start, end in spans:
        if merged and start < merged[-1][1]:
            merged[-1] = (merged[-1][0], max(merged[-1][1], end))
        else:
            merged.append((start, end))
    return merged


def encode_blob_with_dictionary(blob: bytes, state_cursor: int, id_base: int,
                                sequence: int
                                ) -> tuple[bytes, list[dict[str, Any]], list[dict[str, Any]], int, int]:
    builder = PayloadBuilder()
    cursor = state_cursor
    seq = sequence
    position = 0
    for start, end in select_reference_spans(blob):
        if start > position:
            builder.literal(blob[position:start])
        segment = blob[start:end]
        seq += 1
        entry_id = id_base + seq
        event = builder.add_update(seq, entry_id, cursor, len(segment), recipe_raw(segment))
        builder.ref(len(segment), cursor)
        cursor += len(segment)
        event["block_index"] = 0
        position = end
    if position < len(blob):
        builder.literal(blob[position:])
    return builder.bytes(), list(builder.updates), list(builder.refs), cursor, seq


def build_normal_member(ordinal: int, program: dict[str, Any], kind: str = "normal",
                       include_hex_truth: bool = True) -> tuple[bytes, dict[str, Any]]:
    member_id = program["member_id"]
    tool_version = 1 if ordinal % 3 else 2
    block_blobs = [
        encode_cue(program) + encode_lengths(program) + encode_offsets(program),
        encode_joints(program),
        tlv(4, program["calibration"]),
    ]
    identifier_length = len(member_id.encode("utf-8"))
    base_offset = MEMBER_HEADER_SIZE + identifier_length
    frames: list[bytes] = []
    block_rows: list[dict[str, Any]] = []
    all_updates: list[dict[str, Any]] = []
    cursor = 0
    sequence = 0
    id_base = 200_000 + ordinal * 10_000

    for block_index, blob in enumerate(block_blobs):
        payload, updates, references, cursor, sequence = encode_blob_with_dictionary(
            blob, cursor, id_base, sequence)
        frame = block_frame(block_index, 1, payload, len(blob))
        offset = base_offset + sum(len(previous) for previous in frames)
        frames.append(frame)
        for update in updates:
            update["block_index"] = block_index
            update["block_offset"] = offset
        all_updates.extend(updates)
        block_rows.append({
            "block_index": block_index,
            "offset": offset,
            "encoding": 1,
            "payload_length": len(payload),
            "declared_decoded_length": len(blob),
            "actual_decoded_length": len(blob),
            "dictionary_updates": updates,
            "references": references,
        })

    body = b"".join(frames)
    flags = 1 if tool_version == 2 else 0
    frame = member_frame(ordinal, member_id, program["program_time_ms"], tool_version,
                         flags, body, sum(len(blob) for blob in block_blobs), len(frames))
    truth = skeleton_truth(ordinal, member_id, program["program_time_ms"], tool_version,
                           kind, "ok")
    truth["blocks"] = block_rows
    truth["dictionary_updates"] = all_updates
    truth["expected"] = expected_semantics(program, include_hex_truth)
    return frame, truth


def build_overlap_member(ordinal: int) -> tuple[bytes, dict[str, Any]]:
    member_id = f"PM-CASE-OVERLAP-{ordinal:04d}"
    program_time = BASE_TIME_MS + ordinal * 1000
    dictionary = bytes(65 + (i % 26) for i in range(48))
    overlap = dictionary[24:48]
    cue = dictionary.decode("ascii")
    lengths = [1234, 2345, 3456]
    joints = [{
        "name": "overlap_joint",
        "angle_deci_deg": -123,
        "tension_percent": 77,
        "phase_deci_deg": 456,
    }]
    offsets = [10, -20, 30]

    cue_record = tlv(1, cue.encode("ascii"))
    length_record = tlv(2, uvarint(len(lengths)) + b"".join(uvarint(v) for v in lengths))
    joint_payload = uvarint(1)
    joint_name = b"overlap_joint"
    joint_payload += uvarint(len(joint_name)) + joint_name
    joint_payload += zigzag(-123) + uvarint(77) + zigzag(456)
    joint_record = tlv(3, joint_payload)
    calibration_header = struct.pack("<H", 4) + uvarint(len(overlap))
    calibration_record = tlv(4, overlap)
    offset_payload = uvarint(len(offsets)) + b"".join(zigzag(v) for v in offsets)
    offset_record = tlv(5, offset_payload)
    final_blob = cue_record + length_record + joint_record + calibration_record + offset_record

    builder = PayloadBuilder()
    id_a = 8_000_000 + ordinal * 100 + 1
    id_b = id_a + 1
    builder.add_update(1, id_a, 0, len(dictionary), recipe_raw(dictionary))
    tail = b"B-TAIL-" + b"X" * 17
    recipe_b = recipe_raw(dictionary[24:48]) + recipe_raw(tail)
    builder.add_update(2, id_b, 24, 48, recipe_b)

    builder.literal(cue_record[:3])
    builder.ref(len(dictionary), 0)
    builder.literal(length_record)
    builder.literal(joint_record)
    builder.literal(calibration_header)
    builder.ref(len(overlap), 24)
    builder.literal(offset_record)

    payload = builder.bytes()
    block = block_frame(0, 1, payload, len(final_blob))
    base_offset = MEMBER_HEADER_SIZE + len(member_id.encode())
    block_offset = base_offset
    body = block
    frame = member_frame(ordinal, member_id, program_time, 1, 0, body, len(final_blob), 1)

    overlap_truth = {
        "block_index": 0,
        "block_offset": block_offset,
        "record_offset": builder.updates[1]["record_offset"],
        "update_order_a": 1,
        "entry_id_a": id_a,
        "offset_a": 0,
        "length_a": 48,
        "update_order_b": 2,
        "entry_id_b": id_b,
        "offset_b": 24,
        "length_b": 48,
        "overlap_offset": 24,
        "overlap_length": 24,
        "kind": "dictionary_table_interval",
    }
    truth = skeleton_truth(ordinal, member_id, program_time, 1, "overlap_safe", "ok_overlap")
    truth["overlaps"] = [overlap_truth]
    truth["blocks"] = [{
        "block_index": 0,
        "offset": block_offset,
        "encoding": 1,
        "payload_length": len(payload),
        "declared_decoded_length": len(final_blob),
        "actual_decoded_length": len(final_blob),
        "dictionary_updates": builder.updates,
        "references": builder.refs,
    }]
    truth["expected"] = {
        "cue_name": cue,
        "string_lengths_mm": lengths,
        "joints": joints,
        "cue_offsets_ms": offsets,
        "calibration_length": len(overlap),
        "calibration_crc32": crc32(overlap),
        "calibration_hex": overlap.hex(),
    }
    return frame, truth


def chain_text(base_id: int, chain_length: int, start_order: int) -> str:
    parts = []
    for i in range(chain_length + 1):
        node_index = i % chain_length
        parts.append(f"{base_id + node_index}#ord{start_order + node_index}")
    return " -> ".join(parts)


def build_cycle_member(ordinal: int, chain_length: int = 2,
                        start_order: int = 1) -> tuple[bytes, dict[str, Any]]:
    member_id = f"PM-CASE-CYCLE-{ordinal:04d}"
    program_time = BASE_TIME_MS + ordinal * 1000
    base_id = 9_000_000 + ordinal * 1000
    builder = PayloadBuilder()
    events: list[dict[str, Any]] = []
    for i in range(chain_length):
        entry_id = base_id + i
        order = start_order + i
        arena_offset = i * 64
        target = base_id + ((i + 1) % chain_length)
        event = builder.add_update(order, entry_id, arena_offset, 8,
                                     recipe_ref(target, 0, 8))
        events.append(event)
    builder.ref(8, 0)
    payload = builder.bytes()
    block = block_frame(0, 1, payload, 64)
    block_offset = MEMBER_HEADER_SIZE + len(member_id.encode())
    frame = member_frame(ordinal, member_id, program_time, 1, 0, block, 64, 1)

    chain = []
    for i, event in enumerate(events):
        target = base_id + ((i + 1) % chain_length)
        chain.append({
            "update_order": start_order + i,
            "entry_id": base_id + i,
            "block_index": 0,
            "block_offset": block_offset,
            "record_offset": event["record_offset"],
            "ref_entry_id": target,
            "closing": False,
        })
    closing = dict(chain[0])
    closing["closing"] = True
    chain.append(closing)
    cycle = {
        "block_index": 0,
        "block_offset": block_offset,
        "update_order": start_order,
        "entry_id": base_id,
        "chain": chain,
        "chain_text": chain_text(base_id, chain_length, start_order),
    }
    truth = skeleton_truth(ordinal, member_id, program_time, 1, "cycle", "rejected_cycle")
    truth["cycles"] = [cycle]
    truth["expected_error"] = {
        "code": "E_DICTIONARY_CYCLE",
        "location": {"block_index": 0, "block_offset": block_offset},
    }
    truth["blocks"] = [{
        "block_index": 0,
        "offset": block_offset,
        "encoding": 1,
        "payload_length": len(payload),
        "declared_decoded_length": 64,
        "dictionary_updates": events,
    }]
    return frame, truth


def build_budget_member(ordinal: int, declared_size: int = 2048) -> tuple[bytes, dict[str, Any]]:
    member_id = f"PM-CASE-BUDGET-{ordinal:04d}"
    program_time = BASE_TIME_MS + ordinal * 1000
    builder = PayloadBuilder()
    seed = bytes([0x5A]) * 64
    entry_id = 9_500_000 + ordinal * 100
    builder.add_update(1, entry_id, 0, 64, recipe_raw(seed))
    for _ in range(200):
        builder.ref(64, 0)
    payload = builder.bytes()
    block = block_frame(0, 2, payload, 12_800)
    block_offset = MEMBER_HEADER_SIZE + len(member_id.encode())
    frame = member_frame(ordinal, member_id, program_time, 1, 0, block, declared_size, 1)

    limit = (declared_size * 105) // 100
    used = 0
    attempted = limit
    for _ in range(200):
        if used + 64 > limit:
            attempted = used + 64
            break
        used += 64

    truth = skeleton_truth(ordinal, member_id, program_time, 1, "budget_exceeded",
                           "rejected_budget")
    truth["expected_error"] = {
        "code": "E_EXPANSION_BUDGET",
        "location": {"block_index": 0, "block_offset": block_offset,
                     "expected": limit, "actual": attempted},
    }
    truth["budget"] = {"declared_size": declared_size, "limit": limit,
                       "attempted_bytes": attempted}
    truth["blocks"] = [{
        "block_index": 0,
        "offset": block_offset,
        "encoding": 2,
        "payload_length": len(payload),
        "declared_decoded_length": 12_800,
    }]
    return frame, truth


def build_deep_member(ordinal: int, depth: int = 16,
                      seed_length: int = 262_144) -> tuple[bytes, dict[str, Any]]:
    member_id = f"PM-CASE-DEEP-{ordinal:04d}"
    program_time = BASE_TIME_MS + ordinal * 1000
    seed = (bytes(range(256)) * ((seed_length // 256) + 1))[:seed_length]
    cue = "deep-nested-puppet"
    cue_record = tlv(1, cue.encode("ascii"))
    length_record = tlv(2, uvarint(3) + uvarint(1000) + uvarint(2000) + uvarint(3000))
    joint_payload = uvarint(1)
    joint_name = b"deep_joint"
    joint_payload += uvarint(len(joint_name)) + joint_name
    joint_payload += zigzag(42) + uvarint(88) + zigzag(-7)
    joint_record = tlv(3, joint_payload)
    calibration_header = struct.pack("<H", 4) + uvarint(seed_length)
    offset_record = tlv(5, uvarint(3) + zigzag(1) + zigzag(-2) + zigzag(3))
    final_blob = cue_record + length_record + joint_record + calibration_header + seed + offset_record

    leaf_builder = PayloadBuilder()
    leaf_builder.literal(cue_record)
    leaf_builder.literal(length_record)
    leaf_builder.literal(joint_record)
    leaf_builder.literal(calibration_header)
    leaf_builder.ref(seed_length, 0)
    leaf_builder.literal(offset_record)
    leaf_payload = leaf_builder.bytes()
    leaf_frame = block_frame(0, 1, leaf_payload, len(final_blob))

    inner = leaf_frame
    for _ in range(depth):
        wrapper = PayloadBuilder()
        wrapper.literal(inner)
        inner = block_frame(0, 2, wrapper.bytes(), len(inner))
    nested_top = patch_block_index(inner, 1)
    nested_payload_length = struct.unpack_from("<Q", nested_top, 24)[0]
    nested_decoded_length = struct.unpack_from("<Q", nested_top, 32)[0]

    dict_builder = PayloadBuilder()
    dict_entry_id = 9_700_000 + ordinal * 100
    dict_event = dict_builder.add_update(1, dict_entry_id, 0, seed_length, recipe_raw(seed))
    dict_payload = dict_builder.bytes()
    dict_frame = block_frame(0, 1, dict_payload, 0)

    base_offset = MEMBER_HEADER_SIZE + len(member_id.encode())
    dict_offset = base_offset
    nested_offset = base_offset + len(dict_frame)
    frame = member_frame(ordinal, member_id, program_time, 2, 1,
                         dict_frame + nested_top, len(final_blob), 2)
    truth = skeleton_truth(ordinal, member_id, program_time, 2, "deep_nested_safe", "ok")
    truth["nested_depth"] = depth
    truth["budget_limit"] = (len(final_blob) * 105) // 100
    truth["blocks"] = [
        {"block_index": 0, "offset": dict_offset, "encoding": 1,
         "payload_length": len(dict_payload), "declared_decoded_length": 0,
         "actual_decoded_length": 0, "dictionary_updates": [dict_event]},
        {"block_index": 1, "offset": nested_offset, "encoding": 2,
         "payload_length": nested_payload_length,
         "declared_decoded_length": nested_decoded_length},
    ]
    truth["expected"] = {
        "cue_name": cue,
        "string_lengths_mm": [1000, 2000, 3000],
        "joints": [{
            "name": "deep_joint",
            "angle_deci_deg": 42,
            "tension_percent": 88,
            "phase_deci_deg": -7,
        }],
        "cue_offsets_ms": [1, -2, 3],
        "calibration_length": seed_length,
        "calibration_crc32": crc32(seed),
        "calibration_hex": seed.hex(),
    }
    return frame, truth


def append_block_to_member(frame: bytes, new_block: bytes, new_block_index: int) -> bytes:
    identifier_length = struct.unpack_from("<I", frame, 52)[0]
    body_length = struct.unpack_from("<Q", frame, 32)[0]
    block_count = struct.unpack_from("<I", frame, 48)[0]
    member_id = frame[MEMBER_HEADER_SIZE:MEMBER_HEADER_SIZE + identifier_length].decode("utf-8")
    program_time = struct.unpack_from("<q", frame, 16)[0]
    tool_version = struct.unpack_from("<I", frame, 24)[0]
    flags = struct.unpack_from("<I", frame, 28)[0]
    declared_size = struct.unpack_from("<Q", frame, 40)[0]
    old_body_start = MEMBER_HEADER_SIZE + identifier_length
    old_body = frame[old_body_start:old_body_start + body_length]
    return member_frame(
        new_block_index if False else block_count,  # ordinal is patched by caller? no
        member_id, program_time, tool_version, flags, old_body + new_block,
        declared_size, block_count + 1)


def patch_member_ordinal(frame: bytes, ordinal: int) -> bytes:
    data = bytearray(frame)
    struct.pack_into("<I", data, 12, ordinal & 0xFFFFFFFF)
    struct.pack_into("<I", data, 56, crc32(bytes(data[:56])))
    return bytes(data)


def mutate_crc(frame: bytes, block_offset: int, payload_offset: int = 8) -> bytes:
    data = bytearray(frame)
    position = block_offset + BLOCK_HEADER_SIZE + payload_offset
    data[position] ^= 0xFF
    return bytes(data)


def mutate_bad_member_magic(frame: bytes) -> bytes:
    data = bytearray(frame)
    data[0] ^= 0xFF
    return bytes(data)


def mutate_length(frame: bytes, block_offset: int, original_payload_length: int) -> bytes:
    data = bytearray(frame)
    struct.pack_into("<Q", data, block_offset + 24, original_payload_length + 4096)
    return bytes(data)


def build_varint_truncated_member(ordinal: int) -> tuple[bytes, dict[str, Any]]:
    member_id = f"PM-CASE-VARINT-{ordinal:04d}"
    payload = b"\x10\x80"
    block = block_frame(0, 1, payload, 0)
    block_offset = MEMBER_HEADER_SIZE + len(member_id.encode())
    frame = member_frame(ordinal, member_id, BASE_TIME_MS + ordinal, 1, 0, block, 0, 1)
    truth = skeleton_truth(ordinal, member_id, BASE_TIME_MS + ordinal, 1,
                           "varint_truncated", "rejected")
    truth["expected_error"] = {
        "code": "E_VARINT_TRUNCATED",
        "location": {"block_index": 0, "block_offset": block_offset,
                     "payload_offset": len(payload)},
    }
    truth["blocks"] = [{
        "block_index": 0, "offset": block_offset, "encoding": 1,
        "payload_length": len(payload), "declared_decoded_length": 0,
    }]
    return frame, truth


def build_field_truncated_member(ordinal: int) -> tuple[bytes, dict[str, Any]]:
    member_id = f"PM-CASE-FIELDTRUNC-{ordinal:04d}"
    bad_field = struct.pack("<H", 1) + uvarint(10) + b"abc"
    block = block_frame(0, 0, bad_field, len(bad_field))
    block_offset = MEMBER_HEADER_SIZE + len(member_id.encode())
    frame = member_frame(ordinal, member_id, BASE_TIME_MS + ordinal, 1, 0, block,
                         len(bad_field), 1)
    truth = skeleton_truth(ordinal, member_id, BASE_TIME_MS + ordinal, 1,
                           "field_truncated", "rejected")
    truth["expected_error"] = {
        "code": "E_FIELD_TRUNCATED",
        "location": {"block_index": 0, "block_offset": block_offset},
    }
    truth["blocks"] = [{
        "block_index": 0, "offset": block_offset, "encoding": 0,
        "payload_length": len(bad_field), "declared_decoded_length": len(bad_field),
    }]
    return frame, truth


def build_mutation_case(kind: str, ordinal: int, large: bool = False
                       ) -> tuple[bytes, dict[str, Any]]:
    calibration_length = 220_000 + (ordinal * 67 % 100_000) if large else 512
    program = make_program(ordinal, calibration_length)
    frame, truth = build_normal_member(ordinal, program, kind=kind)
    truth["case"] = kind
    first_offset = truth["blocks"][0]["offset"]
    last_block = truth["blocks"][-1]
    last_offset = last_block["offset"]

    if kind == "crc_failure":
        frame = mutate_crc(frame, first_offset, payload_offset=12)
        truth["expected_verdict"] = "rejected"
        truth["expected_error"] = {
            "code": "E_CHECKSUM_MISMATCH",
            "location": {"block_index": 0, "block_offset": first_offset,
                         "phase": "block_payload_crc"},
        }
    elif kind == "bad_member_magic":
        frame = mutate_bad_member_magic(frame)
        truth["expected_verdict"] = "rejected"
        truth["expected_error"] = {
            "code": "E_BAD_MEMBER_MAGIC",
            "location": {"member_offset": 0},
        }
    elif kind == "length_mismatch":
        frame = mutate_length(frame, last_offset, last_block["payload_length"])
        truth["expected_verdict"] = "rejected"
        truth["expected_error"] = {
            "code": "E_LENGTH_MISMATCH",
            "location": {"block_index": last_block["block_index"],
                         "block_offset": last_offset, "payload_offset": 24},
        }
    elif kind == "varint_truncated":
        bad_payload = b"\x10\x80"
        bad_block = block_frame(len(truth["blocks"]), 1, bad_payload, 0)
        id_length = len(program["member_id"].encode())
        old_body_length = sum(block["payload_length"] + BLOCK_HEADER_SIZE
                              for block in truth["blocks"])
        new_offset = MEMBER_HEADER_SIZE + id_length + old_body_length
        frame = append_block_to_member(frame, bad_block, len(truth["blocks"]))
        frame = patch_member_ordinal(frame, ordinal)
        truth["blocks"].append({
            "block_index": len(truth["blocks"]), "offset": new_offset, "encoding": 1,
            "payload_length": len(bad_payload), "declared_decoded_length": 0,
        })
        truth["expected_verdict"] = "rejected"
        truth["expected_error"] = {
            "code": "E_VARINT_TRUNCATED",
            "location": {"block_index": 3, "block_offset": new_offset,
                         "payload_offset": len(bad_payload)},
        }
    elif kind == "field_truncated":
        bad_field = struct.pack("<H", 1) + uvarint(10) + b"abc"
        bad_block = block_frame(len(truth["blocks"]), 0, bad_field, len(bad_field))
        id_length = len(program["member_id"].encode())
        old_body_length = sum(block["payload_length"] + BLOCK_HEADER_SIZE
                              for block in truth["blocks"])
        new_offset = MEMBER_HEADER_SIZE + id_length + old_body_length
        frame = append_block_to_member(frame, bad_block, len(truth["blocks"]))
        frame = patch_member_ordinal(frame, ordinal)
        truth["blocks"].append({
            "block_index": 3, "offset": new_offset, "encoding": 0,
            "payload_length": len(bad_field), "declared_decoded_length": len(bad_field),
        })
        truth["expected_verdict"] = "rejected"
        truth["expected_error"] = {
            "code": "E_FIELD_TRUNCATED",
            "location": {"block_index": 3, "block_offset": new_offset},
        }
    else:
        raise ValueError(kind)
    return frame, truth


def generate_curated(out_dir: Path) -> None:
    builder = ArchiveBuilder(SEED)
    p0 = make_program(0, 256)
    frame, truth = build_normal_member(0, p0, kind="normal")
    truth["case"] = "normal_all_fields"
    builder.add(frame, truth)

    frame, truth = build_overlap_member(1)
    truth["case"] = "overlap_safe"
    builder.add(frame, truth)

    frame, truth = build_mutation_case("crc_failure", 2)
    builder.add(frame, truth)

    p3 = make_program(3, 256)
    frame, truth = build_normal_member(3, p3, kind="normal")
    truth["case"] = "normal_after_crc"
    builder.add(frame, truth)

    frame, truth = build_cycle_member(4, chain_length=2, start_order=1)
    truth["case"] = "cycle_two"
    builder.add(frame, truth)

    p5 = make_program(5, 256)
    frame, truth = build_normal_member(5, p5, kind="normal")
    truth["case"] = "normal_after_cycle"
    builder.add(frame, truth)

    frame, truth = build_mutation_case("length_mismatch", 6)
    builder.add(frame, truth)

    p7 = make_program(7, 256)
    frame, truth = build_normal_member(7, p7, kind="normal")
    truth["case"] = "normal_after_length"
    builder.add(frame, truth)

    frame, truth = build_varint_truncated_member(8)
    truth["case"] = "varint_truncated"
    builder.add(frame, truth)

    frame, truth = build_field_truncated_member(9)
    truth["case"] = "field_truncated"
    builder.add(frame, truth)

    frame, truth = build_mutation_case("bad_member_magic", 10)
    builder.add(frame, truth)

    frame, truth = build_deep_member(11, depth=16, seed_length=262_144)
    truth["case"] = "deep_nested_safe"
    builder.add(frame, truth)

    frame, truth = build_budget_member(12, declared_size=2048)
    truth["case"] = "budget_exceeded"
    builder.add(frame, truth)

    frame, truth = build_cycle_member(13, chain_length=3, start_order=7)
    truth["case"] = "cycle_three"
    builder.add(frame, truth)

    builder.write(out_dir / "cases.paf", out_dir / "cases_truth.jsonl")

    demo_program = make_program(900, 128)
    demo_frame, demo_truth = build_normal_member(900, demo_program, include_hex_truth=True)
    demo_dir = Path(__file__).resolve().parents[1] / "testdata"
    write_archive(demo_dir / "demo.paf", [demo_frame])
    write_jsonl(demo_dir / "demo_truth.jsonl", [demo_truth])


def generate_mutation_files(out_dir: Path) -> None:
    mutation_dir = out_dir / "mutations"
    mutation_dir.mkdir(parents=True, exist_ok=True)
    cases: list[dict[str, Any]] = []

    member_kinds = [
        ("crc_failure", "mut_crc_failure.paf"),
        ("varint_truncated", "mut_varint_truncated.paf"),
        ("length_mismatch", "mut_length_mismatch.paf"),
        ("bad_member_magic", "mut_bad_member_magic.paf"),
        ("field_truncated", "mut_field_truncated.paf"),
    ]
    for index, (kind, filename) in enumerate(member_kinds, start=101):
        if kind == "varint_truncated":
            frame, truth = build_varint_truncated_member(index)
        elif kind == "field_truncated":
            frame, truth = build_field_truncated_member(index)
        else:
            frame, truth = build_mutation_case(kind, index)
        path = mutation_dir / filename
        write_archive(path, [frame])
        cases.append({
            "file": f"mutations/{filename}",
            "scope": "member",
            "ordinal": truth["ordinal"],
            "member_id": truth["member_id"],
            "expected_code": truth["expected_error"]["code"],
            "expected_verdict": truth["expected_verdict"],
            "location": truth["expected_error"]["location"],
        })

    normal_program = make_program(201, 256)
    normal_frame, _ = build_normal_member(201, normal_program)
    valid_archive = archive_bytes([normal_frame])

    bad_magic = bytearray(valid_archive)
    bad_magic[0:8] = b"BADMAGIC"
    bad_magic_path = mutation_dir / "mut_bad_archive_magic.paf"
    bad_magic_path.write_bytes(bytes(bad_magic))
    cases.append({
        "file": "mutations/mut_bad_archive_magic.paf",
        "scope": "archive",
        "expected_code": "E_BAD_ARCHIVE_MAGIC",
        "expected_verdict": "archive_rejected",
        "location": {"archive_offset": 0, "member_offset": 0, "phase": "archive_magic"},
    })

    missing_end = valid_archive[:-END_MARKER_SIZE]
    missing_end_path = mutation_dir / "mut_missing_end_marker.paf"
    missing_end_path.write_bytes(missing_end)
    cases.append({
        "file": "mutations/mut_missing_end_marker.paf",
        "scope": "archive",
        "expected_code": "E_END_MARKER_MISSING",
        "expected_verdict": "archive_error_after_members",
        "location": {"archive_offset": len(missing_end), "member_offset": len(missing_end),
                     "phase": "end_marker"},
    })

    manifest = {"seed": SEED, "cases": cases}
    (out_dir / "mutation_truth.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8")


def calibration_length_for_ordinal(ordinal: int) -> int:
    return 220_000 + (ordinal * 67 % 100_000)


def generate_large_corpus(out_dir: Path) -> dict[str, Any]:
    mixed = ArchiveBuilder(SEED)
    normal_control = ArchiveBuilder(SEED)

    categories: list[str] = ["normal"] * 814
    categories += ["overlap_safe"] * 20
    categories += ["deep_nested_safe"] * 16
    categories += ["cycle"] * 30
    categories += ["budget_exceeded"] * 24
    categories += ["crc_failure"] * 20
    categories += ["varint_truncated"] * 20
    categories += ["length_mismatch"] * 20
    categories += ["bad_member_magic"] * 16
    categories += ["field_truncated"] * 20
    rng = random.Random(SEED ^ 0x51A7E)
    rng.shuffle(categories)
    assert len(categories) == 1000
    malformed_count = sum(1 for category in categories
                          if category in {"cycle", "budget_exceeded", "crc_failure",
                                          "varint_truncated", "length_mismatch",
                                          "bad_member_magic", "field_truncated"})

    for ordinal, category in enumerate(categories):
        if category == "normal":
            program = make_program(ordinal, calibration_length_for_ordinal(ordinal))
            frame, truth = build_normal_member(ordinal, program, kind="normal")
            mixed.add(frame, truth)
        elif category == "overlap_safe":
            frame, truth = build_overlap_member(ordinal)
            mixed.add(frame, truth)
        elif category == "deep_nested_safe":
            frame, truth = build_deep_member(ordinal, depth=16, seed_length=524_288)
            mixed.add(frame, truth)
        elif category == "cycle":
            chain_length = 2 + (ordinal % 3)
            start_order = 1 + (ordinal % 5)
            frame, truth = build_cycle_member(ordinal, chain_length, start_order)
            mixed.add(frame, truth)
        elif category == "budget_exceeded":
            declared = (1024, 2048, 4096)[ordinal % 3]
            frame, truth = build_budget_member(ordinal, declared)
            mixed.add(frame, truth)
        else:
            frame, truth = build_mutation_case(category, ordinal, large=True)
            mixed.add(frame, truth)

    for ordinal in range(1000):
        program = make_program(ordinal, calibration_length_for_ordinal(ordinal))
        frame, truth = build_normal_member(ordinal, program, kind="normal_control",
                                           include_hex_truth=False)
        normal_control.add(frame, truth)

    mixed_path = out_dir / "mixed_200mb.paf"
    mixed_truth_path = out_dir / "mixed_truth.jsonl"
    normal_path = out_dir / "normal_200mb.paf"
    normal_truth_path = out_dir / "normal_truth.jsonl"
    mixed.write(mixed_path, mixed_truth_path)
    normal_control.write(normal_path, normal_truth_path)

    manifest = {
        "seed": SEED,
        "member_count": 1000,
        "malformed_or_blocking_count": malformed_count,
        "malformed_ratio": malformed_count / 1000,
        "mixed_archive_bytes": mixed_path.stat().st_size,
        "normal_archive_bytes": normal_path.stat().st_size,
        "mixed_truth_bytes": mixed_truth_path.stat().st_size,
        "normal_truth_bytes": normal_truth_path.stat().st_size,
        "categories": {
            "normal": 814,
            "overlap_safe": 20,
            "deep_nested_safe": 16,
            "cycle": 30,
            "budget_exceeded": 24,
            "crc_failure": 20,
            "varint_truncated": 20,
            "length_mismatch": 20,
            "bad_member_magic": 16,
            "field_truncated": 20,
        },
    }
    (out_dir / "corpus_manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8")
    return manifest


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=["all", "cases", "mutations", "large", "deep-batch"])
    parser.add_argument("--out-dir", default="corpus", type=Path)
    args = parser.parse_args()
    args.out_dir.mkdir(parents=True, exist_ok=True)

    if args.command in {"all", "cases"}:
        generate_curated(args.out_dir)
        print(f"curated cases written to {args.out_dir / 'cases.paf'}")
    if args.command in {"all", "mutations"}:
        generate_mutation_files(args.out_dir)
        print(f"mutation fixtures written to {args.out_dir / 'mutations'}")
    if args.command in {"all", "large"}:
        manifest = generate_large_corpus(args.out_dir)
        print(json.dumps(manifest, ensure_ascii=False, indent=2))
    if args.command in {"all", "deep-batch"}:
        deep_manifest = generate_deep_batch(args.out_dir)
        print(json.dumps(deep_manifest, ensure_ascii=False, indent=2))
    return 0


def generate_deep_batch(out_dir: Path) -> dict[str, Any]:
    frames: list[bytes] = []
    rows: list[dict[str, Any]] = []
    for index in range(24):
        frame, truth = build_deep_member(5000 + index, depth=32, seed_length=1_048_576)
        frames.append(frame)
        rows.append(truth)
    archive_path = out_dir / "deep_batch.paf"
    truth_path = out_dir / "deep_batch_truth.jsonl"
    write_archive(archive_path, frames, seed=SEED)
    write_jsonl(truth_path, rows)
    manifest = {
        "seed": SEED,
        "members": 24,
        "depth": 32,
        "seed_length_per_member": 1_048_576,
        "archive_bytes": archive_path.stat().st_size,
        "truth_bytes": truth_path.stat().st_size,
    }
    (out_dir / "deep_batch_manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8")
    return manifest


if __name__ == "__main__":
    raise SystemExit(main())
