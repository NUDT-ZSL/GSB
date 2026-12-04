"""Load deterministic input files and compute their content fingerprint."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

from .models import Bundle, Device, RawRecord


MESSAGES_FILE = "status_messages.jsonl"
ACKS_FILE = "terminal_acks.jsonl"
DEVICES_FILE = "devices.json"
IMAGES_FILE = "inspection_images.json"


class InputError(Exception):
    pass


def _read_json(path: Path) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError as exc:
        raise InputError(f"missing input file: {path}") from exc
    except json.JSONDecodeError as exc:
        raise InputError(f"invalid JSON in {path}: {exc}") from exc


def _read_jsonl(path: Path) -> list[RawRecord]:
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except FileNotFoundError as exc:
        raise InputError(f"missing input file: {path}") from exc

    records: list[RawRecord] = []
    for line_number, line in enumerate(lines, start=1):
        if not line.strip():
            continue
        try:
            data = json.loads(line)
            records.append(RawRecord(line_number, data, line, None))
        except json.JSONDecodeError as exc:
            records.append(RawRecord(line_number, None, line, str(exc)))
    return records


def _fingerprint(data_dir: Path) -> str:
    digest = hashlib.sha256()
    for name in (DEVICES_FILE, IMAGES_FILE, MESSAGES_FILE, ACKS_FILE):
        path = data_dir / name
        data = path.read_bytes()
        digest.update(name.encode("utf-8"))
        digest.update(b"\0")
        digest.update(hashlib.sha256(data).digest())
    return digest.hexdigest()


def load_bundle(data_dir: str | Path) -> Bundle:
    path = Path(data_dir)
    devices_doc = _read_json(path / DEVICES_FILE)
    images_doc = _read_json(path / IMAGES_FILE)
    messages = _read_jsonl(path / MESSAGES_FILE)
    acks = _read_jsonl(path / ACKS_FILE)

    if not isinstance(devices_doc, dict) or not isinstance(devices_doc.get("devices"), list):
        raise InputError("devices.json must contain a devices list")
    if not isinstance(images_doc, dict) or not isinstance(images_doc.get("images"), list):
        raise InputError("inspection_images.json must contain an images list")

    devices: dict[str, Device] = {}
    for item in devices_doc["devices"]:
        if not isinstance(item, dict):
            raise InputError("device entry must be an object")
        try:
            key = item["device_key"]
            terminals = item["terminal_ids"]
            device = Device(
                device_key=key,
                name=str(item["name"]),
                retention_seconds=int(item["retention_seconds"]),
                resend_delay_seconds=int(item["resend_delay_seconds"]),
                terminal_ids=tuple(str(value) for value in terminals),
            )
        except (KeyError, TypeError, ValueError) as exc:
            raise InputError(f"invalid device entry: {item!r}") from exc
        if not isinstance(key, str) or not key:
            raise InputError("device_key must be a non-empty string")
        if device.retention_seconds < 0 or device.resend_delay_seconds < 0:
            raise InputError(f"negative timing value for {key}")
        if key in devices:
            raise InputError(f"duplicate device_key: {key}")
        devices[key] = device

    seed = devices_doc.get("seed", 0)
    max_version = devices_doc.get("max_state_version", 2**31 - 1)
    if not isinstance(seed, int) or isinstance(seed, bool):
        raise InputError("seed must be an integer")
    if not isinstance(max_version, int) or isinstance(max_version, bool) or max_version < 0:
        raise InputError("max_state_version must be a non-negative integer")

    # Convert loader wrappers to plain records; validation handles field errors.
    message_records = [_record_for_validation(record) for record in messages]
    ack_records = [_record_for_validation(record) for record in acks]

    return Bundle(
        seed=seed,
        max_state_version=max_version,
        devices=devices,
        images=list(images_doc["images"]),
        messages=message_records,
        acks=ack_records,
        fingerprint=_fingerprint(path),
        data_dir=str(path),
    )


def _record_for_validation(record: RawRecord) -> dict[str, Any]:
    return {
        "_source_index": record.source_index,
        "_raw_text": record.raw_text,
        "_parse_error": record.parse_error,
        "_data": record.data,
    }

