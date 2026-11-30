from __future__ import annotations

import copy
import json
import os
import socket
import threading
import time
import uuid
from collections import defaultdict
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any
from urllib.parse import parse_qs, urlsplit

from . import db, metrics
from .config import AppConfig
from .http_client import post_json
from .stress import (
    build_dye,
    evaluate_request,
    required_dye_fields,
)
from .util import atomic_write_json, lower_headers, pretty_json, utc_now


class ServiceStateManager:
    def __init__(self, config: AppConfig, service: str) -> None:
        self.config = config
        self.service = service
        self.lock = threading.RLock()
        self.states: dict[str, dict[str, Any]] = config.ledger.latest_states(service)

    def _new_state(self, batch_id: str) -> dict[str, Any]:
        return {
            "service": self.service,
            "batch_id": batch_id,
            "stress_counter": 0,
            "processed_request_count": 0,
            "processed_request_seqs": [],
            "last_processed_request_seq": None,
            "shadow_write_offsets": {},
            "alerts": [],
            "updated_at": utc_now(),
        }

    def state_for(self, batch_id: str) -> dict[str, Any]:
        with self.lock:
            state = self.states.get(batch_id)
            if state is None:
                state = self._new_state(batch_id)
                self.states[batch_id] = state
            return state

    def observe(
        self,
        *,
        batch_id: str,
        request_seq: int | None,
        is_stress: bool,
        alert: dict[str, Any] | None = None,
    ) -> None:
        with self.lock:
            state = self.state_for(batch_id)
            if is_stress and request_seq is not None:
                if request_seq not in state["processed_request_seqs"]:
                    state["stress_counter"] += 1
            if request_seq is not None:
                if request_seq not in state["processed_request_seqs"]:
                    state["processed_request_seqs"].append(request_seq)
                    state["processed_request_seqs"].sort()
                    limit = int(
                        self.config.app.get("recovery", {}).get(
                            "checkpoint_history_limit", 2000
                        )
                    )
                    if len(state["processed_request_seqs"]) > limit:
                        state["processed_request_seqs"] = state["processed_request_seqs"][-limit:]
                previous_last = state.get("last_processed_request_seq")
                state["last_processed_request_seq"] = (
                    request_seq
                    if previous_last is None
                    else max(int(previous_last), request_seq)
                )
                state["processed_request_count"] = max(
                    int(state.get("processed_request_count", 0)),
                    len(state["processed_request_seqs"]),
                )
            if alert:
                alert_key = alert.get("alert_key")
                existing = {item.get("alert_key") for item in state.get("alerts", [])}
                if alert_key not in existing:
                    state.setdefault("alerts", []).append(alert)
            state["updated_at"] = utc_now()

    def refresh_offsets(self) -> None:
        try:
            offsets = db.shadow_write_offsets(self.config)
        except Exception:
            return
        with self.lock:
            for state in self.states.values():
                state["shadow_write_offsets"] = offsets

    def checkpoint(self, batch_id: str) -> None:
        self.refresh_offsets()
        with self.lock:
            state = copy.deepcopy(self.state_for(batch_id))
        self.config.ledger.append("service_state", service=self.service, state=state)

    def checkpoint_all(self) -> None:
        with self.lock:
            batch_ids = list(self.states)
        for batch_id in batch_ids:
            self.checkpoint(batch_id)

    def summary(self) -> dict[str, Any]:
        with self.lock:
            return copy.deepcopy(self.states)


