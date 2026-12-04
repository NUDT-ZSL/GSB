"""Deterministic local sample generator.

The generator uses a fixed ``random.Random`` seed and never contacts the
network.  It writes ordinary JSON/JSONL files that the kernel reads in
read-only mode.
"""

from __future__ import annotations

import random
from pathlib import Path
from typing import Any

from . import (
    EVENTS_SCHEMA,
    FAULTS_SCHEMA,
    MANIFEST_SCHEMA,
    POLICY_SCHEMA,
    TERMINALS_SCHEMA,
)
from .model import Shard, Terminal, sha256_hex, write_json, write_jsonl

DEFAULT_SEED = 20261205
SAMPLE_FILES = (
    "manifest.json",
    "terminals.json",
    "policy.json",
    "events.jsonl",
    "transfer_faults.json",
)

CATEGORIES = ("product_image", "price_tag_template", "display_guide")
CATEGORY_SIZE_RANGE = {
    "product_image": (80_000, 220_000),
    "price_tag_template": (8_000, 26_000),
    "display_guide": (30_000, 90_000),
}

TERMINAL_PROFILES: list[dict[str, Any]] = [
    {"terminal_id": "T01", "name": "上海南京路旗舰店", "urgency_weight": 80, "total_shards": 13, "held_shards": 5, "online": True},
    {"terminal_id": "T02", "name": "北京王府井店", "urgency_weight": 100, "total_shards": 12, "held_shards": 6, "online": True},
    {"terminal_id": "T03", "name": "广州天河城店", "urgency_weight": 60, "total_shards": 15, "held_shards": 5, "online": True},
    {"terminal_id": "T04", "name": "深圳华强北店", "urgency_weight": 100, "total_shards": 13, "held_shards": 4, "online": True},
    {"terminal_id": "T05", "name": "成都春熙路店", "urgency_weight": 50, "total_shards": 12, "held_shards": 5, "online": True},
    {"terminal_id": "T06", "name": "杭州湖滨银泰店", "urgency_weight": 30, "total_shards": 16, "held_shards": 4, "online": True},
    {"terminal_id": "T07", "name": "武汉楚河汉街店", "urgency_weight": 90, "total_shards": 10, "held_shards": 5, "online": False},
]

# (shard_id, [(failed_attempt, outcome), ...]).  An omitted next attempt is
# simulated as a correct digest and therefore a successful repair.
FAULT_SPECS: list[tuple[str, list[tuple[int, str]]]] = [
    ("SH-T02-009", [(1, "digest_mismatch")]),
    ("SH-T02-010", [(1, "digest_mismatch"), (2, "digest_mismatch")]),
    ("SH-T03-010", [(1, "missing")]),
    ("SH-T04-008", [(1, "digest_mismatch")]),
    ("SH-T05-009", [(1, "missing")]),
    ("SH-T06-012", [(1, "digest_mismatch")]),
]


def expected_digest(seed: int, shard_id: str, commit_seq: int, bytes_size: int, category: str) -> str:
    return sha256_hex(
        f"retail-backfill|seed={seed}|shard={shard_id}|seq={commit_seq}|"
        f"bytes={bytes_size}|category={category}"
    )


def _build_sample(seed: int) -> tuple[list[Shard], list[Terminal], dict[str, Any], list[dict[str, Any]], list[dict[str, Any]]]:
    rng = random.Random(seed)
    shards: list[Shard] = []
    terminals: list[Terminal] = []

    for terminal_index, profile in enumerate(TERMINAL_PROFILES):
        terminal_id = profile["terminal_id"]
        total = int(profile["total_shards"])
        held_count = int(profile["held_shards"])
        base_seq = 1000 + terminal_index * 100
        held_ids: list[str] = []

        for index in range(total):
            category = CATEGORIES[(index + terminal_index) % len(CATEGORIES)]
            low, high = CATEGORY_SIZE_RANGE[category]
            bytes_size = rng.randint(low, high)
            commit_seq = base_seq + index
            shard_id = f"SH-{terminal_id}-{index + 1:03d}"
            digest = expected_digest(seed, shard_id, commit_seq, bytes_size, category)
            shards.append(
                Shard(
                    shard_id=shard_id,
                    terminal_id=terminal_id,
                    category=category,
                    bytes=bytes_size,
                    digest=digest,
                    commit_seq=commit_seq,
                )
            )
            if index < held_count:
                held_ids.append(shard_id)

        terminals.append(
            Terminal(
                terminal_id=terminal_id,
                name=str(profile["name"]),
                urgency_weight=int(profile["urgency_weight"]),
                last_commit_seq=base_seq + held_count - 1,
                held_shards=held_ids,
                source_id="CENTRAL",
                online=bool(profile["online"]),
            )
        )

    shard_by_id = {shard.shard_id: shard for shard in shards}
    lag_bytes = sum(
        shard.bytes
        for terminal in terminals
        for shard in shards
        if shard.terminal_id == terminal.terminal_id and shard.commit_seq > terminal.last_commit_seq
    )

    fault_rules: list[dict[str, Any]] = []
    retry_extra_bytes = 0
    for shard_id, attempts in FAULT_SPECS:
        shard = shard_by_id[shard_id]
        retry_extra_bytes += shard.bytes * len(attempts)
        for attempt, outcome in attempts:
            observed = None
            if outcome == "digest_mismatch":
                observed = sha256_hex(f"corrupt-replica|{shard_id}|attempt={attempt}|seed={seed}")
            fault_rules.append(
                {
                    "shard_id": shard_id,
                    "attempt": attempt,
                    "outcome": outcome,
                    "observed_digest": observed,
                }
            )

    initial_budget = max(180_000, int(lag_bytes * 0.24))
    append_amount = max(0, lag_bytes + retry_extra_bytes + 120_000 - initial_budget)

    policy = {
        "schema": POLICY_SCHEMA,
        "read_budget_bytes": initial_budget,
        "batch_bandwidth_bytes": 850_000,
        "backfill_rate_bytes_per_sec": 2_000_000,
        "digest_algorithm": "sha256",
        "digest_hex_length": 64,
        "logical_batch_seconds": 1.0,
        "max_attempts": 5,
        "budget_append_event_amount": append_amount,
        "note": "读取预算按分片字节数折算；带宽上限按单批分片总字节数约束。",
    }

    events = [
        {
            "event_seq": 1,
            "logical_time": 1.0,
            "type": "terminal_online",
            "terminal_id": "T07",
            "message": "武汉楚河汉街店在第一个批次边界完成接入。",
        },
        {
            "event_seq": 2,
            "logical_time": 2.0,
            "type": "budget_append",
            "amount": append_amount,
            "message": "中心源站追加夜间回填读取额度。",
        },
        {
            "event_seq": 3,
            "logical_time": 3.0,
            "type": "terminal_offline",
            "terminal_id": "T05",
            "message": "成都春熙路店链路在批次边界前被巡检标记为掉线。",
        },
        {
            "event_seq": 4,
            "logical_time": 6.0,
            "type": "terminal_online",
            "terminal_id": "T05",
            "message": "成都春熙路店链路恢复，后续批次重新纳入。",
        },
    ]

    return shards, terminals, policy, events, fault_rules


