#!/usr/bin/env python3
"""Deterministic exchange corpus generator for the wxarchive acceptance run."""

from __future__ import annotations

import argparse
import hashlib
import json
from collections import Counter
from pathlib import Path
from typing import Any


def _write_jsonl(path: Path, records: list[dict[str, Any]]) -> dict[str, Any]:
    path.parent.mkdir(parents=True, exist_ok=True)
    digest = hashlib.sha256()
    size = 0
    with path.open("w", encoding="utf-8", newline="\n") as handle:
        for record in records:
            encoded = json.dumps(
                record, ensure_ascii=True, separators=(",", ":"), sort_keys=True
            ).encode("utf-8")
            handle.write(encoded.decode("utf-8"))
            handle.write("\n")
            digest.update(encoded)
            digest.update(b"\n")
            size += len(encoded) + 1
    return {
        "path": str(path),
        "records": len(records),
        "bytes": size,
        "sha256": digest.hexdigest(),
    }


def _record(
    cursor: int,
    arrival_id: str,
    message_id: str,
    body: str,
    *,
    revision: str = "1",
    message_type: str = "METAR",
    complete: bool = True,
    units: dict[str, str] | None = None,
    boundary_delta: int = 0,
    category: str = "regular",
) -> tuple[dict[str, Any], int]:
    body_bytes = body.encode("ascii")
    value: dict[str, Any] = {
        "schema": "wx-arrival/v1",
        "arrival_id": arrival_id,
        "message_type": message_type,
        "message_id": message_id,
        "revision": revision,
        "complete": complete,
        "source_start": cursor,
        "source_end": cursor + len(body_bytes) + boundary_delta,
        "body": body,
        "category": category,
    }
    if units:
        value["units"] = units
    return value, cursor + len(body_bytes)


def generate_edge() -> list[dict[str, Any]]:
    records: list[dict[str, Any]] = []
    cursor = 0

    def add(*args: Any, **kwargs: Any) -> None:
        nonlocal cursor
        record, cursor = _record(cursor, *args, **kwargs)
        records.append(record)

    add(
        "EDGE-000",
        "EDGE-MISSING-FIELDS",
        "METAR ZBAA=",
        revision="1",
        units={"wind_speed": "KT", "visibility": "m", "qnh": "hPa"},
        category="missing_fields",
    )
    add(
        "EDGE-001",
        "EDGE-SINGLE-FIELD",
        "METAR ZBAA 111200Z=",
        revision="1",
        category="single_field",
    )
    add(
        "EDGE-002",
        "EDGE-REVISION",
        "METAR ZBAA 111200Z 18008KT 9999 BKN030 Q1011=",
        revision="1",
        category="revision",
    )
    add(
        "EDGE-003",
        "EDGE-REVISION",
        "METAR ZBAA 111240Z 19010KT 8000 BKN025 Q1014=",
        revision="3",
        category="revision",
    )
    add(
        "EDGE-004",
        "EDGE-REVISION",
        "METAR ZBAA 111220Z 18509KT 9000 BKN028 Q1012=",
        revision="2",
        category="revision",
    )
    add(
        "EDGE-005",
        "EDGE-REVISION",
        "METAR ZBAA 111240Z 19010KT 8000 BKN025 Q1014=",
        revision="3",
        category="revision_duplicate_identical",
    )
    add(
        "EDGE-006",
        "EDGE-REVISION",
        "METAR ZBAA 111240Z 19011KT 7000 BKN020 Q1014=",
        revision="3",
        category="revision_duplicate_conflict",
    )
    add(
        "EDGE-007",
        "EDGE-REVISION",
        "METAR ZBAA 111210Z 18008KT 9999 Q1013=",
        revision="",
        category="missing_revision_mixed",
    )
    add(
        "EDGE-008",
        "EDGE-MISSING-REVISION-ONLY",
        "METAR ZBAA 111200Z 00000KT 1200 BR Q1010=",
        revision="",
        category="missing_revision_only",
    )
    add(
        "EDGE-009",
        "EDGE-CAVOK",
        "METAR ZBAA 111200Z 18008KT CAVOK 12/05 Q1013=",
        revision="1",
        category="cavok",
    )
    add(
        "EDGE-010",
        "EDGE-FRACTION",
        "SPECI ZBAA 111230Z VRB03KT M1/4SM FG BKN003 Q1008=",
        message_type="SPECI",
        category="fractional_visibility",
    )
    add(
        "EDGE-011",
        "EDGE-PLUS-SM",
        "METAR ZBAA 111200Z 18008KT P6SM SCT030 Q1013=",
        category="plus_statute_miles",
    )
    add(
        "EDGE-012",
        "EDGE-DECIMAL-QNH",
        "METAR ZBAA 111200Z 18008KT 9999 Q1013.2=",
        category="decimal_qnh",
    )
    add(
        "EDGE-013",
        "EDGE-INHG",
        "METAR ZBAA 111200Z 18008KT 10SM SCT030 A2992=",
        category="inhg_qnh",
    )
    add(
        "EDGE-014",
        "EDGE-TRUNCATED-MIDDLE",
        "METAR ZBAA 111200Z 18008KT 9999 Q1013",
        complete=False,
        category="truncated_pending",
    )
    add(
        "EDGE-015",
        "EDGE-LONG",
        "METAR ZBAA 111200Z 18008KT 9999 SCT030 Q1013 RMK "
        + ("X" * 65536)
        + "=",
        category="long_body",
    )
    add(
        "EDGE-016",
        "EDGE-BOUNDARY-MISMATCH",
        "METAR ZBAA 111200Z 18008KT 9999 Q1013=",
        boundary_delta=7,
        category="boundary_mismatch",
    )
    add(
        "EDGE-017",
        "EDGE-BAD-TIME",
        "METAR ZBAA 321200Z 18008KT 9999 Q1013=",
        category="out_of_range_time",
    )
    add(
        "EDGE-018",
        "EDGE-BAD-WIND",
        "METAR ZBAA 111200Z 36108KT 9999 Q1013=",
        category="out_of_range_wind",
    )
    add(
        "EDGE-019",
        "EDGE-BAD-VIS",
        "METAR ZBAA 111200Z 18008KT 10000 Q1013=",
        category="nonstandard_visibility",
    )
    add(
        "EDGE-020",
        "EDGE-BAD-QNH",
        "METAR ZBAA 111200Z 18008KT 9999 Q1200=",
        category="out_of_range_qnh",
    )
    add(
        "EDGE-021",
        "EDGE-BAD-QNH-FORM",
        "METAR ZBAA 111200Z 18008KT 9999 Q101=",
        category="nonstandard_qnh",
    )
    add(
        "EDGE-022",
        "EDGE-BAD-WIND-FORM",
        "METAR ZBAA 111200Z 18008KTS 9999 Q1013=",
        category="nonstandard_wind",
    )
    add(
        "EDGE-023",
        "EDGE-UNIT-MISMATCH",
        "METAR ZBAA 111200Z 18008KT 9999 Q1013=",
        units={"wind_speed": "MPS", "visibility": "m", "qnh": "hPa"},
        category="unit_mismatch",
    )
    add(
        "EDGE-024",
        "EDGE-AFTER-ERRORS",
        "METAR ZBAA 111200Z 27012G20KT 6000 -RA BKN012 Q1009=",
        category="regular_after_errors",
    )
    add(
        "EDGE-025",
        "EDGE-SPECI",
        "SPECI ZBAA 111260Z 20015KT 4000 TSRA SCT008CB Q1007=",
        message_type="SPECI",
        category="speci",
    )
    return records


