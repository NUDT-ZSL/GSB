"""Deterministic generated scenario used by the CLI and tests."""

import random

from .astronomy import (
    equatorial_from_horizontal,
    local_sidereal_time_degrees,
    normalize_degrees,
    visibility_threshold_deg,
)


DEFAULT_SEED = 20261130
DEFAULT_NIGHT_DATE = "2026-11-30"
UTC_OFFSET_HOURS = 8.0

STATION_SPECS = [
    {
        "station_id": "DOME-A",
        "name": "穹幕厅 A",
        "kind": "dome",
        "latitude_deg": 39.9042,
        "longitude_deg": 116.4074,
        "open_minute": 18 * 60 + 30,
        "close_minute": 20 * 60,
        "fov_half_angle_deg": 8.0,
        "expected_minute": 18 * 60 + 30,
        "target_id": "T01",
        "target_altitude_deg": 49.0,
        "target_azimuth_deg": 176.0,
        "magnitude": 0.9,
        "turn_azimuth_deg": 1.4,
        "turn_altitude_deg": -0.8,
        "depends_on": [],
    },
    {
        "station_id": "PLAZA-B",
        "name": "户外观测点 B",
        "kind": "outdoor",
        "latitude_deg": 39.9500,
        "longitude_deg": 116.3500,
        "open_minute": 19 * 60 + 10,
        "close_minute": 21 * 60,
        "fov_half_angle_deg": 6.0,
        "expected_minute": 19 * 60 + 10,
        "target_id": "T02",
        "target_altitude_deg": -4.0,
        "target_azimuth_deg": 214.0,
        "magnitude": 4.6,
        "turn_azimuth_deg": 0.0,
        "turn_altitude_deg": 0.0,
        "depends_on": ["DOME-A"],
    },
    {
        "station_id": "RIDGE-C",
        "name": "山脊观测点 C",
        "kind": "outdoor",
        "latitude_deg": 40.0500,
        "longitude_deg": 116.2800,
        "open_minute": 20 * 60 + 30,
        "close_minute": 21 * 60 + 15,
        "fov_half_angle_deg": 7.0,
        "expected_minute": 20 * 60 + 30,
        "target_id": "T03",
        "target_altitude_deg": 42.0,
        "target_azimuth_deg": 232.0,
        "magnitude": 2.2,
        "turn_azimuth_deg": 15.0,
        "turn_altitude_deg": 11.0,
        "depends_on": ["PLAZA-B"],
    },
    {
        "station_id": "GARDEN-D",
        "name": "北侧花园观测点 D",
        "kind": "outdoor",
        "latitude_deg": 39.9800,
        "longitude_deg": 116.3000,
        "open_minute": 21 * 60,
        "close_minute": 21 * 60 + 30,
        "fov_half_angle_deg": 6.0,
        "expected_minute": 21 * 60 + 45,
        "target_id": "T04",
        "target_altitude_deg": -5.0,
        "target_azimuth_deg": 188.0,
        "magnitude": 4.2,
        "turn_azimuth_deg": 0.0,
        "turn_altitude_deg": 0.0,
        "depends_on": ["RIDGE-C"],
    },
    {
        "station_id": "TERRACE-E",
        "name": "东侧露台 E",
        "kind": "outdoor",
        "latitude_deg": 39.9200,
        "longitude_deg": 116.4500,
        "open_minute": 22 * 60,
        "close_minute": 23 * 60 + 30,
        "fov_half_angle_deg": 7.0,
        "expected_minute": 22 * 60,
        "target_id": "T05",
        "target_altitude_deg": 53.0,
        "target_azimuth_deg": 101.0,
        "magnitude": 1.6,
        "turn_azimuth_deg": 0.0,
        "turn_altitude_deg": 0.0,
        "depends_on": ["GARDEN-D"],
    },
]

WALK_SPECS = [
    ("DOME-A", "PLAZA-B", 20),
    ("PLAZA-B", "RIDGE-C", 25),
    ("RIDGE-C", "GARDEN-D", 75),
    ("GARDEN-D", "TERRACE-E", 15),
]

