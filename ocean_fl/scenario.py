"""固定种子确定性场景生成器。

产出：
  * 浮标站点画像（编号 / 链路速率 / 平均时延 / 在线窗口起止 / 历史纳入画像）
  * 逐轮候选站点集合与每轮上传预算
  * 逐条上报事件（开始时刻 / 完成时刻 / 更新大小 / 丢失标记 / 载荷 / 样本权重 / 向量）

同一种子下所有随机量均来自确定性派生 RNG；事件流采用 canonical JSONL
（键排序、紧凑分隔、UTF-8），因此同一 departments 种子生成的事件流逐字节相同。

蓝图（ROUND_BLUEPRINT）是确定性场景设计：除种子驱动的画像抖动与自然事件外，
显式注入不可行、丢失、载荷缺失、迟到补入、迟到超窗、窗口已结算与预算紧张等
验收所需样本；精确的裁决边界另由 tests/ 中的构造样本覆盖。
"""

from __future__ import annotations

import hashlib
import json
import random
from pathlib import Path
from typing import Any

import numpy as np

from . import config as C
from .model import (
    CandidateConfig,
    ReportEvent,
    RoundConfig,
    Scenario,
    StationProfile,
    to_jsonable,
)

# 站点梯队原型：(梯队, 中文标签, 数量, 速率区间B/s, 时延区间s,
#   窗口起点区间, 窗口终点区间, 历史纳入比例区间, 距离区间km)
_ARCHETYPES: list[tuple] = [
    ("nearshore", "近岸站", 3, (260_000, 760_000), (0.4, 1.8),
     (5.0, 45.0), (1580.0, 1780.0), (0.86, 0.98), (2.0, 18.0)),
    ("midshore", "中海站", 4, (16_000, 78_000), (2.0, 6.5),
     (20.0, 80.0), (1420.0, 1660.0), (0.58, 0.86), (25.0, 120.0)),
    ("remote", "偏远站", 3, (320, 1_500), (8.0, 20.0),
     (40.0, 130.0), (1040.0, 1260.0), (0.30, 0.62), (180.0, 620.0)),
]

_SIZE_RANGE = {
    "nearshore": (40_000, 220_000),
    "midshore": (24_000, 160_000),
    "remote": (18_000, 140_000),
}

# 逐轮蓝图。budget 为 None 时由种子派生；candidates 为 None 时默认全量并可能
# 由种子裁掉 0-2 个站点（纯自然轮）。events 为定点故障/迟到注入。
ROUND_BLUEPRINT: list[dict[str, Any]] = [
    {"mode": "natural"},                                                                 # 0
    {"mode": "natural"},                                                                 # 1
    {"mode": "inject", "budget": 2_500_000,
     "events": {"BUOY-10": {"kind": "infeasible_size", "size": 5_000_000}}},           # 2 不可行
    {"mode": "inject", "budget": 2_500_000,
     "events": {"BUOY-01": {"kind": "payload_missing"}}},                               # 3 载荷缺失
    {"mode": "natural"},                                                                 # 4
    {"mode": "empty", "budget": 220_000,
     "candidates": [("BUOY-08", 70_000), ("BUOY-09", 64_000)],
     "events": {"BUOY-08": {"kind": "lost"},
                 "BUOY-09": {"kind": "payload_missing"}}},                             # 5 空聚合
    {"mode": "natural"},                                                                 # 6
    {"mode": "inject", "budget": 2_500_000,
     "events": {"BUOY-09": {"kind": "settled", "complete": 1560.0}}},                   # 7 窗口已结算
    {"mode": "inject", "budget": 2_500_000,
     "events": {"BUOY-05": {"kind": "late_admit", "complete": 1290.0},
                "BUOY-08": {"kind": "late_reject", "complete": 1420.0}}},                # 8 补入/超窗
    {"mode": "tight", "budget": 260_000,
     "sizes": {"BUOY-01": 180_000, "BUOY-02": 160_000, "BUOY-03": 150_000,
               "BUOY-04": 90_000, "BUOY-05": 80_000, "BUOY-06": 70_000,
               "BUOY-07": 60_000, "BUOY-08": 55_000, "BUOY-09": 50_000,
               "BUOY-10": 45_000}},                                                     # 9 预算紧张
    {"mode": "inject", "budget": 2_500_000,
     "events": {"BUOY-02": {"kind": "settled", "complete": 1565.0},
                "BUOY-07": {"kind": "late_admit", "complete": 1280.0}}},                # 10
    {"mode": "natural"},                                                                 # 11
]


def _seeded_rng(seed: int, *parts: int) -> random.Random:
    state = seed & 0x7FFFFFFF
    for part in parts:
        state = (state * 1_000_003 + int(part) + 0x9E3779B9) & 0x7FFFFFFF
    return random.Random(state or 1)


def _vector_rng(seed: int, round_idx: int, station_index: int) -> np.random.Generator:
    seed_int = (seed * 7919 + round_idx * 104_729 + station_index * 97 + 12345) & 0x7FFFFFFF
    return np.random.default_rng(seed_int)


