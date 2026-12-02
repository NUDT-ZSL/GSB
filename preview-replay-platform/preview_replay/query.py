"""本地 JSON 诊断视图：按请求标识 / 渠道 / 实例查询落点、轨迹与违规证据。

查询只读 replay 已落盘的产物文件，不重新计算，保证与回放内部记录逐项一致。
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from .artifacts import load_json


def _maybe_load(out_dir: Path, filename: str) -> Any:
    path = out_dir / filename
    if not path.exists():
        return None
    return load_json(path)


def run_query(out_dir: str | Path, *, request_id: str | None = None,
              channel: str | None = None, instance: str | None = None,
              view: str = "all") -> dict[str, Any]:
    out = Path(out_dir)
    routing_doc = _maybe_load(out, "routing.json")
    traces_doc = _maybe_load(out, "traces.json")
    violations_doc = _maybe_load(out, "violations.json")
    diff_doc = _maybe_load(out, "diff.json")
    shadow_doc = _maybe_load(out, "shadow_results.json")
    baseline_doc = _maybe_load(out, "baseline_results.json")
    requests_doc = _maybe_load(out, "requests.json")
    report_doc = _maybe_load(out, "report.json")

    if routing_doc is None:
        raise FileNotFoundError(f"未找到回放产物 {out / 'routing.json'}，请先运行 replay")

    assignments = routing_doc.get("assignments", [])
    all_traces = (traces_doc or {}).get("shadow", []) + (traces_doc or {}).get("baseline", [])
    violations = (violations_doc or {}).get("violations", [])
    diffs = (diff_doc or {}).get("diffs", [])
    shadow_records = (shadow_doc or {}).get("records", [])
    baseline_records = (baseline_doc or {}).get("records", [])

    target_assignment = None
    if request_id:
        target_assignment = next((a for a in assignments if a["request_id"] == request_id), None)
        if target_assignment is None:
            return {"ok": False, "error": "REQUEST_NOT_FOUND",
                    "message": f"请求标识 {request_id} 不在回放负载中",
                    "request_id": request_id}

    def assignment_matches(a: dict[str, Any]) -> bool:
        if request_id and a["request_id"] != request_id:
            return False
        if channel and a["channel"] != channel:
            return False
        if instance and a.get("target_instance") != instance:
            return False
        return True

    landing = [a for a in assignments if assignment_matches(a)]
    queried_instances = {a["target_instance"] for a in landing if a.get("target_instance")}
    if request_id and target_assignment.get("target_instance"):
        queried_instances.add(target_assignment["target_instance"])

    def trace_matches(trace: dict[str, Any]) -> bool:
        if instance and trace.get("instance") != instance:
            return False
        if request_id:
            target_inst = target_assignment.get("target_instance") if target_assignment else None
            if trace.get("instance") != target_inst:
                return False
            req_arrival = target_assignment["arrival_ms"] if target_assignment else 0
            return int(trace["at_ms"]) >= int(req_arrival)
        if channel and trace.get("instance") not in queried_instances:
            return False
        return True

    traces = [t for t in all_traces if trace_matches(t)]

    def violation_matches(v: dict[str, Any]) -> bool:
        if request_id and v["request_id"] != request_id:
            return False
        if channel and v["channel"] != channel:
            return False
        if instance and v.get("routed_instance") != instance:
            return False
        return True

    matched_violations = [v for v in violations if violation_matches(v)]

    def record_matches(rec: dict[str, Any]) -> bool:
        if request_id and rec["request_id"] != request_id:
            return False
        if channel and rec["channel"] != channel:
            return False
        if instance and rec["route"].get("target_instance") != instance:
            return False
        return True

    matched_shadow = [r for r in shadow_records if record_matches(r)]
    matched_baseline = [r for r in baseline_records if record_matches(r)]

    matched_diffs = [d for d in diffs if (
        (not request_id or d["request_id"] == request_id)
        and (not channel or d["channel"] == channel)
        and (not instance or any(
            a["request_id"] == d["request_id"] and a.get("target_instance") == instance
            for a in assignments)))]

    response: dict[str, Any] = {
        "ok": True,
        "query": {"out_dir": str(out), "request_id": request_id, "channel": channel,
                  "instance": instance, "view": view},
        "artifact_consistency": "结果直接取自 replay 落盘产物，未重新计算",
        "counts": {
            "landing": len(landing),
            "traces": len(traces),
            "violations": len(matched_violations),
            "shadow_results": len(matched_shadow),
            "baseline_results": len(matched_baseline),
            "diffs": len(matched_diffs),
        },
    }
    if view in ("landing", "all"):
        response["landing"] = landing
    if view in ("traces", "all"):
        response["traces"] = traces
        response["injection_schedule"] = (traces_doc or {}).get("injection_schedule", [])
    if view in ("violations", "all"):
        response["violations"] = matched_violations
        response["violation_summary"] = (violations_doc or {}).get("summary")
    if view in ("results", "all"):
        response["results"] = {"shadow": matched_shadow, "baseline": matched_baseline}
    if view in ("diff", "all"):
        if request_id:
            entry = next((d for d in diffs if d["request_id"] == request_id), None)
            response["diff"] = {
                "request_id": request_id,
                "in_diff": entry is not None,
                "entry": entry,
                "comparison_fields": (diff_doc or {}).get("compared_fields"),
            }
        else:
            response["diff"] = matched_diffs
    if view == "summary" and report_doc is not None:
        response["report"] = report_doc
    return response
