from __future__ import annotations

import json
import math
import random
from datetime import date, timedelta
from pathlib import Path
from typing import Any

from .contract import QueryRequest, Threshold
from .snapshot import SnapshotStore, build_snapshot
from .util import atomic_write_json, now_iso


SCALES: dict[str, dict[str, int]] = {
    "smoke": {"records": 20_000, "requests": 24, "stations": 8, "days": 7, "seed": 20261212},
    "small": {"records": 120_000, "requests": 24, "stations": 12, "days": 14, "seed": 20261213},
    "medium": {"records": 400_000, "requests": 20, "stations": 8, "days": 7, "seed": 20261214},
    "large": {"records": 1_000_000, "requests": 48, "stations": 24, "days": 21, "seed": 20261215},
    "max": {"records": 2_000_000, "requests": 80, "stations": 40, "days": 30, "seed": 20261216},
}

CHANNELS = [
    {"code": "WT", "alias": "water_temperature", "base": 18.0, "amp": 5.5, "threshold": 28.0, "operator": ">", "unit": "degC"},
    {"code": "SA", "alias": "salinity", "base": 32.0, "amp": 2.2, "threshold": 36.0, "operator": ">", "unit": "PSU"},
    {"code": "DO", "alias": "dissolved_oxygen", "base": 7.6, "amp": 1.1, "threshold": 4.2, "operator": "<", "unit": "mg/L"},
    {"code": "WH", "alias": "wave_height", "base": 1.1, "amp": 0.7, "threshold": 3.0, "operator": ">", "unit": "m"},
]


