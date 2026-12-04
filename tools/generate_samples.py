#!/usr/bin/env python3
"""Generate the checked-in deterministic sample inputs.

Outputs:
  samples/streams.json, samples/members.json, samples/faults.json,
  samples/config.json                 -- main drill sample set (fixed RNG seed)
  samples/scenarios/overload/...      -- hand-built single-overloaded-member
                                        acceptance fixture (hash placement is
                                        searched so the scenario is guaranteed)
  samples/scenarios/fault/...         -- hand-built member-fault fixture

The generator uses the kernel's own hash only to *choose* five-tuples that
realize the intended scenario; the independent verifier
(tools/verify_acceptance.py) re-derives everything from the frozen JSON with
a separate hash implementation.
"""

from __future__ import annotations

import json
import random
import sys
from pathlib import Path
from typing import Any

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))

from gsb_kernel.hashcore import build_intervals, hash_fields  # noqa: E402
from gsb_kernel.metrics import compute_member_metrics, compute_skew  # noqa: E402
from gsb_kernel.migration import find_minimal_migration  # noqa: E402
from gsb_kernel.models import Member, Stream  # noqa: E402

GENERATOR_SEED = 20261205
HASH_SEED = 20261205
FIXED_TIMESTAMP = "2026-12-05T09:00:00+08:00"


