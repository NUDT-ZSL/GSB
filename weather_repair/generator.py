"""固定种子确定性输入夹具生成。"""

from __future__ import annotations

import hashlib
import json
import random
from pathlib import Path
from typing import Any

from .constants import DEFAULT_SEED
from .models import make_record_key


STATIONS = [
    {"station_id": "ST-N01", "name": "城北观测站", "region": "北区"},
    {"station_id": "ST-N02", "name": "河东观测站", "region": "东区"},
    {"station_id": "ST-N03", "name": "山南观测站", "region": "南区"},
    {"station_id": "ST-N04", "name": "海港观测站", "region": "沿海区"},
]

REPLICAS = [
    {"replica_id": "R-A", "priority": 10, "region": "北区", "initial_status": "online"},
    {"replica_id": "R-B", "priority": 20, "region": "南区", "initial_status": "online"},
    {"replica_id": "R-C", "priority": 30, "region": "西区", "initial_status": "faulted"},
]

TIMES = [
    "2026-11-29T00:00:00Z",
    "2026-11-29T01:00:00Z",
    "2026-11-29T02:00:00Z",
    "2026-11-29T03:00:00Z",
]

SCENARIOS = [
    "equal",
    "b_dom",
    "concurrent",
    "a_dom",
    "concurrent",
    "equal",
    "b_dom",
    "concurrent",
    "b_dom",
    "b_dom",
    "concurrent",
    "equal",
    "equal",
    "concurrent",
    "a_dom",
    "b_dom",
]


