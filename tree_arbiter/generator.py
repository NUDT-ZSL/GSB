from __future__ import annotations

import argparse
import random
from pathlib import Path
from typing import Any

from .events import event_to_dict, write_json_deterministic
from .model import Event, EventType
from .normalize import normalize_config_file
from .referee import ReferenceJudge

DEFAULT_SEED = 20261206
REPO_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_DATA_DIR = REPO_ROOT / "data"
V1_CONFIG_PATH = REPO_ROOT / "configs" / "coordination_schema_v1_legacy.json"
MERGE_HORIZON_MS = 120_000

TERMINAL_IDS = {
    "TREE-S01": "TERM-NORTH-01",
    "TREE-S02": "TERM-EAST-02",
    "TREE-S03": "TERM-WEST-03",
    "TREE-S04": "TERM-GATE-04",
    "TREE-S05": "TERM-GATE-05",
    "TREE-S06": "TERM-SOUTH-06",
    "TREE-S07": "TERM-VALLEY-07",
}


def _raw_event(
    bucket: list[dict[str, Any]],
    time_ms: int,
    event_type: str,
    session_id: str,
    *,
    order: int = 100,
    role: str | None = None,
    **payload: Any,
) -> None:
    if role is not None:
        payload["scenario_role"] = role
    bucket.append(
        {
            "time_ms": time_ms,
            "type": event_type,
            "session_id": session_id,
            "terminal_id": TERMINAL_IDS[session_id],
            "order": order,
            "payload": payload,
        }
    )


