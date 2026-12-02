from __future__ import annotations

import hashlib
import json
import os
import shutil
import sqlite3
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterable, Sequence


@dataclass(frozen=True)
class TableSpec:
    name: str
    primary_key: str
    columns: tuple[str, ...]


TABLE_SPECS: tuple[TableSpec, ...] = (
    TableSpec(
        "play_events",
        "event_id",
        (
            "event_id",
            "terminal_id",
            "event_type",
            "audio_params",
            "logical_time",
            "session_id",
            "created_by",
        ),
    ),
    TableSpec(
        "audio_measurements",
        "measurement_id",
        (
            "measurement_id",
            "event_id",
            "terminal_id",
            "spl_db",
            "frequency_hz",
            "duration_ms",
            "logical_time",
        ),
    ),
    TableSpec(
        "terminals",
        "terminal_id",
        (
            "terminal_id",
            "lab",
            "model",
            "calibration",
            "active",
            "updated_at",
        ),
    ),
)


def connect(path: str | os.PathLike[str]) -> sqlite3.Connection:
    conn = sqlite3.connect(os.fspath(path))
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


def sha256_file(path: str | os.PathLike[str], chunk_size: int = 1024 * 1024) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        while True:
            chunk = handle.read(chunk_size)
            if not chunk:
                break
            digest.update(chunk)
    return digest.hexdigest()


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def canonical_json(value: Any) -> str:
    return json.dumps(
        value,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    )


def table_stats(conn: sqlite3.Connection, spec: TableSpec) -> dict[str, Any]:
    columns = ", ".join(spec.columns)
    rows = conn.execute(
        f"SELECT {columns} FROM {spec.name} ORDER BY {spec.primary_key}"
    ).fetchall()
    digest = hashlib.sha256()
    for row in rows:
        serialized = canonical_json([row[column] for column in spec.columns]).encode(
            "utf-8"
        )
        digest.update(len(serialized).to_bytes(8, "big"))
        digest.update(serialized)
    return {
        "table": spec.name,
        "row_count": len(rows),
        "checksum": digest.hexdigest(),
    }


def all_table_stats(conn: sqlite3.Connection) -> dict[str, dict[str, Any]]:
    return {spec.name: table_stats(conn, spec) for spec in TABLE_SPECS}


def stats_from_path(path: str | os.PathLike[str]) -> dict[str, dict[str, Any]]:
    with connect(path) as conn:
        return all_table_stats(conn)


def compare_stats(
    actual: dict[str, dict[str, Any]],
    expected: dict[str, dict[str, Any]],
) -> list[dict[str, Any]]:
    comparisons: list[dict[str, Any]] = []
    for spec in TABLE_SPECS:
        table = spec.name
        actual_table = actual.get(table, {})
        expected_table = expected.get(table, {})
        actual_count = int(actual_table.get("row_count", -1))
        expected_count = int(expected_table.get("row_count", -1))
        actual_checksum = str(actual_table.get("checksum", ""))
        expected_checksum = str(expected_table.get("checksum", ""))
        count_match = actual_count == expected_count
        checksum_match = actual_checksum == expected_checksum
        comparisons.append(
            {
                "table": table,
                "actual_row_count": actual_count,
                "expected_row_count": expected_count,
                "row_count_delta": actual_count - expected_count,
                "actual_checksum": actual_checksum,
                "expected_checksum": expected_checksum,
                "checksum_match": checksum_match,
                "row_count_match": count_match,
                "match": count_match and checksum_match,
                "conclusion": (
                    "一致" if count_match and checksum_match else "存在偏差"
                ),
            }
        )
    return comparisons


