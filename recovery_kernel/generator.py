from __future__ import annotations

import json
import os
import random
import shutil
import sqlite3
import tempfile
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Iterable

from .db import (
    TABLE_SPECS,
    all_table_stats,
    committed_play_events_between,
    connect,
    diff_page_maps,
    event_summary,
    read_page_map,
    remove_sidecars,
    sha256_file,
    write_csv,
    write_json,
    write_jsonl,
)
from .wal import (
    RECORD_HEADER_PREFIX,
    SEGMENT_HEADER_SIZE,
    begin_record,
    commit_record,
    page_record,
    parse_wal_directory,
    rollback_record,
    write_segments,
)


PAGE_SIZE = 4096
PAGE_LIMIT = 256
RECORDS_PER_SEGMENT = 10
BASE_EPOCH = datetime(2026, 12, 3, 8, 0, 0, tzinfo=timezone.utc)

TERMINALS = (
    ("T01", "auditory-lab-a", "AUD-2000", "94dB@1kHz", 1),
    ("T02", "auditory-lab-a", "AUD-2000", "94dB@1kHz", 1),
    ("T03", "auditory-lab-a", "AUD-2200", "94dB@1kHz", 1),
    ("T04", "auditory-lab-a", "AUD-2200", "94dB@1kHz", 1),
    ("T05", "auditory-lab-b", "AUD-3000", "114dB@1kHz", 1),
    ("T06", "auditory-lab-b", "AUD-3000", "114dB@1kHz", 1),
    ("T07", "auditory-lab-b", "AUD-3000", "114dB@1kHz", 0),
    ("T08", "auditory-lab-b", "AUD-3200", "114dB@1kHz", 1),
)


@dataclass
class TransactionPlan:
    txn_id: int
    label: str
    begin_time: int
    page_time: int
    commit_time: int | None
    pages: dict[int, bytes]
    sql_ops: list[tuple[str, tuple[Any, ...]]] = field(default_factory=list)
    visible: bool = True
    rollback_time: int | None = None


def tick_to_iso(tick_ms: int) -> str:
    value = BASE_EPOCH + timedelta(milliseconds=tick_ms)
    return value.isoformat(timespec="milliseconds").replace("+00:00", "Z")


def _schema(conn: sqlite3.Connection) -> None:
    conn.executescript(
        """
        CREATE TABLE terminals (
            terminal_id TEXT PRIMARY KEY,
            lab TEXT NOT NULL,
            model TEXT NOT NULL,
            calibration TEXT NOT NULL,
            active INTEGER NOT NULL,
            updated_at TEXT NOT NULL
        );
        CREATE TABLE play_events (
            event_id INTEGER PRIMARY KEY,
            terminal_id TEXT NOT NULL,
            event_type TEXT NOT NULL,
            audio_params TEXT NOT NULL,
            logical_time INTEGER NOT NULL,
            session_id TEXT NOT NULL,
            created_by TEXT NOT NULL
        );
        CREATE INDEX idx_play_events_time
            ON play_events(logical_time, event_id);
        CREATE TABLE audio_measurements (
            measurement_id INTEGER PRIMARY KEY,
            event_id INTEGER NOT NULL,
            terminal_id TEXT NOT NULL,
            spl_db REAL NOT NULL,
            frequency_hz REAL NOT NULL,
            duration_ms INTEGER NOT NULL,
            logical_time INTEGER NOT NULL
        );
        CREATE INDEX idx_audio_measurements_time
            ON audio_measurements(logical_time, measurement_id);
        CREATE TABLE operations (
            operation_id INTEGER PRIMARY KEY AUTOINCREMENT,
            op_type TEXT NOT NULL,
            logical_time INTEGER NOT NULL,
            detail TEXT NOT NULL
        );
        """
    )


def _new_database(path: Path) -> sqlite3.Connection:
    conn = sqlite3.connect(path)
    conn.execute("PRAGMA page_size = 4096")
    conn.execute("PRAGMA auto_vacuum = NONE")
    conn.execute("PRAGMA journal_mode = DELETE")
    conn.execute("PRAGMA synchronous = FULL")
    _schema(conn)
    conn.commit()
    return conn