def build_station_profiles(seed: int) -> list[StationProfile]:
    rng = random.Random(seed ^ 0x5EED_5EED)
    profiles: list[StationProfile] = []
    station_no = 1
    for tier, label, count, rate_range, lat_range, ws_range, we_range, prior_range, dist_range in _ARCHETYPES:
        for _ in range(count):
            station_id = f"BUOY-{station_no:02d}"
            station_no += 1
            profiles.append(
                StationProfile(
                    station_id=station_id,
                    tier=tier,
                    tier_label=label,
                    link_rate_bps=float(rng.randint(*rate_range)),
                    avg_latency_s=round(rng.uniform(*lat_range), 2),
                    window_start_offset_s=round(rng.uniform(*ws_range), 1),
                    window_end_offset_s=round(rng.uniform(*we_range), 1),
                    prior_inclusion_ratio=round(rng.uniform(*prior_range), 3),
                    distance_km=round(rng.uniform(*dist_range), 1),
                )
            )
    return profiles


def _make_vector(seed: int, round_idx: int, station_index: int) -> list[float]:
    rng = _vector_rng(seed, round_idx, station_index)
    values = rng.normal(loc=0.0, scale=1.0, size=C.VECTOR_DIM)
    return [float(v) for v in values]


def _natural_timing(station: StationProfile, size_bytes: int, rng: random.Random) -> tuple[float, float]:
    transfer_s = size_bytes / station.link_rate_bps + station.avg_latency_s
    start = station.window_start_offset_s + rng.uniform(0.0, 45.0)
    actual_duration = transfer_s * rng.uniform(0.9, 1.25)
    complete = start + actual_duration
    return round(start, 2), round(complete, 2)


def _build_event(
    seed: int,
    round_idx: int,
    station_index: int,
    station: StationProfile,
    size_bytes: int,
    blueprint_event: dict[str, Any] | None,
) -> ReportEvent:
    rng = _seeded_rng(seed, round_idx, station_index, 0xE1)
    weight = rng.randint(120, 4096)
    vector = _make_vector(seed, round_idx, station_index)
    start, complete = _natural_timing(station, size_bytes, rng)

    if blueprint_event is None:
        return ReportEvent(
            round_idx=round_idx, station_id=station.station_id,
            event_start_s=start, event_complete_s=complete,
            size_bytes=size_bytes, lost=False, payload_valid=True,
            sample_weight=weight, vector=vector, outcome_kind="normal",
        )

    kind = blueprint_event["kind"]
    if kind == "infeasible_size":
        huge_size = int(blueprint_event["size"])
        duration = huge_size / station.link_rate_bps + station.avg_latency_s
        bad_start = round(station.window_start_offset_s + 10.0, 2)
        bad_complete = round(bad_start + duration, 2)
        return ReportEvent(
            round_idx=round_idx, station_id=station.station_id,
            event_start_s=bad_start, event_complete_s=bad_complete,
            size_bytes=huge_size, lost=False, payload_valid=True,
            sample_weight=weight, vector=vector, outcome_kind="infeasible_size",
        )
    if kind == "lost":
        return ReportEvent(
            round_idx=round_idx, station_id=station.station_id,
            event_start_s=start, event_complete_s=complete,
            size_bytes=size_bytes, lost=True, payload_valid=True,
            sample_weight=weight, vector=vector, outcome_kind="lost",
        )
    if kind == "payload_missing":
        return ReportEvent(
            round_idx=round_idx, station_id=station.station_id,
            event_start_s=start, event_complete_s=complete,
            size_bytes=0, lost=False, payload_valid=False,
            sample_weight=weight, vector=[0.0] * C.VECTOR_DIM,
            outcome_kind="payload_missing",
        )
    if kind in ("late_admit", "late_reject", "settled"):
        target_complete = float(blueprint_event["complete"])
        nominal_duration = size_bytes / station.link_rate_bps + station.avg_latency_s
        forced_start = round(max(0.0, target_complete - min(nominal_duration, 240.0)), 2)
        return ReportEvent(
            round_idx=round_idx, station_id=station.station_id,
            event_start_s=forced_start, event_complete_s=round(target_complete, 2),
            size_bytes=size_bytes, lost=False, payload_valid=True,
            sample_weight=weight, vector=vector, outcome_kind=kind,
        )
    raise ValueError(f"未知注入事件类型: {kind}")


