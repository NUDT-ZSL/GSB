"""Independent byte/character coordinate and error-anchor checks."""

from __future__ import annotations

from bisect import bisect_left
from typing import Any


def build_character_starts(data: bytes) -> list[int]:
    """Map each Unicode character start to its original UTF-8 byte offset."""

    text = data.decode("utf-8")
    starts: list[int] = []
    byte_offset = 0
    for character in text:
        starts.append(byte_offset)
        byte_offset += len(character.encode("utf-8"))
    starts.append(len(data))
    return starts


def expected_char_offset(byte_offset: int, character_starts: list[int]) -> int:
    return bisect_left(character_starts, byte_offset)


def verify_event_coordinates(
    data: bytes, events: list[dict[str, Any]]
) -> dict[str, Any]:
    """Check every event range against an independent UTF-8 decode map."""

    character_starts = build_character_starts(data)
    violations: list[dict[str, Any]] = []
    mapped = 0
    anchored_errors = 0
    unanchored_errors = 0
    total_errors = 0

    for event in events:
        byte_start = int(event["byte_start"])
        byte_end = int(event["byte_end"])
        char_start = int(event["char_start"])
        char_end = int(event["char_end"])
        if not (0 <= byte_start <= byte_end <= len(data)):
            violations.append(
                {"seq": event.get("seq"), "reason": "byte_range_out_of_bounds", "event": event}
            )
            continue

        expected_start = expected_char_offset(byte_start, character_starts)
        expected_end = expected_char_offset(byte_end, character_starts)
        if char_start != expected_start or char_end != expected_end:
            violations.append(
                {
                    "seq": event.get("seq"),
                    "reason": "char_mapping_mismatch",
                    "byte_start": byte_start,
                    "byte_end": byte_end,
                    "recorded": [char_start, char_end],
                    "expected": [expected_start, expected_end],
                }
            )
        else:
            mapped += 1

        if event.get("kind") == "error" or event.get("error_code") is not None:
            total_errors += 1
            if event.get("byte_start") is None or int(event.get("byte_start", -1)) < 0:
                unanchored_errors += 1
            else:
                anchored_errors += 1

    ratio = unanchored_errors / total_errors if total_errors else 0.0
    return {
        "total_events": len(events),
        "coordinate_mapped_events": mapped,
        "mapping_violations": violations,
        "mapping_error_count": len(violations),
        "total_errors": total_errors,
        "anchored_errors": anchored_errors,
        "unanchored_errors": unanchored_errors,
        "unanchored_ratio": ratio,
        "unanchored_within_2pct": ratio <= 0.02,
        "ok": not violations and ratio <= 0.02,
    }


def verify_scheme_stability(
    data: bytes,
    scheme_results: dict[str, list[dict[str, Any]]],
    reference_events: list[dict[str, Any]],
) -> dict[str, Any]:
    """Check that byte/char coordinates do not vary by cutting scheme."""

    violations: list[dict[str, Any]] = []
    coordinate_keys = ("byte_start", "byte_end", "char_start", "char_end")
    reference_by_seq = {int(event["seq"]): event for event in reference_events}
    for scheme, events in scheme_results.items():
        coordinate_check = verify_event_coordinates(data, events)
        if coordinate_check["mapping_error_count"]:
            violations.extend(
                {
                    "scheme": scheme,
                    "kind": "mapping",
                    "violations": coordinate_check["mapping_violations"][:10],
                }
            )
        for event in events:
            expected = reference_by_seq.get(int(event["seq"]))
            if expected is None:
                violations.append(
                    {"scheme": scheme, "seq": event.get("seq"), "reason": "missing_reference"}
                )
                continue
            for key in coordinate_keys:
                if event.get(key) != expected.get(key):
                    violations.append(
                        {
                            "scheme": scheme,
                            "seq": event.get("seq"),
                            "field": key,
                            "actual": event.get(key),
                            "expected": expected.get(key),
                        }
                    )
    return {
        "violation_count": len(violations),
        "violations": violations[:100],
        "ok": not violations,
    }
