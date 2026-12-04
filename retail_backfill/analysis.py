"""Lag calculation and reviewable holding/lag views."""

from __future__ import annotations

import csv
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .model import InputBundle, Shard, Terminal


@dataclass(frozen=True)
class LagItem:
    shard_id: str
    category: str
    bytes: int
    digest: str
    commit_seq: int
    terminal_last_commit_seq: int
    delta: int

    def to_dict(self) -> dict[str, Any]:
        return {
            "shard_id": self.shard_id,
            "category": self.category,
            "bytes": self.bytes,
            "expected_digest": self.digest,
            "commit_seq": self.commit_seq,
            "terminal_last_commit_seq": self.terminal_last_commit_seq,
            "sequence_delta": self.delta,
        }


@dataclass
class TerminalAnalysis:
    terminal: Terminal
    total_shards: int
    held_count: int
    lag_items: list[LagItem] = field(default_factory=list)
    matrix: dict[str, dict[str, Any]] = field(default_factory=dict)
    lag_ratio: float = 0.0
    level: str = "L0_CLEAR"
    level_rank: int = 0

    @property
    def lag_count(self) -> int:
        return len(self.lag_items)

    @property
    def lag_bytes(self) -> int:
        return sum(item.bytes for item in self.lag_items)

    def priority_key(self) -> tuple[int, int, int, str]:
        # 业务排序：紧迫度权重降序；同权重按落后分片数降序；随后用落后等级和
        # 终端编号保证结果完全确定。
        return (
            -self.terminal.urgency_weight,
            -self.lag_count,
            -self.level_rank,
            self.terminal.terminal_id,
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "terminal_id": self.terminal.terminal_id,
            "terminal_name": self.terminal.name,
            "urgency_weight": self.terminal.urgency_weight,
            "source_id": self.terminal.source_id,
            "initial_online": self.terminal.online,
            "last_commit_seq": self.terminal.last_commit_seq,
            "total_shards": self.total_shards,
            "held_count": self.held_count,
            "lag_count": self.lag_count,
            "lag_bytes": self.lag_bytes,
            "lag_ratio": round(self.lag_ratio, 6),
            "lag_level": self.level,
            "lag_level_rank": self.level_rank,
            "sequence_deltas": [item.delta for item in self.lag_items],
            "lag_shards": [item.to_dict() for item in self.lag_items],
            "matrix": self.matrix,
        }


@dataclass
class Analysis:
    bundle: InputBundle
    terminals: list[TerminalAnalysis]

    def by_id(self, terminal_id: str) -> TerminalAnalysis:
        return next(item for item in self.terminals if item.terminal.terminal_id == terminal_id)

    def ordered(self) -> list[TerminalAnalysis]:
        return sorted(self.terminals, key=lambda item: item.priority_key())

    def lag_shards_all(self) -> list[LagItem]:
        return [item for terminal in self.terminals for item in terminal.lag_items]


def classify_lag_ratio(ratio: float) -> tuple[str, int]:
    if ratio >= 0.75:
        return "L4_CRITICAL", 4
    if ratio >= 0.50:
        return "L3_HIGH", 3
    if ratio >= 0.25:
        return "L2_MEDIUM", 2
    if ratio > 0.0:
        return "L1_LOW", 1
    return "L0_CLEAR", 0


def analyze_bundle(bundle: InputBundle) -> Analysis:
    shards_by_terminal: dict[str, list[Shard]] = {}
    for shard in bundle.shards:
        shards_by_terminal.setdefault(shard.terminal_id, []).append(shard)

    analyses: list[TerminalAnalysis] = []
    for terminal in bundle.terminals:
        terminal_shards = sorted(
            shards_by_terminal.get(terminal.terminal_id, []),
            key=lambda shard: (shard.commit_seq, shard.shard_id),
        )
        lag_items: list[LagItem] = []
        matrix: dict[str, dict[str, Any]] = {}
        for shard in terminal_shards:
            delta = shard.commit_seq - terminal.last_commit_seq
            is_lagging = delta > 0
            matrix[shard.shard_id] = {
                "shard_id": shard.shard_id,
                "category": shard.category,
                "bytes": shard.bytes,
                "expected_digest": shard.digest,
                "shard_commit_seq": shard.commit_seq,
                "terminal_last_commit_seq": terminal.last_commit_seq,
                "sequence_delta": delta,
                "is_lagging": is_lagging,
            }
            if is_lagging:
                lag_items.append(
                    LagItem(
                        shard_id=shard.shard_id,
                        category=shard.category,
                        bytes=shard.bytes,
                        digest=shard.digest,
                        commit_seq=shard.commit_seq,
                        terminal_last_commit_seq=terminal.last_commit_seq,
                        delta=delta,
                    )
                )
        ratio = len(lag_items) / len(terminal_shards) if terminal_shards else 0.0
        level, rank = classify_lag_ratio(ratio)
        analyses.append(
            TerminalAnalysis(
                terminal=terminal,
                total_shards=len(terminal_shards),
                held_count=len(terminal.held_shards),
                lag_items=lag_items,
                matrix=matrix,
                lag_ratio=ratio,
                level=level,
                level_rank=rank,
            )
        )
    return Analysis(bundle=bundle, terminals=analyses)


