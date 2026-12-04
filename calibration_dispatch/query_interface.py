"""本地查询接口：按仪器编号 + 逻辑轮次查询派出结果。

两种使用方式：

    python3 query_interface.py query --instrument INS-01 --round 2
    python3 query_interface.py serve --host 127.0.0.1 --port 8791
    # GET http://127.0.0.1:8791/query?instrument=INS-01&round=2

业务码（同时出现在 JSON ``code`` 字段与进程退出码）：

    0   成功
    2   参数错误
    10  仪器编号不存在
    11  查询轮次超出已推进轮次
    13  状态文件缺失
    99  内部异常（兜底，不抛出未处理异常）
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse
from typing import Any

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from scheduler import read_json  # noqa: E402


CODE_OK = 0
CODE_BAD_ARGUMENTS = 2
CODE_UNKNOWN_INSTRUMENT = 10
CODE_ROUND_NOT_ADVANCED = 11
CODE_STATE_MISSING = 13
CODE_INTERNAL = 99

PROJECT_DIR = os.path.dirname(os.path.abspath(__file__))


def business_response(code: int, message: str, data: dict[str, Any] | None = None) -> dict[str, Any]:
    return {"code": code, "message": message, "data": data or {}}


def query_instrument_round(
    instrument_id: str,
    round_no: int,
    workdir: str | None = None,
    state_path: str | None = None,
) -> dict[str, Any]:
    """查询某仪器在某轮的合并条带区间、当轮派出量与剩余份额。

    任何预期内错误都返回带整数业务码的字典，不抛异常。
    """
    instrument_id = str(instrument_id or "").strip()
    if not instrument_id:
        return business_response(CODE_BAD_ARGUMENTS, "缺少仪器编号 instrument")
    if not isinstance(round_no, int) or round_no < 1:
        return business_response(CODE_BAD_ARGUMENTS, "轮次 round 必须是 >=1 的整数")

    workdir = os.path.abspath(workdir or PROJECT_DIR)
    path = state_path or os.path.join(workdir, "dispatch_state.json")
    if not os.path.exists(path):
        return business_response(
            CODE_STATE_MISSING,
            f"状态文件不存在：{path}；请先运行 python3 dispatcher.py run --fresh",
        )
    try:
        state = read_json(path)
    except Exception as exc:  # 状态损坏等
        return business_response(CODE_INTERNAL, f"状态文件读取失败：{type(exc).__name__}: {exc}")

    rounds = state.get("rounds", [])
    advanced_rounds = sorted(int(r["round"]) for r in rounds)
    max_round = advanced_rounds[-1] if advanced_rounds else 0

    known_instruments = set(state.get("tenants", {}).keys())
    for round_record in rounds:
        for allocation in round_record.get("allocations", []):
            known_instruments.add(str(allocation.get("instrument_id")))
        for record in round_record.get("dispatched", []):
            known_instruments.add(str(record.get("instrument_id")))
    if instrument_id not in known_instruments:
        return business_response(
            CODE_UNKNOWN_INSTRUMENT,
            f"仪器编号 {instrument_id} 不存在；已知仪器：{sorted(known_instruments)}",
            {"known_instruments": sorted(known_instruments), "advanced_rounds": advanced_rounds},
        )
    if round_no > max_round:
        return business_response(
            CODE_ROUND_NOT_ADVANCED,
            f"第 {round_no} 轮尚未推进；当前已推进到第 {max_round} 轮",
            {"max_advanced_round": max_round, "advanced_rounds": advanced_rounds},
        )

    round_record = next((r for r in rounds if int(r["round"]) == round_no), None)
    if round_record is None:
        return business_response(
            CODE_ROUND_NOT_ADVANCED,
            f"第 {round_no} 轮记录缺失；当前已推进到第 {max_round} 轮",
            {"max_advanced_round": max_round},
        )

    dispatched_here = [
        r for r in round_record.get("dispatched", [])
        if str(r.get("instrument_id")) == instrument_id
    ]
    dispatched_blocks = sum(int(r["block_count"]) for r in dispatched_here)

    merged_intervals: list[dict[str, Any]] = []
    for group in round_record.get("dispatch_merge_groups", []):
        if instrument_id in group.get("instrument_ids", []):
            merged_intervals.append(
                {
                    "group_id": group["group_id"],
                    "stripe_interval": group["stripe_interval"],
                    "stripe_indices": group["stripe_indices"],
                    "overlap_relation": group["overlap_relation"],
                    "before_stripe_count": group["before_stripe_count"],
                    "after_stripe_count": group["after_stripe_count"],
                    "saved_blocks": group["saved_blocks"],
                    "member_batch_ids": group["member_batch_ids"],
                    "instrument_ids": group["instrument_ids"],
                }
            )

    after = round_record.get("tenants_after", {}).get(instrument_id, {})
    deferred_here = [
        d for d in round_record.get("deferred", [])
        if str(d.get("instrument_id")) == instrument_id
    ]
    data = {
        "instrument_id": instrument_id,
        "round": round_no,
        "capacity_blocks": round_record.get("capacity_blocks"),
        "merged_stripe_intervals": merged_intervals,
        "dispatched_batch_ids": [r["batch_id"] for r in dispatched_here],
        "dispatched_blocks": dispatched_blocks,
        "dispatched_funding_tiers": [
            {"batch_id": r["batch_id"], "funding_tier": r.get("funding_tier")}
            for r in dispatched_here
        ],
        "deferred_in_round": deferred_here,
        "remaining": {
            "guarantee_blocks_after_round": after.get("remaining_guarantee_blocks"),
            "cap_blocks_after_round": after.get("remaining_cap_blocks"),
            "used_blocks_after_round": after.get("used_blocks"),
            "used_guarantee_blocks_after_round": after.get("used_guarantee_blocks"),
            "guarantee_blocks": after.get("guarantee_blocks"),
            "cap_blocks": after.get("cap_blocks"),
        },
        "state_status": state.get("status"),
        "max_advanced_round": max_round,
    }
    return business_response(CODE_OK, "ok", data)


def _print_result(response: dict[str, Any]) -> int:
    print(json.dumps(response, ensure_ascii=False, indent=2, sort_keys=True))
    return int(response["code"])


def cmd_query(args: argparse.Namespace) -> int:
    try:
        response = query_instrument_round(
            args.instrument, args.round, workdir=args.workdir, state_path=args.state
        )
    except Exception as exc:  # 兜底：接口永不抛出未处理异常
        response = business_response(CODE_INTERNAL, f"{type(exc).__name__}: {exc}")
    return _print_result(response)


def make_http_handler(workdir: str | None, state_path: str | None):
    class QueryHandler(BaseHTTPRequestHandler):
        server_version = "CalibrationDispatchQuery/1.0"

        def log_message(self, fmt: str, *args: Any) -> None:  # 静默访问日志
            return

        def _send_json(self, payload: dict[str, Any], http_status: int = 200) -> None:
            body = json.dumps(payload, ensure_ascii=False, sort_keys=True).encode("utf-8")
            self.send_response(http_status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self) -> None:  # noqa: N802
            parsed = urlparse(self.path)
            if parsed.path in ("/health", "/healthz"):
                self._send_json(business_response(CODE_OK, "alive"))
                return
            if parsed.path != "/query":
                self._send_json(business_response(CODE_BAD_ARGUMENTS, "仅支持 /query 与 /health"), 404)
                return
            query = parse_qs(parsed.query)
            instrument = (query.get("instrument", [""])[0] or "").strip()
            round_raw = query.get("round", [""])[0]
            try:
                round_no = int(round_raw)
            except (TypeError, ValueError):
                self._send_json(business_response(CODE_BAD_ARGUMENTS, "参数 round 必须是整数"))
                return
            try:
                response = query_instrument_round(instrument, round_no, workdir=workdir,
                                                  state_path=state_path)
            except Exception as exc:  # 接口兜底
                response = business_response(CODE_INTERNAL, f"{type(exc).__name__}: {exc}")
            self._send_json(response)

    return QueryHandler


def cmd_serve(args: argparse.Namespace) -> int:
    handler = make_http_handler(args.workdir, args.state)
    try:
        server = ThreadingHTTPServer((args.host, args.port), handler)
    except OSError as exc:
        print(f"[query] 无法在 {args.host}:{args.port} 启动服务：{exc}", file=sys.stderr)
        print("[query] 可改用空闲端口，例如：python3 query_interface.py serve --port 8791",
              file=sys.stderr)
        return 98
    actual_port = server.server_address[1]
    print(f"[query] HTTP query interface listening on http://{args.host}:{actual_port}")
    print("[query] example: /query?instrument=INS-01&round=2 ; /health")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\n[query] shutting down")
    finally:
        server.server_close()
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="派出台本地查询接口（CLI / HTTP）")
    sub = parser.add_subparsers(dest="command", required=True)

    query_parser = sub.add_parser("query", help="查询仪器在指定轮次的合并区间/派出量/剩余份额")
    query_parser.add_argument("--instrument", "-i", required=True, help="仪器编号，如 INS-01")
    query_parser.add_argument("--round", "-r", required=True, type=int, help="逻辑轮次（从 1 开始）")
    query_parser.add_argument("--workdir", default=None, help="项目目录（默认脚本所在目录）")
    query_parser.add_argument("--state", default=None, help="显式指定 dispatch_state.json 路径")
    query_parser.set_defaults(func=cmd_query)

    serve_parser = sub.add_parser("serve", help="启动本地 HTTP 查询服务")
    serve_parser.add_argument("--host", default="127.0.0.1")
    serve_parser.add_argument("--port", type=int, default=8791)
    serve_parser.add_argument("--workdir", default=None)
    serve_parser.add_argument("--state", default=None)
    serve_parser.set_defaults(func=cmd_serve)
    return parser


def main(argv: list[str] | None = None) -> int:
    raw = list(sys.argv[1:] if argv is None else argv)
    if not raw:
        build_parser().print_help()
        return 0
    if raw[0] not in ("query", "serve", "-h", "--help"):
        # 允许直接 `python3 query_interface.py -i INS-01 -r 2`
        raw = ["query", *raw]
    args = build_parser().parse_args(raw)
    return int(args.func(args))


if __name__ == "__main__":
    raise SystemExit(main())
