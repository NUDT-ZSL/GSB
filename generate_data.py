from __future__ import annotations

import argparse
import hashlib
import json
import random
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from dispatch_analytics.io_utils import atomic_write_json, write_csv

SEED = 20261130
LOCAL_TZ = timezone(timedelta(hours=8))
BASE_TIME = datetime(2026, 11, 20, 6, 0, tzinfo=LOCAL_TZ)
V2_BATCH_START = datetime(2026, 11, 22, 0, 0, tzinfo=LOCAL_TZ)
V2_BATCH_END = datetime(2026, 11, 22, 23, 59, 59, tzinfo=LOCAL_TZ)

CENTERS = [
    ("HZ01", "杭州分拨中心", "华东", ["hz-01", "HZ_01", " HZ 01 "], True),
    ("HZ02", "杭州南部分拨中心", "华东", ["HZ-02", "hz_02"], True),
    ("SH01", "上海分拨中心", "华东", ["sh-01", "SH_01"], True),
    ("NJ01", "南京分拨中心", "华东", ["nj_01"], True),
    ("GZ01", "广州分拨中心", "华南", ["gz-01", "GZ_01"], True),
    ("SZ01", "深圳分拨中心", "华南", ["sz-01", "SZ_01"], True),
    ("WH01", "武汉分拨中心", "华中", ["wh_01"], True),
    ("CS01", "长沙分拨中心", "华中", ["cs-01"], True),
    ("CD01", "成都分拨中心", "西南", ["cd_01"], True),
    ("CQ01", "重庆分拨中心", "西南", ["cq-01"], True),
    ("BJ01", "北京分拨中心", "华北", ["bj_01"], True),
    ("TJ01", "天津分拨中心", "华北", ["tj_01"], False),
]

ROUTE_DISTANCES = {
    ("HZ01", "GZ01"): 1280,
    ("HZ01", "SH01"): 185,
    ("HZ01", "BJ01"): 1260,
    ("HZ02", "SZ01"): 1190,
    ("HZ02", "NJ01"): 280,
    ("SH01", "HZ01"): 185,
    ("SH01", "GZ01"): 1460,
    ("SH01", "BJ01"): 1220,
    ("NJ01", "HZ01"): 280,
    ("NJ01", "WH01"): 540,
    ("GZ01", "SZ01"): 145,
    ("GZ01", "HZ01"): 1280,
    ("GZ01", "CD01"): 1560,
    ("SZ01", "GZ01"): 145,
    ("SZ01", "WH01"): 980,
    ("WH01", "CS01"): 350,
    ("WH01", "SH01"): 760,
    ("CS01", "GZ01"): 680,
    ("CS01", "CQ01"): 890,
    ("CD01", "CQ01"): 310,
    ("CD01", "BJ01"): 1810,
    ("CQ01", "GZ01"): 1320,
    ("BJ01", "TJ01"): 135,
    ("TJ01", "SH01"): 1160,
}


def _timestamp(value: datetime) -> str:
    return value.isoformat(timespec="seconds")


def _alias_for(rng: random.Random, canonical: str, aliases: list[str]) -> str:
    roll = rng.random()
    if roll < 0.34:
        return canonical
    return rng.choice(aliases)


def build_centers() -> list[dict[str, Any]]:
    return [
        {
            "center_code": code,
            "center_name": name,
            "region": region,
            "aliases": "|".join(aliases),
            "active": active,
        }
        for code, name, region, aliases, active in CENTERS
    ]


def build_routes() -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for index, ((origin, destination), distance) in enumerate(ROUTE_DISTANCES.items(), start=1):
        rows.append(
            {
                "route_id": f"R-{origin}-{destination}-{index:02d}",
                "origin_center_code": origin,
                "dest_center_code": destination,
                "planned_mileage": distance,
                "route_scope": origin,
                "active": not (origin == "TJ01" or destination == "TJ01"),
            }
        )
    return rows


def _route_rows_for_scope(routes: list[dict[str, Any]], scopes: list[str] | None) -> list[dict[str, Any]]:
    if not scopes:
        return routes
    selected = []
    for route in routes:
        for scope in scopes:
            prefix = scope.rstrip("*")
            if route["route_id"].startswith(prefix):
                selected.append(route)
                break
    return selected


