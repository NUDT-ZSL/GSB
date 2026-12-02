"""Read-only diagnostic views backed by the canonical analysis result."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from .common import load_json


def load_canonical_result(output_dir: Path | str) -> dict[str, Any]:
    path = Path(output_dir) / "analysis_result.json"
    if not path.exists():
        raise FileNotFoundError(
            f"canonical result not found: {path}; run the kernel first"
        )
    return load_json(path)


def query_request(result: dict[str, Any], request_id: str) -> dict[str, Any]:
    for request in result.get("requests", []):
        if str(request.get("request_id")) == str(request_id):
            return request
    raise KeyError(f"request id not found in canonical result: {request_id}")


def query_edge(result: dict[str, Any], edge_id: str) -> dict[str, Any]:
    matches = []
    for request in result.get("requests", []):
        segment = next(
            (item for item in request.get("segment_details", []) if item.get("edge_id") == edge_id),
            None,
        )
        if segment is None and edge_id in request.get("path_edge_ids", []):
            segment = {
                "edge_id": edge_id,
                "accounting_status": "setup_failed_not_accounted",
                "latency_ms": 0,
                "dropped_bytes": 0,
            }
        if segment is not None:
            attribution = request.get("attribution") or {}
            candidate = next(
                (
                    item
                    for item in attribution.get("ranking", [])
                    if item.get("edge_id") == edge_id
                ),
                None,
            )
            matches.append(
                {
                    "request_id": request["request_id"],
                    "teacher_id": request.get("teacher_id"),
                    "request_status": request.get("status"),
                    "segment": segment,
                    "is_primary": attribution.get("primary_edge_id") == edge_id,
                    "primary_direction": attribution.get("primary_direction"),
                    "attribution_status": attribution.get("attribution_status"),
                    "candidate": candidate,
                }
            )
    degraded_intervals = result.get("degraded_intervals_by_edge", {}).get(edge_id, [])
    return {
        "edge_id": edge_id,
        "degraded_intervals": degraded_intervals,
        "request_matches": matches,
        "match_count": len(matches),
    }


def _format_segment_table(request: dict[str, Any]) -> str:
    if request.get("status") == "setup_failed" or not request.get("segment_details"):
        interruption = request.get("interruption") or {}
        return (
            "  建连失败：中断发生在建连阶段，按要求不做分段核算。\n"
            f"  中断事件：{interruption.get('event_id')} @ {interruption.get('time_ms')}ms "
            f"on {interruption.get('edge_id')} ({interruption.get('stage')})\n"
            f"  路径序列：{' -> '.join(request.get('path_edge_ids', []))}"
        )
    headers = [
        "序",
        "链路段",
        "方向",
        "建连ms",
        "传输ms",
        "段时延ms",
        "丢弃字节",
        "丢弃比例",
        "状态",
        "区间",
    ]
    lines = ["  " + " | ".join(headers), "  " + " | ".join(["---"] * len(headers))]
    attribution = request.get("attribution") or {}
    interval_by_edge = {}
    for candidate in attribution.get("ranking", []):
        interval_by_edge[candidate["edge_id"]] = ", ".join(
            candidate.get("degraded_interval_ids", [])
        )
    for segment in request["segment_details"]:
        lines.append(
            "  | "
            + " | ".join(
                [
                    str(segment.get("edge_order")),
                    str(segment["edge_id"]),
                    str(segment["direction"]),
                    str(segment.get("setup_ms", 0)),
                    str(segment.get("transfer_ms", 0)),
                    str(segment["latency_ms"]),
                    str(segment.get("dropped_bytes", 0)),
                    f"{segment.get('drop_ratio', 0.0):.6f}",
                    str(segment.get("accounting_status")),
                    interval_by_edge.get(segment["edge_id"], "-"),
                ]
            )
            + " |"
        )
    return "\n".join(lines)


def format_request_text(view: dict[str, Any]) -> str:
    attribution = view.get("attribution") or {}
    lines = [
        f"请求诊断：{view['request_id']}（教师 {view.get('teacher_id')}）",
        f"状态：{view.get('status')}；到达 {view.get('arrival_ms')}ms；结束/冻结 {view.get('end_ms')}ms",
        f"上行总时延：{view.get('uplink_total_ms', 0)}ms；下行总时延：{view.get('downlink_total_ms', 0)}ms；"
        f"双向总时延：{view.get('bidirectional_total_ms', 0)}ms",
        f"路径：{' -> '.join(view.get('path_edge_ids', []))}",
        "",
        "逐链路段明细：",
        _format_segment_table(view),
        "",
        "归因结论：",
    ]
    if attribution.get("attribution_status") == "attributed":
        lines.append(
            f"  已归因：主因段 `{attribution.get('primary_edge_id')}`，"
            f"方向 `{attribution.get('primary_direction')}`，得分 {attribution.get('score')}"
        )
        lines.append(f"  劣化区间：{', '.join(attribution.get('primary_interval_ids', []))}")
        lines.append("  排序：")
        for rank, candidate in enumerate(attribution.get("ranking", []), start=1):
            lines.append(
                f"    {rank}. {candidate['edge_id']} [{candidate['direction']}] "
                f"score={candidate['score']:.6f} overlap={candidate['e2e_overlap_ms']}ms "
                f"dropped={candidate['dropped_bytes']}/{candidate['payload_bytes']}"
            )
    elif attribution.get("attribution_status") == "setup_failed_not_attributed":
        lines.append("  建连失败，不进行瓶颈归因；已单独列入建连失败清单。")
    else:
        lines.append("  未归因：该请求的端到端区间未与健康采样聚合出的劣化区间重叠，不给出瓶颈段。")
    if view.get("interruption"):
        interruption = view["interruption"]
        lines.append("")
        lines.append(
            f"中断：{interruption.get('event_id')} @ {interruption.get('time_ms')}ms "
            f"on {interruption.get('edge_id')}，阶段 {interruption.get('stage')}；"
            "中断前分段值已冻结。"
        )
    return "\n".join(lines)


def format_edge_text(view: dict[str, Any]) -> str:
    lines = [f"链路段诊断：{view['edge_id']}", "劣化区间："]
    if view["degraded_intervals"]:
        for interval in view["degraded_intervals"]:
            lines.append(
                f"  - {interval['interval_id']} {interval['start_ms']}–{interval['end_ms']}ms "
                f"duration={interval['duration_ms']}ms mean_health={interval['mean_health']}"
            )
    else:
        lines.append("  - 健康采样聚合后无劣化区间")
    lines.append(f"经过请求数：{view['match_count']}")
    for match in view["request_matches"]:
        segment = match["segment"]
        primary = " [主因]" if match["is_primary"] else ""
        lines.append(
            f"  - {match['request_id']} ({match['request_status']}) "
            f"latency={segment.get('latency_ms', 0)}ms "
            f"dropped={segment.get('dropped_bytes', 0)} bytes "
            f"attribution={match['attribution_status']}{primary}"
        )
        if match.get("candidate"):
            candidate = match["candidate"]
            lines.append(
                f"      score={candidate['score']:.6f} overlap={candidate['e2e_overlap_ms']}ms "
                f"drop_ratio={candidate['drop_ratio']:.6f} direction={candidate['direction']}"
            )
    return "\n".join(lines)
