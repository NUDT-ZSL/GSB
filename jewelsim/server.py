"""Standard-library HTTP API for instruction submission and diagnostics."""

import json
import sys
import traceback
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

from .domain import apply_instruction_operations, dependency_closure, diff_payloads
from .errors import JewelError, bad_request, not_found
from .simulator import compare_incremental_and_full, simulate
from .store import Store

MAX_BODY_BYTES = 8 * 1024 * 1024


def _ensure_full_run(store, snapshot_id):
    latest = store.get_latest_run(snapshot_id, mode="full")
    if latest:
        return latest
    snapshot = store.get_snapshot(snapshot_id)
    result = simulate(snapshot["payload"], snapshot_id=snapshot_id)
    saved = store.save_run(snapshot_id, result, mode="full")
    latest = store.get_run(saved["run_id"])
    return latest


def _public_snapshot(snapshot):
    return {
        "snapshot_id": snapshot["snapshot_id"],
        "parent_id": snapshot["parent_id"],
        "label": snapshot["label"],
        "seed": snapshot["seed"],
        "payload_hash": snapshot["payload_hash"],
        "created_at": snapshot["created_at"],
    }


class JewelryApplication:
    def __init__(self, db_path):
        self.db_path = db_path
        self.store = Store(db_path)

    def dispatch(self, method, raw_path, body):
        parsed = urlparse(raw_path)
        path = parsed.path
        query = {key: values[-1] for key, values in parse_qs(parsed.query).items()}

        if method == "GET" and path == "/health":
            return 200, {
                "ok": True,
                "service": "jewelry-setting-reputation-simulator",
                "db": self.db_path,
                "snapshots": len(self.store.list_snapshots()),
            }
        if method == "GET" and path == "/":
            return 200, {
                "ok": True,
                "name": "jewelry simulation kernel",
                "endpoints": [
                    "GET /health",
                    "GET /api/snapshots",
                    "GET /api/runs",
                    "POST /api/instructions",
                    "POST /api/recompute",
                    "GET /api/diagnostics",
                    "GET /api/result",
                ],
            }
        if method == "GET" and path == "/api/snapshots":
            return 200, {"ok": True, "snapshots": self.store.list_snapshots()}
        if method == "GET" and path == "/api/runs":
            try:
                limit = int(query.get("limit", 50))
                if limit <= 0 or limit > 1000:
                    raise ValueError
            except ValueError:
                raise bad_request(
                    "E_INVALID_QUERY",
                    "limit must be an integer in [1,1000]",
                    {"limit": query.get("limit")},
                )
            return 200, {
                "ok": True,
                "runs": self.store.list_runs(query.get("snapshot_id"), limit),
            }
        if method == "POST" and path == "/api/instructions":
            return 200, self.submit_instructions(body)
        if method == "POST" and path == "/api/recompute":
            return 200, self.recompute(body)
        if method == "GET" and path == "/api/diagnostics":
            return 200, self.diagnostics(query)
        if method == "GET" and path == "/api/result":
            snapshot_id = query.get("snapshot_id", "base")
            latest = _ensure_full_run(self.store, snapshot_id)
            return 200, {
                "ok": True,
                "run_id": latest["run_id"],
                "snapshot_id": snapshot_id,
                "result": latest["result"],
            }
        raise not_found("E_NOT_FOUND", "unknown endpoint", {"path": path, "method": method})

    def submit_instructions(self, body):
        if not isinstance(body, dict):
            raise bad_request("E_INVALID_BODY", "JSON body must be an object")
        snapshot_id = body.get("snapshot_id", "base")
        parent = self.store.get_snapshot(snapshot_id)
        operations = body.get("operations")
        payload = apply_instruction_operations(parent["payload"], operations)
        label = body.get("label") or f"instructions from {snapshot_id}"
        child = self.store.create_snapshot(payload, snapshot_id, label=label)
        diff = diff_payloads(parent["payload"], payload)
        closure = dependency_closure(parent["payload"], payload, diff)
        return {
            "ok": True,
            "snapshot": _public_snapshot(child),
            "parent_snapshot_id": snapshot_id,
            "payload_hash": child["payload_hash"],
            "diff": diff,
            "dependency_closure": closure,
        }

    def recompute(self, body):
        if not isinstance(body, dict):
            raise bad_request("E_INVALID_BODY", "JSON body must be an object")
        snapshot_id = body.get("snapshot_id", "base")
        mode = body.get("mode", "compare")
        if mode not in ("full", "compare", "incremental"):
            raise bad_request("E_INVALID_RECOMPUTE_MODE", "mode must be full or compare/incremental", {"mode": mode})
        snapshot = self.store.get_snapshot(snapshot_id)
        if mode == "full" or not snapshot["parent_id"]:
            result = simulate(snapshot["payload"], snapshot_id=snapshot_id)
            saved = self.store.save_run(snapshot_id, result, mode="full")
            response = {
                "ok": result["status"] == "ok",
                "snapshot_id": snapshot_id,
                "mode": "full",
                "status": result["status"],
                "summary": result["summary"],
                "run_id": saved["run_id"],
                "errors": result["errors"],
            }
            if result["status"] != "ok":
                response["error"] = result["errors"][0]
            return response

        parent = self.store.get_snapshot(snapshot["parent_id"])
        parent_run = _ensure_full_run(self.store, parent["snapshot_id"])
        comparison = compare_incremental_and_full(
            snapshot["payload"],
            parent["payload"],
            parent_run["result"],
            snapshot_id=snapshot_id,
        )
        full = comparison["full"]
        incremental = comparison["incremental"]
        full_saved = self.store.save_run(snapshot_id, full, mode="full")
        incremental_saved = self.store.save_run(snapshot_id, incremental, mode="incremental")
        consistency = comparison["consistency"]
        comparison_record = {
            "snapshot_id": snapshot_id,
            "status": "ok" if consistency["identical"] and full["status"] == "ok" else "error",
            "consistency": consistency,
            "dependency_closure": comparison["dependency_closure"],
            "diff": comparison["diff"],
            "incremental_recompute": comparison["incremental_recompute"],
            "full_recompute": comparison["full_recompute"],
            "full_run_id": full_saved["run_id"],
            "incremental_run_id": incremental_saved["run_id"],
        }
        comparison_saved = self.store.save_run(snapshot_id, comparison_record, mode="comparison")
        response = {
            "ok": consistency["identical"] and full["status"] == "ok",
            "snapshot_id": snapshot_id,
            "mode": "compare",
            "status": full["status"],
            "summary": full["summary"],
            "consistency": consistency,
            "dependency_closure": comparison["dependency_closure"],
            "incremental_recompute": comparison["incremental_recompute"],
            "full_recompute": comparison["full_recompute"],
            "run_ids": {
                "full": full_saved["run_id"],
                "incremental": incremental_saved["run_id"],
                "comparison": comparison_saved["run_id"],
            },
        }
        if not consistency["identical"]:
            response["error"] = {
                "code": "E_INCREMENTAL_MISMATCH",
                "message": "incremental and full replay differ",
                "details": consistency["first_difference"],
            }
        elif full["status"] != "ok":
            response["error"] = full["errors"][0]
        return response

    def diagnostics(self, query):
        snapshot_id = query.get("snapshot_id", "base")
        snapshot = self.store.get_snapshot(snapshot_id)
        payload = snapshot["payload"]
        circle_filter = query.get("circle_id")
        order_filter = query.get("order_id")
        circle_ids = {circle["circle_id"] for circle in payload["circles"]}
        order_ids = {order["order_id"] for order in payload["orders"]}
        if circle_filter and circle_filter not in circle_ids:
            raise bad_request("E_UNKNOWN_CIRCLE", "unknown circle_id", {"circle_id": circle_filter})
        if order_filter and order_filter not in order_ids:
            raise not_found("E_UNKNOWN_ORDER", "unknown order_id", {"order_id": order_filter})

        latest = _ensure_full_run(self.store, snapshot_id)
        result = latest["result"]
        orders = []
        for item in result["orders"]:
            if order_filter and item["order_id"] != order_filter:
                continue
            propagation = item["delivery"]["reputation_propagation"]
            paths = propagation["path_contributions"]
            rounds = propagation["rounds"]
            interpretations = item["interpretations"]
            if circle_filter:
                paths = [path for path in paths if circle_filter in path.get("path", [])]
                rounds = [
                    {
                        "round": round_item["round"],
                        "delta": round_item["delta"].get(circle_filter, 0.0),
                        "reputation": round_item["reputation"].get(circle_filter),
                        "trust": round_item["trust"].get(circle_filter),
                        "residual": round_item["next_residual"],
                        "applied_residual": round_item["applied_residual"],
                    }
                    for round_item in rounds
                ]
                interpretations = [
                    interpretation
                    for interpretation in interpretations
                    if interpretation["circle_id"] == circle_filter
                ]
            orders.append(
                {
                    "order_id": item["order_id"],
                    "work_id": item.get("work_id"),
                    "sequence": item["sequence"],
                    "customer_circle_id": item["customer_circle_id"],
                    "setting": item["setting"],
                    "valuation": item["valuation"],
                    "valuation_pre_repair": item["valuation_pre_repair"],
                    "repair_effect": item["repair_effect"],
                    "interpretations": interpretations,
                    "target_interpretation": item["target_interpretation"],
                    "negotiation": item["negotiation"],
                    "delivery": {
                        "impulse": item["delivery"]["impulse"],
                        "rounds": rounds,
                        "path_contributions": paths,
                        "final_reputation": propagation["final_reputation"],
                        "final_trust": propagation["final_trust"],
                        "converged": propagation["converged"],
                        "error": propagation.get("error"),
                    },
                }
            )

        circles = []
        for circle_id, state in result["final_circle_state"].items():
            if circle_filter and circle_id != circle_filter:
                continue
            circles.append(state)
        return {
            "ok": True,
            "snapshot_id": snapshot_id,
            "run_id": latest["run_id"],
            "filters": {"circle_id": circle_filter, "order_id": order_filter},
            "summary": result["summary"],
            "config": result["config"],
            "status": result["status"],
            "errors": result["errors"],
            "orders": orders,
            "circles": circles,
        }