def generate_sample(out_dir: str | Path, seed: int = DEFAULT_SEED) -> Path:
    """Generate the complete demo sample directory and return its path."""
    out_path = Path(out_dir)
    out_path.mkdir(parents=True, exist_ok=True)
    shards, terminals, policy, events, fault_rules = _build_sample(seed)

    manifest = {
        "schema": MANIFEST_SCHEMA,
        "seed": seed,
        "digest_algorithm": policy["digest_algorithm"],
        "digest_hex_length": policy["digest_hex_length"],
        "description": "门店终端分片副本清单；每个 shard_id 在本内核中唯一归属一个终端。",
        "shards": [shard.to_dict() for shard in shards],
    }
    terminals_doc = {
        "schema": TERMINALS_SCHEMA,
        "seed": seed,
        "terminals": [terminal.to_dict() for terminal in terminals],
    }
    faults_doc = {
        "schema": FAULTS_SCHEMA,
        "seed": seed,
        "rules": fault_rules,
    }

    write_json(out_path / "manifest.json", manifest)
    write_json(out_path / "terminals.json", terminals_doc)
    write_json(out_path / "policy.json", policy)
    write_jsonl(out_path / "events.jsonl", events)
    write_json(out_path / "transfer_faults.json", faults_doc)
    write_json(
        out_path / "sample_facts.json",
        {
            "seed": seed,
            "shard_count": len(shards),
            "terminal_count": len(terminals),
            "lag_bytes": sum(
                shard.bytes
                for terminal in terminals
                for shard in shards
                if shard.terminal_id == terminal.terminal_id
                and shard.commit_seq > terminal.last_commit_seq
            ),
            "fault_rule_count": len(fault_rules),
            "files": list(SAMPLE_FILES) + ["sample_facts.json"],
        },
    )
    return out_path


def write_cycle_fixture(out_dir: str | Path) -> Path:
    """Write a minimal two-terminal mutual-source dependency cycle."""
    out_path = Path(out_dir)
    out_path.mkdir(parents=True, exist_ok=True)
    seed = 910910
    shards = [
        Shard("SH-C1-001", "TC1", "product_image", 120_000, expected_digest(seed, "SH-C1-001", 2100, 120_000, "product_image"), 2100),
        Shard("SH-C1-002", "TC1", "price_tag_template", 12_000, expected_digest(seed, "SH-C1-002", 2101, 12_000, "price_tag_template"), 2101),
        Shard("SH-C2-001", "TC2", "display_guide", 45_000, expected_digest(seed, "SH-C2-001", 2200, 45_000, "display_guide"), 2200),
        Shard("SH-C2-002", "TC2", "product_image", 180_000, expected_digest(seed, "SH-C2-002", 2201, 180_000, "product_image"), 2201),
    ]
    terminals = [
        Terminal("TC1", "循环源门店一", 70, 2100, ["SH-C1-001"], source_id="TC2", online=True),
        Terminal("TC2", "循环源门店二", 70, 2199, [], source_id="TC1", online=True),
    ]
    write_json(
        out_path / "manifest.json",
        {"schema": MANIFEST_SCHEMA, "seed": seed, "digest_algorithm": "sha256", "digest_hex_length": 64, "shards": [s.to_dict() for s in shards]},
    )
    write_json(out_path / "terminals.json", {"schema": TERMINALS_SCHEMA, "seed": seed, "terminals": [t.to_dict() for t in terminals]})
    write_json(
        out_path / "policy.json",
        {
            "schema": POLICY_SCHEMA,
            "read_budget_bytes": 10_000_000,
            "batch_bandwidth_bytes": 1_000_000,
            "backfill_rate_bytes_per_sec": 1_000_000,
            "digest_algorithm": "sha256",
            "digest_hex_length": 64,
            "logical_batch_seconds": 1.0,
            "max_attempts": 3,
        },
    )
    write_jsonl(out_path / "events.jsonl", [])
    write_json(out_path / "transfer_faults.json", {"schema": FAULTS_SCHEMA, "seed": seed, "rules": []})
    return out_path
