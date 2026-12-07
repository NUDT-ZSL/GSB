from __future__ import annotations

import json
import logging
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlparse

from .pipeline import DEFAULT_DB_PATH, DEFAULT_INPUT_DIR, run_input, run_payload
from .storage import get_job_account, get_node_ledger, get_run_result, list_runs

LOGGER = logging.getLogger("molecular_scheduler.api")


class SchedulerHTTPHandler(BaseHTTPRequestHandler):
    server_version = "MolecularScheduler/1.0"
    input_dir: Path = DEFAULT_INPUT_DIR
    db_path: Path = DEFAULT_DB_PATH

    def log_message(self, format: str, *args: Any) -> None:
        LOGGER.info("%s - %s", self.address_string(), format % args)

    def _send_json(self, status: int, payload: Any) -> None:
        body = json.dumps(payload, ensure_ascii=False, sort_keys=True, default=str).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _error(self, status: int, code: str, message: str, **extra: Any) -> None:
        self._send_json(status, {"ok": False, "error_code": code, "message": message, **extra})

    def _query(self) -> dict[str, list[str]]:
        return parse_qs(urlparse(self.path).query)

    def _query_one(self, name: str, default: str | None = None) -> str | None:
        values = self._query().get(name)
        return values[0] if values else default

    def do_GET(self) -> None:  # noqa: N802
        parsed = urlparse(self.path)
        path = parsed.path.rstrip("/") or "/"
        try:
            if path in {"/health", "/api/v1/health"}:
                self._send_json(200, {"ok": True, "service": "molecular-scheduler", "engine": "molecular-scheduler-1.0.0"})
                return
            if path in {"/", "/api", "/api/v1"}:
                self._send_json(
                    200,
                    {
                        "ok": True,
                        "endpoints": [
                            "GET /health",
                            "POST /api/v1/schedule",
                            "POST /api/v1/run-input",
                            "GET /api/v1/runs?batch_id=",
                            "GET /api/v1/runs/{run_id}",
                            "GET /api/v1/batches/{batch_id}/jobs/{job_id}/account",
                            "GET /api/v1/batches/{batch_id}/nodes/{node_id}/ledger",
                        ],
                    },
                )
                return
            if path == "/api/v1/runs":
                batch_id = self._query_one("batch_id")
                limit = int(self._query_one("limit", "50") or "50")
                self._send_json(200, {"ok": True, "runs": list_runs(self.db_path, batch_id=batch_id, limit=limit)})
                return
            if path.startswith("/api/v1/runs/"):
                run_id = path.rsplit("/", 1)[-1]
                result = get_run_result(self.db_path, run_id)
                if result is None:
                    self._error(404, "RUN_NOT_FOUND", f"未找到调度记录: {run_id}")
                else:
                    self._send_json(200, {"ok": True, "result": result})
                return
            if path.startswith("/api/v1/batches/") and "/jobs/" in path and path.endswith("/account"):
                parts = path.split("/")
                batch_id = parts[4]
                job_id = parts[6]
                run_id = self._query_one("run_id")
                account = get_job_account(self.db_path, batch_id, job_id, run_id=run_id)
                if account is None:
                    self._error(404, "JOB_ACCOUNT_NOT_FOUND", f"未找到批次 {batch_id} 下作业 {job_id} 的账目")
                else:
                    self._send_json(200, {"ok": True, "account": account})
                return
            if path.startswith("/api/v1/batches/") and "/nodes/" in path and path.endswith("/ledger"):
                parts = path.split("/")
                batch_id = parts[4]
                node_id = parts[6]
                run_id = self._query_one("run_id")
                ledger = get_node_ledger(self.db_path, batch_id, node_id, run_id=run_id)
                if ledger is None:
                    self._error(404, "NODE_LEDGER_NOT_FOUND", f"未找到批次 {batch_id} 下节点 {node_id} 的负载账目")
                else:
                    self._send_json(200, {"ok": True, "ledger": ledger})
                return
            self._error(404, "ROUTE_NOT_FOUND", f"未知接口: {path}")
        except Exception as exc:  # pragma: no cover - defensive API boundary
            LOGGER.exception("GET failed")
            self._error(500, "INTERNAL_ERROR", str(exc))

    def do_POST(self) -> None:  # noqa: N802
        parsed = urlparse(self.path)
        path = parsed.path.rstrip("/")
        try:
            length = int(self.headers.get("Content-Length", "0") or "0")
            raw_body = self.rfile.read(length) if length > 0 else b"{}"
            try:
                payload = json.loads(raw_body.decode("utf-8") or "{}")
            except (json.JSONDecodeError, UnicodeDecodeError) as exc:
                self._error(400, "INVALID_JSON", f"请求体不是合法 JSON: {exc}")
                return
            if not isinstance(payload, dict):
                self._error(400, "INVALID_PAYLOAD", "请求体必须是 JSON 对象")
                return
            persist_query = self._query_one("persist")
            persist = persist_query.lower() not in {"0", "false", "no"} if persist_query else bool(payload.get("persist", True))
            db_path = payload.get("db_path") or self.db_path
            hunger_threshold = float(payload.get("hunger_threshold_seconds", 300.0))

            if path in {"/api/v1/schedule", "/schedule"}:
                if not payload.get("jobs") and not payload.get("job_list"):
                    self._error(400, "JOBS_REQUIRED", "POST /api/v1/schedule 需要包含 jobs 作业清单")
                    return
                result = run_payload(payload, db_path=db_path if persist else None, persist=persist, hunger_threshold_seconds=hunger_threshold)
                self._send_json(200, {"ok": True, "result": result})
                return
            if path in {"/api/v1/run-input", "/run-input"}:
                input_dir = payload.get("input_dir") or self.input_dir
                result = run_input(input_dir, db_path=db_path if persist else None, persist=persist, hunger_threshold_seconds=hunger_threshold)
                self._send_json(200, {"ok": True, "result": result, "input_dir": str(input_dir)})
                return
            self._error(404, "ROUTE_NOT_FOUND", f"未知接口: {path}")
        except FileNotFoundError as exc:
            self._error(400, "INPUT_NOT_FOUND", str(exc))
        except Exception as exc:  # pragma: no cover - defensive API boundary
            LOGGER.exception("POST failed")
            self._error(500, "INTERNAL_ERROR", str(exc))


def create_server(host: str = "127.0.0.1", port: int = 8765, input_dir: str | Path = DEFAULT_INPUT_DIR, db_path: str | Path = DEFAULT_DB_PATH) -> ThreadingHTTPServer:
    handler = type(
        "ConfiguredSchedulerHandler",
        (SchedulerHTTPHandler,),
        {"input_dir": Path(input_dir), "db_path": Path(db_path)},
    )
    server = ThreadingHTTPServer((host, port), handler)
    server.daemon_threads = True
    return server


def serve(host: str = "127.0.0.1", port: int = 8765, input_dir: str | Path = DEFAULT_INPUT_DIR, db_path: str | Path = DEFAULT_DB_PATH) -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    server = create_server(host, port, input_dir, db_path)
    LOGGER.info("调度业务接口监听 http://%s:%d (input=%s, db=%s)", host, port, input_dir, db_path)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        LOGGER.info("收到中断信号，关闭 HTTP 服务")
    finally:
        server.server_close()
