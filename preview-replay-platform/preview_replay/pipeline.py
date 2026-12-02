"""端到端回放编排：校验 -> 生成负载 -> 双版本独立回放 -> 分析 -> 落盘产物。"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from .artifacts import write_json, write_text
from .capacity import compute_capacity
from .compare import compare_runs
from .config import LoadedConfig, load_config
from .generator import generate_requests, payload_document
from .isolation import evaluate_isolation, violation_summary
from .model import Request
from .report import build_report, render_markdown
from .router import route_all_baseline, route_all_shadow, routing_document
from .simulator import run_replay


def injection_schedule(config: dict[str, Any], injections: list[dict[str, Any]]) -> list[dict[str, Any]]:
    labels = {inst["id"]: inst.get("label", inst["id"]) for inst in config["shadow_instances"]}
    return [
        {
            "injection_id": inj["id"],
            "instance": inj["instance"],
            "instance_label": labels.get(inj["instance"], inj["instance"]),
            "start_ms": int(inj["start_ms"]),
            "end_ms": int(inj["start_ms"]) + int(inj["duration_ms"]),
            "duration_ms": int(inj["duration_ms"]),
            "extra_delay_ms": int(inj.get("extra_delay_ms", 0)),
            "error_rate": float(inj.get("error_rate", 0.0)),
            "reason": inj.get("reason", ""),
        }
        for inj in injections
    ]


def execute_replay(config_path: str | Path, out_dir: str | Path,
                   mode: str = "both",
                   requests: list[Request] | None = None) -> dict[str, Any]:
    """执行回放并写出全部 JSON/Markdown 产物。

    mode: both=影子+基线全量分析；shadow=仅影子；baseline=仅基线（用于独立复核）。
    """
    loaded: LoadedConfig = load_config(config_path)
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    cfg = loaded.config

    if requests is None:
        requests = generate_requests(cfg)
    write_json(out / "requests.json", payload_document(requests, loaded.seed))
    requests_by_id = {req.request_id: req for req in requests}

    shadow_assign = route_all_shadow(requests, cfg)
    baseline_assign = route_all_baseline(requests, cfg)
    routing_doc = routing_document(requests, shadow_assign, cfg, "shadow")
    baseline_routing_doc = routing_document(requests, baseline_assign, cfg, "baseline")
    write_json(out / "routing.json", routing_doc)
    write_json(out / "routing_baseline.json", baseline_routing_doc)

    shadow_run = None
    baseline_run = None
    violations: list[dict[str, Any]] = []
    violation_summary_doc: dict[str, Any] = {}
    capacity = None
    diff = None
    report = None

    if mode in ("both", "shadow"):
        shadow_run = run_replay(requests, shadow_assign, cfg, loaded.injections, "shadow")
        write_json(out / "shadow_results.json", {
            "schema": "plate-preview-run-results/v1", "mode": "shadow",
            "seed": loaded.seed, "record_count": len(shadow_run["records"]),
            "simulation_end_ms": shadow_run["simulation_end_ms"],
            "records": shadow_run["records"],
        })
        writes_shadow = shadow_run["writes"]
        violations = evaluate_isolation(writes_shadow, cfg["isolation"], requests_by_id)
        violation_summary_doc = violation_summary(violations)
        write_json(out / "writes.json", {
            "schema": "plate-preview-writes/v1",
            "shadow": [w.to_dict() for w in writes_shadow],
            "baseline": [],
        })
        write_json(out / "violations.json", {
            "schema": "plate-preview-violations/v1",
            "summary": violation_summary_doc, "violations": violations,
        })
        capacity = compute_capacity(shadow_run["records"], cfg)
        write_json(out / "capacity.json", capacity)

    if mode in ("both", "baseline"):
        baseline_run = run_replay(requests, baseline_assign, cfg, [], "baseline")
        write_json(out / "baseline_results.json", {
            "schema": "plate-preview-run-results/v1", "mode": "baseline",
            "seed": loaded.seed, "record_count": len(baseline_run["records"]),
            "simulation_end_ms": baseline_run["simulation_end_ms"],
            "records": baseline_run["records"],
        })
        if mode == "baseline":
            write_json(out / "writes.json", {
                "schema": "plate-preview-writes/v1",
                "shadow": [],
                "baseline": [w.to_dict() for w in baseline_run["writes"]],
            })

    traces_doc = {
        "schema": "plate-preview-traces/v1",
        "shadow": shadow_run["traces"] if shadow_run else [],
        "baseline": baseline_run["traces"] if baseline_run else [],
        "injection_schedule": injection_schedule(cfg, loaded.injections),
    }
    write_json(out / "traces.json", traces_doc)

    if mode == "both":
        write_json(out / "writes.json", {
            "schema": "plate-preview-writes/v1",
            "shadow": [w.to_dict() for w in shadow_run["writes"]],
            "baseline": [w.to_dict() for w in baseline_run["writes"]],
        })
        diff = compare_runs(shadow_run, baseline_run, cfg)
        write_json(out / "diff.json", diff)
        report = build_report(
            loaded=loaded, requests=requests, routing_doc=routing_doc,
            baseline_routing_doc=baseline_routing_doc,
            shadow_run=shadow_run, baseline_run=baseline_run,
            violations=violations, violation_summary=violation_summary_doc,
            diff=diff, capacity=capacity)
        write_json(out / "report.json", report)
        markdown = render_markdown(report, violations, traces_doc, diff, capacity, routing_doc)
        write_text(out / "summary.md", markdown)

    return {
        "mode": mode,
        "out_dir": str(out),
        "seed": loaded.seed,
        "request_count": len(requests),
        "report": report,
        "violation_summary": violation_summary_doc,
        "capacity_bottleneck": (capacity or {}).get("bottleneck") if capacity else None,
        "diff_summary": ({"diff_count": diff["diff_count"],
                           "identical_count": diff["identical_count"]} if diff else None),
        "trace_count": len(traces_doc["shadow"]),
    }
