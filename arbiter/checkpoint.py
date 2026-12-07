"""SQLite 检查点：依赖图、合并状态、提升账目与待处理批次的持久化。"""

from __future__ import annotations

import json
import sqlite3
from typing import Dict, List, Optional, Set, Tuple

from .model import (
    DependencyGraph,
    PromotionVerdict,
    RootCause,
    WeightedChoice,
)
from .scheduler import SchedulerState


SCHEMA = """
CREATE TABLE IF NOT EXISTS meta (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS graph_nodes (
    batch_id TEXT PRIMARY KEY,
    terminal_id TEXT NOT NULL,
    terminal_priority INTEGER NOT NULL,
    upload_seq INTEGER NOT NULL,
    indegree INTEGER NOT NULL,
    predecessors TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS graph_edges (
    edge_id INTEGER PRIMARY KEY,
    src TEXT NOT NULL,
    dst TEXT NOT NULL,
    artifact TEXT NOT NULL,
    producer_version TEXT NOT NULL,
    required_range TEXT NOT NULL,
    satisfies INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS cycles (
    cycle_id INTEGER NOT NULL,
    batch_id TEXT NOT NULL,
    self_loop INTEGER NOT NULL,
    artifacts TEXT NOT NULL,
    entries TEXT NOT NULL,
    PRIMARY KEY (cycle_id, batch_id)
);
CREATE TABLE IF NOT EXISTS merge_log (
    round_index INTEGER PRIMARY KEY,
    batch_id TEXT NOT NULL,
    ready_time INTEGER NOT NULL,
    terminal_priority INTEGER NOT NULL,
    waited_rounds INTEGER NOT NULL,
    score REAL NOT NULL,
    score_parts TEXT NOT NULL,
    completion_time INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS blocked (
    batch_id TEXT NOT NULL,
    artifact TEXT NOT NULL,
    block_type TEXT NOT NULL,
    required_range TEXT NOT NULL,
    detail TEXT NOT NULL,
    candidate_versions TEXT NOT NULL,
    PRIMARY KEY (batch_id, artifact)
);
CREATE TABLE IF NOT EXISTS root_causes (
    batch_id TEXT NOT NULL,
    artifact TEXT NOT NULL,
    block_type TEXT NOT NULL,
    path TEXT NOT NULL,
    path_artifacts TEXT NOT NULL,
    root_node TEXT NOT NULL,
    root_kind TEXT NOT NULL,
    required_range TEXT NOT NULL,
    candidate_versions TEXT NOT NULL,
    PRIMARY KEY (batch_id, artifact)
);
CREATE TABLE IF NOT EXISTS promotions (
    artifact TEXT PRIMARY KEY,
    category TEXT NOT NULL,
    promoted INTEGER NOT NULL,
    rule_id TEXT,
    final_version TEXT NOT NULL,
    unmet_conditions TEXT NOT NULL,
    min_required_version TEXT,
    all_consumers_merged INTEGER NOT NULL,
    has_conflict INTEGER NOT NULL
);
"""


