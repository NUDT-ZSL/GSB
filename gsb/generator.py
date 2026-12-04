"""Deterministic event stream and query workload generation."""

from __future__ import annotations

import json
import random
from pathlib import Path
from typing import Any, Iterable


FLIGHT_PREFIXES = ["CA", "MU", "CZ", "HU", "MF", "ZH"]


def _weighted_choice(rng: random.Random, ids: list[str], weights: list[float]) -> str:
    return rng.choices(ids, weights=weights, k=1)[0]


def _flight_number(rng: random.Random) -> str:
    return f"{rng.choice(FLIGHT_PREFIXES)}{rng.randint(1000, 9999)}"


def _make_event(
    rng: random.Random,
    arrival_seq: int,
    team: str,
    service_type: str,
    event_time: int,
    batch_id: str,
) -> dict[str, Any]:
    return {
        "arrival_seq": arrival_seq,
        "team": team,
        "service_type": service_type,
        "flight_no": _flight_number(rng),
        "event_time": event_time,
        "batch_id": batch_id,
    }


def _probes(last_seq: int, batch_id: str, rng: random.Random) -> list[dict[str, Any]]:
    return [
        _make_event(rng, last_seq + 1, "T1", "refuel", 1440, batch_id),
        _make_event(rng, last_seq, "T2", "catering", 600, batch_id),
        _make_event(rng, last_seq + 3, "T6", "cleaning", 365, batch_id),
    ]


def generate_base_events(config: dict[str, Any],
                         seed: int | None = None) -> dict[str, Any]:
    seed = config["seed"] if seed is None else seed
    rng = random.Random(seed)
    team_ids = [team["id"] for team in config["teams"]]
    service_ids = [service["id"] for service in config["services"]]
    events: list[dict[str, Any]] = []
    arrival_seq = 1
    period_counts: dict[str, int] = {}

    for period in config["periods"]:
        count = period["planned_record_count"]
        period_counts[period["id"]] = count
        times = sorted(
            period["start"]
            + int((period["end"] - period["start"]) * rng.random())
            for _ in range(count)
        )
        team_weights = [period["team_focus"][team_id] for team_id in team_ids]
        service_weights = [period["service_focus"][service_id] for service_id in service_ids]
        for event_time in times:
            team = _weighted_choice(rng, team_ids, team_weights)
            service_type = _weighted_choice(rng, service_ids, service_weights)
            events.append(
                _make_event(
                    rng,
                    arrival_seq,
                    team,
                    service_type,
                    event_time,
                    "base",
                )
            )
            arrival_seq += 1

    probe_rng = random.Random(seed ^ 0xA0D17)
    probes = _probes(arrival_seq - 1, "base_audit", probe_rng)
    return {
        "batch_id": "base",
        "seed": seed,
        "events": events,
        "probes": probes,
        "period_counts": period_counts,
        "last_arrival_seq": arrival_seq - 1,
    }


def generate_incremental_batch(config: dict[str, Any],
                               start_seq: int) -> dict[str, Any]:
    seed = config["generation"]["incremental_batch_seed"]
    rng = random.Random(seed)
    period_by_id = {period["id"]: period for period in config["periods"]}
    team_ids = [team["id"] for team in config["teams"]]
    service_ids = [service["id"] for service in config["services"]]
    events: list[dict[str, Any]] = []
    arrival_seq = start_seq

    for target in config["incremental"]["target_periods"]:
        period = period_by_id[target["period_id"]]
        count = target["record_count"]
        times = sorted(
            period["start"]
            + int((period["end"] - period["start"]) * rng.random())
            for _ in range(count)
        )
        team_weights = [period["team_focus"][team_id] for team_id in team_ids]
        service_weights = [period["service_focus"][service_id] for service_id in service_ids]
        for event_time in times:
            team = _weighted_choice(rng, team_ids, team_weights)
            service_type = _weighted_choice(rng, service_ids, service_weights)
            events.append(
                _make_event(
                    rng,
                    arrival_seq,
                    team,
                    service_type,
                    event_time,
                    config["incremental"]["batch_id"],
                )
            )
            arrival_seq += 1

    probe_rng = random.Random(seed ^ 0xB47C)
    probes = _probes(arrival_seq - 1, f"{config['incremental']['batch_id']}_audit", probe_rng)
    return {
        "batch_id": config["incremental"]["batch_id"],
        "seed": seed,
        "start_arrival_seq": start_seq,
        "events": events,
        "probes": probes,
        "period_counts": {
            target["period_id"]: target["record_count"]
            for target in config["incremental"]["target_periods"]
        },
        "last_arrival_seq": arrival_seq - 1,
    }


def write_jsonl(path: Path, records: Iterable[dict[str, Any]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as handle:
        for record in records:
            handle.write(json.dumps(record, ensure_ascii=False, sort_keys=True))
            handle.write("\n")


def read_jsonl(path: Path) -> list[dict[str, Any]]:
    records: list[dict[str, Any]] = []
    with path.open("r", encoding="utf-8") as handle:
        for line in handle:
            line = line.strip()
            if line:
                records.append(json.loads(line))
    return records