CONSTELLATIONS = [
    "天琴座",
    "天鹅座",
    "天鹰座",
    "仙后座",
    "飞马座",
    "仙女座",
    "御夫座",
    "金牛座",
    "大熊座",
    "猎户座",
]

TARGET_NAMES = [
    "穹顶校准星",
    "低空暗星",
    "山脊导航星",
    "花园参考星",
    "露台目标星",
]


def _target_from_horizontal(
    target_id,
    name,
    constellation,
    magnitude,
    altitude_deg,
    azimuth_deg,
    latitude_deg,
    longitude_deg,
    local_minute,
):
    lst = local_sidereal_time_degrees(
        DEFAULT_NIGHT_DATE,
        local_minute,
        longitude_deg,
        UTC_OFFSET_HOURS,
    )
    ra_deg, dec_deg = equatorial_from_horizontal(
        altitude_deg,
        azimuth_deg,
        latitude_deg,
        lst,
    )
    return {
        "target_id": target_id,
        "name": name,
        "constellation": constellation,
        "ra_deg": ra_deg,
        "ra_hours": ra_deg / 15.0,
        "dec_deg": dec_deg,
        "magnitude": round(magnitude, 2),
        "catalog_epoch": "J2000-compatible synthetic frame",
        "generation_anchor": {
            "local_minute": local_minute,
            "local_time": "{:02d}:{:02d}".format(
                int(local_minute) // 60,
                int(local_minute) % 60,
            ),
            "latitude_deg": latitude_deg,
            "longitude_deg": longitude_deg,
            "desired_altitude_deg": altitude_deg,
            "desired_azimuth_deg": azimuth_deg,
            "visibility_threshold_deg": visibility_threshold_deg(magnitude),
        },
    }