def write_json(path: Path, payload: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    print(f"wrote {path.relative_to(REPO)} ({len(json.dumps(payload))} bytes)")


MAIN_CONFIG: dict[str, Any] = {
    "schema": "gsb-kernel-config/v1",
    "hash_seed": HASH_SEED,
    "hash_algorithm": "fnv1a64-gsb-v1",
    "weight_fixed_scale": 1000,
    "overload_threshold": 0.85,
    "utilization_epsilon": 1e-9,
    "health_legal": ["healthy", "degraded", "down"],
    "health_weight_factor": {"healthy": 1.0, "degraded": 0.5, "down": 0.0},
    "priority_levels": {"1": "high", "2": "medium", "3": "low"},
    "shaping": {
        "period_s": 0.1,
        "periods": 90,
        "substeps": 10,
        "burst_cycle_periods": 10,
        "protected_share_high": 0.4,
        "queue_limit_bytes": 16777216,
        "loss_cap": {"1": 0.01, "2": 0.05, "3": 0.15},
        "token_rate_mbps": {"1": None, "2": None, "3": None},
        "bucket_capacity_bytes": {"1": None, "2": None, "3": None},
    },
    "acceptance": {"high_loss_max": 0.01},
}


MAIN_MEMBERS: list[dict[str, Any]] = [
    {"link_id": "L-01", "name": "聚合链路A-一号", "capacity_mbps": 1000,
     "current_utilization": 0.94, "health": "healthy", "weight": 1},
    {"link_id": "L-02", "name": "聚合链路B-二号", "capacity_mbps": 900,
     "current_utilization": 0.58, "health": "healthy", "weight": 1},
    {"link_id": "L-03", "name": "聚合链路C-三号", "capacity_mbps": 800,
     "current_utilization": 0.41, "health": "healthy", "weight": 1},
    {"link_id": "L-04", "name": "聚合链路D-四号", "capacity_mbps": 700,
     "current_utilization": 0.36, "health": "degraded", "weight": 1},
    {"link_id": "L-05", "name": "聚合链路E-五号", "capacity_mbps": 600,
     "current_utilization": 0.22, "health": "down", "weight": 1},
]

BAD_STREAMS: list[dict[str, Any]] = [
    {
        "stream_id": "S-BAD-001",
        "src_ip": "10.10.1.11", "src_port": 40001,
        "dst_ip": "172.16.2.22",
        "protocol": "UDP", "priority": 2, "bandwidth_mbps": 40,
        "burst": {"frame_size_bytes": 1500, "burst_frames": 8},
        "_note": "故意缺少 dst_port，应触发 E_STREAM_FIVETUPLE_INCOMPLETE",
    },
    {
        "stream_id": "S-BAD-002",
        "src_ip": "10.10.1.12", "src_port": 40002,
        "dst_ip": "172.16.2.23", "dst_port": 9000,
        "protocol": "TCP", "priority": 1, "bandwidth_mbps": -25,
        "burst": {"frame_size_bytes": 1500, "burst_frames": 12},
        "_note": "带宽为负，应触发 E_STREAM_BANDWIDTH_INVALID",
    },
    {
        "stream_id": "S-BAD-003",
        "src_ip": "10.10.1.13", "src_port": 40003,
        "dst_ip": "172.16.2.24", "dst_port": 9001,
        "protocol": "TCP", "priority": 9, "bandwidth_mbps": 60,
        "burst": {"frame_size_bytes": 1500, "burst_frames": 12},
        "_note": "优先级越界，应触发 E_STREAM_PRIORITY_INVALID",
    },
]

BAD_MEMBERS: list[dict[str, Any]] = [
    {"link_id": "L-BAD-01", "name": "非法容量链路", "capacity_mbps": 0,
     "current_utilization": 0.5, "health": "healthy", "weight": 1,
     "_note": "容量非正，应触发 E_MEMBER_CAPACITY_INVALID"},
    {"link_id": "L-BAD-02", "name": "非法健康状态链路", "capacity_mbps": 500,
     "current_utilization": 0.5, "health": "mysterious", "weight": 1,
     "_note": "健康状态非法，应触发 E_MEMBER_HEALTH_INVALID"},
    {"link_id": "L-BAD-03", "name": "非法利用率链路", "capacity_mbps": 500,
     "current_utilization": 1.7, "health": "healthy", "weight": 1,
     "_note": "利用率超出 0..1，应触发 E_MEMBER_UTILIZATION_INVALID"},
]


def to_stream_objects(dicts: list[dict[str, Any]]) -> list[Stream]:
    streams: list[Stream] = []
    for raw in dicts:
        burst = raw["burst"]
        streams.append(
            Stream(
                stream_id=raw["stream_id"],
                src_ip=raw["src_ip"], src_port=int(raw["src_port"]),
                dst_ip=raw["dst_ip"], dst_port=int(raw["dst_port"]),
                protocol=raw["protocol"], priority=int(raw["priority"]),
                bandwidth_mbps=float(raw["bandwidth_mbps"]),
                frame_size_bytes=int(burst["frame_size_bytes"]),
                burst_frames=int(burst["burst_frames"]),
                raw=raw,
            )
        )
    return streams


def to_member_objects(dicts: list[dict[str, Any]]) -> dict[str, Member]:
    return {
        raw["link_id"]: Member(
            link_id=raw["link_id"], capacity_mbps=float(raw["capacity_mbps"]),
            observed_util=float(raw["current_utilization"]),
            health=raw["health"], weight=float(raw.get("weight", 1.0)), raw=raw,
        )
        for raw in dicts
    }


def random_five_tuple(rng: random.Random, index: int) -> dict[str, Any]:
    src_ip = f"10.20.{rng.randint(0, 9)}.{rng.randint(2, 250)}"
    dst_ip = rng.choice([
        f"172.16.{rng.randint(0, 8)}.{rng.randint(2, 250)}",
        f"10.8.{rng.randint(0, 15)}.{rng.randint(2, 250)}",
        f"192.168.{rng.randint(0, 20)}.{rng.randint(2, 250)}",
    ])
    return {
        "src_ip": src_ip,
        "src_port": rng.randint(1024, 65000),
        "dst_ip": dst_ip,
        "dst_port": rng.choice([443, 8443, 5000, 6000, 7000, 8000, 9000, 10080]),
        "protocol": rng.choices(["TCP", "UDP"], weights=[0.6, 0.4])[0],
        "_rng_index": index,
    }


def generate_main_streams() -> list[dict[str, Any]]:
    rng = random.Random(GENERATOR_SEED)
    member_ids = [m["link_id"] for m in MAIN_MEMBERS]
    weights = [float(m["weight"]) for m in MAIN_MEMBERS]
    for attempt in range(1, 20001):
        candidates: list[dict[str, Any]] = []
        for index in range(1, 27):
            five = random_five_tuple(rng, index)
            priority = rng.choices([1, 2, 3], weights=[0.34, 0.40, 0.26])[0]
            if priority == 1:
                bandwidth = float(rng.randint(90, 210))
                frame = rng.choice([1024, 1400, 1500])
                frames = rng.randint(8, 24)
            elif priority == 2:
                bandwidth = float(rng.randint(25, 110))
                frame = rng.choice([512, 1024, 1400, 1500])
                frames = rng.randint(4, 16)
            else:
                bandwidth = float(rng.randint(6, 55))
                frame = rng.choice([256, 512, 1024])
                frames = rng.randint(2, 8)
            candidates.append({
                "stream_id": f"S-2026-{index:03d}",
                "src_ip": five["src_ip"], "src_port": five["src_port"],
                "dst_ip": five["dst_ip"], "dst_port": five["dst_port"],
                "protocol": five["protocol"],
                "priority": priority,
                "bandwidth_mbps": bandwidth,
                "burst": {"frame_size_bytes": frame, "burst_frames": frames},
            })

        streams = to_stream_objects(candidates)
        members = to_member_objects(MAIN_MEMBERS)
        plan = build_intervals(member_ids, weights)
        assignment = {
            s.stream_id: plan.owner(hash_fields(HASH_SEED, **s.hash_kwargs()))
            for s in streams
        }
        metrics = compute_member_metrics(streams, list(members.values()), assignment)
        mmap = {m.link_id: m for m in metrics}
        skew = compute_skew(metrics)

        l01 = mmap["L-01"]
        l02 = mmap["L-02"]
        l05 = mmap["L-05"]
        if not (0.88 <= l01.utilization <= 1.18):
            continue
        if not (4 <= l01.stream_count <= 9):
            continue
        if l02.stream_count < 3 or l05.stream_count < 1:
            continue
        low_targets = [
            lid for lid in ("L-02", "L-03", "L-04")
            if mmap[lid].utilization < l01.utilization and mmap[lid].demand_mbps
            < 0.85 * members[lid].capacity_mbps
        ]
        if len(low_targets) < 2:
            continue
        migration = find_minimal_migration(
            "L-01", streams=streams, members=members, assignment=assignment,
            threshold=0.85, migration_id="generator-check",
            available_link_ids=["L-01", "L-02", "L-03", "L-04"],
        )
        if not migration.feasible or not (1 <= len(migration.moves) <= 4):
            continue

        print(f"main scenario accepted on attempt {attempt}")
        print("  assignment:", skew.distribution)
        for metric in metrics:
            print(f"    {metric.link_id}: demand={metric.demand_mbps:8.2f} "
                  f"util={metric.utilization:.4f} streams={metric.stream_count}")
        print(f"  skew gap={skew.util_gap_max_minus_avg:.4f} count_std={skew.stream_count_std:.3f}")
        print(f"  generator-checked minimal migration: {len(migration.moves)} streams "
              f"-> {[(m.stream_id, m.to_link_id) for m in migration.moves]}")
        return candidates

    raise RuntimeError("未能在预算内生成满足叙事条件的主流样本，请调整生成参数")


def find_tuple_for_owner(
    target_link: str,
    plan,
    seed: int,
    rng: random.Random,
    *,
    protocol: str | None = None,
) -> dict[str, Any]:
    for _ in range(20000):
        five = random_five_tuple(rng, rng.randint(1, 10**6))
        proto = protocol or five["protocol"]
        hash_value = hash_fields(
            seed, proto, five["src_ip"], five["src_port"],
            five["dst_ip"], five["dst_port"],
        )
        if plan.owner(hash_value) == target_link:
            return {
                "src_ip": five["src_ip"], "src_port": five["src_port"],
                "dst_ip": five["dst_ip"], "dst_port": five["dst_port"],
                "protocol": proto,
            }
    raise RuntimeError(f"无法为 {target_link} 找到合适五元组")


def build_overload_scenario() -> None:
    base = REPO / "samples" / "scenarios" / "overload"
    seed = 424242
    member_dicts = [
        {"link_id": "M-A", "capacity_mbps": 100, "current_utilization": 0.90,
         "health": "healthy", "weight": 1},
        {"link_id": "M-B", "capacity_mbps": 100, "current_utilization": 0.20,
         "health": "healthy", "weight": 1},
        {"link_id": "M-C", "capacity_mbps": 100, "current_utilization": 0.15,
         "health": "healthy", "weight": 1},
    ]
    plan = build_intervals(["M-A", "M-B", "M-C"], [1, 1, 1])
    rng = random.Random(77001)
    stream_dicts: list[dict[str, Any]] = []
    seq = 1

    def add(owner: str, priority: int, bandwidth: float, frame: int, frames: int,
            protocol: str = "TCP") -> None:
        nonlocal seq
        five = find_tuple_for_owner(owner, plan, seed, rng, protocol=protocol)
        stream_dicts.append({
            "stream_id": f"OV-{seq:03d}",
            **five,
            "priority": priority,
            "bandwidth_mbps": bandwidth,
            "burst": {"frame_size_bytes": frame, "burst_frames": frames},
        })
        seq += 1

    # M-A: three high-priority 30 Mbps flows -> demand 90 -> util 0.90 > 0.80
    add("M-A", 1, 30, 1000, 4)
    add("M-A", 1, 30, 1000, 4)
    add("M-A", 1, 30, 1000, 4)
    # M-B: medium 10 + low 5 + low 5 -> demand 20
    add("M-B", 2, 10, 1400, 6)
    add("M-B", 3, 5, 512, 3)
    add("M-B", 3, 5, 512, 3)
    # M-C: medium 10 + low 5 -> demand 15
    add("M-C", 2, 10, 1400, 6)
    add("M-C", 3, 5, 512, 3)

    config = {
        "schema": "gsb-kernel-config/v1",
        "hash_seed": seed,
        "overload_threshold": 0.80,
        "utilization_epsilon": 1e-9,
        "health_weight_factor": {"healthy": 1.0, "degraded": 0.5, "down": 0.0},
        "shaping": {
            "period_s": 0.1, "periods": 60, "substeps": 10,
            "burst_cycle_periods": 10, "protected_share_high": 0.4,
            "queue_limit_bytes": 8388608,
            "loss_cap": {"1": 0.02, "2": 0.08, "3": 0.20},
            "token_rate_mbps": {"1": None, "2": None, "3": None},
            "bucket_capacity_bytes": {"1": None, "2": None, "3": None},
        },
        "acceptance": {"high_loss_max": 0.02},
    }
    write_json(base / "config.json", config)
    write_json(base / "members.json", {"members": member_dicts})
    write_json(base / "streams.json", {"streams": stream_dicts})

    # Self-check the frozen scenario with the kernel.
    streams = to_stream_objects(stream_dicts)
    members = to_member_objects(member_dicts)
    assignment = {
        s.stream_id: plan.owner(hash_fields(seed, **s.hash_kwargs())) for s in streams
    }
    metrics = compute_member_metrics(streams, list(members.values()), assignment)
    for metric in metrics:
        print(f"  overload {metric.link_id}: util={metric.utilization:.3f} "
              f"demand={metric.demand_mbps} count={metric.stream_count}")
    migration = find_minimal_migration(
        "M-A", streams=streams, members=members, assignment=assignment,
        threshold=0.80, migration_id="scenario-check",
    )
    assert migration.feasible and len(migration.moves) == 1, (
        f"overload scenario expected min k=1, got {migration.feasible} "
        f"{len(migration.moves)} {migration.reason}"
    )
    print(f"  overload scenario minimal migration = 1 -> {migration.moves[0].to_dict()}")


def build_fault_scenario() -> None:
    base = REPO / "samples" / "scenarios" / "fault"
    seed = 987654
    member_dicts = [
        {"link_id": "F-A", "capacity_mbps": 100, "current_utilization": 0.30,
         "health": "healthy", "weight": 1},
        {"link_id": "F-B", "capacity_mbps": 100, "current_utilization": 0.45,
         "health": "healthy", "weight": 1},
        {"link_id": "F-C", "capacity_mbps": 100, "current_utilization": 0.28,
         "health": "healthy", "weight": 1},
    ]
    plan = build_intervals(["F-A", "F-B", "F-C"], [1, 1, 1])
    rng = random.Random(99002)
    stream_dicts: list[dict[str, Any]] = []
    seq = 1
    priorities = [1, 2, 3]
    for owner in ("F-A", "F-B", "F-C"):
        for j in range(3):
            five = find_tuple_for_owner(owner, plan, seed, rng)
            stream_dicts.append({
                "stream_id": f"FL-{seq:03d}",
                **five,
                "priority": priorities[j],
                "bandwidth_mbps": 12.0,
                "burst": {"frame_size_bytes": 1200, "burst_frames": 6},
            })
            seq += 1
    faults = {
        "events": [
            {"event_id": "F-SYN-1", "link_id": "F-B", "type": "fault",
             "ts": "2026-12-05T10:05:00+08:00",
             "reason": "人工故障样本：F-B 链路瞬断"},
            {"event_id": "F-SYN-2", "link_id": "F-B", "type": "recover",
             "ts": "2026-12-05T10:05:30+08:00",
             "reason": "人工故障样本：F-B 恢复，不得自动回抢"},
        ]
    }
    config = dict(MAIN_CONFIG)
    config["hash_seed"] = seed
    config["overload_threshold"] = 0.85
    write_json(base / "config.json", config)
    write_json(base / "members.json", {"members": member_dicts})
    write_json(base / "streams.json", {"streams": stream_dicts})
    write_json(base / "faults.json", faults)

    streams = to_stream_objects(stream_dicts)
    assignment = {
        s.stream_id: plan.owner(hash_fields(seed, **s.hash_kwargs())) for s in streams
    }
    affected = [sid for sid, owner in assignment.items() if owner == "F-B"]
    print(f"  fault scenario F-B flows: {affected}")
    assert len(affected) == 3


def main() -> int:
    samples = REPO / "samples"
    write_json(samples / "config.json", MAIN_CONFIG)
    write_json(samples / "members.json", {"members": MAIN_MEMBERS + BAD_MEMBERS})
    main_streams = generate_main_streams()
    write_json(samples / "streams.json", {
        "schema": "gsb-sample-streams/v1",
        "description": "固定种子生成的接收任务流清单；末尾 3 条为故意不合规条目",
        "generator_seed": GENERATOR_SEED,
        "hash_seed": HASH_SEED,
        "generated_at": FIXED_TIMESTAMP,
        "streams": main_streams + BAD_STREAMS,
    })
    write_json(samples / "faults.json", {
        "schema": "gsb-sample-faults/v1",
        "events": [
            {"event_id": "F-EVT-001", "link_id": "L-02", "type": "fault",
             "ts": "2026-12-05T09:12:00+08:00",
             "reason": "L-02 光接收模块瞬断、帧失锁告警，接收窗口内链路不可用"},
            {"event_id": "F-EVT-002", "link_id": "L-02", "type": "recover",
             "ts": "2026-12-05T09:12:47+08:00",
             "reason": "L-02 重新锁定恢复；按策略不自动回抢已迁移流，标记待回迁"},
        ],
    })
    build_overload_scenario()
    build_fault_scenario()
    print("sample generation complete")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