def _make_waybill_rows(
    rng: random.Random,
    waybill_start: int,
    waybill_count: int,
    time_start: datetime,
    time_end: datetime,
    routes: list[dict[str, Any]],
    threshold: int = 120,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    dispatch_rows: list[dict[str, Any]] = []
    path_rows: list[dict[str, Any]] = []
    aliases_by_code = {code: aliases for code, _, _, aliases, _ in CENTERS}
    active_routes = [route for route in routes if route["active"]]
    span_seconds = max(1, int((time_end - time_start).total_seconds()))
    for offset in range(waybill_count):
        waybill_no = f"WB{waybill_start + offset:06d}"
        node_count = rng.choices([1, 2, 3], weights=[3, 5, 2], k=1)[0]
        for node_seq in range(1, node_count + 1):
            route = rng.choice(active_routes)
            center = route["origin_center_code"]
            center_aliases = aliases_by_code.get(center, [])
            raw_center = _alias_for(rng, center, center_aliases)
            dispatch_time = time_start + timedelta(seconds=rng.randrange(span_seconds + 1))
            retention = rng.choices(
                [rng.randint(10, 90), rng.randint(91, 180), rng.randint(181, 360)],
                weights=[6, 3, 1],
                k=1,
            )[0]
            arrival = dispatch_time - timedelta(minutes=retention)
            departure = dispatch_time
            planned = float(route["planned_mileage"])
            actual = planned * rng.uniform(0.88, 1.16) + rng.uniform(0, 70)
            delayed = retention > threshold or rng.random() < 0.08
            dispatch_rows.append(
                {
                    "dispatch_id": f"DS{waybill_start + offset:06d}-{node_seq:02d}",
                    "waybill_no": waybill_no,
                    "node_seq": node_seq,
                    "center_code": raw_center,
                    "route_id": route["route_id"],
                    "dispatch_time": _timestamp(dispatch_time),
                    "actual_mileage": f"{actual:.2f}",
                    "delivery_status": "DELAYED" if delayed else "DISPATCHED",
                    "source_system": "DISPATCH",
                }
            )
            path_rows.append(
                {
                    "waybill_no": waybill_no,
                    "node_seq": node_seq,
                    "center_code": raw_center,
                    "route_id": route["route_id"],
                    "arrival_time": _timestamp(arrival),
                    "departure_time": _timestamp(departure),
                    "node_status": "RETAINED" if retention > threshold else "PASSED",
                    "valid_node": True,
                    "source_system": "PATH",
                }
            )
    return dispatch_rows, path_rows


def _inject_anomalies(
    rng: random.Random,
    dispatch_rows: list[dict[str, Any]],
    path_rows: list[dict[str, Any]],
) -> None:
    # Exact duplicate and conflicting duplicate in dispatch records.
    duplicate_source = dict(dispatch_rows[4])
    exact_duplicate = dict(duplicate_source)
    exact_duplicate["dispatch_id"] = "DUP-DS-EXACT"
    dispatch_rows.append(exact_duplicate)

    conflicting = dict(dispatch_rows[9])
    conflicting["dispatch_id"] = "DUP-DS-CONFLICT"
    conflicting_time = datetime.fromisoformat(conflicting["dispatch_time"]) + timedelta(minutes=95)
    conflicting["dispatch_time"] = _timestamp(conflicting_time)
    conflicting["actual_mileage"] = f"{float(conflicting['actual_mileage']) + 41.5:.2f}"
    dispatch_rows.append(conflicting)

    # Exact duplicate and a conflicting timing variant in path details.
    path_duplicate_source = dict(path_rows[7])
    path_duplicate = dict(path_duplicate_source)
    path_duplicate["source_system"] = "PATH-REPLAY"
    path_rows.append(path_duplicate)

    path_conflict = dict(path_rows[12])
    path_conflict["departure_time"] = _timestamp(
        datetime.fromisoformat(path_conflict["departure_time"]) + timedelta(minutes=80)
    )
    path_conflict["source_system"] = "PATH-REPLAY"
    path_rows.append(path_conflict)

    # Deliberately misaligned dispatch timestamp. Retention is still taken from path.
    for index in (3, 18, 27):
        dispatch_rows[index]["dispatch_time"] = _timestamp(
            datetime.fromisoformat(dispatch_rows[index]["dispatch_time"]) + timedelta(hours=6)
        )

    # Unknown and blank center codes cannot be normalized.
    unknown_dispatch = dict(dispatch_rows[2])
    unknown_dispatch["dispatch_id"] = "BAD-CENTER-UNKNOWN"
    unknown_dispatch["center_code"] = "XX-99"
    dispatch_rows.append(unknown_dispatch)

    blank_path = dict(path_rows[5])
    blank_path["center_code"] = ""
    blank_path["source_system"] = "PATH-BAD-CENTER"
    path_rows.append(blank_path)

    # Dispatch nodes without a matching path node.
    for index in (11, 21, 30, 41):
        source = dict(dispatch_rows[index])
        source["dispatch_id"] = source["dispatch_id"] + "-NO-PATH"
        source["waybill_no"] = f"MISS{index:04d}"
        dispatch_rows.append(source)

    # A path row without a matching dispatch row.
    orphan_path = dict(path_rows[16])
    orphan_path["waybill_no"] = "ORPHAN0001"
    orphan_path["source_system"] = "PATH-ORPHAN"
    path_rows.append(orphan_path)

    # Ignore the RNG argument only to make this helper deterministic and explicit.
    del rng


def build_v1(routes: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    rng = random.Random(SEED)
    dispatch_rows, path_rows = _make_waybill_rows(
        rng=rng,
        waybill_start=1,
        waybill_count=82,
        time_start=BASE_TIME,
        time_end=datetime(2026, 11, 21, 23, 59, 59, tzinfo=LOCAL_TZ),
        routes=routes,
    )
    _inject_anomalies(rng, dispatch_rows, path_rows)
    return dispatch_rows, path_rows


def build_v2_delta(routes: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    rng = random.Random(SEED + 2)
    scoped_routes = _route_rows_for_scope(routes, ["R-HZ01-", "R-HZ02-", "R-GZ01-"])
    dispatch_rows, path_rows = _make_waybill_rows(
        rng=rng,
        waybill_start=201,
        waybill_count=23,
        time_start=V2_BATCH_START,
        time_end=V2_BATCH_END,
        routes=scoped_routes,
    )
    # A new-batch duplicate must not increase counts.
    if dispatch_rows:
        duplicate = dict(dispatch_rows[2])
        duplicate["dispatch_id"] = "DUP-V2-EXACT"
        dispatch_rows.append(duplicate)
    if path_rows:
        duplicate = dict(path_rows[2])
        duplicate["source_system"] = "PATH-V2-REPLAY"
        path_rows.append(duplicate)
    return dispatch_rows, path_rows


def _write_version(
    version_dir: Path,
    centers: list[dict[str, Any]],
    routes: list[dict[str, Any]],
    dispatch_rows: list[dict[str, Any]],
    path_rows: list[dict[str, Any]],
) -> None:
    version_dir.mkdir(parents=True, exist_ok=True)
    write_csv(
        version_dir / "centers.csv",
        centers,
        ["center_code", "center_name", "region", "aliases", "active"],
    )
    write_csv(
        version_dir / "routes.csv",
        routes,
        [
            "route_id",
            "origin_center_code",
            "dest_center_code",
            "planned_mileage",
            "route_scope",
            "active",
        ],
    )
    write_csv(
        version_dir / "dispatch_records.csv",
        dispatch_rows,
        [
            "dispatch_id",
            "waybill_no",
            "node_seq",
            "center_code",
            "route_id",
            "dispatch_time",
            "actual_mileage",
            "delivery_status",
            "source_system",
        ],
    )
    write_csv(
        version_dir / "waybill_paths.csv",
        path_rows,
        [
            "waybill_no",
            "node_seq",
            "center_code",
            "route_id",
            "arrival_time",
            "departure_time",
            "node_status",
            "valid_node",
            "source_system",
        ],
    )


def query_spec() -> dict[str, Any]:
    return {
        "spec_version": "2026-11-30.1",
        "report_name": "regional_center_dispatch_metrics",
        "group_by": ["region", "center_code"],
        "filters": {
            "dispatch": {
                "dispatch_time_from": "2026-11-20T00:00:00+08:00",
                "dispatch_time_to": "2026-11-23T23:59:59+08:00",
                "excluded_statuses": ["CANCELLED"],
            },
            "path": {"require_valid_node": True},
            "route": {"require_active": True},
            "center": {"require_active": True},
        },
        "retention_threshold_minutes": 120,
        "timestamp_alignment_tolerance_minutes": 180,
        "scoring": {
            "mileage_deviation_weight": 2,
            "retention_minutes_weight": 1,
            "delayed_statuses": ["DELAYED", "RETAINED"],
            "sort": ["score desc", "waybill_no asc", "first_dispatch_time asc", "node_key asc"],
        },
        "join": {
            "max_intermediate_rows": 5000,
            "estimate_relative_tolerance": 0.35,
            "aggregation_chunk_size": 7,
        },
        "incremental": {"time_inclusive": True, "route_scope_syntax": "prefix_or_glob"},
        "mileage_definition": "actual_mileage - routes.planned_mileage",
        "retention_definition": "departure_time - arrival_time; retained when greater than threshold",
    }


def _version_manifest(version: str, payload: dict[str, Any]) -> dict[str, Any]:
    return {
        "dataset_version": version,
        "generator": "generate_data.py",
        "seed": SEED,
        "generated_at": "2026-11-30T00:00:00+08:00",
        **payload,
    }


def _tree_digest(root: Path, files: list[Path]) -> str:
    digest = hashlib.sha256()
    for path in sorted(files):
        digest.update(path.relative_to(root).as_posix().encode("utf-8"))
        digest.update(path.read_bytes())
    return digest.hexdigest()


def generate(output_root: Path) -> dict[str, Any]:
    output_root.mkdir(parents=True, exist_ok=True)
    centers = build_centers()
    routes = build_routes()
    dispatch_v1, path_v1 = build_v1(routes)
    dispatch_delta, path_delta = build_v2_delta(routes)

    dispatch_v1 = sorted(
        dispatch_v1,
        key=lambda row: (row["waybill_no"], int(row["node_seq"]), row["dispatch_id"]),
    )
    path_v1 = sorted(
        path_v1,
        key=lambda row: (row["waybill_no"], int(row["node_seq"]), row["source_system"]),
    )
    dispatch_v2 = sorted(
        dispatch_v1 + dispatch_delta,
        key=lambda row: (row["waybill_no"], int(row["node_seq"]), row["dispatch_id"]),
    )
    path_v2 = sorted(
        path_v1 + path_delta,
        key=lambda row: (row["waybill_no"], int(row["node_seq"]), row["source_system"]),
    )

    v1_dir = output_root / "v1"
    v2_dir = output_root / "v2"
    _write_version(v1_dir, centers, routes, dispatch_v1, path_v1)
    _write_version(v2_dir, centers, routes, dispatch_v2, path_v2)

    v1_manifest = _version_manifest(
        "v1",
        {
            "base_version": None,
            "batch_id": "batch-20261120-initial",
            "mode": "initial",
            "logical_time_start": "2026-11-20T00:00:00+08:00",
            "logical_time_end": "2026-11-21T23:59:59+08:00",
            "route_scope": ["*"],
            "row_counts": {
                "centers": len(centers),
                "routes": len(routes),
                "dispatch_records": len(dispatch_v1),
                "waybill_paths": len(path_v1),
            },
        },
    )
    v2_manifest = _version_manifest(
        "v2",
        {
            "base_version": "v1",
            "batch_id": "batch-20261122-a",
            "mode": "append",
            "logical_time_start": "2026-11-22T00:00:00+08:00",
            "logical_time_end": "2026-11-22T23:59:59+08:00",
            "route_scope": ["R-HZ01-*", "R-HZ02-*", "R-GZ01-*"],
            "delta_row_counts": {
                "dispatch_records": len(dispatch_delta),
                "waybill_paths": len(path_delta),
            },
            "row_counts": {
                "centers": len(centers),
                "routes": len(routes),
                "dispatch_records": len(dispatch_v2),
                "waybill_paths": len(path_v2),
            },
        },
    )
    atomic_write_json(v1_dir / "batch_manifest.json", v1_manifest)
    atomic_write_json(v2_dir / "batch_manifest.json", v2_manifest)
    atomic_write_json(output_root / "query_spec.json", query_spec())

    files = [
        output_root / "query_spec.json",
        *sorted(v1_dir.glob("*.*")),
        *sorted(v2_dir.glob("*.*")),
    ]
    summary = {
        "seed": SEED,
        "tree_digest": _tree_digest(output_root, files),
        "v1": v1_manifest["row_counts"],
        "v2": v2_manifest["row_counts"],
        "delta": v2_manifest["delta_row_counts"],
    }
    atomic_write_json(output_root / "generation_summary.json", summary)
    return summary


def main() -> None:
    parser = argparse.ArgumentParser(description="Generate deterministic dispatch model snapshots.")
    parser.add_argument("--output", type=Path, default=Path("data"))
    args = parser.parse_args()
    summary = generate(args.output)
    print(json.dumps(summary, ensure_ascii=False, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