def generate_scale(count: int, namespace: str) -> list[dict[str, Any]]:
    records: list[dict[str, Any]] = []
    cursor = 0
    revisions = ("1", "2", "2", "3")
    for index in range(count):
        day = 1 + (index // 2400) % 28
        hour = (index // 100) % 24
        minute = index % 60
        direction = index % 360
        speed = 1 + index % 180
        visibility = 500 + index % 9000
        qnh = 980 + index % 70
        body = (
            f"METAR ZAAA {day:02d}{hour:02d}{minute:02d}Z "
            f"{direction:03d}{speed:02d}KT {visibility:04d} "
            f"BKN{index % 80:03d} Q{qnh:04d}="
        )
        record, cursor = _record(
            cursor,
            f"{namespace}-A{index:07d}",
            f"{namespace}-M{index // 4:07d}",
            body,
            revision=revisions[index % 4],
            category="scale",
        )
        records.append(record)
    return records


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--out", required=True, type=Path)
    parser.add_argument("--base-count", type=int, default=100_000)
    parser.add_argument("--triple-count", type=int, default=300_000)
    parser.add_argument("--seed", type=int, default=20261210)
    parser.add_argument("--skip-large", action="store_true")
    parser.add_argument("--skip-edge", action="store_true")
    args = parser.parse_args()
    del args.seed  # generation is fully index based and deterministic

    args.out.mkdir(parents=True, exist_ok=True)
    manifest: dict[str, Any] = {
        "schema": "wx-corpus-manifest/v1",
        "seed": 20261210,
        "sets": {},
    }
    if not args.skip_edge:
        edge = generate_edge()
        manifest["sets"]["edge"] = _write_jsonl(
            args.out / "edge" / "arrivals.jsonl", edge
        )
        manifest["sets"]["edge"]["categories"] = dict(
            Counter(record["category"] for record in edge)
        )
    if not args.skip_large:
        base = generate_scale(args.base_count, "BASE")
        triple = generate_scale(args.triple_count, "TRIPLE")
        manifest["sets"]["scale_base"] = _write_jsonl(
            args.out / "scale_base" / "arrivals.jsonl", base
        )
        manifest["sets"]["scale_triple"] = _write_jsonl(
            args.out / "scale_triple" / "arrivals.jsonl", triple
        )
        manifest["sets"]["scale_base"]["revision_groups"] = args.base_count // 4
        manifest["sets"]["scale_triple"]["revision_groups"] = (
            args.triple_count // 4
        )

    manifest_path = args.out / "manifest.json"
    manifest_path.write_text(
        json.dumps(manifest, ensure_ascii=True, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    print(json.dumps(manifest, ensure_ascii=True, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
