"""SQLite persistence for verification snapshots.

Every recompute writes a brand-new snapshot version; readers detect a
wholesale replacement by the version change. Each snapshot stores the
per-tick decisions, trigger basis, cooldown suppressions, protection
records, comparison results and the final engine state, so a later run
can resume from the last complete tick instead of replaying history.
"""

from __future__ import annotations

import json
import sqlite3
import time
from typing import Any, Dict, List, Optional, Tuple

from .engine import ReplayResult, ServiceState
from .model import Decision, ProtectionRecord, ScalingPolicy

SCHEMA = """
CREATE TABLE IF NOT EXISTS snapshots (
    version TEXT PRIMARY KEY,
    created_at REAL NOT NULL,
    tick_seconds INTEGER NOT NULL,
    last_complete_tick INTEGER NOT NULL,
    state_json TEXT NOT NULL,
    kind TEXT NOT NULL DEFAULT 'baseline',
    note TEXT
);
CREATE TABLE IF NOT EXISTS decisions (
    version TEXT NOT NULL,
    tick INTEGER NOT NULL,
    service TEXT NOT NULL,
    metric_value REAL NOT NULL,
    metric_inherited INTEGER NOT NULL,
    desired INTEGER NOT NULL,
    before_replicas INTEGER NOT NULL,
    after_replicas INTEGER NOT NULL,
    direction TEXT NOT NULL,
    suppressed INTEGER NOT NULL,
    suppress_reason TEXT,
    protection_applied INTEGER NOT NULL,
    trigger_json TEXT NOT NULL,
    PRIMARY KEY (version, tick, service)
);
CREATE TABLE IF NOT EXISTS protections (
    version TEXT NOT NULL,
    tick INTEGER NOT NULL,
    service TEXT NOT NULL,
    replicas INTEGER NOT NULL,
    min_alive INTEGER NOT NULL,
    protected_ok INTEGER NOT NULL,
    capacity REAL NOT NULL,
    demand REAL NOT NULL,
    capacity_satisfied INTEGER NOT NULL,
    capacity_gap REAL NOT NULL,
    PRIMARY KEY (version, tick, service)
);
CREATE TABLE IF NOT EXISTS service_summary (
    version TEXT NOT NULL,
    service TEXT NOT NULL,
    scale_ups INTEGER NOT NULL,
    scale_downs INTEGER NOT NULL,
    protection_suppressions INTEGER NOT NULL,
    PRIMARY KEY (version, service)
);
CREATE TABLE IF NOT EXISTS comparisons (
    version TEXT NOT NULL,
    kind TEXT NOT NULL,
    result_json TEXT NOT NULL,
    PRIMARY KEY (version, kind)
);
"""