class JewelryRequestHandler(BaseHTTPRequestHandler):
    application = None
    server_version = "JewelrySim/1.0"

    def log_message(self, fmt, *args):
        sys.stderr.write(
            "%s - - [%s] %s\n"
            % (self.client_address[0], self.log_date_time_string(), fmt % args)
        )

    def _read_json(self):
        length = self.headers.get("Content-Length")
        if length is None:
            return {}
        try:
            length = int(length)
        except ValueError:
            raise bad_request("E_INVALID_CONTENT_LENGTH", "Content-Length must be an integer")
        if length < 0:
            raise bad_request("E_INVALID_CONTENT_LENGTH", "Content-Length must be non-negative")
        if length > MAX_BODY_BYTES:
            raise JewelError(
                "E_PAYLOAD_TOO_LARGE",
                "request body exceeds limit",
                status=413,
                details={"limit": MAX_BODY_BYTES},
            )
        raw = self.rfile.read(length) if length else b""
        if not raw:
            return {}
        try:
            return json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise bad_request("E_BAD_JSON", "request body is not valid UTF-8 JSON", {"error": str(exc)})

    def _send(self, status, payload):
        body = json.dumps(payload, ensure_ascii=False, sort_keys=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Content-Type")
        self.end_headers()
        self.wfile.write(body)

    def _handle(self, method):
        try:
            body = self._read_json() if method in ("POST", "PUT", "PATCH") else {}
            status, payload = self.application.dispatch(method, self.path, body)
        except JewelError as exc:
            status, payload = exc.status, exc.to_dict()
        except Exception as exc:  # The API must report stable JSON rather than drop the socket.
            traceback.print_exc(file=sys.stderr)
            status, payload = 500, {
                "ok": False,
                "error": {
                    "code": "E_INTERNAL",
                    "message": "internal server error",
                    "details": {"type": type(exc).__name__},
                },
            }
        try:
            self._send(status, payload)
        except BrokenPipeError:
            pass

    def do_GET(self):
        self._handle("GET")

    def do_POST(self):
        self._handle("POST")

    def do_PUT(self):
        self._handle("PUT")

    def do_PATCH(self):
        self._handle("PATCH")

    def do_DELETE(self):
        self._handle("DELETE")

    def do_OPTIONS(self):
        self.send_response(204)
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Content-Type")
        self.send_header("Content-Length", "0")
        self.end_headers()


def run_server(db_path, host="127.0.0.1", port=8765):
    application = JewelryApplication(db_path)
    handler = type(
        "BoundJewelryRequestHandler",
        (JewelryRequestHandler,),
        {"application": application},
    )
    httpd = ThreadingHTTPServer((host, int(port)), handler)
    return httpd
