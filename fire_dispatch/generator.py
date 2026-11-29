"""Deterministic in-repository sample and event-stream generation."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Dict, List, Sequence, Tuple

from .model import (
    DEADLINE_BY_LEVEL,
    VEHICLE_TYPES,
    Event,
    Incident,
    Station,
)
from .rng import DeterministicRNG


DISTRICTS: Tuple[str, ...] = ("D1", "D2", "D3")
DISTRICT_NAMES: Dict[str, str] = {"D1": "东城", "D2": "西城", "D3": "南城"}
GRID_COUNT = 4
INCIDENTS_PER_BATCH = 4


@dataclass
class SampleWorld:
    seed: int
    batches: int
    initial_stations: List[Station]
    travel_minutes: Dict[str, Dict[str, int]]
    events: List[Event]
    districts: List[str]
    grids_by_district: Dict[str, List[str]]

    def grid_district(self, grid: str) -> str:
        return grid.split("-", 1)[0]

    def grid_list(self) -> List[str]:
        result: List[str] = []
        for district in self.districts:
            result.extend(self.grids_by_district[district])
        return result


def _station_seed_blocks(seed: int) -> List[Tuple[str, str, int, str]]:
    blocks: List[Tuple[str, str, int, str]] = []
    station_number = 1
    for district in DISTRICTS:
        for local_number in range(1, 4):
            station_id = "S%02d" % station_number
            name = "%s消防站%d号" % (DISTRICT_NAMES[district], local_number)
            blocks.append(
                (station_id, district, seed + station_number * 100003, name)
            )
            station_number += 1
    return blocks


def _make_stations(seed: int) -> List[Station]:
    stations: List[Station] = []
    for station_id, district, block_seed, name in _station_seed_blocks(seed):
        rng = DeterministicRNG(block_seed)
        vehicles = {
            "pump": rng.randint(2, 3),
            "ladder": rng.randint(1, 2),
            "water_tanker": rng.randint(1, 2),
            "supply": rng.randint(1, 2),
        }
        personnel = rng.randint(16, 24)
        stations.append(
            Station(
                station_id=station_id,
                name=name,
                district=district,
                vehicles=vehicles,
                personnel=personnel,
            )
        )
    return stations


def _make_travel_matrix(
    seed: int, stations: Sequence[Station]
) -> Tuple[Dict[str, Dict[str, int]], Dict[str, List[str]]]:
    grids_by_district: Dict[str, List[str]] = {}
    for district in DISTRICTS:
        grids_by_district[district] = [
            "%s-G%d" % (district, number) for number in range(1, GRID_COUNT + 1)
        ]

    rng = DeterministicRNG(seed ^ 0xD1A7C0DE)
    matrix: Dict[str, Dict[str, int]] = {}
    for station in stations:
        matrix[station.station_id] = {}
        local_index = int(station.station_id[1:]) - 1
        for district in DISTRICTS:
            for grid_index, grid in enumerate(grids_by_district[district]):
                if district != station.district:
                    travel = rng.randint(12, 22)
                elif grid_index == GRID_COUNT - 1:
                    # The last grid in each district is deliberately remote.  It
                    # exercises distance attribution for level-1 incidents.
                    travel = rng.randint(9, 15)
                else:
                    travel = 2 + ((local_index + grid_index * 2) % 4) + rng.randint(0, 2)
                matrix[station.station_id][grid] = travel
    return matrix, grids_by_district


def _incident_from_data(data: Dict[str, Any]) -> Incident:
    return Incident(
        incident_id=str(data["incident_id"]),
        kind=str(data["kind"]),
        district=str(data["district"]),
        grid=str(data["grid"]),
        received_at=int(data["received_at"]),
        level=int(data["level"]),
        trapped=bool(data["trapped"]),
        primary_vehicle_type=str(data["primary_vehicle_type"]),
        required_support=int(data["required_support"]),
        required_water=int(data["required_water"]),
        duration_minutes=int(data["duration_minutes"]),
        batch=int(data["batch"]),
    )


def _incident_data(incident: Incident) -> Dict[str, Any]:
    return {
        "incident_id": incident.incident_id,
        "kind": incident.kind,
        "district": incident.district,
        "grid": incident.grid,
        "received_at": incident.received_at,
        "level": incident.level,
        "trapped": incident.trapped,
        "primary_vehicle_type": incident.primary_vehicle_type,
        "required_support": incident.required_support,
        "required_water": incident.required_water,
        "duration_minutes": incident.duration_minutes,
        "batch": incident.batch,
    }


def _make_incident(
    rng: DeterministicRNG,
    incident_number: int,
    batch: int,
    received_at: int,
    grids_by_district: Dict[str, List[str]],
) -> Incident:
    kind = rng.choice(("住宅", "商业", "工业", "高层", "仓储"))
    district = rng.choice(DISTRICTS)
    if kind == "仓储":
        grid_index = GRID_COUNT - 1
        level = 1 if rng.chance(3, 5) else rng.randint(2, 3)
    else:
        grid_index = rng.randint(0, GRID_COUNT - 1)
        level = rng.randint(1, 3)
    trapped = rng.chance(2, 5)
    primary_vehicle_type = "ladder" if kind == "高层" else "pump"
    support = 4 - level + (1 if trapped else 0)
    water = 1 + (1 if kind == "仓储" and trapped else 0)
    duration = 20 + (4 - level) * 2 + (4 if trapped else 0) + rng.randint(0, 8)
    grid = grids_by_district[district][grid_index]
    incident_id = "INC%04d" % incident_number
    return Incident(
        incident_id=incident_id,
        kind=kind,
        district=district,
        grid=grid,
        received_at=received_at,
        level=level,
        trapped=trapped,
        primary_vehicle_type=primary_vehicle_type,
        required_support=support,
        required_water=water,
        duration_minutes=duration,
        batch=batch,
    )


def _vehicle_pairs(stations: Sequence[Station]) -> List[Tuple[str, str]]:
    pairs: List[Tuple[str, str]] = []
    for station in stations:
        for vehicle_type in VEHICLE_TYPES:
            if station.vehicles[vehicle_type] > 0:
                pairs.append((station.station_id, vehicle_type))
    return pairs


def _vehicle_remove_event(
    rng: DeterministicRNG,
    event_id: str,
    at: int,
    batch: int,
    stations: Sequence[Station],
) -> Tuple[Event, Tuple[str, str]]:
    pairs = _vehicle_pairs(stations)
    station_id, vehicle_type = rng.choice(pairs)
    event = Event(
        event_id=event_id,
        at=at,
        kind="vehicle_change",
        batch=batch,
        data={
            "station_id": station_id,
            "vehicle_type": vehicle_type,
            "delta": -1,
            "reason": "maintenance",
        },
    )
    return event, (station_id, vehicle_type)


def _vehicle_restore_event(
    rng: DeterministicRNG,
    event_id: str,
    at: int,
    batch: int,
    removed_pool: Sequence[Tuple[str, str]],
) -> Event:
    station_id, vehicle_type = rng.choice(removed_pool)
    return Event(
        event_id=event_id,
        at=at,
        kind="vehicle_change",
        batch=batch,
        data={
            "station_id": station_id,
            "vehicle_type": vehicle_type,
            "delta": 1,
            "reason": "repair_complete",
        },
    )


def _personnel_change_event(
    rng: DeterministicRNG,
    event_id: str,
    at: int,
    batch: int,
    stations: Sequence[Station],
) -> Event:
    station = rng.choice(list(stations))
    delta = rng.choice((-3, -2, 2, 3))
    return Event(
        event_id=event_id,
        at=at,
        kind="personnel_change",
        batch=batch,
        data={
            "station_id": station.station_id,
            "delta": delta,
            "reason": "shift_roster",
        },
    )


def generate_sample(seed: int, batches: int) -> SampleWorld:
    if seed < 0:
        raise ValueError("seed must be non-negative")
    if batches < 1 or batches > 50:
        raise ValueError("batches must be in [1, 50]")

    initial_stations = _make_stations(seed)
    travel_minutes, grids_by_district = _make_travel_matrix(seed, initial_stations)
    rng = DeterministicRNG(seed ^ 0x5EEDBEEF)

    # A working copy is only used to keep maintenance events from selecting an
    # already empty vehicle pool.  The authoritative mutations are replayed.
    generator_stations = [station.clone() for station in initial_stations]
    events: List[Event] = []
    incident_number = 1
    event_number = 1
    removed_vehicle_pool: List[Tuple[str, str]] = []

    for batch in range(batches):
        base = batch * 36
        for incident_offset in (0, 5, 9, 14):
            incident = _make_incident(
                rng,
                incident_number,
                batch,
                base + incident_offset,
                grids_by_district,
            )
            events.append(
                Event(
                    event_id="EVT%04d" % event_number,
                    at=incident.received_at,
                    kind="incident_arrival",
                    batch=batch,
                    data=_incident_data(incident),
                )
            )
            incident_number += 1
            event_number += 1

        event, removed_vehicle = _vehicle_remove_event(
            rng,
            "EVT%04d" % event_number,
            base + 7,
            batch,
            generator_stations,
        )
        station = next(
            item
            for item in generator_stations
            if item.station_id == event.data["station_id"]
        )
        station.vehicles[event.data["vehicle_type"]] -= 1
        removed_vehicle_pool.append(removed_vehicle)
        events.append(event)
        event_number += 1

        event = _vehicle_restore_event(
            rng,
            "EVT%04d" % event_number,
            base + 19,
            batch,
            removed_vehicle_pool,
        )
        station = next(
            item
            for item in generator_stations
            if item.station_id == event.data["station_id"]
        )
        station.vehicles[event.data["vehicle_type"]] += 1
        removed_vehicle_pool.remove(
            (str(event.data["station_id"]), str(event.data["vehicle_type"]))
        )
        events.append(event)
        event_number += 1

        event = _personnel_change_event(
            rng,
            "EVT%04d" % event_number,
            base + 11,
            batch,
            generator_stations,
        )
        station = next(
            item
            for item in generator_stations
            if item.station_id == event.data["station_id"]
        )
        station.personnel += int(event.data["delta"])
        station.personnel = max(8, station.personnel)
        events.append(event)
        event_number += 1

    events.sort(key=lambda event: event.card())
    return SampleWorld(
        seed=seed,
        batches=batches,
        initial_stations=initial_stations,
        travel_minutes=travel_minutes,
        events=events,
        districts=list(DISTRICTS),
        grids_by_district=grids_by_district,
    )


def apply_event(
    stations: Dict[str, Station],
    incidents: Dict[str, Incident],
    event: Event,
) -> None:
    if event.kind == "incident_arrival":
        incident = _incident_from_data(event.data)
        incidents[incident.incident_id] = incident
        return

    station = stations[str(event.data["station_id"])]
    if event.kind == "vehicle_change":
        vehicle_type = str(event.data["vehicle_type"])
        delta = int(event.data["delta"])
        station.vehicles[vehicle_type] = max(0, station.vehicles[vehicle_type] + delta)
        return
    if event.kind == "personnel_change":
        delta = int(event.data["delta"])
        station.personnel = max(8, station.personnel + delta)
        return
    raise ValueError("unknown event kind: %s" % event.kind)


def deadline_for_level(level: int) -> int:
    return DEADLINE_BY_LEVEL[level]
