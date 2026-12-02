"""Built-in acceptance checks with hand-constructed truth samples."""

from __future__ import annotations

import contextlib
import io
import json
import shutil
import tempfile
import traceback
from pathlib import Path
from typing import Any

from .common import canonical_dumps, sha256_file, write_json, write_jsonl
from .diagnostics import query_request
from .generator import generate_dataset
from .pipeline import load_dataset, perform_recovery, run_pipeline
from .snapshot import (
    SnapshotVersionConflictError,
    check_snapshot_topology_compatibility,
    load_snapshot,
)
from .topology import parse_topology


def _check(results: list[dict[str, Any]], name: str, condition: bool, detail: Any = None) -> bool:
    item = {"name": name, "passed": bool(condition), "detail": detail}
    results.append(item)
    return bool(condition)


def _single_burst_scenario(base: Path) -> Path:
    data_dir = base / "single_burst_data"
    data_dir.mkdir(parents=True, exist_ok=True)
    topology = {
        "schema": "reading-platform-topology/v1",
        "topology_version": "ACCEPT-TOPO-SINGLE-BURST-v1",
        "nodes": [
            {"id": "teacher-acc", "role": "teacher", "address": "192.0.2.10", "port": 50001},
            {"id": "fp-acc", "role": "forward_proxy", "address": "192.0.2.11", "port": 8080},
            {"id": "rp-acc", "role": "reverse_proxy", "address": "192.0.2.12", "port": 8443},
            {"id": "q-acc", "role": "job_queue", "address": "192.0.2.13", "port": 6379},
        ],
        "edges": [
            {"id": "e-teacher-fp-up", "source": "teacher-acc", "target": "fp-acc", "direction": "uplink", "base_latency_ms": 5},
            {"id": "e-fp-rp-up", "source": "fp-acc", "target": "rp-acc", "direction": "uplink", "base_latency_ms": 10},
            {"id": "e-rp-q-up", "source": "rp-acc", "target": "q-acc", "direction": "uplink", "base_latency_ms": 15},
            {"id": "e-q-rp-down", "source": "q-acc", "target": "rp-acc", "direction": "downlink", "base_latency_ms": 15},
            {"id": "e-rp-fp-down", "source": "rp-acc", "target": "fp-acc", "direction": "downlink", "base_latency_ms": 10},
            {"id": "e-fp-teacher-down", "source": "fp-acc", "target": "teacher-acc", "direction": "downlink", "base_latency_ms": 5},
        ],
    }
    policy = {
        "schema": "reading-platform-attribution-policy/v1",
        "seed": 7,
        "window_ms": 100,
        "health_threshold": 0.80,
        "min_degraded_duration_ms": 1,
        "overlap_weight": 0.6,
        "drop_weight": 0.4,
    }
    request = {
        "request_id": "ACC-0001",
        "teacher_id": "T01",
        "teacher_node_id": "teacher-acc",
        "file_name": "acceptance.m4a",
        "file_size_bytes": 1000,
        "response_bytes": 64,
        "arrival_ms": 0,
        "arrival_time_iso": "2026-12-03T18:00:00+08:00",
    }

    health: list[dict[str, Any]] = []
    for edge in topology["edges"]:
        edge_id = edge["id"]
        if edge_id == "e-fp-rp-up":
            points = [(40, 0.40, 0.25), (140, 0.40, 0.25), (240, 0.40, 0.25)]
        else:
            points = [(t, 0.99, 0.0) for t in (0, 100, 200, 300, 400)]
        for index, (time_ms, health_value, loss_rate) in enumerate(points, start=1):
            health.append(
                {
                    "sample_id": f"HS-ACC-{edge_id}-{index}",
                    "edge_id": edge_id,
                    "time_ms": time_ms,
                    "health": health_value,
                    "loss_rate": loss_rate,
                }
            )

    timeline = [
        ("e-teacher-fp-up", "uplink", "fp-acc", 0, 10, 20, 1000),
        ("e-fp-rp-up", "uplink", "fp-acc", 30, 10, 200, 1000),
        ("e-rp-q-up", "uplink", "rp-acc", 240, 15, 45, 1000),
        ("e-q-rp-down", "downlink", "rp-acc", 300, 0, 30, 64),
        ("e-rp-fp-down", "downlink", "rp-acc", 330, 0, 20, 64),
        ("e-fp-teacher-down", "downlink", "fp-acc", 350, 0, 10, 64),
    ]
    events: list[dict[str, Any]] = []
    seq = 0

    def add_event(time_ms: int, event_type: str, edge_id: str, direction: str, node_id: str, phase: str, payload: int | None = None) -> None:
        nonlocal seq
        seq += 1
        event: dict[str, Any] = {
            "event_id": f"ACC-EVT-{seq:03d}",
            "request_id": "ACC-0001",
            "seq": seq,
            "time_ms": time_ms,
            "event_type": event_type,
            "node_id": node_id,
            "edge_id": edge_id,
            "direction": direction,
            "phase": phase,
        }
        if payload is not None:
            event["payload_bytes"] = payload
        events.append(event)

    for edge_id, direction, node_id, begin, setup_ms, transfer_ms, payload in timeline:
        established = begin + setup_ms
        start = established
        complete = start + transfer_ms
        add_event(begin, "connect_begin", edge_id, direction, node_id, "connection_setup")
        add_event(established, "connection_established", edge_id, direction, node_id, "connection_setup")
        add_event(start, "forward_start", edge_id, direction, node_id, "transfer", payload)
        add_event(complete, "forward_complete", edge_id, direction, node_id, "transfer", payload)
        add_event(complete, "connection_closed", edge_id, direction, node_id, "close")

    write_json(data_dir / "policy.json", policy)
    write_json(data_dir / "topology.json", topology)
    write_jsonl(data_dir / "requests.jsonl", [request])
    write_jsonl(data_dir / "connection_events.jsonl", events)
    write_jsonl(data_dir / "health_samples.jsonl", health)
    write_jsonl(data_dir / "interruptions.jsonl", [])
    return data_dir


