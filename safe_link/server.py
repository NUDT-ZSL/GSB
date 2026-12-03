"""Loopback JSON-line diagnostic service."""

import json
import socket

from .store import audit_query


ERROR_REQUEST = "E_DIAG_REQUEST"
ERROR_PORT_IN_USE = "E_PORT_IN_USE"
ERROR_HOST_INVALID = "E_HOST_INVALID"
ERROR_DB_UNAVAILABLE = "E_DB_UNAVAILABLE"


def _json_line(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _error_response(code, message, request_count):
    return {
        "status": "ERROR",
        "code": code,
        "message": message,
        "request_count": request_count,
    }


def _startup_error(code, message):
    payload = {
        "status": "ERROR",
        "code": code,
        "message": message,
    }
    print(_json_line(payload), flush=True)


def _rollback_summary(record):
    trajectory = record["rollback_trajectory"]
    recovered_step = None
    adjusted = False
    for step in trajectory:
        if step.get("conflict_adjusted"):
            adjusted = True
        if (
            recovered_step is None
            and step.get("expected_state", {}).get("remaining_anomaly_checks") == []
        ):
            recovered_step = step.get("step_id")
    return {
        "step_count": len(trajectory),
        "sequence": [item["step_id"] for item in trajectory],
        "conflict_adjusted": adjusted,
        "first_recovered_step": recovered_step,
        "history_source": trajectory[0].get("history_source") if trajectory else None,
        "steps": [
            {
                "seq": item["seq"],
                "step_id": item["step_id"],
                "action": item["action"],
                "target": item["target"],
                "remaining_anomaly_checks": item.get("expected_state", {}).get(
                    "remaining_anomaly_checks", []
                ),
                "detection_conclusions": item.get("expected_state", {}).get(
                    "detection_conclusions", {}
                ),
            }
            for item in trajectory
        ],
    }


def _successful_rows(result):
    rows = []
    for record in result["records"]:
        rows.append(
            {
                "plan_id": record["plan"]["plan_id"],
                "check_id": record["check"]["check_id"],
                "device_id": record["check"]["device_id"],
                "detection_node": record["check"]["detection_node"],
                "risk_level": record["risk"]["risk_level"],
                "risk_score": record["risk"]["risk_score"],
                "impact_score": record["risk"]["impact_score"],
                "severity_score": record["risk"]["severity_score"],
                "risk_rationale": record["risk"]["rationale"],
                "propagation_path": record["risk"]["propagation_path"],
                "rollback_summary": _rollback_summary(record),
                "diff_summary": {
                    "difference_count": len(record["differences"]),
                    "tolerable_count": sum(
                        1 for item in record["differences"] if item["tolerable"]
                    ),
                    "intolerable_count": sum(
                        1 for item in record["differences"] if not item["tolerable"]
                    ),
                    "items": record["differences"],
                },
            }
        )
    return rows


def _handle_line(line, db_path, request_count):
    try:
        text = line.decode("utf-8")
    except UnicodeDecodeError:
        return _error_response(ERROR_REQUEST, "request is not valid UTF-8", request_count), None
    if not text.strip():
        return _error_response(ERROR_REQUEST, "empty JSON line request", request_count), None
    try:
        request = json.loads(text)
    except (json.JSONDecodeError, ValueError):
        return _error_response(ERROR_REQUEST, "malformed JSON request", request_count), None
    if not isinstance(request, dict):
        return _error_response(ERROR_REQUEST, "request must be a JSON object", request_count), None

    check_id = request.get("check_id", request.get("checkId"))
    plan_id = request.get("plan_id", request.get("planId"))
    if not isinstance(check_id, str) or not check_id.strip():
        return _error_response(ERROR_REQUEST, "missing required field: check_id", request_count), None
    check_id = check_id.strip()
    if plan_id is not None and (not isinstance(plan_id, str) or not plan_id.strip()):
        return _error_response(ERROR_REQUEST, "plan_id must be a non-empty string when supplied", request_count), None
    if plan_id is not None:
        plan_id = plan_id.strip()

    result = audit_query(db_path, plan_id=plan_id, check_id=check_id)
    if not result.get("ok"):
        return _error_response(ERROR_REQUEST, result.get("error", {}).get("message", "database query failed"), request_count), None
    if result["record_count"] == 0:
        return _error_response(ERROR_REQUEST, "unknown check_id or plan_id", request_count), None

    rows = _successful_rows(result)
    response = {
        "status": "OK",
        "code": "OK",
        "command": "SELECT",
        "columns": [
            "plan_id",
            "check_id",
            "device_id",
            "detection_node",
            "risk_level",
            "risk_score",
            "impact_score",
            "severity_score",
            "risk_rationale",
            "propagation_path",
            "rollback_summary",
            "diff_summary",
        ],
        "rows": rows,
        "row_count": len(rows),
        "request_count": request_count,
    }
    return response, check_id


def serve(db_path, port=8765, host="127.0.0.1"):
    if host != "127.0.0.1":
        _startup_error(ERROR_HOST_INVALID, "diagnostic service must bind to 127.0.0.1")
        raise SystemExit(2)
    if port < 0 or port > 65535:
        _startup_error("E_PORT_INVALID", "port must be in [0, 65535]")
        raise SystemExit(2)
    preflight = audit_query(db_path)
    if not preflight.get("ok"):
        _startup_error(
            ERROR_DB_UNAVAILABLE,
            "audit database is unavailable or has not been initialized",
        )
        raise SystemExit(2)

    server = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        server.bind((host, port))
    except OSError:
        server.close()
        _startup_error(ERROR_PORT_IN_USE, "loopback port is already in use")
        raise SystemExit(2)
    server.listen(16)
    actual_port = server.getsockname()[1]
    print(
        _json_line(
            {
                "status": "OK",
                "event": "listening",
                "host": host,
                "port": actual_port,
                "request_count": 0,
            }
        ),
        flush=True,
    )
    request_count = 0
    try:
        while True:
            connection, _address = server.accept()
            stream = connection.makefile("rb")
            try:
                while True:
                    line = stream.readline()
                    if not line:
                        break
                    request_count += 1
                    response, check_id = _handle_line(
                        line, db_path, request_count
                    )
                    log = {
                        "event": "request",
                        "request_count": request_count,
                        "status": response["status"],
                        "code": response["code"],
                        "check_id": check_id,
                    }
                    print(_json_line(log), flush=True)
                    try:
                        connection.sendall((_json_line(response) + "\n").encode("utf-8"))
                    except OSError:
                        break
            finally:
                stream.close()
                connection.close()
    except KeyboardInterrupt:
        print(
            _json_line(
                {
                    "status": "OK",
                    "event": "shutdown",
                    "request_count": request_count,
                }
            ),
            flush=True,
        )
    finally:
        server.close()

