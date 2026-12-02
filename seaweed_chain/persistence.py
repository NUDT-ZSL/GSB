"""SQLite persistence for chain metadata, merge progress and read plans.

A single local file database is enough; no external service.  Every merge
operation is checkpointed in ``merge_ops`` and chain nodes are materialized
in ``chain_nodes`` so an interrupted run can resume from disk.
"""

from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


SCHEMA_STATEMENTS = [
    """
    CREATE TABLE IF NOT EXISTS chain_meta (
        id INTEGER PRIMARY KEY CHECK (id = 1),
        run_id TEXT,
        input_fingerprint TEXT,
        seed TEXT,
        write_count INTEGER,
        event_count INTEGER,
        create_count INTEGER,
        max_snapshot_version INTEGER,
        phase TEXT,
        recompute_count INTEGER NOT NULL DEFAULT 0,
        created_at TEXT,
        updated_at TEXT
    )
    """,
    "CREATE TABLE IF NOT EXISTS writes (seq INTEGER PRIMARY KEY, key TEXT, value INTEGER)",
    """
    CREATE TABLE IF NOT EXISTS snapshot_events (
        event_id INTEGER PRIMARY KEY, kind TEXT, version INTEGER, time INTEGER,
        payload_json TEXT
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS snapshots (
        version INTEGER PRIMARY KEY, cutoff INTEGER, event_index INTEGER,
        deleted INTEGER, delete_time INTEGER, reason TEXT
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS blocks (
        block_id TEXT PRIMARY KEY, key TEXT, seq INTEGER, value INTEGER,
        kind TEXT, status TEXT, op_id TEXT, sources_json TEXT
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS refcounts (
        block_id TEXT PRIMARY KEY, live_refs INTEGER, deleted_refs INTEGER,
        latest_ref INTEGER, refcount INTEGER, classification TEXT,
        live_versions_json TEXT, deleted_versions_json TEXT
    )
    """,
    "CREATE TABLE IF NOT EXISTS snapshot_refs (version INTEGER, key TEXT, block_id TEXT, PRIMARY KEY (version, key))",
    """
    CREATE TABLE IF NOT EXISTS chain_nodes (
        node_id TEXT PRIMARY KEY, kind TEXT, version INTEGER, lo INTEGER, hi INTEGER,
        status TEXT, merged_into TEXT, op_id TEXT, entries_json TEXT
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS merge_ops (
        op_id TEXT PRIMARY KEY, kind TEXT, seq_order INTEGER, status TEXT,
        detail_json TEXT, created_at TEXT
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS ownership (
        new_block_id TEXT PRIMARY KEY, op_id TEXT, key TEXT, value INTEGER,
        source_block_ids_json TEXT
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS tombstones (
        tombstone_id TEXT PRIMARY KEY, block_id TEXT, key TEXT, seq INTEGER,
        value INTEGER, reason TEXT, subreason TEXT, op_id TEXT
    )
    """,
    "CREATE TABLE IF NOT EXISTS version_redirects (version INTEGER, key TEXT, block_id TEXT, PRIMARY KEY (version, key))",
    """
    CREATE TABLE IF NOT EXISTS read_plans (
        request_id TEXT PRIMARY KEY, req_key TEXT, target TEXT, status TEXT,
        layers_before INTEGER, blocks_before INTEGER,
        layers_after INTEGER, blocks_after INTEGER,
        path_json TEXT, result_json TEXT, created_at TEXT
    )
    """,
    "CREATE TABLE IF NOT EXISTS checkpoints (key TEXT PRIMARY KEY, value TEXT)",
]