def read_page_map(path: str | os.PathLike[str], page_size: int) -> dict[int, bytes]:
    data = Path(path).read_bytes()
    if len(data) == 0 or len(data) % page_size:
        raise ValueError(f"database size {len(data)} is not page aligned")
    pages: dict[int, bytes] = {}
    for offset in range(0, len(data), page_size):
        pages[offset // page_size + 1] = data[offset : offset + page_size]
    return pages


def diff_page_maps(
    before: dict[int, bytes], after: dict[int, bytes]
) -> dict[int, bytes]:
    changed: dict[int, bytes] = {}
    for page_no in sorted(after):
        if before.get(page_no) != after[page_no]:
            changed[page_no] = after[page_no]
    return changed


def apply_page_images(
    path: str | os.PathLike[str],
    pages: dict[int, bytes],
    page_size: int,
) -> None:
    if not pages:
        return
    for page_no, image in pages.items():
        if page_no < 1:
            raise ValueError(f"invalid page number {page_no}")
        if len(image) != page_size:
            raise ValueError(
                f"page {page_no} has {len(image)} bytes, expected {page_size}"
            )
    with open(path, "r+b", buffering=0) as handle:
        for page_no in sorted(pages):
            handle.seek((page_no - 1) * page_size)
            handle.write(pages[page_no])
        handle.flush()
        os.fsync(handle.fileno())


def copy_database(source: str | os.PathLike[str], target: str | os.PathLike[str]) -> None:
    shutil.copyfile(source, target)
    for suffix in ("-journal", "-wal", "-shm"):
        sidecar = Path(f"{os.fspath(source)}{suffix}")
        if not sidecar.exists():
            continue
        target_sidecar = Path(f"{os.fspath(target)}{suffix}")
        shutil.copyfile(sidecar, target_sidecar)


def remove_sidecars(path: str | os.PathLike[str]) -> None:
    for suffix in ("-journal", "-wal", "-shm"):
        sidecar = Path(f"{os.fspath(path)}{suffix}")
        if sidecar.exists():
            sidecar.unlink()


def quick_check(path: str | os.PathLike[str]) -> str:
    with connect(path) as conn:
        row = conn.execute("PRAGMA quick_check").fetchone()
        return str(row[0]) if row else "unknown"


def event_summary(event_type: str, audio_params: str) -> str:
    try:
        params = json.loads(audio_params)
    except (TypeError, ValueError):
        return str(event_type)
    stimulus = params.get("stimulus", params.get("tone", "unknown"))
    level = params.get("level_db")
    frequency = params.get("frequency_hz")
    parts = [str(event_type), str(stimulus)]
    if level is not None:
        parts.append(f"{level} dB")
    if frequency is not None:
        parts.append(f"{frequency} Hz")
    return " / ".join(parts)


def committed_play_events_between(
    snapshot_path: str | os.PathLike[str],
    deletion_time: int,
    target_time: int,
) -> list[dict[str, Any]]:
    with connect(snapshot_path) as conn:
        rows = conn.execute(
            """
            SELECT event_id, terminal_id, event_type, audio_params,
                   logical_time, session_id
            FROM play_events
            WHERE logical_time > ? AND logical_time <= ?
            ORDER BY logical_time, event_id
            """,
            (deletion_time, target_time),
        ).fetchall()
    result: list[dict[str, Any]] = []
    for row in rows:
        result.append(
            {
                "event_id": int(row["event_id"]),
                "terminal_id": str(row["terminal_id"]),
                "logical_time": int(row["logical_time"]),
                "event_type": str(row["event_type"]),
                "summary": event_summary(
                    str(row["event_type"]), str(row["audio_params"])
                ),
                "session_id": str(row["session_id"]),
            }
        )
    return result


def write_json(path: str | os.PathLike[str], value: Any) -> None:
    destination = Path(path)
    destination.parent.mkdir(parents=True, exist_ok=True)
    temporary = destination.with_name(f".{destination.name}.tmp")
    temporary.write_text(
        json.dumps(value, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    os.replace(temporary, destination)


def write_jsonl(path: str | os.PathLike[str], rows: Iterable[dict[str, Any]]) -> None:
    destination = Path(path)
    destination.parent.mkdir(parents=True, exist_ok=True)
    temporary = destination.with_name(f".{destination.name}.tmp")
    with temporary.open("w", encoding="utf-8", newline="\n") as handle:
        for row in rows:
            handle.write(canonical_json(row) + "\n")
    os.replace(temporary, destination)


def write_csv(
    path: str | os.PathLike[str],
    columns: Sequence[str],
    rows: Iterable[Sequence[Any]],
) -> None:
    import csv

    destination = Path(path)
    destination.parent.mkdir(parents=True, exist_ok=True)
    temporary = destination.with_name(f".{destination.name}.tmp")
    with temporary.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle, lineterminator="\n")
        writer.writerow(columns)
        writer.writerows(rows)
    os.replace(temporary, destination)
