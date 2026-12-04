"""只读 net/http 风格查询接口（基于标准库 http.server）。"""

import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse, parse_qs

from .storage import (
    connect,
    fetch_attribution_tables,
    fetch_budget,
    fetch_interface_diff,
    fetch_interface_window,
    latest_run_id,
    list_runs,
)

READ_ONLY_METHODS = ("GET", "HEAD")


class ReadOnlyHandler(BaseHTTPRequestHandler):
    server_version = "TunnelAdjudicator/1.0"

    def log_message(self, fmt, *args):  # 保持输出简洁
        pass

    def do_HEAD(self):
        self._dispatch(head=True)

    def do_GET(self):
        self._dispatch(head=False)

    def _method_not_allowed(self):
        self.send_response(405)
        self.send_header("Allow", "GET, HEAD")
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.end_headers()
        self.wfile.write(json.dumps({"error": "only GET/HEAD are allowed"}).encode("utf-8"))

    do_POST = _method_not_allowed
    do_PUT = _method_not_allowed
    do_DELETE = _method_not_allowed
    do_PATCH = _method_not_allowed

    def _dispatch(self, head):
        if self.command not in READ_ONLY_METHODS:
            self._method_not_allowed()
            return
        parsed = urlparse(self.path)
        try:
            payload, status = self._route(parsed)
        except ValueError as exc:
            payload, status = {"error": str(exc)}, 400
        except FileNotFoundError as exc:
            payload, status = {"error": str(exc)}, 404
        body = json.dumps(payload, sort_keys=True, ensure_ascii=False, indent=2).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        if not head:
            self.wfile.write(body)

    def _route(self, parsed):
        parts = [segment for segment in parsed.path.split("/") if segment]
        query = parse_qs(parsed.query)
        if parts == ["health"]:
            return {"status": "ok"}, 200
        if parts == ["api", "runs"]:
            with connect(self.server.db_path, read_only=True) as conn:
                return {"runs": list_runs(conn)}, 200

        run_id = query.get("run_id", [None])[0]
        with connect(self.server.db_path, read_only=True) as conn:
            if run_id is None:
                run_id = latest_run_id(conn)
            if run_id is None:
                return {"error": "数据库中没有可查询的运行结果"}, 404

            if parts == ["api", "anomalies"]:
                rows = conn.execute(
                    "SELECT request_id, interface, reason_code, reason FROM anomalies "
                    "WHERE run_id=? ORDER BY request_id", (run_id,)
                ).fetchall()
                return {"run_id": run_id, "anomalies": [
                    {"request_id": r[0], "interface": r[1], "reason_code": r[2], "reason": r[3]}
                    for r in rows
                ]}, 200

            if parts == ["api", "windows"]:
                rows = conn.execute(
                    "SELECT DISTINCT window_index FROM request_segments WHERE run_id=? ORDER BY window_index",
                    (run_id,),
                ).fetchall()
                return {"run_id": run_id, "windows": [row[0] for row in rows]}, 200

            if parts == ["api", "interface"]:
                interface = self._require(query, "interface")
                window_index = int(self._require(query, "window"))
                segments = fetch_interface_window(conn, run_id, interface, window_index)
                budget = [item for item in fetch_budget(conn, run_id, interface)
                          if item["window_index"] == window_index]
                tables = fetch_attribution_tables(conn, run_id, window_index)
                interface_table = None
                if tables:
                    interface_table = [
                        row for row in tables["interface_dimension"] if row["group"] == interface
                    ]
                return {
                    "run_id": run_id, "interface": interface, "window_index": window_index,
                    "segments": segments,
                    "budget": budget[0] if budget else None,
                    "attribution_in_window": interface_table,
                }, 200

            if parts == ["api", "budget"]:
                interface = self._require(query, "interface")
                return {
                    "run_id": run_id, "interface": interface,
                    "budget_by_window": fetch_budget(conn, run_id, interface),
                }, 200

            if parts == ["api", "diff"]:
                interface = self._require(query, "interface")
                window_a = int(self._require(query, "window_a"))
                window_b = int(self._require(query, "window_b"))
                payload = fetch_interface_diff(conn, run_id, interface, window_a, window_b)
                if payload is None:
                    return {"error": "指定窗口无该接口数据"}, 404
                payload["run_id"] = run_id
                return payload, 200

            if parts == ["api", "recommendations"]:
                rows = conn.execute(
                    "SELECT seq, interface, attribution_group, action, evidence_strength, detail_json "
                    "FROM recommendations WHERE run_id=? ORDER BY seq", (run_id,)
                ).fetchall()
                return {"run_id": run_id, "recommendations": [
                    {
                        "seq": r[0], "interface": r[1], "attribution_group": r[2], "action": r[3],
                        "evidence_strength": r[4], "detail": json.loads(r[5]),
                    } for r in rows
                ]}, 200

        return {"error": f"未知路径: {parsed.path}"}, 404

    @staticmethod
    def _require(query, name):
        value = query.get(name, [None])[0]
        if value is None:
            raise ValueError(f"缺少查询参数 {name}")
        return value


def build_server(db_path: str, host: str = "127.0.0.1", port: int = 8080) -> ThreadingHTTPServer:
    server = ThreadingHTTPServer((host, port), ReadOnlyHandler)
    server.db_path = db_path
    return server


def serve(db_path: str, host: str = "127.0.0.1", port: int = 8080):
    server = build_server(db_path, host, port)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
