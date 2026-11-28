"""版本 DAG 的逐对偏序比较与持久化。"""

from __future__ import annotations

import json
from itertools import combinations
from typing import Any, Iterable

from .constants import PHASE_COMPARE
from .db import Database
from .util import digest, stable_json, utc_now
from .vector import VersionVector, compare_versions


def _load_write_versions(
    db: Database, record_filter: set[str] | None = None
) -> dict[str, list[dict[str, Any]]]:
    rows = db.query(
        "SELECT v.* FROM versions v "
        "JOIN observation_events o ON o.record_key = v.record_key "
        "WHERE v.origin='write' AND o.operational=1 "
        "ORDER BY v.station_id, v.observed_at, v.version_id"
    )
    grouped: dict[str, list[dict[str, Any]]] = {}
    for row in rows:
        if record_filter is not None and str(row["record_key"]) not in record_filter:
            continue
        grouped.setdefault(str(row["record_key"]), []).append(dict(row))
    return grouped


def compute_comparisons(
    db: Database,
    phase: str = PHASE_COMPARE,
    record_filter: set[str] | None = None,
) -> list[dict[str, Any]]:
    now = utc_now()
    grouped = _load_write_versions(db, record_filter)
    results: list[dict[str, Any]] = []
    with db.transaction() as connection:
        for record_key, versions in sorted(grouped.items()):
            for left, right in combinations(versions, 2):
                relation = compare_versions(
                    json.loads(left["vector_json"]), json.loads(right["vector_json"])
                )
                comparison_id = (
                    f"CMP-{digest([phase, left['version_id'], right['version_id']], 20)}"
                )
                item = {
                    "comparison_id": comparison_id,
                    "phase": phase,
                    "record_key": record_key,
                    "station_id": left["station_id"],
                    "observed_at": left["observed_at"],
                    "left_version_id": left["version_id"],
                    "right_version_id": right["version_id"],
                    "left_observed_at": left["observed_at"],
                    "right_observed_at": right["observed_at"],
                    "relation": relation.relation,
                    "support": relation.support(),
                }
                results.append(item)
                connection.execute(
                    "INSERT OR IGNORE INTO comparison_results("
                    "comparison_id, phase, record_key, station_id, observed_at, "
                    "left_version_id, right_version_id, relation, support_json, created_at) "
                    "VALUES(?,?,?,?,?,?,?,?,?,?)",
                    (
                        comparison_id,
                        phase,
                        record_key,
                        left["station_id"],
                        left["observed_at"],
                        left["version_id"],
                        right["version_id"],
                        relation.relation,
                        stable_json(relation.support()),
                        now,
                    ),
                )
    return results


def comparisons_report(db: Database, phase: str = PHASE_COMPARE) -> dict[str, Any]:
    rows = db.query(
        "SELECT * FROM comparison_results WHERE phase=? "
        "ORDER BY station_id, observed_at, left_version_id, right_version_id",
        (phase,),
    )
    by_record: dict[str, list[dict[str, Any]]] = {}
    for row in rows:
        item = {
            "left_version_id": row["left_version_id"],
            "right_version_id": row["right_version_id"],
            "relation": row["relation"],
            "support": json.loads(row["support_json"]),
        }
        by_record.setdefault(str(row["record_key"]), []).append(item)
    records = [
        {
            "record_key": record_key,
            "station_id": row_key_parts(record_key)[0],
            "observed_at": row_key_parts(record_key)[1],
            "comparisons": items,
        }
        for record_key, items in sorted(by_record.items())
    ]
    relation_counts: dict[str, int] = {}
    for row in rows:
        relation_counts[str(row["relation"])] = relation_counts.get(str(row["relation"]), 0) + 1
    version_count = db.query_one(
        "SELECT COUNT(*) AS c FROM versions WHERE origin='write'"
    )
    edge_count = db.query_one("SELECT COUNT(*) AS c FROM version_edges")
    return {
        "phase": phase,
        "version_count": int(version_count["c"] if version_count else 0),
        "edge_count": int(edge_count["c"] if edge_count else 0),
        "comparison_count": len(rows),
        "relation_counts": dict(sorted(relation_counts.items())),
        "records": records,
    }


def row_key_parts(record_key: str) -> tuple[str, str]:
    station_id, observed_at = record_key.split("@", 1)
    return station_id, observed_at


def iter_record_pairs(versions: Iterable[dict[str, Any]]):
    yield from combinations(list(versions), 2)