def _check_single_burst(results: list[dict[str, Any]], work: Path) -> dict[str, Any]:
    data_dir = _single_burst_scenario(work)
    output_dir = work / "single_burst_output"
    context = run_pipeline(data_dir, output_dir)
    result = context["result"]
    request = result["requests"][0]
    segments = {item["edge_id"]: item for item in request["segment_details"]}
    expected = {
        "e-teacher-fp-up": (30, 0),
        "e-fp-rp-up": (210, 250),
        "e-rp-q-up": (60, 0),
        "e-q-rp-down": (30, 0),
        "e-rp-fp-down": (20, 0),
        "e-fp-teacher-down": (10, 0),
    }
    for edge_id, (expected_latency, expected_drops) in expected.items():
        segment = segments[edge_id]
        _check(
            results,
            f"truth segment {edge_id} latency/drop",
            segment["latency_ms"] == expected_latency
            and segment["dropped_bytes"] == expected_drops,
            {
                "expected_latency_ms": expected_latency,
                "actual_latency_ms": segment["latency_ms"],
                "expected_dropped_bytes": expected_drops,
                "actual_dropped_bytes": segment["dropped_bytes"],
                "drop_calculation": segment.get("drop_calculation"),
            },
        )

    _check(
        results,
        "truth bidirectional total equals segment sum",
        request["bidirectional_total_ms"] == 360
        == sum(item["latency_ms"] for item in request["segment_details"])
        and request["uplink_total_ms"] == 300
        and request["downlink_total_ms"] == 60,
        {"request": request["uplink_total_ms"], "down": request["downlink_total_ms"], "total": request["bidirectional_total_ms"]},
    )
    degraded = result["degraded_intervals_by_edge"]["e-fp-rp-up"]
    _check(
        results,
        "single burst creates exactly target degraded interval",
        len(degraded) == 1
        and degraded[0]["start_ms"] == 40
        and degraded[0]["end_ms"] == 340
        and not result["degraded_intervals_by_edge"].get("e-teacher-fp-up")
        and not result["degraded_intervals_by_edge"].get("e-rp-q-up"),
        degraded,
    )
    attribution = request["attribution"]
    _check(
        results,
        "single burst unique primary segment and uplink direction",
        attribution["attribution_status"] == "attributed"
        and attribution["primary_edge_id"] == "e-fp-rp-up"
        and attribution["primary_direction"] == "uplink"
        and len(attribution["ranking"]) == 1
        and abs(attribution["score"] - 0.6) < 1e-9,
        attribution,
    )
    view = query_request(result, "ACC-0001")
    _check(
        results,
        "diagnostic view agrees with report attribution",
        view["attribution"]["primary_edge_id"] == "e-fp-rp-up"
        and view["attribution"]["primary_direction"] == "uplink"
        and view["segment_details"][1]["dropped_bytes"] == 250,
    )
    return {"request": request, "attribution": attribution}


