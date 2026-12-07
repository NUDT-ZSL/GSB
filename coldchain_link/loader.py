from __future__ import annotations

import json
from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any

from .common import D, read_json, read_jsonl, sha256_file
from .model import PRIORITY_RANK, Cabin, CargoEvent, LinkConfigVersion, Rejection


class InputError(RuntimeError):
    pass


@dataclass
class InputBundle:
    input_dir: Path
    cabins: dict[str, Cabin]
    configs: list[LinkConfigVersion]
    events: list[CargoEvent]
    rejections: list[Rejection]
    raw_event_count: int
    cabin_distribution_received: dict[str, int] = field(default_factory=dict)
    cabin_distribution_accepted: dict[str, int] = field(default_factory=dict)
    priority_distribution_accepted: dict[str, int] = field(default_factory=dict)
    file_hashes: dict[str, str] = field(default_factory=dict)

    @property
    def primary_config(self) -> LinkConfigVersion:
        return self.configs[0]

    def config_at(self, moment: Decimal) -> LinkConfigVersion:
        active = self.configs[0]
        for config in self.configs:
            if config.effective_at <= moment:
                active = config
            else:
                break
        return active


def _first_existing(directory: Path, names: list[str]) -> Path | None:
    for name in names:
        path = directory / name
        if path.is_file():
            return path
    return None


def load_cabins(path: Path) -> dict[str, Cabin]:
    doc = read_json(path)
    if isinstance(doc, list):
        rows = doc
    elif isinstance(doc, dict):
        rows = doc.get("cabins") or doc.get("cabin_list") or doc.get("items")
        if rows is None:
            raise InputError(f"cabin manifest has no cabins list: {path}")
    else:
        raise InputError(f"unsupported cabin manifest: {path}")
    cabins: dict[str, Cabin] = {}
    for row in rows:
        if not isinstance(row, dict):
            raise InputError("cabin rows must be objects")
        cabin = Cabin.from_dict(row)
        if cabin.cabin_id in cabins:
            raise InputError(f"duplicate cabin_id: {cabin.cabin_id}")
        cabins[cabin.cabin_id] = cabin
    if not cabins:
        raise InputError("cabin manifest is empty")
    return cabins


def load_configs(path: Path) -> list[LinkConfigVersion]:
    doc = read_json(path)
    if isinstance(doc, list):
        rows = doc
    elif isinstance(doc, dict):
        rows = doc.get("configs") or doc.get("versions") or doc.get("link_configs")
        if rows is None:
            if "config_version" in doc and "token_refill_rate" in doc:
                rows = [doc]
            else:
                raise InputError(f"link config has no configs list: {path}")
    else:
        raise InputError(f"unsupported link config: {path}")
    configs = [LinkConfigVersion.from_dict(row) for row in rows if isinstance(row, dict)]
    if not configs:
        raise InputError("link config list is empty")
    configs.sort(key=lambda item: item.effective_at)
    versions = [item.config_version for item in configs]
    if len(set(versions)) != len(versions):
        raise InputError(f"duplicate config_version: {versions}")
    if configs[0].effective_at > Decimal("0"):
        raise InputError("first link config must be effective at logical time 0")
    for earlier, later in zip(configs, configs[1:]):
        if later.effective_at <= earlier.effective_at:
            raise InputError("config effective times must be strictly increasing")
        if earlier.window_seconds != later.window_seconds:
            raise InputError("window_seconds must remain stable across versions")
    return configs


def load_raw_events(path: Path) -> list[dict[str, Any]]:
    if path.suffix.lower() == ".jsonl":
        return read_jsonl(path)
    doc = read_json(path)
    if isinstance(doc, list):
        return [row for row in doc if isinstance(row, dict)]
    if isinstance(doc, dict):
        rows = doc.get("events") or doc.get("records") or doc.get("items")
        if isinstance(rows, list):
            return [row for row in rows if isinstance(row, dict)]
    raise InputError(f"unsupported event sequence: {path}")


def _parse_decimal_field(row: dict[str, Any], field: str) -> tuple[Decimal | None, str | None]:
    if field not in row or row[field] is None or row[field] == "":
        return None, f"missing_{field}"
    try:
        value = D(row[field])
    except (InvalidOperation, ValueError, TypeError):
        return None, f"invalid_{field}"
    if not value.is_finite():
        return None, f"invalid_{field}"
    return value, None