def build_events(seed: int = DEFAULT_SEED) -> list[Event]:
    """Build the reproducible canonical event stream.

    Critical boundary/ordering anchors are explicit. The fixed seed also chooses
    the number and arrival times of ordinary shard fragments so the generator is
    a real seeded generator rather than a static list.
    """
    rng = random.Random(seed)
    raw: list[dict[str, Any]] = []

    for session_id in ("TREE-S01", "TREE-S02", "TREE-S03", "TREE-S04", "TREE-S05", "TREE-S06"):
        _raw_event(
            raw,
            0,
            "renewal",
            session_id,
            role=f"{session_id.lower().replace('-', '_')}_initial_renewal",
            renewal_token=f"REN-{session_id}-INIT-{seed}",
            source="seeded_scenario",
        )

    _raw_event(
        raw, 5_000, "chunk", "TREE-S07",
        role="s07_first_chunk_activation",
        shard_id="SHARD-TREE-S07-FIRST",
        bytes=18_432,
        activation="first_fragment_starts_session",
    )

    _raw_event(raw, 10_000, "chunk", "TREE-S01", role="s01_fragment_1", shard_id="SHARD-S01-001", bytes=42_000)
    _raw_event(raw, 20_000, "chunk", "TREE-S01", role="s01_fragment_2", shard_id="SHARD-S01-002", bytes=31_500)
    _raw_event(
        raw, 60_000, "renewal", "TREE-S01",
        role="s01_periodic_renewal",
        renewal_token="REN-TREE-S01-60000",
        source="inspection_heartbeat",
    )
    _raw_event(raw, 90_000, "chunk", "TREE-S01", role="s01_fragment_3", shard_id="SHARD-S01-003", bytes=52_200)
    _raw_event(raw, 110_000, "chunk", "TREE-S01", role="s01_final_chunk", shard_id="SHARD-S01-FINAL", bytes=27_800)

    _raw_event(raw, 8_000, "chunk", "TREE-S02", role="s02_fragment_1", shard_id="SHARD-S02-001", bytes=19_900)
    _raw_event(
        raw, 15_000, "offline", "TREE-S02",
        role="s02_offline",
        reason="terminal_heartbeat_lost",
        last_seen_ms=14_800,
    )
    _raw_event(raw, 30_000, "chunk", "TREE-S02", role="s02_fragment_after_offline", shard_id="SHARD-S02-OFF-01", bytes=64_100)
    _raw_event(raw, 55_000, "chunk", "TREE-S02", role="s02_expiring_chunk", shard_id="SHARD-S02-EXP", bytes=12_700)
    _raw_event(
        raw, 60_000, "timeout", "TREE-S02",
        role="s02_timeout",
        scheduler="logical_deadline",
        deadline_ms=60_000,
    )

    _raw_event(raw, 12_000, "chunk", "TREE-S03", role="s03_fragment_1", shard_id="SHARD-S03-001", bytes=22_300)
    _raw_event(
        raw, 30_000, "offline", "TREE-S03",
        role="s03_offline",
        reason="radio_link_down",
        last_seen_ms=29_700,
    )
    _raw_event(raw, 40_000, "chunk", "TREE-S03", role="s03_expiring_chunk", shard_id="SHARD-S03-EXP", bytes=17_600)
    _raw_event(
        raw, 45_000, "renewal", "TREE-S03", order=20,
        role="s03_boundary_renewal",
        renewal_token="REN-TREE-S03-BOUNDARY",
        boundary_note="exact_deadline_arrival",
    )
    _raw_event(
        raw, 45_000, "timeout", "TREE-S03", order=30,
        role="s03_redundant_timeout_marker",
        scheduler="logical_deadline",
        deadline_ms=45_000,
    )

    _raw_event(raw, 10_000, "chunk", "TREE-S04", role="s04_fragment_1", shard_id="SHARD-S04-001", bytes=28_400)
    _raw_event(raw, 26_000, "chunk", "TREE-S04", role="s04_expiring_chunk", shard_id="SHARD-S04-EXP", bytes=15_200)
    _raw_event(
        raw, 30_000, "timeout", "TREE-S04", order=10,
        role="s04_preempting_timeout",
        scheduler="logical_deadline",
        deadline_ms=30_000,
    )
    _raw_event(
        raw, 30_000, "renewal", "TREE-S04", order=20,
        role="s04_preempted_renewal",
        renewal_token="REN-TREE-S04-LATE-SAME-TIME",
        boundary_note="same_timestamp_after_timeout_seq",
    )

    _raw_event(raw, 20_000, "chunk", "TREE-S05", role="s05_fragment_1", shard_id="SHARD-S05-001", bytes=36_700)
    _raw_event(raw, 60_000, "chunk", "TREE-S05", role="s05_fragment_2", shard_id="SHARD-S05-002", bytes=41_300)
    _raw_event(raw, 110_000, "chunk", "TREE-S05", role="s05_expiring_chunk", shard_id="SHARD-S05-EXP", bytes=23_900)
    _raw_event(
        raw, 120_000, "timeout", "TREE-S05",
        role="s05_final_timeout",
        scheduler="logical_deadline",
        deadline_ms=120_000,
    )

    _raw_event(raw, 12_000, "chunk", "TREE-S06", role="s06_fragment_1", shard_id="SHARD-S06-001", bytes=33_100)
    _raw_event(
        raw, 22_000, "offline", "TREE-S06",
        role="s06_offline",
        reason="power_loss",
        last_seen_ms=21_800,
    )
    _raw_event(raw, 45_000, "chunk", "TREE-S06", role="s06_fragment_after_offline", shard_id="SHARD-S06-OFF-01", bytes=57_900)
    _raw_event(raw, 85_000, "chunk", "TREE-S06", role="s06_expiring_chunk", shard_id="SHARD-S06-EXP", bytes=14_800)
    _raw_event(
        raw, 90_000, "timeout", "TREE-S06",
        role="s06_timeout",
        scheduler="logical_deadline",
        deadline_ms=90_000,
    )

    _raw_event(raw, 15_000, "chunk", "TREE-S07", role="s07_fragment_1", shard_id="SHARD-S07-001", bytes=21_600)
    _raw_event(raw, 24_000, "chunk", "TREE-S07", role="s07_expiring_chunk", shard_id="SHARD-S07-EXP", bytes=11_400)
    _raw_event(
        raw, 25_000, "timeout", "TREE-S07",
        role="s07_timeout",
        scheduler="logical_deadline",
        deadline_ms=25_000,
    )

    seeded_windows = {
        "TREE-S01": (15_000, 105_000, 5_000, 2, 4),
        "TREE-S02": (10_000, 50_000, 5_000, 2, 4),
        "TREE-S03": (15_000, 40_000, 5_000, 2, 4),
        "TREE-S04": (12_000, 26_000, 2_000, 2, 3),
        "TREE-S05": (25_000, 105_000, 5_000, 2, 4),
        "TREE-S06": (25_000, 80_000, 5_000, 2, 4),
        "TREE-S07": (8_000, 22_000, 2_000, 2, 3),
    }
    for session_id, (start, stop, step, min_count, max_count) in seeded_windows.items():
        count = rng.randint(min_count, max_count)
        for index in range(count):
            fragment_time = rng.randrange(start, stop, step)
            _raw_event(
                raw,
                fragment_time,
                "chunk",
                session_id,
                role="seeded_fragment",
                seed=seed,
                seeded_index=index,
                shard_id=f"SHARD-{session_id[-2:]}-SEED-{seed}-{index:02d}",
                bytes=rng.randint(2_048, 65_536),
            )

    ordered = sorted(
        enumerate(raw),
        key=lambda item: (item[1]["time_ms"], item[1]["order"], item[0]),
    )
    events: list[Event] = []
    for seq, (_, raw_event) in enumerate(ordered, start=1):
        events.append(
            Event(
                seq=seq,
                time_ms=raw_event["time_ms"],
                type=EventType(raw_event["type"]),
                session_id=raw_event["session_id"],
                terminal_id=raw_event["terminal_id"],
                payload=raw_event["payload"],
            )
        )
    return events