def _check_rebuild_and_version(results: list[dict[str, Any]], work: Path) -> None:
    data_dir = work / "rebuild_data"
    output_dir = work / "rebuild_output"
    generate_dataset(data_dir, seed=999, request_count=12, teacher_count=3)
    context = run_pipeline(data_dir, output_dir)
    first_comparison = context["recovery"]["comparison"]
    _check(
        results,
        "generated interruption pipeline full/local comparison matches",
        first_comparison["matched"] and first_comparison["difference_count"] == 0,
        first_comparison,
    )

    data = load_dataset(data_dir)
    recovery = perform_recovery(data, output_dir)
    comparison = recovery["comparison"]
    _check(
        results,
        "explicit local snapshot rebuild matches full recomputation per segment",
        comparison["matched"]
        and comparison["difference_count"] == 0
        and comparison["compared_request_count"] == 12
        and comparison["compared_segment_count"] == 66,
        comparison,
    )
    _check(
        results,
        "setup interruption is listed separately and forwarding interruptions rebuilt",
        recovery["setup_failed_request_ids"] == ["REQ-0005"]
        and "REQ-0010" in recovery["rebuilt_request_ids"]
        and "REQ-0005" in recovery["affected_request_ids"],
        {
            "affected": recovery["affected_request_ids"],
            "rebuilt": recovery["rebuilt_request_ids"],
            "setup_failed": recovery["setup_failed_request_ids"],
        },
    )

    snapshot = load_snapshot(output_dir / "snapshots" / "segment_snapshot.json")
    data["topology"].topology_version = "CHANGED-TOPO-VERSION-NEW"
    conflict_raised = False
    conflict_details = None
    try:
        check_snapshot_topology_compatibility(
            snapshot,
            data["topology"].topology_version,
            data["topology"].file_sha256,
        )
    except SnapshotVersionConflictError as exc:
        conflict_raised = True
        conflict_details = exc.details
    _check(
        results,
        "old snapshot mixed with changed topology is rejected with version conflict",
        conflict_raised
        and any(item["reason_code"] == "topology_version_conflict" for item in (conflict_details or {}).get("conflicts", [])),
        conflict_details,
    )