class ServiceRuntime:
    def __init__(self, config: AppConfig, service: str) -> None:
        self.config = config
        self.service = service
        self.state = ServiceStateManager(config, service)
        self.shutting_down = threading.Event()

    def _instance_id(self, headers: dict[str, str], payload: dict[str, Any]) -> str:
        supplied = headers.get("x-instance-id") or payload.get("instance_id")
        if supplied:
            return str(supplied)
        return uuid.uuid4().hex

    def _extract_downstream_envelope(
        self,
        payload: dict[str, Any],
        headers: dict[str, str],
    ) -> tuple[dict[str, Any], dict[str, Any]]:
        if isinstance(payload.get("trace"), dict) and isinstance(payload.get("request"), dict):
            trace = copy.deepcopy(payload["trace"])
            business = copy.deepcopy(payload["request"])
            return trace, business
        trace = {
            "instance_id": self._instance_id(headers, payload),
            "path": [self.service],
            "started_at_ns": time.time_ns(),
            "started_at": utc_now(),
            "faults": {},
        }
        return trace, copy.deepcopy(payload)

    def _received_dye(
        self,
        config: dict[str, Any],
        headers: dict[str, str],
        trace: dict[str, Any],
    ) -> dict[str, str]:
        stress_config = config["stress"]
        body_dye = trace.get("dye") if isinstance(trace.get("dye"), dict) else {}
        result: dict[str, str] = {}
        for field in (
            stress_config["header_id"],
            stress_config["header_batch"],
            stress_config["header_seq"],
            stress_config["header_expected"],
            stress_config["header_business_id"],
        ):
            header_value = headers.get(field.lower())
            body_value = body_dye.get(field)
            if header_value not in (None, ""):
                result[field] = str(header_value)
            elif body_value not in (None, ""):
                result[field] = str(body_value)
        return result

    def _apply_fault(
        self,
        trace: dict[str, Any],
        received_dye: dict[str, str],
        business: dict[str, Any],
    ) -> dict[str, str]:
        emitted = dict(received_dye)
        faults = trace.get("faults")
        if not isinstance(faults, dict):
            faults = {}
        drop_map = faults.get("drop_fields_at", {})
        fields: list[str] = []
        if isinstance(drop_map, dict):
            fields.extend(str(item) for item in drop_map.get(self.service, []))
        shorthand = faults.get("drop_stress_id_at")
        if shorthand == self.service:
            fields.append(self.config.app["stress"]["header_id"])
        for field in fields:
            emitted.pop(field, None)
            if field == self.config.app["stress"]["header_id"]:
                trace["stress_id"] = None
                trace["is_stress"] = False
                trace["id_valid"] = False
            elif field == self.config.app["stress"]["header_batch"]:
                trace["batch_id"] = None
            elif field == self.config.app["stress"]["header_seq"]:
                trace["request_seq"] = None
        trace["dye"] = emitted
        return emitted

    def _build_context(
        self,
        decision: Any,
        service: str,
        operation: str,
        instance_id: str | None = None,
    ) -> dict[str, Any]:
        return db.route_context(
            service,
            operation,
            is_stress=decision.is_stress,
            stress_id=decision.stress_id,
            id_valid=decision.id_valid,
            stress_expected=decision.expected,
            batch_id=decision.batch_id,
            request_seq=decision.request_seq,
            business_request_id=decision.business_request_id,
            instance_id=instance_id,
        )

    def _business_action(
        self,
        business: dict[str, Any],
        decision: Any,
        trace: dict[str, Any],
    ) -> tuple[dict[str, Any], list[str]]:
        if self.service == "ingress":
            return {"service": self.service, "operation": "admit"}, []
        if self.service == "metrics":
            return {"service": self.service, "operation": "observe"}, []

        errors: list[str] = []
        result: dict[str, Any] = {"service": self.service}
        if self.service == "timetable":
            read_context = self._build_context(
                decision, self.service, "read", trace.get("instance_id")
            )
            try:
                result["read"] = db.read_timetable(self.config, read_context, business)
            except Exception as exc:
                errors.append(f"timetable read failed: {exc}")
            write_context = self._build_context(
                decision, self.service, "write", trace.get("instance_id")
            )
            row = {
                "business_request_id": decision.business_request_id,
                "request_seq": decision.request_seq,
                "station_code": business.get("station_code"),
                "train_no": business.get("train_no"),
                "service_date": business.get("service_date"),
                "payload": business,
            }
            try:
                result["write"] = db.write_record(
                    self.config, self.service, write_context, row
                )
            except Exception as exc:
                errors.append(f"timetable write failed: {exc}")
            return result, errors

        if self.service == "maintenance":
            plan = business.get("maintenance") if isinstance(business.get("maintenance"), dict) else {}
            row = {
                "business_request_id": decision.business_request_id,
                "request_seq": decision.request_seq,
                "plan_id": plan.get("plan_id"),
                "station_code": business.get("station_code"),
                "work_order": plan.get("work_order"),
                "maintenance_window": plan.get("maintenance_window"),
                "payload": business,
            }
            try:
                result["write"] = db.write_record(
                    self.config,
                    self.service,
                    self._build_context(
                        decision, self.service, "write", trace.get("instance_id")
                    ),
                    row,
                )
            except Exception as exc:
                errors.append(f"maintenance write failed: {exc}")
            return result, errors

        if self.service == "dispatch_writer":
            dispatch = business.get("dispatch") if isinstance(business.get("dispatch"), dict) else {}
            row = {
                "business_request_id": decision.business_request_id,
                "request_seq": decision.request_seq,
                "record_id": dispatch.get("record_id"),
                "station_code": business.get("station_code"),
                "event_code": dispatch.get("event_code"),
                "detail": dispatch.get("detail"),
                "payload": business,
            }
            try:
                result["write"] = db.write_record(
                    self.config,
                    self.service,
                    self._build_context(
                        decision, self.service, "write", trace.get("instance_id")
                    ),
                    row,
                )
            except Exception as exc:
                errors.append(f"dispatch write failed: {exc}")
            return result, errors

        errors.append(f"unknown service handler: {self.service}")
        return result, errors

    def _alert_payload(
        self,
        *,
        trace: dict[str, Any],
        upstream: str | None,
        missing_fields: list[str],
        invalid_reason: str | None,
        received_dye: dict[str, str],
    ) -> dict[str, Any]:
        alert_key = (
            f"{trace.get('batch_id')}:{trace.get('request_seq')}:"
            f"{self.service}:{','.join(missing_fields)}:{invalid_reason or ''}"
        )
        return {
            "alert_key": alert_key,
            "batch_id": trace.get("batch_id"),
            "instance_id": trace.get("instance_id"),
            "service": self.service,
            "request_seq": trace.get("request_seq"),
            "business_request_id": trace.get("business_request_id"),
            "occurred_at": utc_now(),
            "missing_fields": missing_fields,
            "invalid_reason": invalid_reason,
            "upstream_service": upstream,
            "path": list(trace.get("path", [])),
            "received_dye": received_dye,
            "evidence": {
                "expected_stress_marker": bool(trace.get("stress_expected")),
                "stress_id_present": bool(received_dye.get(self.config.app["stress"]["header_id"])),
                "missing_field_values": {
                    field: received_dye.get(field) for field in missing_fields
                },
            },
        }

    def _node_observation(
        self,
        *,
        trace: dict[str, Any],
        decision: Any,
        upstream: str | None,
        received_dye: dict[str, str],
        emitted_dye: dict[str, str],
        forwarded_to: str | None,
        duration_ms: float,
        errors: list[str],
        result: dict[str, Any],
    ) -> dict[str, Any]:
        required = required_dye_fields(self.config.app)
        missing_received = [field for field in required if not received_dye.get(field)]
        missing_emitted = [field for field in required if not emitted_dye.get(field)]
        return {
            "batch_id": trace.get("batch_id"),
            "instance_id": trace.get("instance_id"),
            "request_seq": trace.get("request_seq"),
            "business_request_id": trace.get("business_request_id"),
            "stress_id": trace.get("stress_id"),
            "service": self.service,
            "upstream": upstream,
            "path": list(trace.get("path", [])),
            "received": {
                "stress_id": received_dye.get(self.config.app["stress"]["header_id"]),
                "batch_id": received_dye.get(self.config.app["stress"]["header_batch"]),
                "request_seq": received_dye.get(self.config.app["stress"]["header_seq"]),
                "stress_expected": bool(trace.get("stress_expected")),
                "id_valid": bool(decision.id_valid),
                "is_stress": bool(decision.is_stress),
                "dye": received_dye,
            },
            "emitted": {
                "stress_id": emitted_dye.get(self.config.app["stress"]["header_id"]),
                "batch_id": emitted_dye.get(self.config.app["stress"]["header_batch"]),
                "request_seq": emitted_dye.get(self.config.app["stress"]["header_seq"]),
                "id_valid": bool(decision.id_valid)
                and bool(emitted_dye.get(self.config.app["stress"]["header_id"])),
                "dye": emitted_dye,
            },
            "missing_fields_received": missing_received,
            "missing_fields_emitted": missing_emitted,
            "forwarded_to": forwarded_to,
            "terminal": forwarded_to is None,
            "ok": not errors,
            "errors": errors,
            "duration_ms": round(duration_ms, 3),
            "result": result,
        }

    def _execute_node(
        self,
        *,
        trace: dict[str, Any],
        business: dict[str, Any],
        headers: dict[str, str],
        upstream: str | None,
    ) -> dict[str, Any]:
        started = time.perf_counter()
        decision = evaluate_request(self.config.app, headers, {"request": business, "trace": trace})
        received_dye = self._received_dye(self.config.app, headers, trace)
        if self.service == self.config.entry_service:
            if not received_dye.get(self.config.app["stress"]["header_id"]):
                if decision.stress_id:
                    received_dye[self.config.app["stress"]["header_id"]] = decision.stress_id
            if decision.batch_id and not received_dye.get(
                self.config.app["stress"]["header_batch"]
            ):
                received_dye[self.config.app["stress"]["header_batch"]] = decision.batch_id
            if decision.request_seq and not received_dye.get(
                self.config.app["stress"]["header_seq"]
            ):
                received_dye[self.config.app["stress"]["header_seq"]] = str(
                    decision.request_seq
                )
            if decision.business_request_id and not received_dye.get(
                self.config.app["stress"]["header_business_id"]
            ):
                received_dye[self.config.app["stress"]["header_business_id"]] = (
                    decision.business_request_id
                )

        trace.update(
            {
                "batch_id": decision.batch_id,
                "request_seq": decision.request_seq,
                "business_request_id": decision.business_request_id,
                "stress_id": decision.stress_id,
                "is_stress": decision.is_stress,
                "stress_expected": decision.expected,
                "id_valid": decision.id_valid,
            }
        )
        path = list(trace.get("path", []))
        if not path or path[-1] != self.service:
            path.append(self.service)
        trace["path"] = path

        missing_fields = [
            field
            for field in required_dye_fields(self.config.app)
            if not received_dye.get(field)
        ]
        alert: dict[str, Any] | None = None
        if (
            self.service != self.config.entry_service
            and decision.expected
            and (missing_fields or not decision.id_valid)
        ):
            alert = self._alert_payload(
                trace=trace,
                upstream=upstream,
                missing_fields=missing_fields
                or [self.config.app["stress"]["header_id"]],
                invalid_reason=decision.invalid_reason,
                received_dye=received_dye,
            )
            self.config.ledger.append("alert", **alert)

        result, errors = self._business_action(business, decision, trace)
        emitted_dye = self._apply_fault(trace, received_dye, business)
        trace["dye"] = emitted_dye
        downstream = self.config.downstream(self.service)
        forwarded_to = downstream[0] if downstream else None
        node_event = self._node_observation(
            trace=trace,
            decision=decision,
            upstream=upstream,
            received_dye=received_dye,
            emitted_dye=emitted_dye,
            forwarded_to=forwarded_to,
            duration_ms=(time.perf_counter() - started) * 1000,
            errors=errors,
            result=result,
        )
        self.config.ledger.append("node_trace", **node_event)
        trace.setdefault("node_results", []).append(
            {
                "service": self.service,
                "ok": not errors,
                "errors": list(errors),
                "duration_ms": node_event["duration_ms"],
            }
        )
        self.state.observe(
            batch_id=str(trace.get("batch_id") or "UNSPECIFIED"),
            request_seq=trace.get("request_seq"),
            is_stress=bool(decision.is_stress),
            alert=alert,
        )

        downstream_response: dict[str, Any] = {}
        ok = not errors
        if forwarded_to and not self.shutting_down.is_set():
            timeout = float(
                self.config.services[self.service].get(
                    "timeout_seconds", self.config.app.get("request_timeout_seconds", 5.0)
                )
            )
            forward_headers = dict(emitted_dye)
            forward_headers["X-Upstream-Service"] = self.service
            forward_headers["X-Instance-Id"] = str(trace.get("instance_id"))
            envelope = {
                "protocol_version": 1,
                "request": business,
                "trace": trace,
            }
            try:
                status, downstream_response = post_json(
                    self.config.service_url(forwarded_to) + "/invoke",
                    envelope,
                    headers=forward_headers,
                    timeout=timeout,
                )
                if status >= 400:
                    errors.append(f"downstream {forwarded_to} returned HTTP {status}")
                    ok = False
            except Exception as exc:
                errors.append(f"downstream {forwarded_to} call failed: {exc}")
                ok = False
        if self.service == "metrics":
            all_errors = list(errors)
            for node_result in trace.get("node_results", []):
                if not node_result.get("ok"):
                    for error in node_result.get("errors", []):
                        if error not in all_errors:
                            all_errors.append(str(error))
            sample = metrics.record_metric_sample(
                self.config,
                batch_id=str(trace.get("batch_id") or "UNSPECIFIED"),
                instance_id=str(trace.get("instance_id") or ""),
                trace=trace,
                ok=ok and not all_errors,
                errors=all_errors,
                received_at_ns=int(trace.get("started_at_ns") or time.time_ns()),
            )
            downstream_response = {"metric_sample": sample}
        self.state.checkpoint(str(trace.get("batch_id") or "UNSPECIFIED"))

        return {
            "ok": ok and bool(downstream_response.get("ok", True)),
            "service": self.service,
            "instance_id": trace.get("instance_id"),
            "trace": trace,
            "node": node_event,
            "downstream": downstream_response,
            "errors": errors,
        }

    def invoke_entry(
        self,
        payload: dict[str, Any],
        headers: dict[str, str] | Any,
        *,
        instance_id: str | None = None,
    ) -> dict[str, Any]:
        headers = lower_headers(headers)
        if instance_id:
            headers["x-instance-id"] = instance_id
        instance = self._instance_id(headers, payload)
        headers["x-instance-id"] = instance
        business = copy.deepcopy(payload)
        faults = {}
        if isinstance(business.get("_faults"), dict):
            faults = business.pop("_faults")
        elif isinstance(business.get("faults"), dict):
            faults = business.pop("faults")
        decision = evaluate_request(self.config.app, headers, business)
        started_at_ns = time.time_ns()
        dye = build_dye(
            self.config.app,
            decision.stress_id,
            decision.batch_id,
            decision.request_seq,
            decision.expected,
            decision.business_request_id,
        )
        if decision.provided_stress_id and not decision.is_stress:
            dye[self.config.app["stress"]["header_id"]] = decision.provided_stress_id
        trace = {
            "protocol_version": 1,
            "instance_id": instance,
            "batch_id": decision.batch_id,
            "request_seq": decision.request_seq,
            "business_request_id": decision.business_request_id,
            "stress_id": decision.stress_id,
            "provided_stress_id": decision.provided_stress_id,
            "is_stress": decision.is_stress,
            "stress_expected": decision.expected,
            "id_valid": decision.id_valid,
            "admission_pending_reason": decision.pending_reason,
            "dye": dye,
            "path": [],
            "faults": faults,
            "started_at_ns": started_at_ns,
            "started_at": utc_now(),
        }
        self.config.ledger.append(
            "request_received",
            batch_id=decision.batch_id or "UNSPECIFIED",
            instance_id=instance,
            request_seq=decision.request_seq,
            business_request_id=decision.business_request_id,
            stress_id=decision.stress_id,
            provided_stress_id=decision.provided_stress_id,
            is_stress=decision.is_stress,
            stress_expected=decision.expected,
            id_valid=decision.id_valid,
            received_dye=dye,
            pending_review=decision.pending_review,
            pending_reason=decision.pending_reason,
            started_at_ns=started_at_ns,
        )
        if decision.pending_review:
            self.config.ledger.append(
                "pending_review",
                batch_id=decision.batch_id or "UNSPECIFIED",
                instance_id=instance,
                request_seq=decision.request_seq,
                business_request_id=decision.business_request_id,
                reason=decision.pending_reason,
                received_dye=decision.received_dye,
                disposition="treated_as_production",
                recorded_at=utc_now(),
            )

        if self.service == self.config.entry_service:
            response = self._execute_node(
                trace=trace,
                business=business,
                headers=headers,
                upstream=None,
            )
        else:
            response = self.invoke_node(payload, headers)
        self.config.ledger.append(
            "request_completed",
            batch_id=decision.batch_id or "UNSPECIFIED",
            instance_id=instance,
            request_seq=decision.request_seq,
            business_request_id=decision.business_request_id,
            ok=bool(response.get("ok")),
            error_count=len(response.get("errors", [])),
            completed_at=utc_now(),
        )
        return response

    def invoke_node(
        self,
        payload: dict[str, Any],
        headers: dict[str, str] | Any,
    ) -> dict[str, Any]:
        headers = lower_headers(headers)
        trace, business = self._extract_downstream_envelope(payload, headers)
        instance = self._instance_id(headers, trace)
        trace["instance_id"] = instance
        upstream = headers.get("x-upstream-service")
        if upstream is None:
            path = trace.get("path")
            if isinstance(path, list) and len(path) >= 2:
                upstream = str(path[-2])
        return self._execute_node(
            trace=trace,
            business=business,
            headers=headers,
            upstream=upstream,
        )

    def summarize(self, batch_id: str) -> dict[str, Any]:
        report = metrics.summarize(self.config, batch_id)
        safe_batch = "".join(
            character if character.isalnum() or character in "._-" else "_"
            for character in batch_id
        )
        path = self.config.reports_dir / f"metrics_{safe_batch}.json"
        atomic_write_json(path, report)
        self.config.ledger.append(
            "metrics_report",
            batch_id=batch_id,
            report_path=str(path),
            stress_request_count=report["stress_metrics"]["request_count"],
            excluded_count=report["excluded"]["count"],
            alert_count=report["alert_count"],
            trace_complete_ratio=report["confidence"]["trace_complete_ratio"],
        )
        return report

    def health(self) -> dict[str, Any]:
        return {
            "ok": not self.shutting_down.is_set(),
            "service": self.service,
            "host": self.config.host,
            "port": int(self.config.services[self.service]["port"]),
            "pid": os.getpid(),
            "restored_states": self.state.summary(),
            "downstream": self.config.downstream(self.service),
        }


