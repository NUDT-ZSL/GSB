#!/usr/bin/env python3
"""Verify one benchmark run against the deterministic seed truth and write checklists."""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import sys
from pathlib import Path
from typing import Any

SCRIPT_DIR = Path(__file__).resolve().parent
ROOT_DIR = SCRIPT_DIR.parent
sys.path.insert(0, str(SCRIPT_DIR))

import workshop_common as wc  # noqa: E402


def sha256_json(value: Any) -> str:
    encoded = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode(
        "utf-8"
    )
    return hashlib.sha256(encoded).hexdigest()


def index_rows(rows: list[dict[str, Any]], key: str) -> dict[str, dict[str, Any]]:
    result: dict[str, dict[str, Any]] = {}
    for row in rows:
        result[str(row.get(key))] = row
    return result


def percentile(values: list[float], percent: float) -> float:
    return wc.percentile(sorted(values), percent)


def analyze_run(run_dir: Path, cert_manifest_path: Path | None = None) -> dict[str, Any]:
    run_dir = run_dir.resolve()
    cert_manifest_path = cert_manifest_path or (ROOT_DIR / "certs" / "cert-manifest.json")
    manifest = wc.load_cert_manifest(cert_manifest_path)

    expected_connections = wc.read_jsonl(run_dir / "expected_connections.jsonl")
    expected_requests = wc.read_jsonl(run_dir / "expected_requests.jsonl")
    client_requests = wc.read_jsonl(run_dir / "client_requests.jsonl")
    client_connections = wc.read_jsonl(run_dir / "client_connections.jsonl")
    server_connection_events = wc.read_jsonl(run_dir / "connections.jsonl")
    server_all_request_events = wc.read_jsonl(run_dir / "requests.jsonl")
    control_events = wc.read_jsonl(run_dir / "control.jsonl")
    client_summary_path = run_dir / "client_summary.json"
    client_summary = json.loads(client_summary_path.read_text(encoding="utf-8")) if client_summary_path.exists() else {}
    orchestrator_path = run_dir / "orchestrator.json"
    orchestrator = json.loads(orchestrator_path.read_text(encoding="utf-8")) if orchestrator_path.exists() else {}

    server_requests = [
        row for row in server_all_request_events if row.get("event") == "request"
    ]
    attribution_violation_events = [
        row for row in server_all_request_events if row.get("event") == "attribution_violation"
    ]
    server_open_by_conn = index_rows(
        [row for row in server_connection_events if row.get("event") == "open"], "conn_id"
    )
    server_close_by_conn = index_rows(
        [row for row in server_connection_events if row.get("event") == "close"], "conn_id"
    )
    client_open_by_conn = index_rows(
        [row for row in client_connections if row.get("event") == "client_conn_open"], "conn_id"
    )
    client_close_by_conn = index_rows(
        [row for row in client_connections if row.get("event") == "client_conn_close"], "conn_id"
    )
    expected_conn_by_id = index_rows(expected_connections, "conn_id")
    expected_req_by_id = index_rows(expected_requests, "request_id")
    client_req_by_id = index_rows(client_requests, "request_id")
    server_req_by_id = index_rows(server_requests, "request_id")

    duplicate_client_ids = len(client_requests) - len(client_req_by_id)
    duplicate_server_ids = len(server_requests) - len(server_req_by_id)
    expected_ids = set(expected_req_by_id)
    client_ids = set(client_req_by_id)
    server_ids = set(server_req_by_id)

    attribution_errors: list[dict[str, Any]] = []
    request_check_rows: list[dict[str, Any]] = []
    for request_id, expected in expected_req_by_id.items():
        expected_cert_generation = expected_conn_by_id[expected["conn_id"]][
            "expected_cert_generation"
        ]
        client_row = client_req_by_id.get(request_id)
        server_row = server_req_by_id.get(request_id)
        reasons: list[str] = []

        if client_row is None:
            reasons.append("missing_client_record")
        elif not client_row.get("success"):
            reasons.extend(client_row.get("mismatch_reasons", ["client_request_failed"]))

        if server_row is None:
            reasons.append("missing_server_record")
        else:
            if server_row.get("status") != "ok" or server_row.get("result") != "success":
                reasons.append(f"server_status={server_row.get('status')}/{server_row.get('result')}")
            if server_row.get("booth_id") != expected["booth_id"]:
                reasons.append(
                    f"server_booth expected={expected['booth_id']} actual={server_row.get('booth_id')}"
                )
            if server_row.get("conn_id") != expected["conn_id"]:
                reasons.append(
                    f"server_conn expected={expected['conn_id']} actual={server_row.get('conn_id')}"
                )
            if server_row.get("certificate_generation") != expected_cert_generation:
                reasons.append(
                    "server_cert_generation expected="
                    f"{expected_cert_generation} actual={server_row.get('certificate_generation')}"
                )
            field_map = {
                "message_type": "msg_type",
                "shape_id": "shape_id",
                "path_sequence": "path_seq",
                "cut_feed_um_s": "cut_feed_um_s",
                "cut_depth_um": "cut_depth_um",
                "path_x_um": "path_x_um",
                "path_y_um": "path_y_um",
                "path_z_um": "path_z_um",
            }
            for server_field, expected_field in field_map.items():
                if server_row.get(server_field) != expected.get(expected_field):
                    reasons.append(
                        f"{server_field}:expected={expected.get(expected_field)},"
                        f"actual={server_row.get(server_field)}"
                    )
            receipt = expected["expected_receipt"]
            for field in ["light_r", "light_g", "light_b", "light_brightness_pct", "receipt_code"]:
                if server_row.get(field) != receipt[field]:
                    reasons.append(
                        f"server_{field}:expected={receipt[field]} actual={server_row.get(field)}"
                    )
            if server_row.get("checksum_hex") != expected["request_checksum_hex"]:
                reasons.append("server_checksum_mismatch")

        if client_row is not None:
            if client_row.get("booth_id") != expected["booth_id"]:
                reasons.append("client_booth_mismatch")
            if client_row.get("conn_id") != expected["conn_id"]:
                reasons.append("client_conn_mismatch")
            if client_row.get("observed_cert_generation") != expected_cert_generation:
                reasons.append("client_observed_cert_generation_mismatch")
            client_receipt = client_row.get("receipt") or {}
            if client_receipt.get("checksum_hex") != expected["request_checksum_hex"]:
                reasons.append("client_receipt_checksum_mismatch")

        attribution_match = not reasons
        request_check_rows.append(
            {
                "request_id": request_id,
                "booth_id": expected["booth_id"],
                "conn_id": expected["conn_id"],
                "category": expected["category"],
                "window": expected["window"],
                "attribution_match": attribution_match,
                "reasons": reasons,
            }
        )
        if not attribution_match:
            attribution_errors.append(
                {
                    "request_id": request_id,
                    "booth_id": expected["booth_id"],
                    "conn_id": expected["conn_id"],
                    "reasons": reasons,
                }
            )

    unexpected_client_ids = sorted(client_ids - expected_ids)
    unexpected_server_ids = sorted(server_ids - expected_ids)
    missing_client_ids = sorted(expected_ids - client_ids)
    missing_server_ids = sorted(expected_ids - server_ids)

    connection_checklist: list[dict[str, Any]] = []
    canonical_connections: list[dict[str, Any]] = []
    forced_connection_ids: list[str] = []
    affected_connection_ids: list[str] = []
    abnormal_close_reasons: dict[str, int] = {}

    for expected_conn in expected_connections:
        conn_id = expected_conn["conn_id"]
        server_open = server_open_by_conn.get(conn_id)
        server_close = server_close_by_conn.get(conn_id)
        client_open = client_open_by_conn.get(conn_id)
        client_close = client_close_by_conn.get(conn_id)
        conn_requests = [row for row in request_check_rows if row["conn_id"] == conn_id]
        success_count = sum(1 for row in conn_requests if row["attribution_match"])
        conn_errors = [row for row in conn_requests if not row["attribution_match"]]
        expected_fp = wc.expected_fingerprint(manifest, expected_conn["expected_cert_generation"])
        issues: list[str] = []

        if server_open is None:
            issues.append("missing_server_open")
        else:
            if server_open.get("booth_id") != expected_conn["booth_id"]:
                issues.append("server_open_booth_mismatch")
            if server_open.get("role_code") != expected_conn["role_code"]:
                issues.append("server_open_role_mismatch")
            if server_open.get("certificate_generation") != expected_conn["expected_cert_generation"]:
                issues.append("server_open_cert_generation_mismatch")
            if server_open.get("certificate_fingerprint_sha256") != expected_fp:
                issues.append("server_open_cert_fingerprint_mismatch")
        if server_close is None:
            issues.append("missing_server_close")
        if client_open is None:
            issues.append("missing_client_open")
        elif client_open.get("cert_fingerprint_sha256") != expected_fp:
            issues.append("client_open_cert_fingerprint_mismatch")
        if client_close is None:
            issues.append("missing_client_close")
        elif client_close.get("error"):
            issues.append(f"client_connection_error:{client_close.get('error')}")

        close_reason = (server_close or {}).get("close_reason", "")
        abnormal_close = close_reason != "client_eof"
        if close_reason:
            abnormal_close_reasons[close_reason] = abnormal_close_reasons.get(close_reason, 0) + 1
        if abnormal_close:
            forced_connection_ids.append(conn_id)
            issues.append(f"abnormal_server_close:{close_reason}")
        if conn_errors:
            issues.extend(f"request_error:{row['request_id']}" for row in conn_errors[:5])

        affected = bool(issues)
        if affected:
            affected_connection_ids.append(conn_id)
        category = expected_conn["category"]
        row = {
            "booth_id": expected_conn["booth_id"],
            "conn_id": conn_id,
            "role_code": expected_conn["role_code"],
            "role": expected_conn["role"],
            "category": category,
            "expected_cert_generation": expected_conn["expected_cert_generation"],
            "server_cert_generation": (server_open or {}).get("certificate_generation"),
            "certificate_fingerprint_sha256": (server_open or {}).get(
                "certificate_fingerprint_sha256"
            ),
            "planned_connect_at_ms": expected_conn["connect_at_ms"],
            "planned_close_at_ms": expected_conn["close_at_ms"],
            "request_count_expected": len(conn_requests),
            "request_attribution_success_count": success_count,
            "attribution_match": not conn_errors and not any(
                "request_error" in issue for issue in issues
            ),
            "server_close_reason": close_reason,
            "forced_disconnect": abnormal_close,
            "affected": affected,
            "impact_class": "none" if not affected else category,
            "issue_count": len(issues),
            "issues": ";".join(issues),
            "evidence": f"{run_dir.name}/connections.jsonl;{run_dir.name}/requests.jsonl;"
            f"{run_dir.name}/client_requests.jsonl",
        }
        connection_checklist.append(row)
        canonical_connections.append(
            {
                "conn_id": conn_id,
                "booth_id": expected_conn["booth_id"],
                "role_code": expected_conn["role_code"],
                "role": expected_conn["role"],
                "category": category,
                "expected_cert_generation": expected_conn["expected_cert_generation"],
                "server_cert_generation": (server_open or {}).get("certificate_generation"),
                "certificate_fingerprint_sha256": (server_open or {}).get(
                    "certificate_fingerprint_sha256"
                ),
                "connect_at_ms": expected_conn["connect_at_ms"],
                "close_at_ms": expected_conn["close_at_ms"],
                "event_count": len(conn_requests),
                "request_success_count": success_count,
                "attribution_match": row["attribution_match"],
                "server_close_reason": close_reason,
                "forced_disconnect": abnormal_close,
                "affected": affected,
            }
        )

    canonical_connections.sort(key=lambda row: row["conn_id"])

    error_request_ids = {error["request_id"] for error in attribution_errors}
    canonical_requests: list[dict[str, Any]] = []
    for expected in expected_requests:
        server_row = server_req_by_id.get(expected["request_id"], {})
        client_row = client_req_by_id.get(expected["request_id"], {})
        receipt = expected["expected_receipt"]
        canonical_requests.append(
            {
                "request_id": expected["request_id"],
                "booth_id": expected["booth_id"],
                "conn_id": expected["conn_id"],
                "role": expected["role"],
                "category": expected["category"],
                "window": expected["window"],
                "message_type": expected["msg_type"],
                "scheduled_at_ms": expected["at_ms"],
                "shape_id": expected["shape_id"],
                "path_sequence": expected["path_seq"],
                "cut_feed_um_s": expected["cut_feed_um_s"],
                "cut_depth_um": expected["cut_depth_um"],
                "path_x_um": expected["path_x_um"],
                "path_y_um": expected["path_y_um"],
                "path_z_um": expected["path_z_um"],
                "expected_light_r": receipt["light_r"],
                "expected_light_g": receipt["light_g"],
                "expected_light_b": receipt["light_b"],
                "expected_light_brightness_pct": receipt["light_brightness_pct"],
                "request_checksum_hex": expected["request_checksum_hex"],
                "client_success": bool(client_row.get("success")),
                "client_validation_ok": bool(client_row.get("validation_ok")),
                "client_observed_cert_generation": client_row.get("observed_cert_generation"),
                "server_status": server_row.get("status"),
                "server_booth_id": server_row.get("booth_id"),
                "server_conn_id": server_row.get("conn_id"),
                "server_cert_generation": server_row.get("certificate_generation"),
                "server_light_r": server_row.get("light_r"),
                "server_light_g": server_row.get("light_g"),
                "server_light_b": server_row.get("light_b"),
                "server_light_brightness_pct": server_row.get("light_brightness_pct"),
                "server_checksum_hex": server_row.get("checksum_hex"),
                "attribution_match": expected["request_id"] not in error_request_ids,
            }
        )
    canonical_requests.sort(key=lambda row: row["request_id"])

    client_request_by_id = client_req_by_id
    core_base = [
        row
        for row in client_requests
        if row.get("window") == "baseline" and row.get("role") == wc.ROLE_NAMES[wc.ROLE_LONG_OLD]
    ]
    core_switch = [
        row
        for row in client_requests
        if row.get("window") == "switch" and row.get("role") == wc.ROLE_NAMES[wc.ROLE_LONG_OLD]
    ]
    core_base_ok = [row for row in core_base if row.get("success") and row.get("validation_ok")]
    core_switch_ok = [row for row in core_switch if row.get("success") and row.get("validation_ok")]
    timeline = wc.TIMELINE
    baseline_window_s = (timeline["baseline_end_ms"] - timeline["baseline_start_ms"]) / 1000.0
    switch_window_s = (timeline["switch_end_ms"] - timeline["switch_start_ms"]) / 1000.0
    baseline_rps = len(core_base_ok) / baseline_window_s
    switch_rps = len(core_switch_ok) / switch_window_s
    throughput_drop_pct = max(0.0, (baseline_rps - switch_rps) / baseline_rps * 100.0) if baseline_rps else 100.0

    baseline_p99 = percentile([float(row["latency_ms"]) for row in core_base_ok], 0.99)
    switch_p99 = percentile([float(row["latency_ms"]) for row in core_switch_ok], 0.99)
    p99_increase_ms = max(0.0, switch_p99 - baseline_p99)

    frame_baseline = [row for row in core_base_ok if row.get("message_type") == 1]
    frame_rps_baseline = len(frame_baseline) / baseline_window_s

    long_switch_rows = core_switch
    long_switch_ok = core_switch_ok
    long_success_rate_pct = 100.0 * len(long_switch_ok) / len(long_switch_rows) if long_switch_rows else 0.0
    existing_long_connections = [
        row for row in expected_connections if row["category"] == "existing_long"
    ]
    forced_existing_count = sum(
        1 for row in connection_checklist if row["category"] == "existing_long" and row["forced_disconnect"]
    )
    forced_reconnect_rate_pct = (
        100.0 * forced_existing_count / len(existing_long_connections)
        if existing_long_connections
        else 0.0
    )

    old_material_after_coexistence = [
        row
        for row in client_requests
        if row.get("observed_cert_generation") == wc.CERT_OLD
        and float(row.get("send_offset_ms", 0.0)) >= timeline["coexistence_end_ms"]
    ]
    new_material_connections = [
        row for row in expected_connections if row["expected_cert_generation"] == wc.CERT_NEW
    ]
    new_material_verified = sum(
        1
        for row in connection_checklist
        if row["expected_cert_generation"] == wc.CERT_NEW
        and row["server_cert_generation"] == wc.CERT_NEW
        and row["certificate_fingerprint_sha256"] == wc.expected_fingerprint(
            manifest, wc.CERT_NEW
        )
    )
    old_material_connections = [
        row for row in expected_connections if row["expected_cert_generation"] == wc.CERT_OLD
    ]
    old_material_verified = sum(
        1
        for row in connection_checklist
        if row["expected_cert_generation"] == wc.CERT_OLD
        and row["server_cert_generation"] == wc.CERT_OLD
        and row["certificate_fingerprint_sha256"] == wc.expected_fingerprint(
            manifest, wc.CERT_OLD
        )
    )

    reuse_connections = [row for row in expected_connections if row["category"] == "idle_reuse"]
    idle_reuse_verified = 0
    for conn in reuse_connections:
        events = conn["events"]
        early = [event["at_ms"] for event in events if event["window"] == "pre_baseline"]
        resumed = [event["at_ms"] for event in events if event["window"] == "switch"]
        if early and resumed and min(resumed) - max(early) >= 5000:
            checklist_row = next(
                row for row in connection_checklist if row["conn_id"] == conn["conn_id"]
            )
            if checklist_row["attribution_match"] and not checklist_row["affected"]:
                idle_reuse_verified += 1

    scope_counts = {
        "existing_long": sum(
            1
            for row in connection_checklist
            if row["category"] == "existing_long" and row["attribution_match"] and not row["affected"]
        ),
        "idle_reuse": idle_reuse_verified,
        "new_during_switch": sum(
            1
            for row in connection_checklist
            if row["category"] == "new_during_switch"
            and row["attribution_match"]
            and not row["affected"]
        ),
        "new_after_switch": sum(
            1
            for row in connection_checklist
            if row["category"] == "post_switch_new"
            and row["attribution_match"]
            and not row["affected"]
        ),
    }

    new_open_offsets = [
        float(row.get("connected_offset_ms") or 0.0)
        for row in client_connections
        if row.get("event") == "client_conn_open"
        and row.get("category") == "post_switch_new"
    ]
    rotation_to_all_new_s = (
        max(new_open_offsets) - timeline["switch_start_ms"]
    ) / 1000.0 if new_open_offsets else 0.0

    booth_checklist: list[dict[str, Any]] = []
    booth_ids = sorted({row["booth_id"] for row in expected_connections})
    for booth_id in booth_ids:
        rows = [row for row in connection_checklist if row["booth_id"] == booth_id]
        by_category = {row["category"]: row for row in rows}
        long_row = by_category.get("existing_long")
        reuse_row = by_category.get("idle_reuse")
        aux_row = by_category.get("new_during_switch")
        new_row = by_category.get("post_switch_new")
        booth_checklist.append(
            {
                "booth_id": booth_id,
                "existing_long_conn_id": (long_row or {}).get("conn_id", ""),
                "existing_long_requests": (long_row or {}).get("request_count_expected", 0),
                "existing_long_verified": bool((long_row or {}).get("attribution_match")),
                "idle_reuse_conn_id": (reuse_row or {}).get("conn_id", ""),
                "idle_reuse_verified": bool((reuse_row or {}).get("attribution_match")),
                "new_during_switch_conn_id": (aux_row or {}).get("conn_id", ""),
                "new_during_switch_verified": bool((aux_row or {}).get("attribution_match")),
                "new_after_switch_conn_id": (new_row or {}).get("conn_id", ""),
                "new_after_switch_verified": bool((new_row or {}).get("attribution_match")),
                "all_receipts_verified": all(row["attribution_match"] for row in rows),
                "affected_connection_count": sum(1 for row in rows if row["affected"]),
                "unaffected_connection_count": sum(1 for row in rows if not row["affected"]),
                "affected_categories": ";".join(
                    sorted({row["category"] for row in rows if row["affected"]})
                ),
                "scope_categories_observed": ";".join(
                    category
                    for category, row in [
                        ("existing_long", long_row),
                        ("idle_reuse", reuse_row),
                        ("new_during_switch", aux_row),
                        ("new_after_switch", new_row),
                    ]
                    if row is not None
                ),
            }
        )

    clients = int(client_summary.get("clients") or max(booth_ids))
    success_threshold = 99.0 if clients >= 900 else 99.5
    failures: list[str] = []
    if duplicate_client_ids or duplicate_server_ids:
        failures.append(f"duplicate request ids client={duplicate_client_ids} server={duplicate_server_ids}")
    if missing_client_ids:
        failures.append(f"missing client records: {len(missing_client_ids)}")
    if missing_server_ids:
        failures.append(f"missing server records: {len(missing_server_ids)}")
    if unexpected_client_ids:
        failures.append(f"unexpected client request ids: {len(unexpected_client_ids)}")
    if unexpected_server_ids:
        failures.append(f"unexpected server request ids: {len(unexpected_server_ids)}")
    if attribution_errors:
        failures.append(f"attribution errors: {len(attribution_errors)}")
    if attribution_violation_events:
        failures.append(f"server attribution violation events: {len(attribution_violation_events)}")
    if long_success_rate_pct < success_threshold:
        failures.append(
            f"existing-long success {long_success_rate_pct:.4f}% < {success_threshold}%"
        )
    if forced_reconnect_rate_pct > 0.5:
        failures.append(f"forced reconnect rate {forced_reconnect_rate_pct:.4f}% > 0.5%")
    if throughput_drop_pct > 15.0:
        failures.append(f"throughput drop {throughput_drop_pct:.4f}% > 15%")
    if p99_increase_ms > 50.0:
        failures.append(f"p99 increase {p99_increase_ms:.4f}ms > 50ms")
    if clients >= 400 and frame_rps_baseline < 400.0:
        failures.append(f"baseline frame throughput {frame_rps_baseline:.2f} rps < 400")
    if old_material_after_coexistence:
        failures.append(f"old-cert requests after coexistence: {len(old_material_after_coexistence)}")
    if new_material_verified != len(new_material_connections):
        failures.append(
            f"new-cert connections verified {new_material_verified}/{len(new_material_connections)}"
        )
    if old_material_verified != len(old_material_connections):
        failures.append(
            f"old-cert connections verified {old_material_verified}/{len(old_material_connections)}"
        )
    for category, count in scope_counts.items():
        if count == 0:
            failures.append(f"scope coverage missing category {category}")
    if client_summary.get("client_connection_error_count", 0):
        failures.append(
            f"client connection errors: {client_summary.get('client_connection_error_count')}"
        )
    if rotation_to_all_new_s > 30.0:
        failures.append(f"switch cutover duration {rotation_to_all_new_s:.2f}s > 30s")

    rotate_events = [row for row in control_events if row.get("event") == "cert_rotate"]
    analysis = {
        "schema": "ice-workshop-run-analysis-v1",
        "run_dir": str(run_dir),
        "scenario_id": client_summary.get("scenario_id", f"c{clients}-seed"),
        "seed": client_summary.get("seed", wc.SEED_DEFAULT),
        "clients": clients,
        "passed": not failures,
        "failures": failures,
        "counts": {
            "expected_connections": len(expected_connections),
            "expected_requests": len(expected_requests),
            "client_requests": len(client_requests),
            "server_requests": len(server_requests),
            "server_attribution_violation_events": len(attribution_violation_events),
            "attribution_error_requests": len(attribution_errors),
            "attribution_error_connections": len(
                {row["conn_id"] for row in attribution_errors}
            ),
            "forced_disconnect_connections": len(forced_connection_ids),
            "affected_connections": len(affected_connection_ids),
            "old_material_requests_after_coexistence": len(old_material_after_coexistence),
        },
        "sla": {
            "existing_long_switch_success_rate_pct": round(long_success_rate_pct, 6),
            "existing_long_switch_requests": len(long_switch_rows),
            "existing_long_switch_success": len(long_switch_ok),
            "success_threshold_pct": success_threshold,
            "forced_reconnect_rate_pct": round(forced_reconnect_rate_pct, 6),
            "forced_existing_connections": forced_existing_count,
            "existing_long_connections": len(existing_long_connections),
            "throughput_baseline_core_rps": round(baseline_rps, 6),
            "throughput_switch_core_rps": round(switch_rps, 6),
            "throughput_drop_pct": round(throughput_drop_pct, 6),
            "throughput_drop_limit_pct": 15.0,
            "baseline_frame_rps": round(frame_rps_baseline, 6),
            "frame_rps_limit": 400.0,
            "baseline_p99_latency_ms": round(baseline_p99, 6),
            "switch_p99_latency_ms": round(switch_p99, 6),
            "p99_increase_ms": round(p99_increase_ms, 6),
            "p99_increase_limit_ms": 50.0,
            "switch_measurement_window_s": switch_window_s,
            "rotation_to_all_new_connections_s": round(rotation_to_all_new_s, 6),
            "switch_duration_limit_s": 30.0,
        },
        "scope_coverage": scope_counts,
        "certificate_material": {
            "old_connections_verified": old_material_verified,
            "old_connections_total": len(old_material_connections),
            "new_connections_verified": new_material_verified,
            "new_connections_total": len(new_material_connections),
            "old_fingerprint_sha256": manifest["materials"]["old"]["fingerprint_sha256"],
            "new_fingerprint_sha256": manifest["materials"]["new"]["fingerprint_sha256"],
            "rotate_events": rotate_events,
        },
        "close_reason_counts": abnormal_close_reasons,
        "client_summary": client_summary,
        "orchestrator": orchestrator,
        "attribution_errors": attribution_errors[:100],
    }

    canonical_hashes = {
        "canonical_connections_sha256": sha256_json(canonical_connections),
        "canonical_requests_sha256": sha256_json(canonical_requests),
        "booth_checklist_sha256": None,
    }
    artifacts = {
        "analysis": analysis,
        "canonical_connections": canonical_connections,
        "canonical_requests": canonical_requests,
        "connection_checklist": connection_checklist,
        "booth_checklist": booth_checklist,
        "canonical_hashes": canonical_hashes,
    }
    return artifacts