def _check_determinism_and_validation(results: list[dict[str, Any]], work: Path) -> None:
    dir_a = work / "det_a"
    dir_b = work / "det_b"
    paths_a = generate_dataset(dir_a, seed=20261203, request_count=16, teacher_count=4)
    paths_b = generate_dataset(dir_b, seed=20261203, request_count=16, teacher_count=4)
    names = ["policy.json", "topology.json", "requests.jsonl", "connection_events.jsonl", "health_samples.jsonl", "interruptions.jsonl", "manifest.json"]
    hashes_match = all(sha256_file(dir_a / name) == sha256_file(dir_b / name) for name in names)
    _check(results, "same seed produces byte-identical generated files", hashes_match, {name: sha256_file(dir_a / name) for name in names})

    shuffled_dir = work / "det_shuffled"
    shutil.copytree(dir_a, shuffled_dir)
    events_path = shuffled_dir / "connection_events.jsonl"
    rows = [json.loads(line) for line in events_path.read_text(encoding="utf-8").splitlines() if line.strip()]
    import random

    random.Random(424242).shuffle(rows)
    write_jsonl(events_path, rows)
    data_a = load_dataset(dir_a)
    from .engine import analyze_dataset

    result_a = analyze_dataset(
        data_a["topology"],
        data_a["requests"],
        data_a["events"],
        data_a["health_samples"],
        data_a["policy"],
    )
    shuffled_data = load_dataset(shuffled_dir)
    result_shuffled = analyze_dataset(
        shuffled_data["topology"],
        shuffled_data["requests"],
        shuffled_data["events"],
        shuffled_data["health_samples"],
        shuffled_data["policy"],
    )
    _check(
        results,
        "different event loading order yields identical canonical analysis",
        canonical_dumps(result_a) == canonical_dumps(result_shuffled),
        {"result_id_a": result_a.get("result_id"), "result_id_shuffled": result_shuffled.get("result_id")},
    )

    invalid_topology = {
        "topology_version": "invalid-fixture-v1",
        "nodes": [
            {"id": "fp1", "role": "forward_proxy", "address": "10.0.0.1", "port": 8080},
            {"id": "fp1", "role": "reverse_proxy", "address": "10.0.0.2", "port": 8443},
            {"id": "bad-addr", "role": "reverse_proxy", "address": "not-an-ip", "port": 8443},
            {"id": "bad-port", "role": "job_queue", "address": "10.0.0.3", "port": 70000},
            {"id": "rp1", "role": "reverse_proxy", "address": "10.0.0.2", "port": 8443},
            {"id": "q1", "role": "job_queue", "address": "10.0.0.3", "port": 6379},
        ],
        "edges": [
            {"id": "self-loop", "source": "fp1", "target": "fp1", "direction": "uplink", "base_latency_ms": 1},
            {"id": "missing", "source": "fp1", "target": "ghost", "direction": "uplink", "base_latency_ms": 1},
            {"id": "ok-edge", "source": "fp1", "target": "rp1", "direction": "uplink", "base_latency_ms": 1},
        ],
    }
    topology = parse_topology(invalid_topology)
    codes = {item.reason_code for item in topology.rejections}
    required = {"duplicate_node_id", "invalid_address", "invalid_port", "self_loop", "missing_target_node"}
    _check(
        results,
        "topology validation records every requested rejection class",
        required.issubset(codes) and len(topology.nodes) == 3 and len(topology.edges) == 1,
        {"codes": sorted(codes), "rejections": [item.to_dict() for item in topology.rejections]},
    )


def run_acceptance(output_dir: Path | str = "output/acceptance", verbose: bool = True) -> dict[str, Any]:
    output_path = Path(output_dir)
    output_path.mkdir(parents=True, exist_ok=True)
    results: list[dict[str, Any]] = []
    failures: list[str] = []
    details: dict[str, Any] = {}

    with tempfile.TemporaryDirectory(prefix="gsb-acceptance-") as temporary:
        work = Path(temporary)
        checks = [
            ("single_burst_truth", lambda: _check_single_burst(results, work)),
            ("rebuild_and_version", lambda: _check_rebuild_and_version(results, work)),
            ("determinism_and_validation", lambda: _check_determinism_and_validation(results, work)),
        ]
        for name, callback in checks:
            try:
                details[name] = callback()
            except Exception as exc:  # noqa: BLE001 - acceptance report must collect all failures
                failures.append(f"{name}: {type(exc).__name__}: {exc}")
                results.append(
                    {
                        "name": name,
                        "passed": False,
                        "detail": {"traceback": traceback.format_exc()},
                    }
                )

    failed_checks = [item["name"] for item in results if not item["passed"]]
    report = {
        "schema": "acceptance-report/v1",
        "ok": not failures and not failed_checks,
        "check_count": len(results),
        "passed_count": sum(1 for item in results if item["passed"]),
        "failed_checks": failed_checks,
        "failures": failures,
        "checks": results,
        "details": details,
    }
    report_path = write_json(output_path / "acceptance_report.json", report)
    report["report_path"] = str(report_path)
    if verbose:
        for item in results:
            marker = "PASS" if item["passed"] else "FAIL"
            print(f"[{marker}] {item['name']}")
        if report["ok"]:
            print(f"Acceptance OK: {report['passed_count']}/{report['check_count']} checks")
        else:
            print(f"Acceptance FAILED: {report['passed_count']}/{report['check_count']} checks")
    return report