class SnapshotStore:
    def __init__(self, path: str):
        self.conn = sqlite3.connect(path)
        self.conn.executescript(SCHEMA)
        self.conn.commit()

    def close(self) -> None:
        self.conn.close()

    def _next_version(self) -> str:
        row = self.conn.execute(
            "SELECT version FROM snapshots ORDER BY created_at DESC, "
            "version DESC LIMIT 1").fetchone()
        if row is None:
            return "v1"
        try:
            num = int(row[0].lstrip("v")) + 1
        except ValueError:
            num = 1
        return f"v{num}"

    def save_snapshot(self, result: ReplayResult, tick_seconds: int,
                      comparisons: Optional[Dict[str, Any]] = None,
                      kind: str = "baseline", note: str = "") -> str:
        version = self._next_version()
        state_json = json.dumps(
            {svc: st.to_dict() for svc, st in result.final_state.items()},
            sort_keys=True)
        with self.conn:
            self.conn.execute(
                "INSERT INTO snapshots VALUES (?,?,?,?,?,?,?)",
                (version, time.time(), tick_seconds,
                 result.last_complete_tick, state_json, kind, note))
            self.conn.executemany(
                "INSERT INTO decisions VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
                [(version, d.tick, d.service, d.metric_value,
                  int(d.metric_inherited), d.desired, d.before, d.after,
                  d.direction, int(d.suppressed), d.suppress_reason,
                  int(d.protection_applied), json.dumps(d.trigger,
                                                        sort_keys=True))
                 for d in result.decisions])
            self.conn.executemany(
                "INSERT INTO protections VALUES (?,?,?,?,?,?,?,?,?,?)",
                [(version, p.tick, p.service, p.replicas, p.min_alive,
                  int(p.protected_ok), p.capacity, p.demand,
                  int(p.capacity_satisfied), p.capacity_gap)
                 for p in result.protections])
            summary: Dict[str, Dict[str, int]] = {}
            for d in result.decisions:
                slot = summary.setdefault(
                    d.service, {"scale_ups": 0, "scale_downs": 0,
                                "protection_suppressions": 0})
                if not d.suppressed and d.direction == "up":
                    slot["scale_ups"] += 1
                elif not d.suppressed and d.direction == "down":
                    slot["scale_downs"] += 1
                if d.protection_applied:
                    slot["protection_suppressions"] += 1
            self.conn.executemany(
                "INSERT INTO service_summary VALUES (?,?,?,?,?)",
                [(version, svc, s["scale_ups"], s["scale_downs"],
                  s["protection_suppressions"])
                 for svc, s in sorted(summary.items())])
            for kind, payload in (comparisons or {}).items():
                self.conn.execute(
                    "INSERT INTO comparisons VALUES (?,?,?)",
                    (version, kind, json.dumps(payload, sort_keys=True)))
        return version

    def latest(self) -> Optional[Tuple[str, Dict[str, Any]]]:
        row = self.conn.execute(
            "SELECT version, created_at, tick_seconds, last_complete_tick,"
            " state_json, kind, note FROM snapshots ORDER BY created_at"
            " DESC, version DESC LIMIT 1").fetchone()
        if row is None:
            return None
        return row[0], {
            "created_at": row[1],
            "tick_seconds": row[2],
            "last_complete_tick": row[3],
            "state": json.loads(row[4]),
            "kind": row[5],
            "note": row[6],
        }

    def resume_state(self) -> Optional[Tuple[int, Dict[str, ServiceState], str]]:
        """Last complete tick + engine state for continuing the replay.

        Only resumable kinds (baseline/resumed) qualify; after-change
        snapshots belong to the incremental comparison scenario and use
        different policies, so their state must not seed a baseline run.
        """
        row = self.conn.execute(
            "SELECT version, last_complete_tick, state_json FROM snapshots"
            " WHERE kind IN ('baseline','resumed')"
            " ORDER BY created_at DESC, version DESC LIMIT 1").fetchone()
        if row is None:
            return None
        state = {svc: ServiceState.from_dict(st) for svc, st
                 in json.loads(row[2]).items()}
        return row[1], state, row[0]

    def summary(self, version: str) -> List[Dict[str, Any]]:
        rows = self.conn.execute(
            "SELECT service, scale_ups, scale_downs, protection_suppressions"
            " FROM service_summary WHERE version=? ORDER BY service",
            (version,)).fetchall()
        return [{"service": r[0], "scale_ups": r[1], "scale_downs": r[2],
                 "protection_suppressions": r[3]} for r in rows]

    def decision_count(self, version: str) -> int:
        row = self.conn.execute(
            "SELECT COUNT(*) FROM decisions WHERE version=?",
            (version,)).fetchone()
        return int(row[0])

    def load_result(self, version: str) -> ReplayResult:
        """Rebuild a ReplayResult from a persisted snapshot version."""
        result = ReplayResult()
        for r in self.conn.execute(
                "SELECT tick, service, metric_value, metric_inherited,"
                " desired, before_replicas, after_replicas, direction,"
                " suppressed, suppress_reason, protection_applied,"
                " trigger_json FROM decisions WHERE version=?"
                " ORDER BY tick, service", (version,)):
            result.decisions.append(Decision(
                tick=r[0], service=r[1], metric_value=r[2],
                metric_inherited=bool(r[3]), desired=r[4], before=r[5],
                after=r[6], direction=r[7], suppressed=bool(r[8]),
                suppress_reason=r[9], protection_applied=bool(r[10]),
                trigger=json.loads(r[11])))
        for r in self.conn.execute(
                "SELECT tick, service, replicas, min_alive, protected_ok,"
                " capacity, demand, capacity_satisfied, capacity_gap"
                " FROM protections WHERE version=? ORDER BY tick, service",
                (version,)):
            result.protections.append(ProtectionRecord(
                tick=r[0], service=r[1], replicas=r[2], min_alive=r[3],
                protected_ok=bool(r[4]), capacity=r[5], demand=r[6],
                capacity_satisfied=bool(r[7]), capacity_gap=r[8]))
        row = self.conn.execute(
            "SELECT last_complete_tick, state_json FROM snapshots"
            " WHERE version=?", (version,)).fetchone()
        result.last_complete_tick = row[0]
        result.final_state = {svc: ServiceState.from_dict(st) for svc, st
                              in json.loads(row[1]).items()}
        return result
