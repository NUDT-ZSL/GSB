"""Fixed-seed generator for the local acceptance data set."""

from __future__ import annotations

import hashlib
import json
import random
from pathlib import Path
from typing import Any

from .loader import ACKS_FILE, DEVICES_FILE, IMAGES_FILE, MESSAGES_FILE


DEFAULT_SEED = 20261205
MAX_STATE_VERSION = 99

_DEVICES = [
    {
        "device_key": "room-101-ac",
        "name": "Room 101 air conditioner",
        "retention_seconds": 8,
        "resend_delay_seconds": 2,
        "terminal_ids": ["room-101", "maint-101"],
    },
    {
        "device_key": "room-202-light",
        "name": "Room 202 corridor light",
        "retention_seconds": 10,
        "resend_delay_seconds": 2,
        "terminal_ids": ["room-202", "maint-202"],
    },
    {
        "device_key": "room-303-fan",
        "name": "Room 303 ventilation fan",
        "retention_seconds": 12,
        "resend_delay_seconds": 3,
        "terminal_ids": ["room-303", "maint-303"],
    },
    {
        "device_key": "room-404-valve",
        "name": "Room 404 water valve",
        "retention_seconds": 5,
        "resend_delay_seconds": 2,
        "terminal_ids": ["room-404", "maint-404"],
    },
    {
        "device_key": "room-505-sensor",
        "name": "Room 505 smoke sensor",
        "retention_seconds": 7,
        "resend_delay_seconds": 2,
        "terminal_ids": ["room-505", "maint-505"],
    },
]