def build_event_document(seed: int = DEFAULT_SEED) -> dict[str, Any]:
    events = build_events(seed)
    return {
        "seed": seed,
        "clock": "logical_millisecond",
        "clock_rule": "All times are relative logical milliseconds; system clock is never read.",
        "ordering_rule": "Sort by (time_ms, seq); seq is the stable one-based arrival order.",
        "event_count": len(events),
        "events": [event_to_dict(event) for event in events],
    }


def build_ground_truth(seed: int = DEFAULT_SEED) -> dict[str, Any]:
    events = build_events(seed)
    config = normalize_config_file(V1_CONFIG_PATH)
    reference = ReferenceJudge().replay(config, events)
    sessions: dict[str, Any] = {}
    for session_id, state in reference.states.items():
        activation_trace = state.get("_activation_trace", [])
        sessions[session_id] = {
            "final_state": state["state"],
            "deadline_ms": state["deadline_ms"],
            "last_renewal_seq": state["last_renewal_seq"],
            "offline_seq": state["offline_seq"],
            "trajectory": activation_trace + reference.traces[session_id],
            "timeout": reference.attributions.get(session_id),
            "release_record_ids": state["release_record_ids"],
        }
    return {
        "seed": seed,
        "truth_source": "independent_reference_state_machine",
        "note": "Reference truth is recomputed from the same deterministic events and normalized v1 model.",
        "event_count": len(events),
        "sessions": sessions,
        "resource_ownership": {
            resource_id: {
                "status": resource["status"],
                "active_owners": reference.final_owners[resource_id],
                "last_owner_session": resource["last_owner_session"],
                "last_change_event_seq": resource["last_change_seq"],
                "last_change_at_ms": resource["last_change_at_ms"],
                "release_record_ids": [
                    record["record_id"]
                    for record in reference.releases
                    if record["resource_id"] == resource_id
                ],
            }
            for resource_id, resource in reference.resources.items()
        },
        "release_records": reference.releases,
    }


