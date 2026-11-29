#!/usr/bin/env python3
"""Local query interface for simulator outputs."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any


SCHEMA_VERSION = 1


def _read_json(path: Path) -> Any:
    with path.open("r", encoding="utf-8") as handle:
        return json.load(handle)


def _read_jsonl(path: Path) -> list[dict[str, Any]]:
    records: list[dict[str, Any]] = []
    with path.open("r", encoding="utf-8") as handle:
        for line in handle:
            if line.strip():
                records.append(json.loads(line))
    return records


def load_manifest(output_dir: Path) -> dict[str, Any]:
    return _read_json(output_dir / "manifest.json")


def query_event_by_manifest(
    output_dir: Path,
    manifest: dict[str, Any],
    event_seq: int,
) -> dict[str, Any]:
    if manifest.get("status") != "ok":
        return {
            "status": "not_found",
            "business_code": "E_RUN_FAILED",
            "event_seq": event_seq,
            "message": "the output run is not successful",
        }
    for state in manifest.get("states", []):
        if state.get("event_seq") != event_seq:
            continue
        return {
            "status": "ok",
            "event_seq": event_seq,
            "state": state["state"],
            "ring_file": state["ring_file"],
            "ring": _read_json(output_dir / state["ring_file"]),
        }
    return {
        "status": "not_found",
        "business_code": "E_EVENT_NOT_FOUND",
        "event_seq": event_seq,
        "message": "no ring snapshot exists for the requested event_seq",
    }


def query_request_by_manifest(
    output_dir: Path,
    manifest: dict[str, Any],
    request_key: str,
) -> dict[str, Any]:
    if manifest.get("status") != "ok":
        return {
            "status": "not_found",
            "business_code": "E_RUN_FAILED",
            "request_key": request_key,
            "matched_record_count": 0,
            "trajectory": [],
            "message": "the output run is not successful",
        }
    trajectory: list[dict[str, Any]] = []
    for state in manifest.get("states", []):
        records = _read_jsonl(output_dir / state["assignment_file"])
        trajectory.extend(
            record for record in records if record.get("request_key") == request_key
        )
    if not trajectory:
        return {
            "status": "not_found",
            "business_code": "E_REQUEST_NOT_FOUND",
            "request_key": request_key,
            "matched_record_count": 0,
            "trajectory": [],
        }
    return {
        "status": "ok",
        "request_key": request_key,
        "matched_record_count": len(trajectory),
        "trajectory": trajectory,
    }


def query_event(output_dir: Path | str, event_seq: int) -> dict[str, Any]:
    output_path = Path(output_dir)
    try:
        manifest = load_manifest(output_path)
    except (OSError, json.JSONDecodeError) as exc:
        return {
            "status": "not_found",
            "business_code": "E_OUTPUT_NOT_FOUND",
            "event_seq": event_seq,
            "message": str(exc),
        }
    return query_event_by_manifest(output_path, manifest, event_seq)


def query_request(output_dir: Path | str, request_key: str) -> dict[str, Any]:
    output_path = Path(output_dir)
    try:
        manifest = load_manifest(output_path)
    except (OSError, json.JSONDecodeError) as exc:
        return {
            "status": "not_found",
            "business_code": "E_OUTPUT_NOT_FOUND",
            "request_key": request_key,
            "matched_record_count": 0,
            "trajectory": [],
            "message": str(exc),
        }
    return query_request_by_manifest(output_path, manifest, request_key)


def query_combined(
    output_dir: Path | str,
    event_seq: int | None = None,
    request_key: str | None = None,
) -> dict[str, Any]:
    output_path = Path(output_dir)
    try:
        manifest = load_manifest(output_path)
    except (OSError, json.JSONDecodeError) as exc:
        return {
            "schema_version": SCHEMA_VERSION,
            "status": "not_found",
            "business_code": "E_OUTPUT_NOT_FOUND",
            "message": str(exc),
        }

    result: dict[str, Any] = {"schema_version": SCHEMA_VERSION}
    event_result = None
    request_result = None
    if event_seq is not None:
        event_result = query_event_by_manifest(output_path, manifest, event_seq)
    if request_key is not None:
        request_result = query_request_by_manifest(output_path, manifest, request_key)

    if request_key is not None and event_seq is not None:
        result["query_type"] = "event_and_request"
    elif request_key is not None:
        result["query_type"] = "request"
    else:
        result["query_type"] = "event"

    if event_result is not None:
        result["event"] = event_result
    if request_result is not None:
        result["request"] = request_result

    statuses = [
        item["status"]
        for item in (event_result, request_result)
        if item is not None
    ]
    result["status"] = "ok" if statuses and all(status == "ok" for status in statuses) else "not_found"
    business_codes = [
        item.get("business_code")
        for item in (event_result, request_result)
        if item is not None and item.get("business_code")
    ]
    if business_codes:
        result["business_code"] = business_codes[0]
    return result


def build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Query ring snapshots and request hit trajectories.")
    parser.add_argument("--output-dir", type=Path, required=True)
    parser.add_argument(
        "--event",
        "--event-seq",
        dest="event_seq",
        type=int,
        help="Event sequence to query; 0 denotes the initial ring.",
    )
    parser.add_argument("--request-key", help="Canonical zoom/x/y request key to trace.")
    parser.add_argument(
        "--compact",
        action="store_true",
        help="Emit compact single-line JSON instead of indented JSON.",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_arg_parser()
    args = parser.parse_args(argv)
    if args.event_seq is None and args.request_key is None:
        parser.error("at least one of --event or --request-key is required")
    result = query_combined(args.output_dir, args.event_seq, args.request_key)
    try:
        if args.compact:
            print(json.dumps(result, ensure_ascii=False, sort_keys=True, separators=(",", ":")))
        else:
            print(json.dumps(result, ensure_ascii=False, sort_keys=True, indent=2))
    except BrokenPipeError:
        return 0
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
