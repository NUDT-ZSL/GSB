#!/usr/bin/env python3
"""Deterministic concurrent Ice Workshop client and expected-attribution generator."""
from __future__ import annotations

import argparse
import hashlib
import json
import socket
import ssl
import sys
import threading
import time
from pathlib import Path
from typing import Any

SCRIPT_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(SCRIPT_DIR))

import workshop_common as wc  # noqa: E402


class WorkshopClient:
    def __init__(self, args: argparse.Namespace) -> None:
        self.args = args
        self.run_dir = wc.ensure_dir(args.run_dir)
        self.manifest = wc.load_cert_manifest(args.cert_manifest)
        self.scenario = wc.build_scenario(args.clients, args.seed)
        self.scenario_id = self.scenario["scenario_id"]
        self.t0_monotonic_ns = 0
        self.t0_wall_ns = 0
        self.file_lock = threading.Lock()
        self.request_handle = (self.run_dir / "client_requests.jsonl").open("w", encoding="utf-8")
        self.connection_handle = (self.run_dir / "client_connections.jsonl").open(
            "w", encoding="utf-8"
        )
        self.hard_error_count = 0
        self.hard_error_lock = threading.Lock()

    def write_json(self, handle: Any, row: dict[str, Any]) -> None:
        with self.file_lock:
            handle.write(json.dumps(row, ensure_ascii=False, sort_keys=True) + "\n")
            handle.flush()

    def write_truth(self) -> None:
        scenario_json = wc.scenario_to_json(self.scenario)
        (self.run_dir / "truth_scenario.json").write_text(
            json.dumps(scenario_json, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
            encoding="utf-8",
        )
        wc.write_jsonl(
            self.run_dir / "expected_connections.jsonl",
            [connection.to_json() for connection in self.scenario["connections"]],
        )
        expected_requests: list[dict[str, Any]] = []
        for connection in self.scenario["connections"]:
            for event in connection.events:
                row = dict(event)
                row["scenario_id"] = self.scenario_id
                row["category"] = connection.category
                row["role"] = wc.ROLE_NAMES[connection.role_code]
                expected_requests.append(row)
        expected_requests.sort(key=lambda row: (row["at_ms"], row["request_id"]))
        wc.write_jsonl(self.run_dir / "expected_requests.jsonl", expected_requests)

    def wait_until_offset(self, offset_ms: int) -> None:
        target_ns = self.t0_monotonic_ns + int(offset_ms * 1_000_000)
        while True:
            remaining_ns = target_ns - time.monotonic_ns()
            if remaining_ns <= 0:
                return
            time.sleep(min(remaining_ns / 1_000_000_000.0, 0.05))

    def record_hard_error(self) -> None:
        with self.hard_error_lock:
            self.hard_error_count += 1

    def process_event(
        self,
        tls_socket: ssl.SSLSocket,
        spec: wc.ConnectionSpec,
        event: dict[str, Any],
        connection_record: dict[str, Any],
    ) -> dict[str, Any]:
        self.wait_until_offset(int(event["at_ms"]))
        request_body = wc.encode_request_body(event)
        frame = wc.encode_frame(wc.MSG_REQUEST, request_body)

        send_monotonic_ns = time.monotonic_ns()
        send_wall_ns = time.time_ns()
        tls_socket.sendall(frame)

        message_type, response_body = wc.read_frame(tls_socket)
        receive_monotonic_ns = time.monotonic_ns()
        receive_wall_ns = time.time_ns()
        latency_ms = (receive_monotonic_ns - send_monotonic_ns) / 1_000_000.0

        if message_type == wc.MSG_ERROR:
            if len(response_body) >= 4:
                status = int.from_bytes(response_body[0:2], "big")
                message_length = int.from_bytes(response_body[2:4], "big")
                message = response_body[4 : 4 + message_length].decode("utf-8", "replace")
            else:
                status, message = 0, "short error frame"
            raise RuntimeError(f"server error frame status={status} message={message}")
        if message_type != wc.MSG_RESPONSE:
            raise RuntimeError(f"unexpected response frame type={message_type}")

        response = wc.parse_response_body(response_body)
        mismatches: list[str] = []
        identity_fields = [
            "request_id",
            "booth_id",
            "conn_id",
            "msg_type",
            "shape_id",
            "path_seq",
            "cut_feed_um_s",
            "cut_depth_um",
            "path_x_um",
            "path_y_um",
            "path_z_um",
        ]
        for field in identity_fields:
            if response.get(field) != event.get(field):
                mismatches.append(f"{field}:expected={event.get(field)!r},actual={response.get(field)!r}")
        expected_receipt = event["expected_receipt"]
        for field in ["light_r", "light_g", "light_b", "light_brightness_pct", "receipt_code"]:
            if response.get(field) != expected_receipt[field]:
                mismatches.append(
                    f"{field}:expected={expected_receipt[field]},actual={response.get(field)}"
                )
        expected_checksum = int(event["request_checksum_hex"], 16)
        if response.get("checksum") != expected_checksum:
            mismatches.append(
                f"checksum:expected={expected_checksum:016x},actual={response.get('checksum'):016x}"
            )
        if response.get("status") != 0:
            mismatches.append(f"response_status={response.get('status')}")

        success = not mismatches
        connection_record["requests_sent"] += 1
        if success:
            connection_record["requests_success"] += 1
        else:
            connection_record["validation_failures"] += 1
            self.record_hard_error()

        record = {
            "event": "client_request",
            "run_id": self.args.run_id,
            "scenario_id": self.scenario_id,
            "request_id": event["request_id"],
            "booth_id": event["booth_id"],
            "conn_id": event["conn_id"],
            "role_code": event["role_code"],
            "role": wc.ROLE_NAMES[event["role_code"]],
            "category": spec.category,
            "window": event["window"],
            "message_type": event["msg_type"],
            "scheduled_at_ms": event["at_ms"],
            "send_offset_ms": round((send_monotonic_ns - self.t0_monotonic_ns) / 1_000_000.0, 6),
            "receive_offset_ms": round(
                (receive_monotonic_ns - self.t0_monotonic_ns) / 1_000_000.0, 6
            ),
            "send_wall_ns": send_wall_ns,
            "receive_wall_ns": receive_wall_ns,
            "latency_ms": round(latency_ms, 6),
            "success": success,
            "validation_ok": success,
            "mismatch_reasons": mismatches,
            "observed_cert_generation": connection_record["observed_cert_generation"],
            "observed_cert_fingerprint": connection_record["cert_fingerprint_sha256"],
            "response_status": response.get("status"),
            "receipt": {
                "light_r": response.get("light_r"),
                "light_g": response.get("light_g"),
                "light_b": response.get("light_b"),
                "light_brightness_pct": response.get("light_brightness_pct"),
                "receipt_code": response.get("receipt_code"),
                "checksum_hex": f"{response.get('checksum', 0):016x}",
            },
        }
        self.write_json(self.request_handle, record)
        return record

    def run_connection(self, spec: wc.ConnectionSpec) -> None:
        connection_record: dict[str, Any] = {
            "event": "client_conn_close",
            "run_id": self.args.run_id,
            "scenario_id": self.scenario_id,
            "conn_id": spec.conn_id,
            "booth_id": spec.booth_id,
            "role_code": spec.role_code,
            "role": wc.ROLE_NAMES[spec.role_code],
            "category": spec.category,
            "expected_cert_generation": spec.expected_cert_generation,
            "planned_connect_at_ms": spec.connect_at_ms,
            "planned_close_at_ms": spec.close_at_ms,
            "connect_attempt_offset_ms": None,
            "connected_offset_ms": None,
            "closed_offset_ms": None,
            "observed_cert_generation": 0,
            "cert_fingerprint_sha256": None,
            "tls_version": None,
            "cipher": None,
            "requests_sent": 0,
            "requests_success": 0,
            "validation_failures": 0,
            "close_reason": None,
            "error": None,
        }
        raw_socket: socket.socket | None = None
        tls_socket: ssl.SSLSocket | None = None
        try:
            self.wait_until_offset(spec.connect_at_ms)
            connection_record["connect_attempt_offset_ms"] = round(
                (time.monotonic_ns() - self.t0_monotonic_ns) / 1_000_000.0, 6
            )
            raw_socket = socket.create_connection((self.args.host, self.args.port), timeout=10)
            raw_socket.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
            raw_socket.settimeout(15)

            context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
            context.check_hostname = False
            context.verify_mode = ssl.CERT_NONE
            context.minimum_version = ssl.TLSVersion.TLSv1_2
            tls_socket = context.wrap_socket(raw_socket, server_hostname="ice-workshop.local")
            certificate_der = tls_socket.getpeercert(binary_form=True) or b""
            fingerprint = hashlib.sha256(certificate_der).hexdigest()
            expected_fingerprint = wc.expected_fingerprint(
                self.manifest, spec.expected_cert_generation
            )
            old_fingerprint = self.manifest["materials"]["old"]["fingerprint_sha256"].lower()
            new_fingerprint = self.manifest["materials"]["new"]["fingerprint_sha256"].lower()
            if fingerprint == old_fingerprint:
                observed_generation = wc.CERT_OLD
            elif fingerprint == new_fingerprint:
                observed_generation = wc.CERT_NEW
            else:
                observed_generation = 0
            if fingerprint != expected_fingerprint:
                raise RuntimeError(
                    f"certificate material mismatch for {spec.conn_id}: "
                    f"expected gen {spec.expected_cert_generation} fp {expected_fingerprint}, "
                    f"observed {fingerprint}"
                )

            connection_record["connected_offset_ms"] = round(
                (time.monotonic_ns() - self.t0_monotonic_ns) / 1_000_000.0, 6
            )
            connection_record["observed_cert_generation"] = observed_generation
            connection_record["cert_fingerprint_sha256"] = fingerprint
            connection_record["tls_version"] = tls_socket.version()
            connection_record["cipher"] = tls_socket.cipher()[0] if tls_socket.cipher() else None

            open_record = dict(connection_record)
            open_record["event"] = "client_conn_open"
            self.write_json(self.connection_handle, open_record)

            hello_body = wc.encode_hello_body(
                spec.booth_id, spec.conn_id, spec.role_code, self.args.seed
            )
            tls_socket.sendall(wc.encode_frame(wc.MSG_HELLO, hello_body))

            for event in spec.events:
                self.process_event(tls_socket, spec, event, connection_record)

            self.wait_until_offset(spec.close_at_ms)
            connection_record["close_reason"] = "planned_schedule_close"
        except Exception as exc:  # noqa: BLE001 - record every connection failure
            connection_record["error"] = f"{type(exc).__name__}: {exc}"
            connection_record["close_reason"] = "client_connection_error"
            self.record_hard_error()
        finally:
            connection_record["closed_offset_ms"] = round(
                (time.monotonic_ns() - self.t0_monotonic_ns) / 1_000_000.0, 6
            )
            if tls_socket is not None:
                try:
                    tls_socket.close()
                except OSError:
                    pass
            elif raw_socket is not None:
                try:
                    raw_socket.close()
                except OSError:
                    pass
            self.write_json(self.connection_handle, connection_record)

    def write_summary(self) -> dict[str, Any]:
        self.request_handle.close()
        self.connection_handle.close()
        requests = wc.read_jsonl(self.run_dir / "client_requests.jsonl")
        connections = wc.read_jsonl(self.run_dir / "client_connections.jsonl")
        close_rows = [row for row in connections if row.get("event") == "client_conn_close"]
        success_requests = [row for row in requests if row.get("success")]
        latencies = [float(row["latency_ms"]) for row in requests]

        def window_summary(window: str) -> dict[str, Any]:
            rows = [row for row in requests if row.get("window") == window]
            window_latencies = sorted(float(row["latency_ms"]) for row in rows)
            return {
                "requests": len(rows),
                "success": sum(1 for row in rows if row.get("success")),
                "failure": sum(1 for row in rows if not row.get("success")),
                "p50_latency_ms": round(wc.percentile(window_latencies, 0.50), 6),
                "p95_latency_ms": round(wc.percentile(window_latencies, 0.95), 6),
                "p99_latency_ms": round(wc.percentile(window_latencies, 0.99), 6),
                "max_latency_ms": round(max(window_latencies), 6) if window_latencies else 0.0,
            }

        by_role: dict[str, dict[str, Any]] = {}
        for role in sorted({row.get("role", "unknown") for row in requests}):
            rows = [row for row in requests if row.get("role") == role]
            role_latencies = sorted(float(row["latency_ms"]) for row in rows)
            by_role[role] = {
                "requests": len(rows),
                "success": sum(1 for row in rows if row.get("success")),
                "p99_latency_ms": round(wc.percentile(role_latencies, 0.99), 6),
            }

        connection_errors = [row for row in close_rows if row.get("error")]
        summary = {
            "schema": "ice-workshop-client-summary-v1",
            "run_id": self.args.run_id,
            "scenario_id": self.scenario_id,
            "seed": self.args.seed,
            "clients": self.args.clients,
            "host": self.args.host,
            "port": self.args.port,
            "t0_monotonic_ns": self.t0_monotonic_ns,
            "t0_wall_ns": self.t0_wall_ns,
            "planned_connection_count": self.scenario["connection_count"],
            "client_connection_close_count": len(close_rows),
            "client_connection_error_count": len(connection_errors),
            "client_connection_errors": [
                {"conn_id": row["conn_id"], "error": row.get("error")}
                for row in connection_errors[:20]
            ],
            "request_count": len(requests),
            "success_count": len(success_requests),
            "failure_count": len(requests) - len(success_requests),
            "validation_failure_count": sum(
                1 for row in requests if not row.get("validation_ok")
            ),
            "hard_error_count": self.hard_error_count,
            "latency_ms": {
                "p50": round(wc.percentile(sorted(latencies), 0.50), 6),
                "p95": round(wc.percentile(sorted(latencies), 0.95), 6),
                "p99": round(wc.percentile(sorted(latencies), 0.99), 6),
                "max": round(max(latencies), 6) if latencies else 0.0,
            },
            "by_window": {
                window: window_summary(window)
                for window in ["pre_baseline", "baseline", "switch", "post"]
            },
            "by_role": by_role,
        }
        (self.run_dir / "client_summary.json").write_text(
            json.dumps(summary, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
            encoding="utf-8",
        )
        print(
            f"client done scenario={self.scenario_id} connections={len(close_rows)} "
            f"requests={len(requests)} success={len(success_requests)} "
            f"failures={summary['failure_count']} p99={summary['latency_ms']['p99']:.3f}ms"
        )
        return summary

    def run_booth_lifecycle(self, old_spec: wc.ConnectionSpec, new_spec: wc.ConnectionSpec) -> None:
        self.run_connection(old_spec)
        self.run_connection(new_spec)

    def run(self) -> int:
        self.write_truth()
        self.t0_monotonic_ns = time.monotonic_ns()
        self.t0_wall_ns = time.time_ns()
        meta = {
            "run_id": self.args.run_id,
            "scenario_id": self.scenario_id,
            "seed": self.args.seed,
            "clients": self.args.clients,
            "t0_monotonic_ns": self.t0_monotonic_ns,
            "t0_wall_ns": self.t0_wall_ns,
            "switch_at_ms": wc.TIMELINE["switch_start_ms"],
            "switch_at_wall_ns": self.t0_wall_ns + wc.TIMELINE["switch_start_ms"] * 1_000_000,
        }
        (self.run_dir / "client_meta.json").write_text(
            json.dumps(meta, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
            encoding="utf-8",
        )

        booth_pairs: dict[int, dict[str, wc.ConnectionSpec]] = {}
        special_specs: list[wc.ConnectionSpec] = []
        for spec in self.scenario["connections"]:
            if spec.category in {"existing_long", "post_switch_new"}:
                booth_pairs.setdefault(spec.booth_id, {})[spec.category] = spec
            else:
                special_specs.append(spec)

        threads: list[threading.Thread] = []
        for booth_id in sorted(booth_pairs):
            pair = booth_pairs[booth_id]
            threads.append(
                threading.Thread(
                    target=self.run_booth_lifecycle,
                    args=(pair["existing_long"], pair["post_switch_new"]),
                    name=f"booth-{booth_id:04d}",
                    daemon=True,
                )
            )
        for spec in special_specs:
            threads.append(
                threading.Thread(
                    target=self.run_connection,
                    args=(spec,),
                    name=f"conn-{spec.conn_id}",
                    daemon=True,
                )
            )
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=self.args.join_timeout)

        summary = self.write_summary()
        if summary["failure_count"] or summary["validation_failure_count"] or (
            summary["client_connection_error_count"]
        ) or self.hard_error_count:
            return 1
        return 0


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, required=True)
    parser.add_argument("--run-dir", required=True)
    parser.add_argument("--run-id", default=None)
    parser.add_argument("--seed", type=int, default=wc.SEED_DEFAULT)
    parser.add_argument("--clients", type=int, default=400)
    parser.add_argument("--cert-manifest", required=True)
    parser.add_argument("--join-timeout", type=float, default=70.0)
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    if args.run_id is None:
        args.run_id = f"c{args.clients}-seed{args.seed}"
    client = WorkshopClient(args)
    return client.run()


if __name__ == "__main__":
    raise SystemExit(main())