def build_occupancy_ledger(seed: int = DEFAULT_SEED) -> dict[str, Any]:
    events = build_events(seed)
    role_seq = {
        event.payload.get("scenario_role"): event.seq
        for event in events
        if event.payload.get("scenario_role")
    }

    def entry(
        resource_id: str,
        observed_status: str,
        owner: str | None,
        role: str | None,
        change_type: str,
        note: str,
    ) -> dict[str, Any]:
        seq = role_seq.get(role) if role else None
        return {
            "resource_id": resource_id,
            "observed_status": observed_status,
            "owner_session_id": owner,
            "last_change_event_seq": seq,
            "last_change_event_type": change_type if seq is not None else None,
            "note": note,
        }

    entries = [
        entry("res:channel:north-upload", "OCCUPIED", "TREE-S01", "s01_final_chunk", "chunk", "S01 仍有有效续约，合并截止时属于活跃会话正常占用"),
        entry("res:lock:north-device", "OCCUPIED", "TREE-S01", "s01_final_chunk", "chunk", "S01 设备锁由活跃会话正常持有"),
        entry("res:snapshot:north-canopy", "OCCUPIED", "TREE-S01", "s01_final_chunk", "chunk", "S01 快照句柄由活跃会话正常持有"),

        entry("res:channel:east-upload", "OCCUPIED", "TREE-S02", "s02_offline", "offline", "S02 离线后超时；裁决内核已释放，但协调侧上传通道占位台账未清理"),
        entry("res:lock:east-device", "OCCUPIED", "TREE-S02", "s02_offline", "offline", "S02 设备锁残留，后续东侧终端接入被拒"),
        entry("res:snapshot:east-canopy", "OCCUPIED", "TREE-S02", "s02_offline", "offline", "S02 快照句柄在协调侧仍显示占用"),

        entry("res:channel:west-upload", "OCCUPIED", "TREE-S03", "s03_boundary_renewal", "renewal", "边界续约被判定超时，协调侧未执行通道释放"),
        entry("res:lock:west-device", "OCCUPIED", "TREE-S03", "s03_boundary_renewal", "renewal", "边界续约事件后设备锁残留"),
        entry("res:snapshot:west-canopy", "OCCUPIED", "TREE-S03", "s03_boundary_renewal", "renewal", "边界超时后快照句柄残留"),

        entry("res:channel:gate-north", "OCCUPIED", "TREE-S05", "s05_final_timeout", "timeout", "S04 超时时仅递减引用；S05 最后超时后内核真正释放，协调侧台账仍占位"),
        entry("res:lock:gate-north", "OCCUPIED", "TREE-S05", "s05_final_timeout", "timeout", "共享设备锁经历两次引用递减/最后释放，协调侧仍显示占用"),
        entry("res:snapshot:gate-s04", "OCCUPIED", "TREE-S04", "s04_preempting_timeout", "timeout", "同刻超时抢占续约后，S04 私有快照句柄未在协调侧关闭"),

        entry("res:channel:south-upload", "OCCUPIED", "TREE-S06", "s06_offline", "offline", "S06 掉电离线且无后续续约，南侧上传通道残留"),
        entry("res:lock:south-device", "OCCUPIED", "TREE-S06", "s06_offline", "offline", "S06 南侧设备锁残留"),
        entry("res:snapshot:south-canopy", "OCCUPIED", "TREE-S06", "s06_offline", "offline", "S06 南侧快照句柄残留"),

        entry("res:channel:valley-upload", "OCCUPIED", "TREE-S07", "s07_timeout", "timeout", "首片激活后无续约，谷地上传通道在协调侧残留"),
        entry("res:lock:valley-device", "OCCUPIED", "TREE-S07", "s07_timeout", "timeout", "谷地设备锁在超时后未被协调侧释放"),
        entry("res:snapshot:valley-handle", "RELEASED", "TREE-S07", "s07_timeout", "timeout", "对照项：协调侧已正确关闭该快照句柄，不应进入残留列表"),
    ]
    return {
        "ledger_name": "coordinator_resource_occupancy_ledger",
        "description": "Merge-time observed coordinator ledger; it may lag the deterministic adjudication kernel.",
        "clock_unit": "millisecond",
        "merge_horizon_ms": MERGE_HORIZON_MS,
        "seed": seed,
        "entries": entries,
    }


def generate_fixtures(data_dir: str | Path = DEFAULT_DATA_DIR, seed: int = DEFAULT_SEED) -> dict[str, Path]:
    directory = Path(data_dir)
    directory.mkdir(parents=True, exist_ok=True)
    events_path = directory / "events.json"
    truth_path = directory / "ground_truth.json"
    ledger_path = directory / "coordinator_occupancy_ledger.json"
    write_json_deterministic(events_path, build_event_document(seed))
    write_json_deterministic(truth_path, build_ground_truth(seed))
    write_json_deterministic(ledger_path, build_occupancy_ledger(seed))
    return {"events": events_path, "truth": truth_path, "ledger": ledger_path}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Generate deterministic tree-inspection events and truth fixtures.")
    parser.add_argument("--seed", type=int, default=DEFAULT_SEED)
    parser.add_argument("--out", default=str(DEFAULT_DATA_DIR))
    args = parser.parse_args(argv)
    paths = generate_fixtures(args.out, args.seed)
    for name, path in paths.items():
        print(f"generated {name}: {path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
