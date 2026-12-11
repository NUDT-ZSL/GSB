#!/usr/bin/env python3
"""Independent whole-stream reference for the inkernel wire format."""

from __future__ import annotations

import argparse
import json
import os
import re
import struct
import sys
import zlib
from pathlib import Path
from typing import Any

MAGIC = b"INK1"
HEADER_SIZE = 16
NUMBER = re.compile(rb"-?(?:0|[1-9][0-9]*)(?:\.[0-9]+)?(?:[eE][+-]?[0-9]+)?")
WS = b" \t\r\n"


def skip_ws(data: bytes, pos: int) -> int:
    while pos < len(data) and data[pos] in WS:
        pos += 1
    return pos


def string_end(data: bytes, pos: int) -> tuple[int, str]:
    if pos >= len(data) or data[pos] != 0x22:
        raise ValueError("expected string")
    index = pos + 1
    while index < len(data):
        byte = data[index]
        if byte == 0x22:
            raw = data[pos : index + 1]
            try:
                value = json.loads(raw.decode("utf-8"))
            except Exception as exc:
                raise ValueError("invalid JSON string") from exc
            return index + 1, value
        if byte == 0x5C:
            index += 2
            continue
        if byte < 0x20:
            raise ValueError("control byte in string")
        index += 1
    raise ValueError("unterminated string")


class ParamsScanner:
    def __init__(self, data: bytes, payload_base: int, budgets: dict[str, int]):
        self.data = data
        self.payload_base = payload_base
        self.budgets = budgets
        self.depth_hit = False
        self.member_hit = False
        self.volume_hit = False
        self.hits: list[dict[str, int | str]] = []
        self.actual_depth = 0
        self.member_count = 0
        self.max_members = 0

    def absolute(self, pos: int) -> int:
        return self.payload_base + pos

    def note_depth(self, level: int, pos: int) -> None:
        if not self.depth_hit:
            self.depth_hit = True
            self.hits.append(
                {
                    "category": "depth_budget",
                    "level": level,
                    "byte_position": self.absolute(pos),
                }
            )

    def note_member(self, level: int, pos: int) -> None:
        if not self.member_hit:
            self.member_hit = True
            self.hits.append(
                {
                    "category": "member_budget",
                    "level": level,
                    "byte_position": self.absolute(pos),
                }
            )

    def note_volume(self, before: int, after: int, pos: int, level: int) -> None:
        if self.volume_hit:
            return
        if before <= self.budgets["max_expanded_bytes"] < after:
            self.volume_hit = True
            self.hits.append(
                {
                    "category": "volume_budget",
                    "level": level,
                    "byte_position": self.absolute(pos),
                }
            )

    def parse(self, pos: int) -> tuple[int, str, int, int]:
        pos = skip_ws(self.data, pos)
        if pos >= len(self.data) or self.data[pos] != 0x7B:
            raise ValueError("params is not an object")
        end, canonical, root_direct = self.scan_value(pos, 1, 1, True)
        return end, canonical, root_direct, self.actual_depth

    def scan_value(
        self, pos: int, value_depth: int, owner_depth: int, inside: bool
    ) -> tuple[int, str, int]:
        if value_depth > 512:
            raise ValueError("parser safety depth exceeded")
        if pos >= len(self.data):
            raise ValueError("truncated value")
        value_source = pos
        byte = self.data[pos]

        if byte == 0x7B:
            if inside and value_depth > self.budgets["max_depth"]:
                self.note_depth(value_depth, pos)
            if inside:
                self.actual_depth = max(self.actual_depth, value_depth)
            pos += 1
            canonical = "{"
            pos = skip_ws(self.data, pos)
            if pos < len(self.data) and self.data[pos] == 0x7D:
                return pos + 1, "{}", 0
            direct = 0
            seen: set[str] = set()
            while True:
                key_source = pos
                pos, key = string_end(self.data, pos)
                if key in seen:
                    raise ValueError("duplicate parameter key")
                seen.add(key)
                direct += 1
                if inside:
                    self.member_count += 1
                    self.max_members = max(self.max_members, direct)
                    if direct > self.budgets["max_members_per_object"]:
                        self.note_member(value_depth, key_source)
                canonical += json.dumps(
                    key, ensure_ascii=False, separators=(",", ":")
                )
                pos = skip_ws(self.data, pos)
                if pos >= len(self.data) or self.data[pos] != 0x3A:
                    raise ValueError("expected colon")
                pos = skip_ws(self.data, pos + 1)
                canonical += ":"
                child_begin = len(canonical)
                child_source = pos
                child_begin_bytes = len(canonical.encode("utf-8"))
                pos, child, _ = self.scan_value(
                    pos, value_depth + 1, value_depth, inside
                )
                canonical += child
                self.note_volume(
                    child_begin_bytes,
                    len(canonical.encode("utf-8")),
                    child_source,
                    value_depth,
                )
                pos = skip_ws(self.data, pos)
                if pos < len(self.data) and self.data[pos] == 0x7D:
                    return pos + 1, canonical + "}", direct
                if pos >= len(self.data) or self.data[pos] != 0x2C:
                    raise ValueError("expected comma or closing brace")
                canonical += ","
                pos = skip_ws(self.data, pos + 1)

        if byte == 0x5B:
            pos += 1
            canonical = "["
            pos = skip_ws(self.data, pos)
            if pos < len(self.data) and self.data[pos] == 0x5D:
                return pos + 1, "[]", 0
            while True:
                child_begin = len(canonical)
                child_source = pos
                child_begin_bytes = len(canonical.encode("utf-8"))
                pos, child, _ = self.scan_value(
                    pos, value_depth, owner_depth, inside
                )
                canonical += child
                self.note_volume(
                    child_begin_bytes,
                    len(canonical.encode("utf-8")),
                    child_source,
                    owner_depth,
                )
                pos = skip_ws(self.data, pos)
                if pos < len(self.data) and self.data[pos] == 0x5D:
                    return pos + 1, canonical + "]", 0
                if pos >= len(self.data) or self.data[pos] != 0x2C:
                    raise ValueError("expected comma or closing bracket")
                canonical += ","
                pos = skip_ws(self.data, pos + 1)

        if byte == 0x22:
            pos, value = string_end(self.data, pos)
            canonical = json.dumps(value, ensure_ascii=False, separators=(",", ":"))
        elif self.data.startswith(b"true", pos):
            pos += 4
            canonical = "true"
        elif self.data.startswith(b"false", pos):
            pos += 5
            canonical = "false"
        elif self.data.startswith(b"null", pos):
            pos += 4
            canonical = "null"
        else:
            match = NUMBER.match(self.data, pos)
            if match is None:
                raise ValueError("invalid value")
            pos = match.end()
            canonical = match.group(0).decode("ascii")

        self.note_volume(0, 0, value_source, owner_depth)
        return pos, canonical, 0