def build_holding_view(analysis: Analysis) -> dict[str, Any]:
    bundle = analysis.bundle
    return {
        "report": "terminal_holding_view",
        "schema": "retail-backfill-holding-view/v1",
        "seed": bundle.seed,
        "digest_algorithm": bundle.policy.digest_algorithm,
        "terminal_count": len(analysis.terminals),
        "shard_count": len(bundle.shards),
        "index_rule": "shard_id is globally unique and maps to exactly one owning terminal",
        "terminals": [
            {
                **item.to_dict(),
                "held_shard_ids": item.terminal.held_shards,
                "shards": [
                    {
                        "shard_id": shard.shard_id,
                        "category": shard.category,
                        "bytes": shard.bytes,
                        "expected_digest": shard.digest,
                        "commit_seq": shard.commit_seq,
                        "sequence_delta_vs_last": shard.commit_seq - item.terminal.last_commit_seq,
                        "held_by_terminal": shard.shard_id in set(item.terminal.held_shards),
                        "lagging": shard.commit_seq > item.terminal.last_commit_seq,
                    }
                    for shard in sorted(
                        [shard for shard in bundle.shards if shard.terminal_id == item.terminal.terminal_id],
                        key=lambda shard: (shard.commit_seq, shard.shard_id),
                    )
                ],
            }
            for item in sorted(analysis.terminals, key=lambda item: item.terminal.terminal_id)
        ],
    }


def build_lag_report(analysis: Analysis) -> dict[str, Any]:
    ordered = analysis.ordered()
    return {
        "report": "lag_matrix",
        "schema": "retail-backfill-lag-matrix/v1",
        "rule": "lag iff shard.commit_seq > terminal.last_commit_seq, evaluated per shard",
        "level_thresholds": {
            "L4_CRITICAL": "lag_ratio >= 0.75",
            "L3_HIGH": "0.50 <= lag_ratio < 0.75",
            "L2_MEDIUM": "0.25 <= lag_ratio < 0.50",
            "L1_LOW": "0 < lag_ratio < 0.25",
            "L0_CLEAR": "lag_ratio == 0",
        },
        "ordering_rule": "urgency_weight DESC, lag_count DESC, lag_level_rank DESC, terminal_id ASC",
        "priority_order": [item.terminal.terminal_id for item in ordered],
        "terminal_count": len(analysis.terminals),
        "total_lag_shards": sum(item.lag_count for item in analysis.terminals),
        "total_lag_bytes": sum(item.lag_bytes for item in analysis.terminals),
        "terminals": [item.to_dict() for item in ordered],
        "matrix": {item.terminal.terminal_id: item.matrix for item in ordered},
    }


def write_lag_csv(path: Path, analysis: Analysis) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(
            [
                "terminal_id",
                "terminal_name",
                "urgency_weight",
                "lag_level",
                "shard_id",
                "category",
                "bytes",
                "shard_commit_seq",
                "terminal_last_commit_seq",
                "sequence_delta",
                "is_lagging",
                "expected_digest",
            ]
        )
        for item in sorted(analysis.terminals, key=lambda value: value.terminal.terminal_id):
            for shard_id, cell in sorted(item.matrix.items()):
                writer.writerow(
                    [
                        item.terminal.terminal_id,
                        item.terminal.name,
                        item.terminal.urgency_weight,
                        item.level if cell["is_lagging"] else "L0_CLEAR",
                        shard_id,
                        cell["category"],
                        cell["bytes"],
                        cell["shard_commit_seq"],
                        cell["terminal_last_commit_seq"],
                        cell["sequence_delta"],
                        int(cell["is_lagging"]),
                        cell["expected_digest"],
                    ]
                )