class ServiceHTTPServer(ThreadingHTTPServer):
    daemon_threads = False
    block_on_close = True
    allow_reuse_address = True
    request_queue_size = 128


def make_handler(runtime: ServiceRuntime) -> type[BaseHTTPRequestHandler]:
    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, format: str, *args: Any) -> None:
            return

        def _send(self, status: int, value: dict[str, Any]) -> None:
            data = pretty_json(value).encode("utf-8") + b"\n"
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Connection", "close")
            self.end_headers()
            self.wfile.write(data)

        def _read_json(self) -> dict[str, Any]:
            length = int(self.headers.get("Content-Length", "0"))
            if length <= 0:
                return {}
            raw = self.rfile.read(length)
            value = json.loads(raw.decode("utf-8"))
            if not isinstance(value, dict):
                raise ValueError("JSON 请求体必须是对象")
            return value

        def do_GET(self) -> None:
            parsed = urlsplit(self.path)
            if parsed.path == "/health":
                self._send(200, runtime.health())
                return
            if parsed.path == "/chain" and runtime.service == "metrics":
                query = parse_qs(parsed.query)
                batch_id = (query.get("batch_id") or [""])[0]
                if not batch_id:
                    self._send(400, {"error": "batch_id is required"})
                    return
                seq_values = query.get("request_seq")
                request_seq = int(seq_values[0]) if seq_values else None
                self._send(200, metrics.chain_evidence(runtime.config, batch_id, request_seq))
                return
            self._send(404, {"error": "not found", "path": parsed.path})

        def do_POST(self) -> None:
            parsed = urlsplit(self.path)
            try:
                payload = self._read_json()
                headers = lower_headers(dict(self.headers.items()))
                if parsed.path == "/ingest":
                    if runtime.service != runtime.config.entry_service:
                        self._send(404, {"error": "ingest endpoint only exists on entry service"})
                        return
                    instance_id = headers.get("x-instance-id")
                    response = runtime.invoke_entry(
                        payload, headers, instance_id=instance_id
                    )
                    self._send(200, response)
                    return
                if parsed.path == "/invoke":
                    response = runtime.invoke_node(payload, headers)
                    self._send(200, response)
                    return
                if parsed.path == "/summarize":
                    if runtime.service != "metrics":
                        self._send(404, {"error": "summarize endpoint only exists on metrics service"})
                        return
                    batch_id = str(payload.get("batch_id") or "")
                    if not batch_id:
                        self._send(400, {"error": "batch_id is required"})
                        return
                    self._send(200, runtime.summarize(batch_id))
                    return
                self._send(404, {"error": "not found", "path": parsed.path})
            except (ValueError, json.JSONDecodeError) as exc:
                self._send(400, {"error": str(exc)})
            except socket.timeout:
                self._send(504, {"error": "request timeout"})
            except Exception as exc:
                self._send(500, {"error": f"{type(exc).__name__}: {exc}"})

    return Handler
