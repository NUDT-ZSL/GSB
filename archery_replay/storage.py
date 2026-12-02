from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _signature(item: dict[str, Any]) -> dict[str, Any]:
    return {
        "member_id": item["member_id"],
        "action_id": item["action_id"],
        "shot_kind": item["shot_kind"],
        "shot_ordinal": item["shot_ordinal"],
    }


class SnapshotStore:
    def __init__(self, db_path: str | Path):
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self.connection = sqlite3.connect(self.db_path)
        self.connection.row_factory = sqlite3.Row
        self.connection.execute("PRAGMA journal_mode=WAL")
        self.connection.execute("PRAGMA foreign_keys=ON")
        self._init_schema()

    def close(self) -> None:
        self.connection.close()

    def __enter__(self) -> "SnapshotStore":
        return self

    def __exit__(self, exc_type: Any, exc: Any, traceback: Any) -> None:
        self.close()

    def _init_schema(self) -> None:
        con = self.connection
        con.executescript(
            """
            CREATE TABLE IF NOT EXISTS parameter_versions (
                version INTEGER PRIMARY KEY,
                fingerprint TEXT NOT NULL,
                seed INTEGER NOT NULL,
                payload_json TEXT NOT NULL,
                source_files_json TEXT NOT NULL,
                created_at TEXT NOT NULL,
                change_kind TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS snapshot_meta (
                version INTEGER PRIMARY KEY,
                fingerprint TEXT NOT NULL,
                fire_count INTEGER NOT NULL,
                cancel_count INTEGER NOT NULL,
                tie_count INTEGER NOT NULL,
                overflow_record_count INTEGER NOT NULL,
                snapshot_json TEXT NOT NULL,
                replaced_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS firing_snapshots (
                version INTEGER NOT NULL,
                seq INTEGER NOT NULL,
                round INTEGER NOT NULL,
                time INTEGER NOT NULL,
                member_id TEXT NOT NULL,
                action_id TEXT NOT NULL,
                unit_key TEXT NOT NULL,
                shot_ordinal INTEGER NOT NULL,
                shot_kind TEXT NOT NULL,
                action_value INTEGER NOT NULL,
                locked_at INTEGER,
                basis_id TEXT NOT NULL,
                tie_basis_id TEXT,
                overflow_id TEXT,
                source_json TEXT NOT NULL,
                PRIMARY KEY (version, seq)
            );

            CREATE TABLE IF NOT EXISTS interrupt_snapshots (
                version INTEGER NOT NULL,
                seq INTEGER NOT NULL,
                basis_id TEXT NOT NULL,
                event_id TEXT NOT NULL,
                time INTEGER NOT NULL,
                member_id TEXT NOT NULL,
                action_id TEXT NOT NULL,
                state_before TEXT NOT NULL,
                action_value INTEGER NOT NULL,
                remaining_action_value INTEGER NOT NULL,
                outcome TEXT NOT NULL,
                reason TEXT NOT NULL,
                PRIMARY KEY (version, seq)
            );

            CREATE TABLE IF NOT EXISTS queue_snapshots (
                version INTEGER NOT NULL,
                stage TEXT NOT NULL,
                queue_id TEXT NOT NULL,
                seq INTEGER NOT NULL,
                time INTEGER,
                unit_key TEXT NOT NULL,
                member_id TEXT NOT NULL,
                action_id TEXT NOT NULL,
                action_value INTEGER NOT NULL,
                locked_at INTEGER,
                remaining_action_value INTEGER,
                entry_json TEXT NOT NULL,
                PRIMARY KEY (version, stage, queue_id, seq)
            );

            CREATE TABLE IF NOT EXISTS tie_snapshots (
                version INTEGER NOT NULL,
                seq INTEGER NOT NULL,
                basis_id TEXT NOT NULL,
                time INTEGER NOT NULL,
                winner_json TEXT NOT NULL,
                losers_json TEXT NOT NULL,
                candidates_json TEXT NOT NULL,
                decision_basis TEXT NOT NULL,
                PRIMARY KEY (version, seq)
            );

            CREATE TABLE IF NOT EXISTS overflow_snapshots (
                version INTEGER NOT NULL,
                seq INTEGER NOT NULL,
                basis_id TEXT NOT NULL,
                member_id TEXT NOT NULL,
                action_id TEXT NOT NULL,
                declared_at INTEGER NOT NULL,
                before_action_value INTEGER NOT NULL,
                after_action_value INTEGER NOT NULL,
                overflow_threshold INTEGER NOT NULL,
                extra_shot_rights INTEGER NOT NULL,
                fold_count INTEGER NOT NULL,
                record_json TEXT NOT NULL,
                PRIMARY KEY (version, seq)
            );

            CREATE TABLE IF NOT EXISTS diagnostic_snapshots (
                version INTEGER NOT NULL,
                seq INTEGER NOT NULL,
                time INTEGER NOT NULL,
                round INTEGER NOT NULL,
                member_id TEXT NOT NULL,
                action_id TEXT NOT NULL,
                shot_ordinal INTEGER NOT NULL,
                current_action_value INTEGER NOT NULL,
                remaining_action_value INTEGER NOT NULL,
                state TEXT NOT NULL,
                basis_id TEXT NOT NULL,
                note TEXT NOT NULL,
                PRIMARY KEY (version, seq)
            );

            CREATE INDEX IF NOT EXISTS idx_firing_version_round
                ON firing_snapshots(version, round);
            CREATE INDEX IF NOT EXISTS idx_diag_version_time
                ON diagnostic_snapshots(version, time);
            """
        )
        con.commit()

    def save(
        self,
        result: dict[str, Any],
        source_files: Optional[dict[str, str]] = None,
    ) -> dict[str, Any]:
        version = int(result["version"])
        fingerprint = result["fingerprint"]
        previous = self.connection.execute(
            "SELECT fingerprint FROM parameter_versions WHERE version = ?",
            (version,),
        ).fetchone()
        if previous is None:
            change_kind = "新增版本"
        elif previous["fingerprint"] == fingerprint:
            change_kind = "同版本重放，参数未变化；整体替换快照"
        else:
            change_kind = "识别到版本参数变化；整体替换该版本快照"

        con = self.connection
        con.execute(
            """
            INSERT OR REPLACE INTO parameter_versions
            (version, fingerprint, seed, payload_json, source_files_json, created_at, change_kind)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (
                version,
                fingerprint,
                int(result["seed"]),
                _json(result["parameter_version"]["payload"]),
                _json(source_files or {}),
                _now(),
                change_kind,
            ),
        )
        for table in (
            "snapshot_meta",
            "firing_snapshots",
            "interrupt_snapshots",
            "queue_snapshots",
            "tie_snapshots",
            "overflow_snapshots",
            "diagnostic_snapshots",
        ):
            con.execute(f"DELETE FROM {table} WHERE version = ?", (version,))

        summary = result["summary"]
        con.execute(
            """
            INSERT INTO snapshot_meta
            (version, fingerprint, fire_count, cancel_count, tie_count,
             overflow_record_count, snapshot_json, replaced_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                version,
                fingerprint,
                summary["fire_count"],
                summary["cancel_count"],
                summary["tie_count"],
                summary["overflow_record_count"],
                _json(result),
                _now(),
            ),
        )

        for item in result["firing_events"]:
            con.execute(
                """
                INSERT INTO firing_snapshots
                (version, seq, round, time, member_id, action_id, unit_key,
                 shot_ordinal, shot_kind, action_value, locked_at, basis_id,
                 tie_basis_id, overflow_id, source_json)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    version,
                    item["seq"],
                    item["round"],
                    item["time"],
                    item["member_id"],
                    item["action_id"],
                    item["unit_key"],
                    item["shot_ordinal"],
                    item["shot_kind"],
                    item["action_value"],
                    item["locked_at"],
                    item["basis_id"],
                    item["tie_basis_id"],
                    item["overflow_id"],
                    _json(item["source"]),
                ),
            )

        for seq, item in enumerate(result["interrupt_decisions"], start=1):
            con.execute(
                """
                INSERT INTO interrupt_snapshots
                (version, seq, basis_id, event_id, time, member_id, action_id,
                 state_before, action_value, remaining_action_value, outcome, reason)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    version,
                    seq,
                    item["basis_id"],
                    item["event_id"],
                    item["time"],
                    item["member_id"],
                    item["action_id"],
                    item["state_before"],
                    item["action_value"],
                    item["remaining_action_value"],
                    item["outcome"],
                    item["reason"],
                ),
            )

        initial_seq = 0
        for item in result["initial_queue"]:
            initial_seq += 1
            con.execute(
                """
                INSERT INTO queue_snapshots
                (version, stage, queue_id, seq, time, unit_key, member_id,
                 action_id, action_value, locked_at, remaining_action_value, entry_json)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    version,
                    "initial",
                    "INITIAL",
                    initial_seq,
                    None,
                    item["unit_key"],
                    item["member_id"],
                    item["action_id"],
                    item["action_value"],
                    item["locked_at"],
                    item["remaining_action_value"],
                    _json(item),
                ),
            )
        for diff in result["queue_diffs"]:
            for stage in ("before", "after"):
                for seq, item in enumerate(diff[stage], start=1):
                    con.execute(
                        """
                        INSERT INTO queue_snapshots
                        (version, stage, queue_id, seq, time, unit_key, member_id,
                         action_id, action_value, locked_at, remaining_action_value, entry_json)
                        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            version,
                            stage,
                            diff["queue_id"],
                            seq,
                            diff["time"],
                            item["unit_key"],
                            item["member_id"],
                            item["action_id"],
                            item["action_value"],
                            item["locked_at"],
                            item["remaining_action_value"],
                            _json(item),
                        ),
                    )

        for seq, item in enumerate(result["tie_decisions"], start=1):
            con.execute(
                """
                INSERT INTO tie_snapshots
                (version, seq, basis_id, time, winner_json, losers_json,
                 candidates_json, decision_basis)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    version,
                    seq,
                    item["basis_id"],
                    item["time"],
                    _json(item["winner"]),
                    _json(item["losers"]),
                    _json(item["candidates"]),
                    item["basis"],
                ),
            )

        for seq, item in enumerate(result["overflow_records"], start=1):
            con.execute(
                """
                INSERT INTO overflow_snapshots
                (version, seq, basis_id, member_id, action_id, declared_at,
                 before_action_value, after_action_value, overflow_threshold,
                 extra_shot_rights, fold_count, record_json)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    version,
                    seq,
                    item["basis_id"],
                    item["member_id"],
                    item["action_id"],
                    item["declared_at"],
                    item["before_action_value"],
                    item["after_action_value"],
                    item["overflow_threshold"],
                    item["extra_shot_rights"],
                    item["fold_count"],
                    _json(item),
                ),
            )

        for seq, item in enumerate(result["diagnostics"], start=1):
            con.execute(
                """
                INSERT INTO diagnostic_snapshots
                (version, seq, time, round, member_id, action_id, shot_ordinal,
                 current_action_value, remaining_action_value, state, basis_id, note)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    version,
                    seq,
                    item["time"],
                    item["round"],
                    item["member_id"],
                    item["action_id"],
                    item["shot_ordinal"],
                    item["current_action_value"],
                    item["remaining_action_value"],
                    item["state"],
                    item["basis_id"],
                    item["note"],
                ),
            )

        con.commit()
        return {
            "version": version,
            "fingerprint": fingerprint,
            "change_kind": change_kind,
            "replaced": previous is not None,
            "snapshot_replace_policy": "按参数版本号先删除旧快照，再整体写入",
        }

    def load_version(self, version: int) -> Optional[dict[str, Any]]:
        row = self.connection.execute(
            "SELECT snapshot_json FROM snapshot_meta WHERE version = ?",
            (version,),
        ).fetchone()
        if row is None:
            return None
        return json.loads(row["snapshot_json"])

    def version_meta(self) -> list[dict[str, Any]]:
        rows = self.connection.execute(
            """
            SELECT version, fingerprint, seed, created_at, change_kind
            FROM parameter_versions
            ORDER BY version
            """
        ).fetchall()
        return [dict(row) for row in rows]

    def diff_versions(
        self,
        old_version: int,
        new_version: int,
    ) -> dict[str, Any]:
        def firing_by_round(version: int) -> dict[int, list[dict[str, Any]]]:
            rows = self.connection.execute(
                """
                SELECT round, time, member_id, action_id, shot_ordinal,
                       shot_kind, action_value, locked_at
                FROM firing_snapshots
                WHERE version = ?
                ORDER BY round, seq
                """,
                (version,),
            ).fetchall()
            grouped: dict[int, list[dict[str, Any]]] = {}
            for row in rows:
                grouped.setdefault(row["round"], []).append(
                    {
                        "member_id": row["member_id"],
                        "action_id": row["action_id"],
                        "shot_ordinal": row["shot_ordinal"],
                        "shot_kind": row["shot_kind"],
                        "time": row["time"],
                        "action_value": row["action_value"],
                        "locked_at": row["locked_at"],
                    }
                )
            return grouped

        old_rounds = firing_by_round(old_version)
        new_rounds = firing_by_round(new_version)
        changed_rounds: list[dict[str, Any]] = []
        all_rounds = sorted(set(old_rounds) | set(new_rounds))
        for round_no in all_rounds:
            old_items = old_rounds.get(round_no, [])
            new_items = new_rounds.get(round_no, [])
            old_sig = [
                _signature(item) for item in old_items
            ]
            new_sig = [
                _signature(item) for item in new_items
            ]
            if old_sig != new_sig:
                changed_rounds.append(
                    {
                        "round": round_no,
                        "old": old_items,
                        "new": new_items,
                    }
                )

        old_snapshot = self.load_version(old_version)
        new_snapshot = self.load_version(new_version)
        old_cancel = {
            (
                item["member_id"],
                item["action_id"],
                item["time"],
            )
            for item in (old_snapshot["cancellations"] if old_snapshot else [])
        }
        new_cancel = {
            (
                item["member_id"],
                item["action_id"],
                item["time"],
            )
            for item in (new_snapshot["cancellations"] if new_snapshot else [])
        }
        cancel_added = sorted(new_cancel - old_cancel)
        cancel_removed = sorted(old_cancel - new_cancel)

        return {
            "old_version": old_version,
            "new_version": new_version,
            "old_fire_count": sum(len(items) for items in old_rounds.values()),
            "new_fire_count": sum(len(items) for items in new_rounds.values()),
            "changed_round_count": len(changed_rounds),
            "changed_rounds": changed_rounds,
            "cancellation_added": [list(item) for item in cancel_added],
            "cancellation_removed": [list(item) for item in cancel_removed],
            "summary": (
                f"版本 {old_version} -> {new_version}: "
                f"{len(changed_rounds)} 个轮次的出手次序发生变化"
            ),
        }