def load_inputs(input_dir: str | Path) -> InputBundle:
    directory = Path(input_dir)
    if not directory.is_dir():
        raise InputError(f"input directory not found: {directory}")

    cabin_path = _first_existing(directory, ["cabins.json", "cabin_manifest.json", "cabins.yaml.json"])
    config_path = _first_existing(directory, ["link_config.json", "link_configs.json", "link.json"])
    event_path = _first_existing(
        directory,
        ["events.jsonl", "events.json", "event_sequence.jsonl", "event_events.json"],
    )
    if cabin_path is None:
        raise InputError("missing cabins.json")
    if config_path is None:
        raise InputError("missing link_config.json")
    if event_path is None:
        raise InputError("missing events.jsonl or events.json")

    cabins = load_cabins(cabin_path)
    configs = load_configs(config_path)
    raw_events = load_raw_events(event_path)

    rejections: list[Rejection] = []
    accepted: list[CargoEvent] = []
    received_distribution: dict[str, int] = {}
    accepted_distribution: dict[str, int] = {}
    priority_distribution: dict[str, int] = {}
    seen_sequences: set[int] = set()
    last_collected_at: Decimal | None = None

    for index, row in enumerate(raw_events):
        cabin_id = str(row.get("cabin_id") or row.get("cabin") or "").strip() or None
        if cabin_id:
            received_distribution[cabin_id] = received_distribution.get(cabin_id, 0) + 1
        else:
            received_distribution["__MISSING_CABIN__"] = (
                received_distribution.get("__MISSING_CABIN__", 0) + 1
            )

        event_id = str(row.get("event_id") or row.get("id") or "").strip()
        sequence_raw = row.get("sequence_no", row.get("seq", row.get("sequence")))
        sequence_no: int | None = None
        sequence_error: str | None = None
        if isinstance(sequence_raw, bool) or sequence_raw is None:
            sequence_error = "missing_sequence_no"
        else:
            try:
                sequence_value = int(sequence_raw)
                if str(sequence_raw).strip() != str(sequence_value) and not isinstance(sequence_raw, int):
                    sequence_error = "invalid_sequence_no"
                else:
                    sequence_no = sequence_value
            except (TypeError, ValueError):
                sequence_error = "invalid_sequence_no"

        reasons: list[str] = []
        if not event_id:
            event_id = f"EVT-INPUT-{index + 1:04d}"
            reasons.append("missing_event_id")

        cargo_key = str(row.get("cargo_key") or row.get("business_key") or row.get("cargo_business_key") or "").strip()
        if not cargo_key:
            reasons.append("missing_cargo_key")

        if not cabin_id:
            reasons.append("missing_cabin_id")
        elif cabin_id not in cabins:
            reasons.append(f"unknown_cabin:{cabin_id}")

        collected_at, collected_error = _parse_decimal_field(row, "collected_at")
        if collected_error:
            reasons.append(collected_error)
        sent_at, sent_error = _parse_decimal_field(row, "sent_at")
        if sent_error:
            reasons.append(sent_error)

        priority_raw = row.get("priority", row.get("priority_level", "MEDIUM"))
        priority_text = str(priority_raw).strip().upper()
        priority_rank = PRIORITY_RANK.get(priority_text)
        if priority_rank is None and isinstance(priority_raw, int) and not isinstance(priority_raw, bool):
            priority_rank = {1: 1, 2: 2, 3: 3}.get(int(priority_raw))
        if priority_rank is None:
            reasons.append(f"invalid_priority:{priority_raw}")
            priority_rank = 2
            priority_label = "MEDIUM"
        else:
            priority_label = {1: "HIGH", 2: "MEDIUM", 3: "LOW"}[priority_rank]

        token_cost = configs[0].token_cost_per_event
        if "token_cost" in row and row["token_cost"] not in (None, ""):
            try:
                token_cost = D(row["token_cost"])
                if token_cost <= 0:
                    reasons.append("invalid_token_cost")
            except (InvalidOperation, ValueError, TypeError):
                reasons.append("invalid_token_cost")

        if sequence_error:
            reasons.append(sequence_error)
        elif sequence_no is not None:
            if sequence_no in seen_sequences:
                reasons.append(f"duplicate_sequence_no:{sequence_no}")
            else:
                seen_sequences.add(sequence_no)

        if collected_at is not None:
            if last_collected_at is not None and collected_at < last_collected_at:
                reasons.append(
                    f"logical_time_reversed:{collected_at} < previous_{last_collected_at}"
                )
            last_collected_at = collected_at

        if reasons:
            primary = reasons[0]
            code = primary.split(":", 1)[0]
            rejections.append(
                Rejection(
                    event_id=event_id,
                    sequence_no=sequence_no,
                    cabin_id=cabin_id,
                    input_index=index,
                    reason_code=code,
                    reason="; ".join(reasons),
                    reasons=reasons,
                    raw=row,
                )
            )
            continue

        assert collected_at is not None and sent_at is not None and sequence_no is not None
        event = CargoEvent(
            event_id=event_id,
            cargo_key=cargo_key,
            cabin_id=cabin_id or "",
            sequence_no=sequence_no,
            collected_at=collected_at,
            sent_at=sent_at,
            priority=priority_label,
            priority_rank=priority_rank,
            input_index=index,
            token_cost=token_cost,
            clock_skew=collected_at > sent_at,
            raw=row,
        )
        accepted.append(event)
        accepted_distribution[event.cabin_id] = accepted_distribution.get(event.cabin_id, 0) + 1
        priority_distribution[event.priority] = priority_distribution.get(event.priority, 0) + 1

    file_hashes = {
        path.name: sha256_file(path)
        for path in (cabin_path, config_path, event_path)
    }
    return InputBundle(
        input_dir=directory,
        cabins=cabins,
        configs=configs,
        events=accepted,
        rejections=rejections,
        raw_event_count=len(raw_events),
        cabin_distribution_received=dict(sorted(received_distribution.items())),
        cabin_distribution_accepted=dict(sorted(accepted_distribution.items())),
        priority_distribution_accepted=dict(sorted(priority_distribution.items())),
        file_hashes=file_hashes,
    )


def load_truth(input_dir: str | Path) -> dict[str, Any] | None:
    path = Path(input_dir) / "ground_truth.json"
    if path.is_file():
        return read_json(path)
    return None
