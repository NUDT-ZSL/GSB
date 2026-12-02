"""Deterministic monitoring sample and manually-derived page expectations."""

from __future__ import annotations

import hashlib
import json
import random
from pathlib import Path
from typing import Any

from .storage import build_database


DEFAULT_SEED = 20261203
MANUAL_EXPECTED_VERSION = "v1"
ERROR_CURSOR_BAD_REQUEST = "E_CURSOR_BAD_REQUEST"

SAMPLE_TIMES = [
    "2026-12-03T08:00:00+08:00",
    "2026-12-03T08:10:00+08:00",
    "2026-12-03T08:20:00+08:00",
    "2026-12-03T08:30:00+08:00",
    "2026-12-03T08:40:00+08:00",
    "2026-12-03T08:50:00+08:00",
    "2026-12-03T09:00:00+08:00",
    "2026-12-03T09:10:00+08:00",
    "2026-12-03T07:50:00+08:00",
    "2026-12-03T09:20:00+08:00",
]


def _write_jsonl(path: Path, records: list[dict[str, Any]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    content = "".join(
        json.dumps(record, ensure_ascii=False, sort_keys=True) + "\n"
        for record in records
    )
    path.write_text(content, encoding="utf-8")


def _write_json(path: Path, value: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(value, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(8192), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _generate_events(seed: int) -> list[dict[str, Any]]:
    rng = random.Random(seed)
    pollutants_a = ["PM2.5", "SO2", "NO2", "PM10", "CO", "O3", "PM2.5", "NO2"]
    pollutants_b = ["SO2", "PM10", "O3"]
    events: list[dict[str, Any]] = []

    for index in range(1, 9):
        concentration = round(rng.uniform(22.0, 176.0), 1)
        events.append(
            {
                "event_id": f"E-A{index:02d}",
                "station_id": "ST-A",
                "pollutant": pollutants_a[index - 1],
                "sampled_at": SAMPLE_TIMES[index - 1],
                "concentration": concentration,
                "validation_status": (
                    "OVER_LIMIT" if concentration >= 80.0 else "REVIEWED_OK"
                ),
                "commit_tick": 9 + index,
                "committed": True,
            }
        )

    backfill_concentrations = [round(rng.uniform(30.0, 170.0), 1) for _ in range(2)]
    events.extend(
        [
            {
                "event_id": "E-A09",
                "station_id": "ST-A",
                "pollutant": "PM10",
                "sampled_at": SAMPLE_TIMES[8],
                "concentration": backfill_concentrations[0],
                "validation_status": "OVER_LIMIT",
                "commit_tick": 121,
                "committed": True,
            },
            {
                "event_id": "E-A10",
                "station_id": "ST-A",
                "pollutant": "O3",
                "sampled_at": SAMPLE_TIMES[9],
                "concentration": backfill_concentrations[1],
                "validation_status": "OVER_LIMIT",
                "commit_tick": 131,
                "committed": True,
            },
        ]
    )

    for index in range(1, 4):
        concentration = round(rng.uniform(30.0, 140.0), 1)
        events.append(
            {
                "event_id": f"E-B{index:02d}",
                "station_id": "ST-B",
                "pollutant": pollutants_b[index - 1],
                "sampled_at": SAMPLE_TIMES[[0, 2, 6][index - 1]],
                "concentration": concentration,
                "validation_status": (
                    "OVER_LIMIT" if concentration >= 80.0 else "REVIEWED_OK"
                ),
                "commit_tick": 19 + index,
                "committed": True,
            }
        )
    return events


def _correction(
    correction_id: str,
    event_id: str,
    version_no: int,
    commit_tick: int,
    *,
    committed: bool = True,
    concentration: float,
    status: str = "CORRECTED_MISREPORT",
    reason: str,
) -> dict[str, Any]:
    return {
        "correction_id": correction_id,
        "event_id": event_id,
        "version_no": version_no,
        "action": "correct",
        "commit_tick": commit_tick,
        "committed": committed,
        "reason": reason,
        "payload": {
            "concentration": concentration,
            "validation_status": status,
        },
    }


def _revoke(
    correction_id: str,
    event_id: str,
    version_no: int,
    target_version: int,
    commit_tick: int,
    *,
    committed: bool = True,
    reason: str,
) -> dict[str, Any]:
    return {
        "correction_id": correction_id,
        "event_id": event_id,
        "version_no": version_no,
        "action": "revoke",
        "target_version": target_version,
        "commit_tick": commit_tick,
        "committed": committed,
        "reason": reason,
        "payload": {},
    }


def _generate_corrections(seed: int) -> list[dict[str, Any]]:
    rng = random.Random(seed + 97)
    corrected = [
        round(rng.uniform(8.0, 78.0), 1) for _ in range(10)
    ]
    return [
        _correction(
            "C-A02-V2",
            "E-A02",
            2,
            58,
            concentration=corrected[0],
            reason="已读前提交的误报修正",
        ),
        _correction(
            "C-A04-V2",
            "E-A04",
            2,
            62,
            concentration=corrected[1],
            reason="未读行修正，在第二页成为新版本",
        ),
        _correction(
            "C-B02-V2",
            "E-B02",
            2,
            65,
            concentration=corrected[2],
            reason="站点 B 已读行修正",
        ),
        _correction(
            "C-A06-V2",
            "E-A06",
            2,
            74,
            concentration=corrected[3],
            reason="已读行修正，下一快照补出",
        ),
        _correction(
            "C-A08-V2",
            "E-A08",
            2,
            76,
            concentration=corrected[4],
            reason="未读行修正，尚未读到即被撤销",
        ),
        _revoke(
            "R-A08-V3",
            "E-A08",
            3,
            2,
            77,
            reason="撤销未读行修正",
        ),
        _correction(
            "C-A05-V2",
            "E-A05",
            2,
            78,
            concentration=corrected[5],
            reason="已读行修正，下一快照补出",
        ),
        _correction(
            "C-A07-V2",
            "E-A07",
            2,
            84,
            concentration=corrected[6],
            reason="已读行修正，第四页补出",
        ),
        _revoke(
            "R-A02-V3",
            "E-A02",
            3,
            2,
            87,
            reason="撤销已读行修正，回退到未读过的 v1",
        ),
        _revoke(
            "R-A05-V3",
            "E-A05",
            3,
            2,
            88,
            reason="撤销已读行修正，v1 已读故不重复输出",
        ),
        _correction(
            "C-A03-V2",
            "E-A03",
            2,
            92,
            committed=False,
            concentration=corrected[7],
            reason="未提交修正，任何快照均不可见",
        ),
        _correction(
            "C-A04-V3",
            "E-A04",
            3,
            100,
            concentration=corrected[8],
            reason="修正提交时刻恰等于第五页快照边界",
        ),
        _correction(
            "C-A04-V4",
            "E-A04",
            4,
            110,
            concentration=corrected[9],
            reason="再次修正，提交时刻恰等于第六页快照边界",
        ),
        _correction(
            "C-A01-V2",
            "E-A01",
            2,
            132,
            concentration=24.6,
            reason="已读行修正，在第八页补出",
        ),
        _correction(
            "C-A07-V3",
            "E-A07",
            3,
            136,
            committed=False,
            concentration=18.2,
            reason="第二个未提交修正",
        ),
    ]


def _cursor(after_request_id: str | None, scan_key: dict[str, Any] | None) -> dict[str, Any]:
    return {"after_request_id": after_request_id, "scan_key": scan_key}


def _key(event_id: str, sampled_at: str, version_no: int) -> dict[str, Any]:
    return {
        "sampled_at": sampled_at,
        "version_no": version_no,
        "event_id": event_id,
    }


def _generate_requests() -> list[dict[str, Any]]:
    a1_scan = _key("E-A04", SAMPLE_TIMES[3], 1)
    a2_scan = _key("E-A07", SAMPLE_TIMES[6], 1)
    a3_scan = _key("E-A08", SAMPLE_TIMES[7], 1)
    a8_scan = _key("E-A10", SAMPLE_TIMES[9], 1)
    b1_scan = _key("E-B02", SAMPLE_TIMES[2], 1)
    return [
        {
            "session_id": "ST-A-REPLAY",
            "request_id": "A-P1",
            "station_id": "ST-A",
            "page_no": 1,
            "page_size": 4,
            "snapshot_tick": 60,
            "target_row_no": 1,
            "cursor": _cursor(None, None),
        },
        {
            "session_id": "ST-A-REPLAY",
            "request_id": "A-BAD-SNAPSHOT",
            "station_id": "ST-A",
            "page_no": 2,
            "page_size": 4,
            "snapshot_tick": 55,
            "cursor": _cursor("A-P1", a1_scan),
        },
        {
            "session_id": "ST-A-REPLAY",
            "request_id": "A-P2",
            "station_id": "ST-A",
            "page_no": 2,
            "page_size": 4,
            "snapshot_tick": 70,
            "cursor": _cursor("A-P1", a1_scan),
        },
        {
            "session_id": "ST-A-REPLAY",
            "request_id": "A-BAD-TARGET",
            "station_id": "ST-A",
            "page_no": 3,
            "page_size": 4,
            "snapshot_tick": 75,
            "target_row_no": 999,
            "cursor": _cursor("A-P2", a2_scan),
        },
        {
            "session_id": "ST-A-REPLAY",
            "request_id": "A-BAD-CURSOR",
            "station_id": "ST-A",
            "page_no": 3,
            "page_size": 4,
            "snapshot_tick": 76,
            "cursor": _cursor("A-P2", a1_scan),
        },
        {
            "session_id": "ST-A-REPLAY",
            "request_id": "A-P3",
            "station_id": "ST-A",
            "page_no": 3,
            "page_size": 4,
            "snapshot_tick": 80,
            "cursor": _cursor("A-P2", a2_scan),
        },
        {
            "session_id": "ST-A-REPLAY",
            "request_id": "A-P4",
            "station_id": "ST-A",
            "page_no": 4,
            "page_size": 4,
            "snapshot_tick": 90,
            "cursor": _cursor("A-P3", a3_scan),
        },
        {
            "session_id": "ST-A-REPLAY",
            "request_id": "A-P5",
            "station_id": "ST-A",
            "page_no": 5,
            "page_size": 3,
            "snapshot_tick": 100,
            "cursor": _cursor("A-P4", a3_scan),
        },
        {
            "session_id": "ST-A-REPLAY",
            "request_id": "A-P6",
            "station_id": "ST-A",
            "page_no": 6,
            "page_size": 3,
            "snapshot_tick": 110,
            "cursor": _cursor("A-P5", a3_scan),
        },
        {
            "session_id": "ST-A-REPLAY",
            "request_id": "A-P7",
            "station_id": "ST-A",
            "page_no": 7,
            "page_size": 4,
            "snapshot_tick": 125,
            "cursor": _cursor("A-P6", a3_scan),
        },
        {
            "session_id": "ST-A-REPLAY",
            "request_id": "A-P8",
            "station_id": "ST-A",
            "page_no": 8,
            "page_size": 4,
            "snapshot_tick": 135,
            "cursor": _cursor("A-P7", a3_scan),
        },
        {
            "session_id": "ST-A-REPLAY",
            "request_id": "A-P9",
            "station_id": "ST-A",
            "page_no": 9,
            "page_size": 4,
            "snapshot_tick": 145,
            "cursor": _cursor("A-P8", a8_scan),
        },
        {
            "session_id": "ST-B-REPLAY",
            "request_id": "B-P1",
            "station_id": "ST-B",
            "page_no": 1,
            "page_size": 2,
            "snapshot_tick": 50,
            "cursor": _cursor(None, None),
        },
        {
            "session_id": "ST-B-REPLAY",
            "request_id": "B-P2",
            "station_id": "ST-B",
            "page_no": 2,
            "page_size": 2,
            "snapshot_tick": 70,
            "cursor": _cursor("B-P1", b1_scan),
        },
        {
            "session_id": "ST-B-REPLAY",
            "request_id": "B-P3",
            "station_id": "ST-B",
            "page_no": 3,
            "page_size": 2,
            "snapshot_tick": 75,
            "cursor": _cursor("B-P2", _key("E-B03", SAMPLE_TIMES[6], 1)),
        },
    ]


def _generate_operation_stream(
    events: list[dict[str, Any]], corrections: list[dict[str, Any]]
) -> list[dict[str, Any]]:
    operations: list[dict[str, Any]] = []
    for event in events:
        operations.append(
            {
                "operation": "insert",
                "operation_id": f"INSERT:{event['event_id']}",
                "event_id": event["event_id"],
                "version_no": 1,
                "commit_tick": event["commit_tick"],
                "committed": event["committed"],
            }
        )
    for correction in corrections:
        operations.append(
            {
                "operation": correction["action"],
                "operation_id": correction["correction_id"],
                "event_id": correction["event_id"],
                "version_no": correction["version_no"],
                "target_version": correction.get("target_version"),
                "commit_tick": correction["commit_tick"],
                "committed": correction["committed"],
                "reason": correction.get("reason"),
            }
        )
    operations.sort(
        key=lambda item: (
            item["commit_tick"],
            item["operation_id"],
        )
    )
    return operations


def _manual_expected(seed: int) -> dict[str, Any]:
    return {
        "seed": seed,
        "manual_derivation_version": MANUAL_EXPECTED_VERSION,
        "notes": [
            "预期仅按版本号与行标识核对，不依赖浓度随机值。",
            "补出段先于正常扫描段输出；补出段内部仍按采集时刻、版本号、行标识排序。",
            "提交时刻等于快照时刻的版本可见，晚于快照或未提交的版本不可见。",
        ],
        "sessions": {
            "ST-A-REPLAY": {
                "pages": [
                    {
                        "request_id": "A-P1",
                        "snapshot_tick": 60,
                        "derivation": "08:00 至 08:30 的四个当前版本，E-A02 已在 58 修正。",
                        "rows": [
                            ["E-A01", 1],
                            ["E-A02", 2],
                            ["E-A03", 1],
                            ["E-A04", 1],
                        ],
                    },
                    {
                        "request_id": "A-P2",
                        "snapshot_tick": 70,
                        "derivation": "E-A04 v2 为未读新版本，随后继续推进稳定排序游标。",
                        "rows": [
                            ["E-A04", 2],
                            ["E-A05", 1],
                            ["E-A06", 1],
                            ["E-A07", 1],
                        ],
                    },
                    {
                        "request_id": "A-P3",
                        "snapshot_tick": 80,
                        "derivation": "E-A05/E-A06 新版本已越过游标故补出；E-A08 撤销其修正后 v1 未读，正常补入。",
                        "rows": [
                            ["E-A05", 2],
                            ["E-A06", 2],
                            ["E-A08", 1],
                        ],
                    },
                    {
                        "request_id": "A-P4",
                        "snapshot_tick": 90,
                        "derivation": "E-A02 撤销后 v1 未读过，补出；E-A07 v2 已读行新版本，补出；E-A05 v1 已读，不重复。",
                        "rows": [
                            ["E-A02", 1],
                            ["E-A07", 2],
                        ],
                    },
                    {
                        "request_id": "A-P5",
                        "snapshot_tick": 100,
                        "derivation": "E-A04 v3 于快照边界 100 提交，可见并在游标后补出。",
                        "rows": [["E-A04", 3]],
                    },
                    {
                        "request_id": "A-P6",
                        "snapshot_tick": 110,
                        "derivation": "E-A04 v4 于快照边界 110 提交，v3 被取代但已输出，不重读。",
                        "rows": [["E-A04", 4]],
                    },
                    {
                        "request_id": "A-P7",
                        "snapshot_tick": 125,
                        "derivation": "补传 E-A09 在 121 提交，采集时刻 07:50 位于已扫描键之前，补出。",
                        "rows": [["E-A09", 1]],
                    },
                    {
                        "request_id": "A-P8",
                        "snapshot_tick": 135,
                        "derivation": "E-A01 v2 在 132 提交并补出；E-A10 的排序键在游标之后，正常输出。",
                        "rows": [
                            ["E-A01", 2],
                            ["E-A10", 1],
                        ],
                    },
                    {
                        "request_id": "A-P9",
                        "snapshot_tick": 145,
                        "derivation": "所有当前可见版本均已输出，得到合法空页。",
                        "rows": [],
                    },
                ]
            },
            "ST-B-REPLAY": {
                "pages": [
                    {
                        "request_id": "B-P1",
                        "snapshot_tick": 50,
                        "derivation": "站点过滤后仅输出 ST-B 的前两行。",
                        "rows": [
                            ["E-B01", 1],
                            ["E-B02", 1],
                        ],
                    },
                    {
                        "request_id": "B-P2",
                        "snapshot_tick": 70,
                        "derivation": "E-B02 v2 在 65 提交，排序键晚于原 v1，作为新版本输出。",
                        "rows": [
                            ["E-B02", 2],
                            ["E-B03", 1],
                        ],
                    },
                    {
                        "request_id": "B-P3",
                        "snapshot_tick": 75,
                        "derivation": "站点 B 无新版本，合法空页。",
                        "rows": [],
                    },
                ]
            },
        },
        "expected_errors": [
            {
                "request_id": "A-BAD-SNAPSHOT",
                "error_code": ERROR_CURSOR_BAD_REQUEST,
                "field": "snapshot_tick",
            },
            {
                "request_id": "A-BAD-TARGET",
                "error_code": ERROR_CURSOR_BAD_REQUEST,
                "field": "target_row_no",
            },
            {
                "request_id": "A-BAD-CURSOR",
                "error_code": ERROR_CURSOR_BAD_REQUEST,
                "field": "cursor.scan_key",
            },
        ],
    }


def generate_sample(
    workdir: str | Path,
    *,
    seed: int = DEFAULT_SEED,
    output_dir: str | Path | None = None,
) -> dict[str, Any]:
    """Write deterministic JSONL, manual expectations, and the SQLite database."""

    workdir = Path(workdir)
    sample_dir = workdir / "sample"
    data_dir = workdir / "data"
    sample_dir.mkdir(parents=True, exist_ok=True)
    data_dir.mkdir(parents=True, exist_ok=True)

    events = _generate_events(seed)
    corrections = _generate_corrections(seed)
    requests = _generate_requests()
    expected = _manual_expected(seed)

    events_path = sample_dir / "monitor_events.jsonl"
    corrections_path = sample_dir / "correction_stream.jsonl"
    operation_path = sample_dir / "concurrent_operation_stream.jsonl"
    requests_path = sample_dir / "page_requests.jsonl"
    expected_path = sample_dir / "manual_expected_pages.json"
    db_path = data_dir / "monitor.sqlite3"

    _write_jsonl(events_path, events)
    _write_jsonl(corrections_path, corrections)
    _write_jsonl(
        operation_path,
        _generate_operation_stream(events, corrections),
    )
    _write_jsonl(requests_path, requests)
    _write_json(expected_path, expected)
    counts = build_database(db_path, events_path, corrections_path)

    manifest = {
        "seed": seed,
        "default_seed": DEFAULT_SEED,
        "logical_clock": "monotonic integer commit_tick; no wall clock is used",
        "files": {
            str(path.relative_to(workdir)): {
                "sha256": _sha256(path),
                "bytes": path.stat().st_size,
            }
            for path in (
                events_path,
                corrections_path,
                operation_path,
                requests_path,
                expected_path,
            )
        },
        "db": {
            "path": str(db_path.relative_to(workdir)),
            "sha256": _sha256(db_path),
            **counts,
        },
        "coverage": [
            "read-row correction emitted as supplemental",
            "unread-row correction replaced before first read",
            "revocation after read with unseen fallback",
            "revocation after read with already-emitted fallback",
            "snapshot boundary equality",
            "uncommitted correction",
            "backfill insert behind scan cursor",
            "backfill insert after scan cursor",
            "empty page",
            "out-of-order snapshot request",
            "out-of-range target row number",
            "non-monotonic cursor echo",
        ],
    }
    _write_json(sample_dir / "generation_manifest.json", manifest)
    if output_dir is not None:
        _write_json(Path(output_dir) / "generation_manifest.json", manifest)
    return manifest