def _json_dump(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def build_bundle(seed: int = DEFAULT_SEED) -> dict[str, Any]:
    """Build a deterministic message/ack scenario with all acceptance branches."""

    rng = random.Random(seed)
    messages: list[dict[str, Any]] = []
    acks: list[dict[str, Any]] = []
    message_number = 0
    ack_number = 0

    def message(
        logical_time: int,
        produced_at: int,
        device_key: str,
        version: int,
        target_terminal: str,
        *,
        override: dict[str, Any] | None = None,
    ) -> None:
        nonlocal message_number
        message_number += 1
        record: dict[str, Any] = {
            "record_id": f"MSG-{message_number:05d}",
            "logical_time": logical_time,
            "produced_at": produced_at,
            "device_key": device_key,
            "version": version,
            "payload": {
                "state": "normal" if version % 2 == 0 else "attention",
                "temperature_c": round(20.0 + rng.random() * 6.0, 2),
                "sample": rng.randint(1, 9999),
            },
            "target_terminal": target_terminal,
        }
        if override:
            record.update(override)
        messages.append(record)

    def ack(
        logical_time: int,
        device_key: str,
        version: int,
        terminal_id: str,
        *,
        override: dict[str, Any] | None = None,
    ) -> None:
        nonlocal ack_number
        ack_number += 1
        record: dict[str, Any] = {
            "record_id": f"ACK-{ack_number:05d}",
            "logical_time": logical_time,
            "confirmed_at": logical_time,
            "device_key": device_key,
            "version": version,
            "terminal_id": terminal_id,
        }
        if override:
            record.update(override)
        acks.append(record)

    # Same timestamp, two terminals: only the first delivery becomes visible.
    message(1, 1, "room-101-ac", 1, "maint-101")
    message(1, 1, "room-101-ac", 1, "room-101")

    # A late old version and a newer visible version share one logical instant.
    message(2, 0, "room-101-ac", 0, "room-101")
    message(2, 2, "room-101-ac", 2, "maint-101")
    message(2, 2, "room-202-light", 1, "maint-202")
    message(2, 2, "room-404-valve", 2, "maint-404")

    ack(3, "room-202-light", 1, "maint-202")

    message(4, 4, "room-303-fan", 1, "maint-303")
    message(4, 4, "room-101-ac", 2, "maint-101")

    # Rejected field samples are interleaved but never enter the timeline.
    message(5, 5, "room-999-unknown", 1, "maint-999")
    message(6, 6, "room-505-sensor", MAX_STATE_VERSION + 1, "maint-505")
    ack(6, "room-303-fan", 1, "maint-303")
    message(6, 6, "room-303-fan", 1, "room-303")
    message(7, 7, "room-505-sensor", -1, "maint-505")
    message(7, 7, "room-404-valve", 0, "room-404")
    message(7, 7, "room-404-valve", 3, "maint-404")
    message(8, 8, "room-505-sensor", 1, "maint-505", override={"target_terminal": None})
    message(9, 9, "room-101-ac", 3, "maint-101")
    message(9, 9, "room-505-sensor", 1, "maint-505", override={"produced_at": 10})

    # Version is higher but the production time predates the visible state.
    message(10, 1, "room-404-valve", 4, "maint-404")
    message(10, 2, "room-101-ac", 2, "maint-101")

    message(12, 12, "room-202-light", 2, "maint-202")
    message(12, 12, "room-404-valve", 5, "maint-404")
    ack(13, "room-101-ac", 3, "maint-101")
    ack(15, "room-202-light", 2, "maint-202")

    message(17, 17, "room-303-fan", 2, "maint-303")
    message(17, 17, "room-404-valve", 6, "maint-404")
    ack(18, "room-404-valve", 6, "maint-404")
    message(20, 20, "room-505-sensor", 1, "maint-505")
    ack(21, "room-777-absent", 1, "maint-777")
    message(22, 22, "room-404-valve", 7, "maint-404")
    ack(23, "room-505-sensor", MAX_STATE_VERSION + 10, "maint-505")

    # A deterministic randomized newer status proves the seed drives payloads.
    payload = {
        "state": "normal",
        "temperature_c": round(20.0 + rng.random() * 6.0, 2),
        "sample": rng.randint(1, 9999),
    }
    message(
        25,
        25,
        "room-202-light",
        3,
        "maint-202",
        override={
            "payload": payload,
            "produced_at": 25,
        },
    )

    # This record's logical time regresses in the physical message stream.
    message(3, 3, "room-505-sensor", 2, "maint-505")

    images = _images_for_messages(messages, seed)
    return {
        "seed": seed,
        "max_state_version": MAX_STATE_VERSION,
        "devices": _DEVICES,
        "messages": messages,
        "acks": acks,
        "images": images,
    }


def _images_for_messages(messages: list[dict[str, Any]], seed: int) -> list[dict[str, Any]]:
    seen: set[tuple[str, int]] = set()
    images: list[dict[str, Any]] = []
    for item in messages:
        key = item.get("device_key")
        version = item.get("version")
        if not isinstance(key, str) or not isinstance(version, int) or isinstance(version, bool):
            continue
        if key not in {device["device_key"] for device in _DEVICES}:
            continue
        if version < 0 or version > MAX_STATE_VERSION:
            continue
        pair = (key, version)
        if pair in seen:
            continue
        seen.add(pair)
        sha = hashlib.sha256(f"{seed}:{key}:{version}".encode("utf-8")).hexdigest()
        images.append(
            {
                "image_id": f"IMG-{len(images) + 1:05d}",
                "device_key": key,
                "version": version,
                "captured_at": item.get("produced_at"),
                "storage_uri": f"local://inspection/{key}/{version}.jpg",
                "sha256": sha,
            }
        )
    return images


def write_bundle(out_dir: str | Path, seed: int = DEFAULT_SEED) -> dict[str, Any]:
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    bundle = build_bundle(seed)

    devices_doc = {
        "schema_version": 1,
        "seed": bundle["seed"],
        "max_state_version": bundle["max_state_version"],
        "devices": bundle["devices"],
    }
    images_doc = {"schema_version": 1, "images": bundle["images"]}
    (out / DEVICES_FILE).write_text(_json_dump(devices_doc) + "\n", encoding="utf-8")
    (out / IMAGES_FILE).write_text(_json_dump(images_doc) + "\n", encoding="utf-8")
    (out / MESSAGES_FILE).write_text(
        "".join(_json_dump(item) + "\n" for item in bundle["messages"]),
        encoding="utf-8",
    )
    (out / ACKS_FILE).write_text(
        "".join(_json_dump(item) + "\n" for item in bundle["acks"]),
        encoding="utf-8",
    )
    manifest = {
        "schema_version": 1,
        "seed": seed,
        "devices": len(bundle["devices"]),
        "images": len(bundle["images"]),
        "messages": len(bundle["messages"]),
        "acks": len(bundle["acks"]),
        "branch_samples": [
            "late_old_version",
            "same_time_duplicate_terminal",
            "unconfirmed_inside_window",
            "higher_version_revokes_retry",
            "window_expiry_archive",
            "invalid_field_and_version",
            "same_time_ack_before_message",
        ],
    }
    (out / "manifest.json").write_text(_json_dump(manifest) + "\n", encoding="utf-8")
    return manifest