def generate_scenario(seed=DEFAULT_SEED):
    """Generate all stations, catalogue entries, schedules, and operations."""
    rng = random.Random(int(seed))
    stations = []
    catalog = []
    timetable = {}
    actions = []
    planned_turns = {}

    for index, spec in enumerate(STATION_SPECS):
        target_id = spec["target_id"]
        target_altitude = spec["target_altitude_deg"]
        target_azimuth = spec["target_azimuth_deg"]
        magnitude = spec["magnitude"]

        if spec["station_id"] == "PLAZA-B":
            target_altitude += rng.uniform(-1.0, 1.0)
            magnitude += rng.uniform(-0.2, 0.2)
        else:
            target_altitude += rng.uniform(-1.5, 1.5)
            target_azimuth += rng.uniform(-3.0, 3.0)
            magnitude += rng.uniform(-0.2, 0.2)

        constellation = CONSTELLATIONS[(index + rng.randrange(0, 3)) % len(CONSTELLATIONS)]
        target = _target_from_horizontal(
            target_id,
            TARGET_NAMES[index],
            constellation,
            magnitude,
            target_altitude,
            target_azimuth,
            spec["latitude_deg"],
            spec["longitude_deg"],
            spec["expected_minute"],
        )
        catalog.append(target)

        turn_azimuth = spec["turn_azimuth_deg"]
        turn_altitude = spec["turn_altitude_deg"]
        if spec["station_id"] == "DOME-A":
            turn_azimuth += rng.uniform(-0.5, 0.5)
            turn_altitude += rng.uniform(-0.3, 0.3)
        elif spec["station_id"] == "RIDGE-C":
            turn_azimuth += rng.uniform(0.0, 2.0)
            turn_altitude += rng.uniform(0.0, 1.0)

        if spec["station_id"] == "PLAZA-B":
            base_azimuth = normalize_degrees(target_azimuth)
            base_altitude = max(0.0, target_altitude)
        elif spec["station_id"] == "RIDGE-C":
            base_azimuth = normalize_degrees(
                target_azimuth + rng.uniform(-2.0, 2.0)
            )
            base_altitude = target_altitude + rng.uniform(-1.0, 1.0)
        elif spec["station_id"] == "GARDEN-D":
            base_azimuth = normalize_degrees(
                target_azimuth + 20.0 + rng.uniform(0.0, 5.0)
            )
            base_altitude = target_altitude + 18.0
        else:
            base_azimuth = normalize_degrees(target_azimuth - turn_azimuth)
            base_altitude = target_altitude - turn_altitude
        planned_turns[spec["station_id"]] = (turn_azimuth, turn_altitude)
        stations.append(
            {
                "station_id": spec["station_id"],
                "name": spec["name"],
                "kind": spec["kind"],
                "base_azimuth_deg": base_azimuth,
                "base_altitude_deg": base_altitude,
                "fov_half_angle_deg": spec["fov_half_angle_deg"],
                "required_targets": [target_id],
            }
        )
        timetable[spec["station_id"]] = {
            "station_id": spec["station_id"],
            "open_minute": spec["open_minute"],
            "close_minute": spec["close_minute"],
            "latitude_deg": spec["latitude_deg"],
            "longitude_deg": spec["longitude_deg"],
            "depends_on": list(spec["depends_on"]),
        }

    walk_times = [
        {
            "from": source,
            "to": destination,
            "minutes": duration,
        }
        for source, destination, duration in WALK_SPECS
    ]

    step_id = 0
    for index, spec in enumerate(STATION_SPECS):
        station_id = spec["station_id"]
        if index == 0:
            step_id += 1
            actions.append(
                {
                    "step_id": step_id,
                    "type": "turn",
                    "station_id": station_id,
                    "azimuth_delta_deg": planned_turns[station_id][0],
                    "altitude_delta_deg": planned_turns[station_id][1],
                }
            )
        if index > 0:
            previous = STATION_SPECS[index - 1]["station_id"]
            step_id += 1
            actions.append(
                {
                    "step_id": step_id,
                    "type": "walk",
                    "from": previous,
                    "to": station_id,
                    "minutes": next(
                        duration
                        for source, destination, duration in WALK_SPECS
                        if source == previous and destination == station_id
                    ),
                }
            )
            if abs(planned_turns[station_id][0]) > 1e-12 or abs(
                planned_turns[station_id][1]
            ) > 1e-12:
                step_id += 1
                actions.append(
                    {
                        "step_id": step_id,
                        "type": "turn",
                        "station_id": station_id,
                        "azimuth_delta_deg": planned_turns[station_id][0],
                        "altitude_delta_deg": planned_turns[station_id][1],
                    }
                )
        step_id += 1
        actions.append(
            {
                "step_id": step_id,
                "type": "observe",
                "station_id": station_id,
                "target_id": spec["target_id"],
            }
        )

    ridge = next(
        station for station in stations if station["station_id"] == "RIDGE-C"
    )
    modification_delta = round(rng.uniform(10.0, 16.0), 3)
    modification = {
        "kind": "orientation",
        "station_id": "RIDGE-C",
        "field": "base_azimuth_deg",
        "delta_deg": modification_delta,
        "original_value": ridge["base_azimuth_deg"],
        "new_value": normalize_degrees(
            ridge["base_azimuth_deg"] + modification_delta
        ),
        "reason": "策展人将山脊点基准方位向东调整，用于验证站点依赖闭包与增量审计。",
    }

    return {
        "seed": int(seed),
        "metadata": {
            "scenario": "planetarium-night-sky-guidance",
            "night_date": DEFAULT_NIGHT_DATE,
            "utc_offset_hours": UTC_OFFSET_HOURS,
            "time_basis": "local civil minutes after midnight",
            "coordinate_model": "local mean sidereal time + spherical horizontal conversion",
            "visibility_formula": "cap(5, 10 + 3 * magnitude, 80) degrees",
            "fov_rule": "hit only when abs(azimuth error) and abs(altitude error) are both <= fov_half_angle_deg",
            "attribution_priority": [
                "time_conflict",
                "invisible",
                "field_miss",
            ],
            "attribution_note": "Each failed step receives exactly one primary attribution; candidate evidence is deduplicated by category.",
        },
        "stations": stations,
        "catalog": catalog,
        "timetable": timetable,
        "walk_times": walk_times,
        "initial_state": {
            "station_id": "DOME-A",
            "time_minute": 18 * 60 + 30,
            "azimuth_offset_deg": 0.0,
            "altitude_offset_deg": 0.0,
        },
        "actions": actions,
        "modification": modification,
    }