def _stable_json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _sha256_text(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def _value_for(
    rng: random.Random, station_id: str, observed_at: str, variant: str
) -> dict[str, Any]:
    pressure = round(rng.uniform(995.0, 1017.0), 2)
    precipitation = round(rng.uniform(0.0, 18.0), 2)
    temperature = round(rng.uniform(-4.0, 24.0), 2)
    if variant == "a":
        pressure -= 0.35
        precipitation += 0.20
    elif variant == "b":
        pressure += 0.40
        precipitation -= 0.15
    elif variant == "c":
        pressure += 0.90
        precipitation += 0.30
        temperature += 0.15
    return {
        "pressure_hpa": round(pressure, 2),
        "precipitation_mm": max(0.0, round(precipitation, 2)),
        "temperature_c": temperature,
        "station_id": station_id,
        "observed_at": observed_at,
    }


def _version(
    version_id: str,
    station_id: str,
    observed_at: str,
    writer: str,
    seq: int,
    parent_id: str | None,
    parent_vector: dict[str, int],
    vector: dict[str, int],
    value: dict[str, Any],
) -> dict[str, Any]:
    return {
        "version_id": version_id,
        "station_id": station_id,
        "observed_at": observed_at,
        "writer_replica": writer,
        "seq": seq,
        "parent_version_id": parent_id,
        "parent_vector": parent_vector,
        "vector": vector,
        "value": value,
    }


def _log(
    entry_id: str,
    replica_id: str,
    station_id: str,
    observed_at: str,
    log_seq: int,
    action: str,
    version: dict[str, Any],
    availability: bool = True,
) -> dict[str, Any]:
    return {
        "entry_id": entry_id,
        "replica_id": replica_id,
        "station_id": station_id,
        "observed_at": observed_at,
        "log_seq": log_seq,
        "action": action,
        "availability": availability,
        "version": version,
    }


def build_fixture(seed: int = DEFAULT_SEED) -> dict[str, Any]:
    rng = random.Random(seed)
    observations: list[dict[str, Any]] = []
    logs: list[dict[str, Any]] = []
    versions: dict[str, dict[str, Any]] = {}
    valid_heads: dict[tuple[str, str, str], str] = {}

    def register_log(entry: dict[str, Any]) -> None:
        logs.append(entry)
        version = entry["version"]
        existing = versions.get(version["version_id"])
        if existing is None:
            versions[version["version_id"]] = version

    def add_log(
        replica_id: str,
        station_id: str,
        observed_at: str,
        log_seq: int,
        action: str,
        version: dict[str, Any],
        availability: bool = True,
    ) -> None:
        entry_id = f"LOG-{replica_id}-{station_id}-{observed_at[11:16].replace(':','')}-{log_seq}"
        register_log(
            _log(
                entry_id,
                replica_id,
                station_id,
                observed_at,
                log_seq,
                action,
                version,
                availability,
            )
        )
        if availability:
            valid_heads[(replica_id, station_id, observed_at)] = version["version_id"]

    scenario_index = 0
    for station in STATIONS:
        for observed_at in TIMES:
            station_id = station["station_id"]
            scenario = SCENARIOS[scenario_index]
            scenario_index += 1
            key_time = observed_at[11:16].replace(":", "")
            prefix = f"V-{station_id}-{key_time}"

            value_a = _value_for(rng, station_id, observed_at, "a")
            value_b = _value_for(rng, station_id, observed_at, "b")
            value_a2 = _value_for(rng, station_id, observed_at, "b")

            v_a1 = _version(
                f"{prefix}-A1", station_id, observed_at, "R-A", 1, None, {}, {"R-A": 1}, value_a
            )
            v_a2 = _version(
                f"{prefix}-A2",
                station_id,
                observed_at,
                "R-A",
                2,
                v_a1["version_id"],
                {"R-A": 1},
                {"R-A": 2},
                value_a2,
            )
            v_b1 = _version(
                f"{prefix}-B1", station_id, observed_at, "R-B", 1, None, {}, {"R-B": 1}, value_b
            )
            v_b2 = _version(
                f"{prefix}-B2",
                station_id,
                observed_at,
                "R-B",
                1,
                v_a1["version_id"],
                {"R-A": 1},
                {"R-A": 1, "R-B": 1},
                value_b,
            )
            v_a3 = _version(
                f"{prefix}-A3",
                station_id,
                observed_at,
                "R-A",
                1,
                v_b1["version_id"],
                {"R-B": 1},
                {"R-A": 1, "R-B": 1},
                value_a2,
            )

            if scenario == "equal":
                add_log("R-A", station_id, observed_at, 1, "write", v_a1)
                add_log("R-B", station_id, observed_at, 1, "sync", v_a1)
                truth = v_a1
            elif scenario == "b_dom":
                add_log("R-A", station_id, observed_at, 1, "write", v_a1)
                add_log("R-B", station_id, observed_at, 1, "sync", v_a1)
                add_log("R-B", station_id, observed_at, 2, "write", v_b2)
                truth = v_b2
            elif scenario == "a_dom":
                add_log("R-A", station_id, observed_at, 1, "sync", v_b1)
                add_log("R-A", station_id, observed_at, 2, "write", v_a3)
                add_log("R-B", station_id, observed_at, 1, "write", v_b1)
                truth = v_a3
            elif scenario == "concurrent":
                add_log("R-A", station_id, observed_at, 1, "write", v_a1)
                add_log("R-B", station_id, observed_at, 1, "write", v_b1)
                truth = v_b1
            else:
                raise AssertionError(f"未知场景 {scenario}")

            observations.append(
                {
                    "event_id": f"OBS-{station_id}-{key_time}",
                    "station_id": station_id,
                    "observed_at": observed_at,
                    "source_replica": truth["writer_replica"],
                    "operational": True,
                    "value": dict(truth["value"]),
                }
            )

    bad_parent_event = {
        "event_id": "OBS-INVALID-PARENT",
        "station_id": "ST-N01",
        "observed_at": "2026-11-29T00:15:00Z",
        "source_replica": "R-A",
        "operational": False,
        "value": _value_for(rng, "ST-N01", "2026-11-29T00:15:00Z", "a"),
    }
    observations.append(bad_parent_event)
    bad_parent_version = _version(
        "V-INVALID-PARENT-01",
        "ST-N01",
        "2026-11-29T00:15:00Z",
        "R-A",
        2,
        "V-MISSING-PARENT",
        {"R-A": 1},
        {"R-A": 2},
        {"pressure_hpa": 900.0, "precipitation_mm": 99.0},
    )
    register_log(
        _log(
            "LOG-INVALID-PARENT",
            "R-A",
            "ST-N01",
            "2026-11-29T00:15:00Z",
            1,
            "write",
            bad_parent_version,
        )
    )

    regression_time = "2026-11-29T03:15:00Z"
    observations.append(
        {
            "event_id": "OBS-INVALID-REGRESSION",
            "station_id": "ST-N01",
            "observed_at": regression_time,
            "source_replica": "R-A",
            "operational": False,
            "value": _value_for(rng, "ST-N01", regression_time, "a"),
        }
    )
    reg_a1 = _version(
        "V-INVALID-REG-PARENT1",
        "ST-N01",
        regression_time,
        "R-A",
        1,
        None,
        {},
        {"R-A": 1},
        _value_for(rng, "ST-N01", regression_time, "a"),
    )
    reg_a2 = _version(
        "V-INVALID-REG-PARENT2",
        "ST-N01",
        regression_time,
        "R-A",
        2,
        "V-INVALID-REG-PARENT1",
        {"R-A": 1},
        {"R-A": 2},
        _value_for(rng, "ST-N01", regression_time, "b"),
    )
    register_log(_log("LOG-INVALID-REG-A1", "R-A", "ST-N01", regression_time, 1, "write", reg_a1))
    register_log(
        _log(
            "LOG-INVALID-REG-C1",
            "R-C",
            "ST-N01",
            regression_time,
            1,
            "sync",
            reg_a2,
            False,
        )
    )
    register_log(_log("LOG-INVALID-REG-A2", "R-A", "ST-N01", regression_time, 2, "write", reg_a2))
    bad_regression = _version(
        "V-INVALID-REGRESSION-01",
        "ST-N01",
        regression_time,
        "R-A",
        1,
        "V-INVALID-REG-PARENT2",
        {"R-A": 2},
        {"R-A": 1},
        {"pressure_hpa": 850.0, "precipitation_mm": 120.0},
    )
    register_log(
        _log(
            "LOG-INVALID-REGRESSION",
            "R-A",
            "ST-N01",
            regression_time,
            3,
            "write",
            bad_regression,
        )
    )

    station_rows = list(STATIONS)
    station_rows.append(
        {"station_id": "ST-N02", "name": "重复编号测站", "region": "重复区域"}
    )

    recovery_events = [
        {
            "event_id": "REC-01",
            "station_id": "ST-N01",
            "from_time": "2026-11-29T00:00:00Z",
            "to_time": "2026-11-29T02:00:00Z",
            "recovered_replica": "R-C",
        },
        {
            "event_id": "REC-02",
            "station_id": "ST-N03",
            "from_time": "2026-11-29T01:00:00Z",
            "to_time": "2026-11-29T03:00:00Z",
            "recovered_replica": "R-C",
        },
    ]

    recovery_times = {
        ("ST-N01", "2026-11-29T00:00:00Z"),
        ("ST-N01", "2026-11-29T01:00:00Z"),
        ("ST-N01", "2026-11-29T02:00:00Z"),
        ("ST-N03", "2026-11-29T01:00:00Z"),
        ("ST-N03", "2026-11-29T02:00:00Z"),
        ("ST-N03", "2026-11-29T03:00:00Z"),
    }

    for station in STATIONS:
        for observed_at in TIMES:
            station_id = station["station_id"]
            if (station_id, observed_at) not in recovery_times:
                continue
            key_time = observed_at[11:16].replace(":", "")
            prefix = f"V-{station_id}-{key_time}"
            base_a1 = versions[f"{prefix}-A1"]
            if station_id == "ST-N01" and observed_at == "2026-11-29T02:00:00Z":
                c_value = _value_for(rng, station_id, observed_at, "c")
                c_version = _version(
                    f"{prefix}-C1",
                    station_id,
                    observed_at,
                    "R-C",
                    1,
                    base_a1["version_id"],
                    {"R-A": 1},
                    {"R-A": 1, "R-C": 1},
                    c_value,
                )
                action = "write"
            else:
                c_version = base_a1
                action = "sync"
            register_log(
                _log(
                    f"LOG-R-C-{station_id}-{key_time}-1",
                    "R-C",
                    station_id,
                    observed_at,
                    1,
                    action,
                    c_version,
                    False,
                )
            )

    fixture = {
        "metadata": {
            "seed": seed,
            "schema": "weather-repair-fixture-v1",
            "logical_date": "2026-11-29",
            "description": "确定性测站、观测事件、副本日志与分区恢复事件",
        },
        "stations": station_rows,
        "replicas": REPLICAS,
        "observations": observations,
        "replica_logs": logs,
        "recovery_events": recovery_events,
    }
    fixture["metadata"]["input_sha256"] = _sha256_text(_stable_json(fixture))
    return fixture


def write_fixture(fixture: dict[str, Any], directory: str | Path) -> dict[str, str]:
    path = Path(directory)
    path.mkdir(parents=True, exist_ok=True)
    names = {
        "stations": "stations.json",
        "replicas": "replicas.json",
        "observations": "observations.json",
        "replica_logs": "replica_logs.json",
        "recovery_events": "recovery_events.json",
    }
    written: dict[str, str] = {}
    for key, filename in names.items():
        target = path / filename
        target.write_text(
            json.dumps(fixture[key], ensure_ascii=False, indent=2, sort_keys=True) + "\n",
            encoding="utf-8",
        )
        written[key] = str(target)
    manifest = path / "manifest.json"
    manifest.write_text(
        json.dumps(fixture["metadata"], ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    written["manifest"] = str(manifest)
    return written


def fixture_exists(directory: str | Path) -> bool:
    path = Path(directory)
    required = [
        "stations.json",
        "replicas.json",
        "observations.json",
        "replica_logs.json",
        "recovery_events.json",
    ]
    return all((path / filename).is_file() for filename in required)


def ensure_fixture(directory: str | Path, seed: int = DEFAULT_SEED) -> dict[str, str]:
    path = Path(directory)
    if fixture_exists(path):
        manifest = json.loads((path / "manifest.json").read_text(encoding="utf-8"))
        if int(manifest.get("seed", -1)) != int(seed):
            raise ValueError(
                f"夹具目录 {path} 使用种子 {manifest.get('seed')}，与请求种子 {seed} 不一致"
            )
        return {key: str(path / name) for key, name in {
            "stations": "stations.json",
            "replicas": "replicas.json",
            "observations": "observations.json",
            "replica_logs": "replica_logs.json",
            "recovery_events": "recovery_events.json",
            "manifest": "manifest.json",
        }.items()}
    fixture = build_fixture(seed)
    return write_fixture(fixture, path)


def record_key(station_id: str, observed_at: str) -> str:
    return make_record_key(station_id, observed_at)