def _write_jsonl(path: Path, rows: list[dict[str, Any]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as handle:
        for row in rows:
            handle.write(json.dumps(row, ensure_ascii=False, separators=(",", ":")) + "\n")


def _station_id(index: int) -> str:
    return f"ST{index + 1:02d}"


def _date_string(base: date, offset: int) -> str:
    return (base + timedelta(days=offset)).isoformat()


def _generate_observations(out: Path, config: dict[str, int], seed: int) -> tuple[list[Path], dict[tuple[str, str], Threshold], list[dict[str, Any]]]:
    station_count = int(config["stations"])
    day_count = int(config["days"])
    target_records = int(config["records"])
    base_date = date(2026, 10, 1)
    station_ids = [_station_id(i) for i in range(station_count)]
    dates = [_date_string(base_date, i) for i in range(day_count)]
    cells = [(station, day_index, day) for station in station_ids for day_index, day in enumerate(dates)]
    per_cell, remainder = divmod(target_records, len(cells))
    counts = [per_cell + (1 if index < remainder else 0) for index in range(len(cells))]

    threshold_rows: list[dict[str, Any]] = []
    thresholds: dict[tuple[str, str], Threshold] = {}
    for station_index, station in enumerate(station_ids):
        station_rng = random.Random(seed + station_index * 7919)
        for channel in CHANNELS:
            jitter = station_rng.uniform(-0.18, 0.18) * (1 if channel["operator"] == ">" else -1)
            limit = round(float(channel["threshold"]) + jitter, 3)
            threshold = Threshold(station, channel["code"], limit, channel["operator"], channel["unit"])
            thresholds[(station, channel["code"])] = threshold
            threshold_rows.append({
                "station_id": station,
                "channel_code": channel["code"],
                "channel_name": channel["alias"],
                "threshold": limit,
                "operator": channel["operator"],
                "unit": channel["unit"],
                "source": "station_channel_threshold",
            })
    _write_jsonl(out / "thresholds" / "channel_thresholds.jsonl", threshold_rows)

    observation_paths: list[Path] = []
    global_index = 0
    for cell_index, (station, day_index, day) in enumerate(cells):
        count = counts[cell_index]
        if count <= 0:
            continue
        rng = random.Random(seed + cell_index * 104729 + 17)
        path = out / "observations" / f"station={station}" / f"date={day}" / "records.jsonl"
        observation_paths.append(path)
        rows: list[dict[str, Any]] = []
        for _ in range(count):
            global_index += 1
            channel = CHANNELS[rng.randrange(len(CHANNELS))]
            threshold = thresholds[(station, channel["code"])].limit
            hour = rng.randrange(24)
            minute = rng.randrange(60)
            second = rng.randrange(60)
            timestamp = f"{day}T{hour:02d}:{minute:02d}:{second:02d}"
            cycle = channel["amp"] * (0.55 * (1 + math.sin((hour / 24.0) * 2 * math.pi + rng.random())))
            value = channel["base"] + cycle + rng.gauss(0, channel["amp"] * 0.18)
            roll = rng.random()
            if roll < 0.17:
                if channel["operator"] == ">":
                    value = threshold + rng.uniform(0.05, max(0.2, channel["amp"] * 0.55))
                else:
                    value = threshold - rng.uniform(0.05, max(0.2, channel["amp"] * 0.55))
            reading_missing = rng.random() < 0.085
            validity_missing = rng.random() < 0.07
            if reading_missing:
                reading_raw = ""
                reading_value = None
            else:
                reading_value = round(value, 3)
                reading_raw = f"{reading_value:.3f}"
            validity_roll = rng.random()
            if validity_missing:
                validity_raw = ""
                validity_value = None
            elif validity_roll < 0.10:
                validity_raw = rng.choice(["0", "invalid", "无效"])
                validity_value = validity_raw
            elif validity_roll < 0.22:
                validity_raw = rng.choice(["1", "valid", "正常", "有效"])
                validity_value = validity_raw
            else:
                validity_raw = "1"
                validity_value = "1"
            rows.append({
                "record_id": f"OB{seed % 100000:05d}{global_index:08d}",
                "station_id": station,
                "channel_code": channel["code"],
                "observed_at": timestamp,
                "reading_value": reading_raw,
                "reading": reading_value,
                "validity_flag": validity_raw,
                "validity": validity_value,
                "unit": channel["unit"],
                "source_report": "buoy_power_saving_burst",
            })
        _write_jsonl(path, rows)
    return observation_paths, thresholds, threshold_rows


def _make_requests(config: dict[str, int], seed: int) -> list[QueryRequest]:
    rng = random.Random(seed + 991)
    station_count = int(config["stations"])
    day_count = int(config["days"])
    base_date = date(2026, 10, 1)
    total = int(config["requests"])
    requests: list[QueryRequest] = []
    broad_indices = {0, 1, 2}
    for index in range(total):
        request_id = f"R{index + 1:04d}"
        if index in broad_indices and day_count >= 30:
            window_days = day_count
            start_offset = 0
            stations = None
            page_size = 1000
            inflight = 8
        else:
            window_days = rng.randint(7, min(30, day_count))
            start_offset = rng.randint(0, day_count - window_days)
            scope_size = rng.choice([1, 2, 3, 5, 8, 12, min(station_count, 20)])
            scope_size = min(scope_size, station_count)
            stations = [_station_id(i) for i in rng.sample(range(station_count), scope_size)]
            page_size = rng.choice([128, 256, 256, 500, 500, 1000])
            inflight = rng.choice([2, 3, 4, 4, 6, 8])
        start = base_date + timedelta(days=start_offset)
        end = start + timedelta(days=window_days - 1)
        memory_bytes = min(64 * 1024 * 1024, max(4 * 1024 * 1024, page_size * 260 * inflight * 4))
        kinds = ["over_limit", "missing"]
        if index % 17 == 16:
            kinds = ["missing"]
        elif index % 19 == 18:
            kinds = ["over_limit"]
        requests.append(QueryRequest(
            request_id=request_id,
            station_ids=stations,
            channels=None,
            start_ts=int(__import__("datetime").datetime(start.year, start.month, start.day, tzinfo=__import__("datetime").timezone.utc).timestamp() * 1000),
            end_ts=int(__import__("datetime").datetime(end.year, end.month, end.day, tzinfo=__import__("datetime").timezone.utc).timestamp() * 1000) + 24 * 3600 * 1000,
            kinds=kinds,
            page_size=page_size,
            memory_limit_bytes=memory_bytes,
            max_inflight_shards=inflight,
            retained_shard_limit=max(inflight * 2, inflight + 2),
            seed=seed + index,
        ))
    return requests


def _e(type_name: str, rid: str, **kwargs: Any) -> dict[str, Any]:
    return {"type": type_name, "request_id": rid, **kwargs}


def _acked_burst(rid: str, pos: int, end: int, window: int) -> tuple[list[dict[str, Any]], int]:
    script: list[dict[str, Any]] = []
    while pos < end:
        count = min(window, end - pos)
        script.append(_e("PULL", rid, max_shards=count))
        script.append(_e("ACK", rid, shard_index=pos + count - 1, cumulative=True))
        pos += count
    return script, pos


def _build_main_script(request: QueryRequest, total_shards: int, index: int, main_count: int, rng: random.Random) -> list[dict[str, Any]]:
    rid = request.request_id
    window = request.max_inflight_shards
    script = [_e("START", rid)]
    if total_shards == 0:
        return script

    abandoned_indices = {3, 11, main_count // 2, main_count - 2}
    disconnect_indices = {1, 5, 9, 14, 20, 27, 34, 41, 48, 55, 62, 69, 74}
    pause_indices = {2, 6, 10, 15, 22, 29, 36, 43, 50, 57, 64, 71}
    quota_indices = {4, 8, 13, 18, 25, 32, 39, 46, 53, 60, 67, 74}
    is_abandon = index in abandoned_indices
    has_disconnect = index in disconnect_indices and total_shards > window * 3
    has_pause = index in pause_indices and total_shards > window
    has_quota = index in quota_indices and total_shards > window

    if is_abandon:
        pos = 0
        if has_disconnect:
            cut = max(window, min(total_shards - window, (total_shards // 3 // window) * window))
            part, pos = _acked_burst(rid, pos, cut, window)
            script.extend(part)
            count = min(window, total_shards - pos)
            script.append(_e("PULL", rid, max_shards=count))
            script.append(_e("DISCONNECT", rid, reason_code="LINK_TIMEOUT", reason="弱网收紧后连接中断", basis="consumer_event:link_timeout"))
            if has_quota:
                script.append(_e("QUOTA", rid, reason_code="QUOTA_TIGHTEN", memory_limit_bytes=256 * 1024, basis="terminal_memory_quota_tighten"))
            script.append(_e("RECONNECT", rid, reason="链路恢复", basis="connection_restored"))
            script.append(_e("PULL", rid, max_shards=window))
            script.append(_e("ACK", rid, shard_index=pos + count - 1, cumulative=True))
            pos += count
        while pos < total_shards:
            count = min(window, total_shards - pos)
            script.append(_e("PULL", rid, max_shards=count))
            if pos + count < total_shards:
                script.append(_e("ACK", rid, shard_index=pos + count - 1, cumulative=True))
            else:
                script.append(_e("ABANDON", rid, reason_code="ANALYST_ABANDON", reason="分析员取消该长时段请求", basis="analyst_request_cancel"))
            pos += count
        return script

    pos = 0
    if has_pause and pos + window < total_shards:
        first = min(window, total_shards)
        script.append(_e("PULL", rid, max_shards=first))
        script.append(_e("ACK", rid, shard_index=first - 1, cumulative=True))
        pos = first
        count = min(window, total_shards - pos)
        script.append(_e("PULL", rid, max_shards=count))
        script.append(_e("PAUSE", rid, reason_code="ANALYST_PAUSE", reason="取用节奏变慢后暂停", basis="analyst_pause_event"))
        script.append(_e("RESUME", rid, reason="暂停结束"))
        script.append(_e("ACK", rid, shard_index=pos + count - 1, cumulative=True))
        pos += count

    if has_disconnect:
        cut = max(pos, min(total_shards - window, ((pos + total_shards // 2) // window) * window))
        part, pos = _acked_burst(rid, pos, cut, window)
        script.extend(part)
        count = min(window, total_shards - pos)
        if count > 0:
            script.append(_e("PULL", rid, max_shards=count))
            script.append(_e("DISCONNECT", rid, reason_code="LINK_RESET", reason="中途连接断开", basis="consumer_event:connection_reset"))
            if has_quota:
                script.append(_e("QUOTA", rid, reason_code="QUOTA_TIGHTEN", memory_limit_bytes=256 * 1024, basis="quota_tighten_interleaved_with_outage"))
            script.append(_e("RECONNECT", rid, reason="重新续取", basis="connection_restored"))
            script.append(_e("PULL", rid, max_shards=window))
            script.append(_e("ACK", rid, shard_index=pos + count - 1, cumulative=True))
            pos += count
    elif has_quota:
        count = min(window, total_shards - pos)
        if count > 0:
            script.append(_e("PULL", rid, max_shards=count))
            script.append(_e("QUOTA", rid, reason_code="MEMORY_QUOTA_TIGHTEN", memory_limit_bytes=256 * 1024, basis="terminal_memory_quota_decision"))
            if has_pause:
                script.append(_e("PAUSE", rid, reason_code="QUOTA_PAUSE", basis="pause_during_quota"))
                script.append(_e("RESUME", rid))
            script.append(_e("PULL", rid, max_shards=window))
            script.append(_e("ACK", rid, shard_index=pos + count - 1, cumulative=True))
            pos += count

    part, pos = _acked_burst(rid, pos, total_shards, window)
    script.extend(part)
    return script


def _build_probe_script(request: QueryRequest, total_shards: int) -> list[dict[str, Any]]:
    rid = request.request_id
    script = [_e("START", rid)]
    part, _ = _acked_burst(rid, 0, total_shards, request.max_inflight_shards)
    script.extend(part)
    return script


def generate_dataset(scale: str = "smoke", out: str | Path | None = None, seed: int | None = None) -> dict[str, Any]:
    if scale not in SCALES:
        raise ValueError(f"unknown scale {scale}; choose one of {sorted(SCALES)}")
    config = dict(SCALES[scale])
    if seed is not None:
        config["seed"] = int(seed)
    output = Path(out) if out else Path("data") / scale
    output.mkdir(parents=True, exist_ok=True)
    observation_paths, thresholds, _ = _generate_observations(output, config, int(config["seed"]))
    requests = _make_requests(config, int(config["seed"]))

    snapshot_path = output / "snapshot.sqlite3"
    build_snapshot(observation_paths, snapshot_path, thresholds, source_root=output)
    with SnapshotStore(snapshot_path) as store:
        plans = {request.request_id: store.plan(request) for request in requests}

    request_rows = []
    for request in requests:
        request_rows.append({
            "request_id": request.request_id,
            "station_ids": request.station_ids or ["ALL"],
            "channels": request.channels or ["ALL"],
            "start_at": __import__("buoy_pager.contract", fromlist=["format_timestamp"]).format_timestamp(request.start_ts),
            "end_at": __import__("buoy_pager.contract", fromlist=["format_timestamp"]).format_timestamp(request.end_ts),
            "kinds": request.kinds,
            "page_size": request.page_size,
            "memory_limit_bytes": request.memory_limit_bytes,
            "max_inflight_shards": request.max_inflight_shards,
            "retained_shard_limit": request.retained_shard_limit,
            "seed": request.seed,
            "hit_record_count_after_snapshot": plans[request.request_id].hit_count,
            "total_shards_after_snapshot": plans[request.request_id].total_shards,
        })
    _write_jsonl(output / "requests" / "requests.jsonl", request_rows)

    probe_count = min(4, len(requests))
    main_requests = requests[:-probe_count] if probe_count else requests
    probe_requests = requests[-probe_count:] if probe_count else []
    rng = random.Random(int(config["seed"]) + 2026)
    specs: list[dict[str, Any]] = []
    scripts = {request.request_id: _build_main_script(request, plans[request.request_id].total_shards, index, len(main_requests), rng) for index, request in enumerate(main_requests)}
    queues = {rid: list(script) for rid, script in scripts.items()}
    while any(queues.values()):
        for request in main_requests:
            queue = queues[request.request_id]
            if queue:
                specs.append(queue.pop(0))
    for request in probe_requests:
        specs.extend(_build_probe_script(request, plans[request.request_id].total_shards))

    event_rows: list[dict[str, Any]] = []
    for order, spec in enumerate(specs, 1):
        row = dict(spec)
        row["event_id"] = f"E{order:06d}"
        row["logical_time"] = order
        event_rows.append(row)
    _write_jsonl(output / "events" / "consumption_events.jsonl", event_rows)

    scenario_counts = {
        "requests": len(requests),
        "main_requests": len(main_requests),
        "post_abandon_probe_requests": len(probe_requests),
        "events": len(event_rows),
        "abandoned_request_ids": [request.request_id for index, request in enumerate(main_requests) if index in {3, 11, len(main_requests) // 2, len(main_requests) - 2}],
        "disconnect_request_ids": [request.request_id for index, request in enumerate(main_requests) if index in {1, 5, 9, 14, 20, 27, 34, 41, 48, 55, 62, 69, 74} and plans[request.request_id].total_shards > request.max_inflight_shards * 3],
    }
    manifest = {
        "scale": scale,
        "generated_at": now_iso(),
        "seed": int(config["seed"]),
        "config": config,
        "base_date": "2026-10-01",
        "observation_files": len(observation_paths),
        "observation_records": sum(int(path.stat().st_size) for path in observation_paths),
        "snapshot": str(snapshot_path),
        "scenario": scenario_counts,
        "request_hit_counts": {rid: plan.hit_count for rid, plan in plans.items()},
        "request_shard_counts": {rid: plan.total_shards for rid, plan in plans.items()},
        "input_layout": {
            "observations": "observations/station=<ST>/date=<YYYY-MM-DD>/records.jsonl",
            "thresholds": "thresholds/channel_thresholds.jsonl",
            "requests": "requests/requests.jsonl",
            "events": "events/consumption_events.jsonl",
        },
    }
    atomic_write_json(output / "dataset_manifest.json", manifest)
    return manifest