def write_artifacts(run_dir: Path, artifacts: dict[str, Any]) -> None:
    run_dir = run_dir.resolve()
    (run_dir / "analysis.json").write_text(
        json.dumps(artifacts["analysis"], ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    (run_dir / "canonical_connections.json").write_text(
        json.dumps(artifacts["canonical_connections"], ensure_ascii=False, indent=2, sort_keys=True)
        + "\n",
        encoding="utf-8",
    )
    (run_dir / "canonical_requests.json").write_text(
        json.dumps(artifacts["canonical_requests"], ensure_ascii=False, indent=2, sort_keys=True)
        + "\n",
        encoding="utf-8",
    )

    connection_fields = list(artifacts["connection_checklist"][0].keys()) if artifacts["connection_checklist"] else []
    with (run_dir / "booth_connection_checklist.csv").open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=connection_fields)
        writer.writeheader()
        writer.writerows(artifacts["connection_checklist"])

    booth_fields = list(artifacts["booth_checklist"][0].keys()) if artifacts["booth_checklist"] else []
    booth_csv_path = run_dir / "booth_checklist.csv"
    with booth_csv_path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=booth_fields)
        writer.writeheader()
        writer.writerows(artifacts["booth_checklist"])

    booth_hash = hashlib.sha256(booth_csv_path.read_bytes()).hexdigest()
    artifacts["canonical_hashes"]["booth_checklist_sha256"] = booth_hash
    (run_dir / "canonical_hashes.json").write_text(
        json.dumps(artifacts["canonical_hashes"], ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )


def verify_run(run_dir: str | Path, cert_manifest: str | Path | None = None) -> dict[str, Any]:
    artifacts = analyze_run(Path(run_dir), Path(cert_manifest) if cert_manifest else None)
    write_artifacts(Path(run_dir), artifacts)
    return artifacts["analysis"]


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run-dir", required=True)
    parser.add_argument("--cert-manifest", default=None)
    args = parser.parse_args()
    analysis = verify_run(args.run_dir, args.cert_manifest)
    sla = analysis["sla"]
    print(
        f"verify {Path(args.run_dir).name}: passed={analysis['passed']} "
        f"requests={analysis['counts']['expected_requests']} "
        f"success_rate={sla['existing_long_switch_success_rate_pct']:.4f}% "
        f"attr_errors={analysis['counts']['attribution_error_requests']} "
        f"drop={sla['throughput_drop_pct']:.3f}% "
        f"p99_delta={sla['p99_increase_ms']:.3f}ms"
    )
    if analysis["failures"]:
        for failure in analysis["failures"]:
            print(f"FAIL: {failure}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