def _audio_params(
    rng: random.Random, event_type: str, event_id: int
) -> dict[str, Any]:
    frequencies = (250.0, 500.0, 1000.0, 2000.0, 4000.0, 8000.0)
    levels = (45.0, 55.0, 65.0, 75.0, 85.0)
    if event_type == "tone":
        stimulus = "pure-tone"
    elif event_type == "noise":
        stimulus = "pink-noise"
    else:
        stimulus = "phoneme-sequence"
    return {
        "channel": "binaural",
        "duration_ms": rng.choice((250, 500, 1000, 2000)),
        "frequency_hz": rng.choice(frequencies),
        "level_db": rng.choice(levels),
        "seed_offset": event_id,
        "stimulus": stimulus,
    }


def _make_event(
    *,
    event_id: int,
    logical_time: int,
    terminal_id: str,
    rng: random.Random,
    session_id: str,
) -> dict[str, Any]:
    event_types = ("tone", "noise", "speech")
    event_type = event_types[(event_id - 1) % len(event_types)]
    params = _audio_params(rng, event_type, event_id)
    return {
        "event_id": event_id,
        "terminal_id": terminal_id,
        "event_type": event_type,
        "audio_params": json.dumps(
            params, ensure_ascii=False, sort_keys=True, separators=(",", ":")
        ),
        "logical_time": logical_time,
        "session_id": session_id,
        "created_by": "experiment-terminal",
    }


def _make_measurement(
    *,
    measurement_id: int,
    event: dict[str, Any],
    rng: random.Random,
) -> dict[str, Any]:
    params = json.loads(str(event["audio_params"]))
    return {
        "measurement_id": measurement_id,
        "event_id": int(event["event_id"]),
        "terminal_id": str(event["terminal_id"]),
        "spl_db": round(float(params["level_db"]) + rng.uniform(-1.5, 1.5), 3),
        "frequency_hz": float(params["frequency_hz"]),
        "duration_ms": int(params["duration_ms"]),
        "logical_time": int(event["logical_time"]) + 250,
    }


def _event_sql(event: dict[str, Any]) -> tuple[str, tuple[Any, ...]]:
    return (
        """
        INSERT INTO play_events
            (event_id, terminal_id, event_type, audio_params,
             logical_time, session_id, created_by)
        VALUES (?, ?, ?, ?, ?, ?, ?)
        """,
        (
            event["event_id"],
            event["terminal_id"],
            event["event_type"],
            event["audio_params"],
            event["logical_time"],
            event["session_id"],
            event["created_by"],
        ),
    )


def _measurement_sql(measurement: dict[str, Any]) -> tuple[str, tuple[Any, ...]]:
    return (
        """
        INSERT INTO audio_measurements
            (measurement_id, event_id, terminal_id, spl_db,
             frequency_hz, duration_ms, logical_time)
        VALUES (?, ?, ?, ?, ?, ?, ?)
        """,
        (
            measurement["measurement_id"],
            measurement["event_id"],
            measurement["terminal_id"],
            measurement["spl_db"],
            measurement["frequency_hz"],
            measurement["duration_ms"],
            measurement["logical_time"],
        ),
    )


def _capture_operations(
    database: Path,
    operations: Iterable[tuple[str, tuple[Any, ...]]],
) -> dict[int, bytes]:
    before = read_page_map(database, PAGE_SIZE)
    conn = connect(database)
    try:
        conn.execute("BEGIN IMMEDIATE")
        for statement, parameters in operations:
            conn.execute(statement, parameters)
        conn.commit()
    finally:
        conn.close()
        remove_sidecars(database)
    after = read_page_map(database, PAGE_SIZE)
    return diff_page_maps(before, after)


def _capture_on_copy(
    working_database: Path,
    operations: Iterable[tuple[str, tuple[Any, ...]]],
    temporary_directory: Path,
    token: str,
) -> dict[int, bytes]:
    temporary = temporary_directory / f"capture-{token}.sqlite3"
    shutil.copyfile(working_database, temporary)
    remove_sidecars(temporary)
    try:
        return _capture_operations(temporary, operations)
    finally:
        if temporary.exists():
            temporary.unlink()
        remove_sidecars(temporary)


def _append_transaction_records(
    records: list[tuple[int, bytes]],
    plan: TransactionPlan,
) -> None:
    records.append(
        (
            plan.begin_time,
            begin_record(plan.txn_id, plan.begin_time, plan.label),
        )
    )
    for page_no in sorted(plan.pages):
        records.append(
            (
                plan.page_time,
                page_record(
                    plan.txn_id,
                    plan.page_time,
                    page_no,
                    PAGE_SIZE,
                    plan.pages[page_no],
                ),
            )
        )
    if plan.commit_time is not None:
        records.append(
            (
                plan.commit_time,
                commit_record(plan.txn_id, plan.commit_time, len(plan.pages)),
            )
        )
    elif plan.rollback_time is not None:
        records.append(
            (
                plan.rollback_time,
                rollback_record(plan.txn_id, plan.rollback_time, "deliberate rollback"),
            )
        )


