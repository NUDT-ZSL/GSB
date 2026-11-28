from __future__ import annotations

import csv
import hashlib
import json
import math
import random
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from .config import (
    CSV_FIELDS,
    DATASET_VERSION,
    GENERATED_AT,
    LAST_MODIFIED,
    MANIFEST_FILENAME,
    MANIFEST_VERSION,
    PERIOD_DAYS,
    PERIOD_START,
    SAMPLE_INTERVAL_MINUTES,
    SEED,
    STATIONS,
)
from .representations import (
    compute_etag,
    encode_representation,
    serialize_csv,
    serialize_json,
)


def utc_iso(value: datetime) -> str:
    return value.astimezone(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


def parse_utc(value: str | None, *, default: datetime) -> datetime:
    if value is None or not value.strip():
        return default
    text = value.strip()
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    if len(text) == 10:
        parsed = datetime.fromisoformat(text).replace(tzinfo=timezone.utc)
        return parsed
    parsed = datetime.fromisoformat(text)
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def _optional(
    value: float,
    rng: random.Random,
    missing_rate: float,
    *,
    decimals: int = 3,
) -> float | None:
    if rng.random() < missing_rate:
        return None
    return round(value, decimals)


def _note_for(index: int) -> str | None:
    if index % 113 == 7:
        return "设备校准,完成"
    if index % 127 == 11:
        return '巡检记录: "正常"'
    if index % 131 == 13:
        return "暴雨期间\n采样延迟"
    if index % 137 == 17:
        return None
    return None


def generate_records(
    *,
    seed: int = SEED,
    stations: tuple[str, ...] = STATIONS,
    period_start: datetime = PERIOD_START,
    days: int = PERIOD_DAYS,
    interval_minutes: int = SAMPLE_INTERVAL_MINUTES,
) -> list[dict[str, Any]]:
    if days <= 0 or interval_minutes <= 0:
        raise ValueError("days and interval_minutes must be positive")

    rng = random.Random(seed)
    sample_count = days * 24 * 60 // interval_minutes
    records: list[dict[str, Any]] = []
    forced_missing = {
        5: "cod_mg_l",
        19: "ammonia_n_mg_l",
        23: "ph",
        29: "flow_m3_h",
    }

    for station_index, station_id in enumerate(stations):
        phase = station_index * math.pi / 3.0
        cod_base = 34.0 + station_index * 11.0
        ammonia_base = 3.4 + station_index * 1.1
        ph_base = 7.15 + station_index * 0.12
        flow_base = 1180.0 + station_index * 230.0

        for index in range(sample_count):
            timestamp = period_start + timedelta(minutes=index * interval_minutes)
            hour = index * interval_minutes / 60.0
            cod = cod_base + 7.5 * math.sin(2 * math.pi * hour / 24.0 + phase)
            cod += rng.gauss(0.0, 1.4)
            ammonia = ammonia_base + 1.1 * math.cos(2 * math.pi * hour / 18.0 + phase)
            ammonia += rng.gauss(0.0, 0.25)
            ph = ph_base + 0.28 * math.sin(2 * math.pi * hour / 12.0 + phase)
            ph += rng.gauss(0.0, 0.06)
            flow = flow_base + 190.0 * math.sin(2 * math.pi * (hour - 3) / 24.0 + phase)
            flow += rng.gauss(0.0, 24.0)

            record = {
                "station_id": station_id,
                "timestamp": utc_iso(timestamp),
                "cod_mg_l": _optional(cod, rng, 0.021),
                "ammonia_n_mg_l": _optional(ammonia, rng, 0.024),
                "ph": _optional(min(9.5, max(5.5, ph)), rng, 0.012, decimals=2),
                "flow_m3_h": _optional(max(0.0, flow), rng, 0.018, decimals=2),
                "note": _note_for(index),
            }
            # Guarantee at least one missing value for every measurement field
            # in every station's first day, independent of random draws.
            if index in forced_missing:
                record[forced_missing[index]] = None
            records.append(record)

    return records


def read_records_csv(path: Path) -> list[dict[str, Any]]:
    records: list[dict[str, Any]] = []
    numeric_fields = {
        "cod_mg_l",
        "ammonia_n_mg_l",
        "ph",
        "flow_m3_h",
    }
    with path.open("r", encoding="utf-8", newline="") as handle:
        reader = csv.DictReader(handle)
        if tuple(reader.fieldnames or ()) != CSV_FIELDS:
            raise ValueError(f"unexpected CSV columns in {path}: {reader.fieldnames!r}")
        for row in reader:
            record: dict[str, Any] = {}
            for field in CSV_FIELDS:
                value = row[field]
                if field in numeric_fields:
                    record[field] = float(value) if value != "" else None
                elif field == "note" and value == "":
                    record[field] = None
                else:
                    record[field] = value
            records.append(record)
    return records


@dataclass(frozen=True)
class Dataset:
    data_dir: Path
    manifest: dict[str, Any]
    records: list[dict[str, Any]]

    @property
    def version(self) -> str:
        return self.manifest["dataset_version"]

    @property
    def last_modified(self) -> str:
        return self.manifest["last_modified"]

    @property
    def period(self) -> dict[str, str]:
        return self.manifest["period"]

    @property
    def stations(self) -> list[str]:
        return self.manifest["stations"]

    @property
    def files(self) -> dict[str, dict[str, Any]]:
        return self.manifest["files"]

    def read_file(self, name: str) -> tuple[dict[str, Any], bytes]:
        entry = self.files.get(name)
        if entry is None:
            raise KeyError(name)
        body = (self.data_dir / entry["relative_path"]).read_bytes()
        if len(body) != entry["length"]:
            raise ValueError(
                f"manifest length mismatch for {name}: expected {entry['length']}, "
                f"got {len(body)}"
            )
        return entry, body

    def filter_records(
        self,
        *,
        station_id: str | None,
        start: datetime | None,
        end: datetime | None,
    ) -> list[dict[str, Any]]:
        if station_id is not None and station_id not in self.stations:
            raise KeyError(station_id)
        result: list[dict[str, Any]] = []
        for record in self.records:
            if station_id is not None and record["station_id"] != station_id:
                continue
            timestamp = parse_utc(record["timestamp"], default=PERIOD_START)
            if start is not None and timestamp < start:
                continue
            if end is not None and timestamp > end:
                continue
            result.append(record)
        return result


def _write_manifest_file(
    path: Path,
    *,
    name: str,
    body: bytes,
    media_type: str,
    content_encoding: str,
) -> dict[str, Any]:
    relative_path = name
    path.write_bytes(body)
    return {
        "name": name,
        "relative_path": relative_path,
        "media_type": media_type,
        "content_encoding": content_encoding,
        "version": DATASET_VERSION,
        "length": len(body),
        "sha256": hashlib.sha256(body).hexdigest(),
        "etag": compute_etag(
            body,
            media_type=media_type,
            content_encoding=content_encoding,
            version=DATASET_VERSION,
        ),
        "last_modified": LAST_MODIFIED,
        "url_path": f"/api/files/{name}",
    }


def generate_dataset(
    data_dir: Path,
    *,
    seed: int = SEED,
    stations: tuple[str, ...] = STATIONS,
    period_start: datetime = PERIOD_START,
    days: int = PERIOD_DAYS,
    interval_minutes: int = SAMPLE_INTERVAL_MINUTES,
) -> Dataset:
    data_dir.mkdir(parents=True, exist_ok=True)
    records = generate_records(
        seed=seed,
        stations=stations,
        period_start=period_start,
        days=days,
        interval_minutes=interval_minutes,
    )

    start_text = utc_iso(period_start)
    end_text = utc_iso(
        period_start
        + timedelta(
            minutes=(days * 24 * 60 // interval_minutes - 1) * interval_minutes
        )
    )
    json_query = {
        "station_id": None,
        "start": start_text,
        "end": end_text,
    }
    identity_bodies = {
        "monitoring.csv": (
            "text/csv",
            serialize_csv(records),
        ),
        "monitoring.json": (
            "application/json",
            serialize_json(records, query=json_query),
        ),
    }

    files: dict[str, dict[str, Any]] = {}
    for name, (media_type, body) in identity_bodies.items():
        files[name] = _write_manifest_file(
            data_dir / name,
            name=name,
            body=body,
            media_type=media_type,
            content_encoding="identity",
        )
        gzip_name = f"{name}.gz"
        gzip_body = encode_representation(body, "gzip")
        files[gzip_name] = _write_manifest_file(
            data_dir / gzip_name,
            name=gzip_name,
            body=gzip_body,
            media_type=media_type,
            content_encoding="gzip",
        )

    manifest: dict[str, Any] = {
        "manifest_version": MANIFEST_VERSION,
        "dataset_version": DATASET_VERSION,
        "seed": seed,
        "generated_at": GENERATED_AT,
        "last_modified": LAST_MODIFIED,
        "stations": list(stations),
        "period": {
            "start": start_text,
            "end": end_text,
            "interval_minutes": interval_minutes,
        },
        "record_count": len(records),
        "fields": list(CSV_FIELDS),
        "files": files,
    }
    manifest_path = data_dir / MANIFEST_FILENAME
    manifest_path.write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )

    return Dataset(data_dir=data_dir, manifest=manifest, records=records)


def load_dataset(data_dir: Path) -> Dataset:
    manifest_path = data_dir / MANIFEST_FILENAME
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    csv_entry = manifest["files"].get("monitoring.csv")
    if csv_entry is None:
        raise ValueError("manifest does not contain monitoring.csv")
    records = read_records_csv(data_dir / csv_entry["relative_path"])
    if len(records) != manifest["record_count"]:
        raise ValueError(
            f"manifest record count mismatch: expected {manifest['record_count']}, "
            f"got {len(records)}"
        )
    return Dataset(data_dir=data_dir, manifest=manifest, records=records)


def validate_dataset(data_dir: Path) -> list[str]:
    errors: list[str] = []
    try:
        dataset = load_dataset(data_dir)
    except Exception as exc:
        return [f"failed to load dataset: {exc}"]

    for name, entry in dataset.files.items():
        try:
            body = (data_dir / entry["relative_path"]).read_bytes()
        except OSError as exc:
            errors.append(f"{name}: cannot read file: {exc}")
            continue
        if len(body) != entry["length"]:
            errors.append(
                f"{name}: length {len(body)} != manifest {entry['length']}"
            )
        digest = hashlib.sha256(body).hexdigest()
        if digest != entry["sha256"]:
            errors.append(f"{name}: sha256 mismatch")
        etag = compute_etag(
            body,
            media_type=entry["media_type"],
            content_encoding=entry["content_encoding"],
            version=entry["version"],
        )
        if etag != entry["etag"]:
            errors.append(f"{name}: ETag mismatch")
    return errors