def find_top_params(payload: bytes) -> int:
    marker = b'"params"'
    pos = payload.find(marker)
    if pos < 0:
        raise ValueError("missing params")
    pos = skip_ws(payload, pos + len(marker))
    if pos >= len(payload) or payload[pos] != 0x3A:
        raise ValueError("invalid params delimiter")
    return skip_ws(payload, pos + 1)


def best_effort_fields(payload: bytes) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for name in ("msg", "print", "order", "marker"):
        match = re.search(rb'"' + name.encode() + rb'"\s*:\s*"', payload)
        if match is None:
            continue
        try:
            _, value = string_end(payload, match.end() - 1)
            result[name] = value
        except Exception:
            pass
    match = re.search(rb'"declaredDepth"\s*:\s*([0-9]+)', payload)
    if match is not None:
        result["declaredDepth"] = int(match.group(1))
    match = re.search(rb'"ref"\s*:\s*(null|")', payload)
    if match is not None and match.group(1) != b"null":
        try:
            _, value = string_end(payload, match.end() - 1)
            result["ref"] = value
        except Exception:
            pass
    return result


def parse_payload(
    payload: bytes, frame_start: int, budgets: dict[str, int]
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    errors: list[dict[str, Any]] = []
    fields = best_effort_fields(payload)
    try:
        document = json.loads(payload.decode("utf-8"))
        if not isinstance(document, dict):
            raise ValueError("top level is not an object")
        for required in ("msg", "print", "order", "declaredDepth", "params", "marker"):
            if required not in document:
                raise ValueError(f"missing {required}")
        if not isinstance(document["params"], dict):
            raise ValueError("params is not an object")
        scanner = ParamsScanner(payload, frame_start + HEADER_SIZE, budgets)
        params_start = find_top_params(payload)
        _, expanded, root_direct, actual_depth = scanner.parse(params_start)
        shape = (
            "empty_params"
            if root_direct == 0
            else "single_member"
            if root_direct == 1
            else "normal"
        )
        declared = int(document["declaredDepth"])
        ref_value = document.get("ref")
        notification = {
            "message_id": document["msg"],
            "print_id": document["print"],
            "order_id": document["order"],
            "declared_depth": declared,
            "actual_depth": actual_depth,
            "member_count": scanner.member_count,
            "max_members_per_object": scanner.max_members,
            "expanded_value": expanded,
            "expanded_bytes": len(expanded.encode("utf-8")),
            "marker": document["marker"],
            "ref": ref_value if isinstance(ref_value, str) else None,
            "shape": shape,
            "budget_hits": scanner.hits,
            "malformed": False,
            "truncated": False,
        }
        if actual_depth != declared:
            notification.setdefault("pre_reasons", []).append(
                {
                    "category": "declared_depth_mismatch",
                    "level": actual_depth,
                }
            )
        if notification["marker"] != "end":
            notification.setdefault("pre_reasons", []).append(
                {"category": "cancelled", "level": 0}
            )
        return notification, errors
    except Exception as exc:
        notification = {
            "message_id": fields.get("msg", ""),
            "print_id": fields.get("print", ""),
            "order_id": fields.get("order", ""),
            "declared_depth": fields.get("declaredDepth", 0),
            "actual_depth": 0,
            "member_count": 0,
            "max_members_per_object": 0,
            "expanded_value": "",
            "expanded_bytes": 0,
            "marker": fields.get("marker", ""),
            "ref": fields.get("ref"),
            "shape": "normal",
            "budget_hits": [],
            "malformed": True,
            "truncated": False,
        }
        errors.append({"category": "malformed_json", "detail": str(exc)})
        return notification, errors


def candidate(data: bytes, offset: int) -> tuple[bool, int, int]:
    if offset < 0 or offset + HEADER_SIZE > len(data):
        return False, 0, 0
    if data[offset : offset + 4] != MAGIC:
        return False, 0, 0
    total, payload_length = struct.unpack_from("<II", data, offset + 4)
    if payload_length != total - HEADER_SIZE:
        return False, 0, 0
    if total < HEADER_SIZE or offset + total > len(data):
        return False, 0, 0
    payload = data[offset + HEADER_SIZE : offset + total]
    if not payload.startswith(b"{"):
        return False, 0, 0
    expected_crc = struct.unpack_from("<I", data, offset + 12)[0]
    if (zlib.crc32(payload) & 0xFFFFFFFF) != expected_crc:
        return False, 0, 0
    return True, total, payload_length


def find_candidate(data: bytes, start: int) -> int | None:
    position = start
    while True:
        position = data.find(MAGIC, position)
        if position < 0:
            return None
        valid, _, _ = candidate(data, position)
        if valid:
            return position
        position += 1


def has_plausible_magic(data: bytes, start: int) -> bool:
    position = start
    while True:
        position = data.find(MAGIC, position)
        if position < 0:
            return False
        if position + HEADER_SIZE > len(data):
            return True
        total, payload_length = struct.unpack_from("<II", data, position + 4)
        if (
            total >= HEADER_SIZE
            and payload_length == total - HEADER_SIZE
            and total <= 256 * 1024
        ):
            return True
        position += 1


def build_notifications(
    data: bytes, budgets: dict[str, int]
) -> list[dict[str, Any]]:
    records: list[dict[str, Any]] = []
    offset = 0
    progress = os.environ.get("INK_ORACLE_PROGRESS") == "1"
    while offset < len(data):
        if progress and len(records) % 1000 == 0:
            print(f"oracle-progress records={len(records)} offset={offset}", file=sys.stderr)
        if data[offset : offset + 4] != MAGIC:
            next_offset = find_candidate(data, offset + 1)
            end = next_offset if next_offset is not None else len(data)
            records.append(
                {
                    "sequence": len(records) + 1,
                    "byte_start": offset,
                    "byte_end": end,
                    "message_id": "",
                    "print_id": "",
                    "order_id": "",
                    "declared_depth": 0,
                    "actual_depth": 0,
                    "member_count": 0,
                    "max_members_per_object": 0,
                    "expanded_value": "",
                    "expanded_bytes": 0,
                    "marker": "",
                    "ref": None,
                    "shape": "normal",
                    "budget_hits": [],
                    "malformed": True,
                    "truncated": False,
                    "pre_reasons": [{"category": "malformed_frame", "level": 0}],
                }
            )
            offset = end
            continue
        if offset + HEADER_SIZE > len(data):
            payload = data[offset + HEADER_SIZE :]
            fields = best_effort_fields(payload)
            records.append(
                {
                    "sequence": len(records) + 1,
                    "byte_start": offset,
                    "byte_end": len(data),
                    "message_id": fields.get("msg", ""),
                    "print_id": fields.get("print", ""),
                    "order_id": fields.get("order", ""),
                    "declared_depth": fields.get("declaredDepth", 0),
                    "actual_depth": 0,
                    "member_count": 0,
                    "max_members_per_object": 0,
                    "expanded_value": "",
                    "expanded_bytes": 0,
                    "marker": fields.get("marker", ""),
                    "ref": fields.get("ref"),
                    "shape": "normal",
                    "budget_hits": [],
                    "malformed": False,
                    "truncated": True,
                    "pre_reasons": [
                        {
                            "category": "truncated",
                            "level": fields.get("declaredDepth", 0),
                        }
                    ],
                }
            )
            break

        total, payload_length = struct.unpack_from("<II", data, offset + 4)
        if payload_length != total - HEADER_SIZE or total < HEADER_SIZE:
            next_offset = find_candidate(data, offset + 1)
            end = next_offset if next_offset is not None else len(data)
            records.append(
                {
                    "sequence": len(records) + 1,
                    "byte_start": offset,
                    "byte_end": end,
                    "message_id": "",
                    "print_id": "",
                    "order_id": "",
                    "declared_depth": 0,
                    "actual_depth": 0,
                    "member_count": 0,
                    "max_members_per_object": 0,
                    "expanded_value": "",
                    "expanded_bytes": 0,
                    "marker": "",
                    "ref": None,
                    "shape": "normal",
                    "budget_hits": [],
                    "malformed": True,
                    "truncated": False,
                    "pre_reasons": [{"category": "malformed_frame", "level": 0}],
                }
            )
            offset = end
            continue

        valid, valid_total, valid_payload_length = candidate(data, offset)
        if valid:
            total = valid_total
            payload_length = valid_payload_length
            payload = data[offset + HEADER_SIZE : offset + total]
            notification, errors = parse_payload(payload, offset, budgets)
            notification["sequence"] = len(records) + 1
            notification["byte_start"] = offset
            notification["byte_end"] = offset + total
            if notification["malformed"]:
                notification["pre_reasons"] = errors
            records.append(notification)
            offset += total
            continue

        next_offset = find_candidate(data, offset + 1)
        if next_offset is not None:
            if next_offset < offset + total:
                payload = data[offset + HEADER_SIZE : next_offset]
                fields = best_effort_fields(payload)
                records.append(
                    {
                        "sequence": len(records) + 1,
                        "byte_start": offset,
                        "byte_end": next_offset,
                        "message_id": fields.get("msg", ""),
                        "print_id": fields.get("print", ""),
                        "order_id": fields.get("order", ""),
                        "declared_depth": fields.get("declaredDepth", 0),
                        "actual_depth": 0,
                        "member_count": 0,
                        "max_members_per_object": 0,
                        "expanded_value": "",
                        "expanded_bytes": 0,
                        "marker": fields.get("marker", ""),
                        "ref": fields.get("ref"),
                        "shape": "normal",
                        "budget_hits": [],
                        "malformed": False,
                        "truncated": True,
                        "pre_reasons": [
                            {
                                "category": "truncated",
                                "level": fields.get("declaredDepth", 0),
                            }
                        ],
                    }
                )
                offset = next_offset
                continue
            records.append(
                {
                    "sequence": len(records) + 1,
                    "byte_start": offset,
                    "byte_end": offset + total,
                    "message_id": "",
                    "print_id": "",
                    "order_id": "",
                    "declared_depth": 0,
                    "actual_depth": 0,
                    "member_count": 0,
                    "max_members_per_object": 0,
                    "expanded_value": "",
                    "expanded_bytes": 0,
                    "marker": "",
                    "ref": None,
                    "shape": "normal",
                    "budget_hits": [],
                    "malformed": True,
                    "truncated": False,
                    "pre_reasons": [{"category": "malformed_frame", "level": 0}],
                }
            )
            offset += total
            continue

        if has_plausible_magic(data, offset + 1):
            break
        if offset + total > len(data):
            payload = data[offset + HEADER_SIZE :]
            fields = best_effort_fields(payload)
            records.append(
                {
                    "sequence": len(records) + 1,
                    "byte_start": offset,
                    "byte_end": len(data),
                    "message_id": fields.get("msg", ""),
                    "print_id": fields.get("print", ""),
                    "order_id": fields.get("order", ""),
                    "declared_depth": fields.get("declaredDepth", 0),
                    "actual_depth": 0,
                    "member_count": 0,
                    "max_members_per_object": 0,
                    "expanded_value": "",
                    "expanded_bytes": 0,
                    "marker": fields.get("marker", ""),
                    "ref": fields.get("ref"),
                    "shape": "normal",
                    "budget_hits": [],
                    "malformed": False,
                    "truncated": True,
                    "pre_reasons": [
                        {
                            "category": "truncated",
                            "level": fields.get("declaredDepth", 0),
                        }
                    ],
                }
            )
            break
        records.append(
            {
                "sequence": len(records) + 1,
                "byte_start": offset,
                "byte_end": offset + total,
                "message_id": "",
                "print_id": "",
                "order_id": "",
                "declared_depth": 0,
                "actual_depth": 0,
                "member_count": 0,
                "max_members_per_object": 0,
                "expanded_value": "",
                "expanded_bytes": 0,
                "marker": "",
                "ref": None,
                "shape": "normal",
                "budget_hits": [],
                "malformed": True,
                "truncated": False,
                "pre_reasons": [{"category": "malformed_frame", "level": 0}],
            }
        )
        offset += total
    return records


def finalize(records: list[dict[str, Any]]) -> None:
    first: dict[str, int] = {}
    all_ids: dict[str, list[int]] = {}
    for index, record in enumerate(records):
        if record["malformed"] or record["truncated"] or not record["message_id"]:
            continue
        all_ids.setdefault(record["message_id"], []).append(index)
        first.setdefault(record["message_id"], index)

    duplicate_ids = {
        message_id for message_id, indices in all_ids.items() if len(indices) > 1
    }
    state = [0] * len(records)
    cycle_path: list[list[str]] = [[] for _ in records]
    on_cycle = [False] * len(records)
    reaches = [False] * len(records)

    def mark_cycle(ring: list[int]) -> None:
        for position, index in enumerate(ring):
            path = [
                records[ring[(position + step) % len(ring)]]["message_id"]
                for step in range(len(ring) + 1)
            ]
            state[index] = 2
            on_cycle[index] = True
            reaches[index] = True
            cycle_path[index] = path

    def mark_reaches(index: int, path: list[str], entry: str) -> None:
        trace: list[str] = []
        if records[index]["message_id"]:
            trace.append(records[index]["message_id"])
        for value in path:
            if not trace or trace[-1] != value:
                trace.append(value)
        if not trace or trace[-1] != entry:
            trace.append(entry)
        state[index] = 3
        reaches[index] = True
        cycle_path[index] = trace

    def resolve(start: int) -> None:
        if state[start] in (1, 2, 3):
            return
        path: list[int] = []
        positions: dict[int, int] = {}
        current = start
        while True:
            if state[current] in (2, 3):
                for node in path:
                    mark_reaches(
                        node,
                        cycle_path[current],
                        records[current]["message_id"],
                    )
                return
            if state[current] == 1:
                for node in path:
                    state[node] = 1
                return
            if current in positions:
                ring = path[positions[current] :]
                mark_cycle(ring)
                if positions[current] > 0:
                    for node in path[: positions[current]]:
                        mark_reaches(
                            node,
                            cycle_path[ring[0]],
                            records[ring[0]]["message_id"],
                        )
                return
            positions[current] = len(path)
            path.append(current)
            record = records[current]
            if not record.get("ref"):
                for node in path:
                    state[node] = 1
                return
            target = first.get(record["ref"])
            if target is None:
                return
            current = target

    for index, record in enumerate(records):
        if record["malformed"] or record["truncated"]:
            continue
        if not record.get("ref"):
            state[index] = 1
            continue
        resolve(index)

    for index, record in enumerate(records):
        if record["malformed"] or record["truncated"]:
            record["reasons"] = [
                {"category": reason["category"], "level": reason.get("level", 0)}
                for reason in record.get("pre_reasons", [])
            ]
            record["verdict"] = "return_for_resend"
            record["duplicate_id"] = record["message_id"] in duplicate_ids
            record["cycle"] = {
                "on_cycle": False,
                "reaches_cycle": False,
                "path": [],
            }
            continue

        reasons = list(record.get("pre_reasons", []))
        for hit in record["budget_hits"]:
            reasons.append({"category": hit["category"], "level": hit["level"]})
        duplicate = record["message_id"] in duplicate_ids
        if duplicate:
            reasons.append({"category": "duplicate_message_id", "level": 0})
        if record.get("ref") and record["ref"] not in first:
            reasons.append({"category": "unknown_reference", "level": 0})
        if on_cycle[index]:
            reasons.append({"category": "cycle_reference", "level": 1})
        elif reaches[index]:
            reasons.append({"category": "cycle_reference", "level": 1})
        record["duplicate_id"] = duplicate
        record["cycle"] = {
            "on_cycle": on_cycle[index],
            "reaches_cycle": reaches[index],
            "path": cycle_path[index],
        }
        record["reasons"] = reasons
        record["verdict"] = "direct_ingest" if not reasons else "return_for_resend"
        record.pop("pre_reasons", None)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("stream", type=Path)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--max-depth", type=int, default=12)
    parser.add_argument("--max-members", type=int, default=24)
    parser.add_argument("--max-expanded-bytes", type=int, default=4096)
    parser.add_argument("--max-frame-bytes", type=int, default=256 * 1024)
    args = parser.parse_args()

    budgets = {
        "max_depth": args.max_depth,
        "max_members_per_object": args.max_members,
        "max_expanded_bytes": args.max_expanded_bytes,
        "max_frame_bytes": args.max_frame_bytes,
    }
    data = args.stream.read_bytes()
    records = build_notifications(data, budgets)
    finalize(records)

    notifications = []
    for record in records:
        notifications.append(
            {
                "sequence": record["sequence"],
                "message_id": record["message_id"],
                "print_id": record["print_id"],
                "order_id": record["order_id"],
                "byte_start": record["byte_start"],
                "byte_end": record["byte_end"],
                "declared_depth": record["declared_depth"],
                "actual_depth": record["actual_depth"],
                "member_count": record["member_count"],
                "max_members_per_object": record["max_members_per_object"],
                "expanded_value": record["expanded_value"],
                "expanded_bytes": record["expanded_bytes"],
                "marker": record["marker"],
                "ref": record["ref"],
                "shape": record["shape"],
                "budget_hits": record["budget_hits"],
                "cycle": record["cycle"],
                "duplicate_id": record["duplicate_id"],
                "truncated": record["truncated"],
                "malformed": record["malformed"],
                "verdict": record["verdict"],
                "reasons": record["reasons"],
            }
        )

    summary = {
        "stream_bytes": len(data),
        "notification_count": len(notifications),
        "direct_ingest": sum(
            item["verdict"] == "direct_ingest" for item in notifications
        ),
        "return_for_resend": sum(
            item["verdict"] == "return_for_resend" for item in notifications
        ),
        "truncated": sum(item["truncated"] for item in notifications),
        "malformed": sum(item["malformed"] for item in notifications),
        "duplicate_id": sum(item["duplicate_id"] for item in notifications),
        "on_cycle": sum(item["cycle"]["on_cycle"] for item in notifications),
        "reaches_cycle": sum(item["cycle"]["reaches_cycle"] for item in notifications),
        "depth_budget_hits": sum(
            any(hit["category"] == "depth_budget" for hit in item["budget_hits"])
            for item in notifications
        ),
        "member_budget_hits": sum(
            any(hit["category"] == "member_budget" for hit in item["budget_hits"])
            for item in notifications
        ),
        "volume_budget_hits": sum(
            any(hit["category"] == "volume_budget" for hit in item["budget_hits"])
            for item in notifications
        ),
        "declared_depth_mismatch": sum(
            any(
                reason["category"] == "declared_depth_mismatch"
                for reason in item["reasons"]
            )
            for item in notifications
        ),
        "empty_params": sum(item["shape"] == "empty_params" for item in notifications),
        "single_member": sum(item["shape"] == "single_member" for item in notifications),
    }
    output = {
        "schema": "inkernel-oracle/v1",
        "budgets": budgets,
        "summary": summary,
        "notifications": notifications,
    }
    args.output.write_text(
        json.dumps(output, ensure_ascii=False, separators=(",", ":")) + "\n",
        encoding="utf-8",
    )
    print(
        f"oracle notifications={len(notifications)} direct={summary['direct_ingest']} "
        f"return={summary['return_for_resend']} bytes={len(data)}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
