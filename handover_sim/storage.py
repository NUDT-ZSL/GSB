"""SQLite 持久化与基于 threading 的多交接单并发批处理。

save_run 把一次交接单模拟报告的关键结果写入本地 SQLite（无需外部数据库服务）。
run_files_threaded 用工作线程并发处理多个交接单文件，每个线程使用独立
sqlite 连接写入同一个库文件（SQLite 自带文件级锁与 busy timeout）。
"""

from __future__ import annotations

import json
import queue
import sqlite3
import threading
from pathlib import Path
from typing import Any

from .model import collect_handover_paths, load_config, load_handover_file
from .planner import run_manifest

SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS runs (
    run_id TEXT PRIMARY KEY,
    batch_id TEXT,
    manifest_id TEXT,
    source_file TEXT,
    title TEXT,
    has_cycle INTEGER,
    rollback_set TEXT,
    report_json TEXT,
    created_at TEXT DEFAULT (datetime('now','localtime'))
);
CREATE TABLE IF NOT EXISTS lock_events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id TEXT,
    time_ms INTEGER,
    txn_id TEXT,
    resource TEXT,
    mode TEXT,
    verdict TEXT,
    opponent_txn TEXT,
    wait_ms INTEGER,
    reason TEXT,
    phase TEXT
);
CREATE TABLE IF NOT EXISTS wait_edges (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id TEXT,
    from_txn TEXT,
    to_txn TEXT,
    resource TEXT,
    since_ms INTEGER,
    until_ms INTEGER,
    wait_ms INTEGER,
    outcome TEXT
);
CREATE TABLE IF NOT EXISTS deadlock_cycles (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id TEXT,
    cycle_id TEXT,
    detected_at_ms INTEGER,
    txns_json TEXT,
    resources_json TEXT,
    edges_json TEXT
);
CREATE TABLE IF NOT EXISTS read_observations (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id TEXT,
    read_id TEXT,
    txn_id TEXT,
    resource TEXT,
    at_ms INTEGER,
    isolation TEXT,
    snapshot_boundary_ms INTEGER,
    snapshot_version INTEGER,
    current_version INTEGER,
    changed INTEGER,
    diff_kind TEXT,
    detail_json TEXT
);
CREATE TABLE IF NOT EXISTS declaration_rejections (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id TEXT,
    manifest_id TEXT,
    txn_id TEXT,
    code TEXT,
    detail TEXT
);
"""


def open_db(db_path: str | Path) -> sqlite3.Connection:
    db_path = Path(db_path)
    db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(db_path), timeout=30)
    conn.execute("PRAGMA busy_timeout = 30000")
    conn.executescript(SCHEMA_SQL)
    conn.commit()
    return conn


def save_run(conn: sqlite3.Connection, report: dict[str, Any], source: str | None = None) -> str:
    manifest_id = str(report.get("manifest_id"))
    run_id = manifest_id
    deadlock = report.get("deadlock", {})
    rollback_set = deadlock.get("rollback_set", [])

    for table in (
        "lock_events",
        "wait_edges",
        "deadlock_cycles",
        "read_observations",
        "declaration_rejections",
        "runs",
    ):
        conn.execute(f"DELETE FROM {table} WHERE run_id = ?", (run_id,))

    conn.execute(
        """INSERT INTO runs
           (run_id, batch_id, manifest_id, source_file, title, has_cycle,
            rollback_set, report_json)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
        (
            run_id,
            report.get("batch_id") or _batch_id_from_source(source),
            manifest_id,
            source,
            report.get("title"),
            1 if deadlock.get("detected") else 0,
            json.dumps(rollback_set, ensure_ascii=False),
            json.dumps(report, ensure_ascii=False),
        ),
    )

    for verdict in report.get("lock_verdicts", []):
        conn.execute(
            """INSERT INTO lock_events
               (run_id, time_ms, txn_id, resource, mode, verdict,
                opponent_txn, wait_ms, reason, phase)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (
                run_id,
                verdict.get("time_ms"),
                verdict.get("txn_id"),
                verdict.get("resource"),
                verdict.get("mode"),
                verdict.get("verdict"),
                verdict.get("opponent_txn"),
                verdict.get("wait_ms"),
                verdict.get("reason"),
                verdict.get("phase"),
            ),
        )

    for edge in report.get("wait_graph", {}).get("edges", []):
        conn.execute(
            """INSERT INTO wait_edges
               (run_id, from_txn, to_txn, resource, since_ms, until_ms,
                wait_ms, outcome)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
            (
                run_id,
                edge.get("from_txn"),
                edge.get("to_txn"),
                edge.get("resource"),
                edge.get("since_ms"),
                edge.get("until_ms"),
                edge.get("wait_ms"),
                edge.get("outcome"),
            ),
        )

    for cycle in deadlock.get("cycles", []):
        conn.execute(
            """INSERT INTO deadlock_cycles
               (run_id, cycle_id, detected_at_ms, txns_json, resources_json, edges_json)
               VALUES (?, ?, ?, ?, ?, ?)""",
            (
                run_id,
                cycle.get("cycle_id"),
                deadlock.get("detected_at_ms"),
                json.dumps(cycle.get("txns", []), ensure_ascii=False),
                json.dumps(cycle.get("resources", []), ensure_ascii=False),
                json.dumps(cycle.get("edges", []), ensure_ascii=False),
            ),
        )

    for observation in report.get("read_observations", []):
        conn.execute(
            """INSERT INTO read_observations
               (run_id, read_id, txn_id, resource, at_ms, isolation,
                snapshot_boundary_ms, snapshot_version, current_version,
                changed, diff_kind, detail_json)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (
                run_id,
                observation.get("read_id"),
                observation.get("txn_id"),
                observation.get("resource"),
                observation.get("at_ms"),
                observation.get("isolation"),
                observation.get("snapshot_boundary_ms"),
                observation.get("snapshot_version"),
                observation.get("current_version"),
                1 if observation.get("changed") else 0,
                observation.get("diff_kind"),
                json.dumps(observation, ensure_ascii=False),
            ),
        )

    for rejection in report.get("validation", {}).get("rejections", []):
        conn.execute(
            """INSERT INTO declaration_rejections
               (run_id, manifest_id, txn_id, code, detail)
               VALUES (?, ?, ?, ?, ?)""",
            (
                run_id,
                rejection.get("manifest_id"),
                rejection.get("txn_id"),
                rejection.get("code"),
                rejection.get("detail"),
            ),
        )

    conn.commit()
    return run_id


def _batch_id_from_source(source: str | None) -> str | None:
    if not source:
        return None
    name = Path(source).name
    return name.replace(".json", "") if name.endswith(".json") else name


def run_files_threaded(
    paths: list[str | Path],
    db_path: str | Path,
    config: dict[str, Any] | None = None,
    max_workers: int = 2,
) -> dict[str, Any]:
    """并发处理多个交接单文件并写入 SQLite。

    返回 reports / errors / file_count / manifest_count / thread_count / db_path。
    批次文件会展开为每张交接单一个任务；每个工作线程独立打开数据库连接，
    结果收集加锁，保证线程安全。
    """
    config = config or load_config()
    db_path = Path(db_path)
    open_db(db_path).close()

    file_paths: list[Path] = []
    for path in paths:
        file_paths.extend(collect_handover_paths(path))

    tasks: list[tuple[str, dict[str, Any]]] = []
    for file_path in file_paths:
        tasks.extend(load_handover_file(file_path))

    task_queue: "queue.Queue[tuple[str, dict[str, Any]] | None]" = queue.Queue()
    for task in tasks:
        task_queue.put(task)
    for _ in range(max_workers):
        task_queue.put(None)

    results_lock = threading.Lock()
    reports: list[dict[str, Any]] = []
    errors: list[dict[str, Any]] = []
    worker_threads: list[threading.Thread] = []

    def worker(worker_index: int) -> None:
        conn = sqlite3.connect(str(db_path), timeout=30)
        conn.execute("PRAGMA busy_timeout = 30000")
        try:
            while True:
                task = task_queue.get()
                try:
                    if task is None:
                        break
                    source, manifest = task
                    report = run_manifest(manifest, config, source=source)
                    save_run(conn, report, source=source)
                    with results_lock:
                        reports.append(report)
                except Exception as exc:
                    with results_lock:
                        errors.append(
                            {
                                "source": source if task is not None else None,
                                "worker": worker_index,
                                "error": f"{type(exc).__name__}: {exc}",
                            }
                        )
                finally:
                    task_queue.task_done()
        finally:
            conn.close()

    for worker_index in range(max_workers):
        thread = threading.Thread(
            target=worker,
            args=(worker_index,),
            name=f"handover-batch-worker-{worker_index + 1}",
            daemon=True,
        )
        thread.start()
        worker_threads.append(thread)

    for thread in worker_threads:
        thread.join()

    reports.sort(key=lambda report: str(report.get("manifest_id")))
    return {
        "reports": reports,
        "errors": errors,
        "file_count": len(file_paths),
        "manifest_count": len(tasks),
        "thread_count": max_workers,
        "db_path": str(db_path),
    }


def write_reports_json(reports: list[dict[str, Any]], output_path: str | Path) -> Path:
    output_path = Path(output_path)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    payload: Any = (
        reports[0]
        if len(reports) == 1
        else {"tool": "handover-sim", "report_count": len(reports), "reports": reports}
    )
    output_path.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    return output_path


def write_report_files(reports: list[dict[str, Any]], output_dir: str | Path) -> list[Path]:
    output_dir = Path(output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)
    written: list[Path] = []
    for report in reports:
        manifest_id = str(report.get("manifest_id"))
        path = output_dir / f"{manifest_id}.report.json"
        path.write_text(
            json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        written.append(path)
    return written