def build_scenario(seed: int = C.SEED) -> Scenario:
    if len(ROUND_BLUEPRINT) != C.N_ROUNDS:
        raise ValueError("ROUND_BLUEPRINT 长度必须等于 N_ROUNDS")
    stations = build_station_profiles(seed)
    station_by_id = {s.station_id: s for s in stations}
    station_index = {s.station_id: i for i, s in enumerate(stations)}

    rounds: list[RoundConfig] = []
    events: list[ReportEvent] = []

    for round_idx, blueprint in enumerate(ROUND_BLUEPRINT):
        round_rng = _seeded_rng(seed, round_idx, 0xB10)
        mode = blueprint["mode"]

        # 候选集合
        explicit_candidates = blueprint.get("candidates")
        if explicit_candidates is not None:
            candidate_ids = [item[0] if isinstance(item, tuple) else item for item in explicit_candidates]
        elif mode in ("inject", "tight"):
            candidate_ids = [s.station_id for s in stations]
        else:
            candidate_ids = [s.station_id for s in stations]
            omit_count = round_rng.randint(0, 2)
            if omit_count:
                omitted = set(round_rng.sample(candidate_ids, omit_count))
                candidate_ids = [sid for sid in candidate_ids if sid not in omitted]

        # 预算
        if blueprint.get("budget") is not None:
            budget_bytes = int(blueprint["budget"])
        else:
            budget_bytes = int(round(round_rng.randint(560_000, 980_000) / 1000.0) * 1000)

        # 各站点更新大小
        size_overrides: dict[str, int] = dict(blueprint.get("sizes", {}))
        for item in explicit_candidates or []:
            if isinstance(item, tuple):
                size_overrides[item[0]] = int(item[1])
        injected_events: dict[str, dict] = dict(blueprint.get("events", {}))
        for sid, inj in injected_events.items():
            if inj.get("kind") == "infeasible_size":
                size_overrides[sid] = int(inj["size"])

        candidates: list[CandidateConfig] = []
        for sid in candidate_ids:
            station = station_by_id[sid]
            if sid in size_overrides:
                size_bytes = size_overrides[sid]
            else:
                size_rng = _seeded_rng(seed, round_idx, station_index[sid], 0x512)
                lo, hi = _SIZE_RANGE[station.tier]
                size_bytes = size_rng.randint(lo, hi)
            candidates.append(CandidateConfig(station_id=sid, update_size_bytes=size_bytes))
            event = _build_event(
                seed, round_idx, station_index[sid], station, size_bytes,
                injected_events.get(sid),
            )
            events.append(event)

        rounds.append(
            RoundConfig(
                round_idx=round_idx,
                candidates=candidates,
                budget_bytes=budget_bytes,
                agg_close_offset_s=C.AGG_CLOSE_OFFSET_S,
                late_cutoff_offset_s=C.LATE_CUTOFF_OFFSET_S,
            )
        )

    return Scenario(
        seed=seed,
        schema_version=C.SCHEMA_VERSION,
        stations=stations,
        rounds=rounds,
        events=events,
    )


def canonical_event_json(event: ReportEvent) -> str:
    return json.dumps(to_jsonable(event), sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def serialize_event_stream(events: list[ReportEvent]) -> bytes:
    return ("".join(canonical_event_json(e) + "\n" for e in events)).encode("utf-8")


def event_stream_sha256(events: list[ReportEvent]) -> str:
    return hashlib.sha256(serialize_event_stream(events)).hexdigest()


def write_event_stream(path: str | Path, events: list[ReportEvent]) -> Path:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(serialize_event_stream(events))
    return path


def write_scenario_files(out_dir: str | Path, scenario: Scenario) -> dict[str, Path]:
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    scenario_path = out_dir / "scenario.json"
    stream_path = out_dir / "event_stream.jsonl"
    hash_path = out_dir / "event_stream.sha256"

    payload = to_jsonable(scenario)
    payload["event_stream_sha256"] = event_stream_sha256(scenario.events)
    scenario_path.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=False) + "\n",
        encoding="utf-8",
    )
    write_event_stream(stream_path, scenario.events)
    hash_path.write_text(f"{payload['event_stream_sha256']}  event_stream.jsonl\n", encoding="utf-8")
    return {"scenario": scenario_path, "stream": stream_path, "hash": hash_path}


def _station_from_dict(data: dict[str, Any]) -> StationProfile:
    return StationProfile(**data)


def scenario_from_dict(data: dict[str, Any]) -> Scenario:
    stations = [_station_from_dict(dict(s)) for s in data["stations"]]
    rounds = [
        RoundConfig(
            round_idx=r["round_idx"],
            candidates=[CandidateConfig(**c) for c in r["candidates"]],
            budget_bytes=r["budget_bytes"],
            agg_close_offset_s=r["agg_close_offset_s"],
            late_cutoff_offset_s=r["late_cutoff_offset_s"],
        )
        for r in data["rounds"]
    ]
    events = [ReportEvent(**e) for e in data["events"]]
    return Scenario(
        seed=data["seed"],
        schema_version=data.get("schema_version", C.SCHEMA_VERSION),
        stations=stations,
        rounds=rounds,
        events=events,
    )


def load_scenario(path: str | Path) -> Scenario:
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    return scenario_from_dict(data)


def load_event_stream(path: str | Path) -> list[ReportEvent]:
    events: list[ReportEvent] = []
    with Path(path).open("r", encoding="utf-8") as handle:
        for line in handle:
            line = line.strip()
            if line:
                events.append(ReportEvent(**json.loads(line)))
    return events