class ChainDB:
    def __init__(self, path: str | Path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(str(self.path))
        self.conn.row_factory = sqlite3.Row
        self.conn.execute("PRAGMA journal_mode=WAL")
        self.conn.execute("PRAGMA synchronous=NORMAL")
        for statement in SCHEMA_STATEMENTS:
            self.conn.execute(statement)
        self.conn.commit()

    def close(self) -> None:
        self.conn.close()

    def __enter__(self) -> "ChainDB":
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        self.close()

    # ---- meta / checkpoints ---------------------------------------------
    def meta_get(self) -> dict[str, Any] | None:
        row = self.conn.execute("SELECT * FROM chain_meta WHERE id=1").fetchone()
        return dict(row) if row else None

    def meta_upsert(self, analysis: dict[str, Any], phase: str, recompute_count: int | None = None) -> None:
        existing = self.meta_get()
        recompute = (existing or {}).get("recompute_count", 0) if recompute_count is None else recompute_count
        now = _now()
        self.conn.execute(
            """
            INSERT INTO chain_meta (id, run_id, input_fingerprint, seed, write_count,
                event_count, create_count, max_snapshot_version, phase,
                recompute_count, created_at, updated_at)
            VALUES (1, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(id) DO UPDATE SET
                run_id=excluded.run_id, input_fingerprint=excluded.input_fingerprint,
                seed=excluded.seed, write_count=excluded.write_count,
                event_count=excluded.event_count, create_count=excluded.create_count,
                max_snapshot_version=excluded.max_snapshot_version, phase=excluded.phase,
                recompute_count=excluded.recompute_count, updated_at=excluded.updated_at
            """,
            (
                f"run-{analysis['fingerprint'][:12]}",
                analysis["fingerprint"],
                str(analysis.get("seed")),
                analysis["write_count"],
                len(analysis["events"]),
                len(analysis["create_versions"]),
                analysis["max_version"],
                phase,
                recompute,
                (existing or {}).get("created_at") or now,
                now,
            ),
        )
        self.conn.commit()

    def set_checkpoint(self, key: str, value: Any) -> None:
        self.conn.execute(
            "INSERT INTO checkpoints(key, value) VALUES(?, ?) "
            "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
            (key, str(value)),
        )
        self.conn.commit()

    def get_checkpoint(self, key: str, default: str | None = None) -> str | None:
        row = self.conn.execute("SELECT value FROM checkpoints WHERE key=?", (key,)).fetchone()
        return row["value"] if row else default

    # ---- analysis materialization ---------------------------------------
    def replace_analysis(self, analysis: dict[str, Any]) -> None:
        cur = self.conn
        for table in (
            "snapshot_refs", "refcounts", "blocks", "snapshots",
            "snapshot_events", "writes",
        ):
            cur.execute(f"DELETE FROM {table}")
        cur.executemany(
            "INSERT INTO writes(seq, key, value) VALUES(?, ?, ?)",
            [(w["seq"], w["key"], w["value"]) for w in analysis["writes"]],
        )
        cur.executemany(
            "INSERT INTO snapshot_events(event_id, kind, version, time, payload_json) "
            "VALUES(?, ?, ?, ?, ?)",
            [
                (
                    event.get("event_id", index),
                    event["kind"],
                    event["version"],
                    event["time"],
                    json.dumps(event, ensure_ascii=False),
                )
                for index, event in enumerate(analysis["events"], start=1)
            ],
        )
        delete_time_by_version = {item["version"]: item["time"] for item in analysis["deletes"]}
        cur.executemany(
            "INSERT INTO snapshots(version, cutoff, event_index, deleted, delete_time, reason) "
            "VALUES(?, ?, ?, ?, ?, ?)",
            [
                (
                    create["version"],
                    create["cutoff"],
                    create["event_index"],
                    1 if create["version"] in set(analysis["deleted_versions"]) else 0,
                    delete_time_by_version.get(create["version"]),
                    create.get("reason", "scheduled"),
                )
                for create in analysis["creates"]
            ],
        )
        cur.executemany(
            "INSERT INTO blocks(block_id, key, seq, value, kind, status, op_id, sources_json) "
            "VALUES(?, ?, ?, ?, ?, ?, ?, ?)",
            [
                (
                    block["block_id"], block["key"], block["seq"], block["value"],
                    block.get("kind", "write"), block.get("status", "active"),
                    block.get("op_id"), json.dumps(block.get("sources", [block["block_id"]])),
                )
                for block in analysis["blocks"].values()
            ],
        )
        cur.executemany(
            "INSERT INTO refcounts(block_id, live_refs, deleted_refs, latest_ref, refcount, "
            "classification, live_versions_json, deleted_versions_json) VALUES(?, ?, ?, ?, ?, ?, ?, ?)",
            [
                (
                    rc["block_id"], rc["live_refs"], rc["deleted_refs"], rc["latest_ref"],
                    rc["refcount"], rc["classification"],
                    json.dumps(rc["live_versions"]), json.dumps(rc["deleted_versions"]),
                )
                for rc in analysis["refcounts"].values()
            ],
        )
        cur.executemany(
            "INSERT OR REPLACE INTO snapshot_refs(version, key, block_id) VALUES(?, ?, ?)",
            [
                (row["version"], row["key"], row["block_id"])
                for row in analysis["snapshot_ref_rows"]
            ],
        )
        self.conn.commit()

    def reset_compaction(self) -> None:
        for table in ("read_plans", "version_redirects", "tombstones", "ownership", "merge_ops", "chain_nodes"):
            self.conn.execute(f"DELETE FROM {table}")
        self.conn.execute("DELETE FROM checkpoints")
        self.conn.commit()

    def init_chain_nodes(self, analysis: dict[str, Any]) -> None:
        nodes = [analysis["head_node"]] + analysis["initial_nodes"]
        self.conn.executemany(
            "INSERT INTO chain_nodes(node_id, kind, version, lo, hi, status, merged_into, op_id, entries_json) "
            "VALUES(?, ?, ?, ?, ?, 'active', NULL, NULL, ?)",
            [
                (
                    node["node_id"], node["kind"], node.get("version"),
                    node["lo"], node["hi"], json.dumps(node["entries"], ensure_ascii=False),
                )
                for node in nodes
            ],
        )
        self.conn.commit()

    # ---- engine state -----------------------------------------------------
    def count_nodes(self) -> int:
        return self.conn.execute("SELECT COUNT(*) AS c FROM chain_nodes").fetchone()["c"]

    def get_active_nodes(self) -> list[dict[str, Any]]:
        rows = self.conn.execute(
            "SELECT * FROM chain_nodes WHERE status='active'"
        ).fetchall()
        nodes = []
        for row in rows:
            node = dict(row)
            node["entries"] = json.loads(node.pop("entries_json"))
            nodes.append(node)
        return nodes

    def get_all_nodes(self) -> list[dict[str, Any]]:
        rows = self.conn.execute("SELECT * FROM chain_nodes ORDER BY lo, node_id").fetchall()
        nodes = []
        for row in rows:
            node = dict(row)
            node["entries"] = json.loads(node.pop("entries_json"))
            nodes.append(node)
        return nodes

    def upsert_node(self, node: dict[str, Any], status: str = "active",
                    merged_into: str | None = None, op_id: str | None = None) -> None:
        self.conn.execute(
            """
            INSERT INTO chain_nodes(node_id, kind, version, lo, hi, status, merged_into, op_id, entries_json)
            VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(node_id) DO UPDATE SET
                kind=excluded.kind, version=excluded.version, lo=excluded.lo, hi=excluded.hi,
                status=excluded.status, merged_into=excluded.merged_into, op_id=excluded.op_id,
                entries_json=excluded.entries_json
            """,
            (
                node["node_id"], node["kind"], node.get("version"), node["lo"], node["hi"],
                status, merged_into, op_id, json.dumps(node["entries"], ensure_ascii=False),
            ),
        )
        self.conn.commit()

    def mark_nodes_merged(self, node_ids: list[str], output_id: str, op_id: str) -> None:
        self.conn.executemany(
            "UPDATE chain_nodes SET status='merged', merged_into=?, op_id=? WHERE node_id=?",
            [(output_id, op_id, node_id) for node_id in node_ids],
        )
        self.conn.commit()

    def op_done(self, op_id: str) -> bool:
        row = self.conn.execute("SELECT 1 FROM merge_ops WHERE op_id=?", (op_id,)).fetchone()
        return row is not None

    def record_op(self, op_id: str, kind: str, seq_order: int, detail: dict[str, Any]) -> None:
        self.conn.execute(
            "INSERT OR REPLACE INTO merge_ops(op_id, kind, seq_order, status, detail_json, created_at) "
            "VALUES(?, ?, ?, 'done', ?, ?)",
            (op_id, kind, seq_order, json.dumps(detail, ensure_ascii=False), _now()),
        )
        self.conn.commit()

    def done_op_ids(self) -> list[str]:
        rows = self.conn.execute("SELECT op_id FROM merge_ops WHERE status='done' ORDER BY seq_order, op_id").fetchall()
        return [row["op_id"] for row in rows]

    def insert_block(self, block: dict[str, Any]) -> None:
        self.conn.execute(
            "INSERT OR REPLACE INTO blocks(block_id, key, seq, value, kind, status, op_id, sources_json) "
            "VALUES(?, ?, ?, ?, ?, ?, ?, ?)",
            (
                block["block_id"], block["key"], block["seq"], block["value"],
                block.get("kind", "merged"), block.get("status", "active"),
                block.get("op_id"), json.dumps(block.get("sources", []), ensure_ascii=False),
            ),
        )

    def set_block_status(self, block_id: str, status: str) -> None:
        self.conn.execute("UPDATE blocks SET status=? WHERE block_id=?", (status, block_id))

    def get_block(self, block_id: str) -> dict[str, Any] | None:
        row = self.conn.execute("SELECT * FROM blocks WHERE block_id=?", (block_id,)).fetchone()
        if row is None:
            return None
        block = dict(row)
        block["sources"] = json.loads(block.pop("sources_json") or "[]")
        return block

    def active_blocks(self) -> dict[str, dict[str, Any]]:
        rows = self.conn.execute("SELECT * FROM blocks WHERE status='active'").fetchall()
        result = {}
        for row in rows:
            block = dict(row)
            block["sources"] = json.loads(block.pop("sources_json") or "[]")
            result[block["block_id"]] = block
        return result

    def all_block_statuses(self) -> dict[str, str]:
        rows = self.conn.execute("SELECT block_id, status FROM blocks").fetchall()
        return {row["block_id"]: row["status"] for row in rows}

    def add_ownership(self, new_block_id: str, op_id: str, key: str, value: int,
                      source_ids: list[str]) -> None:
        self.conn.execute(
            "INSERT OR REPLACE INTO ownership(new_block_id, op_id, key, value, source_block_ids_json) "
            "VALUES(?, ?, ?, ?, ?)",
            (new_block_id, op_id, key, value, json.dumps(source_ids)),
        )

    def ownership_rows(self) -> list[dict[str, Any]]:
        rows = self.conn.execute("SELECT * FROM ownership ORDER BY op_id, new_block_id").fetchall()
        result = []
        for row in rows:
            item = dict(row)
            item["source_block_ids"] = json.loads(item.pop("source_block_ids_json"))
            result.append(item)
        return result

    def add_tombstone(self, tombstone_id: str, block: dict[str, Any], reason: str,
                      subreason: str, op_id: str) -> None:
        self.conn.execute(
            "INSERT OR REPLACE INTO tombstones(tombstone_id, block_id, key, seq, value, "
            "reason, subreason, op_id) VALUES(?, ?, ?, ?, ?, ?, ?, ?)",
            (
                tombstone_id, block["block_id"], block["key"], block["seq"], block["value"],
                reason, subreason, op_id,
            ),
        )

    def tombstone_rows(self) -> list[dict[str, Any]]:
        rows = self.conn.execute("SELECT * FROM tombstones ORDER BY block_id").fetchall()
        return [dict(row) for row in rows]

    def add_redirect(self, version: int, key: str, block_id: str) -> None:
        self.conn.execute(
            "INSERT OR REPLACE INTO version_redirects(version, key, block_id) VALUES(?, ?, ?)",
            (version, key, block_id),
        )

    def redirect_rows(self) -> list[dict[str, Any]]:
        rows = self.conn.execute("SELECT * FROM version_redirects ORDER BY version, key").fetchall()
        return [dict(row) for row in rows]

    def save_read_plan(self, plan: dict[str, Any]) -> None:
        self.conn.execute(
            """
            INSERT OR REPLACE INTO read_plans(request_id, req_key, target, status,
                layers_before, blocks_before, layers_after, blocks_after,
                path_json, result_json, created_at)
            VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                plan["request_id"], plan["key"], str(plan["target"]), plan["status"],
                plan.get("layers_before"), plan.get("blocks_before"),
                plan.get("layers_after"), plan.get("blocks_after"),
                json.dumps(plan.get("pruned_path", {}), ensure_ascii=False),
                json.dumps(plan.get("result", {}), ensure_ascii=False),
                _now(),
            ),
        )
        self.conn.commit()

    def count_read_plans(self) -> int:
        return self.conn.execute("SELECT COUNT(*) AS c FROM read_plans").fetchone()["c"]