def _write_base_database(
    path: Path,
    *,
    seed: int,
    base_events: list[dict[str, Any]],
    base_measurements: list[dict[str, Any]],
) -> None:
    if path.exists():
        path.unlink()
    conn = _new_database(path)
    try:
        terminal_rows = []
        for terminal_id, lab, model, calibration, active in TERMINALS:
            terminal_rows.append(
                (
                    terminal_id,
                    lab,
                    model,
                    calibration,
                    active,
                    tick_to_iso(-60000),
                )
            )
        conn.executemany(
            """
            INSERT INTO terminals
                (terminal_id, lab, model, calibration, active, updated_at)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            terminal_rows,
        )
        for event in base_events:
            statement, parameters = _event_sql(event)
            conn.execute(statement, parameters)
        for measurement in base_measurements:
            statement, parameters = _measurement_sql(measurement)
            conn.execute(statement, parameters)
        conn.executemany(
            """
            INSERT INTO operations (op_type, logical_time, detail)
            VALUES (?, ?, ?)
            """,
            [
                ("base_backup", -60000, "initial legal history checkpoint"),
                ("generator_seed", 0, f"seed={seed}"),
            ],
        )
        conn.commit()
        conn.execute("VACUUM")
        conn.commit()
    finally:
        conn.close()
        remove_sidecars(path)


def _copy_working(source: Path, destination: Path) -> None:
    shutil.copyfile(source, destination)
    remove_sidecars(destination)


def _apply_accepted_sql(
    truth_path: Path,
    base_path: Path,
    plans: list[TransactionPlan],
    target_time: int,
) -> None:
    _copy_working(base_path, truth_path)
    conn = connect(truth_path)
    try:
        for plan in plans:
            if not plan.visible or plan.commit_time is None:
                continue
            if plan.commit_time > target_time:
                continue
            if not plan.sql_ops:
                continue
            conn.execute("BEGIN IMMEDIATE")
            for statement, parameters in plan.sql_ops:
                conn.execute(statement, parameters)
            conn.commit()
    finally:
        conn.close()
        remove_sidecars(truth_path)


def _artifact_hashes(root: Path, exclude: set[str]) -> dict[str, str]:
    result: dict[str, str] = {}
    for path in sorted(root.rglob("*")):
        if not path.is_file():
            continue
        relative = path.relative_to(root).as_posix()
        if relative in exclude:
            continue
        result[relative] = sha256_file(path)
    return result


def _export_rows(
    output: Path,
    *,
    events: list[dict[str, Any]],
    measurements: list[dict[str, Any]],
    terminals: list[sqlite3.Row],
) -> None:
    write_jsonl(
        output / "play_events.jsonl",
        (
            {
                **event,
                "logical_time_iso": tick_to_iso(int(event["logical_time"])),
            }
            for event in sorted(
                events, key=lambda item: (item["logical_time"], item["event_id"])
            )
        ),
    )
    write_jsonl(
        output / "audio_measurements.jsonl",
        (
            {
                **measurement,
                "logical_time_iso": tick_to_iso(int(measurement["logical_time"])),
            }
            for measurement in sorted(
                measurements,
                key=lambda item: (
                    item["logical_time"],
                    item["measurement_id"],
                ),
            )
        ),
    )
    write_csv(
        output / "terminal_dim.csv",
        (
            "terminal_id",
            "lab",
            "model",
            "calibration",
            "active",
            "updated_at",
        ),
        (
            tuple(row[column] for column in row.keys())
            for row in terminals
        ),
    )


def generate_scenario(
    output: str | os.PathLike[str],
    *,
    seed: int = 20261203,
    force: bool = False,
) -> dict[str, Any]:
    destination = Path(output).resolve()
    if destination.exists():
        if not force:
            if any(destination.iterdir()):
                raise FileExistsError(
                    f"{destination} is not empty; use --force to replace it"
                )
        else:
            shutil.rmtree(destination)
    destination.mkdir(parents=True, exist_ok=True)
    (destination / "wal").mkdir()

    rng = random.Random(seed)
    base_events: list[dict[str, Any]] = []
    base_measurements: list[dict[str, Any]] = []
    all_events: list[dict[str, Any]] = []
    all_measurements: list[dict[str, Any]] = []

    for index in range(18):
        event_id = index + 1
        logical_time = -60000 + index * 3000
        event = _make_event(
            event_id=event_id,
            logical_time=logical_time,
            terminal_id=TERMINALS[index % len(TERMINALS)][0],
            rng=rng,
            session_id="S-20261203-base",
        )
        measurement = _make_measurement(
            measurement_id=event_id,
            event=event,
            rng=rng,
        )
        base_events.append(event)
        base_measurements.append(measurement)
        all_events.append(event)
        all_measurements.append(measurement)

    base_path = destination / "base_backup.sqlite3"
    _write_base_database(
        base_path,
        seed=seed,
        base_events=base_events,
        base_measurements=base_measurements,
    )

    delete_time = 12000
    target_time = 18000
    delete_commit_time = 24000

    working_path = destination / ".working.sqlite3"
    _copy_working(base_path, working_path)
    plans: list[TransactionPlan] = []
    records: list[tuple[int, bytes]] = []
    next_event_id = 19
    next_measurement_id = 19
    next_txn_id = 1

    with tempfile.TemporaryDirectory(prefix=".generator-", dir=destination) as temp_name:
        temporary_directory = Path(temp_name)

        def accept_event_transaction(
            *,
            label: str,
            begin_time: int,
            page_time: int,
            commit_time: int,
            event_time: int,
            terminal_id: str,
        ) -> TransactionPlan:
            nonlocal next_event_id, next_measurement_id, next_txn_id
            event = _make_event(
                event_id=next_event_id,
                logical_time=event_time,
                terminal_id=terminal_id,
                rng=rng,
                session_id=f"S-20261203-wal-{next_event_id:03d}",
            )
            measurement = _make_measurement(
                measurement_id=next_measurement_id,
                event=event,
                rng=rng,
            )
            sql_ops = [_event_sql(event), _measurement_sql(measurement)]
            pages = _capture_operations(working_path, sql_ops)
            plan = TransactionPlan(
                txn_id=next_txn_id,
                label=label,
                begin_time=begin_time,
                page_time=page_time,
                commit_time=commit_time,
                pages=pages,
                sql_ops=sql_ops,
                visible=True,
            )
            plans.append(plan)
            all_events.append(event)
            all_measurements.append(measurement)
            next_event_id += 1
            next_measurement_id += 1
            next_txn_id += 1
            return plan

        for index, event_time in enumerate(range(1000, 12000, 1000)):
            accept_event_transaction(
                label=f"committed playback event {index + 1}",
                begin_time=event_time - 80,
                page_time=event_time - 40,
                commit_time=event_time,
                event_time=event_time,
                terminal_id=TERMINALS[index % len(TERMINALS)][0],
            )

        delete_pages = _capture_on_copy(
            working_path,
            [("DELETE FROM play_events", ())],
            temporary_directory,
            "bulk-delete",
        )
        delete_plan = TransactionPlan(
            txn_id=next_txn_id,
            label="bulk delete play_events (open at recovery target)",
            begin_time=delete_time,
            page_time=delete_time + 500,
            commit_time=delete_commit_time,
            pages=delete_pages,
            visible=False,
        )
        plans.append(delete_plan)
        next_txn_id += 1

        for index, event_time in enumerate((13000, 14000, 15000, 16000, 17000)):
            accept_event_transaction(
                label=f"post-incident committed playback event {index + 1}",
                begin_time=event_time - 80,
                page_time=event_time - 40,
                commit_time=event_time,
                event_time=event_time,
                terminal_id=TERMINALS[(index + 3) % len(TERMINALS)][0],
            )

        update_ops = [
            (
                """
                UPDATE terminals
                SET calibration = ?, active = ?, updated_at = ?
                WHERE terminal_id = ?
                """,
                ("94dB@1kHz-recalibrated", 1, tick_to_iso(15500), "T03"),
            )
        ]
        update_pages = _capture_operations(working_path, update_ops)
        plans.append(
            TransactionPlan(
                txn_id=next_txn_id,
                label="terminal calibration update",
                begin_time=15400,
                page_time=15450,
                commit_time=15500,
                pages=update_pages,
                sql_ops=update_ops,
                visible=True,
            )
        )
        next_txn_id += 1

        rollback_event = _make_event(
            event_id=9001,
            logical_time=16500,
            terminal_id="T06",
            rng=random.Random(seed + 9001),
            session_id="S-20261203-rollback",
        )
        rollback_measurement = _make_measurement(
            measurement_id=9001,
            event=rollback_event,
            rng=random.Random(seed + 9002),
        )
        rollback_ops = [
            _event_sql(rollback_event),
            _measurement_sql(rollback_measurement),
        ]
        rollback_pages = _capture_on_copy(
            working_path,
            rollback_ops,
            temporary_directory,
            "rolled-back",
        )
        plans.append(
            TransactionPlan(
                txn_id=next_txn_id,
                label="rolled-back playback event",
                begin_time=16550,
                page_time=16580,
                commit_time=None,
                rollback_time=16600,
                pages=rollback_pages,
                sql_ops=rollback_ops,
                visible=False,
            )
        )
        next_txn_id += 1

        open_event = _make_event(
            event_id=9002,
            logical_time=17550,
            terminal_id="T02",
            rng=random.Random(seed + 9003),
            session_id="S-20261203-open",
        )
        open_measurement = _make_measurement(
            measurement_id=9002,
            event=open_event,
            rng=random.Random(seed + 9004),
        )
        open_ops = [_event_sql(open_event), _measurement_sql(open_measurement)]
        open_pages = _capture_on_copy(
            working_path,
            open_ops,
            temporary_directory,
            "open-at-target",
        )
        plans.append(
            TransactionPlan(
                txn_id=next_txn_id,
                label="uncommitted event at recovery target",
                begin_time=17400,
                page_time=17500,
                commit_time=22000,
                pages=open_pages,
                sql_ops=open_ops,
                visible=False,
            )
        )
        next_txn_id += 1

        accept_event_transaction(
            label="playback event exactly at target",
            begin_time=17800,
            page_time=17850,
            commit_time=target_time,
            event_time=target_time,
            terminal_id="T05",
        )
        accept_event_transaction(
            label="playback event after target",
            begin_time=18100,
            page_time=18200,
            commit_time=18400,
            event_time=18300,
            terminal_id="T07",
        )
        for index, event_time in enumerate((19000, 20000, 22000, 23000)):
            accept_event_transaction(
                label=f"post-target committed event {index + 1}",
                begin_time=event_time - 100,
                page_time=event_time - 50,
                commit_time=event_time,
                event_time=event_time,
                terminal_id=TERMINALS[(index + 1) % len(TERMINALS)][0],
            )

        for plan in sorted(plans, key=lambda item: item.begin_time):
            _append_transaction_records(records, plan)

        records.sort(key=lambda item: item[0])
        write_segments(
            (record for _time, record in records),
            destination / "wal",
            RECORDS_PER_SEGMENT,
            created_epoch=int(BASE_EPOCH.timestamp()),
        )

        initial_catalog = parse_wal_directory(
            destination / "wal",
            base_page_size=PAGE_SIZE,
            page_limit=PAGE_LIMIT,
        )
        post_target_segments = [
            segment
            for segment in initial_catalog.usable_segments
            if segment.records
            and min(record.logical_time for record in segment.records) > target_time
        ]
        if len(post_target_segments) < 3:
            raise RuntimeError("fixture does not have enough post-target WAL segments")

        corrupt_segment = post_target_segments[1]
        truncate_segment = post_target_segments[2]

        corrupt_path = corrupt_segment.path
        corrupt_bytes = bytearray(corrupt_path.read_bytes())
        first_record = corrupt_segment.records[0]
        checksum_offset = (
            SEGMENT_HEADER_SIZE
            + first_record.offset
            + RECORD_HEADER_PREFIX.size
        )
        corrupt_bytes[checksum_offset] ^= 0x5A
        corrupt_path.write_bytes(corrupt_bytes)

        truncate_path = truncate_segment.path
        truncate_bytes = truncate_path.read_bytes()
        keep = SEGMENT_HEADER_SIZE + max(
            1, truncate_segment.declared_payload_length // 2
        )
        truncate_path.write_bytes(truncate_bytes[:keep])

    final_catalog = parse_wal_directory(
        destination / "wal",
        base_page_size=PAGE_SIZE,
        page_limit=PAGE_LIMIT,
    )
    write_json(destination / "wal" / "wal_timeline.json", final_catalog.timeline_document())

    truth_target_path = destination / "truth_target.sqlite3"
    _apply_accepted_sql(truth_target_path, base_path, plans, target_time)
    with connect(truth_target_path) as truth_conn:
        expected_tables = all_table_stats(truth_conn)
        terminal_rows = truth_conn.execute(
            """
            SELECT terminal_id, lab, model, calibration, active, updated_at
            FROM terminals ORDER BY terminal_id
            """
        ).fetchall()

    expected_deleted_events = committed_play_events_between(
        truth_target_path, delete_time, target_time
    )
    expected_recovery = {
        "seed": seed,
        "deletion": {
            "logical_time": delete_time,
            "logical_time_iso": tick_to_iso(delete_time),
            "commit_logical_time": delete_commit_time,
            "commit_logical_time_iso": tick_to_iso(delete_commit_time),
        },
        "target": {
            "logical_time": target_time,
            "logical_time_iso": tick_to_iso(target_time),
        },
        "tables": expected_tables,
        "deleted_events": expected_deleted_events,
        "deleted_event_count": len(expected_deleted_events),
    }
    write_json(destination / "expected_recovery.json", expected_recovery)

    _export_rows(
        destination,
        events=all_events,
        measurements=all_measurements,
        terminals=terminal_rows,
    )

    operation_log = {
        "format_version": 1,
        "seed": seed,
        "base_epoch_utc": BASE_EPOCH.isoformat().replace("+00:00", "Z"),
        "base_backup_time": {
            "logical_time": 0,
            "logical_time_iso": tick_to_iso(0),
        },
        "deletion_time": {
            "logical_time": delete_time,
            "logical_time_iso": tick_to_iso(delete_time),
            "operation": "bulk_delete_play_events_begin",
            "txn_id": delete_plan.txn_id,
        },
        "recovery_target_time": {
            "logical_time": target_time,
            "logical_time_iso": tick_to_iso(target_time),
            "operation": "recover_to_last_committed_record_at_or_before",
        },
        "deletion_commit_time": {
            "logical_time": delete_commit_time,
            "logical_time_iso": tick_to_iso(delete_commit_time),
            "operation": "bulk_delete_play_events_commit_after_target",
        },
        "operation_log": [
            {
                "sequence": 1,
                "op_type": "base_backup",
                "logical_time": 0,
                "logical_time_iso": tick_to_iso(0),
                "detail": "base backup created before WAL playback",
            },
            {
                "sequence": 2,
                "op_type": "bulk_delete_begin",
                "logical_time": delete_time,
                "logical_time_iso": tick_to_iso(delete_time),
                "txn_id": delete_plan.txn_id,
                "detail": "bulk DELETE FROM play_events opened",
            },
            {
                "sequence": 3,
                "op_type": "recovery_target",
                "logical_time": target_time,
                "logical_time_iso": tick_to_iso(target_time),
                "detail": "target is after delete start and before delete commit",
            },
            {
                "sequence": 4,
                "op_type": "bulk_delete_commit",
                "logical_time": delete_commit_time,
                "logical_time_iso": tick_to_iso(delete_commit_time),
                "txn_id": delete_plan.txn_id,
                "detail": "delete commit lies beyond target and must not be replayed",
            },
        ],
    }
    write_json(destination / "operation_log.json", operation_log)

    for temporary_name in (".working.sqlite3",):
        temporary_path = destination / temporary_name
        if temporary_path.exists():
            temporary_path.unlink()
        remove_sidecars(temporary_path)

    hashes = _artifact_hashes(
        destination,
        exclude={"manifest.json"},
    )
    manifest = {
        "format_version": 1,
        "seed": seed,
        "base_epoch_utc": BASE_EPOCH.isoformat().replace("+00:00", "Z"),
        "database": {
            "page_size": PAGE_SIZE,
            "page_limit": PAGE_LIMIT,
        },
        "target": expected_recovery["target"],
        "deletion": expected_recovery["deletion"],
        "source_backup": {
            "path": "base_backup.sqlite3",
            "bytes": base_path.stat().st_size,
            "sha256": sha256_file(base_path),
        },
        "wal": {
            "segment_count": len(final_catalog.segments),
            "usable_segment_count": len(final_catalog.usable_segments),
            "record_count": len(final_catalog.timeline),
            "unusable_segments": [
                segment.unusable_entry()
                for segment in final_catalog.unusable_segments
            ],
        },
        "expected": {
            "recovery_path": "expected_recovery.json",
            "deleted_event_count": len(expected_deleted_events),
            "table_counts": {
                spec.name: expected_tables[spec.name]["row_count"]
                for spec in TABLE_SPECS
            },
        },
        "artifacts": hashes,
    }
    write_json(destination / "manifest.json", manifest)
    return manifest
