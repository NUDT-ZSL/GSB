"""Version-checked persistence of primary appointments and repair watermarks."""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

from . import __version__
from .util import canonical_json, sha256_text


STATE_FORMAT_VERSION = 1


def _state_version_id(payload: dict[str, Any]) -> str:
    return "state-" + sha256_text(canonical_json(payload))[:28]


def build_state(
    input_fingerprint: str,
    appointments: list[dict[str, Any]],
    repair_watermarks: list[dict[str, Any]],
) -> dict[str, Any]:
    body = {
        "format_version": STATE_FORMAT_VERSION,
        "engine_version": __version__,
        "input_fingerprint": input_fingerprint,
        "appointments": appointments,
        "repair_watermarks": repair_watermarks,
    }
    body["state_version_id"] = _state_version_id(body)
    return body


def _index_appointments(items: list[dict[str, Any]]) -> dict[tuple[str, int], dict[str, Any]]:
    return {
        (str(item.get("shard_id")), int(item.get("term", 0))): item for item in items
    }


def _index_watermarks(
    items: list[dict[str, Any]],
) -> dict[tuple[str, str, str, str, str], dict[str, Any]]:
    return {
        (
            str(item.get("shard_id")),
            str(item.get("replica_id")),
            str(item.get("segment_id")),
            str(item.get("epoch_id")),
            str(item.get("object_key")),
        ): item
        for item in items
    }


def validate_persisted_state(
    path: str | Path,
    input_fingerprint: str,
    expected_appointments: list[dict[str, Any]],
    expected_watermarks: list[dict[str, Any]],
) -> dict[str, Any]:
    """Validate an entire prior state before reuse.

    Any identity mismatch invalidates the complete state.  This intentionally
    prevents a partially matching old primary appointment from being mixed with
    freshly recomputed repair positions.
    """

    path = Path(path)
    report: dict[str, Any] = {
        "state_file": str(path),
        "found": path.exists(),
        "reused": False,
        "invalidated": False,
        "invalid_reasons": [],
        "matching_appointment_count": 0,
        "matching_watermark_count": 0,
    }
    if not path.exists():
        report["invalid_reasons"].append("STATE_FILE_ABSENT")
        return report
    try:
        state = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        report["invalidated"] = True
        report["invalid_reasons"].append(f"STATE_FILE_MALFORMED:{exc}")
        return report
    if not isinstance(state, dict):
        report["invalidated"] = True
        report["invalid_reasons"].append("STATE_ROOT_NOT_OBJECT")
        return report
    if state.get("format_version") != STATE_FORMAT_VERSION:
        report["invalidated"] = True
        report["invalid_reasons"].append("STATE_FORMAT_VERSION_MISMATCH")
    if state.get("engine_version") != __version__:
        report["invalidated"] = True
        report["invalid_reasons"].append("ENGINE_VERSION_MISMATCH")
    if state.get("input_fingerprint") != input_fingerprint:
        report["invalidated"] = True
        report["invalid_reasons"].append("INPUT_FINGERPRINT_MISMATCH")

    old_appointments = _index_appointments(state.get("appointments", []))
    expected_appointment_index = _index_appointments(expected_appointments)
    for identity, expected in expected_appointment_index.items():
        old = old_appointments.get(identity)
        if old is None:
            report["invalidated"] = True
            report["invalid_reasons"].append(
                f"APPOINTMENT_MISSING:{identity[0]}:T{identity[1]}"
            )
            continue
        if old.get("appointment_version_id") != expected.get("appointment_version_id"):
            report["invalidated"] = True
            report["invalid_reasons"].append(
                f"APPOINTMENT_VERSION_MISMATCH:{identity[0]}:T{identity[1]}"
            )
        else:
            report["matching_appointment_count"] += 1
    for identity in old_appointments:
        if identity not in expected_appointment_index:
            report["invalidated"] = True
            report["invalid_reasons"].append(
                f"STALE_APPOINTMENT_PRESENT:{identity[0]}:T{identity[1]}"
            )

    old_watermarks = _index_watermarks(state.get("repair_watermarks", []))
    expected_watermark_index = _index_watermarks(expected_watermarks)
    for identity, expected in expected_watermark_index.items():
        old = old_watermarks.get(identity)
        if old is None:
            report["invalidated"] = True
            report["invalid_reasons"].append(
                f"WATERMARK_MISSING:{':'.join(identity)}"
            )
            continue
        if old.get("baseline_version_id") != expected.get("baseline_version_id"):
            report["invalidated"] = True
            report["invalid_reasons"].append(
                f"WATERMARK_VERSION_MISMATCH:{':'.join(identity)}"
            )
        else:
            report["matching_watermark_count"] += 1
    for identity in old_watermarks:
        if identity not in expected_watermark_index:
            report["invalidated"] = True
            report["invalid_reasons"].append(
                f"STALE_WATERMARK_PRESENT:{':'.join(identity)}"
            )

    if not report["invalidated"]:
        body_without_version = {
            key: value for key, value in state.items() if key != "state_version_id"
        }
        if state.get("state_version_id") != _state_version_id(body_without_version):
            report["invalidated"] = True
            report["invalid_reasons"].append("STATE_VERSION_ID_SELF_CHECK_FAILED")
        else:
            report["reused"] = True
            report["reused_state_version_id"] = state["state_version_id"]
    return report


def write_state_atomically(path: str | Path, state: dict[str, Any]) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(
        json.dumps(state, ensure_ascii=False, sort_keys=True, indent=2) + "\n",
        encoding="utf-8",
    )
    os.replace(temporary, path)