class CheckpointStore:
    """对单个 SQLite 文件的读写封装，供全量运行与断点续算共用。"""

    def __init__(self, db_path: str):
        self.db_path = db_path
        self.conn = sqlite3.connect(db_path)
        self.conn.row_factory = sqlite3.Row
        self.conn.executescript(SCHEMA)
        self.conn.commit()

    def close(self) -> None:
        self.conn.close()

    def __enter__(self) -> "CheckpointStore":
        return self

    def __exit__(self, exc_type, exc, traceback) -> None:
        self.close()

    def reset(self) -> None:
        for table in (
            "meta",
            "graph_nodes",
            "graph_edges",
            "cycles",
            "merge_log",
            "blocked",
            "root_causes",
            "promotions",
        ):
            self.conn.execute(f"DELETE FROM {table}")
        self.conn.commit()

    def set_meta(self, key: str, value: object) -> None:
        self.conn.execute(
            "INSERT OR REPLACE INTO meta(key, value) VALUES(?, ?)",
            (key, json.dumps(value, ensure_ascii=False, sort_keys=True)),
        )
        self.conn.commit()

    def get_meta(self, key: str) -> Optional[object]:
        row = self.conn.execute("SELECT value FROM meta WHERE key = ?", (key,)).fetchone()
        return json.loads(row["value"]) if row else None

    def save_graph(self, graph: DependencyGraph, cyclic_set: Set[str]) -> None:
        self.conn.execute("DELETE FROM graph_nodes")
        self.conn.execute("DELETE FROM graph_edges")
        self.conn.execute("DELETE FROM cycles")
        rows = [
            (
                batch_id,
                manifest.terminal_id,
                manifest.terminal_priority,
                manifest.upload_seq,
                graph.indegree[batch_id],
                json.dumps(sorted(graph.predecessor_set(batch_id))),
            )
            for batch_id, manifest in sorted(graph.batches.items())
        ]
        self.conn.executemany(
            "INSERT INTO graph_nodes VALUES(?, ?, ?, ?, ?, ?)",
            rows,
        )
        self.conn.executemany(
            "INSERT INTO graph_edges(src, dst, artifact, producer_version, required_range, satisfies)"
            " VALUES(?, ?, ?, ?, ?, ?)",
            [
                (
                    edge.src,
                    edge.dst,
                    edge.artifact,
                    str(edge.producer_version),
                    str(edge.required_range),
                    int(edge.satisfies),
                )
                for edge in graph.edges
            ],
        )
        self.set_meta("cyclic_batches", sorted(cyclic_set))
        self.set_meta(
            "duplicate_uploads",
            [
                {
                    "batch_id": item.batch_id,
                    "kept_file": item.kept_file,
                    "discarded_file": item.discarded_file,
                    "kept_seq": item.kept_seq,
                    "discarded_seq": item.discarded_seq,
                }
                for item in graph.duplicates
            ],
        )
        self.set_meta("parse_errors", graph.parse_errors)
        self.conn.commit()

    def save_cycles(self, cycles: List[dict]) -> None:
        for cycle_id, cycle in enumerate(cycles):
            for batch_id in cycle["component"]:
                self.conn.execute(
                    "INSERT INTO cycles VALUES(?, ?, ?, ?, ?)",
                    (
                        cycle_id,
                        batch_id,
                        int(cycle["self_loop"]),
                        json.dumps(cycle["artifacts"]),
                        json.dumps(cycle["entries"], ensure_ascii=False, sort_keys=True),
                    ),
                )
        self.conn.commit()

    def save_scheduler(self, state: SchedulerState, pending: List[str]) -> None:
        self.conn.execute("DELETE FROM merge_log")
        for choice in state.choices:
            self.conn.execute(
                "INSERT INTO merge_log VALUES(?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    choice.round_index,
                    choice.batch_id,
                    choice.ready_time,
                    choice.terminal_priority,
                    choice.waited_rounds,
                    choice.score,
                    json.dumps(choice.score_parts, sort_keys=True),
                    state.completion_time[choice.batch_id],
                ),
            )
        self.set_meta("clock", state.clock)
        self.set_meta("round_index", state.round_index)
        self.set_meta("first_ready_round", dict(sorted(state.first_ready_round.items())))
        self.set_meta("pending_batches", pending)
        self.conn.commit()

    def load_scheduler(self) -> Optional[SchedulerState]:
        row = self.conn.execute("SELECT COUNT(*) AS n FROM merge_log").fetchone()
        if row["n"] == 0:
            return None
        state = SchedulerState()
        for record in self.conn.execute("SELECT * FROM merge_log ORDER BY round_index"):
            state.merged.append(record["batch_id"])
            state.completion_time[record["batch_id"]] = record["completion_time"]
            state.choices.append(
                WeightedChoice(
                    round_index=record["round_index"],
                    batch_id=record["batch_id"],
                    ready_time=record["ready_time"],
                    terminal_priority=record["terminal_priority"],
                    waited_rounds=record["waited_rounds"],
                    score=record["score"],
                    score_parts=json.loads(record["score_parts"]),
                )
            )
        # 权威的逻辑时钟与轮次以 meta 检查点为准（每轮回调都会刷新）。
        state.clock = int(self.get_meta("clock") or state.clock)
        state.round_index = int(self.get_meta("round_index") or state.round_index)
        first_ready = self.get_meta("first_ready_round") or {}
        state.first_ready_round = {key: int(value) for key, value in first_ready.items()}
        return state

    def save_diagnosis(self, diagnosis_report: Dict[str, dict], root_causes: List[RootCause]) -> None:
        self.conn.execute("DELETE FROM blocked")
        self.conn.execute("DELETE FROM root_causes")
        for batch_id in sorted(diagnosis_report):
            for item in diagnosis_report[batch_id]["blocked"]:
                self.conn.execute(
                    "INSERT INTO blocked VALUES(?, ?, ?, ?, ?, ?)",
                    (
                        batch_id,
                        item["artifact"],
                        item["block_type"],
                        item["required_range"],
                        item["detail"],
                        json.dumps(item["candidate_versions"]),
                    ),
                )
        for cause in root_causes:
            self.conn.execute(
                "INSERT INTO root_causes VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    cause.batch_id,
                    cause.artifact,
                    cause.block_type,
                    json.dumps(list(cause.path)),
                    json.dumps(list(cause.path_artifacts)),
                    cause.root_node,
                    cause.root_kind,
                    cause.required_range,
                    json.dumps(list(cause.candidate_versions)),
                ),
            )
        self.conn.commit()

    def save_promotions(self, verdicts: List[PromotionVerdict]) -> None:
        self.conn.execute("DELETE FROM promotions")
        for verdict in verdicts:
            self.conn.execute(
                "INSERT INTO promotions VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    verdict.artifact,
                    verdict.category,
                    int(verdict.promoted),
                    verdict.rule_id,
                    verdict.final_version,
                    json.dumps(list(verdict.unmet_conditions), ensure_ascii=False),
                    verdict.min_required_version,
                    int(verdict.all_consumers_merged),
                    int(verdict.has_conflict),
                ),
            )
        self.conn.commit()

    def load_promotions(self) -> Optional[List[PromotionVerdict]]:
        rows = self.conn.execute("SELECT * FROM promotions ORDER BY artifact").fetchall()
        if not rows:
            return None
        return [
            PromotionVerdict(
                artifact=row["artifact"],
                category=row["category"],
                promoted=bool(row["promoted"]),
                rule_id=row["rule_id"],
                final_version=row["final_version"],
                unmet_conditions=tuple(json.loads(row["unmet_conditions"])),
                min_required_version=row["min_required_version"],
                all_consumers_merged=bool(row["all_consumers_merged"]),
                has_conflict=bool(row["has_conflict"]),
            )
            for row in rows
        ]

    def load_cyclic_set(self) -> Set[str]:
        value = self.get_meta("cyclic_batches")
        return set(value or [])

    def load_pending(self) -> List[str]:
        value = self.get_meta("pending_batches")
        return list(value or [])

    def phase_reached(self) -> Optional[str]:
        return self.get_meta("phase")  # type: ignore[return-value]

    def mark_phase(self, phase: str) -> None:
        self.set_meta("phase", phase)
